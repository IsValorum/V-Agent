"""Computer Use for the Complete mode: screen capture + Windows OCR + mouse/keyboard.

Screenshots are saved under data/screenshots and their OCR text is returned, so
text-only local models can still read what is on screen. Vision-capable models can
later receive the PNG path. Input uses Win32 SendInput; elevated windows require the
admin helper and are out of scope for this basic layer.
"""
from __future__ import annotations

from typing import Annotated, Literal
import atexit
import ctypes
from ctypes import wintypes
import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path

from pydantic import Field
from PIL import ImageGrab
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from runtime_paths import DATA_ROOT, SOURCE_ROOT

mcp = FastMCP("V-Agent Computer")
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)

ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
user32.GetForegroundWindow.restype = wintypes.HWND
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
user32.VkKeyScanW.restype = ctypes.c_short


def _dpi_aware():
    """Work in physical pixels. The screenshot is physical, but a DPI-unaware process moves the mouse in scaled
    coordinates: at 125 % a click at a point read from the screenshot landed 25 % off (1920x1080 seen as 1536x864)."""
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):   # per-monitor v2
            return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except (AttributeError, OSError):
        pass
    try:
        user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


_dpi_aware()


def _screen_origin() -> tuple[int, int]:
    """Top-left of the whole desktop: negative when a monitor sits left of or above the main one."""
    return int(user32.GetSystemMetrics(76)), int(user32.GetSystemMetrics(77))


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", INPUTUNION)]


def _send(*items: INPUT):
    array = (INPUT * len(items))(*items)
    if user32.SendInput(len(items), array, ctypes.sizeof(INPUT)) != len(items):
        raise OSError("SendInput was blocked by Windows UIPI or an inactive/locked desktop session.")


def _mouse(flags: int, x: int = 0, y: int = 0, data: int = 0):
    _send(INPUT(type=0, u=INPUTUNION(mi=MOUSEINPUT(x, y, data, flags, 0, 0))))


def _key(vk: int, up: bool = False):
    flags = 0x0002 if up else 0
    _send(INPUT(type=1, u=INPUTUNION(ki=KEYBDINPUT(vk, 0, flags, 0, 0))))


def _window_text(hwnd) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def _active_window() -> dict:
    hwnd = user32.GetForegroundWindow()
    pid = wintypes.DWORD()
    if hwnd:
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return {"hwnd": int(hwnd or 0), "pid": int(pid.value), "title": _window_text(hwnd) if hwnd else ""}


