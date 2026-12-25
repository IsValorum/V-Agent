"""The model asks the user a question in the middle of an agentic turn, and waits for the answer.

Offered only to the interface (the request says `ask_user: true`), never to API clients that could not
answer. The turn waits like a tool approval does: until the user answers, lets the agent decide, stops
the reply, or 15 minutes pass (then the agent continues on its own judgment, so an unattended run is
not stuck forever). The tool's text is for the model and stays in English; what the user sees is
translated by the interface.
"""
import re
import threading
import time
import uuid

NAME = 'agent__ask_user'
MAX_PER_TURN = 3
MAX_QUESTIONS = 4
MAX_OPTIONS = 4
WAIT_SECONDS = 15 * 60
MAX_QUESTION = 600
MAX_OPTION = 120
MAX_OPTION_HELP = 200
MAX_ANSWER = 4000

_OPTION_ITEM_SCHEMA = {
    'description': 'Option: string or {label (required), detail, recommended}',
    'anyOf': [
        {'type': 'string'},
        {'type': 'object', 'properties': {
            'label': {'type': 'string', 'description': 'Required. Short label'},
            'detail': {'type': 'string'},
            'recommended': {'type': 'boolean'}},
         'required': ['label']},
    ],
}

TOOL = {'type': 'function', 'function': {
    'name': NAME,
    'description': (
        'Ask the user on an interactive card and wait for the answer (use this, never plain-text questions, when you must wait for user input). '
        'Only when blocked by a decision/preference/fact only the user has: not for permission, plan confirmation or tool-findable facts. '
        'Send EITHER question (+options) OR questions (2-4, one screen each), never both. 2-4 options per question; user can type custom text. '
        'multi=true allows several choices. If skipped, use best judgment and state assumption.'),
    'parameters': {'type': 'object', 'properties': {
        'question': {'type': 'string', 'description': "Question in the user's language (required unless you send questions)"},
        'options': {'type': 'array', 'maxItems': MAX_OPTIONS,
                    'description': 'Optional choices (strings or {label, detail} objects), max 4',
                    'items': _OPTION_ITEM_SCHEMA},
        'multi': {'type': 'boolean', 'description': 'For a single question (with question/options): allow selecting several options.'},
        'questions': {'type': 'array', 'maxItems': MAX_QUESTIONS,
                      'description': 'Up to four questions [{question, options, multi}] asked one per screen',
                      'items': {'type': 'object', 'properties': {
                          'question': {'type': 'string', 'description': "Required. Question text in the user's language"},
                          'options': {'type': 'array', 'maxItems': MAX_OPTIONS,
                                      'description': 'Optional choices (strings or {label, detail, recommended}), max 4',
                                      'items': _OPTION_ITEM_SCHEMA},
                          'multi': {'type': 'boolean', 'description': 'Several options may be chosen'},
                      }, 'required': ['question']}},
    }},
}}


def _option(value):
    """One option as {label, detail, recommended}, accepting a bare string or number."""
    if isinstance(value, str):
        label, detail, recommended = value, '', False
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        label, detail, recommended = str(value), '', False
    elif isinstance(value, dict):
        label = value.get('label') or value.get('text') or value.get('title') or ''
        detail = value.get('detail') or value.get('description') or value.get('help') or ''
        recommended = value.get('recommended') is True
    else:
        return None
    label = ' '.join(str(label).split())[:MAX_OPTION]
    if not label:
        return None
    return {'label': label,
            'detail': ' '.join(str(detail).split())[:MAX_OPTION_HELP],
            'recommended': recommended}


def _options(raw):
    """Clean, de-duplicated option list; raises for a wrong type."""
    if raw is None:
        return []
    if isinstance(raw, (str, dict)):
        raw = [raw]
    if not isinstance(raw, list):
        raise ValueError('"options" must be a list of short strings or {label, detail} objects.')
    seen, cleaned = set(), []
    for value in raw:
        option = _option(value)
        if option and option['label'].lower() not in seen:
            seen.add(option['label'].lower())
            cleaned.append(option)
    return cleaned[:MAX_OPTIONS]


