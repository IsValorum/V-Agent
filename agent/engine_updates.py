"""Official prebuilt releases, staged locally and activated only on explicit request."""
import hashlib
import json
import os
from pathlib import Path,PurePosixPath
import re
import shutil
import subprocess
import threading
import time
import urllib.request
import urllib.parse
import zipfile
from runtime_paths import DATA_ROOT
from ui_preferences import atomic_json

FEEDS={'llama-cpu':('ggml-org/llama.cpp',r'^llama-.*-bin-win-cpu-x64\.zip$','llama-server.exe'),
       'llama-cuda':('ggml-org/llama.cpp',r'^llama-.*-bin-win-cuda-12\.4-x64\.zip$','llama-server.exe'),
       'llama-vulkan':('ggml-org/llama.cpp',r'^llama-.*-bin-win-vulkan-x64\.zip$','llama-server.exe'),
       'strata':('simplexai-labs/PolyStrata',r'^strata-poly-windows-x64-.*\.zip$','strata-poly.exe'),
       # Published as rustingstrata-windows-x86_64.exe (older builds: strata-windows-x86_64.exe); installed as strata.exe.
       'rust':('RustingStudio/RustingStrata',r'^(?:rusting)?strata-windows-x86_64\.exe$','strata.exe')}
# When the exact name is not there any more (a publisher that renames its asset would otherwise look like "nothing
# published"): every word must be in the name, none of the forbidden ones, and it must end with the same kind of
# file.  One such asset is taken; several different ones are not guessed between - the message names them.
_LOOSE={'llama-cpu':(('llama','win','cpu','64'),('.zip',),('arm','cudart')),
        'llama-cuda':(('llama','win','cuda','64'),('.zip',),('arm','cudart')),
        'llama-vulkan':(('llama','win','vulkan','64'),('.zip',),('arm','cudart')),
        'strata':(('strata-poly','win','64'),('.zip',),('arm',)),
        'rust':(('strata','win','64'),('.exe',),('arm',))}


LLAMA_FEEDS=('llama-cpu','llama-cuda','llama-vulkan')


def _pick_asset(key,releases,include_prerelease=False,prerelease_only=False):
    """((release, asset) of the newest build for `key`, None), or (None, the asset names the releases carry)."""
    _,pattern,_=FEEDS[key]
    published=[r for r in releases if not r.get('draft') and (
        bool(r.get('prerelease')) if prerelease_only else (include_prerelease or not r.get('prerelease')))]
    strict=[(r,a) for r in published for a in r.get('assets',[]) if re.fullmatch(pattern,a['name'])]
    if strict:
        return max(strict,key=lambda pair:str(pair[0].get('published_at') or pair[0].get('created_at') or '')),None
    words,suffixes,forbidden=_LOOSE.get(key,((),(),()))
    loose=[(r,a) for r in published for a in r.get('assets',[])
           if a['name'].lower().endswith(suffixes) and all(w in a['name'].lower() for w in words) and not any(w in a['name'].lower() for w in forbidden)]
    if len({a['name'] for _,a in loose})==1:
        return max(loose,key=lambda pair:str(pair[0].get('published_at') or pair[0].get('created_at') or '')),None
    return None,sorted({a['name'] for r in published for a in r.get('assets',[])})[:12]


def _published(release):
    return str(release.get('published_at') or release.get('created_at') or '')


def _build_number(value):
    """The numeric bNNNN build of a llama.cpp tag/version, or None for a semver-only tag."""
    match=re.search(r'(?<![A-Za-z0-9])b(\d+)(?![0-9])',str(value or ''),re.I)
    return int(match.group(1)) if match else None


def _release_available(release,current,current_build):
    """Never offer an older llama.cpp build as an update (stable may point to an older bNNNN)."""
    tag=str(release.get('tag') or '')
    if not tag:return False
    candidate=_build_number(release.get('build_tag') or tag)
    installed=_build_number(current_build or current)
    if candidate is not None and installed is not None:return candidate>installed
    return tag.lstrip('v')!=str(current).lstrip('v')


