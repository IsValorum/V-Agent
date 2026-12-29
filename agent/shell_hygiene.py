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

_ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[ -/]*[0-~]')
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
    """Windows PowerShell writes some errors (parse errors among them) and startup progress as CLIXML on stderr:
    `#< CLIXML <Objs…<S S="Error">The token '&amp;&amp;' is not…_x000D__x000A_</S>`. Replace each CLIXML envelope
    in-place with its decoded error messages (preserving any surrounding non-CLIXML stderr lines) and drop
    harmless CLIXML progress/info envelopes (e.g. Preparing modules for first use)."""
    if not text or '#< CLIXML' not in text:
        return text
    import html

    def _decode_envelope_text(envelope):
        parts = re.findall(r'<S\s+[^>]*\bS=["\'](?:Error|Warning)["\'][^>]*>(.*?)</S>', envelope, re.S)
        if not parts:
            return ''
        joined = ''
        for part in parts:
            if joined and part and not joined.endswith(('\n', '\r', '_x000A_', '_x000D_')):
                joined += '\n'
            joined += part
        message = re.sub(r'_x([0-9A-Fa-f]{4})_', lambda m: chr(int(m.group(1), 16)), joined)
        # Recombine UTF-16 surrogate pairs (e.g. _xD83D__xDE00_ -> 😀) so UTF-8 JSON serialization never fails.
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in message):
            message = message.encode('utf-16-le', 'surrogatepass').decode('utf-16-le', 'replace')
        decoded = html.unescape(message)
        if decoded and not decoded.endswith(('\n', '\r')) and envelope.endswith(('\n', '\r')):
            decoded += '\n'
        return decoded

    # Scan CLIXML envelopes with balanced <Objs>...</Objs> nesting so nested <Objs> never leak
    # closing tags and an unclosed malformed envelope never swallows a following valid envelope.
    out = []
    pos = 0
    marker_re = re.compile(r'#<\s*CLIXML\s*<Objs\b[^>]*>', re.S)
    tag_re = re.compile(r'<Objs\b[^>]*>|</Objs>', re.S)
    for m in marker_re.finditer(text):
        if m.start() < pos:
            continue
        out.append(text[pos:m.start()])
        next_marker = marker_re.search(text, m.end())
        limit = next_marker.start() if next_marker else len(text)
        depth = 1
        end = None
        for tm in tag_re.finditer(text, m.end(), limit):
            if tm.group(0).startswith('</'):
                depth -= 1
                if depth == 0:
                    end = tm.end()
                    break
            else:
                depth += 1
        if end is None:
            # Unclosed/malformed envelope: decode complete <S> tags inside it, while preserving
            # any plain non-XML stderr lines that follow the last closing tag (or first newline).
            chunk = text[m.start():limit]
            last_close = chunk.rfind('</S>')
            if last_close >= 0:
                xml_part = chunk[:last_close + 4]
                tail_part = chunk[last_close + 4:]
                if tail_part.startswith('\r\n'):
                    tail_part = tail_part[2:]
                elif tail_part.startswith(('\r', '\n')):
                    tail_part = tail_part[1:]
                decoded = _decode_envelope_text(xml_part)
                if decoded and tail_part and not decoded.endswith(('\n', '\r')):
                    decoded += '\n'
                out.append(decoded + tail_part)
            else:
                # No complete </S> tag: extract any partial <S S="Error|Warning"> text and preserve
                # any plain non-CLIXML stderr lines after the first line.
                decoded = _decode_envelope_text(chunk)
                if not decoded:
                    partial_m = re.search(r'<S\s+[^>]*\bS=["\'](?:Error|Warning)["\'][^>]*>([^\r\n<]+)', chunk)
                    if partial_m:
                        msg = re.sub(r'_x([0-9A-Fa-f]{4})_', lambda m: chr(int(m.group(1), 16)), partial_m.group(1))
                        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in msg):
                            msg = msg.encode('utf-16-le', 'surrogatepass').decode('utf-16-le', 'replace')
                        decoded = html.unescape(msg)
                nl_pos = chunk.find('\n')
                if nl_pos >= 0:
                    rest = chunk[nl_pos + 1:]
                    _clixml_tag_re = re.compile(
                        r'^\s*</?(?:Objs|Obj|S|ToString|Props|TN|Ref|PR|AV|B|I32|I64|U32|U64|Nil|MS|LST|DCT)\b')
                    plain_lines = [ln for ln in rest.splitlines(True) if not _clixml_tag_re.match(ln)]
                    if decoded and plain_lines and not decoded.endswith(('\n', '\r')):
                        decoded += '\n'
                    out.append(decoded + ''.join(plain_lines))
                else:
                    out.append(decoded)
            pos = limit
        else:
            if end < len(text) and text[end:end + 2] == '\r\n':
                end += 2
            elif end < len(text) and text[end:end + 1] in ('\r', '\n'):
                end += 1
            out.append(_decode_envelope_text(text[m.start():end]))
            pos = end
    out.append(text[pos:])
    return ''.join(out)


