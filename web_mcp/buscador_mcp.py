"""web_search and web_visit: text search (busqueda_local) and reading public pages and documents."""
import codecs
import ipaddress
import json
import socket
import re
import hashlib
import pathlib
import sys
import threading
from collections import OrderedDict
from urllib.parse import urljoin, urlparse

_AGENT_DIR = pathlib.Path(__file__).resolve().parent.parent / 'agent'
if str(_AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(_AGENT_DIR))

import requests
import trafilatura
import urllib3
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from requests.adapters import HTTPAdapter
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from mcp_options import options
from doc_extractor import SUPPORTED_EXTENSIONS as _DOC_EXTS, extract_bytes as _extract_doc_bytes, infer_extension as _infer_doc_ext
from page_clean import clean_page_text as _clean_page_text, strip_html_noise as _strip_html_noise
from busqueda_local import search, relevant_sections

mcp = FastMCP('WebSearch')
read_only = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True)

# Immutable page snapshots keep continuation offsets stable if the site changes.
PAGE_PART_CHARS = 6000
MAX_PAGE_BYTES = 8 * 1024 * 1024
MAX_DOC_BYTES = 24 * 1024 * 1024
_pages = OrderedDict()
_pages_lock = threading.Lock()
_REAL_SESSION = requests.Session
_http_local = threading.local()


class _PublicHTTPConnection(HTTPConnection):
    """Refuse a socket whose actual peer is private/loopback, even after DNS rebinding."""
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


def _http_session():
    if requests.Session is not _REAL_SESSION:
        session = requests.Session()
        session.trust_env = False
        if hasattr(session, 'headers') and hasattr(session.headers, 'update'):
            session.headers.update(BROWSER_HEADERS)
        return session
    session = getattr(_http_local, 'session', None)
    if session is None:
        session = requests.Session()
        session.trust_env = False
        adapter = _PublicHTTPAdapter(pool_connections=16, pool_maxsize=16)
        session.mount('http://', adapter)
        session.mount('https://', adapter)
        session.headers.update(BROWSER_HEADERS)
        _http_local.session = session
    return session

def validate_public_url(url):
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError(f'A public http/https URL without credentials is required (got {str(url)[:120]!r}).')
    try:
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == 'https' else 80))
    except OSError:
        # The bare "[Errno 11001] getaddrinfo failed" did not say what was wrong.
        raise ValueError(f'Could not find the host {parsed.hostname}: the domain does not exist, is misspelled, '
                         'or there is no internet connection.') from None
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError('Only public internet pages are allowed.')

BROWSER_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.9',
    'Sec-Fetch-Dest': 'document',
    'Sec-Fetch-Mode': 'navigate',
    'Sec-Fetch-Site': 'none',
}

def hf_public_profile(url):
    """Public profile counts, never CLI authentication or local credentials."""
    parsed = urlparse(url)
    handle = parsed.path.strip('/')
    if parsed.netloc.lower() != 'huggingface.co' or parsed.scheme != 'https' or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,95}', handle):
        return ''
    endpoint = f'https://huggingface.co/api/users/{handle}/overview'
    try:
        with requests.Session() as public:
            public.trust_env = False
            with public.get(endpoint, timeout=(4, 6), stream=True, allow_redirects=False) as response:
                if response.status_code != 200:
                    return ''
                raw = response.raw.read(65537, decode_content=True)
            if len(raw) > 65536:
                return ''
            data = json.loads(raw)
        if not isinstance(data, dict) or str(data.get('user', '')).casefold() != handle.casefold():
            return ''
        fields = {'numFollowers': 'followers', 'numFollowing': 'following',
                  'numFollowingOrgs': 'following orgs', 'numModels': 'models',
                  'numDatasets': 'datasets', 'numSpaces': 'Spaces'}
        counts = [f'{label}: {data[key]}' for key, label in fields.items()
                  if type(data.get(key)) is int and data[key] >= 0]
        return f"Public profile: {data['user']}\n" + '; '.join(counts) + f'\nSource: {endpoint}' if counts else ''
    except (requests.RequestException, OSError, ValueError):
        return ''


def _accept_language(setting):
    """The language pages are asked in: the one set in the web options, or else the interface's (it used to be
    Spanish for everyone, whatever language V-Agent was in)."""
    if setting != 'auto':
        return setting
    try:
        from app_preferences import AppPreferences
        language = AppPreferences().get()['language']
    except Exception:
        language = 'en'
    return 'en-US,en;q=0.9' if language == 'en' else f'{language},en;q=0.8'


