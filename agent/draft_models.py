"""llama.cpp speculative draft settings. The draft is optional and per model."""
from functools import lru_cache
import os
from pathlib import Path
import re

# What the interface offers when the executable's own list cannot be read.  It is a starting point, never a rule:
# any name is passed to the engine, which answers with its own error when it does not know it.
TYPES = ('auto', 'draft-simple', 'draft-eagle3', 'draft-mtp', 'draft-dflash', 'draft-dflash2', 'draft-dspark', 'draft-lilicorr')
DEFAULT = {'enabled': False, 'path': '', 'type': 'auto', 'max': 3, 'min': 0}


def types_from_help(help_text):
    """The speculative types this build of llama.cpp lists for --spec-type (b13056: none, draft-simple,
    draft-eagle3, draft-mtp, draft-dflash, draft-dspark, draft-dflash2, draft-lilicorr, ngram-simple, ngram-map-k,
    ngram-map-k4v, ngram-mod, ngram-cache), so a new one shows without a V-Agent update.  TYPES when it cannot be read."""
    match = re.search(r'--spec-type\s+([^\n]+)', help_text or '')
    found = [item.strip() for item in match.group(1).split(',')] if match else []
    found = [item for item in found if re.fullmatch(r'[a-z0-9\-]{2,32}', item)]
    return tuple(found) or TYPES


@lru_cache(maxsize=128)
def _inspect_cached(path_str, size, modified):
    try:
        from gguf_catalog import inspect
        info = inspect(Path(path_str))
        meta = info.get('metadata') or {}
        arch = meta.get('general.architecture')
        raw_blocks = meta.get(f'{arch}.block_count') if arch else None
        try:
            blocks = int(raw_blocks) if raw_blocks is not None else None
        except (TypeError, ValueError):
            blocks = None
        if blocks is not None and blocks <= 0:
            blocks = None
        return {
            'head': bool(info.get('head')),
            'arch': arch,
            'block_count': blocks,
            'moe': bool(info.get('expert_bytes')),
            'signature': (arch, meta.get(f'{arch}.embedding_length'), meta.get(f'{arch}.expert_count')),
        }
    except Exception:  # a truncated or corrupt GGUF (struct.error, …) must not break the model list
        return {'head': False, 'arch': None, 'block_count': None, 'moe': False, 'signature': None}


def _facts(path):
    if not path:
        return None
    try:
        resolved = Path(path).resolve()
        stat = resolved.stat()
    except OSError:
        return None
    return _inspect_cached(str(resolved), stat.st_size, stat.st_mtime_ns)


def has_head(path):
    """True when the GGUF at `path` contains built-in MTP / NextN layers."""
    facts = _facts(path)
    return bool(facts and facts['head'])


def model_layers(path):
    """Cached GGUF layer count and MoE flag without loading weights."""
    facts = _facts(path)
    if not facts:
        return {'block_count': None, 'moe': False}
    return {'block_count': facts.get('block_count'), 'moe': bool(facts.get('moe'))}


def find_mtp_file(model_path):
    """Find a sibling standalone MTP GGUF (e.g. mtp-*.gguf) compatible with `model_path`."""
    if not model_path:
        return ''
    try:
        resolved = Path(model_path).resolve()
        if not resolved.is_file():
            return ''
    except OSError:
        return ''
    main = _facts(resolved)
    if not main or main['head'] or not main.get('arch'):
        return ''
    main_key = os.path.normcase(str(resolved))
    matches = []
    try:
        siblings = list(resolved.parent.glob('*.gguf'))
    except OSError:
        return ''
    for candidate in siblings:
        try:
            cand_resolved = candidate.resolve()
        except OSError:
            continue
        if os.path.normcase(str(cand_resolved)) == main_key:
            continue
        low = cand_resolved.name.lower()
        if 'mmproj' in low or 'imatrix' in low or 'mtp' not in low:
            continue
        facts = _facts(cand_resolved)
        if not facts or not facts['head'] or facts['signature'] != main['signature']:
            continue
        try:
            size = cand_resolved.stat().st_size
        except OSError:
            size = 0
        # Prefer higher-precision MTP heads (BF16/F16/Q8_0) and deterministic tie-break by size/name.
        rank = 3 if ('bf16' in low or 'f16' in low) else 2 if 'q8_0' in low else 1 if 'mtp-' in low else 0
        matches.append((rank, size, cand_resolved.name.lower(), str(cand_resolved)))
    if not matches:
        return ''
    matches.sort(reverse=True)
    return matches[0][3]


