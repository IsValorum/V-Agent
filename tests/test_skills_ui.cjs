// Skills in Settings → Plugins: listed, viewed, removed; folder opener; translated.
const fs=require('node:fs'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(ROOT,rel),'utf8');

const hub=read('agent/ui/app/settings/settings-hub.js');
assert.match(hub,/skillsBox\.id='skillsBox'/,'the skills block exists');
assert.match(hub,/'\/api\/harness\/skills'/,'it reads the skills endpoint');
assert.match(hub,/action:'delete',name:skill\.name/,'each skill can be removed');
assert.match(hub,/armDelete\(remove/,'removing a skill asks for a second click');
assert.match(hub,/action:'view',name:skill\.name/,'each skill can be read');
assert.match(hub,/folder:'skills'/,'the folder opener points at skills');

const rust=read('desktop/src-tauri/src/main.rs');
assert.match(rust,/"skills"=>/,'the desktop app can open the skills folder');

const css=read('agent/ui/styles/panels/05-sheets-and-tool-windows.css');
assert.match(css,/\.skill-entry\{/,'skills have their own style');

const locales=JSON.parse(read('agent/ui/locales.json'));
for(const key of ['Skills del agente','Sin skills todavía.','Ver',
                  'Procedimientos que el asistente carga solo cuando hacen falta. Se crean pidiéndoselo en el chat, con Aprendizaje continuo activado o colocando un SKILL.md en la carpeta. Actívalos o desactívalos en la ventana Herramientas.'])
  assert.equal(Object.keys(locales[key]||{}).length,13,'the label is written in the 13 languages: '+key);

console.log('The skills block is wired and translated.');
