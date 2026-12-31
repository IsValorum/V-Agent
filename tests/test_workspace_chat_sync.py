"""Chat <-> sandbox folder coupling: deleting a chat removes its folder and vice versa."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))

import agent  # noqa: E402
from access_policy import AccessPolicy  # noqa: E402
from local_store import Sessions  # noqa: E402
from projects import ProjectStore  # noqa: E402


def save_chat(sessions, chat_id):
    return sessions.save({'id': chat_id, 'title': chat_id, 'ts': 1,
                          'messages': [{'role': 'user', 'content': 'hola'}]})


class WorkspaceIndexTests(unittest.TestCase):
    def test_folder_owner_is_remembered_until_forgotten(self):
        with tempfile.TemporaryDirectory() as tmp:
            policy = AccessPolicy(Path(tmp) / 'workspaces')
            conv = policy.for_conversation('chat-a')
            self.assertIn('chat-a', policy.registered_conversations())
            self.assertTrue((Path(tmp) / 'workspaces' / 'conversation-folders.json').is_file())
            self.assertEqual(policy.conversation_workspace_state('chat-a'), 'present')
            shutil.rmtree(conv.root)
            self.assertEqual(policy.conversation_workspace_state('chat-a'), 'missing')
            policy.forget_conversation('chat-a')
            self.assertNotIn('chat-a', policy.registered_conversations())

    def test_scan_registers_only_existing_folders_that_are_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            policy = AccessPolicy(Path(tmp) / 'workspaces')
            (policy.workspaces / 'chat-old').mkdir(parents=True)
            (policy.workspaces / 'chat-other').mkdir()
            policy.scan_conversation_folders({'chat-old'}.__contains__)
            self.assertEqual(policy.registered_conversations(), {'chat-old'})

    def test_temporary_chat_folder_without_session_is_forgotten_silently(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            policy = AccessPolicy(base / 'workspaces')
            sessions = Sessions(base / 'data')
            projects = ProjectStore(base / 'projects.json')
            folder = policy.for_conversation('tmp-1234')
            self.assertIn('tmp-1234', policy.registered_conversations())
            shutil.rmtree(folder.root)
            self.assertEqual(agent.prune_missing_workspace_sessions(policy, sessions, projects), [])
            self.assertNotIn('tmp-1234', policy.registered_conversations())

    def test_promoted_temporary_chat_follows_the_folder_rule(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            policy = AccessPolicy(base / 'workspaces')
            sessions = Sessions(base / 'data')
            projects = ProjectStore(base / 'projects.json')
            save_chat(sessions, 'tmp-promoted')
            folder = policy.for_conversation('tmp-promoted')
            shutil.rmtree(folder.root)
            self.assertEqual(agent.prune_missing_workspace_sessions(policy, sessions, projects),
                             ['tmp-promoted'])
            self.assertIsNone(sessions.get('tmp-promoted'))

    def test_locked_folder_fails_loudly_instead_of_claiming_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            policy = AccessPolicy(Path(tmp) / 'workspaces')
            conv = policy.for_conversation('chat-locked')
            file_path = conv.root / 'file.txt'
            file_path.write_text('hola', encoding='utf-8')
            # An open handle inside the folder reliably blocks its deletion on Windows. Spawning a
            # child whose working directory was the folder was a race: if it had not started yet,
            # the folder was removed and the test failed randomly.
            with open(file_path, 'r+b'):
                with self.assertRaises(OSError):
                    policy.remove_conversation('chat-locked')
                self.assertTrue(conv.root.exists())
            self.assertTrue(policy.remove_conversation('chat-locked'))
            self.assertFalse(conv.root.exists())

    def test_release_workspace_closes_only_the_deleted_chats_tabs(self):
        from local_console import ConsoleHub
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'workspaces' / 'conversations' / 'chat-x'
            root.mkdir(parents=True)
            hub = ConsoleHub()
            try:
                own = hub.new_tab('cmd', None, agent=True, owner_id='chat-x')
                other = hub.new_tab('cmd', None, agent=True, owner_id='chat-y')
                hub.tabs[own['tab_id']].workspace = str(root)
                hub.tabs[own['tab_id']].owner_workspace = str(root) + '|chat-x'
                released = hub.release_workspace(owner_id='chat-x', root=str(root))
                self.assertEqual(released, 1)
                self.assertNotIn(own['tab_id'], hub.tabs)
                self.assertIn(other['tab_id'], hub.tabs)
            finally:
                hub.close()


class PruneMissingWorkspaceTests(unittest.TestCase):
    def test_prune_deletes_chats_whose_own_folder_disappeared_but_keeps_old_chats(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            policy = AccessPolicy(base / 'workspaces')
            sessions = Sessions(base / 'data')
            projects = ProjectStore(base / 'projects.json')
            project_dir = base / 'project'
            project_dir.mkdir()
            (project_dir / 'keep.txt').write_text('importante', encoding='utf-8')

            save_chat(sessions, 'chat-keep')
            policy.for_conversation('chat-keep')
            save_chat(sessions, 'chat-gone')
            gone = policy.for_conversation('chat-gone')
            shutil.rmtree(gone.root)
            save_chat(sessions, 'chat-old')          # never had a sandbox folder
            save_chat(sessions, 'chat-project')
            project_folder = policy.for_conversation('chat-project')
            projects.select('chat-project', path=str(project_dir))
            shutil.rmtree(project_folder.root)

            removed = agent.prune_missing_workspace_sessions(policy, sessions, projects)
            self.assertEqual(removed, ['chat-gone', 'chat-project'])
            self.assertIsNone(sessions.get('chat-gone'))
            self.assertIsNotNone(sessions.get('chat-keep'))
            self.assertIsNotNone(sessions.get('chat-old'))
            self.assertIsNone(sessions.get('chat-project'))
            self.assertIsNone(projects.snapshot('chat-project')['selected'])
            self.assertEqual((project_dir / 'keep.txt').read_text(encoding='utf-8'), 'importante')
            self.assertNotIn('chat-project', policy.registered_conversations())

    def test_prune_skips_the_conversation_that_is_streaming(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            policy = AccessPolicy(base / 'workspaces')
            sessions = Sessions(base / 'data')
            projects = ProjectStore(base / 'projects.json')
            save_chat(sessions, 'chat-active')
            folder = policy.for_conversation('chat-active')
            shutil.rmtree(folder.root)
            with agent.ACTIVE_CONTEXT_LOCK:
                agent.ACTIVE_CONTEXT_RUN.clear()
                agent.ACTIVE_CONTEXT_RUN.update(conversation_id='chat-active')
            try:
                self.assertEqual(agent.prune_missing_workspace_sessions(policy, sessions, projects), [])
                self.assertIsNotNone(sessions.get('chat-active'))
            finally:
                with agent.ACTIVE_CONTEXT_LOCK:
                    agent.ACTIVE_CONTEXT_RUN.clear()
            self.assertEqual(agent.prune_missing_workspace_sessions(policy, sessions, projects),
                             ['chat-active'])
            self.assertIsNone(sessions.get('chat-active'))

    def test_pending_removal_is_retried_on_the_next_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            policy = AccessPolicy(base / 'workspaces')
            sessions = Sessions(base / 'data')
            projects = ProjectStore(base / 'projects.json')
            saved = save_chat(sessions, 'chat-pending')
            folder = policy.for_conversation('chat-pending')
            (folder.root / 'file.txt').write_text('hola', encoding='utf-8')
            sessions.delete('chat-pending', saved['revision'])
            policy.forget_conversation('chat-pending')
            policy.mark_pending_removal('chat-pending')
            self.assertTrue(folder.root.exists())
            self.assertEqual(agent.prune_missing_workspace_sessions(policy, sessions, projects), [])
            self.assertFalse(folder.root.exists())
            self.assertEqual(policy.pending_removals(), set())


if __name__ == '__main__':
    unittest.main()
