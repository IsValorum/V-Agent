"""Qwen4's n-gram table on SSD or RAM, the ordered engine options, progress updates and engine update checks."""
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))

import engine_options  # noqa: E402
import engram  # noqa: E402

LLAMA_HELP = '-ot, --override-tensor <tensor>=<buffer>\n--load-mode {mmap,direct}\n--lazy-mode {on,off,auto}\n'


class TablePlacementTests(unittest.TestCase):
    def test_choosing_ram_passes_lazy_mode_off_and_nothing_else_overrides_it(self):
        args = engine_options.arguments('llama', {'ple_placement': 'off', 'lazy_mode': 'on'}, LLAMA_HELP, arch='qwen4exp')
        self.assertEqual(args, ['--lazy-mode', 'off'])
        with patch.object(engram, 'has_table', return_value=True):
            defaults = engram.llama_arguments('m.gguf', {'ple_placement': 'off'}, LLAMA_HELP)
        self.assertNotIn('--lazy-mode', defaults)
        self.assertIn('-ot', defaults)

    def test_left_on_auto_the_table_stays_on_the_ssd(self):
        with patch.object(engram, 'has_table', return_value=True):
            self.assertEqual(engram.llama_arguments('m.gguf', {}, LLAMA_HELP)[-2:], ['--lazy-mode', 'on'])

    def test_the_choice_only_applies_to_qwen4(self):
        self.assertEqual(engine_options.arguments('llama', {'ple_placement': 'off'}, LLAMA_HELP, arch='qwen35moe'), [])

    def test_strata_explains_instead_of_offering_a_switch_it_does_not_have(self):
        note = next(o for o in engine_options.STRATA if o['key'] == 'ple_note')
        self.assertTrue(engine_options.supported(note, '--model PATH'))
        self.assertEqual(engine_options.arguments('strata', {'ple_note': True}, '--model PATH', arch='qwen4exp'), [])


class OrderTests(unittest.TestCase):
    def test_options_follow_their_importance_and_none_is_lost(self):
        for kind, options in engine_options.CATALOG.items():
            order = engine_options.IMPORTANCE[kind]
            ranks = [order.index(o['key']) if o['key'] in order else len(order) for o in options]
            self.assertEqual(ranks, sorted(ranks), kind)
            self.assertEqual(len({o['key'] for o in options}), len(options), kind)
        self.assertEqual(engine_options.GROUPS[0][0], 'performance')
        self.assertEqual(engine_options.GROUPS[-1][0], 'extra')

    def test_every_option_text_is_translated(self):
        import json
        catalog = json.loads((Path(__file__).resolve().parents[1] / 'agent/ui/locales.json').read_text(encoding='utf-8'))
        texts = {o[k] for options in engine_options.CATALOG.values() for o in options for k in ('label', 'help') if o.get(k)}
        texts |= {v for options in engine_options.CATALOG.values() for o in options for v in (o.get('labels') or {}).values()}
        missing = sorted(t for t in texts if t not in catalog or len(catalog[t]) < 13)
        self.assertEqual(missing, [])


class ProgressAndUpdateTests(unittest.TestCase):
    def test_tool_rule_asks_for_short_updates_between_tool_groups(self):
        import agent
        rule = agent.tool_rule([{'function': {'name': 'pc__fs_read'}}])
        self.assertIn(agent.PROGRESS_RULE, rule)
        self.assertEqual(agent.tool_rule([]), '')

    def test_opening_looks_for_engine_updates_even_after_a_recent_check(self):
        import engine_updates
        updater = engine_updates.Updates.__new__(engine_updates.Updates)
        import threading
        updater.lock = threading.RLock()
        updater.busy = False
        updater.installing = False
        updater.progress = None
        updater.state = {'checked_at': time.time() - 60, 'releases': {}}
        started = []
        with patch.object(engine_updates.threading, 'Thread') as thread, patch.object(updater, 'save'), \
                patch.object(engine_updates, 'active_installations', return_value={}):
            thread.return_value.start.side_effect = lambda: started.append(True)
            updater.check()
            self.assertEqual(started, [], 'a check a minute old is reused while V-Agent runs')
            updater.check(max_age=0)
            self.assertEqual(started, [True], 'start-up always looks again')

    def test_updates_are_looked_for_every_30_minutes(self):
        import desktop_runtime
        self.assertEqual(desktop_runtime.UPDATE_EVERY, 30 * 60)
        source = Path(desktop_runtime.__file__).read_text(encoding='utf-8')
        self.assertIn('updates.check(max_age=UPDATE_EVERY-60)', source)
        self.assertIn('args=(update_step,UPDATE_EVERY)', source)


if __name__ == '__main__':
    unittest.main()
