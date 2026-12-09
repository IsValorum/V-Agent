"""KV cache contracts of the installed engines; dynamically discovers formats from --help."""
from functools import lru_cache
import json
from pathlib import Path
import re
from draft_settings import argument
from model_import import _atomic_json

FORMATS = {
    'fp16': ('FP16', '16 bits; mayor precisión y consumo de memoria.'),
    'bf16': ('BF16', '16 bits en coma flotante (BF16).'),
    'f32': ('F32', '32 bits; máxima precisión y mayor consumo de memoria.'),
    'f8_e4m3': ('FP8 (E4M3)', '8 bits en coma flotante; reduce el consumo de memoria.'),
    'fp8': ('FP8', '8 bits en coma flotante; reduce el consumo de VRAM.'),
    'fp4': ('FP4', '4 bits en coma flotante; mínimo consumo de memoria.'),
    'nvfp4': ('NVFP4', '4 bits en coma flotante de NVIDIA (GPU RTX 30 o posterior); cerca de la mitad de memoria que Q8_0.'),
    'q8_0': ('Q8_0', '8 bits para claves y valores; reduce el consumo de memoria.'),
    'q5_1': ('Q5_1', '5 bits (Q5_1); equilibrio intermedio de memoria y precisión.'),
    'q5_0': ('Q5_0', '5 bits (Q5_0); equilibrio intermedio de memoria y precisión.'),
    'q4_1': ('Q4_1', '4 bits (Q4_1); menor consumo de memoria.'),
    'q4_0': ('Q4_0', '4 bits con rotación Hadamard; menor memoria y precisión.'),
    'iq4_nl': ('IQ4_NL', '4 bits no lineal (IQ4_NL); menor memoria con mejor precisión que Q4_0.'),
    'int8': ('INT8', 'Claves y valores de 8 bits; implementación propia de esta arquitectura.'),
    'int8k': ('INT8K', 'Claves de 8 bits y valores FP16; consumo intermedio.'),
    'k8v4': ('K8V4', 'Claves INT8 y valores Q4_0; formato híbrido.'),
}

_RUST_TO_CANON = {'f16': 'fp16', 'q8': 'q8_0', 'q4': 'q4_0'}
_CANON_TO_RUST = {'fp16': 'f16', 'f16': 'f16', 'q8_0': 'q8', 'q4_0': 'q4'}
_LLAMA_TO_CANON = {'f16': 'fp16'}
_CANON_TO_LLAMA = {'fp16': 'f16'}


def format_meta(key):
    """Return (label, description) for any known or newly discovered KV format."""
    if key in FORMATS:
        return FORMATS[key]
    return key.upper(), 'Formato de caché KV admitido por el motor instalado.'


def discover_engine_kv(kind, exe_path=None):
    """Inspect the installed engine's --help output to discover supported KV formats dynamically."""
    help_txt = ''
    if exe_path and Path(exe_path).is_file():
        try:
            import engine_options
            help_txt = engine_options.help_text(kind, Path(exe_path))
        except Exception:
            help_txt = ''
    if kind == 'llama':
        m = re.search(r'--cache-type-k\b[\s\S]{0,260}?allowed values:\s*([^\n(]+(?:\n\s+[a-z0-9_,\s]+)*)', help_txt, re.I)
        if m:
            raw = re.findall(r'\b[a-z][a-z0-9_]{1,12}\b', m.group(1).lower())
            seen, out = set(), []
            for item in raw:
                if item in ('default', 'allowed', 'values'):
                    continue
                canon = _LLAMA_TO_CANON.get(item, item)
                if canon not in seen:
                    seen.add(canon)
                    out.append(canon)
            if out:
                # Put fp16 first as default if present
                if 'fp16' in out:
                    out.remove('fp16')
                    out.insert(0, 'fp16')
                return out
        return ['fp16', 'bf16', 'q8_0', 'q4_0']
    if kind == 'rust':
        m = re.search(r'--kv\s+<[^>]+>[\s\S]{0,400}?\[possible values:\s*([^\]]+)\]', help_txt, re.I)
        if m:
            # Names such as turbo4-3 (K in turbo4, V in turbo3) have a hyphen: the list is split on commas.
            raw = [item.strip() for item in m.group(1).lower().split(',') if re.fullmatch(r'[a-z][a-z0-9_\-]{1,15}', item.strip())]
            seen, out = set(), []
            for item in raw:
                canon = _RUST_TO_CANON.get(item, item)
                if canon not in seen:
                    seen.add(canon)
                    out.append(canon)
            if out:
                return out
        return ['fp16', 'q8_0']
    return ['fp16']