def clean(text):
    """Terminal output as it would look on screen, without the bytes that only drive the screen."""
    if not text:
        return text
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in text):
        text = text.encode('utf-16-le', 'surrogatepass').decode('utf-16-le', 'replace')
    text = decode_clixml(text)
    text = _ANSI.sub('', text).replace('\r\n', '\n')
    text = _WIN32_TITLE_NOISE.sub('', text)
    text = _C0_NOISE.sub('', text)
    lines = []
    for line in text.split('\n'):
        if '\r' in line:
            # A progress bar rewrites the same line with \r: keep what it finally showed
            # (including an explicit clear via `\r   ` -> '').
            segs = line.split('\r')
            non_empty = [s for s in segs if s != '']
            line = '' if (non_empty and not non_empty[-1].strip()) else (
                [p for p in segs if p.strip()][-1] if any(p.strip() for p in segs) else ''
            )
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
    r'ReadKey\s*\(|stdin is not a tty|not a terminal|inappropriate ioctl|Unable to read from stdin|'
    r'Use --yes|\bnon-?interactive\s+(?:mode|shell|terminal|stdin|session)\b|raw mode is not supported', re.I)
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


_STDIN_READER_GENERAL = re.compile(
    r'(?i)\bset\s+/p\b|\bReadLine\s*\(|\bReadKey\s*\(|'
    r'\b(?:input|raw_input)\s*\(|\b(?:sys|process|os)\.stdin\b|'
    r'\bConsole\s*(?:::|\.)\s*(?:In|Read|ReadLine|ReadKey)\b'
)
_STDIN_READER_PS = re.compile(r'(?i)\b(?:Read-Host|Get-Credential)\b')
_INTERPRETER_INLINE_RE = re.compile(r'(?i)\b(?:python3?|py|node|ruby|perl|php)(?:\.exe)?\b[^\n]*\s-(?:c|e|r)\b')


def _strip_unquoted_hash_comment(line):
    """Strip a PowerShell/shell `#` comment only when `#` is outside single and double quotes."""
    in_sq = False
    in_dq = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch in ('\\', '`') and (in_dq or in_sq) and i + 1 < n:
            i += 2
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        elif ch == '#' and not in_sq and not in_dq and (i == 0 or line[i - 1].isspace()):
            return line[:i]
        i += 1
    return line


def reads_ps_host_stdin(command):
    """Whether a PowerShell command actively invokes a host stdin cmdlet (Read-Host/Get-Credential),
    ignoring quoted strings, here-strings, and comments."""
    text = command or ''
    no_here = re.sub(r"(?ms)@'\r?\n.*?\r?\n'@|@\"\r?\n.*?\r?\n\"@|<#[\s\S]*?#>", "''", text)
    active_lines = [_strip_unquoted_hash_comment(ln) for ln in no_here.replace('\r\n', '\n').replace('\r', '\n').split('\n')]
    no_quotes = _outside_double_quotes(re.sub(r"'[^'\n]*'", "''", '\n'.join(active_lines)))
    return bool(_STDIN_READER_PS.search(no_quotes))