def clean_args(args):
    """(question, options) from the model's arguments; ValueError with a message for the model."""
    if not isinstance(args, dict):
        raise ValueError('arguments must be an object with "question".')
    question = args.get('question')
    if not isinstance(question, str) or not question.strip():
        raise ValueError('"question" must be a non-empty string.')
    question = ' '.join(question.split())[:MAX_QUESTION] if '\n' not in question.strip() else question.strip()[:MAX_QUESTION]
    return question, _options(args.get('options'))


def clean_questions(args):
    """Normalised question list: [{question, options, multi}].

    Accepts one question with "question"/"options" or several with "questions", because the model
    alternates between both shapes and a wrong one used to lose the whole dialog.
    """
    if not isinstance(args, dict):
        raise ValueError('arguments must be an object with "question" or "questions".')
    raw = args.get('questions')
    if raw is not None and (not isinstance(raw, list) or not raw):
        raise ValueError('"questions" must be a non-empty array of question objects.')
    source = raw if raw is not None else [args]
    questions = []
    for index, item in enumerate(source, 1):
        if not isinstance(item, dict):
            raise ValueError('Question %d must be an object.' % index)
        text = item.get('question') or item.get('text') or item.get('title') or item.get('prompt')
        if not isinstance(text, str) or not text.strip():
            raise ValueError('Question %d needs a non-empty "question" string.' % index)
        text = ' '.join(text.split())[:MAX_QUESTION]
        questions.append({'question': text,
                          'options': _options(item.get('options')),
                          'multi': item.get('multi') is True or item.get('multiple') is True})
    if not questions:
        raise ValueError('"questions" must contain at least one question.')
    return questions[:MAX_QUESTIONS]


def result_text(outcome, answer=None):
    """What the model reads back."""
    if outcome == 'answered':
        return 'The user answered: ' + answer
    if outcome == 'skipped':
        return ('The user chose not to answer and lets you decide. Continue with your best judgment and state the '
                'assumption you made in your final reply.')
    if outcome == 'timeout':
        return ('No answer after %d minutes. Continue with your best judgment and state the assumption you made in '
                'your final reply.' % (WAIT_SECONDS // 60))
    return 'error: the question was cancelled because the reply was stopped.'


class Questions:
    """Pending questions, in memory only."""

    def __init__(self):
        self.lock = threading.RLock()
        self.pending = {}

    def create(self, questions, conversation=None):
        """Register a pending dialog. `questions` is the list built by clean_questions."""
        ident = uuid.uuid4().hex
        with self.lock:
            self.pending[ident] = {'event': threading.Event(), 'answer': None, 'skipped': False,
                                   'conversation': conversation}
        first = questions[0]
        return {'type': 'question', 'id': ident, 'questions': questions,
                'question': first['question'], 'options': first['options'],
                'multi': first['multi']}

    def resolve(self, ident, answer=None, skip=False):
        if not isinstance(ident, str) or not re.fullmatch('[a-f0-9]{32}', ident):
            raise ValueError('Invalid question id.')
        if type(skip) is not bool:
            raise ValueError('Invalid answer.')
        if not skip:
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError('Write an answer or let the agent decide.')
            answer = answer.strip()[:MAX_ANSWER]
        with self.lock:
            item = self.pending.get(ident)
            if item is None:
                raise ValueError('This question is no longer waiting for an answer.')
            item['answer'], item['skipped'] = (None, True) if skip else (answer, False)
            item['event'].set()

    def wait(self, ident, cancel, timeout=WAIT_SECONDS):
        """('answered', text) | ('skipped', None) | ('timeout', None) | ('cancelled', None)."""
        with self.lock:
            item = self.pending[ident]
        try:
            deadline = time.monotonic() + timeout
            while not item['event'].wait(.1):
                if cancel.is_set():
                    return 'cancelled', None
                if time.monotonic() > deadline:
                    return 'timeout', None
            if cancel.is_set():
                return 'cancelled', None
            return ('skipped', None) if item['skipped'] else ('answered', item['answer'])
        finally:
            with self.lock:
                self.pending.pop(ident, None)


QUESTIONS = Questions()
