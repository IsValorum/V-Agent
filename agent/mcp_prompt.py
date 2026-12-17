"""Small model-facing MCP contracts; the hub keeps its original schemas and routes."""
import copy
import re

DESCRIPTIONS = {
    'pc__file_history': 'List previous versions of a file, or restore one. Omit revision to list; pass revision to restore path in-place, or pass both revision and destination to save that revision as a separate file without losing current changes.',
    'pc__code_check': 'File: check syntax by default (structured JSON: ok:false when a real checker finds errors, ok:null when only a generic read was possible). Directory: list project checks without executing. Run a listed check ID with run=true (full-PC only). Report verification scope; passing syntax or one check does not prove the task is complete.',
    'pc__draft_resume': 'Resume the latest saved draft (drafts/) in this conversation. Takes no arguments; restores a readable file path (recuperados/...) plus tail preview without regenerating code. Finish it fast with fs_copy(source=..., destination=..., mode="new") + fs_edit. Do not read drafts/ directly with fs_read.',
    'search__web_search': 'Use this first for a web search request. Returns a JSON list with title, link and snippet for each result. When results look relevant, read the 1–3 most promising URLs with search__web_visit before answering; snippets may be stale or incomplete.',
    'search__web_visit': 'Read a URL. Use it on relevant search results instead of answering from snippets alone. Continue only as needed: reuse page_id and set offset=next_offset.',
    'pc__fs_list': 'List a directory; "." is the working folder, or pass any relative or absolute directory path.',
    'pc__fs_read': 'Read a UTF-8 text file with numbered lines (relative or absolute path; for directories use fs_list). With only path you get the whole file. To look at just one block, for example the one you will edit, give line and end_line. Also reads saved outputs/ files.',
    'pc__doc_read': 'Extract text, tables and metadata from PDF, DOCX, XLSX, PPTX, ODT/ODS/ODP, EPUB, RTF, HTML, XML and CSV (relative or absolute path).',
    'pc__fs_write': 'Create or overwrite a UTF-8 file (relative or absolute path); creates parent directories.',
    'pc__fs_edit': 'Replace exact blocks in an existing file: one old_text/new_text, or edits=[{old_text,new_text},...] (all or nothing). old_text must match verbatim and appear once, else widen it or set all=true. fs_write creates.',
    'pc__fs_copy': 'Copy or move selected text lines (UTF-8) between files without retyping (for copying/moving whole files or directories untouched, prefer fs_manage). mode selects new, insert_before, insert_after, or replace (with anchor); cut=true moves lines.',
    'pc__fs_search': 'Search files by glob and/or literal/regex text in path (default ".", or any directory path); returns paths and line matches.',
    'pc__fs_manage': 'Create, delete, move, rename, copy or inspect whole files/directories (text or binary). Pass overwrite=true to replace an existing file; set recursive=true for directories. For partial text edits/pastes use fs_edit or fs_copy.',
    'admin__start': 'Start the elevated Administrator helper session (prompts Windows UAC once).',
    'admin__status': 'Report whether the elevated Administrator helper is running or on standby (ready to auto-start on admin__run or admin__start).',
    'admin__run': 'Run a PowerShell or CMD command with elevated Administrator privileges (auto-starts the UAC helper on first call if on standby).',
    'admin__stop': 'Stop the elevated Administrator helper session.',
    'web__http_request': 'Fetch one known URL or call an API directly, with explicit method, headers, cookies and body. Not a web search engine: use the dedicated search tool or the visible browser for web searches. Does not execute page JavaScript. Truncates cleanly at max_bytes when reading; pass format="readability" or extract="readability" for clean text. For large files use download.',
    'web__download': 'Stream a URL to a file atomically; returns path, bytes and sha256. No browser session cookies; use browser_download for authenticated browser downloads. Does not execute or validate the file.',
    'autobrowser__open': 'Open or navigate the autonomous browser; new_tab=true opens and activates a new tab (returns active_index). Use pc__browser or search__web_search if a site blocks headless browsers with a server-side CAPTCHA. Get selectors with snapshot before click/fill.',
    'autobrowser__snapshot': 'Return title, URL, text excerpt and compact interactive selectors (default max_items=50) from the autonomous browser.',
    'autobrowser__screenshot': 'Capture a PNG of the autonomous browser page and return its path.',
    'autobrowser__browser_console': 'Read console messages from the autonomous browser.',
    'autobrowser__browser_download': 'Download a URL through the autonomous browser.',
    'computer__screen_capture': 'Capture the desktop, save a PNG and return Windows OCR text plus the active window. Use OCR text instead of polling screenshots.',
    'computer__window_list': 'List visible windows and the active one.',
    'computer__window_focus': 'Focus a visible window by title substring.',
    'computer__mouse_click': 'Click absolute screen coordinates.',
    'computer__keyboard_type': 'Type Unicode text into the focused control.',
    'computer__keyboard_key': 'Press a key or combo (Ctrl+L, Alt+F4, Enter, ...).',
    'pc__web_render': 'Execute HTML and report runtime errors, log output, visible text and available scene diagnostics. In Sandbox the headless renderer runs inside the Windows process container (network blocked, workspace files only); in Full-PC it runs normally. Timeouts are inconclusive. No reported errors does not prove correct visuals, interactions or requirements.',
    'pc__shell_run': 'Run a Windows cmd command (not bash: no ls/cat/which). With limited access it runs CMD built-ins plus Windows PowerShell (shell="powershell") and python inside the Windows process container, offline; background jobs need Full-PC access. Use fs_list/fs_read for files. background=true starts a job for pc__job(action="wait|status|list|stop"). Environment is not kept between calls; use console for a persistent session.',
    'pc__job': 'Manage background jobs from shell_run(background=true). action: wait (for finish or until="ready text"), status (new output), list (all jobs), stop (kill job).',
    'admin__admin': 'Manage or run commands in the elevated Administrator session (auto-starts Windows UAC once on first run/start). action: run (needs command), status, start, stop.',
    'computer__window': 'Manage desktop windows. action="list": list open windows; action="focus": bring window matching title_contains to foreground.',
    'computer__mouse': 'Mouse control in physical screen pixels (from computer__screen_capture). action: click (x, y, button, clicks), move (x, y), scroll (amount: positive up, negative down).',
    'computer__keyboard': 'Type text or press keys in the focused window. action="type" (text) or action="key" (keys like Enter, Tab, Ctrl+L).',
    'skills__skill': 'List, view, or save reusable skills (procedures for recurring tasks). action="list"; action="view" (needs name); action="save" (needs name, content, optional one-line description): use it when the user asks you to remember how to do something or teaches a process; never save on your own otherwise.',
    'pc__sys_info': 'Exact CPU model, OS, RAM, disks and GPU.',
    'pc__browser': 'Visible V-Agent browser; works with panel closed (user can open it to watch without affecting the session). Use for searches or sites blocking plain HTTP. Actions: open|navigate (url; local files: workspace policy), search (query; google|bing|duckduckgo), snapshot, text, click|fill (selector), press (key), eval (script), upload (selector, paths), back, forward, reload, release, close. snapshot: page text, selectors, absolute link URLs and recent auto-handled JS dialogs; text: page. Follow links by selector click or opening the full URL, then snapshot. Search results may redirect: click selector, use final url in reply; never decode redirects with eval. fill accepts a select visible label or true/false for checkbox/radio; upload uses selector + paths for file inputs. Agent keeps control until turn end, even while thinking or using other tools; closing panel does not release it. When done: release (panel stays) or close (hides and releases). eval only for specific advanced extraction.',
    'pc__console': 'Use the visible persistent shell session; cwd and environment survive between calls. Full-PC only; Light mode requires approval for each execution. For background jobs use shell_run. Exit 0 only confirms the command completed.',
}

