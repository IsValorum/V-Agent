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
    # A template names its efforts in "not in (...)" (the list it accepts), "in [...]" (names it treats alike,
    # as ['high', 'xhigh']) and "==". Whatever names it uses are its levels: no list of known names, so a new
    # model needs no update here.
    accepted,groups=[],[]
    # Also the names it copies the setting into ("set effort = reasoning_effort | default('high')").
    names=['reasoning_effort']+re.findall(r"set\s+(\w+)\s*=\s*reasoning_effort\b",text)
    subject='(?:'+'|'.join(re.escape(x) for x in dict.fromkeys(names))+')'
    for match in re.finditer(r"\w*"+subject+r"\s*(?:==\s*(['\"])(.*?)\1|(not\s+)?in\s*[\[(]([^\]\)]+)[\])])",text):
        names=[x.strip() for x in ([match[2]] if match[2] else re.findall(r"['\"]([^'\"]+)['\"]",match[4] or '')) if LEVEL.match(x.strip())]
        if match[3]:accepted+=names
        elif names:groups.append(names)
    if 'reasoning_effort' not in external:accepted,groups=[],[]
    # A single list ("if reasoning_effort in [...]") is the set it accepts, not names it treats alike.
    if not accepted and len({tuple(g) for g in groups})==1:accepted,groups=groups[0],[]
    # The accepted list decides when there is one (each name a level of its own); otherwise each group is one
    # level, shown and sent by its first name.
    group=lambda name:next((g for g in groups if name in g),[name])
    levels=list(dict.fromkeys(accepted or [x for g in groups for x in g]))
    named=list(dict.fromkeys(accepted or [g[0] for g in groups]))
    offs=[x for x in named if any(y.lower() in OFF_NAMES for y in group(x)) or x.lower() in OFF_NAMES]
    off=next((x for x in levels if x.lower()=='off' and (not accepted or x in accepted)),offs[0] if offs else None)
    efforts=_ascending([x for x in named if x not in offs])
    levels=_ascending([x for x in levels if x.lower() not in OFF_NAMES and x not in offs])+[x for x in levels if x.lower() in OFF_NAMES or x in offs]
    toggle='thinking_option' in external or 'enable_thinking' in external or 'reasoning_effort' in external and bool(off)
    choices=(['none'] if toggle or off else [])+efforts
    if toggle and not efforts:choices+=['think']
    # The template's own default: "reasoning_effort if reasoning_effort is not none else 'high'" or "| default('high')".
    said=re.search(r"reasoning_effort\s*(?:if[^%}]*?else\s*|\|\s*default\(\s*)(['\"])([^'\"]+)\1",text)
    said=next((x for x in efforts if said and said[2] in group(x)),None)
    default=(said or ('high' if 'high' in efforts else efforts[len(efforts)//2] if efforts else 'think' if toggle else 'default'))
    return {'mode':'levels' if efforts else 'toggle' if toggle else 'fixed','choices':choices,
            'switch':'thinking_option' if 'thinking_option' in external and 'enable_thinking' not in external else 'enable_thinking',
            'default':default,
            # Qwen4 takes "off" as a level and refuses any other: "none" is sent as "off", and never both switches.
            'off_level':off,'levels':levels,
            # The names the interface shows: the template's own words ("none" shows its "off" when it has one).
            'labels':{**({'none':off} if off else {}),**{x:x for x in efforts}}}

LEVEL=re.compile(r'^[A-Za-z][\w.-]{0,31}$')
OFF_NAMES={'off','none','disabled','disable','false','no_think','nothink'}
# Familiar efforts from least to most: they order a template's list; names it alone uses keep its own order.
_RANK={'minimal':0,'min':0,'lowest':0,'low':1,'medium':2,'mid':2,'default':2,'high':3,'xhigh':4,'max':5,'maximum':5,'ultra':5}

def _ascending(names):
    """A template's efforts from least to most thinking: lists written from most to least are turned round."""
    known=[_RANK[x.lower()] for x in names if x.lower() in _RANK]
    if len(known)>1 and known[0]>known[-1]:names=names[::-1]
    known=[x for x in names if x.lower() in _RANK]
    if known==sorted(known,key=lambda x:_RANK[x.lower()]):return names
    # Familiar names out of order: put them in order in the places they take; the others stay where they are.
    ordered=iter(sorted(known,key=lambda x:_RANK[x.lower()]))
    return [next(ordered) if x.lower() in _RANK else x for x in names]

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
        # Shown with the names the model's own configuration gives them, as a template's levels are.
        return {'mode':'levels','choices':['default',*choices],'default':default if default in choices else 'default',
                'labels':{x:x for x in choices if isinstance(x,str)},'source':'Project Maya · reasoning_effort'}
    if kind=='api':
        raw=(model or {}).get('reasoning_efforts')
        if isinstance(raw,list):
            if not raw:
                return {'mode':'fixed','choices':[],'default':'default','labels':{},'source':'Provider API'}
            levels=[str(x) for x in raw if isinstance(x,str)]
        else:
            levels=['none','low','medium','high','xhigh','max']
        return {'mode':'levels','choices':['default',*levels],'default':'default','labels':{x:x for x in levels},'source':'Provider API'}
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
        # Qwen4 takes "off" as a level and refuses it next to enable_thinking=true (llama.cpp's own default):
        # the off level goes only on top. Any other level also goes in the template's own arguments, which
        # every engine passes to the template (llama.cpp, Strata and Strata Rust alike).
        if level!=info.get('off_level'):kwargs['reasoning_effort']=level
