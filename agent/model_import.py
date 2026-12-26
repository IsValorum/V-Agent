"""Register local GGUF files without copying weights or loading a GPU model."""
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unicodedata

from runtime_paths import CONFIG_ROOT,SOURCE_ROOT,RUNTIME_ROOT,LOG_ROOT,command
ROOT = CONFIG_ROOT
PROFILES = ROOT / 'agent' / 'model-profiles.json'
ASSETS = ROOT / 'agent' / 'model-assets'
IMPORT_LOCK = threading.Lock()
SUPPORTED = {'qwen35moe','qwen4exp','clover_moe','glm5-next','glm5next','gemma4','deepseek4','lfm2moe','flint','kolibri1','inkling2_loop','inkling2'}
FAMILY_NAMES = {'qwen35moe':'Qwen MoE','qwen4exp':'Qwen 4','clover_moe':'Clover MoE','glm5-next':'GLM','glm5next':'GLM','gemma4':'Gemma 4','deepseek4':'DeepSeek 4','lfm2moe':'LFM2 MoE','flint':'Flint','kolibri1':'Kolibri','inkling2_loop':'Inkling 2','inkling2':'Inkling 2'}


def _metadata(path):
    tools_dir = str(SOURCE_ROOT / 'tools')
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    from gguf_reader import GGUFFile
    try:
        # The vocabulary arrays are skipped (the chat template is kept): reading them was most of an import.
        gguf = GGUFFile(path, skip_tokenizer=True)
    except (OSError, ValueError, KeyError, EOFError, OverflowError) as error:
        raise ValueError('No se pudo leer ese GGUF: ' + str(error)) from None
    if not gguf.tensors:
        raise ValueError('El GGUF no contiene los pesos de un modelo.')
    return gguf.metadata


def _existing(path, combination=False):
    """The registered model for this file.  A combined model (combined_models) is a hard link of a part another
    model may use too, so it is told apart by its path, and never answers for the file it links to."""
    for config_path in ROOT.glob('strata-*.json'):
        try:
            config = json.loads(config_path.read_text(encoding='utf-8-sig'))
            if bool(config.get('_val_combination')) != combination:
                continue
            args = config.get('args') or []
            for flag in ('--model','--native'):
                if flag not in args[:-1]:
                    continue
                candidate = Path(config.get('cwd') or ROOT) / args[args.index(flag)+1]
                same = (os.path.normcase(str(candidate.resolve())) == os.path.normcase(str(Path(path).resolve()))
                        if combination else candidate.exists() and os.path.samefile(path, candidate))
                if same:
                    return {'id':config.get('model_name') or config_path.stem.removeprefix('strata-'),
                            'display_name':config.get('display_name') or config.get('model_name') or path.stem,
                            'config':str(config_path),'tokenizer':config.get('tokenizer')}
        except (OSError, ValueError, TypeError):
            continue
    return None


def _path(value, extension):
    if not isinstance(value,str) or not value.strip():
        raise ValueError('Elige un archivo primero.')
    # Keep the chosen name: a Hugging Face cache entry is a link such as model.gguf ->
    # blobs/<hash>, and resolving it loses both the .gguf suffix and, for split models, the
    # part names used to find the sibling shards.  is_file() and readers follow links.
    path = Path(os.path.abspath(os.path.expandvars(os.path.expanduser(value.strip().strip('"')))))
    if not path.is_file() or path.suffix.lower() not in extension:
        raise ValueError('No se encontró un archivo ' + ' / '.join(extension) + ' en esa ruta.')
    return path


def _template_source(path, metadata, template_path=None):
    sidecar = _path(template_path,('.jinja','.jinja2')) if template_path else path.parent/'chat_template.jinja'
    if sidecar.is_file():
        if sidecar.stat().st_size > 262144:
            raise ValueError('La plantilla es demasiado grande (máximo 256 KB).')
        try:
            return sidecar.read_text(encoding='utf-8-sig'), str(sidecar)
        except UnicodeError:
            raise ValueError('La plantilla debe estar guardada como UTF-8.') from None
    source = metadata.get('tokenizer.chat_template')
    if not isinstance(source,str) or not source.strip():
        if not metadata.get('general.architecture'):
            # Not a model file (a later part of a split one): registered as it is, so the engine says what it is.
            return '', 'gguf'
        raise ValueError('El modelo no trae plantilla. Elige su archivo Jinja en «Plantilla».')
    return source, 'gguf'


