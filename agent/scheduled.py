"""Scheduled tasks: agent turns that run on a timer while V-Agent is open.

One JSON file holds the jobs. A job is an interval (every N minutes) or a daily time; each has its
own conversation, and the reply is saved there like any other chat. Runs go through the local
/api/chat path (the same one the window uses) with automatic permissions; the access mode chosen in
the app (Sandbox by default) still applies, and no prompts are asked.
"""
import datetime as dt
import json
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from runtime_paths import DATA_ROOT
from ui_preferences import atomic_json

MIN_INTERVAL = 5
TICK_SECONDS = 25
BUSY_RETRY_SECONDS = 15
BUSY_WAIT_SECONDS = 30 * 60
FUNCTIONS = {'search': True, 'visit': True, 'files': True, 'browser': True, 'web': True, 'hf': True,
             # Unattended runs must not write the assistant's notes or create skills on their own.
             'memory': False, 'skills': False}


class Busy(RuntimeError):
    """The core is answering another request; this run can wait for its turn."""


def _local(ts):
    return dt.datetime.fromtimestamp(ts)


def validate(body):
    if not isinstance(body, dict):
        raise ValueError('Invalid task.')
    name = str(body.get('name') or '').strip()
    if not name or len(name) > 80:
        raise ValueError('The task needs a name (up to 80 characters).')
    prompt = str(body.get('prompt') or '').strip()
    if not prompt or len(prompt) > 8000:
        raise ValueError('The task needs instructions (up to 8000 characters).')
    daily = str(body.get('daily_at') or '').strip()
    every = None
    if daily:
        try:
            dt.datetime.strptime(daily, '%H:%M')
        except ValueError:
            raise ValueError('The daily time must be HH:MM.') from None
    else:
        try:
            every = int(body.get('every_minutes'))
        except (TypeError, ValueError):
            raise ValueError('Choose an interval of at least 5 minutes or a daily time.') from None
        if not MIN_INTERVAL <= every <= 1440:
            raise ValueError('The interval runs from 5 to 1440 minutes.')
    return {'name': name, 'prompt': prompt, 'every_minutes': every, 'daily_at': daily,
            'enabled': bool(body.get('enabled', True))}


def due(job, now):
    """Whether a job is overdue at `now` (seconds since the epoch)."""
    last = float(job.get('last_at') or 0)
    if job.get('daily_at'):
        target = dt.datetime.strptime(job['daily_at'], '%H:%M').time()
        current = _local(now)
        if current.time() < target:
            return False
        return (not last) or _local(last).date() < current.date()
    every = int(job.get('every_minutes') or 0)
    return bool(every) and (not last or now - last >= every * 60)