def read_public_page(url, find_in_page=None):
    session = _http_session()
    settings = options('search')
    req_headers = {'Accept-Language': _accept_language(settings['language'])}
    connect_timeout = min(4, settings['timeout'])
    current = url
    for _ in range(10):
        validate_public_url(current)
        with session.get(current, headers=req_headers, timeout=(connect_timeout, settings['timeout']), stream=True, allow_redirects=False) as response:
            if response.is_redirect:
                current = urljoin(current, response.headers['Location'])
                continue
            try:
                response.raise_for_status()
            except requests.HTTPError:
                # "404 Client Error: Not Found for url" read like a tool failure rather than an answer about the page.
                raise ValueError(f'The site answered HTTP {response.status_code} {response.reason or ""} for {current}: the '
                                 'page is missing or refused this request; nothing was read.'.replace('  ', ' ')) from None
            content_type = response.headers.get('Content-Type', '').lower()
            url_path = urlparse(current).path
            doc_ext = _infer_doc_ext(url_path, content_type)
            is_binary_doc = 'html' not in content_type and doc_ext in ('.pdf', '.docx', '.xlsx', '.xlsm', '.pptx', '.odt', '.ods', '.odp', '.epub', '.rtf')
            is_text_like = not content_type or any(t in content_type for t in ('text/', 'html', 'xml', 'json', 'javascript'))
            if not is_binary_doc and not is_text_like and doc_ext not in _DOC_EXTS:
                raise ValueError('Only text/HTML pages or supported documents (PDF, DOCX, XLSX, PPTX, ODF, EPUB, RTF) can be read.')

            max_bytes = MAX_DOC_BYTES if is_binary_doc else MAX_PAGE_BYTES
            chunks = []
            received = 0
            for chunk in response.iter_content(65536):
                received += len(chunk)
                if received > max_bytes:
                    limit_mib = max_bytes // (1024 * 1024)
                    raise ValueError(f'Page exceeds the {limit_mib} MiB reading limit.')
                chunks.append(chunk)

            raw = b''.join(chunks)
            if not is_binary_doc and not content_type:
                sample = raw[:4096]
                if any(b < 9 or (13 < b < 32) for b in sample):
                    raise ValueError('Only text/HTML pages or supported documents (PDF, DOCX, XLSX, PPTX, ODF, EPUB, RTF) can be read.')
            looks_html = 'html' in content_type or raw.lstrip()[:64].lower().startswith((b'<!doctype html', b'<html'))
            if is_binary_doc:
                extracted = _extract_doc_bytes(raw, url_path, content_type)
                text = extracted.get('text', '')
                doc_max = int(options('documents').get('max_chars') or 0)
                if doc_max > 0 and len(text) > doc_max:
                    text = text[:doc_max] + (
                        f"\n\n[Document truncated at documents.max_chars={doc_max} (of {len(text)} chars). "
                        "The user can set documents.max_chars to 0 in MCP Options for unlimited.]"
                    )
            elif looks_html:
                text = trafilatura.extract(raw, url=current, output_format='markdown',
                                           include_links=settings['include_links'], include_tables=settings['include_tables'])
                from bs4 import BeautifulSoup
                page = BeautifulSoup(raw, 'html.parser')
                title = (page.title.get_text(' ', strip=True) if page.title else '')[:200]
                _strip_html_noise(page)
                visible = page.get_text('\n', strip=True)
                # The main-content extractor keeps only the "article": on a short page it dropped the heading and the
                # links (example.com came back as one sentence, without "Example Domain").  A short page is given
                # whole; any page starts with its title.
                if not text or (len(visible) < 4000 and len(text) < 0.6 * len(visible)):
                    text = visible
                text = _clean_page_text(str(text or ''), page_url=current)
                core_title = re.split(r'\s+[-|–—·]\s+', title)[0] if title else ''
                if title and core_title.lower() not in str(text)[:400].lower():
                    text = '# ' + title + '\n\n' + str(text)
            else:
                # requests assumes ISO-8859-1 for text/* without a charset, which garbled UTF-8 (most of the web)
                # in plain text, JSON and source files: only a declared charset is trusted.
                encoding = response.encoding if 'charset=' in content_type else 'utf-8'
                try:
                    codecs.lookup(encoding or 'utf-8')
                except LookupError:
                    encoding = 'utf-8'
                text = raw.decode(encoding or 'utf-8', errors='replace')

            focused = relevant_sections(str(text or ''), find_in_page)
            profile = hf_public_profile(current)
            if profile:
                return profile if not find_in_page else profile + '\n\nPage text (not profile totals):\n' + focused
            return focused
    raise ValueError('Too many redirects.')

