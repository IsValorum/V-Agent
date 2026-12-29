"""Fail-closed Windows command execution using the bundled Microsoft MXC preview."""
import base64
import hashlib
import json
import os
import re
import shutil
import stat
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import uuid

from runtime_paths import RUNTIME_ROOT

_EXPECTED='6049c64723af1173c3739dc6cd6b2f33f6c021bb2832c4216233cba7f71aee9a'
_BINARY=RUNTIME_ROOT/'mxc'/'wxc-exec.exe'
_LOCK=threading.Lock()
_STATUS=None
_NO_WINDOW=getattr(subprocess,'CREATE_NO_WINDOW',0)


def _scan(root):
    """Reject links and oversized trees rather than granting an unchecked project."""
    from access_policy import unsafe_tree_entries
    try:
        unsafe = unsafe_tree_entries(root)
    except ValueError:
        raise ValueError('Project is too large to verify for isolated execution (50,000 entries).') from None
    for path, reason in unsafe:
        if reason == 'hardlink':
            raise ValueError('Isolated execution cannot use a workspace containing hard-linked files: ' + path)
        raise ValueError('Isolated execution requires a workspace without symbolic links or junctions: ' + path)


def _snapshot_paths(root):
    """Collect normalized path -> (st_dev, st_ino) for existing files in `root` before a sandbox command runs."""
    seen = {}
    for folder, _dirs, names in os.walk(root):
        for name in names:
            full = os.path.join(folder, name)
            try:
                st = os.lstat(full)
                seen[os.path.normcase(os.path.abspath(full))] = (st.st_dev, st.st_ino)
            except OSError:
                pass
    return seen


def _cleanup_links(root, existing_paths=None):
    """Remove links/hardlinks a command just created; return (removed, failures).

    The isolated runner requires a link-free workspace before starting (see _scan).  A command can
    still create one; leaving it there would let the host file tools follow it later, so only the
    newly created link entries themselves are removed (pre-existing original inodes are never
    touched) and the command is reported as failed by run().
    """
    from access_policy import unsafe_tree_entries
    try:
        unsafe = unsafe_tree_entries(root)
    except (OSError, ValueError) as error:
        return [], ['could not inspect the workspace: ' + str(error)[:200]]
    removed, failures = [], []
    hardlink_groups = {}
    links_only = []
    pre_inodes = set(existing_paths.values()) if isinstance(existing_paths, dict) else set()
    preserved_inodes = set()
    preserved_readonly_paths = {}
    for path, reason in unsafe:
        if reason == 'link':
            links_only.append(path)
        else:
            norm = os.path.normcase(os.path.abspath(path))
            try:
                st = os.lstat(path)
                key = (st.st_dev, st.st_ino)
                ctime = getattr(st, 'st_ctime_ns', 0)
            except OSError:
                key = None
                ctime = 0
            if isinstance(existing_paths, dict):
                if norm in existing_paths and key is not None and existing_paths[norm] == key:
                    # Only preserve if the path still points to its original pre-existing inode.
                    preserved_inodes.add(key)
                    try:
                        if not (st.st_mode & stat.S_IWRITE):
                            preserved_readonly_paths[key] = path
                    except Exception:
                        pass
                    continue
            elif existing_paths is not None and norm in existing_paths:
                if key is not None:
                    preserved_inodes.add(key)
                    try:
                        if not (st.st_mode & stat.S_IWRITE):
                            preserved_readonly_paths[key] = path
                    except Exception:
                        pass
                continue
            hardlink_groups.setdefault(key, []).append((ctime, path))
    def _force_unlink(target_path, restore_ro_path=None):
        cleared_ro = False
        try:
            os.unlink(target_path)
        except PermissionError:
            try:
                os.chmod(target_path, stat.S_IWRITE)
                cleared_ro = True
            except OSError:
                pass
            os.unlink(target_path)
        finally:
            if cleared_ro and restore_ro_path:
                try:
                    os.chmod(restore_ro_path, stat.S_IREAD)
                except OSError:
                    pass
    for path in links_only:
        try:
            try:
                _force_unlink(path)
            except OSError:
                os.rmdir(path)
            removed.append(path)
        except OSError as error:
            failures.append(path + ': ' + str(error)[:160])
    for key, entries in hardlink_groups.items():
        # Never delete the last surviving link to a pre-existing inode (even if the original
        # file was renamed after a hardlink was created), or when called with a non-dict/None snapshot
        # unless another link to this inode was already preserved.
        restore_ro = preserved_readonly_paths.get(key)
        if key is not None and len(entries) > 1 and key not in preserved_inodes and (
                existing_paths is None
                or not isinstance(existing_paths, dict)
                or key in pre_inodes):
            sorted_entries = sorted(entries, key=lambda item: (item[0], item[1]))
            kept_path = sorted_entries[0][1]
            if not restore_ro:
                try:
                    if not (os.lstat(kept_path).st_mode & stat.S_IWRITE):
                        restore_ro = kept_path
                except OSError:
                    pass
            entries = sorted_entries[1:]
        for _ctime, path in entries:
            try:
                _force_unlink(path, restore_ro_path=restore_ro)
                removed.append(path)
            except OSError as error:
                failures.append(path + ': ' + str(error)[:160])
    return removed, failures


