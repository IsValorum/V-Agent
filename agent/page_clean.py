"""General, site-agnostic cleaning rules for web pages read by models.

Shared across search__web_visit, web__http_request, pc__browser, and autobrowser
so every page-visiting tool strips web chrome, tracking parameters, invisible
markup, empty tables/headings, and boilerplate without touching real content or
code blocks.
"""
from __future__ import annotations

import base64
import re
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse, urlunparse

TRACKING_PARAMS = frozenset({
    'fbclid', 'gclid', 'msclkid', 'mc_eid', 'cvid', 'rdr', 'rdrig',
    'ved', 'ei', 'sa', 'opi', 'sca_esv', 'pq', 'sc', 'sk', 'sp', 'lq', 'form',
    'qs', 'pc', 'ghsh', 'ghacc', 'ghpl', 'sei', 'bih', 'biw', 'rlz', 'sclient',
    'gs_lcrp', 'gs_lp', 'oq', 'aqs', 'sourceid', 'ie', 'oe', 'at', 'origin', 'referrer',
    'ref_src', 'ref_url', 'spm', 'igsh', 'sxsrf', 'fbs', 'uact', 'iflsig', 'cshid', 'dpr',
    'redig', 'towww', 'adlt', 'atb', 'va', 'hps',
})

_ZERO_WIDTH_RE = re.compile(r'[\u200b\u200c\u200d\ufeff\u00ad]')
_SUP_CITE_RE = re.compile(r'<sup\b[^>]*>.*?</sup>', re.IGNORECASE | re.DOTALL)
_BR_TAG_RE = re.compile(r'<br\s*/?>', re.IGNORECASE)
_MD_DATA_IMG_RE = re.compile(r'!\[[^\]]*\]\(\s*(?:data:|javascript:)[^)]*\)', re.IGNORECASE)
_MD_EMPTY_IMG_RE = re.compile(r'!\[\s*\]\(\s*[^)]*\)')
_MD_LINK_RE = re.compile(r'(!?)\[([^\[\]\n]*)\]\((?:<([^>\n]+)>|([^)\s\n]+))\)')
_EDIT_BRACKET_RE = re.compile(r'(?:\\?\[\s*(?:edit|editar|editar datos en wikidata)\s*\\?\]|\\\[\s*\\\])', re.IGNORECASE)
_GLUED_EDIT_RE = re.compile(r'(?<=[A-Za-zÁÉÍÓÚáéíóúÑñÜü\)])(?:editar|edit)$')
_GLUED_SERP_TAIL_RE = re.compile(r'(?:Traducir este resultado|Translate this page|M[aá]s informaci[oó]n)$', re.IGNORECASE)
_INLINE_CITE_NUM_RE = re.compile(r'(?:\\?\[\d{1,3}\\?\]){1,6}')
_NOT_FOUND_RE = re.compile(
    r'(?:^|\b)(?:p[aá]gina no encontrada|page not found|404\s*[-–—:]?\s*(?:not found|error|p[aá]gina no encontrada)|'
    r'no se ha encontrado esta p[aá]gina|this page (?:does not|doesn[\'’]t) exist|content not found)(?:\b|$)',
    re.IGNORECASE,
)
_WIKI_TAIL_SECTION_RE = re.compile(
    r'^(?:#{1,6}\s+)?(?:referencias|references|notas y referencias|notes and references|'
    r'enlaces externos|external links|bibliograf[ií]a|control de autoridades|authority control|'
    r'proyectos wikimedia|categor[ií]as|categories)\s*$',
    re.IGNORECASE,
)
_NEWS_JUNK_LINE_RE = re.compile(
    r'^(?:leer m[aá]s\b.*|mostrar m[aá]s|este contenido fue publicado en|participa con un comentario|'
    r'compartir art[ií]culo completo|related content|art[ií]culos relacionados|noticias relacionadas|'
    r'pol[ií]tica de privacidad|pol[ií]tica de cookies|aviso legal|personaliza tus cookies|'
    r'pr[oó]xima|siguiente|anterior|ver m[aá]s noticias|te puede interesar|m[aá]s le[ií]das)$',
    re.IGNORECASE,
)
_EMPTY_HEADING_RE = re.compile(r'^#{1,6}\s*$')
_EMPTY_TABLE_ROW_RE = re.compile(r'^\|\s*(?:\|\s*)+$')
_FENCE_RE = re.compile(r'^\s*(`{3,}|~{3,})')

