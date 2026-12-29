"""Project-aware checks. Discovery never executes project code or installs tools."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

_VENV_TOOLS = {'ruff', 'pytest', 'mypy', 'pyright', 'flake8', 'black', 'isort', 'python'}


def _resolve_executable(cmd0, root=None):
    """Resolve an executable from project-local venv/node_modules, PATH, or (for standalone ruff) sys.executable."""
    root_path = Path(root) if root else None
    if not os.path.isabs(cmd0) and ('/' in cmd0 or '\\' in cmd0):
        candidate = str(root_path / cmd0) if root_path else cmd0
        return shutil.which(candidate)
    if root_path and root_path.is_dir():
        if cmd0.lower() in _VENV_TOOLS:
            for venv in ('.venv', 'venv'):
                for sub in ('Scripts', 'bin'):
                    folder = root_path / venv / sub
                    if folder.is_dir():
                        found = shutil.which(cmd0, path=str(folder))
                        if found:
                            return found
        node_bin = root_path / 'node_modules' / '.bin'
        if node_bin.is_dir():
            found = shutil.which(cmd0, path=str(node_bin))
            if found:
                return found
    found = shutil.which(cmd0)
    if found:
        return found
    if cmd0.lower() == 'ruff':
        exe_dir = Path(sys.executable).resolve().parent
        if exe_dir.is_dir():
            return shutil.which(cmd0, path=str(exe_dir))
    return None


def plans(path,root_limit=None):
    path=Path(path).absolute();root=path if path.is_dir() else path.parent;checks=[]
    markers=('package.json','pyproject.toml','Cargo.toml','go.mod','pom.xml','CMakeLists.txt','Makefile','build.gradle','.strata/checks.json')
    if path.is_file() or not any((root/name).is_file() for name in markers):
        max_up=6 if path.is_file() else 3
        home=Path.home().absolute()
        for candidate in (root,*list(root.parents)[:max_up]):
            if root_limit and not candidate.is_relative_to(Path(root_limit).absolute()):break
            if not root_limit and root.is_dir() and candidate!=root and not candidate.is_relative_to(home):break
            if any((candidate/name).is_file() for name in markers):root=candidate;break
    if root_limit:
        from access_policy import AccessPolicy
        for name in ('package.json','tsconfig.json','pyproject.toml','pytest.ini','Cargo.toml','go.mod','pom.xml','CMakeLists.txt','Makefile','.strata/checks.json'):
            AccessPolicy._check_links(root/name)
    def add(key,argv,kind='project',tag=None):
        argv=list(argv)
        if not os.path.isabs(argv[0]) and ('/' in argv[0] or '\\' in argv[0]):argv[0]=str(root/argv[0])
        executable=_resolve_executable(argv[0],root)
        check_id=key
        existing={c['id'] for c in checks}
        if kind!='custom' and check_id in existing:
            base=f'{key}-{tag}' if tag else key
            check_id=base
            n=2
            while check_id in existing:
                check_id=f'{base}-{n}';n+=1
        checks.append({'id':check_id,'command':argv,'available':bool(executable),'kind':kind})
    if path.is_file():
        commands={'.php':['php','-l'],'.rb':['ruby','-c'],'.sh':['bash','-n'],'.ps1':[],
                  '.c':['clang','-fsyntax-only'],'.cpp':['clang++','-fsyntax-only'],'.cc':['clang++','-fsyntax-only']}
        if path.suffix in commands and commands[path.suffix]:add('syntax',commands[path.suffix]+[os.path.relpath(path,root)],'syntax')
    if (root/'package.json').is_file():
        try:
            package=json.loads((root/'package.json').read_text(encoding='utf-8-sig'))
            scripts=package.get('scripts') if isinstance(package,dict) else None
            if isinstance(scripts,dict):
                for name in ('lint','typecheck','check','test','build'):
                    if name in scripts:add(name,['npm','run',name],tag='node')
        except (ValueError,OSError):pass
        if (root/'tsconfig.json').is_file() and not any(c['id']=='typecheck' for c in checks):
            exe=root/'node_modules/typescript/bin/tsc'
            if exe.is_file():add('typecheck',['node',str(exe),'--noEmit','--pretty','false'],tag='ts')
    if (root/'Cargo.toml').is_file():
        add('check',['cargo','check','--offline'],tag='cargo');add('test',['cargo','test','--offline'],tag='cargo')
    if (root/'go.mod').is_file():
        add('check',['go','vet','./...'],tag='go');add('test',['go','test','./...'],tag='go')
    if any(root.glob('*.csproj')) or any(root.glob('*.sln')):add('build',['dotnet','build','--no-restore','--nologo'],tag='dotnet')
    if (root/'pom.xml').is_file():add('test',['mvn','--offline','test'],tag='maven')
    if (root/'CMakeLists.txt').is_file() and (root/'build/CMakeCache.txt').is_file():add('build',['cmake','--build','build','--parallel','2'],tag='cmake')
    if (root/'Makefile').is_file():add('build-plan',['make','-n'],'dry-run',tag='make')
    if (root/'pyproject.toml').is_file() or (root/'pytest.ini').is_file():
        add('lint',['ruff','check','.'],tag='python');add('test',['pytest','-q'],tag='python')
    custom=root/'.strata/checks.json'
    if custom.is_file():
        if custom.stat().st_size>32768:raise ValueError('Project check configuration exceeds 32 KB.')
        data=json.loads(custom.read_text(encoding='utf-8-sig'))
        if not isinstance(data,dict) or not isinstance(data.get('checks'),list):raise ValueError('Project configuration requires a checks array.')
        if len(data['checks'])>24:raise ValueError('At most 24 project checks are supported.')
        for item in data['checks']:
            if not isinstance(item,dict):raise ValueError('Each check must be an object with id and command.')
            key=item.get('id');argv=item.get('command')
            if not isinstance(key,str) or not re.fullmatch(r'[a-zA-Z0-9_.-]{1,48}',key):raise ValueError('Invalid check ID.')
            if not isinstance(argv,list) or not 1<=len(argv)<=64 or not all(isinstance(x,str) and x and '\0' not in x for x in argv):raise ValueError('Checks require a command argument array.')
            checks=[c for c in checks if c['id']!=key];add(key,argv,'custom')
    return root,checks


def inspect(path,run=False,check=None,full_access=False,timeout=60,root_limit=None):
    root,checks=plans(path,root_limit)
    result={'root':str(root),'checks':checks,'executed':False,'coverage':'Syntax, configured static checks and project tests are separate; none guarantees semantic or visual correctness.'}
    if not run:
        ready=[c['id'] for c in checks if c['available']]
        if checks:
            if full_access and ready:
                result['hint']=f"To run a check, call code_check(path={str(root)!r}, check='<id>', run=true). Available IDs: {', '.join(ready)}."
            elif not full_access:
                result['hint']='Project check commands require Full-PC access. You can still check individual files with code_check(path="<file>").'
            else:
                result['hint']='Checks were found, but none of their CLI tools is installed or available in the project environment.'
        return result
    if not full_access:raise PermissionError('Project commands require Full-PC access. Syntax checks remain available without it.')
    plan=next((c for c in checks if c['id']==check),None)
    if not plan:
        listed=', '.join(c['id'] for c in checks)
        if listed:raise ValueError(f'Unknown check ID {check!r}. Listed check IDs here: {listed}. To check single-file syntax, omit check and run.')
        raise ValueError(f'No project check {check!r} is configured here. To check syntax of a file, call code_check(path) without check or run.')
    executable=_resolve_executable(plan['command'][0],root)
    if not plan['available'] or not executable:
        ready=', '.join(c['id'] for c in checks if c['available'])
        extra=f' Available checks here: {ready}.' if ready else ''
        raise ValueError('Required tool is not installed: '+plan['command'][0]+'.'+extra)
    exec_cmd=[executable,*plan['command'][1:]]
    seconds=max(1,min(120,int(timeout)));started=time.perf_counter()
    with tempfile.TemporaryDirectory(prefix='strata-diagnostic-') as folder:
        out=Path(folder)/'stdout';err=Path(folder)/'stderr'
        with out.open('wb') as stdout,err.open('wb') as stderr:
            child_env={k:v for k,v in os.environ.items() if k!='STRATA_PC_ACCESS_KEY'}
            child_env.update({'NO_COLOR':'1','CI':'1','GOTOOLCHAIN':'local','GOPROXY':'off'})
            process=subprocess.Popen(exec_cmd,cwd=root,stdout=stdout,stderr=stderr,stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),env=child_env)
            try:code=process.wait(timeout=seconds)
            except subprocess.TimeoutExpired:
                if os.name=='nt':subprocess.run(['taskkill','/F','/T','/PID',str(process.pid)],capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW,timeout=15)
                else:
                    import psutil
                    for child in psutil.Process(process.pid).children(recursive=True):child.kill()
                    process.kill()
                process.wait(timeout=10);code=None
        def read(file):
            import shell_hygiene
            with file.open('rb') as stream:
                return shell_hygiene.clean(shell_hygiene.decode(stream.read(16000)))
        result.update(executed=True,check=check,exit_code=code,ok=code==0,timed_out=code is None,
            stdout=read(out),stderr=read(err),truncated=out.stat().st_size>16000 or err.stat().st_size>16000,
            elapsed_ms=round((time.perf_counter()-started)*1000))
    return result
