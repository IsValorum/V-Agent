// The Context panel exposes preserve_thinking and sends it with the model preferences.
const fs = require('fs');
const path = require('path');
const assert = require('assert');
const root = path.resolve(__dirname, '..');
const read = (name) => fs.readFileSync(path.join(root, name), 'utf8');

const html = read('agent/ui/v-agent.html');
assert.match(html, /id="preserveThinking"/);
assert.match(html, /id="preserveThinking"[^>]*checked/);
const settings = read('agent/ui/app/settings/settings.js');
assert.match(settings, /\$\("#preserveThinking"\)\.checked = S\.preserve_thinking !== false/);
assert.match(settings, /\$\("#preserveThinking"\)\.onchange = \(\) => \{ S\.preserve_thinking = \$\("#preserveThinking"\)\.checked; markCustomProfile\(\); saveSettings\(\); \}/);
const modelPanel = read('agent/ui/app/models/model-panel.js');
assert.match(modelPanel, /preserve_thinking:S\.preserve_thinking!==false/);
assert.match(modelPanel, /S\.preserve_thinking=pref\.preserve_thinking!==false/);
const composer = read('agent/ui/app/chat/composer.js');
assert.match(composer, /preserve_thinking:requestSettings\.preserve_thinking!==false/);
const startup = read('agent/ui/app/core/startup.js');
assert.match(startup, /preserve_thinking: true/);
const catalog = JSON.parse(read('agent/ui/locales.json'));
for (const locale of ['ar', 'de', 'en', 'fr', 'hi', 'id', 'ja', 'ko', 'pt', 'th', 'tr', 'vi', 'zh']) {
  assert.ok(catalog['Conservar razonamiento anterior'][locale]);
  assert.ok(catalog['Mantiene los pensamientos de turnos anteriores en el contexto. Desactívalo para ahorrar contexto.'][locale]);
}
console.log(JSON.stringify({ preserve_thinking_ui: true }));
