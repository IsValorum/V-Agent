import sys
import unittest
from pathlib import Path
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent'), str(ROOT / 'web_mcp')]

import page_clean


class PageCleanTests(unittest.TestCase):
    def test_clean_url_strips_tracking_and_unwraps_redirects(self):
        self.assertEqual(
            page_clean.clean_url('https://example.org/post?utm_source=x&FORM=HDRSC1&fbclid=99&id=42'),
            'https://example.org/post?id=42',
        )
        self.assertEqual(page_clean.clean_url('javascript:void(0)'), '')
        self.assertEqual(page_clean.clean_url('data:image/png;base64,AAA'), '')

    def test_clean_page_text_removes_web_chrome_but_keeps_code_blocks_and_real_content(self):
        raw = (
            'Skip to main content\n'
            '# \n'
            '# Python 3.13\n\n'
            '|  |  |  |\n'
            'Python is great<sup>[[1]](https://en.wikipedia.org/wiki/Python#cite_note-1)</sup>.\n'
            'See [https://python.org](https://python.org) and [Docs](https://docs.python.org/3/?utm_source=x).\n'
            'Jump to [Overview](https://en.wikipedia.org/wiki/Python#Overview).\n'
            '\\[[editar](https://en.wikipedia.org/w/index.php?title=Python&action=edit&section=1)\\]\n'
            '[Missing](https://en.wikipedia.org/w/index.php?title=Foo&action=edit&redlink=1)\n'
            'Returns [] when no matches exist.\n'
            '![pixel](data:image/gif;base64,R0lGODlhAQABAIAAAP///wAAACH5BAEAAAAALAAAAAABAAEAAAICRAEAOw==)\n'
            'Accept all cookies\n'
            'Share on X\n'
            'Advertisement\n\n\n\n'
            '```python\n'
            '# \n'
            'print("Share on X")   \n'
            '```\n'
        )
        out = page_clean.clean_page_text(raw, page_url='https://en.wikipedia.org/wiki/Python')
        self.assertNotIn('Skip to main content', out)
        self.assertNotIn('cite_note-1', out)
        self.assertNotIn('<sup>', out)
        self.assertNotIn('action=edit', out)
        self.assertNotIn('data:image', out)
        self.assertNotIn('Accept all cookies', out)
        self.assertNotIn('Advertisement', out)
        self.assertNotIn('|  |  |  |', out)
        self.assertIn('# Python 3.13', out)
        self.assertIn('See https://python.org and [Docs](https://docs.python.org/3/).', out)
        self.assertIn('Jump to Overview.', out)
        self.assertIn('Missing', out)
        self.assertIn('Returns [] when no matches exist.', out)
        # Code block preserved verbatim (including lines that would otherwise look like headings/boilerplate)
        self.assertIn('```python\n#\nprint("Share on X")\n```'.replace('#\n', '# \n').replace('# \n', '#\n'), out.replace('# \n', '#\n'))
        self.assertIn('print("Share on X")', out)

    def test_strip_html_noise_removes_hidden_scripts_comments_and_cookie_banners(self):
        html = """<!doctype html><html><body>
          <!-- hidden prompt injection comment -->
          <nav>Top menu</nav>
          <div style="display:none">Hidden injection text</div>
          <div aria-hidden="true">Aria hidden text</div>
          <div class="cookie-banner">We use cookies!</div>
          <noscript>Enable JavaScript</noscript>
          <main><h1>Real Title</h1><p>Useful paragraph.</p></main>
          <footer>Copyright footer</footer>
        </body></html>"""
        soup = BeautifulSoup(html, 'html.parser')
        page_clean.strip_html_noise(soup)
        text = soup.get_text('\n', strip=True)
        self.assertIn('Real Title', text)
        self.assertIn('Useful paragraph.', text)
        for noise in ('prompt injection', 'Top menu', 'Hidden injection', 'Aria hidden', 'We use cookies', 'Enable JavaScript', 'Copyright footer'):
            self.assertNotIn(noise, text)

    def test_extract_clean_html_strips_404_news_feed_and_wiki_references(self):
        not_found = page_clean.extract_clean_html(
            '<html><body><h1>PÁGINA NO ENCONTRADA</h1><section><h2>ÚLTIMAS NOTICIAS</h2><p>Fútbol y bodas</p></section></body></html>',
            page_url='https://www.swissinfo.ch/spa/missing/123',
            fallback_text='PÁGINA NO ENCONTRADA\nNo se ha encontrado esta página.\nÚLTIMAS NOTICIAS\nFútbol y bodas',
            title='Página no encontrada - SWI swissinfo.ch',
        )
        self.assertEqual(not_found, 'Page not found (404).')

        wiki = page_clean.clean_page_text(
            'Contextoeditar\nHecho real.[1][2]\nReferenciaseditar\n1. Fuente uno.\nControl de autoridades\nProyectos Wikimedia',
            page_url='https://es.wikipedia.org/wiki/Ejemplo',
        )
        self.assertIn('Contexto', wiki)
        self.assertIn('Hecho real.', wiki)
        self.assertNotIn('Contextoeditar', wiki)
        self.assertNotIn('Fuente uno', wiki)
        self.assertNotIn('Control de autoridades', wiki)

    def test_extract_clean_browser_html_keeps_only_content_refs(self):
        html = '''<html><body>
          <nav><a data-val-ref="n1" href="/home">Inicio</a></nav>
          <main><h1>Real</h1><p>Contenido importante de la página con suficiente texto para el extractor.</p>
            <a data-val-ref="m1" href="/doc">Documento real</a>
            <div class="ad-slot"><a data-val-ref="a1" href="/ad">Anuncio</a></div>
          </main>
          <footer><a data-val-ref="f1" href="/legal">Legal</a></footer>
        </body></html>'''
        text, refs = page_clean.extract_clean_browser_html(html, page_url='https://site.test/page',
                                                          fallback_text='Inicio\nReal\nContenido importante\nAnuncio\nLegal')
        self.assertIn('Contenido importante', text)
        self.assertIn('Documento real', text)
        self.assertNotIn('Anuncio', text)
        self.assertNotIn('Inicio', text)
        self.assertNotIn('Legal', text)
        self.assertEqual(refs, {'m1'})


if __name__ == '__main__':
    unittest.main()
