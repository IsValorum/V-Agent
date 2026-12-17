"""Maintainer tool: signing key and signed update manifests for V-Agent releases.

  python scripts/release.py --init-key
      Create the Ed25519 signing key (once). The private key is stored OUTSIDE the project, in
      %USERPROFILE%/.v-agent/update-signing-key.pem, and its public half is written into
      agent/app_updates.py. Back the private key up somewhere safe: without it no update can be
      published, and anyone who has it can publish updates.

  python scripts/release.py --components FOLDER --revision N [--notes "text"]
      Minor update (MCP servers, tool descriptions...) for the current app version without a new
      installer. FOLDER holds the changed files (only names allowed in agent/components.py). Writes
      v-agent-components.json and .sig into FOLDER; upload the files and both to a GitHub release
      tagged components-<version>-r<N>.

  python scripts/release.py --sign path/to/V-Agent_1.0.1_x64-setup.exe [--notes "text"]
      Write v-agent-update.json and v-agent-update.json.sig next to the installer. Upload the
      installer and both files to a GitHub release of the repository set in agent/app_updates.py.

  python scripts/release.py --notices notices.json [--revision N] [--upload]
      Sign the notices in notices.json (a list of notices, or {"notices": [...]}) as
      v-agent-notifications.json and .sig, in the same folder. With --upload they are published to the
      GitHub release tagged `notifications`, which every V-Agent reads (agent/notifications.py).
      The revision must be higher than the published one; without --revision it is read and raised by one.

  python scripts/release.py --unlock-core [--hours H] [--data FOLDER]
      Unlock V-Agent's built-in MCP servers (agent/core_lock.py) with the signing key: their source files in
      this checkout stop being read-only, and an unlock signed with the key is written to the V-Agent data
      folder (default %LOCALAPPDATA%/V-Agent-Data), where it lets the file tools change them for H hours
      (default 2) and then expires by itself. Custom MCP servers and plugins are never locked.

  python scripts/release.py --lock-core [--data FOLDER]
      Lock them again now: the source files become read-only and the unlock is deleted.
"""
import argparse
import base64
import contextlib
import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UPDATES = ROOT / 'agent' / 'app_updates.py'
KEY = Path.home() / '.v-agent' / 'update-signing-key.pem'


def load_private():
    from cryptography.hazmat.primitives import serialization
    if not KEY.is_file():
        sys.exit('No signing key. Run: python scripts/release.py --init-key')
    return serialization.load_pem_private_key(KEY.read_bytes(), password=None)


def public_b64(private):
    from cryptography.hazmat.primitives import serialization
    raw = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode('ascii')


def init_key():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if KEY.exists():
        private = load_private()
        print('Signing key already exists:', KEY)
    else:
        KEY.parent.mkdir(parents=True, exist_ok=True)
        private = Ed25519PrivateKey.generate()
        KEY.write_bytes(private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()))
        print('Created signing key:', KEY)
    source = UPDATES.read_text(encoding='utf-8')
    updated = re.sub(r"PUBLIC_KEY = '[^']*'", "PUBLIC_KEY = '%s'" % public_b64(private), source, count=1)
    UPDATES.write_text(updated, encoding='utf-8')
    print('Public key embedded in', UPDATES.relative_to(ROOT))


def sign(installer, notes):
    sys.path.insert(0, str(ROOT / 'agent'))
    source = UPDATES.read_text(encoding='utf-8')
    version = re.search(r"VERSION = '([^']+)'", source)[1]
    repository = re.search(r"REPOSITORY = '([^']*)'", source)[1]
    if not repository:
        sys.exit('Set REPOSITORY = "owner/repo" in agent/app_updates.py before publishing.')
    private = load_private()
    if public_b64(private) not in source:
        sys.exit('The embedded public key does not match your private key. Run --init-key.')
    installer = Path(installer).resolve()
    expected = 'V-Agent_%s_x64-setup.exe' % version
    if installer.name != expected:
        sys.exit('Installer name must be %s (version from app_updates.py).' % expected)
    data = installer.read_bytes()
    manifest = {'product': 'V-Agent', 'version': version, 'repository': repository, 'notes': notes or '',
                'installer': {'name': installer.name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}}
    body = json.dumps(manifest, ensure_ascii=False, indent=2).encode('utf-8')
    (installer.parent / 'v-agent-update.json').write_bytes(body)
    (installer.parent / 'v-agent-update.json.sig').write_text(base64.b64encode(private.sign(body)).decode('ascii'), encoding='ascii')
    print('Signed manifest written next to', installer.name)


