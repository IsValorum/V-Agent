"""Round 5 MCP fixes: alias consistency, tags for tab numbers, document maps and tools__call recovery."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent'), str(ROOT), str(ROOT / 'tests')]

import agent  # noqa: E402
import computer_mcp  # noqa: E402
import context_policy  # noqa: E402
import mcp_prompt  # noqa: E402
import pc_mcp  # noqa: E402
from access_policy import AccessPolicy  # noqa: E402


class AliasConsistencyTests(unittest.TestCase):
    def test_keyboard_action_text_and_parameter_aliases_are_normalized(self):
        norm = mcp_prompt.modern_tool_arguments
        typed = {'action': 'text', 'text': 'hola'}
        norm('computer__keyboard', typed)
        self.assertEqual(typed, {'action': 'type', 'text': 'hola'})
        pressed = {'action': 'press', 'key': 'Ctrl+L'}
        norm('computer__keyboard', pressed)
        self.assertEqual(pressed, {'action': 'key', 'keys': 'Ctrl+L'})
        implied = {'keys': 'Enter'}
        norm('computer__keyboard', implied)
        self.assertEqual(implied, {'keys': 'Enter', 'action': 'key'})
        # Direct MCP functions accept the same aliases.
        with patch.object(computer_mcp, 'keyboard_type', return_value='typed') as typed_fn:
            self.assertEqual(computer_mcp.keyboard(action='text', text='hola'), 'typed')
            typed_fn.assert_called_once_with(text='hola')
        with patch.object(computer_mcp, 'keyboard_key', return_value='keyed') as key_fn:
            self.assertEqual(computer_mcp.keyboard(action='press', text='Enter'), 'keyed')
            key_fn.assert_called_once_with(keys='Enter')

    def test_mouse_direction_aliases_match_browser_names(self):
        norm = mcp_prompt.modern_tool_arguments
        down = {'action': 'scroll', 'direction': 'bottom', 'x': 1, 'y': 2}
        norm('computer__mouse', down)
        self.assertEqual(down['direction'], 'down')
        top = {'action': 'scroll', 'direction': 'top'}
        norm('computer__mouse', top)
        self.assertEqual(top['direction'], 'up')
        with patch.object(computer_mcp, 'mouse_scroll', return_value='{"ok": true}') as scroll:
            computer_mcp.mouse(action='scroll', direction='bottom')
            scroll.assert_called_once_with(amount=-120)
            scroll.reset_mock()
            computer_mcp.mouse(action='scroll', direction='top')
            scroll.assert_called_once_with(amount=120)

    def test_browser_press_accepts_text_as_key_and_rejects_tab_strings_elsewhere(self):
        args = {'action': 'press', 'text': 'Enter', 'selector': '#x'}
        mcp_prompt.modern_tool_arguments('pc__browser', args)
        self.assertEqual(args, {'action': 'press', 'key': 'Enter', 'selector': '#x'})
        bodies = []
        def fake_local_json(path, body=None, timeout=15):
            bodies.append(body)
            return {'result': {'ok': True}}
        with patch.object(pc_mcp, '_local_json', side_effect=fake_local_json):
            pc_mcp._browser_tool({'action': 'press', 'text': 'Escape', 'selector': '#x'})
        self.assertEqual(bodies[-1]['args'].get('key'), 'Escape')
        self.assertNotIn('text', bodies[-1]['args'])
        with self.assertRaisesRegex(ValueError, 'tab is the search section'):
            pc_mcp._browser_tool({'action': 'snapshot', 'tab': 'news'})
        self.assertIn('not tab', mcp_prompt.PARAMETER_DESCRIPTIONS['pc__browser']['tab_index'])
        self.assertIn('Never a tab number', mcp_prompt.PARAMETER_DESCRIPTIONS['pc__browser']['tab'])


class ProjectMapDocumentTests(unittest.TestCase):
    def test_rtf_and_pdf_are_listed_without_symbol_scanning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'module.py').write_text('def real():\n    pass\n', encoding='utf-8')
            (root / 'notes.rtf').write_text('{\\rtf1 def fake() {}}', encoding='utf-8')
            (root / 'report.pdf').write_bytes(b'%PDF-1.4\n1 0 obj\nfunction fake()\nendobj\n')
            out = context_policy.project_map(AccessPolicy(root))
            lines = {line.split(':', 1)[0]: line for line in out.splitlines() if line and not line.startswith('[')}
            self.assertIn('module.py', lines)
            self.assertIn('real', lines['module.py'])
            self.assertEqual(lines['notes.rtf'].strip(), 'notes.rtf')
            self.assertEqual(lines['report.pdf'].strip(), 'report.pdf')


class ToolsCallRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.saved = dict(agent.DIFERIDAS)
        agent.DIFERIDAS.clear()

    def tearDown(self):
        agent.DIFERIDAS.clear()
        agent.DIFERIDAS.update(self.saved)

    def _run(self, call_args):
        todos = [{'content': 'Revisar', 'status': 'in_progress'}, {'content': 'Cerrar', 'status': 'pending'}]
        plan_schema = {'type': 'object', 'required': ['todos'], 'properties': {
            'todos': {'type': 'array', 'items': {'type': 'object'}}}}
        agent.DIFERIDAS['agent__plan'] = {'name': 'agent__plan', 'description': 'Update task plan.',
                                          'parameters': plan_schema}
        tools = [
            {'type': 'function', 'function': {'name': 'tools__call', 'description': 'Call a deferred tool.',
             'parameters': {'type': 'object', 'required': ['name', 'arguments'], 'properties': {
                 'name': {'type': 'string'}, 'arguments': {'type': 'object'}}}}},
            {'type': 'function', 'function': {'name': 'tools__search', 'description': 'Find tools.',
             'parameters': {'type': 'object', 'properties': {'query': {'type': 'string'}}}}},
        ]
        rounds = [0]
        payloads = []

        def stream(payload, control):
            rounds[0] += 1
            payloads.append(list(payload.get('messages') or []))
            if rounds[0] == 1:
                calls = [{'index': 0, 'id': 'p1', 'type': 'function',
                          'function': {'name': 'tools__call', 'arguments': json.dumps(call_args)}}]
                yield ('data: ' + json.dumps({'choices': [{'delta': {'tool_calls': calls},
                                                           'finish_reason': 'tool_calls'}]})).encode()
            else:
                yield ('data: ' + json.dumps({'choices': [{'delta': {'content': 'Plan listo.'}}]})).encode()
            yield b'data: [DONE]'

        calls = []
        def fake_plan(chat_id, args):
            calls.append((chat_id, args))
            return 'Plan actualizado.'

        class Hub:
            def routes(self):
                return {}
            def call(self, *args, **kwargs):
                raise AssertionError('plan runs natively')

        with patch.object(agent, 'VRAM_AUTO', False), \
             patch.object(agent, 'tokenizer_del_modelo', lambda _: None), \
             patch.object(agent, 'tools_for', lambda *a: tools), \
             patch.object(agent, 'engine_context', lambda *a: 8192), \
             patch.object(agent, 'engine_chat_stream', stream), \
             patch.object(agent, 'HUB', Hub()), \
             patch.object(agent.PROJECTS, 'workspace', lambda *a: AccessPolicy(Path(tempfile.gettempdir()))), \
             patch('planning_tools.plan', side_effect=fake_plan):
            events = list(agent._run_chat_stream({'model': 'test', 'conversation_id': 'c-plan',
                'messages': [{'role': 'user', 'content': 'Organiza el plan'}], 'rounds': 4}))
        results = [e for e in events if e.get('type') == 'tool_result']
        return results, calls, todos

    def test_marker_inside_arguments_restores_the_dropped_tool_name(self):
        todos = [{'content': 'Revisar', 'status': 'in_progress'}, {'content': 'Cerrar', 'status': 'pending'}]
        args = {'arguments': json.dumps({'todos': todos}) + '\n<parameter=name>\nagent__plan'}
        results, calls, _ = self._run(args)
        self.assertEqual(len(calls), 1, results)
        self.assertEqual(calls[0][1]['todos'], todos)
        self.assertTrue(results[0]['ok'])
        self.assertNotIn('(empty)', results[0]['result'])

    def test_flat_arguments_without_name_are_inferred_only_when_unique(self):
        todos = [{'content': 'Revisar', 'status': 'in_progress'}]
        results, calls, _ = self._run({'todos': todos})
        self.assertEqual(len(calls), 1, results)
        self.assertTrue(results[0]['ok'])

    def test_missing_or_ambiguous_name_gives_a_clear_error_not_empty(self):
        results, calls, _ = self._run({'arguments': '{}'})
        self.assertEqual(calls, [])
        self.assertFalse(results[0]['ok'])
        self.assertIn('tools__call needs "name"', results[0]['result'])
        self.assertNotIn('(empty)', results[0]['result'])


if __name__ == '__main__':
    unittest.main()
