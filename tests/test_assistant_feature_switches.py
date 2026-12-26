"""End-to-end check: the Tools window switches decide what reaches the model, turn by turn."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'agent'), str(Path(__file__).resolve().parents[1])]

import agent  # noqa: E402
import memory_store  # noqa: E402
import skills_store  # noqa: E402


def tool(name, description=''):
    return {'type': 'function', 'function': {'name': name, 'description': description,
                                             'parameters': {'type': 'object', 'properties': {}}}}


class Hub:
    def wait(self, *args):
        pass

    def openai_tools(self):
        return [tool('memory__save', 'notes'), tool('memory__sessions', 'sessions'),
                tool('memory__search_sessions', 'search'), tool('memory__read_session', 'read'),
                tool('skills__skill', 'skills'), tool('skills__list', 'list'), tool('pc__fs_read', 'read')]

    def routes(self):
        return {}


class Options:
    def get(self):
        return {'tools': {'defer': False}}


class AssistantFeatureInjectionTests(unittest.TestCase):
    CHAT = 'switch-injection-chat'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        for module in (memory_store, skills_store):
            patcher = patch.object(module, 'DATA_ROOT', self.data)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)
        memory_store.add('memory', 'User likes tea.')
        skills_store.save('deploy-app', 'How to deploy the app', '1. Build\n2. Ship')
        self.saved_diferidas = dict(agent.DIFERIDAS)
        agent.DIFERIDAS.clear()
        self.addCleanup(self._restore)

    def _restore(self):
        agent.DIFERIDAS.clear()
        agent.DIFERIDAS.update(self.saved_diferidas)
        agent.invalidate_prompt_cache(self.CHAT)

    def _run(self, functions, messages=None, learning=False):
        captured = []

        def stream(payload, control):
            captured.append(payload)
            line = {'choices': [{'delta': {'content': 'ok'}, 'finish_reason': 'stop'}]}
            yield ('data: ' + json.dumps(line)).encode()
            yield b'data: [DONE]'

        body = {'model': 'test', 'conversation_id': self.CHAT, 'agent_profile': 'balanced',
                'permission_mode': 'run', 'functions': functions, 'learning': learning,
                'messages': messages or [{'role': 'user', 'content': 'hola'}]}
        with patch.object(agent, 'VRAM_AUTO', False), \
             patch.object(agent, 'HUB', Hub()), \
             patch('mcp_options.OPTIONS', Options()), \
             patch.object(agent, 'tokenizer_del_modelo', lambda _: None), \
             patch.object(agent, 'engine_context', lambda *a: 32768), \
             patch.object(agent, 'engine_chat_stream', stream):
            events = list(agent._run_chat_stream(body))
        self.assertFalse([event for event in events if event.get('type') == 'error'])
        payload = captured[-1]
        return payload, [item['function']['name'] for item in payload.get('tools') or []]

    def test_everything_off_injects_nothing_even_with_saved_notes_and_skills(self):
        payload, names = self._run({'files': True, 'memory': False, 'skills': False,
                                    'history': False, 'date': False})
        system = payload['messages'][0]['content']
        self.assertNotIn('## Skills', system)
        self.assertNotIn('deploy-app', system)
        self.assertNotIn('Skills and memory', system)
        self.assertNotIn('User likes tea', system)
        self.assertNotIn('Past chats', system)
        self.assertNotIn('memory__search_sessions', system)
        self.assertNotIn('Learning.', system)
        self.assertNotIn('notes and skills', system.lower())
        self.assertNotIn('skills__skill', system)
        self.assertEqual(payload['messages'][-1]['content'], 'hola')
        self.assertIn('pc__fs_read', names)
        self.assertFalse([name for name in names if name.startswith(('memory__', 'skills__'))])

    def test_missing_switches_default_to_off(self):
        payload, names = self._run({'files': True, 'date': False})
        system = payload['messages'][0]['content']
        for text in ('## Skills', 'Skills and memory', 'Past chats', 'Learning.', 'notes and skills'):
            self.assertNotIn(text, system)
        self.assertFalse([name for name in names if name.startswith(('memory__', 'skills__'))])

    def test_each_switch_injects_only_its_own_tools_and_prompt(self):
        skills_payload, skills_names = self._run({'files': True, 'skills': True, 'memory': False,
                                                  'history': False, 'date': False})
        skills_system = skills_payload['messages'][0]['content']
        self.assertIn('## Skills', skills_system)
        self.assertIn('deploy-app: How to deploy the app', skills_system)
        self.assertIn('load it with skills__skill (action "view", name)', skills_system)
        self.assertIn("Call skills__skill (action 'save') only when", skills_system)
        self.assertNotIn('Skills and memory', skills_system)
        self.assertNotIn('memory__save', skills_system)
        self.assertNotIn('User likes tea', skills_system)
        self.assertNotIn('Past chats', skills_system)
        self.assertIn('skills__skill', skills_names)
        self.assertFalse([name for name in skills_names if name.startswith('memory__')])

        memory_payload, memory_names = self._run({'files': True, 'memory': True, 'skills': False,
                                                  'history': False, 'date': False})
        memory_system = memory_payload['messages'][0]['content']
        self.assertIn('Memory: memory notes', memory_system)
        self.assertIn('only when the user explicitly asks', memory_system)
        self.assertIn('User likes tea.', memory_system)
        self.assertIn('Call memory__save only when', memory_system)
        self.assertNotIn('skills__skill', memory_system)
        self.assertNotIn('## Skills', memory_system)
        self.assertNotIn('deploy-app', memory_system)
        self.assertNotIn('Past chats', memory_system)
        self.assertIn('memory__save', memory_names)
        self.assertNotIn('memory__search_sessions', memory_names)
        self.assertNotIn('memory__read_session', memory_names)
        self.assertFalse([name for name in memory_names if name.startswith('skills__')])

        history_payload, history_names = self._run({'files': True, 'history': True, 'memory': False,
                                                    'skills': False, 'date': False})
        history_system = history_payload['messages'][0]['content']
        self.assertIn('Past chats: use memory__sessions', history_system)
        self.assertNotIn('## Skills', history_system)
        self.assertNotIn('Skills and memory', history_system)
        self.assertNotIn('User likes tea', history_system)
        self.assertNotIn('notes and skills', history_system.lower())
        self.assertIn('memory__sessions', history_names)
        self.assertNotIn('memory__search_sessions', history_names)
        self.assertNotIn('memory__read_session', history_names)
        self.assertNotIn('memory__save', history_names)
        self.assertFalse([name for name in history_names if name.startswith('skills__')])

    def test_switches_toggle_on_the_same_conversation_without_stale_injection(self):
        all_on = {'files': True, 'memory': True, 'skills': True, 'history': True, 'date': False}
        payload, names = self._run(all_on)
        system = payload['messages'][0]['content']
        self.assertIn('## Skills', system)
        self.assertIn('User likes tea.', system)
        self.assertIn('Past chats', system)
        self.assertIn("memory__save or skills__skill (action 'save')", system)
        self.assertIn('memory__sessions', names)
        self.assertIn('memory__save', names)
        self.assertIn('skills__skill', names)

        off = dict(all_on, memory=False, skills=False, history=False)
        payload, names = self._run(off, messages=[{'role': 'user', 'content': 'hola'},
                                                  {'role': 'assistant', 'content': 'ok'},
                                                  {'role': 'user', 'content': 'sigue'}])
        system = payload['messages'][0]['content']
        for text in ('## Skills', 'User likes tea.', 'Past chats', 'Skills and memory', 'Learning.', 'notes and skills'):
            self.assertNotIn(text, system)
        self.assertFalse([name for name in names if name.startswith(('memory__', 'skills__'))])
        self.assertEqual(payload['messages'][-1]['content'], 'sigue')

    def test_continuous_learning_only_changes_prompts_when_enabled_and_supported(self):
        complex_turn = [{'role': 'user', 'content': 'first'},
                        {'role': 'assistant', 'content': '', 'tool_calls': [
                            {'id': f'c{i}', 'type': 'function', 'function': {'name': 'pc__fs_read', 'arguments': '{}'}}
                            for i in range(6)]},
                        {'role': 'user', 'content': 'follow-up'}]
        functions = {'files': True, 'memory': False, 'skills': True, 'history': False, 'date': False}
        enabled, _ = self._run(functions, messages=complex_turn, learning=True)
        self.assertIn('Learning. ', enabled['messages'][0]['content'])
        self.assertIn('skills__skill', enabled['messages'][0]['content'])
        self.assertIn("skills__skill (action 'save'", enabled['messages'][-1]['content'])

        disabled, _ = self._run(functions, messages=complex_turn, learning=False)
        self.assertNotIn('Learning. ', disabled['messages'][0]['content'])
        self.assertNotIn('System note:', disabled['messages'][-1]['content'])

        unsupported, _ = self._run({'files': True, 'memory': False, 'skills': False, 'history': False,
                                    'date': False}, messages=complex_turn, learning=True)
        self.assertNotIn('Learning.', unsupported['messages'][0]['content'])
        self.assertNotIn('System note:', unsupported['messages'][-1]['content'])
        self.assertEqual(unsupported['messages'][-1]['content'], 'follow-up')

    def test_stored_notes_from_disabled_features_are_removed_from_history(self):
        import prompt_cache
        old = ('hola' + '\n\n' + agent.date_line()
               + '\n\n[' + agent.LEARNING_SKILL_NOTE + ']'
               + '\n\n[' + agent._LEGACY_MEMORY_OFF_NOTE + ']'
               + '\n\n[' + prompt_cache.SKILL_NOTE_PREFIX + ' old list]')
        payload, names = self._run({'files': True, 'memory': False, 'skills': False, 'history': False,
                                    'date': False}, messages=[{'role': 'user', 'content': old},
                                                              {'role': 'assistant', 'content': 'ok'},
                                                              {'role': 'user', 'content': 'sigue'}])
        blob = json.dumps(payload['messages'], ensure_ascii=False)
        for text in ('current date and time', 'previous task used several tool steps', 'skill list changed',
                     'Long-term memory has no active notes', 'search_sessions', 'skills__skill', 'memory__save'):
            self.assertNotIn(text, blob)
        self.assertEqual(payload['messages'][1]['content'], 'hola')
        self.assertEqual(payload['messages'][-1]['content'], 'sigue')

    def test_stored_learning_note_stays_while_continuous_learning_is_on(self):
        old = 'hola' + '\n\n[' + agent.LEARNING_SKILL_NOTE + ']'
        payload, _ = self._run({'files': True, 'memory': False, 'skills': True, 'history': False,
                                'date': False}, messages=[{'role': 'user', 'content': old},
                                                          {'role': 'assistant', 'content': 'ok'},
                                                          {'role': 'user', 'content': 'sigue'}],
                               learning=True)
        self.assertIn(agent.LEARNING_SKILL_NOTE, payload['messages'][1]['content'])


if __name__ == '__main__':
    unittest.main()