_OCR_LOCK = threading.Lock()
_OCR_PROC: subprocess.Popen | None = None
_OCR_WORKER_SCRIPT = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($WinRtTask, $ResultType) {
  $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
  $netTask = $asTask.Invoke($null, @($WinRtTask))
  $netTask.Wait(-1) | Out-Null
  $netTask.Result
}
[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $engine) { exit 2 }
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
while ($null -ne ($line = [Console]::In.ReadLine())) {
  if (-not $line) { continue }
  try {
    $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($line)) ([Windows.Storage.StorageFile])
    $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    try {
      $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
      $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
      $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
      $lines = New-Object System.Collections.ArrayList
      foreach ($l in $result.Lines) {
        $x1 = [double]::MaxValue; $y1 = [double]::MaxValue; $x2 = 0.0; $y2 = 0.0
        foreach ($w in $l.Words) {
          $r = $w.BoundingRect
          if ($r.X -lt $x1) { $x1 = $r.X }; if ($r.Y -lt $y1) { $y1 = $r.Y }
          if ($r.X + $r.Width -gt $x2) { $x2 = $r.X + $r.Width }; if ($r.Y + $r.Height -gt $y2) { $y2 = $r.Y + $r.Height }
        }
        if ($x2 -gt 0) { [void]$lines.Add(@{ t = [string]$l.Text; x1 = [int]$x1; y1 = [int]$y1; x2 = [int]$x2; y2 = [int]$y2 }) }
      }
      $out = ConvertTo-Json -Compress -Depth 4 -InputObject @{ ok = $true; text = [string]$result.Text; lines = $lines.ToArray() }
    } finally {
      $stream.Dispose()
    }
  } catch {
    $out = @{ ok = $false; text = "" } | ConvertTo-Json -Compress
  }
  [Console]::Out.WriteLine($out)
  [Console]::Out.Flush()
}
"""


def _stop_ocr_worker():
    global _OCR_PROC
    proc = _OCR_PROC
    _OCR_PROC = None
    if proc is not None:
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
            except OSError:
                pass


atexit.register(_stop_ocr_worker)


def _start_ocr_worker() -> subprocess.Popen | None:
    global _OCR_PROC
    if _OCR_PROC is not None and _OCR_PROC.poll() is None:
        return _OCR_PROC
    _stop_ocr_worker()
    import base64
    powershell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                              "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    encoded = base64.b64encode(_OCR_WORKER_SCRIPT.encode("utf-16-le")).decode("ascii")
    try:
        _OCR_PROC = subprocess.Popen(
            [powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return _OCR_PROC
    except OSError:
        _OCR_PROC = None
        return None


def _ocr_oneshot(path: Path) -> str:
    script = SOURCE_ROOT / "agent" / "ocr.ps1"
    if not script.is_file():
        return ""
    powershell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                              "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    try:
        result = subprocess.run([powershell, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
                                 "-File", str(script), "-Path", str(path)],
                                capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (result.stdout or "")[:20_000]
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _ocr_readline(proc, timeout: float = 30.0) -> str:
    """Read one line from the persistent OCR worker with a timeout so _OCR_LOCK cannot deadlock."""
    q: queue.Queue[str | BaseException] = queue.Queue(1)
    def _reader():
        try:
            q.put(proc.stdout.readline())
        except BaseException as exc:
            q.put(exc)
    threading.Thread(target=_reader, daemon=True).start()
    try:
        item = q.get(timeout=timeout)
    except queue.Empty:
        raise TimeoutError("OCR worker timed out") from None
    if isinstance(item, BaseException):
        raise item
    return item


def _ocr_result(path: Path) -> dict:
    """{"text": ..., "lines": [(text, x1, y1, x2, y2), ...]} in image pixels; lines are empty from the fallback."""
    with _OCR_LOCK:
        proc = _start_ocr_worker()
        if proc is not None and proc.stdin and proc.stdout:
            try:
                proc.stdin.write(str(path) + "\n")
                proc.stdin.flush()
                line = _ocr_readline(proc, timeout=30.0)
                if line:
                    data = json.loads(line)
                    if isinstance(data, dict) and data.get("ok"):
                        raw = data.get("lines") or []
                        if isinstance(raw, dict):
                            raw = [raw]
                        lines = []
                        for item in raw if isinstance(raw, list) else []:
                            if isinstance(item, dict) and str(item.get("t") or "").strip():
                                try:
                                    lines.append((str(item["t"]), int(item["x1"]), int(item["y1"]), int(item["x2"]), int(item["y2"])))
                                except (KeyError, TypeError, ValueError):
                                    continue
                        return {"text": str(data.get("text") or "")[:20_000], "lines": lines}
            except (OSError, ValueError, TimeoutError):
                _stop_ocr_worker()
    return {"text": _ocr_oneshot(path), "lines": []}


def _ocr(path: Path) -> str:
    return _ocr_result(path)["text"]


def _located_text(result: dict, dx: int = 0, dy: int = 0) -> str:
    """OCR lines with the point to click on each one: "text [x,y]" (the centre of the line, offset by dx, dy).
    Plain OCR text gave a model without vision no way to know where anything was."""
    if not result["lines"]:
        return result["text"]
    rows, size = [], 0
    for text, x1, y1, x2, y2 in result["lines"]:
        row = "%s [%d,%d]" % (text, (x1 + x2) // 2 + dx, (y1 + y2) // 2 + dy)
        size += len(row) + 1
        if size > 20_000:
            rows.append("[... more lines not shown]")
            break
        rows.append(row)
    return "\n".join(rows)


SCREENSHOTS_KEPT = 40


def _screenshot() -> dict:
    folder = DATA_ROOT / "screenshots"
    folder.mkdir(parents=True, exist_ok=True)
    # Milliseconds and a suffix: two captures in the same second used to overwrite each other.
    path = folder / ("screen-%s-%03d-%s.png" % (time.strftime("%Y%m%d-%H%M%S"), int(time.time() * 1000) % 1000,
                                               os.urandom(2).hex()))
    try:
        image = ImageGrab.grab(all_screens=True)
    except OSError as error:
        raise RuntimeError(
            f"Screen capture failed ({error}). Windows blocks desktop grabs when the session is locked, disconnected, or headless."
        ) from error
    image.save(path)
    # Captures (several MB each) are kept for the latest few only; they used to pile up for good.
    try:
        older = sorted(folder.glob("screen-*.png"), key=lambda item: item.stat().st_mtime)[:-SCREENSHOTS_KEPT]
        for item in older:
            item.unlink(missing_ok=True)
    except OSError:
        pass
    left, top = _screen_origin()
    result = _ocr_result(path)
    return {"ok": True, "path": str(path), "width": image.width, "height": image.height,
            "screen_origin": [left, top], "active": _active_window(),
            "ocr": _located_text(result, left, top),
            **({"note": "Each OCR line ends with [x,y]: the screen point at its centre, ready for computer__mouse(action='click', x=..., y=...)."}
               if result["lines"] else {})}


@mcp.tool(annotations=READ)
def screen_capture() -> str:
    """Capture the full desktop as PNG (saved under data/screenshots) and return the active window and the OCR text,
    each line followed by [x,y], the screen point at its centre to use with computer__mouse(action='click')."""
    return json.dumps(_screenshot(), ensure_ascii=False)


@mcp.tool(annotations=READ)
def ocr_image(path: str) -> str:
    """Run Windows OCR on an existing PNG, JPEG or BMP and return its text, each line followed by [x,y] in image pixels."""
    image = Path(path).expanduser().resolve()
    if not image.is_file():
        raise ValueError(f'Image file not found at "{image}" (pass a path relative to the conversation working folder or an existing absolute path).')
    if image.suffix.lower() not in (".png", ".jpg", ".jpeg", ".bmp"):
        raise ValueError(f'Unsupported image format "{image.suffix}" for {image}: pass a .png, .jpg, .jpeg or .bmp file.')
    return json.dumps({"ok": True, "path": str(image), "text": _located_text(_ocr_result(image))}, ensure_ascii=False)


@mcp.tool(annotations=READ)
def window_list(limit: int = 40) -> str:
    """List visible top-level windows with titles, process names and the active marker."""
    items = []
    foreground = user32.GetForegroundWindow()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _):
        if len(items) >= max(1, min(int(limit), 100)):
            return True
        if not user32.IsWindowVisible(hwnd):
            return True
        title = _window_text(hwnd).strip()
        if not title:
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        name = ""
        try:
            import psutil
            name = psutil.Process(pid.value).name()
        except Exception:
            pass
        items.append({"hwnd": int(hwnd), "title": title[:180], "pid": int(pid.value),
                      "process": name, "active": bool(foreground) and int(hwnd) == int(foreground)})
        return True

    user32.EnumWindows(callback, 0)
    return json.dumps({"ok": True, "active": _active_window(), "windows": items}, ensure_ascii=False)


@mcp.tool(annotations=WRITE)
def window_focus(title_contains: str) -> str:
    """Bring the first visible window whose title contains the text to the foreground."""
    needle = str(title_contains or "").strip().lower()
    if not needle:
        raise ValueError("Provide part of the window title.")
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            title = _window_text(hwnd)
            if needle in title.lower():
                found.append((hwnd, title))
                return False
        return True

    user32.EnumWindows(callback, 0)
    if not found:
        raise ValueError(f"No visible window title contains {title_contains!r}. Call computer__window(action='list') to see open windows.")
    hwnd, title = found[0]
    for attempt in range(2):
        user32.ShowWindow(hwnd, 9)
        if attempt == 1:
            _key(0x12)
            _key(0x12, True)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        focus_deadline = time.monotonic() + 0.18
        while True:
            active = _active_window()
            if active.get("hwnd") == int(hwnd) or time.monotonic() >= focus_deadline:
                break
            time.sleep(0.02)
        if active.get("hwnd") == int(hwnd):
            break
    else:
        active = _active_window()
    focused = active.get("hwnd") == int(hwnd)
    out = {"ok": focused, "hwnd": int(hwnd), "title": title[:180], "active": active}
    if not focused:
        out["error"] = "Window did not acquire foreground focus."
    return json.dumps(out, ensure_ascii=False)


@mcp.tool(annotations=WRITE)
def mouse_move(x: int, y: int) -> str:
    """Move the mouse to absolute screen coordinates (physical pixels, as computer__screen_capture reports them)."""
    if not user32.SetCursorPos(int(x), int(y)):
        raise OSError("SetCursorPos failed (desktop may be locked, disconnected, or blocked).")
    return json.dumps({"ok": True, "x": int(x), "y": int(y)})


@mcp.tool(annotations=WRITE)
def mouse_click(x: int, y: int, button: Literal["left", "right", "middle"] = "left", clicks: int = 1) -> str:
    """Click at absolute screen coordinates (physical pixels; the [x,y] after an OCR line of computer__screen_capture)."""
    count = int(clicks)
    if not 1 <= count <= 3:
        raise ValueError("clicks must be between 1 and 3.")
    flags = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}.get(str(button).lower())
    if not flags:
        raise ValueError("button must be left, right, or middle.")
    if not user32.SetCursorPos(int(x), int(y)):
        raise OSError("SetCursorPos failed (desktop may be locked, disconnected, or blocked).")
    for _ in range(count):
        _mouse(flags[0]); _mouse(flags[1]); time.sleep(0.05)
    return json.dumps({"ok": True, "x": int(x), "y": int(y), "button": button}, ensure_ascii=False)


@mcp.tool(annotations=WRITE)
def mouse_scroll(amount: int) -> str:
    """Scroll the wheel; positive is up, negative is down (typically 120 per notch)."""
    delta = int(amount)
    if delta == 0:
        raise ValueError("amount cannot be 0 (use positive to scroll up, negative to scroll down, e.g. 120 or -120).")
    _mouse(0x0800, data=delta)
    return json.dumps({"ok": True, "amount": delta})


KEY_NAMES = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
    "space": 0x20, "backspace": 0x08, "delete": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B,
}
for _i in range(1, 13):
    KEY_NAMES["f" + str(_i)] = 0x6F + _i


@mcp.tool(annotations=WRITE)
def keyboard_type(text: str) -> str:
    """Type Unicode text into the focused control using SendInput."""
    if not isinstance(text, str) or not text:
        raise ValueError("text cannot be empty.")
    payload = text.replace("\r\n", "\n").replace("\r", "\n")
    if len(payload) > 4000:
        raise ValueError("text is too long for one keyboard_type call (max 4000 characters); split it into smaller calls.")
    batch: list[INPUT] = []
    count = 0
    for char in payload:
        if char == "\n":
            batch.append(INPUT(type=1, u=INPUTUNION(ki=KEYBDINPUT(0x0D, 0, 0, 0, 0))))
            batch.append(INPUT(type=1, u=INPUTUNION(ki=KEYBDINPUT(0x0D, 0, 0x0002, 0, 0))))
        elif char == "\t":
            batch.append(INPUT(type=1, u=INPUTUNION(ki=KEYBDINPUT(0x09, 0, 0, 0, 0))))
            batch.append(INPUT(type=1, u=INPUTUNION(ki=KEYBDINPUT(0x09, 0, 0x0002, 0, 0))))
        else:
            raw_u16 = char.encode("utf-16-le")
            for idx in range(0, len(raw_u16), 2):
                scan = int.from_bytes(raw_u16[idx:idx + 2], "little")
                batch.append(INPUT(type=1, u=INPUTUNION(ki=KEYBDINPUT(0, scan, 0x0004, 0, 0))))
                batch.append(INPUT(type=1, u=INPUTUNION(ki=KEYBDINPUT(0, scan, 0x0004 | 0x0002, 0, 0))))
        count += 1
        if len(batch) >= 32:
            _send(*batch)
            batch.clear()
            time.sleep(0.002)
    if batch:
        _send(*batch)
    return json.dumps({"ok": True, "characters": count}, ensure_ascii=False)


_CHAR_KEY_ALIASES = {"plus": "+", "minus": "-", "comma": ",", "period": ".", "dot": ".", "slash": "/", "equal": "=", "equals": "="}


_MODIFIER_BITS = ((0x01, 0x10), (0x02, 0x11), (0x04, 0x12))  # Shift, Ctrl, Alt in VkKeyScanW's high byte
_MODIFIER_VKS = (0x10, 0x11, 0x12)


def _key_sequence(keys: str) -> list[int]:
    """Virtual-key codes for a key or combo, with Shift/Ctrl/Alt required by layout symbols first."""
    raw = str(keys or "").strip()
    if raw == "+":
        parts = ["+"]
    elif raw.endswith("++"):
        parts = [p.strip().lower() for p in raw[:-2].split("+") if p.strip()] + ["+"]
    else:
        parts = [p.strip().lower() for p in raw.split("+") if p.strip()]
    if not parts:
        raise ValueError("Provide a key name.")
    modifiers: list[int] = []
    sequence: list[int] = []
    for part in parts:
        code = KEY_NAMES.get(part)
        extra: list[int] = []
        if code is None:
            ch = _CHAR_KEY_ALIASES.get(part, part if len(part) == 1 else "")
            if ch:
                up = ch.upper()
                if ("A" <= up <= "Z") or ("0" <= ch <= "9"):
                    code = ord(up)
                else:
                    vk = int(user32.VkKeyScanW(ch))
                    if vk != -1 and (vk & 0xFF) != 0xFF:
                        code = vk & 0xFF
                        state = (vk >> 8) & 0xFF
                        extra = [mod for bit, mod in _MODIFIER_BITS if state & bit]
        if code is None:
            raise ValueError(f"Unsupported key: {part}. Use names such as Enter, Tab, Esc, Backspace, Delete, F1-F12, arrows (Up/Down/Left/Right) "
                             "or single characters, joined with + (Ctrl+L, Alt+F4).")
        if code in _MODIFIER_VKS:
            if code not in modifiers:
                modifiers.append(code)
            continue
        for mod in extra:
            if mod not in modifiers:
                modifiers.append(mod)
        sequence.append(code)
    if not sequence and not modifiers:
        raise ValueError("Provide a key name.")
    return modifiers + sequence


@mcp.tool(annotations=WRITE)
def keyboard_key(keys: str) -> str:
    """Press a key or combo such as Enter, Tab, Ctrl+L, Alt+F4 or Shift+Tab."""
    codes = _key_sequence(keys)
    pressed = []
    try:
        for code in codes:
            _key(code)
            pressed.append(code)
    finally:
        for code in reversed(pressed):
            try:
                _key(code, True)
            except OSError:
                pass
    return json.dumps({"ok": True, "keys": keys}, ensure_ascii=False)


@mcp.tool(annotations=WRITE)
def window(
    action: Annotated[Literal["list", "focus"], Field(description="Operation: list open windows, or focus a window matching title_contains.")] = "list",
    title_contains: Annotated[str, Field(description="Substring of the window title to focus (required for action='focus').")] = "",
    limit: Annotated[int, Field(description="Max windows to list (used for action='list').")] = 40,
) -> str:
    """List visible windows or focus one by title substring. action: list=list windows, focus=bring matching window to foreground."""
    act = str(action or "list").strip().lower()
    if act == "list":
        return window_list(limit=limit)
    if act == "focus":
        return window_focus(title_contains=title_contains)
    raise ValueError(f"Invalid window action {act!r}; valid actions are: list, focus.")


@mcp.tool(annotations=WRITE)
def mouse(
    action: Annotated[Literal["click", "move", "scroll"], Field(description="Operation: click, move, or scroll.")] = "click",
    x: Annotated[int | None, Field(description="Physical pixel X coordinate (required for click and move).")] = None,
    y: Annotated[int | None, Field(description="Physical pixel Y coordinate (required for click and move).")] = None,
    button: Annotated[Literal["left", "right", "middle"], Field(description="Mouse button for action='click'.")] = "left",
    clicks: Annotated[int, Field(description="Number of clicks for action='click' (1-3).")] = 1,
    amount: Annotated[int | None, Field(description="Wheel scroll delta: positive=up, negative=down, e.g. 120 or -120 (required for action='scroll' unless direction is given).")] = None,
    direction: Annotated[Literal["up", "down"] | None, Field(description="Scroll direction for action='scroll': up or down (equivalent to amount 120 or -120).")] = None,
) -> str:
    """Control the desktop mouse in physical screen pixels (the [x,y] from computer__screen_capture OCR).
    action: click=click at x,y (button, clicks); move=move cursor to x,y; scroll=scroll wheel by amount (positive up, negative down, e.g. 120 or -120) or direction (up/down)."""
    act = str(action or "click").strip().lower()
    if act == "scroll":
        if amount is None and direction is not None:
            side = str(direction).strip().lower()
            side = {"top": "up", "bottom": "down", "scroll_up": "up", "scroll_down": "down"}.get(side, side)
            if side not in ("up", "down"):
                raise ValueError("direction must be up or down.")
            amount = 120 if side == "up" else -120
        if amount is None:
            raise ValueError("amount or direction is required for mouse(action='scroll') (e.g. 120 up, -120 down or direction='down').")
        return mouse_scroll(amount=amount)
    if act in ("click", "move"):
        if x is None or y is None:
            raise ValueError(f"x and y coordinates are required for mouse(action={act!r}).")
        return mouse_click(x=x, y=y, button=button, clicks=clicks) if act == "click" else mouse_move(x=x, y=y)
    raise ValueError(f"Invalid mouse action {act!r}; valid actions are: click, move, scroll.")


@mcp.tool(annotations=WRITE)
def keyboard(
    action: Annotated[Literal["type", "key"], Field(description="Operation: type verbatim text, or key for shortcut/key press.")] = "type",
    text: Annotated[str, Field(description="Text to type verbatim (required for action='type').")] = "",
    keys: Annotated[str, Field(description="Key or combo like Enter, Tab, Ctrl+L, Alt+F4 (required for action='key').")] = "",
) -> str:
    """Type Unicode text or press a key/shortcut into the focused window.
    action: type=type text verbatim; key=press a key or combo in keys (Enter, Tab, Ctrl+L, Alt+F4)."""
    act = str(action or "type").strip().lower()
    act = {"text": "type", "write": "type", "type_text": "type",
           "press": "key", "shortcut": "key", "combo": "key", "hotkey": "key"}.get(act, act)
    if act == "type":
        return keyboard_type(text=text or keys)
    if act == "key":
        return keyboard_key(keys=keys or text)
    raise ValueError(f"Invalid keyboard action {act!r}; valid actions are: type, key.")


if __name__ == "__main__":
    mcp.run()