@mcp.tool(annotations=read_only)
def web_search(query: str | None = None, url: str | None = None,
               find_in_page: str | None = None, offset: int = 0,
               page_id: str | None = None) -> str:
    """Search the web with the configured provider. Use this first for a web search request. Returns a JSON list with title, link and snippet for each result; use search__web_visit (if enabled) to read chosen URLs."""
    if url:
        return web_visit(url, find_in_page, offset, page_id)
    if not isinstance(query, str) or not query.strip():
        raise ValueError('query must contain a search string.')
    settings=options('search')
    target_region=settings['region']
    # DDGS uses a combined country-language locale. A chosen language selects
    # its supported locale when the selected country has another language.
    language=settings['language']
    if language!='auto' and target_region.rsplit('-',1)[-1]!=language:
        target_region={'en':'us-en','es':'es-es','pt':'br-pt','fr':'fr-fr','de':'de-de','ja':'jp-jp'}.get(language, target_region)
    results = search(query, count=settings['count'], region=target_region,
                     timelimit=settings['timelimit'],
                     strict_errors=True,safesearch=settings['safesearch'],
                     timeout=settings['timeout'],filter_ads=settings['filter_ads'],
                     provider=settings.get('provider', 'exa'))
    # Never turn an error/no results into a fictitious search hit.
    results = [r for r in results if r.get('title') and urlparse(r.get('link', '')).scheme in ('http', 'https')
               and urlparse(r.get('link', '')).hostname]
    return json.dumps(results, ensure_ascii=False, separators=(',', ':'))

@mcp.tool(annotations=read_only)
def web_visit(url: str, find_in_page: str | None = None, offset: int = 0,
              page_id: str | None = None) -> str:
    """Read a public URL. Returns content, page_id, next_offset and has_more.
    Continue only as needed: same url/page_id, offset=next_offset. find_in_page focuses keywords.
    """
    if offset < 0:
        raise ValueError('offset must be >= 0.')
    if page_id:
        with _pages_lock:
            snapshot = _pages.get(page_id)
            if snapshot is not None:
                _pages.move_to_end(page_id)
        if snapshot is None:
            raise ValueError('page_id is unavailable or expired. Restart with offset=0 and without page_id.')
        saved_url, saved_focus, text = snapshot
        if saved_url != url or (find_in_page is not None and find_in_page != saved_focus):
            raise ValueError('page_id belongs to another URL or find_in_page filter. Restart without page_id.')
    else:
        text = read_public_page(url, find_in_page)
        if not text.strip():
            raise ValueError('The page returned no readable text.')
        page_id = hashlib.sha256(json.dumps([url, find_in_page, text],
                                           ensure_ascii=False).encode('utf-8')).hexdigest()
        with _pages_lock:
            _pages[page_id] = (url, find_in_page, text)
            _pages.move_to_end(page_id)
            while len(_pages) > 8:
                _pages.popitem(last=False)
    if offset > len(text):
        raise ValueError(f'offset exceeds page length: {len(text)} characters.')
    visit_cfg = options('search')
    visit_tokens = int(visit_cfg['visit_tokens'])
    max_result_chars = int(visit_cfg['max_result_chars'])
    end = len(text) if visit_tokens <= 0 else min(offset + visit_tokens * 4, len(text))
    while True:
        result = json.dumps({
            'url': url, 'page_id': page_id, 'offset': offset,
            'next_offset': end if end < len(text) else None,
            'has_more': end < len(text), 'total_characters': len(text), 'token_budget_approximate': True,
            'content': text[offset:end],
        }, ensure_ascii=False, separators=(',', ':'))
        if max_result_chars <= 0 or len(result) <= max_result_chars:
            return result
        if end - offset <= 1:
            raise ValueError('URL is too long to return a readable chunk.')
        end = offset + (end - offset) // 2

if __name__ == '__main__':
    mcp.run(transport='stdio')
