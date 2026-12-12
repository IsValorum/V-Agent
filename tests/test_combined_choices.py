import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'agent'))


class CombinedModelsNoScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data_root = self.root / 'data'
        self.models_dir = self.root / 'models'
        self.models_dir.mkdir(parents=True)
        # Extra split/non-split GGUF files in the same folder that MUST NEVER be auto-discovered.
        (self.models_dir / 'auto-scan-00001-of-00002.gguf').write_bytes(b'GGUF-unused-1')
        (self.models_dir / 'auto-scan-00002-of-00002.gguf').write_bytes(b'GGUF-unused-2')
        (self.models_dir / 'other-model.gguf').write_bytes(b'GGUF-unused-3')
        # Exact user-chosen files.
        self.main_file = self.models_dir / 'chosen-main.gguf'
        self.second_file = self.models_dir / 'chosen-second.gguf'
        self.main_file.write_bytes(b'MAIN')
        self.second_file.write_bytes(b'SECOND')

        import combined_models
        importlib.reload(combined_models)
        self.cm = combined_models
        self._orig_store = self.cm.STORE
        self._orig_choices = self.cm.CHOICES_STORE
        self.cm.STORE = self.data_root / 'combined-models.json'
        self.cm.CHOICES_STORE = self.data_root / 'combined-choices.json'

    def tearDown(self):
        self.cm.STORE = self._orig_store
        self.cm.CHOICES_STORE = self._orig_choices
        self.tmp.cleanup()

    def test_chosen_parts_never_scans_disk_or_siblings(self):
        with mock.patch.object(self.cm, 'candidates', side_effect=AssertionError('must not scan disk')), \
             mock.patch.object(self.cm, 'part_header', return_value=None):
            empty = self.cm.chosen_parts([])
            self.assertEqual(empty, {'first': [], 'second': []})

            self.cm.remember_choice('first', str(self.main_file))
            self.cm.remember_choice('second', str(self.second_file))
            parts = self.cm.chosen_parts([])

            self.assertEqual([e['path'] for e in parts['first']], [str(self.main_file)])
            self.assertEqual([e['path'] for e in parts['second']], [str(self.second_file)])
            names = {e['file'] for e in parts['first'] + parts['second']}
            self.assertNotIn('auto-scan-00001-of-00002.gguf', names)
            self.assertNotIn('auto-scan-00002-of-00002.gguf', names)
            self.assertNotIn('other-model.gguf', names)

    def test_saved_combination_remembers_only_its_chosen_files(self):
        fake_reg = {'model': {'id': 'local-combo'}}
        fake_import = mock.MagicMock()
        fake_import.register_local_model.return_value = fake_reg
        with mock.patch.dict(sys.modules, {'model_import': fake_import}), \
             mock.patch.object(self.cm, '_links', return_value=self.models_dir / 'link.gguf'), \
             mock.patch.object(self.cm, '_remove_files'), \
             mock.patch.object(self.cm, 'part_header', return_value=None), \
             mock.patch.object(self.cm, 'candidates', side_effect=AssertionError('must not scan disk')):
            entry = self.cm.save('Mi Combo', str(self.main_file), str(self.second_file))
            self.assertEqual(entry['name'], 'Mi Combo')
            # Delete combination: chosen files from previous combinations still remain offered without scanning disk.
            self.cm.delete(entry['id'])
            parts = self.cm.chosen_parts([])
            self.assertEqual([e['file'] for e in parts['first']], ['chosen-main.gguf'])
            self.assertEqual([e['file'] for e in parts['second']], ['chosen-second.gguf'])

    def test_remember_choice_rejects_linked_combination_paths(self):
        link_dir = self.models_dir / self.cm.LINK_FOLDER / 'combo-1'
        link_dir.mkdir(parents=True)
        link_file = link_dir / 'combo-1-00001-of-00002.gguf'
        link_file.write_bytes(b'LINK')
        with self.assertRaises(ValueError):
            self.cm.remember_choice('first', str(link_file))


if __name__ == '__main__':
    unittest.main()
