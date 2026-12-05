"""A reply's own tokens are reused in the next round, and the thinking closes the way the template writes it."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tools'), str(ROOT / 'agent')]

from strata_tokenizer import BYTE_TO_UNICODE, PromptEncoder, Tokenizer  # noqa: E402
from serve.server import REASONING_CLOSE, REASONING_WRAP_UP, closed_as_written, history_think_close  # noqa: E402

SPECIALS = ['<|im_start|>', '<|im_end|>', '<think>', '</think>']


def tiny_tokenizer():
    """Byte-level BPE with one merge ("ab") and four special tokens: enough to write a token sequence the model could
    sample but a fresh encode would not give (a, b instead of ab)."""
    tokens = [BYTE_TO_UNICODE[b] for b in range(256)] + ['ab'] + SPECIALS
    types = [1] * 257 + [3, 3, 4, 4]
    return Tokenizer(tokens, ['a b'], token_types=types)


class ReplyTokensTests(unittest.TestCase):
    def setUp(self):
        self.tok = tiny_tokenizer()
        self.prompt = '<|im_start|>user\nhi<|im_end|>\n<|im_start|>assistant\n<think>'
        self.reply = 'xab plan</think>I will write it.<|im_end|>'
        self.after = '\n<|im_start|>tool\nwritten<|im_end|>\n<|im_start|>assistant\n<think>'
        enc = self.tok.encode
        # what the model sampled: "ab" as two tokens, not the merged one a fresh encode gives
        self.generated = enc('x', parse_special=True) + [ord('a'), ord('b')] + enc(' plan</think>I will write it.<|im_end|>',
                                                                                  parse_special=True)
        self.assertEqual(self.tok.decode(self.generated), self.reply)
        self.assertNotEqual(enc(self.reply, parse_special=True), self.generated)

    def held_prefix(self, ids, held):
        return next((i for i in range(min(len(ids), len(held))) if ids[i] != held[i]), min(len(ids), len(held)))

    def test_the_next_round_is_given_the_reply_own_tokens(self):
        encoder = PromptEncoder(self.tok)
        first = encoder.encode(self.prompt)
        held = first + self.generated
        without = PromptEncoder(self.tok)
        without.encode(self.prompt)
        self.assertLess(self.held_prefix(without.encode(self.prompt + self.reply + self.after), held), len(held))
        self.assertTrue(encoder.continued(first, self.generated))
        second = encoder.encode(self.prompt + self.reply + self.after)
        self.assertEqual(second[:len(held)], held, 'the engine reuses the whole reply')
        self.assertEqual(second[len(held):], self.tok.encode(self.after, parse_special=True))

    def test_a_history_that_differs_after_the_thinking_keeps_the_thinking(self):
        encoder = PromptEncoder(self.tok)
        first = encoder.encode(self.prompt)
        encoder.continued(first, self.generated)
        changed = self.prompt + 'xab plan</think>I will write it later.<|im_end|>' + self.after
        ids = encoder.encode(changed)
        upto = self.generated.index(self.tok.special_tokens['</think>']) + 1
        self.assertEqual(ids[:len(first) + upto], first + self.generated[:upto])
        self.assertEqual(self.tok.decode(ids), changed)

    def test_nothing_is_kept_for_an_unknown_prompt_or_an_empty_reply(self):
        encoder = PromptEncoder(self.tok)
        first = encoder.encode(self.prompt)
        self.assertFalse(encoder.continued(first, []))
        self.assertFalse(encoder.continued(first + [1], self.generated))
        self.assertEqual(len(encoder.entries), 1)


class ThinkCloseTests(unittest.TestCase):
    class Template:
        def __init__(self, close):
            self.close = close

        def render(self, messages, tools=None, add_generation_prompt=False, **kwargs):
            reply = messages[1]
            return '<think>' + reply['reasoning_content'] + self.close + reply['content']

    def test_the_closing_is_written_as_the_template_writes_it(self):
        qwen4 = history_think_close(self.Template('</think>'))
        self.assertEqual(qwen4, '</think>')
        self.assertTrue(closed_as_written(REASONING_WRAP_UP, '</think>', qwen4).endswith('my answer.</think>'))
        self.assertEqual(closed_as_written(REASONING_CLOSE, '</think>', qwen4), '</think>')
        qwen3 = history_think_close(self.Template('\n</think>\n\n'))
        self.assertEqual(closed_as_written(REASONING_WRAP_UP, '</think>', qwen3), REASONING_WRAP_UP)

    def test_a_switched_model_writes_its_own_closing(self):
        """switch() gives the Service another model's tokenizer and template: the closing worked out for the
        earlier one must not be written into the new model's reply."""
        from types import SimpleNamespace
        from serve.server import Service
        service = Service(SimpleNamespace(max_context=0), tiny_tokenizer(), self.Template('</think>'), model_name='a')
        self.assertEqual(service.think_close(), '</think>')
        service.template = self.Template('\n</think>\n\n')        # what switch() does with the next model's template
        service._read_tokenizer(service.tok)
        self.assertEqual(service.think_close(), '\n</think>\n\n')

    def test_an_unknown_template_keeps_the_usual_closing(self):
        class Broken:
            def render(self, *args, **kwargs):
                raise ValueError('no')
        self.assertIsNone(history_think_close(Broken()))
        self.assertEqual(closed_as_written(REASONING_WRAP_UP, '</think>', None), REASONING_WRAP_UP)
        self.assertEqual(closed_as_written(REASONING_WRAP_UP, '<channel|>', '\n<channel|>'),
                         REASONING_WRAP_UP.replace('</think>\n\n', '<channel|>'))


class SceneSummaryTests(unittest.TestCase):
    def test_a_scene_without_issues_is_one_line(self):
        source = (ROOT / 'agent/render_check.py').read_text(encoding='utf-8')
        self.assertIn('no scene issues found', source)


if __name__ == '__main__':
    unittest.main()
