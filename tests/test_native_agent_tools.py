"""Native orchestration tools: policy, planning, scheduling and a real nested subagent turn."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path[:0] = ['agent', '.']

import agent
import planning_tools
import schedule_tool
from prompt_cache import SystemPromptCache
from scheduled import ScheduledTasks
from tool_approvals import needs_approval


def sse(delta, finish=None):
    choice = {'delta': delta}
    if finish:
        choice['finish_reason'] = finish
    return ('data: ' + json.dumps({'choices': [choice]})).encode()


DONE = b'data: [DONE]'


def function(name, description='', properties=None):
    return {'type': 'function', 'function': {
        'name': name, 'description': description,
        'parameters': {'type': 'object', 'properties': properties or {}}}}


class NativePolicyTests(unittest.TestCase):
    def setUp(self):
        self.saved_deferred = dict(agent.DIFERIDAS)
        agent.DIFERIDAS.clear()
        self.snapshots = SystemPromptCache(max_entries=32, path=None)
        self.snapshot_patch = patch.object(agent.prompt_cache, 'SYSTEM_PROMPTS', self.snapshots)
        self.snapshot_patch.start()
        self.addCleanup(self.snapshot_patch.stop)

    def tearDown(self):
        agent.DIFERIDAS.clear()
        agent.DIFERIDAS.update(self.saved_deferred)

    def names(self, functions, profile='balanced', full=True, mcp=()):
        hub = MagicMock()
        hub.openai_tools.return_value = list(mcp)
        hub.routes.return_value = {}
        hub.wait.return_value = None
        with patch.object(agent, 'HUB', hub), \
             patch.object(agent.ACCESS, 'snapshot', return_value={'mode': 'full_pc' if full else 'sandbox'}), \
             patch('extensions.enabled_configs', return_value={}):
            return [item['function']['name'] for item in agent.tools_for(functions, profile)]

    def test_native_tools_follow_the_same_level_matrix(self):
        fn = {key: True for key in ('search', 'visit', 'files', 'shell', 'browser',
                                    'web', 'console', 'computer', 'admin', 'plan', 'goal',
                                    'subagent', 'schedule', 'ask_user')}
        light = set(self.names(fn, 'light'))
        standard = set(self.names(fn, 'balanced'))
        complete = set(self.names(fn, 'advanced'))
        self.assertEqual(light & {'agent__plan', 'agent__ask_user'},
                         {'agent__plan', 'agent__ask_user'})
        self.assertFalse(light & {'agent__subagent', 'agent__goal', 'agent__schedule'})
        for name in ('agent__plan', 'agent__ask_user', 'agent__subagent', 'agent__goal', 'agent__schedule'):
            self.assertIn(name, standard)
            self.assertIn(name, complete)
        self.assertEqual(set(self.names(fn, 'text')), set())

    def test_missing_mcp_servers_do_not_discard_native_tools(self):
        names = self.names({'plan': True, 'ask_user': True}, 'balanced')
        self.assertEqual(set(names), {'agent__plan', 'agent__ask_user'})
        self.assertEqual(self.names({'files': True}, 'balanced'), [])

    def test_sandbox_still_gets_native_tools_when_mcp_list_is_rendered(self):
        functions = {key: True for key in ('files', 'shell', 'browser', 'web', 'plan', 'goal',
                                           'subagent', 'schedule', 'ask_user')}
        names = set(self.names(functions, 'balanced', full=False,
                               mcp=[function('pc__fs_read'), function('pc__terminal')]))
        for name in ('agent__plan', 'agent__goal', 'agent__subagent', 'agent__schedule', 'agent__ask_user'):
            self.assertIn(name, names)
        self.assertIn('pc__fs_read', names)
        self.assertIn('pc__terminal', names)

    def test_planning_and_subagent_wrapper_do_not_prompt_but_schedule_changes_do(self):
        for name, args in [('agent__plan', {'todos': []}),
                           ('agent__goal', {'action': 'set', 'goal': 'x'}),
                           ('agent__subagent', {'task': 'x'}),
                           ('agent__schedule', {'action': 'list'})]:
            self.assertFalse(needs_approval('auto', name, args, 'balanced', True), name)
            self.assertFalse(needs_approval('run', name, args, 'balanced', True), name)
        change = {'action': 'create', 'name': 'x', 'prompt': 'y', 'every_minutes': 10}
        self.assertTrue(needs_approval('auto', 'agent__schedule', change, 'balanced', True))
        self.assertTrue(needs_approval('ask', 'agent__schedule', change, 'balanced', True))
        self.assertFalse(needs_approval('run', 'agent__schedule', change, 'balanced', True))

    def test_native_switch_controls_ask_user_presence(self):
        seen = []

        def stream(payload, control):
            seen.append(payload)
            yield sse({'content': 'ok'}, 'stop')
            yield DONE

        hub = MagicMock()
        hub.openai_tools.return_value = [function('pc__fs_read')]
        hub.wait.return_value = None
        hub.routes.return_value = {}

        run_seq = [0]

        def run(functions, frontend_ask=True):
            seen.clear()
            run_seq[0] += 1
            body = {'model': 'test', 'conversation_id': 'native-ask-' + str(run_seq[0]),
                    'agent_profile': 'balanced', 'permission_mode': 'run',
                    'functions': {'files': True, **functions}, 'ask_user': frontend_ask,
                    'messages': [{'role': 'user', 'content': 'hola'}], 'rounds': 3}
            with patch.object(agent, 'HUB', hub), \
                 patch.object(agent, 'VRAM_AUTO', False), \
                 patch.object(agent.ACCESS, 'snapshot', return_value={'mode': 'full_pc'}), \
                 patch('extensions.enabled_configs', return_value={}), \
                 patch.object(agent, 'tokenizer_del_modelo', lambda _: None), \
                 patch.object(agent, 'engine_context', lambda *a: 32768), \
                 patch.object(agent, 'engine_chat_stream', stream):
                events = list(agent._run_chat_stream(body))
            self.assertFalse([event for event in events if event.get('type') == 'error'])
            return [item['function']['name'] for item in seen[-1].get('tools') or []]

        self.assertIn('agent__ask_user', run({'ask_user': True}))
        self.assertNotIn('agent__ask_user', run({'ask_user': False}))
        self.assertNotIn('agent__ask_user', run({'ask_user': True}, frontend_ask=False))
        # An older API client without the new key still gets ask_user when it asks for it.
        self.assertIn('agent__ask_user', run({}))
        for key, name in (('plan', 'agent__plan'), ('goal', 'agent__goal'), ('subagent', 'agent__subagent'),
                          ('schedule', 'agent__schedule')):
            with self.subTest(switch=key):
                self.assertIn(name, run({key: True}), 'enabled native tool reaches the engine payload')
                self.assertNotIn(name, run({key: False}), 'disabled native tool is absent from the engine payload')

    def test_deferred_ask_user_is_not_duplicated_as_resident(self):
        class DeferredOptions:
            def get(self):
                return {'tools': {'defer': True}}

        seen = []

        def stream(payload, control):
            seen.append(payload)
            yield sse({'content': 'ok'}, 'stop')
            yield DONE

        hub = MagicMock()
        hub.openai_tools.return_value = [function('pc__fs_read')]
        hub.wait.return_value = None
        hub.routes.return_value = {}
        body = {'model': 'test', 'conversation_id': 'native-defer-chat',
                'agent_profile': 'balanced', 'permission_mode': 'run',
                'functions': {'files': True, 'ask_user': True}, 'ask_user': True,
                'messages': [{'role': 'user', 'content': 'hola'}], 'rounds': 3}
        with patch.object(agent, 'HUB', hub), \
             patch.object(agent, 'VRAM_AUTO', False), \
             patch.object(agent.ACCESS, 'snapshot', return_value={'mode': 'full_pc'}), \
             patch('extensions.enabled_configs', return_value={}), \
             patch('mcp_options.OPTIONS', DeferredOptions()), \
             patch.object(agent, 'tokenizer_del_modelo', lambda _: None), \
             patch.object(agent, 'engine_context', lambda *a: 32768), \
             patch.object(agent, 'engine_chat_stream', stream):
            events = list(agent._run_chat_stream(body))
        self.assertFalse([event for event in events if event.get('type') == 'error'])
        resident = [item['function']['name'] for item in seen[-1].get('tools') or []]
        self.assertNotIn('agent__ask_user', resident, 'ask_user stays in the deferred store, not duplicated as a resident tool')
        self.assertIn('agent__ask_user', agent.DIFERIDAS)
        self.assertIn('tools__call', resident)

        # Disabling the only enabled function on a new chat must not leave bridges advertising an empty store.
        seen.clear()
        body_only_disabled = {**body, 'conversation_id': 'native-defer-chat-empty',
                              'ask_user': False, 'functions': {'ask_user': True}}
        with patch.object(agent, 'HUB', hub), \
             patch.object(agent, 'VRAM_AUTO', False), \
             patch.object(agent.ACCESS, 'snapshot', return_value={'mode': 'full_pc'}), \
             patch('extensions.enabled_configs', return_value={}), \
             patch('mcp_options.OPTIONS', DeferredOptions()), \
             patch.object(agent, 'tokenizer_del_modelo', lambda _: None), \
             patch.object(agent, 'engine_context', lambda *a: 32768), \
             patch.object(agent, 'engine_chat_stream', stream):
            events = list(agent._run_chat_stream(body_only_disabled))
        self.assertFalse([event for event in events if event.get('type') == 'error'])
        self.assertEqual([item['function']['name'] for item in seen[-1].get('tools') or []], [])
        self.assertEqual(agent.DIFERIDAS, {})

        # Non-deferred ask_user-only opt-out also has zero tools and no stale tool-use rule.
        seen.clear()
        with patch.object(agent, 'HUB', hub), \
             patch.object(agent, 'VRAM_AUTO', False), \
             patch.object(agent.ACCESS, 'snapshot', return_value={'mode': 'full_pc'}), \
             patch('extensions.enabled_configs', return_value={}), \
             patch.object(agent, 'tokenizer_del_modelo', lambda _: None), \
             patch.object(agent, 'engine_context', lambda *a: 32768), \
             patch.object(agent, 'engine_chat_stream', stream):
            events = list(agent._run_chat_stream(body_only_disabled))
        self.assertFalse([event for event in events if event.get('type') == 'error'])
        payload = seen[-1]
        self.assertEqual(payload.get('tools') or [], [])
        system = '\n'.join(str(m.get('content') or '') for m in payload.get('messages', []) if m.get('role') == 'system')
        self.assertNotIn('Use the appropriate tool listed above', system)
        self.assertNotIn('Use tools instead of describing what you would do', system)

    def test_deferred_direct_calls_are_bridged_and_the_model_history_is_canonical(self):
        class DeferredOptions:
            def get(self):
                return {'tools': {'defer': True}}

        planning_tools.reset_state()
        self.addCleanup(planning_tools.reset_state)
        seen = []

        def stream(payload, control):
            seen.append(payload)
            if len(seen) == 1:
                todos = [{'content': 'Crear archivos', 'status': 'in_progress'}]
                calls = [
                    {'index': 0, 'id': 'direct-plan', 'type': 'function', 'function': {
                        'name': 'agent__plan',
                        'arguments': json.dumps({'name': 'agent__plan', 'arguments': {'todos': todos}})}},
                    {'index': 1, 'id': 'direct-goal', 'type': 'function', 'function': {
                        'name': 'agent__goal',
                        'arguments': json.dumps({'action': 'set', 'goal': 'Terminar la tarea',
                                                 'name': 'agent__goal'})}},
                ]
                yield sse({'tool_calls': calls}, 'tool_calls')
            else:
                yield sse({'content': 'Listo.'}, 'stop')
            yield DONE

        hub = MagicMock()
        hub.openai_tools.return_value = []
        hub.wait.return_value = None
        hub.routes.return_value = {}
        body = {'model': 'test', 'conversation_id': 'native-direct-deferred',
                'agent_profile': 'balanced', 'permission_mode': 'run',
                'functions': {'plan': True, 'goal': True},
                'messages': [{'role': 'user', 'content': 'Trabaja'}], 'rounds': 4}
        with patch.object(agent, 'HUB', hub), \
             patch.object(agent, 'VRAM_AUTO', False), \
             patch.object(agent.ACCESS, 'snapshot', return_value={'mode': 'full_pc'}), \
             patch('extensions.enabled_configs', return_value={}), \
             patch('mcp_options.OPTIONS', DeferredOptions()), \
             patch.object(agent, 'tokenizer_del_modelo', lambda _: None), \
             patch.object(agent, 'engine_context', lambda *a: 32768), \
             patch.object(agent, 'engine_chat_stream', stream):
            events = list(agent._run_chat_stream(body))
        self.assertFalse([event for event in events if event.get('type') == 'error'])
        first_tools = [item['function']['name'] for item in seen[0].get('tools') or []]
        self.assertEqual(set(first_tools), {'tools__search', 'tools__call'})
        self.assertNotIn('agent__plan', first_tools)
        self.assertNotIn('agent__goal', first_tools)
        results = {event['name']: event for event in events
                   if event.get('type') == 'tool_result' and event.get('name', '').startswith('agent__')}
        self.assertTrue(results['agent__plan']['ok'], results['agent__plan']['result'])
        self.assertIn('Plan updated', results['agent__plan']['result'])
        self.assertTrue(results['agent__goal']['ok'], results['agent__goal']['result'])
        self.assertIn('Goal set (active)', results['agent__goal']['result'])
        assistant = [m for m in seen[1]['messages'] if m.get('role') == 'assistant' and m.get('tool_calls')][-1]
        canonical = [(c['function']['name'], json.loads(c['function']['arguments']))
                     for c in assistant['tool_calls']]
        self.assertEqual([name for name, _ in canonical], ['tools__call', 'tools__call'])
        self.assertEqual(canonical[0][1]['name'], 'agent__plan')
        self.assertEqual(canonical[0][1]['arguments']['todos'][0]['content'], 'Crear archivos')
        self.assertEqual(canonical[1][1]['name'], 'agent__goal')
        self.assertNotIn('name', canonical[1][1]['arguments'])
        self.assertEqual(canonical[1][1]['arguments']['action'], 'set')
        self.assertEqual(events[-1]['content'], 'Listo.')

    def test_plan_reminder_nudges_next_round_without_polluting_the_turn_log(self):
        planning_tools.reset_state()
        self.addCleanup(planning_tools.reset_state)
        seen = []

        def stream(payload, control):
            seen.append(payload)
            if len(seen) == 1:
                yield sse({'tool_calls': [{'index': 0, 'id': 'plan-remind-1', 'type': 'function', 'function': {
                    'name': 'agent__plan',
                    'arguments': json.dumps({'todos': [
                        {'content': 'Paso uno', 'status': 'in_progress'},
                        {'content': 'Paso dos', 'status': 'pending'}]})}}]}, 'tool_calls')
            elif len(seen) == 2:
                yield sse({'tool_calls': [{'index': 0, 'id': 'goal-remind-1', 'type': 'function', 'function': {
                    'name': 'agent__goal', 'arguments': json.dumps({'action': 'get'})}}]}, 'tool_calls')
            else:
                yield sse({'content': 'Listo.'}, 'stop')
            yield DONE

        hub = MagicMock()
        hub.openai_tools.return_value = []
        hub.wait.return_value = None
        hub.routes.return_value = {}
        body = {'model': 'test', 'conversation_id': 'native-plan-reminder',
                'agent_profile': 'balanced', 'permission_mode': 'run',
                'functions': {'plan': True, 'goal': True},
                'messages': [{'role': 'user', 'content': 'Trabaja'}], 'rounds': 5}
        with patch.object(agent, 'HUB', hub), \
             patch.object(agent, 'VRAM_AUTO', False), \
             patch.object(agent.ACCESS, 'snapshot', return_value={'mode': 'full_pc'}), \
             patch('extensions.enabled_configs', return_value={}), \
             patch.object(agent, 'tokenizer_del_modelo', lambda _: None), \
             patch.object(agent, 'engine_context', lambda *a: 32768), \
             patch.object(agent, 'engine_chat_stream', stream):
            events = list(agent._run_chat_stream(body))
        self.assertFalse([event for event in events if event.get('type') == 'error'])
        # The plan-update round itself needs no extra nudge.
        after_plan = [m for m in seen[1]['messages'] if m.get('role') == 'tool']
        self.assertNotIn('[Checklist 0/2 completed.', after_plan[-1]['content'])
        # After another tool round, the live context carries the current plan state.
        after_goal = [m for m in seen[2]['messages'] if m.get('role') == 'tool']
        self.assertIn('[Checklist 0/2 completed.', after_goal[-1]['content'])
        self.assertIn('in_progress: #1 "Paso uno"', after_goal[-1]['content'])
        # The persisted model_turn (turn_log) must keep the clean tool result.
        self.assertFalse(any('[Checklist 0/2 completed.' in str(m.get('content') or '')
                             for m in events[-1]['turn']))
        self.assertEqual(events[-1]['content'], 'Listo.')


class PlanningToolsTests(unittest.TestCase):
    def setUp(self):
        planning_tools.reset_state()

    def test_plan_roundtrip_validation_and_clear(self):
        out = planning_tools.plan('chat-a', {'todos': [
            {'content': '  Read   files ', 'status': 'in_progress'},
            {'content': 'Edit file', 'status': 'pending'},
            {'content': 'Verify', 'status': 'completed'}]})
        self.assertIn('1/3 completed', out)
        self.assertIn('1. [>] Read files', out)
        self.assertEqual(planning_tools._PLANS['chat-a'][0]['content'], 'Read files')
        with self.assertRaisesRegex(ValueError, 'Only one todo'):
            planning_tools.plan('chat-a', {'todos': [
                {'content': 'A', 'status': 'in_progress'},
                {'content': 'B', 'status': 'in_progress'}]})
        # "done"/"complete" are accepted as synonyms of completed; a real nonsense value is rejected.
        self.assertIn('Plan updated (1/1 completed)',
                      planning_tools.plan('chat-a', {'todos': [{'content': 'A', 'status': 'done'}]}))
        with self.assertRaisesRegex(ValueError, 'status must be'):
            planning_tools.plan('chat-a', {'todos': [{'content': 'A', 'status': 'sideways'}]})
        self.assertEqual(planning_tools.plan('chat-a', {'todos': []}), 'Plan cleared.')
        self.assertNotIn('chat-a', planning_tools._PLANS)

    def test_plan_snapshot_and_edit_from_ui(self):
        self.assertEqual(planning_tools.plan_snapshot('chat-p'), [])
        todos = planning_tools.plan_edit('chat-p', 'add', text='  Step  one ')
        self.assertEqual(todos, [{'content': 'Step one', 'status': 'pending'}])
        todos = planning_tools.plan_edit('chat-p', 'add', text='Step two')
        self.assertEqual(len(todos), 2)
        todos = planning_tools.plan_edit('chat-p', 'status', index=0, status='in_progress')
        self.assertEqual(todos[0]['status'], 'in_progress')
        # Setting another step in_progress moves the previous one back to pending.
        todos = planning_tools.plan_edit('chat-p', 'status', index=1, status='in_progress')
        self.assertEqual([t['status'] for t in todos], ['pending', 'in_progress'])
        todos = planning_tools.plan_edit('chat-p', 'edit', index=0, text='Renamed step')
        self.assertEqual(todos[0]['content'], 'Renamed step')
        todos = planning_tools.plan_edit('chat-p', 'status', index=1, status='completed')
        self.assertEqual(todos[1]['status'], 'completed')
        todos = planning_tools.plan_edit('chat-p', 'remove', index=0)
        self.assertEqual(todos, [{'content': 'Step two', 'status': 'completed'}])
        self.assertEqual(planning_tools.plan_snapshot('chat-p'), todos)
        with self.assertRaisesRegex(ValueError, 'Invalid plan step index'):
            planning_tools.plan_edit('chat-p', 'remove', index=5)
        self.assertEqual(planning_tools.plan_edit('chat-p', 'clear'), [])
        self.assertEqual(planning_tools.plan_snapshot('chat-p'), [])

    def test_plan_reminder_reports_progress_and_disappears_when_done(self):
        self.assertEqual(planning_tools.plan_reminder('chat-r'), '')
        planning_tools.plan('chat-r', {'todos': [
            {'content': 'Primero', 'status': 'completed'},
            {'content': 'Segundo ' + 'x' * 100, 'status': 'in_progress'},
            {'content': 'Tercero', 'status': 'pending'}]})
        note = planning_tools.plan_reminder('chat-r')
        self.assertTrue(note.startswith('[Checklist 1/3 completed.'))
        self.assertIn('in_progress: #2 "', note)
        self.assertIn('agent__plan', note)
        self.assertLess(len(note), 500)
        planning_tools.plan('chat-r', {'todos': [{'content': 'A', 'status': 'completed'}]})
        self.assertEqual(planning_tools.plan_reminder('chat-r'), '')
        self.assertEqual(planning_tools.plan_reminder('unknown'), '')

    def test_plan_description_requires_progress_updates(self):
        description = planning_tools.PLAN_TOOL['function']['description']
        self.assertIn('Keep it current while you work', description)
        self.assertIn('do not wait until the end', description)
        self.assertIn('mark finished steps right away',
                      planning_tools.PLAN_TOOL['function']['parameters']['properties']['todos']['description'])

    def test_goal_roundtrip_and_completion(self):
        self.assertIn('No goal', planning_tools.goal('chat-b', {'action': 'get'}))
        with self.assertRaisesRegex(ValueError, 'No goal is set'):
            planning_tools.goal('chat-b', {'action': 'complete'})
        self.assertIn('Goal set (active)', planning_tools.goal('chat-b', {'action': 'set', 'goal': ' Ship  the release '}))
        self.assertEqual(planning_tools._GOALS['chat-b']['text'], 'Ship the release')
        self.assertIn('Goal marked completed', planning_tools.goal('chat-b', {'action': 'complete'}))
        self.assertIn('Goal (completed)', planning_tools.goal('chat-b', {'action': 'get'}))
        self.assertEqual(planning_tools.goal('chat-b', {'action': 'clear'}), 'Goal cleared.')
        self.assertNotIn('chat-b', planning_tools._GOALS)


class ScheduleToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.scheduler = ScheduledTasks(Path(self.tmp.name) / 'tasks.json')
        self.patcher = patch.object(schedule_tool, 'SCHEDULED', self.scheduler)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_create_list_update_toggle_delete(self):
        self.assertEqual(schedule_tool.handle({'action': 'list'}), 'No scheduled tasks.')
        made = schedule_tool.handle({'action': 'create', 'name': 'Check CI', 'prompt': 'Run checks', 'every_minutes': 15})
        self.assertIn('Created scheduled task', made)
        tasks = self.scheduler.snapshot()['tasks']
        self.assertEqual(len(tasks), 1)
        ident = tasks[0]['id']
        self.assertEqual(tasks[0]['every_minutes'], 15)
        self.assertIn('Check CI', schedule_tool.handle({'action': 'list'}))
        schedule_tool.handle({'action': 'update', 'id': ident, 'daily_at': '07:30'})
        task = self.scheduler.snapshot()['tasks'][0]
        self.assertEqual(task['daily_at'], '07:30')
        self.assertIsNone(task['every_minutes'])
        schedule_tool.handle({'action': 'disable', 'id': ident})
        self.assertFalse(self.scheduler.snapshot()['tasks'][0]['enabled'])
        schedule_tool.handle({'action': 'enable', 'id': ident})
        self.assertTrue(self.scheduler.snapshot()['tasks'][0]['enabled'])
        with self.assertRaisesRegex(RuntimeError, 'scheduler is not running'):
            schedule_tool.handle({'action': 'run', 'id': ident})
        self.scheduler.port = 1
        with patch.object(self.scheduler, 'run_now') as run_now:
            started = schedule_tool.handle({'action': 'run', 'id': ident})
            run_now.assert_called_once_with(ident)
        self.assertIn('own conversation', started)
        self.assertIn('runs right after that reply ends', started)
        self.assertIn('Deleted scheduled task', schedule_tool.handle({'action': 'delete', 'id': ident}))
        self.assertEqual(schedule_tool.handle({'action': 'list'}), 'No scheduled tasks.')

    def test_validation_and_missing_ids(self):
        with self.assertRaisesRegex(ValueError, 'either daily_at or every_minutes'):
            schedule_tool.handle({'action': 'create', 'name': 'A', 'prompt': 'B', 'every_minutes': 10, 'daily_at': '10:00'})
        with self.assertRaisesRegex(ValueError, 'No scheduled task'):
            schedule_tool.handle({'action': 'enable', 'id': 'missing'})
        with self.assertRaisesRegex(ValueError, 'Choose an interval'):
            schedule_tool.handle({'action': 'create', 'name': 'A', 'prompt': 'B'})


class SubagentIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.saved_deferred = dict(agent.DIFERIDAS)
        agent.DIFERIDAS.clear()
        self.calls = []
        snapshots = SystemPromptCache(max_entries=32, path=None)
        snapshot_patch = patch.object(agent.prompt_cache, 'SYSTEM_PROMPTS', snapshots)
        snapshot_patch.start()
        self.addCleanup(snapshot_patch.stop)

    def tearDown(self):
        agent.DIFERIDAS.clear()
        agent.DIFERIDAS.update(self.saved_deferred)

    def test_subagent_runs_child_turn_and_returns_report(self):
        def stream(payload, control):
            self.calls.append(payload)
            messages = payload.get('messages') or []
            is_child = any(m.get('role') == 'user' and str(m.get('content', '')).startswith('Subagent task:')
                           for m in messages)
            outer_calls = sum(1 for call in self.calls if not any(
                m.get('role') == 'user' and str(m.get('content', '')).startswith('Subagent task:')
                for m in call.get('messages') or []))
            if is_child:
                yield sse({'content': 'The answer is 42.'}, 'stop')
                yield DONE
            elif outer_calls == 1:
                args = json.dumps({'task': 'Find the answer', 'context': 'Use the current workspace.'})
                yield sse({'tool_calls': [{'index': 0, 'id': 'sub1', 'type': 'function',
                                            'function': {'name': 'agent__subagent', 'arguments': args}}]},
                          'tool_calls')
                yield DONE
            else:
                yield sse({'content': 'Done.'}, 'stop')
                yield DONE

        hub = MagicMock()
        hub.openai_tools.return_value = []
        hub.wait.return_value = None
        hub.routes.return_value = {}
        body = {'model': 'test', 'conversation_id': 'native-subagent-main',
                'agent_profile': 'balanced', 'permission_mode': 'run',
                'functions': {'subagent': True, 'plan': True, 'ask_user': True},
                'messages': [{'role': 'user', 'content': 'Delegate this'}], 'rounds': 5}
        with patch.object(agent, 'HUB', hub), \
             patch.object(agent, 'VRAM_AUTO', False), \
             patch.object(agent.ACCESS, 'snapshot', return_value={'mode': 'full_pc'}), \
             patch('extensions.enabled_configs', return_value={}), \
             patch.object(agent, 'tokenizer_del_modelo', lambda _: None), \
             patch.object(agent, 'engine_context', lambda *a: 32768), \
             patch.object(agent, 'engine_chat_stream', stream):
            events = list(agent._run_chat_stream(body))
        self.assertFalse([event for event in events if event.get('type') == 'error'])
        results = [event for event in events if event.get('type') == 'tool_result' and event.get('name') == 'agent__subagent']
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]['ok'], results[0]['result'])
        self.assertIn('Subagent report:', results[0]['result'])
        self.assertIn('The answer is 42.', results[0]['result'])
        self.assertIn('Done.', events[-1]['content'])
        child_calls = [call for call in self.calls
                       if any(m.get('role') == 'user' and str(m.get('content', '')).startswith('Subagent task:')
                              for m in call.get('messages') or [])]
        self.assertEqual(len(child_calls), 1)
        child = child_calls[0]
        child_names = [item['function']['name'] for item in child.get('tools') or []]
        self.assertNotIn('agent__subagent', child_names)
        self.assertNotIn('agent__ask_user', child_names, 'the child does not invent opt-in for a frontend-only tool')
        self.assertTrue(any('You are a subagent' in str(m.get('content', '')) for m in child.get('messages') or []))
        self.assertTrue(body['functions']['subagent'])
        self.assertFalse([key for key in agent.prompt_cache.SYSTEM_PROMPTS._items if str(key).startswith('sub-')],
                         'ephemeral child turns never enter the persistent prompt-snapshot cache')

    def test_plan_and_goal_dispatch_in_the_loop(self):
        planning_tools.reset_state()

        def stream(payload, control):
            rounds = [m for m in payload.get('messages') or [] if m.get('role') == 'tool']
            if not rounds:
                calls = [
                    {'index': 0, 'id': 'p1', 'type': 'function', 'function': {
                        'name': 'agent__plan', 'arguments': json.dumps({'todos': [
                            {'content': 'Inspect', 'status': 'completed'},
                            {'content': 'Report', 'status': 'in_progress'}]})}},
                    {'index': 1, 'id': 'g1', 'type': 'function', 'function': {
                        'name': 'agent__goal', 'arguments': json.dumps({'action': 'set', 'goal': 'Deliver answer'})}}]
                yield sse({'tool_calls': calls}, 'tool_calls')
            else:
                yield sse({'content': 'Reported.'}, 'stop')
            yield DONE

        hub = MagicMock()
        hub.openai_tools.return_value = []
        hub.wait.return_value = None
        hub.routes.return_value = {}
        body = {'model': 'test', 'conversation_id': 'native-plan-loop',
                'agent_profile': 'balanced', 'permission_mode': 'run',
                'functions': {'plan': True, 'goal': True},
                'messages': [{'role': 'user', 'content': 'Work'}], 'rounds': 4}
        with patch.object(agent, 'HUB', hub), \
             patch.object(agent, 'VRAM_AUTO', False), \
             patch.object(agent.ACCESS, 'snapshot', return_value={'mode': 'full_pc'}), \
             patch('extensions.enabled_configs', return_value={}), \
             patch.object(agent, 'tokenizer_del_modelo', lambda _: None), \
             patch.object(agent, 'engine_context', lambda *a: 32768), \
             patch.object(agent, 'engine_chat_stream', stream):
            events = list(agent._run_chat_stream(body))
        results = {event['name']: event for event in events
                   if event.get('type') == 'tool_result' and event.get('name', '').startswith('agent__')}
        self.assertTrue(results['agent__plan']['ok'], results['agent__plan']['result'])
        self.assertIn('Plan updated', results['agent__plan']['result'])
        self.assertTrue(results['agent__goal']['ok'], results['agent__goal']['result'])
        self.assertIn('Goal set (active)', results['agent__goal']['result'])
        self.assertEqual(planning_tools._GOALS['native-plan-loop']['text'], 'Deliver answer')
        self.assertEqual(events[-1]['content'], 'Reported.')

    def test_child_tool_approval_is_forwarded_and_resumes(self):
        from tool_approvals import APPROVALS
        seen_approvals = []

        def stream(payload, control):
            self.calls.append(payload)
            messages = payload.get('messages') or []
            is_child = any(m.get('role') == 'user' and str(m.get('content', '')).startswith('Subagent task:')
                           for m in messages)
            if is_child:
                has_tool_result = any(m.get('role') == 'tool' for m in messages)
                if not has_tool_result:
                    args = json.dumps({'path': 'note.txt', 'content': 'hello'})
                    yield sse({'tool_calls': [{'index': 0, 'id': 'w1', 'type': 'function',
                                                'function': {'name': 'pc__fs_write', 'arguments': args}}]}, 'tool_calls')
                else:
                    yield sse({'content': 'Wrote it.'}, 'stop')
            else:
                outer_results = sum(1 for call in self.calls
                                    if not any(m.get('role') == 'user' and str(m.get('content', '')).startswith('Subagent task:')
                                               for m in call.get('messages') or []))
                if outer_results == 1:
                    args = json.dumps({'task': 'Write note.txt'})
                    yield sse({'tool_calls': [{'index': 0, 'id': 's1', 'type': 'function',
                                                'function': {'name': 'agent__subagent', 'arguments': args}}]}, 'tool_calls')
                else:
                    yield sse({'content': 'All done.'}, 'stop')
            yield DONE

        hub = MagicMock()
        hub.openai_tools.return_value = [{
            'type': 'function', 'function': {
                'name': 'pc__fs_write', 'description': 'Write a file.',
                'parameters': {'type': 'object', 'properties': {
                    'path': {'type': 'string'}, 'content': {'type': 'string'}}, 'required': ['path', 'content']}}}]
        hub.routes.return_value = {'pc__fs_write': (None, 'write')}
        hub.wait.return_value = None
        hub.call.return_value = {'ok': True, 'text': 'saved'}
        body = {'model': 'test', 'conversation_id': 'native-subagent-approval',
                'agent_profile': 'balanced', 'permission_mode': 'ask',
                'functions': {'files': True, 'subagent': True, 'ask_user': False},
                'messages': [{'role': 'user', 'content': 'Write the note.'}], 'rounds': 5}
        with patch.object(agent, 'HUB', hub), \
             patch.object(agent, 'VRAM_AUTO', False), \
             patch.object(agent.ACCESS, 'snapshot', return_value={'mode': 'full_pc'}), \
             patch('extensions.enabled_configs', return_value={}), \
             patch.object(agent, 'tokenizer_del_modelo', lambda _: None), \
             patch.object(agent, 'engine_context', lambda *a: 32768), \
             patch.object(agent, 'engine_chat_stream', stream):
            events = []
            for event in agent._run_chat_stream(body):
                events.append(event)
                if event.get('type') == 'approval':
                    seen_approvals.append(event['name'])
                    self.assertTrue(event['rememberable'], 'child tool approvals remember against the parent conversation')
                    APPROVALS.resolve(event['id'], True, False)
        self.assertEqual(seen_approvals, ['pc__fs_write'])
        result = next(event for event in events
                      if event.get('type') == 'tool_result' and event.get('name') == 'agent__subagent')
        self.assertTrue(result['ok'], result['result'])
        self.assertIn('Wrote it.', result['result'])
        self.assertIn('1 tool call', result['result'])
        self.assertEqual(hub.call.call_count, 1)
        self.assertEqual(hub.call.call_args[0][1]['_pc_workspace']['id'], 'native-subagent-approval',
                         'child tool dispatch inherits the parent workspace ticket')
        self.assertEqual(events[-1]['content'], 'All done.')


if __name__ == '__main__':
    unittest.main()