def _current_version(key,builds,installed):
    item=installed.get(key,{}) if isinstance(installed,dict) else {}
    installed_ok=bool(item.get('executable')) and Path(item['executable']).is_file()
    inst_tag=str(item.get('tag') or '') if installed_ok else ''
    mapped={'llama-cpu':'cpu','llama-cuda':'cuda','llama-vulkan':'vulkan'}.get(key,key)
    info=(builds or {}).get(mapped,{}) if isinstance(builds,dict) else {}
    fallback=(builds or {}).get(key,{}) if isinstance(builds,dict) else {}
    current=inst_tag or info.get('build') or info.get('version') or fallback.get('version') or ''
    current_build=(item.get('build') if installed_ok else '') or info.get('build') or current
    return str(current),str(current_build)


def _github_request(url):
    import app_updates
    return urllib.request.Request(url,headers={'User-Agent':'V-Agent/'+app_updates.VERSION,
                                               'Accept':'application/vnd.github+json','Accept-Encoding':'identity'})


def _github_json(url,timeout=15):
    with urllib.request.urlopen(_github_request(url),timeout=timeout) as response:
        return json.load(response)


def _github_text(url,timeout=15):
    with urllib.request.urlopen(_github_request(url),timeout=timeout) as response:
        raw=response.read()
    return raw.decode('utf-8','replace') if isinstance(raw,(bytes,bytearray)) else str(raw)


def _llama_stable_info(repo,releases):
    """(stable release, release holding its binaries, build tag, error) for llama.cpp.

    Versioned stable releases (v1.2.0) publish only nightly-tag.txt pointing at the bNNNN
    experimental build that was promoted. Newer repos may carry the Windows assets directly.
    """
    stable=None
    try:
        latest=_github_json('https://api.github.com/repos/'+repo+'/releases/latest')
        if isinstance(latest,dict) and latest.get('tag_name') and not latest.get('draft') and not latest.get('prerelease'):
            stable=latest
    except Exception:
        stable=None
    if stable is None:
        candidates=[r for r in releases if not r.get('draft') and not r.get('prerelease') and r.get('tag_name')]
        if candidates:stable=max(candidates,key=_published)
    if not stable:
        return None,None,'','No hay una versión estable publicada de llama.cpp.'
    assets=stable.get('assets') or []
    pointer=next((a for a in assets if str(a.get('name') or '').lower()=='nightly-tag.txt'),None)
    build_tag=str(stable.get('tag_name') or '')
    target=stable
    if pointer:
        try:
            raw=_github_text(pointer.get('browser_download_url') or '')
            build_tag=next((line.strip() for line in raw.splitlines() if line.strip()),'')
        except Exception as error:
            return stable,None,'',app_updates_message(error) or 'No se pudo leer la compilación de la versión estable.'
        if not re.fullmatch(r'b\d+',build_tag):
            return stable,None,'','La versión estable de llama.cpp no indica una compilación válida.'
        target=next((r for r in releases if r.get('tag_name')==build_tag),None)
        if target is None:
            try:target=_github_json('https://api.github.com/repos/'+repo+'/releases/tags/'+build_tag)
            except Exception as error:
                return stable,None,build_tag,app_updates_message(error) or 'No se pudo consultar la compilación estable de llama.cpp.'
        if not isinstance(target,dict) or not target.get('assets'):
            return stable,None,build_tag,'La compilación estable de llama.cpp no tiene archivos publicados.'
    return stable,target,build_tag,''


def app_updates_message(error):
    try:
        import app_updates
        return app_updates.friendly_network_error(error) or str(error)
    except Exception:
        return str(error)

