// API controls: context slider, image preference, hidden-model manager and response ceiling.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const root = path.join(__dirname, '..');
const read = name => fs.readFileSync(path.join(root, name), 'utf8');

const engine = read('agent/ui/app/models/engine-controls.js');
const models = read('agent/ui/app/models/model-controls.js');
const panel = read('agent/ui/app/models/model-panel.js');
const html = read('agent/ui/v-agent.html');
const css = read('agent/ui/styles/panels/05-sheets-and-tool-windows.css');

assert.ok(engine.includes('remote-context-actions'));
assert.ok(engine.includes('<input id="remoteContextInput" type="range"'));
assert.ok(engine.includes('min="2048" max="262144" step="1"'), 'the slider allows the exact declared maximum, including 1,000,000');
assert.ok(engine.includes('id="remoteContextOutput"'));
assert.ok(engine.includes('id="remoteContextMax"'));
assert.ok(engine.includes('class="remote-context-panel"'), 'API context settings are a fixed section');
assert.ok(!engine.includes('<details><summary>Configurar límite de contexto'), 'API context settings are not collapsed');
assert.ok(models.includes('function syncRemoteContextSlider(model)'));
assert.ok(models.includes('remoteContextTicks'));
assert.ok(engine.includes('id="remoteVisionMode"'));
assert.ok(engine.includes("body:JSON.stringify({model:modelId,mode:select.value})"));
assert.ok(models.includes("model?.vision_mode||'auto'"));
assert.ok(engine.includes('Object.assign(current,model,{id:modelId})'), 'vision response keeps the catalog identifier');
assert.ok(models.includes("const starting = !engineOnline, api = activeEngine === 'api'"));
assert.ok(models.includes('API conectada. Elige un modelo.') && models.includes('API desconectada.'),
          'disconnecting an API uses API wording, not local-engine wording');
assert.ok(models.includes("apiUsageCached"));
assert.ok(models.includes('st-api-session-total'));
assert.ok(html.includes('id="apiTelemetry"'));
assert.ok(html.includes('id="apiModelsDialog"'));
assert.ok(html.includes('Ver modelos ocultados'));
assert.ok(panel.includes("manageModels.id='manageApiModels'"));
assert.ok(models.includes("requestJSON('/api/harness/api-models'"));
assert.ok(css.includes('.remote-context-actions{display:flex;flex-wrap:wrap'));
assert.ok(!engine.includes('apiVision'), 'the old connection-level vision checkbox is gone');
// The manager is reachable only in API mode.
assert.ok(engine.includes("manageModels.hidden=!remote"));

// Drive the response-ceiling helper without a browser.
const settings = read('agent/ui/app/settings/settings.js');
const a = settings.indexOf('function apiResponseCeiling()');
const b = settings.indexOf('$("#p_max").value =', a);
assert.ok(a >= 0 && b > a);
const context = {
  activeEngine: 'api',
  modelCatalog: [{ id: 'm', max_output_tokens: 64000, reported_context: 100000 }],
  S: { sampling: { max_tokens: 0 } },
  saved: 0,
  uiText: value => value,
  markCustomProfile() {},
  saveSettings() { context.saved++; },
};
const fields = {
  '#model': { value: 'm' },
  '#p_max': { value: '0', title: '' },
};
context.$ = selector => fields[selector];
vm.createContext(context);
// Run the function text in the provided context; activeEngine/modelCatalog are free variables.
vm.runInContext(settings.slice(a, b).replace(/\n/g, '\n'), context);
assert.equal(context.apiResponseCeiling(), 64000);
assert.equal(context.applyApiResponseMaximum(), true);
assert.equal(context.S.sampling.max_tokens, 64000);
assert.equal(fields['#p_max'].value, 64000);
assert.match(fields['#p_max'].title, /API/);
fields['#p_max'].value = '0';
context.modelCatalog[0].max_output_tokens = 500000;
context.modelCatalog[0].reported_context = 131072;
assert.equal(context.apiResponseCeiling(), 131072, 'never exceeds the reported context');
context.modelCatalog[0].max_output_tokens = 0;
context.modelCatalog[0].reported_context = 0;
assert.equal(context.apiResponseCeiling(), 32000, 'provider silence keeps the server fallback');
console.log('API controls UI regression passed.');
