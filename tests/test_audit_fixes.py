"""Fixes from the code audit of 1.1.16: registry MCP names, oversized document parts."""
import io
import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))

import doc_extractor  # noqa: E402
import extensions  # noqa: E402


class RegistryNames(unittest.TestCase):
    def test_every_registry_name_becomes_a_valid_local_name(self):
        for raw in ('io.github/foo', '1abc', 'a//b', '__x__', 'x' * 50, '', None):
            name = extensions._server_name(raw)
            self.assertTrue(extensions.validate_servers({name: {'url': 'https://example.com/mcp'}}), raw)


class DocumentParts(unittest.TestCase):
    def test_a_part_larger_than_the_limit_is_refused(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w', zipfile.ZIP_DEFLATED) as zf:
            zf.writestr('content.xml', b'<a>' + b' ' * 4096 + b'</a>')
        with zipfile.ZipFile(io.BytesIO(data.getvalue())) as zf:
            self.assertEqual(len(doc_extractor._zip_read(zf, 'content.xml')), 4103)
            with self.assertRaises(ValueError):
                doc_extractor._zip_read(zf, 'content.xml', limit=1024)


class ModelMoves(unittest.TestCase):
    def test_a_different_file_with_the_same_name_and_size_is_never_deleted(self):
        import tempfile
        import model_mover
        with tempfile.TemporaryDirectory() as folder:
            src, dest = Path(folder) / 'a' / 'm.gguf', Path(folder) / 'b' / 'm.gguf'
            src.parent.mkdir(); dest.parent.mkdir()
            src.write_bytes(b'new version!'); dest.write_bytes(b'old version!')
            mover = model_mover.ModelMover(lambda: folder, lambda *a: {})
            with self.assertRaises(ValueError):
                mover._move_one(src, dest, src.stat().st_size)
            self.assertEqual(src.read_bytes(), b'new version!')
            dest.write_bytes(b'new version!')
            mover._move_one(src, dest, src.stat().st_size)    # a true duplicate: the source goes
            self.assertFalse(src.exists())


class FileVersionLimits(unittest.TestCase):
    def test_versions_per_file_are_capped(self):
        import tempfile
        from file_versions import FileVersions
        with tempfile.TemporaryDirectory() as folder:
            store = FileVersions(Path(folder) / 'versions')
            store.KEEP = 3
            target = Path(folder) / 'w' / 'f.txt'
            target.parent.mkdir()
            for n in range(6):
                target.write_text(str(n), encoding='utf-8')
                store.capture(target, target.parent)
            self.assertEqual(len(store.history(target, target.parent)), 3)


class EngineOptionRemoval(unittest.TestCase):
    def test_removing_a_flag_without_value_keeps_the_next_flag(self):
        import engine_options
        args = ['--model', 'm.gguf', '--no-mmap', '--kv', 'q8_0']
        self.assertEqual(engine_options.without('strata', args, ['flag__no_mmap']), ['--model', 'm.gguf', '--kv', 'q8_0'])


class ListeningPort(unittest.TestCase):
    def test_the_listener_is_found_whatever_the_windows_language(self):
        from unittest import mock
        import agent
        table = ('  TCP    0.0.0.0:135     0.0.0.0:0      ESCUCHANDO   1820\n'
                 '  TCP    127.0.0.1:19382 0.0.0.0:0      ABHÖREN      4242\n'
                 '  TCP    127.0.0.1:50000 127.0.0.1:19382 ESTABLISHED 77\n')
        with mock.patch('subprocess.check_output', return_value=table):
            self.assertEqual(agent.port_pid(19382), 4242)


class RunJournals(unittest.TestCase):
    def test_a_temporary_chat_leaves_no_history_and_no_run(self):
        import tempfile
        from local_store import RunJournal, Sessions
        with tempfile.TemporaryDirectory() as folder:
            sessions = Sessions(Path(folder))
            run = RunJournal({'conversation_id': 'tmp-abc', 'temporary': True,
                              'messages': [{'role': 'user', 'content': 'hola'}]}, sessions)
            run.append(b'data: {}\n\n')
            run.close('closed')
            self.assertIsNone(sessions.get('tmp-abc'))
            self.assertFalse(run.root.exists())

    def test_spent_runs_are_removed_after_a_day(self):
        import json
        import tempfile
        import time
        from local_store import RunJournal, Sessions
        with tempfile.TemporaryDirectory() as folder:
            sessions = Sessions(Path(folder))
            run = RunJournal({'conversation_id': 'chat-1', 'messages': [{'role': 'user', 'content': 'hola'}]}, sessions)
            run.close('closed')
            meta = json.loads((run.root / 'meta.json').read_text(encoding='utf-8'))
            meta.update(acknowledged=True, created=time.time() - 2 * 86400)
            (run.root / 'meta.json').write_text(json.dumps(meta), encoding='utf-8')
            sessions.recover_runs()
            self.assertFalse(run.root.exists())


class KvCacheRefused(unittest.TestCase):
    def test_the_engine_s_own_words_are_shown_not_a_guess_of_v_agent_s(self):
        from engine_manager import load_failure
        log = ("E llama_init_from_model: FP8 cache is not supported for architecture 'bailingmoe3'\n"
               "E cmn  common_init_: failed to create context with model 'm.gguf'\n")
        message = load_failure('llama.cpp', log)
        # The engine's own line, not a sentence V-Agent wrote about what it thinks the engine supports.
        self.assertIn('FP8 cache is not supported for architecture', message)
        self.assertIn('llama.cpp no pudo cargar el modelo', message)


class SearchSchema(unittest.TestCase):
    def test_search_exposes_only_its_query_contract(self):
        from mcp_prompt import compact_tools, lean_tools
        raw = [{'type': 'function', 'function': {'name': 'search__web_search', 'description': 'Search.',
                'parameters': {'type': 'object', 'properties': {name: {'anyOf': [{'type': 'string'}, {'type': 'null'}], 'default': None}
                                                                 for name in ('query', 'url', 'region', 'timelimit')}}}}]
        parameters = lean_tools(compact_tools(raw))[0]['function']['parameters']
        # region/timelimit are user settings and the server rejects them as arguments.
        self.assertEqual(set(parameters['properties']), {'query'})
        self.assertEqual(parameters['required'], ['query'])


class AuxModulesAudit(unittest.TestCase):
    def test_http_tools_defaults_to_utf8_when_charset_absent(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'web_mcp'))
        import http_tools_mcp
        self.assertEqual(http_tools_mcp._response_encoding('text/plain', 'ISO-8859-1'), 'utf-8')
        self.assertEqual(http_tools_mcp._response_encoding('text/plain; charset=windows-1252', 'windows-1252'), 'windows-1252')
        self.assertEqual(http_tools_mcp._decode_text('España — café'.encode('utf-8'), 'text/plain', 'ISO-8859-1'), 'España — café')

    def test_hf_cache_scan_finds_nested_quant_subfolder(self):
        import tempfile
        from unittest import mock
        import external_models
        with tempfile.TemporaryDirectory() as folder:
            nested = Path(folder) / 'models--unsloth--Demo-GGUF' / 'snapshots' / 'abc123' / 'Q4_K_M'
            nested.mkdir(parents=True)
            gguf = nested / 'demo-Q4_K_M-00001-of-00002.gguf'
            gguf.write_bytes(b'GGUF')
            with mock.patch.object(external_models, 'HF_CACHE', Path(folder)):
                found = external_models.scan_hf_cache()
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]['group'], 'unsloth/Demo-GGUF')
            self.assertEqual(Path(found[0]['path']), gguf)

    def test_doc_extract_rejects_oversized_raw_text_file(self):
        import tempfile
        from unittest import mock
        import doc_extractor
        with tempfile.TemporaryDirectory() as folder:
            big = Path(folder) / 'huge.txt'
            big.write_bytes(b'x' * 128)
            with mock.patch.object(doc_extractor, '_ZIP_ENTRY_LIMIT', 64):
                with self.assertRaises(ValueError):
                    doc_extractor.extract_file(big)

    def test_api_extra_headers_stored_encrypted_not_in_engines_json(self):
        import json
        import tempfile
        from unittest import mock
        import engine_manager
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with mock.patch.object(engine_manager, 'DATA_ROOT', root):
                mgr = engine_manager.EngineManager()
                mgr.configure({
                    'engine': 'api',
                    'connection_id': 'sec1',
                    'name': 'SecretAPI',
                    'protocol': 'openai',
                    'base_url': 'https://api.example.com/v1',
                    'extra_headers': {'X-Custom-Token': 'super-secret-value-123'},
                })
                raw_json = (root / 'engines.json').read_text(encoding='utf-8')
                self.assertNotIn('super-secret-value-123', raw_json)
                self.assertTrue((root / 'credentials' / 'api-headers-sec1.dpapi').is_file())
                self.assertEqual(mgr.headers()['X-Custom-Token'], 'super-secret-value-123')
                self.assertEqual(mgr.snapshot()['api']['extra_headers'], {'X-Custom-Token': 'super-secret-value-123'})
                # Legacy plaintext extra_headers in engines.json are migrated on load.
                data = json.loads(raw_json)
                data['connections']['sec1']['extra_headers'] = {'X-Legacy': 'legacy-secret-456'}
                (root / 'credentials' / 'api-headers-sec1.dpapi').unlink()
                (root / 'engines.json').write_text(json.dumps(data), encoding='utf-8')
                mgr2 = engine_manager.EngineManager()
                self.assertNotIn('legacy-secret-456', (root / 'engines.json').read_text(encoding='utf-8'))
                self.assertEqual(mgr2.read_extra_headers('sec1'), {'X-Legacy': 'legacy-secret-456'})

    def test_tool_approvals_handles_none_args_and_sensitive_aliases(self):
        from tool_approvals import needs_approval
        self.assertTrue(needs_approval('auto', 'pc__console', None, agent_profile='light'))
        self.assertTrue(needs_approval('auto', 'pc__fs_read', {'src': '.env'}))
        self.assertTrue(needs_approval('auto', 'pc__fs_read', {'from': 'credentials/api-key.dpapi'}))
        self.assertTrue(needs_approval('auto', 'pc__fs_read', {'path': '~/.ssh/id_ed25519'}))

    def test_claude_payload_handles_empty_id_and_non_dict_tool_args(self):
        from remote_protocols import claude_payload
        body = claude_payload({
            'model': 'claude-test',
            'messages': [
                {'role': 'user', 'content': 'hi'},
                {'role': 'assistant', 'content': '', 'tool_calls': [
                    {'id': '', 'function': {'name': 'fs_read', 'arguments': '[1, 2]'}}
                ]},
            ],
        }, '2026-10-21')
        tool_use = body['messages'][1]['content'][0]
        self.assertTrue(tool_use['id'])
        self.assertEqual(tool_use['input'], {'arguments': [1, 2]})

    def test_components_check_formats_network_errors_friendly(self):
        import urllib.error
        from unittest import mock
        import components
        mgr = components.Components(repository='IsValorum/V-Agent')
        with mock.patch.object(mgr, '_get', side_effect=urllib.error.URLError('offline')):
            snap = mgr.check()
        self.assertIn('Sin conexión con GitHub', snap['error'])

    def test_backend_supports_memory_and_skills_roles_and_spec_bundles_them(self):
        from unittest import mock
        root = Path(__file__).resolve().parents[1]
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        import backend
        import stdio_worker
        spec_text = (root / 'scripts' / 'core.spec').read_text(encoding='utf-8')
        for mod in ('memory_mcp', 'skills_mcp', 'memory_store', 'skills_store', 'session_search'):
            self.assertIn(f"'{mod}'", spec_text)
        for role, mod_name in (('memory', 'memory_mcp'), ('skills', 'skills_mcp')):
            fake_mod = mock.MagicMock()
            with mock.patch('sys.argv', ['backend.py', '--role', role, '--', '--mcp-worker']), \
                 mock.patch.object(stdio_worker, 'serve_worker') as serve_w, \
                 mock.patch('importlib.import_module', return_value=fake_mod) as imp:
                backend.main()
            imp.assert_called_once_with(mod_name)
            serve_w.assert_called_once_with(fake_mod.execute_request, cancel=fake_mod.cancel_current,
                                            on_exit=fake_mod.shutdown_jobs)
            fake_mod.reset_mock()
            with mock.patch('sys.argv', ['backend.py', '--role', role]), \
                 mock.patch('importlib.import_module', return_value=fake_mod) as imp:
                backend.main()
            imp.assert_called_once_with(mod_name)
            fake_mod.main.assert_called_once_with()

    def test_download_blocks_redirects_to_private_urls(self):
        import socket
        import tempfile
        from unittest import mock
        from access_policy import AccessPolicy
        web_mcp = str(Path(__file__).resolve().parents[1] / 'web_mcp')
        if web_mcp not in sys.path:
            sys.path.insert(0, web_mcp)
        import http_tools_mcp

        class RedirectResp:
            status_code = 302
            is_redirect = True
            url = 'https://public.example.com/file.bin'
            headers = {'Location': 'http://127.0.0.1:19380/secret'}

        class FakeSession:
            trust_env = True

            def __init__(self):
                self.cookies = mock.MagicMock()

            def get(self, url, headers=None, timeout=None, stream=False, hooks=None):
                for fn in (hooks or {}).get('response', []):
                    fn(RedirectResp())
                raise AssertionError('Should have been blocked by redirect guard')

        def fake_getaddrinfo(host, port, *args, **kwargs):
            ip = '127.0.0.1' if host == '127.0.0.1' else '93.184.216.34'
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, port))]

        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(http_tools_mcp.requests, 'Session', return_value=FakeSession()), \
             mock.patch.object(http_tools_mcp, '_web_access', return_value=(False, AccessPolicy(folder))), \
             mock.patch.object(socket, 'getaddrinfo', side_effect=fake_getaddrinfo):
            http_tools_mcp._DNS_CACHE.clear()
            with self.assertRaises(ValueError) as raised:
                http_tools_mcp.download('https://public.example.com/file.bin', path=str(Path(folder) / 'out.bin'))
        self.assertIn('Only public URLs are allowed', str(raised.exception))



if __name__ == '__main__':
    unittest.main()
