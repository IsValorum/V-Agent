"""No disabled feature or tool may leak into the model-facing request (tools, schemas, system text)."""
import importlib.util
import json
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent'), str(ROOT / 'web_mcp'), str(ROOT)]

import agent  # noqa: E402
import prompt_cache  # noqa: E402


def _raw_tools():
    import admin_mcp
    import browser_mcp
    import computer_mcp
    import hf_mcp
    import memory_mcp
    import pc_mcp
    import skills_mcp

    def conv(name, description, schema):
        params = schema if isinstance(schema, dict) and schema else {'type': 'object', 'properties': {}}
        return {'type': 'function', 'function': {'name': name, 'description': description or '',
                                                 'parameters': json.loads(json.dumps(params))}}

    tools = []
    for item in pc_mcp.TOOLS:
        tools.append(conv('pc__' + item['name'], item.get('description', ''), item.get('inputSchema')))
    for item in hf_mcp.TOOLS:
        tools.append(conv('hf__' + item['name'], item.get('description', ''), item.get('inputSchema')))
    for item in memory_mcp.TOOLS:
        tools.append(conv('memory__' + item['name'], item.get('description', ''), item.get('inputSchema')))
    for item in skills_mcp.TOOLS:
        tools.append(conv('skills__' + item['name'], item.get('description', ''), item.get('inputSchema')))
    for prefix, module in (('autobrowser', browser_mcp), ('computer', computer_mcp), ('admin', admin_mcp)):
        for item in module.mcp._tool_manager.list_tools():
            tools.append(conv(prefix + '__' + item.name, item.description or '',
                              item.parameters if isinstance(item.parameters, dict) else {}))
    for rel, prefix in (('web_mcp/buscador_mcp.py', 'search'), ('web_mcp/http_tools_mcp.py', 'web')):
        spec = importlib.util.spec_from_file_location('leaktest_' + prefix, str(ROOT / rel))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for item in module.mcp._tool_manager.list_tools():
            tools.append(conv(prefix + '__' + item.name, item.description or '',
                              item.parameters if isinstance(item.parameters, dict) else {}))
    return tools


class Hub:
    def __init__(self, raw):
        self.raw = raw

    def wait(self, *args):
        pass

    def openai_tools(self):
        return json.loads(json.dumps(self.raw))

    def routes(self):
        return {}


class Options:
    def get(self):
        return {'tools': {'defer': False}}


BASE = {'search': True, 'visit': True, 'files': True, 'shell': True, 'sys': True, 'hf': True, 'browser': True,
        'console': True, 'web': True, 'autobrowser': True, 'computer': True, 'admin': True, 'date': True,
        'memory': False, 'skills': False, 'history': False}
ALL_OPTIONAL = {'memory': True, 'skills': True, 'history': True}
NATIVE = {'plan': 'agent__plan', 'goal': 'agent__goal', 'subagent': 'agent__subagent',
          'schedule': 'agent__schedule', 'ask_user': 'agent__ask_user'}
ALL_NATIVE_OFF = dict(BASE, plan=False, goal=False, subagent=False, schedule=False, ask_user=False)


class NoFeatureLeakTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = _raw_tools()

    def setUp(self):
        self.saved = dict(agent.DIFERIDAS)
        agent.DIFERIDAS.clear()
        self.addCleanup(self._restore)

    def _restore(self):
        agent.DIFERIDAS.clear()
        agent.DIFERIDAS.update(self.saved)

    def _request_text(self, functions, profile='advanced', full=True, learning=False):
        options = Options()
        with patch.object(agent, 'HUB', Hub(self.raw)), patch('mcp_options.OPTIONS', options), \
             patch.object(agent.ACCESS, 'snapshot', return_value={'mode': 'full_pc' if full else 'sandbox'}), \
             patch('extensions.enabled_configs', return_value={}):
            tools = agent.tools_for(functions, profile, False, learning)
            rule = agent.tool_rule(tools, full)
            system = '\n\n'.join(x for x in (
                rule, agent.system_tail(functions, learning, profile),
                agent.learning_rule(learning, functions.get('skills') is True, functions.get('memory') is True),
            ) if x)
        return tools, json.dumps(tools, ensure_ascii=False) + '\n' + system

    def _assert_no_match(self, functions, patterns, label, learning=False, profile='advanced', full=True):
        tools, text = self._request_text(functions, profile=profile, full=full, learning=learning)
        hits = []
        for pattern in patterns:
            for match in re.finditer(pattern, text, re.I):
                hits.append((pattern, text[max(0, match.start() - 60):match.end() + 80].replace('\n', ' ')))
        self.assertFalse(hits, f'{label} leaked into the request: {hits[:5]}')
        return tools, text

    def test_optional_features_leave_no_trace_when_off(self):
        _, text = self._assert_no_match(BASE, [r'\bmemory\b', r'\bskill', r'\blearn', r'past chat',
                                               r'search_sessions', r'read_session'], 'all optional off')
        self.assertNotIn('System note', text)

    def test_each_optional_switch_only_sends_its_own_text(self):
        self._assert_no_match(dict(BASE, skills=True), [r'\bmemory\b', r'\blearn'], 'memory off')
        self._assert_no_match(dict(BASE, memory=True), [r'\bskill', r'\blearn'], 'skills off')
        tools, text = self._assert_no_match(
            dict(BASE, memory=True, skills=True),
            [r'search_sessions', r'read_session', r'past chat', r'earlier conversation', r'earlier chat', r'\blearn'],
            'history/learning off')
        self.assertIn('memory__save', [t['function']['name'] for t in tools])
        self.assertIn('skills__skill', [t['function']['name'] for t in tools])
        # With learning on, the rule and tool descriptions may mention it; with it off they may not.
        learning_tools, learning_text = self._request_text(dict(BASE, **ALL_OPTIONAL), learning=True)
        self.assertIn('Learning.', learning_text)
        self.assertIn('learning rule', json.dumps(learning_tools))
        self.assertIn('memory__save', [t['function']['name'] for t in learning_tools])
        self.assertIn('skills__skill', [t['function']['name'] for t in learning_tools])

    def test_base_switches_off_hide_their_tools_and_cross_references(self):
        cases = [
            ({'search': False}, [r'\bweb_search\b', r'Search the web'], 'search'),
            ({'visit': False}, [r'\bweb_visit\b'], 'visit'),
            ({'files': False}, [r'fs_list|fs_read|fs_write|fs_edit|fs_copy|fs_manage|fs_search|doc_read|project_map|'
                                r'file_history|code_check|draft_resume|web_render'], 'files'),
            ({'shell': False}, [r'shell_run|pc__job|job_wait|job_status|job_list|job_stop'], 'shell'),
            ({'sys': False}, [r'sys_info'], 'sys'),
            ({'hf': False}, [r'hf__|hf_account|hf_cli|hf_transfer|\bhf\b'], 'hf'),
            ({'console': False, 'autobrowser': False}, [r'\bconsole\b'], 'console'),
            ({'browser': False, 'autobrowser': False}, [r'\bbrowser\b|autobrowser|pc__browser'], 'browser+autobrowser'),
            ({'browser': False}, [r'pc__browser|visible browser'], 'visible browser'),
            ({'autobrowser': False}, [r'autobrowser|autonomous browser|browser_download'], 'autobrowser'),
            ({'web': False}, [r'web__http_request|web__download|\bhttp_request\b'], 'web'),
            ({'computer': False}, [r'computer__|screen_capture|ocr_image|\bkeyboard\b|\bmouse\b'], 'computer'),
            ({'admin': False}, [r'admin__|\bUAC\b|\belevated\b|\bAdministrator\b|\badmin\b'], 'admin'),
        ]
        for override, patterns, label in cases:
            with self.subTest(switch=label):
                self._assert_no_match(dict(BASE, **override), patterns, label)

    def test_learning_alone_injects_nothing_when_memory_and_skills_are_off(self):
        tools, text = self._assert_no_match(BASE, [r'\blearn', r'\bmemory\b', r'\bskill'], 'learning without memory/skills', learning=True)
        names = [t['function']['name'] for t in tools]
        self.assertNotIn('memory__save', names)
        self.assertNotIn('skills__skill', names)

    def test_sandbox_shell_does_not_mention_unavailable_jobs(self):
        tools, text = self._request_text(dict(BASE, shell=True, files=True), full=False)
        names = [t['function']['name'] for t in tools]
        self.assertIn('pc__shell_run', names)
        self.assertNotIn('pc__job', names)
        self.assertNotRegex(text, r'pc__job|\bjob\(')

    def test_chat_and_light_never_receive_history_tools_or_prompt(self):
        for profile in ('light', 'text'):
            with self.subTest(profile=profile):
                tools, text = self._request_text(dict(BASE, **ALL_OPTIONAL), profile=profile, learning=True)
                names = [t['function']['name'] for t in tools]
                self.assertNotIn('memory__search_sessions', names)
                self.assertNotIn('memory__read_session', names)
                self.assertNotRegex(text, r'search_sessions|read_session|past chat|earlier conversation')

    def test_tool_descriptions_avoid_browser_and_console_words_when_those_are_off(self):
        tools, _ = self._request_text(dict(BASE, browser=False, autobrowser=False, console=False))
        by_name = {t['function']['name']: t['function'] for t in tools}
        self.assertNotIn('browser', by_name['pc__web_render']['description'].lower())
        self.assertNotIn('console', by_name['pc__web_render']['description'].lower())
        self.assertNotIn('browser', by_name['web__http_request']['description'].lower())
        self.assertNotIn('browser', by_name['web__download']['description'].lower())
        self.assertNotIn('console', by_name['pc__shell_run']['description'].lower())

    def test_each_native_switch_only_injects_its_own_schema_and_guidance(self):
        all_off, off_text = self._request_text(ALL_NATIVE_OFF)
        self.assertEqual([name for name in NATIVE.values() if name in off_text], [])
        for flag, name in NATIVE.items():
            with self.subTest(flag=flag):
                tools, text = self._request_text(dict(ALL_NATIVE_OFF, **{flag: True}))
                names = [tool['function']['name'] for tool in tools]
                self.assertIn(name, names)
                for other in set(NATIVE.values()) - {name}:
                    self.assertNotIn(other, text)
                    self.assertNotIn(other, names)

    def test_native_capabilities_respect_chat_and_light_levels(self):
        text_profile = dict(ALL_NATIVE_OFF, **{flag: True for flag in NATIVE})
        tools, text = self._request_text(text_profile, profile='text')
        for name in NATIVE.values():
            self.assertNotIn(name, [tool['function']['name'] for tool in tools])
            self.assertNotIn(name, text)
        light_tools, light_text = self._request_text(text_profile, profile='light')
        light_names = {tool['function']['name'] for tool in light_tools}
        self.assertIn('agent__plan', light_names)
        self.assertIn('agent__ask_user', light_names)
        for unavailable in ('agent__subagent', 'agent__goal', 'agent__schedule'):
            self.assertNotIn(unavailable, light_names)
            self.assertNotIn(unavailable, light_text)
        for flag, name in NATIVE.items():
            if name in ('agent__plan', 'agent__ask_user'):
                continue
            only = self._request_text(dict(ALL_NATIVE_OFF, **{flag: True}), profile='light')
            self.assertNotIn(name, [tool['function']['name'] for tool in only[0]])
            self.assertNotIn(name, only[1])


