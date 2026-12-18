import sys
import tempfile
import json
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'agent'))
import pick_model_file


class PickerFolderMemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / 'home'
        self.downloads = self.home / 'Downloads'
        self.downloads.mkdir(parents=True)
        self.models = self.root / 'Models'
        self.models.mkdir()
        self.state = self.root / 'settings' / 'picker-folders.json'
        self.patch = patch.object(pick_model_file, 'STATE_FILE', self.state)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_first_open_starts_in_downloads(self):
        self.assertEqual(pick_model_file.initial_folder('shard', self.home), self.downloads)

    def test_selected_file_remembers_its_folder_per_kind(self):
        picked = self.models / 'main.gguf'
        picked.write_bytes(b'GGUF')
        pick_model_file.remember_selection('shard', str(picked))
        self.assertEqual(pick_model_file.initial_folder('shard', self.home), self.models)
        self.assertEqual(pick_model_file.initial_folder('template', self.home), self.downloads)
        self.assertTrue(self.state.is_file())

    def test_directory_picker_remembers_the_directory_itself(self):
        pick_model_file.remember_selection('models', str(self.models))
        self.assertEqual(pick_model_file.initial_folder('models', self.home), self.models)

    def test_missing_remembered_folder_falls_back_to_downloads(self):
        pick_model_file.remember_selection('shard', str(self.models / 'main.gguf'))
        (self.models / 'main.gguf').unlink(missing_ok=True)
        self.models.rmdir()
        self.assertEqual(pick_model_file.initial_folder('shard', self.home), self.downloads)

    def test_cancel_keeps_the_previous_folder(self):
        picked = self.models / 'main.gguf'
        picked.write_bytes(b'GGUF')
        pick_model_file.remember_selection('shard', str(picked))
        pick_model_file.remember_selection('shard', '')
        self.assertEqual(pick_model_file.initial_folder('shard', self.home), self.models)

    def test_broken_state_does_not_break_the_picker(self):
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text('{not json', encoding='utf-8')
        self.assertEqual(pick_model_file.initial_folder('shard', self.home), self.downloads)

    def test_combined_models_button_opens_vagent_models_folder_not_last_folder(self):
        picked = self.models / 'somewhere.gguf'
        picked.write_bytes(b'GGUF')
        pick_model_file.remember_selection('shard', str(picked))
        data = self.root / 'data'
        models = data / 'models'
        models.mkdir(parents=True)
        with patch.object(pick_model_file, 'DATA_ROOT', data):
            self.assertEqual(pick_model_file.initial_folder('shard-models', self.home), models)
            self.assertEqual(pick_model_file.initial_folder('shard', self.home), self.models)
            custom = self.root / 'custom-models'
            custom.mkdir()
            (data / 'hub.json').write_text(json.dumps({'folder': str(custom)}), encoding='utf-8')
            self.assertEqual(pick_model_file.initial_folder('shard-models', self.home), custom)
            root = MagicMock()
            out = StringIO()
            with patch.object(pick_model_file.tk, 'Tk', return_value=root), \
                 patch.object(pick_model_file.filedialog, 'askopenfilename', return_value=str(custom / 'part.gguf')) as ask, \
                 patch('sys.stdout', out):
                pick_model_file.main(['pick_model_file.py', 'shard-models'])
            self.assertEqual(ask.call_args.kwargs['initialdir'], str(custom))
            self.assertEqual(ask.call_args.kwargs['title'], 'Elegir parte del modelo')
            self.assertIn('*.gguf *.gguf_file', str(ask.call_args.kwargs['filetypes']))

    def test_main_uses_the_remembered_directory_and_reports_the_selection(self):
        picked = self.models / 'main.gguf'
        picked.write_bytes(b'GGUF')
        pick_model_file.remember_selection('shard', str(picked))
        root = MagicMock()
        out = StringIO()
        with patch.object(pick_model_file.tk, 'Tk', return_value=root), \
             patch.object(pick_model_file.filedialog, 'askopenfilename', return_value=str(picked)) as ask, \
             patch('sys.stdout', out):
            pick_model_file.main(['pick_model_file.py', 'shard'])
        self.assertEqual(ask.call_args.kwargs['initialdir'], str(self.models))
        self.assertIn('"path":', out.getvalue())
        self.assertIn('main.gguf', out.getvalue())
        root.destroy.assert_called_once()


if __name__ == '__main__':
    unittest.main()
