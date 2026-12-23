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
    'pc__fs_edit': 'Replace exact blocks in an existing file: one old_text/new_text, or edits=[{old_text,new_text},...] (up to 12 per call; all or nothing). old_text must match verbatim and appear once, else widen it or set all=true. fs_write creates.',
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
    'pc__web_render': 'Execute HTML and report runtime errors, log output, visible text and available scene diagnostics. The path may include ?query and #fragment. In Sandbox the headless renderer runs inside the Windows process container (network blocked, workspace files only); in Full-PC it runs normally. Timeouts are inconclusive. No reported errors does not prove correct visuals, interactions or requirements.',
    'pc__shell_run': 'Run a Windows cmd command (not bash: no ls/cat/which). With limited access it runs CMD built-ins plus Windows PowerShell (shell="powershell") and python inside the Windows process container, offline; background jobs need Full-PC access. Use fs_list/fs_read for files. background=true starts a job for pc__job(action="wait|status|list|stop"). Environment is not kept between calls; use console for a persistent session.',
    'pc__job': 'Manage background jobs from shell_run(background=true). action: wait (for finish or until="ready text"), status (new output), list (all jobs), stop (kill job).',
    'admin__admin': 'Manage or run commands in the elevated Administrator session (auto-starts Windows UAC once on first run/start). action: run (needs command), status, start, stop.',
    'computer__window': 'Manage desktop windows. action="list": list open windows; action="focus": bring window matching title_contains to foreground.',
    'computer__mouse': 'Mouse control in physical screen pixels (from computer__screen_capture). action: click (x, y, button, clicks), move (x, y), scroll (amount: positive up, negative down).',
    'computer__keyboard': 'Type text or press keys in the focused window. action="type" (text) or action="key" (keys like Enter, Tab, Ctrl+L).',
    'skills__skill': 'List, view, or save reusable skills (procedures for recurring tasks). action="list"; action="view" (needs name); action="save" (needs name, content, optional one-line description): use it when the user asks you to remember how to do something or teaches a process; never save on your own otherwise.',
    'pc__sys_info': 'Exact CPU model, OS, RAM, disks and GPU.',
    'pc__browser': 'Visible V-Agent browser; works with panel closed. Actions: open|navigate (url; new_tab, tab_index; local: workspace policy), search (query; google|bing|duckduckgo) [queries[], tab: all|images|news|videos], open_tabs (urls[]), read_tabs (tab_indices[]), tabs (list|new|switch|close; tab_index, url), snapshot, text, scroll (down|up|top|bottom), click|fill (selector), press (key), eval (script), upload (selector, paths), back, forward, reload, release, close. Use tab_index for any tab; open_tabs/read_tabs/queries[] run tabs in parallel with === TAB === blocks. snapshot: clean text, modals, selectors, absolute link URLs, auto-handled JS dialogs. Follow links, then snapshot. Search results may redirect: click selector, use final url in reply; never decode redirects with eval. On CAPTCHA, switch engine/ask user. Agent keeps control until turn end; closing panel does not release it. Done: release (panel stays) or close (hides and releases). eval only for specific advanced extraction.',
    'pc__console': 'Use the visible persistent shell session; cwd and environment survive between calls. Full-PC only; Light mode requires approval for each execution. For background jobs use shell_run. Exit 0 only confirms the command completed.',
}

