"""Compatibility boundary for the proven harness loop and pluggable engines.

Only this new copy installs the boundary. Engine-specific work stays in adapters;
the conversation, tools, drafts and UI protocols are shared.
"""
import hashlib
import json
import os
import re
import subprocess
import threading
import urllib.parse
from pathlib import Path
from runtime_paths import DATA_ROOT,CONFIG_ROOT,RUNTIME_ROOT
from engine_manager import EngineManager
import plugins
import context_limits
from engine_updates import Updates,executable as updated_executable


def sync_managed_configs(config_root, exe, vision_exe):
    """Point the Strata run configs V-Agent manages at `exe`, the executable in use. Returns the files changed.

    An engine update installs into a new folder and removes the old one. The model list marks a config whose
    executable is missing as unavailable, so this runs before the list is built: done only when a model
    loaded, no model could be chosen after an update and so none ever loaded. `vision_exe` is called only
    when a vision entry actually needs updating."""
    from ui_preferences import atomic_json
    changed=[]
    exe_str=str(exe)
    expected_libs=[str(Path(exe).parent/'lib'),str(Path(exe).parent)]
    managed_roots=(
        os.path.normcase(str((DATA_ROOT/'engine-updates'/'strata').resolve())).rstrip('\\/')+os.sep,
        os.path.normcase(str((RUNTIME_ROOT/'strata').resolve())).rstrip('\\/')+os.sep,
    )
    def _is_managed_path(raw):
        if not raw:return False
        try:norm=os.path.normcase(str(Path(raw).resolve()))
        except OSError:return False
        return any(norm.startswith(root) for root in managed_roots)
    cached_vision=None
    def _get_vision():
        nonlocal cached_vision
        if cached_vision is None:cached_vision=str(vision_exe())
        return cached_vision
    for file in Path(config_root).glob('strata-*.json'):
        cfg=_read_json(file,{})
        if not isinstance(cfg,dict):continue
        old_exe=str(cfg.get('exe') or '')
        managed=bool(cfg.get('_val_managed_engine')) or _is_managed_path(old_exe)
        if not managed:continue
        dirty=False
        if not cfg.get('_val_managed_engine'):
            cfg['_val_managed_engine']=True;dirty=True
        if old_exe!=exe_str:
            cfg['exe']=exe_str;dirty=True
        if cfg.get('lib_dirs')!=expected_libs:
            cfg['lib_dirs']=list(expected_libs);dirty=True
        for key in ('vision','agent_vision'):
            if isinstance(cfg.get(key),dict):
                cur_vis=str(cfg[key].get('exe') or '')
                if not cur_vis or _is_managed_path(cur_vis) or not Path(cur_vis).is_file():
                    target_vis=_get_vision()
                    if cur_vis!=target_vis:
                        cfg[key]={**cfg[key],'exe':target_vis};dirty=True
        if dirty:
            atomic_json(file,cfg);changed.append(file)
    return changed


def _read_json(path, default):
    try:
        file=Path(path)
        return json.loads(file.read_text(encoding='utf-8-sig')) if file.exists() else default
    except (OSError, ValueError):
        return default


def inspect_llama_import(value, template_path=None):
    from engram import display_stem,first_part,split_summary,total_size
    # Any part of a split model may be picked: the model is its first part, when that one is beside it.
    # Keep a cache link's own name: resolving it would point at blobs/<hash> and lose .gguf.
    file=first_part(Path(os.path.abspath(Path(value).expanduser())))
    if not file.is_file() or file.suffix.lower()!='.gguf':raise ValueError('Elige un GGUF instalado.')
    from gguf_reader import GGUFFile
    meta=GGUFFile(file,skip_tokenizer=True).metadata
    split=split_summary(file)
    template=''
    if template_path:
        from model_import import _path, _validate_source
        selected=_path(template_path,('.jinja','.jinja2'))
        if selected.stat().st_size>262144:raise ValueError('La plantilla es demasiado grande (máximo 256 KB).')
        _validate_source(selected.read_text(encoding='utf-8-sig'));template=str(selected)
    identifier='local-'+hashlib.sha256(str(file).encode()).hexdigest()[:16]
    record=DATA_ROOT/'llama-added.json'
    entries=_read_json(record,[])
    return {'name':str(meta.get('general.name') or display_stem(file)),'path':str(file),'family':meta.get('general.architecture'),
            'parts':split['parts'],'missing':split['missing'],
            'size_gib':round(total_size(file)/2**30,2),'size_bytes':total_size(file),
            'template_name':Path(template).name if template else ('Incluida en el GGUF' if meta.get('tokenizer.chat_template') else 'Predeterminada del motor'),
            'architecture':meta.get('general.architecture'),'backend':'llama.cpp',
            'warnings':['La compatibilidad se comprobará al cargar en el motor.']+(['Faltan partes de este modelo en su carpeta; el motor no podrá cargarlo hasta que estén.'] if split['missing'] else []),
            'already_registered':any(item.get('id')==identifier for item in entries),
            'identifier':identifier,'template':template,
            'context':meta.get(str(meta.get('general.architecture',''))+'.context_length') or 16384}


def register_llama_import(info, name=None):
    from ui_preferences import atomic_json
    record=DATA_ROOT/'llama-added.json'
    entries=_read_json(record,[])
    identifier=info['identifier'];existing=next((item for item in entries if item.get('id')==identifier),None)
    if existing is None:
        entries.append({'id':identifier,'path':info['path'],'display_name':str(name or info['name']).strip()[:200] or info['name'],'context':info['context']})
        atomic_json(record,entries)
    if info['template']:
        folder=DATA_ROOT/'llama-configs';folder.mkdir(parents=True,exist_ok=True)
        config=folder/(hashlib.sha256(('llama--'+identifier).encode()).hexdigest()[:24]+'.json')
        saved=_read_json(config,{})
        saved.setdefault('engine_kind','llama');saved.setdefault('model_name','llama--'+identifier)
        saved.setdefault('args',['--model',info['path']]);saved.setdefault('context',info['context'])
        saved['template']=info['template'];atomic_json(config,saved)
    return {'status':'already_registered' if existing else 'registered','model':{'id':'llama--'+identifier}}


def import_external_model(path,name,settings,kind,preference_store,exe=None):
    """Register a GGUF and its compatible settings for the specified local engine."""
    settings=settings or {};template_path=None;warnings=[]
    if not isinstance(settings,dict) or not isinstance(settings.get('sampling') or {},dict):raise ValueError('Ajustes de modelo no válidos.')
    if kind not in ('llama','rust','strata'):raise ValueError('Selecciona un motor local antes de importar modelos.')
    template=settings.get('template')
    if template and kind=='rust':
        warnings.append('Strata Rust no aplica la plantilla importada; usa la plantilla admitida por el motor.')
    elif template:
        if not isinstance(template,str):raise ValueError('Plantilla no válida.')
        text=template
        if len(text.encode())>262144:raise ValueError('La plantilla es demasiado grande (máximo 256 KB).')
        from model_import import _validate_source, _existing, _path
        _validate_source(text)
        if kind=='strata' and _existing(_path(str(path),('.gguf',))):
            warnings.append('El modelo ya estaba registrado; su plantilla existente no se sobrescribió.')
        else:
            folder=DATA_ROOT/'imported-templates';folder.mkdir(parents=True,exist_ok=True)
            template_path=folder/(hashlib.sha256(text.encode()).hexdigest()[:24]+'.jinja');template_path.write_text(text,encoding='utf-8')
    if kind=='strata':
        from model_import import register_local_model
        result=register_local_model(str(path),name,str(template_path) if template_path else None)
        model=result['model']['id']
    else:
        info=inspect_llama_import(str(path),str(template_path) if template_path else None)
        result=register_llama_import({**info,'template':''} if kind=='rust' else info,name)
        model=('rust--' if kind=='rust' else 'llama--')+info['identifier']
    preferences={}
    from model_preferences import RANGES
    import math
    sampling={k:v for k,v in (settings.get('sampling') or {}).items() if k in RANGES and isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and RANGES[k][0]<=v<=RANGES[k][1]}
    for key in ('top_k','max_tokens','seed'):
        if key in sampling:sampling[key]=int(sampling[key])
    if sampling:preferences['sampling']=sampling
    if type(settings.get('context')) is int:preferences['context']=max(2048,min(context_limits.CEILING,settings['context']))
    kv=settings.get('kv')
    if kv:
        # Saved as asked: whether this build and model take the format is the engine's answer when it loads.
        preferences['kv']=kv
    if preferences:preference_store.save(model,preferences)
    return {'id':model,'status':result['status'],'applied':sorted(preferences),'warnings':warnings}


