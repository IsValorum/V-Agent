"""Hugging Face model browser: search GGUF repositories, show their card and download a quant.

Everything goes through huggingface.co (API, README, files); downloads are verified against the
SHA-256 that the Hub publishes for each LFS file before the model is added to V-Agent. A token
from the user's own `hf auth login` is used only for gated repositories and is never sent to any
other host (the CDN redirect is followed without it).
"""
import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

import app_updates
from runtime_paths import DATA_ROOT

HUB = 'https://huggingface.co'
USER_AGENT = 'V-Agent/' + app_updates.VERSION
SETTINGS = DATA_ROOT / 'hub.json'
REPO = re.compile(r'^[A-Za-z0-9][\w.-]{0,95}/[\w.-]{1,96}$')
SPLIT = re.compile(r'^(?P<base>.+)-(?P<part>\d{5})-of-(?P<total>\d{5})\.gguf$', re.I)
QUANT = re.compile(r'(IQ\d_[A-Z]+|Q\d_K_[SML]|Q\d_K|Q\d_\d|Q\d_[A-Z0-9]+|BF16|F16|F32|MXFP4|TQ\d_\d|UD-[A-Z0-9_]+)', re.I)
SORTS = {'downloads': 'downloads', 'likes': 'likes', 'trending': 'trendingScore', 'updated': 'lastModified'}


def _token():
    try:
        from huggingface_hub import get_token
        return get_token()
    except Exception:
        return None


class _NoAuthRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects but never carry the Hub token to another host (e.g. the file CDN)."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).hostname != urllib.parse.urlsplit(req.full_url).hostname:
            new.headers.pop('Authorization', None)
            new.unredirected_hdrs.pop('Authorization', None)
        return new


_OPENER = urllib.request.build_opener(_NoAuthRedirect)
_HTTP_LOCAL = threading.local()
_CACHE_LOCK = threading.Lock()
_DETAILS_CACHE = OrderedDict()  # repo -> (expires_at, data)
_DETAILS_TTL_S = 300.0
_DETAILS_MAX = 48


def _session():
    sess = getattr(_HTTP_LOCAL, 'session', None)
    if sess is None:
        sess = requests.Session()
        sess.headers.update({'User-Agent': USER_AGENT, 'Accept-Encoding': 'gzip, deflate'})
        adapter = requests.adapters.HTTPAdapter(pool_connections=8, pool_maxsize=16)
        sess.mount('https://', adapter)
        sess.mount('http://', adapter)
        _HTTP_LOCAL.session = sess
    return sess


def _request(url, limit=None, auth=False, timeout=20):
    headers = {'Accept': 'application/json'}
    token = _token() if auth else None
    if token:
        headers['Authorization'] = 'Bearer ' + token
    try:
        with _session().get(url, headers=headers, timeout=(min(5, timeout), timeout), stream=True) as response:
            response.raise_for_status()
            if not limit:
                return response.content
            chunks, total = [], 0
            for chunk in response.iter_content(65536):
                total += len(chunk)
                if total > limit:
                    raise ValueError('Respuesta demasiado grande.')
                chunks.append(chunk)
            return b''.join(chunks)
    except requests.HTTPError as err:
        resp = err.response
        code = resp.status_code if resp is not None else 500
        raise urllib.error.HTTPError(url, code, str(err), resp.headers if resp is not None else None, None) from None
    except requests.RequestException as err:
        raise OSError(str(err)) from None


_REAL_REQUEST = _request


def _repo(value):
    value = str(value or '').strip()
    if not REPO.fullmatch(value) or '..' in value:
        raise ValueError('Repositorio no válido.')
    return value


def _file(value, suffixes=('.gguf',)):
    value = str(value or '').strip().replace('\\', '/')
    parts = value.split('/')
    if not value.lower().endswith(suffixes) or any(p in ('', '.', '..') for p in parts) or len(value) > 300:
        raise ValueError('Archivo no válido.')
    return value


def _part_relpath(part):
    """Where a part is written inside the download folder: subfolders are kept, nothing may leave the folder."""
    value = str(part.get('save_as') or part['name']).replace('\\', '/')
    segments = value.split('/')
    if not value or value.startswith('/') or any(segment in ('', '.', '..') or ':' in segment for segment in segments):
        raise ValueError('Archivo no válido.')
    return Path(value)


