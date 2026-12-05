"""Reasoning levels and the context limit come from the model itself, whatever its names or engine."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'agent'), str(Path(__file__).resolve().parents[1] / 'tools')]

import context_limits  # noqa: E402
import thinking_policy  # noqa: E402

# Strata's model templates: names in one list are one level ("low" and "minimal" are the same).
GROUPS = """{%- if reasoning_effort is defined and reasoning_effort %}
{%- if reasoning_effort in ['low', 'minimal'] %}a{%- elif reasoning_effort == 'medium' %}b
{%- elif reasoning_effort in ['high', 'xhigh'] %}c{%- endif %}{%- endif %}
{%- if (enable_thinking is defined and enable_thinking is false) or (reasoning_effort is defined and reasoning_effort in ['none', 'off']) %}d{%- endif %}"""

# A template with names no other model uses, its own default and its list written from most to least.
UNKNOWN = """{%- set effort = reasoning_effort | default('deep') -%}
{%- if effort not in ('deep', 'turbo', 'nothink') -%}{{ raise_exception('bad') }}{%- endif -%}{{ effort }}"""


class LevelNameTests(unittest.TestCase):
    def test_names_treated_alike_are_one_level_shown_by_the_template_name(self):
        info = thinking_policy.inspect_template(GROUPS)
        self.assertEqual(info['choices'], ['none', 'low', 'medium', 'high'])
        self.assertEqual(info['labels'], {'none': 'off', 'low': 'low', 'medium': 'medium', 'high': 'high'})
        self.assertEqual(info['default'], 'high')

    def test_names_no_list_knows_are_offered_as_written(self):
        info = thinking_policy.inspect_template(UNKNOWN)
        self.assertEqual(info['mode'], 'levels')
        self.assertEqual(info['choices'], ['none', 'deep', 'turbo'])
        self.assertEqual(info['labels']['none'], 'nothink')
        self.assertEqual(info['default'], 'deep')
        payload = {}
        thinking_policy.apply(payload, 'turbo', info)
        self.assertEqual(payload['reasoning_effort'], 'turbo')
        payload = {}
        thinking_policy.apply(payload, 'none', info)
        self.assertEqual(payload['reasoning_effort'], 'nothink')

    def test_strata_frontend_accepts_the_template_names(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from serve.frontend import effort_kwargs
        levels = thinking_policy.inspect_template(UNKNOWN)['levels']
        self.assertEqual(effort_kwargs('turbo', levels), {'reasoning_effort': 'turbo'})
        self.assertEqual(effort_kwargs('none', levels), {'reasoning_effort': 'nothink'})

    def test_provider_and_maya_levels_show_their_own_names(self):
        self.assertEqual(thinking_policy.capability({}, 'api')['labels']['xhigh'], 'xhigh')
        maya = thinking_policy.capability({'maya_config': {'schema': {'effort_options': ['low', 'max']}}}, 'maya')
        self.assertEqual(maya['labels'], {'low': 'low', 'max': 'max'})


class ContextLimitTests(unittest.TestCase):
    def test_the_model_maximum_bounds_the_context(self):
        model = {'path': 'model.gguf'}
        meta = {'metadata': {'general.architecture': 'qwen4exp', 'qwen4exp.context_length': 1048576}}
        with patch('gguf_catalog.inspect', return_value=meta):
            self.assertEqual(context_limits.native(model), 1048576)
            self.assertEqual(context_limits.check(524288, model), 524288)
            with self.assertRaises(ValueError):
                context_limits.check(2097152, model)

    def test_a_model_that_does_not_say_keeps_the_former_limit(self):
        with patch('gguf_catalog.inspect', return_value={'metadata': {}}):
            self.assertEqual(context_limits.ceiling({'path': 'model.gguf'}), 262144)
        self.assertEqual(context_limits.native({'remote': True, 'reported_context': 400000}), 400000)

    def test_a_file_that_is_not_a_readable_gguf_does_not_break_the_model_list(self):
        """Every model of the list is asked for its maximum: one truncated file must not take the list down."""
        with tempfile.TemporaryDirectory() as folder:
            broken = Path(folder) / 'broken.gguf'
            broken.write_bytes(b'GGUF\x03\x00\x00\x00' + b'\x00' * 8)     # a header that ends inside itself
            self.assertIsNone(context_limits.native({'path': str(broken)}))

    def test_a_saved_context_above_the_model_maximum_is_lowered(self):
        """A model imported with a context of its own is loaded with what is saved for it when none is asked for:
        that value reaches the engine, so it is held to what the model says it has."""
        model = {'path': 'model.gguf'}
        meta = {'metadata': {'general.architecture': 'qwen4exp', 'qwen4exp.context_length': 4096}}
        with patch('gguf_catalog.inspect', return_value=meta):
            self.assertEqual(context_limits.fit(model, 1048576), 4096)
            self.assertEqual(context_limits.fit(model, 2048), 2048)


if __name__ == '__main__':
    unittest.main()