def follow_desktop():
    """End this core (and the engines and tools it started) when the window that started it is gone.

    The window stops its core when it closes normally, but a crash, "End task" or a power cut skips
    that, and the core kept running with its engine and model in memory. The next start then found
    a core it did not own: it never stopped it, and the updater and uninstaller met locked files.
    """
    import ctypes
    pid=os.environ.get('V_AGENT_DESKTOP_PID','')
    if os.name!='nt' or not pid.isdigit() or int(pid)<=0:return
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.restype=ctypes.c_void_p
    SYNCHRONIZE=0x00100000
    handle=kernel.OpenProcess(SYNCHRONIZE,False,int(pid))
    if not handle:return  # Already gone before we looked: the window did its own clean-up, or never existed.
    try:kernel.WaitForSingleObject(ctypes.c_void_p(handle),0xFFFFFFFF)
    finally:kernel.CloseHandle(ctypes.c_void_p(handle))
    import subprocess,time
    time.sleep(2)  # A normal close already stops this tree; this is only for a window that vanished.
    subprocess.run(['taskkill','/F','/T','/PID',str(os.getpid())],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                   creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    os._exit(0)


def _safe(job):
    try:job()
    except Exception:pass


# How often V-Agent looks for updates of itself and of its engines while it is open (it also looks on opening).
UPDATE_EVERY=30*60


def profile_parts(store, model, name):
    """The shards of the profile chosen for this model ([] = the ones the model came with).

    The catalogue entry of an imported model arrives with its saved preferences; PolyStrata's comes from the
    registry and has none.  `store.load()` is only the engine's *load* subsection, so the profiles have to be
    read from the record itself — otherwise a saved profile would silently load the model with its own shards."""
    pref = (model.get('preferences') or {}) if isinstance(model, dict) else {}
    if 'profile' not in pref:
        pref = {**((getattr(store, 'records', None) or {}).get(name) or {}), **pref}
    active = str(pref.get('profile') or '')
    if not active:
        return []
    for item in pref.get('profiles') or []:
        if isinstance(item, dict) and item.get('name') == active:
            return [str(part) for part in (item.get('parts') or []) if str(part).strip()]
    return []


def sync_strata_load_args(args, saved):
    """Apply user load checkpoint preferences to Strata's `args`: omit `--prompt-cache` when Auto (-1)."""
    from load_settings import validate
    cleaned, skip = [], False
    for item in args or ():
        if skip:
            skip = False
            continue
        if item == '--prompt-cache':
            skip = True
            continue
        if isinstance(item, str) and item.startswith('--prompt-cache='):
            continue
        cleaned.append(item)
    ckpt = validate(saved or {})['checkpoints']
    if ckpt >= 0:
        cleaned += ['--prompt-cache', str(ckpt)]
    return cleaned


def strata_draft_arguments(args):
    """The draft block Strata is actually launching with, read from its own arguments.

    For Strata the draft is not a per-model preference: `draft_settings.save` writes --draft-model
    and --window straight into the config's args, so `MODEL_PREFERENCES.load()` never has it.  Reading
    the preference there said "no draft" for a model that had one, which is exactly how a working
    --draft-model got stripped from the config."""
    values = [str(item) for item in (args or ())]
    model = ''
    for flag in ('--draft-model', '--dmtp', '--mtp-model'):
        if flag in values[:-1]:
            model = values[values.index(flag) + 1]
            break
    window = 0
    if '--window' in values[:-1]:
        try:
            window = int(values[values.index('--window') + 1])
        except ValueError:
            window = 0
    mtp_window = None
    if '--mtp-window' in values[:-1]:
        try:
            mtp_window = int(values[values.index('--mtp-window') + 1])
        except ValueError:
            mtp_window = None
    # --window N counts the known token and the guesses together, so the guesses are N-1.
    return {'model': model, 'window': window, 'guesses': max(0, window - 1),
            'mtp_window': mtp_window, 'off': '--no-draft' in values}


def strata_parking_configured(args):
    """Whether Strata's parked-conversation cache is on for these launch arguments.

    ``--conversation-cache-dir`` implies the RAM cache too (desktop_runtime adds its
    automatic budget), while a zero MiB budget or an absent flag leaves one active
    conversation only.
    """
    values = list(args or [])
    for index, flag in enumerate(values[:-1]):
        if flag == '--conversation-cache-mib':
            value = str(values[index + 1]).strip().lower()
            if value not in ('', '0', 'off', 'false', 'none'):
                return True
    return '--conversation-cache-dir' in values


def install(a):
    from app_preferences import AppPreferences
    from mcp_options import OPTIONS
    from tool_approvals import APPROVALS
    import thinking_policy
    preferences=AppPreferences()
    manager=EngineManager()
    def _on_engine_update(key):
        if key=='strata':
            exe=updated_executable('strata',RUNTIME_ROOT/'strata/strata-poly.exe')
            if manager.settings.get('strata',{}).get('variant')=='custom' and manager.settings.get('strata',{}).get('executable'):
                exe=Path(manager.settings['strata']['executable'])
            if exe.is_file():
                from runtime_paths import strata_vision_executable
                sync_managed_configs(CONFIG_ROOT,exe,lambda:strata_vision_executable())
    updates=Updates(manager.builds,on_change=_on_engine_update,
                    include_experimental=lambda:preferences.get().get('llama_experimental') is True)
    updates.check(max_age=0);   # every opening looks for every engine
    # The maintainer's signed notices: the last verified file is shown at once, the newest one is looked for.
    from notifications import NOTICES
    NOTICES.load()
    a.PROVIDERS=manager;strata_auto=a.VRAM_AUTO;a.VRAM_AUTO=strata_auto and manager.kind=='strata'
    def _notes_summary(notes,limit=160):
        text=str(notes or '').strip()
        if not text:return ''
        # Release notes mix HTML (llama.cpp's start with <details open>…<summary>): tags are not summary text.
        text=re.sub(r'<[^>\n]{1,200}>',' ',text)
        text=re.sub(r'\[([^\]]+)\]\([^)]+\)',r'\1',text)
        text=re.sub(r'(?m)^\s*(?:#{1,6}\s*|[-*+]\s+|\d+\.\s+)','',text)
        text=re.sub(r'[`*_>~]+','',text)
        text=re.sub(r'\s+',' ',text).strip()
        return text if len(text)<=limit else text[:limit-1].rstrip()+'…'

    def update_payload(state=None):
        state=updates.check() if state is None else state
        state={k:v for k,v in state.items() if k!='channels'}
        try:
            from hardware_stats import profile_snapshot
            from engine_recommendations import recommend
            profile=profile_snapshot();recommended=recommend(profile,state.get('releases') or {})
            state={**state,'hardware':profile,'recommendations':recommended['engines'],'hardware_summary':recommended['summary']}
        except Exception:
            state={**state,'hardware':{},'recommendations':[],'hardware_summary':''}
        # Release notes (up to 100 KB per engine) travelled in every 10 s poll; keep full notes
        # out of the poll and expose only a compact plain-text summary for notification cards.
        def _public_release(release):
            out={k:v for k,v in (release or {}).items() if k!='notes'}
            summary=_notes_summary((release or {}).get('notes'))
            if summary:out['summary']=summary
            return out
        state['releases']={key:_public_release(release) for key,release in (state.get('releases') or {}).items()}
        return state
    original={name:getattr(a,name) for name in ('installed_models','selected_model','engine_health','current_model','load_agent_model','unload_agent_model',
        'change_context','start_engine','stop_engine','stats','require_loaded_model','engine_context','engine_chat_stream','tokenizer_del_modelo','configure_model_draft')}
    default_profiles=json.loads(a.PROFILE_PATH.read_text(encoding='utf8'))['profiles']

    def sync_strata_configs():
        from runtime_paths import strata_vision_executable
        sync_managed_configs(CONFIG_ROOT,manager.executable(),lambda:strata_vision_executable())

    def _prune_deleted_models():
        loaded_id=loaded_model_id() if manager.kind in ('llama','rust','strata') else None
        loaded=set()
        if loaded_id:
            loaded.add(loaded_id)
            if '--' in loaded_id:loaded.add(loaded_id.split('--',1)[1])
        try:
            import combined_models,model_import
            combined_models.cleanup_orphans(loaded_ids=loaded)
            model_import.prune_missing_models(loaded_ids=loaded)
        except Exception:
            pass
        record=DATA_ROOT/'llama-added.json'
        if record.exists():
            entries=_read_json(record,[])
            kept=[]
            for entry in entries:
                raw=str((entry or {}).get('path') or '')
                p=Path(raw) if raw else None
                if p and p.suffix.lower()=='.gguf' and not p.is_file() and (not p.anchor or Path(p.anchor).exists()) and entry.get('id') not in loaded:
                    continue
                kept.append(entry)
            if len(kept)!=len(entries):
                from ui_preferences import atomic_json
                atomic_json(record,kept)

    def models():
        if manager.kind in ('llama','rust','strata'):_prune_deleted_models()
        if manager.kind=='strata':
            if not updates.installing and manager.executable().is_file():sync_strata_configs()
            return original['installed_models']()
        if manager.kind=='maya':
            import maya_engine
            maya_root=maya_engine.resolve_root(manager.settings.get('maya',{}).get('root'))
            maya_items=maya_engine.list_configs(maya_root)
            ignored=set(_read_json(a.PROFILE_PATH,{}).get('ignored_models',[]))
            entries=[]
            for item in maya_items:
                identifier=item['id']
                if identifier in ignored:continue
                kv_opts_list=list(item['schema'].get('kv_options',()))
                kv_val=(item.get('kv_cache') if item['family']=='minimax' else item.get('kv')) or (kv_opts_list[0] if kv_opts_list else 'fp16')
                baseline={'sampling':default_profiles['code']['sampling'],'effort':item.get('reasoning_effort') or 'high','rounds':50,'context':item.get('context') or 32768,'kv':kv_val}
                pref=a.MODEL_PREFERENCES.get(identifier,baseline,path=item.get('model_path') or item.get('path'),name=item.get('model_name') or item.get('family_label'))
                kv_opts=[{'value':opt,'label':opt.upper(),'description':'Formato de caché KV configurado en Project Maya.'} for opt in kv_opts_list]
                kv_cur=pref.get('kv',kv_val)
                if kv_opts_list and kv_cur not in kv_opts_list:kv_cur=kv_val
                entries.append({**item,'id':identifier,'config':item['config_path'],'gguf_name':item['model_name'],'display_name':item['model_name'],
                    'backend':'Project Maya · '+item['family_label'],'context':pref['context'],'status':'loaded' if manager.loaded==identifier else 'available',
                    'current':manager.loaded==identifier,'agent_profiles':default_profiles,'preferences':pref,
                    'kv':{'current':kv_cur,'options':kv_opts},
                    'draft':{'integrated':False,'available':False,'files':[],'tokens':0,'source':item.get('draft') or 'auto'},
                    'vision_settings':{'enabled':bool(item.get('images')),'mmproj':'','supported':not item['schema'].get('text_only',False),'encoder_available':True,'encoder':'Integrado en Project Maya'},
                    'maya_config':item})
            return {'models':entries,'data':entries,'loaded':bool(manager.loaded),'loaded_model':manager.loaded,'engine_online':bool(maya_root and (entries or manager.online)),
                    'manual_loading':True,'current':manager.loaded,'profiles':default_profiles,'profile_version':1,'preparation':a.PREPARATION.snapshot()}
        entries=[]
        if manager.kind in ('llama','rust'):
            sources=a.registry.discover(CONFIG_ROOT)
            extra=DATA_ROOT/'llama-added.json'
            if extra.exists():
                imported=_read_json(extra,[])
                # A file registered in Strata and the shared local catalogue is one model.
                # Prefer the explicitly imported entry so its per-engine settings remain visible.
                imported_paths={os.path.normcase(str(Path(item['path']).resolve())) for item in imported if item.get('path')}
                sources=imported+[item for item in sources if not item.get('path') or os.path.normcase(str(Path(item['path']).resolve())) not in imported_paths]
        else:sources=[{**item,'id':manager.remote_identifier(item),'remote_id':item['id'],'display_name':item.get('display_name') or item['id'],'path':None,'backend':manager.settings.get('api',{}).get('name','API'),'remote':True} for item in manager.remote_models]
        ignored=set(_read_json(a.PROFILE_PATH,{}).get('ignored_models',[]))
        from draft_models import has_head as draft_has_head, find_mtp_file as draft_find_mtp, model_layers as draft_model_layers
        # A combined model is shown by the name the user gave it (its file is only a link named after its id).
        try:
            import combined_models
            combined={item['model']:item['name'] for item in combined_models.listing()}
        except Exception:
            combined={}
        for source in sources:
            original_id=source['id'];identifier=(('rust--' if manager.kind=='rust' else 'llama--')+original_id) if manager.kind in ('llama','rust') else original_id
            if original_id in ignored or identifier in ignored:continue
            baseline={'sampling':default_profiles['code']['sampling'],'effort':'default' if manager.kind=='api' else 'high','rounds':50,'context':source.get('context') or 16384,'kv':'fp16'}
            if original_id in a.MODEL_PREFERENCES.creators:a.MODEL_PREFERENCES.creators[identifier]=a.MODEL_PREFERENCES.creators[original_id]
            pref=a.MODEL_PREFERENCES.get(identifier,baseline,path=source.get('path'),name=source.get('display_name') or source.get('id'))
            folder=DATA_ROOT/'llama-configs';folder.mkdir(exist_ok=True);config=folder/(hashlib.sha256(identifier.encode()).hexdigest()[:24]+'.json')
            saved=_read_json(config,{})
            config_data={**saved,'engine_kind':manager.kind,'model_name':identifier,'args':['--model',source.get('path') or ''],'context':pref['context']}
            if not config.exists():config.write_text(json.dumps(config_data),encoding='utf8')
            path=source.get('path');name=combined.get(original_id) or (source.get('display_name') if original_id.startswith('local-') else (Path(path).name if path else source['display_name']))
            kv_opts=a.kv_settings.kv_options_for_engine(manager.kind,manager.executable()) if manager.kind in ('llama','rust') else []
            kv_vals=[o['value'] for o in kv_opts]
            kv_raw=pref.get('kv','fp16')
            kv_cur=kv_raw if kv_raw in kv_vals else (a.kv_settings._LLAMA_TO_CANON.get(a.kv_settings.map_kv_for_engine('llama',kv_raw,manager.executable()),'fp16') if manager.kind=='llama'
                    else a.kv_settings._RUST_TO_CANON.get(a.kv_settings.map_kv_for_engine('rust',kv_raw,manager.executable()),'fp16') if manager.kind=='rust' else kv_raw)
            layer_info=draft_model_layers(path) if manager.kind in ('llama','rust') and path else {'block_count':None,'moe':False}
            entries.append({**source,'id':identifier,'config':str(config),'gguf_name':name,'display_name':name,'context':pref['context'] if manager.kind in ('llama','rust') else source.get('context'),
                'block_count':layer_info['block_count'],'moe':layer_info['moe'],
                'status':'loaded' if manager.loaded==identifier else 'available','current':manager.loaded==identifier,'agent_profiles':default_profiles,'preferences':pref,
                'kv':{'current':kv_cur,'options':kv_opts},
                'draft':{'integrated':(draft_has_head(path) if manager.kind in ('llama','rust') and path else False),'detected_path':(draft_find_mtp(path) if manager.kind=='llama' and path else ''),'available':False,'files':[],'tokens':0,'source':'off'},'vision_settings':{'enabled':bool(saved.get('mmproj')),'mmproj':saved.get('mmproj',''),'supported':manager.kind=='llama','encoder_available':True,'encoder':'Integrado en llama.cpp'},'llama_settings':saved})
        return {'models':entries,'data':entries,'loaded':bool(manager.loaded),'loaded_model':manager.loaded,'engine_online':manager.online or manager.kind in ('llama','rust'),
                'manual_loading':True,'current':manager.loaded,'profiles':default_profiles,'profile_version':1,'preparation':a.PREPARATION.snapshot()}

    def api_model_visibility():
        """Every API model, including the hidden ones, for the model manager."""
        profile=_read_json(a.PROFILE_PATH,{})
        hidden=set(profile.get('ignored_models',[])) if isinstance(profile.get('ignored_models',[]),list) else set()
        rows=[]
        for item in manager.remote_models:
            identifier=manager.remote_identifier(item)
            rows.append({'id':identifier,'model_id':item.get('id'),'name':item.get('display_name') or item.get('id'),
                         'reported_display_name':item.get('reported_display_name') or item.get('id'),
                         'custom_name':bool(item.get('custom_name')),
                         'hidden':identifier in hidden,'context':item.get('context'),'reported_context':item.get('reported_context'),
                         'context_source':item.get('context_source','unknown'),
                         'max_output_tokens':item.get('max_output_tokens'),'reported_max_output_tokens':item.get('reported_max_output_tokens'),
                         'max_output_source':item.get('max_output_source','unknown'),
                         'vision':item.get('vision',True),'vision_mode':item.get('vision_mode','auto'),'vision_reported':item.get('vision_reported'),
                         'reasoning_efforts':item.get('reasoning_efforts'),'reasoning_efforts_source':item.get('reasoning_efforts_source','default'),
                         'in_use':manager.loaded==identifier})
        return {'models':rows,'hidden_count':sum(1 for row in rows if row['hidden']),'total':len(rows)}

    def set_api_model_visibility(model_id=None,hidden=False,hidden_all=None):
        """Hide/show one API model or all models of the active connection (keeping any in-use model visible)."""
        if manager.kind!='api':raise ValueError('Conecta una API para administrar sus modelos.')
        profile=_read_json(a.PROFILE_PATH,{})
        ignored=list(profile.get('ignored_models',[])) if isinstance(profile.get('ignored_models',[]),list) else []
        if hidden_all is not None:
            all_ids=[manager.remote_identifier(m) for m in manager.remote_models]
            if hidden_all:
                for identifier in all_ids:
                    if identifier!=manager.loaded and identifier not in ignored:
                        ignored.append(identifier)
            else:
                all_set=set(all_ids)
                ignored=[identifier for identifier in ignored if identifier not in all_set]
        else:
            item=next((model for model in manager.remote_models if manager.remote_identifier(model)==model_id),None)
            if not item:raise ValueError('Ese modelo no está en la conexión API actual.')
            if hidden and manager.loaded==model_id:raise ValueError('Ese modelo está en uso. Deja de usarlo antes de ocultarlo.')
            if hidden and model_id not in ignored:ignored.append(model_id)
            if not hidden:ignored=[identifier for identifier in ignored if identifier!=model_id]
        profile['ignored_models']=ignored
        from ui_preferences import atomic_json
        atomic_json(a.PROFILE_PATH,profile)
        return api_model_visibility()

    def maya_model_executable(model):
        """The Maya binary a model's config runs, or None (not prepared yet)."""
        import maya_engine
        if not model or not model.get('config'):return None
        cfg=maya_engine._read_json(Path(model['config']),{})
        root=maya_engine.resolve_root(manager.settings.get('maya',{}).get('root'))
        exe=Path(str(cfg.get('exe') or '')) if isinstance(cfg,dict) else Path('')
        if str(exe) and not exe.is_absolute() and root:exe=root/exe
        if str(exe) and exe.is_file():return exe
        if root:
            family=maya_engine.config_family(cfg,Path(model['config'])) if isinstance(cfg,dict) else ''
            name={'deepseek':'maya-ds4','minimax':'maya-mm3'}.get(family,'maya')
            found=maya_engine.find_binaries(root).get(name)
            if found and Path(found).is_file():return Path(found)
        return None

    def selected(name):
        if manager.kind=='strata':return original['selected_model'](name)
        item=next((item for item in models()['data'] if item['id']==name),None)
        if not item:raise ValueError('Ese modelo no está disponible en el motor seleccionado.')
        return item

    def _clear_hw_cache():
        from memory_estimate import invalidate_hardware_cache
        invalidate_hardware_cache()

    def _active_engine_pids():
        pids=[]
        proc=getattr(a,'_SERVER_PROCESS',None) if manager.kind=='strata' else manager.process
        if proc is not None and proc.poll() is None:
            pids.append(proc.pid)
            try:pids.extend(child.pid for child in psutil.Process(proc.pid).children(recursive=True))
            except Exception:pass
        return pids

    def local_model_loaded():
        """A model in memory on a local engine. A provider (API) model is only a selection: nothing to unload
        before updating engines or the app (users were asked to "unload" an API model, then it failed anyway)."""
        return manager.kind!='api' and bool((health() or {}).get('loaded'))

    def loaded_model_id():
        """Active local model ID in memory across llama.cpp, Strata, Strata Rust and Maya."""
        state=health() or {}
        return state.get('model') if (manager.kind!='api' and state.get('loaded')) else None

    def local_preparing():
        return manager.kind!='api' and bool(a.PREPARATION.snapshot().get('active'))

    def health():
        if manager.kind=='strata':return original['engine_health']()
        if manager.kind in ('llama','rust','maya') and manager.process and manager.process.poll() is not None:manager.stop();_clear_hw_cache()
        return {'status':'ok','loaded':bool(manager.loaded),'model':manager.loaded}

    def _active_parts(model, name):
        """The shards of the profile chosen for this model ([] = the ones the model came with)."""
        return profile_parts(a.MODEL_PREFERENCES, model, name)

    def _engine_takes_ple():
        """llama.cpp (b12973+) reads extra shards with --ple, whatever they are called and wherever they are, and
        then skips the part the model came with."""
        if manager.kind not in ('llama', 'rust'):
            return False
        try:
            import engine_options
            text = engine_options.help_text(manager.kind, manager.executable())
            return '--ple' in text or '--shard' in text
        except Exception:
            return False

    def _apply_parts(model, name):
        """Leave the profile's shards in place before the engine starts: as --ple when the engine takes them, else
        as hard links with the names the model expects (the model's own parts are kept beside them)."""
        weight = _table_weight(model)
        if not weight:
            return
        import engram
        chosen = _active_parts(model, name)
        if chosen and _engine_takes_ple():
            model['parts'] = chosen
            return
        engram.apply_parts(weight, chosen)

    def _table_weight(model):
        from context_limits import _weights
        try:
            return _weights(model)
        except Exception:
            return None

    def _prepare_strata_config(name,force=False):
        if not name or (not force and (health() or {}).get('loaded')):return
        model=selected(name);saved=a.MODEL_PREFERENCES.load(name)
        _apply_parts(model,name)
        from ui_preferences import atomic_json
        import engine_options,vram_policy
        file=Path(model['config'])
        try:cfg=json.loads(file.read_text(encoding='utf-8-sig'))
        except (OSError,ValueError,TypeError):return
        dirty=False
        # "warm_start" (serve/server.py): after a load the engine reads, in the background, the system
        # prompt and tools the last conversation started with, so the first message reads only itself
        # (measured: 4271 tokens in 6.4 s before the first reply). A message arriving first stops that read.
        if cfg.get('warm_start') is not True:
            cfg['warm_start']=True;dirty=True
        args=list(cfg.get('args') or [])
        cleaned=sync_strata_load_args(args,saved)
        if cleaned!=args:
            cfg['args']=cleaned;dirty=True
        # The engine's other options (threads, expert placement, caches…): what V-Agent applied last
        # time is taken out first, so going back to the engine default really removes the flag.
        options=dict((a.MODEL_PREFERENCES.records.get(name) or {}).get('engine') or {})
        # Older versions also kept draft --window as an engine option.  The draft panel owns it now;
        # migrate an old value into a config that has none, then ignore the stale preference.
        legacy_window=options.pop('window',None)
        if type(legacy_window) is int and legacy_window>0 and '--window' not in (cfg.get('args') or []):
            cfg['args']=[*(cfg.get('args') or []),'--window',str(legacy_window)];dirty=True
        previous=cfg.get('_val_engine_options') or []
        applied=list(previous)
        # On hybrid-GPU / dedicated-compute PCs (NVIDIA, AMD, or Intel) where the primary GPU drives no display
        # (desktop runs on iGPU), auto-enable --vram-physical (when supported), --vram-pool, and the 256 MiB reserve
        # floor unless the user explicitly opted out.
        import hardware_stats
        headless_gpu=(hardware_stats.gpu_drives_display() is False)
        effective_options=dict(options)
        if headless_gpu and effective_options.get('vram_physical') is None:
            effective_options['vram_physical']=True
        if headless_gpu and effective_options.get('vram_pool') is None and not effective_options.get('kv_whole'):
            effective_options['vram_pool']=True
        if effective_options or previous:
            text=engine_options.help_text('strata',manager.executable())
            arch=a.kv_settings.describe(file).get('architecture')
            next_args,applied=engine_options.apply('strata',cfg.get('args',[]),effective_options,text,previous,arch=arch)
            if next_args!=cfg.get('args') or applied!=previous:
                cfg['args']=next_args;cfg['_val_engine_options']=applied;dirty=True
        # Keep VRAM reserve under the user's or engine's own policy: never force it down to 256 MiB on a display GPU.
        # If the user configured vram_reserve_mib in Engine Options, preserve it across idle/turns via set_manual;
        # on any headless GPU (NVIDIA, AMD, or Intel), pin the 256 MiB floor unless the user opted out of physical
        # VRAM mode; otherwise let Strata decide its own default.
        manual_reserve=options.get('vram_reserve_mib')
        if manual_reserve is not None:
            vram_policy.set_manual(int(manual_reserve),clamp=False)
            if cfg.pop('_val_auto_reserve',None) is not None:
                dirty=True
        else:
            vram_policy.set_manual(None)
            if headless_gpu and effective_options.get('vram_physical') is not False:
                pinned=vram_policy.set_reserve(cfg.get('args',[]),vram_policy.FLOOR_MIB)
                if pinned!=cfg.get('args') or not cfg.get('_val_auto_reserve'):
                    cfg['args']=pinned;cfg['_val_auto_reserve']=True;dirty=True
            elif (cfg.pop('_val_auto_reserve',False) or cfg.get('_val_managed_engine')) and '--vram-reserve-mib' in (cfg.get('args') or ()):
                stripped=engine_options.without('strata',cfg.get('args',[]),('vram_reserve_mib',))
                if stripped!=cfg.get('args'):
                    cfg['args']=stripped;dirty=True
        elastic_choice=options.get('vram_elastic') if 'vram_elastic' in applied else None
        if elastic_choice is True:
            if cfg.get('vram_elastic') is not True:
                cfg['vram_elastic']=True;dirty=True
            if isinstance(cfg.get('vision'),dict) and cfg['vision'].get('elastic') is not True:
                cfg['vision']['elastic']=True;dirty=True
        elif 'vram_elastic' in applied:
            if cfg.get('vram_elastic') is not False:
                cfg['vram_elastic']=False;dirty=True
            if isinstance(cfg.get('vision'),dict) and cfg['vision'].get('elastic') is not False:
                cfg['vision']['elastic']=False;dirty=True
        elif 'vram_elastic' in previous:
            if cfg.pop('vram_elastic',None) is not None:dirty=True
            if isinstance(cfg.get('vision'),dict) and cfg['vision'].pop('elastic',None) is not None:dirty=True
        args=cfg.get('args') or []
        for dir_flag,budget_flag,fallback_budget,opt_key,budget_key in (
            ('--conversation-cache-dir','--conversation-cache-mib','auto','conversation_cache_persist','conversation_cache_mib'),
            ('--shared-prefix-dir','--shared-prefix-mib','512','shared_prefix_persist','shared_prefix_mib'),
        ):
            if dir_flag in args:
                idx=args.index(dir_flag)
                if idx+1<len(args):
                    try:Path(args[idx+1]).mkdir(parents=True,exist_ok=True)
                    except OSError:pass
                if budget_flag not in args:
                    args=list(args)+[budget_flag,fallback_budget]
                    cfg['args']=args;dirty=True
            elif opt_key in previous and opt_key not in applied and opt_key not in options and options.get(budget_key) is None:
                if budget_flag in args:
                    i=args.index(budget_flag)
                    if i+1<len(args) and str(args[i+1])==fallback_budget:
                        args=args[:i]+args[i+2:]
                        cfg['args']=args;dirty=True
        # The draft the panel picked already lives in these args: draft_settings.save writes --draft-model
        # and --window there, because Strata never gets a per-model draft preference.  So the args are the
        # source of truth for the draft and are left exactly as they are: `MODEL_PREFERENCES.load()` is only
        # the engine's *load* subsection, and reading the draft from it said "no draft" for a model that had
        # one, which is how a working --draft-model came to be stripped out of this very config.
        if dirty:atomic_json(file,cfg)

    def load(name,context=None):
        if updates.installing:raise ValueError('Espera a que termine la comprobación o actualización del motor.')
        if manager.kind=='strata':
            sync_strata_configs()
            # A model registered earlier, or an engine update that dropped a family: say so now,
            # instead of three engine restarts and an English stack of log lines.
            cfg={}
            try:
                cfg=json.loads(Path(selected(name)['config']).read_text(encoding='utf-8-sig'));args=cfg.get('args',[])
                model_file=args[args.index('--model')+1] if '--model' in args else None
            except (OSError,ValueError,KeyError,IndexError):model_file=None
            if model_file:
                from model_import import strata_rejection,unsupported_message
                rejected=strata_rejection(cfg.get('exe',''),model_file)
                if rejected:raise ValueError(unsupported_message(rejected))
            # A model added from a list was only registered; its tokenizer is prepared now, once.
            if cfg.get('_val_prepare_pending'):
                from model_import import prepare_local_model
                prepare_local_model(selected(name)['config'])
        if manager.kind=='strata':
            _prepare_strata_config(name,force=True)
            try:return original['load_agent_model'](name,context)
            finally:_clear_hw_cache()
        model=selected(name);notice=None
        _apply_parts(model,name)
        # A context asked for is checked by /api/load; the one saved for the model (an import can save any size up to
        # the sanity ceiling) reaches the engine as it is, so it is held to what the model says it has.
        wanted=context if context is not None else context_limits.fit(model,model['preferences']['context'])
        from model_preparation import LoadCancelled
        try:
            try:manager.load(model,wanted,a.PREPARATION)
            except ValueError as error:
                # llama.cpp offers a KV format (e.g. f8_e4m3) that this architecture refuses: load again with the
                # nearest one it takes, keep it for this model and say so, instead of a model that never loads.
                options=[item['value'] for item in (model.get('kv') or {}).get('options',[])]
                current=(model.get('preferences') or {}).get('kv')
                fallback='q8_0' if 'q8_0' in options and current!='q8_0' else 'fp16'
                if manager.kind!='llama' or 'no admite la caché KV' not in str(error) or current==fallback or a.PREPARATION.cancelled.is_set():raise
                a.MODEL_PREFERENCES.save(name,{'kv':fallback})
                model=selected(name)
                manager.load(model,wanted,a.PREPARATION)
                notice='llama.cpp no admite la caché KV {} con este modelo; se ha cargado con {}.'.format(str(current).upper(),fallback.upper())
        except LoadCancelled:
            return {'status':'cancelled','loaded':False,'loaded_model':None,'engine_online':False,
                    'preparation':a.PREPARATION.snapshot()}
        finally:_clear_hw_cache()
        return {'status':'loaded','model':model,'loaded':True,'loaded_model':name,'engine_online':True,'preparation':a.PREPARATION.snapshot(),
                **({'notice':notice} if notice else {})}

    def context(tokens,name=None):
        if manager.kind=='strata':
            target=name or a.current_model()[0]
            if target:_prepare_strata_config(target,force=True)
            return original['change_context'](tokens,name)
        if manager.kind=='api':raise ValueError('El contexto del modelo externo lo administra el proveedor.')
        name=name or manager.loaded
        if not name:raise ValueError('Selecciona o carga un modelo para ajustar su contexto.')
        selected(name);reloaded=manager.loaded==name
        a.MODEL_PREFERENCES.save(name,{'context':tokens})
        if reloaded:manager.stop();load(name,tokens)
        return {'status':'ok','context':tokens,'model':name,'reloaded':reloaded}

    def require(name):
        if manager.kind=='strata':return original['require_loaded_model'](name)
        if not manager.loaded:raise a.ModelStateError('Selecciona y carga un modelo en el motor actual.')
        if name not in (None,'','any','default',manager.loaded):raise a.ModelStateError('El modelo seleccionado no está cargado.')
        return manager.loaded

    def stream(payload,control):
        conv_id=payload.get('conversation_id')
        clean_payload={k:v for k,v in payload.items() if k!='conversation_id'}
        model_id=clean_payload.get('model') or (None if manager.kind=='strata' else manager.loaded)
        info=thinking_policy.capability(selected(model_id),manager.kind)
        kwargs=clean_payload.get('chat_template_kwargs') if isinstance(clean_payload.get('chat_template_kwargs'),dict) else {}
        thinking_policy.apply(clean_payload,clean_payload.get('reasoning_effort') or ('none' if kwargs.get('enable_thinking') is False else info['default']),info)
        if manager.kind=='strata':yield from original['engine_chat_stream'](clean_payload,control)
        else:
            if manager.kind=='api':
                remote=manager.selected_remote()
                if not remote:raise a.ModelStateError('Selecciona un modelo de la API antes de chatear.')
                clean_payload={**clean_payload,'model':remote['id']}
            yield from manager.stream(clean_payload,control,conversation_id=conv_id)

    def stats():
        if manager.kind=='strata':return system_metrics(original['stats']())
        metrics=manager.metrics();usage=a.context_usage(metrics,bool(manager.loaded))
        # Each engine's own figures (EngineManager.metrics): nothing here is computed from text sizes.
        last=metrics.get('last') or {}
        return a.apply_turn_last_metrics(system_metrics({'engine_online':manager.online or manager.kind in ('llama','rust','maya'),'loaded':bool(manager.loaded),'model':manager.loaded,'preparation':a.PREPARATION.snapshot(),
                'live':metrics['live'],'last':{'decode':last.get('decode'),'prefill':last.get('prefill'),'prompt_ms':last.get('prompt_ms'),'prompt_read':last.get('prompt_read')},'context_usage':usage,
                'last_usage':dict(manager.last_usage or {}),
                **a.hardware_stats.snapshot()}))

    import psutil
    logical_cpus=psutil.cpu_count()
    def system_metrics(result):
        result['cpu']={'percent':psutil.cpu_percent(interval=None),'logical':logical_cpus}
        try:
            disk=psutil.disk_usage(str(DATA_ROOT))
            result['storage']={'used_gib':round(disk.used/2**30,1),'total_gib':round(disk.total/2**30,1),'percent':disk.percent}
        except OSError:result['storage']={}
        return result

    def annotated_models():
        result=models()
        for model in result.get('data',[]):
            model['thinking']=thinking_policy.capability(model,manager.kind)
            # The model's own maximum context (its GGUF, or what the provider reports), on every engine.
            model['max_context']=context_limits.native(model)
        return result
    a.PROMPT_TOKEN_COUNTER=lambda messages,tools:(a.count_local_prompt_tokens(messages,tools) if manager.kind=='strata' else manager.count_prompt_tokens(messages,tools))
    manager.on_live=getattr(a,'notify_stats',None)
    def _local_subagent_cache_ok():
        """True when Strata has parked-conversation memory, so a child does not evict the parent."""
        if manager.kind != 'strata':
            return False
        try:
            name = manager.loaded or a.current_model()[0]
            if not name:
                return False
            item = a.selected_model(name)
            cfg = json.loads(Path(item.get('config') or '').read_text(encoding='utf-8-sig'))
            return strata_parking_configured(cfg.get('args'))
        except Exception:
            return False
    a.LOCAL_SUBAGENT_CACHE_OK=_local_subagent_cache_ok
    a.REMOTE_ENGINE=lambda:manager.kind=='api';a.ENGINE_KIND=lambda:manager.kind;a.installed_models=annotated_models;a.selected_model=selected;a.engine_health=health;a.load_agent_model=load;a.require_loaded_model=require;a.change_context=context;a.engine_chat_stream=stream;a.stats=stats
    a.current_model=lambda:original['current_model']() if manager.kind=='strata' else (manager.loaded,selected(manager.loaded).get('config') if manager.loaded else None)
    def _unload():
        try:return original['unload_agent_model']() if manager.kind=='strata' else manager.release_remote() if manager.kind=='api' else manager.stop()
        finally:_clear_hw_cache()
    def _stop(*args,**kwargs):
        try:return original['stop_engine'](*args,**kwargs) if manager.kind=='strata' else manager.stop()
        finally:_clear_hw_cache()
    a.unload_agent_model=_unload
    a.stop_engine=_stop
    def _start(name=None):
        if manager.kind=='strata':
            if not updates.installing and manager.executable().is_file():sync_strata_configs()
            target=name or next((m['id'] for m in a.registry.discover(CONFIG_ROOT) if m.get('status')!='unavailable'),None)
            if target:_prepare_strata_config(target)
            return original['start_engine'](name)
        return {'status':'ready','engine_online':True} if manager.kind in ('llama','rust','maya') else manager.connect()
    a.start_engine=_start
    a.tokenizer_del_modelo=lambda *args:original['tokenizer_del_modelo'](*args) if manager.kind=='strata' else None
    a.engine_context=lambda:original['engine_context']() if manager.kind=='strata' else manager.metrics()['engine'].get('max_context')
    a.kv_settings.FORMATS['bf16']=('BF16','Formato BF16 de llama.cpp.')
    # No check of its own here: a format this build or model does not take is refused by the engine at load, with
    # its own message.  The lists the interface offers come from the installed executables.
    from local_console import ConsoleHub, pty_available
    from browser_bridge import BrowserBridge
    console=ConsoleHub()
    browser=BrowserBridge()
    if hasattr(a,'CONVERSATION_REMOVAL_HOOKS'):
        a.CONVERSATION_REMOVAL_HOOKS.append(
            lambda chat_id, root=None: console.release_workspace(owner_id=chat_id, root=root))
    if hasattr(a,'ACCESS_CHANGE_HOOKS'):
        def _on_access_change(new_mode, prev_mode):
            if new_mode == 'sandbox' and prev_mode == 'full_pc':
                console.lockdown_for_sandbox()
                mcp_hub = getattr(a, 'HUB', None)
                pc_srv = getattr(mcp_hub, 'servers', {}).get('pc') if mcp_hub is not None else None
                if pc_srv is not None:
                    try:
                        pc_srv.close()
                    except Exception:
                        pass
            elif new_mode == 'full_pc' and prev_mode == 'sandbox':
                console.reset_for_full_pc()
        a.ACCESS_CHANGE_HOOKS.append(_on_access_change)
    import atexit
    atexit.register(console.close)
    atexit.register(browser.close)
    import extensions
    catalog=extensions.Catalog();catalog.refresh()
    import model_hub,external_models,model_mover

    def add_gguf(path,name=None,settings=None,engine=None):
        kind=engine or manager.kind
        return import_external_model(path,name,settings,kind,a.MODEL_PREFERENCES,manager.executable() if kind==manager.kind else None)

    def hub_register(path,job):
        """A downloaded model is added for every local engine, whichever is active and whether or not the
        installed Strata runs its architecture yet (it is asked at load). Strata's registry is the shared one:
        llama.cpp and Strata Rust list its models too, while a model added only for llama.cpp never reached
        Strata, and had to be added by hand once Strata supported it. Returns the id in the active engine.

        A version of a part chosen in the browser (an n-gram table in Q8_0, BF16…) keeps its own published name, and a
        part taken from a file already on this PC stays where it is: the download then becomes a combined model of the
        two files, named after both (combined_models)."""
        from engram import display_stem
        name=display_stem(Path(job['name']).name)
        parts=job.get('parts') or []
        files=[Path(f) for f in (job.get('files') or [])]
        # The two files of a two-part model as they are on disk, when one is not the published part in this folder.
        if len(parts)==2 and len(files)==2 and any(part.get('replaces') or part.get('local') for part in parts):
            import combined_models
            same=lambda a,b:os.path.normcase(os.path.abspath(str(a)))==os.path.normcase(os.path.abspath(str(b)))
            for item in combined_models.listing():
                parts_of=item.get('parts') or []
                if len(parts_of)==2 and same(parts_of[0],files[0]) and same(parts_of[1],files[1]) and not item.get('missing'):
                    return active_model_id(item['model'])   # already put together: the same model, not a copy
            # Named after the model and each file that is not its published part (the other version, or yours).
            odd=[file.name.rsplit('.',1)[0] for part,file in zip(parts,files) if part.get('replaces') or part.get('local')]
            entry=combined_models.save(' · '.join([name]+odd),files[0],files[1])
            return active_model_id(entry['model'])
        try:
            shared=add_gguf(path,name,engine='strata')['id']
        except (ValueError,OSError) as error:
            # No usable chat template, for example: it can still run on llama.cpp with the engine's own.
            print('[models] download kept for llama.cpp only: '+str(error)[:200],flush=True)
            return add_gguf(path,name,engine='rust' if manager.kind=='rust' else 'llama')['id']
        return active_model_id(shared)

    def active_model_id(shared):
        """The id the active engine lists a model of the shared registry under."""
        return ('rust--' if manager.kind=='rust' else 'llama--')+shared if manager.kind in ('llama','rust') else shared

    def combined_ids(item):
        return {item.get('model'),'llama--'+str(item.get('model')),'rust--'+str(item.get('model'))}

    def known_parts(items=None):
        """The split parts in every folder V-Agent knows of: the download folder and the external model folders (with
        two levels of subfolders), and the folder of each added model and combined part (only that folder: a model at
        the root of a drive made the whole drive be searched, which was slow)."""
        import combined_models
        items=combined_models.listing() if items is None else items
        deep=[str(hub_downloads.folder())]+external_models.folders()
        shallow=[str(Path(part).parent) for item in items for part in item.get('parts') or []]
        try:
            for entry in models().get('data',[]):
                if entry.get('path') and combined_models.LINK_FOLDER not in Path(entry['path']).parts:shallow.append(str(Path(entry['path']).parent))
        except Exception:
            pass
        clean=lambda folders:list({os.path.normcase(str(Path(combined_models.folder_path(f)))):str(Path(combined_models.folder_path(f))) for f in folders if f}.values())
        return combined_models.candidates(clean(deep),shallow=clean(shallow))   # a file seen twice is listed once

    def combined_payload(scan=True):
        """The combined models and only the parts previously chosen for combinations (never scans disk)."""
        import combined_models
        items=combined_models.listing()
        owners={item['id']:combined_models.model_owner(items,item['model']) for item in items if item.get('model')}
        listed=[{**item,'model':active_model_id(item['model']) if owners.get(item['id'])==item['id'] else ''} for item in items]
        if not scan:return {'items':listed}
        return {'items':listed,**combined_models.chosen_parts(items)}

    hub_downloads=model_hub.Downloads(register=hub_register)
    model_moves=model_mover.ModelMover(hub_downloads.folder,add_gguf)

    def registered_paths():
        entries=models().get('data',[])
        return {os.path.normcase(str(Path(item['path']).resolve())) for item in entries if item.get('path')}

    def model_settings(model_id):
        item=selected(model_id)
        # Strata's raw registry entry does not include the user's preferences.
        item=next((entry for entry in models().get('data',[]) if entry.get('id')==item['id']),item)
        pref=item.get('preferences') or {}
        settings={'name':item.get('display_name') or model_id,'path':item.get('path'),'sampling':pref.get('sampling') or {},
                  'context':pref.get('context'),'kv':pref.get('kv')}
        template=(item.get('llama_settings') or {}).get('template')
        if not template and manager.kind=='strata':
            cfg=_read_json(item['config'],{})
            template=str(Path(cfg.get('tokenizer') or '')/'chat_template.jinja')
        if template and Path(template).is_file():settings['template']=Path(template).read_text(encoding='utf-8-sig')
        return settings

    def automatic_updates():
        """Shortly after start: apply the newest signed minor update (1.0.0 C1, C2…) and fetch
        a newer installer if there is one, retrying promptly on transient network errors."""
        import time
        time.sleep(1.5)
        backoff=(20,45,90,180,300)
        def run_loop(step,normal_interval):
            failures=0
            while True:
                ok=False
                try:
                    ok=bool(step())
                except Exception:
                    ok=False
                if ok:
                    failures=0
                    time.sleep(normal_interval)
                else:
                    delay=backoff[min(failures,len(backoff)-1)]
                    failures+=1
                    time.sleep(delay)
        def update_step():
            """One update check for both kinds, as OpenCode and Qoder do (one query, the newest version wins).

            Minor updates were checked every 30 minutes and applied, new versions only every 6 hours: after a minor
            update the app kept saying "minor update applied" while a new version stayed unseen for hours. Now
            the new version is looked for first; when there is one, minor updates for the version being replaced
            are not applied (the new version brings its own). Both checks run on every pass, so the interface keeps
            its slow polling while a new version waits; each reads the release list conditionally (ETag), so
            checking often costs nothing when nothing changed."""
            from app_updates import UPDATES
            from components import COMPONENTS
            # The engines too (llama.cpp, Strata, Strata Rust, Project Maya): a new build shows without searching
            # by hand. It runs in its own thread and only says what is there; installing stays the user's choice.
            try:updates.check(max_age=UPDATE_EVERY-60)
            except Exception:pass
            # And the maintainer's notices (signed, see notifications.py).
            try:NOTICES.check(max_age=UPDATE_EVERY-60)
            except Exception:pass
            app=UPDATES.check()
            minor=COMPONENTS.check()
            if minor.get('error'):return False
            if minor.get('available') and not app.get('available'):COMPONENTS.apply()
            return not app.get('error')
        # Every 30 minutes (the owner's choice): V-Agent, its minor updates and every engine.
        threading.Thread(target=run_loop,args=(update_step,UPDATE_EVERY),daemon=True,name='v-agent-update-check').start()
    threading.Thread(target=follow_desktop,name='v-agent-desktop-watch',daemon=True).start()
    def prune_updates():
        """Off the start-up path: installers already installed and minor-update leftovers of other versions."""
        try:
            from app_updates import UPDATES as app_update
            app_update.prune_installed()
        except Exception:pass
        try:
            import components
            components.prune()
        except Exception:pass
    threading.Thread(target=prune_updates,name='v-agent-update-prune',daemon=True).start()
    if os.environ.get('V_AGENT_NO_AUTO_UPDATE')!='1':
        threading.Thread(target=automatic_updates,name='v-agent-auto-updates',daemon=True).start()

    old_handler=a.Handler
    class Handler(old_handler):
        def do_GET(self):
            if self.path.split('?',1)[0]=='/api/harness/goal':
                # The goal window reads the conversation's objective here.
                from urllib.parse import parse_qs,urlsplit
                try:
                    import planning_tools
                    chat=(parse_qs(urlsplit(self.path).query).get('conversation_id') or [''])[0]
                    self._json(200,{'goal':planning_tools.goal_snapshot(chat) if chat else None})
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path.split('?',1)[0]=='/api/harness/plan':
                # The plan window reads the conversation's checklist here.
                from urllib.parse import parse_qs,urlsplit
                try:
                    import planning_tools
                    chat=(parse_qs(urlsplit(self.path).query).get('conversation_id') or [''])[0]
                    self._json(200,{'todos':planning_tools.plan_snapshot(chat) if chat else []})
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path.split('?',1)[0]=='/api/harness/console':
                from urllib.parse import parse_qs,urlsplit
                qs=parse_qs(urlsplit(self.path).query)
                tab=(qs.get('tab') or [''])[0] or None
                shell=(qs.get('shell') or [''])[0] or None
                ui=(qs.get('ui') or [''])[0]=='1'
                full=(qs.get('full') or [''])[0]=='1'
                pty=(qs.get('pty') or [''])[0]=='1'
                raw_owner_param=(qs.get('owner_id') or [''])[0]
                if raw_owner_param and not raw_owner_param.strip():
                    owner_id='__invalid_owner__'
                else:
                    owner_id=raw_owner_param.strip() or (None if ui else '__anonymous_agent__')
                mode_now=a.ACCESS.snapshot()['mode']
                try:
                    self._json(200,console.snapshot(tab,ui=ui,shell_name=shell,full=full,pty=pty,
                                                    access_mode=mode_now,owner_id=owner_id));return
                except (ValueError,OSError) as error:
                    self._json(400,{'error':str(error)});return
            if self.path.split('?',1)[0]=='/api/harness/console/stream':
                import time
                from urllib.parse import parse_qs,urlsplit
                qs=parse_qs(urlsplit(self.path).query)
                tab=(qs.get('tab') or [''])[0] or None
                use_delta=(qs.get('delta') or [''])[0]=='1'
                raw_owner_param=(qs.get('owner_id') or [''])[0]
                if raw_owner_param and not raw_owner_param.strip():
                    owner_id='__invalid_owner__'
                else:
                    owner_id=raw_owner_param.strip() or None
                mode_now=a.ACCESS.snapshot()['mode']
                try:
                    initial_snap=console.snapshot(tab,ui=True,access_mode=mode_now,owner_id=owner_id)
                except (ValueError,OSError) as error:
                    self._json(400,{'error':str(error)});return
                self.send_response(200)
                self.send_header('Content-Type','text/event-stream; charset=utf-8')
                self.send_header('Cache-Control','no-cache')
                self.send_header('Connection','close')
                self.end_headers()
                last_seq=-1
                last_tab=None
                last_session=None
                last_total=None
                last_access=None
                last_ping=time.monotonic()
                try:
                    first_snap=initial_snap
                    while not getattr(self.server,'_BaseServer__shutdown_request',False):
                        mode_now=a.ACCESS.snapshot()['mode']
                        if first_snap is not None:
                            snap=first_snap
                            first_snap=None
                        else:
                            try:
                                if use_delta and last_seq>=0 and mode_now==last_access:
                                    cur_tab=tab or console.active_id
                                    if cur_tab==last_tab:
                                        snap=console.snapshot_delta(tab,since_total=last_total,since_session=last_session,ui=True,access_mode=mode_now,owner_id=owner_id)
                                    else:
                                        snap=console.snapshot(tab,ui=True,access_mode=mode_now,owner_id=owner_id)
                                        snap['full_replace']=True
                                else:
                                    snap=console.snapshot(tab,ui=True,access_mode=mode_now,owner_id=owner_id)
                            except ValueError:
                                closed_snap=console._empty_ui_snapshot(access_mode=mode_now)
                                closed_snap['full_replace']=True
                                closed_snap['tabs']=console.list_tabs(owner_id=owner_id)
                                self.wfile.write(('data: '+json.dumps(closed_snap,ensure_ascii=False)+'\n\n').encode('utf-8'))
                                self.wfile.flush()
                                break
                        if snap['hub_seq']!=last_seq or mode_now!=last_access:
                            self.wfile.write(('data: '+json.dumps(snap,ensure_ascii=False)+'\n\n').encode('utf-8'))
                            self.wfile.flush()
                            last_seq=snap['hub_seq']
                            last_tab=snap.get('tab_id')
                            last_session=snap.get('session')
                            last_total=snap.get('total_chars')
                            last_access=mode_now
                            last_ping=time.monotonic()
                            time.sleep(0.025)
                        elif time.monotonic()-last_ping>=5.0:
                            self.wfile.write(b': \n\n');self.wfile.flush()
                            last_ping=time.monotonic()
                        console.wait_change(last_seq,timeout=0.5)
                except (OSError,ValueError,BrokenPipeError):
                    pass
                self.close_connection=True
                return
            if self.path=='/api/harness/browser/pending':self._json(200,{'items':browser.take()});return
            if self.path=='/api/harness/market':self._json(200,{'catalog':catalog.refresh(),'installed':extensions.public(),'health':(a.HUB.wait(None) or a.HUB.status()) if a.HUB else {}});return
            if self.path=='/api/harness/plugins':self._json(200,{'plugins':plugins.public(),'root':str(plugins.ROOT)});return
            if self.path.startswith('/assets/branding/'):
                from runtime_paths import SOURCE_ROOT
                import re
                name=self.path.removeprefix('/assets/branding/')
                _ids=r'(?:gold|silver|jade|blue|rose|ruby|violet|ivory|gold-light|silver-light|jade-light|blue-light|rose-light|ruby-light|violet-light)'
                if re.fullmatch(r'(?:originals/'+_ids+r'\.png|'+_ids+r'-(?:card\.jpg|mark\.png|cutout\.svg|icon\.png))',name):
                    try:
                        raw=(SOURCE_ROOT/'agent/assets/branding'/name).read_bytes();self.send_response(200)
                        self.send_header('Content-Type','image/svg+xml' if name.endswith('.svg') else 'image/png' if name.endswith('.png') else 'image/jpeg');self.send_header('Content-Length',str(len(raw)));self.send_header('X-Content-Type-Options','nosniff');self.send_header('Cache-Control','public, max-age=86400');self.end_headers();self.wfile.write(raw)
                    except OSError:self._json(404,{'error':'Logo not found.'})
                else:self._json(404,{'error':'Logo not found.'})
                return
            assets={'/assets/ui-mcp.js':('ui-mcp.js','text/javascript; charset=utf-8'),
                    '/assets/ui-motion-engine.js':('ui-motion-engine.js','text/javascript; charset=utf-8'),
                    '/assets/ui-motion.js':('ui-motion.js','text/javascript; charset=utf-8'),
                    '/assets/ui-i18n.js':('ui-i18n.js','text/javascript; charset=utf-8'),
                    '/assets/ui-panels.css':('ui-panels.css','text/css; charset=utf-8'),
                    '/assets/locales.json':('locales.json','application/json; charset=utf-8')}
            if self.path.split('?')[0] in assets:
                from runtime_paths import UI_DIST
                name,mime=assets[self.path.split('?')[0]]
                asset_path=UI_DIST/'assets'/name
                if not asset_path.is_file():
                    self._json(404,{'error':'Recurso no encontrado.'});return
                raw=asset_path.read_bytes()
                self.send_response(200);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(raw)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(raw);return
            if self.path.split('?')[0] in ('/assets/ui-patch.css','/assets/ui-patch.js'):
                # Interface fixes from the signed components channel (empty when none is applied).
                import components
                name=self.path.split('?')[0].rsplit('/',1)[1]
                found=components.resource(name,Path('/nonexistent')/name)
                raw=found.read_bytes() if found.is_file() else b''
                self.send_response(200);self.send_header('Content-Type','text/css; charset=utf-8' if name.endswith('.css') else 'text/javascript; charset=utf-8')
                self.send_header('Content-Length',str(len(raw)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(raw);return
            if self.path=='/api/harness/preferences':self._json(200,preferences.get());return
            if self.path=='/api/harness/instructions' or self.path.startswith('/api/harness/instructions?'):
                import instructions
                chat_id=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get('conversation_id',[''])[0] or None
                project_root=None
                if chat_id:
                    try:
                        snap=a.PROJECTS.snapshot(chat_id)
                        proj=next((p for p in snap['projects'] if p['id']==snap['selected']),None)
                        if proj:project_root=proj.get('path')
                    except Exception:project_root=None
                self._json(200,instructions.snapshot(project_root));return
            if self.path=='/api/harness/memory':
                import memory_store
                self._json(200,memory_store.snapshot());return
            if self.path=='/api/harness/skills':
                import skills_store
                self._json(200,{'skills':skills_store.list_skills(),'folder':str(skills_store.folder()),'max_view':skills_store.MAX_VIEW});return
            if self.path=='/api/harness/scheduled':
                import scheduled
                self._json(200,scheduled.SCHEDULED.snapshot());return
            if self.path=='/api/harness/mcp-options':self._json(200,OPTIONS.get());return
            if self.path=='/api/harness/updates':self._json(200,update_payload());return
            if self.path.startswith('/api/harness/updates/notes?'):
                key=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get('engine',[''])[0]
                release=(updates.snapshot().get('releases') or {}).get(key) or {}
                self._json(200,{'engine':key,'notes':release.get('notes') or ''});return
            if self.path=='/api/harness/app-update':
                from app_updates import UPDATES as app_update
                self._json(200,app_update.snapshot());return
            if self.path=='/api/harness/components':
                from components import COMPONENTS
                self._json(200,COMPONENTS.snapshot());return
            if self.path=='/api/harness/notices':
                # Signed notices from the maintainer (see notifications.py): the ones that apply to this version.
                from notifications import NOTICES
                self._json(200,NOTICES.snapshot());return
            if self.path=='/api/harness/hardware':self._json(200,update_payload());return
            if self.path.startswith('/api/harness/hub/') or self.path.startswith('/api/harness/external/'):
                parts=urllib.parse.urlsplit(self.path);query=urllib.parse.parse_qs(parts.query);arg=lambda key:(query.get(key) or [''])[0]
                try:
                    if parts.path=='/api/harness/hub/search':self._json(200,{'models':model_hub.search(arg('q'),arg('sort') or 'downloads',arg('kind') or 'all')})
                    elif parts.path=='/api/harness/hub/model':
                        from hardware_stats import profile_snapshot
                        hardware=profile_snapshot();gpu=hardware.get('primary_gpu') or {}
                        info=model_hub.details(arg('repo'))
                        # The parts already on this PC: not downloaded again, and an n-gram table you have can be used.
                        try:model_hub.mark_local(info,hub_downloads._target_dir(info['id']),known_parts())
                        except Exception:
                            import traceback;traceback.print_exc()
                        self._json(200,{**info,'hardware':{'vram_mib':gpu.get('vram_mib') or 0,'ram_gib':(hardware.get('ram') or {}).get('total_gib') or 0}})
                    elif parts.path=='/api/harness/hub/downloads':self._json(200,hub_downloads.snapshot())
                    elif parts.path=='/api/harness/external/scan':
                        result=external_models.scan();known=registered_paths();models_root=hub_downloads.folder()
                        result['models_folder']=str(models_root)
                        for item in result['models']:
                            try:resolved=str(Path(item['path']).resolve())
                            except OSError:resolved=str(Path(item['path']))
                            item['registered']=os.path.normcase(resolved) in known
                            item['inside_vagent']=model_mover.is_inside(item['path'],models_root)
                            item['companions']=max(0,len(model_mover.collect_model_files(item['path']))-1)
                        self._json(200,result)
                    elif parts.path=='/api/harness/external/move-status':self._json(200,model_moves.snapshot())
                    elif parts.path=='/api/harness/external/combined':self._json(200,combined_payload(arg('list')!='1'))
                    else:self._json(404,{'error':'Ruta desconocida.'})
                except Exception as error:self._json(400,{'error':str(error)[:300]})
                return
            if self.path=='/api/harness/state':self._json(200,manager.snapshot());return
            if self.path=='/api/harness/api-models':self._json(200,api_model_visibility());return
            if self.path.split('?',1)[0]=='/api/harness/engine-profiles':
                import engine_profiles
                from urllib.parse import parse_qs,urlsplit
                try:
                    eng=(parse_qs(urlsplit(self.path).query).get('engine') or [''])[0].strip()
                    self._json(200,{'profiles':engine_profiles.list_profiles(eng or None)})
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path.split('?',1)[0]=='/api/harness/engine-options':
                # The active engine's own options, as its installed executable lists them.
                import engine_options
                kind=manager.kind if manager.kind in engine_options.ENGINES else ''
                exe=None
                if kind=='maya':
                    # each Maya model runs its own binary: read the options of the one this model uses
                    from urllib.parse import parse_qs,urlsplit
                    wanted=(parse_qs(urlsplit(self.path).query).get('model') or [''])[0]
                    try:exe=maya_model_executable(selected(wanted) if wanted else None)
                    except (ValueError,KeyError,OSError):exe=None
                elif kind:exe=manager.executable()
                text=engine_options.help_text(kind,exe) if exe else ''
                payload=engine_options.catalog(kind,text)
                if kind=='llama':
                    # The speculative types this build lists for --spec-type: the field is free text, and these are
                    # its suggestions, so a type a new build brings shows without a V-Agent update.
                    from draft_models import types_from_help
                    payload['draft_types']=list(types_from_help(text))
                if kind in ('llama','strata') and exe and exe.is_file():
                    from load_settings import capabilities
                    payload['capabilities']=capabilities(exe)
                self._json(200,payload);return
            if self.path=='/api/harness/maya/setup-status':
                import maya_engine
                self._json(200,maya_engine.build_status());return
            if self.path=='/api/harness/maya/status':
                import maya_engine
                from hardware_stats import profile_snapshot
                maya_cfg=manager.settings.get('maya',{})
                root=maya_engine.resolve_root(maya_cfg.get('root'))
                prereqs=maya_engine.check_prerequisites(profile_snapshot(),maya_cfg.get('root'),maya_cfg.get('backend','auto'))
                bins=maya_engine.find_binaries(root,extra_exe=maya_cfg.get('executable'))
                if bins:
                    prereqs={**prereqs,'binaries':bins,'has_binaries':True}
                configs=maya_engine.list_configs(root)
                rel=(updates.snapshot().get('releases') or {}).get('maya') or {}
                self._json(200,{'settings':{'root':maya_cfg.get('root',''),'executable':maya_cfg.get('executable',''),'python':maya_cfg.get('python',''),'backend':maya_cfg.get('backend','auto')},'prerequisites':prereqs,'release':rel,'configs':configs,'build':maya_engine.build_status(),'setup_models':maya_engine.SETUP_MODELS});return
            if manager.kind!='strata' and self.path=='/api/context/usage':
                with a.ACTIVE_CONTEXT_LOCK:run=dict(a.ACTIVE_CONTEXT_RUN)
                if not run:
                    self._json(200,{'run_id':None,'usage':None});return
                usage=a.context_usage(manager.metrics(),bool(manager.loaded))
                with a.ACTIVE_CONTEXT_LOCK:same=(run==a.ACTIVE_CONTEXT_RUN)
                self._json(200,{**run,'usage':usage} if same else {'run_id':None,'usage':None});return
            if manager.kind!='strata' and self.path=='/api/vision/status':
                if manager.kind=='llama':
                    enabled=bool(selected(manager.loaded).get('llama_settings',{}).get('mmproj')) if manager.loaded else False
                elif manager.kind=='maya':
                    enabled=bool((manager.maya_health() or {}).get('images',selected(manager.loaded).get('maya_config',{}).get('images',False))) if manager.loaded else False
                elif manager.kind=='api':
                    model=manager.selected_remote() or {}
                    enabled=bool(model.get('vision',True)) if model else False
                else:
                    enabled=False
                self._json(200,{'model':manager.loaded,'vision':{'enabled':enabled}});return
            super().do_GET()
        def _read_json_dict(self,limit,message='Solicitud no válida.'):
            size=int(self.headers.get('Content-Length') or 0)
            if not 0<size<=limit:raise ValueError(message)
            body=json.loads(self.rfile.read(size))
            if not isinstance(body,dict):raise ValueError(message)
            return body
        def do_POST(self):
            # Adding a GGUF follows the active engine: Strata's importer only for Strata (it refuses
            # architectures Strata cannot run, which Strata Rust or llama.cpp may run fine).
            handled=self.path.startswith('/api/harness/') or self.path=='/api/context/compact' or (manager.kind=='llama' and self.path=='/api/models/vision') \
                or (manager.kind in ('llama','rust') and self.path in ('/api/models/inspect','/api/models/register'))
            if not handled:return super().do_POST()
            if not a.ui_origin_allowed(self.headers.get('Origin'),a.PORT):
                self._json(403,{'error':'Esta acción requiere los controles locales de V-Agent.'});return
            if self.path in ('/api/harness/context/compact','/api/context/compact'):
                try:
                    body=self._read_json_dict(32*1024*1024,'Solicitud de compactación no válida.')
                except Exception as error:
                    self._json(400,{'error':str(error)});return
                if not a.ENGINE_LOCK.acquire(blocking=False):
                    self._json(409,{'error':'Espera a que termine la operación actual.'});return
                try:
                    model_id=a.require_loaded_model(body.get('model'))
                    msgs=body.get('messages')
                    if not isinstance(msgs,list) or not msgs:raise ValueError('No hay mensajes suficientes para comprimir.')
                    instructions=body.get('instructions')
                    kept_messages=body.get('kept_messages') if isinstance(body.get('kept_messages'),list) else None
                    ctx_limit=body.get('context_limit')
                    thinking_info=thinking_policy.capability(selected(model_id),manager.kind) if manager.kind in ('llama','rust','maya') else None
                    if manager.kind=='strata':
                        result=a.compact_local_context(model_id,msgs,instructions,context_limit=ctx_limit,kept_messages=kept_messages)
                        if not result.get('post_usage'):
                            post_tokens=a._estimate_compacted_tokens(result.get('summary') or '',result.get('method_label') or 'Resumen con modelo local',kept_messages,token_counter=a.PROMPT_TOKEN_COUNTER)
                            result['post_usage']={'prompt_tokens':post_tokens,'completion_tokens':0}
                    else:
                        result=manager.compact_context(model_id,msgs,instructions,conversation_id=body.get('conversation_id'),context_limit=ctx_limit,kept_messages=kept_messages,thinking_info=thinking_info)
                    a.invalidate_prompt_cache(body.get('conversation_id'))
                    self._json(200,result)
                except a.ModelStateError as error:self._json(error.status,{'error':str(error)})
                except (ValueError,OSError,KeyError,TypeError) as error:self._json(400,{'error':str(error)})
                finally:a.ENGINE_LOCK.release()
                return
            if self.path=='/api/harness/memory-estimate':
                try:
                    body=self._read_json_dict(16384,'Solicitud de memoria no válida.');model=selected(body.get('model'))
                    if not isinstance(model,dict):raise ValueError('Elige un modelo válido.')
                    if manager.kind=='api':raise ValueError('La memoria del proveedor no se administra en este equipo.')
                    if manager.kind=='maya':
                        self._json(200,{'memory':None,'reason':'La estimación de memoria antes de cargar aún no está disponible para Maya.'})
                        return
                    context=body.get('context',model.get('context') or 16384)
                    context_limits.check(context,model)
                    kv=body.get('kv') or model.get('preferences',{}).get('kv','fp16')
                    # An estimate for whatever format is asked for: a format this build does not take is the
                    # engine's answer at load, not a reason to refuse the numbers here.
                    from load_settings import validate,capabilities,gpu_layers
                    from memory_estimate import estimate,estimate_facts,inspect
                    from draft_models import weight_bytes
                    load=validate(body.get('load',model.get('preferences',{}).get('load',{})))
                    caps=capabilities(manager.executable()) if manager.kind in ('llama','strata') and manager.executable().is_file() else {}
                    if manager.kind=='strata':
                        config=_read_json(model['config'],{});args=config.get('args',[])
                        try:
                            if '--prompt-batch' in args:caps['prompt_batch']=int(args[args.index('--prompt-batch')+1])
                        except (ValueError,IndexError):pass
                    cfg=manager.settings.get('llama',{});layers='auto' if manager.kind=='strata' else '0' if cfg.get('variant')=='cpu' else gpu_layers(load,cfg.get('gpu_layers','auto'))
                    engine_pids=_active_engine_pids();reclaimable=0
                    loaded_name=(a.current_model()[0] if engine_pids else None) if manager.kind=='strata' else manager.loaded
                    if loaded_name:
                        try:
                            loaded_item=model if loaded_name==model.get('id') else selected(loaded_name)
                            if isinstance(loaded_item,dict) and loaded_item.get('path'):
                                loaded_pref=loaded_item.get('preferences') or {}
                                loaded_load=validate(loaded_pref.get('load',{}))
                                loaded_layers='auto' if manager.kind=='strata' else '0' if cfg.get('variant')=='cpu' else gpu_layers(loaded_load,cfg.get('gpu_layers','auto'))
                                loaded_ctx=(a.engine_context() if manager.kind=='strata' else getattr(manager,'loaded_context',None)) or loaded_item.get('context') or 16384
                                loaded_est=estimate_facts(inspect(Path(loaded_item['path'])),int(loaded_ctx),loaded_pref.get('kv','fp16'),loaded_load,manager.kind,loaded_layers,caps)
                                reclaimable=int(loaded_est.get('gpu_full_offload') or 0)+weight_bytes(loaded_pref.get('draft'),loaded_item.get('path'),allow_external=manager.kind=='llama')
                        except (ValueError,OSError,KeyError,TypeError):reclaimable=0
                    result=estimate(model,context,kv,load,manager.kind,layers,caps,reclaimable_bytes=reclaimable,engine_pids=engine_pids)
                    raw_draft=body.get('draft') if 'draft' in body else model.get('preferences',{}).get('draft')
                    draft_size=weight_bytes(raw_draft,model.get('path'),allow_external=manager.kind=='llama')
                    if draft_size:
                        result['draft']=draft_size;result['weights']=int(result.get('weights') or 0)+draft_size
                        if result.get('total') is not None:result['total']+=draft_size
                        if result.get('gpu_full_offload') is not None:result['gpu_full_offload']+=draft_size
                        result.setdefault('notes',[]).append('El draft suma sus pesos; su caché y buffers añaden consumo adicional.')
                    self._json(200,{'memory':result,'capabilities':caps})
                except (ValueError,OSError,KeyError,TypeError,EOFError) as error:self._json(400,{'error':str(error)})
                return
            if self.path=='/api/harness/console':
                try:
                    body=self._read_json_dict(262144,'Invalid console request.')
                    for _flag in ('pty','raw','wait_for_finish'):
                        if _flag in body and not isinstance(body[_flag], bool):
                            raise ValueError(f'{_flag} must be a boolean.')
                    action=body.get('action')
                    if action=='tabs':
                        tab_action=str(body.get('tab_action') or 'list').strip().lower()
                        if tab_action not in ('list','new','close'):
                            raise ValueError('Invalid tab_action; valid values are list, new, close.')
                        if tab_action=='new':
                            action='new_tab'
                            body['mode']=body.get('mode') or ('pty' if body.get('pty') else 'structured')
                        elif tab_action=='close':
                            action='close_tab'
                    tab_id=body.get('tab_id')
                    req_shell=body.get('shell') or None
                    mode_now=a.ACCESS.snapshot()['mode']
                    is_full=(mode_now=='full_pc')
                    raw_owner_val=body.get('owner_id')
                    if isinstance(raw_owner_val,str) and raw_owner_val!='' and not raw_owner_val.strip():
                        req_owner='__invalid_owner__' if body.get('source')=='agent' else None
                    else:
                        raw_owner=str(raw_owner_val or '').strip()
                        req_owner=(raw_owner or '__anonymous_agent__') if body.get('source')=='agent' else None
                    req_pty=bool(body.get('pty'))
                    def _sandbox_cwd():
                        if body.get('conversation_id'):
                            return a.PROJECTS.workspace(a.ACCESS,body['conversation_id']).root
                        return a.ACCESS.root
                    def _resolve_cwd():
                        if not is_full:
                            return _sandbox_cwd()
                        if body.get('cwd'):
                            p=Path(str(body['cwd'])).expanduser().resolve()
                            if not p.is_dir():raise ValueError('The console folder does not exist.' if body.get('source')=='agent' else 'La carpeta de la consola no existe.')
                            return p
                        if body.get('conversation_id'):
                            return a.PROJECTS.workspace(a.ACCESS,body['conversation_id']).root
                        return DATA_ROOT
                    if action=='stop':result=console.stop(tab_id,shell_name=req_shell,owner_id=req_owner,pty=req_pty)
                    elif action=='interrupt':result=console.interrupt(tab_id,shell_name=req_shell,owner_id=req_owner,pty=req_pty)
                    elif action=='clear':result=console.clear(tab_id,shell_name=req_shell,owner_id=req_owner,pty=req_pty)
                    elif action=='tabs':
                        visible_tabs=console.list_tabs(owner_id=req_owner)
                        result={'tabs':visible_tabs,'active_tab':console._visible_active_id(req_owner,visible_tabs),'access_mode':mode_now,'pty_available':(pty_available() if is_full else False)}
                    elif action=='select_tab':
                        if not is_full and body.get('source')=='agent':
                            raise ValueError('Shared persistent console requires Full-PC access.')
                        result=console.select_tab(tab_id,owner_id=req_owner)
                    elif action=='rename_tab':
                        if not is_full and body.get('source')=='agent':
                            raise ValueError('Shared persistent console requires Full-PC access.')
                        result=console.rename_tab(tab_id,body.get('title'),owner_id=req_owner)
                    elif action=='close_tab':
                        if not is_full and body.get('source')=='agent':
                            raise ValueError('Shared persistent console requires Full-PC access.')
                        result=console.close_tab(tab_id,owner_id=req_owner)
                    elif action=='complete':
                        if is_full:
                            cwd=_resolve_cwd() if body.get('cwd') or body.get('conversation_id') else DATA_ROOT
                            result=console.complete(body.get('text',''),cwd,tab_id,owner_id=req_owner)
                        else:
                            scwd=_sandbox_cwd()
                            result=console.complete(body.get('text',''),scwd,tab_id,confine_root=scwd,owner_id=req_owner)
                    elif action=='new_tab':
                        is_agent=(body.get('source')=='agent')
                        if not is_full and is_agent:
                            raise ValueError('Shared persistent console requires Full-PC access.')
                        req_mode=body.get('mode') or ('pty' if body.get('pty') else 'structured')
                        if not is_full and req_mode=='pty':
                            raise ValueError('ConPTY mode requires Full-PC access.' if is_agent else 'El modo ConPTY requiere «Toda la PC».')
                        cwd=_resolve_cwd() if (body.get('cwd') or body.get('conversation_id') or not is_full) else None
                        sh=(body.get('shell') or ('cmd' if not is_full else None))
                        if not is_full and sh=='pwsh':sh='powershell'
                        result=console.new_tab(sh,cwd,body.get('title'),mode=('structured' if not is_full else req_mode),
                                               cols=body.get('cols',120),rows=body.get('rows',32),agent=is_agent,
                                               owner_id=req_owner)
                    elif action=='run' and not is_full:
                        if body.get('pty') or body.get('source')=='agent':
                            raise ValueError('Shared persistent console requires Full-PC access.' if body.get('source')=='agent' else 'La consola compartida persistente requiere «Toda la PC».')
                        scwd=_sandbox_cwd()
                        result=console.run_sandboxed(body.get('command'),body.get('shell') or 'cmd',scwd,tab_id=tab_id,timeout=body.get('timeout') or 60)
                    elif action in ('signal','resize','wait','input','cwd','run','warm','restart'):
                        if not is_full:
                            raise ValueError('This console action requires Full-PC access.' if body.get('source')=='agent' else 'Esta acción de consola requiere «Toda la PC». Actívala con el botón Acceso del chat.')
                        if action=='signal':result=console.send_signal(body.get('signal') or 'ctrl_c',tab_id,
                                                                       shell_name=req_shell,owner_id=req_owner,pty=req_pty)
                        elif action=='resize':result=console.resize(body.get('cols',120),body.get('rows',32),tab_id,owner_id=req_owner)
                        elif action=='wait':
                            result=console.wait_output(tab_id,shell_name=req_shell,until=body.get('until'),
                                                       timeout=body.get('timeout',15),quiet_seconds=body.get('quiet_seconds',2.5),
                                                       wait_for_finish=bool(body.get('wait_for_finish')),
                                                       owner_id=req_owner,pty=req_pty)
                        elif action=='input':result=console.send_input(body.get('text',''),tab_id,
                                                                       shell_name=req_shell,raw=bool(body.get('raw')),
                                                                       owner_id=req_owner,pty=req_pty)
                        elif action=='cwd':result=console.set_cwd(_resolve_cwd(),tab_id,owner_id=req_owner)
                        else:
                            cwd=_resolve_cwd()
                            shell=body.get('shell') or None
                            mode=body.get('mode') or ('pty' if body.get('pty') else None)
                            is_agent=(body.get('source')=='agent')
                            if action=='warm':result=console.warm(shell,cwd,tab_id,mode=mode,owner_id=req_owner)
                            elif action=='restart':result=console.restart(shell,cwd,tab_id,mode=mode,owner_id=req_owner)
                            else:result=console.start(body.get('command'),shell,cwd,tab_id,agent=is_agent,stdin_text=body.get('input'),pty=bool(body.get('pty')),workspace_root=body.get('workspace_root') or (str(cwd) if is_agent else None),owner_id=req_owner if is_agent else None,title=body.get('title'))
                    else:raise ValueError('Unknown console action.')
                    if isinstance(result,dict) and 'tabs' in result:
                        result['access_mode']='full_pc' if is_full else 'sandbox'
                        if not is_full:
                            result['available_shells']=['cmd','powershell']
                            result['pty_available']=False
                    self._json(200,result)
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path in ('/api/harness/browser','/api/harness/browser/result','/api/harness/browser/stop'):
                try:
                    limit=8 * 2**20 if self.path.endswith('/result') else (40 * 2**20 if self.path == '/api/harness/browser' else 65536)
                    body=self._read_json_dict(limit,'Solicitud de navegador no válida.')
                    if self.path.endswith('/stop'):
                        stopped=browser.stop_for_user()
                        self._json(200,{'ok':True,'stopped':stopped})
                        return
                    if self.path.endswith('/result'):
                        ok=browser.resolve(str(body.get('id') or ''),body.get('result'),body.get('error'))
                        self._json(200,{'ok':ok})
                        return
                    action=str(body.get('action') or '')
                    if action not in ('open','navigate','open_tabs','read_tabs','tabs','snapshot','text','scroll','click','fill','press','eval','upload','back','forward','reload','close','release'):
                        raise ValueError('Unsupported browser action.')
                    args=body.get('args') if isinstance(body.get('args'),dict) else {}
                    timeout=max(1,min(int(body.get('timeout') or 30),90))
                    try:result=browser.request(action,args,timeout)
                    except TimeoutError as error:
                        self._json(504,{'error':str(error)})
                        return
                    self._json(200,{'result':result})
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path.startswith('/api/harness/admin/'):
                try:
                    action=self.path.rsplit('/',1)[-1]
                    if action not in ('start','status','stop'):raise ValueError('Acción de administrador no admitida.')
                    if not a.HUB:raise ValueError('Los MCP todavía no están listos.')
                    result=a.HUB.call('admin__'+action,{})
                    text=result.get('text') if isinstance(result,dict) else str(result)
                    try:parsed=json.loads(text)
                    except (TypeError,ValueError):parsed={'ok':False,'error':str(text)[:300]}
                    self._json(200,parsed)
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path=='/api/harness/plugins':
                try:
                    body=self._read_json_dict(200000,'Solicitud de plugin no válida.');action=body.get('action')
                    if action=='install_path':result=plugins.install_path(body.get('path'))
                    elif action=='install_manifest':result=plugins.install_manifest(body.get('manifest'))
                    elif action=='update':result=plugins.update(body.get('id'),body.get('manifest'))
                    elif action=='reload':result=plugins.reload_plugin(body.get('id'))
                    elif action=='toggle':
                        if type(body.get('enabled')) is not bool:raise ValueError('Estado de plugin no válido.')
                        result=plugins.set_enabled(body.get('id'),body.get('enabled'))
                    elif action=='remove':result=plugins.remove(body.get('id'))
                    else:raise ValueError('Acción de plugin desconocida.')
                    self._json(200,{'plugins':result,'root':str(plugins.ROOT)})
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path=='/api/harness/market':
                try:
                    body=self._read_json_dict(131072,'Request too large.')
                    if body.get('action')=='search':
                        found=extensions.search_registry(body.get('query',''))
                        with catalog.lock:
                            existing={(i.get('source'),i.get('name')):i for i in catalog.state.get('items',[]) if isinstance(i,dict) and i.get('name')}
                            existing.update({(i.get('source'),i.get('name')):i for i in found if isinstance(i,dict) and i.get('name')});catalog.state['items']=list(existing.values())
                            from ui_preferences import atomic_json
                            atomic_json(extensions.ROOT/'catalog.json',catalog.state)
                        result={'items':found}
                    elif body.get('action')=='refresh':result=catalog.refresh(True)
                    elif body.get('action')=='register':result=extensions.register(body.get('manifest'))
                    elif body.get('action')=='save':
                        if not a.ENGINE_LOCK.acquire(blocking=False):raise ValueError('Stop generation before changing MCPs.')
                        try:result=extensions.save_server(body.get('name'),body.get('config'),body.get('previous_name'),a.HUB,a.ACCESS.snapshot()['mode']=='full_pc')
                        finally:a.ENGINE_LOCK.release()
                    elif body.get('action')=='remove':
                        if not a.ENGINE_LOCK.acquire(blocking=False):raise ValueError('Stop generation before changing MCPs.')
                        try:result=extensions.remove(body.get('name'),a.HUB)
                        finally:a.ENGINE_LOCK.release()
                    elif body.get('action')=='reconnect':
                        if not a.ENGINE_LOCK.acquire(blocking=False):raise ValueError('Stop generation before changing MCPs.')
                        try:result=extensions.reconnect(body.get('name'),a.HUB,a.ACCESS.snapshot()['mode']=='full_pc')
                        finally:a.ENGINE_LOCK.release()
                    elif body.get('action')=='prepare':result=extensions.prepare_plugin(body.get('item',{}))
                    elif body.get('action')=='toggle':
                        if not a.ENGINE_LOCK.acquire(blocking=False):raise ValueError('Stop generation before changing MCPs.')
                        try:result=extensions.toggle(body.get('name'),body.get('enabled') is True,a.HUB,a.ACCESS.snapshot()['mode']=='full_pc')
                        finally:a.ENGINE_LOCK.release()
                    else:raise ValueError('Unknown action.')
                    self._json(200,result)
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path=='/api/harness/engine-profiles':
                import engine_profiles
                try:
                    body=self._read_json_dict(65536)
                    action=body.get('action')
                    eng=body.get('engine') or manager.kind
                    if action=='save':
                        saved,items=engine_profiles.save_profile(eng,body.get('name'),body.get('load'),body.get('engine_options'),body.get('id'))
                        self._json(200,{'profile':saved,'profiles':items})
                    elif action=='rename':
                        renamed,items=engine_profiles.rename_profile(eng,body.get('id'),body.get('name'))
                        self._json(200,{'profile':renamed,'profiles':items})
                    elif action=='delete':
                        items=engine_profiles.delete_profile(eng,body.get('id'))
                        self._json(200,{'deleted':body.get('id'),'profiles':items})
                    else:
                        raise ValueError('Acción desconocida.')
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path in ('/api/harness/preferences','/api/harness/mcp-options'):
                try:
                    body=self._read_json_dict(4096)
                    store=OPTIONS if self.path.endswith('/mcp-options') else preferences
                    previous_options = OPTIONS.get() if store is OPTIONS else None
                    saved=store.save(body)
                    if store is OPTIONS:
                        # Only the on-demand switch changes the tool catalogue/instructions in
                        # the system prompt. Other MCP options (timeouts, output limits, browser
                        # cleaning) must not drop every conversation's frozen prompt and tools.
                        before_defer = bool((previous_options.get('tools') or {}).get('defer'))
                        after_defer = bool((saved.get('tools') or {}).get('defer'))
                        if before_defer != after_defer:
                            a.invalidate_prompt_cache()
                    elif 'llama_experimental' in body:
                        # Switch the cached stable/experimental llama.cpp channel immediately;
                        # no need to hit GitHub again just to change which candidate is shown.
                        updates.refresh_channel(saved.get('llama_experimental') is True)
                    self._json(200,saved)
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path=='/api/harness/instructions':
                import instructions
                try:
                    body=self._read_json_dict(65536)
                    self._json(200,instructions.save_global(body.get('content','')))
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path=='/api/harness/memory':
                import memory_store
                try:
                    body=self._read_json_dict(65536)
                    action=body.get('action')
                    if action=='add':memory_store.add(body.get('target'),body.get('text',''))
                    elif action=='toggle':memory_store.set_enabled(body.get('id'),bool(body.get('enabled')))
                    elif action=='delete':memory_store.delete(body.get('id'))
                    elif action=='delete_all':memory_store.delete_all()
                    else:raise ValueError('Unknown memory action.')
                    a.invalidate_prompt_cache()
                    self._json(200,memory_store.snapshot())
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path=='/api/harness/skills':
                import skills_store
                try:
                    body=self._read_json_dict(65536)
                    if body.get('action')=='delete':skills_store.delete(body.get('name'))
                    elif body.get('action')=='view':self._json(200,skills_store.view(body.get('name')));return
                    elif body.get('action')=='open-folder':
                        folder=skills_store.folder();folder.mkdir(parents=True,exist_ok=True)
                        if not folder.is_dir():raise ValueError('La carpeta de skills no está disponible.')
                        os.startfile(str(folder));self._json(200,{'folder':str(folder)});return
                    else:raise ValueError('Unknown skills action.')
                    self._json(200,{'skills':skills_store.list_skills(),'folder':str(skills_store.folder())})
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path=='/api/harness/scheduled':
                import scheduled
                try:
                    body=self._read_json_dict(65536)
                    action=body.get('action')
                    if action=='save':scheduled.SCHEDULED.save(body)
                    elif action=='delete':scheduled.SCHEDULED.delete(body.get('id'))
                    elif action=='enable':scheduled.SCHEDULED.set_enabled(body.get('id'),bool(body.get('enabled')))
                    elif action=='run':scheduled.SCHEDULED.run_now(body.get('id'))
                    else:raise ValueError('Unknown scheduled-task action.')
                    self._json(200,scheduled.SCHEDULED.snapshot())
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path=='/api/harness/notices':
                # Ask for the notice file again now (the UI's "check now").
                from notifications import NOTICES
                try:
                    body=self._read_json_dict(1024,'Invalid request.')
                    action=body.get('action')
                    if action=='check':result=NOTICES.check()
                    elif action=='open':result=NOTICES.open_link(body.get('id'))
                    else:raise ValueError('Unknown action.')
                    self._json(200,result)
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path=='/api/harness/components':
                # Signed minor updates (MCP servers, tool descriptions); see components.py.
                from components import COMPONENTS
                try:
                    action=self._read_json_dict(1024,'Invalid request.').get('action')
                    if action=='check':result=COMPONENTS.check()
                    elif action=='apply':result=COMPONENTS.apply()
                    elif action=='reset':result=COMPONENTS.reset()
                    else:raise ValueError('Unknown action.')
                    self._json(200,result)
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path=='/api/harness/app-update':
                # V-Agent's own signed updates (see app_updates.py): check, download+verify, launch.
                from app_updates import UPDATES as app_update
                try:
                    body=self._read_json_dict(1024,'Invalid request.')
                    action=body.get('action')
                    if action=='check':result=app_update.check()
                    elif action=='download':
                        result=app_update.start_download()
                    elif action=='launch':
                        if local_model_loaded():raise ValueError('Expulsa el modelo antes de instalar la actualización.')
                        prefs=preferences.get() or {}
                        lang=body.get('language') or body.get('lang') or prefs.get('language') or 'en'
                        # The window that shows the installation is a separate process: it is given the chosen
                        # language and theme here (the theme the core keeps, night or day, plus AMOLED state).
                        appearance=getattr(a,'APPEARANCE',None)
                        theme=(appearance.get() or {}).get('theme') if appearance is not None else None
                        amoled=bool((prefs.get('decoration') or {}).get('amoled'))
                        result={**app_update.snapshot(),**app_update.launch(language=lang,theme=theme,amoled=amoled)}
                    else:raise ValueError('Unknown action.')
                    self._json(200,result)
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path.startswith('/api/harness/updates/'):
                try:
                    body=self._read_json_dict(4096,'Invalid request.');action=self.path.rsplit('/',1)[1]
                    if action=='check':result=updates.check(True)
                    elif action=='defer':result=updates.defer()
                    elif action in ('install','rollback','uninstall'):
                        if not a.ENGINE_LOCK.acquire(blocking=False):raise ValueError('Espera a que termine la operación actual.')
                        try:
                            if local_model_loaded() or local_preparing():
                                raise ValueError('Expulsa el modelo antes de eliminar motores.' if action=='uninstall' else 'Expulsa el modelo antes de actualizar motores.')
                            def _stop_if_running():
                                if manager.kind=='api':return
                                if manager.kind=='strata':
                                    if a.port_pid() is None and (a._SERVER_PROCESS is None or a._SERVER_PROCESS.poll() is not None):return
                                else:
                                    proc=getattr(manager,'proc',None)
                                    if proc is None or proc.poll() is not None:return
                                a.stop_engine()
                            if action=='install':
                                result=updates.install(body.get('engine'),before_start=_stop_if_running)
                            else:
                                _stop_if_running()
                                result=updates.rollback(body.get('engine')) if action=='rollback' else updates.uninstall(body.get('engine'))
                            if action=='uninstall' and body.get('engine')=='maya':
                                manager.settings['maya']={'root':'','backend':'auto'}
                                manager.save()
                        finally:a.ENGINE_LOCK.release()
                    else:raise ValueError('Unknown action.')
                    self._json(200,update_payload(result))
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path.startswith('/api/harness/hub/') or self.path.startswith('/api/harness/external/'):
                try:
                    body=self._read_json_dict(4*2**20)
                    if self.path=='/api/harness/hub/download':result=hub_downloads.start(body.get('repo'),body.get('file'),body.get('swaps') or [],body.get('skip') or [],body.get('local') or {},single=bool(body.get('single')))
                    elif self.path=='/api/harness/hub/cancel':result=hub_downloads.cancel(body.get('id'))
                    elif self.path=='/api/harness/hub/folder':result=hub_downloads.set_folder(body.get('path'))
                    elif self.path=='/api/harness/hub/open-folder':
                        # Without the desktop window (the browser interface): the core opens the models folder itself.
                        folder=hub_downloads.folder();folder.mkdir(parents=True,exist_ok=True)
                        if not folder.is_dir():raise ValueError('La carpeta de modelos no está disponible.')
                        os.startfile(str(folder));result={'folder':str(folder)}
                    elif self.path=='/api/harness/external/import':
                        items=body.get('items')
                        if not isinstance(items,list) or not 0<len(items)<=200:raise ValueError('Elige al menos un modelo.')
                        done=[]
                        for item in items:
                            if not isinstance(item,dict):done.append({'path':'','error':'Elemento de modelo no válido.'});continue
                            try:done.append({'path':item.get('path'),**add_gguf(item.get('path',''),item.get('name'),item)})
                            except (ValueError,OSError,KeyError,TypeError) as error:done.append({'path':item.get('path'),'error':str(error)[:200]})
                        result={'results':done}
                    elif self.path=='/api/harness/external/move':
                        if local_model_loaded():raise ValueError('Expulsa el modelo en memoria antes de mover archivos.')
                        result=model_moves.start(body.get('items'))
                    elif self.path=='/api/harness/external/folders':
                        action=body.get('action')
                        if action=='add':result={'folders':external_models.add_folder(body.get('path'))}
                        elif action=='remove':result={'folders':external_models.remove_folder(body.get('path'))}
                        else:raise ValueError('Acción desconocida.')
                    elif self.path=='/api/harness/external/combined':
                        import combined_models
                        action=body.get('action')
                        if action=='delete':
                            item=next((entry for entry in combined_models.listing() if entry['id']==body.get('id')),None)
                            loaded=loaded_model_id()
                            if item and loaded in combined_ids(item):raise ValueError('Expulsa el modelo de la memoria antes de quitarlo.')
                            combined_models.delete(body.get('id'))
                            result=combined_payload()
                        elif action=='remember':
                            combined_models.remember_choice(body.get('slot'),body.get('path'))
                            result=combined_payload()
                        elif action=='save':
                          try:
                            previous=next((entry for entry in combined_models.listing() if entry['id']==body.get('id')),None) if body.get('id') else None
                            loaded=loaded_model_id()
                            if previous and loaded in combined_ids(previous):raise ValueError('Expulsa el modelo de la memoria antes de cambiarlo.')
                            entry=combined_models.save(body.get('name'),body.get('main'),body.get('second'),body.get('id') or None)
                            result={**combined_payload(),'saved':{**entry,'model':active_model_id(entry['model'])}}
                          except (ValueError,OSError,KeyError,TypeError):raise
                          except Exception as error:
                            # Any other failure used to close the connection with no answer ("Failed to fetch").
                            import traceback;traceback.print_exc()
                            raise ValueError(f'{type(error).__name__}: {error}') from None
                        else:raise ValueError('Acción desconocida.')
                    elif self.path=='/api/harness/external/forget':
                        # «Quitar de la lista»: the files on disk always stay where they are.
                        ident=str(body.get('model') or '')
                        if not ident:raise ValueError('Elige un modelo.')
                        if manager.kind not in ('llama','rust','strata'):raise ValueError('Este modelo no se puede quitar desde aquí.')
                        if loaded_model_id()==ident:raise ValueError('Expulsa el modelo de la memoria antes de quitarlo.')
                        import combined_models,model_import
                        original=ident.split('--',1)[1] if manager.kind in ('llama','rust') and '--' in ident else ident
                        raw_items=combined_models.listing()
                        owner_id=combined_models.model_owner(raw_items,original)
                        item=next((entry for entry in raw_items if entry['id']==owner_id),None) if owner_id else None
                        if item is None:item=next((entry for entry in raw_items if ident in combined_ids(entry) or entry.get('model')==original),None)
                        handled=False
                        if item:
                            combined_models.delete(item['id']);handled=True
                        record=DATA_ROOT/'llama-added.json';entries=_read_json(record,[])
                        if any(entry.get('id')==original for entry in entries):
                            from ui_preferences import atomic_json
                            atomic_json(record,[entry for entry in entries if entry.get('id')!=original])
                            handled=True
                        model_import.forget_model(original,ignore_unmanaged=not handled)
                        combined_models.cleanup_orphans(loaded_ids={loaded_model_id()} if loaded_model_id() else ())
                        result={'forgotten':ident}
                    elif self.path=='/api/harness/external/move-cancel':
                        result=model_moves.cancel()
                    elif self.path=='/api/harness/external/export':
                        settings=model_settings(body.get('model'));target=body.get('target')
                        if target=='lmstudio':result={'written':external_models.export_lmstudio(settings['path'],settings)}
                        elif target=='unsloth':result={'written':external_models.export_unsloth(settings['name'],settings)}
                        elif target=='file':result={'file':{'type':'v-agent-model-settings','version':1,'models':[settings]}}
                        else:raise ValueError('Destino desconocido.')
                    else:raise ValueError('Acción desconocida.')
                    self._json(200,result)
                except (ValueError,OSError,KeyError,TypeError) as error:self._json(400,{'error':str(error)[:300]})
                return
            if self.path=='/api/harness/question':
                try:
                    from ask_user import QUESTIONS
                    body=self._read_json_dict(16384,'Invalid request.');QUESTIONS.resolve(body.get('id'),body.get('answer'),bool(body.get('skip',False)));self._json(200,{'ok':True})
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            # Reading the goal is a GET, so it lives in do_GET; writing it stays here.
            # self.path carries the query string, so the route is matched on the path alone.
            if self.path.split('?',1)[0]=='/api/harness/goal':
                try:
                    import planning_tools
                    body=self._read_json_dict(4096,'Invalid request.')
                    self._json(200,{'goal':planning_tools.goal_edit(body.get('conversation_id'),body.get('action'),body.get('text'))})
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path.split('?',1)[0]=='/api/harness/plan':
                try:
                    import planning_tools
                    body=self._read_json_dict(16384,'Invalid request.')
                    self._json(200,{'todos':planning_tools.plan_edit(
                        body.get('conversation_id'),
                        body.get('action'),
                        index=body.get('index'),
                        text=body.get('text'),
                        status=body.get('status'),
                        todos=body.get('todos'),
                    )})
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path=='/api/harness/approval':
                try:
                    body=self._read_json_dict(4096,'Invalid request.');APPROVALS.resolve(body.get('id'),body.get('allowed'),bool(body.get('remember',False)));self._json(200,{'ok':True})
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if self.path=='/api/harness/permission-mode':
                try:
                    body=self._read_json_dict(4096,'Solicitud no válida.')
                    from access_policy import conversation_id
                    from tool_approvals import set_live_mode
                    chat=conversation_id(body.get('conversation_id'))
                    mode=body.get('mode')
                    if not isinstance(mode,str) or mode not in ('ask','auto','run','full'):raise ValueError('Modo de aprobación no válido.')
                    # Only the turn that is running now can take a live change; otherwise the next request already carries the choice.
                    active=getattr(a,'ACTIVE_CONTEXT_RUN',{})
                    if isinstance(active,dict) and active.get('conversation_id')==chat:set_live_mode(chat,mode)
                    self._json(200,{'ok':True,'mode':mode})
                except (ValueError,OSError,TypeError) as error:self._json(400,{'error':str(error)})
                return
            if self.path=='/api/harness/maya/prerequisites':
                try:
                    import maya_engine
                    from hardware_stats import profile_snapshot
                    body=self._read_json_dict(4096)
                    maya_cfg=manager.settings.get('maya',{})
                    root_val=body.get('root') if 'root' in body else maya_cfg.get('root','')
                    exe_val=body.get('executable') if 'executable' in body else maya_cfg.get('executable','')
                    backend_val=body.get('backend') if 'backend' in body else maya_cfg.get('backend','auto')
                    prereqs=maya_engine.check_prerequisites(profile_snapshot(),root_val,backend_val)
                    bins=maya_engine.find_binaries(maya_engine.resolve_root(root_val),extra_exe=exe_val)
                    if bins:
                        prereqs={**prereqs,'binaries':bins,'has_binaries':True}
                    self._json(200,prereqs)
                except (ValueError,OSError,TypeError,OverflowError) as error:self._json(400,{'error':str(error)})
                return
            if not a.ENGINE_LOCK.acquire(blocking=False):self._json(409,{'error':'Detén la generación antes de cambiar el motor.'});return
            try:
                body=self._read_json_dict(65536)
                if self.path=='/api/harness/maya/config':
                    import maya_engine
                    model_id=body.get('model')
                    if manager.kind != 'maya' or not model_id:
                        raise ValueError('Elige un modelo válido de Project Maya.')
                    model_item=selected(model_id)
                    if 'maya_config' not in model_item:
                        raise ValueError('Elige un modelo válido de Project Maya.')
                    cfg_path=Path(model_item['config'])
                    updated=maya_engine.apply_family_settings(cfg_path,body.get('settings') or {})
                    if model_id:
                        pref_patch={'context':updated['context'],'effort':updated.get('reasoning_effort') or 'high'}
                        kv_val=(updated.get('kv_cache') if updated['family']=='minimax' else updated.get('kv'))
                        if kv_val:pref_patch['kv']=kv_val
                        a.MODEL_PREFERENCES.save(model_id,pref_patch)
                    self._json(200,{'maya_config':updated,'pending_reload':bool(manager.kind=='maya' and manager.loaded and model_id==manager.loaded)})
                elif self.path=='/api/harness/maya/action':
                    import maya_engine
                    from hardware_stats import profile_snapshot
                    act=str(body.get('action') or '')
                    maya_cfg=manager.settings.setdefault('maya',{'root':'','backend':'auto'})
                    if act not in ('check_update','clone_or_pull','update','build','cancel_setup','uninstall'):
                        raise ValueError('Acción de Maya desconocida.')
                    if act=='check_update':
                        cur_root=maya_engine.resolve_root(body.get('root') or maya_cfg.get('root'))
                        cur_ver=maya_engine.installed_version(cur_root)
                        rel=maya_engine.check_latest_release(cur_ver)
                        with updates.lock:
                            updates.state.setdefault('releases',{})['maya']=rel;updates.save()
                        self._json(200,{'release':rel,'prerequisites':maya_engine.check_prerequisites(profile_snapshot(),body.get('root') or maya_cfg.get('root'),body.get('backend') or maya_cfg.get('backend','auto')),'build':maya_engine.build_status()})
                    elif act in ('clone_or_pull','update'):
                        if local_model_loaded() or local_preparing():raise ValueError('Expulsa el modelo actual antes de actualizar motores.')
                        target=str(body.get('root') or maya_cfg.get('root') or '').strip() or None
                        res=maya_engine.clone_or_update_repo(target,tag=str(body.get('tag') or '').strip())
                        maya_cfg['root']=res['root']
                        if body.get('backend') in ('auto','cuda','hip'):maya_cfg['backend']=body['backend']
                        manager.save()
                        with updates.lock:
                            rel=updates.state.setdefault('releases',{}).setdefault('maya',{'repository':maya_engine.MAYA_REPO,'source_only':True})
                            rel['current']=res.get('version') or '';rel['available']=False;rel.pop('error',None)
                            updates.save()
                        self._json(200,{**res,'snapshot':manager.snapshot(),'prerequisites':maya_engine.check_prerequisites(profile_snapshot(),res['root'],maya_cfg.get('backend','auto')),'configs':maya_engine.list_configs(Path(res['root'])),'build':maya_engine.build_status()})
                    elif act=='build':
                        if local_model_loaded() or local_preparing():raise ValueError('Expulsa el modelo actual antes de preparar otro modelo.')
                        root = body.get('root') or maya_cfg.get('root')
                        backend = body.get('backend') or maya_cfg.get('backend','auto')
                        setup_model = body.get('setup_model', '')
                        setup_options = body.get('setup_options', {})
                        maya_engine.setup_arguments(backend,setup_model,setup_options)
                        prereqs = maya_engine.check_prerequisites(profile_snapshot(),root,backend)
                        if not prereqs['hardware_supported']:
                            raise ValueError(prereqs['note'])
                        if not maya_engine.find_python(maya_engine.resolve_root(root)):
                            raise ValueError('Instala Python 3.10 o superior para preparar Project Maya.')
                        if not maya_engine.resolve_root(root):
                            root = maya_engine.clone_or_update_repo(root or None)['root']
                        bld = maya_engine.start_build(root,backend,setup_model,setup_options)
                        if root:
                            maya_cfg['root'] = str(root)
                            manager.save()
                        self._json(200,{'build':bld,'snapshot':manager.snapshot()})
                    elif act=='cancel_setup':
                        self._json(200,{'build':maya_engine.cancel_setup()})
                    elif act=='uninstall':
                        if local_model_loaded() or local_preparing():raise ValueError('Expulsa el modelo actual antes de eliminar motores.')
                        if manager.kind!='api':a.stop_engine()
                        res=maya_engine.uninstall_installation(maya_cfg.get('root'))
                        manager.settings['maya']={'root':'','backend':'auto'};manager.save()
                        with updates.lock:
                            rel=updates.state.setdefault('releases',{}).get('maya',{})
                            if rel:rel.update(current='',available=False)
                            updates.save()
                        self._json(200,{**res,'snapshot':manager.snapshot(),'prerequisites':maya_engine.check_prerequisites(profile_snapshot(),'',maya_cfg.get('backend','auto')),'build':maya_engine.build_status()})
                    else:raise ValueError('Acción de Maya desconocida.')
                elif self.path=='/api/harness/configure':
                    # A provider model is only a selection (nothing in memory here): switching connection or
                    # engine releases it instead of asking the user to "unload" it first.
                    if manager.kind=='api':manager.release_remote()
                    if (health() or {}).get('loaded'):raise ValueError('Expulsa el modelo actual antes de cambiar de motor.')
                    a.stop_engine();state=manager.configure(body);a.VRAM_AUTO=strata_auto and manager.kind=='strata'
                    if manager.kind=='strata' and manager.executable().is_file():sync_strata_configs()
                    self._json(200,state)
                elif self.path=='/api/harness/connect':
                    import urllib.error,socket
                    try:self._json(200,manager.connect())
                    except (urllib.error.URLError,socket.timeout,ConnectionError) as error:
                        # Said in plain words instead of "<urlopen error [WinError 10061] …>".
                        reason=getattr(error,'reason',error);base=manager.settings.get('api',{}).get('base_url','')
                        why=('no responde (¿está en marcha y es correcta la dirección?)' if isinstance(reason,ConnectionRefusedError) or '10061' in str(reason)
                             else 'tardó demasiado en responder' if isinstance(reason,(socket.timeout,TimeoutError)) or 'timed out' in str(reason)
                             else 'no se encontró el servidor (revisa la dirección)' if 'getaddrinfo' in str(reason) or '11001' in str(reason)
                             else 'falló la conexión segura (certificado)' if 'CERTIFICATE' in str(reason).upper()
                             else str(reason)[:160])
                        raise ValueError('No se pudo conectar con '+(base or 'la API')+': '+why+'.') from None
                elif self.path=='/api/harness/model-context':self._json(200,manager.remote_context(body.get('model'),body.get('context')))
                elif self.path=='/api/harness/model-vision':self._json(200,manager.remote_vision(body.get('model'),body.get('mode')))
                elif self.path=='/api/harness/remote-model-config':self._json(200,manager.remote_configure_model(body.get('model'),body))
                elif self.path=='/api/harness/api-models/fetch':
                    if manager.kind!='api':raise ValueError('Conecta una API para actualizar sus modelos.')
                    manager.connect()
                    self._json(200,api_model_visibility())
                elif self.path=='/api/harness/api-models':
                    if 'hidden_all' in body:self._json(200,set_api_model_visibility(hidden_all=bool(body.get('hidden_all'))))
                    else:self._json(200,set_api_model_visibility(body.get('model'),bool(body.get('hidden'))))
                elif self.path=='/api/models/vision':
                    model=selected(body.get('model'))
                    if not isinstance(model,dict) or not model.get('config'):raise ValueError('Elige un modelo válido.')
                    path=Path(model['config']);cfg=_read_json(path,{})
                    mmproj=str(body.get('mmproj','')).strip()
                    if body.get('enabled') and (not Path(mmproj).is_file() or Path(mmproj).suffix.lower()!='.gguf'):raise ValueError('Elige un mmproj GGUF compatible.')
                    cfg['mmproj']=mmproj if body.get('enabled') else '';a.MODEL_PREFERENCES.save(model['id'],{})
                    from ui_preferences import atomic_json
                    atomic_json(path,cfg);self._json(200,{'vision':{'enabled':bool(cfg['mmproj']),'mmproj':mmproj,'supported':True,'encoder_available':True,'encoder':'Integrado en llama.cpp'}})
                elif self.path in ('/api/models/inspect','/api/models/register'):
                    info=inspect_llama_import(body.get('path',''),body.get('template_path'))
                    if self.path.endswith('/inspect'):self._json(200,info)
                    elif manager.kind=='rust':
                        # Strata Rust lists GGUFs added this way as rust--<id> and applies its own template.
                        result=register_llama_import({**info,'template':''},body.get('name'))
                        result['model']['id']='rust--'+info['identifier'];self._json(200,result)
                    else:self._json(200,register_llama_import(info,body.get('name')))
                else:self._json(404,{'error':'Acción desconocida.'})
            except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError) as error:self._json(400,{'error':str(error)})
            finally:a.ENGINE_LOCK.release()
    a.Handler=Handler
    # Scheduled tasks run on their own thread while the app is open; each run uses the local
    # /api/chat path, so journaling, permissions and the conversation are the usual ones.
    import scheduled
    scheduled.SCHEDULED.start(a.PORT)