def reads_stdin(command):
    """Whether the command visibly reads standard input.

    The shared console sends commands through the same stdin pipe the command receives. Input a
    command does not consume stays there and the shell executes it as the next command (often an
    error like `'hola' no se reconoce...`, but it could be anything). So pre-fed stdin is only
    accepted for commands that show a reader: Read-Host, set /p, input(), sys.stdin, ReadLine()...
    """
    text = command or ''
    no_here = re.sub(r"(?ms)@'\r?\n.*?\r?\n'@|@\"\r?\n.*?\r?\n\"@|<#[\s\S]*?#>", "''", text)
    # Strip PowerShell # comments (outside quotes), cmd REM lines, and echo/findstr non-executing text
    # so literal text never bypasses the pre-fed stdin safety guard.
    def _split_unquoted_ops(line_text):
        segs = []
        buf = []
        in_sq = False
        in_dq = False
        i = 0
        n = len(line_text)
        while i < n:
            ch = line_text[i]
            if ch in ('\\', '`') and (in_dq or in_sq) and i + 1 < n:
                buf.append(line_text[i:i + 2])
                i += 2
                continue
            if ch == "'" and not in_dq:
                in_sq = not in_sq
            elif ch == '"' and not in_sq:
                in_dq = not in_dq
            elif not in_sq and not in_dq and ch in ('&', '|'):
                segs.append(''.join(buf))
                buf = []
                i += 2 if (i + 1 < n and line_text[i + 1] == ch) else 1
                continue
            buf.append(ch)
            i += 1
        segs.append(''.join(buf))
        return segs

    active_lines = []
    for ln in no_here.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        stripped = ln.lstrip()
        if re.match(r'(?i)^(?:rem\b|::)', stripped):
            continue
        ln = _strip_unquoted_hash_comment(ln)
        kept_segs = []
        for seg in _split_unquoted_ops(ln):
            s = seg.lstrip()
            if not s or re.match(r'(?i)^(?:rem\b|::|@?echo\b|@?findstr(?:\.exe)?\b)', s):
                continue
            kept_segs.append(seg)
        if kept_segs:
            active_lines.append(' & '.join(kept_segs))
    no_comments = '\n'.join(active_lines)
    no_quotes = _outside_double_quotes(re.sub(r"'[^'\n]*'", "''", no_comments))
    if _STDIN_READER_PS.search(no_quotes) or _STDIN_READER_GENERAL.search(no_quotes):
        return True
    # Allow interpreter inline code arguments like `python -c "input()"` or `python -c 'input()'`
    # where the reader lives inside the outer quoted code string (still ignoring nested string literals).
    if _INTERPRETER_INLINE_RE.search(no_comments):
        for m in re.finditer(
                r'(?i)\b(?:python3?|py|node|ruby|perl|php)(?:\.exe)?\b[^\n]*?\s-(?:c|e|r)\s+(?:"([^"\n]*)"|\'([^\'\n]*)\'|(\S+))',
                no_comments):
            dq_code, sq_code, bare_code = m.group(1), m.group(2), m.group(3)
            if dq_code is not None:
                code_clean = re.sub(r"'[^'\n]*'", "''", dq_code)
            elif sq_code is not None:
                code_clean = re.sub(r'"[^"\n]*"', '""', sq_code)
            else:
                code_clean = bare_code or ''
            if _STDIN_READER_GENERAL.search(code_clean):
                return True
    return False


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
    return any(len(line.encode('utf-8', 'replace')) >= limit for line in normalized.split('\n'))


