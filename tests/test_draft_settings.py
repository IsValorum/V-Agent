import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'agent'))
sys.path.insert(0, str(ROOT / 'tools'))

import draft_settings


class DraftSettingsTests(unittest.TestCase):
    def test_strata_offers_and_passes_q8_and_q4_dspark_alike(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            main_gguf = d / 'Inkling-2-Mini.gguf'
            q8_gguf = d / 'dspark-Inkling-2-Mini-Q8_0.gguf'
            q4_gguf = d / 'dspark-Inkling-2-Mini-Q4_0.gguf'
            for p in (main_gguf, q8_gguf, q4_gguf):
                p.write_bytes(b'GGUF')
            cfg = d / 'strata-inkling.json'
            cfg.write_text(json.dumps({'args': ['--model', str(main_gguf), '--kv', 'q8_0']}), encoding='utf-8')

            headers = {
                str(main_gguf.resolve()): {
                    'path': str(main_gguf.resolve()), 'head': False, 'arch': 'inkling2_loop',
                    'embedding': 2304, 'pre': 'inkling2', 'markov_rank': None, 'types': ['Q4_K'],
                    'signature': ('inkling2_loop', 2304, 128),
                },
                str(q8_gguf.resolve()): {
                    'path': str(q8_gguf.resolve()), 'head': False, 'arch': 'dflash',
                    'embedding': 2304, 'pre': 'inkling2', 'markov_rank': 256, 'types': ['Q8_0', 'F32', 'BF16'],
                    'signature': ('dflash', 2304, None),
                },
                str(q4_gguf.resolve()): {
                    'path': str(q4_gguf.resolve()), 'head': False, 'arch': 'dflash',
                    'embedding': 2304, 'pre': 'inkling2', 'markov_rank': 256, 'types': ['Q4_0', 'F32', 'BF16'],
                    'signature': ('dflash', 2304, None),
                },
            }

            with mock.patch.object(draft_settings, 'header', side_effect=lambda p: headers[str(Path(p).resolve())]):
                info = draft_settings.describe(cfg)
                # Which quantization the drafter takes is the engine's call: both are offered and passed.
                self.assertEqual(sorted(f['name'] for f in info['files']),
                                 ['dspark-Inkling-2-Mini-Q4_0.gguf', 'dspark-Inkling-2-Mini-Q8_0.gguf'])

                saved, _before, changed = draft_settings.save(cfg, str(q8_gguf), 2)
                self.assertTrue(changed)
                self.assertEqual(saved['source'], str(q8_gguf.resolve()))

                saved, _before, changed = draft_settings.save(cfg, str(q4_gguf), 2)
                self.assertTrue(changed)
                self.assertEqual(saved['source'], str(q4_gguf.resolve()))

    def test_dspark_inferred_as_dflash_family_and_treated_as_companion(self):
        import draft_models
        import model_mover
        import external_models
        with mock.patch('gguf_catalog.inspect', return_value={
            'metadata': {'general.architecture': 'dflash', 'dflash.dspark.markov_rank': 256},
            'head': False,
        }):
            self.assertEqual(draft_models.infer_type('dspark-Inkling-2-Mini-Q4_0.gguf'), 'draft-dflash')
        with mock.patch('gguf_catalog.inspect', return_value={
            'metadata': {'general.architecture': 'dflash'},
            'head': False,
        }):
            self.assertEqual(draft_models.infer_type('dflash-model-Q4_0.gguf'), 'draft-dflash')
        for name in ('dspark-Inkling-2-Mini-Q4_0.gguf', 'dflash-draft.gguf', 'eagle3-head.gguf', 'gemma4-assistant.gguf'):
            self.assertTrue(model_mover._is_companion(name), name)
            self.assertTrue(external_models._skip(Path(name)), name)


class StrataDraftArgsTests(unittest.TestCase):
    """The draft Strata launches with is read from its own args, never from a preference.

    `MODEL_PREFERENCES.load()` is only the engine's *load* subsection, so a draft read from there is
    always empty for Strata (`draft_settings.save` writes the flags into the config's args instead).
    Reading it from the preference is what made a working --draft-model get stripped from a config.
    """

    def setUp(self):
        import desktop_runtime
        self.read = desktop_runtime.strata_draft_arguments

    def test_reads_the_external_block_and_its_guess_count(self):
        args = ['--model', 'm.gguf', '--draft-model', 'head.gguf', '--window', '3']
        found = self.read(args)
        self.assertEqual(found['model'], 'head.gguf')
        self.assertEqual(found['window'], 3)
        # --window N counts the known token and the guesses together: N-1 are guessed.
        self.assertEqual(found['guesses'], 2)
        self.assertFalse(found['off'])

    def test_a_model_without_a_draft_reports_none(self):
        found = self.read(['--model', 'm.gguf', '--vram-physical'])
        self.assertEqual(found['model'], '')
        self.assertEqual(found['guesses'], 0)

    def test_no_draft_is_reported_as_off(self):
        found = self.read(['--model', 'm', '--draft-model', 'x.gguf', '--window', '5', '--no-draft'])
        self.assertTrue(found['off'])

    def test_an_explicit_mtp_window_is_read_back(self):
        found = self.read(['--model', 'm', '--draft-model', 'x', '--window', '4', '--mtp-window', '3'])
        self.assertEqual(found['mtp_window'], 3)

    def test_a_built_in_head_is_seen_through_mtp_model(self):
        self.assertEqual(self.read(['--model', 'm', '--mtp-model', 'head.gguf'])['model'], 'head.gguf')

    def test_a_dangling_flag_does_not_crash(self):
        self.assertEqual(self.read(['--model', 'm', '--window'])['window'], 0)


if __name__ == '__main__':
    unittest.main()
