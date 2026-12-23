"""The four tool behaviours the model reported in its catalog test."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent'), str(ROOT / 'web_mcp'), str(ROOT)]


class FindInPageTests(unittest.TestCase):
    def setUp(self):
        from busqueda_local import relevant_sections
        self.focus = relevant_sections

    def test_focus_returns_only_matching_paragraphs(self):
        filler = '\n\n'.join('unrelated filler %d ' % index * 40 for index in range(20))
        text = '\n\n'.join(['intro about nothing',
                            'body about tool search and results',
                            filler,
                            'closing notes'])
        focused = self.focus(text, 'tool search')
        self.assertIn('tool search', focused)
        self.assertNotIn('unrelated filler' * 5, focused)
        self.assertLess(len(focused), len(text))

    def test_a_focus_without_matches_says_so_and_keeps_only_the_start(self):
        text = '\n\n'.join(['first paragraph', 'second paragraph', 'third paragraph',
                            'long tail ' * 500])
        focused = self.focus(text, 'zzzznothing')
        self.assertIn('No matches found', focused)
        self.assertLess(len(focused), len(text) // 4)

    def test_no_focus_returns_the_page_unchanged(self):
        text = 'a\n\nb\n\nc'
        self.assertEqual(self.focus(text, None), text)
        self.assertEqual(self.focus(text, '  '), text)


class CodeCheckRuntimeFlagTests(unittest.TestCase):
    def test_a_static_result_explains_why_runtime_checked_is_false(self):
        source = (ROOT / 'agent' / 'pc_mcp.py').read_text(encoding='utf-8')
        self.assertIn("info['runtime_note']", source)
        self.assertIn('runtime_checked is false because no JavaScript ran', source)
        self.assertIn('the code was analysed, not executed', source)

    def test_the_note_matches_the_language(self):
        import tempfile
        from access_policy import AccessPolicy
        import pc_mcp
        root = Path(tempfile.mkdtemp())
        (root / 'a.py').write_text('x = 1\n', encoding='utf-8')
        (root / 'b.html').write_text('<script>let y = 2</script>', encoding='utf-8')
        policy = AccessPolicy(root)
        python = json.loads(pc_mcp.call('code_check', {'path': 'a.py'}, policy=policy))
        html = json.loads(pc_mcp.call('code_check', {'path': 'b.html'}, policy=policy))
        self.assertIn('analysed, not executed', python['info']['runtime_note'])
        self.assertIn('no JavaScript ran', html['info']['runtime_note'])


class DraftResumeLocationTests(unittest.TestCase):
    def test_the_result_explains_the_two_folders(self):
        source = (ROOT / 'agent' / 'pc_mcp.py').read_text(encoding='utf-8')
        self.assertIn('payload["where"]', source)
        self.assertIn('internal drafts/ store', source)
        self.assertIn('recuperados/', source)


class TruncationNoteTests(unittest.TestCase):
    def test_the_note_never_claims_file_reading_is_disabled(self):
        source = (ROOT / 'agent' / 'agent.py').read_text(encoding='utf-8')
        self.assertNotIn('(pc__fs_read) is disabled for this conversation', source)
        self.assertIn('"pc__fs_read" in DIFERIDAS', source)


if __name__ == '__main__':
    unittest.main()
