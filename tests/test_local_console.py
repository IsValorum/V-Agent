import sys,tempfile,time,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agent'))
from local_console import Console

class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.console=Console()
    def tearDown(self):
        self.console.close();self.tmp.cleanup()
    def wait(self,predicate,timeout=25):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            state=self.console.snapshot()
            if predicate(state):return state
            time.sleep(0.05)
        self.fail('Console state did not settle: '+repr(self.console.snapshot()))
    def run_command(self,command,shell='powershell'):
        self.console.start(command,shell,self.tmp.name)
        return self.wait(lambda state:not state['running'])
    def test_powershell_output_utf8_and_exit_code(self):
        final=self.run_command("Write-Output 'hola, ñandú'")
        self.assertIn('hola, ñandú',final['run_text'])
        self.assertEqual(final['exit_code'],0)
        self.assertIn('PS ',final['text'])
    def test_session_persists_between_commands(self):
        self.run_command("Write-Output 'primera'")
        final=self.run_command("Write-Output 'segunda'")
        self.assertIn('segunda',final['run_text'])
        self.assertNotIn('primera',final['run_text'])
        self.assertIn('segunda',final['text'])
    def test_native_exit_code_is_reported(self):
        final=self.run_command('cmd /c exit 7')
        self.assertEqual(final['exit_code'],7)
    def test_cmd_output_and_cwd(self):
        final=self.run_command('echo raiz','cmd')
        self.assertIn('raiz',final['run_text'].lower())
        final=self.run_command('cd','cmd')
        self.assertIn(str(self.tmp.name).lower(),final['run_text'].lower())
        self.assertEqual(final['exit_code'],0)
    def test_rejects_second_command(self):
        self.console.start('Start-Sleep -Seconds 20','powershell',self.tmp.name)
        with self.assertRaises(ValueError):self.console.start("Write-Output 'second'",'powershell',self.tmp.name)
        self.console.stop()
        state=self.wait(lambda item:not item['running'],10)
        self.assertFalse(state['running'])
        final=self.run_command("Write-Output 'después de detener'")
        self.assertIn('después de detener',final['run_text'])
    def test_clear_requires_finished_command(self):
        self.run_command("Write-Output 'lista'")
        self.console.run_output_truncated = True
        state=self.console.clear()
        self.assertEqual(state['text'],'')
        self.assertEqual(state['run_text'],'')
        self.assertFalse(state['run_text_truncated'])
        self.assertIsNone(state['id'])
        self.console.start('Start-Sleep -Seconds 20','powershell',self.tmp.name)
        with self.assertRaises(ValueError):self.console.clear()
        self.console.stop()
    def test_invalid_requests(self):
        for command,shell in [('', 'powershell'),('x','bash'),('x'*16001,'powershell'),(None,'powershell')]:
            with self.assertRaises(ValueError):self.console.start(command,shell,self.tmp.name)
    def test_tracks_live_cwd_and_duration_and_interactive_stdin(self):
        sub=Path(self.tmp.name)/'sub'
        sub.mkdir()
        final=self.run_command('cd sub')
        self.assertEqual(final['exit_code'],0)
        self.assertIsInstance(final['duration_ms'],int)
        self.assertTrue(str(final['cwd']).lower().endswith('sub'))
        # Interactive stdin forwarding during a running Python command
        self.console.start(f'& "{sys.executable}" -c "x=input(); print(\'ECHO:\'+x)"', 'powershell', self.tmp.name)
        time.sleep(0.4)
        self.console.send_input('hola_stdin')
        done=self.wait(lambda s: not s['running'], 15)
        self.assertIn('ECHO:hola_stdin', done['run_text'])
    def test_console_hub_multi_tab_lifecycle(self):
        from local_console import ConsoleHub
        hub=ConsoleHub()
        try:
            snap=hub.snapshot()
            self.assertEqual(snap['active_tab'],'t1')
            self.assertEqual(len(snap['tabs']),1)
            t2=hub.new_tab('cmd',self.tmp.name,'Build')
            self.assertEqual(t2['active_tab'],'t2')
            self.assertEqual(len(t2['tabs']),2)
            ren=hub.rename_tab('t2','Compilacion')
            self.assertEqual(ren['title'],'Compilacion')
            sel=hub.select_tab('t1')
            self.assertEqual(sel['active_tab'],'t1')
            after=hub.close_tab('t2')
            self.assertEqual(len(after['tabs']),1)
            with self.assertRaises(ValueError):
                hub.close_tab('t1')
        finally:
            hub.close()

    def test_cls_clears_output_and_tab_complete_finds_entries(self):
        Path(self.tmp.name,'notas_prueba.txt').write_text('ok',encoding='utf-8')
        Path(self.tmp.name,'carpeta_demo').mkdir(exist_ok=True)
        done=self.run_command('echo hola','cmd')
        self.assertIn('hola',done['text'])
        cleared=self.console.start('cls','cmd',self.tmp.name)
        self.assertEqual(cleared['text'],'')
        comp=self.console.complete('type not',self.tmp.name)
        self.assertEqual(comp['prefix'],'type ')
        self.assertEqual(comp['matches'],['notas_prueba.txt'])
        comp_dir=self.console.complete('cd car',self.tmp.name)
        self.assertEqual(comp_dir['matches'],['carpeta_demo\\'])

    def test_agent_output_is_clean_and_isolated_from_user_tab_switches(self):
        from local_console import ConsoleHub
        hub=ConsoleHub()
        try:
            hub.start("Write-Output 'RESULTADO_9B'",'powershell',self.tmp.name,agent=True)
            end=time.monotonic()+25
            while time.monotonic()<end:
                st=hub.snapshot()
                if not st['running']:
                    break
                time.sleep(0.05)
            # User opens and switches to a second tab in the UI
            hub.new_tab('cmd',self.tmp.name,'Mi terminal')
            self.assertEqual(hub.snapshot(ui=True)['tab_id'],'t2')
            # Agent polling without tab_id still sees its own tab's clean output (no prompt echo in run_text)
            agent_snap=hub.snapshot()
            self.assertEqual(agent_snap['tab_id'],'t1')
            self.assertEqual(agent_snap['exit_code'],0)
            self.assertIn('RESULTADO_9B',agent_snap['run_text'])
            self.assertNotIn('PS ',agent_snap['run_text'])
        finally:
            hub.close()

    def test_pythonutf8_not_forced_and_quiet_env_applied(self):
        import os
        self.console.start(
            f'& "{sys.executable}" -c "import os; print(repr(os.environ.get(\'PYTHONUTF8\')), os.environ.get(\'PYTHONIOENCODING\'), os.environ.get(\'NO_COLOR\'), os.environ.get(\'FORCE_COLOR\'))"',
            'powershell', self.tmp.name, quiet=True,
        )
        done = self.wait(lambda s: not s['running'], 20)
        self.assertEqual(done['exit_code'], 0)
        expected = f"{os.environ.get('PYTHONUTF8')!r} utf-8 1 0"
        self.assertIn(expected, done['run_text'])

    def test_interrupt_keeps_session_for_child_and_falls_back_on_cmdlet(self):
        sub = Path(self.tmp.name) / 'sub_keep'
        sub.mkdir()
        self.run_command('cd /d "' + str(sub) + '"', 'cmd')
        # Child python process: interrupt should kill only python, keeping cmd session & cwd alive.
        self.console.start(f'"{sys.executable}" -c "import time; time.sleep(30)"', 'cmd', self.tmp.name, quiet=True)
        time.sleep(0.5)
        res = self.console.interrupt()
        self.assertEqual(res['interrupted'], 'kept')
        self.assertFalse(res['running'])
        after = self.run_command('cd', 'cmd')
        self.assertIn('sub_keep', after['run_text'].lower())
        # Pure PowerShell cmdlet with no child process: interrupt falls back to stop.
        self.console.start('Start-Sleep -Seconds 30', 'powershell', self.tmp.name, quiet=True)
        time.sleep(0.5)
        res2 = self.console.interrupt()
        self.assertEqual(res2['interrupted'], 'stopped')
        self.assertFalse(res2['running'])

    def test_structured_interrupt_keeps_conhost_and_external_commands_work(self):
        self.console.start(f'"{sys.executable}" -c "import time; time.sleep(30)"', 'cmd', self.tmp.name,
                           quiet=True)
        time.sleep(0.5)
        res = self.console.interrupt()
        self.assertEqual(res['interrupted'], 'kept')
        self.assertFalse(res['running'])
        # Before the fix, conhost.exe was in the recursive children list and got killed: builtins
        # still worked, but every later external command failed with 0xC0000142.
        self.console.start('where ping', 'cmd', self.tmp.name)
        done = self.wait(lambda state: not state['running'], 10)
        self.assertEqual(done['exit_code'], 0, done)
        self.assertIn('ping.exe', done['run_text'].lower(), done)
        self.console.start(f'& "{sys.executable}" -c "import time; time.sleep(30)"', 'powershell',
                           self.tmp.name, quiet=True)
        time.sleep(0.5)
        res = self.console.interrupt()
        self.assertEqual(res['interrupted'], 'kept')
        self.console.start('where.exe ping', 'powershell', self.tmp.name)
        done = self.wait(lambda state: not state['running'], 10)
        self.assertEqual(done['exit_code'], 0, done)
        self.assertIn('ping.exe', done['run_text'].lower(), done)

    def test_agent_gets_dedicated_tab_when_user_tab_has_output(self):
        from local_console import ConsoleHub
        hub = ConsoleHub()
        try:
            hub.start('echo USER_ACTIVE', 'cmd', self.tmp.name)
            end = time.monotonic() + 20
            while time.monotonic() < end and hub.snapshot(ui=True)['running']:
                time.sleep(0.05)
            # Agent starts without tab_id: must NOT hijack user's active tab t1.
            hub.start('echo AGENT_OWN', 'cmd', self.tmp.name, agent=True)
            end = time.monotonic() + 20
            while time.monotonic() < end and hub.snapshot()['running']:
                time.sleep(0.05)
            user_snap = hub.snapshot(ui=True)
            agent_snap = hub.snapshot()
            self.assertEqual(user_snap['tab_id'], 't1')
            self.assertEqual(agent_snap['tab_id'], 't2')
            self.assertEqual(agent_snap['title'], 'Agent')
            self.assertIn('AGENT_OWN', agent_snap['run_text'])
            self.assertNotIn('AGENT_OWN', user_snap['text'])
            # Subsequent agent call reuses t2.
            hub.start('echo AGENT_SECOND', 'cmd', self.tmp.name, agent=True)
            end = time.monotonic() + 20
            while time.monotonic() < end and hub.snapshot()['running']:
                time.sleep(0.05)
            self.assertEqual(hub.snapshot()['tab_id'], 't2')
        finally:
            hub.close()

    def test_cmd_persistent_readline_receives_real_stdin_without_echo_or_prompt_leak(self):
        cmd = 'powershell -NoProfile -Command "$l=[Console]::In.ReadLine(); \'GOT:\' + $l"'
        self.console.start(cmd, 'cmd', self.tmp.name, quiet=True)
        time.sleep(0.45)
        self.console.send_input('REAL_INPUT_123')
        done = self.wait(lambda s: not s['running'], 15)
        self.assertEqual(done['exit_code'], 0)
        self.assertIn('GOT:REAL_INPUT_123', done['run_text'])
        self.assertNotIn('GOT:echo', done['run_text'])
        self.assertNotIn(str(self.tmp.name) + '>', done['run_text'])

    def test_agent_keeps_separate_persistent_tabs_for_cmd_and_powershell(self):
        from local_console import ConsoleHub
        hub = ConsoleHub()
        try:
            sub = Path(self.tmp.name) / 'cmd_dir'
            sub.mkdir()
            hub.start(f'cd /d "{sub}" & set PCTEST=42', 'cmd', self.tmp.name, agent=True)
            while hub.snapshot(shell_name='cmd')['running']:
                time.sleep(0.05)
            cmd_tab = hub.snapshot(shell_name='cmd')['tab_id']

            hub.start('$Y = 7; "PS:$Y"', 'powershell', self.tmp.name, agent=True)
            while hub.snapshot(shell_name='powershell')['running']:
                time.sleep(0.05)
            ps_snap = hub.snapshot(shell_name='powershell')
            self.assertNotEqual(ps_snap['tab_id'], cmd_tab)
            self.assertIn('PS:7', ps_snap['run_text'])

            # Switching back to cmd preserves PCTEST=42 and cwd.
            hub.start('cd & echo PCTEST=%PCTEST%', 'cmd', self.tmp.name, agent=True)
            while hub.snapshot(shell_name='cmd')['running']:
                time.sleep(0.05)
            cmd_snap = hub.snapshot(shell_name='cmd')
            self.assertEqual(cmd_snap['tab_id'], cmd_tab)
            self.assertIn('PCTEST=42', cmd_snap['run_text'])
            self.assertIn('cmd_dir', cmd_snap['run_text'].lower())

            # PowerShell tab still has $Y = 7.
            hub.start('"STILL:$Y"', 'powershell', self.tmp.name, agent=True)
            while hub.snapshot(shell_name='powershell')['running']:
                time.sleep(0.05)
            self.assertIn('STILL:7', hub.snapshot(shell_name='powershell')['run_text'])
        finally:
            hub.close()

    def test_cmd_persistent_preserves_exit_code_and_cleans_temp_cmd(self):
        done = self.run_command('cmd /c exit 7', 'cmd')
        self.assertEqual(done['exit_code'], 7)
        self.assertIsNone(self.console._temp_cmd)

    def test_snapshot_full_returns_entire_output_over_200k(self):
        # Print ~260 KB in persistent PowerShell: polling stays capped at 200 KB, full=True returns start too.
        done = self.run_command('0..8500 | ForEach-Object { "L$_-" + ("x" * 24) }', 'powershell')
        self.assertEqual(done['exit_code'], 0)
        self.assertTrue(done['run_text_truncated'])
        self.assertLessEqual(len(done['run_text']), 200000)
        self.assertNotIn('L0-xxxx', done['run_text'])
        full = self.console.snapshot(full=True)
        self.assertFalse(full['run_text_truncated'])
        self.assertIn('L0-xxxx', full['run_text'])
        self.assertIn('L8500-xxxx', full['run_text'])

    def test_powershell_exit_code_semantics_and_session_survives_exit(self):
        sub = Path(self.tmp.name) / 'ps_keep'
        sub.mkdir()
        done1 = self.run_command(f'$localVal = "persist-ñ"; cd "{sub}"', 'powershell')
        self.assertEqual(done1['exit_code'], 0)
        # Explicit exit 42 reports exit_code=42 without killing the persistent PowerShell session.
        done_exit = self.run_command('exit 42', 'powershell')
        self.assertEqual(done_exit['exit_code'], 42)
        done_alive = self.run_command('"$localVal|$((Get-Location).Path)"', 'powershell')
        self.assertEqual(done_alive['exit_code'], 0)
        self.assertIn('persist-ñ|', done_alive['run_text'])
        self.assertIn('ps_keep', done_alive['run_text'].lower())
        # Native exit 0 followed by throw must fail with exit_code=1, not 0.
        done_throw = self.run_command('cmd /c "exit 0"; throw "boom"', 'powershell')
        self.assertEqual(done_throw['exit_code'], 1)
        self.assertIn('boom', done_throw['run_text'])
        # The same after a native exit 5: a caught exception exits 1 like the stateless wrapper,
        # never the stale native $LASTEXITCODE.
        done_throw_after_native = self.run_command('cmd /c "exit 5"; throw "boom"', 'powershell')
        self.assertEqual(done_throw_after_native['exit_code'], 1)
        # Native exit 5 followed by a succeeding command returns exit_code=0 (matches stateless shell_run).
        done_rec = self.run_command('cmd /c "exit 5"; Write-Output "recovered"', 'powershell')
        self.assertEqual(done_rec['exit_code'], 0)
        self.assertIn('recovered', done_rec['run_text'])
        # Standalone Write-Error reports exit_code=1; Write-Error followed by Write-Output reports 0.
        self.assertEqual(self.run_command('Write-Error "only-err"', 'powershell')['exit_code'], 1)
        self.assertEqual(self.run_command('Write-Error "warn"; Write-Output "ok"', 'powershell')['exit_code'], 0)

    def test_cmd_echo_on_does_not_false_trigger_sentinel_and_idle_stop_keeps_session(self):
        self.run_command('echo on & set KEEP_CMD=777', 'cmd')
        done = self.run_command('ping -n 2 127.0.0.1 >nul & echo VAL=%KEEP_CMD% & exit /b 9', 'cmd')
        self.assertEqual(done['exit_code'], 9)
        self.assertIn('VAL=777', done['run_text'])
        # Calling stop() when idle does not kill the persistent session or wipe variables.
        idle_stop = self.console.stop()
        self.assertFalse(idle_stop['stopped'])
        after = self.run_command('echo STILL=%KEEP_CMD%', 'cmd')
        self.assertEqual(after['exit_code'], 0)
        self.assertIn('STILL=777', after['run_text'])

    def test_prefed_stdin_answers_read_host_and_cmd_set_p(self):
        self.console.start('$ans = Read-Host "Ask"; "PS_GOT:$ans"', 'powershell', self.tmp.name, quiet=True, stdin_text=' Valorum ')
        done_ps = self.wait(lambda s: not s['running'], 15)
        self.assertEqual(done_ps['exit_code'], 0)
        self.assertIn('PS_GOT: Valorum ', done_ps['run_text'])
        self.console.start('set /p ANS=Ask: & echo CMD_GOT:!ANS!', 'cmd', self.tmp.name, quiet=True, stdin_text='HolaCmd')
        done_cmd = self.wait(lambda s: not s['running'], 15)
        self.assertEqual(done_cmd['exit_code'], 0)
        self.assertIn('CMD_GOT:HolaCmd', done_cmd['run_text'])

    def test_smart_completion_dirs_env_and_cmdlets_and_delta_snapshots(self):
        Path(self.tmp.name, 'alpha.txt').write_text('x', encoding='utf-8')
        Path(self.tmp.name, 'alpha_dir').mkdir(exist_ok=True)
        # cd completes directories only
        cd_comp = self.console.complete('cd alp', self.tmp.name)
        self.assertEqual(cd_comp['matches'], ['alpha_dir\\'])
        # PowerShell $env: and cmdlet completions
        self.console.shell = 'powershell'
        env_ps = self.console.complete('echo $env:SYST', self.tmp.name)
        self.assertTrue(any(m.lower().startswith('$env:syst') for m in env_ps['matches']))
        cmdlet_ps = self.console.complete('Get-Child', self.tmp.name)
        self.assertIn('Get-ChildItem', cmdlet_ps['matches'])
        # CMD %VAR% completion
        self.console.shell = 'cmd'
        env_cmd = self.console.complete('echo %SYST', self.tmp.name)
        self.assertTrue(any(m.lower().startswith('%syst') and m.endswith('%') for m in env_cmd['matches']))
        # Delta snapshot returns only new bytes since previous total_chars
        snap1 = self.run_command('echo DELTA_ONE', 'cmd')
        total1 = snap1['total_chars']
        sess1 = snap1['session']
        snap2 = self.run_command('echo DELTA_TWO', 'cmd')
        self.assertEqual(snap2['exit_code'], 0)
        delta = self.console.snapshot_delta(total1, sess1)
        self.assertIn('delta', delta)
        self.assertIn('DELTA_TWO', delta['delta'])
        self.assertNotIn('DELTA_ONE', delta['delta'])

    def test_hub_pty_tab_ctrl_c_wait_and_resize(self):
        from local_console import ConsoleHub, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        hub = ConsoleHub()
        try:
            t2 = hub.new_tab('cmd', self.tmp.name, 'LivePTY', mode='pty')
            self.assertEqual(t2['mode'], 'pty')
            tid = t2['tab_id']
            hub.start('echo PTY_HELLO_88', 'cmd', self.tmp.name, tab_id=tid, agent=True, pty=True)
            waited = hub.wait_output(tab_id=tid, until='PTY_HELLO_88', timeout=8)
            self.assertTrue(waited['until_found'])
            self.assertIn('PTY_HELLO_88', waited.get('screen_text') or '')
            resized = hub.resize(110, 28, tab_id=tid)
            self.assertEqual((resized['cols'], resized['rows']), (110, 28))
            sig = hub.send_signal('ctrl_c', tab_id=tid)
            self.assertTrue(sig.get('signaled'))
            # PowerShell PTY tracks live cwd via OSC 9;9 and exact exit code via OSC 133;D.
            sub = Path(self.tmp.name) / 'pty_sub'
            sub.mkdir()
            tps = hub.new_tab('powershell', self.tmp.name, 'PsOSC', mode='pty')
            ps_id = tps['tab_id']
            hub.start(f'Set-Location "{sub}"; cmd /c exit 7', 'powershell', self.tmp.name, tab_id=ps_id, agent=True, pty=True)
            done = hub.wait_output(tab_id=ps_id, timeout=10, wait_for_finish=True)
            self.assertFalse(done['running'])
            self.assertEqual(done['exit_code'], 7)
            self.assertTrue(str(done['cwd']).lower().endswith('pty_sub'))
        finally:
            hub.close()

    def test_zero_cross_conversation_carryover_and_sandbox_lockdown(self):
        from local_console import ConsoleHub
        ws_a = Path(self.tmp.name) / 'chat_a'
        ws_a_sub = ws_a / 'nested'
        ws_b = Path(self.tmp.name) / 'chat_b'
        ws_a_sub.mkdir(parents=True)
        ws_b.mkdir(parents=True)
        hub = ConsoleHub()
        try:
            # Conversation A sets an env var and changes cwd into nested/
            hub.start(f'cd /d "{ws_a_sub}" & set SECRET_CHAT_A=TOP_SECRET_A', 'cmd', str(ws_a), agent=True, workspace_root=str(ws_a))
            while hub.snapshot(shell_name='cmd')['running']:
                time.sleep(0.05)
            # Same conversation keeps its env var and cwd
            hub.start('echo SAME=%SECRET_CHAT_A% & cd', 'cmd', str(ws_a), agent=True, workspace_root=str(ws_a))
            while hub.snapshot(shell_name='cmd')['running']:
                time.sleep(0.05)
            same = hub.snapshot(shell_name='cmd')
            self.assertIn('SAME=TOP_SECRET_A', same['run_text'])
            self.assertIn('nested', same['run_text'].lower())
            # Switching to Conversation B resets the agent session: zero env/cwd/output carryover!
            hub.start('echo OTHER=%SECRET_CHAT_A% & cd', 'cmd', str(ws_b), agent=True, workspace_root=str(ws_b))
            while hub.snapshot(shell_name='cmd')['running']:
                time.sleep(0.05)
            other = hub.snapshot(shell_name='cmd')
            self.assertNotIn('TOP_SECRET_A', other['run_text'])
            self.assertNotIn('nested', other['run_text'].lower())
            self.assertIn('chat_b', other['run_text'].lower())
            # Lockdown for Sandbox kills all sessions, clears output, and hides pwsh/pty
            locked = hub.lockdown_for_sandbox()
            self.assertEqual(locked['access_mode'], 'sandbox')
            self.assertFalse(locked['pty_available'])
            self.assertEqual(locked['available_shells'], ['cmd', 'powershell'])
            self.assertEqual(len(locked['tabs']), 1)
            self.assertEqual(locked['text'], '')
        finally:
            hub.close()

    def test_sandbox_completion_confinement_and_injection_guards(self):
        inside = Path(self.tmp.name) / 'sandbox_dir'
        inside.mkdir()
        (inside / 'inside_only.txt').write_text('ok', encoding='utf-8')
        # Confined completion finds inside files, refuses parent/drive/env leaks
        ok_comp = self.console.complete('type ins', str(inside), confine_root=str(inside))
        self.assertEqual(ok_comp['matches'], ['inside_only.txt'])
        self.assertEqual(self.console.complete('type ..\\', str(inside), confine_root=str(inside))['matches'], [])
        self.assertEqual(self.console.complete('type C:\\Windows\\', str(inside), confine_root=str(inside))['matches'], [])
        self.console.shell = 'powershell'
        self.assertEqual(self.console.complete('echo $env:SYST', str(inside), confine_root=str(inside))['matches'], [])
        # Null bytes and quotes in set_cwd/start rejected
        with self.assertRaises(ValueError):
            self.console.start('echo hi\x00bad', 'cmd', self.tmp.name)
        with self.assertRaises(ValueError):
            self.console.set_cwd(str(inside) + '" & echo pwn')

    def test_wait_until_does_not_settle_on_silence_or_blank_output(self):
        # Reproduces the console audit: a quiet `ping ... & echo TARGET` returned after 2.5 s
        # with until_found=false just because the start prompt left a newline in run_output.
        self.console.start('ping -n 5 127.0.0.1 >nul & echo WAIT-TARGET', 'cmd', self.tmp.name, quiet=True)
        started = time.monotonic()
        matched, quiet = self.console.wait_until(until='WAIT-TARGET', timeout=20, quiet_seconds=0.3)
        elapsed = time.monotonic() - started
        self.assertTrue(matched, 'wait until must block for the requested text, not for quiet')
        self.assertFalse(quiet)
        self.assertGreater(elapsed, 1.0, 'a quiet command is not a match')
        self.wait(lambda state: not state['running'])

    def test_pty_wait_until_does_not_match_the_echoed_command_line(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('techo', 'EchoUntil', mode='pty')
        try:
            c.start('ping -n 4 127.0.0.1 >nul & echo WAIT-ECHO-TARGET', 'cmd', self.tmp.name, pty=True)
            started = time.monotonic()
            matched, quiet = c.wait_until(until='WAIT-ECHO-TARGET', timeout=20, quiet_seconds=0.3)
            self.assertTrue(matched)
            self.assertGreater(time.monotonic() - started, 1.0,
                               'the command echo must not satisfy until before its actual output')
            c.start('prompt $G', 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=8, wait_for_finish=True)
            self.assertFalse(c.snapshot()['running'])
            c.start('ping -n 4 127.0.0.1 >nul & echo WAIT-ECHO-CUSTOM', 'cmd', self.tmp.name, pty=True)
            started = time.monotonic()
            matched, quiet = c.wait_until(until='WAIT-ECHO-CUSTOM', timeout=20, quiet_seconds=0.3)
            self.assertTrue(matched)
            self.assertGreater(time.monotonic() - started, 1.0,
                               'a custom prompt must not make the echoed command satisfy until')
        finally:
            c.close()

    def test_unknown_tab_id_error_mentions_new_and_tabs(self):
        from local_console import ConsoleHub
        hub = ConsoleHub()
        try:
            with self.assertRaises(ValueError) as caught:
                hub.start('echo x', 'cmd', self.tmp.name, tab_id='missing', agent=True)
            message = str(caught.exception)
            self.assertIn("Console tab 'missing' does not exist", message)
            self.assertIn('tab_id="new"', message)
            self.assertIn('action="tabs"', message)
        finally:
            hub.close()

    def test_kill_signal_reports_reset_and_tab_stays_open(self):
        from local_console import ConsoleHub
        hub = ConsoleHub()
        try:
            hub.start('ping -n 20 127.0.0.1 >nul', 'cmd', self.tmp.name, agent=True,
                      workspace_root=self.tmp.name)
            self.assertTrue(hub.snapshot()['running'])
            tab = hub.snapshot()['tab_id']
            killed = hub.send_signal('kill', tab_id=tab)
            self.assertTrue(killed.get('signaled'))
            self.assertTrue(killed.get('stopped'))
            self.assertEqual(killed.get('signal'), 'kill')
            self.assertIn('tab stays open', killed.get('note', ''))
            self.assertIn(tab, [item['id'] for item in hub.list_tabs()])
            # The killed session is reset but the tab can be used again.
            hub.start('echo AFTER-KILL', 'cmd', self.tmp.name, tab_id=tab, agent=True,
                      workspace_root=self.tmp.name)
            while hub.snapshot(tab_id=tab)['running']:
                time.sleep(0.05)
            self.assertIn('AFTER-KILL', hub.snapshot(tab_id=tab)['run_text'])
        finally:
            hub.close()

    def test_unknown_explicit_tab_never_falls_back_to_active_tab(self):
        from local_console import ConsoleHub
        hub = ConsoleHub()
        try:
            hub.start('echo ACTIVE-TAB', 'cmd', self.tmp.name, agent=True)
            while hub.snapshot()['running']:
                time.sleep(0.05)
            before = hub.snapshot()
            for call in (lambda: hub.snapshot(tab_id='typo'),
                         lambda: hub.wait_output(tab_id='typo', until='x', timeout=1),
                         lambda: hub.stop(tab_id='typo')):
                with self.assertRaisesRegex(ValueError, "Console tab 'typo' does not exist"):
                    call()
            after = hub.snapshot()
            self.assertEqual(after['tab_id'], before['tab_id'])
            self.assertEqual(after['run_text'], before['run_text'])
        finally:
            hub.close()

    def test_second_pty_start_is_rejected_while_busy(self):
        from local_console import ConsoleHub, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        hub = ConsoleHub()
        try:
            created = hub.new_tab('cmd', self.tmp.name, 'PtyBusy', mode='pty')
            tid = created['tab_id']
            first = hub.start('ping -n 20 127.0.0.1 >nul', 'cmd', self.tmp.name, tab_id=tid,
                              agent=True, pty=True)
            self.assertTrue(first['running'])
            with self.assertRaisesRegex(ValueError, 'already running'):
                hub.start('echo SHOULD-NOT-RUN', 'cmd', self.tmp.name, tab_id=tid, agent=True, pty=True)
            snap = hub.snapshot(tab_id=tid)
            self.assertTrue(snap['running'], 'the first command must keep running after the rejected start')
            self.assertEqual(snap['id'], first['id'], 'the rejected start must not replace the running id')
            self.assertNotIn('SHOULD-NOT-RUN', snap.get('run_text') or '')
        finally:
            hub.close()

    def test_second_start_in_pty_does_not_append_to_running_stdin(self):
        # Same bug through Console.start(): a second command used to be written into the stdin of
        # the process still running (ping) instead of being rejected.
        from local_console import pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tpty', 'PtyBusyConsole', mode='pty')
        try:
            first = c.start('ping -n 20 127.0.0.1 >nul', 'cmd', self.tmp.name, pty=True)
            self.assertTrue(first['running'])
            with self.assertRaisesRegex(ValueError, 'already running'):
                c.start('echo SHOULD-NOT-RUN', 'cmd', self.tmp.name, pty=True)
            snap = c.snapshot()
            self.assertTrue(snap['running'])
            self.assertEqual(snap['id'], first['id'])
            self.assertNotIn('SHOULD-NOT-RUN', snap.get('run_text') or '')
        finally:
            c.close()

    def test_pty_command_completion_clears_running_and_agent_running(self):
        from local_console import ConsoleHub, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        hub = ConsoleHub()
        try:
            created = hub.new_tab('cmd', self.tmp.name, 'PtyState', mode='pty', agent=True)
            tid = created['tab_id']
            hub.start('echo PTY-DONE-CHECK', 'cmd', self.tmp.name, tab_id=tid, agent=True, pty=True)
            end = time.monotonic() + 15
            while time.monotonic() < end and hub.snapshot(tab_id=tid)['running']:
                time.sleep(0.05)
            done = hub.snapshot(tab_id=tid)
            self.assertFalse(done['running'], 'the PTY command has finished')
            self.assertTrue(done['pty_alive'], 'the PTY shell must stay alive after the command')
            self.assertFalse(done['agent_running'], 'the Agent indicator must not stay lit after the PTY command')
            self.assertFalse(hub.tabs[tid].running)
        finally:
            hub.close()

    def test_custom_prompt_without_osc_does_not_block_the_next_pty_start(self):
        from local_console import pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        cases = [('cmd', 'prompt $P$G', 'AFTER-CUSTOM-CMD'),
                 ('powershell', "function prompt { 'PS> ' }", 'AFTER-CUSTOM-PS'),
                 ('cmd', 'prompt $G', 'AFTER-BARE-PROMPT'),
                 ('powershell', "function prompt { 'my> ' }", 'AFTER-MY-PROMPT'),
                 ('cmd', 'set PROMPT=$G', 'AFTER-PROMPT-ENV'),
                 ('cmd', "echo it's & prompt $G", 'AFTER-CMD-APOSTROPHE')]
        for shell, prompt_command, marker in cases:
            with self.subTest(shell=shell):
                c = Console('tprompt', 'CustomPrompt', mode='pty')
                try:
                    c.start(prompt_command, shell, self.tmp.name, pty=True)
                    c.wait_until(timeout=8, wait_for_finish=True)
                    self.assertTrue(c._looks_like_lost_pty_prompt())
                    self.assertFalse(c.snapshot()['running'],
                                     'a visible new prompt is enough to settle when OSC was lost')
                    # The marker is gone, but the visible prompt proves the first command ended.
                    c.start('echo ' + marker, shell, self.tmp.name, pty=True)
                    end = time.monotonic() + 8
                    while time.monotonic() < end and not c._looks_like_lost_pty_prompt():
                        time.sleep(0.05)
                    self.assertTrue(c._looks_like_lost_pty_prompt())
                    done = c.snapshot()
                    self.assertFalse(done['running'])
                    self.assertIn(marker, done.get('screen_text') or '')
                finally:
                    c.close()

    def test_prompt_shaped_output_from_a_running_command_does_not_settle_the_pty(self):
        from local_console import pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tfakeprompt', 'FakePrompt', mode='pty')
        try:
            c.start('echo C:\\fake\\^> & ping -n 8 127.0.0.1 >nul', 'cmd', self.tmp.name, pty=True)
            time.sleep(1.2)
            snap = c.snapshot()
            self.assertTrue(snap['running'], 'echoed prompt-shaped text must not settle a live command')
            self.assertFalse(c._looks_like_lost_pty_prompt(),
                             'the cursor is on the next (empty) line, so this is output, not a prompt')
            with self.assertRaisesRegex(ValueError, 'already running'):
                c.start('echo SHOULD-NOT-RUN', 'cmd', self.tmp.name, pty=True)
        finally:
            c.close()

    def test_quoted_prompt_words_do_not_settle_a_running_powershell_pty(self):
        from local_console import pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tquotedprompt', 'QuotedPrompt', mode='pty')
        try:
            c.start("Write-Host -NoNewline 'function prompt {x}'; Start-Sleep -Seconds 5",
                    'powershell', self.tmp.name, pty=True)
            time.sleep(1.0)
            self.assertTrue(c.snapshot()['running'],
                            'the words function prompt inside a string do not change the prompt')
            with self.assertRaisesRegex(ValueError, 'already running'):
                c.start('echo SHOULD-NOT-RUN', 'powershell', self.tmp.name, pty=True)
        finally:
            c.close()

    def test_progress_text_or_ampersand_scriptblock_does_not_settle_a_running_pty(self):
        from local_console import pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        commands = [
            "Write-Host -NoNewline 'Download 10%'; Start-Sleep -Seconds 4",
            "& { Write-Host -NoNewline 'working'; Start-Sleep -Seconds 4 }",
            "Write-Host -NoNewline 'working>'; Start-Sleep -Seconds 4",
        ]
        for command in commands:
            with self.subTest(command=command[:30]):
                c = Console('tprogress', 'ProgressPrompt', mode='pty')
                try:
                    c.start(command, 'powershell', self.tmp.name, pty=True)
                    time.sleep(0.8)
                    self.assertTrue(c.snapshot()['running'],
                                    'progress text and script blocks are not shell prompts')
                    with self.assertRaisesRegex(ValueError, 'already running'):
                        c.start('echo SHOULD-NOT-RUN', 'powershell', self.tmp.name, pty=True)
                finally:
                    c.close()

    def test_dot_sourced_arbitrary_prompt_still_settles_and_accepts_next_start(self):
        from local_console import pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        pscript = Path(self.tmp.name) / 'theme.ps1'
        pscript.write_text("function prompt { 'CUSTOM_PS' }", encoding='utf-8')
        bscript = Path(self.tmp.name) / 'theme.cmd'
        bscript.write_text('@echo off\r\nprompt CUSTOM_CMD\r\n', encoding='ascii')
        cases = [('powershell', '. "' + str(pscript) + '"', 'AFTER-DOT-PS'),
                 ('cmd', 'call "' + str(bscript) + '"', 'AFTER-DOT-CMD'),
                 ('cmd', 'call theme', 'AFTER-CALL-THEME')]
        for shell, invocation, marker in cases:
            with self.subTest(shell=shell):
                c = Console('tdotprompt', 'DotPrompt', mode='pty')
                try:
                    c.start(invocation, shell, self.tmp.name, pty=True)
                    c.wait_until(timeout=8, wait_for_finish=True)
                    self.assertTrue(c._looks_like_lost_pty_prompt())
                    self.assertFalse(c.snapshot()['running'])
                    c.start('echo ' + marker, shell, self.tmp.name, pty=True)
                    c.wait_until(timeout=8, wait_for_finish=True)
                    done = c.snapshot()
                    self.assertFalse(done['running'])
                    self.assertIn(marker, done.get('screen_text') or '')
                finally:
                    c.close()

    def test_sandbox_run_resets_agent_read_pointer(self):
        from unittest.mock import patch
        with patch('sandbox_exec.run', return_value='exit=0\n[stdout]\nFIRST-OUTPUT'):
            self.console.run_sandboxed('echo first', 'cmd', self.tmp.name, timeout=5)
            self.wait(lambda state: not state['running'], 5)
            self.assertIn('FIRST-OUTPUT', self.console.read_new_output(advance=True))
        with patch('sandbox_exec.run', return_value='exit=0\n[stdout]\nTARGET-AT-START ' + 'x' * 200):
            self.console.run_sandboxed('echo second', 'cmd', self.tmp.name, timeout=5)
            matched, quiet = self.console.wait_until(until='TARGET-AT-START', timeout=2)
            self.assertTrue(matched, 'new Sandbox output must be visible from its first character')
            self.assertIn('TARGET-AT-START', self.console.read_new_output(advance=True))

    def test_sandbox_interrupt_cancels_worker_before_reporting_stopped(self):
        import threading
        from unittest.mock import patch
        entered = threading.Event()

        def fake_run(*args, **kwargs):
            cancel_event = kwargs.get('cancel_event')
            entered.set()
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    raise RuntimeError('Command cancelled by user.')
                time.sleep(0.02)
            return 'exit=0\n[stdout]\nNEVER-FINISHED'

        with patch('sandbox_exec.run', side_effect=fake_run):
            self.console.run_sandboxed('echo long', 'cmd', self.tmp.name, timeout=30)
            self.assertTrue(entered.wait(1), 'the simulated MXC worker never started')
            worker = self.console._sandbox_thread
            self.assertTrue(worker.is_alive())
            snap = self.console.interrupt()
            self.assertEqual(snap.get('interrupted'), 'stopped')
            self.assertTrue(snap.get('stopped'))
            self.assertFalse(snap.get('running'))
            self.assertFalse(worker.is_alive(), 'stop must confirm the Sandbox worker has ended')

    def test_unconfirmed_sandbox_interrupt_is_not_labelled_idle(self):
        from unittest.mock import patch

        class AliveThread:
            def is_alive(self):
                return True

        self.console.mode = 'structured'
        self.console.running = True
        self.console.proc = None
        self.console._sandbox_thread = AliveThread()
        with patch.object(self.console, 'stop',
                          return_value={'stopped': False, 'running': False, 'interrupted': None}):
            snap = self.console.interrupt()
        self.assertEqual(snap['interrupted'], 'stop_pending')
        self.assertIn('still stopping', snap.get('note', ''))

    def test_owner_id_isolates_two_chats_that_share_the_workspace_folder(self):
        from local_console import ConsoleHub
        hub = ConsoleHub()
        try:
            def run(command, owner):
                started = hub.start(command, 'cmd', self.tmp.name, agent=True,
                                    workspace_root=self.tmp.name, owner_id=owner)
                tid = started['tab_id']
                while hub.snapshot(tab_id=tid)['running']:
                    time.sleep(0.05)
                return hub.snapshot(tab_id=tid)['run_text']

            run('set CHAT_OWNER_VAR=from-chat-a', 'chat-a')
            other = run('if defined CHAT_OWNER_VAR (echo LEAKED) else (echo CLEAN)', 'chat-b')
            self.assertIn('CLEAN', other)
            self.assertNotIn('LEAKED', other)
            run('set CHAT_B_VAR=kept-in-b', 'chat-b')
            same = run('echo OWN=%CHAT_B_VAR%', 'chat-b')
            self.assertIn('OWN=kept-in-b', same, 'the same conversation must keep its own session')
            back = run('echo BACK=%CHAT_OWNER_VAR%', 'chat-a')
            self.assertIn('BACK=from-chat-a', back,
                          'each conversation keeps its own persistent tab instead of resetting on switch')
        finally:
            hub.close()

    def test_busy_tab_of_another_conversation_is_not_reset_or_stolen(self):
        from local_console import ConsoleHub
        hub = ConsoleHub()
        try:
            hub.start('ping -n 20 127.0.0.1 >nul', 'cmd', self.tmp.name, agent=True,
                      workspace_root=self.tmp.name, owner_id='chat-a')
            first = hub.snapshot(tab_id=hub.snapshot()['tab_id'])
            self.assertTrue(first['running'])
            second = hub.start('echo B-IN-OWN-TAB', 'cmd', self.tmp.name, agent=True,
                               workspace_root=self.tmp.name, owner_id='chat-b')
            self.assertNotEqual(second['tab_id'], first['tab_id'],
                                'another conversation must get its own tab, not steal the busy one')
            end = time.monotonic() + 15
            while time.monotonic() < end and hub.snapshot(tab_id=second['tab_id'])['running']:
                time.sleep(0.05)
            self.assertIn('B-IN-OWN-TAB', hub.snapshot(tab_id=second['tab_id'])['run_text'])
            self.assertTrue(hub.snapshot(tab_id=first['tab_id'])['running'])
            # Explicitly naming the busy tab of another conversation is still refused.
            with self.assertRaisesRegex(ValueError, 'another conversation'):
                hub.start('echo SHOULD-NOT-KILL-A', 'cmd', self.tmp.name, tab_id=first['tab_id'],
                          agent=True, workspace_root=self.tmp.name, owner_id='chat-b')
            after = hub.snapshot(tab_id=first['tab_id'])
            self.assertTrue(after['running'], 'the other chat command must survive the rejected start')
            self.assertEqual(after['id'], first['id'])
        finally:
            hub.close()

    def test_owner_scoped_console_defaults_do_not_leak_to_ownerless_calls(self):
        from local_console import ConsoleHub
        hub = ConsoleHub()
        try:
            hub.start('echo USER-TAB', 'cmd', self.tmp.name)
            end = time.monotonic() + 15
            while time.monotonic() < end and hub.snapshot(ui=True)['running']:
                time.sleep(0.05)
            a = hub.start('set FROM_A=alpha', 'cmd', self.tmp.name, agent=True,
                          workspace_root=self.tmp.name, owner_id='chat-a')
            self._wait_tab(hub, a['tab_id'])
            b = hub.start('set FROM_B=beta', 'cmd', self.tmp.name, agent=True,
                          workspace_root=self.tmp.name, owner_id='chat-b')
            self._wait_tab(hub, b['tab_id'])
            self.assertNotEqual(a['tab_id'], b['tab_id'])
            self.assertEqual(
                hub.snapshot(ui=False, shell_name='cmd', owner_id='chat-a')['tab_id'], a['tab_id'])
            self.assertEqual(
                hub.snapshot(ui=False, shell_name='cmd', owner_id='chat-b')['tab_id'], b['tab_id'])
            self.assertEqual(
                hub.wait_output(shell_name='cmd', owner_id='chat-a', timeout=1)['tab_id'], a['tab_id'])
            self.assertEqual(hub.snapshot(ui=False, shell_name='cmd')['tab_id'], 't1',
                             'owner-scoped tabs must not become the default for legacy/ownerless calls')
            hub.select_tab(a['tab_id'])
            with self.assertRaisesRegex(ValueError, 'no console tab'):
                hub.snapshot(ui=False, owner_id='chat-without-tab')
            self.assertEqual(hub.snapshot(ui=False, owner_id='chat-b')['tab_id'], b['tab_id'])
            hub.select_tab('t1')
            legacy = hub.start('echo LEGACY-OWNERLESS', 'cmd', self.tmp.name, agent=True)
            self.assertNotIn(legacy['tab_id'], (a['tab_id'], b['tab_id'], 't1'))
            self._wait_tab(hub, legacy['tab_id'])
            self.assertEqual(hub.snapshot(tab_id=a['tab_id'])['tab_id'], a['tab_id'])
            self.assertEqual(hub.snapshot(ui=False, shell_name='cmd', owner_id='chat-a')['tab_id'], a['tab_id'])
            back = hub.start('echo BACK-A=%FROM_A%', 'cmd', self.tmp.name, agent=True,
                             workspace_root=self.tmp.name, owner_id='chat-a')
            self.assertEqual(back['tab_id'], a['tab_id'])
            back = self._wait_tab(hub, a['tab_id'])
            self.assertIn('BACK-A=alpha', back['run_text'])
        finally:
            hub.close()

    def test_rejected_explicit_tab_start_does_not_claim_other_owner_tab(self):
        from local_console import ConsoleHub
        hub = ConsoleHub()
        try:
            a = hub.start('ping -n 20 127.0.0.1 >nul', 'cmd', self.tmp.name, agent=True,
                          workspace_root=self.tmp.name, owner_id='chat-a')
            b = hub.start('echo OWN-B', 'cmd', self.tmp.name, agent=True,
                          workspace_root=self.tmp.name, owner_id='chat-b')
            self._wait_tab(hub, b['tab_id'])
            with self.assertRaises(ValueError) as caught:
                hub.start('echo HIJACK', 'cmd', self.tmp.name, tab_id=a['tab_id'], agent=True,
                          workspace_root=self.tmp.name, owner_id='chat-b')
            msg = str(caught.exception)
            self.assertIn('tab_id="new"', msg)
            self.assertNotIn('tab_action', msg)
            # chat-b's default tab must still be its own tab, not chat-a's busy tab.
            self.assertEqual(hub.snapshot(ui=False, shell_name='cmd', owner_id='chat-b')['tab_id'], b['tab_id'])
            self.assertEqual(hub.snapshot(ui=False, owner_id='chat-b')['tab_id'], b['tab_id'])
            self.assertTrue(hub.snapshot(tab_id=a['tab_id'])['running'])
        finally:
            hub.close()

    def test_explicit_takeover_of_idle_tab_detaches_previous_owner(self):
        from local_console import ConsoleHub
        hub = ConsoleHub()
        try:
            a = hub.start('echo OWNER-A', 'cmd', self.tmp.name, agent=True,
                          workspace_root=self.tmp.name, owner_id='chat-a')
            self._wait_tab(hub, a['tab_id'])
            hub.select_tab(a['tab_id'])
            b = hub.start('echo OWNER-B', 'cmd', self.tmp.name, tab_id=a['tab_id'], agent=True,
                          workspace_root=self.tmp.name, owner_id='chat-b')
            self._wait_tab(hub, b['tab_id'])
            self.assertEqual(hub.snapshot(ui=False, owner_id='chat-b')['tab_id'], a['tab_id'])
            with self.assertRaisesRegex(ValueError, 'no console tab'):
                hub.snapshot(ui=False, owner_id='chat-a')
        finally:
            hub.close()

    def test_sandbox_stop_pending_blocks_overlap_and_second_interrupt_stays_pending(self):
        from unittest.mock import patch

        class AliveThread:
            def is_alive(self):
                return True

        self.console.mode = 'structured'
        self.console.running = False
        self.console.proc = None
        self.console._sandbox_thread = AliveThread()
        with self.assertRaisesRegex(ValueError, 'still stopping'):
            self.console.run_sandboxed('echo OVERLAP', 'cmd', self.tmp.name, timeout=5)
        with patch.object(self.console, 'stop',
                          return_value={'stopped': False, 'running': False, 'interrupted': None}):
            snap = self.console.interrupt()
        self.assertEqual(snap['interrupted'], 'stop_pending')

    def test_structured_signals_report_signaled_and_signal_name(self):
        # Idle ctrl_c reports signaled=False and signal='ctrl_c' (never None).
        idle = self.console.send_signal('ctrl_c')
        self.assertFalse(idle['signaled'])
        self.assertEqual(idle['signal'], 'ctrl_c')
        self.assertEqual(idle['interrupted'], 'idle')
        # Running ctrl_c reports signaled=True and signal='ctrl_c'.
        self.console.start('ping -n 20 127.0.0.1 >nul', 'cmd', self.tmp.name, quiet=True)
        time.sleep(0.3)
        res = self.console.send_signal('ctrl_c')
        self.assertTrue(res['signaled'])
        self.assertEqual(res['signal'], 'ctrl_c')
        self.assertIn(res['interrupted'], ('kept', 'stopped'))
        # Null byte in non-raw input is rejected.
        with self.assertRaises(ValueError):
            self.console.send_input('abc\x00def')

    def test_pty_set_cwd_is_rejected_while_command_is_running(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tcwdbusy', 'CwdBusy', mode='pty')
        try:
            c.start('ping -n 20 127.0.0.1 >nul', 'cmd', self.tmp.name, pty=True)
            with self.assertRaisesRegex(ValueError, 'Stop the running command'):
                c.set_cwd(self.tmp.name)
        finally:
            c.close()

    @staticmethod
    def _wait_tab(hub, tid, timeout=15):
        end = time.monotonic() + timeout
        snap = hub.snapshot(tab_id=tid)
        while time.monotonic() < end and snap['running']:
            time.sleep(0.05)
            snap = hub.snapshot(tab_id=tid)
        return snap

if __name__=='__main__':unittest.main()
