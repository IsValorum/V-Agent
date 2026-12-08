"""Qwen4-35B-A3B (GGUF architecture qwen4exp): its n-gram table, its split files, its template's effort levels.

Synthetic GGUFs only: nothing here downloads or reads a real model.
"""
import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if 'STRATA_AGENT_DATA' not in os.environ:
    os.environ['STRATA_AGENT_DATA'] = tempfile.mkdtemp(prefix='va-test-')
sys.path[:0] = [str(Path('agent').resolve()), str(Path('tools').resolve()), '.']

import engram  # noqa: E402
import gguf_catalog  # noqa: E402
import thinking_policy  # noqa: E402
from memory_estimate import estimate_facts  # noqa: E402

# The parts of Qwen4's chat template that decide what V-Agent may send: the efforts it accepts, the two
# switches it refuses to see together, and the system block it writes itself.
QWEN4_TEMPLATE = """{%- set enable_thinking = enable_thinking | default(none) -%}
{%- set reasoning_effort = reasoning_effort | default(none) -%}
{%- if reasoning_effort is not none and reasoning_effort not in ('xhigh', 'high', 'low', 'off') -%}
    {{- raise_exception('Unexpected reasoning effort ' ~ reasoning_effort ~ '.') -}}
{%- endif -%}
{%- if enable_thinking is none -%}
    {%- set effort = reasoning_effort if reasoning_effort is not none else 'high' -%}
{%- elif enable_thinking -%}
    {%- if reasoning_effort == 'off' -%}
        {{- raise_exception('Conflicting thinking settings: enable_thinking=true with reasoning_effort=off.') -}}
    {%- endif -%}
    {%- set effort = reasoning_effort if reasoning_effort is not none else 'high' -%}
{%- else -%}
    {%- if reasoning_effort is not none and reasoning_effort != 'off' -%}
        {{- raise_exception('Conflicting thinking settings: enable_thinking=false with reasoning_effort=' ~ reasoning_effort ~ '.') -}}
    {%- endif -%}
    {%- set effort = 'off' -%}
{%- endif -%}
{{- '<|im_start|>system\\n' + 'Reasoning effort is set to ' + effort + '.' + '<|im_end|>\\n' -}}
{%- for message in messages -%}
{{- '<|im_start|>' + message['role'] + '\\n' + message['content'] + '<|im_end|>\\n' -}}
{%- endfor -%}
{%- if add_generation_prompt -%}{{- '<|im_start|>assistant\\n<think>' -}}{%- endif -%}
"""

# A template of the kind V-Agent already supported: levels in brackets, no "off" level.
PLAIN_TEMPLATE = """{%- set reasoning_effort = reasoning_effort | default('high') -%}
{%- if reasoning_effort not in ['low', 'medium', 'high', 'xhigh'] -%}{{ raise_exception('bad effort') }}{%- endif -%}
{%- if enable_thinking is defined and not enable_thinking -%}{{ '<|im_start|>system\\nnone<|im_end|>' }}{%- endif -%}
{{- 'x' -}}
"""

MODEL_META = {
    'general.architecture': 'qwen4exp', 'general.name': 'Qwen4-35B-A3B', 'general.size_label': '256x23B',
    'split.no': 0, 'split.count': 2, 'split.tensors.count': 3,
    'qwen4exp.block_count': 4, 'qwen4exp.context_length': 1048576, 'qwen4exp.embedding_length': 2048,
    'qwen4exp.attention.head_count': 16, 'qwen4exp.attention.head_count_kv': 2,
    'qwen4exp.attention.key_length': 256, 'qwen4exp.attention.value_length': 256,
    'qwen4exp.attention.recurrent_layers': [True, True, True, False], 'qwen4exp.full_attention_interval': 4,
    'qwen4exp.expert_count': 256, 'qwen4exp.expert_used_count': 8, 'qwen4exp.nextn_predict_layers': 1,
    'qwen4exp.ssm.inner_size': 4096, 'qwen4exp.ssm.state_size': 128, 'qwen4exp.ssm.group_count': 16,
    'qwen4exp.ssm.conv_kernel': 4, 'qwen4exp.embedding_length_per_layer_input': 128,
    'qwen4exp.ple.layers': [1], 'qwen4exp.ple.ngram_size': 3,
    'tokenizer.ggml.pre': 'qwen4', 'tokenizer.chat_template': QWEN4_TEMPLATE,
}
MODEL_TENSORS = [('token_embd.weight', [2048, 8], 0), ('blk.0.ffn_gate_exps.weight', [4, 4], 0),
                 ('blk.3.nextn.eh_proj.weight', [4, 4], 0)]
