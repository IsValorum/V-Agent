"""Desktop-wide Computer Use frame and user-only cancel button.

The overlay is created by the core process with Tk/Win32, on every monitor, above all apps. It is
excluded from screen capture with WDA_EXCLUDEFROMCAPTURE so the model never sees it, while its
windows are click-through: only a physical (non-injected) click on a button is caught by a
low-level mouse hook. Injected input from Computer Use passes through to the target app.
"""
from __future__ import annotations

import atexit
import ctypes
import json
import math
import os
import queue
import sys
import threading
from ctypes import wintypes

IS_WINDOWS = sys.platform == 'win32'
KEY = '#ff00ff'
BORDER_COLOR = '#3b82f6'
BORDER_WIDTH = 4
BUTTON_BG = '#2563eb'
BUTTON_EDGE = '#bfdbfe'
BUTTON_W, BUTTON_H = 206, 42
BUTTON_MARGIN = 22
BUTTON_TEXT_PAD = 24
CURSOR_W, CURSOR_H = 30, 30
CURSOR_OFFSET = 1
CURSOR_FILL = '#3b82f6'
CURSOR_EDGE = '#ffffff'
CURSOR_SHAPE = (1, 1, 1, 21, 6, 16, 10, 25, 14, 23, 10, 14, 18, 13)
LABELS = {
    'es': 'Cancelar Computer use', 'en': 'Cancel computer use', 'pt': 'Cancelar uso do computador',
    'fr': "Annuler l'utilisation de l'ordinateur", 'de': 'Computersteuerung abbrechen',
    'ja': 'コンピューター操作をキャンセル', 'zh': '取消计算机使用', 'ko': '컴퓨터 사용 취소',
    'hi': 'कंप्यूटर उपयोग रद्द करें', 'id': 'Batalkan penggunaan komputer',
    'vi': 'Hủy sử dụng máy tính', 'th': 'ยกเลิกการใช้คอมพิวเตอร์', 'tr': 'Bilgisayar kullanımını iptal et',
    'ar': 'إلغاء استخدام الكمبيوتر',
}
WDA_EXCLUDEFROMCAPTURE = 0x11
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
WH_MOUSE_LL = 14
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
LLMHF_INJECTED = 0x01
LLMHF_LOWER_IL_INJECTED = 0x02
MONITORINFOF_PRIMARY = 0x1
LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

if IS_WINDOWS:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
else:
    user32 = kernel32 = None


class _MONITORINFO(ctypes.Structure):
    _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT),
                ('rcWork', wintypes.RECT), ('dwFlags', wintypes.DWORD)]


class _MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [('pt', wintypes.POINT), ('mouseData', wintypes.DWORD),
                ('flags', wintypes.DWORD), ('time', wintypes.DWORD),
                ('dwExtraInfo', ctypes.c_size_t)]


def _setup_win32():
    if not IS_WINDOWS:
        return
    user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, ctypes.c_void_p, wintypes.LPARAM]
    user32.EnumDisplayMonitors.restype = wintypes.BOOL
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    user32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowDisplayAffinity.restype = wintypes.BOOL
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = wintypes.HHOOK
    user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    user32.UnhookWindowsHookEx.restype = wintypes.BOOL
    user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = LRESULT
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE


_setup_win32()


def _dpi_aware():
    if not IS_WINDOWS:
        return
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        try:
            user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


def _rect_tuple(rect):
    return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)


def _monitors():
    """[{'rect': (l,t,r,b), 'work': (l,t,r,b), 'primary': bool}] in physical virtual-screen pixels."""
    if not IS_WINDOWS:
        return []
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                       ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    def callback(hmonitor, _hdc, _rect, _data):
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
            found.append({'rect': _rect_tuple(info.rcMonitor), 'work': _rect_tuple(info.rcWork),
                          'primary': bool(info.dwFlags & MONITORINFOF_PRIMARY)})
        return True

    user32.EnumDisplayMonitors(None, None, callback, 0)
    if not found:
        w = user32.GetSystemMetrics(0) or 1280
        h = user32.GetSystemMetrics(1) or 720
        found.append({'rect': (0, 0, w, h), 'work': (0, 0, w, h), 'primary': True})
    return sorted(found, key=lambda item: (not item['primary'], item['rect'][0], item['rect'][1]))


def _virtual_bounds(monitors):
    return (min(m['rect'][0] for m in monitors), min(m['rect'][1] for m in monitors),
            max(m['rect'][2] for m in monitors), max(m['rect'][3] for m in monitors))


