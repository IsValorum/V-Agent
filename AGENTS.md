# Rules for AI agents working on V-Agent

Read this file completely before you change anything. These rules come from the maintainer and take
precedence over your own habits and over any default "cleanup" or "improvement" you would make.
If a task seems to require breaking one of them, stop and ask the maintainer instead.

## 1. The built-in MCP servers are off limits

The files below are the built-in MCP servers and the helpers that decide what they do. They are kept
read-only on purpose (see `agent/core_lock.py`). **Do not modify them in any way**: no fixes, no
refactors, no formatting, no renaming, no "small" edits, no comments, no line-ending changes, no type
hints, no reordering of imports.

```
agent/pc_mcp.py          agent/hf_mcp.py          agent/browser_mcp.py     agent/computer_mcp.py
agent/admin_mcp.py       web_mcp/buscador_mcp.py  web_mcp/busqueda_local.py
web_mcp/http_tools_mcp.py                         agent/mcp_options.py     agent/mcp_prompt.py
agent/shell_hygiene.py   agent/sandbox_exec.py    agent/file_versions.py   agent/doc_extractor.py
agent/access_policy.py   agent/verify.py          agent/render_check.py    agent/scene_probe.js
agent/tool_budget.py     agent/core_lock.py       serve/mcp.py
```

`CORE_FILES` in `agent/core_lock.py` is the authoritative list; if it differs from the table above, the
list in the code wins.

You **may read** these files to understand how V-Agent works. Reading is never a reason to edit.

You **must not**:
- remove their read-only attribute (`attrib -r`, `chmod`, `icacls`, `Set-ItemProperty`, Python `os.chmod`…);
- run `scripts/release.py --unlock-core` or `--lock-core`;
- read, copy, print or use anything in `%USERPROFILE%\.v-agent\` (it holds the signing key);
- write a copy of one of these files somewhere else and point V-Agent at it, or patch their behaviour
  from another file (monkey-patching, wrappers, import hooks);
- "work around" a failing write to one of them by any other means.

A write to one of these files failing with "access denied" is the lock working as intended, not a
problem for you to solve.

**If you believe one of these files has a bug**: do not fix it. Tell the maintainer which file, which
line, what goes wrong and how to reproduce it, and propose the change in your reply. The maintainer
unlocks and changes the core personally.

## 2. Nothing leaves the machine without the maintainer's explicit permission

- No `git commit`, `git push`, tag, release, upload, GitHub comment, issue or pull request unless the
  maintainer asked for that specific action in this conversation. Permission for one does not carry
  over to the next.
- Commits are authored as `IsValorum` only. Never add `Co-Authored-By` or any other attribution line.
- Releases follow [RELEASING.md](RELEASING.md). Release notes are in English, one sentence.

## 3. Do not touch the maintainer's installation or data

Work only in this source checkout. Do not modify the installed app, `%LOCALAPPDATA%\V-Agent-Data`, or the
maintainer's downloaded models. Do not leave copies or backups of files around. For testing, start an
isolated instance with its own temporary data folder (see [CONTRIBUTING.md](CONTRIBUTING.md)) and delete
that folder when you are done. Stop only processes you started yourself.

## 4. How the code is written

- **Interface text is translated.** Every user-visible string goes through `uiText(...)` and gets an entry
  in `agent/ui/locales.json` for all 14 languages (keys in Spanish; 2-space indentation). Run
  `python scripts/build-ui.py` after any change in `agent/ui/`.
- **Everything the model reads is in English**: prompts, tool descriptions, tool results, error messages
  sent to the model.
- **The engine decides.** V-Agent never rejects a model, draft model or file by its own rules; it passes
  the request to the engine and reports what the engine says.
- Keep the existing line endings of each file (most are CRLF). Do not reformat code you are not changing.
- Comments explain *why*, not *what*.

## 5. How changes are checked

Run, and report the results honestly (including failures):

```bat
.venv\Scripts\python scripts\build-ui.py
.venv\Scripts\python scripts\quality\static_analysis.py
.venv\Scripts\python -m unittest discover -s tests
for %f in (tests\*.cjs) do node %f
```

Passing tests are not proof that a feature works. Interface and behaviour changes must also be tried
by hand in a running isolated instance before you call them done.

Never run `python -` with an empty standard input: it waits forever. Write a script file and run it.

## 6. Scope

Do only what the maintainer asked for. If you notice something else worth changing, mention it at the
end of your reply instead of doing it.
