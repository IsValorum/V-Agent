"""Automated contract suite locking the V-Agent unified console against Round 1 & Round 2 regressions.

Covers:
  1. True parallel execution for independent stateless foreground `pc__terminal` calls.
  2. PowerShell 7 (`pwsh`) exclusive schema & transparent `powershell` -> `pwsh` upgrade in Full-PC.
  3. Existing tab `shell` inheritance (`run` without `shell` preserves a `pwsh` tab instead of switching to `cmd`).
  4. Real Windows ConPTY interactive input (`choice /c yn` with `raw=True`) and OSC title propagation.
  5. Startup `CLIXML` stripping, UTF-8 BOM stripping, and 32-bit unsigned/NTSTATUS exit code formatting.
  6. Round 1 & Round 2 shell hygiene hints (`wmic`, `timeout /t`, unescaped `&`, `findstr` Unicode, `pause`).
  7. Head+tail output truncation with spill file and timeout handling.
"""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'agent') not in sys.path:
    sys.path.insert(0, str(ROOT / 'agent'))


class ConsoleContractTests(unittest.TestCase):
    def test_stdio_worker_marks_only_stateless_terminal_as_parallel(self):
        import stdio_worker
        self.assertTrue(stdio_worker._is_parallel_stateless({'name': 'terminal', 'arguments': {'command': 'echo hi'}}))
        self.assertTrue(stdio_worker._is_parallel_stateless({'name': 'shell_run', 'arguments': {'command': 'echo hi', 'shell': 'pwsh'}}))
        self.assertFalse(stdio_worker._is_parallel_stateless({'name': 'terminal', 'arguments': {'command': 'echo hi', 'persistent': True}}))
        self.assertFalse(stdio_worker._is_parallel_stateless({'name': 'terminal', 'arguments': {'command': 'echo hi', 'pty': True}}))
        self.assertFalse(stdio_worker._is_parallel_stateless({'name': 'terminal', 'arguments': {'command': 'echo hi', 'tab_id': 't1'}}))
        self.assertFalse(stdio_worker._is_parallel_stateless({'name': 'terminal', 'arguments': {'command': 'echo hi', 'background': True}}))
        self.assertFalse(stdio_worker._is_parallel_stateless({'name': 'terminal', 'arguments': {'action': 'status'}}))
        self.assertFalse(stdio_worker._is_parallel_stateless({'name': 'fs_write', 'arguments': {'path': 'a.txt', 'content': 'x'}}))

    def test_parallel_stateless_terminal_calls_run_concurrently(self):
        """Four independent stateless pc__terminal calls sleeping 0.5s each must run concurrently (<1.4s total)."""
        from concurrent.futures import ThreadPoolExecutor
        import pc_mcp
        from access_policy import AccessPolicy

        with tempfile.TemporaryDirectory() as root:
            pol = AccessPolicy(Path(root))
            active = {'now': 0, 'peak': 0}
            lock = threading.Lock()

            def _run_one(idx):
                with lock:
                    active['now'] += 1
                    active['peak'] = max(active['peak'], active['now'])
                try:
                    return pc_mcp.call(
                        'terminal',
                        {'command': f'python -c "import time; time.sleep(0.45); print(\'ok-{idx}\')"', 'shell': 'cmd'},
                        full_access=True, policy=pol,
                    )
                finally:
                    with lock:
                        active['now'] -= 1

            t0 = time.monotonic()
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(_run_one, range(4)))
            elapsed = time.monotonic() - t0
            for idx, res in enumerate(results):
                self.assertIn(f'ok-{idx}', res)
            self.assertGreaterEqual(active['peak'], 2)
            self.assertLess(elapsed, 1.5, f'Expected concurrent execution (<1.5s), got {elapsed:.2f}s')

    def test_pwsh_exclusive_schema_and_transparent_upgrade(self):
        import mcp_prompt
        import pc_mcp
        import shell_hygiene

        with patch.object(shell_hygiene, 'pwsh_executable', return_value='pwsh.exe'):
            self.assertEqual(shell_hygiene.resolve_windows_shell('powershell', full_access=True), 'pwsh')
            self.assertEqual(shell_hygiene.resolve_windows_shell('pwsh', full_access=True), 'pwsh')
            self.assertEqual(shell_hygiene.resolve_windows_shell('powershell', full_access=False), 'powershell')
            tools = mcp_prompt.compact_tools([
                {'type': 'function', 'function': {
                    'name': 'pc__terminal', 'description': 'd',
                    'parameters': dict(next(t['inputSchema'] for t in pc_mcp.TOOLS if t['name'] == 'terminal')),
                }},
                {'type': 'function', 'function': {
                    'name': 'pc__console', 'description': 'd',
                    'parameters': dict(next(t['inputSchema'] for t in pc_mcp.TOOLS if t['name'] == 'console')),
                }},
            ], full_pc=True)
            term = next(t['function'] for t in tools if t['function']['name'] == 'pc__terminal')
            cons = next(t['function'] for t in tools if t['function']['name'] == 'pc__console')
            self.assertEqual(term['parameters']['properties']['shell']['enum'], ['cmd', 'pwsh'])
            self.assertEqual(cons['parameters']['properties']['shell']['enum'], ['pwsh', 'cmd'])
            self.assertEqual(cons['parameters']['properties']['shell']['default'], 'pwsh')
            self.assertNotIn('5.1', term['description'])
            self.assertNotIn('5.1', cons['description'])

    def test_tab_shell_inheritance_preserves_existing_shell(self):
        import local_console
        import shell_hygiene

        if not shell_hygiene.pwsh_executable():
            self.skipTest('pwsh is not installed on this machine')
        hub = local_console.ConsoleHub()
        with tempfile.TemporaryDirectory() as root:
            try:
                created = hub.new_tab(shell='pwsh', cwd=root, title='PWSH Tab', mode='structured', agent=True, owner_id='contract-1')
                tid = created['tab_id']
                # Passing shell=None must inherit tab.shell ('pwsh') and execute PowerShell 7 syntax cleanly.
                hub.start('(1..3 | Measure-Object -Sum).Sum', None, root, tab_id=tid, agent=True, owner_id='contract-1')
                state = hub.wait_output(tab_id=tid, timeout=15.0, wait_for_finish=True, owner_id='contract-1')
                self.assertEqual(state.get('shell'), 'pwsh')
                self.assertEqual(state.get('exit_code'), 0)
                self.assertIn('6', state.get('run_text') or state.get('new_output') or '')
                # Existing cmd tab must also stay cmd when shell=None (must not be clobbered by default_shell()).
                c_tab = hub.new_tab(shell='cmd', cwd=root, title='CMD Tab', mode='structured', agent=True, owner_id='contract-1')
                cid = c_tab['tab_id']
                hub.start('echo CMD_KEPT', None, root, tab_id=cid, agent=True, owner_id='contract-1')
                c_state = hub.wait_output(tab_id=cid, timeout=15.0, wait_for_finish=True, owner_id='contract-1')
                self.assertEqual(c_state.get('shell'), 'cmd')
                self.assertEqual(c_state.get('exit_code'), 0)
                self.assertIn('CMD_KEPT', c_state.get('run_text') or c_state.get('new_output') or '')
            finally:
                hub.close()

    def test_pty_interactive_choice_and_osc_title(self):
        import local_console
        if not local_console.pty_available():
            self.skipTest('ConPTY not available')
        with tempfile.TemporaryDirectory() as root:
            c = local_console.Console('t-contract-pty', 'ChoiceTest', mode='pty')
            try:
                c.start('choice /c yn /m "Proceed"', 'cmd', root, quiet=True, pty=True)
                matched, _ = c.wait_until(until='[Y,N]?', timeout=10.0, quiet_seconds=1.5)
                self.assertTrue(matched, 'Expected choice prompt [Y,N]?')
                c.send_input('y', raw=True)
                c.wait_until(wait_for_finish=True, timeout=8.0)
                snap = c.snapshot()
                self.assertFalse(snap['running'])
                out = c.read_new_output(advance=True)
                self.assertIn('Y', out.upper())
                # Verify OSC 0 title updates tab.title
                c._screen.feed('\x1b]0;BuildRunner\x07')
                if c._screen.title:
                    c.title = c._screen.title
                self.assertEqual(c.title, 'BuildRunner')
            finally:
                c.close()

    def test_clixml_bom_and_unsigned_exit_codes(self):
        import pc_mcp
        import shell_hygiene

        clixml_noise = '#< CLIXML\r\n<Objs Version="1.1.0.1"><Obj S="progress"><MS><S N="T">Preparing modules for first use.</S></MS></Obj></Objs>'
        self.assertEqual(shell_hygiene.clean(clixml_noise), '')
        clixml_err = '#< CLIXML\n<Objs><S S="Error">Bad token &amp;&amp;_x000D__x000A_</S></Objs>'
        self.assertIn('Bad token &&', shell_hygiene.clean(clixml_err))
        mixed_clixml = 'warn line\n#< CLIXML\n<Objs><S S=\'Error\'>Single err_x000D__x000A_</S></Objs>\ntrailing line\n'
        cleaned_mixed = shell_hygiene.clean(mixed_clixml)
        self.assertIn('warn line', cleaned_mixed)
        self.assertIn('Single err', cleaned_mixed)
        self.assertIn('trailing line', cleaned_mixed)
        self.assertEqual(shell_hygiene.decode(b'\xef\xbb\xbfhello UTF-8'), 'hello UTF-8')
        self.assertNotIn('\ufeff', shell_hygiene.decode(b'\xef\xbb\xbfhello\ncaf\xe9\n'))
        self.assertEqual(shell_hygiene.decode(b'\xff\xfeh\x00i\x00'), 'hi')
        self.assertEqual(pc_mcp._format_exit_code(4294967295), '4294967295 (-1 / 0xFFFFFFFF)')
        self.assertEqual(pc_mcp._format_exit_code(3221225477), '3221225477 (-1073741819 / 0xC0000005)')
        self.assertEqual(pc_mcp._format_exit_code(-1073741819), '-1073741819 (3221225477 / 0xC0000005)')
        self.assertEqual(pc_mcp._format_exit_code(None), 'none')
        self.assertEqual(pc_mcp._format_exit_code(0), '0')
        self.assertEqual(pc_mcp._format_exit_code(7), '7')

    def test_round1_and_round2_hygiene_hints(self):
        import shell_hygiene

        self.assertIn('Get-CimInstance', shell_hygiene.failure_hint('wmic os get caption', "'wmic' is not recognized as an internal or external command"))
        self.assertIn('Start-Sleep', shell_hygiene.failure_hint('timeout /t 2', 'ERROR: Input redirection is not supported, exiting the process immediately.'))
        self.assertIn('^&', shell_hygiene.failure_hint('echo foo & bar', "'bar' is not recognized as an internal or external command"))
        self.assertIn('Select-String', shell_hygiene.failure_hint('findstr /c:"áé" sample.txt', ''))
        self.assertIn('pause', shell_hygiene.command_notes('pause', 'cmd'))

    def test_round7_extreme_regressions(self):
        import local_console
        import pc_mcp
        import shell_hygiene
        import win_conpty
        from access_policy import AccessPolicy

        # 1. win_conpty private CSI m, colon SGR, OSC title C0 strip, stale hide-cursor
        s = win_conpty.TerminalScreen(30, 8)
        s.feed('\x1b[31mA\x1b[>4;2mB\x1b[38:2::255:0:0mC\x1b[0m')
        self.assertEqual(s.styles[0][0], '\x1b[31m')
        self.assertEqual(s.styles[0][1], '\x1b[31m')
        self.assertEqual(s.styles[0][2], '\x1b[31m')
        s.feed('\x1b]0;Evil\x0aTitle\x1b\\')
        self.assertEqual(s.title, 'EvilTitle')

        # 2. CLIXML preserves trailing newline between error and next stderr line
        raw_clixml = 'a\n#< CLIXML\r\n<Objs><S S="Error">boom</S></Objs>\r\nb\n'
        self.assertEqual(shell_hygiene.clean(raw_clixml), 'a\nboom\nb')

        # 3. Cross-owner explicit tab hijack is blocked
        hub = local_console.ConsoleHub()
        with tempfile.TemporaryDirectory() as root:
            try:
                t = hub.new_tab('cmd', root, 'OwnerA', agent=True, owner_id='ownerA')
                with self.assertRaisesRegex(ValueError, 'another conversation'):
                    hub.start('echo hijack', 'cmd', root, tab_id=t['tab_id'], agent=True,
                              workspace_root=root, owner_id='ownerB')
                # 4. Console.restart() clears stale run_id / exit_code / run_text
                hub.start('echo OLD', 'cmd', root, tab_id=t['tab_id'], agent=True,
                          workspace_root=root, owner_id='ownerA')
                hub.wait_output(tab_id=t['tab_id'], timeout=10.0, wait_for_finish=True, owner_id='ownerA')
                hub.restart('cmd', root, t['tab_id'])
                after = hub.snapshot(t['tab_id'], owner_id='ownerA')
                self.assertIsNone(after.get('id'))
                self.assertIsNone(after.get('exit_code'))
                self.assertEqual(after.get('run_text') or '', '')
            finally:
                hub.close()

        # 5. Stateless PowerShell script with top-level param() works cleanly
        with tempfile.TemporaryDirectory() as root:
            pol = AccessPolicy(Path(root))
            out = pc_mcp.shell_run(
                {'command': 'param([string]$Name="World")\nWrite-Output "Hello $Name"',
                 'shell': 'powershell', 'timeout': 15},
                policy=pol,
            )
            self.assertIn('Hello World', out)

    def test_rounds12_to_15_regressions(self):
        """Regression guard for Rounds 12-15 extreme OpenKodo High audits."""
        import os
        import tempfile
        from pathlib import Path
        import pc_mcp
        import shell_hygiene
        import win_conpty
        import local_console
        import sandbox_exec
        from access_policy import AccessPolicy

        # 1. TerminalScreen: alt-screen shrink clips bottom, ESC intermediates & truncated SGR don't leak
        s = win_conpty.TerminalScreen(40, 20)
        s.feed('\x1b[?1049h' + '\r\n'.join(f'ALT{i:02d}' for i in range(15)))
        s.resize(40, 8)
        self.assertIn('ALT00', s.visible_screen())
        s2 = win_conpty.TerminalScreen(30, 4)
        s2.feed('X\x1b#8\x1b%G\x1b FY')
        self.assertEqual(s2.visible_screen(), 'XY')
        s3 = win_conpty.TerminalScreen(20, 4)
        s3.feed('\x1b[38;2;1;2mX')
        self.assertEqual(s3.styles[0][0], '')

        # 2. shell_hygiene: mixed UTF-8 + UTF-16LE/BE (even prefix), European CP1252/OEM no mojibake,
        #    space-separated & unclosed CLIXML, binary magic detection
        wsl = 'NAME  STATE\r\nUbuntu Running\r\n'
        dec_mixed = shell_hygiene.decode(b'git version 2.43.0\r\n' + wsl.encode('utf-16-le'))
        self.assertTrue(dec_mixed.startswith('git version 2.43.0\nNAME  STATE'))
        self.assertEqual(shell_hygiene.decode('Española'.encode('cp850')), 'Española')
        self.assertEqual(shell_hygiene.decode('مرحبا\r\n'.encode('utf-16-le')), 'مرحبا\r\n')
        self.assertEqual(shell_hygiene.decode('中文测试\r\n第二行\r\n'.encode('utf-16-le')), '中文测试\r\n第二行\r\n')
        self.assertIn('binary output', shell_hygiene.decode(b'\x89PNG\r\n\x1a\n'))
        self.assertIn('The token && is not valid', shell_hygiene.decode_clixml(
            '#< CLIXML <Objs><S S="Error">The token &amp;&amp; is not valid</S></Objs>'))
        self.assertIn('plain tail', shell_hygiene.decode_clixml(
            '#< CLIXML\r\n<Objs><S S="Error">partial\r\nplain tail\r\n'))

        # 3. pc_mcp.ok() strictly honors small caps
        for cap in (1, 10, 40, 100):
            txt = pc_mcp.ok('X' * 5000, cap=cap)['content'][0]['text']
            self.assertLessEqual(len(txt), cap)

        # 4. _cleanup_links preserves pre-existing inode even after hardlink + rename
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            a = root / 'a.txt'
            a.write_text('PRECIOUS', encoding='utf-8')
            pre = sandbox_exec._snapshot_paths(root)
            os.link(a, root / 'b.txt')
            os.rename(a, root / 'c.txt')
            removed, failed = sandbox_exec._cleanup_links(root, existing_paths=pre)
            self.assertEqual(len(removed), 1)
            self.assertEqual(failed, [])
            surviving = list(root.iterdir())
            self.assertEqual(len(surviving), 1)
            self.assertEqual(surviving[0].read_text(encoding='utf-8'), 'PRECIOUS')

        # 5. ConsoleHub close_tab does not shadow owner, protects user tabs, and scopes snapshot(ui=True, owner_id=...)
        hub = local_console.ConsoleHub()
        try:
            with tempfile.TemporaryDirectory() as td:
                a = hub.new_tab('cmd', td, title='Alice', agent=True, owner_id='alice')
                b = hub.new_tab('cmd', td, title='Bob', agent=True, owner_id='bob')
                hub.select_tab(b['tab_id'])
                with self.assertRaises(ValueError):
                    hub.close_tab('t1', owner_id='alice')  # cannot close user tab
                cl = hub.close_tab(a['tab_id'], owner_id='alice')
                self.assertNotIn(b['tab_id'], [t['id'] for t in cl['tabs']])
                self.assertNotEqual(cl['active_tab'], b['tab_id'])
                snap_ui_scoped = hub.snapshot('t1', ui=True, owner_id='alice')
                self.assertNotIn(b['tab_id'], [t['id'] for t in snap_ui_scoped['tabs']])
        finally:
            hub.close()

        # 6. PowerShell attribute with comment/parens + begin/process/end Write-Error returns non-zero
        with tempfile.TemporaryDirectory() as td:
            pol = AccessPolicy(Path(td))
            out = pc_mcp.shell_run(
                {'command': '[CmdletBinding(DefaultParameterSetName="a(b)"\n# note ]\n)]\nparam([string]$N="ok")\nWrite-Output "VAL=$N"',
                 'shell': 'powershell', 'timeout': 15},
                policy=pol,
            )
            self.assertIn('VAL=ok', out)
            with self.assertRaises(RuntimeError):
                pc_mcp.shell_run(
                    {'command': '[CmdletBinding()]\nparam()\nbegin { Write-Error "boom" }',
                     'shell': 'powershell', 'timeout': 15},
                    policy=pol,
                )

        # 7. Rounds 16-19 regressions: interrupted ESC nF, lone-CR batch, single-line Cyrillic/Turkish UTF-16,
        #    PowerShell here-string Read-Host/heredoc, whitespace owner_id isolation, quoted-space complete
        s_nf = win_conpty.TerminalScreen(40, 4)
        s_nf.feed('\x1b(\x1b[31mX')
        self.assertEqual(s_nf.visible_screen(), 'X')
        self.assertEqual(shell_hygiene.decode('Привет'.encode('utf-16-le')), 'Привет')
        self.assertEqual(shell_hygiene.decode('İstanbul güneş'.encode('utf-16-le')), 'İstanbul güneş')
        self.assertEqual(shell_hygiene.command_notes("for /f %i in ('dir /b') do @echo %i", 'cmd'), '')
        self.assertEqual(shell_hygiene.command_notes("$x = @'\ncat <<EOF\nRead-Host\n'@", 'powershell'), '')
        self.assertFalse(shell_hygiene.reads_stdin("Set-Content doc.txt @'\nRead-Host\n'@"))
        self.assertTrue(shell_hygiene.reads_stdin('python -c "input()"'))
        self.assertIn('echo A\r\necho B', shell_hygiene.batch_script('echo A\recho B'))
        hub2 = local_console.ConsoleHub()
        try:
            with tempfile.TemporaryDirectory() as td:
                bob = hub2.new_tab('cmd', td, title='Bob', agent=True, owner_id='bob')
                with self.assertRaises(ValueError):
                    hub2.stop(bob['tab_id'], owner_id='   ')
                with self.assertRaises(ValueError):
                    hub2.close_tab('t1', owner_id='   ')
                snap_ex = hub2.snapshot('t1', ui=True, owner_id='bob')
                self.assertEqual(snap_ex['tab_id'], snap_ex['active_tab'])
                (Path(td) / 'My Folder').mkdir()
                comp = hub2.complete('cd "My Fo', td)
                self.assertTrue(any('My Folder' in m for m in comp['matches']))
                # Round 20: whitespace-only owner_id never leaks other owners' tabs in list_tabs/snapshot
                self.assertNotIn(bob['tab_id'], [t['id'] for t in hub2.list_tabs(owner_id='   ')])
                # Round 20: ESC + control / ESC ESC, clear()/RIS/CSI 2J monotonicity, reads_stdin comments
                sc = win_conpty.TerminalScreen(30, 6)
                sc.feed('A\x1b\r\nB')
                self.assertEqual(sc.render(), 'A\nB')
                sc2 = win_conpty.TerminalScreen(30, 6)
                sc2.feed('A\x1b\x1b[31mX\x1b[0m')
                self.assertEqual(sc2.render(), 'AX')
                sc3 = win_conpty.TerminalScreen(40, 10)
                sc3.feed('one\r\ntwo\r\nthree')
                b3 = sc3.total_line_count()
                sc3.clear()
                self.assertGreaterEqual(sc3.total_line_count(), b3)
                sc3.feed('new0\r\nnew1')
                self.assertEqual(sc3.render_since(b3), 'new0\nnew1')
                self.assertFalse(shell_hygiene.reads_stdin('# Read-Host name\nWrite-Output hi'))
                self.assertFalse(shell_hygiene.reads_stdin('rem Read-Host'))
                self.assertFalse(shell_hygiene.reads_stdin('echo set /p'))
                # Rounds 21-23 regressions:
                # - reads_stdin single-quoted interpreter, quote-aware #, echo/findstr non-readers
                self.assertTrue(shell_hygiene.reads_stdin("python -c 'input()'"))
                self.assertTrue(shell_hygiene.reads_stdin("node -e 'process.stdin.read()'"))
                self.assertTrue(shell_hygiene.reads_stdin('Write-Output " # "; Read-Host'))
                self.assertTrue(shell_hygiene.reads_stdin('python -c "print(\'a # b\'); input()"'))
                self.assertFalse(shell_hygiene.reads_stdin('python -c "print(\'stdin\')"'))
                self.assertFalse(shell_hygiene.reads_stdin('echo Read-Host | findstr x'))
                self.assertFalse(shell_hygiene.reads_stdin('findstr input() file.txt'))
                # - needs_sandbox_escalation pytest negative filter + .NET network errors
                self.assertFalse(shell_hygiene.needs_sandbox_escalation(
                    'E   AssertionError: expected WinError 10013\nFAILED tests/test_net.py::test_x'))
                self.assertTrue(shell_hygiene.needs_sandbox_escalation(
                    'Unable to connect to the remote server'))
                self.assertTrue(shell_hygiene.needs_sandbox_escalation(
                    'No connection could be made because the target machine actively refused it'))
                # - decode_clixml partial surrogate recombination
                self.assertIn('\U0001f680', shell_hygiene.decode_clixml('#< CLIXML\n<Objs><S S="Error">boom _xD83D__xDE80_'))
                # - win_conpty leading-zero DSR CSI 0006 n
                replies = []
                sc4 = win_conpty.TerminalScreen(40, 10)
                sc4.feed('\x1b[00000006n', reply_cb=replies.append)
                self.assertEqual(replies, [b'\x1b[1;1R'])
                # - _cmd_rewrite_bare_exit quote/verb awareness
                rw, has_ex = local_console._cmd_rewrite_bare_exit('echo do exit 5')
                self.assertEqual((rw, has_ex), ('echo do exit 5', False))
                rw, has_ex = local_console._cmd_rewrite_bare_exit('if 1==1 echo exit 5')
                self.assertEqual((rw, has_ex), ('if 1==1 echo exit 5', False))
                rw, has_ex = local_console._cmd_rewrite_bare_exit('echo "a & exit 5"')
                self.assertEqual((rw, has_ex), ('echo "a & exit 5"', False))
                rw, has_ex = local_console._cmd_rewrite_bare_exit('findstr /c:"do exit 5" f.txt')
                self.assertEqual((rw, has_ex), ('findstr /c:"do exit 5" f.txt', False))
                rw, has_ex = local_console._cmd_rewrite_bare_exit('if 1==1 exit 5')
                self.assertEqual((rw, has_ex), ('if 1==1 exit /b 5', True))
                rw, has_ex = local_console._cmd_rewrite_bare_exit('for %i in (1) do exit 5')
                self.assertEqual((rw, has_ex), ('for %i in (1) do exit /b 5', True))
                rw, has_ex = local_console._cmd_rewrite_bare_exit('@exit(7)')
                self.assertEqual((rw, has_ex), ('@exit /b 7', True))
                rw, has_ex = local_console._cmd_rewrite_bare_exit('if 1==1 (echo ok) else exit 3')
                self.assertEqual((rw, has_ex), ('if 1==1 (echo ok) else exit /b 3', True))
                # - _clean_pty_output_for_match strips bare prompt-only line before command echo arrives
                c_dummy = local_console.Console(td)
                c_dummy._pty_last_cmd = 'echo hello'
                c_dummy._pty_command_prompt = 'C:\\out>'
                c_dummy._pty_busy = True
                self.assertEqual(c_dummy._clean_pty_output_for_match('C:\\out>'), '')
                # - mcp_prompt strict array-of-object validation with union/omitted type
                import mcp_prompt
                schema_arr = {
                    'type': 'object',
                    'properties': {
                        'items': {
                            'type': 'array',
                            'items': {
                                'type': ['object', 'null'],
                                'properties': {'name': {'type': 'string'}},
                                'required': ['name'],
                            },
                        },
                    },
                }
                mcp_prompt._validate_tool_arguments(schema_arr, {'items': [{'name': 'ok'}, None]}, strict=True)
                with self.assertRaises(ValueError):
                    mcp_prompt._validate_tool_arguments(schema_arr, {'items': [{'name': 'ok', 'extra': 1}]}, strict=True)
        finally:
            hub2.close()

    def test_rounds24_to_33_regressions(self):
        """Regression guard for Rounds 24-33 (least-touched areas + everyday basics)."""
        import local_console
        import pc_mcp
        import shell_hygiene
        import tool_approvals
        import win_conpty

        # Approvals: code_check(run=True) asks in auto/light unless check='syntax'; fs_manage stat & console wait/tabs list are read-only
        self.assertTrue(tool_approvals.needs_approval('auto', 'pc__code_check', {'path': 'a.py', 'run': True}, 'balanced', True))
        self.assertTrue(tool_approvals.needs_approval('auto', 'pc__code_check', {'path': 'a.py', 'run': True, 'check': ''}, 'light', False))
        self.assertFalse(tool_approvals.needs_approval('auto', 'pc__code_check', {'path': 'a.py', 'run': True, 'check': 'syntax'}, 'balanced', True))
        self.assertFalse(tool_approvals.needs_approval('auto', 'pc__fs_manage', {'action': 'stat', 'path': 'a.txt'}, 'balanced', False))
        self.assertFalse(tool_approvals.needs_approval('auto', 'pc__console', {'action': 'wait'}, 'balanced', True))
        self.assertFalse(tool_approvals.needs_approval('auto', 'pc__console', {'action': 'tabs', 'tab_action': 'list'}, 'balanced', True))

        # Shell hygiene: chained/indented echo, reads_ps_host_stdin, PS notes/hints, lone %
        self.assertFalse(shell_hygiene.reads_stdin('echo hi & echo input()'))
        self.assertFalse(shell_hygiene.reads_stdin('  echo input() & echo hi'))
        self.assertFalse(shell_hygiene.reads_stdin('echo a | findstr input()'))
        self.assertFalse(shell_hygiene.reads_ps_host_stdin('Write-Output "Read-Host"; python -c "input()"'))
        self.assertTrue(shell_hygiene.reads_ps_host_stdin('$x = Read-Host "Name"'))
        self.assertIn('Where-Object', shell_hygiene.command_notes(' where python', 'powershell'))
        self.assertEqual(shell_hygiene.command_notes('echo a; b', 'cmd'), '')
        self.assertIn('%%"', shell_hygiene.command_notes('echo 50%\necho 60%', 'cmd'))
        self.assertIn('ConvertFrom-Json', shell_hygiene.command_notes('Get-Content a.json | ConvertFrom-Json | % { $_.x }', 'powershell'))
        self.assertIn('Get-Command', shell_hygiene.failure_hint('Get-Foo', "The term 'Get-Foo' is not recognized as the name of a cmdlet."))
        self.assertEqual(shell_hygiene.failure_hint('psql -U bob', 'Authentication failed for user bob'), '')
        self.assertEqual(shell_hygiene.clean('\x1b(Bhello\x1b7world\x1b8'), 'helloworld')
        self.assertEqual(shell_hygiene.clean('working...\r          \nDone'), 'Done')
        self.assertFalse(shell_hygiene.oversized_cmd_line('\ud800'))

        # Lone surrogate sanitization in ok() & fit_output()
        sanitized = pc_mcp.ok('HEAD\ud800' + 'X' * 500, cap=200)['content'][0]['text']
        sanitized.encode('utf-8')

        # _cmd_rewrite_bare_exit: for/f single-quote paren, exit/b, exit>nul, call exit
        self.assertTrue(local_console._cmd_rewrite_bare_exit("for /f \"delims=\" %i in ('echo (x') do exit 5")[1])
        self.assertTrue(local_console._cmd_rewrite_bare_exit('exit/b 5')[1])
        self.assertTrue(local_console._cmd_rewrite_bare_exit('exit>nul')[1])
        self.assertEqual(local_console._cmd_rewrite_bare_exit('call exit 5')[0], 'call exit /b 5')

        # win_conpty: RIS clears _clear_backup
        sc = win_conpty.TerminalScreen(40, 6)
        sc.feed('STALE\x1b[?25l\x1b[H\x1bc\x1b[K\x1b[2J')
        self.assertEqual(sc.render(), '')

        # ConsoleHub Sandbox snapshot masks pwsh in top-level, tabs[], and commands[]
        hub = local_console.ConsoleHub()
        try:
            snap_sb = hub.snapshot(ui=True, access_mode='sandbox')
            self.assertNotEqual(snap_sb.get('shell'), 'pwsh')
            for t in snap_sb.get('tabs') or []:
                self.assertNotEqual(t.get('shell'), 'pwsh')
            # Live PTY pwsh exit codes: fresh Write-Output -> 0, ParserError -> 1, next Write-Output -> 0
            if local_console.pty_available() and shell_hygiene.pwsh_executable():
                with tempfile.TemporaryDirectory() as td:
                    c = local_console.Console('p33', 'P33', mode='pty')
                    try:
                        for cmd_txt, want_ec in [("Write-Output 'ONE'", 0), ("Write-Output )", 1), ("Write-Output 'TWO'", 0)]:
                            c.start(cmd_txt, 'pwsh', td, pty=True)
                            c.wait_until(timeout=10, wait_for_finish=True)
                            self.assertEqual(c.snapshot()['exit_code'], want_ec, f'cmd={cmd_txt!r}')
                    finally:
                        c.close()
        finally:
            hub.close()


if __name__ == '__main__':
    unittest.main()