# Concise model-facing contracts. Every rule, limit and cross-tool preference
# from the original server descriptions is kept; only wording and punctuation
# that cost tokens without adding information are condensed.
DESCRIPTIONS.update({
    'pc__file_history': (
        "List previous versions of a file or restore one. Omit revision to list versions. "
        "Pass revision to restore path in place. Add destination to save that revision "
        "elsewhere without changing path or losing current changes."),
    'pc__code_check': (
        "Check a file without running it (omit check and run). Returns JSON with syntax and static-analysis "
        "results. ok=false means a real checker found errors. ok=null means languages without a compiler "
        "here got only a generic syntax read, advisory. Python checks undefined names, unused imports and "
        "missing modules. HTML/CSS/JS also report missing local files and page IDs scripts look up that the "
        "page lacks. Passing syntax or one check does not prove completion. For a directory pass only path "
        "to list its checks without running them. Pass run=true with a check ID to run one, full-PC only."),
    'pc__draft_resume': (
        "Resume the latest saved draft (drafts/) in this conversation. No arguments. Restores a "
        "readable path (recuperados/...) with tail preview and no code regeneration. Finish fast "
        "with fs_copy(source=..., destination=..., mode=\"new\") then fs_edit. Never read drafts/ "
        "directly with fs_read."),
    'search__web_search': (
        "Use this first for web search. Returns a JSON list with title, link and snippet. When "
        "results look relevant, read the 1-3 best URLs with search__web_visit before answering. "
        "Snippets may be stale or incomplete."),
    'search__web_visit': (
        "Read a public URL. Returns content, page_id, next_offset and has_more. Use it on relevant "
        "URLs instead of answering from snippets alone. Continue only if needed, with same url or "
        "page_id and offset=next_offset. find_in_page focuses keywords."),
    'pc__fs_list': (
        "List a directory. \".\" is the working folder. Accepts relative or absolute directory paths."),
    'pc__fs_read': (
        "Read a UTF-8 text file numbered by line. Relative or absolute path, or fs_list for "
        "directories. Only path returns the whole file. For one block, e.g. the part you will edit, "
        "pass line and end_line. Also reads saved outputs/ files."),
    'pc__doc_read': (
        "Extract text, tables and metadata from PDF, Word (.docx), Excel (.xlsx), PowerPoint "
        "(.pptx), OpenDocument, EPUB, RTF, HTML, XML and CSV."),
    'pc__fs_write': (
        "Create or overwrite a UTF-8 file (relative or absolute path). Creates parent directories."),
    'pc__fs_edit': (
        "Replace exact blocks in an existing file with one old_text/new_text pair or "
        "edits=[{old_text,new_text},...], up to 12 per call, all or nothing. old_text must match "
        "verbatim and appear once. Else widen it or set all=true. fs_write creates."),
    'pc__fs_copy': (
        "Copy or move selected text lines (UTF-8) between files without retyping. To copy or move "
        "whole files or directories unchanged, prefer fs_manage. mode new creates or replaces destination. "
        "insert_before and insert_after insert around anchor. replace replaces anchor. cut=true "
        "moves lines. Omit line and end_line for all lines."),
    'pc__fs_search': (
        "Search files under path by glob and/or text/regex. Default path is \".\", any directory with "
        "Full-PC. Skips binaries and symlinks. Returns bounded path and line matches."),
    'pc__fs_manage': (
        "Create, delete, move, rename, copy or inspect whole files and directories, text or binary. "
        "Set action to copy or move and pass path and destination. overwrite=true replaces an existing file. "
        "Non-empty directory delete or copy requires recursive=true. For partial line edits or "
        "pastes use fs_edit or fs_copy."),
    'pc__web_render': (
        "Execute HTML. Reports runtime errors, log output, visible text and scene diagnostics. Path "
        "may include ?query and #fragment. In Sandbox the headless renderer runs inside the Windows "
        "process container, network blocked, workspace files only. In Full-PC it runs normally. "
        "Timeouts are inconclusive. No reported errors does not prove correct visuals, interactions "
        "or requirements."),
    'pc__shell_run': (
        "Run a Windows cmd command by default or shell=\"powershell\". Not bash. No ls, cat, grep or "
        "which. Cmd quoting uses double quotes, single quotes are literal. Use %VAR% not $VAR, & or "
        "&& between commands. No interactive input. Pass flags like -y. Multiple lines run as a "
        "script. Timeout 60 s default, max 300. With limited access it runs CMD built-ins, Windows "
        "PowerShell and python inside the Windows process container, offline. Background jobs need "
        "Full-PC. Use pc__fs_list or pc__fs_read for files. For servers, watchers and long builds "
        "use background=true, then pc__job(action=\"wait\", job_id=..., until=\"ready text\"). Each "
        "call starts in the working folder. cd/set are not kept. Use pc__console for a persistent "
        "session."),
    'pc__job': (
        "Manage background jobs from shell_run(background=true). wait waits for finish or "
        "until='ready text'. status reads new output without waiting. list lists all jobs. stop "
        "terminates a job."),
    'pc__project_map': (
        "List project files and key symbols on demand, without reading whole files into context."),
    'pc__console': (
        "Use the visible persistent terminal session. Working directory and environment survive "
        "between calls. Full-PC only. Light mode requires approval for each execution. Exit 0 only "
        "confirms completion."),
    'pc__browser': (
        "Visible V-Agent browser, works with panel closed. Use actions open or navigate (url, new_tab, "
        "tab_index), search (query, engine, queries, tab), open_tabs (urls), read_tabs "
        "(tab_indices), tabs (tab_action, url, tab_index), snapshot, text, scroll (direction), click or "
        "fill (selector), press (key), eval (script), upload (selector, paths), back, forward, reload, "
        "release, close. Local URLs follow workspace policy. Use tab_index for any tab. open_tabs, "
        "read_tabs and queries[] run in parallel with === TAB === blocks. snapshot gives clean text, "
        "modals, selectors, absolute link URLs, auto-handled JS dialogs. Follow links, then snapshot. "
        "Search results may redirect. Click selector, report final url in reply, never decode redirects "
        "with eval. On CAPTCHA, switch engine or ask user. Agent keeps control until turn end. Closing "
        "the panel does not release it. End with release (panel stays) or close (hides and releases). "
        "eval only for specific advanced extraction."),
    'web__http_request': (
        "Fetch one URL or call an API directly with explicit method, headers, cookies and body. Not "
        "a search engine. Does not execute page JavaScript. Reading truncates cleanly at max_bytes. "
        "format=\"readability\" or extract=\"readability\" gives clean text. For large files use "
        "web__download."),
    'web__download': (
        "Stream a URL to a file atomically. Returns path, bytes and sha256. No session cookies, "
        "execution or validation."),
    'admin__admin': (
        "Manage or run commands in the elevated Administrator session. Windows UAC appears once on "
        "first run or start."),
    'computer__screen_capture': (
        "Capture the full desktop as PNG (saved under data/screenshots) and return the active "
        "window and the OCR text, each line followed by [x,y], the screen point at its centre to "
        "use with computer__mouse(action='click')."),
    'computer__ocr_image': (
        "Run Windows OCR on an existing PNG/JPEG and return its text, each line followed by [x,y] "
        "in image pixels."),
    'computer__window': (
        "Manage desktop windows. list lists open windows. focus brings a window matching "
        "title_contains to foreground."),
    'computer__mouse': (
        "Control the desktop mouse in physical screen pixels from computer__screen_capture OCR "
        "[x,y]. click clicks x,y with button and clicks. move moves to x,y. scroll turns the wheel "
        "by amount, positive up, negative down, e.g. 120 or -120."),
    'computer__keyboard': (
        "Type Unicode text or press a shortcut in the focused window. type types text verbatim. key "
        "presses a key or combo, e.g. Enter, Tab, Ctrl+L, Alt+F4."),
    'hf__hf_account': (
        "Read the authenticated HF username and organizations. Never returns tokens."),
    'hf__hf_cli': (
        "Official HF CLI for repos, models, datasets, Spaces, collections and discussions. args omit "
        "hf. Use --help for exact syntax. Use hf__hf_transfer for local uploads/downloads. Never use "
        "auth/token/login/logout."),
    'hf__hf_transfer': (
        "Upload/download HF files or folders. path is a conversation-relative local source or "
        "destination. Full-PC permits other paths. filename sets the remote repo file or folder path "
        "for download or upload."),
    'memory__search_sessions': (
        "Search past conversations by words (full text). Use ONLY when the user explicitly asks to "
        "recall an earlier conversation, e.g. \"what did we say...\". Never for greetings, identity "
        "questions or ordinary requests. Returns id, title, timestamp and a snippet. Read with "
        "memory__read_session before answering."),
    'memory__read_session': (
        "Read a past conversation found by memory__search_sessions only when the user asked about "
        "that earlier conversation. Returns messages with roles, up to about 16000 characters."),
})