TABLE_META = {'split.no': 1, 'split.count': 2, 'split.tensors.count': 3}
TABLE_TENSORS = [('per_layer_token_embd.weight', [128, 16], 0)]
LLAMA_HELP = """-ot,   --override-tensor <tensor name pattern>=<buffer type>,...
-lm,   --load-mode MODE                 model loading mode (default: auto)
-lzm,  --lazy-mode MODE                 on-demand reading of certain tensors, for example per-layer embeddings
-t,    --threads N                      number of CPU threads
"""


def _string(text):
    raw = text.encode('utf-8')
    return struct.pack('<Q', len(raw)) + raw


def _value(value):
    if isinstance(value, str):
        return struct.pack('<I', 8) + _string(value)
    if isinstance(value, bool):
        return struct.pack('<I', 7) + struct.pack('<?', value)
    if isinstance(value, float):
        return struct.pack('<I', 6) + struct.pack('<f', value)
    if isinstance(value, list):
        if value and isinstance(value[0], bool):
            return struct.pack('<I', 9) + struct.pack('<I', 7) + struct.pack('<Q', len(value)) + \
                b''.join(struct.pack('<?', item) for item in value)
        return struct.pack('<I', 9) + struct.pack('<I', 4) + struct.pack('<Q', len(value)) + \
            b''.join(struct.pack('<I', item) for item in value)
    return struct.pack('<I', 4) + struct.pack('<I', value)


def write_gguf(path, metadata, tensors):
    """A minimal GGUF v3 file: metadata and F32 tensors (name, shape, type id) with their data."""
    head = struct.pack('<I', 0x46554747) + struct.pack('<I', 3) + struct.pack('<Q', len(tensors)) + \
        struct.pack('<Q', len(metadata))
    body = b''.join(_string(key) + _value(value) for key, value in metadata.items())
    info, data, cursor = b'', b'', 0
    for name, shape, type_id in tensors:
        elements = 1
        for dim in shape:
            elements *= dim
        info += _string(name) + struct.pack('<I', len(shape)) + b''.join(struct.pack('<Q', d) for d in shape) + \
            struct.pack('<I', type_id) + struct.pack('<Q', cursor)
        data += b'\0' * (elements * 4)
        cursor += elements * 4
    blob = head + body + info
    blob += b'\0' * ((32 - len(blob) % 32) % 32) + data
    Path(path).write_bytes(blob)
    return Path(path)


