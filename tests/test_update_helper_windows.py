"""Exercise the Windows update handoff with disposable executables, never a real install."""
import base64
from contextlib import contextmanager
import hashlib
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

import psutil

sys.path.insert(0, 'agent')
import app_updates

@contextmanager
def disposable_folder():
    """A temporary folder for the fake installer and app, removed even when Windows still holds them.

    The helper restarts the fake V-Agent.exe, which may still be closing when a test ends, and the runner's
    antivirus may still be scanning the freshly compiled .exe files. Windows refuses to delete a running or
    open .exe ("Access is denied"), which failed this test now and then on GitHub's runners. The old wait
    renamed the .exe to itself to detect that, but Windows allows renaming a running .exe, so it never waited.
    Anything still running from this folder is a fake from the test: it is stopped, and deletion is retried."""
    root = Path(tempfile.mkdtemp(prefix='va-update-test-'))
    try:
        yield root
    finally:
        prefix = os.path.normcase(str(root.resolve())) + os.sep
        deadline = time.monotonic() + 30
        while True:
            for process in psutil.process_iter(['exe']):
                exe = process.info.get('exe') or ''
                if exe and os.path.normcase(exe).startswith(prefix):
                    try:
                        process.kill()
                        process.wait(timeout=5)
                    except (psutil.Error, OSError):
                        pass
            try:
                shutil.rmtree(root)
                break
            except FileNotFoundError:
                break
            except OSError:
                if time.monotonic() > deadline:
                    # Cleaning a temporary folder is not what these tests check; Windows removes it later.
                    break
                time.sleep(.3)


CSC = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'


