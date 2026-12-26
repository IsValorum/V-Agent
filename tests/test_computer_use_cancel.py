"""Computer Use desktop overlay and cancellation: user-only controls, hidden from captures, non-error result."""
import ctypes
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent'), str(ROOT)]

import agent
from serve.mcp import McpCancelled
from access_policy import AccessPolicy


def sse_tool(calls):
    tool_calls = []
    for index, (name, args, ident) in enumerate(calls):
        tool_calls.append({'index': index, 'id': ident, 'type': 'function',
                           'function': {'name': name, 'arguments': json.dumps(args)}})
    yield ('data: ' + json.dumps({'choices': [{'delta': {'tool_calls': tool_calls}, 'finish_reason': 'tool_calls'}]})).encode()
    yield b'data: [DONE]'


def sse_text(text):
    yield ('data: ' + json.dumps({'choices': [{'delta': {'content': text}, 'finish_reason': 'stop'}]})).encode()
    yield b'data: [DONE]'


def tool_schema(name, properties=None, required=None):
    return {'type': 'function', 'function': {
        'name': name, 'description': name,
        'parameters': {'type': 'object', 'properties': properties or {}, 'required': required or []}}}


class ComputerCancelStateTests(unittest.TestCase):
    def test_control_keeps_normal_stop_and_computer_cancel_separate(self):
        control = agent.GenerationControl()
        self.assertFalse(control.cancel_signal(False).is_set())
        self.assertFalse(control.cancel_signal(True).is_set())
        control.cancel_computer()
        self.assertTrue(control.cancel_signal(True).is_set())
        self.assertFalse(control.cancel_signal(False).is_set(), 'cancelling Computer Use does not stop the reply')
        self.assertFalse(control.cancelled.is_set())
        control.cancel()
        self.assertTrue(control.cancel_signal(True).is_set())
        self.assertTrue(control.cancel_signal(False).is_set())

    def test_cancel_active_computer_use_targets_registered_turn_only(self):
        control = agent.GenerationControl()
        with agent.ACTIVE_CONTROL_LOCK:
            saved = dict(agent.ACTIVE_CONTROL)
            agent.ACTIVE_CONTROL.clear()
        try:
            self.assertEqual(agent.cancel_active_computer_use(), {'ok': True, 'active': False, 'cancelled': False})
            with agent.ACTIVE_CONTROL_LOCK:
                agent.ACTIVE_CONTROL.update(control=control, conversation_id='chat-1')
            self.assertEqual(agent.cancel_active_computer_use(), {'ok': True, 'active': True, 'cancelled': True})
            self.assertTrue(control.computer_cancelled.is_set())
            self.assertFalse(control.cancelled.is_set())
        finally:
            with agent.ACTIVE_CONTROL_LOCK:
                agent.ACTIVE_CONTROL.clear()
                agent.ACTIVE_CONTROL.update(saved)

    def test_overlay_callback_is_the_cancel_route_and_overlay_is_wired(self):
        control = agent.GenerationControl()
        with agent.ACTIVE_CONTROL_LOCK:
            saved = dict(agent.ACTIVE_CONTROL)
            agent.ACTIVE_CONTROL.update(control=control)
        try:
            with patch('computer_overlay.show') as show:
                agent._show_computer_overlay()
            show.assert_called_once()
            self.assertIs(show.call_args.args[0], agent._cancel_from_overlay)
            agent._cancel_from_overlay()
            self.assertTrue(control.computer_cancelled.is_set())
        finally:
            with agent.ACTIVE_CONTROL_LOCK:
                agent.ACTIVE_CONTROL.clear()
                agent.ACTIVE_CONTROL.update(saved)

    def test_capture_hide_fallback_only_when_not_protected(self):
        import computer_overlay
        with patch.object(computer_overlay, 'visible', return_value=True), \
             patch.object(computer_overlay, 'capture_protected', return_value=True), \
             patch.object(computer_overlay, 'hide') as hide:
            self.assertFalse(agent._hide_computer_overlay_for_capture())
            hide.assert_not_called()
        with patch.object(computer_overlay, 'visible', return_value=True), \
             patch.object(computer_overlay, 'capture_protected', return_value=False), \
             patch.object(computer_overlay, 'hide') as hide:
            self.assertTrue(agent._hide_computer_overlay_for_capture())
            hide.assert_called_once()
        with patch.object(computer_overlay, 'visible', return_value=False), \
             patch.object(computer_overlay, 'hide') as hide:
            self.assertFalse(agent._hide_computer_overlay_for_capture())
            hide.assert_not_called()

    def test_overlay_layout_helpers_cover_all_monitors_and_click_filtering(self):
        import computer_overlay as co
        monitors = [
            {'rect': (-1920, 0, 0, 1080), 'work': (-1920, 0, 0, 1040), 'primary': False},
            {'rect': (0, 0, 1920, 1080), 'work': (0, 0, 1920, 1040), 'primary': True},
        ]
        vx, vy, vx2, vy2 = co._virtual_bounds(monitors)
        self.assertEqual((vx, vy, vx2, vy2), (-1920, 0, 1920, 1080))
        strips = co._border_strips([m['rect'] for m in monitors], vx, vy, thickness=4)
        self.assertEqual(len(strips), 8, 'four border strips per monitor')
        # Every monitor edge is covered by blue strips, including the monitor left of the primary.
        left, top, right, bottom = strips[0]
        self.assertEqual((left, top, right, top + 4), (0, 0, 1920, 4))
        left2, top2, right2, bottom2 = strips[4]
        self.assertEqual((left2, top2, right2, top2 + 4), (1920, 0, 3840, 4))
        buttons = co._button_rects(monitors)
        self.assertEqual(len(buttons), 2, 'one cancel button per monitor')
        for (bx1, by1, bx2, by2), monitor in zip(buttons, monitors):
            wl, wt, wr, wb = monitor['work']
            self.assertTrue(wl <= bx1 < bx2 <= wr and wt <= by1 < by2 <= wb)
        self.assertEqual(co._hit_button(buttons, buttons[0][0] + 3, buttons[0][1] + 3), 0)
        self.assertEqual(co._hit_button(buttons, buttons[1][0] + 3, buttons[1][1] + 3), 1)
        self.assertIsNone(co._hit_button(buttons, buttons[0][0] - 4, buttons[0][1]))
        self.assertFalse(co._is_injected(0))
        for flags in (co.LLMHF_INJECTED, co.LLMHF_LOWER_IL_INJECTED, co.LLMHF_INJECTED | co.LLMHF_LOWER_IL_INJECTED):
            self.assertTrue(co._is_injected(flags), 'injected agent input is recognised for flags=%r' % flags)
        self.assertFalse(co.visible())
        self.assertFalse(co.capture_protected())

    def test_button_label_uses_interface_locales(self):
        import computer_overlay as co
        locales = json.loads((ROOT / 'agent' / 'ui' / 'locales.json').read_text(encoding='utf-8'))
        entry = locales.get('Cancelar Computer use') or {}
        self.assertEqual(len(entry), 13, 'overlay button is translated in all 13 interface languages')
        for language in ('es', 'en', 'pt', 'fr', 'de', 'ja', 'zh', 'ko', 'hi', 'id', 'vi', 'th', 'tr', 'ar'):
            label = co._label_for_language(language)
            self.assertTrue(label and label == entry.get(language, co.LABELS.get(language)), (language, label))
        self.assertEqual(co._label_for_language('es'), 'Cancelar Computer use')
        self.assertEqual(co._label_for_language('en'), 'Cancel computer use')
        self.assertEqual(co._label_for_language('de'), 'Computersteuerung abbrechen')

    def test_overlay_and_cancel_controls_are_not_in_model_facing_prompts(self):
        import mcp_prompt
        import computer_mcp
        serialized = json.dumps({'descriptions': mcp_prompt.DESCRIPTIONS,
                                 'parameters': mcp_prompt.PARAMETER_DESCRIPTIONS}, ensure_ascii=False)
        for hidden in ('Cancelar Computer use', 'No se pudo cancelar Computer use', 'WDA_EXCLUDEFROMCAPTURE',
                       'SetWindowDisplayAffinity', 'WH_MOUSE_LL', 'computerUseCancel', 'computer_overlay'):
            self.assertNotIn(hidden, serialized)
        self.assertFalse(hasattr(computer_mcp, 'cancel_computer_use'))
        overlay_src = (ROOT / 'agent' / 'computer_overlay.py').read_text(encoding='utf-8')
        self.assertIn('WDA_EXCLUDEFROMCAPTURE', overlay_src)
        self.assertIn('WS_EX_TRANSPARENT', overlay_src)
        self.assertIn('WH_MOUSE_LL', overlay_src)
        self.assertIn("'computer_overlay'", (ROOT / 'scripts' / 'core.spec').read_text(encoding='utf-8'))


    def test_ocr_lines_are_returned_in_reading_order(self):
        import computer_mcp
        result = {'text': 'raw', 'lines': [
            ('right bottom', 500, 300, 600, 320),
            ('left top', 10, 10, 90, 26),
            ('left bottom', 10, 300, 90, 316),
            ('right top', 400, 20, 500, 36),
        ]}
        self.assertEqual(computer_mcp._located_text(result, 100, 50).split('\n'), [
            'left top [150,68] box=[110,60,190,76]', 'right top [550,78] box=[500,70,600,86]',
            'left bottom [150,358] box=[110,350,190,366]', 'right bottom [650,360] box=[600,350,700,370]'],
            'OCR lines are read top to bottom, left to right and carry the whole clickable box')

    def test_overlay_button_width_fits_the_measured_translated_label(self):
        import computer_overlay as co
        self.assertGreaterEqual(co._button_width(245), 245 + 2 * co.BUTTON_TEXT_PAD,
                                'a long translated label must not be clipped by the old fixed width')
        self.assertEqual(co._button_width(10), co.BUTTON_W, 'short labels keep the minimum width')
        source = (ROOT / 'agent' / 'computer_overlay.py').read_text(encoding='utf-8')
        self.assertIn('_button_rects(monitors, width=button_width)', source)
        self.assertIn('_button_width(measured)', source)

    def test_ocr_worker_is_prewarmed_when_the_server_starts(self):
        import computer_mcp
        source = (ROOT / 'agent' / 'computer_mcp.py').read_text(encoding='utf-8')
        backend = (ROOT / 'backend.py').read_text(encoding='utf-8')
        self.assertIn('def _warm_ocr_worker', source)
        self.assertIn('def run_server', source)
        self.assertIn('computer_mcp.run_server()', backend,
                      'the real MCP entry point (backend.py --role computer) must start the prewarm')
        with patch.object(computer_mcp, '_start_ocr_worker') as start:
            computer_mcp._warm_ocr_worker()
        start.assert_called_once()
        class ImmediateThread:
            def __init__(self, target=None, daemon=None, name=None): self.target = target
            def start(self): self.target()
        with patch.object(computer_mcp.threading, 'Thread', ImmediateThread), \
             patch.object(computer_mcp, '_warm_ocr_worker') as warm, \
             patch.object(computer_mcp.mcp, 'run') as run:
            computer_mcp.run_server()
        warm.assert_called_once()
        run.assert_called_once()

    def test_tool_rule_teaches_start_search_and_explorer_precision(self):
        rule = agent.tool_rule([tool_schema('computer__screen_capture')], True)
        self.assertIn('After typing in Start or a search box', rule)
        self.assertIn('double-click the file name line in the main list', rule)
        saved = dict(agent.DIFERIDAS)
        agent.DIFERIDAS.clear()
        agent.DIFERIDAS['computer__screen_capture'] = tool_schema('computer__screen_capture')['function']
        try:
            deferred = agent.tool_rule([tool_schema('tools__search'), tool_schema('tools__call'),
                                        tool_schema('computer__screen_capture')], True)
        finally:
            agent.DIFERIDAS.clear()
            agent.DIFERIDAS.update(saved)
        self.assertIn('After typing in Start or a search box', deferred,
                      'the on-demand prompt keeps the same Computer Use guidance')

    def test_agent_cursor_is_forgotten_when_the_session_ends(self):
        import computer_overlay as co
        with patch.object(co, 'hide') as hide, patch.object(co, 'reset_cursor') as reset:
            agent._hide_computer_overlay()
        hide.assert_called_once_with()
        reset.assert_called_once_with()