class Qwen4SupportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp(prefix='va-qwen4-'))
        cls.model = write_gguf(cls.folder / 'Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf', MODEL_META, MODEL_TENSORS)
        cls.table = write_gguf(cls.folder / 'Qwen4-35B-A3B-UD-Q4_K_M-00002-of-00002.gguf', TABLE_META, TABLE_TENSORS)

    # ---- the table and the split files
    def test_the_table_and_its_parts_are_found(self):
        info = engram.describe(self.model)
        self.assertTrue(info['table'])
        self.assertTrue(info['ngram'])
        self.assertEqual(info['parts'], 2)
        self.assertEqual(info['missing'], [])
        self.assertGreater(info['table_bytes'], 0)
        self.assertEqual(info['other_bytes'], 0)

    def test_a_missing_part_is_reported(self):
        moved = self.table.with_suffix('.moved')
        self.table.rename(moved)
        try:
            self.assertEqual(engram.describe(self.model)['missing'], [self.table.name])
        finally:
            moved.rename(self.table)

    def test_the_table_stays_off_the_gpu_and_is_read_on_demand(self):
        self.assertEqual(engram.llama_arguments(self.model, {}, LLAMA_HELP),
                         ['-ot', 'per_layer_token_embd=CPU', '--load-mode', 'mmap', '--lazy-mode', 'on'])

    def test_the_user_own_placement_wins(self):
        self.assertEqual(engram.llama_arguments(self.model, {'override_tensor': 'exps=CPU', 'lazy_mode': 'off'},
                                                LLAMA_HELP), ['--load-mode', 'mmap'])
        self.assertEqual(engram.llama_arguments(self.model, {'no_mmap': True}, LLAMA_HELP),
                         ['-ot', 'per_layer_token_embd=CPU', '--lazy-mode', 'on'])

    def test_a_build_without_the_flags_gets_none(self):
        self.assertEqual(engram.llama_arguments(self.model, {}, '-t,    --threads N'), [])

    def test_a_model_without_a_table_gets_none(self):
        plain = write_gguf(self.folder / 'plain.gguf', {k: v for k, v in MODEL_META.items()
                                                         if not k.startswith('qwen4exp.ple') and
                                                         k != 'qwen4exp.embedding_length_per_layer_input'},
                           MODEL_TENSORS)
        self.assertEqual(engram.llama_arguments(plain, {}, LLAMA_HELP), [])

    def test_the_build_gate_only_bites_for_the_ngram_table(self):
        with patch.object(engram, 'llama_build', return_value=12931):
            self.assertEqual(engram.needs_newer_llama(self.model, 'llama-server.exe'), (12931, 12969))
        with patch.object(engram, 'llama_build', return_value=12973):
            self.assertIsNone(engram.needs_newer_llama(self.model, 'llama-server.exe'))
        self.assertIn('b12969', engram.llama_build_message(12931, 12969))

    # ---- memory
    def test_a_split_model_gets_an_estimate_and_the_table_is_not_vram(self):
        facts = {**gguf_catalog.inspect(self.model), 'split': engram.describe(self.model)}
        caps = {'checkpoints': True, 'fit': True, 'batch': 512, 'ubatch': 128}
        result = estimate_facts(facts, 32768, 'fp16', {}, 'llama', 'auto', caps)
        self.assertIsNotNone(result['total'])
        self.assertIsNotNone(result['gpu_full_offload'])
        self.assertGreater(result['table_bytes'], 0)
        self.assertTrue(any('tabla n-gram' in note for note in result['notes']))
        # Only the full-attention layers keep a KV cache (one of four here).
        self.assertTrue(any('híbrida' in note for note in result['notes']))

    def test_a_table_inside_a_single_file_is_not_vram_or_resident_ram(self):
        """Single-file Qwen4 quants carry the table next to the model: it was counted as VRAM and RAM, so a
        model that runs on 6 GB of VRAM was marked as not fitting."""
        single = write_gguf(self.folder / 'Qwen4-single.gguf', MODEL_META, MODEL_TENSORS + TABLE_TENSORS)
        split = engram.describe(single)
        self.assertEqual(split['parts'], 1)
        self.assertGreater(split['main_table_bytes'], 0)
        self.assertEqual(split['table_bytes'], split['main_table_bytes'])
        caps = {'checkpoints': True, 'fit': True, 'batch': 512, 'ubatch': 128}
        facts = gguf_catalog.inspect(single)
        with_table = estimate_facts({**facts, 'split': split}, 32768, 'fp16', {}, 'strata', 'auto', caps)
        counted = estimate_facts({**facts, 'split': {**split, 'main_table_bytes': 0}}, 32768, 'fp16', {}, 'strata', 'auto', caps)
        self.assertEqual(counted['weights'] - with_table['weights'], split['main_table_bytes'])
        self.assertEqual(counted['gpu_full_offload'] - with_table['gpu_full_offload'], split['main_table_bytes'])
        self.assertTrue(any('tabla n-gram' in note for note in with_table['notes']))

    def test_a_missing_part_withholds_the_estimate(self):
        facts = {**gguf_catalog.inspect(self.model), 'split': {**engram.describe(self.model), 'missing': ['x.gguf']}}
        caps = {'checkpoints': True, 'fit': True, 'batch': 512, 'ubatch': 128}
        result = estimate_facts(facts, 32768, 'fp16', {}, 'llama', 'auto', caps)
        self.assertIsNone(result['total'])
        self.assertTrue(any('Faltan partes' in note for note in result['notes']))

    # ---- the template's efforts
    def test_qwen4_levels_are_offered(self):
        info = thinking_policy.inspect_template(QWEN4_TEMPLATE)
        self.assertEqual(info['mode'], 'levels')
        self.assertEqual(info['choices'], ['none', 'low', 'high', 'xhigh'])
        self.assertEqual(info['default'], 'high')
        self.assertEqual(info['off_level'], 'off')
        self.assertEqual(info['levels'], ['low', 'high', 'xhigh', 'off'])

    def test_thinking_off_is_sent_as_off_without_the_conflicting_pair(self):
        info = thinking_policy.inspect_template(QWEN4_TEMPLATE)
        payload = {}
        thinking_policy.apply(payload, 'none', info)
        self.assertEqual(payload['reasoning_effort'], 'off')
        self.assertEqual(payload['chat_template_kwargs'], {'enable_thinking': False})
        payload = {}
        thinking_policy.apply(payload, 'high', info)
        self.assertEqual(payload['reasoning_effort'], 'high')
        # A level other than off also reaches the template's own arguments, for engines that read only those.
        self.assertEqual(payload['chat_template_kwargs'], {'enable_thinking': True, 'reasoning_effort': 'high'})

    def test_what_v_agent_sends_renders_without_raising(self):
        import jinja2
        env = jinja2.Environment(extensions=['jinja2.ext.loopcontrols'])

        def raise_exception(message):
            raise ValueError(message)
        env.globals['raise_exception'] = raise_exception
        template = env.from_string(QWEN4_TEMPLATE)
        info = thinking_policy.inspect_template(QWEN4_TEMPLATE)
        for value in ('none', 'low', 'high', 'xhigh'):
            payload = {}
            thinking_policy.apply(payload, value, info)
            arguments = {'reasoning_effort': payload.get('reasoning_effort'), **payload['chat_template_kwargs']}
            rendered = template.render(messages=[{'role': 'user', 'content': 'hola'}], add_generation_prompt=True,
                                       **arguments)
            self.assertIn('Reasoning effort is set to', rendered)
        self.assertIn('Reasoning effort is set to off.',
                      template.render(messages=[], add_generation_prompt=True, enable_thinking=False,
                                      reasoning_effort='off'))

    def test_a_template_without_off_keeps_both_switches(self):
        info = thinking_policy.inspect_template(PLAIN_TEMPLATE)
        self.assertIsNone(info['off_level'])
        payload = {}
        thinking_policy.apply(payload, 'high', info)
        self.assertEqual(payload['reasoning_effort'], 'high')
        self.assertEqual(payload['chat_template_kwargs'].get('reasoning_effort'), 'high')

    def test_the_template_passes_the_import_check(self):
        from model_import import _validate_source
        _validate_source(QWEN4_TEMPLATE)

    # ---- Strata's own request conversion
    def test_strata_maps_a_request_onto_the_template_levels(self):
        from serve.frontend import effort_kwargs
        levels = ('low', 'high', 'xhigh', 'off')
        self.assertEqual(effort_kwargs('none', levels), {'reasoning_effort': 'off'})
        self.assertEqual(effort_kwargs('low', levels), {'reasoning_effort': 'low'})
        self.assertEqual(effort_kwargs('high', levels), {'reasoning_effort': 'high'})
        self.assertEqual(effort_kwargs('medium', levels), {'reasoning_effort': 'high'})
        self.assertEqual(effort_kwargs('high'), {'reasoning_effort': 'xhigh'})     # Strata's own set, unchanged

    # ---- the rest of the model
    def test_the_built_in_mtp_head_is_used(self):
        from draft_models import arguments, has_head
        self.assertTrue(has_head(self.model))
        self.assertEqual(arguments(None, self.model), ['--spec-type', 'draft-mtp', '--spec-draft-n-max', '3'])

    def test_the_architecture_is_known(self):
        import model_import
        import vision_settings
        self.assertIn('qwen4exp', model_import.SUPPORTED)
        self.assertIn('qwen4exp', vision_settings._VISION_ARCHS)

    def test_strata_rust_reads_the_model_template(self):
        config = self.folder / 'strata-test.json'
        config.write_text(json.dumps({'args': ['--model', str(self.model)]}), encoding='utf-8')
        info = thinking_policy.capability({'config': str(config), 'path': str(self.model)}, 'rust')
        self.assertEqual(info['choices'], ['none', 'low', 'high', 'xhigh'])
        self.assertEqual(info['source'], 'Strata Rust · plantilla del modelo')


if __name__ == '__main__':
    unittest.main()
