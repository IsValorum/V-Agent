"""API image capabilities, per-model overrides and cache-token normalization."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = ['agent', '.']
import engine_manager
from remote_protocols import model_info, usage_cached_tokens, vision_capability


class ApiControlsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = patch.object(engine_manager, 'DATA_ROOT', Path(self.tmp.name))
        self.patch.start()
        self.manager = engine_manager.EngineManager()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_provider_vision_capabilities_are_tri_state(self):
        self.assertIs(vision_capability({'id': 'a', 'architecture': {'input_modalities': ['text', 'image']}}), True)
        self.assertIs(vision_capability({'id': 'b', 'architecture': {'input_modalities': ['text']}}), False)
        self.assertIs(vision_capability({'id': 'c', 'input_modalities': ['text', 'audio']}), False)
        self.assertIs(vision_capability({'id': 'd', 'architecture': {'modality': 'text+image->text'}}), True)
        self.assertIs(vision_capability({'id': 'e', 'architecture': {'modality': 'text->text'}}), False)
        self.assertIs(vision_capability({'id': 'f', 'capabilities': {'vision': True}}), True)
        self.assertIs(vision_capability({'id': 'g', 'supports_images': False}), False)
        self.assertIsNone(vision_capability({'id': 'unknown-future-model'}))

    def test_manual_vision_mode_keeps_reported_capability(self):
        image_model = {'id': 'm', 'architecture': {'input_modalities': ['text', 'image']}}
        self.assertIs(model_info(image_model, {'m': {'vision': 'off'}})['vision'], False)
        off = model_info(image_model, {'m': {'vision': 'off'}})
        self.assertEqual((off['vision_mode'], off['vision_reported'], off['vision_source']), ('off', True, 'manual'))
        on = model_info({'id': 't', 'architecture': {'input_modalities': ['text']}}, {'t': {'vision': 'on'}})
        self.assertIs(on['vision'], True)
        self.assertIs(on['vision_reported'], False)
        auto = model_info({'id': 'unknowing'}, {})
        self.assertIs(auto['vision'], True, 'unknown capability allows images by default')
        self.assertEqual(auto['vision_source'], 'default')

    def test_remote_vision_persists_and_context_override_is_not_lost(self):
        self.manager.configure({'engine': 'api', 'protocol': 'openai', 'base_url': 'https://example.invalid/v1',
                                'api_key': 'test', 'new_connection': True, 'name': 'Test'})
        model = model_info({'id': 'm', 'context_length': 131072, 'max_tokens': 32768,
                            'architecture': {'input_modalities': ['text', 'image']}}, {})
        self.manager.remote_models = [model]
        identifier = self.manager.remote_identifier(model)
        self.manager.remote_context(identifier, 65536)
        changed = self.manager.remote_vision(identifier, 'off')
        self.assertEqual(changed['context'], 65536)
        self.assertEqual(changed['vision_mode'], 'off')
        self.assertIs(changed['vision'], False)
        self.assertEqual(self.manager.settings['api']['model_overrides']['m'], {'context': 65536, 'vision': 'off'})
        reset = self.manager.remote_context(identifier, None)
        self.assertEqual(reset['context'], 131072)
        self.assertEqual(reset['context_source'], 'provider')
        self.assertEqual(reset['vision_mode'], 'off')
        auto = self.manager.remote_vision(identifier, 'auto')
        self.assertEqual(auto['vision_mode'], 'auto')
        self.assertIs(auto['vision'], True)
        self.assertNotIn('m', self.manager.settings['api']['model_overrides'], 'both overrides are clear again')

    def test_cached_tokens_from_openai_and_deepseek_shapes(self):
        self.assertEqual(usage_cached_tokens({'prompt_tokens_details': {'cached_tokens': 900}}), 900)
        self.assertEqual(usage_cached_tokens({'prompt_cache_hit_tokens': 700}), 700)
        self.assertEqual(usage_cached_tokens({'input_tokens_details': {'cached_tokens': 32}}), 32)
        self.assertEqual(usage_cached_tokens({'prompt_tokens': 10}), 0)
        self.assertEqual(usage_cached_tokens(None), 0)

    def test_last_local_engine_survives_api_and_a_restart(self):
        self.manager.configure({'engine': 'strata'})
        self.assertEqual(self.manager.snapshot()['last_local'], 'strata')
        self.manager.configure({'engine': 'api', 'protocol': 'openai',
                                'base_url': 'https://example.invalid/v1', 'auth_mode': 'auto',
                                'provider_preset': 'auto', 'name': 'Test'})
        self.assertEqual(self.manager.kind, 'api')
        self.assertEqual(self.manager.snapshot()['last_local'], 'strata')
        reloaded = engine_manager.EngineManager()
        self.assertEqual(reloaded.kind, 'api')
        self.assertEqual(reloaded.snapshot()['last_local'], 'strata',
                         'switching back to local after an API reload uses the remembered engine')


if __name__ == '__main__':
    unittest.main()
