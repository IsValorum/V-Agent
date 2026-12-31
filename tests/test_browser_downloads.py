# Tests for browser downloads landing in the conversation's sandbox and the optional save_dir.

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent'), str(ROOT)]
import pc_mcp  # noqa: E402
from access_policy import AccessPolicy  # noqa: E402


class BrowserDownloadTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.policy = AccessPolicy(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_downloads_report_where_each_file_landed(self):
        snapshot = {'ok': True, 'title': 'Files', 'url': 'https://example.test/files', 'text': 'body', 'items': [],
                    'downloads': [{'id': 1, 'name': 'informe.pdf', 'state': 'completed',
                                   'path': r'D:\V-Agent-Data\workspaces\conversations\c1\informe.pdf'}]}
        out = pc_mcp._format_browser_snapshot(snapshot, None)
        self.assertIn('Downloads:', out)
        self.assertIn('informe.pdf [completed]', out)
        self.assertIn(r'D:\V-Agent-Data\workspaces\conversations\c1\informe.pdf', out)

    def test_save_dir_is_validated_inside_the_workspace(self):
        bodies = []

        def fake_local_json(path, body=None, timeout=15):
            bodies.append(body)
            return {'result': {'open': True, 'url': body['args'].get('url', ''), 'title': 'x'}}

        with patch.object(pc_mcp, '_local_json', side_effect=fake_local_json):
            pc_mcp._browser_tool({'action': 'open', 'url': 'https://example.test/', 'save_dir': 'descargas'}, policy=self.policy)
            self.assertEqual(bodies[-1]['args']['download_dir'], str(self.policy.root / 'descargas'))
            # Without save_dir the folder is not forced: the UI/Shell picks the conversation Sandbox.
            pc_mcp._browser_tool({'action': 'open', 'url': 'https://example.test/'}, policy=self.policy)
            self.assertNotIn('download_dir', bodies[-1]['args'])
            # A path outside the sandbox is refused in Sandbox mode.
            with self.assertRaises(Exception):
                pc_mcp._browser_tool({'action': 'open', 'url': 'https://example.test/', 'save_dir': r'C:\Windows\Temp'}, policy=self.policy)
            # Full-PC may choose any folder.
            pc_mcp._browser_tool({'action': 'open', 'url': 'https://example.test/', 'save_dir': str(self.root)}, full_access=True, policy=self.policy)
            self.assertEqual(bodies[-1]['args']['download_dir'], str(self.root))

    def test_browser_schema_offers_an_optional_save_dir(self):
        browser = next(tool for tool in pc_mcp.TOOLS if tool['name'] == 'browser')
        props = browser['inputSchema']['properties']
        self.assertIn('save_dir', props)
        self.assertIn('Sandbox', props['save_dir']['description'])
        self.assertNotIn('download_dir', props)

    def test_tabs_and_search_forward_save_dir(self):
        bodies = []

        def fake_local_json(path, body=None, timeout=15):
            bodies.append(body)
            if body['action'] == 'tabs' and body['args'].get('tab_action') == 'list':
                return {'result': {'active_index': 0, 'tab_count': 1, 'tabs': [{'index': 0, 'active': True, 'title': 'x', 'url': 'https://example.test/'}]}}
            if body['action'] == 'snapshot':
                return {'result': {'ok': True, 'title': 'x', 'url': 'https://example.test/', 'text': 'body', 'items': []}}
            return {'result': {'open': True, 'url': body['args'].get('url', ''), 'title': 'x'}}

        with patch.object(pc_mcp, '_local_json', side_effect=fake_local_json):
            pc_mcp._browser_tool({'action': 'tabs', 'tab_action': 'new', 'save_dir': 'salida'}, policy=self.policy)
            self.assertEqual(bodies[-1]['args']['download_dir'], str(self.policy.root / 'salida'))
            pc_mcp._browser_tool({'action': 'search', 'query': 'x', 'save_dir': 'salida'}, policy=self.policy)
            self.assertEqual(bodies[1]['args'].get('download_dir'), str(self.policy.root / 'salida'))


if __name__ == '__main__':
    unittest.main()
