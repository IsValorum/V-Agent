"""Named per-engine configuration profiles (exact load + advanced engine options).

Stored in DATA_ROOT / 'engine-profiles.json'. Each profile belongs to one local engine
('strata', 'llama', 'rust', 'maya') and saves the values the user actually changed: anything
left at Auto is omitted, so a profile that only sets --batch-size leaves layers, slots and
checkpoints on the engine's automatic behaviour.
"""
import copy
import json
import threading
import uuid
from pathlib import Path

from runtime_paths import DATA_ROOT
from ui_preferences import atomic_json

ENGINES = ('strata', 'llama', 'rust', 'maya')
STORE = DATA_ROOT / 'engine-profiles.json'
LOCK = threading.RLock()
MAX_PROFILES_PER_ENGINE = 48


def _empty():
    return {engine: [] for engine in ENGINES}


def _read(path=None):
    target = Path(path) if path else STORE
    try:
        raw = json.loads(target.read_text(encoding='utf-8')) if target.exists() else {}
    except (OSError, ValueError):
        raw = {}
    profiles = raw.get('profiles') if isinstance(raw, dict) and isinstance(raw.get('profiles'), dict) else {}
    out = _empty()
    for engine in ENGINES:
        items = profiles.get(engine)
        if not isinstance(items, list):
            continue
        clean = []
        for item in items:
            if not isinstance(item, dict):
                continue
            ident = str(item.get('id') or '').strip()
            name = str(item.get('name') or '').strip()[:80]
            if not ident or not name:
                continue
            clean.append({
                'id': ident,
                'name': name,
                'load': dict(item.get('load') or {}) if isinstance(item.get('load'), dict) else {},
                'engine': dict(item.get('engine') or {}) if isinstance(item.get('engine'), dict) else {},
            })
        out[engine] = clean
    return out


def _write(data, path=None):
    target = Path(path) if path else STORE
    atomic_json(target, {'version': 1, 'profiles': data})


def _check_engine(engine):
    kind = str(engine or '').strip().lower()
    if kind not in ENGINES:
        raise ValueError('Motor no válido para perfiles.')
    return kind


def _check_name(name):
    text = str(name or '').strip()
    if not text:
        raise ValueError('Escribe un nombre para el perfil.')
    if len(text) > 80:
        raise ValueError('El nombre del perfil es demasiado largo (máximo 80 caracteres).')
    return text


def _clean_load(load):
    """Keep only what the user changed.

    ``load_settings.validate`` fills every field with its default, which turned a profile that
    only set the batch size into one that also pinned layers and checkpoints. The sparse shape is
    stored and the defaults are applied when the model is loaded.
    """
    if not load:
        return {'auto': True}
    if not isinstance(load, dict):
        raise ValueError('Ajustes de carga no válidos.')
    from load_settings import DEFAULT, LIMITS, validate
    validate(load)                       # same types and keys as everywhere else
    sparse = {key: value for key, value in load.items() if key in DEFAULT}
    for key in list(sparse):
        default = DEFAULT[key]
        if key in LIMITS and sparse[key] == default:
            del sparse[key]              # a field left at its default is not a choice
    sparse.setdefault('auto', DEFAULT['auto'])
    return sparse


def _clean_engine_opts(engine_opts):
    if not engine_opts:
        return {}
    if not isinstance(engine_opts, dict):
        raise ValueError('Opciones del motor no válidas.')
    from engine_options import validate
    return validate(engine_opts, {})


def list_profiles(engine=None, path=None):
    with LOCK:
        data = _read(path)
        if engine is not None:
            kind = _check_engine(engine)
            return copy.deepcopy(data[kind])
        return copy.deepcopy(data)


def save_profile(engine, name, load=None, engine_opts=None, profile_id=None, path=None):
    kind = _check_engine(engine)
    title = _check_name(name)
    clean_load = _clean_load(load) if kind in ('llama', 'strata') else {}
    clean_opts = _clean_engine_opts(engine_opts)
    with LOCK:
        data = _read(path)
        items = data[kind]
        pid = str(profile_id or '').strip() or None
        lower = title.casefold()
        for existing in items:
            if existing['name'].casefold() == lower and existing['id'] != pid:
                raise ValueError('Ya existe un perfil con ese nombre para este motor.')
        if pid:
            match = next((item for item in items if item['id'] == pid), None)
            if not match:
                raise ValueError('Ese perfil ya no existe.')
            match['name'] = title
            match['load'] = clean_load
            match['engine'] = clean_opts
            saved = copy.deepcopy(match)
        else:
            if len(items) >= MAX_PROFILES_PER_ENGINE:
                raise ValueError('Has alcanzado el límite de perfiles para este motor.')
            entry = {'id': 'ep_' + uuid.uuid4().hex[:10], 'name': title, 'load': clean_load, 'engine': clean_opts}
            items.append(entry)
            saved = copy.deepcopy(entry)
        _write(data, path)
        return saved, copy.deepcopy(items)


def rename_profile(engine, profile_id, name, path=None):
    kind = _check_engine(engine)
    pid = str(profile_id or '').strip()
    if not pid:
        raise ValueError('Elige un perfil.')
    title = _check_name(name)
    with LOCK:
        data = _read(path)
        items = data[kind]
        match = next((item for item in items if item['id'] == pid), None)
        if not match:
            raise ValueError('Ese perfil ya no existe.')
        lower = title.casefold()
        for existing in items:
            if existing['name'].casefold() == lower and existing['id'] != pid:
                raise ValueError('Ya existe un perfil con ese nombre para este motor.')
        match['name'] = title
        _write(data, path)
        return copy.deepcopy(match), copy.deepcopy(items)


def delete_profile(engine, profile_id, path=None):
    kind = _check_engine(engine)
    pid = str(profile_id or '').strip()
    if not pid:
        raise ValueError('Elige un perfil.')
    with LOCK:
        data = _read(path)
        items = data[kind]
        kept = [item for item in items if item['id'] != pid]
        if len(kept) == len(items):
            raise ValueError('Ese perfil ya no existe.')
        data[kind] = kept
        _write(data, path)
        return copy.deepcopy(kept)
