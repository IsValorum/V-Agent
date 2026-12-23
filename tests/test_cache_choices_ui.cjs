// Cache choices are visible, default to the safe option, and reach /api/chat.
const fs = require('fs');
const path = require('path');
const assert = require('assert');
const root = path.resolve(__dirname, '..');
const read = (name) => fs.readFileSync(path.join(root, name), 'utf8');

const html = read('agent/ui/v-agent.html');
assert.match(html, /id="keepCurrentThinking"/);
assert.match(html, /id="allowLocalSubagentCacheReset"/);
assert.match(html, /id="keepToolsOnWrapUp"[^>]*checked/);
assert.match(html, /id="keepCurrentThinking"(?![^>]*checked)/);
assert.match(html, /id="allowLocalSubagentCacheReset"(?![^>]*checked)/);

const settings = read('agent/ui/app/settings/settings.js');
for (const [id, key] of [
  ['keepCurrentThinking', 'keep_current_thinking'],
  ['allowLocalSubagentCacheReset', 'allow_local_subagent_cache_reset'],
  ['keepToolsOnWrapUp', 'keep_tools_on_wrap_up'],
]) {
  assert.match(settings, new RegExp(`\\$\\("#${id}"\\)\\.checked = S\\.${key}`));
  assert.match(settings, new RegExp(`S\\.${key} = \\$\\("#${id}"\\)\\.checked`));
}

const startup = read('agent/ui/app/core/startup.js');
assert.match(startup, /keep_current_thinking: false/);
assert.match(startup, /allow_local_subagent_cache_reset: false/);
assert.match(startup, /keep_tools_on_wrap_up: true/);

const composer = read('agent/ui/app/chat/composer.js');
assert.match(composer, /keep_current_thinking:S\.keep_current_thinking===true/);
assert.match(composer, /allow_local_subagent_cache_reset:S\.allow_local_subagent_cache_reset===true/);
assert.match(composer, /keep_tools_on_wrap_up:S\.keep_tools_on_wrap_up!==false/);

const catalog = JSON.parse(read('agent/ui/locales.json'));
for (const key of [
  'Conservar razonamiento en el contexto',
  'Conservar solo el razonamiento de la tarea actual',
  'Permitir subagentes locales aunque puedan releer la caché',
  'Mantener herramientas al forzar la respuesta final',
]) {
  assert.ok(catalog[key], `missing translation key: ${key}`);
  for (const locale of ['ar', 'de', 'en', 'fr', 'hi', 'id', 'ja', 'ko', 'pt', 'th', 'tr', 'vi', 'zh']) {
    assert.ok(catalog[key][locale], `missing ${locale}: ${key}`);
  }
}
console.log(JSON.stringify({ cache_choices_ui: true }));
