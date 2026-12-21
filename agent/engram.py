"""Qwen4's per-layer embedding table (the "engram") and the split files that carry it.

Unsloth's Qwen4 quants are two files: the model with its MTP head, and the table (`per_layer_token_embd`),
a lookup table of 11-21 GB that llama.cpp can read from disk on demand instead of keeping it in VRAM.
Nothing here reads weights: only GGUF headers.
"""
from functools import lru_cache
from pathlib import Path
import os
import re

PART = re.compile(r'^(?P<base>.+)-(?P<part>\d{5})-of-(?P<total>\d{5})\.gguf$', re.I)
TABLE_TENSOR = 'per_layer_token_embd'


def _meta(path):
    from gguf_catalog import inspect
    return inspect(Path(path))['metadata']


def has_table(path):
    """True when the model has a per-layer embedding table (Qwen4's engram)."""
    meta = _meta(path)
    arch = str(meta.get('general.architecture') or '')
    return bool(meta.get(arch + '.embedding_length_per_layer_input') or meta.get(arch + '.ple.layers'))


def ngram_table(path):
    """True for Qwen4's n-gram table, which older llama.cpp builds do not know."""
    meta = _meta(path)
    arch = str(meta.get('general.architecture') or '')
    return bool(meta.get(arch + '.ple.ngram_size'))


def parts(path):
    """The split files of `path` (the model itself first), or [path] when it is not split."""
    path = Path(path)
    match = PART.match(path.name)
    if not match:
        return [path]
    total = int(match['total'])
    return [path.with_name('%s-%05d-of-%05d.gguf' % (match['base'], index, total)) for index in range(1, total + 1)]


def total_size(path):
    """Bytes on disk of the model and every other part of it that is there (a split model is several files)."""
    size = 0
    for item in parts(path):
        try:
            size += item.stat().st_size
        except OSError:
            pass
    return size


def display_stem(path):
    """The file name without .gguf, and without -00001-of-0000N for a split model."""
    match = PART.match(Path(path).name)
    return match['base'] if match else Path(path).stem


def is_later_part(path):
    """True for the second and later files of a split model (the first one stands for the model)."""
    match = PART.match(Path(path).name)
    return bool(match) and int(match['part']) != 1


def first_part(path):
    """The file that stands for the model: the first part of a split model when another part was picked and the first
    one is beside it, else `path` as given (whatever is missing, the engine says so in its own words at load)."""
    path = Path(path)
    if is_later_part(path):
        first = parts(path)[0]
        if first.is_file():
            return first
    return path


def split_summary(path):
    """{'parts': how many files the model is in, 'missing': the names of the ones not beside it} (information for
    the panel; nothing is refused for it)."""
    files = parts(path)
    return {'parts': len(files), 'missing': [item.name for item in files if not item.is_file()]}


@lru_cache(maxsize=64)
def _part_bytes(path, size, modified):
    from gguf_reader import GGUFFile
    try:
        gguf = GGUFFile(Path(path), skip_tokenizer=True)
    except (OSError, ValueError, KeyError, EOFError, OverflowError):
        return 0, False, 0
    from gguf_catalog import _expert
    total, experts, table = 0, 0, False
    for tensor in gguf.tensors:
        expected = tensor.expected_bytes()
        if expected:
            total += expected
            if _expert.search(tensor.name):
                experts += expected
        if TABLE_TENSOR in tensor.name:
            table = True
    return total, table, experts


@lru_cache(maxsize=64)
def _table_in(path, size, modified):
    """Bytes of the table inside one file (a single-file Qwen4 quant carries it next to the model)."""
    from gguf_reader import GGUFFile
    try:
        gguf = GGUFFile(Path(path), skip_tokenizer=True)
    except (OSError, ValueError, KeyError, EOFError, OverflowError):
        return 0
    return sum(tensor.expected_bytes() or 0 for tensor in gguf.tensors if TABLE_TENSOR in tensor.name)


def describe(path):
    """The table and the other parts of a split model: their bytes, whether they are the table, what is missing."""
    path = Path(path)
    files = parts(path)
    table_bytes = other_bytes = other_experts = 0
    missing = []
    for item in files[1:]:
        if not item.is_file():
            missing.append(item.name)
            continue
        stat = item.stat()
        size, is_table, experts = _part_bytes(str(item), stat.st_size, stat.st_mtime_ns)
        if is_table:
            table_bytes += size
        else:
            other_bytes += size
            other_experts += experts
    # A table inside the model file itself: its bytes are in the model's own weights, read from disk on demand too.
    main_table = 0
    if has_table(path):
        try:
            stat = path.stat()
            main_table = _table_in(str(path), stat.st_size, stat.st_mtime_ns)
        except OSError:
            pass
    return {'table': has_table(path), 'ngram': ngram_table(path), 'parts': len(files), 'missing': missing,
            'table_bytes': table_bytes + main_table, 'main_table_bytes': main_table, 'other_bytes': other_bytes,
            'other_expert_bytes': other_experts}


@lru_cache(maxsize=128)
def _holds_table(path, size, modified):
    """True when this GGUF carries the per-layer table (the model's own part, or a file published as another
    version of it)."""
    try:
        from gguf_reader import GGUFFile
        return any(TABLE_TENSOR in tensor.name for tensor in GGUFFile(Path(path), skip_tokenizer=True).tensors)
    except (OSError, ValueError, KeyError, EOFError, OverflowError):
        return False