def active_installations():
    try:data=json.loads((DATA_ROOT/'engine-updates/active.json').read_text(encoding='utf8'))
    except (OSError,ValueError):return {}
    if not isinstance(data,dict):return {}
    return {key:item for key,item in data.items() if isinstance(key,str) and isinstance(item,dict)}

def executable(key,fallback):
    item=active_installations().get(key,{})
    path=Path(item.get('executable') or fallback)
    return path if path.is_file() else Path(fallback)

def extract_zip(archive,target):
    """Extract after checking every path; returns the files written (relative, for reuse later)."""
    with zipfile.ZipFile(archive) as z:
        if sum(i.file_size for i in z.infolist())>5*2**30:raise ValueError('Archive is too large.')
        for item in z.infolist():
            name=PurePosixPath(item.filename.replace('\\','/'))
            if name.is_absolute() or '..' in name.parts or ':' in str(name) or (item.external_attr>>16)&0o170000==0o120000:raise ValueError('Unsafe archive path.')
        z.extractall(target)
        return [item.filename.replace('\\','/') for item in z.infolist() if not item.is_dir()]


def _link_or_copy(source,target):
    """Same disk: a hard link costs no space and survives deleting the old version."""
    target.parent.mkdir(parents=True,exist_ok=True)
    try:os.link(source,target)
    except OSError:shutil.copy2(source,target)


def _remove_tree(folder, attempts=6):
    """Delete an old engine folder. Right after an install, Windows Defender (or the search indexer) often
    keeps the new .exe/.dll open for a moment and rmtree fails with "access denied": that left an old
    version on disk until the next start (seen in GitHub's Windows runners). A few short retries, read-only
    attributes cleared; a folder still in use by a running engine stays and goes on a later start."""
    import stat

    def writable(function, path, _):
        try:
            os.chmod(path, stat.S_IWRITE)
            function(path)
        except OSError:
            pass
    for attempt in range(attempts):
        try:
            shutil.rmtree(folder, onexc=writable)
        except OSError:
            pass
        if not Path(folder).exists():
            return True
        time.sleep(0.15 * (attempt + 1))
    return False


def _version_folder(record):
    """engine-updates/<key>/<tag-time>/ of an installed record (its executable is under bin/)."""
    try:
        exe=Path(record['executable'])
        for parent in exe.parents:
            if parent.name=='bin':return parent.parent
    except (KeyError,TypeError):pass
    return None

