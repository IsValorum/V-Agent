"""Small per-conversation working state: the agent's plan and explicit goal.

These tools do not grant permissions or hide actions from the user: they only
give the model a stable place to keep an objective and checklist between turns.
State is intentionally in memory, like the current turn's approval grants.
"""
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
        "Send the complete ordered list every update (pending, in_progress or completed; at most one in_progress). Mark done promptly. Skip trivial replies."),
    'parameters': {'type': 'object', 'properties': {
        'todos': {'type': 'array', 'maxItems': MAX_TODOS,
                  'description': "Steps with content and status. Complete list each time.",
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
        if todos:
            _PLANS[key] = todos
        else:
            _PLANS.pop(key, None)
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
        current = _GOALS.get(key)
        if action == 'get':
            if not current:
                return 'No goal is set for this conversation.'
            return 'Goal (%s): %s' % (current['status'], current['text'])
        if action == 'set':
            text = _clean_text(args.get('goal'), MAX_GOAL, 'goal')
            _GOALS[key] = {'text': text, 'status': 'active'}
            return 'Goal set (active): %s' % text
        if action == 'clear':
            _GOALS.pop(key, None)
            return 'Goal cleared.'
        if not current:
            raise ValueError('No goal is set for this conversation. Use action="set" to set one first.')
        if current['status'] == 'completed':
            return 'Goal is already completed: %s (use action="set" to start a new goal)' % current['text']
        if action == 'pause':
            if current['status'] == 'paused':
                return 'Goal is already paused: %s' % current['text']
            current['status'] = 'paused'
            return 'Goal paused: %s (use action="resume" to continue it)' % current['text']
        if action == 'resume':
            current['status'] = 'active'
            return 'Goal resumed (active): %s' % current['text']
        current['status'] = 'completed'
        return 'Goal marked completed: %s' % current['text']


def plan_snapshot(chat_id):
    """Read-only view for the interface: the checklist steps of one conversation."""
    key = _conversation(chat_id)
    with _LOCK:
        items = _PLANS.get(key)
        return [dict(item) for item in items] if items else []


def plan_edit(chat_id, action, index=None, text=None, status=None, todos=None):
    """Plan control from the interface: add, status, edit, remove, clear, replace."""
    key = _conversation(chat_id)
    if action == 'replace':
        plan(key, {'todos': todos if isinstance(todos, list) else []})
        return plan_snapshot(key)
    with _LOCK:
        items = [dict(item) for item in _PLANS.get(key, [])]
        if action == 'clear':
            _PLANS.pop(key, None)
            return []
        if action == 'add':
            if len(items) >= MAX_TODOS:
                raise ValueError('A plan can contain at most %d steps.' % MAX_TODOS)
            content = _clean_text(text, MAX_TODO_CONTENT, 'step')
            items.append({'content': content, 'status': 'pending'})
            _PLANS[key] = items
            return [dict(item) for item in items]
        if not isinstance(index, int) or isinstance(index, bool) or index < 0 or index >= len(items):
            raise ValueError('Invalid plan step index.')
        if action == 'remove':
            items.pop(index)
            if items:
                _PLANS[key] = items
            else:
                _PLANS.pop(key, None)
            return [dict(item) for item in items]
        if action == 'edit':
            items[index]['content'] = _clean_text(text, MAX_TODO_CONTENT, 'step')
            _PLANS[key] = items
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
            return [dict(item) for item in items]
        raise ValueError('action must be add, status, edit, remove, clear or replace.')


def goal_snapshot(chat_id):
    """Read-only view for the interface: the goal of one conversation, or None."""
    key = _conversation(chat_id)
    with _LOCK:
        current = _GOALS.get(key)
        return dict(current) if current else None


def goal_edit(chat_id, action, text=None):
    """Goal control from the interface: set, pause, resume, complete, clear."""
    key = _conversation(chat_id)
    with _LOCK:
        current = _GOALS.get(key)
        if action == 'set':
            value = _clean_text(text, MAX_GOAL, 'goal')
            _GOALS[key] = {'text': value, 'status': 'active'}
            return dict(_GOALS[key])
        if current is None:
            raise ValueError('No goal is set for this conversation.')
        if action == 'clear':
            _GOALS.pop(key, None)
            return None
        if action in ('pause', 'resume', 'complete'):
            current['status'] = {'pause': 'paused', 'resume': 'active', 'complete': 'completed'}[action]
            return dict(current)
        raise ValueError('action must be set, pause, resume, complete or clear.')


def reset_state():
    """Test helper: forget every plan and goal."""
    with _LOCK:
        _PLANS.clear()
        _GOALS.clear()
