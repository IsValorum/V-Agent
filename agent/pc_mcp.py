"""pc_mcp: servidor MCP mínimo (stdio) para interactuar con el PC.

Herramientas (descripciones cortas a propósito, para no inflar el prompt):
  fs_list(path)                  lista una carpeta
  fs_read(path, line, end_line)          lee un archivo de texto (entero, o esas lineas)
  fs_write(path, content)        escribe un archivo de texto (crear o reemplazar entero)
  fs_edit(path, old_text, new_text, all) cambia un bloque exacto de un archivo existente
  shell_run(command, timeout, shell) ejecuta cmd o PowerShell y devuelve la salida

fs_edit existe por lo que se vio el 2026-11-03 con un modelo local: sin un editor de
reemplazo, el modelo reescribia el fichero entero una y otra vez (56 versiones, 108 bloques)
y nunca guardaba. Es el razon del "Agent-Computer Interface" de SWE-agent (create rechazado si
el fichero ya existe; old_str unico o no se aplica) y de los SEARCH/REPLACE de aider.

Por defecto solo accede a sandbox/. Los comandos del host requieren una
autorización de acceso completo que el modelo no puede establecer.
"""
import json
import base64
import difflib
import os
import collections
import pathlib
import subprocess
import sys
import tempfile
import threading
import uuid
import secrets
import shutil
import re
import time
import urllib.error
import urllib.parse
import urllib.request
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from file_versions import VERSIONS
from access_policy import AccessDenied, AccessPolicy, split_web_render_target, unsafe_tree_entries, workspace_signature
from page_clean import TRACKING_PARAMS as _TRACKING_PARAMS, clean_page_text as _clean_page_text, clean_url as _clean_url, extract_clean_html as _extract_clean_html, extract_clean_browser_html as _extract_clean_browser_html

POLICY = AccessPolicy()

# Search engines for the visible browser only (not search__web_search/web__* MCP).
# The omnibox uses the same default in agent/ui/app/agent/tools.js.
BROWSER_SEARCH_ENGINES = {
    'google': 'https://www.google.com/search?q=',
    'bing': 'https://www.bing.com/search?q=',
    'duckduckgo': 'https://duckduckgo.com/?q=',
}
BROWSER_SEARCH_TABS = ('all', 'images', 'news', 'videos')
BROWSER_TAB_ACTIONS = ('list', 'new', 'switch', 'close')
BROWSER_DEFAULT_SEARCH_ENGINE = 'google'
BROWSER_SCROLL_DIRECTIONS = ('down', 'up', 'top', 'bottom')


def _browser_search_url(engine, query, tab='all'):
    q = urllib.parse.quote_plus(query)
    if tab == 'all':
        return BROWSER_SEARCH_ENGINES[engine] + q
    if engine == 'google':
        suffix = {'images': '&udm=2', 'news': '&tbm=nws', 'videos': '&tbm=vid'}[tab]
        return 'https://www.google.com/search?q=' + q + suffix
    if engine == 'duckduckgo':
        suffix = {'images': '&ia=images&iax=images', 'news': '&ia=news&iar=news', 'videos': '&ia=videos&iax=videos'}[tab]
        return 'https://duckduckgo.com/?q=' + q + suffix
    if engine == 'bing':
        path = {'images': '/images/search?q=', 'news': '/news/search?q=', 'videos': '/videos/search?q='}[tab]
        return 'https://www.bing.com' + path + q
    return BROWSER_SEARCH_ENGINES[engine] + q
BROWSER_UPLOAD_MAX_FILES = 8
BROWSER_UPLOAD_MAX_FILE = 24 * 2**20
BROWSER_UPLOAD_MAX_TOTAL = 24 * 2**20

for _stream in (sys.stdin, sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="strict")

PROTO = "2025-06-18"
from mcp_options import options

TOOLS = [
    {"name":"project_map","description":"List supported project files (code, styles, markup, config, text and RTF/PDF documents) and main functions/classes where recognized, on demand, without reading whole files into context. Bounded; reports truncation.","inputSchema":{"type":"object","properties":{"path":{"type":"string"}},"required":[]}},
    {"name":"file_history","description":"List previous versions of a file, or restore one. Omit revision to list; pass revision to restore path in-place, or pass both revision and destination to save that revision to a separate file without overwriting the current file.","inputSchema":{"type":"object","properties":{"path":{"type":"string"},"revision":{"type":"string"},"destination":{"type":"string","description":"Optional target path to save the restored revision to, leaving path untouched (e.g. copy_2.html)."}},"required":["path"]}},
    {"name":"code_check","description":"Check a file without running it (omit check and run): syntax plus static analysis (Python: undefined names, unused imports, modules not installed; HTML/CSS/JS: local files that do not exist, ids that scripts look up but the page lacks). Languages without a compiler here get only a generic syntax read (ok:null, advisory). Directory: pass only path to list the project's own checks without running them; pass run=true with a listed check ID to run one (full-PC only).","inputSchema":{"type":"object","properties":{"path":{"type":"string"},"check":{"type":"string"},"run":{"type":"boolean"},"timeout":{"type":"integer","minimum":1,"maximum":120}},"required":["path"]}},
    {"name": "draft_resume", "description": "Resume the latest saved draft in this conversation without regenerating it. Takes no arguments.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "fs_list", "description": "List a directory.",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string", "description": "Relative to the working folder (default .), or an absolute PC path when Full-PC access is enabled."}}}},
    {"name": "fs_read", "description": "Read UTF-8 text with numbered lines: the whole file, or only line to end_line.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string", "description": "Relative to the working folder (e.g. notes.txt), or an absolute PC path when Full-PC access is enabled. Must be a file; use fs_list for directories."},
         "line": {"type": "integer", "minimum": 1, "description": "First line to show, 1-based. Omit (with end_line) for the whole file."},
         "end_line": {"type": "integer", "minimum": 1, "description": "Last line to show (inclusive); default: the end of the file."}},
         "required": ["path"]}},
    {"name": "doc_read", "description": "Extract text, tables and metadata from PDF, Word (.docx), Excel (.xlsx), PowerPoint (.pptx), OpenDocument, EPUB, RTF, HTML, XML, CSV, TXT, Markdown and JSON.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string", "description": "Relative to the working folder (e.g. report.pdf), or an absolute PC path when Full-PC access is enabled."},
         "pages": {"type": "string", "description": "Optional 1-based page/slide/sheet range, e.g. '1-5' or '1,3,6'."},
         "mode": {"type": "string", "enum": ["auto", "markdown", "text", "tables"], "description": "Optional extraction format override."},
         "offset": {"type": "integer", "minimum": 0, "description": "Starting character offset; default 0."},
         "max_chars": {"type": "integer", "minimum": 0, "description": "Internal character limit."}},
         "required": ["path"]}},
    {"name": "fs_write", "description": "Write UTF-8 text; creates parent directories and replaces existing files.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string", "description": "Relative to the working folder (e.g. notes.txt), or an absolute PC path when Full-PC access is enabled."},
         "content": {"type": "string", "description": "UTF-8 text."}}, "required": ["path", "content"]}},
    # fs_edit es la via para cambiar algo que ya esta escrito: el reemplazo exige coincidencia
    # unica, asi que el modelo no puede limitarse a vomitar otra version del fichero entero.
    # Lote todo-o-nada: varios cambios en una sola llamada ahorran rondas de prefill, y si uno no
    # cuadra no se escribe nada (así lo hace Unsloth con edits:[{old_string,new_string}]).
    {"name": "fs_edit", "description": "Replace exact blocks in an existing file. Use old_text/new_text or atomic edits=[{old_text,new_text}] (up to 12 per call). Match once, or set all=true.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string", "description": "Relative to the working folder (e.g. notes.txt), or an absolute PC path when Full-PC access is enabled."},
         "old_text": {"type": "string", "description": "Exact text to replace."},
         "new_text": {"type": "string", "description": "Replacement; empty to delete."},
         "all": {"type": "boolean", "description": "Replace every match; default false."},
         "edits": {"type": "array", "maxItems": 12, "description": "Up to 12 atomic replacements applied all or nothing, instead of old_text/new_text.",
                   "items": {"type": "object", "properties": {
                       "old_text": {"type": "string", "description": "Exact existing text block to replace."},
                       "new_text": {"type": "string", "description": "Replacement text (empty string deletes)."},
                       "all": {"type": "boolean", "description": "Replace every match (default false)."}},
                    "required": ["old_text", "new_text"]}}},
         "required": ["path"]}},
    {"name": "web_render", "description": "Render HTML. The path may include ?query and #fragment. In Sandbox the headless renderer runs inside the Windows process container (network blocked, workspace files only); in Full-PC it runs normally. Reports runtime errors, log output, visible text and scene/camera/instance diagnostics. Not a visual quality guarantee.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string", "description": "Relative to the working folder (e.g. index.html), or an absolute PC path when Full-PC access is enabled. May include ?query and #fragment."},
         "wait_ms": {"type": "integer", "minimum": 500, "maximum": 40000,
                     "description": "Wait in milliseconds; default 2200."},
         "sample_pixels": {"type": "boolean", "description": "Sample canvas pixels; slower."},
         "diagnostics": {"type":"boolean","description":"Inspect scene geometry and transforms; default true."}},
         "required": ["path"]}},
    # Copiar/pegar por referencia: lo que mueve texto sin que el modelo lo teclee token a token.
    {"name": "fs_search", "description": "Search files under path by glob and/or text/regex. Default path is '.', any directory with Full-PC access. Put literal text or a regex pattern in contains (regex=true for a regular expression). Skips binary files, symlinks and files over max_file_bytes; reports skipped counts. Returns bounded path/line matches.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string", "description": "Directory or file to search; default ."},
         "glob": {"type": "string", "description": "Glob such as **/*.py; default **/*"},
         "contains": {"type": "string", "description": "Literal text, or a regex pattern when regex=true."},
         "regex": {"type": "boolean", "description": "Treat contains as a regular expression."},
         "case_sensitive": {"type": "boolean", "description": "Default false."},
         "max_results": {"type": "integer", "minimum": 1, "maximum": 500, "description": "Default 80."},
         "max_file_bytes": {"type": "integer", "minimum": 1024, "maximum": 5000000, "description": "Skip larger files; default 2 MB."}}}},
    {"name": "fs_manage", "description": "Move, RENAME, copy, delete, stat or create folders for WHOLE files/folders (text or binary). To rename or move a whole file pass action='move' with path and destination (the new path or new name). There is no 'inspect' action, stat reports size and dates. Pass action='copy'/'move' with path, destination, and overwrite=true if replacing an existing file; destructive actions require recursive=true for non-empty directories. For partial line edits/pastes, use fs_edit or fs_copy.",
     "inputSchema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["mkdir", "delete", "move", "copy", "stat"],
                    "description": "mkdir, delete, move, copy or stat. Rename is move to a new name; there is no inspect action."},
         "path": {"type": "string", "description": "Source path."},
         "destination": {"type": "string", "description": "Destination for move/copy."},
         "recursive": {"type": "boolean", "description": "Required for non-empty directory delete/copy."},
         "overwrite": {"type": "boolean", "description": "Replace destination if it exists."}},
         "required": ["action", "path"]}},
    {"name": "fs_copy", "description": "Copy or move selected LINES of UTF-8 text between files (text lines only). To move, rename or copy a WHOLE file/folder use fs_manage (action=move or copy), not fs_copy. mode: new=create/replace whole destination, insert_before=insert before anchor, insert_after=insert after anchor, replace=replace anchor. cut=true moves lines. Omit line/end_line for all lines.",
     "inputSchema": {"type": "object", "properties": {
         "source": {"type": "string", "description": "Source path."},
         "destination": {"type": "string", "description": "Destination path."},
         "line": {"type": "integer", "minimum": 1, "description": "First line, 1-based."},
         "end_line": {"type": "integer", "minimum": 1, "description": "Last line, inclusive."},
         "anchor": {"type": "string", "description": "Destination line or range, e.g. 24 or 24-31."},
         "mode": {"type": "string", "enum": ["new", "insert_before", "insert_after", "replace"]},
         "cut": {"type": "boolean", "description": "Move instead of copying."}},
         "required": ["source", "destination"]}},
    {"name": "terminal", "description": "Run a Windows cmd (default) or PowerShell command; not bash (no ls/cat/grep/which). "
        "Each call starts in the working folder unless persistent=true or pty=true (shared visible console, Full-PC only). "
        "Returns exit code, stdout and stderr. In Sandbox it runs offline inside the Windows process container "
        "(cmd built-ins + python; PowerShell cmdlets only). Background jobs and persistent/PTY console need Full-PC access. Use fs_list/fs_read for files.",
     "inputSchema": {"type": "object", "properties": {
         "command": {"type": "string", "description": "Command to run (required for action='run' or 'start')."},
         "shell": {"type": "string", "enum": ["cmd", "powershell", "pwsh"], "default": "cmd"},
         "timeout": {"type": "integer", "minimum": 5, "maximum": 300, "description": "Seconds; omit for user settings."},
         "background": {"type": "boolean", "description": "Start without waiting (Full-PC only); manage with job(action='wait'|'status'|'list'|'stop'|'input')."},
         "interactive": {"type": "boolean", "description": "With background=true, keep stdin open for job(action='input'); with persistent=true/pty=true, launch without waiting."},
         "persistent": {"type": "boolean", "description": "Run in the shared visible console keeping cwd/env (Full-PC only). Omit/false for an independent command."},
         "pty": {"type": "boolean", "description": "Run in a native Windows ConPTY terminal (Full-PC; implies persistent=true) for TTY apps (timeout /t, ReadKey, REPLs, wizards) and real Ctrl+C. ConPTY is a screen renderer and can coalesce very fast high-volume output; use a structured persistent console when exact full stdout is required. cmd PTY cannot report exit codes; PowerShell PTY reports the per-command exit code and preserves $LASTEXITCODE across prompts."},
         "tab_id": {"type": "string", "description": "Target console tab ID (e.g. 't2'), or 'new' to open a dedicated tab. Using an unknown ID errors; action='tabs' lists existing tabs."},
         "tab_action": {"type": "string", "enum": ["list", "new", "close"], "description": "With action='tabs': list (default), new (optional title), or close (requires tab_id)."},
         "title": {"type": "string", "description": "Title for a new console tab with action='tabs', tab_action='new'."},
         "raw": {"type": "boolean", "description": "With action='input', send text as raw keystrokes without adding Enter."},
         "action": {"type": "string", "enum": ["run", "start", "wait", "status", "input", "signal", "stop", "clear", "tabs"], "default": "run",
                    "description": "run (waits), start (no wait), wait, status, input, signal, stop, clear, or tabs (list/new/close with tab_action). Non-run actions imply persistent=true."},
          "input": {"type": "string", "description": "Stdin text to send (with action='input', or pre-fed on action='run'/'start' for a structured console). In PTY mode pre-fed input is rejected because unread input would run as the next shell command: start without input, wait for the prompt and send each answer with action='input'. Send PTY answers only when an interactive prompt is waiting; unread lines can still become later shell commands."},
         "until": {"type": "string", "description": "With action='wait' or 'input', return as soon as new output contains this text."},
         "signal": {"type": "string", "enum": ["ctrl_c", "ctrl_d", "ctrl_z", "esc", "kill"], "default": "ctrl_c",
                    "description": "Control signal for action='signal' (ctrl_c waits briefly and reports if the command is still running; PTY keeps the session, structured may reset the shell if it cannot interrupt and says so in note; ctrl_d/ctrl_z require a running PTY program; esc is PTY-only; kill resets the session but leaves the tab open)."}}, "required": []}},
    {"name": "job", "description": "Manage background shell jobs started with terminal(background=true). action: wait=wait for finish or until='ready text'; status=read new output without waiting; list=list all jobs; input=send stdin line (interactive jobs); stop=terminate a job.",
     "inputSchema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["wait", "status", "list", "input", "stop"], "default": "wait"},
         "job_id": {"type": "string", "description": "Job ID returned by terminal (required for wait, status, input, stop)."},
         "input": {"type": "string", "description": "Text line to send to stdin (required for action='input')."},
         "timeout": {"type": "integer", "minimum": 1, "maximum": 600, "description": "Seconds to wait (action=wait); default 60."},
         "until": {"type": "string", "description": "Stop waiting when new output contains this text (action=wait), e.g. 'ready'."}}}},
    {"name": "job_wait", "description": "Wait for a background shell job to finish, or until its output shows a given text (e.g. a server's ready line), and return the output that is new since the last check. Prefer this over repeated job_status polling.",
     "inputSchema": {"type": "object", "properties": {"job_id": {"type": "string"}, "timeout": {"type": "integer", "minimum": 1, "maximum": 600, "description": "Seconds; default 60."},
         "until": {"type": "string", "description": "Return as soon as the new output contains this text (case-insensitive), e.g. \"ready\" or \"listening on\"."}}, "required": ["job_id"]}},
    {"name": "job_status", "description": "Return the current status of a background job and the output that is new since the last check, without waiting.",
     "inputSchema": {"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]}},
    {"name": "job_list", "description": "List background shell jobs and their state.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "job_stop", "description": "Stop a background shell job and its process tree.",
     "inputSchema": {"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]}},
    {"name": "browser", "description": "Visible V-Agent browser; works with panel closed. Actions: open|navigate (url; new_tab, tab_index; local: workspace policy), search (query; google|bing|duckduckgo) [queries[], tab: all|images|news|videos], open_tabs (urls[]), read_tabs (tab_indices[]), tabs (list|new|switch|close; tab_index, url), snapshot, text, scroll (down|up|top|bottom), click|fill (selector), press (key; selector optional), eval (script), upload (selector, paths), back, forward, reload, release, close. Use tab_index for any tab; open_tabs/read_tabs/queries[] run tabs in parallel with === TAB === blocks. snapshot: page text, modals, selectors, absolute link URLs, auto-handled JS dialogs. Follow links, then snapshot. Search results may redirect: click selector, use final url in reply; never decode redirects with eval. On CAPTCHA, switch engine/ask user. Agent keeps control until turn end; closing panel does not release it. Done: release (panel stays) or close (hides and releases). eval only for specific advanced extraction. Downloads never prompt: files land in the conversation Sandbox by default; snapshot/click replies list their saved paths. Optional save_dir chooses another allowed folder.",
     "inputSchema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["open","navigate","search","open_tabs","read_tabs","tabs","snapshot","text","scroll","click","fill","press","eval","upload","back","forward","reload","close","release"]},
         "url": {"type": "string", "description": "http(s) URL or local file path/URL for open/navigate/tabs(new), subject to workspace access."},
         "urls": {"type": "array", "items": {"type": "string"}, "description": "URLs to open and read in parallel for action=open_tabs (recommended: 2-6 at a time for speed and context)."},
         "queries": {"type": "array", "items": {"type": "string"}, "description": "Search queries to run in separate tabs in parallel for action=search (recommended: 2-4 at a time)."},
         "new_tab": {"type": "boolean", "description": "Open in a new browser tab instead of replacing the active tab (open/navigate/search)."},
         "tab_action": {"type": "string", "enum": list(BROWSER_TAB_ACTIONS), "default": "list",
                        "description": "For action=tabs: list, new (optional url), switch (tab_index), or close (optional tab_index)."},
         "tab_index": {"type": "integer", "minimum": 0, "description": "0-based browser tab index for any action (use this for tab numbers, never tab)."},
         "tab_indices": {"type": "array", "items": {"type": "integer", "minimum": 0},
                         "description": "Optional list of 0-based tab indices for action=read_tabs (omit to read all loaded tabs)."},
         "mode": {"type": "string", "enum": ["text", "snapshot", "none"], "default": "text",
                  "description": "Extraction mode: text (default), snapshot (with selectors), or none (open_tabs only)."},
         "query": {"type": "string", "description": "Single search query for action=search (not a URL)."},
         "engine": {"type": "string", "enum": list(BROWSER_SEARCH_ENGINES), "default": BROWSER_DEFAULT_SEARCH_ENGINE,
                    "description": "Search engine for action=search: google (default), bing, or duckduckgo."},
         "tab": {"type": "string", "enum": list(BROWSER_SEARCH_TABS), "default": "all",
                 "description": "Search category only for action=search: all (default), images, news, or videos. Never a tab number; use tab_index."},
         "direction": {"type": "string", "enum": list(BROWSER_SCROLL_DIRECTIONS), "default": "down",
                       "description": "Scroll direction for action=scroll: down (default), up, top, or bottom (browser only; mouse uses up/down)."},
         "selector": {"type": "string", "description": "CSS selector, usually from snapshot. Required for click, fill and upload; optional for press."},
         "text": {"type": "string", "description": "Value for fill (text, visible <select> label, or 'true'/'false' for checkbox/radio). For press use key instead (text is accepted as a key alias)."},
         "paths": {"type": "array", "items": {"type": "string"}, "description": "Files for upload: relative to the workspace, or absolute with Full-PC access."},
         "save_dir": {"type": "string", "description": "Optional download folder (workspace-relative, or absolute with Full-PC access). Default: the conversation's Sandbox folder. The folder is created if needed. Downloads never ask for permission; use this only when the user asked for another location."},
         "key": {"type": "string", "description": "Key for press, e.g. Enter."},
         "script": {"type": "string", "description": "JavaScript expression for eval."},
         "timeout": {"type": "integer", "minimum": 5, "maximum": 90, "description": "Seconds; default 40."}},
         "required": ["action"]}},
    {"name": "console", "description": "Run in the shared V-Agent console that the user sees. The shell session persists cwd and environment. Actions: run, status, stop, clear. Full-PC only.",
     "inputSchema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["run","status","stop","clear"], "default": "run"},
         "command": {"type": "string", "description": "Command; may span lines."},
         "shell": {"type": "string", "enum": ["powershell","cmd"], "default": "powershell"},
         "timeout": {"type": "integer", "minimum": 5, "maximum": 300, "description": "Seconds to wait (default from settings)."}},
         "required": []}},
]


JOBS = {}
JOBS_LOCK = threading.RLock()

# The call in progress, for a cancel from the user (stdio_worker CANCEL_LINE): only its own command is stopped.
# Stopping the whole worker, as before, also ended every background job the model had started (a dev server).
CANCELLED = threading.Event()
_RUN_LOCK = threading.Lock()
_RUN = {"active": False, "process": None}


