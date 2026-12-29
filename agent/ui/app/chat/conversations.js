/* ---------- conversaciones ---------- */
let temporaryChat = false;
// A temporary chat has its own identifier (tmp-…) so its working folder stays the same from one message to the
// next; the core never writes it to the history, and the folder is removed when the chat is left.
let temporaryId = null;
/** The identifier the core knows this chat by (a temporary chat's own tmp-…, never null while it is open). */
function activeChatId() { return temporaryChat ? temporaryId : currentId; }
function ensureConversationId() {
  if (temporaryChat) return temporaryId;
  if (!currentId) currentId = crypto.randomUUID();
  return currentId;
}
function leaveTemporary() {
  if (temporaryChat && temporaryId) {
    const id = temporaryId;
    requestJSON('/api/v1/temporary/discard', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id})}).catch(() => {});
  }
  temporaryChat = false; temporaryId = null;
}
function selectedConversation() {
  return temporaryChat ? null : convs.find(chat => chat.id === currentId);
}
function syncTemporaryBadge() {
  const badge = $('#tempChatBadge'), save = $('#promoteTempChat');
  if (badge) { badge.hidden = !temporaryChat; const label = badge.querySelector('span'); if (label) label.textContent = uiText('Temporal'); }
  if (save) { save.hidden = !temporaryChat || !messages.length; save.textContent = uiText('Guardar chat'); }
  const btn = $('#newTempChat');
  if (btn) { btn.setAttribute('aria-pressed', String(temporaryChat)); const label = uiText(temporaryChat ? 'Salir del chat temporal' : 'Chat temporal'); btn.setAttribute('aria-label', label); btn.title = label; }
  // The whole chat area shows it (the header, where "Temporal" was, is hidden while a chat is empty).
  const wrap = $('#chatwrap');
  if (wrap) wrap.dataset.temporary = String(temporaryChat);
  let banner = $('#tempChatBanner');
  if (!banner && wrap) {
    banner = document.createElement('div'); banner.id = 'tempChatBanner'; banner.setAttribute('role', 'status');
    banner.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8" stroke-dasharray="3.2 2.8"/></svg><div><strong></strong><span></span></div>';
    const composer = $('#composerBox'); if (composer) composer.before(banner); else wrap.append(banner);
  }
  if (banner) {
    banner.hidden = !temporaryChat;
    banner.querySelector('strong').textContent = uiText('Chat temporal');
    banner.querySelector('span').textContent = uiText('No se guarda en el historial y su carpeta se borra al salir. Pulsa Guardar chat para conservarlo.');
  }
  if (temporaryChat) $('#chatTitle').textContent = uiText('Chat temporal');
  syncWorkspacePath();
}
async function confirmLeaveTemporary() {
  if (!temporaryChat || !messages.length) return true;
  return await valConfirm({title:'¿Descartar este chat temporal?',message:'Los mensajes de este chat temporal no se han guardado. Si quieres conservarlos, usa Guardar chat.',confirm:'Descartar',danger:true});
}
async function promoteTemporaryChat() {
  if (!temporaryChat || !messages.length || busy) return;
  // Saved under the same identifier: the files it wrote stay in its folder.
  currentId = temporaryId; temporaryChat = false; temporaryId = null;
  persistConv(); window.VALGoalWindow?.refresh?.(); window.VALPlanWindow?.refresh?.();
  syncTemporaryBadge();
  note(uiText('Chat guardado en el historial.'));
}
async function openConversationSandbox(){
  if(temporaryChat){note(uiText('El chat temporal no crea una carpeta permanente.'));return;}
  if(!currentId){note(uiText('Envía un mensaje para crear la conversación y su carpeta.'));return;}
  try{await flushSessionSaves();const native=!!window.VALDesktop?.invoke;const id=currentId;await requestJSON('/api/workspace/open',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({conversation_id:id,prepare_only:native})});if(native)await window.VALDesktop.invoke('open_sandbox_folder',{conversationId:id});}
  catch(error){note(uiText(typeof error==='string'?error:(error?.message||String(error))));}
}
$('#openSandbox').onclick=openConversationSandbox;
function syncWorkspacePath() {
  const root = pcAccess.workspaces || pcAccess.root + "\\conversations";
  $("#sandboxPath").textContent = temporaryChat ? uiText("Chat temporal: no se guarda en el historial.") : currentId ? uiText("Sandbox de este chat")+": "+root+"\\"+currentId+(selectedProjectChat===currentId&&selectedProject?" · "+uiText("Proyecto activo")+": "+selectedProject.path:"") : uiText("La carpeta se crea al enviar el primer mensaje.");
  $("#sandboxPath").hidden = false;
}
async function refreshProjectAssignments(){
  try{
    const data=await requestJSON('/api/projects');
    projectAssignments=data.conversations||{};
    projectNames=Object.fromEntries((data.projects||[]).map(project=>[project.id,project]));
    renderConvs();
  }catch{}
}
const convContent={query:'',results:[],seq:0,timer:0};
function scheduleContentSearch(raw){
  clearTimeout(convContent.timer);
  const query=String(raw||'').trim();
  if(query.length<2){if(convContent.query||convContent.results.length){convContent.query='';convContent.results=[];renderConvs();}return;}
  convContent.timer=setTimeout(async()=>{
    const seq=++convContent.seq;
    let results=[];
    try{const data=await requestJSON('/api/v1/sessions/search?q='+encodeURIComponent(query)+'&limit=12');results=Array.isArray(data.results)?data.results:[];}
    catch{}
    if(seq!==convContent.seq)return;
    convContent.query=query;convContent.results=results;renderConvs();
  },220);
}
document.addEventListener('input',event=>{if(event.target?.id==='convSearch'){renderConvs();scheduleContentSearch(event.target.value);}});
const seenConvs=new Set();let convsSeeded=false;
function renderConvs() {
  const box = $("#convs"), current = selectedConversation();
  const entering = [];
  const wasOpen = $("#archivedChats")?.open;
  // Title filter plus full-text results from the local index; accents and case are ignored in titles.
  const fold=text=>String(text||'').normalize('NFD').replace(/\p{Diacritic}/gu,'').toLocaleLowerCase();
  const search=$('#convSearch');if(search){search.hidden=convs.length===0&&!search.value;}
  const query=fold(search?.value.trim());
  const sorted = [...convs].sort((a, b) => b.ts - a.ts).filter(chat=>!query||fold(chat.title==='Nuevo chat'?uiText('Nuevo chat'):chat.title).includes(query));
  const active = sorted.filter(chat => !chat.archived);
  const archived = sorted.filter(chat => chat.archived);
  const row = chat => {
    const fresh=convsSeeded&&!seenConvs.has(chat.id);seenConvs.add(chat.id);
    const el = document.createElement("div");
    el.className = "conv" + (chat.id === currentId ? " active" : "") + (chat.pinned ? " pinned" : "");
    el.innerHTML = (chat.pinned ? '<span class="conv-pin" aria-hidden="true">★</span>' : '') + '<span class="t"></span><button class="conv-more" type="button" aria-haspopup="menu" aria-label="Opciones de la conversación">⋯</button>';
    el.querySelector(".t").textContent = chat.title==='Nuevo chat'?uiText('Nuevo chat'):(chat.title || uiText("Sin título"));
    el.setAttribute("tabindex", "0");
    el.setAttribute("role", "button");
    el.setAttribute("aria-label", chat.title==='Nuevo chat'?uiText('Nuevo chat'):(chat.title || uiText("Sin título")));
    el.setAttribute("aria-current", String(chat.id === currentId));
    el.onclick = () => openConv(chat.id);
    el.onkeydown = event => {
      if (event.target === el && (event.key === "Enter" || event.key === " ")) {
        event.preventDefault();
        openConv(chat.id);
      }
    };
    const more=el.querySelector('.conv-more');more.setAttribute('aria-label',uiText('Opciones de la conversación'));more.onclick = event => { event.stopPropagation(); showConvMenu(event.currentTarget,chat); };
    if(fresh)entering.push(el);
    return el;
  };
  const groups=new Map(),normal=[];
  for(const chat of active){
    const project=projectNames[projectAssignments[chat.id]];
    if(project){if(!groups.has(project.id))groups.set(project.id,[]);groups.get(project.id).push(chat);}
    else normal.push(chat);
  }
  // Projects live in their own section: one compact row each (chats inside when expanded). With no
  // project the section is just its title and a "+", so it costs a single line.
  const projectsNav=document.getElementById('projectsNav');
  if(projectsNav){
    const openIds=new Set([...projectsNav.querySelectorAll('details[open]')].map(item=>item.dataset.project));
    const projects=Object.values(projectNames).sort((a,b)=>(a.name||'').localeCompare(b.name||''));
    projectsNav.replaceChildren(...projects.map(project=>{
      const chats=groups.get(project.id)||[];
      const item=document.createElement('details');item.className='project-entry';item.dataset.project=project.id;
      item.open=openIds.has(project.id)||chats.some(chat=>chat.id===currentId);
      const head=document.createElement('summary');head.title=project.path;
      head.innerHTML='<svg class="project-folder" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7h7l2 2h9v11H3V7Zm0 0V4h7l2 3"/></svg><span class="project-name"></span><span class="project-count"></span>';
      head.querySelector('.project-name').textContent=project.name;head.querySelector('.project-count').textContent=chats.length||'';
      const add=document.createElement('button');add.type='button';add.className='project-new';add.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>';
      add.title=uiText('Nuevo chat en este proyecto');add.setAttribute('aria-label',add.title);
      add.onclick=event=>{event.preventDefault();event.stopPropagation();startProjectChat(project);};
      const more=document.createElement('button');more.type='button';more.className='conv-project-more';more.textContent='⋯';more.setAttribute('aria-label',uiText('Opciones del proyecto'));more.setAttribute('aria-haspopup','menu');
      more.onclick=event=>{event.preventDefault();event.stopPropagation();showProjectMenu(more,project);};
      head.append(add,more);item.append(head);
      const list=document.createElement('div');list.className='project-chats';
      if(chats.length)list.append(...chats.map(row));
      else{const empty=document.createElement('div');empty.className='history-empty';empty.textContent=uiText('Sin chats');list.append(empty);}
      item.append(list);return item;
    }));
    projectsNav.hidden=!projects.length;
  }
  const listNodes=[];
  const pinned=normal.filter(c=>c.pinned),rest=normal.filter(c=>!c.pinned);
  const addGroup=(label,items)=>{if(!items.length)return;const h=document.createElement('div');h.className='conv-group-title';h.textContent=uiText(label);listNodes.push(h,...items.map(row));};
  if(pinned.length)addGroup('Fijados',pinned);
  if(rest.length){
    const now=new Date(),startToday=new Date(now.getFullYear(),now.getMonth(),now.getDate()).getTime(),dayMs=86400000;
    const buckets=[['Hoy',[]],['Ayer',[]],['Últimos 7 días',[]],['Anteriores',[]]];
    for(const chat of rest){
      const ts=Number(chat.ts)||0;
      if(ts>=startToday)buckets[0][1].push(chat);
      else if(ts>=startToday-dayMs)buckets[1][1].push(chat);
      else if(ts>=startToday-7*dayMs)buckets[2][1].push(chat);
      else buckets[3][1].push(chat);
    }
    const nonEmpty=buckets.filter(([,items])=>items.length);
    if(pinned.length||nonEmpty.length>1){for(const [label,items] of nonEmpty)addGroup(label,items);}
    else listNodes.push(...rest.map(row));
  }
  const typed=(search?.value||'').trim();
  const searching=typed.length>=2&&convContent.query!==typed;
  const contentMatches=typed.length>=2&&convContent.query===typed?convContent.results:[];
  if(searching){
    const h=document.createElement('div');h.className='conv-group-title';h.textContent=uiText('Buscando en el contenido…');listNodes.push(h);
  }else if(contentMatches.length){
    const h=document.createElement('div');h.className='conv-group-title';h.textContent=uiText('Coincidencias en el contenido');listNodes.push(h);
    const seen=new Set();
    for(const match of contentMatches){
      if(!match||!match.id||seen.has(match.id))continue;seen.add(match.id);
      const el=document.createElement('div');el.className='conv conv-content'+(match.id===currentId?' active':'');
      const titleText=match.title==='Nuevo chat'?uiText('Nuevo chat'):(match.title||uiText('Sin título'));
      const title=document.createElement('span');title.className='t';title.textContent=titleText;
      const snippet=document.createElement('span');snippet.className='conv-snippet';snippet.textContent=match.snippet||'';
      el.append(title,snippet);el.tabIndex=0;el.setAttribute('role','button');
      el.setAttribute('aria-label',titleText+(match.snippet?' · '+match.snippet:''));
      el.onclick=()=>openConv(match.id);
      el.onkeydown=event=>{if(event.target===el&&(event.key==='Enter'||event.key===' ')){event.preventDefault();openConv(match.id);}};
      listNodes.push(el);
    }
  }
  box.replaceChildren(...listNodes);
  $("#convCount").textContent = normal.length;
  $("#chatTitle").textContent = temporaryChat ? uiText("Chat temporal") : ((current?.title==='Nuevo chat'?uiText('Nuevo chat'):current?.title) || uiText("Nuevo chat"));
  if (!normal.length && !contentMatches.length && !searching) {
    const empty = document.createElement("div");
    empty.className = "history-empty";
    empty.textContent = uiText(query ? 'Sin coincidencias.' : (archived.length ? "Sin chats activos" : "Sin chats"));
    box.append(empty);
  }
  if (archived.length) {
    const folder = document.createElement("details"), title = document.createElement("summary");
    folder.id = "archivedChats";
    folder.open = Boolean(wasOpen || current?.archived);
    title.textContent = uiText("Archivados") + " · " + archived.length;
    folder.append(title, ...archived.map(row));
    box.append(folder);
  }
  if(convsSeeded&&entering.length)window.VALMotion?.staggerIn?.(entering,{y:6,base:300,each:.024,limit:16});
  // Restored chats are seeded on the first render; only conversations created afterwards animate.
  if(!convsSeeded){for(const chat of convs)seenConvs.add(chat.id);convsSeeded=true;}
  syncWorkspacePath();
}
async function exportConversation(chat){
  if(!chat)return;
  const data={type:'strata-conversation',version:1,conversation:chat};
  const title=(chat.title||'chat').replace(/[^\p{L}\p{N}_-]+/gu,'-').slice(0,70);
  try{await downloadToolDraft('strata-'+title+'.json',JSON.stringify(data,null,2),'application/json');}
  catch(error){note(uiText(typeof error==='string'?error:(error?.message||String(error))));}
}
// Save one conversation to disk even when it is not the open one (the regular save follows the open chat only).
function saveConversation(chat){
  saveConvsLS();
  if(!sessionsReady||!chat||conflictedSessions.has(chat.id))return;
  const body=sessionBody(chat);if(savedSessionBodies.get(chat.id)!==JSON.stringify(body))pendingSessionSaves.set(chat.id,body);
  clearTimeout(sessionTimer);sessionTimer=setTimeout(()=>flushSessionSaves().catch(error=>note(uiText('Guardado pendiente; mantén la pestaña abierta.')+' '+error.message)),250);
}
async function renameConversation(chat){
  if(!chat)return;
  const current=chat.title==='Nuevo chat'?uiText('Nuevo chat'):(chat.title||'');
  const name=await valConfirm({title:'Renombrar conversación',confirm:'Guardar',input:{value:current,label:'Nombre de la conversación',maxLength:120}});
  if(!name||name===current)return;
  chat.title=name;saveConversation(chat);renderConvs();
  if(chat.id===currentId)$('#chatTitle').textContent=name;
}
function pinConversation(chat){
  if(!chat)return;
  if(busy){note(uiText('Espera a que termine la respuesta en curso o detenla.'));return;}
  chat.pinned=!chat.pinned;saveConversation(chat);renderConvs();
  note(uiText(chat.pinned?'Chat fijado.':'Chat desfijado.'));
}
function archiveConversation(chat){
  if(!chat)return;
  if(busy){note(uiText('Espera a que termine la respuesta en curso o detenla.'));return;}
  chat.archived=!chat.archived;saveConversation(chat);renderConvs();
  note(uiText(chat.archived?'Chat archivado.':'Chat restaurado.'));
}
async function removeProject(project){
  if(!project)return;
  if(!await valConfirm({title:'¿Quitar este proyecto de V-Agent?',message:'Los archivos del proyecto no se borran.',confirm:'Quitar'}))return;
  try{
    const data=await requestJSON('/api/projects/remove',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({project_id:project.id})});
    projectAssignments=data.conversations||{};projectNames=Object.fromEntries((data.projects||[]).map(item=>[item.id,item]));
    if(selectedProject?.id===project.id){selectedProject=null;selectedProjectChat=currentId;const btn=document.getElementById('projectBtn');if(btn){btn.querySelector('span').textContent=uiText('Sin proyecto');btn.dataset.selected='false';btn.title=uiText('Carpeta independiente de esta conversación');}}
    renderConvs();document.getElementById('closeProject')?.click();note(uiText('Proyecto quitado.'));
  }catch(error){note(error.message);}
}
function setupConvMenus(){
  const menu=document.createElement('div');menu.id='convMenu';menu.className='agent-small-menu conv-menu';menu.setAttribute('popover','manual');menu.setAttribute('role','menu');
  const icons={pin:'M12 17v5M9 4h6l1 6 3 3H5l3-3 1-6Z',rename:'M4 20h4L19 9l-4-4L4 16v4ZM14 6l4 4',archive:'M4 7h16M5 7v13h14V7M3 3h18v4H3ZM9 12h6',export:'M12 3v12m-4-4 4 4 4-4M5 16v5h14v-5',delete:'M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6m4-6v6'};
  for(const [action,label] of [['pin','Fijar'],['rename','Renombrar'],['archive','Archivar'],['export','Exportar'],['delete','Borrar']]){const button=document.createElement('button');button.type='button';button.dataset.action=action;button.setAttribute('role','menuitem');button.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+icons[action]+'"/></svg><span></span>';button.querySelector('span').textContent=uiText(label);menu.append(button);}
  document.body.append(menu);
  const projectMenu=document.createElement('div');projectMenu.id='projectMenu';projectMenu.className='agent-small-menu conv-menu';projectMenu.setAttribute('popover','manual');projectMenu.setAttribute('role','menu');
  const projectRemove=document.createElement('button');projectRemove.type='button';projectRemove.setAttribute('role','menuitem');projectRemove.textContent=uiText('Quitar proyecto');projectMenu.append(projectRemove);document.body.append(projectMenu);
  document.addEventListener('pointerdown',event=>{for(const id of ['convMenu','projectMenu']){const item=document.getElementById(id);if(item?.matches(':popover-open')&&!event.target.closest('#'+id+',.conv-more,.conv-project-more'))window.VALMotion.hidePopover(item);}});
  document.addEventListener('keydown',event=>{if(event.key!=='Escape')return;for(const id of ['convMenu','projectMenu']){const item=document.getElementById(id);if(item?.matches(':popover-open')){const anchor=item._anchor;window.VALMotion.hidePopover(item,()=>anchor?.focus?.({preventScroll:true}));}}});
  menu.querySelector('[data-action=pin]').onclick=()=>{window.VALMotion.hidePopover(menu);if(convMenuChat)pinConversation(convMenuChat);};
  menu.querySelector('[data-action=delete]').onclick=()=>{window.VALMotion.hidePopover(menu);if(convMenuChat)delConv(convMenuChat.id);};
  menu.querySelector('[data-action=rename]').onclick=()=>{window.VALMotion.hidePopover(menu);if(convMenuChat)renameConversation(convMenuChat);};
  menu.querySelector('[data-action=archive]').onclick=()=>{window.VALMotion.hidePopover(menu);if(convMenuChat)archiveConversation(convMenuChat);};
  menu.querySelector('[data-action=export]').onclick=()=>{window.VALMotion.hidePopover(menu);if(convMenuChat)exportConversation(convMenuChat);};
  projectRemove.onclick=()=>{window.VALMotion.hidePopover(projectMenu);if(projectMenuProject)removeProject(projectMenuProject);};
  return {menu,projectMenu,projectRemove};
}
let convMenuChat=null,projectMenuProject=null,chatTrail=[],chatTrailCursor=-1;
function syncChatTrail(){
  const back=document.getElementById('chatBack'),forward=document.getElementById('chatForward');
  if(back)back.disabled=chatTrailCursor<=0;
  if(forward)forward.disabled=chatTrailCursor<0||chatTrailCursor>=chatTrail.length-1;
}
async function navigateChat(step){
  const next=chatTrailCursor+step;
  if(next<0||next>=chatTrail.length)return;
  const opened=await openConv(chatTrail[next],false);
  if(opened)chatTrailCursor=next;
  syncChatTrail();
}
function showConvMenu(anchor,chat){
  const menu=document.getElementById('convMenu');if(!menu)return;
  if(menu.matches(':popover-open')&&menu.dataset.motionClosing!=='true'&&menu._anchor===anchor){window.VALMotion.hidePopover(menu);return;}
  if(menu.matches(':popover-open'))window.VALMotion.hidePopover(menu,()=>{},true);
  convMenuChat=chat;menu._anchor=anchor;
  const pin=menu.querySelector('[data-action=pin]');if(pin)pin.querySelector('span').textContent=uiText(chat.pinned?'Desfijar':'Fijar');
  const archive=menu.querySelector('[data-action=archive]');if(archive)archive.querySelector('span').textContent=uiText(chat.archived?'Restaurar':'Archivar');
  showAgentMenu(menu,anchor);
}
async function startProjectChat(project){
  if(busy){note(uiText('Espera a que termine la respuesta para abrir otra conversación.'));return;}
  if(!await confirmLeaveTemporary())return;
  leaveTemporary();
  newConv(true);window.__chooseProject?.({project_id:project.id});
}
function showProjectMenu(anchor,project){
  const menu=document.getElementById('projectMenu');if(!menu)return;
  if(menu.matches(':popover-open')&&menu.dataset.motionClosing!=='true'&&menu._anchor===anchor){window.VALMotion.hidePopover(menu);return;}
  if(menu.matches(':popover-open'))window.VALMotion.hidePopover(menu,()=>{},true);
  projectMenuProject=project;menu._anchor=anchor;
  showAgentMenu(menu,anchor);
}
async function openConv(id,remember=true) {
  if (busy) { note(uiText("Espera a que termine la respuesta para cambiar de conversación.")); return false; }
  if (!await confirmLeaveTemporary()) return false;
  if(conflictedSessions.has(id)){try{const data=await requestJSON('/api/v1/sessions');const saved=data.sessions.find(c=>c.id===id);if(!saved)throw new Error('El chat ya no está disponible.');const idx=convs.findIndex(c=>c.id===id);if(idx>=0)convs[idx]=saved;else convs.unshift(saved);savedSessionBodies.set(id,JSON.stringify(sessionBody(saved)));conflictedSessions.delete(id);}catch(error){note(error.message);return false;}}
  const c = convs.find((x) => x.id === id); if (!c) return false;
  leaveTemporary();
  setSidebar(false); attachments = []; renderAttachments();
  if(remember&&chatTrail[chatTrailCursor]!==id){chatTrail=chatTrail.slice(0,chatTrailCursor+1);chatTrail.push(id);chatTrailCursor=chatTrail.length-1;syncChatTrail();}
  currentId = id; messages = JSON.parse(JSON.stringify(c.messages || []));
  renderChat(); renderConvs();syncProjectButton();syncTemporaryBadge();
  window.VALSystemPrompts?.syncForConversation?.(c);
  window.VALGoalWindow?.refresh?.(); window.VALPlanWindow?.refresh?.();
  return true;
}
async function delConv(id) {
  if (busy) { note(uiText("Espera a que termine la respuesta para borrar una conversación.")); return; }
  if (!await valConfirm({title:'¿Borrar esta conversación?',message:'Se eliminará de este equipo y no se puede deshacer. Si solo quieres ocultarla, usa Archivar.',confirm:'Borrar',danger:true})) return;
  if(sessionsReady){try{await flushSessionSaves();const chat=convs.find(c=>c.id===id);if(chat){await requestJSON('/api/v1/sessions/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,revision:chat.revision??0})});deletedSessionIds.add(id);}}catch(error){note(error.message);return;}}
  pendingSessionSaves.delete(id);savedSessionBodies.delete(id);inFlightSessionSaves.delete(id);
  convs = convs.filter((c) => c.id !== id);delete projectAssignments[id];
  if(currentId===id){chatTrail=[];chatTrailCursor=-1;syncChatTrail();selectedProject=null;selectedProjectChat=null;}
  else if(chatTrail.includes(id)){const kept=[],cur=chatTrail[chatTrailCursor];for(const item of chatTrail)if(item!==id)kept.push(item);chatTrail=kept;chatTrailCursor=cur?kept.lastIndexOf(cur):kept.length-1;syncChatTrail();}
  if (currentId === id) { currentId = null; messages = []; $("#chat").innerHTML = ""; syncProjectButton(); window.VALSystemPrompts?.syncForConversation?.(null); window.VALGoalWindow?.refresh?.(); window.VALPlanWindow?.refresh?.(); }
  saveConvsLS(); renderConvs(); renderChat();
}
async function newConv(skipConfirm=false) {
  if (busy) { note(uiText("Espera a que termine la respuesta para abrir otra conversación.")); return; }
  if (!skipConfirm && !await confirmLeaveTemporary()) return;
  leaveTemporary();
  currentId = null; messages = []; attachments = []; renderAttachments();selectedProject=null;selectedProjectChat=null;
  chatTrail=[];chatTrailCursor=-1;syncChatTrail();
  const project=$('#projectBtn');if(project){project.querySelector('span').textContent=uiText('Sin proyecto');project.dataset.selected='false';project.title=uiText('Carpeta independiente de esta conversación');}
  if(pcAccess.mode==='sandbox')$('#accessStatus').textContent=uiText('Archivos limitados a la carpeta de este chat. Comandos bloqueados.');
  renderChat(); renderConvs();syncProjectButton();syncTemporaryBadge();
  window.VALSystemPrompts?.syncForConversation?.(null);
  window.VALGoalWindow?.refresh?.(); window.VALPlanWindow?.refresh?.();
  $("#input").value = ""; resizeInput(); setSidebar(false); $("#input").focus();
}
async function newTempConv() {
  if (busy) { note(uiText("Espera a que termine la respuesta para abrir otra conversación.")); return; }
  // The button is a switch: pressed again it leaves the temporary chat (it used to open another temporary one,
  // so nothing seemed to change).
  if (temporaryChat) { await newConv(); return; }
  if (!await confirmLeaveTemporary()) return;
  leaveTemporary();
  temporaryChat = true; temporaryId = 'tmp-' + crypto.randomUUID();
  currentId = null; messages = []; attachments = []; renderAttachments();selectedProject=null;selectedProjectChat=null;
  chatTrail=[];chatTrailCursor=-1;syncChatTrail();
  const project=$('#projectBtn');if(project){project.querySelector('span').textContent=uiText('Sin proyecto');project.dataset.selected='false';project.title=uiText('Carpeta independiente de esta conversación');}
  renderChat(); renderConvs();syncProjectButton();syncTemporaryBadge();
  window.VALSystemPrompts?.syncForConversation?.(null);
  window.VALGoalWindow?.refresh?.(); window.VALPlanWindow?.refresh?.();
  $("#input").value = ""; resizeInput(); setSidebar(false); $("#input").focus();
  // The banner above the composer says it (a toast repeated it and then went away).
}
function applySidebarCollapsed(value){
  const collapsed=Boolean(value);document.body.classList.toggle('sidebar-collapsed',collapsed);
  try{localStorage.setItem('valSidebarCollapsed',collapsed?'1':'0');}catch{}
  const toggle=document.getElementById('sidebarToggle');if(toggle){toggle.setAttribute('aria-label',uiText(collapsed?'Mostrar barra lateral':'Ocultar barra lateral'));toggle.title='';}
}
function setupSidebarChrome(){
  const toggle=document.getElementById('sidebarToggle'),reopen=document.getElementById('sidebarReopen');
  toggle?.addEventListener('click',()=>applySidebarCollapsed(true));
  reopen?.addEventListener('click',()=>applySidebarCollapsed(false));
  document.getElementById('chatBack')?.addEventListener('click',()=>navigateChat(-1));
  document.getElementById('chatForward')?.addEventListener('click',()=>navigateChat(1));
  try{applySidebarCollapsed(localStorage.getItem('valSidebarCollapsed')==='1');}catch{applySidebarCollapsed(false);}
  syncChatTrail();
  const resizer=document.getElementById('sidebarResizer'),sidebar=document.getElementById('sidebar');
  if(resizer&&sidebar){
    let startX=0,startWidth=0,dragging=false,lastWidth=0,resizeRaf=0;
    const widthAt=(event)=>Math.max(200,Math.min(340,Math.round(startWidth+event.clientX-startX)));
    const flushWidth=()=>{resizeRaf=0;document.documentElement.style.setProperty('--sidebar-width',lastWidth+'px');};
    const stop=()=>{
      if(!dragging)return;
      dragging=false;
      if(resizeRaf){cancelAnimationFrame(resizeRaf);resizeRaf=0;flushWidth();}
      resizer.classList.remove('dragging');
      document.body.classList.remove('sidebar-resizing');
      document.body.style.cursor='';document.body.style.userSelect='';
      TH[TH.mode].sidebarWidth=lastWidth;
      const range=document.getElementById('t_sidebarWidth');if(range)range.value=lastWidth;
      applyTheme();
      window.dispatchEvent(new CustomEvent('val:sidebar-resize-settled'));
    };
    resizer.addEventListener('pointerdown',event=>{
      if(bodyClassCollapsed())return;
      event.preventDefault();
      startX=event.clientX;startWidth=sidebar.getBoundingClientRect().width;lastWidth=startWidth;dragging=true;
      resizer.classList.add('dragging');
      document.body.classList.add('sidebar-resizing');
      resizer.setPointerCapture(event.pointerId);
      document.body.style.cursor='col-resize';document.body.style.userSelect='none';
    });
    resizer.addEventListener('pointermove',event=>{
      if(!dragging)return;
      const next=widthAt(event);
      if(next===lastWidth)return;
      lastWidth=next;
      if(!resizeRaf)resizeRaf=requestAnimationFrame(flushWidth);
    });
    resizer.addEventListener('pointerup',stop);resizer.addEventListener('pointercancel',stop);
    resizer.addEventListener('dblclick',()=>{lastWidth=246;document.documentElement.style.setProperty('--sidebar-width','246px');TH[TH.mode].sidebarWidth=246;applyTheme();window.dispatchEvent(new CustomEvent('val:sidebar-resize-settled'));});
    resizer.addEventListener('keydown',event=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();let width=TH[TH.mode].sidebarWidth||246;if(event.key==='ArrowLeft')width-=8;else if(event.key==='ArrowRight')width+=8;else if(event.key==='Home')width=200;else width=340;width=Math.max(200,Math.min(340,width));document.documentElement.style.setProperty('--sidebar-width',width+'px');TH[TH.mode].sidebarWidth=width;applyTheme();window.dispatchEvent(new CustomEvent('val:sidebar-resize-settled'));});
  }
  const widthRow=document.getElementById('t_sidebarWidth');if(widthRow)widthRow.closest('.row')?.setAttribute('hidden','hidden');
}
function bodyClassCollapsed(){return document.body.classList.contains('sidebar-collapsed');}
function persistConv() {
  if (!messages.length) return;
  if (temporaryChat) { syncTemporaryBadge(); return; }
  const firstUser = messages.find((m) => m.role === "user");
  const title = (firstUser ? userMessageRawText(firstUser) : "Conversación").replace(/\[Adjuntos\][\s\S]*/, "").slice(0, 48) || "Conversación";
  if (!currentId) { currentId = crypto.randomUUID(); window.VALGoalWindow?.refresh?.(); window.VALPlanWindow?.refresh?.(); }
  // A new chat, or a temporary one being saved under its own identifier: either way it is not listed yet.
  if (!convs.some((x) => x.id === currentId)) convs.push({ id: currentId, title, ts: Date.now(), messages: [] });
  const c = convs.find((x) => x.id === currentId);
  if (c) {
    if(c.title==='Nuevo chat')c.title=title;
    c.messages = JSON.parse(JSON.stringify(messages));
    c.ts = Date.now();
    if(messages.at(-1)?.run_id)c.last_run=messages.at(-1).run_id;
    const spId=window.VALSystemPrompts?.activeId?.()||'';
    if(spId)c.system_prompt_id=spId; else delete c.system_prompt_id;
  }
  saveConvsLS(); renderConvs();
}
// The banner, the toggle's name and the chat title are written here, and #chatwrap is not one of the
// translator's observed roots: write them again whenever the language changes.
window.VALI18n?.onChange?.(syncTemporaryBadge);