class Updates:
    def __init__(self,builds,on_change=None,include_experimental=None):
        self.root=DATA_ROOT/'engine-updates';self.root.mkdir(parents=True,exist_ok=True)
        self.builds=builds;self.on_change=on_change;self.lock=threading.RLock();self.busy=False;self.installing=False;self.progress=None
        self.include_experimental=include_experimental
        try:
            self.state=json.loads((self.root/'status.json').read_text(encoding='utf8'))
            if not isinstance(self.state,dict) or not isinstance(self.state.get('releases',{}),dict):raise ValueError('Invalid update cache.')
        except (OSError,ValueError):self.state={'checked_at':0,'releases':{},'deferred_until':0}
        if self.state.get('error'):
            self.state['last_error']=self.state.pop('error')
        if not self.state.get('busy') and str(self.state.get('operation') or '').startswith(('Descargando','Comprobando')):
            self.state['operation']=''
        # Low priority and off the startup path: deleting gigabytes must not delay the first reply.
        threading.Thread(target=self.prune,name='engine-prune',daemon=True).start()
    def _notify_change(self,key):
        if callable(self.on_change):
            try:self.on_change(key)
            except Exception:pass
    def prune(self,only=None):
        """Keep, per engine, only the active version (a new one is tested before it replaces it).

        Earlier versions kept every update (llama.cpp CUDA: ~1.9 GB, published almost daily), then the
        active one plus the one before it, with the downloaded .zip files beside them. A folder still in
        use by a running engine cannot be deleted on Windows: it is skipped and removed on a later start.
        """
        with self.lock:
            if self.installing:return
            if self.state.pop('previous',None) is not None:self.save()  # no second copy any more
        for key in ([only] if only else FEEDS):
            base=self.root/key
            if not base.is_dir():continue
            try:folders=[folder for folder in base.iterdir() if folder.is_dir()]
            except OSError:continue
            for folder in folders:
                # An install can finish while this background prune is running. Re-read the active
                # record and the installing flag for every folder, so a newly active version is never
                # deleted with the old ones (nor one whose download is still in progress).
                with self.lock:
                    if self.installing:return
                    active=active_installations()
                    active_folder=_version_folder(active.get(key))
                    keep=set()
                    if active_folder:
                        try:keep.add(os.path.normcase(str(active_folder.resolve())))
                        except OSError:keep.add(os.path.normcase(str(active_folder)))
                try:norm=os.path.normcase(str(folder.resolve()))
                except OSError:norm=os.path.normcase(str(folder))
                if norm in keep:
                    try:
                        for archive in folder.iterdir():
                            if archive.is_file():
                                try:archive.unlink()
                                except OSError:pass
                    except OSError:pass
                else:_remove_tree(folder)
    def snapshot(self):
        with self.lock:return {**self.state,'busy':self.busy,'installing':self.installing,'installed':active_installations(),'progress':dict(self.progress) if self.progress else None}
    def _experimental_enabled(self):
        value=self.include_experimental
        try:
            if callable(value):value=value()
        except Exception:
            value=False
        return value is True

    def _llama_candidate(self,key,release,asset,dependencies,current,current_build,*,channel,stable=None,build_tag=''):
        stable=stable or release
        return {'tag':str(stable.get('tag_name') or '') if channel=='stable' else str(release.get('tag_name') or ''),
                'build_tag':str(build_tag or release.get('tag_name') or ''),
                'development':bool(release.get('prerelease')),
                'channel':channel,'current':current,
                'available':_release_available({'tag':str(stable.get('tag_name') or '') if channel=='stable' else str(release.get('tag_name') or ''),
                                                'build_tag':str(build_tag or release.get('tag_name') or '')},current,current_build),
                'notes':str(stable.get('body') or '')[:100000],
                'url':stable.get('html_url') or release.get('html_url') or '',
                'repository':FEEDS[key][0],'asset':asset,'dependencies':dependencies}

    def _channel_error(self,key,channel,message):
        return {'available':False,'repository':FEEDS[key][0],'channel':channel,'error':message}

    def _apply_llama_channel(self,key,channels,current,current_build,experimental):
        selected=channels.get('experimental' if experimental else 'stable')
        if not selected:
            selected=self._channel_error(key,'experimental' if experimental else 'stable',
                                         'No hay una versión experimental publicada de llama.cpp.' if experimental else 'No hay una versión estable publicada de llama.cpp.')
        result=dict(selected)
        result['current']=current
        if result.get('asset'):
            result['available']=_release_available(result,current,current_build)
        else:
            result['available']=False
        return result

    def refresh_channel(self,include_experimental=None):
        """Apply the experimental preference to cached llama.cpp channels without another network check."""
        experimental=self._experimental_enabled() if include_experimental is None else include_experimental is True
        with self.lock:
            channels=self.state.get('channels') or {}
            releases=dict(self.state.get('releases') or {})
            builds=self.builds();installed=active_installations()
            changed=False
            for key in LLAMA_FEEDS:
                candidates=channels.get(key)
                if not isinstance(candidates,dict):continue
                current,current_build=_current_version(key,builds,installed)
                releases[key]=self._apply_llama_channel(key,candidates,current,current_build,experimental)
                changed=True
            if changed:
                self.state['releases']=releases;self.state['llama_experimental']=experimental
                self.save()
            return self.snapshot()
    def save(self):atomic_json(self.root/'status.json',self.state)
    def check(self,force=False,max_age=30*60):
        """Look for new engine builds. force: the user asked (also clears "remind me later"); max_age: how old
        the last look may be before looking again (0 at start-up: every engine is looked for each time V-Agent
        opens, so a new PolyStrata shows without searching by hand; then every 30 minutes)."""
        with self.lock:
            if force:
                self.state['deferred_until']=0
                self.save()
            if self.busy or not force and time.time()-self.state.get('checked_at',0)<max_age:return self.snapshot()
            self.busy=True
        def work():
            try:
                repos={};releases={};channels={};builds=self.builds();installed=active_installations()
                experimental=self._experimental_enabled();llama_stable={}
                for key,(repo,_pattern,exe) in FEEDS.items():
                    try:
                        if repo not in repos:
                            repos[repo]=_github_json('https://api.github.com/repos/'+repo+'/releases?per_page=100')
                        listing=repos[repo]
                        current,current_build=_current_version(key,builds,installed)
                        if key in LLAMA_FEEDS:
                            exp_candidate,exp_names=_pick_asset(key,listing,prerelease_only=True)
                            if exp_candidate:
                                exp_release,exp_asset=exp_candidate
                                exp_deps=[a for a in exp_release.get('assets',[]) if key=='llama-cuda' and a['name'].lower().startswith('cudart') and a['name'].lower().endswith('.zip')]
                                exp_info=self._llama_candidate(key,exp_release,exp_asset,exp_deps,current,current_build,channel='experimental')
                            else:
                                exp_info=self._channel_error(key,'experimental','No hay una versión experimental de llama.cpp con el precompilado esperado.')
                                exp_info['assets']=exp_names
                            if repo not in llama_stable:
                                llama_stable[repo]=_llama_stable_info(repo,listing)
                            stable,target,build_tag,stable_error=llama_stable[repo]
                            stable_info=None
                            if stable and target:
                                stable_candidate,stable_names=_pick_asset(key,[target],include_prerelease=True)
                                if stable_candidate:
                                    stable_release,stable_asset=stable_candidate
                                    stable_deps=[a for a in target.get('assets',[]) if key=='llama-cuda' and a['name'].lower().startswith('cudart') and a['name'].lower().endswith('.zip')]
                                    stable_info=self._llama_candidate(key,stable_release,stable_asset,stable_deps,current,current_build,channel='stable',stable=stable,build_tag=build_tag)
                                else:
                                    stable_info=self._channel_error(key,'stable','La compilación estable de llama.cpp no trae el precompilado esperado.')
                                    stable_info['assets']=stable_names
                            else:
                                stable_info=self._channel_error(key,'stable',stable_error or 'No hay una versión estable publicada de llama.cpp.')
                            channels[key]={'stable':stable_info,'experimental':exp_info}
                            releases[key]=self._apply_llama_channel(key,channels[key],current,current_build,experimental)
                            continue
                        # The newest compatible build by publication date, straight to it (no stepping through
                        # the ones in between); GitHub's list order is by creation, not publication.
                        candidate,names=_pick_asset(key,listing)
                        if candidate is None:
                            # Not "nothing published": what the releases do carry goes with it, so a renamed asset
                            # is visible instead of a bare refusal.
                            releases[key]={'available':False,'repository':repo,'assets':names,
                                           'message':'No hay un precompilado de este motor con el nombre que V-Agent conoce.'}
                            continue
                        release,asset=candidate;tag=release['tag_name']
                        releases[key]={'tag':tag,'development':bool(release.get('prerelease')),'channel':'stable','current':current,'available':tag.lstrip('v')!=str(current).lstrip('v'),'notes':str(release.get('body') or '')[:100000],'url':release['html_url'],'repository':repo,'asset':asset,'dependencies':[]}
                    except Exception as error:
                        import app_updates
                        known=dict((self.state.get('releases') or {}).get(key) or {})
                        known.update(available=bool(known.get('available')),error=app_updates.friendly_network_error(error) or str(error),repository=repo)
                        releases[key]=known
                try:
                    import maya_engine
                    maya_info=builds.get('maya',{}) if isinstance(builds,dict) else {}
                    maya_ver=str(maya_info.get('build') or maya_info.get('version') or '')
                    releases['maya']=maya_engine.check_latest_release(maya_ver)
                except Exception as error:
                    releases['maya']={'available':False,'source_only':True,'error':str(error),'repository':'mw00/project-maya'}
                with self.lock:self.state.update(releases=releases,channels=channels,llama_experimental=experimental,checked_at=time.time());self.save()
            finally:
                with self.lock:self.busy=False;self.installing=False
        threading.Thread(target=work,daemon=True).start();return self.snapshot()
    def defer(self):
        with self.lock:self.state['deferred_until']=time.time()+86400;self.save();return self.snapshot()
    def rollback(self,key):
        with self.lock:
            if self.busy or key not in self.state.get('previous',{}):raise ValueError('No hay una versión anterior disponible.')
            previous=self.state['previous'].get(key)
            if previous and (not previous.get('executable') or not Path(previous['executable']).is_file()):
                self.state['previous'].pop(key,None);self.save()
                raise ValueError('La versión anterior ya no existe en disco.')
            active=active_installations();previous=self.state['previous'].pop(key)
            if active.get(key):self.state['previous'][key]=active[key]
            if previous:active[key]=previous
            else:active.pop(key,None)
            atomic_json(self.root/'active.json',active)
            release=self.state.get('releases',{}).get(key,{})
            mapped={'llama-cpu':'cpu','llama-cuda':'cuda','llama-vulkan':'vulkan'}.get(key,key);build=self.builds().get(mapped,{})
            current=previous.get('tag') if previous else build.get('build') or build.get('version','')
            current_build=(previous.get('build') if previous else '') or build.get('build') or current
            release.update(current=current,available=_release_available(release,current,current_build))
            self.state['operation']='Restaurado: '+key;self.save()
            snap=self.snapshot()
        self._notify_change(key)
        return snap
    def uninstall(self,key):
        if key=='maya':
            with self.lock:
                if self.busy:raise ValueError('Hay otra operación en curso.')
                import maya_engine
                maya_build=(self.builds() or {}).get('maya',{})
                maya_engine.uninstall_installation(maya_build.get('root'))
                rel=self.state.get('releases',{}).get('maya',{})
                if rel:
                    rel.update(current='',available=False)
                    rel.pop('error',None)
                self.progress=None;self.state.pop('error',None);self.state['operation']='Project Maya desvinculado.';self.save();return self.snapshot()
        if key not in FEEDS:raise ValueError('Unknown engine.')
        with self.lock:
            if self.busy:raise ValueError('Hay otra operación en curso.')
            folder=self.root/key;active=active_installations()
            if not folder.exists() and key not in active and key not in self.state.get('previous',{}):
                raise ValueError('Ese motor no está instalado.')
            if folder.exists():
                for attempt in range(2):
                    try:shutil.rmtree(folder);break
                    except PermissionError:
                        if attempt:raise ValueError('No se pudo eliminar el motor porque sigue en uso.')
                        time.sleep(0.35)
                    except OSError as error:
                        raise ValueError('No se pudo eliminar el motor porque sigue en uso: '+str(error))
            active.pop(key,None);atomic_json(self.root/'active.json',active)
            self.state.setdefault('previous',{}).pop(key,None)
            release=self.state.get('releases',{}).get(key,{})
            mapped={'llama-cpu':'cpu','llama-cuda':'cuda','llama-vulkan':'vulkan'}.get(key,key);build=self.builds().get(mapped,{})
            current=build.get('build') or build.get('version','')
            if release:
                release.update(current=current,available=bool(release.get('asset') and _release_available(release,current,current)))
                release.pop('error',None)
            self.progress=None;self.state.pop('error',None);self.state['operation']='Eliminado: '+key;self.save()
            snap=self.snapshot()
        self._notify_change(key)
        return snap
    def install(self,key,before_start=None):
        if key not in FEEDS:raise ValueError('Unknown engine.')
        # A release check (not an install) may still be finishing other feeds: wait for it instead
        # of failing, so "Download and install" right after "check" just works.
        deadline=time.time()+45
        while time.time()<deadline:
            with self.lock:
                if not self.busy or self.installing:break
            time.sleep(.25)
        with self.lock:
            release=self.state.get('releases',{}).get(key,{})
        if not release.get('asset'):
            # No release information yet (just after a start, or an earlier check failed): look it up now
            # and go on, instead of "check the official versions first" after the user pressed Update.
            self.check(force=True)
            deadline=time.time()+90
            while time.time()<deadline:
                with self.lock:
                    if not self.busy:break
                time.sleep(.25)
        with self.lock:
            if self.busy:raise ValueError('Hay otra operación en curso.')
            release=self.state.get('releases',{}).get(key,{})
            if not release.get('asset'):
                raise ValueError(str(release.get('error') or '') or 'No se encontró una versión publicada de este motor. Vuelve a intentarlo en unos minutos.')
            self.progress={'engine':key,'received':0,'total':sum(a.get('size',0) for a in [release['asset'],*release.get('dependencies',[])]),'phase':'download'};self.busy=True;self.installing=True;self.state['operation']='Descargando '+key;self.state.pop('error',None)
        def work():
            try:
                if callable(before_start):before_start()
                tag=re.sub(r'[^a-zA-Z0-9_.-]','_',release['tag']);folder=self.root/key/(tag+'-'+str(time.time_ns()));folder.mkdir(parents=True)
                work_folder[0]=folder
                files=[]
                old=active_installations().get(key) or {}
                old_bin=(_version_folder(old) or Path('/nonexistent'))/'bin'
                reusable={item['upstream_digest']:item for item in old.get('files',[]) if item.get('upstream_digest') and item.get('extracted')}
                for asset in [release['asset'],*release.get('dependencies',[])]:
                    same=reusable.get(asset.get('digest') or '')
                    if same and all((old_bin/name).is_file() for name in same['extracted']):
                        # cudart (373 MB) rarely changes between llama.cpp builds: link it instead of downloading.
                        with self.lock:self.progress['phase']='link'
                        for name in same['extracted']:
                            dest=folder/'bin'/name
                            if not dest.exists():_link_or_copy(old_bin/name,dest)
                        files.append(same)
                        with self.lock:self.progress['received']+=asset.get('size',0)
                        continue
                    url=asset['browser_download_url'];parts=urllib.parse.urlsplit(url)
                    if parts.scheme!='https' or parts.hostname!='github.com' or not parts.path.startswith('/'+FEEDS[key][0]+'/releases/download/'):raise ValueError('Release URL is not official.')
                    with self.lock:self.progress['phase']='download'
                    path=folder/Path(asset['name']).name;digest=hashlib.sha256();size=0
                    import app_updates
                    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'V-Agent/'+app_updates.VERSION,'Accept-Encoding':'identity'}),timeout=60) as response,path.open('wb') as output:
                        while chunk:=response.read(128*1024):
                            size+=len(chunk)
                            if size>2*2**30:raise ValueError('Download is too large.')
                            output.write(chunk);digest.update(chunk)
                            with self.lock:self.progress['received']+=len(chunk)
                    if size!=asset['size']:raise ValueError('Incomplete engine download.')
                    expected=asset.get('digest')
                    if expected and expected!='sha256:'+digest.hexdigest():raise ValueError('Engine checksum mismatch.')
                    with self.lock:self.progress['phase']='extract'
                    if path.suffix=='.zip':extracted=extract_zip(path,folder/'bin')
                    else:(folder/'bin').mkdir(exist_ok=True);extracted=[FEEDS[key][2]];shutil.copy2(path,folder/'bin'/FEEDS[key][2])
                    try:path.unlink()  # The archive is not needed once extracted.
                    except OSError:pass  # a temporary scanner lock must not discard a good update; prune removes it later
                    files.append({'name':asset['name'],'sha256':digest.hexdigest(),'upstream_digest':expected,'extracted':extracted})
                with self.lock:self.progress['phase']='verify'
                found=list((folder/'bin').rglob(FEEDS[key][2]))
                if not found:
                    # A build that renamed its executable: one .exe in the package is it; several are not guessed.
                    exes=sorted(p for p in (folder/'bin').rglob('*.exe'))
                    if len(exes)==1:found=exes
                if len(found)!=1:
                    names=', '.join(sorted(p.name for p in (folder/'bin').rglob('*.exe'))[:8]) or 'ninguno'
                    raise ValueError('El precompilado no trae un único ejecutable. Los que trae: '+names+'.')
                exe=found[0]
                verify_env={**os.environ,'PATH':str(exe.parent)+os.pathsep+os.environ.get('PATH','')}
                result=None
                for attempt in range(2):
                    try:
                        result=subprocess.run([str(exe),'--help' if key=='strata' else '--version'],cwd=str(exe.parent),env=verify_env,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=90,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                        break
                    except (subprocess.TimeoutExpired,PermissionError,OSError) as error:
                        is_transient=isinstance(error,(subprocess.TimeoutExpired,PermissionError)) or getattr(error,'winerror',None) in (5,32,1450)
                        if attempt==0 and is_transient:
                            time.sleep(1.5);continue
                        if isinstance(error,(subprocess.TimeoutExpired,PermissionError)) or getattr(error,'winerror',None) in (5,32,1450):
                            raise ValueError('El precompilado tardó demasiado o quedó bloqueado al comprobarse; se conserva el motor anterior.') from error
                        raise
                if result is None:
                    raise ValueError('El precompilado tardó demasiado o quedó bloqueado al comprobarse; se conserva el motor anterior.')
                if key=='strata':
                    text=(result.stdout or '')+(result.stderr or '')
                    if 'usage:' not in text.lower():raise ValueError('El precompilado no puede iniciarse; se conserva el motor anterior.')
                elif result.returncode:
                    detail=(result.stderr or result.stdout or '').strip().splitlines()
                    suffix=(' ('+detail[-1][:180]+')') if detail else f' (código {result.returncode})'
                    raise ValueError('El precompilado no puede iniciarse; se conserva el motor anterior.'+suffix)
                record={'tag':release['tag'],'build':release.get('build_tag') or release['tag'],
                        'executable':str(exe),'repository':FEEDS[key][0],'files':files}
                with self.lock:
                    active=active_installations();active[key]=record;atomic_json(self.root/'active.json',active)
                    entry=self.state.setdefault('releases',{}).setdefault(key,{})
                    entry['current']=release['tag'];entry['available']=False;entry.pop('error',None)
                    if self.progress:self.progress['phase']='complete'
                    self.state.pop('error',None);self.state['operation']='Actualizado: '+key;self.save()
                work_folder[0]=None
                self._notify_change(key)
            except Exception as error:
                import app_updates
                with self.lock:
                    if self.progress:self.progress['phase']='error'
                    self.state['error']=app_updates.friendly_network_error(error) or str(error);self.state['operation']='';self.save()
            finally:
                if work_folder[0]:shutil.rmtree(work_folder[0],ignore_errors=True)  # A failed download is gigabytes of nothing.
                with self.lock:self.busy=False;self.installing=False
            self.prune(key)
        work_folder=[None]
        threading.Thread(target=work,daemon=True).start();return self.snapshot()
