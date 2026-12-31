let sessionsReady=false,sessionFlush=null,sessionTimer=null;
const pendingSessionSaves=new Map(),savedSessionBodies=new Map(),conflictedSessions=new Set();
const inFlightSessionSaves=new Set(),deletedSessionIds=new Set();
function sessionBody(chat){const value=structuredClone(chat);delete value.revision;return value;}
function queueSessionSaves(){
  if(!sessionsReady)return;
  // Every edit here belongs to the selected chat. Do not clone the entire archive.
  for(const chat of currentId?[selectedConversation()].filter(Boolean):[]){
    if(conflictedSessions.has(chat.id))continue;
    const text=JSON.stringify(sessionBody(chat));
    if(savedSessionBodies.get(chat.id)!==text)pendingSessionSaves.set(chat.id,sessionBody(chat));
  }
  clearTimeout(sessionTimer);sessionTimer=setTimeout(()=>flushSessionSaves().catch(error=>note('Guardado pendiente; mantén la pestaña abierta. '+error.message)),250);
}
async function flushSessionSaves(){
  clearTimeout(sessionTimer);
  if(sessionFlush){await sessionFlush;if(pendingSessionSaves.size)return flushSessionSaves();return;}
  sessionFlush=(async()=>{
    while(pendingSessionSaves.size){
      const [id,body]=pendingSessionSaves.entries().next().value;pendingSessionSaves.delete(id);
      const local=convs.find(c=>c.id===id);if(!local)continue;
      inFlightSessionSaves.add(id);
      try{
        const result=await requestJSON('/api/v1/sessions/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session:body,revision:local.revision??0})});
        local.revision=result.session.revision;savedSessionBodies.set(id,JSON.stringify(body));
      }catch(error){if(error.status===409){conflictedSessions.add(id);note(error.message);continue;}if(!pendingSessionSaves.has(id))pendingSessionSaves.set(id,body);throw error;}
      finally{inFlightSessionSaves.delete(id);}
    }
  })();
  try{await sessionFlush;}
  catch(error){
    // A newer edit may have arrived while the failed request was in flight. It stays in pending,
    // but the old timer chain died with this error; keep retrying until pending is empty.
    if(error.status!==409&&pendingSessionSaves.size){clearTimeout(sessionTimer);sessionTimer=setTimeout(()=>flushSessionSaves().catch(()=>{}),4000);}
    throw error;
  }
  finally{sessionFlush=null;}
}
$('#exportSessions').onclick=async()=>{try{await flushSessionSaves();const data=await requestJSON('/api/v1/sessions');await downloadToolDraft('strata-historial.json',JSON.stringify({version:1,sessions:data.sessions},null,2),'application/json');}catch(error){note(error?.message||String(error));}};
$('#importSessions').onclick=()=>$('#sessionsFile').click();
$('#sessionsFile').onchange=async event=>{const file=event.target.files[0];if(!file)return;if(busy){note(uiText('Espera a que termine la respuesta en curso o detenla.'));event.target.value='';return;}try{await flushSessionSaves();const value=JSON.parse(await file.text());if(!value||typeof value!=='object')throw new Error(uiText('El archivo no tiene conversaciones válidas.'));const sessions=Array.isArray(value)?value:value.sessions||[value.conversation||value];const result=await requestJSON('/api/v1/sessions/import',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({sessions})});await applyImportedSessions(result);note(result.errors?.length?'Importación parcial; la copia original se conserva en disco.':'Historial importado sin sobrescribir conversaciones existentes.');}catch(error){note(error.message);}finally{event.target.value='';}};

async function applyImportedSessions(result){
  convs=result.sessions;
  savedSessionBodies.clear();
  for(const chat of convs)savedSessionBodies.set(chat.id,JSON.stringify(sessionBody(chat)));
  pendingSessionSaves.clear();inFlightSessionSaves.clear();conflictedSessions.clear();
  deletedSessionIds.clear();clearTimeout(sessionTimer);sessionsReady=true;
  const current=!temporaryChat&&currentId?convs.find(c=>c.id===currentId):null;
  if(current){
    messages=JSON.parse(JSON.stringify(current.messages||[]));
    renderChat();window.VALSystemPrompts?.syncForConversation?.(current);
  }else await newConv(true);
  saveConvsLS();renderConvs();
}