# Parameter prose for the tools whose field labels carry most of the schema cost.
# Names, types, defaults, enums, limits and required lists stay untouched.
PARAMETER_DESCRIPTIONS = {
    'pc__browser': {
        'action': "open or navigate (url), search (query), open_tabs (urls), read_tabs (tab_indices), tabs (tab_action), snapshot, text, scroll (direction), click or fill (selector), press (key), eval (script), upload (selector, paths), back, forward, reload, release or close.",
        'url': "URL or local path for open, navigate or tabs new. Workspace policy applies.",
        'urls': "For open_tabs. Runs parallel. 2-6 is faster with less context.",
        'queries': "For search. One per parallel tab. 2-4 is faster.",
        'new_tab': "Open in new tab instead of the active tab (open, navigate, search).",
        'tab_action': "For tabs. list, new, switch, close. Optional url or tab_index.",
        'tab_index': "0-based tab index. Works with any tab action.",
        'tab_indices': "For read_tabs. 0-based. Omit for all loaded tabs.",
        'mode': "text (default), snapshot (selectors), none (open_tabs only).",
        'query': "Search query. Not a URL.",
        'engine': "google (default), bing, duckduckgo.",
        'tab': "all (default), images, news, videos.",
        'direction': "down (default), up, top, bottom.",
        'selector': "CSS selector, usually from snapshot.",
        'text': "Fill value, visible <select> label, or 'true'/'false' for checkbox/radio.",
        'paths': "Upload files. Relative or absolute with Full-PC.",
        'key': "Key for press, e.g. Enter.",
        'script': "JavaScript expression for eval.",
        'timeout': "Seconds, default 40.",
    },
    'pc__fs_edit': {
        'path': "File to change. Relative to the working folder, or absolute with Full-PC.",
        'old_text': "Exact existing text to replace.",
        'new_text': "Replacement. Empty deletes.",
        'all': "Replace every match. Default false.",
        'edits': "Atomic replacements, at most 12 per call.",
    },
    'pc__fs_read': {
        'path': "Must be a file. Relative to the working folder, or absolute with Full-PC. Use fs_list for directories.",
        'line': "First line, 1-based. Omit both line and end_line for the whole file.",
        'end_line': "Last line, inclusive. Default end of file.",
    },
    'pc__fs_write': {
        'path': "File to create or overwrite. Relative to the working folder, or absolute with Full-PC.",
        'content': "UTF-8 text.",
    },
    'pc__fs_list': {
        'path': "Directory to list. Default '.'. Relative to the working folder, or absolute with Full-PC.",
    },
    'pc__doc_read': {
        'path': "Document to extract. Relative to the working folder, or absolute with Full-PC.",
        'pages': "1-based page, slide or sheet range, e.g. '1-5' or '1,3,6'.",
        'mode': "Extraction format override.",
        'offset': "Starting character offset. Default 0.",
        'max_chars': "Max characters. 0 unlimited. Omit to use MCP Options.",
    },
    'pc__fs_manage': {
        'action': "mkdir, delete, move, copy or stat. move and copy need path and destination.",
        'path': "File or directory to act on. Relative to the working folder, or absolute with Full-PC.",
        'destination': "Target for move or copy.",
        'recursive': "Required for non-empty directory delete or copy.",
        'overwrite': "Replace existing file.",
    },
    'pc__fs_search': {
        'path': "Directory or file. Default '.'",
        'glob': "e.g. **/*.py. Default **/*.",
        'contains': "Literal text or regex in text files.",
        'regex': "contains is a regex.",
        'case_sensitive': "Default false.",
        'max_results': "Default 80.",
        'max_file_bytes': "Skip larger files. Default 2 MB.",
    },
    'pc__code_check': {
        'path': "File or directory to check. Relative to the working folder, or absolute with Full-PC.",
        'check': "Check ID from a directory listing. With run=true, runs that project check.",
        'run': "Run the check instead of only reading it. Full-PC only.",
        'timeout': "Seconds for a run. Default set by the project.",
    },
    'pc__file_history': {
        'path': "File whose saved versions to list or restore. Relative to the working folder, or absolute with Full-PC.",
        'revision': "Version id to restore in place.",
        'destination': "Restored copy path. Leaves path unchanged (e.g. copy_2.html).",
    },
    'pc__project_map': {
        'path': "Directory to map. Default '.'. Relative to the working folder, or absolute with Full-PC.",
    },
    'pc__web_render': {
        'path': "HTML file to run. Relative to the working folder, or absolute with Full-PC. May include ?query and #fragment.",
        'wait_ms': "Default 2200 ms.",
        'sample_pixels': "Sample canvas pixels. Slower.",
        'diagnostics': "Scene geometry and transforms. Default true.",
    },
    'hf__hf_transfer': {
        'action': "download or upload.",
        'repo_id': "Remote repository, e.g. owner/name. Required.",
        'path': "Local source or destination, relative to the conversation or absolute with Full-PC.",
        'filename': "Remote file or folder path in the repository.",
        'repo_type': "model (default), dataset or space.",
        'revision': "Branch, tag or commit. Default main.",
        'message': "Commit message for upload.",
    },
    'hf__hf_cli': {
        'args': "CLI arguments as an array without the leading hf, e.g. [\"repo\", \"info\", \"owner/name\"].",
        'timeout': "Seconds before cancelling.",
    },
    'computer__ocr_image': {
        'path': "PNG or JPEG to read. Relative to the working folder, or absolute with Full-PC.",
    },
    'search__web_visit': {
        'url': "Public HTTP(S) URL to read.",
        'find_in_page': "Optional keyword or phrase to focus. Only matching sections are returned.",
        'offset': "Character offset for pagination. Default 0.",
        'page_id': "Opaque page id returned by a previous call on the same URL and focus.",
    },
    'search__web_search': {
        'query': "Search words. Required unless repeating a result by url.",
        'url': "Optional direct URL to read instead of searching.",
        'find_in_page': "Optional keyword or phrase to focus on the page.",
        'offset': "Character offset for a page read. Default 0.",
        'page_id': "Page id from a previous read of the same URL and focus.",
    },
    'web__http_request': {
        'url': "Target URL.",
        'method': "HTTP method. Default GET.",
        'headers': "Optional HTTP headers.",
        'body': "Optional request body text.",
        'timeout': "Seconds before cancelling.",
        'max_bytes': "Maximum response size. Default uses settings.",
        'allow_redirects': "Follow redirects. Default true.",
        'allow_private': "Allow private/local addresses (Full-PC only).",
        'format': "Response format override.",
        'extract': "Extract readable content instead of raw response.",
        'save_path': "Optional file to save the response to.",
    },
    'web__download': {
        'url': "File URL to download.",
        'path': "Local destination file.",
        'headers': "Optional HTTP headers.",
        'timeout': "Seconds before cancelling.",
        'max_bytes': "Maximum download size.",
        'allow_private': "Allow private/local addresses (Full-PC only).",
    },
    'memory__save': {
        'action': "list, add, replace or remove.",
        'target': "memory for lasting facts, profile for the user. Default memory.",
        'text': "Note text for add/replace.",
        'old_text': "Exact existing note text for replace/remove.",
    },
    'memory__search_sessions': {
        'query': "Words to search for in past conversations.",
        'limit': "Maximum results. Default from settings.",
    },
    'memory__read_session': {
        'id': "Conversation id from memory__search_sessions.",
        'max_chars': "Maximum characters to return.",
    },
    'skills__skill': {
        'action': "list, view or save.",
        'name': "Lowercase skill name, e.g. \"release-checklist\". Required for view/save.",
        'description': "One-line summary. Optional for save.",
        'content': "Markdown procedure steps. Required for save.",
    },
    'agent__plan': {
        'todos': "Complete ordered array of objects with content and status (pending, in_progress, completed). At most one in_progress.",
    },
    'agent__goal': {
        'goal': "Concrete objective. Required for set.",
    },
    'agent__schedule': {
        'name': "Short task name, up to 80 characters.",
        'prompt': "Instructions sent to the agent on each run.",
        'daily_at': "Daily local time in HH:MM format.",
        'every_minutes': "Repeat interval in minutes (5-1440), for recurring tasks.",
        'action': "list, create, update, delete, enable, disable or run.",
    },
    'pc__shell_run': {
        'timeout': "Seconds. Omit to use user settings.",
        'background': "Start without waiting (Full-PC access only).",
    },
    'pc__console': {
        'command': "Command. May span lines.",
        'timeout': "Seconds. Default 90.",
    },
    'pc__job': {
        'action': "wait (default), status, list or stop.",
        'job_id': "Job ID from shell_run. Required for wait, status and stop.",
        'timeout': "For wait, seconds. Default 60.",
        'until': "For wait, stop when new output contains this text, e.g. 'ready'.",
    },
    'admin__admin': {
        'action': "run command, status checks helper, start opens UAC early, stop closes session.",
        'command': "Required for run.",
        'shell': "For run, powershell or cmd.",
        'timeout': "For run, seconds, 1-3600.",
        'cwd': "Optional working directory for run.",
    },
    'computer__window': {
        'action': "list open windows, or focus by title_contains.",
        'title_contains': "Window title substring. Required for focus.",
        'limit': "Max windows to list.",
    },
    'computer__keyboard': {
        'action': "type types text verbatim, or key for a shortcut.",
        'text': "Text to type verbatim. Required for type.",
        'keys': "Required for key, e.g. Enter, Tab, Ctrl+L, Alt+F4.",
    },
    'computer__mouse': {
        'action': "click, move or scroll.",
        'x': "Physical pixel X. Required for click/move.",
        'y': "Physical pixel Y. Required for click/move.",
        'button': "For click.",
        'clicks': "1-3, default 1.",
        'amount': "Wheel scroll delta. Required for scroll. Positive up, negative down, e.g. 120 or -120.",
    },
}
_HOST_ONLY_PROPERTIES = ('pc_access_key', 'pc_workspace', '_pc_access_key', '_pc_workspace', 'download_dir')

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
        text = ('List, view or save reusable skills for recurring tasks. action list shows them. view needs '
                'name. save needs name, content and optional one-line description. Use when the user asks '
                'to remember how to do something or teaches a process')
        if learning:
            text += ', or when the system prompt learning rule asks you to save a reusable procedure'
        return text + '. Never save on your own otherwise.'
    text = ('Create or update a skill: a reusable procedure worth keeping for future chats (a checklist, the steps '
            'for a recurring task, a house style). Use it when the user asks you to remember how to do something or '
            'teaches a process')
    if learning:
        text += ', or when the system prompt learning rule asks you to save a reusable procedure'
    return (text + '. Otherwise never save on your own. name is short and lowercase (e.g. "release-checklist"). '
            'description is one line. content is the procedure in Markdown.')


