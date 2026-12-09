"""Which shards a saved profile means when the engine loads the model (PolyStrata's entry has no preferences)."""
import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path('agent').resolve()), str(Path('tools').resolve())]
import desktop_runtime


class Store:
    """The shape of model_preferences: `records[id]` holds the whole saved record and `load()` hands out only its
    'load' subsection (the engine's load options), which is not where profiles live."""

    def __init__(self, records):
        self.records = records

    def load(self, model):
        return (self.records.get(model) or {}).get('load') or {}


PROFILES = [{'name': 'Tabla alternativa', 'parts': ['D:\\modelo\\tabla-alternativa.gguf_file', '  ']}]
RECORD = {'profiles': PROFILES, 'profile': 'Tabla alternativa', 'load': {'parallel': 1}}


class ProfilePartsTests(unittest.TestCase):
    def test_the_record_is_read_when_the_entry_carries_no_preferences(self):
        # How PolyStrata reaches the load: selected_model() returns the registry entry, without 'preferences'.
        entry = {'id': 'qwen4', 'path': 'D:\\modelo\\modelo-00001-of-00002.gguf'}
        self.assertEqual(desktop_runtime.profile_parts(Store({'qwen4': RECORD}), entry, 'qwen4'),
                         ['D:\\modelo\\tabla-alternativa.gguf_file'])

    def test_the_saved_preferences_are_used_when_the_entry_has_them(self):
        entry = {'id': 'llama--local-1', 'preferences': {'profile': 'Tabla alternativa', 'profiles': PROFILES}}
        self.assertEqual(desktop_runtime.profile_parts(Store({'llama--local-1': RECORD}), entry, 'llama--local-1'),
                         ['D:\\modelo\\tabla-alternativa.gguf_file'])

    def test_no_profile_means_the_shards_the_model_came_with(self):
        for profile in ('', 'Sin tabla', None):
            record = {**RECORD, 'profile': profile}
            self.assertEqual(desktop_runtime.profile_parts(Store({'qwen4': record}), {'id': 'qwen4'}, 'qwen4'), [])

    def test_a_profile_name_that_is_no_longer_listed_loads_nothing_extra(self):
        record = {**RECORD, 'profile': 'Borrada'}
        self.assertEqual(desktop_runtime.profile_parts(Store({'qwen4': record}), {'id': 'qwen4'}, 'qwen4'), [])

    def test_a_model_never_saved_does_not_stop_the_load(self):
        self.assertEqual(desktop_runtime.profile_parts(Store({}), {'id': 'nuevo'}, 'nuevo'), [])
        self.assertEqual(desktop_runtime.profile_parts(object(), {'id': 'nuevo'}, 'nuevo'), [])


if __name__ == '__main__':
    unittest.main()
