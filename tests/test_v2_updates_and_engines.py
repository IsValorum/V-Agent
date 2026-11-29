"""Unit tests for minor component updates, hardened updater headers, and optional local engines."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'agent'))

import app_updates  # noqa: E402
import components  # noqa: E402
import engine_updates  # noqa: E402


class _FakeResponse:
    def __init__(self, payload):
        self._raw = json.dumps(payload).encode('utf-8') if not isinstance(payload, (bytes, str)) else (
            payload.encode('utf-8') if isinstance(payload, str) else payload
        )

    def read(self, *_args):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class V2UpdatesAndHeadersTests(unittest.TestCase):
    def test_updaters_use_v_agent_user_agent_and_identity_encoding(self):
        self.assertTrue(app_updates.USER_AGENT.startswith('V-Agent/'))
        seen = []

        def fake_urlopen(req, timeout=20):
            seen.append((req.full_url, {k.lower(): v for k, v in req.header_items()}))
            return _FakeResponse([])

        updater = app_updates.AppUpdates('owner/repo')
        with mock.patch('urllib.request.urlopen', side_effect=fake_urlopen):
            raw = updater._get('https://api.github.com/repos/owner/repo/releases?per_page=100', 2**22)
        self.assertEqual(json.loads(raw), [])

        self.assertEqual(len(seen), 1)
        url, headers = seen[0]
        self.assertIn('per_page=100', url)
        self.assertTrue(headers['user-agent'].startswith('V-Agent/'))
        self.assertEqual(headers['accept-encoding'], 'identity')

        src = Path(engine_updates.__file__).read_text(encoding='utf-8')
        self.assertNotIn("'VAL-Agent'", src)
        self.assertIn("'V-Agent/'+app_updates.VERSION", src)

    def test_components_check_fetches_100_releases_and_requires_signed_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            prev_data, prev_root = components.DATA_ROOT, components.ROOT
            components.DATA_ROOT = Path(td)
            components.ROOT = Path(td) / 'components'
            try:
                mgr = components.Components('owner/repo')
                releases = [{
                    'tag_name': f'components-{app_updates.VERSION}-r1',
                    'draft': False,
                    'assets': [{'name': 'MANIFEST', 'browser_download_url': 'https://github.com/owner/repo/releases/download/x/MANIFEST'}],
                }]
                urls = []

                def fake_get(url, limit):
                    urls.append((url, limit))
                    return json.dumps(releases).encode('utf-8')

                with mock.patch.object(mgr, '_get', side_effect=fake_get):
                    snap = mgr.check()
                self.assertIn('per_page=100', urls[0][0])
                self.assertEqual(urls[0][1], 2**22)
                self.assertIn('signed manifest', snap['error'])
            finally:
                components.DATA_ROOT, components.ROOT = prev_data, prev_root


class EngineUpdateRegressionTests(unittest.TestCase):
    def test_sync_managed_configs_repairs_legacy_exe_and_stale_vision(self):
        import desktop_runtime
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_root = root / 'data'
            runtime_root = root / 'runtime'
            cfg_root = data_root / 'strata'
            cfg_root.mkdir(parents=True)
            old_dir = data_root / 'engine-updates' / 'strata' / 'v0.2.20-poly.5-111' / 'bin'
            new_dir = data_root / 'engine-updates' / 'strata' / 'v0.2.20-poly.6-222' / 'bin'
            new_dir.mkdir(parents=True)
            new_exe = new_dir / 'strata-poly.exe'
            new_vis = new_dir / 'strata-vision.exe'
            new_exe.write_bytes(b'exe')
            new_vis.write_bytes(b'vis')
            ext_vis = root / 'custom-vision.exe'
            ext_vis.write_bytes(b'ext')
            ext_exe = root / 'custom-strata.exe'
            ext_exe.write_bytes(b'custom')

            # 1) Legacy config without _val_managed_engine whose exe points to deleted poly.5
            legacy_cfg = cfg_root / 'strata-legacy.json'
            legacy_cfg.write_text(json.dumps({
                'exe': str(old_dir / 'strata-poly.exe'),
                'lib_dirs': [str(old_dir / 'lib')],
                'vision': {'exe': str(old_dir / 'strata-vision.exe')},
                'agent_vision': {'exe': str(old_dir / 'strata-vision.exe')},
            }), encoding='utf-8')

            # 2) Config whose exe already matches poly.6, but vision.exe is stale (deleted poly.5)
            stale_vis_cfg = cfg_root / 'strata-stalevis.json'
            stale_vis_cfg.write_text(json.dumps({
                '_val_managed_engine': True,
                'exe': str(new_exe),
                'lib_dirs': [str(new_dir / 'lib'), str(new_dir)],
                'vision': {'exe': str(old_dir / 'strata-vision.exe')},
                'agent_vision': {'exe': str(ext_vis)},  # existing external encoder must be preserved
            }), encoding='utf-8')

            # 3) Truly custom config (no flag, exe outside managed roots) must stay untouched
            custom_cfg = cfg_root / 'strata-custom.json'
            custom_cfg.write_text(json.dumps({'exe': str(ext_exe)}), encoding='utf-8')

            prev_data, prev_rt = desktop_runtime.DATA_ROOT, desktop_runtime.RUNTIME_ROOT
            desktop_runtime.DATA_ROOT, desktop_runtime.RUNTIME_ROOT = data_root, runtime_root
            try:
                changed = desktop_runtime.sync_managed_configs(cfg_root, new_exe, lambda: new_vis)
            finally:
                desktop_runtime.DATA_ROOT, desktop_runtime.RUNTIME_ROOT = prev_data, prev_rt

            self.assertEqual({p.name for p in changed}, {'strata-legacy.json', 'strata-stalevis.json'})
            c1 = json.loads(legacy_cfg.read_text(encoding='utf-8'))
            self.assertTrue(c1['_val_managed_engine'])
            self.assertEqual(c1['exe'], str(new_exe))
            self.assertEqual(c1['vision']['exe'], str(new_vis))
            self.assertEqual(c1['agent_vision']['exe'], str(new_vis))

            c2 = json.loads(stale_vis_cfg.read_text(encoding='utf-8'))
            self.assertEqual(c2['vision']['exe'], str(new_vis))
            self.assertEqual(c2['agent_vision']['exe'], str(ext_vis))

            c3 = json.loads(custom_cfg.read_text(encoding='utf-8'))
            self.assertEqual(c3['exe'], str(ext_exe))
            self.assertNotIn('_val_managed_engine', c3)

    def test_updates_check_ignores_deleted_active_executable_and_rollback_refuses_missing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prev_data = engine_updates.DATA_ROOT
            engine_updates.DATA_ROOT = root
            try:
                upd_root = root / 'engine-updates'
                upd_root.mkdir(parents=True)
                dead_exe = upd_root / 'strata' / 'v0.2.20-poly.6-123' / 'bin' / 'strata-poly.exe'
                # Write active.json pointing to a deleted executable
                (upd_root / 'active.json').write_text(json.dumps({
                    'strata': {'tag': 'v0.2.20-poly.6', 'executable': str(dead_exe)}
                }), encoding='utf-8')

                notified = []
                mgr = engine_updates.Updates(lambda: {}, on_change=notified.append)
                # Inject a dead previous entry and verify rollback refuses it
                mgr.state['previous'] = {'strata': {'tag': 'v0.2.20-poly.5', 'executable': str(dead_exe)}}
                with self.assertRaises(ValueError):
                    mgr.rollback('strata')

                # Verify check() treats deleted active executable as not installed (available=True)
                fake_releases = [{
                    'tag_name': 'v0.2.20-poly.6',
                    'draft': False,
                    'prerelease': False,
                    'published_at': '2026-11-28T00:00:00Z',
                    'html_url': 'https://github.com/simplexai-labs/PolyStrata/releases/tag/v0.2.20-poly.6',
                    'body': 'notes',
                    'assets': [{'name': 'strata-poly-windows-x64-cu124.zip', 'size': 100, 'browser_download_url': 'https://github.com/simplexai-labs/PolyStrata/releases/download/v0.2.20-poly.6/strata-poly-windows-x64-cu124.zip'}],
                }]
                def fake_urlopen(req, timeout=15):
                    if 'PolyStrata' in req.full_url:
                        return _FakeResponse(fake_releases)
                    return _FakeResponse([])

                with mock.patch('urllib.request.urlopen', side_effect=fake_urlopen):
                    mgr.check(force=True)
                    import time
                    deadline = time.time() + 10
                    while mgr.busy and time.time() < deadline:
                        time.sleep(0.05)
                rel = mgr.snapshot()['releases']['strata']
                self.assertTrue(rel['available'])
                self.assertEqual(rel['current'], '')
            finally:
                engine_updates.DATA_ROOT = prev_data

    def test_maya_parse_version_normalizes_and_detached_tag_update_works(self):
        import maya_engine
        import subprocess
        self.assertEqual(maya_engine._parse_version('v0.2'), (0, 2, 0))
        self.assertEqual(maya_engine._parse_version('v0.2.0'), (0, 2, 0))
        self.assertFalse(maya_engine._parse_version('v0.2.0') > maya_engine._parse_version('v0.2'))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            origin = root / 'origin'
            clone = root / 'clone'
            origin.mkdir()
            def git(cwd, *args):
                r = subprocess.run(['git', '-C', str(cwd), *args], capture_output=True, text=True, check=True)
                return r.stdout.strip()
            git(origin, 'init')
            git(origin, 'config', 'user.email', 'test@example.com')
            git(origin, 'config', 'user.name', 'Test')
            (origin / 'maya.py').write_text('# v1\n', encoding='utf-8')
            (origin / 'serve').mkdir()
            (origin / 'serve' / 'server.py').write_text('# srv\n', encoding='utf-8')
            git(origin, 'add', '.')
            git(origin, 'commit', '-m', 'v1')
            git(origin, 'tag', 'v0.1.0')
            # Create a divergent branch for v0.2.0 so ff-only from v0.1.0 fails and detached checkout is needed
            git(origin, 'checkout', '--orphan', 'v2-branch')
            (origin / 'maya.py').write_text('# v2\n', encoding='utf-8')
            git(origin, 'add', '.')
            git(origin, 'commit', '-m', 'v2')
            git(origin, 'tag', 'v0.2.0')

            subprocess.run(['git', 'clone', '--depth', '1', '--branch', 'v0.1.0', str(origin), str(clone)],
                           capture_output=True, text=True, check=True)
            orig_probe = maya_engine._run_probe
            def patched_probe(cmd, timeout=5, cwd=None):
                if 'remote' in cmd and 'get-url' in cmd:
                    return 0, 'https://github.com/mw00/project-maya.git', ''
                return orig_probe(cmd, timeout=timeout, cwd=cwd)
            with mock.patch.object(maya_engine, 'MAYA_GIT_URL', str(origin)), \
                 mock.patch.object(maya_engine, '_run_probe', side_effect=patched_probe):
                res = maya_engine.clone_or_update_repo(clone, tag='v0.2.0')
            self.assertEqual(res['action'], 'updated')
            self.assertEqual(res['tag'], 'v0.2.0')
            self.assertTrue((clone / '.v-agent-maya-needs-setup').is_file())
            self.assertIn('# v2', (clone / 'maya.py').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
