"""Small model-facing MCP contracts; the hub keeps its original schemas and routes."""
import copy
import re

DESCRIPTIONS = {
    'pc__file_history': 'List saved versions of a file (omit revision) or restore by revision id in place (or to destination without changing path). Always restore via revision id, never retype previews.',
    'pc__code_check': 'Static check (no run by default): ok=false = checker error; ok=null = advisory (no compiler). Python: undefined names, unused imports, missing modules. HTML/CSS/JS: missing files/IDs. Passing syntax or one check does not prove completion. Directory: path only lists checks; run=true+check runs one (Full-PC). run=true on .py runs it (run.exit_code/stdout/stderr).',
    'pc__draft_resume': 'Resume latest interrupted draft (no args) into recuperados/ (tail preview, no regen). Finish with fs_copy(mode="new") then fs_edit. Never read drafts/ directly with fs_read.',
    'search__web_search': 'Use first for web search. Returns JSON [{title,link,snippet}]. Read 1-3 best URLs with search__web_visit before answering; snippets may be stale.',
    'search__web_visit': 'Preferred reader for public URLs/search results. Returns content, page_id, next_offset, has_more. Paginate with offset=next_offset+page_id; find_in_page filters sections.',
    'pc__fs_list': 'List directory ("." = working folder).',
    'pc__fs_read': 'Read UTF-8 file numbered by line (use fs_list for folders, doc_read for PDF/Office). Omit line and end_line for whole file; also reads saved outputs/.',
    'pc__doc_read': 'Extract text/tables/metadata from PDF, DOCX, XLSX, PPTX, ODF, EPUB, RTF, HTML, XML, CSV, TXT, MD, JSON.',
    'pc__fs_write': "Create/overwrite UTF-8 file (creates parent dirs). Empty folder: fs_manage action='mkdir'.",
    'pc__fs_edit': 'Replace exact blocks in existing file: old_text/new_text or edits (up to 12 per call, all or nothing). old_text must appear once (else widen or all=true). fs_write creates.',
    'pc__fs_copy': 'Copy/move selected text lines (UTF-8) only; for whole files/binaries/folders prefer fs_manage. mode: new (overwrite), insert_before/insert_after (anchor), replace (anchor). cut=true moves; omit line/end_line for all.',
    'pc__fs_search': 'Search under path by glob and/or contains (regex=true treats contains as regex). Skips binaries and symlinks (and >max_file_bytes), reports counts.',
    'pc__fs_manage': 'Whole file/folder ops: move/rename (action=move, path, destination), copy, delete, stat (size/dates, no "inspect") or mkdir. overwrite=true replaces existing on copy/move; recursive=true for non-empty folders. Partial lines: fs_edit or fs_copy.',
    'admin__start': 'Start elevated Administrator helper (UAC once).',
    'admin__status': 'Report Administrator helper state (active or standby).',
    'admin__run': 'Run elevated PowerShell/CMD command (auto-starts UAC helper).',
    'admin__stop': 'Stop elevated Administrator helper.',
    'web__http_request': 'Fetch one known URL/API (method, headers, cookies, body). No JS execution. Truncates at max_bytes. format/extract="readability" gives clean text. Large files: web__download.',
    'web__download': 'Download URL to disk (returns path, bytes, sha256; does not run). allow_private=true (Full-PC) for localhost/LAN. Do not retry remote HTTP 4xx/5xx.',
    'autobrowser__open': 'Open or navigate the autonomous browser; new_tab=true opens and activates a new tab (returns active_index). Use pc__browser or search__web_search if a site blocks headless browsers with a server-side CAPTCHA. Get selectors with snapshot before click/fill.',
    'autobrowser__snapshot': 'Return title, URL, text excerpt and compact interactive selectors (default max_items=50) from the autonomous browser.',
    'autobrowser__screenshot': 'Capture a PNG of the autonomous browser page and return its path.',
    'autobrowser__browser_console': 'Read console messages from the autonomous browser.',
    'autobrowser__browser_download': 'Download a URL through the autonomous browser.',
    'computer__screen_capture': "Capture full desktop PNG (data/screenshots/<conversation-id>); returns active window + OCR lines ending in [x,y] (centre) and box=[x1,y1,x2,y2] (clickable rect). Work from OCR by default; set include_image=true only when you need to see the picture (attached only if model has vision). View saved capture via computer__ocr_image(path, include_image=true).",
    'computer__window_list': 'List visible windows with screen rects and active marker.',
    'computer__window_focus': 'Focus visible window by title substring.',
    'computer__mouse_click': 'Click absolute screen coordinates.',
    'computer__keyboard_type': 'Type Unicode text.',
    'computer__keyboard_key': 'Press a key or combo (Ctrl+L, Alt+F4, Enter, ...).',
    'pc__web_render': 'Execute HTML: reports runtime errors, log output, visible text and scene diagnostics. Path may include ?query and #fragment. In Sandbox: offline Windows container, workspace files only. In Full-PC: normal. Timeouts are inconclusive. No errors does not prove correct visuals, interactions or requirements.',
    'pc__terminal': 'Run cmd (default) or shell="powershell". Not bash (no ls/cat/grep/which). Cmd: double quotes, %VAR%, & or &&, no interactive input, flags like -y. Multiline OK. In Sandbox (this tool only): cmd built-ins/python offline; PowerShell cmdlets only (child stdout lost); Full-PC returns all stdout. Background jobs need Full-PC. cd/set not kept.',
    'pc__shell_run': 'Run cmd (default) or shell="powershell". Not bash (no ls/cat/grep/which). Cmd: double quotes, %VAR%, & or &&, no interactive input, flags like -y. Multiline OK. In Sandbox (this tool only): cmd built-ins/python offline; PowerShell cmdlets only (child stdout lost); Full-PC returns all stdout. Background jobs need Full-PC. cd/set not kept.',
    'pc__job': "Manage terminal(background=true) jobs: wait (until finish or 'until'), status (new output), list, stop.",
    'admin__admin': "V-Agent elevated Administrator helper (not Windows services). Prefer non-elevated commands. UAC once/session if prompted; never loop if declined. status reports active and admin token.",
    'computer__window': 'Desktop windows: list or focus (title_contains).',
    'computer__mouse': 'Desktop mouse in physical pixels from OCR [x,y]. move places agent overlay cursor only; click (x,y, button and clicks) and scroll (move first to aim) use it then return user pointer. scroll: amount (positive up, negative down, e.g. 120/-120) or direction (up/down; top/bottom aliases).',
    'computer__keyboard': 'Type verbatim (action="type", text) or press key/combo (action="key", keys: "Enter", "Tab", "Ctrl+L", "Alt+F4").',
    'computer__release': 'End Computer Use session when done (later computer call starts a new one).',
    'skills__skill': 'Reusable skills/procedures (not memory): "list", "view" (name), "save" (name, content, optional one-line description) for recurring tasks; never save on your own otherwise.',
    'pc__browser': 'Visible V-Agent browser, works with panel closed. Local URLs follow workspace policy. Use tab_index for any tab. open_tabs, read_tabs and queries[] run in parallel with === TAB === blocks. snapshot gives text, modals, selectors, absolute link URLs and auto-handled JS dialogs. Follow links, then snapshot. Search results may redirect. Click selector, report final url in reply, never decode redirects with eval. On CAPTCHA, switch engine or ask user. Agent keeps control until turn end. Closing the panel does not release it. End with release (panel stays) or close (hides and releases). eval only for specific advanced extraction.',
    'pc__console': 'Persistent visible terminal (keeps cwd/env). Full-PC only; Light mode asks per run. PowerShell/cmd return full stdout (including child programs). Default PowerShell 5.1 rejects && and || (use ; or if ($?) { ... } or shell="cmd").',
    'pc__project_map': 'One-call project map (code, styles, config, text, RTF/PDF) with main functions/classes. Bounded; reports truncation.',
    'computer__ocr_image': 'Windows OCR on PNG/JPEG/BMP (image pixels [x,y] and box=[x1,y1,x2,y2], NOT screen coords unless full-desktop capture). Multi-scale+contrast retries. include_image=true also attaches image if model has vision.',
    'memory__search_sessions': 'Search past chats by exact words in original language (not notes). Only when user asks about earlier chats. Read hit with memory__read_session.',
    'memory__read_session': 'Read past chat from memory__search_sessions (only when asked). Up to ~16000 chars.',
    'memory__sessions': 'Search/read past chats in original language (not notes) ONLY when user asks about earlier chats. search returns id/title/ts/snippet; read returns messages (~16000 chars).',
    'agent__ask_user': 'Ask user via interactive card and wait (max 3/turn, 15m timeout; never plain text). Only for decisions/preferences/facts only user has. Do not ask tool permission. EITHER question(+options) OR questions(2-4), never both. 2-4 short options (custom text allowed); multi=true allowed. If skipped, use best judgment and state the assumption.',
    'agent__subagent': 'Spawn a real child AI agent (not script/shell) with same model, workspace and permissions; cannot delegate further and has no parent chat memory/plan/goal/schedule. Prefer direct tools for simple work.',
    'agent__plan': "Visible chat task checklist (not reply table). Send complete ordered list (pending/in_progress/completed; at most one in_progress). Mark a finished step completed and the next in_progress right away; do not wait until the end. Skip for trivial replies.",
    'agent__goal': "Chat goal panel: set/get/pause/resume/complete/clear. Status ONLY via pause/resume/complete (clean text in goal). Complete only after verifying the result. Clear removes it. Not a per-step checklist.",
}

