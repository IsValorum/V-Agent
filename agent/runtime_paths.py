"""Read-only application resources and independently writable user data."""
import os
from pathlib import Path
import sys

SOURCE_ROOT=Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parents[1]))
DATA_ROOT=Path(os.environ.get('STRATA_AGENT_DATA') or (Path(sys.executable).parent/'data' if getattr(sys,'frozen',False) else SOURCE_ROOT/'data')).resolve()
CONFIG_ROOT=DATA_ROOT/'strata'
RUNTIME_ROOT=SOURCE_ROOT/'runtime'
# The interface as built by scripts/build-ui.py from agent/ui/ (served by the core and the desktop app).
UI_DIST=SOURCE_ROOT/'agent'/'ui'/'dist'
SETTINGS_ROOT=DATA_ROOT/'settings'
LOG_ROOT=DATA_ROOT/'logs'


def log_for_append(path,limit=8*2**20):
    """Engine logs are appended to on every start and every request: past `limit` the old part
    moves to <name>.1 (replacing the previous one), so a log never grows without bound."""
    path=Path(path)
    try:
        if path.stat().st_size>limit:os.replace(path,path.with_name(path.name+'.1'))
    except OSError:pass  # Missing, or still open by a running engine: try again on the next start.
    path.parent.mkdir(parents=True,exist_ok=True)
    return path


def log_tail(path,size=2200,since=0):
    """The last `size` characters without reading a large log into memory.  `since` is where the process being
    reported started writing — the size of the log taken before it launched, like `_ready` uses: without it, a load
    that dies in a second answers with the previous session's lines."""
    try:
        with open(path,'rb') as stream:
            stream.seek(0,2);end=stream.tell()
            if end<=since:return ''
            stream.seek(max(0,since,end-size*4))
            return stream.read().decode('utf-8','replace')[-size:]
    except OSError:return ''

def command(role,*args):
    if getattr(sys,'frozen',False):return [sys.executable,'--role',role,'--',*map(str,args)]
    files={'agent':SOURCE_ROOT/'backend.py','strata-server':SOURCE_ROOT/'serve/server.py','pc':SOURCE_ROOT/'agent/pc_mcp.py',
           'web':SOURCE_ROOT/'web_mcp/buscador_mcp.py','webtools':SOURCE_ROOT/'web_mcp/http_tools_mcp.py','autobrowser':SOURCE_ROOT/'agent/browser_mcp.py','admin':SOURCE_ROOT/'agent/admin_mcp.py','admin-helper':SOURCE_ROOT/'agent/admin_helper.py','computer':SOURCE_ROOT/'agent/computer_mcp.py','pick':SOURCE_ROOT/'agent/pick_model_file.py','memory':SOURCE_ROOT/'agent/memory_mcp.py','skills':SOURCE_ROOT/'agent/skills_mcp.py'}
    if role in ('web','webtools','autobrowser','admin','admin-helper','computer'):return [sys.executable,str(SOURCE_ROOT/'backend.py'),'--role',role,'--',*map(str,args)]
    return [sys.executable,str(files[role]),*map(str,args)]

# Windows LANGID written by the installer (one per interface language; the primary language is the fallback).
INSTALLER_LANGUAGES={1034:'es',3082:'es',2058:'es',1033:'en',2057:'en',1046:'pt',2070:'pt',1036:'fr',1031:'de',1041:'ja',2052:'zh',4100:'zh',1042:'ko',1081:'hi',1057:'id',1066:'vi',1054:'th',1055:'tr',1025:'ar'}

def installer_language():
    """Language picked in the installer (install-language.txt next to V-Agent.exe), if any."""
    if not getattr(sys,'frozen',False):return None
    try:value=int((Path(sys.executable).resolve().parent.parent/'install-language.txt').read_text(encoding='ascii').strip())
    except (OSError,ValueError):return None
    return INSTALLER_LANGUAGES.get(value) or INSTALLER_LANGUAGES.get(value&0x3ff|0x400)

SEED_FILES=('model-profiles.json','creator-recommendations.json','template-provenance.json')


