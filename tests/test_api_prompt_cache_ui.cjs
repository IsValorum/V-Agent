// The "Caché de prompts" switch of the API form: filled from the saved connection, saved with the
// form, part of the unsaved-changes check and translated. Its wire behaviour is covered in Python.
const fs=require('node:fs'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(ROOT,rel),'utf8');

const controls=read('agent/ui/app/models/engine-controls.js');
assert.match(controls,/id="apiPromptCache" type="checkbox" checked> Caché de prompts</,'the switch lives in the Claude fields');
assert.match(controls,/\$\('#apiPromptCache'\)\.checked=saved\.prompt_cache!==false;/,'fill: off only when the connection saved it off');
assert.match(controls,/prompt_cache:\$\('#apiPromptCache'\)\.checked/,'the save body carries the switch');
assert.match(controls,/\$\('#apiPromptCache'\)\.checked!==\(cfg\.prompt_cache!==false\)/,'it counts as an unsaved change');
assert.match(controls,/'apiPromptCache'\]/,'toggling it refreshes the form like the other fields');
assert.match(controls,/id="apiCacheTtl"><option value="auto">Automático \(recomendado\)<\/option><option value="5m">5 minutos<\/option><option value="1h">1 hora<\/option>/,'the cache duration picker lives in the Claude fields');
assert.match(controls,/\$\('#apiCacheTtl'\)\.value=saved\.cache_ttl\|\|'auto';/,'fill: default to automatic');
assert.match(controls,/cache_ttl:\$\('#apiCacheTtl'\)\.value/,'the save body carries the cache duration');
assert.match(controls,/\$\('#apiCacheTtl'\)\.value!==\(cfg\.cache_ttl\|\|'auto'\)/,'a changed cache duration is an unsaved change');
assert.match(controls,/'apiCacheTtl','apiPromptCache'\]/,'changing the duration refreshes the form');

const locales=JSON.parse(read('agent/ui/locales.json'));
assert.equal(Object.keys(locales['Caché de prompts']||{}).length,13,'the switch label is written in the 13 languages');
for(const key of ['Duración de la caché de prompts','Automático (recomendado)','5 minutos','1 hora'])
  assert.equal(Object.keys(locales[key]||{}).length,13,'the cache duration strings are translated: '+key);
const chat=read('agent/ui/app/chat/chat.js');
assert.match(chat,/uiText\('Aciertos caché'\),Math\.round\(100\*d\.cached\/\(d\.promptNew\+d\.cached\)\)/,'the performance detail shows the cache hit percentage');
assert.equal(Object.keys(locales['Aciertos caché']||{}).length,13,'the cache hit label is translated');
console.log('The prompt-cache switch is wired to the form, the save body and the translations.');
