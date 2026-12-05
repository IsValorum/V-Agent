"""Signed notices from the maintainer: "this model is broken", "please update", "the servers moved".

Same trust model as app_updates.py and components.py:
  * a GitHub release tagged `notifications` in the official repository, with the file
    v-agent-notifications.json and its signature v-agent-notifications.json.sig (Ed25519, the maintainer's key);
  * the signature is verified with app_updates.verify_signature before anything is read; a file that is not
    authentic, not for this product or malformed is refused and the last verified one stays in use;
  * nothing here runs code: a notice is a text (in the languages it was written in), an optional https link,
    an optional expiry and an optional range of app versions it applies to;
  * the last verified file is kept in %LOCALAPPDATA%/V-Agent-Data/notifications, so notices are there offline
    and at start without asking GitHub.
"""
import json
import re
import threading
import urllib.error
import time
from pathlib import Path

from runtime_paths import DATA_ROOT
import app_updates

TAG = 'notifications'
MANIFEST = 'v-agent-notifications.json'
ROOT = DATA_ROOT / 'notifications'
MAX_FILE = 256 * 1024
MAX_NOTICES = 20
SEVERITIES = ('info', 'warning', 'critical')
ID = re.compile(r'[A-Za-z0-9][\w.-]{0,63}')
DATE = re.compile(r'\d{4}-\d{2}-\d{2}')


def _text_map(value, limit):
    """{language: text} with at least one language and no text longer than `limit`."""
    if not isinstance(value, dict) or not value:
        raise ValueError('A notice has no text.')
    out = {}
    for language, text in value.items():
        if not isinstance(language, str) or not re.fullmatch(r'[a-z]{2}', language) or not isinstance(text, str) \
                or not text.strip() or len(text) > limit:
            raise ValueError('A notice has an invalid text for %r.' % language)
        out[language] = text.strip()
    return out


def _date(value, field):
    if value is None:
        return None
    if not isinstance(value, str) or not DATE.fullmatch(value):
        raise ValueError('Invalid %s date.' % field)
    return value


def validate(manifest_bytes, signature, public_key=None):
    """Return the manifest when authentic and well formed; raise ValueError otherwise."""
    if not app_updates.verify_signature(manifest_bytes, signature, public_key or app_updates.PUBLIC_KEY):
        raise ValueError('The notice signature is not valid; it was not published by the V-Agent maintainer.')
    data = json.loads(manifest_bytes.decode('utf-8'))
    if data.get('product') != 'V-Agent' or data.get('channel') != 'notifications':
        raise ValueError('This is not a V-Agent notice file.')
    if type(data.get('revision')) is not int or data['revision'] < 1:
        raise ValueError('Invalid notice revision.')
    notices = data.get('notices')
    if not isinstance(notices, list) or len(notices) > MAX_NOTICES:
        raise ValueError('The notice file lists no notices, or too many.')
    seen, out = set(), []
    for item in notices:
        if not isinstance(item, dict):
            raise ValueError('A notice is not an object.')
        ident = item.get('id')
        if not isinstance(ident, str) or not ID.fullmatch(ident) or ident in seen:
            raise ValueError('A notice has an invalid or repeated id.')
        seen.add(ident)
        if item.get('severity') not in SEVERITIES:
            raise ValueError('Notice %s has an unknown severity.' % ident)
        url = item.get('url')
        if url is not None and (not isinstance(url, str) or not url.startswith('https://') or len(url) > 500):
            raise ValueError('Notice %s has an invalid link.' % ident)
        for field in ('min_version', 'max_version'):
            if item.get(field) is not None:
                app_updates.parse_version(item[field])     # raises for anything that is not a version
        out.append({'id': ident, 'severity': item['severity'],
                    'title': _text_map(item.get('title'), 200), 'body': _text_map(item.get('body'), 4000),
                    'url': url, 'published': _date(item.get('published'), 'published'),
                    'expires': _date(item.get('expires'), 'expires'),
                    'min_version': item.get('min_version'), 'max_version': item.get('max_version')})
    return {'revision': data['revision'], 'updated': data.get('updated'), 'notices': out}