# Parameter prose for the tools whose field labels carry most of the schema cost.
# Names, types, defaults, enums, limits and required lists stay untouched.
PARAMETER_DESCRIPTIONS = {
    'computer__screen_capture': {
        'include_image': 'Default false: OCR only. Set true when you decide you need to see the screenshot; it is attached only if the loaded model has vision.',
    },
    'pc__browser': {
        'action': 'Fields: open|navigate=url(new_tab?,tab_index?); search=query|queries[]; open_tabs=urls(mode?); read_tabs=tab_indices?(mode?); tabs=tab_action(tab_index?,url?); scroll=direction; click=selector; fill=selector,text; press=key; upload=selector,paths; eval=script; snapshot|text|back|forward|reload|release|close=none. Close tab: action="tabs", tab_action="close".',
        'url': 'URL/local HTML (open/navigate; optional tabs new).',
        'urls': 'URLs for open_tabs (2-6 recommended).',
        'queries': 'Parallel queries for search (2-4 recommended).',
        'new_tab': 'Open in new tab (open/navigate/search).',
        'tab_action': 'list, new (optional url), switch (needs tab_index) or close (optional tab_index; default active tab). Pass explicitly.',
        'tab_index': '0-based tab index (not tab).',
        'tab_indices': '0-based indexes for read_tabs (omit=all).',
        'mode': 'Output: text (default), snapshot or none (open_tabs only).',
        'query': 'Keywords (not URL) for search.',
        'engine': 'Search engine for action="search" (default google).',
        'tab': 'Search category only: all (default), images, news or videos. Never a tab number.',
        'direction': 'Scroll direction (default down).',
        'selector': 'CSS selector (click/fill/upload; optional press).',
        'text': "Fill value: text, <select> label or 'true'/'false' for checkbox/radio (alias for press key).",
        'paths': 'Non-empty array of local file paths for upload (selector = file input).',
        'save_dir': "Optional folder for browser downloads (workspace-relative, or absolute with Full-PC access). Omit for the conversation's Sandbox folder; downloads never prompt.",
        'key': 'Key for press (default Enter).',
        'script': 'JS expression for eval.',
        'timeout': 'Seconds (5-90, default 40).',
    },
    'pc__fs_edit': {
        'path': 'Existing file path to edit.',
        'old_text': 'Exact block to match (unique unless all=true). Required unless using edits array.',
        'new_text': 'Replacement text ("" deletes). Required with old_text.',
        'all': 'Replace all matches (default false).',
        'edits': 'Up to 12 {old_text,new_text,all?} edits applied all-or-nothing instead of old_text/new_text.',
    },
    'pc__fs_read': {
        'path': 'File path to read (file, not folder).',
        'line': 'First 1-based line (omit both for whole file).',
        'end_line': 'Last line, inclusive. Default end of file.',
    },
    'pc__fs_write': {
        'path': 'File path to create or overwrite.',
        'content': 'Text content to write into the file (UTF-8).',
    },
    'pc__fs_list': {
        'path': "Directory to list. Default '.'. Relative to the working folder, or absolute with Full-PC.",
    },
    'pc__doc_read': {
        'path': 'Document file path.',
        'pages': '1-based page/slide/sheet range (e.g. "1-5" or "1,3,6").',
        'mode': 'Extraction format override.',
        'offset': 'Start character offset (default 0).',
    },
    'pc__fs_manage': {
        'action': 'mkdir, delete, move, copy or stat. Every action needs path; move and copy also need destination. Move/rename whole file: action=move, path=old name, destination=new path/name (one call).',
        'path': 'Path of the file or folder to act on (workspace-relative, or absolute with Full-PC)',
        'destination': 'Required for move/copy: destination folder or new full path (rename: new name in same folder).',
        'recursive': 'Pass recursive=true to delete/copy non-empty folders (else omit/false).',
        'overwrite': 'Overwrite an existing destination file on copy or move.',
    },
    'pc__fs_search': {
        'path': 'Directory or file to search (default .).',
        'glob': 'File glob (default **/*, e.g. **/*.py).',
        'contains': 'Literal text, or a regular expression pattern when regex=true.',
        'regex': 'true treats contains as a regular expression (the pattern goes in contains).',
        'case_sensitive': 'Match case (default false).',
        'max_results': 'Max results (default 80).',
        'max_file_bytes': 'Skip files above this byte size (default 2 MB).',
    },
    'pc__code_check': {
        'path': 'File or folder path to check.',
        'check': 'Required when run=true on a folder: check id from listing. Optional on file ("syntax" = static only).',
        'run': 'true runs a .py file or, with check on a folder, runs that check (Full-PC).',
        'timeout': 'Run timeout seconds (default from settings, max 120).',
    },
    'pc__file_history': {
        'path': 'File path whose versions to list or restore.',
        'revision': 'Version id to restore in place.',
        'destination': 'Optional restore target path (leaves original file unchanged).',
    },
    'pc__project_map': {
        'path': "Directory to map. Default '.'. Relative to the working folder, or absolute with Full-PC.",
    },
    'pc__web_render': {
        'path': 'HTML file path (may include ?query and #fragment).',
        'wait_ms': 'Wait milliseconds for page JS (default 2200).',
        'sample_pixels': 'Sample canvas pixels. Slower.',
        'diagnostics': 'Include scene geometry diagnostics (default true).',
    },
    'computer__ocr_image': {
        'path': 'PNG, JPEG or BMP to read; relative to the working folder or absolute with Full-PC.',
        'include_image': 'Default false: OCR only. Set true to also receive this image when the loaded model has vision.',
    },
    'search__web_visit': {
        'url': 'Public http:// or https:// URL of the page to read.',
        'find_in_page': 'Optional keyword or phrase to focus. Only matching sections are returned.',
        'offset': 'Character offset for pagination. Default 0.',
        'page_id': 'Opaque page id returned by a previous call on the same URL and focus.',
    },
    'search__web_search': {
        'query': 'Search words (keywords).',
    },
    'web__http_request': {
        'url': 'Target http:// or https:// URL.',
        'method': 'HTTP method (GET, POST, PUT, PATCH, DELETE...).',
        'headers': 'HTTP headers object {"name":"value"}.',
        'body': 'Body string or JSON object/array (sent as application/json).',
        'body_base64': 'Base64 binary body (overrides body).',
        'cookies': 'Cookies object {name: value}.',
        'timeout': 'Timeout seconds (max 300).',
        'max_bytes': 'Max response bytes before truncation.',
        'allow_redirects': 'Follow HTTP redirects.',
        'allow_private': 'Allow localhost/LAN URLs (requires Full-PC).',
        'format': 'Response format: auto, text, markdown, readability, json or base64.',
        'extract': 'Clean-text extractor: readability, markdown or text only. It is not a JSON field selector: for an API use format="json" and omit extract.',
        'save_path': 'Workspace-relative (or Full-PC absolute) file path to save the body instead of an inline result.',
    },
    'web__download': {
        'url': 'http:// or https:// URL of the file to download.',
        'path': 'Destination file path, relative to the working folder or absolute with Full-PC; omit for downloads/<filename>; result gives exact saved path.',
        'headers': 'Optional HTTP headers as a JSON object (name: value).',
        'timeout': 'Timeout seconds (max 1800).',
        'max_bytes': 'Max download bytes.',
        'allow_private': 'Allow localhost/LAN URLs (requires Full-PC).',
    },
    'memory__save': {
        'action': '"add" (not "save"), "list", "replace" or "remove" (remove deletes ALL notes matching old_text).',
        'target': '"memory" (default) or "profile".',
        'text': 'Note text (for add/replace).',
        'old_text': 'Exact match from list (for replace/remove).',
    },
    'memory__search_sessions': {
        'query': 'Words to search for in past conversations.',
        'limit': 'Maximum results (1-20, default 8).',
    },
    'memory__read_session': {
        'id': 'Required. Conversation id returned by search_sessions.',
    },
    'memory__sessions': {
        'action': '"search" (query) or "read" (id from search).',
        'query': 'Words for action="search".',
        'limit': 'Max search hits (1-20, default 8).',
        'id': 'Conversation id from action="search" (not a note id from memory__save).',
    },
    'skills__skill': {
        'action': 'Use "save" (NOT "add") to store a skill/procedure (needs name and content); "view" to read steps (needs name); "list" to list skills. Omit to auto-infer.',
        'name': 'Lowercase skill name. Required for view/save.',
        'description': 'One-line summary (optional for save).',
        'content': 'Markdown steps. Required for save.',
    },
    'agent__plan': {
        'todos': 'Complete ordered array of objects with content and status (pending, in_progress, completed). At most one in_progress. Mark finished steps completed and the next in_progress as you go; do not wait until the end.',
    },
    'agent__goal': {
        'action': 'get reads goal, set writes new goal wording (never status), pause pauses, resume resumes, complete marks done, clear deletes.',
        'goal': 'Concrete objective text only (no status words). Required for action="set".',
    },
    'agent__schedule': {
        'action': 'list, create, update, delete, enable, disable or run.',
        'id': 'Task id from list (update/delete/enable/disable/run).',
        'name': 'Name, max 80 chars (required for create).',
        'prompt': 'Prompt per run (required for create).',
        'daily_at': 'Local HH:MM (create: daily_at OR every_minutes).',
        'every_minutes': '5-1440 (create: every_minutes OR daily_at).',
        'enabled': 'Enabled flag on create (use enable/disable later).',
    },
    'pc__terminal': {
        'command': 'Shell command to run (several lines run as one script). Required for action="run" or "start".',
        'shell': 'Shell: "cmd", "powershell" or "pwsh" (PowerShell 5.1 rejects && and ||; use ";"; omit to use the default). In Sandbox (this tool only) use shell="cmd" for Python; PowerShell there handles cmdlets only (child stdout lost); Full-PC returns all stdout.',
        'timeout': 'Seconds (5-300, default from settings).',
        'background': 'Start without waiting; requires Full-PC access and a mode with job tools.',
        'interactive': 'With background=true, keep stdin open for pc__job(action="input"); with persistent=true/pty=true, launch without waiting.',
        'persistent': 'true runs in the shared visible terminal (keeps cwd/env; Full-PC only). Omit/false for an independent command.',
        'pty': 'true runs in a native Windows ConPTY terminal (Full-PC; implies persistent=true) for TTY apps (timeout /t, ReadKey, REPLs, wizards) and real Ctrl+C. ConPTY is a screen renderer and can coalesce very fast high-volume output; use a structured persistent console when exact full stdout is required. cmd PTY cannot report exit codes; PowerShell PTY reports the per-command exit code and preserves $LASTEXITCODE across prompts.',
        'tab_id': 'Optional console tab ID (e.g. "t2"), or "new" to open a dedicated tab. An unknown ID errors; action="tabs" lists existing tabs.',
        'tab_action': 'With action="tabs": list (default), new (optional title) or close (requires tab_id).',
        'title': 'Title for a new console tab with action="tabs", tab_action="new".',
        'raw': 'With action="input", send text as raw keystrokes without adding Enter.',
        'action': 'run (waits), start (no wait), wait, status, input, signal, stop, clear, or tabs (list/new/close with tab_action). Non-run actions imply persistent=true.',
        'input': 'Stdin text to send (with action="input", or pre-fed on action="run"/"start" for a structured console). In PTY mode pre-fed input is rejected because unread input would run as the next shell command: start without input, wait for the prompt and send each answer with action="input". Send PTY answers only while an interactive prompt is waiting; unread lines can still become shell commands later.',
        'until': 'With action="wait" or "input", return as soon as new output contains this text.',
        'signal': 'Control signal for action="signal": ctrl_c (waits briefly and reports if the command is still running; PTY keeps the session, structured may reset the shell and note it), ctrl_d/ctrl_z (running PTY programs only), esc (PTY-only), or kill (resets the session; the tab stays open).',
    },
    'pc__shell_run': {
        'command': 'Shell command to run (several lines run as one script). Required for action="run" or "start".',
        'shell': 'Shell: "cmd" or "powershell" (PowerShell 5.1 rejects && and ||; use ";"). In Sandbox (this tool only) use shell="cmd" for Python; PowerShell there handles cmdlets only (child stdout lost); Full-PC returns all stdout.',
        'timeout': 'Seconds (5-300, default from settings).',
        'background': 'Start without waiting; requires Full-PC access and a mode with job tools.',
        'interactive': 'With background=true, keep stdin open for pc__job(action="input"); with persistent=true it starts the command without waiting.',
        'persistent': 'true runs in the shared visible terminal (keeps cwd/env across calls; Full-PC only). Default false = independent command.',
        'pty': 'true runs in a native Windows ConPTY terminal (Full-PC; implies persistent=true) for interactive TTY apps and real Ctrl+C; pre-fed input is rejected in PTY.',
        'tab_id': 'Optional console tab ID (e.g. "t2"), or "new" to open a dedicated tab.',
        'tab_action': 'With action="tabs": list (default), new (optional title) or close (requires tab_id).',
        'title': 'Title for a new console tab with action="tabs", tab_action="new".',
        'raw': 'With action="input", send text as raw keystrokes without adding Enter.',
        'action': 'run (default, waits), start (no wait), wait, status, input, signal, stop, clear, or tabs (list/new/close with tab_action) on the shared visible terminal (non-run actions imply persistent=true; omit command for non-run actions).',
        'input': 'Stdin text to send: with action="input" to a running shared-terminal command, or with action="run"/"start" to pre-feed stdin (one line; the command must read stdin: Read-Host, set /p, input()).',
    },
    'pc__console': {
        'action': 'run executes command (default), status, stop or clear.',
        'command': 'Command to run (required for action="run"; multiline OK).',
        'shell': 'pass "cmd" for CMD syntax like set VAR=value or dir; PowerShell env uses $env:NAME.',
        'timeout': 'Seconds before giving up (default from settings, max 300).',
    },
    'pc__fs_copy': {
        'source': 'Source UTF-8 text file path.',
        'destination': 'Destination UTF-8 text file path.',
        'mode': 'Required on existing files >3 lines: new (overwrite), insert_before/insert_after (at anchor) or replace (anchor range). Omit on new files or to append to a short existing file (<=3 lines).',
        'line': 'First source line, 1-based. Omit with end_line for all source lines.',
        'end_line': 'Last source line, inclusive.',
        'anchor': 'Destination line number or range (e.g. "24" or "24-31", NOT text). Required for insert_before, insert_after and replace.',
        'cut': 'Move the lines from source instead of copying them.',
    },
    'pc__job': {
        'action': 'wait (default), status, list, input or stop.',
        'job_id': 'Job ID from terminal. Required for wait, status, input and stop.',
        'input': 'Line to send to stdin (required for action="input" on interactive=true jobs).',
        'timeout': 'For wait, seconds. Default 60.',
        'until': "For wait, stop when new output contains this text, e.g. 'ready'.",
    },
    'admin__admin': {
        'action': 'Operation: run (needs command), status, start (open session) or stop.',
        'command': 'Command to run (required for action="run"). Non-interactive.',
        'shell': 'Shell for run: powershell or cmd (cmd for CMD commands and Python).',
        'timeout': 'Seconds for action="run" (1-3600).',
        'cwd': 'Optional absolute working directory for action="run".',
    },
    'computer__window': {
        'action': 'list open windows, or focus by title_contains.',
        'title_contains': 'Window title substring. Required for focus.',
        'limit': 'Max windows to list.',
    },
    'computer__keyboard': {
        'action': 'type types text verbatim, or key for a shortcut.',
        'text': 'Text to type verbatim. Required for action="type".',
        'keys': 'Required for key, e.g. Enter, Tab, Ctrl+L, Alt+F4.',
    },
    'computer__mouse': {
        'action': 'click, move or scroll.',
        'x': 'Physical pixel X. Required for click/move.',
        'y': 'Physical pixel Y. Required for click/move.',
        'button': 'For click.',
        'clicks': '1-3, default 1.',
        'amount': 'Wheel delta (positive up, negative down, e.g. 120 or -120). Required for scroll unless direction is given.',
        'direction': 'For scroll: up or down (equivalent to amount 120 or -120); top/bottom are accepted as aliases.',
    },
    'admin__run': {
        'command': 'PowerShell command to run with Administrator privileges. Quote paths with spaces; non-interactive.',
        'shell': 'powershell or cmd.',
        'timeout': 'Seconds before cancelling (1-3600).',
        'cwd': 'Optional working directory.',
    },
    'computer__window_focus': {
        'title_contains': 'Substring of the window title to bring to the foreground.',
    },
    'computer__mouse_move': {
        'x': 'Physical screen X pixel (from computer__screen_capture).',
        'y': 'Physical screen Y pixel (from computer__screen_capture).',
    },
    'computer__mouse_click': {
        'x': 'Physical screen X pixel to click (from computer__screen_capture).',
        'y': 'Physical screen Y pixel to click (from computer__screen_capture).',
        'button': 'Mouse button: left, right or middle.',
        'clicks': 'Number of clicks (1-3, default 1).',
    },
    'computer__mouse_scroll': {
        'amount': 'Wheel delta. Positive scrolls up, negative down, e.g. 120 or -120.',
    },
    'computer__keyboard_type': {
        'text': 'Unicode text to type into the focused window.',
    },
    'computer__keyboard_key': {
        'keys': 'Key or shortcut to press, e.g. Enter, Tab, Ctrl+L, Alt+F4.',
    },
    'skills__view': {
        'name': "Exact skill name from skills__skill(action='list').",
    },
    'pc__job_wait': {
        'job_id': 'Job ID returned by terminal(background=true).',
    },
    'pc__job_status': {
        'job_id': 'Job ID returned by terminal(background=true).',
    },
    'pc__job_stop': {
        'job_id': 'Job ID returned by terminal(background=true).',
    },
    'agent__ask_user': {
        'question': 'Single question (or use questions, never both).',
        'options': '2-4 choices (string or {label, detail?, recommended?}; label required if object).',
        'questions': '2-4 questions [{question,options?,multi?}] in one card.',
    },
    'agent__subagent': {
        'task': 'Required. Complete self-contained instruction for the child AI agent: what files to read or create and the exact answer format to return.',
        'context': 'Optional facts/paths/constraints the child cannot know itself.',
    },
}
_HOST_ONLY_PROPERTIES = ('pc_access_key', 'pc_workspace', '_pc_access_key', '_pc_workspace', 'download_dir', 'max_chars')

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