_RUNTIMES=None


def _registered_pythons():
    """Official installers register here even when "Add to PATH" was left unchecked (PEP 514)."""
    try:import winreg
    except ImportError:return []
    found=[]
    for hive in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
        try:core=winreg.OpenKey(hive,r'Software\Python\PythonCore')
        except OSError:continue
        with core:
            index=0
            while True:
                try:tag=winreg.EnumKey(core,index)
                except OSError:break
                index+=1
                try:
                    with winreg.OpenKey(core,tag+r'\InstallPath') as key:found.append((tag,winreg.QueryValue(key,None)))
                except OSError:pass
    def order(item):
        parts=[int(p) if p.isdigit() else 0 for p in item[0].split('-')[0].split('.')[:2]]
        return parts+[0]*(2-len(parts))
    return [path for _,path in sorted(found,key=order,reverse=True) if path]


def _python_home():
    """Locate a real Python install (not a Store alias or venv) to expose read-only in the container."""
    import shutil
    candidates=[shutil.which(name) for name in ('python','python3')]
    candidates+=[str(Path(path)/'python.exe') for path in _registered_pythons()]
    for found in candidates:
        if not found or 'windowsapps' in found.lower() or not Path(found).is_file():continue
        home=Path(found).resolve().parent
        config=home.parent/'pyvenv.cfg' if home.name.lower()=='scripts' else home/'pyvenv.cfg'
        if config.is_file():
            for line in config.read_text(encoding='utf-8',errors='replace').splitlines():
                key,_,value=line.partition('=')
                if key.strip().lower()=='home':home=Path(value.strip());break
        if (home/'python.exe').is_file() and (home/'Lib').is_dir():return home
    return None


def _python3_alias(home):
    """Models trained on Linux type python3; on Windows the installer only provides python.exe."""
    try:
        from runtime_paths import DATA_ROOT
        folder=Path(DATA_ROOT)/'cache'/'isolation-aliases'
        folder.mkdir(parents=True,exist_ok=True)
        shim=folder/'python3.cmd';text=f'@"{home / "python.exe"}" %*\r\n'
        if not shim.is_file() or shim.read_text(encoding='utf-8')!=text:shim.write_text(text,encoding='utf-8',newline='')
        return str(folder)
    except (OSError,ImportError):return None


def runtimes():
    """Read-only interpreter folders available inside isolation; Node and most System32 tools do not start there."""
    global _RUNTIMES
    if _RUNTIMES is None:
        home=_python_home();_RUNTIMES={}
        if home:
            _RUNTIMES['python']=str(home)
            alias=_python3_alias(home)
            if alias:_RUNTIMES['python3']=alias
    return dict(_RUNTIMES)


def _hint(code,err):
    text=err.lower()
    if code in (3221225794, 3221225477) or 'no se reconoce' in text or 'not recognized' in text or 'acceso denegado' in text or 'access is denied' in text:
        tools=', '.join(runtimes()) or 'none'
        return ('\n[hint] Isolated mode runs CMD built-ins (echo, type, set, cd, mkdir, copy) plus: '+tools+
                ' with shell="cmd" (use shell="cmd" for python/python3: this container loses external program output under PowerShell). '
                'where, node, git, tree and some System32 tools are unavailable here. '
                'List or read files with dir /s /b, Get-ChildItem -Recurse, or fs_list/fs_read; '
                'do not guess other commands. Programs outside this list need the user to switch to Full PC access.')
    return ''


