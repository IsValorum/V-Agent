"""User- and agent-operated console with persistent multi-tab PowerShell / pwsh / cmd sessions,
dual Structured + native Windows ConPTY modes, live cwd & duration tracking, interactive stdin
& control signals, smart tab completion, delta SSE streaming, and instant change notifications."""
import codecs
import collections
import functools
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
    "if($PSVersionTable.PSVersion.Major -lt 6){chcp 65001 | Out-Null};"
    "[Console]::InputEncoding=[System.Text.UTF8Encoding]::new($false);"
    "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false);"
    "$OutputEncoding=[Console]::OutputEncoding;"
    "if($PSVersionTable.PSVersion.Major -lt 6){$PSDefaultParameterValues['Get-Content:Encoding']='utf8';$PSDefaultParameterValues['Out-File:Encoding']='utf8';$PSDefaultParameterValues['Set-Content:Encoding']='utf8';$PSDefaultParameterValues['Add-Content:Encoding']='utf8';$PSDefaultParameterValues['Select-String:Encoding']='utf8'};"
    "[System.Threading.Thread]::CurrentThread.CurrentUICulture='en-US';"
    "function prompt { $__ok=$?; [System.Threading.Thread]::CurrentThread.CurrentUICulture='en-US'; "
    "$__ecnt=$Error.Count; $__prev_ecnt=if(Test-Path Variable:global:__VA_ERR_CNT){$global:__VA_ERR_CNT}else{0}; "
    "$global:__VA_ERR_CNT=$__ecnt; "
    "if($__ok -and $__ecnt -gt $__prev_ecnt -and $__ecnt -gt 0 -and ($Error[0] -is [System.Management.Automation.ParseException] -or $Error[0].Exception -is [System.Management.Automation.ParseException])){$__ok=$false}; "
    "$__lec=if(Test-Path Variable:LASTEXITCODE){$LASTEXITCODE}else{$null}; "
    "$__prev=if(Test-Path Variable:global:__VA_LAST_EXIT){$global:__VA_LAST_EXIT}else{$null}; "
    "$__use_native=$__lec -and (($null -eq $__prev) -or ($__lec -ne $__prev)); "
    "if(-not $__ok -and $__lec -and -not $__use_native){ "
    "try { $__h=Get-History -Count 1; if($__h){ $__t=$null; $__e=$null; "
    "$__ast=[System.Management.Automation.Language.Parser]::ParseInput($__h.CommandLine,[ref]$__t,[ref]$__e); "
    "foreach($__c in $__ast.FindAll({param($a) $a -is [System.Management.Automation.Language.CommandAst]},$true)){ "
    "if($__c.InvocationOperator -eq 'DotSource'){continue}; $__n=$__c.GetCommandName(); if($__n){ "
    "$__g=Get-Command $__n -ErrorAction SilentlyContinue; "
    "if($__g -and $__g.CommandType -eq 'Application'){ $__use_native=$true; break } } } } } catch {} }; "
    "$__ec=if($__ok){0}elseif($__use_native -and $__lec){$__lec}else{1}; "
    "$global:__VA_LAST_EXIT=$__lec; "
    "$__p=(Get-Location).ProviderPath; "
    "[Console]::Write([char]27+']9;9;'+$__p+[char]7+[char]27+']133;D;__VA_NONCE__;'+$__ec+[char]7); "
    "'PS '+$__p+'> ' }"
)


