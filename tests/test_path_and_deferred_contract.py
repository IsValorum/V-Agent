"""Fields the model must fill keep their label; on-demand discovery costs one call, not eight."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent'), str(ROOT / 'tests'), str(ROOT)]

import agent  # noqa: E402
import mcp_prompt  # noqa: E402
import test_no_feature_leaks as leaks  # noqa: E402

ALL = {key: True for key in (
    'search', 'visit', 'files', 'shell', 'console', 'browser', 'web',
    'computer', 'admin', 'memory', 'skills', 'history', 'date', 'ask_user', 'plan',
    'subagent', 'goal', 'schedule')}


class Options:
    def __init__(self, defer=False):
        self.defer = defer

    def get(self):
        return {'tools': {'defer': self.defer}}


def tools_for(defer, mode='sandbox', functions=None, profile='advanced'):
    with patch.object(agent, 'HUB', leaks.Hub(leaks._raw_tools())), \
         patch('mcp_options.OPTIONS', Options(defer)), \
         patch.object(agent.ACCESS, 'snapshot', return_value={'mode': mode}), \
         patch('extensions.enabled_configs', return_value={}):
        return agent.tools_for(dict(functions or ALL), profile, learning=False)


class PathFieldTests(unittest.TestCase):
    def test_every_file_tool_explains_its_path_field(self):
        tools = tools_for(False)
        checked = set()
        for tool in tools:
            fn = tool['function']
            props = (fn.get('parameters') or {}).get('properties') or {}
            if 'path' not in props:
                continue
            description = props['path'].get('description') or ''
            self.assertTrue(description.strip(), f'{fn["name"]}.path has no description')
            checked.add(fn['name'])
        # The four that lost it when the generic path sentence was trimmed.
        for name in ('pc__fs_list', 'pc__fs_write', 'pc__fs_edit', 'pc__doc_read'):
            self.assertIn(name, checked)

    def test_the_path_contract_is_identical_with_on_demand_off_and_on(self):
        """The fix must not cover only the deferred mode: both ship the same field descriptions."""
        def descriptions(defer):
            tools = tools_for(defer)
            source = tools + [{'function': fn} for fn in agent.DIFERIDAS.values()] if defer else tools
            found = {}
            for tool in source:
                fn = tool['function']
                props = (fn.get('parameters') or {}).get('properties') or {}
                if 'path' in props and fn['name'].startswith('pc__'):
                    found[fn['name']] = (props['path'].get('description') or '').strip()
            return found

        offline, online = descriptions(False), descriptions(True)
        self.assertTrue(offline, 'no pc__ tool exposes path with on-demand off')
        # Same tools, same text: the schema pipeline is shared (compact_tools + lean_tools).
        self.assertEqual(offline, {name: online.get(name) for name in offline})

    def test_a_missing_path_fails_the_same_way_with_on_demand_off(self):
        import mcp_prompt
        schema = None
        for tool in tools_for(False):
            if tool['function']['name'] == 'pc__fs_write':
                schema = tool['function']['parameters']
        self.assertIsNotNone(schema, 'pc__fs_write must be resident when on-demand is off')
        with self.assertRaises(ValueError) as caught:
            mcp_prompt.validate_tool_arguments(schema, {'content': 'x'}, strict=True)
        self.assertIn('path', str(caught.exception))

    def test_a_path_that_only_had_the_generic_sentence_keeps_its_scope(self):
        tool = {'type': 'function', 'function': {
            'name': 'pc__fs_write', 'description': 'Create a file.',
            'parameters': {'type': 'object', 'properties': {
                'path': {'type': 'string', 'description':
                         'Relative to the working folder (e.g. notes.txt), or an absolute PC path '
                         'when Full-PC access is enabled.'}}}}}
        lean = mcp_prompt.lean_tools([tool])[0]['function']['parameters']['properties']['path']
        self.assertIn('relative to the working folder', lean.get('description', '').lower())
        self.assertIn('full-pc', lean.get('description', '').lower())

    def test_path_guidance_survives_when_there_are_no_file_tools(self):
        for defer in (False, True):
            with self.subTest(defer=defer):
                saved = dict(agent.DIFERIDAS)
                try:
                    tools = tools_for(defer, 'full_pc', dict(ALL, files=False))
                    rule = agent.tool_rule(tools, True)
                    self.assertIn('working folder', rule)
                    self.assertIn('absolute', rule.lower())
                finally:
                    agent.DIFERIDAS.clear()
                    agent.DIFERIDAS.update(saved)

    def test_no_path_parameter_is_left_as_a_bare_label(self):
        tools = tools_for(False, 'full_pc')
        for tool in tools:
            fn = tool['function']
            props = (fn.get('parameters') or {}).get('properties') or {}
            for key, field in props.items():
                description = str(field.get('description') or '').strip()
                if key.lower() in ('path', 'paths', 'save_path', 'source', 'destination'):
                    self.assertNotIn(description.lower().rstrip('.'), ('path', 'required', 'optional'),
                                     f'{fn["name"]}.{key} lost its explanation')


class DeferredContractTests(unittest.TestCase):
    def setUp(self):
        self.saved = dict(agent.DIFERIDAS)
        agent.DIFERIDAS.clear()
        agent.DIFERIDAS.update({
            'pc__fs_write': {'name': 'pc__fs_write', 'description': 'Create a file.',
                             'parameters': {'type': 'object', 'required': ['path', 'content'],
                                            'properties': {'path': {'type': 'string'},
                                                           'content': {'type': 'string'}}}},
            'pc__fs_read': {'name': 'pc__fs_read', 'description': 'Read a file.',
                            'parameters': {'type': 'object', 'required': ['path'],
                                           'properties': {'path': {'type': 'string'}}}},
            'search__web_search': {'name': 'search__web_search', 'description': 'Search the web.',
                                   'parameters': {'type': 'object', 'required': ['query'],
                                                  'properties': {'query': {'type': 'string'}}}},
        })

    def tearDown(self):
        agent.DIFERIDAS.clear()
        agent.DIFERIDAS.update(self.saved)

    def test_an_empty_query_lists_the_whole_catalog_once(self):
        catalog = agent.deferred_search('', 50)
        self.assertIn('pc', catalog['catalog'])
        self.assertIn('search', catalog['catalog'])
        names = [row['name'] for rows in catalog['catalog'].values() for row in rows]
        self.assertEqual(sorted(names), ['pc__fs_read', 'pc__fs_write', 'search__web_search'])
        write = next(row for row in catalog['catalog']['pc'] if row['name'] == 'pc__fs_write')
        self.assertEqual(write['required'], ['content', 'path'])

    def test_a_group_filters_the_catalog(self):
        catalog = agent.deferred_search('', 50, 'search')
        self.assertEqual(list(catalog['catalog']), ['search'])

    def test_a_query_still_returns_full_schemas(self):
        found = agent.deferred_search('write', 5)
        self.assertIn('pc__fs_write', [row['name'] for row in found['tools']])
        self.assertIn('properties', found['tools'][0]['parameters'])

    def test_a_bridge_call_missing_path_fails_before_reaching_the_server(self):
        # Exactly the reported failure: tools__call(..., arguments={content: ...}) with no path.
        import mcp_prompt as prompt
        schema = agent.DIFERIDAS['pc__fs_write']['parameters']
        with self.assertRaises(ValueError) as caught:
            prompt.validate_tool_arguments(schema, {'content': 'x'}, strict=True)
        self.assertIn('path', str(caught.exception))
        prompt.validate_tool_arguments(schema, {'path': 'a.txt', 'content': 'x'}, strict=True)

    def test_the_rule_names_the_catalog_flow_and_the_path_contract(self):
        rule = agent.tool_rule(
            agent.deferred_bridges() + [{'function': {'name': 'pc__fs_write'}}], False)
        for phrase in ('tools__search', 'tools__call', 'arguments', 'path', 'working folder'):
            self.assertIn(phrase, rule)

    def test_deferred_mode_keeps_the_file_work_rule(self):
        tools = tools_for(True)
        rule = agent.tool_rule(tools + [{'function': fn} for fn in agent.DIFERIDAS.values()], False)
        self.assertIn('tools__search', rule)
        self.assertIn('working folder', rule)
        self.assertIn('instead of only showing the code', rule)
        # Regression: enabling "on demand" replaced these rules instead of joining them, and
        # fs_write started being called without path.
        self.assertIn('pc__fs_write creates', rule)
        self.assertIn('code_check or web_render', rule)

    def test_a_direct_deferred_call_accepts_the_bridge_envelope_or_a_mirrored_name(self):
        # Reproduces the real failure: the model emitted the inner tool directly with the
        # tools__call argument shape, and the next time left the mirrored name among flat args.
        args = {'path': 'notas.txt', 'content': 'hola'}
        wrapped = agent._bridge_args_for_direct_deferred(
            'pc__fs_write', {'name': 'pc__fs_write', 'arguments': args})
        self.assertEqual(wrapped, {'name': 'pc__fs_write', 'arguments': args})
        flat = agent._bridge_args_for_direct_deferred(
            'pc__fs_write', {**args, 'name': 'pc__fs_write'})
        self.assertEqual(flat, {'name': 'pc__fs_write', 'arguments': args})
        # A real field called "name" (for example a scheduled task's name) is never removed.
        agent.DIFERIDAS['agent__schedule'] = {
            'name': 'agent__schedule',
            'parameters': {'type': 'object', 'properties': {
                'action': {'type': 'string'}, 'name': {'type': 'string'}}},
        }
        scheduled = {'action': 'create', 'name': 'agent__schedule', 'prompt': 'recordar'}
        bridged = agent._bridge_args_for_direct_deferred('agent__schedule', scheduled)
        self.assertEqual(bridged['arguments'], scheduled)

    def test_browser_tab_action_without_action_and_json_extract_noise_are_recovered(self):
        browser = {'tab_action': 'close', 'tab_index': 0}
        mcp_prompt.modern_tool_arguments('pc__browser', browser)
        self.assertEqual(browser, {'action': 'tabs', 'tab_action': 'close', 'tab_index': 0})
        http = {'url': 'https://api.github.com/repos/torvalds/linux',
                'format': 'json', 'extract': 'full_name'}
        mcp_prompt.modern_tool_arguments('web__http_request', http)
        self.assertNotIn('extract', http)
        self.assertEqual(http['format'], 'json')
        self.assertEqual(http['url'], 'https://api.github.com/repos/torvalds/linux')
        # A genuine invalid extract on an HTML read still fails validation instead of being hidden.
        html = {'url': 'https://example.com', 'format': 'markdown', 'extract': 'full_name'}
        mcp_prompt.modern_tool_arguments('web__http_request', html)
        self.assertEqual(html['extract'], 'full_name')
        # The model-facing contract says the exact enum and warns before the mistake, too.
        self.assertIn('readability, markdown or text only',
                      mcp_prompt.PARAMETER_DESCRIPTIONS['web__http_request']['extract'])
        self.assertIn('PowerShell 5.1', mcp_prompt.DESCRIPTIONS['pc__console'])
        self.assertIn('rejects && and ||', mcp_prompt.DESCRIPTIONS['pc__console'])


if __name__ == '__main__':
    unittest.main()