def _same_file(first, second):
    if not first or not second:
        return False
    try:
        return os.path.normcase(str(Path(first).resolve())) == os.path.normcase(str(Path(second).resolve()))
    except OSError:
        return False


def validate(value, previous=None, require_file=False):
    """The saved shape only.  The type, the token counts and whether the file is one this model takes are the
    engine's own answer when it loads; V-Agent keeps no list of its own that a new build could outdate."""
    if not isinstance(value, dict) or set(value) - DEFAULT.keys():
        raise ValueError('Ajustes de draft no válidos.')
    result = {**DEFAULT, **(previous or {}), **value}
    if type(result['enabled']) is not bool:
        raise ValueError('Estado de draft no válido.')
    if not isinstance(result['path'], str) or len(result['path']) > 1024:
        raise ValueError('Ruta de draft no válida.')
    if not isinstance(result['type'], str) or not re.fullmatch(r'[a-z0-9,\-]{1,64}', result['type']):
        raise ValueError('Tipo de draft no válido.')
    for key in ('max', 'min'):
        if type(result[key]) is not int or result[key] < 0:
            raise ValueError('Tokens de draft no válidos.')
    # A folder counts: a DFlash2 drafter in safetensors is a folder (config.json + weights).
    if result['enabled'] and result['path'] and not Path(result['path']).exists():
        raise ValueError('El archivo draft seleccionado no existe.')
    return result


def effective(value, model_path=None, allow_external=True):
    """Resolve effective draft settings for `model_path`.

    - Absent `value` (or no explicit `enabled` key): auto-enable built-in `draft-mtp`
      when the model's GGUF carries MTP/NextN layers, or a compatible sibling
      standalone `mtp-*.gguf` file when `allow_external` is True.
    - Explicit `enabled: False`: stays disabled (user choice remembered).
    - `path` pointing at the main model itself: treated as the built-in MTP head
      rather than loading the target weights twice.
    """
    if value is None or (isinstance(value, dict) and 'enabled' not in value):
        if model_path and has_head(model_path):
            merged = {**DEFAULT, **(value or {}), 'enabled': True, 'path': '', 'type': 'draft-mtp'}
            return validate(merged)
        if allow_external and model_path:
            mtp_file = find_mtp_file(model_path)
            if mtp_file:
                merged = {**DEFAULT, **(value or {}), 'enabled': True, 'path': mtp_file, 'type': 'draft-mtp'}
                return validate(merged)
        return validate(value or {})
    settings = validate(value)
    if settings['enabled'] and settings['path'] and model_path and _same_file(settings['path'], model_path):
        settings = {**settings, 'path': '', 'type': 'draft-mtp'}
    return settings