def active_engine_executable(kind, default):
    """Return the user's configured custom executable when active, else the managed/bundled one."""
    from engine_updates import executable
    try:
        cfg_file = SETTINGS_ROOT / 'engines.json'
        if cfg_file.is_file():
            import json as _json
            data = _json.loads(cfg_file.read_text(encoding='utf-8-sig'))
            kind_cfg = data.get(kind) if isinstance(data, dict) else None
            if isinstance(kind_cfg, dict) and kind_cfg.get('variant') == 'custom':
                custom = str(kind_cfg.get('executable') or '').strip()
                if custom and Path(custom).is_file():
                    return Path(custom)
    except Exception:
        pass
    return executable(kind, default)


def strata_vision_executable():
    """Use the vision encoder alongside the active Strata engine (falling back to managed)."""
    from engine_updates import executable
    engine=active_engine_executable('strata',RUNTIME_ROOT/'strata/strata-poly.exe')
    candidate=engine.parent/'strata-vision.exe'
    if candidate.is_file():return candidate
    return executable('strata',RUNTIME_ROOT/'strata/strata-poly.exe').parent/'strata-vision.exe'


def _managed_vision_encoder(saved):
    path=Path(saved) if saved else None
    bundled=RUNTIME_ROOT/'strata/strata-vision.exe'
    updates=DATA_ROOT/'engine-updates'/'strata'
    # A path that no longer exists (program moved or reinstalled elsewhere) is not a choice to keep.
    if not path or path==bundled or path.is_relative_to(updates) or not path.is_file():
        return str(strata_vision_executable())
    return str(path)  # An explicitly selected encoder is not overwritten.

def seed_agent_files():
    """Copy the clean starting data into the user's folder when missing (first start, fresh clone)."""
    import shutil
    (CONFIG_ROOT/'agent').mkdir(parents=True,exist_ok=True)
    for name in SEED_FILES:
        dest=CONFIG_ROOT/'agent'/name
        if not dest.exists():shutil.copy2(SOURCE_ROOT/'agent'/name,dest)

MIGRATIONS_FILE=DATA_ROOT/'migrations.json'


def migrate_program_layout(program_dir=None):
    """Once, on the first start after updating from 1.1.15 or earlier: settings that name the old program
    layout (core\\strata-core.exe, core\\_internal\\…) are pointed at the new one (core\\v-agent-core.exe,
    core\\lib\\…). Only whole JSON strings that start with the old program path change, only in the settings
    files listed here (never tokenizer vocabularies, where those words are tokens). Returns the files changed."""
    import json
    if program_dir is None:
        if not getattr(sys,'frozen',False):return []
        program_dir=Path(sys.executable).resolve().parent.parent
    done={}
    try:done=json.loads(MIGRATIONS_FILE.read_text(encoding='utf-8'))
    except (OSError,ValueError):pass
    if not isinstance(done,dict):done={}
    if done.get('program-layout-2'):return []
    core=Path(program_dir)/'core'
    renames=[(str(core/'_internal'),str(core/'lib')),(str(core/'strata-core.exe'),str(core/'v-agent-core.exe'))]

    def fix(value):
        if isinstance(value,str):
            for old,new in renames:
                if os.path.normcase(value).startswith(os.path.normcase(old)):
                    return new+value[len(old):]
            return value
        if isinstance(value,list):return [fix(item) for item in value]
        if isinstance(value,dict):return {key:fix(item) for key,item in value.items()}
        return value

    files=[*DATA_ROOT.glob('*.json'),*SETTINGS_ROOT.glob('*.json'),*CONFIG_ROOT.glob('*.json'),
           *(CONFIG_ROOT/'agent').glob('*.json'),*(DATA_ROOT/'extensions').glob('*.json')]
    changed=[]
    for file in files:
        if file==MIGRATIONS_FILE:continue
        try:
            data=json.loads(file.read_text(encoding='utf-8-sig'))
        except (OSError,ValueError):continue
        fixed=fix(data)
        if fixed!=data:
            temporary=file.with_name(file.name+'.migrating')
            temporary.write_text(json.dumps(fixed,ensure_ascii=False,indent=2),encoding='utf-8')
            os.replace(temporary,file)
            changed.append(str(file))
    done['program-layout-2']=True
    MIGRATIONS_FILE.parent.mkdir(parents=True,exist_ok=True)
    MIGRATIONS_FILE.write_text(json.dumps(done,indent=2),encoding='utf-8')
    return changed


