// Regression: configuring vision and pressing "Aplicar y recargar" must not leave the banner
// button disabled forever, and a first normal load must apply the pending vision edit.
const fs=require('node:fs'),assert=require('node:assert/strict'),path=require('node:path');
const root=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(root,rel),'utf8');
const composer=read('agent/ui/app/chat/composer.js');
const controls=read('agent/ui/app/models/model-controls.js');

const updateStart=composer.indexOf('function updateControls()');
const updateEnd=composer.indexOf('function updatePreparation(',updateStart);
assert.ok(updateStart>=0&&updateEnd>updateStart,'updateControls exists');
assert.match(composer.slice(updateStart,updateEnd),/window\.syncModelReloadBanners\?\.\(\);/,
  'the reload banner is resynced when busy/engineBusy changes, so its button enables again');
assert.match(composer.slice(updateStart,updateEnd),/syncSendButton\(\);\s*[\s\S]*syncModelReloadBanners/,
  'the banner resync runs after the composer controls were updated');

const loadStart=controls.indexOf('async function loadModel(');
const loadEnd=controls.indexOf('/* ---------- plantilla jinja',loadStart);
assert.ok(loadStart>=0&&loadEnd>loadStart,'loadModel exists');
const loadBody=controls.slice(loadStart,loadEnd);
const saveCall=loadBody.indexOf('savePendingVision(selected)');
const loadCall=loadBody.indexOf("requestJSON('/api/load'");
assert.ok(saveCall>=0&&loadCall>saveCall,'the ordinary Load button saves pending vision before /api/load');
assert.match(loadBody,/typeof visionDirty==='boolean'&&visionDirty/,'only an actual pending vision edit is sent');

const helperStart=controls.indexOf('async function savePendingVision(');
assert.ok(helperStart>=0,'savePendingVision exists');
const helper=controls.slice(helperStart,controls.indexOf('async function loadModel(',helperStart));
assert.match(helper,/\/api\/models\/vision/,'the helper posts the same endpoint as the old Apply path');
assert.match(helper,/visionDirty=false/,'a successful save clears the pending flag');

const applyStart=controls.indexOf('async function applyAndReloadModel()');
const apply=controls.slice(applyStart,controls.indexOf("$('#ctxInput').addEventListener",applyStart));
assert.match(apply,/await savePendingVision\(model, visionValues\)/,'Apply uses the shared vision saver');
console.log('Vision apply UI: pending edits save on Load and the reload banner re-enables.');
