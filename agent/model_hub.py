"""Hugging Face model browser: search GGUF repositories, show their card and download a quant.

Everything goes through huggingface.co (API, README, files); downloads are verified against the
SHA-256 that the Hub publishes for each LFS file before the model is added to V-Agent. A token
from the user's own `hf auth login` is used only for gated repositories and is never sent to any
other host (the CDN redirect is followed without it).
"""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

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


def _request(url, limit=None, auth=False, timeout=20):
    headers = {'User-Agent': USER_AGENT, 'Accept': 'application/json'}
    token = _token() if auth else None
    if token:
        headers['Authorization'] = 'Bearer ' + token
    with _OPENER.open(urllib.request.Request(url, headers=headers), timeout=timeout) as response:
        data = response.read(limit + 1 if limit else -1)
    if limit and len(data) > limit:
        raise ValueError('Respuesta demasiado grande.')
    return data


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


# A split part can be published in more than one version: Qwen4's quants, for example, put the per-layer n-gram
# table alone in part 2 and offer that table at other precisions in a folder (often as `.gguf_file`, so the Hub
# does not list it as a model).  Any loose GGUF whose header says "part k of n" is such an alternative.
ALT_SUFFIXES = ('.gguf', '.gguf_file')
HEADER_BYTES = 2**20
MAX_ALTERNATIVES = 16


def _gguf_split_header(data):
    """split.no / split.count / split.tensors.count and the first tensor's name from a GGUF's first bytes."""
    import struct
    view, pos = memoryview(data), 0

    def take(size):
        nonlocal pos
        if pos + size > len(view):
            raise EOFError
        chunk = view[pos:pos + size]
        pos += size
        return chunk

    def u32():
        return struct.unpack('<I', take(4))[0]

    def u64():
        return struct.unpack('<Q', take(8))[0]

    def text():
        return bytes(take(u64())).decode('utf-8', 'replace')

    fixed = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
    ints = {0: '<B', 1: '<b', 2: '<H', 3: '<h', 4: '<I', 5: '<i', 10: '<Q', 11: '<q'}

    def skip(kind):
        if kind in fixed:
            take(fixed[kind])
        elif kind == 8:
            take(u64())
        elif kind == 9:
            inner, count = u32(), u64()
            if inner in fixed:
                take(fixed[inner] * count)
            else:
                for _ in range(count):
                    skip(inner)
        else:
            raise ValueError('unknown GGUF value type')

    if bytes(take(4)) != b'GGUF' or u32() < 2:
        return None
    tensors, entries = u64(), u64()
    found = {}
    for _ in range(entries):
        key, kind = text(), u32()
        if key in ('split.no', 'split.count', 'split.tensors.count') and kind in ints:
            found[key] = struct.unpack(ints[kind], take(struct.calcsize(ints[kind])))[0]
        else:
            skip(kind)
    first = text() if tensors else ''
    if not found.get('split.count'):
        return None
    return {'no': int(found.get('split.no', 0)), 'count': int(found['split.count']),
            'tensors': int(found.get('split.tensors.count', 0)), 'tensor': first}


@lru_cache(maxsize=256)
def _remote_split_header(repo, name, sha256):
    """Read only the first MiB of a Hub file (a Range request) to learn whether it is a split part."""
    headers = {'User-Agent': USER_AGENT, 'Range': 'bytes=0-%d' % (HEADER_BYTES - 1)}
    token = _token()
    if token:
        headers['Authorization'] = 'Bearer ' + token
    try:
        url = HUB + '/' + repo + '/resolve/main/' + urllib.parse.quote(name)
        with _OPENER.open(urllib.request.Request(url, headers=headers), timeout=20) as response:
            data = response.read(HEADER_BYTES)
        return _gguf_split_header(data)
    except (OSError, ValueError, EOFError, urllib.error.URLError):
        return None