def _border_strips(monitor_rects, vx, vy, thickness=BORDER_WIDTH):
    """Rectangles (relative to the virtual-screen window) of the blue frame around each monitor."""
    strips = []
    for left, top, right, bottom in monitor_rects:
        x1, y1, x2, y2 = left - vx, top - vy, right - vx, bottom - vy
        t = thickness
        strips.extend([(x1, y1, x2, y1 + t), (x1, y2 - t, x2, y2),
                       (x1, y1, x1 + t, y2), (x2 - t, y1, x2, y2)])
    return strips


def _button_rects(monitors, width=BUTTON_W, height=BUTTON_H, margin=BUTTON_MARGIN):
    result = []
    for monitor in monitors:
        left, top, right, bottom = monitor['work']
        x = max(left + 4, right - width - margin)
        y = max(top + 4, bottom - height - margin)
        result.append((x, y, x + width, y + height))
    return result


def _button_width(measured, minimum=BUTTON_W, padding=BUTTON_TEXT_PAD):
    """Width for a cancel button whose translated label measured `measured` pixels: the long wordings
    (French, German, Japanese...) were clipped by the old fixed 206 px button."""
    return max(int(minimum), int(measured) + 2 * int(padding))


def _hit_button(rects, x, y):
    for index, (left, top, right, bottom) in enumerate(rects):
        if left <= x < right and top <= y < bottom:
            return index
    return None


def _is_injected(flags):
    """True for SendInput / injected mouse events (the agent's own Computer Use clicks)."""
    return bool(int(flags) & (LLMHF_INJECTED | LLMHF_LOWER_IL_INJECTED))


def _label_for_language(language=None):
    if language is None:
        try:
            from app_preferences import AppPreferences
            language = AppPreferences().get().get('language')
        except Exception:
            language = 'es'
    language = str(language or 'es')
    try:
        from runtime_paths import UI_DIST, SOURCE_ROOT
        for path in (UI_DIST / 'assets' / 'locales.json', SOURCE_ROOT / 'agent' / 'ui' / 'locales.json'):
            if path.is_file():
                text = (json.loads(path.read_text(encoding='utf-8')).get('Cancelar Computer use') or {}).get(language)
                if isinstance(text, str) and text:
                    return text
    except Exception:
        pass
    return LABELS.get(language, LABELS['es'])


def _top_hwnd(widget):
    child = int(widget.winfo_id())
    parent = user32.GetParent(child)
    return int(parent or child)


def _exclude_from_capture(hwnd):
    if not hwnd:
        return False
    if not user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE):
        return False
    value = wintypes.DWORD(0)
    return bool(user32.GetWindowDisplayAffinity(hwnd, ctypes.byref(value))
                and value.value == WDA_EXCLUDEFROMCAPTURE)


def _restore_foreground(hwnd):
    if not hwnd:
        return
    try:
        if user32.IsWindow(hwnd) and user32.GetForegroundWindow() != hwnd:
            user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def _make_click_through(hwnd, click_through=True):
    style = int(user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE))
    style |= WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
    if click_through:
        style |= WS_EX_TRANSPARENT
    else:
        style &= ~WS_EX_TRANSPARENT
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)


