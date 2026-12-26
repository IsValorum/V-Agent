"""Agent memory items (add/toggle/delete/delete all, migration, injection) and session search."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'agent'), str(Path(__file__).resolve().parents[1])]

import local_store  # noqa: E402
import memory_mcp  # noqa: E402
import memory_store  # noqa: E402
import session_search  # noqa: E402


class MemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.patch = patch.object(memory_store, 'DATA_ROOT', self.data)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_items_add_toggle_delete_and_clear(self):
        tea = memory_store.add('memory', 'Prefers tea.')
        ana = memory_store.add('profile', 'Name: Ana.')
        snapshot = memory_store.snapshot()
        self.assertEqual(len(snapshot['items']), 2)
        self.assertEqual(snapshot['chars'], {'memory': len('Prefers tea.'), 'profile': len('Name: Ana.')})
        memory_store.set_enabled(tea['id'], False)
        section = memory_store.prompt_section()
        self.assertNotIn('Prefers tea.', section)
        self.assertIn('Name: Ana.', section)
        memory_store.set_enabled(tea['id'], True)
        self.assertIn('Prefers tea.', memory_store.prompt_section())
        memory_store.delete(ana['id'])
        self.assertEqual(len(memory_store.snapshot()['items']), 1)
        with self.assertRaises(ValueError):
            memory_store.delete(ana['id'])
        memory_store.delete_all()
        self.assertEqual(memory_store.snapshot()['items'], [])
        self.assertFalse(memory_store.has_enabled())
        self.assertEqual(memory_store.prompt_section(), '')
        memory_store.add('memory', 'Keeps the guide only with active notes.')
        self.assertTrue(memory_store.has_enabled())
        self.assertIn('memory__save', memory_store.prompt_section())
        self.assertNotIn('memory__sessions', memory_store.prompt_section())
        self.assertIn('memory__sessions', memory_store.prompt_section(history=True))
        self.assertIn('memory__sessions', memory_store.prompt_section(history=True, memory=False))
        self.assertEqual(memory_store.prompt_section(memory=False), '')
        self.assertIn('only when the user explicitly asks', memory_store.prompt_section())
        self.assertIn('Skills and memory:', memory_store.prompt_section())
        without_skills = memory_store.prompt_section(skills=False)
        self.assertIn('Memory: memory notes', without_skills)
        self.assertNotIn('skills__skill', without_skills)
        self.assertIn('confirms a stable preference', memory_store.prompt_section(learning=True))
        self.assertIn('confirms a stable preference', memory_store.prompt_section(learning=True, skills=False))
        memory_store.delete_all()
        self.assertEqual(memory_store.prompt_section(), '')
        history_only = memory_store.prompt_section(history=True)
        self.assertIn('memory__sessions', history_only)
        self.assertNotIn('Skills and memory:', history_only)

    def test_limits_and_the_legacy_files_are_imported_once(self):
        with self.assertRaises(ValueError):
            memory_store.add('memory', 'x' * (memory_store.LIMITS['memory'] + 1))
        memory_store.add('memory', 'A')
        with self.assertRaises(ValueError) as raised:
            memory_store.add('memory', 'x' * memory_store.LIMITS['memory'])
        self.assertIn('2200', str(raised.exception))
        with self.assertRaises(ValueError):
            memory_store.add('unknown', 'x')
        legacy = Path(self.tmp.name) / 'memory'
        (legacy / 'memory.json').unlink()
        (legacy / 'MEMORY.md').write_text('One\nTwo\n', encoding='utf-8')
        (legacy / 'USER.md').write_text('Three\n', encoding='utf-8')
        items = memory_store.list_items()
        self.assertEqual(sorted(item['text'] for item in items), ['One', 'Three', 'Two'])
        self.assertTrue(all(item['enabled'] for item in items))
        self.assertEqual(sorted(item['target'] for item in items), ['memory', 'memory', 'profile'])
        self.assertFalse((legacy / 'MEMORY.md').exists())
        self.assertFalse((legacy / 'USER.md').exists())
        # Once migrated the JSON list is the source of truth; later legacy files are ignored.
        (legacy / 'USER.md').write_text('Four\n', encoding='utf-8')
        self.assertEqual(len(memory_store.list_items()), 3)

    def test_a_corrupt_store_is_kept_before_migrating(self):
        folder = Path(self.tmp.name) / 'memory'
        folder.mkdir(exist_ok=True)
        (folder / 'memory.json').write_text('{not json', encoding='utf-8')
        (folder / 'MEMORY.md').write_text('Note A\n', encoding='utf-8')
        items = memory_store.list_items()
        self.assertEqual([item['text'] for item in items], ['Note A'])
        backups = list(folder.glob('memory.json.corrupt-*'))
        self.assertEqual(len(backups), 1)
        self.assertIn('not json', backups[0].read_text(encoding='utf-8'))


class MemoryToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = patch.object(memory_store, 'DATA_ROOT', Path(self.tmp.name))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_add_replace_remove_and_duplicates(self):
        self.assertTrue(memory_mcp.call('save', {'action': 'add', 'target': 'memory', 'text': 'Likes tea.'})['saved'])
        self.assertFalse(memory_mcp.call('save', {'action': 'add', 'target': 'memory', 'text': 'Likes tea.'})['saved'])
        replaced = memory_mcp.call('save', {'action': 'replace', 'target': 'memory', 'old_text': 'tea', 'text': 'Likes coffee.'})
        self.assertEqual(replaced['chars'], len('Likes coffee.'))
        removed = memory_mcp.call('save', {'action': 'remove', 'target': 'memory', 'old_text': 'coffee'})
        self.assertEqual(removed['removed'], 1)
        listed = memory_mcp.call('save', {'action': 'list', 'target': 'memory'})
        self.assertEqual(listed['items'], [])
        self.assertEqual(listed['limits']['profile'], 1375)
        # Same text in another target or disabled does not block adding an active memory note.
        profile_note = memory_store.add('profile', 'Uses dark theme.')
        self.assertTrue(memory_mcp.call('save', {'action': 'add', 'target': 'memory', 'text': 'Uses dark theme.'})['saved'])
        disabled_note = memory_store.add('memory', 'Temporary note.')
        memory_store.set_enabled(disabled_note['id'], False)
        self.assertTrue(memory_mcp.call('save', {'action': 'add', 'target': 'memory', 'text': 'Temporary note.'})['saved'])
        memory_store.delete(profile_note['id'])

    def test_errors_are_tool_errors_with_guidance(self):
        result = memory_mcp.execute_request({'name': 'save', 'arguments': {'action': 'replace', 'target': 'memory', 'old_text': 'missing', 'text': 'x'}})
        self.assertTrue(result['isError'])
        self.assertIn('old_text was not found', result['content'][0]['text'])
        long_result = memory_mcp.execute_request({'name': 'save', 'arguments': {'action': 'add', 'target': 'profile', 'text': 'x' * 1400}})
        self.assertTrue(long_result['isError'])
        self.assertIn('1375', long_result['content'][0]['text'])
        unknown = memory_mcp.execute_request({'name': 'save', 'arguments': {'action': 'add', 'target': 'elsewhere', 'text': 'x'}})
        self.assertTrue(unknown['isError'])
        stripped = memory_mcp.execute_request({'name': 'save', 'arguments': {'action': 'list', 'target': 'memory', '_pc_access_key': 'secret', '_pc_workspace': {'id': 'x'}}})
        self.assertNotIn('isError', stripped)


class MemoryPromptSwitchTests(unittest.TestCase):
    def test_turn_notes_keep_the_prefix(self):
        import agent
        first = agent.attach_turn_note([{'role': 'system', 'content': 'rules'}, {'role': 'user', 'content': 'first'}],
                                       'NOTE')
        second = agent.attach_turn_note([*first, {'role': 'assistant', 'content': 'ok'},
                                         {'role': 'user', 'content': 'second'}], 'NOTE')
        self.assertEqual(second[0], first[0])
        self.assertEqual(second[1], first[1])
        self.assertTrue(second[3]['content'].endswith('[NOTE]'))


class ApprovalTests(unittest.TestCase):
    def test_past_chat_reads_ask_and_saving_a_note_asks(self):
        from tool_approvals import needs_approval
        for mode in ('ask', 'auto'):
            self.assertTrue(needs_approval(mode, 'memory__sessions', {'action': 'search'}, 'balanced', False), mode)
            self.assertTrue(needs_approval(mode, 'memory__search_sessions', {}, 'balanced', False), mode)
            self.assertTrue(needs_approval(mode, 'memory__read_session', {}, 'balanced', False), mode)
            self.assertTrue(needs_approval(mode, 'memory__save', {'action': 'add'}, 'balanced', False), mode)
        self.assertFalse(needs_approval('run', 'memory__sessions', {'action': 'read'}, 'balanced', False))
        self.assertFalse(needs_approval('run', 'memory__search_sessions', {}, 'balanced', False))
        self.assertFalse(needs_approval('run', 'memory__save', {'action': 'add'}, 'balanced', False))
        self.assertTrue(needs_approval('ask', 'pc__fs_write', {'path': 'a.txt'}, 'balanced', False))


class SessionSearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sessions = local_store.Sessions(root=Path(self.tmp.name))
        self.search = session_search.SessionSearch(self.sessions)
        chat_a = {'id': 'chat-a', 'title': 'Caché de prompts', 'ts': 1000, 'messages': [
            {'role': 'user', 'content': 'Cómo configurar la caché de prompts en Claude'},
            {'role': 'assistant', 'content': 'Usa cache_control en el sistema y ánimo.'}]}
        chat_b = {'id': 'chat-b', 'title': 'Cocina', 'ts': 2000, 'messages': [
            {'role': 'user', 'content': 'Receta de tortilla de patatas'}]}
        self.saved_a = self.sessions.save(chat_a)
        self.saved_b = self.sessions.save(chat_b)

    def tearDown(self):
        self.tmp.cleanup()

    def test_search_finds_by_content_and_title(self):
        results = self.search.search('cache_control')
        self.assertEqual([item['id'] for item in results], ['chat-a'])
        self.assertIn('cache_control', results[0]['snippet'])
        self.assertEqual(self.search.search('tortilla')[0]['id'], 'chat-b')
        self.assertEqual(self.search.search('Caché')[0]['id'], 'chat-a')
        self.assertEqual(self.search.search('zzzznothing'), [])

    def test_bad_queries_and_reading(self):
        with self.assertRaises(ValueError):
            self.search.search('!!')
        with self.assertRaises(ValueError):
            self.search.read('missing-chat')
        text = self.search.read('chat-a')
        self.assertIn('[user]', text)
        self.assertIn('cache_control', text)
        self.assertIn('Caché de prompts', text)
        # Raw FTS operators in the query are neutralized into plain words, never executed as syntax.
        self.assertEqual(self.search.search('cache_control" OR NEAR(tortilla'), [])

    def test_deleted_chats_leave_the_index(self):
        self.sessions.delete('chat-b', self.saved_b['revision'])
        self.assertEqual(self.search.search('tortilla'), [])
        with self.assertRaises(ValueError):
            self.search.read('chat-b')


    def test_unified_memory_sessions_supports_search_read_inference_and_legacy_routes(self):
        import json
        import memory_mcp
        with patch.object(memory_mcp, '_search', return_value=self.search):
            found = memory_mcp.call('sessions', {'action': 'search', 'query': 'Claude'})
            self.assertEqual([r['id'] for r in found['results']], ['chat-a'])
            inferred_search = memory_mcp.call('sessions', {'query': 'Claude'})
            self.assertEqual([r['id'] for r in inferred_search['results']], ['chat-a'])
            read = memory_mcp.call('sessions', {'action': 'read', 'id': 'chat-a'})
            self.assertIn('cache_control', json.dumps(read))
            inferred_read = memory_mcp.call('sessions', {'id': 'chat-a'})
            self.assertIn('cache_control', json.dumps(inferred_read))
            # Legacy routes remain callable identically.
            legacy_search = memory_mcp.call('search_sessions', {'query': 'Claude'})
            self.assertEqual([r['id'] for r in legacy_search['results']], ['chat-a'])
            legacy_read = memory_mcp.call('read_session', {'id': 'chat-a'})
            self.assertIn('cache_control', json.dumps(legacy_read))
            with self.assertRaises(ValueError):
                memory_mcp.call('sessions', {'action': 'delete'})


if __name__ == '__main__':
    unittest.main()