def sign_components(folder, revision, notes):
    sys.path[:0] = [str(ROOT / 'agent'), str(ROOT)]
    from components import ALLOWED, validate
    source = UPDATES.read_text(encoding='utf-8')
    version = re.search(r"VERSION = '([^']+)'", source)[1]
    private = load_private()
    if public_b64(private) not in source:
        sys.exit('The embedded public key does not match your private key. Run --init-key.')
    folder = Path(folder).resolve()
    files = [p for p in sorted(folder.iterdir()) if p.is_file() and not p.name.startswith('v-agent-components.json')]
    bad = [p.name for p in files if p.name not in ALLOWED]
    if bad or not files:
        sys.exit('Only these files can be shipped as components: %s. Not allowed: %s' % (', '.join(sorted(ALLOWED)), ', '.join(bad) or 'none given'))
    revision = int(revision)
    if revision < 1:
        sys.exit('--revision must be a positive integer (higher than the last published one).')
    manifest = {'product': 'V-Agent', 'channel': 'components', 'app_version': version, 'revision': revision, 'notes': notes or '',
                'files': [{'name': p.name, 'size': p.stat().st_size, 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()} for p in files]}
    body = json.dumps(manifest, ensure_ascii=False, indent=2).encode('utf-8')
    signature = base64.b64encode(private.sign(body)).decode('ascii')
    validate(body, signature, version)
    (folder / 'v-agent-components.json').write_bytes(body)
    (folder / 'v-agent-components.json.sig').write_text(signature, encoding='ascii')
    print('Signed %d component(s), revision %s for V-Agent %s. Tag the release: components-%s-r%s' % (len(files), revision, version, version, revision))


def published_revision(repository):
    """The revision of the notice file published now, or None when it cannot be read."""
    import urllib.request
    url = 'https://api.github.com/repos/%s/releases/tags/notifications' % repository
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'V-Agent'}), timeout=20) as response:
            assets = {a['name']: a['browser_download_url'] for a in json.loads(response.read())['assets']}
        with urllib.request.urlopen(assets['v-agent-notifications.json'], timeout=20) as response:
            return int(json.loads(response.read())['revision'])
    except Exception:
        return None


@contextlib.contextmanager
def _publication_lock(path):
    """One local publisher at a time (the cross-machine compare is the read-back check after upload)."""
    handle = open(path, 'a+b')
    try:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            except OSError:
                sys.exit('Another notice publication is running in this folder; wait for it and try again.')
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        if os.name == 'nt':
            import msvcrt
            try:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        else:
            import fcntl
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        handle.close()


def sign_notices(source, revision, upload):
    source = Path(source).resolve()
    with _publication_lock(source.parent / '.notices-publish.lock'):
        return _sign_notices_locked(source, revision, upload)


def _sign_notices_locked(source, revision, upload):
    """Write v-agent-notifications.json and .sig for the notices in `source` (a JSON list of notices, or
    {"notices": [...]}), and optionally publish them to the `notifications` release."""
    sys.path[:0] = [str(ROOT / 'agent'), str(ROOT)]
    import notifications
    import time
    source = Path(source).resolve()
    raw = json.loads(source.read_text(encoding='utf-8'))
    notices = raw.get('notices') if isinstance(raw, dict) else raw
    if not isinstance(notices, list) or not notices:
        sys.exit('The notices file must hold a list of notices (or {"notices": [...]}).')
    text = UPDATES.read_text(encoding='utf-8')
    repository = re.search(r"REPOSITORY = '([^']*)'", text)[1]
    if not repository:
        sys.exit('Set REPOSITORY = "owner/repo" in agent/app_updates.py before publishing.')
    private = load_private()
    if public_b64(private) not in text:
        sys.exit('The embedded public key does not match your private key. Run --init-key.')
    published = published_revision(repository)
    if revision is None:
        if published is None:
            sys.exit('Could not read the published revision: pass --revision N (higher than the published one).')
        revision = published + 1
    else:
        revision = int(revision)
        if revision < 1:
            sys.exit('--revision must be a positive integer.')
        if published is not None and revision <= published:
            sys.exit('--revision must be higher than the published revision %d.' % published)
    manifest = {'product': 'V-Agent', 'channel': 'notifications', 'revision': int(revision),
                'updated': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'notices': notices}
    body = json.dumps(manifest, ensure_ascii=False, indent=2).encode('utf-8')
    signature = base64.b64encode(private.sign(body)).decode('ascii')
    notifications.validate(body, signature)       # refuses anything the app itself would refuse
    folder = source.parent
    (folder / notifications.MANIFEST).write_bytes(body)
    (folder / (notifications.MANIFEST + '.sig')).write_text(signature, encoding='ascii')
    print('Signed %d notice(s), revision %s, in %s' % (len(notices), revision, folder))
    if not upload:
        print('Upload both files to the GitHub release tagged "notifications": '
              'gh release upload notifications %s %s.sig --clobber' % (notifications.MANIFEST, notifications.MANIFEST))
        return
    import subprocess
    files = [str(folder / notifications.MANIFEST), str(folder / (notifications.MANIFEST + '.sig'))]
    if subprocess.run(['gh', 'release', 'view', 'notifications', '--repo', repository], capture_output=True).returncode:
        # A pre-release: it must never become the repository's "latest release".
        created = subprocess.run(['gh', 'release', 'create', 'notifications', '--repo', repository, '--title', 'V-Agent notices',
                                  '--notes', 'Signed notices shown in V-Agent. This is not an app release.', '--prerelease'],
                                 capture_output=True, text=True)
        if created.returncode:
            sys.exit('Could not create the release: ' + created.stderr.strip())
    uploaded = subprocess.run(['gh', 'release', 'upload', 'notifications', '--repo', repository, '--clobber', *files],
                              capture_output=True, text=True)
    if uploaded.returncode:
        sys.exit('Could not upload: ' + uploaded.stderr.strip())
    final = published_revision(repository)
    if final is not None and final != revision:
        sys.exit(f'Publication race: revision {revision} was uploaded but {final} is now published. '
                 'Re-read the notices and publish a higher revision.')
    print('Published revision %s to the "notifications" release of %s.' % (revision, repository))


