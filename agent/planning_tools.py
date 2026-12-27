"""Small per-conversation working state: the agent's plan and explicit goal.

These tools do not grant permissions or hide actions from the user: they only
give the model a stable place to keep an objective and checklist between turns.
When bound to a file via bind_file(), state persists atomically per conversation
across restarts.
"""
import json
import os
from pathlib import Path
import threading

PLAN_NAME = 'agent__plan'
GOAL_NAME = 'agent__goal'
MAX_TODOS = 20
MAX_TODO_CONTENT = 300
MAX_GOAL = 1000
STATUSES = ('pending', 'in_progress', 'completed')

PLAN_TOOL = {'type': 'function', 'function': {
    'name': PLAN_NAME,
    'description': (
        "This chat's visible task checklist/plan panel (not a memory note or reply table). "
        "Send the complete ordered list every update (pending, in_progress or completed; at most one in_progress). "
        "Keep it current while you work: as soon as a step is finished mark it completed and the next one "
        "in_progress in the same update; do not wait until the end. Skip trivial replies."),
    'parameters': {'type': 'object', 'properties': {
        'todos': {'type': 'array', 'maxItems': MAX_TODOS,
                  'description': "Steps with content and status. Complete list each time; mark finished steps right away.",
                  'items': {
            'type': 'object', 'properties': {
                'content': {'type': 'string', 'description': 'Short concrete step'},
                'status': {'type': 'string', 'enum': list(STATUSES), 'description': 'pending, in_progress (at most one) or completed'},
            }, 'required': ['content', 'status']}},
    }, 'required': ['todos']},
}}

GOAL_TOOL = {'type': 'function', 'function': {
    'name': GOAL_NAME,
    'description': (
        "This chat's goal tracker in its goal panel (not memory notes): set/get/pause/resume/complete/clear. "
        "Status changes ONLY via pause/resume/complete actions, never via set or status words in goal text. Not for per-step checklists."),
    'parameters': {'type': 'object', 'properties': {
        'action': {'type': 'string', 'enum': ['get', 'set', 'complete', 'pause', 'resume', 'clear'],
                   'default': 'get',
                   'description': 'Goal operation.'},
        'goal': {'type': 'string', 'description': 'Concrete objective. Required for set'},
    }},
}}

_LOCK = threading.RLock()
_PLANS = {}
_GOALS = {}
_STATE_FILE = None
_LOADED = False


def bind_file(path):
    """Bind per-conversation plans and goals to a JSON file so they survive app restarts."""
    global _STATE_FILE, _LOADED
    with _LOCK:
        _STATE_FILE = Path(path) if path else None
        _LOADED = False
        _ensure_loaded()


def _ensure_loaded():
    global _LOADED
    if _LOADED:
        return
    _LOADED = True
    if _STATE_FILE is None:
        return
    try:
        raw = json.loads(_STATE_FILE.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, TypeError):
        return
    if not isinstance(raw, dict):
        return
    plans = raw.get('plans')
    if isinstance(plans, dict):
        for cid, items in plans.items():
            if isinstance(cid, str) and cid and isinstance(items, list):
                cleaned = [
                    {'content': str(it.get('content', ''))[:MAX_TODO_CONTENT],
                     'status': str(it.get('status', 'pending'))}
                    for it in items[:MAX_TODOS]
                    if isinstance(it, dict) and str(it.get('content', '')).strip()
                    and str(it.get('status', 'pending')) in STATUSES
                ]
                if cleaned:
                    _PLANS[cid] = cleaned
    goals = raw.get('goals')
    if isinstance(goals, dict):
        for cid, item in goals.items():
            if (isinstance(cid, str) and cid and isinstance(item, dict)
                    and str(item.get('text', '')).strip()
                    and item.get('status') in ('active', 'paused', 'completed')):
                _GOALS[cid] = {'text': str(item['text'])[:MAX_GOAL], 'status': item['status']}


def _save_locked():
    if _STATE_FILE is None:
        return
    try:
        _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({'plans': _PLANS, 'goals': _GOALS}, ensure_ascii=False, indent=2)
        tmp = _STATE_FILE.with_name(_STATE_FILE.name + '.tmp')
        tmp.write_text(payload, encoding='utf-8')
        os.replace(tmp, _STATE_FILE)
    except OSError:
        pass


def remove_conversation(chat_id):
    """Drop stored plan and goal when a conversation is permanently deleted."""
    if not isinstance(chat_id, str) or not chat_id:
        return
    with _LOCK:
        _ensure_loaded()
        had_plan = _PLANS.pop(chat_id, None) is not None
        had_goal = _GOALS.pop(chat_id, None) is not None
        if had_plan or had_goal:
            _save_locked()


