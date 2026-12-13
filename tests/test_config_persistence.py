"""A Strata update must not lose what the user configured: only the executable and its libraries move."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent'), str(ROOT / 'tools')]

import desktop_runtime  # noqa: E402
import engine_options  # noqa: E402

DRAFT = '--draft-model'
OPTIONS = {'flag__ple_direct': True, 'flag__stage_ring': '1', 'flag__loop_passes': '4'}


def config(folder, exe):
    """A managed Strata run config with everything a user can have set on it."""
    path = Path(folder) / 'strata-qwen4.json'
    path.write_text(json.dumps({
        'exe': str(exe), 'lib_dirs': [str(Path(exe).parent / 'lib')],
        '_val_managed_engine': True, '_val_engine_options': ['flag__ple_direct', 'flag__stage_ring', 'flag__loop_passes'],
        'args': ['--model', 'C:/models/qwen4.gguf', '--max-context', '131072', '--kv', 'q8_0',
                 '--vram-reserve-mib', '512', '--prompt-cache', '1', DRAFT, 'C:/models/mtp-head.gguf',
                 '--window', '3', '--ple-direct', '--stage-ring', '1', '--loop-passes', '4'],
    }), encoding='utf-8')
    return path


class ConfigSurvivesUpdateTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        root = Path(self.folder.name)
        self.data, self.runtime = root / 'data', root / 'runtime'
        (self.data / 'engine-updates' / 'strata' / 'v0.2.20-poly.11').mkdir(parents=True)
        (self.runtime / 'strata').mkdir(parents=True)
        self.old_exe = self.data / 'engine-updates' / 'strata' / 'v0.2.20-poly.11' / 'bin' / 'strata-poly.exe'
        self.old_exe.parent.mkdir(parents=True)
        self.old_exe.write_bytes(b'old')
        self.new_exe = self.data / 'engine-updates' / 'strata' / 'v0.2.20-poly.12' / 'bin' / 'strata-poly.exe'
        self.new_exe.parent.mkdir(parents=True)
        self.new_exe.write_bytes(b'new')
        for name, value in (('DATA_ROOT', self.data), ('RUNTIME_ROOT', self.runtime)):
            patcher = mock.patch.object(desktop_runtime, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_only_the_executable_and_its_libraries_move(self):
        path = config(self.folder.name, self.old_exe)
        before = json.loads(path.read_text(encoding='utf-8'))
        changed = desktop_runtime.sync_managed_configs(Path(self.folder.name), self.new_exe, lambda: 'vision.exe')
        self.assertEqual([str(path)], [str(p) for p in changed])
        after = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(after['exe'], str(self.new_exe))
        self.assertEqual(after['lib_dirs'], [str(self.new_exe.parent / 'lib'), str(self.new_exe.parent)])
        for key in ('args', '_val_engine_options', '_val_managed_engine'):
            self.assertEqual(after[key], before[key], key)
        # what the user set is still there, word for word
        for flag in ('--max-context', '--kv', '--vram-reserve-mib', DRAFT, '--window', '--ple-direct',
                     '--stage-ring', '--loop-passes', '--prompt-cache'):
            self.assertIn(flag, after['args'], flag)

    def test_the_next_load_still_applies_what_was_saved(self):
        path = config(self.folder.name, self.old_exe)
        desktop_runtime.sync_managed_configs(Path(self.folder.name), self.new_exe, lambda: 'vision.exe')
        cfg = json.loads(path.read_text(encoding='utf-8'))
        # the new build's help still lists the options the user chose
        help_text = '  --ple-direct  read the table\n  --stage-ring 0|1  ring\n  --loop-passes N  passes\n'
        args, applied = engine_options.apply('strata', cfg['args'], OPTIONS, help_text, cfg['_val_engine_options'],
                                             arch='qwen4exp')
        self.assertIn('--ple-direct', args)
        self.assertIn('--stage-ring', args)
        self.assertIn('--loop-passes', args)
        self.assertEqual(sorted(applied), ['flag__loop_passes', 'flag__ple_direct', 'flag__stage_ring'])
        # and the settings that are not engine options are untouched
        for flag in (DRAFT, '--max-context', '--kv', '--vram-reserve-mib', '--window'):
            self.assertIn(flag, args, flag)

    def test_an_option_the_new_build_drops_is_not_passed_but_stays_saved(self):
        path = config(self.folder.name, self.old_exe)
        cfg = json.loads(path.read_text(encoding='utf-8'))
        # the new build no longer has --loop-passes
        help_text = '  --ple-direct  read the table\n  --stage-ring 0|1  ring\n'
        args, applied = engine_options.apply('strata', cfg['args'], OPTIONS, help_text, cfg['_val_engine_options'],
                                             arch='qwen4exp')
        self.assertNotIn('--loop-passes', args)
        self.assertNotIn('--loop-passes', applied)
        self.assertEqual(OPTIONS['flag__loop_passes'], '4', 'the saved setting is untouched: it comes back with the flag')
        for flag in (DRAFT, '--max-context', '--kv', '--vram-reserve-mib'):
            self.assertIn(flag, args, flag)

    def test_strata_load_args_use_engine_default_in_auto_and_apply_explicit_counts(self):
        base_args = ['--model', 'C:/models/qwen.gguf', '--kv', 'q8_0', '--prompt-cache', '1', '--max-context', '16384']
        auto_args = desktop_runtime.sync_strata_load_args(base_args, {})
        self.assertNotIn('--prompt-cache', auto_args)
        explicit_4 = desktop_runtime.sync_strata_load_args(auto_args, {'auto': True, 'checkpoints': 4})
        self.assertEqual(explicit_4[-2:], ['--prompt-cache', '4'])
        explicit_1 = desktop_runtime.sync_strata_load_args(explicit_4, {'auto': False, 'checkpoints': 1})
        self.assertEqual(explicit_1[-2:], ['--prompt-cache', '1'])
        back_to_auto = desktop_runtime.sync_strata_load_args(explicit_1, {'auto': False, 'checkpoints': -1})
        self.assertNotIn('--prompt-cache', back_to_auto)
        model_import_src = (ROOT / 'agent' / 'model_import.py').read_text(encoding='utf-8')
        self.assertNotIn("'--prompt-cache'", model_import_src)
        self.assertNotIn("'--vram-reserve-mib'", model_import_src)
        dr_src = (ROOT / 'agent' / 'desktop_runtime.py').read_text(encoding='utf-8')
        self.assertNotIn('vram_policy.set_reserve(args,vram_policy.FLOOR_MIB)', dr_src)


if __name__ == '__main__':
    unittest.main()
