"""Web search for the web_search tool: Exa neural search first (via its public MCP endpoint),
with Yahoo (Bing index) and Yandex fallbacks via ddgs, caching, cooldown of failing backends,
and find_in_page focus for web_visit."""
from datetime import date, timedelta
import json
from collections import OrderedDict
import os
import re
import threading
import time
import unicodedata
import urllib.request
from urllib.parse import urlparse

_CACHE_LOCK = threading.Lock()
_SEARCH_CACHE = OrderedDict()  # key -> (expires_at, results)
_BACKEND_COOLDOWN = {}         # backend -> monotonic_until
_CACHE_TTL_S = 90.0
_COOLDOWN_S = 120.0

STOPWORDS = set('a al algo ante con como cual cuando de del desde donde el ella en entre es esta este esto la las lo los mas para por que se sin sobre su sus un una unos unas y o the a an of for in on to and or is'.split())
def normalize(value):
    value = unicodedata.normalize('NFKD', str(value or '').lower())
    return ''.join(c for c in value if not unicodedata.combining(c))

def keywords(query):
    return set(re.findall(r'\w+', normalize(query))) - STOPWORDS

def short_snippet(text):
    words = str(text or '').split()
    lines, current = [], ''
    for word in words:
        if current and len(current) + len(word) + 1 > 160:
            lines.append(current)
            current = ''
            if len(lines) == 2:
                break
        current = (current + ' ' + word).strip()
    if len(lines) < 2 and current:
        lines.append(current)
    return '\n'.join(lines)[:321]

def _is_no_results_error(error):
    name = type(error).__name__.lower()
    if 'timeout' in name or 'ratelimit' in name:
        return False
    msg = str(error or '').strip().lower().rstrip('.!')
    return msg in ('no results found', 'no results') or (
        'no results found' in msg and not any(
            token in msg for token in (
                'timeout', 'timed out', 'rate', '403', '429',
                '500', '502', '503', 'connect', 'ssl', 'proxy', 'dns', 'network',
            )
        )
    )


_EXA_MCP_URL = 'https://mcp.exa.ai/mcp'
_REGION_HINTS = {
    'sv-es': ('Spanish', 'El Salvador'),
    'es-es': ('Spanish', 'Spain'),
    'mx-es': ('Spanish', 'Mexico'),
    'ar-es': ('Spanish', 'Argentina'),
    'us-en': ('English', 'United States'),
    'uk-en': ('English', 'United Kingdom'),
    'br-pt': ('Portuguese', 'Brazil'),
    'pt-pt': ('Portuguese', 'Portugal'),
    'fr-fr': ('French', 'France'),
    'de-de': ('German', 'Germany'),
    'jp-jp': ('Japanese', 'Japan'),
}
_TIMELIMIT_DAYS = {'d': 1, 'w': 7, 'm': 30, 'y': 365}


def _exa_objective(query, region=None, timelimit=None):
    parts = [f'Find the most relevant, authoritative pages for: {query}.']
    if timelimit in _TIMELIMIT_DAYS:
        since = (date.today() - timedelta(days=_TIMELIMIT_DAYS[timelimit])).isoformat()
        label = {'d': 'past day', 'w': 'past week', 'm': 'past month', 'y': 'past year'}[timelimit]
        parts.append(f'Prioritize recent results from the {label} (published after {since}).')
    hint = _REGION_HINTS.get((region or '').lower())
    if hint:
        parts.append(f'Prefer {hint[0]} results relevant to {hint[1]} when appropriate.')
    return ' '.join(parts)


