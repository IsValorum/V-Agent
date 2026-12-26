"""Second MCP audit round: honest tool contracts, structured error marking and real output."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path[:0] = ['agent', 'web_mcp', '.']

import mcp_prompt
import pc_mcp
from access_policy import AccessPolicy


class BrowserAliasAndMouseDirectionTests(unittest.TestCase):
    def test_browser_aliases_are_normalized_before_schema_validation(self):
        norm = mcp_prompt.modern_tool_arguments
        self.assertEqual(norm('pc__browser', {'action': 'extract'})['action'], 'text')
        self.assertEqual(norm('pc__browser', {'action': 'Content'})['action'], 'text')
        self.assertEqual(norm('pc__browser', {'action': 'Snapshot'})['action'], 'snapshot')
        switched = norm('pc__browser', {'action': 'tabs', 'tab': '1'})
        self.assertEqual(switched, {'action': 'tabs', 'tab_action': 'switch', 'tab_index': 1})
        snap = norm('pc__browser', {'action': 'snapshot', 'tab': 0})
        self.assertEqual(snap, {'action': 'snapshot', 'tab_index': 0})
        searched = norm('pc__browser', {'action': 'search', 'query': 'cat', 'tab': 'images'})
        self.assertEqual(searched['tab'], 'images')
        self.assertNotIn('tab_index', searched)
        self.assertEqual(norm('pc__fs_search', {'path': '.', 'pattern': 'TODO'}), {'path': '.', 'contains': 'TODO'})
        explicit = {'contains': 'a', 'pattern': 'b'}
        norm('pc__fs_search', explicit)
        self.assertEqual(explicit, {'contains': 'a', 'pattern': 'b'})

    def test_browser_tool_accepts_extract_and_numeric_tab_directly(self):
        bodies = []
        def fake_local_json(path, body=None, timeout=15):
            bodies.append(body)
            if body['action'] in ('snapshot', 'text'):
                return {'result': {'ok': True, 'title': 'x', 'url': 'https://x.test', 'text': 'body', 'items': []}}
            return {'result': {'ok': True, 'tabs': []}}
        with patch.object(pc_mcp, '_local_json', side_effect=fake_local_json):
            out = pc_mcp._browser_tool({'action': 'extract', 'tab': 1})
            self.assertIn('body', out)
            self.assertEqual(bodies[-1]['action'], 'text')
            self.assertEqual(bodies[-1]['args']['tab_index'], 1)
            pc_mcp._browser_tool({'action': 'tabs', 'tab_action': 'switch', 'tab': '0'})
            self.assertEqual(bodies[-1]['args'], {'tab_action': 'switch', 'tab_index': 0})
            pc_mcp._browser_tool({'action': 'tabs', 'tab': 2})
            self.assertEqual(bodies[-1]['args'], {'tab_action': 'switch', 'tab_index': 2})
            pc_mcp._browser_tool({'action': 'tabs', 'url': 'https://example.test'})
            self.assertEqual(bodies[-1]['args'], {'tab_action': 'new', 'url': 'https://example.test'})

    def test_mouse_scroll_accepts_direction_alias(self):
        import computer_mcp
        with patch.object(computer_mcp, 'mouse_scroll', return_value='{"ok": true}') as scroll:
            computer_mcp.mouse(action='scroll', direction='down')
            scroll.assert_called_once_with(amount=-120)
            scroll.reset_mock()
            computer_mcp.mouse(action='scroll', direction='up')
            scroll.assert_called_once_with(amount=120)
            scroll.reset_mock()
            computer_mcp.mouse(action='scroll', amount=240, direction='down')
            scroll.assert_called_once_with(amount=240)
            with self.assertRaisesRegex(ValueError, 'amount or direction'):
                computer_mcp.mouse(action='scroll')


class BrowserFormattingTruthTests(unittest.TestCase):
    def test_noise_filtering_does_not_claim_omitted_elements(self):
        result = {'ok': True, 'title': 't', 'url': 'https://x.test', 'text': 'body', 'items': [
            {'selector': '#a', 'text': 'button', 'tag': 'button'},
            {'selector': '#b', 'text': 'Share', 'tag': 'button'},
        ]}
        out = pc_mcp._format_browser_snapshot(result, max_chars=4000)
        self.assertNotIn('more elements omitted', out)

    def test_budget_or_slice_omission_is_reported(self):
        items = [{'selector': '#i%d' % i, 'text': 'Element %d' % i, 'tag': 'a', 'href': 'https://x.test/%d' % i}
                 for i in range(3)]
        out = pc_mcp._format_browser_snapshot({'ok': True, 'text': 'body', 'items': items}, max_chars=4000, item_budget=80)
        self.assertIn('more elements omitted', out)
        many = [{'selector': '#i%d' % i, 'text': 'E%d' % i, 'tag': 'span'} for i in range(70)]
        out = pc_mcp._format_browser_snapshot({'ok': True, 'text': 'body', 'items': many}, max_chars=40000)
        self.assertIn('more elements omitted', out)

    def test_multi_tab_browser_error_is_not_reported_as_empty_success(self):
        out = pc_mcp._format_multi_tab_results({'ok': False, 'error': 'bridge went away'}, 'text')
        self.assertEqual(out, 'Browser error: bridge went away')


class LeanSchemaQuestionMarkTests(unittest.TestCase):
    def test_question_mark_in_query_keeps_its_space(self):
        schema = {'type': 'object', 'properties': {'path': {
            'type': 'string',
            'description': ('Relative to the working folder (e.g. index.html), or an absolute PC path when '
                            'Full-PC access is enabled. May include ?query and #fragment.'),
        }}}
        out = mcp_prompt._lean_schema(schema)
        self.assertEqual(out['properties']['path']['description'], 'May include ?query and #fragment.')
        # Other punctuation cleanup still works.
        spaced = mcp_prompt._lean_schema({'description': 'Use this , then that !'})
        self.assertEqual(spaced['description'], 'Use this, then that!')


class ShellBackgroundContractTests(unittest.TestCase):
    def _tools(self, names):
        shell = {'type': 'function', 'function': {
            'name': 'pc__shell_run', 'description': 'old shell',
            'parameters': {'type': 'object', 'properties': {
                'command': {'type': 'string'},
                'shell': {'type': 'string', 'enum': ['cmd', 'powershell']},
                'timeout': {'type': 'integer'},
                'background': {'type': 'boolean'},
            }, 'required': ['command']}}}
        extra = {
            'pc__job': {'type': 'function', 'function': {
                'name': 'pc__job', 'description': 'jobs',
                'parameters': {'type': 'object', 'properties': {'action': {'type': 'string'}}}}},
            'pc__console': {'type': 'function', 'function': {
                'name': 'pc__console', 'description': 'console',
                'parameters': {'type': 'object', 'properties': {'action': {'type': 'string'}}}}},
        }
        return [shell] + [extra[name] for name in names if name in extra]

    def test_shell_run_without_job_tools_marks_background_unavailable(self):
        out = mcp_prompt.compact_tools(self._tools([]))
        shell = out[0]['function']
        self.assertIn('background', shell['parameters']['properties'])
        self.assertIn('requires Full-PC access and a mode with job tools',
                      shell['parameters']['properties']['background']['description'])
        self.assertIn('Background jobs are not available in this mode.', shell['description'])
        self.assertNotIn('pc__job', shell['description'])
        import agent
        self.assertTrue(agent.background_jobs_unavailable('pc__shell_run', {'background': True}, {'pc__shell_run': {}}, {}))
        self.assertFalse(agent.background_jobs_unavailable('pc__shell_run', {'background': False}, {'pc__shell_run': {}}, {}))
        self.assertFalse(agent.background_jobs_unavailable('pc__shell_run', {'background': True}, {'pc__job': {}}, {}))
        self.assertFalse(agent.background_jobs_unavailable('pc__shell_run', {'background': True}, {}, {'pc__job': {}}))

    def test_shell_run_with_job_tools_keeps_background_instructions(self):
        out = mcp_prompt.compact_tools(self._tools(['pc__job', 'pc__console']))
        by_name = {tool['function']['name']: tool['function'] for tool in out}
        shell = by_name['pc__shell_run']
        self.assertIn('background', shell['parameters']['properties'])
        self.assertEqual(shell['parameters']['properties']['background']['description'],
                         'Start without waiting; requires Full-PC access and a mode with job tools.')
        self.assertIn('Background jobs need Full-PC access.', shell['description'])
        self.assertIn('pc__job(action="wait"', shell['description'])
        self.assertIn('For background jobs use pc__shell_run when the mode exposes job tools.', by_name['pc__console']['description'])

    def test_console_hint_is_qualified_even_without_job_tools(self):
        out = mcp_prompt.compact_tools(self._tools(['pc__console']))
        console = next(tool['function'] for tool in out if tool['function']['name'] == 'pc__console')
        self.assertIn('For background jobs use pc__shell_run when the mode exposes job tools.', console['description'])


@unittest.skipUnless(os.name == 'nt', 'Windows keyboard layout API')
class KeyboardKeySequenceTests(unittest.TestCase):
    def test_layout_symbol_adds_required_shift_or_altgr_modifiers(self):
        import computer_mcp
        for char in ('?', ':', '+', '_'):
            vk = int(computer_mcp.user32.VkKeyScanW(char))
            if vk == -1 or (vk & 0xFF) == 0xFF:
                continue
            state = (vk >> 8) & 0xFF
            expected = [mod for bit, mod in ((1, 0x10), (2, 0x11), (4, 0x12)) if state & bit]
            self.assertEqual(computer_mcp._key_sequence(char), expected + [vk & 0xFF],
                             'character %r must carry its layout modifiers' % char)

    def test_combos_and_letters_keep_existing_virtual_keys(self):
        import computer_mcp
        self.assertEqual(computer_mcp._key_sequence('Ctrl+c'), [0x11, ord('C')])
        self.assertEqual(computer_mcp._key_sequence('Shift+Tab'), [0x10, 0x09])
        self.assertEqual(computer_mcp._key_sequence('Alt+F4'), [0x12, 0x73])

    def test_keyboard_type_chunks_long_text_without_limit(self):
        import computer_mcp
        sent = []
        self.assertNotIn('4000', mcp_prompt.DESCRIPTIONS['computer__keyboard_type'])
        self.assertNotIn('4000', mcp_prompt.PARAMETER_DESCRIPTIONS['computer__keyboard_type']['text'])
        self.assertNotIn('4000', mcp_prompt.PARAMETER_DESCRIPTIONS['computer__keyboard']['text'])
        with patch.object(computer_mcp, '_send', side_effect=lambda *items: sent.extend(items)), \
             patch.object(computer_mcp.time, 'sleep'):
            result = json.loads(computer_mcp.keyboard_type('x' * 4500))
        self.assertTrue(result['ok'])
        self.assertEqual(result['characters'], 4500)
        self.assertEqual(len(sent), 9000, 'each ASCII char emits key-down and key-up without truncation')

    def test_ocr_image_description_lists_bmp(self):
        self.assertIn('BMP', mcp_prompt.DESCRIPTIONS['computer__ocr_image'])
        self.assertIn('BMP', mcp_prompt.PARAMETER_DESCRIPTIONS['computer__ocr_image']['path'])


class ProjectMapTests(unittest.TestCase):
    def test_javascript_arrow_and_export_symbols_are_listed(self):
        import context_policy
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'app.js').write_text(
                'export const render = () => 1;\n'
                'export const load = async (url) => fetch(url);\n'
                'export default function start() {}\n'
                'export class Panel {}\n'
                'const helper = x => x;\n', encoding='utf-8')
            (root / 'mod.py').write_text('class Thing:\n    def run(self):\n        pass\n', encoding='utf-8')
            (root / 'notes.txt').write_text('plain notes\n', encoding='utf-8')
            (root / 'styles.css').write_text('body { color: red; }\n', encoding='utf-8')
            out = context_policy.project_map(AccessPolicy(root))
            app = next(line for line in out.splitlines() if line.startswith('app.js:'))
            for name in ('render', 'load', 'start', 'Panel', 'helper'):
                self.assertIn(name, app)
            mod = next(line for line in out.splitlines() if line.startswith('mod.py:'))
            self.assertIn('Thing', mod)
            self.assertIn('run', mod)
            paths = [line.split(':', 1)[0] for line in out.splitlines() if line and not line.startswith('[')]
            self.assertIn('notes.txt', paths, 'text files are part of the project map')
            self.assertIn('styles.css', paths, 'stylesheets are part of the project map')

    def test_truncation_is_reported_instead_of_silent(self):
        import context_policy
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(context_policy, 'PROJECT_MAP_MAX_ROWS', 3):
            root = Path(tmp)
            for index in range(6):
                (root / ('f%d.py' % index)).write_text('def fn%d():\n    pass\n' % index, encoding='utf-8')
            out = context_policy.project_map(AccessPolicy(root))
            self.assertIn('[truncated:', out)
            self.assertIn('file limit 3 entries', out)
            self.assertEqual(len([line for line in out.splitlines() if line and not line.startswith('[')]), 3)

    def test_character_truncation_and_large_file_skip_are_reported(self):
        import context_policy
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(context_policy, 'PROJECT_MAP_MAX_CHARS', 10):
            root = Path(tmp)
            (root / 'long_name_for_the_map.py').write_text('def x():\n    pass\n', encoding='utf-8')
            (root / 'big.py').write_bytes(b'#' * (1024 * 1024 + 1))
            out = context_policy.project_map(AccessPolicy(root))
            self.assertIn('[truncated:', out)
            self.assertIn('output limit 10 characters', out)
            self.assertIn('1 large files over 1 MB skipped', out)


class FsSearchSkippedTests(unittest.TestCase):
    def test_large_and_binary_files_are_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'small.txt').write_text('TODO found here\n', encoding='utf-8')
            large = root / 'large.txt'
            large.write_text('TODO ' + 'x' * 3000 + '\n', encoding='utf-8')
            (root / 'binary.dat').write_bytes(b'\x00\x01TODO\x00')
            out = json.loads(pc_mcp.call('fs_search', {'contains': 'TODO', 'max_file_bytes': 1024},
                                         policy=AccessPolicy(root)))
            self.assertTrue(any(m['path'].endswith('small.txt') for m in out['matches']))
            self.assertFalse(any(m['path'].endswith('large.txt') for m in out['matches']))
            self.assertEqual(out['skipped'], {'large': 1, 'binary': 1, 'symlink': 0, 'unreadable': 0})
            # The skipped map is always present, even on a clean search.
            clean = json.loads(pc_mcp.call('fs_search', {'contains': 'TODO'}, policy=AccessPolicy(root)))
            self.assertIn('skipped', clean)
            self.assertEqual(clean['skipped']['large'], 0)
            aliased = json.loads(pc_mcp.call('fs_search', {'pattern': 'TODO'}, policy=AccessPolicy(root)))
            self.assertTrue(any(m['path'].endswith('small.txt') for m in aliased['matches']))


class StructuredFailureTests(unittest.TestCase):
    def setUp(self):
        from serve import mcp as serve_mcp
        self.serve_mcp = serve_mcp

    def test_structured_failures_are_recognized(self):
        failure = self.serve_mcp.structured_failure
        self.assertTrue(failure('web__http_request', json.dumps({'ok': False, 'status': 500})))
        self.assertFalse(failure('web__http_request', json.dumps({'ok': True, 'status': 200})))
        self.assertTrue(failure('admin__admin', json.dumps({'ok': False, 'exit_code': 1})))
        self.assertFalse(failure('admin__admin', json.dumps({'ok': True, 'active': False, 'standby': True})))
        self.assertTrue(failure('computer__window', json.dumps({'ok': False, 'error': 'focus failed'})))
        self.assertFalse(failure('computer__window', json.dumps({'ok': True, 'windows': []})))
        self.assertTrue(failure('computer__window_focus', json.dumps({'ok': False, 'error': 'focus failed'})))
        self.assertTrue(failure('pc__draft_resume', json.dumps({'ok': False, 'error': 'none'})))
        self.assertTrue(failure('pc__browser', 'Browser error: bridge went away'))
        self.assertTrue(failure('pc__browser', json.dumps({'ok': False, 'error': 'Element not found: #x'})))
        self.assertFalse(failure('pc__browser', json.dumps({'ok': True, 'clicked': True})))
        self.assertTrue(failure('autobrowser__click', json.dumps({'ok': False, 'error': 'selector not found'})))
        self.assertTrue(failure('autobrowser__wait', json.dumps({'ok': False, 'selector': '#x', 'error': 'timeout'})))
        self.assertFalse(failure('autobrowser__click', json.dumps({'ok': True, 'tag': 'a'})))
        self.assertFalse(failure('pc__browser', '=== TAB 1 ===\nurl: x\nerror: one tab failed'))
        self.assertFalse(failure('pc__browser', 'title: x\n\nBrowser error: quoted page text'))
        self.assertTrue(failure('pc__web_render', 'Check did not finish in time (timeout).'))
        self.assertTrue(failure('pc__fs_read', '[line 99 is past the end of the file, which has 3 lines. Read a valid range]'))
        self.assertFalse(failure('pc__fs_read', '1\tcontents mentioning line 99 is past the end of the file'))
        self.assertFalse(failure('pc__code_check', json.dumps({'ok': False, 'errors': ['boom']})))

    def test_hub_call_marks_structured_failure_as_error_and_keeps_text(self):
        hub = self.serve_mcp.McpHub({}, settings={'max_result_chars': 0})
        server = MagicMock()
        server.name = 'web'
        server.call.return_value = {'content': [{'type': 'text', 'text': json.dumps({'ok': False, 'status': 404})}],
                                   'isError': False}
        hub._routes = {'web__http_request': (server, 'http_request')}
        with patch('mcp_options.options', return_value={}):
            failed = hub.call('web__http_request', {})
        self.assertFalse(failed['ok'])
        self.assertTrue(failed['text'].startswith('error: '))
        self.assertIn('"status": 404', failed['text'])

        server.name = 'pc'
        server.call.return_value = {'content': [{'type': 'text', 'text': json.dumps({'ok': False, 'errors': ['boom']})}],
                                   'isError': False}
        hub._routes = {'pc__code_check': (server, 'code_check')}
        with patch('mcp_options.options', return_value={}):
            checked = hub.call('pc__code_check', {})
        self.assertTrue(checked['ok'], 'code_check findings remain a structured result, not an execution error')
        self.assertFalse(checked['text'].startswith('error: '))


if __name__ == '__main__':
    unittest.main()
