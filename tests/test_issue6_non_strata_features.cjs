// GitHub issue #6: a successful llama.cpp load must not disable Memory, Skills, Chat Search
// and Continuous Learning just because there is no Strata-specific template report.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');
const ROOT = path.join(__dirname, '..');
const models = fs.readFileSync(path.join(ROOT, 'agent/ui/app/models/model-controls.js'), 'utf8');
const startup = fs.readFileSync(path.join(ROOT, 'agent/ui/app/core/startup.js'), 'utf8');

const a = models.indexOf('function localToolsUsable()');
const b = models.indexOf('function pintarPlantilla(', a);
assert(a >= 0 && b > a, 'localToolsUsable source anchors');
const context = {
  activeEngine: 'llama',
  loadedModel: 'muse-glimmer',
  plantillaConsultada: 'muse-glimmer',
  plantillaEstado: null,
  pcAccess: {mode: 'sandbox'},
};
vm.createContext(context);
vm.runInContext(models.slice(a, b), context);

for (const engine of ['llama', 'rust', 'maya']) {
  context.activeEngine = engine;
  context.loadedModel = 'model-on-' + engine;
  context.plantillaConsultada = context.loadedModel;
  context.plantillaEstado = null;
  assert.equal(context.localToolsUsable(), true,
    engine + ': absent Strata template report means not applicable, not failed');
}

// Keep the existing Strata safeguard: a real failed/absent Strata protocol check still disables extras.
context.activeEngine = 'strata';
context.loadedModel = 'strata-model';
context.plantillaConsultada = 'strata-model';
context.plantillaEstado = null;
assert.equal(context.localToolsUsable(), false, 'Strata without a valid check stays guarded');
context.plantillaEstado = {tools: {ok: false}};
assert.equal(context.localToolsUsable(), false, 'Strata with a failed tool protocol stays guarded');
context.plantillaEstado = {tools: {ok: true}};
assert.equal(context.localToolsUsable(), true, 'Strata with a passed check keeps extras');
context.activeEngine = 'api';
assert.equal(context.localToolsUsable(), true, 'remote APIs keep their switches');

// The load handler must not bind a missing result.template to the model on non-Strata engines.
assert.match(models, /if\(activeEngine==='strata'\)\{pintarPlantilla\(result\.template\);plantillaConsultada=actual;\}\s*else\{pintarPlantilla\(null\);plantillaConsultada='';\}/,
  'only Strata binds the loaded model to its template report');
assert.match(models, /if\(activeEngine!=='strata'\)\{pintarPlantilla\(null\);plantillaConsultada='';return;\}/,
  'the manual template check is not run against non-Strata models');

// The actual feature-gate used by the Tools panel must let the four extras through.
const s = startup.indexOf('function extrasAccessReady()');
const e = startup.indexOf('function effectiveFunc(', s);
assert(s >= 0 && e > s, 'feature-gate source anchors');
context.activeEngine = 'llama';
context.loadedModel = 'muse-glimmer';
context.plantillaConsultada = 'muse-glimmer';
context.plantillaEstado = null;
vm.runInContext(startup.slice(s, e), context);
assert.equal(context.extrasAccessReady(), true, 'llama.cpp exposes the optional assistant features');
for (const key of ['memory', 'skills', 'history', 'learning']) {
  assert.equal(context.funcAccessReady(key), true, 'llama.cpp enables ' + key);
}
console.log('issue #6 non-Strata feature availability OK');
