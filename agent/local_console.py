"""User-operated console with persistent multi-tab PowerShell / pwsh / cmd sessions,
live cwd & duration tracking, interactive stdin forwarding, and instant change notifications."""
import base64
import codecs
import os
import re
import shutil
import subprocess
import threading
import time
import uuid

MAX_OUTPUT = 1000000
MAX_TABS = 12


def _ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def available_shells():
    shells = ['powershell', 'cmd']
    if shutil.which('pwsh'):
        shells.insert(0, 'pwsh')
    return shells


def default_shell():
    return available_shells()[0]


class Console:
    def __init__(self, tab_id='t1', title=None):
        self.tab_id = tab_id
        self.title = title or ''
        self.lock = threading.RLock()
        self._cond = threading.Condition(self.lock)
        self.proc = None
        self.reader = None
        self.shell = None
        self.workspace = None
        self.output = ''
        self.offset = 0
        self.run_output = ''
        self.run_id = None
        self.exit_code = None
        self.running = False
        self.sentinel = None
        self.session_id = 0
        self.started = None
        self.run_started = None
        self.duration_ms = None
        self.seq = 0
        self.on_change = None

    def _bump(self):
        self.seq += 1
        self._cond.notify_all()
        cb = self.on_change
        if cb:
            try:
                cb()
            except Exception:
                pass

    def snapshot(self):
        with self.lock:
            process = self.proc
            if self.running and process is not None and process.poll() is not None:
                self.running = False
                if self.exit_code is None:
                    self.exit_code = process.returncode
                if self.run_started is not None and self.duration_ms is None:
                    self.duration_ms = int(round((time.monotonic() - self.run_started) * 1000))
            return {
                'tab_id': self.tab_id,
                'title': self.title,
                'id': self.run_id,
                'text': self.output,
                'offset': self.offset,
                'running': bool(self.running),
                'exit_code': self.exit_code,
                'duration_ms': self.duration_ms,
                'run_text': self.run_output[-200000:],
                'shell': self.shell or default_shell(),
                'cwd': self.workspace,
                'session': self.session_id,
                'seq': self.seq,
            }

    def _append(self, text, to_run=True):
        self.output += text
        if len(self.output) > MAX_OUTPUT:
            self.offset += len(self.output) - MAX_OUTPUT
            self.output = self.output[-MAX_OUTPUT:]
        if to_run:
            self.run_output += text
            if len(self.run_output) > MAX_OUTPUT * 2:
                self.run_output = self.run_output[-MAX_OUTPUT * 2:]

    def _finish_run(self, post):
        line = post.splitlines()[0] if post.splitlines() else ''
        parts = line.split('|')
        code = None
        new_cwd = None
        if self.shell in ('powershell', 'pwsh'):
            if len(parts) >= 3 and parts[0] == '':
                # PowerShell: |True|0|C:\path
                ok = parts[1].strip().lower() == 'true'
                raw = parts[2].strip()
                if raw and re.fullmatch(r'-?\d+', raw):
                    code = int(raw)
                else:
                    code = 0 if ok else 1
                if len(parts) >= 4:
                    cand = '|'.join(parts[3:]).strip()
                    if cand:
                        new_cwd = cand
        elif len(parts) >= 2 and parts[0] == '':
            # cmd: |0|C:\path
            raw = parts[1].strip()
            if raw and re.fullmatch(r'-?\d+', raw):
                code = int(raw)
            if len(parts) >= 3:
                cand = '|'.join(parts[2:]).strip()
                if cand:
                    new_cwd = cand
        if new_cwd:
            self.workspace = new_cwd
        self.exit_code = code
        self.running = False
        self.sentinel = None
        if self.run_started is not None:
            self.duration_ms = int(round((time.monotonic() - self.run_started) * 1000))
        self._bump()

    def _read(self, process, session_id):
        decoder = codecs.getincrementaldecoder('utf8')(errors='replace')
        try:
            while True:
                chunk = os.read(process.stdout.fileno(), 16384)
                if not chunk:
                    break
                text = decoder.decode(chunk)
                with self.lock:
                    if session_id != self.session_id:
                        return
                    if self.shell == 'cmd':
                        text = text.replace('__VALP__', '')
                    if self.running and self.sentinel:
                        combined = self.run_output + text
                        index = combined.find(self.sentinel)
                        if index >= 0:
                            # Wait until the sentinel's trailing newline arrives so we get exit_code and cwd whole.
                            rest = combined[index + len(self.sentinel):]
                            if '\n' not in rest and '\r' not in rest:
                                self._append(text)
                                continue
                            before = index - len(self.run_output)
                            if before >= 0:
                                self._append(text[:before])
                            else:
                                cut = -before
                                self.output = self.output[:-cut] if cut <= len(self.output) else ''
                                self.run_output = self.run_output[:-cut] if cut <= len(self.run_output) else ''
                            self._finish_run(rest)
                            continue
                    self._append(text)
                    self._bump()
        except OSError:
            pass
        finally:
            with self.lock:
                try:
                    tail = decoder.decode(b'', final=True)
                    if tail and session_id == self.session_id:
                        self._append(tail)
                except Exception:
                    pass
                if session_id == self.session_id:
                    if self.running:
                        self.running = False
                        if self.exit_code is None and process.poll() is not None:
                            self.exit_code = process.returncode
                        if self.run_started is not None:
                            self.duration_ms = int(round((time.monotonic() - self.run_started) * 1000))
                    self.proc = None
                    self._bump()
                try:
                    process.stdout.close()
                except OSError:
                    pass
                if self.reader is threading.current_thread():
                    self.reader = None

    def _kill(self, process, reader):
        if process is not None and process.poll() is None:
            try:
                subprocess.run(['taskkill', '/F', '/T', '/PID', str(process.pid)], capture_output=True,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=8)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    process.kill()
                except OSError:
                    pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        if process is not None:
            try:
                if process.stdin:
                    process.stdin.close()
            except OSError:
                pass
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=3)

    def _valid_shell(self, shell):
        if shell in ('powershell', 'cmd'):
            return True
        return shell == 'pwsh' and bool(shutil.which('pwsh'))

    def _start_session(self, shell, cwd):
        environment = {k: v for k, v in os.environ.items() if k != 'STRATA_PC_ACCESS_KEY'}
        environment.update({
            'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8', 'PYTHONUNBUFFERED': '1',
            'TERM': 'xterm-256color', 'FORCE_COLOR': '1',
            'GIT_PAGER': 'cat', 'PIP_DISABLE_PIP_VERSION_CHECK': '1',
        })
        if shell == 'pwsh':
            argv = [shutil.which('pwsh') or 'pwsh.exe', '-NoLogo', '-NoProfile', '-NoExit', '-Command', '-']
        elif shell == 'powershell':
            argv = ['powershell.exe', '-NoLogo', '-NoProfile', '-NoExit', '-Command', '-']
        else:
            argv = ['cmd.exe', '/Q', '/D', '/V:ON', '/K']
        self.proc = subprocess.Popen(argv, cwd=str(cwd), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     env=environment, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.shell = shell
        self.workspace = str(cwd)
        self.session_id += 1
        self.started = time.time()
        self.reader = threading.Thread(target=self._read, args=(self.proc, self.session_id), daemon=True)
        self.reader.start()
        if shell in ('powershell', 'pwsh'):
            init = ("[Console]::InputEncoding=[System.Text.Encoding]::UTF8;"
                    "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
                    "$OutputEncoding=[System.Text.Encoding]::UTF8;"
                    "$ProgressPreference='SilentlyContinue'")
        else:
            init = 'chcp 65001 >nul & prompt __VALP__'
        try:
            self.proc.stdin.write((init + '\n').encode('utf8'))
            self.proc.stdin.flush()
        except OSError:
            pass
        self._bump()

    def _drop_session(self, mark=False):
        process = self.proc
        reader = self.reader
        self.session_id += 1
        self.proc = None
        self.reader = None
        self.running = False
        self.sentinel = None
        if mark and self.output:
            self._append('\n\x1b[33m[session stopped; the next command restarts it]\x1b[0m\n', to_run=False)
        self._bump()
        return process, reader

    def warm(self, shell=None, cwd=None):
        shell = shell or default_shell()
        """Pre-start the interactive shell session when the Console window opens so the first command is instant."""
        if not self._valid_shell(shell):
            raise ValueError('Unsupported console shell.')
        old = None
        with self.lock:
            if self.running:
                return self.snapshot()
            stale = self.proc is None or self.proc.poll() is not None or self.reader is None or self.shell != shell
            if not stale:
                return self.snapshot()
            if self.proc is not None or self.reader is not None:
                old = self._drop_session()
        if old:
            self._kill(*old)
        with self.lock:
            if not self.running and self.proc is None:
                self._start_session(shell, cwd)
            return self.snapshot()

    def restart(self, shell=None, cwd=None):
        shell = shell or default_shell()
        if not self._valid_shell(shell):
            raise ValueError('Unsupported console shell.')
        with self.lock:
            old = self._drop_session(mark=False)
        self._kill(*old)
        with self.lock:
            self._append('\n\x1b[36m[session restarted]\x1b[0m\n', to_run=False)
            self._start_session(shell, cwd)
            return self.snapshot()

    def set_cwd(self, cwd):
        path = str(cwd)
        with self.lock:
            if self.running:
                raise ValueError('Stop the running command before changing folders.')
            self.workspace = path
            if self.proc is not None and self.proc.poll() is None:
                try:
                    if self.shell in ('powershell', 'pwsh'):
                        self.proc.stdin.write(('Set-Location -LiteralPath ' + _ps_quote(path) + '\n').encode('utf8'))
                    else:
                        self.proc.stdin.write(('cd /d "' + path + '"\n').encode('utf8'))
                    self.proc.stdin.flush()
                except OSError:
                    pass
            self._bump()
            return self.snapshot()

    def send_input(self, text):
        if not isinstance(text, str) or len(text) > 16000:
            raise ValueError('Invalid input.')
        with self.lock:
            if not self.running or self.proc is None or self.proc.poll() is not None:
                raise ValueError('No running command is waiting for input.')
            payload = text if text.endswith('\n') else text + '\n'
            try:
                self.proc.stdin.write(payload.encode('utf8'))
                self.proc.stdin.flush()
            except OSError:
                raise ValueError('Could not send input to the process.')
            self._append(payload)
            self._bump()
            return self.snapshot()

    def start(self, command, shell, cwd):
        if not isinstance(command, str) or not command.strip() or len(command) > 16000:
            raise ValueError('Enter a command (maximum 16000 characters).')
        shell = shell or default_shell()
        if not self._valid_shell(shell):
            raise ValueError('Unsupported console shell.')
        if command.strip().lower() in ('cls', 'clear'):
            return self.clear()
        old = None
        with self.lock:
            if self.running:
                raise ValueError('A command is already running. Stop it first.')
            stale = self.proc is None or self.proc.poll() is not None or self.reader is None or self.shell != shell
            if stale and (self.proc is not None or self.reader is not None):
                old = self._drop_session()
        if old:
            self._kill(*old)
        with self.lock:
            if self.running:
                raise ValueError('A command is already running. Stop it first.')
            if self.proc is None:
                self._start_session(shell, cwd)
            elif self.shell != shell:
                raise ValueError('Switch shells when the session is idle.')
            run_id = uuid.uuid4().hex
            self.run_id = run_id
            self.sentinel = '__VAL_DONE__' + run_id + '__'
            self.run_output = ''
            self.exit_code = None
            self.duration_ms = None
            self.run_started = time.monotonic()
            self.running = True
            target_cwd = self.workspace or str(cwd)
            if self.workspace is None and cwd is not None:
                self.workspace = target_cwd
            label = 'PS7 ' if shell == 'pwsh' else 'PS ' if shell == 'powershell' else 'CMD '
            # Keep the prompt line in visual output only so run_text stays pure command output for the model.
            self._append('\n\x1b[1;36m' + label + target_cwd + '>\x1b[0m ' + command + '\n', to_run=False)
            self._bump()
            try:
                if shell in ('powershell', 'pwsh'):
                    tail = ('Write-Output (' + _ps_quote(self.sentinel)
                            + " + '|' + [string]$__val_ok + '|' + [string]$__val_code + '|' + (Get-Location).Path)")
                    # Base64 + Invoke-Expression keeps exact UTF-8 on PowerShell 5.1, leaves stdin free for
                    # interactive programs (single line), runs in the same scope (cd/vars persist), and catches
                    # ParserError (e.g. '&&' in PS 5.1) so the sentinel ALWAYS prints immediately instead of timing out.
                    b64 = base64.b64encode(command.encode('utf-8')).decode('ascii')
                    script = (
                        "$global:LASTEXITCODE=$null; $__val_ok=$true; "
                        f"try {{ Invoke-Expression ([System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64}'))); $__val_ok=$? }} "
                        "catch { Write-Output ($_.ToString()); $__val_ok=$false }; "
                        "$__val_code=$LASTEXITCODE; " + tail + '\n'
                    )
                    self.proc.stdin.write(script.encode('utf8'))
                else:
                    # Keep the CMD sentinel on its own line so parenthesized blocks like `if (...) else (...)`
                    # never swallow or break the `& echo` suffix.
                    script = command + '\necho ' + self.sentinel + '^|!errorlevel!^|!CD!\n'
                    self.proc.stdin.write(script.encode('utf8'))
                self.proc.stdin.flush()
            except OSError:
                self.running = False
                self.sentinel = None
                self._bump()
                raise ValueError('The console session closed. Try again.')
            deadline = time.monotonic() + 0.16
            while self.running and self.run_id == run_id:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(timeout=remaining)
            return self.snapshot()

    def stop(self):
        with self.lock:
            if self.proc is None and not self.running:
                return self.snapshot()
            old = self._drop_session(mark=True)
        self._kill(*old)
        return self.snapshot()

    def clear(self):
        with self.lock:
            if self.running:
                raise ValueError('Stop the command before clearing its output.')
            self.output = ''
            self.run_output = ''
            self.offset = 0
            self.run_id = None
            self.exit_code = None
            self.duration_ms = None
            self._bump()
            return self.snapshot()

    def complete(self, line, fallback_cwd=None):
        """Return path/file completions for the last token of `line` relative to the current folder."""
        text = str(line or '')
        with self.lock:
            base_cwd = self.workspace or (str(fallback_cwd) if fallback_cwd else os.getcwd())
        # Split out the last token (respecting an opening quote if present).
        m = re.search(r'(?:^|\s)("?)([^\s"]*)$', text)
        if not m:
            return {'prefix': text, 'matches': []}
        quote, token = m.group(1), m.group(2)
        start = m.start(1)
        prefix = text[:start]
        if not token:
            parent_dir = base_cwd
            needle = ''
            dir_prefix = ''
        else:
            norm = token.replace('/', os.sep)
            if os.sep in norm:
                head, needle = norm.rsplit(os.sep, 1)
                dir_prefix = token[:len(token) - len(needle)]
                if not head and token.startswith(('\\', '/')):
                    parent_dir = os.path.splitdrive(base_cwd)[0] + os.sep
                elif re.fullmatch(r'[A-Za-z]:', head):
                    # "C:\..." is absolute; on Windows os.path.isabs("C:") is false (it means
                    # "relative to the current folder of drive C"), which sent completion elsewhere.
                    parent_dir = head + os.sep
                else:
                    parent_dir = head if os.path.isabs(head) else os.path.join(base_cwd, head)
            else:
                parent_dir = base_cwd
                needle = norm
                dir_prefix = ''
        matches = []
        try:
            low = needle.lower()
            for entry in sorted(os.scandir(parent_dir), key=lambda e: (not e.is_dir(), e.name.lower())):
                if low and not entry.name.lower().startswith(low):
                    continue
                cand = dir_prefix + entry.name + (os.sep if entry.is_dir() else '')
                if ' ' in cand or quote:
                    cand = '"' + cand + '"'
                matches.append(cand)
                if len(matches) >= 40:
                    break
        except OSError:
            pass
        return {'prefix': prefix, 'matches': matches}

    def close(self):
        with self.lock:
            old = self._drop_session(mark=False)
        self._kill(*old)


class ConsoleHub:
    """Multi-tab console manager; backwards-compatible with single-Console calls (defaults to active tab)."""

    def __init__(self):
        self.lock = threading.RLock()
        self._cond = threading.Condition(self.lock)
        self.seq = 0
        self._counter = 1
        first = Console('t1', 'Terminal 1')
        first.on_change = self._notify
        self.tabs = {'t1': first}
        self.order = ['t1']
        self.active_id = 't1'
        self._agent_tab_id = None

    def _notify(self):
        with self.lock:
            self.seq += 1
            self._cond.notify_all()

    def wait_change(self, since_seq, timeout=1.0):
        with self.lock:
            if self.seq == since_seq:
                self._cond.wait(timeout=timeout)
            return self.seq

    def _get(self, tab_id=None, prefer_agent=False):
        with self.lock:
            tid = str(tab_id or '').strip()
            if not tid:
                if prefer_agent and self._agent_tab_id and self._agent_tab_id in self.tabs:
                    tid = self._agent_tab_id
                else:
                    tid = self.active_id
            tab = self.tabs.get(tid) or self.tabs.get(self.active_id) or next(iter(self.tabs.values()))
            return tab

    def list_tabs(self):
        with self.lock:
            ordered = [(tid, self.tabs.get(tid)) for tid in self.order]
        out = []
        for tid, c in ordered:
            if not c:
                continue
            snap = c.snapshot()
            out.append({
                'id': tid,
                'title': snap['title'] or tid,
                'shell': snap['shell'],
                'running': snap['running'],
                'exit_code': snap['exit_code'],
                'cwd': snap['cwd'],
            })
        return out

    def snapshot(self, tab_id=None, ui=False):
        tab = self._get(tab_id, prefer_agent=not ui and not tab_id)
        data = tab.snapshot()
        tabs = self.list_tabs()
        with self.lock:
            data['active_tab'] = self.active_id
            data['tabs'] = tabs
            data['available_shells'] = available_shells()
            data['hub_seq'] = self.seq
        return data

    def new_tab(self, shell=None, cwd=None, title=None):
        shell = shell or default_shell()
        with self.lock:
            if len(self.order) >= MAX_TABS:
                raise ValueError(f'Máximo {MAX_TABS} pestañas de consola.')
            self._counter += 1
            tid = f't{self._counter}'
            tab = Console(tid, str(title or '').strip()[:40] or f'Terminal {self._counter}')
            tab.on_change = self._notify
            if shell in available_shells():
                tab.shell = shell
            if cwd:
                tab.workspace = str(cwd)
            self.tabs[tid] = tab
            self.order.append(tid)
            self.active_id = tid
            self._notify()
        return self.snapshot(tid)

    def select_tab(self, tab_id):
        with self.lock:
            tid = str(tab_id or '').strip()
            if tid not in self.tabs:
                raise ValueError('Esa pestaña de consola no existe.')
            self.active_id = tid
            self._notify()
        return self.snapshot(tid)

    def rename_tab(self, tab_id, title):
        name = str(title or '').strip()[:40]
        if not name:
            raise ValueError('Escribe un nombre para la pestaña.')
        with self.lock:
            tid = str(tab_id or '').strip() or self.active_id
            tab = self.tabs.get(tid)
            if not tab:
                raise ValueError('Esa pestaña de consola no existe.')
        with tab.lock:
            tab.title = name
        self._notify()
        return self.snapshot(tid)

    def close_tab(self, tab_id):
        with self.lock:
            tid = str(tab_id or '').strip() or self.active_id
            if len(self.order) <= 1:
                raise ValueError('Debe quedar al menos una pestaña de consola.')
            tab = self.tabs.pop(tid, None)
            if not tab:
                raise ValueError('Esa pestaña de consola no existe.')
            self.order = [x for x in self.order if x != tid]
            if self.active_id == tid:
                self.active_id = self.order[-1]
            if self._agent_tab_id == tid:
                self._agent_tab_id = None
            self._notify()
        tab.close()
        return self.snapshot(self.active_id)

    def warm(self, shell, cwd, tab_id=None):
        tab = self._get(tab_id)
        tab.warm(shell, cwd)
        return self.snapshot(tab.tab_id)

    def start(self, command, shell, cwd, tab_id=None):
        tab = self._get(tab_id, prefer_agent=not tab_id)
        if not tab_id:
            with self.lock:
                self._agent_tab_id = tab.tab_id
        tab.start(command, shell, cwd)
        return self.snapshot(tab.tab_id)

    def send_input(self, text, tab_id=None):
        tab = self._get(tab_id, prefer_agent=not tab_id)
        tab.send_input(text)
        return self.snapshot(tab.tab_id)

    def stop(self, tab_id=None):
        tab = self._get(tab_id, prefer_agent=not tab_id)
        tab.stop()
        return self.snapshot(tab.tab_id)

    def restart(self, shell, cwd, tab_id=None):
        tab = self._get(tab_id)
        tab.restart(shell, cwd)
        return self.snapshot(tab.tab_id)

    def set_cwd(self, cwd, tab_id=None):
        tab = self._get(tab_id)
        tab.set_cwd(cwd)
        return self.snapshot(tab.tab_id)

    def clear(self, tab_id=None):
        tab = self._get(tab_id)
        tab.clear()
        return self.snapshot(tab.tab_id)

    def complete(self, line, fallback_cwd=None, tab_id=None):
        tab = self._get(tab_id)
        return tab.complete(line, fallback_cwd)

    def close(self):
        with self.lock:
            tabs = list(self.tabs.values())
        for tab in tabs:
            tab.close()
