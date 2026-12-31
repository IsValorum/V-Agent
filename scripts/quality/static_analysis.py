"""Static analysis of the whole code base, with the exact rules used for each release.

    .venv\\Scripts\\python scripts\\quality\\static_analysis.py [--report build\\quality\\static.json]

- ruff over all Python: undefined or shadowed names, unused results, bugbear and pylint error
  classes (`--select F,E9,B,PLE`, minus purely stylistic codes).
- bandit over the core, medium and high severity. Every finding was reviewed by hand and is listed
  with its reason in bandit-reviewed.json; anything new fails until it is reviewed.
- ESLint over the assembled interface (agent/ui/dist): the inline scripts and assets. ESLint is
  first run on eslint-seeded.js, which has deliberate faults, to prove the rules fire.
- Every tracked text file is scanned for stray control characters (they slip in through
  copy-paste or shell quoting and break code silently).

Tools: `pip install ruff==0.17.4 bandit==1.9.4` (or set V_AGENT_LINT_BIN to the folder holding
them) and `npm install --prefix build\\eslint eslint@9.39.1 globals@15.15.0` (or set
V_AGENT_ESLINT_DIR). A tool that is missing is reported as skipped, never as passed.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PYTHON_TARGETS = ['agent', 'backend.py', 'serve', 'tools', 'web_mcp', 'scripts', 'tests']
RUFF_SELECT = 'F,E9,B,PLE'
# Style-only or intentional patterns in this code base (re-exports, lambdas, loop closures read at once…).
RUFF_IGNORE = 'F401,F541,E731,B008,B905,B006,B007,B904,B023,B017,B028,B009,B010'
# The built-in MCP servers are read-only for contributors (AGENTS.md). shell_hygiene.py has one
# historical local, `cmd_bare_no_echo`, assigned and never read; it cannot be edited from this
# checkout, so only the unused-local rule is ignored for that file. Every other rule still applies.
RUFF_PER_FILE_IGNORES = 'agent/shell_hygiene.py:F841'
CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
TEXT = {'.py', '.js', '.cjs', '.mjs', '.css', '.html', '.json', '.md', '.toml', '.yml', '.yaml', '.cmd', '.ps1', '.rs', '.txt'}

for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding='utf-8', errors='replace')
rows = []


def record(name, status, detail=''):
    rows.append({'engine': 'static analysis', 'check': name, 'status': status, 'detail': str(detail)[:400]})
    print(f"  {({'pass': 'OK     ', 'fail': 'FAIL   ', 'skip': 'SKIPPED'})[status]} {name}" + (f' — {detail}' if detail else ''))


def tool(name):
    folder = os.environ.get('V_AGENT_LINT_BIN')
    if folder:
        for candidate in (Path(folder) / (name + '.exe'), Path(folder) / name):
            if candidate.is_file():
                return str(candidate)
    return shutil.which(name)


def ruff():
    exe = tool('ruff')
    if not exe:
        return record('ruff', 'skip', 'ruff not installed')
    version = subprocess.run([exe, '--version'], capture_output=True, text=True).stdout.strip()
    result = subprocess.run([exe, 'check', '--no-cache', '--output-format', 'concise', '--select', RUFF_SELECT,
                             '--ignore', RUFF_IGNORE, '--per-file-ignores', RUFF_PER_FILE_IGNORES, *PYTHON_TARGETS],
                            cwd=ROOT, capture_output=True, text=True)
    findings = [line for line in result.stdout.splitlines() if re.match(r'.+:\d+:\d+: ', line)]
    record(f'ruff ({version}) on all Python', 'pass' if result.returncode == 0 else 'fail',
           f'{len(findings)} findings' + (': ' + ' | '.join(findings[:5]) if findings else ''))


def bandit():
    exe = tool('bandit')
    if not exe:
        return record('bandit', 'skip', 'bandit not installed')
    result = subprocess.run([exe, '-q', '-r', 'agent', 'backend.py', 'serve', 'tools', 'web_mcp', 'scripts', '-ll',
                             '-f', 'json', '-x', 'agent/ui'], cwd=ROOT, capture_output=True, text=True)
    try:
        report = json.loads(result.stdout)
    except (TypeError, ValueError) as error:
        record('bandit (medium and high) on the core', 'fail', f'bandit did not return JSON (exit {result.returncode}): {error}')
        return
    errors = report.get('errors') or []
    if result.returncode not in (0, 1) or errors:
        first = errors[0].get('filename', '?') if errors and isinstance(errors[0], dict) else (errors[:1] or ['?'])[0]
        record('bandit (medium and high) on the core', 'fail',
               f'bandit exit {result.returncode}, {len(errors)} file error(s): {str(first)[:160]}')
        return
    found = Counter(bandit_fingerprint(r) for r in report['results'])
    rows = json.loads((HERE / 'bandit-reviewed.json').read_text(encoding='utf-8'))['reviewed']
    reviewed = Counter((r['test'], r['file'], fp) for r in rows for fp in r.get('fingerprints') or [])
    missing = found - reviewed
    obsolete = reviewed - found
    record(f'bandit (medium and high) on the core: {sum(found.values())} findings, all reviewed', 'fail' if (missing or obsolete) else 'pass',
           f'not reviewed: {dict(missing)}; no longer seen: {dict(obsolete)}' if (missing or obsolete)
           else f'{sum(reviewed.values())} reviewed fingerprints in bandit-reviewed.json')


def bandit_fingerprint(result):
    """A finding's identity independent of line numbers: test + file + normalized source lines."""
    filename = str(result.get('filename') or '').replace('\\', '/')
    rel = filename
    try:
        rel = Path(filename).resolve().relative_to(ROOT).as_posix()
    except (OSError, ValueError):
        pass
    lines = result.get('line_range') or [result.get('line_number') or 1]
    start = int(lines[0] or 1)
    end = int(lines[-1] or start)
    try:
        source = (ROOT / rel).read_text(encoding='utf-8').splitlines()
        snippet = ' '.join('\n'.join(source[start - 1:end]).split())
    except OSError:
        snippet = ' '.join(str(result.get('code') or '').split())
    digest = hashlib.sha256(snippet.encode('utf-8')).hexdigest()[:16]
    return (str(result.get('test_id') or ''), rel, digest)


