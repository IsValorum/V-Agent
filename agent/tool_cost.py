"""Measure the tokens the tool block adds to a prompt.

This module only counts. There is no limit, no trimming and no fallback tier.
"""
import hashlib
import json
from pathlib import Path

CHARS_POR_TOKEN = 4.09
_TOKENIZADORES, _PLANTILLAS, _MEMORIA = {}, {}, {}


def estimacion(tools):
    """Approximate by characters when the model tokenizer is unavailable."""
    return round(len(json.dumps(tools, ensure_ascii=False, separators=(",", ":"))) / CHARS_POR_TOKEN)


def _tokenizer(tpath):
    """El tokenizador del modelo, cargado una sola vez (es el mismo que usa el motor)."""
    clave = str(tpath)
    if clave not in _TOKENIZADORES:
        import sys
        for extra in (str(__import__('runtime_paths').SOURCE_ROOT), str(__import__('runtime_paths').SOURCE_ROOT / 'tools')):
            if extra not in sys.path:
                sys.path.insert(0, extra)
        import strata_tokenizer as ST
        _TOKENIZADORES[clave] = ST.Tokenizer.from_dir(tpath)
    return _TOKENIZADORES[clave]


def _plantilla(tpath):
    clave = str(tpath)
    fingerprint = _template_fingerprint(tpath)
    if clave not in _PLANTILLAS or _PLANTILLAS[clave][0] != fingerprint:
        import sys
        for extra in (str(__import__('runtime_paths').SOURCE_ROOT),):
            if extra not in sys.path:
                sys.path.insert(0, extra)
        from serve.frontend import ChatTemplate
        tpl = Path(clave) / "chat_template.jinja"
        _PLANTILLAS[clave] = (fingerprint, ChatTemplate(tpl if tpl.exists() else __import__('runtime_paths').SOURCE_ROOT / 'serve/chat_template.jinja'))
    return _PLANTILLAS[clave][1]


def _template_fingerprint(tpath):
    active = Path(tpath) / 'chat_template.jinja'
    if not active.exists():
        active = __import__('runtime_paths').SOURCE_ROOT / 'serve/chat_template.jinja'
    files = (active, active.with_name('chat_template.native.jinja'))
    return tuple((str(path), path.stat().st_mtime_ns, path.stat().st_size) if path.exists() else (str(path), None, None) for path in files)


def coste(mensajes, tools, tpath):
    """Tokens que añade el bloque de tools: la plantilla renderizada con y sin herramientas."""
    if not tools:
        return 0
    # Clave = hash del JSON ENTERO. Un prefijo de 4.000 caracteres haría chocar conjuntos distintos.
    clave = (str(tpath), _template_fingerprint(tpath), hashlib.sha1(json.dumps(tools, sort_keys=True,
                                                 ensure_ascii=False).encode("utf-8")).hexdigest(),
             hashlib.sha1(json.dumps(mensajes, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest())
    if clave in _MEMORIA:
        return _MEMORIA[clave]
    tok = _tokenizer(tpath)
    tpl = _plantilla(tpath)
    try:
        from templates import formato_llamada
        flat = [t['function'] if isinstance(t, dict) and t.get('type') == 'function' and isinstance(t.get('function'), dict) else t for t in tools]
        template_tools = [{'type': 'function', 'function': t} for t in flat] if formato_llamada(tpath, native=True) in ('gemma', 'dsml') else flat
        con = tpl.render(mensajes, tools=template_tools, add_generation_prompt=True,
                         compact_tool_prompt=False, strata_native_tools=True, no_date=True, enable_thinking=False)
        sin = tpl.render(mensajes, tools=None, add_generation_prompt=True,
                         no_date=True, enable_thinking=False)
        n = len(tok.encode(con, parse_special=True)) - len(tok.encode(sin, parse_special=True))
    except Exception:
        n = -1                                   # una plantilla rara: no se corta la conversacion por esto
    if len(_MEMORIA) >= 256:
        _MEMORIA.pop(next(iter(_MEMORIA)))
    _MEMORIA[clave] = max(0, n)
    return _MEMORIA[clave]
