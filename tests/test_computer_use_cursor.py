"""Computer Use has its own visible pointer; the user's cursor is given back after click or wheel."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent'), str(ROOT)]

import computer_mcp


class AgentCursorTests(unittest.TestCase):
    def setUp(self):
        self._saved_pointer = computer_mcp._AGENT_POINTER

    def tearDown(self):
        computer_mcp._AGENT_POINTER = self._saved_pointer

    def test_mouse_move_moves_the_agent_pointer_not_the_system_cursor(self):
        with patch.object(computer_mcp.user32, 'SetCursorPos') as set_pos:
            result = json.loads(computer_mcp.mouse_move(321, 123))
        self.assertEqual(result, {'ok': True, 'x': 321, 'y': 123})
        self.assertEqual(computer_mcp._AGENT_POINTER, (321, 123))
        set_pos.assert_not_called()

    def test_mouse_click_temporarily_places_the_pointer_and_gives_it_back(self):
        moves, clicks = [], []
        positions = iter([(11, 22), (500, 400)])
        with patch.object(computer_mcp, '_cursor_position', side_effect=lambda: next(positions)), \
             patch.object(computer_mcp.user32, 'SetCursorPos', side_effect=lambda x, y: moves.append((x, y)) or True), \
             patch.object(computer_mcp, '_mouse', side_effect=lambda flags, **kw: clicks.append(flags)), \
             patch.object(computer_mcp.time, 'sleep'):
            result = json.loads(computer_mcp.mouse_click(500, 400, clicks=2))
        self.assertTrue(result['ok'])
        self.assertEqual(computer_mcp._AGENT_POINTER, (500, 400))
        self.assertEqual(moves, [(500, 400), (11, 22)], 'the user pointer is restored after the click')
        self.assertEqual(clicks, [0x0002, 0x0004, 0x0002, 0x0004])

    def test_mouse_scroll_uses_the_agent_pointer_then_restores_the_user_pointer(self):
        computer_mcp._AGENT_POINTER = (300, 400)
        moves, wheel = [], []
        positions = iter([(9, 9), (300, 400)])
        with patch.object(computer_mcp, '_cursor_position', side_effect=lambda: next(positions)), \
             patch.object(computer_mcp.user32, 'SetCursorPos', side_effect=lambda x, y: moves.append((x, y)) or True), \
             patch.object(computer_mcp, '_mouse', side_effect=lambda flags, **kw: wheel.append((flags, kw.get('data')))):
            result = json.loads(computer_mcp.mouse_scroll(120))
        self.assertEqual(result, {'ok': True, 'amount': 120})
        self.assertEqual(moves, [(300, 400), (9, 9)])
        self.assertEqual(wheel, [(0x0800, 120)])

    def test_a_pointer_the_user_moved_during_the_click_is_not_pulled_back(self):
        moves = []
        positions = iter([(11, 22), (777, 777)])
        with patch.object(computer_mcp, '_cursor_position', side_effect=lambda: next(positions)), \
             patch.object(computer_mcp.user32, 'SetCursorPos', side_effect=lambda x, y: moves.append((x, y)) or True), \
             patch.object(computer_mcp, '_mouse'), patch.object(computer_mcp.time, 'sleep'):
            computer_mcp.mouse_click(500, 400)
        self.assertEqual(moves, [(500, 400)], 'only the agent placement happened; the user cursor stays where the user put it')

    def test_core_places_the_agent_cursor_for_mouse_calls_only(self):
        import agent
        with patch('computer_overlay.move_cursor') as move:
            agent._show_computer_cursor('computer__mouse', {'action': 'click', 'x': 50, 'y': 60})
            agent._show_computer_cursor('computer__mouse', {'action': 'move', 'x': 70, 'y': 80})
            agent._show_computer_cursor('computer__mouse_click', {'x': 90, 'y': 100})
            agent._show_computer_cursor('computer__screen_capture', {})
            agent._show_computer_cursor('computer__keyboard', {'action': 'type', 'text': 'hola'})
            agent._show_computer_cursor('computer__mouse', {'action': 'scroll', 'amount': 120})
        self.assertEqual([call.args for call in move.call_args_list], [(50, 60), (70, 80), (90, 100)])

    def test_mouse_click_waits_before_restoring_cursor_and_does_not_remember_failed_move(self):
        events = []
        positions = iter([(11, 22), (500, 400)])
        with patch.object(computer_mcp, '_cursor_position', side_effect=lambda: next(positions)), \
             patch.object(computer_mcp.user32, 'SetCursorPos', side_effect=lambda x, y: events.append(('move', x, y)) or True), \
             patch.object(computer_mcp, '_mouse', side_effect=lambda flags, **kw: events.append(('mouse', flags))), \
             patch.object(computer_mcp.time, 'sleep', side_effect=lambda s: events.append(('sleep', s))):
            computer_mcp.mouse_click(500, 400)
        self.assertEqual(events, [
            ('move', 500, 400),
            ('mouse', 0x0002), ('mouse', 0x0004),
            ('sleep', computer_mcp._CURSOR_SETTLE_SECONDS),
            ('move', 11, 22),
        ], 'SendInput must settle before the user cursor is restored')

        computer_mcp._AGENT_POINTER = (10, 20)
        with patch.object(computer_mcp, '_cursor_position', return_value=(11, 22)), \
             patch.object(computer_mcp.user32, 'SetCursorPos', return_value=False):
            with self.assertRaises(OSError):
                computer_mcp.mouse_click(999, 888)
        self.assertEqual(computer_mcp._AGENT_POINTER, (10, 20), 'a failed SetCursorPos must not overwrite _AGENT_POINTER')

    def test_mouse_scroll_waits_before_restoring_cursor(self):
        computer_mcp._AGENT_POINTER = (300, 400)
        events = []
        positions = iter([(9, 9), (300, 400)])
        with patch.object(computer_mcp, '_cursor_position', side_effect=lambda: next(positions)), \
             patch.object(computer_mcp.user32, 'SetCursorPos', side_effect=lambda x, y: events.append(('move', x, y)) or True), \
             patch.object(computer_mcp, '_mouse', side_effect=lambda flags, **kw: events.append(('wheel', kw.get('data')))), \
             patch.object(computer_mcp.time, 'sleep', side_effect=lambda s: events.append(('sleep', s))):
            computer_mcp.mouse_scroll(-120)
        self.assertEqual(events, [
            ('move', 300, 400),
            ('wheel', -120),
            ('sleep', computer_mcp._CURSOR_SETTLE_SECONDS),
            ('move', 9, 9),
        ])

    def test_pointer_clears_when_switching_conversations(self):
        saved_ws = computer_mcp._AGENT_POINTER_WORKSPACE
        try:
            computer_mcp._AGENT_POINTER_WORKSPACE = None
            computer_mcp._sync_pointer_workspace('chat-a')
            computer_mcp._AGENT_POINTER = (42, 84)
            computer_mcp._sync_pointer_workspace('chat-a')
            self.assertEqual(computer_mcp._AGENT_POINTER, (42, 84))
            computer_mcp._sync_pointer_workspace('chat-b')
            self.assertIsNone(computer_mcp._AGENT_POINTER)
        finally:
            computer_mcp._AGENT_POINTER_WORKSPACE = saved_ws

    def test_overlay_reset_cursor_clears_under_lock(self):
        import computer_overlay as co
        overlay = co._Overlay()
        overlay.cursor_pos = (100, 200)
        overlay.visible = False
        overlay.reset_cursor()
        self.assertIsNone(overlay.cursor_pos)


if __name__ == '__main__':
    unittest.main()