def compact_schema(schema):
    """Preserve complete parameter descriptions and schema instructions."""
    if not isinstance(schema, dict):
        return copy.deepcopy(schema)
    result = {}
    for key, value in schema.items():
        if key == '$schema':
            continue
        if key in ('properties', 'patternProperties', '$defs', 'definitions', 'dependentSchemas'):
            result[key] = {name: compact_schema(child) for name, child in value.items()}
        elif key in ('allOf', 'anyOf', 'oneOf', 'prefixItems'):
            result[key] = [compact_schema(child) for child in value]
        elif key in ('items', 'additionalProperties', 'unevaluatedProperties', 'not', 'if', 'then', 'else', 'contains'):
            result[key] = compact_schema(value)
        else:
            result[key] = copy.deepcopy(value)
    variants = result.get('anyOf')
    if variants and all(isinstance(child, dict) and set(child) == {'type'} and isinstance(child['type'], str) for child in variants):
        result['type'] = list(dict.fromkeys(child['type'] for child in variants))
        del result['anyOf']
    return result

def _skills_description(name, learning):
    if name == 'skills__skill':
        text = ('List, view, or save reusable skills (procedures for recurring tasks). action="list"; action="view" '
                '(needs name); action="save" (needs name, content, optional one-line description): use it when the '
                'user asks you to remember how to do something or teaches a process')
        if learning:
            text += ', or when the system prompt learning rule asks you to save a reusable procedure'
        return text + '; never save on your own otherwise.'
    text = ('Create or update a skill: a reusable procedure worth keeping for future chats (a checklist, the steps '
            'for a recurring task, a house style). Use it when the user asks you to remember how to do something or '
            'teaches a process')
    if learning:
        text += ', or when the system prompt learning rule asks you to save a reusable procedure'
    return (text + '; never save on your own otherwise. name is short and lowercase (e.g. "release-checklist"); '
            'description is one line; content is the procedure in Markdown.')


