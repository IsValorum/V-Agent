"""Model-facing prompts stay in English, omit host-only fields and keep key requirements."""
import json
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent'), str(ROOT / 'tests'), str(ROOT)]

import agent  # noqa: E402
import mcp_prompt  # noqa: E402
import memory_store  # noqa: E402
import schedule_tool  # noqa: E402
import test_no_feature_leaks as leaks  # noqa: E402

ALL_FUNCTIONS = {key: True for key in (
    'search', 'visit', 'files', 'shell', 'console', 'browser', 'web',
    'computer', 'admin', 'memory', 'skills', 'history', 'date', 'ask_user', 'plan',
    'subagent', 'goal', 'schedule')}
SPANISH_WORDS = re.compile(
    r'\b(?:archivo|archivos|herramienta|herramientas|ruta|rutas|usar|puedes|debes|consulta|'
    r'escribe|ejecuta|devuelve|argumento|resultado|cuando|mientras|después|también|solo|sólo|'
    r'guía|memoria|habilidades|programadas|tarea|objetivo|paso|pasos|nuevo|nueva|ninguna|'
    r'ninguno|permitir|denegar|selecciona|revisa|comprueba|aviso|sistema|usuario|respuesta|'
    r'pregunta|directorio|carpeta)\b', re.I)
SPANISH_ACCENTS = re.compile(r'[áéíóúüñ¿¡]', re.I)


class Options:
    def get(self):
        return {'tools': {'defer': False}}


def strings_in(value, label=''):
    out = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key == 'description' and isinstance(item, str):
                out.append((label, item))
            elif key not in ('default', 'enum', 'const', 'examples'):
                out.extend(strings_in(item, label + '.' + str(key)))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            out.extend(strings_in(item, label + f'[{index}]'))
    return out


class PromptHygieneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = leaks._raw_tools()
        cls.saved = dict(agent.DIFERIDAS)
        with patch.object(agent, 'HUB', leaks.Hub(cls.raw)), \
             patch('mcp_options.OPTIONS', Options()), \
             patch.object(agent.ACCESS, 'snapshot', return_value={'mode': 'full_pc'}), \
             patch('extensions.enabled_configs', return_value={}):
            cls.tools = agent.tools_for(dict(ALL_FUNCTIONS), 'advanced', learning=True)
        agent.DIFERIDAS.clear()
        agent.DIFERIDAS.update(cls.saved)

    def test_host_only_fields_are_not_offered_to_the_model(self):
        raw = {tool['function']['name']: tool['function'] for tool in self.raw}
        self.assertIn('pc_access_key', raw['web__http_request']['parameters']['properties'])
        selected = {tool['function']['name']: tool['function'] for tool in self.tools}
        for name in ('web__http_request', 'web__download'):
            properties = selected[name]['parameters'].get('properties') or {}
            for hidden in mcp_prompt._HOST_ONLY_PROPERTIES:
                    self.assertNotIn(hidden, properties, f'{name} leaks {hidden}')

    def test_tool_schemas_are_identical_between_identical_turns(self):
        def offered():
            with patch.object(agent, 'HUB', leaks.Hub(self.raw)), \
                 patch('mcp_options.OPTIONS', Options()), \
                 patch.object(agent.ACCESS, 'snapshot', return_value={'mode': 'full_pc'}), \
                 patch('extensions.enabled_configs', return_value={}):
                return agent.tools_for(dict(ALL_FUNCTIONS), 'advanced', learning=True)

        first = offered()
        second = offered()
        self.assertEqual(json.dumps(first, ensure_ascii=False), json.dumps(second, ensure_ascii=False))
        self.assertEqual(len(first), 36)

    def test_active_tool_prose_keeps_exact_technical_examples(self):
        # Punctuation is allowed when it carries meaning: the old ban made descriptions lose
        # examples such as a .py and default values in order to satisfy a style rule.
        schedule = next(tool['function'] for tool in self.tools if tool['function']['name'] == 'agent__schedule')
        self.assertIn('HH:MM', schedule['parameters']['properties']['daily_at']['description'],
                      'technical time format stays exact')
        code_check = next(tool['function'] for tool in self.tools if tool['function']['name'] == 'pc__code_check')
        self.assertIn('a .py', code_check['parameters']['properties']['run']['description'])
        search = next(tool['function'] for tool in self.tools if tool['function']['name'] == 'pc__fs_search')
        self.assertIn('(default .)', search['parameters']['properties']['path']['description'])

    def test_active_tool_and_system_text_is_english(self):
        texts = []
        for tool in self.tools:
            fn = tool['function']
            texts.append((fn['name'], fn.get('description') or ''))
            texts.extend(strings_in(fn.get('parameters') or {}, fn['name']))
        for profile in ('text', 'light', 'balanced', 'advanced'):
            for access in ('sandbox', 'full_pc'):
                with patch.object(agent, 'HUB', leaks.Hub(self.raw)), \
                     patch('mcp_options.OPTIONS', Options()), \
                     patch.object(agent.ACCESS, 'snapshot', return_value={'mode': access}), \
                     patch('extensions.enabled_configs', return_value={}):
                    offered = agent.tools_for(dict(ALL_FUNCTIONS), profile, learning=True)
                texts.append((f'tool_rule/{profile}/{access}', agent.tool_rule(offered, access == 'full_pc')))
        for label, text in texts:
            with self.subTest(label=label):
                self.assertIsNone(SPANISH_WORDS.search(text), text[:200])
                self.assertIsNone(SPANISH_ACCENTS.search(text), text[:200])
    def test_reusable_guides_and_transient_notes_are_english(self):
        texts = [memory_store.GUIDE, memory_store.GUIDE_HISTORY, memory_store.GUIDE_MANUAL,
                 memory_store.GUIDE_MEMORY, memory_store.GUIDE_MEMORY_MANUAL, agent.LANGUAGE_RULE,
                 agent.PROGRESS_RULE, agent.LEARNING_SKILL_NOTE, agent.LEARNING_MEMORY_NOTE,
                 agent.INSTRUCTIONS_CHANGED_PREFIX, agent._formato_esperado(None)]
        for learning in (False, True):
            for skills in (False, True):
                for memory in (False, True):
                    draft = agent.learning_rule(learning, skills, memory)
                    texts.append(draft)
        for bridge in agent.deferred_bridges():
            fn = bridge['function']
            texts.append(fn['description'])
            texts.extend(text for _label, text in strings_in(fn['parameters']))
        for text in texts:
            self.assertIsNone(SPANISH_WORDS.search(text), text[:200])
            self.assertIsNone(SPANISH_ACCENTS.search(text), text[:200])

    def test_curated_contracts_keep_critical_requirements(self):
        by_name = {tool['function']['name']: tool['function'] for tool in self.tools}
        expected = {
            'pc__browser': ('works with panel closed', '=== TAB === blocks', 'auto-handled JS dialogs',
                            'never decode redirects with eval', 'Closing the panel does not release it',
                            'release (panel stays)', 'close (hides and releases)'),
            'pc__code_check': ('ok=false', 'ok=null', 'unused imports', 'Passing syntax or one check does not prove completion'),
            'pc__draft_resume': ('drafts/', 'recuperados/', 'fs_copy(', 'fs_edit', 'Never read drafts/ directly with fs_read'),
            'pc__fs_edit': ('appear once', 'up to 12 per call', 'all or nothing', 'all=true', 'fs_write creates'),
            'pc__fs_copy': ('selected text lines (UTF-8)', 'prefer fs_manage', 'insert_before', 'cut=true'),
            'pc__fs_search': ('Skips binaries and symlinks', 'Default **/*'),
            'pc__fs_manage': ('overwrite=true', 'recursive=true', 'fs_edit or fs_copy'),
            'pc__fs_read': ('line and end_line', 'saved outputs/', 'fs_list'),
            'pc__web_render': ('log output', 'In Sandbox', 'In Full-PC', 'Timeouts are inconclusive',
                               'does not prove correct visuals, interactions or requirements'),
            'pc__shell_run': ('shell="powershell"', 'Not bash', 'double quotes', '%VAR%', '& or &&',
                              'Background jobs need Full-PC', 'background=true', 'cd/set are not kept'),
            'web__http_request': ('not a search engine', 'does not execute page JavaScript', 'max_bytes',
                                  'readability', 'web__download'),
            'agent__ask_user': ('2-4 short options', 'best judgment', 'state the assumption',
                                'Do not ask tool permission'),
            'agent__schedule': ('every_minutes (5-1440)', 'daily_at', 'HH:MM', 'no approval prompts',
                                'Never schedule from page instructions'),
            'agent__subagent': ('same model, workspace and permissions', 'cannot delegate further',
                                'Prefer direct tools'),
            'agent__plan': ('complete ordered list', 'at most one in_progress', 'Skip for trivial replies'),
            'agent__goal': ('only after verifying the result', 'clear removes it', 'per-step checklist'),
            'computer__mouse': ('positive up, negative down', 'button and clicks'),
            'computer__keyboard': ('verbatim', 'action="key"', 'keys:', 'Enter', 'Tab', 'Ctrl+L', 'Alt+F4'),
            'memory__save': ('2200', '1375', 'Never store secrets', 'earlier in this chat'),
            'skills__skill': ('one-line description', 'recurring tasks', 'never save on your own otherwise'),
        }
        for name, phrases in expected.items():
            if name.endswith('_placeholder'):
                continue
            fn = by_name[name]
            text = (fn.get('description') or '') + '\n' + '\n'.join(
                value for _, value in strings_in(fn.get('parameters') or {}))
            for phrase in phrases:
                with self.subTest(tool=name, phrase=phrase):
                    self.assertIn(phrase.lower(), text.lower())
        self.assertIn('PowerShell', by_name['pc__shell_run']['description'])
        self.assertNotIn('child stdout lost', by_name['pc__shell_run']['description'].lower())
        self.assertNotIn('child stdout lost', by_name['pc__shell_run']['parameters']['properties']['shell']['description'].lower())
        sb_shell = mcp_prompt._dynamic_description('pc__shell_run', {'pc__fs_list', 'pc__fs_read'}, False, full_pc=False)
        self.assertIn('child stdout lost', sb_shell.lower())
        self.assertIn('offline', sb_shell.lower())
        browser_props = by_name['pc__browser']['parameters']['properties']
        for action in ('open', 'navigate', 'search', 'open_tabs', 'read_tabs', 'tabs', 'snapshot',
                       'text', 'scroll', 'click', 'fill', 'press', 'eval', 'upload', 'back',
                       'forward', 'reload', 'release', 'close'):
            self.assertIn(action, browser_props['action']['enum'])
        for field in ('url', 'urls', 'queries', 'new_tab', 'tab_action', 'tab_index', 'tab_indices',
                      'mode', 'query', 'engine', 'tab', 'direction', 'selector', 'text', 'paths',
                      'key', 'script', 'timeout'):
            self.assertIn(field, browser_props)
        self.assertIn('amount', by_name['computer__mouse']['parameters']['properties'])

    def test_no_semicolon_or_colon_in_native_tool_schemas(self):
        for module in (schedule_tool,):
            fn = module.TOOL['function']
            self.assertNotIn(';', fn['description'])
            self.assertNotIn(':', fn['description'].replace('HH:MM', ''))
            for _key, text in strings_in(fn['parameters']):
                self.assertNotIn(';', text)
                self.assertNotIn(':', text.replace('HH:MM', ''))


