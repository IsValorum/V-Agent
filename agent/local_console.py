"""User- and agent-operated console with persistent multi-tab PowerShell / pwsh / cmd sessions,
dual Structured + native Windows ConPTY modes, live cwd & duration tracking, interactive stdin
& control signals, smart tab completion, delta SSE streaming, and instant change notifications."""
import codecs
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid

MAX_OUTPUT = 1000000
MAX_TABS = 12
MAX_COMMAND_LOG = 50

_CD_PREFIX_RE = re.compile(r'^(?:cd|chdir|pushd|set-location|sl)\s+', re.I)
_PS_COMMON_CMDLETS = (
    'Get-ChildItem', 'Get-Content', 'Get-Process', 'Get-Service', 'Get-Location',
    'Set-Location', 'Get-Item', 'New-Item', 'Remove-Item', 'Copy-Item', 'Move-Item',
    'Select-String', 'Select-Object', 'Where-Object', 'ForEach-Object', 'Sort-Object',
    'Measure-Object', 'Format-Table', 'Format-List', 'Out-String', 'Out-File',
    'Write-Output', 'Write-Host', 'Test-Path', 'Resolve-Path', 'Join-Path',
    'Invoke-WebRequest', 'Invoke-RestMethod', 'ConvertFrom-Json', 'ConvertTo-Json',
    'Start-Process', 'Stop-Process', 'Get-Command', 'Get-Help', 'Get-Date',
    'Get-NetTCPConnection', 'Test-NetConnection', 'Get-FileHash', 'Compress-Archive',
    'Expand-Archive',
)
_PATH_EXES_CACHE = {'at': 0.0, 'names': ()}


_PS_PTY_PROMPT = (
    "[Console]::InputEncoding=[System.Text.UTF8Encoding]::new($false);"
    "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false);"
    "$OutputEncoding=[Console]::OutputEncoding;"
    "function prompt { $__ok=$?; $__ec=if($__ok){0}elseif($LASTEXITCODE){$LASTEXITCODE}else{1}; "
    "$__p=(Get-Location).ProviderPath; "
    "[Console]::Write([char]27+']9;9;'+$__p+[char]7+[char]27+']133;D;'+$__ec+[char]7); "
    "'PS '+$__p+'> ' }"
)


def _ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def available_shells():
    shells = ['powershell', 'cmd']
    if shutil.which('pwsh'):
        shells.insert(0, 'pwsh')
    return shells


def default_shell():
    return available_shells()[0]


def pty_available():
    try:
        import win_conpty
        return bool(win_conpty.is_available())
    except Exception:
        return False


def _path_executables():
    now = time.monotonic()
    if _PATH_EXES_CACHE['at'] and (now - _PATH_EXES_CACHE['at']) < 120.0:
        return _PATH_EXES_CACHE['names']
    found = set()
    exts = {e.lower() for e in (os.environ.get('PATHEXT') or '.EXE;.CMD;.BAT;.PS1;.COM').split(';') if e}
    for folder in (os.environ.get('PATH') or '').split(os.pathsep):
        if not folder or not os.path.isdir(folder):
            continue
        try:
            for entry in os.scandir(folder):
                if not entry.is_file():
                    continue
                stem, ext = os.path.splitext(entry.name)
                if ext.lower() in exts and stem:
                    found.add(stem)
        except OSError:
            continue
        if len(found) >= 1200:
            break
    names = tuple(sorted(found, key=str.lower))
    _PATH_EXES_CACHE['at'] = now
    _PATH_EXES_CACHE['names'] = names
    return names


