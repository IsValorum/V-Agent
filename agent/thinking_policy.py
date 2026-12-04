"""Reasoning controls derived from the template actually selected by the engine."""
import json
from pathlib import Path
import re
from functools import lru_cache

@lru_cache(maxsize=128)
def inspect_template(text):
    from jinja2 import Environment,meta
    # transformers' {% generation %} (Qwen4's and LFM2's templates) is no Jinja tag: the parse failed, every
    # variable looked unused and the reasoning control was disabled. Read as a plain block, as serve/frontend does.
    code=re.sub(r'({%-?\s*)endgeneration(\s*-?%})',r'\1endif\2',text)
    code=re.sub(r'({%-?\s*)generation(\s*-?%})',r'\1if true\2',code)
    try:external=meta.find_undeclared_variables(Environment(extensions=['jinja2.ext.loopcontrols']).parse(code))
    except Exception:external=set()
    found=[]
    # A template lists its efforts as "in [...]", "in (...)" or "not in (...)", and may compare one with "==".
    for match in re.finditer(r"reasoning_effort\s*(?:==\s*(['\"])(.*?)\1|(?:not\s+)?in\s*[\[(]([^\]\)]+)[\])])",text):
        found += [match[2]] if match[2] else re.findall(r"['\"]([^'\"]+)['\"]",match[3] or '')
    levels=[x for x in ('minimal','low','medium','high','xhigh','off') if x in found and 'reasoning_effort' in external]
    toggle='thinking_option' in external or 'enable_thinking' in external or 'reasoning_effort' in external and bool(re.search(r"reasoning_effort.*?['\"](?:none|off)['\"]",text))
    choices=(['none'] if toggle else [])+[x for x in levels if x!='off']
    if toggle and not levels:choices+=['think']
    return {'mode':'levels' if levels else 'toggle' if toggle else 'fixed','choices':choices,
            'switch':'thinking_option' if 'thinking_option' in external and 'enable_thinking' not in external else 'enable_thinking',
            'default':('high' if 'high' in choices else 'think' if toggle and not levels else choices[-1] if choices else 'default'),
            # Qwen4 takes "off" as a level and refuses any other: "none" is sent as "off", and never both switches.
            'off_level':'off' if 'off' in levels else None,'levels':levels}

def capability(model,kind='strata'):
    if kind=='rust':
        # Strata Rust runs the model's own template: its levels come from there (the plain toggle is the fallback).
        try:
            cfg=json.loads(Path(model['config']).read_text(encoding='utf-8-sig'))
            args=cfg.get('args',[]);path=model.get('path') or args[args.index('--model')+1]
            stat=Path(path).stat();info=inspect_template(_embedded(str(path),stat.st_mtime_ns,stat.st_size))
            if info['mode']!='fixed':return {**info,'source':'Strata Rust · plantilla del modelo'}
        except (OSError,ValueError,KeyError,IndexError):pass
        return {'mode':'toggle','choices':['none','think'],'default':'think','source':'Strata Rust · enable_thinking'}
    if kind=='maya':
        cfg=(model or {}).get('maya_config',{})
        choices=cfg.get('schema',{}).get('effort_options', ['low','high','max'])
        default=cfg.get('reasoning_effort')
        return {'mode':'levels','choices':['default',*choices],'default':default if default in choices else 'default','source':'Project Maya · reasoning_effort'}
    if kind=='api':return {'mode':'levels','choices':['default','none','low','medium','high','xhigh'],'default':'default','source':'Provider API'}
    try:
        cfg=json.loads(Path(model['config']).read_text(encoding='utf-8-sig'))
        if kind=='strata':
            path=Path(cfg.get('tokenizer',''))/'chat_template.jinja'
            if not path.is_file():
                from runtime_paths import SOURCE_ROOT
                path=SOURCE_ROOT/'serve/chat_template.jinja'
            return {**inspect_template(path.read_text(encoding='utf8')),'source':str(path)}
        template=cfg.get('template') or cfg.get('chat_template')
        if template and Path(template).is_file():
            path=Path(template);return {**inspect_template(path.read_text(encoding='utf8')),'source':str(path)}
        from gguf_reader import GGUFFile
        args=cfg.get('args',[]);path=model.get('path') or args[args.index('--model')+1]
        stat=Path(path).stat();text=_embedded(str(path),stat.st_mtime_ns,stat.st_size)
        return {**inspect_template(text),'source':'GGUF'}
    except (OSError,ValueError,KeyError,IndexError):return {'mode':'fixed','choices':[],'default':'default','source':'Unavailable'}

@lru_cache(maxsize=32)
def _embedded(path,mtime,size):
    from gguf_reader import GGUFFile
    return GGUFFile(Path(path),skip_tokenizer=True).metadata.get('tokenizer.chat_template','')

def normalize(value,info):return value if value in info['choices'] else info['default']

def apply(payload,value,info):
    value=normalize(value,info)
    payload.pop('reasoning_effort',None)
    kwargs=payload.setdefault('chat_template_kwargs',{})
    kwargs.pop('enable_thinking',None);kwargs.pop('reasoning_effort',None)
    if info['mode']=='fixed':return
    if info.get('source') in ('Provider API','Project Maya · reasoning_effort'):
        if value and value!='default':payload['reasoning_effort']=value
        return
    if info.get('switch')=='thinking_option':kwargs['thinking_option']='off' if value=='none' else 'on'
    else:kwargs['enable_thinking']=value!='none'
    if info['mode']=='levels':
        level=info.get('off_level') if value=='none' else value
        payload['reasoning_effort']=level
        # A template that takes "off" as a level refuses enable_thinking next to reasoning_effort (llama.cpp's
        # own default enable_thinking=true with reasoning_effort "off" is a 500): send the level only on top.
        if not info.get('off_level'):kwargs['reasoning_effort']=level