def _memory_save_description(learning):
    text = ('Read or update the assistant\'s long-term notes, shared by every chat. "list" shows saved '
            'notes with ids and limits. "add" saves "text" as a new note. "replace" changes a note '
            'containing "old_text" to "text". "remove" deletes notes containing "old_text". '
            'target "memory" holds durable facts and preferences (max 2200 characters). '
            'target "profile" holds stable user facts (max 1375 characters). '
            'Save only lasting facts and preferences, not procedures or secrets. ')
    if learning:
        text += ('Save on your own only if the system prompt learning rule asks. Otherwise save only on '
                 'explicit user request. ')
    else:
        text += 'Save only on explicit user request. Never save on your own. '
    return text + ('Never store secrets, API keys, passwords or one-off task details. '
                   '"list" also shows notes saved earlier in this chat too.')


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
            'Fetch one known URL or call an API directly with explicit method, headers, cookies and body. '
            + priority + 'This tool is not a search engine. It does not execute page JavaScript. ' + blocked +
            'Reading truncates cleanly at max_bytes. Pass format="readability" or '
            'extract="readability" for clean text.'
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
        return DESCRIPTIONS['search__web_visit']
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
        return DESCRIPTIONS['pc__console'] + bg
    if name == 'web__download':
        if 'autobrowser__browser_download' in enabled_names:
            return DESCRIPTIONS['web__download']
        return DESCRIPTIONS['web__download']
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
        fs_hint = (' Use pc__fs_list or pc__fs_read for files.'
                   if {'pc__fs_list', 'pc__fs_read'} <= enabled_names else '')
        parts = [
            'Run a Windows cmd command by default or shell="powershell". Not bash. No ls, cat, grep or which. '
            'Cmd quoting uses double quotes, single quotes are literal. Use %VAR% not $VAR, & or && between '
            'commands. No interactive input. Pass flags like -y. Multiple lines run as a script. Timeout '
            'LIMIT s default, max 300. With limited access it runs CMD built-ins, Windows PowerShell and '
            'python inside the Windows process container, offline. Background jobs need Full-PC access.'
            + fs_hint
        ]
        parts[0] = parts[0].replace('LIMIT', str(limit))
        if 'pc__job' in enabled_names:
            parts.append('For servers, watchers and long builds use background=true, then pc__job(action="wait", job_id=..., until="ready text").')
        elif 'pc__job_wait' in enabled_names:
            parts.append('For servers, watchers and long builds, use background=true then job_wait(until="ready text").')
        if 'pc__console' in enabled_names:
            parts.append('Each call starts in the working folder. cd/set are not kept. Use pc__console for a persistent session.')
        else:
            parts.append('Each call starts in the working folder. cd/set are not kept, so chain commands with &&.')
        return ' '.join(parts)
    return DESCRIPTIONS[name]


