"""The agent's question dialog: the user can always answer in their own words.

The dialog used to show only the model's options; any answer the model did not anticipate had no
place to be typed. The free-answer field is checked here by its contract in the interface source
(rendered and measured in tests/smoke/engine_options_ui.py-style browser runs).
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent')]

SOURCE = (ROOT / 'agent' / 'ui' / 'app' / 'agent' / 'agent-controls.js').read_text(encoding='utf-8')
STYLES = '\n'.join(path.read_text(encoding='utf-8')
                   for path in sorted((ROOT / 'agent' / 'ui' / 'styles' / 'panels').glob('*.css')))


def question_block():
    start = SOURCE.index('function showAgentQuestion(')
    end = SOURCE.index('window.dismissAgentDialogs', start)
    return SOURCE[start:end]


class AgentQuestionAnswerTests(unittest.TestCase):
    def test_the_dialog_always_offers_a_free_answer(self):
        block = question_block()
        self.assertIn("createElement('textarea')", block)
        self.assertIn('agent-question-answer', block)
        self.assertIn('Escribe aquí lo que quieras responder', block)

    def test_the_free_answer_is_labelled_and_sent_by_its_own_button(self):
        block = question_block()
        self.assertIn('O escribe tu propia respuesta', block)
        self.assertIn("fieldLabel.htmlFor=field.id", block.replace(' ', ''))
        self.assertIn('Enviar respuesta', block)
        # The send button belongs to the answer row, next to the field it sends.
        self.assertIn("answerRow.append(send)", block)
        self.assertIn("field.after(answerRow)", block)

    def test_the_answer_reaches_the_core_trimmed(self):
        block = question_block()
        self.assertIn("reply(field.value)", block)
        self.assertIn("answer:skip?null:String(answer).trim()", block.replace(' ', ''))
        self.assertRegex(block, r"Ctrl\+Meta|ctrlKey")

    def test_the_field_is_visible_and_focusable(self):
        for rule in ('.agent-question .agent-question-answer{', '.agent-question .agent-question-answer-label{',
                     '.agent-question .agent-question-answer-row{'):
            self.assertIn(rule, STYLES)
        self.assertRegex(STYLES, r'\.agent-question \.agent-question-answer\{[^}]*width:100%')
        # Without options the cursor starts in the field, so typing answers at once.
        self.assertIn("(firstChoice||field).focus()", question_block())

    def test_a_question_without_options_drops_the_redundant_label(self):
        block = question_block()
        self.assertIn('if(!options.childElementCount)', block)
        self.assertIn("Escribe tu respuesta…", block)

    def test_the_four_choices_are_still_limited_and_deduplicated(self):
        from ask_user import clean_args
        question, options = clean_args({'question': 'Which one?', 'options': ['a', 'A', 'b', 'c', 'd', 'e']})
        self.assertEqual(question, 'Which one?')
        self.assertEqual(options, ['a', 'b', 'c', 'd'])


if __name__ == '__main__':
    unittest.main()