def infer_type(path):
    """Read the draft GGUF architecture or safetensors config.json; never load weights."""
    candidate = Path(path)
    # A DFlash / DFlash2 / DSpark drafter can be a folder containing config.json + *.safetensors
    # (or one of those .safetensors files): check config.json before trying GGUF inspection.
    folder = candidate if candidate.is_dir() else (candidate.parent if candidate.suffix.lower() == '.safetensors' else None)
    if folder is not None:
        try:
            import json
            cfg = json.loads((folder / 'config.json').read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            cfg = {}
        if isinstance(cfg, dict) and isinstance(cfg.get('dflash_config'), dict):
            return 'draft-dflash'
        low_name = folder.name.lower()
        if any(tag in low_name for tag in ('dflash', 'dspark', 'lilicorr')):
            return 'draft-dflash'
        if 'eagle' in low_name:
            return 'draft-eagle3'
        if 'mtp' in low_name:
            return 'draft-mtp'
        return 'draft-dflash'
    feature = {}
    meta = {}
    try:
        from gguf_catalog import inspect
        feature = inspect(candidate)
        meta = feature.get('metadata') or {}
        architecture = str(meta.get('general.architecture') or '').lower()
    except Exception:  # a corrupt GGUF only loses the guess
        architecture = ''
    # llama.cpp's draft-dflash runs every DFlash-family draft (DFlash, DFlash2, DSpark, LiliCorr) with the driver the
    # draft's own head picks; the exact types must match that head or the load is refused, so auto never guesses them.
    family = ('dflash', 'dspark', 'lilicorr')
    if any(name in architecture for name in family) or any(k.lower().startswith(tuple(n + '.' for n in family)) for k in meta):
        return 'draft-dflash'
    if 'eagle' in architecture:
        return 'draft-eagle3'
    if 'mtp' in architecture or feature.get('head'):
        return 'draft-mtp'
    return 'draft-simple'


def arguments(value, model_path=None):
    settings = effective(value, model_path)
    if not settings['enabled']:
        return []
    if not settings['path']:
        # No file: the model's own head, whatever this build calls it.  A model without one is the engine's to
        # refuse, with its own words: V-Agent does not read the GGUF to decide for it.
        spec = settings['type'] if settings['type'] not in ('', 'auto') else 'draft-mtp'
        args = ['--spec-type', spec, '--spec-draft-n-max', str(settings['max'])]
        if settings['min']:
            args += ['--spec-draft-n-min', str(settings['min'])]
        return args
    resolved = Path(settings['path']).resolve()
    if resolved.is_dir() or resolved.suffix.lower() == '.safetensors':
        raise ValueError(
            'llama.cpp requires a GGUF draft file (not a safetensors folder). '
            'Select a DFlash .gguf file for llama.cpp, or use Strata/PolyStrata for a safetensors DFlash2 folder.'
        )
    path = str(resolved)
    spec = settings['type'] if settings['type'] != 'auto' else infer_type(path)
    args = ['--spec-draft-model', path, '--spec-type', spec, '--spec-draft-n-max', str(settings['max'])]
    if settings['min']:
        args += ['--spec-draft-n-min', str(settings['min'])]
    return args


# A draft file is passed to an engine that lists one of these for it; an engine that only knows its own built-in head
# keeps using that.
DRAFT_MODEL_FLAGS = ('--draft-model', '--spec-draft-model', '--dflash2')


def rust_arguments(value, model_path=None, help_text='', explicit_mtp=None):
    """Strata Rust speculative decoding (USAGE.md, 1.7.0): the built-in MTP head (--mtp N); an MTP head in its own
    file (--mtp-model PATH --mtp N); or a DFlash / DFlash2 / DSpark draft or a smaller model with the same vocabulary
    (--draft-model PATH, with --mtp N as the cap of draft tokens a step)."""
    settings = effective(value, model_path, allow_external=False)
    if not settings['enabled']:
        return []
    text = help_text or ''
    cap = [] if explicit_mtp is not None or '--mtp' not in text else ['--mtp', str(settings['max'])]
    if settings['path']:
        path = str(Path(settings['path']).resolve())
        # The engine itself refuses a draft that does not fit the model, with its own reason.
        if infer_type(path) == 'draft-mtp' and '--mtp-model' in text:
            return ['--mtp-model', path] + cap
        # With --parallel it refuses a draft model (USAGE.md): the engine says so itself at load.
        flag = next((name for name in DRAFT_MODEL_FLAGS if name in text), None)
        return [flag, path] + cap if flag else []
    # No file: the model's own head.  A model without one is the engine's to refuse, in its own words.
    return cap


def weight_bytes(value, model_path=None, allow_external=True):
    """Conservative draft weight size for the memory estimate. `allow_external` as in effective(): only llama.cpp
    loads a sibling MTP file on its own."""
    settings = effective(value, model_path, allow_external=allow_external)
    if not settings['enabled'] or not settings['path']:
        return 0
    path = Path(settings['path'])
    if path.is_dir() or path.suffix.lower() == '.safetensors':
        # A safetensors drafter: its files' size (an engine may quantize it smaller at load).
        try:
            files = sorted(path.glob('*.safetensors')) if path.is_dir() else [path]
            return sum(item.stat().st_size for item in files)
        except OSError:
            return 0
    try:
        from gguf_catalog import inspect
        facts = inspect(Path(settings['path']))
        return int(facts.get('dense_bytes', 0)) + int(facts.get('expert_bytes', 0))
    except Exception:  # a corrupt GGUF counts as no extra weights
        return 0
