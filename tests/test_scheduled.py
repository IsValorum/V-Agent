"""Scheduled tasks: validation, due times, storage and the error path of a run."""
import datetime as dt
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'agent'), str(Path(__file__).resolve().parents[1])]

import scheduled  # noqa: E402


def at(hour, minute, day=10):
    return dt.datetime(2026, 12, day, hour, minute).timestamp()


class ValidateTests(unittest.TestCase):
    def test_names_prompts_and_schedules(self):
        ok = scheduled.validate({'name': 'Resumen', 'prompt': 'Haz algo', 'every_minutes': 30})
        self.assertEqual((ok['every_minutes'], ok['daily_at'], ok['enabled']), (30, '', True))
        with self.assertRaises(ValueError):
            scheduled.validate({'name': '', 'prompt': 'x', 'every_minutes': 30})
        with self.assertRaises(ValueError):
            scheduled.validate({'name': 'n', 'prompt': '', 'every_minutes': 30})
        with self.assertRaises(ValueError):
            scheduled.validate({'name': 'n', 'prompt': 'x', 'every_minutes': 2})
        with self.assertRaises(ValueError):
            scheduled.validate({'name': 'n', 'prompt': 'x', 'every_minutes': 2000})
        with self.assertRaises(ValueError):
            scheduled.validate({'name': 'n', 'prompt': 'x', 'daily_at': '25:00'})
        daily = scheduled.validate({'name': 'n', 'prompt': 'x', 'daily_at': '09:30', 'enabled': False})
        self.assertEqual((daily['daily_at'], daily['enabled'], daily['every_minutes']), ('09:30', False, None))


class DueTests(unittest.TestCase):
    def test_intervals(self):
        job = {'every_minutes': 30, 'last_at': at(9, 0)}
        self.assertFalse(scheduled.due(job, at(9, 20)))
        self.assertTrue(scheduled.due(job, at(9, 30)))
        self.assertTrue(scheduled.due({'every_minutes': 30, 'last_at': 0}, at(3, 0)))

    def test_daily_times(self):
        job = {'daily_at': '09:00', 'last_at': at(8, 0, day=9)}
        self.assertFalse(scheduled.due(job, at(8, 59)))
        self.assertTrue(scheduled.due(job, at(9, 0)))
        job = {'daily_at': '09:00', 'last_at': at(9, 5)}
        self.assertFalse(scheduled.due(job, at(18, 0)))
        self.assertTrue(scheduled.due(job, at(9, 0, day=11)))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tasks = scheduled.ScheduledTasks(path=Path(self.tmp.name) / 'tasks.json')
        self.addCleanup(self.tmp.cleanup)

    def test_save_edit_toggle_and_delete(self):
        job = self.tasks.save({'name': 'Uno', 'prompt': 'x', 'every_minutes': 15})
        self.assertTrue(job['id'])
        self.assertTrue(job['conversation_id'].startswith('task-'))
        saved = self.tasks.save({'id': job['id'], 'name': 'Dos', 'prompt': 'y', 'daily_at': '08:15'})
        self.assertEqual((saved['name'], saved['daily_at']), ('Dos', '08:15'))
        self.assertFalse(self.tasks.set_enabled(job['id'], False)['enabled'])
        listed = self.tasks.snapshot()['tasks']
        self.assertEqual(len(listed), 1)
        self.assertIs(listed[0]['running'], False)
        self.tasks.delete(job['id'])
        self.assertEqual(self.tasks.snapshot()['tasks'], [])
        with self.assertRaises(ValueError):
            self.tasks.delete(job['id'])

    def test_a_new_task_does_not_run_on_creation(self):
        from unittest.mock import patch
        # A fixed midday timestamp keeps the "23:59 is still ahead today" assertion true at any hour.
        fixed = dt.datetime(2026, 12, 10, 12, 0).timestamp()
        with patch.object(scheduled.time, 'time', return_value=fixed):
            job = self.tasks.save({'name': 'Cada 15', 'prompt': 'x', 'every_minutes': 15})
            self.assertGreaterEqual(job['last_at'], fixed)
            self.assertFalse(scheduled.due(job, fixed))
            self.assertTrue(scheduled.due(job, job['last_at'] + 15 * 60))
            daily = self.tasks.save({'name': 'Diaria', 'prompt': 'x', 'daily_at': '23:59'})
            self.assertEqual(daily['last_at'], 0)  # still fires today at its hour if that hour is ahead
        self.assertTrue(scheduled.FUNCTIONS.get('memory') is False and scheduled.FUNCTIONS.get('skills') is False)

    def test_a_run_without_the_server_records_its_error(self):
        job = self.tasks.save({'name': 'Uno', 'prompt': 'x', 'every_minutes': 15})
        self.tasks.run_now(job['id'])
        deadline = time.time() + 5
        stored = None
        while time.time() < deadline:
            stored = next(item for item in self.tasks.snapshot()['tasks'] if item['id'] == job['id'])
            if stored['last_status']:
                break
            time.sleep(0.05)
        self.assertEqual(stored['last_status'], 'error')
        self.assertIn('scheduler is not running', stored['last_error'])

    def test_editing_daily_time_resets_last_at_only_when_new_time_is_ahead_today(self):
        from unittest.mock import patch
        now_dt = dt.datetime(2026, 12, 10, 12, 0)
        with patch.object(scheduled, 'time', wraps=time) as mtime:
            mtime.time.return_value = now_dt.timestamp()
            job = self.tasks.save({'name': 'Diaria', 'prompt': 'x', 'daily_at': '09:00'})
            self.assertGreater(job['last_at'], 0)
            # Editing to a later time today lets it run later today.
            edited_ahead = self.tasks.save({'id': job['id'], 'name': 'Diaria', 'prompt': 'x', 'daily_at': '15:30'})
            self.assertEqual(edited_ahead['last_at'], 0)
            self.assertFalse(scheduled.due(edited_ahead, dt.datetime(2026, 12, 10, 15, 0).timestamp()))
            self.assertTrue(scheduled.due(edited_ahead, dt.datetime(2026, 12, 10, 15, 30).timestamp()))
            # Simulate it ran at 15:31, then edit to an earlier time (10:00): must stay tomorrow, not re-run immediately.
            edited_ahead['last_at'] = dt.datetime(2026, 12, 10, 15, 31).timestamp()
            with self.tasks.lock:
                self.tasks._save([edited_ahead])
            edited_past = self.tasks.save({'id': job['id'], 'name': 'Diaria', 'prompt': 'x', 'daily_at': '10:00'})
            self.assertGreater(edited_past['last_at'], 0)
            self.assertFalse(scheduled.due(edited_past, dt.datetime(2026, 12, 10, 16, 0).timestamp()))

    def test_post_turn_sends_persist_run_and_title(self):
        import json as json_mod
        from unittest.mock import patch
        captured = {}

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def __iter__(self):
                return iter([b'data: {"type": "done"}\n'])

        def fake_urlopen(req, timeout=0):
            captured['url'] = req.full_url
            captured['body'] = json_mod.loads(req.data.decode('utf-8'))
            return Resp()

        self.tasks.port = 19999
        with patch.object(scheduled.urllib.request, 'urlopen', side_effect=fake_urlopen):
            self.tasks._post_turn({'conversation_id': 'task-1', 'name': 'Mi tarea', 'prompt': 'Haz resumen'})
        self.assertTrue(captured['url'].endswith('/api/chat'))
        self.assertIs(captured['body']['persist_run'], True)
        self.assertEqual(captured['body']['title'], 'Mi tarea')


if __name__ == '__main__':
    unittest.main()
