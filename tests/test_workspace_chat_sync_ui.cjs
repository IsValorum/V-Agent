// Static guards for the chat <-> sandbox folder coupling in the interface.
const fs=require('fs'),path=require('path'),assert=require('assert');
const root=path.resolve(__dirname,'..'),read=file=>fs.readFileSync(path.join(root,file),'utf8');

const sessions=read('agent/ui/app/chat/sessions.js');
assert(sessions.includes('async function reconcileDeletedWorkspaces()'),'the interface reconciles deleted workspaces');
assert(sessions.includes("requestJSON('/api/v1/sessions/status',{cache:'no-store'})"),'it polls the lightweight session status endpoint');
assert(sessions.includes('savedSessionBodies.has(chat.id)')
  &&sessions.includes('!pendingSessionSaves.has(chat.id)&&!inFlightSessionSaves.has(chat.id)'),
  'it never drops chats with unsaved edits');
assert(sessions.includes('for(const id of missing)dropLocalConversation(id)'),'removed chats are cleaned from local state');
assert(sessions.includes("note(uiText('La carpeta de este chat ya no existe; la conversación se eliminó.'))"),'the user is told when the open chat folder disappeared');

const events=read('agent/ui/app/core/events.js');
assert(events.includes("setInterval(()=>{if(!document.hidden)window.reconcileDeletedWorkspaces?.();},4000)"),'folder deletions are noticed while the window is open');
assert(events.includes("document.addEventListener('visibilitychange',()=>{if(!document.hidden)window.reconcileDeletedWorkspaces?.();})"),'the check runs when the window becomes visible again');
assert(events.includes("window.addEventListener('focus',()=>window.reconcileDeletedWorkspaces?.())"),'the check runs when the window regains focus');
assert(events.includes("window.addEventListener('val:turn-finished',()=>window.reconcileDeletedWorkspaces?.())"),'the check runs after a reply ends');

const conversations=read('agent/ui/app/chat/conversations.js');
assert(conversations.includes('Se eliminará de este equipo junto con su carpeta del sandbox'),'the confirmation says the sandbox folder is deleted too');
assert(conversations.includes('result.workspace_pending'),'a locked folder is reported to the user');
assert(conversations.includes("El chat se borró, pero su carpeta del sandbox no se pudo borrar"),'the pending-folder warning is shown');

const catalog=JSON.parse(read('agent/ui/locales.json'));
const languages=['en','pt','fr','de','ja','zh','ko','hi','id','vi','th','tr','ar'];
for(const phrase of [
  'Se eliminará de este equipo junto con su carpeta del sandbox y no se puede deshacer. Si solo quieres ocultarla, usa Archivar.',
  'El chat se borró, pero su carpeta del sandbox no se pudo borrar (puede estar en uso). Se volverá a intentar.',
  'La carpeta de este chat ya no existe; la conversación se eliminó.'
]) for(const lang of languages) assert(catalog[phrase]?.[lang],`missing ${lang} translation for ${phrase}`);

console.log('Workspace chat sync UI guards OK');
