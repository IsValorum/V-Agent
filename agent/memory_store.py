"""Agent memory: small notes the model curates across chats, managed one by one from Settings.

The store is one JSON list of items: {id, target ('memory' or 'profile'), text, enabled, created}.
Only ENABLED items reach the prompt; the Settings list can switch each one off, delete one, or clear
all. A legacy pair of MEMORY.md/USER.md files (one note per line) is imported once on first load.
"""
import functools
import inspect
import json
import os
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from runtime_paths import DATA_ROOT
from ui_preferences import atomic_json

TARGETS = {'memory': 'MEMORY.md', 'profile': 'USER.md'}
LIMITS = {'memory': 2200, 'profile': 1375}
GUIDE_HISTORY = ('Past chats: use memory__search_sessions ONLY when the user explicitly asks to recall something from an '
                 'earlier conversation (for example, "what did we say about..."). Never search past chats for greetings, '
                 'identity questions or ordinary requests. Read one with memory__read_session before answering.\n')
GUIDE = ('Skills and memory: reusable procedures and workflows belong in skills (skills__skill, action "save"), '
         'which load only when relevant; memory notes are only for durable facts and preferences that apply to '
         'every chat. Save a note when the user asks you to remember something, confirms a stable preference, or '
         'states a lasting fact about themselves; write declarative facts, never secrets, passwords or one-off '
         'task details. When memory is full, replace or consolidate stale notes; action "list" shows the current '
         'notes, including ones saved earlier in this chat.')
GUIDE_MANUAL = ('Skills and memory: reusable procedures and workflows belong in skills (skills__skill, action "save"), '
                'which load only when relevant; memory notes are only for durable facts and preferences that apply '
                'to every chat. Save or update notes only when the user explicitly asks you to remember or change '
                'something; write declarative facts, never secrets, passwords or one-off task details. When memory is '
                'full, replace or consolidate stale notes; action "list" shows the current notes, including ones '
                'saved earlier in this chat.')
GUIDE_MEMORY = ('Memory: memory notes are only for durable facts and preferences that apply to every chat. Save a '
                'note when the user asks you to remember something, confirms a stable preference, or states a '
                'lasting fact about themselves; write declarative facts, never secrets, passwords or one-off task '
                'details. When memory is full, replace or consolidate stale notes; action "list" shows the current '
                'notes, including ones saved earlier in this chat.')
GUIDE_MEMORY_MANUAL = ('Memory: memory notes are only for durable facts and preferences that apply to every chat. '
                       'Save or update notes only when the user explicitly asks you to remember or change something; '
                       'write declarative facts, never secrets, passwords or one-off task details. When memory is '
                       'full, replace or consolidate stale notes; action "list" shows the current notes, including '
                       'ones saved earlier in this chat.')

_THREAD_LOCKS = {}
_THREAD_LOCKS_GUARD = threading.Lock()


@contextmanager
def _locked(data_dir=None):
    """One writer across threads and processes (the app writes from Settings; memory_mcp is another process)."""
    folder = _folder(data_dir)
    key = os.path.normcase(os.path.abspath(str(folder / 'memory.lock')))
    with _THREAD_LOCKS_GUARD:
        thread_lock = _THREAD_LOCKS.setdefault(key, threading.RLock())
    with thread_lock:
        folder.mkdir(parents=True, exist_ok=True)
        handle = open(folder / 'memory.lock', 'a+b')
        try:
            handle.seek(0, 2)
            if handle.tell() == 0:
                handle.write(b'0')
                handle.flush()
            handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                handle.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


def _serialized(function):
    signature = inspect.signature(function)

    @functools.wraps(function)
    def wrapped(*args, **kwargs):
        data_dir = signature.bind_partial(*args, **kwargs).arguments.get('data_dir')
        with _locked(data_dir):
            return function(*args, **kwargs)

    return wrapped


def _folder(data_dir=None):
    return Path(data_dir or DATA_ROOT) / 'memory'


def _store(data_dir=None):
    return _folder(data_dir) / 'memory.json'


def _normalize(text):
    return ' '.join(str(text or '').replace('\r\n', '\n').split())


def _migrate(data_dir=None):
    """Import the old one-note-per-line files once; the JSON list is the source of truth afterwards."""
    items = []
    for target in TARGETS:
        legacy = _folder(data_dir) / TARGETS[target]
        try:
            lines = legacy.read_text(encoding='utf-8-sig', errors='replace').splitlines()
        except OSError:
            continue
        for line in lines:
            text = _normalize(line)
            if text:
                items.append({'id': uuid.uuid4().hex[:10], 'target': target, 'text': text,
                              'enabled': True, 'created': int(time.time())})
        try:
            legacy.unlink(missing_ok=True)
        except OSError:
            pass
    return items