def _memory_save_description(learning):
    text = ('Read or update the assistant\'s long-term notes, shared by every chat. Actions: "list" (the saved notes '
            'with their ids and limits), "add" (save "text" as a new note), "replace" (change the note that contains '
            '"old_text" to "text"), "remove" (delete the notes that contain "old_text"). target "memory" = durable '
            'facts and preferences (max 2200 characters); target "profile" = stable facts about the user (max 1375). '
            'Save only lasting facts and preferences, not procedures or secrets. ')
    if learning:
        text += ('Save on your own only when the system prompt learning rule asks you to; otherwise save only when '
                 'the user explicitly asks. ')
    else:
        text += 'Save only when the user explicitly asks you to; never save on your own. '
    return text + ('Never store secrets, API keys, passwords or one-off task details. Action "list" shows notes '
                   'saved earlier in this chat too.')


def _dynamic_description(name, enabled_names, learning=False):
    """Describe alternatives using only tools actually enabled in this request."""
    if name == 'web__http_request':
        has_search = 'search__web_search' in enabled_names
        has_browser = 'pc__browser' in enabled_names
        if has_search:
            priority = 'For a web search, use search__web_search first. '
        elif has_browser:
            priority = 'For a web search, use pc__browser action="search" first (Google by default). '
        else:
            priority = 'There is no web search tool available here. '
        blocked = ('Use pc__browser for interactive pages or when a site blocks plain HTTP. '
                   if has_browser else
                   'Search-engine result pages need JavaScript and often block direct HTTP. ')
        return (
            'Fetch one known URL or call an API directly, with explicit method, headers, cookies and body. '
            + priority + 'This tool is not a search engine and does not execute page JavaScript. ' + blocked +
            'Truncates cleanly at max_bytes when reading; pass format="readability" or extract="readability" for clean text.'
            + (' For large files use web__download.' if 'web__download' in enabled_names else '')
        )
    if name == 'autobrowser__open':
        alts = [t for t in ('pc__browser', 'search__web_search') if t in enabled_names]
        gate = (
            f"If a site returns server_blocked=true or a CAPTCHA, do not retry the blocked host here; use {' or '.join(alts)}."
            if alts
            else "If a site returns server_blocked=true or a CAPTCHA, do not retry the blocked host here; suggest the user open it directly."
        )
        snap = 'autobrowser__snapshot' if 'autobrowser__snapshot' in enabled_names else 'snapshot'
        return f'Open or navigate the autonomous browser; new_tab=true opens and activates a new tab (returns active_index). {gate} Get selectors with {snap} before click/fill.'
    if name == 'search__web_search':
        if 'search__web_visit' in enabled_names:
            return DESCRIPTIONS['search__web_search']
        return 'Use this first for a web search request. Returns a JSON list with title, link and snippet for each result.'
    if name == 'search__web_visit':
        return ('Read a public URL. Returns content, page_id, next_offset and has_more. Use it on relevant URLs '
                'instead of answering from snippets alone. Continue only as needed: same url/page_id, '
                'offset=next_offset. find_in_page focuses keywords.')
    if name == 'pc__browser':
        if 'search__web_search' in enabled_names:
            lead = 'For a web search, use search__web_search first. '
        else:
            lead = ('When the user asks for a web search, use this browser FIRST: action="search" with query '
                    '(Google by default; engine bing or duckduckgo optional). ')
            if 'web__http_request' in enabled_names:
                lead += 'Do not use web__http_request as a search engine. '
        return lead + DESCRIPTIONS['pc__browser']
    if name == 'pc__console':
        bg = ' For background jobs use pc__shell_run.' if 'pc__shell_run' in enabled_names else ''
        return ('Use the visible persistent terminal session; cwd and environment survive between calls. '
                f'Full-PC only; Light mode requires approval for each execution.{bg} Exit 0 only confirms the command completed.')
    if name == 'web__download':
        if 'autobrowser__browser_download' in enabled_names:
            return DESCRIPTIONS['web__download']
        return 'Stream a URL to a file atomically; returns path, bytes and sha256. No session cookies. Does not execute or validate the file.'
    if name == 'pc__shell_run':
        # What models trained on Linux transcripts get wrong in a Windows shell, said once up front
        # (the tool also notes or hints each of these when it happens).
        try:
            try:
                from mcp_options import options
            except ImportError:
                from agent.mcp_options import options
            limit = int(options('pc').get('command_timeout') or 60)
        except Exception:
            limit = 60
        fs_hint = '; use pc__fs_list/pc__fs_read for files' if ({'pc__fs_list', 'pc__fs_read'} <= enabled_names) else ''
        parts = [
            'Run a Windows cmd command (default) or shell="powershell"; not bash: no ls/cat/grep/which, quote with "double '
            'quotes" (single quotes are literal in cmd), %VAR% not $VAR, & or && between commands. No interactive input: pass '
            'flags such as -y. Several lines run as a script. Default time limit LIMIT s (timeout up to 300). With limited '
            'access it runs CMD built-ins plus Windows PowerShell (shell="powershell") and python inside the Windows '
            'process container, offline; background jobs need Full-PC accessFSHINT.'.replace('LIMIT', str(limit)).replace('FSHINT', fs_hint)
        ]
        if 'pc__job' in enabled_names:
            parts.append('For servers, watchers and long builds use background=true, then pc__job(action="wait", job_id=..., until="ready text").')
        elif 'pc__job_wait' in enabled_names:
            parts.append('For servers, watchers and long builds use background=true, then job_wait (until="ready text").')
        if 'pc__console' in enabled_names:
            parts.append('Each call starts in the working folder and cd/set are not kept; use console for a persistent session.')
        else:
            parts.append('Each call starts in the working folder and cd/set are not kept: chain with &&.')
        return ' '.join(parts)
    return DESCRIPTIONS[name]


