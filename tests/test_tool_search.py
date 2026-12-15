"""Tools on demand: the two bridges, their matching and what still travels without asking."""
import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'agent'), str(Path(__file__).resolve().parents[1])]

import agent  # noqa: E402


def tool(name, description, parameters=None):
    return {'type': 'function', 'function': {'name': name, 'description': description,
                                             'parameters': parameters or {'type': 'object', 'properties': {}}}}


class ToolSearchTests(unittest.TestCase):
    def setUp(self):
        self.saved = dict(agent.DIFERIDAS)
        agent.DIFERIDAS.clear()

    def tearDown(self):
        agent.DIFERIDAS.clear()
        agent.DIFERIDAS.update(self.saved)

    def test_bridges_carry_their_own_schemas(self):
        bridges = agent.deferred_bridges()
        self.assertEqual([item['function']['name'] for item in bridges], ['tools__search', 'tools__call'])
        self.assertEqual(set(bridges[0]['function']['parameters']['required']), {'query'})
        self.assertEqual(set(bridges[1]['function']['parameters']['required']), {'name', 'arguments'})

    def test_search_ranks_names_over_descriptions_and_caps(self):
        agent.DIFERIDAS.update({
            'pc__fs_write': tool('pc__fs_write', 'Write a file inside the workspace.')['function'],
            'pc__fs_read': tool('pc__fs_read', 'Read a file.')['function'],
            'search__web_search': tool('search__web_search', 'Search the web.')['function'],
        })
        result = agent.deferred_search('write file', 5)
        self.assertEqual(result['tools'][0]['name'], 'pc__fs_write')
        self.assertIn('pc__fs_read', [item['name'] for item in agent.deferred_search('file', 20)['tools']])
        self.assertEqual(len(agent.deferred_search('file', 1)['tools']), 1)
        empty = agent.deferred_search('zzzznothing', 5)
        self.assertEqual(empty['tools'], [])
        self.assertIn('hint', empty)

    def test_apply_deferred_keeps_memory_close_and_hides_the_rest(self):
        tools = [tool('memory__save', 'notes'), tool('pc__fs_write', 'write'), tool('search__web_search', 'web')]
        out = agent.apply_deferred(tools)
        names = [item['function']['name'] for item in out]
        self.assertIn('memory__save', names)
        self.assertIn('tools__search', names)
        self.assertIn('tools__call', names)
        self.assertNotIn('pc__fs_write', names)
        self.assertEqual(sorted(agent.DIFERIDAS), ['pc__fs_write', 'search__web_search'])
        self.assertEqual([item['function']['name'] for item in agent.apply_deferred([tool('memory__save', 'notes')])],
                         ['memory__save'])

    def test_the_switch_defaults_off_and_is_validated(self):
        from mcp_options import SCHEMA, defaults, validate
        self.assertEqual(SCHEMA['tools']['defer'][0], False)
        self.assertIs(defaults()['tools']['defer'], False)
        with self.assertRaises(ValueError):
            validate({'tools': {'defer': 'yes'}})


