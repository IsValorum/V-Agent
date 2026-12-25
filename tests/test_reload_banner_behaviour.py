"""Run the interface's real banner functions with a loaded model, using the app's own code.

The interface learns which model is loaded from the engine stats, so a browser run needs a real
engine. These checks execute the same functions in Node with that state already set: what they
exercise is the code that ships, not a copy of it.
"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTROLS = (ROOT / 'agent' / 'ui' / 'app' / 'models' / 'model-controls.js').read_text(encoding='utf-8')
SETTINGS = (ROOT / 'agent' / 'ui' / 'app' / 'settings' / 'settings.js').read_text(encoding='utf-8')

BANNER_CODE = CONTROLS[CONTROLS.index('const pendingModelReload = new Set();'):
                       CONTROLS.index('window.applyAndReloadModel = applyAndReloadModel;')]
MARK_CODE = SETTINGS[SETTINGS.index('function markSettingsChangedForReload'):
                     SETTINGS.index('function bindSampling')]

PROGRAM = r"""
const state = %(state)s;
const banners = {};
function el(tag) {
  return {tagName: tag.toUpperCase(), id: '', className: '', hidden: false, innerHTML: '', _kids: {}, _children: [],
    parentElement: null, firstElementChild: null,
    setAttribute() {},
    querySelector(sel) { if (!this._kids[sel]) this._kids[sel] = {textContent: '', disabled: false, onclick: null}; return this._kids[sel]; },
    prepend(node) {
      if (node.parentElement) { const at = node.parentElement._children.indexOf(node); if (at >= 0) node.parentElement._children.splice(at, 1); }
      node.parentElement = this; this._children.unshift(node); this.firstElementChild = this._children[0] || null;
      banners[node.id] = node;
    }};
}
const hosts = {'controls-body': el('div'), 'controls-model': el('div'), engineOptions: el('div')};
global.document = {
  getElementById(id) { return hosts[id] || banners[id] || null; },
  querySelector(sel) { return sel === '#composerControls .controls-body' ? hosts['controls-body'] : null; },
  createElement(tag) { return el(tag); },
  querySelectorAll() { return Object.values(banners); },
};
global.window = {markModelReloadNeeded: null};
global.uiText = value => value;
const fields = {};
global.$ = id => (fields[id] || (fields[id] = {value: state.model, textContent: ''}));
global.S = {profile: 'code', sampling: {}};
global.queueModelPreferences = () => {};
let loadedModel = state.loadedModel, activeEngine = state.engine;
let busy = false, engineBusy = false, draftSaving = false;
let modelDrafts = state.drafts;
let pendingModelContexts = new Set(state.contexts);
let visionDirty = state.visionDirty;
%(banner)s
window.markModelReloadNeeded = markModelReloadNeeded;
%(mark)s
// What bindSampling's oninput does when the user moves a slider.
markCustomProfile();
console.log(JSON.stringify({
  pending: modelHasPendingReload(),
  shown: Object.values(banners).filter(b => !b.hidden).map(b => ({
    id: b.id,
    text: b.querySelector('.model-reload-text').textContent,
    button: b.querySelector('.model-reload-btn').textContent})),
}));
"""

BASE = {'model': 'm1', 'loadedModel': 'm1', 'engine': 'llama', 'drafts': {}, 'contexts': [],
        'visionDirty': False}


def run(state):
    program = PROGRAM % {'state': json.dumps(state), 'banner': BANNER_CODE, 'mark': MARK_CODE}
    result = subprocess.run(['node', '-e', program], capture_output=True, text=True, encoding='utf-8')
    if result.returncode != 0:
        raise AssertionError(result.stderr[:600])
    return json.loads(result.stdout)


class BannerBehaviourTests(unittest.TestCase):
    def test_editing_sampling_on_a_loaded_model_shows_the_red_banner(self):
        out = run(BASE)
        self.assertTrue(out['pending'])
        ids = [item['id'] for item in out['shown']]
        # One banner in the model window's scrolling body and one in the engine options window:
        # separate windows, never two banners inside the same one.
        self.assertEqual(ids, ['modelReloadBanner', 'engineOptionsReloadBanner'])
        for item in out['shown']:
            self.assertIn('Hay cambios sin aplicar', item['text'])
            self.assertEqual(item['button'], 'Aplicar y recargar')

    def test_no_model_loaded_no_banner(self):
        out = run({**BASE, 'loadedModel': None})
        self.assertFalse(out['pending'])
        self.assertEqual(out['shown'], [])

    def test_api_engine_never_shows_the_banner(self):
        out = run({**BASE, 'engine': 'api'})
        self.assertFalse(out['pending'])
        self.assertEqual(out['shown'], [])

    def test_other_pending_sources_keep_working(self):
        for state in ({**BASE, 'contexts': ['m1']},
                      {**BASE, 'drafts': {'m1': {'pending': True}}},
                      {**BASE, 'visionDirty': True}):
            self.assertTrue(run(state)['pending'], state)


if __name__ == '__main__':
    unittest.main()
