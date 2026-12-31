"""Host-side file confinement. Arbitrary host commands require explicit full-PC access."""
import hmac
import json
import os
import re
import secrets
import shutil
import stat
import threading
from pathlib import Path

from runtime_paths import DATA_ROOT
SANDBOX = DATA_ROOT / 'workspaces'
WORKSPACE_FOLDER = 'conversations'
LEGACY_WORKSPACE_FOLDER = 'conversaciones'
WORKSPACE_SUBFOLDERS = {'borradores': 'drafts', 'salidas': 'outputs', 'contexto': 'context'}
CONVERSATION_INDEX = 'conversation-folders.json'
_MIGRATED = set()
_MIGRATION_LOCK = threading.Lock()
_INDEX_LOCK = threading.RLock()
_INDEX_CACHE = {}

PC_PRIVATE_ARGS = frozenset(("_pc_access_key", "_pc_workspace", "pc_access_key", "pc_workspace"))


def split_web_render_target(value):
    """A local web_render path split as URL: a ? inside #fragment is not a query."""
    page, hash_mark, fragment = str(value or '').partition('#')
    page, query_mark, query = page.partition('?')
    return page, (query if query_mark else ''), (fragment if hash_mark else '')


def _is_link_or_junction(path):
    """True for symlinks and Windows directory junctions (Path.is_symlink() is False for junctions)."""
    try:
        return path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction())
    except OSError:
        return False


def _merge_tree(source, destination):
    """Move a legacy tree without overwriting current user files."""
    source, destination = Path(source), Path(destination)
    if not source.exists() or not source.is_dir() or _is_link_or_junction(source) or _is_link_or_junction(destination):
        return
    if not destination.exists():
        if not unsafe_tree_entries(source):
            destination.parent.mkdir(parents=True, exist_ok=True)
            source.rename(destination)
            return
        destination.mkdir(parents=True, exist_ok=True)
    elif not destination.is_dir():
        return
    skipped_link = False
    for item in source.iterdir():
        if _is_link_or_junction(item):
            skipped_link = True
            continue
        if item.is_file():
            try:
                if getattr(item.lstat(), 'st_nlink', 1) > 1:
                    skipped_link = True
                    continue
            except OSError:
                pass
        target = destination / item.name
        if _is_link_or_junction(target):
            skipped_link = True
            continue
        if item.is_dir() and target.is_dir():
            _merge_tree(item, target)
            continue
        if item.is_dir() and not target.exists() and unsafe_tree_entries(item):
            target.mkdir(parents=True, exist_ok=True)
            _merge_tree(item, target)
            skipped_link = True
            continue
        if target.exists():
            stem, suffix = target.stem, target.suffix
            index = 2
            while True:
                candidate = target.with_name(f'{stem}.legacy-{index}{suffix}')
                if not candidate.exists() and not _is_link_or_junction(candidate):
                    target = candidate
                    break
                index += 1
        if item.is_dir() and unsafe_tree_entries(item):
            target.mkdir(parents=True, exist_ok=True)
            _merge_tree(item, target)
            skipped_link = True
            continue
        item.rename(target)
    if not skipped_link:
        try:
            source.rmdir()
        except OSError:
            pass


def migrate_workspace_layout(root):
    """Rename legacy Spanish workspace folders once, preserving every file."""
    root = Path(root).resolve()
    with _MIGRATION_LOCK:
        if root in _MIGRATED:
            return
        current = root / WORKSPACE_FOLDER
        legacy = root / LEGACY_WORKSPACE_FOLDER
        if legacy.exists():
            _merge_tree(legacy, current)
        if current.is_dir() and not _is_link_or_junction(current):
            for conversation in current.iterdir():
                if not conversation.is_dir() or _is_link_or_junction(conversation):
                    continue
                for old, new in WORKSPACE_SUBFOLDERS.items():
                    source, destination = conversation / old, conversation / new
                    if source.exists():
                        _merge_tree(source, destination)
        _MIGRATED.add(root)