def _alternatives(repo, candidates, files):
    """Attach to each split model the other published versions of its parts:
    {'part', 'table', 'included', 'included_size', 'options'}."""
    items = candidates[:MAX_ALTERNATIVES]
    with ThreadPoolExecutor(max_workers=8) as pool:    # one small read per file, side by side
        headers = list(pool.map(lambda item: _remote_split_header(repo, item['name'], item.get('sha256') or ''), items))
    found = [dict(item, **header) for item, header in zip(items, headers)
             if header and 1 < header['count'] and 0 <= header['no'] < header['count']]
    for group in files:
        # Only models in two parts: one in more parts is loaded from one folder under its published names, and a
        # version kept under its own name (as every version is) could not be put together with the rest.
        if group['mmproj'] or group['draft'] or len(group['parts']) != 2:
            continue
        swaps = {}
        for alt in found:
            if alt['count'] != len(group['parts']):
                continue
            index = alt['no']
            original = group['parts'][index]
            swap = swaps.setdefault(index, {'part': index + 1, 'table': False, 'included': '', 'options': []})
            swap['table'] = swap['table'] or 'per_layer_token_embd' in alt['tensor']
            option = {'name': alt['name'], 'size': alt['size'], 'sha256': alt.get('sha256'),
                      'quant': _quant(alt['name']) or Path(alt['name']).stem}
            if alt['size'] == original['size'] and not swap['included']:
                swap['included'] = option['quant']    # the bundled part is this same version
                continue
            swap['options'].append(option)
        group['swaps'] = [swap for swap in swaps.values() if swap['options']]
        for swap in group['swaps']:
            swap['included_size'] = group['parts'][swap['part'] - 1]['size']
            swap['options'].sort(key=lambda option: option['size'])


MAX_TABLE_CHECKS = 40


def _mark_tables(repo, files):
    """Split models whose last part holds only the per-layer n-gram table (Qwen4 and any model built the same way):
    engines read that table from RAM or the disk, never from the GPU, so the window leaves it out of the fit."""
    groups = [g for g in files if not g['mmproj'] and not g['draft'] and len(g['parts']) > 1][:MAX_TABLE_CHECKS]
    with ThreadPoolExecutor(max_workers=8) as pool:
        headers = list(pool.map(lambda g: _remote_split_header(repo, g['parts'][-1]['name'], g['parts'][-1].get('sha256') or ''), groups))
    for group, header in zip(groups, headers):
        if header and 'per_layer_token_embd' in header['tensor']:
            group['table_size'] = group['parts'][-1]['size']


