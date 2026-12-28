"""The terminal tools give any model a clean, non-interactive console (no harness-specific fine-tune needed)."""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path[:0] = ['agent', '.']
import pc_mcp  # noqa: E402
import shell_hygiene as h  # noqa: E402
from access_policy import AccessPolicy  # noqa: E402


class CleanTests(unittest.TestCase):
    def test_escape_codes_progress_bars_padding_and_repeats(self):
        raw = ('\x1b[31mRED\x1b[0m done\r\n' + ''.join('\rprogress %d%%' % i for i in range(100)) + '\nfinished   \n'
               + 'same line\n' * 9 + '\x1b]0;window title\x07tail')
        self.assertEqual(h.clean(raw), 'RED done\nprogress 99%\nfinished\nsame line\n[previous line repeated 8 more times]\ntail')

    def test_ordinary_output_is_untouched(self):
        text = 'line 1\n\n  indented line\nline 1'
        self.assertEqual(h.clean(text), text)

    def test_powershell_clixml_errors_become_readable(self):
        raw = ('#< CLIXML\r\n<Objs Version="1.1.0.1"><S S="Error">En línea: 3 Carácter: 8_x000D__x000A_</S>'
               '<S S="Error">El token \'&amp;&amp;\' no es válido._x000D__x000A_</S></Objs>')
        self.assertEqual(h.clean(raw), "En línea: 3 Carácter: 8\nEl token '&&' no es válido.")

    def test_old_console_code_page_is_read_correctly(self):
        self.assertEqual(h.decode('Carácter'.encode('utf-8')), 'Carácter')
        self.assertEqual(h.decode('Carácter'.encode('cp850')), 'Carácter')

    def test_long_output_keeps_head_and_tail_and_points_to_the_saved_file(self):
        text = 'HEAD\n' + 'x' * 50000 + '\nTHE ERROR AT THE END'
        fitted = h.fit_output(text, 8000, lambda full: 'outputs/shell-1.txt')
        self.assertLessEqual(len(fitted), 8000)
        self.assertTrue(fitted.startswith('HEAD'))
        self.assertTrue(fitted.endswith('THE ERROR AT THE END'))
        self.assertIn('outputs/shell-1.txt', fitted)
        self.assertEqual(h.fit_output('short', 8000, lambda full: 'unused'), 'short')

    def test_mixed_encodings_are_read_line_by_line(self):
        mixed = 'canción OK\n'.encode('utf-8') + 'Carácter'.encode('cp850') + b'\n'
        self.assertEqual(h.decode(mixed), 'canción OK\nCarácter\n')

    def test_environment_never_changes_what_a_program_does(self):
        # PYTHONUTF8 made a script reading a cp1252 file fail; PAGER=cat needs a cat.exe Windows lacks.
        for name in ('CI', 'PYTHONUTF8', 'PAGER'):
            self.assertNotIn(name, h.QUIET_ENV)

    def test_for_loops_typed_as_at_the_prompt_work_in_the_batch_file(self):
        # Commands run as a batch file, where a loop variable is %%i: %i is doubled, no note needed.
        self.assertIn('for %%i in (a b) do echo %%i', h.batch_script('for %i in (a b) do echo %i\necho end'))
        self.assertIn('for %%i in (a b) do echo %%i', h.batch_script('for %%i in (a b) do echo %%i'))
        self.assertIn('echo %%a %%~na %%b', h.batch_script('for /f "tokens=1,2" %a in (x.txt) do echo %a %~na %b'))
        self.assertIn('echo 50% & echo %PATH%', h.batch_script('echo 50% & echo %PATH%'))
        self.assertEqual(h.command_notes('for %i in (a b) do echo %i\necho end', 'cmd'), '')

    def test_binary_and_utf16_output(self):
        self.assertTrue(h.decode(bytes(range(256)) * 40).startswith('[binary output: 10240 bytes not shown'))
        self.assertEqual(h.decode('Nombre  Versión\r\n'.encode('utf-16-le')), 'Nombre  Versión\r\n')
        self.assertEqual(h.decode('﻿Name\r\n'.encode('utf-16-le')), 'Name\r\n')
        self.assertEqual(h.decode('café\n'.encode('utf-8')), 'café\n')

    def test_batch_script_runs_every_line_and_keeps_the_exit_code(self):
        script = h.batch_script('echo one\necho two\n')
        self.assertTrue(script.startswith('@echo off\r\nchcp 65001 <nul >nul\r\n'))
        self.assertIn('echo one\r\necho two\r\n', script)
        self.assertTrue(script.endswith('exit /b %errorlevel%\r\n'))