def compact_tools(tools, learning=False):
    enabled_names = {((tool.get('function') or {}).get('name') or '') for tool in tools}
    output = []
    for tool in tools:
        item = copy.deepcopy(tool)
        fn = item.get('function') or {}
        name = fn.get('name')
        if 'parameters' in fn:
            fn['parameters'] = compact_schema(fn['parameters'])
        schema = fn.get('parameters') or {}
        props = schema.get('properties') or {}
        if name=='web__http_request':props.pop('download_dir',None)
        if name == 'memory__save':
            fn['description'] = _memory_save_description(learning)
        elif name in ('skills__skill', 'skills__save'):
            fn['description'] = _skills_description(name, learning)
        elif name in DESCRIPTIONS:
            orig_desc = str(fn.get('description') or '').strip()
            dyn_desc = _dynamic_description(name, enabled_names, learning)
            # Never shorten an existing MCP description when no dynamic routing adjustment applies.
            if name in ('web__http_request', 'pc__browser', 'autobrowser__open', 'web__download', 'pc__shell_run', 'search__web_search',
                        'search__web_visit', 'pc__console', 'pc__web_render'):
                fn['description'] = dyn_desc
            else:
                fn['description'] = orig_desc if len(orig_desc) > len(dyn_desc) else dyn_desc
            if name == 'search__web_search' and {'query', 'region', 'timelimit'} <= props.keys() and not set(schema.get('required') or []) - {'query'}:
                # The search server also carries an old URL-reader alias. Visit owns
                # reading/pagination in this agent, so preserve full search parameter schemas without 'url'.
                fn['parameters'] = {'type': 'object', 'properties': {
                    k: copy.deepcopy(props[k]) for k in ('query', 'region', 'timelimit') if k in props
                }, 'required': ['query']}
                # The server's own description (which said "timelimit: d/w/m/y") is replaced above, and the bare
                # string left models guessing values such as "10s" that the server refuses.
                fn['parameters']['properties']['timelimit'] = {
                    'type': 'string', 'enum': ['d', 'w', 'm', 'y'],
                    'description': 'Only results from the past day, week, month or year; omit for any date.'}
                fn['parameters']['properties']['region'] = {
                    'type': 'string', 'description': 'Results region, e.g. wt-wt (global), us-en, es-es; omit for the default.'}
        if name == 'pc__shell_run':
            background = props.get('background')
            if isinstance(background, dict):
                background['description'] = 'Start without waiting (Full-PC access only).'
        output.append(item)
    return output

