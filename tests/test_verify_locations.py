"""Code checks say where the error is: line, column and the line itself with a caret."""
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))

import verify  # noqa: E402


class LocationTests(unittest.TestCase):
    def test_python_syntax_error_points_at_the_line_and_column(self):
        result = verify.verificar_contenido('a = 1\n\n\nif a > 1\n    pass\n', 'x.py')
        self.assertFalse(result['ok'])
        error = result['errores'][0]
        self.assertTrue(error.startswith('line 4, column '), error)
        self.assertIn('    if a > 1\n', error)
        self.assertIn('^', error)

    def test_json_error_shows_the_broken_line(self):
        result = verify.verificar_contenido('{\n  "a": 1,\n  "b" 2\n}\n', 'x.json')
        self.assertFalse(result['ok'])
        error = result['errores'][0]
        self.assertTrue(error.startswith('line 3, column 7: '), error)
        self.assertIn('"b" 2', error)

    def test_long_lines_are_cut_around_the_column(self):
        line = 'x = [' + '1, ' * 200 + ')'
        error = verify.verificar_contenido(line + '\n', 'x.py')['errores'][0]
        shown = error.split('\n')[1]
        self.assertLessEqual(len(shown.strip()), 170)
        self.assertIn(')', shown)

    def test_snippet_without_column_has_no_caret(self):
        self.assertEqual(verify._placed('line 2: bad', 'a\nb = (\n'), 'line 2: bad\n    b = (')
        self.assertEqual(verify._placed('no place here', 'a'), 'no place here')
        self.assertEqual(verify._placed('line 99: bad', 'a'), 'line 99: bad')

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_javascript_and_page_scripts_report_the_page_line(self):
        result = verify.verificar_contenido('let a = 1;\nconst = 2;\n', 'x.js')
        self.assertFalse(result['ok'])
        self.assertTrue(result['errores'][0].startswith('line 2, column '), result['errores'][0])
        page = '<!doctype html>\n<html>\n<body>\n<p>hi</p>\n<script>\nlet a = 1;\nconst = 2;\n</script>\n</body>\n</html>\n'
        errors = verify.verificar_contenido(page, 'x.html')['errores']
        self.assertTrue(any(e.startswith('Script 1: line 7, column ') and 'const = 2;' in e for e in errors), errors)


if __name__ == '__main__':
    unittest.main()