def _search_exa(query, count=5, timeout=8, region=None, timelimit=None):
    """Query Exa's public MCP web search endpoint (no API key required) and parse Title/URL/Highlights."""
    payload = json.dumps({
        'jsonrpc': '2.0',
        'id': 1,
        'method': 'tools/call',
        'params': {
            'name': 'web_search_exa',
            'arguments': {
                'query': query,
                'numResults': max(1, min(5 if count is None else int(count), 10)),
                'objective': _exa_objective(query, region=region, timelimit=timelimit),
            },
        },
    }).encode('utf-8')
    req = urllib.request.Request(
        _EXA_MCP_URL,
        data=payload,
        headers={
            'Content-Type': 'application/json',
            'Accept': 'application/json, text/event-stream',
            'User-Agent': 'V-Agent/1.2',
        },
    )
    with urllib.request.urlopen(req, timeout=min(timeout, 8)) as resp:
        body = resp.read().decode('utf-8', 'replace')
    data_line = next((line[5:].strip() for line in body.splitlines() if line.startswith('data:')), body.strip())
    parsed = json.loads(data_line)
    if parsed.get('error'):
        raise RuntimeError(str(parsed['error']))
    content = (parsed.get('result') or {}).get('content') or []
    text = '\n'.join(part.get('text', '') for part in content if isinstance(part, dict) and part.get('type') == 'text')
    if not text.strip():
        return []
    blocks = re.split(r'(?:^|\n)Title:\s*', text.strip())
    rows = []
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        lines = block.splitlines()
        title = lines[0].strip()
        url = ''
        published = ''
        snippet_lines = []
        in_highlights = False
        for line in lines[1:]:
            if line.startswith('URL:'):
                url = line[4:].strip()
                in_highlights = False
            elif line.startswith(('Published:', 'Author:')):
                if line.startswith('Published:'):
                    published = line[10:].strip()
                in_highlights = False
            elif line.startswith(('Highlights:', 'Text:')):
                in_highlights = True
                rest = line.split(':', 1)[1].strip()
                if rest:
                    snippet_lines.append(rest)
            elif in_highlights and line.strip():
                snippet_lines.append(line.strip())
        if title and url:
            rows.append({'title': title, 'href': url, 'body': ' '.join(snippet_lines), 'published': published})
    return rows


def _published_within(rows, timelimit):
    """Exa can only be asked for recent pages, so the time limit is applied here using each page's
    publication date; pages without a readable date are dropped."""
    days = _TIMELIMIT_DAYS.get(timelimit)
    if not days:
        return rows
    cutoff = date.today() - timedelta(days=days)
    kept = []
    for row in rows:
        try:
            published = date.fromisoformat(str(row.get('published') or '')[:10])
        except ValueError:
            continue
        if published >= cutoff:
            kept.append(row)
    return kept


# What each ddgs engine really applies (from each engine's build_payload in ddgs 9.14).
# Yahoo follows the connection's location instead of the region; Yandex applies nothing.
# No engine's content filter is relied on: most refuse automated searches and the ones that answer
# ignore it, so the filter is applied to the results by _content_filter.
_ENGINE_CAPS = {
    'brave': {'region', 'time'},
    'startpage': {'region', 'time'},
    'google': {'region', 'time'},
    'bing': {'region', 'time'},
    'duckduckgo': {'region', 'time'},
    'mojeek': {'region'},
    'yahoo': {'time'},
    'yandex': set(),
}


def _fallback_plan(region_chosen, timelimit):
    """Backends to try after Exa. A time limit is only sent to engines that apply it;
    a chosen region goes first to the engines that apply it."""
    need = {'time'} if timelimit else set()
    pool = [engine for engine in _ENGINE_CAPS if need <= _ENGINE_CAPS[engine]]
    regional = [engine for engine in pool if 'region' in _ENGINE_CAPS[engine]]
    plan = []
    if region_chosen and regional:
        plan.append(','.join(regional))
    plan += [engine for engine in ('yahoo', 'yandex') if engine in pool]
    if not need:
        plan.append('auto')
    elif not region_chosen and regional:
        plan.append(','.join(regional))
    return plan


