"""A generic syntax reading for languages with no compiler or official parser on this PC (tree-sitter).

tree-sitter grammars (MIT, github.com/tree-sitter) read almost any language without installing its
toolchain, and they catch a missing brace or semicolon reliably. They are not the compiler: measured
2026-12-07, they also flagged valid code (C++23 `if consteval`, a PowerShell `param(...)` block, GLSL
`precision highp float;`, Dart 3 `switch`). So what they find is reported as a POSSIBLE problem with the
line and the text around it, never as an error that marks the file broken, and a clean parse is never
reported as "verified". When the real compiler is installed, verify.py uses it instead of this.
"""
import importlib
from pathlib import Path

# extension -> (python module, function returning the language, readable name)
GRAMMARS = {
    '.c': ('tree_sitter_c', 'language', 'C'), '.h': ('tree_sitter_c', 'language', 'C'),
    '.cpp': ('tree_sitter_cpp', 'language', 'C++'), '.cc': ('tree_sitter_cpp', 'language', 'C++'),
    '.cxx': ('tree_sitter_cpp', 'language', 'C++'), '.hpp': ('tree_sitter_cpp', 'language', 'C++'),
    '.hh': ('tree_sitter_cpp', 'language', 'C++'),
    '.cs': ('tree_sitter_c_sharp', 'language', 'C#'),
    '.rs': ('tree_sitter_rust', 'language', 'Rust'),
    '.go': ('tree_sitter_go', 'language', 'Go'),
    '.java': ('tree_sitter_java', 'language', 'Java'),
    '.kt': ('tree_sitter_kotlin', 'language', 'Kotlin'), '.kts': ('tree_sitter_kotlin', 'language', 'Kotlin'),
    '.swift': ('tree_sitter_swift', 'language', 'Swift'),
    '.ts': ('tree_sitter_typescript', 'language_typescript', 'TypeScript'),
    '.mts': ('tree_sitter_typescript', 'language_typescript', 'TypeScript'),
    '.cts': ('tree_sitter_typescript', 'language_typescript', 'TypeScript'),
    '.tsx': ('tree_sitter_typescript', 'language_tsx', 'TSX'),
    '.php': ('tree_sitter_php', 'language_php', 'PHP'),
    '.rb': ('tree_sitter_ruby', 'language', 'Ruby'),
    '.lua': ('tree_sitter_lua', 'language', 'Lua'),
    '.sh': ('tree_sitter_bash', 'language', 'Bash'), '.bash': ('tree_sitter_bash', 'language', 'Bash'),
    '.css': ('tree_sitter_css', 'language', 'CSS'),
    '.zig': ('tree_sitter_zig', 'language', 'Zig'),
    '.scala': ('tree_sitter_scala', 'language', 'Scala'), '.sc': ('tree_sitter_scala', 'language', 'Scala'),
    '.hs': ('tree_sitter_haskell', 'language', 'Haskell'),
    '.glsl': ('tree_sitter_glsl', 'language', 'GLSL'), '.vert': ('tree_sitter_glsl', 'language', 'GLSL'),
    '.frag': ('tree_sitter_glsl', 'language', 'GLSL'), '.comp': ('tree_sitter_glsl', 'language', 'GLSL'),
    '.sql': ('tree_sitter_sql', 'language', 'SQL'),
}
CAVEAT = ('tree-sitter %s grammar, a generic parser and not the compiler: it can misread valid newer syntax, '
          'and a clean read does not mean the file compiles')
_PARSERS = {}


def supported(path):
    return Path(str(path)).suffix.lower() in GRAMMARS


def _parser(extension):
    if extension not in _PARSERS:
        module, function, _ = GRAMMARS[extension]
        from tree_sitter import Language, Parser
        _PARSERS[extension] = Parser(Language(getattr(importlib.import_module(module), function)()))
    return _PARSERS[extension]


def _problems(root, limit=3):
    """The first ERROR / MISSING nodes in source order (the outermost one of each broken region)."""
    found, stack = [], [root]
    while stack and len(found) < limit * 4:
        node = stack.pop()
        if node.is_missing or node.type == 'ERROR':
            found.append(node)
            continue
        if node.has_error:
            stack.extend(reversed(node.children))
    found.sort(key=lambda n: n.start_byte)
    return found[:limit]


def check(text, path):
    """{'available': bool, 'language': str, 'clean': bool, 'notes': [str]} or None for other extensions.

    `notes` are possible problems, each with its line, column and the source line; never errors."""
    extension = Path(str(path)).suffix.lower()
    if extension not in GRAMMARS:
        return None
    name = GRAMMARS[extension][2]
    try:
        parser = _parser(extension)
    except Exception as error:  # the grammar package is missing or does not load: say so, do not guess
        return {'available': False, 'language': name, 'clean': False,
                'notes': ['The %s grammar could not be loaded (%s); nothing was checked.' % (name, str(error)[:120])]}
    data = text.encode('utf-8')
    tree = parser.parse(data)
    lines = text.splitlines()
    notes = []
    for node in _problems(tree.root_node):
        row, column = node.start_point
        if node.is_missing:
            what = 'expected %r here' % node.type
            # A missing closer is reported where the parser gave up, often far below the real mistake: name the
            # construct it belongs to, so the reader looks from there on.
            opener = node.parent
            if node.type in ('}', ')', ']', 'end', 'fi', 'done', 'esac') and opener is not None and opener.start_point[0] < node.start_point[0]:
                what += ' (it would close the %s that starts at line %d; the actual mistake is usually between that line and this one)' % (
                    opener.type.replace('_', ' '), opener.start_point[0] + 1)
        else:
            piece = data[node.start_byte:node.end_byte].decode('utf-8', 'replace').strip().splitlines()
            what = 'could not read %r' % (piece[0][:60] + ('...' if len(piece[0]) > 60 or len(piece) > 1 else '')) \
                if piece and piece[0] else 'could not read this part'
        # The column is in bytes; count characters instead so it matches what an editor shows.
        source = lines[row] if row < len(lines) else ''
        column_chars = len(source.encode('utf-8')[:column].decode('utf-8', 'replace'))
        shown = '    %s' % source.strip()[:160]
        if not node.is_missing and column_chars == len(source) - len(source.lstrip()):
            # The parser trips on the first word of a line when the line BEFORE it is unfinished (a missing ';',
            # ',' or bracket): C# and Zig both pointed at the next line in the 2026-12-07 check.
            before = next((i for i in range(row - 1, -1, -1) if lines[i].strip()), None)
            if before is not None:
                what += '; if this line looks right, the cause is probably the end of line %d (a missing ";", "," or bracket)' % (before + 1)
                shown += '\n    line %d: %s' % (before + 1, lines[before].strip()[:160])
        notes.append('line %d, column %d: possible syntax problem, %s\n%s' % (row + 1, column_chars + 1, what, shown))
    return {'available': True, 'language': name, 'clean': not notes, 'notes': notes}