_BOILERPLATE_LINE_RE = re.compile(
    r'^(?:'
    r'skip to (?:main )?content|skip to navigation|jump to (?:main )?content|jump to navigation|'
    r'ir al contenido|saltar al contenido|back to top|volver arriba|'
    r'accessibility feedback|comentarios de accesibilidad|'
    r'open menu|close menu|toggle navigation|abrir men[uú]|cerrar men[uú]|'
    r'ocultar contenidos|ocultar apariencia|alternar subsecci[oó]n .*|'
    r'advertisement|publicidad|sponsored|patrocinado|skip ad|saltar anuncio|'
    r'loading\.{0,3}|cargando\.{0,3}|'
    r'share|compartir|share on (?:facebook|x|twitter|linkedin|whatsapp|reddit|email)|'
    r'compartir en (?:facebook|x|twitter|linkedin|whatsapp|reddit)|'
    r'copy link|copiar enlace|copiar al portapapeles|copy to clipboard|print(?: this page)?|'
    r'accept all cookies|reject all cookies|cookie settings|manage cookies|manage preferences|'
    r'aceptar todas las cookies|rechazar todas las cookies|configuraci[oó]n de cookies|preferencias de cookies|'
    r'me gusta|no me gusta|positive feedback|negative feedback|descartar promoci[oó]n|'
    r'traducir este resultado|traducir esta p[aá]gina|translate this page|'
    r'traducido por google.*|translated by google.*|ver original(?:\s*\([^)]*\))?|'
    r'falta\(n\):.*|missing:.*|resultados web|web results|r[eé]sultats web|m[aá]s preguntas|people also ask|ver m[aá]s|'
    r'm[aá]s resultados de .*|more results from .*|'
    r'preguntas relacionadas|b[uú]squedas relacionadas|related searches|tambi[eé]n se busc[oó]|'
    r'explorar m[aá]s|explore more|ver todo|see all|recompensas|b[uú]squeda segura.*|safe ?search.*|'
    r'cualquier momento|any time|todas las regiones|all regions|asistente de b[uú]squeda|'
    r'privacidad, simplificada|privacy, simplified|solo mostrar resultados de este sitio|'
    r'ver resultados solo de .*|only show results from .*|'
    r'buscar con la voz|buscar con una imagen|'
    r'escanea el c[oó]digo qr.*|rewards|m[aá]s tarde|·|'
    r'\\?\[|\\?\]|\\?\[\s*\\?\]'
    r')$',
    re.IGNORECASE,
)

_HTML_NOISE_TAGS = (
    'script', 'style', 'noscript', 'svg', 'template', 'iframe',
    'canvas', 'audio', 'video', 'object', 'embed', 'nav', 'footer', 'aside',
)
_HTML_NOISE_ATTR_RE = re.compile(
    r'(?:^|[-_\s])(?:cookie[-_]?banner|cookie[-_]?consent|consent[-_]?banner|gdpr[-_]?banner|'
    r'onetrust|cookiebot|social[-_]?share|share[-_]?buttons|newsletter[-_]?signup|'
    r'ad[-_]?slot|ad[-_]?banner|advert(?:isement)?)(?:$|[-_\s])',
    re.IGNORECASE,
)
_HIDDEN_STYLE_RE = re.compile(r'(?:display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\.0+)?(?:\s*;|$))', re.IGNORECASE)