def check_search_arguments(name, args, allowed=None):
    """The legacy search->visit alias must not bypass the separate Visit switch."""
    if name in ('search__web_search', 'duckduckgo__web_search'):
        if any(key not in ('query', 'region', 'timelimit') for key in args):
            can_visit = allowed is None or ('search__web_visit' in allowed)
            hint = ' Use search__web_visit to read URLs.' if can_visit else ''
            raise ValueError('web_search accepts query, region, timelimit.' + hint)
        if not isinstance(args.get('query'), str) or not args['query'].strip():
            raise ValueError('web_search requires a nonempty query.')


def _matches_kind(value, kind):
    if kind == 'string': return isinstance(value, str)
    if kind == 'integer': return type(value) is int
    if kind == 'number': return type(value) in (int, float)
    if kind == 'boolean': return type(value) is bool
    if kind == 'object': return isinstance(value, dict)
    if kind == 'array': return isinstance(value, list)
    if kind == 'null': return value is None
    return True


def _parse_int_text(value):
    text = value.strip()
    digits = text[1:] if text[:1] in '+-' else text
    return int(text) if digits.isascii() and digits.isdigit() else None


def _parse_number_text(value):
    text = value.strip().lower()
    if text in ('nan', 'inf', '+inf', '-inf', 'infinity', '+infinity', '-infinity'):
        return None
    try:
        parsed = float(value.strip())
    except ValueError:
        return None
    return parsed if parsed == parsed and abs(parsed) != float('inf') else None


def _schema_types(field):
    branches = [b for b in (field.get('anyOf') or field.get('oneOf') or ()) if isinstance(b, dict)]
    raw_types = []
    for src in [field, *branches]:
        t = src.get('type')
        if isinstance(t, str):
            raw_types.append(t)
        elif isinstance(t, list):
            raw_types.extend(t)
    return list(dict.fromkeys(raw_types)), branches


# PC tool arguments had Spanish names until the model-facing text was made English. A model that copies an older
# call from its history still means the same thing: its argument names are mapped instead of refused.
LEGACY_ARGUMENTS = {
    'pc__fs_read': {'linea': 'line', 'hasta': 'end_line'},
    'pc__fs_copy': {'desde': 'source', 'destino': 'destination', 'linea': 'line', 'hasta': 'end_line',
                    'ancla': 'anchor', 'modo': 'mode', 'cortar': 'cut'},
    'pc__web_render': {'espera_ms': 'wait_ms', 'pintura': 'sample_pixels'},
}
LEGACY_COPY_MODES = {'nuevo': 'new', 'pegar_antes': 'insert_before', 'pegar_despues': 'insert_after', 'reemplazar': 'replace'}


