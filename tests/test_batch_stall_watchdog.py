"""The batch control reader runs the same stall watchdog as the single-request path."""
import queue
import threading
import unittest
from unittest import mock

from serve.server import EngineSilent, StrataEngine


class EmptyLines:
    def get(self, timeout=None):
        raise queue.Empty


class OnceEmptyThenLine:
    def __init__(self, line):
        self.line = line
        self.empty = True

    def get(self, timeout=None):
        if self.empty:
            self.empty = False
            raise queue.Empty
        return self.line


class BatchStallWatchdogTests(unittest.TestCase):
    def test_control_reader_checks_for_a_frozen_engine(self):
        engine = StrataEngine.__new__(StrataEngine)
        engine.lines = EmptyLines()
        engine._stall_check = mock.Mock(side_effect=EngineSilent("frozen"))
        reader = engine._control(threading.Event(), lambda token: None)
        with self.assertRaises(EngineSilent):
            next(reader)
        engine._stall_check.assert_called_once()

    def test_control_does_not_stop_the_replacement_engine(self):
        engine = StrataEngine.__new__(StrataEngine)
        engine.gen = 2
        engine.lines = object()               # the new engine's queue
        engine._ctl_mode = "batch"
        engine._stall_check = mock.Mock()
        sent = []
        engine._send = sent.append
        cancel = threading.Event()
        cancel.set()
        old_lines = OnceEmptyThenLine("BADM 0 0")
        reader = engine._control(cancel, lambda token: None, lines_q=old_lines)
        self.assertEqual(list(reader), [])
        self.assertEqual(engine._ctl_result, ("badm", False))
        self.assertEqual(sent, [])


class DrainTimeoutQuarantineTests(unittest.TestCase):
    def test_drain_timeout_ends_only_a_live_same_generation_engine(self):
        engine = StrataEngine.__new__(StrataEngine)
        engine.gen = 1
        engine.lines = EmptyLines()
        engine.alive = lambda: True
        engine._silent = mock.Mock(side_effect=EngineSilent("drain timeout"))
        with self.assertRaises(EngineSilent):
            engine._drain_control("DONE", timeout=0.01, born=1)
        engine._silent.assert_called_once()

    def test_drain_timeout_after_restart_does_not_end_the_replacement(self):
        engine = StrataEngine.__new__(StrataEngine)
        engine.gen = 2
        engine.lines = EmptyLines()
        engine._silent = mock.Mock()
        self.assertIsNone(engine._drain_control("DONE", timeout=0.01, born=1))
        engine._silent.assert_not_called()

    def test_bdone_timeout_quarantines_the_slot_instead_of_freeing_it(self):
        engine = StrataEngine.__new__(StrataEngine)
        engine.gen = 1
        engine.slot_q = [queue.Queue()]
        engine.slot_busy = [True]
        engine.slot_held = [[]]
        engine.slot_claims = {0}
        engine.slot_releasing = set()
        engine._orphan_seen = {}
        engine.slot_cv = threading.Condition()
        engine.alive = lambda: True
        engine._send_for = mock.Mock()
        called = threading.Event()
        engine._silent = mock.Mock(side_effect=lambda what: (called.set(), EngineSilent(what))[1])
        engine._release_slot_when_done(0, None, born=1, timeout=0.01)
        self.assertTrue(called.wait(2), "the wait thread must notice the missing BDONE")
        self.assertTrue(engine.slot_busy[0])
        self.assertIn(0, engine.slot_releasing)


class GlobalSilenceWatchdogTests(unittest.TestCase):
    def test_generate_wrapper_counts_active_requests(self):
        engine = StrataEngine.__new__(StrataEngine)
        engine.active_requests = 0

        def inner(ids, max_new, sampling, cancel, embeddings=None):
            self.assertEqual(engine.active_requests, 1)
            yield 7

        engine._generate_inner = inner
        stream = engine.generate([1], 1, {}, threading.Event())
        self.assertEqual(engine.active_requests, 0)
        self.assertEqual(next(stream), 7)
        self.assertEqual(engine.active_requests, 1)
        self.assertEqual(list(stream), [])
        self.assertEqual(engine.active_requests, 0)

    def test_pump_records_the_last_line_time(self):
        engine = StrataEngine.__new__(StrataEngine)
        engine.proc = mock.Mock(stdout=["READY 4096 stop\n"])
        engine.lines = queue.Queue()
        engine.slot_q = []
        engine.ended = False
        engine.last_line_at = 0.0
        engine._pump()
        self.assertGreater(engine.last_line_at, 0.0)
        self.assertTrue(engine.ended)

    def test_global_watchdog_only_checks_while_a_request_is_active(self):
        from serve import server
        engine = StrataEngine.__new__(StrataEngine)
        engine.alive = lambda: True
        engine._stall_check = mock.Mock(side_effect=KeyboardInterrupt)
        engine.active_requests = 1
        engine.last_line_at = 1.0
        with mock.patch.object(server, "ENGINE_STALL_S", 1.0), \
             mock.patch.object(server.time, "sleep", return_value=None):
            with self.assertRaises(KeyboardInterrupt):
                engine._silence_watchdog()
        engine._stall_check.assert_called_once()
        engine._stall_check.reset_mock()
        engine.active_requests = 0
        with mock.patch.object(server, "ENGINE_STALL_S", 1.0), \
             mock.patch.object(server.time, "sleep", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                engine._silence_watchdog()
        engine._stall_check.assert_not_called()


if __name__ == "__main__":
    unittest.main()
