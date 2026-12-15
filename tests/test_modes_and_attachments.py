"""Agent mode capability matrix and attachment extraction (any file accepted; engine/model decides)."""
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent'), str(ROOT), str(ROOT / 'tests')]

import agent  # noqa: E402
import agent_profiles  # noqa: E402
from test_doc_extractor import _build_pdf_bytes  # noqa: E402

ALL_NAMES = {
    'web_search', 'web_visit', 'fs_list', 'fs_read', 'fs_write', 'shell_run', 'sys_info', 'browser', 'console',
    'http_request', 'download', 'job', 'job_wait', 'job_status', 'job_list', 'job_stop', 'hf_account', 'hf_cli',
    'hf_transfer', 'open', 'navigate', 'snapshot', 'text', 'click', 'fill', 'press', 'evaluate', 'wait',
    'screenshot', 'cookies', 'network', 'browser_console', 'browser_download', 'tabs', 'close', 'admin', 'start',
    'status', 'run', 'stop', 'screen_capture', 'ocr_image', 'window', 'window_list', 'window_focus', 'mouse',
    'mouse_move', 'mouse_click', 'mouse_scroll', 'keyboard', 'keyboard_type', 'keyboard_key', 'save',
    'search_sessions', 'read_session', 'skill', 'list', 'view',
}


class ModeMatrixTests(unittest.TestCase):
    def test_chat_is_only_web_and_attachments_do_not_add_tools(self):
        for full in (False, True):
            self.assertEqual(agent_profiles.filter_enabled(ALL_NAMES, 'text', full), {'web_search', 'web_visit'})
        flags = agent_profiles.feature_flags({'skills': True, 'memory': True, 'history': True}, 'text')
        self.assertEqual(flags, {'skills': False, 'memory': False, 'history': False})
        self.assertEqual(agent.system_tail({'skills': True, 'memory': True, 'history': True}, True, 'text'), '')

    def test_light_has_essentials_commands_and_console_but_no_browsers_http_or_hf(self):
        full = agent_profiles.filter_enabled(ALL_NAMES, 'light', True)
        for name in ('web_search', 'web_visit', 'fs_read', 'fs_write', 'shell_run', 'console', 'sys_info', 'save', 'skill'):
            self.assertIn(name, full)
        for name in ('browser', 'http_request', 'download', 'hf_account', 'admin', 'screen_capture',
                     'job', 'job_wait', 'search_sessions', 'read_session'):
            self.assertNotIn(name, full)
        sandbox = agent_profiles.filter_enabled(ALL_NAMES, 'light', False)
        self.assertIn('shell_run', sandbox)
        self.assertNotIn('console', sandbox)

    def test_standard_is_the_middle_tier_between_light_and_complete(self):
        light = agent_profiles.filter_enabled(ALL_NAMES, 'light', True)
        standard = agent_profiles.filter_enabled(ALL_NAMES, 'balanced', True)
        complete = agent_profiles.filter_enabled(ALL_NAMES, 'advanced', True)
        self.assertTrue(light < standard < complete)
        self.assertTrue({'browser', 'http_request', 'download', 'hf_account', 'job', 'save',
                         'search_sessions', 'skill'} <= standard)
        for name in ('admin', 'start', 'run', 'screen_capture', 'ocr_image', 'mouse', 'keyboard'):
            self.assertNotIn(name, standard)
            self.assertIn(name, complete)
        sandbox = agent_profiles.filter_enabled(ALL_NAMES, 'balanced', False)
        self.assertNotIn('console', sandbox)
        self.assertNotIn('job', sandbox)
        self.assertIn('browser', sandbox)
        self.assertIn('shell_run', sandbox)

    def test_optional_feature_flags_follow_the_mode(self):
        source = {'skills': True, 'memory': True, 'history': True}
        self.assertEqual(agent_profiles.feature_flags(source, 'light'),
                         {'skills': True, 'memory': True, 'history': False})
        for profile in ('balanced', 'advanced'):
            self.assertEqual(agent_profiles.feature_flags(source, profile),
                             {'skills': True, 'memory': True, 'history': True})

    def test_automatic_approval_never_asks_in_any_mode(self):
        from tool_approvals import needs_approval
        calls = [
            ('pc__console', {'action': 'run', 'command': 'echo hi'}),
            ('pc__shell_run', {'command': 'echo hi'}),
            ('pc__fs_write', {'path': 'a.txt', 'content': 'x'}),
            ('admin__admin', {'action': 'run', 'command': 'whoami'}),
            ('computer__mouse', {'action': 'click', 'x': 1, 'y': 1}),
            ('memory__search_sessions', {'query': 'hola'}),
        ]
        for profile in ('text', 'light', 'balanced', 'advanced'):
            for full in (False, True):
                for name, args in calls:
                    with self.subTest(profile=profile, full=full, name=name):
                        self.assertFalse(needs_approval('run', name, args, profile, full))


