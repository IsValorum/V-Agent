// The memory block (list, add, toggle, delete one/all) and the content search in the sidebar.
const fs=require('node:fs'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(ROOT,rel),'utf8');

const hub=read('agent/ui/app/settings/settings-hub.js');
for(const id of ['memoryList','memoryTarget','memoryText','addMemory','deleteAllMemory','memoryCounts'])
  assert.ok(hub.includes(`#${id}`),'Settings has #'+id);
assert.match(hub,/action:'toggle',id:item\.id,enabled:toggle\.checked/,'each note can be switched off');
assert.match(hub,/action:'delete',id:item\.id/,'each note can be removed');
assert.match(hub,/action:'delete_all'/,'all notes can be removed at once');
assert.match(hub,/function armDelete/,'deletes ask for a second click');
assert.match(hub,/Confirmar borrado/,'the armed button says what it will do');
assert.match(hub,/action:'add',target:memoryTarget\.value,text/,'a note can be added by hand');
assert.match(hub,/'fw:open',\(\)=>\{loadGlobalInstructions\(\);loadMemory\(\);[^}]*\}/,'the block reloads when Settings opens');
assert.match(hub,/id="autoLearning" type="checkbox"> Aprendizaje continuo/,'continuous learning switch lives in General and starts unchecked');
assert.match(hub,/learningCheck\.checked=effectiveFunc\('learning'\)/,'the switch reflects the effective preference');
assert.match(hub,/learningCheck\.disabled=!learningAllowed\|\|!extrasAccessReady\(\)/,'an unsupported local model disables learning');
assert.match(hub,/S\.learning=learningCheck\.checked;saveSettings\(\)/,'toggling continuous learning persists it');
const composer=read('agent/ui/app/chat/composer.js');
assert.match(composer,/learning:effectiveFunc\('learning'\)/,'/api/chat receives the effective learning preference');
const startup=read('agent/ui/app/core/startup.js');
assert.match(startup,/learning: false,/,'continuous learning is off by default');
assert.match(startup,/S\.learning=S\.learning===true;/,'the preference is normalized to a boolean');
assert.match(startup,/S\.assistantFeaturesVersion=1/,'optional assistant features are migrated off once');

const conv=read('agent/ui/app/chat/conversations.js');
assert.match(conv,/'\/api\/v1\/sessions\/search\?q='/,'the sidebar asks the search endpoint');
assert.match(conv,/Coincidencias en el contenido/,'content matches get their own group');
assert.match(conv,/conv-snippet/,'matches show a snippet');
assert.match(conv,/convs\.length===0&&!search\.value/,'the search box shows with any saved chat');
assert.match(conv,/Sin coincidencias\./,'an empty search says so');
assert.match(hub,/memoryFocusId/,'the toggled note keeps the focus after the list repaints');

const css=read('agent/ui/styles/panels/05-sheets-and-tool-windows.css');
assert.match(css,/\.conv-snippet\{/,'the snippet has its own style');
assert.match(css,/\.memory-row\{/,'memory rows have their own style');

const locales=JSON.parse(read('agent/ui/locales.json'));
for(const key of ['Memoria del agente','Añadir memoria','Borrar todas','Confirmar borrado','Sin memorias guardadas.',
                  'Se usa en los chats','Perfil del usuario','Coincidencias en el contenido','Buscando en el contenido…','Sin coincidencias.',
                  'Aquí están las notas duraderas del asistente: las guarda cuando se lo pides o, con Aprendizaje continuo activado, por su cuenta. Puedes añadirlas, activarlas, desactivarlas o borrarlas; las activas se usan en los chats si «Memoria del asistente» está activada en la ventana Herramientas.'])
  assert.equal(Object.keys(locales[key]||{}).length,13,'the label is written in the 13 languages: '+key);
for(const key of ['Aprendizaje continuo','Con Aprendizaje continuo activado, el asistente guarda por su cuenta lo que conviene recordar: hechos y preferencias duraderas en su memoria y procedimientos reutilizables como skills. Está desactivado por defecto y puedes activarlo o desactivarlo aquí o en la ventana Herramientas; según tu modo de acceso, puede pedirte permiso antes de guardar. Las tareas programadas nunca escriben memoria ni skills.','Procedimientos que el asistente carga solo cuando hacen falta. Se crean pidiéndoselo en el chat, con Aprendizaje continuo activado o colocando un SKILL.md en la carpeta. Actívalos o desactívalos en la ventana Herramientas.'])
  assert.equal(Object.keys(locales[key]||{}).length,13,'the learning strings are translated: '+key);
const chat=read('agent/ui/app/chat/chat.js');
assert.match(chat,/memory__save:'Guardar en memoria'/,'memory tools have readable titles on cards and approvals');
for(const key of ['Guardar en memoria','Buscar en chats','Leer conversación','Listar habilidades','Ver habilidad','Guardar habilidad','Acción','Ámbito','Texto anterior','Máx. caracteres'])
  assert.equal(Object.keys(locales[key]||{}).length,13,'tool card label is translated: '+key);

console.log('The memory list and the content search are wired and translated.');