def holds_table(path):
    path = Path(path)
    try:
        stat = path.stat()
    except OSError:
        return False
    return _holds_table(str(path), stat.st_size, stat.st_mtime_ns)


def table_part(path):
    """The part of this split model that holds the table, or None.  Only the other parts count: a table inside
    the model file itself cannot be swapped."""
    path = Path(path)
    for item in parts(path)[1:]:
        if holds_table(item):
            return item
    for item in parts(path)[1:]:              # its own table set aside by apply_parts()
        if item.with_name(item.name + BACKUP_SUFFIX).is_file():
            return item
    return None


BACKUP_SUFFIX = '.vagent-default'


def table_files(weight):
    """Every file next to `weight` that holds the per-layer table: [{'path', 'name', 'size', 'own'}].

    The model's own part first; then every GGUF of its folder and of its subfolders (`.gguf_file` too: the Hub
    publishes tables that way so they are not taken for a model) whose header holds the table.  Only the header
    decides, never the file name: a table downloaded or renamed to anything is still found."""
    weight = Path(weight)
    own = table_part(weight)
    found = []
    seen = set()
    if own is None and not has_table(weight):
        return found                       # a model without the table: nothing to choose
    if own is not None:
        backup = own.with_name(own.name + BACKUP_SUFFIX)
        # With another table in place, the model's own one is the copy kept beside it, not the link in use.
        target = backup if backup.is_file() else own
        if target.is_file():
            found.append({'path': str(target), 'name': target.name, 'size': target.stat().st_size, 'own': True})
            seen.add(os.path.normcase(str(target)))
        if backup.is_file():
            seen.add(os.path.normcase(str(own)))      # the link in use is not a choice of its own
    try:
        folders = [weight.parent] + [item for item in weight.parent.iterdir() if item.is_dir()][:20]
    except OSError:
        folders = [weight.parent]
    for folder in folders:
        try:
            entries = sorted(folder.iterdir())[:200]
        except OSError:
            continue
        for item in entries:
            low = item.name.lower()
            if not item.is_file() or not low.endswith(('.gguf', '.gguf_file')):
                continue
            if os.path.normcase(str(item)) in seen or os.path.normcase(str(item)) == os.path.normcase(str(weight)):
                continue
            if not holds_table(item):
                continue
            seen.add(os.path.normcase(str(item)))
            found.append({'path': str(item), 'name': str(item.relative_to(weight.parent)), 'size': item.stat().st_size,
                          'own': False})
    return found


def table_choice(weight, chosen=''):
    """What the panel shows for this model's table: whether it has one, which file is in use and what else is
    next to it.  `chosen` is the saved choice ('' = the one the model came with)."""
    part = table_part(weight) if weight else None
    return {'available': part is not None, 'part': str(part) if part is not None else '',
            'current': str(chosen or ''), 'files': table_files(weight) if part is not None else []}


def apply_parts(main, chosen):
    """Leave the other parts of this split model as `chosen`, or as the model's own again (chosen empty).

    `chosen` are files of any name, in any folder: each one takes the place of the next part the model expects
    (`<base>-00002-of-0000N.gguf`, …), as a hard link, so nothing is copied and nothing is moved.  What the model
    came with is never lost: it stays beside it as `<part>.vagent-default`.  Returns {'parts': {name: source},
    'restored': [names]}."""
    main = Path(main)
    expected = list(parts(main)[1:])
    chosen = [Path(item) for item in (chosen or []) if str(item).strip()]
    done, restored = {}, []
    for index, part in enumerate(expected):
        backup = part.with_name(part.name + BACKUP_SUFFIX)
        source = chosen[index] if index < len(chosen) else None
        if source is not None and os.path.normcase(str(source)) == os.path.normcase(str(part)):
            source = None
        if source is None:                        # the part the model came with
            if backup.is_file():
                if part.exists():
                    part.unlink()
                backup.rename(part)
                restored.append(part.name)
            continue
        if not source.is_file():
            raise ValueError('Ese shard ya no está en su carpeta: %s' % source)
        if part.exists():
            if not backup.is_file():
                part.rename(backup)                # the model's own part, kept
            else:
                part.unlink()                      # a link made earlier
        try:
            os.link(source, part)
        except OSError as error:
            if backup.is_file() and not part.exists():
                backup.rename(part)
            raise ValueError('No se pudo enlazar ese shard con la carpeta del modelo (¿otra unidad?): %s' % error) from None
        done[part.name] = str(source)
    return {'parts': done, 'restored': restored}


def llama_arguments(path, options, help_text):
    """Keep the table off the GPU and read it from disk on demand, unless the user placed it themselves."""
    if not has_table(path):
        return []
    options = options or {}
    help_text = help_text or ''
    args = []
    if not options.get('override_tensor') and '--ple-placement' not in help_text and ('-ot,' in help_text or '--override-tensor' in help_text):
        args += ['-ot', TABLE_TENSOR + '=CPU']
    if not options.get('load_mode') and not options.get('no_mmap') and '--load-mode' in help_text:
        args += ['--load-mode', 'mmap']
    # The table's place (engine options: SSD or RAM) is the user's when chosen; else it stays on the SSD.
    if not options.get('lazy_mode') and options.get('ple_placement') is None and '--lazy-mode' in help_text:
        args += ['--lazy-mode', 'on']
    return args