def _validate_source(source):
    import jinja2
    from jinja2.sandbox import ImmutableSandboxedEnvironment
    # Match the inference frontend's handling of Transformers generation blocks.
    code = re.sub(r'({%-?\s*)endgeneration(\s*-?%})',r'\1endif\2',source)
    code = re.sub(r'({%-?\s*)generation(\s*-?%})',r'\1if true\2',code)
    env = ImmutableSandboxedEnvironment(extensions=['jinja2.ext.loopcontrols'])
    env.filters['from_json'] = json.loads
    try:
        env.parse(code)
    except jinja2.TemplateError as error:
        raise ValueError('La plantilla Jinja contiene un error: ' + str(error)) from None


def inspect_local_model(value, template_path=None, combination=False):
    from engram import display_stem, first_part, split_summary, total_size
    # Any part of a split model may be picked: the model is its first part, when that one is beside it.
    path = first_part(_path(value,('.gguf',)))
    split = split_summary(path)
    existing = _existing(path, combination)
    profiles = json.loads(PROFILES.read_text(encoding='utf-8'))
    if existing:
        # A model taken off the list (forget_model) comes back when its file is added again.
        return {'path':str(path),'name':existing['display_name'],'already_registered':True,
                'hidden':existing['id'] in profiles.get('ignored_models',[]),
                'model':existing,'family':'Registrado','size_gib':round(total_size(path)/2**30,2),
                'parts':split['parts'],'missing':split['missing']}
    metadata = _metadata(path)
    arch = metadata.get('general.architecture')
    # Nothing is refused here about a split model: whether this file is the one to load, and whether its parts are
    # all there and match, is the engine's own answer when it loads (in its own words).
    source, origin = _template_source(path,metadata,template_path)
    _validate_source(source)
    context = metadata.get(str(arch)+'.context_length')
    return {'path':str(path),'name':str(metadata.get('general.name') or display_stem(path)),
            'architecture':arch,'family':FAMILY_NAMES.get(arch,arch),'size_gib':round(total_size(path)/2**30,2),
            'template_source':origin,'template_name':Path(origin).name if origin!='gguf' else 'Incluida en el GGUF',
            'trained_context':int(context) if isinstance(context,(int,float)) and context>0 else None,
            'parts':split['parts'],'missing':split['missing'],
            'warnings':([] if arch in SUPPORTED else ['La compatibilidad de esta arquitectura se comprobará al cargar el modelo.'])
                       +(['Faltan partes de este modelo en su carpeta; el motor no podrá cargarlo hasta que estén.'] if split['missing'] else []),
            'already_registered':False}


def _atomic_json(path, data):
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,prefix='.'+path.name,suffix='.tmp',delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(data,stream,ensure_ascii=False,indent=2)
        stream.write('\n')
    try:
        os.replace(temporary,path)
    finally:
        if temporary.exists():
            temporary.unlink()


_REJECTIONS = {}


