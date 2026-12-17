import base64
import json
import hashlib
import tempfile
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

sys.path[:0] = ['agent', '.']
import app_updates
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def keypair():
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return private, base64.b64encode(public).decode()


def manifest(version='1.2.0', **installer):
    body = {'product': 'V-Agent', 'version': version, 'installer': {
        'name': 'V-Agent_%s_x64-setup.exe' % version, 'size': 1234, 'sha256': 'a' * 64, **installer}}
    return json.dumps(body).encode()


class AppUpdateTests(unittest.TestCase):
    def test_launch_rechecks_and_hands_off_to_detached_helper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); installer = root / 'setup.exe'; installer.write_bytes(b'verified')
            exe = root / 'V-Agent.exe'; exe.write_bytes(b'desktop')
            updater = app_updates.AppUpdates('owner/V-Agent')
            updater.state.update(ready=str(installer), available={'version':'9.0.0', 'installer':{'sha256':hashlib.sha256(b'verified').hexdigest()}})
            with patch.object(app_updates, 'DATA_ROOT', root), patch.dict('os.environ', {'V_AGENT_DESKTOP_PID':'123', 'V_AGENT_DESKTOP_EXE':str(exe)}), patch('subprocess.Popen') as run:
                run.return_value.wait.return_value = 0
                self.assertTrue(updater.launch()['launched'])
                env = run.call_args.kwargs['env']
                helper = (root / 'update-helper.ps1').read_text(encoding='utf-8-sig')
                # Only a short loader goes on the command line: the whole helper encoded is over Windows' 32,767.
                loader = base64.b64decode(env['V_AGENT_UPDATE_HELPER']).decode('utf-16le')
                self.assertLess(len(env['V_AGENT_UPDATE_HELPER']), 2000)
                self.assertIn(str((root / 'update-helper.ps1').resolve()), loader)
                self.assertEqual(env['V_AGENT_UPDATE_VERSION'], '9.0.0')
                self.assertIn("'/S','/UPDATE'", helper)
                self.assertIn('HasExited', helper)  # waits for V-Agent to close
                installer.write_bytes(b'tampered')
                with self.assertRaises(ValueError): updater.launch()
                self.assertEqual(run.call_count, 1)

    def test_launch_requires_desktop_and_newer_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); installer=root/'setup.exe'; installer.write_bytes(b'ok')
            exe=root/'V-Agent.exe'; exe.write_bytes(b'desktop')
            updater=app_updates.AppUpdates('owner/V-Agent')
            updater.state.update(ready=str(installer),available={'version':'0.0.1','installer':{'sha256':hashlib.sha256(b'ok').hexdigest()}})
            with patch.dict('os.environ', {'V_AGENT_DESKTOP_PID':'123','V_AGENT_DESKTOP_EXE':str(exe)}):
                with self.assertRaisesRegex(ValueError, 'not newer'): updater.launch()
            with patch.dict('os.environ', {'V_AGENT_DESKTOP_PID':'','V_AGENT_DESKTOP_EXE':''}):
                with self.assertRaisesRegex(ValueError, 'desktop application'): updater.launch()

    def test_new_release_clears_previous_download(self):
        updater=app_updates.AppUpdates('owner/V-Agent')
        updater.state.update(available={'installer':{'sha256':'a'*64}},ready='old.exe',progress={'received':1})
        assets=[{'name':app_updates.MANIFEST,'browser_download_url':'manifest'},
                {'name':app_updates.MANIFEST+'.sig','browser_download_url':'signature'},
                {'name':'V-Agent_1.2.0_x64-setup.exe','size':1234,'browser_download_url':'installer'}]
        def fetch(url,limit):
            if url=='manifest':return b'manifest'
            if url=='signature':return b'signature'
            return json.dumps([{'tag_name':'v1.2.0','assets':assets}]).encode()
        data={'newer':True,'version':'1.2.0','installer':{'name':'V-Agent_1.2.0_x64-setup.exe','size':1234,'sha256':'b'*64}}
        with patch.object(updater,'_get',side_effect=fetch),patch.object(app_updates,'validate_manifest',return_value=data):
            state=updater.check()
        self.assertIsNone(state['ready']);self.assertIsNone(state['progress'])
        self.assertEqual(state['available']['installer']['sha256'],'b'*64)

    def test_signed_newer_release_is_accepted(self):
        private, public = keypair(); body = manifest()
        data = app_updates.validate_manifest(body, base64.b64encode(private.sign(body)).decode(), '1.0.0', public)
        self.assertTrue(data['newer'])

    def test_tampered_or_foreign_signature_is_rejected(self):
        private, public = keypair(); body = manifest()
        signature = base64.b64encode(private.sign(body)).decode()
        with self.assertRaises(ValueError):
            app_updates.validate_manifest(body.replace(b'aaaa', b'bbbb', 1), signature, '1.0.0', public)
        other, _ = keypair()
        with self.assertRaises(ValueError):
            app_updates.validate_manifest(body, base64.b64encode(other.sign(body)).decode(), '1.0.0', public)

    def test_older_or_same_version_is_not_offered(self):
        private, public = keypair()
        for version in ('1.0.0', '0.9.9'):
            body = manifest(version)
            data = app_updates.validate_manifest(body, base64.b64encode(private.sign(body)).decode(), '1.0.0', public)
            self.assertFalse(data['newer'])

    def test_downloads_outside_the_repository_are_refused(self):
        updater = app_updates.AppUpdates('owner/V-Agent')
        for url in ('https://evil.example/x.exe', 'https://github.com/someone/V-Agent/releases/download/v1/x.exe',
                    'http://github.com/owner/V-Agent/releases/download/v1/x.exe'):
            with self.assertRaises(ValueError):
                updater._get(url, 10)

    def test_minor_component_releases_are_not_app_updates(self):
        updater = app_updates.AppUpdates('owner/V-Agent')
        updater._get = lambda url, limit: json.dumps([{'tag_name': 'components-1.0.0-r2', 'assets': []}]).encode()
        state = updater.check()
        self.assertEqual(state['error'], ''); self.assertIsNone(state['available'])
        # An app release older than a components release is still the one examined.
        updater._get = lambda url, limit: json.dumps([{'tag_name': 'components-1.0.0-r3', 'assets': []},
                                                      {'tag_name': 'v1.1.0', 'assets': []}]).encode()
        self.assertIn('no signed update manifest', updater.check()['error'])

    def test_check_does_not_clear_busy_of_a_download_started_meanwhile(self):
        updater = app_updates.AppUpdates('owner/V-Agent')
        entered, release = threading.Event(), threading.Event()

        def get(url, limit):
            entered.set(); release.wait(2); raise ValueError('stop check')

        with patch.object(updater, '_get', side_effect=get):
            worker = threading.Thread(target=updater.check)
            worker.start()
            self.assertTrue(entered.wait(2))
            with updater.lock:
                updater.downloading = True
                updater.state['busy'] = True
            release.set(); worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertTrue(updater.state['busy'], 'check cleared the busy flag of the running download')
        with updater.lock:
            updater.downloading = False

    def test_highest_version_wins_regardless_of_order(self):
        updater = app_updates.AppUpdates('owner/V-Agent')
        def release(tag, **extra):
            return {'tag_name': tag, 'assets': [{'name': app_updates.MANIFEST, 'browser_download_url': 'manifest-' + tag},
                                                {'name': app_updates.MANIFEST + '.sig', 'browser_download_url': 'sig-' + tag}], **extra}
        listing = [release('v1.0.0'), release('v1.2.0'), release('v1.1.9'), release('v9.0.0', draft=True),
                   release('components-1.0.0-r7'), release('nightly')]
        def fake(url, limit):
            if url.startswith('manifest-'):
                raise ValueError('examined ' + url)
            return json.dumps(listing).encode()
        updater._get = fake
        self.assertEqual(updater.check()['error'], 'examined manifest-v1.2.0')

    def test_unpublished_or_private_repository_is_not_an_error(self):
        import urllib.error
        updater = app_updates.AppUpdates('owner/V-Agent')
        def missing(url, limit):
            raise urllib.error.HTTPError(url, 404, 'Not Found', {}, None)
        updater._get = missing
        state = updater.check()
        self.assertEqual(state['error'], ''); self.assertIsNone(state['available'])

    def test_unconfigured_repository_contacts_nothing(self):
        state = app_updates.AppUpdates('').check()
        self.assertFalse(state['configured']); self.assertIsNone(state['available'])

    def test_intermediate_update_helper_menu_defaults_english_and_translates_all_languages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); installer = root / 'setup.exe'; installer.write_bytes(b'verified')
            exe = root / 'V-Agent.exe'; exe.write_bytes(b'desktop')
            updater = app_updates.AppUpdates('owner/V-Agent')
            updater.state.update(ready=str(installer), available={'version':'9.1.0', 'installer':{'sha256':hashlib.sha256(b'verified').hexdigest()}})
            seen = {}
            with patch.object(app_updates, 'DATA_ROOT', root), patch.dict('os.environ', {'V_AGENT_DESKTOP_PID':'123', 'V_AGENT_DESKTOP_EXE':str(exe)}), patch('subprocess.Popen') as run:
                run.return_value.wait.return_value = 0
                for lang in (None, 'en', 'es', 'es-MX', 'pt', 'fr', 'de', 'unknown'):
                    kw = {} if lang is None else {'language': lang}
                    self.assertTrue(updater.launch(**kw)['launched'])
                    env = run.call_args.kwargs['env']
                    expected = 'en' if lang in (None, 'unknown') else ('es' if lang == 'es-MX' else lang)
                    self.assertEqual(env['V_AGENT_UPDATE_LANG'], expected)
                    self.assertIn('9.1.0', env['V_AGENT_UPDATE_UI_INSTALL'])
                    self.assertTrue(env['V_AGENT_UPDATE_UI_TITLE'])
                    self.assertTrue(env['V_AGENT_UPDATE_UI_SUBTITLE'])
                    self.assertTrue(env['V_AGENT_UPDATE_UI_CLOSING'])
                    self.assertTrue(env['V_AGENT_UPDATE_UI_LAUNCH'])
                    self.assertTrue(env['V_AGENT_UPDATE_UI_HINT'])
                    seen[lang or 'default'] = env['V_AGENT_UPDATE_UI_SUBTITLE']
                helper = (root / 'update-helper.ps1').read_text(encoding='utf-8-sig')
                self.assertIn('System.Windows.Forms', helper)
                self.assertIn('$uiTimer.Start()', helper)  # the bar moves
                self.assertIn('DoEvents', helper)
                self.assertIn('Installing new V-Agent update...', helper)
            self.assertEqual(len({seen['en'], seen['es'], seen['pt'], seen['fr'], seen['de']}), 5)


    def test_the_window_shows_the_chosen_language_and_theme_without_the_environment(self):
        """The helper's environment is not always the one the core set (the window came out in English): the texts
        and the colours are baked into its script as well, so the chosen language and theme always show."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); installer = root / 'setup.exe'; installer.write_bytes(b'verified')
            exe = root / 'V-Agent.exe'; exe.write_bytes(b'desktop')
            updater = app_updates.AppUpdates('owner/V-Agent')
            updater.state.update(ready=str(installer), available={'version': '9.1.0', 'installer': {'sha256': hashlib.sha256(b'verified').hexdigest()}})
            day = {'bg': '#f4f7f5', 'panel': '#ffffff', 'text': '#101418', 'accent': '#2f6f4f'}
            theme = {'mode': 'day', 'night': day, 'day': day}
            with patch.object(app_updates, 'DATA_ROOT', root), patch.dict('os.environ', {'V_AGENT_DESKTOP_PID': '123', 'V_AGENT_DESKTOP_EXE': str(exe)}), patch('subprocess.Popen') as run:
                run.return_value.wait.return_value = 0
                self.assertTrue(updater.launch(language='es', theme=theme)['launched'])
                helper = (root / 'update-helper.ps1').read_text(encoding='utf-8-sig')
                self.assertTrue(updater.launch(language='ar')['launched'])
                arabic = (root / 'update-helper.ps1').read_text(encoding='utf-8-sig')
            baked = json.loads(helper.split("$uiText = @'\n")[1].split("\n'@")[0])
            self.assertEqual(baked['title'], 'Actualización de V-Agent')
            self.assertEqual(baked['hint'], app_updates.UPDATE_HELPER_TEXTS['es']['hint'])
            self.assertEqual((baked['bg'], baked['card'], baked['text'], baked['accent']),
                             ([244, 247, 245], [255, 255, 255], [16, 20, 24], [47, 111, 79]))
            self.assertFalse(baked['rtl'])
            self.assertTrue(json.loads(arabic.split("$uiText = @'\n")[1].split("\n'@")[0])['rtl'], 'Arabic reads right to left')

    def test_the_window_colours_follow_the_theme_or_stay_the_dark_ones(self):
        self.assertEqual(app_updates.ui_colors(None), app_updates.DEFAULT_UI_COLORS)
        self.assertEqual(app_updates.ui_colors({'mode': 'night'}), app_updates.DEFAULT_UI_COLORS)
        night = {'bg': '#0b0d12', 'panel': '#141821', 'text': '#e8ecf5', 'accent': '#7aa2f7'}
        colors = app_updates.ui_colors({'mode': 'night', 'night': night, 'day': {'bg': '#ffffff', 'panel': '#ffffff', 'text': '#000000', 'accent': '#000000'}})
        self.assertEqual((colors['bg'], colors['card'], colors['text'], colors['accent']),
                         ([11, 13, 18], [20, 24, 33], [232, 236, 245], [122, 162, 247]))
        # the two greys are mixes of the text over the page background, so they stay readable in any theme
        self.assertEqual(colors['stage'], [199, 203, 211])
        self.assertEqual(colors['dim'], [133, 136, 143])

    def test_the_window_takes_the_themes_edge_corners_and_font(self):
        night = {'bg': '#19140f', 'panel': '#272016', 'text': '#f1e8d9', 'accent': '#d2ad78',
                 'border': 10, 'radius': 4, 'font': 'rounded'}
        colors = app_updates.ui_colors({'mode': 'night', 'night': night, 'day': {}})
        self.assertEqual(colors['line'], [59, 52, 42])
        self.assertEqual(colors['track'], [59, 52, 42])
        self.assertEqual((colors['radius'], colors['font']), (4, 'Trebuchet MS'))
        # values the theme does not hold, or holds wrong, fall back to the app's own
        odd = app_updates.ui_colors({'mode': 'night', 'night': dict(night, radius=True, font='comic', border='x')})
        self.assertEqual((odd['radius'], odd['font'], odd['line']),
                         (12, 'Segoe UI', [63, 56, 45]))
        # the helper reads every one of them, and its waits keep the window drawn
        for key in ('$ui.line', '$ui.track', '$ui.radius', '$ui.font'):
            self.assertIn(key, app_updates.UPDATE_HELPER)
        self.assertNotIn('WaitForExit(90000)', app_updates.UPDATE_HELPER)


if __name__ == '__main__':
    unittest.main()