def conversation_id(value):
    if (not isinstance(value, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", value)
            or getattr(os.path, "isreserved", lambda _: False)(value)):
        raise ValueError("Invalid conversation identifier. Open the chat and try again.")
    return value


def workspace_signature(secret, chat_id):
    return hmac.digest(secret.encode("utf-8"), ("workspace:" + conversation_id(chat_id)).encode("ascii"), "sha256").hex()


class AccessDenied(PermissionError):
    pass


def unsafe_tree_entries(root, limit=50000):
    """[(path, 'link'|'hardlink')] for links, junctions or hard-linked files under root.

    The tree is walked without following links, so a link is reported rather than entered.  The
    isolation runner and the directory copy/move tools use this to refuse a tree the Sandbox must
    never follow.
    """
    found, seen, pending = [], 0, [Path(root)]
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                seen += 1
                if seen > limit:
                    raise ValueError('The folder has too many entries to verify safely (%d).' % limit)
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                    found.append((entry.path, 'link'))
                elif entry.is_dir(follow_symlinks=False):
                    pending.append(Path(entry.path))
                elif os.stat(entry.path, follow_symlinks=False).st_nlink > 1:
                    # Windows' DirEntry.stat reports st_nlink=0 here, unlike os.stat.
                    found.append((entry.path, 'hardlink'))
    return found


class AccessPolicy:
    def __init__(self, root=SANDBOX):
        self.root = Path(os.path.abspath(root))
        self.mode = 'sandbox'
        self.lock = threading.Lock()
        self._check_links(self.root)
        self.root.mkdir(parents=True, exist_ok=True)
        if self.root == Path(SANDBOX).resolve():
            migrate_workspace_layout(self.root)

    @staticmethod
    def _check_links(path):
        for component in (*reversed(path.parents), path):
            try:
                info = component.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise AccessDenied('Sandbox: symlinks and junctions are not allowed.')
            if stat.S_ISREG(info.st_mode) and getattr(info, 'st_nlink', 1) > 1:
                raise AccessDenied('Sandbox: hard-linked files are not allowed.')

    @property
    def workspaces(self):
        return self.root / WORKSPACE_FOLDER

    def for_conversation(self, chat_id):
        cid = conversation_id(chat_id)
        policy = AccessPolicy(self.workspaces / cid)
        # Temporary chats are indexed too: if one is promoted to a saved chat, deleting its folder
        # must delete the conversation. A temporary chat without a session never deletes anything.
        self.register_conversation(cid)
        return policy

    def _index_state(self):
        """Folders that belonged to conversations, kept beside conversations/ (not inside it)."""
        path = self.root / CONVERSATION_INDEX
        key = os.path.normcase(str(self.root))
        with _INDEX_LOCK:
            try:
                mtime = path.stat().st_mtime_ns
            except OSError:
                mtime = None
            cached = _INDEX_CACHE.get(key)
            if cached and cached[0] == mtime:
                return cached[1]
            state = {'conversations': set(), 'pending_removal': set()}
            try:
                raw = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError, TypeError):
                raw = None
            if isinstance(raw, dict):
                for field in state:
                    values = raw.get(field)
                    if isinstance(values, list):
                        state[field] = {value for value in values
                                         if isinstance(value, str) and re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,79}', value)
                                         }
            _INDEX_CACHE[key] = (mtime, state)
            return state

    def _save_index_state(self, state):
        path = self.root / CONVERSATION_INDEX
        payload = {'version': 1, **{field: sorted(values) for field, values in state.items()}}
        tmp = path.with_name(path.name + '.tmp-' + secrets.token_hex(4))
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding='utf-8')
        os.replace(tmp, path)
        _INDEX_CACHE[os.path.normcase(str(self.root))] = (path.stat().st_mtime_ns, state)

    def register_conversation(self, chat_id):
        """Remember that this conversation had a sandbox folder (so its later absence is meaningful)."""
        cid = conversation_id(chat_id)
        with _INDEX_LOCK:
            state = self._index_state()
            if cid in state['conversations'] and cid not in state['pending_removal']:
                return
            state['conversations'].add(cid)
            state['pending_removal'].discard(cid)
            self._save_index_state(state)

    def forget_conversation(self, chat_id):
        cid = conversation_id(chat_id)
        with _INDEX_LOCK:
            state = self._index_state()
            if cid not in state['conversations']:
                return
            state['conversations'].discard(cid)
            self._save_index_state(state)

    def mark_pending_removal(self, chat_id):
        """A deleted chat whose folder could not be removed yet (locked by a running process)."""
        cid = conversation_id(chat_id)
        with _INDEX_LOCK:
            state = self._index_state()
            if cid in state['pending_removal'] and cid not in state['conversations']:
                return
            state['conversations'].discard(cid)
            state['pending_removal'].add(cid)
            self._save_index_state(state)

    def clear_pending_removal(self, chat_id):
        cid = conversation_id(chat_id)
        with _INDEX_LOCK:
            state = self._index_state()
            if cid not in state['pending_removal']:
                return
            state['pending_removal'].discard(cid)
            self._save_index_state(state)

    def registered_conversations(self):
        with _INDEX_LOCK:
            return set(self._index_state()['conversations'])

    def pending_removals(self):
        with _INDEX_LOCK:
            return set(self._index_state()['pending_removal'])

    def scan_conversation_folders(self, keep=None):
        """Register folders already on disk (upgrades) so deleting them later is noticed."""
        found = []
        try:
            with os.scandir(self.workspaces) as entries:
                for entry in entries:
                    try:
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    name = entry.name
                    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,79}', name):
                        continue
                    if keep is not None and not keep(name):
                        continue
                    found.append(name)
        except OSError:
            return
        with _INDEX_LOCK:
            state = self._index_state()
            changed = False
            for cid in found:
                if cid not in state['conversations'] or cid in state['pending_removal']:
                    state['conversations'].add(cid)
                    state['pending_removal'].discard(cid)
                    changed = True
            if changed:
                self._save_index_state(state)

    def conversation_workspace_path(self, chat_id):
        return self.workspaces / conversation_id(chat_id)

    def conversation_workspace_state(self, chat_id):
        """'present', 'missing' or 'unknown' (an unreadable folder must never delete a chat)."""
        path = self.conversation_workspace_path(chat_id)
        try:
            info = os.stat(path)
        except FileNotFoundError:
            return 'missing'
        except OSError:
            return 'unknown'
        return 'present' if stat.S_ISDIR(info.st_mode) else 'missing'

    def conversation_workspace_exists(self, chat_id):
        return self.conversation_workspace_state(chat_id) == 'present'

    def remove_conversation(self, chat_id):
        """Delete a conversation's isolated sandbox folder and all files inside it.
        Never touches external project folders and never follows symlinks or junctions."""
        import time
        cid = conversation_id(chat_id)
        base = self.workspaces.resolve()
        target = self.workspaces / cid
        try:
            info = target.lstat()
        except FileNotFoundError:
            return False
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            return False
        resolved = target.resolve()
        base_norm = os.path.normcase(str(base))
        resolved_norm = os.path.normcase(str(resolved))
        try:
            inside = os.path.commonpath([base_norm, resolved_norm]) == base_norm and resolved_norm != base_norm
        except ValueError:
            inside = False
        if not inside:
            return False

        def _on_rm_error(func, path, exc_info):
            # Only read-only files are retried here; a folder held open by a process must fail
            # loudly so the caller can close that process and retry later instead of claiming
            # the workspace was removed while an empty folder stays behind.
            error = exc_info[1] if isinstance(exc_info, tuple) else exc_info
            if not isinstance(error, PermissionError):
                raise error
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            func(path)

        for attempt in range(3):
            try:
                shutil.rmtree(target, onerror=_on_rm_error)
                return not target.exists()
            except FileNotFoundError:
                return True
            except PermissionError:
                if attempt == 2:
                    raise
                time.sleep(0.15)
        return not target.exists()

    def snapshot(self):
        with self.lock:
            return {'mode': self.mode, 'root': str(self.root),
                    'shell_available': self.mode == 'full_pc', 'kind': 'file-sandbox',
                    'workspaces': str(self.workspaces)}

    def set_mode(self, mode):
        if mode not in ('sandbox', 'full_pc'):
            raise ValueError('Invalid access mode.')
        with self.lock:
            self.mode = mode
        return self.snapshot()

    def path(self, value, full_access=False, campo='path'):
        if not isinstance(value, str) or not value.strip() or '\x00' in value:
            # Nombre del campo en el mensaje: fs_copy usa desde/destino y un "path debe contener
            # una ruta" deja al modelo relanzando la misma llamada vacia.
            raise ValueError('%s must contain a path.' % campo)
        value = os.path.expanduser(value)
        # Old conversations may still reference the Spanish workspace subfolders.
        first, separator, rest = value.replace('\\', '/').partition('/')
        if separator and first in WORKSPACE_SUBFOLDERS:
            value = WORKSPACE_SUBFOLDERS[first] + '/' + rest
        if full_access:
            posix_norm = value.replace('\\', '/')
            if posix_norm == '/tmp' or posix_norm.startswith('/tmp/'):
                # Linux-style /tmp from model transcripts means system temp on Windows, not C:\\tmp on drive root.
                import tempfile
                suffix = posix_norm[5:] if posix_norm.startswith('/tmp/') else ''
                value = str(Path(tempfile.gettempdir()) / suffix) if suffix else tempfile.gettempdir()
            elif posix_norm.startswith('/workspace/'):
                value = str(Path(self.root) / posix_norm[len('/workspace/'):])
            return Path(os.path.abspath(value if os.path.isabs(value) else self.root / value))
        if value[:1] in ('/', '\\') and value[:2] not in ('//', '\\\\') and value.strip('/\\'):
            # "/flowtrack.html" is a Linux habit, not a Windows location: inside the isolated folder it
            # can only mean "here". Rejecting it ended long file writes for nothing (seen 2026-11-10).
            # Drive, network and parent (..) paths remain rejected below.
            value = value.lstrip('/\\')
        drive, tail = os.path.splitdrive(value)
        if value.startswith(('\\\\', '//', '\\', '/')):
            # Decir donde SI se puede escribir: sin eso el modelo reintenta la misma ruta
            # o, peor, narra el escrito como si hubiera ocurrido.
            example = Path(value.replace('\\', '/')).name or 'file.txt'
            raise AccessDenied(f'Sandbox: "{value}" is an absolute path. Use a path relative to the '
                               f'working folder, e.g. "{example}" (writes inside {self.root}).')
        if drive and not os.path.isabs(value):
            raise AccessDenied(f'Sandbox: "{value}" contains a drive letter or stream colon. '
                               f'Write inside {self.root} using a relative path.')
        raw = Path(value)
        for part in raw.parts:
            if part == raw.anchor or part in ('.', '..'):
                continue
            if ':' in part or getattr(os.path, 'isreserved', lambda p: False)(part):
                raise AccessDenied(f'Sandbox: "{value}" contains a drive letter or reserved name. '
                                   f'Write inside {self.root} using a relative path.')
        candidate = Path(os.path.abspath(raw if raw.is_absolute() else self.root / raw))
        root = os.path.normcase(str(self.root))
        try:
            inside = os.path.commonpath([root, os.path.normcase(str(candidate))]) == root
        except ValueError:
            inside = False
        if not inside:
            raise AccessDenied(f'Sandbox: "{value}" is outside the working folder ({self.root}). '
                               f'Enable Full-PC access in the interface to work outside it.')
        self._check_links(candidate)
        return candidate

    def check_tool(self, name, args, full_access=False):
        import core_lock
        if name == 'fs_copy':
            # Dos rutas en la misma llamada: ambas pasan por el mismo confine, si no el modelo
            # podria leer fuera de la carpeta de trabajo "copiando" hacia dentro.
            src = next((args.get(k) for k in ('desde', 'source', 'src', 'from') if args.get(k) is not None), None)
            dst = next((args.get(k) for k in ('destino', 'destination', 'dest', 'to') if args.get(k) is not None), None)
            core_lock.check_read(self.path(src, full_access, 'source'))
            core_lock.check_write(self.path(dst, full_access, 'destination'))
        elif name in ('fs_write', 'fs_edit'):
            core_lock.check_write(self.path(args.get('path') or '.', full_access))
        elif name == 'web_render':
            # ?query and #fragment address state inside the same page, not another file.
            page, _query, _fragment = split_web_render_target(args.get('path'))
            page = page or '.'
            core_lock.check_read(self.path(page, full_access))
        elif name in ('fs_list', 'fs_read', 'doc_read', 'fs_search'):
            core_lock.check_read(self.path(args.get('path') or '.', full_access))
        elif name == 'fs_manage':
            # stat only reads; every other action changes the path (and the destination of a copy or move).
            source = self.path(args.get('path'), full_access)
            core_lock.check_read(source) if args.get('action') == 'stat' else core_lock.check_write(source)
            if args.get('destination'):core_lock.check_write(self.path(args.get('destination'), full_access))
        elif name == 'file_history':
            src_path = self.path(args.get('path'), full_access)
            core_lock.check_read(src_path)
            if args.get('destination'):
                core_lock.check_write(self.path(args.get('destination'), full_access, 'destination'))
            elif args.get('revision'):
                core_lock.check_write(src_path)
        elif name in ('project_map', 'code_check'):
            core_lock.check_read(self.path(args.get('path') or '.', full_access))
        # shell_run is permitted here only because the worker itself enforces
        # the verified OS-isolated runner when no full-access key is present.
