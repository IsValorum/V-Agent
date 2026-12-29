"""Second MCP audit round: honest tool contracts, structured error marking and real output."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path[:0] = ['agent', 'web_mcp', '.']

import mcp_prompt
import pc_mcp
from access_policy import AccessPolicy


class BrowserAliasAndMouseDirectionTests(unittest.TestCase):
    def test_browser_aliases_are_normalized_before_schema_validation(self):
        norm = mcp_prompt.modern_tool_arguments
        self.assertEqual(norm('pc__browser', {'action': 'extract'})['action'], 'text')
        self.assertEqual(norm('pc__browser', {'action': 'Content'})['action'], 'text')
        self.assertEqual(norm('pc__browser', {'action': 'Snapshot'})['action'], 'snapshot')
        switched = norm('pc__browser', {'action': 'tabs', 'tab': '1'})
        self.assertEqual(switched, {'action': 'tabs', 'tab_action': 'switch', 'tab_index': 1})
        snap = norm('pc__browser', {'action': 'snapshot', 'tab': 0})
        self.assertEqual(snap, {'action': 'snapshot', 'tab_index': 0})
        searched = norm('pc__browser', {'action': 'search', 'query': 'cat', 'tab': 'images'})
        self.assertEqual(searched['tab'], 'images')
        self.assertNotIn('tab_index', searched)
        self.assertEqual(norm('pc__fs_search', {'path': '.', 'pattern': 'TODO'}), {'path': '.', 'contains': 'TODO'})
        explicit = {'contains': 'a', 'pattern': 'b'}
        norm('pc__fs_search', explicit)
        self.assertEqual(explicit, {'contains': 'a', 'pattern': 'b'})

    def test_browser_tool_accepts_extract_and_numeric_tab_directly(self):
        bodies = []
        def fake_local_json(path, body=None, timeout=15):
            bodies.append(body)
            if body['action'] in ('snapshot', 'text'):
                return {'result': {'ok': True, 'title': 'x', 'url': 'https://x.test', 'text': 'body', 'items': []}}
            return {'result': {'ok': True, 'tabs': []}}
        with patch.object(pc_mcp, '_local_json', side_effect=fake_local_json):
            out = pc_mcp._browser_tool({'action': 'extract', 'tab': 1})
            self.assertIn('body', out)
            self.assertEqual(bodies[-1]['action'], 'text')
            self.assertEqual(bodies[-1]['args']['tab_index'], 1)
            pc_mcp._browser_tool({'action': 'tabs', 'tab_action': 'switch', 'tab': '0'})
            self.assertEqual(bodies[-1]['args'], {'tab_action': 'switch', 'tab_index': 0})
            pc_mcp._browser_tool({'action': 'tabs', 'tab': 2})
            self.assertEqual(bodies[-1]['args'], {'tab_action': 'switch', 'tab_index': 2})
            pc_mcp._browser_tool({'action': 'tabs', 'url': 'https://example.test'})
            self.assertEqual(bodies[-1]['args'], {'tab_action': 'new', 'url': 'https://example.test'})

    def test_mouse_scroll_accepts_direction_alias(self):
        import computer_mcp
        with patch.object(computer_mcp, 'mouse_scroll', return_value='{"ok": true}') as scroll:
            computer_mcp.mouse(action='scroll', direction='down')
            scroll.assert_called_once_with(amount=-120)
            scroll.reset_mock()
            computer_mcp.mouse(action='scroll', direction='up')
            scroll.assert_called_once_with(amount=120)
            scroll.reset_mock()
            computer_mcp.mouse(action='scroll', amount=240, direction='down')
            scroll.assert_called_once_with(amount=240)
            with self.assertRaisesRegex(ValueError, 'amount or direction'):
                computer_mcp.mouse(action='scroll')


class BrowserFormattingTruthTests(unittest.TestCase):
    def test_noise_filtering_does_not_claim_omitted_elements(self):
        result = {'ok': True, 'title': 't', 'url': 'https://x.test', 'text': 'body', 'items': [
            {'selector': '#a', 'text': 'button', 'tag': 'button'},
            {'selector': '#b', 'text': 'Share', 'tag': 'button'},
        ]}
        out = pc_mcp._format_browser_snapshot(result, max_chars=4000)
        self.assertNotIn('more elements omitted', out)

    def test_budget_or_slice_omission_is_reported(self):
        items = [{'selector': '#i%d' % i, 'text': 'Element %d' % i, 'tag': 'a', 'href': 'https://x.test/%d' % i}
                 for i in range(3)]
        out = pc_mcp._format_browser_snapshot({'ok': True, 'text': 'body', 'items': items}, max_chars=4000, item_budget=80)
        self.assertIn('more elements omitted', out)
        many = [{'selector': '#i%d' % i, 'text': 'E%d' % i, 'tag': 'span'} for i in range(70)]
        out = pc_mcp._format_browser_snapshot({'ok': True, 'text': 'body', 'items': many}, max_chars=40000)
        self.assertIn('more elements omitted', out)

    def test_multi_tab_browser_error_is_not_reported_as_empty_success(self):
        out = pc_mcp._format_multi_tab_results({'ok': False, 'error': 'bridge went away'}, 'text')
        self.assertEqual(out, 'Browser error: bridge went away')


class LeanSchemaQuestionMarkTests(unittest.TestCase):
    def test_question_mark_in_query_keeps_its_space(self):
        schema = {'type': 'object', 'properties': {'path': {
            'type': 'string',
            'description': ('Relative to the working folder (e.g. index.html), or an absolute PC path when '
                            'Full-PC access is enabled. May include ?query and #fragment.'),
        }}}
        out = mcp_prompt._lean_schema(schema)
        self.assertEqual(out['properties']['path']['description'], 'May include ?query and #fragment.')
        # Other punctuation cleanup still works.
        spaced = mcp_prompt._lean_schema({'description': 'Use this , then that !'})
        self.assertEqual(spaced['description'], 'Use this, then that!')


class ShellBackgroundContractTests(unittest.TestCase):
    def _tools(self, names):
        shell = {'type': 'function', 'function': {
            'name': 'pc__terminal', 'description': 'old shell',
            'parameters': {'type': 'object', 'properties': {
                'command': {'type': 'string'},
                'shell': {'type': 'string', 'enum': ['cmd', 'powershell']},
                'timeout': {'type': 'integer'},
                'background': {'type': 'boolean'},
            }, 'required': ['command']}}}
        extra = {
            'pc__job': {'type': 'function', 'function': {
                'name': 'pc__job', 'description': 'jobs',
                'parameters': {'type': 'object', 'properties': {'action': {'type': 'string'}}}}},
            'pc__console': {'type': 'function', 'function': {
                'name': 'pc__console', 'description': 'console',
                'parameters': {'type': 'object', 'properties': {'action': {'type': 'string'}}}}},
        }
        return [shell] + [extra[name] for name in names if name in extra]

    def test_shell_run_without_job_tools_marks_background_unavailable(self):
        out = mcp_prompt.compact_tools(self._tools([]))
        shell = out[0]['function']
        self.assertIn('background', shell['parameters']['properties'])
        self.assertIn('requires Full-PC access and a mode with job tools',
                      shell['parameters']['properties']['background']['description'])
        self.assertIn('Background jobs are not available in this mode.', shell['description'])
        self.assertNotIn('pc__job', shell['description'])
        import agent
        self.assertTrue(agent.background_jobs_unavailable('pc__terminal', {'background': True}, {'pc__terminal': {}}, {}))
        self.assertFalse(agent.background_jobs_unavailable('pc__terminal', {'background': False}, {'pc__terminal': {}}, {}))
        self.assertFalse(agent.background_jobs_unavailable('pc__terminal', {'background': True}, {'pc__job': {}}, {}))
        self.assertFalse(agent.background_jobs_unavailable('pc__terminal', {'background': True}, {}, {'pc__job': {}}))

    def test_shell_run_with_job_tools_keeps_background_instructions(self):
        out = mcp_prompt.compact_tools(self._tools(['pc__job', 'pc__console']))
        by_name = {tool['function']['name']: tool['function'] for tool in out}
        shell = by_name['pc__terminal']
        self.assertIn('background', shell['parameters']['properties'])
        self.assertEqual(shell['parameters']['properties']['background']['description'],
                         'Start without waiting; requires Full-PC access and a mode with job tools.')
        self.assertIn('Background jobs need Full-PC access.', shell['description'])
        self.assertIn('pc__job(action="wait"', shell['description'])
        self.assertIn('For background jobs use pc__terminal when the mode exposes job tools.', by_name['pc__console']['description'])

    def test_console_hint_is_qualified_even_without_job_tools(self):
        out = mcp_prompt.compact_tools(self._tools(['pc__console']))
        console = next(tool['function'] for tool in out if tool['function']['name'] == 'pc__console')
        self.assertIn('For background jobs use pc__terminal when the mode exposes job tools.', console['description'])


class UnifiedShellRunTests(unittest.TestCase):
    def _full_shell_tools(self, *, with_job=True, with_console=True):
        import pc_mcp
        names = {'terminal'}
        if with_job:
            names.add('job')
        if with_console:
            names.add('console')
        return [
            {'type': 'function', 'function': {
                'name': 'pc__' + item['name'],
                'description': item['description'],
                'parameters': item['inputSchema'],
            }}
            for item in pc_mcp.TOOLS if item['name'] in names
        ]

    def test_schema_adapts_cleanly_to_sandbox_light_and_full_pc(self):
        import agent_profiles
        # Sandbox: only command (required), shell, timeout; no background/persistent/action/pc__console.
        sb = agent_profiles.distinct_tools(mcp_prompt.compact_tools(self._full_shell_tools(with_job=False, with_console=False), full_pc=False))
        self.assertEqual([t['function']['name'] for t in sb], ['pc__terminal'])
        sb_params = sb[0]['function']['parameters']
        self.assertEqual(set(sb_params['properties']), {'command', 'shell', 'timeout'})
        self.assertEqual(sb_params.get('required'), ['command'])
        self.assertIn('child stdout lost', sb[0]['function']['description'].lower())

        # Full-PC Light: persistent + streamlined ConPTY/tab/signal/wait fields exposed, background + interactive stripped, pc__console hidden.
        console_fields = {'persistent', 'pty', 'tab_id', 'action', 'input', 'until', 'signal',
                          'raw', 'tab_action', 'title'}
        light = agent_profiles.distinct_tools(mcp_prompt.compact_tools(self._full_shell_tools(with_job=False, with_console=True), full_pc=True))
        self.assertEqual([t['function']['name'] for t in light], ['pc__terminal'])
        light_params = light[0]['function']['parameters']
        self.assertEqual(set(light_params['properties']), {'command', 'shell', 'timeout'} | console_fields)
        self.assertNotIn('command', light_params.get('required') or [])
        self.assertNotIn('child stdout lost', light[0]['function']['description'].lower())

        # Full-PC Balanced/Advanced: all fields exposed, pc__console hidden.
        full = agent_profiles.distinct_tools(mcp_prompt.compact_tools(self._full_shell_tools(with_job=True, with_console=True), full_pc=True))
        self.assertEqual({t['function']['name'] for t in full}, {'pc__terminal', 'pc__job'})
        full_shell = next(t['function'] for t in full if t['function']['name'] == 'pc__terminal')
        self.assertEqual(set(full_shell['parameters']['properties']), {'command', 'shell', 'timeout', 'background', 'interactive'} | console_fields)
        self.assertNotIn('command', full_shell['parameters'].get('required') or [])
        self.assertNotIn('child stdout lost', full_shell['description'].lower())

        # Full-PC with console disabled: persistent + action + input stripped, command required again.
        no_con = agent_profiles.distinct_tools(mcp_prompt.compact_tools(self._full_shell_tools(with_job=True, with_console=False), full_pc=True))
        no_con_shell = next(t['function'] for t in no_con if t['function']['name'] == 'pc__terminal')
        self.assertEqual(set(no_con_shell['parameters']['properties']), {'command', 'shell', 'timeout', 'background', 'interactive'})
        self.assertEqual(no_con_shell['parameters'].get('required'), ['command'])

    def test_backend_enforces_sandbox_isolation_and_mutual_exclusion(self):
        import pc_mcp
        from unittest.mock import patch
        # Fail-closed in Sandbox.
        with self.assertRaisesRegex(ValueError, 'Full-PC'):
            pc_mcp.call('shell_run', {'command': 'echo hi', 'persistent': True}, full_access=False)
        for act in ('status', 'stop', 'clear'):
            with self.assertRaisesRegex(ValueError, 'Full-PC'):
                pc_mcp.call('shell_run', {'action': act}, full_access=False)
        # Mutual exclusion and clear validation errors in Full-PC.
        with self.assertRaisesRegex(ValueError, 'not both'):
            pc_mcp.call('shell_run', {'command': 'echo hi', 'persistent': True, 'background': True}, full_access=True)
        with self.assertRaisesRegex(ValueError, 'Do not pass command'):
            pc_mcp.call('shell_run', {'action': 'status', 'command': 'echo hi'}, full_access=True)
        with self.assertRaisesRegex(ValueError, 'Do not pass background'):
            pc_mcp.call('shell_run', {'action': 'clear', 'background': True}, full_access=True)
        with self.assertRaisesRegex(ValueError, 'required'):
            pc_mcp.call('shell_run', {'action': 'run'}, full_access=True)
        with self.assertRaisesRegex(ValueError, 'true or false'):
            pc_mcp.call('shell_run', {'command': 'echo hi', 'persistent': 'yes'}, full_access=True)
        # Consistent cmd default when routing persistent=True through unified shell_run.
        with patch.object(pc_mcp, '_console_tool', return_value='ok') as mock_con:
            self.assertEqual(pc_mcp.call('shell_run', {'command': 'echo hi', 'persistent': True, 'shell': None}, full_access=True), 'ok')
            self.assertEqual(mock_con.call_args[0][0]['shell'], 'cmd')
            pc_mcp.call('shell_run', {'action': 'status'}, full_access=True)
            self.assertEqual(mock_con.call_args[0][0], {'action': 'status'})
        # Busy console error gives actionable guidance.
        with patch.object(pc_mcp, '_local_json', side_effect=ValueError('A command is already running. Stop it first.')):
            with self.assertRaisesRegex(ValueError, "action='status'"):
                pc_mcp._console_tool({'action': 'run', 'command': 'echo hi', 'shell': 'cmd'}, True, pc_mcp.POLICY)
        # Stateless null shell normalizes to cmd.
        with patch.object(pc_mcp, 'shell_run', return_value='ok') as mock_run:
            pc_mcp.call('shell_run', {'command': 'echo hi', 'shell': None}, full_access=True)
            self.assertEqual(mock_run.call_args[0][0]['shell'], 'cmd')
        # action=start/input/status/stop forward shell and include live cleaned output.
        seen_calls = []
        def fake_console_api(path, body=None, timeout=10):
            seen_calls.append((path, body))
            if body and body.get('action') == 'run':
                return {'running': True, 'shell': 'cmd', 'cwd': 'C:\\w', 'tab_id': 't2', 'run_text': 'Name? '}
            if body and body.get('action') == 'input':
                return {'running': False, 'exit_code': 0, 'shell': 'cmd', 'cwd': 'C:\\w', 'tab_id': 't2', 'run_text': 'Name? Ana\nHello Ana'}
            if body and body.get('action') == 'stop':
                return {'running': False, 'exit_code': 0, 'shell': 'cmd', 'cwd': 'C:\\w', 'tab_id': 't2', 'stopped': False}
            return {'running': True, 'shell': 'cmd', 'cwd': 'C:\\w', 'tab_id': 't2', 'session': 1, 'run_text': 'Name? '}
        with patch.object(pc_mcp, '_local_json', side_effect=fake_console_api), patch.object(pc_mcp.time, 'sleep', return_value=None):
            started = pc_mcp.call('terminal', {'action': 'start', 'command': 'set /p N=Name? ', 'shell': 'cmd'}, full_access=True)
            self.assertIn('status=running', started)
            self.assertIn('Name?', started)
            st = json.loads(pc_mcp.call('terminal', {'action': 'status', 'shell': 'cmd'}, full_access=True))
            self.assertEqual(st['output'], 'Name?')
            self.assertTrue(any('shell=cmd' in p for p, b in seen_calls if b is None))
            ans = json.loads(pc_mcp.call('terminal', {'action': 'input', 'shell': 'cmd', 'input': 'Ana'}, full_access=True))
            self.assertFalse(ans['running'])
            self.assertIn('Hello Ana', ans['output'])
            st_stop = json.loads(pc_mcp.call('terminal', {'action': 'stop', 'shell': 'cmd'}, full_access=True))
            self.assertFalse(st_stop['stopped'])
            self.assertIn('idle session kept', st_stop['note'])

    def test_shared_console_prefeed_rejects_leftover_risk(self):
        import pc_mcp
        import shell_hygiene
        # A command that does not read stdin would leave the text in the pipe for the shell to execute.
        with self.assertRaisesRegex(ValueError, 'does not appear to read stdin'):
            pc_mcp._console_tool({'action': 'run', 'command': 'Write-Output hi', 'shell': 'powershell', 'input': 'leftover'},
                                 True, pc_mcp.POLICY)
        # Only one line is pre-fed; the rest is sent with action='input' once the command is running.
        with self.assertRaisesRegex(ValueError, 'must be one line'):
            pc_mcp._console_tool({'action': 'run', 'command': '$a = Read-Host "A"; $b = Read-Host "B"',
                                  'shell': 'powershell', 'input': 'a\nb'}, True, pc_mcp.POLICY)
        # PTY input shares the shell keyboard buffer, so no pre-fed text is accepted at all.
        with self.assertRaisesRegex(ValueError, 'not supported in PTY mode'):
            pc_mcp._console_tool({'action': 'run', 'command': '$x = Read-Host "X"',
                                  'shell': 'powershell', 'input': 'value', 'pty': True},
                                 True, pc_mcp.POLICY)
        with self.assertRaisesRegex(ValueError, 'not supported in PTY mode'):
            pc_mcp._console_tool({'action': 'start', 'command': 'Start-Sleep -Seconds 1',
                                  'shell': 'powershell', 'input': 'Write-Output LEAKED', 'pty': True},
                                 True, pc_mcp.POLICY)
        self.assertTrue(shell_hygiene.reads_stdin('$x = Read-Host "Name"'))
        self.assertFalse(shell_hygiene.reads_stdin('Write-Output hi'))

    def test_console_wait_start_status_save_full_output_and_reject_long_cmd_line(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import pc_mcp
        long_text = '\n'.join('LINE-%05d-%s' % (i, 'x' * 40) for i in range(400))
        self.assertGreater(len(long_text), 15000)
        with tempfile.TemporaryDirectory() as d:
            class Policy:
                root = Path(d)
            policy = Policy()
            saved = []

            def fake_save(_policy, text):
                saved.append(text)
                return 'outputs/fake-long.txt'

            base = {'tab_id': 't1', 'id': 'r1', 'mode': 'structured', 'running': False,
                    'exit_code': 0, 'duration_ms': 5, 'shell': 'cmd', 'cwd': d,
                    'run_text': long_text, 'new_output': long_text, 'until_found': False,
                    'quiet_settled': False, 'session': 1}
            real_options = pc_mcp.options

            def capped_options(name):
                values = dict(real_options(name))
                values['max_result_chars'] = 700
                return values
            with patch.object(pc_mcp, '_save_output', side_effect=fake_save), \
                    patch.object(pc_mcp, 'options', side_effect=capped_options), \
                    patch.object(pc_mcp, '_local_json', return_value=dict(base)):
                for action in ('wait', 'status', 'start'):
                    saved.clear()
                    result = pc_mcp._console_tool(
                        {'action': action, 'command': 'echo long', 'shell': 'cmd'} if action == 'start'
                        else {'action': action, 'shell': 'cmd'}, True, policy)
                    if action == 'wait':
                        reply = json.loads(result)
                        shown = reply['output']
                    else:
                        shown = result
                    self.assertIn('characters omitted', shown, action)
                    self.assertIn('outputs/fake-long.txt', shown, action)
                    self.assertEqual(len(saved), 1, action)
                    self.assertIn(long_text, saved[0], '%s must save the whole output, not a tail' % action)
            # _save_output itself has no multi-megabyte cut-off.
            huge = 'A' * (4 * 2 ** 20 + 123)
            rel = pc_mcp._save_output(policy, huge)
            self.assertEqual(len((Path(d) / rel).read_text(encoding='utf-8')), len(huge))
        with self.assertRaisesRegex(ValueError, '8000 bytes or more'):
            pc_mcp._console_tool({'action': 'run', 'command': 'echo ' + 'A' * 8100,
                                  'shell': 'cmd', 'pty': True}, True, pc_mcp.POLICY)

    def test_approvals_and_host_guard_for_unified_shell(self):
        import agent
        from tool_approvals import needs_approval
        # auto mode allows read-only status checks without prompting, asks for everything else.
        for prof in ('light', 'balanced', 'advanced'):
            self.assertFalse(needs_approval('auto', 'pc__shell_run', {'action': 'status'}, prof, True))
            self.assertTrue(needs_approval('auto', 'pc__shell_run', {'action': 'status', 'command': 'echo x'}, prof, True))
            self.assertTrue(needs_approval('auto', 'pc__shell_run', {'action': 'run', 'command': 'echo x', 'persistent': True}, prof, True))
            self.assertTrue(needs_approval('auto', 'pc__shell_run', {'action': 'stop'}, prof, True))
            self.assertTrue(needs_approval('auto', 'pc__shell_run', {'action': 'clear'}, prof, True))
        # ask mode always asks; run mode never asks.
        self.assertTrue(needs_approval('ask', 'pc__shell_run', {'action': 'status'}, 'balanced', True))
        self.assertFalse(needs_approval('run', 'pc__shell_run', {'action': 'run', 'command': 'echo x', 'persistent': True}, 'light', True))
        # Host-side guard blocks persistent/action when schema does not expose them (both flat runtime and wrapped test shapes).
        sb_schema = {'pc__shell_run': {'parameters': {'properties': {'command': {}, 'shell': {}}}}}
        full_schema = {'pc__shell_run': {'parameters': {'properties': {'command': {}, 'persistent': {}, 'action': {}}}}}
        flat_sb_schema = {'pc__terminal': {'type': 'object', 'properties': {'command': {}, 'shell': {}}}}
        flat_full_schema = {'pc__terminal': {'type': 'object', 'properties': {'command': {}, 'persistent': {}, 'action': {}}}}
        self.assertTrue(agent.persistent_console_unavailable('pc__shell_run', {'command': 'echo x', 'persistent': True}, sb_schema, {}))
        self.assertTrue(agent.persistent_console_unavailable('pc__terminal', {'command': 'echo x', 'persistent': True}, flat_sb_schema, {}))
        self.assertTrue(agent.persistent_console_unavailable('pc__shell_run', {'action': 'status'}, sb_schema, {}))
        self.assertTrue(agent.persistent_console_unavailable('pc__shell_run', {'action': 'input', 'input': 'hi'}, sb_schema, {}))
        self.assertFalse(agent.persistent_console_unavailable('pc__shell_run', {'command': 'echo x'}, sb_schema, {}))
        self.assertFalse(agent.persistent_console_unavailable('pc__shell_run', {'command': 'echo x', 'persistent': True}, full_schema, {}))
        self.assertFalse(agent.persistent_console_unavailable('pc__terminal', {'command': 'echo x', 'persistent': True}, flat_full_schema, {}))
        self.assertFalse(agent.persistent_console_unavailable('pc__terminal', {'action': 'status'}, flat_full_schema, {}))
        self.assertTrue(needs_approval('auto', 'pc__shell_run', {'action': 'input', 'input': 'y'}, 'balanced', True))
        self.assertTrue(needs_approval('auto', 'pc__shell_run', {'action': 'status', 'input': 'y'}, 'balanced', True))
        self.assertTrue(needs_approval('auto', 'pc__job', {'action': 'input', 'job_id': 'x', 'input': 'y'}, 'balanced', True))
        # New read-only actions (wait, tabs list) auto-allow in auto mode; mutating (signal, tabs new, pty) require approval.
        self.assertFalse(needs_approval('auto', 'pc__terminal', {'action': 'wait', 'tab_id': 't2'}, 'balanced', True))
        self.assertFalse(needs_approval('auto', 'pc__terminal', {'action': 'tabs', 'tab_action': 'list'}, 'balanced', True))
        self.assertTrue(needs_approval('auto', 'pc__terminal', {'action': 'tabs', 'tab_action': 'new', 'pty': True}, 'balanced', True))
        self.assertTrue(needs_approval('auto', 'pc__terminal', {'action': 'signal', 'signal': 'ctrl_c'}, 'balanced', True))
        self.assertTrue(agent.persistent_console_unavailable('pc__terminal', {'command': 'python', 'pty': True}, flat_sb_schema, {}))
        self.assertTrue(agent.persistent_console_unavailable('pc__terminal', {'command': 'dir', 'tab_id': 't2'}, flat_sb_schema, {}))

    def test_terminal_tabs_wait_signal_and_pty_actions(self):
        import pc_mcp
        seen = []
        def fake_api(path, body=None, timeout=10):
            seen.append((path, body))
            act = (body or {}).get('action')
            if act == 'tabs':
                return {'tabs': [{'id': 't1', 'mode': 'structured'}], 'active_tab': 't1', 'pty_available': True}
            if act == 'new_tab':
                return {'tab_id': 't2', 'title': 'REPL', 'mode': 'pty', 'shell': 'cmd', 'cwd': 'C:\\w', 'tabs': []}
            if act == 'wait':
                return {'tab_id': 't2', 'mode': 'pty', 'running': True, 'until_found': True, 'new_output': 'READY\n', 'screen_text': '>>> READY'}
            if act == 'signal':
                if (body or {}).get('signal') == 'kill':
                    return {'tab_id': 't2', 'mode': 'pty', 'running': False, 'signaled': True, 'signal': 'kill',
                            'stopped': True, 'note': 'The tab stays open; the next command starts a fresh shell.'}
                return {'tab_id': 't2', 'mode': 'pty', 'running': True, 'signaled': True, 'signal': 'ctrl_c', 'interrupted': 'kept', 'screen_text': '^C\n>>> '}
            if act == 'close_tab':
                return {'active_tab': 't1', 'tabs': [{'id': 't1'}]}
            return {'tab_id': 't2', 'mode': 'pty', 'running': True, 'shell': 'cmd', 'cwd': 'C:\\w', 'screen_text': '>>> '}
        with patch.object(pc_mcp, '_local_json', side_effect=fake_api):
            listed = json.loads(pc_mcp.call('terminal', {'action': 'tabs'}, full_access=True))
            self.assertTrue(listed['pty_available'])
            opened = json.loads(pc_mcp.call('terminal', {'action': 'tabs', 'tab_action': 'new', 'pty': True, 'title': 'REPL', 'shell': 'cmd'}, full_access=True))
            self.assertEqual(opened['tab_id'], 't2')
            self.assertEqual(opened['mode'], 'pty')
            waited = json.loads(pc_mcp.call('terminal', {'action': 'wait', 'tab_id': 't2', 'until': 'READY', 'timeout': 10}, full_access=True))
            self.assertTrue(waited['until_found'])
            self.assertIn('READY', waited['screen'])
            sig = json.loads(pc_mcp.call('terminal', {'action': 'signal', 'tab_id': 't2', 'signal': 'ctrl_c'}, full_access=True))
            self.assertTrue(sig['signaled'])
            self.assertEqual(sig['interrupted'], 'kept')
            killed = json.loads(pc_mcp.call('terminal', {'action': 'signal', 'tab_id': 't2', 'signal': 'kill'}, full_access=True))
            self.assertTrue(killed['signaled'])
            self.assertTrue(killed['stopped'])
            self.assertEqual(killed['signal'], 'kill')
            self.assertIn('tab stays open', killed['note'])
            closed = json.loads(pc_mcp.call('terminal', {'action': 'tabs', 'tab_action': 'close', 'tab_id': 't2'}, full_access=True))
            self.assertEqual(closed['closed'], 't2')

    def test_sandbox_blocks_job_tools_and_pty_cleaner_handles_ansi_and_split_until(self):
        import pc_mcp
        for tool_name in ('job', 'job_wait', 'job_status', 'job_list', 'job_stop'):
            with self.assertRaisesRegex(ValueError, 'Full-PC'):
                pc_mcp.call(tool_name, {'action': 'list'}, full_access=False)
        colored = '\x1b[32mPS C:\\>\x1b[0m '
        self.assertEqual(
            pc_mcp._clean_pty_command_output(colored + 'echo hi\r\nhi\r\n' + colored,
                                             'echo hi', colored, colored),
            'hi',
        )
        # Cross-slice split marker matches; ignored slice-1 echo does NOT false-positive.
        slices = [
            {'running': True, 'until_found': False, 'new_output': 'HEL'},
            {'running': True, 'until_found': False, 'new_output': 'LO\n'},
        ]
        with patch.object(pc_mcp, '_local_json', side_effect=slices):
            res = pc_mcp._wait_console_chunked({'action': 'wait', 'until': 'HELLO'}, 5)
            self.assertTrue(res['until_found'])
        echo_slices = [
            {'running': True, 'until_found': False, 'new_output': '\r\nREADY\n'},
            {'running': False, 'until_found': False, 'new_output': 'BYE\r\n'},
        ]
        with patch.object(pc_mcp, '_local_json', side_effect=echo_slices):
            res = pc_mcp._wait_console_chunked({'action': 'wait', 'until': 'READY'}, 5)
            self.assertFalse(res['until_found'])
        import mcp_prompt
        num_schema = {'type': 'object', 'properties': {'n': {'type': 'number', 'minimum': 0, 'maximum': 10}}}
        for bad in (float('nan'), float('inf'), float('-inf')):
            with self.assertRaises(ValueError):
                mcp_prompt.validate_tool_arguments(num_schema, {'n': bad}, strict=True)
        norm = mcp_prompt.modern_tool_arguments('pc__browser', {'action': 'snapshot', 'tab': '9' * 5000})
        self.assertNotIn('tab_index', norm)


class ConsoleHarnessUpgradeTests(unittest.TestCase):
    def test_pwsh_gating_and_command_notes(self):
        import pc_mcp
        import shell_hygiene
        from unittest.mock import patch
        # Sandbox always rejects pwsh and keeps powershell as 5.1.
        with self.assertRaisesRegex(ValueError, 'Sandbox'):
            pc_mcp.call('shell_run', {'command': 'echo ok', 'shell': 'pwsh'}, full_access=False)
        with patch.object(shell_hygiene, 'pwsh_executable', return_value='pwsh.exe'):
            self.assertEqual(shell_hygiene.resolve_windows_shell('powershell', full_access=False), 'powershell')
        # Missing pwsh gives clear fallback hint and warns about PowerShell 5.1 ';'.
        with patch.object(shell_hygiene, 'pwsh_executable', return_value=None):
            with self.assertRaisesRegex(ValueError, 'not installed'):
                pc_mcp.call('shell_run', {'command': 'echo ok', 'shell': 'pwsh'}, full_access=True)
            self.assertEqual(shell_hygiene.resolve_windows_shell('powershell', full_access=True), 'powershell')
            no_ps7 = mcp_prompt.compact_tools([{'type': 'function', 'function': {
                'name': 'pc__terminal', 'description': 'd',
                'parameters': dict(next(t['inputSchema'] for t in pc_mcp.TOOLS if t['name'] == 'terminal')),
            }}], full_pc=True)
            ps5_desc = no_ps7[0]['function']['parameters']['properties']['shell']['description']
            self.assertEqual(no_ps7[0]['function']['parameters']['properties']['shell']['enum'], ['cmd', 'powershell'])
            self.assertIn('5.1 rejects && and ||', ps5_desc)
        # With pwsh installed, Full-PC exposes only cmd and pwsh (hiding legacy PowerShell 5.1)
        # while transparently upgrading any 'powershell' call to 'pwsh'.
        with patch.object(shell_hygiene, 'pwsh_executable', return_value='pwsh.exe'):
            self.assertEqual(shell_hygiene.resolve_windows_shell('powershell', full_access=True), 'pwsh')
            self.assertEqual(shell_hygiene.resolve_windows_shell('pwsh', full_access=True), 'pwsh')
            full = mcp_prompt.compact_tools([{'type': 'function', 'function': {
                'name': 'pc__terminal', 'description': 'd',
                'parameters': dict(next(t['inputSchema'] for t in pc_mcp.TOOLS if t['name'] == 'terminal')),
            }}], full_pc=True)
            ps7_desc = full[0]['function']['parameters']['properties']['shell']['description']
            self.assertEqual(full[0]['function']['parameters']['properties']['shell']['enum'],
                             ['cmd', 'pwsh'])
            self.assertIn('PowerShell 7', ps7_desc)
            self.assertNotIn('5.1', ps7_desc)
            self.assertIn('supports && and ||', full[0]['function']['description'])
            self.assertEqual(shell_hygiene.command_notes('echo a && echo b', 'pwsh'), '')
            self.assertIn('5.1', shell_hygiene.command_notes('echo a && echo b', 'powershell'))

    def test_console_tool_raises_on_nonzero_and_uses_interrupt_on_timeout(self):
        import pc_mcp
        from unittest.mock import patch
        # Non-zero exit raises RuntimeError (consistent with stateless shell_run).
        with patch.object(pc_mcp, '_local_json', return_value={
            'running': False, 'exit_code': 2, 'shell': 'cmd', 'cwd': 'C:\\x', 'run_text': 'boom', 'tab_id': 't2',
        }):
            with self.assertRaisesRegex(RuntimeError, 'exit=2'):
                pc_mcp._console_tool({'action': 'run', 'command': 'bad', 'shell': 'cmd'}, True, pc_mcp.POLICY)
        # Timeout calls interrupt first and reports session kept.
        calls = []
        def fake_local(path, body=None, timeout=10):
            calls.append(body)
            if body and body.get('action') == 'run':
                return {'running': True, 'shell': 'cmd', 'cwd': 'C:\\x', 'tab_id': 't2'}
            if body and body.get('action') == 'interrupt':
                return {'running': False, 'exit_code': 1, 'shell': 'cmd', 'cwd': 'C:\\x', 'run_text': 'partial', 'tab_id': 't2', 'interrupted': 'kept'}
            return {'running': True, 'shell': 'cmd', 'cwd': 'C:\\x', 'tab_id': 't2'}
        with patch.object(pc_mcp, '_local_json', side_effect=fake_local):
            with patch.object(pc_mcp.time, 'sleep', return_value=None):
                with patch.object(pc_mcp.time, 'monotonic', side_effect=[0.0, 0.0, 999.0]):
                    with self.assertRaisesRegex(RuntimeError, 'session kept'):
                        pc_mcp._console_tool({'action': 'run', 'command': 'slow', 'shell': 'cmd', 'timeout': 5}, True, pc_mcp.POLICY)
        self.assertTrue(any(c and c.get('action') == 'interrupt' and c.get('source') == 'agent' for c in calls))
        self.assertTrue(any(c and c.get('action') == 'run' and c.get('source') == 'agent' for c in calls))

    def test_interactive_background_job_stdin_and_completion_notification(self):
        import json
        import pc_mcp
        import agent
        # interactive=True without background=True is rejected cleanly.
        with self.assertRaisesRegex(ValueError, 'background=true'):
            pc_mcp.call('shell_run', {'command': 'echo x', 'interactive': True}, full_access=True)
        # Real interactive Python background job receives stdin and prints echo.
        cmd = f'"{sys.executable}" -u -c "x=input(); print(\'ECHO:\'+x)"'
        started = json.loads(pc_mcp._start_background({'command': cmd, 'shell': 'cmd', 'interactive': True}, pc_mcp.POLICY))
        jid = started['job_id']
        try:
            self.assertTrue(started['interactive'])
            sent = json.loads(pc_mcp.job({'action': 'input', 'job_id': jid, 'input': 'hola_job'}))
            self.assertGreater(sent['sent_chars'], 0)
            done = json.loads(pc_mcp.job({'action': 'wait', 'job_id': jid, 'timeout': 10}))
            self.assertEqual(done['status'], 'completed')
            self.assertIn('ECHO:hola_job', done['output'])
            # Non-interactive job rejects input clearly.
            ni = json.loads(pc_mcp._start_background({'command': 'echo hi', 'shell': 'cmd'}, pc_mcp.POLICY))
            try:
                with self.assertRaisesRegex(ValueError, 'interactive=true'):
                    pc_mcp.job({'action': 'input', 'job_id': ni['job_id'], 'input': 'x'})
            finally:
                pc_mcp.job({'action': 'wait', 'job_id': ni['job_id'], 'timeout': 10})
        finally:
            pc_mcp.job({'action': 'stop', 'job_id': jid})
        # Background job completion notification fires once and does not repeat.
        agent.track_bg_job('chat_test_bg', jid)
        class _FakeHub:
            def call(self, name, args):
                return {'ok': True, 'text': json.dumps([{'job_id': jid, 'status': 'completed', 'exit_code': 0, 'elapsed_s': 1.2}])}
        notice = agent.poll_finished_bg_jobs('chat_test_bg', _FakeHub(), full_access=True, access_key='k')
        self.assertIn(jid, notice)
        self.assertIn('exit_code=0', notice)
        self.assertEqual(agent.poll_finished_bg_jobs('chat_test_bg', _FakeHub(), full_access=True, access_key='k'), '')

    def test_sandbox_escalation_detector_precision(self):
        import shell_hygiene
        self.assertTrue(shell_hygiene.needs_sandbox_escalation('[WinError 10013] An attempt was made to access a socket'))
        self.assertTrue(shell_hygiene.needs_sandbox_escalation('curl: (6) Could not resolve host: example.com'))
        self.assertTrue(shell_hygiene.needs_sandbox_escalation('socket.gaierror: [Errno 11001] getaddrinfo failed'))
        self.assertFalse(shell_hygiene.needs_sandbox_escalation('SyntaxError: invalid syntax'))
        self.assertFalse(shell_hygiene.needs_sandbox_escalation('Re-send this command with shell="cmd". WinError 10013'))
        self.assertFalse(shell_hygiene.needs_sandbox_escalation('exit=1\nisolation=Windows process container (preview); network blocked\n[stdout]\n(empty)'))

    def test_pwsh_write_error_chcp_notes_and_interactive_timeout(self):
        import pc_mcp
        import shell_hygiene
        from unittest.mock import patch
        # PowerShell Write-Error does not abort subsequent statements or overwrite explicit exit 7.
        with self.assertRaises(RuntimeError) as ctx:
            pc_mcp.call('shell_run', {'command': 'Write-Error "a"; exit 7', 'shell': 'powershell'}, full_access=True)
        self.assertIn('exit=7', str(ctx.exception))
        self.assertIn('Write-Error', str(ctx.exception))
        out = pc_mcp.call('terminal', {'command': 'Write-Error "a"; Write-Output "b"', 'shell': 'powershell'}, full_access=True)
        self.assertIn('[stdout]\nb', out)
        self.assertIn('Write-Error', out)
        # Handled try/catch and || fallback return exit=0; unhandled cmdlet/native errors return non-zero.
        caught = pc_mcp.call('terminal', {'command': 'try { Get-Item "no_such_file_xyz" -ErrorAction Stop } catch { Write-Output "caught" }', 'shell': 'powershell'}, full_access=True)
        self.assertIn('exit=0', caught)
        self.assertIn('caught', caught)
        if shell_hygiene.pwsh_executable():
            or_fb = pc_mcp.call('terminal', {'command': 'cmd /c "exit 1" || Write-Output "OR-FALLBACK"',
                                             'shell': 'pwsh'}, full_access=True)
        else:
            or_fb = pc_mcp.call('terminal', {'command': 'cmd /c "exit 1"; if ($LASTEXITCODE) { '
                                             'Write-Output "OR-FALLBACK" }', 'shell': 'powershell'},
                                full_access=True)
        self.assertIn('exit=0', or_fb)
        self.assertIn('OR-FALLBACK', or_fb)
        with self.assertRaisesRegex(RuntimeError, 'exit=1'):
            pc_mcp.call('terminal', {'command': 'Get-Item "no_such_file_xyz"', 'shell': 'powershell'}, full_access=True)
        with self.assertRaisesRegex(RuntimeError, 'exit=7'):
            pc_mcp.call('terminal', {'command': 'cmd /c "echo err 1>&2 & exit 7"', 'shell': 'powershell'}, full_access=True)
        # Nested quoting hint catches cmd /c "... & b" instead of suggesting where b, without firing on &&.
        nq = shell_hygiene.failure_hint('cmd /c "echo a & b"', '"b" no se reconoce como un comando interno o externo')
        self.assertIn('Nested quoting', nq)
        self.assertNotIn('where b', nq)
        nq_and = shell_hygiene.failure_hint('cmd /c "echo a && fake_missing_tool"', '"fake_missing_tool" is not recognized')
        self.assertNotIn('Nested quoting', nq_and)
        self.assertIn('where fake_missing_tool', nq_and)
        # Multiline cmd lone % note (does not fire on %VAR% or single-line).
        self.assertIn('%%', shell_hygiene.command_notes('echo literal-%s\necho end', 'cmd'))
        self.assertEqual(shell_hygiene.command_notes('echo %PATH%\necho end', 'cmd'), '')
        # Timeout hint rewrite regex matches real failure_hint output with semicolon.
        import re
        raw_hint = shell_hygiene.failure_hint('ping -n 10 127.0.0.1', '', timed_out=True)
        rewritten = re.sub(
            r'For servers,\s*watchers and long builds,\s*(?:run it|use pc__(?:terminal|shell_run)) with background=true[^;\n]*;\s*otherwise raise ',
            'Raise ', raw_hint, flags=re.I,
        )
        self.assertNotIn('background=true', rewritten)
        self.assertIn('Raise timeout', rewritten)
        # chcp cp1252 mojibake fixed while keeping cp850 OEM intact.
        self.assertEqual(shell_hygiene.decode('Página de códigos activa: 850'.encode('cp1252')), 'Página de códigos activa: 850')
        self.assertEqual(shell_hygiene.decode('Carácter'.encode('cp850')), 'Carácter')
        # Single-& set trap, Read-Host, heredoc, and interactive timeout hints.
        self.assertIn('separate lines', shell_hygiene.command_notes('set T=abc & echo %T%', 'cmd'))
        self.assertIn('Read-Host', shell_hygiene.command_notes('Read-Host "name"', 'pwsh'))
        self.assertIn('here-strings', shell_hygiene.command_notes('cat <<EOF', 'powershell'))
        self.assertIn('interactive input', shell_hygiene.failure_hint('Read-Host "x"', '', timed_out=True))
        # Persistent console user cancel reports Stopped by the user, not timed out.
        pc_mcp.CANCELLED.set()
        try:
            with patch.object(pc_mcp, '_local_json', side_effect=[
                {'running': True, 'shell': 'cmd', 'cwd': 'C:\\x', 'tab_id': 't2'},
                {'running': False, 'exit_code': 1, 'shell': 'cmd', 'cwd': 'C:\\x', 'run_text': '', 'tab_id': 't2', 'interrupted': 'kept'},
            ]):
                with self.assertRaisesRegex(RuntimeError, 'Stopped by the user'):
                    pc_mcp._console_tool({'action': 'run', 'command': 'slow', 'shell': 'cmd', 'timeout': 5}, True, pc_mcp.POLICY)
        finally:
            pc_mcp.CANCELLED.clear()

    def test_dflash_folder_and_planning_persistence(self):
        import json
        import tempfile
        from pathlib import Path
        import draft_models
        import planning_tools
        with tempfile.TemporaryDirectory() as td:
            df = Path(td) / 'Muse-DFlash-Q4_K'
            df.mkdir()
            (df / 'config.json').write_text(json.dumps({'dflash_config': {'target_layer_ids': [0, 4]}}), encoding='utf-8')
            (df / 'model.safetensors').write_bytes(b'x' * 64)
            self.assertEqual(draft_models.infer_type(df), 'draft-dflash')
            # llama.cpp requires a GGUF draft file, not a raw safetensors folder.
            with self.assertRaisesRegex(ValueError, 'GGUF draft file'):
                draft_models.arguments({'enabled': True, 'path': str(df), 'type': 'auto', 'max': 7, 'min': 0})
            rargs = draft_models.rust_arguments({'enabled': True, 'path': str(df), 'type': 'auto', 'max': 7, 'min': 0}, help_text='--draft-model --mtp')
            self.assertIn('--draft-model', rargs)
            self.assertIn('7', rargs)
            self.assertEqual(draft_models.weight_bytes({'enabled': True, 'path': str(df), 'type': 'auto', 'max': 7, 'min': 0}), 64)
            # Planning state persists across simulated restarts and clears BOTH plan and goal on delete.
            sf = Path(td) / 'planning-state.json'
            try:
                planning_tools.bind_file(sf)
                planning_tools.goal('c1', {'action': 'set', 'goal': 'Keep across restart'})
                planning_tools.plan('c1', {'todos': [{'content': 'Step A', 'status': 'in_progress'}]})
                planning_tools._PLANS.clear()
                planning_tools._GOALS.clear()
                planning_tools._LOADED = False
                planning_tools.bind_file(sf)
                self.assertEqual(planning_tools.goal_snapshot('c1'), {'text': 'Keep across restart', 'status': 'active'})
                self.assertEqual(planning_tools.plan_snapshot('c1'), [{'content': 'Step A', 'status': 'in_progress'}])
                planning_tools.remove_conversation('c1')
                planning_tools._PLANS.clear()
                planning_tools._GOALS.clear()
                planning_tools._LOADED = False
                planning_tools.bind_file(sf)
                self.assertIsNone(planning_tools.goal_snapshot('c1'))
                self.assertEqual(planning_tools.plan_snapshot('c1'), [])
            finally:
                planning_tools.bind_file(None)
                planning_tools.reset_state()

    def test_pty_run_until_match_is_not_treated_as_timeout(self):
        calls = []

        def fake_api(path, body=None, timeout=10):
            calls.append((path, body or {}))
            act = (body or {}).get('action')
            if act == 'run':
                return {'tab_id': 't2', 'mode': 'pty', 'running': True, 'exit_code': None,
                        'shell': 'cmd', 'cwd': 'C:\\w', 'run_text': '', 'screen_text': ''}
            if act == 'wait':
                return {'tab_id': 't2', 'mode': 'pty', 'running': True, 'exit_code': None,
                        'shell': 'cmd', 'cwd': 'C:\\w', 'until_found': True,
                        'new_output': 'READY\n', 'run_text': 'READY\n', 'screen_text': 'READY\n'}
            raise AssertionError('unexpected console request: %r' % (body,))

        with patch.object(pc_mcp, '_local_json', side_effect=fake_api):
            result = pc_mcp.call('terminal', {
                'action': 'run', 'command': 'echo READY & ping -n 20 127.0.0.1 >nul',
                'shell': 'cmd', 'pty': True, 'until': 'READY', 'timeout': 10}, full_access=True)
        self.assertIn('status=running', result)
        self.assertIn('READY', result)
        self.assertNotIn('timed out', result)
        self.assertFalse([body for _, body in calls if body.get('action') == 'signal'],
                         'a matched until condition must not send Ctrl+C')

    def test_console_request_carries_owner_id_for_chat_isolation(self):
        calls = []
        with tempfile.TemporaryDirectory() as folder:
            policy = AccessPolicy(Path(folder))
            policy.chat_id = 'chat-owner-1'

            def fake_api(path, body=None, timeout=10):
                calls.append(body or {})
                return {'tab_id': 't1', 'mode': 'structured', 'running': False, 'exit_code': 0,
                        'shell': 'cmd', 'cwd': str(policy.root), 'run_text': 'ok', 'run_text_truncated': False}

            with patch.object(pc_mcp, '_local_json', side_effect=fake_api):
                pc_mcp.call('terminal', {'action': 'start', 'command': 'echo ok', 'shell': 'cmd'},
                            full_access=True, policy=policy)
        self.assertEqual(calls[0].get('owner_id'), 'chat-owner-1')

    def test_console_owner_id_is_forwarded_for_all_agent_console_actions(self):
        calls = []
        with tempfile.TemporaryDirectory() as folder:
            policy = AccessPolicy(Path(folder))
            policy.chat_id = 'chat-owner-actions'

            def fake_api(path, body=None, timeout=10):
                calls.append((path, dict(body or {})))
                return {'tab_id': 't7', 'mode': 'structured', 'running': False, 'exit_code': 0,
                        'shell': 'cmd', 'cwd': str(policy.root), 'run_text': 'ok', 'new_output': 'ok',
                        'run_text_truncated': False}

            args_list = [
                {'action': 'wait', 'shell': 'cmd', 'timeout': 1},
                {'action': 'signal', 'signal': 'ctrl_c', 'shell': 'cmd'},
                {'action': 'input', 'input': 'y', 'shell': 'cmd'},
                {'action': 'status', 'shell': 'cmd'},
                {'action': 'stop', 'shell': 'cmd'},
                {'action': 'clear', 'shell': 'cmd'},
                {'action': 'tabs', 'tab_action': 'new', 'shell': 'cmd'},
            ]
            with patch.object(pc_mcp, '_local_json', side_effect=fake_api):
                for args in args_list:
                    pc_mcp.call('terminal', args, full_access=True, policy=policy)
        self.assertEqual(len(calls), len(args_list))
        for path, body in calls:
            self.assertTrue('chat-owner-actions' in path or body.get('owner_id') == 'chat-owner-actions',
                            (path, body))

    def test_execute_request_tags_the_policy_with_the_conversation_id(self):
        import projects
        from access_policy import workspace_signature
        with tempfile.TemporaryDirectory() as folder:
            policy = AccessPolicy(Path(folder))
            ticket = {'id': 'chat-owner-2',
                      'signature': workspace_signature('test-key', 'chat-owner-2')}
            with patch.dict(os.environ, {'STRATA_PC_ACCESS_KEY': 'test-key'}), \
                 patch.object(projects.PROJECTS, 'workspace', return_value=policy), \
                 patch.object(pc_mcp, 'call', return_value='{}') as called:
                pc_mcp._execute_request({'name': 'terminal', 'arguments': {
                    '_pc_workspace': ticket, '_pc_access_key': 'test-key'}})
            self.assertEqual(getattr(called.call_args.kwargs['policy'], 'chat_id', None), 'chat-owner-2')

    def test_console_input_until_reports_until_found_and_idle_pty_stop_is_honest(self):
        def fake_api(path, body=None, timeout=10):
            act = (body or {}).get('action')
            if act == 'input':
                return {'tab_id': 't2', 'mode': 'pty', 'running': True, 'shell': 'cmd', 'cwd': 'C:\\w'}
            if act == 'wait':
                return {'tab_id': 't2', 'mode': 'pty', 'running': True, 'shell': 'cmd', 'cwd': 'C:\\w',
                        'until_found': True, 'new_output': 'OK-READY\n', 'screen_text': 'OK-READY'}
            if act == 'stop':
                return {'tab_id': 't2', 'mode': 'pty', 'running': False, 'pty_alive': False,
                        'stopped': False, 'shell': 'cmd', 'cwd': 'C:\\w'}
            raise AssertionError('unexpected call: %r' % (body,))

        with patch.object(pc_mcp, '_local_json', side_effect=fake_api):
            inp = json.loads(pc_mcp.call('terminal', {
                'action': 'input', 'tab_id': 't2', 'input': 'go', 'until': 'OK-READY'}, full_access=True))
            self.assertTrue(inp['until_found'])
            self.assertIn('OK-READY', inp['output'])
            stopped = json.loads(pc_mcp.call('terminal', {'action': 'stop', 'tab_id': 't2'}, full_access=True))
            self.assertFalse(stopped['stopped'])
            self.assertIn('No active PTY session', stopped['note'])
            self.assertNotIn('idle session kept', stopped['note'])

    def test_pty_run_user_cancellation_interrupts_promptly(self):
        calls = []

        def fake_api(path, body=None, timeout=10):
            calls.append(body or {})
            act = (body or {}).get('action')
            if act == 'run':
                return {'tab_id': 't2', 'mode': 'pty', 'running': True, 'shell': 'cmd', 'cwd': 'C:\\w'}
            if act == 'wait':
                pc_mcp.CANCELLED.set()
                return {'tab_id': 't2', 'mode': 'pty', 'running': True, 'shell': 'cmd', 'cwd': 'C:\\w',
                        'until_found': False, 'quiet_settled': False}
            if act == 'signal':
                return {'tab_id': 't2', 'mode': 'pty', 'running': False, 'shell': 'cmd', 'cwd': 'C:\\w',
                        'signaled': True, 'signal': 'ctrl_c', 'run_text': '^C'}
            raise AssertionError('unexpected call: %r' % (body,))

        pc_mcp.CANCELLED.clear()
        try:
            with patch.object(pc_mcp, '_local_json', side_effect=fake_api):
                with self.assertRaisesRegex(RuntimeError, 'Stopped by the user before it finished'):
                    pc_mcp.call('terminal', {'action': 'run', 'command': 'ping -n 60 127.0.0.1',
                                             'shell': 'cmd', 'pty': True, 'timeout': 60}, full_access=True)
            wait_calls = [c for c in calls if c.get('action') == 'wait']
            self.assertEqual(len(wait_calls), 1)
            self.assertLessEqual(wait_calls[0].get('timeout', 99), 2.0)
            self.assertTrue(any(c.get('action') == 'signal' and c.get('signal') == 'ctrl_c' for c in calls))
        finally:
            pc_mcp.CANCELLED.clear()

    def test_console_wait_chunks_accumulate_new_output(self):
        states = [
            {'tab_id': 't2', 'mode': 'structured', 'running': True, 'until_found': False,
             'quiet_settled': False, 'new_output': 'PART-ONE\n', 'shell': 'cmd', 'cwd': 'C:\\w',
             'exit_code': None},
            {'tab_id': 't2', 'mode': 'structured', 'running': False, 'until_found': True,
             'quiet_settled': False, 'new_output': 'PART-TWO\n', 'shell': 'cmd', 'cwd': 'C:\\w',
             'exit_code': 0, 'run_text': 'PART-ONE\nPART-TWO\n'},
        ]
        with patch.object(pc_mcp, '_local_json', side_effect=states) as api:
            state = pc_mcp._wait_console_chunked({'action': 'wait', 'tab_id': 't2'}, 5)
        self.assertEqual(state['new_output'], 'PART-ONE\nPART-TWO\n')
        self.assertEqual(api.call_count, 2)

    def test_wait_action_returns_output_from_every_chunk(self):
        states = [
            {'tab_id': 't2', 'mode': 'structured', 'running': True, 'until_found': False,
             'quiet_settled': False, 'new_output': 'PART-ONE\n', 'shell': 'cmd', 'cwd': 'C:\\w'},
            {'tab_id': 't2', 'mode': 'structured', 'running': False, 'until_found': True,
             'quiet_settled': False, 'new_output': 'PART-TWO\n', 'shell': 'cmd', 'cwd': 'C:\\w',
             'exit_code': 0},
        ]
        with patch.object(pc_mcp, '_local_json', side_effect=states):
            reply = json.loads(pc_mcp.call('terminal', {
                'action': 'wait', 'tab_id': 't2', 'until': 'PART-TWO', 'timeout': 5}, full_access=True))
        self.assertTrue(reply['until_found'])
        self.assertIn('PART-ONE', reply['output'])
        self.assertIn('PART-TWO', reply['output'])

    def test_pty_timeout_does_not_claim_stopped_when_ctrl_c_is_ignored(self):
        initial = {'tab_id': 't2', 'mode': 'pty', 'running': True, 'shell': 'cmd', 'cwd': 'C:\\w',
                   'run_text': 'partial', 'screen_text': 'partial'}
        wait_state = dict(initial, until_found=False, quiet_settled=False)
        signal_state = dict(initial, running=True, interrupted='sent', signal='ctrl_c', signaled=True,
                            run_text='partial\nstill', screen_text='partial\nstill',
                            note='Ctrl+C was sent, but the command was still running after 1.5 s.')

        def fake_api(path, body=None, timeout=10):
            act = (body or {}).get('action')
            if act == 'run':
                return dict(initial)
            if act == 'signal':
                return dict(signal_state)
            raise AssertionError('unexpected call: %r' % (body,))

        pc_mcp.CANCELLED.clear()
        try:
            with patch.object(pc_mcp, '_local_json', side_effect=fake_api), \
                 patch.object(pc_mcp, '_wait_console_chunked', return_value=dict(wait_state)):
                with self.assertRaises(RuntimeError) as caught:
                    pc_mcp.call('terminal', {
                        'action': 'run', 'command': 'python -c "import time; time.sleep(5)"',
                        'shell': 'cmd', 'pty': True, 'timeout': 5}, full_access=True)
        finally:
            pc_mcp.CANCELLED.clear()
        message = str(caught.exception)
        self.assertIn('Ctrl+C sent but the command is still running', message)
        self.assertNotIn('session kept', message)

    def test_pty_timeout_reports_the_exit_code_left_by_ctrl_c(self):
        initial = {'tab_id': 't2', 'mode': 'pty', 'running': True, 'shell': 'powershell',
                   'cwd': 'C:\\w', 'run_text': 'partial', 'screen_text': 'partial'}
        wait_state = dict(initial, until_found=False, quiet_settled=False)
        signal_state = dict(initial, running=False, exit_code=1, interrupted='kept',
                            signal='ctrl_c', signaled=True, run_text='partial')

        def fake_api(path, body=None, timeout=10):
            act = (body or {}).get('action')
            if act == 'run':
                return dict(initial)
            if act == 'signal':
                return dict(signal_state)
            raise AssertionError('unexpected call: %r' % (body,))

        pc_mcp.CANCELLED.clear()
        try:
            with patch.object(pc_mcp, '_local_json', side_effect=fake_api), \
                 patch.object(pc_mcp, '_wait_console_chunked', return_value=dict(wait_state)):
                with self.assertRaises(RuntimeError) as caught:
                    pc_mcp.call('terminal', {
                        'action': 'run', 'command': 'Start-Sleep -Seconds 30',
                        'shell': 'powershell', 'pty': True, 'timeout': 5}, full_access=True)
        finally:
            pc_mcp.CANCELLED.clear()
        message = str(caught.exception)
        self.assertIn('exit=1 (timed out; Ctrl+C sent, session kept)', message)
        self.assertNotIn('exit=none (timed out', message)

    def test_structured_cancel_stop_pending_is_not_reported_as_stopped(self):
        running_state = {'tab_id': 't1', 'mode': 'structured', 'running': True, 'shell': 'cmd',
                         'cwd': 'C:\\w', 'run_text': 'partial', 'exit_code': None}
        pending_state = dict(running_state, running=False, interrupted='stop_pending')

        def fake_api(path, body=None, timeout=10):
            act = (body or {}).get('action')
            if act == 'run':
                return dict(running_state)
            if act == 'interrupt':
                return dict(pending_state)
            raise AssertionError('unexpected call: %r' % (body,))

        pc_mcp.CANCELLED.set()
        try:
            with patch.object(pc_mcp, '_local_json', side_effect=fake_api):
                with self.assertRaises(RuntimeError) as caught:
                    pc_mcp.call('terminal', {
                        'action': 'run', 'command': 'ping -n 60 127.0.0.1', 'shell': 'cmd',
                        'persistent': True, 'timeout': 5}, full_access=True)
        finally:
            pc_mcp.CANCELLED.clear()
        message = str(caught.exception)
        self.assertIn('still stopping', message)
        self.assertNotIn('session restarted', message)
        self.assertNotIn('Stopped by the user before it finished', message)

    def test_already_running_error_suggests_tab_id_new_not_tab_action(self):
        with patch.object(pc_mcp, '_local_json', side_effect=RuntimeError('A command is already running.')):
            with self.assertRaises(ValueError) as caught:
                pc_mcp.call('terminal', {'action': 'run', 'command': 'echo hi', 'persistent': True}, full_access=True)
        msg = str(caught.exception)
        self.assertIn("tab_id='new'", msg)
        self.assertNotIn('tab_action', msg)


@unittest.skipUnless(os.name == 'nt', 'Windows keyboard layout API')
class KeyboardKeySequenceTests(unittest.TestCase):
    def test_layout_symbol_adds_required_shift_or_altgr_modifiers(self):
        import computer_mcp
        for char in ('?', ':', '+', '_'):
            vk = int(computer_mcp.user32.VkKeyScanW(char))
            if vk == -1 or (vk & 0xFF) == 0xFF:
                continue
            state = (vk >> 8) & 0xFF
            expected = [mod for bit, mod in ((1, 0x10), (2, 0x11), (4, 0x12)) if state & bit]
            self.assertEqual(computer_mcp._key_sequence(char), expected + [vk & 0xFF],
                             'character %r must carry its layout modifiers' % char)

    def test_combos_and_letters_keep_existing_virtual_keys(self):
        import computer_mcp
        self.assertEqual(computer_mcp._key_sequence('Ctrl+c'), [0x11, ord('C')])
        self.assertEqual(computer_mcp._key_sequence('Shift+Tab'), [0x10, 0x09])
        self.assertEqual(computer_mcp._key_sequence('Alt+F4'), [0x12, 0x73])

    def test_keyboard_type_chunks_long_text_without_limit(self):
        import computer_mcp
        sent = []
        self.assertNotIn('4000', mcp_prompt.DESCRIPTIONS['computer__keyboard_type'])
        self.assertNotIn('4000', mcp_prompt.PARAMETER_DESCRIPTIONS['computer__keyboard_type']['text'])
        self.assertNotIn('4000', mcp_prompt.PARAMETER_DESCRIPTIONS['computer__keyboard']['text'])
        with patch.object(computer_mcp, '_send', side_effect=lambda *items: sent.extend(items)), \
             patch.object(computer_mcp.time, 'sleep'):
            result = json.loads(computer_mcp.keyboard_type('x' * 4500))
        self.assertTrue(result['ok'])
        self.assertEqual(result['characters'], 4500)
        self.assertEqual(len(sent), 9000, 'each ASCII char emits key-down and key-up without truncation')

    def test_ocr_image_description_lists_bmp(self):
        self.assertIn('BMP', mcp_prompt.DESCRIPTIONS['computer__ocr_image'])
        self.assertIn('BMP', mcp_prompt.PARAMETER_DESCRIPTIONS['computer__ocr_image']['path'])


class ProjectMapTests(unittest.TestCase):
    def test_javascript_arrow_and_export_symbols_are_listed(self):
        import context_policy
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'app.js').write_text(
                'export const render = () => 1;\n'
                'export const load = async (url) => fetch(url);\n'
                'export default function start() {}\n'
                'export class Panel {}\n'
                'const helper = x => x;\n', encoding='utf-8')
            (root / 'mod.py').write_text('class Thing:\n    def run(self):\n        pass\n', encoding='utf-8')
            (root / 'notes.txt').write_text('plain notes\n', encoding='utf-8')
            (root / 'styles.css').write_text('body { color: red; }\n', encoding='utf-8')
            out = context_policy.project_map(AccessPolicy(root))
            app = next(line for line in out.splitlines() if line.startswith('app.js:'))
            for name in ('render', 'load', 'start', 'Panel', 'helper'):
                self.assertIn(name, app)
            mod = next(line for line in out.splitlines() if line.startswith('mod.py:'))
            self.assertIn('Thing', mod)
            self.assertIn('run', mod)
            paths = [line.split(':', 1)[0] for line in out.splitlines() if line and not line.startswith('[')]
            self.assertIn('notes.txt', paths, 'text files are part of the project map')
            self.assertIn('styles.css', paths, 'stylesheets are part of the project map')

    def test_truncation_is_reported_instead_of_silent(self):
        import context_policy
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(context_policy, 'PROJECT_MAP_MAX_ROWS', 3):
            root = Path(tmp)
            for index in range(6):
                (root / ('f%d.py' % index)).write_text('def fn%d():\n    pass\n' % index, encoding='utf-8')
            out = context_policy.project_map(AccessPolicy(root))
            self.assertIn('[truncated:', out)
            self.assertIn('file limit 3 entries', out)
            self.assertEqual(len([line for line in out.splitlines() if line and not line.startswith('[')]), 3)

    def test_character_truncation_and_large_file_skip_are_reported(self):
        import context_policy
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(context_policy, 'PROJECT_MAP_MAX_CHARS', 10):
            root = Path(tmp)
            (root / 'long_name_for_the_map.py').write_text('def x():\n    pass\n', encoding='utf-8')
            (root / 'big.py').write_bytes(b'#' * (1024 * 1024 + 1))
            out = context_policy.project_map(AccessPolicy(root))
            self.assertIn('[truncated:', out)
            self.assertIn('output limit 10 characters', out)
            self.assertIn('1 large files over 1 MB skipped', out)


class FsSearchSkippedTests(unittest.TestCase):
    def test_large_and_binary_files_are_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'small.txt').write_text('TODO found here\n', encoding='utf-8')
            large = root / 'large.txt'
            large.write_text('TODO ' + 'x' * 3000 + '\n', encoding='utf-8')
            (root / 'binary.dat').write_bytes(b'\x00\x01TODO\x00')
            out = json.loads(pc_mcp.call('fs_search', {'contains': 'TODO', 'max_file_bytes': 1024},
                                         policy=AccessPolicy(root)))
            self.assertTrue(any(m['path'].endswith('small.txt') for m in out['matches']))
            self.assertFalse(any(m['path'].endswith('large.txt') for m in out['matches']))
            self.assertEqual(out['skipped'], {'large': 1, 'binary': 1, 'symlink': 0, 'unreadable': 0})
            # The skipped map is always present, even on a clean search.
            clean = json.loads(pc_mcp.call('fs_search', {'contains': 'TODO'}, policy=AccessPolicy(root)))
            self.assertIn('skipped', clean)
            self.assertEqual(clean['skipped']['large'], 0)
            aliased = json.loads(pc_mcp.call('fs_search', {'pattern': 'TODO'}, policy=AccessPolicy(root)))
            self.assertTrue(any(m['path'].endswith('small.txt') for m in aliased['matches']))


class StructuredFailureTests(unittest.TestCase):
    def setUp(self):
        from serve import mcp as serve_mcp
        self.serve_mcp = serve_mcp

    def test_structured_failures_are_recognized(self):
        failure = self.serve_mcp.structured_failure
        self.assertTrue(failure('web__http_request', json.dumps({'ok': False, 'status': 500})))
        self.assertFalse(failure('web__http_request', json.dumps({'ok': True, 'status': 200})))
        self.assertTrue(failure('admin__admin', json.dumps({'ok': False, 'exit_code': 1})))
        self.assertFalse(failure('admin__admin', json.dumps({'ok': True, 'active': False, 'standby': True})))
        self.assertTrue(failure('computer__window', json.dumps({'ok': False, 'error': 'focus failed'})))
        self.assertFalse(failure('computer__window', json.dumps({'ok': True, 'windows': []})))
        self.assertTrue(failure('computer__window_focus', json.dumps({'ok': False, 'error': 'focus failed'})))
        self.assertTrue(failure('pc__draft_resume', json.dumps({'ok': False, 'error': 'none'})))
        self.assertTrue(failure('pc__browser', 'Browser error: bridge went away'))
        self.assertTrue(failure('pc__browser', json.dumps({'ok': False, 'error': 'Element not found: #x'})))
        self.assertFalse(failure('pc__browser', json.dumps({'ok': True, 'clicked': True})))
        self.assertTrue(failure('autobrowser__click', json.dumps({'ok': False, 'error': 'selector not found'})))
        self.assertTrue(failure('autobrowser__wait', json.dumps({'ok': False, 'selector': '#x', 'error': 'timeout'})))
        self.assertFalse(failure('autobrowser__click', json.dumps({'ok': True, 'tag': 'a'})))
        self.assertFalse(failure('pc__browser', '=== TAB 1 ===\nurl: x\nerror: one tab failed'))
        self.assertFalse(failure('pc__browser', 'title: x\n\nBrowser error: quoted page text'))
        self.assertTrue(failure('pc__web_render', 'Check did not finish in time (timeout).'))
        self.assertTrue(failure('pc__fs_read', '[line 99 is past the end of the file, which has 3 lines. Read a valid range]'))
        self.assertFalse(failure('pc__fs_read', '1\tcontents mentioning line 99 is past the end of the file'))
        self.assertFalse(failure('pc__code_check', json.dumps({'ok': False, 'errors': ['boom']})))

    def test_hub_call_marks_structured_failure_as_error_and_keeps_text(self):
        hub = self.serve_mcp.McpHub({}, settings={'max_result_chars': 0})
        server = MagicMock()
        server.name = 'web'
        server.call.return_value = {'content': [{'type': 'text', 'text': json.dumps({'ok': False, 'status': 404})}],
                                   'isError': False}
        hub._routes = {'web__http_request': (server, 'http_request')}
        with patch('mcp_options.options', return_value={}):
            failed = hub.call('web__http_request', {})
        self.assertFalse(failed['ok'])
        self.assertTrue(failed['text'].startswith('error: '))
        self.assertIn('"status": 404', failed['text'])

        server.name = 'pc'
        server.call.return_value = {'content': [{'type': 'text', 'text': json.dumps({'ok': False, 'errors': ['boom']})}],
                                   'isError': False}
        hub._routes = {'pc__code_check': (server, 'code_check')}
        with patch('mcp_options.options', return_value={}):
            checked = hub.call('pc__code_check', {})
        self.assertTrue(checked['ok'], 'code_check findings remain a structured result, not an execution error')
        self.assertFalse(checked['text'].startswith('error: '))


if __name__ == '__main__':
    unittest.main()