def _ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def _console_lifecycle_operation(method):
    """Serialize session replacement/teardown per console tab (start/restart/warm/close)."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lifecycle_lock:
            return method(self, *args, **kwargs)
    return wrapper


def _ps_skip_ws_comments(text, pos):
    n = len(text)
    while pos < n:
        if text[pos] in ' \t\r\n':
            pos += 1
            continue
        if text.startswith('<#', pos):
            end = text.find('#>', pos + 2)
            pos = n if end < 0 else end + 2
            continue
        if text[pos] == '#':
            end = text.find('\n', pos)
            pos = n if end < 0 else end + 1
            continue
        break
    return pos


def _ps_skip_group(text, pos, opener, closer):
    """End offset of a balanced ( ... ) or [ ... ] group, respecting PowerShell quotes/comments."""
    n, depth, quote = len(text), 0, ''
    while pos < n:
        ch = text[pos]
        if quote:
            if quote == '"' and ch == '`':
                pos += 2
                continue
            if ch == quote:
                if pos + 1 < n and text[pos + 1] == quote:
                    pos += 2
                    continue
                quote = ''
            pos += 1
            continue
        if ch in ('"', "'"):
            quote = ch
            pos += 1
            continue
        if ch == '@' and pos + 1 < n and text[pos + 1] in ('"', "'"):
            # PowerShell here-string: runs to a line starting with '@ or "@. Its contents
            # are literal even if they contain quotes, parentheses or ')' characters.
            end_quote = text[pos + 1]
            line_end = text.find('\n', pos + 2)
            if line_end < 0:
                return None
            closing = re.search(r'(?m)^' + re.escape(end_quote) + '@', text[line_end + 1:])
            if not closing:
                return None
            pos = line_end + 1 + closing.end()
            continue
        if ch == '#':
            if text.startswith('<#', pos):
                end = text.find('#>', pos + 2)
                pos = n if end < 0 else end + 2
            else:
                end = text.find('\n', pos)
                pos = n if end < 0 else end + 1
            continue
        if ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return pos + 1
        pos += 1
    return None


def _cmd_rewrite_bare_exit(body):
    """Neutralize bare `exit` commands in cmd scripts/lines without touching quoted text or arguments.

    Returns (rewritten_body, has_exit_verb), where `has_exit_verb` is True whenever `exit` (with or
    without `/b`) appears as an actual cmd command verb, so single-line `exit N` / `exit /b N` in
    PTY mode is routed through a temporary .cmd wrapper instead of killing the persistent cmd.exe.
    """
    has_exit = False

    def _split_cmd_ops(line):
        """Split a cmd line on unquoted, unescaped &, &&, |, || while keeping separators."""
        parts = []
        buf = []
        in_dq = False
        i = 0
        n = len(line)
        while i < n:
            ch = line[i]
            if ch == '^' and not in_dq and i + 1 < n:
                buf.append(line[i:i + 2])
                i += 2
                continue
            if ch == '"':
                in_dq = not in_dq
                buf.append(ch)
                i += 1
                continue
            if not in_dq and ch in ('&', '|'):
                parts.append(('seg', ''.join(buf)))
                buf = []
                if i + 1 < n and line[i + 1] == ch:
                    parts.append(('op', line[i:i + 2]))
                    i += 2
                else:
                    parts.append(('op', ch))
                    i += 1
                continue
            buf.append(ch)
            i += 1
        parts.append(('seg', ''.join(buf)))
        return parts

    def _find_matching_paren(text, open_idx, track_single_quotes=False):
        depth = 0
        in_dq = False
        in_sq = False
        i = open_idx
        n = len(text)
        while i < n:
            ch = text[i]
            if ch == '^' and not in_dq and not in_sq and i + 1 < n:
                i += 2
                continue
            if ch == '"' and not in_sq:
                in_dq = not in_dq
            elif track_single_quotes and ch == "'" and not in_dq:
                in_sq = not in_sq
            elif not in_dq and not in_sq:
                if ch == '(':
                    depth += 1
                elif ch == ')':
                    depth -= 1
                    if depth == 0:
                        return i
            i += 1
        return -1

    def _process_segment(seg):
        nonlocal has_exit
        pos = 0
        n = len(seg)
        while pos < n:
            # Skip whitespace and leading `@`
            while pos < n and seg[pos] in ' \t':
                pos += 1
            if pos < n and seg[pos] == '@':
                pos += 1
                while pos < n and seg[pos] in ' \t':
                    pos += 1
            if pos >= n:
                return seg
            # Parenthesized command block at verb position: e.g. `(exit 5)` or `(echo ok) else exit 5`
            if seg[pos] == '(':
                close_idx = _find_matching_paren(seg, pos)
                if close_idx >= 0:
                    inner = _process_line(seg[pos + 1:close_idx])
                    after = _process_segment(seg[close_idx + 1:])
                    return seg[:pos + 1] + inner + ')' + after
                pos += 1
                continue
            rest = seg[pos:]
            # `else` prefix
            m_else = re.match(r'(?i)else(?=[ \t(])', rest)
            if m_else:
                pos += m_else.end()
                continue
            # `for ... do ` prefix (handles /d, /r, /l, /f "..." %i in (...) do)
            m_for = re.match(r'(?i)for\b', rest)
            if m_for:
                # Find `in (` then matching `)` (respecting `'...'` in `for /f`) then `do`
                m_in = re.search(r'(?i)\bin[ \t]*\(', rest)
                if m_in:
                    in_close = _find_matching_paren(rest, m_in.end() - 1, track_single_quotes=True)
                    if in_close >= 0:
                        m_do = re.match(r'(?i)[ \t]*do(?=[ \t(])', rest[in_close + 1:])
                        if m_do:
                            pos += in_close + 1 + m_do.end()
                            continue
            # `if [/i] [not] <condition> ` prefix
            m_if = re.match(
                r'(?i)if\b(?:[ \t]+/i\b)?(?:[ \t]+not\b)?[ \t]+'
                r'(?:errorlevel[ \t]+\S+|exist[ \t]+(?:"[^"]*"|\S+)|defined[ \t]+\S+|cmdextversion[ \t]+\S+|'
                r'(?:"[^"]*"|[^\s=]+)[ \t]*(?:==|[ \t]+(?:equ|neq|lss|leq|gtr|geq)[ \t]+)[ \t]*(?:"[^"]*"|\S+))'
                r'(?=[ \t(])',
                rest,
            )
            if m_if:
                pos += m_if.end()
                continue
            # `call exit ...` prefix (in cmd, `call exit N` still terminates cmd.exe)
            m_call_exit = re.match(r'(?i)call[ \t]+(?=exit(?=(?:[ \t]|$|\(|/|>[&]?)))', rest)
            if m_call_exit:
                pos += m_call_exit.end()
                continue
            # Check actual command verb at `pos` (including `exit/b` and `exit>nul`)
            m_exit = re.match(r'(?i)exit(?=(?:[ \t]|$|\(|/|>[&]?))', rest)
            if m_exit:
                has_exit = True
                after_exit = rest[m_exit.end():]
                if re.match(r'(?i)[ \t]*/b(?=[ \t]|$|>)', after_exit):
                    return seg
                m_paren = re.match(r'\(([^)\r\n]*)\)', after_exit)
                if m_paren:
                    inner_arg = m_paren.group(1).strip()
                    rep = f'exit /b {inner_arg}' if inner_arg else 'exit /b'
                    return seg[:pos] + rep + after_exit[m_paren.end():]
                return seg[:pos] + 'exit /b' + after_exit
            # Any other command verb (echo, findstr, rem, ::, python, ...): leave untouched.
            return seg
        return seg

    def _process_line(line):
        out = []
        for kind, chunk in _split_cmd_ops(line):
            out.append(_process_segment(chunk) if kind == 'seg' else chunk)
        return ''.join(out)

    lines = body.splitlines(True)
    if not lines:
        return body, False
    rebuilt = []
    for raw_line in lines:
        if raw_line.endswith('\r\n'):
            core, eol = raw_line[:-2], '\r\n'
        elif raw_line.endswith('\n'):
            core, eol = raw_line[:-1], '\n'
        else:
            core, eol = raw_line, ''
        rebuilt.append(_process_line(core) + eol)
    return ''.join(rebuilt), has_exit


def _ps_script_for_console(body_text):
    """Keep automatic path variables empty, as they are at the interactive prompt.

    Multi-line console commands run from a temporary .ps1. Without this, $PSScriptRoot,
    $PSCommandPath and $MyInvocation expose that internal file instead of the interactive
    values. Insert after using statements and a possible top-level param(...) block, which
    must stay first in a PowerShell script.
    """
    text = str(body_text).replace('\r\n', '\n').replace('\r', '\n')
    pos = _ps_skip_ws_comments(text, 1 if text.startswith('\ufeff') else 0)
    while True:
        match = re.match(r'(?i)using\s+(?:namespace|module|assembly)\b[^\n]*(?:\n|$)', text[pos:])
        if not match:
            break
        pos = _ps_skip_ws_comments(text, pos + match.end())
    if pos < len(text) and text[pos] == '[':
        # Could be an attribute before param(...) or a type literal starting a statement
        # ([int]::Parse(...)). Injecting before it is only safe when we can prove it is an
        # attribute, so leave ambiguous scripts untouched instead of corrupting them.
        return text
    if re.match(r'(?i)(begin|process|end|clean|dynamicparam)\b', text[pos:]):
        return text
    insert_at = pos
    param = re.match(r'(?i)param\s*\(', text[pos:])
    if param:
        group_end = _ps_skip_group(text, pos + param.end() - 1, '(', ')')
        if group_end is not None:
            after = _ps_skip_ws_comments(text, group_end)
            if re.match(r'(?i)(begin|process|end|clean|dynamicparam)\b', text[after:]):
                return text
            insert_at = group_end
        # An unparsable param header is left alone rather than injecting code before it.
        else:
            return text
    cleanup = ('\n$PSScriptRoot = $null\n$PSCommandPath = $null\n$MyInvocation = $null\n')
    return text[:insert_at] + cleanup + text[insert_at:]


def _ps_has_named_blocks(script):
    """True for advanced scripts with top-level begin/process/end/dynamicparam blocks."""
    text = str(script or '').replace('\r\n', '\n').replace('\r', '\n')
    n = len(text)
    pos = 0
    depth = 0
    paren_depth = 0
    quote = ''
    line_start = True
    line_continued = False
    while pos < n:
        ch = text[pos]
        if quote:
            if quote == '"' and ch == '`':
                pos += 2
                continue
            if ch == quote:
                if pos + 1 < n and text[pos + 1] == quote:
                    pos += 2
                    continue
                quote = ''
            if ch == '\n':
                line_start = True
                line_continued = False
            pos += 1
            continue
        if ch == '@' and pos + 1 < n and text[pos + 1] in ('"', "'"):
            end_quote = text[pos + 1]
            line_end = text.find('\n', pos + 2)
            if line_end < 0:
                break
            closing = re.search(r'(?m)^' + re.escape(end_quote) + '@', text[line_end + 1:])
            if not closing:
                break
            pos = line_end + 1 + closing.end()
            line_start = False
            line_continued = False
            continue
        if ch == '<' and text.startswith('<#', pos):
            end = text.find('#>', pos + 2)
            pos = n if end < 0 else end + 2
            continue
        if ch == '#':
            end = text.find('\n', pos)
            pos = n if end < 0 else end + 1
            line_start = True
            line_continued = False
            continue
        if ch in ('"', "'"):
            quote = ch
            line_start = False
            line_continued = False
            pos += 1
            continue
        if ch == '`' and pos + 1 < n and text[pos + 1] in ('\n', ' ', '\t'):
            # Backtick line continuation: the next line continues the current statement.
            j = pos + 1
            while j < n and text[j] in ' \t':
                j += 1
            if j < n and text[j] == '\n':
                line_continued = True
                pos = j + 1
                line_start = False
                continue
        if ch == '\n':
            line_start = not line_continued
            line_continued = False
            pos += 1
            continue
        if ch in ' \t':
            pos += 1
            continue
        if ch == '{':
            depth += 1
            line_start = False
            line_continued = False
            pos += 1
            continue
        if ch == '}':
            depth = max(0, depth - 1)
            line_start = False
            line_continued = False
            pos += 1
            continue
        if ch == '(':
            paren_depth += 1
            line_start = False
            line_continued = False
            pos += 1
            continue
        if ch == ')':
            paren_depth = max(0, paren_depth - 1)
            line_start = False
            line_continued = False
            pos += 1
            continue
        if depth == 0 and paren_depth == 0:
            if line_start and re.match(r'(?i)(?:begin|process|end|clean|dynamicparam)\b', text[pos:]):
                return True
            if (pos == 0 or text[pos - 1] in ';}\n\r') and re.match(r'(?i)(?:begin|process|end|clean|dynamicparam)\s*\{', text[pos:]):
                return True
        line_start = False
        line_continued = False
        pos += 1
    return False


_PS_COMMON_NATIVE = {
    'cmd', 'cmd.exe', 'python', 'python.exe', 'py', 'node', 'node.exe', 'git', 'git.exe',
    'npm', 'npm.cmd', 'npx', 'npx.cmd', 'pwsh', 'pwsh.exe', 'powershell', 'powershell.exe',
    'ping', 'ping.exe', 'curl.exe', 'tar', 'ssh', 'scp', 'robocopy',
    'findstr', 'tasklist', 'taskkill', 'netstat', 'ipconfig', 'dotnet', 'java', 'javac',
    'cargo', 'rustc', 'nvcc', 'winget', 'choco', 'ffmpeg', 'ffprobe', 'sqlite3',
}
_PS_NON_NATIVE_ALIASES = {
    'echo', 'write-output', 'write-host', 'dir', 'ls', 'cd', 'chdir', 'type', 'cat', 'gc',
    'gci', 'select', 'sort', 'measure', 'where', 'foreach', 'select-object', 'sort-object',
    'where-object', 'foreach-object', 'out-string', 'out-file', 'set-location', 'get-location',
    'sls', 'ps', 'sleep', 'kill', 'cls', 'clear', 'pwd', 'rm', 'del', 'cp', 'copy', 'mv',
    'move', 'mkdir', 'md', 'rmdir', 'rd', 'gi', 'gp', 'sp', 'sc', 'ac', 'clc', 'gl', 'sl',
    'pushd', 'popd', 'ft', 'fl', 'fw', 'gm', 'gv', 'sv', 'rv', 'nv', 'gal', 'sal', 'h', 'r',
    'man', 'help', '%', '?',
}


def _ps_last_statement_text(line):
    """Tail after the last unquoted top-level semicolon, stripping trailing unquoted comments/semicolons."""
    quote = ''
    pieces = []
    start = 0
    index = 0
    end = len(line)
    while index < end:
        char = line[index]
        if quote:
            if quote == '"' and char == '`':
                index += 2
                continue
            if char == quote:
                if index + 1 < end and line[index + 1] == quote:
                    index += 2
                    continue
                quote = ''
        elif char in ('"', "'"):
            quote = char
        elif char == '#':
            end = index
            break
        elif char == ';':
            seg = line[start:index].strip()
            if seg:
                pieces.append(seg)
            start = index + 1
        index += 1
    tail = line[start:end].strip()
    if tail:
        pieces.append(tail)
    return pieces[-1] if pieces else ''


def _ps_last_pipe_segment(line):
    """Segment after the last unquoted top-level pipe character."""
    quote = ''
    start = 0
    index = 0
    n = len(line)
    while index < n:
        char = line[index]
        if quote:
            if quote == '"' and char == '`':
                index += 2
                continue
            if char == quote:
                if index + 1 < n and line[index + 1] == quote:
                    index += 2
                    continue
                quote = ''
        elif char in ('"', "'"):
            quote = char
        elif char == '|':
            start = index + 1
        index += 1
    return line[start:].strip()


def _ps_last_statement_kind(script):
    """Classify the final visible statement for the multi-line wrapper's exit code.

    A cmdlet error leaves an older native $LASTEXITCODE untouched, so the wrapper must not
    reuse that number; a native command's failed exit code is the natural code. Control-flow
    endings stay 'unknown' and use the change-based heuristic in the epilogue.
    """
    lines = []
    for raw in str(script or '').replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        stripped = raw.strip()
        if stripped and not stripped.startswith('#'):
            lines.append(stripped)
    if not lines:
        return 'unknown'
    line = _ps_last_pipe_segment(_ps_last_statement_text(lines[-1]))
    if not line or line[0] in '{}':
        return 'unknown'
    line = re.sub(r'^[&.]\s*', '', line)
    if re.match(r'^(?:if|elseif|else|foreach|for|while|do|switch|try|catch|finally|function|filter|param)\b',
                line, re.I):
        return 'unknown'
    # Assignment: the statement's outcome belongs to the right-hand side.
    assigned = re.match(r'^(?:\[[^\]]+\]\s*)?\$[A-Za-z_][\w:]*\s*=\s*(.+)$', line)
    if assigned:
        line = assigned.group(1).strip()
    match = re.match(r'^(?:"([^"]+)"|\'([^\']+)\'|([^\s]+))', line)
    token = next((group for group in match.groups() if group), '') if match else ''
    token = token.strip()
    if not token:
        return 'unknown'
    name = token.replace('"', '').replace("'", '').strip().lower()
    base = os.path.basename(name)
    if base == 'exit' or base in _PS_COMMON_NATIVE or base.endswith('.exe'):
        return 'native'
    if base == 'throw' or base in _PS_NON_NATIVE_ALIASES or re.match(r'^[a-z]+-[a-z]', base):
        return 'cmdlet'
    if '/' in name or '\\' in name:
        return 'native'
    return 'unknown'


def _ps_console_epilogue(body_text):
    kind = _ps_last_statement_kind(body_text)
    if kind == 'cmdlet':
        return '\nif (-not $?) { exit 1 }\n'
    if kind == 'native':
        return ('\nif (-not $?) { $__va_lec=(Get-Variable -Name LASTEXITCODE -ValueOnly '
                '-ErrorAction SilentlyContinue); if ($__va_lec) { exit $__va_lec }; exit 1 }\n')
    return ('\nif (-not $?) { '
            'if ($Error.Count -gt [int](Get-Variable -Name __VA_ERR0 -Scope Global -ValueOnly -ErrorAction SilentlyContinue)) { exit 1 }; '
            '$__va_lec=(Get-Variable -Name LASTEXITCODE -ValueOnly '
            '-ErrorAction SilentlyContinue); $__va_base=(Get-Variable -Name __VA_LAST_EXIT '
            '-Scope Global -ValueOnly -ErrorAction SilentlyContinue); if ($__va_lec -and '
            '($null -eq $__va_base -or $__va_lec -ne $__va_base)) { exit $__va_lec }; exit 1 }\n')


def _compact_echo_text(value):
    """Comparison form for echoed terminal text: ignore spaces/wraps and line-editor
    continuation backslashes (Python readline and PSReadLine insert them when wrapping input)."""
    return re.sub(r'[\s\\]+', '', str(value or ''))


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
        self._lifecycle_lock = threading.RLock()
        self._stdin_lock = threading.Lock()
        self._temp_dir = None
        self._disposed = False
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
        self._clear_epoch = 0
        self.started = None
        self.run_started = None
        self.duration_ms = None
        self.quiet = False
        self._temp_cmd = None
        self._stale_temps = []
        self._pty_script_wrapped = False
        self._pty_wrapper_path = None
        self._display_command = ''
        self._display_history = []
        self.run_output_truncated = False
        self._agent_read_pos = 0
        self._pty_read_pos = 0
        self._pty_read_chars = 0
        self._pty_read_main_snapshot = ''
        self._pty_read_alt_snapshot = ''
        self._pty_read_last_mode = 'main'
        self._pty_busy = False
        self._pty_start_prompt = 0
        self._pty_start_line = 0
        self._pty_last_cmd = ''
        # Echo of input typed into an already-running interactive program (not the original
        # command line): remembered so `wait_until` does not match the typed text itself.
        self._pty_input_echo_prefix = ''
        self._pty_input_echo_text = ''
        self._pty_input_echo_lines = []
        # Single-line stdin pre-fed with the command: its terminal echo (a prompt line plus the
        # value) must not satisfy `until` by itself.
        self._pty_prefed_echo_text = ''
        # Lossless per-command capture of scrolled PTY lines (the UI scrollback is bounded to
        # 3000 lines, which must not silently truncate the model's output or saved files).
        self._pty_capture_start = None
        self._pty_captured = collections.deque()
        # Position of the last `action=input` (line index for PTY, char offset for structured).
        # `wait_until` matches `until` only from here on, so old output or the typed input itself
        # cannot satisfy a wait for new output. `read_new_output` still reports all unread output.
        self._input_wait_floor = None
        self._input_wait_floor_chars = None
        self._pty_prompt_line = ''
        self._pty_command_prompt = ''
        self._pty_nested_shell = False
        self._pty_osc_lost = False
        self._pty_bytes = 0
        self.owner_workspace = None
        self.owner_id = None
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

    def _display_pty_ansi(self, ansi_text):
        """Replace historical temporary-file wrapper invocations with the user's commands."""
        text = str(ansi_text or '')
        if not text or not self._display_history:
            return text
        gap = r'(?:\x1b\[[0-9;?]*[A-Za-z]|[\s\\])*'
        compact_text = None
        for echo, display in self._display_history:
            if not echo or echo == display:
                continue
            if echo in text:
                text = text.replace(echo, display, 1)
                compact_text = None
                continue
            if compact_text is None:
                compact_text = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]|[\s\\]', '', text)
            compact_echo = re.sub(r'[\s\\]+', '', echo)
            if not compact_echo or compact_echo not in compact_text:
                continue
            pattern = gap.join(re.escape(char) for char in echo)
            new_text, count = re.subn(pattern, lambda _match, replacement=display: replacement, text, count=1)
            if count:
                text = new_text
                compact_text = None
        return text

    def snapshot(self, full=False):
        with self.lock:
            if self.mode == 'pty':
                pty_proc = self._pty
                alive = pty_proc is not None and pty_proc.poll() is None
                if self._pty_busy and alive and self._looks_like_lost_pty_prompt():
                    # The prompt was replaced without our OSC marker: the visible prompt is the
                    # only completion signal, so settle the command here (snapshots are polled).
                    self._finish_pty_command(None)
                    self._pty_osc_lost = True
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
                if alive and self._screen is not None and self._screen.cwd:
                    self.workspace = self._screen.cwd
                cmd_out, missing_head = (self._pty_render_since(self._pty_start_line)
                                         if self._screen is not None else (self.run_output, False))
                raw_run = cmd_out if full else cmd_out[-200000:]
                truncated = bool(missing_head or (not full and len(cmd_out) > 200000))
                return {
                    'tab_id': self.tab_id,
                    'title': self.title,
                    'mode': 'pty',
                    'echo_command': self._pty_last_cmd,
                    'display_command': self._display_command or self._pty_last_cmd,
                    'wrapper_path': self._pty_wrapper_path,
                    'echo_prompt': self._pty_command_prompt,
                    'prompt_line': self._pty_prompt_line,
                    'pty_alive': alive,
                    'cols': self.cols,
                    'rows': self.rows,
                    'id': self.run_id,
                    'text': screen_ansi,
                    'display_text': self._display_pty_ansi(screen_ansi),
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
                'display_command': self._display_command,
                'wrapper_path': self._pty_wrapper_path,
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
                'session': self.session_id * 10000 + self._clear_epoch,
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
                    alt, full = self._pty_current_text(self._screen)
                    if alt:
                        previous = (self._pty_read_alt_snapshot
                                    if self._pty_read_last_mode == 'alt' else '')
                    else:
                        previous = self._pty_read_main_snapshot
                    # Terminals can redraw earlier cells in place (CR, cursor moves, progress
                    # bars). A byte cursor would point past the rewritten text and lose it, so
                    # deliver from the first character that differs from the last delivered view.
                    changed_at = self._common_prefix_len(previous, full)
                    text = full[changed_at:]
                    if advance:
                        if alt:
                            self._pty_read_alt_snapshot = full
                        else:
                            self._pty_read_main_snapshot = full
                            self._pty_read_chars = len(full)
                            self._pty_read_pos = self._screen.total_line_count()
                        self._pty_read_last_mode = 'alt' if alt else 'main'
                    if advance:
                        if self._pty_input_echo_lines:
                            self._strip_pty_multiline_input_echo(text, consume=True)
                        if self._pty_prefed_echo_text:
                            cleaned = self._clean_pty_output_for_match(text)
                            if self._strip_pty_suffix_echo(
                                    cleaned, self._pty_prefed_echo_text) != cleaned:
                                # The echo was consumed; later output repeating the value must
                                # remain matchable.
                                self._pty_prefed_echo_text = ''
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
                    screen = self._screen
                    in_echo_window = False
                    if screen is not None:
                        alt_mode, full_text = self._pty_current_text(screen)
                        if alt_mode:
                            previous = (self._pty_read_alt_snapshot
                                        if self._pty_read_last_mode == 'alt' else '')
                        else:
                            previous = self._pty_read_main_snapshot
                        scan_chars = self._common_prefix_len(previous, full_text)
                        if not alt_mode:
                            echo_floor_chars = self._input_wait_floor_chars
                            if (echo_floor_chars is not None
                                    and self._pty_read_chars <= echo_floor_chars):
                                scan_chars = max(scan_chars, echo_floor_chars)
                                in_echo_window = True
                        probe_fresh = full_text[scan_chars:]
                        if in_echo_window and self._pty_input_echo_prefix:
                            # The floor starts right where typing began; restore the prompt
                            # prefix so the typed-echo cleaner can recognise and remove the row.
                            probe_fresh = self._pty_input_echo_prefix + probe_fresh
                    else:
                        probe_fresh = ''
                    flat_fresh = probe_fresh.lower().replace('\r', '').replace('\n', '')
                    if needle and (needle in probe_fresh.lower() or needle in flat_fresh):
                        # `fresh` starts with the terminal's echo of the command we typed. An
                        # `until='READY'` must not succeed just because the command was
                        # `echo READY`; look for it in the actual output (best-effort cleaner).
                        probe = self._clean_pty_output_for_match(probe_fresh)
                        # Only while the read pointer has not passed the input row yet: once the
                        # echo was consumed, later output that happens to end with the same value
                        # (e.g. `ANSWER:READY`) must stay matchable.
                        if in_echo_window:
                            probe = self._strip_pty_input_echo(probe)
                        probe = self._strip_pty_prefed_echo(probe)
                        if self._pty_input_echo_lines:
                            probe, _ = self._strip_pty_multiline_input_echo(probe)
                        if needle in probe.lower() or needle in probe.lower().replace('\r', '').replace('\n', ''):
                            matched = True
                            break
                    if not alive or not self._pty_busy:
                        break
                    if self._looks_like_lost_pty_prompt():
                        # Same fallback as snapshot(): the prompt was replaced without OSC.
                        self._finish_pty_command(None)
                        self._pty_osc_lost = True
                        break
                    cur_total = self._pty_bytes
                    # Quiet-settle exists to hand an interactive prompt back to the model. With an
                    # explicit `until` the caller asked for that text: a quiet command is not a
                    # match (a long `ping ... & echo DONE` used to return early with until_found
                    # false after 2.5 s of silence).
                    if not wait_for_finish and not needle and (cur_total > start_total or bool(probe_fresh.strip()) or self._pty_bytes > 0):
                        idle_for = time.monotonic() - (self._last_output_at or last_change)
                        target_quiet = max(0.45, min(quiet_seconds, 1.4))
                        if idle_for >= target_quiet:
                            quiet_settled = True
                            break
                else:
                    scan_start = start_pos
                    if self._input_wait_floor is not None:
                        scan_start = max(scan_start, self._input_wait_floor)
                    fresh = self.run_output[min(scan_start, len(self.run_output)):]
                    if needle and needle in fresh.lower():
                        matched = True
                        break
                    if not self.running:
                        break
                    cur_total = self.offset + len(self.output)
                    if not wait_for_finish and not needle and (cur_total > start_total or len(self.run_output) > 0):
                        idle_for = time.monotonic() - (self._last_output_at or last_change)
                        target_quiet = max(0.45, min(quiet_seconds, 1.4))
                        if idle_for >= target_quiet:
                            quiet_settled = True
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
        prompt = (self._pty_command_prompt or self._pty_prompt_line or '').strip()
        first = lines[0].strip()
        prompt_matched = False
        if prompt and first.startswith(prompt):
            rest = first[len(prompt):].strip()
            prompt_matched = True
        else:
            found = re.match(r'^(?:PS\s+)?[A-Za-z]:\\[^>]*>\s*', first)
            rest = first[found.end():] if found else first
            prompt_matched = bool(found)
        target = _compact_echo_text(cmd_first)
        acc = _compact_echo_text(rest)
        if prompt_matched and not rest:
            # Bare prompt line before the command echo has arrived: never match `until` against it.
            lines = lines[1:]
        elif acc == target or acc.endswith(target):
            lines = lines[1:]
        else:
            # A long command wraps over as many rows as its length needs (cols >= 20, command
            # <= 16000 chars): keep accumulating instead of stopping after the first 4 rows.
            for idx in range(1, min(len(lines), 1000)):
                acc += _compact_echo_text(lines[idx])
                if acc == target or acc.endswith(target):
                    lines = lines[idx + 1:]
                    break
        if lines and not self._pty_busy:
            last = lines[-1].strip()
            new_prompt = (self._pty_prompt_line or '').strip()
            if ((new_prompt and last == new_prompt) or (prompt and last == prompt)
                    or re.fullmatch(r'(?:PS\s+)?[A-Za-z]:\\[^>]*>\s*', last)):
                lines = lines[:-1]
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
        return '\n'.join(lines)

    def _strip_pty_input_echo(self, text):
        """Remove the echo of the last single line typed into a busy PTY program.

        The echo is the prompt line captured in `send_input` plus the text itself, so a wait
        with `until` does not succeed just because the marker was part of what we typed. Only
        the first matching echo (possibly wrapped over several rows) is removed, together with
        the old prompt/prefix on that row; bytes the program actually prints stay intact. When
        the prompt had not appeared yet (empty prefix), the echo is recognised as the first
        prompt+value suffix, the same heuristic used for pre-fed stdin.
        """
        echo = self._pty_input_echo_text
        prefix = self._pty_input_echo_prefix
        if not text or not echo:
            return text
        if not prefix:
            return self._strip_pty_suffix_echo(text, echo)
        target = _compact_echo_text(echo)
        if not target:
            return text
        offset = 0
        for line in text.splitlines(keepends=True):
            bare = line.rstrip('\r\n')
            if bare.startswith(prefix):
                pos = offset + len(prefix)
                while pos < len(text) and text[pos] in ' \t':
                    pos += 1
                scan = pos
                matched = 0
                # The terminal may wrap a long input over several rows; whitespace (including
                # the wrap newline) is not part of what was typed.
                while scan < len(text) and matched < len(target):
                    char = text[scan]
                    if char in ' \t\r\n\\':
                        scan += 1
                        continue
                    if char != target[matched]:
                        break
                    matched += 1
                    scan += 1
                if matched == len(target):
                    # Drop the captured prompt/prefix too: it may contain output written before
                    # the input on this same row (e.g. `OLD-READY P> `), which is not new output.
                    return text[:offset] + text[scan:]
                if matched and scan >= len(text):
                    # The echo is still arriving in chunks. Hide the partial echo at the end of
                    # the current probe; the full echo (or real output) replaces it next tick.
                    return text[:offset]
                # The prompt text that existed before the input is old output, even before the
                # echo arrives (or when the program does not echo at all): never match on it.
                return text[:offset] + text[offset + len(prefix):]
            offset += len(line)
        return text

    @staticmethod
    def _echo_suffix_start(bare, target_compact):
        """Start index of `target_compact` as a line suffix (whitespace/backslash-tolerant)."""
        end = len(bare)
        while end > 0 and bare[end - 1] in ' \t\\':
            end -= 1
        scan = end - 1
        matched = len(target_compact) - 1
        while scan >= 0 and matched >= 0:
            char = bare[scan]
            if char in ' \t\\':
                scan -= 1
                continue
            if char != target_compact[matched]:
                return None
            matched -= 1
            scan -= 1
        if matched >= 0:
            return None
        start = scan + 1
        # Never treat a suffix embedded in a word or non-prompt punctuation (e.g. "DONE!OK") as echo.
        before = bare[:start]
        if before and not before[-1].isspace() and before[-1] not in '>$:?':
            return None
        return start

    def _strip_pty_suffix_echo(self, text, echo):
        """Remove the first prompt+value line suffix matching `echo` (single rendered row)."""
        target = _compact_echo_text(echo)
        if not text or not target:
            return text
        lines = text.splitlines(keepends=True)
        for index, line in enumerate(lines):
            if not line.strip():
                continue
            ending = line[len(line.rstrip('\r\n')):]
            bare = line[:len(line) - len(ending)]
            start = self._echo_suffix_start(bare, target)
            if start is not None:
                lines[index] = bare[:start] + ending
                return ''.join(lines)
        return text

    @staticmethod
    def _echo_partial_suffix_start(bare, target_compact):
        """Start index of a non-empty line suffix that is only a prefix of target_compact."""
        end = len(bare)
        while end > 0 and bare[end - 1] in ' \t\\':
            end -= 1
        if end <= 0:
            return None
        for start in range(0, end):
            before = bare[:start].rstrip()
            if before and before[-1].isalnum():
                continue
            suffix = _compact_echo_text(bare[start:end])
            if suffix and len(suffix) < len(target_compact) and target_compact.startswith(suffix):
                return start
        return None

    def _strip_pty_multiline_input_echo(self, text, consume=False):
        """Remove echoes of a multi-line typed input (one line per input line, in order)."""
        if not text or not self._pty_input_echo_lines:
            return text, []
        pending = list(self._pty_input_echo_lines)
        text = str(text)
        search_from = 0
        consumed = set()
        for p_index, target in enumerate(pending):
            target_compact = _compact_echo_text(target)
            if not target_compact:
                consumed.add(p_index)
                continue
            found = partial_tail = False
            lines = text.splitlines(keepends=True)
            offset = 0
            for line_index in range(search_from, len(lines)):
                line = lines[line_index]
                ending = line[len(line.rstrip('\r\n')):]
                bare = line[:len(line) - len(ending)]
                start = self._echo_suffix_start(bare, target_compact)
                if start is not None:
                    # Complete echo on one rendered row.
                    start_abs = offset + start
                    text = text[:start_abs] + ending + text[offset + len(line):]
                    consumed.add(p_index)
                    found = True
                    search_from = text[:start_abs].count('\n')
                    break
                # A long input line wraps over several rows. Find a row suffix that is a
                # prefix of the typed line, then continue matching across rows, ignoring
                # wrap newlines and line-editor continuation backslashes.
                start = self._echo_partial_suffix_start(bare, target_compact)
                if start is None:
                    offset += len(line)
                    continue
                start_abs = offset + start
                scan = start_abs
                matched = 0
                while scan < len(text) and matched < len(target_compact):
                    char = text[scan]
                    if char in ' \t\r\n\\':
                        scan += 1
                        continue
                    if char != target_compact[matched]:
                        break
                    matched += 1
                    scan += 1
                if matched == len(target_compact):
                    text = text[:start_abs] + text[scan:]
                    consumed.add(p_index)
                    found = True
                    search_from = text[:start_abs].count('\n')
                    break
                if matched and scan >= len(text):
                    text = text[:start_abs]
                    partial_tail = True
                    break
                offset += len(line)
            if found:
                continue
            if partial_tail:
                break
            # Not found anywhere yet: hide a partial echo at the end of the last rendered line.
            if text and not text.endswith('\n'):
                start = self._echo_partial_suffix_start(text.splitlines()[-1], target_compact)
                if start is not None:
                    last_line = text.splitlines()[-1]
                    text = text[:len(text) - len(last_line) + start]
            break
        if consume and consumed:
            self._pty_input_echo_lines = [line for index, line in enumerate(pending)
                                          if index not in consumed]
        return text, sorted(consumed)

    def _strip_pty_prefed_echo(self, text):
        """Ignore the first line that is only a prompt plus the pre-fed stdin value.

        The terminal echo is the first such line; later program output that repeats the value
        (e.g. `GOT:value`) is preserved, so waits for that real output still succeed.
        """
        echo = self._pty_prefed_echo_text
        if not text or not echo:
            return text
        return self._strip_pty_suffix_echo(text, echo)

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

    def _cleanup_temp_cmd(self):
        path = self._temp_cmd
        self._temp_cmd = None
        pending = list(self._stale_temps)
        self._stale_temps = []
        if path:
            pending.extend((path, path + '.cwd', path + '.code'))
        still_locked = []
        for item in dict.fromkeys(pending):
            try:
                os.unlink(item)
            except FileNotFoundError:
                pass
            except OSError:
                still_locked.append(item)
        if still_locked:
            self._stale_temps = still_locked[-32:]

    def _reset_pty_capture(self, start_line=None):
        self._pty_capture_start = start_line
        self._pty_captured.clear()
        self._pty_read_main_snapshot = ''
        self._pty_read_alt_snapshot = ''
        self._pty_read_last_mode = 'main'

    @staticmethod
    def _common_prefix_len(left, right):
        limit = min(len(left), len(right))
        index = 0
        while index < limit and left[index] == right[index]:
            index += 1
        return index

    def _pty_current_text(self, screen):
        """Current plain output: full per-command capture in the main buffer, visible alt screen."""
        if getattr(screen, '_alt_state', None) is not None:
            return True, screen.render()
        if self._pty_capture_start is not None:
            full, _ = self._pty_render_since(self._pty_capture_start)
            return False, full
        return False, screen.render()

    def _pty_capture_scrolled_line(self, index, line):
        if self._pty_capture_start is None or index < self._pty_capture_start:
            return
        self._pty_captured.append((index, line))

    def _pty_render_since(self, start_line):
        """Return complete plain output from `start_line`, beyond the UI scrollback limit.

        TerminalScreen keeps 3000 lines for the interface, but every line that scrolls off is
        also stored per command here without a size cap. Returns (text, missing_head); the
        latter is True only if the requested range is older than the retained capture.
        """
        screen = self._screen
        if screen is None:
            return '', False
        if getattr(screen, '_alt_state', None) is not None:
            return screen.render_since(start_line), False
        start = max(0, int(start_line))
        cap_start = self._pty_capture_start
        if cap_start is None or start < cap_start:
            return screen.render_since(start), False
        scrolled_total = screen._scrolled_total
        missing = False
        if start < scrolled_total:
            expected = start
            for index, _line in self._pty_captured:
                if index < start:
                    continue
                if index != expected:
                    missing = True
                    break
                expected += 1
                if expected >= scrolled_total:
                    break
            if expected < scrolled_total:
                missing = True
        lines = [line for index, line in self._pty_captured if index >= start]
        first_row = max(0, start - scrolled_total)
        lines.extend(''.join(row).rstrip() for row in screen.grid[first_row:])
        while lines and not lines[-1]:
            lines.pop()
        while lines and not lines[0]:
            lines.pop(0)
        return '\n'.join(lines), missing

    def _pty_script_command(self, command, shell):
        """Return the one-line command to type in PTY for `command`.

        Single-line commands are sent unchanged. A multi-line script is written to a temporary
        .cmd/.ps1 and invoked as one command, so the shell executes every line under a single
        completion marker (OSC 133;D) instead of reporting the first line as the whole command.
        """
        normalized = command.replace('\r\n', '\n').replace('\r', '\n')
        body_text = normalized.rstrip('\n')
        # Windows PowerShell 5.1 PTY input drops symbols like ✓/★/€/emoji; and bare `exit N` /
        # `exit /b N` typed directly at the prompt kills the persistent shell instead of just
        # returning an exit code. Route those through the temp .ps1/.cmd wrapper too.
        needs_ps5_unicode = (shell == 'powershell' and any(ord(ch) > 127 for ch in body_text))
        is_ps = shell in ('powershell', 'pwsh')
        if is_ps:
            has_bare_exit = bool(re.search(r'(?im)(?:^|[;&|({])[ \t]*exit(?:\s|[;(,}]|$)', body_text))
        else:
            _, has_bare_exit = _cmd_rewrite_bare_exit(body_text)
        if not is_ps and re.match(r'(?i)^\s*@?echo\s+off\b', body_text):
            has_bare_exit = True
        if '\n' not in body_text and not needs_ps5_unicode and not has_bare_exit:
            self._pty_script_wrapped = False
            self._pty_wrapper_path = None
            return command
        self._cleanup_temp_cmd()
        fd, tmp_path = tempfile.mkstemp(prefix='val-con-', suffix='.ps1' if is_ps else '.cmd', dir=self._temp_dir)
        try:
            if is_ps:
                with os.fdopen(fd, 'w', encoding='utf-8-sig', newline='\r\n') as tmp_file:
                    if _ps_has_named_blocks(body_text):
                        # begin/process/end scripts do not allow arbitrary statements after
                        # the named blocks; append neither cleanup nor an exit-code epilogue.
                        tmp_file.write(body_text + '\n')
                    else:
                        tmp_file.write(
                            _ps_script_for_console(body_text)
                            + _ps_console_epilogue(body_text))
                if any(ord(ch) > 127 for ch in tmp_path):
                    import base64
                    b64_tmp = base64.b64encode(tmp_path.encode('utf-8')).decode('ascii')
                    dot_cmd = ". ([System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + b64_tmp + "')))"
                else:
                    dot_cmd = '. ' + _ps_quote(tmp_path)
                # Always reset __VA_LAST_EXIT and snapshot $Error.Count before dot-sourcing a wrapped .ps1
                # so consecutive scripts with native exits report N while cmdlet errors inside blocks report 1.
                wrapper = '$global:__VA_ERR0=$Error.Count; $global:__VA_LAST_EXIT=$null; ' + dot_cmd
            else:
                from shell_hygiene import _batch_for_variables
                body = _batch_for_variables(normalized).strip('\n').replace('\n', '\r\n') + '\r\n'
                # Neutralize bare `@?exit N` / `@?exit(N)` (without /b) ONLY when `exit` is an
                # actual cmd command verb, never inside quotes or echo/findstr arguments.
                body, _ = _cmd_rewrite_bare_exit(body)
                with os.fdopen(fd, 'w', encoding='utf-8', newline='') as tmp_file:
                    tmp_file.write('@echo off\r\n' + body)
                wrapper = 'call "' + self._cmd_temp_ref(tmp_path) + '"'
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
        self._temp_cmd = tmp_path
        self._pty_script_wrapped = (not is_ps)
        self._pty_wrapper_path = tmp_path
        return wrapper

    def _finish_run(self, post):
        cwd_from_file = ''
        code_from_file = None
        if self.shell == 'cmd' and self._temp_cmd:
            try:
                with open(self._temp_cmd + '.cwd', 'r', encoding='utf-8', errors='replace') as handle:
                    cwd_from_file = handle.read().strip()
            except OSError:
                cwd_from_file = ''
            try:
                with open(self._temp_cmd + '.code', 'r', encoding='utf-8', errors='replace') as handle:
                    raw_code = handle.read().strip()
                if re.fullmatch(r'-?\d+', raw_code):
                    code_from_file = int(raw_code)
            except OSError:
                code_from_file = None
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
        elif line.startswith(' '):
            # cmd structured sentinel: "<sentinel> <errorlevel> <cwd>" (space-delimited so
            # the value is expanded by a final `call echo` without pipe characters).
            fields = line.strip().split(' ', 1)
            if fields and re.fullmatch(r'-?\d+', fields[0]):
                code = int(fields[0])
            if len(fields) > 1:
                cand = fields[1].strip().strip('"')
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
        elif cwd_from_file and os.path.isdir(cwd_from_file):
            self.workspace = cwd_from_file
        if code_from_file is not None:
            code = code_from_file
        self.exit_code = code
        self.running = False
        self._pty_busy = False
        self._pty_prompt_line = ''
        self.sentinel = None
        if self.run_started is not None:
            self.duration_ms = int(round((time.monotonic() - self.run_started) * 1000))
        self._record_command_finish(self.exit_code, self.duration_ms)
        self._bump()

    def _watch_process_exit(self, process, session_id):
        """When the structured shell exits, terminate its job so a child holding stdout cannot
        keep the reader blocked and the Job handle alive forever."""
        try:
            process.wait()
        except Exception:
            return
        job = getattr(process, '_va_job', None)
        if job is not None and getattr(job, 'active', False):
            try:
                job.terminate(1)
            except Exception:
                pass
        else:
            # Give the reader thread a brief grace period to drain any buffered final output
            # before forcing stdout closed when no Job Object is available.
            reader = self.reader
            if reader is not None and reader is not threading.current_thread():
                reader.join(timeout=0.3)
            if reader is not None and reader.is_alive():
                try:
                    if process.stdout is not None:
                        process.stdout.close()
                except Exception:
                    pass

    def _watch_pty_exit(self, pty_proc, session_id):
        """When the PTY shell exits, terminate its Job and let the reader drain any final output
        before closing ConPTY (unblocking the reader and killing descendants that inherited handles)."""
        try:
            pty_proc.wait(timeout=None)
        except Exception:
            return
        job = getattr(pty_proc, '_job', None)
        if job is not None and getattr(job, 'active', False):
            try:
                job.terminate(1)
                job.wait_empty(1.0)
            except Exception:
                pass
        # Allow _read_pty a brief moment to drain buffered output (e.g. `echo BYE & exit`)
        # before ClosePseudoConsole / CancelIoEx aborts pending reads.
        reader = self.reader
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=0.3)
        try:
            pty_proc.kill()
        except Exception:
            pass

    def _read(self, process, session_id):
        import shell_hygiene
        decoder = codecs.getincrementaldecoder('utf8')(errors='strict')
        try:
            while True:
                chunk = os.read(process.stdout.fileno(), 16384)
                if not chunk:
                    break
                try:
                    text = decoder.decode(chunk)
                except UnicodeDecodeError:
                    decoder.reset()
                    text = shell_hygiene.decode(chunk)
                with self.lock:
                    if session_id != self.session_id:
                        return
                    if self._pty_wrapper_path:
                        for _variant in dict.fromkeys(
                                (self._pty_wrapper_path,
                                 self._pty_wrapper_path.replace('\\', '/'),
                                 os.path.basename(self._pty_wrapper_path))):
                            if _variant:
                                text = text.replace(_variant, '<console script>')
                    saw_cmd_prompt = (self.shell == 'cmd' and '__VALP__' in text)
                    if self.shell == 'cmd':
                        text = text.replace('__VALP__', '')
                    if self.running and self.sentinel:
                        # O(1) tail-window scan instead of copying up to 2 MB of run_output per chunk.
                        # Keep a 4 KB window so a sentinel line split before its trailing newline
                        # (sentinel + exit code + long Windows cwd) is always captured whole.
                        needle = self.sentinel + (' ' if self.shell == 'cmd' else '|')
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
                        if saw_cmd_prompt and (text.strip() or self.run_output.strip()):
                            # Batch syntax error aborted the compound `@call temp.cmd & ... & @echo sentinel`
                            # line; cmd.exe is already back at its prompt (`__VALP__`) and still alive.
                            self._append(text)
                            self._cleanup_temp_cmd()
                            self.running = False
                            self.exit_code = 1
                            if self.run_started is not None:
                                self.duration_ms = int(round((time.monotonic() - self.run_started) * 1000))
                            self._record_command_finish(1, self.duration_ms)
                            self._bump()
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
                    job = getattr(process, '_va_job', None)
                    if job is not None:
                        # The shell exited on its own (for example `exit`). Close its job so
                        # detached descendants die with it and the job handle is not leaked.
                        try:
                            job.terminate(1)
                            job.wait_empty(3)
                            job.close()
                        except Exception:
                            pass
                        try:
                            delattr(process, '_va_job')
                        except Exception:
                            pass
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
            if self._nested_shell_child_alive():
                # A nested cmd inherits our PROMPT with OSC 133;D. Its prompt is output of the
                # running command, not the end of it.
                return
            self._pty_osc_lost = False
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
                        prev_title = self._screen.title
                        self._screen.feed(text, reply_cb=pty_proc.write, on_prompt=_on_prompt)
                        if self._screen.cwd:
                            self.workspace = self._screen.cwd
                        if self._screen.title != prev_title:
                            raw_t = (self._screen.title or '').strip()
                            if raw_t and not re.search(r'(?i)(?:\\|^)(?:cmd|powershell|pwsh)(?:\.exe)?(?:\s|$)', raw_t):
                                self.title = raw_t[:40]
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

    @staticmethod
    def _sweep_orphaned_children(root_pid, known_pids, min_created=None):
        """Kill descendants that escaped taskkill's tree scan during termination.

        A child can be created between the tree snapshot and taskkill /T. After its parent dies
        Windows keeps the original parent PID in the process table, so scanning for ppid in the
        captured set finds those orphans. Only processes created since the session started are
        considered: an old unrelated orphan can carry a stale parent PID that was later reused
        by one of our processes. Repeats briefly for grandchildren created meanwhile.
        """
        try:
            import psutil
        except Exception:
            return
        candidates = set(known_pids or ())
        candidates.add(root_pid)
        own_pid = os.getpid()
        for attempt in range(15):
            found = []
            added = set()
            for proc in psutil.process_iter(['pid', 'ppid', 'create_time']):
                try:
                    pid = proc.info.get('pid')
                    ppid = proc.info.get('ppid')
                    created = proc.info.get('create_time') or 0
                    if (pid and pid != own_pid and ppid in candidates
                            and (min_created is None or created >= min_created)):
                        found.append(proc)
                        added.add(pid)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            if not found:
                # A launcher may still be spawning its grandchild after the root died.
                # Give late descendants a short grace while there is still nothing found.
                if attempt < 10:
                    time.sleep(0.15)
                    continue
                break
            for proc in found:
                try:
                    proc.terminate()
                except (psutil.NoSuchProcess, psutil.AccessDenied, PermissionError):
                    pass
            time.sleep(0.1)
            for proc in found:
                try:
                    if proc.is_running():
                        proc.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied, PermissionError):
                    pass
            candidates.update(added)
            if attempt < 14:
                time.sleep(0.05)

    def _kill(self, process, pty_proc, reader):
        root_pid = None
        known_pids = set()
        job = getattr(process, '_va_job', None) if process is not None else None
        has_job = bool(job is not None and getattr(job, 'active', False))
        if pty_proc is not None:
            pty_job = getattr(pty_proc, '_job', None)
            has_job = has_job or bool(pty_job is not None and getattr(pty_job, 'active', False))
        pty_alive = bool(pty_proc is not None and pty_proc.poll() is None)
        proc_alive = bool(process is not None and process.poll() is None)
        try:
            if pty_proc is not None and getattr(pty_proc, 'pid', None):
                root_pid = pty_proc.pid
            elif process is not None and getattr(process, 'pid', None):
                root_pid = process.pid
            if root_pid and (pty_alive or proc_alive) and not has_job:
                try:
                    import psutil
                    known_pids = {child.pid for child in psutil.Process(root_pid).children(recursive=True)}
                except Exception:
                    known_pids = set()
        except Exception:
            root_pid = None
        if pty_proc is not None:
            try:
                pty_proc.kill()
            except Exception:
                pass
        if job is not None:
            try:
                job.terminate(1)
                job.wait_empty(3)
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
        if root_pid and (pty_alive or proc_alive) and not has_job:
            started = getattr(self, 'started', None)
            self._sweep_orphaned_children(root_pid, known_pids,
                                          min_created=(started - 2.0) if started else None)
        if process is not None:
            try:
                if process.stdin:
                    process.stdin.close()
            except OSError:
                pass
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=3)
        if job is not None:
            try:
                job.close()
            except Exception:
                pass

    def _valid_shell(self, shell):
        if shell in ('powershell', 'cmd'):
            return True
        return shell == 'pwsh' and bool(shutil.which('pwsh'))

    def _build_env(self, quiet=False, shell=None):
        environment = {k: v for k, v in os.environ.items() if k != 'STRATA_PC_ACCESS_KEY'}
        if shell == 'powershell':
            for _k in list(environment.keys()):
                if _k.upper() == 'PSMODULEPATH':
                    environment.pop(_k, None)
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
            environment.pop('NO_COLOR', None)
            environment.update({'TERM': 'xterm-256color', 'COLORTERM': 'truecolor', 'FORCE_COLOR': '1'})
        return environment

    def _cmd_temp_ref(self, tmp_path):
        """Return an ASCII-safe cmd.exe path reference for `tmp_path` so piped stdin never mojibakes non-ASCII %TEMP%."""
        if not any(ord(ch) > 127 for ch in tmp_path):
            return tmp_path
        base_dir = self._temp_dir
        if base_dir and os.path.normcase(os.path.abspath(os.path.dirname(tmp_path))) == os.path.normcase(os.path.abspath(base_dir)):
            return '%VA_CON_TMP%\\' + os.path.basename(tmp_path)
        if os.name == 'nt':
            try:
                import ctypes
                buf = ctypes.create_unicode_buffer(1024)
                n = ctypes.windll.kernel32.GetShortPathNameW(tmp_path, buf, 1024)
                if n and n < 1024 and not any(ord(ch) > 127 for ch in buf.value):
                    return buf.value
            except Exception:
                pass
        return tmp_path

    def _start_pty_session(self, shell, cwd, quiet=False):
        import win_conpty
        environment = self._build_env(quiet=False, shell=shell)
        self._temp_dir = tempfile.gettempdir()
        environment['VA_CON_TMP'] = self._temp_dir
        if quiet:
            environment.update({
                'GIT_TERMINAL_PROMPT': '0', 'GCM_INTERACTIVE': 'never',
                'PIP_NO_INPUT': '1', 'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'PIP_PROGRESS_BAR': 'off',
                'npm_config_progress': 'false', 'npm_config_fund': 'false', 'npm_config_update_notifier': 'false',
            })
        self.quiet = bool(quiet)
        nonce = uuid.uuid4().hex
        if shell == 'pwsh':
            argv = [shutil.which('pwsh') or 'pwsh.exe', '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-NoExit', '-Command',
                    _PS_PTY_PROMPT.replace('__VA_NONCE__', nonce)]
        elif shell == 'powershell':
            argv = ['powershell.exe', '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-NoExit', '-Command',
                    _PS_PTY_PROMPT.replace('__VA_NONCE__', nonce)]
        else:
            # Emit standard OSC 9;9 (live cwd) + OSC 133;D (command finished) silently inside the prompt.
            argv = ['cmd.exe', '/Q', '/D', '/K',
                    'chcp 65001<nul >nul & prompt $E]9;9;$P$E\\$E]133;D;' + nonce + ';$E\\$P$G']
        cmd_line = win_conpty.build_command_line(argv)
        self._screen = win_conpty.TerminalScreen(self.cols, self.rows)
        self._screen.prompt_nonce = nonce
        self._screen.on_scrollback = self._pty_capture_scrolled_line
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
        self._pty_command_prompt = ''
        self._pty_nested_shell = False
        self._pty_osc_lost = False
        self._pty_input_echo_prefix = ''
        self._pty_input_echo_text = ''
        self._pty_input_echo_lines = []
        self._pty_prefed_echo_text = ''
        self._input_wait_floor = None
        self._input_wait_floor_chars = None
        self._pty_read_pos = 0
        self._pty_read_chars = 0
        self._reset_pty_capture(None)
        self.exit_code = None
        self.reader = threading.Thread(target=self._read_pty, args=(self._pty, self.session_id), daemon=True)
        self.reader.start()
        threading.Thread(target=self._watch_pty_exit, args=(self._pty, self.session_id), daemon=True).start()
        self._bump()

    def _wait_for_pty_ready(self, timeout=10.0):
        """Wait (caller holds self.lock) for the initial shell prompt / OSC 133;D."""
        deadline = time.monotonic() + max(0.1, float(timeout))
        while time.monotonic() < deadline:
            if self._screen is not None and self._screen.prompt_count >= 1:
                return True
            if self._pty is None or self._pty.poll() is not None:
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self._cond.wait(timeout=min(0.1, remaining))
        return bool(self._screen is not None and self._screen.prompt_count >= 1)

    def _start_session(self, shell, cwd, quiet=False):
        if self.mode == 'pty':
            self._start_pty_session(shell, cwd, quiet=quiet)
            return
        environment = self._build_env(quiet=quiet, shell=shell)
        self._temp_dir = tempfile.gettempdir()
        environment['VA_CON_TMP'] = self._temp_dir
        self.quiet = bool(quiet)
        if shell == 'pwsh':
            argv = [shutil.which('pwsh') or 'pwsh.exe', '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-NoExit', '-Command', '-']
        elif shell == 'powershell':
            argv = ['powershell.exe', '-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-NoExit', '-Command', '-']
        else:
            # Run chcp/prompt via /K so the initial C:\...> prompt never leaks into the first run_text.
            argv = ['cmd.exe', '/Q', '/D', '/K', 'chcp 65001>nul & prompt __VALP__']
        effective_cwd = str(cwd) if cwd else os.getcwd()
        self.proc = subprocess.Popen(argv, cwd=effective_cwd, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     env=environment, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            import win_conpty
            job = win_conpty.JobObject()
            if job.assign(getattr(self.proc, '_handle', None)):
                self.proc._va_job = job
            else:
                job.close()
        except Exception:
            pass
        self._pty = None
        self.shell = shell
        self.workspace = effective_cwd
        self.session_id += 1
        self.started = time.time()
        self.reader = threading.Thread(target=self._read, args=(self.proc, self.session_id), daemon=True)
        self.reader.start()
        threading.Thread(target=self._watch_process_exit, args=(self.proc, self.session_id), daemon=True).start()
        if shell in ('powershell', 'pwsh'):
            init = ("[Console]::InputEncoding=[System.Text.UTF8Encoding]::new($false);"
                    "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false);"
                    "$OutputEncoding=[Console]::OutputEncoding;"
                    + ("$PSDefaultParameterValues['Get-Content:Encoding']='utf8';"
                       "$PSDefaultParameterValues['Out-File:Encoding']='utf8';"
                       "$PSDefaultParameterValues['Set-Content:Encoding']='utf8';"
                       "$PSDefaultParameterValues['Add-Content:Encoding']='utf8';" if shell == 'powershell' else "")
                    + "[System.Threading.Thread]::CurrentThread.CurrentUICulture='en-US';"
                    "$ProgressPreference='SilentlyContinue'")
            try:
                self.proc.stdin.write((init + '\n').encode('utf8'))
                self.proc.stdin.flush()
            except OSError:
                pass
        self._bump()

    def _drop_session(self, mark=False):
        self._cleanup_temp_cmd()
        if (self.running or self._pty_busy) and self.run_started is not None and self.duration_ms is None:
            # Stopping/killing a running command closes its log entry with the real elapsed time;
            # the exit code stays None because the command did not finish on its own.
            self.duration_ms = int(round((time.monotonic() - self.run_started) * 1000))
            self._record_command_finish(self.exit_code, self.duration_ms)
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
        self._pty_command_prompt = ''
        self._pty_nested_shell = False
        self._pty_osc_lost = False
        self._pty_input_echo_prefix = ''
        self._pty_input_echo_text = ''
        self._pty_input_echo_lines = []
        self._pty_prefed_echo_text = ''
        self._input_wait_floor = None
        self._input_wait_floor_chars = None
        self._reset_pty_capture(None)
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

    @_console_lifecycle_operation
    def warm(self, shell=None, cwd=None, mode=None):
        """Pre-start the interactive shell session when the Console window opens so the first command is instant."""
        if self._disposed:
            raise ValueError('The console tab is closed.')
        shell = shell or self.shell or default_shell()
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
            if ((self.running or self._pty_busy) and self._is_alive()
                    and (self.shell != shell or self.mode != target_mode)):
                # Changing shell/mode must never kill a live command. Return the real state;
                # an explicit start with a different shell raises instead.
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
            if self.mode == 'pty':
                self._wait_for_pty_ready()
            return self.snapshot()

    @_console_lifecycle_operation
    def restart(self, shell=None, cwd=None, mode=None):
        if self._disposed:
            raise ValueError('The console tab is closed.')
        shell = shell or self.shell or default_shell()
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
            self.run_id = None
            self.exit_code = None
            self.duration_ms = None
            self.run_output = ''
            self.run_output_truncated = False
            self._display_command = ''
            self._pty_wrapper_path = ''
            self._pty_last_cmd = ''
            self._append('\n\x1b[36m[session restarted]\x1b[0m\n', to_run=False)
            self._start_session(shell, cwd)
            if self.mode == 'pty':
                self._wait_for_pty_ready()
            return self.snapshot()

    @_console_lifecycle_operation
    def set_cwd(self, cwd):
        path = str(cwd)
        if any(ch in path for ch in ('\r', '\n', '\x00', '"')):
            raise ValueError('Invalid folder path.')
        if not os.path.isdir(path):
            raise ValueError('Folder does not exist: ' + path)
        with self.lock:
            if self.running or self._pty_busy:
                raise ValueError('Stop the running command before changing folders.')
            if self.mode == 'pty' and self._pty is not None and self._pty.poll() is None:
                before_prompt = self._screen.prompt_count if self._screen is not None else 0
                wrote = False
                tmp_cd = None
                try:
                    if self.shell in ('powershell', 'pwsh'):
                        if any(ord(ch) > 127 for ch in path):
                            import base64
                            b64 = base64.b64encode(path.encode('utf-8')).decode('ascii')
                            self._pty.write("Set-Location -LiteralPath ([System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + b64 + "')))\r")
                        else:
                            self._pty.write('Set-Location -LiteralPath ' + _ps_quote(path) + '\r')
                    elif any(ord(ch) > 127 for ch in path) or '%' in path:
                        fd, tmp_cd = tempfile.mkstemp(prefix='va-cd-', suffix='.cmd', dir=self._temp_dir)
                        with os.fdopen(fd, 'wb') as fh:
                            fh.write(('@chcp 65001 >nul\r\n@cd /d "' + path.replace('%', '%%') + '"\r\n').encode('utf-8'))
                        ref_cd = self._cmd_temp_ref(tmp_cd)
                        self._pty.write('call "' + ref_cd + '" & del /q "' + ref_cd + '" 2>nul\r')
                    else:
                        self._pty.write('cd /d "' + path + '"\r')
                    wrote = True
                    self.workspace = path
                except OSError:
                    if tmp_cd:
                        try:
                            os.unlink(tmp_cd)
                        except OSError:
                            pass
                if wrote and self._screen is not None:
                    # Wait for the cd prompt to settle so a subsequent start() never mistakes
                    # set_cwd's prompt for the new command's completion marker.
                    deadline = time.monotonic() + 3.0
                    while (self._pty is not None and self._pty.poll() is None
                           and self._screen.prompt_count <= before_prompt
                           and time.monotonic() < deadline):
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        self._cond.wait(timeout=min(0.05, remaining))
                if tmp_cd and os.path.exists(tmp_cd):
                    try:
                        os.unlink(tmp_cd)
                    except OSError:
                        pass
            elif self.proc is not None and self.proc.poll() is None:
                tmp_cd = None
                try:
                    if self.shell in ('powershell', 'pwsh'):
                        if any(ord(ch) > 127 for ch in path):
                            import base64
                            b64 = base64.b64encode(path.encode('utf-8')).decode('ascii')
                            self.proc.stdin.write(("Set-Location -LiteralPath ([System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + b64 + "')))\n").encode('ascii'))
                        else:
                            self.proc.stdin.write(('Set-Location -LiteralPath ' + _ps_quote(path) + '\n').encode('utf8'))
                    elif any(ord(ch) > 127 for ch in path) or '%' in path:
                        fd, tmp_cd = tempfile.mkstemp(prefix='va-cd-', suffix='.cmd', dir=self._temp_dir)
                        with os.fdopen(fd, 'wb') as fh:
                            fh.write(('@chcp 65001 >nul\r\n@cd /d "' + path.replace('%', '%%') + '"\r\n').encode('utf-8'))
                        ref_cd = self._cmd_temp_ref(tmp_cd)
                        self.proc.stdin.write(('call "' + ref_cd + '" & del /q "' + ref_cd + '" 2>nul\r\n').encode('utf-8'))
                    else:
                        self.proc.stdin.write(('cd /d "' + path + '"\r\n').encode('utf8'))
                    self.proc.stdin.flush()
                    self.workspace = path
                except OSError:
                    if tmp_cd:
                        try:
                            os.unlink(tmp_cd)
                        except OSError:
                            pass
            else:
                self.workspace = path
            self._bump()
            return self.snapshot()

    def _pty_ctrl_c(self, wait_seconds=1.5):
        """Send Ctrl+C to ConPTY and wait briefly for the command to settle.

        A command can ignore Ctrl+C or keep cleaning up for a while. Report `interrupted='kept'`
        only once it actually stopped (the shell/session survived); otherwise report that the
        signal was sent and the command is still running, instead of claiming it was interrupted.
        """
        with self.lock:
            if (self._pty is None or self._pty.poll() is not None
                    or not (self._pty_busy or self.running)):
                snap = self.snapshot()
                snap['signaled'] = False
                snap['signal'] = 'ctrl_c'
                snap['interrupted'] = 'idle'
                return snap
            try:
                self._pty.send_ctrl_c()
            except OSError as error:
                raise ValueError('Could not send Ctrl+C to ConPTY: ' + str(error))
            wait_s = max(0.0, float(wait_seconds or 0.0))
            deadline = time.monotonic() + wait_s
            while (self._pty_busy and self._pty is not None and self._pty.poll() is None
                   and time.monotonic() < deadline):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(timeout=min(0.1, remaining))
            self._bump()
            snap = self.snapshot()
            snap['signaled'] = True
            snap['signal'] = 'ctrl_c'
            need_wrapped_stop = bool(snap.get('running') and self._pty_script_wrapped and self.shell == 'cmd')
        if need_wrapped_stop:
            # Ctrl+C inside a batch file makes cmd ask (in its own language) whether to
            # terminate the batch job. That question is not a shell prompt and answering it
            # heuristically can continue the script. Release self.lock before calling stop()
            # so _kill's reader.join() never deadlocks waiting on self.lock.
            stopped = self.stop()
            stopped['signaled'] = True
            stopped['signal'] = 'ctrl_c'
            stopped['interrupted'] = 'stopped'
            stopped['note'] = ('Ctrl+C left cmd waiting for its batch-termination confirmation. '
                               'The wrapped batch session was stopped; the next command starts a fresh shell '
                               'with no saved cwd or variables.')
            return stopped
        if snap.get('running'):
            snap['interrupted'] = 'sent'
            snap['note'] = ('Ctrl+C was sent, but the command was still running after %.1f s. '
                            'Check action="status" or action="wait"; use signal="kill" to terminate the shell.' % wait_s)
        else:
            snap['interrupted'] = 'kept'
        return snap

    def send_signal(self, signal_name='ctrl_c'):
        """Send an interactive control signal (ctrl_c/sigint, ctrl_d/eof, ctrl_z, esc, kill)."""
        sig = str(signal_name or 'ctrl_c').strip().lower()
        if sig in ('ctrl_c', 'ctrl+c', 'sigint', 'int', 'interrupt'):
            if self.mode == 'pty':
                return self._pty_ctrl_c(1.5)
            snap = self.interrupt()
            snap['signaled'] = snap.get('interrupted') != 'idle'
            snap['signal'] = 'ctrl_c'
            return snap
        if sig in ('ctrl_d', 'ctrl+d', 'eof'):
            if self.mode == 'pty':
                with self.lock:
                    if self._pty is None or self._pty.poll() is not None:
                        raise ValueError('No active PTY session to send EOF to.')
                    if not self._pty_busy:
                        raise ValueError('Ctrl+D/EOF is only sent to a running interactive program; '
                                         'use action="stop" to close an idle shell.')
                    # Windows console programs (under both cmd and PowerShell/pwsh) read Ctrl+Z + CR as EOF.
                    payload = b'\x1a\r'
                    self._pty.write(payload)
                    self._bump()
                    snap = self.snapshot()
                    snap['signaled'] = True
                    snap['signal'] = 'eof'
                    return snap
            raise ValueError('Ctrl+D/EOF is only supported for running PTY programs; '
                             'use action="stop" to end a structured command.')
        if sig in ('ctrl_z', 'ctrl+z'):
            if self.mode == 'pty':
                with self.lock:
                    if self._pty is None or self._pty.poll() is not None:
                        raise ValueError('No active PTY session to send Ctrl+Z to.')
                    if not self._pty_busy:
                        raise ValueError('Ctrl+Z is only sent to a running interactive program; '
                                         'use action="stop" to close an idle shell.')
                    self._pty.write(b'\x1a')
                    self._bump()
                    snap = self.snapshot()
                    snap['signaled'] = True
                    snap['signal'] = 'ctrl_z'
                    return snap
            raise ValueError('Ctrl+Z is only supported for running PTY programs; '
                             'use action="stop" to end a structured command.')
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
        if not isinstance(text, str) or (not raw and '\x00' in text):
            raise ValueError('Invalid input.')
        try:
            raw_bytes = text.encode('utf-8')
        except UnicodeEncodeError:
            raise ValueError('Input contains invalid Unicode surrogate characters.') from None
        if len(raw_bytes) > 16000:
            raise ValueError('Invalid input (exceeds 16000 UTF-8 bytes).')
        if raw and self.mode == 'pty':
            with self.lock:
                raw_idle = (self._pty is not None and self._pty.poll() is None
                            and self._screen is not None and self._screen.prompt_count >= 1
                            and not self._pty_busy)
            if raw_idle:
                raise ValueError('Raw keystrokes are only accepted while an interactive program is '
                                 'running. Send a normal shell command with action="run"/"start", '
                                 'or wait for the program prompt before using raw=true.')
        if self.mode == 'pty' and not raw:
            with self.lock:
                idle = (self._pty is not None and self._pty.poll() is None
                        and not self._pty_busy)
            if idle:
                if not text.strip():
                    return self.snapshot()
                # Typing a command into an idle prompt is the same operation as `start`:
                # new run id, displayed command, timestamp, wrapper and log entry.
                return self._start_in_pty(text, self.shell or default_shell(),
                                          self.workspace, quiet=self.quiet)
        with self.lock:
            if self.mode == 'pty':
                if self._pty is None or self._pty.poll() is not None:
                    raise ValueError('No active PTY session is running.')
                started_here = False
                if raw:
                    if self._pty_busy and self._screen is not None:
                        self._input_wait_floor = self._screen.total_line_count()
                        if (self._pty_capture_start is not None
                                and getattr(self._screen, '_alt_state', None) is None):
                            floor_text, _ = self._pty_render_since(self._pty_capture_start)
                            self._input_wait_floor_chars = len(floor_text)
                        else:
                            self._input_wait_floor_chars = None
                        if '\x1b' not in text and '\r' not in text and '\n' not in text and text.strip():
                            self._pty_input_echo_text = text
                            self._pty_input_echo_lines = []
                            try:
                                self._pty_input_echo_prefix = ''.join(
                                    self._screen.grid[self._screen.row]).rstrip()
                            except (IndexError, AttributeError):
                                self._pty_input_echo_prefix = ''
                    payload = text
                else:
                    if not self._pty_busy and self._screen is not None:
                        if self._screen.prompt_count < 1 and not self._wait_for_pty_ready():
                            raise ValueError('The console shell is still starting. Try again in a moment.')
                        if self.shell == 'cmd':
                            import shell_hygiene
                            if shell_hygiene.oversized_cmd_line(text):
                                raise ValueError(shell_hygiene.CMD_LINE_TOO_LONG)
                        self._pty_start_prompt = self._screen.prompt_count
                        self._pty_start_line = self._screen.total_line_count()
                        self._pty_read_pos = self._pty_start_line
                        self._pty_read_chars = 0
                        self._reset_pty_capture(self._pty_start_line)
                        self._pty_last_cmd = text
                        try:
                            self._pty_command_prompt = ''.join(self._screen.grid[self._screen.row]).rstrip()
                        except (IndexError, AttributeError):
                            self._pty_command_prompt = ''
                        self._pty_nested_shell = self._command_starts_nested_shell(text)
                        self._pty_input_echo_prefix = ''
                        self._pty_input_echo_text = ''
                        self._pty_input_echo_lines = []
                        self._pty_prefed_echo_text = ''
                        self._input_wait_floor = None
                        self._input_wait_floor_chars = None
                        self._pty_busy = True
                        self.running = True
                        self.run_started = time.monotonic()
                        self.exit_code = None
                        started_here = True
                    elif self._screen is not None:
                        # Typing into an interactive program (REPL, ReadKey, prompt): remember the
                        # echo we are about to receive, either one line or one candidate per line of
                        # a multi-line input (their continuation prompts vary between programs).
                        self._input_wait_floor = self._screen.total_line_count()
                        if (self._pty_capture_start is not None
                                and getattr(self._screen, '_alt_state', None) is None):
                            floor_text, _ = self._pty_render_since(self._pty_capture_start)
                            self._input_wait_floor_chars = len(floor_text)
                        else:
                            self._input_wait_floor_chars = None
                        single = text.replace('\r\n', '\n').replace('\r', '\n').rstrip('\n')
                        if single and '\n' not in single:
                            self._pty_input_echo_text = single
                            self._pty_input_echo_lines = []
                            try:
                                self._pty_input_echo_prefix = ''.join(
                                    self._screen.grid[self._screen.row]).rstrip()
                            except (IndexError, AttributeError):
                                self._pty_input_echo_prefix = ''
                        else:
                            self._pty_input_echo_text = ''
                            self._pty_input_echo_prefix = ''
                            self._pty_input_echo_lines = [
                                line for line in single.split('\n') if line.strip()]
                    clean_in = text.replace('\r\n', '\r').replace('\n', '\r')
                    payload = clean_in if clean_in.endswith('\r') else clean_in + '\r'
                pty_proc = self._pty
                payload_bytes = payload.encode('utf-8')
            else:
                pty_proc = None
                if not self.running or self.proc is None or self.proc.poll() is not None:
                    raise ValueError('No running command is waiting for input.')
                if raw:
                    payload = text
                else:
                    import shell_hygiene
                    payload = shell_hygiene.format_stdin(text, self.shell or 'powershell')
                proc = self.proc
                payload_bytes = payload.encode('utf8')
        if pty_proc is not None:
            # Perform blocking ConPTY WriteFile outside self.lock so the PTY reader thread can
            # keep draining stdout while a large input write is in flight (prevents deadlock).
            try:
                pty_proc.write(payload_bytes)
            except OSError:
                with self.lock:
                    if started_here:
                        self._finish_pty_command(None)
                raise ValueError('Could not send input to the PTY session.')
            with self.lock:
                self._bump()
                return self.snapshot()
        # Perform the potentially blocking pipe write outside self.lock so the stdout reader
        # thread and snapshot()/stop()/close() can never deadlock if both pipes fill simultaneously.
        with self._stdin_lock:
            try:
                proc.stdin.write(payload_bytes)
                proc.stdin.flush()
            except (OSError, ValueError):
                raise ValueError('Could not send input to the process.')
        with self.lock:
            self._append(payload.replace('\r\n', '\n'))
            # Output appended above is the input itself, not program output: match `until` only
            # from here on. `read_new_output` still shows the input line to the model.
            self._input_wait_floor = len(self.run_output)
            self._input_wait_floor_chars = None
            self._bump()
            return self.snapshot()

    @_console_lifecycle_operation
    def start(self, command, shell, cwd, quiet=False, stdin_text=None, pty=False):
        if self._disposed:
            raise ValueError('The console tab is closed.')
        if not isinstance(command, str) or not command.strip() or '\x00' in command or len(command) > 16000:
            raise ValueError('Enter a command (maximum 16000 characters).')
        if stdin_text is not None and (not isinstance(stdin_text, str) or '\x00' in stdin_text or len(stdin_text) > 16000):
            raise ValueError('Invalid input.')
        try:
            command.encode('utf-8')
            if stdin_text is not None:
                stdin_text.encode('utf-8')
        except UnicodeEncodeError:
            raise ValueError('Command or input contains invalid Unicode surrogate characters.') from None
        shell = shell or self.shell or default_shell()
        if not self._valid_shell(shell):
            raise ValueError('Unsupported console shell.')
        if shell == 'cmd':
            import shell_hygiene
            if shell_hygiene.oversized_cmd_line(command):
                raise ValueError(shell_hygiene.CMD_LINE_TOO_LONG)
        if command.strip().lower() in ('cls', 'clear') and not pty and self.mode == 'structured':
            return self.clear()
        want_pty = bool(pty) or self.mode == 'pty'
        if want_pty and shell == 'cmd' and command.strip().lower() == 'clear':
            command = 'cls'
        if stdin_text is not None and not want_pty and shell in ('powershell', 'pwsh'):
            import shell_hygiene
            if not shell_hygiene.reads_ps_host_stdin(command):
                raise ValueError("Pre-fed input= in persistent PowerShell cannot reach native child processes "
                                 "(PowerShell's host consumes the pipe). Omit persistent=true to use stateless "
                                 "input=, or use action='start' followed by action='input'.")
        if want_pty:
            if not pty_available():
                raise ValueError('Native Windows ConPTY is not available on this system.')
            if stdin_text is not None:
                # ConPTY input is a shared keyboard buffer: whatever the command does not read
                # becomes the next command typed into the persistent shell. There is no generic
                # way to recall unread keystrokes, so never pre-feed input in PTY mode.
                raise ValueError('Pre-fed input is not supported in PTY mode because unread input '
                                 'would be executed as the next shell command. Start the command '
                                 'without input and send each answer with send_input once it asks.')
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
                start_cwd = self.workspace if (self.workspace and os.path.isdir(self.workspace)) else cwd
                self._start_session(shell, start_cwd, quiet=quiet)
            elif self.shell != shell:
                raise ValueError('Switch shells when the session is idle.')
            run_id = uuid.uuid4().hex
            self.run_id = run_id
            self._display_command = command
            self.sentinel = '__VAL_DONE__' + run_id + '__'
            self.run_output = ''
            self.run_output_truncated = False
            self._agent_read_pos = 0
            self._input_wait_floor = None
            self._input_wait_floor_chars = None
            previous_exit = self.exit_code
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
                    normalized_ps = command.replace('\r\n', '\n').replace('\r', '\n').rstrip('\n')
                    if _ps_has_named_blocks(normalized_ps):
                        ps_body = normalized_ps + '\n'
                    else:
                        ps_body = (
                            _ps_script_for_console(normalized_ps)
                            + '\nif (-not $?) { $__va_lec=(Get-Variable -Name LASTEXITCODE '
                              '-ValueOnly -ErrorAction SilentlyContinue); '
                              'if ($__va_lec) { exit $__va_lec }; exit 1 }\n'
                        )
                    with os.fdopen(fd, 'w', encoding='utf-8-sig', newline='\r\n') as tmp_file:
                        tmp_file.write(ps_body)
                    self._temp_cmd = tmp_path
                    self._pty_wrapper_path = tmp_path
                    last_kind = _ps_last_statement_kind(normalized_ps)
                    tail = ('Write-Output (' + _ps_quote(self.sentinel)
                            + " + '|' + [string]$__val_ok + '|' + [string]$__val_code + '|' + (Get-Location).Path)")
                    if last_kind == 'cmdlet':
                        code_expr = ("$__val_code = if ($__val_caught) { 1 } elseif ($__val_ok) { 0 } "
                                     "elseif ($Error.Count -eq $__val_err0 -and $__val_lec "
                                     "-and ($null -eq $__val_base_lec -or $__val_lec -ne $__val_base_lec)) { [int]$__val_lec } "
                                     "else { 1 }; ")
                    elif last_kind == 'native':
                        code_expr = ("$__val_code = if ($__val_caught) { 1 } elseif ($__val_ok) { 0 } "
                                     "elseif ($__val_lec) { [int]$__val_lec } else { 1 }; ")
                    else:
                        code_expr = ("$__val_code = if ($__val_caught) { 1 } elseif ($__val_ok) { 0 } "
                                     "elseif ($Error.Count -eq $__val_err0 -and $__val_lec) { [int]$__val_lec } "
                                     "elseif ($__val_lec -and ($null -eq $__val_base_lec "
                                     "-or $__val_lec -ne $__val_base_lec)) { [int]$__val_lec } else { 1 }; ")
                    if any(ord(ch) > 127 for ch in tmp_path):
                        import base64
                        b64_tmp = base64.b64encode(tmp_path.encode('utf-8')).decode('ascii')
                        dot_target = f"([System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64_tmp}')))"
                    else:
                        dot_target = _ps_quote(tmp_path)
                    script = (
                        "[System.Threading.Thread]::CurrentThread.CurrentUICulture='en-US'; "
                        "$__val_base_lec=if(Test-Path Variable:LASTEXITCODE){$LASTEXITCODE}else{$null}; "
                        "$__val_err0=$Error.Count; $__val_ok=$true; $__val_caught=$false; "
                        f"try {{ . {dot_target}; if (-not $?) {{ $__val_ok=$false }} }} "
                        "catch { if ($_.InvocationInfo -and $_.InvocationInfo.ScriptName -like '*val-con-*') "
                        "{ Write-Output ($_.Exception.Message + [Environment]::NewLine + $_.InvocationInfo.PositionMessage) } "
                        "else { Write-Output ($_.ToString()) }; $__val_ok=$false; $__val_caught=$true }; "
                        "$__val_lec=if(Test-Path Variable:LASTEXITCODE){$LASTEXITCODE}else{$null}; "
                        + code_expr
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
                    fd, tmp_path = tempfile.mkstemp(prefix='val-con-', suffix='.cmd', dir=self._temp_dir)
                    body = _batch_for_variables(command.replace('\r\n', '\n').replace('\r', '\n')).strip('\n').replace('\n', '\r\n') + '\r\n'
                    # Preserve lone literal `%` (e.g. `"50%"`) inside single-line structured cmd commands
                    # without doubling `%%`, `%VAR%`, `%VAR:a=b%`, `%0..%9`, `%*`, or `%~f1`.
                    if '\n' not in command.strip():
                        body = re.sub(
                            r'%%|%[A-Za-z_][A-Za-z0-9_]*(?::[^%\r\n]+)?%|%~[a-zA-Z]*[0-9]|%[0-9*]|%',
                            lambda m: '%%' if m.group(0) == '%' else m.group(0),
                            body,
                        )
                    body, _ = _cmd_rewrite_bare_exit(body)
                    with os.fdopen(fd, 'w', encoding='utf-8', newline='') as tmp_file:
                        tmp_file.write(body)
                    self._temp_cmd = tmp_path
                    self._pty_wrapper_path = tmp_path
                    # The whole sentinel stays on one input line so a command reading stdin
                    # cannot consume it. `call echo` + caret-escaped variables expands
                    # %ERRORLEVEL% and %CD% after the call without /V:ON (literal ! stays intact).
                    prefix = ''
                    if (isinstance(previous_exit, int) and not isinstance(previous_exit, bool)
                            and previous_exit != 0 and re.search(r'(?i)\berrorlevel\b', command)):
                        prefix = '@cmd /c exit %d\n' % previous_exit
                    else:
                        prefix = '@cmd /c exit 0\n'
                    # Capture the real ERRORLEVEL into a file before `cd` (which can reset
                    # ERRORLEVEL), then write cwd and only afterward emit the sentinel. This
                    # never re-expands %CD% through CALL, where '&' in a folder name would
                    # split the line and suppress completion.
                    ref_tmp = self._cmd_temp_ref(tmp_path)
                    code_file = ref_tmp + '.code'
                    cwd_file = ref_tmp + '.cwd'
                    script = (prefix + '@call "' + ref_tmp + '" & @echo off & @call echo %^errorlevel% > "'
                              + code_file + '" & @cd > "' + cwd_file + '" & @echo '
                              + self.sentinel + ' \n')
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
        self._cleanup_temp_cmd()
        self._pty_script_wrapped = False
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
        if self._last_output_at and (time.monotonic() - self._last_output_at) < 0.25:
            return False
        if self._nested_shell_child_alive():
            return False
        if self._pty_nested_shell and not self._command_may_change_prompt(self._pty_last_cmd):
            # A nested cmd inherits PROMPT (including our OSC markers) and a nested pwsh looks
            # exactly like our own prompt. Ignore those prompts while the child runs; once it
            # is gone, only the outer shell's previous prompt line is trusted (unless the command
            # itself also changed the outer prompt).
            return bool(self._pty_prompt_line and last == self._pty_prompt_line)
        # Only after a user command actually replaced the prompt (and therefore lost OSC) may
        # the old prompt line be used as a completion signal. Otherwise a program printing a
        # prompt-shaped line without a newline must not settle the command.
        if self._pty_osc_lost and self._pty_prompt_line and last == self._pty_prompt_line:
            return True
        if self._command_may_change_prompt(self._pty_last_cmd):
            if bool(re.search(r'[>$#:]$', last)) and not last.endswith(';'):
                return True
            return len(self._top_level_command_statements(self._pty_last_cmd)) <= 1
        return False

    def _nested_shell_child_alive(self):
        """True while a foreground child cmd/PowerShell process of our PTY is alive."""
        if self._pty is None:
            return False
        try:
            import psutil
            parent = psutil.Process(self._pty.pid)
            return any((child.name() or '').lower() in
                       ('cmd.exe', 'powershell.exe', 'pwsh.exe')
                       for child in parent.children(recursive=False))
        except Exception:
            return False

    def _command_starts_nested_shell(self, command):
        """Whether a top-level statement invokes another cmd/PowerShell in the foreground."""
        for statement in self._top_level_command_statements(str(command or '')):
            piece = statement.strip().lstrip('@').strip()
            if not piece:
                continue
            if self.shell != 'cmd':
                piece = re.sub(r'^&\s*', '', piece)
            token = self._first_invocation_token(piece)
            if not token:
                continue
            name = os.path.basename(token.strip('"\'')).lower()
            if name in ('cmd', 'cmd.exe', 'pwsh', 'pwsh.exe', 'powershell', 'powershell.exe'):
                return True
        return False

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

    @_console_lifecycle_operation
    def _start_in_pty(self, command, shell, cwd, quiet=False, stdin_text=None):
        if self._disposed:
            raise ValueError('The console tab is closed.')
        if shell == 'cmd':
            import shell_hygiene
            if shell_hygiene.oversized_cmd_line(command):
                raise ValueError(shell_hygiene.CMD_LINE_TOO_LONG)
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
                if (self.shell != shell and self._is_alive()
                        and (self._pty_busy or self.running)):
                    raise ValueError('A command is already running in the %s shell. '
                                     'Stop it before switching shells.' % self.shell)
                if self._pty is not None or self.reader is not None:
                    old = self._drop_session()
                need_start = True
        if old:
            self._kill(*old)
        if need_start:
            with self.lock:
                start_cwd = self.workspace if (self.workspace and os.path.isdir(self.workspace)) else cwd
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
            if self._screen is not None and self._screen.prompt_count < 1:
                if not self._wait_for_pty_ready():
                    raise ValueError('The console shell is still starting. Try again in a moment.')
            if self._pty_busy:
                if not self._looks_like_lost_pty_prompt():
                    raise ValueError('A command is already running. Stop it first.')
                # The user/agent command replaced the prompt and with it our OSC 133;D marker:
                # the visible shell prompt means the previous command is really over.
                self._finish_pty_command(None)
                self._pty_osc_lost = True
            # Multi-line scripts run as one temporary script (one completion marker); single-line
            # commands are sent exactly as provided.
            sent_command = self._pty_script_command(command, shell)
            if sent_command != command:
                self._display_history.append((sent_command, command))
                if len(self._display_history) > 400:
                    self._display_history = self._display_history[-400:]
            try:
                self._pty_command_prompt = ''.join(self._screen.grid[self._screen.row]).rstrip() if self._screen is not None else ''
            except (IndexError, AttributeError):
                self._pty_command_prompt = ''
            run_id = uuid.uuid4().hex
            self.run_id = run_id
            self._display_command = command
            self.run_output = ''
            self.run_output_truncated = False
            self._pty_start_prompt = self._screen.prompt_count if self._screen is not None else 0
            self._pty_start_line = self._screen.total_line_count() if self._screen is not None else 0
            self._pty_read_pos = self._pty_start_line
            self._pty_read_chars = 0
            self._reset_pty_capture(self._pty_start_line)
            self._pty_last_cmd = sent_command
            self._pty_nested_shell = self._command_starts_nested_shell(command)
            self._pty_input_echo_prefix = ''
            self._pty_input_echo_text = ''
            self._pty_input_echo_lines = []
            single_prefed = ''
            if stdin_text is not None:
                normalized_prefed = str(stdin_text).replace('\r\n', '\n').replace('\r', '\n').rstrip('\n')
                if normalized_prefed and '\n' not in normalized_prefed:
                    single_prefed = normalized_prefed
            self._pty_prefed_echo_text = single_prefed
            self._input_wait_floor = None
            self._input_wait_floor_chars = None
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
            lines = sent_command.replace('\r\n', '\n').replace('\r', '\n').rstrip('\n').split('\n')
            payload = '\r'.join(lines) + '\r'
            delayed_stdin = None
            if stdin_text is not None:
                in_clean = stdin_text.replace('\r\n', '\r').replace('\n', '\r')
                in_payload = in_clean if in_clean.endswith('\r') else in_clean + '\r'
                if shell in ('powershell', 'pwsh'):
                    # PowerShell/PSReadLine discards input written together with the command line;
                    # deliver it separately after the command echo has been accepted.
                    delayed_stdin = in_payload
                else:
                    payload += in_payload
            try:
                self._pty.write(payload.encode('utf-8'))
            except OSError:
                self._finish_pty_command(None)
                raise ValueError('Could not write command to ConPTY session.')
            if delayed_stdin is not None:
                self._deliver_ps_prefed_input(delayed_stdin, run_id)
            self._bump()
            return self.snapshot()

    def _deliver_ps_prefed_input(self, data, run_id):
        """Deliver stdin to a PowerShell PTY after its command line was accepted.

        Writing input together with the command (or within ~0.1 s) loses it in PSReadLine. Wait
        until the echoed command advanced the cursor and a short PowerShell settle elapsed (pwsh
        needs ~0.1 s, Windows PowerShell 5.1 ~0.15 s); bounded fallback if no line advance is seen.
        A command that already finished is never given stray input at its prompt.
        """
        start_line = self._pty_start_line
        started = time.monotonic()
        ready_at = started + 0.20
        deadline = started + 0.60
        while True:
            if not (self.running and self._pty_busy and self.run_id == run_id
                    and self._pty is not None and self._pty.poll() is None):
                return False
            now = time.monotonic()
            advanced = self._screen is not None and self._screen.total_line_count() > start_line
            if (advanced and now >= ready_at) or now >= deadline:
                try:
                    self._pty.write(data.encode('utf-8'))
                except OSError:
                    return False
                return True
            wait_for = min(0.05, deadline - now)
            if advanced:
                wait_for = min(wait_for, max(0.005, ready_at - now))
            self._cond.wait(timeout=max(0.005, wait_for))

    def interrupt(self, wait_seconds=1.5):
        """Try to terminate only the running command's child processes so cwd/env stay alive.
        In ConPTY mode sends real Ctrl+C (\\x03) without killing the shell.
        Falls back to stop() if a structured shell itself remains blocked (e.g. Start-Sleep cmdlet)."""
        if self.mode == 'pty':
            return self._pty_ctrl_c(wait_seconds)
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
        if snap.get('stopped'):
            snap['note'] = ('Ctrl+C could not interrupt the structured command without ending its '
                            'shell; the session was reset and cwd/variables are gone.')
        return snap

    def stop(self):
        sandbox_thread = None
        pty_idle = False
        with self.lock:
            if self.mode == 'pty':
                if self._pty is None and self.reader is None:
                    snap = self.snapshot()
                    snap['stopped'] = False
                    return snap
                pty_idle = not (self.running or self._pty_busy)
                old = self._drop_session(mark=True)
            else:
                sandbox_alive = (self.proc is None and self._sandbox_thread is not None
                                 and self._sandbox_thread.is_alive())
                shell_dead = (self.proc is not None and self.proc.poll() is not None
                              and (self.reader is not None
                                   or getattr(self.proc, '_va_job', None) is not None))
                if not self.running and not sandbox_alive and not shell_dead:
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
        if pty_idle:
            snap['note'] = 'No command was running; the PTY session was closed.'
        elif sandbox_thread is not None and sandbox_thread.is_alive():
            snap['note'] = ('Cancellation requested, but the Sandbox command is still stopping. '
                            'Wait before starting another command.')
        return snap

    def clear(self):
        with self.lock:
            if self.mode == 'structured' and self.running:
                raise ValueError('Stop the command before clearing its output.')
            self.output = ''
            self.run_output = ''
            self.run_output_truncated = False
            self.offset = 0
            self._clear_epoch += 1
            self._agent_read_pos = 0
            self._input_wait_floor = None
            self._input_wait_floor_chars = None
            self._pty_input_echo_lines = []
            self._pty_read_pos = 0
            self._pty_read_chars = 0
            if self._screen is not None:
                self._screen.clear()
                self._pty_start_line = self._screen.total_line_count()
                self._reset_pty_capture(self._pty_start_line if self.mode == 'pty' else None)
            if self.mode == 'structured':
                self.run_id = None
                self.exit_code = None
                self.duration_ms = None
            self._bump()
            return self.snapshot()

    @_console_lifecycle_operation
    def run_sandboxed(self, command, shell, cwd, timeout=60):
        """Run one isolated command in Sandbox mode via the verified Microsoft MXC container.

        Always stateless per command, confined strictly to `cwd`, no network, no host shell process,
        no ConPTY. Updates the tab asynchronously so the UI remains responsive.
        """
        if self._disposed:
            raise ValueError('The console tab is closed.')
        if not isinstance(command, str) or not command.strip() or '\x00' in command or len(command) > 16000:
            raise ValueError('Enter a command (maximum 16000 characters).')
        try:
            command.encode('utf-8')
        except UnicodeEncodeError:
            raise ValueError('Command contains invalid Unicode surrogate characters.') from None
        sh = str(shell or 'cmd').strip().lower()
        if sh == 'pwsh':
            sh = 'powershell'
        if sh not in ('cmd', 'powershell'):
            raise ValueError('In Sandbox mode, shell must be cmd or powershell.')
        if timeout is not None:
            if isinstance(timeout, bool) or not isinstance(timeout, (int, float, str)):
                raise ValueError('timeout must be a number between 5 and 300.')
            try:
                timeout = max(5, min(int(timeout), 300))
            except (ValueError, TypeError, OverflowError):
                raise ValueError('timeout must be a number between 5 and 300.') from None
        if sh == 'cmd':
            import shell_hygiene
            if shell_hygiene.oversized_cmd_line(command):
                raise ValueError(shell_hygiene.CMD_LINE_TOO_LONG)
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
            self._input_wait_floor = None
            self._input_wait_floor_chars = None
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
                    if self._sandbox_thread is th:
                        self._sandbox_thread = None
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
        # Split out the last token (respecting an unclosed opening quote that may contain spaces).
        m = re.search(r'(?:^|\s)(")([^"]*)$', text) or re.search(r'(?:^|\s)()([^\s"]*)$', text)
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
                if confine_root and (entry.is_symlink() or (hasattr(entry, 'is_junction') and entry.is_junction())):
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

    @_console_lifecycle_operation
    def close(self):
        sandbox_thread = None
        with self.lock:
            if self._disposed:
                return
            self._disposed = True
            sandbox_thread = self._sandbox_thread
            old = self._drop_session(mark=False)
        self._kill(*old)
        if sandbox_thread is not None and sandbox_thread.is_alive() and hasattr(sandbox_thread, 'join'):
            sandbox_thread.join(timeout=3)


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
        name = str(shell or '').strip().lower()
        base = 'cmd' if name == 'cmd' else ('ps7' if name == 'pwsh' else 'ps')
        return f'{base}_pty' if pty else base

    def _remember_agent_tab(self, owner, tab, key=None):
        """Record an agent tab as the owner's (or legacy) default; caller holds self.lock."""
        tid = tab.tab_id
        self._agent_owned.add(tid)
        tab.owner_id = owner or None
        if tab.owner_workspace and '|' in tab.owner_workspace:
            ws_owner = tab.owner_workspace.rsplit('|', 1)[1]
            if ws_owner != (owner or ''):
                tab.owner_workspace = None
        # Detach this tab from any other conversation's owner mappings.
        for other, mapping in list(self._agent_tab_ids_by_owner.items()):
            if owner and other == owner:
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
        if owner:
            # Also detach from legacy/ownerless mappings so a later ownerless call never hijacks it.
            self._agent_tab_ids = {k: v for k, v in self._agent_tab_ids.items() if v != tid}
            if self._agent_tab_id == tid:
                self._agent_tab_id = next(iter(self._agent_tab_ids.values()), None)
            if key:
                self._agent_tab_ids_by_owner.setdefault(owner, {})[key] = tid
            self._agent_tab_id_by_owner[owner] = tid
        else:
            if key:
                self._agent_tab_ids[key] = tid
            self._agent_tab_id = tid

    def _owner_owns_tab(self, owner, tab_id):
        """Whether this owner has a claim on an agent-owned tab (caller holds self.lock)."""
        if not owner or not tab_id or owner == '__invalid_owner__':
            return False
        tab = self.tabs.get(tab_id)
        if tab is not None and getattr(tab, 'owner_id', None) == '__invalid_owner__':
            return False
        if tab is not None and getattr(tab, 'owner_id', None) == owner:
            return True
        mapping = self._agent_tab_ids_by_owner.get(owner, {})
        if tab_id in mapping.values() or self._agent_tab_id_by_owner.get(owner) == tab_id:
            return True
        owner_workspace = getattr(tab, 'owner_workspace', '') if tab is not None else ''
        return bool(owner_workspace and owner_workspace.endswith('|' + owner))

    def _notify(self):
        with self.lock:
            self.seq += 1
            self._cond.notify_all()

    def wait_change(self, since_seq, timeout=1.0):
        with self.lock:
            if self.seq == since_seq:
                self._cond.wait(timeout=timeout)
            return self.seq

    @staticmethod
    def _norm_owner(owner_id):
        """Normalize owner_id; explicit whitespace-only strings must never downgrade to unscoped legacy mode."""
        if owner_id is None or owner_id == '':
            return ''
        s = str(owner_id).strip()
        return s if s else '__invalid_owner__'

    def _get(self, tab_id=None, prefer_agent=False, shell_name=None, pty=False, owner_id=None,
             allow_other_owner=False):
        with self.lock:
            tid = str(tab_id or '').strip()
            owner = self._norm_owner(owner_id)
            if not tid:
                if prefer_agent:
                    if owner:
                        if shell_name:
                            mapping = self._agent_tab_ids_by_owner.get(owner, {})
                            sh_tab = mapping.get(self._agent_shell_key(shell_name, pty=pty))
                            if not sh_tab and shell_name in ('powershell', 'pwsh'):
                                want_mode = 'pty' if pty else 'structured'
                                exact = [candidate for candidate in self.tabs.values()
                                         if candidate.tab_id in self._agent_owned
                                         and self._owner_owns_tab(owner, candidate.tab_id)
                                         and (candidate.shell or '') == shell_name
                                         and candidate.mode == want_mode]
                                if exact:
                                    running = [candidate for candidate in exact if candidate.running]
                                    sh_tab = (running or exact)[-1].tab_id
                            if not pty:
                                other = mapping.get(self._agent_shell_key(shell_name, pty=True))
                                other_tab = self.tabs.get(other) if other else None
                                current = self.tabs.get(sh_tab) if sh_tab else None
                                if other_tab is not None and other_tab.running and not (
                                        current is not None and current.running):
                                    sh_tab = other
                            if sh_tab and sh_tab in self.tabs:
                                tid = sh_tab
                        if not tid:
                            own_tab = self._agent_tab_id_by_owner.get(owner)
                            if own_tab and own_tab in self.tabs:
                                tid = own_tab
                    else:
                        if shell_name:
                            mapping = self._agent_tab_ids
                            sh_tab = mapping.get(self._agent_shell_key(shell_name, pty=pty))
                            if not pty:
                                other = mapping.get(self._agent_shell_key(shell_name, pty=True))
                                other_tab = self.tabs.get(other) if other else None
                                current = self.tabs.get(sh_tab) if sh_tab else None
                                if other_tab is not None and other_tab.running and not (
                                        current is not None and current.running):
                                    sh_tab = other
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
            if (owner and not allow_other_owner and tab.tab_id in self._agent_owned
                    and not self._owner_owns_tab(owner, tab.tab_id)):
                raise ValueError('That console tab belongs to another conversation. Start a command '
                                 'with action="run", or open your own tab with tab_id="new".')
            return tab

    def _agent_running(self, owner_id=None):
        owner = self._norm_owner(owner_id)
        with self.lock:
            ids = set(self._agent_owned) | set(self._agent_tab_ids.values())
            if self._agent_tab_id:
                ids.add(self._agent_tab_id)
            if owner:
                tabs = [self.tabs[tid] for tid in ids if tid in self.tabs and self._owner_owns_tab(owner, tid)]
            else:
                tabs = [self.tabs[tid] for tid in ids if tid in self.tabs]
        return any(t.running for t in tabs)

    def _visible_active_id(self, owner_id, tabs):
        if not self._norm_owner(owner_id):
            return self.active_id
        visible_ids = [t['id'] for t in tabs]
        if self.active_id in visible_ids:
            return self.active_id
        return visible_ids[-1] if visible_ids else ''

    def list_tabs(self, owner_id=None):
        with self.lock:
            ordered = [(tid, self.tabs.get(tid)) for tid in self.order]
            agent_ids = set(self._agent_owned) | set(self._agent_tab_ids.values())
            if self._agent_tab_id:
                agent_ids.add(self._agent_tab_id)
            owner = self._norm_owner(owner_id)
            allowed = None
            if owner:
                allowed = {tid for tid, c in ordered if c is not None and self._owner_owns_tab(owner, tid)}
        out = []
        for tid, c in ordered:
            if not c:
                continue
            if allowed is not None and tid in agent_ids and tid not in allowed:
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

    def _get_ui_scoped(self, tab_id, ui, shell_name=None, pty=False, owner_id=None):
        """Resolve a tab for snapshot/snapshot_delta. When ui=True and owner_id is set with no
        explicit tab_id, prefer the globally active tab if visible to this owner, else fall back
        to a visible tab (or None when zero tabs are visible to this owner)."""
        if ui and owner_id and not tab_id:
            visible = self.list_tabs(owner_id=owner_id)
            if not visible:
                return None
            vis_ids = [t['id'] for t in visible]
            pick = self.active_id if self.active_id in vis_ids else vis_ids[-1]
            return self._get(pick, prefer_agent=False, shell_name=shell_name, pty=pty, owner_id=owner_id)
        return self._get(tab_id, prefer_agent=(bool(owner_id) or not ui) and not tab_id,
                         shell_name=shell_name, pty=pty, owner_id=owner_id)

    def _empty_ui_snapshot(self, access_mode='full_pc'):
        is_sb = str(access_mode or 'full_pc') != 'full_pc'
        with self.lock:
            return {
                'tab_id': '', 'title': '', 'mode': 'structured', 'shell': 'cmd',
                'cwd': '', 'running': False, 'exit_code': None, 'output': '',
                'run_text': '', 'display_text': '', 'active_tab': '', 'tabs': [],
                'access_mode': 'sandbox' if is_sb else 'full_pc',
                'available_shells': ['cmd', 'powershell'] if is_sb else available_shells(),
                'pty_available': False if is_sb else pty_available(),
                'agent_running': False, 'hub_seq': self.seq,
            }

    def snapshot(self, tab_id=None, ui=False, shell_name=None, full=False, pty=False, access_mode='full_pc',
                 owner_id=None):
        tab = self._get_ui_scoped(tab_id, ui, shell_name=shell_name, pty=pty, owner_id=owner_id)
        if tab is None:
            return self._empty_ui_snapshot(access_mode=access_mode)
        data = tab.snapshot(full=full)
        eff_owner = owner_id if (owner_id or not ui) else None
        tabs = self.list_tabs(owner_id=eff_owner)
        is_sb = str(access_mode or 'full_pc') != 'full_pc'
        with self.lock:
            data['active_tab'] = tab.tab_id if (ui and eff_owner) else self._visible_active_id(eff_owner, tabs)
            data['tabs'] = tabs
            data['access_mode'] = 'sandbox' if is_sb else 'full_pc'
            data['available_shells'] = ['cmd', 'powershell'] if is_sb else available_shells()
            if is_sb:
                if data.get('shell') == 'pwsh':
                    data['shell'] = 'cmd'
                for _t in tabs:
                    if isinstance(_t, dict) and _t.get('shell') == 'pwsh':
                        _t['shell'] = 'cmd'
                for _c in data.get('commands') or ():
                    if isinstance(_c, dict) and _c.get('shell') == 'pwsh':
                        _c['shell'] = 'cmd'
            data['pty_available'] = False if is_sb else pty_available()
            data['agent_running'] = self._agent_running(owner_id=eff_owner)
            data['hub_seq'] = self.seq
        return data

    def snapshot_delta(self, tab_id=None, since_total=None, since_session=None, ui=True, access_mode='full_pc',
                       owner_id=None):
        tab = self._get_ui_scoped(tab_id, ui, owner_id=owner_id)
        if tab is None:
            return self._empty_ui_snapshot(access_mode=access_mode)
        data = tab.snapshot_delta(since_total, since_session)
        eff_owner = owner_id if (owner_id or not ui) else None
        tabs = self.list_tabs(owner_id=eff_owner)
        is_sb = str(access_mode or 'full_pc') != 'full_pc'
        with self.lock:
            data['active_tab'] = tab.tab_id if (ui and eff_owner) else self._visible_active_id(eff_owner, tabs)
            data['tabs'] = tabs
            data['access_mode'] = 'sandbox' if is_sb else 'full_pc'
            data['available_shells'] = ['cmd', 'powershell'] if is_sb else available_shells()
            if is_sb:
                if data.get('shell') == 'pwsh':
                    data['shell'] = 'cmd'
                for _t in tabs:
                    if isinstance(_t, dict) and _t.get('shell') == 'pwsh':
                        _t['shell'] = 'cmd'
                for _c in data.get('commands') or ():
                    if isinstance(_c, dict) and _c.get('shell') == 'pwsh':
                        _c['shell'] = 'cmd'
            data['pty_available'] = False if is_sb else pty_available()
            data['agent_running'] = self._agent_running(owner_id=eff_owner)
            data['hub_seq'] = self.seq
        return data

    def lockdown_for_sandbox(self):
        """Immediately terminate all live Full-PC shell/ConPTY sessions and clear carried-over state
        when switching down from Full-PC to Sandbox mode."""
        with self.lock:
            old_tabs = list(self.tabs.values())
            self._counter += 1
            new_id = 't%d' % self._counter
            fresh = Console(new_id, 'Terminal 1', mode='structured')
            fresh.shell = 'cmd'
            fresh.on_change = self._notify
            self.tabs = {new_id: fresh}
            self.order = [new_id]
            self.active_id = new_id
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
        try:
            return self.snapshot(new_id, ui=True, access_mode='sandbox')
        except ValueError:
            return self.snapshot(self.active_id, ui=True, access_mode='sandbox')

    def reset_for_full_pc(self):
        """Reset sandbox-tainted console tabs when switching from Sandbox to Full-PC so stale
        Sandbox cwd, PowerShell 5.1 shell, and output never leak into Full-PC."""
        with self.lock:
            old_tabs = list(self.tabs.values())
            self._counter += 1
            new_id = 't%d' % self._counter
            fresh = Console(new_id, 'Terminal 1', mode='structured')
            fresh.shell = default_shell()
            fresh.on_change = self._notify
            self.tabs = {new_id: fresh}
            self.order = [new_id]
            self.active_id = new_id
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
        try:
            return self.snapshot(new_id, ui=True, access_mode='full_pc')
        except ValueError:
            return self.snapshot(self.active_id, ui=True, access_mode='full_pc')

    def run_sandboxed(self, command, shell, cwd, tab_id=None, timeout=60):
        tab = self._get(tab_id)
        tab.run_sandboxed(command, shell, cwd, timeout=timeout)
        return self.snapshot(tab.tab_id, ui=True, access_mode='sandbox')

    def new_tab(self, shell=None, cwd=None, title=None, mode='structured', cols=120, rows=32, agent=False,
                owner_id=None):
        shell = shell or default_shell()
        owner = self._norm_owner(owner_id)
        if owner == '__invalid_owner__':
            raise ValueError('Invalid console tab owner.')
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
                self._remember_agent_tab(owner, tab, self._agent_shell_key(shell, pty=(mode == 'pty')))
                if owner and cwd:
                    ws = self._norm_ws(cwd)
                    if ws:
                        tab.owner_workspace = ws + '|' + owner
            else:
                self.active_id = tid
            self._notify()
        return self.snapshot(tid, owner_id=owner or None)

    def select_tab(self, tab_id, owner_id=None):
        owner = self._norm_owner(owner_id)
        tab = self._get(tab_id, owner_id=owner or None)
        if owner:
            self._ensure_not_user_tab(tab, owner)
        with self.lock:
            self.active_id = tab.tab_id
            self._notify()
        return self.snapshot(tab.tab_id, owner_id=owner or None)

    def rename_tab(self, tab_id, title, owner_id=None):
        name = str(title or '').strip()[:40]
        if not name:
            raise ValueError('Enter a name for the tab.')
        owner = self._norm_owner(owner_id)
        tab = self._get(tab_id, owner_id=owner or None)
        if owner:
            self._ensure_not_user_tab(tab, owner)
        with tab.lock:
            tab.title = name
        self._notify()
        return self.snapshot(tab.tab_id, owner_id=owner or None)

    def _forget_agent_tab_locked(self, tid):
        """Drop every agent-side reference to a tab that is being closed or released."""
        self._agent_owned.discard(tid)
        self._agent_tab_ids = {k: v for k, v in self._agent_tab_ids.items() if v != tid}
        for other_owner, mapping in list(self._agent_tab_ids_by_owner.items()):
            cleaned = {k: v for k, v in mapping.items() if v != tid}
            if cleaned:
                self._agent_tab_ids_by_owner[other_owner] = cleaned
            else:
                self._agent_tab_ids_by_owner.pop(other_owner, None)
            if self._agent_tab_id_by_owner.get(other_owner) == tid:
                if cleaned:
                    self._agent_tab_id_by_owner[other_owner] = next(reversed(cleaned.values()))
                else:
                    self._agent_tab_id_by_owner.pop(other_owner, None)
        if self._agent_tab_id == tid:
            self._agent_tab_id = next(iter(self._agent_tab_ids.values()), None)

    def close_tab(self, tab_id, owner_id=None):
        with self.lock:
            owner = self._norm_owner(owner_id)
            tid = str(tab_id or '').strip()
            if not tid:
                if owner:
                    own_tid = self._agent_tab_id_by_owner.get(owner)
                    tid = own_tid if (own_tid and own_tid in self.tabs) else self.active_id
                else:
                    tid = self.active_id
            if tid not in self.tabs:
                raise ValueError('That console tab does not exist.')
            if owner:
                if tid not in self._agent_owned:
                    raise ValueError('That console tab belongs to the user and cannot be closed by an agent.')
                if not self._owner_owns_tab(owner, tid):
                    raise ValueError('That console tab belongs to another conversation.')
            if len(self.order) <= 1:
                raise ValueError('At least one console tab must remain open.')
            tab = self.tabs.pop(tid, None)
            self.order = [x for x in self.order if x != tid]
            if self.active_id == tid:
                self.active_id = self.order[-1]
            self._forget_agent_tab_locked(tid)
            self._notify()
        tab.close()
        try:
            return self.snapshot(self.active_id, owner_id=owner or None)
        except ValueError:
            # The close already committed; an active tab of another conversation must not turn
            # that successful operation into an error.
            tabs = self.list_tabs(owner_id=owner or None)
            with self.lock:
                return {'active_tab': self._visible_active_id(owner or None, tabs), 'tabs': tabs}

    def release_workspace(self, owner_id=None, root=None):
        """Stop shells bound to a conversation being deleted and release its folder.

        Windows keeps a folder busy while a process has its working directory inside it. Closing
        those tabs (or, for the last remaining tab, dropping its session) lets the sandbox folder
        be removed at once instead of leaving an empty folder behind.
        """
        owner = self._norm_owner(owner_id)
        base = self._norm_ws(root)

        def inside(path):
            if not base or not path:
                return False
            candidate = self._norm_ws(path)
            if not candidate:
                return False
            try:
                return os.path.commonpath([base, candidate]) == base
            except ValueError:
                return False

        with self.lock:
            targets = []
            for tid, tab in self.tabs.items():
                owner_ws = getattr(tab, 'owner_workspace', None)
                owned = bool(owner) and (
                    getattr(tab, 'owner_id', None) == owner
                    or bool(owner_ws and '|' in owner_ws and owner_ws.rsplit('|', 1)[1] == owner))
                ws_root = owner_ws.split('|', 1)[0] if owner_ws else None
                if owned or inside(getattr(tab, 'workspace', None)) or inside(ws_root):
                    targets.append(tid)
        released = 0
        for tid in targets:
            with self.lock:
                if tid not in self.tabs:
                    continue
                last = len(self.tabs) <= 1
                tab = self.tabs.get(tid) if last else None
                if last and tab is not None:
                    self._forget_agent_tab_locked(tid)
            if not last:
                try:
                    self.close_tab(tid)
                    released += 1
                except ValueError:
                    # Another thread may have closed all other tabs meanwhile: release this last
                    # tab's session instead of leaving its working directory locked.
                    with self.lock:
                        tab = self.tabs.get(tid)
                        if tab is None:
                            continue
                        self._forget_agent_tab_locked(tid)
                    with tab.lock:
                        old = tab._drop_session(mark=False)
                        tab.workspace = None
                        tab.owner_workspace = None
                        tab.owner_id = None
                    try:
                        tab._kill(*old)
                    except Exception:
                        pass
                    released += 1
                    self._notify()
                continue
            if tab is None:
                continue
            with tab.lock:
                old = tab._drop_session(mark=False)
                tab.workspace = None
                tab.owner_workspace = None
                tab.owner_id = None
            try:
                tab._kill(*old)
            except Exception:
                pass
            released += 1
            self._notify()
        return released

    def warm(self, shell, cwd, tab_id=None, mode=None, owner_id=None):
        tab = self._get(tab_id, prefer_agent=bool(owner_id) and not tab_id, owner_id=owner_id)
        self._ensure_not_user_tab(tab, owner_id)
        tab.warm(shell, cwd, mode=mode)
        return self.snapshot(tab.tab_id, owner_id=owner_id)

    def resize(self, cols, rows, tab_id=None, owner_id=None):
        owner = self._norm_owner(owner_id)
        tab = self._get(tab_id, prefer_agent=bool(owner) and not tab_id, owner_id=owner or None)
        if owner:
            self._ensure_not_user_tab(tab, owner)
        tab.resize(cols, rows)
        return self.snapshot(tab.tab_id, owner_id=owner or None)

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
            tab.run_output_truncated = False
            tab.offset = 0
            tab.run_id = None
            tab.exit_code = None
            tab.duration_ms = None
            tab.commands = []
            tab._agent_read_pos = 0
            tab._pty_read_pos = 0
            tab._pty_read_chars = 0
            tab._pty_busy = False
            tab._pty_bytes = 0
            tab._display_command = ''
            tab._pty_last_cmd = ''
            tab._pty_wrapper_path = None
            tab._display_history = []
            tab._reset_pty_capture(None)
            if tab._screen is not None:
                tab._screen.clear()
            tab.workspace = str(new_cwd) if new_cwd else None
            tab.owner_workspace = new_ws
            tab.owner_id = new_ws.rsplit('|', 1)[1] if (new_ws and '|' in new_ws) else None
        tab._kill(*old)

    def start(self, command, shell, cwd, tab_id=None, agent=False, stdin_text=None, pty=False, workspace_root=None,
              owner_id=None, title=None):
        if not isinstance(command, str) or not command.strip() or '\x00' in command or len(command) > 16000:
            raise ValueError('Enter a command (maximum 16000 characters).')
        try:
            command.encode('utf-8')
        except UnicodeEncodeError:
            raise ValueError('Command contains invalid Unicode surrogate characters.') from None
        explicit_shell = str(shell).strip().lower() if shell else None
        if explicit_shell is not None and explicit_shell not in available_shells():
            raise ValueError('Unsupported console shell.')
        shell = explicit_shell
        import shell_hygiene
        if shell == 'cmd' and shell_hygiene.oversized_cmd_line(command):
            raise ValueError(shell_hygiene.CMD_LINE_TOO_LONG)
        if stdin_text is not None and (not isinstance(stdin_text, str)
                                       or '\x00' in stdin_text or len(stdin_text) > 16000):
            raise ValueError('Invalid input.')
        if pty and stdin_text is not None:
            raise ValueError('Pre-fed input is not supported in PTY mode because unread input '
                             'would be executed as the next shell command.')
        owner = self._norm_owner(owner_id)
        ws_key = self._norm_ws(workspace_root) if workspace_root else None
        if ws_key and owner:
            # Two chats can share one project folder; the conversation id keeps their shell state apart.
            ws_key += '|' + owner
        if agent and str(tab_id or '').strip().lower() == 'new':
            created = self.new_tab(shell, cwd, title=title or None, mode='pty' if pty else 'structured',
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
                        if getattr(tab, 'owner_id', None):
                            raise ValueError('The shared console reached its %d-tab limit with tabs of other '
                                             'conversations. Close an unused tab or stop it first.' % MAX_TABS)
                else:
                    tab = self.tabs[existing_id]
                user_busy_tab = tab.tab_id not in self._agent_owned and (tab.running or tab._pty_busy)
                if not user_busy_tab:
                    self._remember_agent_tab(owner, tab, key)
            # Zero cross-conversation carryover: if this agent tab belonged to another conversation/workspace,
            # reset its shell process, env, cwd and output cleanly before running.
            with tab._lifecycle_lock:
                if (pty or tab.mode == 'pty') and stdin_text is not None:
                    raise ValueError('Pre-fed input is not supported in PTY mode because unread input '
                                     'would be executed as the next shell command.')
                if tab.tab_id not in self._agent_owned and (tab.running or tab._pty_busy):
                    raise ValueError('That console tab belongs to the user and is running a command. '
                                     'Wait for it to finish, or open your own tab with tab_id="new".')
                if ws_key and tab.owner_workspace and tab.owner_workspace != ws_key:
                    self._reset_tab_for_workspace(tab, ws_key, cwd)
                elif ws_key and not tab.owner_workspace:
                    tab.owner_workspace = ws_key
                tab.start(command, target_shell, cwd, quiet=True, stdin_text=stdin_text, pty=bool(pty))
            return self.snapshot(tab.tab_id, owner_id=owner or None)
        if tab_id and str(tab_id).strip() not in self.tabs:
            raise ValueError(f'Console tab {tab_id!r} does not exist. Use tab_id="new" to open a dedicated '
                             'tab, or action="tabs" to list the existing tabs.')
        tab = self._get(tab_id, prefer_agent=bool(agent) and not tab_id, owner_id=owner,
                        allow_other_owner=True)
        with tab._lifecycle_lock:
            if (pty or tab.mode == 'pty') and stdin_text is not None:
                raise ValueError('Pre-fed input is not supported in PTY mode because unread input '
                                 'would be executed as the next shell command.')
            if agent and tab.tab_id not in self._agent_owned and (tab.running or tab._pty_busy):
                raise ValueError('That console tab belongs to the user and is running a command. '
                                 'Wait for it to finish, or open your own tab with tab_id="new".')
            if agent:
                other_owner = bool(
                    owner and tab.tab_id in self._agent_owned
                    and not self._owner_owns_tab(owner, tab.tab_id)
                )
                if other_owner:
                    if tab.running or tab._pty_busy:
                        raise ValueError('The shared console is running a command for another conversation. '
                                         'Wait for it to finish or stop it, or open a new tab with tab_id="new".')
                    if tab_id:
                        raise ValueError('That console tab belongs to another conversation. '
                                         'Use tab_id="new" to open your own tab, or action="tabs" to list your tabs.')
                effective_ws = ws_key or (self._norm_ws(cwd) + '|' + owner if (cwd and owner) else None)
                if (effective_ws and tab.owner_workspace and tab.owner_workspace != effective_ws) or other_owner:
                    self._reset_tab_for_workspace(tab, effective_ws, cwd)
                elif effective_ws and not tab.owner_workspace:
                    tab.owner_workspace = effective_ws
                with self.lock:
                    tkey = self._agent_shell_key(shell or tab.shell or default_shell(),
                                                 pty=bool(pty) or tab.mode == 'pty')
                    self._remember_agent_tab(owner, tab, tkey)
            effective_shell = shell or tab.shell or default_shell()
            if effective_shell == 'cmd' and shell_hygiene.oversized_cmd_line(command):
                raise ValueError(shell_hygiene.CMD_LINE_TOO_LONG)
            tab.start(command, effective_shell, cwd, quiet=bool(agent), stdin_text=stdin_text,
                      pty=bool(pty) or tab.mode == 'pty')
        return self.snapshot(tab.tab_id, owner_id=owner or None)

    def _ensure_not_user_tab(self, tab, owner_id):
        """Prevent conversation-scoped agents from injecting into, signalling, or killing a user tab."""
        owner = self._norm_owner(owner_id)
        if owner and tab.tab_id not in self._agent_owned:
            raise ValueError('That console tab belongs to the user. Start a command with action="run" '
                             'or open your own tab with tab_id="new".')

    def interrupt(self, tab_id=None, shell_name=None, owner_id=None, pty=False):
        tab = self._get(tab_id, prefer_agent=not tab_id, shell_name=shell_name, pty=pty, owner_id=owner_id)
        self._ensure_not_user_tab(tab, owner_id)
        snap = tab.interrupt()
        eff_owner = owner_id or None
        tabs = self.list_tabs(owner_id=eff_owner)
        with self.lock:
            snap['active_tab'] = self._visible_active_id(eff_owner, tabs)
            snap['tabs'] = tabs
            snap['available_shells'] = available_shells()
            snap['pty_available'] = pty_available()
            snap['agent_running'] = self._agent_running(owner_id=eff_owner)
            snap['hub_seq'] = self.seq
        return snap

    def send_signal(self, signal_name='ctrl_c', tab_id=None, shell_name=None, owner_id=None, pty=False):
        tab = self._get(tab_id, prefer_agent=not tab_id, shell_name=shell_name, pty=pty, owner_id=owner_id)
        self._ensure_not_user_tab(tab, owner_id)
        snap = tab.send_signal(signal_name)
        eff_owner = owner_id or None
        tabs = self.list_tabs(owner_id=eff_owner)
        with self.lock:
            snap['active_tab'] = self._visible_active_id(eff_owner, tabs)
            snap['tabs'] = tabs
            snap['available_shells'] = available_shells()
            snap['pty_available'] = pty_available()
            snap['agent_running'] = self._agent_running(owner_id=eff_owner)
            snap['hub_seq'] = self.seq
        return snap

    def send_input(self, text, tab_id=None, shell_name=None, raw=False, owner_id=None, pty=False):
        tab = self._get(tab_id, prefer_agent=not tab_id, shell_name=shell_name, pty=pty, owner_id=owner_id)
        self._ensure_not_user_tab(tab, owner_id)
        tab.send_input(text, raw=raw)
        return self.snapshot(tab.tab_id, owner_id=owner_id or None)

    def wait_output(self, tab_id=None, shell_name=None, until=None, timeout=15.0, quiet_seconds=2.5, cancel_event=None,
                    wait_for_finish=False, owner_id=None, pty=False):
        tab = self._get(tab_id, prefer_agent=not tab_id, shell_name=shell_name, pty=pty, owner_id=owner_id)
        self._ensure_not_user_tab(tab, owner_id)
        matched, quiet_settled = tab.wait_until(
            until=until, timeout=timeout, quiet_seconds=quiet_seconds,
            cancel_event=cancel_event, wait_for_finish=wait_for_finish,
        )
        new_chunk = tab.read_new_output(advance=True)
        snap = self.snapshot(tab.tab_id, owner_id=owner_id or None)
        snap['new_output'] = new_chunk
        snap['until_found'] = bool(matched)
        snap['quiet_settled'] = bool(quiet_settled)
        return snap

    def stop(self, tab_id=None, shell_name=None, owner_id=None, pty=False):
        tab = self._get(tab_id, prefer_agent=not tab_id, shell_name=shell_name, pty=pty, owner_id=owner_id)
        self._ensure_not_user_tab(tab, owner_id)
        stop_snap = tab.stop()
        snap = self.snapshot(tab.tab_id, owner_id=owner_id or None)
        snap['stopped'] = bool(stop_snap.get('stopped', False))
        if stop_snap.get('note'):
            snap['note'] = stop_snap['note']
        return snap

    def restart(self, shell, cwd, tab_id=None, mode=None, owner_id=None):
        tab = self._get(tab_id, prefer_agent=bool(owner_id) and not tab_id, owner_id=owner_id)
        self._ensure_not_user_tab(tab, owner_id)
        tab.restart(shell, cwd, mode=mode)
        return self.snapshot(tab.tab_id, owner_id=owner_id)

    def set_cwd(self, cwd, tab_id=None, owner_id=None):
        tab = self._get(tab_id, prefer_agent=bool(owner_id) and not tab_id, owner_id=owner_id)
        self._ensure_not_user_tab(tab, owner_id)
        tab.set_cwd(cwd)
        return self.snapshot(tab.tab_id, owner_id=owner_id or None)

    def clear(self, tab_id=None, shell_name=None, owner_id=None, pty=False):
        tab = self._get(tab_id, prefer_agent=not tab_id, shell_name=shell_name, pty=pty, owner_id=owner_id)
        self._ensure_not_user_tab(tab, owner_id)
        tab.clear()
        return self.snapshot(tab.tab_id, owner_id=owner_id or None)

    def complete(self, line, fallback_cwd=None, tab_id=None, confine_root=None, owner_id=None):
        owner = self._norm_owner(owner_id)
        tab = self._get(tab_id, prefer_agent=bool(owner) and not tab_id, owner_id=owner or None)
        if owner:
            self._ensure_not_user_tab(tab, owner)
        return tab.complete(line, fallback_cwd, confine_root=confine_root)

    def close(self):
        with self.lock:
            tabs = list(self.tabs.values())
        for tab in tabs:
            tab.close()
