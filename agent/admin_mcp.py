"""One-session administrator bridge for the Complete mode.

The helper is a separate elevated copy of the core (admin_helper.py). UAC appears
once when the mode starts; afterwards admin_run executes arbitrary PowerShell/CMD
with the elevated token until admin_stop or application exit. The transport is a
private named pipe; its client is verified by the kernel-supplied process id of the
helper we launched, not by a secret passed on the command line. It is not TCP.
"""
from __future__ import annotations

import atexit
import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import sys
import threading
import time
from typing import Annotated, Literal
import uuid

from pydantic import Field
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from runtime_paths import DATA_ROOT, SOURCE_ROOT

mcp = FastMCP("V-Agent Admin")
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
LOCK = threading.RLock()
START_LOCK = threading.Lock()
REQ_LOCK = threading.Lock()
STATE = {"client": None, "listener": None, "process": None, "pipe": None, "status": None}


def _helper_argv(pipe: str) -> list[str]:
    if getattr(sys, "frozen", False):
        base = [sys.executable, "--role", "admin-helper", "--"]
    else:
        base = [sys.executable, str(SOURCE_ROOT / "backend.py"), "--role", "admin-helper", "--"]
    return base + ["--pipe", pipe]


def _address(pipe: str) -> str:
    return r"\\.\pipe" + "\\" + pipe


