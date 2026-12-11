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
                  'El asistente guarda notas cuando se lo pides y aquí puedes añadirlas, activarlas, desactivarlas o borrarlas. Solo las activas se usan en los chats.'])
  assert.equal(Object.keys(locales[key]||{}).length,13,'the label is written in the 13 languages: '+key);

console.log('The memory list and the content search are wired and translated.');
