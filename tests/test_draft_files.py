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
    """V-Agent keeps no rules of its own about which draft fits: every draft goes to the engine, which says."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.dir = Path(self.folder.name).resolve()
        self.main = self.dir / 'main.gguf'
        self.main.write_bytes(b'GGUF')
        self.cfg = self.dir / 'strata-main.json'
        self.cfg.write_text(json.dumps({'args': ['--model', str(self.main)]}), encoding='utf-8')
        patcher = mock.patch.object(draft_settings, 'header', side_effect=lambda p: header(
            p, arch='qwen4exp', embedding=2048, signature=('qwen4exp', 2048, 256)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def saved_draft(self):
        args = json.loads(self.cfg.read_text(encoding='utf-8'))['args']
        return args[args.index('--draft-model') + 1]

    def test_any_draft_file_is_passed_as_it_is(self):
        for name in ('dflash2-Q4_K_M.gguf', 'dspark-Q4_0.gguf', 'mtp-other-model.gguf'):
            file = self.dir / name
            file.write_bytes(b'GGUF')
            draft_settings.save(self.cfg, str(file), 3)
            self.assertEqual(self.saved_draft(), str(file), name)

    def test_a_dflash2_drafter_in_safetensors_goes_as_its_folder(self):
        drafter = self.dir / 'Qwen4-35B-A3B-Dflash2'
        drafter.mkdir()
        (drafter / 'config.json').write_text(json.dumps({'hidden_size': 4096, 'dflash_config': {}}), encoding='utf-8')
        (drafter / 'model.safetensors').write_bytes(b'x')
        info = draft_settings.save(self.cfg, str(drafter / 'model.safetensors'), 3)[0]
        self.assertEqual(self.saved_draft(), str(drafter))
        self.assertIn({'path': str(drafter), 'name': 'Qwen4-35B-A3B-Dflash2 (DFlash2)'}, info['files'])

    def test_a_dmtp_drafter_uses_the_dmtp_flag_and_folder(self):
        drafter = self.dir / 'Qwen4-35B-A3B-dmtp'
        drafter.mkdir()
        (drafter / 'config.json').write_text(json.dumps({'hidden_size': 2048, 'dflash_config': {
            'mtp_t1_residual': True, 'mtp_t1_residual_type': 'frozen_t1_lowrank_rmsnorm'}}), encoding='utf-8')
        weights = drafter / 'model.safetensors'
        weights.write_bytes(b'x')
        info, _before, _changed = draft_settings.save(self.cfg, str(weights), 3)
        args = json.loads(self.cfg.read_text(encoding='utf-8'))['args']
        self.assertEqual(args[args.index('--dmtp') + 1], str(drafter))
        self.assertNotIn('--draft-model', args)
        self.assertEqual(info['source'], str(drafter))
        self.assertIn({'path': str(drafter), 'name': 'Qwen4-35B-A3B-dmtp (DMTP)'}, info['files'])
        # A normal DFlash2 replaces the DMTP flag instead of leaving both behind.
        dflash = self.dir / 'DFlash2'
        dflash.mkdir()
        (dflash / 'config.json').write_text(json.dumps({'dflash_config': {}}), encoding='utf-8')
        (dflash / 'model.safetensors').write_bytes(b'x')
        draft_settings.save(self.cfg, str(dflash / 'model.safetensors'), 3)
        args = json.loads(self.cfg.read_text(encoding='utf-8'))['args']
        self.assertIn('--draft-model', args)
        self.assertNotIn('--dmtp', args)

    def test_only_a_missing_file_is_refused(self):
        with self.assertRaises(ValueError):
            draft_settings.save(self.cfg, str(self.dir / 'gone.gguf'), 3)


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
