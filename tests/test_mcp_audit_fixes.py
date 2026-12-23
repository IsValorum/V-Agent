import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path[:0] = ['agent', 'web_mcp', '.']

import admin_mcp
import browser_mcp
import buscador_mcp
import busqueda_local
import computer_mcp
import doc_extractor
import hf_mcp
import http_tools_mcp
from serve import mcp as serve_mcp
import mcp_prompt
import pc_mcp
from access_policy import AccessDenied, AccessPolicy


class McpReadEditAndCapFixesTests(unittest.TestCase):
    def test_pc_mcp_ok_never_exceeds_cap_and_omits_offset_hint(self):
        with patch.object(pc_mcp, 'options', return_value={'max_result_chars': 8000, 'command_timeout': 60}):
            res = pc_mcp.ok('A' * 20000)
        txt = res['content'][0]['text']
        self.assertLessEqual(len(txt), 8000)
        self.assertNotIn('offset/line', txt)
        self.assertIn('truncated', txt)

    def test_doc_read_exempt_from_pc_cap_and_keeps_pages_mode_in_hint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            doc = root / 'big.txt'
            doc.write_text('hello world\n' * 3000, encoding='utf-8')
            policy = AccessPolicy(root)
            params = {
                'name': 'doc_read',
                'arguments': {'path': 'big.txt', 'pages': '1-2', 'mode': 'text', 'max_chars': 15000},
            }
            with patch.object(pc_mcp, 'options', return_value={'max_result_chars': 8000, 'command_timeout': 60}), \
                 patch.object(doc_extractor, 'options', return_value={
                     'extract_mode': 'auto', 'max_pages': 0, 'max_chars': 24000,
                     'include_tables': True, 'ocr_scanned': False, 'include_metadata': False,
                 }):
                with patch.object(pc_mcp, 'POLICY', policy):
                    res = pc_mcp._execute_request(params)
            self.assertFalse(res.get('isError'))
            txt = res['content'][0]['text']
            self.assertGreater(len(txt), 14000)
            self.assertIn("pages='1-2'", txt)
            self.assertIn("mode='text'", txt)
            self.assertIn('max_chars=15000', txt)

    def test_doc_extractor_offset_negative_ods_columns_odf_missing_content_and_epub(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            txt_file = root / 'note.txt'
            txt_file.write_text('abcdef', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'offset must be >= 0'):
                doc_extractor.extract_file(txt_file, offset=-5)

            bad_ods = root / 'bad.ods'
            with zipfile.ZipFile(bad_ods, 'w') as zf:
                zf.writestr('mimetype', 'application/vnd.oasis.opendocument.spreadsheet')
            with self.assertRaisesRegex(ValueError, 'missing content.xml'):
                doc_extractor.extract_file(bad_ods)

            ods = root / 'cols.ods'
            content_xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
                'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
                '<office:body><office:spreadsheet>'
                '<table:table table:name="Sheet1">'
                '<table:table-row>'
                '<table:table-cell><text:p>A</text:p></table:table-cell>'
                '<table:table-cell><text:p>B</text:p></table:table-cell>'
                '<table:table-cell><text:p>C</text:p></table:table-cell>'
                '<table:table-cell><text:p>D</text:p></table:table-cell>'
                '</table:table-row>'
                '<table:table-row>'
                '<table:table-cell><text:p>x</text:p></table:table-cell>'
                '<table:table-cell table:number-columns-repeated="2"/>'
                '<table:table-cell><text:p>y</text:p></table:table-cell>'
                '</table:table-row>'
                '</table:table></office:spreadsheet></office:body></office:document-content>'
            )
            with zipfile.ZipFile(ods, 'w') as zf:
                zf.writestr('content.xml', content_xml)
            out = doc_extractor.extract_file(ods, mode='tables')
            self.assertIn('| x |  |  | y |', out)

            epub = root / 'book.epub'
            with zipfile.ZipFile(epub, 'w') as zf:
                zf.writestr('META-INF/container.xml', '<container><rootfiles><rootfile full-path="OEBPS/opf/content.opf"/></rootfiles></container>')
                zf.writestr('OEBPS/opf/content.opf', (
                    '<package xmlns="http://www.idpf.org/2007/opf">'
                    '<manifest><item id="c1" href="../Text/Chapter%201.xhtml#frag" media-type="application/xhtml+xml"/></manifest>'
                    '<spine><itemref idref="c1"/></spine>'
                    '</package>'
                ))
                zf.writestr('OEBPS/Text/Chapter 1.xhtml', '<html><body><p>Hello EPUB chapter</p></body></html>')
            epub_out = doc_extractor.extract_file(epub)
            self.assertIn('Hello EPUB chapter', epub_out)

    def test_fs_edit_binary_crlf_indent_tolerant_line_numbers_and_batch_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            policy = AccessPolicy(root)
            (root / 'bin.dat').write_bytes(b'\xff\xfe\x00\x01')
            with self.assertRaisesRegex(ValueError, 'binary or non-UTF-8'):
                pc_mcp.call('fs_edit', {'path': 'bin.dat', 'old_text': 'a', 'new_text': 'b'}, policy=policy)

            mix = root / 'mix.txt'
            mix.write_bytes(b'one\r\ntwo\nthree\r\n')
            res = pc_mcp.call('fs_edit', {'path': 'mix.txt', 'old_text': 'one\ntwo', 'new_text': 'ONE\nTWO'}, policy=policy)
            self.assertIn('edited:', res)
            self.assertIn('ONE\r\nTWO\r\nthree', mix.read_bytes().decode('utf-8'))

            ind = root / 'ind.py'
            ind.write_text('def f():\n    x = 1\n    return x\n', encoding='utf-8')
            pc_mcp.call('fs_edit', {'path': 'ind.py', 'old_text': 'x = 1\n', 'new_text': 'x = 2\n'}, policy=policy)
            self.assertEqual(ind.read_text(encoding='utf-8'), 'def f():\n    x = 2\n    return x\n')

            with self.assertRaisesRegex(ValueError, 'line numbers from fs_read'):
                pc_mcp.call('fs_edit', {'path': 'ind.py', 'old_text': '   2\tx = 2', 'new_text': 'x = 3'}, policy=policy)

    def test_fs_copy_binary_dest_bom_on_cut_and_same_file_cut_without_anchor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            policy = AccessPolicy(root)
            (root / 'src.txt').write_text('alpha\nbeta\ngamma\n', encoding='utf-8-sig')
            (root / 'dst.bin').write_bytes(b'\xff\xfe\x00\x01')
            with self.assertRaisesRegex(ValueError, 'not valid UTF-8'):
                pc_mcp.call('fs_copy', {'source': 'src.txt', 'destination': 'dst.bin', 'mode': 'replace', 'anchor': '1'}, policy=policy)

            (root / 'other.txt').write_text('one\n', encoding='utf-8')
            pc_mcp.call('fs_copy', {'source': 'src.txt', 'destination': 'other.txt', 'line': 2, 'end_line': 2, 'mode': 'insert_after', 'anchor': '1', 'cut': True}, policy=policy)
            self.assertTrue((root / 'src.txt').read_bytes().startswith(b'\xef\xbb\xbf'))

            (root / 'self.txt').write_text('l1\nl2\nl3\nl4\nl5\n', encoding='utf-8')
            pc_mcp.call('fs_copy', {'source': 'self.txt', 'destination': 'self.txt', 'line': 1, 'end_line': 2, 'mode': 'new', 'cut': True}, policy=policy)
            self.assertEqual((root / 'self.txt').read_text(encoding='utf-8'), 'l3\nl4\nl5\nl1\nl2\n')

    def test_fs_manage_stat_on_root_console_default_action_and_null_alias(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            policy = AccessPolicy(root)
            stat_out = json.loads(pc_mcp.call('fs_manage', {'action': 'stat', 'path': '.'}, policy=policy))
            self.assertTrue(stat_out['is_dir'])

            (root / 'a.txt').write_text('line1\nline2\nline3\n', encoding='utf-8')
            self.assertEqual(pc_mcp.internal_args('fs_read', {'path': 'a.txt', 'line': None, 'linea': 2})['linea'], 2)
            self.assertEqual(mcp_prompt.modern_tool_arguments('pc__fs_read', {'path': 'a.txt', 'line': None, 'linea': 2})['line'], 2)
            self.assertEqual(mcp_prompt.modern_tool_arguments('pc__fs_read', {'path': 'a.txt', 'lines': 0})['end_line'], 0)
            self.assertIn('lines 1-2 of 3', pc_mcp.call('fs_read', {'path': 'a.txt', 'ventana': 2}, policy=policy))

            console_schema = next(t['inputSchema'] for t in pc_mcp.TOOLS if t['name'] == 'console')
            self.assertEqual(console_schema['required'], [])

    def test_serve_mcp_hub_zero_cap_and_config_validation(self):
        hub = serve_mcp.McpHub({}, settings={'max_result_chars': 0})
        srv = MagicMock()
        srv.name = 'pc'
        srv.call.return_value = {'content': [{'type': 'text', 'text': 'X' * 15000}], 'isError': False}
        hub._routes = {'pc__fs_search': (srv, 'fs_search')}
        with patch('mcp_options.options', return_value={'max_result_chars': 8000}):
            res = hub.call('pc__fs_search', {})
        self.assertFalse(res['truncated'])
        self.assertEqual(len(res['text']), 15000)

        for bad in ({'command': 'x', 'args': ''}, {'command': 'x', 'env': 0}, {'url': 'http://localhost', 'headers': ''}):
            with self.assertRaises(SystemExit):
                serve_mcp._check_server('s', bad, 'test')
        self.assertEqual(serve_mcp.settings_from({'mcp': {'max_result_chars': 0}})['max_result_chars'], 0)


class OtherMcpAuditFixesTests(unittest.TestCase):
    def test_hf_mcp_fixes(self):
        hf_mcp.validate_cli(['-h'])
        hf_mcp.validate_cli(['auth', 'whoami', '-h'])
        with tempfile.TemporaryDirectory() as tmp:
            policy = AccessPolicy(Path(tmp))
            for bad_name in ('/evil.txt', '\\evil.txt'):
                with self.assertRaises(AccessDenied):
                    hf_mcp.call('hf_transfer', {'action': 'download', 'repo_id': 'org/repo', 'path': '.', 'filename': bad_name}, policy=policy)
            fake_api = MagicMock()
            fake_api.whoami.return_value = {'name': 'u', 'orgs': [{'name': 'org1'}, {}], 'auth': {'accessToken': None}}
            with patch.object(hf_mcp, 'get_token', return_value='tok'), patch.object(hf_mcp, '_hf_api', return_value=fake_api):
                acc = hf_mcp.call('hf_account', {}, policy=policy)
            self.assertTrue(acc['authenticated'])
            self.assertIsNone(acc['token_role'])
            self.assertEqual(acc['organizations'], ['org1'])

    def test_admin_mcp_timeout_resets_pipe(self):
        fake_client = MagicMock()
        fake_client.poll.return_value = False
        with patch.dict(admin_mcp.STATE, {'client': fake_client}, clear=False), \
             patch.object(admin_mcp, '_reset') as mock_reset:
            with self.assertRaises(TimeoutError):
                admin_mcp._request({'action': 'status'}, timeout=1, auto_start=False)
        mock_reset.assert_called_once()

    def test_computer_mcp_keyboard_crlf_and_punctuation_keys(self):
        sent_vks = []
        def capture_key(vk, up=False):
            sent_vks.append((vk, up))
        with patch.object(computer_mcp, '_key', side_effect=capture_key), \
             patch.object(computer_mcp.user32, 'VkKeyScanW', return_value=0x00BE):
            computer_mcp.keyboard_key('Ctrl+.')
        self.assertNotIn((0x2E, False), sent_vks)  # never VK_DELETE for '.'
        self.assertIn((0xBE, False), sent_vks)

        batches = []
        with patch.object(computer_mcp, '_send', side_effect=lambda *items: batches.extend(items)):
            computer_mcp.keyboard_type('a\r\nb')
        # Should send: 'a' down/up, Enter (0x0D) down/up, 'b' down/up = 6 INPUTs (not 8 with extra \r)
        self.assertEqual(len(batches), 6)

    def test_browser_mcp_fixes(self):
        # _await_load works past 300 events using monotonic event_seq
        page = browser_mcp.CdpPage.__new__(browser_mcp.CdpPage)
        page.lock = __import__('threading').RLock()
        page.events = [(0.0, 'Network.responseReceived', {}) for _ in range(300)]
        page.event_seq = 300
        page.closed = False
        page.evaluate = lambda expr: 'https://example.com/' if expr == 'location.href' else 'complete'

        def fake_list_pages():
            # Append a new event after ev_start_seq was captured while keeping len(events)==300
            if page.event_seq == 300:
                with page.lock:
                    page.events.append((1.0, 'Page.frameStartedLoading', {}))
                    page.events = page.events[-300:]
                    page.event_seq += 1
            return []

        with patch.object(browser_mcp, '_list_pages', side_effect=fake_list_pages):
            res = browser_mcp._await_load(page, 'https://example.com/', set(), timeout=0.05)
        self.assertEqual(res, {})
        # Verify the event after 300 was seen by checking _await_load did not crash and computed recent slice
        with page.lock:
            self.assertEqual(page.event_seq, 301)

        with self.assertRaisesRegex(ValueError, 'no open tabs'):
            with patch.object(browser_mcp, '_list_pages', return_value=[]):
                browser_mcp.tabs(action='switch', index=0)

        with self.assertRaisesRegex(ValueError, 'Only http/https URLs'):
            browser_mcp._navigate('http://')

    def test_buscador_and_busqueda_local_fixes(self):
        self.assertEqual(busqueda_local.relevant_sections('Hello world', '   '), 'Hello world')

        seen_payloads = []
        class FakeExaResp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self):
                return json.dumps({'result': {'content': [{'type': 'text', 'text': 'Title: T\nURL: https://example.com\nText: body'}]}}).encode('utf-8')
        def fake_urlopen(req, timeout=None):
            seen_payloads.append(json.loads(req.data.decode('utf-8')))
            return FakeExaResp()
        with patch('urllib.request.urlopen', side_effect=fake_urlopen):
            busqueda_local._search_exa('python', count=0)
        self.assertEqual(seen_payloads[0]['params']['arguments']['numResults'], 1)

        class FakeDDGS:
            def __init__(self, *a, **kw): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def text(self, q, **kw):
                return [{'title': f'T{i}', 'href': f'https://example.com/{i}', 'body': 'ok'} for i in range(6)]
        with patch('ddgs.DDGS', FakeDDGS):
            rows = busqueda_local.search('python', count=0)
        self.assertEqual(len(rows), 1)

        class FakeResp:
            status_code = 200
            reason = 'OK'
            is_redirect = False
            headers = {'Content-Type': 'text/plain; charset=invalid_codec_xyz'}
            encoding = 'invalid_codec_xyz'
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def raise_for_status(self): pass
            def iter_content(self, n): yield b'hello utf8'

        fake_sess = MagicMock()
        fake_sess.get.return_value = FakeResp()
        with patch.object(buscador_mcp, 'validate_public_url', return_value='https://example.com/a.txt'), \
             patch.object(buscador_mcp, '_http_session', return_value=fake_sess), \
             patch.object(buscador_mcp, 'options', return_value={'timeout': 10, 'include_links': False, 'include_tables': False, 'language': 'en'}):
            self.assertEqual(buscador_mcp.read_public_page('https://example.com/a.txt'), 'hello utf8')

        # HTML served at a .pdf URL must be parsed as HTML, not PDF
        class FakePdfHtmlResp:
            status_code = 200
            reason = 'OK'
            is_redirect = False
            headers = {'Content-Type': 'text/html; charset=utf-8'}
            encoding = 'utf-8'
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def raise_for_status(self): pass
            def iter_content(self, n): yield b'<html><body><p>Login page</p></body></html>'

        fake_sess.get.return_value = FakePdfHtmlResp()
        with patch.object(buscador_mcp, 'validate_public_url', return_value='https://example.com/doc.pdf'), \
             patch.object(buscador_mcp, '_http_session', return_value=fake_sess), \
             patch.object(buscador_mcp, 'options', return_value={'timeout': 10, 'include_links': False, 'include_tables': False, 'language': 'en'}):
            self.assertIn('Login page', buscador_mcp.read_public_page('https://example.com/doc.pdf'))

    def test_http_tools_mcp_fixes(self):
        class FakeHttpResp:
            def __init__(self, ct, body, status=200, headers=None):
                self.status_code = status
                self.url = 'https://example.com/data'
                self.headers = {'Content-Type': ct, **(headers or {})}
                self.encoding = 'invalid_codec_xyz' if 'invalid' in ct else 'utf-8'
                self._body = body
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def iter_content(self, n): yield self._body

        fake_sess = MagicMock()
        fake_sess.request.return_value = FakeHttpResp('application/octet-stream', b'{"k": 1}')
        with patch.object(http_tools_mcp, '_url', return_value='https://example.com/data'), \
             patch.object(http_tools_mcp, '_http_session', return_value=fake_sess):
            out = json.loads(http_tools_mcp.http_request('https://example.com/data', format='json'))
        self.assertEqual(out['text'], '{"k": 1}')
        self.assertIsNotNone(fake_sess.request.call_args.kwargs.get('hooks'))

        # allow_redirects=False must NOT attach _redirect_guard
        fake_sess.request.return_value = FakeHttpResp('text/plain', b'', status=302, headers={'Location': 'http://127.0.0.1/cb'})
        with patch.object(http_tools_mcp, '_url', return_value='https://example.com/auth'), \
             patch.object(http_tools_mcp, '_http_session', return_value=fake_sess):
            out302 = json.loads(http_tools_mcp.http_request('https://example.com/auth', allow_redirects=False))
        self.assertEqual(out302['status'], 302)
        self.assertIsNone(fake_sess.request.call_args.kwargs.get('hooks'))

        # extract="text" must bypass trafilatura markdown extraction
        fake_sess.request.return_value = FakeHttpResp('text/html; charset=invalid', b'<p>Raw HTML</p>')
        with patch.object(http_tools_mcp, '_url', return_value='https://example.com/'), \
             patch.object(http_tools_mcp, '_http_session', return_value=fake_sess):
            out_raw = json.loads(http_tools_mcp.http_request('https://example.com/', extract='text'))
        self.assertEqual(out_raw['text'], '<p>Raw HTML</p>')


