"""Combined models: a main part and a second part of any model published in two shards, put together under a name.

The user picks the two files (a main model in Mini or Nano, a per-layer n-gram table in Q8_0 or IQ4_NL, or the two
halves of any split model) and names the result.  Nothing is copied or renamed: the two files are hard-linked, with
the names a split model needs (`<id>-00001-of-00002.gguf`, `<id>-00002-of-00002.gguf`), into a hidden folder beside
the main part, and that first link is registered like any model.  Every engine then loads it as an ordinary split
model.  Which files are parts is read from their GGUF header (`split.no` / `split.count`), never from their names,
and whether a pair works together is the engine's answer when it loads.
"""
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import shutil
import threading
import unicodedata

from runtime_paths import DATA_ROOT

STORE = DATA_ROOT / 'combined-models.json'
LINK_FOLDER = '.v-agent-combinaciones'
SUFFIXES = ('.gguf', '.gguf_file')
LOCK = threading.Lock()


def _read():
    try:
        data = json.loads(STORE.read_text(encoding='utf-8'))
        return [item for item in data if isinstance(item, dict) and item.get('id')] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write(items):
    from ui_preferences import atomic_json
    STORE.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(STORE, items)


@lru_cache(maxsize=512)
def _header(path, size, modified):
    from gguf_reader import GGUFFile
    try:
        gguf = GGUFFile(Path(path), skip_tokenizer=True)
        meta = gguf.metadata
    except Exception:  # not a GGUF, or a damaged one: simply not offered
        return None
    count, index = meta.get('split.count'), meta.get('split.no')
    if not isinstance(count, int) or not isinstance(index, int) or count < 2:
        return None
    arch = meta.get('general.architecture')
    # A part that holds only the per-layer n-gram table starts with it (the same test the model browser makes on
    # the Hub, model_hub._mark_tables).
    table = bool(gguf.tensors) and 'per_layer_token_embd' in gguf.tensors[0].name
    return {'index': index, 'count': count, 'architecture': arch if isinstance(arch, str) else '',
            'name': str(meta.get('general.name') or '') if index == 0 else '', 'table': table}


def part_header(path):
    """{'index', 'count', 'architecture', 'name', 'table'} of a split GGUF part, or None for anything else."""
    path = Path(path)
    try:
        stat = path.stat()
    except OSError:
        return None
    return _header(str(path), stat.st_size, stat.st_mtime_ns) if path.is_file() else None


def folder_path(value):
    """'C:' alone means the current folder of drive C, not its root: a part at the root of a drive came back as
    'C:name.gguf'.  A drive letter alone is its root, and 'C:name' is 'C:\\name'."""
    value = str(value or '').strip()
    if re.fullmatch(r'[A-Za-z]:', value):
        return value + os.sep
    if re.match(r'[A-Za-z]:[^\\/]', value):
        return value[:2] + os.sep + value[2:]
    return value


def candidates(folders, limit=3000, depth=2, shallow=()):
    """The split parts found in `folders` (and `depth` levels of subfolders) and in the `shallow` folders (only the
    folder itself: the folder of a single model, which may be the root of a drive): {'first': [...], 'second': [...]}.

    Each entry: {'path', 'file', 'folder', 'size', 'count', 'index', 'table', 'architecture', 'name'}.  The first parts
    are the ones whose header says part 1; every other part (an n-gram table published apart included) is a second
    part."""
    first, second, seen, checked = [], [], set(), 0
    for folder, deepest in [(f, depth) for f in folders] + [(f, 0) for f in shallow]:
        root = Path(folder_path(folder))
        if not root.is_dir() or LINK_FOLDER in root.parts:
            continue
        stack = [(root, 0)]
        while stack and checked < limit:
            current, level = stack.pop()
            try:
                entries = sorted(current.iterdir(), key=lambda item: item.name.lower())
            except OSError:
                continue
            for item in entries:
                if item.name == LINK_FOLDER or item.name.startswith('.'):
                    continue
                if item.is_dir():
                    if level < deepest:
                        stack.append((item, level + 1))
                    continue
                if not item.name.lower().endswith(SUFFIXES):
                    continue
                key = os.path.normcase(str(item.resolve()))
                if key in seen:
                    continue
                seen.add(key)
                checked += 1
                header = part_header(item)
                if not header:
                    continue
                entry = {'path': str(item), 'file': item.name, 'folder': str(item.parent),
                         'size': item.stat().st_size, 'count': header['count'], 'index': header['index'],
                         'table': header.get('table', False), 'architecture': header['architecture'], 'name': header['name']}
                (first if header['index'] == 0 else second).append(entry)
    return {'first': first, 'second': second}


def _slug(name):
    text = unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode().lower()
    return re.sub('[^a-z0-9]+', '-', text).strip('-')[:48] or 'combinado'


