"""Tests for per-engine configuration profiles (exact load + engine options) and model_preferences integration."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'agent'))

import engine_profiles
import model_preferences


class EngineProfilesTests(unittest.TestCase):
    def test_crud_across_all_four_engines(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / 'engine-profiles.json'
            for eng in ('strata', 'llama', 'rust', 'maya'):
                saved, items = engine_profiles.save_profile(
                    eng,
                    f'Preset {eng}',
                    load={'auto': True, 'checkpoints': 4} if eng in ('strata', 'llama') else None,
                    engine_opts={'threads': 8},
                    path=store,
                )
                self.assertTrue(saved['id'].startswith('ep_'))
                self.assertEqual(saved['name'], f'Preset {eng}')
                self.assertEqual(saved['engine'], {'threads': 8})
                if eng in ('strata', 'llama'):
                    self.assertTrue(saved['load']['auto'])
                    self.assertEqual(saved['load']['checkpoints'], 4)
                else:
                    self.assertEqual(saved['load'], {})
                self.assertEqual(len(items), 1)

            # Duplicate name on same engine refused
            with self.assertRaises(ValueError):
                engine_profiles.save_profile('strata', 'preset strata', engine_opts={'threads': 4}, path=store)

            # Update exact values in place
            strata_id = engine_profiles.list_profiles('strata', path=store)[0]['id']
            updated, _ = engine_profiles.save_profile(
                'strata', 'Preset strata',
                load={'checkpoints': 12},
                engine_opts={'threads': 12, 'vram_reserve_mib': 512},
                profile_id=strata_id,
                path=store,
            )
            self.assertEqual(updated['id'], strata_id)
            self.assertEqual(updated['load']['checkpoints'], 12)
            self.assertEqual(updated['engine'], {'threads': 12, 'vram_reserve_mib': 512})

            # Rename
            renamed, _ = engine_profiles.rename_profile('strata', strata_id, 'Rápido', path=store)
            self.assertEqual(renamed['name'], 'Rápido')

            # Delete
            remaining = engine_profiles.delete_profile('strata', strata_id, path=store)
            self.assertEqual(remaining, [])
            self.assertEqual(len(engine_profiles.list_profiles('llama', path=store)), 1)

    def test_a_profile_stores_only_what_the_user_changed(self):
        """A profile that sets the batch size must not pin layers, slots or checkpoints."""
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / 'engine-profiles.json'
            saved, _ = engine_profiles.save_profile('llama', 'Solo lote', load={'batch': 512}, path=store)
            self.assertEqual(saved['load'], {'auto': True, 'batch': 512})
            saved, _ = engine_profiles.save_profile('llama', 'Todo auto', load={'auto': True}, path=store)
            self.assertEqual(saved['load'], {'auto': True})
            # Values still pass the same validation as everywhere else.
            with self.assertRaises(ValueError):
                engine_profiles.save_profile('llama', 'Malo', load={'batch': 'muchos'}, path=store)
            with self.assertRaises(ValueError):
                engine_profiles.save_profile('llama', 'Malo2', load={'unknown': 1}, path=store)

    def test_model_preferences_stores_engine_profile_and_clears_removed_engine_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs = model_preferences.ModelPreferences(Path(tmp) / 'model-preferences.json')
            prefs.save('m1', {'engine': {'threads': 8, 'vram_reserve_mib': 512}, 'engine_profile': 'ep_abc'})
            self.assertEqual(prefs.records['m1']['engine'], {'threads': 8, 'vram_reserve_mib': 512})
            self.assertEqual(prefs.records['m1']['engine_profile'], 'ep_abc')

            # Switching back to Auto sends None for old keys so they are really removed
            prefs.save('m1', {'engine': {'threads': None, 'vram_reserve_mib': None}, 'engine_profile': 'auto'})
            self.assertEqual(prefs.records['m1']['engine'], {})
            self.assertEqual(prefs.records['m1']['engine_profile'], 'auto')


if __name__ == '__main__':
    unittest.main()
