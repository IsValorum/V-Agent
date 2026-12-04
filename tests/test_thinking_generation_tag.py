"""A template with transformers' {% generation %} tag keeps its reasoning control.

Qwen4's template wraps the assistant's text in {% generation %}…{% endgeneration %}. Plain Jinja does not
know that tag: the parse failed, the template looked like it took no reasoning setting, and the interface
disabled the reasoning button for the model.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))

import thinking_policy  # noqa: E402

TEMPLATE = """{%- set reasoning_effort = reasoning_effort | default(none) -%}
{%- if reasoning_effort is not none and reasoning_effort not in ('xhigh', 'high', 'low', 'off') -%}
{{- raise_exception('Unexpected reasoning effort') -}}
{%- endif -%}
{%- for message in messages -%}
{%- if message.role == 'assistant' -%}
{%- generation -%}{{- message.content -}}{%- endgeneration -%}
{%- else -%}{{- message.content -}}{%- endif -%}
{%- endfor -%}"""


class GenerationTagTests(unittest.TestCase):
    def test_levels_are_read_through_the_generation_tag(self):
        info = thinking_policy.inspect_template(TEMPLATE)
        self.assertEqual(info['mode'], 'levels')
        self.assertEqual(info['choices'], ['none', 'low', 'high', 'xhigh'])
        self.assertEqual(info['default'], 'high')
        self.assertEqual(info['off_level'], 'off')


if __name__ == '__main__':
    unittest.main()