# Content filter applied to every engine's results. "moderate" removes explicit adult sites and
# titles; "on" (strict) also removes nudity, erotic content and escorts.
_ADULT_HOST = re.compile(r'porn|xxx|xnxx|xvideo|xhamster|hentai|redtube|youporn|eporner|brazzers|onlyfans|'
                         r'chaturbate|stripchat|rule34|nsfw|camsoda|livejasmin|spankbang|tnaflix|horny|fapello|milf')
# Matched against accent-free lowercase text (see normalize).
_ADULT_TEXT = re.compile(r'\b(?:porn\w*|xxx|hentai|nsfw|milfs?|onlyfans|xvideos|xnxx|xhamster|camgirls?|'
                         r'sex\s+(?:videos?|cams?|tapes?|chat)|videos?\s+porno|sexo\s+(?:gratis|en\s+vivo|explicito))\b')
_STRICT_TEXT = re.compile(r'\b(?:sex|sexo|sexy|nudes?|nudity|naked|desnud\w*|erotic\w*|'
                          r'lingerie|lenceria|escorts?|fetish\w*|fetiche\w*|playboy)\b')


def _content_filter(rows, safesearch):
    if safesearch not in ('moderate', 'on'):
        return rows
    kept = []
    for row in rows:
        host = (urlparse(row.get('href') or row.get('url') or '').hostname or '').lower()
        text = normalize(' '.join(str(row.get(key) or '') for key in ('title', 'body', 'snippet')))
        if _ADULT_HOST.search(host) or _ADULT_TEXT.search(text):
            continue
        if safesearch == 'on' and _STRICT_TEXT.search(text + ' ' + host.replace('.', ' ').replace('-', ' ')):
            continue
        kept.append(row)
    return kept


