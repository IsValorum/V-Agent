"""Elevated one-shot command helper for V-Agent.

Started by admin_mcp.py through ShellExecuteW("runas"), so Windows shows UAC once.
It listens on a private named pipe and executes commands with the elevated token. The
parent verifies this process's PID on the pipe before sending anything; no secret is
passed on the command line. It never listens on TCP and stops when the pipe closes.
"""
from __future__ import annotations

import argparse
import base64
import ctypes
import os
import subprocess
import time
from multiprocessing.connection import Client


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def execute(command: str, shell: str, timeout: int, cwd: str | None):
    timeout = max(1, min(int(timeout), 3600))
    windows = os.environ.get("SystemRoot", r"C:\Windows")
    env = {k: v for k, v in os.environ.items() if k != "STRATA_PC_ACCESS_KEY"}
    # Native Windows tools first: Git's MSYS whoami/find/sort otherwise shadow System32 ones.
    env["PATH"] = os.path.join(windows, "System32") + os.pathsep + str(env.get("PATH") or "")
    batch = None
    if shell == "cmd":
        executable = os.path.join(windows, "System32", "cmd.exe")
        if "\n" in command or "\r" in command:
            import tempfile
            with tempfile.NamedTemporaryFile("w", suffix=".cmd", prefix="va-admin-", dir=tempfile.gettempdir(),
                                             delete=False, encoding="utf-8", newline="\r\n") as bf:
                bf.write("@echo off\n" + command + "\n")
                batch = bf.name
            env["STRATA_ADMIN_COMMAND"] = batch
        else:
            env["STRATA_ADMIN_COMMAND"] = command
        # String command line + delayed expansion passes quotes intact (list2cmdline turns " into \" for cmd).
        argv = (f'"{executable}" /d /v:on /s /c "chcp 65001>nul & '
                f'"{executable}" /d /v:off /s /c "!STRATA_ADMIN_COMMAND!""')
    else:
        executable = os.path.join(windows, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        prelude = ("$ProgressPreference = 'SilentlyContinue'; "
                   "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
                   "$OutputEncoding = [Console]::OutputEncoding; $ErrorActionPreference = 'Stop'; "
                   # Error messages in English for the model (Windows writes them in the system language).
                   "[System.Threading.Thread]::CurrentThread.CurrentUICulture = 'en-US';" + chr(10))
        script = prelude + "try { & {" + chr(10) + command + chr(10) + "}" + chr(10) + \
                 "if (-not $?) { if ($LASTEXITCODE) { exit $LASTEXITCODE }; exit 1 }" + chr(10) + \
                 "} catch { [Console]::Error.WriteLine($_.ToString()); exit 1 }"
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        argv = [executable, "-NoLogo", "-NoProfile", "-NonInteractive", "-OutputFormat", "Text", "-EncodedCommand", encoded]
    started = time.monotonic()
    # Bytes, read like shell_run's: cmd writes in the console code page, and decoding it as UTF-8 turned every
    # accented letter of its messages into a replacement character.
    from shell_hygiene import decode
    import tempfile
    # subprocess.run(timeout=) killed only cmd/powershell and then waited for the pipes, which a child program
    # (ping, a server) kept open: a 3 s limit ran the whole 30 s command. Output goes to files and the whole
    # process tree is stopped at the limit.
    with tempfile.TemporaryFile() as out_file, tempfile.TemporaryFile() as err_file:
        process = subprocess.Popen(argv, cwd=cwd or None, stdin=subprocess.DEVNULL, stdout=out_file, stderr=err_file,
                                   env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        timed_out = False
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            subprocess.run([os.path.join(windows, "System32", "taskkill.exe"), "/F", "/T", "/PID", str(process.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        out_file.seek(0)
        err_file.seek(0)
        stdout, stderr = decode(out_file.read()), decode(err_file.read())
    if timed_out:
        if batch:
            try:
                os.unlink(batch)
            except OSError:
                pass
        return {"ok": False, "exit_code": None, "timed_out": True, "stdout": stdout[-200_000:],
                "stderr": (stderr[-50_000:] + "\n" if stderr else "")
                          + f"Timed out after {timeout} s; the command was stopped (the output above is what it printed until then).",
                "elapsed_s": round(time.monotonic() - started, 2), "shell": shell}
    if batch:
        try:
            os.unlink(batch)
        except OSError:
            pass
    return {
        "ok": process.returncode == 0,
        "exit_code": process.returncode,
        "stdout": stdout[-200_000:],
        "stderr": stderr[-50_000:],
        "elapsed_s": round(time.monotonic() - started, 2),
        "shell": shell,
    }

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pipe", required=True)
    args = parser.parse_args()
    address = r"\\.\pipe" + "\\" + args.pipe
    connection = None
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            connection = Client(address, family="AF_PIPE", authkey=None)
            break
        except (OSError, EOFError):
            time.sleep(0.1)
    if connection is None:
        return
    try:
        while True:
            try:
                request = connection.recv()
            except (EOFError, OSError):
                break
            if not isinstance(request, dict):
                continue
            action = request.get("action")
            if action == "stop":
                break
            if action == "status":
                reply = {"ok": True, "admin": is_admin(), "pid": os.getpid(),
                         "user": os.environ.get("USERNAME", ""), "helper": True}
            elif action == "run":
                reply = execute(str(request.get("command") or ""), str(request.get("shell") or "powershell"),
                                int(request.get("timeout") or 120), request.get("cwd"))
                reply["admin"] = is_admin()
            else:
                reply = {"ok": False, "error": "invalid action"}
            connection.send(reply)
    finally:
        connection.close()


if __name__ == "__main__":
    main()
