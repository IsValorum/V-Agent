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

    def test_duplicate_model_ids_keep_the_owner_combination(self):
        old_link = self.models_dir / self.cm.LINK_FOLDER / 'old' / 'old-00001-of-00002.gguf'
        good_link = self.models_dir / self.cm.LINK_FOLDER / 'good' / 'good-00001-of-00002.gguf'
        self.cm._write([
            {'id': 'old', 'name': 'Old', 'parts': [str(self.models_dir / 'gone.gguf'), str(self.second_file)],
             'link': str(old_link), 'model': 'combo'},
            {'id': 'good', 'name': 'Good', 'parts': [str(self.main_file), str(self.second_file)],
             'link': str(good_link), 'model': 'combo'},
        ])
        items = self.cm.listing()
        fake_import = mock.MagicMock()
        fake_import.ROOT = self.root / 'strata'
        fake_import.ROOT.mkdir(exist_ok=True)
        import json
        (fake_import.ROOT / 'strata-combo.json').write_text(json.dumps({'args': ['--model', str(good_link)]}), encoding='utf-8')
        with mock.patch.dict(sys.modules, {'model_import': fake_import}):
            self.assertEqual(self.cm.model_owner(items, 'combo'), 'good')
        self.assertEqual(self.cm.model_owner(items, 'missing'), None)

    def test_remember_choice_rejects_linked_combination_paths(self):
        link_dir = self.models_dir / self.cm.LINK_FOLDER / 'combo-1'
        link_dir.mkdir(parents=True)
        link_file = link_dir / 'combo-1-00001-of-00002.gguf'
        link_file.write_bytes(b'LINK')
        with self.assertRaises(ValueError):
            self.cm.remember_choice('first', str(link_file))

    def test_delete_missing_combination_and_prune_missing_models_remove_ghosts(self):
        import json
        import model_import
        fake_root = self.data_root / 'strata'
        fake_assets = fake_root / 'agent' / 'model-assets'
        fake_profiles = fake_root / 'agent' / 'model-profiles.json'
        fake_root.mkdir(parents=True)
        fake_assets.mkdir(parents=True)
        fake_profiles.write_text(json.dumps({'models': {'combo-1': {}, 'orphan-combo': {}, 'missing-gguf': {}, 'present-gguf': {}}, 'ignored_models': []}), encoding='utf-8')
        missing_link = self.models_dir / self.cm.LINK_FOLDER / 'combo-1' / 'combo-1-00001-of-00002.gguf'
        (fake_root / 'strata-combo-1.json').write_text(json.dumps({
            'model_name': 'combo-1', '_val_combination': True, '_val_managed_engine': True,
            'args': ['--model', str(missing_link)],
        }), encoding='utf-8')
        (fake_assets / 'combo-1').mkdir()
        (fake_root / 'strata-orphan.json').write_text(json.dumps({
            'model_name': 'orphan-combo', '_val_combination': True, '_val_managed_engine': True,
            'args': ['--model', str(self.models_dir / 'deleted-link.gguf')],
        }), encoding='utf-8')
        (fake_root / 'strata-missing.json').write_text(json.dumps({
            'model_name': 'missing-gguf', '_val_managed_engine': True,
            'args': ['--model', str(self.models_dir / 'does-not-exist.gguf')],
        }), encoding='utf-8')
        (fake_root / 'strata-present.json').write_text(json.dumps({
            'model_name': 'present-gguf', '_val_managed_engine': True,
            'args': ['--model', str(self.main_file)],
        }), encoding='utf-8')
        self.cm._write([{'id': 'c1', 'name': 'Combo', 'parts': [str(self.main_file), str(self.second_file)],
                         'link': str(missing_link), 'model': 'combo-1'}])
        with mock.patch.object(model_import, 'ROOT', fake_root), \
             mock.patch.object(model_import, 'ASSETS', fake_assets), \
             mock.patch.object(model_import, 'PROFILES', fake_profiles):
            # Deleting from combined_models removes registration even when link file is already gone on disk
            self.cm.delete('c1')
            self.assertFalse((fake_root / 'strata-combo-1.json').exists())
            self.assertFalse((fake_assets / 'combo-1').exists())
            # Orphan combination config and deleted GGUF managed config are both pruned; existing GGUF stays
            orphans = self.cm.cleanup_orphans()
            self.assertEqual(orphans, ['orphan-combo'])
            self.assertFalse((fake_root / 'strata-orphan.json').exists())
            pruned = model_import.prune_missing_models()
            self.assertEqual(pruned, ['missing-gguf'])
            self.assertFalse((fake_root / 'strata-missing.json').exists())
            self.assertTrue((fake_root / 'strata-present.json').exists())


if __name__ == '__main__':
    unittest.main()
