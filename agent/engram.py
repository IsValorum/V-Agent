"""Qwen4's per-layer embedding table (the "engram") and the split files that carry it.

Unsloth's Qwen4 quants are two files: the model with its MTP head, and the table (`per_layer_token_embd`),
a lookup table of 11-21 GB that llama.cpp can read from disk on demand instead of keeping it in VRAM.
Nothing here reads weights: only GGUF headers.
"""
from functools import lru_cache
from pathlib import Path
import re
import subprocess

PART = re.compile(r'^(?P<base>.+)-(?P<part>\d{5})-of-(?P<total>\d{5})\.gguf$', re.I)
TABLE_TENSOR = 'per_layer_token_embd'
# The n-gram table and its heads came with Qwen4 (llama.cpp b12969, ggml-org/llama.cpp#33626).
MIN_LLAMA_BUILD = 12969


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


@lru_cache(maxsize=64)
def _part_bytes(path, size, modified):
    from gguf_reader import GGUFFile
    try:
        gguf = GGUFFile(Path(path), skip_tokenizer=True)
    except (OSError, ValueError, KeyError, EOFError, OverflowError):
        return 0, False
    total, table = 0, False
    for tensor in gguf.tensors:
        expected = tensor.expected_bytes()
        if expected:
            total += expected
        if TABLE_TENSOR in tensor.name:
            table = True
    return total, table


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
    table_bytes = other_bytes = 0
    missing = []
    for item in files[1:]:
        if not item.is_file():
            missing.append(item.name)
            continue
        stat = item.stat()
        size, is_table = _part_bytes(str(item), stat.st_size, stat.st_mtime_ns)
        if is_table:
            table_bytes += size
        else:
            other_bytes += size
    # A table inside the model file itself: its bytes are in the model's own weights, read from disk on demand too.
    main_table = 0
    if has_table(path):
        try:
            stat = path.stat()
            main_table = _table_in(str(path), stat.st_size, stat.st_mtime_ns)
        except OSError:
            pass
    return {'table': has_table(path), 'ngram': ngram_table(path), 'parts': len(files), 'missing': missing,
            'table_bytes': table_bytes + main_table, 'main_table_bytes': main_table, 'other_bytes': other_bytes}


def llama_arguments(path, options, help_text):
    """Keep the table off the GPU and read it from disk on demand, unless the user placed it themselves."""
    if not has_table(path):
        return []
    options = options or {}
    help_text = help_text or ''
    args = []
    if not options.get('override_tensor') and ('-ot,' in help_text or '--override-tensor' in help_text):
        args += ['-ot', TABLE_TENSOR + '=CPU']
    if not options.get('load_mode') and not options.get('no_mmap') and '--load-mode' in help_text:
        args += ['--load-mode', 'mmap']
    # The table's place (engine options: SSD or RAM) is the user's when chosen; else it stays on the SSD.
    if not options.get('lazy_mode') and options.get('ple_placement') is None and '--lazy-mode' in help_text:
        args += ['--lazy-mode', 'on']
    return args


@lru_cache(maxsize=8)
def _version(path, size, modified):
    try:
        run = subprocess.run([path, '--version'], capture_output=True, text=True, encoding='utf-8', errors='replace',
                             timeout=20, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r'build (\d+)', run.stdout + run.stderr)
    return int(match.group(1)) if match else None


def llama_build(exe):
    """The llama.cpp build number of `exe`, or None when it cannot be read."""
    exe = Path(exe)
    try:
        stat = exe.stat()
    except OSError:
        return None
    return _version(str(exe), stat.st_size, stat.st_mtime_ns)


def needs_newer_llama(path, exe):
    """(installed build, minimum) when the model needs a newer llama.cpp than `exe`, else None."""
    if not ngram_table(path):
        return None
    build = llama_build(exe)
    if build is None or build >= MIN_LLAMA_BUILD:
        return None
    return build, MIN_LLAMA_BUILD


def llama_build_message(build, minimum):
    return ('Este modelo usa la tabla n-gram de Qwen4, que necesita llama.cpp b%d o superior; el motor instalado '
            'es b%d. Actualiza el motor en Ajustes → General → Motor.' % (minimum, build))