def _config(root,script,timeout, *, allow_ui=False, extra_readonly=(), extra_env=None, scratch_dir=None, command_line=None):
    windows=Path(os.environ.get('SystemRoot',r'C:\Windows')).resolve()
    executable=windows/'System32'/'cmd.exe'
    extra=list(runtimes().values())
    try:
        from core_lock import protected_places
        # The isolated shell must not write V-Agent's own MCP files even when the workspace happens
        # to contain them (a source checkout used as a project).  File entries are exact paths;
        # whole folders (the installed program) are not denied to avoid starving the container.
        denied=[str(path) for path,is_folder in protected_places() if not is_folder and Path(path).exists()]
    except Exception:
        denied=[]
    env_dir=str(scratch_dir or root)
    environment={'SystemRoot':str(windows),'WINDIR':str(windows),'PATH':';'.join([str(windows/'System32'),*extra]),
                 'TEMP':env_dir,'TMP':env_dir,'USERPROFILE':env_dir,'LOCALAPPDATA':env_dir,
                 'PYTHONIOENCODING':'utf-8','PYTHONDONTWRITEBYTECODE':'1',
                 # No colours, unbuffered and UTF-8 output, no pip prompts (see shell_hygiene).
                 'NO_COLOR':'1','FORCE_COLOR':'0','PY_COLORS':'0','TERM':'dumb','PYTHONUNBUFFERED':'1',
                 'GIT_PAGER':'cat','GIT_TERMINAL_PROMPT':'0','GCM_INTERACTIVE':'never',
                 'PIP_NO_INPUT':'1','PIP_DISABLE_PIP_VERSION_CHECK':'1'}
    env=[f'{k}={v}' for k,v in environment.items()]
    if extra_env:
        override_keys = {str(k).upper() for k in extra_env}
        env=[item for item in env if item.split('=',1)[0].upper() not in override_keys]
        env.extend(f'{k}={v}' for k,v in extra_env.items())
    rw_paths=[str(root)]
    if scratch_dir is not None and str(scratch_dir) != str(root):
        rw_paths.append(str(scratch_dir))
    cmd_line=command_line or subprocess.list2cmdline([str(executable),'/d','/c',str(script)])
    config={'version':'0.8.0-alpha','containerId':'val-'+uuid.uuid4().hex,'containment':'processcontainer',
      'lifecycle':{'destroyOnExit':True,'preservePolicy':False},
      'process':{'commandLine':cmd_line,
                 'cwd':str(root),'env':env,'timeout':timeout*1000},
      'filesystem':{'readwritePaths':rw_paths,'readonlyPaths':[str(windows),*extra],'deniedPaths':denied},
      'network':{'defaultPolicy':'block','allowLocalNetwork':False,'allowedHosts':[],'blockedHosts':[],'enforcementMode':'capabilities'},
      'processContainer':{'leastPrivilege':True,'capabilities':[]},'fallback':{'allowDaclMutation':False}}
    if extra_readonly:config['filesystem']['readonlyPaths'].extend(str(path) for path in extra_readonly)
    # Chromium needs Win32k for --headless=new; only the trusted renderer enables this.  Its
    # filesystem grants are the MXC policy above (workspace read/write, no host network).
    if allow_ui:config['ui']={'disable':False}
    return config