class FamilyToggleTests(unittest.TestCase):
    def test_memory_and_skills_can_be_switched_off(self):
        tools = [tool('memory__save', 'notes'), tool('skills__list', 'skills'), tool('pc__fs_read', 'read')]
        names = lambda items: [item['function']['name'] for item in items]
        self.assertEqual(names(agent.permitted_families(tools, {})), ['pc__fs_read'])
        self.assertEqual(names(agent.permitted_families(tools, {'memory': True})), ['memory__save', 'pc__fs_read'])
        self.assertEqual(names(agent.permitted_families(tools, {'skills': True})), ['skills__list', 'pc__fs_read'])
        self.assertEqual(names(agent.permitted_families(tools, {'memory': False, 'skills': True})),
                         ['skills__list', 'pc__fs_read'])
        self.assertEqual(names(agent.permitted_families(tools, {'memory': True, 'skills': False})),
                         ['memory__save', 'pc__fs_read'])
        self.assertEqual(names(agent.permitted_families(tools, {'memory': True, 'skills': True})), names(tools))

    def test_past_chat_search_is_a_separate_opt_in_switch(self):
        tools = [tool('memory__save', 'notes'), tool('memory__search_sessions', 'search'),
                 tool('memory__read_session', 'read')]
        names = lambda items: [item['function']['name'] for item in items]
        self.assertEqual(names(agent.permitted_families(tools, {})), [])
        self.assertEqual(names(agent.permitted_families(tools, {'memory': True})), ['memory__save'])
        self.assertEqual(names(agent.permitted_families(tools, {'history': True})),
                         ['memory__search_sessions', 'memory__read_session'])
        self.assertEqual(names(agent.permitted_families(tools, {'memory': True, 'history': True})),
                         ['memory__save', 'memory__search_sessions', 'memory__read_session'])
        from unittest.mock import patch
        with patch.object(agent.memory_store, 'has_enabled', return_value=True), \
             patch.object(agent.memory_store, 'prompt_section', return_value='MEM') as prompt_section:
            agent.system_volatile({'memory': True, 'history': True})
            self.assertEqual(prompt_section.call_args.kwargs,
                             {'history': True, 'memory': True, 'learning': False, 'skills': False})
            agent.system_volatile({'memory': True, 'history': False})
            self.assertEqual(prompt_section.call_args.kwargs,
                             {'history': False, 'memory': True, 'learning': False, 'skills': False})

    def test_the_system_tail_drops_what_is_switched_off(self):
        from unittest.mock import patch
        with patch.object(agent.memory_store, 'prompt_section', return_value='MEM') as prompt_section, \
             patch.object(agent.skills_store, 'prompt_index', return_value='SK') as prompt_index:
            self.assertEqual(agent.system_tail({}), '')
            prompt_section.assert_not_called()
            prompt_index.assert_not_called()
            self.assertEqual(agent.system_tail({'memory': True, 'skills': True}), 'SK\n\nMEM')
            self.assertEqual(agent.system_tail({'memory': True}), 'MEM')
            self.assertEqual(agent.system_tail({'skills': True}), 'SK')
            self.assertEqual(prompt_section.call_args.kwargs,
                             {'history': False, 'memory': True, 'learning': False, 'skills': False})
            self.assertEqual(prompt_index.call_args.kwargs, {'learning': False})
            agent.system_tail({'skills': True}, learning=True)
            self.assertEqual(prompt_index.call_args.kwargs, {'learning': True})
            prompt_section.reset_mock()
            prompt_index.reset_mock()
            # Past-chat search alone still asks the memory store for its history guide, without notes.
            self.assertEqual(agent.system_tail({'memory': False, 'skills': False, 'history': True}), 'MEM')
            self.assertEqual(prompt_section.call_args.kwargs,
                             {'history': True, 'memory': False, 'learning': False, 'skills': False})
            prompt_index.assert_not_called()


