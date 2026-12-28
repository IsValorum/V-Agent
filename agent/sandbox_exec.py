"""Fail-closed Windows command execution using the bundled Microsoft MXC preview."""
import base64
import hashlib
import json
import os
import re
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


def _cleanup_links(root):
    """Remove links/hardlinks a command just created; return (removed, failures).

    The isolated runner requires a link-free workspace before starting (see _scan).  A command can
    still create one; leaving it there would let the host file tools follow it later, so the link
    entries themselves are removed (their targets are never touched) and the command is reported as
    failed by run().
    """
    from access_policy import unsafe_tree_entries
    try:
        unsafe = unsafe_tree_entries(root)
    except (OSError, ValueError) as error:
        return [], ['could not inspect the workspace: ' + str(error)[:200]]
    removed, failures = [], []
    for path, reason in unsafe:
        try:
            if reason == 'link':
                try:
                    os.unlink(path)
                except OSError:
                    os.rmdir(path)
            else:
                os.unlink(path)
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
    if code==3221225794 or 'no se reconoce' in text or 'not recognized' in text or 'acceso denegado' in text or 'access is denied' in text:
        tools=', '.join(runtimes()) or 'none'
        return ('\n[hint] Isolated mode runs CMD built-ins (echo, type, set, cd, mkdir, copy) plus: '+tools+
                ' with shell="cmd" (use shell="cmd" for python/python3: this container loses external program output under PowerShell). '
                'where, node, git and the drive root are unavailable here. '
                'List or read files with fs_list/fs_read; '
                'do not guess other commands. Programs outside this list need the user to switch to Full PC access.')
    return ''


def _config(root,script,timeout, *, allow_ui=False, extra_readonly=(), extra_env=None):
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
    environment={'SystemRoot':str(windows),'WINDIR':str(windows),'PATH':';'.join([str(windows/'System32'),*extra]),
                 'TEMP':str(root),'TMP':str(root),'USERPROFILE':str(root),'LOCALAPPDATA':str(root),
                 'PYTHONIOENCODING':'utf-8','PYTHONDONTWRITEBYTECODE':'1',
                 # No colours, unbuffered and UTF-8 output, no pip prompts (see shell_hygiene).
                 'NO_COLOR':'1','FORCE_COLOR':'0','PY_COLORS':'0','TERM':'dumb','PYTHONUNBUFFERED':'1',
                 'PIP_NO_INPUT':'1','PIP_DISABLE_PIP_VERSION_CHECK':'1'}
    env=[f'{k}={v}' for k,v in environment.items()]
    if extra_env:
        env=[item for item in env if item.split('=',1)[0] not in extra_env]
        env.extend(f'{k}={v}' for k,v in extra_env.items())
    config={'version':'0.8.0-alpha','containerId':'val-'+uuid.uuid4().hex,'containment':'processcontainer',
      'lifecycle':{'destroyOnExit':True,'preservePolicy':False},
      'process':{'commandLine':subprocess.list2cmdline([str(executable),'/d','/c',script.name]),
                 'cwd':str(root),'env':env,'timeout':timeout*1000},
      'filesystem':{'readwritePaths':[str(root)],'readonlyPaths':[str(windows),*extra],'deniedPaths':denied},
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
    return ("$ProgressPreference = 'SilentlyContinue'; "
            "[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false); "
            "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
            "$OutputEncoding = [Console]::OutputEncoding; $ErrorActionPreference = 'Continue'; "
            "$global:LASTEXITCODE = $null;" + newline +
            "[System.Threading.Thread]::CurrentThread.CurrentUICulture = 'en-US';" + newline +
            "try {" + newline + command + newline +
            "if (-not $?) { if ($LASTEXITCODE) { exit $LASTEXITCODE }; exit 1 }" + newline +
            "} catch { [Console]::Error.WriteLine($_.ToString()); exit 1 }")


def _launch(root,command,timeout, *, interpreter='cmd', allow_ui=False, extra_readonly=(), extra_env=None,
            cancel_event=None):
    root=Path(root).resolve()
    suffix='.ps1' if interpreter=='powershell' else '.cmd'
    fd,name=tempfile.mkstemp(prefix='.val-isolated-',suffix=suffix,dir=root)
    try:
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
        config=_config(root,Path(name),timeout,allow_ui=allow_ui or interpreter=='powershell',extra_readonly=extra_readonly,extra_env=extra_env)
        if interpreter=='powershell':
            windows=Path(os.environ.get('SystemRoot',r'C:\Windows')).resolve()
            executable=windows/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe'
            config['process']['commandLine']=subprocess.list2cmdline([
                str(executable),'-NoLogo','-NoProfile','-NonInteractive','-OutputFormat','Text',
                '-ExecutionPolicy','Bypass','-File',name])
        payload=base64.b64encode(json.dumps(config,ensure_ascii=False).encode('utf-8')).decode('ascii')
        with tempfile.TemporaryFile() as stdout_file,tempfile.TemporaryFile() as stderr_file:
            proc=subprocess.Popen([str(_BINARY),'--config-base64',payload],stdin=subprocess.DEVNULL,
                                  stdout=stdout_file,stderr=stderr_file,creationflags=_NO_WINDOW)
            def abort():
                try:subprocess.run(['taskkill','/F','/T','/PID',str(proc.pid)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10,creationflags=_NO_WINDOW)
                except (OSError,subprocess.TimeoutExpired):proc.kill()
                try:proc.wait(timeout=10)
                except subprocess.TimeoutExpired:proc.kill()
            deadline=time.monotonic()+timeout+5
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
            def read(stream):
                import shell_hygiene
                limit = 2 * 1024 * 1024
                stream.seek(0); data = stream.read(limit + 1)
                return shell_hygiene.decode(data[:limit]) + ('\n[Output truncated.]' if len(data) > limit else '')
            out,err=read(stdout_file),read(stderr_file)
            # The isolation runtime reports its own time limit as JSON ("script timed out after 5000ms"): said as the
            # same plain timeout Full PC gives, so the model knows to raise timeout or split the work.
            if '"backend_error"' in err and 'timed out' in err:
                raise TimeoutError(f'Timed out ({timeout}s): the command was stopped. Pass a larger timeout (up to 300) or split the work.'
                                   +('\n[partial stdout]\n'+out if out.strip() else ''))
            return proc.returncode,out,err
    finally:
        try:os.unlink(name)
        except FileNotFoundError:pass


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
        allow_ui=False,extra_readonly=(),extra_env=None,cancel_event=None):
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
    import shell_hygiene
    effective_timeout=60 if timeout is None else int(timeout)
    try:
        code,out,err=_launch(root,command,max(5,min(effective_timeout,300)),interpreter=shell,
                             allow_ui=allow_ui,extra_readonly=extra_readonly,extra_env=extra_env,
                             cancel_event=cancel_event)
    except TimeoutError as error:
        _cleanup_links(root)
        raise TimeoutError(str(error)+shell_hygiene.failure_hint(command,'',timed_out=True,sandboxed=True)) from None
    except Exception:
        _cleanup_links(root)
        raise
    removed, failed = _cleanup_links(root)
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
