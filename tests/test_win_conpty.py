"""Tests for native Windows ConPTY engine and VT100 virtual screen renderer."""
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))

import win_conpty as wc  # noqa: E402


class TerminalScreenTests(unittest.TestCase):
    def test_cursor_movement_overwrite_erase_and_osc_title(self):
        scr = wc.TerminalScreen(40, 10)
        replies = []
        scr.feed('\x1b]0;My Terminal\x07hello world\r\x1b[6CVAL\x1b[K\r\nline2', reply_cb=replies.append)
        self.assertEqual(scr.title, 'My Terminal')
        self.assertEqual(scr.render(), 'hello VAL\nline2')
        scr.feed('\x1b[6n', reply_cb=replies.append)
        self.assertEqual(replies, [b'\x1b[2;6R'])

    def test_alternate_screen_buffer_preserves_main_screen(self):
        scr = wc.TerminalScreen(40, 6)
        scr.feed('main line 1\r\nmain line 2')
        scr.feed('\x1b[?1049hALT SCREEN MENU')
        self.assertEqual(scr.render(), 'ALT SCREEN MENU')
        scr.feed('\x1b[?1049l')
        self.assertIn('main line 1', scr.render())
        self.assertIn('main line 2', scr.render())

    def test_resize_inside_alternate_screen_restores_consistent_main_grid(self):
        scr = wc.TerminalScreen(40, 6)
        scr.feed('main line 1\r\nmain line 2')
        scr.feed('\x1b[?1049hALT SCREEN MENU')
        scr.resize(30, 8)
        self.assertEqual((scr.cols, scr.rows), (30, 8))
        scr.feed('\x1b[?1049l')
        self.assertEqual((scr.cols, scr.rows), (30, 8))
        self.assertEqual(len(scr.grid), 8)
        self.assertTrue(all(len(row) == 30 for row in scr.grid))
        self.assertTrue(all(len(row) == 30 for row in scr.styles))
        self.assertIn('main line 1', scr.render())

    def test_scrollback_and_resize(self):
        scr = wc.TerminalScreen(30, 4)
        for i in range(8):
            scr.feed(f'row-{i}\r\n')
        rendered = scr.render()
        self.assertIn('row-0', rendered)
        self.assertIn('row-7', rendered)
        scr.resize(60, 12)
        self.assertEqual((scr.cols, scr.rows), (60, 12))

    def test_sgr_colors_osc_cwd_prompt_exit_and_render_since(self):
        scr = wc.TerminalScreen(60, 10)
        prompts = []
        scr.feed('\x1b[1;32mGREEN\x1b[0m plain\r\n', on_prompt=prompts.append)
        ansi = scr.render_ansi()
        self.assertIn('\x1b[1;32mGREEN\x1b[0m plain', ansi)
        start = scr.total_line_count()
        scr.feed('new_output_line\r\n\x1b]9;9;C:\\Windows\x07\x1b]133;D;7\x07', on_prompt=prompts.append)
        self.assertEqual(scr.cwd, r'C:\Windows')
        self.assertEqual(scr.prompt_count, 1)
        self.assertEqual(scr.last_exit_code, 7)
        self.assertEqual(prompts, [7])
        sliced = scr.render_since(start)
        self.assertIn('new_output_line', sliced)
        self.assertNotIn('GREEN', sliced)


@unittest.skipUnless(sys.platform == 'win32' and wc.is_available(), 'Native Windows ConPTY required')
class LiveConPTYTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _spawn(self, argv, cols=100, rows=24):
        scr = wc.TerminalScreen(cols, rows)
        proc = wc.ConPTYProcess(wc.build_command_line(argv), cwd=self.tmp.name, cols=cols, rows=rows)
        def _reader():
            while True:
                chunk = proc.read(4096)
                if not chunk:
                    break
                scr.feed(chunk.decode('utf-8', 'replace'), reply_cb=proc.write)
        th = threading.Thread(target=_reader, daemon=True)
        th.start()
        return proc, scr, th

    def test_cmd_timeout_runs_inside_real_conpty_without_redirection_error(self):
        proc, scr, th = self._spawn(['cmd.exe', '/Q', '/K', 'chcp 65001>nul'])
        try:
            time.sleep(0.4)
            # Use ^77 so the echoed command line does not prematurely match the output marker before timeout finishes.
            proc.write('timeout /t 1 /nobreak & echo CONPTY_OK_^77\r')
            end = time.monotonic() + 8
            while time.monotonic() < end and 'CONPTY_OK_77' not in scr.render():
                time.sleep(0.1)
            out = scr.render()
            self.assertIn('CONPTY_OK_77', out)
            self.assertNotIn('not supported', out.lower())
            self.assertNotIn('no es compatible', out.lower())
            self.assertTrue(proc.resize(120, 30))
            time.sleep(0.2)
            proc.write('exit\r')
            proc.wait(timeout=5)
        finally:
            proc.kill()
            th.join(timeout=2)

    def test_powershell_ctrl_c_interrupts_cmdlet_and_preserves_session_state(self):
        exe = shutil.which('pwsh') or 'powershell.exe'
        proc, scr, th = self._spawn([exe, '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass'])
        try:
            time.sleep(0.9)
            proc.write('$val_keep = 4242; "START:$val_keep"\r')
            end = time.monotonic() + 8
            while time.monotonic() < end and 'START:4242' not in scr.render():
                time.sleep(0.1)
            self.assertIn('START:4242', scr.render())
            proc.write('Start-Sleep -Seconds 30\r')
            time.sleep(0.5)
            proc.send_ctrl_c()
            time.sleep(0.8)
            proc.write('"SURVIVED:$val_keep"\r')
            end = time.monotonic() + 8
            while time.monotonic() < end and 'SURVIVED:4242' not in scr.render():
                time.sleep(0.1)
            self.assertIn('SURVIVED:4242', scr.render())
            proc.write('exit\r')
            proc.wait(timeout=5)
        finally:
            proc.kill()
            th.join(timeout=2)

    def test_python_interactive_repl_works_in_conpty(self):
        proc, scr, th = self._spawn([sys.executable, '-i', '-q'])
        try:
            time.sleep(0.5)
            proc.write('a = 19 + 23\r')
            time.sleep(0.25)
            proc.write('print(f"ANS={a}")\r')
            end = time.monotonic() + 6
            while time.monotonic() < end and 'ANS=42' not in scr.render():
                time.sleep(0.1)
            self.assertIn('ANS=42', scr.render())
            proc.write('exit()\r')
            proc.wait(timeout=5)
        finally:
            proc.kill()
            th.join(timeout=2)


if __name__ == '__main__':
    unittest.main()
