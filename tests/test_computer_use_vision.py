"""Per-conversation screenshots, their real PNG image part and the OCR retry for large light text."""
import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent'), str(ROOT)]

import agent
import computer_mcp


class ScreenshotFolderTests(unittest.TestCase):
    def test_screenshot_folder_is_named_like_the_conversation_sandbox(self):
        folder = computer_mcp._screenshot_folder('c932dd87-0e76-4153-b885-60645e5e9b01')
        self.assertEqual(folder.name, 'c932dd87-0e76-4153-b885-60645e5e9b01')
        self.assertEqual(folder.parent.name, 'screenshots')
        with self.assertRaises(ValueError):
            computer_mcp._screenshot_folder('../otra')

    def test_screenshot_saves_inside_the_conversation_folder_and_cleans_only_that_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            other = Path(tmp) / 'screenshots' / 'otra-conversacion'
            other.mkdir(parents=True)
            kept = other / 'screen-20260101-000000-000-aaaa.png'
            kept.write_bytes(b'old')
            with patch.object(computer_mcp, 'DATA_ROOT', Path(tmp)), \
                 patch.object(computer_mcp.ImageGrab, 'grab', return_value=Image.new('RGB', (12, 12), 'white')), \
                 patch.object(computer_mcp, '_ocr_result_robust', return_value={'text': '', 'lines': []}), \
                 patch.object(computer_mcp, '_screen_origin', return_value=(0, 0)), \
                 patch.object(computer_mcp, '_active_window', return_value={'hwnd': 0, 'pid': 0, 'title': '', 'rect': [0, 0, 12, 12]}):
                result = computer_mcp._screenshot('mi-chat')
            saved = Path(result['path'])
            self.assertEqual(saved.parent, Path(tmp) / 'screenshots' / 'mi-chat')
            self.assertTrue(saved.is_file())
            self.assertEqual(result['workspace'], 'mi-chat')
            self.assertTrue(kept.is_file(), 'another conversation keeps its own screenshots')

    def test_screenshot_passes_the_active_window_rectangle_to_the_ocr_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(computer_mcp, 'DATA_ROOT', Path(tmp)), \
                 patch.object(computer_mcp.ImageGrab, 'grab', return_value=Image.new('RGB', (12, 12), 'white')), \
                 patch.object(computer_mcp, '_ocr_result_robust', return_value={'text': '', 'lines': []}) as ocr, \
                 patch.object(computer_mcp, '_screen_origin', return_value=(0, 0)), \
                 patch.object(computer_mcp, '_active_window', return_value={'hwnd': 7, 'pid': 1, 'title': 'Calc', 'rect': [2, 3, 100, 90]}):
                computer_mcp._screenshot('chat-x')
            self.assertEqual(ocr.call_args.args[1], [2, 3, 100, 90])

    def test_screenshot_converts_the_window_rectangle_to_screenshot_pixels(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(computer_mcp, 'DATA_ROOT', Path(tmp)), \
                 patch.object(computer_mcp.ImageGrab, 'grab', return_value=Image.new('RGB', (12, 12), 'white')), \
                 patch.object(computer_mcp, '_ocr_result_robust', return_value={'text': '', 'lines': []}) as ocr, \
                 patch.object(computer_mcp, '_screen_origin', return_value=(-1920, -100)), \
                 patch.object(computer_mcp, '_active_window', return_value={'hwnd': 7, 'pid': 1, 'title': 'Calc', 'rect': [-1700, 0, -1200, 700]}):
                computer_mcp._screenshot('chat-x')
            self.assertEqual(ocr.call_args.args[1], [220, 100, 720, 800],
                             'a monitor left/above the primary gives the screenshot a negative origin')

    def test_screen_capture_schema_hides_the_workspace_argument_from_the_model(self):
        tools = {tool.name: tool for tool in computer_mcp.mcp._tool_manager.list_tools()}
        schema = tools['screen_capture'].parameters
        self.assertIn('pc_workspace', schema['properties'])
        for name in ('screen_capture', 'ocr_image'):
            self.assertIn('include_image', tools[name].parameters['properties'])
            self.assertNotIn('include_image', tools[name].parameters.get('required', []),
                             'OCR-only is the default; seeing the image is the model choice')
        from mcp_prompt import compact_tools
        prompt_tool = {'type': 'function', 'function': {'name': 'computer__screen_capture',
                                                        'description': 'capture', 'parameters': schema}}
        compacted = compact_tools([prompt_tool])[0]['function']['parameters']
        self.assertNotIn('pc_workspace', compacted['properties'])
        self.assertIn('include_image', compacted['properties'])
        self.assertIn('OCR only', compacted['properties']['include_image'].get('description', ''))


class ScreenshotImagePartTests(unittest.TestCase):
    def test_png_bytes_are_attached_as_a_data_url_image_part(self):
        with tempfile.TemporaryDirectory() as tmp:
            shot = Path(tmp) / 'screen.png'
            Image.new('RGB', (9, 7), 'navy').save(shot)
            raw = shot.read_bytes()
            content = agent.screenshot_tool_content(json.dumps({'ok': True, 'path': str(shot)}), 'OCR text')
        self.assertIsInstance(content, list)
        self.assertEqual(content[0]['type'], 'text')
        self.assertTrue(content[0]['text'].startswith('OCR text'))
        self.assertIn('Image attached as an image part', content[0]['text'])
        self.assertEqual(content[1]['type'], 'image_url')
        prefix = 'data:image/png;base64,'
        self.assertTrue(content[1]['image_url']['url'].startswith(prefix))
        self.assertEqual(base64.b64decode(content[1]['image_url']['url'][len(prefix):]), raw)

    def test_bad_or_missing_results_stay_plain_text(self):
        self.assertIsNone(agent.screenshot_tool_content('not json', 'text'))
        self.assertIsNone(agent.screenshot_tool_content(json.dumps({'ok': True, 'path': 'C:/no/existe.png'}), 'text'))
        self.assertIsNone(agent.screenshot_tool_content(json.dumps({'ok': False, 'path': 'x.png'}), 'text'))

    def test_jpeg_and_bmp_use_their_own_mime_type_in_the_image_part(self):
        with tempfile.TemporaryDirectory() as tmp:
            for ext, mime in (('.jpg', 'image/jpeg'), ('.bmp', 'image/png')):
                shot = Path(tmp) / ('shot' + ext)
                Image.new('RGB', (8, 8), 'white').save(shot)
                content = agent.screenshot_tool_content(json.dumps({'ok': True, 'path': str(shot)}), 'OCR text')
                self.assertIsNotNone(content, ext)
                self.assertTrue(content[1]['image_url']['url'].startswith('data:' + mime + ';base64,'))
                if ext == '.bmp':
                    from remote_protocols import claude_content
                    block = claude_content(content)[1]
                    self.assertEqual(block['source']['type'], 'base64')
                    self.assertEqual(block['source']['media_type'], 'image/png',
                                     'Anthropic does not accept image/bmp; BMP is converted to PNG')

    def test_vision_ready_reads_the_vision_status(self):
        with patch.object(agent, 'http_json', return_value={'vision': {'enabled': True}}) as call:
            self.assertTrue(agent.vision_ready())
        self.assertIn('/api/vision/status', call.call_args.args[0])
        with patch.object(agent, 'http_json', return_value={'vision': {'enabled': False}}):
            self.assertFalse(agent.vision_ready())
        with patch.object(agent, 'http_json', side_effect=OSError('offline')):
            self.assertFalse(agent.vision_ready())

    def test_strata_frontend_keeps_the_image_part_of_a_tool_result(self):
        from serve.frontend import openai_to_messages
        request = {'messages': [
            {'role': 'user', 'content': 'look'},
            {'role': 'assistant', 'content': '', 'tool_calls': [
                {'id': 'c1', 'type': 'function', 'function': {'name': 'computer__screen_capture', 'arguments': '{}'}}]},
            {'role': 'tool', 'tool_call_id': 'c1', 'content': [
                {'type': 'text', 'text': 'ocr'},
                {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,AAAA'}}]},
        ]}
        messages, _, _ = openai_to_messages(request)
        self.assertEqual(messages[-1]['role'], 'tool')
        self.assertIsInstance(messages[-1]['content'], list)
        self.assertEqual(messages[-1]['content'][1]['type'], 'image')


class UniversalImageDeliveryTests(unittest.TestCase):
    def _messages(self):
        return [
            {'role': 'user', 'content': 'look'},
            {'role': 'assistant', 'content': '', 'tool_calls': [
                {'id': 'c1', 'type': 'function', 'function': {'name': 'computer__screen_capture', 'arguments': '{}'}}]},
            {'role': 'tool', 'tool_call_id': 'c1', 'content': [
                {'type': 'text', 'text': 'ocr'},
                {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,AAAA'}}]},
            {'role': 'assistant', 'content': 'next'},
        ]

    def test_tool_images_move_to_a_user_message_after_the_tool_run(self):
        from remote_protocols import split_tool_images
        original = self._messages()
        out = split_tool_images(original)
        self.assertEqual([m['role'] for m in out], ['user', 'assistant', 'tool', 'user', 'assistant'])
        self.assertEqual(out[2]['content'], 'ocr', 'the tool message keeps its text for the tool protocol')
        self.assertEqual([p['type'] for p in out[3]['content']], ['text', 'image_url'])
        self.assertIn('not as a new user instruction', out[3]['content'][0]['text'])
        self.assertIsInstance(original[2]['content'], list, 'the stored history is not mutated')

    def test_split_is_byte_identical_without_tool_images(self):
        from remote_protocols import split_tool_images
        messages = [
            {'role': 'user', 'content': 'hi'},
            {'role': 'assistant', 'content': '', 'tool_calls': [
                {'id': 'c', 'type': 'function', 'function': {'name': 'f', 'arguments': '{}'}}]},
            {'role': 'tool', 'tool_call_id': 'c', 'content': 'text only'},
            {'role': 'assistant', 'content': 'done'},
        ]
        out = split_tool_images(messages)
        self.assertEqual(json.dumps(out, ensure_ascii=False), json.dumps(messages, ensure_ascii=False))
        self.assertTrue(all(left is right for left, right in zip(out, messages)),
                        'the common text-only path does not copy or rewrite messages')

    def test_multiple_tool_images_are_grouped_after_all_tool_results(self):
        from remote_protocols import split_tool_images
        image = {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,AAAA'}}
        messages = [
            {'role': 'tool', 'tool_call_id': 'a', 'content': [{'type': 'text', 'text': 'first'}, image]},
            {'role': 'tool', 'tool_call_id': 'b', 'content': 'second text only'},
            {'role': 'tool', 'tool_call_id': 'c', 'content': [{'type': 'text', 'text': 'third'}, image]},
            {'role': 'assistant', 'content': 'next'},
        ]
        out = split_tool_images(messages)
        self.assertEqual([m['role'] for m in out], ['tool', 'tool', 'tool', 'user', 'assistant'])
        self.assertEqual(len(out[3]['content']), 3, 'one text label plus both images')
        self.assertEqual(sum(part.get('type') == 'image_url' for part in out[3]['content']), 2)

    def test_same_split_message_works_for_strata_llama_maya_and_both_api_protocols(self):
        from remote_protocols import split_tool_images, claude_payload, openai_payload
        from serve.frontend import openai_to_messages
        split = split_tool_images(self._messages())
        # Strata's frontend and llama.cpp/Maya accept the same user content parts as user attachments.
        frontend, _, _ = openai_to_messages({'messages': split})
        self.assertTrue(any(isinstance(m.get('content'), list)
                            and any(isinstance(p, dict) and p.get('type') == 'image' for p in m['content'])
                            for m in frontend))
        # OpenAI-compatible APIs take the image in that user message.
        wire = openai_payload({'model': 'test', 'messages': split}, 'https://compatible.example/v1')
        self.assertTrue(any(isinstance(m.get('content'), list)
                            and any(p.get('type') == 'image_url' for p in m['content']) for m in wire['messages']))
        # Anthropic accepts the image block after the tool_result blocks of the same user turn.
        claude = claude_payload({'model': 'claude-test', 'max_tokens': 100, 'messages': split}, '2023-06-01', 4096)
        with_image = [m for m in claude['messages'] if any(part['type'] == 'image' for part in m['content'])]
        self.assertEqual([part['type'] for part in with_image[-1]['content']], ['tool_result', 'text', 'image'])

    def test_api_payloads_keep_the_previous_round_as_their_cache_prefix(self):
        from remote_protocols import split_tool_images, claude_payload, openai_payload
        first = split_tool_images(self._messages()[:3])
        second = split_tool_images(first + [
            {'role': 'assistant', 'content': '', 'tool_calls': [
                {'id': 'c2', 'type': 'function', 'function': {'name': 'pc__fs_read', 'arguments': '{}'}}]},
            {'role': 'tool', 'tool_call_id': 'c2', 'content': 'file text'},
        ])
        openai_first = openai_payload({'model': 'test', 'messages': first}, 'https://compatible.example/v1')['messages']
        openai_second = openai_payload({'model': 'test', 'messages': second}, 'https://compatible.example/v1')['messages']
        self.assertEqual(openai_second[:len(openai_first)], openai_first)

        def without_markers(value):
            if isinstance(value, dict):
                return {key: without_markers(part) for key, part in value.items() if key != 'cache_control'}
            if isinstance(value, list):
                return [without_markers(part) for part in value]
            return value
        claude_first = claude_payload({'model': 'claude-test', 'max_tokens': 100, 'messages': first},
                                      '2023-06-01', 4096, prompt_cache=True)
        claude_second = claude_payload({'model': 'claude-test', 'max_tokens': 100, 'messages': second},
                                       '2023-06-01', 4096, prompt_cache=True)
        plain_first = without_markers(claude_first['messages'])
        plain_second = without_markers(claude_second['messages'])
        self.assertEqual(plain_second[:len(plain_first)], plain_first,
                         'only moving cache breakpoints may differ; the cached prefix itself stays equal')


class OcrLargeTextTests(unittest.TestCase):
    def test_robust_ocr_runs_contrast_upscale_and_downscale_rescue_passes(self):
        calls = []
        def extra(path, existing, rect=None, scale=0.8, contrast=False):
            calls.append((rect, scale, contrast))
            return []
        with patch.object(computer_mcp, '_ocr_result', return_value={'text': '', 'lines': []}), \
             patch.object(computer_mcp, '_ocr_extra_lines', side_effect=extra):
            computer_mcp._ocr_result_robust(Path('x.png'), [1, 2, 3, 4])
        self.assertEqual(calls, [(None, 1.0, True), ([1, 2, 3, 4], 1.25, False), ([1, 2, 3, 4], 0.8, False)])

    def test_same_reading_a_line_apart_is_not_added_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            shot = Path(tmp) / 'probe.png'
            Image.new('RGB', (800, 400), 'black').save(shot)
            base = [('7x8=', 46, 22, 139, 46)]
            scaled = [('7x8=', 25, 40, 101, 60)]   # maps to (31,50,126,75), about one line lower
            with patch.object(computer_mcp, '_ocr_result', return_value={'text': '', 'lines': scaled}):
                extra = computer_mcp._ocr_extra_lines(shot, base)
        self.assertEqual(extra, [], 'a near duplicate from a downscaled pass is the same line')

    def test_native_scale_pass_keeps_identical_adjacent_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            shot = Path(tmp) / 'rows.png'
            Image.new('RGB', (800, 400), 'black').save(shot)
            base = [('Delete', 100, 100, 160, 120)]
            next_row = [('Delete', 100, 122, 160, 142)]  # distinct button directly below (~1.1 line heights)
            with patch.object(computer_mcp, '_ocr_result', return_value={'text': '', 'lines': next_row}):
                extra = computer_mcp._ocr_extra_lines(shot, base, scale=1.0, contrast=True)
        self.assertEqual([line[0] for line in extra], ['Delete'])

    def test_robust_ocr_appends_rescued_lines_to_plain_text(self):
        def extra(path, existing, rect=None, scale=0.8, contrast=False):
            return [('56', 50, 110, 162, 201)] if scale == 0.8 else []
        with patch.object(computer_mcp, '_ocr_result', return_value={'text': '7 x 8 =', 'lines': [('7 x 8 =', 40, 20, 120, 44)]}), \
             patch.object(computer_mcp, '_ocr_extra_lines', side_effect=extra):
            robust = computer_mcp._ocr_result_robust(Path('x.png'))
        self.assertIn('56', robust['text'])
        self.assertIn('7 x 8 =', robust['text'])

    def test_a_wider_reading_covering_an_existing_line_is_a_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            shot = Path(tmp) / 'probe.png'
            Image.new('RGB', (800, 400), 'black').save(shot)
            base = [('Settings', 100, 100, 200, 120)]
            scaled = [('Settings panel', 0, 80, 400, 120)]
            with patch.object(computer_mcp, '_ocr_result', return_value={'text': '', 'lines': scaled}):
                extra = computer_mcp._ocr_extra_lines(shot, base, scale=1.0)
        self.assertEqual(extra, [], 'duplicate overlap is measured against the smaller box too')

    def test_extra_scale_line_is_mapped_and_duplicates_are_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            shot = Path(tmp) / 'probe.png'
            Image.new('RGB', (800, 400), 'black').save(shot)
            base = [('Standard', 41, 310, 149, 331)]
            scaled = [('Standard', 40, 260, 140, 280), ('56', 40, 88, 130, 161)]
            with patch.object(computer_mcp, '_ocr_result', return_value={'text': '', 'lines': scaled}):
                extra = computer_mcp._ocr_extra_lines(shot, base)
        self.assertEqual([line[0] for line in extra], ['56'])
        self.assertEqual(extra[0][1:], (50, 110, 162, 201))

    @unittest.skipUnless(sys.platform == 'win32', 'Windows OCR only')
    def test_real_windows_ocr_recovers_large_light_digits(self):
        from PIL import ImageDraw, ImageFont
        with tempfile.TemporaryDirectory() as tmp:
            shot = Path(tmp) / 'large.png'
            image = Image.new('RGB', (800, 400), (32, 32, 32))
            draw = ImageDraw.Draw(image)
            font_path = Path(r'C:\Windows\Fonts\segoeui.ttf')
            if not font_path.is_file():
                self.skipTest('Segoe UI is not installed')
            draw.text((40, 50), '56', font=ImageFont.truetype(str(font_path), 120), fill=(220, 220, 220))
            draw.text((40, 20), '7 x 8 =', font=ImageFont.truetype(str(font_path), 30), fill=(170, 170, 170))
            image.save(shot)
            plain = computer_mcp._ocr_result(shot)
            if not plain['lines']:
                self.skipTest('Windows OCR is not available in this session')
            robust = computer_mcp._ocr_result_robust(shot)
        self.assertIn('56', [line[0] for line in robust['lines']],
                      'the 0.8-scale retry recovers the large display digits')


if __name__ == '__main__':
    unittest.main()
