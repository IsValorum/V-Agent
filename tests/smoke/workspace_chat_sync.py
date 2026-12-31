"""Chat <-> sandbox folder coupling against an isolated core (temporary data, no model needed).

    .venv\\Scripts\\python tests\\smoke\\workspace_chat_sync.py

Checks: deleting a chat removes its folder (even with a console open in it); deleting the folder
removes the chat; chats that never had a folder survive; project chats follow the same rule for
their own sandbox folder while project folders are never deleted; a folder locked by another
process is reported as pending and removed on a later check.
"""
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from isolated_core import IsolatedCore  # noqa: E402


def save_chat(core, chat_id):
    saved = core.post('/api/v1/sessions/save', {'session': {
        'id': chat_id, 'title': chat_id, 'ts': int(time.time() * 1000),
        'messages': [{'role': 'user', 'content': 'hola'}]}, 'revision': 0})
    return saved['session']['revision']


def listed(core, chat_id):
    return any(chat['id'] == chat_id for chat in core.get('/api/v1/sessions')['sessions'])


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print('OK', message)


def main():
    with IsolatedCore(port=19381) as core:
        # 1. Deleting a chat removes its sandbox folder and all files inside.
        revision = save_chat(core, 'sync-chat-1')
        core.post('/api/workspace/open', {'conversation_id': 'sync-chat-1', 'prepare_only': True})
        folder = core.workspace('sync-chat-1')
        (folder / 'dato.txt').write_text('hola', encoding='utf-8')
        result = core.post('/api/v1/sessions/delete', {'id': 'sync-chat-1', 'revision': revision})
        check(result.get('deleted') and result.get('workspace_removed') and not result.get('workspace_pending'),
              'deleting a chat reports its folder removed')
        check(not folder.exists() and not listed(core, 'sync-chat-1'),
              'deleting a chat removes its folder and its session')

        # 2. Deleting the sandbox folder removes the conversation.
        save_chat(core, 'sync-chat-2')
        core.post('/api/workspace/open', {'conversation_id': 'sync-chat-2', 'prepare_only': True})
        shutil.rmtree(core.workspace('sync-chat-2'))
        status = core.get('/api/v1/sessions/status')
        check('sync-chat-2' not in status['ids'] and not listed(core, 'sync-chat-2'),
              'deleting the folder removes the conversation from the history')

        # 3. A chat that never had a sandbox folder is not touched.
        save_chat(core, 'sync-chat-old')
        check('sync-chat-old' in core.get('/api/v1/sessions/status')['ids'] and listed(core, 'sync-chat-old'),
              'a chat that never had a folder survives')

        # 4. A project chat's own sandbox folder triggers the same rule; the project folder is never deleted.
        project_dir = core.data / 'project'
        project_dir.mkdir()
        (project_dir / 'keep.txt').write_text('importante', encoding='utf-8')
        save_chat(core, 'sync-chat-project')
        core.post('/api/projects/select', {'conversation_id': 'sync-chat-project', 'path': str(project_dir)})
        core.post('/api/workspace/open', {'conversation_id': 'sync-chat-project', 'prepare_only': True})
        auxiliary = core.workspace('sync-chat-project')
        shutil.rmtree(auxiliary)
        core.get('/api/v1/sessions/status')
        check(not listed(core, 'sync-chat-project') and (project_dir / 'keep.txt').exists(),
              'deleting a project chat sandbox folder removes the chat, never the project folder')
        save_chat(core, 'sync-chat-project-2')
        core.post('/api/projects/select', {'conversation_id': 'sync-chat-project-2', 'path': str(project_dir)})
        core.post('/api/workspace/open', {'conversation_id': 'sync-chat-project-2', 'prepare_only': True})
        auxiliary = core.workspace('sync-chat-project-2')
        (auxiliary / 'aux.txt').write_text('aux', encoding='utf-8')
        revision = core.get('/api/v1/sessions')['sessions']
        revision = next(chat['revision'] for chat in revision if chat['id'] == 'sync-chat-project-2')
        core.post('/api/v1/sessions/delete', {'id': 'sync-chat-project-2', 'revision': revision})
        check(not auxiliary.exists() and (project_dir / 'keep.txt').exists(),
              'deleting a project chat removes only its auxiliary folder, never the project folder')

        # 5. A folder held by another process is reported as pending and retried later.
        revision = save_chat(core, 'sync-chat-locked')
        core.post('/api/workspace/open', {'conversation_id': 'sync-chat-locked', 'prepare_only': True})
        locked = core.workspace('sync-chat-locked')
        (locked / 'x.txt').write_text('x', encoding='utf-8')
        holder = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], cwd=str(locked))
        try:
            result = core.post('/api/v1/sessions/delete', {'id': 'sync-chat-locked', 'revision': revision})
            check(result.get('deleted') and not result.get('workspace_removed') and result.get('workspace_pending'),
                  'a locked folder is reported as pending, not as removed')
            check(locked.exists() and not listed(core, 'sync-chat-locked'),
                  'the chat is gone while its locked folder waits for retry')
        finally:
            holder.terminate()
            holder.wait(timeout=10)
        time.sleep(0.3)
        status = core.get('/api/v1/sessions/status')
        check(not locked.exists(), 'the pending folder is removed on the next check')

        # 6. A console working inside the folder does not block the deletion.
        core.post('/api/access', {'mode': 'full_pc'})
        revision = save_chat(core, 'sync-chat-console')
        core.post('/api/workspace/open', {'conversation_id': 'sync-chat-console', 'prepare_only': True})
        console_folder = core.workspace('sync-chat-console')
        (console_folder / 'c.txt').write_text('c', encoding='utf-8')
        core.post('/api/harness/console', {'action': 'new_tab', 'conversation_id': 'sync-chat-console', 'shell': 'cmd'})
        core.post('/api/harness/console', {'action': 'warm', 'conversation_id': 'sync-chat-console', 'shell': 'cmd'})
        result = core.post('/api/v1/sessions/delete', {'id': 'sync-chat-console', 'revision': revision})
        check(result.get('workspace_removed') and not console_folder.exists(),
              'a console open in the chat folder does not block its deletion')

    print('workspace chat sync: all checks OK')


if __name__ == '__main__':
    main()
