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
        self.assertEqual(names(agent.permitted_families(tools, {'memory': False})), ['skills__list', 'pc__fs_read'])
        self.assertEqual(names(agent.permitted_families(tools, {'skills': False})), ['memory__save', 'pc__fs_read'])
        self.assertEqual(names(agent.permitted_families(tools, {})), names(tools))
        self.assertEqual(names(agent.permitted_families(tools, {'memory': True, 'skills': True})), names(tools))

    def test_the_system_tail_drops_what_is_switched_off(self):
        from unittest.mock import patch
        with patch.object(agent.memory_store, 'prompt_section', return_value='MEM'), \
             patch.object(agent.skills_store, 'prompt_index', return_value='SK'):
            self.assertEqual(agent.system_tail({}), 'SK\n\nMEM')
            self.assertEqual(agent.system_tail({'memory': False}), 'SK')
            self.assertEqual(agent.system_tail({'skills': False}), 'MEM')
            self.assertEqual(agent.system_tail({'memory': False, 'skills': False}), '')


class DeferRegistryTests(unittest.TestCase):
    def test_memory_tools_disappear_without_active_notes(self):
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
            names = [item['function']['name'] for item in agent.tools_for({'files': True}, None, 'balanced')]
        self.assertNotIn('memory__save', names)
        self.assertIn('pc__fs_read', names)
        with patch.object(agent, 'HUB', Hub()), patch('mcp_options.OPTIONS', Options()), \
             patch.object(agent.memory_store, 'has_enabled', return_value=True):
            names = [item['function']['name'] for item in agent.tools_for({'files': True}, None, 'balanced')]
        self.assertIn('memory__save', names)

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
