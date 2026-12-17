<div align="center">

# V-Agent

**A local-first AI agent for Windows.**
Run GGUF models on your own PC with four local engines (or your own custom builds), or connect an
OpenAI / Claude / Azure / OpenRouter API. V-Agent brings prompt-cache reuse, agent memory and reusable
skills, scheduled tasks, built-in web search, document reading, browser tools and clear per-action
permissions.

<br>

<a href="https://github.com/IsValorum/V-Agent/releases/latest"><img alt="Download V-Agent for Windows" src="https://img.shields.io/badge/%E2%AC%87%20Download-V--Agent%20for%20Windows-2ea44f?style=for-the-badge&logo=windows&logoColor=white" height="64"></a>

<sub>Windows 10/11 · x64 · free and open source · no account, no telemetry</sub>

<br><br>

[![Tests](https://github.com/IsValorum/V-Agent/actions/workflows/tests.yml/badge.svg)](https://github.com/IsValorum/V-Agent/actions/workflows/tests.yml) [![Latest release](https://img.shields.io/github/v/release/IsValorum/V-Agent)](https://github.com/IsValorum/V-Agent/releases/latest) [![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)

**[Website](https://isvalorum.github.io/V-Agent/)** · [Discussions](https://github.com/IsValorum/V-Agent/discussions) · [Architecture](docs/ARCHITECTURE.md) · [Quality](docs/QUALITY.md) · [Local API](docs/local-api.md) · [Changelog](CHANGELOG.md)

![V-Agent](docs/images/main.png)

</div>

<a href="https://ko-fi.com/isvalorum"><img src="https://ko-fi.com/img/githubbutton_sm.svg" alt="Support on Ko-fi" height="36"></a>

> [!IMPORTANT]
> **Built and tested independently, funded 100% out-of-pocket.**
>
> V-Agent has no ads, no accounts and no telemetry. If it helps you in your day-to-day work, consider
> [supporting it on Ko-fi](https://ko-fi.com/isvalorum). Every contribution goes into the hardware and
> compute time used to test new models, engines and releases, and helps support my university studies.

## Install

1. Download `V-Agent_<version>_x64-setup.exe` from the [latest release](https://github.com/IsValorum/V-Agent/releases/latest).
2. Run it. No administrator rights are needed; by default V-Agent installs in `%LOCALAPPDATA%\Programs\V-Agent`
   and keeps your chats, settings, engines and models in `%LOCALAPPDATA%\V-Agent-Data`.
3. Pick one of the 14 languages and follow the optional tour to choose an engine (or connect an API) and add a model.

> [!NOTE]
> **"Windows protected your PC".** The installer is not signed with a paid Microsoft certificate yet, so
> SmartScreen warns about new downloads. Click **More info → Run anyway** only for installers from this
> repository's [Releases](https://github.com/IsValorum/V-Agent/releases/latest). To check a download first,
> run `Get-FileHash .\V-Agent_<version>_x64-setup.exe` in PowerShell and compare it with the `sha256` in
> `v-agent-update.json` on the same release.

V-Agent tells you when a new version is out: the notice shows its notes, downloads it when you choose and
installs it with **Install and restart**. Every installer and minor update is verified against the
maintainer's Ed25519 signature before it runs.

## Local engines, custom builds and remote APIs

| Engine | What V-Agent does with it |
|---|---|
| **Strata · PolyStrata** | Server for Mixture-of-Experts and dense GGUF models. Sizes the GPU expert cache before every turn and supports MTP speculative decoding, vision and quantized KV caches. |
| **Strata Rust** | Native Rust GPU engine for MoE models (Qwen, Gemma 4, DeepSeek, GLM, Inkling and more; each release adds families), with a private per-session key. |
| **llama.cpp** | Official CUDA, Vulkan (AMD, Intel Arc, NVIDIA) or CPU builds chosen for your hardware, with automatic layer and context fitting, draft models and `mmproj` vision. |
| **Project Maya** *(optional)* | Local integration for `mw00/project-maya` model families, with prerequisite checks and a per-family settings panel. Never forced. |
| **Remote APIs** | OpenAI-compatible, Anthropic Claude, Azure OpenAI, OpenRouter and OpenCode endpoints, with per-connection authentication and custom headers. |

- **Settings read from each engine:** KV cache formats and engine options come from the installed executable, so
  what an engine update adds appears without waiting for a V-Agent update.
- **Any model's tool calls:** Qwen, Inkling 2, Mistral, Llama 3/4, Kimi K2, MiniMax, GPT-OSS, GLM, Gemma 4,
  DeepSeek and LFM2 formats are read while they stream.
- **Your own builds:** every local engine can point to a pre-compiled executable of yours; official builds can
  be installed, updated or removed from *Settings → System and engines*.
- **Memory you can see:** weights, KV cache and reclaimable VRAM are estimated before loading, and generation
  and prompt-reading speeds are measured live.

### Prompt cache and conversation reuse

V-Agent keeps the start of every conversation stable so engines and providers do not process it again:

- **Local engines:** the system prompt stays fixed for the life of a chat while its stable settings hold.
  Skills saved mid-chat are announced in a short note on the next message instead of rewriting the
  prompt, so the engine reuses the conversation prefix it already read.
- **Claude connections:** cache breakpoints on the system prompt and the most recent messages, with a
  **Prompt cache** switch and a **Prompt cache duration** selector (*Automatic*, *5 minutes* or *1 hour*).
  Automatic starts at 5 minutes and moves interactive chats to 1 hour after a pause on supported
  providers (Anthropic and OpenRouter); scheduled tasks stay on 5 minutes, and Qwen/Alibaba endpoints use
  5 minutes.
- **Official OpenAI endpoint:** a stable per-conversation `prompt_cache_key` for models that support it.
- **Visible results:** each reply's details show the tokens served from cache and the cache hit
  percentage. Editing memory or skills updates the snapshots for new chats; compacting a chat resets that
  chat's snapshot.

![Prompt cache settings for a Claude connection](docs/images/prompt-cache.png)

## Agent modes and tools

| Mode | What the agent can use |
|---|---|
| **Chat** | Conversation with optional web search and page reading (the globe button) and **file attachments** through `+`: any file is accepted; documents (text, code, PDF, DOCX, XLSX, PPTX, ODF, EPUB, RTF, HTML, XML, CSV) are extracted locally to text, and images are sent as images so the engine/model decides whether it can process them. No working folder, commands or other tools. |
| **Light** | Essential file, document, web, system, **command** and **shared console** tools (console needs Whole PC). All tools this mode allows are on by default; optional Memory, Skills and Continuous learning can be enabled. |
| **Standard** | Middle tier: everything Light allows plus the **visible browser**, **HTTP/API/downloads**, **Hugging Face** and background jobs. All of these are on by default; desktop control and administrator stay locked. |
| **Full** | Activates **all normal tools** by default, adding desktop control and the elevated administrator helper (both need Whole PC, as does the console). Optional extras (Memory, Skills, Search chats, Continuous learning) stay off by default. |

Each mode keeps its own last tool selection when you switch back and forth: turning a tool off in one mode does not enable it again there, and tools a mode does not allow stay locked. **Restore default tools** in the Tools window resets the current mode to its defaults. The **visible browser** runs in the background when the model uses it: the browser icon in the top bar pulses green, and opening or closing the browser panel never interrupts the model's session. Access (an isolated folder per chat or project, or the whole PC) and approvals (*Ask*, *Confirm changes*, *Automatic*) are chosen separately and enforced by the core, not only by the interface: **Automatic never asks for approval in any mode**, and no mode adds approvals of its own when Automatic is selected.

The integrated browser opens local HTML files through **Abrir archivo local** or a path / `file:` URL in its address bar; local-file URLs used by the model follow the same workspace access policy as its file tools. **Incógnito para este motor** is a per-engine setting: its new tabs use a WebView2 InPrivate session, stay out of the history list, and do not persist their cookies. **Historial → Borrar historial** clears the Recent list and WebView2's browsing history without deleting cookies or sign-ins.

| MCP server | Capabilities |
|---|---|
| **`search`** — WebSearch / WebVisit | Live web search (Exa, Brave, Yahoo, Bing, Yandex and DDGS) and a page reader that also extracts PDF, Office, OpenDocument, EPUB, RTF, HTML, XML and CSV documents. |
| **`pc`** — files, documents, commands | Reading, writing and editing files with version history, project maps, draft recovery, document reading with OCR, sandboxed or full-PC commands with a shared console, and the visible browser you can watch. |
| **`web`** | Structured HTTP requests and verified downloads. |
| **`computer`** | Opt-in screen capture, OCR, windows, mouse and keyboard. |
| **`admin`** | Opt-in single-session elevated helper for administrator commands. |
| **`memory`** | The assistant's long-term notes (memories and user profile) and full-text search over past conversations. |
| **`skills`** | Reusable `SKILL.md` procedures: list, view and save; loaded on demand from a compact index. |
| **`hf`** | Hugging Face account, CLI and transfers. |

Your own MCP servers (stdio or Streamable HTTP) and local plugins can be added in *Marketplace & MCPs*.
*Settings → Tools* configures search, document extraction, command timeouts and output limits. The **Tools**
window (next to the message box) controls per-chat capabilities: **On demand**, **Continuous learning**,
**Memory**, **Skills** and **Search chats**. These four assistant features are off by default and fully
controlled by their switches: when one is off, its tools, prompt text, cross-references in other tool
descriptions and any turn notes stored from earlier messages are left out of the model request; when on, they
are included. Saved notes, skills and past chats remain on disk either way. Past-chat search is never available
in Chat or Light mode, and asks for approval before reading unless the approval mode is Automatic.

![MCP configuration](docs/images/mcp-settings.png)

## Memory, skills and continuous learning

- **Memory** (*Settings → General → Agent memory*; **Memory** switch in the **Tools** window, off by default)
  holds lasting facts and preferences shared by every chat, split into **facts and preferences** and **user
  profile**. You can add, enable, pause or delete notes; only enabled notes reach the model, and only while the
  switch is on. The `memory__save` tool lets the assistant update them. **Search chats** (Tools window, off by
  default) enables `memory__search_sessions` and `memory__read_session` for past conversations: Standard/Full
  modes only, and used only when you explicitly ask about an earlier chat.
- **Skills** (*Settings → Plugins → Agent skills*; **Skills** switch in the **Tools** window, off by default) are
  reusable procedures stored as `SKILL.md` files. When enabled, the system prompt carries only a short index and
  the model loads the full skill with `skills__skill` when it matches the task; when disabled, neither is sent.
  Memory is for durable facts; reusable procedures belong in skills.
- **Continuous learning** (*Settings → General*, also switchable in the **Tools** window; off by default) lets
  the assistant save useful notes and reusable skills on its own after a complex task or a periodic memory
  review. With it off, the model only saves a note or skill when you explicitly ask. Depending on your access
  and approval mode it may ask before saving; scheduled tasks never write memory or skills. Existing installs
  switch all four assistant features off once after upgrading, so nothing is injected or used until you turn it
  on.
- **Language:** every prompt, tool description and system note sent by V-Agent is in English, while your
  messages, system prompts, instructions, memory and skills written by you are kept as written.

![Settings: continuous learning and persistent instructions](docs/images/settings-general.png)

## Interface

- **Models window:** browse Hugging Face with GPU/RAM fit per quant and download with SHA-256 verification.
  *Models on this PC* finds the GGUF files you already have (LM Studio, Unsloth Studio, the Hugging Face cache
  and any folder you add), shows each in its real folder and imports a whole list in seconds, with its settings;
  settings can also be exported back to LM Studio and Unsloth Studio.
- **Conversations:** temporary chats (never saved unless you choose **Save chat**), pinned chats, date groups, projects, a collapsible tool timeline,
  context compaction, persistent instructions (`AGENTS.md`), file history with restore, and per-conversation
  system prompts from the **Prompts** library (with reusable templates).
- **Productivity:** command palette (`Ctrl+K`), find in conversation (`Ctrl+F`), prompt library, keyboard
  shortcuts (`Ctrl+/`), local usage statistics computed only from your own history, and **Scheduled tasks**
  (*Settings → Tasks*) that run saved instructions on an interval or daily while V-Agent is open, each in its
  own conversation with the access mode you chose.
- **Code checks:** syntax and static checks for many languages, and HTML pages run in a headless preview.
- **14 languages:** English, Español, Português, Français, Deutsch, 日本語, 简体中文, 한국어, हिन्दी,
  Bahasa Indonesia, Tiếng Việt, ไทย, Türkçe and العربية (right-to-left), with themes, palettes and logos.

![V-Agent in the light theme](docs/images/light-theme.png)

## Repository map

| Folder | What lives there |
|---|---|
| [`agent/`](agent/) | The core: agent loop, local API, engines, bundled MCP servers, updates, and the interface source in [`agent/ui/`](agent/ui/). |
| [`serve/`](serve/) | OpenAI/Anthropic-compatible request layer and MCP hub (from PolyStrata). |
| [`web_mcp/`](web_mcp/) | WebSearch/WebVisit and the HTTP/download tools. |
| [`tools/`](tools/) | GGUF metadata reader and tokenizer used when importing models. |
| [`desktop/`](desktop/) | The Windows desktop app (Tauri 2, Rust) and its installer. |
| [`scripts/`](scripts/) | Interface build, clean release build, release signing and quality tools. |
| [`tests/`](tests/) | Automated Python and Node tests, and smoke harnesses. |
| [`docs/`](docs/) | Architecture, local API reference, quality process and the in-app user guide. |

`backend.py` is the entry point of the packaged core (`core\v-agent-core.exe`): it runs the local server and,
with `--role`, each bundled MCP worker.

## Build and test

Requirements: Windows 10/11 x64, Python 3.13, Node.js 20+, Rust (stable MSVC) and Visual Studio Build Tools.

```bat
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt

:: build the interface (checks every translation) and run the automated tests
.venv\Scripts\python scripts\build-ui.py
.venv\Scripts\python -m unittest discover -s tests
for %f in (tests\*.cjs) do node %f

:: quick release battery (automatic tests, static analysis, code checker, XSS and UI walkthrough; a few minutes, no model)
.venv\Scripts\python scripts\quality\run_all.py

:: deep battery (adds remote API edge cases, real-model runs and the published-release check)
.venv\Scripts\python scripts\quality\run_all.py --deep --small-model D:\models\small.gguf

:: run the core from source with a throw-away data folder (http://127.0.0.1:19381)
.venv\Scripts\python backend.py --port 19381 --data-dir %TEMP%\v-agent-dev -- --background

:: developer desktop build, or the clean verified installer
scripts\build-desktop.cmd
scripts\build-release.cmd
```

See [docs/QUALITY.md](docs/QUALITY.md) for every test level and [RELEASING.md](RELEASING.md) for signing
and publishing (maintainer only).

## Security and privacy

- Every service listens on `127.0.0.1` only and checks local origins; engines use a per-session secret key.
- GGUF model files are never modified; they are moved into V-Agent's models folder only when you choose to.
- Commands run in a Windows process sandbox in isolated and project scopes; full-PC access is opt-in.
- Write, command and network actions are approved inside the core, not only in the interface.
- The agent's own browser cannot open V-Agent's interface or API, so it cannot change access or settings.
- Installers and minor updates are verified against the maintainer's Ed25519 key; engine and Hugging Face
  downloads by their official origin and SHA-256 digests.

Read [SECURITY.md](SECURITY.md) to report a vulnerability and [PRIVACY.md](PRIVACY.md) for what is stored locally.

## Contributing

Issues and pull requests are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) and
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## License

[Apache License 2.0](LICENSE). Bundled and vendored components keep their own licenses: see [NOTICE](NOTICE),
[LICENSE.Strata](LICENSE.Strata) (MIT, PolyStrata/Strata code in `serve/` and `tools/`) and
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