def bootstrap():
    import json,shutil,time,uuid
    for folder in (DATA_ROOT,CONFIG_ROOT,SETTINGS_ROOT,LOG_ROOT,CONFIG_ROOT/'agent',DATA_ROOT/'cache/browser'):folder.mkdir(parents=True,exist_ok=True)
    # Settings written by an earlier version that name the old program layout (see migrate_program_layout).
    try:migrate_program_layout()
    except OSError:pass  # Tried again on the next start: nothing was marked done.
    preferences=SETTINGS_ROOT/'app-preferences.json'
    if not preferences.exists():
        # First start after installing: the interface (and its tutorial) use the installer language.
        language=installer_language()
        if language:preferences.write_text(json.dumps({'language':language},ensure_ascii=False),encoding='utf-8')
    assets=CONFIG_ROOT/'agent/model-assets'
    if not assets.exists() and (SOURCE_ROOT/'seeds/model-assets').is_dir():shutil.copytree(SOURCE_ROOT/'seeds/model-assets',assets)
    assets.mkdir(parents=True,exist_ok=True)
    seed_agent_files()
    for name in ('ui-preferences.json','model-preferences.json'):
        dest=SETTINGS_ROOT/name;seed=SOURCE_ROOT/'seeds/preferences'/name
        if not dest.exists() and seed.exists():shutil.copy2(seed,dest)
    for seed in (SOURCE_ROOT/'seeds/configs').glob('strata-*.json'):
        dest=CONFIG_ROOT/seed.name
        if dest.exists():continue
        cfg=json.loads(seed.read_text(encoding='utf-8-sig'));identifier=cfg['model_name']
        cfg['_val_managed_engine']=True
        cfg.update(exe=str(RUNTIME_ROOT/'strata/strata-poly.exe'),cwd=str(CONFIG_ROOT),port=19382,
                   tokenizer=str(assets/identifier/'tokenizer'),log=str(LOG_ROOT/(seed.stem+'.log')))
        cfg['lib_dirs']=[str(RUNTIME_ROOT/'strata/lib')]
        if cfg.get('vision'):cfg['vision']['exe']=_managed_vision_encoder(cfg['vision'].get('exe'))
        if cfg.get('agent_vision'):cfg['agent_vision']['exe']=_managed_vision_encoder(cfg['agent_vision'].get('exe'))
        args=cfg.get('args',[])
        if '--expert-profile' in args[:-1]:
            old=Path(args[args.index('--expert-profile')+1]);profile=assets/identifier/'expert-profile.txt'
            args[args.index('--expert-profile')+1]=str(profile if profile.exists() else old)
        dest.write_text(json.dumps(cfg,ensure_ascii=False,indent=2),encoding='utf8')
    managed_strata_roots=(
        os.path.normcase(str((DATA_ROOT/'engine-updates'/'strata').resolve())).rstrip('\\/')+os.sep,
        os.path.normcase(str((RUNTIME_ROOT/'strata').resolve())).rstrip('\\/')+os.sep,
    )
    for dest in CONFIG_ROOT.glob('strata-*.json'):
        try:
            cfg=json.loads(dest.read_text(encoding='utf-8-sig'))
        except (OSError,ValueError):
            continue
        if not isinstance(cfg,dict) or not cfg.get('model_name'):
            continue
        old_exe=str(cfg.get('exe') or '')
        try:in_managed=bool(old_exe) and any(os.path.normcase(str(Path(old_exe).resolve())).startswith(root) for root in managed_strata_roots)
        except OSError:in_managed=False
        if cfg.get('_val_managed_engine') or in_managed:
            active_exe=active_engine_executable('strata',RUNTIME_ROOT/'strata/strata-poly.exe')
            changed={**cfg,'_val_managed_engine':True,'exe':str(active_exe),'lib_dirs':[str(active_exe.parent/'lib'),str(active_exe.parent)],'cwd':str(CONFIG_ROOT),'port':19382}
            identifier=cfg['model_name'];changed['tokenizer']=str(assets/identifier/'tokenizer')
            changed['log']=str(LOG_ROOT/(dest.stem+'.log'))
            args=list(cfg.get('args',[]));profile=assets/identifier/'expert-profile.txt'
            if '--expert-profile' in args[:-1] and profile.exists():args[args.index('--expert-profile')+1]=str(profile)
            changed['args']=args
            for key in ('vision','agent_vision'):
                if cfg.get(key):changed[key]={**cfg[key],'exe':_managed_vision_encoder(cfg[key].get('exe'))}
            if changed!=cfg:dest.write_text(json.dumps(changed,ensure_ascii=False,indent=2),encoding='utf8')
    mcp=DATA_ROOT/'mcp.json'
    servers={}
    for name,role in [('pc','pc'),('search','web'),('web','webtools'),('admin','admin'),('computer','computer'),('memory','memory'),('skills','skills')]:
        argv=command(role)
        servers[name]={'command':argv[0],'args':argv[1:],'cwd':str(DATA_ROOT),
            'timeout_ms':315000 if role=='pc' else 60000,
            'env':{'PYTHONUTF8':'1','PYTHONIOENCODING':'utf-8','STRATA_AGENT_DATA':str(DATA_ROOT)}}
    try:
        existing=json.loads(mcp.read_text(encoding='utf-8-sig')) if mcp.exists() else {'mcpServers':{}}
    except (OSError,ValueError):
        existing=None
    if (existing is None or not isinstance(existing,dict)
            or ('mcpServers' in existing and not isinstance(existing['mcpServers'],dict))):
        # Keep a readable copy of an unreadable or mis-shaped file before restoring the defaults:
        # users may have hand-written custom servers in it.
        try:
            if mcp.is_file():
                mcp.replace(mcp.with_name(mcp.name+'.corrupt-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6]))
        except OSError:
            pass
        existing={'mcpServers':{}}
    existing.setdefault('mcpServers',{})
    # Migrate the old bundled 'duckduckgo' server entry to 'search' so existing installs do not run both.
    old_ddg=existing.setdefault('mcpServers',{}).get('duckduckgo')
    if isinstance(old_ddg,dict) and (old_ddg.get('_val_bundled') or 'VALHarness' in old_ddg.get('command','')):
        existing['mcpServers'].pop('duckduckgo',None)
    # The autonomous browser is no longer offered: the visible browser handles sites that block plain HTTP/search.
    old_autobrowser=existing.setdefault('mcpServers',{}).get('autobrowser')
    if isinstance(old_autobrowser,dict) and (old_autobrowser.get('_val_bundled') or 'VALHarness' in old_autobrowser.get('command','')):
        existing['mcpServers'].pop('autobrowser',None)
    # Built-in Hugging Face MCP removed: HF CLI commands run through the terminal instead.
    old_hf=existing.setdefault('mcpServers',{}).get('hf')
    if isinstance(old_hf,dict) and (old_hf.get('_val_bundled') or 'hf_mcp.py' in str(old_hf)):
        existing['mcpServers'].pop('hf',None)
    # Refresh bundled worker locations after moving/updating the portable app;
    # keep manually registered servers and their options intact.
    for name,entry in servers.items():
        prior=existing.setdefault('mcpServers',{}).get(name,{})
        if not isinstance(prior,dict):prior={}
        bundled=not prior or prior.get('_val_bundled') or 'VALHarness' in prior.get('command','')
        # The built-in servers are locked (core_lock): every start writes their entry back as shipped, so an
        # edited mcp.json cannot change how they run.  Only a signed unlock keeps hand-made changes.
        try:
            import core_lock
            keep=core_lock.unlocked()
        except Exception:
            keep=False
        if not keep:existing['mcpServers'][name]={**entry,'_val_bundled':True}
        elif bundled:existing['mcpServers'][name]={**prior,**entry,'_val_bundled':True}
    from ui_preferences import atomic_json
    atomic_json(mcp,existing)
    empty=DATA_ROOT/'engine-mcp.json'
    if not empty.exists():empty.write_text('{"mcpServers":{}}',encoding='utf8')
    os.environ['STRATA_AGENT_DATA']=str(DATA_ROOT)
    os.environ['STRATA_AGENT_BROWSER_PROFILE']=str(DATA_ROOT/'cache/browser')
    os.environ['STRATA_AGENT_NO_OPEN']='1'
    _current_path = os.environ.get('PATH', '')
    _root_norm = os.path.normcase(os.path.normpath(str(RUNTIME_ROOT)))
    if not any(os.path.normcase(os.path.normpath(p)) == _root_norm for p in _current_path.split(os.pathsep) if p):
        os.environ['PATH'] = str(RUNTIME_ROOT) + os.pathsep + _current_path