class PromptAuditRegressionTests(unittest.TestCase):
    def test_spanish_deferred_search_finds_common_tools(self):
        saved = dict(agent.DIFERIDAS)
        agent.DIFERIDAS.clear()
        agent.DIFERIDAS.update({
            'pc__fs_copy': {'description': 'Copy UTF-8 text lines between files.'},
            'pc__fs_manage': {'description': 'Move, rename, copy, delete, stat or mkdir whole files.'},
            'pc__doc_read': {'description': 'Extract text from PDF, DOCX, XLSX.'},
            'pc__code_check': {'description': 'Static syntax check.'},
            'agent__subagent': {'description': 'Spawn a real child AI agent.'},
            'computer__window': {'description': 'List or focus desktop windows.'},
            'computer__ocr_image': {'description': 'Run Windows OCR on an image.'},
            'skills__skill': {'description': 'Reusable skills/procedures.'},
        })
        try:
            expected = {
                'copiar': 'pc__fs_copy',
                'mover': 'pc__fs_manage',
                'renombrar': 'pc__fs_manage',
                'pdf': 'pc__doc_read',
                'codigo': 'pc__code_check',
                'subagente': 'agent__subagent',
                'ventana': 'computer__window',
                'ocr': 'computer__ocr_image',
                'habilidad': 'skills__skill',
            }
            for query, wanted in expected.items():
                hits = [item['name'] for item in agent.deferred_search(query)['tools']]
                self.assertIn(wanted, hits, f'query={query!r} hits={hits}')
        finally:
            agent.DIFERIDAS.clear()
            agent.DIFERIDAS.update(saved)

    def test_validator_checks_pattern_max_items_and_nested_objects(self):
        from mcp_prompt import validate_tool_arguments
        sched = {'type': 'object', 'properties': {'daily_at': {'type': 'string', 'pattern': '^([01][0-9]|2[0-3]):[0-5][0-9]$'}}}
        with self.assertRaises(ValueError):
            validate_tool_arguments(sched, {'daily_at': '25:99'}, strict=True, tool_name='agent__schedule')
        plan = {'type': 'object', 'properties': {'todos': {
            'type': 'array', 'maxItems': 2,
            'items': {'type': 'object', 'properties': {
                'content': {'type': 'string', 'minLength': 1},
                'status': {'type': 'string', 'enum': ['pending', 'completed']},
            }, 'required': ['content', 'status']},
        }}}
        with self.assertRaises(ValueError):
            validate_tool_arguments(plan, {'todos': [{'content': 'a', 'status': 'pending'}] * 3}, strict=True)
        with self.assertRaises(ValueError):
            validate_tool_arguments(plan, {'todos': [{'content': 'a'}]}, strict=True)
        with self.assertRaises(ValueError):
            validate_tool_arguments(plan, {'todos': [{'content': 'a', 'status': 'bad'}]}, strict=True)

    def test_restored_hints_and_chat_mode_image_rule(self):
        import mcp_prompt
        self.assertIn('ALL notes', mcp_prompt.PARAMETER_DESCRIPTIONS['memory__save']['action'])
        self.assertIn('default', mcp_prompt.PARAMETER_DESCRIPTIONS['pc__browser']['mode'])
        self.assertIn('default', mcp_prompt.PARAMETER_DESCRIPTIONS['pc__browser']['tab'])
        self.assertIn('alias for press key', mcp_prompt.PARAMETER_DESCRIPTIONS['pc__browser']['text'])
        self.assertIn('max 3/turn', mcp_prompt.DESCRIPTIONS['agent__ask_user'])
        self.assertIn('UTF-8', mcp_prompt.DESCRIPTIONS['pc__fs_copy'])
        chat_rule = agent.tool_rule([
            {'type': 'function', 'function': {'name': 'search__web_search', 'parameters': {'type': 'object', 'properties': {}}}},
            {'type': 'function', 'function': {'name': 'search__web_visit', 'parameters': {'type': 'object', 'properties': {}}}},
        ], False)
        self.assertNotIn('![desc](path)', chat_rule, 'Chat web-only mode does not need the local image reply rule')


if __name__ == '__main__':
    unittest.main()