def search(query, count=5, region=None, timelimit=None, filter_list=None, threads=1, strict_errors=False, safesearch='off', timeout=10, filter_ads=True, provider='exa'):
    from ddgs import DDGS
    if not query or not query.strip():
        return []
    if timelimit not in (None, '', 'd', 'w', 'm', 'y'):
        timelimit = None
    count = max(1, min(5 if count is None else int(count), 10))
    provider = str(provider or 'exa').strip().lower()
    # Request a little extra to compensate for filtered advertisements and
    # incomplete entries, without fetching several pages for five results.
    candidates = min(15, count + 3)
    proxies = urllib.request.getproxies()
    proxy = proxies.get('https') or proxies.get('http')

    target_region = region or os.getenv('WEB_SEARCH_REGION', 'wt-wt')
    # Normalizar regiones habituales
    if target_region in ('us-en', 'en-us'):
        target_region = 'us-en'
    elif target_region in ('sv-es', 'es-sv'):
        target_region = 'sv-es'

    raw = []
    seen_links = set()

    def _add_rows(rows):
        for r in rows or []:
            link = r.get('href') or r.get('url') or ''
            if not link or link in seen_links:
                continue
            seen_links.add(link)
            raw.append(r)

    # Real network calls benefit from short caching, cooldown of failing backends,
    # configurable priority provider, and automatic top-up across fallbacks up to `count`.
    is_real_ddgs = getattr(DDGS, '__module__', '').startswith('ddgs')
    cache_key = (query.strip().lower(), count, target_region, timelimit or '', safesearch, bool(filter_ads), provider)
    if is_real_ddgs and not filter_list:
        now = time.monotonic()
        with _CACHE_LOCK:
            cached = _SEARCH_CACHE.get(cache_key)
            if cached and cached[0] > now:
                _SEARCH_CACHE.move_to_end(cache_key)
                return [dict(item) for item in cached[1]]
            elif cached:
                _SEARCH_CACHE.pop(cache_key, None)

    now = time.monotonic()
    # Yahoo fails on 'wt-wt', and engines that split the region into country and language need a real one.
    region_chosen = target_region not in ('', 'wt-wt', None)
    def region_for(backend, reg):
        if backend in ('auto', 'yandex', 'duckduckgo'):
            return reg
        return reg if reg not in ('', 'wt-wt', None) else 'us-en'
    def plan_attempts(chosen, reg, tl=timelimit):
        plan = _fallback_plan(chosen, tl)
        ready = [b for b in plan if _BACKEND_COOLDOWN.get(b, 0) <= now] or plan
        return [(b, region_for(b, reg)) for b in ready]
    yahoo_region = region_for('yahoo', target_region)
    if is_real_ddgs:
        attempts = plan_attempts(region_chosen, target_region, timelimit)
    else:
        attempts = [
            ('yahoo', yahoo_region),
            ('auto', target_region),
        ]

    failures = []
    completed = False
    def usable(rows):
        seen=set();out=[]
        for result in rows or []:
            if not isinstance(result,dict):continue
            link=result.get('href') or result.get('url') or ''
            parsed=urlparse(link)
            if not result.get('title') or parsed.scheme not in ('http','https') or not parsed.hostname or link in seen:continue
            if filter_ads and (result.get('is_ad') or result.get('sponsored') or result.get('is_sponsored') or
                parsed.hostname.lower() in ('ad.doubleclick.net','googleadservices.com','www.googleadservices.com')):continue
            seen.add(link);out.append(result)
        return _content_filter(out, safesearch)

    def _supports_time(backend_choice):
        if backend_choice == 'auto' or ',' in backend_choice:
            return True
        return 'time' in _ENGINE_CAPS.get(backend_choice, set())

    def _call_one(search_query, backend_choice, reg, per_timeout, worker_threads, max_res=None, tl=timelimit):
        with DDGS(proxy=proxy, timeout=per_timeout) as client:
            client.threads = worker_threads
            effective_tl = (tl or None) if _supports_time(backend_choice) else None
            kwargs = {
                'safesearch': safesearch,
                'timelimit': effective_tl,
                'max_results': max_res if max_res is not None else candidates
            }
            if backend_choice:
                kwargs['backend'] = backend_choice
            if reg:
                kwargs['region'] = reg
            return usable(client.text(search_query, **kwargs))

    def run_attempts(search_query, pairs, tl=timelimit):
        nonlocal completed
        for backend_choice, reg in pairs:
            if len(raw) >= count:
                return True
            try:
                group = ',' in backend_choice
                per_timeout = min(timeout, 5) if (is_real_ddgs and (group or backend_choice in ('yahoo', 'yandex'))) else timeout
                worker_threads = ((backend_choice.count(',') + 1) if group else 6 if backend_choice == 'auto' else 1) if is_real_ddgs else (threads or 1)
                max_res = count if (is_real_ddgs and safesearch == 'off' and (group or backend_choice == 'auto')) else candidates
                found = _call_one(search_query, backend_choice, reg, per_timeout, worker_threads, max_res=max_res, tl=tl)
                completed = True
                if found:
                    _add_rows(found)
                    if len(raw) >= count:
                        return True
            except Exception as error:
                if _is_no_results_error(error):
                    completed = True
                    continue
                failures.append(f'{backend_choice or "auto"}: {type(error).__name__}: {str(error)[:180]}')
                if is_real_ddgs and backend_choice != 'auto':
                    with _CACHE_LOCK:
                        _BACKEND_COOLDOWN[backend_choice] = time.monotonic() + _COOLDOWN_S
        return len(raw) >= count

    exa_all = []
    def _run_exa():
        nonlocal completed, exa_all
        if not is_real_ddgs or _BACKEND_COOLDOWN.get('exa', 0) > now:
            return
        try:
            wide = bool(timelimit) or safesearch != 'off'
            exa_raw = _search_exa(query, count=10 if wide else count, timeout=min(timeout, 8), region=target_region, timelimit=timelimit)
            exa_all = usable(exa_raw)
            exa_fresh = usable(_published_within(exa_raw, timelimit))
            completed = True
            _add_rows(exa_fresh)
        except Exception as error:
            failures.append(f'exa: {type(error).__name__}: {str(error)[:180]}')
            with _CACHE_LOCK:
                _BACKEND_COOLDOWN['exa'] = time.monotonic() + _COOLDOWN_S

    # Priority provider first: Exa (default) or the user-chosen ddgs backend (ignoring unsupported options).
    if is_real_ddgs and provider != 'exa':
        run_attempts(query, [(provider, region_for(provider, target_region))], tl=timelimit)
        if len(raw) < count:
            _run_exa()
    else:
        _run_exa()

    # Top up from fallback engines until we reach the user's requested `count`.
    if len(raw) < count:
        rest = [(b, reg) for b, reg in attempts if b != provider] if is_real_ddgs else attempts
        run_attempts(query, rest, tl=timelimit)

    # If a strict timelimit left fewer than `count` results (e.g. evergreen topic or undated pages),
    # top up with relevant undated Exa hits and fallbacks without the time filter.
    if len(raw) < count and timelimit:
        if exa_all:
            _add_rows(exa_all)
        if len(raw) < count and is_real_ddgs:
            run_attempts(query, plan_attempts(region_chosen, target_region, None), tl=None)

    if (len(raw) < count if is_real_ddgs else not raw) and completed:
        relaxed = ' '.join(re.sub(r'["“”]+', ' ', query).split())
        if relaxed and relaxed != query.strip():
            run_attempts(relaxed, attempts, tl=timelimit)
        else:
            relaxed = query.strip()
        if len(raw) < count and target_region and target_region != 'wt-wt':
            run_attempts(relaxed or query, plan_attempts(False, 'wt-wt', None) if is_real_ddgs else [('auto', 'wt-wt')], tl=None)

    if strict_errors and not completed:
        summary = '; '.join(list(dict.fromkeys(failures))[:3])
        raise RuntimeError(f'Server-side search backends did not respond ({summary}). Use another enabled web/browser tool or suggest the user search directly in the browser.')

    if filter_list and raw:
        try:
            from open_webui.retrieval.web.main import get_filtered_results
            raw = get_filtered_results(raw, filter_list)
        except Exception:
            pass

    # Preserve search-engine ordering. No country-specific boosts.
    selected = raw[:count] if raw else []

    out = [{'title': r.get('title', ''), 'link': r.get('href') or r.get('url') or '',
            'snippet': short_snippet(r.get('body') or r.get('snippet') or '')} for r in selected]
    if is_real_ddgs and out and not filter_list:
        with _CACHE_LOCK:
            _SEARCH_CACHE[cache_key] = (time.monotonic() + _CACHE_TTL_S, [dict(item) for item in out])
            _SEARCH_CACHE.move_to_end(cache_key)
            while len(_SEARCH_CACHE) > 64:
                _SEARCH_CACHE.popitem(last=False)
    return out

def relevant_sections(text, find_in_page):
    if not find_in_page or not str(find_in_page).strip():
        return text
    terms = keywords(find_in_page)
    phrase = normalize(find_in_page).strip()
    paragraphs = re.split(r'\n\s*\n', text)
    selected = set()
    for i, paragraph in enumerate(paragraphs):
        normalized = normalize(paragraph)
        if (phrase and phrase in normalized) or terms & keywords(paragraph):
            selected.update(range(max(0, i - 1), min(len(paragraphs), i + 2)))
    if not selected:
        # A filter that silently returned the whole page spent the whole context budget. Say
        # it found nothing and keep only the opening, which is where headings and intros live.
        head = '\n\n'.join(paragraphs[:3]).strip()
        return '[No matches found for find_in_page. Showing the start of the page.]\n\n' + head
    # Only the relevant paragraphs and their neighbours: the rest was never asked for and
    # made find_in_page behave like no filter at all.
    return '\n\n'.join(paragraphs[i] for i in sorted(selected))
