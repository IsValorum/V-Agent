# Changelog

All notable changes to V-Agent are listed here. Versions follow [Semantic Versioning](https://semver.org/).
Minor updates delivered through the signed components channel are numbered per version:
**1.0.0 C1**, **1.0.0 C2**… They change only the listed parts and never the version number.

## 1.3.40

- **Workspace synchronization and conversation management:**
  - Deleting a conversation now also deletes its own Sandbox folder; deleting a chat folder outside V-Agent removes the conversation from the interface and history within seconds, while external project folders are never touched.
  - The sidebar gains a selection mode with Select all, a selected count, Delete (N) and one confirmation dialog listing every selected conversation with checkboxes; partial failures keep only the conversations that could not be removed selected.
  - The "Changes not applied" banner uses fixed warning colors (red in every theme, yellow with the Ruby palette) and a shared pill-shaped Apply and reload action.
- **Stable prompt cache while toggling tools:**
  - Tool definitions are frozen per conversation (`wire_tools`) and sent with lightweight `tools__search` / `tools__call` bridges. Disabling a tool mid-chat removes it from execution without invalidating the provider prompt cache; enabling a tool adds it through the bridge immediately. Pure Chat mode never receives bridges.
  - `tool_rule` preserves direct-call behavior for deferred tools; per-turn user dates stay frozen in cached prompts; only changing the On-demand switch invalidates cached prompts.
- **Chat readability and smooth disclosure:**
  - Removed the duplicated Thinking block when a reply begins with text before its first tool call.
  - Removed the heuristic that guessed whether streamed text was an intermediate update or the final answer: text becomes an update when a tool call actually begins, and final answers always remain normal bubbles.
  - Collapsed tool, thinking and group bodies are built lazily when opened, and the opening animation measures after synchronous content rendering for smooth, jump-free expansion.
- **Integrated browser improvements:**
  - Page cleaning (`pc.browser_clean`, on by default) removes ads, menus, cookie notices, related links and repeated boilerplate before the model reads a page, keeps only interactive elements that survive the cleaned HTML, and filters ads from search results; it uses the same cleaning pipeline as WebVisit.
  - The Tools control is now the compact **Clean browsing** pill switch (18 px high), smaller than the browser's 34×20 switch, with the same label in Settings and translations in all 14 languages.
  - Browser downloads no longer show the repeated multi-download permission prompt. Files are stored by default in the active chat's Sandbox with unique names; the model can choose another allowed folder with the optional `save_dir` argument (validated by the access policy). Snapshot results list download names, states and saved paths, and the Downloads panel refreshes while open. A new `browser_tab_download_dir` Tauri command sets the folder per tab.
- **Composer and mode warning:**
  - Attach and file pickers stay enabled while a reply is generating; Send queues the next message with text and/or files and sends it automatically when the reply finishes. Queued files return to the composer if the queued message is removed, and queueing waits for an in-progress attachment read.
  - The Full agent warning adds square checkboxes for "Don't show this again this session" and "Don't show again". Both start unchecked and are stored only when the user confirms. Settings → General adds "Show the warning when enabling Full agent" to restore the warning and clear both opt-outs.
- **Engine updates and shared controls:**
  - llama.cpp updates default to the stable channel from the latest stable GitHub release (including `nightly-tag.txt` pointers such as `v1.2.0` → `b13368`); experimental builds are an opt-in preference (`llama_experimental`). Channel changes reuse cached data, builds are compared numerically and never downgraded, and cards and update notices show Stable/Experimental badges.
  - Shared `.pill-btn` / `.pill-switch` styles with a common animation duration now cover On-demand tools, Clean browsing, conversation selection and batch actions, and Apply and reload.
- **Quality and verification:**
  - Test expectations were aligned with the v1.3.39 console security contract (cross-conversation tab takeover refused), the current worker callbacks, PowerShell 7 schema and fullscreen CSS; the folder-lock test now holds an open file handle instead of racing a child process; ruff has one documented per-file F841 exception for the locked `agent/shell_hygiene.py`.
  - 1,252 Python tests, 69 Node suites, static analysis (ruff, bandit, ESLint) and isolated headless-browser checks for the changed interface flows pass. The interface catalog has 3,357 translated phrases.

## 1.3.39

- **Hardened Unified Console & ConPTY Engine (36 adversarial audit rounds + 15/15 benchmark vs. DeepSeek Harness):**
  - **Shell defaults & PowerShell 7 priority:** Preferred PowerShell 7 (`pwsh`) whenever installed without exposing PowerShell 5.1 as the default option, fixed parser-error detection (`ParseException` inspection in PTY `pwsh`), restored exact `shell_hygiene.py` contracts, and ensured English-only diagnostics across persistent and ConPTY shells.
  - **ConPTY, process tree & lifecycle hardening:** Hardened `win_conpty.py`, `local_console.py`, `pc_mcp.py`, `sandbox_exec.py`, `desktop_runtime.py`, `tool_approvals.py`, `diagnostics.py`, `browser_mcp.py`, `agent.py`, `mcp_prompt.py`, and `serve/mcp.py` across 188 independent extreme and everyday-basic audits covering command quoting, Unicode/UTF-8, exit codes, `wait`/`until` matching, `Ctrl+C`/EOF/cancellation, `set_cwd` while busy, concurrent tab isolation, Sandbox vs. Full-PC boundaries, and error recovery.
  - **Permanent regression coverage:** Added `tests/test_console_contract.py` covering all contract and audit regressions (109+ automated console & provider tests).
- **Silky-Smooth Integrated Browser Dock, Sidebar Resize & Liquid Glass Polish:**
  - **Synchronized browser dock open/close animation:** Eliminated the top-bar button whiplash, the 48 px vertical jump on close, and chunky reflow frames by synchronizing `#browserDock`, `#chatwrap`, `.topbar` `padding-inline-end`, `#windowControls::before`, and `#notificationDock` on one shared duration and Apple-style split-pane easing curve (`cubic-bezier(.32, .72, 0, 1)`), pausing per-frame `ResizeObserver` layout thrashing and heavy `backdrop-filter` re-blurs during motion, and keeping full-screen close smooth.
  - **Fluid sidebar resizing & Liquid Glass Performance card:** Throttled `#sidebarResizer` drags with `requestAnimationFrame` + `body.sidebar-resizing`, applied full **Liquid Glass** surface/border/specular rim (`--liquid-rim`) styling to `#engineCard`, and added `container-type: inline-size` with fluid `cqi` typography and single-line aligned headers so the Performance card compacts smoothly at every sidebar width.
  - **Chat streaming & notification refinements:** Improved chat scroll/grouping fluidity during high-speed (200+ tok/s) streaming and polished notification card presentation.

## 1.3.38

- **DSH-grade API model management, limits, renaming & thinking effort levels:**
  - Added a built-in known-model catalog fallback in `remote_protocols.py` for major API models (including DeepSeek V4.1 Flash/Pro, Claude 4/5, GLM-5.3, MiniMax M4, Muse Ember 1.1, HY4, Gemini 2.5/3, and GPT-5/o3/o4) so context limits (up to 10M), max output tokens (up to 2M), vision support, and supported `reasoning_efforts` (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`) are detected accurately even when providers omit them.
  - Added **Fetch models**, **Show all / Hide all**, per-model **Custom name**, exact numeric **Context** and **Max output** inputs, and a collapsible **Thinking levels** dropdown selector with Auto reset in the API model manager (`POST /api/harness/remote-model-config`, `POST /api/harness/api-models/fetch`, and batch visibility updates).
  - Updated `openai_payload` and `thinking_policy.py` to pass `xhigh` and `max` reasoning efforts faithfully (mapping `xhigh` to `max` only on official `api.deepseek.com`).
- **Prompt cache integrity (>98% hit rate) for APIs & local engines + live Performance telemetry:**
  - Sent `X-Session-Id`, `X-Conversation-Id`, and `X-Agent-Id: v-agent` headers automatically on API requests (keeping `x-opencode-session` only for OpenCode Go or explicit opt-in).
  - Froze per-turn user date notes in `prompt_cache.py` and `agent.py` (for both persistent and temporary chats) so earlier user turns remain byte-identical across turns while the current turn receives fresh date/time.
  - Deterministically sorted `tools_for()` schemas by tool name so MCP server startup order never shuffles tool definitions or busts API/local KV caches across turns or restarts.
  - Kept internal plan reminders transient on the outgoing round (`pending_plan_note`), moved the active Computer Use notice out of the frozen system prompt into a turn note, included finished background job notices (`_bg_entry`) in `prompt_suffix`, excluded `language_rule(messages)` from system-prompt signature invalidation, and sent explicit `cache_prompt: true` to `llama-server`.
  - Fixed the **Performance** telemetry card to distinguish **Cache (last request)** vs. **Cache (cumulative)** with live in-flight SSE usage updates.
- **Consolidated `Thinking` + `Tool` turns, Liquid Glass polish & console refinements:**
  - Folded consecutive reasoning and tool call runs into a single chronological collapsible dropdown (breaking cleanly on intermediate visible text updates).
  - Restored live **Liquid Glass** blur during floating window dragging using device-pixel-aligned `left`/`top` in `rAF` (fixing the transparent-while-dragging regression from v1.3.37), applied Liquid Glass styling to all nested API/engine panels and `<details>` disclosures, aligned concentric corner radii across `#thinkingMenu` and `.agent-small-menu` so active pills never overhang, removed composer button drop shadows, prevented `:focus-visible` ring clipping, and added roving arrow-key navigation across composer and segmented controls.
  - Honored custom tab `title` when creating tabs via `tab_id="new"` and included a clear shell-restart note on `console` `action="stop"`.

## 1.3.37

- **Real PowerShell 7 (`pwsh`) execution & English console diagnostics:**
  - Fixed an inverted check in `agent.py` that silently downgraded `shell="pwsh"` to Windows PowerShell 5.1 whenever PowerShell 7 (`pwsh.exe`) was installed; `shell="pwsh"` now launches real PowerShell 7 (with `&&`/`||` support) and keeps tab metadata accurate.
  - Added a dedicated hint in `shell_hygiene.py` when a PowerShell cmdlet (such as `Read-Host` or `Start-Sleep`) is invoked inside `cmd`, guiding the model to use `shell="powershell"` or `shell="pwsh"` instead of reporting it as missing from `PATH`.
  - Set `CurrentUICulture = 'en-US'` at startup for persistent structured and ConPTY PowerShell/`pwsh` sessions so runtime and parser errors returned to the model stay in English.
- **Custom CLI flags for all local engines (strictly validated):**
  - Added a multiline **Custom flags** textarea in **Engine options** (Custom mode) for **Strata**, **Strata Rust**, **llama.cpp**, and **Project Maya** (also saved in engine profiles), supporting one flag per line or space-separated flags with quoting and `#` comments.
  - Every custom flag is validated against the installed engine binary's `--help` on load; unknown flags or reserved transport flags fail the load loudly with a clear error message instead of being silently ignored, and editing/clearing custom flags cleanly removes previous flags from saved configs.
- **Smooth Liquid Glass window dragging & complete translations:**
  - Paused heavy live `backdrop-filter` blur while dragging, resizing, or animating floating windows in **Liquid Glass** (restoring full live glass immediately on release) and aligned drag `translate3d` offsets to physical device pixels so window movement stays locked to the display's native refresh rate (60–240 Hz) without lumpy blur artifacts.
  - Translated all model template status lines (`no registered repo: using local copy`, `calls`, etc.) and the new custom-flags UI across all 14 interface languages.

## 1.3.36

- **Hardened unified ConPTY console & multi-round stress-test fixes:** completed a full audit and five adversarial stress-test rounds across `local_console.py`, `win_conpty.py`, `pc_mcp.py`, `sandbox_exec.py`, `shell_hygiene.py`, `desktop_runtime.py`, and `mcp_prompt.py`:
  - Isolated per-conversation default tabs, history, and working directories with strict `owner_id` scoping so concurrent chats never share or steal active tabs.
  - Hardened ConPTY command lifecycle: atomic prompt-marker/OSC completion detection, accurate exit codes, non-blocking `wait`/`until` matching without echoed-command false positives, responsive `Ctrl+C` / `EOF` / `stop` / cancellation handling, safe `set_cwd` guards while busy, and clean alternate-screen resize behavior.
  - Hardened Sandbox vs. Full-PC boundaries: stateless Microsoft MXC Sandbox execution with cancellation support, strict host-only action guards, and cleaner, noise-free model-facing outputs and shell hygiene hints.
- **Vivid, low-overhead UI animations & elastic segmented controls:**
  - Upgraded `VALMotion` and CSS transitions across switches (iOS/macOS tactile press stretch + spring bounce + RTL support), disclosure chevrons, dropdown menus/popovers (3-keyframe spring bloom with staggered item entrance), dialogs, and tactile button presses while keeping **0 idle repaints**.
  - Rebuilt segmented pill dragging (horizontal and vertical bars such as `Chat / Light / Standard / Full`) with frame-rate-independent elastic chase, velocity-driven jelly stretch/squash, inward edge compression strictly clamped inside the capsule, `±28 px` magnetic release tolerance, and pending-selection hold to eliminate backwards whiplash on release.
  - Eliminated Chromium `backdrop-filter` tile seam lines and clipped glow boxes on hover tooltips (`#agentModeTooltip`, `#helpCard`, `.metrics-detail`) and composer controls across all visual styles (Glass, Liquid Glass, Soft, Art Deco, AMOLED).
  - Added a global **Show help tooltips** switch in **Settings → General** (translated across all 14 interface languages) to hide all help tooltips, `?` cards, metrics popups, and native browser tooltips on demand.
- **Accurate local engine readiness & zero-lag smooth text:**
  - Fixed premature "model loaded" reporting in **Strata**, **Strata Rust**, **llama.cpp**, and **Project Maya**: V-Agent now pre-reads model weights (`--model`, `--draft-model`, `--mmproj`, `--ple`/`--shard` when not lazy) and waits for engine child processes to finish disk reads, RAM growth, and Windows `mmap` page faults (`num_page_faults`) before reporting ready—even in `on_demand` mode or with custom/updated binaries—preventing cold 600 MB/s disk reads and slow first-prompt prefill after a model is already marked loaded.
  - Tightened **Smooth text while generating** pacing in `composer.js` so normal tokens and bursts (up to ~400 chars/frame) render on the very next display frame at the model's exact generation speed with zero artificial lag, reserving a brief ~28 ms glide only for massive sudden chunks.

## 1.3.35

- **Per-conversation console isolation:** each chat keeps its own persistent console tabs keyed by conversation ID (`owner_id`) across every console action (`run`, `start`, `wait`, `status`, `input`, `signal`, `stop`, `clear`, `cwd`, `new_tab`), preventing chats that share a workspace folder from sharing shell state, stealing busy tabs, or leaking defaults to ownerless calls.
- **ConPTY reliability and responsive cancellation:** rejected concurrent starts on busy PTY tabs, kept `running`/`agent_running` synchronized on command completion, handled custom prompts without OSC markers (including scripts loaded via dot-source or `call`) without false positives on progress output, prevented `wait`/`until` from matching the echoed command line or settling early on silence, fixed `TerminalScreen.resize` across alternate-screen exits, guarded `set_cwd` while a PTY command is running, and chunked PTY waits so user cancellation interrupts promptly with `Ctrl+C`.
- **Truthful signals, interrupts, and Sandbox cancellation:** preserved `conhost.exe` during structured `Ctrl+C` interrupts so subsequent external commands continue to work, normalized `signaled`/`signal`/`stopped`/`until_found`/`note` fields across all console actions and modes, propagated `cancel_event` into Microsoft MXC Sandbox runs with `stop_pending` overlap protection, and aligned Sandbox console UI controls so host-only buttons and shortcuts never trigger invalid requests.
- **Task plan localization and progress tracking:** registered `#planWindow` with the interface i18n observer while protecting user- and model-authored step text from translation, reinforced incremental checklist guidance, and added a transient per-round progress reminder for unfinished plans without polluting stored turn logs.
- **PowerShell command hints:** added guidance for non-terminating cmdlets inside `try/catch` without `-ErrorAction Stop` and negative `.Substring()` indices.

## 1.3.34

- **Unified terminal tool and native Windows ConPTY engine:** unified `pc__shell_run` and `pc__console` into `pc__terminal` and added a native Windows ConPTY pseudo-console with a colored VT100 virtual screen buffer (`OSC 9;9` live working-directory tracking, `OSC 133;D` command completion and exit codes, scrollback, alternate screen, interactive stdin, control signals, and `wait`/`until` matching).
- **Strict Sandbox and Full-PC isolation:** isolated Sandbox console runs execute statelessly inside the verified Microsoft MXC container with no network and 2 MB output capture; switching down from Full-PC to Sandbox immediately terminates live shells and ConPTY tabs and resets state; Sandbox Tab completion stays confined to the workspace without host environment or PATH leakage; agent tabs reset automatically when switching conversations or workspaces so nothing carries over between chats.
- **Upgraded multi-tab Console interface:** added a live Sandbox/Full-PC access badge, Direct Keyboard Mode on live ConPTY tabs, incremental ANSI/256/TrueColor/OSC-8/clickable-path rendering, `PTY+` and `STD`/`ConPTY` mode toggle, `Ctrl+C`/`EOF` controls, live working-directory bar with folder picker, elapsed timer, exit-code pill, `Ctrl+R` searchable history, `Ctrl+F` regex and case-sensitive search, visual Tab completion chips, `.log` export, and delta SSE streaming.
- **Reliable shell input and background job notifications:** fixed multi-line `cmd` `set /p` pre-fed stdin handling, switched structured console completion scanning to O(1) tail windows, and added automatic completion notices for tracked background jobs.
- **DFlash/DFlash2 draft folders and persistent planning state:** added folder-based safetensors draft selection across Strata, Strata Rust, and Project Maya, expanded speculative draft token choices up to 7 tokens, and persisted per-conversation task plans and goals atomically across restarts with automatic cleanup when conversations are deleted.
- **Typography, light-mode readability, and translations:** kept intermediate updates and reasoning blocks compact, scaled headings and tool overviews cleanly with text size, improved day-theme tool error ink contrast, deduplicated runtime `PATH` bootstrapping, and translated all new interface text across all 14 interface languages.

## 1.3.32

- **Computer Use overlay and cancellation:** a native desktop frame marks Computer Use on every monitor and stays above other applications. A user-only Cancel button is excluded from screen captures and ignored by model input; clicking it returns a normal, non-error cancellation to the model instead of an error. `computer__release` ends the session early and the overlay hides automatically when the reply finishes.
- **Cleaner interface behavior:** removed every memory-exceeds warning from the model panel, made clicks and animations feel immediate, fixed single-click and drag behavior for segmented controls, smoothed mouse-wheel scrolling alongside the precision touchpad, and pinned the browser status after the generated reply. The active goal lights up in the top bar and its panel opens below the goal button, with yellow for active and green for completed goals.
- **Chat streaming:** intermediate updates render complete Markdown inside their capsule, long live blocks finalize cleanly when streaming ends, and the first update no longer remains as raw text.
- **Tool contracts and truthful results:** built-in MCP tools report structured failures honestly and return real output, including filtered `web_visit` sections, `code_check` runtime notes, `draft_resume` store guidance, `pc__project_map` support for RTF and PDF documents, and `sys_info` removal because it duplicates shell access. Deferred tools validate their real schema, bridge direct calls, recover a dropped tool name, and accept consistent parameter aliases for keyboard, mouse and browser actions. `pc__browser` clarifies `tab` versus `tab_index`, makes `press` selector optional, and documents that download HTTP errors come from the remote server.
- **On-demand, browser and engine fixes:** the on-demand tool switch reflects and persists its real state, prompt caches invalidate when tool options change, `pc__code_check` runs with a real Python inside the packaged core, and local tool features stay usable on non-Strata engines in issue #6. Browser search tabs, parallel tab reads, scroll actions and `extract` values are handled consistently.
- **Interface translations:** all new and changed interface text is translated across the interface languages.

## 1.3.31

- **Tools on demand, revisited:** every required parameter now keeps its description, so `path` is never a bare `string` and `fs_write`/`fs_edit` are no longer called without it. The bridges validate the real schema before running, so a missing argument names the field instead of failing inside the server. `tools__search` can list the whole catalog in one call (or by group) instead of eight searches, and the on-demand prompt keeps the working-folder and file-creation rules instead of replacing them. The `path` contract is identical with on-demand on and off.
- **Engine profiles for every engine:** the profile bar is now an Automatic / Custom pill, saved profiles are chips with their own rename and delete menu, and only the values you changed are stored, so a profile that sets the batch size leaves layers, slots and checkpoints on Auto. Applying an engine closes the engine window once it is applied.
- **Drag the pills:** every segmented control (agent mode, local/APIs, engine profile, GPU layers, section tabs) can be dragged with the pointer, with the pill following it and the choice applied on release.
- **Answer the agent in your own words:** the question dialog always shows a labelled free-answer field with its own send button; with no options, the cursor goes straight to writing. Esc still means "let the agent decide".
- **The red "Apply and reload" banner is back for every setting:** editing sampling, reasoning or cache switches of an already loaded model used to save silently. Any change now lights the banner and one button applies everything together.
- **Tool reliability:** `web_visit` with `find_in_page` returns only the matching sections instead of the whole page; `code_check` explains that `runtime_checked: false` means "not executed", not "not checked"; `draft_resume` explains the internal `drafts/` store and the readable `recuperados/` copy; a truncated output no longer claims file reading is disabled.

## 1.3.30

- **Native planning and delegation tools:** added conversation plan and goal tools, one-shot subagents, model-facing scheduled tasks, and a frontend-only ask-user tool. They follow the selected mode/access switches and approval policy; subagents inherit the workspace, model and permissions without recursing or changing long-lived orchestration state.
- **Prompt cache, token cost and clarity:** shortened model-facing instructions and tool schemas while keeping required capabilities, limits and English text. Frozen prompts now survive instruction edits until the client confirms them; skill notes cover removals, readditions and updated descriptions; the first memory save no longer rewrites a chat's cached system prompt. Reasoning can be fully off with a stable prefix, tools stay in the final recovery round, local subagents only run when their parent cache is protected or the user opts in, and stateless API chats get stable cache affinity from their initial prefix.
- **Capability-aware interface:** tools that need another mode, PC access or an optional assistant feature show why they are locked. Each mode keeps its own choices, native tools can be enabled independently, and scheduling exposes its actions through the agent. Updated the user guide and all 13 interface languages.
- **HTML rendering and tool reliability:** `web_render` accepts `?query` and `#fragment` and reloads same-document fragment navigations; recovered calls glued to a fence or thinking marker keep their tool structure; edit batches report the 12-edit limit clearly; API responses never offer the frontend-only ask-user schema.

## 1.3.26

- **Fixed multi-tab browser bridge (`open_tabs`, `read_tabs`, `tabs`, `scroll`):** allowed all multi-tab and scroll actions in `/api/harness/browser` and raised `/api/harness/browser/result` to 8 MiB so parallel multi-query searches and multi-tab reads work end-to-end without `Unsupported browser action` or 128 KB payload errors.
- **Restored intermediate Think blocks & in-place browser updates:** preserved all intermediate **Pensamiento** blocks in chronological order above **Usando navegador**, and streamed short intermediate browser updates directly in place above **Usando navegador** from the first character without jumping.
- **Fixed composer color stability & browser dock open animation:** removed the Liquid Glass generation-time background override on the composer box so it never shifts color while generating, and fixed the integrated browser dock slide-in animation on open (matching its close animation and gliding `#chatwrap` smoothly).
- **Wired all Appearance controls across every style:** connected **Tus mensajes**, **Paneles**, **Fondo de los selectores**, **Sombra de texto**, **Desenfoque**, **Barra lateral**, **Cuadro de mensaje**, **Ajustes**, **Bordes**, **Redondez general**, **Esquinas de mensajes**, **Esquinas del cuadro**, **Interlineado** and **Espaciado** so all 24 controls respond live (including in Liquid Glass, preserving its transparent default and Terminal's `0px` geometry).
- **Accurate GPU fit badges & fast Strata model checks:** fixed `fitVerdict` to check `m.total <= freeGpu` so large MoE and combined models that spill into RAM always show **GPU + RAM, más lento** instead of **Cabe en la GPU**, skipped HTTP polling when Strata is stopped, and parallelized the model-list fit queue (3× faster).

## 1.3.25

- **GPU layers, MoE CPU offload and live GPU + RAM memory breakdown:** moved GPU layer controls into **Opciones de llama.cpp** with an `Auto (--fit)` / `Por capas` switch that reads exact layer counts directly from unloaded GGUF files, added MoE CPU offload controls, fixed partial-offload memory estimation, and synced live GPU/RAM/Total estimates in real time across the Model and Engine Options windows.
- **Redesigned integrated browser & multi-tab intelligence:** added smooth open/hide animations tied to the animation speed setting, rounded controls and refreshed duotone icons (renaming close to **Ocultar navegador**). Upgraded browser DOM extraction and added universal page-noise cleaning (`agent/page_clean.py`), search category tabs (`all|images|news|videos`), parallel multi-query searches (`queries[]`), parallel multi-tab open/read (`open_tabs`, `read_tabs`, `tabs`, `scroll`, `tab_index`), removed hard tab caps and `max_chars` (delivering Antigravity-style 46 KB direct reads with full overflow auto-saved to `outputs/`), and kept all model-facing instructions compact and in English.
- **Fixed HTML code preview in desktop builds:** served sandboxed previews through a dedicated local `/api/preview/<token>` endpoint with a clean nonceless CSP (preserving `sandbox="allow-scripts allow-modals"`) so inline `<style>` and `<script>` render cleanly and the loading bar clears immediately.
- **Unified browser status and separated intermediate updates in chat:** collapsed contiguous browser rounds into a single **Usando navegador** status block pinned at the bottom of intermediate updates (showing only the live current action without step-count clutter), and styled intermediate agent progress updates as calm compact blocks with a downward `↓` flow arrow and a subtle divider above the final reply.

## 1.3.24

- **Display-Hz smooth scrolling and live generation smoothness:** added automatic display refresh-rate detection (60–360 Hz) and a universal frame-rate-independent smooth scrolling engine across the entire interface (chat, Think blocks, code blocks, sidebar, menus, dialogs and floating windows) while keeping precision touchpad inertia native. Throttled redundant live telemetry wakes (including `llama.cpp`), made Think blocks append incrementally at real generation speed without stalling, and paused heavy full-window Liquid Glass blur during generation/dragging so scrolling stays fluid on every GPU and monitor.
- **Instant engine updates and clean context meter:** clicking **Update** on any engine now begins and displays download progress immediately without waiting on an offline engine stop, and fresh conversations no longer inherit context numbers from an unloaded model.
- **Redesigned icons and desktop window controls:** updated the top-bar and composer icons to centered duotone SVGs with click animations driven by the animation speed setting, made the `+` attach button circular outside Terminal mode, and expanded the minimize/maximize/close buttons to full flush `48×48` hit squares with compact rounded hover highlights.
- **Modern Art Deco and authentic Terminal styles:** redesigned Art Deco with smooth architectural curves, curved filigree ornaments, sliding segmented pills and proper sliding toggle switches everywhere; sharpened Terminal mode to an authentic `0px` TUI across every surface, window, control and switch.

## 1.3.23

- **Live updates and scrolling:** replies, tools, activity, telemetry, statistics and context keep updating while reading or scrolling, including inside Think blocks and code blocks; nested scrolling no longer flips follow mode, and releasing a scrollbar drag at the bottom resumes following.
- **Memory breakdown and conversation context:** the memory estimate now refreshes for every model, KV, context and engine change instead of cancelling its own pending request, and each conversation keeps showing its own context usage and percentage even with no model loaded, for APIs and local engines.
- **Approvals during generation:** the approval level can be changed while a reply is running and applies to that turn immediately for local engines and APIs.
- **Picker, controls and browser button:** “Elegir archivo de Models” opens V-Agent's models folder, composer controls show themed borders in every Appearance style, model rows no longer repeat their name in a hover card, and the green active browser glow stays visible under the pointer.

## 1.3.22

- **Expanding Think no longer freezes the interface:** opening a streaming reasoning block during generation rebuilt its entire Markdown paragraph (parsing, HTML replacement and layout) on every frame, which with long reasoning saturated the main thread and froze the window, smooth text and live statistics. Long live paragraphs are now appended as incremental plain text at per-frame cadence and formatted as Markdown when the paragraph closes or the reply ends, keeping display speed at the model's output rate without dropping Think updates below the normal streaming cadence.

## 1.3.21

- **Apply and reload now completes with vision:** the unload that starts the reload was sent without a JSON content type, so the core rejected it with 415 “Se requiere JSON.” and the model never reloaded with the newly saved vision settings. The request now sends JSON like the rest of the core API; after applying, the model reloads with its vision encoder and reads images.
- **Cargar modelo fixed:** the button passed its click event as the model id, so the core rejected the load as an unknown model. It now loads the selected model normally, saving pending vision/mmproj changes first so the model and vision start together.
- **Simpler vision panel:** removed the confusing standalone “Guardar para próxima carga” button; settings are saved by **Cargar modelo** or **Aplicar y recargar**. The mmproj and encoder fields now show only the file name (the full path remains in the tooltip), instead of the whole folder path.

## 1.3.2

Vision settings and browser management release: activating vision before loading works, and the integrated browser gains local files, per-engine incognito and history clearing.

- **Vision settings apply reliably:** configuring an mmproj and checking “Activar al cargar el modelo” now also saves the vision settings when using the normal **Cargar modelo** action (not only “Aplicar y recargar”). After a model load, the reload banner now re-enables its button when the engine stops being busy, fixing the case where the banner said there were changes to apply but **Aplicar y recargar** did nothing.
- **Browser management:** the integrated browser can open local HTML files (the address bar accepts paths and `file:` URLs, and the start screen has **Abrir archivo local**). The model's local-file URLs are constrained by its workspace access policy. Each engine can now keep its own **Incógnito para este motor** setting: its new tabs use a WebView2 InPrivate session and do not enter the history list. The History view has **Borrar historial**, which clears its own list and WebView2's browsing history while preserving cookies and sign-ins. Also fixed the first HTTP page opened after a local file being falsely blocked as third-party by Brave Shields.

## 1.3.1

Browser privacy and reliability release: Brave Shields in the integrated browser, safer browser control and uploads, and a shorter model guide.

- **Integrated browser:** the agent keeps control across pauses and other tools, and releases it explicitly with `pc__browser action="release"` (or `close`), when its turn ends, or when the user takes control. The panel can be closed and reopened without releasing control. The page stays visible and scrollable, but ignores user input while the agent works; the control bar moved to the bottom, the dock resizes from anywhere along its edge, and snapshots show longer link URLs plus instructions for following links and checking the final redirected URL.
- **Integrated browser — Brave privacy engine:** the integrated browser now runs Brave's `adblock-rust` engine with bundled EasyList, EasyPrivacy, uBlock-mirror and Brave filter lists (ads, trackers, telemetry, cookie notices, social embeds), site-specific cosmetic filtering, Brave's tracking-query clean-up and link-tracking debouncing, Global Privacy Control (`navigator.globalPrivacyControl` and `Sec-GPC`), origin-capped `Referer`, and WebView2 strict tracking prevention. JavaScript `alert`/`confirm`/`prompt` no longer freeze the agent: they are answered, recorded and shown in the next snapshot; `<select>` and checkbox/radio can be filled by their visible label/state. Filter data refreshes with `scripts/update_browser_shields.py`; native Chromium-only HTTPS-first, farbling, Tor private windows and Brave's paid VPN are not part of this WebView2 integration.
- **Browser tool guidance and uploads:** the `pc__browser` description was compacted from 1,242 to 966 characters (the full injected instruction from 1,290–1,436 to 1,014–1,160) without dropping search, link, redirect, eval or persistent-control rules. It now documents `upload`: `pc__browser action="upload"` sets a page's file input from `selector` plus up to eight `paths`, inside the sandbox policy (Full-PC paths when enabled), up to 24 MB total, and works for single and multiple file inputs.
- **Status and window chrome:** the connection dot is green and says “Agente conectado” only with a loaded model; otherwise it shows “Sin modelo”, “Cargando…” or “Sin conexión”. Window controls keep normal square hit areas while the hover highlight stays inset, and closing V-Agent while the agent works asks for confirmation. The six new strings are translated in all 13 languages (3,074 translated phrases).

## 1.3.0

Hardening, reliability and interface-polish release: a wider core lock, tougher tool and server boundaries, more robust local engines, and a clearer agent workspace.

- **Security and boundaries:** the lock now covers the whole runtime source tree; sandbox file access, web tools and the visible browser require signed workspace tickets; tool and document extraction limits were tightened; admin helper credentials no longer travel in argv; memory storage is process-safe and core and tools fail closed outside the workspace.
- **Server and engines:** stalled generations have a watchdog and safer slot release, shutdown always closes its servers and image helper, vision-cache pins no longer disappear under memory pressure, server preflights happen before startup, and API/image/engine edge cases return errors without leaving processes behind.
- **Tools and context:** the declared 1,000-token tool budget was removed (it was no longer trimming); tool JSON is serialized without insignificant whitespace, saving 15–17 % of the injected prompt with no content changes. On-demand tools remain optional and off by default.
- **Sandbox and combined models:** `pc__web_render` runs again in Sandbox inside the Windows process container with its network blocked; the combined-models button now acts as a file selector, asks whether the file is part 1 or 2, remembers the last folder per picker (Downloads by default), and its “choose another file” buttons are real outlined controls. GGUF placeholders such as `Hf_Model` no longer replace the real file name in the suggested combination name.
- **Interface:** messages can be queued while the model is generating; dropdowns and dialogs use the local Motion runtime, including every `<details>` disclosure and native select pickers, and follow the animation-speed and reduced-motion preferences. There is no extra composer focus outline or halo (the added line flickered when a mode button took focus); “Elegir borrador…” has a visible button outline. The site and interface were updated to 1.3.0 with 3,068 translated phrases.
- **API setup and models:** the API context controls are always visible and the slider reaches the exact provider-declared limit (for example 1,000,000 tokens); setting response limit to 0 fills the API's reported output maximum (V-Agent's 32,000 fallback when the API is silent). Images are allowed by default and each API model has an automatic / always / never selector based on provider capabilities. The API model manager hides models from the fast picker and offers “Ver modelos ocultados” to restore them. Returning from APIs to “En este equipo” restores the previously selected local engine without opening the engine window, and disconnecting an API says so instead of talking about a local engine.
- **API performance and cost:** Rendimiento shows provider tok/s and cache hits, the last API usage and all returned numeric usage fields, plus input, output, cache and hit-rate totals for the current conversation. Cache hits are highlighted in amber below 90 %. API options, the composer layout and translations were refreshed (3,068 translated phrases).
- **Sandbox tools:** Windows PowerShell now runs inside the Windows process container like CMD, with workspace-only reads/writes and blocked network; `web_render` stays sandboxed rather than asking for Full-PC, and the model-facing guidance says so.
- **Integrated browser:** typing a query in its address bar now searches Google; the agent's `pc__browser` has a `search` action with Google as the default (Bing and DuckDuckGo are optional). Snapshots decode legacy Google, Bing and DuckDuckGo result redirects, hide opaque Google `/goto?url=` tokens, and tell the model to open a result with `click` (which returns the final URL) instead of trying to decode it with `eval`. While the agent is using the browser, the dock is blocked by an inert modal with a “Stop and take control” button; stopping cancels pending browser requests and the model receives an English notice that the user stopped its use. The model-facing descriptions state the search order: `search__web_search` when enabled, otherwise `pc__browser` with `action="search"`; `web__http_request` is for a known URL or API, is not a search engine, and is never the first choice for a web lookup.
- **Prompt-cache stability:** the frozen system prompt is now stored in `prompt-snapshots.json` so a core restart re-sends the same bytes. When the AGENTS.md instructions change between turns the update is appended as a note at the tail instead of rewriting the cached system; explicit feature switches still rebuild it. Cache counts accept the provider fields of OpenAI, DeepSeek and Anthropic. Measured saved-chat reuse was 88.0 % (4.33 M of 4.92 M prompt tokens); it is shown as data, not forced to 90 %.

## 1.2.39

Mode tool matrices with per-mode defaults and restore, any-file attachments with engine-decided handling, strict off-switches for optional assistant features, visible-only background browser, and approval consistency.

- **Mode tool matrix and defaults:** **Chat** keeps only optional web search/reading and now accepts **any file** through the composer `+`: text, code and documents (PDF, DOCX, XLSX, PPTX, ODF, EPUB, RTF, HTML, XML, CSV) are extracted locally to text, and images are sent as images so the engine/model decides whether it can process them; no client-side type/size/count/vision gates remain and an engine/model error is shown if processing fails. **Light** starts with its essential tools plus **commands and the shared console** on; **Standard** is the middle tier (Light plus the visible browser, HTTP/downloads, Hugging Face and background jobs); **Full** starts with **all normal tools** on, adding desktop control and the elevated administrator helper (console, desktop control and administrator still require Whole PC). Optional extras stay off by default and are unavailable in Chat; past-chat search stays out of Chat and Light. Disallowed tools are locked in the Tools window, each mode remembers its own last selection of allowed tools when switching back, and a **Restore default tools** button resets the current mode. Approvals remain exclusively controlled by the chosen approval level: **Automatic never asks in any mode**, and no mode adds approvals of its own.
- **Visible-only browser:** the autonomous/headless browser switch and its MCP server are no longer offered; the **visible browser** handles search engines and sites that block plain HTTP/search, now running in the background when the model uses it. The browser icon in the top bar pulses green while the model works, and the user can open or close the browser panel to watch without interrupting the model's session (desktop commands accept a hidden/visible flag and no longer force the panel open or steal focus in background use).
- **Tools window assistant switches:** **Continuous learning**, **Memory**, **Skills** and **Search chats** can be turned on or off independently in the Tools window (and learning in Settings → General). All four are off by default, and existing installs migrate them off once after upgrading. A switch fully controls the model request: when off, the feature's tools, prompt section, guidance, reminders and stored turn notes are left out; when on, they are included. Disabled switches also remove cross-references from other tools' descriptions (for example, no browser, console, job or skills mentions when those are off, and no learning wording when learning is off), and Chat/Light never receive past-chat tools or their prompt even when the switch is on. With continuous learning off, the model only saves notes or skills when the user explicitly asks. **Search chats** asks for approval before reading unless approval mode is Automatic, and its prompt/tool text only encourages it when the user explicitly asks about an earlier conversation. Memory notes apply only while **Memory** is on, skills only while **Skills** is on, and unattended scheduled runs keep memory, skills and past-chat search off.
- **Skills tool guidance:** prompt and note instructions name the unified `skills__skill` tool (`action: view` / `action: save`) that the agent exposes, instead of hidden per-action tool names.
- **Combined models:** the model card follows the registered combination when older leftover entries share its model id, so a part that exists and loads is no longer marked as missing.
- **Draft model card:** single-column padded layout so long draft file names, labels and the status line stay inside their box.

## 1.2.38

Prompt cache reuse and continuous learning, hardened core and tools, and clearer interface controls.

- **Prompt cache and conversation reuse (`prompt_cache.py`, `agent.py`, `remote_protocols.py`, `engine_manager.py`, `scheduled.py`, `desktop_runtime.py`):** the system prompt stays fixed for each conversation and skills saved mid-chat are announced in a short note on the next message, so local engines reuse the prompt prefix and provider caches keep their hits. Claude connections gain an adaptive prompt cache duration (`auto`, `5m`, `1h`) with a static system prefix breakpoint and up to four cache markers; the official OpenAI endpoint receives a stable per-conversation cache key. Reply details show the cache hit percentage.
- **Continuous learning and memory/skills (`agent.py`, `memory_store.py`, `memory_mcp.py`, `skills_store.py`, `skills_mcp.py`, `mcp_prompt.py`, Settings):** a new **Continuous learning** switch (on by default, Settings → General) keeps memory tools available from the first chat, adds a short learning rule and occasional reminders, and keeps its guidance in English; memory is for lasting facts and preferences, skills for reusable procedures. Scheduled tasks never write memory or skills.
- **Model-facing text in English:** every prompt, tool description and system note sent by V-Agent is in English while messages, system prompts, memory and skills written by the user are kept as written.
- **Hardening and fixes (`agent.py`, `mcp_options.py`, `code_insight.py`, `maya_engine.py`, `serve/`, `tools/gguf_reader.py`, interface):** full code audit across the core, local servers, tools and stylesheets, with fixes to option-cache invalidation, stream and request handling, model metadata, code diagnostics, markdown and rendering edge cases, plus reviewed static-analysis allowances.
- **Interface and translations (`settings-hub.js`, `chat.js`, `market.js`, `engine-controls.js`, `locales.json`, styles, guide):** the prompt cache duration selector, cache hit row, continuous learning help, readable tool names and parameter labels for memory and skills tools, stacked scheduled-task form, refreshed MCP connections after changes, friendly API connection names, and updated guide and translations (2,990 phrases in 14 languages).

## 1.2.31

Consolidated single-tool MCP actions for small models, hardened file harness and code diagnostics on existing files, compact combined-model card, and shadowless composer styling.

- **Consolidated MCP action tools (`pc_mcp.py`, `admin_mcp.py`, `computer_mcp.py`, `skills_mcp.py`, `agent_profiles.py`, `mcp_prompt.py`, `tool_approvals.py`):** unified repetitive endpoints into `pc__job`, `admin__admin`, `skills__skill`, `computer__window`, `computer__mouse`, and `computer__keyboard` with explicit `action` enums, per-parameter schema descriptions, and `distinct_tools` discovery deduplication while keeping legacy routes and per-action approvals intact.
- **Diagnostics & file harness (`code_insight.py`, `diagnostics.py`, `verify.py`, `render_check.py`, `file_versions.py`, `pc_mcp.py`):** fixed `code_check` diagnostics on pre-existing files (accurate line ranges, multi-language checks, and direct `fs_edit` surgical flow), added non-destructive `destination` restores to `file_history`, hardened `fs_manage`/`fs_copy` (case-only renames, cross-drive moves, conflict checks), and standardized all model-facing MCP outputs in English.
- **Interface & localization (`chat.js`, `locales.json`, `styles/`):** compacted the Combined Model summary card, removed `box-shadow` from the composer box and controls across themes, and added localized titles for the consolidated tools (`Trabajos`, `Administrador`, `Habilidades`, `Ventana`, `Ratón`, `Teclado`).

## 1.2.30

Shadowless windows and menus, smoother scrolling during streaming, combined models without automatic disk scans, themed tooltips, and core MCP/scheduled/packaging fixes.

- **Interface polish & scrolling FPS (`chat.js`, `composer.js`, `markdown.js`, CSS):** removed `box-shadow` halos across all notifications, dialogs, windows, menus, tooltips, and `<select>` pickers; replaced chat `mask-image` and live `backdrop-filter` overhead during generation with GPU layers and paced repaints while scrolling, eliminating frame drops; kept the docked project/mode strip smoothly in its own lane behind the composer box.
- **Combined models (`combined_models.py`, `desktop_runtime.py`, `combined.js`, `v-agent.html`):** eliminated automatic directory scanning so the Combined Model selector lists only previously chosen files (`combined-choices.json`) alongside an **Open Models folder** button; enforced loaded-model protection for Strata when deleting, editing, or forgetting models.
- **Themed tooltips & On-demand switch (`agent-modes.js`, `settings.js`, `mcp.js`, CSS):** routed tooltips across the app through the active theme and style (including Terminal and Art Deco), gave `#deferToolsBtn` a permanent border with accent fill when active, and synced the tool budget counter immediately on change.
- **Core, MCP & scheduled fixes:** added `--role memory` and `--role skills` dispatch in `backend.py` and `core.spec`; closed SSRF redirect bypass in `http_tools_mcp.download()`; fixed multi-run persistence (`/api/chat` `persist_run`), daily reschedule edits, and sidebar refresh for scheduled tasks; stopped `/api/mcp` budget probes from mutating `DIFERIDAS`; fixed `tools__call` saved-file tracking, recursive skill deletion (`skills_store.py`), browser open-folder fallback, and same-target active duplicate checks in `memory_mcp.py`.

## 1.2.29

Prompt caching for Claude connections, agent memory and skills managed from Settings, tool loading on demand, and scheduled tasks.

- **Claude prompt caching (`remote_protocols.py`, `engine_manager.py`, `engine-controls.js`):** Claude connections send up to four cache breakpoints (the end of the system prompt plus the last three messages), so everything already sent is re-read at the cached rate; one-shot requests stay unmarked. The switch lives in the Claude connection fields, and the message details show "N new · M cached" like OpenAI, with the prompt total unchanged.
- **Agent memory (`memory_store.py`, `memory_mcp.py`, Settings → General):** the assistant saves short notes across chats with `memory__save` — asking first, and only when asked to remember something. Every note is listed with a switch, a per-note delete (with confirmation), an add form and "Delete all"; only active notes reach the prompt. With no active notes the memory tools and guide stay out of the prompt and the model is told to ask you to enable one instead of claiming a save.
- **Skills (`skills_store.py`, `skills_mcp.py`, Settings → Plugins):** SKILL.md procedures loaded on demand from a compact index, listed, viewed and removed from Settings (two-click confirmation).
- **Search inside the history (`session_search.py`, sidebar):** the conversation search also looks inside saved chats (local index) and shows matching snippets; an empty search says "No matches".
- **Tools on demand (`mcp_options.py`, `agent.py`, Tools window):** an optional switch ("On demand") replaces most tool schemas with two bridge tools (`tools__search`, `tools__call`) and loads the rest when used; off by default, and a hover tooltip explains it.
- **Scheduled tasks (`scheduled.py`, Settings → Tasks):** a saved instruction runs on an interval or daily while V-Agent is open, each task with its own conversation and automatic permissions (the access mode still applies). Finished runs are announced, and the reply stays in the task's chat.
- **Memory and skills switches:** the Tools window turns both families off; their tools and their prompt section follow.
- **Fixes:** deleting a memory, a skill or a task always asks first; searching with no results no longer says there are no chats; form errors for tasks are shown in the interface language.

## 1.2.28

Smoother streaming text, notifications in one place with release notes that unfold inside them, and written rules for AI agents.

- **Streaming text (`composer.js`):** a reply and its reasoning appear smoothly, a few characters per frame, at the speed the engine actually generates them; the text never lags more than about 50 ms behind the engine and the final reply is identical. Turned off with reduced motion.
- **Notifications (`core-connection.js`, `engines-and-updates.js`):** the V-Agent update, the maintainer's notices and engine updates share one column at the top right, in that order, instead of the engine card following the message box to the middle of the screen. **Release notes** unfold inside the notification itself, rendered as Markdown and scrollable, and fold away again; engines without notes in the update fetch them when opened.
- **Repository:** `AGENTS.md` sets the rules for AI coding agents working on V-Agent (the built-in MCP servers are never edited, nothing is published without the maintainer). `CONTRIBUTING.md` now lists the 14 interface languages.

## 1.2.27

Interface scale, wider chat and larger text, a Terminal style, the engine's own automatic context checkpoints, and exact engine statistics.

- **Appearance (`startup.js`, `settings.js`, `main.rs`):** *Settings → Appearance* now opens with Interface scale (75–130 %, quick 80/90/100/115/125 % buttons, Ctrl + + / − / 0), chat width (up to 1800 px, 960 px by default) and text size (11–24 px, applied to messages, Markdown, code, reasoning and the interface). The desktop app scales its own webview, and the built-in browser panel follows the scale. A new Terminal interface style uses pure black, a monospace font and inline `>` prompts.
- **Active chat layout (`chat.js`, `14-style-presets.css`):** with a conversation open, the project and mode selector sits as a compact column against the message box, and both messages and box stay centered; messages fade out only in a thin band just above the box.
- **Context checkpoints (`load_settings.py`, `desktop_runtime.py`, `model_preferences.py`):** Auto is now a real setting (-1): Strata uses its own default (6 checkpoints) instead of a forced 1, llama.cpp keeps 8 in automatic mode, and the count can be changed in automatic mode for Strata too. Automatic settings saved by older versions move to Auto once; a number you pick afterwards is kept.
- **Statistics (`agent.py`, `model-controls.js`, `chat.js`):** reading and generation speeds come from Strata's own last timings, so the status bar, *Performance* and the message details show the same figures.
- **Fixes:** "Restart now" after changing the logo restarts the app again instead of only reloading the page.

## 1.2.26

Split models can be downloaded part by part, and an n-gram table you already have is reused instead of downloaded again.

- **Model browser (`model_hub.py`, `models.js`):** every part of a split model (any model, not only Qwen4) has its own switch, or a selector when there is a choice: the included part, its other published versions, a file already on this PC ("You have it"), or "Do not download". A part already in the download folder is not downloaded again; the same n-gram table found elsewhere on the PC, or one downloaded earlier for that model, is chosen by itself, and the size shows only what is left to download. A model downloaded part by part is added once every part is there.
- **Putting it together (`desktop_runtime.py`, `combined_models.py`):** a part taken from a file you have, or another version of a part, becomes a combined model named after those files, without copying anything; repeating the same download reuses that model instead of creating a copy. Free space is checked before a download starts. Parts in the folder of a single model (even the root of a drive) are searched only there, which made the combined-model window slow.

## 1.2.25

Mode and approval changes while a model loads, locked built-in MCP servers, and fixes found by testing every MCP for real.

- **Composer:** the agent mode (Chat, Light, Standard, Full) and the approval level (Always ask, Confirm changes, Automatic) can be changed while a model is loading; only a reply in progress still blocks them. The access label ("Sandbox · Ask") is now the last label hidden when the row is short of space, so it shows again in Spanish and other longer languages.
- **Locked built-in MCP servers (`core_lock.py`):** the agent's file, download and Hugging Face tools can read V-Agent's own MCP servers but cannot change them, and their `mcp.json` entries are restored as shipped on every start. `scripts/release.py --unlock-core` / `--lock-core` unlock them for a limited time with the release signing key. Custom MCP servers and plugins are not affected, and MCP settings still apply live.
- **MCP fixes:** `for %i` loops typed as at the prompt work in multi-line commands (Sandbox and Full PC); a Sandbox time limit is reported as a plain timeout; `web_visit` keeps the page title and gives short pages whole; restoring the version from before a file existed says the file was deleted.
- **Combined models:** a part at the root of a drive (`C:`) is found and linked correctly, a hand-picked file only scans its own folder, parts on different disks are joined with a symbolic link, and any save failure shows its real reason instead of "Failed to fetch".

## 1.2.24

End-to-end reliability across all bundled MCP servers, full adherence to *Settings → Tools*, and safer read/edit/diagnostic synergies.

- **File reading & documents (`pc_mcp.py`, `doc_extractor.py`, `buscador_mcp.py`):** fixed `fs_read` bounds and draft recovery slices, exempted structured read/edit/diagnostic tools from blind slicing, prevented double truncation markers, closed Excel workbooks reliably, preserved OpenDocument table columns without shifting empty cells, and normalized EPUB internal links.
- **Editing, copying & code diagnostics (`pc_mcp.py`, `diagnostics.py`, `scene_probe.js`):** rejected binary edits with a clear error, preserved mixed line endings and UTF-8 BOMs across `fs_edit`/`fs_copy`, allowed `fs_manage(action="stat", path=".")` on the workspace root, and routed single-file `code_check` calls with `run=False` directly to static verification instead of returning empty project checks.
- **Settings → Tools & synergies (`agent.py`, `serve/mcp.py`, `sandbox_exec.py`, `mcp_prompt.py`):** wired `pc.command_timeout` into console/diagnostic runs, passed `pc.max_result_chars` to the sandbox runner, treated `0` as unlimited instead of falsy across tools, and protected diagnostic, edit, and full-read tools from truncating their structured output.
- **Browser, web, desktop, admin & HF MCPs (`browser_mcp.py`, `computer_mcp.py`, `admin_mcp.py`, `hf_mcp.py`, `http_tools_mcp.py`, `busqueda_local.py`):** fixed `autobrowser` event sequence tracking and `[role=textbox]` fill handling, added 64-bit Windows `HWND` signatures and OCR/pipe timeouts, guarded `http_request` redirects and charset decoding, and fixed `-h`/`0`-timeout handling in `hf_cli`.

## 1.2.23

Combined models, a "Remove from list" button for any model, and the engine's own word on what it accepts.

- **Combined models (`agent/combined_models.py`):** put the main part of any model published in two parts together with the second part you choose (another n-gram table or the other half), under the name you choose. Parts are recognised by their GGUF header, never by their names; nothing is copied or renamed (hard links in a hidden folder), and llama.cpp, Strata and Strata Rust load the result as an ordinary split model. A "+ Combine" button sits next to the model selector, and the selected model's card shows its parts with a "Change parts" button.
- **Remove from list:** a button on the model card removes any model from the list in llama.cpp, Strata and Strata Rust without deleting its files; adding the file again brings it back.
- **Split models:** any part of a split model can be picked when adding it; a missing part is a warning, not a refusal. Hugging Face variants keep their published file names.
- **The engine decides:** V-Agent no longer refuses load options, KV formats, drafts or files by its own rules; when a load fails it shows what the engine wrote. DFlash2 draft folders and safetensors drafts are accepted.
- **Strata Rust 1.7.0:** releases with the new executable name are found again; dashed KV formats, more parallel slots and a larger request body are supported.
- **Interface:** floating windows open on screen in right-to-left languages, tools waiting for permission say so, and 3D scenes are checked by the page renderer.
- **Tool errors:** an error raised by V-Agent with its own reason is no longer reworded as a Windows file-access error.

## 1.2.22

Honest tool messages: every language gets a syntax check, and no tool output misleads the model.

- **Syntax checks for every language (`agent/syntax_fallback.py`):** files in languages with no compiler installed (Kotlin, C#, Go, TypeScript, Swift, Lua, Zig and more) get a generic tree-sitter read that points at likely mistakes, clearly marked as a hint and never as "verified". When the real compiler is installed (rustc, javac, zig, swiftc, glslangValidator...) it decides.
- **Edits are checked in every language (`fs_edit`):** an edit that breaks a file is refused in all the languages V-Agent can check, fixing one of several errors is no longer refused, and the reply says when the file still has errors it already had.
- **Clear errors in English for the model:** the visible browser, the shared console, Windows file errors, PowerShell and document reading now answer in English and say what went wrong (a folder that does not exist, a wrong file version id, a read past the end of a file, an unknown web host, an HTTP error, an invalid argument value).
- **Background jobs and commands:** a stopped job says "stopped" instead of "completed"; a command that hits its time limit no longer shows an invented exit code; the administrator helper stops the whole process tree at its time limit and keeps the partial output.
- **Documents (`doc_read`):** Excel formulas saved without a calculated value are shown instead of looking empty; page ranges outside the document are refused instead of reading page 1.
- **Long tasks:** archived steps keep their call/result shape so models no longer imitate them as text; a reply that fills with blank lines is asked to continue once before stopping; shortened old tool output keeps its ending.
- **Memory estimate:** the n-gram table inside a GGUF is no longer counted as VRAM.

## 1.2.21

"Install and restart" works again in every language.

- **Updates (`agent/app_updates.py`):** the window that installs an update is started from a file next to the installer. In 1.2.19 and 1.2.20 it was passed on the command line, which had grown past the length Windows allows, so the button did nothing. If you are on 1.2.19 or 1.2.20, close V-Agent and run this installer by hand once; later updates install by themselves again.
- **A failed installation says why:** if the update cannot start, Settings opens on the update section with the reason instead of nothing happening.

## 1.2.20

Web search options that work with every search engine, readable tool cards, recommended sampling per model family, and drafts found automatically next to a model.

- **Web search (`web_mcp/busqueda_local.py`):** Exa is the first search engine, with Yahoo, Yandex and others as fallbacks. The tool server is now called `search`; saved settings and `mcp.json` entries move over on their own.
- **Search options:** the content filter is off by default. When it is on, V-Agent filters the results itself, so it works with every search engine ("Moderate" removes explicit adult sites; "Strict" also removes nudity, erotic content and escorts). The age limit is applied to Exa's publication dates and only sent to fallbacks that honour it; a chosen region and language are a preference, sent first to the engines that apply them. The hint under the options says this.
- **Tool cards in the chat (`agent/ui/app/chat/chat.js`):** search results as a list with each site's icon, file lists with sizes, parameters as a short table, a raw/readable switch and a copy button.
- **Long replies:** streaming re-reads only the last paragraph and paces itself on slow frames; reply cards drop their blur while being written.
- **Recommended sampling per model family (`agent/model_preferences.py`):** Qwen, Gemma, DeepSeek, GLM, LFM2, Llama, Mistral and MiniMax start from their published values; your own saved values always win.
- **Drafts found automatically (`agent/draft_models.py`):** in llama.cpp, an `mtp-*.gguf` next to the model with the same architecture is used as its speculative draft (the most precise one when there are several), unless you turned the draft off.
- **Clearer wording:** "Tools" is translated everywhere, the market is "Marketplace & MCPs", the GPU is shown once in System and engines, sizes are in GB with your language's decimal separator, and the Internet button no longer names DuckDuckGo.
- **Fixes:** numbered lists split by a paragraph keep their numbering; the memory estimate counts a draft found next to the model only on llama.cpp, the engine that loads it; a truncated or damaged `.gguf` no longer breaks the model list; two missing translations added.

## 1.2.19

Split models from Hugging Face with a choice of n-gram table, a single model panel, drafts on every engine, and a usability review of the whole app.

- **Split (sharded) models (`agent/model_hub.py`, `agent/ui/app/models/models.js`):** for any repository, V-Agent reads only the first MiB of each loose file to find which part of which split model it is, and offers the other versions of a part in a selector (for example Qwen4's n-gram table in IQ4_NL, Q5_1, Q8_0 or BF16). The chosen version is saved under the part's own name, so every engine loads it as usual. A per-layer n-gram table no longer counts towards the GPU memory needed.
- **Models window:** a "Recommended" badge on the most complete file that runs well on this computer; draft (MTP) and vision files come after the models with their own badges, and a line explains that only one file is needed.
- **One model panel (`agent/ui/app/models/model-panel.js`):** no tabs. The speculative draft and vision sit right under the context; everything about the engine's load (slots, batches, context checkpoints, GPU layers, CPU experts, VRAM margin) and the Strata template are in the engine's own options window. Sampling starts folded.
- **Drafts on every engine (`agent/draft_settings.py`, `agent/draft_models.py`, `agent/maya_engine.py`):** Strata accepts plain DFlash drafts, Strata Rust receives a draft file when it supports one, and Project Maya gets a draft file for Qwen (MTP) and GLM (DFlash).
- **VRAM (`agent/vram_policy.py`):** Strata's reserve goes back to the engine's minimum a few seconds after a reply and when a model loads, so the expert cache keeps the memory; a reserve raised by hand stays while that model is loaded.
- **Engine options (`agent/engine_options.py`):** more options are discovered from each engine's own help (options written without brackets, several flags on one line, up to 96), and an option whose help says not to enable it is never offered.
- **Update window (`agent/app_updates.py`):** it looks like a panel of the app, with rounded corners, the theme's font and its own progress bar, and it no longer freezes while it waits.
- **Clearer wording:** "Whole computer" is the only name for full access (the console and tools no longer send you to a hidden setting); the Spanish interface says "Expulsar modelo" instead of "Descargar modelo", which read like downloading; "draft" is translated everywhere in Spanish.
- **Fixes:** the GPU power in Performance comes from the energy counter, since idle laptop GPUs report nonsense (590 W) for the instant reading; a failed folder picker no longer says it could not add a model; deleting a prompt template asks first; the public catalog count is no longer shown under your own MCPs; engines without a published build say "Not available yet"; the thinking button keeps an icon in a narrow composer.
- **Tutorial:** six essential steps, with the rest available through "See more".

## 1.2.18

A signed notice channel, a themed update window, a writable chat while a model loads, and fixes from a manual review.

- **Notices from the maintainer (`agent/notifications.py`, `agent/ui/app/core/core-connection.js`, `scripts/release.py`):** V-Agent reads a signed notice file from the `notifications` release of the official repository (Ed25519, the same key that signs the updates) and shows what applies to the installed version as cards, in the chosen language, with an optional link and a dismissal that is remembered. Publishing one is `python scripts/release.py --notices notices.json --upload`.
- **Update window (`agent/app_updates.py`, `agent/desktop_runtime.py`):** the window shown while an update installs now uses the chosen language and theme, and reads right to left for Arabic; its texts and colours no longer depend on the environment reaching the helper.
- **Chat while a model loads (`agent/ui/app/chat/composer.js`):** the composer stays writable and the chat stays usable while a model loads on any engine; sending waits for it and says why.
- **Settings window (`agent/ui/styles/panels/01-inspector-and-settings.css`):** it no longer flickers when it opens: a CSS fade and the window's own fade ran at the same time, and the window went see-through for a moment.
- **Strata cache with hybrid models (`serve/server.py`, `tools/strata_tokenizer.py`):** after a long reply, the next round reuses the reply's own tokens instead of reading the whole reply again (Qwen4 in Strata).
- **Thinking between tool rounds (`agent/ui/app/chat/chat.js`, `agent/ui/app/chat/composer.js`, `agent/local_store.py`):** the reasoning that comes after a tool call shows as its own block below those tools, live and after reloading a chat.
- **Review fixes (`agent/context_limits.py`, `agent/desktop_runtime.py`, `serve/server.py`):** a saved context larger than the model's own maximum is lowered instead of reaching the engine; a truncated GGUF no longer takes the whole model list down; and the forced end of a thinking block follows the template of the model that is loaded now, not of the one loaded before.

## 1.2.17

Qwen4 engine choices, a clearer tool timeline, automatic update checks and better code diagnostics.

- **Qwen4 n-gram table (`agent/engine_options.py`, `agent/engram.py`):** with llama.cpp you can choose in the advanced engine options whether Qwen4's n-gram table stays on the SSD or is loaded into RAM. Strata explains how it handles the table and offers its BasinKV and cold-weight options.
- **Advanced engine options:** ordered from most to least important, so the common settings come first.
- **Tool timeline (`agent/ui/app/chat/chat.js`, `agent/ui/app/chat/composer.js`, `agent/agent.py`):** replies show short progress updates between groups of tool calls, in the order they happened, both live and after reloading a chat.
- **Tool approval:** the "Authorize tool" dialog is redesigned and takes keyboard focus; Esc denies.
- **Updates (`agent/desktop_runtime.py`, `agent/engine_updates.py`):** V-Agent looks for engine, app and component updates when it opens and every 30 minutes afterwards.
- **Draft banner:** the "Recover draft" banner is no longer shown when the agent already saved the file itself in a later step or reply.
- **Code checks (`agent/verify.py`, `agent/render_check.py`):** Python, JSON, JavaScript and page script errors give the line and column and show the faulty line with a caret; script errors in a page use the page's line numbers.
- **Interface:** the settings window no longer flickers when it opens, and the model dot turns green when a model is loaded with on-demand weight reading.

## 1.2.16

Reasoning levels and context limits taken from each model, on every engine.

- **Reasoning (`agent/thinking_policy.py`, `serve/frontend.py`, `agent/ui/app/agent/agent-controls.js`):**
  - The reasoning menu shows the level names the model's own template uses (Qwen4: off, low, high, xhigh), read from any template without a list of known names, so new models need no update. Names a template treats alike count as one level, and the template's own default is used.
  - Project Maya and API models show their levels by their own names too.
  - The menu is as wide as its level names, with compact rows.
- **Context (`agent/context_limits.py`, `agent/ui/app/models/model-controls.js`):**
  - Every model carries its own maximum context: its GGUF's `context_length`, or what the provider reports. The context slider reaches that maximum and the panel states it.
  - Loading and saving a context are checked against the model's maximum instead of a fixed 262,144 tokens, which remains the limit for models that do not state one.

## 1.2.15

Reasoning control for Qwen4 models.

- **Reasoning (`agent/thinking_policy.py`):** the reasoning level can be chosen again for models whose chat template uses the `{% generation %}` tag, such as Qwen4-35B-A3B. The template failed to parse, so the reasoning button was disabled; it now offers None, Low, High and Max.

## 1.2.14

Fixes for models downloaded from Hugging Face.

- **Models (`agent/agent.py`, `agent/desktop_runtime.py`, `agent/ui/app/models/models.js`):**
  - Starting the engine with a model just downloaded or added from a list works: its tokenizer is prepared first, instead of the engine refusing to start.
  - A downloaded model is added for every local engine (Strata, llama.cpp, Strata Rust), whichever is active, so it is ready as soon as an engine supports its architecture.
  - Finished downloads reach the model selector even when the Models window was closed.

## 1.2.13

Qwen4-35B-A3B support, plus the fixes of a manual review of the interface and the update channel.

- **Qwen4 models (`agent/engram.py`, `agent/engine_manager.py`, `agent/memory_estimate.py`, `agent/thinking_policy.py`, `serve/frontend.py`, `serve/server.py`, `agent/engine_options.py`):**
  - Quants shipped as two files keep their n-gram table off the GPU and read it from disk on demand; memory is estimated for split models instead of being refused, and a missing part is reported.
  - The model's own reasoning efforts (xhigh, high, low, off) are offered on every engine, and "no thinking" is sent in the only way this template accepts.
  - The architecture is known for import, vision and engine options, with new options for the expert cache on the GPU and for an alternative n-gram table.
- **Interface (`agent/ui/`):**
  - Load tab: each section follows its own contents on every engine; the engine options button reports its state and the number of changed options in both places.
  - Composer: one row even with a button dragged to the right; the tools button keeps its name when its word is hidden; the temporary chat follows a language change.
  - Updates: the download button no longer blinks during a check; "Actualización" is translated in every language; the tools budget tooltip is translated.
- **Updates (`agent/desktop_runtime.py`):** both kinds of update are checked on every pass, so the interface keeps its slow polling while a new version waits.

## 1.2.12

Comprehensive manual code audit and reliability release across engines, tools, security, desktop shell, and UI.

- **Strata engine & local models (`serve/frontend.py`, `serve/server.py`, `agent/model_import.py`, `agent/external_models.py`):**
  - Quickly imported models can now be loaded cleanly in Strata without missing tokenizer errors, and newly imported Strata configs drop the fixed `--stage-mib 1024` flag so more experts stay cached in VRAM.
  - Preserved parsed tool arguments when a model stops right after `</function>` without `</tool_call>`, prevented non-`</think>` dialects (Gemma, Harmony, Inkling 2) from closing reasoning on literal `</think>` text, and handled `</tool_call>` inside JSON tool strings without drafts enabled.
  - `Vision.load` now supports standard Windows `file:///C:/...` and `file://localhost/C:/...` URIs while keeping network paths blocked; `/v1/messages` ignores `tool_draft` events and validates requests before loading the model.
  - Hugging Face cache scanning now discovers GGUF files inside nested quantization subfolders.
- **PC, web, browser, and computer-use tools (`agent/pc_mcp.py`, `agent/stdio_worker.py`, `agent/computer_mcp.py`, `agent/browser_mcp.py`, `web_mcp/buscador_mcp.py`, `web_mcp/http_tools_mcp.py`, `agent/doc_extractor.py`, `agent/sandbox_exec.py`, `agent/verify.py`):**
  - Cancelling or timing out a PC tool call no longer terminates background servers started by the model.
  - `fs_search` skips heavy directories (`node_modules`, `.git`, `.venv`, etc.) and caps scan time; deletions save file history; `fs_read` and `doc_read` reject raw files over 64 MB; `fs_copy` preserves line endings, BOM, and avoids joining lines without a trailing newline; model-facing tool arguments are standardized in English with legacy aliases still accepted.
  - Computer use is now DPI-aware so clicks land accurately on scaled displays, OCR reports per-line `[x, y]` coordinates, and both computer-use and autonomous-browser screenshots use unique names capped to the latest 40.
  - Web and HTTP tools respect UTF-8 when servers omit `charset=`, resolve links after redirects, and remove stale third-party leftovers; sandboxed command output uses OEM/UTF-8 decoding; `node --check` runs without flashing a console window.
- **Security, permissions, and remote APIs (`agent/engine_manager.py`, `agent/tool_approvals.py`, `agent/access_policy.py`, `agent/remote_protocols.py`, `agent/components.py`):**
  - Extra headers for API connections are now encrypted at rest with Windows DPAPI (with automatic migration from `engines.json`).
  - Hardened sensitive-file approval checks across all path aliases and key/certificate/DPAPI patterns, and fixed an edge case with empty arguments in Light mode.
  - Claude API payloads tolerate empty tool IDs or non-object tool arguments in prior history; local engines closing mid-reply report a clear message; compaction summaries omit reasoning text; minor component updates show friendly network error messages and skip incomplete uploads.
- **Desktop shell and interface (`desktop/src-tauri/src/main.rs`, `agent/ui/`):**
  - The desktop shell now reads up to 4 MB of core state (fixing duplicate core launches with large API model catalogs) and awaits `browser_tab_dom` asynchronously without blocking runtime threads.
  - Liquid Glass removes live blur on large windows (eliminating hybrid-GPU flicker), improves readability of confirmation dialogs and permission prompts, and includes the menu flicker fixes from 1.2.11 C1.
  - Sending without a loaded model shows guidance, waiting tools display *Waiting for permission*, deleted chats are cleaned from Back/Forward history, update polling is quieter, and overlapping model scans or closed tour polls are guarded cleanly.

## 1.2.11 C1

- **Menus (`agent/ui/app/agent/agent-controls.js`, `agent/ui/app/chat/composer-menu.js`, `agent/ui/standalone/motion.js`, `agent/ui/styles/panels/14-style-presets.css`):** Popover menus no longer flicker when they open in Liquid Glass: they are positioned before the opening animation, and `backdrop-filter` no longer gets a temporary `will-change`. Animations keep the duration set in the appearance settings.

## 1.2.11

A rebuilt manager for custom MCP servers and local plugins, a faster console, and a more polished chat area.

- **Custom MCP servers (`agent/extensions.py`, `agent/desktop_runtime.py`, `agent/ui/app/agent/market.js`, `agent/ui/app/agent/tools.js`):** A guided form and a JSON tab to add, edit, rename, reconnect and remove stdio and Streamable HTTP servers. Each server shows a live status, its tool count and the error when it fails to start. The status refreshes quickly after a server is turned on or off, and the public catalog hides servers that cannot run in V-Agent.
- **Local plugins (`agent/plugins.py`, `agent/ui/app/agent/plugins.js`):** A guided creator and editor with a JSON tab, an expandable preview of the instructions, and one-click reload from the plugin folder. The plugin on/off checkbox works again. The sidebar counts active plugins and custom MCP servers, and plugin commands appear in the **Ctrl+K** command palette.
- **Faster console (`agent/local_console.py`):** PowerShell and CMD start ahead of time when the Console opens or the shell changes. Quick commands (such as `echo`, `dir` or `git status`) answer in a single round trip, and running commands are checked every 80 ms.
- **Chat and Markdown (`agent/ui/app/chat/chat.js`, `agent/ui/app/chat/composer.js`, `agent/ui/app/chat/markdown.js`, `agent/ui/styles/panels/04-conversation-and-sidebar.css`):**
  - No more empty gaps or duplicate placeholders while a reply streams. Each turn's parts always appear in the same order, tool activity is summarized more clearly, and a live *Thinking…* state is shown.
  - Markdown supports h1–h6 headings, strikethrough, horizontal rules and task lists. Multi-line quotes are grouped, wide tables scroll sideways, and runs of blank lines are collapsed.
  - Code blocks can be folded and show their line count, copy buttons confirm the copy, attached images show as thumbnails, and a scroll-to-bottom button appears when you scroll up.
- **Animations (`agent/ui/app/core/windows.js`, `agent/ui/app/core/polish.js`, `agent/ui/standalone/motion.js`):** Smoother tiling of floating windows and animated command palette sheets. In Liquid Glass, the composer's blur pauses while a reply streams.
- **Translations (`agent/ui/locales.json`):** All 13 translated interface languages are updated with the new texts.

## 1.2.1

Engine updates no longer leave V-Agent pointing at a missing engine.

- **Strata (`agent/desktop_runtime.py`, `agent/runtime_paths.py`):** The saved model settings (`strata-*.json`) follow the newly installed engine right after an install, rollback, uninstall or engine change, before old versions are removed. They are also checked on **Start engine** and at startup. Older settings without the V-Agent marker, or with a vision executable that no longer exists, are repaired.
- **All prebuilt engines: Strata, llama.cpp and Strata Rust (`agent/engine_updates.py`):** An idle engine is stopped before its update is installed. Update checks notice when the active executable was deleted, so the engine can be reinstalled. Rolling back to a version whose files are missing is refused.
- **Project Maya (`agent/maya_engine.py`):** Updating to a new tag works on shallow clones (`--depth 1 --branch`), and versions like `1.2` and `1.2.0` are compared correctly.
- **Buttons:** Includes the button fixes from 1.2.0 C1 and C2.

## 1.2.0 C2

- **Buttons (`agent/ui/styles/panels/14-style-presets.css`):** Ordinary, primary, disabled and accent buttons are clearly visible in every interface style, with better borders and contrast.

## 1.2.0 C1

- **Buttons (`agent/ui/styles/panels/14-style-presets.css`):** *Load*, *Save context*, *Import* and *Update* keep their accent color and contrast in every interface style, including with the soft-tint and outline button styles.

## 1.2.0

Built-in MTP speculative decoding across all supported engines, dedicated auto-sizing floating side windows, Liquid Glass interface style, unified concentric dropdown menus, fluid composer button reordering, and reliable live update notifications.

- **Built-in MTP speculative decoding (`agent/draft_models.py`, `agent/draft_settings.py`, `agent/engine_manager.py`, `agent/desktop_runtime.py`, `agent/ui/app/models/load-settings.js`, `tests/test_draft_models.py`):**
  - Models whose GGUF already ships MTP / NextN layers now automatically enable built-in speculative decoding (`--spec-type draft-mtp` in `llama.cpp`, `--mtp <N>` in `Strata Rust`, integrated MTP in `Strata`) with zero extra memory.
  - Turning the draft off explicitly (`enabled: false`) is remembered and respected; pointing the draft path at the main model itself is treated as the built-in MTP head rather than loading weights twice; added a **Remove** button to clear a selected external draft file.
- **Floating side windows with automatic content sizing (`agent/ui/v-agent.html`, `agent/ui/app/core/windows.js`, `agent/ui/app/models/load-settings.js`, `agent/ui/app/models/engine-controls.js`, `agent/ui/app/models/models.js`, `agent/ui/app/settings/settings-hub.js`, `agent/app_preferences.py`):**
  - **Advanced settings** (for all 4 local engines, including Project Maya's family settings and `MAYA_*` env vars), **Engine and connection**, and **Import and export** now open in dedicated side-by-side floating windows that size themselves to their content automatically.
- **Liquid Glass style & unified UI polish (`agent/ui/app/settings/palette.js`, `agent/ui/styles/panels/14-style-presets.css`, `agent/ui/v-agent.html`):**
  - Replaced the duplicate Glass mode with **Liquid Glass** (maximum transparency, clean specular rim, fast compositor-safe blur with zero startup delay or tile artifacts).
  - Styled all `<select>` dropdowns across the entire app using customizable `base-select` + `::picker(select)` with mathematically concentric corners across every dropdown, popover, segmented tab bar, list item, and modal dialog.
- **Intuitive composer button reordering & onboarding tour (`agent/ui/app/settings/settings.js`, `agent/ui/app/core/startup.js`, `agent/ui/app/agent/agent-controls.js`, `agent/ui/app/core/tour.js`, `agent/ui/styles/base/02-workspace.css`):**
  - Included **Web Search** (`#searchToggle`) in the reorderable composer buttons, added a full-size glowing drop placeholder with live FLIP shifting as you drag across left/right sides or wrapped rows, and added a dedicated step in the initial onboarding tour (translated across all 14 languages).
- **Reliable app update downloads & live notifications (`agent/app_updates.py`, `agent/desktop_runtime.py`, `agent/ui/app/core/core-connection.js`, `agent/ui/app/core/tour.js`):**
  - Fixed a startup race condition on download start (`AppUpdates.start_download()`), woke the floating notification poller immediately at 800 ms intervals while downloading, showed live MB progress, and synchronized download state between Settings → General and the floating update notice.

## 1.1.18

Live context tracking across all four engines, Models window defaulting to All, and comprehensive stability and reliability fixes across the runtime, engines, MCP servers, UI, and desktop shell.

- **Live context meter during tool execution (`agent/engine_manager.py`, `agent/ui/app/models/model-controls.js`, `agent/ui/app/chat/composer.js`):** The chat context indicator now updates live in real time even while tools are running across all 4 engines (llama.cpp, Strata, Strata Rust, Project Maya) and APIs, using only real token usage reported by the engines.
- **Models window default filter (`agent/ui/app/models/models.js`, `agent/model_hub.py`, `agent/desktop_runtime.py`):** The Models browser now defaults to **All** (`Todos`) instead of Text-only.
- **Engine options, UI styles, and settings reliability (`agent/ui/app/settings/client-preferences.js`, `agent/ui/app/models/models.js`):** Unified engine options across all engines starting at Auto, applied Glass/Soft/Art Deco appearance presets, prevented stale async responses from overwriting the selected model card, and ensured closing Settings without applying properly resets pending Strata, Strata Rust, and Maya edits.
- **Core runtime, engines, and storage hardening (`agent/agent.py`, `agent/desktop_runtime.py`, `agent/local_store.py`, `agent/engine_manager.py`, `agent/engine_options.py`, `agent/vram_policy.py`, `agent/maya_engine.py`, `agent/templates.py`, `agent/remote_protocols.py`, `agent/model_hub.py`, `agent/model_import.py`, `agent/external_models.py`, `agent/engine_updates.py`, `agent/components.py`, `agent/runtime_paths.py`):** Atomic writes for `hub.json`, `active.json`, and VRAM configs; safer `.part` download resumption (including HTTP 416 handling); finite-number validation for engine options; non-blocking journal shutdown; request body size guards; and safer process termination fallbacks.
- **MCP servers, sandbox, and desktop shell (`agent/admin_mcp.py`, `agent/pc_mcp.py`, `agent/computer_mcp.py`, `agent/browser_mcp.py`, `agent/hf_mcp.py`, `agent/sandbox_exec.py`, `agent/local_console.py`, `agent/render_check.py`, `agent/doc_extractor.py`, `desktop/src-tauri/src/main.rs`):** Serialized admin named-pipe requests with matching command timeouts, UTF-16 surrogate pair support and guaranteed key-release in desktop typing, thread-safe CDP state in autonomous browser, stripped internal access keys from subprocess environments, single-JSON argument passing in `browser_tab_dom`, finite bounds validation for new browser tabs, and guaranteed child process cleanup on exit.

## 1.1.17

Faster web search and MCP tools, plus full support for DSpark / DFlash speculative draft models and companion files.

- **Faster web search and page reading (`web_mcp/busqueda_local.py`, `web_mcp/buscador_mcp.py`):** Web search now queries fast backends in parallel and returns as soon as the first valid engine responds, puts blocked or failing engines on a short cooldown, caches repeated queries for 90 seconds, and uses multi-threaded fallback when needed. `web_visit` reuses persistent HTTP/TLS connections.
- **Lower latency across MCP servers (`agent/browser_mcp.py`, `web_mcp/http_tools_mcp.py`, `agent/computer_mcp.py`, `agent/hf_mcp.py`):**
  - The autonomous browser caches its User-Agent on disk so it launches once instead of twice on cold start, uses tighter navigation polling, and returns promptly after in-page clicks that do not navigate.
  - HTTP tools reuse pooled keep-alive connections (clearing cookies between calls) and cache public DNS checks briefly.
  - Desktop OCR keeps a reusable background Windows OCR worker instead of starting a new PowerShell process per screenshot; keyboard typing sends characters in batches and window focus returns as soon as the target window is active.
  - Hugging Face tools reuse the API client and remember recently rejected tokens so public queries go straight to anonymous mode instead of running the CLI twice.
- **DSpark / DFlash draft models and companion files (`agent/draft_settings.py`, `agent/draft_models.py`, `agent/gguf_catalog.py`, `agent/model_mover.py`, `agent/external_models.py`, `agent/model_hub.py`, `agent/vision_settings.py`):** DSpark and DFlash draft GGUF files (such as `dspark-Inkling-2-Mini`) are now validated and auto-detected as compatible speculative draft models, classified accurately as `draft-dspark`, moved alongside their main model, downloaded as auxiliary files, and hidden from the standalone chat model list. Multimodal vision projector detection now also covers Inkling 2 and Clover MoE architectures.

## 1.1.16

A tidier installation, much faster model imports, an installer in 14 languages and several fixes.

- **Organized program folder (`scripts/core.spec`, `desktop/src-tauri/`):** The core is now `core\v-agent-core.exe` with its runtime in `core\lib\`; Python's compiled modules and their libraries live in `lib\python3.13\lib-dynload\`, and the Windows runtime copies that Windows 10/11 already have are no longer shipped. Updating from 1.1.15 or earlier removes the old layout (`strata-core.exe`, `_internal`) and, on the first start, updates any saved setting that named it. Chats, settings, engines and models are kept.
- **Uninstaller (`desktop/src-tauri/windows/hooks.nsh`):** Stops V-Agent's background processes before deleting, so no locked file is left behind, and removes the core folder whole.
- **Installer:** Its language selector offers all 14 interface languages, and new installs go to `%LOCALAPPDATA%\Programs\V-Agent` by default. Existing installs keep their folder.
- **Models on this PC (`agent/external_models.py`, `agent/model_import.py`, `agent/ui/app/models/models.js`):** Importing a list of models is now quick: a model appears right away, and Strata prepares its tokenizer the first time it is loaded. Each model is shown in its real folder, so files reached through a link in LM Studio's folder are no longer labelled as LM Studio; the Hugging Face cache is its own source, and **Add folder…** searches any folder of yours. *Import and export* now sits right under the model selector.
- **Fixed: "Invalid server response (501)" after switching modes (`agent/agent.py`):** A request whose body a handler did not read broke the next request on the same connection; the server now discards whatever was left unread.
- **Engine card:** It follows the *This PC* / *APIs* tab and says when the chosen engine is not applied yet.
- **Fixed: temporary chats (`agent/ui/app/chat/`, `agent/local_store.py`):** They failed at the first message ("Invalid conversation identifier"). A temporary chat now keeps one working folder while it is open, is never written to the history, and its folder is removed when you leave it; **Save chat** keeps its files.
- **Security:** The agent's own browser can no longer open V-Agent's interface (from there it could have changed access or settings in your place), and Hugging Face downloads can no longer be written outside the working folder.
- **Fixed: moving models (`agent/model_mover.py`):** A different file with the same name and size in the destination no longer causes the original to be deleted; Hugging Face cache entries move the file itself.
- **Disk use:** File versions are kept up to 100 per file, and the per-reply run records (a full copy of the conversation each time) are removed a day after they are saved in the chat.
- **Fixed:** engine detection on Windows in languages other than English; saved engine options for Strata models; removing an engine option no longer drops the next one; core notices in replies follow the interface language.
- **Tutorial:** New steps for temporary chats, web search and keyboard shortcuts, and updated texts for agent modes, engines and settings. Strata Rust is no longer described as limited to Qwen3.5/3.6.
- **Interface sources (`agent/ui/`):** Reorganized by area (core, chat, models, settings, agent) with the stylesheets as numbered layers; the built interface is unchanged.
- **Repository:** English README with a clear download button; old test reports, internal notes and unused images removed.

## 1.1.15

Lighter tool prompts, a faster first reply, a Chat mode and a mode selector that draws right away.

- **Lighter tool block in every mode (`agent/mcp_prompt.py`, `agent/agent.py`):** The tools sent to the model drop only repeated and empty schema text: the path sentence every file tool repeated (said once now), generated titles, null defaults and nullable twins, default-only keywords and empty lists. Every instruction and constraint stays. Measured with Inkling 2: 4171 → 3583 prompt tokens in Sandbox, 4416 → 4080 with full-PC access. An optional argument a model still sends as null is treated as left out.
- **Faster first reply on Strata (`agent/desktop_runtime.py`):** Models loaded with Strata turn on `warm_start`: after loading, the engine reads in the background the system prompt and tools the last conversation started with, so the first message reads only itself. A message sent before that finishes stops it, and what was read is kept.
- **Chat mode (`agent/agent_profiles.py`, `agent/tool_approvals.py`, `agent/ui/app/shell.js`):** A new first mode, **Chat**: conversation with optional web search and page reading (the globe button) and nothing else. The working folder, access and approvals, and the tools panel are locked while it is on; the globe button is the permission for its searches. A project's AGENTS.md, attachment working copies and file-based archiving are left out in this mode.
- **Mode selector (`agent/ui/app/shell.js`):** The highlight of the chosen mode is drawn from the first frame instead of only after another window opened.

## 1.1.14

Engine options and KV formats read from the installed engines, and more tool-call formats.

- **KV cache formats from the engine itself (`agent/kv_settings.py`, `agent/desktop_runtime.py`, `agent/engine_manager.py`, `agent/memory_estimate.py`):** llama.cpp, Strata Rust and PolyStrata list the KV formats their own `--help` offers, so formats added by an engine update appear without a V-Agent update. A saved format the engine does not have is mapped to the closest one it does instead of failing to load. Project Maya accepts only the formats of each model family. Quantized KV caches in llama.cpp turn Flash Attention on when it was left at its default.
- **New engine options (`agent/engine_options.py`, `agent/ui/app/load-settings.js`):** Flags a newer engine adds appear under *Other engine options*. Flags that touch files, network access, authentication, sampling, reasoning parsing or model downloads, and commands that print and exit, are never offered there. Strata options specific to one architecture (Inkling 2, Qwen MoE) only show for models of that architecture. Each new flag gets the right control: on/off, a list of the values the engine names, or a number with its range; values the engine does not accept are not passed.
- **Tool-call formats (`serve/frontend.py`, `serve/server.py`, `agent/templates.py`, `agent/tool_contract.py`, `agent/agent.py`):** Inkling 2, Mistral / Devstral, Llama 3 / 4, Kimi K2, MiniMax and GPT-OSS (Harmony) calls are read while they stream, and JSON calls accept `args` as well as `arguments` and `parameters`. When a model writes a malformed call, the correction example uses its own template's syntax. If llama.cpp or an API leaves one of these calls as plain text, V-Agent still reads and runs it; calls shown inside code blocks or quotes, and calls to tools that do not exist, are never run.
- **Project Maya (`agent/maya_engine.py`, `agent/engine_manager.py`, `agent/desktop_runtime.py`, `agent/ui/app/load-settings.js`):** Maya models now have *Other engine options* too, read from the binary each model runs; they are passed in the temporary run copy, so the model's own config file is never changed. A model family a newer Maya brings is no longer shown with the GLM panel: it gets the settings every family shares, and the rest through its binary's options.
- **Updates (`agent/app_updates.py`, `agent/engine_updates.py`, `agent/ui/app/core-connection.js`, `agent/ui/app/tour.js`, `agent/ui/app/shell.js`):** A V-Agent release now stands out over engine updates: the notice has an accent frame, a progress bar, the reason a download failed with a retry button, and *Install and restart* once the installer is verified. While an update waits, the Settings button and its General or System tab say so in words, even after *Later*. GitHub and network failures are explained instead of showing raw HTTP errors, every update message is translated, a failed engine check keeps the versions it already knew, and a release whose files are still being uploaded no longer hides the newest complete one.
- **Inkling 2 (`agent/model_import.py`):** Imported Inkling 2 models start with a Q8_0 KV cache.

## 1.1.13

Nine new interface languages (issue #3), new flat minimalist logos for dark and light modes, redesigned loading screen, and logo restart prompt.

- **New languages (`agent/ui/locales.json`, `agent/ui/standalone/i18n.js`, `agent/ui/app/shell.js`, `agent/app_preferences.py`):** Japanese, Simplified Chinese, Korean, Hindi, Indonesian, Vietnamese, Thai, Turkish and Arabic, selectable in Settings → General. Every interface phrase is translated. Instructions sent to the model, MCP tool descriptions and other model-facing text stay in English.
- **Arabic right-to-left layout (`agent/ui/styles/base.css`, `agent/ui/styles/panels.css`):** Arabic switches the page to right-to-left. Side-specific spacing, positions, borders and alignment now use logical CSS properties, so the layout mirrors in Arabic and stays exactly the same in the other languages.
- **Installer and updater (`agent/runtime_paths.py`, `agent/app_updates.py`):** The first launch picks the new languages from the Windows installer language, and the update window is translated as well.
- **Minimalist flat logos and matching themes (`agent/ui/app/palette.js`, `agent/assets/branding/`, `desktop/src-tauri/icons/`, `desktop/src-tauri/src/main.rs`):** Replaced the brand artwork with 15 flat minimalist logos (7 dark-background and 8 light-background variants), each paired with matching theme colors. Settings → Appearance shows only the logos for the selected Dark/Light mode and hides the AMOLED Black toggle in Light mode, while the Application Icon dropdown offers both groups.
- **Redesigned startup loading screen (`agent/ui/v-agent.html`, `agent/ui/styles/base.css`):** Displays the selected minimalist logo with a subtle ambient glow, accent ring, crisp V-AGENT wordmark, and smooth progress indicator adapted to both dark and light modes.
- **Restart prompt for logo changes (`agent/ui/app/palette.js`, `desktop/src-tauri/src/main.rs`):** Changing the logo or application icon prompts to restart now or later, explaining that the overall appearance updates immediately while system logos and the loading screen apply on restart.

## 1.1.12

Fix and polish release: direct file operations on chat attachments, MCP file-tool hardening, on-demand app updates, complete conversation workspace cleanup on delete, and model download/unload translations.

- **Working copies for chat attachments (`agent/agent.py`):** Files attached to a chat message are now staged automatically in the conversation workspace (or under `attachments/` when inside a project or when a file with the same name already exists) and reported to the model via the user turn note, so `pc__fs_copy`, `pc__fs_manage`, and `pc__fs_edit` can operate on attached files directly without rewriting them from scratch.
- **MCP tool hardening (`agent/pc_mcp.py`, `agent/access_policy.py`, `web_mcp/buscador_mcp.py`, `serve/mcp.py`, `agent/ui/app/chat.js`):**
  - Fixed a bug in `fs_manage` where copying or moving a file into an existing directory with `overwrite=true` could remove the destination directory instead of placing the file inside it; temporary staging files are cleaned up on failure and `stat` reports missing paths cleanly.
  - Hardened `fs_copy`: supports English parameter aliases (`source`/`destination`, etc.) across both the access policy and tool handler, resolves directory targets to `destination/<filename>`, closes handles properly, reports binary files clearly, and lists matching or available workspace files when a source path is missing.
  - Added localized tool labels for `fs_manage`, `fs_search`, `http_request`, `download`, `browser`, `console`, and job tools, plus safe guards in web search and MCP config loading.
- **On-demand app updates (`agent/desktop_runtime.py`, `agent/ui/app/core-connection.js`, `agent/ui/app/tour.js`):** Checking for a new V-Agent release no longer starts downloading the installer automatically in the background. The update notice now lets you download the update when ready or dismiss it with **Later** / close (remembered per version).
- **Conversation workspace cleanup on delete (`agent/access_policy.py`, `agent/projects.py`, `agent/agent.py`, `agent/ui/app/conversations.js`):** Deleting a conversation now also removes its isolated sandbox folder (`workspaces/conversations/<id>`) and all files created inside it, while unassigning any linked external project without ever touching the external project folder.
- **Model download and unload translations (`agent/ui/app/models.js`, `agent/ui/app/model-controls.js`, `agent/ui/app/engine-controls.js`, `agent/ui/standalone/i18n.js`, `agent/ui/locales.json`):** Translated model download, unload, and nested error notifications across all five languages, and fixed the app update download button label so it translates to *Download* instead of *Unload* in non-Spanish locales.

## 1.1.11

Fix release: Strata models can be chosen again after a Strata engine update, and Strata Rust replies no longer start with the model's reasoning.

- **Strata model configs follow the engine update (`agent/desktop_runtime.py`):** An engine update installs Strata into a new folder and removes the old one. The model configs were pointed at the new executable only when a model loaded, but the model list marked every config whose executable was missing as unavailable, so after an update no model could be chosen and none could load. The configs V-Agent manages are now pointed at the executable in use before the list is built (`sync_managed_configs`); configs that use your own executable are left alone.
- **Strata Rust reasoning (`agent/think_split.py`, `agent/engine_manager.py`):** Strata Rust streams a thinking model's reasoning inside the reply text, ending at `</think>`, so replies began with "The user wants me to…" and the next turn sent that text back as the answer. The core now splits the stream at the think marks into reasoning and reply, as llama.cpp does: it reads from the model's chat template whether its turn starts inside a think block, and also handles models that write `<think>` themselves.
- **Memory warning always visible:** The model window wrote some memory warnings only inside the folded memory breakdown. They now always appear under the context control.
- **Favorite star in the model list:** 32 px target (was 22 px), centred on the row.
- **Review of the 1.1.9–1.1.10 history changes:**
  - Tool calls recovered from the model's text get a unique id instead of `call_0` on every round. The rounds are now sent back verbatim, and Anthropic refuses a repeated `tool_use` id, so a conversation made with a local model and continued with Claude would fail; conversations saved by 1.1.10 are fixed at send time (repeated ids get a suffix, and their results follow).
  - Conversations kept by the core for API clients (`/api/v1/turn`) also store the note added to the user message, so they reuse the engine's cache like the interface's.
  - A turn that reaches the round limit keeps what the engine generated last, like other endings.
  - The Strata Rust reasoning split steps aside when the engine sends the reasoning in its own field, so a future engine update cannot turn the whole reply into reasoning.

## 1.1.10

Fix release: after a turn with tools, the next message no longer makes a local engine read the previous turn again (issue #2, continued).

- **The history goes back exactly as the engine read it (`agent/agent.py`, `ui/app/composer.js`, `agent/conversation_codec.py`):** The interface rebuilt earlier turns from the tool trace: the text and reasoning of each tool round were dropped (all the reasoning ended up on the final message), call ids were replaced, and the date and recovery notes the core adds to the user message were missing. Any of these changed the history at the start of the previous turn, so a local engine read that whole turn again on the next message. The core now reports what it added to the user message (`prompt_suffix`) and, when the reply ends, the rounds as the engine saw them (`turn`, `final`); the interface stores them with the conversation and sends them back unchanged. Replies saved by older versions or stopped before the end are rebuilt from the trace as before, and a file recovered by hand afterwards is still reported to the model.
- **Measured:** five turns with tools on a 35B `qwen35moe` model: 1.1.9 read 270–660 tokens again at the start of every later turn; 1.1.10 reads only the new message (about 60 tokens, under 1 s), also when driven through the interface.

## 1.1.9

Fix release: local hybrid models no longer read the whole conversation again on every turn (issue #2).

- **Context checkpoints in automatic mode (`agent/load_settings.py`):** Hybrid SSM/attention models (`qwen35moe`, `bailingmoe3`…) can only reuse a prompt from a context checkpoint. V-Agent started llama.cpp with `--ctx-checkpoints 1` and automatic mode reset the user's own count, so the checkpoint was erased while the next prompt was read and every turn reprocessed the full conversation (15–26 s before the first token). Automatic mode now keeps 8 checkpoints (llama.cpp's own default is 32; pure attention models create none) and respects a count the user chooses, so `--fit` and prompt reuse work together. Builds without `--ctx-checkpoints` no longer fail in automatic mode. Strata keeps its prompt cache of 1.
- **Stable prompt prefix (`agent/agent.py`, `agent/context_policy.py`):** The draft-recovery note, which comes and goes between turns, was added to the system prompt, so the engine had to read everything again whenever it changed; it now goes on the latest user message. Old tool batches are archived in blocks of eight instead of one per new batch, so the middle of the history is rewritten once every eight tool rounds instead of on every round.
- **Memory estimate (`agent/memory_estimate.py`):** Context checkpoints are counted in RAM, where llama.cpp keeps them, not in the GPU estimate.
- **Model window (`agent/ui/app/load-settings.js`):** The checkpoint count stays editable in automatic mode with llama.cpp, shows the value really used, and a hybrid model with one checkpoint or fewer gets a warning. The llama.cpp status text no longer shows Strata's.
- **Model list:** The fits-your-PC badges are computed only while the model window is open (not at start-up) and refreshed after 60 s.
- **llama.cpp builds without the usage chunk:** The chunk that ends a reply keeps its timings, so speed and context still show.
- **Measured:** five turns with tools on a 35B `qwen35moe` model through V-Agent: 1.1.8 read the whole prompt again three times (about 5,400 tokens and 15–17 s each); 1.1.9 reads only what is new on most requests (69–464 tokens, about 1 s).

## 1.1.8

Release focused on workspace ergonomics, model organization, persistent instructions, and interface polish across all themes and languages.

- **Detailed response metrics and timestamps (`agent/agent.py`, `agent/ui/app/chat.js`, `agent/ui/app/composer.js`):** Every reply shows its total time and a **Details** breakdown (prompt read, cached tokens, generation rate, time to first token, rounds, tool calls, and finish reason) plus the local timestamp next to the model name.
- **Live activity chip, queued follow-ups, and context ring (`agent/ui/app/composer.js`, `agent/ui/app/model-controls.js`, `agent/ui/v-agent.html`):** The composer stays usable while the model replies (`Enter` queues a follow-up, `Ctrl+Enter` redirects the active turn), a live activity chip tracks the current phase and active tool above the composer, and a context ring in the header mirrors context usage at a glance.
- **Temporary chats, pinned chats, date groups, and renaming (`agent/ui/app/conversations.js`, `agent/ui/app/shell.js`):** Start ephemeral chats that are never saved to history (with one-click **Save chat** to keep them), pin favorite chats to the top, browse conversations grouped by date (*Today*, *Yesterday*, *Last 7 days*, *Older*), and rename chats directly from the menu. Archiving a non-open conversation now persists to disk reliably.
- **Persistent instructions (`agent/instructions.py`, `agent/agent.py`, `agent/desktop_runtime.py`):** Global `AGENTS.md` instructions editable in **Settings → General**, automatically combined with any project-level `AGENTS.md` when working inside a project folder.
- **Native non-modal workspace tools (`agent/ui/app/polish.js`, `agent/ui/styles/panels.css`):** Quick switcher (`Ctrl+K`) with category filters, in-conversation search (`Ctrl+F`), prompt library sheet (with one-click save of the current composer text), corner keyboard shortcuts reference (`Ctrl+/`), turn-to-turn navigation (`Alt+↑/↓`), background completion notifications, inline "No model loaded" composer strip, and a local **Usage** telemetry tab in Settings computed strictly from saved real engine figures.
- **Unified model folder layout and safe moving (`agent/model_mover.py`, `agent/model_hub.py`, `agent/ui/app/models.js`):** Models downloaded from the integrated Hugging Face tab or moved from LM Studio / Unsloth Studio / external folders are organized cleanly under `models/<creator>/<model>/` together with split shards, vision (`mmproj`), and MTP companions, with a live progress bar and safe atomic/chunked moves. Already-imported models cannot be re-selected in Import/Export, and Import/Export is hidden when using API providers.
- **Model list, menus, and performance polish (`agent/ui/app/model-controls.js`, `agent/ui/app/shell.js`, `agent/ui/app/chat.js`, `agent/ui/styles/panels.css`):** Starred favorite models, live GPU/RAM fit badges, unified **System & engines** cards (removing the duplicate updates list), stronger visual relief on key buttons and API/engine disclosures, full 5-language translations (`es`, `en`, `pt`, `fr`, `de`), and event-driven UI updates removing idle background polling.

## 1.1.7

Release fixing API connections and updates, reading every statistic from the engine itself, translating the rest of the interface and correcting the GPU memory reported on Windows.

- **GPU memory on Windows (`agent/hardware_stats.py`, issue #1):** `Win32_VideoController.AdapterRAM` is a 32-bit value, so every card with 4 GB or more was reported as 4 GB (a 12 GB Radeon RX 6700 XT read 4095 MiB), shrinking model-fit labels and automatic sizing. The size now comes from the driver's 64-bit `HardwareInformation.qwMemorySize`, or from DXGI when the driver does not write it; WMI is kept only when nothing larger is reported, so integrated GPUs keep their shared memory. The `source` field records which one was used.
- **Statistics from the engine, never estimated (`agent/engine_manager.py`, `agent/desktop_runtime.py`):** llama.cpp sends its own timings on every chunk and the prompt read's progress (`timings_per_token`, `return_progress`); Strata Rust is read from its `/api/stats` (live tokens, and each request's exact read and write times); Project Maya from its `/metrics`. Strata (PolyStrata) now also shows the prompt read's progress. Prompt sizes are no longer estimated from character counts, and streamed chunks are no longer counted as tokens. With an API, the provider's own counts are used (Claude reports the input at the start), the output speed is measured as received, and the wait before the first token is no longer shown as a reading speed.
- **Exact tool cost:** The token cost of the enabled tools (*Settings*) is counted by the engine or provider (llama.cpp `/apply-template` + `/tokenize`, Maya `/tokenize`, Strata Rust and Claude `count_tokens`, Strata's own tokenizer and template). It is marked as estimated only on OpenAI-compatible APIs, which have no counting endpoint.
- **"Use model" with an API did nothing:** A KV-cache setting left over from a local engine was sent with the API model, the core refused it and the button failed silently. API models now ignore local-only settings, and a failed save is reported.
- **Updates with an API model:** Engine and app updates no longer ask to unload an API model (only a model loaded in local memory blocks them). Installing an engine right after a restart checks for the release first instead of failing.
- **OpenCode plans (`agent/remote_protocols.py`, connection form):** Separate presets for **OpenCode Go / Go Plus** (one endpoint; the plan comes from the key) and **OpenCode Zen** (account balance; its free models only work inside the OpenCode app). The current `https://opencode.ai/inference` endpoints are supported with their per-protocol paths, and OpenCode always uses `Authorization: Bearer`.
- **Translations (`agent/ui/locales.json`, `agent/ui/standalone/i18n.js`):** Over 300 interface, status and error messages from the core added in English, Portuguese, French and German, including update notices. Messages with values (paths, counts, models) are translated through templates, and "prefix: detail" and multi-sentence messages part by part. The language audit now also fails on Spanish that is missing from the catalog.

## 1.1.6

Release making the terminal tools usable by any model without a harness-specific fine-tune: Linux habits are explained instead of failing silently, output is clean, background jobs and servers behave, and nothing changes what a working program does.

- **Clean, non-interactive console (`agent/shell_hygiene.py`, `agent/pc_mcp.py`, `agent/sandbox_exec.py`):** Every command runs without colours, prompts or pagers (`NO_COLOR`, `GIT_TERMINAL_PROMPT=0`, `PIP_NO_INPUT`…) and with unbuffered Python output. `CI`, `PYTHONUTF8` and `PAGER` are deliberately not set, since they change what users' programs do. Output is cleaned the way a person reads a terminal: escape codes removed, carriage-return progress bars collapsed to their final state, padding stripped, repeated lines summarised, PowerShell CLIXML errors made readable, the console's old code page and UTF-16 decoded line by line, and binary output replaced by one line.
- **Several lines actually run:** `cmd /c` ran only the first line of a multi-line command and reported success; such commands now run as a batch script with the last exit code.
- **Bash habits explained:** A note is added even on success for single quotes, `$VAR`, `;`, `/dev/null`, `-x` options on cmd built-ins, `%%i` in batch `for` loops, and `find`/`timeout` when this PC really runs the Windows programs of that name. Failures get a hint for `ls`/`cat`/`grep`/`rm`/`export`…, `./script`, `python3`, `mkdir -p`, `NAME=value cmd`, prompt signs and markdown fences, PowerShell `&&` and `curl`, missing keyboard input, Git credentials and timeouts.
- **Background jobs and servers:** A trailing `&` or `nohup` is refused at once (it blocked the call until its time limit) with the way to run it in the background. `job_wait` takes `until` and returns as soon as a server prints its ready line, or when the job goes quiet. Jobs keep their latest output in a rolling buffer, and each check returns only what is new. The last lines are no longer lost when a job ends.
- **Long output:** The beginning and the end are shown; the whole output (up to 4 MB) is saved to `outputs/` for `fs_read`.
- **Tool description the model actually receives (`agent/mcp_prompt.py`):** It now states the cmd quoting, variables and separators, the configured time limit, and how to run servers. The description in `pc_mcp.py` was always replaced by an older one.
- **Engine cleanup:** Old engine folders briefly locked by antivirus right after an update are retried instead of left until the next start.
- **Tests:** `tests/test_shell_hygiene.py` (`30` cases, including real commands and background jobs). A small real model on `llama.cpp` completed console tasks that previously failed or stalled for over 10 minutes.

## 1.1.5

Release aligning provider error handling with the open-source agent harnesses (OpenCode, Goose, Roo Code, Cline, Aider), so a busy provider no longer ends an autonomous run. Includes the 1.1.4 C1 fixes.

- **Retry policy (`agent/agent_resilience.py`, `agent/agent.py`):** Busy or throttled providers (HTTP 408/409/425/429, 5xx, 529 "Overloaded", dropped streams) are retried 10 times with exponential waits of 2, 4, 8, 16 then 30 s and ±20 % jitter (about 3.5 minutes), never shorter than the provider's `Retry-After` / `retry-after-ms` (capped at 15 min). With no network path (DNS or route failures) retries continue for up to an hour; timed-out attempts are retried at most 3 times. Exhausted balance or quota (402, `insufficient_quota`/balance on 429) and other rejected requests stop at once. A 429 worded like an overflow is treated as a throttle.
- **Empty replies:** A reply with no text, no reasoning and no tool call is repeated (twice at most), as Cline and Roo Code do.
- **Provider errors keep their status (`agent/engine_manager.py`):** `ProviderHTTPError` carries the HTTP status and the requested wait; new plain-language hints for 402 (no balance), 503 and 529 (provider overloaded).
- **Output limit as OpenCode computes it:** The catalog's output maximum, 32,000 when the provider does not declare one, never above 256,000, fitted to the room left in the window with 15 % estimate error and 1 % headroom (minimum 1,024).
- **Translated provider errors (`agent/ui/standalone/i18n.js`):** "Provider error (N): …. Detail: …" is translated part by part into `en`, `pt`, `fr` and `de`; retry cards cover no-connection and empty-reply cases.
- **From 1.1.4 C1:** *Render HTML* works on pages with a `<canvas>` again (3D/voxel scene diagnostics), and the composer has a double edge with a clear gap.
- **Tests:** `tests/test_agent_resilience.py` covers the new classes, schedule, jitter and `Retry-After`; `tests/test_remote_providers.py` checks the status and `Retry-After` of a real 529 response and the output limits; `tests/smoke/agent_autonomy_ui.py` adds an empty reply and an exhausted balance (`14/14`).

## 1.1.4

Fix release: API models no longer run out of output inside their reasoning, a reasoning-only round is followed by action instead of an empty reply, and the remaining untranslated interface text is translated.

- **"No limit" means the model's own output maximum (`agent/engine_manager.py`, `agent/remote_protocols.py`):** With no output limit set, V-Agent used to omit `max_tokens`, so providers applied their own small default and long reasoning used it all, ending the reply empty. Requests now carry the model's declared output maximum (also read from `max_completion_tokens` / `top_provider` / `limits.output`), or 65,536 when the provider does not declare one, kept within the window left by the prompt. A provider that refuses the value gets the request again without it, remembered per model. How much the model thinks is still set only by the thinking effort.
- **Reasoning-only rounds (`agent/agent.py`, `agent/ui/app/composer.js`):** A round that ends with reasoning but no reply and no tool call is asked to act (up to twice) instead of ending the turn; if nothing comes, a clear translated message says what happened instead of "the model finished without returning text".
- **Translations (`agent/ui/app/chat.js`, `agent/ui/app/composer.js`, `agent/ui/app/shell.js`, `agent/ui/v-agent.html`):** "Reasoning…", the live-arguments label, truncated-result notes and the screen-reader names of the page regions are now translated into `en`, `pt`, `fr` and `de`.
- **Tests:** new `tests/smoke/ui_language_audit.py` drives the real interface through every live state of a reply in each language and fails on Spanish left on screen; `tests/smoke/agent_autonomy_ui.py` adds the reasoning-only round and the output maximum sent to the provider; `tests/test_remote_providers.py` covers the output maximum and its fallback.

## 1.1.3

Release making long autonomous runs survive provider errors and full context windows, letting the agent ask the user mid-task, and strengthening the code checker.

- **Ask the user mid-task (`agent/ask_user.py`, `agent/agent.py`, `agent/ui/app/shell.js`, `agent/ui/app/chat.js`):** New built-in `agent__ask_user` tool for every engine (local and API providers) when the request comes from the interface. The model asks one short question with up to 4 options; the user picks one, types an answer, or lets the agent decide. At most 3 questions per turn; after 15 minutes without an answer the agent continues on its own judgment and states its assumptions. Tool instructions are in English; the dialog and cards are translated into `en`, `pt`, `fr` and `de`.
- **Automatic retries (`agent/agent_resilience.py`, `agent/agent.py`):** Transient engine/provider failures in the middle of a turn (HTTP 408/429/5xx/529, dropped connections, replies cut before their end mark) repeat the round up to 3 times (2, 6 and 15 s), shown as an "Automatic retry" card; authentication, bad-request and missing-model errors still stop the turn.
- **Context kept within the window during long turns:** Past 60 % of the model's window, old tool batches are archived to the chat's `context/` folder and old outputs shortened; when the engine still refuses a prompt as too long, the history is shortened further and the round repeated. Shown as a "Context trimmed" card.
- **Stronger `code_check` (`agent/code_insight.py`, `agent/verify.py`, `agent/pc_mcp.py`):** Python adds `pyflakes` static analysis (undefined names, locals used before assignment, unused imports) and flags imported modules missing from the user's Python; HTML reports missing local scripts/styles/frames as errors, plus duplicate ids and script lookups of ids the page lacks; CSS `url(...)` and JavaScript relative `import`/`require` targets that do not exist are reported. Results also appear in the write-time check.
- **Dependencies:** `pyflakes 3.4.0` (MIT) bundled.
- **Tests:** new `tests/test_agent_resilience.py`, `tests/test_code_insight.py` and `tests/smoke/agent_autonomy_ui.py` (real interface against a scripted local provider: question with options, "let the agent decide", a mid-turn 503 and a context overflow).

## 1.1.2

Fix release: buttons that did nothing when clicked now act or say why.

- **"Use model" with an API (`agent/ui/app/model-controls.js`, `agent/ui/app/composer.js`, `agent/ui/app/controls.js`):** The visible button now loads or releases the model itself instead of pressing a hidden button whose enabled state was computed elsewhere. A local `llama.cpp`/`Strata` load still marked as "preparing" in the core (stuck or left over, for up to 15 minutes) no longer blocks provider models: "Use model", "Disconnect API" and sending messages work. A leftover "preparing" state is checked with the core and cleared.
- **No more silent clicks (`agent/ui/app/shell.js`, `agent/ui/app/settings.js`, `agent/ui/app/events.js`, `agent/ui/app/load-settings.js`, `agent/ui/app/models.js`):** During a reply or an engine operation, file access, approvals, "Add files", "Refresh", "Reconnect MCP", "Add model" and the draft model's "Choose…" now say why they cannot act instead of ignoring the click. After a download or import the model list refreshes even while a reply is running.
- **Translations:** The new messages are translated into `en`, `pt`, `fr` and `de`.
- **Tests:** `tests/smoke/api_use_model_ui.py` drives the real interface against a local fake provider (no account) and fails on 1.1.1 in all five reported cases.

## 1.1.1

Release introducing optional Project Maya integration, custom pre-compiled build support across all four local engines, per-model engine load options, an intermediate installer progress window on app updates, engine uninstall, and `llama.cpp` update reliability fixes.

- **Optional Project Maya (`mw00/project-maya`) integration (`agent/maya_engine.py`, `agent/engine_manager.py`, `agent/thinking_policy.py`):** Added optional local engine support with Windows CUDA 13.2+ / VS 2026 and AMD ROCm prerequisite inspection, GitHub tag auto-updating, and per-family configuration (`GLM-5.3-Flash`, `GLM-5.3 744B`, `DeepSeek-V4.1-Flash-1017`, `MiniMax-M3.1-Flash`, `Qwen-3.8-Flash-Next`) without forcing installation in onboarding or settings.
- **Custom build selection for all 4 local engines (`agent/engine_manager.py`, `agent/maya_engine.py`, `agent/runtime_paths.py`, `agent/model_import.py`, `agent/kv_settings.py`, `agent/ui/app/engine-controls.js`):** Users with their own pre-compiled `Strata · PolyStrata`, `Strata Rust`, `llama.cpp`, or `Project Maya` binaries can select them directly without forced downloads or recompilation, preserving custom paths across variant switches and prepending companion DLL directories on launch.
- **Per-model engine load options (`agent/engine_options.py`, `agent/ui/app/load-settings.js`):** Added a `--help`-filtered catalog of engine load flags for `llama.cpp`, `Strata`, and `Strata Rust` with conflict validation (e.g., quantized KV cache requiring Flash Attention) and per-model persistence.
- **Installer progress mini-window (`agent/app_updates.py`, `agent/ui/app/tour.js`, `agent/ui/styles/panels.css`, `agent/desktop_runtime.py`):** Added an in-app transition overlay and an external WinForms progress mini-window during **Install and restart** (English default, localized to `en`, `es`, `pt`, `fr`, and `de`) so users never see a blank screen while the installer runs and V-Agent restarts.
- **`llama.cpp` update fix, engine uninstall, and update storage cleanup (`agent/engine_updates.py`, `agent/components.py`, `agent/app_updates.py`):** Fixed `llama.cpp` updates getting stuck at 100% downloaded without installing (handling transient `WinError 32` file locks and resetting progress cleanly), added clean engine uninstall/unlinking, and pruned superseded component revisions and already-installed/broken installers.
- **5-language UI coverage & fast-extraction packaging:** Updated `1,899` translated phrases across `es`, `en`, `pt`, `fr`, and `de` in `agent/ui/locales.json` and `i18n.js`, built from a verified clean Git worktree using fast `zlib` NSIS decompression.

## 1.1.0

Release focused on cleaner tool-execution UI, automatic minor updates without manual intervention, optional local engine setup on fresh installs, hardened remote API compatibility, and clearer MCP parameter diagnostics.

- **Collapsible tool execution trace:** Tool calls during assistant runs now group inside a `<details class="tool-trace-group">` container that starts collapsed by default, with an accessible toggle summary and individually expandable `<details class="tool">` entries for inspecting arguments, durations, and outputs without cluttering the conversation.
- **Automatic minor component updates:** Minor updates (`components`) now check automatically shortly after startup (`1.5 s`), retry transient GitHub/network errors with progressive backoff (`20 s` to `300 s`) instead of sleeping for hours, fetch up to `100` releases per page with explicit signed-manifest validation, and hot-reload UI patches into the active window cleanly while emitting `v-agent-components-update`.
- **Optional local engines on first run:** Onboarding step 2 lets new users configure a remote API or skip local engine installation instead of forcing `llama.cpp` or `Strata Rust` downloads up front; update stacks no longer push install banners for engines that are not installed, and missing-engine errors clearly distinguish `Strata Rust` from `llama.cpp`.
- **Hardened remote API protocol support and UI controls:** Added `agent/remote_protocols.py` and per-connection UI controls (`engine-controls.js`) covering `V-Agent/<version>` global `User-Agent` (with per-provider override and `X-Stainless-*` removal), CRLF and Latin-1 header validation, provider presets and auth modes (`auto`, `openai`, `anthropic` `x-api-key` + `anthropic-version` + `anthropic-beta`, `azure` `api-key` + `api-version` + classic `/openai/deployments/` 404 fallback, `opencode` persistent per-conversation UUID v4 `x-opencode-session` across turns/compaction, and `openrouter` `HTTP-Referer` / `X-Title` / `delta.reasoning` / SSE comments), plus SSE anti-buffering headers (`Accept: text/event-stream`, `Cache-Control: no-cache`, `Accept-Encoding: identity`) and transparent `gzip`/`deflate` fallback decoding.
- **MCP diagnostic improvements:** Improved `pc` MCP `KeyError` messages to identify the missing required argument cleanly, alongside updated remote-provider, UI, update-channel, and MCP recovery test coverage.

## 1.0.9

Major release featuring a full UI redesign, major MCP and document-reading upgrades, English-only model-facing MCP standardization, accurate VRAM/GGUF memory estimation, and integrated browser/search fixes.

- **Redesigned interface and refined Art Deco appearance:** Streamlined the top bar, composer controls,
  unified model selector card, tabbed Load/Generation settings, and typography; softened Art Deco geometry
  with stepped corner ornaments and double-line trim (`Art Deco` in the English style picker); and moved
  the collapsible `Memory breakdown` panel directly inside the Context card.
- **English-only model-facing MCP standardization:** Converted remaining Spanish MCP tool errors, validation
  messages, workspace/sandbox hints (`pc`, `duckduckgo`, `AccessPolicy`, `draft_recovery`), `find_in_page`
  notices, and context-compaction prompts (`conversation_codec`, `agent`, `engine_manager`) to clear English
  for reliable multi-step tool execution across local and remote models.
- **Built-in document reader (`pc__doc_read`) and remote document extraction:** Added `pc__doc_read` to
  extract text, tables, and metadata from PDF (with Windows OCR fallback for scanned pages), Word (`.docx`),
  Excel (`.xlsx`/`.xlsm`), PowerPoint (`.pptx`), OpenDocument (`.odt`/`.ods`/`.odp`), EPUB, RTF, HTML, XML,
  and CSV files with `pages` range selection and `mode` (`auto`, `markdown`, `text`, `tables`); `pc__fs_read`
  detects formatted/binary documents and directs models to `doc_read`, `pc__doc_read` is registered across
  read-only safety/approval/profile rules, and `duckduckgo__web_visit` downloads and extracts remote documents
  up to 24 MiB (and web pages up to 8 MiB).
- **Removed artificial MCP truncation caps and added Documents options:** Expanded `MCP Options` so
  `duckduckgo` `visit_tokens` scales from `0` (unlimited) to `1,000,000` (previously capped at `2,000`),
  changed `duckduckgo` `max_result_chars` default from `12,000` to `0` (`unlimited`, `0–1,000,000`) while
  removing the internal `11,500`-character clamp in `web_visit`, raised `pc` and `hf` `max_result_chars`
  ceilings to `1,000,000`, and added a dedicated `documents` settings section (`extract_mode`, `max_pages`,
  `max_chars`, `include_tables`, `ocr_scanned`, `include_metadata`).
- **DuckDuckGo search fallback and local compaction hardening:** `duckduckgo__web_search` treats clean
  `No results found` responses (including regional or Yahoo queries) as empty searches rather than server
  outages, retries without quotes when quoted queries yield no hits, and falls back to the `wt-wt` global
  region on empty regional results; local context compaction strips `<think>` blocks on Strata, llama.cpp,
  and Strata Rust.
- **Accurate VRAM warnings and GGUF memory estimation:** Hides the llama.cpp offload warning when running
  Strata or Strata Rust, accounts for reclaimable VRAM already held by the active llama.cpp server to avoid
  false overload warnings when enough free VRAM exists, and extends `memory_estimate` and `gguf_catalog`
  for sliding-window attention (`SWA`), MLA/LoRA KV, shared KV layers, and recurrent/SSM/KDA/ShortConv states.
- **Integrated browser, search toggle, and desktop window fixes:** Added a fullscreen toggle to the integrated
  browser dock, upgraded the web search toggle to a high-contrast globe-and-magnifier icon with a
  theme-adaptive `WebSearch/WebVisit` tooltip, opens release notes in an in-app dialog instead of inside the
  browser dock, and fixed sandbox/conversation folder opening and native save dialogs for chat and theme
  exports.
- **Complete UI translations, loading feedback, and clean release pipeline:** Stabilized the `Tools` counter
  and standardized `Tools` across all 5 languages (`es`, `en`, `pt`, `fr`, `de`), made the model loading
  progress bar adapt to every theme and accent color, completed remaining help-card and loading-phase
  translations (`Shared console`, `MTP`, preparation states), and enforced clean-worktree release builds that
  verify runtime binaries and exclude personal data or development artifacts.

## 1.0.8

- **Provider models with very long context can be used.** "Use model" on an API model that declares more
  than 262,144 tokens (for example DeepSeek V4.1 Flash, 1,048,576) failed with "context out of range":
  the local engines' limit was applied to remote models, and their preferences could not be saved either.
- **Switching between provider models works.** With one API model in use, "Use model" on another stayed
  disabled without a word; it now switches at once (a provider model is only a selection). Changing API
  connection or engine no longer asks to "unload" a provider model first.
- **A provider reply cut half way is reported** instead of being shown as a complete answer.
- **Provider errors in plain words:** what the code means (invalid key, usage limit, provider down…) and
  the provider's own message, never its HTML page or raw JSON; the key stays hidden.
- No more absurd speeds (tens of thousands of tokens per second) for replies a provider delivers in one burst.
- **Native context compaction button & endpoints.** Added a "Compact context" control in the model panel
  backed by `/api/harness/context/compact` and `/api/context/compact`, using OpenAI `/responses/compact`
  with `/chat/completions` fallback, Anthropic `/messages`, or the loaded local engine, and preserving
  compacted checkpoints across follow-up turns.
- **Reliability fixes across all 7 bundled MCP servers** (`pc`, `autobrowser`, `computer`, `admin`, `hf`,
  `duckduckgo`, `web`): prevents `job_status` deadlocks, captures Shadow DOM and nested iframe text, uses
  CDP `DOM.setFileInputFiles` for file inputs, reports failed network requests and navigation errors,
  validates HTTP redirects while preserving existing files on failed downloads, returns structured syntax
  diagnostics in `code_check`, avoids elevation prompts in `admin` `status`, and normalizes schemas for
  small (4B–8B) and frontier models.
- **Engine, `serve/` and interface fixes:** strips `api--` prefixes reliably during context compaction,
  emits mid-stream SSE errors on HTTP 200 instead of broken 503 responses, synchronizes `ReplicaPool`
  health recovery and telemetry counters, enforces strict JSON object validation, and keeps UI panel rules
  and 1,265 translated phrases consistent.

## 1.0.7

- **"Automatic" never asks.** In the Light profile, console commands, shell commands and code runs still
  asked for approval with "Automatic" selected, without saying why.
- **"Confirm changes" lets reads through, as it says.** It asked before searching files and listing a
  file's versions (which "Ask every time" allowed), before reading the status of approved background
  jobs and before reading the page the agent's own browser has open.
- **The context meter moves live with Strata Rust.** Its count started from zero, showed only the
  generated tokens and jumped back and forth between rounds; it now starts from the prompt (estimated
  when the request is sent, corrected with the exact count after each round). With every engine the meter
  no longer steps backwards between tool rounds.
- **No more files piling up in a chat's folder.** Every tool call, even a listing or a read, left a JSON
  file in `drafts/`, and every written file a full copy. Only an unfinished file write is kept now, the
  only thing that can be recovered; old leftovers are removed when the chat is opened.
- The tool and market windows no longer show tool servers as "starting" right after V-Agent opens.

## 1.0.6

- **"Install and restart" is much faster.** Measured on a laptop, the ~25 s restart went into three
  things: unpacking the 540 MB program from a solid LZMA installer (~12 s), the core waiting for every
  tool server and an engine probe before answering the window (~5 s), and fixed pauses. Now the installer
  uses zlib (unpacks in ~2 s; the download is somewhat larger), the core answers the window in ~1.7 s
  and starts the tool servers in the background (the first reply waits for any still starting), the
  NVIDIA hardware profile is read from the driver library instead of a separate process, and the window
  closes for the update after 0.3 s instead of 1.2 s. The installer change applies already when updating
  to 1.0.6; the shorter close applies from 1.0.6 on.
- Includes the 1.0.5 C1 fix (windows without a live blur).
- **Replies come in the language you wrote in.** The English article "a" was counted as Portuguese, so a
  plain English request could look ambiguous and the model answered in the language of the tool results.
- **The model window shows the context the engine really runs with** when the model was loaded or resized
  from outside the window (the API or another client); it showed the saved preference instead.
- **Adding a model with Strata Rust active** used Strata's importer: it answered with an id Strata Rust
  does not list (so the model could not be loaded by that id) and refused architectures that only Strata
  cannot run. Adding a GGUF now follows the active engine.
- A chat request whose `messages` is not a list of messages gets a clear 400 instead of a 503.
- Quality tools in the repository: real-model runs on the three engines, screen-versus-core checks, XSS
  attacks on model cards, per-language checker battery, static analysis and release verification, with
  a results report per version in `docs/test-reports/`.

## 1.0.5 C1 (minor update)

- **Windows no longer flicker.** Large windows (model & generation, tools, settings, models) had a live
  26 px blur again: the glass rule listed them together with a more specific selector, which beat the
  no-blur rule meant for windows, so every repaint behind a window recomputed the blur. Windows now get
  the frosted, nearly opaque surface; menus, notices and the composer keep the blur.

## 1.0.5

- **Strata Rust: a model counts as loaded only once it really is.** Strata Rust lists the model it is still
  loading, so V-Agent marked a model as ready that the engine then refused (for example a Gemma 4 model,
  which Strata Rust does not run) and the next message failed with "WinError 10061". V-Agent now waits for
  the engine's own "loaded" line, says in plain words which architectures the engine runs, and if an engine
  closes after loading, the chat says so instead of showing a Windows error.
- Strata Rust gets the same private per-session key as llama.cpp (kept out of the process list).
- **Simpler model window.** One model card on top: the name opens the list, choosing closes it and the card
  confirms the choice at once, its state reads "In memory / Not loaded / Loading…" and a single main button
  loads, unloads or switches to the chosen model. The context sits right under it with the estimated memory
  (it was about 1,100 px down the panel), "Apply and reload" appears only when it is needed, and the
  technical settings are folded under "Advanced". The old second pair of load buttons is gone.
- **Switching engine keeps the chosen model** (the same file under the new engine's name) instead of
  loading the first one in the list.
- **The context meter follows the engine:** it no longer blanks out when a message is sent, it shows the
  new limit right after "Apply and reload", it trusts the limit the engine reports, and it moves during
  replies with Strata Rust and APIs too (it showed the previous reply's numbers).
- **Settings follow the model file across engines:** context, sampling, reasoning and rounds chosen for a
  model under llama.cpp are used under Strata Rust too (engine-specific KV and load settings are not copied).
- **Clear messages instead of raw logs:** a GGUF that does not load says why in one line (a damaged tensor,
  out of memory…); an API that cannot be reached says so in plain words instead of "<urlopen error …>".
- **The memory warning is visible:** "the full model does not fit in free VRAM" now appears under the
  context control instead of only inside the folded estimate.
- **Consistent state everywhere:** turning web search off in the Tools window also turns the composer's
  search button off; a refused engine change puts the selector back on the active engine and says to
  unload the model first; a stopped reply keeps its last context measure; API mode no longer shows the
  local model's context block; expert-cache rows are hidden for engines that do not report them.
- **Reading speed is always explained:** Strata Rust and APIs get measured speeds, and a reply read almost
  entirely from the prompt cache says "Reading: from cache" instead of showing nothing.

## 1.0.4

- **Error detection matches the preview.** Pages are checked under the same isolation as V-Agent's
  preview (sandboxed iframe without same-origin), so `localStorage`, cookies or IndexedDB used without
  a fallback are reported instead of "0 errors"; page errors now include their line.
- **More languages checked.** Python is compiled (catches `return`/`await`/`break` in the wrong place);
  JavaScript is checked in the bundled browser when Node.js is not installed; CSS structure and
  PowerShell (Windows' own parser) are checked; TypeScript, C/C++, Rust, Go, PHP, Ruby, Lua and sh use
  their compiler when installed, and say "not checked" otherwise.
- **Engine updates keep two versions** (active and previous, for "Restore previous") instead of every
  version ever installed, delete downloaded archives after extracting them (837 MB on a test PC), reuse
  llama.cpp's unchanged CUDA runtime (373 MB) instead of downloading it again, and remove failed downloads.
- **Updater:** a verified installer is reused instead of downloaded at every start and old installers are
  removed; "Install and restart" also works when a core from an earlier session is still running; a
  check no longer interrupts a running download; the progress poll can no longer freeze.
- **Lower background cost:** GPU readings use NVIDIA's driver library (about 1 ms) instead of starting
  `nvidia-smi` every 5 s (about 60 ms each); the window polls every 20 s instead of 2.5 s while hidden;
  release notes are fetched only when opened; engine logs are capped at 8 MB.
- **Security (audit):** the local server now refuses requests that name another host (DNS rebinding:
  a web page could read saved conversations through 127.0.0.1); llama.cpp's own server gets a private
  per-session key, so web pages cannot use the GPU or read its slots; restoring a file version
  (`file_history` with `revision`) now asks for approval in "Ask" mode, and sensitive file names are
  checked in every path argument (copy and move included).
- **Strata compatibility is asked to the engine itself.** A model whose architecture the installed
  Strata does not run is refused at once with a clear message (it took three restarts and ~45 s, with an
  English error); the answer is cached per engine build and model file.
- **Clearer messages:** a reply cut by the loop guard says why, without asking to "press Save" when
  nothing was being written; a second chat while another is replying says so.
- Pillow is declared (screen-capture tools); a clean build environment left them out silently.
- **A fresh install can work right away:** file, system and web-search tools start enabled, as the
  Standard mode describes (only the browser was on, so a new agent could not create a file). Writes
  still ask in "Ask" mode; console and commands stay off.
- **The date note no longer ends up in files:** it is labelled as a system note and removed if a model
  copies it to the end of a file it writes.
- **Interface:** the built-in browser floats over the chat when the window is too narrow instead of
  squeezing it into a column; buttons and labels use one size per page (several were left at 14 px);
  the same close button in every window; dismissing an update notice shows the next one instead of
  leaving a lone "N more updates" row; Windows 11 is no longer shown as Windows 10; engine
  recommendations are translated (they were English in every language); "No chats" and the engine name
  follow a language change; parameter counts read "9.2B"; the history buttons no longer touch.
- **The core ends with its window.** If the window crashes or is ended from Task Manager, the core and
  the engine it started no longer stay in memory.
## 1.0.3

- Fix installing and restarting after a signed update. The updater waits for the app to close, installs silently, verifies the installed version and restarts it.

## 1.0.2

- Fix model registration and startup with downloaded Strata engines on clean installations.
- Import and export model settings from the model selector for Strata, Strata Rust and llama.cpp.
- Show signed V-Agent updates in a persistent notification; refresh checks while the app is open.
- Add a desktop uninstall entry and locate the vision encoder next to the active Strata engine.
- Refine the model import dialog and avoid duplicated engine versions.

## 1.0.1

- **Fix — models now create files instead of only printing code.** V-Agent tells the model, in one
  short rule, that it works inside a folder and must create/edit files with its tools and verify them.
  Before, a 35B MoE with a template saying "if no function call is needed, answer directly" wrote the
  page into the chat and never called `fs_write` (same model and request: 0 tools before, `fs_write` +
  `code_check` after).
- **llama.cpp loading per model:** *Automatic* uses llama.cpp's `--fit` with GPU layers left to it and
  an optional VRAM margin (`--fit-target`); *Custom* turns `--fit` off and sets GPU layers (`-ngl`) and
  MoE experts kept in RAM (`--n-cpu-moe`) by hand. The memory estimate follows both.
- **File tools fixed after a real-model battery:** moving or copying no longer deletes the destination when the source is missing (replacements are staged and swapped atomically); search finds files in the top folder again; the version history shows a preview of each version so the right one is restored; if you ask for a named file and the model only shows code, it gets one more round to write it.
- Minor updates C1 and C2 of 1.0.0 are included.

## Source (not a release)

- The interface is no longer one 5,900-line `index.html`: its source is split by topic in
  `agent/ui/` (`v-agent.html` skeleton, `styles/`, 21 program files in `app/`, `standalone/`) and
  `scripts/build-ui.py` assembles it. The assembled page is the same as before, so nothing changes
  for people using V-Agent.

## 1.0.0 C2 (minor update)

- Tabs are at least as wide as their label, so longer texts ("Importar y exportar", "Importer et
  exporter"…) no longer spill out of the sliding pill.
- Segmented controls measured while their window was closed (Model & engine → "On this computer /
  APIs") show their selection again.
- Includes C1.

## 1.0.0 C1 (minor update)

- Tighter spacing above "Projects" in the sidebar (interface patch).

## 1.0.0 — first public release

- Installer with language selection (es, en, pt, fr, de) and install folder; no administrator rights.
- Hardware detection on first run with an engine recommendation (llama.cpp CUDA, Vulkan or CPU) and a
  verified download of the latest official build; Strata and Strata Rust available from Settings.
- Interactive tour of the interface in the installer's language.
- Signed self-updates from the official repository (Ed25519, newer-version and checksum checks), plus a
  signed components channel for minor updates (MCP servers, tools and interface patches) without a new
  installer. Shortly after starting, V-Agent applies the newest minor update by itself and downloads a
  newer installer if there is one (installing it still asks first), so a fresh install always ends up
  on the latest release.
- **Modelos** window: browse GGUF models on Hugging Face by text or vision, sorted by downloads, trend,
  likes or date; see downloads, likes, architecture, context, parameters and license, the rendered model
  card, and every quant with its size and whether it fits your GPU. Downloads are resumable, verified
  against the Hub's SHA-256 and added to V-Agent automatically.
- Import models from **LM Studio** and **Unsloth Studio** together with their settings (sampling,
  context, KV cache and custom chat template); send V-Agent's settings back to LM Studio, as an Unsloth
  Studio preset, or as a portable settings file.
- One bar: the header lives in the sidebar, so conversations start at the top of the window.
- **Projects** section in the sidebar: a single "Projects +" line until you add one, then each project
  with its own chats and a quick "new chat in this project".
- Agent modes, isolated per-chat workspaces, approvals (once / always in this chat), MCP servers and
  plugins, chat search, file versions and draft recovery.
- Code checks on save for Python, JavaScript, JSON, YAML, TOML, XML/SVG, Java, HTML and Three.js scenes.
- Glass, soft and Art Deco interface styles, eight palettes with matching app icons. Large windows use a
  frosted surface (no live blur) so they never flicker.