def _load(data_dir=None):
    store = _store(data_dir)
    try:
        raw = store.read_text(encoding='utf-8-sig')
    except FileNotFoundError:
        raw = None
    except OSError:
        raise  # a transient read error must not quarantine (or overwrite) a good store
    if raw is not None:
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                return [item for item in data if isinstance(item, dict) and item.get('target') in TARGETS
                        and isinstance(item.get('text'), str)]
        except ValueError:
            pass
    # Unreadable store: keep a copy before anything else writes over it.
    try:
        if store.is_file():
            store.replace(store.with_name(f'memory.json.corrupt-{int(time.time())}'))
    except OSError:
        pass
    items = _migrate(data_dir)
    if items:
        atomic_json(_store(data_dir), items)
    return items


def _save(items, data_dir=None):
    atomic_json(_store(data_dir), items)


def _chars(items, target):
    return sum(len(item['text']) for item in items if item['target'] == target)


@_serialized
def list_items(data_dir=None):
    return _load(data_dir)


@_serialized
def add(target, text, data_dir=None):
    if target not in TARGETS:
        raise ValueError('Unknown memory target: use "memory" or "profile".')
    clean = _normalize(text)
    if not clean:
        raise ValueError('Write the text to save.')
    items = _load(data_dir)
    limit = LIMITS[target]
    if _chars(items, target) + len(clean) > limit:
        raise ValueError(f'{("Facts and preferences" if target == "memory" else "User profile")} allows up to '
                         f'{limit} characters; it already holds {_chars(items, target)}. Shorten it or delete notes.')
    item = {'id': uuid.uuid4().hex[:10], 'target': target, 'text': clean,
            'enabled': True, 'created': int(time.time())}
    items.append(item)
    _save(items, data_dir)
    return item


def find(items, target, needle, enabled_only=True):
    needle = _normalize(needle)
    return [item for item in items if item['target'] == target and (item.get('enabled') or not enabled_only)
            and needle and needle in item['text']]


@_serialized
def replace(target, old_text, text, data_dir=None):
    if target not in TARGETS:
        raise ValueError('Unknown memory target: use "memory" or "profile".')
    items = _load(data_dir)
    matches = find(items, target, old_text)
    if not matches:
        raise ValueError('The old_text was not found; call action "list" to see the current notes.')
    clean = _normalize(text)
    if not clean:
        items = [item for item in items if item is not matches[0]]
    else:
        matches[0]['text'] = clean
    if _chars(items, target) > LIMITS[target]:
        raise ValueError(f'{("Facts and preferences" if target == "memory" else "User profile")} allows up to '
                         f'{LIMITS[target]} characters. Shorten it or delete notes.')
    _save(items, data_dir)
    return matches[0] if clean else {'removed': old_text}


@_serialized
def remove(target, old_text, data_dir=None):
    if target not in TARGETS:
        raise ValueError('Unknown memory target: use "memory" or "profile".')
    items = _load(data_dir)
    matches = find(items, target, old_text)
    if not matches:
        raise ValueError('The old_text was not found; call action "list" to see the current notes.')
    gone = {id(item) for item in matches}
    _save([item for item in items if id(item) not in gone], data_dir)
    return len(matches)


@_serialized
def set_enabled(ident, enabled, data_dir=None):
    items = _load(data_dir)
    item = next((entry for entry in items if entry.get('id') == ident), None)
    if item is None:
        raise ValueError('That memory does not exist any more.')
    item['enabled'] = bool(enabled)
    _save(items, data_dir)
    return item


@_serialized
def delete(ident, data_dir=None):
    items = _load(data_dir)
    kept = [entry for entry in items if entry.get('id') != ident]
    if len(kept) == len(items):
        raise ValueError('That memory does not exist any more.')
    _save(kept, data_dir)
    return {'deleted': ident}


@_serialized
def delete_all(data_dir=None):
    items = _load(data_dir)
    _save([], data_dir)
    return {'deleted': len(items)}


@_serialized
def snapshot(data_dir=None):
    items = _load(data_dir)
    return {'items': items, 'limits': dict(LIMITS),
            'chars': {target: _chars(items, target) for target in TARGETS}}


@_serialized
def has_enabled(data_dir=None):
    """True when at least one note is active: without active notes the whole memory part stays out."""
    return any(item.get('enabled') for item in _load(data_dir))


@_serialized
def prompt_section(data_dir=None, history=False, memory=True, learning=False, skills=True):
    """The English block appended at the end of the system prompt. History guidance travels only when past-chat
    search is switched on; memory notes and their guide only when memory is on and at least one note is active.
    The guide only mentions skills when the skills switch is on."""
    items = [item for item in _load(data_dir) if item.get('enabled')] if memory else []
    parts = []
    if history:
        parts.append(GUIDE_HISTORY.rstrip('\n'))
    if items:
        parts.append((GUIDE if learning else GUIDE_MANUAL) if skills else (GUIDE_MEMORY if learning else GUIDE_MEMORY_MANUAL))
        for target, header in (('memory', 'Agent memory (saved with the memory__save tool; keep it current and never store secrets):'),
                               ('profile', 'User profile (saved with the memory__save tool):')):
            lines = [f'- {item["text"]}' for item in items if item['target'] == target]
            if lines:
                parts.append(header + '\n' + '\n'.join(lines))
    return '\n\n'.join(parts)
