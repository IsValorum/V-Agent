"""Optional per-model image encoder configuration. No loading on discovery/save."""
import json
import os
from pathlib import Path
from model_import import _atomic_json, _path
from draft_settings import argument


def describe(config_path):
    path=Path(config_path);cfg=json.loads(path.read_text(encoding='utf-8-sig'))
    saved=cfg.get('vision') or cfg.get('agent_vision') or {}
    from runtime_paths import _managed_vision_encoder
    encoder=_managed_vision_encoder(saved.get('exe'))
    return {'enabled':bool(cfg.get('vision')),'mmproj':saved.get('mmproj',''),'encoder':encoder,
            'encoder_available':Path(encoder).is_file(),'gpu':bool(saved.get('gpu')),
            'next_load':True}


def configure(config_path,body):
    path=Path(config_path);cfg=json.loads(path.read_text(encoding='utf-8-sig'))
    old=describe(path);enabled=body.get('enabled')
    if type(enabled) is not bool:raise ValueError('Indica si quieres activar visión.')
    mmproj=body.get('mmproj','').strip();encoder=body.get('encoder','').strip() or old['encoder']
    settings={**(cfg.get('vision') or cfg.get('agent_vision') or {}),'exe':encoder,'mmproj':mmproj,'gpu':False,'elastic':True,'max_tokens':1024}
    if mmproj:
        # Any GGUF the user points at: whether it is the projector this model takes is the engine's answer at load.
        settings['mmproj']=str(_path(mmproj,('.gguf',)))
    if enabled:
        if not mmproj:raise ValueError('Elige el mmproj correspondiente a este modelo.')
        if not Path(encoder).is_file():
            raise ValueError('Falta el codificador visual. Selecciona el que instala Strata.')
        weight=argument(cfg.get('args',[]),'--model','')
        settings['model']=str((Path(cfg.get('cwd') or path.parent)/weight).resolve())
        settings.setdefault('threads',max(1,(os.cpu_count() or 4)//2))
        cfg['vision']=settings
    else:cfg.pop('vision',None)
    cfg['agent_vision']=settings;_atomic_json(path,cfg)
    return describe(path)
