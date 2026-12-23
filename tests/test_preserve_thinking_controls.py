"""The preserve_thinking switch reaches the engine and is kept per model."""
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))
import agent
import mcp_prompt
import pc_mcp
from model_preferences import ModelPreferences
from thinking_policy import apply as apply_thinking
from thinking_policy import inspect_template


class PreserveThinkingPayloadTests(unittest.TestCase):
    def payload(self, **extra):
        seen = []

        def stream(payload, control):
            seen.append(payload)
            yield ('data: ' + json.dumps({'choices': [{'delta': {'content': 'Complete'},
                                                        'finish_reason': 'stop'}]})).encode()
            yield b'data: [DONE]'

        body = {'model': 'test', 'messages': [{'role': 'user', 'content': 'Hello'}], **extra}
        with ExitStack() as stack:
            for name, value in [('VRAM_AUTO', False), ('tokenizer_del_modelo', lambda _: None),
                                ('tools_for', lambda *args: []), ('engine_context', lambda *args: 8192),
                                ('engine_chat_stream', stream)]:
                stack.enter_context(patch.object(agent, name, value))
            list(agent._run_chat_stream(body))
        return seen[0]

    def test_the_switch_is_sent_to_the_engine_and_defaults_to_on(self):
        # With no reasoning replayed, the template still renders its empty think wrapper,
        # which keeps the bytes stable between turns. The current-turn option asks for the
        # old behaviour and therefore keeps the template flag off.
        self.assertIs(self.payload(preserve_thinking=False)['chat_template_kwargs']['preserve_thinking'], True)
        self.assertIs(self.payload(preserve_thinking=False, keep_current_thinking=True)['chat_template_kwargs']['preserve_thinking'], False)
        self.assertIs(self.payload(preserve_thinking=True)['chat_template_kwargs']['preserve_thinking'], True)
        self.assertIs(self.payload()['chat_template_kwargs']['preserve_thinking'], True)

    def test_the_switch_drops_older_reasoning_from_the_payload(self):
        messages = [{'role': 'user', 'content': 'first'},
                    {'role': 'assistant', 'content': 'answer', 'reasoning_content': 'old thought'},
                    {'role': 'user', 'content': 'second'},
                    {'role': 'assistant', 'content': '', 'reasoning_content': 'current thought'}]
        out = self.payload(messages=messages, preserve_thinking=False)['messages']
        self.assertFalse(any('reasoning_content' in m for m in out if m.get('role') == 'assistant'))

    def test_keeping_current_thinking_stays_available_as_an_explicit_choice(self):
        messages = [{'role': 'user', 'content': 'first'},
                    {'role': 'assistant', 'content': 'answer', 'reasoning_content': 'old thought'},
                    {'role': 'user', 'content': 'second'},
                    {'role': 'assistant', 'content': '', 'reasoning_content': 'current thought'}]
        out = self.payload(messages=messages, preserve_thinking=False, keep_current_thinking=True)['messages']
        assistant = next(m for m in out if m.get('role') == 'assistant' and m.get('content') == 'answer')
        self.assertNotIn('reasoning_content', assistant)
        self.assertEqual(out[-1]['reasoning_content'], 'current thought')

    def test_reasoning_free_payload_keeps_the_turn_prefix(self):
        messages = [{'role': 'user', 'content': 'first'},
                    {'role': 'assistant', 'content': 'answer', 'reasoning_content': 'old thought'},
                    {'role': 'user', 'content': 'second'},
                    {'role': 'assistant', 'content': '', 'reasoning_content': 'current thought'}]
        first = self.payload(messages=messages, preserve_thinking=False)
        second_messages = first['messages'][1:] + [{'role': 'assistant', 'content': 'done'},
                                                  {'role': 'user', 'content': 'third'}]
        second = self.payload(messages=second_messages, preserve_thinking=False)
        self.assertEqual(second['messages'][:len(first['messages'])], first['messages'])
        self.assertEqual(second['chat_template_kwargs']['preserve_thinking'], True)

    def test_strip_older_reasoning_keeps_the_current_turn(self):
        messages = [{'role': 'user', 'content': 'first'},
                    {'role': 'assistant', 'content': 'answer', 'reasoning_content': 'old thought'},
                    {'role': 'user', 'content': 'second'},
                    {'role': 'assistant', 'content': '', 'reasoning_content': 'current thought'}]
        out = agent.strip_older_reasoning(messages)
        self.assertNotIn('reasoning_content', out[1])
        self.assertEqual(out[3]['reasoning_content'], 'current thought')
        self.assertEqual(messages[1]['reasoning_content'], 'old thought')

    def test_boolean_is_saved_per_model(self):
        with tempfile.TemporaryDirectory() as folder:
            prefs = ModelPreferences(Path(folder) / 'prefs.json')
            prefs.save('model-a', {'preserve_thinking': False})
            prefs.save('model-b', {'preserve_thinking': True})
            self.assertIs(prefs.records['model-a']['preserve_thinking'], False)
            self.assertIs(prefs.records['model-b']['preserve_thinking'], True)
            self.assertIs(prefs._from_other_engine('rust--model-a')['preserve_thinking'], False)
            with self.assertRaises(ValueError):
                prefs.save('model-a', {'preserve_thinking': 'false'})

    def test_thinking_policy_does_not_drop_the_flag(self):
        info = inspect_template('{% if enable_thinking is defined and enable_thinking %}think{% endif %}')
        payload = {'chat_template_kwargs': {'preserve_thinking': False, 'enable_thinking': True}}
        apply_thinking(payload, 'high', info)
        self.assertIs(payload['chat_template_kwargs']['preserve_thinking'], False)

    def test_max_edits_is_in_the_compact_description_and_schema(self):
        self.assertIn('up to 12 per call', mcp_prompt.DESCRIPTIONS['pc__fs_edit'])
        tool = next(t for t in pc_mcp.TOOLS if t['name'] == 'fs_edit')
        self.assertIn('up to 12 per call', tool['description'])
        self.assertEqual(tool['inputSchema']['properties']['edits']['maxItems'], 12)


if __name__ == '__main__':
    unittest.main()