def mark_local(info, target_dir, found):
    """For each split model of `info` (details()), the parts already on this PC, from `found` (the split parts that
    combined_models.candidates() saw in the folders V-Agent knows of):

    part['present']: that very part is already in the download folder (same name and size; it is not downloaded
    again).  group['local'] = {part number: [{'path', 'file', 'folder', 'size', 'same'}]}: files that can stand in for
    that part, so it need not be downloaded: the same part saved elsewhere or under another name (same position,
    count, architecture and size), and, for an n-gram table, any table of the same model family in any precision
    (they are the versions the selector offers; whether one works with the model is the engine's answer at load).
    'here': the file is in this model's own download folder (a version downloaded for it earlier).
    Only for models in two parts: a model in more parts is loaded from one folder with its published names."""
    seconds = [entry for entry in found.get('second', [])]
    firsts = [entry for entry in found.get('first', [])]
    arch = info.get('architecture') or ''
    for group in info.get('files', []):
        count = len(group['parts'])
        if group.get('auxiliary') or count < 2:
            continue
        for number, part in enumerate(group['parts'], 1):
            here = Path(target_dir) / Path(part['name']).name
            try:
                part['present'] = bool(part['size']) and here.is_file() and here.stat().st_size == part['size']
            except OSError:
                part['present'] = False
        if count != 2:
            continue
        local = {}
        for number, part in enumerate(group['parts'], 1):
            if part.get('present'):
                continue
            table = number == count and bool(group.get('table_size'))
            options, seen = [], set()
            for entry in (firsts if number == 1 else seconds):
                if entry['count'] != count or entry.get('index', number - 1) != number - 1:
                    continue
                if arch and entry.get('architecture') and entry['architecture'] != arch:
                    continue
                same = entry['size'] == part['size']
                if not same and not (table and entry.get('table')):
                    continue
                key = os.path.normcase(entry['path'])
                if key in seen or os.path.normcase(str(Path(target_dir) / Path(part['name']).name)) == key:
                    continue
                seen.add(key)
                here = os.path.normcase(str(Path(entry['folder']))) == os.path.normcase(str(Path(target_dir)))
                options.append({'path': entry['path'], 'file': entry['file'], 'folder': entry['folder'],
                                'size': entry['size'], 'same': same, 'here': here})
            if options:
                # First the same file, then one downloaded earlier for this model (its own folder), then the rest.
                options.sort(key=lambda option: (not option['same'], not option['here'], option['size'], option['path'].lower()))
                local[number] = options
        if local:
            group['local'] = local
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
    info = json.loads(_request(HUB + '/api/models/' + repo + '?blobs=true', 8 * 2**20, auth=True))
    files, groups, candidates = [], {}, []
    for sibling in info.get('siblings', []):
        name = sibling.get('rfilename', '')
        low = name.lower()
        if not low.endswith(ALT_SUFFIXES):
            continue
        lfs = sibling.get('lfs') or {}
        size = sibling.get('size') or lfs.get('size') or 0
        split = SPLIT.match(Path(name).name)
        low_name = Path(name).name.lower()
        # A loose file that is not a model of its own (in a folder, or hidden from the Hub as `.gguf_file`) may be
        # another version of a split part: its header says so (checked below).
        if low.endswith('.gguf_file') or ('/' in name and not split and 'mmproj' not in low_name):
            candidates.append({'name': name, 'size': size, 'sha256': lfs.get('sha256')})
            if low.endswith('.gguf_file'):
                continue
        if not low.endswith('.gguf'):
            continue
        key = str(Path(name).parent / split['base']) if split else name
        group = groups.get(key)
        is_mmproj = 'mmproj' in low_name
        is_draft = any(tok in low_name for tok in ('dspark', 'dflash', 'eagle', 'draft', 'assistant')) or '-mtp-' in low_name or low_name.startswith('mtp-') or low_name.endswith('-mtp.gguf')
        if group is None:
            group = groups[key] = {'name': name, 'size': 0, 'parts': [], 'quant': _quant(split['base'] if split else name),
                                   'mmproj': is_mmproj, 'draft': is_draft and not is_mmproj,
                                   'auxiliary': is_mmproj or is_draft}
            files.append(group)
        group['parts'].append({'name': name, 'size': size, 'sha256': lfs.get('sha256')})
        group['size'] += size
        if split and int(split['part']) == 1:
            group['name'] = name
    for group in files:
        group['parts'].sort(key=lambda p: p['name'])
    if candidates:
        _alternatives(repo, candidates, files)
        # A loose `.gguf` that turned out to be a split part is not a model to download on its own.
        alternative_names = {option['name'] for group in files for swap in group.get('swaps', []) for option in swap['options']}
        alternative_names |= {item['name'] for item in candidates if (_remote_split_header(repo, item['name'], item.get('sha256') or '') or {}).get('count', 0) > 1}
        files = [group for group in files if not (len(group['parts']) == 1 and group['name'] in alternative_names)]
    _mark_tables(repo, files)
    # The model files first (smallest to largest), then the add-ons: draft (MTP) heads, then vision projectors.
    files.sort(key=lambda f: (2 if f['mmproj'] else 1 if f['draft'] else 0, f['size']))
    readme = ''
    if any(s.get('rfilename') == 'README.md' for s in info.get('siblings', [])):
        try:
            readme = _request(HUB + '/' + repo + '/resolve/main/README.md', 512 * 1024, auth=True).decode('utf-8', 'replace')
        except (OSError, ValueError):
            readme = ''
    card = info.get('cardData') or {}
    gguf = info.get('gguf') or {}
    return {'id': info.get('id', repo), 'author': info.get('author') or repo.split('/')[0], 'downloads': info.get('downloads', 0),
            'downloads_all_time': info.get('downloadsAllTime'), 'likes': info.get('likes', 0), 'updated': info.get('lastModified'),
            'created': info.get('createdAt'), 'gated': bool(info.get('gated')), 'license': card.get('license'),
            'base_model': card.get('base_model'), 'pipeline': info.get('pipeline_tag'),
            'architecture': gguf.get('architecture'), 'context': gguf.get('context_length'), 'parameters': gguf.get('total'),
            'tags': [t for t in info.get('tags', []) if ':' not in t][:12], 'files': files, 'readme': readme,
            'url': HUB + '/' + repo}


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

    def start(self, repo, name, swaps=None, skip=None, local=None):
        """Download one model.  `swaps`: other published versions chosen for some parts.  `skip`: part numbers not to
        download now (any split model can be downloaded part by part).  `local`: {part number: path} of a file already
        on this PC that stands in for that part (it is not downloaded, and the model is put together with it)."""
        repo, name = _repo(repo), _file(name)
        info = details(repo)
        group = next((f for f in info['files'] if f['name'] == name or any(p['name'] == name for p in f['parts'])), None)
        if group is None:
            raise ValueError('Ese archivo no está en el repositorio.')
        # Another published version of a part (e.g. a more precise n-gram table): downloaded instead of the part, and
        # kept under its own published name, so several versions can sit side by side and each says what it is.
        # The model is then loaded with it as a combined model (see desktop_runtime.hub_register), never by
        # renaming it to the part's name.
        parts, chosen = [dict(part) for part in group['parts']], []
        for value in (swaps or []):
            value = _file(value, ALT_SUFFIXES)
            match = next(((swap, option) for swap in group.get('swaps', []) for option in swap['options'] if option['name'] == value), None)
            if match is None:
                raise ValueError('Esa versión de la parte no es de este modelo.')
            swap, option = match
            parts[swap['part'] - 1] = {'name': option['name'], 'size': option['size'], 'sha256': option.get('sha256'),
                                       'save_as': Path(option['name']).name, 'replaces': swap['part']}
            chosen.append(option['name'])
        count = len(parts)
        left_out = []
        if not isinstance(skip or [], list) or not isinstance(local or {}, dict):
            raise ValueError('Parte no válida.')
        for number in (skip or []):
            try:
                number = int(number)
            except (TypeError, ValueError):
                raise ValueError('Parte no válida.') from None
            if not 1 <= number <= count:
                raise ValueError('Parte no válida.')
            parts[number - 1]['skip'] = True
            left_out.append('skip%d' % number)
        for number, path in (local or {}).items():
            try:
                number = int(number)
            except (TypeError, ValueError):
                raise ValueError('Parte no válida.') from None
            if not 1 <= number <= count or count != 2:
                raise ValueError('Parte no válida.')
            path = Path(str(path or ''))
            if not path.is_absolute() or not path.is_file():
                raise ValueError('El archivo elegido no existe: ' + (str(path) or '—'))
            parts[number - 1] = {**parts[number - 1], 'skip': True, 'local': str(path)}
            left_out.append('local%d=%s' % (number, os.path.normcase(str(path))))
        # Nothing to do only when every part is left out and none comes from a file you have.
        if all(part.get('skip') and not part.get('local') for part in parts):
            raise ValueError('Elige al menos una parte para descargar.')
        ident = hashlib.sha256((repo + '/' + group['name'] + '|' + '|'.join(sorted(chosen)) + '|' + '|'.join(sorted(left_out))).encode()).hexdigest()[:16]
        with self.lock:
            current = self.jobs.get(ident)
            if current and current['state'] in ('queued', 'downloading', 'verifying'):
                return self.snapshot()
            self.jobs[ident] = {'id': ident, 'repo': repo, 'name': group['name'], 'parts': parts,
                                'total': sum(p['size'] for p in parts if not p.get('skip')), 'missing': [], 'files': [],
                                'swaps': chosen,
                                'received': 0, 'state': 'queued', 'error': '', 'path': '', 'model': None, 'started': time.time(),
                                'mmproj': group['mmproj'], 'auxiliary': group.get('auxiliary', group['mmproj'])}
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
        return self.snapshot()

    def _run(self):
        while True:
            with self.lock:
                if not self.queue:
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
                # Downloaded part by part: the model is added once every part is there (the last download adds it).
                if self.register and not job['missing'] and not job.get('auxiliary', job['mmproj']):
                    model_id = self.register(path, job)
                    with self.lock:
                        if job['state'] != 'cancelled':
                            job['model'] = model_id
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

    def _check_space(self, job, target_dir):
        """A download that does not fit stops at once with what it needs, not halfway with a full disk."""
        import shutil
        needed = 0
        for part in job['parts']:
            if part.get('skip') or not part['size']:
                continue
            final = target_dir / Path(part.get('save_as') or part['name']).name
            if final.is_file() and final.stat().st_size == part['size']:
                continue
            partial = final.with_name(final.name + '.part')
            needed += part['size'] - (partial.stat().st_size if partial.is_file() else 0)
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
        self._check_space(job, target_dir)
        for part in job['parts']:
            final = target_dir / Path(part.get('save_as') or part['name']).name
            if part.get('local'):
                files.append(Path(part['local']) if Path(part['local']).is_file() else None)
                continue
            if part.get('skip'):
                # Not downloaded now; a copy downloaded earlier into the same folder still counts.
                files.append(final if final.is_file() and part['size'] and final.stat().st_size == part['size'] else None)
                continue
            files.append(final)
            if final.is_file() and part['size'] and final.stat().st_size == part['size']:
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
