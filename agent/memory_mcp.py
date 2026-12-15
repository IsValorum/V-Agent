"""Local memory MCP: the assistant's cross-chat notes plus search over saved conversations.

Three tools (memory__save, memory__search_sessions, memory__read_session). The notes are two bounded
files in the data folder; the search runs over the local sessions database (FTS5) without the model
ever receiving the whole history.
"""
import json
import sys

import memory_store
from memory_store import LIMITS
import session_search

for stream in (sys.stdin, sys.stdout, sys.stderr):
    if hasattr(stream, 'reconfigure'):
        stream.reconfigure(encoding='utf-8')

TOOLS = [
    {'name': 'save',
     'description': ('Read or update the assistant\'s long-term notes, shared by every chat. Actions: '
                     '"list" (the saved notes with their ids and limits), "add" (save "text" as a new note), '
                     '"replace" (change the note that contains "old_text" to "text"), "remove" (delete the '
                     'notes that contain "old_text"). target "memory" = durable facts and preferences '
                     'learned in chats (max 2200 characters); target "profile" = stable facts about the '
                     'user (max 1375). Save only lasting facts and preferences, not procedures or secrets. '
                     'Save on your own only when the system prompt learning rule asks you to; otherwise save only '
                     'when the user explicitly asks. Never store secrets, API keys, passwords or one-off task '
                     'details. Action "list" shows notes saved earlier in this chat too.'),
     'inputSchema': {'type': 'object', 'properties': {
         'action': {'type': 'string', 'enum': ['list', 'add', 'replace', 'remove']},
         'target': {'type': 'string', 'enum': ['memory', 'profile']},
         'text': {'type': 'string'},
         'old_text': {'type': 'string'}}, 'required': ['action']}},
    {'name': 'search_sessions',
     'description': ('Search the user\'s past conversations by words (full text). Use it ONLY when the user explicitly '
                     'asks to recall something from an earlier conversation (for example "what did we say about..."): '
                     'never for greetings, identity questions or ordinary requests. Returns id, title, ts (timestamp) '
                     'and a snippet; read one with memory__read_session before answering from it.'),
     'inputSchema': {'type': 'object', 'properties': {
         'query': {'type': 'string'}, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 20}},
         'required': ['query']}},
    {'name': 'read_session',
     'description': ('Read a past conversation found with memory__search_sessions, only when the user asked about that '
                     'earlier conversation: its messages with their roles, up to about 16000 characters.'),
     'inputSchema': {'type': 'object', 'properties': {
         'id': {'type': 'string'}, 'max_chars': {'type': 'integer', 'minimum': 2000, 'maximum': 32000}},
         'required': ['id']}},
]


def _search():
    from local_store import SESSIONS
    return session_search.SessionSearch(SESSIONS)


def _update(action, target, text, old_text):
    if action == 'list':
        return memory_store.snapshot()
    if target not in memory_store.TARGETS:
        raise ValueError('Unknown memory target: use "memory" or "profile".')
    if action == 'add':
        clean = ' '.join(str(text or '').split())
        if not clean:
            raise ValueError('Write the text to save in "text".')
        if any(item['text'] == clean and item['target'] == target and item.get('enabled', True) for item in memory_store.list_items()):
            return {'saved': False, 'note': 'That text is already in the notes.'}
        item = memory_store.add(target, clean)
        snapshot = memory_store.snapshot()
        return {'saved': True, 'target': target, 'id': item['id'], 'chars': snapshot['chars'][target],
                'limit': LIMITS[target], 'content': item['text']}
    if action == 'replace':
        result = memory_store.replace(target, old_text, text)
        snapshot = memory_store.snapshot()
        return {'saved': True, 'target': target, 'chars': snapshot['chars'][target], 'limit': LIMITS[target],
                'item': result}
    if action == 'remove':
        count = memory_store.remove(target, old_text)
        snapshot = memory_store.snapshot()
        return {'removed': count, 'target': target, 'chars': snapshot['chars'][target], 'limit': LIMITS[target]}
    raise ValueError('Unknown action: use list, add, replace or remove.')


def call(name, args):
    args = args or {}
    if name == 'save':
        return _update(args.get('action'), args.get('target'), args.get('text'), args.get('old_text'))
    if name == 'search_sessions':
        return {'results': _search().search(args.get('query'), args.get('limit') or 8)}
    if name == 'read_session':
        return _search().read(args.get('id'), args.get('max_chars') or 16000)
    raise ValueError('Unknown memory tool.')


def execute_request(params):
    try:
        args = dict(params.get('arguments') or {})
        for key in [key for key in args if key.startswith('_pc_')]:
            args.pop(key)
        value = call(params.get('name'), args)
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        return {'content': [{'type': 'text', 'text': text}]}
    except Exception as error:
        return {'isError': True, 'content': [{'type': 'text', 'text': str(error) or error.__class__.__name__}]}


def main():
    from stdio_worker import serve
    serve(__file__, TOOLS, 'memory-local', '1.0', timeout=120, persistent=True)


if __name__ == '__main__':
    if '--mcp-worker' in sys.argv:
        from stdio_worker import serve_worker
        serve_worker(execute_request)
    else:
        main()