class HintTests(unittest.TestCase):
    def test_linux_commands_get_their_windows_equivalent(self):
        for stderr, name, expected in (
                ("'ls' is not recognized as an internal or external command,", 'ls', 'dir'),
                ('"cat" no se reconoce como un comando interno o externo,', 'cat', 'type FILE'),
                ("grep : The term 'grep' is not recognized as the name of a cmdlet", 'grep', 'findstr'),
                ('which: command not found', 'which', 'where')):
            hint = h.failure_hint(name, stderr)
            self.assertIn('`%s` is a Linux command' % name, hint)
            self.assertIn(expected, hint)

    def test_a_missing_program_is_not_guessed(self):
        self.assertIn('`cargo` is not installed or not on PATH', h.failure_hint('cargo build', "'cargo' is not recognized"))

    def test_keyboard_git_and_timeout(self):
        self.assertIn('without keyboard input', h.failure_hint('python a.py', 'EOFError: EOF when reading a line'))
        self.assertIn('Git needs credentials', h.failure_hint('git push', 'fatal: could not read Username for https://github.com'))
        self.assertIn('background=true', h.failure_hint('npm run dev', '', timed_out=True))
        self.assertNotIn('background=true', h.failure_hint('python a.py', '', timed_out=True, sandboxed=True))
        self.assertEqual(h.failure_hint('python a.py', 'ZeroDivisionError: division by zero'), '')

    def test_bash_habits(self):
        cases = {('./build.sh', '"." no se reconoce como un comando interno'): './name is bash',
                 ('python3 a.py', "'python3' is not recognized"): 'use python',
                 ('$ npm test', '"$" no se reconoce'): 'without a prompt sign',
                 ('```\nnpm test\n```', '"```" no se reconoce'): 'markdown fences',
                 ('mkdir -p a/b', 'La sintaxis del comando no es correcta.'): 'drop -p',
                 ('FOO=1 python a.py', '"FOO" no se reconoce'): 'set NAME=value&& command',
                 ('curl -s https://x', 'faltan uno o varios de los parámetros obligatorios:  Uri.'): 'curl.exe',
                 ('echo a && echo b', "El token '&&' no es un separador de instrucciones válido"): 'no && or ||'}
        for (command, error), expected in cases.items():
            self.assertIn(expected, h.failure_hint(command, error), command)

    def test_single_line_cmd_for_loop_variable_hint(self):
        for error in ('No se esperaba %%i en este momento.', '%%i was unexpected at this time.'):
            hint = h.failure_hint('for /L %%i in (1,1,3) do echo %%i', error)
            self.assertIn('for /L %i', hint)
            self.assertIn('%%i only inside', hint)
        # A single-% loop variable is the interactive form: do not suggest changing it.
        self.assertEqual(h.failure_hint('for /L %i in (1,1,3) do echo %i', 'i was unexpected at this time.'), '')

    def test_bash_backgrounding_is_refused_before_it_blocks_the_call(self):
        # A real model sent `python -m http.server 8765 &` twelve times: each call waited the whole time limit.
        for command in ('python -m http.server 8765 &', 'nohup npm run dev', 'npm run dev &  '):
            self.assertIn('background=true', h.background_idiom(command, 'cmd'), command)
            self.assertIn('isolated mode', h.background_idiom(command, 'cmd', sandboxed=True), command)
        for command in ('npm ci && npm test', 'echo a & echo b', 'echo ^&', 'python app.py'):
            self.assertEqual(h.background_idiom(command, 'cmd'), '', command)
        self.assertEqual(h.background_idiom('Start-Process npm &', 'powershell'), '')

    def test_a_hint_already_given_as_a_note_is_not_repeated(self):
        note = h.command_notes('echo a && echo b', 'powershell')
        hint = h.failure_hint('echo a && echo b', "is not a valid statement separator")
        self.assertEqual(h.add_hint('result' + note, hint), 'result' + note)

    def test_quiet_environment_never_sets_ci(self):
        # CI=true makes some builds treat warnings as errors: it must not be forced on the user's projects.
        self.assertNotIn('CI', h.QUIET_ENV)
        self.assertEqual(h.QUIET_ENV['PYTHONUNBUFFERED'], '1')
        self.assertEqual(h.QUIET_ENV['GIT_TERMINAL_PROMPT'], '0')


