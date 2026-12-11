"""Write lock for V-Agent's own MCP servers.

V-Agent's file tools may read these places but not change them, so a model working with Full PC access
cannot alter the built-in tools by accident:
  * mcp.json and engine-mcp.json (how the built-in servers are started), the signed component overlay
    and the installed program folder;
  * in a source checkout, the source files of the built-in servers (CORE_FILES).
Custom MCP servers and plugins (the extensions folder) are not affected.

The lock is lifted only by an unlock file signed with the maintainer's update key
(`python scripts/release.py --unlock-core`), which expires by itself.  The folder that holds that key is
neither readable nor writable through the file tools, locked or not.
"""
import json
import os
import sys
import threading
import time
from pathlib import Path

from runtime_paths import DATA_ROOT, SETTINGS_ROOT, SOURCE_ROOT

# Source files of the built-in MCP servers and the helpers that decide what they do (repository-relative).
CORE_FILES = (
    'agent/pc_mcp.py', 'agent/hf_mcp.py', 'agent/browser_mcp.py', 'agent/computer_mcp.py', 'agent/admin_mcp.py',
    'web_mcp/buscador_mcp.py', 'web_mcp/busqueda_local.py', 'web_mcp/http_tools_mcp.py',
    'agent/mcp_options.py', 'agent/mcp_prompt.py', 'agent/shell_hygiene.py', 'agent/sandbox_exec.py',
    'agent/file_versions.py', 'agent/doc_extractor.py', 'agent/access_policy.py', 'agent/verify.py',
    'agent/render_check.py', 'agent/scene_probe.js', 'agent/tool_budget.py', 'agent/core_lock.py',
    'agent/memory_mcp.py', 'agent/memory_store.py', 'agent/session_search.py', 'agent/stdio_worker.py',
    'agent/skills_mcp.py', 'agent/skills_store.py',
    'serve/mcp.py',
)
UNLOCK = SETTINGS_ROOT / 'core-unlock.json'
PURPOSE = 'core-mcp-unlock'
KEY_FOLDER = Path.home() / '.v-agent'

_cache = {'at': 0.0, 'value': False}
_lock = threading.Lock()


def _norm(path):
    return os.path.normcase(os.path.abspath(str(path)))


def _inside(path, folder):
    path, folder = _norm(path), _norm(folder)
    try:
        return os.path.commonpath([path, folder]) == folder
    except ValueError:
        return False


def unlock_status():
    """{'unlocked': bool, 'expires': epoch or None, 'reason': str}: a valid signed unlock file lifts the lock
    until it expires.  Anything else (missing, edited, wrong key, expired) keeps it."""
    try:
        body = UNLOCK.read_bytes()
        signature = UNLOCK.with_name(UNLOCK.name + '.sig').read_text(encoding='ascii').strip()
    except OSError:
        return {'unlocked': False, 'expires': None, 'reason': 'locked'}
    import app_updates
    if not app_updates.verify_signature(body, signature, app_updates.PUBLIC_KEY):
        return {'unlocked': False, 'expires': None, 'reason': 'the unlock file is not signed with the maintainer key'}
    try:
        data = json.loads(body.decode('utf-8'))
        expires = float(data['expires'])
    except (ValueError, KeyError, TypeError):
        return {'unlocked': False, 'expires': None, 'reason': 'invalid unlock file'}
    if data.get('product') != 'V-Agent' or data.get('purpose') != PURPOSE:
        return {'unlocked': False, 'expires': None, 'reason': 'invalid unlock file'}
    if expires <= time.time():
        return {'unlocked': False, 'expires': expires, 'reason': 'the unlock expired'}
    return {'unlocked': True, 'expires': expires, 'reason': 'unlocked'}


def unlocked():
    with _lock:
        if time.monotonic() - _cache['at'] > 5:
            _cache['value'] = unlock_status()['unlocked']
            _cache['at'] = time.monotonic()
        return _cache['value']


def protected_places():
    """(path, is_folder) pairs the file tools may not change while locked."""
    places = [(DATA_ROOT / 'mcp.json', False), (DATA_ROOT / 'engine-mcp.json', False),
              (DATA_ROOT / 'components', True), (UNLOCK, False), (UNLOCK.with_name(UNLOCK.name + '.sig'), False)]
    if getattr(sys, 'frozen', False):
        places.append((Path(sys.executable).parent, True))   # the installed core (v-agent-core.exe and its lib)
    else:
        places += [(SOURCE_ROOT / name, False) for name in CORE_FILES]
    return places


def _is_protected(path):
    target = _norm(path)
    for place, folder in protected_places():
        if (folder and _inside(target, place)) or (not folder and target == _norm(place)):
            return place
    return None


def check_read(path):
    """The maintainer's signing key is never handed to a model, whatever the lock says."""
    if _inside(path, KEY_FOLDER):
        raise PermissionError(f'{path} holds V-Agent\'s signing key: the file tools cannot read or change it.')


def check_write(path):
    """Raise PermissionError when `path` is one of V-Agent's own MCP files and the lock is on."""
    check_read(path)
    place = _is_protected(path)
    if place is not None and not unlocked():
        raise PermissionError(
            f'{path} belongs to V-Agent\'s built-in MCP servers, which are locked: they can be read but not changed '
            '(nothing was written). Custom MCP servers and plugins are not locked. Only the V-Agent maintainer can '
            'unlock them, with the signing key.')
