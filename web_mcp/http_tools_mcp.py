"""Real HTTP tools for the standard/full agent modes.

This server is deliberately separate from the WebSearch reader: Light mode keeps
the anonymous search/visit pair, while Standard/Fully may send headers, cookies and
bodies, download files and call APIs. URLs are public-only unless allow_private=True.
"""
from __future__ import annotations

import base64
import codecs
import hashlib
import hmac
import ipaddress
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse, urljoin

import requests
from requests.adapters import HTTPAdapter
import urllib3
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
import trafilatura
from bs4 import BeautifulSoup
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
import sys
_AGENT_DIR = Path(__file__).resolve().parent.parent / "agent"
if str(_AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(_AGENT_DIR))
from page_clean import clean_page_text as _clean_page_text, strip_html_noise as _strip_html_noise
from runtime_paths import DATA_ROOT

mcp = FastMCP("VAL HTTP")
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)

METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
# Requests removes Authorization on a cross-origin redirect, but custom API-key/token headers
# survived.  These names are credentials too.
_SECRET_HEADER = re.compile(r'(?i)(?:^|[-_])(?:auth(?:orization|entication)?|token|secret|api[-_]?key|credential|session)(?:$|[-_])')


class _GuardedSession(requests.Session):
    def rebuild_auth(self, prepared_request, response):
        super().rebuild_auth(prepared_request, response)
        try:
            cross_origin = self.should_strip_auth(response.request.url, prepared_request.url)
        except Exception:
            cross_origin = True
        if not cross_origin:
            return
        for name in list(prepared_request.headers):
            if _SECRET_HEADER.search(name):
                prepared_request.headers.pop(name, None)

_REAL_SESSION = requests.Session
_HTTP_LOCAL = threading.local()
_DNS_LOCK = threading.Lock()
_DNS_CACHE: dict[tuple[str, int], tuple[float, bool]] = {}
_DNS_TTL_S = 60.0


class _PublicHTTPConnection(HTTPConnection):
    """The URL check runs before requests resolves again; this checks the real peer as a backstop."""
    def _new_conn(self):
        sock = super()._new_conn()
        try:
            peer = ipaddress.ip_address(sock.getpeername()[0].split('%', 1)[0])
            public = peer.is_global
        except (OSError, ValueError):
            public = False
        if not public:
            sock.close()
            raise urllib3.exceptions.NewConnectionError(self, 'connection to a non-public address is not allowed')
        return sock


class _PublicHTTPSConnection(_PublicHTTPConnection, HTTPSConnection):
    pass


class _PublicHTTPConnectionPool(HTTPConnectionPool):
    ConnectionCls = _PublicHTTPConnection


class _PublicHTTPSConnectionPool(HTTPSConnectionPool):
    ConnectionCls = _PublicHTTPSConnection


class _PublicHTTPAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {'http': _PublicHTTPConnectionPool,
                                                   'https': _PublicHTTPSConnectionPool}


def _http_session(allow_private: bool) -> requests.Session:
    if requests.Session is not _REAL_SESSION:
        session = requests.Session()
        session.trust_env = False
        return session
    sessions = getattr(_HTTP_LOCAL, "sessions", None)
    if sessions is None:
        sessions = {}
        _HTTP_LOCAL.sessions = sessions
    key = bool(allow_private)
    session = sessions.get(key)
    if session is None:
        session = _GuardedSession()
        # Environment proxies would replace the direct connection guarded by _PublicHTTPAdapter,
        # and .netrc would silently attach credentials to public requests.
        session.trust_env = False
        adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16) if allow_private else _PublicHTTPAdapter(pool_connections=16, pool_maxsize=16)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        sessions[key] = session
    session.cookies.clear()
    return session


