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
    {'name': 'sessions',
     'description': ('Search or read past conversations (not saved notes) ONLY when the user explicitly asks to recall '
                     'an earlier chat. action="search" (query, optional limit 1-20) returns id/title/ts/snippet; '
                     'action="read" (id from search) returns messages up to the configured limit.'),
     'inputSchema': {'type': 'object', 'properties': {
         'action': {'type': 'string', 'enum': ['search', 'read']},
         'query': {'type': 'string'},
         'limit': {'type': 'integer', 'minimum': 1, 'maximum': 20},
         'id': {'type': 'string'},
         'max_chars': {'type': 'integer', 'minimum': 2000, 'maximum': 32000}},
         'required': ['action']}},
]


def _search():
    from local_store import SESSIONS
    return session_search.SessionSearch(SESSIONS)


def _update(action, target, text, old_text):
    if action == 'list':
        return memory_store.snapshot()
    # The tool text promises "Default memory", so an omitted target must mean memory. Raising
    # "Unknown memory target" for a missing value contradicted that and sent the model in circles.
    if target in (None, ''):
        target = 'memory'
    if target not in memory_store.TARGETS:
        raise ValueError('Unknown memory target %r: use "memory" or "profile".' % (target,))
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
        if not str(old_text or '').strip():
            raise ValueError('action="replace" needs "old_text": the exact text of an existing note. Call action="list" to see saved notes.')
        if not str(text or '').strip():
            raise ValueError('action="replace" needs "text": the new note text that replaces "old_text".')
        result = memory_store.replace(target, old_text, text)
        snapshot = memory_store.snapshot()
        return {'saved': True, 'target': target, 'chars': snapshot['chars'][target], 'limit': LIMITS[target],
                'item': result}
    if action == 'remove':
        if not str(old_text or '').strip():
            raise ValueError('action="remove" needs "old_text": the exact text of an existing note. Call action="list" to see saved notes.')
        count = memory_store.remove(target, old_text)
        snapshot = memory_store.snapshot()
        return {'removed': count, 'target': target, 'chars': snapshot['chars'][target], 'limit': LIMITS[target]}
    raise ValueError('Unknown action: use list, add, replace or remove.')


def call(name, args):
    args = args or {}
    if name == 'save':
        return _update(args.get('action'), args.get('target'), args.get('text'), args.get('old_text'))
    if name == 'sessions':
        action = str(args.get('action') or '').strip().lower()
        if not action:
            action = 'read' if str(args.get('id') or '').strip() and not str(args.get('query') or '').strip() else 'search'
        if action == 'search':
            query = str(args.get('query') or '').strip()
            if not query:
                raise ValueError('memory__sessions(action="search") needs a non-empty "query" string.')
            return {'results': _search().search(query, args.get('limit') or 8)}
        if action == 'read':
            ident = str(args.get('id') or '').strip()
            if not ident:
                raise ValueError('memory__sessions(action="read") needs "id" from action="search".')
            try:
                return _search().read(ident, args.get('max_chars') or 16000)
            except ValueError as error:
                if 'not in the history' in str(error):
                    raise ValueError('No chat session has id %r. Run memory__sessions(action="search", ...) first and copy the id from its results.' % ident) from None
                raise
        raise ValueError('Unknown action for memory__sessions: use "search" or "read".')
    if name == 'search_sessions':
        query = str(args.get('query') or '').strip()
        if not query:
            raise ValueError('memory__search_sessions needs a non-empty "query" string with words to search for.')
        return {'results': _search().search(query, args.get('limit') or 8)}
    if name == 'read_session':
        # "id" is a required argument: say that it is missing instead of letting session_search report
        # a damaged chat, which blamed the history for a call that never named one.
        ident = str(args.get('id') or '').strip()
        if not ident:
            raise ValueError('Read a conversation needs "id": the value memory__search_sessions returned.')
        try:
            return _search().read(ident, args.get('max_chars') or 16000)
        except ValueError as error:
            if 'not in the history' in str(error):
                raise ValueError('No chat session has id %r. memory__read_session needs an "id" returned by memory__search_sessions (not a note id from memory__save). Run memory__search_sessions first and copy the id from its results.' % ident) from None
            raise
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
