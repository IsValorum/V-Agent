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
        "Set this conversation's task checklist. Send the complete ordered list every time, using "
        "pending, in_progress or completed, with at most one in_progress. Mark an item completed as "
        "soon as done. Skip for trivial replies."),
    'parameters': {'type': 'object', 'properties': {
        'todos': {'type': 'array', 'maxItems': MAX_TODOS,
                  'description': "Complete ordered list of steps. Each item has content and status (pending, in_progress, completed), with at most one in_progress.",
                  'items': {
            'type': 'object', 'properties': {
                'content': {'type': 'string', 'description': 'Short, concrete step.'},
                'status': {'type': 'string', 'enum': list(STATUSES)},
            }, 'required': ['content', 'status']}},
    }, 'required': ['todos']},
}}

GOAL_TOOL = {'type': 'function', 'function': {
    'name': GOAL_NAME,
    'description': (
        "Maintain this conversation's long-running objective. set replaces it. get reads it. "
        "complete marks it achieved only after verifying the result. clear removes it. "
        "Use for substantial multi-step work, not as a per-step checklist."),
    'parameters': {'type': 'object', 'properties': {
        'action': {'type': 'string', 'enum': ['get', 'set', 'complete', 'clear'], 'default': 'get'},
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
        content = _clean_text(item.get('content'), MAX_TODO_CONTENT, 'Todo %d content' % index)
        status = item.get('status')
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
    if action not in ('get', 'set', 'complete', 'clear'):
        raise ValueError('action must be get, set, complete or clear.')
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
            raise ValueError('No goal is set for this conversation. Set one before completing it.')
        if current['status'] == 'completed':
            return 'Goal is already completed: %s' % current['text']
        current['status'] = 'completed'
        return 'Goal marked completed: %s' % current['text']


def reset_state():
    """Test helper: forget every plan and goal."""
    with _LOCK:
        _PLANS.clear()
        _GOALS.clear()
