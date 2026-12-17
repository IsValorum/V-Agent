"""Syntax checks only. Browser execution reports runtime errors separately."""
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import syntax_fallback

JAVASCRIPT_TYPES = {'', 'module', 'text/javascript', 'application/javascript',
                    'text/ecmascript', 'application/ecmascript', 'text/jscript', 'text/livescript'}


def _checker_env(extra=None):
    """Syntax checkers must not inherit the MCP worker's PC access key."""
    env = {name: value for name, value in os.environ.items() if name != 'STRATA_PC_ACCESS_KEY'}
    if extra:
        env.update(extra)
    return env


class _Scripts(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.blocks = []
        # The page line each script starts on: its errors are reported with the page's own line numbers.
        self.lines = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag == 'script':
            self.current = (dict(attrs), [])
            self.lines.append(self.getpos()[0])

    def handle_data(self, data):
        if self.current is not None:
            self.current[1].append(data)

    def handle_endtag(self, tag):
        if tag == 'script' and self.current is not None:
            attrs, parts = self.current
            self.blocks.append((attrs, ''.join(parts)))
            self.current = None


def scripts(html):
    return _parse_scripts(html).blocks


def _parse_scripts(html):
    parser = _Scripts()
    parser.feed(html)
    parser.close()
    return parser


def _snippet(texto, line, column=None):
    """The line an error is on, and a caret under the column when it is known: a model fixes what it can see
    far more reliably than "line 4" alone."""
    lines = texto.splitlines()
    if not isinstance(line, int) or not 1 <= line <= len(lines):
        return ''
    code = lines[line - 1].replace('\t', ' ').rstrip()
    start = 0
    if len(code) > 160:
        # A long (minified) line: the part around the column.
        start = max(0, min(len(code) - 160, (column or 1) - 80))
        code = ('…' if start else '') + code[start:start + 160] + ('…' if start + 160 < len(code) else '')
        start -= 1 if start else 0
    if not code.strip():
        return ''
    caret = ('\n    ' + ' ' * max(0, column - 1 - start) + '^') if isinstance(column, int) and column >= 1 else ''
    return '\n    ' + code + caret


_PLACE = re.compile(r'^line (\d+)(?:, column (\d+))?: ')


def _placed(error, texto, offset=0):
    """`line N[, column C]: …` with the code under it; offset turns a script's lines into the page's."""
    match = _PLACE.match(error or '')
    if not match:
        return error
    line, column = int(match[1]), int(match[2]) if match[2] else None
    head = 'line %d%s: ' % (line + offset, ', column %d' % column if column else '')
    return head + error[match.end():] + _snippet(texto, line, column)


def _es_modulo(cuerpo):
    return bool(re.search(r'^\s*(?:import|export)\b|\bimport\s*\.', cuerpo, re.M))


def _sintaxis_navegador(cuerpo, module, mantener=False):
    """Sin Node.js (lo normal en un PC de usuario) se compila en el navegador sin cabeza incluido.
    Devuelve (comprobado, error)."""
    try:
        import render_check
    except Exception as error:
        return False, 'Syntax checker unavailable: %s' % str(error)[:120]
    resultado = render_check.sintaxis_js(cuerpo, module=module, mantener=mantener)
    if resultado.get('comprobado'):
        return True, resultado.get('error')
    return False, resultado.get('error') or 'Syntax checker unavailable.'


def _sintaxis(cuerpo, module=None, mantener=False):
    if module is None:
        module = _es_modulo(cuerpo)
    node = shutil.which('node')
    if not node:
        comprobado, error = _sintaxis_navegador(cuerpo, module, mantener)
        return error if comprobado else _NO_COMPROBADO + (error or '')
    with tempfile.TemporaryDirectory(prefix='strata-syntax-') as folder:
        path = Path(folder)/('code.mjs' if module else 'code.cjs')
        path.write_text(cuerpo, encoding='utf-8')
        try:
            result = subprocess.run([node, '--check', str(path)], capture_output=True,
                text=True, encoding='utf-8', errors='replace', timeout=30,
                env=_checker_env(),
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except (OSError, subprocess.TimeoutExpired) as error:
            return 'Syntax checker could not run: '+str(error)[:160]
        if result.returncode == 0:
            return None
        raw = result.stderr.replace(str(path), 'code').splitlines()
        lines = [line for line in raw if line.strip()]
        detail = next((line.strip() for line in lines if 'Error:' in line), '')
        # node prints "code:2", the line, a caret under the column and "SyntaxError: …": said as
        # "line 2, column 16: SyntaxError: …" (the caller shows the code under it).
        where = next((re.search(r':(\d+)\s*$', line) for line in lines[:1]), None)
        if where and detail:
            caret = next((line for line in raw[1:4] if line.strip() == '^' or re.fullmatch(r'\s*\^+\s*', line)), None)
            column = caret.index('^') + 1 if caret else None
            return 'line %s%s: %s' % (where[1], ', column %d' % column if column else '', detail[:300])
        return ' '.join(lines[:3]+([detail] if detail else []))[:600] or 'Syntax error.'


_NO_COMPROBADO = 'NOT CHECKED: '


def verificar_html(html, ruta=None, full_access=False, root=None):
    parsed = _parse_scripts(html)
    blocks = parsed.blocks
    starts = {id(body): line for (_, body), line in zip(blocks, parsed.lines)}
    executable = [(attrs, body) for attrs, body in blocks if body.strip()
        and 'src' not in attrs and (attrs.get('type') or '').strip().lower() in JAVASCRIPT_TYPES]
    info = {'language':'html', 'scripts':len(blocks), 'chars_js':sum(len(body) for _, body in executable),
            'runtime_checked':False}
    errors, unchecked = [], []
    # Without Node.js every block is compiled in the bundled browser: open it once for the page.
    navegador = len(executable) > 1 and not shutil.which('node')
    try:
        for index, (attrs, body) in enumerate(executable, 1):
            error = _sintaxis(body, module=(attrs.get('type') or '').strip().lower() == 'module', mantener=navegador)
            if error and error.startswith(_NO_COMPROBADO):
                unchecked.append('Script %d: %s' % (index, error[len(_NO_COMPROBADO):]))
            elif error:
                # The page's line, not the script's: "line 1" of the third script is not line 1 of the file.
                errors.append('Script %d: %s' % (index, _placed(error, body, starts.get(id(body), 1) - 1)))
    finally:
        if navegador:
            try:
                import render_check
                render_check.cierra_sesion()
            except Exception:
                pass
    import code_insight
    extra_errors, extra_warnings = code_insight.html(html, ruta, [body for _, body in executable], full_access=full_access, root=root)
    errors += extra_errors
    if unchecked and not errors:
        return {'ok':None,'checked':False,'errores':[],'avisos':unchecked + extra_warnings,'info':info}
    return {'ok':not errors,'checked':True,'errores':errors,'avisos':unchecked + extra_warnings, 'info':info}


def verificar_contenido(texto, ruta, full_access=False, root=None):
    extension = Path(ruta).suffix.lower()
    info = {'language':extension, 'runtime_checked':False}
    if extension in ('.py', '.json'):
        try:
            if extension == '.py':
                import warnings
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore')
                    compile(texto, str(ruta), 'exec', dont_inherit=True)
                # It compiles; now what fails only when it runs (undefined names, missing modules...).
                import code_insight
                errores, avisos = code_insight.python(texto, ruta, full_access=full_access, root=root)
                errores = [_placed(error, texto) for error in errores]
                info['checker'] = 'compile+pyflakes'
                return {'ok':not errores,'checked':True,'errores':errores,'avisos':avisos,'info':info}
            json.loads(texto)
            return {'ok':True,'checked':True,'errores':[],'avisos':[],'info':info}
        except SyntaxError as error:
            # "line 4, column 13: expected ':'" and the line with a caret (was "expected ':' (a.py, line 4)").
            return {'ok':False,'checked':True,'errores':[_placed('line %d%s: %s' % (
                error.lineno or 0, ', column %d' % error.offset if error.offset else '', error.msg), texto)
                if error.lineno else str(error)],'avisos':[],'info':info}
        except json.JSONDecodeError as error:
            return {'ok':False,'checked':True,'errores':[_placed('line %d, column %d: %s' % (error.lineno, error.colno, error.msg), texto)],
                    'avisos':[],'info':info}
        except ValueError as error:
            return {'ok':False,'checked':True,'errores':[str(error)],'avisos':[],'info':info}
    if extension in ('.toml','.xml','.svg','.yaml','.yml'):
        try:
            if extension=='.toml':
                import tomllib
                tomllib.loads(texto)
            elif extension in ('.xml','.svg'):
                import xml.etree.ElementTree as ET
                if '<!DOCTYPE' in texto.upper() or '<!ENTITY' in texto.upper():raise ValueError('DTD/entity declarations are not supported by this check.')
                ET.fromstring(texto)
            else:
                try:import yaml
                except ImportError:return {'ok':None,'checked':False,'errores':[],'avisos':['PyYAML is not installed.'],'info':info}
                yaml.safe_load(texto)
            return {'ok':True,'checked':True,'errores':[],'avisos':[],'info':info}
        except Exception as error:return {'ok':False,'checked':True,'errores':[str(error)[:600]],'avisos':[],'info':info}
    if extension in ('.html', '.htm'):
        return verificar_html(texto, ruta, full_access=full_access, root=root)
    if extension in ('.js', '.mjs', '.cjs'):
        import code_insight
        error = _sintaxis(texto, module=True if extension == '.mjs' else False if extension == '.cjs' else None)
        extra_errors, extra_warnings = code_insight.javascript(texto, ruta, full_access=full_access, root=root)
        if error and error.startswith(_NO_COMPROBADO):
            return {'ok':False if extra_errors else None,'checked':bool(extra_errors),'errores':extra_errors,
                    'avisos':[error[len(_NO_COMPROBADO):]] + extra_warnings,'info':info}
        errores = ([_placed(error, texto)] if error else []) + extra_errors
        return {'ok':not errores,'checked':True,'errores':errores,'avisos':extra_warnings,'info':info}
    if extension == '.java':
        return _java(texto, ruta, info)
    if extension == '.css':
        result = _css(texto, info)
        import code_insight
        result['avisos'] = result['avisos'] + code_insight.css(texto, ruta, full_access=full_access, root=root)[1]
        if result.get('ok'):
            lectura = syntax_fallback.check(texto, ruta)
            if lectura and lectura.get('available') and lectura['notes']:
                result['avisos'] += ['Braces, comments and strings are balanced. A generic read (%s) found possible problems '
                                     'inside the rules:' % (syntax_fallback.CAVEAT % 'CSS')] + lectura['notes']
        return result
    if extension in ('.ps1', '.psm1', '.psd1'):
        return _powershell(texto, info)
    if extension in EXTERNOS:
        return _externo(texto, ruta, info)
    if syntax_fallback.supported(ruta):
        return _generico(texto, ruta, info, 'No compiler for this language is set up here.')
    note = 'No checker configured for this extension.'
    return {'ok':None,'checked':False,'errores':[],'avisos':[note],'info':info}


def _generico(texto, ruta, info, why):
    """No compiler here: the generic tree-sitter reading, never presented as a verdict (ok stays None)."""
    lectura = syntax_fallback.check(texto, ruta)
    if not lectura or not lectura.get('available'):
        return {'ok':None,'checked':False,'errores':[],'avisos':[why] + ((lectura or {}).get('notes') or []),'info':info}
    info['checker'] = 'tree-sitter (generic, not the compiler)'
    alcance = syntax_fallback.CAVEAT % lectura['language']
    if lectura['clean']:
        avisos = [why, 'Generic read found no syntax problem (%s).' % alcance]
    else:
        avisos = [why, 'Generic read (%s) found possible syntax problems; look at these lines:' % alcance] + lectura['notes']
    return {'ok':None,'checked':False,'errores':[],'avisos':avisos,'info':info}


def _css(texto, info):
    """CSS no tiene compilador a mano, pero lo que rompe una hoja entera es estructural: una llave
    sin cerrar, un comentario o una cadena abiertos. A partir de ahi el navegador descarta el resto."""
    pila, i, linea, n = [], 0, 1, len(texto)
    while i < n:
        c = texto[i]
        if c == '\n':
            linea += 1
        elif texto.startswith('/*', i):
            fin = texto.find('*/', i + 2)
            if fin < 0:
                return _falla(info, 'line %d: comment /* is never closed' % linea, texto)
            linea += texto.count('\n', i, fin)
            i = fin + 2
            continue
        elif c in '"\'':
            j = i + 1
            while j < n and texto[j] != c:
                if texto[j] == '\\':
                    j += 1
                elif texto[j] == '\n':
                    return _falla(info, 'line %d: string is never closed' % linea, texto)
                j += 1
            if j >= n:
                return _falla(info, 'line %d: string is never closed' % linea, texto)
            i = j + 1
            continue
        elif c in '{([':
            pila.append((c, linea))
        elif c in '})]':
            esperado = {'}': '{', ')': '(', ']': '['}[c]
            if not pila or pila[-1][0] != esperado:
                return _falla(info, 'line %d: unexpected %r' % (linea, c), texto)
            pila.pop()
        i += 1
    if pila:
        return _falla(info, 'line %d: %r is never closed' % (pila[-1][1], pila[-1][0]), texto)
    return {'ok':True,'checked':True,'errores':[],'avisos':[],'info':info}


def _falla(info, mensaje, texto=None):
    return {'ok':False,'checked':True,'errores':[_placed(mensaje, texto) if texto else mensaje],'avisos':[],'info':info}


def _powershell(texto, info):
    """El analizador de PowerShell viene con Windows: se usa sin ejecutar nada del script."""
    exe = shutil.which('pwsh') or shutil.which('powershell')
    if not exe:
        return {'ok':None,'checked':False,'errores':[],'avisos':['PowerShell is not available.'],'info':info}
    with tempfile.TemporaryDirectory(prefix='val-ps-') as folder:
        source = Path(folder) / 'script.ps1'
        source.write_text(texto, encoding='utf-8-sig')
        # English messages (the model reads English; on a Spanish Windows they came back in Spanish) and the
        # culture-neutral error id next to them.
        orden = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                 "[Threading.Thread]::CurrentThread.CurrentUICulture=[Globalization.CultureInfo]::GetCultureInfo('en-US');"
                 "$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile($env:VAL_PS_FILE,[ref]$t,[ref]$e);"
                 "$e|%{'line '+$_.Extent.StartLineNumber+', column '+$_.Extent.StartColumnNumber+': '+$_.Message+' ('+$_.ErrorId+')'}")
        try:
            result = subprocess.run([exe, '-NoProfile', '-NonInteractive', '-Command', orden], capture_output=True,
                                    text=True, encoding='utf-8', errors='replace', timeout=60,
                                    env=_checker_env({'VAL_PS_FILE': str(source)}),
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except (OSError, subprocess.TimeoutExpired) as error:
            return {'ok':None,'checked':False,'errores':[],'avisos':['PowerShell parser did not finish: %s' % error],'info':info}
    if result.returncode != 0 and not result.stdout.strip():
        return {'ok':None,'checked':False,'errores':[],'avisos':[(result.stderr or 'PowerShell parser failed.')[:300]],'info':info}
    errores = [_placed(line, texto) for line in result.stdout.splitlines() if line.strip()]
    return {'ok':not errores,'checked':True,'errores':errores[:8],'avisos':[],'info':info}


# Compiladores habituales: si estan instalados, comprueban sintaxis (y tipos cuando es barato) sin
# ejecutar ni dejar binarios. Si no estan, se dice que no se comprobo, nunca que esta bien.
EXTERNOS = {
    '.ts': [('tsc', ['--noEmit', '--skipLibCheck', '--target', 'es2022', '--module', 'esnext', '{f}'])],
    '.tsx': [('tsc', ['--noEmit', '--skipLibCheck', '--target', 'es2022', '--module', 'esnext', '--jsx', 'preserve', '{f}'])],
    '.c': [('gcc', ['-fsyntax-only', '{f}']), ('clang', ['-fsyntax-only', '{f}'])],
    '.h': [('gcc', ['-fsyntax-only', '-x', 'c', '{f}']), ('clang', ['-fsyntax-only', '-x', 'c', '{f}'])],
    '.cpp': [('g++', ['-fsyntax-only', '-std=c++20', '{f}']), ('clang++', ['-fsyntax-only', '-std=c++20', '{f}'])],
    '.cc': [('g++', ['-fsyntax-only', '-std=c++20', '{f}']), ('clang++', ['-fsyntax-only', '-std=c++20', '{f}'])],
    '.hpp': [('g++', ['-fsyntax-only', '-x', 'c++', '-std=c++20', '{f}']), ('clang++', ['-fsyntax-only', '-x', 'c++', '-std=c++20', '{f}'])],
    '.rs': [('rustc', ['--edition', '2021', '--crate-type', 'lib', '--emit', 'metadata', '-o', '{d}/out.rmeta', '{f}'])],
    '.go': [('gofmt', ['-e', '-l', '{f}'])],
    '.php': [('php', ['-l', '{f}'])],
    '.rb': [('ruby', ['-wc', '{f}'])],
    '.lua': [('luac', ['-p', '{f}']), ('luac5.4', ['-p', '{f}'])],
    '.sh': [('sh', ['-n', '{f}'])],
    '.bash': [('sh', ['-n', '{f}'])],
    '.zig': [('zig', ['ast-check', '{f}'])],
    '.swift': [('swiftc', ['-parse', '{f}'])],
    '.vert': [('glslangValidator', ['{f}'])],
    '.frag': [('glslangValidator', ['{f}'])],
    '.comp': [('glslangValidator', ['{f}'])],
}


def _sin_carpeta(salida, source, folder, ruta):
    """Compiler output with the temporary copy's path shown as the file's own name."""
    salida = (salida or '').replace(str(source), Path(ruta).name)
    for sep in ('\\', '/'):
        salida = salida.replace(folder + sep, '')
    return salida.replace(folder, '').strip()


def _externo(texto, ruta, info):
    extension = Path(ruta).suffix.lower()
    for programa, argumentos in EXTERNOS[extension]:
        exe = shutil.which(programa)
        # C:\Windows\System32\bash.exe es el lanzador de WSL: puede pedir instalar una distro.
        if not exe or 'system32' in exe.lower():
            continue
        with tempfile.TemporaryDirectory(prefix='val-check-') as folder:
            source = Path(folder) / Path(ruta).name
            source.write_text(texto, encoding='utf-8')
            orden = [exe] + [a.replace('{f}', str(source)).replace('{d}', folder) for a in argumentos]
            if programa == 'rustc' and re.search(r'(?m)^\s*(?:pub\s+)?(?:async\s+)?fn\s+main\s*\(', texto):
                # A program, not a library: checked as a library, rustc warned "function `main` is never used"
                # on every correct program (seen 2026-12-07).
                orden[orden.index('lib')] = 'bin'
            try:
                result = subprocess.run(orden, capture_output=True, text=True, encoding='utf-8', errors='replace',
                                        timeout=60, cwd=folder, env=_checker_env(),
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            except (OSError, subprocess.TimeoutExpired) as error:
                return {'ok':None,'checked':False,'errores':[],'avisos':['%s did not finish: %s' % (programa, error)],'info':info}
            salida = _sin_carpeta((result.stderr or '') + (result.stdout or ''), source, folder, ruta)
        info['checker'] = programa
        # gofmt -l imprime el nombre si el formato cambia: eso no es un error; -e los errores van a stderr.
        fallo = result.returncode != 0 or (programa == 'gofmt' and bool(result.stderr.strip()))
        avisos = [salida[:600]] if salida and not fallo and programa != 'gofmt' else []
        return {'ok':not fallo,'checked':True,'errores':[salida[:1200] or 'Check failed.'] if fallo else [],'avisos':avisos,'info':info}
    nombres = ', '.join(sorted({programa for programa, _ in EXTERNOS[extension]}))
    why = 'Not compiled (%s is not installed on this PC); %s files could not be definitively checked.' % (nombres, extension)
    if syntax_fallback.supported(ruta):
        return _generico(texto, ruta, info, why)
    return {'ok':None,'checked':False,'errores':[],'avisos':[why],'info':info}


# Lo que se comprueba al escribir un archivo (pc_mcp.syntax_report).
COMPROBABLES = tuple(sorted(set(('.py', '.json', '.js', '.mjs', '.cjs', '.yaml', '.yml', '.toml', '.xml', '.svg', '.java',
                '.css', '.ps1', '.psm1', '.psd1') + tuple(EXTERNOS) + tuple(syntax_fallback.GRAMMARS))))


def _java(texto, ruta, info):
    """Compile (never run) a copy in a temporary folder; javac reports syntax and type errors."""
    import subprocess, tempfile
    javac = shutil.which('javac')
    if not javac:
        return _generico(texto, ruta, info, 'Not compiled (javac / JDK is not installed on this PC); .java files could not be definitively checked.')
    with tempfile.TemporaryDirectory(prefix='val-java-') as folder:
        source = Path(folder) / Path(ruta).name
        source.write_text(texto, encoding='utf-8')
        try:
            result = subprocess.run([javac, '-encoding', 'UTF-8', '-Xlint:none', '-d', folder, str(source)],
                                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60,
                                    env=_checker_env(),
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except (OSError, subprocess.TimeoutExpired) as error:
            return {'ok':None,'checked':False,'errores':[],'avisos':['javac did not finish: %s' % error],'info':info}
    output = _sin_carpeta(result.stderr or result.stdout, source, folder, ruta)
    return {'ok':result.returncode == 0,'checked':True,'errores':[] if result.returncode == 0 else [output[:1200]],'avisos':[],'info':info}


def verificar_archivo(ruta, full_access=False, root=None):
    try:
        text = Path(ruta).read_text(encoding='utf-8-sig', errors='strict')
    except FileNotFoundError:
        return {'ok':False,'checked':False,'errores':[f'File not found: {ruta}'],'avisos':[],'info':{}}
    except PermissionError:
        return {'ok':False,'checked':False,'errores':[f'Permission denied reading file: {ruta}'],'avisos':[],'info':{}}
    except IsADirectoryError:
        return {'ok':False,'checked':False,'errores':[f'Path is a directory, not a file: {ruta}'],'avisos':[],'info':{}}
    except UnicodeDecodeError as error:
        return {'ok':False,'checked':False,'errores':[f'File is not valid UTF-8 text: {error.reason}'],'avisos':[],'info':{}}
    except (OSError, UnicodeError) as error:
        return {'ok':False,'checked':False,'errores':[type(error).__name__],'avisos':[],'info':{}}
    result = verificar_contenido(text, ruta, full_access=full_access, root=root)
    result['info'].update(ruta=str(ruta), chars=len(text))
    from verification_evidence import evidence
    return evidence(result,'syntax')


if __name__ == '__main__':
    import sys
    for path in sys.argv[1:]:
        print(json.dumps(verificar_archivo(path, full_access=True), ensure_ascii=False, indent=2))
