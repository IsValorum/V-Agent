"""A draft file (a traditional MTP head, a DFlash or a DSpark drafter) is accepted by every engine that can load one."""
import json
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent'), str(ROOT / 'tools')]

import draft_models  # noqa: E402
import draft_settings  # noqa: E402
import maya_engine  # noqa: E402


def header(path, **fields):
    base = {'path': str(path), 'head': False, 'arch': 'dflash', 'embedding': 2304, 'pre': None,
            'markov_rank': None, 'types': ['Q8_0', 'F32'], 'signature': ('dflash', 2304, None)}
    return {**base, **fields}


class StrataDraftFileTests(unittest.TestCase):
    def test_a_dflash_drafter_without_a_dspark_rank_is_accepted(self):
        """The drafter that only names itself "dspark" (no dspark.markov_rank) used to be refused."""
        main = header('main.gguf', arch='inkling2_loop', signature=('inkling2_loop', 2304, 128))
        self.assertTrue(draft_settings._compatible(header('dflash.gguf'), main))

    def test_the_model_it_speaks_to_still_decides(self):
        main = header('main.gguf', arch='inkling2_loop', embedding=2048, signature=('inkling2_loop', 2048, 128))
        self.assertFalse(draft_settings._compatible(header('dflash.gguf'), main), 'another embedding')
        self.assertFalse(draft_settings._compatible(header('dflash.gguf', types=['Q4_0']), main), 'a quant the drafter refuses')
        self.assertFalse(draft_settings._compatible(header('dflash.gguf', pre='llama3'), main), 'another tokenizer')

    def test_a_traditional_mtp_head_with_the_model_dimensions_is_accepted(self):
        main = header('main.gguf', arch='qwen4exp', head=False, embedding=2048, signature=('qwen4exp', 2048, 256))
        head = header('mtp.gguf', arch='qwen4exp', head=True, embedding=2048, signature=('qwen4exp', 2048, 256))
        self.assertTrue(draft_settings._compatible(head, main))


class RustDraftFileTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.file = Path(self.folder.name).resolve() / 'mtp-head.gguf'
        self.file.write_bytes(b'GGUF')
        self.settings = draft_models.validate({'enabled': True, 'path': str(self.file), 'type': 'draft-mtp', 'max': 3})

    def test_the_file_is_passed_when_the_engine_lists_a_flag_for_it(self):
        for flag in ('--draft-model', '--spec-draft-model', '--dflash2'):
            args = draft_models.rust_arguments(self.settings, 'model.gguf', 'usage: serve\n  %s <PATH>\n' % flag)
            self.assertEqual(args, [flag, str(self.file)], flag)

    def test_nothing_is_passed_to_an_engine_that_only_knows_its_own_head(self):
        self.assertEqual(draft_models.rust_arguments(self.settings, 'model.gguf', 'usage: serve\n  --mtp <N>\n'), [])
        # and the built-in head keeps working as before
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / 'model.gguf'
            model.write_bytes(b'GGUF')
            with mock.patch.object(draft_models, 'has_head', return_value=True):
                self.assertEqual(draft_models.rust_arguments({'enabled': True, 'type': 'draft-mtp', 'max': 3}, str(model),
                                                              '  --mtp <N>\n'), ['--mtp', '3'])


class MayaDraftFileTests(unittest.TestCase):
    def maya(self, family, args):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(__import__('shutil').rmtree, folder, ignore_errors=True)
        path = folder / 'maya-model.json'
        path.write_text(json.dumps({'exe': 'maya.exe', 'model_name': 'model', 'installer': {'family': family}, 'args': args}),
                        encoding='utf-8')
        return path, folder

    def test_qwen_takes_the_file_in_mtp(self):
        path, folder = self.maya('qwen', ['--model', 'm.gguf', '--mtp-max-t', '3'])
        draft = folder / 'mtp-head.gguf'
        draft.write_bytes(b'GGUF')
        result = maya_engine.apply_family_settings(path, {'draft_file': str(draft)})
        self.assertEqual(result['draft_file'], str(draft))
        args = json.loads(path.read_text(encoding='utf-8'))['args']
        self.assertIn(str(draft), args[args.index('--mtp') + 1])
        # and it can be taken away again
        maya_engine.apply_family_settings(path, {'draft_file': ''})
        self.assertNotIn('--mtp', json.loads(path.read_text(encoding='utf-8'))['args'])

    def test_glm_takes_the_file_in_dflash(self):
        path, folder = self.maya('glm', ['--model', 'm.gguf'])
        draft = folder / 'dflash.gguf'
        draft.write_bytes(b'GGUF')
        maya_engine.apply_family_settings(path, {'draft': 'dflash2', 'draft_file': str(draft)})
        args = json.loads(path.read_text(encoding='utf-8'))['args']
        self.assertEqual(args[args.index('--dflash') + 1], str(draft))

    def test_glm_with_the_mtp_strategy_keeps_the_file_but_does_not_pass_it(self):
        """The window sends every field on save: a saved file must not turn DFlash on under the MTP strategy."""
        path, folder = self.maya('glm', ['--model', 'm.gguf'])
        draft = folder / 'dflash.gguf'
        draft.write_bytes(b'GGUF')
        maya_engine.apply_family_settings(path, {'draft': 'mtp', 'draft_file': str(draft)})
        saved = json.loads(path.read_text(encoding='utf-8'))
        self.assertNotIn('--dflash', saved['args'])
        self.assertEqual(saved['_val_dflash'], str(draft))
        maya_engine.apply_family_settings(path, {'draft': 'dflash2', 'draft_file': str(draft)})
        args = json.loads(path.read_text(encoding='utf-8'))['args']
        self.assertEqual(args[args.index('--dflash') + 1], str(draft), 'choosing DFlash2 uses the kept file')

    def test_qwen_without_draft_keeps_the_path_on_the_same_save(self):
        path, folder = self.maya('qwen', ['--model', 'm.gguf'])
        draft = folder / 'mtp-head.gguf'
        draft.write_bytes(b'GGUF')
        maya_engine.apply_family_settings(path, {'draft': 'none', 'draft_file': str(draft)})
        args = json.loads(path.read_text(encoding='utf-8'))['args']
        self.assertEqual(args[args.index('--mtp-max-t') + 1], '1', 'speculative decoding is off')
        self.assertEqual(args[args.index('--mtp') + 1], str(draft))

    def test_a_file_that_does_not_exist_is_refused(self):
        path, _ = self.maya('qwen', ['--model', 'm.gguf'])
        with self.assertRaises(ValueError):
            maya_engine.apply_family_settings(path, {'draft_file': str(path.parent / 'nope.gguf')})


if __name__ == '__main__':
    unittest.main()