class StaleStoredNoteTests(unittest.TestCase):
    def test_stored_turn_notes_disappear_when_their_switch_is_off(self):
        notes = [
            agent.date_line(),
            '[' + agent.LEARNING_SKILL_NOTE + ']',
            '[' + agent.LEARNING_MEMORY_NOTE + ']',
            '[' + agent._LEGACY_MEMORY_OFF_NOTE + ']',
            '[' + prompt_cache.SKILL_NOTE_PREFIX + '\nSkills now available (load one with skills__skill):\n  - deploy: old]',
            '[System note: attached file(s) saved as working copies in the workspace: notes.txt. Use pc__fs_copy.]',
            '[Recovery state for this conversation: a saved file draft is available. Use pc__draft_resume.]',
        ]
        content = 'hola' + ''.join('\n\n' + note for note in notes)
        stripped = agent.strip_stale_generated_notes(
            [{'role': 'user', 'content': content}], {'date': False, 'files': False, 'skills': False, 'memory': False}, False)
        self.assertEqual(stripped[0]['content'], 'hola')

        kept = agent.strip_stale_generated_notes(
            [{'role': 'user', 'content': content}],
            {'date': True, 'files': True, 'skills': True, 'memory': True}, True)
        kept_text = kept[0]['content']
        self.assertIn(agent.date_line(), kept_text)
        self.assertIn(agent.LEARNING_SKILL_NOTE, kept_text)
        self.assertIn(agent.LEARNING_MEMORY_NOTE, kept_text)
        self.assertIn(prompt_cache.SKILL_NOTE_PREFIX, kept_text)
        self.assertIn('attached file(s)', kept_text)
        self.assertIn('Recovery state for this conversation', kept_text)
        self.assertNotIn(agent._LEGACY_MEMORY_OFF_NOTE, kept_text)

        parts = [{'type': 'text', 'text': 'mira'}, {'type': 'text', 'text': '[' + agent.LEARNING_SKILL_NOTE + ']'}]
        stripped_parts = agent.strip_stale_generated_notes(
            [{'role': 'user', 'content': parts}], {'date': False, 'files': False, 'skills': True, 'memory': True}, False)
        self.assertEqual(stripped_parts[0]['content'], [{'type': 'text', 'text': 'mira'}])


if __name__ == '__main__':
    unittest.main()