def modern_tool_arguments(name, args):
    """`args` with the older PC argument names (and fs_copy modes) under their current names, in place."""
    names = LEGACY_ARGUMENTS.get(name)
    if not names or not isinstance(args, dict):
        return args
    for old, new in names.items():
        if old in args:
            value = args.pop(old)
            if new not in args or args[new] is None:
                args[new] = value
    if name == 'pc__fs_read':
        # Older reads asked for a count of lines or a character offset: a count becomes the last line, and an
        # offset or size (no longer offered) is dropped, so the call reads the whole file instead of failing.
        count = args.pop('lines', None)
        if count is None:
            count = args.pop('ventana', None)
        else:
            args.pop('ventana', None)
        if count is not None and args.get('end_line') is None:
            try:
                raw_line = args.get('line')
                start_line = 1 if raw_line is None else int(raw_line)
                args['end_line'] = start_line + int(count) - 1
            except (TypeError, ValueError):
                pass
        for gone in ('offset', 'max_chars', 'all'):
            args.pop(gone, None)
    if name == 'pc__fs_copy' and args.get('mode') in LEGACY_COPY_MODES:
        args['mode'] = LEGACY_COPY_MODES[args['mode']]
    return args


def _shown(value):
    """A wrong value as the model sent it, short, so the error says what to change."""
    kind = {str: 'text', bool: 'boolean', int: 'integer', float: 'number', list: 'array', dict: 'object'}.get(type(value), 'null' if value is None else type(value).__name__)
    text = repr(value)
    return '%s %s' % (kind, text if len(text) <= 60 else text[:57] + '...')


def validate_tool_arguments(schema, args, strict=True):
    """Check the flat contracts used by the local MCPs before any side effects."""
    if not isinstance(args, dict):
        raise ValueError('Tool arguments must be a JSON object.')
    properties = schema.get('properties')
    if not isinstance(properties, dict):
        return
    for key in list(args):
        if key not in properties:
            if strict or schema.get('additionalProperties') is False:
                allowed = ', '.join(sorted(properties))
                raise ValueError(f'Unknown argument: {key}. Allowed arguments: {allowed}.')
    required = set(schema.get('required') or ())
    for key in [k for k, v in args.items() if v is None and k not in required and k in properties]:
        # An optional argument sent as null is the same as leaving it out (its default applies). The schema the
        # model sees no longer lists "null" (lean_tools), and small models still copy "find_in_page": null.
        del args[key]
    for key in required:
        if key not in args:
            raise ValueError(f'Missing required argument: {key}.')
    for key, value in list(args.items()):
        if key not in properties:
            continue
        field = properties[key]
        if not isinstance(field, dict):
            continue
        kinds, branches = _schema_types(field)
        # Coerce common 4B/8B stringified scalars/JSON when the parameter does not accept strings.
        if isinstance(value, str) and kinds and 'string' not in kinds:
            stripped = value.strip()
            if 'boolean' in kinds and stripped.lower() in ('true', 'false'):
                value = stripped.lower() == 'true'
                args[key] = value
            elif 'integer' in kinds and _parse_int_text(value) is not None:
                value = _parse_int_text(value)
                args[key] = value
            elif 'number' in kinds and _parse_number_text(value) is not None:
                value = _parse_number_text(value)
                args[key] = value
            elif 'object' in kinds and stripped.startswith('{'):
                try:
                    parsed = __import__('json').loads(stripped)
                    if isinstance(parsed, dict):
                        value = parsed
                        args[key] = value
                except ValueError:
                    pass
            elif 'array' in kinds and stripped.startswith('['):
                try:
                    parsed = __import__('json').loads(stripped)
                    if isinstance(parsed, list):
                        value = parsed
                        args[key] = value
                except ValueError:
                    pass
        if kinds and not any(_matches_kind(value, kind) for kind in kinds):
            raise ValueError(f'Argument {key}: expected {" or ".join(kinds)}, got {_shown(value)}.')
        if 'enum' in field and value not in field['enum']:
            opts = ', '.join(repr(item) for item in field['enum'])
            raise ValueError(f'Argument {key}: invalid value {value!r}; expected one of: {opts}.')
        matched_branch = None
        if branches:
            for branch in branches:
                bt = branch.get('type')
                bt_list = [bt] if isinstance(bt, str) else (bt or ())
                if not bt_list or any(_matches_kind(value, kind) for kind in bt_list):
                    matched_branch = branch
                    if 'enum' in branch and value not in branch['enum']:
                        continue
                    break
            if matched_branch and 'enum' in matched_branch and value not in matched_branch['enum']:
                opts = ', '.join(repr(item) for item in matched_branch['enum'])
                raise ValueError(f'Argument {key}: invalid value {value!r}; expected one of: {opts}.')
        num_schema = matched_branch if matched_branch and ('minimum' in matched_branch or 'maximum' in matched_branch) else field
        if type(value) in (int, float):
            if 'minimum' in num_schema and value < num_schema['minimum']:
                raise ValueError(f'Argument {key}: {value} is below the minimum {num_schema["minimum"]}.')
            if 'maximum' in num_schema and value > num_schema['maximum']:
                raise ValueError(f'Argument {key}: {value} is above the maximum {num_schema["maximum"]}.')
        if isinstance(value, list):
            items_schema = (matched_branch.get('items') if matched_branch else None) or field.get('items')
            if isinstance(items_schema, dict) and isinstance(items_schema.get('type'), str):
                item_kind = items_schema['type']
                for idx, item in enumerate(value):
                    if not _matches_kind(item, item_kind):
                        raise ValueError(f'Argument {key}[{idx}]: expected {item_kind}, got {_shown(item)}.')


