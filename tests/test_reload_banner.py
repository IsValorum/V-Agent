"""The red \"Aplicar y recargar\" banner must appear for ANY change to an already loaded model.

History: the banner was added in 1.2.37 ("global Apply & Reload with red warning banner"). It still
exists, but only context, draft, vision, KV and engine options marked it; editing sampling (or the
reasoning/cache switches) saved silently and the banner never appeared, which read as if it had been
removed. These checks keep every setting wired to it.
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent')]

CONTROLS = (ROOT / 'agent' / 'ui' / 'app' / 'models' / 'model-controls.js').read_text(encoding='utf-8')
SETTINGS = (ROOT / 'agent' / 'ui' / 'app' / 'settings' / 'settings.js').read_text(encoding='utf-8')
LOAD = (ROOT / 'agent' / 'ui' / 'app' / 'models' / 'load-settings.js').read_text(encoding='utf-8')
COMPOSER = (ROOT / 'agent' / 'ui' / 'app' / 'chat' / 'composer.js').read_text(encoding='utf-8')


class ReloadBannerTests(unittest.TestCase):
    def test_the_banner_still_exists_uses_theme_accent_and_names_the_action(self):
        self.assertIn('Aplicar y recargar', CONTROLS)
        self.assertIn('Hay cambios sin aplicar', CONTROLS)
        self.assertIn("'modelReloadBanner'", CONTROLS)
        self.assertIn('model-reload-banner', CONTROLS)
        # The owner asked for the theme accent instead of the old alarm red (#e5534b).
        styles = (ROOT / 'agent' / 'ui' / 'styles' / 'panels' / '01-inspector-and-settings.css').read_text(encoding='utf-8')
        self.assertRegex(styles, r'\.model-reload-banner\{[^}]*var\(--accent\)')
        self.assertNotRegex(styles, r'\.model-reload-banner\{[^}]*#e5534b')

    def test_only_a_loaded_local_model_is_marked(self):
        self.assertIn('loadedModel === model', CONTROLS)
        self.assertIn("activeEngine !== 'api'", CONTROLS)

    def test_any_sampling_edit_marks_the_banner(self):
        # markCustomProfile() is the single path every sampling control calls.
        self.assertIn('markCustomProfile', SETTINGS)
        self.assertRegex(SETTINGS, r'function markCustomProfile\(\)[^}]*markSettingsChangedForReload\(\)')
        self.assertIn('markModelReloadNeeded', SETTINGS)

    def test_reasoning_and_cache_switches_mark_the_banner(self):
        for control in ('keepCurrentThinking', 'allowLocalSubagentCacheReset', 'keepToolsOnWrapUp'):
            line = next((l for l in SETTINGS.splitlines() if f'$("#{control}").onchange' in l), '')
            self.assertTrue(line, control)
            self.assertIn('markSettingsChangedForReload', line, control)

    def test_context_draft_vision_kv_and_engine_options_mark_it(self):
        for source, needle in (
            (CONTROLS, 'markModelReloadNeeded();'),                    # draft source/tokens
            (CONTROLS, 'markModelReloadNeeded(model);'),               # context input
            (SETTINGS, 'window.markModelReloadNeeded?.()'),            # vision
            ((ROOT / 'agent' / 'ui' / 'app' / 'models' / 'model-panel.js').read_text(encoding='utf-8'), 'markModelReloadNeeded'),
            (LOAD, 'markModelReloadNeeded'),                           # load settings and engine options
        ):
            self.assertIn(needle, source)

    def test_one_button_applies_everything_then_clears_the_banner(self):
        apply = CONTROLS[CONTROLS.index('async function applyAndReloadModel()'):]
        apply = apply[:apply.index("\n$('#ctxInput')")]
        # Preferences (sampling included), vision and draft are saved, then one unload+load.
        self.assertIn('queueModelPreferences();', apply)
        self.assertIn('await flushModelPreferences();', apply)
        self.assertIn('savePendingVision', apply)
        self.assertIn("/api/models/draft", apply)
        self.assertIn("await requestJSON('/api/unload'", apply)
        self.assertIn('await loadModel(model)', apply)
        self.assertIn('clearModelReloadNeeded(model)', apply)

    def test_the_banner_resyncs_when_controls_unlock(self):
        update = COMPOSER[COMPOSER.index('function updateControls()'):]
        update = update[:update.index('function ', 10)] if 'function ' in update[10:] else update
        self.assertIn('syncModelReloadBanners', update)


if __name__ == '__main__':
    unittest.main()