class ComputerUseLoopTests(unittest.TestCase):
    def _run(self, control, rounds, tools, hub, conversation='c-computer', overlay_events=None, capture_hidden=False,
             messages=None):
        state = {'n': 0}
        payloads = []

        def stream(payload, ctl):
            payloads.append(payload)
            state['n'] += 1
            return rounds[min(state['n'] - 1, len(rounds) - 1)]()

        showed = []
        hidden_for_capture = []

        show_times = []
        hide_times = []

        def fake_show():
            showed.append(True)
            show_times.append(True)
            if overlay_events is not None:
                overlay_events.append('show')

        def fake_hide_overlay():
            hide_times.append(True)
            if overlay_events is not None:
                overlay_events.append('hide_overlay')

        def fake_hide_for_capture():
            hidden_for_capture.append(True)
            if overlay_events is not None:
                overlay_events.append('hide_for_capture')
            return capture_hidden

        with tempfile.TemporaryDirectory(prefix='vagent-computer-test-') as tmp:
            policy = AccessPolicy(Path(tmp))
            with patch.object(agent, 'VRAM_AUTO', False), \
                 patch.object(agent, 'tokenizer_del_modelo', lambda _: None), \
                 patch.object(agent, 'tools_for', lambda *a: tools), \
                 patch.object(agent, 'engine_context', lambda *a: 8192), \
                 patch.object(agent, 'engine_chat_stream', stream), \
                 patch.object(agent, 'HUB', hub), \
                 patch.object(agent.PROJECTS, 'workspace', lambda *a: policy), \
                 patch.object(agent, '_show_computer_overlay', side_effect=fake_show), \
                 patch.object(agent, '_hide_computer_overlay', side_effect=fake_hide_overlay), \
                 patch.object(agent, '_hide_computer_overlay_for_capture', side_effect=fake_hide_for_capture):
                events = list(agent._run_chat_stream({
                    'model': 'test', 'conversation_id': conversation, 'agent_profile': 'advanced',
                    'permission_mode': 'run',
                    'messages': messages if messages is not None else [{'role': 'user', 'content': 'Control the PC'}],
                }, control))
        return events, payloads, showed, hidden_for_capture

    def test_screen_capture_shows_overlay_without_hiding_when_protected(self):
        hub_calls = []

        class Hub:
            def routes(self):
                return {'computer__screen_capture': ('computer', 'screen_capture')}

            def call(self, name, args, cancel=None):
                hub_calls.append(name)
                return {'ok': True, 'text': 'captured screen'}

        control = agent.GenerationControl()
        tools = [tool_schema('computer__screen_capture')]
        order = []
        events, _, showed, hidden = self._run(
            control,
            [lambda: sse_tool([('computer__screen_capture', {}, 'cap-1')]), lambda: sse_text('Listo.')],
            tools, Hub(), 'c-overlay', overlay_events=order, capture_hidden=False)
        self.assertEqual(hub_calls, ['computer__screen_capture'])
        self.assertEqual(len(showed), 1, 'the overlay is shown before the computer tool runs')
        self.assertEqual(len(hidden), 1, 'protection was checked before capture')
        self.assertNotIn('error', next(e for e in events if e.get('type') == 'tool_result')['result'])
        self.assertFalse(any(e.get('type') == 'computer_overlay' for e in events), 'no UI overlay protocol events are emitted')

    def test_screen_capture_restores_overlay_if_capture_exclusion_unavailable(self):
        class Hub:
            def routes(self):
                return {'computer__screen_capture': ('computer', 'screen_capture')}

            def call(self, name, args, cancel=None):
                return {'ok': True, 'text': 'captured screen'}

        control = agent.GenerationControl()
        tools = [tool_schema('computer__screen_capture')]
        order = []
        events, _, showed, hidden = self._run(
            control,
            [lambda: sse_tool([('computer__screen_capture', {}, 'cap-1')]), lambda: sse_text('Listo.')],
            tools, Hub(), 'c-overlay-fallback', overlay_events=order, capture_hidden=True)
        self.assertEqual(order, ['show', 'hide_for_capture', 'show'], 'fallback hides around capture then restores')
        self.assertEqual(len(hidden), 1)

    def test_screen_capture_png_is_opt_in_and_reaches_the_model_as_a_user_image(self):
        from PIL import Image
        with tempfile.TemporaryDirectory(prefix='vagent-vision-test-') as tmp:
            shot = Path(tmp) / 'shot.png'
            Image.new('RGB', (8, 8), 'white').save(shot)
            result = json.dumps({'ok': True, 'path': str(shot), 'ocr': 'hello'})

            class Hub:
                def routes(self):
                    return {'computer__screen_capture': ('computer', 'screen_capture')}

                def call(self, name, args, cancel=None):
                    return {'ok': True, 'text': result}

            tools = [tool_schema('computer__screen_capture', {'include_image': {'type': 'boolean'}})]
            rounds = [lambda: sse_tool([('computer__screen_capture', {'include_image': True}, 'cap-vision')]), lambda: sse_text('Listo.')]
            with patch.object(agent, 'vision_ready', return_value=True):
                events, payloads, _, _ = self._run(agent.GenerationControl(), rounds, tools, Hub(), 'c-vision')
            messages = payloads[1]['messages']
            tool_message = next(m for m in messages if m.get('role') == 'tool')
            self.assertIsInstance(tool_message['content'], str, 'the tool message itself stays text')
            self.assertIn('Image attached as an image part', tool_message['content'])
            image_message = next(m for m in messages if m.get('role') == 'user' and isinstance(m.get('content'), list))
            content = image_message['content']
            self.assertIsInstance(content, list)
            self.assertEqual([part['type'] for part in content], ['text', 'image_url'])
            self.assertIn('Image(s) returned by the tool call above', content[0]['text'])
            self.assertTrue(content[1]['image_url']['url'].startswith('data:image/png;base64,'))
            tool_result = next(e for e in events if e.get('type') == 'tool_result')
            self.assertIsInstance(tool_result['model_result'], str, 'the transcript shown to the UI stays plain text')

            # OCR-only is the default: even with vision available, no image is sent unless requested.
            ocr_rounds = [lambda: sse_tool([('computer__screen_capture', {}, 'cap-ocr')]), lambda: sse_text('Listo.')]
            with patch.object(agent, 'vision_ready', return_value=True) as vision:
                _, payloads, _, _ = self._run(agent.GenerationControl(), ocr_rounds, tools, Hub(), 'c-ocr-only')
            self.assertFalse(vision.called)
            self.assertFalse(any(m.get('role') == 'user' and isinstance(m.get('content'), list)
                                 for m in payloads[1]['messages']))

            with patch.object(agent, 'vision_ready', return_value=False):
                _, payloads, _, _ = self._run(agent.GenerationControl(), rounds, tools, Hub(), 'c-vision-off')
            tool_message = next(m for m in payloads[1]['messages'] if m.get('role') == 'tool')
            self.assertIsInstance(tool_message['content'], str, 'without vision the OCR text result is unchanged')
            self.assertIn('vision is not enabled', tool_message['content'])

    def test_opt_in_image_rounds_extend_the_exact_cached_prefix(self):
        from PIL import Image
        conversation = 'c-vision-prefix-cache'
        self.addCleanup(agent.invalidate_prompt_cache, conversation)
        agent.invalidate_prompt_cache(conversation)
        with tempfile.TemporaryDirectory(prefix='vagent-vision-cache-') as tmp:
            shot = Path(tmp) / 'shot.png'
            Image.new('RGB', (8, 8), 'white').save(shot)
            result = json.dumps({'ok': True, 'path': str(shot), 'ocr': 'hello'})

            class Hub:
                def routes(self):
                    return {'computer__screen_capture': ('computer', 'screen_capture')}

                def call(self, name, args, cancel=None):
                    return {'ok': True, 'text': result}

            tools = [tool_schema('computer__screen_capture', {'include_image': {'type': 'boolean'}})]
            rounds = [
                lambda: sse_tool([('computer__screen_capture', {'include_image': True}, 'cache-cap-1')]),
                lambda: sse_tool([('computer__screen_capture', {}, 'cache-cap-2')]),
                lambda: sse_text('Listo.'),
            ]
            with patch.object(agent, 'vision_ready', return_value=True):
                events, payloads, _, _ = self._run(
                    agent.GenerationControl(), rounds, tools, Hub(), conversation)
            self.assertEqual(len(payloads), 3)
            for earlier, later in zip(payloads, payloads[1:]):
                self.assertEqual(later['messages'][:len(earlier['messages'])], earlier['messages'],
                                 'each round only appends to the previous request, never rewrites its prefix')
                self.assertEqual(later['tools'], earlier['tools'], 'tool schemas stay byte-identical across rounds')
            added_after_text_only = payloads[2]['messages'][len(payloads[1]['messages']):]
            self.assertFalse(any(m.get('role') == 'user' and isinstance(m.get('content'), list)
                                 for m in added_after_text_only),
                             'a round without include_image gets no synthetic user message')

            done = next(e for e in events if e.get('type') == 'done')
            next_messages = ([{'role': 'user', 'content': 'Control the PC'}] + done['turn']
                             + [{'role': 'assistant', 'content': done['final']['content']},
                                {'role': 'user', 'content': 'next'}])
            with patch.object(agent, 'vision_ready', return_value=True):
                _, next_payloads, _, _ = self._run(
                    agent.GenerationControl(), [lambda: sse_text('Seguimos.')], tools, Hub(), conversation,
                    messages=next_messages)
            before, after = payloads[-1]['messages'], next_payloads[0]['messages']
            self.assertEqual(after[:len(before)], before,
                             'the next user turn reuses the whole previous request as its prefix')
            self.assertEqual(after[0], before[0], 'the frozen system prompt is not rebuilt')

    def test_repeating_browser_tab_close_is_allowed_after_the_state_changes(self):
        class Hub:
            def __init__(self):
                self.calls = 0

            def routes(self):
                return {'pc__browser': ('pc', 'browser')}

            def call(self, name, args, cancel=None):
                self.calls += 1
                return {'ok': True, 'text': json.dumps({'closed': True, 'tab_count': 5 - self.calls})}

        hub = Hub()
        tools = [tool_schema('pc__browser', {
            'action': {'type': 'string'}, 'tab_action': {'type': 'string'}, 'tab_index': {'type': 'integer'}})]
        args = {'action': 'tabs', 'tab_action': 'close', 'tab_index': 0}
        rounds = [lambda: sse_tool([('pc__browser', args, 'close-1')]),
                  lambda: sse_tool([('pc__browser', args, 'close-2')]),
                  lambda: sse_text('Listo.')]
        events, _, _, _ = self._run(agent.GenerationControl(), rounds, tools, hub, 'c-browser-close-repeat')
        self.assertEqual(hub.calls, 2, 'closing tab 0 again must close the next tab, not be blocked as a duplicate')
        results = [event for event in events if event.get('type') == 'tool_result']
        self.assertEqual([event.get('ok') for event in results], [True, True])

    def test_repeated_tool_calls_are_not_blocked(self):
        class Hub:
            def __init__(self):
                self.calls = 0

            def routes(self):
                return {'pc__fs_write': ('pc', 'fs_write')}

            def call(self, name, args, cancel=None):
                self.calls += 1
                return {'ok': True, 'text': 'saved'}

        hub = Hub()
        tools = [tool_schema('pc__fs_write', {'path': {'type': 'string'}, 'content': {'type': 'string'}},
                             ['path', 'content'])]
        write = {'path': 'repeat.txt', 'content': 'same content'}
        rounds = [lambda: sse_tool([('pc__fs_write', write, f'write-{index}')]) for index in range(3)]
        rounds.append(lambda: sse_text('Respuesta final.'))
        events, _, _, _ = self._run(agent.GenerationControl(), rounds, tools, hub, 'c-blocked-not-cut')
        self.assertEqual(hub.calls, 3, 'every exact repeat reaches the tool: there is no duplicate-call guard')
        results = [event for event in events if event.get('type') == 'tool_result']
        self.assertEqual([event.get('status') for event in results], ['completed', 'completed', 'completed'])
        self.assertTrue(all(event.get('ok') for event in results))

    def test_blocked_tool_calls_do_not_cut_the_reply(self):
        class Hub:
            def routes(self):
                return {'pc__fs_write': ('pc', 'fs_write')}

            def call(self, name, args, cancel=None):
                raise AssertionError('invalid arguments must not reach the tool')

        tools = [tool_schema('pc__fs_write', {'path': {'type': 'string'}, 'content': {'type': 'string'}},
                             ['path', 'content'])]
        rounds = [lambda index=index: sse_tool([('pc__fs_write', {'path': f'missing-{index}.txt'}, f'bad-{index}')])
                  for index in range(5)]
        rounds.append(lambda: sse_text('Respuesta final.'))
        events, _, _, _ = self._run(agent.GenerationControl(), rounds, tools, Hub(), 'c-blocked-not-cut')
        done = next(event for event in events if event.get('type') == 'done')
        self.assertIn('Respuesta final.', done.get('content', ''))
        self.assertNotIn('Se cortó la respuesta', done.get('content', ''))
        blocked = [event for event in events if event.get('type') == 'tool_result' and event.get('ok') is False]
        self.assertEqual(len(blocked), 5)

    def test_repeated_tool_search_is_not_blocked(self):
        calls = []

        def search(query, limit, group):
            calls.append((query, limit, group))
            return {'tools': [], 'query': query}

        tools = [tool_schema('tools__search', {'query': {'type': 'string'}}, ['query'])]
        args = {'query': 'web search'}
        rounds = [lambda: sse_tool([('tools__search', args, 'search-1')]),
                  lambda: sse_tool([('tools__search', args, 'search-2')]),
                  lambda: sse_text('Listo.')]

        class Hub:
            def routes(self):
                return {}

            def call(self, name, args, cancel=None):
                raise AssertionError('tools__search is handled by the deferred search bridge')

        saved = dict(agent.DIFERIDAS)
        agent.DIFERIDAS.clear()
        agent.DIFERIDAS['computer__window'] = tool_schema('computer__window')['function']
        try:
            with patch.object(agent, 'deferred_search', side_effect=search):
                events, _, _, _ = self._run(agent.GenerationControl(), rounds, tools, Hub(), 'c-search-repeat')
        finally:
            agent.DIFERIDAS.clear()
            agent.DIFERIDAS.update(saved)
        self.assertEqual(calls, [('web search', None, None), ('web search', None, None)])
        results = [event for event in events if event.get('type') == 'tool_result']
        self.assertTrue(all(event.get('ok') for event in results))

    def test_large_browser_result_saves_txt_and_its_path_reaches_the_model(self):
        class Hub:
            def routes(self):
                return {'pc__browser': ('pc', 'browser')}

            def call(self, name, args, cancel=None):
                return {'ok': True, 'text': 'contenido de la página. ' * 3000}

        tools = [tool_schema('pc__browser', {'action': {'type': 'string'}}),
                 tool_schema('pc__fs_read', {'path': {'type': 'string'}})]
        rounds = [lambda: sse_tool([('pc__browser', {'action': 'text'}, 'big-browser')]),
                  lambda: sse_text('Listo.')]
        events, payloads, _, _ = self._run(agent.GenerationControl(), rounds, tools, Hub(), 'c-browser-output')
        result = next(event for event in events if event.get('type') == 'tool_result')
        self.assertTrue(result['truncated'])
        self.assertIn('Full output saved at outputs/', result['model_result'])
        self.assertIn('read it with fs_read', result['model_result'])
        tool_message = next(message for message in payloads[1]['messages'] if message.get('role') == 'tool')
        self.assertIn('Full output saved at outputs/', tool_message['content'],
                      'the saved-output path reaches the next model request, not only the UI trace')

    def test_failed_large_fs_write_sends_recovery_note_to_the_model(self):
        class Hub:
            def routes(self):
                return {'pc__fs_write': ('pc', 'fs_write')}

            def call(self, name, args, cancel=None):
                return {'ok': False, 'text': 'error: path not found'}

        tools = [tool_schema('pc__fs_write', {'path': {'type': 'string'}, 'content': {'type': 'string'}},
                             ['path', 'content'])]
        rounds = [lambda: sse_tool([('pc__fs_write', {'path': 'bad/file.txt', 'content': 'x' * 600}, 'fail-write')]),
                  lambda: sse_text('Lo intento de nuevo.')]
        _, payloads, _, _ = self._run(agent.GenerationControl(), rounds, tools, Hub(), 'c-write-recovery')
        tool_message = next(message for message in payloads[1]['messages'] if message.get('role') == 'tool')
        self.assertIn('[Recovery: the file was NOT saved.', tool_message['content'],
                      'the recovery hint must reach the model in tool_content, not be appended only to dead model_text')

    def test_release_tool_is_offered_only_for_computer_control_and_ends_overlay(self):
        with patch.object(agent.ACCESS, 'snapshot', return_value={'mode': 'full_pc'}):
            native = {tool['function']['name'] for tool in agent.native_tools_for({'computer': True}, 'advanced', True)}
            self.assertIn('computer__release', native)
            self.assertNotIn('computer__release', {tool['function']['name'] for tool in agent.native_tools_for({'computer': True}, 'balanced', True)})
            self.assertNotIn('computer__release', {tool['function']['name'] for tool in agent.native_tools_for({'computer': True}, 'advanced', False)})
            self.assertNotIn('computer__release', {tool['function']['name'] for tool in agent.native_tools_for({'computer': False}, 'advanced', True)})

        calls = []

        class Hub:
            def routes(self):
                return {'computer__mouse': ('computer', 'mouse')}

            def call(self, name, args, cancel=None):
                calls.append(name)
                return {'ok': True, 'text': 'clicked'}

        control = agent.GenerationControl()
        tools = [
            tool_schema('computer__mouse', {'action': {'type': 'string'}, 'x': {'type': 'integer'}, 'y': {'type': 'integer'}, 'button': {'type': 'string'}, 'clicks': {'type': 'integer'}, 'amount': {'type': 'integer'}}, []),
            agent.COMPUTER_RELEASE_TOOL,
        ]
        order = []
        rounds = [
            lambda: sse_tool([('computer__mouse', {'action': 'click', 'x': 10, 'y': 20}, 'm1')]),
            lambda: sse_tool([('computer__release', {}, 'r1')]),
            lambda: sse_text('Terminado.'),
        ]
        events, _, showed, _ = self._run(control, rounds, tools, Hub(), 'c-release', overlay_events=order)
        self.assertEqual(calls, ['computer__mouse'], 'release is handled by the core without the MCP subprocess')
        self.assertEqual(order, ['show', 'hide_overlay'], 'release hides the overlay after the action')
        self.assertEqual(len(showed), 1)
        release_result = next(e for e in events if e.get('type') == 'tool_result' and e.get('name') == 'computer__release')
        self.assertTrue(release_result['ok'])
        self.assertEqual(release_result['status'], 'completed')
        self.assertIn('Computer Use session ended', release_result['result'])
        self.assertNotIn('error', release_result['result'].lower())

        # A later computer call starts the overlay again, like the browser reacquiring control.
        order.clear()
        rounds2 = [
            lambda: sse_tool([('computer__mouse', {'action': 'click', 'x': 1, 'y': 2}, 'm2')]),
            lambda: sse_tool([('computer__release', {}, 'r2')]),
            lambda: sse_text('Fin.'),
        ]
        self._run(agent.GenerationControl(), rounds2, tools, Hub(), 'c-release-2', overlay_events=order)
        self.assertEqual(order, ['show', 'hide_overlay'])

    def test_deferred_computer_tool_through_tools_call_also_activates_overlay(self):
        calls = []

        class Hub:
            def routes(self):
                return {'computer__mouse': ('computer', 'mouse')}

            def call(self, name, args, cancel=None):
                calls.append((name, args))
                return {'ok': True, 'text': 'moved'}

        saved = dict(agent.DIFERIDAS)
        agent.DIFERIDAS.clear()
        agent.DIFERIDAS['computer__mouse'] = tool_schema(
            'computer__mouse', {'action': {'type': 'string'}, 'x': {'type': 'integer'},
                                'y': {'type': 'integer'}})['function']
        try:
            tools = [tool_schema('tools__call', {'name': {'type': 'string'}, 'arguments': {'type': 'object'}},
                                 ['name', 'arguments'])]
            rounds = [
                lambda: sse_tool([('tools__call', {'name': 'computer__mouse',
                                                   'arguments': {'action': 'move', 'x': 5, 'y': 6}}, 'd1')]),
                lambda: sse_text('Movido.'),
            ]
            events, _, showed, _ = self._run(agent.GenerationControl(), rounds, tools, Hub(), 'c-deferred')
        finally:
            agent.DIFERIDAS.clear()
            agent.DIFERIDAS.update(saved)
        self.assertEqual(calls, [('computer__mouse', {'action': 'move', 'x': 5, 'y': 6})])
        self.assertEqual(len(showed), 1, 'Computer Use activated through the deferred bridge still shows the overlay')
        result = next(e for e in events if e.get('type') == 'tool_result')
        self.assertTrue(result['ok'])

    def test_release_after_user_cancel_still_releases_instead_of_cancel_error(self):
        result_calls = []

        class Hub:
            def routes(self):
                return {'computer__mouse': ('computer', 'mouse')}

            def call(self, name, args, cancel=None):
                result_calls.append(name)
                control.cancel_computer()
                raise McpCancelled('stopped')

        control = agent.GenerationControl()
        tools = [
            tool_schema('computer__mouse', {'action': {'type': 'string'}, 'x': {'type': 'integer'}, 'y': {'type': 'integer'}, 'button': {'type': 'string'}, 'clicks': {'type': 'integer'}, 'amount': {'type': 'integer'}}, []),
            agent.COMPUTER_RELEASE_TOOL,
        ]
        rounds = [
            lambda: sse_tool([('computer__mouse', {'action': 'click', 'x': 1, 'y': 2}, 'm1')]),
            lambda: sse_tool([('computer__release', {}, 'r1')]),
            lambda: sse_text('Hecho.'),
        ]
        order = []
        events, _, _, _ = self._run(control, rounds, tools, Hub(), 'c-cancel-release', overlay_events=order)
        release = next(e for e in events if e.get('type') == 'tool_result' and e.get('name') == 'computer__release')
        self.assertIn('Computer Use session ended', release['result'])
        self.assertIn('hide_overlay', order)

    def test_cancelled_computer_call_returns_non_error_and_blocks_retries(self):
        calls = []

        class Hub:
            def routes(self):
                return {
                    'computer__mouse': ('computer', 'mouse'),
                    'computer__window': ('computer', 'window'),
                    'computer__keyboard': ('computer', 'keyboard'),
                }

            def call(self, name, args, cancel=None):
                calls.append({'name': name, 'before': cancel.is_set() if cancel else None})
                if cancel is None or cancel.is_set():
                    raise AssertionError('computer call started without a fresh combined cancel signal')
                with agent.ACTIVE_CONTROL_LOCK:
                    agent.ACTIVE_CONTROL.update(control=control, conversation_id='c-cancel')
                try:
                    agent._cancel_from_overlay()
                    calls[-1].update(after=cancel.is_set())
                    if not cancel.is_set():
                        raise AssertionError('overlay cancel did not reach the active computer tool')
                    raise McpCancelled('stopped')
                finally:
                    with agent.ACTIVE_CONTROL_LOCK:
                        agent.ACTIVE_CONTROL.clear()

        control = agent.GenerationControl()
        tools = [
            tool_schema('computer__mouse', {'action': {'type': 'string'}, 'x': {'type': 'integer'}, 'y': {'type': 'integer'}, 'button': {'type': 'string'}, 'clicks': {'type': 'integer'}, 'amount': {'type': 'integer'}}, []),
            tool_schema('computer__window', {'action': {'type': 'string'}, 'title_contains': {'type': 'string'}, 'limit': {'type': 'integer'}}, []),
            tool_schema('computer__keyboard', {'action': {'type': 'string'}, 'text': {'type': 'string'}, 'keys': {'type': 'string'}}, []),
        ]
        rounds = [
            lambda: sse_tool([
                ('computer__mouse', {'action': 'click', 'x': 10, 'y': 20}, 'm1'),
                ('computer__window', {'action': 'list'}, 'w1'),
            ]),
            lambda: sse_tool([('computer__keyboard', {'action': 'type', 'text': 'x'}, 'k1')]),
            lambda: sse_text('Entendido: Computer Use cancelado por el usuario.'),
        ]
        events, payloads, showed, _ = self._run(control, rounds, tools, Hub(), 'c-cancel')
        self.assertEqual([call['name'] for call in calls], ['computer__mouse'], 'no retry or later computer tool may execute after cancellation')
        self.assertEqual(calls[0]['before'], False)
        self.assertEqual(calls[0]['after'], True)
        self.assertEqual(len(showed), 1, 'skipped computer calls after cancellation do not show the overlay again')
        results = [e for e in events if e.get('type') == 'tool_result']
        self.assertEqual(len(results), 3)
        for result in results:
            self.assertTrue(result['ok'], result)
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(result['result'], agent.COMPUTER_CANCELLED_TEXT)
            self.assertFalse(result['result'].lower().startswith('error'))
        self.assertTrue(any(agent.COMPUTER_CANCELLED_TEXT in str(message.get('content')) for message in payloads[-1]['messages'] if message.get('role') == 'tool'))
        done = next(e for e in events if e.get('type') == 'done')
        self.assertIn('cancelado', done['content'])
        self.assertFalse(any(e.get('type') == 'error' for e in events))

    def test_cancel_during_screen_capture_returns_non_error(self):
        class Hub:
            def routes(self):
                return {'computer__screen_capture': ('computer', 'screen_capture')}

            def call(self, name, args, cancel=None):
                control.cancel_computer()
                raise McpCancelled('stopped')

        control = agent.GenerationControl()
        tools = [tool_schema('computer__screen_capture')]
        rounds = [lambda: sse_tool([('computer__screen_capture', {}, 'cap-cancel')]), lambda: sse_text('Cancelado.')]
        events, _, showed, _ = self._run(control, rounds, tools, Hub(), 'c-cancel-capture')
        self.assertEqual(len(showed), 1)
        result = next(e for e in events if e.get('type') == 'tool_result')
        self.assertTrue(result['ok'])
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['result'], agent.COMPUTER_CANCELLED_TEXT)

    def test_cancel_during_successful_call_discards_normal_result(self):
        calls = []

        class Hub:
            def routes(self):
                return {'computer__mouse': ('computer', 'mouse')}

            def call(self, name, args, cancel=None):
                calls.append(name)
                control.cancel_computer()
                return {'ok': True, 'text': 'clicked at 10,20'}

        control = agent.GenerationControl()
        tools = [tool_schema('computer__mouse', {'action': {'type': 'string'}, 'x': {'type': 'integer'}, 'y': {'type': 'integer'}, 'button': {'type': 'string'}, 'clicks': {'type': 'integer'}, 'amount': {'type': 'integer'}}, [])]
        events, _, _, _ = self._run(control, [lambda: sse_tool([('computer__mouse', {'action': 'click', 'x': 10, 'y': 20}, 'm1')]), lambda: sse_text('Hecho.')], tools, Hub(), 'c-cancel-success')
        results = [e for e in events if e.get('type') == 'tool_result']
        self.assertEqual(calls, ['computer__mouse'])
        self.assertEqual(results[0]['result'], agent.COMPUTER_CANCELLED_TEXT)
        self.assertTrue(results[0]['ok'])
        self.assertEqual(results[0]['status'], 'completed')

    def test_run_chat_stream_hides_overlay_when_the_turn_ends(self):
        class Draft:
            records = {}
            def __init__(self, *args): pass
            def observe(self, *args): pass
            def flush(self): pass

        def fake_stream(body, control):
            yield {'type': 'done', 'content': 'ok'}

        with patch.object(agent, 'DraftStore', Draft), \
             patch.object(agent, '_run_chat_stream', fake_stream), \
             patch.object(agent, '_hide_computer_overlay') as hide, \
             patch.object(agent, 'VRAM_AUTO', False):
            events = list(agent.run_chat_stream({'conversation_id': ''}))
        self.assertEqual(events[-1]['content'], 'ok')
        hide.assert_called_once_with()


