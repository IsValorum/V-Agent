"""Deeper static checks after the syntax check: mistakes that parse fine and still break at run time.

Never runs the checked code. Each check returns (errors, warnings) as short English lines for the model:
  * Python: pyflakes (undefined names, a local used before assignment, duplicate arguments, unused
    imports and variables) and imported modules that are neither the standard library, nor a file of
    the project, nor installed in the user's Python;
  * HTML: local files the page loads (scripts, styles, images, frames, pages it links to) that do not
    exist, duplicate ids, and scripts that look up an id the page does not have;
  * CSS: local url(...) files that do not exist;
  * JavaScript: relative imports / require() of files that do not exist.
"""
import ast
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path

MAX_LINES = 10
_SCHEME = re.compile(r'^[a-zA-Z][a-zA-Z0-9+.-]*:')
_JS_LINE = re.compile(r':(\d+)\s*$')
_NODE_SYNTAX = re.compile(r'(?m)^(?:SyntaxError|ReferenceError|TypeError|Error): .+$')
_LINE_PREFIX = re.compile(r'^line (\d+)\b')
_LOCAL_IGNORES = {'__all__', '__doc__', '__name__', '__file__', '__package__', '__spec__', '__loader__', '__cached__'}


def _checker_env():
    """Checker subprocesses do not need the worker's PC access key (or any inherited key)."""
    return {name: value for name, value in os.environ.items() if name != 'STRATA_PC_ACCESS_KEY'}


def _within(target, root):
    """True when target (after resolving links) is inside root; no restriction when root is None."""
    if root is None:
        return True
    try:
        Path(target).resolve().relative_to(root)
        return True
    except (OSError, ValueError):
        return False


def _confined_root(path, full_access=False, root=None):
    """The chat workspace or registered project that contains `path` (or its own folder when none is known).

    A page in a chat can reference relative files outside it; linked scripts are read and parsed,
    so those paths must stay inside the known workspace.  With Full-PC access the caller passes
    full_access and references outside the known roots are checked too.
    """
    if full_access:
        return None
    if root is not None:
        try:
            Path(path).resolve()
            return Path(root).resolve()
        except Exception:
            return Path(path).parent
    try:
        from runtime_paths import DATA_ROOT
        from projects import PROJECTS
        target = Path(path).resolve()
    except Exception:
        return Path(path).parent
    for folder in ('conversations', 'conversaciones'):
        workspaces = (Path(DATA_ROOT) / 'workspaces' / folder).resolve()
        try:
            relative = target.relative_to(workspaces)
            if relative.parts:
                return workspaces / relative.parts[0]
        except (OSError, ValueError):
            pass
    found = None
    try:
        projects = PROJECTS.snapshot(None).get('projects', [])
    except Exception:
        projects = []
    for project in projects:
        if not isinstance(project, dict):
            continue
        raw = str(project.get('path') or '').strip()
        if not raw:
            continue
        try:
            root = Path(raw).resolve()
        except OSError:
            continue
        if target == root or root in target.parents:
            if found is None or len(root.parts) > len(found.parts):
                found = root
    # A path outside every known workspace/project still gets a safe Sandbox boundary: its own
    # folder.  Returning None here would let such a page read references to arbitrary local files.
    return found or target.parent


def _snippet(text, line, column=None):
    """The failing source line (and a ^ caret when column is known), matching verify._snippet."""
    lines = text.splitlines()
    if not isinstance(line, int) or not 1 <= line <= len(lines):
        return ''
    code = lines[line - 1].replace('\t', ' ').rstrip()
    start = 0
    if len(code) > 160:
        start = max(0, min(len(code) - 160, (column or 1) - 80))
        code = ('…' if start else '') + code[start:start + 160] + ('…' if start + 160 < len(code) else '')
        start -= 1 if start else 0
    if not code.strip():
        return ''
    caret = ('\n    ' + ' ' * max(0, column - 1 - start) + '^') if isinstance(column, int) and column >= 1 else ''
    return '\n    ' + code + caret