def eslint():
    folder = Path(os.environ.get('V_AGENT_ESLINT_DIR') or ROOT / 'build' / 'eslint')
    cli = folder / 'node_modules' / 'eslint' / 'bin' / 'eslint.js'
    node = shutil.which('node')
    if not (cli.is_file() and node):
        return record('ESLint', 'skip', 'ESLint not installed (see this file\'s help)')
    dist = ROOT / 'agent' / 'ui' / 'dist'
    work = folder / f'v-agent-input-{os.getpid()}'
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    inline = []
    for page in sorted(dist.rglob('*.html')):
        html = page.read_text(encoding='utf-8')
        inline.extend(m.group(2) for m in re.finditer(r'<script(\s[^>]*)?>(.*?)</script>', html, re.S)
                      if 'src=' not in (m.group(1) or '') and 'json' not in (m.group(1) or ''))
    (work / 'v-agent-inline.js').write_text('\n;\n'.join(inline), encoding='utf-8')
    for asset in dist.rglob('*.js'):
        target = work / asset.relative_to(dist)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(asset, target)
    shutil.copy2(HERE / 'eslint-seeded.js', folder / 'eslint-seeded.js')
    shutil.copy2(HERE / 'eslint.config.mjs', folder / 'v-agent.eslint.config.mjs')

    def lint(target):
        result = subprocess.run([node, str(cli), '-c', 'v-agent.eslint.config.mjs', '--format', 'json', target],
                                cwd=folder, capture_output=True, text=True, encoding='utf-8')
        return [(Path(f['filePath']).name, m['line'], m.get('ruleId'), m['message']) for f in json.loads(result.stdout or '[]')
                for m in f['messages'] if m['severity'] == 2]

    version = subprocess.run([node, str(cli), '--version'], cwd=folder, capture_output=True, text=True).stdout.strip()
    seeded = {rule for _, _, rule, _ in lint('eslint-seeded.js')}
    expected = {'no-undef', 'valid-typeof', 'no-cond-assign'}
    record('ESLint rules fire on deliberate faults', 'pass' if expected <= seeded else 'fail', f'reported {sorted(seeded)}')
    errors = lint(str(work))
    record(f'ESLint ({version}) on the assembled interface ({len(inline)} inline scripts + assets)',
           'fail' if errors else 'pass', f'{len(errors)} errors' + (': ' + ' | '.join(f'{f}:{l} {r}' for f, l, r, _ in errors[:5]) if errors else ''))


def control_characters():
    tracked = subprocess.run(['git', 'ls-files'], cwd=ROOT, capture_output=True, text=True)
    others = subprocess.run(['git', 'ls-files', '--others', '--exclude-standard'], cwd=ROOT, capture_output=True, text=True)
    if tracked.returncode or others.returncode:
        record('no stray control characters', 'fail', 'git ls-files failed: ' + (tracked.stderr or others.stderr).strip()[:200])
        return
    files = tracked.stdout.splitlines() + others.stdout.splitlines()
    bad, checked = [], 0
    for name in files:
        path = ROOT / name
        if path.suffix.lower() not in TEXT or not path.is_file():
            continue
        checked += 1
        text = path.read_text(encoding='utf-8', errors='replace')
        for number, line in enumerate(text.splitlines(), 1):
            if CONTROL.search(line):
                bad.append(f'{name}:{number}')
                break
    record(f'no stray control characters in {checked} text files', 'fail' if bad else 'pass', bad[:8] or '')
    if not checked:
        record('no stray control characters', 'fail', 'no text files were checked')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--report', help='write the results as JSON here')
    args = parser.parse_args()
    for step in (ruff, bandit, eslint, control_characters):
        step()
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding='utf-8')
    sys.exit(1 if any(r['status'] == 'fail' for r in rows) else 0)


if __name__ == '__main__':
    main()
