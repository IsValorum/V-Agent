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

const locales=JSON.parse(read('agent/ui/locales.json'));
assert.equal(Object.keys(locales['Caché de prompts']||{}).length,13,'the switch label is written in the 13 languages');
console.log('The prompt-cache switch is wired to the form, the save body and the translations.');
