// Regression: configuring vision and pressing "Aplicar y recargar" must not leave the banner
// button disabled forever, and a first normal load must apply the pending vision edit.
const fs=require('node:fs'),assert=require('node:assert/strict'),path=require('node:path');
const root=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(root,rel),'utf8');
const composer=read('agent/ui/app/chat/composer.js');
const controls=read('agent/ui/app/models/model-controls.js');
const events=read('agent/ui/app/core/events.js');
const settings=read('agent/ui/app/settings/settings.js');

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
assert.match(events,/bind\("load", "click", \(\)=>loadModel\(\)\);/,'the Load button must not pass its PointerEvent as the model id');
assert.match(loadBody,/if\(typeof requestedModel!=='string'\)requestedModel=null;/,'loadModel ignores a non-string model argument such as a click event');

const helperStart=controls.indexOf('async function savePendingVision(');
assert.ok(helperStart>=0,'savePendingVision exists');
const helper=controls.slice(helperStart,controls.indexOf('async function loadModel(',helperStart));
assert.match(helper,/\/api\/models\/vision/,'the helper posts the same endpoint as the old Apply path');
assert.match(helper,/visionDirty=false/,'a successful save clears the pending flag');

const applyStart=controls.indexOf('async function applyAndReloadModel()');
const apply=controls.slice(applyStart,controls.indexOf("$('#ctxInput').addEventListener",applyStart));
assert.match(apply,/await savePendingVision\(model, visionValues\)/,'Apply uses the shared vision saver');
assert.match(apply,/requestJSON\('\/api\/unload',\s*\{\s*method:\s*'POST',\s*headers:\s*\{\s*'Content-Type':\s*'application\/json'\s*\},\s*body:\s*'\{\}'/,
  'the unload inside Apply sends JSON, otherwise the server rejects it with 415 and the reload never starts');
assert.doesNotMatch(settings,/id="saveVision"|#saveVision|Guardar para próxima carga/,'the confusing standalone Save-for-next-load button is gone');
assert.match(settings,/id="visionPath" type="text" readonly/,'the mmproj field shows a compact name');
assert.match(settings,/id="visionEncoder" type="text" readonly/,'the encoder field shows a compact name');
assert.match(settings,/input\.value=visionFileName\(full\);input\.title=full/,'the full path stays in the title and backing data');
assert.match(settings,/setVisionPath\(input,result\.path\)/,'the file picker fills the compact field through the path helper');
assert.match(settings,/setVisionPath\('visionPath',v\.mmproj\|\|''\)/,'model changes refresh the compact mmproj field');
assert.match(helper,/mmproj:visionPathValue\('visionPath'\),encoder:visionPathValue\('visionEncoder'\)/,'vision saves still send the full paths');
assert.match(controlSliceOfApply(controls),/mmproj:visionPathValue\('visionPath'\),encoder:visionPathValue\('visionEncoder'\)/,'Apply still sends the full paths');

const helperStartPath=settings.indexOf('function visionFileName(path){');
const helperEndPath=settings.indexOf('function setupVisionSettings(',helperStartPath);
const pathHelpers=settings.slice(helperStartPath,helperEndPath);
const el={dataset:{},value:'',title:''};
const pathApi=new Function('document',pathHelpers+';return {visionFileName,setVisionPath,visionPathValue}')({getElementById:id=>id==='visionPath'?el:null});
assert.equal(pathApi.visionFileName('C:\\Users\\SS\\models\\mmproj-Qwen4-Q8_0.gguf'),'mmproj-Qwen4-Q8_0.gguf');
pathApi.setVisionPath('visionPath','C:\\Users\\SS\\models\\mmproj-Qwen4-Q8_0.gguf');
assert.equal(el.value,'mmproj-Qwen4-Q8_0.gguf','the field only displays the file name');
assert.equal(el.title,'C:\\Users\\SS\\models\\mmproj-Qwen4-Q8_0.gguf','the complete path remains available as a tooltip');
assert.equal(pathApi.visionPathValue('visionPath'),'C:\\Users\\SS\\models\\mmproj-Qwen4-Q8_0.gguf','saving/Hover uses the complete path');
console.log('Vision apply UI: Apply works, Cargar receives no event, and paths display compactly.');

function controlSliceOfApply(text){const start=text.indexOf('async function applyAndReloadModel()');return text.slice(start,text.indexOf("$('#ctxInput').addEventListener",start));}