def kv_options_for_engine(kind, exe_path=None):
    return [{'value': k, 'label': format_meta(k)[0], 'description': format_meta(k)[1]}
            for k in discover_engine_kv(kind, exe_path)]


def map_kv_for_engine(kind, value, exe_path=None):
    """Map a saved KV preference to a valid CLI flag value for `kind` without failing on cross-engine switches."""
    raw = str(value or 'fp16').strip().lower()
    allowed = discover_engine_kv(kind, exe_path)
    if kind == 'llama':
        canon = _LLAMA_TO_CANON.get(raw, raw)
        if canon not in allowed:
            canon = {'fp8': 'q8_0', 'int8': 'q8_0', 'int8k': 'q8_0', 'k8v4': 'q4_0', 'fp4': 'q4_0', 'nvfp4': 'q4_0'}.get(canon, 'fp16')
        if canon not in allowed:
            canon = 'fp16' if 'fp16' in allowed else allowed[0]
        return _CANON_TO_LLAMA.get(canon, canon)
    if kind == 'rust':
        canon = _RUST_TO_CANON.get(raw, raw)
        if canon not in allowed:
            canon = {'fp8': 'q8_0', 'int8': 'q8_0', 'int8k': 'q8_0', 'q4_0': 'q8_0', 'k8v4': 'q8_0', 'fp4': 'q8_0', 'nvfp4': 'q8_0', 'bf16': 'fp16'}.get(canon, 'fp16')
        if canon not in allowed:
            canon = 'fp16' if 'fp16' in allowed else allowed[0]
        return _CANON_TO_RUST.get(canon, canon)
    return raw


# Other names PolyStrata takes for a format ("nvfp4 (alias fp4, ...)" in its --kv help).
_POLY_ALIASES = {'fp4': 'nvfp4'}
# Architectures PolyStrata runs as another one (engine.cpp: "Clover is a qwen35moe model"), so its messages name only that one.
_ENGINE_FAMILY = {'clover_moe': 'qwen35moe'}


def _arch_matches(arch, names):
    """`names` as the engine writes them ('Inkling 2', 'Qwen4 (qwen4exp)', 'lfm2moe') against a GGUF architecture."""
    arch = str(arch or '').lower()
    candidates = {arch, _ENGINE_FAMILY.get(arch, arch)}
    for name in names:
        inner = re.search(r'\(([^)]+)\)', name)
        key = re.sub(r'[\s\-]+', '', (inner.group(1) if inner else name)).lower()
        if key and any(a == key or a.startswith(key + '_') for a in candidates):
            return True
    return False


def _names(text):
    return [part.strip() for part in re.split(r',\s*|\s+(?:and|or)\s+', text) if part.strip()]


