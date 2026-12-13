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
            hub.start("Write-Output 'RESULTADO_9B'",'powershell',self.tmp.name)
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

if __name__=='__main__':unittest.main()
