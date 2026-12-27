"""Native Windows ConPTY (Pseudo Console) engine + lightweight VT100 virtual screen buffer.

Uses Windows 10/11 kernel32 CreatePseudoConsole / ResizePseudoConsole / ClosePseudoConsole
via pure ctypes (zero external dependencies, zero extra binaries in PyInstaller).
"""
import collections
import ctypes
from ctypes import wintypes
import os
import re
import subprocess
import threading
import time

# Win32 constants
_PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE = 0x00020016
_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_STARTF_USESTDHANDLES = 0x00000100
_INFINITE = 0xFFFFFFFF
_STILL_ACTIVE = 259
_WAIT_OBJECT_0 = 0x00000000
_ERROR_BROKEN_PIPE = 109
_ERROR_PIPE_ENDED = 109
_ERROR_NO_DATA = 232


class _COORD(ctypes.Structure):
    _fields_ = [('X', wintypes.SHORT), ('Y', wintypes.SHORT)]


class _STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ('cb', wintypes.DWORD),
        ('lpReserved', wintypes.LPWSTR),
        ('lpDesktop', wintypes.LPWSTR),
        ('lpTitle', wintypes.LPWSTR),
        ('dwX', wintypes.DWORD),
        ('dwY', wintypes.DWORD),
        ('dwXSize', wintypes.DWORD),
        ('dwYSize', wintypes.DWORD),
        ('dwXCountChars', wintypes.DWORD),
        ('dwYCountChars', wintypes.DWORD),
        ('dwFillAttribute', wintypes.DWORD),
        ('dwFlags', wintypes.DWORD),
        ('wShowWindow', wintypes.WORD),
        ('cbReserved2', wintypes.WORD),
        ('lpReserved2', ctypes.POINTER(ctypes.c_byte)),
        ('hStdInput', wintypes.HANDLE),
        ('hStdOutput', wintypes.HANDLE),
        ('hStdError', wintypes.HANDLE),
    ]


class _STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [
        ('StartupInfo', _STARTUPINFOW),
        ('lpAttributeList', ctypes.c_void_p),
    ]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ('hProcess', wintypes.HANDLE),
        ('hThread', wintypes.HANDLE),
        ('dwProcessId', wintypes.DWORD),
        ('dwThreadId', wintypes.DWORD),
    ]


class _SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ('nLength', wintypes.DWORD),
        ('lpSecurityDescriptor', ctypes.c_void_p),
        ('bInheritHandle', wintypes.BOOL),
    ]


_K32 = None
_K32_LOCK = threading.Lock()


def _kernel32():
    global _K32
    if _K32 is not None:
        return _K32
    with _K32_LOCK:
        if _K32 is not None:
            return _K32
        if os.name != 'nt':
            return None
        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        if not hasattr(k32, 'CreatePseudoConsole'):
            return None
        k32.CreatePipe.argtypes = [
            ctypes.POINTER(wintypes.HANDLE), ctypes.POINTER(wintypes.HANDLE),
            ctypes.POINTER(_SECURITY_ATTRIBUTES), wintypes.DWORD,
        ]
        k32.CreatePipe.restype = wintypes.BOOL

        k32.CreatePseudoConsole.argtypes = [
            _COORD, wintypes.HANDLE, wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
        ]
        k32.CreatePseudoConsole.restype = ctypes.c_long

        k32.ResizePseudoConsole.argtypes = [ctypes.c_void_p, _COORD]
        k32.ResizePseudoConsole.restype = ctypes.c_long

        k32.ClosePseudoConsole.argtypes = [ctypes.c_void_p]
        k32.ClosePseudoConsole.restype = None

        k32.InitializeProcThreadAttributeList.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t),
        ]
        k32.InitializeProcThreadAttributeList.restype = wintypes.BOOL

        k32.UpdateProcThreadAttribute.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t,
            ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p,
        ]
        k32.UpdateProcThreadAttribute.restype = wintypes.BOOL

        k32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
        k32.DeleteProcThreadAttributeList.restype = None

        k32.CreateProcessW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
            wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
            ctypes.POINTER(_STARTUPINFOEXW), ctypes.POINTER(_PROCESS_INFORMATION),
        ]
        k32.CreateProcessW.restype = wintypes.BOOL

        k32.ReadFile.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
        ]
        k32.ReadFile.restype = wintypes.BOOL

        k32.WriteFile.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
        ]
        k32.WriteFile.restype = wintypes.BOOL

        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL

        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD

        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.GetExitCodeProcess.restype = wintypes.BOOL

        k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.TerminateProcess.restype = wintypes.BOOL

        if hasattr(k32, 'CancelIoEx'):
            k32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
            k32.CancelIoEx.restype = wintypes.BOOL

        _K32 = k32
        return _K32


