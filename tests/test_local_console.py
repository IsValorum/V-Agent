import re,sys,tempfile,time,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agent'))
from local_console import Console

class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.console=Console()
    def tearDown(self):
        self.console.close()
        # ConPTY child handles can outlive taskkill by a few milliseconds on Windows; retry the
        # temporary-folder cleanup instead of reporting a transient WinError 32 as a test failure.
        for attempt in range(50):
            try:
                self.tmp.cleanup()
                return
            except PermissionError:
                if attempt == 49:
                    raise
                time.sleep(0.2)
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

    def test_pty_output_survives_scrollback_overflow(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tcapture', 'CaptureOverflow', mode='pty')
        try:
            c.start('echo START_MARK & for /L %i in (1,1,3500) do @echo L%i', 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=20, wait_for_finish=True)
            snap = c.snapshot()
            self.assertFalse(snap['running'])
            self.assertFalse(snap['run_text_truncated'])
            self.assertIn('START_MARK', snap['run_text'])
            self.assertIn('\nL1\n', '\n' + snap['run_text'] + '\n')
            self.assertIn('L3500', snap['run_text'])
            full = c.snapshot(full=True)
            self.assertIn('START_MARK', full['run_text'])
            self.assertIn('L3500', full['run_text'])
        finally:
            c.close()

    def test_pty_large_preview_has_full_output_available(self):
        import shutil
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        shell = 'pwsh' if shutil.which('pwsh') else 'powershell'
        c = Console('tfullpty', 'FullPTY', mode='pty')
        try:
            c.start('0..4500 | ForEach-Object { "L" + $_ + ("x" * 90) }', shell, self.tmp.name, pty=True)
            c.wait_until(timeout=30, wait_for_finish=True)
            preview = c.snapshot()
            self.assertTrue(preview['run_text_truncated'])
            self.assertLessEqual(len(preview['run_text']), 200000)
            full = c.snapshot(full=True)
            self.assertFalse(full['run_text_truncated'])
            self.assertIn('L0' + 'x' * 90, full['run_text'])
            self.assertIn('L4500' + 'x' * 90, full['run_text'])
        finally:
            c.close()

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
        # A command that reads %ERRORLEVEL% receives the real code of the previous command.
        explicit = self.run_command('echo STILL=%KEEP_CMD% EL=%ERRORLEVEL%', 'cmd')
        self.assertEqual(explicit['exit_code'], 9)
        self.assertIn('STILL=777 EL=9', explicit['run_text'])
        # A plain built-in command starts from a clean code: the v1.3.39 wrapper no longer carries
        # a stale ERRORLEVEL into the next unrelated command.
        after = self.run_command('echo STILL=%KEEP_CMD%', 'cmd')
        self.assertEqual(after['exit_code'], 0)
        self.assertIn('STILL=777', after['run_text'])

    def test_prefed_stdin_answers_read_host_and_cmd_set_p(self):
        self.console.start('$ans = Read-Host "Ask"; "PS_GOT:$ans"', 'powershell', self.tmp.name, quiet=True, stdin_text=' Valorum ')
        done_ps = self.wait(lambda s: not s['running'], 15)
        self.assertEqual(done_ps['exit_code'], 0)
        self.assertIn('PS_GOT: Valorum ', done_ps['run_text'])
        self.console.start('setlocal enabledelayedexpansion\nset /p ANS=Ask: & echo CMD_GOT:!ANS!',
                           'cmd', self.tmp.name, quiet=True, stdin_text='HolaCmd')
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
            finished = hub.wait_output(tab_id=tid, timeout=8, wait_for_finish=True)
            self.assertFalse(finished['running'])
            hub.start('timeout /t 30 /nobreak', 'cmd', self.tmp.name, tab_id=tid, agent=True, pty=True)
            time.sleep(0.4)
            sig = hub.send_signal('ctrl_c', tab_id=tid)
            self.assertTrue(sig.get('signaled'))
            self.assertEqual(sig.get('interrupted'), 'kept')
            self.assertFalse(sig.get('running'))
            idle = hub.send_signal('ctrl_c', tab_id=tid)
            self.assertFalse(idle.get('signaled'))
            self.assertEqual(idle.get('interrupted'), 'idle')
            self.assertFalse(idle.get('running'))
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

    def test_pty_input_until_ignores_the_typed_echo_in_a_repl(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tinputecho', 'InputEcho', mode='pty')
        try:
            c.start(f'"{sys.executable}" -u', 'cmd', self.tmp.name, pty=True)
            end = time.monotonic() + 10
            while time.monotonic() < end and '>>>' not in (c.snapshot().get('screen_text') or ''):
                time.sleep(0.05)
            self.assertIn('>>>', c.snapshot().get('screen_text') or '')
            c.send_input("import time; time.sleep(1.2); print('IN-ECHO-TARGET')")
            started = time.monotonic()
            matched, quiet = c.wait_until(until='IN-ECHO-TARGET', timeout=15, quiet_seconds=0.3)
            self.assertTrue(matched)
            self.assertGreater(time.monotonic() - started, 0.8,
                               'the echoed input line must not satisfy until before the REPL prints it')
            fresh = c.read_new_output()
            self.assertIn('IN-ECHO-TARGET', fresh)
            c.send_input('exit()')
            c.wait_until(timeout=8, wait_for_finish=True)
            self.assertFalse(c.snapshot()['running'])
        finally:
            c.close()

    def test_pty_input_until_ignores_the_readkey_command_echo(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('treadkey', 'ReadKeyEcho', mode='pty')
        try:
            c.start('pwsh -NoProfile', 'cmd', self.tmp.name, pty=True)
            end = time.monotonic() + 10
            while time.monotonic() < end and 'PS ' not in (c.snapshot().get('screen_text') or ''):
                time.sleep(0.05)
            self.assertIn('PS ', c.snapshot().get('screen_text') or '')
            c.send_input('$k=[Console]::ReadKey(); Write-Host "KEY=" $k.Key')
            matched, quiet = c.wait_until(until='KEY=', timeout=0.8, quiet_seconds=0.3)
            self.assertFalse(matched, 'the echoed ReadKey command must not satisfy until')
            self.assertTrue(c.snapshot()['running'])
            c.send_input('a')
            matched, quiet = c.wait_until(until='KEY= a', timeout=8, quiet_seconds=0.3)
            self.assertTrue(matched)
            self.assertIn('KEY= A', c.snapshot().get('screen_text') or '')
        finally:
            c.close()

    def test_structured_stop_records_duration_and_closes_the_command_log(self):
        self.console.start('ping -n 30 127.0.0.1 >nul', 'cmd', self.tmp.name)
        time.sleep(0.6)
        stopped = self.console.stop()
        self.assertTrue(stopped['stopped'])
        self.assertFalse(stopped['running'])
        self.assertIsNone(stopped['exit_code'])
        self.assertIsInstance(stopped['duration_ms'], int)
        self.assertGreaterEqual(stopped['duration_ms'], 300)
        last = self.console.commands[-1]
        self.assertFalse(last['running'])
        self.assertIsNone(last['exit_code'])
        self.assertEqual(last['duration_ms'], stopped['duration_ms'])
        final = self.run_command('echo AFTER-STOP', 'cmd')
        self.assertIn('AFTER-STOP', final['run_text'])
        self.assertEqual(final['exit_code'], 0)

    def test_pty_ctrl_c_waits_for_the_real_outcome(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tctrlc', 'CtrlCWait', mode='pty')
        try:
            c.start('timeout /t 30 /nobreak', 'cmd', self.tmp.name, pty=True)
            time.sleep(0.5)
            started = time.monotonic()
            res = c.send_signal('ctrl_c')
            self.assertTrue(res.get('signaled'))
            self.assertEqual(res.get('signal'), 'ctrl_c')
            self.assertEqual(res.get('interrupted'), 'kept')
            self.assertFalse(res.get('running'))
            self.assertIsInstance(res.get('duration_ms'), int)
            self.assertLess(time.monotonic() - started, 5)
            c.start('echo AFTER-CTRL-C', 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=8, wait_for_finish=True)
            done = c.snapshot()
            self.assertFalse(done['running'])
            self.assertIn('AFTER-CTRL-C', done.get('run_text') or '')
            c.start('timeout /t 30 /nobreak', 'cmd', self.tmp.name, pty=True)
            time.sleep(0.4)
            stopped = c.stop()
            self.assertTrue(stopped['stopped'])
            self.assertFalse(stopped['running'])
            self.assertIsInstance(stopped['duration_ms'], int)
            last = c.commands[-1]
            self.assertFalse(last['running'])
            self.assertIsNone(last['exit_code'])
            self.assertEqual(last['duration_ms'], stopped['duration_ms'])
        finally:
            c.close()

    def test_pty_ctrl_c_reports_sent_while_the_command_is_still_running(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tctrlcignored', 'CtrlCIgnored', mode='pty')
        try:
            c.start(f'"{sys.executable}" -u', 'cmd', self.tmp.name, pty=True)
            end = time.monotonic() + 10
            while time.monotonic() < end and '>>>' not in (c.snapshot().get('screen_text') or ''):
                time.sleep(0.05)
            self.assertIn('>>>', c.snapshot().get('screen_text') or '')
            c.send_input('import signal; signal.signal(signal.SIGINT, signal.SIG_IGN)')
            c.wait_until(timeout=8)
            c.send_input('import time; print("SLEEPING-IGNORING-INT"); time.sleep(4)')
            time.sleep(0.4)
            started = time.monotonic()
            res = c.send_signal('ctrl_c')
            self.assertTrue(res.get('signaled'))
            self.assertTrue(res.get('running'), res.get('screen_text', '')[-300:])
            self.assertEqual(res.get('interrupted'), 'sent')
            self.assertIn('still running', res.get('note', ''))
            self.assertGreaterEqual(time.monotonic() - started, 1.3)
            c.send_input('exit()')
            end = time.monotonic() + 10
            while time.monotonic() < end and c.snapshot()['running']:
                time.sleep(0.05)
            self.assertFalse(c.snapshot()['running'])
        finally:
            c.close()

    def test_structured_input_until_ignores_input_and_output_from_before_it(self):
        script = Path(self.tmp.name) / 'ask_struct.py'
        script.write_text("import time\nprint('OLD-READY', flush=True)\nx = input('P> ')\ntime.sleep(1.0)\nprint('NEW-OUT')\n", encoding='utf-8')
        self.console.start(f'"{sys.executable}" "{script}"', 'cmd', self.tmp.name)
        time.sleep(0.4)
        self.console.send_input('Carlos')
        matched, _ = self.console.wait_until(until='OLD-READY', timeout=0.4)
        self.assertFalse(matched, 'output printed before the input must not satisfy until')
        matched, _ = self.console.wait_until(until='Carlos', timeout=0.4)
        self.assertFalse(matched, 'the input line appended by the console must not satisfy until')
        matched, _ = self.console.wait_until(until='NEW-OUT', timeout=5)
        self.assertTrue(matched)
        self.wait(lambda state: not state['running'])

    def test_structured_wait_floor_survives_run_output_truncation(self):
        from unittest import mock
        import local_console
        script = Path(self.tmp.name) / 'huge_after_input.py'
        script.write_text(
            "print('PAD' * 3000, flush=True)\nprint('READY-BIG', flush=True)\n"
            "x = input('P> ')\nprint('PAD' * 3000, flush=True)\nprint('END-TARGET', flush=True)\n",
            encoding='utf-8')
        with mock.patch.object(local_console, 'MAX_OUTPUT', 400):
            self.console.start(f'"{sys.executable}" "{script}"', 'cmd', self.tmp.name)
            end = time.monotonic() + 6
            while time.monotonic() < end and 'P>' not in (self.console.snapshot().get('run_text') or ''):
                time.sleep(0.05)
            self.assertIn('P>', self.console.snapshot().get('run_text') or '')
            self.console.send_input('x')
            matched, _ = self.console.wait_until(until='END-TARGET', timeout=8)
            self.assertTrue(matched, self.console.snapshot().get('run_text', '')[-250:])
            self.wait(lambda state: not state['running'])
            full = self.console.snapshot(full=True)
            self.assertFalse(full['run_text_truncated'])
            self.assertIn('READY-BIG', full['run_text'])
            self.assertIn('END-TARGET', full['run_text'])

    def test_pty_input_until_ignores_output_from_before_the_input(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        script = Path(self.tmp.name) / 'ask_old.py'
        script.write_text("import time\nprint('READY-OLD', flush=True)\nx = input('P> ')\ntime.sleep(0.8)\nprint('NEW-OUT')\n", encoding='utf-8')
        c = Console('toldpty', 'OldOutputPty', mode='pty')
        try:
            c.start(f'"{sys.executable}" "{script}"', 'cmd', self.tmp.name, pty=True)
            end = time.monotonic() + 10
            while time.monotonic() < end and 'P>' not in (c.snapshot().get('screen_text') or ''):
                time.sleep(0.05)
            self.assertIn('P>', c.snapshot().get('screen_text') or '')
            c.send_input('x')
            matched, _ = c.wait_until(until='READY-OLD', timeout=0.4)
            self.assertFalse(matched, 'pre-input PTY output must not satisfy until after input')
            matched, _ = c.wait_until(until='NEW-OUT', timeout=5)
            self.assertTrue(matched)
            c.wait_until(timeout=4, wait_for_finish=True)
        finally:
            c.close()

    def test_pty_input_before_prompt_does_not_let_echo_satisfy_until(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        script = Path(self.tmp.name) / 'late_prompt.py'
        script.write_text("import time\ntime.sleep(1.2)\nx = input('P> ')\ntime.sleep(1.2)\nprint('ANSWER:' + x)\n", encoding='utf-8')
        c = Console('tlateprompt', 'LatePromptEcho', mode='pty')
        try:
            c.start(f'"{sys.executable}" "{script}"', 'cmd', self.tmp.name, pty=True)
            end = time.monotonic() + 3
            while time.monotonic() < end:
                if c.snapshot().get('running'):
                    try:
                        if not ''.join(c._screen.grid[c._screen.row]).strip():
                            break
                    except (IndexError, AttributeError):
                        pass
                time.sleep(0.05)
            c.send_input('READY')
            self.assertEqual(c._pty_input_echo_prefix, '',
                             'the program prompt must not have appeared when input is sent')
            matched, _ = c.wait_until(until='READY', timeout=1.5, quiet_seconds=0.3)
            self.assertFalse(matched, 'the echo of input sent before the prompt must not satisfy until')
            matched, _ = c.wait_until(until='ANSWER:READY', timeout=6)
            self.assertTrue(matched)
            c.wait_until(timeout=5, wait_for_finish=True)
        finally:
            c.close()

    def test_pty_input_until_ignores_old_text_on_the_same_row(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        script = Path(self.tmp.name) / 'same_row.py'
        script.write_text(
            "import time\nprint('OLD-READY', end=' ', flush=True)\ntime.sleep(0.2)\n"
            "x = input('P> ')\ntime.sleep(0.6)\nprint('GOT:' + x)\n", encoding='utf-8')
        c = Console('tsamerow', 'SameRowOld', mode='pty')
        try:
            c.start(f'"{sys.executable}" "{script}"', 'cmd', self.tmp.name, pty=True)
            end = time.monotonic() + 8
            while time.monotonic() < end and 'P>' not in (c.snapshot().get('screen_text') or ''):
                time.sleep(0.05)
            self.assertIn('P>', c.snapshot().get('screen_text') or '')
            c.send_input('x')
            matched, _ = c.wait_until(until='OLD-READY', timeout=0.4, quiet_seconds=0.3)
            self.assertFalse(matched, 'text written on the same row before the input must not satisfy until')
            matched, _ = c.wait_until(until='GOT:x', timeout=5)
            self.assertTrue(matched)
            c.wait_until(timeout=4, wait_for_finish=True)
        finally:
            c.close()

    def test_pty_prefed_input_is_rejected_and_never_runs_as_a_command(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tprefed', 'PrefedRejected', mode='pty')
        try:
            c.start('echo READY', 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=8, wait_for_finish=True)
            with self.assertRaisesRegex(ValueError, 'Pre-fed input is not supported in PTY mode'):
                c.start('echo starting\n"' + sys.executable + '" -c "import time; time.sleep(1); '
                        'print(\'SHOULD-NOT-START\')"', 'cmd', self.tmp.name,
                        pty=True, stdin_text='echo LEAKED-COMMAND>leftover.txt')
            c.start('echo AFTER-REJECT', 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=8, wait_for_finish=True)
            screen = c.snapshot().get('screen_text') or ''
            self.assertIn('AFTER-REJECT', screen)
            self.assertNotIn('LEAKED-COMMAND', screen)
            self.assertFalse((Path(self.tmp.name) / 'leftover.txt').exists())
            # Shell survives the rejected start and no leftover keystrokes hit the next command.
            c.start('echo CLEAN-NEXT', 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=8, wait_for_finish=True)
            snap = c.snapshot()
            self.assertIn('CLEAN-NEXT', snap.get('run_text') or '')
            self.assertNotIn('LEAKED', snap.get('run_text') or '')
        finally:
            c.close()

    def test_ps_pty_interactive_input_is_delivered_at_real_prompts(self):
        import shutil
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        shells = ['powershell'] + (['pwsh'] if shutil.which('pwsh') else [])
        for shell in shells:
            c = Console('psprefed', 'PrefedPS', mode='pty')
            try:
                c.start("$n = Read-Host 'Name'; Write-Output ('GOT:' + $n)", shell, self.tmp.name,
                        pty=True)
                end = time.monotonic() + 8
                while time.monotonic() < end and 'Name:' not in (c.snapshot().get('screen_text') or ''):
                    time.sleep(0.05)
                c.send_input('OK')
                c.wait_until(timeout=6, wait_for_finish=True)
                snap = c.snapshot()
                self.assertIn('GOT:OK', snap.get('run_text') or '', (shell, snap.get('run_text')))
                self.assertEqual(snap['exit_code'], 0)
                c.start("$a = Read-Host 'A'; $b = Read-Host 'B'; Write-Output ('GOT:' + $a + ',' + $b)",
                        shell, self.tmp.name, pty=True)
                end = time.monotonic() + 8
                while time.monotonic() < end and 'A:' not in (c.snapshot().get('screen_text') or ''):
                    time.sleep(0.05)
                c.send_input('one')
                end = time.monotonic() + 8
                while time.monotonic() < end and 'B:' not in (c.snapshot().get('screen_text') or ''):
                    time.sleep(0.05)
                c.send_input('two')
                c.wait_until(timeout=6, wait_for_finish=True)
                snap = c.snapshot()
                self.assertIn('GOT:one,two', snap.get('run_text') or '', (shell, snap.get('run_text')))
                self.assertEqual(snap['exit_code'], 0)
                with self.assertRaisesRegex(ValueError, 'Pre-fed input is not supported in PTY mode'):
                    c.start("$x = Read-Host 'X'; Write-Output ('GOT:' + $x)", shell, self.tmp.name,
                            pty=True, stdin_text='OK')
            finally:
                c.close()
        c = Console('psprefednative', 'PrefedPSNative', mode='pty')
        try:
            script = Path(self.tmp.name) / 'ps_child.py'
            script.write_text("x = input('P> ')\nprint('GOT:' + x)\n", encoding='utf-8')
            c.start(f"& '{sys.executable}' '{script}'", shells[0], self.tmp.name, pty=True)
            end = time.monotonic() + 8
            while time.monotonic() < end and 'P>' not in (c.snapshot().get('screen_text') or ''):
                time.sleep(0.05)
            c.send_input('OK')
            c.wait_until(timeout=6, wait_for_finish=True)
            self.assertIn('GOT:OK', c.snapshot().get('run_text') or '')
        finally:
            c.close()

    def test_pty_long_wrapped_command_echo_does_not_satisfy_until(self):
        from local_console import Console, pty_available
        import pc_mcp
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tlongcmd', 'LongCommandEcho', mode='pty')
        try:
            pad = 'A' * 650
            cmd = 'ping -n 3 127.0.0.1 >nul & echo ' + pad + ' LONG-ECHO-MARK'
            c.start(cmd, 'cmd', self.tmp.name, pty=True)
            started = time.monotonic()
            matched, _ = c.wait_until(until='LONG-ECHO-MARK', timeout=10, quiet_seconds=0.3)
            self.assertTrue(matched)
            self.assertGreater(time.monotonic() - started, 1.0,
                               'a long wrapped command echo must not satisfy until before its output')
            c.wait_until(timeout=4, wait_for_finish=True)
            snap = c.snapshot()
            cleaned = pc_mcp._clean_pty_command_output(snap.get('run_text') or '', snap.get('echo_command') or cmd)
            self.assertIn('LONG-ECHO-MARK', cleaned)
            self.assertNotIn('echo ' + pad[:20], cleaned)
        finally:
            c.close()

    def test_pty_long_wrapped_input_echo_does_not_satisfy_until(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tlonginput', 'LongInputEcho', mode='pty')
        try:
            c.start(f'"{sys.executable}" -u', 'cmd', self.tmp.name, pty=True)
            end = time.monotonic() + 10
            while time.monotonic() < end and '>>>' not in (c.snapshot().get('screen_text') or ''):
                time.sleep(0.05)
            self.assertIn('>>>', c.snapshot().get('screen_text') or '')
            text = "import time; time.sleep(1.0); print('WRAP-INPUT-TARGET'); _pad = '" + ('B' * 180) + "'"
            c.send_input(text)
            started = time.monotonic()
            matched, _ = c.wait_until(until='WRAP-INPUT-TARGET', timeout=10, quiet_seconds=0.3)
            self.assertTrue(matched)
            self.assertGreater(time.monotonic() - started, 0.7,
                               'a wrapped REPL input echo must not satisfy until before the real print')
            c.send_input('exit()')
            c.wait_until(timeout=6, wait_for_finish=True)
        finally:
            c.close()

    def test_pty_multiline_input_echo_does_not_satisfy_until(self):
        import shutil
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tmultiecho1', 'MultiEchoPython', mode='pty')
        try:
            c.start(f'"{sys.executable}" -u', 'cmd', self.tmp.name, pty=True)
            end = time.monotonic() + 8
            while time.monotonic() < end and '>>>' not in (c.snapshot().get('screen_text') or ''):
                time.sleep(0.05)
            self.assertIn('>>>', c.snapshot().get('screen_text') or '')
            c.send_input("a = 1\nimport time; time.sleep(0.8); print('MULTI-ECHO-TARGET')")
            started = time.monotonic()
            matched, _ = c.wait_until(until='MULTI-ECHO-TARGET', timeout=6, quiet_seconds=0.3)
            self.assertTrue(matched)
            self.assertGreater(time.monotonic() - started, 0.5,
                               'multi-line REPL echoes must not satisfy until before the real print')
        finally:
            c.close()
        script = Path(self.tmp.name) / 'two_inputs.py'
        script.write_text(
            "import time\na = input('A> ')\nb = input('B> ')\ntime.sleep(0.8)\nprint('GOT:' + a + ',' + b)\n",
            encoding='utf-8')
        c = Console('tmultiecho2', 'MultiEchoInputs', mode='pty')
        try:
            c.start(f'"{sys.executable}" "{script}"', 'cmd', self.tmp.name, pty=True)
            end = time.monotonic() + 8
            while time.monotonic() < end and 'A>' not in (c.snapshot().get('screen_text') or ''):
                time.sleep(0.05)
            self.assertIn('A>', c.snapshot().get('screen_text') or '')
            c.send_input('one\nSECOND-MARK')
            started = time.monotonic()
            matched, _ = c.wait_until(until='SECOND-MARK', timeout=6, quiet_seconds=0.3)
            self.assertTrue(matched)
            self.assertGreater(time.monotonic() - started, 0.5,
                               'the second input echo must not satisfy until before the real output')
            self.assertIn('GOT:one,SECOND-MARK', c.snapshot().get('screen_text') or '')
        finally:
            c.close()
        if shutil.which('pwsh'):
            c = Console('tmultiecho3', 'MultiEchoPs', mode='pty')
            try:
                c.start('pwsh -NoProfile', 'cmd', self.tmp.name, pty=True)
                end = time.monotonic() + 8
                while time.monotonic() < end and 'PS ' not in (c.snapshot().get('screen_text') or ''):
                    time.sleep(0.05)
                self.assertIn('PS ', c.snapshot().get('screen_text') or '')
                c.send_input("$a = 1\nStart-Sleep -Milliseconds 700; Write-Output 'PS-MULTI-ECHO-TARGET'")
                started = time.monotonic()
                matched, _ = c.wait_until(until='PS-MULTI-ECHO-TARGET', timeout=6, quiet_seconds=0.3)
                self.assertTrue(matched)
                self.assertGreater(time.monotonic() - started, 0.4,
                                   'multi-line pwsh echoes must not satisfy until before the real output')
            finally:
                c.close()

    def test_pty_custom_prompt_stdout_is_cleaned_and_prompt_like_output_survives(self):
        import shutil
        from local_console import Console, pty_available
        import pc_mcp
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tcustomprompt', 'CustomPromptOut', mode='pty')
        try:
            c.start('prompt $G', 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=6, wait_for_finish=True)
            c.start('echo CUSTOM-CMD-OUT', 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=6, wait_for_finish=True)
            snap = c.snapshot()
            cleaned = pc_mcp._clean_pty_command_output(
                snap.get('run_text') or '', snap.get('echo_command') or '',
                snap.get('echo_prompt'), snap.get('prompt_line'))
            self.assertEqual(cleaned.strip(), 'CUSTOM-CMD-OUT')
            running_cleaned = pc_mcp._clean_pty_command_output(
                '>echo CUSTOM-RUNNING\n>\n', 'echo CUSTOM-RUNNING', '>', '>', strip_prompt=False)
            self.assertEqual(running_cleaned.strip(), '>')
            c.start('echo ^>', 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=6, wait_for_finish=True)
            snap = c.snapshot()
            cleaned = pc_mcp._clean_pty_command_output(
                snap.get('run_text') or '', snap.get('echo_command') or '',
                snap.get('echo_prompt'), snap.get('prompt_line'))
            self.assertEqual(cleaned.strip(), '>')
            c.start('prompt $P$G', 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=6, wait_for_finish=True)
            snap = c.snapshot()
            cleaned = pc_mcp._clean_pty_command_output(
                snap.get('run_text') or '', snap.get('echo_command') or '',
                snap.get('echo_prompt'), snap.get('prompt_line'))
            self.assertEqual(cleaned.strip(), '')
            shell = 'pwsh' if shutil.which('pwsh') else 'powershell'
            c.start("function prompt { 'PSX> ' }", shell, self.tmp.name, pty=True)
            c.wait_until(timeout=6, wait_for_finish=True)
            c.start("Write-Output 'CUSTOM-PS-OUT'", shell, self.tmp.name, pty=True)
            c.wait_until(timeout=6, wait_for_finish=True)
            snap = c.snapshot()
            cleaned = pc_mcp._clean_pty_command_output(
                snap.get('run_text') or '', snap.get('echo_command') or '',
                snap.get('echo_prompt'), snap.get('prompt_line'))
            self.assertEqual(cleaned.strip(), 'CUSTOM-PS-OUT')
        finally:
            c.close()

    def test_hub_stop_on_idle_pty_tab_reports_closed_session_note(self):
        from local_console import ConsoleHub, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        hub = ConsoleHub()
        try:
            created = hub.new_tab('cmd', self.tmp.name, 'IdlePTY', mode='pty')
            tid = created['tab_id']
            hub.start('echo IDLE-DONE', 'cmd', self.tmp.name, tab_id=tid, agent=True, pty=True)
            hub.wait_output(tab_id=tid, timeout=8, wait_for_finish=True)
            res = hub.stop(tab_id=tid)
            self.assertTrue(res['stopped'])
            self.assertFalse(res['running'])
            self.assertIn('No command was running', res.get('note') or '')
            self.assertIn('PTY session was closed', res.get('note') or '')
        finally:
            hub.close()

    def test_orphan_sweep_kills_children_left_after_parent_death(self):
        import subprocess
        import psutil
        spawner = Path(self.tmp.name) / 'spawner.py'
        spawner.write_text(
            "import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
            "time.sleep(30)\n", encoding='utf-8')
        proc = subprocess.Popen([sys.executable, str(spawner)], cwd=self.tmp.name)
        child_pids = set()
        try:
            end = time.monotonic() + 5
            while time.monotonic() < end and not child_pids:
                try:
                    children = psutil.Process(proc.pid).children(recursive=True)
                except psutil.NoSuchProcess:
                    children = []
                for child in children:
                    try:
                        # A venv python.exe is a launcher that spawns the real interpreter. That
                        # immediate child disappears when the launcher is killed; the real orphan
                        # is the grandchild running the sleep command, so wait for that one.
                        if any('time.sleep(30)' in str(part) for part in (child.cmdline() or [])):
                            child_pids.add(child.pid)
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                if not child_pids:
                    child_pids = set()
                    time.sleep(0.05)
            self.assertTrue(child_pids, 'the test parent did not spawn its child')
            proc.kill()
            proc.wait(timeout=5)
            self.assertTrue(any(psutil.pid_exists(pid) for pid in child_pids),
                            'the child should still be alive as an orphan before the sweep')
            # _kill always captures the live descendants before terminating the root; after an
            # externally killed root, a venv Python launcher may already have died leaving its
            # grandchildren under a dead intermediate PID. Pass the captured tree like _kill does.
            Console._sweep_orphaned_children(proc.pid, child_pids, min_created=time.time() - 10)
            end = time.monotonic() + 2
            while time.monotonic() < end and any(psutil.pid_exists(pid) for pid in child_pids):
                time.sleep(0.05)
            self.assertFalse(any(psutil.pid_exists(pid) for pid in child_pids),
                             'the sweep must kill children orphaned during tree termination')
        finally:
            for pid in child_pids:
                try:
                    psutil.Process(pid).kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            if proc.poll() is None:
                proc.kill()

    def test_pty_multiline_cmd_runs_as_one_command_and_keeps_state(self):
        from local_console import Console, pty_available
        import pc_mcp
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tmulticmd', 'MultiCmd', mode='pty')
        sub = Path(self.tmp.name) / 'multi_sub'
        sub.mkdir()
        try:
            cmd = ('set PTEST=from-multi\n'
                   'echo FIRST-LINE\n'
                   'for /L %i in (1,1,2) do echo LOOP-%i\n'
                   'ping -n 2 127.0.0.1 >nul & echo SECOND-LINE\n'
                   'cd /d "' + str(sub) + '"')
            started = time.monotonic()
            c.start(cmd, 'cmd', self.tmp.name, pty=True)
            time.sleep(0.25)
            self.assertTrue(c.snapshot()['running'],
                            'a multi-line PTY script must stay running after its first line')
            matched, _ = c.wait_until(until='SECOND-LINE', timeout=8, quiet_seconds=0.3)
            self.assertTrue(matched)
            self.assertGreater(time.monotonic() - started, 0.8)
            c.wait_until(timeout=6, wait_for_finish=True)
            done = c.snapshot()
            self.assertFalse(done['running'])
            self.assertIsNone(done['exit_code'])
            self.assertIsInstance(done['duration_ms'], int)
            self.assertGreaterEqual(done['duration_ms'], 800)
            self.assertIsNone(c._temp_cmd)
            cleaned = pc_mcp._clean_pty_command_output(done.get('run_text') or '', done.get('echo_command') or cmd)
            self.assertIn('FIRST-LINE', cleaned)
            self.assertIn('LOOP-1', cleaned)
            self.assertIn('LOOP-2', cleaned)
            self.assertIn('SECOND-LINE', cleaned)
            self.assertNotIn('val-con-', cleaned)
            c.start('echo NEXT=%PTEST% & cd', 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=6, wait_for_finish=True)
            after = c.snapshot()
            self.assertIn('NEXT=from-multi', after.get('run_text') or '')
            self.assertIn(str(sub).lower(), (after.get('run_text') or '').lower())
        finally:
            c.close()

    def test_pty_multiline_powershell_propagates_failure_and_keeps_state(self):
        import shutil
        from local_console import Console, pty_available
        import pc_mcp
        if not pty_available():
            self.skipTest('ConPTY not available')
        shell = 'pwsh' if shutil.which('pwsh') else 'powershell'
        c = Console('tmultips', 'MultiPS', mode='pty')
        try:
            cmd = ("$x = 'PS-PERSIST'\n"
                   "Write-Output 'FIRST-PS'\n"
                   "Start-Sleep -Milliseconds 700; Write-Output 'SECOND-PS-MARK'")
            started = time.monotonic()
            c.start(cmd, shell, self.tmp.name, pty=True)
            matched, _ = c.wait_until(until='SECOND-PS-MARK', timeout=8, quiet_seconds=0.3)
            self.assertTrue(matched)
            self.assertGreater(time.monotonic() - started, 0.5)
            c.wait_until(timeout=6, wait_for_finish=True)
            done = c.snapshot()
            self.assertFalse(done['running'])
            self.assertEqual(done['exit_code'], 0)
            self.assertIsNone(c._temp_cmd)
            cleaned = pc_mcp._clean_pty_command_output(done.get('run_text') or '', done.get('echo_command') or cmd)
            self.assertIn('FIRST-PS', cleaned)
            self.assertIn('SECOND-PS-MARK', cleaned)
            self.assertNotIn('val-con-', cleaned)
            c.start("Write-Output ('NEXT=' + $x)", shell, self.tmp.name, pty=True)
            c.wait_until(timeout=6, wait_for_finish=True)
            after = c.snapshot()
            self.assertEqual(after['exit_code'], 0)
            self.assertIn('NEXT=PS-PERSIST', after.get('run_text') or '')
            session_before = after['session']
            c.start("Write-Output 'before-fail'\ncmd /c exit 7", shell, self.tmp.name, pty=True)
            c.wait_until(timeout=6, wait_for_finish=True)
            failed = c.snapshot()
            self.assertEqual(failed['exit_code'], 7)
            self.assertEqual(failed['session'], session_before)
            self.assertIn('before-fail', failed.get('run_text') or '')
            c.start("Write-Output 'before-cmdlet-fail'\nGet-Item 'C:\\definitely-missing-xyz'",
                    shell, self.tmp.name, pty=True)
            c.wait_until(timeout=6, wait_for_finish=True)
            cmdlet_failed = c.snapshot()
            self.assertEqual(cmdlet_failed['exit_code'], 1)
            self.assertEqual(cmdlet_failed['session'], session_before)
            c.start("Write-Output ('STILL-ALIVE:' + $x)", shell, self.tmp.name, pty=True)
            c.wait_until(timeout=6, wait_for_finish=True)
            alive = c.snapshot()
            self.assertEqual(alive['exit_code'], 0)
            self.assertEqual(alive['session'], session_before)
            self.assertIn('STILL-ALIVE:PS-PERSIST', alive.get('run_text') or '')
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

    def test_explicit_takeover_of_idle_tab_of_other_owner_is_refused(self):
        from local_console import ConsoleHub
        hub = ConsoleHub()
        try:
            a = hub.start('echo OWNER-A', 'cmd', self.tmp.name, agent=True,
                          workspace_root=self.tmp.name, owner_id='chat-a')
            self._wait_tab(hub, a['tab_id'])
            hub.select_tab(a['tab_id'])
            with self.assertRaisesRegex(ValueError, 'another conversation'):
                hub.start('echo OWNER-B', 'cmd', self.tmp.name, tab_id=a['tab_id'], agent=True,
                          workspace_root=self.tmp.name, owner_id='chat-b')
            # The owner keeps its idle tab; the other conversation cannot read or claim it.
            self.assertEqual(hub.snapshot(ui=False, owner_id='chat-a')['tab_id'], a['tab_id'])
            with self.assertRaisesRegex(ValueError, 'no console tab'):
                hub.snapshot(ui=False, owner_id='chat-b')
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

    def test_pty_multiline_long_input_echo_does_not_satisfy_until(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tlongmlecho', 'LongMultilineEcho', mode='pty')
        try:
            c.start(f'"{sys.executable}" -u', 'cmd', self.tmp.name, pty=True)
            end = time.monotonic() + 10
            while time.monotonic() < end and '>>>' not in (c.snapshot().get('screen_text') or ''):
                time.sleep(0.05)
            line2 = ("import time; time.sleep(1.0); print('WRAP-ML-ECHO-MARK'); _pad = '"
                     + 'B' * 300 + "'")
            c.send_input('x = 1\n' + line2)
            started = time.monotonic()
            matched, _ = c.wait_until(until='WRAP-ML-ECHO-MARK', timeout=6, quiet_seconds=0.3)
            self.assertTrue(matched)
            self.assertGreater(time.monotonic() - started, 0.7,
                               'a wrapped echo of a long second line must not satisfy until early')
        finally:
            c.close()

    def test_pty_read_cursor_and_until_do_not_repeat_consumed_partial(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        script = Path(self.tmp.name) / 'partial_read.py'
        script.write_text(
            "import sys, time\nsys.stdout.write('ALREADY-READY'); sys.stdout.flush()\n"
            "time.sleep(1.2)\nsys.stdout.write('TAIL\\n'); sys.stdout.flush()\n", encoding='utf-8')
        c = Console('tpartialread', 'PartialRead', mode='pty')
        try:
            c.start(f'"{sys.executable}" "{script}"', 'cmd', self.tmp.name, pty=True)
            end = time.monotonic() + 8
            while time.monotonic() < end and 'ALREADY-READY' not in (c.snapshot().get('screen_text') or ''):
                time.sleep(0.05)
            matched, _ = c.wait_until(until='NOT-PRESENT', timeout=0.2)
            self.assertFalse(matched)
            first = c.read_new_output(advance=True)
            self.assertIn('ALREADY-READY', first)
            matched, _ = c.wait_until(until='ALREADY-READY', timeout=0.5)
            self.assertFalse(matched, 'already consumed partial-line text must not match again')
            matched, _ = c.wait_until(until='TAIL', timeout=6)
            self.assertTrue(matched)
            c.wait_until(timeout=4, wait_for_finish=True)
            later = c.read_new_output(advance=True)
            self.assertIn('TAIL', later)
            self.assertNotIn('ALREADY-READY', later)
        finally:
            c.close()

    def test_ps_pty_lastexitcode_persists_and_cmdlet_error_is_distinct(self):
        import shutil
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        for shell in ['powershell'] + (['pwsh'] if shutil.which('pwsh') else []):
            c = Console('tlastexit', 'LastExit', mode='pty')
            try:
                def run(command):
                    c.start(command, shell, self.tmp.name, pty=True)
                    c.wait_until(timeout=10, wait_for_finish=True)
                    return c.snapshot()
                self.assertEqual(run('cmd /c exit 5')['exit_code'], 5)
                snap = run("Write-Output ('LEC=[' + $LASTEXITCODE + ']')")
                self.assertEqual(snap['exit_code'], 0)
                self.assertIn('LEC=[5]', snap.get('run_text') or '')
                self.assertEqual(run("Get-Item 'C:\\missing-val-last-exit'")['exit_code'], 1)
                snap = run("Write-Output ('LEC2=[' + $LASTEXITCODE + ']')")
                self.assertIn('LEC2=[5]', snap.get('run_text') or '')
                self.assertEqual(run('cmd /c exit 5')['exit_code'], 5,
                                 'the same native exit code repeated must still be reported')
                snap = run("cmd /c exit 5\nWrite-Output 'pre-wrap'\nGet-Item 'C:\\missing-val-wrap'")
                self.assertEqual(snap['exit_code'], 1,
                                 'a trailing cmdlet error in a script must not reuse an earlier native code')
                self.assertIn('pre-wrap', snap.get('run_text') or '')
                self.assertEqual(run('cmd /c exit 7\ncmd /c exit 7')['exit_code'], 7)
            finally:
                c.close()

    def test_ps_pty_multiline_hides_internal_automatic_variables(self):
        import shutil
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        for shell in ['powershell'] + (['pwsh'] if shutil.which('pwsh') else []):
            c = Console('tautovars', 'AutoVars', mode='pty')
            try:
                c.start("param([string]$Name='x', [int]$N=3)\n"
                        "Write-Output \"PARAM=$Name/$N ROOT=[$PSScriptRoot] PATH=[$PSCommandPath] "
                        "MY=[$($MyInvocation.MyCommand.Path)]\"\n"
                        "$persistVar='still-here'\nfunction Get-Persist { 'fn-ok' }",
                        shell, self.tmp.name, pty=True)
                c.wait_until(timeout=10, wait_for_finish=True)
                snap = c.snapshot()
                self.assertEqual(snap['exit_code'], 0, snap.get('run_text'))
                self.assertIn('PARAM=x/3 ROOT=[] PATH=[] MY=[]', snap.get('run_text') or '')
                c.start("Write-Output ('VAR=' + $persistVar + ' FN=' + (Get-Persist))",
                        shell, self.tmp.name, pty=True)
                c.wait_until(timeout=10, wait_for_finish=True)
                self.assertIn('VAR=still-here FN=fn-ok', c.snapshot().get('run_text') or '')
            finally:
                c.close()

    def test_pty_wrapped_cmd_ctrl_c_stops_and_next_command_runs(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tctrlbatch', 'CtrlCBatch', mode='pty')
        try:
            c.start('ping -n 30 127.0.0.1 >nul\necho AFTER-CTRLC', 'cmd', self.tmp.name, pty=True)
            time.sleep(1.0)
            snap = c.send_signal('ctrl_c')
            self.assertTrue(snap['signaled'])
            self.assertTrue(snap['stopped'])
            self.assertEqual(snap['interrupted'], 'stopped')
            self.assertFalse(snap['running'])
            self.assertNotIn('AFTER-CTRLC', snap.get('screen_text') or '')
            c.start('echo NEXT-AFTER-CTRLC', 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=8, wait_for_finish=True)
            self.assertIn('NEXT-AFTER-CTRLC', c.snapshot().get('run_text') or '')
        finally:
            c.close()

    def test_pty_rejects_oversized_cmd_line_before_writing(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tlongcmd', 'LongCmd', mode='pty')
        try:
            c.start('echo READY', 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=8, wait_for_finish=True)
            long_line = 'echo ' + 'A' * 8100
            started = time.monotonic()
            with self.assertRaisesRegex(ValueError, '8000 bytes or more'):
                c.start(long_line, 'cmd', self.tmp.name, pty=True)
            self.assertLess(time.monotonic() - started, 3.0)
            with self.assertRaisesRegex(ValueError, '8000 bytes or more'):
                c.send_input(long_line)
            c.start('echo STILL-HEALTHY', 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=8, wait_for_finish=True)
            self.assertIn('STILL-HEALTHY', c.snapshot().get('run_text') or '')
        finally:
            c.close()

    def test_pty_nested_shell_stays_running_until_its_exit(self):
        import shutil
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        cases = [('cmd', 'cmd'), ('powershell', 'cmd')]
        if shutil.which('pwsh'):
            cases.append(('pwsh', 'pwsh -NoLogo'))
        for outer, child in cases:
            with self.subTest(outer=outer, child=child):
                c = Console('tnestedlive', 'NestedLive', mode='pty')
                try:
                    c.start(child, outer, self.tmp.name, pty=True)
                    time.sleep(0.8)
                    self.assertTrue(c.snapshot()['running'], 'the outer command ends only when the child shell exits')
                    c.send_input('exit')
                    end = time.monotonic() + 8
                    while time.monotonic() < end and c.snapshot()['running']:
                        time.sleep(0.05)
                    self.assertFalse(c.snapshot()['running'])
                    c.start('echo AFTER-NESTED', outer, self.tmp.name, pty=True)
                    c.wait_until(timeout=8, wait_for_finish=True)
                    self.assertIn('AFTER-NESTED', c.snapshot().get('run_text') or '')
                finally:
                    c.close()

    def test_pty_shell_switch_cannot_kill_running_command(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tswitchlive', 'SwitchLive', mode='pty')
        try:
            c.start('Start-Sleep -Seconds 3', 'powershell', self.tmp.name, pty=True)
            time.sleep(0.5)
            with self.assertRaisesRegex(ValueError, 'switching shells'):
                c.start('echo SWITCHED', 'cmd', self.tmp.name, pty=True)
            warmed = c.warm('cmd', self.tmp.name, mode='pty')
            self.assertEqual(warmed['shell'], 'powershell')
            self.assertTrue(warmed['running'])
        finally:
            c.close()

    def test_pty_followups_route_to_running_pty_tab_and_owner_tabs_stay_private(self):
        from local_console import ConsoleHub, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        hub = ConsoleHub()
        try:
            owner, ws = 'chat-routing', self.tmp.name
            a = hub.start('echo STRUCT-READY', 'cmd', ws, agent=True, workspace_root=ws, owner_id=owner)
            self._wait_tab(hub, a['tab_id'])
            b = hub.start('echo PTY-READY', 'cmd', ws, agent=True,
                          workspace_root=ws, owner_id=owner, pty=True)
            self._wait_tab(hub, b['tab_id'])
            self.assertNotEqual(a['tab_id'], b['tab_id'])
            hub.start('cmd /v:on /c "set /p X=Ask: & echo GOT:!X!"', 'cmd', ws, tab_id=b['tab_id'], agent=True,
                      workspace_root=ws, owner_id=owner, pty=True)
            end = time.monotonic() + 8
            while time.monotonic() < end and 'Ask:' not in (hub.snapshot(tab_id=b['tab_id']).get('run_text') or ''):
                time.sleep(0.05)
            sent = hub.send_input('VALUE', shell_name='cmd', owner_id=owner, pty=True)
            self.assertEqual(sent['tab_id'], b['tab_id'])
            self.assertEqual(sent['mode'], 'pty')
            self._wait_tab(hub, b['tab_id'])
            self.assertIn('GOT:VALUE', hub.snapshot(tab_id=b['tab_id']).get('run_text') or '')
            hub.start('ping -n 20 127.0.0.1 >nul', 'cmd', ws, tab_id=b['tab_id'], agent=True,
                      workspace_root=ws, owner_id=owner, pty=True)
            # No pty flag here: the only running cmd tab of this conversation is the PTY one.
            waited = hub.wait_output(shell_name='cmd', owner_id=owner, timeout=1)
            self.assertEqual(waited['tab_id'], b['tab_id'])
            self.assertEqual(waited['mode'], 'pty')
            signaled = hub.send_signal('ctrl_c', shell_name='cmd', owner_id=owner)
            self.assertEqual(signaled['tab_id'], b['tab_id'])
            self.assertFalse(signaled['running'])
            hub.start('ping -n 20 127.0.0.1 >nul', 'cmd', ws, tab_id=b['tab_id'], agent=True,
                      workspace_root=ws, owner_id=owner, pty=True)
            stopped = hub.stop(shell_name='cmd', owner_id=owner)
            self.assertEqual(stopped['tab_id'], b['tab_id'])
            self.assertTrue(stopped['stopped'])
            self.assertEqual(hub.snapshot(tab_id=a['tab_id'])['tab_id'], a['tab_id'])
            # Explicit IDs do not bypass conversation ownership.
            with self.assertRaisesRegex(ValueError, 'another conversation'):
                hub.snapshot(tab_id=a['tab_id'], owner_id='chat-other')
            with self.assertRaisesRegex(ValueError, 'another conversation'):
                hub.send_input('HIJACK', tab_id=a['tab_id'], owner_id='chat-other')
            with self.assertRaisesRegex(ValueError, 'another conversation'):
                hub.stop(tab_id=a['tab_id'], owner_id='chat-other')
            with self.assertRaisesRegex(ValueError, 'another conversation'):
                hub.close_tab(a['tab_id'], owner_id='chat-other')
            self.assertIn('STRUCT-READY', hub.snapshot(tab_id=a['tab_id']).get('run_text') or '')
        finally:
            hub.close()

    def test_lockdown_for_sandbox_never_reuses_old_tab_id(self):
        from local_console import ConsoleHub
        hub = ConsoleHub()
        try:
            old = hub.start('echo OLD-TAB', 'cmd', self.tmp.name)
            old_id = old['tab_id']
            locked = hub.lockdown_for_sandbox()
            self.assertNotEqual(locked['tab_id'], old_id,
                                'an in-flight poll of the old tab must not see a fresh empty replacement')
            with self.assertRaisesRegex(ValueError, 'does not exist'):
                hub.snapshot(tab_id=old_id)
        finally:
            hub.close()

    def test_pty_job_object_kills_detached_grandchild_on_close(self):
        from local_console import Console, pty_available
        try:
            import psutil
        except Exception:
            self.skipTest('psutil not available')
        if not pty_available():
            self.skipTest('ConPTY not available')
        helper = Path(self.tmp.name) / 'detach_helper.py'
        helper.write_text(
            "import subprocess, sys\n"
            "flags = 0x00000008 | 0x00000200\n"
            "p = subprocess.Popen(['ping', '-n', '60', '127.0.0.91'], stdin=subprocess.DEVNULL,\n"
            "    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)\n"
            "print('DETACHED-PID', p.pid, flush=True)\n", encoding='utf-8')
        c = Console('tjoborphan', 'JobOrphan', mode='pty')
        child_pid = None
        try:
            c.start(f'"{sys.executable}" "{helper}"', 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=10, wait_for_finish=True)
            text = c.snapshot().get('run_text') or ''
            marker = re.search(r'DETACHED-PID (\d+)', text)
            self.assertIsNotNone(marker, text)
            child_pid = int(marker.group(1))
            self.assertTrue(psutil.pid_exists(child_pid))
            c.close()
            end = time.monotonic() + 3
            while time.monotonic() < end and psutil.pid_exists(child_pid):
                time.sleep(0.05)
            self.assertFalse(psutil.pid_exists(child_pid),
                             'a detached grandchild of the session must die when the job closes')
        finally:
            c.close()
            if child_pid and psutil.pid_exists(child_pid):
                try:
                    psutil.Process(child_pid).kill()
                except Exception:
                    pass

    def test_pty_forged_osc_does_not_end_a_running_command(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        script = Path(self.tmp.name) / 'forge_osc.py'
        script.write_text(
            "import sys, time\nprint('BEFORE-FORGED', flush=True)\n"
            "sys.stdout.write('\\x1b]133;D;0\\x07'); sys.stdout.flush()\n"
            "time.sleep(1.2)\nprint('REAL-END-AFTER-SLEEP', flush=True)\n", encoding='utf-8')
        c = Console('tforgeosc', 'ForgeOsc', mode='pty')
        try:
            c.start(f'"{sys.executable}" "{script}"', 'cmd', self.tmp.name, pty=True)
            time.sleep(0.35)
            self.assertTrue(c.snapshot()['running'],
                            'an OSC 133;D printed by the command must not authenticate as our prompt')
            c.wait_until(timeout=8, wait_for_finish=True)
            snap = c.snapshot()
            self.assertFalse(snap['running'])
            self.assertIn('REAL-END-AFTER-SLEEP', snap.get('run_text') or '')
            c.start('echo AFTER-FORGED', 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=8, wait_for_finish=True)
            self.assertIn('AFTER-FORGED', c.snapshot().get('run_text') or '')
        finally:
            c.close()

    def test_pty_capture_survives_mid_command_clear(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        script = Path(self.tmp.name) / 'clear_mid.py'
        script.write_text(
            "import sys\nfor i in range(60): print('PRE-%04d' % i)\nsys.stdout.flush()\n"
            "sys.stdout.write('\\x1b[2J\\x1b[H'); sys.stdout.flush()\n"
            "for i in range(10): print('POST-%04d' % i)\nsys.stdout.flush()\n", encoding='utf-8')
        c = Console('tclearmidcap', 'ClearMidCapture', mode='pty')
        try:
            c.start(f'"{sys.executable}" "{script}"', 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=10, wait_for_finish=True)
            snap = c.snapshot(full=True)
            text = snap.get('run_text') or ''
            self.assertFalse(snap['run_text_truncated'])
            for prefix, count in (('PRE', 60), ('POST', 10)):
                missing = [i for i in range(count) if ('%s-%04d' % (prefix, i)) not in text]
                self.assertEqual(missing, [], 'clear inside a command lost %s lines' % prefix)
        finally:
            c.close()

    def test_pty_cls_mid_command_preserves_all_rows(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('tclsreal', 'ClsReal', mode='pty')
        try:
            cmd = ('for /L %i in (1,1,60) do @echo PRE-%i\ncls\n'
                   'for /L %i in (1,1,10) do @echo POST-%i')
            c.start(cmd, 'cmd', self.tmp.name, pty=True)
            c.wait_until(timeout=15, wait_for_finish=True)
            snap = c.snapshot(full=True)
            text = snap.get('run_text') or ''
            self.assertFalse(snap['run_text_truncated'])
            for i in range(1, 61):
                self.assertIn('PRE-%d' % i, text)
            for i in range(1, 11):
                self.assertIn('POST-%d' % i, text)
        finally:
            c.close()

    def test_terminal_resize_and_long_osc_do_not_drop_output(self):
        import win_conpty
        screen = win_conpty.TerminalScreen(cols=100, rows=30)
        captured = []
        screen.on_scrollback = lambda idx, line: captured.append((idx, line))
        screen.feed(''.join('ROW-%02d\r\n' % i for i in range(35)))
        screen.resize(40, 8)
        visible = [''.join(row).rstrip() for row in screen.grid]
        all_rows = [line for _, line in captured] + visible
        for i in range(35):
            self.assertTrue(any(('ROW-%02d' % i) == row.strip() for row in all_rows),
                            'resize lost ROW-%02d' % i)
        long_title = 'T' * 20000
        screen.feed('\x1b]0;' + long_title + '\x07VISIBLE-AFTER-LONG-OSC')
        self.assertIn('VISIBLE-AFTER-LONG-OSC', screen.render())
        self.assertEqual(screen.title, long_title)
        screen.feed('\x1b]0;unterminated')
        screen.feed('\x1b]9;9;C:\\Windows\x07AFTER-INCOMPLETE-OSC')
        self.assertEqual(screen.cwd, 'C:\\Windows')
        self.assertIn('AFTER-INCOMPLETE-OSC', screen.render().replace('\n', ''))

    def test_structured_cmd_literal_bang_and_errorlevel_survive(self):
        self.console.mode = 'structured'
        self.console.start('cmd /c exit 7', 'cmd', self.tmp.name, quiet=True)
        done = self.wait(lambda s: not s['running'], 10)
        self.assertEqual(done['exit_code'], 7)
        self.console.start('echo Hello!World! & echo EL=%errorlevel%', 'cmd', self.tmp.name, quiet=True)
        done = self.wait(lambda s: not s['running'], 10)
        self.assertEqual(done['exit_code'], 7)
        self.assertIn('Hello!World!', done['run_text'])
        self.assertIn('EL=7', done['run_text'])

    def test_hub_powershell_routing_respects_pty_and_filters_owner_on_stop_clear(self):
        from local_console import ConsoleHub, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        hub = ConsoleHub()
        try:
            ws = self.tmp.name
            ps_struct = hub.start('Write-Output "PS-STRUCT"', 'powershell', ws,
                                  agent=True, workspace_root=ws, owner_id='chat-a', pty=False)
            self._wait_tab(hub, ps_struct['tab_id'])
            ps_pty = hub.start('Write-Output "PS-PTY"', 'powershell', ws,
                               agent=True, workspace_root=ws, owner_id='chat-a', pty=True)
            self._wait_tab(hub, ps_pty['tab_id'])
            other = hub.start('echo OTHER-CHAT', 'cmd', ws,
                              agent=True, workspace_root=ws, owner_id='chat-b', pty=False)
            self._wait_tab(hub, other['tab_id'])
            self.assertNotEqual(ps_struct['tab_id'], ps_pty['tab_id'])
            # Explicitly requesting pty=True vs pty=False for powershell must route to the right tab.
            got_pty = hub.snapshot(shell_name='powershell', pty=True, owner_id='chat-a')
            got_struct = hub.snapshot(shell_name='powershell', pty=False, owner_id='chat-a')
            self.assertEqual(got_pty['tab_id'], ps_pty['tab_id'])
            self.assertEqual(got_struct['tab_id'], ps_struct['tab_id'])
            # stop() and clear() must also filter tabs by owner_id (never leak chat-b's tab).
            cleared = hub.clear(tab_id=ps_struct['tab_id'], owner_id='chat-a')
            self.assertNotIn(other['tab_id'], [t['id'] for t in cleared['tabs']])
            stopped = hub.stop(tab_id=ps_pty['tab_id'], owner_id='chat-a')
            self.assertNotIn(other['tab_id'], [t['id'] for t in stopped['tabs']])
        finally:
            hub.close()

    def test_user_busy_tab_start_gives_user_error_not_agent_message(self):
        from local_console import ConsoleHub
        hub = ConsoleHub()
        try:
            first = hub.start('ping -n 10 127.0.0.1 >nul', 'cmd', self.tmp.name, agent=False)
            with self.assertRaisesRegex(ValueError, 'already running'):
                hub.start('echo SECOND', 'cmd', self.tmp.name, tab_id=first['tab_id'], agent=False)
            hub.stop(tab_id=first['tab_id'])
        finally:
            hub.close()

    def test_pty_wrapped_cmd_ctrl_c_does_not_deadlock_holding_lock(self):
        from local_console import Console, pty_available
        if not pty_available():
            self.skipTest('ConPTY not available')
        c = Console('twrapctrlc', 'WrapCtrlC', mode='pty')
        try:
            c.start('echo START\nping -n 30 127.0.0.1 >nul\necho END', 'cmd', self.tmp.name, pty=True)
            time.sleep(0.7)
            t0 = time.monotonic()
            res = c.send_signal('ctrl_c')
            elapsed = time.monotonic() - t0
            self.assertTrue(res.get('signaled'))
            # Wait is 1.5s; if stop() deadlocked on reader.join(3) while holding self.lock,
            # elapsed would be >= 4.5s.
            self.assertLess(elapsed, 4.0, 'wrapped cmd Ctrl+C escalation deadlocked on self.lock')
        finally:
            c.close()

    def test_cross_owner_start_is_refused_without_touching_the_owner_session(self):
        from local_console import ConsoleHub
        hub = ConsoleHub()
        try:
            ws = self.tmp.name
            n1 = hub.new_tab('cmd', None, agent=True, owner_id='chat-a')
            n2 = hub.new_tab('cmd', None, agent=True, owner_id='chat-a')
            self.assertIn(n1['tab_id'], [t['id'] for t in hub.list_tabs(owner_id='chat-a')])
            self.assertEqual(hub.snapshot(tab_id=n1['tab_id'], owner_id='chat-a')['tab_id'], n1['tab_id'])
            self.assertNotEqual(n1['tab_id'], n2['tab_id'])
            # Cross-owner reassignment without workspace_root is refused: the tab stays with its owner.
            hub.start('echo SECRET_A', 'cmd', ws, tab_id=n1['tab_id'], agent=True,
                      workspace_root=ws, owner_id='chat-a')
            self._wait_tab(hub, n1['tab_id'])
            with self.assertRaisesRegex(ValueError, 'another conversation'):
                hub.start('echo HELLO_B', 'cmd', ws, tab_id=n1['tab_id'], agent=True, owner_id='chat-b')
            self.assertEqual(hub.snapshot(tab_id=n1['tab_id'], owner_id='chat-a')['tab_id'], n1['tab_id'])
            with self.assertRaisesRegex(ValueError, 'another conversation'):
                hub.close_tab(n1['tab_id'], owner_id='chat-b')
        finally:
            hub.close()

    def test_ps_named_blocks_and_last_statement_classifier_edge_cases(self):
        import local_console as lc
        self.assertFalse(lc._ps_has_named_blocks('function f {\n  begin { 1 }\n}\nf'))
        self.assertFalse(lc._ps_has_named_blocks('Write-Output `\nbegin'))
        self.assertFalse(lc._ps_has_named_blocks('$a = @(\n  begin\n)'))
        self.assertTrue(lc._ps_has_named_blocks('clean { Write-Output x }'))
        self.assertEqual(lc._ps_last_statement_kind('cmd /c "exit 5";'), 'native')
        self.assertEqual(lc._ps_last_statement_kind('cmd /c "exit 5 & rem a|b"'), 'native')
        self.assertEqual(lc._ps_last_statement_kind('cmd /c "exit 5" # a|b'), 'native')
        self.assertEqual(lc._ps_last_statement_kind('sls -Pattern x missing.txt'), 'cmdlet')

    def test_sandbox_rejects_oversized_cmd_and_surrogates(self):
        import sandbox_exec
        with self.assertRaisesRegex(ValueError, '8000 bytes or more'):
            sandbox_exec.run(self.tmp.name, 'echo ' + 'A' * 8500, 'cmd')
        with self.assertRaisesRegex(ValueError, 'surrogate'):
            sandbox_exec.run(self.tmp.name, 'echo \ud800', 'cmd')
        with self.assertRaisesRegex(ValueError, '8000 bytes or more'):
            self.console.run_sandboxed('echo ' + 'A' * 8500, 'cmd', self.tmp.name)
        with self.assertRaisesRegex(ValueError, 'surrogate'):
            self.console.run_sandboxed('echo \ud800', 'cmd', self.tmp.name)

    @staticmethod
    def _wait_tab(hub, tid, timeout=15):
        end = time.monotonic() + timeout
        snap = hub.snapshot(tab_id=tid)
        while time.monotonic() < end and snap['running']:
            time.sleep(0.05)
            snap = hub.snapshot(tab_id=tid)
        return snap

if __name__=='__main__':unittest.main()