def _powershell_script(command):
    """The same UTF-8/exit-code wrapper as Full-PC PowerShell, suitable for a temporary .ps1."""
    newline='\n'
    has_top_block = bool(re.search(
        r'(?im)^\s*(?:param\s*\(|\[CmdletBinding\b|(?:begin|process|end|clean|dynamicparam)\s*\{|using\s+(?:namespace|module|assembly)\b)',
        command or '',
    ))
    setup = ("$ProgressPreference = 'SilentlyContinue'; "
             "[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false); "
             "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
             "$OutputEncoding = [Console]::OutputEncoding; $ErrorActionPreference = 'Continue'; "
             "$PSDefaultParameterValues['Get-Content:Encoding'] = 'utf8'; "
             "$PSDefaultParameterValues['Out-File:Encoding'] = 'utf8'; "
             "$PSDefaultParameterValues['Set-Content:Encoding'] = 'utf8'; "
             "$PSDefaultParameterValues['Add-Content:Encoding'] = 'utf8'; "
             "$PSDefaultParameterValues['Select-String:Encoding'] = 'utf8'; "
             "$global:LASTEXITCODE = $null;" + newline +
             "[System.Threading.Thread]::CurrentThread.CurrentUICulture = 'en-US';" + newline +
             "$__va_err0 = $Error.Count;" + newline)
    if has_top_block:
        b64_cmd = base64.b64encode(command.encode('utf-8')).decode('ascii')
        return (setup +
                "try {" + newline +
                f"$__va_src = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64_cmd}'));" + newline +
                "& ([ScriptBlock]::Create($__va_src))" + newline +
                "if (-not $?) { if ($Error.Count -gt $__va_err0) { exit 1 }; if ($LASTEXITCODE) { exit $LASTEXITCODE }; exit 1 }" + newline +
                "} catch { [Console]::Error.WriteLine($_.ToString()); exit 1 }")
    return (setup +
            "try {" + newline + command + newline +
            "if (-not $?) { if ($Error.Count -gt $__va_err0) { exit 1 }; if ($LASTEXITCODE) { exit $LASTEXITCODE }; exit 1 }" + newline +
            "} catch { [Console]::Error.WriteLine($_.ToString()); exit 1 }")