def _web_access(access_key, workspace, allow_private):
    """Validate the signed chat ticket and the Full-PC key; return (full_access, policy)."""
    expected = os.environ.get('STRATA_PC_ACCESS_KEY', '')
    full_access = bool(expected and isinstance(access_key, str) and hmac.compare_digest(access_key, expected))
    policy = None
    if workspace is not None:
        if not expected or not isinstance(workspace, dict) or not isinstance(workspace.get('signature'), str):
            raise PermissionError('Unauthorized conversation workspace.')
        from access_policy import AccessPolicy, workspace_signature
        chat_id = workspace.get('id')
        if not hmac.compare_digest(workspace['signature'], workspace_signature(expected, chat_id)):
            raise PermissionError('Unauthorized conversation workspace.')
        from projects import PROJECTS
        policy = PROJECTS.workspace(AccessPolicy(), chat_id)
    if allow_private and not full_access:
        raise PermissionError('allow_private=true requires Full-PC access; this argument cannot expand permissions.')
    return full_access, policy


def _workspace_file(value, policy, full_access, field):
    if value is None:
        return None
    if policy is None:
        raise ValueError(f'{field} requires a signed conversation workspace.')
    return str(policy.path(value, full_access, field))


def _url(value: str, allow_private: bool) -> str:
    parsed = urlparse(str(value or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Valid http/https URL is required (got {str(value or '')[:120]!r}; include https://).")
    if parsed.username or parsed.password:
        raise ValueError("Credentials inside the URL are not allowed.")
    if not allow_private:
        host = parsed.hostname.lower()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        cache_key = (host, port)
        now = time.monotonic()
        cached_public = None
        with _DNS_LOCK:
            entry = _DNS_CACHE.get(cache_key)
            if entry and entry[0] > now:
                cached_public = entry[1]
            elif entry:
                _DNS_CACHE.pop(cache_key, None)
        if cached_public is False:
            raise ValueError("Only public URLs are allowed; pass allow_private=true for localhost/LAN (requires Full-PC access).")
        if cached_public is None:
            import ipaddress
            import socket
            try:
                addresses = socket.getaddrinfo(parsed.hostname, port)
            except OSError:
                # The bare "[Errno 11001] getaddrinfo failed" did not say what was wrong.
                raise ValueError(f"Could not find the host {parsed.hostname}: the domain does not exist, is misspelled, "
                                 "or there is no internet connection.") from None
            is_public = bool(addresses) and all(ipaddress.ip_address(item[4][0]).is_global for item in addresses)
            with _DNS_LOCK:
                if len(_DNS_CACHE) >= 128:
                    _DNS_CACHE.clear()
                _DNS_CACHE[cache_key] = (now + _DNS_TTL_S, is_public)
            if not is_public:
                raise ValueError("Only public URLs are allowed; pass allow_private=true for localhost/LAN (requires Full-PC access).")
    return parsed.geturl()


def _redirect_guard(allow_private):
    def check(response,*args,**kwargs):
        location=response.headers.get('Location')
        if location and response.is_redirect:_url(urljoin(response.url,location),allow_private)
        return response
    return check


def _fallback_name(url: str, default: str = "download.bin") -> str:
    raw_name = Path(urlparse(url).path).name or default
    clean = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in raw_name)[:160].strip("._")
    return clean or default


def _is_text_response(raw: bytes, content_type: str) -> bool:
    ct = (content_type or "").lower()
    if ct.startswith("text/") or any(token in ct for token in ("json", "xml", "javascript", "x-www-form-urlencoded")):
        return True
    if ct or not raw:
        return False
    sample = raw[:4096]
    if any(b < 9 or (13 < b < 32) for b in sample):
        return False
    try:
        sample.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def _target(value: str | None, fallback: str, root: str | None = None) -> Path:
    root = Path(root) if root else DATA_ROOT / "downloads"
    root.mkdir(parents=True, exist_ok=True)
    if value:
        path = Path(str(value)).expanduser()
        if not path.is_absolute():
            path = root / path
    else:
        path = root / fallback
    path = path.resolve()
    import core_lock
    core_lock.check_write(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _server_gate_hint(status: int, final_url: str, content_type: str, body_text: str) -> dict | None:
    lower_url = (final_url or "").lower()
    head = (body_text or "")[:6000].lower()
    full_len = len(body_text or "")
    if full_len < 4000 and any(p in head for p in (
        "no search results found",
        "only supports queries in the english language",
        "did not match any documents",
        "no results found for",
    )):
        return {"empty_results": True}
    reason = None
    gate_kind = "hard"
    if status == 418 or "home-error/418" in lower_url:
        reason = "Server returned anti-bot HTTP 418."
    elif "/sorry/" in lower_url or "sorry/index" in lower_url or ((full_len < 4000 or "google." in lower_url) and ("unusual traffic" in head or "detected unusual" in head)):
        reason = "Server flagged automated traffic (/sorry/ unusual traffic gate)."
    elif "challenge-platform" in lower_url or "challenge-platform" in head or "cf-challenge" in head or (full_len < 25000 and ("checking your browser" in head or "verifying your browser" in head or "verifying you are human" in head or "performing security verification" in head or "enable javascript and cookies to continue" in head or ("just a moment" in head and ("cloudflare" in head or "ray id" in head or "verify" in head or full_len < 15000)))):
        reason = "Server presented a Cloudflare / JavaScript challenge gate."
    elif full_len < 2500 and (("wait a moment" in head and any(k in head for k in ("bot activity", "please wait", "before proceeding", "checking"))) or ("enable javascript" in head and any(k in head for k in ("proceed", "continue", "challenge", "browser", "cookies")))):
        reason = "Server presented an anti-bot interstitial wait/JS gate instead of content."
        gate_kind = "interstitial"
    elif "altcha" in head or "javascript is required to complete this challenge" in head or (full_len < 2500 and ("verify you are human" in head or "robot or human" in head or "pardon our interruption" in head)) or ("captcha" in head and full_len < 40000):
        reason = "Server returned a CAPTCHA or JavaScript challenge that HTTP clients cannot complete."
    elif "google." in lower_url and "/search" in lower_url and ("/httpservice/retry/enablejs" in head or ("google search" in head and full_len < 120000 and "<body" in head)):
        reason = "Google Search returned a JS-only shell without static results."
    elif status in (403, 429) and any(k in head for k in ("cloudflare", "cf-ray", "datadome", "perimeterx", "captcha", "access denied", "challenge", "bot", "robot", "automated")):
        reason = f"Server blocked automated HTTP access (HTTP {status})."
    if not reason:
        return None
    suggestion = (
        "Server returned a temporary wait/JS interstitial instead of content; suggest the user open it in a visible browser."
        if gate_kind == "interstitial"
        else "This site blocked automated HTTP access on the server side; suggest the user open it in a visible browser or use an enabled API/search alternative."
    )
    return {
        "server_blocked": True,
        "gate_kind": gate_kind,
        "blocked_reason": reason,
        "alternatives": [
            "search__web_search for programmatic web search",
            "pc__browser for interactive search/browsing in the visible browser",
            "Public JSON/REST APIs (e.g. Wikipedia/GitHub APIs) via web__http_request",
        ],
        "user_suggestion": suggestion,
    }


def _response_encoding(content_type: str, encoding: str | None) -> str:
    if encoding and "charset=" in (content_type or "").lower():
        try:
            codecs.lookup(encoding)
            return encoding
        except LookupError:
            return "utf-8"
    return "utf-8"


def _decode_text(raw: bytes, content_type: str, encoding: str | None, page_url: str = "") -> str:
    text = raw.decode(_response_encoding(content_type, encoding), errors="replace")
    ct = (content_type or "").lower()
    if "html" not in ct and not raw.lstrip()[:64].lower().startswith((b"<!doctype html", b"<html")):
        return text
    extracted = trafilatura.extract(raw, url=page_url or None, output_format="markdown", include_links=True, include_tables=True)
    if extracted:
        return _clean_page_text(extracted, page_url=page_url)
    soup = BeautifulSoup(text, "html.parser")
    _strip_html_noise(soup)
    return _clean_page_text(soup.get_text("\n", strip=True), page_url=page_url)


def _build_headers(headers: dict | None, default_accept: str = "*/*") -> dict[str, str]:
    request_headers = {"User-Agent": UA, "Accept": default_accept}
    if isinstance(headers, dict):
        for key, value in headers.items():
            if isinstance(key, str) and isinstance(value, str) and not any(c in key or c in value for c in "\r\n"):
                request_headers[key] = value
    return request_headers


def _cookie_header(cookies: dict | None) -> str:
    if not isinstance(cookies, dict):
        return ''
    pairs = []
    for name, value in cookies.items():
        name = str(name)
        value = str(value)
        if not name or any(char in name for char in ';\r\n=') or any(char in value for char in ';\r\n'):
            raise ValueError('Cookies must be simple name/value strings without separators or newlines.')
        pairs.append(name + '=' + value)
    return '; '.join(pairs)


@mcp.tool(annotations=WRITE)
def http_request(url: str, method: str = "GET", headers: dict | None = None,
                 body: str | dict | list | None = None, body_base64: str | None = None,
                 cookies: dict | None = None, timeout: int = 60,
                 max_bytes: int = 10_000_000, allow_redirects: bool = True,
                 allow_private: bool = False,
                 format: Literal["auto", "text", "markdown", "readability", "json", "base64"] = "auto",
                 extract: Literal["readability", "markdown", "text"] | None = None,
                 save_path: str | None = None, download_dir: str | None = None,
                 pc_access_key: str = "", pc_workspace: dict | None = None) -> str:
    """Fetch one known URL or call an API directly. Not a web search engine: for a web search use the dedicated search tool or the visible browser, not this tool. It does not execute page JavaScript. Returns status, headers, size and extracted/raw text, or a saved path. Truncates cleanly at max_bytes when reading. format=auto|text|markdown|readability|json|base64; extract=readability."""
    method = str(method or "GET").upper()
    if method not in METHODS:
        raise ValueError("Unsupported HTTP method.")
    fmt = str(format or "auto").strip().lower()
    if fmt not in ("auto", "text", "markdown", "readability", "json", "base64"):
        raise ValueError("Unsupported format; use auto, text, markdown, readability, json or base64.")
    ext = str(extract or "").strip().lower()
    if ext and ext not in ("readability", "markdown", "text"):
        raise ValueError("Unsupported extract mode; use readability, markdown or text.")
    timeout = max(1, min(int(timeout), 300))
    max_bytes = max(1024, min(int(max_bytes), 100_000_000))
    request_headers = _build_headers(headers)
    cookie_header = _cookie_header(cookies)
    if cookie_header:
        # Send the explicit cookies once.  requests drops a Cookie header when it follows a
        # redirect and re-prepares cookies from the jar; putting them in the header keeps them from
        # following a 302 to another host.
        request_headers = {key: value for key, value in request_headers.items() if key.lower() != 'cookie'}
        request_headers['Cookie'] = cookie_header
    payload: bytes | None
    if body_base64:
        payload = base64.b64decode(body_base64, validate=True)
    elif isinstance(body, (dict, list)):
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        if not any(k.lower() == "content-type" for k in request_headers):
            request_headers["Content-Type"] = "application/json"
    elif body is not None:
        payload = str(body).encode("utf-8")
    else:
        payload = None
    full_access, policy = _web_access(pc_access_key, pc_workspace, allow_private)
    save_path = _workspace_file(save_path, policy, full_access, 'save_path')
    download_dir = _workspace_file(download_dir, policy, full_access, 'download_dir')
    target = _url(url, allow_private)
    session = _http_session(allow_private)
    req_hooks = {"response": [_redirect_guard(allow_private)]} if allow_redirects else None
    with session.request(method, target, headers=request_headers, data=payload,
                         timeout=(min(5, timeout), timeout), stream=True,
                         allow_redirects=bool(allow_redirects), hooks=req_hooks) as response:
            content_type = response.headers.get("Content-Type", "")
            chunks = bytearray()
            byte_truncated = False
            for chunk in response.iter_content(65536):
                if not chunk:
                    continue
                chunks.extend(chunk)
                if len(chunks) > max_bytes:
                    byte_truncated = True
                    break
            raw = bytes(chunks[:max_bytes])
            saved = None
            text_like = _is_text_response(raw, content_type)
            if save_path:
                if byte_truncated:
                    raise ValueError(f"Response exceeded {max_bytes} bytes before save; use web__download (if enabled) or increase max_bytes up to 100000000.")
                destination = _target(save_path, _fallback_name(response.url, "response.bin"), download_dir)
                destination.write_bytes(raw)
                saved = str(destination)
            elif fmt == "auto" and not ext and not text_like:
                if byte_truncated:
                    raise ValueError(f"Binary response exceeded {max_bytes} bytes before auto-save; use web__download (if enabled) or increase max_bytes up to 100000000.")
                destination = _target(None, _fallback_name(response.url, "response.bin"), download_dir)
                destination.write_bytes(raw)
                saved = str(destination)
            text = ""
            enc = _response_encoding(content_type, response.encoding)
            if not saved:
                if fmt == "base64":
                    text = base64.b64encode(raw).decode("ascii")
                elif fmt == "json" or ("json" in content_type.lower() and fmt == "auto" and not ext):
                    text = raw.decode(enc, errors="replace")
                elif text_like or ext or fmt in ("text", "readability", "markdown"):
                    if ext in ("readability", "markdown") or (not ext and fmt in ("auto", "markdown", "readability")):
                        text = _decode_text(raw, content_type, enc, page_url=response.url)
                        if not text and byte_truncated:
                            text = raw.decode(enc, errors="replace")
                    else:
                        text = raw.decode(enc, errors="replace")
            payload_out = {
                "ok": 200 <= response.status_code < 400,
                "status": response.status_code,
                "url": response.url,
                "content_type": content_type,
                "bytes": len(raw),
                "saved_path": saved,
                "sha256": hashlib.sha256(raw).hexdigest() if saved else None,
                "text": text[:200_000],
                "truncated": byte_truncated or len(text) > 200_000,
                "headers": {key: response.headers.get(key) for key in
                            ("content-type", "content-length", "location", "last-modified", "etag")
                            if response.headers.get(key)},
            }
            if not saved:
                gate = _server_gate_hint(response.status_code, response.url, content_type,
                                         text or raw.decode(enc, errors="replace"))
                if gate:
                    payload_out.update(gate)
            return json.dumps(payload_out, ensure_ascii=False)


@mcp.tool(annotations=WRITE)
def download(url: str, path: str | None = None, headers: dict | None = None,
             timeout: int = 300, max_bytes: int = 536_870_912, allow_private: bool = False,
             pc_access_key: str = "", pc_workspace: dict | None = None) -> str:
    """Download a URL to disk (data/downloads by default) and return path, bytes and sha256."""
    full_access, policy = _web_access(pc_access_key, pc_workspace, allow_private)
    path = _workspace_file(path, policy, full_access, 'path')
    target = _url(url, allow_private)
    timeout = max(1, min(int(timeout), 1800))
    max_bytes = max(1024, min(int(max_bytes), 2_000_000_000))
    destination = _target(path, _fallback_name(target))
    import core_lock
    core_lock.check_write(destination)   # a download cannot overwrite V-Agent's own MCP files either
    digest = hashlib.sha256()
    total = 0
    request_headers = _build_headers(headers)
    session = _http_session(allow_private)
    req_hooks = {"response": [_redirect_guard(allow_private)]}
    temporary = None
    try:
        with session.get(target, headers=request_headers, timeout=(min(8, timeout), timeout), stream=True, hooks=req_hooks) as response:
            response.raise_for_status()
            with tempfile.NamedTemporaryFile(mode="wb",dir=destination.parent,prefix="."+destination.name+".",suffix=".part",delete=False) as output:
                temporary=Path(output.name)
                for chunk in response.iter_content(1024 * 1024):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError(f"Download exceeded {max_bytes} bytes and was cancelled.")
                    digest.update(chunk)
                    output.write(chunk)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary,destination)
            temporary=None
        return json.dumps({"ok": True, "path": str(destination), "bytes": total,
                           "sha256": digest.hexdigest(), "content_type": response.headers.get("Content-Type", "")},
                          ensure_ascii=False)
    except Exception:
        try:
            if temporary is not None:temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise


if __name__ == "__main__":
    mcp.run()
