"""Engine options (Advanced → Engine options): catalog, validation, arguments, translations."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

if 'STRATA_AGENT_DATA' not in os.environ:
    os.environ['STRATA_AGENT_DATA'] = tempfile.mkdtemp(prefix='va-test-')
sys.path[:0] = ['agent', '.']
import engine_options as E  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LLAMA_HELP = """
-t,    --threads N                      number of CPU threads
-fa,   --flash-attn [on|off|auto]       set Flash Attention use
-kvo,  --kv-offload, -nkvo, --no-kv-offload
-ctv,  --cache-type-v TYPE              KV cache data type for V
-lm,   --load-mode MODE                 model loading mode
                                        - mlock: force system to keep model in RAM
--rope-freq-scale N                     RoPE frequency scaling factor
"""


class CatalogTests(unittest.TestCase):
    def test_only_flags_the_executable_lists_are_offered(self):
        keys = {o['key'] for o in E.catalog('llama', LLAMA_HELP)['options']}
        self.assertTrue({'threads', 'flash_attn', 'kv_offload', 'load_mode', 'rope_freq_scale'} <= keys)
        self.assertNotIn('cache_type_v', keys)  # llama.cpp refuses K and V caches of different formats
        # "mlock" only appears inside --load-mode's description: not an option of this build.
        self.assertNotIn('mlock', keys)
        self.assertNotIn('tensor_split', keys)
        # an engine with no executable options (an API) offers none; Project Maya's are its binary's own
        self.assertEqual(E.catalog('api', LLAMA_HELP)['options'], [])
        self.assertEqual({o['flag'] for o in E.catalog('maya', LLAMA_HELP)['options']} & E.DISCOVERED_ONLY['maya'], set())

    def test_keys_are_unique_per_engine_and_none_duplicates_a_flag_v_agent_sets(self):
        # What V-Agent's own controls already pass to each engine.
        managed = {'llama': {'--ctx-size', '--parallel', '--n-gpu-layers', '--cache-type-k', '--batch-size', '--ubatch-size', '--fit',
                             '--n-cpu-moe', '--ctx-checkpoints', '--mmproj', '--chat-template-file', '--model', '--api-key',
                             '--host', '--port', '--jinja', '--alias', '--fit-target', '--cache-type-v'},
                   'strata': {'--max-context', '--kv', '--prompt-cache', '--expert-profile', '--model',
                              '--no-draft', '--draft-model'},
                   'rust': {'--model', '--addr', '--gpu', '--ctx', '--kv', '--api-key'}}
        for kind, options in E.CATALOG.items():
            keys = [o['key'] for o in options]
            self.assertEqual(len(keys), len(set(keys)), kind)
            self.assertFalse({o['flag'] for o in options} & managed[kind], kind)
            for option in options:
                self.assertIn(option['group'], dict(E.GROUPS), option['key'])

    def test_every_text_has_its_five_translations(self):
        locales = json.loads((ROOT / 'agent' / 'ui' / 'locales.json').read_text(encoding='utf-8'))
        phrases = {label for _, label in E.GROUPS}
        for options in E.CATALOG.values():
            for option in options:
                phrases |= {option['label'], option['help'], *(option.get('labels') or {}).values()}
        missing = sorted(p for p in phrases if any(not (locales.get(p) or {}).get(code) for code in ('en', 'pt', 'fr', 'de')))
        self.assertEqual(missing, [])


class ValidationTests(unittest.TestCase):
    def test_the_shape_is_checked_and_empty_means_engine_default(self):
        saved = E.validate({'flash_attn': 'off', 'threads': 8, 'kv_offload': False, 'rope_freq_scale': 0.25, 'lora': 'C:/a.gguf'})
        self.assertEqual(saved, {'flash_attn': 'off', 'threads': 8, 'kv_offload': False, 'rope_freq_scale': 0.25, 'lora': 'C:/a.gguf'})
        self.assertEqual(E.validate({'threads': None, 'lora': ''}, saved), {'flash_attn': 'off', 'kv_offload': False, 'rope_freq_scale': 0.25})
        # The shape only: a number out of the catalogue's range, or a value its list does not have, is the engine's
        # own answer when it starts.
        for bad in ({'threads': 2.5}, {'threads': True}, {'kv_offload': 'yes'}, {'tensor_split': '3;1'}, {'nonsense': 1}):
            with self.assertRaises(ValueError, msg=bad):
                E.validate(bad)
        self.assertEqual(E.validate({'threads': 0, 'flash_attn': 'maybe', 'mtp': 99}),
                         {'threads': 0, 'flash_attn': 'maybe', 'mtp': 99})

    def test_model_preferences_keep_engine_options(self):
        from model_preferences import ModelPreferences
        with tempfile.TemporaryDirectory() as folder:
            store = ModelPreferences(Path(folder) / 'prefs.json')
            store.save('llama--x', {'engine': {'flash_attn': 'on', 'threads': 6}})
            store.save('llama--x', {'engine': {'threads': None}})
            self.assertEqual(store.records['llama--x']['engine'], {'flash_attn': 'on'})
            store.save('llama--x', {'engine': {'threads': -3}})
            self.assertEqual(store.records['llama--x']['engine'], {'flash_attn': 'on', 'threads': -3})


class ConflictTests(unittest.TestCase):
    def test_v_agent_has_no_conflict_rules_of_its_own(self):
        # A combination the engine refuses is said by the engine when it starts, in its own words.
        self.assertFalse(hasattr(E, 'conflicts'))


class ArgumentTests(unittest.TestCase):
    def test_arguments_per_kind_and_unsupported_skipped(self):
        args = E.arguments('llama', {'flash_attn': 'on', 'threads': 6, 'kv_offload': False, 'tensor_split': '3,1'}, LLAMA_HELP)
        self.assertEqual(args, ['--flash-attn', 'on', '--threads', '6', '--no-kv-offload'])
        rust_help = '--mtp [<N>]\n--backend <BACKEND>\n--threads <THREADS>\n--llama-numerics\n'
        self.assertEqual(E.arguments('rust', {'mtp': 3, 'backend': 'vulkan', 'llama_numerics': True, 'fixed_experts': True}, rust_help),
                         ['--mtp', '3', '--backend', 'vulkan', '--llama-numerics'])

    def test_strata_config_keeps_its_own_flags_and_forgets_cleared_ones(self):
        strata_help = '  --threads N   x\n  --kv-whole   x\n  --lookup N   x\n'
        config = ['--model', 'm.gguf', '--max-context', '8192', '--lookup', '4']
        args, applied = E.apply('strata', config, {'threads': 12, 'kv_whole': True}, strata_help)
        self.assertEqual(args, ['--model', 'm.gguf', '--max-context', '8192', '--lookup', '4', '--threads', '12', '--kv-whole'])
        # Back to the engine default: only what V-Agent applied before is removed; --lookup (the config's own) stays.
        args, applied = E.apply('strata', args, {}, strata_help, applied)
        self.assertEqual(args, ['--model', 'm.gguf', '--max-context', '8192', '--lookup', '4'])
        self.assertEqual(applied, [])

    def test_poly14_strata_options_and_managed_disk_cache_dirs(self):
        strata_help = (
            '  --vram-reserve-mib N\n'
            '  --kv-block-cache [N]\n'
            '  --kv-block-stage-above N\n'
            '  --shared-prefix-mib N\n'
            '  --shared-prefix-dir DIR\n'
            '  --conversation-cache-dir DIR\n'
            '  --conversation-cache-disk-mib N\n'
            '  --vram-physical\n'
            '  --vram-elastic\n'
        )
        keys = {o['key'] for o in E.catalog('strata', strata_help)['options']}
        self.assertTrue({
            'vram_reserve_mib', 'kv_block_cache', 'kv_block_stage_above',
            'shared_prefix_mib', 'shared_prefix_persist',
            'conversation_cache_persist', 'conversation_cache_disk_mib',
            'vram_physical', 'vram_elastic',
        } <= keys)
        base = ['--model', 'm.gguf']
        # Guard flags are omitted until their parent switch is enabled
        args_guarded, _ = E.apply('strata', base, {'conversation_cache_disk_mib': 4096, 'kv_block_stage_above': 2048}, strata_help)
        self.assertNotIn('--conversation-cache-disk-mib', args_guarded)
        self.assertNotIn('--kv-block-stage-above', args_guarded)
        # Enabling disk persistence and block cache emits managed paths cleanly and clears both flag + dir when reset
        args_on, applied = E.apply('strata', base, {
            'vram_reserve_mib': 384,
            'kv_block_cache': True,
            'kv_block_stage_above': 2048,
            'conversation_cache_persist': True,
            'conversation_cache_disk_mib': 4096,
            'vram_physical': True,
            'vram_elastic': True,
        }, strata_help)
        self.assertIn('--vram-reserve-mib', args_on)
        self.assertIn('384', args_on)
        self.assertIn('--kv-block-cache', args_on)
        self.assertIn('--kv-block-stage-above', args_on)
        self.assertIn('--conversation-cache-dir', args_on)
        self.assertIn('--conversation-cache-disk-mib', args_on)
        self.assertIn('--vram-physical', args_on)
        self.assertNotIn('--vram-elastic', args_on)
        self.assertIn('vram_elastic', applied)
        args_off, applied_off = E.apply('strata', args_on, {}, strata_help, applied)
        self.assertEqual(args_off, ['--model', 'm.gguf'])
        self.assertEqual(applied_off, [])

    def test_vram_physical_switch_and_basinkv_poly14_options(self):
        strata_help = (
            '  --vram-physical\n'
            '  --basinkv\n'
            '  --basinkv-hot-quant Q\n'
            '  --basinkv-qsa\n'
        )
        base = ['--model', 'm.gguf']
        # vram_physical is a 3-state switch (Auto / True / False) with no --no-vram-physical flag
        args_on, applied = E.apply('strata', base, {'vram_physical': True}, strata_help)
        self.assertIn('--vram-physical', args_on)
        args_false, applied_false = E.apply('strata', args_on, {'vram_physical': False}, strata_help, applied)
        self.assertNotIn('--vram-physical', args_false)
        self.assertIn('vram_physical', applied_false)
        # BasinKV hot-quant and QSA (qwen4exp only for QSA, inkling2 supported for basinkv + hot-quant)
        q4_args, _ = E.apply('strata', base, {'basinkv': True, 'basinkv_hot_quant': 'q8_0', 'basinkv_qsa': True}, strata_help, arch='qwen4exp')
        self.assertEqual(q4_args, ['--model', 'm.gguf', '--basinkv', '--basinkv-hot-quant', 'q8_0', '--basinkv-qsa'])
        ink_args, _ = E.apply('strata', base, {'basinkv': True, 'basinkv_hot_quant': 'q8_0', 'basinkv_qsa': True}, strata_help, arch='inkling2')
        self.assertEqual(ink_args, ['--model', 'm.gguf', '--basinkv', '--basinkv-hot-quant', 'q8_0'])


if __name__ == '__main__':
    unittest.main()
