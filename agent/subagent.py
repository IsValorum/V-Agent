"""One-shot child agents for delegated work.

The child is an ordinary agent turn in the same workspace and with the parent's
permission mode. It runs sequentially inside the parent's tool call; it cannot
delegate again or manage schedules/goals/plans.
"""
import secrets

NAME = 'agent__subagent'
MAX_TASK = 6000
MAX_CONTEXT = 10000
DEFAULT_ROUNDS = 8
MAX_ROUNDS = 16

TOOL = {'type': 'function', 'function': {
    'name': NAME,
    'description': (
        'Call this tool to spawn a real child AI agent (NOT a Python script and NOT a shell command) for one self-contained task. The child shares this model, workspace and permissions. '
        'Provide a concrete objective and expected result, including paths or facts it cannot discover. '
        'It returns a report to verify and relay and cannot delegate further. '
        'Well suited for multi-file investigations or multi-step jobs the user wants handled in a separate agent context.'),
    'parameters': {'type': 'object', 'properties': {
        'task': {'type': 'string',
                 'description': 'Concrete task and expected output'},
        'context': {'type': 'string',
                    'description': 'Optional facts, paths, constraints, prior findings'},
        'max_rounds': {'type': 'integer', 'minimum': 2, 'maximum': MAX_ROUNDS,
                       'description': 'Tool rounds. Default 8'},
    }, 'required': ['task']},
}}


def clean_args(args):
    """Validate the model arguments as (task, context, max_rounds)."""
    if not isinstance(args, dict):
        raise ValueError('arguments must be an object with "task".')
    task = args.get('task')
    if not isinstance(task, str) or not task.strip():
        raise ValueError('"task" must be a non-empty string.')
    task = task.strip()[:MAX_TASK]
    context = args.get('context')
    if context is None:
        context = ''
    if not isinstance(context, str):
        raise ValueError('"context" must be a string.')
    context = context.strip()[:MAX_CONTEXT]
    rounds = args.get('max_rounds', DEFAULT_ROUNDS)
    if isinstance(rounds, bool) or not isinstance(rounds, int) or not 2 <= rounds <= MAX_ROUNDS:
        raise ValueError('"max_rounds" must be an integer from 2 to %d.' % MAX_ROUNDS)
    return task, context, rounds


def child_body(parent, task, context, max_rounds, permission_mode):
    """Build a fresh temporary request that inherits workspace, model and access."""
    functions = dict((parent or {}).get('functions') or {})
    # A child must not recurse or change the parent's long-lived orchestration state.
    for key in ('subagent', 'plan', 'goal', 'schedule'):
        functions[key] = False
    prompt = (
        'You are a subagent working for a parent agent. Complete the delegated task with the available '
        'tools. Your final reply goes to the parent agent, not directly to the user. Report concrete '
        'findings, files changed, checks run and unresolved issues concisely. Do not delegate further.')
    inherited = str((parent or {}).get('system_prompt') or '').strip()
    if inherited:
        prompt += '\n\nParent instructions:\n' + inherited[:16000]
    user = 'Subagent task:\n' + task
    if context:
        user += '\n\nContext:\n' + context
    return {
        'model': (parent or {}).get('model'),
        'conversation_id': 'sub-' + secrets.token_hex(10),
        'messages': [{'role': 'user', 'content': user}],
        'system_prompt': prompt,
        'functions': functions,
        'sampling': dict((parent or {}).get('sampling') or {}),
        'profile': (parent or {}).get('profile'),
        'effort': (parent or {}).get('effort'),
        'rounds': max_rounds,
        'context_limit': (parent or {}).get('context_limit'),
        'permission_mode': permission_mode,
        'agent_profile': (parent or {}).get('agent_profile'),
        'ask_user': bool((parent or {}).get('ask_user') is True and functions.get('ask_user', True) is not False),
        'native_stream': False,
        'preserve_thinking': False,
        'keep_current_thinking': True,
        'learning': False,
    }


def result_text(content, tool_calls=0):
    """The report returned to the parent model inside the tool result."""
    report = str(content or '').strip()
    if not report:
        raise ValueError('The subagent finished without a report.')
    note = '\n\n[Subagent used %d tool call%s.]' % (tool_calls, '' if tool_calls == 1 else 's')
    return 'Subagent report:\n' + report + note