def clean_url(raw: str | None, max_len: int = 180) -> str:
    """Normalize a URL, unwrap known search redirects, and strip tracking parameters."""
    value = str(raw or '').strip()
    if not value:
        return ''
    low = value.lower()
    if low.startswith(('javascript:', 'data:', 'about:', 'blob:')):
        return ''
    try:
        parsed = urlparse(value)
        host = (parsed.hostname or '').lower()

        def target_from(*names: str) -> str:
            query = parse_qs(parsed.query)
            for name in names:
                target_values = query.get(name) or []
                if target_values and target_values[0].startswith(('http://', 'https://')):
                    return target_values[0]
            return ''

        if host.endswith('bing.com') and parsed.path.startswith('/ck/a'):
            u_vals = parse_qs(parsed.query).get('u') or []
            if u_vals and u_vals[0].startswith('a1') and len(u_vals[0]) > 2:
                b64 = u_vals[0][2:].replace('-', '+').replace('_', '/')
                b64 += '=' * ((-len(b64)) % 4)
                decoded = base64.b64decode(b64).decode('utf-8', 'ignore')
                if decoded.lower().startswith(('http://', 'https://')):
                    return clean_url(decoded, max_len=max_len)
            return f'{parsed.scheme}://{parsed.netloc}{parsed.path}'
        if host.endswith('google.com') and parsed.path.rstrip('/') in ('/url', '/goto'):
            target = target_from('q', 'url')
            if target:
                return clean_url(target, max_len=max_len)
            return f'{parsed.scheme}://{parsed.netloc}{parsed.path}'
        if host.endswith('google.com') and parsed.path.startswith('/sorry/'):
            return f'{parsed.scheme}://{parsed.netloc}{parsed.path}'
        if host.endswith('duckduckgo.com') and parsed.path.startswith('/l/'):
            target = target_from('uddg')
            if target:
                return clean_url(target, max_len=max_len)

        kept = [
            (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
            if k.lower() not in TRACKING_PARAMS and not k.lower().startswith(('utm_', 'wmf_'))
        ]
        cleaned = urlunparse(parsed._replace(query=urlencode(kept, doseq=True)))
        return cleaned[:max_len]
    except Exception:
        return value[:max_len]


def strip_html_noise(soup) -> None:
    """Remove invisible, non-content, and boilerplate nodes from a BeautifulSoup tree in-place."""
    from bs4 import Comment
    for comment in soup.find_all(string=lambda s: isinstance(s, Comment)):
        comment.extract()
    for tag in soup(_HTML_NOISE_TAGS):
        tag.decompose()
    for el in list(soup.find_all(True)):
        if el.attrs is None:
            continue
        if el.name in ('html', 'body', 'main', 'article'):
            continue
        if el.has_attr('hidden') or el.has_attr('inert') or str(el.get('aria-hidden', '')).lower() == 'true':
            el.decompose()
            continue
        style = str(el.get('style') or '')
        if style and _HIDDEN_STYLE_RE.search(style):
            el.decompose()
            continue
        ident = ' '.join(
            [str(el.get('id') or '')]
            + ([str(c) for c in el.get('class')] if isinstance(el.get('class'), list) else [str(el.get('class') or '')])
        ).strip()
        if ident and _HTML_NOISE_ATTR_RE.search(ident):
            el.decompose()


def _same_page(page_url: str, href: str) -> bool:
    if href.startswith('#'):
        return True
    if not page_url:
        return False
    try:
        p1 = urlparse(page_url)
        p2 = urlparse(href)
        if not p2.netloc:
            return p2.path in ('', p1.path)
        return (
            p1.netloc.lower() == p2.netloc.lower()
            and p1.path.rstrip('/') == p2.path.rstrip('/')
            and bool(p2.fragment)
        )
    except Exception:
        return False


def _clean_md_links_in_line(line: str, page_url: str) -> str:
    def _replace(match: re.Match) -> str:
        bang = match.group(1)
        label = match.group(2).strip()
        raw_href = (match.group(3) or match.group(4) or '').strip()
        if bang:
            cleaned_img = clean_url(raw_href, max_len=240)
            if not cleaned_img:
                return ''
            return f'![{label}]({cleaned_img})' if label else ''
        low_href = raw_href.lower()
        low_label = label.lower()
        if not raw_href or low_href.startswith(('javascript:', 'data:', 'about:')):
            return label
        # Wiki edit/section-edit links and footnote/permalink symbols carry zero informational value.
        if ('action=edit' in low_href and ('redlink=1' in low_href or low_label in ('edit', 'editar', '[edit]', '[editar]'))):
            return '' if low_label in ('edit', 'editar', '[edit]', '[editar]') else label
        if low_label in ('¶', '#', '§') or re.fullmatch(r'\\?\[\d+\\?\]', label):
            return ''
        if '#cite_note' in low_href or '#cite_ref' in low_href:
            return ''
        cleaned = clean_url(raw_href, max_len=240)
        if not cleaned:
            return label
        if _same_page(page_url, cleaned):
            return label
        # Collapse [https://example.com](https://example.com) to avoid doubling the URL.
        if label.rstrip('/').lower() == cleaned.rstrip('/').lower():
            return cleaned
        if ' ' in cleaned or '(' in cleaned or ')' in cleaned:
            return f'[{label}](<{cleaned}>)' if label else cleaned
        return f'[{label}]({cleaned})' if label else cleaned

    return _MD_LINK_RE.sub(_replace, line)


def clean_page_text(text: str | None, page_url: str = '') -> str:
    """Apply universal, code-block-safe cleanup to extracted web page text/markdown."""
    if not text:
        return ''
    s = str(text)
    s = _ZERO_WIDTH_RE.sub('', s).replace('\u00a0', ' ')
    s = _SUP_CITE_RE.sub('', s)
    s = _BR_TAG_RE.sub('\n', s)
    s = _MD_DATA_IMG_RE.sub('', s)
    s = _MD_EMPTY_IMG_RE.sub('', s)

    out_lines: list[str] = []
    in_fence = False
    prev_short = ''
    for raw_line in s.splitlines():
        if _FENCE_RE.match(raw_line):
            in_fence = not in_fence
            prev_short = ''
            out_lines.append(raw_line.rstrip())
            continue
        if in_fence:
            out_lines.append(raw_line.rstrip())
            continue
        line = _clean_md_links_in_line(raw_line, page_url)
        line = _EDIT_BRACKET_RE.sub('', line)
        line = _INLINE_CITE_NUM_RE.sub('', line)
        line = re.sub(r'[ \t]{2,}', ' ', line).strip()
        line = _GLUED_SERP_TAIL_RE.sub('', line).strip()
        if len(line) < 90:
            line = _GLUED_EDIT_RE.sub('', line).strip()
        if not line:
            if out_lines and out_lines[-1] != '':
                out_lines.append('')
            continue
        if _EMPTY_HEADING_RE.match(line) or _EMPTY_TABLE_ROW_RE.match(line):
            continue
        if _BOILERPLATE_LINE_RE.match(line) or _NEWS_JUNK_LINE_RE.match(line):
            continue
        if 'wikipedia.org' in (page_url or '').lower() and _WIKI_TAIL_SECTION_RE.match(line):
            break
        if line == prev_short and len(line) < 90:
            continue
        prev_short = line if len(line) < 90 else ''
        out_lines.append(line)

    result = '\n'.join(out_lines)
    result = re.sub(r'\n{3,}', '\n\n', result).strip()
    return result


def extract_clean_html(html: str | None, page_url: str = '', fallback_text: str = '', title: str = '') -> str:
    """Extract clean article/page content using trafilatura (same engine as WebVisit),
    with 404 short-circuiting and safe fallback for interactive web apps/short pages."""
    head_probe = f"{title}\n{(fallback_text or '')[:320]}"
    if _NOT_FOUND_RE.search(head_probe):
        return 'Page not found (404).'
    extracted = ''
    if html and isinstance(html, str) and len(html.strip()) >= 40:
        try:
            import trafilatura
            extracted = trafilatura.extract(
                html,
                url=page_url or None,
                output_format='markdown',
                include_links=False,
                include_tables=True,
                include_comments=False,
                favor_precision=True,
            ) or ''
        except Exception:
            extracted = ''
    cleaned_fallback = clean_page_text(fallback_text, page_url=page_url)
    if extracted:
        cleaned_ext = clean_page_text(extracted, page_url=page_url)
        # On short pages or web apps where trafilatura drops almost everything, keep the cleaned DOM text.
        if cleaned_ext and (len(cleaned_ext) >= 180 or not cleaned_fallback or len(cleaned_fallback) < 500):
            return cleaned_ext
    return cleaned_fallback


def extract_clean_browser_html(html: str | None, page_url: str = '', fallback_text: str = '', title: str = '') -> tuple[str, set[str]]:
    """Clean a visible-browser snapshot like WebVisit and return the refs that survived the cleanup.

    The browser marks clickable elements with data-val-ref. Removing navigation, ads, cookie notices
    and hidden nodes from a copy of the snapshot HTML gives both the clean page text and the set of
    interactive refs worth showing to the model.
    """
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html or '', 'html.parser')
    strip_html_noise(soup)
    refs = {str(el.get('data-val-ref')) for el in soup.select('[data-val-ref]') if el.get('data-val-ref')}
    text = extract_clean_html(str(soup), page_url=page_url, fallback_text=fallback_text, title=title)
    return text, refs