def _core_files():
    sys.path[:0] = [str(ROOT / 'agent'), str(ROOT)]
    from core_lock import CORE_FILES
    return [ROOT / name for name in CORE_FILES]


def _data_folder(data):
    import os
    return Path(data or Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'V-Agent-Data').resolve()


def unlock_core(hours, data):
    """Unlocking needs the signing key: the unlock file is signed with it and V-Agent checks the signature."""
    import stat
    import time
    private = load_private()
    if public_b64(private) not in UPDATES.read_text(encoding='utf-8'):
        sys.exit('The embedded public key does not match your private key: V-Agent would not accept this unlock.')
    if not 0 < hours <= 72:
        sys.exit('--hours must be between 0 and 72.')
    for path in _core_files():
        if path.exists():
            path.chmod(stat.S_IREAD | stat.S_IWRITE)
    folder = _data_folder(data) / 'settings'
    folder.mkdir(parents=True, exist_ok=True)
    expires = time.time() + hours * 3600
    body = json.dumps({'product': 'V-Agent', 'purpose': 'core-mcp-unlock', 'expires': expires}, indent=2).encode('utf-8')
    (folder / 'core-unlock.json').write_bytes(body)
    (folder / 'core-unlock.json.sig').write_text(base64.b64encode(private.sign(body)).decode('ascii'), encoding='ascii')
    print('Built-in MCP servers unlocked until %s (source files writable; V-Agent unlock in %s).'
          % (time.strftime('%Y-%m-%d %H:%M', time.localtime(expires)), folder))


def lock_core(data):
    import stat
    locked = 0
    for path in _core_files():
        if path.exists():
            path.chmod(stat.S_IREAD)
            locked += 1
    folder = _data_folder(data) / 'settings'
    for name in ('core-unlock.json', 'core-unlock.json.sig'):
        (folder / name).unlink(missing_ok=True)
    print('Built-in MCP servers locked: %d source files read-only, V-Agent unlock removed from %s.' % (locked, folder))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--init-key', action='store_true')
    parser.add_argument('--sign')
    parser.add_argument('--notes', default='')
    parser.add_argument('--components')
    parser.add_argument('--notices', help='JSON file with the notices to publish (see agent/notifications.py)')
    parser.add_argument('--upload', action='store_true', help='with --notices: publish them to the notifications release')
    parser.add_argument('--revision', type=int)
    parser.add_argument('--unlock-core', action='store_true', help='unlock the built-in MCP servers (needs the signing key)')
    parser.add_argument('--lock-core', action='store_true', help='lock the built-in MCP servers again')
    parser.add_argument('--hours', type=float, default=2.0, help='with --unlock-core: how long the unlock lasts')
    parser.add_argument('--data', help='V-Agent data folder (default %%LOCALAPPDATA%%/V-Agent-Data)')
    args = parser.parse_args()
    if args.init_key:
        init_key()
    elif args.sign:
        sign(args.sign, args.notes)
    elif args.components:
        if not args.revision:sys.exit('--revision N is required (higher than the last published one).')
        sign_components(args.components, args.revision, args.notes)
    elif args.unlock_core:
        unlock_core(args.hours, args.data)
    elif args.lock_core:
        lock_core(args.data)
    elif args.notices:
        sign_notices(args.notices, args.revision, args.upload)
    else:
        parser.print_help()
