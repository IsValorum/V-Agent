"""Full-text search over the saved chats (SQLite FTS5 over the local sessions store).

The index lives next to the sessions database and refreshes incrementally by revision, so searching
never re-reads unchanged chats. Two readers share it: the memory MCP tools and the sidebar search.
"""
import json
import re
import sqlite3
from contextlib import contextmanager
from access_policy import conversation_id

MAX_MESSAGE_CHARS = 4000
MAX_CHAT_CHARS = 200000


def _content_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get('type') in ('text', 'input_text', 'output_text') and item.get('text'):
                parts.append(str(item['text']))
            elif isinstance(item, dict) and item.get('type') == 'image_url':
                parts.append('[image]')
        return '\n'.join(parts)
    return str(content or '')


def chat_text(chat):
    """Plain text of one saved chat for the index: title first, then every message with its role."""
    lines = []
    title = str(chat.get('title') or '').strip()
    if title:
        lines.append(title)
    for message in chat.get('messages') or []:
        if not isinstance(message, dict):
            continue
        role = str(message.get('role') or 'user')
        text = _content_text(message.get('content'))[:MAX_MESSAGE_CHARS]
        if role == 'assistant' and message.get('tool_calls'):
            calls = ' '.join(str((call.get('function') or {}).get('name') or '') for call in message['tool_calls'] if isinstance(call, dict))
            text = (text + '\n' if text.strip() else '') + 'called ' + calls
        if text.strip():
            lines.append(f'[{role}] {text}')
        if sum(len(line) for line in lines) > MAX_CHAT_CHARS:
            break
    return '\n'.join(lines)[:MAX_CHAT_CHARS]


def _query_expression(query):
    tokens = [t for t in re.findall(r'\w+', str(query or ''), re.UNICODE) if len(t) >= 2 or t.isdigit()]
    if not tokens:
        raise ValueError('Type at least one word of two or more characters (or a digit) to search.')
    return ' AND '.join(f'"{token}"*' for token in tokens[:8])


class SessionSearch:
    def __init__(self, sessions):
        self.sessions = sessions
        self.db_path = sessions.root / 'session-search.sqlite3'

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.db_path, timeout=15)
        try:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE IF NOT EXISTS indexed(id TEXT PRIMARY KEY, revision INTEGER NOT NULL)')
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chats_fts USING fts5(id UNINDEXED, title, ts UNINDEXED, content, tokenize='unicode61')")
            with db:
                yield db
        finally:
            db.close()

    def refresh(self):
        with self._db() as db:
            try:
                with self.sessions.connect() as source:
                    alive = set()
                    for ident, revision, body in source.execute('SELECT id, revision, body FROM chats WHERE deleted=0'):
                        alive.add(ident)
                        known = db.execute('SELECT revision FROM indexed WHERE id=?', (ident,)).fetchone()
                        if known and known[0] == revision:
                            continue
                        try:
                            chat = json.loads(body)
                        except ValueError:
                            continue
                        title = str(chat.get('title') or '')[:200]
                        db.execute('DELETE FROM chats_fts WHERE id=?', (ident,))
                        db.execute('INSERT INTO chats_fts VALUES(?,?,?,?)', (ident, title, int(chat.get('ts') or 0), chat_text(chat)))
                        db.execute('INSERT OR REPLACE INTO indexed VALUES(?,?)', (ident, revision))
            except sqlite3.OperationalError:
                return  # sessions locked by a running save: report the index as it stands
            for ident, in db.execute('SELECT id FROM indexed').fetchall():
                if ident not in alive:
                    db.execute('DELETE FROM chats_fts WHERE id=?', (ident,))
                    db.execute('DELETE FROM indexed WHERE id=?', (ident,))

    def search(self, query, limit=8):
        expression = _query_expression(query)
        try:
            limit = min(max(int(limit), 1), 20)
        except (TypeError, ValueError):
            limit = 8
        self.refresh()
        with self._db() as db:
            rows = db.execute(
                "SELECT id, title, ts, snippet(chats_fts, 3, '…', '…', '…', 14) FROM chats_fts "
                'WHERE chats_fts MATCH ? ORDER BY rank LIMIT ?', (expression, limit)).fetchall()
        return [{'id': row[0], 'title': row[1], 'ts': row[2], 'snippet': ' '.join(str(row[3] or '').split())} for row in rows]

    def read(self, ident, max_chars=16000):
        chat = self.sessions.get(conversation_id(ident))
        if not chat:
            raise ValueError('That chat is not in the history any more; search again.')
        try:
            max_chars = min(max(int(max_chars), 2000), 32000)
        except (TypeError, ValueError):
            max_chars = 16000
        lines = []
        for message in chat.get('messages') or []:
            if not isinstance(message, dict):
                continue
            role = str(message.get('role') or 'user')
            text = _content_text(message.get('content'))
            if role == 'assistant' and message.get('tool_calls'):
                calls = ' '.join(str((call.get('function') or {}).get('name') or '') for call in message['tool_calls'] if isinstance(call, dict))
                text = (text + '\n' if text.strip() else '') + 'called ' + calls
            if text.strip():
                lines.append(f'[{role}] {text}')
            if sum(len(line) for line in lines) > max_chars:
                break
        body = '\n\n'.join(lines)
        if len(body) > max_chars:
            body = body[:max_chars].rstrip() + '\n\n[Truncated; the chat continues.]'
        header = f"Chat: {chat.get('title') or 'Untitled'} (id {chat.get('id')})"
        return header + '\n\n' + (body or '[This chat has no readable messages.]')