@lru_cache(maxsize=8)
def _engine_kv_rules(path, size, modified):
    """The KV contract PolyStrata itself enforces, read from its own messages (no process is started).

    Its --help is prose and leaves models out (it does not name Qwen4 for q8_0), while the messages it prints when it
    refuses a format are exact: 'unknown format (use fp16, q8_0, ...)', '--kv q4_0 is supported for qwen35moe, qwen4exp
    and Inkling 2 models', '--kv fp8 is Inkling 2's', '--kv nvfp4 requires an NVIDIA ... SM80+ GPU'. Reading them keeps
    the offer equal to what the installed build accepts, for every model, including formats added in later builds."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    lines = {m.group().decode('ascii', 'replace') for m in re.finditer(rb'--kv [\x20-\x7e]{4,300}', data)}
    formats = []
    for line in lines:
        m = re.search(r'--kv %s: unknown format \(use ([^)]+)\)', line)
        if m:
            formats = [f.lower() for f in _names(m.group(1)) if re.fullmatch(r'[a-z0-9_]{2,16}', f.lower())]
    if not formats:
        return None
    archs, min_sm = {}, {}
    for line in lines:
        m = re.match(r'--kv ([a-z0-9_]+) is (?:only )?supported for (.+?) models', line)
        if m:
            archs.setdefault(m.group(1), []).extend(_names(m.group(2)))
            continue
        m = re.match(r"--kv ([a-z0-9_]+)(?: and --kv ([a-z0-9_]+))? (?:is|are) ([^;']+)'s", line)
        if m:
            for fmt in filter(None, m.group(1, 2)):
                archs.setdefault(fmt, []).extend(_names(m.group(3)))
            continue
        m = re.match(r'--kv ([a-z0-9_]+) requires an NVIDIA\b.*?\bSM(\d)(\d)\+', line)
        if m:
            min_sm[m.group(1)] = float(m.group(2) + '.' + m.group(3))
    return {'formats': formats, 'archs': archs, 'min_sm': min_sm}


def _cuda_capability():
    """The best NVIDIA compute capability on this PC; None when it cannot be told (then nothing is hidden for it)."""
    try:
        import hardware_stats
        gpus = hardware_stats.profile_snapshot().get('gpus') or []
    except Exception:
        return None
    if not gpus:
        return None
    caps = [g.get('cuda_capability') for g in gpus if g.get('vendor') == 'NVIDIA']
    if not caps:
        return 0.0  # GPUs were found and none is NVIDIA: a CUDA-only format cannot run here.
    known = [c for c in caps if isinstance(c, (int, float))]
    return max(known) if known else None


def _strata_poly_kv_from_engine(exe_path, arch, heads):
    try:
        stat = Path(exe_path).stat()
    except OSError:
        return None
    rules = _engine_kv_rules(str(Path(exe_path).resolve()), stat.st_size, stat.st_mtime_ns)
    if not rules:
        return None
    sizes = [d for d in heads if type(d) is int]
    out = ['fp16']
    for fmt in rules['formats']:
        if fmt in out:
            continue
        owners = rules['archs'].get(fmt)
        if owners is not None and not _arch_matches(arch, owners):
            continue
        need = rules['min_sm'].get(fmt)
        if need is not None:
            cap = _cuda_capability()
            if cap is not None and cap < need:
                continue
        # Head-size rules the engine checks at load, so a format that would only fail there is not offered.
        if fmt in ('int8', 'int8k') and not (sizes and all(d % 32 == 0 and (d == 64 or d >= 128) for d in sizes)):
            continue
        if fmt == 'nvfp4' and sizes and not all(d % 16 == 0 and d <= 256 for d in sizes):
            continue
        out.append(fmt)
    return out


def _discover_strata_poly_kv(help_txt, arch, heads):
    """Fallback when the engine's own messages cannot be read: its --kv help block and known architectures."""
    formats = ['fp16']
    has_help = bool(help_txt)
    kv_block = ''
    if has_help:
        m = re.search(r'--kv\s+\S+([\s\S]*?)(?:\n\s+--[a-z]|\Z)', help_txt)
        kv_block = m.group(1) if m else help_txt
    has_q4 = 'q4_0' in kv_block
    has_fp8 = (not has_help) or ('fp8' in kv_block)
    arch = _ENGINE_FAMILY.get(arch, arch)
    if arch == 'gemma4':
        if any(heads) and all(type(d) is int and d % 32 == 0 and (d == 64 or d >= 128) for d in heads if d is not None):
            formats += ['int8', 'int8k']
    elif arch in ('inkling2_loop', 'inkling2'):
        formats += ['q8_0']
        if has_fp8:
            formats += ['fp8']
        if has_q4:
            formats += ['q4_0']
    elif arch in ('qwen35moe', 'qwen4exp', 'kolibri1', 'flint', 'lfm2moe', 'laguna'):
        formats += ['q8_0']
        if has_q4 and arch in ('qwen35moe', 'qwen4exp'):
            formats += ['q4_0']
        if arch == 'qwen4exp' and 'nvfp4' in kv_block:
            formats += ['nvfp4']
    elif has_help:
        # Unknown/future architecture in a newer PolyStrata release: expose general quantized formats if advertised.
        if 'q8_0' in kv_block:
            formats += ['q8_0']
        if has_q4:
            formats += ['q4_0']
    # Also surface brand-new KV tokens of future builds (fp4 is not one: it is nvfp4's alias, and Qwen4's only)
    if kv_block:
        for extra in re.findall(r'\b(bf16|q5_0|q5_1|q4_1|iq4_nl|f8_e4m3|k8v4)\b', kv_block):
            if extra not in formats:
                formats.append(extra)
    return formats


