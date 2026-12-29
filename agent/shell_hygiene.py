"""What makes a terminal usable by any model, not only by one fine-tuned for a particular harness.

Models trained mostly on Linux transcripts stumble on the same things in a Windows tool: escape codes
and progress bars that fill the context with noise, programs that wait for a keyboard that is not
there, output that only arrives when a process ends, `ls`/`cat`/`grep` that do not exist, a timeout with
no next step. Harness-specific fine-tunes (e.g. LoRA adapters trained to drive one agent's terminal)
mostly teach a model those quirks; here the tool removes them instead:
  * a non-interactive, colourless environment for every command (and unbuffered Python output, so a
    background job shows its progress while it runs);
  * output cleaned the way a person reads a terminal: escape codes removed, carriage-return progress
    collapsed to its final state, trailing padding stripped, long runs of the same line summarised;
  * a short hint after the typical failures, saying what to do instead (never rewriting the command).
Hints and cleaned output are for the model, in English.
"""
import re

# Every variable is a standard opt-out understood by the tools that read it; none changes what a
# successful command does. Not set on purpose: CI (some builds turn warnings into errors under CI),
# PYTHONUTF8 (it changes open()'s default encoding inside the user's scripts) and PAGER (programs
# would try to start `cat`, which Windows does not have; git treats GIT_PAGER=cat as no pager).
QUIET_ENV = {
    'NO_COLOR': '1', 'FORCE_COLOR': '0', 'CLICOLOR': '0', 'PY_COLORS': '0', 'TERM': 'dumb',
    'PYTHONUNBUFFERED': '1', 'PYTHONIOENCODING': 'utf-8',
    'GIT_TERMINAL_PROMPT': '0', 'GCM_INTERACTIVE': 'never', 'GIT_PAGER': 'cat',
    'PIP_NO_INPUT': '1', 'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'PIP_PROGRESS_BAR': 'off',
    'npm_config_progress': 'false', 'npm_config_fund': 'false', 'npm_config_update_notifier': 'false',
    'DOTNET_CLI_TELEMETRY_OPTOUT': '1', 'DOTNET_NOLOGO': '1', 'POWERSHELL_TELEMETRY_OPTOUT': '1',
}

_ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]')
_C0_NOISE = re.compile(r'[\x00-\x07\x0b\x0c\x0e-\x1f\x7f]')
_WIN32_TITLE_NOISE = re.compile(
    r'^.*0xE9.*(?:t[ií]tulo de la ventana de la consola|console window title).*$\n?',
    re.I | re.M,
)


def _apply_backspaces(line):
    if '\x08' not in line:
        return line
    buf = []
    for ch in line:
        if ch == '\x08':
            if buf:
                buf.pop()
        else:
            buf.append(ch)
    return ''.join(buf)


def decode_clixml(text):
    """Windows PowerShell writes some errors (parse errors among them) as CLIXML on stderr: `#< CLIXML <Objs…
    <S S="Error">The token '&amp;&amp;' is not…_x000D__x000A_</S>`. Keep only the readable message."""
    if not text or '#< CLIXML' not in text:
        return text
    import html
    parts = re.findall(r'<S S="Error">(.*?)</S>', text, re.S)
    if not parts:
        return text
    message = re.sub(r'_x([0-9A-Fa-f]{4})_', lambda m: chr(int(m.group(1), 16)), ''.join(parts))
    return html.unescape(message)


def clean(text):
    """Terminal output as it would look on screen, without the bytes that only drive the screen."""
    if not text:
        return text
    text = decode_clixml(text)
    text = _ANSI.sub('', text).replace('\r\n', '\n')
    text = _WIN32_TITLE_NOISE.sub('', text)
    text = _C0_NOISE.sub('', text)
    lines = []
    for line in text.split('\n'):
        if '\r' in line:
            # A progress bar rewrites the same line with \r: keep what it finally showed.
            parts = [part for part in line.split('\r') if part.strip()]
            line = parts[-1] if parts else ''
        if '\x08' in line:
            line = _apply_backspaces(line)
        lines.append(line.rstrip())
    out, i = [], 0
    while i < len(lines):
        j = i
        while j + 1 < len(lines) and lines[j + 1] == lines[i]:
            j += 1
        repeats = j - i + 1
        if repeats > 3 and lines[i].strip():
            out.extend([lines[i], '[previous line repeated %d more times]' % (repeats - 1)])
        else:
            out.extend(lines[i:j + 1])
        i = j + 1
    return '\n'.join(out).strip('\n')


