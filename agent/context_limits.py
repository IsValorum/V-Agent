"""The largest context each model was made for, for every engine.

It comes from the model itself: the GGUF's `<architecture>.context_length` for local engines (llama.cpp, Strata,
Strata Rust, Project Maya) and the context the provider reports for an API model. Nothing here is a list of
known models, so a new model needs no update. Only the GGUF header is read (gguf_catalog caches it).
"""
import json
from pathlib import Path

# When the model does not say: the limit V-Agent always had.
FALLBACK = 262144
MINIMUM = 2048
# A sanity bound for numbers read from files and providers.
CEILING = 16777216


def _number(value):
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and MINIMUM <= value <= CEILING else None


def _weights(model):
    """The GGUF a local model runs, from the catalogue entry or its configuration's --model."""
    if model.get('path'):
        return Path(model['path'])
    configs = [model.get('config'), (model.get('maya_config') or {}).get('config_path')]
    for config in filter(None, configs):
        try:
            cfg = json.loads(Path(config).read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            continue
        args = cfg.get('args') or []
        if '--model' in args[:-1]:
            weight = Path(args[args.index('--model') + 1])
            return weight if weight.is_absolute() else Path(cfg.get('cwd') or Path(config).parent) / weight
    return None


def native(model):
    """The model's own maximum context in tokens, or None when it does not say."""
    if not isinstance(model, dict):
        return None
    if model.get('remote'):
        return next((n for n in map(_number, (model.get('reported_context'), model.get('context_length'))) if n), None)
    weight = _weights(model)
    if not weight:
        return None
    from gguf_catalog import inspect
    try:
        meta = inspect(weight)['metadata']
    except Exception:
        # A file that is not a readable GGUF (a download cut short: struct.error inside the header).  Every model of
        # the list is asked, so one broken file must not take the list - or a load - down with it.
        return None
    return _number(meta.get(str(meta.get('general.architecture') or '') + '.context_length'))


def ceiling(model):
    """The largest context V-Agent lets this model load with: its own maximum, or the old limit when unknown."""
    return native(model) or FALLBACK


def fit(model, tokens):
    """`tokens` as the context to load `model` with when none was asked for: the one saved for it, held to what the
    model says it has.  That saved value is passed to the engine as it is (an import can save up to CEILING), and
    only a context sent with the request is checked."""
    return min(tokens, ceiling(model))


def check(tokens, model):
    """`tokens` as a valid context for `model`, or ValueError naming the model's range."""
    top = ceiling(model)
    if type(tokens) is not int or not MINIMUM <= tokens <= top:
        raise ValueError(f'Contexto fuera de rango ({MINIMUM}-{top}).')
    return tokens