def _kill_tree(pid):
    try:
        subprocess.run([os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe"),
                        "/F", "/T", "/PID", str(pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        pass


def cancel_current():
    """Stop all foreground calls in progress (their processes or waits); background jobs keep running."""
    with _RUN_LOCK:
        if not _RUN["active"]:
            return
        CANCELLED.set()
        procs = [p for p in _RUN.get("by_thread", {}).values() if p is not None]
        if _RUN.get("process") is not None and _RUN["process"] not in procs:
            procs.append(_RUN["process"])
    for process in procs:
        if process.poll() is None:
            _kill_tree(process.pid)


def _format_exit_code(code):
    """Format an exit code cleanly, annotating 32-bit Windows signed/unsigned negative & NTSTATUS codes."""
    if code is None:
        return 'none'
    if isinstance(code, int) and not isinstance(code, bool):
        if 0x80000000 <= code <= 0xFFFFFFFF:
            return f"{code} ({code - 0x100000000} / 0x{code:08X})"
        if -0x80000000 <= code < 0:
            u32 = code + 0x100000000
            return f"{code} ({u32} / 0x{u32:08X})"
    return str(code)


def _foreground(process):
    """Record the command this thread waits for, so a cancel can stop all concurrent calls; stop at once after cancel."""
    tid = threading.get_ident()
    with _RUN_LOCK:
        by_thread = _RUN.setdefault("by_thread", {})
        if process is None:
            by_thread.pop(tid, None)
        else:
            by_thread[tid] = process
        _RUN["process"] = process
        cancelled = CANCELLED.is_set()
    if cancelled and process is not None and process.poll() is None:
        _kill_tree(process.pid)


def _ps_has_top_level_block(text):
    """True when a PowerShell script begins with optional comments/attributes followed by param()/begin/process/end."""
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in ' \t\r\n':
            i += 1
            continue
        if ch == '<' and text[i:i + 2] == '<#':
            end = text.find('#>', i + 2)
            if end < 0:
                return False
            i = end + 2
            continue
        if ch == '#':
            end = text.find('\n', i + 1)
            i = n if end < 0 else end + 1
            continue
        if ch == '[':
            depth = 1
            i += 1
            quote = None
            while i < n and depth > 0:
                c = text[i]
                if quote:
                    if quote == "'" and c == "'":
                        if i + 1 < n and text[i + 1] == "'":
                            i += 2
                            continue
                        quote = None
                    elif quote == '"' and c == '`' and i + 1 < n:
                        i += 2
                        continue
                    elif quote == '"' and c == '"':
                        quote = None
                else:
                    if c in ("'", '"'):
                        quote = c
                    elif c == '<' and text[i:i + 2] == '<#':
                        end = text.find('#>', i + 2)
                        if end < 0:
                            return False
                        i = end + 2
                        continue
                    elif c == '#':
                        end = text.find('\n', i + 1)
                        i = n if end < 0 else end + 1
                        continue
                    elif c == '[':
                        depth += 1
                    elif c == ']':
                        depth -= 1
                i += 1
            if depth != 0:
                return False
            continue
        return bool(re.match(r'(?:param\s*\(|begin\s*\{|process\s*\{|end\s*\{)', text[i:], re.I))
    return False


def _background_argv(command: str, mode: str, *, allow_stdin: bool = False):
    windows = os.environ.get("SystemRoot", r"C:\Windows")
    environment = os.environ.copy()
    environment.pop('STRATA_PC_ACCESS_KEY', None)
    import shell_hygiene
    # PYTHONUNBUFFERED among them: a job's output must arrive while it runs, not only when it ends.
    environment.update(shell_hygiene.QUIET_ENV)
    if mode == "cmd":
        executable = os.path.join(windows, "System32", "cmd.exe")
        if chr(10) in command.strip():
            # Several lines: a batch file (cmd /c would run only the first line); removed when the job ends.
            batch = _temp_batch(command)
            environment["STRATA_MCP_BATCH"] = batch
            argv = f'"{executable}" /d /s /c ""{batch}""'
        else:
            environment["STRATA_MCP_COMMAND"] = command.replace("\r\n", "\n").replace("\r", "\n").strip()
            argv = (f'"{executable}" /d /v:on /s /c "chcp 65001<nul >nul & '
                    f'"{executable}" /d /q /v:off /s /c "!STRATA_MCP_COMMAND!""')
    elif mode in ("powershell", "pwsh"):
        if mode == "powershell":
            for _k in list(environment.keys()):
                if _k.upper() == "PSMODULEPATH":
                    environment.pop(_k, None)
        if mode == "pwsh":
            executable = shell_hygiene.pwsh_executable()
            if not executable:
                raise ValueError("pwsh (PowerShell 7) is not installed on this PC; use shell='powershell' or shell='cmd'.")
        else:
            executable = os.path.join(windows, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        nl = chr(10)
        # Extract leading comments (#... and <#...#>) and `using ...` statements so `using` stays
        # at the very top of the script and [CmdletBinding()]/param()/begin/process/end work cleanly.
        pos = 0
        leading_prefix = []
        _head_re = re.compile(r'\s*(?:<#[\s\S]*?#>|#[^\n]*(?:\n|$)|using\b[^\n]*(?:\n|$))', re.I)
        while pos < len(command):
            m = _head_re.match(command, pos)
            if not m or m.end() == pos:
                break
            leading_prefix.append(m.group(0))
            pos = m.end()
        has_using = any(re.search(r'(?im)^\s*using\b', seg) for seg in leading_prefix)
        setup_prefix = (''.join(leading_prefix).rstrip('\r\n') + nl) if has_using else ''
        ps_body = command[pos:] if has_using else command
        has_top_level_block = _ps_has_top_level_block(ps_body)
        if has_top_level_block:
            run_section = (
                "$__va_err0 = $Error.Count;" + nl +
                "& {" + nl + ps_body + nl + "}" + nl +
                "if (-not $? -or $Error.Count -gt $__va_err0) { if ($Error.Count -gt $__va_err0) { exit 1 }; if ($LASTEXITCODE) { exit $LASTEXITCODE }; exit 1 }"
            )
        else:
            run_section = (
                "$__va_err0 = $Error.Count;" + nl +
                "try {" + nl + ps_body + nl +
                "if (-not $?) { if ($Error.Count -gt $__va_err0) { exit 1 }; if ($LASTEXITCODE) { exit $LASTEXITCODE }; exit 1 }" + nl +
                "} catch { [Console]::Error.WriteLine($_.ToString()); exit 1 }"
            )
        script = (setup_prefix + "$ProgressPreference = 'SilentlyContinue'; "
                  "[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false); "
                  "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
                  "$OutputEncoding = [Console]::OutputEncoding; $ErrorActionPreference = 'Continue'; "
                  + ("$PSDefaultParameterValues['Get-Content:Encoding']='utf8'; "
                     "$PSDefaultParameterValues['Out-File:Encoding']='utf8'; "
                     "$PSDefaultParameterValues['Set-Content:Encoding']='utf8'; "
                     "$PSDefaultParameterValues['Add-Content:Encoding']='utf8'; "
                     "$PSDefaultParameterValues['Select-String:Encoding']='utf8'; " if mode == "powershell" else "")
                  + "$global:LASTEXITCODE = $null; "
                  # Error messages in English for the model (Windows writes them in the system language).
                  "[System.Threading.Thread]::CurrentThread.CurrentUICulture = 'en-US';" + nl +
                  run_section)
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        if len(encoded) > 28000:
            # Scripts > ~10.5 KB exceed Windows' 32,767-char CreateProcess command-line limit as
            # -EncodedCommand (WinError 206). Load from a self-deleting temp UTF-8 file into a
            # ScriptBlock so $PSScriptRoot/$PSCommandPath stay empty (matching -EncodedCommand).
            import tempfile
            fd, ps_path = tempfile.mkstemp(prefix="va-ps-", suffix=".ps1")
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
                fh.write(script + nl)
            environment["STRATA_MCP_BATCH"] = ps_path
            q_path = ps_path.replace("'", "''")
            runner = (
                f"try {{ $__va_src = [System.IO.File]::ReadAllText('{q_path}', [System.Text.Encoding]::UTF8); "
                f"Remove-Item -LiteralPath '{q_path}' -Force -ErrorAction SilentlyContinue; "
                f"& ([ScriptBlock]::Create($__va_src)); "
                f"$ec = if (-not $?) {{ if ($LASTEXITCODE) {{ $LASTEXITCODE }} else {{ 1 }} }} else {{ 0 }} }} "
                f"finally {{ Remove-Item -LiteralPath '{q_path}' -Force -ErrorAction SilentlyContinue }}; exit $ec"
            )
            encoded = base64.b64encode(runner.encode("utf-16-le")).decode("ascii")
        flags = ["-NoLogo", "-NoProfile"] + ([] if allow_stdin else ["-NonInteractive"]) + ["-OutputFormat", "Text", "-EncodedCommand", encoded]
        argv = [executable, *flags]
    else:
        raise ValueError("shell must be cmd, powershell, or pwsh")
    return argv, environment

def _start_background(args, policy):
    import shell_hygiene
    command = args.get("command")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("command must contain a non-empty command string")
    try:
        command.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("Command contains invalid Unicode surrogate characters.") from None
    with JOBS_LOCK:
        if len([job for job in JOBS.values() if job["process"].poll() is None]) >= 12:
            raise ValueError("Too many background jobs running; wait for or stop one first.")
        # Finished jobs keep up to 200 KB of output each; in a long session they piled up for good.
        finished = [key for key, job in JOBS.items() if job["process"].poll() is not None]
        for key in finished[:max(0, len(finished) - 20)]:
            JOBS.pop(key, None)
    shell_mode = shell_hygiene.resolve_windows_shell(args.get("shell") or "cmd", full_access=True)
    interactive = bool(args.get("interactive", False))
    argv, environment = _background_argv(command, shell_mode, allow_stdin=interactive)
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    # Bytes, not text mode: text mode turns every \r of a progress bar into a new line, and the job's
    # output became hundreds of lines; shell_hygiene.clean collapses them when the \r are kept.
    stdin_mode = subprocess.PIPE if interactive else subprocess.DEVNULL
    process = subprocess.Popen(argv, stdin=stdin_mode, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=str(policy.root),
                               env=environment, creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=startup)
    job_obj = None
    try:
        import win_conpty
        job_obj = win_conpty.JobObject()
        if not job_obj.assign(int(process._handle)):
            job_obj.close()
            job_obj = None
    except Exception:
        job_obj = None
    ident = uuid.uuid4().hex[:10]
    job = {"id": ident, "process": process, "job_obj": job_obj, "batch": environment.get("STRATA_MCP_BATCH"),
           "lines": collections.deque(), "chars": 0, "kept": 0, "read": 0,
           "command": command[:500], "started": time.time(), "exit": None, "interactive": interactive, "shell": shell_mode}
    with JOBS_LOCK:
        JOBS[ident] = job
    def _split_incomplete_utf8(data):
        # Hold back 1-3 trailing bytes only if they form an incomplete multi-byte UTF-8 sequence.
        n = len(data)
        for back in range(1, min(4, n + 1)):
            b = data[n - back]
            if b < 0x80:
                return data, b""
            if (b & 0xC0) == 0xC0:
                need = 2 if (b & 0xE0) == 0xC0 else 3 if (b & 0xF0) == 0xE0 else 4 if (b & 0xF8) == 0xF0 else 0
                if need and back < need:
                    return data[:n - back], data[n - back:]
                return data, b""
        return data, b""

    def reader():
        assert process.stdout is not None
        pending_bytes = b""
        try:
            fd = process.stdout.fileno()
            while True:
                try:
                    raw = os.read(fd, 4096)
                except OSError:
                    break
                if not raw:
                    break
                buf = pending_bytes + raw
                ready, pending_bytes = _split_incomplete_utf8(buf)
                if ready:
                    chunk = shell_hygiene.decode(ready)
                    if chunk:
                        with JOBS_LOCK:
                            _job_append(job, chunk)
            if pending_bytes:
                chunk = shell_hygiene.decode(pending_bytes)
                if chunk:
                    with JOBS_LOCK:
                        _job_append(job, chunk)
            process.wait()
            with JOBS_LOCK:
                job["exit"] = process.returncode
        finally:
            try:
                process.stdout.close()
            except OSError:
                pass
            if interactive and process.stdin:
                try:
                    process.stdin.close()
                except OSError:
                    pass
            if environment.get("STRATA_MCP_BATCH"):
                try:
                    os.unlink(environment["STRATA_MCP_BATCH"])
                except OSError:
                    pass
    threading.Thread(target=reader, daemon=True).start()
    reply = {"job_id": ident, "status": "running", "command": command[:500], "interactive": interactive,
             "hint": ("Use pc__job(action='input', job_id=..., input=...) to send stdin, and pc__job(action='wait', job_id=...) for output."
                      if interactive else
                      "Use pc__job(action='wait', job_id=...) once with this id; for a server pass until with a word it prints when ready (e.g. until=\"Serving\" or until=\"listening\"); do not poll.")}
    notes = shell_hygiene.command_notes(command, shell_mode, interactive=interactive).replace("\n[note] ", " ").strip()
    if notes:
        reply["note"] = notes
    return json.dumps(reply, ensure_ascii=False)


# A job keeps its most recent output (a server's log grows for hours; its latest lines matter most) and
# each check returns only what is new since the previous one, instead of the same 40,000 characters again.
JOB_BUFFER = 200000
JOB_REPLY = 12000
JOB_QUIET = 15


def _job_append(job, line):
    total_len = len(line)
    start_pos = job["chars"]
    job["chars"] += total_len
    if total_len > JOB_BUFFER:
        trimmed = total_len - JOB_BUFFER
        line = line[-JOB_BUFFER:]
        start_pos += trimmed
    job["lines"].append((start_pos, line))
    job["kept"] += len(line)
    while job["kept"] > JOB_BUFFER and len(job["lines"]) > 1:
        job["kept"] -= len(job["lines"].popleft()[1])


def _job_new_text(job):
    """Output since the previous check (cleaned), and whether part of it was dropped or shortened."""
    import shell_hygiene
    read = job["read"]
    parts = [line[max(0, read - start):] for start, line in job["lines"] if start + len(line) > read]
    first = job["lines"][0][0] if job["lines"] else job["chars"]
    dropped = max(0, first - read)
    text = shell_hygiene.clean("".join(parts))
    if len(text) > JOB_REPLY:
        head, tail = JOB_REPLY // 6, JOB_REPLY - JOB_REPLY // 6
        text = text[:head] + "\n[... %d characters omitted ...]\n" % (len(text) - head - tail) + text[-tail:]
    if dropped:
        text = "[... %d earlier characters were not kept ...]\n" % dropped + text
    return text


def _job_view(job, include_output=True):
    code = job["process"].poll()
    # A job ended by job_stop was "completed" with taskkill's exit code 1, as if the program had finished and failed.
    stopped = code is not None and job.get("stopped")
    view = {"job_id": job["id"], "status": "running" if code is None else "stopped" if stopped else "completed",
            "exit_code": None if stopped else code, "chars": job["chars"], "elapsed_s": round(time.time() - job["started"], 1),
            "interactive": bool(job.get("interactive"))}
    if include_output:
        import shell_hygiene
        text = _job_new_text(job)
        if not text and code is not None and job["chars"]:
            # Nothing new and the job is over: its last lines again, said to be already shown.
            text = shell_hygiene.clean("".join(line for _, line in job["lines"]))[-2000:]
            view["already_shown"] = True
        job["read"] = job["chars"]
        if job.get("batch"):
            text = _replace_console_wrapper_path(text, job["batch"])
        if code not in (0, None) and not stopped:
            hint = shell_hygiene.failure_hint(
                job.get("command") or "", text,
                interactive=bool(job.get("interactive")), shell=job.get("shell"))
            if hint and hint.strip() not in text:
                text = (text + hint).strip()
        view["output"] = text
    return view


def _job(job_id):
    with JOBS_LOCK:
        job = JOBS.get(str(job_id))
    if job is None:
        raise ValueError("job_id does not exist.")
    return job


def job(args):
    action = str(args.get("action") or "wait").strip().lower()
    if action == "list":
        return job_list(args)
    if action not in ("wait", "status", "input", "stop"):
        raise ValueError(f"Invalid job action {action!r}; valid actions are: wait, status, list, input, stop.")
    if not str(args.get("job_id") or "").strip():
        raise ValueError(f"job_id is required for job(action={action!r}); call job(action='list') to see running job IDs.")
    if action == "wait":
        return job_wait(args)
    if action == "status":
        return job_status(args)
    if action == "input":
        return job_input(args)
    return job_stop(args)


def job_input(args):
    job = _job(args.get("job_id"))
    text = args.get("input")
    if not isinstance(text, str) or len(text) > 16000:
        raise ValueError("input must be a string (max 16000 chars).")
    if not job.get("interactive") or job["process"].stdin is None:
        raise ValueError("This job was not started with interactive=true. Re-start it with background=true and interactive=true to send stdin.")
    if job["process"].poll() is not None:
        raise ValueError("Job is no longer running.")
    import shell_hygiene
    payload = shell_hygiene.format_stdin(text, job.get("shell") or "cmd")
    try:
        if (job.get("shell") or "cmd") == "cmd" and "\r\n" in payload:
            lines = payload.split("\r\n")
            if lines and lines[-1] == "":
                lines = lines[:-1]
            for idx, ln in enumerate(lines):
                job["process"].stdin.write((ln + "\r\n").encode("utf-8"))
                job["process"].stdin.flush()
                if idx + 1 < len(lines):
                    time.sleep(0.05)
        else:
            job["process"].stdin.write(payload.encode("utf-8"))
            job["process"].stdin.flush()
    except (OSError, ValueError):
        raise ValueError("Could not write to job stdin (process closed stdin).") from None
    with JOBS_LOCK:
        view = _job_view(job, include_output=False)
    view["sent_chars"] = len(payload)
    return json.dumps(view, ensure_ascii=False)


def job_wait(args):
    """Until the job ends, `until` appears in its new output (a server's "ready" line), or the timeout."""
    job = _job(args.get("job_id"))
    raw_timeout = args.get("timeout")
    timeout = _parse_timeout(raw_timeout, 60, 1, 600)
    import shell_hygiene as _sh_wait
    until = _sh_wait._ANSI.sub("", str(args.get("until") or "")).strip().lower()
    deadline = time.monotonic() + timeout
    found = quiet = False
    last_chars, last_change = job["chars"], time.monotonic()
    while time.monotonic() < deadline and job["process"].poll() is None and not CANCELLED.is_set():
        if until:
            import shell_hygiene
            with JOBS_LOCK:
                fresh_raw = "".join(line for start, line in job["lines"] if start + len(line) > job["read"])
            fresh = shell_hygiene._ANSI.sub("", fresh_raw).lower()
            if until in fresh:
                found = True
                break
            if job["chars"] != last_chars:
                last_chars, last_change = job["chars"], time.monotonic()
            elif last_chars and time.monotonic() - last_change >= JOB_QUIET:
                # The awaited text never came but the program printed and then went quiet (a server waiting
                # for requests prints nothing more): return what it said instead of the whole timeout.
                quiet = True
                break
        time.sleep(0.2)
    if job["process"].poll() is not None:
        # The process has ended, but its reader may still be taking the last lines from the pipe (often the
        # error): wait for it to finish (it records the exit code when it has read everything).
        settle = time.monotonic() + 3
        while job.get("exit") is None and time.monotonic() < settle:
            time.sleep(0.05)
    with JOBS_LOCK:
        view = _job_view(job)
    if CANCELLED.is_set():
        view["note"] = "Waiting was stopped by the user; the job itself keeps running."
    if until:
        view["until_found"] = found or until in view.get("output", "").lower()
        if quiet and not view["until_found"]:
            view["note"] = ("The text in until did not appear, but the job printed this and has been quiet for %d s. "
                            "Read the output to see whether it is ready." % JOB_QUIET)
    return json.dumps(view, ensure_ascii=False)


def job_status(args):
    job = _job(args.get("job_id"))
    with JOBS_LOCK:
        return json.dumps(_job_view(job, include_output=True), ensure_ascii=False)


def job_list(args):
    with JOBS_LOCK:
        return json.dumps([_job_view(job, include_output=False) for job in JOBS.values()], ensure_ascii=False)


def job_stop(args):
    job = _job(args.get("job_id"))
    was_running = job["process"].poll() is None
    if was_running:
        job["stopped"] = True
        if job["process"].stdin:
            try:
                job["process"].stdin.close()
            except OSError:
                pass
    job_obj = job.get("job_obj")
    if job_obj is not None:
        try:
            job_obj.terminate(1)
            job_obj.wait_empty(3)
        except Exception:
            pass
        try:
            job_obj.close()
        except Exception:
            pass
        job["job_obj"] = None
    if was_running and job["process"].poll() is None:
        try:
            subprocess.run([os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe"),
                            "/F", "/T", "/PID", str(job["process"].pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired):
            try:
                job["process"].kill()
            except OSError:
                pass
    if was_running:
        try:
            job["process"].wait(timeout=1.5)
        except (OSError, subprocess.TimeoutExpired):
            pass
    with JOBS_LOCK:
        return json.dumps(_job_view(job), ensure_ascii=False)


def ok(text, cap=None):
    # fs_read/doc_read pass cap=0: a file the model asked to read is never cut here.
    if isinstance(text, str) and any(0xD800 <= ord(ch) <= 0xDFFF for ch in text):
        text = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    cap=options('pc')['max_result_chars'] if cap is None else cap
    if cap and len(text) > cap:
        # Cabeza y cola, como Goose/Crush: lo que suele importar de un comando que falla esta al
        # principio (lo que intento) y al final (el error + hints/notes). Keep len(trozo) <= cap
        # strictly and report the exact omitted count.
        tail = min(600, max(0, cap // 3))
        marker_guess = "\n[... truncated %d characters ...]\n" % len(text)
        if len(marker_guess) >= cap:
            compact = "[... truncated ...]"
            trozo = compact[:cap] if len(compact) > cap else text[:max(0, cap - len(compact))] + compact
            return {"content": [{"type": "text", "text": trozo[:cap]}]}
        avail = cap - len(marker_guess)
        if tail > avail:
            tail = avail // 2
        cabeza = max(0, cap - tail - len(marker_guess))
        omitted = max(0, len(text) - cabeza - tail)
        marker = "\n[... truncated %d characters ...]\n" % omitted
        # Recompute cabeza & omitted once so len(trozo) <= cap AND marker count matches actual omitted chars.
        cabeza = max(0, cap - tail - len(marker))
        omitted = max(0, len(text) - cabeza - tail)
        marker = "\n[... truncated %d characters ...]\n" % omitted
        cabeza = max(0, min(cabeza, cap - tail - len(marker)))
        trozo = text[:cabeza] + marker + (text[-tail:] if tail else "")
        return {"content": [{"type": "text", "text": trozo}]}
    return {"content": [{"type": "text", "text": text}]}


def command_failure_hint(command, stderr):
    """Local compatibility hint only on a matching failure; never rewrite commands.

    Keep normal schemas/prompts and successful outputs unchanged. Do not read
    credential files or print authentication tokens to diagnose an old HF API.
    """
    if not shutil.which('hf'):
        return ''
    legacy_cli = re.search(r'(?i)\bhuggingface-cli(?:\.exe)?\b', command) and (
        'no se reconoce' in stderr or 'not recognized' in stderr or 'not found' in stderr)
    legacy_module = 'huggingface_hub.__main__' in stderr
    legacy_api = "cannot import name 'HfFolder'" in stderr and 'huggingface_hub' in stderr
    if legacy_cli or legacy_module or legacy_api:
        return '\n[hint] Installed HF CLI: hf. Account (read-only): hf auth whoami. Commands: hf --help.'
    return ''


def _temp_batch(command):
    import shell_hygiene
    fd, path = tempfile.mkstemp(prefix="val-cmd-", suffix=".cmd")
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as file:
        file.write(shell_hygiene.batch_script(command))
    return path


def _save_output(policy, text):
    """Full output of a long command, in the working folder, for fs_read; its relative path or None."""
    try:
        if isinstance(text, str) and any(0xD800 <= ord(ch) <= 0xDFFF for ch in text):
            text = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
        folder = pathlib.Path(policy.root) / "outputs"
        try:
            from access_policy import _is_link_or_junction
            if folder.exists() and _is_link_or_junction(folder):
                return None
        except Exception:
            pass
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / ("shell-%s-%s.txt" % (time.strftime("%Y%m%d-%H%M%S"), uuid.uuid4().hex[:6]))
        path.write_text(text, encoding="utf-8", errors="replace")
        return "outputs/" + path.name
    except OSError:
        return None


def shell_run(args, policy=None):
    policy = POLICY if policy is None else policy
    command = args.get("command")
    if not isinstance(command, str) or not command.strip() or "\x00" in command:
        raise ValueError("command must contain a shell command.")
    try:
        command.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("Command contains invalid Unicode surrogate characters.") from None
    raw_mode = args.get("shell") or "cmd"
    cwd = str(policy.root)
    raw_t = args.get("timeout")
    timeout = _parse_timeout(raw_t, options("pc")["command_timeout"], 5, 300)
    windows = os.environ.get("SystemRoot", r"C:\Windows")
    import shell_hygiene
    mode = shell_hygiene.resolve_windows_shell(raw_mode, full_access=True)
    stdin_text = args.get("input")
    if stdin_text is not None:
        if not isinstance(stdin_text, str) or len(stdin_text) > 16000:
            raise ValueError("input must be a string (max 16000 chars).")
        try:
            stdin_text.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("Input contains invalid Unicode surrogate characters.") from None
    # The same command line as a background job (one place: cmd's code page and quoting, PowerShell's
    # UTF-8 and exit code), so both ways of running a command behave alike.
    argv, environment = _background_argv(command, mode, allow_stdin=stdin_text is not None)
    batch = environment.get("STRATA_MCP_BATCH")
    # A hidden console lets chcp take effect for cmd and its children. Without a
    # console Windows falls back to OEM encoding and loses non-ASCII characters.
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = subprocess.SW_HIDE
    # Temp files avoid pipe handle inheritance deadlocks when a command spawns a GUI app (e.g. start notepad),
    # and a seekable temp file for stdin also prevents cmd.exe `set /p` from discarding lines buffered on a pipe.
    timed_out = False
    with tempfile.TemporaryFile() as out_file, tempfile.TemporaryFile() as err_file, tempfile.TemporaryFile() as in_file:
        if stdin_text is not None:
            payload_in = shell_hygiene.format_stdin(stdin_text, mode)
            in_file.write(payload_in.encode("utf-8"))
            in_file.flush()
            in_file.seek(0)
            stdin_mode = in_file
        else:
            stdin_mode = subprocess.DEVNULL
        p = subprocess.Popen(argv, stdin=stdin_mode, stdout=out_file, stderr=err_file, cwd=cwd,
                             env=environment, creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=startup)
        _foreground(p)
        try:
            p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                subprocess.run([os.path.join(windows, "System32", "taskkill.exe"), "/F", "/T", "/PID", str(p.pid)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, subprocess.TimeoutExpired):
                pass
            p.kill()
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        out_file.seek(0)
        err_file.seek(0)
        stdout = out_file.read()
        stderr = err_file.read()
    if batch:
        try:
            os.unlink(batch)
        except OSError:
            pass
    out = shell_hygiene.clean(shell_hygiene.decode(stdout)).strip()
    err = shell_hygiene.clean(shell_hygiene.decode(stderr)).strip()
    if batch:
        out = _replace_console_wrapper_path(out, batch)
        err = _replace_console_wrapper_path(err, batch)
    # A command killed at its time limit has no exit code of its own: the 1 taskkill leaves read as the program's.
    exit_text = "none (stopped at the time limit)" if timed_out else _format_exit_code(p.returncode)
    result = f"exit={exit_text}\nshell={mode}\ncwd={cwd}\n[stdout]\n" + (out or "(no output)")
    if err:
        result += "\n[stderr]\n" + err
    notes = shell_hygiene.command_notes(command, mode, interactive=stdin_text is not None)
    max_chars = options("pc")["max_result_chars"]
    result = shell_hygiene.fit_output(result, max(400, max_chars - len(notes)), lambda text: _save_output(policy, text))
    result += notes
    _foreground(None)
    if (not timed_out and p.returncode == 0 and err
            and re.search(r'La l[ií]nea (?:escrita|de comandos) es demasiado larga|The (?:input|command) line is too long', err, re.I)):
        # A nested cmd.exe can reject its own too-long command line while the outer PowerShell
        # exits 0. The error is visible in [stderr], but the usual failure hint would not be shown.
        result = shell_hygiene.add_hint(result, shell_hygiene.failure_hint(
            command, err, interactive=stdin_text is not None))
    if CANCELLED.is_set():
        raise RuntimeError("Stopped by the user before it finished.\n" + result)
    if timed_out:
        raise RuntimeError(f"Timed out ({timeout}s).\n" + result +
                           shell_hygiene.failure_hint(command, out + "\n" + err, timed_out=True))
    if p.returncode:
        raise RuntimeError(shell_hygiene.add_hint(result, command_failure_hint(command, err) or
                                                  shell_hygiene.failure_hint(command, out + "\n" + err, interactive=stdin_text is not None, shell=mode)))
    return result


def _raya(texto, posicion):
    """Numero de linea (1-based) de una posicion dentro de `texto`."""
    return texto.count("\n", 0, posicion) + 1


def _busca(texto, viejo):
    """([(inicio, fin)], modo) donde encaja `viejo`: exacto, o tolerando el sangrado.

    Lo del sangrado es de aider (replace_part_with_missing_leading_whitespace): el modelo
    reescribe el bloque con otra indentacion y aun asi se puede aplicar, en vez de gastarse
    una ronda pidiendole que lo intente otra vez.
    """
    spans, i = [], texto.find(viejo)
    while i >= 0:
        spans.append((i, i + len(viejo)))
        i = texto.find(viejo, i + 1)
    if spans:
        return spans, "exact"
    lineas = texto.splitlines(keepends=True)
    objetivo = [l.strip() for l in viejo.splitlines()]
    if not objetivo:
        return [], "empty"
    # Se comparan lineas completas sin su sangrado (ni el fin de linea: el modelo casi nunca
    # deja el salto de linea donde lo deja el fichero).
    despojadas = [l.strip() for l in lineas]
    k = len(objetivo)
    for inicio in range(len(despojadas) - k + 1):
        if despojadas[inicio:inicio + k] == objetivo:
            a = sum(len(l) for l in lineas[:inicio])
            cubierto = "".join(lineas[inicio:inicio + k])
            # Keep the trailing newline when old_text itself ends with one, otherwise keep it off so a
            # single-line old_text does not eat the line break and merge with the following line.
            fin = a + len(cubierto) if viejo.endswith(("\n", "\r")) else a + len(cubierto.rstrip("\r\n"))
            spans.append((a, fin))
    return spans, "indent-tolerant"


def _cercanas(texto, viejo):
    """Pistas cuando no encontro nada: lineas parecidas con su numero (el 'Did you mean' de aider)."""
    lineas = texto.splitlines()
    objetivo = [l.strip() for l in viejo.splitlines() if l.strip()][:3]
    pistas = []
    for q in objetivo:
        for n, l in enumerate(lineas, 1):
            si_esta = q in l
            si_no = (not si_esta) and difflib.SequenceMatcher(None, q, l.strip()).ratio() > 0.75
            if si_esta or si_no:
                pistas.append("  line %d: %s" % (n, l.strip()[:90]))
                break
    if not pistas:
        return ""
    return ("\nSimilar text:\n%s\nRead this area with fs_read, then retry fs_edit with the "
            "exact original text, including indentation." % "\n".join(pistas[:3]))


def _sin_numeros(texto):
    """The message without its line and column numbers: the same error moved by an edit is not a new one."""
    return re.sub(r"\d+", "#", str(texto))


def _errores_nuevos(antes, despues):
    """Los errores de la version nueva que no estaban ya en la anterior (umbral de SWE-agent).

    Compared without numbers: an edit that adds lines above an existing error moves its line number, and that
    error was reported as "introduced" by the edit and the edit refused."""
    # A compiler returns all its diagnostics in one text (rustc, javac): compared whole, fixing one of two errors
    # changed the text and the fix was refused as "new errors". Compared line by line, only lines naming an error.
    def partes(e):
        # Only the lines that name an error, without the totals ("aborting due to 2 previous errors" became
        # "1 previous error" when one of two errors was fixed, and that fix was refused as a new error).
        lineas = [l.strip() for l in str(e).splitlines()
                  if re.search(r"(?i)\berror\b", l) and not re.search(r"(?i)aborting due to|^\s*\d+\s+errors?\s*$|could not compile", l)]
        return {_sin_numeros(l) for l in lineas} or {_sin_numeros(e)}
    previos = set().union(*[partes(e) for e in antes.get("errores", [])]) if antes.get("errores") else set()
    return [e for e in despues.get("errores", []) if not partes(e) <= previos]


def syntax_fallback_caveat(path):
    import syntax_fallback
    nombre = syntax_fallback.GRAMMARS.get(os.path.splitext(str(path))[1].lower(), (None, None, "this language"))[2]
    return syntax_fallback.CAVEAT % nombre


def aviso_escritura(path, contenido):
    """Aviso cuando lo escrito llega cortado, sin bloquear la escritura.

    Visto en vivo el 2026-11-03: al modelo le pidieron una llamada TRUNCADA a proposito y el
    motor la completó él (cadena sin cerrar incluida), así que llegó como llamada válida y el
    agente escribió 14 caracteres en un .html. El fichero se escribe igual -eso no lo decide el
    harness sin avisar- pero el texto de vuelta le dice que está incompleto, para que no narre
    un éxito sobre un documento a medias.
    """
    suf = os.path.splitext(str(path))[1].lower()
    if suf not in (".html", ".htm", ".js", ".mjs", ".cjs", ".py", ".json"):
        return ""
    avisos = []
    if suf in (".html", ".htm") and "</html>" not in str(contenido).lower():
        avisos.append("No closing </html> tag; this may be an HTML fragment. Check completeness only if a full document was requested.")
    if not avisos:
        return ""
    return "\n[File note] " + "; ".join(avisos)


def recibo_diff(anterior, nuevo, contexto=2, max_chars=1100):
    """Recibo del cambio en diff unificado, con los numeros de linea de cada bloque.

    Copiado de como lo hace Unsloth Studio (`_edit_file_receipt`): en vez de obligar al modelo a
    releerse el fichero para confirmar que su edicion aterrizo -que cuesta prefill y otra ronda-,
    se le devuelve el diff. Corto y con `n=2` de contexto para no inflar el contexto.
    """
    import difflib
    lineas = list(difflib.unified_diff(anterior.splitlines(), nuevo.splitlines(),
                                       fromfile="before", tofile="after", lineterm="", n=contexto))
    if not lineas:
        return "\nNo change: file is unchanged."
    cuerpo = "\n".join(lineas[2:])
    if len(cuerpo) > max_chars:
        cuerpo = cuerpo[:max_chars] + "\n... (diff truncated)"
    return "\nChange diff:\n" + cuerpo


def pista_de_linea(errores):
    """De un error de consola con pila, decir que linea es y con que ventana mirarla.

    Es lo que convierte el informe en una edicion dirigida: el modelo sabe el numero, pide ese
    corte con fs_read y cambia solo ese bloque con fs_edit.
    """
    pistas = []
    for e in (errores or [])[:3]:
        m = re.search(r"([\w.\-/\\]+\.(?:html\.strata-candidata\.html|html|htm|mjs|cjs|js)):(\d+)", str(e))
        if not m:
            continue
        fname = os.path.basename(m.group(1)).replace(".html.strata-candidata.html", ".html")
        n = int(m.group(2))
        pistas.append("%s line %d (read only with fs_read(path, line=%d, end_line=%d), then edit only that "
                      "block with fs_edit; old_text excludes the line number)" % (fname, n, max(1, n - 9), n + 14))
    if not pistas:
        return ""
    return "\nInspect: " + "; ".join(dict.fromkeys(pistas)) + "."


def comprueba_ejecucion(path, full_access=False, root=None):
    """Tras escribir o editar una pagina, se abre de verdad y se trae lo que salio.

    Es la pieza que falta para poder 'editar solo lo errado': sin ejecutarla, el modelo solo puede
    volver a escribir el fichero entero a ver si ahora suena bien. Con la consola del navegador en
    la mano y el numero de linea del fallo, va con fs_read(linea=...) y fs_edit al punto.

    Espera CORTA a proposito (STRATA_AGENT_WRITE_RENDER_MS, 1500 ms): esto va en el resultado de
    cada escritura, y los errores que importan -import que falla, SyntaxError, variable sin definir
    en el modulo- salen en el primer segundo. Medido: sin teto fijo cada escritura costaba 45-78 s
    con una escena de ~20k voxels en SwiftShader. Las escenas completas se comprueban con
    pc__web_render, donde el modelo pone la espera que haga falta. Se apaga con
    STRATA_AGENT_WRITE_RENDER=0.
    """
    suf = os.path.splitext(str(path))[1].lower()
    if suf not in (".html", ".htm"):
        return ""
    if not full_access and not root:
        return ("\n(browser runtime check skipped: no Sandbox workspace root was supplied; "
                "the file was still syntax-checked.)")
    if os.environ.get("STRATA_AGENT_WRITE_RENDER", "1") == "0":
        return ""
    espera = int(os.environ.get("STRATA_AGENT_WRITE_RENDER_MS", "1500"))
    # 3D pages (Three.js / WebGL / canvas) need a few more seconds for the module to load, and they
    # get the scene diagnostics (camera, instances, moving parts penetrating static voxels) in the
    # write result itself: small models rarely call pc__web_render on their own. Still capped.
    try:
        fuente = pathlib.Path(path).read_text(encoding="utf-8", errors="replace")[:400000]
    except OSError:
        fuente = ""
    escena = bool(re.search(r"\bthree\b|three\.module|webgl|<canvas|babylon", fuente, re.I))
    if escena:
        espera = max(espera, int(os.environ.get("STRATA_AGENT_WRITE_RENDER_3D_MS", "4500")))
    try:
        import render_check
        informe = (render_check.resumen(path, espera_ms=espera, diagnostics=escena) if full_access
                   else render_check.resumen_sandbox(path, root, espera_ms=espera, diagnostics=escena))
    except Exception as error:
        return "\n(browser check skipped: %s)" % str(error)[:90]
    if informe.get("error"):
        # No es la pagina rota: es el entorno que no llego a verla terminar. Decirlo como error
        # mandaria al modelo a arreglar algo que no esta mal.
        return ("\n(Check did not finish within %d ms: %s. This does not prove the page is broken. "
                "Use pc__web_render with a larger wait_ms for a full check.)"
                % (espera, informe["error"]))
    texto = informe.get("resumen") or ""
    if informe.get("errores"):
        texto += pista_de_linea(informe["errores"])
        texto += ("\nDo not rewrite the whole file. Edit the affected block with fs_edit "
                  "(exact old_text without line numbers), use atomic edits=[...], or "
                  "move existing text with fs_copy by line number without retyping it.")
    return "\n" + texto


def ejecuta_contenido(contenido, original):
    """Ejecutar ESTE contenido en el navegador, en una copia al lado del original.

    La copia va en la misma carpeta y con la misma extension para que las rutas relativas y el CDN
    se comporten igual que en el fichero de verdad. Devuelve el informe de render_check.
    """
    import render_check
    sufijo = os.path.splitext(str(original))[1] or ".html"
    tmp = pathlib.Path(str(original) + ".strata-candidata" + sufijo)
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(contenido)
        return render_check.resumen(str(tmp),diagnostics=False)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _clave_error(e):
    """El error reducido a su mensaje, sin fichero ni numero de linea.

    Dos cosas hacian imposible comparar tal cual: (1) la copia candidata se prueba como
    `pagina.strata-candidata.html` y el navegador escribe ese nombre en la cabecera y en la pila,
    y (2) en cuanto el cambio añade una linea, la MISMA excepcion sube de posicion. Comparar las
    cadenas completas convertia un error preexistente en "nuevo" y rechazaba cambios inocentes.
    Se guarda solo la primera linea (el mensaje de la excepcion), que es lo que identifica el fallo.
    """
    primero = str(e).splitlines()[0] if str(e).strip() else ""
    primero = re.sub(r"[\w.\-]*\.strata-candidata\.html", " ", primero)
    primero = re.sub(r"[\w.\-]+\.(html|htm|js|mjs)", " ", primero)
    return " ".join(primero.lower().split())


def errores_nuevos(informe, anterior):
    """Solo los errores de consola que la pagina no daba antes del cambio (regla de SWE-agent)."""
    if not informe or not (informe.get("errores") or []):
        return []
    previos = {_clave_error(e) for e in ((anterior or {}).get("errores") or [])}
    return [e for e in informe["errores"] if _clave_error(e) not in previos]


def _rango(valor, por_defecto=None):
    """'12' -> (12,12); '12-14' -> (12,14); nada -> por_defecto."""
    if valor is None or valor == "":
        return por_defecto
    texto = str(valor).strip()
    if "-" in texto:
        a, b = texto.split("-", 1)
        return int(a), int(b)
    n = int(texto)
    return n, n


def _corta_escribe(path, texto, prefijo, workspace=None):
    """Escribir entero, atomico (temporal + replace + fsync), como fs_write/fs_edit."""
    if workspace is not None:
        VERSIONS.capture(path, workspace)
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=parent,
                                         prefix=prefijo, suffix=".tmp", delete=False) as f:
            pending = f.name
            f.write(texto)
            f.flush()
            os.fsync(f.fileno())
        os.replace(pending, path)
        pending = None
    finally:
        if pending is not None:
            os.unlink(pending)


def _missing_source_hint(origen, policy):
    """Describe what actually exists nearby so a model does not rewrite a file from scratch on a wrong path."""
    root = pathlib.Path(policy.root)
    base_name = os.path.basename(str(origen)).lower()
    matches = []
    try:
        for idx, candidate in enumerate(root.rglob("*")):
            if idx >= 1500:
                break
            if candidate.is_file() and candidate.name.lower() == base_name:
                try:
                    matches.append(str(candidate.relative_to(root)).replace("\\", "/"))
                except ValueError:
                    matches.append(str(candidate))
                if len(matches) >= 5:
                    break
    except OSError:
        pass
    if matches:
        return " Found matching file(s) in workspace: %s." % ", ".join(matches)
    probe = pathlib.Path(origen).parent
    if not probe.is_dir():
        probe = root
    try:
        entries = sorted(p.name + ("/" if p.is_dir() else "") for p in probe.iterdir())[:12]
    except OSError:
        entries = []
    if entries:
        return " Files in %s: %s. Use fs_list/fs_search to verify paths." % (probe.name or str(probe), ", ".join(entries))
    return " The working folder is empty; use fs_list to verify paths."


def fs_copy(args, full_access, policy=None):
    policy = POLICY if policy is None else policy
    """Copiar/pegar por referencia: mueve texto de un fichero a otro SIN que el modelo lo teclee.

    Motivo medido: con ~56 tokens/s de decodificacion, "arreglar una linea" volviendo a escribir
    un HTML de 20 KB cuesta minutos y miles de tokens de contexto - y era lo que producia las 56
    versiones. Aqui el modelo dice de donde y a donde (lineas), y el texto viaja por disco.
    """
    destino_s = args.get("destino") or args.get("destination") or args.get("dest") or args.get("to")
    origen_s = args.get("desde") or args.get("source") or args.get("src") or args.get("from")
    if not isinstance(destino_s, str) or not destino_s.strip():
        raise ValueError("destination must contain a file path")
    if not isinstance(origen_s, str) or not origen_s.strip():
        raise ValueError("source must contain a source file path")
    destino = policy.path(destino_s, full_access)
    origen = policy.path(origen_s, full_access)
    if not os.path.exists(origen):
        raise ValueError("source file does not exist: %s.%s" % (origen, _missing_source_hint(origen, policy)))
    if os.path.isdir(origen):
        raise ValueError("%s is a directory, not a text file; use fs_manage to copy or move directories." % origen)
    raw_modo = str(args.get("modo") or args.get("mode") or "").strip().lower()
    mode_aliases = {"new": "nuevo", "overwrite": "nuevo", "replace": "reemplazar",
                    "before": "pegar_antes", "insert_before": "pegar_antes",
                    "after": "pegar_despues", "insert_after": "pegar_despues"}
    modo = mode_aliases.get(raw_modo, raw_modo) or None
    if os.path.isdir(destino):
        if modo in (None, "nuevo"):
            destino = pathlib.Path(destino) / pathlib.Path(origen).name
        else:
            raise ValueError("%s is a directory; pass a destination file path to fs_copy or use fs_manage." % destino)
    try:
        # newline="": line breaks exactly as they are. Text mode turned CRLF into LF, so a copy or a cut rewrote a
        # whole Windows file with other line endings (fs_edit keeps them).
        with open(origen, "rb") as f:
            origen_bom = "﻿" if f.read(3) == b"\xef\xbb\xbf" else ""
        with open(origen, "r", encoding="utf-8-sig", errors="strict", newline="") as f:
            lineas_origen = f.read().splitlines(keepends=True)
    except UnicodeDecodeError:
        raise ValueError("%s is not valid UTF-8 text; use fs_manage(action='copy') to copy binary or whole files." % origen) from None
    total_o = len(lineas_origen)
    linea_arg = args.get("linea") if args.get("linea") not in (None, "") else (args.get("start_line") if args.get("start_line") not in (None, "") else args.get("start"))
    hasta_arg = args.get("hasta") if args.get("hasta") not in (None, "") else (args.get("end_line") if args.get("end_line") not in (None, "") else args.get("end"))
    ancla_arg = args.get("ancla") if args.get("ancla") not in (None, "") else args.get("anchor")
    cortar_arg = bool(args.get("cortar") or args.get("cut"))
    a, b = _rango(linea_arg, (1, total_o)) if linea_arg not in (None, "") else (1, total_o)
    if hasta_arg not in (None, ""):
        b = int(hasta_arg)
    if not (1 <= a <= total_o) or not (a <= b <= total_o):
        raise ValueError("line range %d-%d is out of bounds for %s (%d lines)" % (a, b, os.path.basename(origen), total_o))
    trozo = "".join(lineas_origen[a - 1:b])
    si_mismo = os.path.normcase(os.path.abspath(str(origen))) == os.path.normcase(os.path.abspath(str(destino)))
    if si_mismo and not cortar_arg:
        raise ValueError("source and destination are the same file (%s): copying a file onto itself duplicates or overwrites its content. Pass a different destination path (or cut=True to reorder lines inside the file)." % os.path.basename(origen))
    if not os.path.exists(destino) and modo not in (None, "nuevo"):
        raise ValueError("%s does not exist; use mode='new' (or fs_write) to create it." % destino)
    destino_existia = os.path.exists(destino)
    bom = ""
    if not os.path.exists(destino):
        texto = ""
    else:
        with open(destino, "rb") as f:
            bom = "﻿" if f.read(3) == b"\xef\xbb\xbf" else ""
        try:
            with open(destino, "r", encoding="utf-8-sig", errors="strict", newline="") as f:
                texto = f.read()
        except UnicodeDecodeError:
            raise ValueError("%s is not valid UTF-8 text; use fs_manage(action='copy') to copy binary or whole files." % destino) from None
    lineas_destino = texto.splitlines(keepends=True) if texto else []
    salto = "\r\n" if "\r\n" in texto else "\n"
    if texto and modo != "nuevo":
        # What is pasted takes the destination's line endings, so one file does not end up with both.
        trozo = trozo.replace("\r\n", "\n")
        if salto == "\r\n":
            trozo = trozo.replace("\n", "\r\n")

    def une(antes, trozo, despues):
        # A file's last line often has no line break: pasted next to it, two lines became one ("delta" +
        # "start" -> "deltastart"). The break is added where pieces meet, in the destination's own style.
        if antes and trozo and not antes.endswith(("\n", "\r")):
            antes += salto
        if trozo and despues and not trozo.endswith(("\n", "\r")):
            trozo += salto
        return antes + trozo + despues
    if modo in (None, "nuevo"):
        if texto.strip() and modo is None and not si_mismo and len(lineas_destino) > 3:
            raise ValueError("%s already exists with %d lines; specify mode: replace, insert_before, or "
                             "insert_after (with anchor), or new to overwrite it." % (os.path.basename(destino),
                                                                                  len(lineas_destino)))
        candidato = trozo if modo == "nuevo" or not texto else une("".join(lineas_destino), trozo, "")
    elif modo in ("pegar_antes", "pegar_despues"):
        if ancla_arg in (None, ""):
            raise ValueError("anchor is required: destination line number to paste at (e.g. 24)")
        c = int(_rango(ancla_arg)[0])
        if not (1 <= c <= max(1, len(lineas_destino))):
            raise ValueError("anchor %d is out of bounds for destination (%d lines)" % (c, len(lineas_destino)))
        i = c - 1 if modo == "pegar_antes" else c
        candidato = une("".join(lineas_destino[:i]), trozo, "".join(lineas_destino[i:]))
    elif modo == "reemplazar":
        if ancla_arg in (None, ""):
            raise ValueError("anchor is required: destination line or range to replace (e.g. 24 or 24-31)")
        c, d = _rango(ancla_arg)
        if not (1 <= c <= len(lineas_destino)) or not (c <= d <= len(lineas_destino)):
            raise ValueError("anchor %s is out of bounds for destination (%d lines)" % (ancla_arg, len(lineas_destino)))
        candidato = une("".join(lineas_destino[:c - 1]), trozo, "".join(lineas_destino[d:]))
    else:
        raise ValueError("invalid mode; use new, insert_before, insert_after, or replace")
    if cortar_arg:
        if si_mismo:
            resto = lineas_origen[:a - 1] + lineas_origen[b:]
            c = int(_rango(ancla_arg)[0]) if ancla_arg not in (None, "") else len(resto)
            if modo == "reemplazar":
                raise ValueError("cannot replace and cut within the same file at the same time; "
                                 "do it in two calls or without cut=true")
            desplazado = (c - (b - a + 1) if c > b else c) if ancla_arg not in (None, "") else len(resto)
            i = desplazado - 1 if modo == "pegar_antes" else desplazado
            i = max(0, min(i, len(resto)))
            candidato = une("".join(resto[:i]), trozo, "".join(resto[i:]))
        else:
            origen_recortado = origen_bom + "".join(lineas_origen[:a - 1] + lineas_origen[b:])
    # Write the destination first: if that fails, the source still has all its lines.  (Cutting the source first
    # lost lines when the destination failed and the rollback also failed.)
    _corta_escribe(destino, (bom if modo != "nuevo" else "") + candidato, ".strata-copy-",policy.root)
    if cortar_arg and not si_mismo:
        try:
            _corta_escribe(origen, origen_recortado, ".strata-cut-", policy.root)
        except Exception as error:
            # The destination was written before the source (never lose its lines if this first
            # write fails).  If cutting the source fails now, undo the destination too so a
            # failed cut is not left as a plain copy.
            try:
                if destino_existia:
                    _corta_escribe(destino, bom + texto, ".strata-undo-copy-", policy.root)
                else:
                    try:
                        os.unlink(destino)
                    except FileNotFoundError:
                        pass
            except Exception as undo_error:
                raise RuntimeError("%s The destination could also not be restored: %s" % (error, undo_error)) from error
            raise ValueError("%s The destination was restored; no lines were moved." % error) from error
    delta = candidato.count("\n") - texto.count("\n")
    n = b - a + 1
    accion = ("moved" if cortar_arg else "copied")
    informe = ("%d %s %s from %s (%s) to %s: %+d line%s, %d chars"
               % (n, "line" if n == 1 else "lines", accion,
                  os.path.basename(str(origen)),
                  "%d-%d" % (a, b), os.path.basename(str(destino)), delta,
                  "" if delta in (-1, 1) else "s", len(candidato)))
    salida = "%s%s" % ("pasted: " if modo != "reemplazar" else "replaced: ", informe)
    if cortar_arg:
        salida += " (cut from source%s)" % (", removed %d lines from %s" % (b - a + 1,
                                                                                  os.path.basename(str(origen)))
                                                 if not si_mismo else "")
    if not texto:
        salida += "\nDestination file created."
    _clear_resolved_drafts(policy, destino)
    recibo = recibo_diff(texto, candidato) if texto else "\nreceipt: new file (%d lines)." % (
        len(candidato.splitlines()))
    return salida + recibo + comprueba_ejecucion(destino, full_access, policy.root) + syntax_report(destino, full_access, policy.root)



# The date note V-Agent appends to the user's last message (agent.date_line). It is never file content:
# a model that copies it to the end of a file gets it removed (current and earlier wording).
DATE_NOTE = re.compile(r"\s*\[(?:System note, not part of the user's message: current date and time|Fecha y hora actual:) "
                       r"\d{4}-\d{2}-\d{2} \d{2}:\d{2} \([^)]*\)\]\s*$")

def syntax_report(path, full_access=False, root=None):
    # Every format verify.py can parse is reported on write, not only on an explicit code_check.
    import verify
    if pathlib.Path(path).suffix.lower() not in verify.COMPROBABLES:return ''
    report=verify.verificar_archivo(str(path), full_access=full_access, root=root)
    if report.get('ok') is True:
        notes=' | '.join(report.get('avisos') or [])[:600]
        return '\nChecked (syntax and static analysis); program behavior was not tested.'+('\nWarnings: '+notes if notes else '')
    if report.get('ok') is None:return '\nSyntax not checked: '+ ' | '.join(report.get('avisos') or [])[:600]
    return '\nSyntax or static check failed; file is saved. Fix only the failing block with fs_edit: '+ ' | '.join(report.get('errores') or report.get('avisos') or [])[:1200]


_UI_TEXT = None


def _english(message):
    """The visible browser and console report errors for the user (Spanish, or already translated by the page);
    the model reads English, taken from the same UI catalog."""
    global _UI_TEXT
    message = str(message or '').strip()
    if _UI_TEXT is None:
        _UI_TEXT = {}
        from runtime_paths import SOURCE_ROOT, UI_DIST
        for file in (SOURCE_ROOT / 'agent' / 'ui' / 'locales.json', UI_DIST / 'assets' / 'locales.json'):
            try:
                catalog = json.loads(file.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            for key, row in catalog.items():
                if isinstance(row, dict) and row.get('en'):
                    for text in (key, *row.values()):
                        _UI_TEXT.setdefault(str(text).strip(), row['en'])
            break
    if message in _UI_TEXT:
        return _UI_TEXT[message]
    for spanish, english in (('Respuesta de navegador no válida: ', 'Invalid browser response: '),):
        if message.startswith(spanish):
            return english + message[len(spanish):]
    return message


def _local_json(path, body=None, timeout=15):
    port = os.environ.get('STRATA_HARNESS_PORT', '19380')
    origin = 'http://127.0.0.1:' + str(port)
    data = json.dumps(body, ensure_ascii=False).encode('utf8') if body is not None else None
    headers = {'Origin': origin}
    if data is not None:
        headers['Content-Type'] = 'application/json'
    request = urllib.request.Request(origin + path, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode('utf8'))
    except urllib.error.HTTPError as error:
        try:
            payload = json.loads(error.read().decode('utf8'))
        except Exception:
            payload = {}
        raise ValueError(_english(payload.get('error')) or ('HTTP ' + str(error.code)))
    except urllib.error.URLError as error:
        if '/console' in path:
            hint = 'Use pc__terminal to run commands directly.'
            target = 'Visible V-Agent console'
        else:
            hint = 'Make sure the V-Agent desktop app is running with its window open.'
            target = 'Visible V-Agent browser'
        reason = ('connection refused: the V-Agent app is not running or not ready' if isinstance(error.reason, ConnectionRefusedError)
                  else 'timed out' if isinstance(error.reason, TimeoutError)
                  else error.reason if isinstance(error.reason, str) else type(error.reason).__name__)
        raise ValueError(f'{target} is unavailable at 127.0.0.1:{port} ({reason}). {hint}')


def _clean_snapshot_href(raw):
    return _clean_url(raw, max_len=180)


_SNAPSHOT_NOISE_LABELS = frozenset({
    'button', 'submit', 'menu', 'menú', 'more', 'más', 'more options', 'más opciones',
    'abrir menú', 'cerrar menú', 'open menu', 'close menu', 'ir al contenido',
    'skip to content', 'skip to main content', 'comentarios de accesibilidad',
    'accessibility feedback', 'buscar con la voz', 'search by voice', 'voice search',
    'buscar con una imagen', 'search by image', 'google lens', 'microsoft rewards',
    'me gusta', 'no me gusta', 'positive feedback', 'negative feedback',
    'descartar promoción', 'duck.ai', 'search assist', 'modo de ia', 'ai mode',
    'acerca de este resultado', 'about this result', 'acceder', 'compartir', 'share',
    'configuración', 'settings', 'búsqueda por imagen', 'búsqueda por imágenes',
    'borrar', 'clear', 'ir a google', 'enviar comentarios', 'send feedback', 'ver todos',
    'traducir esta página', 'translate this page', 'ver original',
    'preguntas relacionadas', 'búsquedas relacionadas', 'related searches',
    'explorar más', 'explore more', 'ver todo', 'see all', 'recompensas', 'rewards',
    'copilot', 'buscar con copilot', 'asistente de búsqueda', 'assist',
    'cualquier momento', 'any time', 'todas las regiones', 'all regions',
    'búsqueda segura', 'safesearch', 'safe search', 'guardar', 'save', 'copiar vínculo',
})
_SNAPSHOT_SEARCH_NOISE_LABELS = _SNAPSHOT_NOISE_LABELS | frozenset({
    'anuncio', 'anuncios', 'publicidad', 'patrocinado', 'patrocinada', 'patrocinados', 'patrocinadas',
    'sponsored', 'promoted', 'advertisement', 'advertisements', 'ad', 'ads', 'compra ahora', 'comprar ahora',
    'comprar', 'buy now', 'shop now', 'ir al anuncio', 'ver anuncio',
})


def _is_search_results_url(url):
    try:
        host = (urllib.parse.urlsplit(str(url or '')).hostname or '').lower()
    except ValueError:
        return False
    return bool(re.search(r'(?:^|\.)(?:google\.|bing\.com$|duckduckgo\.com$)', host))


def _is_search_ad_href(href):
    low = str(href or '').lower()
    return any(token in low for token in (
        '/aclk', 'pagead/', 'googleadservices', 'googlesyndication', 'doubleclick',
        'adservice', 'adclick', '/aclick', 'ad_provider=', 'ad_domain=', 'duckduckgo.com/y.js',
    ))


def _is_browser_captcha(url, text):
    low_url = str(url or '').lower()
    low_txt = str(text or '').lower()
    if '/sorry/' in low_url or '/cdn-cgi/challenge-platform' in low_url or '/home-error/418' in low_url:
        return True
    if ('unusual traffic' in low_txt or 'tráfico inusual' in low_txt) and ('recaptcha' in low_txt or 'robot' in low_txt):
        return True
    if 'bots use duckduckgo' in low_txt or 'confirm this search was made by a human' in low_txt:
        return True
    return False


def _format_browser_snapshot(result, max_chars=None, action='snapshot', item_budget=6000, include_hints=True, clean=None):
    if not isinstance(result, dict):
        return json.dumps(result, ensure_ascii=False)
    if result.get('ok') is False:
        return 'Browser error: ' + str(result.get('error') or 'unknown error')
    if clean is None:
        try:
            clean = bool(options('pc').get('browser_clean', True))
        except Exception:
            clean = True
    lines = []
    title = str(result.get('title') or '').strip()
    raw_url = str(result.get('url') or '').strip()
    url = _clean_snapshot_href(raw_url) or raw_url
    if title:
        lines.append('title: ' + title)
    if url:
        lines.append('url: ' + url)
    tab_count = result.get('tab_count')
    tab_index = result.get('tab_index')
    if isinstance(tab_count, int) and tab_count > 1 and isinstance(tab_index, int):
        lines.append(f'tab: {tab_index + 1}/{tab_count}')
    raw_text = str(result.get('text') or '')
    raw_html = result.get('html')
    prefix_notes = []
    if raw_text.startswith(('Browser dialogs (auto-handled):', '[Active dialog]')):
        parts_p = raw_text.split('\n\n', 1)
        prefix_notes.append(parts_p[0])
        raw_text_body = parts_p[1] if len(parts_p) > 1 else ''
    else:
        raw_text_body = raw_text
    allowed_refs = None
    if not clean:
        text = raw_text_body
    elif isinstance(raw_html, str) and raw_html.strip():
        text, allowed_refs = _extract_clean_browser_html(raw_html, page_url=url, fallback_text=raw_text_body, title=title)
        if len(raw_html) >= 449000:
            # The desktop snapshot truncates its HTML copy at 450000 characters; a ref missing
            # only because of that cut must not remove a real button from the list.
            allowed_refs = None
    else:
        text = _clean_page_text(raw_text_body, page_url=url)
    if prefix_notes:
        text = '\n\n'.join(prefix_notes + ([text] if text else []))
    captcha_blocked = _is_browser_captcha(raw_url, text)
    if captcha_blocked:
        lines.append('')
        lines.append('[CAPTCHA/bot check detected — do not attempt to bypass it. Switch search engine '
                     '(change engine parameter to a different one, or use web_search if available) or ask the user to complete it in the visible browser.]')
        return '\n'.join(lines)
    items = result.get('items') if isinstance(result.get('items'), list) else []
    item_lines = []
    omitted_items = len(items) > 60
    seen_hrefs = set()
    has_search_redirect = False
    has_links = False
    is_search = _is_search_results_url(raw_url)
    for item in items[:60]:
        if clean and allowed_refs is not None:
            ref_match = re.search(r'data-val-ref\s*=\s*["\']?([^"\'\]]+)', str(item.get('selector') or ''))
            if ref_match and ref_match.group(1) not in allowed_refs:
                continue
        raw_href = str(item.get('href') or '')
        raw_lower = raw_href.lower()
        if item.get('tag') == 'a' and raw_href.strip() and not raw_lower.startswith('javascript:'):
            has_links = True
        if '/goto?' in raw_lower or '/ck/a' in raw_lower or '/l/?uddg=' in raw_lower or (
                '/url?' in raw_lower and 'google.' in raw_lower):
            has_search_redirect = True
        label = str(item.get('text') or item.get('name') or item.get('type') or item.get('tag') or '').strip()
        label_low = label.lower()
        if clean and is_search and (label_low in _SNAPSHOT_SEARCH_NOISE_LABELS or _is_search_ad_href(raw_href)):
            continue
        if clean and item.get('tag') not in ('input', 'textarea', 'select') and (
                label_low in _SNAPSHOT_NOISE_LABELS
                or label_low.startswith(('ver original', 'see original', 'view original',
                                         'traducir esta página', 'translate this page',
                                         'acerca de este resultado', 'about this result',
                                         'ver resultados solo de ', 'only show results from '))):
            continue
        href = _clean_snapshot_href(raw_href)
        is_redirect_stub = href.rstrip('/').endswith(('/ck/a', '/goto', '/url')) or '/ck/a' in href
        if href and not is_redirect_stub and item.get('tag') == 'a':
            href_key = href.split('#')[0]
            if href_key in seen_hrefs:
                continue
            seen_hrefs.add(href_key)
        extra = []
        itype = str(item.get('type') or '').strip()
        if itype and itype.lower() != label_low and not (item.get('tag') == 'button' and itype.lower() == 'button'):
            extra.append(itype[:20])
        if href and not is_redirect_stub:
            extra.append(href[:220])
        if item.get('disabled'):
            extra.append('disabled')
        if item.get('checked'):
            extra.append('checked')
        line = '- ' + str(item.get('selector') or '') + ' · ' + label[:70] + ((' · ' + ' · '.join(extra)) if extra else '')
        if sum(len(value) + 1 for value in item_lines) + len(line) > item_budget:
            omitted_items = True
            break
        item_lines.append(line)
    images = result.get('images') if isinstance(result.get('images'), list) else []
    image_lines = []
    for img in images[:16]:
        if not isinstance(img, dict):
            continue
        ititle = str(img.get('title') or 'Image').strip()[:70]
        iurl = _clean_snapshot_href(img.get('url') or '')
        isrc = _clean_snapshot_href(img.get('image') or '')
        isize = str(img.get('size') or '').strip()
        parts = [ititle]
        if isize:
            parts.append(isize)
        if iurl:
            parts.append(iurl[:180])
        if isrc and isrc != iurl:
            parts.append('img=' + isrc[:180])
        image_lines.append('- ' + ' · '.join(parts))
    if max_chars is not None:
        reserved = sum(len(value) + 1 for value in item_lines) + sum(len(value) + 1 for value in image_lines)
        budget = max_chars - reserved - (450 if include_hints else 120)
        text_cap = max(350 if not include_hints else 500, min(max_chars, budget))
        if len(text) > text_cap:
            text = text[:text_cap] + '\n[text truncated]'
    if text:
        lines.append('')
        lines.append(text)
    if image_lines:
        lines.append('')
        lines.append('Images:')
        lines.extend(image_lines)
    if item_lines:
        lines.append('')
        lines.append('Interactive elements:')
        lines.extend(item_lines)
        if omitted_items:
            lines.append("[more elements omitted; filter with action='eval' or read content with action='text']")
    if include_hints and has_links:
        lines.append('')
        lines.append('To follow a link, use action="click" with its selector, or action="open" with a full '
                     'http(s) URL from the list. Call action="snapshot" after navigating to get the new page '
                     'and its links.')
    if include_hints and has_search_redirect:
        lines.append('')
        lines.append('Search-result links can be redirects. Use action="click" with a result selector to open it; '
                     'the click reply includes the final url. Do not decode redirect hrefs with eval.')
    downloads = result.get('downloads')
    if isinstance(downloads, list) and downloads:
        lines.append('')
        lines.append('Downloads:')
        for item in downloads[-10:]:
            if not isinstance(item, dict):
                continue
            state = str(item.get('state') or '')
            name = str(item.get('name') or '')
            path = str(item.get('path') or '')
            lines.append(f'- {name} [{state}] -> {path}')
        if include_hints:
            lines.append('Downloads go to the conversation Sandbox by default and never prompt. Tell the user '
                         'the saved path; use pc__browser save_dir to choose another allowed folder.')
    return '\n'.join(lines)


def _browser_upload_files(args, full_access, policy):
    """Read validated local files and package them for the visible browser's upload action."""
    import mimetypes
    from core_lock import check_read
    selector = args.get('selector')
    if not isinstance(selector, str) or not selector.strip():
        raise ValueError('upload requires selector: the CSS selector of an <input type="file"> from snapshot.')
    paths = args.get('paths')
    if not isinstance(paths, list) or not paths:
        raise ValueError('upload requires a non-empty paths array containing the local file paths to upload.')
    if len(paths) > BROWSER_UPLOAD_MAX_FILES:
        raise ValueError(f'upload accepts at most {BROWSER_UPLOAD_MAX_FILES} files per call.')
    files = []
    total = 0
    for raw in paths:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError('Every entry in paths must be a non-empty file path.')
        path = policy.path(raw, full_access, 'paths')
        check_read(path)
        if not path.is_file():
            raise ValueError(f'Upload file does not exist or is not a file: {raw}.')
        size = path.stat().st_size
        if size > BROWSER_UPLOAD_MAX_FILE:
            raise ValueError(f'{path.name} is larger than the {BROWSER_UPLOAD_MAX_FILE // 2**20} MB per-file upload limit.')
        try:
            data = path.read_bytes()
        except OSError as error:
            raise ValueError(f'Could not read upload file {path.name}: {error}') from error
        total += len(data)
        if total > BROWSER_UPLOAD_MAX_TOTAL:
            raise ValueError(f'The uploaded files exceed the {BROWSER_UPLOAD_MAX_TOTAL // 2**20} MB total upload limit.')
        files.append({'name': path.name, 'mime': mimetypes.guess_type(path.name)[0] or 'application/octet-stream',
                      'data': base64.b64encode(data).decode('ascii')})
    return files


def _browser_local_url(value, full_access, policy):
    """Return a file URL for a local path/file URL after the workspace policy allows it."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text:
        return value
    if text.lower().startswith('file:'):
        parsed = urllib.parse.urlsplit(text)
        if parsed.scheme.lower() != 'file' or parsed.netloc not in ('', 'localhost'):
            raise ValueError('Only local file URLs (file:///...) are allowed for browser open/navigate.')
        raw = urllib.request.url2pathname(urllib.parse.unquote(parsed.path))
        if not raw:
            raise ValueError('A local file URL needs a file path: file:///C:/path/file.html.')
        path = policy.path(raw, full_access, 'url')
    else:
        if '://' in text:
            return value
        explicit = bool(re.match(r'^[A-Za-z]:[\\/]', text) or text.startswith(('\\\\', '/', './', '../', '.\\', '..\\')))
        bare_filename = ('/' not in text and '\\' not in text and ':' not in text
                         and bool(re.search(r'\.[A-Za-z0-9]{1,8}$', text)))
        if not explicit and not bare_filename and '/' not in text and '\\' not in text:
            return value
        try:
            path = policy.path(text, full_access, 'url')
        except (AccessDenied, ValueError):
            if explicit:
                raise
            return value
        if not path.is_file():
            if explicit:
                raise ValueError(f'Local file not found: {text}.')
            return value
    if not path.is_file():
        raise ValueError(f'Local file not found: {text}.')
    return path.resolve().as_uri()


def _parse_tab_index(raw):
    if isinstance(raw, bool):
        raise ValueError('tab_index must be a non-negative integer.')
    try:
        val = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError('tab_index must be a non-negative integer.') from exc
    if val < 0:
        raise ValueError('tab_index must be a non-negative integer.')
    return val


def _format_multi_tab_results(result, mode, max_chars=None, header='Opened tabs', queries=None, engine=None, tab_kind='all'):
    if not isinstance(result, dict):
        return json.dumps(result, ensure_ascii=False)
    if result.get('ok') is False:
        return 'Browser error: ' + str(result.get('error') or 'unknown error')
    entries = result.get('results') if isinstance(result.get('results'), list) else []
    if not entries:
        return header + '\n(no tab results)'
    if max_chars is not None:
        total_budget = max(max_chars, min(36000, len(entries) * 2400))
        per_budget = max(600, min(4000, total_budget // max(1, len(entries))))
        per_items = max(600, min(2200, per_budget // 2))
    else:
        per_budget = None
        per_items = 4000
    blocks = [f"{header} ({len(entries)} tabs; total open: {result.get('tab_count', len(entries))})"]
    any_links = False
    for pos, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        t_idx = entry.get('tab_index', pos)
        tag = f"=== TAB {pos + 1} (tab_index={t_idx}) ==="
        if queries and pos < len(queries):
            tab_note = f' ({tab_kind})' if tab_kind != 'all' else ''
            tag = f"=== TAB {pos + 1} (tab_index={t_idx} | search: {engine}{tab_note} | query: {queries[pos][:120]}) ==="
        if not entry.get('ok'):
            err = str(entry.get('error') or 'failed to read tab')
            eurl = _clean_snapshot_href(entry.get('url') or '') or str(entry.get('url') or '')
            blocks.append(f"{tag}\nurl: {eurl}\nerror: {err}")
            continue
        if mode == 'none' or not isinstance(entry.get('data'), dict):
            etitle = str(entry.get('title') or '').strip()
            eurl = _clean_snapshot_href(entry.get('url') or '') or str(entry.get('url') or '')
            blocks.append(f"{tag}\ntitle: {etitle}\nurl: {eurl}")
            continue
        if mode == 'snapshot' and entry['data'].get('items'):
            any_links = True
        formatted = _format_browser_snapshot(
            entry['data'], per_budget,
            action='snapshot' if mode == 'snapshot' else 'text',
            item_budget=per_items, include_hints=False,
        )
        blocks.append(f"{tag}\n{formatted}")
    if any_links:
        blocks.append('Pass tab_index with click/snapshot/text to act on a specific tab, or open_tabs(urls=[...]) to read multiple links in parallel.')
    return '\n\n'.join(blocks)


def _browser_tool(args, full_access=False, policy=None):
    action = args.get('action')
    if isinstance(action, str):
        low = action.strip().lower()
        if low in ('extract', 'read', 'get_text', 'content'):
            action = 'text'
            args = {**args, 'action': 'text'}
        elif low in ('tabs_list', 'list_tabs'):
            action = 'tabs'
            args = {**args, 'action': 'tabs'}
            args.setdefault('tab_action', 'list')
        elif low in ('keypress', 'press_key', 'hotkey'):
            action = 'press'
            args = {**args, 'action': 'press'}
        elif low != action:
            action = low
    if action == 'press' and not str(args.get('key') or '').strip() and args.get('text') is not None:
        args = {**args, 'key': args.get('text')}
        args.pop('text', None)
    if action != 'search' and isinstance(args.get('tab'), (int, str)) and not isinstance(args.get('tab'), bool):
        raw_tab = args.get('tab')
        numeric = raw_tab if isinstance(raw_tab, int) else (int(raw_tab.strip()) if raw_tab.strip().isdigit() else None)
        if numeric is not None:
            args = {**args, 'tab_index': args.get('tab_index', numeric)}
            args.pop('tab', None)
        elif isinstance(raw_tab, str) and raw_tab.strip():
            raise ValueError('tab is the search section only for action="search". Use tab_index for a 0-based browser tab number and tab_action for tabs switch/close.')
    if action == 'tabs' and not args.get('tab_action'):
        # Same shorthand resolution as the model-facing normalizer: a numeric tab means switch, a URL means new.
        if args.get('tab_index') is not None:
            args = {**args, 'tab_action': 'switch'}
        elif args.get('url'):
            args = {**args, 'tab_action': 'new'}
    policy = POLICY if policy is None else policy
    allowed = {'open','navigate','search','open_tabs','read_tabs','tabs','snapshot','text','scroll','click','fill','press','eval','upload','back','forward','reload','close','release'}
    if action not in allowed:
        # Naming the accepted actions turns a guessing loop into one correction. There is no
        # screenshot or generic "read": snapshots and text are how a page is read here.
        hint = ''
        if action in ('screenshot', 'capture', 'image'):
            hint = ' This browser has no screenshots: use snapshot for the page structure or text for its words.'
        elif action in ('read', 'get_text', 'content', 'extract'):
            hint = ' Use text (or snapshot when you need selectors).'
        raise ValueError('Unsupported browser action "%s".%s Valid actions: %s.'
                         % (action or '', hint, ', '.join(sorted(allowed))))
    if action in ('click', 'fill') and not str(args.get('selector') or '').strip():
        raise ValueError('selector (CSS selector from snapshot) is required for action="%s".' % action)
    if action == 'eval' and not str(args.get('script') or '').strip():
        raise ValueError('script (JavaScript expression) is required for action="eval".')
    timeout = max(5, min(int(args.get('timeout') or 40), 90))
    # Optional folder for files the browser downloads (validated now, never trusted from the UI).
    download_dir = None
    if isinstance(args.get('save_dir'), str) and args['save_dir'].strip():
        download_dir = str(policy.path(args['save_dir'], full_access))
    elif args.get('save_dir') not in (None, ''):
        raise ValueError('save_dir must be a folder path.')
    if action == 'search':
        raw_queries = args.get('queries')
        engine = str(args.get('engine') or BROWSER_DEFAULT_SEARCH_ENGINE).strip().lower()
        if engine not in BROWSER_SEARCH_ENGINES:
            raise ValueError('Search engine must be one of: ' + ', '.join(BROWSER_SEARCH_ENGINES) + '.')
        tab = str(args.get('tab') or 'all').strip().lower()
        if tab not in BROWSER_SEARCH_TABS:
            raise ValueError('Search tab must be one of: ' + ', '.join(BROWSER_SEARCH_TABS) + '.')
        if isinstance(raw_queries, list) and raw_queries:
            queries = [str(q or '').strip() for q in raw_queries if str(q or '').strip()]
            if not queries:
                raise ValueError('queries must contain at least one non-empty search string.')
            urls = [_browser_search_url(engine, q, tab) for q in queries]
            search_args = {'urls': urls, 'mode': 'snapshot'}
            if download_dir: search_args['download_dir'] = download_dir
            data = _local_json('/api/harness/browser',
                               {'action': 'open_tabs', 'args': search_args,
                                'timeout': max(1, timeout - 5)},
                               timeout=timeout + 5)
            return _format_multi_tab_results(data.get('result'), 'snapshot', None, 'Parallel search results',
                                             queries=queries, engine=engine, tab_kind=tab)
        query = str(args.get('query') or '').strip()
        if not query:
            raise ValueError('query is required for browser search.')
        url = _browser_search_url(engine, query, tab)
        nav_args = {'url': url}
        if download_dir: nav_args['download_dir'] = download_dir
        if args.get('new_tab'):
            nav_args['new_tab'] = True
        elif args.get('tab_index') is not None:
            nav_args['tab_index'] = _parse_tab_index(args['tab_index'])
        nav_data = _local_json('/api/harness/browser',
                               {'action': 'navigate', 'args': nav_args, 'timeout': max(1, timeout - 5)},
                               timeout=timeout + 5)
        snap_args = {}
        nav_res = nav_data.get('result') if isinstance(nav_data, dict) else None
        if isinstance(nav_res, dict) and nav_res.get('tab_id'):
            snap_args['tab_id'] = nav_res['tab_id']
        data = _local_json('/api/harness/browser',
                           {'action': 'snapshot', 'args': snap_args, 'timeout': max(1, timeout - 5)},
                           timeout=timeout + 5)
        tab_note = f' ({tab})' if tab != 'all' else ''
        snap = data.get('result')
        if isinstance(snap, dict) and snap.get('ok') is False:
            return _format_browser_snapshot(snap, None, action='snapshot')
        formatted = _format_browser_snapshot(snap, None, action='snapshot')
        note = ''
        body_after_url = formatted.split('\n\n', 1)[1] if '\n\n' in formatted else ''
        body_text_only = body_after_url.split('\nInteractive elements:', 1)[0].strip()
        if (isinstance(snap, dict) and snap.get('ok') is not False and '[CAPTCHA/bot check' not in formatted
                and not body_text_only and 'Interactive elements:' not in formatted):
            note = ("\n\n[No readable results on this page: the search engine may be showing an empty JavaScript shell, consent or bot-check page. "
                    "Try action='snapshot' to inspect current selectors, switch engine (bing/google), or use web_search if available.]")
        return (f"search: {engine}{tab_note}\nquery: {query[:200]}\n\n" + formatted + note)
    if action == 'open_tabs':
        raw_urls = args.get('urls')
        if not isinstance(raw_urls, list) or not raw_urls:
            raise ValueError('open_tabs requires a non-empty urls array.')
        urls = [_browser_local_url(str(u or '').strip(), full_access, policy) for u in raw_urls if str(u or '').strip()]
        if not urls:
            raise ValueError('open_tabs requires at least one valid URL.')
        mode = str(args.get('mode') or 'text').strip().lower()
        if mode not in ('text', 'snapshot', 'none'):
            raise ValueError('mode must be one of: text, snapshot, none.')
        open_args = {'urls': urls, 'mode': mode}
        if download_dir: open_args['download_dir'] = download_dir
        data = _local_json('/api/harness/browser',
                           {'action': 'open_tabs', 'args': open_args,
                            'timeout': max(1, timeout - 5)},
                           timeout=timeout + 5)
        return _format_multi_tab_results(data.get('result'), mode, None, 'Opened tabs')
    if action == 'read_tabs':
        mode = str(args.get('mode') or 'text').strip().lower()
        if mode not in ('text', 'snapshot'):
            raise ValueError('mode for read_tabs must be text or snapshot.')
        payload = {'mode': mode}
        raw_indices = args.get('tab_indices')
        if raw_indices is not None:
            if not isinstance(raw_indices, list) or not raw_indices:
                raise ValueError('tab_indices must be a non-empty array of non-negative integers.')
            payload['tab_indices'] = [_parse_tab_index(i) for i in raw_indices]
        data = _local_json('/api/harness/browser',
                           {'action': 'read_tabs', 'args': payload, 'timeout': max(1, timeout - 5)},
                           timeout=timeout + 5)
        return _format_multi_tab_results(data.get('result'), mode, None, 'Open tabs snapshot' if mode == 'snapshot' else 'Open tabs content')
    if action == 'tabs':
        tab_action = str(args.get('tab_action') or 'list').strip().lower()
        if tab_action not in BROWSER_TAB_ACTIONS:
            raise ValueError('tab_action must be one of: ' + ', '.join(BROWSER_TAB_ACTIONS) + '.')
        payload = {'tab_action': tab_action}
        if download_dir: payload['download_dir'] = download_dir
        if tab_action == 'switch':
            if args.get('tab_index') is None:
                raise ValueError('tab_index is required for tabs switch.')
            payload['tab_index'] = _parse_tab_index(args['tab_index'])
        elif tab_action == 'close' and args.get('tab_index') is not None:
            payload['tab_index'] = _parse_tab_index(args['tab_index'])
        elif tab_action == 'new' and args.get('url'):
            payload['url'] = _browser_local_url(args['url'], full_access, policy)
        data = _local_json('/api/harness/browser',
                           {'action': 'tabs', 'args': payload, 'timeout': max(1, timeout - 5)},
                           timeout=timeout + 5)
        result = data.get('result')
        if isinstance(result, dict) and isinstance(result.get('tabs'), list):
            for entry in result['tabs']:
                if isinstance(entry, dict) and entry.get('url'):
                    entry['url'] = _clean_snapshot_href(entry['url']) or entry['url']
        return json.dumps(result, ensure_ascii=False)
    if action == 'scroll':
        direction = str(args.get('direction') or args.get('text') or 'down').strip().lower()
        if direction not in BROWSER_SCROLL_DIRECTIONS:
            raise ValueError('direction must be one of: ' + ', '.join(BROWSER_SCROLL_DIRECTIONS) + '.')
        payload = {'direction': direction}
    elif action == 'upload':
        payload = {'selector': args.get('selector'), 'files': _browser_upload_files(args, full_access, policy)}
    else:
        payload = {key: args[key] for key in ('url','selector','text','key','script')
                   if args.get(key) is not None}
        if action in ('open', 'navigate') and args.get('new_tab'):
            payload['new_tab'] = True
    if download_dir: payload['download_dir'] = download_dir
    if args.get('tab_index') is not None and action not in ('close', 'release'):
        payload['tab_index'] = _parse_tab_index(args['tab_index'])
    if action in ('open', 'navigate'):
        if not str(payload.get('url') or '').strip():
            raise ValueError('url is required for open/navigate.')
        payload['url'] = _browser_local_url(payload['url'], full_access, policy)
    data = _local_json('/api/harness/browser',
                       {'action': action, 'args': payload, 'timeout': max(1, timeout - 5)},
                       timeout=timeout + 5)
    result = data.get('result')
    if action in ('snapshot', 'text'):
        return _format_browser_snapshot(result, None, action=action)
    return json.dumps(result, ensure_ascii=False)


def _replace_console_wrapper_path(text, wrapper_path):
    if not wrapper_path:
        return text
    text_path = str(wrapper_path)
    cleaned = str(text or '')
    if not cleaned:
        return cleaned
    compact = None
    for variant in dict.fromkeys((text_path, text_path.replace('\\', '/'),
                                  os.path.basename(text_path))):
        if variant and variant in cleaned:
            cleaned = cleaned.replace(variant, '<console script>')
            compact = None
        if len(variant) >= 8:
            if compact is None:
                compact = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]|[\s\\]', '', cleaned)
            compact_variant = re.sub(r'[\s\\]+', '', variant)
            if not compact_variant or compact_variant not in compact:
                continue
            # The same path may be wrapped across terminal rows with SGR codes/backslashes
            # inserted by the line editor. Match it tolerating those separators.
            flexible = r'(?:\x1b\[[0-9;?]*[A-Za-z]|[\s\\])*'.join(
                re.escape(char) for char in variant)
            new_cleaned, count = re.subn(flexible, '<console script>', cleaned)
            if count:
                cleaned = new_cleaned
                compact = None
    return cleaned


_PTY_ANSI_RE = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]')


def _clean_pty_command_output(raw_text, command='', prompt_before=None, prompt_after=None, strip_prompt=True,
                              wrapper_path=''):
    """Strip the echoed prompt+command header (even if wrapped across multiple terminal rows)
    and trailing idle prompt line from PTY output so the model receives pure command stdout.

    `prompt_before` is the prompt active when the command was typed and `prompt_after` the prompt
    remembered when it finished. Passing them also handles custom prompts (`prompt $G`, a custom
    PowerShell `prompt` function) and commands that change the prompt themselves.
    """
    lines = str(raw_text or '').splitlines()
    cmd_lines = [ln.strip() for ln in str(command or '').strip().splitlines() if ln.strip()]
    cmd_first = cmd_lines[0] if cmd_lines else ''
    prompt_before_text = _PTY_ANSI_RE.sub('', str(prompt_before or '')).rstrip()
    prompt_after_text = _PTY_ANSI_RE.sub('', str(prompt_after or '')).strip()
    prompt_re = re.compile(r'^(?:PS\s+)?[A-Za-z]:\\[^>]*>\s*')
    if lines and cmd_first:
        first_plain = _PTY_ANSI_RE.sub('', lines[0])
        first_stripped = first_plain.strip()
        known_prompt = bool(prompt_before_text and first_plain.startswith(prompt_before_text))
        default_prompt = bool(prompt_re.match(first_plain))
        if known_prompt or default_prompt or first_stripped.startswith(cmd_first[:12]):
            # Match across every wrapped row (and any extra command lines if a multi-line
            # command was echoed directly) by collapsing whitespace and continuation backslashes.
            target_compact = re.sub(r'[\s\\]+', '', ''.join(cmd_lines))
            acc = ''
            for idx in range(min(len(lines), 1000)):
                piece = _PTY_ANSI_RE.sub('', lines[idx])
                if idx == 0:
                    if known_prompt:
                        piece = piece[len(prompt_before_text):]
                    elif default_prompt:
                        piece = prompt_re.sub('', piece, count=1)
                elif prompt_before_text and piece.startswith(prompt_before_text):
                    piece = piece[len(prompt_before_text):]
                elif piece.startswith('>>'):
                    piece = piece[2:]
                elif prompt_re.match(piece):
                    piece = prompt_re.sub('', piece, count=1)
                acc += re.sub(r'[\s\\]+', '', piece)
                if acc == target_compact or acc.endswith(target_compact):
                    lines = lines[idx + 1:]
                    break
    if lines and strip_prompt:
        last = _PTY_ANSI_RE.sub('', lines[-1]).strip()
        if prompt_after_text:
            if last == prompt_after_text:
                lines = lines[:-1]
        elif re.fullmatch(r'(?:PS\s+)?[A-Za-z]:\\[^>]*>\s*', last):
            lines = lines[:-1]
    while lines and not _PTY_ANSI_RE.sub('', lines[0]).strip():
        lines.pop(0)
    while lines and not _PTY_ANSI_RE.sub('', lines[-1]).strip():
        lines.pop()
    cleaned = '\n'.join(lines)
    return _replace_console_wrapper_path(cleaned, wrapper_path)


def _console_poll_url(shell_name=None, tab_id=None, pty=False, full=False, owner_id=None):
    params = []
    if tab_id:
        params.append('tab=' + urllib.parse.quote(str(tab_id)))
    if shell_name:
        params.append('shell=' + urllib.parse.quote(str(shell_name)))
    if pty:
        params.append('pty=1')
    if full:
        params.append('full=1')
    if owner_id:
        params.append('owner_id=' + urllib.parse.quote(str(owner_id)))
    return '/api/harness/console' + (('?' + '&'.join(params)) if params else '')


def _console_reply_text(text, policy, saved_label='full output saved'):
    """Keep short replies intact; for long ones preserve head+tail and save the WHOLE text."""
    import shell_hygiene
    return shell_hygiene.fit_output(
        str(text or ''), options('pc')['max_result_chars'],
        lambda whole: _save_output(policy, whole), saved_label=saved_label)


def _console_saved_label(state):
    """ConPTY is a screen renderer that can coalesce fast scrolling output; never call it full.

    Structured sessions capture the pipe, so the only limit there is the explicit snapshot preview
    and its tail-excerpt label. PTY files contain exactly what ConPTY emitted (still useful for
    interactive transcripts), but ConPTY may omit lines that scrolled too fast.
    """
    if state.get('mode') == 'pty':
        return 'captured PTY output saved'
    return 'tail excerpt saved' if state.get('run_text_truncated') else 'full output saved'


def _full_console_state_if_truncated(state, tab_id, shell, owner_id, timeout=60):
    """Fetch the complete structured snapshot before formatting a finished command's reply."""
    if state.get('running') or not state.get('run_text_truncated'):
        return state
    try:
        full_tab = state.get('tab_id') or tab_id
        url = _console_poll_url(
            shell_name=None if full_tab else shell, tab_id=full_tab,
            pty=state.get('mode') == 'pty', full=True, owner_id=owner_id)
        full_state = _local_json(url, None, timeout=timeout)
        if isinstance(full_state, dict) and full_state.get('run_text') is not None:
            return full_state
    except Exception:
        pass
    return state


def _parse_timeout(raw_value, default, low, high):
    if raw_value is None:
        return max(low, min(int(default), high))
    if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float, str)):
        raise ValueError(f'timeout must be a number between {low} and {high}.')
    try:
        value = int(raw_value)
    except (ValueError, TypeError, OverflowError):
        raise ValueError(f'timeout must be a number between {low} and {high}.') from None
    return max(low, min(value, high))


def _wait_console_chunked(payload, total_timeout):
    """Wait on /api/harness/console in short slices so user cancellation interrupts promptly."""
    limit = max(0.2, float(total_timeout))
    deadline = time.monotonic() + limit
    state = None
    collected_output = []
    until_needle = str(payload.get('until') or '').strip().lower()
    prev_tail = ''
    while True:
        if CANCELLED.is_set():
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0 and state is not None:
            break
        step = max(0.2, min(2.0, remaining if remaining > 0 else 0.2))
        req = dict(payload)
        req['timeout'] = step
        state = _local_json('/api/harness/console', req, timeout=step + 10)
        # Each server-side wait consumes the unread output (read_new_output advances its
        # pointer), so new_output in later slices contains only that slice. Aggregate it so
        # action="wait"/"input" return everything produced since the previous check.
        chunk = state.get('new_output')
        if chunk:
            chunk_str = str(chunk)
            collected_output.append(chunk_str)
            if until_needle and not state.get('until_found') and prev_tail:
                # Check ONLY across the boundary between the previous slice's tail and the new
                # slice so a marker split across two 2s slices matches, while an ignored input
                # echo that lived wholly inside slice 1 can never false-positive when slice 2 arrives.
                curr_clean = chunk_str
                if state.get('mode') == 'pty':
                    curr_clean = _clean_pty_command_output(
                        curr_clean, state.get('echo_command') or '', state.get('echo_prompt'),
                        state.get('prompt_line'), strip_prompt=not bool(state.get('running')),
                        wrapper_path=state.get('wrapper_path') or '')
                curr_flat = curr_clean.lower().replace('\r', '').replace('\n', '')
                boundary = prev_tail + curr_flat
                if until_needle in boundary and until_needle not in prev_tail and until_needle not in curr_flat:
                    state['until_found'] = True
            keep = max(0, len(until_needle) - 1)
            if keep:
                flat_chunk = chunk_str.lower().replace('\r', '').replace('\n', '')
                prev_tail = (prev_tail + flat_chunk)[-keep:]
            else:
                prev_tail = ''
        if not state.get('running') or state.get('until_found') or state.get('quiet_settled'):
            break
        if CANCELLED.is_set() or time.monotonic() >= deadline:
            break
    if state is not None and collected_output:
        state['new_output'] = ''.join(collected_output)
    return state


def _console_tool(args, full_access, policy):
    if not full_access:
        raise ValueError('Shared console requires Full-PC access.')
    for _flag in ('pty', 'raw', 'background', 'persistent', 'interactive'):
        if _flag in args and not isinstance(args[_flag], bool):
            raise ValueError(f'{_flag} must be a boolean (true or false).')
    action = args.get('action') or 'run'
    tab_id = str(args.get('tab_id') or '').strip() or None
    use_pty = bool(args.get('pty', False))
    chat_owner = getattr(policy, 'chat_id', None)
    owner_id = str(chat_owner) if chat_owner else '__anonymous_agent__'
    if action == 'tabs':
        if not full_access:
            raise ValueError('Shared console requires Full-PC access.')
        tab_action = str(args.get('tab_action') or 'list').strip().lower()
        if tab_action not in ('list', 'new', 'close'):
            raise ValueError(f"Invalid tab_action {tab_action!r}; valid values: list, new, close.")
        if tab_action == 'list':
            list_payload = {'action': 'tabs', 'source': 'agent'}
            if owner_id:
                list_payload['owner_id'] = owner_id
            data = _local_json('/api/harness/console', list_payload, timeout=10)
            return json.dumps(data, ensure_ascii=False)
        if tab_action == 'new':
            import shell_hygiene
            req_shell = shell_hygiene.resolve_windows_shell(args.get('shell') or 'cmd', full_access=True)
            payload = {
                'action': 'new_tab', 'cwd': str(policy.root), 'source': 'agent',
                'mode': 'pty' if use_pty else 'structured',
                'shell': req_shell,
            }
            if args.get('title'):
                payload['title'] = str(args['title'])[:40]
            if owner_id:
                payload['owner_id'] = owner_id
            state = _local_json('/api/harness/console', payload, timeout=15)
            reply = {key: state.get(key) for key in ('tab_id', 'title', 'mode', 'shell', 'cwd', 'tabs')}
            return json.dumps(reply, ensure_ascii=False)
        if not tab_id:
            raise ValueError("tab_id is required for action='tabs', tab_action='close'.")
        close_payload = {'action': 'close_tab', 'tab_id': tab_id, 'source': 'agent'}
        if owner_id:
            close_payload['owner_id'] = owner_id
        state = _local_json('/api/harness/console', close_payload, timeout=15)
        return json.dumps({'closed': tab_id, 'active_tab': state.get('active_tab'), 'tabs': state.get('tabs')}, ensure_ascii=False)
    if action in ('run', 'start'):
        if not full_access:
            raise ValueError('Shared console requires Full-PC access.')
        command = args.get('command')
        if not isinstance(command, str) or not command.strip() or '\x00' in command:
            raise ValueError('command must contain a non-empty command string')
        stdin_text = args.get('input')
        if stdin_text is not None and (not isinstance(stdin_text, str) or len(stdin_text) > 16000):
            raise ValueError('input must be a string (max 16000 chars).')
        raw_shell = args.get('shell')
        existing_tab = bool(tab_id and tab_id.lower() != 'new')
        if raw_shell:
            shell = str(raw_shell).strip().lower()
            if shell not in ('powershell', 'cmd', 'pwsh'):
                raise ValueError('shell must be powershell, cmd, or pwsh')
        elif existing_tab:
            # Preserve the existing tab's shell (e.g. a pwsh tab or PTY REPL) when shell is omitted.
            shell = None
        else:
            shell = 'powershell'
        import shell_hygiene
        if shell == 'cmd' and shell_hygiene.oversized_cmd_line(command):
            raise ValueError(shell_hygiene.CMD_LINE_TOO_LONG)
        if stdin_text is not None and use_pty:
            raise ValueError("Pre-fed input is not supported in PTY mode: input that a command does not consume "
                             "becomes the next shell command. Start the command without input, wait for its prompt, "
                             "then send each answer with action='input'. Omit pty=true to use a structured console "
                             "(where one pre-fed line is allowed for commands that visibly read stdin).")
        if stdin_text is not None and not use_pty:
            # The shared structured console feeds stdin to the same pipe that carries its own commands. Leftover
            # input would be executed as the next command, so only a single line for a visible stdin
            # reader is accepted here. action='start' + action='input' is the general way to interact.
            one_line = stdin_text.rstrip('\r\n')
            if '\n' in one_line or '\r' in one_line:
                raise ValueError("input for the shared console must be one line. Send the first line here "
                                 "and the rest with action='input' after checking the prompt.")
            if not shell_hygiene.reads_stdin(command):
                raise ValueError("input was given, but the command does not appear to read stdin "
                                 "(Read-Host, set /p, input(), sys.stdin...). In the shared console any input "
                                 "the command does not consume is executed as the next command. Use "
                                 "action='start' and action='input' to answer a prompt that is already waiting.")
            if shell in ('powershell', 'pwsh') and not shell_hygiene.reads_ps_host_stdin(command):
                raise ValueError("Pre-fed input= in persistent PowerShell cannot reach native child processes "
                                 "(PowerShell's host consumes the pipe). Omit persistent=true to use stateless "
                                 "input=, or use action='start' followed by action='input'.")
        if shell == 'powershell' and full_access and shell_hygiene.pwsh_executable():
            shell = 'pwsh'
        if shell == 'pwsh':
            if not shell_hygiene.pwsh_executable():
                raise ValueError("pwsh (PowerShell 7) is not installed on this PC; use shell='powershell' or shell='cmd'.")
        cmd_set_mismatch = bool(not args.get('shell') and shell in ('powershell', 'pwsh')
                                and re.match(r'^\s*set\s+[A-Za-z_]\w*(=|\s*$)', command, re.I))
        raw_t = args.get('timeout')
        timeout = _parse_timeout(raw_t, options('pc')['command_timeout'], 5, 300)
        req_body = {'action': 'run', 'command': command, 'cwd': str(policy.root),
                    'workspace_root': str(policy.root), 'source': 'agent'}
        if shell:
            req_body['shell'] = shell
        if owner_id:
            req_body['owner_id'] = owner_id
        if tab_id:
            req_body['tab_id'] = tab_id
        if args.get('title'):
            req_body['title'] = str(args.get('title'))
        if use_pty:
            req_body['pty'] = True
        if stdin_text is not None:
            req_body['input'] = stdin_text
        try:
            state = _local_json('/api/harness/console', req_body, timeout=15)
        except Exception as error:
            if 'already running' in str(error).lower():
                raise ValueError(
                    "The shared visible console is already running a command. "
                    "Check it with action='status' or 'wait', send stdin with action='input', interrupt with action='signal', "
                    "stop it with action='stop', open another tab with tab_id='new', "
                    "or omit persistent=true to run an independent command."
                ) from None
            raise
        actual_tab = state.get('tab_id') or tab_id
        is_pty_tab = use_pty or state.get('mode') == 'pty'
        poll_url = _console_poll_url(shell_name=shell if not actual_tab else None, tab_id=actual_tab,
                                     pty=is_pty_tab, owner_id=owner_id)
        if action == 'start' or is_pty_tab:
            until_text = args.get('until')
            if is_pty_tab:
                wait_sec = 0.6 if action == 'start' else timeout
                wait_body = {
                    'action': 'wait', 'tab_id': actual_tab, 'timeout': wait_sec,
                    'wait_for_finish': (action == 'run' and not until_text), 'source': 'agent',
                }
                if until_text:
                    wait_body['until'] = str(until_text)
                if owner_id:
                    wait_body['owner_id'] = owner_id
                initial_state = state if isinstance(state, dict) else {'tab_id': actual_tab, 'running': True, 'mode': 'pty', 'shell': shell}
                state = _wait_console_chunked(wait_body, wait_sec)
                if state is None:
                    state = initial_state
                if (action == 'run' or CANCELLED.is_set()) and state.get('running') and not state.get('until_found'):
                    cancelled_by_user = CANCELLED.is_set()
                    # Command exceeded timeout (or was cancelled) in PTY: interrupt cleanly with Ctrl+C.
                    signal_error = None
                    try:
                        state = _local_json('/api/harness/console', {'action': 'signal', 'signal': 'ctrl_c',
                                                                    'tab_id': actual_tab, 'source': 'agent',
                                                                    'owner_id': owner_id}, timeout=15)
                    except Exception as error:
                        signal_error = str(error)
                    still_running = bool(state.get('running'))
                    if not cancelled_by_user and not still_running and state.get('interrupted') == 'idle':
                        # Command completed cleanly right before Ctrl+C landed; fall through to normal result.
                        pass
                    else:
                        session_reset = bool(state.get('stopped'))
                        stop_note = ('Ctrl+C stopped the wrapped cmd batch; the session was reset '
                                     '(cwd and variables are gone)'
                                     if session_reset else 'Ctrl+C sent, session kept')
                        output = _clean_pty_command_output(state.get('run_text') or state.get('screen_text') or '',
                                                           state.get('echo_command') or command,
                                                           state.get('echo_prompt'), state.get('prompt_line'),
                                                           strip_prompt=not still_running,
                                                           wrapper_path=state.get('wrapper_path') or '')
                        shell_lines = (f"shell={state.get('shell')}\ncwd={state.get('cwd')}\n"
                                       f"tab={actual_tab}\nmode=pty")
                        exit_value = state.get('exit_code')
                        exit_text = f"exit={exit_value}" if exit_value is not None else "exit=none"
                        why = ('Ctrl+C could not be sent' if signal_error
                               else 'Ctrl+C sent but the command is still running')
                        saved_label = _console_saved_label(state)
                        def _timeout_result(header_text):
                            return _console_reply_text(
                                header_text + '\n[stdout]\n' + (output or '(no output)'),
                                policy, saved_label=saved_label)
                        if cancelled_by_user:
                            if still_running:
                                header = f"{exit_text} (cancelled by the user; {why})\n" + shell_lines
                                raise RuntimeError("Cancelled by the user before it finished; the command is still running.\n"
                                                   + _timeout_result(header))
                            header = f"{exit_text} (stopped by user; {stop_note})\n" + shell_lines
                            raise RuntimeError("Stopped by the user before it finished.\n" + _timeout_result(header))
                        if still_running:
                            header = f"{exit_text} (timed out; {why})\n" + shell_lines
                        else:
                            header = f"{exit_text} (timed out; {stop_note})\n" + shell_lines
                        raise RuntimeError(_timeout_result(header))
                if not state.get('running') and state.get('run_text_truncated'):
                    try:
                        full_url = _console_poll_url(shell_name=shell if not actual_tab else None,
                                                     tab_id=actual_tab, pty=True, full=True, owner_id=owner_id)
                        full_state = _local_json(full_url, None, timeout=60)
                        if isinstance(full_state, dict) and full_state.get('run_text') is not None:
                            state = full_state
                    except Exception:
                        pass
                output = _clean_pty_command_output(state.get('run_text') or state.get('new_output') or '',
                                                   state.get('echo_command') or command,
                                                   state.get('echo_prompt'), state.get('prompt_line'),
                                                   strip_prompt=not bool(state.get('running')),
                                                   wrapper_path=state.get('wrapper_path') or '')
                if state.get('running'):
                    header = f"status=running\nshell={state.get('shell')}\ncwd={state.get('cwd')}\ntab={actual_tab}\nmode=pty"
                    return _console_reply_text(
                        header + '\n[stdout]\n' + (output or '(waiting for output/input)'),
                        policy, saved_label=_console_saved_label(state))
                ec = state.get('exit_code')
                if ec is not None:
                    exit_line = f"exit={_format_exit_code(ec)}"
                elif str(state.get('shell') or '').lower() == 'cmd':
                    exit_line = "status=completed (exit code unavailable in cmd PTY; completion is not proof of success)"
                else:
                    exit_line = "status=completed"
                header = f"{exit_line}\nshell={state.get('shell')}\ncwd={state.get('cwd')}\ntab={actual_tab}\nmode=pty"
                result = header + '\n[stdout]\n' + (output or '(no output)')
                result = shell_hygiene.fit_output(
                    result, options('pc')['max_result_chars'],
                    lambda text: _save_output(policy, text),
                    saved_label=_console_saved_label(state))
                if ec not in (0, None):
                    raise RuntimeError(result)
                return result
            settle = time.monotonic() + 0.6
            while state.get('running') and time.monotonic() < settle and not CANCELLED.is_set():
                time.sleep(0.1)
                state = _local_json(poll_url, None, timeout=10)
            if CANCELLED.is_set() and state.get('running'):
                int_payload = {'action': 'interrupt', 'shell': shell, 'source': 'agent'}
                if actual_tab:
                    int_payload['tab_id'] = actual_tab
                if owner_id:
                    int_payload['owner_id'] = owner_id
                try:
                    _local_json('/api/harness/console', int_payload, timeout=15)
                except Exception:
                    pass
                raise RuntimeError('Stopped by the user before it finished.')
            state = _full_console_state_if_truncated(state, actual_tab, shell, owner_id)
            output = _replace_console_wrapper_path(
                shell_hygiene.clean(state.get('run_text') or ''), state.get('wrapper_path'))
            tab_info = f" tab={actual_tab}" if actual_tab else ''
            if state.get('running'):
                header = f"shell={state.get('shell')} cwd={state.get('cwd')} status=running{tab_info}"
                return _console_reply_text(
                    header + '\n[stdout]\n' + (output or '(waiting for output/input)'), policy,
                    saved_label=_console_saved_label(state))
            header = f"shell={state.get('shell')} cwd={state.get('cwd')} exit={_format_exit_code(state.get('exit_code'))}{tab_info}"
            result = _console_reply_text(
                header + '\n[stdout]\n' + (output or '(no output)'), policy,
                saved_label=_console_saved_label(state))
            if state.get('exit_code') not in (0, None):
                raise RuntimeError(result)
            return result
        deadline = time.monotonic() + timeout
        timed_out = False
        interrupted_state = None
        cancelled_by_user = False
        while state.get('running') and time.monotonic() < deadline and not CANCELLED.is_set():
            time.sleep(0.2)
            state = _local_json(poll_url, None, timeout=10)
        if state.get('running'):
            cancelled_by_user = CANCELLED.is_set()
            timed_out = not cancelled_by_user
            int_payload = {'action': 'interrupt', 'shell': shell, 'source': 'agent'}
            if owner_id:
                int_payload['owner_id'] = owner_id
            if actual_tab:
                int_payload['tab_id'] = actual_tab
            try:
                state = _local_json('/api/harness/console', int_payload, timeout=15)
                interrupted_state = state.get('interrupted')
                if not state.get('running') and interrupted_state == 'idle':
                    # Command finished right before interrupt() landed; do not report a false timeout or restart.
                    timed_out = False
            except Exception:
                stop_payload = {'action': 'stop', 'shell': shell, 'source': 'agent'}
                if owner_id:
                    stop_payload['owner_id'] = owner_id
                if actual_tab:
                    stop_payload['tab_id'] = actual_tab
                try:
                    state = _local_json('/api/harness/console', stop_payload, timeout=15)
                    interrupted_state = 'stopped' if state.get('stopped', True) else 'stop_pending'
                except Exception:
                    pass
        if not state.get('running') and state.get('run_text_truncated'):
            try:
                full_url = _console_poll_url(shell_name=shell if not actual_tab else None, tab_id=actual_tab,
                                             full=True, owner_id=owner_id)
                full_state = _local_json(full_url, None, timeout=15)
                if isinstance(full_state, dict) and full_state.get('run_text') is not None:
                    state = full_state
            except Exception:
                pass
        output = _replace_console_wrapper_path(
            shell_hygiene.clean(state.get('run_text') or ''), state.get('wrapper_path'))
        tab_info = f" tab={actual_tab}" if actual_tab else ''
        header = 'shell=' + str(state.get('shell')) + ' cwd=' + str(state.get('cwd')) + ' exit=' + _format_exit_code(state.get('exit_code')) + tab_info
        still_running = bool(state.get('running'))
        if cancelled_by_user:
            if still_running:
                header += ' (cancelled by user; the command is still running)'
            elif interrupted_state == 'kept':
                header += ' (stopped by user; session kept)'
            elif interrupted_state == 'stop_pending':
                header += ' (stop requested; the previous command is still stopping)'
            else:
                header += ' (stopped by user)'
        elif timed_out:
            if still_running:
                header += ' (timed out; the command is still running)'
            elif interrupted_state == 'kept':
                header += ' (timed out; command interrupted, session kept with cwd/env)'
            elif interrupted_state == 'stop_pending':
                header += ' (timed out; stop requested, the previous command is still stopping)'
            else:
                header += ' (timed out; session restarted, cwd/env reset)'
        result = header + '\n[shared console]\n' + (output or '(no output)')
        saved_label = _console_saved_label(state)
        result = shell_hygiene.fit_output(
            result, options('pc')['max_result_chars'],
            lambda text: _save_output(policy, text), saved_label=saved_label)
        result += shell_hygiene.command_notes(command, shell, interactive=True)
        if cmd_set_mismatch:
            result += ("\n[note] This console defaulted to shell='powershell', so CMD set ran as PowerShell Set-Variable "
                       "and printed nothing useful. For CMD set commands pass shell='cmd', or in PowerShell use $env:NAME='value'.")
        if cancelled_by_user:
            if still_running:
                raise RuntimeError("Cancelled by the user; the command is still running.\n" + result)
            if interrupted_state == 'stop_pending':
                raise RuntimeError("Cancellation requested by the user; the previous command is still stopping.\n" + result)
            raise RuntimeError("Stopped by the user before it finished.\n" + result)
        if timed_out or state.get('exit_code') not in (0, None):
            result = shell_hygiene.add_hint(result, shell_hygiene.failure_hint(
                command, output, timed_out=timed_out, allow_background=False, persistent=True, interactive=True,
                shell=state.get('shell') or shell))
            raise RuntimeError(result)
        return result
    if action == 'wait':
        if not full_access:
            raise ValueError('Shared console requires Full-PC access.')
        raw_t = args.get('timeout')
        wait_t = _parse_timeout(raw_t, 15, 1, 300)
        payload = {'action': 'wait', 'timeout': wait_t, 'source': 'agent'}
        if owner_id:
            payload['owner_id'] = owner_id
        if tab_id:
            payload['tab_id'] = tab_id
        if args.get('shell'):
            payload['shell'] = args['shell']
        if use_pty:
            payload['pty'] = True
        if args.get('until'):
            payload['until'] = str(args['until'])
        state = _wait_console_chunked(payload, wait_t)
        if CANCELLED.is_set():
            raise RuntimeError('Stopped by the user before it finished.')
        import shell_hygiene
        reply = {key: state.get(key) for key in ('id', 'tab_id', 'mode', 'running', 'exit_code', 'duration_ms', 'shell', 'cwd', 'until_found', 'quiet_settled')}
        new_raw = state.get('new_output') or ''
        if state.get('mode') == 'pty':
            cleaned = _clean_pty_command_output(
                new_raw, state.get('echo_command') or '', state.get('echo_prompt'),
                state.get('prompt_line'), strip_prompt=not bool(state.get('running')),
                wrapper_path=state.get('wrapper_path') or '')
        else:
            cleaned = _replace_console_wrapper_path(
                shell_hygiene.clean(new_raw), state.get('wrapper_path'))
        reply['output'] = _console_reply_text(
            cleaned, policy, saved_label=_console_saved_label(state))
        if state.get('mode') == 'pty' and state.get('screen_text'):
            reply['screen'] = _console_reply_text(
                state['screen_text'], policy, saved_label='terminal view saved')
        return json.dumps(reply, ensure_ascii=False)
    if action == 'signal':
        if not full_access:
            raise ValueError('Shared console requires Full-PC access.')
        sig = str(args.get('signal') or 'ctrl_c').strip().lower()
        payload = {'action': 'signal', 'signal': sig, 'source': 'agent'}
        if owner_id:
            payload['owner_id'] = owner_id
        if tab_id:
            payload['tab_id'] = tab_id
        if args.get('shell'):
            payload['shell'] = args['shell']
        if use_pty:
            payload['pty'] = True
        state = _local_json('/api/harness/console', payload, timeout=15)
        import shell_hygiene
        reply = {key: state.get(key) for key in ('id', 'tab_id', 'mode', 'running', 'exit_code', 'duration_ms', 'shell', 'cwd',
                                                  'interrupted', 'signaled', 'signal')}
        if 'stopped' in state:
            reply['stopped'] = state.get('stopped')
        if state.get('note'):
            reply['note'] = state['note']
        if state.get('mode') == 'pty' and state.get('screen_text'):
            reply['screen'] = _console_reply_text(
                state['screen_text'], policy, saved_label='terminal view saved')
        else:
            reply['output'] = _console_reply_text(
                _replace_console_wrapper_path(
                    shell_hygiene.clean(state.get('run_text') or ''), state.get('wrapper_path')), policy,
                saved_label=_console_saved_label(state))
        return json.dumps(reply, ensure_ascii=False)
    if action == 'input':
        if not full_access:
            raise ValueError('Shared console requires Full-PC access.')
        text = args.get('input')
        if not isinstance(text, str) or len(text) > 16000:
            raise ValueError('input must be a string (max 16000 chars).')
        until_text = args.get('until')
        wait_t = _parse_timeout(args.get('timeout'), 15, 1, 120) if until_text else None
        payload = {'action': 'input', 'text': text, 'raw': bool(args.get('raw', False)), 'source': 'agent'}
        if owner_id:
            payload['owner_id'] = owner_id
        if tab_id:
            payload['tab_id'] = tab_id
        if args.get('shell'):
            payload['shell'] = args['shell']
        if use_pty:
            payload['pty'] = True
        state = _local_json('/api/harness/console', payload, timeout=10)
        actual_tab = state.get('tab_id') or tab_id
        if until_text:
            state = _wait_console_chunked({
                'action': 'wait', 'tab_id': actual_tab, 'until': str(until_text),
                'source': 'agent', 'owner_id': owner_id,
            }, wait_t)
            if CANCELLED.is_set():
                raise RuntimeError('Stopped by the user before it finished.')
        else:
            poll_url = _console_poll_url(shell_name=args.get('shell') if not actual_tab else None,
                                         tab_id=actual_tab, pty=state.get('mode') == 'pty', owner_id=owner_id)
            settle = time.monotonic() + 0.8
            while state.get('running') and time.monotonic() < settle and not CANCELLED.is_set():
                time.sleep(0.1)
                state = _local_json(poll_url, None, timeout=10)
            state = _full_console_state_if_truncated(state, actual_tab, args.get('shell'), owner_id)
        import shell_hygiene
        reply = {key: state.get(key) for key in ('id', 'tab_id', 'mode', 'running', 'exit_code', 'duration_ms', 'shell', 'cwd')}
        if until_text:
            reply['until_found'] = bool(state.get('until_found'))
        if state.get('mode') == 'pty' and state.get('screen_text'):
            reply['screen'] = _console_reply_text(
                state['screen_text'], policy, saved_label='terminal view saved')
        raw_text = state.get('new_output') or state.get('run_text') or ''
        if state.get('mode') == 'pty':
            raw_text = _clean_pty_command_output(
                raw_text, state.get('echo_command') or '', state.get('echo_prompt'),
                state.get('prompt_line'), strip_prompt=not bool(state.get('running')),
                wrapper_path=state.get('wrapper_path') or '')
        reply['output'] = _console_reply_text(
            _replace_console_wrapper_path(
                shell_hygiene.clean(raw_text), state.get('wrapper_path')), policy,
            saved_label=_console_saved_label(state))
        return json.dumps(reply, ensure_ascii=False)
    if action == 'status':
        url = _console_poll_url(shell_name=args.get('shell') if not tab_id else None, tab_id=tab_id, pty=use_pty,
                                owner_id=owner_id)
        state = _local_json(url, None, timeout=10)
        if not state.get('running') and state.get('run_text_truncated'):
            try:
                full_tab = state.get('tab_id') or tab_id
                full_url = _console_poll_url(
                    shell_name=None if full_tab else args.get('shell'),
                    tab_id=full_tab, pty=state.get('mode') == 'pty', full=True, owner_id=owner_id)
                full_state = _local_json(full_url, None, timeout=60)
                if isinstance(full_state, dict) and full_state.get('run_text') is not None:
                    state = full_state
            except Exception:
                pass
        import shell_hygiene
        reply = {key: state.get(key) for key in ('id', 'tab_id', 'mode', 'running', 'exit_code', 'duration_ms', 'shell', 'cwd', 'session')}
        raw_output = state.get('run_text') or ''
        if state.get('mode') == 'pty':
            raw_output = _clean_pty_command_output(raw_output, state.get('echo_command') or '',
                                                   state.get('echo_prompt'), state.get('prompt_line'),
                                                   strip_prompt=not bool(state.get('running')),
                                                   wrapper_path=state.get('wrapper_path') or '')
        reply['output'] = _console_reply_text(
            _replace_console_wrapper_path(
                shell_hygiene.clean(raw_output), state.get('wrapper_path')), policy,
            saved_label=_console_saved_label(state))
        if state.get('mode') == 'pty' and state.get('screen_text'):
            reply['screen'] = _console_reply_text(
                state['screen_text'], policy, saved_label='terminal view saved')
        return json.dumps(reply, ensure_ascii=False)
    if action in ('stop', 'clear'):
        payload = {'action': action, 'source': 'agent'}
        if owner_id:
            payload['owner_id'] = owner_id
        if tab_id:
            payload['tab_id'] = tab_id
        if args.get('shell'):
            payload['shell'] = args['shell']
        if use_pty:
            payload['pty'] = True
        state = _local_json('/api/harness/console', payload, timeout=15)
        reply = {key: state.get(key) for key in ('id', 'tab_id', 'mode', 'running', 'exit_code', 'duration_ms', 'shell', 'cwd')}
        if action == 'stop':
            stopped = bool(state.get('stopped', True))
            reply['stopped'] = stopped
            if state.get('note'):
                reply['note'] = state['note']
            elif stopped:
                reply['note'] = 'Command stopped; shell process was terminated and will restart on the next command (shell variables cleared; tab cwd preserved).'
            elif not stopped:
                if state.get('mode') == 'pty' and not state.get('pty_alive'):
                    reply['note'] = 'No active PTY session was running.'
                else:
                    reply['note'] = 'No command was running; idle session kept.'
        return json.dumps(reply, ensure_ascii=False)
    raise ValueError('Unsupported console action.')


def _draft_target_name(snapshot):
    raw = (snapshot.get("args") or {}).get("path") or snapshot.get("file_path") or ""
    name = pathlib.Path(str(raw).replace("\\", "/")).name
    return re.sub(r"^[0-9a-f]{32}-", "", name, flags=re.I).lower()


def _sandbox_streams(text):
    """Split sandbox_exec.run's report back into its stdout and stderr sections."""
    body = text.split('\n[stdout]\n', 1)[1] if '\n[stdout]\n' in text else text
    # Strip only trailing [hint]/[note] footer lines added by sandbox_exec.run, never lines inside stdout/stderr.
    lines = body.split('\n')
    while lines and (lines[-1].startswith('[hint] ') or lines[-1].startswith('[note] ')):
        lines.pop()
    body = '\n'.join(lines)
    if '\n[stderr]\n' in body:
        out, _sep, err = body.rpartition('\n[stderr]\n')
    else:
        out, err = body, ''
    out = '' if out.strip() == '(empty)' else out.strip('\n')
    return out, err.strip('\n')


def _python_for_code_check(root):
    """A real Python interpreter for running a checked file, never the frozen V-Agent core itself."""
    if not getattr(sys, 'frozen', False):
        return sys.executable
    try:
        from maya_engine import find_python
        found = find_python(root)
        if found and pathlib.Path(found).is_file():
            return found
    except (ImportError, OSError, ValueError):
        pass
    try:
        from sandbox_exec import _python_home
        home = _python_home()
        if home and (pathlib.Path(home) / 'python.exe').is_file():
            return str(pathlib.Path(home) / 'python.exe')
    except (ImportError, OSError, ValueError):
        pass
    return ''


def _run_python_file(path, policy, full_access, timeout=None):
    """Execute a Python file and report its exit code and output.

    Without Full-PC access it runs inside the isolated process container with shell="cmd", never as
    an unsandboxed host process: Sandbox mode must not run model code directly on the machine.
    """
    try:
        raw_limit = options('pc')['command_timeout'] if timeout is None else timeout
        limit = max(1, min(int(raw_limit), 120))
    except (TypeError, ValueError):
        raise ValueError('timeout must be a number of seconds.')
    if not full_access:
        if CANCELLED.is_set():
            return {'ran': False, 'exit_code': None,
                    'error': 'Stopped by the user before it finished.', 'sandboxed': True}
        from sandbox_exec import run as sandbox_run
        rel = os.path.relpath(str(path), str(policy.root))
        command = 'python "%s"' % rel
        try:
            report = sandbox_run(policy.root, command, shell='cmd', timeout=limit, max_chars=8000,
                                 cancel_event=CANCELLED)
            if CANCELLED.is_set():
                return {'ran': True, 'exit_code': None,
                        'error': 'Stopped by the user before it finished.', 'sandboxed': True}
            out, err = _sandbox_streams(report)
            return {'ran': True, 'exit_code': 0, 'timed_out': False, 'stdout': out,
                    'stderr': err, 'sandboxed': True}
        except TimeoutError:
            return {'ran': True, 'exit_code': None, 'timed_out': True, 'seconds': limit,
                    'stdout': '', 'stderr': f'Did not finish within {limit} s.', 'sandboxed': True}
        except RuntimeError as error:
            text = str(error)
            if CANCELLED.is_set() or 'stopped by the user' in text.lower():
                return {'ran': True, 'exit_code': None,
                        'error': 'Stopped by the user before it finished.', 'sandboxed': True}
            match = re.match(r'exit=(\d+)', text)
            out, err = _sandbox_streams(text)
            return {'ran': True, 'exit_code': int(match.group(1)) if match else 1,
                    'timed_out': False, 'stdout': out, 'stderr': err, 'sandboxed': True}
        except (ValueError, OSError) as error:
            return {'ran': False, 'exit_code': None, 'error': str(error), 'sandboxed': True}
    executable = _python_for_code_check(policy.root)
    if not executable:
        return {'ran': False, 'exit_code': None,
                'error': 'No Python interpreter was found on this PC. Install Python or add python.exe to PATH.'}
    argv = [executable, '-B', str(path)]
    env = {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONUNBUFFERED': '1'}
    env.pop('STRATA_PC_ACCESS_KEY', None)
    if CANCELLED.is_set():
        return {'ran': False, 'exit_code': None, 'error': 'Stopped by the user before it finished.', 'sandboxed': False}
    proc = None
    job = None
    try:
        proc = subprocess.Popen(
            argv, cwd=str(policy.root), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            import win_conpty
            job = win_conpty.JobObject()
            if not job.assign(getattr(proc, '_handle', None)):
                job.close()
                job = None
        except Exception:
            job = None
        _foreground(proc)
        stdout_text, stderr_text = proc.communicate(timeout=limit)
    except subprocess.TimeoutExpired:
        if job is not None:
            try:
                job.terminate(1)
                job.wait_empty(2)
            except Exception:
                pass
        if proc is not None:
            _kill_tree(proc.pid)
            for stream in (proc.stdout, proc.stderr):
                try:
                    if stream:
                        stream.close()
                except OSError:
                    pass
            try:
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass
        return {'ran': True, 'exit_code': None, 'timed_out': True,
                'seconds': limit, 'stdout': '', 'stderr': f'Did not finish within {limit} s.'}
    except OSError as error:
        return {'ran': False, 'exit_code': None, 'error': str(error)}
    finally:
        _foreground(None)
        if job is not None:
            try:
                job.terminate(1)
                job.close()
            except Exception:
                pass
    if CANCELLED.is_set():
        return {'ran': True, 'exit_code': None, 'error': 'Stopped by the user before it finished.', 'sandboxed': False}
    import shell_hygiene
    def trim(raw_bytes):
        text = shell_hygiene.clean(shell_hygiene.decode(raw_bytes or b'')) if isinstance(raw_bytes, (bytes, bytearray)) else shell_hygiene.clean(str(raw_bytes or ''))
        return text if len(text) <= 4000 else text[:4000] + f'\n[truncated, {len(text)} characters]'
    return {'ran': True, 'exit_code': proc.returncode, 'timed_out': False,
            'stdout': trim(stdout_text), 'stderr': trim(stderr_text), 'sandboxed': False}


def _restored_target_name(restored, fallback_path=""):
    """Derive a clean target filename for a restored or recuperados draft."""
    explicit = ""
    if isinstance(restored, dict):
        explicit = str(restored.get("target_path") or "").strip()
    if explicit:
        return explicit
    raw = str((restored.get("path") if isinstance(restored, dict) else "") or fallback_path or "").replace("\\", "/")
    name = pathlib.Path(raw).name if raw else ""
    cleaned = re.sub(r"^[0-9a-f]{32}-", "", name, flags=re.I).strip()
    return cleaned or "output file"


def _numbered_tail(texto, max_chars=1500, max_lines=32):
    """Format the trailing lines of text with 1-based line numbers within a character budget."""
    if not texto:
        return 1, 0, "(empty)"
    lines = texto.splitlines()
    total = len(lines)
    width = max(4, len(str(total)))
    picked = []
    used = 0
    for idx in range(total, max(0, total - max_lines), -1):
        row = "%*d\t%s" % (width, idx, lines[idx - 1])
        extra = len(row) + (1 if picked else 0)
        if picked and used + extra > max_chars:
            break
        if not picked and len(row) > max_chars:
            keep = max(40, max_chars - width - 8)
            row = "%*d\t[...] %s" % (width, idx, lines[idx - 1][-keep:])
            picked.append((idx, row))
            break
        picked.append((idx, row))
        used += extra
    picked.reverse()
    start_line = picked[0][0] if picked else total
    return start_line, total, "\n".join(row for _, row in picked)


def _draft_recovery_view(source_rel, target_name, texto, restored_from=False):
    """Summarize a large draft (size, lines, head, numbered tail, fs_copy hint) under 3400 chars."""
    total_chars = len(texto)
    total_lines = texto.count("\n") + 1 if texto else 0
    header = (
        f"[Draft auto-restored to {source_rel} (target: {target_name}). Complete and write the final target file.]"
        if restored_from
        else f"[Draft file: {source_rel} (target: {target_name})]"
    )
    guide = (
        f"\n[Size: {total_chars} chars, {total_lines} lines. To finish fast without reading every chunk: "
        f"call fs_copy(source={json.dumps(source_rel)}, destination={json.dumps(target_name)}, mode=\"new\"), "
        f"then inspect/complete the cut ending on {json.dumps(target_name)} with fs_edit.]"
    )
    head = texto[:360].rstrip()
    if len(texto) > 360:
        head += "\n..."
    start_line, line_count, tail = _numbered_tail(texto, max_chars=1600, max_lines=32)
    footer = (
        f"\n[Tail lines {start_line}-{line_count} of {line_count}:]\n{tail}"
        f"\n[Read lines if needed: fs_read(path={json.dumps(source_rel)}, line=N, end_line=M), or the whole draft: "
        f"fs_read(path={json.dumps(source_rel)}, line=1)]"
    )
    out = f"{header}{guide}\n[Head:]\n{head}{footer}"
    if len(out) <= 3400:
        return out
    head = texto[:220].rstrip() + ("\n..." if len(texto) > 220 else "")
    _, line_count, tail = _numbered_tail(texto, max_chars=1100, max_lines=22)
    return f"{header}{guide}\n[Head:]\n{head}\n[Tail lines of {line_count}:]\n{tail}"[:3400]


def _clear_resolved_drafts(policy, written_path):
    """Discard older incomplete drafts once the target filename is successfully written."""
    try:
        rel = os.path.relpath(os.path.abspath(written_path), str(policy.root)).replace("\\", "/")
    except ValueError:
        return
    if rel.startswith(("drafts/", "recuperados/")) or rel.startswith("../"):
        return
    target_name = pathlib.Path(written_path).name.lower()
    if not target_name:
        return
    try:
        folder = policy.path("drafts")
        snapshots = list(folder.glob("*.json")) if folder.is_dir() else []
    except (OSError, ValueError):
        return
    for snap_path in snapshots:
        if not re.fullmatch(r"[0-9a-f]{32}", snap_path.stem):
            continue
        try:
            snapshot = json.loads(snap_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if snapshot.get("name") in ("pc__fs_write", "mcp__draft") and _draft_target_name(snapshot) == target_name:
            for copy in folder.glob(snap_path.stem + "-*"):
                try:
                    copy.unlink(missing_ok=True)
                except OSError:
                    pass
            try:
                snap_path.unlink(missing_ok=True)
            except OSError:
                pass


# The model sees English argument names (model-facing text is English); the code below still uses the original
# Spanish ones, which stay accepted so conversations and drafts saved before the change keep working.
ARG_ALIASES = {
    "fs_read": {"line": "linea", "end_line": "hasta", "lines": "ventana"},
    "fs_copy": {"source": "desde", "destination": "destino", "line": "linea", "end_line": "hasta",
                "anchor": "ancla", "mode": "modo", "cut": "cortar"},
    "web_render": {"wait_ms": "espera_ms", "sample_pixels": "pintura"},
}
COPY_MODES = {"new": "nuevo", "insert_before": "pegar_antes", "insert_after": "pegar_despues", "replace": "reemplazar"}


def internal_args(name, args):
    aliases = ARG_ALIASES.get(name)
    if not aliases or not isinstance(args, dict):
        return args
    result = dict(args)
    for english, internal in aliases.items():
        if english in result:
            value = result.pop(english)
            if internal not in result or result[internal] is None:
                result[internal] = value
    if name == "fs_copy" and result.get("modo") in COPY_MODES:
        result["modo"] = COPY_MODES[result["modo"]]
    return result


def call(name, args, *, full_access=False, policy=None):
    policy = POLICY if policy is None else policy
    args = internal_args(name, args)
    policy.check_tool(name, args, full_access)
    if name == 'browser':
        return _browser_tool(args, full_access=full_access, policy=policy)
    if name == 'console':
        return _console_tool(args, full_access, policy)
    if name == "draft_resume":
        from draft_recovery import resume_draft
        try:
            restored = resume_draft(policy)
        except ValueError as error:
            return json.dumps({'ok': False, 'error': str(error)}, ensure_ascii=False)
        if not restored:
            return json.dumps({'ok': False, 'error': 'No interrupted or pending draft was found to resume.'}, ensure_ascii=False)
        payload = dict(restored)
        target_name = _restored_target_name(payload)
        payload["target_path"] = target_name
        payload["where"] = ("The saved draft lives in the internal drafts/ store; this readable copy "
                            "is under recuperados/ so you can edit it without touching drafts/.")
        try:
            restored_file = policy.path(payload["path"], full_access)
            with open(restored_file, "r", encoding="utf-8-sig", errors="replace") as f:
                texto_borrador = f.read()
        except (OSError, ValueError):
            texto_borrador = ""
        if texto_borrador:
            start_line, total_lines, tail = _numbered_tail(texto_borrador, max_chars=1200, max_lines=24)
            payload["chars"] = len(texto_borrador)
            payload["lines"] = total_lines
            payload["tail_lines"] = f"{start_line}-{total_lines}"
            payload["tail_preview"] = tail
        payload["recommended_action"] = (
            f"Call pc__fs_copy(source={payload['path']!r}, destination={target_name!r}, mode='new'), "
            f"then inspect/complete the ending on {target_name!r} with pc__fs_edit."
        )
        return json.dumps({'ok': True, **payload}, ensure_ascii=False)
    if name == "project_map":
        from context_policy import project_map
        return project_map(policy,args.get('path') or '.',full_access)
    if name == "file_history":
        path=policy.path(args.get('path'),full_access)
        if args.get('revision'):
            known=[entry['id'] for entry in VERSIONS.history(path,policy.root)]
            if not known:
                raise ValueError(f"{args.get('path')} has no saved earlier versions in this conversation; nothing to restore.")
            if args['revision'] not in known:
                raise ValueError(f"Revision {args['revision']} is not a saved version of {args.get('path')}. "
                                 "Call file_history without revision to list the versions and pick one of their ids.")
            dest = None
            if args.get('destination') is not None:
                if not isinstance(args['destination'], str) or not args['destination'].strip():
                    raise ValueError('destination must be a non-empty file path.')
                dest = policy.path(args['destination'], full_access, 'destination')
                if os.path.isdir(dest):
                    raise ValueError(f"{dest} is a directory; pass a target file path in destination.")
            return json.dumps(VERSIONS.restore(path,policy.root,args['revision'],destination=dest),ensure_ascii=False)
        return json.dumps(VERSIONS.describe(path,policy.root),ensure_ascii=False)
    if name == "code_check":
        import verify
        path=policy.path(args.get('path'),full_access)
        import diagnostics
        project_check=args.get('check') not in (None,'','syntax','run')
        if path.is_dir() and args.get('run') and not project_check:
            raise ValueError("Pass check=<id> from the project checks list to run a check (omit run=true to list available checks).")
        if project_check and path.is_file() and not args.get('run'):
            # Models often pass check="pyflakes"/"rustfmt"/"java" with run=false when checking a single file;
            # only route to project discovery if `check` actually matches a configured project check ID.
            _, known_checks = diagnostics.plans(path, root_limit=None if full_access else policy.root)
            if args.get('check') not in {c['id'] for c in known_checks}:
                project_check = False
        if path.is_dir() or project_check:
            raw_t = args.get('timeout')
            check_timeout = options('pc')['command_timeout'] if raw_t is None else raw_t
            result=diagnostics.inspect(path,run=bool(args.get('run')) and project_check,check=args.get('check'),full_access=full_access,timeout=check_timeout,root_limit=None if full_access else policy.root)
        else:
            result=verify.verificar_archivo(str(path), full_access=full_access, root=policy.root)
            # `run` used to be accepted and ignored for a single file: the report said
            # runtime_checked=false while nothing had been executed. Run it for real when asked.
            # check='syntax' means "just read it": the model asked for that check by name, so no
            # execution happens even when run=true comes along (it also keeps project commands out).
            run_requested = bool(args.get('run')) and args.get('check') in (None, '', 'run')
            if run_requested and str(path.suffix).lower() == '.py':
                result['run'] = _run_python_file(path, policy, full_access, args.get('timeout'))
                info = result.get('info') if isinstance(result.get('info'), dict) else {}
                if isinstance(info.get('ruta'), str) and 'path' not in info:
                    info['path'] = info['ruta']
                info['runtime_checked'] = True
                info['runtime_note'] = 'The file was executed with Python; see run for its output and exit code.'
                result['info'] = info
            if not result.get('checked'):result['project_checks']=diagnostics.inspect(path,root_limit=None if full_access else policy.root)
            if 'errores' in result:result['errors']=result.pop('errores')
            if 'avisos' in result:result['warnings']=result.pop('avisos')
            if isinstance(result.get('run'), dict):
                # A run that fails is a failure of the check, not a pass: the model read
                # ok=true next to exit_code=7 as "it worked". This goes after the conversion
                # above, which replaces "errors" with the checker's own (empty) list.
                outcome = result['run']
                if not outcome.get('ran') or outcome.get('timed_out') or outcome.get('exit_code') not in (0, None):
                    result['ok'] = False
                    detail = (outcome.get('error') or
                              ('timed out after %s s' % outcome.get('seconds')
                               if outcome.get('timed_out') else 'exit code %s' % outcome.get('exit_code')))
                    prior = result.get('errors')
                    result['errors'] = (list(prior) if isinstance(prior, list) else ([prior] if prior else [])) + ['Execution failed: ' + str(detail)]
            info = result.get('info') or {}
            if isinstance(info, dict) and info.get('runtime_checked') is False and not result.get('run'):
                # "runtime_checked" only means "JavaScript was executed in a browser", not
                # "nothing was checked": the model read it as a failed check. Say what ran.
                info['checked_by'] = info.get('checker') or info.get('language') or 'static analysis'
                info['runtime_note'] = (
                    'runtime_checked is false because no JavaScript ran; the checks above did run'
                    if str(info.get('language')) == 'html' else
                    'runtime_checked is false because the code was analysed, not executed; the checks above did run')
            if result.get('errors'):
                own_lines = [int(m.group(1)) for e in result['errors'][:4]
                             if 'linked script "' not in str(e)
                             for m in [re.match(r'^(?:Script \d+: )?line (\d+)\b', str(e))] if m]
                if own_lines:
                    span = ", ".join("line %d (fs_read(path, line=%d, end_line=%d))" % (n, max(1, n - 6), n + 10) for n in dict.fromkeys(own_lines))
                    result['next_step'] = ("Use fs_read only to inspect context (%s), then use fs_edit to fix only those "
                                           "failing lines (exact old_text without line numbers); do not rewrite the whole file." % span)
                else:
                    result['next_step'] = ("Use fs_read only to inspect the failing file/lines named in errors if needed, then use "
                                           "fs_edit to fix only those lines (exact old_text without line numbers); do not rewrite the whole file.")
            elif (result.get('info') or {}).get('language') == 'html':
                result['runtime_note'] = ("Static HTML, linked script/style syntax, and ID checks passed; browser JS execution and DOM were not tested here. "
                                          "Call pc__web_render to verify runtime behavior.")
        from verification_evidence import evidence
        result=evidence(result,'project' if path.is_dir() or project_check else 'syntax')
        return json.dumps(result,ensure_ascii=False)
    if name == "fs_list":
        path = policy.path(args.get("path") or ".", full_access)
        if os.path.isfile(path):
            raise ValueError(f"{path} is a file, not a directory; use fs_read to read its contents.")
        rows = []
        # Internal recovery data at the workspace root is not the user's: listing it led models to write there.
        hide = not full_access and pathlib.Path(path).resolve() == pathlib.Path(policy.root).resolve()
        with os.scandir(path) as it:
            entries = sorted((e for e in it if not (hide and (e.name == "drafts" or e.name.startswith(".val-isolated-")))),
                             key=lambda x: x.name.lower())
            for e in entries[:200]:
                try:
                    size = e.stat().st_size if e.is_file() else 0
                except OSError:
                    size = 0
                rows.append(f"{'[D]' if e.is_dir() else '   '} {e.name}\t{size}")
        if len(entries) > 200:
            rows.append(f"[Showing 200 of {len(entries)} entries]")
        return "\n".join(rows) or "(empty)"
    if name == "fs_read":
        raw_arg = str(args.get("path") or "").replace("\\", "/").lstrip("/")
        prefix_note = ""
        draft_restored_rel = ""
        draft_target_hint = ""
        if not full_access:
            draft_match = re.match(r"^drafts/([0-9a-f]{32})(?:[.-]|$)", raw_arg, re.I)
            rec_match = re.match(r"^recuperados/([0-9a-f]{32})-([^/]+)$", raw_arg, re.I)
            candidate_path = policy.path(args["path"], full_access)
            if draft_match:
                from draft_recovery import resume_draft
                try:
                    restored = resume_draft(policy, draft_match.group(1).lower())
                except (ValueError, OSError):
                    restored = None
                if restored:
                    path = policy.path(restored["path"], full_access)
                    draft_restored_rel = str(restored["path"]).replace("\\", "/")
                    draft_target_hint = _restored_target_name(restored, raw_arg)
                    prefix_note = (
                        f"[Draft auto-restored to {restored['path']} (target: {draft_target_hint}). "
                        f"Copy with fs_copy(source={restored['path']!r}, destination={draft_target_hint!r}, mode='new') "
                        f"and finish with fs_edit on {draft_target_hint!r} instead of rewriting from scratch.]\n"
                    )
                else:
                    path = candidate_path
            else:
                path = candidate_path
                if rec_match:
                    draft_restored_rel = raw_arg
                    draft_target_hint = rec_match.group(2)
        else:
            path = policy.path(args["path"], full_access)
        if os.path.isdir(path):
            raise ValueError(f"{path} is a directory, not a file; use fs_list to list its contents.")
        # Every part of a read loads the whole file: a log of hundreds of MB made each call slow and memory-heavy.
        size = os.path.getsize(path)
        if size > 64 * 2**20:
            slice_hint = (
                "read a slice with terminal(shell=\"powershell\", command='Get-Content \"...\" -Tail 200')"
                if full_access else
                "read a slice with python via terminal"
            )
            raise ValueError(f"{path} is {size // 2**20} MB, too large to read in parts; search it with fs_search "
                             f"(contains=...) or {slice_hint}.")
        try:
            with open(path, "r", encoding="utf-8-sig", errors="strict") as f:
                texto_completo = f.read()
        except UnicodeDecodeError:
            from doc_extractor import is_document_path
            if is_document_path(str(path)):
                raise ValueError(f"{path} is a formatted/binary document ({os.path.getsize(path)} bytes); use doc_read instead of fs_read.")
            raise ValueError(f"{path} is a binary or non-UTF-8 file ({os.path.getsize(path)} bytes); inspect it with python/shell instead of fs_read.")
        if (
            draft_restored_rel
            and args.get("linea") is None
            and args.get("hasta") is None
            and args.get("ventana") is None
            and args.get("offset") is None
            and args.get("max_chars") is None
            and len(texto_completo) > 3000
        ):
            return _draft_recovery_view(
                draft_restored_rel,
                draft_target_hint or "output file",
                texto_completo,
                restored_from=bool(prefix_note),
            )
        # Whole file, or the lines asked for, with line numbers and never cut: the model sees what it will edit and
        # copies old_text from it. Parts of a fixed size made small models read a file 20 lines per call (2026-12-08).
        lineas = texto_completo.splitlines()
        total = len(lineas)
        ancho = max(4, len(str(total)))
        hasta = args.get("hasta")
        if hasta is None and args.get("ventana") is not None:
            start_v = int(args["linea"]) if args.get("linea") is not None else 1
            hasta = start_v + int(args["ventana"]) - 1      # older calls: a count of lines
        if args.get("linea") is None and hasta is None:
            cuerpo = "\n".join("%*d\t%s" % (ancho, k, line) for k, line in enumerate(lineas, 1))
            return prefix_note + (cuerpo or "(empty)") + (
                "\n[whole file: %d lines. To edit, copy the line text (without its line number) into old_text of "
                "fs_edit.]" % total)
        inicio = int(args["linea"]) if args.get("linea") is not None else 1
        fin = int(hasta) if hasta is not None else max(1, total)
        if inicio < 1 or fin < 1:
            raise ValueError("line and end_line are 1-based and must be >= 1.")
        if hasta is not None and fin < inicio:
            raise ValueError(f"end_line ({fin}) is before line ({inicio}); give the first line, then the last one.")
        if inicio > total:
            return prefix_note + (f"[line {inicio} is past the end of the file, which has {total} lines. "
                                  f"Read a valid range such as fs_read(path, line={max(1, total - 40)}, end_line={total}) "
                                  "or omit line/end_line if the file is short.]")
        fin = min(fin, total)
        cuerpo = "\n".join("%*d\t%s" % (ancho, k, lineas[k - 1]) for k in range(inicio, fin + 1))
        return prefix_note + cuerpo + (
            "\n[lines %d-%d of %d. To edit, copy the line text (without its line number) into old_text of fs_edit.]"
            % (inicio, fin, total))
    if name == "doc_read":
        path = policy.path(args["path"], full_access)
        from doc_extractor import extract_file
        return extract_file(
            path,
            pages=args.get("pages"),
            mode=args.get("mode"),
            offset=args.get("offset") or 0,
            max_chars=args.get("max_chars"),
        )
    if name == "fs_write":
        # Validate before opening the destination: a malformed model call must
        # never truncate an existing file. Replace only after a complete write.
        if not isinstance(args.get("path"), str) or not args["path"].strip():
            raise ValueError("path must be a non-empty file path")
        if not isinstance(args.get("content"), str):
            raise ValueError("content must be text")
        args = {**args, "content": DATE_NOTE.sub("", args["content"])}
        path = policy.path(args["path"], full_access)
        if os.path.isdir(path):
            raise ValueError(f"{path} is an existing directory, not a file; pass a file path to fs_write.")
        if args["path"].rstrip().endswith(("/", "\\")):
            # "newdir/" became a file named newdir.
            raise ValueError(f"{args['path']} ends with a slash, which names a folder; give the file name (for example "
                             f"{args['path'].rstrip().rstrip('/').rstrip(chr(92))}/index.html). Folders are created automatically.")
        existia = os.path.exists(path)
        VERSIONS.capture(path,policy.root)
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        pending = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=parent,
                                             prefix=".strata-write-", suffix=".tmp", delete=False) as f:
                pending = f.name
                f.write(args["content"])
                f.flush()
                os.fsync(f.fileno())
            os.replace(pending, path)
            pending = None
            if str(path.suffix).lower() == '.py':
                pycache_dir = path.parent / '__pycache__'
                if pycache_dir.is_dir():
                    for pyc in pycache_dir.glob(f'{path.stem}.*.pyc'):
                        try:
                            pyc.unlink()
                        except OSError:
                            pass
        finally:
            if pending is not None:
                os.unlink(pending)
        _clear_resolved_drafts(policy, path)
        return f"written: {path} ({len(args['content'])} chars)" + (
            "\nThe file already existed and was replaced in full. For small follow-up changes, "
            "use fs_edit (exact, unique old_text) or fs_copy (move lines without retyping) instead of "
            "rewriting the whole file." if existia else "") + (
        aviso_escritura(path, args["content"]) + comprueba_ejecucion(path, full_access, policy.root) + syntax_report(path, full_access, policy.root))
    if name == "fs_copy":
        return fs_copy(args, full_access, policy)
    if name == "fs_edit":
        if not isinstance(args.get("path"), str) or not args["path"].strip():
            raise ValueError("path must be a non-empty file path")
        lote = args.get("edits")
        en_lista = lote is not None
        if lote is None:
            lote = [{"old_text": args.get("old_text"), "new_text": args.get("new_text"),
                     "all": args.get("all")}]
        elif isinstance(lote, list) and args.get("old_text") is not None:
            # Both forms in one call: old_text/new_text used to be dropped without a word while edits ran.
            lote = [{"old_text": args.get("old_text"), "new_text": args.get("new_text"), "all": args.get("all")}] + lote
        if not isinstance(lote, list) or not lote:
            raise ValueError('edits must be a non-empty list of {"old_text","new_text"}')
        if len(lote) > 12:
            raise ValueError("too many edits in a single batch (maximum 12); split them into batches of at most 12")
        path = policy.path(args["path"], full_access)
        if os.path.isdir(path):
            raise ValueError(f"{path} is a directory, not a file; pass a file path to fs_edit.")
        if not os.path.exists(path):
            raise ValueError("file does not exist: %s; to create a file use fs_write" % path)
        with open(path, "rb") as f:
            original_bytes = f.read()
        has_bom = original_bytes.startswith(b'\xef\xbb\xbf')
        try:
            original_text = original_bytes.decode('utf-8-sig', errors='strict')
        except UnicodeDecodeError:
            raise ValueError(f"{path} is a binary or non-UTF-8 file ({len(original_bytes)} bytes); fs_edit only edits UTF-8 text files.") from None
        # Compare and edit consistently, but retain the file's encoding marker
        # and its existing newline style when writing it back.
        crlf_count = original_text.count('\r\n')
        lf_only_count = original_text.replace('\r\n', '').count('\n')
        crlf = crlf_count > 0 and crlf_count >= lf_only_count
        texto = original_text.replace('\r\n', '\n') if ('\r\n' in original_text) else original_text
        # Lote todo-o-nada, como `EDIT_FILE_TOOL` de Unsloth: se calculan TODAS las sustituciones
        # sobre el texto que va quedando y NO se escribe nada si alguna falla. Asi el modelo puede
        # arreglar tres sitios en una sola llamada (una ronda menos de prefill) y, si se equivoca
        # en una, no se queda con el fichero a medias.
        candidato, detalles = texto, []
        for i, e in enumerate(lote, 1):
            etiqueta = ("edit %d of %d" % (i, len(lote)) if len(lote) > 1 else "edits[0]" if en_lista else "this edit")
            if not isinstance(e, dict):
                raise ValueError("%s: each edit must be an object with old_text and new_text" % etiqueta)
            viejo, nuevo = e.get("old_text"), e.get("new_text")
            if not isinstance(viejo, str) or not viejo.strip():
                raise ValueError("%s: old_text must contain the exact text block to replace" % etiqueta)
            if not isinstance(nuevo, str):
                raise ValueError("%s: new_text must be a string (use empty string to delete)" % etiqueta)
            viejo_norm = viejo.replace('\r\n', '\n')
            nuevo_norm = nuevo.replace('\r\n', '\n')
            spans, modo = _busca(candidato, viejo_norm)
            if not spans:
                # Lines and similar text from the file ON DISK: the batch is not written, so numbers from the
                # half-edited copy (earlier edits of this batch applied) pointed the model at lines that do not
                # exist in the file it then read (2026-12-07, a Qwen4 run that never finished).
                antes_del_lote = _busca(texto, viejo_norm)[0] if i > 1 else []
                if antes_del_lote:
                    pista = (" The text IS in the file (line %d), but an earlier edit of this same batch already "
                             "changed it: merge those two edits into one." % _raya(texto, antes_del_lote[0][0]))
                else:
                    pista = _cercanas(texto, viejo_norm)
                    if re.search(r"(?m)^\s*\d+\t", viejo_norm):
                        pista += (" Note: old_text appears to include line numbers from fs_read (e.g. '12\\t...'); "
                                  "remove the line-number prefixes before calling fs_edit.")
                raise ValueError("NOT APPLIED (%s): old_text was not found in %s (%d lines). Nothing was changed: "
                                 "the file is exactly as it was before this call.%s"
                                 % (etiqueta, os.path.basename(path), texto.count(chr(10)) + 1, pista))
            if len(spans) > 1 and not e.get("all"):
                # Count and lines from the file on disk, as the model will read it (earlier edits of the batch
                # are not written); the half-edited copy only when the repeats come from those edits.
                en_disco = _busca(texto, viejo_norm)[0]
                fuente, vistos = (texto, en_disco) if len(en_disco) > 1 else (candidato, spans)
                rayas = ", ".join(str(_raya(fuente, x)) for x, _ in vistos[:8])
                raise ValueError("NOT APPLIED (%s): old_text appears %d times (lines %s). Nothing was changed. Include "
                                 "more surrounding context so it is unique, or pass all=true." % (etiqueta, len(vistos), rayas))
            cursor, partes, aplicadas = 0, [], 0
            for a, b in spans:
                if a < cursor:
                    continue                  # overlapping match: already covered
                partes.append(candidato[cursor:a])
                partes.append(nuevo_norm)
                cursor = b
                aplicadas += 1
            partes.append(candidato[cursor:])
            hit_line = _raya(candidato, spans[0][0])
            candidato = "".join(partes)
            detalles.append((aplicadas, modo, hit_line))
        aplicadas = sum(d[0] for d in detalles)
        modo = detalles[0][1] if len(detalles) == 1 else "batch"
        primera_linea = min(d[2] for d in detalles)
        aviso = ""
        extension = os.path.splitext(str(path))[1].lower()
        try:
            import verify
            # Every language verify.py knows, not only web and Python: an edit that broke a .rs file came back
            # with no check line at all, and silence read as success (2026-12-08).
            verificable = extension in (".html", ".htm") or extension in verify.COMPROBABLES
        except ImportError:
            verificable = False
            aviso = " | (check skipped: missing agent/verify.py)"
        if verificable:
            try:
                antes = verify.verificar_contenido(texto, path, full_access=full_access, root=policy.root)
                despues = verify.verificar_contenido(candidato, path, full_access=full_access, root=policy.root)
                nuevos = _errores_nuevos(antes, despues)
                if nuevos:
                    # SWE-agent: if the edit introduces errors, reject it and pinpoint where to fix.
                    raise ValueError("NOT APPLIED (nothing was changed): the change would introduce errors not "
                                     "present in the original file (line numbers of the edited version): "
                                     + " | ".join(str(n)[:600 if len(nuevos) == 1 else 240] for n in nuevos[:4])
                                     + "\nYour edit is around line %d of the file; inspect that region with "
                                       "fs_read(path, line=%d, end_line=%d) and fix only that block."
                                       % (primera_linea, max(1, primera_linea - 9), primera_linea + 14))
                if despues.get("checked") is False or despues.get("ok") is None:
                    # Nothing could check the new version (no browser, no compiler): saying "verified" here
                    # was a claim with no check behind it.
                    avisos = list(despues.get("avisos") or [])
                    aviso = " | not checked: " + ((avisos[0] if avisos else "") or "no checker available")[:200]
                    # Compared on the note's first line without numbers: the source line shown under it changes with
                    # any edit nearby, and an old problem next to a correct edit was reported as new.
                    clave = lambda a: _sin_numeros(str(a).split("\n", 1)[0])
                    vistos = {clave(a) for a in antes.get("avisos") or []}
                    nuevas = [a for a in avisos if str(a).startswith("line ") and "possible syntax problem" in a
                              and clave(a) not in vistos]
                    if nuevas:
                        aviso += ("\nAfter this edit, a generic read (%s) finds possible syntax problems that were not "
                                  "there before; look at:\n" % (syntax_fallback_caveat(path)) + "\n".join(nuevas[:3]))
                elif despues.get("errores"):
                    # "verified: no new errors" on a file that still fails read as "the file is fine".
                    aviso = (" | no new errors, but the file still has errors that were already there before this "
                             "edit: " + str(despues["errores"][0])[:400])
                else:
                    aviso = " | verified: no new errors"
            except ValueError:
                raise
            except Exception as error:
                aviso = " | (check could not run: %s)" % str(error)[:120]
        prueba = ""
        if extension in (".html", ".htm") and full_access and os.environ.get("STRATA_AGENT_EDIT_BROWSER", "0") == "1":
            try:
                informe = ejecuta_contenido(candidato, path)
            except Exception as error:
                informe = None
                prueba = "\n(new version execution skipped: %s)" % str(error)[:90]
            if informe is not None:
                if informe.get("error"):
                    prueba = "\n(could not execute new version: %s)" % informe["error"]
                else:
                    rompe = [e for e in (informe.get("errores") or [])
                             if "SyntaxError" in str(e) or "Unexpected" in str(e)]
                    if rompe:
                        raise ValueError("NOT APPLIED: with your change the page does not compile (SyntaxError):\n%s\n"
                                         "%s\nThe file is unchanged; fix that block with fs_edit on the exact text."
                                         % ("\n".join(str(r)[:220] for r in rompe[:2]),
                                         pista_de_linea(rompe)))
                    nuevos = []
                    if informe.get("errores"):
                        try:
                            import render_check
                            nuevos = errores_nuevos(informe, render_check.resumen(path))
                        except Exception:
                            nuevos = []
                    prueba = "\n" + (informe.get("resumen") or "")
                    prueba += "\n(executed BEFORE applying: %s)" % (
                        "no console errors" if not informe.get("errores") else
                        ("%d runtime error(s); %d are new with this change. Applied anyway: "
                         "fix the new one with fs_edit at the indicated line."
                         % (len(informe["errores"]), len(nuevos))))
                    if nuevos:
                        prueba += "\n" + pista_de_linea(nuevos)
        parent = os.path.dirname(os.path.abspath(path))
        pending = None
        try:
            with tempfile.NamedTemporaryFile(mode="wb", dir=parent,
                                             prefix=".strata-edit-", suffix=".tmp", delete=False) as f:
                pending = f.name
                content = candidato.replace('\r\n','\n').replace('\n','\r\n') if crlf else candidato
                f.write((b'\xef\xbb\xbf' if has_bom else b'') + content.encode('utf-8'))
                f.flush()
                os.fsync(f.fileno())
            with open(path,'rb') as current_file:
                if current_file.read()!=original_bytes:raise ValueError('File changed during editing. Read it again before retrying.')
            VERSIONS.capture(path,policy.root)
            os.replace(pending, path)
            pending = None
            if str(path.suffix).lower() == '.py':
                pycache_dir = path.parent / '__pycache__'
                if pycache_dir.is_dir():
                    for pyc in pycache_dir.glob(f'{path.stem}.*.pyc'):
                        try:
                            pyc.unlink()
                        except OSError:
                            pass
        finally:
            if pending is not None:
                os.unlink(pending)
        _clear_resolved_drafts(policy, path)
        delta = candidato.count("\n") - texto.count("\n")
        return ("edited: %s (%d replacement(s)%s, matched via %s, %+d lines, %d chars)%s%s%s"
                % (path, aplicadas, "" if len(detalles) == 1 else " across %d edits" % len(detalles),
                   " and ".join(sorted({d[1] for d in detalles})), delta, len(candidato), aviso,
                   recibo_diff(texto, candidato), prueba or comprueba_ejecucion(path, full_access, policy.root)))
    if name == "web_render":
        if not isinstance(args.get("path"), str) or not args["path"].strip():
            raise ValueError("path must contain a file path")
        raw_path = args["path"].strip()
        page_path, query, fragment = split_web_render_target(raw_path)
        if not page_path.strip():
            raise ValueError("path must contain a file path before ?query or #fragment")
        path = policy.path(page_path.strip(), full_access)
        if not os.path.exists(path):
            raise ValueError("%s does not exist; create the page first with fs_write" % path)
        suf = os.path.splitext(str(path))[1].lower()
        if suf not in (".html", ".htm"):
            raise ValueError("web_render opens .html pages (got %s)" % (suf or "no extension"))
        try:
            import render_check
        except ImportError as error:
            raise ValueError("test environment is unavailable: %s" % str(error)[:120])
        raw_wait = args.get("espera_ms")
        info_args = dict(espera_ms=int(2200 if raw_wait is None else raw_wait),
                         pintura=bool(args.get("pintura")), diagnostics=args.get('diagnostics', True) is not False,
                         page_output=True, query=query, fragment=fragment)
        informe = (render_check.resumen(path, **info_args) if full_access
                   else render_check.resumen_sandbox(path, policy.root, **info_args))
        texto = informe.get("resumen") or json.dumps(informe, ensure_ascii=False)[:600]
        if informe.get("error"):
            # NO es un fallo de la pagina: es el entorno, que no llego a verla terminar. Una escena
            # de ~20k voxels en SwiftShader (sin GPU) tarda mas que cualquier error de consola, y
            # reportar esto como "tu pagina esta rota" mandaria al modelo a arreglar lo que no esta.
            return ("Check did not finish in time (%s). This does not prove the page is broken. "
                    "The browser did not finish loading it. Insufficient evidence "
                    "to confirm rendering; use the GPU-enabled "
                    "preview or retry with a larger wait_ms." % informe["error"])
        if not informe.get("ok"):
            pista = pista_de_linea(informe.get("errores"))
            raise ValueError("Runtime or geometry errors found. Fix only the affected "
                             "block with fs_edit (exact, unique old_text), then check again:\n" + texto + pista)
        return texto
    if name == "fs_search":
        import fnmatch
        if 'pattern' in args and 'contains' not in args:
            args = {**args, 'contains': args['pattern']}
            args.pop('pattern')
        base = policy.path(args.get("path") or ".", full_access)
        if not os.path.exists(base):
            # An empty result here read as "the text is not in the project".
            raise ValueError(f"{args.get('path')} does not exist, so nothing was searched. Check the folder with fs_list.")
        pattern = str(args.get("glob") or "**/*")
        needle = args.get("contains")
        regex = bool(args.get("regex"))
        flags = 0 if args.get("case_sensitive") else re.IGNORECASE
        try:
            matcher = re.compile(str(needle), flags) if regex and needle is not None else None
        except re.error as error:
            raise ValueError(f"contains is not a valid regular expression ({error}); escape special characters or "
                             "leave regex off to search the literal text.") from None
        raw_max_res = args.get("max_results")
        raw_max_bytes = args.get("max_file_bytes")
        limit = max(1, min(int(80 if raw_max_res is None else raw_max_res), 500))
        max_file = max(1024, min(int(2_000_000 if raw_max_bytes is None else raw_max_bytes), 5_000_000))
        files, matches, truncated = [], [], False
        skipped = {"large": 0, "binary": 0, "symlink": 0, "unreadable": 0}
        # "**/" also matches zero folders (glob semantics), so **/*.py includes files at the top level.
        patterns, rest = {pattern}, pattern
        while rest.startswith(("**/", "**\\")):
            rest = rest[3:]
            if rest:
                patterns.add(rest)
        def wanted(relative, name):
            return any(fnmatch.fnmatch(relative, p) or fnmatch.fnmatch(name, p) for p in patterns)
        # Dependency, cache and VCS folders hold thousands of files nobody means to search: walking them made a
        # search in a real project take minutes and fill its results with copies. They are entered only when the
        # pattern or the starting folder names them. A time limit keeps a search of a whole disk answerable.
        skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache",
                     ".ruff_cache", ".tox", ".idea", ".vs", "$recycle.bin", "system volume information"}
        try:
            rel_base_parts = base.relative_to(policy.root).parts if policy is not None else ()
        except ValueError:
            rel_base_parts = base.parts
        named = {part.lower() for part in re.split(r"[\\/]", pattern)} | {part.lower() for part in rel_base_parts}
        skip_dirs -= named
        deadline = time.monotonic() + 25
        def walk():
            if base.is_file():
                yield base
                return
            root_resolved = os.path.normcase(os.path.abspath(str(policy.root))) if policy is not None else ''
            for folder, dirs, names in os.walk(base):
                at_root = (not full_access and root_resolved
                           and os.path.normcase(os.path.abspath(folder)) == root_resolved)
                kept = []
                for d in sorted(dirs):
                    if d.lower() in skip_dirs:
                        continue
                    if at_root and (d.lower() == 'drafts' and 'drafts' not in named or d.lower().startswith('.val-isolated-')):
                        continue
                    sub = pathlib.Path(folder) / d
                    if (hasattr(sub, 'is_junction') and sub.is_junction()) or (not full_access and sub.is_symlink()):
                        skipped["symlink"] += 1
                        continue
                    kept.append(d)
                dirs[:] = kept
                for item in sorted(names):
                    if at_root and item.lower().startswith('.val-isolated-'):
                        continue
                    yield pathlib.Path(folder) / item
        candidates = walk()
        for candidate in candidates:
            if time.monotonic() > deadline:
                truncated = True
                break
            if needle is None:
                if len(files) >= limit:
                    truncated = True
                    break
            elif len(matches) >= limit:
                truncated = True
                break
            try:
                if not full_access and candidate.is_symlink():
                    skipped["symlink"] += 1
                    continue
                if not candidate.is_file():
                    continue
                st_info = candidate.lstat()
                if not full_access and getattr(st_info, 'st_nlink', 1) > 1:
                    skipped["hardlink"] = skipped.get("hardlink", 0) + 1
                    continue
                relative = str(candidate.relative_to(base)) if base.is_dir() else str(candidate)
                if base.is_dir() and not wanted(relative, candidate.name):
                    continue
                size = st_info.st_size
                if needle is None:
                    files.append({"path": relative, "bytes": size})
                    continue
                if size > max_file:
                    skipped["large"] += 1
                    continue
                raw = candidate.read_bytes()
                if b"\x00" in raw[:8192]:
                    skipped["binary"] += 1
                    continue
                text = raw.decode("utf-8", errors="replace")
                file_matched = False
                for number, line in enumerate(text.splitlines(), 1):
                    hit = matcher.search(line) if matcher else (str(needle) in line if args.get("case_sensitive") else str(needle).lower() in line.lower())
                    if hit:
                        if not file_matched:
                            files.append({"path": relative, "bytes": size})
                            file_matched = True
                        matches.append({"path": relative, "line": number, "text": line[:400]})
                        if len(matches) >= limit:
                            truncated = True
                            break
            except (OSError, ValueError):
                skipped["unreadable"] += 1
                continue
        return json.dumps({"root": str(base), "pattern": pattern, "files": files, "matches": matches,
                           "truncated": truncated, "skipped": skipped}, ensure_ascii=False)
    if name == "fs_manage":
        import errno
        import shutil
        action = str(args.get("action") or "").strip().lower()
        source = policy.path(args.get("path"), full_access)
        if action == "mkdir":
            if source.is_dir():
                return "already exists (nothing changed): " + str(source)
            if source.exists() or source.is_symlink():
                raise ValueError(f"{source} already exists as a file, so no folder was created there.")
            source.mkdir(parents=True, exist_ok=True)
            return "created: " + str(source)
        if action == "stat":
            if not source.exists() and not source.is_symlink():
                raise ValueError("Path does not exist: " + str(source))
            info = source.lstat() if source.is_symlink() else source.stat()
            return json.dumps({"path": str(source), "is_dir": source.is_dir(), "is_symlink": source.is_symlink(),
                               "bytes": info.st_size, "mtime": info.st_mtime, "mode": oct(info.st_mode)}, ensure_ascii=False)
        if source == policy.root:
            raise ValueError("Cannot modify the workspace root.")
        if action == "delete":
            from access_policy import _is_link_or_junction
            is_reparse = source.is_symlink() or _is_link_or_junction(source)
            if not source.exists() and not is_reparse:
                raise ValueError("Path does not exist: " + str(source))
            if is_reparse and source.is_dir():
                source.rmdir()
            elif source.is_dir() and not is_reparse:
                if any(source.iterdir()) and not bool(args.get("recursive")):
                    raise ValueError("Directory is not empty; pass recursive=true to delete it.")
                if bool(args.get("recursive")):
                    shutil.rmtree(source)
                else:
                    source.rmdir()
            else:
                # Kept in the file's history first (file_history restores it), as fs_write and fs_edit do:
                # a deletion the user did not want must not be final.
                if source.is_file() and not is_reparse:
                    try:VERSIONS.capture(source, policy.root)
                    except (OSError, ValueError):pass
                source.unlink()
            return "deleted: " + str(source)
        if action in ("move", "copy"):
            raw_dest = args.get("destination")
            if not isinstance(raw_dest, str) or not raw_dest.strip():
                raise ValueError(f"destination is required for fs_manage(action={action!r}).")
            destination = policy.path(raw_dest, full_access, "destination")
            if not source.exists() and not source.is_symlink():
                raise ValueError("Source does not exist: %s.%s" % (args.get("path"), _missing_source_hint(source, policy)))
            if source.is_symlink() and not source.exists():
                raise ValueError("Source is a broken symlink: %s." % args.get("path"))
            # Copying/moving a file into an existing directory places it inside that directory (never wipes the folder).
            if not source.is_dir() and destination.is_dir() and not destination.is_symlink():
                destination = destination / source.name
            src_resolved = source.resolve()
            dst_resolved = destination.resolve()
            case_only_rename = (
                action == "move"
                and src_resolved == dst_resolved
                and source.name != destination.name
                and source.parent.resolve() == destination.parent.resolve()
            )
            if src_resolved == dst_resolved and not case_only_rename:
                raise ValueError("Source and destination are the same; nothing was changed.")
            if source.is_dir() and not case_only_rename and dst_resolved.is_relative_to(src_resolved):
                raise ValueError("A folder cannot be copied or moved into itself; nothing was changed.")
            if action == "copy" and source.is_dir() and any(source.iterdir()) and not bool(args.get("recursive")):
                raise ValueError("Directory copy requires recursive=true for non-empty directories.")
            if not full_access and action in ("move", "copy") and source.is_dir() and not source.is_symlink():
                # copytree/move would follow a link inside the directory; the Sandbox must never do that.
                try:
                    unsafe = unsafe_tree_entries(source)
                except ValueError as error:
                    raise AccessDenied(str(error)) from None
                if unsafe:
                    raise AccessDenied("Sandbox: the folder contains symbolic links, junctions or hard-linked "
                                       "files, so it cannot be copied or moved: " + unsafe[0][0])
            overwrite = bool(args.get("overwrite"))
            if not case_only_rename and (destination.exists() or destination.is_symlink()) and not overwrite:
                raise ValueError("Destination exists; pass overwrite=true to replace it.")
            if not case_only_rename and not source.is_dir() and destination.is_dir() and not destination.is_symlink():
                raise ValueError(f"Destination {destination} is a directory and cannot be overwritten by a file.")
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not case_only_rename and destination.is_file() and not destination.is_symlink():
                try:VERSIONS.capture(destination, policy.root)
                except (OSError, ValueError):pass
            backup = None
            if not case_only_rename and (destination.is_dir() or (source.is_dir() and (destination.exists() or destination.is_symlink()))):
                backup = destination.with_name(f".{destination.name}.{secrets.token_hex(4)}.val-replace")
                destination.rename(backup)
            staged = None
            try:
                if case_only_rename:
                    # Two-step hop via unique temp name guarantees exact casing update on case-insensitive NTFS.
                    hop = source.with_name(f".{source.name}.{secrets.token_hex(4)}.val-rename")
                    source.rename(hop)
                    try:
                        hop.rename(destination)
                    except Exception:
                        if hop.exists() and not source.exists():
                            hop.rename(source)
                        raise
                elif action == "move":
                    if not source.is_dir() and not source.is_symlink():
                        try:
                            os.replace(source, destination)
                        except OSError as err:
                            if err.errno != errno.EXDEV:
                                raise
                            staged = destination.with_name(f".{destination.name}.{secrets.token_hex(4)}.val-move")
                            shutil.copy2(source, staged)
                            os.replace(staged, destination)
                            staged = None
                            source.unlink()
                    else:
                        shutil.move(str(source), str(destination))
                elif source.is_dir():
                    shutil.copytree(source, destination, symlinks=False)
                else:
                    staged = destination.with_name(f".{destination.name}.{secrets.token_hex(4)}.val-copy")
                    shutil.copy2(source, staged)
                    os.replace(staged, destination)
                    staged = None
            except Exception:
                if staged is not None:
                    staged.unlink(missing_ok=True)
                if backup is not None and not destination.exists() and not destination.is_symlink():
                    backup.rename(destination)
                raise
            if backup is not None:
                if backup.is_file() or backup.is_symlink():
                    backup.unlink(missing_ok=True)
                else:
                    shutil.rmtree(backup, ignore_errors=True)
            if not destination.is_dir():
                _clear_resolved_drafts(policy, destination)
            return ("moved: " if action == "move" else "copied: ") + str(source) + " -> " + str(destination)
        alias_map = {"rename": "move", "mv": "move", "cp": "copy", "rm": "delete", "remove": "delete", "rmdir": "delete", "info": "stat"}
        if action in alias_map:
            raise ValueError(f"Invalid fs_manage action {action!r}; use action={alias_map[action]!r} (valid actions: mkdir, delete, move, copy, stat).")
        raise ValueError(f"Invalid fs_manage action {action!r}; valid actions are: mkdir, delete, move, copy, stat.")
    if name in ("terminal", "shell_run"):
        import shell_hygiene
        action = str(args.get("action") or "run").strip().lower()
        if action not in ("run", "start", "wait", "status", "stop", "signal", "clear", "input", "tabs"):
            raise ValueError(f"Invalid action {action!r}; valid actions are: run, start, wait, status, stop, signal, clear, input, tabs.")
        persistent = args.get("persistent", False)
        if type(persistent) is not bool:
            raise ValueError("persistent must be true or false.")
        pty = args.get("pty", False)
        if type(pty) is not bool:
            raise ValueError("pty must be true or false.")
        background = args.get("background", False)
        if type(background) is not bool:
            raise ValueError("background must be true or false.")
        interactive = args.get("interactive", False)
        if type(interactive) is not bool:
            raise ValueError("interactive must be true or false.")
        norm_tab_id = str(args.get("tab_id") or "").strip()
        if action not in ("run", "start"):
            if not full_access:
                raise ValueError("Persistent shared console requires Full-PC access.")
            if background or interactive:
                raise ValueError(f"Do not pass background=true or interactive=true with action={action!r}.")
            if args.get("command"):
                raise ValueError(f"Do not pass command with action={action!r}; use action='run' to execute a command.")
            payload = {"action": action}
            if norm_tab_id:
                payload["tab_id"] = norm_tab_id
            if args.get("shell"):
                payload["shell"] = shell_hygiene.resolve_windows_shell(args.get("shell"), full_access=True)
            if pty:
                payload["pty"] = True
            for opt_key in ("input", "raw", "until", "timeout", "signal", "tab_action", "title"):
                if args.get(opt_key) is not None:
                    payload[opt_key] = args.get(opt_key)
            return _console_tool(payload, full_access, policy)
        if persistent or pty or action == "start" or norm_tab_id:
            if not full_access:
                raise ValueError("persistent=true (shared visible console) requires Full-PC access. Omit persistent to run in Sandbox.")
            if background:
                raise ValueError("Use either persistent=true (shared visible console) or background=true (managed with pc__job), not both.")
            shell = shell_hygiene.resolve_windows_shell(args.get("shell") or "cmd", full_access=True)
            refusal = shell_hygiene.background_idiom(args.get("command"), shell, sandboxed=False)
            if refusal:
                raise ValueError(refusal)
            con_payload = {
                "action": "start" if (action == "start" or interactive) else "run",
                "command": args.get("command"),
                "timeout": args.get("timeout"),
                "pty": pty,
            }
            if args.get("shell") or not norm_tab_id or norm_tab_id.lower() == "new":
                con_payload["shell"] = shell
            if norm_tab_id:
                con_payload["tab_id"] = norm_tab_id
            for opt_key in ("input", "until", "title"):
                if args.get(opt_key) is not None:
                    con_payload[opt_key] = args.get(opt_key)
            return _console_tool(con_payload, full_access, policy)
        command = args.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ValueError("command is required for action='run'.")
        if interactive and not background:
            raise ValueError("interactive=true requires background=true (send stdin later with pc__job(action='input', job_id=..., input=...)).")
        shell = shell_hygiene.resolve_windows_shell(args.get("shell") or "cmd", full_access=full_access)
        refusal = shell_hygiene.background_idiom(command, shell, sandboxed=not full_access)
        if refusal:
            raise ValueError(refusal)
        if not full_access:
            from sandbox_exec import run
            raw_t = args.get('timeout')
            pc_cfg = options('pc')
            eff_t = _parse_timeout(raw_t, pc_cfg['command_timeout'], 5, 300)
            out = run(policy.root, command, shell, eff_t,
                      background, max_chars=pc_cfg['max_result_chars'], cancel_event=CANCELLED,
                      stdin_text=args.get("input"))
            if CANCELLED.is_set():
                raise RuntimeError("Stopped by the user before it finished.\n" + str(out))
            return out
        run_args = {**args, "shell": shell}
        if background:
            return _start_background(run_args, policy)
        return shell_run(run_args, policy)
    if name in ("job", "job_wait", "job_status", "job_list", "job_stop"):
        if not full_access:
            raise ValueError("Background jobs require Full-PC access.")
        if name == "job":
            return job(args)
        if name == "job_wait":
            return job_wait(args)
        if name == "job_status":
            return job_status(args)
        if name == "job_list":
            return job_list(args)
        return job_stop(args)
    raise ValueError("unknown tool: " + name)


def execute_request(params):
    tid = threading.get_ident()
    with _RUN_LOCK:
        count = _RUN.get("active_count", 0)
        if count == 0:
            CANCELLED.clear()
        _RUN["active_count"] = count + 1
        _RUN["active"] = True
        _RUN.setdefault("by_thread", {})[tid] = None
    try:
        return _execute_request(params)
    finally:
        with _RUN_LOCK:
            _RUN.get("by_thread", {}).pop(tid, None)
            remaining = max(0, _RUN.get("active_count", 1) - 1)
            _RUN["active_count"] = remaining
            if remaining == 0:
                _RUN["active"] = False
                _RUN["process"] = None
                CANCELLED.clear()


def _execute_request(params):
    try:
        args = dict(params.get("arguments") or {})
        key = args.pop('_pc_access_key', '')
        expected = os.environ.get('STRATA_PC_ACCESS_KEY', '')
        full_access = bool(expected and isinstance(key, str) and secrets.compare_digest(key, expected))
        ticket = args.pop('_pc_workspace', None)
        policy = POLICY
        if ticket is not None:
            if not expected or not isinstance(ticket, dict) or not isinstance(ticket.get('signature'), str):
                raise AccessDenied('Unauthorized conversation workspace.')
            chat_id = ticket.get('id')
            if not secrets.compare_digest(ticket['signature'], workspace_signature(expected, chat_id)):
                raise AccessDenied('Unauthorized conversation workspace.')
            from projects import PROJECTS
            policy = PROJECTS.workspace(POLICY,chat_id)
            # Console tabs must not leak env/cwd between two chats that share a project folder.
            policy.chat_id = chat_id
        no_ok_cap = {'fs_read', 'doc_read', 'code_check', 'web_render', 'fs_write', 'fs_edit',
                     'fs_copy', 'fs_search', 'job', 'job_wait', 'job_status', 'browser'}
        return ok(call(params.get('name'), args, full_access=full_access, policy=policy),
                  cap=0 if params.get('name') in no_ok_cap else None)
    except Exception as error:
        # A missing argument raised KeyError and reached the model as just "'path'": say what to fix.
        message = (f'Missing required argument "{error.args[0]}". Call the tool again with it.'
                   if isinstance(error, KeyError) and error.args else _os_error_en(error) or _english(str(error)))
        result = ok(message)
        result['isError'] = True
        return result


def _os_error_en(error):
    """Windows writes its file errors in the system language ("El sistema no puede encontrar el archivo..."),
    and the model reads English: the common ones are said in English with the path, the rest are left as they are."""
    if not isinstance(error, OSError):
        return None
    # Only errors that come from Windows carry an error number. One raised by V-Agent with its own reason (for example
    # diagnostics' "Project commands require Full-PC access") was turned into "the file may be open in another program".
    if error.errno is None and getattr(error, "winerror", None) is None:
        return None
    where = error.filename if error.filename else ""
    if isinstance(error, FileNotFoundError):
        return "File or folder not found: %s. Check the name with fs_list or fs_search." % where
    if isinstance(error, PermissionError):
        return "Access denied by Windows: %s (the file may be open in another program or read-only)." % where
    if isinstance(error, IsADirectoryError):
        return "%s is a folder, not a file; use fs_list to see what it contains." % where
    if isinstance(error, NotADirectoryError):
        return "%s is not a folder." % where
    if isinstance(error, FileExistsError):
        return "%s already exists." % where
    return None


def shutdown_jobs():
    """Terminate any live background jobs when the persistent worker shuts down cleanly on EOF."""
    with JOBS_LOCK:
        active_jobs = list(JOBS.values())
    for job in active_jobs:
        job_obj = job.get('job_obj')
        if job_obj is not None:
            try:
                job_obj.terminate(1)
                job_obj.close()
            except Exception:
                pass
            job['job_obj'] = None
        proc = job.get('process')
        if proc is not None and proc.poll() is None:
            _kill_tree(proc.pid)
        batch = job.get('batch')
        if batch:
            try:
                os.unlink(batch)
            except OSError:
                pass


def main():
    from stdio_worker import serve
    serve(__file__, TOOLS, 'pc', '1.4', timeout=610, protocol=PROTO,persistent=True,soft_cancel=True)


if __name__ == '__main__':
    if '--mcp-worker' in sys.argv:
        from stdio_worker import serve_worker
        serve_worker(execute_request, cancel=cancel_current, on_exit=shutdown_jobs)
    else:
        main()
