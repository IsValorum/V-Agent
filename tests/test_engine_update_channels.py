"""llama.cpp stable vs experimental update channels and the user's experimental preference."""
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent'), str(ROOT)]
import engine_updates  # noqa: E402


class _Inline:
    def __init__(self, target=None, args=(), kwargs=None, **_):
        self.target, self.args, self.kwargs = target, args, kwargs or {}

    def start(self):
        self.target(*self.args, **self.kwargs)


class _Response:
    def __init__(self, body):
        self._raw = body.encode('utf-8') if isinstance(body, str) else body

    def read(self, *_args):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _asset(name, tag):
    return {'name': name, 'size': 10, 'digest': 'sha256:' + '0' * 64,
            'browser_download_url': f'https://github.com/ggml-org/llama.cpp/releases/download/{tag}/{name}'}


def _release(tag, prerelease, assets, published):
    return {'tag_name': tag, 'draft': False, 'prerelease': prerelease, 'published_at': published,
            'body': 'notes ' + tag, 'html_url': 'https://github.com/ggml-org/llama.cpp/releases/tag/' + tag,
            'assets': assets}


STABLE = _release('v1.2.0', False, [
    {'name': 'nightly-tag.txt', 'size': 7,
     'browser_download_url': 'https://github.com/ggml-org/llama.cpp/releases/download/v1.2.0/nightly-tag.txt'}],
    '2026-12-16T10:00:00Z')
TARGET = _release('b13368', True, [
    _asset('llama-b13368-bin-win-cuda-12.4-x64.zip', 'b13368'),
    _asset('llama-b13368-bin-win-cpu-x64.zip', 'b13368'),
    _asset('llama-b13368-bin-win-vulkan-x64.zip', 'b13368'),
    _asset('cudart-llama-bin-win-cuda-12.4-x64.zip', 'b13368')], '2026-12-16T09:00:00Z')
NEWEST = _release('b13844', True, [
    _asset('llama-b13844-bin-win-cuda-12.4-x64.zip', 'b13844'),
    _asset('llama-b13844-bin-win-cpu-x64.zip', 'b13844'),
    _asset('llama-b13844-bin-win-vulkan-x64.zip', 'b13844'),
    _asset('cudart-llama-bin-win-cuda-12.4-x64.zip', 'b13844')], '2026-12-30T22:00:00Z')


class ChannelTests(unittest.TestCase):
    def setUp(self):
        import threading
        self.folder = Path(tempfile.mkdtemp(prefix='va-channels-'))
        self.addCleanup(__import__('shutil').rmtree, self.folder, True)
        inline = types.SimpleNamespace(Thread=_Inline, RLock=threading.RLock, Lock=threading.Lock)
        for patcher in (patch.object(engine_updates, 'DATA_ROOT', self.folder),
                        patch.object(engine_updates, 'threading', inline)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _run_check(self, experimental, builds=None):
        service = engine_updates.Updates(lambda: builds or {}, include_experimental=lambda: experimental)
        urls = []

        def urlopen(request, timeout=0):
            urls.append(request.full_url)
            if request.full_url.endswith('/releases?per_page=100'):
                # The stable pointer (b13368) is older than the listing: it must be fetched by tag.
                return _Response(json.dumps([NEWEST, STABLE]))
            if request.full_url.endswith('/releases/latest'):
                return _Response(json.dumps(STABLE))
            if request.full_url.endswith('/releases/tags/b13368'):
                return _Response(json.dumps(TARGET))
            if request.full_url.endswith('/nightly-tag.txt'):
                return _Response('b13368\n')
            return _Response(json.dumps([]))
        with patch.object(engine_updates.urllib.request, 'urlopen', urlopen):
            service.check(force=True)
        return service, urls

    def test_default_channel_is_stable_and_never_offers_an_older_build(self):
        service, urls = self._run_check(False, {'cuda': {'build': 'b13842'}})
        rel = service.state['releases']['llama-cuda']
        self.assertEqual(rel['channel'], 'stable')
        self.assertEqual(rel['tag'], 'v1.2.0')
        self.assertEqual(rel['build_tag'], 'b13368')
        self.assertEqual(rel['asset']['name'], 'llama-b13368-bin-win-cuda-12.4-x64.zip')
        self.assertEqual([d['name'] for d in rel['dependencies']], ['cudart-llama-bin-win-cuda-12.4-x64.zip'])
        self.assertFalse(rel['available'], 'a stable channel older than the installed build is not an update')
        self.assertTrue(any('/releases/latest' in url for url in urls))
        self.assertTrue(any('/releases/tags/b13368' in url for url in urls))
        self.assertTrue(any('/nightly-tag.txt' in url for url in urls))

    def test_experimental_channel_offers_the_newest_prerelease(self):
        service, _ = self._run_check(True, {'cuda': {'build': 'b13842'}})
        rel = service.state['releases']['llama-cuda']
        self.assertEqual(rel['channel'], 'experimental')
        self.assertEqual(rel['tag'], 'b13844')
        self.assertTrue(rel['development'])
        self.assertTrue(rel['available'])

    def test_switch_preference_reuses_cached_channels_without_network(self):
        service, _ = self._run_check(False, {'cuda': {'build': 'b13842'}})
        self.assertEqual(service.state['releases']['llama-cuda']['tag'], 'v1.2.0')
        with patch.object(engine_updates.urllib.request, 'urlopen', side_effect=AssertionError('network should not be touched')):
            service.refresh_channel(True)
        self.assertEqual(service.state['releases']['llama-cuda']['tag'], 'b13844')
        self.assertEqual(service.state['releases']['llama-cuda']['channel'], 'experimental')
        with patch.object(engine_updates.urllib.request, 'urlopen', side_effect=AssertionError('network should not be touched')):
            service.refresh_channel(False)
        self.assertEqual(service.state['releases']['llama-cuda']['tag'], 'v1.2.0')
        self.assertEqual(service.state['releases']['llama-cuda']['channel'], 'stable')

    def test_stable_release_with_direct_windows_assets_needs_no_pointer(self):
        direct = _release('v1.3.0', False, TARGET['assets'], '2027-01-01T00:00:00Z')
        service = engine_updates.Updates(lambda: {}, include_experimental=lambda: False)

        def urlopen(request, timeout=0):
            if request.full_url.endswith('/releases?per_page=100'):
                return _Response(json.dumps([NEWEST, direct]))
            if request.full_url.endswith('/releases/latest'):
                return _Response(json.dumps(direct))
            return _Response(json.dumps([]))
        with patch.object(engine_updates.urllib.request, 'urlopen', urlopen):
            service.check(force=True)
        rel = service.state['releases']['llama-cuda']
        self.assertEqual(rel['tag'], 'v1.3.0')
        self.assertEqual(rel['asset']['name'], 'llama-b13368-bin-win-cuda-12.4-x64.zip')
        self.assertEqual(rel['build_tag'], 'v1.3.0')

    def test_preference_roundtrip_is_boolean(self):
        from app_preferences import AppPreferences
        with tempfile.TemporaryDirectory() as tmp:
            prefs = AppPreferences(Path(tmp) / 'app-preferences.json')
            self.assertFalse(prefs.get()['llama_experimental'])
            saved = prefs.save({'llama_experimental': True})
            self.assertTrue(saved['llama_experimental'])
            with self.assertRaises(ValueError):
                prefs.save({'llama_experimental': 'yes'})
            self.assertTrue(AppPreferences(prefs.path).get()['llama_experimental'])


if __name__ == '__main__':
    unittest.main()