# Linux habits and what does the same on Windows (cmd / PowerShell).
UNIX_EQUIVALENTS = {
    'ls': 'dir (cmd) or Get-ChildItem (PowerShell); or the fs_list tool',
    'cat': 'type FILE (cmd) or Get-Content FILE; or the fs_read tool',
    'grep': 'findstr /n /i "text" FILE (cmd) or Select-String -Pattern "text" (PowerShell); or the fs_search tool',
    'which': 'where NAME (cmd) or Get-Command NAME (PowerShell)',
    'rm': 'del FILE / rmdir /s /q DIR (cmd) or Remove-Item -Recurse (PowerShell)',
    'cp': 'copy (cmd) or Copy-Item (PowerShell)', 'mv': 'move (cmd) or Move-Item (PowerShell)',
    'touch': 'type nul > FILE (cmd) or New-Item FILE (PowerShell)', 'pwd': 'cd with no argument (cmd)',
    'head': 'shell="powershell" with Get-Content FILE -TotalCount N', 'tail': 'shell="powershell" with Get-Content FILE -Tail N',
    'wc': 'shell="powershell" with (Get-Content FILE | Measure-Object -Line).Lines', 'find': 'dir /s /b *PATTERN* (cmd); or the fs_search tool',
    'sed': 'the fs_edit tool', 'awk': 'shell="powershell", or a short python script', 'export': 'set NAME=value (cmd, same command line with &&)',
    'chmod': 'not needed on Windows', 'sudo': 'not available; ask the user to run it with Administrator rights',
    'bash': 'not available; this tool runs cmd or PowerShell', 'sh': 'not available; this tool runs cmd or PowerShell',
    'curl': 'curl.exe (built into Windows 10+) or the web__http_request tool', 'wget': 'curl.exe -L -o FILE URL',
    'open': 'start "" FILE (cmd)', 'clear': 'not needed', 'man': 'COMMAND /? (cmd) or Get-Help COMMAND (PowerShell)',
}
_NOT_FOUND = re.compile(
    r"""^['"]?(?P<name>[\w.\-]+)['"]? (?:no se reconoce|is not recognized)|"""
    r"""The term '(?P<ps>[\w.\-]+)' is not recognized|"""
    r"""El término '(?P<pses>[\w.\-]+)' no se reconoce|"""
    r"""(?P<sh>[\w.\-]+): command not found""", re.I | re.M)
_NO_STDIN = re.compile(
    r'EOFError: EOF when reading a line|Input redirection is not supported|Cannot read keys when either application|'
    r'ReadKey|stdin is not a tty|not a terminal|inappropriate ioctl|Unable to read from stdin|'
    r'Use --yes|non-?interactive|raw mode is not supported', re.I)
_GIT_AUTH = re.compile(r'could not read Username|terminal prompts disabled|Authentication failed for', re.I)


def _windows_tool(name):
    """Whether `name` resolves (first on PATH) to the program that ships with Windows."""
    import os
    import shutil
    found = shutil.which(name)
    root = os.environ.get('SystemRoot', r'C:\Windows')
    return bool(found) and os.path.normcase(found).startswith(os.path.normcase(root))


def _outside_double_quotes(command):
    return re.sub(r'"[^"\n]*"', '""', command)


_STDIN_READER = re.compile(
    r'(?i)\bRead-Host\b|\bset\s+/p\b|\bReadLine\s*\(|\bReadKey\s*\(|'
    r'\b(?:input|raw_input)\s*\(|\bsys\.stdin\b|\bstdin\b|\bGet-Credential\b|'
    r'\bConsole\s*(?:::|\.)\s*(?:In|Read|ReadLine|ReadKey)\b'
)


def reads_stdin(command):
    """Whether the command visibly reads standard input.

    The shared console sends commands through the same stdin pipe the command receives. Input a
    command does not consume stays there and the shell executes it as the next command (often an
    error like `'hola' no se reconoce...`, but it could be anything). So pre-fed stdin is only
    accepted for commands that show a reader: Read-Host, set /p, input(), sys.stdin, ReadLine()...
    """
    return bool(_STDIN_READER.search(command or ''))


CMD_MAX_LINE_BYTES = 8000
CMD_LINE_TOO_LONG = (
    "cmd cannot reliably accept a single command line this long (8000 bytes or more): "
    "longer input lines can hang the console or never return to the prompt. "
    "Split it into several lines (each under 8000 bytes), for example one command per line; "
    "multi-line cmd input runs as one script with a proper exit code."
)


def oversized_cmd_line(command, limit=CMD_MAX_LINE_BYTES):
    """Whether any line of a cmd command is too long for the console input buffer."""
    normalized = str(command or '').replace('\r\n', '\n').replace('\r', '\n')
    return any(len(line.encode('utf-8')) >= limit for line in normalized.split('\n'))