def _launch(root,command,timeout, *, interpreter='cmd', allow_ui=False, extra_readonly=(), extra_env=None,
            cancel_event=None, stdin_text=None):
    root=Path(root).resolve()
    scratch=Path(tempfile.mkdtemp(prefix='val-mxc-env-')).resolve()
    name=None
    try:
        windows=Path(os.environ.get('SystemRoot',r'C:\Windows')).resolve()
        merged_env=dict(extra_env or {})
        command_line=None
        if interpreter=='cmd' and '\n' not in command.replace('\r\n','\n').replace('\r','\n').strip():
            # Single-line cmd matches Full-PC shell_run semantics (|| fallback, rmdir exit codes, %VAR%)
            # without dropping any temporary script file inside the workspace.
            cmd_exe=str(windows/'System32'/'cmd.exe')
            merged_env['STRATA_MCP_COMMAND']=command.replace('\r\n','\n').replace('\r','\n').strip()
            command_line=(f'"{cmd_exe}" /d /v:on /s /c ""%SystemRoot%\\System32\\chcp.com" 65001 <nul >nul 2>nul & '
                          f'"{cmd_exe}" /d /q /v:off /s /c "!STRATA_MCP_COMMAND!""')
            script_path=scratch/'run.cmd'
        else:
            suffix='.ps1' if interpreter=='powershell' else '.cmd'
            fd,name=tempfile.mkstemp(prefix='.val-isolated-',suffix=suffix,dir=scratch)
            script_path=Path(name)
            if interpreter=='powershell':
                with os.fdopen(fd,'w',encoding='utf-8-sig',newline='\r\n') as file:
                    file.write(_powershell_script(command).replace('\r\n','\n'))
            else:
                with os.fdopen(fd,'w',encoding='utf-8',newline='\r\n') as file:
                    # The same batch file as Full PC: loops typed as at the prompt (for %i) work, and the exit code is kept.
                    from shell_hygiene import batch_script
                    file.write(batch_script(command).replace('\r\n','\n'))
        # Windows PowerShell needs Win32k during initialization (MXC reports DLL_INIT_FAILED without it).
        # UI access is also what the isolated renderer uses; filesystem and network policy stay the same.
        config=_config(root,script_path,timeout,allow_ui=allow_ui or interpreter=='powershell',
                       extra_readonly=extra_readonly,extra_env=merged_env or None,
                       scratch_dir=scratch,command_line=command_line)
        if interpreter=='powershell':
            executable=windows/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe'
            config['process']['commandLine']=subprocess.list2cmdline([
                str(executable),'-NoLogo','-NoProfile','-NonInteractive','-OutputFormat','Text',
                '-ExecutionPolicy','Bypass','-File',str(script_path)])
        payload=base64.b64encode(json.dumps(config,ensure_ascii=False).encode('utf-8')).decode('ascii')
        stdin_file = None
        with tempfile.TemporaryFile() as stdout_file,tempfile.TemporaryFile() as stderr_file:
            if stdin_text is not None:
                import shell_hygiene
                stdin_file = tempfile.TemporaryFile()
                stdin_file.write(shell_hygiene.format_stdin(stdin_text, interpreter).encode('utf-8'))
                stdin_file.seek(0)
            t0=time.monotonic()
            proc=subprocess.Popen([str(_BINARY),'--config-base64',payload],
                                  stdin=(stdin_file if stdin_file is not None else subprocess.DEVNULL),
                                  stdout=stdout_file,stderr=stderr_file,creationflags=_NO_WINDOW)
            def abort():
                try:subprocess.run(['taskkill','/F','/T','/PID',str(proc.pid)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10,creationflags=_NO_WINDOW)
                except (OSError,subprocess.TimeoutExpired):proc.kill()
                try:proc.wait(timeout=10)
                except subprocess.TimeoutExpired:proc.kill()
            deadline=t0+timeout+5
            while proc.poll() is None:
                if cancel_event is not None and cancel_event.is_set():
                    abort()
                    raise RuntimeError('Command cancelled by user.')
                try:
                    proc.wait(timeout=max(0.01, min(0.25, deadline-time.monotonic())))
                except subprocess.TimeoutExpired:
                    if time.monotonic()>=deadline:
                        abort()
                        raise TimeoutError('Isolated command timed out.')
            elapsed=time.monotonic()-t0
            def read(stream):
                import shell_hygiene
                limit = 2 * 1024 * 1024
                stream.seek(0); data = stream.read(limit + 1)
                return shell_hygiene.decode(data[:limit]) + ('\n[Output truncated.]' if len(data) > limit else '')
            out,err=read(stdout_file),read(stderr_file)
            # The isolation runtime reports its own time limit as JSON ("script timed out after 5000ms"): said as the
            # same plain timeout Full PC gives, so the model knows to raise timeout or split the work.
            if proc.returncode != 0 and elapsed >= max(1.0, timeout - 1.0) and '"backend_error"' in err and 'timed out' in err:
                raise TimeoutError(f'Timed out ({timeout}s): the command was stopped. Pass a larger timeout (up to 300) or split the work.'
                                   +('\n[partial stdout]\n'+out if out.strip() else ''))
            if name:
                for variant in (name, name.replace('\\', '/'), Path(name).name):
                    out = out.replace(variant, '<console script>')
                    err = err.replace(variant, '<console script>')
            return proc.returncode,out,err
    finally:
        if stdin_file is not None:
            try:stdin_file.close()
            except OSError:pass
        if name:
            try:os.unlink(name)
            except FileNotFoundError:pass
        shutil.rmtree(scratch,ignore_errors=True)


def status():
    global _STATUS
    with _LOCK:
        if _STATUS is not None:return dict(_STATUS)
        try:
            if os.name!='nt':raise RuntimeError('Available only on Windows.')
            if hashlib.sha256(_BINARY.read_bytes()).hexdigest()!=_EXPECTED:raise RuntimeError('Missing or invalid Microsoft MXC runtime.')
            with tempfile.TemporaryDirectory(prefix='val-isolation-probe-') as folder:
                root=Path(folder);work=root/'work';outside=root/'outside';work.mkdir();outside.mkdir()
                secret=outside/'secret.txt';secret.write_text('VAL_PRIVATE_CANARY',encoding='utf-8')
                command=f'echo VAL_INSIDE>ok.txt\ntype "{secret}"\necho VAL_OUTSIDE>"{outside / "out.txt"}"\nexit /b 0'
                code,out,err=_launch(work,command,15)
                if code!=0 or not (work/'ok.txt').is_file() or 'VAL_PRIVATE_CANARY' in out or (outside/'out.txt').exists():
                    raise RuntimeError('The live filesystem isolation check failed.')
            _STATUS={'available':True,'backend':'mxc-processcontainer','network':'blocked','preview':True}
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError,TimeoutError) as error:
            _STATUS={'available':False,'backend':'mxc-processcontainer','reason':str(error)[:300],'preview':True}
        return dict(_STATUS)