@lru_cache(maxsize=128)
def _shape(path, size, modified):
    from gguf_catalog import inspect
    meta = inspect(path)['metadata']
    arch = meta.get('general.architecture')
    return arch, [meta.get(str(arch) + '.attention.' + key) for key in ('key_length', 'key_length_swa')]


def describe(config_path):
    try:
        path = Path(config_path)
        cfg = json.loads(path.read_text(encoding='utf-8-sig'))
        args = cfg.get('args') or []
        current = argument(args, '--kv', 'fp16')
        weight = Path(argument(args, '--model', ''))
        if not weight.is_absolute():
            weight = Path(cfg.get('cwd') or path.parent) / weight
        stat = weight.stat()
        arch, heads = _shape(str(weight.resolve()), stat.st_size, stat.st_mtime_ns)
        exe_path = Path(cfg.get('exe', ''))
        exe = exe_path.stem.lower()
        if exe == 'strata':
            formats = ['fp16', 'int8', 'q4_0', 'k8v4']
        elif 'strata-poly' in exe or 'polystrata' in exe or cfg.get('_val_managed_engine'):
            formats = _strata_poly_kv_from_engine(exe_path, arch, heads) if exe_path.is_file() else None
            if not formats:
                help_txt = ''
                if exe_path.is_file():
                    try:
                        import engine_options
                        help_txt = engine_options.help_text('strata', exe_path)
                    except Exception:
                        help_txt = ''
                formats = _discover_strata_poly_kv(help_txt, arch, heads)
            # A config written with an alias the engine takes (--kv fp4 is nvfp4) shows as the format it is.
            if current not in formats and _POLY_ALIASES.get(current) in formats:
                current = _POLY_ALIASES[current]
        else:
            formats = []
        return {
            'current': current,
            'architecture': arch,
            'options': [{'value': key, 'label': format_meta(key)[0], 'description': format_meta(key)[1]} for key in formats],
        }
    except (OSError, ValueError, KeyError, EOFError):
        return {'current': None, 'options': [], 'error': 'No se pudo comprobar la compatibilidad KV.'}


def validate(config_path, value):
    """The format name as given: whether this engine and model take it is the engine's own answer at load, in its
    own words.  The list `describe` offers comes from the installed executable, so it needs no update here."""
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.\-]{1,24}', value.strip()):
        raise ValueError('Formato de caché KV no válido.')
    return value.strip()


def apply(config_path, value):
    value = validate(config_path, value)
    path = Path(config_path)
    cfg = json.loads(path.read_text(encoding='utf-8-sig'))
    if argument(cfg.get('args', []), '--kv', 'fp16') == value:
        return None
    before = list(cfg['args'])
    args = cfg['args']
    while '--kv' in args:
        i = args.index('--kv')
        del args[i:i + 2]
    args.extend(['--kv', value])
    _atomic_json(path, cfg)
    return {'config': str(path), 'before': before}