def command_notes(command, shell, interactive=False):
    """Notes added to every result (success too) when the command uses bash syntax the chosen shell reads
    differently. A success can hide it: `python -c 'print(42)'` prints nothing and exits 0 in cmd."""
    notes = []
    bare = _outside_double_quotes(command)
    if shell == 'cmd':
        if re.search(r"(?:^|[\s=(])'[^'\n]*'(?=$|[\s)|&>])", bare):
            notes.append('cmd does not treat single quotes as quotes: they were passed literally. Use double quotes '
                         '(python -c "print(42)").')
        if re.search(r'(?<![%\w])\$\{?[A-Za-z_]\w*', bare):
            notes.append('cmd expands %NAME%, not $NAME (PowerShell: $env:NAME).')
        if re.search(r';\s+[A-Za-z.]', bare):  # "a; b" (bash); not PATH lists such as %PATH%;C:\tools
            notes.append('In cmd ";" does not separate commands: use & (always) or && (if the previous one succeeded).')
        if '/dev/null' in command:
            notes.append('Windows has no /dev/null: write NUL in its place (curl -o NUL ..., command 2> NUL).')
        if re.search(r'(?:^|[&|(]\s*)pwd\b', bare) and not _windows_tool('pwd'):
            notes.append('pwd from Git/MSYS prints a POSIX path (like /tmp/...) that file tools cannot use: pass the Windows path from the cwd= line of this result to fs_read/fs_write/fs_manage, or run cd to print the Windows path.')
        # Same names, other programs: they "succeed" and print nothing useful (seen with a real model 2026-11-18).
        # Only said when this PC really runs the Windows one: with Git's Unix tools first on PATH, `find` is GNU
        # find, and a wrong note sent the model to a Windows idiom that GNU find ran on the whole C: drive.
        if re.search(r'(?:^|[&|(]\s*)find\s+\S*\s*-(?:name|type|iname|path|maxdepth)\b', bare) and _windows_tool('find'):
            notes.append('find here is Windows FIND (searches text inside files), not Unix find: list files with '
                         'dir /s /b *.py, or use the fs_search tool.')
        if re.search(r'(?:^|[&|(]\s*)timeout\s+\d+\s+\S', bare) and _windows_tool('timeout'):
            notes.append('timeout here is Windows TIMEOUT (it only waits), not a time limit for a command: use the '
                         'tool\'s timeout argument instead.')
        if re.search(r'(?:^|[&|(]\s*)(?:mkdir|md|rmdir|rd|del|erase|copy|move|dir|type)\s+-[A-Za-z]', bare):
            notes.append('cmd built-in options start with /, not - (dir /s /b, del /q, rmdir /s /q); a "-x" argument '
                         'is taken as a name.')
        scan_lines = list(bare.split('\n'))
        for inner_m in re.finditer(r'(?i)\bcmd(?:\.exe)?\s+(?:(?:/[a-z](?::(?:on|off))?\s+)*)/c\s+"([^"\n]+)"', command):
            if not re.search(r'/v\s*:\s*on', inner_m.group(0), re.I):
                scan_lines.append(_outside_double_quotes(inner_m.group(1)))
        for single_line in scan_lines:
            if re.search(r'/v\s*:\s*on', single_line, re.I):
                continue
            if (re.search(r'(?i)\bsetlocal\b.*\benabledelayedexpansion\b', single_line)
                    and re.search(r'(?<!&)&(?!&).*![A-Za-z_]\w*!', single_line)):
                notes.append('In cmd, "setlocal EnableDelayedExpansion" on the same line does not activate !VAR! '
                             'for that line. Put "setlocal EnableDelayedExpansion" on its own line above.')
                break
            m_set = re.search(r'(?i)\bset\s+(?:/[a-z]\s+)?([A-Za-z_]\w*)=', single_line)
            if m_set:
                var = m_set.group(1)
                rest = single_line[m_set.end():]
                if re.search(r'(?i)(?<!&)&(?!&).*%' + re.escape(var) + r'%', rest):
                    notes.append(f'cmd expands %{var}% when parsing the line, so "set {var}=... & echo %{var}%" '
                                 f'prints literal %{var}%. Put them on separate lines (multiline script) or use cmd /v:on with !{var}!.')
                    break
            if re.search(r'(?i)(?:&|&&|\|\|).*%errorlevel%', single_line):
                notes.append('cmd expands %errorlevel% before running the line, so "cmd1 & echo %errorlevel%" shows the old value. '
                             'Put "echo %errorlevel%" on a new line, or use cmd /v:on with !errorlevel!.')
                break
        if re.search(r'<<-?\s*[\'"]?[A-Za-z_]\w*[\'"]?\s*$', bare, re.M):
            notes.append('cmd has no bash heredoc (<<EOF); write multiline text via Python or separate echo lines.')
        if '\n' in command.strip() and not re.search(r'(?i)\bfor\b', command):
            # In a multi-line .cmd batch file, a lone % (like `echo literal-%s`) is stripped by cmd.exe.
            stripped_vars = re.sub(r'%%|%[A-Za-z_][A-Za-z0-9_]*%|%\d|%\*', '', command)
            if re.search(r'%[A-Za-z]', stripped_vars):
                notes.append('In multiline cmd scripts, a lone "%" (like %s) is stripped by batch parsing; double it as "%%" for a literal "%".')
    elif shell in ('powershell', 'pwsh'):
        if shell == 'powershell' and re.search(r'&&|\|\|', _outside_double_quotes(re.sub(r"'[^'\n]*'", "''", command))):
            notes.append('Windows PowerShell 5.1 has no && or ||: use ; or if ($?) { next-command }.')
        if (not interactive and re.search(r'(?i)\b(?:Read-Host|Get-Credential)\b',
                                           _outside_double_quotes(re.sub(r"'[^'\n]*'", "''", command)))):
            notes.append('Non-interactive shell: Read-Host and Get-Credential fail or hang without keyboard input (pipes are ignored); pass values as arguments or env vars.')
        if re.search(r'<<-?\s*[\'"]?[A-Za-z_]\w*[\'"]?\s*$', bare, re.M):
            notes.append('PowerShell has no bash heredoc (<<EOF); use here-strings (@\' ... \'@) instead.')
        ps_plain = _outside_double_quotes(re.sub(r"'[^'\n]*'", "''", command))
        try_cmdlet = re.search(
            r'\btry\s*\{[^{}]*\b(?:Get|Set|New|Remove|Copy|Move|Add|Test|Select|Where|Invoke|Resolve|Join|Start|Stop|Restart)-[A-Za-z]+\b',
            ps_plain, re.I)
        if (try_cmdlet and re.search(r'\bcatch\b', ps_plain, re.I)
                and not re.search(r'(?i)(?:-ErrorAction|-EA)(?:\s*:\s*|\s+)[\'"]?Stop|'
                                  r'ErrorActionPreference\s*=\s*[\'"]?Stop', command)):
            notes.append('PowerShell cmdlet errors are non-terminating by default: try/catch only catches them '
                         'with -ErrorAction Stop (or $ErrorActionPreference = "Stop").')
        if re.search(r'\.Substring\s*\(\s*-\s*\d', ps_plain):
            notes.append('PowerShell (.NET) Substring() takes a non-negative start index (no Python-style '
                         'negative slicing): use $s.Substring($s.Length - 20) instead of $s.Substring(-20).')
        if shell == 'pwsh':
            ps_bare = ps_plain
            if (re.search(r'(?<![&^|>])&[ \t]*$', ps_bare.rstrip())
                    or re.search(r'[\w"\'\)\]}][ \t]+&(?!&)(?=[ \t]*\S)', ps_bare)):
                notes.append('Unquoted "&" after a command or value in PowerShell 7 runs it as a background job (PSRemotingJob) '
                             'inside this shell instead of chaining commands. Use ";" (always) or "&&" (on success) to chain statements, '
                             'or use background=true when job tools are available.')
    return ''.join('\n[note] ' + note for note in notes)


