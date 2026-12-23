"""The cache choices keep the default fast and leave an explicit slower option open."""
import json
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'agent'), str(ROOT / 'tools')]

import agent  # noqa: E402
import prompt_cache  # noqa: E402
from desktop_runtime import strata_parking_configured  # noqa: E402


class SubagentCacheChoiceTests(unittest.TestCase):
    def test_local_subagents_are_hidden_unless_cache_is_safe_or_user_opts_in(self):
        functions = {'subagent': True, 'files': True}
        with patch.object(agent, 'REMOTE_ENGINE', lambda: False), \
             patch.object(agent, 'LOCAL_SUBAGENT_CACHE_OK', lambda: False):
            hidden = agent.gate_local_subagent_cache(functions, {})
            self.assertIs(hidden['subagent'], False)
            self.assertIs(functions['subagent'], True, 'the caller functions are not mutated')
            allowed = agent.gate_local_subagent_cache(
                functions, {'allow_local_subagent_cache_reset': True})
            self.assertIs(allowed['subagent'], True)
        with patch.object(agent, 'REMOTE_ENGINE', lambda: True), \
             patch.object(agent, 'LOCAL_SUBAGENT_CACHE_OK', lambda: False):
            self.assertIs(agent.gate_local_subagent_cache(functions, {})['subagent'], True)
        with patch.object(agent, 'REMOTE_ENGINE', lambda: False), \
             patch.object(agent, 'LOCAL_SUBAGENT_CACHE_OK', lambda: True):
            self.assertIs(agent.gate_local_subagent_cache(functions, {})['subagent'], True)


class WrapUpCacheChoiceTests(unittest.TestCase):
    def test_tools_stay_in_the_final_recovery_round_by_default(self):
        tools = [{'function': {'name': 'pc__fs_read'}}]
        self.assertTrue(agent.round_keeps_tools(tools, True, {}))
        self.assertTrue(agent.round_keeps_tools(tools, False, {}))
        self.assertFalse(agent.round_keeps_tools(
            tools, True, {'keep_tools_on_wrap_up': False}))
        self.assertTrue(agent.round_keeps_tools(
            tools, False, {'keep_tools_on_wrap_up': False}))
        self.assertFalse(agent.round_keeps_tools([], True, {}))


class StatelessCacheScopeTests(unittest.TestCase):
    def test_scope_is_stable_as_later_turns_are_appended(self):
        base = [{'role': 'system', 'content': 'rules'}, {'role': 'user', 'content': 'hello'}]
        grown = base + [{'role': 'assistant', 'content': 'hi'},
                        {'role': 'user', 'content': 'next'}]
        self.assertEqual(prompt_cache.stateless_cache_scope(base),
                         prompt_cache.stateless_cache_scope(grown))
        different = [base[0], {'role': 'user', 'content': 'other'}]
        self.assertNotEqual(prompt_cache.stateless_cache_scope(base),
                            prompt_cache.stateless_cache_scope(different))
        self.assertIsNone(prompt_cache.stateless_cache_scope([base[0]]))

    def test_the_scope_drives_a_stable_openai_key_for_the_same_prefix(self):
        first = [{'role': 'system', 'content': 'rules'}, {'role': 'user', 'content': 'hello'}]
        second = first + [{'role': 'assistant', 'content': 'hi'},
                          {'role': 'user', 'content': 'later'}]
        key = prompt_cache.openai_cache_key(
            'https://api.openai.com/v1', 'gpt-5.2',
            prompt_cache.stateless_cache_scope(first), 'openai')
        self.assertTrue(key.startswith('va_'))
        self.assertEqual(key, prompt_cache.openai_cache_key(
            'https://api.openai.com/v1', 'gpt-5.2',
            prompt_cache.stateless_cache_scope(second), 'openai'))


class StrataParkingTests(unittest.TestCase):
    def test_parking_is_read_from_the_launch_arguments(self):
        self.assertFalse(strata_parking_configured([]))
        self.assertFalse(strata_parking_configured(['--conversation-cache-mib', '0']))
        self.assertFalse(strata_parking_configured(['--conversation-cache-mib', 'off']))
        self.assertTrue(strata_parking_configured(['--conversation-cache-mib', '512']))
        self.assertTrue(strata_parking_configured(['--conversation-cache-mib', 'auto']))
        self.assertTrue(strata_parking_configured(['--conversation-cache-dir', 'conversations']))


class PayloadWiringTests(unittest.TestCase):
    def payload(self, **extra):
        seen = []

        def stream(payload, control):
            seen.append(payload)
            yield ('data: ' + json.dumps({'choices': [{'delta': {'content': 'ok'},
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

    def test_stateless_flag_reaches_the_engine_payload_only_when_requested(self):
        self.assertIs(self.payload(_stateless_cache_scope=True).get('_cache_stateless_scope'), True)
        self.assertNotIn('_cache_stateless_scope', self.payload())


if __name__ == '__main__':
    unittest.main()