class MenuOptionsAndSynergyTests(unittest.TestCase):
    def test_serve_hub_respects_menu_cap_and_exempts_diagnostics(self):
        hub = serve_mcp.McpHub({}, settings={'max_result_chars': 0})
        srv = MagicMock()
        srv.name = 'pc'
        srv.call.return_value = {'content': [{'type': 'text', 'text': 'F' * 12000}], 'isError': False}
        hub._routes = {'pc__fs_list': (srv, 'fs_list'), 'pc__code_check': (srv, 'code_check')}
        with patch('mcp_options.options', return_value={'max_result_chars': 3000}):
            listed = hub.call('pc__fs_list', {})
            checked = hub.call('pc__code_check', {})
        self.assertTrue(listed['truncated'])
        self.assertLess(len(listed['text']), 3200)
        self.assertFalse(checked['truncated'])
        self.assertEqual(len(checked['text']), 12000)

    def test_pc_options_used_in_code_check_console_and_sandbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            policy = AccessPolicy(root)
            with self.assertRaisesRegex(ValueError, 'check=<id>'):
                pc_mcp.call('code_check', {'path': '.', 'run': True}, full_access=True, policy=policy)
            (root / 'a.py').write_text('x = 1\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'without check or run'):
                pc_mcp.call('code_check', {'path': 'a.py', 'check': 'pyflakes', 'run': True}, full_access=True, policy=policy)
            (root / 'bad_check.py').write_text('print(missing_name)\n', encoding='utf-8')
            chk = json.loads(pc_mcp.call('code_check', {'path': 'bad_check.py', 'check': 'pyflakes', 'run': False}, full_access=False, policy=policy))
            self.assertIs(chk['checked'], True)
            self.assertIs(chk['ok'], False)
            with patch.object(pc_mcp, 'options', return_value={'command_timeout': 19, 'max_result_chars': 8000}), \
                 patch('diagnostics.inspect', return_value={'root': str(root), 'checks': [], 'executed': False}) as mock_insp:
                pc_mcp.call('code_check', {'path': '.'}, full_access=False, policy=policy)
            self.assertEqual(mock_insp.call_args.kwargs['timeout'], 19)

            with patch.object(pc_mcp, 'options', return_value={'command_timeout': 23, 'max_result_chars': 8000}), \
                 patch('sandbox_exec.run', return_value='ok') as mock_sb:
                pc_mcp.call('shell_run', {'command': 'echo hi'}, full_access=False, policy=policy)
            self.assertEqual(mock_sb.call_args.args[3], 23)
            self.assertEqual(mock_sb.call_args.kwargs['max_chars'], 8000)

            with patch.object(pc_mcp, 'options', return_value={'command_timeout': 27, 'max_result_chars': 8000}), \
                 patch.object(pc_mcp, '_local_json', return_value={'running': False, 'shell': 'powershell', 'cwd': str(root), 'exit_code': 0, 'run_text': 'done'}) as mock_lj:
                out = pc_mcp.call('console', {'action': 'run', 'command': 'pwd'}, full_access=True, policy=policy)
            self.assertIn('done', out)
            self.assertTrue(mock_lj.called)

    def test_web_visit_remote_document_applies_documents_max_chars(self):
        class FakeDocResp:
            status_code = 200
            reason = 'OK'
            is_redirect = False
            headers = {'Content-Type': 'application/pdf'}
            encoding = None
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def raise_for_status(self): pass
            def iter_content(self, n): yield b'%PDF-1.4 fake'

        fake_sess = MagicMock()
        fake_sess.get.return_value = FakeDocResp()
        opts_map = {
            'search': {'timeout': 10, 'include_links': False, 'include_tables': False, 'language': 'en', 'visit_tokens': 0, 'max_result_chars': 0},
            'documents': {'max_chars': 500},
        }
        with patch.object(buscador_mcp, 'validate_public_url', return_value='https://example.com/big.pdf'), \
             patch.object(buscador_mcp, '_http_session', return_value=fake_sess), \
             patch.object(buscador_mcp, '_extract_doc_bytes', return_value={'text': 'D' * 2000}), \
             patch.object(buscador_mcp, 'options', side_effect=lambda srv: opts_map[srv]):
            out = buscador_mcp.read_public_page('https://example.com/big.pdf')
        self.assertIn('documents.max_chars=500', out)
        self.assertTrue(out.startswith('D' * 500))

    def test_agent_respects_menu_budgets_and_keeps_diagnostics_intact(self):
        import agent
        with tempfile.TemporaryDirectory() as tmp:
            policy = AccessPolicy(Path(tmp))
            props = {
                'search__web_visit': {'url': {'type': 'string'}},
                'pc__code_check': {'path': {'type': 'string'}},
                'hf__hf_cli': {'args': {'type': 'array'}},
                'pc__shell_run': {'command': {'type': 'string'}},
            }
            tools = [{'type': 'function', 'function': {'name': n, 'description': '', 'parameters': {'type': 'object', 'properties': props[n]}}}
                     for n in props]
            big_visit = json.dumps({'url': 'https://example.com', 'page_id': 'p1', 'offset': 0, 'next_offset': None, 'has_more': False, 'content': 'V' * 15000})
            big_diag = json.dumps({'ok': False, 'issues': ['x' * 9000]})
            big_hf = 'H' * 10000
            big_shell = 'S' * 13000

            class SynergyHub:
                def routes(self):
                    return {
                        'search__web_visit': ('search', 'web_visit'),
                        'pc__code_check': ('pc', 'code_check'),
                        'hf__hf_cli': ('hf', 'hf_cli'),
                        'pc__shell_run': ('pc', 'shell_run'),
                    }
                def call(self, name, args, cancel=None):
                    if name == 'search__web_visit':
                        return {'ok': True, 'text': big_visit, 'truncated': False, 'chars': len(big_visit)}
                    if name == 'pc__code_check':
                        return {'ok': True, 'text': big_diag, 'truncated': False, 'chars': len(big_diag)}
                    if name == 'hf__hf_cli':
                        return {'ok': True, 'text': big_hf, 'truncated': False, 'chars': len(big_hf)}
                    return {'ok': True, 'text': big_shell, 'truncated': False, 'chars': len(big_shell)}

            round_no = {'n': 0}
            def stream(payload, control):
                round_no['n'] += 1
                if round_no['n'] == 1:
                    calls = [
                        {'index': 0, 'id': 'c1', 'type': 'function', 'function': {'name': 'search__web_visit', 'arguments': '{"url":"https://example.com"}'}},
                        {'index': 1, 'id': 'c2', 'type': 'function', 'function': {'name': 'pc__code_check', 'arguments': '{"path":"a.py"}'}},
                        {'index': 2, 'id': 'c3', 'type': 'function', 'function': {'name': 'hf__hf_cli', 'arguments': '{"args":["models","ls"]}'}},
                        {'index': 3, 'id': 'c4', 'type': 'function', 'function': {'name': 'pc__shell_run', 'arguments': '{"command":"echo hi"}'}},
                    ]
                    yield ('data: ' + json.dumps({'choices': [{'delta': {'tool_calls': calls}, 'finish_reason': 'tool_calls'}]})).encode()
                else:
                    yield ('data: ' + json.dumps({'choices': [{'delta': {'content': 'Done.'}, 'finish_reason': 'stop'}]})).encode()
                yield b'data: [DONE]'

            opts = {'hf': {'max_result_chars': 12000}, 'search': {'max_result_chars': 0}, 'pc': {'max_result_chars': 16000}}
            with patch.object(agent, 'VRAM_AUTO', False), \
                 patch.object(agent, 'tokenizer_del_modelo', lambda _: None), \
                 patch.object(agent, 'tools_for', lambda *a: tools), \
                 patch.object(agent, 'engine_context', lambda *a: 32768), \
                 patch.object(agent, 'engine_chat_stream', stream), \
                 patch.object(agent, 'HUB', SynergyHub()), \
                 patch.object(agent.PROJECTS, 'workspace', lambda *a: policy), \
                 patch('mcp_options.options', side_effect=lambda srv: opts[srv]):
                events = list(agent._run_chat_stream({
                    'model': 'test',
                    'conversation_id': 'c-syn',
                    'agent_profile': 'light',
                    'permission_mode': 'run',
                    'messages': [{'role': 'user', 'content': 'Check everything'}],
                }))
            by_name = {e['name']: e for e in events if e.get('type') == 'tool_result'}
            self.assertFalse(by_name['search__web_visit']['truncated'])
            self.assertEqual(len(by_name['search__web_visit']['model_result']), len(big_visit))
            self.assertFalse(by_name['pc__code_check']['truncated'])
            self.assertEqual(len(by_name['pc__code_check']['model_result']), len(big_diag))
            self.assertFalse(by_name['hf__hf_cli']['truncated'])
            self.assertFalse(by_name['pc__shell_run']['truncated'])

    def test_llm_facing_outputs_are_english_and_redirections_accurate(self):
        import agent
        import agent_resilience
        import code_insight
        import file_versions
        import mcp_prompt
        import os
        import render_check
        import shell_hygiene
        import shutil
        import skills_store

        # 1. render_check, access_policy, file_versions, skills_store use English without invalid redirections
        self.assertIn('sandboxed iframe', render_check.PISTA_VISTA_PREVIA)
        self.assertNotIn('aisla la pagina', render_check.PISTA_VISTA_PREVIA.lower())
        with tempfile.TemporaryDirectory() as tmp:
            pol = AccessPolicy(tmp)
            outside = str(Path(tmp).parent / 'outside.txt')
            with self.assertRaises(Exception) as ctx:
                pol.path(outside, False)
            self.assertNotIn('Toda la PC', str(ctx.exception))
            self.assertIn('Full-PC access', str(ctx.exception))
            fv = file_versions.FileVersions(Path(tmp) / 'v.sqlite3')
            with self.assertRaises(ValueError) as fv_err:
                fv.restore(Path(tmp) / 'missing.py', tmp)
            self.assertNotIn('No hay una', str(fv_err.exception))
            skill_dir = Path(tmp) / 'skills' / 'demo'
            skill_dir.mkdir(parents=True)
            (skill_dir / 'SKILL.md').write_text('---\nname: demo\ndescription: x\n---\n' + ('a' * 17000), encoding='utf-8')
            viewed = skills_store.view('demo', data_dir=tmp)
            self.assertNotIn('open the file', viewed['content'])

        # 2. console timeout points to pc__shell_run rather than console(background=true)
        hint_console = shell_hygiene.failure_hint('npm test', '', timed_out=True, allow_background=False)
        self.assertIn('pc__shell_run', hint_console)
        self.assertIn('background=true', hint_console)

        # 3. code_check exposes English keys ('errors', 'warnings') and subfolder linked script paths
        if shutil.which('node'):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                sub = root / 'sub'
                sub.mkdir()
                (sub / 'broken.js').write_text('const a = ;\n', encoding='utf-8')
                (sub / 'index.html').write_text('<!doctype html><html><body><script src="broken.js"></script></body></html>', encoding='utf-8')
                out = json.loads(pc_mcp.call('code_check', {'path': 'sub/index.html'}, policy=AccessPolicy(root)))
                self.assertIn('errors', out)
                self.assertIn('warnings', out)
                self.assertNotIn('errores', out)
                self.assertNotIn('avisos', out)
                self.assertIn('broken.js', out['errors'][0])
                self.assertIn('fs_edit', out['next_step'])
                self.assertIn(str(sub / 'broken.js'), out['errors'][0])
                old_cwd = Path.cwd()
                try:
                    os.chdir(root)
                    errs, _ = code_insight.html((sub / 'index.html').read_text(), 'sub/index.html', [])
                finally:
                    os.chdir(old_cwd)
                self.assertIn('sub/broken.js', errs[0])

        # 4. _shorten_old uses line + end_line (never lines) and checks enabled tools; _tool_rule skips fs_write when off
        msgs = [{'role': 'tool', 'content': 'X' * 1500}, {'role': 'assistant', 'content': 'ok'}]
        short_no_fs, _ = agent_resilience._shorten_old(msgs, 1, tools=[])
        self.assertNotIn('fs_read', short_no_fs[0]['content'])
        short_with_fs, _ = agent_resilience._shorten_old(msgs, 1, tools=[{'function': {'name': 'pc__fs_read'}}])
        self.assertIn('line and end_line', short_with_fs[0]['content'])
        self.assertNotIn('line and lines', short_with_fs[0]['content'])

        rule_no_fs = agent._tool_rule({'save', 'http_request'}, False)
        self.assertNotIn('file tools', rule_no_fs.lower())
        rule_defer = agent.tool_rule([
            {'function': {'name': 'tools__search'}}, {'function': {'name': 'tools__call'}}], False)
        self.assertIn('tools__search', rule_defer)

        # 5. mcp_prompt guards cross-tool references when sibling tools are disabled
        search_tool = {'type': 'function', 'function': {'name': 'search__web_search', 'description': 'orig', 'parameters': {'type': 'object', 'properties': {'query': {'type': 'string'}, 'region': {'type': 'string'}, 'timelimit': {'type': 'string'}}, 'required': ['query']}}}
        compacted = mcp_prompt.compact_tools([search_tool])[0]['function']
        self.assertNotIn('web_visit', compacted['description'])
        with self.assertRaises(ValueError) as search_err:
            mcp_prompt.check_search_arguments('search__web_search', {'url': 'https://example.com'}, {'search__web_search'})
        self.assertNotIn('web_visit', str(search_err.exception))

        # 6. file_history destination restores prior revision without overwriting current edits;
        #    clean HTML code_check surfaces runtime_note; browser text truncation avoids text->text loop.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pol = AccessPolicy(root)
            pc_mcp.call('fs_write', {'path': 'page.html', 'content': '<!doctype html><html><body>v1</body></html>'}, policy=pol)
            pc_mcp.call('fs_write', {'path': 'page.html', 'content': '<!doctype html><html><body>v2</body></html>'}, policy=pol)
            hist = json.loads(pc_mcp.call('file_history', {'path': 'page.html'}, policy=pol))
            rev = hist['versions'][0]['id']
            branched = json.loads(pc_mcp.call('file_history', {'path': 'page.html', 'revision': rev, 'destination': 'page_2.html'}, policy=pol))
            self.assertTrue(branched['copied_to_new_file'])
            self.assertIn('v2', (root / 'page.html').read_text(encoding='utf-8'))
            self.assertIn('v1', (root / 'page_2.html').read_text(encoding='utf-8'))
            clean_html = json.loads(pc_mcp.call('code_check', {'path': 'page.html'}, policy=pol))
            self.assertIn('pc__web_render', clean_html['runtime_note'])
        fmt_text = pc_mcp._format_browser_snapshot({'title': 'T', 'url': 'https://a.test', 'text': 'X' * 20000, 'items': []}, 12000, action='text')
        self.assertNotIn("use action='text'", fmt_text)
        self.assertIn("[text truncated]", fmt_text)

    def test_fs_manage_harness_case_rename_exdev_history_and_conflicts(self):
        import errno
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pol = AccessPolicy(root)
            # 1. Case-only file & folder renames update actual disk casing on Windows/POSIX
            (root / 'notes.txt').write_text('hello', encoding='utf-8')
            pc_mcp.call('fs_manage', {'action': 'move', 'path': 'notes.txt', 'destination': 'NOTES.txt'}, policy=pol)
            names = [p.name for p in root.iterdir()]
            self.assertIn('NOTES.txt', names)
            self.assertNotIn('notes.txt', names)

            (root / 'folder').mkdir()
            (root / 'folder' / 'a.txt').write_text('a', encoding='utf-8')
            pc_mcp.call('fs_manage', {'action': 'move', 'path': 'folder', 'destination': 'Folder'}, policy=pol)
            self.assertIn('Folder', [p.name for p in root.iterdir()])

            # 2. Moving over an existing file preserves overwritten file's previous version in file_history
            (root / 'src.txt').write_text('new body', encoding='utf-8')
            (root / 'dst.txt').write_text('old dst body', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'overwrite=true'):
                pc_mcp.call('fs_manage', {'action': 'move', 'path': 'src.txt', 'destination': 'dst.txt'}, policy=pol)
            pc_mcp.call('fs_manage', {'action': 'move', 'path': 'src.txt', 'destination': 'dst.txt', 'overwrite': True}, policy=pol)
            self.assertEqual((root / 'dst.txt').read_text(encoding='utf-8'), 'new body')
            self.assertFalse((root / 'src.txt').exists())
            hist = json.loads(pc_mcp.call('file_history', {'path': 'dst.txt'}, policy=pol))
            self.assertTrue(any('old dst body' in v.get('preview', '') for v in hist['versions']))

            # 3. Cross-device move (EXDEV) falls back to staged copy + atomic replace + unlink
            (root / 'cross.txt').write_text('cross drive', encoding='utf-8')
            real_replace = os.replace
            calls = {'n': 0}
            def exdev_once(a, b):
                calls['n'] += 1
                if calls['n'] == 1:
                    raise OSError(errno.EXDEV, 'Cross-device link')
                return real_replace(a, b)
            with patch('os.replace', side_effect=exdev_once):
                pc_mcp.call('fs_manage', {'action': 'move', 'path': 'cross.txt', 'destination': 'moved_cross.txt'}, policy=pol)
            self.assertFalse((root / 'cross.txt').exists())
            self.assertEqual((root / 'moved_cross.txt').read_text(encoding='utf-8'), 'cross drive')

            # 4. Empty directory copies without recursive=true; non-empty requires recursive=true; dir overwrites file cleanly
            (root / 'empty_dir').mkdir()
            pc_mcp.call('fs_manage', {'action': 'copy', 'path': 'empty_dir', 'destination': 'empty_copy'}, policy=pol)
            self.assertTrue((root / 'empty_copy').is_dir())
            (root / 'replace_me').write_text('file', encoding='utf-8')
            pc_mcp.call('fs_manage', {'action': 'move', 'path': 'empty_copy', 'destination': 'replace_me', 'overwrite': True}, policy=pol)
            self.assertTrue((root / 'replace_me').is_dir())

            # 5. Passing action='rename' or omitting destination gives exact actionable errors
            with self.assertRaisesRegex(ValueError, "action='move'"):
                pc_mcp.call('fs_manage', {'action': 'rename', 'path': 'dst.txt', 'destination': 'x.txt'}, policy=pol)
            with self.assertRaisesRegex(ValueError, 'destination is required'):
                pc_mcp.call('fs_manage', {'action': 'move', 'path': 'dst.txt'}, policy=pol)

    def test_consolidated_action_tools_reduce_saturation_and_keep_approvals(self):
        from agent_profiles import distinct_tools
        from tool_approvals import needs_approval
        import admin_mcp
        import computer_mcp
        import skills_mcp
        import skills_store

        def fake_tool(name):
            return {'type': 'function', 'function': {'name': name, 'description': name, 'parameters': {'type': 'object', 'properties': {}}}}

        raw = [fake_tool(n) for n in (
            'pc__job', 'pc__job_wait', 'pc__job_status', 'pc__job_list', 'pc__job_stop',
            'admin__admin', 'admin__start', 'admin__status', 'admin__run', 'admin__stop',
            'skills__skill', 'skills__list', 'skills__view', 'skills__save',
            'computer__window', 'computer__window_list', 'computer__window_focus',
            'computer__mouse', 'computer__mouse_click', 'computer__mouse_move', 'computer__mouse_scroll',
            'computer__keyboard', 'computer__keyboard_type', 'computer__keyboard_key',
        )]
        kept = [t['function']['name'] for t in distinct_tools(raw)]
        self.assertEqual(kept, ['pc__job', 'admin__admin', 'skills__skill', 'computer__window', 'computer__mouse', 'computer__keyboard'])

        # Execution & validation on unified action tools
        self.assertEqual(json.loads(pc_mcp.call('job', {'action': 'list'}, full_access=True, policy=AccessPolicy(Path.cwd()))), [])
        with self.assertRaisesRegex(ValueError, 'job_id is required'):
            pc_mcp.call('job', {'action': 'wait'}, full_access=True, policy=AccessPolicy(Path.cwd()))
        self.assertTrue(json.loads(admin_mcp.admin(action='status'))['ok'])
        with self.assertRaisesRegex(ValueError, 'x and y'):
            computer_mcp.mouse(action='click')
        with self.assertRaisesRegex(ValueError, 'amount cannot be 0'):
            computer_mcp.mouse(action='scroll', amount=0)
        with tempfile.TemporaryDirectory() as tmp, patch.object(skills_store, 'DATA_ROOT', Path(tmp)):
            self.assertEqual(skills_mcp.call('skill', {'action': 'list'}), {'skills': []})
            skills_mcp.call('skill', {'action': 'save', 'name': 'demo', 'description': 'd', 'content': 'step 1'})
            self.assertIn('step 1', skills_mcp.call('skill', {'action': 'view', 'name': 'demo'})['content'])

        # Approval boundaries stay strict per action
        self.assertFalse(needs_approval('auto', 'skills__skill', {'action': 'view'}, 'balanced', False))
        self.assertTrue(needs_approval('auto', 'skills__skill', {'action': 'save'}, 'balanced', False))
        self.assertFalse(needs_approval('auto', 'pc__job', {'action': 'list'}, 'balanced', True))
        self.assertTrue(needs_approval('auto', 'pc__job', {'action': 'stop'}, 'balanced', True))
        self.assertFalse(needs_approval('auto', 'admin__admin', {'action': 'status'}, 'balanced', True))
        self.assertTrue(needs_approval('auto', 'admin__admin', {'action': 'run'}, 'balanced', True))
        self.assertFalse(needs_approval('auto', 'computer__window', {'action': 'list'}, 'balanced', True))
        self.assertTrue(needs_approval('auto', 'computer__window', {'action': 'focus'}, 'balanced', True))


if __name__ == '__main__':
    unittest.main()