def strata_rejection(exe, model):
    """Ask the installed Strata engine itself whether it runs this GGUF's architecture.

    Since 1.0.2 a model is registered without V-Agent's own (soon outdated) list of families, but an
    unsupported one then failed only at load, after the server's three restarts (~45 s), with an
    English message. The engine refuses an unknown architecture in ~0.1 s before reading weights;
    a supported model starts loading instead, and is stopped after a short wait. Cached per
    engine build and model file.
    """
    exe, model = Path(exe), Path(model)
    try:
        key = (str(exe), exe.stat().st_mtime_ns, str(model), model.stat().st_mtime_ns)
    except OSError:
        return None
    cache = LOG_ROOT.parent / 'cache' / 'strata-support.json'
    if not _REJECTIONS:
        try:
            saved = json.loads(cache.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            saved = {}
        if isinstance(saved, dict):
            for encoded, reason in saved.items():
                try:
                    key_saved = json.loads(encoded)
                except (TypeError, ValueError):
                    continue
                if isinstance(key_saved, list) and len(key_saved) == 4 and (reason is None or isinstance(reason, str)):
                    _REJECTIONS[tuple(key_saved)] = reason
    if key in _REJECTIONS:
        return _REJECTIONS[key]
    reason = None
    try:
        process = subprocess.Popen([str(exe), '--model', str(model), '--tokens', '1', '--max-new', '1', '--max-context', '64'],
                                   cwd=str(exe.parent), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            output, _ = process.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill(); process.communicate()
            output = b''
        text = output.decode('utf-8', 'replace')
        match = re.search(r"is a '([^']+)' model, which this engine does not run", text)
        if match:
            reason = match[1]
    except OSError:
        return None
    _REJECTIONS[key] = reason
    try:  # a supported model costs a 2 s probe: once per engine build and model file, not per start
        cache.parent.mkdir(parents=True, exist_ok=True)
        _atomic_json(cache, {json.dumps(list(k)): v for k, v in list(_REJECTIONS.items())[-200:]})
    except OSError:
        pass
    return reason


def unsupported_message(architecture):
    return ('Strata no ejecuta modelos de arquitectura «%s». Usa llama.cpp para este modelo '
            '(Ajustes → Modelo → Motor) o busca una versión de Strata que la admita.' % architecture)


def register_local_model(value, name=None, template_path=None, combination=False):
    if not IMPORT_LOCK.acquire(blocking=False):
        raise ValueError('Ya se está añadiendo otro modelo. Espera a que termine.')
    committed_asset = None
    profiles_before = None
    config_path = None
    try:
        info = inspect_local_model(value,template_path,combination)
        if info.get('already_registered'):
            if info.get('hidden'):
                profiles = json.loads(PROFILES.read_text(encoding='utf-8'))
                profiles['ignored_models'] = [item for item in profiles.get('ignored_models',[]) if item != info['model']['id']]
                _atomic_json(PROFILES,profiles)
            return {'status':'already_registered','model':info['model']}
        # Whether the engine runs this architecture is asked when the model is loaded (desktop_runtime.load):
        # asking here started the engine for up to 2 s per model of a list being imported.
        path = Path(info['path'])
        display = str(name or info['name']).strip()[:120]
        if not display:
            raise ValueError('Escribe un nombre para el modelo.')
        ascii_name = unicodedata.normalize('NFKD',display).encode('ascii','ignore').decode().lower()
        base = re.sub('[^a-z0-9]+','-',ascii_name).strip('-')[:56] or 'modelo'
        ASSETS.mkdir(parents=True,exist_ok=True)
        model_id = base
        suffix = 2
        while (ROOT/f'strata-{model_id}.json').exists() or (ASSETS/model_id).exists():
            model_id = f'{base}-{suffix}'; suffix += 1
        config_path = ROOT/f'strata-{model_id}.json'
        source, origin = _template_source(path,_metadata(path),template_path)
        with tempfile.TemporaryDirectory(dir=ASSETS,prefix='.import-') as scratch:
            scratch = Path(scratch).resolve()
            if not scratch.is_relative_to(ASSETS.resolve()):
                raise RuntimeError('Ruta temporal no válida.')
            # Only the chat template now; the tokenizer is extracted and the template tried on it by
            # prepare_local_model() when the model is first loaded (about 2 s per model of a list).
            token_dir = scratch/'tokenizer'
            token_dir.mkdir()
            (token_dir/'chat_template.jinja').write_text(source,encoding='utf-8')
            (token_dir/'template-source.json').write_text(json.dumps({'source':origin,'sha256':hashlib.sha256(source.encode()).hexdigest()},ensure_ascii=False,indent=2),encoding='utf-8')
            arch = info['architecture']
            kv = 'q8_0' if arch in ('qwen35moe','clover_moe','kolibri1','flint','inkling2_loop','inkling2') else 'fp16'
            context = max(2048,min(16384,info.get('trained_context') or 16384))
            profiles = json.loads(PROFILES.read_text(encoding='utf-8'))
            presets = copy.deepcopy(profiles['profiles'])
            for preset in presets.values():
                preset['sampling']['repetition_penalty'] = 1.0
            for key in ('code','agent'):
                presets[key]['sampling']['presence_penalty'] = 0
            from runtime_paths import active_engine_executable
            engine = active_engine_executable('strata', RUNTIME_ROOT/'strata/strata-poly.exe')
            asset = ASSETS/model_id
            config = {'exe':str(engine),'_val_managed_engine':True,
                      'args':['--model',str(path),'--kv',kv,'--max-context',str(context)],
                      'cwd':str(ROOT),'tokenizer':str(asset/'tokenizer'),'model_name':model_id,'display_name':display,
                      'log':str(LOG_ROOT/f'strata-{model_id}.log'),'lib_dirs':[str(engine.parent/'lib'),str(engine.parent)],
                      'host':'127.0.0.1','port':19382,'gpu':0,'gpus_asked':True,'fit_max_tokens':True,
                      'switch_on_request':True,'reasoning_effort':'high','preserve_thinking':True,'tool_call_recovery':True,
                      '_val_prepare_pending':True,'_val_combination':bool(combination),
                      'sampling':{key:value for key,value in presets['code']['sampling'].items() if key not in ('max_tokens','seed')}}
            asset.mkdir()
            committed_asset = asset
            os.replace(token_dir,asset/'tokenizer')
            profiles_before = copy.deepcopy(profiles)
            profiles.setdefault('models',{})[model_id] = {'profiles':presets,'architecture':arch,'template':str(asset/'tokenizer/chat_template.jinja'),'text_only':True}
            _atomic_json(PROFILES,profiles)
            _atomic_json(config_path,config)
        return {'status':'added','model':{'id':model_id,'display_name':display,'config':str(config_path)},'context':context}
    except Exception:
        if committed_asset is not None and (config_path is None or not config_path.exists()):
            if profiles_before is not None:
                _atomic_json(PROFILES,profiles_before)
            if committed_asset.resolve().is_relative_to(ASSETS.resolve()):
                shutil.rmtree(committed_asset)
        raise
    finally:
        IMPORT_LOCK.release()



def forget_model(model_id, ignore_unmanaged=True):
    """Take a model of the shared registry off the list.  Its weights are never touched: one V-Agent registered loses
    its registration (config, prepared tokenizer, profiles); any other is only hidden unless ignore_unmanaged is False."""
    model_id = str(model_id or '')
    config_path = None
    matched_cfg = {}
    for candidate in ROOT.glob('strata-*.json'):
        try:
            cand_cfg = json.loads(candidate.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            continue
        if isinstance(cand_cfg, dict) and (cand_cfg.get('model_name') == model_id or candidate.stem.removeprefix('strata-') == model_id):
            config_path = candidate
            matched_cfg = cand_cfg
            break
    try:
        profiles = json.loads(PROFILES.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        profiles = {'models': {}, 'ignored_models': []}
    if config_path is not None and (matched_cfg.get('_val_managed_engine') or matched_cfg.get('_val_combination')):
        config_path.unlink(missing_ok=True)
        for aid in {model_id, str(matched_cfg.get('model_name') or '')}:
            if not aid:
                continue
            asset = ASSETS / aid
            if asset.is_dir() and asset.resolve().is_relative_to(ASSETS.resolve()):
                shutil.rmtree(asset, ignore_errors=True)
            (profiles.get('models') or {}).pop(aid, None)
    elif ignore_unmanaged and model_id and model_id not in profiles.setdefault('ignored_models', []):
        profiles['ignored_models'].append(model_id)
    _atomic_json(PROFILES, profiles)


def prune_missing_models(loaded_ids=()):
    """Remove V-Agent-managed registrations whose GGUF file was deleted from disk on a mounted drive."""
    loaded = {str(x) for x in (loaded_ids or ()) if x}
    removed = []
    for candidate in list(ROOT.glob('strata-*.json')):
        try:
            cfg = json.loads(candidate.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            continue
        if not isinstance(cfg, dict) or not (cfg.get('_val_managed_engine') or cfg.get('_val_combination')):
            continue
        mid = str(cfg.get('model_name') or candidate.stem.removeprefix('strata-'))
        if mid in loaded:
            continue
        args = cfg.get('args') or []
        if '--model' not in args[:-1]:
            continue
        raw = str(args[args.index('--model') + 1] or '')
        if not raw.lower().endswith('.gguf'):
            continue
        path = Path(cfg.get('cwd') or ROOT) / raw if not Path(raw).is_absolute() else Path(raw)
        if path.is_file():
            continue
        # Leave entries on disconnected external/network drives alone; only prune when the drive/root exists.
        if path.anchor and not Path(path.anchor).exists():
            continue
        forget_model(mid)
        removed.append(mid)
    return removed


def prepare_local_model(config_path):
    """Finish a model imported quickly: extract its tokenizer next to its chat template and check that the
    template renders a conversation with it. Runs once, before the first load; returns True when it did work."""
    config_path = Path(config_path)
    config = json.loads(config_path.read_text(encoding='utf-8-sig'))
    if not config.get('_val_prepare_pending'):
        return False
    args = config.get('args') or []
    model = Path(args[args.index('--model') + 1]) if '--model' in args[:-1] else None
    token_dir = Path(config.get('tokenizer') or '')
    if not model or not model.is_file():
        raise ValueError('No se encontró el archivo del modelo: ' + str(model or ''))
    template = token_dir / 'chat_template.jinja'
    if not template.is_file():
        raise ValueError('Falta la plantilla de chat del modelo; vuelve a añadirlo.')
    if str(SOURCE_ROOT / 'tools') not in sys.path:
        sys.path.insert(0, str(SOURCE_ROOT / 'tools'))
    import strata_tokenizer as ST
    from serve.frontend import ChatTemplate
    with tempfile.TemporaryDirectory(dir=ASSETS, prefix='.prepare-') as scratch:
        scratch = Path(scratch).resolve()
        if not scratch.is_relative_to(ASSETS.resolve()):
            raise RuntimeError('Ruta temporal no válida.')
        try:
            ST.extract(str(model), str(scratch))
        except SystemExit as error:
            raise ValueError('No se pudo preparar el tokenizador: ' + str(error)) from None
        fresh = scratch / 'tokenizer'
        for name in ('chat_template.jinja', 'template-source.json'):     # the imported template wins
            if (token_dir / name).is_file():
                shutil.copy2(token_dir / name, fresh / name)
        tokenizer = ST.Tokenizer.from_dir(fresh)
        special = tokenizer.special_ids or {}
        kwargs = {key: tokenizer.decode([special[meta]]) for key, meta in
                  [('bos_token', 'tokenizer.ggml.bos_token_id'), ('eos_token', 'tokenizer.ggml.eos_token_id')] if meta in special}
        try:
            rendered = ChatTemplate(fresh / 'chat_template.jinja').render([{'role': 'user', 'content': 'Hola'}], enable_thinking=True,
                                                                           reasoning_effort='xhigh', no_date=True, **kwargs)
            if not rendered or not tokenizer.encode(rendered, parse_special=True):
                raise ValueError('La plantilla no produjo un mensaje válido.')
        except Exception as error:
            raise ValueError('La plantilla no pudo preparar una conversación: ' + str(error)) from None
        if not token_dir.resolve().is_relative_to(ASSETS.resolve()):
            raise RuntimeError('Ruta del tokenizador no válida.')
        # The old folder is moved aside first: if the new one cannot take its place, the old one goes back.
        old = scratch / 'previous'
        os.replace(token_dir, old)
        try:
            os.replace(fresh, token_dir)
        except OSError:
            os.replace(old, token_dir)
            raise
    config.pop('_val_prepare_pending', None)
    _atomic_json(config_path, config)
    return True

def pick_local_file(kind='model'):
    if kind not in ('model','template','draft','draft-folder','strata-draft','shard','shard-models','mmproj','encoder','project','engine','plugin','maya','models','browser'):
        raise ValueError('Tipo de archivo no válido.')
    flags = subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
    result = subprocess.run(command('pick',kind),capture_output=True,text=True,encoding='utf-8',timeout=300,creationflags=flags)
    if result.returncode:
        # ValueError: the UI shows the message as is (a RuntimeError was wrapped in "Could not add the model: ...",
        # even when the user was picking a project folder).
        if kind in ('project','plugin','maya','models','draft-folder'):
            raise ValueError('No se pudo abrir el selector de carpetas. Puedes pegar la ruta de la carpeta.')
        raise ValueError('No se pudo abrir el selector de archivos. Puedes pegar la ruta del archivo.')
    return json.loads(result.stdout)
