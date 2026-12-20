/* The load controls keep only the shape: a value the installed engine does not take is the engine's own answer. */
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..');
const src = fs.readFileSync(path.join(ROOT, 'agent/ui/app/models/load-settings.js'), 'utf8');
const begin = src.indexOf("  for(const key of ['parallel'");
const end = src.indexOf('  const draft=document.createElement', begin);
assert(begin >= 0 && end > begin, 'the load fields loop is still built inside setupLoadSettings');

const FIELDS = ['parallel', 'batch', 'ubatch', 'checkpoints', 'gpu_layers', 'cpu_moe', 'fit_target'];

function harness() {
  const inputs = {};
  for (const key of FIELDS) inputs[key] = {value: '', attrs: {}, setAttribute(name, value) { this.attrs[name] = String(value); }};
  const status = {textContent: ''};
  let saves = 0;
  const ctx = {
    document: {getElementById: id => inputs[id.replace('load_', '')] || (id === 'loadSettingsStatus' ? status : null)},
    uiText: text => text,
    queueModelPreferences: () => { saves++; },
    syncLoadSettings: () => {},
    loadCurrent: {auto: false, parallel: 1, batch: 0, ubatch: 0, checkpoints: 1, gpu_layers: -1, cpu_moe: 0, fit_target: 0},
    Number,
    Object,
  };
  vm.createContext(ctx);
  vm.runInContext(src.slice(begin, end), ctx);
  return {
    ctx, inputs, status,
    set(key, value) { inputs[key].value = String(value); inputs[key].onchange(); },
    invalid(key) { return inputs[key].attrs['aria-invalid']; },
    saves: () => saves,
  };
}

// Anything the catalogue only suggested used to be refused here: 64 slots (cap 32) and a microbatch over the batch.
{
  const t = harness();
  t.set('parallel', 64);
  assert.equal(t.ctx.loadCurrent.parallel, 64, 'slots above the old cap go to the engine');
  assert.equal(t.invalid('parallel'), 'false');
  t.set('batch', 4);
  t.set('ubatch', 16);
  assert.equal(t.ctx.loadCurrent.ubatch, 16, 'a microbatch over the batch is the engine\'s to refuse');
  assert.equal(t.status.textContent, '', 'no rejection message of our own');
  assert.ok(t.saves() >= 3, 'every accepted value is saved');
}
// The shape stays ours: a decimal or a word is not a number of slots.
{
  const t = harness();
  t.set('checkpoints', '2.5');
  assert.equal(t.ctx.loadCurrent.checkpoints, 1, 'a decimal is not saved');
  assert.equal(t.invalid('checkpoints'), 'true');
  assert.match(t.status.textContent, /Escribe Auto/);
  t.set('checkpoints', 'muchos');
  assert.equal(t.ctx.loadCurrent.checkpoints, 1, 'a word is not saved');
}
// Auto and Todas keep their meaning, and a negative stays usable for the fields that use it.
{
  const t = harness();
  t.set('parallel', 'Auto');
  assert.equal(t.ctx.loadCurrent.parallel, 0, 'Auto means the engine default');
  t.set('checkpoints', 'Auto');
  assert.equal(t.ctx.loadCurrent.checkpoints, -1, 'Auto checkpoints maps to the engine sentinel -1');
  t.set('checkpoints', '');
  assert.equal(t.ctx.loadCurrent.checkpoints, -1, 'clearing checkpoints maps to the engine sentinel -1');
  t.set('checkpoints', 1);
  assert.equal(t.ctx.loadCurrent.checkpoints, 1, 'explicit 1 checkpoint stays distinct from Auto');
  t.set('checkpoints', 0);
  assert.equal(t.ctx.loadCurrent.checkpoints, 0, 'explicit 0 checkpoints is saved');
  t.set('gpu_layers', 'Todas');
  assert.equal(t.ctx.loadCurrent.gpu_layers, 999, 'Todas is every layer');
  t.set('gpu_layers', -1);
  assert.equal(t.ctx.loadCurrent.gpu_layers, -1, 'the automatic sentinel is still writable');
}

// Strata keeps checkpoints editable in automatic mode and shows the probed engine default.
{
  const startFn = src.indexOf('function engineAutoCheckpoints(');
  const endFn = src.indexOf('const LOAD_LLAMA_FIELDS=');
  assert(startFn >= 0 && endFn > startFn, 'engineAutoCheckpoints helper exists');
  const shown = {value: null};
  vm.runInNewContext(src.slice(startFn, endFn) + '; shown.val = shownCheckpoints({auto: true, checkpoints: -1});',
    {activeEngine: 'strata', loadCurrent: {auto: true, checkpoints: -1}, loadCapabilities: {checkpoints_default: 6}, shown});
  assert.equal(shown.val, 6, 'Strata automatic displays the engine default probed from --help');
  assert.match(src, /activeEngine==='strata'\).*?Automático: valores predeterminados del motor/s);
  assert.ok(!src.includes("activeEngine==='llama'&&load.auto"), 'shownCheckpoints handles both engines uniformly');
  assert.ok(src.includes("['llama','strata'].includes(activeEngine)"), 'Strata checkpoints input stays editable in automatic mode');
}

// GPU layers moved out of "Motor y conexión" into "Opciones de llama.cpp" with Auto (--fit) / Por capas slider and unloaded model layer detection.
{
  const engineControls = fs.readFileSync(path.join(ROOT, 'agent/ui/app/models/engine-controls.js'), 'utf8');
  assert.doesNotMatch(engineControls, /id="llamaLayers"/, 'Capas GPU is no longer placed in Motor y conexión');
  assert.match(src, /id="gpuLayersCard"/, 'Opciones de llama.cpp has a dedicated GPU layers card');
  assert.match(src, /data-load-auto="true">Auto \(--fit\)<\/button><button type="button" data-load-auto="false">Por capas<\/button>/, 'sliding toggle offers Auto (--fit) and Por capas');
  assert.match(src, /id="load_gpu_layers_range"/, 'interactive layer slider exists for Por capas mode');
  assert.match(src, /function selectedModelLayerInfo\(/, 'reads detected model layer count even before loading');
  const draftModels = fs.readFileSync(path.join(ROOT, 'agent/draft_models.py'), 'utf8');
  assert.match(draftModels, /def model_layers\(path\):/, 'draft_models exposes cached block_count and moe without loading weights');
  const runtime = fs.readFileSync(path.join(ROOT, 'agent/desktop_runtime.py'), 'utf8');
  assert.match(runtime, /'block_count':layer_info\['block_count'\]/, 'model catalog returns block_count for unloaded GGUF models');
  const memEst = fs.readFileSync(path.join(ROOT, 'agent/memory_estimate.py'), 'utf8');
  assert.match(memEst, /'gpu_bytes':gpu,'ram_bytes':ram/, 'memory estimate exposes explicit GPU and RAM byte split');
  assert.match(src, /id="gpuLayersMemoryLive"/, 'Opciones de llama.cpp shows real-time GPU/RAM/Total memory readout');
  assert.match(src, /id="load_cpu_moe_range"/, 'MoE CPU layers has an interactive range slider');
}

console.log('ok  load settings check the shape and let the engine decide the values');
