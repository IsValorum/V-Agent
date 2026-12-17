# Third-party notices

V-Agent is licensed under the Apache License 2.0 (see LICENSE). It bundles the components below,
each under its own license. Engines (llama.cpp, Strata, Strata Rust) and models are not bundled;
V-Agent downloads them from their official sources only when the user asks, under their own licenses.

## Native components

| Component | License | Website |
|---|---|---|
| Python | Python Software Foundation License | https://www.python.org/ |
| PyInstaller bootloader | GPL-2.0 with the bootloader exception (allows distributing bundled apps under any license) | https://pyinstaller.org/ |
| Tauri | MIT OR Apache-2.0 | https://tauri.app/ |
| adblock-rust (crate adblock, Brave Shields engine) | MPL-2.0 | https://github.com/brave/adblock-rust/ |
| Brave adblock lists; EasyList; EasyPrivacy; uBlock filters mirror | MPL-2.0; GPL-3.0-or-later or CC-BY-SA-3.0; GPL-3.0 (see source headers) | https://github.com/brave/adblock-lists/ |
| webview2-com (WebView2 bindings) | MIT | https://github.com/wravery/webview2-rs |
| Microsoft Edge WebView2 Runtime (installed separately by Windows) | Microsoft Software License Terms | https://developer.microsoft.com/microsoft-edge/webview2/ |
| Chrome Headless Shell (browser/, used to check pages) | BSD-3-Clause and others, see browser/*/LICENSE.headless_shell | https://developer.chrome.com/ |
| Node.js (runtime/node.exe, used for JavaScript syntax checks) | MIT | https://nodejs.org/ |
| Microsoft MXC process isolation (runtime/mxc) | MIT, see runtime/mxc/LICENSE.md | https://github.com/microsoft/ |

## Web libraries

| Component | Version | License | Website |
|---|---|---|---|
| Motion (browser subset: animate() and stagger()) | 15.0.3 | MIT | https://motion.dev/ |

## Python packages

| Package | Version | License |
|---|---|---|
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| attrs | 26.1.0 | MIT |
| babel | 2.18.0 | BSD License |
| beautifulsoup4 | 4.15.0 | MIT License |
| certifi | 2026.10.23 | Mozilla Public License 2.0 (MPL 2.0) |
| cffi | 2.1.1 | MIT-0 |
| charset-normalizer | 3.5.2 | MIT |
| click | 8.5.1 | BSD-3-Clause |
| colorama | 0.4.6 | BSD License |
| courlan | 1.4.0 | Apache-2.0 |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause |
| dateparser | 1.5.0 | BSD-3-Clause |
| ddgs | 9.14.4 | MIT |
| et_xmlfile | 2.0.0 | MIT License |
| fake-useragent | 2.2.0 | Apache-2.0 |
| filelock | 4.2.10 | MIT |
| fsspec | 2026.9.0 | BSD-3-Clause |
| h11 | 0.16.0 | MIT License |
| hf-xet | 1.8.0 | Apache-2.0 |
| htmldate | 1.11.0 | Apache-2.0 |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpcore2 | 2.16.0 | BSD-3-Clause |
| httpx | 0.28.1 | BSD License |
| httpx-sse | 0.4.3 | MIT |
| httpx2 | 2.16.0 | BSD-3-Clause |
| huggingface_hub | 2.4.0 | Apache Software License |
| idna | 3.20 | BSD-3-Clause |
| Jinja2 | 3.1.6 | BSD License |
| jsonschema | 4.26.0 | MIT |
| jsonschema-specifications | 2025.9.1 | MIT |
| jusText | 3.0.2 | BSD License |
| lxml | 6.1.3 | BSD-3-Clause |
| MarkupSafe | 3.0.4 | BSD-3-Clause |
| mcp | 1.27.2 | MIT License |
| openpyxl | 3.1.5 | MIT License |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause |
| pdfminer.six | 20260107 | MIT |
| pdfplumber | 0.11.10 | MIT License |
| pillow | 13.0.0 | MIT-CMU |
| primp | 2.0.1 | MIT License |
| psutil | 7.2.2 | BSD-3-Clause |
| pycparser | 3.12 | BSD-3-Clause |
| pydantic | 2.14.3 | MIT |
| pydantic-settings | 2.16.2 | MIT |
| pydantic_core | 2.50.4 | MIT |
| pyflakes | 3.4.0 | MIT License |
| PyJWT | 2.15.1 | MIT |
| pypdf | 7.1.0 | BSD-3-Clause |
| pypdfium2 | 5.15.2 | BSD-3-Clause, Apache-2.0, dependency licenses |
| python-dateutil | 4.0.0 | BSD-3-Clause |
| python-docx | 1.2.0 | MIT License |
| python-dotenv | 1.2.4 | BSD-3-Clause |
| python-multipart | 0.0.33 | Apache-2.0 |
| python-pptx | 1.0.2 | MIT License |
| pytz | 2026.6 | MIT License |
| pywin32 | 312 | Python Software Foundation License |
| PyYAML | 6.0.3 | MIT License |
| referencing | 0.37.0 | MIT |
| regex | 2026.11.9 | Apache-2.0 AND CNRI-Python |
| requests | 2.34.2 | Apache Software License |
| rpds-py | 2026.9.1 | MIT |
| soupsieve | 4.1 | MIT |
| sse-starlette | 3.7.0 | BSD-3-Clause |
| starlette | 1.10.0 | BSD-3-Clause |
| tld | 0.13.2 | MPL-1.1 OR GPL-2.0-only OR LGPL-2.1-or-later |
| tqdm | 4.70.1 | MPL-2.0 AND MIT |
| trafilatura | 2.3.1 | Apache-2.0 |
| tree-sitter | 0.27.0 | MIT License |
| tree-sitter-bash | 0.25.1 | MIT License |
| tree-sitter-c | 0.24.2 | MIT License |
| tree-sitter-c-sharp | 0.24.0 | MIT License |
| tree-sitter-cpp | 0.23.4 | MIT License |
| tree-sitter-css | 0.25.0 | MIT |
| tree-sitter-glsl | 0.2.0 | MIT License |
| tree-sitter-go | 0.25.0 | MIT |
| tree-sitter-haskell | 0.24.1 | MIT License |
| tree-sitter-java | 0.23.5 | MIT License |
| tree-sitter-kotlin | 1.1.0 | MIT License |
| tree-sitter-lua | 0.5.0 | MIT |
| tree-sitter-php | 0.25.2 | MIT |
| tree-sitter-ruby | 0.23.1 | MIT License |
| tree-sitter-rust | 0.24.2 | MIT License |
| tree-sitter-scala | 0.26.14 | MIT License |
| tree-sitter-sql | 0.3.13 | MIT License |
| tree-sitter-swift | 0.7.4 | MIT License |
| tree-sitter-typescript | 0.23.2 | MIT License |
| tree-sitter-zig | 1.1.2 | MIT |
| truststore | 0.10.5 | MIT |
| typing-inspection | 0.4.5 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| tzdata | 2026.6 | Apache-2.0 |
| tzlocal | 5.4.5 | MIT |
| urllib3 | 2.8.0 | MIT |
| uvicorn | 0.54.0 | BSD-3-Clause |
| websockets | 17.4 | BSD-3-Clause |
| xlsxwriter | 3.3.1 | BSD-2-Clause |
