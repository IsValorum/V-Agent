"""Mid-chat tool switches must keep BOTH the frozen system prompt AND the wire `tools` block
byte-identical (prefix-stable tool switching: native direct tools + soft-disable + dormant bridge)."""
import atexit
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'agent')]
if 'STRATA_AGENT_DATA' not in os.environ:
    os.environ['STRATA_AGENT_DATA'] = tempfile.mkdtemp(prefix='va-tool-cache-test-')
    atexit.register(shutil.rmtree, os.environ['STRATA_AGENT_DATA'], True)

import agent  # noqa: E402
from prompt_cache import SystemPromptCache  # noqa: E402
from remote_protocols import claude_payload, openai_payload  # noqa: E402

DONE = b'data: [DONE]'


def sse(delta, finish=None):
    choice = {'delta': delta}
    if finish:
        choice['finish_reason'] = finish
    return ('data: ' + json.dumps({'choices': [choice]})).encode()


def function(name, properties=None, required=None):
    return {'type': 'function', 'function': {
        'name': name, 'description': name,
        'parameters': {'type': 'object', 'properties': properties or {}, 'required': required or []}}}


class ToolCacheStabilityTests(unittest.TestCase):
    def setUp(self):
        self.saved_deferred = dict(agent.DIFERIDAS)
        agent.DIFERIDAS.clear()
        self.snapshots = SystemPromptCache(max_entries=16, path=None)
        self.snapshot_patch = patch.object(agent.prompt_cache, 'SYSTEM_PROMPTS', self.snapshots)
        self.snapshot_patch.start()
        self.addCleanup(self.snapshot_patch.stop)

    def tearDown(self):
        agent.DIFERIDAS.clear()
        agent.DIFERIDAS.update(self.saved_deferred)

    def run_turns(self, defer_setting, toggles, *, agent_profile='balanced',
                  hub_tools=None, scripted_calls=None, chat_id='tool-cache-chat'):
        calls = []
        deferred_snapshots = []
        all_events = []
        scripted_calls = list(scripted_calls or [])

        hub = MagicMock()
        hub.openai_tools.return_value = hub_tools if hub_tools is not None else [
            function('pc__fs_read', {'path': {'type': 'string'}}, ['path']),
            function('pc__browser', {'action': {'type': 'string'}, 'url': {'type': 'string'}}, ['action']),
            function('search__web_search', {'query': {'type': 'string'}}, ['query']),
        ]
        hub.wait.return_value = None
        hub.routes.return_value = {
            'pc__fs_read': ('pc', 'fs_read'),
            'pc__browser': ('pc', 'browser'),
            'search__web_search': ('search', 'web_search'),
        }
        hub.call.side_effect = lambda name, args, **kw: {'ok': True, 'text': f'executed:{name}:{json.dumps(args, sort_keys=True)}'}

        for turn_idx, functions in enumerate(toggles):
            turn_script = scripted_calls[turn_idx] if turn_idx < len(scripted_calls) else None
            round_counter = {'n': 0}

            def stream(payload, control):
                calls.append(json.loads(json.dumps(payload)))
                rnd = round_counter['n']
                round_counter['n'] += 1
                if turn_script and rnd == 0:
                    tc_list = []
                    for i, (tname, targs) in enumerate(turn_script):
                        tc_list.append({
                            'index': i, 'id': f'call_{turn_idx}_{i}', 'type': 'function',
                            'function': {'name': tname, 'arguments': json.dumps(targs)},
                        })
                    yield sse({'tool_calls': tc_list}, 'tool_calls')
                    yield DONE
                else:
                    yield sse({'content': 'ok'}, 'stop')
                    yield DONE

            body = {'model': 'test', 'conversation_id': chat_id,
                    'agent_profile': agent_profile, 'permission_mode': 'run',
                    'functions': functions, 'ask_user': True,
                    'messages': [{'role': 'user', 'content': f'turn {turn_idx}'}], 'rounds': 3}
            with patch.object(agent, 'HUB', hub), \
                 patch.object(agent, 'VRAM_AUTO', False), \
                 patch.object(agent, 'ACCESS', MagicMock(snapshot=lambda: {'mode': 'sandbox'})), \
                 patch('extensions.enabled_configs', return_value={}), \
                 patch.object(agent, 'tokenizer_del_modelo', lambda _: None), \
                 patch.object(agent, 'engine_context', lambda *a: 32768), \
                 patch.object(agent, 'engine_chat_stream', stream), \
                 patch.object(agent, '_tool_defer_enabled', lambda: defer_setting):
                events = list(agent._run_chat_stream(body))
            self.assertFalse([event for event in events if event.get('type') == 'error'])
            all_events.append(events)
            deferred_snapshots.append(dict(agent.DIFERIDAS))
        return calls, deferred_snapshots, all_events, hub

    def test_on_demand_toggle_keeps_system_prompt_and_tool_block_identical(self):
        calls, deferred_snapshots, _, _ = self.run_turns(True, [
            {'files': True, 'browser': False, 'search': False, 'visit': False},
            {'files': True, 'browser': True, 'search': False, 'visit': False},
            {'files': True, 'browser': False, 'search': False, 'visit': False},
        ])
        first, second, third = calls
        self.assertEqual(first.get('tools'), second.get('tools'),
                         'on-demand mode keeps the request tool block stable')
        self.assertEqual(first['messages'][0]['content'], second['messages'][0]['content'],
                         'the frozen system prompt survives the tool toggle')
        self.assertEqual(second.get('tools'), third.get('tools'))
        self.assertIn(agent.TOOL_CHANGE_PREFIX, second['messages'][-1]['content'])
        self.assertIn('pc__browser', second['messages'][-1]['content'])
        self.assertIn('pc__browser', deferred_snapshots[1])
        self.assertNotIn('pc__browser', deferred_snapshots[2])
        self.assertIn('Tools no longer available (blocked if called): pc__browser', third['messages'][-1]['content'])
        openai_first = openai_payload(first, 'https://api.openai.com/v1')
        openai_second = openai_payload(second, 'https://api.openai.com/v1')
        self.assertEqual(openai_first.get('tools'), openai_second.get('tools'))
        self.assertEqual(openai_first['messages'][0], openai_second['messages'][0])
        claude_first = claude_payload(first, '2026-10-21', None, prompt_cache=True)
        claude_second = claude_payload(second, '2026-10-21', None, prompt_cache=True)
        self.assertEqual(claude_first.get('tools'), claude_second.get('tools'))
        self.assertEqual(claude_first.get('system'), claude_second.get('system'))

    def test_direct_mode_keeps_tools_and_system_frozen_across_add_disable_reenable_and_all_off(self):
        # Turn 0: files ON (direct)
        # Turn 1: files ON + browser ON (browser routed via dormant bridge)
        # Turn 2: files OFF (soft-disabled, hard-blocked) + browser ON
        # Turn 3: files ON again (restored as direct) + browser OFF (removed from bridge)
        # Turn 4: all OFF (prefix still frozen, all execution blocked)
        calls, deferred_snapshots, all_events, _ = self.run_turns(
            False,
            [
                {'files': True, 'browser': False, 'search': False, 'visit': False, 'ask_user': False},
                {'files': True, 'browser': True, 'search': False, 'visit': False, 'ask_user': False},
                {'files': False, 'browser': True, 'search': False, 'visit': False, 'ask_user': False},
                {'files': True, 'browser': False, 'search': False, 'visit': False, 'ask_user': False},
                {'files': False, 'browser': False, 'search': False, 'visit': False, 'ask_user': False},
            ],
            scripted_calls=[
                [('pc__fs_read', {'path': 'a.txt'})],
                [('tools__call', {'name': 'pc__browser', 'arguments': {'action': 'open', 'url': 'https://example.com'}})],
                [('pc__fs_read', {'path': 'a.txt'}),
                 ('tools__call', {'name': 'pc__fs_read', 'arguments': {'path': 'a.txt'}})],
                [('pc__fs_read', {'path': 'b.txt'}),
                 ('tools__call', {'name': 'pc__browser', 'arguments': {'action': 'open'}})],
                [('pc__fs_read', {'path': 'c.txt'}),
                 ('tools__search', {'query': 'file'})],
            ],
        )
        # Every turn has 2 rounds (tool call + final text), so pick round-0 payload of each turn.
        turn_payloads = [calls[i * 2] for i in range(5)]
        base_tools = turn_payloads[0].get('tools')
        base_system = turn_payloads[0]['messages'][0]['content']
        base_names = [t['function']['name'] for t in base_tools]
        self.assertIn('pc__fs_read', base_names)
        self.assertIn('tools__search', base_names)
        self.assertIn('tools__call', base_names)
        # Turn 1 Direct-mode system prompt must NOT switch into on-demand manifest mode.
        self.assertNotIn('On-demand (*=required', base_system)

        for idx, payload in enumerate(turn_payloads):
            self.assertEqual(payload.get('tools'), base_tools,
                             f'turn {idx}: wire tools must remain byte-identical to preserve prefix cache')
            self.assertEqual(payload['messages'][0]['content'], base_system,
                             f'turn {idx}: frozen system prompt must remain byte-identical')
            self.assertEqual(openai_payload(payload, 'https://api.openai.com/v1').get('tools'),
                             openai_payload(turn_payloads[0], 'https://api.openai.com/v1').get('tools'))
            self.assertEqual(claude_payload(payload, '2026-10-21', None, prompt_cache=True).get('tools'),
                             claude_payload(turn_payloads[0], '2026-10-21', None, prompt_cache=True).get('tools'))
            self.assertEqual(claude_payload(payload, '2026-10-21', None, prompt_cache=True).get('system'),
                             claude_payload(turn_payloads[0], '2026-10-21', None, prompt_cache=True).get('system'))

        # Turn 0: pc__fs_read ran directly.
        t0_results = [e for e in all_events[0] if e.get('type') == 'tool_result']
        self.assertTrue(t0_results[0]['ok'])
        self.assertIn('executed:pc__fs_read', t0_results[0]['result'])

        # Turn 1: pc__browser was added via bridge, announced with signature, and executed via tools__call.
        self.assertIn('pc__browser', deferred_snapshots[1])
        self.assertIn('Tools now available via tools__call', turn_payloads[1]['messages'][-1]['content'])
        self.assertIn('pc__browser(action*,...)', turn_payloads[1]['messages'][-1]['content'])
        t1_results = [e for e in all_events[1] if e.get('type') == 'tool_result']
        self.assertTrue(t1_results[0]['ok'])
        self.assertIn('executed:pc__browser', t1_results[0]['result'])

        # Turn 2: pc__fs_read was soft-disabled; BOTH direct call and tools__call are hard-blocked.
        self.assertIn('Tools no longer available (blocked if called): pc__fs_read', turn_payloads[2]['messages'][-1]['content'])
        t2_results = [e for e in all_events[2] if e.get('type') == 'tool_result']
        self.assertEqual(len(t2_results), 2)
        for res in t2_results:
            self.assertFalse(res['ok'])
            self.assertEqual(res['status'], 'blocked')
            self.assertIn('disabled by the user', res['result'])

        # Turn 3: pc__fs_read re-enabled directly; pc__browser disabled and blocked.
        self.assertNotIn('pc__browser', deferred_snapshots[3])
        self.assertIn('Tools now available: pc__fs_read.', turn_payloads[3]['messages'][-1]['content'])
        t3_results = [e for e in all_events[3] if e.get('type') == 'tool_result']
        self.assertTrue(t3_results[0]['ok'])
        self.assertIn('executed:pc__fs_read', t3_results[0]['result'])
        self.assertFalse(t3_results[1]['ok'])
        self.assertEqual(t3_results[1]['status'], 'blocked')

        # Turn 4: ALL tools disabled — wire tools still frozen, EVERY call (direct & bridge) blocked.
        self.assertIn('No tools are available now.', turn_payloads[4]['messages'][-1]['content'])
        t4_results = [e for e in all_events[4] if e.get('type') == 'tool_result']
        self.assertEqual(len(t4_results), 2)
        for res in t4_results:
            self.assertFalse(res['ok'])
            self.assertEqual(res['status'], 'blocked')

    def test_pure_chat_mode_never_injects_bridge_tools(self):
        calls, _, _, _ = self.run_turns(
            False,
            [{'files': False, 'browser': False, 'search': False, 'visit': False, 'ask_user': False}],
            agent_profile='text',
            chat_id='pure-chat-no-bridges',
        )
        self.assertIsNone(calls[0].get('tools'))

    def test_tool_change_note_reports_added_removed_bridged_and_guidance(self):
        bridged = {'pc__browser': function('pc__browser', {'action': {'type': 'string'}, 'url': {'type': 'string'}}, ['action'])['function']}
        note = agent.tool_change_note(['pc__fs_read'], ['pc__browser'], rule='NEW RULE', deferred=False, bridged_tools=bridged)
        self.assertIn('pc__browser(action*,...)', note)
        self.assertIn('tools__call', note)
        self.assertIn('pc__fs_read', note)
        self.assertIn('NEW RULE', note)
        self.assertIsNone(agent.tool_change_note(['a'], ['a']))


if __name__ == '__main__':
    unittest.main()