class _Overlay:
    def __init__(self):
        self.lock = threading.RLock()
        self.cmds = queue.Queue()
        self.thread = None
        self.root = None
        self.tk = None
        self.visible = False
        self.protected = False
        self.windows = []
        self.button_rects = []
        self.cancel_callback = None
        self.hook = None
        self.hook_ref = None
        self.pressed = None
        self.label = LABELS['es']
        self.return_foreground = None
        self.cursor = None
        self.cursor_pos = None

    def _ensure_thread(self):
        with self.lock:
            if self.thread is not None and self.thread.is_alive():
                return
            _dpi_aware()
            self.thread = threading.Thread(target=self._thread_main, daemon=True, name='vagent-computer-overlay')
            self.thread.start()

    def _thread_main(self):
        try:
            import tkinter as tk
            self.tk = tk
            root = tk.Tk()
            root.withdraw()
            root.overrideredirect(True)
            self.root = root
            # Creating the hidden Tk root can steal the foreground window; give it back.
            _restore_foreground(self.return_foreground)
            root.after(20, self._poll)
            root.mainloop()
        except Exception:
            self.root = None
            while True:
                try:
                    cmd, args, done = self.cmds.get_nowait()
                except queue.Empty:
                    break
                if done is not None:
                    args['result'] = False
                    done.set()
        finally:
            self._teardown()
            try:
                if self.root is not None:
                    self.root.destroy()
            except Exception:
                pass
            with self.lock:
                self.root = None
                self.thread = None

    def _poll(self):
        try:
            while True:
                try:
                    cmd, args, done = self.cmds.get_nowait()
                except queue.Empty:
                    break
                result = False
                try:
                    if cmd == 'show':
                        result = self._build(args.get('callback'), args.get('label') or self.label)
                    elif cmd == 'hide':
                        self._teardown()
                        result = True
                    elif cmd == 'cursor':
                        result = self._place_cursor(args.get('x'), args.get('y'))
                    elif cmd == 'shutdown':
                        self._teardown()
                        done.set() if done is not None else None
                        try:
                            self.root.quit()
                        except Exception:
                            pass
                        return
                except Exception:
                    result = False
                args['result'] = bool(result)
                if done is not None:
                    done.set()
        finally:
            try:
                self.root.after(20, self._poll)
            except Exception:
                pass

    def _rounded_polygon(self, canvas, x1, y1, x2, y2, radius, **kwargs):
        points = []
        r = min(radius, (x2 - x1) / 2, (y2 - y1) / 2)
        for cx, cy, start in ((x2 - r, y1 + r, -90), (x2 - r, y2 - r, 0),
                              (x1 + r, y2 - r, 90), (x1 + r, y1 + r, 180)):
            for step in range(0, 91, 18):
                angle = math.radians(start + step)
                points.extend([cx + r * math.cos(angle), cy + r * math.sin(angle)])
        canvas.create_polygon(points, smooth=True, **kwargs)

    def _build(self, callback, label):
        tk = self.tk
        root = self.root
        if tk is None or root is None:
            return False
        self._teardown()
        self.cancel_callback = callback
        self.label = label or _label_for_language()
        monitors = _monitors()
        if not monitors:
            return False
        vx, vy, vx2, vy2 = _virtual_bounds(monitors)
        vw, vh = max(1, vx2 - vx), max(1, vy2 - vy)
        protected = True
        # The translated labels differ a lot in length: measure this one instead of clipping it to a fixed width.
        label_font = ('Segoe UI', -15, 'bold')
        try:
            import tkinter.font as tkfont
            measured = tkfont.Font(family=label_font[0], size=label_font[1], weight=label_font[2]).measure(self.label)
        except Exception:
            measured = 0
        button_width = _button_width(measured)
        button_width = max(BUTTON_W, min(button_width, min(m['work'][2] - m['work'][0] for m in monitors) - BUTTON_MARGIN - 4))

        border = tk.Toplevel(root)
        border.overrideredirect(True)
        border.title('')
        border.attributes('-topmost', True)
        border.configure(bg=KEY)
        border.attributes('-transparentcolor', KEY)
        border.geometry(f'{vw}x{vh}+0+0')
        canvas = tk.Canvas(border, width=vw, height=vh, bg=KEY, highlightthickness=0, bd=0)
        canvas.pack(fill='both', expand=True)
        for x1, y1, x2, y2 in _border_strips([m['rect'] for m in monitors], vx, vy):
            canvas.create_rectangle(x1, y1, x2, y2, fill=BORDER_COLOR, outline=BORDER_COLOR)
        border.update_idletasks()
        border.update()
        border_hwnd = _top_hwnd(border)
        _make_click_through(border_hwnd, True)
        protected = _exclude_from_capture(border_hwnd) and protected
        user32.SetWindowPos(border_hwnd, HWND_TOPMOST, int(vx), int(vy), int(vw), int(vh),
                            SWP_NOACTIVATE | SWP_SHOWWINDOW)
        self.windows.append(border)
        self.button_rects = _button_rects(monitors, width=button_width)

        for rect in self.button_rects:
            left, top, right, bottom = rect
            win = tk.Toplevel(root)
            win.overrideredirect(True)
            win.title('')
            win.attributes('-topmost', True)
            win.configure(bg=KEY)
            win.attributes('-transparentcolor', KEY)
            win.geometry(f'{button_width}x{BUTTON_H}+0+0')
            btn = tk.Canvas(win, width=button_width, height=BUTTON_H, bg=KEY, highlightthickness=0, bd=0)
            btn.pack()
            self._rounded_polygon(btn, 1, 1, button_width - 1, BUTTON_H - 1, 18,
                                  fill=BUTTON_BG, outline=BUTTON_EDGE, width=1)
            btn.create_text(button_width / 2, BUTTON_H / 2, text=self.label, fill='#ffffff',
                            font=label_font)
            win.update_idletasks()
            win.update()
            hwnd = _top_hwnd(win)
            _make_click_through(hwnd, True)
            protected = _exclude_from_capture(hwnd) and protected
            user32.SetWindowPos(hwnd, HWND_TOPMOST, left, top, button_width, BUTTON_H,
                                SWP_NOACTIVATE | SWP_SHOWWINDOW)
            self.windows.append(win)

        self.protected = bool(protected)
        self._install_hook()
        self.visible = True
        if self.cursor_pos is not None:
            self._place_cursor(*self.cursor_pos)
        _restore_foreground(self.return_foreground)
        return True

    def _teardown(self):
        self.visible = False
        self.protected = False
        self.pressed = None
        self.button_rects = []
        self._uninstall_hook()
        windows, self.windows = self.windows, []
        self.cursor = None
        for win in windows:
            try:
                win.withdraw()
            except Exception:
                pass
            try:
                win.destroy()
            except Exception:
                pass

    def _make_cursor(self):
        tk = self.tk
        root = self.root
        if tk is None or root is None:
            return False
        win = tk.Toplevel(root)
        win.overrideredirect(True)
        win.title('')
        win.attributes('-topmost', True)
        win.configure(bg=KEY)
        win.attributes('-transparentcolor', KEY)
        win.geometry(f'{CURSOR_W}x{CURSOR_H}+0+0')
        canvas = tk.Canvas(win, width=CURSOR_W, height=CURSOR_H, bg=KEY, highlightthickness=0, bd=0)
        canvas.pack()
        # The agent's own pointer: a blue arrow with a white edge, clearly not the user's cursor.
        canvas.create_polygon(*CURSOR_SHAPE, fill=CURSOR_FILL, outline=CURSOR_EDGE, width=1.5, joinstyle='round')
        win.update_idletasks()
        win.update()
        hwnd = _top_hwnd(win)
        _make_click_through(hwnd, True)
        if not _exclude_from_capture(hwnd):
            self.protected = False
        self.cursor = win
        self.windows.append(win)
        return True

    def _place_cursor(self, x, y):
        """Draw the agent's pointer at screen (x, y); None clears it."""
        if x is None or y is None:
            if self.cursor is not None:
                self.cursor.withdraw()
            self.cursor_pos = None
            return True
        if self.cursor is None and not self._make_cursor():
            return False
        x, y = int(x), int(y)
        self.cursor_pos = (x, y)
        hwnd = _top_hwnd(self.cursor)
        user32.SetWindowPos(hwnd, HWND_TOPMOST, x - CURSOR_OFFSET, y - CURSOR_OFFSET, CURSOR_W, CURSOR_H,
                            SWP_NOACTIVATE | SWP_SHOWWINDOW)
        return True

    def _hook_proc(self, n_code, w_param, l_param):
        if n_code < 0 or not self.visible or not self.button_rects:
            return user32.CallNextHookEx(None, n_code, w_param, l_param)
        try:
            info = ctypes.cast(l_param, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
            if _is_injected(info.flags):
                return user32.CallNextHookEx(None, n_code, w_param, l_param)
            x, y = int(info.pt.x), int(info.pt.y)
            if w_param == WM_LBUTTONDOWN:
                hit = _hit_button(self.button_rects, x, y)
                if hit is not None:
                    self.pressed = hit
                    return 1
            elif w_param == WM_LBUTTONUP and self.pressed is not None:
                pressed, self.pressed = self.pressed, None
                if _hit_button(self.button_rects, x, y) == pressed:
                    threading.Thread(target=self._fire_cancel, daemon=True,
                                     name='vagent-computer-overlay-cancel').start()
                return 1
        except Exception:
            pass
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    def _install_hook(self):
        if not IS_WINDOWS or self.hook:
            return
        try:
            self.hook_ref = HOOKPROC(self._hook_proc)
            self.hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self.hook_ref, kernel32.GetModuleHandleW(None), 0)
        except Exception:
            self.hook = None
            self.hook_ref = None

    def _uninstall_hook(self):
        hook, self.hook = self.hook, None
        self.hook_ref = None
        if hook:
            try:
                user32.UnhookWindowsHookEx(hook)
            except Exception:
                pass

    def _fire_cancel(self):
        callback = self.cancel_callback
        self.hide()
        if callback:
            try:
                callback()
            except Exception:
                pass

    def show(self, callback=None, label=None):
        if not IS_WINDOWS or os.environ.get('V_AGENT_NO_OVERLAY') == '1':
            return False
        with self.lock:
            if self.visible and self.cancel_callback is callback and (not label or label == self.label):
                return True
            self.cancel_callback = callback
            if label:
                self.label = label
            try:
                self.return_foreground = int(user32.GetForegroundWindow() or 0)
            except Exception:
                self.return_foreground = 0
        shown = self._request_show(callback, label or _label_for_language(), 5.0)
        if shown:
            return True
        # The first Tk start can fail or be delayed by a dead worker; one fresh attempt keeps
        # Computer Use activation reliable without blocking the native tool call for long.
        with self.lock:
            alive = self.thread is not None and self.thread.is_alive()
        if not alive:
            self._ensure_thread()
        return self._request_show(callback, label or _label_for_language(), 3.0)

    def _request_show(self, callback, label, timeout):
        done = threading.Event()
        args = {'callback': callback, 'label': label, 'result': False}
        self.cmds.put(('show', args, done))
        done.wait(timeout)
        return bool(args.get('result'))

    def move_cursor(self, x, y):
        """Place the agent's own pointer on the visible Computer Use overlay. Returns True if placed."""
        if not IS_WINDOWS or os.environ.get('V_AGENT_NO_OVERLAY') == '1':
            return False
        with self.lock:
            if not self.visible:
                return False
        done = threading.Event()
        args = {'x': x, 'y': y, 'result': False}
        self.cmds.put(('cursor', args, done))
        done.wait(1.0)
        return bool(args.get('result'))

    def reset_cursor(self):
        """Forget the agent's pointer when the whole Computer Use session ends (not between capture fallbacks)."""
        if not IS_WINDOWS:
            with self.lock:
                self.cursor_pos = None
            return
        with self.lock:
            self.cursor_pos = None
            thread = self.thread
            active = bool(self.visible and thread is not None and thread.is_alive()
                          and threading.current_thread() is not thread)
        if active:
            done = threading.Event()
            self.cmds.put(('cursor', {'x': None, 'y': None, 'result': False}, done))
            done.wait(1.0)

    def hide(self):
        if not IS_WINDOWS:
            return
        if threading.current_thread() is self.thread:
            self._teardown()
            return
        with self.lock:
            thread = self.thread
            if thread is None or not thread.is_alive():
                return
        done = threading.Event()
        args = {}
        self.cmds.put(('hide', args, done))
        done.wait(2.0)

    def shutdown(self):
        if not IS_WINDOWS:
            return
        with self.lock:
            thread = self.thread
        if thread is None or not thread.is_alive():
            return
        done = threading.Event()
        self.cmds.put(('shutdown', {}, done))
        done.wait(1.5)