def _conversation(chat_id):
    if not isinstance(chat_id, str) or not chat_id:
        raise ValueError('This tool needs an active conversation.')
    return chat_id


def _clean_text(value, limit, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('%s must be a non-empty string.' % label)
    return ' '.join(value.split())[:limit]


def plan(chat_id, args):
    """Replace the conversation's todo list and return a compact model-facing checklist."""
    key = _conversation(chat_id)
    if not isinstance(args, dict):
        raise ValueError('arguments must be an object with "todos".')
    raw = args.get('todos')
    if not isinstance(raw, list):
        raise ValueError('"todos" must be an array of steps.')
    if len(raw) > MAX_TODOS:
        raise ValueError('A plan can contain at most %d steps.' % MAX_TODOS)
    todos = []
    for index, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise ValueError('Todo %d must be an object.' % index)
        # Models often send "title" (or "text"/"step") instead of "content"; accepting them keeps one
        # wrong key from throwing away the whole plan, which is what happened before.
        raw_content = item.get('content')
        if not isinstance(raw_content, str) or not raw_content.strip():
            for alias in ('title', 'text', 'step', 'task', 'label'):
                if isinstance(item.get(alias), str) and item[alias].strip():
                    raw_content = item[alias]
                    break
        content = _clean_text(raw_content, MAX_TODO_CONTENT,
                              'Todo %d content (send "content", not "title")' % index)
        status = item.get('status') or item.get('state') or 'pending'
        status = str(status).strip().lower().replace('-', '_').replace(' ', '_')
        if status in ('inprogress', 'active', 'doing', 'current'):
            status = 'in_progress'
        elif status in ('done', 'complete', 'finished'):
            status = 'completed'
        elif status in ('todo', 'open', 'not_started'):
            status = 'pending'
        if status not in STATUSES:
            raise ValueError('Todo %d status must be pending, in_progress or completed.' % index)
        todos.append({'content': content, 'status': status})
    active = [i for i, item in enumerate(todos, 1) if item['status'] == 'in_progress']
    if len(active) > 1:
        raise ValueError('Only one todo may be in_progress at a time (items %s).' %
                         ', '.join(str(i) for i in active))
    with _LOCK:
        _ensure_loaded()
        if todos:
            _PLANS[key] = todos
        else:
            _PLANS.pop(key, None)
        _save_locked()
    if not todos:
        return 'Plan cleared.'
    marks = {'pending': ' ', 'in_progress': '>', 'completed': 'x'}
    done = sum(item['status'] == 'completed' for item in todos)
    lines = ['%d. [%s] %s' % (i, marks[item['status']], item['content']) for i, item in enumerate(todos, 1)]
    return 'Plan updated (%d/%d completed):\n%s' % (done, len(todos), '\n'.join(lines))


def goal(chat_id, args):
    """Read or update the single goal for a conversation."""
    key = _conversation(chat_id)
    if not isinstance(args, dict):
        raise ValueError('arguments must be an object with "action".')
    action = args.get('action') or 'get'
    if action not in ('get', 'set', 'complete', 'pause', 'resume', 'clear'):
        raise ValueError('action must be get, set, complete, pause, resume or clear.')
    with _LOCK:
        _ensure_loaded()
        current = _GOALS.get(key)
        if action == 'get':
            if not current:
                return 'No goal is set for this conversation.'
            return 'Goal (%s): %s' % (current['status'], current['text'])
        if action == 'set':
            text = _clean_text(args.get('goal'), MAX_GOAL, 'goal')
            _GOALS[key] = {'text': text, 'status': 'active'}
            _save_locked()
            return 'Goal set (active): %s' % text
        if action == 'clear':
            _GOALS.pop(key, None)
            _save_locked()
            return 'Goal cleared.'
        if not current:
            raise ValueError('No goal is set for this conversation. Use action="set" to set one first.')
        if current['status'] == 'completed':
            return 'Goal is already completed: %s (use action="set" to start a new goal)' % current['text']
        if action == 'pause':
            if current['status'] == 'paused':
                return 'Goal is already paused: %s' % current['text']
            current['status'] = 'paused'
            _save_locked()
            return 'Goal paused: %s (use action="resume" to continue it)' % current['text']
        if action == 'resume':
            current['status'] = 'active'
            _save_locked()
            return 'Goal resumed (active): %s' % current['text']
        current['status'] = 'completed'
        _save_locked()
        return 'Goal marked completed: %s' % current['text']


def plan_snapshot(chat_id):
    """Read-only view for the interface: the checklist steps of one conversation."""
    key = _conversation(chat_id)
    with _LOCK:
        _ensure_loaded()
        items = _PLANS.get(key)
        return [dict(item) for item in items] if items else []


def plan_reminder(chat_id):
    """One-line, model-facing nudge so an active checklist is advanced as work happens.

    The plan tool is optional for the model and a long run easily forgot it until the final answer.
    This text is appended to the last tool result of every round while a plan is not yet finished.
    """
    items = plan_snapshot(chat_id)
    if not items:
        return ''
    done = sum(item['status'] == 'completed' for item in items)
    if done == len(items):
        return ''
    active = next(((index, item) for index, item in enumerate(items, 1)
                   if item['status'] == 'in_progress'), None)
    state = ''
    if active:
        label = active[1]['content']
        if len(label) > 90:
            label = label[:87].rstrip() + '…'
        state = ' in_progress: #%d "%s".' % (active[0], label)
    return ('[Checklist %d/%d completed.%s Keep it current with agent__plan: when a step is finished, '
            'send the whole list with that step completed and the next one in_progress. Do not wait '
            'until the task is over.]' % (done, len(items), state))


def plan_edit(chat_id, action, index=None, text=None, status=None, todos=None):
    """Plan control from the interface: add, status, edit, remove, clear, replace."""
    key = _conversation(chat_id)
    if action == 'replace':
        plan(key, {'todos': todos if isinstance(todos, list) else []})
        return plan_snapshot(key)
    with _LOCK:
        _ensure_loaded()
        items = [dict(item) for item in _PLANS.get(key, [])]
        if action == 'clear':
            _PLANS.pop(key, None)
            _save_locked()
            return []
        if action == 'add':
            if len(items) >= MAX_TODOS:
                raise ValueError('A plan can contain at most %d steps.' % MAX_TODOS)
            content = _clean_text(text, MAX_TODO_CONTENT, 'step')
            items.append({'content': content, 'status': 'pending'})
            _PLANS[key] = items
            _save_locked()
            return [dict(item) for item in items]
        if not isinstance(index, int) or isinstance(index, bool) or index < 0 or index >= len(items):
            raise ValueError('Invalid plan step index.')
        if action == 'remove':
            items.pop(index)
            if items:
                _PLANS[key] = items
            else:
                _PLANS.pop(key, None)
            _save_locked()
            return [dict(item) for item in items]
        if action == 'edit':
            items[index]['content'] = _clean_text(text, MAX_TODO_CONTENT, 'step')
            _PLANS[key] = items
            _save_locked()
            return [dict(item) for item in items]
        if action == 'status':
            target = str(status or '').strip().lower()
            if target not in STATUSES:
                raise ValueError('status must be pending, in_progress or completed.')
            if target == 'in_progress':
                for i, item in enumerate(items):
                    if i != index and item['status'] == 'in_progress':
                        item['status'] = 'pending'
            items[index]['status'] = target
            _PLANS[key] = items
            _save_locked()
            return [dict(item) for item in items]
        raise ValueError('action must be add, status, edit, remove, clear or replace.')


def goal_snapshot(chat_id):
    """Read-only view for the interface: the goal of one conversation, or None."""
    key = _conversation(chat_id)
    with _LOCK:
        _ensure_loaded()
        current = _GOALS.get(key)
        return dict(current) if current else None


def goal_edit(chat_id, action, text=None):
    """Goal control from the interface: set, pause, resume, complete, clear."""
    key = _conversation(chat_id)
    with _LOCK:
        _ensure_loaded()
        current = _GOALS.get(key)
        if action == 'set':
            value = _clean_text(text, MAX_GOAL, 'goal')
            _GOALS[key] = {'text': value, 'status': 'active'}
            _save_locked()
            return dict(_GOALS[key])
        if current is None:
            raise ValueError('No goal is set for this conversation.')
        if action == 'clear':
            _GOALS.pop(key, None)
            _save_locked()
            return None
        if action in ('pause', 'resume', 'complete'):
            current['status'] = {'pause': 'paused', 'resume': 'active', 'complete': 'completed'}[action]
            _save_locked()
            return dict(current)
        raise ValueError('action must be set, pause, resume, complete or clear.')


def reset_state(clear_file=False):
    """Test helper: forget every plan and goal (optionally removing the bound file)."""
    with _LOCK:
        _PLANS.clear()
        _GOALS.clear()
        if clear_file and _STATE_FILE is not None:
            try:
                _STATE_FILE.unlink(missing_ok=True)
            except OSError:
                pass