def _part_matches(path, part, cancelled=None):
    """A finished file has the published size and, when known, its SHA-256.

    Hashing a multi-GB file for every browser query would make the model list crawl, so this is
    used at download time; `cancelled` lets a long verification be interrupted.
    """
    try:
        if not path.is_file():
            return False
        size = part.get('size') or 0
        if not size or path.stat().st_size != size:
            return False
        expected = str(part.get('sha256') or '').strip().lower()
        if not expected:
            return True
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            while chunk := stream.read(2**22):
                if cancelled and cancelled():
                    raise ValueError('Descarga cancelada.')
                digest.update(chunk)
        return digest.hexdigest() == expected
    except OSError:
        return False


# Files allowed for direct repo downloads from Hugging Face (never Windows executables/scripts).
ALT_SUFFIXES = ('.gguf', '.gguf_file')
REPO_DOWNLOAD_SUFFIXES = ('.gguf', '.gguf_file', '.safetensors', '.json', '.jinja', '.md', '.txt', '.tsv', '.py', '.yaml', '.yml')
_DRAFT_RE = re.compile(r'(?:^|[-_./])(mtp|dflash2?|dspark|eagle3?|draft|assistant)(?:[-_.]|$)', re.I)
_NGRAM_RE = re.compile(r'(?:^|[-_./])(ngram|ple)(?:[-_.]|$)', re.I)


def mark_local(info, target_dir, found=None):
    """Mark files/parts already downloaded inside `target_dir` with `present=True`."""
    target = Path(target_dir)
    for group in info.get('files', []):
        for part in group.get('parts', []):
            try:
                rel = _part_relpath(part)
                here_rel = target / rel
                here_base = target / rel.name
                part['present'] = any(
                    bool(part['size']) and p.is_file() and p.stat().st_size == part['size']
                    for p in (here_rel, here_base)
                )
            except (OSError, ValueError):
                part['present'] = False
    for entry in info.get('tree', []):
        try:
            rel = _part_relpath({'name': entry['path']})
            here_rel = target / rel
            here_base = target / rel.name
            entry['present'] = any(
                bool(entry['size']) and p.is_file() and p.stat().st_size == entry['size']
                for p in (here_rel, here_base)
            )
        except (OSError, ValueError):
            entry['present'] = False
    return info


KINDS = {'text': 'text-generation', 'vision': 'image-text-to-text'}


def search(query='', sort='downloads', kind='all', limit=40):
    params = {'filter': 'gguf', 'sort': SORTS.get(sort, 'downloads'), 'direction': '-1', 'limit': str(max(1, min(int(limit), 100)))}
    if kind in KINDS:
        params['pipeline_tag'] = KINDS[kind]
    if query.strip():
        params['search'] = query.strip()[:120]
    data = json.loads(_request(HUB + '/api/models?' + urllib.parse.urlencode(params), 4 * 2**20))
    return [{'id': item.get('id') or item.get('modelId'), 'downloads': item.get('downloads', 0), 'likes': item.get('likes', 0),
             'updated': item.get('lastModified') or item.get('createdAt'), 'pipeline': item.get('pipeline_tag'),
             'tags': [t for t in item.get('tags', []) if ':' not in t][:8]} for item in data if item.get('id') or item.get('modelId')]


def _quant(name):
    match = QUANT.search(Path(name).stem)
    return match.group(1).upper() if match else ''