def current(notices, version=None, today=None):
    """The notices that apply now: not expired and for this version of V-Agent."""
    version = version or app_updates.VERSION
    today = today or time.strftime('%Y-%m-%d')
    out = []
    for notice in notices:
        if notice['expires'] and notice['expires'] < today:
            continue
        if notice['min_version'] and app_updates.parse_version(version) < app_updates.parse_version(notice['min_version']):
            continue
        if notice['max_version'] and app_updates.parse_version(version) > app_updates.parse_version(notice['max_version']):
            continue
        out.append(notice)
    return out


class Notices:
    def __init__(self, repository=None):
        self.repository = app_updates.REPOSITORY if repository is None else repository
        self.lock = threading.RLock()
        self.state = {'revision': 0, 'updated': None, 'notices': [], 'error': '', 'busy': False,
                      'checked_at': 0, 'configured': bool(self.repository)}

    def snapshot(self):
        with self.lock:
            state = json.loads(json.dumps(self.state))
        state['notices'] = current(state['notices'])
        return state

    def _active_file(self):
        return ROOT / 'active.json'

    def _store(self, manifest_bytes, signature, data):
        from ui_preferences import atomic_json
        atomic_json(self._active_file(), {'manifest': manifest_bytes.decode('utf-8'), 'signature': signature,
                                          'fetched_at': time.time()})
        with self.lock:
            self.state.update(revision=data['revision'], updated=data.get('updated'), notices=data['notices'])

    def load(self):
        """The last verified file, without asking GitHub. Called at start."""
        try:
            record = json.loads(self._active_file().read_text(encoding='utf-8'))
            data = validate(record['manifest'].encode('utf-8'), record['signature'])
        except (OSError, ValueError, KeyError, TypeError):
            return self.snapshot()
        with self.lock:
            self.state.update(revision=data['revision'], updated=data.get('updated'), notices=data['notices'])
        return self.snapshot()

    def _get(self, url, limit):
        return app_updates.AppUpdates(self.repository)._get(url, limit)

    def open_link(self, ident):
        """Open a notice's link in the user's browser. Only a link of a verified notice is opened: the request
        names the notice, it does not carry a URL."""
        import webbrowser
        with self.lock:
            notice = next((n for n in self.state['notices'] if n['id'] == ident), None)
        if not notice or not notice.get('url'):
            raise ValueError('Ese aviso no tiene enlace.')
        if not webbrowser.open(notice['url']):
            raise OSError('No se pudo abrir el enlace.')
        return {'opened': notice['url']}

    def check(self, max_age=0):
        """Look for a newer notice file. `max_age`: how old the last look may be before looking again."""
        if not self.repository:
            return self.snapshot()
        with self.lock:
            if self.state['busy'] or (max_age and time.time() - self.state['checked_at'] < max_age):
                return self.snapshot()
            self.state.update(busy=True, error='')
        try:
            release = json.loads(self._get('https://api.github.com/repos/%s/releases/tags/%s' % (self.repository, TAG), 2**20))
            assets = {a.get('name'): a.get('browser_download_url') for a in release.get('assets') or []}
            if MANIFEST not in assets or MANIFEST + '.sig' not in assets:
                raise ValueError('The notice release has no notice file.')
            manifest = self._get(assets[MANIFEST], MAX_FILE)
            signature = self._get(assets[MANIFEST + '.sig'], 4096).decode('ascii', 'replace')
            data = validate(manifest, signature)
            with self.lock:
                known = self.state['revision']
            if data['revision'] > known:
                self._store(manifest, signature, data)
        except Exception as error:      # nothing here may take the core down: the last verified file stays
            with self.lock:
                # No release tagged `notifications` yet: nothing published, which is not an error.
                quiet = isinstance(error, urllib.error.HTTPError) and error.code == 404
                self.state['error'] = '' if quiet else (app_updates.friendly_network_error(error) or str(error)[:200])
        finally:
            with self.lock:
                self.state.update(busy=False, checked_at=time.time())
        return self.snapshot()


NOTICES = Notices()