# pyflakes message classes that are a guaranteed failure when the code runs (or does not compile).
_PY_ERRORS = {
    'UndefinedName', 'UndefinedLocal', 'UndefinedExport', 'DuplicateArgument', 'YieldOutsideFunction',
    'ReturnOutsideFunction', 'ContinueOutsideLoop', 'BreakOutsideLoop', 'DefaultExceptNotLast',
    'TwoStarredExpressions', 'TooManyExpressionsInStarredAssignment', 'ForwardAnnotationSyntaxError',
    'PercentFormatInvalidFormat', 'PercentFormatMixedPositionalAndNamed', 'PercentFormatExpectedMapping',
    'PercentFormatExpectedSequence', 'PercentFormatPositionalCountMismatch', 'PercentFormatMissingArgument',
    'StringDotFormatInvalidFormat', 'StringDotFormatMissingArgument', 'StringDotFormatMixingAutomatic',
}


def python(text, path, full_access=False, root=None):
    """pyflakes + missing modules. The text already compiled."""
    errors, warnings = [], []
    try:
        tree = ast.parse(text, filename=str(path))
    except (SyntaxError, ValueError):
        return errors, warnings
    try:
        from pyflakes import checker
        found = checker.Checker(tree, filename=str(path))
        for message in sorted(found.messages, key=lambda m: (m.lineno, getattr(m, 'col', 0))):
            line = 'line %d: %s' % (message.lineno, message.message % message.message_args)
            (errors if type(message).__name__ in _PY_ERRORS else warnings).append(line)
    except ImportError:
        warnings.append('Static analysis (pyflakes) is not available; only syntax was checked.')
    missing = missing_modules(tree, path, full_access=full_access, root=root)
    for name, line in missing:
        warnings.append('line %d: module %r is not in the standard library, not a file of the project and not '
                        'installed in the Python on this PC (pip install %s), so this import would fail.'
                        % (line, name, name))
    errors.extend(_missing_local_symbols(tree, path, full_access=full_access, root=root))
    return errors[:MAX_LINES], warnings[:MAX_LINES]


def _project_python(roots):
    for root in roots:
        for venv in ('.venv', 'venv'):
            for rel in (('Scripts', 'python.exe'), ('bin', 'python')):
                candidate = root / venv / rel[0] / rel[1]
                if candidate.is_file():
                    return str(candidate)
    return None


def _user_python():
    for name in ('python', 'python3', 'py'):
        exe = shutil.which(name)
        # The WindowsApps "python.exe" opens the Microsoft Store instead of running Python.
        if exe and 'windowsapps' not in exe.lower():
            return exe
    return None