@unittest.skipUnless(sys.platform == 'win32' and CSC.is_file(), 'Windows .NET compiler required')
class UpdateHelperWindowsTests(unittest.TestCase):
    def test_waits_for_shutdown_installs_silently_and_restarts(self):
        with disposable_folder() as root:
            source = root / 'fake.cs'
            source.write_text('using System;using System.IO;using System.Reflection;'
                '[assembly:AssemblyVersion("9.0.0.0")][assembly:AssemblyInformationalVersion("9.0.0")]'
                'class P{static int Main(string[] a){File.WriteAllText(Environment.GetEnvironmentVariable('
                'a.Length>0?"TEST_INSTALL":"TEST_START"),String.Join(" ",a));return 0;}}')
            for name in ('setup.exe', 'V-Agent.exe'):
                subprocess.run([str(CSC), '/nologo', '/target:exe', '/out:' + str(root / name), str(source)],
                               check=True, capture_output=True)
            sleepers = [subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(2)'],
                                         creationflags=subprocess.CREATE_NO_WINDOW) for _ in range(2)]
            env = os.environ.copy()
            env.update(V_AGENT_UPDATE_DESKTOP_PID=str(sleepers[0].pid), V_AGENT_UPDATE_CORE_PID=str(sleepers[1].pid),
                       V_AGENT_UPDATE_INSTALLER=str(root / 'setup.exe'),
                       V_AGENT_UPDATE_SHA256=hashlib.sha256((root / 'setup.exe').read_bytes()).hexdigest(),
                       V_AGENT_UPDATE_EXE=str(root / 'V-Agent.exe'), V_AGENT_UPDATE_VERSION='9.0.0',
                       V_AGENT_UPDATE_LOG=str(root / 'update.log'), TEST_INSTALL=str(root / 'installed'),
                       TEST_START=str(root / 'started'))
            # A failed test must not display a modal dialog on the developer's desktop.
            script = app_updates.UPDATE_HELPER.replace(
                "try { Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.MessageBox]::Show($message, 'V-Agent', 'OK', 'Error') | Out-Null } catch {}", '')
            encoded = base64.b64encode(script.encode('utf-16le')).decode('ascii')
            helper = subprocess.Popen(['powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
                                      env=env, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertFalse((root / 'installed').exists())
            helper.wait(timeout=25)
            self.assertEqual(helper.returncode, 0)
            for process in sleepers:
                process.wait(timeout=5)
            for _ in range(50):
                if (root / 'started').exists():
                    break
                time.sleep(.1)
            log = (root / 'update.log').read_text() if (root / 'update.log').exists() else 'No update log.'
            self.assertIn('Installed 9.0.0', log)
            self.assertTrue((root / 'installed').exists(), log)
            self.assertEqual((root / 'installed').read_text(), '/S /UPDATE')
            self.assertTrue((root / 'started').exists(), log)

    def test_the_window_is_built_from_the_texts_and_colours_baked_into_the_script(self):
        """What launch() really sends: the chosen language and theme inside the script, no environment variables
        for them (the helper's environment is not always the core's)."""
        with disposable_folder() as root:
            source = root / 'fake.cs'
            source.write_text('using System;using System.IO;using System.Reflection;'
                '[assembly:AssemblyVersion("9.0.0.0")][assembly:AssemblyInformationalVersion("9.0.0")]'
                'class P{static int Main(string[] a){File.WriteAllText(Environment.GetEnvironmentVariable('
                'a.Length>0?"TEST_INSTALL":"TEST_START"),String.Join(" ",a));return 0;}}')
            for name in ('setup.exe', 'V-Agent.exe'):
                subprocess.run([str(CSC), '/nologo', '/target:exe', '/out:' + str(root / name), str(source)],
                               check=True, capture_output=True)
            sleepers = [subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(2)'],
                                         creationflags=subprocess.CREATE_NO_WINDOW) for _ in range(2)]
            env = os.environ.copy()
            env.update(V_AGENT_UPDATE_DESKTOP_PID=str(sleepers[0].pid), V_AGENT_UPDATE_CORE_PID=str(sleepers[1].pid),
                       V_AGENT_UPDATE_INSTALLER=str(root / 'setup.exe'),
                       V_AGENT_UPDATE_SHA256=hashlib.sha256((root / 'setup.exe').read_bytes()).hexdigest(),
                       V_AGENT_UPDATE_EXE=str(root / 'V-Agent.exe'), V_AGENT_UPDATE_VERSION='9.0.0',
                       V_AGENT_UPDATE_LOG=str(root / 'update.log'), TEST_INSTALL=str(root / 'installed'),
                       TEST_START=str(root / 'started'))
            for name in ('V_AGENT_UPDATE_UI_TITLE', 'V_AGENT_UPDATE_UI_SUBTITLE', 'V_AGENT_UPDATE_UI_CLOSING',
                         'V_AGENT_UPDATE_UI_VERIFY', 'V_AGENT_UPDATE_UI_INSTALL', 'V_AGENT_UPDATE_UI_LAUNCH',
                         'V_AGENT_UPDATE_UI_HINT', 'V_AGENT_UPDATE_UI_ERROR'):
                env.pop(name, None)
            texts = app_updates.UPDATE_HELPER_TEXTS['es']
            ui = {'title': texts['title'], 'subtitle': texts['subtitle'], 'closing': texts['closing'],
                  'verifying': texts['verifying'], 'install': texts['installing'].format(version='9.0.0'),
                  'launch': texts['launching'], 'hint': texts['hint'], 'error': texts['error'], 'rtl': False,
                  **app_updates.ui_colors({'mode': 'day', 'night': {}, 'day': {'bg': '#f4f7f5', 'panel': '#ffffff',
                                                                               'text': '#101418', 'accent': '#2f6f4f'}})}
            script = app_updates.UPDATE_HELPER.replace('__V_AGENT_UPDATE_UI__', json.dumps(ui, ensure_ascii=False))
            script = script.replace(
                "try { Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.MessageBox]::Show($message, 'V-Agent', 'OK', 'Error') | Out-Null } catch {}", '')
            encoded = base64.b64encode(script.encode('utf-16le')).decode('ascii')
            helper = subprocess.Popen(['powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
                                      env=env, creationflags=subprocess.CREATE_NO_WINDOW)
            helper.wait(timeout=25)
            self.assertEqual(helper.returncode, 0)
            for process in sleepers:
                process.wait(timeout=5)
            for _ in range(50):
                if (root / 'started').exists():
                    break
                time.sleep(.1)
            log = (root / 'update.log').read_text() if (root / 'update.log').exists() else 'No update log.'
            self.assertIn('Installed 9.0.0', log)
            self.assertTrue((root / 'installed').exists(), log)
            self.assertTrue((root / 'started').exists(), log)

    def test_core_left_by_an_earlier_session_is_stopped_before_installing(self):
        with disposable_folder() as root:
            fake = root / 'fake.cs'
            fake.write_text('using System;using System.IO;[assembly:System.Reflection.AssemblyInformationalVersion("9.0.0")]'
                'class P{static int Main(string[] a){var o=Environment.GetEnvironmentVariable(a.Length>0?"TEST_INSTALL":"TEST_START");'
                'File.WriteAllText(o,"x");return 0;}}')
            sleeper = root / 'sleep.cs'
            sleeper.write_text('class S{static void Main(){System.Threading.Thread.Sleep(120000);}}')
            (root / 'core').mkdir()
            for name, src in (('setup.exe', fake), ('V-Agent.exe', fake), ('core/v-agent-core.exe', sleeper)):
                subprocess.run([str(CSC), '/nologo', '/target:exe', '/out:' + str(root / name), str(src)],
                               check=True, capture_output=True)
            orphan = subprocess.Popen([str(root / 'core' / 'v-agent-core.exe')], creationflags=subprocess.CREATE_NO_WINDOW)
            env = os.environ.copy()
            env.update(V_AGENT_UPDATE_DESKTOP_PID='0', V_AGENT_UPDATE_CORE_PID='0',
                       V_AGENT_UPDATE_INSTALLER=str(root / 'setup.exe'),
                       V_AGENT_UPDATE_SHA256=hashlib.sha256((root / 'setup.exe').read_bytes()).hexdigest(),
                       V_AGENT_UPDATE_EXE=str(root / 'V-Agent.exe'), V_AGENT_UPDATE_VERSION='9.0.0',
                       V_AGENT_UPDATE_LOG=str(root / 'update.log'), TEST_INSTALL=str(root / 'installed'),
                       TEST_START=str(root / 'started'))
            script = app_updates.UPDATE_HELPER.replace(
                "try { Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.MessageBox]::Show($message, 'V-Agent', 'OK', 'Error') | Out-Null } catch {}", '')
            encoded = base64.b64encode(script.encode('utf-16le')).decode('ascii')
            try:
                result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
                                        env=env, creationflags=subprocess.CREATE_NO_WINDOW, timeout=60)
                self.assertEqual(result.returncode, 0)
                self.assertIsNotNone(orphan.wait(timeout=10))
            finally:
                if orphan.poll() is None:
                    orphan.kill()
            for _ in range(50):
                if (root / 'started').exists():
                    break
                time.sleep(.1)
            log = (root / 'update.log').read_text() if (root / 'update.log').exists() else 'No update log.'
            self.assertIn('Stopping v-agent-core', log)
            self.assertIn('Installed 9.0.0', log)
            self.assertTrue((root / 'installed').exists(), log)
