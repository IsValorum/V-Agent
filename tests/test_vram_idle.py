"""The VRAM reserve follows the work: kept for a request, given back to the expert cache while nothing runs."""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))

import vram_policy  # noqa: E402


class IdleReleaseTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(vram_policy.keep_reserve)
        self.resize = mock.patch.object(vram_policy, 'resize', return_value={'reserve_mib': vram_policy.FLOOR_MIB})
        self.resize_mock = self.resize.start()
        self.addCleanup(self.resize.stop)

    def test_a_loaded_model_gets_the_reserve_back_when_nothing_runs(self):
        with mock.patch.object(vram_policy, 'current', return_value={'loaded': True, 'reserve_mib': 768}):
            vram_policy.release_when_idle(19382, delay=0)
            for _ in range(50):
                if self.resize_mock.called:
                    break
                time.sleep(0.02)
        self.resize_mock.assert_called_once_with(19382, vram_policy.FLOOR_MIB)

    def test_nothing_happens_when_the_reserve_is_already_the_floor_or_no_model_is_loaded(self):
        for state in ({'loaded': True, 'reserve_mib': vram_policy.FLOOR_MIB}, {'loaded': False, 'reserve_mib': 768}, {}):
            self.resize_mock.reset_mock()
            with mock.patch.object(vram_policy, 'current', return_value=state):
                vram_policy._release_now(19382)
            self.assertFalse(self.resize_mock.called, state)

    def test_a_request_that_starts_cancels_the_pending_release(self):
        with mock.patch.object(vram_policy, 'current', return_value={'loaded': True, 'reserve_mib': 768}):
            vram_policy.release_when_idle(19382, delay=0.3)
            vram_policy.keep_reserve()            # the next turn asks for what it needs
            time.sleep(0.6)
        self.assertFalse(self.resize_mock.called, 'the reserve must not be taken away under a request')

    def test_a_reserve_set_by_hand_stays_until_the_next_load(self):
        """The way out of a long context's CUDA graph shortage: neither the next turn nor the idle release undo it."""
        self.addCleanup(vram_policy.set_manual, None)
        vram_policy.set_manual(768)
        with mock.patch.object(vram_policy, 'current', return_value={'loaded': True, 'reserve_mib': 768}):
            vram_policy._release_now(19382)
            self.assertFalse(self.resize_mock.called, 'the idle release keeps the reserve set by hand')
            self.assertEqual(vram_policy.tune(19382, [], 131072)['applied'], False)
        self.assertFalse(self.resize_mock.called, 'the next turn keeps it too')
        self.assertEqual(vram_policy.auto_reserve([], 131072), 768)
        vram_policy.set_manual(None)              # the next load: back to the floor
        self.assertEqual(vram_policy.auto_reserve([], 131072), vram_policy.FLOOR_MIB)
        vram_policy.set_manual(10)                # default clamp keeps FLOOR_MIB for automatic idle rules
        self.assertEqual(vram_policy.wanted_mib(), vram_policy.FLOOR_MIB)
        vram_policy.set_manual(128, clamp=False)  # explicit Engine Options setting is honored verbatim
        self.assertEqual(vram_policy.wanted_mib(), 128)
        self.assertIsNone(vram_policy.plan(32768, 'q8_0', None)['vram_reserve_mib'])
        self.assertNotIn('--vram-reserve-mib', vram_policy.apply_to_args(['--model', 'm.gguf', '--vram-reserve-mib', '512'], vram_policy.plan(32768, 'q8_0', None)))
        self.assertEqual(vram_policy.plan(32768, 'q8_0', 128)['vram_reserve_mib'], 128)

    def test_an_engine_that_cannot_be_reached_is_left_alone(self):
        with mock.patch.object(vram_policy, 'current', side_effect=OSError('down')):
            vram_policy._release_now(19382)        # must not raise
        self.assertFalse(self.resize_mock.called)


if __name__ == '__main__':
    unittest.main()