_OVERLAY = _Overlay()
atexit.register(_OVERLAY.shutdown)


def show(cancel_callback=None, label=None):
    """Show the frame and cancel buttons on every monitor above all apps. Returns True if shown."""
    return _OVERLAY.show(cancel_callback, label)


def hide():
    """Hide the overlay and remove its mouse hook; safe to call when hidden."""
    _OVERLAY.hide()


def move_cursor(x, y):
    """Place the agent's own pointer at screen (x, y) on the Computer Use overlay. Returns True if placed."""
    return _OVERLAY.move_cursor(x, y)


def reset_cursor():
    """Forget the agent's pointer when the whole Computer Use session ends (not between capture fallbacks)."""
    _OVERLAY.reset_cursor()


def visible():
    return _OVERLAY.visible


def capture_protected():
    """True when every overlay window is excluded from screen captures."""
    return bool(_OVERLAY.visible and _OVERLAY.protected)


def layout():
    """Rectangles the current overlay uses, for diagnostics/tests (empty when hidden)."""
    return {'buttons': list(_OVERLAY.button_rects), 'visible': _OVERLAY.visible,
            'protected': _OVERLAY.protected, 'hook': bool(_OVERLAY.hook),
            'cursor': _OVERLAY.cursor_pos, 'cursor_window': _OVERLAY.cursor is not None}