def command_notes(command, shell, interactive=False):
    """Notes added to every result (success too) when the command uses bash syntax the chosen shell reads
    differently. A success can hide it: `python -c 'print(42)'` prints nothing and exits 0 in cmd."""
    notes = []
    bare = _outside_double_quotes(command)
    if shell == 'cmd':
        # Strip non-executing cmd comment lines (`rem` / `::`) before syntax checks.
        cmd_active_lines = [
            ln for ln in bare.replace('\r\n', '\n').replace('\r', '\n').split('\n')
            if not re.match(r'(?i)^\s*(?:rem(?:\s|$)|::)', ln)
        ]
        cmd_no_echo_lines = [
            ln for ln in cmd_active_lines
            if not re.match(r'(?i)^\s*@?echo(?:[\s./:;,+=]|$)', ln)
        ]
        cmd_active = '\n'.join(cmd_active_lines)
        cmd_no_echo = '\n'.join(cmd_no_echo_lines)
        # Strip valid cmd `for /f ... in ('command')` single-quoted command clauses before syntax hints.
        cmd_bare = re.sub(r"(?i)\bfor\s+/f\b[^(\n]*\(\s*'[^'\n]*'\s*\)", 'for /f ()', cmd_active)
        cmd_bare_no_echo = re.sub(r"(?i)\bfor\s+/f\b[^(\n]*\(\s*'[^'\n]*'\s*\)", 'for /f ()', cmd_no_echo)
        if re.search(r"(?:^|[\s=(])'[^'\n]*'(?=$|[\s)|&>])", cmd_bare):
            notes.append('cmd does not treat single quotes as quotes: they were passed literally. Use double quotes '
                         '(python -c "print(42)").')
        if re.search(r'(?<![%\w])\$\{?[A-Za-z_]\w*', cmd_bare):
            notes.append('cmd expands %NAME%, not $NAME (PowerShell: $env:NAME).')
        if re.search(r';\s+[A-Za-z.]', cmd_no_echo):  # "a; b" (bash); not PATH lists or literal echo text
            notes.append('In cmd ";" does not separate commands: use & (always) or && (if the previous one succeeded).')
        if re.search(r'(?:^|[\s>])\/dev\/null(?=$|[\s&|)])', cmd_no_echo):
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
            m_set = re.search(r'(?i)\bset\s+(?:/[a-z]\s+)?"?([A-Za-z_]\w*)=', single_line)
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
        if re.search(r'(?im)(?:^|[&|(]\s*)pause\b', bare):
            notes.append('pause returns immediately (EOF) in a non-interactive shell; use pty=true for interactive console prompts.')
        if '\n' in command.strip():
            # In a multi-line .cmd batch file, a lone % (like `echo literal-%s` or `echo 50%`) is stripped by cmd.exe.
            # Exempt valid `%%`, `%VAR%`, `%VAR:a=b%`, `%~f1`, `%0..%9`, `%*`, and `for` loop vars (`%i`).
            cmd_no_for_vars = re.sub(r'(?i)\bfor\b[^\n]*', lambda m: re.sub(r'%[A-Za-z]\b', '', m.group(0)), command)
            stripped_vars = re.sub(r'%%|%[A-Za-z_][A-Za-z0-9_]*(?::[^%\n]+)?%|%~[a-zA-Z]*[0-9]|%[0-9*]', '', cmd_no_for_vars)
            if '%' in stripped_vars:
                notes.append('In multiline cmd scripts, a lone "%" (like %s or 50%) is stripped by batch parsing; double it as "%%" for a literal "%".')
            # In a multi-line .cmd batch file, invoking another .cmd/.bat without `call` transfers
            # control and silently skips all subsequent lines.
            ml_lines = [ln.strip() for ln in command.replace('\r\n', '\n').replace('\r', '\n').split('\n') if ln.strip()]
            if any(re.match(r'(?i)^@?(?!call\b)(?:"[^"]+\.(?:cmd|bat)"|[^\s&|]+\.(?:cmd|bat))(?:\s|$)', ln)
                   for ln in ml_lines[:-1]):
                notes.append('In multiline cmd scripts, invoke .cmd/.bat files with "call script.cmd" or cmd will skip all following lines.')
    elif shell in ('powershell', 'pwsh'):
        ps_no_here = re.sub(r"(?ms)@'\r?\n.*?\r?\n'@|@\"\r?\n.*?\r?\n\"@|<#[\s\S]*?#>", "''", command)
        ps_no_quotes = re.sub(r"'[^'\n]*'", "''", _outside_double_quotes(ps_no_here))
        ps_no_comments = re.sub(r'(?m)#[^\n]*$', '', ps_no_quotes)
        if shell == 'powershell' and re.search(r'&&|\|\|', ps_no_comments):
            notes.append('Windows PowerShell 5.1 has no && or ||: use ; or if ($?) { next-command }.')
        if (not interactive
                and re.search(r'(?i)\b(?:Read-Host|Get-Credential)\b',
                              re.sub(r'(?i)\b(?:Get-Help|Get-Command)\s+(?:-[A-Za-z]+\s+\S+\s+)*(?:Read-Host|Get-Credential)\b', '', ps_no_comments))):
            notes.append('Non-interactive shell: Read-Host and Get-Credential fail or hang without keyboard input (pipes are ignored); pass values as arguments or env vars.')
        if re.search(r'<<-?\s*[\'"]?[A-Za-z_]\w*[\'"]?\s*$', ps_no_comments, re.M):
            notes.append('PowerShell has no bash heredoc (<<EOF); use here-strings (@\' ... \'@) instead.')
        ps_plain = ps_no_comments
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
        if re.search(r'(?im)(?:^|[;\n])\s*where\s+[A-Za-z0-9_.\-]+(?:\s|$)', ps_plain):
            notes.append('In PowerShell, "where" is an alias for Where-Object (not where.exe) and prints nothing '
                         'without pipeline input: use where.exe NAME or Get-Command NAME.')
        if shell == 'powershell' and re.search(r'(?i)\bConvertFrom-Json\b[^|\n]*\|\s*(?:(?:Where-Object|where|ForEach-Object|foreach|Select-Object|select)\b|[?%](?=\s|\{))', ps_plain):
            notes.append('In Windows PowerShell 5.1, ConvertFrom-Json emits a JSON array as a single pipeline object: '
                         'wrap it as (Get-Content ... -Raw | ConvertFrom-Json) | Where-Object ... to filter items.')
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
    In Full-PC mode, when PowerShell 7 (pwsh) is installed, both 'pwsh' and 'powershell' resolve to
    'pwsh' so the model always uses PowerShell 7 instead of legacy Windows PowerShell 5.1."""
    shell = str(mode or 'cmd').strip().lower()
    if shell == 'cmd':
        return 'cmd'
    if shell == 'powershell':
        if full_access and pwsh_executable():
            return 'pwsh'
        return 'powershell'
    if shell == 'pwsh':
        if not full_access:
            raise ValueError("shell='pwsh' is not available in Sandbox; use shell='cmd' (default) or shell='powershell'.")
        if not pwsh_executable():
            raise ValueError("pwsh (PowerShell 7) is not installed on this PC; use shell='powershell' (5.1; use ';') or shell='cmd'.")
        return 'pwsh'
    raise ValueError("shell must be cmd, powershell, or pwsh.")


_SANDBOX_ESCALATION_RE = re.compile(
    r'(?i)(?:'
    r'winerror\s+10013|errno\s+10013|wsaacces|'
    r'winerror\s+10061|errno\s+10061|wsaeconnrefused|econnrefused|connectionrefusederror|'
    r'errno\s+11001|getaddrinfo\s+failed|could\s+not\s+resolve\s+host|'
    r'remote\s+name\s+could\s+not\s+be\s+resolved|could\s+not\s+find\s+host|'
    r'no\s+such\s+host\s+is\s+known|failed\s+to\s+connect\s+to|'
    r"couldn't\s+connect\s+to\s+server|connection\s+with\s+the\s+server\s+could\s+not\s+be\s+established|"
    r'name\s+or\s+service\s+not\s+known|enotfound|eai_again|'
    r'network\s+is\s+unreachable|permission\s+denied\s+(?:for|on|creating|opening|connecting)\s+.*socket|socket.*permission\s+denied|'
    r'an\s+attempt\s+was\s+made\s+to\s+access\s+a\s+socket|'
    r'failed\s+to\s+establish\s+a\s+new\s+connection|'
    r'unable\s+to\s+connect\s+to\s+the\s+remote\s+server|'
    r'no\s+connection\s+could\s+be\s+made\s+because\s+the\s+target\s+machine\s+actively\s+refused\s+it|'
    r'urlopen\s+error\s+timed\s+out|timeouterror:\s*timed\s+out|socket\.timeout|'
    r'npm\s+err!\s+network|temporary\s+failure\s+in\s+name\s+resolution'
    r')'
)


def needs_sandbox_escalation(text):
    """True when a Sandbox shell failure clearly indicates a container/network restriction,
    not a syntax mistake, unit-test assertion, or Python-under-PowerShell hint."""
    body = str(text or '')
    if not body:
        return False
    if 're-send this command with shell="cmd"' in body.lower():
        return False
    if re.search(r'(?m)^\s*(?:E\s+AssertionError:|AssertionError:|FAILED\s+(?:\S*test_|tests[/\\]))', body):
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


def failure_hint(command, output, timed_out=False, sandboxed=False, allow_background=True, persistent=False, interactive=False, shell=None):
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
    if stripped.startswith('```') or (('\n' not in stripped) and re.match(r'^[$>#]\s', stripped)):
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
    if (shell != 'cmd'
            and re.search(r'ParserError|Unexpected token|Token inesperado|missing the terminator|Falta la cadena', text, re.I)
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
        if name == 'wmic':
            return ('\n[hint] `wmic` was removed on Windows 11. Use PowerShell `Get-CimInstance` instead '
                    '(e.g. `Get-CimInstance Win32_OperatingSystem`, `Get-CimInstance Win32_Processor`).')
        if (re.search(r'(?i)(?<!\^)(?<!&)&(?!&)\s*' + re.escape(name) + r'\b', stripped)
                and not re.search(r'(?i)\bcmd(?:\.exe)?\s+/c\s+"', stripped)
                and re.search(r'(?i)(?:https?://\S*&|\becho\b[^&]*&|\bset\s+\S*&)', stripped)):
            return ('\n[hint] Unescaped "&" in cmd splits the command and tried to run `%s` as a separate command. '
                    'Escape "&" as "^&" or wrap the text in double quotes.' % name)
        if name in UNIX_EQUIVALENTS:
            return '\n[hint] `%s` is a Linux command; on this Windows PC use %s.' % (name, UNIX_EQUIVALENTS[name])
        if match.group('name') and re.fullmatch(
                r'(?:get|set|new|remove|read|write|start|stop|select|invoke|test|format|out|convertto|convertfrom|'
                r'export|import|copy|move|rename|clear|add|join|split|resolve|measure|sort|where|foreach|compare|'
                r'group|update|enable|disable|restart|wait|enter|exit|push|pop|tee|register|unregister|show|send|'
                r'receive|grant|revoke|protect|unprotect|install|uninstall|find|save|publish|debug|trace|watch|'
                r'mount|dismount|lock|unlock|optimize|repair|reset|resume|suspend|switch|use)-[a-z][a-z0-9]+', name):
            return ('\n[hint] `%s` is a PowerShell cmdlet, not a cmd.exe command. '
                    'Re-run with shell="powershell" or shell="pwsh".' % name)
        if match.group('ps') or match.group('pses'):
            return ('\n[hint] `%s` is not recognized in PowerShell. Check with `Get-Command %s`; do not guess other names.'
                    % (name, name))
        return ('\n[hint] `%s` is not installed or not on PATH. Check with `where %s`; do not guess other names.'
                % (name, name))
    if _GIT_AUTH.search(text) and (
            re.search(r'(?i)\bgit(?:\.exe)?\b', command or '')
            or re.search(r'(?i)could not read Username|terminal prompts disabled|fatal:\s*Authentication failed|github\.com|gitlab\.com', text)):
        return ('\n[hint] Git needs credentials and cannot ask for them here (no keyboard, no login window). Use a public '
                'URL, or ask the user to sign in to Git first.')
    if re.search(r'Input redirection is not supported|No es compatible la redirecci[oó]n de entradas', text, re.I):
        return ('\n[hint] `timeout /t` fails without an interactive console (stdin redirected). '
                'Use `ping -n <seconds+1> 127.0.0.1 >nul` in cmd, `Start-Sleep -Seconds N` in PowerShell, or run with `pty=true`.')
    if re.search(r'(?i)\bfindstr\b', stripped) and any(ord(ch) > 127 for ch in stripped) and not text.strip():
        return ('\n[hint] `findstr` searches ANSI/OEM bytes and misses UTF-8 accented/Unicode characters. '
                'Use PowerShell `Select-String` or `pc__fs_search` instead.')
    # cmd's own prompts (set /p, pause, choice) fail silently with no keyboard: only the prompt text was printed.
    if _NO_STDIN.search(text) or (not interactive and re.search(r'(?im)(^\s*|[&|(]\s*)(set\s+/p\b|pause\b|choice\b)', stripped)):
        if persistent:
            return ('\n[hint] This command needs a real console/TTY (e.g. pause, choice, ReadKey, timeout /t). '
                    'Run it in a ConPTY session with pty=true (action="start", pty=true), or pass non-interactive flags.')
        return ('\n[hint] Commands run non-interactively without keyboard input. For interactive prompts or TTY tools '
                '(ReadKey, timeout /t, choice, REPLs), use persistent=true with pty=true (Full-PC), pass input="...", '
                'or pass non-interactive flags (e.g. --yes / -y).')
    if re.search(r'(?i)\brobocopy(?:\.exe)?\b', stripped):
        return ('\n[hint] robocopy uses exit codes 0-7 for success (1 = files copied cleanly); '
                'only exit codes >= 8 indicate failure.')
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
    command = _batch_for_variables(command.replace('\r\n', '\n').replace('\r', '\n'))
    lines = command.strip('\n').split('\n')
    return '@echo off\r\n"%SystemRoot%\\System32\\chcp.com" 65001 <nul >nul 2>nul\r\n@cmd /c exit 0\r\n' + '\r\n'.join(lines) + '\r\nexit /b %errorlevel%\r\n'


def fit_output(result, limit, save, saved_label='full output saved'):
    """Keep a long result readable: its beginning and its end (where errors are), and the whole text saved
    to a file the model can read (`save(text)` returns the relative path, or None)."""
    if isinstance(result, str) and any(0xD800 <= ord(ch) <= 0xDFFF for ch in result):
        result = result.encode('utf-16-le', 'surrogatepass').decode('utf-16-le', 'replace')
    if len(result) <= limit:
        return result
    path = save(result)
    where = ('%s at %s: read it with fs_read (whole, or line/end_line) or search it with fs_search; '
             'for files beyond those tools\' size limits, read the saved file in ranges with the terminal'
             % (saved_label, path)
             if path else 'redirect the output to a file (command > out.txt) and read it with fs_read')
    marker_sample = f'\n[... {len(result)} characters omitted; {where} ...]\n'
    marker_budget = len(marker_sample)
    available = max(0, limit - marker_budget)
    if available < 40:
        compact_where = f'{saved_label} at {path}' if path else 'truncated'
        compact_marker = f'\n[... {len(result)} chars omitted; {compact_where} ...]\n'
        compact_avail = limit - len(compact_marker)
        if compact_avail >= 20:
            head = int(compact_avail * 0.38)
            tail = compact_avail - head
            omitted = max(0, len(result) - head - tail)
            marker = f'\n[... {omitted} chars omitted; {compact_where} ...]\n'
            return result[:head] + marker + (result[-tail:] if tail else '')
        if len(compact_marker) <= limit:
            return compact_marker
        minimal = f'[... {len(result)} chars omitted ...]'
        if len(minimal) <= limit:
            return minimal
        return (result[:max(0, limit - 3)] + '...') if limit >= 3 else result[:max(0, limit)]
    head = int(available * 0.38)
    tail = available - head
    omitted = max(0, len(result) - head - tail)
    marker = f'\n[... {omitted} characters omitted; {where} ...]\n'
    return result[:head] + marker + (result[-tail:] if tail else '')


def _try_decode_utf16_semitic_no_bom(data):
    """Decode BOM-less UTF-16LE/BE streams whose high bytes are low control bytes
    (0x01 Latin Extended-A, 0x03 Greek, 0x04 Cyrillic, 0x05 Hebrew, 0x06 Arabic, plus 0x00 ASCII).
    Never matches ASCII, UTF-8, or European CP1252/OEM text (which never carry 0x01/0x03-0x06 on every alternate byte)."""
    if len(data) < 4 or len(data) % 2 != 0:
        return None
    pairs = len(data) // 2
    low_hi_set = (0x01, 0x03, 0x04, 0x05, 0x06)
    allowed_hi = (0x00, 0x01, 0x03, 0x04, 0x05, 0x06)
    for enc, hi_bytes in (('utf-16-le', data[1::2]), ('utf-16-be', data[0::2])):
        non_zero_hi = sum(1 for b in hi_bytes if b in low_hi_set)
        if non_zero_hi < 2:
            continue
        ok_hi = sum(1 for b in hi_bytes if b in allowed_hi)
        if ok_hi < 0.8 * pairs:
            continue
        try:
            txt = data.decode(enc)
        except UnicodeDecodeError:
            continue
        if '\x00' not in txt and sum(ch.isprintable() or ch in '\r\n\t' for ch in txt) >= 0.9 * max(1, len(txt)):
            return txt.lstrip('\ufeff')
    return None


def _decode_text_line(line):
    u16 = _try_decode_utf16_semitic_no_bom(line)
    if u16 is not None:
        return u16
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
    """Decode mixed UTF-8 + UTF-16LE/BE streams (e.g. `git --version & wsl -l -v`, or pwsh `wsl -l -v | Out-String`).
    Returns None unless every NUL-bearing line is valid UTF-16 text and no binary control bytes are present."""
    # Determine UTF-16 endianness from the NUL-bearing tail (after any leading UTF-8 line) so
    # UTF-16BE CRLF followed by BE-ASCII (`00 0D 00 0A 00 56`) never mis-matches LE CRLF (`0D 00 0A 00`).
    first_nl = data.find(b'\n')
    tail = data[first_nl + 1:] if (first_nl >= 0 and b'\x00' not in data[:first_nl]) else data
    is_be = (b'\x00\r\x00\n' in tail and tail[0::2].count(0) > tail[1::2].count(0))
    sep = rb'\x00\r\x00\n|\r\n|\n' if is_be else rb'\r\x00\n\x00|\r\n|\n'
    parts = re.split(sep, data)
    out_lines = []
    saw_utf16 = False
    for part in parts:
        # pwsh Out-String / LF-only UTF-16LE or BE splits can leave a stray leading or trailing NUL byte.
        if len(part) % 2 == 1:
            if part.startswith(b'\x00'):
                part = part[1:]
            elif part.endswith(b'\x00'):
                part = part[:-1]
        if not part:
            out_lines.append('')
            continue
        u16_sem = _try_decode_utf16_semitic_no_bom(part)
        if u16_sem is not None:
            saw_utf16 = True
            out_lines.append(u16_sem)
            continue
        if b'\x00' not in part:
            if any(1 <= byte < 8 or byte in (11, 12) or 14 <= byte < 27 or 28 <= byte < 32 for byte in part[:65536]):
                return None
            out_lines.append(_decode_text_line(part))
            continue
        if len(part) % 2 == 0 and part.count(b'\x00') * 3 >= len(part):
            enc = 'utf-16-be' if part[0::2].count(0) > part[1::2].count(0) else 'utf-16-le'
            try:
                txt = part.decode(enc)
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
    if data[:2] in (b'\xff\xfe', b'\xfe\xff'):
        if len(data) == 2:
            return ''
        even_end = len(data) - (len(data) % 2)
        try:
            decoded = data[:even_end].decode('utf-16', errors='replace')
            if not decoded or sum(ch.isprintable() or ch in '\r\n\t' for ch in decoded) >= 0.9 * len(decoded):
                return decoded.lstrip('\ufeff')
        except UnicodeDecodeError:
            pass
    # Pure BOM-less UTF-16LE/BE with aligned UTF-16 newlines (check before mixed decoder so a
    # pure CJK/Cyrillic UTF-16 stream followed by an ASCII line is not split as UTF-8 + UTF-16).
    if len(data) >= 6 and len(data) % 2 == 0 and b'\x00' in data:
        le_nl = any(data[i:i + 2] == b'\n\x00' for i in range(0, len(data), 2))
        be_nl = any(data[i:i + 2] == b'\x00\n' for i in range(0, len(data), 2))
        if le_nl != be_nl:
            enc = 'utf-16-be' if be_nl else 'utf-16-le'
            try:
                decoded = data.decode(enc)
                if ('\x00' not in decoded
                        and not any(0xD800 <= ord(ch) <= 0xF8FF for ch in decoded)
                        and sum(ch.isprintable() or ch in '\r\n\t' for ch in decoded) >= 0.95 * max(1, len(decoded))):
                    # Avoid hijacking mixed streams whose first line is plain ASCII/UTF-8.
                    first_nl = data.find(b'\n')
                    prefix_is_ascii = (
                        first_nl > 0 and b'\x00' not in data[:first_nl]
                        and all(b in (9, 13) or 32 <= b <= 126 for b in data[:first_nl])
                        and any(65 <= b <= 122 for b in data[:first_nl])
                        and (b' ' in data[:first_nl] or b'\r' in data[:first_nl] or first_nl >= 6)
                    )
                    if not prefix_is_ascii:
                        return decoded.lstrip('\ufeff')
            except UnicodeDecodeError:
                pass
    # Check mixed UTF-8 + UTF-16 before whole-stream UTF-16 when a stream starts with a NUL-free
    # UTF-8 line (otherwise even-length UTF-8 prefixes + long UTF-16 tails get decoded as pure UTF-16).
    if b'\x00' in data:
        first_nl = data.find(b'\n')
        if first_nl > 0 and b'\x00' not in data[:first_nl]:
            mixed = _decode_mixed_utf16(data)
            if mixed is not None:
                return mixed
    if data.count(b'\x00') * 3 > len(data):
        # UTF-16 without BOM: NULs at odd offsets -> UTF-16LE; NULs at even offsets -> UTF-16BE.
        if data[:2] in (b'\xff\xfe', b'\xfe\xff'):
            enc = 'utf-16'
        else:
            even_nuls = data[0::2].count(0)
            odd_nuls = data[1::2].count(0)
            enc = 'utf-16-be' if even_nuls > odd_nuls else 'utf-16-le'
        if len(data) % 2 == 0:
            try:
                decoded = data.decode(enc)
                if '\x00' not in decoded and sum(ch.isprintable() or ch in '\r\n\t' for ch in decoded) >= 0.9 * max(1, len(decoded)):
                    return decoded.lstrip('\ufeff')
            except UnicodeDecodeError:
                pass
    # Pure BOM-less UTF-16LE/BE with UTF-16 CRLF or LF (handles CJK/Cyrillic/Greek/etc. without NUL-heavy ASCII).
    has_u16_le_nl = (b'\r\x00\n\x00' in data or b'\n\x00' in data)
    has_u16_be_nl = (b'\x00\r\x00\n' in data or b'\x00\n' in data)
    if len(data) >= 6 and len(data) % 2 == 0 and (has_u16_le_nl or has_u16_be_nl):
        first_nl2 = data.find(b'\n')
        prefix_is_ascii2 = (
            first_nl2 > 0 and b'\x00' not in data[:first_nl2]
            and all(b in (9, 13) or 32 <= b <= 126 for b in data[:first_nl2])
            and any(65 <= b <= 122 for b in data[:first_nl2])
            and (b' ' in data[:first_nl2] or b'\r' in data[:first_nl2] or first_nl2 >= 6)
        )
        if not prefix_is_ascii2:
            enc = 'utf-16-be' if (has_u16_be_nl and not has_u16_le_nl) else 'utf-16-le'
            try:
                decoded = data.decode(enc)
                if ('\x00' not in decoded
                        and not any(0xD800 <= ord(ch) <= 0xF8FF for ch in decoded)
                        and sum(ch.isprintable() or ch in '\r\n\t' for ch in decoded) >= 0.95 * max(1, len(decoded))):
                    return decoded.lstrip('\ufeff')
            except UnicodeDecodeError:
                pass
    u16_semitic = _try_decode_utf16_semitic_no_bom(data)
    if u16_semitic is not None:
        return u16_semitic
    if b'\x00' in data:
        mixed = _decode_mixed_utf16(data)
        if mixed is not None:
            return mixed
    if data.startswith(b'\xef\xbb\xbf'):
        data = data[3:]
    sample = data[:65536]
    # Not counted: tab, line breaks, form-feed (`cls`), backspace (spinners) and ESC (colour codes, removed later by clean()).
    control = sum(1 for byte in sample if byte < 8 or byte == 11 or 14 <= byte < 27 or 28 <= byte < 32)
    is_magic_binary = data.startswith((b'\x89PNG', b'\xff\xd8\xff', b'\x1f\x8b', b'\x7fELF'))
    if (is_magic_binary or (b'\x00' in sample)
            or (len(data) >= 64 and control > 0.1 * len(sample))
            or (8 <= len(data) < 64 and control > 0.25 * len(sample))
            or (1 <= len(data) < 8 and control > 0.5 * len(sample))):
        # `type image.png` and the like: bytes that are not text only fill the context with symbols.
        return ('[binary output: %d bytes not shown; it is not text. Read files with fs_read/doc_read, or convert '
                'the output to text first.]' % len(data))
    try:
        return data.decode('utf-8').lstrip('\ufeff')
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