def is_available():
    """Return True if native Windows ConPTY is available on this OS."""
    return _kernel32() is not None


def _env_block(env):
    """Create a Windows CREATE_UNICODE_ENVIRONMENT block (sorted key=val\\0...\\0\\0)."""
    items = sorted((str(k), str(v)) for k, v in env.items() if k and '=' not in str(k))
    text = '\x00'.join(f'{k}={v}' for k, v in items) + '\x00\x00'
    return ctypes.create_unicode_buffer(text)


class TerminalScreen:
    """VT100/ANSI screen emulator with per-cell SGR colors and OSC 133/9;9 shell integration.

    Maintains a (rows x cols) character + SGR style grid, scrollback history, cursor state,
    alternate screen buffer, OSC title, live cwd (OSC 9;9), and command-completion/exit markers
    (OSC 133;D). Produces both clean plain text for the AI model (`render` / `render_since`)
    and cursor-accurate colored ANSI text for the UI (`render_ansi`).
    """

    def __init__(self, cols=120, rows=32, max_scrollback=3000):
        self.cols = max(20, min(int(cols), 400))
        self.rows = max(6, min(int(rows), 200))
        self.max_scrollback = max_scrollback
        self.scrollback = collections.deque(maxlen=max_scrollback)
        self.scrollback_ansi = collections.deque(maxlen=max_scrollback)
        self._scrolled_total = 0
        self.grid = [[' '] * self.cols for _ in range(self.rows)]
        self.styles = [[''] * self.cols for _ in range(self.rows)]
        self._sgr = ''
        self._sgr_parts = {'fg': '', 'bg': '', 'bold': False, 'dim': False, 'italic': False,
                           'under': False, 'inv': False, 'strike': False}
        self.row = 0
        self.col = 0
        self._saved = (0, 0)
        self._alt_state = None
        self._scroll_top = 0
        self._scroll_bottom = self.rows - 1
        self._pending_wrap = False
        self._esc_buf = ''
        self.title = ''
        self.cwd = ''
        self.prompt_count = 0
        self.last_exit_code = None

    def _blank_line(self):
        return [' '] * self.cols

    def _blank_style(self):
        return [''] * self.cols

    @staticmethod
    def _format_ansi_row(chars, styles):
        end = len(chars)
        while end > 0 and chars[end - 1] == ' ' and not styles[end - 1]:
            end -= 1
        if end == 0:
            return ''
        out = []
        cur = ''
        for idx in range(end):
            st = styles[idx]
            if st != cur:
                out.append(st if st else '\x1b[0m')
                cur = st
            out.append(chars[idx])
        if cur:
            out.append('\x1b[0m')
        return ''.join(out)

    def _rebuild_sgr(self):
        p = self._sgr_parts
        codes = []
        if p['bold']:
            codes.append('1')
        if p['dim']:
            codes.append('2')
        if p['italic']:
            codes.append('3')
        if p['under']:
            codes.append('4')
        if p['inv']:
            codes.append('7')
        if p['strike']:
            codes.append('9')
        if p['fg']:
            codes.append(p['fg'])
        if p['bg']:
            codes.append(p['bg'])
        self._sgr = ('\x1b[' + ';'.join(codes) + 'm') if codes else ''

    def _apply_sgr(self, params):
        raw = params.split(';') if params else ['0']
        codes = [int(x) if x.isdigit() else 0 for x in raw]
        p = self._sgr_parts
        i = 0
        while i < len(codes):
            c = codes[i]
            if c == 0:
                p['fg'] = p['bg'] = ''
                p['bold'] = p['dim'] = p['italic'] = p['under'] = p['inv'] = p['strike'] = False
            elif c == 1:
                p['bold'] = True
            elif c == 2:
                p['dim'] = True
            elif c == 3:
                p['italic'] = True
            elif c == 4:
                p['under'] = True
            elif c == 7:
                p['inv'] = True
            elif c == 9:
                p['strike'] = True
            elif c == 22:
                p['bold'] = p['dim'] = False
            elif c == 23:
                p['italic'] = False
            elif c == 24:
                p['under'] = False
            elif c == 27:
                p['inv'] = False
            elif c == 29:
                p['strike'] = False
            elif 30 <= c <= 37 or 90 <= c <= 97:
                p['fg'] = str(c)
            elif c == 39:
                p['fg'] = ''
            elif 40 <= c <= 47 or 100 <= c <= 107:
                p['bg'] = str(c)
            elif c == 49:
                p['bg'] = ''
            elif c in (38, 48) and i + 2 < len(codes) and codes[i + 1] == 5:
                key = 'fg' if c == 38 else 'bg'
                p[key] = f'{c};5;{codes[i + 2]}'
                i += 2
            elif c in (38, 48) and i + 4 < len(codes) and codes[i + 1] == 2:
                key = 'fg' if c == 38 else 'bg'
                p[key] = f'{c};2;{codes[i + 2]};{codes[i + 3]};{codes[i + 4]}'
                i += 4
            i += 1
        self._rebuild_sgr()

    def _scroll_up(self, count=1, record_scrollback=True):
        top, bot = self._scroll_top, self._scroll_bottom
        for _ in range(max(1, count)):
            if top == 0 and bot == self.rows - 1 and record_scrollback and self._alt_state is None:
                self.scrollback.append(''.join(self.grid[0]).rstrip())
                self.scrollback_ansi.append(self._format_ansi_row(self.grid[0], self.styles[0]))
                self._scrolled_total += 1
            del self.grid[top]
            del self.styles[top]
            self.grid.insert(bot, self._blank_line())
            self.styles.insert(bot, self._blank_style())

    def _scroll_down(self, count=1):
        top, bot = self._scroll_top, self._scroll_bottom
        for _ in range(max(1, count)):
            del self.grid[bot]
            del self.styles[bot]
            self.grid.insert(top, self._blank_line())
            self.styles.insert(top, self._blank_style())

    def _newline(self):
        self._pending_wrap = False
        if self.row == self._scroll_bottom:
            self._scroll_up(1)
        elif self.row < self.rows - 1:
            self.row += 1

    def _put_char(self, ch):
        if self._pending_wrap:
            self.col = 0
            self._newline()
        if 0 <= self.row < self.rows and 0 <= self.col < self.cols:
            self.grid[self.row][self.col] = ch
            self.styles[self.row][self.col] = self._sgr
        if self.col >= self.cols - 1:
            self._pending_wrap = True
        else:
            self.col += 1

    def _enter_alt(self):
        if self._alt_state is not None:
            return
        self._alt_state = (self.grid, self.styles, self.row, self.col, self._scroll_top, self._scroll_bottom, self._pending_wrap)
        self.grid = [self._blank_line() for _ in range(self.rows)]
        self.styles = [self._blank_style() for _ in range(self.rows)]
        self.row = 0
        self.col = 0
        self._scroll_top = 0
        self._scroll_bottom = self.rows - 1
        self._pending_wrap = False

    def _leave_alt(self):
        if self._alt_state is None:
            return
        self.grid, self.styles, self.row, self.col, self._scroll_top, self._scroll_bottom, self._pending_wrap = self._alt_state
        self._alt_state = None
        if len(self.grid) != self.rows or (self.grid and len(self.grid[0]) != self.cols):
            # The saved main grid still has the old dimensions while self.cols/self.rows already
            # hold the new ones: the plain equality check in resize() would return without fixing it.
            self.resize(self.cols, self.rows, force=True)

    def resize(self, cols, rows, *, force=False):
        cols = max(20, min(int(cols), 400))
        rows = max(6, min(int(rows), 200))
        if not force and cols == self.cols and rows == self.rows:
            return
        new_grid, new_styles = [], []
        for line, st in zip(self.grid[:rows], self.styles[:rows]):
            if len(line) < cols:
                new_grid.append(line + [' '] * (cols - len(line)))
                new_styles.append(st + [''] * (cols - len(st)))
            else:
                new_grid.append(line[:cols])
                new_styles.append(st[:cols])
        while len(new_grid) < rows:
            new_grid.append([' '] * cols)
            new_styles.append([''] * cols)
        self.cols = cols
        self.rows = rows
        self.grid = new_grid
        self.styles = new_styles
        self.row = min(self.row, rows - 1)
        self.col = min(self.col, cols - 1)
        self._scroll_top = 0
        self._scroll_bottom = rows - 1
        self._pending_wrap = False

    def feed(self, text, reply_cb=None, on_prompt=None):
        """Process VT100/ANSI output text; answers DSR queries and handles OSC 9;9 + OSC 133;D."""
        if not text:
            return
        data = self._esc_buf + text
        self._esc_buf = ''
        i = 0
        n = len(data)
        while i < n:
            ch = data[i]
            if ch == '\x1b':
                if i + 1 >= n:
                    self._esc_buf = data[i:]
                    break
                nxt = data[i + 1]
                if nxt == '[':
                    j = i + 2
                    while j < n and not (0x40 <= ord(data[j]) <= 0x7E):
                        j += 1
                    if j >= n:
                        if n - i < 64:
                            self._esc_buf = data[i:]
                        break
                    params = data[i + 2:j]
                    final = data[j]
                    self._handle_csi(params, final, reply_cb=reply_cb)
                    i = j + 1
                    continue
                if nxt == ']':
                    bel = data.find('\x07', i + 2)
                    st = data.find('\x1b\\', i + 2)
                    end = -1
                    step = 0
                    if bel >= 0 and (st < 0 or bel < st):
                        end, step = bel, 1
                    elif st >= 0:
                        end, step = st, 2
                    if end < 0:
                        if n - i < 512:
                            self._esc_buf = data[i:]
                        break
                    osc = data[i + 2:end]
                    if osc.startswith(('0;', '2;')):
                        self.title = osc[2:].strip()
                    elif osc.startswith('9;9;'):
                        cand = osc[4:].strip().strip('"')
                        if cand:
                            self.cwd = cand
                    elif osc.startswith('133;D'):
                        parts = osc.split(';')
                        code = None
                        if len(parts) >= 3 and re.fullmatch(r'-?\d+', parts[2].strip()):
                            code = int(parts[2].strip())
                        self.prompt_count += 1
                        self.last_exit_code = code
                        if on_prompt:
                            try:
                                on_prompt(code)
                            except Exception:
                                pass
                    i = end + step
                    continue
                if nxt in ('(', ')', '*', '+'):
                    if i + 2 >= n:
                        self._esc_buf = data[i:]
                        break
                    i += 3
                    continue
                if nxt == '7':
                    self._saved = (self.row, self.col)
                    i += 2
                    continue
                if nxt == '8':
                    self.row = max(0, min(self._saved[0], self.rows - 1))
                    self.col = max(0, min(self._saved[1], self.cols - 1))
                    self._pending_wrap = False
                    i += 2
                    continue
                if nxt == 'M':
                    self._pending_wrap = False
                    if self.row == self._scroll_top:
                        self._scroll_down(1)
                    elif self.row > 0:
                        self.row -= 1
                    i += 2
                    continue
                if nxt == 'c':
                    self.grid = [self._blank_line() for _ in range(self.rows)]
                    self.styles = [self._blank_style() for _ in range(self.rows)]
                    self._apply_sgr('0')
                    self.row = self.col = 0
                    self._pending_wrap = False
                    i += 2
                    continue
                i += 2
                continue
            if ch == '\r':
                self.col = 0
                self._pending_wrap = False
            elif ch == '\n':
                self._newline()
            elif ch == '\x08':
                self._pending_wrap = False
                if self.col > 0:
                    self.col -= 1
            elif ch == '\t':
                self._pending_wrap = False
                nxt_tab = ((self.col // 8) + 1) * 8
                self.col = min(self.cols - 1, nxt_tab)
            elif ch == '\x07' or ord(ch) < 0x20 or ord(ch) == 0x7F:
                pass
            else:
                self._put_char(ch)
            i += 1

    def _nums(self, params, default=1):
        clean = params.lstrip('?><=!')
        if not clean:
            return [default]
        out = []
        for part in clean.split(';'):
            if part.isdigit():
                out.append(int(part))
            else:
                out.append(default)
        return out or [default]

    def _handle_csi(self, params, final, reply_cb=None):
        private = params.startswith('?')
        if final == 'm':
            if not private:
                self._apply_sgr(params)
            return
        if final in ('h', 'l') and private:
            modes = set(self._nums(params, 0))
            if 1049 in modes or 47 in modes or 1047 in modes:
                if final == 'h':
                    self._enter_alt()
                else:
                    self._leave_alt()
            return
        if final == 'n' and not private:
            if params == '6' and reply_cb:
                try:
                    reply_cb(f'\x1b[{self.row + 1};{self.col + 1}R'.encode('ascii'))
                except Exception:
                    pass
            return
        if final == 'A':
            self._pending_wrap = False
            self.row = max(0, self.row - max(1, self._nums(params, 1)[0]))
        elif final == 'B':
            self._pending_wrap = False
            self.row = min(self.rows - 1, self.row + max(1, self._nums(params, 1)[0]))
        elif final == 'C':
            self._pending_wrap = False
            self.col = min(self.cols - 1, self.col + max(1, self._nums(params, 1)[0]))
        elif final == 'D':
            self._pending_wrap = False
            self.col = max(0, self.col - max(1, self._nums(params, 1)[0]))
        elif final == 'E':
            self._pending_wrap = False
            self.row = min(self.rows - 1, self.row + max(1, self._nums(params, 1)[0]))
            self.col = 0
        elif final == 'F':
            self._pending_wrap = False
            self.row = max(0, self.row - max(1, self._nums(params, 1)[0]))
            self.col = 0
        elif final == 'G':
            self._pending_wrap = False
            self.col = max(0, min(self.cols - 1, self._nums(params, 1)[0] - 1))
        elif final == 'd':
            self._pending_wrap = False
            self.row = max(0, min(self.rows - 1, self._nums(params, 1)[0] - 1))
        elif final in ('H', 'f'):
            self._pending_wrap = False
            nums = self._nums(params, 1)
            r = nums[0] if len(nums) >= 1 else 1
            c = nums[1] if len(nums) >= 2 else 1
            self.row = max(0, min(self.rows - 1, r - 1))
            self.col = max(0, min(self.cols - 1, c - 1))
        elif final == 'J':
            mode = self._nums(params, 0)[0]
            if mode == 0:
                self.grid[self.row][self.col:] = [' '] * (self.cols - self.col)
                self.styles[self.row][self.col:] = [''] * (self.cols - self.col)
                for r in range(self.row + 1, self.rows):
                    self.grid[r] = self._blank_line()
                    self.styles[r] = self._blank_style()
            elif mode == 1:
                for r in range(self.row):
                    self.grid[r] = self._blank_line()
                    self.styles[r] = self._blank_style()
                self.grid[self.row][:self.col + 1] = [' '] * (self.col + 1)
                self.styles[self.row][:self.col + 1] = [''] * (self.col + 1)
            elif mode in (2, 3):
                if mode == 2 and self._alt_state is None:
                    last_non_empty = -1
                    for idx, line in enumerate(self.grid):
                        if any(ch != ' ' for ch in line):
                            last_non_empty = idx
                    for idx in range(last_non_empty + 1):
                        self.scrollback.append(''.join(self.grid[idx]).rstrip())
                        self.scrollback_ansi.append(self._format_ansi_row(self.grid[idx], self.styles[idx]))
                        self._scrolled_total += 1
                if mode == 3:
                    self.scrollback.clear()
                    self.scrollback_ansi.clear()
                self.grid = [self._blank_line() for _ in range(self.rows)]
                self.styles = [self._blank_style() for _ in range(self.rows)]
        elif final == 'K':
            mode = self._nums(params, 0)[0]
            if mode == 0:
                self.grid[self.row][self.col:] = [' '] * (self.cols - self.col)
                self.styles[self.row][self.col:] = [''] * (self.cols - self.col)
            elif mode == 1:
                self.grid[self.row][:self.col + 1] = [' '] * (self.col + 1)
                self.styles[self.row][:self.col + 1] = [''] * (self.col + 1)
            elif mode == 2:
                self.grid[self.row] = self._blank_line()
                self.styles[self.row] = self._blank_style()
        elif final == 'X':
            cnt = max(1, self._nums(params, 1)[0])
            end = min(self.cols, self.col + cnt)
            self.grid[self.row][self.col:end] = [' '] * (end - self.col)
            self.styles[self.row][self.col:end] = [''] * (end - self.col)
        elif final == 'P':
            cnt = max(1, self._nums(params, 1)[0])
            row, st = self.grid[self.row], self.styles[self.row]
            pad = min(cnt, self.cols - self.col)
            self.grid[self.row] = (row[:self.col] + row[self.col + cnt:] + [' '] * pad)[:self.cols]
            self.styles[self.row] = (st[:self.col] + st[self.col + cnt:] + [''] * pad)[:self.cols]
        elif final == '@':
            cnt = max(1, self._nums(params, 1)[0])
            row, st = self.grid[self.row], self.styles[self.row]
            self.grid[self.row] = (row[:self.col] + [' '] * cnt + row[self.col:])[:self.cols]
            self.styles[self.row] = (st[:self.col] + [''] * cnt + st[self.col:])[:self.cols]
        elif final == 'L':
            cnt = max(1, self._nums(params, 1)[0])
            for _ in range(cnt):
                if self._scroll_top <= self.row <= self._scroll_bottom:
                    del self.grid[self._scroll_bottom]
                    del self.styles[self._scroll_bottom]
                    self.grid.insert(self.row, self._blank_line())
                    self.styles.insert(self.row, self._blank_style())
        elif final == 'M':
            cnt = max(1, self._nums(params, 1)[0])
            for _ in range(cnt):
                if self._scroll_top <= self.row <= self._scroll_bottom:
                    del self.grid[self.row]
                    del self.styles[self.row]
                    self.grid.insert(self._scroll_bottom, self._blank_line())
                    self.styles.insert(self._scroll_bottom, self._blank_style())
        elif final == 'S':
            self._scroll_up(max(1, self._nums(params, 1)[0]))
        elif final == 'T':
            self._scroll_down(max(1, self._nums(params, 1)[0]))
        elif final == 'r':
            nums = self._nums(params, 1)
            top = max(1, nums[0]) - 1
            bot = (nums[1] if len(nums) >= 2 else self.rows) - 1
            if 0 <= top < bot < self.rows:
                self._scroll_top, self._scroll_bottom = top, bot
            else:
                self._scroll_top, self._scroll_bottom = 0, self.rows - 1
            self.row = self.col = 0
            self._pending_wrap = False
        elif final == 's':
            self._saved = (self.row, self.col)
        elif final == 'u':
            self.row = max(0, min(self._saved[0], self.rows - 1))
            self.col = max(0, min(self._saved[1], self.cols - 1))
            self._pending_wrap = False

    def total_line_count(self):
        """Monotonic index of the current cursor line across scrollback + screen."""
        return self._scrolled_total + self.row

    def visible_screen(self):
        lines = [''.join(row).rstrip() for row in self.grid]
        while lines and not lines[-1]:
            lines.pop()
        return '\n'.join(lines)

    def render(self, include_scrollback=True):
        vis = [''.join(row).rstrip() for row in self.grid]
        while vis and not vis[-1]:
            vis.pop()
        if not include_scrollback or self._alt_state is not None:
            return '\n'.join(vis)
        all_lines = list(self.scrollback) + vis
        while all_lines and not all_lines[0]:
            all_lines.pop(0)
        return '\n'.join(all_lines)

    def render_since(self, start_line):
        """Return only lines emitted at or after `start_line` (clean single-command output)."""
        if self._alt_state is not None:
            return self.visible_screen()
        vis = [''.join(row).rstrip() for row in self.grid]
        while vis and not vis[-1]:
            vis.pop()
        base = self._scrolled_total - len(self.scrollback)
        all_lines = list(self.scrollback) + vis
        rel = max(0, int(start_line) - base)
        sliced = all_lines[rel:]
        while sliced and not sliced[0]:
            sliced.pop(0)
        while sliced and not sliced[-1]:
            sliced.pop()
        return '\n'.join(sliced)

    def render_ansi(self, include_scrollback=True):
        """Render scrollback + screen with clean SGR ANSI colors and exact cursor-emulated layout."""
        vis = [self._format_ansi_row(r, s) for r, s in zip(self.grid, self.styles)]
        while vis and not vis[-1]:
            vis.pop()
        if not include_scrollback or self._alt_state is not None:
            return '\n'.join(vis)
        all_lines = list(self.scrollback_ansi) + vis
        while all_lines and not all_lines[0]:
            all_lines.pop(0)
        return '\n'.join(all_lines)

    def clear(self):
        self.scrollback.clear()
        self.scrollback_ansi.clear()
        self.grid = [self._blank_line() for _ in range(self.rows)]
        self.styles = [self._blank_style() for _ in range(self.rows)]
        self.row = 0
        self.col = 0
        self._pending_wrap = False


class ConPTYProcess:
    """Managed Windows ConPTY child process with clean pipe I/O, resize, signals, and teardown."""

    def __init__(self, command_line, cwd=None, env=None, cols=120, rows=32):
        k32 = _kernel32()
        if k32 is None:
            raise RuntimeError('Native Windows ConPTY is not available on this OS.')
        self._k32 = k32
        self._lock = threading.RLock()
        self._closed = False
        self._hpcon = None
        self._h_in_write = None
        self._h_out_read = None
        self._h_proc = None
        self._h_thread = None
        self._attr_buf = None
        self.pid = None
        self.returncode = None
        self.cols = max(20, min(int(cols), 400))
        self.rows = max(6, min(int(rows), 200))

        # Two anonymous pipes: (in_read -> PTY -> process stdin) and (process stdout -> PTY -> out_read).
        sa = _SECURITY_ATTRIBUTES(ctypes.sizeof(_SECURITY_ATTRIBUTES), None, False)
        pty_in_read = wintypes.HANDLE()
        pty_in_write = wintypes.HANDLE()
        pty_out_read = wintypes.HANDLE()
        pty_out_write = wintypes.HANDLE()
        if not k32.CreatePipe(ctypes.byref(pty_in_read), ctypes.byref(pty_in_write), ctypes.byref(sa), 0):
            raise OSError(f'CreatePipe(in) failed: {ctypes.get_last_error()}')
        if not k32.CreatePipe(ctypes.byref(pty_out_read), ctypes.byref(pty_out_write), ctypes.byref(sa), 0):
            k32.CloseHandle(pty_in_read)
            k32.CloseHandle(pty_in_write)
            raise OSError(f'CreatePipe(out) failed: {ctypes.get_last_error()}')

        hpcon = ctypes.c_void_p()
        hr = k32.CreatePseudoConsole(_COORD(self.cols, self.rows), pty_in_read, pty_out_write, 0, ctypes.byref(hpcon))
        if hr != 0:
            for h in (pty_in_read, pty_in_write, pty_out_read, pty_out_write):
                k32.CloseHandle(h)
            raise OSError(f'CreatePseudoConsole failed: HRESULT 0x{hr & 0xFFFFFFFF:08x}')

        self._hpcon = hpcon
        self._h_in_write = pty_in_write
        self._h_out_read = pty_out_read

        # Build STARTUPINFOEXW with PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE.
        attr_size = ctypes.c_size_t(0)
        k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(attr_size))
        attr_buf = (ctypes.c_byte * attr_size.value)()
        if not k32.InitializeProcThreadAttributeList(attr_buf, 1, 0, ctypes.byref(attr_size)):
            err = ctypes.get_last_error()
            k32.CloseHandle(pty_in_read)
            k32.CloseHandle(pty_out_write)
            self.close()
            raise OSError(f'InitializeProcThreadAttributeList failed: {err}')
        self._attr_buf = attr_buf

        # Win32 requires passing the HPCON handle value itself as lpValue (not byref(hpcon)).
        if not k32.UpdateProcThreadAttribute(
            attr_buf, 0, _PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE,
            hpcon.value, ctypes.sizeof(ctypes.c_void_p), None, None,
        ):
            err = ctypes.get_last_error()
            k32.CloseHandle(pty_in_read)
            k32.CloseHandle(pty_out_write)
            self.close()
            raise OSError(f'UpdateProcThreadAttribute failed: {err}')

        si = _STARTUPINFOEXW()
        si.StartupInfo.cb = ctypes.sizeof(_STARTUPINFOEXW)
        # Clear inherited redirected stdio handles from the parent process (e.g. Tauri / test runner)
        # so the child attaches stdin/stdout/stderr directly to the ConPTY pseudo-console.
        si.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
        si.lpAttributeList = ctypes.cast(attr_buf, ctypes.c_void_p)
        pi = _PROCESS_INFORMATION()

        cmd_buf = ctypes.create_unicode_buffer(str(command_line))
        env_buf = _env_block(env) if env is not None else None
        flags = _EXTENDED_STARTUPINFO_PRESENT | (_CREATE_UNICODE_ENVIRONMENT if env_buf is not None else 0)
        cwd_arg = str(cwd) if cwd else None

        ok = k32.CreateProcessW(
            None, cmd_buf, None, None, False, flags,
            ctypes.cast(env_buf, ctypes.c_void_p) if env_buf is not None else None,
            cwd_arg, ctypes.byref(si), ctypes.byref(pi),
        )
        # Close the pseudo-console ends of the pipes in the parent immediately so EOF propagates on close.
        k32.CloseHandle(pty_in_read)
        k32.CloseHandle(pty_out_write)

        if not ok:
            err = ctypes.get_last_error()
            self.close()
            raise OSError(f'CreateProcessW(ConPTY) failed: {err}')

        self._h_proc = pi.hProcess
        self._h_thread = pi.hThread
        self.pid = int(pi.dwProcessId)

    def read(self, size=16384):
        """Blocking read of raw UTF-8/ANSI bytes from the ConPTY output pipe; returns b'' on EOF."""
        with self._lock:
            if self._closed or not self._h_out_read:
                return b''
            handle = self._h_out_read
        buf = ctypes.create_string_buffer(size)
        nread = wintypes.DWORD(0)
        ok = self._k32.ReadFile(handle, buf, size, ctypes.byref(nread), None)
        if not ok:
            return b''
        if nread.value == 0:
            return b''
        return buf.raw[:nread.value]

    def write(self, data):
        """Write bytes or str to the ConPTY input stream."""
        if isinstance(data, str):
            data = data.encode('utf-8')
        if not data:
            return 0
        with self._lock:
            handle = self._h_in_write
            if self._closed or not handle:
                raise OSError('ConPTY input stream is closed.')
            total = 0
            view = memoryview(data)
            while total < len(data):
                chunk = bytes(view[total:])
                written = wintypes.DWORD(0)
                ok = self._k32.WriteFile(handle, chunk, len(chunk), ctypes.byref(written), None)
                if not ok:
                    raise OSError(f'ConPTY WriteFile failed: {ctypes.get_last_error()}')
                if written.value == 0:
                    break
                total += int(written.value)
            return total

    def resize(self, cols, rows):
        cols = max(20, min(int(cols), 400))
        rows = max(6, min(int(rows), 200))
        with self._lock:
            if self._closed or not self._hpcon:
                return False
            hr = self._k32.ResizePseudoConsole(self._hpcon, _COORD(cols, rows))
            if hr == 0:
                self.cols = cols
                self.rows = rows
                return True
            return False

    def poll(self):
        with self._lock:
            if self.returncode is not None:
                return self.returncode
            if not self._h_proc:
                return self.returncode
            code = wintypes.DWORD(0)
            if self._k32.GetExitCodeProcess(self._h_proc, ctypes.byref(code)):
                if code.value != _STILL_ACTIVE:
                    # Convert unsigned DWORD to signed 32-bit int when >= 0x80000000
                    val = int(code.value)
                    self.returncode = val - 0x100000000 if val >= 0x80000000 else val
                    return self.returncode
            return None

    def wait(self, timeout=None):
        code = self.poll()
        if code is not None:
            return code
        h = self._h_proc
        if not h:
            return self.returncode
        ms = _INFINITE if timeout is None else max(0, int(timeout * 1000))
        res = self._k32.WaitForSingleObject(h, ms)
        if res == _WAIT_OBJECT_0:
            return self.poll()
        raise TimeoutError('ConPTY process did not exit in time.')

    def send_ctrl_c(self):
        """Send ETX (Ctrl+C) into the pseudo-console input stream."""
        return self.write(b'\x03')

    def send_eof(self):
        """Send EOT (Ctrl+D) into the pseudo-console input stream."""
        return self.write(b'\x04')

    def kill(self):
        """Terminate the process tree cleanly and close the pseudo-console."""
        pid = self.pid
        if pid and self.poll() is None:
            try:
                subprocess.run(
                    ['taskkill', '/F', '/T', '/PID', str(pid)],
                    capture_output=True,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                    timeout=8,
                )
            except (OSError, subprocess.TimeoutExpired):
                if self._h_proc:
                    try:
                        self._k32.TerminateProcess(self._h_proc, 1)
                    except Exception:
                        pass
        self.close()

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            hpcon = self._hpcon
            self._hpcon = None
            h_in = self._h_in_write
            self._h_in_write = None
            h_out = self._h_out_read
            self._h_out_read = None
            h_proc = self._h_proc
            self._h_proc = None
            h_thread = self._h_thread
            self._h_thread = None
            attr_buf = self._attr_buf
            self._attr_buf = None
        # Close input pipe first, then pseudo-console, and cancel any pending ReadFile on h_out
        # so the reader thread unblocks cleanly without race conditions.
        if h_in:
            try:
                self._k32.CloseHandle(h_in)
            except Exception:
                pass
        if hpcon:
            try:
                self._k32.ClosePseudoConsole(hpcon)
            except Exception:
                pass
        if h_out:
            try:
                if hasattr(self._k32, 'CancelIoEx'):
                    self._k32.CancelIoEx(h_out, None)
            except Exception:
                pass
            try:
                self._k32.CloseHandle(h_out)
            except Exception:
                pass
        if h_thread:
            try:
                self._k32.CloseHandle(h_thread)
            except Exception:
                pass
        if h_proc:
            try:
                self._k32.CloseHandle(h_proc)
            except Exception:
                pass
        if attr_buf is not None:
            try:
                self._k32.DeleteProcThreadAttributeList(attr_buf)
            except Exception:
                pass


def build_command_line(argv):
    """Quote an argv list into a Windows CreateProcessW command line."""
    return subprocess.list2cmdline([str(a) for a in argv])