def missing_modules(tree, path, full_access=False, root=None):
    """[(module, line)] of absolute imports that cannot be found. Empty when it cannot be decided."""
    wanted = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                wanted.setdefault(alias.name.split('.')[0], node.lineno)
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            wanted.setdefault(node.module.split('.')[0], node.lineno)
    stdlib = set(getattr(sys, 'stdlib_module_names', ())) | {'__future__'}
    folder = Path(path).resolve().parent if path else None
    roots = [folder, *list(folder.parents)[:3]] if folder else []
    confined = _confined_root(path, full_access, root) if path else None
    if confined is not None:
        roots = [root for root in roots if _within(root, confined)]

    def local(name):
        return any((root / (name + '.py')).is_file() or (root / name).is_dir() or (root / (name + '.pyd')).is_file()
                   for root in roots)
    candidates = {name: line for name, line in wanted.items() if name not in stdlib and not local(name)}
    if not candidates:
        return []
    exe = (_project_python(roots) if full_access else None) or _user_python()
    if exe and not full_access:
        # A project interpreter must not run in Sandbox even when PATH happens to point at it.
        try:
            exe_path = Path(exe).resolve()
            if (confined is not None and _within(exe_path, confined)) or any(_within(exe_path, root) for root in roots):
                exe = None
        except OSError:
            pass
    if not exe:
        return []
    probe = ('import importlib.util,sys\n'
             'for n in sys.argv[1:]:\n'
             '    try:\n'
             '        found=importlib.util.find_spec(n) is not None\n'
             '    except Exception:\n'
             '        found=True\n'
             '    if not found:print(n)')
    try:
        result = subprocess.run([exe, '-I', '-c', probe, *sorted(candidates)], capture_output=True, text=True,
                                encoding='utf-8', errors='replace', timeout=20,
                                env=_checker_env(),
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0:
        return []
    absent = {line.strip() for line in result.stdout.splitlines() if line.strip()}
    return sorted(((name, candidates[name]) for name in absent if name in candidates), key=lambda item: item[1])


def _resolve_local_module(folder, roots, level, module, stdlib):
    """Return (py_file, package_dir) for a local project import, or (None, None)."""
    parts = [p for p in (module or '').split('.') if p]
    if level > 0:
        base = folder
        for _ in range(level - 1):
            base = base.parent
        bases = [base] if base else []
    else:
        if not parts or parts[0] in stdlib or parts[0] == '__future__':
            return None, None
        bases = roots
    for root in bases:
        target_base = root.joinpath(*parts) if parts else root
        py_file = target_base.with_suffix('.py')
        if py_file.is_file():
            return py_file, None
        pkg_init = target_base / '__init__.py'
        if target_base.is_dir() and pkg_init.is_file():
            return pkg_init, target_base
    return None, None


def _collect_targets(target, bound):
    if isinstance(target, ast.Name):
        bound.add(target.id)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            _collect_targets(elt, bound)


def _walk_module_scope(stmts, bound):
    """Collect statically bound top-level names; return False if exports look dynamic."""
    for stmt in stmts:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if stmt.name == '__getattr__':
                return False
            bound.add(stmt.name)
        elif isinstance(stmt, ast.Assign):
            for tgt in stmt.targets:
                _collect_targets(tgt, bound)
        elif isinstance(stmt, ast.AnnAssign):
            _collect_targets(stmt.target, bound)
        elif isinstance(stmt, ast.AugAssign):
            _collect_targets(stmt.target, bound)
        elif isinstance(stmt, ast.Import):
            for alias in stmt.names:
                bound.add(alias.asname or alias.name.split('.')[0])
        elif isinstance(stmt, ast.ImportFrom):
            for alias in stmt.names:
                if alias.name == '*':
                    return False
                bound.add(alias.asname or alias.name)
        elif isinstance(stmt, ast.If):
            if not _walk_module_scope(stmt.body, bound) or not _walk_module_scope(stmt.orelse, bound):
                return False
        elif isinstance(stmt, ast.Try):
            for branch in (stmt.body, stmt.orelse, stmt.finalbody):
                if not _walk_module_scope(branch, bound):
                    return False
            for handler in stmt.handlers:
                if handler.name:
                    bound.add(handler.name)
                if not _walk_module_scope(handler.body, bound):
                    return False
        elif isinstance(stmt, ast.With):
            for item in stmt.items:
                if item.optional_vars is not None:
                    _collect_targets(item.optional_vars, bound)
            if not _walk_module_scope(stmt.body, bound):
                return False
        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            _collect_targets(stmt.target, bound)
            if not _walk_module_scope(stmt.body, bound) or not _walk_module_scope(stmt.orelse, bound):
                return False
        elif hasattr(ast, 'TypeAlias') and isinstance(stmt, ast.TypeAlias):
            bound.add(stmt.name.id)
        elif hasattr(ast, 'Match') and isinstance(stmt, ast.Match):
            for case in stmt.cases:
                if not _walk_module_scope(case.body, bound):
                    return False
        for node in ast.walk(stmt):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ('globals', 'exec', 'eval', 'setattr'):
                return False
    return True


def _missing_local_symbols(tree, path, full_access=False, root=None):
    """Check `from <local_module> import <name>` against statically defined symbols in that local file."""
    if not path:
        return []
    folder = Path(path).resolve().parent
    roots = [folder, *list(folder.parents)[:3]]
    confined = _confined_root(path, full_access, root)
    if confined is not None:
        roots = [root for root in roots if _within(root, confined)]
    stdlib = set(getattr(sys, 'stdlib_module_names', ())) | {'__future__'}
    cache = {}
    errors = []
    for node in sorted((n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)), key=lambda n: n.lineno):
        if any(alias.name == '*' for alias in node.names):
            continue
        if node.level > 0 and not node.module:
            base = folder
            for _ in range(node.level - 1):
                base = base.parent
            if not _within(base, confined):
                continue
            for alias in node.names:
                sub_ok = (base / (alias.name + '.py')).is_file() or (base / alias.name).is_dir()
                if sub_ok:
                    continue
                init_py = base / '__init__.py'
                if not init_py.is_file() or not _within(init_py, confined):
                    continue
                info = cache.get(init_py)
                if info is None:
                    info = _parse_module_exports(init_py)
                    cache[init_py] = info
                if info is not None and alias.name not in info and alias.name not in _LOCAL_IGNORES:
                    errors.append(_format_missing_import(node.lineno, alias.name, init_py, folder, info))
            continue
        target_py, pkg_dir = _resolve_local_module(folder, roots, node.level, node.module, stdlib)
        if target_py is None or not _within(target_py, confined) or target_py.resolve() == Path(path).resolve():
            continue
        info = cache.get(target_py)
        if info is None and target_py not in cache:
            info = _parse_module_exports(target_py)
            cache[target_py] = info
        if info is None:
            continue
        for alias in node.names:
            name = alias.name
            if name in _LOCAL_IGNORES or name in info:
                continue
            if pkg_dir is not None and any((pkg_dir / (name + ext)).is_file() for ext in ('.py', '.pyd', '.so')) or (pkg_dir is not None and (pkg_dir / name).is_dir()):
                continue
            errors.append(_format_missing_import(node.lineno, name, target_py, folder, info))
    return errors[:MAX_LINES]


