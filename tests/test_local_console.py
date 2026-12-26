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
        state=self.console.clear()
        self.assertEqual(state['text'],'')
        self.assertEqual(state['run_text'],'')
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

if __name__=='__main__':unittest.main()