def details(repo):
    repo = _repo(repo)
    live_http = _request is _REAL_REQUEST
    if live_http:
        now = time.monotonic()
        with _CACHE_LOCK:
            cached = _DETAILS_CACHE.get(repo)
            if cached and cached[0] > now:
                _DETAILS_CACHE.move_to_end(repo)
                return json.loads(json.dumps(cached[1]))
            elif cached:
                _DETAILS_CACHE.pop(repo, None)
        # Fetch model metadata + README.md in parallel over keep-alive gzipped connections.
        def _fetch_readme():
            try:
                return _request(HUB + '/' + repo + '/resolve/main/README.md', 512 * 1024, auth=True, timeout=12).decode('utf-8', 'replace')
            except (OSError, ValueError):
                return ''
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_info = pool.submit(_request, HUB + '/api/models/' + repo + '?blobs=true', 8 * 2**20, True, 18)
            f_readme = pool.submit(_fetch_readme)
            info = json.loads(f_info.result())
            prefetched_readme = f_readme.result()
    else:
        info = json.loads(_request(HUB + '/api/models/' + repo + '?blobs=true', 8 * 2**20, auth=True))
        prefetched_readme = None
    files, groups, tree = [], {}, []
    for sibling in info.get('siblings', []):
        name = (sibling.get('rfilename') or '').replace('\\', '/').strip('/')
        if not name:
            continue
        base = name.rsplit('/', 1)[-1]
        if base.startswith('.'):
            continue
        folder = name.rsplit('/', 1)[0] if '/' in name else ''
        low = name.lower()
        low_name = base.lower()
        lfs = sibling.get('lfs') or {}
        size = sibling.get('size') or lfs.get('size') or 0
        sha256 = lfs.get('sha256')
        split = SPLIT.match(base) if low.endswith('.gguf') else None
        is_mmproj = 'mmproj' in low_name and low.endswith('.gguf')
        is_draft = bool(_DRAFT_RE.search(low_name)) and not is_mmproj and low.endswith('.gguf')
        is_ngram = (low.endswith('.gguf_file') or (bool(_NGRAM_RE.search(low)) and low.endswith(ALT_SUFFIXES))) and not is_mmproj and not is_draft
        if is_mmproj:
            kind = 'mmproj'
        elif is_draft:
            kind = 'draft'
        elif is_ngram:
            kind = 'ngram'
        elif split:
            kind = 'shard'
        elif low.endswith('.gguf'):
            kind = 'main'
        else:
            kind = 'other'
        split_key = ((folder + '/' if folder else '') + split['base']) if split else ''
        quant = _quant(split['base'] if split else base)
        tree.append({
            'path': name,
            'folder': folder,
            'name': base,
            'size': size,
            'sha256': sha256,
            'kind': kind,
            'quant': quant,
            'split_key': split_key,
            'part': int(split['part']) if split else None,
            'total': int(split['total']) if split else None,
            'downloadable': low.endswith(REPO_DOWNLOAD_SUFFIXES),
            'present': False,
        })
        if not low.endswith('.gguf'):
            continue
        key = split_key or name
        group = groups.get(key)
        if group is None:
            group = groups[key] = {
                'name': name,
                'folder': folder,
                'size': 0,
                'parts': [],
                'quant': quant,
                'mmproj': is_mmproj,
                'draft': is_draft,
                'ngram': is_ngram,
                'auxiliary': is_mmproj or is_draft or is_ngram,
            }
            files.append(group)
        group['parts'].append({'name': name, 'size': size, 'sha256': sha256})
        group['size'] += size
        if split and int(split['part']) == 1:
            group['name'] = name
    for group in files:
        group['parts'].sort(key=lambda p: p['name'])
    # Main model files/groups first (smallest to largest), then draft heads, n-gram tables, vision projectors.
    files.sort(key=lambda f: (3 if f['mmproj'] else 2 if f.get('ngram') else 1 if f['draft'] else 0, f['size']))
    if prefetched_readme is not None:
        readme = prefetched_readme
    else:
        readme = ''
        if any(s.get('rfilename') == 'README.md' for s in info.get('siblings', [])):
            try:
                readme = _request(HUB + '/' + repo + '/resolve/main/README.md', 512 * 1024, auth=True).decode('utf-8', 'replace')
            except (OSError, ValueError):
                readme = ''
    card = info.get('cardData') or {}
    gguf = info.get('gguf') or {}
    result = {'id': info.get('id', repo), 'author': info.get('author') or repo.split('/')[0], 'downloads': info.get('downloads', 0),
              'downloads_all_time': info.get('downloadsAllTime'), 'likes': info.get('likes', 0), 'updated': info.get('lastModified'),
              'created': info.get('createdAt'), 'gated': bool(info.get('gated')), 'license': card.get('license'),
              'base_model': card.get('base_model'), 'pipeline': info.get('pipeline_tag'),
              'architecture': gguf.get('architecture'), 'context': gguf.get('context_length'), 'parameters': gguf.get('total'),
              'tags': [t for t in info.get('tags', []) if ':' not in t][:12], 'files': files, 'tree': tree, 'readme': readme,
              'url': HUB + '/' + repo}
    if live_http:
        with _CACHE_LOCK:
            _DETAILS_CACHE[repo] = (time.monotonic() + _DETAILS_TTL_S, json.loads(json.dumps(result)))
            _DETAILS_CACHE.move_to_end(repo)
            while len(_DETAILS_CACHE) > _DETAILS_MAX:
                _DETAILS_CACHE.popitem(last=False)
    return result