def _parse_module_exports(py_file):
    try:
        src = py_file.read_text(encoding='utf-8', errors='replace')
        mod_tree = ast.parse(src, filename=str(py_file))
    except (OSError, SyntaxError, ValueError):
        return None
    bound = set()
    if not _walk_module_scope(mod_tree.body, bound):
        return None
    return bound


def _format_missing_import(lineno, name, target_py, folder, available):
    try:
        rel = os.path.relpath(target_py, folder)
    except ValueError:
        rel = target_py.name
    public = sorted(sym for sym in available if not sym.startswith('_'))
    sample = public[:6] if public else sorted(available)[:6]
    hint = '; available: %s' % ', '.join(sample) if sample else ''
    return "line %d: cannot import name %r from '%s' (not defined there%s)" % (lineno, name, rel, hint)


def _local_target(value, base):
    """The file a relative URL points to, or None when it is not a local relative file."""
    value = (value or '').strip()
    if (not value or value.startswith(('#', '//', '/', '{', '$', '<', '%')) or '{{' in value or '${' in value
            or _SCHEME.match(value)):
        return None
    value = urllib.parse.unquote(value.split('#', 1)[0].split('?', 1)[0])
    if not value or value.endswith('/'):
        return None
    return (base / value)


class _Page(HTMLParser):
    LOADS = {('script', 'src'), ('img', 'src'), ('source', 'src'), ('video', 'src'), ('video', 'poster'),
             ('audio', 'src'), ('iframe', 'src'), ('embed', 'src'), ('object', 'data'), ('input', 'src'), ('track', 'src')}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.refs, self.ids, self.script_types = [], [], {}

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        line = self.getpos()[0]
        if values.get('id'):
            self.ids.append((values['id'], line))
        for name, value in attrs:
            if (tag, name) in self.LOADS:
                self.refs.append((tag, name, value, line))
                if tag == 'script' and name == 'src':
                    self.script_types[(value, line)] = (values.get('type') or '').strip().lower()
        if tag == 'link' and values.get('href'):
            rel = (values.get('rel') or '').lower()
            if any(word in rel for word in ('stylesheet', 'icon', 'preload', 'modulepreload', 'manifest')):
                self.refs.append((tag, 'href', values['href'], line))
        if tag == 'a' and values.get('href'):
            target = values['href'].split('#', 1)[0].split('?', 1)[0].lower()
            if target.endswith(('.html', '.htm', '.css', '.js', '.pdf', '.json', '.txt', '.csv', '.png', '.jpg', '.svg')):
                self.refs.append((tag, 'href', values['href'], line))