class NoteTests(unittest.TestCase):
    """Bash syntax that cmd reads differently, noted even when the command 'succeeded'."""

    def test_notes_for_bash_syntax_in_cmd(self):
        self.assertIn('single quotes', h.command_notes("python -c 'print(42)'", 'cmd'))
        self.assertIn('%NAME%', h.command_notes('echo $HOME', 'cmd'))
        self.assertIn('";" does not separate', h.command_notes('cd src; dir', 'cmd'))
        self.assertIn('NUL', h.command_notes('python a.py > /dev/null', 'cmd'))
        self.assertIn('no && or ||', h.command_notes('npm ci && npm test', 'powershell'))
        # Same names as Unix tools, other Windows programs (a real model fell into each one), noted only when
        # this PC really runs the Windows program (with Git's Unix tools first on PATH it does not).
        from unittest import mock
        with mock.patch.object(h, '_windows_tool', return_value=True):
            self.assertIn('Windows FIND', h.command_notes('python --version && find . -name "*.py"', 'cmd'))
            self.assertIn('Windows TIMEOUT', h.command_notes('timeout 5 npm test', 'cmd'))
        with mock.patch.object(h, '_windows_tool', return_value=False):
            self.assertEqual(h.command_notes('find . -name "*.py"', 'cmd'), '')
            self.assertEqual(h.command_notes('timeout 5 npm test', 'cmd'), '')
        self.assertIn('start with /', h.command_notes(r'mkdir -v src\utils', 'cmd'))

    def test_no_note_for_correct_commands(self):
        for command in ('python -c "import os;print(os.environ[\'X\'])"', 'echo "price: $5"', 'git commit -m "a; b"',
                        'npm ci && npm test', 'dir /b', 'set FOO=1&& echo %FOO%', 'find "TODO" app.py', 'timeout /t 3',
                        r'set PATH=%PATH%;C:\tools&& where tool',
                        r'mkdir src\utils', r'del /q build\*.tmp'):
            self.assertEqual(h.command_notes(command, 'cmd'), '', command)
        self.assertEqual(h.command_notes("Write-Output 'a && b'; Get-Date", 'powershell'), '')

    def test_mixed_utf8_and_utf16le_wsl_output_decodes_cleanly(self):
        cmd_mixed = (
            b'git version 2.55.0.windows.3\nPython 3.13.15\r\n'
            + '  NAME      STATE\r\n* ApexSmoke Stopped'.encode('utf-16-le')
            + b'\r\x00\n\x00'
        )
        decoded = h.decode(cmd_mixed)
        self.assertNotIn('[binary output', decoded)
        self.assertIn('git version 2.55.0.windows.3', decoded)
        self.assertIn('ApexSmoke Stopped', decoded)

        pwsh_wsl = (
            b'WSL decode:\r\n'
            b' \x00 \x00N\x00A\x00M\x00E\x00\r\n\x00\r\n\x00*\x00 \x00k\x00i\x00t\x00l\x00a\x00b\x00\r\n\x00\r\n\r\nexit=0\r\n'
        )
        decoded_ps = h.decode(pwsh_wsl)
        self.assertNotIn('[binary output', decoded_ps)
        self.assertIn('WSL decode:', decoded_ps)
        self.assertIn('NAME', decoded_ps)
        self.assertIn('* kitlab', decoded_ps)
        self.assertIn('exit=0', decoded_ps)

        # Real binary output and NUL-delimited C strings stay rejected.
        self.assertIn('[binary output', h.decode(b'\x89PNG\r\n\x1a\n' + b'\x00' * 12 + b'IHDR' + bytes(range(64))))
        self.assertIn('[binary output', h.decode(b'abc\x00def\x00ghi\x00jkl\x00' * 6))

    def test_pwsh_midline_ampersand_and_cmd_delayed_expansion_notes(self):
        self.assertIn('PSRemotingJob', h.command_notes('$a = 1 & $b = 2 & "sum"', 'pwsh'))
        self.assertIn('PSRemotingJob', h.command_notes('Write-Output "a" & Write-Output "b"', 'pwsh'))
        self.assertIn('PSRemotingJob', h.command_notes('echo hi &', 'pwsh'))
        # Must NOT false-positive on &&, redirections, quoted &, call operator, or new-line call operator.
        for ok in (
            'cmd /c exit 1 && echo fail || echo ok',
            'wsl -l -v 2>&1 | Out-String',
            '& "C:\\Program Files\\Git\\bin\\git.exe" status',
            'try { & $exe } catch {}',
            'echo a; & "C:\\b.exe"',
            "$env:FOO = 'bar'\n& 'C:\\a.exe'",
            'cmd /c "echo a & b"',
            "Write-Output 'a & b'",
        ):
            self.assertEqual(h.command_notes(ok, 'pwsh'), '', ok)

        self.assertIn('setlocal EnableDelayedExpansion', h.command_notes(
            'setlocal EnableDelayedExpansion & set x=hola & set B=!x!-fin & echo !B!', 'cmd'))
        self.assertEqual(h.command_notes('setlocal EnableDelayedExpansion\nset x=hola & set B=!x!-fin', 'cmd'), '')

    def test_powershell_quote_and_ampersand_and_persistent_timeout_hints(self):
        hint = h.failure_hint('$p = "via \\\\?\\": test"', 'ParserError: Token inesperado ":"')
        self.assertIn('backtick', hint)
        hint_amp = h.failure_hint('$a = 1 & $b = 2', 'The ampersand (&) character is not allowed.')
        self.assertIn('";"', hint_amp)
        hint_persist = h.failure_hint('set /p X=name:', '', timed_out=True, allow_background=False, persistent=True)
        self.assertIn('action="run" waits', hint_persist)
        self.assertIn('action="input"', hint_persist)
        hint_readline = h.failure_hint('powershell -Command "[Console]::In.ReadLine()"', '',
                                       timed_out=True, allow_background=False, persistent=True)
        self.assertIn('action="run" waits', hint_readline)
        hint_long = h.failure_hint('cmd /c echo %BIG%', 'La línea escrita es demasiado larga.')
        self.assertIn('8191', hint_long)
        hint_long2 = h.failure_hint('cmd /c echo %BIG%', 'La línea de comandos es demasiado larga.')
        self.assertIn('8191', hint_long2)
        hint_long_en = h.failure_hint('cmd /c echo %BIG%', 'The command line is too long.')
        self.assertIn('8191', hint_long_en)
        # When input was passed (interactive=True), set /p failure should NOT claim non-interactive shell.
        self.assertEqual(h.failure_hint('set /p A=1?\nset /p B=2?', '1?2?', interactive=True), '')
        self.assertEqual(h.format_stdin('uno\ndos', 'cmd'), 'uno\r\ndos\r\n')
        self.assertEqual(h.format_stdin('uno\ndos', 'powershell'), 'uno\ndos\n')

    def test_powershell_sets_utf8_input_encoding(self):
        if sys.platform != 'win32':
            return
        with tempfile.TemporaryDirectory() as root:
            out = pc_mcp.call('shell_run', {'command': '[Console]::InputEncoding.WebName', 'shell': 'powershell'},
                              full_access=True, policy=AccessPolicy(Path(root)))
        self.assertIn('utf-8', out.lower())

    def test_win32_0xe9_title_noise_errorlevel_note_and_saved_label(self):
        noisy = (
            'READY\n'
            'Se produjo el error interno de Win32 "No hay ningún proceso en el otro extremo de la canalización." '
            '0xE9 al establecer el título de la ventana de la consola. Póngase en contacto con los servicios de soporte.\n'
        )
        self.assertEqual(h.clean(noisy), 'READY')
        self.assertIn('!errorlevel!', h.command_notes('cmd /c "exit /b 42" & echo ERR=%errorlevel%', 'cmd'))
        self.assertEqual(h.command_notes('echo %errorlevel% & echo ok', 'cmd'), '')
        self.assertEqual(h.command_notes('cmd /v:on /c "exit /b 42 & echo !errorlevel!"', 'cmd'), '')
        saved = h.fit_output('x' * 500, 100, lambda _: 'outputs/t.txt', saved_label='tail excerpt saved')
        self.assertIn('tail excerpt saved at outputs/t.txt', saved)

    def test_clean_strips_bell_c0_noise_and_applies_backspaces_and_cmd_c_notes(self):
        self.assertEqual(h.clean('\x07bell\x07\n\x08backspace\x08\nHello\x00\x01World\n/\x08-\x08\\'),
                         'bell\nbackspac\nHelloWorld\n\\')
        self.assertIn('separate lines', h.command_notes('cmd /c "set A=1 & echo %A%"', 'cmd'))
        self.assertEqual(h.command_notes('cmd /v:on /c "set A=1 & echo !A!"', 'cmd'), '')
        no_bg = h.background_idiom('python server.py &', 'cmd', sandboxed=False, allow_background=False)
        self.assertIn('Not run', no_bg)
        self.assertNotIn('background=true', no_bg)
        self.assertNotIn('job_wait', no_bg)
        with_bg = h.background_idiom('python server.py &', 'cmd', sandboxed=False, allow_background=True)
        self.assertIn('pc__job(action="wait"', with_bg)
        self.assertNotIn('call job_wait', with_bg)

    def test_stateless_shell_run_prefeeds_stdin_when_input_is_given(self):
        if sys.platform != 'win32':
            return
        with tempfile.TemporaryDirectory() as root:
            pol = AccessPolicy(Path(root))
            out_cmd = pc_mcp.call('terminal', {'command': 'set /p X=Name:\necho GOT=%X%', 'shell': 'cmd', 'input': 'IsValorum'},
                                  full_access=True, policy=pol)
            self.assertIn('GOT=IsValorum', out_cmd)
            out_cmd_multi = pc_mcp.call(
                'terminal',
                {'command': 'setlocal enabledelayedexpansion\nset /p A=1?\nset /p B=2?\necho A=!A! B=!B!', 'shell': 'cmd', 'input': 'uno\ndos'},
                full_access=True, policy=pol,
            )
            self.assertIn('A=uno B=dos', out_cmd_multi)
            out_ps = pc_mcp.call('terminal', {'command': '$x = Read-Host "Ask"; "PS:$x"', 'shell': 'powershell', 'input': 'ValPS'},
                                 full_access=True, policy=pol)
            self.assertIn('PS:ValPS', out_ps)
            out_py = pc_mcp.call('terminal', {'command': f'"{sys.executable}" -c "print(\'PY:\' + input())"', 'input': 'hola_in'},
                                 full_access=True, policy=pol)
            self.assertIn('PY:hola_in', out_py)

    def test_reads_stdin_detection_and_interactive_note(self):
        self.assertTrue(h.reads_stdin('$x = Read-Host "Name"'))
        self.assertTrue(h.reads_stdin('set /p X=Name:'))
        self.assertTrue(h.reads_stdin('python -c "print(input())"'))
        self.assertTrue(h.reads_stdin('python -c "import sys; sys.stdin.readline()"'))
        self.assertFalse(h.reads_stdin('Write-Output "hello"'))
        self.assertIn('Non-interactive shell', h.command_notes('Read-Host "name"', 'pwsh'))
        self.assertEqual(h.command_notes('Read-Host "name"', 'pwsh', interactive=True), '')

    def test_single_line_cmd_uses_quiet_flag(self):
        argv, _ = pc_mcp._background_argv('for /l %i in (1,1,3) do echo %i', 'cmd')
        self.assertIn('/d /q /v:off /s /c', argv)

    def test_single_line_cmd_for_loop_does_not_echo_prompt(self):
        if sys.platform != 'win32':
            return
        with tempfile.TemporaryDirectory() as root:
            out = pc_mcp.call('shell_run', {'command': 'for /l %i in (1,1,3) do echo LINE %i'},
                              full_access=True, policy=AccessPolicy(Path(root)))
        self.assertIn('LINE 1\nLINE 2\nLINE 3', out)
        self.assertNotIn('>echo LINE 1', out)

    def test_powershell_nonterminating_catch_and_substring_notes(self):
        note = h.command_notes('try { Get-Item zzz } catch { "CATCH" }', 'pwsh')
        self.assertIn('non-terminating', note)
        self.assertIn('-ErrorAction Stop', note)
        # Explicit Stop (either form) suppresses the warning.
        self.assertEqual(h.command_notes('try { Get-Item zzz -ErrorAction Stop } catch { "CATCH" }', 'pwsh'), '')
        self.assertEqual(h.command_notes("$ErrorActionPreference = 'Stop'\ntry { Get-Item zzz } catch {}", 'pwsh'), '')
        self.assertEqual(h.command_notes('try { & $exe } catch {}', 'pwsh'), '')
        # .NET strings reject Python-style negative Substring indices.
        self.assertIn('non-negative', h.command_notes('$s.Substring(-20)', 'pwsh'))
        self.assertEqual(h.command_notes('$s.Substring(0, 20)', 'pwsh'), '')
        hint = h.failure_hint('$line.Substring(-20)',
                              "Exception calling Substring: startIndex ('-20') must be a non-negative value.")
        self.assertIn('Substring', hint)
        self.assertIn('non-negative', hint)