def _strip_field_periods(value):
    """Field labels are sentence fragments, so a trailing period costs a token and adds nothing."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key == 'description' and isinstance(item, str) and item.endswith('.') and not item.endswith('..'):
                value[key] = item[:-1]
            else:
                _strip_field_periods(item)
    elif isinstance(value, list):
        for item in value:
            _strip_field_periods(item)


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
        for hidden in _HOST_ONLY_PROPERTIES:
            props.pop(hidden, None)
        required = schema.get('required')
        if isinstance(required, list):
            required[:] = [key for key in required if key not in _HOST_ONLY_PROPERTIES]
        if name == 'memory__save':
            fn['description'] = _memory_save_description(learning)
        elif name in ('skills__skill', 'skills__save'):
            fn['description'] = _skills_description(name, learning)
        elif name in DESCRIPTIONS:
            fn['description'] = _dynamic_description(name, enabled_names, learning)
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
                    'description': 'Only results from the past day, week, month or year. Omit for any date.'}
                fn['parameters']['properties']['region'] = {
                    'type': 'string', 'description': 'Results region, e.g. wt-wt (global), us-en, es-es. Omit for the default.'}
                schema = fn['parameters']
                props = schema.get('properties') or {}
        if name == 'pc__shell_run':
            background = props.get('background')
            if isinstance(background, dict):
                background['description'] = 'Start without waiting (Full-PC access only).'
        for prop, text in PARAMETER_DESCRIPTIONS.get(name, {}).items():
            field = props.get(prop)
            if isinstance(field, dict):
                field['description'] = text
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
    'pc__fs_edit': {'original_text': 'old_text', 'old_string': 'old_text', 'new_string': 'new_text'},
    'pc__web_render': {'espera_ms': 'wait_ms', 'pintura': 'sample_pixels'},
}
LEGACY_COPY_MODES = {'nuevo': 'new', 'pegar_antes': 'insert_before', 'pegar_despues': 'insert_after', 'reemplazar': 'replace'}
FS_EDIT_ITEM_ALIASES = {'original_text': 'old_text', 'old_string': 'old_text', 'new_string': 'new_text'}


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
    if name == 'pc__fs_edit' and isinstance(args.get('edits'), list):
        for edit in args['edits']:
            if not isinstance(edit, dict):
                continue
            for old, new in FS_EDIT_ITEM_ALIASES.items():
                if old in edit:
                    value = edit.pop(old)
                    if new not in edit or edit[new] is None:
                        edit[new] = value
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
            # Never leave a field without its label: a bare "path: string" was ignored by the
            # model, which then called fs_write/fs_edit without it. The generic sentence still
            # collapses to a short, concrete one instead of disappearing.
            kept = out['description'].strip().rstrip('.')
            if kept:
                out['description'] = 'Path' if re.fullmatch(
                    r'Relative to the working folder.*', kept, re.I) else kept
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
            _strip_field_periods(fn['parameters'])
        lean.append(item)
    return lean