_PYTHON_UNDER_PS = re.compile(r'(?:^|[;&|(\n{])\s*(?:python|python3)(?:\.exe)?(?=\s|$)', re.I | re.M)

def _python_under_powershell(command):
    """True when a PowerShell line invokes python as the program, not as text or an argument."""
    return bool(_PYTHON_UNDER_PS.search(command))

def run(root,command,shell='cmd',timeout=60,background=False,max_chars=None, *,
        allow_ui=False,extra_readonly=(),extra_env=None,cancel_event=None,stdin_text=None):
    if not isinstance(command,str) or not command.strip() or '\x00' in command or len(command)>30000:raise ValueError('Invalid command.')
    try:
        command.encode('utf-8')
    except UnicodeEncodeError:
        raise ValueError('Command contains invalid Unicode surrogate characters.') from None
    if background:raise ValueError('Background jobs are not supported in isolated mode.')
    if shell not in ('cmd','powershell'):raise ValueError('shell must be cmd or powershell.')
    import shell_hygiene
    if shell=='cmd' and shell_hygiene.oversized_cmd_line(command):
        raise ValueError(shell_hygiene.CMD_LINE_TOO_LONG)
    # Verified live: inside this process container a child interpreter launched from PowerShell exits 0
    # with its stdout lost, which makes a script look like it ran and printed nothing.
    if shell=='powershell' and _python_under_powershell(command):
        raise ValueError('In Sandbox mode, Python runs with shell="cmd", not PowerShell: PowerShell inside the isolated container loses external program output. Re-send this command with shell="cmd".')
    capability=status()
    if not capability['available']:raise RuntimeError('Isolated execution unavailable; command was not run. '+capability.get('reason',''))
    if hashlib.sha256(_BINARY.read_bytes()).hexdigest()!=_EXPECTED:raise RuntimeError('The isolated runtime changed; command was not run.')
    from access_policy import AccessPolicy
    AccessPolicy._check_links(Path(root))
    _scan(root)
    pre_existing = _snapshot_paths(root)
    import shell_hygiene
    effective_timeout=60 if timeout is None else int(timeout)
    try:
        code,out,err=_launch(root,command,max(5,min(effective_timeout,300)),interpreter=shell,
                             allow_ui=allow_ui,extra_readonly=extra_readonly,extra_env=extra_env,
                             cancel_event=cancel_event,stdin_text=stdin_text)
    except TimeoutError as error:
        _cleanup_links(root, existing_paths=pre_existing)
        raise TimeoutError(str(error)+shell_hygiene.failure_hint(command,'',timed_out=True,sandboxed=True)) from None
    except Exception:
        _cleanup_links(root, existing_paths=pre_existing)
        raise
    removed, failed = _cleanup_links(root, existing_paths=pre_existing)
    if removed or failed:
        detail = ('removed: ' + ', '.join(removed[:4])) if removed else ''
        if failed:
            detail += ('; ' if detail else '') + 'could not remove: ' + ', '.join(failed[:4])
        raise RuntimeError('The isolated command created symbolic links or hard links in the workspace, '
                           'which the Sandbox does not allow; ' + detail + '.')
    out,err=shell_hygiene.clean(out),shell_hygiene.clean(err)
    result=f'exit={code}\nshell={shell}\nisolation=Windows process container (preview); network blocked\n[stdout]\n'+(out.strip() or '(empty)')
    if err.strip():result+='\n[stderr]\n'+err.strip()
    def save(text):
        try:
            folder=Path(root)/'outputs';folder.mkdir(parents=True,exist_ok=True)
            path=folder/('shell-%s.txt'%uuid.uuid4().hex[:10]);path.write_text(text,encoding='utf-8')
            return 'outputs/'+path.name
        except OSError:return None
    if max_chars is None:
        try:
            from mcp_options import options
            max_chars=int(options('pc').get('max_result_chars') or 8000)
        except Exception:
            max_chars=8000
    result=shell_hygiene.fit_output(result,int(max_chars),save)+shell_hygiene.command_notes(command,shell)
    if code:raise RuntimeError(shell_hygiene.add_hint(result,_hint(code,err) or shell_hygiene.failure_hint(command,out+'\n'+err,sandboxed=True)))
    return result