async function restoreLocalSessions(){
  try{
    const localCopy=structuredClone(convs);if(localCopy.length&&!readStorage('strataBrowserBackupV1',null))writeStorage('strataBrowserBackupV1',localCopy);
    let data=await requestJSON('/api/v1/sessions');
    const migrationKey='strataDiskSessionMigrationV1';
    if(localCopy.length&&!readStorage(migrationKey,false)){
      data=await requestJSON('/api/v1/sessions/import',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({sessions:localCopy})});
      if(data.errors?.length){note('Algunos chats no se importaron. La copia del navegador se conserva.');}
      else writeStorage(migrationKey,true);
    }
    // A previous start could not reach the store: saveConvsLS() kept that session's edits in the
    // browser copy. On the next healthy start recover only safely mergeable chats: new local chats,
    // or edits whose server revision has not moved. Never overwrite a newer server revision.
    if(readStorage('strataSessionsPendingV1',false)){
      if(localCopy.length){
        const byId=new Map((data.sessions||[]).map(chat=>[chat.id,chat]));let saved=false;
        for(const localChat of localCopy){
          const server=byId.get(localChat.id);
          const sameRevision=server&&Number(localChat.revision||0)===Number(server.revision||0);
          const localOnly=!server&&!(localChat.revision>0);
          if(!localOnly&&!(sameRevision&&JSON.stringify(sessionBody(localChat))!==JSON.stringify(sessionBody(server))))continue;
          try{
            await requestJSON('/api/v1/sessions/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session:sessionBody(localChat),revision:localChat.revision??0})});
            saved=true;
          }catch(error){if(error.status===409)conflictedSessions.add(localChat.id);else throw error;}
        }
        if(saved)data=await requestJSON('/api/v1/sessions');
      }
      writeStorage('strataSessionsPendingV1',false);
    }
    convs=data.sessions||[];
    for(const chat of convs)savedSessionBodies.set(chat.id,JSON.stringify(sessionBody(chat)));
    sessionsReady=true;
  }catch(error){note('No se pudo abrir el historial del disco. Se conserva la copia del navegador.');}
}
addEventListener('pagehide',()=>{
  if(!sessionsReady)return;
  for(const [id,body] of pendingSessionSaves){const chat=convs.find(c=>c.id===id);if(chat)navigator.sendBeacon('/api/v1/sessions/save',new Blob([JSON.stringify({session:body,revision:chat.revision??0})],{type:'application/json'}));}
});
async function refreshBackgroundSessions(targetIds){
  if(!sessionsReady)return;
  try{
    const ids=new Set((targetIds||[]).filter(Boolean));
    const data=await requestJSON('/api/v1/sessions',{cache:'no-store'});
    let changed=false;
    for(const serverChat of (data.sessions||[])){
      if(!ids.has(serverChat.id)&&!String(serverChat.id||'').startsWith('task-'))continue;
      if(pendingSessionSaves.has(serverChat.id)||inFlightSessionSaves.has(serverChat.id)||deletedSessionIds.has(serverChat.id))continue;
      const localBefore=convs.find(c=>c.id===serverChat.id);
      if(localBefore&&Number(localBefore.revision||0)>Number(serverChat.revision||0))continue;   // an old snapshot
      const bodyText=JSON.stringify(sessionBody(serverChat));
      if(savedSessionBodies.get(serverChat.id)===bodyText){
        const local=convs.find(c=>c.id===serverChat.id);
        if(local&&local.revision===serverChat.revision)continue;
      }
      const idx=convs.findIndex(c=>c.id===serverChat.id);
      if(idx>=0)convs[idx]=serverChat;else convs.unshift(serverChat);
      savedSessionBodies.set(serverChat.id,bodyText);
      conflictedSessions.delete(serverChat.id);
      changed=true;
      if(currentId===serverChat.id&&!busy){messages=JSON.parse(JSON.stringify(serverChat.messages||[]));renderChat();}
    }
    if(changed){saveConvsLS();renderConvs();}
  }catch{}
}
window.refreshBackgroundSessions=refreshBackgroundSessions;

let workspaceReconcileBusy=false;
async function reconcileDeletedWorkspaces(){
  if(!sessionsReady||busy||workspaceReconcileBusy)return false;
  workspaceReconcileBusy=true;
  try{
    // The core removes chats whose sandbox folder disappeared and answers only the live ids.
    const data=await requestJSON('/api/v1/sessions/status',{cache:'no-store'});
    const server=new Set(data.ids||[]);
    const missing=convs.filter(chat=>!server.has(chat.id)&&savedSessionBodies.has(chat.id)
      &&!pendingSessionSaves.has(chat.id)&&!inFlightSessionSaves.has(chat.id)).map(chat=>chat.id);
    if(!missing.length)return false;
    const currentRemoved=!!currentId&&missing.includes(currentId);
    for(const id of missing)dropLocalConversation(id);
    if(currentRemoved)note(uiText('La carpeta de este chat ya no existe; la conversación se eliminó.'));
    saveConvsLS();renderConvs();
    return true;
  }catch{return false;}
  finally{workspaceReconcileBusy=false;}
}
window.reconcileDeletedWorkspaces=reconcileDeletedWorkspaces;