# The path rule every file tool used to repeat in its own "path" description (six to seven times a
# request, twice with the sandbox note): tool_rule now says it once for all of them.
_PATH_BOILERPLATE = re.compile(r'Relative to the working folder(?: \(default \.\))?(?: \(e\.g\. [^)]*\))?, or an absolute PC path '
                               r'when Full-PC access is enabled\.\s*')


def _lean_schema(schema):
    """Drop what tells the model nothing: generated titles, null defaults, nullable twins of a type,
    empty required lists and the repeated path sentence. Every instruction and constraint stays."""
    if isinstance(schema, list):
        return [_lean_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    out = {}
    for key, value in schema.items():
        if key in ('default', 'enum', 'const', 'examples') and value is not None:
            out[key] = copy.deepcopy(value)                  # a value, not a schema: left exactly as it is
            continue
        if key == 'title' and isinstance(value, str):
            continue
        if key == 'default' and value is None:
            continue
        if key == 'required' and value == []:
            continue
        if key == 'properties' and isinstance(value, dict):
            out[key] = {name: _lean_schema(child) for name, child in value.items()}
            continue
        out[key] = _lean_schema(value)
    if out.get('additionalProperties') is True:              # JSON Schema's default
        del out['additionalProperties']
    if out.get('items') == {}:                               # any item: the default
        del out['items']
    variants = out.get('anyOf')
    if isinstance(variants, list):
        kept = [v for v in variants if v != {'type': 'null'}]
        if len(kept) == 1 and isinstance(kept[0], dict) and not (set(kept[0]) & set(out) - {'anyOf'}):
            del out['anyOf']
            out.update(kept[0])                              # optional, so the null variant said nothing
        elif kept and len(kept) < len(variants):
            out['anyOf'] = kept
    kind = out.get('type')
    if isinstance(kind, list) and 'null' in kind and len(kind) == 2:
        out['type'] = next(t for t in kind if t != 'null')      # optional already says "may be absent"
    if isinstance(out.get('description'), str):
        text = _PATH_BOILERPLATE.sub('', out['description']).strip()
        if text:
            out['description'] = text
        else:
            del out['description']
    return out


def lean_tools(tools):
    """Same tools, same instructions, fewer tokens: applied in every agent mode and access level."""
    lean = []
    for tool in tools:
        item = copy.deepcopy(tool)
        fn = item.get('function') or {}
        if isinstance(fn.get('parameters'), dict):
            fn['parameters'] = _lean_schema(fn['parameters'])
            fn['parameters'].setdefault('type', 'object')
        lean.append(item)
    return lean
