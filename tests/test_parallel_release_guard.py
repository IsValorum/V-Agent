"""A slot release from an old engine generation must not touch the replacement engine's claims (#5657)."""
import queue
import threading
import unittest
from unittest import mock

from serve.server import EngineDied, StrataEngine


class ParallelReleaseGuardTests(unittest.TestCase):
    def test_send_for_refuses_a_line_after_a_restart(self):
        engine = StrataEngine.__new__(StrataEngine)
        engine.gen = 2
        sent = []
        engine._send = sent.append
        with self.assertRaises(EngineDied):
            engine._send_for(1, "STOP")
        engine._send_for(2, "STOP")
        self.assertEqual(sent, ["STOP"])

    def test_a_restart_during_bstop_keeps_the_new_claims(self):
        engine = StrataEngine.__new__(StrataEngine)
        engine.gen = 1
        engine.slot_q = [queue.Queue(), queue.Queue()]
        engine.slot_busy = [True, False]
        engine.slot_held = [[], []]
        engine.slot_claims = {0}
        engine.slot_releasing = set()
        engine._orphan_seen = {0: 0.0}
        engine.slot_cv = threading.Condition()
        new_claims, new_releasing = {0}, set()

        def bstop_then_restart(line):
            engine.gen = 2
            engine.slot_q = [queue.Queue()]
            engine.slot_busy = [True]
            engine.slot_held = [[]]
            engine.slot_claims, engine.slot_releasing = new_claims, new_releasing

        with mock.patch.object(engine, "_send", bstop_then_restart):
            engine._release_slot_when_done(0, None, born=1)
        self.assertIn(0, new_claims)
        self.assertNotIn(0, new_releasing)


if __name__ == "__main__":
    unittest.main()