class ScheduledTasks:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else DATA_ROOT / 'scheduled-tasks.json'
        self.lock = threading.RLock()
        self.port = None
        self.thread = None
        self.running = {}

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            return []
        return [job for job in data if isinstance(job, dict)] if isinstance(data, list) else []

    def _save(self, jobs):
        atomic_json(self.path, jobs)

    def snapshot(self):
        with self.lock:
            jobs = self._load()
            for job in jobs:
                job['running'] = bool(self.running.get(job.get('id')))
            return {'tasks': jobs}

    def save(self, body):
        fields = validate(body)
        with self.lock:
            jobs = self._load()
            ident = str(body.get('id') or '').strip()
            if ident:
                job = next((item for item in jobs if item.get('id') == ident), None)
                if job is None:
                    raise ValueError('That task does not exist any more.')
                prev_daily = job.get('daily_at') or ''
                job.update(fields)
                if fields['daily_at'] and fields['daily_at'] != prev_daily:
                    target = dt.datetime.strptime(fields['daily_at'], '%H:%M').time()
                    if dt.datetime.fromtimestamp(time.time()).time() < target:
                        job['last_at'] = 0
                elif fields['every_minutes'] and prev_daily:
                    job['last_at'] = time.time()
            else:
                now = time.time()
                # The first run never happens on creation: an interval waits its turn, a daily time
                # still fires today only if its hour has not passed yet.
                initial = now
                if fields['daily_at']:
                    target = dt.datetime.strptime(fields['daily_at'], '%H:%M').time()
                    initial = 0 if dt.datetime.fromtimestamp(now).time() < target else now
                job = {'id': uuid.uuid4().hex[:16], 'created_at': now, 'last_at': initial,
                       'last_status': '', 'last_error': '', 'last_finished': 0,
                       'conversation_id': 'task-' + uuid.uuid4().hex[:12], **fields}
                jobs.append(job)
            self._save(jobs)
            return job

    def delete(self, ident):
        with self.lock:
            jobs = self._load()
            if not any(job.get('id') == ident for job in jobs):
                raise ValueError('That task does not exist any more.')
            self._save([job for job in jobs if job.get('id') != ident])

    def set_enabled(self, ident, enabled):
        with self.lock:
            jobs = self._load()
            job = next((item for item in jobs if item.get('id') == ident), None)
            if job is None:
                raise ValueError('That task does not exist any more.')
            job['enabled'] = bool(enabled)
            self._save(jobs)
            return job

    def run_now(self, ident):
        with self.lock:
            job = next((item for item in self._load() if item.get('id') == ident), None)
        if job is None:
            raise ValueError('That task does not exist any more.')
        self._spawn(job)

    def _spawn(self, job):
        ident = job.get('id')
        with self.lock:
            if self.running.get(ident):
                return
            self.running[ident] = True
        threading.Thread(target=self._run, args=(job,), daemon=True, name='scheduled-' + str(ident)).start()

    def _run(self, job):
        ident = job.get('id')
        started = time.time()
        status, error = 'ok', ''
        try:
            # The core serves one turn at a time. A task that falls due while the user is
            # chatting, or together with another task, used to fail with HTTP 409. Wait for
            # the turn slot, up to the same 30 minutes its own request may take.
            deadline = time.monotonic() + BUSY_WAIT_SECONDS
            while True:
                try:
                    self._post_turn(job)
                    break
                except Busy:
                    with self.lock:
                        alive = any(item.get('id') == ident for item in self._load())
                    if not alive:
                        raise RuntimeError('That task was deleted before it could run.') from None
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise
                    time.sleep(min(BUSY_RETRY_SECONDS, remaining))
        except Exception as exc:  # the job's own error goes to its card, never to the app
            status, error = 'error', str(exc)[:300]
        finally:
            with self.lock:
                jobs = self._load()
                stored = next((item for item in jobs if item.get('id') == ident), None)
                if stored is not None:
                    stored['last_at'] = started
                    stored['last_finished'] = time.time()
                    stored['last_status'] = status
                    stored['last_error'] = error
                    self._save(jobs)
                self.running.pop(ident, None)

    def _post_turn(self, job):
        if not self.port:
            raise RuntimeError('The scheduler is not running.')
        base = 'http://127.0.0.1:%d' % int(self.port)
        payload = json.dumps({'conversation_id': job['conversation_id'],
                              'title': job.get('name') or 'Tarea',
                              'source': 'scheduled',
                              'persist_run': True,
                              'messages': [{'role': 'user', 'content': job['prompt']}],
                              'functions': FUNCTIONS, 'permission_mode': 'run',
                              'agent_profile': 'balanced'}).encode()
        request = urllib.request.Request(base + '/api/chat', payload,
                                         {'Content-Type': 'application/json', 'Origin': base})
        try:
            with urllib.request.urlopen(request, timeout=1800) as response:
                for line in response:
                    if line.startswith(b'data: ') and b'"type": "error"' in line:
                        try:
                            message = json.loads(line[6:]).get('text') or 'The turn failed.'
                        except ValueError:
                            message = 'The turn failed.'
                        raise RuntimeError(message)
        except urllib.error.HTTPError as error:
            detail = error.read(600).decode('utf-8', 'replace')
            if error.code == 409:
                try:
                    payload = json.loads(detail)
                except ValueError:
                    payload = {}
                if isinstance(payload, dict) and payload.get('busy') is True:
                    raise Busy(str(payload.get('error') or detail or 'The core is busy.')) from None
            raise RuntimeError(detail or ('HTTP %d' % error.code)) from None

    def start(self, port):
        if self.thread and self.thread.is_alive():
            return
        self.port = int(port)

        def loop():
            while True:
                try:
                    now = time.time()
                    with self.lock:
                        pending = [job for job in self._load() if job.get('enabled', True) and due(job, now)]
                    for job in pending:
                        self._spawn(job)
                except Exception:
                    pass
                time.sleep(TICK_SECONDS)

        self.thread = threading.Thread(target=loop, daemon=True, name='scheduled-tasks')
        self.thread.start()


SCHEDULED = ScheduledTasks()
