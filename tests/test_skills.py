"""Skills: bounded SKILL.md documents, the tools, the prompt index and the approvals."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'agent'), str(Path(__file__).resolve().parents[1])]

import skills_mcp  # noqa: E402
import skills_store  # noqa: E402


class SkillsStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.patch = patch.object(skills_store, 'DATA_ROOT', self.data)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_save_creates_frontmatter_and_list_reads_it_back(self):
        skills_store.save('release-checklist', 'Pasos para publicar', '1. Compila\n2. Firma\n3. Sube')
        listed = skills_store.list_skills()
        self.assertEqual([item['name'] for item in listed], ['release-checklist'])
        self.assertEqual(listed[0]['description'], 'Pasos para publicar')
        detail = skills_store.view('release-checklist')
        self.assertIn('1. Compila', detail['content'])
        self.assertNotIn('---', detail['content'])
        manual = self.data / 'skills' / 'house-style' / 'SKILL.md'
        manual.parent.mkdir(parents=True)
        manual.write_text('---\nname: house-style\n---\n\nRespuestas cortas y en español.\n', encoding='utf-8')
        listed = skills_store.list_skills()
        self.assertEqual([item['name'] for item in listed], ['house-style', 'release-checklist'])
        self.assertEqual(listed[0]['description'], 'Respuestas cortas y en español.')

    def test_multiline_description_stays_on_the_frontmatter_line(self):
        skills_store.save('deploy-notes', 'First line\nsecond line', 'Run the deploy script.')
        listed = skills_store.list_skills()
        self.assertEqual(listed[0]['description'], 'First line second line')
        self.assertEqual(skills_store.view('deploy-notes')['description'], 'First line second line')

    def test_limits_and_errors(self):
        with self.assertRaises(ValueError):
            skills_store.save('Bad Name', 'x', 'y')
        with self.assertRaises(ValueError):
            skills_store.save('ok-name', 'x', '')
        with self.assertRaises(ValueError):
            skills_store.save('ok-name', 'x', 'y' * (skills_store.MAX_SAVE + 1))
        with self.assertRaises(ValueError):
            skills_store.view('missing')
        with self.assertRaises(ValueError):
            skills_store.delete('missing')

    def test_index_only_when_skills_exist_and_with_their_descriptions(self):
        self.assertEqual(skills_store.prompt_index(), '')
        skills_store.save('deploy', 'How to deploy the app', 'Run the deploy script.')
        index = skills_store.prompt_index()
        self.assertIn('## Skills', index)
        self.assertIn('deploy: How to deploy the app', index)
        skills_store.delete('deploy')
        self.assertEqual(skills_store.prompt_index(), '')

    def test_delete_removes_skills_with_subdirectories(self):
        skills_store.save('nested', 'With helpers', '1. Step one')
        scripts_dir = self.data / 'skills' / 'nested' / 'scripts'
        scripts_dir.mkdir(parents=True)
        (scripts_dir / 'helper.py').write_text('print(1)\n', encoding='utf-8')
        result = skills_store.delete('nested')
        self.assertEqual(result, {'deleted': 'nested'})
        self.assertFalse((self.data / 'skills' / 'nested').exists())


class SkillsToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = patch.object(skills_store, 'DATA_ROOT', Path(self.tmp.name))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_tools_wrap_the_store_and_report_errors(self):
        result = skills_mcp.execute_request({'name': 'save', 'arguments': {
            'name': 'triage', 'description': 'Clasificar incidencias', 'content': '1. Lee\n2. Clasifica', '_pc_access_key': 'x'}})
        self.assertNotIn('isError', result)
        listed = skills_mcp.execute_request({'name': 'list', 'arguments': {}})
        self.assertIn('triage', listed['content'][0]['text'])
        viewed = skills_mcp.execute_request({'name': 'view', 'arguments': {'name': 'triage'}})
        self.assertIn('2. Clasifica', viewed['content'][0]['text'])
        missing = skills_mcp.execute_request({'name': 'save', 'arguments': {'name': 'x'}})
        self.assertTrue(missing['isError'])

    def test_reading_does_not_ask_and_saving_a_skill_asks(self):
        from tool_approvals import needs_approval
        for mode in ('ask', 'auto'):
            self.assertFalse(needs_approval(mode, 'skills__list', {}, 'balanced', False), mode)
            self.assertFalse(needs_approval(mode, 'skills__view', {}, 'balanced', False), mode)
            self.assertTrue(needs_approval(mode, 'skills__save', {}, 'balanced', False), mode)
        self.assertFalse(needs_approval('run', 'skills__save', {}, 'balanced', False))


if __name__ == '__main__':
    unittest.main()