def _id_lookups(code):
    return set(re.findall(r'getElementById\(\s*[\'"]([^\'"]+)[\'"]\s*\)', code)) | \
        set(re.findall(r'querySelector(?:All)?\(\s*[\'"]#([A-Za-z_][\w-]*)[\'"]\s*\)', code))


def _check_linked_js(script_text, target, is_module, full_access=False, root=None):
    """Run static syntax + import checks on a local <script src> file; return [(line_num, message)]."""
    js_errors, _ = javascript(script_text, str(target), full_access=full_access, root=root)
    out = []
    node = shutil.which('node')
    if node:
        cmd = [node, '--input-type=module', '--check', '-'] if (is_module or target.suffix.lower() == '.mjs') else [node, '--check', str(target)]
        stdin_text = script_text if '--input-type=module' in cmd else None
        try:
            res = subprocess.run(cmd, input=stdin_text, capture_output=True, text=True, encoding='utf-8',
                                 errors='replace', timeout=10, env=_checker_env(),
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            if res.returncode != 0:
                raw = (res.stderr or '').splitlines()
                lines = [ln for ln in raw if ln.strip()]
                line_match = _JS_LINE.search(lines[0].strip()) if lines else None
                line_num = int(line_match.group(1)) if line_match else 1
                caret = next((ln for ln in raw[1:5] if ln.strip() == '^' or re.fullmatch(r'\s*\^+\s*', ln)), None)
                column = caret.index('^') + 1 if caret else None
                syntax_match = _NODE_SYNTAX.search(res.stderr or '')
                msg_part = syntax_match.group(0) if syntax_match else (lines[-1].strip() if lines else 'SyntaxError')
                col_part = ', column %d' % column if column else ''
                out.append((line_num, 'line %d%s: %s%s' % (line_num, col_part, msg_part, _snippet(script_text, line_num, column))))
        except (OSError, subprocess.TimeoutExpired):
            pass
    for err in js_errors:
        m = _LINE_PREFIX.match(err)
        out.append((int(m.group(1)) if m else 1, err))
    return out


def html(text, path, scripts, full_access=False, root=None):
    """Missing local files, broken linked JS files, duplicate ids and id lookups with no element."""
    errors, warnings = [], []
    page = _Page()
    try:
        page.feed(text)
        page.close()
    except Exception:
        return errors, warnings
    base = Path(path).resolve().parent if path and Path(path).resolve().parent.is_dir() else None
    confined = _confined_root(path, full_access, root) if path else None
    code = '\n'.join(scripts)
    checked_scripts = set()
    if base is not None:
        for tag, attribute, value, line in page.refs:
            target = _local_target(value, base)
            if target is None or not _within(target, confined):
                continue
            if not target.exists():
                message = ('line %d: <%s %s="%s"> points to a file that does not exist (%s next to the page)%s'
                           % (line, tag, attribute, value, os.path.relpath(target, base), _snippet(text, line)))
                (errors if tag in ('script', 'link', 'iframe') else warnings).append(message)
            elif tag == 'script' and target.suffix.lower() in ('.js', '.mjs', '.cjs') and target.stat().st_size <= 512 * 1024:
                try:
                    ext_text = target.read_text(encoding='utf-8', errors='replace')
                except OSError:
                    continue
                code += '\n' + ext_text
                is_module = page.script_types.get((value, line)) == 'module'
                key = (str(target.resolve()), is_module)
                if key not in checked_scripts:
                    checked_scripts.add(key)
                    script_path = (str(target.resolve()) if (path and Path(path).is_absolute())
                                   else Path(os.path.normpath(str(Path(path).parent / value))).as_posix() if path else value)
                    for js_line, js_detail in _check_linked_js(ext_text, target, is_module, full_access=full_access, root=root):
                        read_start, read_end = max(1, js_line - 6), js_line + 12
                        errors.append(
                            'line %d: linked script "%s" failed (%s): %s\n'
                            'Inspect context only with fs_read(path=%r, line=%d, end_line=%d) if needed, '
                            'then edit only the failing lines with fs_edit(path=%r, ...) (never rewrite the whole file).'
                            % (line, value, script_path, js_detail, script_path, read_start, read_end, script_path)
                        )
    seen = {}
    for ident, line in page.ids:
        if ident in seen:
            warnings.append('line %d: id "%s" is used again (first at line %d); getElementById returns only the first%s'
                            % (line, ident, seen[ident], _snippet(text, line)))
        else:
            seen[ident] = line
    for ident in sorted(_id_lookups(code) - set(seen)):
        # Elements the script creates itself (id set in code or in an HTML string) are fine.
        made = re.search(r'''(?:\.id\s*=\s*|id\s*[:=]\s*|setAttribute\(\s*['"]id['"]\s*,\s*)['"`]%s['"`]|id=\\?['"]%s\\?['"]'''
                         % (re.escape(ident), re.escape(ident)), code)
        if not made:
            warnings.append('script looks up id "%s" but the page has no element with that id '
                            '(it would get null and crash if accessed; add id="%s" in HTML or check with pc__web_render)'
                            % (ident, ident))
    return errors[:MAX_LINES], warnings[:MAX_LINES]


def css(text, path, full_access=False, root=None):
    warnings = []
    base = Path(path).resolve().parent if path and Path(path).resolve().parent.is_dir() else None
    confined = _confined_root(path, full_access, root) if path else None
    if base is None:
        return [], []
    for match in re.finditer(r'url\(\s*([\'"]?)([^\'")]+)\1\s*\)', text):
        target = _local_target(match.group(2), base)
        if target is not None and _within(target, confined) and not target.exists():
            line = text.count('\n', 0, match.start()) + 1
            warnings.append('line %d: url(%s) points to a file that does not exist' % (line, match.group(2)))
    return [], warnings[:MAX_LINES]


_IMPORT = re.compile(r'''(?:\bimport\s*(?:[\w*{}\s,$]+\s*from\s*)?|\bexport\s+[\w*{}\s,$]+\s*from\s*|\bimport\s*\(\s*)['"](\.{1,2}/[^'"\s]+)['"]''')
_REQUIRE = re.compile(r'''\brequire\(\s*['"](\.{1,2}/[^'"\s]+)['"]\s*\)''')


def javascript(text, path, full_access=False, root=None):
    """Relative imports that point nowhere. ES modules need the exact file name; require() tries the usual ones."""
    errors, warnings = [], []
    base = Path(path).resolve().parent if path and Path(path).resolve().parent.is_dir() else None
    confined = _confined_root(path, full_access, root) if path else None
    if base is None:
        return errors, warnings
    for match in _IMPORT.finditer(text):
        target = base / match.group(1)
        if not _within(target, confined):
            continue
        if not target.is_file():
            line = text.count('\n', 0, match.start()) + 1
            errors.append('line %d: imports "%s", which does not exist as a file (ES modules need the exact file name, '
                          'including .js)%s' % (line, match.group(1), _snippet(text, line)))
    for match in _REQUIRE.finditer(text):
        target = base / match.group(1)
        if not _within(target, confined):
            continue
        options = [target, Path(str(target) + '.js'), Path(str(target) + '.json'), Path(str(target) + '.cjs'),
                   target / 'index.js']
        if not any(option.is_file() for option in options):
            line = text.count('\n', 0, match.start()) + 1
            errors.append('line %d: require("%s") finds no file%s' % (line, match.group(1), _snippet(text, line)))
    return errors[:MAX_LINES], warnings[:MAX_LINES]