class Downloads:
    """One download at a time, resumable, verified by SHA-256, then added to V-Agent."""

    def __init__(self, register=None):
        self.lock = threading.RLock()
        self.jobs = {}
        self.queue = []
        self.worker = None
        self.register = register

    def folder(self):
        try:
            saved = json.loads(SETTINGS.read_text(encoding='utf-8')).get('folder')
        except (OSError, ValueError):
            saved = None
        return Path(saved) if saved else DATA_ROOT / 'models'

    def set_folder(self, path):
        folder = Path(str(path or '')).expanduser()
        if not folder.is_absolute():
            raise ValueError('Elige una carpeta completa.')
        folder.mkdir(parents=True, exist_ok=True)
        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        tmp = SETTINGS.with_suffix('.json.tmp')
        tmp.write_text(json.dumps({'folder': str(folder)}, ensure_ascii=False), encoding='utf-8')
        tmp.replace(SETTINGS)
        return self.snapshot()

    def snapshot(self):
        with self.lock:
            return {'folder': str(self.folder()), 'jobs': [dict(job) for job in self.jobs.values()]}

    def start(self, repo, name, swaps=None, skip=None, local=None, single=False):
        """Download one file/shard (`single=True`) or a full model/split group (`single=False`) directly from the repo."""
        repo = _repo(repo)
        name = _file(name, REPO_DOWNLOAD_SUFFIXES if single else ALT_SUFFIXES)
        info = details(repo)
        tree_item = next((item for item in info.get('tree', []) if item['path'] == name), None)
        group = next((f for f in info['files'] if f['name'] == name or any(p['name'] == name for p in f['parts'])), None)
        if single:
            if tree_item is None:
                raise ValueError('Ese archivo no está en el repositorio.')
            parts = [{'name': tree_item['path'], 'size': tree_item['size'], 'sha256': tree_item.get('sha256'),
                      'save_as': tree_item['path']}]
            chosen = []
            is_mmproj = tree_item['kind'] == 'mmproj'
            is_aux = tree_item['kind'] != 'main' and tree_item['kind'] != 'shard'
            job_name = tree_item['path']
            sibling_group = group if (group and tree_item['kind'] == 'shard') else None
            ident = hashlib.sha256((repo + '/single/' + job_name).encode()).hexdigest()[:16]
        else:
            if group is None:
                raise ValueError('Ese archivo no está en el repositorio.')
            parts = [{**part, 'save_as': part['name']} for part in group['parts']]
            chosen = []
            is_mmproj = group['mmproj']
            is_aux = group.get('auxiliary', group['mmproj'])
            job_name = group['name']
            sibling_group = None
            ident = hashlib.sha256((repo + '/' + group['name']).encode()).hexdigest()[:16]
        with self.lock:
            current = self.jobs.get(ident)
            if current and current['state'] in ('queued', 'downloading', 'verifying'):
                return self.snapshot()
            self.jobs[ident] = {'id': ident, 'repo': repo, 'name': job_name, 'parts': parts,
                                'total': sum(p['size'] for p in parts if not p.get('skip')), 'missing': [], 'files': [],
                                'swaps': chosen, 'single': bool(single),
                                'sibling_parts': [p['name'] for p in (sibling_group or {}).get('parts', [])],
                                'sibling_sizes': [p['size'] for p in (sibling_group or {}).get('parts', [])],
                                 'received': 0, 'state': 'queued', 'error': '', 'path': '', 'model': None, 'started': time.time(),
                                 'mmproj': is_mmproj, 'auxiliary': is_aux}
            self.queue=[item for item in self.queue if item != ident]
            self.queue.append(ident)
            if not self.worker or not self.worker.is_alive():
                self.worker = threading.Thread(target=self._run, daemon=True)
                self.worker.start()
        return self.snapshot()

    def cancel(self, ident):
        with self.lock:
            job = self.jobs.get(ident)
            if not job:
                raise ValueError('Descarga desconocida.')
            if job['state'] in ('queued', 'downloading', 'verifying'):
                job['state'] = 'cancelled'
            elif job['state'] in ('done', 'error', 'cancelled'):
                self.jobs.pop(ident)
            self.queue=[item for item in self.queue if item != ident]
        return self.snapshot()

    def _run(self):
        while True:
            with self.lock:
                if not self.queue:
                    if self.worker is threading.current_thread() or self.worker is None:
                        self.worker = None
                    return
                ident = self.queue.pop(0)
                job = self.jobs.get(ident)
                if not job or job['state'] == 'cancelled':
                    continue
                job['state'] = 'downloading'
            try:
                files = self._download(job)
                path = next((f for f in files if f), None)
                if path is None:
                    raise ValueError('Ninguna de las partes elegidas está disponible.')
                with self.lock:
                    if job['state'] == 'cancelled':
                        continue
                    job['path'] = str(path)
                    job['files'] = [str(f) if f else '' for f in files]
                    job['missing'] = [number for number, f in enumerate(files, 1) if not f]
                # Register when a standalone main GGUF or all shards of a split group are on disk.
                can_register = bool(self.register and not job['missing'] and not job.get('auxiliary', job['mmproj']))
                reg_path = path
                if job.get('sibling_parts'):
                    target_dir = self._target_dir(job['repo'])
                    missing_siblings = []
                    for number, (rel, sz) in enumerate(zip(job['sibling_parts'], job['sibling_sizes']), 1):
                        cand = target_dir / _part_relpath({'name': rel})
                        if not (cand.is_file() and (not sz or cand.stat().st_size == sz)):
                            missing_siblings.append(number)
                    if missing_siblings:
                        with self.lock:
                            if job['state'] != 'cancelled':
                                job['missing'] = missing_siblings
                        can_register = False
                    elif can_register:
                        reg_path = target_dir / _part_relpath({'name': job['sibling_parts'][0]})
                if can_register:
                    # Keep the lock across registration so cancel() cannot report a model as
                    # cancelled while it is being added; it either cancels first or sees it done.
                    with self.lock:
                        if job['state'] == 'cancelled':
                            continue
                        job['model'] = self.register(reg_path, job)
                        job['state'] = 'done'
                else:
                    with self.lock:
                        if job['state'] != 'cancelled':
                            job['state'] = 'done'
            except Exception as error:
                with self.lock:
                    if job['state'] != 'cancelled':
                        job['state'] = 'error'
                        job['error'] = str(error)[:300]

    def _target_dir(self, repo):
        parts = [p for p in str(repo or '').split('/') if p and p not in ('.', '..')]
        if len(parts) >= 2:
            creator, model_name = parts[0], parts[-1]
        elif len(parts) == 1:
            creator, model_name = 'local', parts[0]
        else:
            creator, model_name = 'local', 'model'
        import model_mover
        return self.folder() / model_mover._clean_segment(creator, 'local') / model_mover._clean_segment(model_name, 'model')

    def _check_space(self, job, target_dir, verified=None):
        """A download that does not fit stops at once with what it needs, not halfway with a full disk."""
        import shutil
        needed = 0
        cancelled = lambda: job.get('state') == 'cancelled'
        for index, part in enumerate(job['parts']):
            if part.get('skip') or not part['size']:
                continue
            if cancelled():
                raise ValueError('Descarga cancelada.')
            final = target_dir / _part_relpath(part)
            if _part_matches(final, part, cancelled):
                if verified is not None:
                    verified[index] = True
                continue
            if verified is not None:
                verified[index] = False
            partial = final.with_name(final.name + '.part')
            try:
                have = partial.stat().st_size if partial.is_file() else 0
            except OSError:
                have = 0
            # A partial larger than the remote file is discarded by _download and downloaded again.
            needed += part['size'] if have > part['size'] else part['size'] - have
        free = shutil.disk_usage(target_dir).free
        margin = 512 * 2**20   # room left for the system
        if needed and free < needed + margin:
            gib = lambda value: '%.1f GB' % (value / 2**30)
            # A fixed sentence the interface translates, then the drive and the two figures.
            raise ValueError('No hay espacio suficiente para esta descarga (hace falta / queda libre): libera espacio o cambia la carpeta de descargas. ' + (target_dir.anchor or str(target_dir))
                             + ' · ' + gib(needed + margin) + ' / ' + gib(free))

    def _download(self, job):
        target_dir = self._target_dir(job['repo'])
        target_dir.mkdir(parents=True, exist_ok=True)
        token = _token()
        done = 0
        files = []
        verified = {}
        self._check_space(job, target_dir, verified)
        cancelled = lambda: job.get('state') == 'cancelled'
        for index, part in enumerate(job['parts']):
            final = target_dir / _part_relpath(part)
            final.parent.mkdir(parents=True, exist_ok=True)
            if part.get('local'):
                files.append(Path(part['local']) if Path(part['local']).is_file() else None)
                continue
            if part.get('skip'):
                # Not downloaded now; a copy downloaded earlier into the same folder still counts.
                files.append(final if _part_matches(final, part, cancelled) else None)
                continue
            files.append(final)
            if verified.get(index):
                done += part['size']
                with self.lock:
                    job['received'] = done
                continue
            partial = final.with_name(final.name + '.part')
            have = partial.stat().st_size if partial.exists() else 0
            if part['size'] and have > part['size']:
                partial.unlink(missing_ok=True)
                have = 0
            digest = hashlib.sha256()
            if have:
                with partial.open('rb') as stream:
                    while chunk := stream.read(2**22):
                        with self.lock:
                            if job['state'] == 'cancelled':
                                raise ValueError('Descarga cancelada.')
                        digest.update(chunk)
            if part['size'] and have == part['size']:
                size = have
            else:
                url = HUB + '/' + job['repo'] + '/resolve/main/' + urllib.parse.quote(part['name'])
                headers = {'User-Agent': USER_AGENT}
                if token:
                    headers['Authorization'] = 'Bearer ' + token
                if have:
                    headers['Range'] = 'bytes=%d-' % have
                try:
                    response = _OPENER.open(urllib.request.Request(url, headers=headers), timeout=60)
                except urllib.error.HTTPError as error:
                    if error.code in (401, 403):
                        raise ValueError('Este modelo requiere aceptar sus condiciones en Hugging Face e iniciar sesión (hf auth login).') from None
                    if error.code == 416 and have:
                        have, digest = 0, hashlib.sha256()
                        headers.pop('Range', None)
                        response = _OPENER.open(urllib.request.Request(url, headers=headers), timeout=60)
                    else:
                        raise
                with response:
                    if have and response.status != 206:
                        have, digest = 0, hashlib.sha256()
                    with partial.open('ab' if have else 'wb') as output:
                        size = have
                        while chunk := response.read(2**20):
                            with self.lock:
                                if job['state'] == 'cancelled':
                                    raise ValueError('Descarga cancelada.')
                                job['received'] = done + size + len(chunk)
                            output.write(chunk)
                            digest.update(chunk)
                            size += len(chunk)
            if part['size'] and size != part['size']:
                raise ValueError('La descarga quedó incompleta; vuelve a intentarlo para continuarla.')
            with self.lock:
                job['state'] = 'verifying'
            if part.get('sha256') and digest.hexdigest() != part['sha256']:
                partial.unlink(missing_ok=True)
                raise ValueError('El archivo descargado no coincide con el publicado (SHA-256).')
            with self.lock:
                if job['state'] == 'cancelled':
                    raise ValueError('Descarga cancelada.')
            partial.replace(final)
            done += part['size'] or size
            with self.lock:
                if job['state'] == 'cancelled':
                    raise ValueError('Descarga cancelada.')
                job['state'] = 'downloading'
        return files