def _hide(folder):
    if os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(str(folder), 0x2)
        except (OSError, AttributeError):
            pass


def _link(source, link):
    """A hard link, or a symbolic link where a hard link cannot be made (the part is on another disk): neither copies
    anything.  Only when Windows refuses both is its own reason given."""
    try:
        os.link(source, link)
        return
    except OSError as error:
        hard = error
    try:
        os.symlink(os.path.abspath(source), link)
    except OSError as error:
        reasons = ' / '.join(dict.fromkeys((getattr(e, 'strerror', '') or str(e)).strip() for e in (hard, error)))
        # A fixed sentence the interface translates, then Windows' own words (already in the system language).
        raise ValueError('Windows no dejó enlazar las dos partes (ni con enlace duro ni con enlace simbólico). '
                         + Path(source).name + ': ' + reasons) from None


def _links(main, second, ident):
    """Links of the two parts with a split model's names, in a hidden folder beside the main part."""
    root = Path(main).parent / LINK_FOLDER
    folder = root / ident
    folder.mkdir(parents=True, exist_ok=True)
    _hide(root)
    first = folder / f'{ident}-00001-of-00002.gguf'
    other = folder / f'{ident}-00002-of-00002.gguf'
    for link, source in ((first, main), (other, second)):
        if link.exists() or link.is_symlink():
            link.unlink()
        try:
            _link(source, link)
        except ValueError:
            shutil.rmtree(folder, ignore_errors=True)
            raise
    return first


def _forget_registration(link):
    """The model registered for a combination's first link: its config, its prepared files and its profiles."""
    import model_import
    existing = model_import._existing(Path(link), combination=True) if Path(link).exists() else None
    if not existing:
        return
    config = Path(existing['config'])
    try:
        cfg = json.loads(config.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        cfg = {}
    if not cfg.get('_val_combination'):
        return
    model_id = existing['id']
    config.unlink(missing_ok=True)
    asset = model_import.ASSETS / model_id
    if asset.is_dir() and asset.resolve().is_relative_to(model_import.ASSETS.resolve()):
        shutil.rmtree(asset, ignore_errors=True)
    try:
        profiles = json.loads(model_import.PROFILES.read_text(encoding='utf-8'))
        if model_id in (profiles.get('models') or {}):
            profiles['models'].pop(model_id)
            model_import._atomic_json(model_import.PROFILES, profiles)
    except (OSError, ValueError):
        pass


def listing():
    """The saved combinations, each with whether its two files are still there."""
    items = []
    for item in _read():
        parts = item.get('parts') or []
        sizes = []
        for part in parts:
            try:
                sizes.append(Path(part).stat().st_size)
            except OSError:
                sizes.append(0)
        items.append({**item, 'sizes': sizes, 'missing': [Path(p).name for p in parts if not Path(p).is_file()]})
    return items


def save(name, main, second, ident=None):
    """Create (or, with `ident`, change) a combination and register it.  Returns the saved entry with its model id."""
    name = str(name or '').strip()[:120]
    if not name:
        raise ValueError('Escribe un nombre para el modelo combinado.')
    main, second = Path(folder_path(main)) if main else Path(''), Path(folder_path(second)) if second else Path('')
    for path in (main, second):
        if not str(path) or not path.is_file():
            raise ValueError('El archivo elegido no existe: ' + (str(path) or '—'))
    import model_import
    with LOCK:
        items = _read()
        previous = next((item for item in items if item['id'] == ident), None) if ident else None
        if previous:
            _remove_files(previous)
            items = [item for item in items if item['id'] != ident]
        base = _slug(name)
        new_id, suffix = base, 2
        taken = {item['id'] for item in items}
        while new_id in taken:
            new_id, suffix = f'{base}-{suffix}', suffix + 1
        link = _links(main, second, new_id)
        try:
            result = model_import.register_local_model(str(link), name, combination=True)
        except Exception:
            shutil.rmtree(link.parent, ignore_errors=True)
            raise
        entry = {'id': new_id, 'name': name, 'parts': [str(main), str(second)], 'link': str(link),
                 'model': result['model']['id']}
        items.append(entry)
        _write(items)
        return entry


def _remove_files(item):
    link = Path(item.get('link') or '')
    if str(link) and link.name.endswith('.gguf'):
        _forget_registration(link)
        folder = link.parent
        if folder.parent.name == LINK_FOLDER and folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)   # only links: the two files themselves are untouched
            try:
                folder.parent.rmdir()
            except OSError:
                pass


def delete(ident):
    with LOCK:
        items = _read()
        item = next((entry for entry in items if entry['id'] == ident), None)
        if item is None:
            raise ValueError('Ese modelo combinado ya no existe.')
        _remove_files(item)
        _write([entry for entry in items if entry['id'] != ident])
