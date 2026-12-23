"""Cache-friendly prompt stability, adaptive provider cache tiers and continuous learning."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'agent')]
if 'STRATA_AGENT_DATA' not in os.environ:
    import atexit
    os.environ['STRATA_AGENT_DATA'] = tempfile.mkdtemp(prefix='va-cache-test-')
    atexit.register(shutil.rmtree, os.environ['STRATA_AGENT_DATA'], True)

import agent  # noqa: E402
import instructions  # noqa: E402
import prompt_cache as pc  # noqa: E402
from remote_protocols import claude_payload, openai_payload  # noqa: E402


def tool(name, description=''):
    return {'type': 'function', 'function': {'name': name, 'description': description,
                                             'parameters': {'type': 'object', 'properties': {}}}}


class PromptCacheModuleTests(unittest.TestCase):
    def test_system_prompt_cache_freezes_rebuilds_and_evicts(self):
        cache = pc.SystemPromptCache(2)
        calls = []

        def build():
            calls.append(1)
            return 'SYSTEM', {'a': 'a: first'}, 'STATIC'

        first = cache.get_or_build('chat-1', 'sig-1', build)
        again = cache.get_or_build('chat-1', 'sig-1', build)
        self.assertIs(first, again)
        self.assertEqual(len(calls), 1)
        self.assertEqual((first['text'], first['skills'], first['prefix']), ('SYSTEM', {'a': 'a: first'}, 'STATIC'))
        rebuilt = cache.get_or_build('chat-1', 'sig-2', build)
        self.assertIsNot(rebuilt, first)
        self.assertEqual(len(calls), 2)
        cache.get_or_build('chat-2', 'sig', lambda: ('S2', {}))
        cache.get_or_build('chat-3', 'sig', lambda: ('S3', {}))
        self.assertEqual(len(cache), 2)
        self.assertIsNone(cache.get('chat-1'))
        cache.invalidate('chat-2')
        self.assertIsNone(cache.get('chat-2'))
        cache.invalidate()
        self.assertEqual(len(cache), 0)

    def test_frozen_snapshot_survives_a_core_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'prompt-snapshots.json'
            first = pc.SystemPromptCache(4, path)
            initial = first.get_or_build('persisted-chat', 'sig', lambda: ('SYSTEM BYTES', {'s': 'line'}, 'PREFIX'),
                                         meta={'settings': 'S', 'instructions': 'I'})
            self.assertEqual(initial['text'], 'SYSTEM BYTES')
            self.assertTrue(path.is_file())
            second = pc.SystemPromptCache(4, path)
            loaded = second.get('persisted-chat')
            self.assertEqual((loaded['text'], loaded['skills'], loaded['prefix'], loaded['meta']),
                             ('SYSTEM BYTES', {'s': 'line'}, 'PREFIX', {'settings': 'S', 'instructions': 'I'}))
            def fail():
                raise AssertionError('a persisted snapshot must not be rebuilt')
            self.assertIs(second.get_or_build('persisted-chat', 'sig', fail), loaded)
            second.invalidate('persisted-chat')
            self.assertIsNone(pc.SystemPromptCache(4, path).get('persisted-chat'))

    def test_skills_index_delta_notes_and_announcement_roundtrip(self):
        base = pc.parse_skills_index('## Skills\nGuide\n- deploy: Deploy the app\n')
        self.assertEqual(base, {'deploy': 'deploy: Deploy the app'})
        current = pc.parse_skills_index('## Skills\n- deploy: Deploy the app\n- tests: Run the tests\n')
        note = pc.skills_change_note([], base, current)
        self.assertTrue(note.startswith('System note: this chat\'s skill list changed'))
        self.assertIn('tests: Run the tests', note)
        self.assertNotIn('deploy', note)
        announced = {'role': 'user', 'content': 'hola\n\n[' + note + ']'}
        self.assertEqual(pc.announced_skills_delta([announced]), (frozenset({'tests'}), frozenset()))
        self.assertIsNone(pc.skills_change_note([announced], base, current))
        # A later change states the full difference from the frozen prompt, not only the newest skill.
        both = pc.parse_skills_index('## Skills\n- deploy: Deploy\n- tests: Run\n- images: Edit images\n')
        fuller = pc.skills_change_note([announced], base, both)
        self.assertIn('tests: Run', fuller)
        self.assertIn('images: Edit images', fuller)
        # Back to the frozen baseline after a note announced an addition: one accuracy-restoring note, then silence.
        restore = pc.skills_change_note([announced], base, base)
        self.assertIn('current again', restore)
        restored = {'role': 'user', 'content': 'hola\n\n[' + restore + ']'}
        self.assertEqual(pc.announced_skills_delta([restored]), (frozenset(), frozenset()))
        self.assertIsNone(pc.skills_change_note([restored], base, base))
        # Removal against the frozen index.
        removed = pc.skills_change_note([], current, base)
        self.assertIn('Skills no longer available: tests', removed)
        # Multimodal content: notes travel as text parts next to images.
        parts = {'role': 'user', 'content': [{'type': 'text', 'text': 'hola\n\n[' + note + ']'},
                                             {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,YQ=='}}]}
        self.assertEqual(pc.announced_skills_delta([parts]), (frozenset({'tests'}), frozenset()))

    def test_skills_delta_tracks_removals_and_changed_descriptions(self):
        base = pc.parse_skills_index('## Skills\n- deploy: Deploy the app\n')
        added = pc.parse_skills_index('## Skills\n- deploy: Deploy the app\n- tests: Run tests\n')
        note = pc.skills_change_note([], base, added)
        echoed = {'role': 'user', 'content': 'hi\n\n[' + note + ']'}

        # A skill added after the freeze must also be announced when it later disappears.
        empty_note = pc.skills_change_note([echoed], base, {})
        self.assertIn('Skills no longer available: deploy, tests', empty_note)

        # Removing a baseline skill and re-adding it must announce it as available again.
        removed_note = pc.skills_change_note([], base, {})
        removed_echo = {'role': 'user', 'content': 'hi\n\n[' + removed_note + ']'}
        current = pc.parse_skills_index('## Skills\n- deploy: Deploy it again\n- images: Edit images\n')
        readded = pc.skills_change_note([removed_echo], base, current)
        self.assertIn('deploy: Deploy it again', readded)
        self.assertIn('images: Edit images', readded)

        # A changed description is a real change even when the skill name stays the same.
        changed = pc.parse_skills_index('## Skills\n- deploy: Deploy with tests\n')
        update = pc.skills_change_note([], base, changed)
        self.assertIn('Skills updated:', update)
        self.assertIn('deploy: Deploy with tests', update)
        update_echo = {'role': 'user', 'content': 'hi\n\n[' + update + ']'}
        self.assertIsNone(pc.skills_change_note([update_echo], base, changed))

    def test_adaptive_cache_tier_and_route_clamps(self):
        tracker = pc.PromptCacheSessionTracker()
        base = dict(configured='auto', source=None, provider_preset='anthropic',
                    base_url='https://api.anthropic.com/v1', model='claude-sonnet-4')
        self.assertEqual(tracker.ttl_for('chat', now=1000.0, **base), '5m')
        self.assertEqual(tracker.ttl_for('chat', now=1299.0, **base), '5m')  # the 5m entry was just refreshed
        self.assertEqual(tracker.ttl_for('chat', now=1300.0, **base), '5m')
        self.assertEqual(tracker.ttl_for('chat', now=1599.0, **base), '5m')  # 299 s after the touch at 1300
        self.assertEqual(tracker.ttl_for('chat', now=1900.0, **base), '1h')  # a real pause of 5 minutes upgrades
        self.assertEqual(tracker.ttl_for('chat', now=1910.0, **base), '1h')
        # OpenRouter supports the 1h tier too; unknown routes stay at 5m unless pinned.
        or_route = dict(base, base_url='https://openrouter.ai/api/v1')
        self.assertEqual(tracker.ttl_for('or-chat', now=0, **or_route), '5m')
        self.assertEqual(tracker.ttl_for('or-chat', now=400, **or_route), '1h')
        unknown = dict(base, base_url='https://proxy.example/v1')
        self.assertEqual(tracker.ttl_for('proxy-chat', now=0, **unknown), '5m')
        self.assertEqual(tracker.ttl_for('proxy-chat', now=9999, **unknown), '5m')
        # Qwen/Alibaba routes reject 1h even when pinned explicitly.
        self.assertEqual(tracker.ttl_for('q', configured='1h', base_url='https://api.anthropic.com/v1',
                                         model='Qwen/Qwen3-4B'), '5m')
        self.assertEqual(pc.clamp_cache_ttl('1h', model='qwen3', base_url='https://dashscope.aliyuncs.com'), '5m')
        # Machine-paced runs never upgrade under auto.
        for source in ('scheduled', 'cron', 'oneshot', 'subagent'):
            engine_tracker = pc.PromptCacheSessionTracker()
            self.assertEqual(engine_tracker.ttl_for('job', now=0, **{**base, 'source': source}), '5m')
            self.assertEqual(engine_tracker.ttl_for('job', now=9999, **{**base, 'source': source}), '5m')
        # Explicit pins, missing conversation and a route change resetting the tier.
        self.assertEqual(tracker.ttl_for('pin', configured='1h', base_url='https://api.anthropic.com/v1',
                                         model='claude-sonnet-4'), '1h')
        self.assertEqual(tracker.ttl_for('pin2', configured='5m', base_url='https://api.anthropic.com/v1',
                                         model='claude-sonnet-4'), '5m')
        self.assertEqual(tracker.ttl_for(None, now=0, **base), '5m')
        tracker.ttl_for('route', now=0, configured='auto', base_url='https://api.anthropic.com/v1', model='a')
        self.assertEqual(tracker.ttl_for('route', now=400, configured='auto',
                                         base_url='https://api.anthropic.com/v1', model='a'), '1h')
        self.assertEqual(tracker.ttl_for('route', now=800, configured='auto',
                                         base_url='https://api.anthropic.com/v1', model='b'), '5m')

    def test_openai_cache_key_only_for_official_reasoning_models(self):
        key = pc.openai_cache_key('https://api.openai.com/v1', 'gpt-5.2', 'conv-1')
        self.assertTrue(key and key.startswith('va_') and len(key) <= 64)
        self.assertEqual(key, pc.openai_cache_key('https://api.openai.com/v1', 'gpt-5.2', 'conv-1'))
        self.assertNotEqual(key, pc.openai_cache_key('https://api.openai.com/v1', 'gpt-5.2', 'conv-2'))
        self.assertIsNotNone(pc.openai_cache_key('https://api.openai.com/v1', 'o3-mini', 'conv-1'))
        self.assertIsNone(pc.openai_cache_key('https://api.openai.com/v1', 'gpt-4o', 'conv-1'))
        self.assertIsNone(pc.openai_cache_key('https://openrouter.ai/api/v1', 'gpt-5', 'conv-1'))
        self.assertIsNone(pc.openai_cache_key('https://api.openai.com/v1', 'gpt-5', ''))
        self.assertIsNone(pc.openai_cache_key('https://api.openai.com/v1', 'gpt-5', None))

    def test_claude_payload_static_prefix_split_and_ttl(self):
        static = 'V-Agent rules\nTools and reply style'
        volatile = '## Skills\n- deploy: Deploy the app'
        payload = {'model': 'claude-test', 'tools': [{'function': {'name': 'f', 'parameters': {'type': 'object'}}}],
                   'messages': [{'role': 'system', 'content': static + '\n\n' + volatile},
                                {'role': 'user', 'content': 'a'}, {'role': 'assistant', 'content': 'b'},
                                {'role': 'user', 'content': 'c'}, {'role': 'assistant', 'content': 'd'},
                                {'role': 'user', 'content': 'e'}]}
        body = claude_payload(payload, '2026-10-21', None, prompt_cache=True, cache_ttl='1h',
                              static_system_prefix=static)
        marker = {'type': 'ephemeral', 'ttl': '1h'}
        self.assertEqual(len(body['system']), 2)
        self.assertEqual(body['system'][0], {'type': 'text', 'text': static, 'cache_control': marker})
        self.assertEqual(body['system'][1]['text'], '\n\n' + volatile)
        self.assertEqual(body['system'][1]['cache_control'], marker)
        self.assertEqual(body['system'][0]['text'] + body['system'][1]['text'], static + '\n\n' + volatile)
        marked = ['cache_control' in message['content'][-1] for message in body['messages']]
        self.assertFalse(any(marked[:-2]))
        self.assertTrue(all(marked[-2:]))
        total = sum('cache_control' in block for block in
                    [*body['system'], *[part for message in body['messages'] for part in message['content']]])
        self.assertEqual(total, 4)
        # Default tier keeps the plain ephemeral marker; a whole-prefix or blank-tail split falls back.
        plain_tier = claude_payload(payload, '2026-10-21', None, prompt_cache=True, static_system_prefix=static)
        self.assertEqual(plain_tier['system'][0]['cache_control'], {'type': 'ephemeral'})
        whole = claude_payload(payload, '2026-10-21', None, prompt_cache=True,
                               static_system_prefix=static + '\n\n' + volatile)
        self.assertEqual(len(whole['system']), 1)
        blank_tail = claude_payload({'model': 'claude-test', 'tools': payload['tools'],
                                     'messages': [{'role': 'system', 'content': 'rules\n\n   '},
                                                  {'role': 'user', 'content': 'a'}, {'role': 'assistant', 'content': 'b'},
                                                  {'role': 'user', 'content': 'c'}]},
                                    '2026-10-21', None, prompt_cache=True, static_system_prefix='rules')
        self.assertEqual(len(blank_tail['system']), 1)
        # One-shot requests (no tools, one user turn) never pay a cache write, even with a 1h marker.
        one = claude_payload({'model': 'claude-test', 'messages': [{'role': 'system', 'content': 'rules'},
                                                                  {'role': 'user', 'content': 'summarize'}]},
                             '2026-10-21', None, prompt_cache=True, cache_ttl='1h', static_system_prefix='rules')
        self.assertNotIn('cache_control', json.dumps(one))

    def test_openai_payload_cache_key_passthrough(self):
        body = openai_payload({'model': 'gpt-5.2', 'messages': [{'role': 'user', 'content': 'hi'}]},
                              'https://api.openai.com/v1', prompt_cache_key='va_key')
        self.assertEqual(body['prompt_cache_key'], 'va_key')
        plain = openai_payload({'model': 'gpt-5.2', 'messages': [{'role': 'user', 'content': 'hi'}]},
                               'https://api.openai.com/v1')
        self.assertNotIn('prompt_cache_key', plain)


class AgentLearningTests(unittest.TestCase):
    def test_learning_rule_and_periodic_notes(self):
        self.assertEqual(agent.learning_rule(False, False, False), '')
        manual = agent.learning_rule(False, True, True)
        self.assertIn('Call memory__save or skills__skill (action \'save\') only when', manual)
        self.assertIn("memory__save or skills__skill (action 'save')", manual)
        skills_only = agent.learning_rule(False, True, False)
        self.assertIn("Call skills__skill (action 'save') only when", skills_only)
        self.assertNotIn('memory__save', skills_only)
        memory_only = agent.learning_rule(False, False, True)
        self.assertIn('Call memory__save only when', memory_only)
        self.assertNotIn('skills__skill', memory_only)
        both = agent.learning_rule(True, True, True)
        self.assertIn('Learning.', both)
        self.assertIn("skills__skill (action 'save')", both)
        self.assertIn('memory__save', both)
        self.assertNotIn('memory__save', agent.learning_rule(True, True, False))
        self.assertNotIn('skills__skill', agent.learning_rule(True, False, True))

        def calls(*names):
            return [{'id': f'c{i}', 'type': 'function', 'function': {'name': name, 'arguments': '{}'}}
                    for i, name in enumerate(names)]

        complex_turn = [{'role': 'user', 'content': 'first'},
                        {'role': 'assistant', 'content': '', 'tool_calls': calls(*['pc__fs_read'] * 6)},
                        {'role': 'user', 'content': 'next'}]
        self.assertEqual(agent.learning_notes(complex_turn, skills_on=True, memory_on=False),
                         [agent.LEARNING_SKILL_NOTE])
        short_turn = [{'role': 'user', 'content': 'first'},
                      {'role': 'assistant', 'content': '', 'tool_calls': calls(*['pc__fs_read'] * 5)},
                      {'role': 'user', 'content': 'next'}]
        self.assertEqual(agent.learning_notes(short_turn, skills_on=True, memory_on=False), [])
        saved = [{'role': 'user', 'content': 'first'},
                 {'role': 'assistant', 'content': '', 'tool_calls': calls(*['pc__fs_read'] * 5, 'skills__save')},
                 {'role': 'user', 'content': 'next'}]
        self.assertEqual(agent.learning_notes(saved, skills_on=True, memory_on=False), [])
        ten_turns = [{'role': 'user', 'content': f'turn {i}'} for i in range(10)]
        self.assertEqual(agent.learning_notes(ten_turns[:9], skills_on=False, memory_on=True), [])
        self.assertEqual(agent.learning_notes(ten_turns, skills_on=False, memory_on=True),
                         [agent.LEARNING_MEMORY_NOTE])

    def test_tools_for_follows_the_memory_and_history_switches(self):
        class Hub:
            def wait(self, *args):
                pass

            def openai_tools(self):
                return [tool('memory__save', 'notes'), tool('memory__search_sessions', 'search'),
                        tool('memory__read_session', 'read'), tool('pc__fs_read', 'read')]

        class Options:
            def get(self):
                return {'tools': {'defer': False}}

        with patch.object(agent, 'HUB', Hub()), patch('mcp_options.OPTIONS', Options()), \
             patch.object(agent.memory_store, 'has_enabled', return_value=False):
            pick = lambda functions: [item['function']['name']
                                      for item in agent.tools_for(functions, 'balanced')]
            memory_on = pick({'files': True, 'memory': True})
            memory_off = pick({'files': True, 'memory': False})
            history_on = pick({'files': True, 'memory': True, 'history': True})
            default = pick({'files': True})
        self.assertIn('memory__save', memory_on)
        self.assertNotIn('memory__search_sessions', memory_on)
        self.assertNotIn('memory__save', memory_off)
        self.assertNotIn('memory__save', default)
        self.assertIn('memory__search_sessions', history_on)
        self.assertIn('memory__read_session', history_on)
        self.assertIn('pc__fs_read', history_on)


class ChatStreamCacheTests(unittest.TestCase):
    def setUp(self):
        # Each stream test owns its persistent snapshot file; the global cache otherwise shares
        # DATA_ROOT and a previous test run could leave a frozen prompt for a reused chat id.
        self.snapshots = tempfile.TemporaryDirectory()
        self.addCleanup(self.snapshots.cleanup)
        agent.prompt_cache.SYSTEM_PROMPTS.bind_file(Path(self.snapshots.name) / 'prompt-snapshots.json')
        agent.invalidate_prompt_cache()

    def tearDown(self):
        agent.invalidate_prompt_cache()

    @classmethod
    def tearDownClass(cls):
        agent.prompt_cache.SYSTEM_PROMPTS.bind_file(None)

    def _run(self, body, insights):
        """Run one _run_chat_stream turn with a scripted engine and return its events and payload."""
        captured = []

        def stream(payload, control):
            captured.append(payload)
            line = {'choices': [{'delta': {'content': 'ok'}, 'finish_reason': 'stop'}]}
            yield ('data: ' + json.dumps(line)).encode()
            yield b'data: [DONE]'

        with patch.object(agent, 'VRAM_AUTO', False), \
             patch.object(agent, 'tokenizer_del_modelo', lambda _: None), \
             patch.object(agent, 'tools_for', lambda *a, **k: insights.get('tools', [])), \
             patch.object(agent, 'engine_context', lambda *a: 32768), \
             patch.object(agent, 'engine_chat_stream', stream), \
             patch.object(agent.skills_store, 'prompt_index', side_effect=lambda *a, **k: insights.get('skills', '')), \
             patch.object(agent.memory_store, 'prompt_section', side_effect=lambda *a, **k: insights.get('memory', '')), \
             patch.object(agent.memory_store, 'has_enabled', side_effect=lambda: bool(insights.get('memory'))):
            events = list(agent._run_chat_stream(body))
        return events, captured[-1]

    def test_frozen_system_prompt_and_skill_delta_notes(self):
        insights = {'skills': '## Skills\n- alpha: First skill', 'memory': '', 'tools': []}
        functions = {'skills': True, 'memory': False, 'date': False}
        first_events, first = self._run({
            'model': 'test', 'conversation_id': 'cache-skill-chat', 'agent_profile': 'balanced',
            'permission_mode': 'run', 'functions': functions, 'learning': False,
            'messages': [{'role': 'user', 'content': 'first'}]}, insights)
        system_first = first['messages'][0]['content']
        self.assertIn('alpha: First skill', system_first)
        self.assertTrue(first.get('_cache_static_prefix'))
        self.assertNotIn('First skill', first['_cache_static_prefix'])
        self.assertTrue(system_first.startswith(first['_cache_static_prefix']))
        self.assertFalse(any(e.get('type') == 'prompt_suffix' for e in first_events))

        insights['skills'] = '## Skills\n- alpha: First skill\n- beta: Second skill'
        second_events, second = self._run({
            'model': 'test', 'conversation_id': 'cache-skill-chat', 'agent_profile': 'balanced',
            'permission_mode': 'run', 'functions': functions, 'learning': False,
            'messages': [{'role': 'user', 'content': 'first'}, {'role': 'assistant', 'content': 'ok'},
                         {'role': 'user', 'content': 'second'}]}, insights)
        # The system prompt stays byte-identical; the new skill arrives on the latest user message.
        self.assertEqual(second['messages'][0]['content'], system_first)
        self.assertIn('beta: Second skill', second['messages'][-1]['content'])
        suffix = next(e['text'] for e in second_events if e.get('type') == 'prompt_suffix')
        self.assertIn('beta: Second skill', suffix)
        self.assertIn('System note: this chat\'s skill list changed', suffix)

        # Next turn the transcript already carries that note: no duplicate note is staged.
        insights['skills'] = '## Skills\n- alpha: First skill\n- beta: Second skill'
        third_events, third = self._run({
            'model': 'test', 'conversation_id': 'cache-skill-chat', 'agent_profile': 'balanced',
            'permission_mode': 'run', 'functions': functions, 'learning': False,
            'messages': [{'role': 'user', 'content': 'first'}, {'role': 'assistant', 'content': 'ok'},
                         {'role': 'user', 'content': 'second' + suffix}, {'role': 'assistant', 'content': 'ok'},
                         {'role': 'user', 'content': 'third'}]}, insights)
        self.assertEqual(third['messages'][0]['content'], system_first)
        self.assertEqual(third['messages'][-1]['content'], 'third')
        self.assertFalse(any(e.get('type') == 'prompt_suffix' for e in third_events))

    def test_memory_updates_stay_frozen_until_invalidation(self):
        memory_tool = [tool('memory__save', 'notes')]
        insights = {'skills': '', 'memory': 'Agent memory:\n- likes tea', 'tools': memory_tool}
        functions = {'skills': False, 'memory': True, 'date': False}
        body = {'model': 'test', 'conversation_id': 'cache-memory-chat', 'agent_profile': 'balanced',
                'permission_mode': 'run', 'functions': functions, 'learning': False}
        _, first = self._run({**body, 'messages': [{'role': 'user', 'content': 'one'}]}, insights)
        self.assertIn('likes tea', first['messages'][0]['content'])
        insights['memory'] = 'Agent memory:\n- likes coffee'
        _, second = self._run({**body, 'messages': [{'role': 'user', 'content': 'one'},
                                                    {'role': 'assistant', 'content': 'ok'},
                                                    {'role': 'user', 'content': 'two'}]}, insights)
        self.assertEqual(second['messages'][0]['content'], first['messages'][0]['content'])
        self.assertNotIn('likes coffee', second['messages'][0]['content'])
        agent.invalidate_prompt_cache('cache-memory-chat')
        _, third = self._run({**body, 'messages': [{'role': 'user', 'content': 'one'},
                                                   {'role': 'assistant', 'content': 'ok'},
                                                   {'role': 'user', 'content': 'two'}]}, insights)
        self.assertIn('likes coffee', third['messages'][0]['content'])

    def test_first_memory_note_does_not_rebuild_the_frozen_system(self):
        memory_tool = [tool('memory__save', 'notes')]
        insights = {'skills': '', 'memory': '', 'tools': memory_tool}
        functions = {'skills': False, 'memory': True, 'date': False}
        body = {'model': 'test', 'conversation_id': 'cache-first-memory', 'agent_profile': 'balanced',
                'permission_mode': 'run', 'functions': functions, 'learning': False}
        self.addCleanup(agent.invalidate_prompt_cache, 'cache-first-memory')
        _, first = self._run({**body, 'messages': [{'role': 'user', 'content': 'one'}]}, insights)
        insights['memory'] = 'Agent memory:\n- likes tea'
        _, second = self._run({**body, 'messages': [{'role': 'user', 'content': 'one'},
                                                    {'role': 'assistant', 'content': 'ok'},
                                                    {'role': 'user', 'content': 'two'}]}, insights)
        self.assertEqual(second['messages'][0]['content'], first['messages'][0]['content'])
        self.assertNotIn('likes tea', second['messages'][0]['content'])

    def test_date_changes_and_tool_schemas_keep_the_conversation_prefix(self):
        insights = {'skills': '', 'memory': '', 'tools': [tool('pc__fs_read', 'read a file')]}
        functions = {'files': True, 'date': True}
        body = {'model': 'test', 'conversation_id': 'cache-date-prefix', 'agent_profile': 'balanced',
                'permission_mode': 'run', 'functions': functions, 'learning': False}
        self.addCleanup(agent.invalidate_prompt_cache, 'cache-date-prefix')
        with patch.object(agent, 'date_line', side_effect=['[date one]', '[date two]', '[date three]']):
            _, first = self._run({**body, 'messages': [{'role': 'user', 'content': 'first'}]}, insights)
            self.assertIn('[date one]', first['messages'][-1]['content'])
            carry = first['messages'][1:] + [{'role': 'assistant', 'content': 'ok'},
                                             {'role': 'user', 'content': 'second'}]
            _, second = self._run({**body, 'messages': carry}, insights)
            self.assertEqual(second['messages'][:len(first['messages'])], first['messages'])
            self.assertEqual(second['tools'], first['tools'])
            self.assertIn('[date one]', second['messages'][1]['content'])
            self.assertNotIn('[date two]', second['messages'][1]['content'])
            self.assertIn('[date two]', second['messages'][-1]['content'])
            carry = second['messages'][1:] + [{'role': 'assistant', 'content': 'ok'},
                                              {'role': 'user', 'content': 'third'}]
            _, third = self._run({**body, 'messages': carry}, insights)
            self.assertEqual(third['messages'][:len(second['messages'])], second['messages'])
            self.assertEqual(third['tools'], first['tools'])
            self.assertIn('[date three]', third['messages'][-1]['content'])

    def test_learning_enabled_sends_rule_and_nudges_on_complex_turn(self):
        insights = {'skills': '## Skills\n- alpha: First skill', 'memory': '', 'tools': []}
        calls = [{'id': f'c{i}', 'type': 'function', 'function': {'name': 'pc__fs_read', 'arguments': '{}'}}
                 for i in range(6)]
        events, payload = self._run({
            'model': 'test', 'conversation_id': 'cache-learning-chat', 'agent_profile': 'balanced',
            'permission_mode': 'run', 'functions': {'skills': True, 'memory': False, 'date': False},
            'learning': True,
            'messages': [{'role': 'user', 'content': 'first'},
                         {'role': 'assistant', 'content': '', 'tool_calls': calls},
                         {'role': 'user', 'content': 'follow-up'}]}, insights)
        self.assertIn('Learning. ', payload['messages'][0]['content'])
        self.assertIn("skills__skill (action 'save'", payload['messages'][-1]['content'])
        suffix = next(e['text'] for e in events if e.get('type') == 'prompt_suffix')
        self.assertIn('reusable procedure', suffix)

    def test_changed_stable_instructions_append_without_rewriting_the_cached_system(self):
        chat_id = 'cache-instructions-chat'
        self.addCleanup(agent.invalidate_prompt_cache, chat_id)
        agent.invalidate_prompt_cache(chat_id)
        insights = {'skills': '', 'memory': '', 'tools': []}
        functions = {'skills': False, 'memory': False, 'date': False}
        text = {'value': 'Project instructions (AGENTS.md):\nOLD RULE'}
        with patch.object(instructions, 'prompt_section', lambda *a, **k: text['value']):
            _, first = self._run({'model': 'test', 'conversation_id': chat_id, 'agent_profile': 'balanced',
                                  'permission_mode': 'run', 'functions': functions, 'learning': False,
                                  'messages': [{'role': 'user', 'content': 'first'}]}, insights)
            system_first = first['messages'][0]['content']
            self.assertIn('OLD RULE', system_first)
            text['value'] = 'Project instructions (AGENTS.md):\nNEW RULE'
            second_events, second = self._run({'model': 'test', 'conversation_id': chat_id,
                                                'agent_profile': 'balanced', 'permission_mode': 'run',
                                                'functions': functions, 'learning': False,
                                                'messages': [{'role': 'user', 'content': 'first'},
                                                             {'role': 'assistant', 'content': 'ok'},
                                                             {'role': 'user', 'content': 'second'}]}, insights)
            self.assertEqual(second['messages'][0]['content'], system_first, 'the provider prefix stays frozen')
            suffix = next(e['text'] for e in second_events if e.get('type') == 'prompt_suffix')
            self.assertIn('NEW RULE', suffix)
            self.assertIn(agent.INSTRUCTIONS_CHANGED_PREFIX, suffix)
            self.assertEqual(second['messages'][1], {'role': 'user', 'content': 'first'})
            self.assertIn('NEW RULE', second['messages'][-1]['content'])
            # A client that does not send the suffix back (plain API history) gets the same
            # append-only update again, still without rewriting the cached system prefix.
            missing_events, missing = self._run({'model': 'test', 'conversation_id': chat_id,
                                                  'agent_profile': 'balanced', 'permission_mode': 'run',
                                                  'functions': functions, 'learning': False,
                                                  'messages': [{'role': 'user', 'content': 'first'},
                                                               {'role': 'assistant', 'content': 'ok'},
                                                               {'role': 'user', 'content': 'second'},
                                                               {'role': 'assistant', 'content': 'ok'},
                                                               {'role': 'user', 'content': 'third'}]}, insights)
            self.assertEqual(missing['messages'][0]['content'], system_first)
            self.assertIn('NEW RULE', missing['messages'][-1]['content'])
            retry_suffix = next(e['text'] for e in missing_events if e.get('type') == 'prompt_suffix')
            self.assertIn('Instruction update ref ', retry_suffix)

            # Once that suffix travels back on its user message, the update is not staged again.
            echoed_events, echoed = self._run({'model': 'test', 'conversation_id': chat_id,
                                               'agent_profile': 'balanced', 'permission_mode': 'run',
                                               'functions': functions, 'learning': False,
                                               'messages': [{'role': 'user', 'content': 'first'},
                                                            {'role': 'assistant', 'content': 'ok'},
                                                            {'role': 'user', 'content': 'second' + suffix},
                                                            {'role': 'assistant', 'content': 'ok'},
                                                            {'role': 'user', 'content': 'third' + retry_suffix}]}, insights)
            self.assertEqual(echoed['messages'][0]['content'], system_first)
            self.assertFalse(any(e.get('type') == 'prompt_suffix' for e in echoed_events))


if __name__ == '__main__':
    unittest.main()