_PWSH_CACHE = {'checked_at': 0.0, 'path': None}
_PWSH_MISS_TTL = 60.0


def pwsh_executable(refresh=False):
    """Return the path to a working PowerShell 7+ (`pwsh`) executable, or None if unavailable.
    When found it is cached; when missing it re-checks after 60 s so installing PS 7 takes effect
    without restarting V-Agent."""
    import shutil
    import subprocess
    import time
    now = time.monotonic()
    if not refresh and _PWSH_CACHE['checked_at'] > 0:
        if _PWSH_CACHE['path'] is not None or (now - _PWSH_CACHE['checked_at']) < _PWSH_MISS_TTL:
            return _PWSH_CACHE['path']
    cand = shutil.which('pwsh')
    result = None
    if cand:
        try:
            proc = subprocess.run(
                [cand, '-NoLogo', '-NoProfile', '-Command', '$PSVersionTable.PSVersion.Major'],
                capture_output=True, text=True, timeout=5,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            major = (proc.stdout or '').strip()
            if proc.returncode == 0 and major.isdigit() and int(major) >= 6:
                result = cand
        except (OSError, subprocess.SubprocessError):
            result = None
    _PWSH_CACHE['checked_at'] = now
    _PWSH_CACHE['path'] = result
    return result


def resolve_windows_shell(mode, full_access=False):
    """Resolve requested shell name to the concrete executable label ('cmd', 'powershell', or 'pwsh').
    'powershell' is Windows PowerShell 5.1 and 'pwsh' is PowerShell 7; callers choose explicitly."""
    shell = str(mode or 'cmd').strip().lower()
    if shell == 'cmd':
        return 'cmd'
    if shell == 'powershell':
        return 'powershell'
    if shell == 'pwsh':
        if not full_access:
            raise ValueError("shell='pwsh' is not available in Sandbox; use shell='cmd' (default) or shell='powershell'.")
        if not pwsh_executable():
            raise ValueError("pwsh (PowerShell 7) is not installed on this PC; use shell='powershell' (5.1; use ';') or shell='cmd'.")
        return 'pwsh'
    raise ValueError("shell must be cmd or powershell.")


_SANDBOX_ESCALATION_RE = re.compile(
    r'(?i)(?:'
    r'winerror\s+10013|errno\s+10013|wsaacces|'
    r'errno\s+11001|getaddrinfo\s+failed|could\s+not\s+resolve\s+host|'
    r'name\s+or\s+service\s+not\s+known|enotfound|eai_again|'
    r'network\s+is\s+unreachable|permission\s+denied.*socket|'
    r'an\s+attempt\s+was\s+made\s+to\s+access\s+a\s+socket|'
    r'failed\s+to\s+establish\s+a\s+new\s+connection|'
    r'npm\s+err!\s+network|temporary\s+failure\s+in\s+name\s+resolution'
    r')'
)


def needs_sandbox_escalation(text):
    """True when a Sandbox shell failure clearly indicates a container/network restriction,
    not a syntax mistake or Python-under-PowerShell hint."""
    body = str(text or '')
    if not body:
        return False
    if 're-send this command with shell="cmd"' in body.lower():
        return False
    return bool(_SANDBOX_ESCALATION_RE.search(body))


def format_stdin(text, shell='cmd'):
    """Format pre-fed or piped stdin with shell-appropriate line endings.

    Windows cmd's `set /p` requires CRLF (\\r\\n) to terminate each line cleanly on a pipe;
    plain LF caused multi-line `input="a\\nb"` to be swallowed by the first `set /p`.
    """
    normalized = str(text).replace('\r\n', '\n').replace('\r', '\n')
    if shell == 'cmd':
        if not normalized.endswith('\n'):
            normalized += '\n'
        return normalized.replace('\n', '\r\n')
    return normalized if normalized.endswith('\n') else normalized + '\n'


def failure_hint(command, output, timed_out=False, sandboxed=False, allow_background=True, persistent=False, interactive=False):
    """One line saying what to do after a typical failure, or ''."""
    text = output or ''
    stripped = (command or '').strip()
    if timed_out:
        if _NO_STDIN.search(text) or re.search(
                r'(?im)(^\s*|[&|(;]\s*)(set\s+/p\b|pause\b|choice\b|Read-Host\b|Get-Credential\b)|'
                r'\bReadLine\s*\(|\bsys\.stdin\.read(?:line)?\s*\(|\binput\s*\(',
                stripped):
            if persistent:
                return ('\n[hint] The command likely hung waiting for interactive input. action="run" waits until '
                        'the command finishes (so action="input" cannot answer it in the same call): pass input="..." '
                        'with action="run" to pre-feed stdin, start it with action="start" and reply via action="input", '
                        'or pass flags (e.g. -y / --yes) instead of raising timeout.')
            return ('\n[hint] The command likely hung waiting for interactive input (non-interactive shell; '
                    'Read-Host and set /p ignore pipes). Pass answers as arguments/flags (e.g. -y / --yes) instead of raising timeout.')
        if sandboxed:
            return ('\n[hint] The command did not finish within its time limit (partial output above). Raise timeout '
                    '(up to 300 s), or split the work into shorter commands.')
        if not allow_background:
            return ('\n[hint] The command did not finish within its time limit (partial output above). For servers, '
                    'watchers and long builds, use pc__terminal with background=true and then call pc__job(action="wait") once; '
                    'otherwise raise timeout (up to 300 s).')
        return ('\n[hint] The command did not finish within its time limit (partial output above). For servers, '
                'watchers and long builds, run it with background=true and then call pc__job(action="wait") once; otherwise raise '
                'timeout (up to 300 s).')
    if re.search(r'startIndex\b[\s\S]{0,80}?must be a non-negative value', text, re.I):
        return ('\n[hint] PowerShell .NET strings are 0-based: Substring() needs a non-negative start index '
                '(Python-style negative indices are not accepted). Use $s.Substring($s.Length - 20) instead.')
    if stripped.startswith('```') or re.match(r'^[$>#]\s', stripped):
        return '\n[hint] Send only the command itself, without a prompt sign ($, >, #) or markdown fences (```).'
    if re.search(r'Invoke-WebRequest|par[aá]metros obligatorios:\s+Uri|mandatory parameters?:\s+Uri', text) and \
            re.match(r'(?i)(curl|wget)\b', stripped):
        return '\n[hint] In Windows PowerShell curl/wget are aliases of Invoke-WebRequest: call curl.exe explicitly.'
    if re.search(r'no es un separador de instrucciones|is not a valid statement separator', text):
        return '\n[hint] Windows PowerShell 5.1 has no && or ||: use ; or if ($?) { next-command }.'
    if re.search(r'ampersand \(&\) character is not allowed|no se permite usar el car[aá]cter de y comercial', text, re.I):
        return '\n[hint] In Windows PowerShell 5.1, "&" cannot separate commands: use ";" (always) or "if ($?) { ... }" instead.'
    unexpected_loop = re.search(r'(?i)(%+[A-Za-z])\s+(?:en este momento|was unexpected at this time)', text)
    if unexpected_loop and unexpected_loop.group(1).startswith('%%'):
        return ('\n[hint] In a one-line cmd call, cmd parses like an interactive prompt: a for-loop variable uses one % '
                '(for /L %i in (1,1,10) do ...). Write %%i only inside a .cmd/batch file; V-Agent doubles single-% loop '
                'variables automatically in multiline cmd commands and in the persistent cmd console.')
    if re.search(r'La l[ií]nea (?:escrita|de comandos) es demasiado larga|The (?:input|command) line is too long', text, re.I):
        return ('\n[hint] Windows cmd rejects expanded lines longer than 8191 characters (and silently blanks >=8192). '
                'Use shell="powershell", a Python script, or read the value from a file instead.')
    if (re.search(r'ParserError|Unexpected token|Token inesperado|missing the terminator|Falta la cadena', text, re.I)
            and '\\"' in stripped):
        return ('\n[hint] In PowerShell, backslash (\\) is literal, not an escape character (so \\" closes a string early). '
                'Use backtick (`"), doubled quotes (""), or single quotes (\'...\') instead.')
    if re.match(r'(?i)mkdir\s+-p\b', stripped):
        return ('\n[hint] cmd\'s mkdir creates the parent folders by itself: drop -p and use backslashes '
                '(mkdir x\\y\\z).')
    if re.match(r'^[A-Za-z_]\w*=\S*\s+\S', stripped):
        return '\n[hint] NAME=value before a command is bash syntax; in cmd use: set NAME=value&& command'
    match = _NOT_FOUND.search(text)
    if stripped.startswith('./') and re.search(r'no se reconoce|not recognized|cannot find|no puede encontrar', text, re.I):
        match = match or re.match(r'(?P<name>\.)(?P<ps>)?(?P<pses>)?(?P<sh>)?', '.')
    if match and not sandboxed:
        name = (match.group('name') or match.group('ps') or match.group('pses') or match.group('sh') or '').lower()
        name = name[:-4] if name.endswith('.exe') else name
        if re.search(r'(?i)\bcmd(?:\.exe)?\s+/c\s+"[^"]*(?<!\^)(?<!&)&(?!&)[^"]*"', stripped) and re.search(r'(?i)(?<!\^)(?<!&)&(?!&)\s*' + re.escape(name) + r'\b', stripped):
            return ('\n[hint] Nested quoting: cmd /c "..." re-parsed "&" inside quotes and tried to run `%s` as a command. '
                    'Escape "&" as "^&" inside cmd, or wrap the argument safely in PowerShell (e.g. single quotes or --%%).' % name)
        if name == '.' or stripped.startswith('./'):
            return ('\n[hint] ./name is bash. In cmd run a script through its interpreter (python a.py, node a.js) '
                    'or a batch file by its name (build.cmd or .\\build.cmd).')
        if name in ('python3', 'pip3'):
            return '\n[hint] On Windows use %s (or py -3).' % ('python' if name == 'python3' else 'python -m pip')
        if name in UNIX_EQUIVALENTS:
            return '\n[hint] `%s` is a Linux command; on this Windows PC use %s.' % (name, UNIX_EQUIVALENTS[name])
        if match.group('name') and re.fullmatch(
                r'(?:get|set|new|remove|read|write|start|stop|select|invoke|test|format|out|convertto|convertfrom|'
                r'export|import|copy|move|rename|clear|add|join|split|resolve|measure|sort|where|foreach|compare|'
                r'group|update|enable|disable|restart|wait|enter|exit)-[a-z][a-z0-9]+', name):
            return ('\n[hint] `%s` is a PowerShell cmdlet, not a cmd.exe command. '
                    'Re-run with shell="powershell" or shell="pwsh".' % name)
        return ('\n[hint] `%s` is not installed or not on PATH. Check with `where %s`; do not guess other names.'
                % (name, name))
    if _GIT_AUTH.search(text):
        return ('\n[hint] Git needs credentials and cannot ask for them here (no keyboard, no login window). Use a public '
                'URL, or ask the user to sign in to Git first.')
    # cmd's own prompts (set /p, pause, choice) fail silently with no keyboard: only the prompt text was printed.
    if _NO_STDIN.search(text) or (not interactive and re.search(r'(?im)(^\s*|[&|(]\s*)(set\s+/p\b|pause\b|choice\b)', stripped)):
        if persistent:
            return ('\n[hint] This command needs a real console/TTY (e.g. pause, choice, ReadKey, timeout /t). '
                    'Run it in a ConPTY session with pty=true (action="start", pty=true), or pass non-interactive flags.')
        return ('\n[hint] Commands run non-interactively without keyboard input. For interactive prompts or TTY tools '
                '(ReadKey, timeout /t, choice, REPLs), use persistent=true with pty=true (Full-PC), pass input="...", '
                'or pass non-interactive flags (e.g. --yes / -y).')
    return ''


_FOR_VARIABLE = re.compile(r'(?i)\bfor\b(?:\s+/[a-z](?:\s+(?:"[^"]*"|[^\s%]+))?)*\s+(?<!%)%([a-z])\s+in\b')


def _batch_for_variables(command):
    """A loop typed as at the prompt (`for %i in (...) do echo %i`) fails in a batch file ("i was unexpected at
    this time"), where the variable is written %%i: the command runs as a batch file, so each single-% loop
    variable is doubled.  %%i already written and %PATH%-style variables are left alone."""
    names = []
    for match in _FOR_VARIABLE.finditer(command):
        name = match.group(1)
        names.append(name)
        if re.search(r'(?i)\bfor\s+/f\b', match.group(0)):
            # for /f "tokens=1,2" %a gives %b, %c... too: the following letters used in the command.
            names += [chr(code) for code in range(ord(name) + 1, ord('z' if name.islower() else 'Z') + 1)
                      if re.search(r'(?<!%)%(~[a-zA-Z$:]*)?' + chr(code) + r'(?![A-Za-z0-9_%])', command)]
    for name in dict.fromkeys(names):
        command = re.sub(r'(?<!%)%(~[a-zA-Z$:]*)?' + re.escape(name) + r'(?![A-Za-z0-9_%])',
                         lambda m: '%%' + (m.group(1) or '') + name, command)
    return command


def batch_script(command):
    """A multi-line command for cmd as a batch file: `cmd /c` runs only the first line of a multi-line command
    line and reported success (seen 2026-11-18). UTF-8 from the second line on; `<nul` keeps chcp.com from
    consuming redirected stdin before `set /p` reads it; ends with the last exit code."""
    command = _batch_for_variables(command.replace('\r\n', '\n'))
    lines = command.strip('\n').split('\n')
    return '@echo off\r\nchcp 65001 <nul >nul\r\n' + '\r\n'.join(lines) + '\r\nexit /b %errorlevel%\r\n'


def fit_output(result, limit, save, saved_label='full output saved'):
    """Keep a long result readable: its beginning and its end (where errors are), and the whole text saved
    to a file the model can read (`save(text)` returns the relative path, or None)."""
    if len(result) <= limit:
        return result
    path = save(result)
    head, tail = int(limit * 0.35), int(limit * 0.55)
    where = ('%s at %s: read it with fs_read (whole, or line/end_line) or search it with fs_search; '
             'for files beyond those tools\' size limits, read the saved file in ranges with the terminal'
             % (saved_label, path)
             if path else 'redirect the output to a file (command > out.txt) and read it with fs_read')
    return (result[:head] + '\n[... %d characters omitted; %s ...]\n' % (len(result) - head - tail, where)
            + result[-tail:])


def _decode_text_line(line):
    try:
        return line.decode('utf-8')
    except UnicodeDecodeError:
        # Some Windows built-ins (notably chcp on non-English systems) emit ANSI/cp1252 bytes
        # even when the console code page is OEM (e.g. "P\xe1gina de c\xf3digos" -> "Pßgina").
        if b'P\xe1gina de c\xf3digos' in line or b'c\xf3digos activa' in line:
            try:
                return line.decode('cp1252')
            except (LookupError, UnicodeDecodeError):
                pass
        try:
            return line.decode('oem')
        except (LookupError, UnicodeDecodeError):
            return line.decode('utf-8', 'replace')


def _decode_mixed_utf16(data):
    """Decode mixed UTF-8 + UTF-16LE streams (e.g. `git --version & wsl -l -v`, or pwsh `wsl -l -v | Out-String`).
    Returns None unless every NUL-bearing line is valid UTF-16LE text and no binary control bytes are present."""
    sample = data[:65536]
    if any(1 <= byte < 8 or byte in (11, 12) or 14 <= byte < 27 or 28 <= byte < 32 for byte in sample):
        return None
    parts = re.split(rb'\r\x00\n\x00|\r\n|\n', data)
    out_lines = []
    saw_utf16 = False
    for part in parts:
        if b'\x00' not in part:
            out_lines.append(_decode_text_line(part))
            continue
        # pwsh Out-String splits UTF-16 CRLF on \n, leaving a stray leading \x00 on the following line.
        if part.startswith(b'\x00') and len(part) % 2 == 1:
            part = part[1:]
        if not part:
            out_lines.append('')
            continue
        if len(part) % 2 == 0 and part.count(b'\x00') * 3 >= len(part):
            try:
                txt = part.decode('utf-16-le')
            except UnicodeDecodeError:
                return None
            if '\x00' in txt or sum(ch.isprintable() or ch in '\r\n\t' for ch in txt) < 0.9 * max(1, len(txt)):
                return None
            saw_utf16 = True
            out_lines.append(txt.lstrip('\ufeff'))
        else:
            return None
    return '\n'.join(out_lines) if saw_utf16 else None


def decode(data):
    """Bytes of a command's output as text. Commands run with UTF-8 output, but a few write in the console's
    old code page anyway (Windows PowerShell parse errors are written before UTF-8 is set): those would come
    out with replacement characters; such text is read with the OEM code page instead. UTF-16 output
    (wmic, wsl and some Windows tools, even mixed with UTF-8 lines) is read as such, and binary output is not shown."""
    if not data:
        return ''
    if data.count(b'\x00') * 3 > len(data):
        # UTF-16: every other byte is zero.
        try:
            decoded = data.decode('utf-16' if data[:2] in (b'\xff\xfe', b'\xfe\xff') else 'utf-16-le')
            if sum(ch.isprintable() or ch in '\r\n\t' for ch in decoded) >= 0.9 * max(1, len(decoded)):
                return decoded.lstrip('\ufeff')
        except UnicodeDecodeError:
            pass
    if b'\x00' in data:
        mixed = _decode_mixed_utf16(data)
        if mixed is not None:
            return mixed
    sample = data[:65536]
    # Not counted: tab, line breaks, backspace (spinners) and ESC (colour codes, removed later by clean()).
    control = sum(1 for byte in sample if byte < 8 or byte in (11, 12) or 14 <= byte < 27 or 28 <= byte < 32)
    if len(data) >= 64 and (b'\x00' in sample or control > 0.1 * len(sample)):
        # `type image.png` and the like: bytes that are not text only fill the context with symbols.
        return ('[binary output: %d bytes not shown; it is not text. Read files with fs_read/doc_read, or convert '
                'the output to text first.]' % len(data))
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        pass
    # Mixed output (a program in UTF-8, another one in the old console code page): each line on its own.
    return '\n'.join(_decode_text_line(line) for line in data.split(b'\n'))


def add_hint(result, hint):
    """The hint, unless the result already says the same (a note can carry it)."""
    if not hint:
        return result
    core = hint.split('] ', 1)[-1]
    if core in result:
        return result
    if 'Read-Host and Get-Credential fail or hang' in result and ('Read-Host and set /p ignore pipes' in core or 'without keyboard input' in core):
        return result
    return result + hint


_BASH_BACKGROUND = re.compile(r'(?<![&^])&\s*$')


def background_idiom(command, shell, sandboxed=False, allow_background=True):
    """A refusal (before running) for bash's way of backgrounding a command, '' otherwise.

    `python -m http.server 8765 &` or `nohup npm run dev` look like "start it and go on", but in cmd the
    command runs in the foreground and blocks the call until its time limit; a real model did it twelve
    times in a row (2026-11-18). Nothing is run, so refusing loses nothing and the next call is right.
    """
    text = (command or '').strip()
    if shell != 'cmd' or not (_BASH_BACKGROUND.search(text) or re.match(r'(?i)nohup\s', text)):
        return ''
    if sandboxed:
        return ('Not run: a trailing "&" (or nohup) does not start a background process on Windows, and isolated mode '
                'has no background jobs. Run the command without it (the call waits up to its time limit), or ask '
                'the user for Full PC access to run servers.')
    if not allow_background:
        return ('Not run: a trailing "&" (or nohup) does not start a background process on Windows; it would block '
                'this call until its time limit, and background jobs are not available in this mode. Run the command '
                'without the trailing "&" or nohup (or switch to Standard/Complete mode to manage background jobs).')
    return ('Not run: a trailing "&" (or nohup) does not start a background process on Windows; it would block this '
            'call until its time limit. Run the same command with background=true (without the & or nohup), then '
            'call pc__job(action="wait", job_id=..., until=...) with until set to a word the program prints when it '
            'is ready, for example until="Serving" or until="listening".')
