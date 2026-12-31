// Static guards for batch conversation deletion and the unapplied-model-changes banner.
const fs=require('fs'),path=require('path'),assert=require('assert');
const root=path.resolve(__dirname,'..'),read=file=>fs.readFileSync(path.join(root,file),'utf8');

const conversations=read('agent/ui/app/chat/conversations.js');
assert(conversations.includes('let selectionMode = false;'),'conversation selection mode exists');
assert(conversations.includes('function setupConvSelection()'),'the selection toolbar is set up');
assert(conversations.includes('function selectableConvIdsForCurrentFilter()'),'select-all follows the current search filter');
assert(conversations.includes('function confirmDeleteConversations(ids)'),'one batch confirmation dialog exists');
assert(conversations.includes("dialog.className='val-confirm conv-delete-dialog'"),'the batch dialog uses the in-app confirmation style');
assert(conversations.includes("uiText('Ver conversaciones seleccionadas')"),'the dialog has an expandable selected list');
assert(conversations.includes("uiText('¿Borrar {} conversaciones?').replace('{}',String(n))"),'the plural confirmation title shows the count');
assert(conversations.includes("box.onchange=()=>{if(box.checked)chosen.add(chat.id);else chosen.delete(chat.id);update();}"),'chats can be deselected inside the confirmation');
assert(conversations.includes('async function deleteSelectedConversations()'),'selected chats are deleted in one flow');
assert(conversations.includes('function dropLocalConversation(id)'),'deleted chats are removed from local state');
assert(conversations.includes('async function delConv(id)'),'single-chat deletion still exists');

const sessions=read('agent/ui/app/chat/sessions.js');
assert(sessions.includes('for(const id of missing)dropLocalConversation(id)'),'folder-deleted chats use the same local cleanup');

const events=read('agent/ui/app/core/events.js');
assert(events.includes('setupConvSelection();'),'the selection toolbar starts with the interface');

const palette=read('agent/ui/app/settings/palette.js');
assert(palette.includes('root.dataset.palette=d.palette;'),'the active palette is exposed for the warning colours');

const css=read('agent/ui/styles/panels/15-model-reload-and-chat-selection.css');
assert(css.includes('.model-reload-banner{')&&css.includes('--reload-bg:#3a1518'),'the banner has fixed red warning colours');
assert(css.includes(':root[data-palette=ruby] .model-reload-banner')&&css.includes('--reload-border:#eab308'),'the banner switches to yellow for the red palette');
assert(css.includes('.conv-delete-items{')&&css.includes('.conv.selected{'),'batch selection and dialog list styles exist');

const catalog=JSON.parse(read('agent/ui/locales.json'));
const languages=['en','pt','fr','de','ja','zh','ko','hi','id','vi','th','tr','ar'];
for(const phrase of [
  'Seleccionar todas','Seleccionadas: {}','¿Borrar conversaciones?','Selecciona al menos una conversación.',
  '¿Borrar {} conversaciones?',
  'Se eliminarán de este equipo junto con sus carpetas del sandbox y no se puede deshacer. Si solo quieres ocultarlas, usa Archivar.',
  'Ver conversaciones seleccionadas','No se pudieron borrar algunas conversaciones:'
]) for(const lang of languages) assert(catalog[phrase]?.[lang],`missing ${lang} translation for ${phrase}`);

console.log('Batch chat delete and reload banner UI guards OK');