class Console:
    def __init__(self, tab_id='t1', title=None, mode='structured', cols=120, rows=32):
        self.tab_id = tab_id
        self.title = title or ''
        self.mode = 'pty' if (mode == 'pty' and pty_available()) else 'structured'
        self.cols = max(20, min(int(cols or 120), 400))
        self.rows = max(6, min(int(rows or 32), 200))
        self.lock = threading.RLock()
        self._cond = threading.Condition(self.lock)
        self.proc = None
        self._pty = None
        self._screen = None
        self.reader = None
        self.shell = None
        self.workspace = None
        self.output = ''
        self.offset = 0
        self.run_output = ''
        self.run_id = None
        self.exit_code = None
        self.running = False
        self._pty_busy = False
        self._pty_prompt_line = ''
        self.sentinel = None
        self.session_id = 0
        self.started = None
        self.run_started = None
        self.duration_ms = None
        self.quiet = False
        self._temp_cmd = None
        self.run_output_truncated = False
        self._agent_read_pos = 0
        self._pty_read_pos = 0
        self._pty_busy = False
        self._pty_start_prompt = 0
        self._pty_start_line = 0
        self._pty_last_cmd = ''
        self._pty_prompt_line = ''
        self._pty_bytes = 0
        self.owner_workspace = None
        self._sandbox_thread = None
        self._sandbox_cancel = None
        self._last_output_at = 0.0
        self.commands = []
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

    def _is_alive(self):
        if self.mode == 'pty':
            return self._pty is not None and self._pty.poll() is None
        return self.proc is not None and self.proc.poll() is None

    def _record_command_finish(self, exit_code, duration_ms):
        if not self.commands:
            return
        last = self.commands[-1]
        if last.get('id') == self.run_id:
            last['running'] = False
            last['exit_code'] = exit_code
            last['duration_ms'] = duration_ms
            if self.workspace:
                last['cwd'] = self.workspace

    def snapshot(self, full=False):
        with self.lock:
            if self.mode == 'pty':
                pty_proc = self._pty
                alive = pty_proc is not None and pty_proc.poll() is None
                if self._pty_busy and alive and self._looks_like_lost_pty_prompt():
                    # The prompt was replaced without our OSC marker: the visible prompt is the
                    # only completion signal, so settle the command here (snapshots are polled).
                    self._finish_pty_command(None)
                    self._bump()
                if not alive:
                    self._pty_busy = False
                    if self.running:
                        self.running = False
                        if pty_proc is not None and self.exit_code is None:
                            self.exit_code = pty_proc.poll()
                        if self.run_started is not None and self.duration_ms is None:
                            self.duration_ms = int(round((time.monotonic() - self.run_started) * 1000))
                        self._record_command_finish(self.exit_code, self.duration_ms)
                screen_text = self._screen.render() if self._screen is not None else ''
                screen_ansi = self._screen.render_ansi() if self._screen is not None else self.output
                if self._screen is not None and self._screen.cwd:
                    self.workspace = self._screen.cwd
                cmd_out = self._screen.render_since(self._pty_start_line) if self._screen is not None else self.run_output
                raw_run = cmd_out if full else cmd_out[-200000:]
                truncated = bool(not full and len(cmd_out) > 200000)
                return {
                    'tab_id': self.tab_id,
                    'title': self.title,
                    'mode': 'pty',
                    'pty_alive': alive,
                    'cols': self.cols,
                    'rows': self.rows,
                    'id': self.run_id,
                    'text': screen_ansi,
                    'screen_text': screen_text,
                    'offset': 0,
                    'total_chars': len(screen_ansi),
                    'running': bool(alive and self._pty_busy),
                    'exit_code': self.exit_code,
                    'duration_ms': self.duration_ms,
                    'run_text': raw_run,
                    'run_text_truncated': truncated,
                    'shell': self.shell or default_shell(),
                    'cwd': self.workspace,
                    'session': self.session_id,
                    'commands': [dict(c) for c in self.commands[-16:]],
                    'seq': self.seq,
                }
            process = self.proc
            if self.running and process is not None and process.poll() is not None:
                self.running = False
                if self.exit_code is None:
                    self.exit_code = process.returncode
                if self.run_started is not None and self.duration_ms is None:
                    self.duration_ms = int(round((time.monotonic() - self.run_started) * 1000))
                self._record_command_finish(self.exit_code, self.duration_ms)
            raw_run = self.run_output if (full and not self.running) else self.run_output[-200000:]
            truncated = bool(self.run_output_truncated or (not (full and not self.running) and len(self.run_output) > 200000))
            return {
                'tab_id': self.tab_id,
                'title': self.title,
                'mode': 'structured',
                'pty_alive': False,
                'cols': self.cols,
                'rows': self.rows,
                'id': self.run_id,
                'text': self.output,
                'offset': self.offset,
                'total_chars': self.offset + len(self.output),
                'running': bool(self.running),
                'exit_code': self.exit_code,
                'duration_ms': self.duration_ms,
                'run_text': raw_run,
                'run_text_truncated': truncated,
                'shell': self.shell or default_shell(),
                'cwd': self.workspace,
                'session': self.session_id,
                'commands': [dict(c) for c in self.commands[-16:]],
                'seq': self.seq,
            }

    def snapshot_delta(self, since_total, since_session):
        """Return a lightweight delta payload when the client only needs newly appended bytes."""
        with self.lock:
            snap = self.snapshot()
            # PTY tabs update cells in place (progress bars, countdowns, cursor edits), so send
            # the compact cursor-emulated ANSI frame directly for glitch-free rendering.
            if self.mode == 'pty':
                snap['full_replace'] = True
                return snap
            total = snap['total_chars']
            if (since_session == snap['session'] and since_total is not None
                    and snap['offset'] <= since_total <= total):
                delta_len = total - since_total
                delta = self.output[len(self.output) - delta_len:] if delta_len else ''
                snap.pop('text', None)
                snap.pop('run_text', None)
                snap.pop('screen_text', None)
                snap['delta'] = delta
                snap['delta_from'] = since_total
                return snap
            snap['full_replace'] = True
            return snap

    def read_new_output(self, advance=True):
        """Return output emitted since the last agent read on this tab."""
        with self.lock:
            if self.mode == 'pty':
                if self._screen is not None:
                    text = self._screen.render_since(self._pty_read_pos)
                    if advance:
                        self._pty_read_pos = self._screen.total_line_count()
                    return text
                return ''
            if self._agent_read_pos > len(self.run_output):
                self._agent_read_pos = 0
            chunk = self.run_output[self._agent_read_pos:]
            if advance:
                self._agent_read_pos = len(self.run_output)
            return chunk

    def wait_until(self, until=None, timeout=15.0, quiet_seconds=2.5, cancel_event=None, wait_for_finish=False):
        """Wait using the console condition variable until finished, `until` matches, or timeout."""
        needle = str(until or '').strip().lower()
        limit = max(0.2, min(float(timeout or 15.0), 300.0))
        deadline = time.monotonic() + limit
        matched = False
        quiet_settled = False
        with self.lock:
            start_pos = self._pty_read_pos if self.mode == 'pty' else self._agent_read_pos
            start_total = self._pty_bytes if self.mode == 'pty' else (self.offset + len(self.output))
            last_change = self._last_output_at or time.monotonic()
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    break
                if self.mode == 'pty':
                    alive = self._pty is not None and self._pty.poll() is None
                    fresh = self._screen.render_since(start_pos) if self._screen is not None else ''
                    if needle and needle in fresh.lower():
                        # `fresh` starts with the terminal's echo of the command we typed. An
                        # `until='READY'` must not succeed just because the command was
                        # `echo READY`; look for it in the actual output (best-effort cleaner).
                        probe = self._clean_pty_output_for_match(fresh)
                        if needle in probe.lower():
                            matched = True
                            break
                    if not alive or not self._pty_busy:
                        break
                    if self._looks_like_lost_pty_prompt():
                        # Same fallback as snapshot(): the prompt was replaced without OSC.
                        self._finish_pty_command(None)
                        break
                    cur_total = self._pty_bytes
                    # Quiet-settle exists to hand an interactive prompt back to the model. With an
                    # explicit `until` the caller asked for that text: a quiet command is not a
                    # match (a long `ping ... & echo DONE` used to return early with until_found
                    # false after 2.5 s of silence).
                    if not wait_for_finish and not needle and cur_total > start_total:
                        idle_for = time.monotonic() - (self._last_output_at or last_change)
                        target_quiet = max(0.45, min(quiet_seconds, 1.4))
                        if idle_for >= target_quiet:
                            quiet_settled = True
                            break
                else:
                    fresh = self.run_output[min(start_pos, len(self.run_output)):]
                    if needle and needle in fresh.lower():
                        matched = True
                        break
                    if not self.running:
                        break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(timeout=min(0.2, remaining))
            return matched, quiet_settled

    def _clean_pty_output_for_match(self, raw_text):
        """Strip the echoed command header from fresh PTY text before matching `until`.

        Unlike the stricter display cleaner in pc_mcp, this also understands a custom prompt
        remembered from the previous command (for example `prompt $G` leaves the line `>`).
        """
        lines = str(raw_text or '').splitlines()
        command = str(self._pty_last_cmd or '').strip()
        cmd_first = (command.splitlines()[:1] or [''])[0].strip()
        if not lines or not cmd_first:
            return str(raw_text or '')
        prompt = (self._pty_prompt_line or '').strip()
        first = lines[0].strip()
        if prompt and first.startswith(prompt):
            rest = first[len(prompt):].strip()
        else:
            found = re.match(r'^(?:PS\s+)?[A-Za-z]:\\[^>]*>\s*', first)
            rest = first[found.end():] if found else first
        target = re.sub(r'\s+', '', cmd_first)
        acc = re.sub(r'\s+', '', rest)
        if acc == target or acc.endswith(target):
            lines = lines[1:]
        else:
            for idx in range(1, min(4, len(lines))):
                acc += re.sub(r'\s+', '', lines[idx])
                if acc == target or acc.endswith(target):
                    lines = lines[idx + 1:]
                    break
        if lines:
            last = lines[-1].strip()
            if (prompt and last == prompt) or re.fullmatch(r'(?:PS\s+)?[A-Za-z]:\\[^>]*>\s*', last):
                lines = lines[:-1]
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
        return '\n'.join(lines)

    def _append(self, text, to_run=True):
        if not text:
            return
        self._last_output_at = time.monotonic()
        self.output += text
        if len(self.output) > MAX_OUTPUT:
            self.offset += len(self.output) - MAX_OUTPUT
            self.output = self.output[-MAX_OUTPUT:]
        if to_run:
            self.run_output += text
            if len(self.run_output) > MAX_OUTPUT * 2:
                cut = len(self.run_output) - MAX_OUTPUT * 2
                self.run_output_truncated = True
                self.run_output = self.run_output[-MAX_OUTPUT * 2:]
                self._agent_read_pos = max(0, self._agent_read_pos - cut)

    def _cleanup_temp_cmd(self):
        path = self._temp_cmd
        self._temp_cmd = None
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _finish_run(self, post):
        self._cleanup_temp_cmd()
        line = post.splitlines()[0] if post.splitlines() else ''
        parts = line.split('|')
        code = None
        new_cwd = None
        if self.shell in ('powershell', 'pwsh'):
            if len(parts) >= 3 and parts[0] == '':
                # PowerShell: |True|0|C:\path
                ok = parts[1].strip().lower() == 'true'
                raw = parts[2].strip()
                if ok:
                    code = 0
                elif raw and re.fullmatch(r'-?\d+', raw) and int(raw) != 0:
                    code = int(raw)
                else:
                    code = 1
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
        self._pty_busy = False
        self._pty_prompt_line = ''
        self.sentinel = None
        if self.run_started is not None:
            self.duration_ms = int(round((time.monotonic() - self.run_started) * 1000))
        self._record_command_finish(self.exit_code, self.duration_ms)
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
                        # O(1) tail-window scan instead of copying up to 2 MB of run_output per chunk.
                        # Keep a 4 KB window so a sentinel line split before its trailing newline
                        # (sentinel + exit code + long Windows cwd) is always captured whole.
                        needle = self.sentinel + '|'
                        tail_len = min(len(self.run_output), len(needle) + 4096)
                        tail_start = len(self.run_output) - tail_len
                        window = (self.run_output[tail_start:] if tail_len else '') + text
                        rel_index = window.find(needle)
                        if rel_index >= 0:
                            index = tail_start + rel_index
                            rest = window[rel_index + len(self.sentinel):]
                            # Wait until the sentinel's trailing newline arrives so we get exit_code and cwd whole.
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
                                self._agent_read_pos = min(self._agent_read_pos, len(self.run_output))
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
                    self._cleanup_temp_cmd()
                    if self.running:
                        self.running = False
                        if self.exit_code is None:
                            if process.poll() is None:
                                try:
                                    process.wait(timeout=0.5)
                                except subprocess.TimeoutExpired:
                                    pass
                            if process.poll() is not None:
                                self.exit_code = process.returncode
                        if self.run_started is not None:
                            self.duration_ms = int(round((time.monotonic() - self.run_started) * 1000))
                        self._record_command_finish(self.exit_code, self.duration_ms)
                    self.proc = None
                    self._bump()
                try:
                    process.stdout.close()
                except OSError:
                    pass
                try:
                    if process.stdin:
                        process.stdin.close()
                except OSError:
                    pass
                if self.reader is threading.current_thread():
                    self.reader = None

    def _read_pty(self, pty_proc, session_id):
        decoder = codecs.getincrementaldecoder('utf8')(errors='replace')
        def _on_prompt(code):
            if self._screen is not None and self._screen.cwd:
                self.workspace = self._screen.cwd
            if self._pty_busy and self._screen is not None and self._screen.prompt_count > self._pty_start_prompt:
                # PowerShell emits exact exit code via OSC 133;D;<code>; cmd omits it (keep None honestly).
                self._finish_pty_command(code)
        try:
            while True:
                chunk = pty_proc.read(16384)
                if not chunk:
                    break
                text = decoder.decode(chunk)
                with self.lock:
                    if session_id != self.session_id:
                        return
                    self._pty_bytes += len(text)
                    self._last_output_at = time.monotonic()
                    if self._screen is not None:
                        self._screen.feed(text, reply_cb=pty_proc.write, on_prompt=_on_prompt)
                        if self._screen.cwd:
                            self.workspace = self._screen.cwd
                    self._bump()
        except OSError:
            pass
        finally:
            with self.lock:
                try:
                    tail = decoder.decode(b'', final=True)
                    if tail and session_id == self.session_id:
                        self._pty_bytes += len(tail)
                        if self._screen is not None:
                            self._screen.feed(tail, on_prompt=_on_prompt)
                except Exception:
                    pass
                if session_id == self.session_id:
                    code = pty_proc.poll()
                    if code is None:
                        try:
                            code = pty_proc.wait(timeout=0.5)
                        except TimeoutError:
                            code = pty_proc.poll()
                    self.exit_code = code
                    self.running = False
                    self._pty_busy = False
                    if self.run_started is not None:
                        self.duration_ms = int(round((time.monotonic() - self.run_started) * 1000))
                    self._record_command_finish(self.exit_code, self.duration_ms)
                    self._pty = None
                    self._bump()
                try:
                    pty_proc.close()
                except Exception:
                    pass
                if self.reader is threading.current_thread():
                    self.reader = None

    def _kill(self, process, pty_proc, reader):
        if pty_proc is not None:
            try:
                pty_proc.kill()
            except Exception:
                pass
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

    def _build_env(self, quiet=False):
        environment = {k: v for k, v in os.environ.items() if k != 'STRATA_PC_ACCESS_KEY'}
        # Keep PYTHONIOENCODING/PYTHONUNBUFFERED without PYTHONUTF8 so Python scripts read files
        # the same way here as in stateless shell_run (see shell_hygiene.QUIET_ENV rationale).
        environment.update({
            'PYTHONIOENCODING': 'utf-8', 'PYTHONUNBUFFERED': '1',
            'GIT_PAGER': 'cat', 'PIP_DISABLE_PIP_VERSION_CHECK': '1',
        })
        if quiet:
            environment.update({
                'NO_COLOR': '1', 'FORCE_COLOR': '0', 'CLICOLOR': '0', 'PY_COLORS': '0', 'TERM': 'dumb',
                'GIT_TERMINAL_PROMPT': '0', 'GCM_INTERACTIVE': 'never',
                'PIP_NO_INPUT': '1', 'PIP_PROGRESS_BAR': 'off',
                'npm_config_progress': 'false', 'npm_config_fund': 'false', 'npm_config_update_notifier': 'false',
                'DOTNET_CLI_TELEMETRY_OPTOUT': '1', 'DOTNET_NOLOGO': '1', 'POWERSHELL_TELEMETRY_OPTOUT': '1',
            })
        else:
            environment.update({'TERM': 'xterm-256color', 'COLORTERM': 'truecolor', 'FORCE_COLOR': '1'})
        return environment

    def _start_pty_session(self, shell, cwd, quiet=False):
        import win_conpty
        environment = self._build_env(quiet=False)
        if quiet:
            environment['GIT_TERMINAL_PROMPT'] = '0'
            environment['PIP_DISABLE_PIP_VERSION_CHECK'] = '1'
        self.quiet = bool(quiet)
        if shell == 'pwsh':
            argv = [shutil.which('pwsh') or 'pwsh.exe', '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-NoExit', '-Command', _PS_PTY_PROMPT]
        elif shell == 'powershell':
            argv = ['powershell.exe', '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-NoExit', '-Command', _PS_PTY_PROMPT]
        else:
            # Emit standard OSC 9;9 (live cwd) + OSC 133;D (command finished) silently inside the prompt.
            argv = ['cmd.exe', '/Q', '/D', '/V:ON', '/K', 'chcp 65001<nul >nul & prompt $E]9;9;$P$E\\$E]133;D$E\\$P$G']
        cmd_line = win_conpty.build_command_line(argv)
        self._screen = win_conpty.TerminalScreen(self.cols, self.rows)
        self._pty = win_conpty.ConPTYProcess(cmd_line, cwd=str(cwd) if cwd else None, env=environment,
                                             cols=self.cols, rows=self.rows)
        self.proc = None
        self.shell = shell
        self.workspace = str(cwd) if cwd else os.getcwd()
        self.session_id += 1
        self.started = time.time()
        self.running = False
        self._pty_busy = False
        self._pty_start_prompt = 0
        self._pty_start_line = 0
        self._pty_prompt_line = ''
        self._pty_read_pos = 0
        self.exit_code = None
        self.reader = threading.Thread(target=self._read_pty, args=(self._pty, self.session_id), daemon=True)
        self.reader.start()
        self._bump()

    def _start_session(self, shell, cwd, quiet=False):
        if self.mode == 'pty':
            self._start_pty_session(shell, cwd, quiet=quiet)
            return
        environment = self._build_env(quiet=quiet)
        self.quiet = bool(quiet)
        if shell == 'pwsh':
            argv = [shutil.which('pwsh') or 'pwsh.exe', '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-NoExit', '-Command', '-']
        elif shell == 'powershell':
            argv = ['powershell.exe', '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-NoExit', '-Command', '-']
        else:
            # Run chcp/prompt via /K so the initial C:\...> prompt never leaks into the first run_text.
            argv = ['cmd.exe', '/Q', '/D', '/V:ON', '/K', 'chcp 65001>nul & prompt __VALP__']
        self.proc = subprocess.Popen(argv, cwd=str(cwd), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     env=environment, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self._pty = None
        self.shell = shell
        self.workspace = str(cwd)
        self.session_id += 1
        self.started = time.time()
        self.reader = threading.Thread(target=self._read, args=(self.proc, self.session_id), daemon=True)
        self.reader.start()
        if shell in ('powershell', 'pwsh'):
            init = ("[Console]::InputEncoding=[System.Text.UTF8Encoding]::new($false);"
                    "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false);"
                    "$OutputEncoding=[Console]::OutputEncoding;"
                    "$ProgressPreference='SilentlyContinue'")
            try:
                self.proc.stdin.write((init + '\n').encode('utf8'))
                self.proc.stdin.flush()
            except OSError:
                pass
        self._bump()

    def _drop_session(self, mark=False):
        self._cleanup_temp_cmd()
        if self._sandbox_cancel is not None:
            # Stop the MXC worker too: dropping the state alone does not end the isolated process.
            self._sandbox_cancel.set()
        process = self.proc
        pty_proc = self._pty
        reader = self.reader
        self.session_id += 1
        self.proc = None
        self._pty = None
        self.reader = None
        self.running = False
        self._pty_busy = False
        self._pty_prompt_line = ''
        self.sentinel = None
        if mark and self.output:
            self._append('\n\x1b[33m[session stopped; the next command restarts it]\x1b[0m\n', to_run=False)
        self._bump()
        return process, pty_proc, reader

    def resize(self, cols, rows):
        cols = max(20, min(int(cols), 400))
        rows = max(6, min(int(rows), 200))
        with self.lock:
            self.cols = cols
            self.rows = rows
            if self._screen is not None:
                self._screen.resize(cols, rows)
            if self._pty is not None and self._pty.poll() is None:
                self._pty.resize(cols, rows)
            self._bump()
            return self.snapshot()

    def warm(self, shell=None, cwd=None, mode=None):
        """Pre-start the interactive shell session when the Console window opens so the first command is instant."""
        shell = shell or default_shell()
        if not self._valid_shell(shell):
            raise ValueError('Unsupported console shell.')
        target_mode = self.mode
        if mode in ('structured', 'pty'):
            if mode == 'pty' and not pty_available():
                raise ValueError('Native Windows ConPTY is not available on this system.')
            target_mode = mode
        old = None
        with self.lock:
            if self.mode == 'structured' and self.running:
                return self.snapshot()
            stale = (
                not self._is_alive()
                or self.reader is None
                or self.shell != shell
                or self.mode != target_mode
            )
            if not stale:
                return self.snapshot()
            if self.proc is not None or self._pty is not None or self.reader is not None:
                old = self._drop_session()
            self.mode = target_mode
        if old:
            self._kill(*old)
        with self.lock:
            if not self._is_alive():
                self._start_session(shell, cwd)
            return self.snapshot()

    def restart(self, shell=None, cwd=None, mode=None):
        shell = shell or default_shell()
        if not self._valid_shell(shell):
            raise ValueError('Unsupported console shell.')
        if mode in ('structured', 'pty'):
            if mode == 'pty' and not pty_available():
                raise ValueError('Native Windows ConPTY is not available on this system.')
        with self.lock:
            if mode in ('structured', 'pty'):
                self.mode = mode
            old = self._drop_session(mark=False)
        self._kill(*old)
        with self.lock:
            if self._screen is not None:
                self._screen.clear()
            self._append('\n\x1b[36m[session restarted]\x1b[0m\n', to_run=False)
            self._start_session(shell, cwd)
            return self.snapshot()

    def set_cwd(self, cwd):
        path = str(cwd)
        if any(ch in path for ch in ('\r', '\n', '\x00', '"')):
            raise ValueError('Invalid folder path.')
        if not os.path.isdir(path):
            raise ValueError('Folder does not exist: ' + path)
        with self.lock:
            if self.running or self._pty_busy:
                raise ValueError('Stop the running command before changing folders.')
            self.workspace = path
            if self.mode == 'pty' and self._pty is not None and self._pty.poll() is None:
                try:
                    if self.shell in ('powershell', 'pwsh'):
                        self._pty.write('Set-Location -LiteralPath ' + _ps_quote(path) + '\r')
                    else:
                        self._pty.write('cd /d "' + path + '"\r')
                except OSError:
                    pass
            elif self.proc is not None and self.proc.poll() is None:
                try:
                    if self.shell in ('powershell', 'pwsh'):
                        self.proc.stdin.write(('Set-Location -LiteralPath ' + _ps_quote(path) + '\n').encode('utf8'))
                    else:
                        self.proc.stdin.write(('cd /d "' + path + '"\r\n').encode('utf8'))
                    self.proc.stdin.flush()
                except OSError:
                    pass
            self._bump()
            return self.snapshot()

    def send_signal(self, signal_name='ctrl_c'):
        """Send an interactive control signal (ctrl_c/sigint, ctrl_d/eof, ctrl_z, esc, kill)."""
        sig = str(signal_name or 'ctrl_c').strip().lower()
        if sig in ('ctrl_c', 'ctrl+c', 'sigint', 'int', 'interrupt'):
            if self.mode == 'pty':
                with self.lock:
                    if self._pty is None or self._pty.poll() is not None:
                        snap = self.snapshot()
                        snap['signaled'] = False
                        snap['signal'] = 'ctrl_c'
                        snap['interrupted'] = 'idle'
                        return snap
                    try:
                        self._pty.send_ctrl_c()
                    except OSError as error:
                        raise ValueError('Could not send Ctrl+C to ConPTY: ' + str(error))
                    self._bump()
                    snap = self.snapshot()
                    snap['signaled'] = True
                    snap['signal'] = 'ctrl_c'
                    snap['interrupted'] = 'kept'
                    return snap
            snap = self.interrupt()
            snap['signaled'] = snap.get('interrupted') != 'idle'
            snap['signal'] = 'ctrl_c'
            return snap
        if sig in ('ctrl_d', 'ctrl+d', 'eof'):
            if self.mode == 'pty':
                with self.lock:
                    if self._pty is None or self._pty.poll() is not None:
                        raise ValueError('No active PTY session to send EOF to.')
                    payload = b'\x1a\r' if self.shell == 'cmd' else b'\x04'
                    self._pty.write(payload)
                    self._bump()
                    snap = self.snapshot()
                    snap['signaled'] = True
                    snap['signal'] = 'eof'
                    return snap
            snap = self.send_input('\x1a', raw=True)
            snap['signaled'] = True
            snap['signal'] = 'eof'
            return snap
        if sig in ('ctrl_z', 'ctrl+z'):
            if self.mode == 'pty':
                with self.lock:
                    if self._pty is None or self._pty.poll() is not None:
                        raise ValueError('No active PTY session to send Ctrl+Z to.')
                    self._pty.write(b'\x1a')
                    self._bump()
                    snap = self.snapshot()
                    snap['signaled'] = True
                    snap['signal'] = 'ctrl_z'
                    return snap
            snap = self.send_input('\x1a', raw=True)
            snap['signaled'] = True
            snap['signal'] = 'ctrl_z'
            return snap
        if sig in ('esc', 'escape'):
            if self.mode == 'pty':
                with self.lock:
                    if self._pty is None or self._pty.poll() is not None:
                        raise ValueError('No active PTY session.')
                    self._pty.write(b'\x1b')
                    self._bump()
                    snap = self.snapshot()
                    snap['signaled'] = True
                    snap['signal'] = 'esc'
                    return snap
            raise ValueError('ESC key requires a PTY session (pty=true).')
        if sig in ('kill', 'sigkill', 'stop'):
            snap = self.stop()
            snap['signaled'] = bool(snap.get('stopped'))
            snap['signal'] = 'kill'
            if snap.get('stopped'):
                snap['note'] = ('The running shell was killed and its session reset. The tab stays open; '
                                'its cwd and variables are gone (the next command starts a fresh shell).')
            return snap
        raise ValueError(f'Unsupported signal {signal_name!r}; valid signals: ctrl_c, ctrl_d, ctrl_z, esc, kill.')

    def send_input(self, text, raw=False):
        if not isinstance(text, str) or len(text) > 16000 or (not raw and '\x00' in text):
            raise ValueError('Invalid input.')
        with self.lock:
            if self.mode == 'pty':
                if self._pty is None or self._pty.poll() is not None:
                    raise ValueError('No active PTY session is running.')
                started_here = False
                if raw:
                    payload = text
                else:
                    if not self._pty_busy and self._screen is not None:
                        self._pty_start_prompt = self._screen.prompt_count
                        self._pty_start_line = self._screen.total_line_count()
                        self._pty_read_pos = self._pty_start_line
                        self._pty_last_cmd = text
                        self._pty_busy = True
                        self.running = True
                        self.run_started = time.monotonic()
                        self.exit_code = None
                        started_here = True
                    clean_in = text.replace('\r\n', '\r').replace('\n', '\r')
                    payload = clean_in if clean_in.endswith('\r') else clean_in + '\r'
                try:
                    self._pty.write(payload.encode('utf-8'))
                except OSError:
                    if started_here:
                        self._finish_pty_command(None)
                    raise ValueError('Could not send input to the PTY session.')
                self._bump()
                return self.snapshot()
            if not self.running or self.proc is None or self.proc.poll() is not None:
                raise ValueError('No running command is waiting for input.')
            if raw:
                payload = text
            else:
                import shell_hygiene
                payload = shell_hygiene.format_stdin(text, self.shell or 'powershell')
            try:
                self.proc.stdin.write(payload.encode('utf8'))
                self.proc.stdin.flush()
            except OSError:
                raise ValueError('Could not send input to the process.')
            self._append(payload.replace('\r\n', '\n'))
            self._bump()
            return self.snapshot()

    def start(self, command, shell, cwd, quiet=False, stdin_text=None, pty=False):
        if not isinstance(command, str) or not command.strip() or '\x00' in command or len(command) > 16000:
            raise ValueError('Enter a command (maximum 16000 characters).')
        if stdin_text is not None and (not isinstance(stdin_text, str) or '\x00' in stdin_text or len(stdin_text) > 16000):
            raise ValueError('Invalid input.')
        shell = shell or default_shell()
        if not self._valid_shell(shell):
            raise ValueError('Unsupported console shell.')
        if command.strip().lower() in ('cls', 'clear') and not pty and self.mode == 'structured':
            return self.clear()
        want_pty = bool(pty) or self.mode == 'pty'
        if want_pty:
            if not pty_available():
                raise ValueError('Native Windows ConPTY is not available on this system.')
            return self._start_in_pty(command, shell, cwd, quiet=quiet, stdin_text=stdin_text)
        old = None
        with self.lock:
            if self.running:
                raise ValueError('A command is already running. Stop it first.')
            if self._sandbox_thread is not None and self._sandbox_thread.is_alive():
                raise ValueError('The previous Sandbox command is still stopping. Wait a moment and try again.')
            stale = self.proc is None or self.proc.poll() is not None or self.reader is None or self.shell != shell
            if stale and (self.proc is not None or self._pty is not None or self.reader is not None):
                old = self._drop_session()
        if old:
            self._kill(*old)
        with self.lock:
            if self.running:
                raise ValueError('A command is already running. Stop it first.')
            if self._sandbox_thread is not None and self._sandbox_thread.is_alive():
                raise ValueError('The previous Sandbox command is still stopping. Wait a moment and try again.')
            if self.proc is None:
                start_cwd = self.workspace if (not quiet and self.workspace and os.path.isdir(self.workspace)) else cwd
                self._start_session(shell, start_cwd, quiet=quiet)
            elif self.shell != shell:
                raise ValueError('Switch shells when the session is idle.')
            run_id = uuid.uuid4().hex
            self.run_id = run_id
            self.sentinel = '__VAL_DONE__' + run_id + '__'
            self.run_output = ''
            self.run_output_truncated = False
            self._agent_read_pos = 0
            self.exit_code = None
            self.duration_ms = None
            self.run_started = time.monotonic()
            self.running = True
            target_cwd = self.workspace or str(cwd)
            if self.workspace is None and cwd is not None:
                self.workspace = target_cwd
            self.commands.append({
                'id': run_id, 'command': command[:500], 'shell': shell, 'cwd': target_cwd,
                'started_at': time.time(), 'running': True, 'exit_code': None, 'duration_ms': None,
            })
            if len(self.commands) > MAX_COMMAND_LOG:
                self.commands = self.commands[-MAX_COMMAND_LOG:]
            label = 'PS7 ' if shell == 'pwsh' else 'PS ' if shell == 'powershell' else 'CMD '
            # Keep the prompt line in visual output only so run_text stays pure command output for the model.
            self._append('\n\x1b[1;36m' + label + target_cwd + '>\x1b[0m ' + command + '\n', to_run=False)
            self._bump()
            try:
                if shell in ('powershell', 'pwsh'):
                    # Dot-source a UTF-8-BOM temp .ps1 on a single stdin line so:
                    # 1) local variables ($x = 1), $env:..., functions and cd persist in session scope,
                    # 2) `exit N` exits only the .ps1 script with code N instead of killing pwsh/powershell,
                    # 3) stdin stays free for Read-Host or child interactive readers,
                    # 4) ParseException, throw, Write-Error and native exit codes match stateless shell_run.
                    self._cleanup_temp_cmd()
                    fd, tmp_path = tempfile.mkstemp(prefix='val-con-', suffix='.ps1')
                    ps_body = (
                        command.replace('\r\n', '\n').rstrip('\n')
                        + '\nif (-not $?) { if ($LASTEXITCODE) { exit $LASTEXITCODE }; exit 1 }\n'
                    )
                    with os.fdopen(fd, 'w', encoding='utf-8-sig', newline='\r\n') as tmp_file:
                        tmp_file.write(ps_body)
                    self._temp_cmd = tmp_path
                    tail = ('Write-Output (' + _ps_quote(self.sentinel)
                            + " + '|' + [string]$__val_ok + '|' + [string]$__val_code + '|' + (Get-Location).Path)")
                    script = (
                        "$global:LASTEXITCODE=$null; $__val_ok=$true; $__val_caught=$false; "
                        f"try {{ . {_ps_quote(tmp_path)}; if (-not $?) {{ $__val_ok=$false }} }} "
                        "catch { if ($_.InvocationInfo -and $_.InvocationInfo.ScriptName -like '*val-con-*') "
                        "{ Write-Output ($_.Exception.Message + [Environment]::NewLine + $_.InvocationInfo.PositionMessage) } "
                        "else { Write-Output ($_.ToString()) }; $__val_ok=$false; $__val_caught=$true }; "
                        # A caught exception exits 1 like the stateless wrapper, never the stale native $LASTEXITCODE.
                        "$__val_code = if ($__val_caught) { 1 } elseif (-not $__val_ok) { if ($LASTEXITCODE) { $LASTEXITCODE } else { 1 } } else { 0 }; "
                        + tail + '\n'
                    )
                    self.proc.stdin.write(script.encode('utf8'))
                else:
                    # Run via a temp .cmd file on a single @-silenced stdin line so:
                    # 1) stdin stays empty while the command runs (no child steals the sentinel or reads "echo"),
                    # 2) even `echo on` inside the script cannot echo the sentinel or pollute later commands,
                    # 3) cd, set and exit /b keep working in the same persistent cmd.exe process.
                    from shell_hygiene import _batch_for_variables
                    self._cleanup_temp_cmd()
                    fd, tmp_path = tempfile.mkstemp(prefix='val-con-', suffix='.cmd')
                    body = _batch_for_variables(command.replace('\r\n', '\n')).strip('\n').replace('\n', '\r\n') + '\r\n'
                    with os.fdopen(fd, 'w', encoding='utf-8', newline='') as tmp_file:
                        tmp_file.write(body)
                    self._temp_cmd = tmp_path
                    script = '@ver>nul & @call "' + tmp_path + '" & @echo off & @echo ' + self.sentinel + '^|!errorlevel!^|!CD!\n'
                    self.proc.stdin.write(script.encode('utf8'))
                if stdin_text is not None:
                    import shell_hygiene
                    feed = shell_hygiene.format_stdin(stdin_text, shell)
                    self.proc.stdin.write(feed.encode('utf8'))
                    self._append(feed.replace('\r\n', '\n'), to_run=False)
                self.proc.stdin.flush()
            except OSError:
                self._cleanup_temp_cmd()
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

    def _finish_pty_command(self, code):
        self._pty_busy = False
        self.running = False
        self.exit_code = code
        if self._screen is not None:
            try:
                self._pty_prompt_line = ''.join(self._screen.grid[self._screen.row]).strip()
            except (IndexError, AttributeError):
                pass
        if self.run_started is not None:
            self.duration_ms = int(round((time.monotonic() - self.run_started) * 1000))
        self._record_command_finish(self.exit_code, self.duration_ms)

    def _looks_like_lost_pty_prompt(self):
        """A command replaced the prompt and lost our OSC 133;D marker.

        Then prompt_count never advances and _pty_busy would stay true forever after the very
        next command. Recognise the visible prompt on the brand-new screen line so `start`
        can still be used; normal prompts keep using the exact OSC signal.
        """
        screen = self._screen
        if (screen is None or getattr(screen, '_alt_state', None) is not None
                or screen.total_line_count() <= self._pty_start_line):
            return False
        # The shell prompt leaves the cursor on the prompt line itself. A command that merely
        # printed a prompt-shaped line (then went quiet, e.g. ping >nul) has moved the cursor to
        # a new line and must not be mistaken for an idle prompt.
        last = ''.join(screen.grid[screen.row]).strip()
        if not last or len(last) > 300:
            return False
        if self._pty_prompt_line and last == self._pty_prompt_line:
            return True
        if self._command_may_change_prompt(self._pty_last_cmd):
            # Require a brief output lull so an echoing/wrapped prompt-setter command (or active
            # output right after it) is not settled before the shell prints its new prompt.
            if self._last_output_at and (time.monotonic() - self._last_output_at) < 0.25:
                return False
            return True
        if self.shell == 'cmd':
            return bool(re.match(r'^(?:[A-Za-z]:\\|\\\\)[^\n]*>$', last))
        return bool(re.match(r'^PS(?:\s.*)?>$', last))

    @staticmethod
    def _first_invocation_token(text):
        m = re.match(r'^(?:"([^"]+)"|\'([^\']+)\'|(\S+))', str(text).lstrip())
        return next((g for g in m.groups() if g), '') if m else ''

    def _script_may_change_prompt(self, target, depth):
        if depth > 2:
            return False
        path = str(target or '').strip().strip('"\'')
        if not path or any(ch in path for ch in '\r\n\x00'):
            return False
        original = path
        if not os.path.isabs(path):
            if not self.workspace:
                return False
            path = os.path.normpath(os.path.join(str(self.workspace), path))
        candidates = [path]
        if not os.path.splitext(path)[1]:
            exts = ('.cmd', '.bat') if self.shell == 'cmd' else ('.ps1',)
            candidates.extend(path + ext for ext in exts)
        found = shutil.which(original)
        if found:
            candidates.append(found)
        path = next((candidate for candidate in candidates if os.path.isfile(candidate)), '')
        if not path:
            return False
        if self.shell == 'cmd' and path.lower().endswith(('.cmd', '.bat')):
            pass
        elif self.shell != 'cmd' and path.lower().endswith('.ps1'):
            pass
        else:
            return False
        try:
            if os.path.getsize(path) > 256000:
                return False
            with open(path, 'rb') as handle:
                data = handle.read(256000)
            if data.startswith((b'\xff\xfe', b'\xfe\xff')):
                content = data.decode('utf-16', errors='replace')
            else:
                content = data.decode('utf-8-sig', errors='replace')
        except OSError:
            return False
        return self._command_may_change_prompt(content, depth + 1)

    def _command_may_change_prompt(self, command, _depth=0):
        text = str(command or '')
        for statement in self._top_level_command_statements(text):
            statement = statement.strip()
            if self.shell == 'cmd':
                statement = statement.lstrip('@').strip()
                if (re.match(r'(?i)^prompt(?:\s|$)', statement)
                        or re.match(r'(?i)^set\s+(?:/a\s+)?\"?PROMPT=', statement)):
                    return True
                call_target = re.sub(r'(?i)^call\s+', '', statement).strip()
                token = self._first_invocation_token(call_target)
                if (token and (re.match(r'(?i)^call\s+', statement)
                               or token.lower().endswith(('.cmd', '.bat')))
                        and self._script_may_change_prompt(token, _depth)):
                    return True
            elif (re.match(r'(?i)^function\s+(?:global:)?prompt\b', statement)
                  or re.match(r'(?i)^\$function:prompt\s*=', statement)
                  or re.match(r'(?i)^(?:set|new)-item\b[^\n]*function:[\"]?prompt\b', statement)
                  or re.match(r'(?i)^set-content\b[^\n]*function:[\"]?prompt\b', statement)):
                return True
            elif statement.startswith('&') or re.match(r'^\.\s', statement):
                token = self._first_invocation_token(statement[1:])
                if token and self._script_may_change_prompt(token, _depth):
                    return True
            else:
                token = self._first_invocation_token(statement)
                if (token.lower().endswith('.ps1')
                        and self._script_may_change_prompt(token, _depth)):
                    return True
        return False

    def _top_level_command_statements(self, text):
        """Split at unquoted command separators so a quoted mention is not a prompt setter."""
        pieces, buf, quote = [], [], ''
        i = 0
        while i < len(text):
            ch = text[i]
            if quote:
                buf.append(ch)
                if ch == '`' and quote == '"' and i + 1 < len(text):
                    buf.append(text[i + 1])
                    i += 2
                    continue
                if ch == quote:
                    if i + 1 < len(text) and text[i + 1] == quote:
                        buf.append(text[i + 1])
                        i += 2
                        continue
                    quote = ''
                i += 1
                continue
            if ch == '"' or (ch == "'" and self.shell != 'cmd'):
                quote = ch
                buf.append(ch)
            elif (self.shell == 'cmd' and ch in '&|()\n') or (self.shell != 'cmd' and ch in ';\n'):
                pieces.append(''.join(buf))
                buf = []
            else:
                buf.append(ch)
            i += 1
        pieces.append(''.join(buf))
        return pieces

    def _start_in_pty(self, command, shell, cwd, quiet=False, stdin_text=None):
        old = None
        need_start = False
        with self.lock:
            if self.mode != 'pty':
                if self.running:
                    raise ValueError('Stop the running command before switching to PTY mode.')
                if self.proc is not None or self.reader is not None:
                    old = self._drop_session()
                self.mode = 'pty'
            if self._pty is None or self._pty.poll() is not None or self.shell != shell:
                if self._pty is not None or self.reader is not None:
                    old = self._drop_session()
                need_start = True
        if old:
            self._kill(*old)
        if need_start:
            with self.lock:
                start_cwd = self.workspace if (not quiet and self.workspace and os.path.isdir(self.workspace)) else cwd
                self._start_pty_session(shell, start_cwd, quiet=quiet)
            # Wait until the initial OSC 133;D prompt arrives (fast & deterministic, no arbitrary sleep).
            settle = time.monotonic() + (4.0 if shell in ('powershell', 'pwsh') else 2.5)
            with self.lock:
                while time.monotonic() < settle:
                    if self._screen is not None and self._screen.prompt_count >= 1:
                        break
                    remaining = settle - time.monotonic()
                    if remaining <= 0:
                        break
                    self._cond.wait(timeout=min(0.1, remaining))
        with self.lock:
            if self._pty is None or self._pty.poll() is not None:
                raise ValueError('The ConPTY session closed unexpectedly.')
            if self._pty_busy:
                if not self._looks_like_lost_pty_prompt():
                    raise ValueError('A command is already running. Stop it first.')
                # The user/agent command replaced the prompt and with it our OSC 133;D marker:
                # the visible shell prompt means the previous command is really over.
                self._finish_pty_command(None)
            run_id = uuid.uuid4().hex
            self.run_id = run_id
            self.run_output = ''
            self.run_output_truncated = False
            self._pty_start_prompt = self._screen.prompt_count if self._screen is not None else 0
            self._pty_start_line = self._screen.total_line_count() if self._screen is not None else 0
            self._pty_read_pos = self._pty_start_line
            self._pty_last_cmd = command
            self._pty_busy = True
            self.running = True
            self.exit_code = None
            self.run_started = time.monotonic()
            self.duration_ms = None
            self.commands.append({
                'id': run_id, 'command': command[:500], 'shell': shell, 'cwd': self.workspace or str(cwd),
                'started_at': time.time(), 'running': True, 'exit_code': None, 'duration_ms': None,
            })
            if len(self.commands) > MAX_COMMAND_LOG:
                self.commands = self.commands[-MAX_COMMAND_LOG:]
            lines = command.replace('\r\n', '\n').split('\n')
            payload = '\r'.join(lines) + '\r'
            if stdin_text is not None:
                in_clean = stdin_text.replace('\r\n', '\r').replace('\n', '\r')
                payload += in_clean if in_clean.endswith('\r') else in_clean + '\r'
            try:
                self._pty.write(payload.encode('utf-8'))
            except OSError:
                self._finish_pty_command(None)
                raise ValueError('Could not write command to ConPTY session.')
            self._bump()
            return self.snapshot()

    def interrupt(self, wait_seconds=1.5):
        """Try to terminate only the running command's child processes so cwd/env stay alive.
        In ConPTY mode sends real Ctrl+C (\\x03) without killing the shell.
        Falls back to stop() if a structured shell itself remains blocked (e.g. Start-Sleep cmdlet)."""
        if self.mode == 'pty':
            with self.lock:
                if self._pty is None or self._pty.poll() is not None:
                    snap = self.snapshot()
                    snap['interrupted'] = 'idle'
                    return snap
                try:
                    self._pty.send_ctrl_c()
                except OSError:
                    pass
                self._bump()
                snap = self.snapshot()
                snap['interrupted'] = 'kept'
                return snap
        with self.lock:
            sandbox_running = (self.proc is None and self._sandbox_thread is not None
                               and self._sandbox_thread.is_alive())
        if sandbox_running:
            snap = self.stop()
            if snap.get('stopped'):
                snap['interrupted'] = 'stopped'
            else:
                snap['interrupted'] = 'stop_pending'
                snap['note'] = ('Cancellation was requested, but the Sandbox worker is still stopping. '
                                'Wait before starting another command.')
            return snap
        with self.lock:
            process = self.proc
            run_id = self.run_id
            if not self.running or process is None or process.poll() is not None:
                snap = self.snapshot()
                snap['interrupted'] = 'idle'
                return snap
            root_pid = process.pid
        killed_children = 0
        try:
            import psutil
            parent = psutil.Process(root_pid)
            children = parent.children(recursive=True)
            # cmd/PowerShell own a conhost child that keeps their console usable. Killing it as
            # part of "kill the child command" left builtins working but any later external
            # command dying with STATUS_DLL_INIT_FAILED (0xC0000142).
            console_hosts = {'conhost.exe', 'openconsole.exe', 'windowsterminal.exe'}
            targets = []
            for child in children:
                try:
                    if child.name().lower() in console_hosts:
                        continue
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
                targets.append(child)
            children = targets
            for child in reversed(children):
                try:
                    child.terminate()
                    killed_children += 1
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            if children:
                _, alive = psutil.wait_procs(children, timeout=0.6)
                for child in alive:
                    try:
                        child.kill()
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
        except Exception:
            killed_children = 0
        if killed_children > 0:
            deadline = time.monotonic() + max(0.2, float(wait_seconds))
            with self.lock:
                while self.running and self.run_id == run_id:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._cond.wait(timeout=remaining)
                if not self.running:
                    self._append('\n\x1b[33m[command interrupted; session kept]\x1b[0m\n', to_run=False)
                    self._bump()
                    snap = self.snapshot()
                    snap['interrupted'] = 'kept'
                    return snap
        snap = self.stop()
        snap['interrupted'] = 'stopped'
        return snap

    def stop(self):
        sandbox_thread = None
        with self.lock:
            if self.mode == 'pty':
                if self._pty is None or self._pty.poll() is not None:
                    snap = self.snapshot()
                    snap['stopped'] = False
                    return snap
                old = self._drop_session(mark=True)
            else:
                sandbox_alive = (self.proc is None and self._sandbox_thread is not None
                                 and self._sandbox_thread.is_alive())
                if not self.running and not sandbox_alive:
                    snap = self.snapshot()
                    snap['stopped'] = False
                    return snap
                if sandbox_alive:
                    sandbox_thread = self._sandbox_thread
                old = self._drop_session(mark=True)
        self._kill(*old)
        if sandbox_thread is not None and sandbox_thread is not threading.current_thread():
            sandbox_thread.join(timeout=5)
        snap = self.snapshot()
        snap['stopped'] = not (sandbox_thread is not None and sandbox_thread.is_alive())
        return snap

    def clear(self):
        with self.lock:
            if self.mode == 'structured' and self.running:
                raise ValueError('Stop the command before clearing its output.')
            self.output = ''
            self.run_output = ''
            self.run_output_truncated = False
            self.offset = 0
            self._agent_read_pos = 0
            self._pty_read_pos = 0
            if self._screen is not None:
                self._screen.clear()
            if self.mode == 'structured':
                self.run_id = None
                self.exit_code = None
                self.duration_ms = None
            self._bump()
            return self.snapshot()

    def run_sandboxed(self, command, shell, cwd, timeout=60):
        """Run one isolated command in Sandbox mode via the verified Microsoft MXC container.

        Always stateless per command, confined strictly to `cwd`, no network, no host shell process,
        no ConPTY. Updates the tab asynchronously so the UI remains responsive.
        """
        if not isinstance(command, str) or not command.strip() or '\x00' in command or len(command) > 16000:
            raise ValueError('Enter a command (maximum 16000 characters).')
        sh = str(shell or 'cmd').strip().lower()
        if sh == 'pwsh':
            sh = 'powershell'
        if sh not in ('cmd', 'powershell'):
            raise ValueError('In Sandbox mode, shell must be cmd or powershell.')
        if command.strip().lower() in ('cls', 'clear'):
            return self.clear()
        with self.lock:
            if self.running:
                raise ValueError('A command is already running. Stop it first.')
            if self._sandbox_thread is not None and self._sandbox_thread.is_alive():
                raise ValueError('The previous Sandbox command is still stopping. Wait a moment and try again.')
            run_id = uuid.uuid4().hex
            cancel_event = threading.Event()
            self._sandbox_cancel = cancel_event
            self.mode = 'structured'
            self.shell = sh
            self.workspace = str(cwd)
            self.run_id = run_id
            self.run_output = ''
            self.run_output_truncated = False
            self._agent_read_pos = 0
            self.exit_code = None
            self.duration_ms = None
            self.run_started = time.monotonic()
            self.running = True
            run_session = self.session_id
            self.commands.append({
                'id': run_id, 'command': command[:500], 'shell': sh, 'cwd': str(cwd),
                'started_at': time.time(), 'running': True, 'exit_code': None, 'duration_ms': None,
            })
            if len(self.commands) > MAX_COMMAND_LOG:
                self.commands = self.commands[-MAX_COMMAND_LOG:]
            label = 'SANDBOX PS ' if sh == 'powershell' else 'SANDBOX CMD '
            self._append('\n\x1b[1;33m' + label + str(cwd) + '>\x1b[0m ' + command + '\n', to_run=False)
            self._bump()

        def _worker():
            import sandbox_exec
            code = 0
            text = ''
            try:
                raw = sandbox_exec.run(cwd, command, sh, timeout=max(5, min(int(timeout or 60), 300)),
                                       cancel_event=cancel_event)
                text = raw.split('\n[stdout]\n', 1)[1] if '\n[stdout]\n' in raw else raw
                if text.strip() == '(empty)':
                    text = ''
            except (RuntimeError, TimeoutError, ValueError, OSError) as err:
                msg = str(err)
                m = re.match(r'^exit=(-?\d+)', msg)
                code = int(m.group(1)) if m else 1
                text = msg.split('\n[stdout]\n', 1)[1] if '\n[stdout]\n' in msg else msg
            with self.lock:
                if self.run_id == run_id and self.session_id == run_session:
                    if text:
                        self._append(text + ('\n' if not text.endswith('\n') else ''))
                    self.exit_code = code
                    self.running = False
                    if self.run_started is not None:
                        self.duration_ms = int(round((time.monotonic() - self.run_started) * 1000))
                    self._record_command_finish(self.exit_code, self.duration_ms)
                    self._bump()

        th = threading.Thread(target=_worker, daemon=True)
        self._sandbox_thread = th
        th.start()
        deadline = time.monotonic() + 0.16
        with self.lock:
            while self.running and self.run_id == run_id:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(timeout=remaining)
            return self.snapshot()

    def complete(self, line, fallback_cwd=None, confine_root=None):
        """Return smart completions (paths, directories for cd, env vars, commands/cmdlets) for `line`.
        When `confine_root` is set (Sandbox mode), strictly refuses paths outside that folder and
        skips host environment variables and host PATH scanning."""
        text = str(line or '')
        with self.lock:
            base_cwd = str(confine_root) if confine_root else (self.workspace or (str(fallback_cwd) if fallback_cwd else os.getcwd()))
            shell = self.shell or default_shell()
        # Split out the last token (respecting an opening quote if present).
        m = re.search(r'(?:^|\s)("?)([^\s"]*)$', text)
        if not m:
            return {'prefix': text, 'matches': []}
        quote, token = m.group(1), m.group(2)
        start = m.start(1)
        prefix = text[:start]

        # 1) PowerShell $env:NAME or CMD %NAME completion (Full-PC only)
        if not confine_root:
            if token.lower().startswith('$env:') and shell in ('powershell', 'pwsh'):
                needle = token[5:].lower()
                env_matches = [
                    '$env:' + k for k in sorted(os.environ.keys(), key=str.lower)
                    if not needle or k.lower().startswith(needle)
                ][:40]
                return {'prefix': prefix, 'matches': env_matches}
            if token.startswith('%') and not token.endswith('%') and shell == 'cmd':
                needle = token[1:].lower()
                env_matches = [
                    '%' + k + '%' for k in sorted(os.environ.keys(), key=str.lower)
                    if not needle or k.lower().startswith(needle)
                ][:40]
                return {'prefix': prefix, 'matches': env_matches}

        # 2) Determine path completion candidates
        dirs_only = bool(_CD_PREFIX_RE.match(prefix.lstrip()))
        is_first_token = not prefix.strip() and not quote and os.sep not in token and '/' not in token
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
                    parent_dir = head + os.sep
                else:
                    parent_dir = head if os.path.isabs(head) else os.path.join(base_cwd, head)
            else:
                parent_dir = base_cwd
                needle = norm
                dir_prefix = ''
        if confine_root:
            try:
                root_norm = os.path.normcase(os.path.realpath(str(confine_root)))
                cand_norm = os.path.normcase(os.path.realpath(parent_dir))
                if os.path.commonpath([root_norm, cand_norm]) != root_norm:
                    return {'prefix': prefix, 'matches': []}
            except (OSError, ValueError):
                return {'prefix': prefix, 'matches': []}
        matches = []
        seen = set()
        low = needle.lower()
        try:
            for entry in sorted(os.scandir(parent_dir), key=lambda e: (not e.is_dir(), e.name.lower())):
                if confine_root and entry.is_symlink():
                    continue
                if dirs_only and not entry.is_dir():
                    continue
                if low and not entry.name.lower().startswith(low):
                    continue
                cand = dir_prefix + entry.name + (os.sep if entry.is_dir() else '')
                if ' ' in cand or quote:
                    cand = '"' + cand + '"'
                if cand.lower() not in seen:
                    seen.add(cand.lower())
                    matches.append(cand)
                if len(matches) >= 40:
                    break
        except OSError:
            pass

        # 3) For first command token (no path separator), also suggest PowerShell cmdlets & PATH executables (Full-PC only).
        if not confine_root and is_first_token and len(low) >= 2 and len(matches) < 40:
            if shell in ('powershell', 'pwsh'):
                for cmdlet in _PS_COMMON_CMDLETS:
                    if cmdlet.lower().startswith(low) and cmdlet.lower() not in seen:
                        seen.add(cmdlet.lower())
                        matches.append(cmdlet)
                        if len(matches) >= 40:
                            break
            if len(matches) < 40:
                for exe in _path_executables():
                    if exe.lower().startswith(low) and exe.lower() not in seen:
                        seen.add(exe.lower())
                        matches.append(exe)
                        if len(matches) >= 40:
                            break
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
        self._agent_tab_ids = {}
        self._agent_tab_ids_by_owner = {}
        self._agent_tab_id_by_owner = {}
        self._agent_owned = set()

    @staticmethod
    def _agent_shell_key(shell, pty=False):
        base = 'cmd' if str(shell or '').strip().lower() == 'cmd' else 'ps'
        return f'{base}_pty' if pty else base

    def _remember_agent_tab(self, owner, tab, key=None):
        """Record an agent tab as the owner's (or legacy) default; caller holds self.lock."""
        tid = tab.tab_id
        self._agent_owned.add(tid)
        if owner:
            # If this tab previously belonged to another conversation, detach it from that owner.
            for other, mapping in list(self._agent_tab_ids_by_owner.items()):
                if other == owner:
                    continue
                cleaned = {k: v for k, v in mapping.items() if v != tid}
                if len(cleaned) != len(mapping):
                    if cleaned:
                        self._agent_tab_ids_by_owner[other] = cleaned
                    else:
                        self._agent_tab_ids_by_owner.pop(other, None)
                    if self._agent_tab_id_by_owner.get(other) == tid:
                        if cleaned:
                            self._agent_tab_id_by_owner[other] = next(reversed(cleaned.values()))
                        else:
                            self._agent_tab_id_by_owner.pop(other, None)
                elif self._agent_tab_id_by_owner.get(other) == tid:
                    self._agent_tab_id_by_owner.pop(other, None)
            if key:
                self._agent_tab_ids_by_owner.setdefault(owner, {})[key] = tid
            self._agent_tab_id_by_owner[owner] = tid
        else:
            if key:
                self._agent_tab_ids[key] = tid
            self._agent_tab_id = tid

    def _notify(self):
        with self.lock:
            self.seq += 1
            self._cond.notify_all()

    def wait_change(self, since_seq, timeout=1.0):
        with self.lock:
            if self.seq == since_seq:
                self._cond.wait(timeout=timeout)
            return self.seq

    def _get(self, tab_id=None, prefer_agent=False, shell_name=None, pty=False, owner_id=None):
        with self.lock:
            tid = str(tab_id or '').strip()
            owner = str(owner_id).strip() if owner_id is not None else ''
            if not tid:
                if prefer_agent:
                    if owner:
                        if shell_name:
                            sh_tab = self._agent_tab_ids_by_owner.get(owner, {}).get(
                                self._agent_shell_key(shell_name, pty=pty))
                            if sh_tab and sh_tab in self.tabs:
                                tid = sh_tab
                        if not tid:
                            own_tab = self._agent_tab_id_by_owner.get(owner)
                            if own_tab and own_tab in self.tabs:
                                tid = own_tab
                    else:
                        if shell_name:
                            sh_tab = self._agent_tab_ids.get(self._agent_shell_key(shell_name, pty=pty))
                            if sh_tab and sh_tab in self.tabs:
                                tid = sh_tab
                        if not tid and self._agent_tab_id and self._agent_tab_id in self.tabs:
                            tid = self._agent_tab_id
                if not tid:
                    active = self.tabs.get(self.active_id)
                    if owner and active is not None and active.tab_id in self._agent_owned:
                        raise ValueError('This conversation has no console tab yet; the active tab belongs '
                                         'to another conversation. Start a command with action="run", or '
                                         'open a new tab with tab_id="new".')
                    tid = self.active_id
            if str(tab_id or '').strip() and tid not in self.tabs:
                # An explicit target must never silently fall back to the active tab: a typo (or a
                # tab closed in the meantime) would otherwise read or type into a different shell.
                raise ValueError(f'Console tab {tid!r} does not exist. Use tab_id="new" to open a dedicated '
                                 'tab, or action="tabs" to list the existing tabs.')
            tab = self.tabs.get(tid) or self.tabs.get(self.active_id) or next(iter(self.tabs.values()))
            return tab

    def _agent_running(self):
        with self.lock:
            ids = set(self._agent_owned) | set(self._agent_tab_ids.values())
            if self._agent_tab_id:
                ids.add(self._agent_tab_id)
            tabs = [self.tabs[tid] for tid in ids if tid in self.tabs]
        return any(t.running for t in tabs)

    def list_tabs(self):
        with self.lock:
            ordered = [(tid, self.tabs.get(tid)) for tid in self.order]
            agent_ids = set(self._agent_owned) | set(self._agent_tab_ids.values())
            if self._agent_tab_id:
                agent_ids.add(self._agent_tab_id)
        out = []
        for tid, c in ordered:
            if not c:
                continue
            snap = c.snapshot()
            out.append({
                'id': tid,
                'title': snap['title'] or tid,
                'shell': snap['shell'],
                'mode': snap['mode'],
                'running': snap['running'],
                'exit_code': snap['exit_code'],
                'duration_ms': snap['duration_ms'],
                'cwd': snap['cwd'],
                'is_agent': tid in agent_ids,
            })
        return out

    def snapshot(self, tab_id=None, ui=False, shell_name=None, full=False, pty=False, access_mode='full_pc',
                 owner_id=None):
        tab = self._get(tab_id, prefer_agent=not ui and not tab_id, shell_name=shell_name, pty=pty,
                        owner_id=owner_id)
        data = tab.snapshot(full=full)
        tabs = self.list_tabs()
        is_sb = str(access_mode or 'full_pc') != 'full_pc'
        with self.lock:
            data['active_tab'] = self.active_id
            data['tabs'] = tabs
            data['access_mode'] = 'sandbox' if is_sb else 'full_pc'
            data['available_shells'] = ['cmd', 'powershell'] if is_sb else available_shells()
            data['pty_available'] = False if is_sb else pty_available()
            data['agent_running'] = self._agent_running()
            data['hub_seq'] = self.seq
        return data

    def snapshot_delta(self, tab_id=None, since_total=None, since_session=None, ui=True, access_mode='full_pc',
                       owner_id=None):
        tab = self._get(tab_id, prefer_agent=not ui and not tab_id, owner_id=owner_id)
        data = tab.snapshot_delta(since_total, since_session)
        tabs = self.list_tabs()
        is_sb = str(access_mode or 'full_pc') != 'full_pc'
        with self.lock:
            data['active_tab'] = self.active_id
            data['tabs'] = tabs
            data['access_mode'] = 'sandbox' if is_sb else 'full_pc'
            data['available_shells'] = ['cmd', 'powershell'] if is_sb else available_shells()
            data['pty_available'] = False if is_sb else pty_available()
            data['agent_running'] = self._agent_running()
            data['hub_seq'] = self.seq
        return data

    def lockdown_for_sandbox(self):
        """Immediately terminate all live Full-PC shell/ConPTY sessions and clear carried-over state
        when switching down from Full-PC to Sandbox mode."""
        with self.lock:
            old_tabs = list(self.tabs.values())
            fresh = Console('t1', 'Terminal 1', mode='structured')
            fresh.shell = 'cmd'
            fresh.on_change = self._notify
            self.tabs = {'t1': fresh}
            self.order = ['t1']
            self.active_id = 't1'
            self._counter = 1
            self._agent_tab_id = None
            self._agent_tab_ids = {}
            self._agent_tab_ids_by_owner = {}
            self._agent_tab_id_by_owner = {}
            self._agent_owned = set()
            self._notify()
        for t in old_tabs:
            try:
                t.close()
            except Exception:
                pass
        return self.snapshot('t1', ui=True, access_mode='sandbox')

    def run_sandboxed(self, command, shell, cwd, tab_id=None, timeout=60):
        tab = self._get(tab_id)
        tab.run_sandboxed(command, shell, cwd, timeout=timeout)
        return self.snapshot(tab.tab_id, ui=True, access_mode='sandbox')

    def new_tab(self, shell=None, cwd=None, title=None, mode='structured', cols=120, rows=32, agent=False,
                owner_id=None):
        shell = shell or default_shell()
        owner = str(owner_id).strip() if owner_id is not None else ''
        if mode == 'pty' and not pty_available():
            raise ValueError('Native Windows ConPTY is not available on this system.')
        with self.lock:
            if len(self.order) >= MAX_TABS:
                raise ValueError(f'Maximum {MAX_TABS} console tabs.')
            self._counter += 1
            tid = f't{self._counter}'
            default_title = f'PTY {self._counter}' if mode == 'pty' else f'Terminal {self._counter}'
            if agent and not title:
                default_title = f'Agent PTY {self._counter}' if mode == 'pty' else f'Agent {self._counter}'
            tab = Console(tid, str(title or '').strip()[:40] or default_title, mode=mode, cols=cols, rows=rows)
            tab.on_change = self._notify
            if shell in available_shells():
                tab.shell = shell
            if cwd:
                tab.workspace = str(cwd)
            self.tabs[tid] = tab
            self.order.append(tid)
            if agent:
                if owner:
                    self._remember_agent_tab(owner, tab, self._agent_shell_key(shell, pty=(mode == 'pty')))
                    if cwd:
                        ws = self._norm_ws(cwd)
                        if ws:
                            tab.owner_workspace = ws + '|' + owner
                else:
                    self._agent_owned.add(tid)
                    self._agent_tab_id = tid
            else:
                self.active_id = tid
            self._notify()
        return self.snapshot(tid)

    def select_tab(self, tab_id):
        with self.lock:
            tid = str(tab_id or '').strip()
            if tid not in self.tabs:
                raise ValueError('That console tab does not exist.')
            self.active_id = tid
            self._notify()
        return self.snapshot(tid)

    def rename_tab(self, tab_id, title):
        name = str(title or '').strip()[:40]
        if not name:
            raise ValueError('Enter a name for the tab.')
        with self.lock:
            tid = str(tab_id or '').strip() or self.active_id
            tab = self.tabs.get(tid)
            if not tab:
                raise ValueError('That console tab does not exist.')
        with tab.lock:
            tab.title = name
        self._notify()
        return self.snapshot(tid)

    def close_tab(self, tab_id):
        with self.lock:
            tid = str(tab_id or '').strip() or self.active_id
            if len(self.order) <= 1:
                raise ValueError('At least one console tab must remain open.')
            tab = self.tabs.pop(tid, None)
            if not tab:
                raise ValueError('That console tab does not exist.')
            self.order = [x for x in self.order if x != tid]
            if self.active_id == tid:
                self.active_id = self.order[-1]
            self._agent_owned.discard(tid)
            self._agent_tab_ids = {k: v for k, v in self._agent_tab_ids.items() if v != tid}
            for owner, mapping in list(self._agent_tab_ids_by_owner.items()):
                cleaned = {k: v for k, v in mapping.items() if v != tid}
                if cleaned:
                    self._agent_tab_ids_by_owner[owner] = cleaned
                else:
                    self._agent_tab_ids_by_owner.pop(owner, None)
                if self._agent_tab_id_by_owner.get(owner) == tid:
                    if cleaned:
                        self._agent_tab_id_by_owner[owner] = next(reversed(cleaned.values()))
                    else:
                        self._agent_tab_id_by_owner.pop(owner, None)
            if self._agent_tab_id == tid:
                self._agent_tab_id = next(iter(self._agent_tab_ids.values()), None)
            self._notify()
        tab.close()
        return self.snapshot(self.active_id)

    def warm(self, shell, cwd, tab_id=None, mode=None):
        tab = self._get(tab_id)
        tab.warm(shell, cwd, mode=mode)
        return self.snapshot(tab.tab_id)

    def resize(self, cols, rows, tab_id=None):
        tab = self._get(tab_id)
        tab.resize(cols, rows)
        return self.snapshot(tab.tab_id)

    @staticmethod
    def _norm_ws(cwd):
        return os.path.normcase(os.path.abspath(str(cwd))) if cwd else None

    def _reset_tab_for_workspace(self, tab, new_ws, new_cwd):
        """Reset an agent tab cleanly when switching to a different conversation/workspace so
        zero cwd, env vars, local variables, or previous chat output carry over."""
        if tab.running:
            raise ValueError('The shared console is running a command for another conversation. '
                             'Wait for it to finish or stop it, or open a new tab with tab_id="new".')
        with tab.lock:
            old = tab._drop_session(mark=False)
            tab.output = ''
            tab.run_output = ''
            tab.offset = 0
            tab.run_id = None
            tab.exit_code = None
            tab.duration_ms = None
            tab.commands = []
            tab._agent_read_pos = 0
            tab._pty_read_pos = 0
            tab._pty_busy = False
            tab._pty_bytes = 0
            if tab._screen is not None:
                tab._screen.clear()
            tab.workspace = str(new_cwd) if new_cwd else None
            tab.owner_workspace = new_ws
        tab._kill(*old)

    def start(self, command, shell, cwd, tab_id=None, agent=False, stdin_text=None, pty=False, workspace_root=None,
              owner_id=None):
        owner = str(owner_id).strip() if owner_id is not None else ''
        ws_key = self._norm_ws(workspace_root) if workspace_root else None
        if ws_key and owner:
            # Two chats can share one project folder; the conversation id keeps their shell state apart.
            ws_key += '|' + owner
        if agent and str(tab_id or '').strip().lower() == 'new':
            created = self.new_tab(shell, cwd, title=None, mode='pty' if pty else 'structured',
                                   cols=160 if pty else 120, rows=36 if pty else 32, agent=True,
                                   owner_id=owner or None)
            tab_id = created['tab_id']
        if agent and not tab_id:
            target_shell = shell or default_shell()
            key = self._agent_shell_key(target_shell, pty=bool(pty))
            with self.lock:
                self._agent_tab_ids = {k: v for k, v in self._agent_tab_ids.items() if v in self.tabs}
                if owner:
                    owned = self._agent_tab_ids_by_owner.get(owner, {})
                    owned = {k: v for k, v in owned.items() if v in self.tabs}
                    if owned:
                        self._agent_tab_ids_by_owner[owner] = owned
                    else:
                        self._agent_tab_ids_by_owner.pop(owner, None)
                    existing_id = owned.get(key)
                else:
                    existing_id = self._agent_tab_ids.get(key)
                if existing_id is None:
                    active = self.tabs.get(self.active_id)
                    claimed = set(self._agent_tab_ids.values()) | set(self._agent_owned)
                    for mapping in self._agent_tab_ids_by_owner.values():
                        claimed.update(mapping.values())
                    active_busy = bool(active and (active.running or active.output.strip() or active.tab_id in claimed or (bool(pty) and active.mode != 'pty')))
                    if active_busy and len(self.order) < MAX_TABS:
                        self._counter += 1
                        tid = f't{self._counter}'
                        if pty:
                            title = 'Agent (PTY cmd)' if key.startswith('cmd') else 'Agent (PTY PS)'
                        else:
                            title = 'Agent' if not claimed else ('Agent (cmd)' if key == 'cmd' else 'Agent (PS)')
                        tab = Console(tid, title, mode='pty' if pty else 'structured',
                                      cols=160 if pty else 120, rows=36 if pty else 32)
                        tab.on_change = self._notify
                        if cwd:
                            tab.workspace = str(cwd)
                        tab.owner_workspace = ws_key
                        self.tabs[tid] = tab
                        self.order.append(tid)
                        self._notify()
                    elif not active_busy and active is not None:
                        tab = active
                        if pty and tab.mode != 'pty':
                            tab.mode = 'pty'
                            tab.cols, tab.rows = 160, 36
                        tab.owner_workspace = ws_key
                    elif owner:
                        raise ValueError('The shared console reached its %d-tab limit with tabs of other '
                                         'conversations. Close an unused tab or stop it first.' % MAX_TABS)
                    else:
                        tab = self._get(None, prefer_agent=True)
                else:
                    tab = self.tabs[existing_id]
                self._remember_agent_tab(owner, tab, key)
            # Zero cross-conversation carryover: if this agent tab belonged to another conversation/workspace,
            # reset its shell process, env, cwd and output cleanly before running.
            if ws_key and tab.owner_workspace and tab.owner_workspace != ws_key:
                self._reset_tab_for_workspace(tab, ws_key, cwd)
            elif ws_key and not tab.owner_workspace:
                tab.owner_workspace = ws_key
            tab.start(command, shell, cwd, quiet=True, stdin_text=stdin_text, pty=bool(pty))
            return self.snapshot(tab.tab_id)
        if tab_id and str(tab_id).strip() not in self.tabs:
            raise ValueError(f'Console tab {tab_id!r} does not exist. Use tab_id="new" to open a dedicated '
                             'tab, or action="tabs" to list the existing tabs.')
        tab = self._get(tab_id, prefer_agent=bool(agent) and not tab_id, owner_id=owner)
        if agent:
            if ws_key and tab.owner_workspace and tab.owner_workspace != ws_key:
                self._reset_tab_for_workspace(tab, ws_key, cwd)
            elif ws_key and not tab.owner_workspace:
                tab.owner_workspace = ws_key
            with self.lock:
                if owner:
                    tkey = self._agent_shell_key(shell or tab.shell or default_shell(),
                                                 pty=bool(pty) or tab.mode == 'pty')
                    self._remember_agent_tab(owner, tab, tkey)
                else:
                    self._agent_owned.add(tab.tab_id)
                    self._agent_tab_id = tab.tab_id
        tab.start(command, shell, cwd, quiet=bool(agent), stdin_text=stdin_text, pty=bool(pty) or tab.mode == 'pty')
        return self.snapshot(tab.tab_id)

    def interrupt(self, tab_id=None, shell_name=None, owner_id=None):
        tab = self._get(tab_id, prefer_agent=not tab_id, shell_name=shell_name, owner_id=owner_id)
        snap = tab.interrupt()
        tabs = self.list_tabs()
        with self.lock:
            snap['active_tab'] = self.active_id
            snap['tabs'] = tabs
            snap['available_shells'] = available_shells()
            snap['pty_available'] = pty_available()
            snap['agent_running'] = self._agent_running()
            snap['hub_seq'] = self.seq
        return snap

    def send_signal(self, signal_name='ctrl_c', tab_id=None, shell_name=None, owner_id=None):
        tab = self._get(tab_id, prefer_agent=not tab_id, shell_name=shell_name, owner_id=owner_id)
        snap = tab.send_signal(signal_name)
        tabs = self.list_tabs()
        with self.lock:
            snap['active_tab'] = self.active_id
            snap['tabs'] = tabs
            snap['available_shells'] = available_shells()
            snap['pty_available'] = pty_available()
            snap['agent_running'] = self._agent_running()
            snap['hub_seq'] = self.seq
        return snap

    def send_input(self, text, tab_id=None, shell_name=None, raw=False, owner_id=None):
        tab = self._get(tab_id, prefer_agent=not tab_id, shell_name=shell_name, owner_id=owner_id)
        tab.send_input(text, raw=raw)
        return self.snapshot(tab.tab_id)

    def wait_output(self, tab_id=None, shell_name=None, until=None, timeout=15.0, quiet_seconds=2.5, cancel_event=None,
                    wait_for_finish=False, owner_id=None):
        tab = self._get(tab_id, prefer_agent=not tab_id, shell_name=shell_name, owner_id=owner_id)
        matched, quiet_settled = tab.wait_until(
            until=until, timeout=timeout, quiet_seconds=quiet_seconds,
            cancel_event=cancel_event, wait_for_finish=wait_for_finish,
        )
        new_chunk = tab.read_new_output(advance=True)
        snap = self.snapshot(tab.tab_id)
        snap['new_output'] = new_chunk
        snap['until_found'] = bool(matched)
        snap['quiet_settled'] = bool(quiet_settled)
        return snap

    def stop(self, tab_id=None, shell_name=None, owner_id=None):
        tab = self._get(tab_id, prefer_agent=not tab_id, shell_name=shell_name, owner_id=owner_id)
        stop_snap = tab.stop()
        snap = self.snapshot(tab.tab_id)
        snap['stopped'] = bool(stop_snap.get('stopped', False))
        return snap

    def restart(self, shell, cwd, tab_id=None, mode=None):
        tab = self._get(tab_id)
        tab.restart(shell, cwd, mode=mode)
        return self.snapshot(tab.tab_id)

    def set_cwd(self, cwd, tab_id=None, owner_id=None):
        tab = self._get(tab_id, owner_id=owner_id)
        tab.set_cwd(cwd)
        return self.snapshot(tab.tab_id)

    def clear(self, tab_id=None, shell_name=None, owner_id=None):
        tab = self._get(tab_id, prefer_agent=not tab_id, shell_name=shell_name, owner_id=owner_id)
        tab.clear()
        return self.snapshot(tab.tab_id)

    def complete(self, line, fallback_cwd=None, tab_id=None, confine_root=None):
        tab = self._get(tab_id)
        return tab.complete(line, fallback_cwd, confine_root=confine_root)

    def close(self):
        with self.lock:
            tabs = list(self.tabs.values())
        for tab in tabs:
            tab.close()