def _skills_description(name, learning, memory_on=True):
    if name == 'skills__skill':
        text = ('Skill/procedure manager' + (' (not memory notes)' if memory_on else '')
                + ': "list" gives names/descriptions only, "view" reads steps by name, '
                '"save" stores reusable procedures for recurring tasks. Omit action to infer '
                '(name=view, name+content=save, none=list). save needs name, content and optional '
                'one-line description; use only on user request')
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


def _memory_save_description(learning, enabled_names=None):
    cross = ' Procedures go in skills__skill, not notes.' if enabled_names and 'skills__skill' in enabled_names else ''
    text = ('Long-term memory notes for durable facts/preferences (not chat history; list with action="list").'
            + cross + ' target "memory" (default, max 2200 chars) or "profile" (user facts, max 1375). ')
    if learning:
        text += 'Save on your own only when the system prompt learning rule asks; otherwise save only on explicit user request.'
    else:
        text += 'Save only on explicit user request, never on your own.'
    return text + ' Never store secrets, API keys, passwords or one-off details. "list" also shows notes saved earlier in this chat.'


def _dynamic_description(name, enabled_names, learning=False, full_pc=None):
    """Describe alternatives using only tools actually enabled in this request."""
    if name == 'web__http_request':
        has_search = 'search__web_search' in enabled_names
        has_browser = 'pc__browser' in enabled_names
        has_visit = 'search__web_visit' in enabled_names
        if has_search:
            search_hint = 'For a web search, use search__web_search first. '
        elif has_browser:
            search_hint = 'For a web search, use pc__browser action="search" first (Google by default). '
        else:
            search_hint = 'There is no web search tool available here. '
        if has_visit:
            search_hint += 'Read chosen results with search__web_visit. '
        blocked = ('Use pc__browser for interactive pages or when a site blocks plain HTTP. '
                   if has_browser else '')
        return (
            'Fetch one known URL or call an API directly with explicit method, headers, cookies and body. '
            + search_hint + 'This tool is not a search engine. It does not execute page JavaScript. ' + blocked +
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
        bg = (' For background jobs use pc__terminal when the mode exposes job tools.'
              if ('pc__terminal' in enabled_names or 'pc__shell_run' in enabled_names) else '')
        has_pwsh = False
        if full_pc is True:
            try:
                import shell_hygiene
                has_pwsh = bool(shell_hygiene.pwsh_executable())
            except Exception:
                has_pwsh = False
        base_desc = (
            'Persistent visible terminal (keeps cwd/env). Full-PC only; Light mode asks per run. '
            'PowerShell 7 (shell="pwsh"; supports && and ||) and cmd return full stdout (including child programs).'
            if has_pwsh else DESCRIPTIONS['pc__console']
        )
        return base_desc + bg
    if name == 'web__download':
        readers = [n for n in ('pc__fs_read', 'pc__doc_read') if n in enabled_names]
        hint = (' Read the returned path with ' + ' or '.join(readers) + '.') if readers else ''
        return DESCRIPTIONS['web__download'] + hint
    if name in ('pc__terminal', 'pc__shell_run'):
        try:
            from mcp_options import options
            limit = int(options('pc').get('command_timeout') or 60)
        except Exception:
            limit = 60
        fs_hint = (' Use pc__fs_list or pc__fs_read for files.'
                   if {'pc__fs_list', 'pc__fs_read'} <= enabled_names else '')
        has_jobs = 'pc__job' in enabled_names or 'pc__job_wait' in enabled_names
        background_note = ('Background jobs need Full-PC access.' if has_jobs
                           else 'Background jobs are not available in this mode.')
        has_pwsh = False
        if full_pc is True:
            try:
                import shell_hygiene
                has_pwsh = bool(shell_hygiene.pwsh_executable())
            except Exception:
                has_pwsh = False
        access_note = (
            ('Full-PC: cmd and PowerShell 7 (supports && and ||) return full stdout. '
             if has_pwsh else
             'Full-PC: cmd and PowerShell 5.1 (no &&/||; use ";") return full stdout. ')
            if full_pc is True else
            'With limited access (this tool only): cmd built-ins/python offline; PowerShell cmdlets only (child stdout lost); Full-PC returns all stdout. '
        )
        save_note = ('Long output is saved to outputs/shell-*.txt (read with fs_read). '
                     if 'pc__fs_read' in enabled_names else
                     'Long output is saved to outputs/shell-*.txt. ')
        shell_lead = 'Run cmd (default) or shell="pwsh" (PowerShell 7).' if has_pwsh else 'Run cmd (default) or shell="powershell".'
        parts = [
            shell_lead + ' Not bash (no ls/cat/grep/which). Cmd: double quotes, '
            '%VAR%, & or &&, no interactive input (Read-Host/set /p ignore pipes; pass flags like -y). Multiline OK. Timeout '
            + str(limit) + 's default, max 300. ' + save_note
            + access_note + background_note + fs_hint
        ]
        if 'pc__job' in enabled_names:
            parts.append('For servers, watchers and long builds use background=true, then '
                         'pc__job(action="wait", job_id=..., until="ready text").')
        elif 'pc__job_wait' in enabled_names:
            parts.append('For servers, watchers and long builds use background=true then job_wait(until="ready text").')
        if 'pc__console' in enabled_names and full_pc is not False:
            parts.append('Each call starts in the working folder and runs independently (safe in parallel; cd/set are not kept). Use persistent=true for the shared visible console (keeps cwd/env) or pty=true for a native ConPTY TTY (REPLs, ReadKey, timeout /t, real Ctrl+C); tab_id="new" opens a separate tab.')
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


def _mark_required_descriptions(schema):
    """Prefix required fields' descriptions with Required so templates that skip the required array still show it."""
    if not isinstance(schema, dict):
        return
    props = schema.get('properties')
    if isinstance(props, dict):
        required = set(schema.get('required') or [])
        for name, field in props.items():
            if not isinstance(field, dict):
                continue
            if name in required and field.get('default') is None:
                desc = str(field.get('description') or '').strip()
                if 'required' not in desc.lower():
                    field['description'] = ('Required. ' + desc) if desc else 'Required.'
            _mark_required_descriptions(field)
    items = schema.get('items')
    if isinstance(items, dict):
        _mark_required_descriptions(items)


def compact_tools(tools, learning=False, full_pc=None):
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
            fn['description'] = _memory_save_description(learning, enabled_names)
        elif name in ('skills__skill', 'skills__save'):
            fn['description'] = _skills_description(name, learning, 'memory__save' in enabled_names)
        elif name in DESCRIPTIONS:
            fn['description'] = _dynamic_description(name, enabled_names, learning, full_pc=full_pc)
            if name == 'search__web_search':
                # Search only searches: url/page_id/offset belong to search__web_visit, and region/timelimit
                # come from user settings (the server's web_search function rejects them as kwargs).
                fn['parameters'] = {'type': 'object', 'properties': {
                    'query': {'type': 'string', 'description': PARAMETER_DESCRIPTIONS['search__web_search']['query']},
                }, 'required': ['query']}
                schema = fn['parameters']
                props = schema.get('properties') or {}
        if name in ('pc__terminal', 'pc__shell_run'):
            has_console = 'pc__console' in enabled_names and full_pc is not False
            has_jobs = 'pc__job' in enabled_names or 'pc__job_wait' in enabled_names
            try:
                import shell_hygiene
                has_pwsh = full_pc is True and bool(shell_hygiene.pwsh_executable())
            except Exception:
                has_pwsh = False
            shell_prop = props.get('shell')
            if isinstance(shell_prop, dict):
                # When PowerShell 7 (pwsh) is installed in Full-PC mode, expose only cmd and pwsh so
                # the model never falls back to legacy Windows PowerShell 5.1 (still accepted as alias).
                shell_prop['enum'] = ['cmd', 'pwsh'] if has_pwsh else ['cmd', 'powershell']
            if full_pc is False or (full_pc is not None and not has_jobs):
                props.pop('background', None)
                props.pop('interactive', None)
            if not has_console:
                for _cprop in ('persistent', 'pty', 'tab_id', 'action', 'input', 'raw', 'until', 'signal', 'tab_action', 'title'):
                    props.pop(_cprop, None)
                if isinstance(schema, dict):
                    req = list(schema.get('required') or [])
                    if 'command' not in req:
                        req.append('command')
                    schema['required'] = req
            else:
                if isinstance(schema, dict) and isinstance(schema.get('required'), list):
                    schema['required'] = [k for k in schema['required'] if k != 'command']
            background = props.get('background')
            if isinstance(background, dict):
                background['description'] = 'Start without waiting; requires Full-PC access and a mode with job tools.'
        if name == 'pc__console':
            try:
                import shell_hygiene
                has_pwsh_c = full_pc is True and bool(shell_hygiene.pwsh_executable())
            except Exception:
                has_pwsh_c = False
            shell_prop = props.get('shell')
            if isinstance(shell_prop, dict) and has_pwsh_c:
                shell_prop['enum'] = ['pwsh', 'cmd']
                shell_prop['default'] = 'pwsh'
        for prop, text in PARAMETER_DESCRIPTIONS.get(name, {}).items():
            field = props.get(prop)
            if isinstance(field, dict):
                if name == 'pc__console' and prop == 'shell' and full_pc is True:
                    try:
                        import shell_hygiene
                        has_pwsh_c = bool(shell_hygiene.pwsh_executable())
                    except Exception:
                        has_pwsh_c = False
                    if has_pwsh_c:
                        field['description'] = 'Shell: "pwsh" (PowerShell 7, default; supports && and ||) or "cmd". Omit on an existing tab to keep its current shell.'
                    else:
                        field['description'] = text
                elif name in ('pc__terminal', 'pc__shell_run') and prop == 'shell' and full_pc is True:
                    if has_pwsh:
                        field['description'] = 'Shell: "cmd" (default) or "pwsh" (PowerShell 7; supports &&, ||, and ";"). Full-PC returns full stdout'
                    else:
                        field['description'] = 'Shell: "cmd" (default) or "powershell" (PowerShell 5.1 rejects && and ||; use ";"). Full-PC returns full stdout'
                elif name in ('pc__terminal', 'pc__shell_run') and prop == 'shell' and full_pc is False:
                    field['description'] = 'Shell in Sandbox: "cmd" (default) or "powershell"; pwsh is not available in Sandbox.'
                elif name in ('pc__terminal', 'pc__shell_run') and prop == 'command' and not ('pc__console' in enabled_names and full_pc is not False):
                    field['description'] = 'Shell command to run (several lines run as one script)'
                else:
                    field['description'] = text
        _mark_required_descriptions(schema)
        output.append(item)
    return output

def check_search_arguments(name, args, allowed=None):
    """The legacy search->visit alias must not bypass the separate Visit switch."""
    if name in ('search__web_search', 'duckduckgo__web_search'):
        if any(key != 'query' for key in args):
            can_visit = allowed is None or ('search__web_visit' in allowed)
            hint = ' Use search__web_visit to read URLs (it accepts url, find_in_page, offset and page_id).' if can_visit else ''
            raise ValueError('web_search accepts only "query" (search words); region and timelimit are user settings.' + hint)
        if not isinstance(args.get('query'), str) or not args['query'].strip():
            raise ValueError('web_search requires a nonempty query.')


def _matches_kind(value, kind):
    if kind == 'string': return isinstance(value, str)
    if kind == 'integer': return type(value) is int
    if kind == 'number': return type(value) in (int, float) and value == value and abs(value) != float('inf')
    if kind == 'boolean': return type(value) is bool
    if kind == 'object': return isinstance(value, dict)
    if kind == 'array': return isinstance(value, list)
    if kind == 'null': return value is None
    return True


def _parse_int_text(value):
    text = value.strip()
    digits = text[1:] if text[:1] in '+-' else text
    return int(text) if (digits.isascii() and digits.isdigit() and len(digits) <= 20) else None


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
    'pc__fs_write': {'text': 'content'},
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
    if name == 'memory__save' and isinstance(args, dict) and isinstance(args.get('action'), str):
        if args['action'].strip().lower() == 'create':
            args['action'] = 'add'
    if name == 'pc__browser' and isinstance(args, dict):
        act = args.get('action')
        # A pure tabs operation needs action="tabs"; small models often send only tab_action.
        if (not isinstance(act, str) or not act.strip()) and args.get('tab_action'):
            args['action'] = act = 'tabs'
        if isinstance(act, str):
            low = act.strip().lower()
            if low in ('extract', 'read', 'get_text', 'content'):
                args['action'] = act = 'text'
            elif low in ('tabs_list', 'list_tabs'):
                args['action'] = act = 'tabs'
                args.setdefault('tab_action', 'list')
            elif low in ('keypress', 'press_key', 'hotkey'):
                args['action'] = act = 'press'
            elif low != act:
                args['action'] = act = low
        if act == 'press' and 'text' in args and not str(args.get('key') or '').strip():
            args['key'] = args.pop('text')
        if act != 'search' and 'tab' in args:
            # "tab" is the search-results section only for action=search; elsewhere a numeric tab
            # value means the 0-based tab_index (resolve it before inferring tabs actions).
            raw_tab = args.get('tab')
            if isinstance(raw_tab, int) and not isinstance(raw_tab, bool):
                args.setdefault('tab_index', raw_tab)
                args.pop('tab', None)
            elif isinstance(raw_tab, str):
                parsed_tab = _parse_int_text(raw_tab)
                if parsed_tab is not None and parsed_tab >= 0:
                    args.setdefault('tab_index', parsed_tab)
                    args.pop('tab', None)
        if act == 'tabs' and not args.get('tab_action'):
            if args.get('tab_index') is not None:
                args['tab_action'] = 'switch'
            elif args.get('url'):
                args['tab_action'] = 'new'
    if name == 'computer__keyboard' and isinstance(args, dict):
        act = args.get('action')
        if isinstance(act, str):
            low = act.strip().lower()
            if low in ('text', 'write', 'type_text', 'string'):
                args['action'] = act = 'type'
            elif low in ('press', 'shortcut', 'combo', 'hotkey', 'key_press'):
                args['action'] = act = 'key'
            elif low != act:
                args['action'] = act = low
        if 'key' in args and 'keys' not in args:
            args['keys'] = args.pop('key')
        act = str(args.get('action') or '').strip().lower()
        if not act and args.get('keys'):
            args['action'] = act = 'key'
        if act == 'key' and not args.get('keys') and args.get('text'):
            args['keys'] = args.pop('text')
        if act == 'type' and not args.get('text') and args.get('keys'):
            args['text'] = args.pop('keys')
    if name == 'computer__mouse' and isinstance(args, dict):
        if isinstance(args.get('action'), str):
            args['action'] = args['action'].strip().lower()
        if isinstance(args.get('direction'), str):
            side = args['direction'].strip().lower()
            if side in ('top', 'scroll_up', 'up'):
                args['direction'] = 'up'
            elif side in ('bottom', 'scroll_down', 'down'):
                args['direction'] = 'down'
    if name == 'pc__fs_search' and isinstance(args, dict) and 'pattern' in args and 'contains' not in args:
        args['contains'] = args.pop('pattern')
    if name == 'web__http_request' and isinstance(args, dict) and 'extract' in args:
        # JSON/base64 responses are never HTML-cleaned, so an invalid extract value there is
        # meaningless noise (the observed call was format=json + extract="full_name").
        fmt = str(args.get('format') or 'auto').strip().lower()
        ext = str(args.get('extract') or '').strip().lower()
        if fmt in ('json', 'base64') and ext not in ('', 'readability', 'markdown', 'text'):
            args.pop('extract', None)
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


def validate_tool_arguments(schema, args, strict=True, tool_name=None):
    """Validate arguments and, when tool_name is given, say which tool failed and how to fix it."""
    try:
        _validate_tool_arguments(schema, args, strict=strict)
    except ValueError as error:
        message = str(error)
        if tool_name == 'pc__browser':
            action = str((args or {}).get('action') or '').strip().lower() if isinstance(args, dict) else ''
            if action in ('screenshot', 'capture', 'image'):
                message += (' This browser has no screenshots: use action="snapshot" for structure/selectors '
                            'or action="text" for page words (use computer__screen_capture for screen captures when enabled).')
            elif action in ('read', 'get_text', 'content', 'extract'):
                message += ' Use action="text" (or action="snapshot" when you need selectors).'
        if tool_name == 'memory__save' and isinstance(args, dict):
            raw_act = str(args.get('action') or '').strip().lower()
            if raw_act in ('save', 'view'):
                message += (' On memory__save use action="add" for a fact/preference note. For a skill or step procedure '
                            'call skills__skill with action="save" (to read a skill use skills__skill action="view").')
        if tool_name and not message.startswith(tool_name + ':'):
            message = f'{tool_name}: {message}'
        raise ValueError(message) from None


def _validate_tool_arguments(schema, args, strict=True):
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
    required = {k for k in (schema.get('required') or ())
                if not (isinstance(properties.get(k), dict) and properties[k].get('default') is not None)}
    for key in [k for k, v in args.items() if v is None and k not in required and k in properties]:
        # An optional argument sent as null is the same as leaving it out (its default applies). The schema the
        # model sees no longer lists "null" (lean_tools), and small models still copy "find_in_page": null.
        del args[key]
    missing = [key for key in (schema.get('required') or ()) if key in required and key not in args]
    if missing:
        parts = []
        for key in missing:
            desc = str((properties.get(key) or {}).get('description') or '').strip()
            short = (desc[:140].rsplit(' ', 1)[0] if len(desc) > 140 else desc).rstrip('.') if desc else ''
            parts.append(f'{key} ({short})' if short else key)
        noun = 'argument' if len(missing) == 1 else 'arguments'
        raise ValueError(f'Missing required {noun}: ' + ', '.join(parts) + '.')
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
        # 8B models write line ranges and page numbers as numbers: accept int 24 for a string-only field.
        if type(value) is int and kinds and all(kind == 'string' for kind in kinds):
            value = str(value)
            args[key] = value
        if kinds and not any(_matches_kind(value, kind) for kind in kinds):
            raise ValueError(f'Argument {key}: expected {" or ".join(kinds)}, got {_shown(value)}.')
        if 'enum' in field and value not in field['enum']:
            import difflib
            opts = ', '.join(repr(item) for item in field['enum'])
            close = difflib.get_close_matches(str(value), [str(item) for item in field['enum']], n=1, cutoff=0.65)
            near = f' Did you mean {close[0]!r}?' if close else ''
            raise ValueError(f'Argument {key}: invalid value {value!r}; expected one of: {opts}.{near}')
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
        if isinstance(value, str):
            if 'minLength' in field and len(value) < field['minLength']:
                raise ValueError(f'Argument {key}: length {len(value)} is below minimum {field["minLength"]}.')
            if 'maxLength' in field and len(value) > field['maxLength']:
                raise ValueError(f'Argument {key}: length {len(value)} exceeds maximum {field["maxLength"]}.')
            if 'pattern' in field and re.search(field['pattern'], value) is None:
                raise ValueError(f'Argument {key}: {value!r} does not match expected format {field["pattern"]}.')
        if isinstance(value, list):
            if 'minItems' in field and len(value) < field['minItems']:
                raise ValueError(f'Argument {key}: expected at least {field["minItems"]} items, got {len(value)}.')
            if 'maxItems' in field and len(value) > field['maxItems']:
                raise ValueError(f'Argument {key}: at most {field["maxItems"]} items allowed, got {len(value)}.')
            items_schema = (matched_branch.get('items') if matched_branch else None) or field.get('items')
            if isinstance(items_schema, dict):
                item_type = items_schema.get('type')
                is_obj_items = (
                    isinstance(items_schema.get('properties'), dict)
                    and (item_type is None or item_type == 'object'
                         or (isinstance(item_type, list) and 'object' in item_type))
                )
                if isinstance(item_type, str) and item_type != 'object':
                    item_kind = item_type
                    for idx, item in enumerate(value):
                        if item_kind == 'string' and type(item) is int:
                            value[idx] = str(item)
                            continue
                        if not _matches_kind(item, item_kind):
                            raise ValueError(f'Argument {key}[{idx}]: expected {item_kind}, got {_shown(item)}.')
                elif is_obj_items:
                    allow_null = isinstance(item_type, list) and 'null' in item_type
                    for idx, item in enumerate(value):
                        if item is None and allow_null:
                            continue
                        if not isinstance(item, dict):
                            raise ValueError(f'Argument {key}[{idx}]: expected object, got {_shown(item)}.')
                        try:
                            item_strict = strict and (items_schema.get('additionalProperties') is not True)
                            _validate_tool_arguments(items_schema, item, strict=item_strict)
                        except ValueError as item_err:
                            raise ValueError(f'Argument {key}[{idx}]: {item_err}') from None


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
        original = out['description']
        text = _PATH_BOILERPLATE.sub('', original)
        for phrase in (' (workspace-relative, or absolute with Full-PC)', ' (relative to the working folder, or absolute with Full-PC)',
                       'Relative to the working folder, or absolute with Full-PC. ', 'Relative to the working folder, or absolute with Full-PC.',
                       '(or absolute with Full-PC)', ' (or absolute with Full-PC)'):
            text = text.replace(phrase, ' ')
        while '  ' in text:
            text = text.replace('  ', ' ')
        text = text.replace('( ', '(').replace(' )', ')').strip()
        text = re.sub(r'\s+([,;!])', r'\1', text)
        text = re.sub(r'\s+\.(?=\s|$)', '.', text)
        if text:
            out['description'] = text
        else:
            # A bare "Path" label told a small model nothing. If the generic sentence was all
            # the field had, keep it: the shared path rule is not a replacement for the label.
            out['description'] = original.strip()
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