class AttachmentExtractionTests(unittest.TestCase):
    def test_plain_text_and_source_code(self):
        text, fmt, truncated = agent.extract_attachment_bytes('nota.txt', 'text/plain', 'hola mundo'.encode('utf-8'))
        self.assertEqual((text, fmt, truncated), ('hola mundo', 'txt', False))
        text, fmt, truncated = agent.extract_attachment_bytes('app.py', 'text/x-python', b'print("hola")\n')
        self.assertIn('print("hola")', text)
        self.assertEqual(fmt, 'py')
        self.assertFalse(truncated)

    def test_pdf_and_docx_are_extracted_to_text(self):
        pdf = _build_pdf_bytes(['Primera pagina PDF', 'Segunda pagina secreta'])
        text, fmt, truncated = agent.extract_attachment_bytes('informe.pdf', 'application/pdf', pdf)
        self.assertIn('Primera pagina PDF', text)
        self.assertIn('Segunda pagina secreta', text)
        self.assertEqual(fmt, 'pdf')
        self.assertFalse(truncated)
        import docx
        document = docx.Document()
        document.add_heading('Resumen Ejecutivo', level=1)
        document.add_paragraph('Contenido del DOCX de prueba.')
        buffer = io.BytesIO()
        document.save(buffer)
        text, fmt, truncated = agent.extract_attachment_bytes(
            'informe.docx', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', buffer.getvalue())
        self.assertIn('Resumen Ejecutivo', text)
        self.assertIn('Contenido del DOCX de prueba.', text)
        self.assertEqual(fmt, 'docx')

    def test_any_file_type_is_accepted_without_client_gates(self):
        # No extension/type whitelist: unknown binary is decoded as text and handed to the model/engine.
        text, fmt, truncated = agent.extract_attachment_bytes('programa.bin', 'application/octet-stream', b'\x00\xff\xfe\x00')
        self.assertIsInstance(text, str)
        self.assertEqual(fmt, 'bin')
        self.assertFalse(truncated)
        empty, _, _ = agent.extract_attachment_bytes('vacio.txt', 'text/plain', b'')
        self.assertEqual(empty, '')

    def test_extraction_never_truncates_or_caps(self):
        long_text = 'x' * 500000
        text, _, truncated = agent.extract_attachment_bytes('long.txt', 'text/plain', long_text.encode())
        self.assertFalse(truncated)
        self.assertEqual(len(text), 500000)

    def test_chat_sends_attached_document_inline_without_tools(self):
        captured = []

        def stream(payload, control):
            captured.append(payload)
            line = {'choices': [{'delta': {'content': 'ok'}, 'finish_reason': 'stop'}]}
            yield ('data: ' + __import__('json').dumps(line)).encode()
            yield b'data: [DONE]'

        class Hub:
            def wait(self, *args): pass
            def openai_tools(self): return []
            def routes(self): return {}

        class Options:
            def get(self): return {'tools': {'defer': False}}

        questions = ('¿Qué dice el archivo?', "\n\n[Adjuntos]\n--- informe.pdf.txt ---\nPrimera pagina PDF", None)
        body = {'model': 'test', 'conversation_id': 'chat-attach-test', 'agent_profile': 'text',
                'permission_mode': 'run', 'functions': {'search': True, 'visit': True, 'files': False},
                'messages': [{'role': 'user', 'content': questions[0] + questions[1]}]}
        saved = dict(agent.DIFERIDAS)
        agent.DIFERIDAS.clear()
        try:
            with patch.object(agent, 'VRAM_AUTO', False), patch.object(agent, 'HUB', Hub()), \
                 patch('mcp_options.OPTIONS', Options()), patch.object(agent, 'tokenizer_del_modelo', lambda _: None), \
                 patch.object(agent, 'engine_context', lambda *a: 32768), patch.object(agent, 'engine_chat_stream', stream):
                events = list(agent._run_chat_stream(body))
        finally:
            agent.DIFERIDAS.clear()
            agent.DIFERIDAS.update(saved)
            agent.invalidate_prompt_cache('chat-attach-test')
        self.assertFalse([e for e in events if e.get('type') == 'error'])
        payload = captured[-1]
        self.assertIn('Primera pagina PDF', payload['messages'][-1]['content'])
        self.assertTrue(all(not (t['function']['name'].startswith('pc__fs_') or t['function']['name'].startswith('memory__'))
                            for t in payload.get('tools') or []))
        system = payload['messages'][0]['content']
        self.assertNotIn('pc__fs_copy', system)
        self.assertNotIn('skills__skill', system)


if __name__ == '__main__':
    unittest.main()