@unittest.skipUnless(sys.platform == 'win32' and os.environ.get('V_AGENT_LIVE_OVERLAY') == '1',
                     'set V_AGENT_LIVE_OVERLAY=1 to create real desktop overlay windows')
class LiveOverlayTests(unittest.TestCase):
    def test_desktop_overlay_is_protected_click_through_and_physical_click_cancels(self):
        import computer_overlay as co
        fired = threading.Event()
        co._dpi_aware()
        try:
            self.assertTrue(co.show(fired.set, 'Cancelar Computer use'))
            self.assertTrue(co.visible())
            self.assertTrue(co.capture_protected())
            info = co.layout()
            self.assertTrue(info['hook'], 'low-level mouse hook is installed')
            self.assertEqual(len(info['buttons']), len(co._monitors()))
            overlay = co._OVERLAY
            self.assertEqual(len(overlay.windows), 1 + len(info['buttons']))
            user32 = ctypes.windll.user32
            from ctypes import wintypes
            user32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            user32.IsWindowVisible.argtypes = [wintypes.HWND]
            for window in overlay.windows:
                hwnd = co._top_hwnd(window)
                value = wintypes.DWORD(0)
                self.assertTrue(user32.GetWindowDisplayAffinity(hwnd, ctypes.byref(value)))
                self.assertEqual(value.value, co.WDA_EXCLUDEFROMCAPTURE)
                self.assertTrue(user32.IsWindowVisible(hwnd))
            # Injected (agent) clicks pass through and never touch the cancel state.
            left, top, right, bottom = info['buttons'][0]
            injected = co._MSLLHOOKSTRUCT()
            injected.pt.x, injected.pt.y = left + 5, top + 5
            injected.flags = co.LLMHF_INJECTED
            address = ctypes.addressof(injected)
            overlay._hook_proc(0, co.WM_LBUTTONDOWN, address)
            overlay._hook_proc(0, co.WM_LBUTTONUP, address)
            self.assertFalse(fired.wait(0.15), 'injected clicks never trigger cancel')
            # A physical (non-injected) click on the button is swallowed and triggers cancel + hide.
            physical = co._MSLLHOOKSTRUCT()
            physical.pt.x, physical.pt.y = left + 5, top + 5
            physical.flags = 0
            address = ctypes.addressof(physical)
            self.assertEqual(overlay._hook_proc(0, co.WM_LBUTTONDOWN, address), 1)
            self.assertEqual(overlay._hook_proc(0, co.WM_LBUTTONUP, address), 1)
            self.assertTrue(fired.wait(2.0), 'physical click invokes the cancel callback')
            deadline = time.monotonic() + 2.0
            while co.visible() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertFalse(co.visible())
            self.assertEqual(co.layout()['buttons'], [])
        finally:
            co.hide()


if __name__ == '__main__':
    unittest.main()