@unittest.skipUnless(sys.platform == 'win32', 'Windows shell')
class ShellToolTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.policy = AccessPolicy(self.root)

    def tearDown(self):
        self.folder.cleanup()

    def run_shell(self, args):
        try:
            return pc_mcp.call('shell_run', args, full_access=True, policy=self.policy)
        except Exception as error:
            return str(error)

    def test_model_sees_clean_output_and_a_hint_for_missing_keyboard(self):
        (self.root / 'bar.py').write_text('import sys\nfor i in range(50):\n    sys.stdout.write("\\r\\x1b[32m%d%%\\x1b[0m" % (i * 2))\nprint("\\nok")\n', encoding='utf-8')
        (self.root / 'ask.py').write_text('input("Name? ")\n', encoding='utf-8')
        out = self.run_shell({'command': '"%s" bar.py' % sys.executable})
        self.assertIn('[stdout]\n98%\nok', out)
        self.assertNotIn('\x1b', out)
        out = self.run_shell({'command': '"%s" ask.py' % sys.executable})
        self.assertIn('without keyboard input', out)
        out = self.run_shell({'command': 'definitely-not-a-program-xyz --version'})
        self.assertIn('is not installed or not on PATH', out)

    def test_trailing_ampersand_is_not_run_and_answers_at_once(self):
        started = time.monotonic()
        out = self.run_shell({'command': '"%s" -c "import time; time.sleep(30)" &' % sys.executable, 'timeout': 20})
        self.assertLess(time.monotonic() - started, 3)
        self.assertIn('Not run', out)
        self.assertIn('background=true', out)

    def test_every_line_of_a_multi_line_command_runs(self):
        out = self.run_shell({'command': 'echo first\necho second\necho third'})
        self.assertIn('first\nsecond\nthird', out)
        out = self.run_shell({'command': 'echo ok\nexit /b 3'})
        self.assertIn('exit=3', out)

    def test_single_line_cmd_double_percent_loop_variable_gets_a_hint(self):
        if sys.platform != 'win32':
            return
        out = self.run_shell({'command': 'for /L %%i in (1,1,3) do echo LINE %%i'})
        self.assertIn('exit=1', out)
        self.assertIn('for /L %i', out)
        self.assertIn('%%i only inside', out)

    def test_nested_cmd_too_long_line_gets_a_hint_when_the_outer_shell_succeeds(self):
        if sys.platform != 'win32':
            return
        out = self.run_shell({'command': "$line = 'A' * 9000; cmd /c \"echo $line\"; 'despues'", 'shell': 'powershell'})
        self.assertIn('exit=0', out)
        self.assertIn('Windows cmd rejects expanded lines longer than 8191', out)

    def test_huge_output_is_saved_and_its_end_is_shown(self):
        (self.root / 'big.py').write_text('for i in range(20000):\n    print("line", i)\nraise SystemExit("FAILED AT THE END")\n', encoding='utf-8')
        out = self.run_shell({'command': '"%s" big.py' % sys.executable})
        self.assertLess(len(out), 9000)
        self.assertIn('FAILED AT THE END', out)
        saved = list((self.root / 'outputs').glob('shell-*.txt'))
        self.assertEqual(len(saved), 1)
        self.assertIn('line 19999', saved[0].read_text(encoding='utf-8'))

    def start_job(self, script, body):
        (self.root / script).write_text(body, encoding='utf-8')
        return json.loads(pc_mcp.call('shell_run', {'command': '"%s" %s' % (sys.executable, script), 'background': True},
                                      full_access=True, policy=self.policy))['job_id']

    def job(self, tool, **args):
        return json.loads(pc_mcp.call(tool, args, full_access=True, policy=self.policy))

    def test_job_wait_returns_as_soon_as_a_server_is_ready(self):
        jid = self.start_job('server.py', 'import time\nprint("starting")\ntime.sleep(1.5)\nprint("Server READY on :5173")\ntime.sleep(60)\n')
        try:
            started = time.monotonic()
            view = self.job('job_wait', job_id=jid, timeout=30, until='ready')
            self.assertLess(time.monotonic() - started, 10)
            self.assertTrue(view['until_found'])
            self.assertEqual(view['status'], 'running')
            self.assertIn('Server READY', view['output'])
        finally:
            self.job('job_stop', job_id=jid)

    def test_job_wait_with_a_word_that_never_comes_returns_when_the_job_goes_quiet(self):
        # A real model passed until="text it prints when ready" literally and waited 300 s on a ready server.
        from unittest import mock
        jid = self.start_job('quiet.py', 'import time\nprint("Serving HTTP on :: port 8765")\ntime.sleep(60)\n')
        try:
            with mock.patch.object(pc_mcp, 'JOB_QUIET', 2):
                started = time.monotonic()
                view = self.job('job_wait', job_id=jid, timeout=60, until='text it prints when ready')
            self.assertLess(time.monotonic() - started, 15)
            self.assertFalse(view['until_found'])
            self.assertIn('Serving HTTP', view['output'])
            self.assertIn('quiet', view['note'])
        finally:
            self.job('job_stop', job_id=jid)

    def test_long_logs_keep_their_latest_lines_and_checks_return_only_new_output(self):
        jid = self.start_job('chatty.py', 'import time\nfor i in range(25000):\n    print("log line", i, "y" * 10)\n'
                                          'print("LATE ERROR: port in use")\ntime.sleep(60)\n')
        try:
            view = self.job('job_wait', job_id=jid, timeout=30, until='LATE ERROR')
            self.assertTrue(view['until_found'], view['output'][-300:])
            self.assertIn('LATE ERROR: port in use', view['output'])
            self.assertLessEqual(len(view['output']), pc_mcp.JOB_REPLY + 200)
            self.assertEqual(self.job('job_status', job_id=jid)['output'], '')  # nothing new since the last check
        finally:
            self.job('job_stop', job_id=jid)

    def test_background_job_output_arrives_while_it_runs(self):
        (self.root / 'slow.py').write_text('import time\nfor i in range(4):\n    print("tick", i)\n    time.sleep(1)\n', encoding='utf-8')
        job = json.loads(pc_mcp.call('shell_run', {'command': '"%s" slow.py' % sys.executable, 'background': True},
                                     full_access=True, policy=self.policy))
        try:
            seen = ''
            for _ in range(40):
                state = json.loads(pc_mcp.call('job_status', {'job_id': job['job_id']}, full_access=True, policy=self.policy))
                seen += state['output']  # each check returns only what is new
                if 'tick 1' in seen:
                    break
                time.sleep(.1)
            self.assertEqual(state['status'], 'running', 'the job finished before its output was seen')
            self.assertIn('tick 0', seen)
        finally:
            pc_mcp.call('job_stop', {'job_id': job['job_id']}, full_access=True, policy=self.policy)


class SandboxPythonGuardTests(unittest.TestCase):
    def test_python_under_powershell_only_matches_invoked_python(self):
        import sandbox_exec
        for command in ('python app.py', 'python3 a.py', 'cd src; python app.py', '& python a.py',
                        'if ($?) { python a.py }', 'Get-Date\npython a.py'):
            self.assertTrue(sandbox_exec._python_under_powershell(command), command)
        for command in ('Select-String -Pattern python notes.txt', 'Write-Output "run python later"',
                        'echo python', 'python_notes.txt'):
            self.assertFalse(sandbox_exec._python_under_powershell(command), command)
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(ValueError, 'shell="cmd"'):
                sandbox_exec.run(root, 'python a.py', shell='powershell', timeout=5)

if __name__ == '__main__':
    unittest.main()
