"""The maintainer's signed notices: only authentic, well-formed ones are shown, and only while they apply."""
import base64
import shutil
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))

import app_updates  # noqa: E402
import notifications  # noqa: E402


def key_pair():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return private, base64.b64encode(public).decode('ascii')


PRIVATE, PUBLIC = key_pair()


def manifest(notices, revision=1):
    return json.dumps({'product': 'V-Agent', 'channel': 'notifications', 'revision': revision,
                       'updated': '2026-12-04T18:00:00Z', 'notices': notices}, ensure_ascii=False).encode('utf-8')


def signed(body):
    return base64.b64encode(PRIVATE.sign(body)).decode('ascii')


NOTICE = {'id': 'qwen4-strata', 'severity': 'warning',
          'title': {'es': 'Aviso', 'en': 'Notice'}, 'body': {'es': 'Texto', 'en': 'Text'},
          'url': 'https://github.com/IsValorum/V-Agent/releases', 'published': '2026-12-04'}


class ValidateTests(unittest.TestCase):
    def test_an_authentic_file_is_read(self):
        data = notifications.validate(manifest([NOTICE]), signed(manifest([NOTICE])), PUBLIC)
        self.assertEqual(data['revision'], 1)
        self.assertEqual(data['notices'][0]['title'], {'es': 'Aviso', 'en': 'Notice'})

    def test_anything_not_signed_by_the_maintainer_is_refused(self):
        body = manifest([NOTICE])
        self.assertRaises(ValueError, notifications.validate, body, signed(body + b' '), PUBLIC)
        self.assertRaises(ValueError, notifications.validate, body, signed(body), key_pair()[1])
        self.assertRaises(ValueError, notifications.validate, body, 'not base64', PUBLIC)

    def test_a_malformed_file_is_refused(self):
        def refused(change, **extra):
            notices = [{**NOTICE, **change, **extra}]
            body = manifest(notices)
            with self.assertRaises(ValueError):
                notifications.validate(body, signed(body), PUBLIC)
        refused({'id': 'has spaces'})
        refused({'severity': 'urgent'})
        refused({'title': {}})
        refused({'title': {'es': 'x' * 201}})
        refused({'url': 'http://example.com'})
        refused({'expires': '04-12-2026'})
        refused({'min_version': 'next'})
        body = manifest([NOTICE, NOTICE])
        with self.assertRaises(ValueError):
            notifications.validate(body, signed(body), PUBLIC)
        body = json.dumps({'product': 'V-Agent', 'channel': 'components', 'revision': 1, 'notices': []}).encode()
        with self.assertRaises(ValueError):
            notifications.validate(body, signed(body), PUBLIC)

    def test_only_what_applies_now_is_current(self):
        body = manifest([
            NOTICE,
            {**NOTICE, 'id': 'old', 'expires': '2020-01-01'},
            {**NOTICE, 'id': 'future', 'min_version': '99.0.0'},
            {**NOTICE, 'id': 'past', 'max_version': '0.1.0'},
            {**NOTICE, 'id': 'open', 'expires': None, 'min_version': None, 'max_version': None},
        ])
        data = notifications.validate(body, signed(body), PUBLIC)
        self.assertEqual([n['id'] for n in notifications.current(data['notices'], '1.2.17', '2026-12-04')],
                         ['qwen4-strata', 'open'])


class NoticesTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        patcher = mock.patch.object(notifications, 'ROOT', Path(self.folder.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.public = mock.patch.object(app_updates, 'PUBLIC_KEY', PUBLIC)
        self.public.start()
        self.addCleanup(self.public.stop)
        self.opened = []
        opener = mock.patch('webbrowser.open', side_effect=lambda url: self.opened.append(url) or True)
        opener.start()
        self.addCleanup(opener.stop)

    def fake_get(self, body, signature, revision=1):
        release = json.dumps({'assets': [
            {'name': notifications.MANIFEST, 'browser_download_url': 'https://github.com/x/manifest'},
            {'name': notifications.MANIFEST + '.sig', 'browser_download_url': 'https://github.com/x/sig'}]}).encode()
        files = {'https://github.com/x/manifest': body, 'https://github.com/x/sig': signature.encode('ascii')}
        return lambda url, limit: release if url.endswith('/releases/tags/' + notifications.TAG) else files[url]

    def test_a_newer_file_is_kept_and_shown(self):
        notices = notifications.Notices('owner/V-Agent')
        body = manifest([NOTICE], revision=3)
        notices._get = self.fake_get(body, signed(body), 3)
        state = notices.check()
        self.assertEqual(state['revision'], 3)
        self.assertEqual([n['id'] for n in state['notices']], ['qwen4-strata'])
        self.assertEqual(state['error'], '')
        # a later start reads it from disk, without asking GitHub
        again = notifications.Notices('owner/V-Agent')
        again._get = lambda url, limit: (_ for _ in ()).throw(AssertionError('must not ask'))
        self.assertEqual(again.load()['revision'], 3)

    def test_an_older_or_broken_file_never_replaces_the_one_in_use(self):
        notices = notifications.Notices('owner/V-Agent')
        body = manifest([NOTICE], revision=3)
        notices._get = self.fake_get(body, signed(body), 3)
        notices.check()
        older = manifest([{**NOTICE, 'id': 'gone'}], revision=2)
        notices._get = self.fake_get(older, signed(older), 2)
        self.assertEqual(notices.check()['revision'], 3)
        self.assertEqual([n['id'] for n in notices.snapshot()['notices']], ['qwen4-strata'])
        forged = manifest([{**NOTICE, 'id': 'forged'}], revision=9)
        notices._get = self.fake_get(forged, signed(forged), 9)          # signed with another key
        with mock.patch.object(app_updates, 'PUBLIC_KEY', key_pair()[1]):
            state = notices.check()
        self.assertEqual(state['revision'], 3)
        self.assertTrue(state['error'])
        self.assertEqual([n['id'] for n in state['notices']], ['qwen4-strata'])

    def test_only_the_link_of_a_verified_notice_is_opened(self):
        notices = notifications.Notices('owner/V-Agent')
        body = manifest([NOTICE], revision=1)
        notices._get = self.fake_get(body, signed(body))
        notices.check()
        self.assertEqual(notices.open_link('qwen4-strata'), {'opened': NOTICE['url']})
        self.assertEqual(self.opened, [NOTICE['url']])
        self.assertRaises(ValueError, notices.open_link, 'https://evil.example.com')
        self.assertEqual(self.opened, [NOTICE['url']])


class PublisherTests(unittest.TestCase):
    """The maintainer's tool (scripts/release.py --notices) writes a file the app accepts; nothing is published."""

    def publish(self, notices, revision):
        """Run the publisher with a key of this test, against a copy of app_updates.py holding its public half."""
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
        import release
        private, public = key_pair()
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        updates = folder / 'app_updates.py'
        updates.write_text("VERSION = '1.2.17'\nREPOSITORY = 'owner/V-Agent'\nPUBLIC_KEY = '%s'\n" % public, encoding='utf-8')
        source = folder / 'notices.json'
        source.write_text(json.dumps(notices), encoding='utf-8')
        with mock.patch.object(release, 'UPDATES', updates), \
                mock.patch.object(release, 'load_private', return_value=private), \
                mock.patch.object(release, 'public_b64', return_value=public), \
                mock.patch.object(app_updates, 'PUBLIC_KEY', public):
            release.sign_notices(source, revision, False)
        return folder, public

    def test_the_publisher_signs_a_file_the_app_accepts(self):
        folder, public = self.publish([NOTICE], 4)
        body = (folder / notifications.MANIFEST).read_bytes()
        signature = (folder / (notifications.MANIFEST + '.sig')).read_text(encoding='ascii')
        data = notifications.validate(body, signature, public)
        self.assertEqual(data['revision'], 4)
        self.assertEqual([n['id'] for n in data['notices']], ['qwen4-strata'])

    def test_the_publisher_refuses_what_the_app_would_refuse(self):
        with self.assertRaises(ValueError):
            self.publish([{**NOTICE, 'url': 'http://example.com'}], 1)
        with self.assertRaises(ValueError):
            self.publish([{**NOTICE, 'severity': 'urgent'}], 1)


if __name__ == '__main__':
    unittest.main()