def _named_pipe_peer_pid(connection) -> int:
    """The kernel's pid for the process holding the client end of this named pipe."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    getter = kernel32.GetNamedPipeClientProcessId
    getter.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
    getter.restype = wintypes.BOOL
    pid = wintypes.ULONG()
    if not getter(int(connection.fileno()), ctypes.byref(pid)):
        raise OSError(ctypes.get_last_error(), "GetNamedPipeClientProcessId failed")
    return int(pid.value)


def _helper_process_ids(root_pid: int) -> set[int]:
    """The launched process and the child its Python launcher may have created."""
    if not root_pid:
        return set()
    import psutil
    try:
        return {root_pid, *(child.pid for child in psutil.Process(root_pid).children(recursive=True))}
    except psutil.Error:
        return {root_pid}


def _shell_execute_runas(argv: list[str], directory: str | None) -> int:
    """Start the elevated helper and return its process id (kept alive by the returned handle)."""
    class ShellExecuteInfo(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", ctypes.c_void_p),
            ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", ctypes.c_void_p),
            ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", ctypes.c_void_p), ("hProcess", wintypes.HANDLE),
        ]
    hwnd = None
    try:
        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = wintypes.HWND
        hwnd = user32.GetForegroundWindow() or None
    except Exception:
        hwnd = None
    info = ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x40 | 0x100  # SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC
    info.hwnd = hwnd
    info.lpVerb = "runas"
    info.lpFile = argv[0]
    info.lpParameters = subprocess.list2cmdline(argv[1:])
    info.lpDirectory = directory
    info.nShow = 0  # SW_HIDE
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(ShellExecuteInfo)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        raise RuntimeError("Windows cancelled or could not open the UAC elevation prompt.")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetProcessId.argtypes = [wintypes.HANDLE]
    kernel32.GetProcessId.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    try:
        pid = int(kernel32.GetProcessId(info.hProcess))
        if not pid:
            raise RuntimeError("Could not identify the elevated helper process.")
        return pid
    finally:
        kernel32.CloseHandle(info.hProcess)


def _reset():
    with LOCK:
        client = STATE.get("client")
        listener = STATE.get("listener")
        STATE.update({"client": None, "listener": None, "pipe": None, "status": None})
    for handle in (client, listener):
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass


def _start() -> dict:
    from multiprocessing.connection import Listener
    with START_LOCK:
        with LOCK:
            if STATE.get("client") is not None:
                return STATE.get("status") or {"ok": True, "admin": True}
        _reset()
        pipe = "val-admin-" + uuid.uuid4().hex
        argv = _helper_argv(pipe)
        # No authkey is passed on the command line (another process could read argv).
        # Instead, every accepted client's pid must belong to the helper process we started.
        listener = Listener(_address(pipe), family="AF_PIPE", authkey=None)
        accepted = []
        accept_error = []
        root_pid = 0

        def _accept():
            try:
                while True:
                    candidate = listener.accept()
                    try:
                        peer = _named_pipe_peer_pid(candidate)
                    except OSError:
                        candidate.close()
                        continue
                    if peer in _helper_process_ids(root_pid):
                        accepted.append(candidate)
                        return
                    candidate.close()
            except Exception as exc:
                accept_error.append(exc)

        waiter = threading.Thread(target=_accept, daemon=True, name="val-admin-accept")
        waiter.start()
        try:
            if os.environ.get("VAL_ADMIN_NO_ELEVATE") == "1":
                process = subprocess.Popen(argv, cwd=str(DATA_ROOT) if DATA_ROOT.exists() else None, stdin=subprocess.DEVNULL,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                with LOCK:
                    STATE["process"] = process
                root_pid = process.pid
            else:
                directory = str(DATA_ROOT) if DATA_ROOT.exists() else None
                root_pid = _shell_execute_runas(argv, directory)
            waiter.join(timeout=45)
            if not accepted:
                detail = str(accept_error[0]) if accept_error else "timed out waiting for elevated helper connection"
                raise RuntimeError("The elevated helper did not connect in time: " + detail)
            with LOCK:
                STATE["listener"] = listener
                STATE["client"] = accepted[0]
                STATE["pipe"] = pipe
            reply = _request({"action": "status"}, timeout=10, auto_start=False)
            with LOCK:
                STATE["status"] = reply
            return reply
        except Exception:
            try:
                listener.close()
            except Exception:
                pass
            _reset()
            raise


def _request(payload: dict, timeout: float = 120, auto_start: bool = True) -> dict:
    with LOCK:
        client = STATE.get("client")
    if client is None and auto_start:
        _start()
        with LOCK:
            client = STATE.get("client")
    if client is None:
        raise RuntimeError("Administrator helper is not started.")
    with REQ_LOCK:
        try:
            client.send(payload)
            if not client.poll(timeout):
                raise TimeoutError("The elevated helper did not respond in time.")
            reply = client.recv()
            if not isinstance(reply, dict):
                raise RuntimeError("Invalid response from the elevated helper.")
            return reply
        except TimeoutError:
            _reset()
            raise
        except (EOFError, OSError) as error:
            _reset()
            raise RuntimeError("The elevated helper closed unexpectedly: " + str(error)) from None


def _status_text(reply) -> str:
    return json.dumps(reply, ensure_ascii=False)


@mcp.tool(annotations=WRITE)
def start() -> str:
    """Start the elevated one-session helper. Windows shows UAC once."""
    reply = dict(_start() or {})
    reply['active'] = True
    reply['standby'] = False
    return _status_text(reply)


@mcp.tool(annotations=READ)
def status() -> str:
    """Report whether the elevated helper is active or on standby (ready to auto-start on admin__run or admin__start)."""
    with LOCK:
        if STATE.get("client") is None:
            return _status_text({
                "ok": True,
                "active": False,
                "admin": False,
                "standby": True,
                "note": "The elevated Administrator helper is on standby (not started yet). Call admin__admin(action='run', command=...) when you need to execute an elevated command; Windows will prompt UAC once and run with full Administrator privileges."
            })
    try:
        reply = dict(_request({"action": "status"}, timeout=8, auto_start=False) or {})
        reply['active'] = True
        reply['standby'] = False
        return _status_text(reply)
    except Exception as error:
        return _status_text({"ok": False, "active": False, "error": str(error)})


@mcp.tool(annotations=WRITE)
def run(command: str, shell: str = "powershell", timeout: int = 120, cwd: str | None = None) -> str:
    """Run a PowerShell or CMD command with the elevated Windows token (auto-starts the UAC helper on first call if on standby). Output is capped."""
    if shell not in ("powershell", "cmd"):
        raise ValueError("shell must be 'powershell' or 'cmd'.")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("command cannot be empty.")
    run_timeout = max(1, min(int(timeout), 3600))
    reply = _request({"action": "run", "command": command, "shell": shell,
                      "timeout": run_timeout, "cwd": cwd}, timeout=run_timeout + 30)
    return _status_text(reply)


@mcp.tool(annotations=WRITE)
def admin(
    action: Annotated[Literal["run", "start", "status", "stop"], Field(description="Operation: run (execute command), status, start (open UAC session), or stop.")] = "run",
    command: Annotated[str, Field(description="Command to execute (required for action='run').")] = "",
    shell: Annotated[Literal["powershell", "cmd"], Field(description="Shell for action='run': powershell or cmd.")] = "powershell",
    timeout: Annotated[int, Field(description="Timeout in seconds for action='run' (1-3600).")] = 120,
    cwd: Annotated[str | None, Field(description="Optional working directory for action='run'.")] = None,
) -> str:
    """Manage or run commands in the elevated Administrator session (shows Windows UAC once on first run/start).
    action: run=execute command (needs command), status=check helper state, start=open UAC session early, stop=close session."""
    act = str(action or "run").strip().lower()
    if act == "start":
        return start()
    if act == "status":
        return status()
    if act == "stop":
        return stop()
    if act == "run":
        return run(command=command, shell=shell, timeout=timeout, cwd=cwd)
    raise ValueError(f"Invalid admin action {act!r}; valid actions are: run, start, status, stop.")


@mcp.tool(annotations=WRITE)
def stop() -> str:
    """Stop the elevated helper and close its private pipe."""
    with LOCK:
        client = STATE.get("client")
        process = STATE.get("process")
        STATE["process"] = None
    if client is not None:
        try:
            client.send({"action": "stop"})
            client.close()
        except Exception:
            pass
    if process is not None:
        try:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=3)
        except Exception:
            pass
    _reset()
    return _status_text({"ok": True, "active": False})


atexit.register(stop)

if __name__ == "__main__":
    mcp.run()