class DeferRegistryTests(unittest.TestCase):
    def test_memory_save_follows_its_switch_even_without_active_notes(self):
        from unittest.mock import patch

        class Hub:
            def wait(self, *args):
                pass

            def openai_tools(self):
                return [tool('memory__save', 'notes'), tool('pc__fs_read', 'read')]

        class Options:
            def get(self):
                return {'tools': {'defer': False}}

        with patch.object(agent, 'HUB', Hub()), patch('mcp_options.OPTIONS', Options()), \
             patch.object(agent.memory_store, 'has_enabled', return_value=False):
            names_on = [item['function']['name']
                        for item in agent.tools_for({'files': True, 'memory': True}, None, 'balanced')]
            names_off = [item['function']['name']
                         for item in agent.tools_for({'files': True, 'memory': False}, None, 'balanced')]
            names_default = [item['function']['name'] for item in agent.tools_for({'files': True}, None, 'balanced')]
        self.assertIn('memory__save', names_on)
        self.assertNotIn('memory__save', names_off)
        self.assertNotIn('memory__save', names_default)
        self.assertIn('pc__fs_read', names_off)

    def test_history_tools_are_opt_in_and_absent_from_light_and_chat(self):
        from unittest.mock import patch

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
             patch.object(agent.memory_store, 'has_enabled', return_value=True):
            select = lambda functions, profile='balanced': [item['function']['name'] for item in agent.tools_for(functions, None, profile)]
            self.assertEqual(select({'files': True}), ['pc__fs_read'])
            self.assertEqual(select({'files': True, 'memory': True}), ['memory__save', 'pc__fs_read'])
            self.assertEqual(select({'files': True, 'memory': True, 'history': True}),
                             ['memory__save', 'memory__search_sessions', 'memory__read_session', 'pc__fs_read'])
            self.assertEqual(select({'files': True, 'history': True}),
                             ['memory__search_sessions', 'memory__read_session', 'pc__fs_read'])
            self.assertNotIn('memory__search_sessions',
                             select({'files': True, 'memory': True, 'history': True}, 'light'))
            self.assertNotIn('memory__read_session',
                             select({'files': True, 'memory': True, 'history': True}, 'text'))

    def test_the_deferred_names_do_not_survive_the_next_request(self):
        from unittest.mock import patch

        class Hub:
            def wait(self, *args):
                pass

            def openai_tools(self):
                return [tool('pc__fs_write', 'write'), tool('memory__save', 'notes')]

        class Options:
            def __init__(self, defer):
                self.defer = defer

            def get(self):
                return {'tools': {'defer': self.defer}}

        saved = agent.HUB
        try:
            with patch.object(agent, 'HUB', Hub()), patch('mcp_options.OPTIONS', Options(True)):
                out = agent.tools_for({'files': True}, None, 'balanced')
                self.assertIn('pc__fs_write', agent.DIFERIDAS)
                self.assertIn('tools__search', [item['function']['name'] for item in out])
            with patch.object(agent, 'HUB', Hub()), patch('mcp_options.OPTIONS', Options(False)):
                out = agent.tools_for({'files': True}, None, 'balanced')
                self.assertEqual(agent.DIFERIDAS, {})
                self.assertIn('pc__fs_write', [item['function']['name'] for item in out])
        finally:
            agent.DIFERIDAS.clear()
            agent.HUB = saved

    def test_probe_does_not_clobber_global_deferred_tools_or_budget(self):
        from unittest.mock import patch

        class Hub:
            def wait(self, *args):
                pass

            def openai_tools(self):
                return [tool('pc__fs_read', 'read'), tool('memory__save', 'notes')]

        class Options:
            def __init__(self, defer):
                self.defer = defer

            def get(self):
                return {'tools': {'defer': self.defer}}

        saved_hub = agent.HUB
        saved_budget = dict(agent.ULTIMO_PRESUPUESTO)
        try:
            agent.DIFERIDAS.clear()
            agent.DIFERIDAS['sentinel__tool'] = tool('sentinel__tool', 'active turn tool')['function']
            agent.ULTIMO_PRESUPUESTO.clear()
            agent.ULTIMO_PRESUPUESTO.update({'token_antes': 777, 'token_despues': 777})
            probe_budget = {}
            with patch.object(agent, 'HUB', Hub()), patch('mcp_options.OPTIONS', Options(True)):
                out = agent.tools_for({'files': True}, None, 'balanced', probe=True, budget_out=probe_budget)
            self.assertEqual(list(agent.DIFERIDAS), ['sentinel__tool'])
            self.assertEqual(agent.ULTIMO_PRESUPUESTO.get('token_antes'), 777)
            self.assertTrue(probe_budget.get('defer'))
            self.assertIn('tools__search', [item['function']['name'] for item in out])
            probe_budget_off = {}
            with patch.object(agent, 'HUB', Hub()), patch('mcp_options.OPTIONS', Options(False)):
                agent.tools_for({'files': True}, None, 'balanced', probe=True, budget_out=probe_budget_off)
            self.assertEqual(list(agent.DIFERIDAS), ['sentinel__tool'])
            self.assertEqual(agent.ULTIMO_PRESUPUESTO.get('token_antes'), 777)
        finally:
            agent.DIFERIDAS.clear()
            agent.ULTIMO_PRESUPUESTO.clear()
            agent.ULTIMO_PRESUPUESTO.update(saved_budget)
            agent.HUB = saved_hub


if __name__ == '__main__':
    unittest.main()
