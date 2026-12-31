/* ---------- adjuntos ---------- */
function renderAttachments() {
  const box = $("#attachments"); box.innerHTML = "";
  attachments.forEach((a, i) => {
    const c = document.createElement("span");
    c.className = "chip" + (a.image ? " has-thumb" : "");
    if (a.image && /^data:image\/(png|jpeg|webp);base64,/i.test(a.image)) {
      const img = document.createElement("img");
      img.className = "chip-thumb";
      img.src = a.image;
      img.alt = a.name || "";
      c.appendChild(img);
    }
    const label = document.createElement("span");
    label.textContent = (a.image ? "" : "📄 ") + a.name;
    const rm = document.createElement("button");
    rm.type = "button";
    rm.textContent = "×";
    rm.title = uiText("Quitar");
    rm.onclick = () => { attachments.splice(i, 1); renderAttachments(); };
    c.append(label, rm);
    box.appendChild(c);
  });
  // Conversations call renderAttachments before this script's top-level constants exist (TDZ).
  try { if (typeof syncSendButton === 'function') syncSendButton(); }
  catch (error) { if (!(error instanceof ReferenceError)) throw error; }
}
$("#attach").onclick = () => $("#file").click();
const TEXT_ATTACHMENT_EXT = /\.(txt|md|markdown|csv|tsv|json|ya?ml|toml|ini|cfg|conf|log|xml|html?|xhtml|css|js|mjs|cjs|jsx|ts|tsx|py|java|c|cc|cpp|h|hpp|cs|go|rs|rb|php|sh|bash|ps1|bat|cmd|sql|srt|vtt|tex|env|gitignore|dockerfile)$/i;
const IMAGE_ATTACHMENT_NAME = /\.(png|jpe?g|webp|gif|bmp|tiff?|svg)$/i;
async function extractAttachmentOnServer(f){
  const data=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result||'').split(',').pop()||'');reader.onerror=()=>reject(reader.error||new Error(uiText('No se pudo leer el archivo.')));reader.readAsDataURL(f);});
  const result=await requestJSON('/api/attachments/extract',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:f.name,type:f.type||'',data})});
  if(!result||typeof result.text!=='string')throw new Error(uiText('No se pudo leer el archivo adjunto.'));
  return result.text;
}
// One path for the + button, pasted files/screenshots and files dropped on the composer.
let attachmentReads=0;
async function addFiles(files) {
const startChat=activeChatId(),startAttachments=attachments;
  attachmentReads++;
  try{
    for (const f of files) {
 if(activeChatId()!==startChat||attachments!==startAttachments) break;
      try {
        let item;
        if(/^image\//i.test(f.type||'')||IMAGE_ATTACHMENT_NAME.test(f.name||'')){
          const data=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=()=>reject(reader.error||new Error(uiText('No se pudo leer el archivo.')));reader.readAsDataURL(f);});
          item={name:f.name,image:data};
        } else {
          const content=await extractAttachmentOnServer(f);
          item={name:f.name,content,...(TEXT_ATTACHMENT_EXT.test(f.name||'')?{}:{extracted:true})};
        }
        if(activeChatId()!==startChat||attachments!==startAttachments) break;
 attachments.push(item);
      } catch(error) { note("«"+f.name+"»: "+uiText(error?.message||"No se pudo leer el archivo.")); }
    }
  } finally { attachmentReads=Math.max(0,attachmentReads-1); renderAttachments(); }
}
$("#file").onchange = async (e) => { try { await addFiles([...e.target.files]); } catch(error) { note(uiText(error?.message||String(error))); } finally { e.target.value = ""; } };
// Ctrl+V of a screenshot or copied file attaches it; plain text keeps pasting as text.
$("#input").addEventListener("paste", event => {
  const files = [...(event.clipboardData?.files || [])];
  if (!files.length) return;
  // Files are a draft: attaching never interrupts generation. They travel with this turn or the queued next one.
  const text = event.clipboardData?.getData?.('text/plain') || '';
  if (!text) event.preventDefault();
  addFiles(files).catch(error => note(uiText(error?.message||String(error))));
});
(function acceptDroppedFiles() {
  const box = $("#composerBox"); if (!box) return;
  const hasFiles = event => [...(event.dataTransfer?.types || [])].includes("Files");
  box.addEventListener("dragover", event => { if (!hasFiles(event)) return; event.preventDefault(); box.classList.add("drop-ready"); });
  box.addEventListener("dragleave", event => { if (!box.contains(event.relatedTarget)) box.classList.remove("drop-ready"); });
  box.addEventListener("drop", event => { box.classList.remove("drop-ready"); if (!hasFiles(event)) return; event.preventDefault(); addFiles([...event.dataTransfer.files]).catch(error => note(uiText(error?.message||String(error)))); });
})();

/* ---------- enviar ---------- */

let loadedModel=null,modelStateKnown=false,modelStateRevision=0,modelNames={};
function setLoadedModel(id,known=true,capacity=null){
  const changed=loadedModel!==(id||null)||modelStateKnown!==known;
  const previousCapacity=contextCapacity;
  if(changed || capacity!==null) contextCapacity=id?capacity:null;
  loadedModel=id||null;
  modelStateKnown=known;
  if(changed&&!engineBusy)$('#modelStatus').textContent='';
  $('#loadedTxt').textContent=known?(loadedModel?(modelNames[loadedModel]||loadedModel):uiText('Ninguno')):uiText('Comprobando…');
  if(loadedModel)window.hideModelPromptStrip?.();
  updateControls();
  syncContextMeter();
  // The model window then shows the context the engine really runs with.
  if((changed||contextCapacity!==previousCapacity)&&typeof syncContextSelection==='function')syncContextSelection();
}
// A local load still preparing (or one left over) never blocks a provider model: nothing is prepared for it.
// A local model in memory blocks engine/app updates; a provider (API) model is only a selection.
function localModelLoaded(){return !!loadedModel&&activeEngine!=='api';}
function localPreparing(){return !!preparationState?.active&&activeEngine!=='api';}
// A model is being loaded, or the engine is starting, stopping or updating: typing stays possible, sending does not.
function modelLoading(){return engineBusy||localPreparing();}
// A click that cannot act now says why (and returns true) instead of doing nothing.
function refuseWhileBusy(){const why=busy?'Espera a que termine la respuesta en curso o detenla.':engineBusy?'Espera a que termine la operación del motor.':localPreparing()?'Espera a que termine la carga del modelo.':'';if(why)note(why);return !!why;}
function modelIsReady(){return !localPreparing()&&modelStateKnown&&engineOnline===true&&loadedModel&&loadedModel===$('#model').value;}
function requireModelForChat(){if(modelIsReady())return true;if(!loadedModel&&$('#model')?.value&&typeof window.openModelPromptDialog==='function'){window.openModelPromptDialog();return false;}note(loadedModel?'Expulsa el modelo en memoria y carga el seleccionado en Motor.':'Selecciona un modelo y pulsa Cargar modelo en Motor.');if(!document.querySelector('dialog[open]'))setChatControls('model');return false;}
const SEND_ICON='<svg class="ico-send" viewBox="0 0 24 24" aria-hidden="true"><g class="ico-arrow"><path d="M12 18.6V5.8"/><path d="M6.8 10.8 12 5.5l5.2 5.3"/></g></svg>';
const STOP_ICON='<svg class="ico-stop" viewBox="0 0 24 24" aria-hidden="true"><rect class="ico-sq" x="6.5" y="6.5" width="11" height="11" rx="3" fill="currentColor" stroke="none"/></svg>';
function syncSendButton(){
  const send=$('#send');if(!send)return;
  // A draft with files (even with no text) is a message to queue while a reply is running.
  const draft=!!($('#input').value.trim()||(typeof attachments!=='undefined'&&attachments.length));
  const queue=!!(busy&&draft);
  const action=queue?'queue':busy?'stop':'send';
  if(send.dataset.action===action)return;
  send.dataset.action=action;
  send.setAttribute('aria-label',uiText(queue||!busy?'Enviar mensaje':'Detener respuesta'));
  send.innerHTML=action==='stop'?STOP_ICON:SEND_ICON;
}
function updateControls() {
  const loading=modelLoading();
  const blocked=loading||accessChanging||draftSaving;
  if($('#kvCache'))$('#kvCache').disabled=busy||blocked||!(modelKV[$('#model').value]?.options?.length);
  // Attaching stays possible during a reply: the draft is queued for the next turn (the queued
  // message carries its files). Only loading/changing access/draft-saving still block it.
  for(const id of ['attach','file'])$('#'+id).disabled=blocked||accessChanging;
  for(const id of ['model','effort','refreshModels','addModel','engineToggle','workProfile','p_rounds','mcpReconnect','pcAccess'])$('#'+id).disabled=busy||blocked||accessChanging;
  // Typing stays possible during a reply (Enter or Send queues the message) and while a model loads or the engine works
  // (Enter then says why it cannot send yet): the composer is not locked, only sending is.
  $('#input').disabled=accessChanging||draftSaving;
  $('#draftSource').disabled=$('#draftBrowse').disabled=busy||blocked||!$('#model').value;
  if($('#draftBrowseFolder'))$('#draftBrowseFolder').disabled=busy||blocked||!$('#model').value;
  $('#draftTokens').disabled=busy||blocked||!$('#draftSource').value;
  // Pending draft/context/load changes apply from the pinned banner under the window title.
  $('#draftReload').disabled=true;
  $('#draftReload').hidden=true;
  $('#ctxInput').disabled=$('#ctxApply').disabled=busy||blocked||accessChanging||!$('#model').value;
  $('#ctxApply').hidden=true;
  $('#f_shell').disabled=busy||blocked||accessChanging||!modeAllowsFunc('shell')||!funcAccessReady('shell');
  $('#f_console').disabled=busy||blocked||accessChanging||!modeAllowsFunc('console')||!funcAccessReady('console');
  $('#resetComposerLayout').disabled=busy||blocked;renderComposerEditor();
  // Without a loaded model the button stays usable: sending then shows "No model loaded" with Load / Choose
  // another (requireModelForChat). Disabled, it did nothing at all and only Enter showed the way.
  $('#send').disabled=blocked||!!activeGeneration?.stopped;
  $('#send').title=loading?uiText('Espera a que termine la carga del modelo.'):'';
  $('#send').classList.toggle('needs-model',!busy&&!modelIsReady());
  $('#workProfile').disabled=busy||blocked||!profilesReady;
  $('#load').disabled=busy||blocked||!modelStateKnown||!$('#model').value||!!loadedModel;
  $('#load').title=loadedModel?uiText('Expulsa primero el modelo en memoria.'):uiText('Cargar el modelo seleccionado');
  $('#unload').disabled=blocked||!modelStateKnown||!loadedModel||engineOnline===false;
  $('#unload').title=busy?uiText('Detener la respuesta y expulsar el modelo'):uiText('Expulsar el modelo y liberar su memoria');
  for(const id of ['engineToggle'])$('#'+id).disabled=busy||blocked||engineOnline===null;
  const compactBtn=$('#ctxCompact'),compactBox=$('#contextCompactBox');
  if(compactBox)compactBox.hidden=false;
  if(compactBtn)compactBtn.disabled=busy||blocked||accessChanging||!modelIsReady()||messages.length<2;
  syncComposerLabels();syncPreparationView();
  // Busy/loading disables the agent-mode segments immediately (they refused clicks silently otherwise).
  // Early startup calls updateControls before agent-modes.js initializes its constants (TDZ ReferenceError).
  try{if(typeof syncAgentModeSeat==='function')syncAgentModeSeat();}catch(error){if(!(error instanceof ReferenceError))throw error;}
  syncEngineCapabilities();if($('#modelFilter'))$('#modelFilter').disabled=busy||blocked||!modelCatalog.length;
  syncSendButton();
  // The reload banner's button is disabled while busy; unlike the other controls its state is not
  // derived from updateControls itself, so resync it here after every busy/engineBusy transition.
  window.syncModelReloadBanners?.();
  window.syncBrowserIncognito?.();
}
function updatePreparation(state){
  let changed=false;
  if(state&&typeof state==='object'){
    if(loadingModelId&&state.model&&state.model!==loadingModelId)return;
    if(state.request_id&&state.request_id===preparationState?.request_id&&(state.revision||0)<(preparationState.revision||0))return;
    if(state.started_at&&preparationState?.started_at&&state.started_at<preparationState.started_at)return;
    const prev=preparationState;
    changed=!prev||prev.active!==state.active||prev.stage!==state.stage||prev.percent!==state.percent||prev.cancel_requested!==state.cancel_requested||prev.request_id!==state.request_id||prev.model!==state.model||prev.message!==state.message||prev.done_bytes!==state.done_bytes||prev.total_bytes!==state.total_bytes;
    preparationState=state;
  }
  if(!changed)return;
  updateControls();if(preparationState?.active)schedulePreparationPoll();
}
function syncPreparationView(){
  const active=!!preparationState?.active||!!loadingModelId,view=$('#modelPreparation');view.hidden=!active;if(!active)return;
  const state=preparationState,reading=state?.stage==='reading'&&!state.cancel_requested;
  const loadingName=state?.model?(modelNames[state.model]||String(state.model).split('--').pop()):'';
  $('#preparationLabel').title=loadingName;
  $('#preparationLabel').textContent=(loadingName&&!state?.cancel_requested?loadingName+' · ':'')+(state?.cancel_requested?uiText('Cancelando la carga…'):reading?uiText('Leyendo pesos')+' · '+Math.round(state.percent||0)+' %':state?.active?(state.message?uiText(state.message):uiText('Preparando modelo…')):state?.stage==='cancelled'?uiText('Carga cancelada.'):uiText('Preparando carga…'));
  const amount=[];
  if(state?.total_bytes&&reading)amount.push(uiDecimal((state.done_bytes||0)/2**30)+' / '+uiDecimal(state.total_bytes/2**30)+' GB');
  if(state?.started_at)amount.push(Math.max(0,Math.floor(Date.now()/1000-state.started_at))+' s');
  $('#preparationAmount').textContent=amount.join(' · ');
  const progress=$('#preparationProgress');if(reading){progress.value=state.percent||0;progress.setAttribute('aria-valuetext',Math.round(state.percent||0)+' '+uiText('% de los pesos leídos'));}else{progress.removeAttribute('value');progress.setAttribute('aria-valuetext',uiText(state?.message||'Preparando motor'));}
  $('#cancelModelLoad').disabled=!state?.active||!state.request_id||!!state.cancel_requested;
  $('#cancelModelLoad').textContent=state?.cancel_requested?uiText('Cancelando…'):uiText('Cancelar carga');
}
async function cancelModelLoad(){
  const state=preparationState;if(!state?.active||!state.request_id||state.cancel_requested)return;
  $('#cancelModelLoad').disabled=true;
  try{
    const result=await requestJSON('/api/load/cancel',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({request_id:state.request_id}),signal:AbortSignal.timeout(5000)});
    updatePreparation(result);schedulePreparationPoll();
  }catch(error){note('No se pudo cancelar: '+error.message);await pollPreparation();}
}
$('#cancelModelLoad').onclick=cancelModelLoad;
function schedulePreparationPoll(){if(!preparationTimer&&!preparationPending)preparationTimer=setTimeout(pollPreparation,400);}
async function pollPreparation(){
  clearTimeout(preparationTimer);preparationTimer=null;if(preparationPending)return;preparationPending=true;
  try{const state=await requestJSON('/api/load/status',{cache:'no-store',signal:AbortSignal.timeout(4000)});updatePreparation(state);}catch{}finally{preparationPending=false;if(loadingModelId||preparationState?.active)schedulePreparationPoll();}
}

function setEngineState(online) {
  engineOnline = online;
  $("#engineStateTxt").textContent = online ? "Motor encendido" : "Motor apagado";
  for (const id of ["engineToggle"]) { $("#"+id).textContent = online ? "Apagar motor" : "Encender motor"; $("#"+id).dataset.online = String(!!online); }
  updateControls();
}
function setEngineBusy(value) { engineBusy=value; updateControls(); if(!value)setTimeout(flushQueuedFollowUp,0); }
function setBusy(value) {
  busy = value; setFollow(followStream); if(value)closeChatControls(false); updateControls();
  $("#chat").setAttribute("aria-busy", String(value));
  if(!value)document.querySelectorAll('#chat [data-generating=true]').forEach(row=>{row.dataset.generating='false';});
  $("#chatwrap").dataset.generating = String(value);
  document.body.dataset.generating = String(Boolean(value));
  if(!value)window.dispatchEvent(new Event('val:turn-finished'));
  $("#modeNote").textContent = value ? uiText("Generando respuesta…") : "";
  syncSendButton();
  syncWelcomeHint();
}
let activeGeneration=null,activityTimer=0;
// What the turn is doing right now, above the composer: visible even when the user scrolled up to read.
function setGenerationPhase(generation,phase){if(generation.phase!==phase){generation.phase=phase;generation.phaseSince=Date.now();}}
function activityPhase(generation){
  const call=[...(generation.trace||[])].reverse().find(item=>['running','drafting','validating','awaiting'].includes(item.status));
  if(call){
    const key=call.id||call;if(!generation.callSince.has(key))generation.callSince.set(key,Date.now());
    if(isBrowserTraceCall(call)){
      const step=browserStepInfo(call);
      return {text:uiText('Usando navegador')+' · '+step.verb+(step.target?' · '+step.target.slice(0,48):''),since:generation.callSince.get(key)};
    }
    if(typeof isComputerTraceCall==='function'&&isComputerTraceCall(call)){
      return {text:uiText('Computer Use')+' · '+toolTitle(call),since:generation.callSince.get(key)};
    }
    const args=call.args&&typeof call.args==='object'?call.args:{};
    const hint=String(args.path||args.url||args.query||args.command||'').split(/\r?\n/)[0].slice(0,60);
    return {text:(call.status==='drafting'?uiText('Redactando')+': ':'')+toolTitle(call)+(hint?' · '+hint:''),since:generation.callSince.get(key)};
  }
  const live=lastHardwareState?.live||{};
  if(live.state==='reading'&&!generation.phase){
    const total=Number(live.prompt_total),read=Number(live.prompt_read);
    return {text:uiText('Leyendo el prompt')+(total>0&&read>=0?' · '+Math.min(100,Math.floor(100*read/total))+' %':''),since:generation.phaseSince};
  }
  return {text:uiText(generation.phase==='writing'?'Escribiendo la respuesta':generation.phase==='thinking'?'Razonando':'Esperando al modelo'),since:generation.phaseSince};
}
function renderActivity(){
  const chip=$('#activityChip');if(!chip)return;
  const generation=activeGeneration;
  if(!generation){chip.hidden=true;clearInterval(activityTimer);activityTimer=0;return;}
  const phase=activityPhase(generation);chip.hidden=false;
  if($('#activityText').textContent!==phase.text)$('#activityText').textContent=phase.text;
  $('#activityTime').textContent=Math.max(0,Math.round((Date.now()-(phase.since||generation.startWall))/1000))+' s';
  if(typeof showLiveResponseMetrics==='function')showLiveResponseMetrics(generation);
}
function startActivity(){if(!activityTimer)activityTimer=setInterval(renderActivity,500);renderActivity();}
// The same rules as model_history in conversation_codec.py; keep both in step.
function conversationForModel(history) {
  const result=[],lastUser=history.findLastIndex(message=>message.role==='user');
  history.forEach((message,messageIndex)=>{
    if(message.compacted){
      const label=message.compacted.method_label||message.compacted.method||'API';
      result.push({role:'user',content:'Compressed prior context ('+label+'):\n\n'+(message.content||'')});
      result.push({role:'assistant',content:'Understood. I will continue using this compressed context.'});
      return;
    }
    if(message.role==='assistant'&&Array.isArray(message.model_turn)){
      // The rounds exactly as the engine saw them (text, reasoning and call ids): a local engine reuses
      // what it already read only up to the first change, and hybrid models nothing after it (issue #2).
      result.push(...structuredClone(message.model_turn));
      // A file the user recovered by hand afterwards is not in the engine's rounds: tell the model about it,
      // with the same note model_history in conversation_codec.py writes.
      (message.tool_trace||[]).forEach(call=>{
        if(call.recovery)result.push({role:'assistant',content:'Manual file recovery: '+String(call.recovery.path??'')+' '+String(call.recovery.result??'')});
      });
      const final=message.model_final&&typeof message.model_final==='object'?message.model_final:null;
      const content=final?final.content||'':message.content||'',reasoning=final?final.reasoning_content||'':'';
      if(content||reasoning)result.push({role:'assistant',content,...(reasoning?{reasoning_content:reasoning}:{})});
      return;
    }
    if(message.role==='assistant'){
      const groups=new Map();
      for(const [index,call] of (message.tool_trace||[]).entries()){
        if(call.recovery){result.push({role:'assistant',content:'Manual file recovery: '+String(call.recovery.path??'')+' '+String(call.recovery.result??'')});continue;}
        if(call.executed!==true||!Object.hasOwn(call,'result'))continue;
        const round=call.round??index;
        if(!groups.has(round))groups.set(round,[]);
        const rawArgs=call.args;
        if(!rawArgs||typeof rawArgs!=='object')continue;
        const args=Object.fromEntries(Object.entries(rawArgs).filter(([key])=>!key.startsWith('_pc_')));
        groups.get(round).push({id:'history_'+messageIndex+'_'+index,name:call.name,args,
          text:call.model_result??String(call.result??'')});
      }
      for(const calls of groups.values()){
        if(!calls.length)continue;
        result.push({role:'assistant',content:'',tool_calls:calls.map(call=>({
          id:call.id,type:'function',function:{name:call.name,arguments:JSON.stringify(call.args)}
        }))});
        for(const call of calls)result.push({role:'tool',tool_call_id:call.id,content:call.text});
      }
    }
    if(message.role!=='assistant'||message.content||message.reasoning_content){
      let content=message.images?.length?[{type:'text',text:message.content||''},...message.images.map(image=>({type:'image_url',image_url:{url:image.url}}))]:message.content||'';
      // What the core added when the engine read this message (date, recovery note). Not on the latest user
      // message: that one is being answered now and gets this turn's own.
      const suffix=message.role==='user'&&messageIndex!==lastUser?message.model_suffix:null;
      if(suffix){
        if(Array.isArray(content))content=[...content,...(Array.isArray(suffix)?structuredClone(suffix):[{type:'text',text:String(suffix)}])];
        else if(typeof suffix==='string')content+=suffix;
      }
      result.push({role:message.role,content,
        ...(message.reasoning_content?{reasoning_content:message.reasoning_content}:{})});
    }
  });
  return result;
}
async function compactConversationContext() {
  if(busy||engineBusy||!modelIsReady()||messages.length<2)return;
  const btn=$('#ctxCompact'),status=$('#contextCompactStatus');
  const startChat=activeChatId(),startMessages=messages;
  let splitIndex=messages.length;
  if(messages.length>=4){
    for(let i=messages.length-1;i>=2;i--){
      if(messages[i]?.role==='user'){splitIndex=i;break;}
    }
  }
  let toCompact=conversationForModel(messages.slice(0,splitIndex));
  let keptRaw=messages.slice(splitIndex);
  let keptForModel=keptRaw.length?conversationForModel(keptRaw):[];
  // If the trailing turn itself holds >35% of the conversation (e.g. a massive tool-heavy turn),
  // compress the entire history instead of leaving the context mostly full afterwards.
  if(keptForModel.length){
    const compactChars=JSON.stringify(toCompact).length,keptChars=JSON.stringify(keptForModel).length;
    if(keptChars>16000&&keptChars>compactChars*0.55){
      splitIndex=messages.length;
      toCompact=conversationForModel(messages);
      keptRaw=[];
      keptForModel=[];
    }
  }
  if(!toCompact.length){note(uiText('No hay mensajes suficientes para comprimir.'));return;}
  const originalCount=splitIndex;
  setEngineBusy(true);
  if(btn)btn.textContent=uiText('Comprimiendo…');
  const waitingSrc=activeEngine==='api'?'Comprimiendo historial con el método nativo…':'Comprimiendo historial con el modelo local…';
  if(status){status.dataset.uiLabel=waitingSrc;status.textContent=uiText(waitingSrc);}
  try{
    await flushSessionSaves();
    if(activeChatId()!==startChat||messages!==startMessages){if(status)status.textContent='';return;}
    const result=await requestJSON('/api/harness/context/compact',{
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({
        conversation_id:startChat,
        model:loadedModel,
        messages:toCompact,
        kept_messages:keptForModel,
        context_limit:contextCapacity||modelContexts[loadedModel]||null
      }),
      signal:AbortSignal.timeout(600000)
    });
    if(activeChatId()!==startChat||messages!==startMessages){if(status)status.textContent='';return;}
    const postUsage=result.post_usage||result.usage;
    const checkpoint={
      role:'assistant',
      content:result.summary||'',
      compacted:{
        method:result.method||(activeEngine==='api'?'api':'local_chat_completions'),
        method_label:result.method_label||result.method||(activeEngine==='api'?'API':'Resumen con modelo local'),
        compressed_count:originalCount,
        kept_count:messages.length-splitIndex,
        created_at:new Date().toISOString()
      },
      model:loadedModel,
      model_name:modelNames[loadedModel]||loadedModel,
      ...(postUsage?{usage:{...postUsage,limit:contextCapacity||modelContexts[loadedModel]||null}}:{})
    };
    const kept=keptRaw.map(m=>m&&typeof m==='object'&&m.usage?{...m,pre_compaction:true}:m);
    messages=[checkpoint,...kept];
    persistConv();
    renderChat();
    syncContextMeter();
    const rawLabel=result.method_label||result.method||(activeEngine==='api'?'API':'Resumen con modelo local');
    const label=uiText(rawLabel);
    const doneSrc='Comprimido · '+originalCount+' msg · '+rawLabel;
    if(status){status.dataset.uiLabel=doneSrc;status.textContent=uiText(doneSrc);}
    note(uiText('Contexto comprimido.')+' ('+label+')');
  }catch(error){
    if(status){delete status.dataset.uiLabel;status.textContent=uiText('Error: ')+(error?.message||String(error));}
    note(error?.message||String(error));
  }finally{
    if(btn)btn.textContent=uiText('Comprimir contexto');
    setEngineBusy(false);
    updateControls();
  }
}
window.compactConversationContext=compactConversationContext;

// One message typed during a reply. Sent when the reply ends; "Send now" stops the reply and sends it at once.
let queuedFollowUp=null;
function composerHasDraft(){
  return !!($('#input')?.value.trim()||(typeof attachments!=='undefined'&&attachments.length));
}
function renderQueuedMessage(){
  const box=$('#queuedMessage');if(!box)return;
  const files=queuedFollowUp?.attachments||[];
  const text=queuedFollowUp?.text||'';
  const summary=text.replace(/\s+/g,' ')+(files.length?(text?' ':'')+uiText(files.length===1?'1 archivo adjunto':'{n} archivos adjuntos').replace('{n}',files.length):'');
  box.hidden=!queuedFollowUp;$('#queuedText').textContent=queuedFollowUp?summary:'';
  $('#queuedText').title=(text+(files.length?'\n'+files.map(file=>file.name).join('\n'):'')).trim();
}
function queueFollowUp(redirect=false){
  // A file still being read would otherwise be left out (or land in the next draft): wait for it,
  // exactly as sending does while idle.
  if(attachmentReads){note(uiText('Espera a que termine la operación actual.'));return false;}
  const text=$('#input').value.trim();
  const files=(typeof attachments!=='undefined'&&attachments.length)?attachments.slice():[];
  if(!text&&!files.length)return false;
  const priorText=queuedFollowUp?.text||'', priorFiles=queuedFollowUp?.attachments||[];
  const mergedText=priorText&&text?priorText+'\n\n'+text:(priorText||text);
  queuedFollowUp={text:mergedText,attachments:[...priorFiles,...files],redirect:redirect||!!queuedFollowUp?.redirect};
  attachments=[];renderAttachments();
  $('#input').value='';resizeInput();renderQueuedMessage();
  if(queuedFollowUp.redirect)stopGeneration(true);
  return true;
}
function flushQueuedFollowUp(){
  if(!queuedFollowUp||busy||engineBusy)return;
  const queued=queuedFollowUp;queuedFollowUp=null;renderQueuedMessage();
  const typed=$('#input').value.trim();
  $('#input').value=queued.text+(typed?'\n\n'+typed:'');resizeInput();
  if(queued.attachments?.length)attachments=[...(queued.attachments||[]),...(attachments||[])];renderAttachments();
  // Stopped by the user (not a redirection): give the text back instead of sending it on its own.
  if(queued.held)return;
  sendMsg();
}
$('#queuedSendNow')?.addEventListener('click',()=>{if(!queuedFollowUp)return;queuedFollowUp.held=false;queuedFollowUp.redirect=true;if(busy)stopGeneration(true);else flushQueuedFollowUp();});
$('#queuedRemove')?.addEventListener('click',()=>{if(!queuedFollowUp)return;const text=queuedFollowUp.text, files=queuedFollowUp.attachments||[];queuedFollowUp=null;renderQueuedMessage();if(!$('#input').value.trim()){$('#input').value=text;resizeInput();}if(files.length){attachments=[...files,...(attachments||[])];renderAttachments();}$('#input').focus();});
function stopGeneration(redirect=false) {
  if(!activeGeneration||activeGeneration.stopped)return;
  if(queuedFollowUp&&!redirect&&!queuedFollowUp.redirect)queuedFollowUp.held=true;
  activeGeneration.stopped=true;activeGeneration.controller.abort();$('#send').disabled=true;$('#modeNote').textContent=uiText('Deteniendo…');
}
async function waitForGenerationEnd() {
  const deadline=Date.now()+6000;
  while(Date.now()<deadline){try{const state=await requestJSON('/api/chat/status',{signal:AbortSignal.timeout(1500)});if(!state.busy)return;}catch{return;}await new Promise(resolve=>setTimeout(resolve,150));}
}
const DRAFT_CONTINUE_RE=/\b(?:sigue|contin[uú]a\w*|seguir|prosigue\w*|termina\w*|completa\w*|retoma\w*|borrador\w*|recupera\w*|continue\w*|resume|keep\s+going|go\s+on|go\s+ahead|finish\w*|draft\w*|recover\w*|weiter\w*|fortfahren|repren\w*|continuer)\b|drafts[\\/]/i;
function autoResumeDraftId(history,functions){
  const explicit=history.findLast(m=>m.role==='user')?.resume_draft;
  if(explicit)return explicit;
  if(!functions?.files)return undefined;
  const lastUser=String(history.findLast(m=>m.role==='user')?.content||'').trim();
  if(!lastUser)return undefined;
  const done=new Set();
  for(let i=history.length-1;i>=0;i--){
    const m=history[i];
    if(m.role!=='assistant')continue;
    for(const c of (m.tool_trace||[])){
      const completedWrite=(c.name==='pc__fs_write'||c.name==='fs_write'||c.name==='pc__fs_edit'||c.name==='fs_edit')&&c.args?.path;
      const completedCopy=(c.name==='pc__fs_copy'||c.name==='fs_copy')&&(c.args?.destination||c.args?.destino);
      const donePath=completedWrite?c.args.path:completedCopy?(c.args.destination||c.args.destino):'';
      if(donePath&&c.status==='completed'&&c.ok!==false){
        done.add(String(donePath).split(/[\\/]/).pop().toLowerCase());
      }
    }
    for(let j=(m.tool_trace||[]).length-1;j>=0;j--){
      const c=m.tool_trace[j];
      const failed=c.ok===false||['error','blocked','interrupted','missing'].includes(c.status);
      if(!failed||!c.draft_id||(c.name!=='pc__fs_write'&&c.name!=='fs_write'))continue;
      const target=(c.args?.path?String(c.args.path):String(c.file_path||'').replace(/^[0-9a-f]{32}-/i,'')).split(/[\\/]/).pop().toLowerCase();
      if(target&&done.has(target))continue;
      if((target&&lastUser.toLowerCase().includes(target))||(lastUser.length<=240&&DRAFT_CONTINUE_RE.test(lastUser)))return c.draft_id;
    }
    const text=String(m.content||'');
    const re=/drafts[\\/]([0-9a-f]{32})(?:-([^\s`"'<>,;)\]]+))?/gi;
    let match;
    while((match=re.exec(text))!==null){
      const draftId=match[1],target=String(match[2]||'').replace(/[.,;:!?]+$/,'').toLowerCase();
      if(target&&done.has(target))continue;
      if((target&&lastUser.toLowerCase().includes(target))||(lastUser.length<=240&&DRAFT_CONTINUE_RE.test(lastUser)))return draftId;
    }
  }
  return undefined;
}
function cleanModelMessages(items,hasResume){
  if(!hasResume)return items;
  return items.map(m=>m.role==='assistant'&&typeof m.content==='string'
    ?{...m,content:m.content.replace(/[^\n]*(?:Ábrelo en (?:la llamada )?Guardar archivo|Open it in the Save file call)[^\n]*\n?/gi,'').trim()}
    :m);
}
async function sendMsg(resumeDraft=null) {
  const text=$('#input').value.trim();
  if((!text&&!attachments.length)||busy)return;
  if(attachmentReads){note(uiText('Espera a que termine la operación actual.'));return;}
  // A model is loading or the engine is busy: the text stays where it is and the reason is shown.
  if(refuseWhileBusy())return;
  if(!requireModelForChat())return;
  const images=attachments.filter(a=>a.image).map(a=>({name:a.name,url:a.image})),files=attachments.filter(a=>!a.image);
  if(activeEngine==='api'&&images.length&&modelCatalog.find(item=>item.id===$('#model').value)?.vision===false){note(uiText('El modelo seleccionado no admite imágenes según la API. Elige otro modelo o cambia Imágenes en su configuración.'));return;}
  let payloadText=text;if(files.length)payloadText+='\n\n[Adjuntos]\n'+files.map(a=>'--- '+(a.extracted?a.name+'.txt':a.name)+' ---\n'+a.content).join('\n\n');
  const outgoing={role:'user',content:payloadText,...(images.length?{images}:{}),...(typeof resumeDraft==='string'?{resume_draft:resumeDraft}:{})};
  messages.push(outgoing);if(typeof markMessageEntry==='function')markMessageEntry(outgoing);attachments=[];renderAttachments();$('#input').value='';resizeInput();persistConv();setFollow(true);
  await generateResponse();
}
async function regenerateResponse(index) {
  if(busy||engineBusy||index!==messages.length-1||messages[index]?.role!=='assistant')return;
  if(!requireModelForChat())return;
  setFollow(true);await generateResponse(index);
}
async function generateResponse(replaceIndex=null) {
  if(busy||engineBusy)return;
  if(!requireModelForChat())return;
  const previous=replaceIndex===null?null:JSON.parse(JSON.stringify(messages[replaceIndex]));
  const history=replaceIndex===null?messages:messages.slice(0,replaceIndex);
  const requestModel=loadedModel;
  if(activeEngine==='api'&&history.some(message=>Array.isArray(message.images)&&message.images.length)&&modelCatalog.find(item=>item.id===requestModel)?.vision===false){note(uiText('El modelo seleccionado no admite imágenes según la API. Elige otro modelo o cambia Imágenes en su configuración.'));return;}
  const requestSettings=requestModel===$('#model').value?{sampling:{...S.sampling},effort:S.effort,rounds:S.rounds,profile:S.profile,preserve_thinking:S.preserve_thinking!==false}:structuredClone(modelPreferences[requestModel]||{sampling:DEF_SAMPLING,effort:'high',rounds:50,profile:'code',preserve_thinking:true});
  const generation={controller:new AbortController(),stopped:false,modelConfirmed:false,
    provenance:{model:requestModel,model_name:modelNames[requestModel]||requestModel,generated_at:new Date().toISOString()},
    startWall:Date.now(),phaseSince:Date.now(),callSince:new Map()};activeGeneration=generation;
  let modelTurn=null,modelFinal=null,finalText='',finalReasoning='',ended=false,finishReason='',reader,errorText='',lastUsage=null,traceViews=[],paintFrame=0,streamNote=uiText('Preparando respuesta…'),paintedReasoning='',paintedThinkStreaming=false,paintedBubble='',streamComplete=false,traceDirty=false,paintTimer=0,lastPaint=0,lastRafTs=0,frameMs=(typeof window!=='undefined'&&window.VALDisplay?.frameMs?.())||16.67;const toolTrace=[];generation.trace=toolTrace;
  startActivity();
  setBusy(true);renderChat(replaceIndex??-1);
  const box=addAssistantBox(),think=box.querySelector('.think'),thinkSummary=think?.querySelector('summary'),thinkBody=box.querySelector('.think-body'),bubble=box.querySelector('.bubble');box.dataset.index=replaceIndex??messages.length;box.dataset.generating='true';generation.box=box;const metricLabels=box.querySelectorAll('.response-metrics small');if(metricLabels[0])metricLabels[0].textContent=uiText('Generación');if(metricLabels[1])metricLabels[1].textContent=uiText('Lectura');bubble.classList.add('stream-status');bubble.textContent=uiText('Preparando respuesta…');
  showResponseModel(box,generation.provenance);
  function bindThinkScroll(body){
    if(!body||body._thinkScrollBound)return;
    body._thinkScrollBound=true;body._followThink=true;
    let dir=0,dirUntil=0,touchY=null;
    const intent=d=>{dir=d;dirUntil=performance.now()+600;if(d<0)body._followThink=false;};
    body.addEventListener('wheel',ev=>{if(ev.deltaY)intent(Math.sign(ev.deltaY));},{passive:true});
    body.addEventListener('touchstart',ev=>{touchY=ev.touches[0]?.clientY??null;},{passive:true});
    body.addEventListener('touchmove',ev=>{const y=ev.touches[0]?.clientY;if(touchY!==null&&y!==undefined&&Math.abs(y-touchY)>1)intent(Math.sign(touchY-y));touchY=y??null;},{passive:true});
    body.addEventListener('touchend',()=>{touchY=null;},{passive:true});
    body.addEventListener('scroll',()=>{
      const bottom=body.scrollHeight-body.scrollTop-body.clientHeight<24;
      const prog=body._progScrollAt&&performance.now()-body._progScrollAt<120;
      const goingUp=dir<0&&performance.now()<dirUntil;
      if(bottom&&!goingUp)body._followThink=true;
      else if(!bottom&&!prog)body._followThink=false;
    },{passive:true});
  }
  function followThinkBody(body){
    if(!body||body._followThink===false||chatHasSelection(body))return;
    if(typeof window!=='undefined'&&window.VALSmoothScroll?.isScrolling?.(body))return;
    const target=body.scrollHeight-body.clientHeight;
    const gap=target-body.scrollTop;
    if(target>0&&Math.abs(gap)>=1){
      body._progScrollAt=performance.now();
      if(gap>1.5&&gap<240&&typeof window!=='undefined'&&window.VALDisplay){
        const step=gap*(1-Math.exp(-22*Math.min(0.05,Math.max(0.002,frameMs/1000))));
        const nextTop=gap-step<1?target:body.scrollTop+Math.max(1,step);
        body.scrollTop=nextTop;
        if(nextTop<target&&!body._thinkGlideRaf&&typeof requestAnimationFrame==='function'){
          body._thinkGlideRaf=requestAnimationFrame(()=>{body._thinkGlideRaf=0;followThinkBody(body);});
        }
      }else{
        body.scrollTop=target;
      }
    }
  }
  bindThinkScroll(thinkBody);
  function paintStream(rafTs){
    paintFrame=0;
    const startNow=performance.now();
    if(typeof rafTs==='number'&&lastRafTs>0){
      const rawGap=rafTs-lastRafTs;
      if(rawGap>=2.2&&rawGap<=34){
        frameMs=frameMs*0.75+rawGap*0.25;
        if(typeof window!=='undefined')window.VALDisplay?.sample?.(rafTs,lastRafTs);
      }
    }
    if(typeof rafTs==='number')lastRafTs=rafTs;
    lastPaint=startNow;
    // Text written before a tool call is an update: it stays above that call's group, and the bubble below
    // goes on with what the model writes next (as the saved reply shows it, see renderToolTimeline).  Thinking done
    // after a tool round shows as its own block after those tools; the top block keeps the first round's.
    const layout=thinkingLayout(finalText,toolTrace,finalReasoning);
    const rawTimeline=layout.segments?layout.timeline:toolTrace.length?[{calls:toolTrace}]:[];
    const tail=layout.tail;
    const toolsRunning=toolTrace.some(c=>['running','drafting','validating','awaiting'].includes(c.status));
    const tailTrim=tail.trim();
    const lastBrowserCall=typeof isBrowserTraceCall==='function'?toolTrace.findLast(isBrowserTraceCall):null;
    const lastComputerCall=typeof isComputerTraceCall==='function'?toolTrace.findLast(isComputerTraceCall):null;
    const lastComputerShort=String(lastComputerCall?.name||'').split('__').pop();
    const activeBrowserPending=!streamComplete&&Boolean(lastBrowserCall&&!(['close','release'].includes(String(lastBrowserCall.args?.action||'').toLowerCase())&&lastBrowserCall.status==='completed'));
    const activeComputerPending=!streamComplete&&Boolean(lastComputerCall&&!(lastComputerShort==='release'&&lastComputerCall.status==='completed'));
    // While text is the uncommitted tail we cannot know yet whether a tool call follows or it is the
    // final answer. Never guess from its length or shape: show it as normal streaming text, and only
    // when a tool call actually starts does it become an intermediate update capsule (the layout then
    // contains it as a text segment before the call). Once classified it never flips back.
    const keepBrowserTrailing=activeBrowserPending&&!tailTrim;
    // Computer Use keeps its thinking inside the one notification even while intermediate text streams:
    // the notification stays pinned at the end, like the browser one.
    let timeline=typeof collapseToolSessions==='function'
      ?collapseToolSessions(rawTimeline,kind=>kind==='computer'||keepBrowserTrailing,kind=>kind==='computer'?activeComputerPending&&!tailTrim&&!toolsRunning:activeBrowserPending&&!tailTrim&&!toolsRunning)
      :typeof collapseBrowserTimeline==='function'?collapseBrowserTimeline(rawTimeline,keepBrowserTrailing,activeBrowserPending&&!tailTrim&&!toolsRunning):rawTimeline;
    let renderTail=tail;
    let topReasoning=layout.top;
    if(topReasoning&&typeof topReasoningInComputerSession==='function'&&topReasoningInComputerSession(layout)){
      const computer=timeline.find(seg=>seg.computerSession);
      if(computer){
        computer.history.unshift({think:topReasoning,id:'cthink-top',live:false});
        computer.historySig=sessionHistorySig(computer.history);
        topReasoning='';
      }
    }
    if(typeof consolidateWorkGroups==='function'){
      const lastSeg=timeline.at(-1);
      if(lastSeg&&lastSeg.think!==undefined&&!streamComplete&&!tailTrim&&!toolsRunning)lastSeg._live=true;
      const merged=consolidateWorkGroups(timeline,topReasoning,!streamComplete&&!tailTrim&&!toolsRunning);
      timeline=merged.timeline;
      topReasoning=merged.top;
    }
    // Every paint: an update can also change after its group exists (the agent rewrites the text it already
    // showed when it retries or strips raw call markers). Groups are only redrawn when their calls changed.
    {
      const callsChanged = traceDirty;
      traceDirty = false;
      let recycledBrowser = null;
      timeline.forEach((segment,index)=>{
        const kind=segment.calls?'calls':segment.think!==undefined?'think':'text';
        let view=traceViews[index];
        if(view&&view._kind!==kind){
          for(const old of traceViews.splice(index)){
            if(!recycledBrowser&&(old._browserMeta?.browserSession||old._browserMeta?.computerSession))recycledBrowser=old;
            else old.remove();
          }
          view=null;
        }
        const bMeta=(segment.browserSession||segment.computerSession||segment.workGroup)?segment:null;
        if(!view){
          const holder=document.createElement('div');
          if(kind==='calls'&&bMeta&&recycledBrowser){view=recycledBrowser;recycledBrowser=null;updateToolTrace(view,segment.calls,toolTrace,revealed,bMeta);}
          else if(kind==='calls')view=renderToolTrace(holder,segment.calls,toolTrace,revealed,bMeta);
          else if(kind==='think'){view=thinkBlock('');bindThinkScroll(view.querySelector('.think-body'));view.addEventListener('toggle',()=>{if(view.open&&activeGeneration===generation)queuePaint();});}
          else{view=document.createElement('div');view.className='bubble tool-update';}
          view._kind=kind;bubble.before(view);traceViews[index]=view;
        }else if(kind==='calls'){
          const groupOpen=Boolean(view._group?.open);
          const structuralChange=callsChanged
            ||Boolean(bMeta?.thinkingNow)!==Boolean(view._browserMeta?.thinkingNow)
            ||view._trace?.length!==segment.calls.length
            ||(bMeta?.history?.length||0)!==(view._browserMeta?.history?.length||0)
            ||(streamComplete&&view._listDeferred);
          const liveBodyChange=groupOpen&&(bMeta?.historySig!==view._browserMeta?.historySig||(revealOn&&!streamComplete&&(bMeta?.thinkingNow||segment.calls.some(c=>c.status==='drafting'))&&revealPending()));
          if(structuralChange||liveBodyChange){
            updateToolTrace(view,segment.calls,toolTrace,revealed,bMeta);
          }else if(bMeta){
            // Keep metadata fresh so opening the collapsed group renders the latest reasoning immediately.
            view._browserMeta=bMeta;view._trace=segment.calls;view._full=toolTrace;
          }
        }
        if(kind==='text'){
          const liveText=!streamComplete&&index===timeline.length-1&&!renderTail.trim()&&!toolsRunning;
          const shownText=liveText?revealed('text-'+index,segment.text):segment.text;
          // Text already split into a capsule before a tool call is settled: render it complete
          // (not in streaming/plain mode). Only the reply end still switches modes once.
          const streamingText=!streamComplete&&liveText;
          if(view._text!==shownText||view._streaming!==streamingText){view._text=shownText;view._streaming=streamingText;renderRich(view,shownText.trim(),{streaming:streamingText});}
        }
        if(kind==='think'){
          // the newest block is the one being written while the model thinks after a tool round
          const isLatestThink=index===timeline.length-1||(index===timeline.length-2&&(timeline[timeline.length-1]?.browserSession||timeline[timeline.length-1]?.computerSession));
          const live=!streamComplete&&isLatestThink&&!tailTrim&&!toolsRunning;
          const streaming=String(live);if(view.dataset.streaming!==streaming)view.dataset.streaming=streaming;
          const label=view.querySelector('summary');if(label){const text=uiText(live?'Pensando…':'Pensamiento');if(label.textContent!==text)label.textContent=text;}
          if(view.open||streamComplete){
            const body=view.querySelector('.think-body');
            const shownThink=live?revealed('think-'+index,segment.think):segment.think;
            if(view._think!==shownThink||view._thinkStreaming!==live){
              renderRich(body,shownThink,{streaming:live,livePlain:live});
              view._think=shownThink;view._thinkStreaming=live;
              if(live&&view.open)followThinkBody(body);
            }
          }
        }
      });
      for(const old of traceViews.splice(timeline.length))old.remove();
      if(recycledBrowser)recycledBrowser.remove();
    }
    const hasReasoning=Boolean(finalReasoning);
    const hasTools=toolTrace.length>0;
    think.hidden=!topReasoning;
    const activelyThinking=!streamComplete&&Boolean(topReasoning)&&!timeline.length&&!finalText&&!toolsRunning;
    const thinking=String(activelyThinking);if(think.dataset.streaming!==thinking)think.dataset.streaming=thinking;
    if(thinkSummary){const text=uiText(activelyThinking?'Pensando…':'Pensamiento');if(thinkSummary.textContent!==text)thinkSummary.textContent=text;}
    if(think.open||streamComplete){
      const shownReasoning=activelyThinking?revealed('think',topReasoning):topReasoning;
      if(shownReasoning!==paintedReasoning||paintedThinkStreaming!==activelyThinking){
        renderRich(thinkBody,shownReasoning,{streaming:activelyThinking,livePlain:activelyThinking});
        paintedReasoning=shownReasoning;paintedThinkStreaming=activelyThinking;
        if(activelyThinking&&think.open)followThinkBody(thinkBody);
      }
    }
    if(renderTail.trim()){
      bubble.hidden=false;
      bubble.classList.remove('stream-status');
      const shown=revealed('tail',renderTail);
      if(shown!==paintedBubble){renderRich(bubble,shown,{streaming:!streamComplete});paintedBubble=shown;}
    }else if(hasReasoning||hasTools||streamComplete){
      // Avoid leaving a redundant or empty placeholder bubble under Thinking / Tool trace.
      bubble.hidden=true;
      bubble.classList.remove('stream-status');
      if(paintedBubble!==''){bubble.textContent='';richViews.delete(bubble);paintedBubble='';}
    }else{
      bubble.hidden=false;
      bubble.classList.add('stream-status');
      if(streamNote!==paintedBubble){bubble.textContent=streamNote;richViews.delete(bubble);paintedBubble=streamNote;}
    }
    scrollDown();
    paintCost = performance.now() - startNow;
    const nowDone = performance.now();
    if (revealOn && !streamComplete && !paintFrame && !paintTimer && revealPending()) {
      const following = typeof followStream === 'undefined' || followStream;
      const scrolling = typeof userScrollingUntil === 'number' && nowDone < userScrollingUntil;
      if (following && !scrolling) paintFrame = requestAnimationFrame(paintStream);
      else queuePaint();
    }
  }
  let paintCost = 0;
  // Smooth text at the display's native refresh rate (60/120/144/240 Hz) with zero artificial lag across
  // any decode speed (6 tok/s to 500+ tok/s): normal tokens and bursts appear on the very next frame;
  // only giant sudden dumps (>200 chars in one batch) glide smoothly over a couple of frames.
  const REVEAL_LAG = 16, reveals = new Map();
  let revealOn = !matchMedia('(prefers-reduced-motion: reduce)').matches;
  try { revealOn = revealOn && localStorage.getItem('valSmoothStream') !== '0'; } catch {}
  function syncSmoothPref(){
    let next = !matchMedia('(prefers-reduced-motion: reduce)').matches;
    try { next = next && localStorage.getItem('valSmoothStream') !== '0'; } catch {}
    revealOn = !streamComplete && next;
    if (!revealOn) reveals.clear();
  }
  function revealed(key, text){
    const now = performance.now();
    if (!revealOn || streamComplete) { reveals.delete(key); return text; }
    const following = typeof followStream === 'undefined' || followStream;
    const scrolling = (typeof userScrollingUntil === 'number' && now < userScrollingUntil) || Boolean(typeof window !== 'undefined' && window.VALSmoothScroll?.isScrolling?.());
    if ((!following && !key.startsWith('think')) || scrolling) {
      const existing = reveals.get(key);
      if (existing) { existing.source = text; existing.shown = text.length; existing.at = now; existing.grewAt = now; }
      else reveals.set(key, {source: text, shown: text.length, at: now, grewAt: now, rate: 0});
      return text;
    }
    let r = reveals.get(key);
    // A block opened late (reasoning shown after it was written) appears whole; only new text is revealed.
    if (!r) { r = {source:text.length > 400 ? text : '', shown:text.length > 400 ? text.length : 0, at:now, grewAt:now, rate:0}; reveals.set(key, r); }
    if (text.length > r.source.length) {
      // Track arrival speed asymmetrically so bursts ramp up immediately without idle gaps dragging pace down.
      const added = text.length - r.source.length, speed = added / Math.max(4, now - r.grewAt);
      r.rate = r.rate ? (speed > r.rate ? r.rate * 0.35 + speed * 0.65 : r.rate * 0.7 + speed * 0.3) : speed;
      r.grewAt = now;
    }
    const wasIdle = r.shown >= r.source.length;
    if (!text.startsWith(r.source.slice(0, r.shown))) {
      // Rewritten (the agent cleans text it already showed): keep what is still the same, reveal the rest.
      let same = 0; const limit = Math.min(r.shown, text.length);
      while (same < limit && r.source.charCodeAt(same) === text.charCodeAt(same)) same++;
      r.shown = same;
    }
    r.source = text;
    const hidden = text.length - r.shown;
    if (hidden > 0) {
      // Zero artificial lag: normal tokens and bursts (up to ~400 chars/frame) appear on the very next
      // display frame at the exact generation speed; only giant sudden dumps glide over ~2 frames (~28 ms).
      const stepMs = typeof frameMs === 'number' && frameMs > 0 ? frameMs : REVEAL_LAG;
      const dt = wasIdle ? stepMs : Math.max(1, now - r.at);
      const lag = Math.max(stepMs, Math.min(28, hidden * 0.04));
      let end = r.shown + Math.ceil(r.rate * dt + hidden * Math.min(1, dt / lag));
      if (end < text.length) { const code = text.charCodeAt(end - 1); if (code >= 0xD800 && code <= 0xDBFF) end++; }
      r.shown = Math.min(text.length, end);
    }
    r.at = now;
    return text.slice(0, r.shown);
  }
  function revealPending(){ for (const r of reveals.values()) if (r.shown < r.source.length) return true; return false; }
  function queuePaint(){
    if (paintFrame || paintTimer) return;
    // Always paint on the next native requestAnimationFrame while following (zero artificial delay).
    const now = performance.now();
    const scrolling = (typeof userScrollingUntil === 'number' && now < userScrollingUntil) || Boolean(typeof window !== 'undefined' && window.VALSmoothScroll?.isScrolling?.());
    const following = typeof followStream === 'undefined' || followStream;
    const minInterval = (!following || scrolling) ? 24 : 0;
    const delay = minInterval > 0 ? Math.max(0, minInterval - (now - lastPaint)) : 0;
    if (delay <= 4) {
      paintFrame = requestAnimationFrame(paintStream);
    } else {
      paintTimer = setTimeout(() => {
        paintTimer = 0;
        paintFrame = requestAnimationFrame(paintStream);
      }, delay);
    }
  }
  onFollowResumed = () => { if (activeGeneration === generation) queuePaint(); };
  const onSmoothChange = () => { if (activeGeneration === generation) { syncSmoothPref(); queuePaint(); } };
  window.addEventListener('val:smooth-stream-change', onSmoothChange);
  think.addEventListener('toggle', () => { if (think.open && activeGeneration===generation) queuePaint(); });
  try {
    await flushSessionSaves();
    if(conflictedSessions.has(currentId))throw new Error('Vuelve a abrir el chat para usar la versión actual del disco. La copia en conflicto está conservada.');
    const functions=Object.fromEntries(Object.keys(DEF_FUNCS).map(key=>[key,effectiveFunc(key)]));
    if(pcAccess.mode!=='full_pc'&&!pcAccess.isolation?.available)functions.shell=false;
    const resumeDraftId=autoResumeDraftId(history,functions);
    const modelMessages=cleanModelMessages(conversationForModel(history),Boolean(resumeDraftId));
    const sentAt=performance.now();
    const activeSystemPrompt=window.VALSystemPrompts?.activeText?.()||'';
const response=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},signal:generation.controller.signal,body:JSON.stringify({model:requestModel,model_name:modelNames[requestModel]||requestModel,context_limit:contextCapacity||modelContexts[requestModel],conversation_id:temporaryChat?temporaryId:currentId,...(temporaryChat?{temporary:true}:{}),...(activeSystemPrompt?{system_prompt:activeSystemPrompt}:{}),learning:effectiveFunc('learning'),messages:modelMessages,resume_draft:resumeDraftId,effort:requestSettings.effort,preserve_thinking:requestSettings.preserve_thinking!==false,keep_current_thinking:S.keep_current_thinking===true,allow_local_subagent_cache_reset:S.allow_local_subagent_cache_reset===true,keep_tools_on_wrap_up:S.keep_tools_on_wrap_up!==false,functions,sampling:requestSettings.sampling,profile:requestSettings.profile||"custom",rounds:requestSettings.rounds,permission_mode:S.permissionMode||"ask",agent_profile:S.agentProfile||"balanced",ask_user:true,native_stream:true})});
    if(!response.ok){let data;try{data=await response.json();}catch{}throw new Error(data?.error||'Error HTTP '+response.status);}
    if(!response.body||!response.headers.get('content-type')?.includes('text/event-stream'))throw new Error('El servidor no devolvió una respuesta de chat válida.');
    generation.runId=response.headers.get('X-Strata-Run-Id');
    generation.startAt=generation.startAt||sentAt;
    pollLiveContext(generation);
    generation.modelConfirmed=true;
    reader=response.body.getReader();const decoder=new TextDecoder();let buffer='';
    let lastTelemetryPaint = 0;
    function applyStreamTelemetry(tel){
      if(!tel||typeof tel!=='object')return;
      const now = performance.now();
      if (now - lastTelemetryPaint < 500) return;
      lastTelemetryPaint = now;
      const num=value=>typeof value==='number'&&Number.isFinite(value)&&value>=0?value:null;
      const liveRates={};
      if(num(tel.tok_s)>0)liveRates.predicted_per_second=tel.tok_s;
      if(num(tel.prefill)>0)liveRates.prompt_per_second=tel.prefill;
      if(typeof lastHardwareState==='object'&&lastHardwareState&&lastHardwareState.loaded&&typeof renderHardwareStats==='function'){
        const next={...lastHardwareState,live:{...(lastHardwareState.live||{}),state:tel.state||(num(tel.tok_s)>0?'generating':'reading')}};
        if(num(tel.tok_s)!==null)next.live.tok_s=tel.tok_s;
        if(num(tel.prefill)!==null)next.live.prefill=tel.prefill;
        if(num(tel.prompt_read)!==null)next.live.prompt_read=tel.prompt_read;
        if(num(tel.prompt_total)!==null)next.live.prompt_total=tel.prompt_total;
        renderHardwareStats(next);
      }else if(Object.keys(liveRates).length){
        updateResponsePerformance(generation,liveRates,true);
        showLiveResponseMetrics(generation,box);
      }
    }
    function consume(chunk) {
      const payload=chunk.split(/\r?\n/).filter(line=>line.startsWith('data:')).map(line=>line.slice(5).trimStart()).join('\n').trim();
      if(!payload||payload==='[DONE]')return;let event;try{event=JSON.parse(payload);}catch{return;}
      if(event.error)throw new Error(typeof event.error==='string'?uiText(event.error):uiText(event.error.message||'El motor devolvió un error.'));
      if(event.live_telemetry||event.type==='live_telemetry'){applyStreamTelemetry(event.live_telemetry||event.live);if(event.type==='live_telemetry')return;}
      if(event.prompt_progress){
        const pp=event.prompt_progress,pr=pp.processed,pt=pp.total,pc=pp.cache||0,pm=pp.time_ms;
        applyStreamTelemetry({state:'reading',prompt_read:pr,prompt_total:pt,prefill:pm>0&&pr>pc?Math.round((pr-pc)/(pm/1000)*10)/10:null});
        if(!event.choices?.[0]?.delta?.content&&!event.choices?.[0]?.delta?.reasoning_content&&!event.timings&&!event.usage)return;
      }
      if(event.timings){updateResponsePerformance(generation,event.timings);showLiveResponseMetrics(generation,box);}
      // First visible output (reasoning, text or a tool call being written), as measured here.
      if(!generation.firstAt&&(event.type==='reasoning'||event.type==='content'||event.type==='tool_draft'||event.type==='tool'||event.choices?.[0]?.delta?.content||event.choices?.[0]?.delta?.reasoning_content))generation.firstAt=performance.now();
      if(Array.isArray(event.choices)){
        const choice=event.choices[0]||{},delta=choice.delta||{};
        if(delta.reasoning_content){finalReasoning+=delta.reasoning_content;if(!finalText)streamNote=uiText('Razonando…');setGenerationPhase(generation,'thinking');}
        if(delta.content){finalText+=delta.content;setGenerationPhase(generation,'writing');}
        if(event.usage){
        lastUsage=event.usage;
        raiseGenerationUsage(generation,event.usage);
        if(!generation.liveUsages)generation.liveUsages=[];
        generation.liveUsages.push(event.usage);
        if(typeof lastHardwareState==='object'&&lastHardwareState&&typeof renderHardwareStats==='function'){
          renderHardwareStats({...lastHardwareState,last_usage:event.usage});
        }
      }
        if(choice.finish_reason){ended=true;finishReason=choice.finish_reason;}
        queuePaint();return;
      }
      if(event.type==='approval'){
        // Waiting for the user is not running: the card said "Running · 24 s" while nothing ran. It says
        // "Waiting for permission" until the dialog is answered.
        const waiting=toolTrace.findLast(c=>c.name===event.name&&c.status==='running');
        if(waiting){waiting.status='awaiting';traceDirty=true;queuePaint();}
        event.onAnswered=allowed=>{if(waiting&&waiting.status==='awaiting'){waiting.status=allowed?'running':'blocked';traceDirty=true;queuePaint();}};
        showToolApproval(event);notifyBackground('attention');
      }
      else if(event.type==='question'){showAgentQuestion(event);notifyBackground('attention');}
      else if(event.type==='reasoning'){finalReasoning+=event.text||'';if(!finalText)streamNote=uiText('Razonando…');setGenerationPhase(generation,'thinking');}
      else if(event.type==='reasoning_fixed'){finalReasoning=event.text||'';}   // el agente quito marcas de llamada crudas del razonamiento
      else if(event.type==='content'){finalText+=event.text||'';setGenerationPhase(generation,'writing');}
      else if(event.type==='content_fixed'){finalText=event.text||'';}   // reemplazo: el agente quito marcas de llamada crudas
      else if(['tool_draft','tool','tool_state','tool_result'].includes(event.type)){
        recordToolEvent(toolTrace,event,finalText.length,finalReasoning.length);
        traceDirty = true;
        if(event.type==='tool_result'&&event.notice?.kind==='context')generation.usage=null;
        if(event.type==='tool_result'&&event.name==='agent__goal')window.VALGoalWindow?.refresh?.();
        if(event.type==='tool_result'&&event.name==='agent__plan')window.VALPlanWindow?.refresh?.();
        if(!finalText)streamNote=uiText(event.type==='tool_draft'?'Redactando llamada…':event.type==='tool_result'?'Preparando respuesta…':'Consultando herramienta…');
      }
      else if(event.type==='usage'){
        lastUsage=event.usage;
        raiseGenerationUsage(generation,event.usage);
      }
      else if(event.type==='prompt_suffix'){const asked=history.findLast(message=>message.role==='user');if(asked&&(typeof event.text==='string'||Array.isArray(event.text)))asked.model_suffix=event.text;}
      else if(event.type==='done'){ended=true;if(Array.isArray(event.turn))modelTurn=event.turn;if(event.final&&typeof event.final==='object')modelFinal=event.final;if(event.finish_reason)finishReason=event.finish_reason;if(!finalText&&event.content)finalText=event.content;if(!finalReasoning&&event.reasoning_content)finalReasoning=event.reasoning_content;}
      else if(event.type==='error')throw new Error(event.text?uiText(event.text):uiText('El agente encontró un error.'));queuePaint();
    }
    for(;;){const {value,done}=await reader.read();buffer+=done?decoder.decode():decoder.decode(value,{stream:true});let match;while((match=/\r?\n\r?\n/.exec(buffer))){const chunk=buffer.slice(0,match.index);buffer=buffer.slice(match.index+match[0].length);consume(chunk);}if(done){if(buffer.trim())consume(buffer);break;}}
    if(!ended)throw new Error(uiText('La conexión se interrumpió antes de completar la respuesta.'));
    // Only thinking: say what happened (often the output limit ran out inside the reasoning), not a bare failure.
    if(!finalText.trim()&&finalReasoning.trim())throw new Error(uiText(finishReason==='length'?'El modelo agotó su límite de salida mientras razonaba y no llegó a responder. Prueba con menos esfuerzo de razonamiento o pide la tarea por partes.':'El modelo terminó de razonar sin escribir una respuesta. Puedes pedirle que continúe.'));
    if(!finalText.trim())throw new Error(uiText('El modelo terminó sin devolver texto. Puedes regenerar la respuesta.'));
  }catch(error){
    if(reader)await reader.cancel().catch(()=>{});
    if(!generation.stopped)errorText=uiText('No se pudo completar la respuesta: ')+error.message;
  }finally {
    window.removeEventListener('val:smooth-stream-change', onSmoothChange);
    generation.contextDone=true;clearTimeout(generation.contextTimer);
    if(paintFrame)cancelAnimationFrame(paintFrame);
    if(paintTimer)clearTimeout(paintTimer);
    const reviewingLive = chatHasSelection(box) || selectingChat;
    streamComplete = !reviewingLive;
    revealOn = false;   // the end of the reply: everything that arrived is shown now
    paintedReasoning=null;paintedBubble=null;
    paintStream();
    if(generation.stopped)await waitForGenerationEnd();
    const response={role:'assistant',content:finalText,reasoning_content:finalReasoning,run_id:generation.runId,...(generation.modelConfirmed?generation.provenance:{})};
    for(const call of toolTrace)if(['drafting','validating','running','awaiting'].includes(call.status))call.status=generation.stopped?'interrupted':'missing';
    if(toolTrace.length)response.tool_trace=toolTrace;
    if(modelTurn&&!generation.stopped&&!errorText){response.model_turn=modelTurn;if(modelFinal)response.model_final=modelFinal;}
    // A stopped reply gets no final count; keep the last live measure so the meter does not go blank.
    const finalUsage=lastUsage||(generation.usage&&Number.isFinite(generation.usage.prompt_tokens)?generation.usage:null);
    if(finalUsage)response.usage={...finalUsage,limit:contextCapacity||modelContexts[requestModel]||null};
    if(generation.performance||generation.startAt){
      response.performance={...(generation.performance||{})};
      if(generation.startAt)response.performance.detail={...(generation.detail||{rounds:0,promptNew:0,cached:0,promptMs:0,generated:0,genMs:0}),
        firstMs:generation.firstAt?Math.round(generation.firstAt-generation.startAt):null,totalMs:Math.round(performance.now()-generation.startAt),
        finish:generation.stopped?'stopped':errorText?'error':finishReason||'',tools:toolTrace.length};
    }
    if(generation.stopped)response.status='stopped';else if(errorText){response.status='error';response.error=errorText;}
    if(previous&&!finalText&&!finalReasoning&&!toolTrace.length){messages[replaceIndex]=previous;note(errorText||'Generación detenida. Se conserva la respuesta anterior.');}
    else if(previous){const variants=previous.variants?.length?previous.variants.map(responseVersion):[responseVersion(previous)];variants.push(responseVersion(response));messages[replaceIndex]={...response,variants,variantIndex:variants.length-1};}
    else messages.push(response);
    showResponseMetrics(box,response.performance);
    persistConv();activeGeneration=null;renderActivity();setBusy(false);window.dismissAgentDialogs?.();
    if(typeof pollStats==='function'&&!statsStreamOk&&!statsPending)pollStats();
    if (reviewingLive) {
      const finishView = () => {
        if (box.isConnected && (chatHasSelection(box) || selectingChat)) return;
        document.removeEventListener('selectionchange', finishView);
        window.removeEventListener('pointerup', finishView);
        if (box.isConnected && !activeGeneration) renderChat();
      };
      document.addEventListener('selectionchange', finishView);
      window.addEventListener('pointerup', finishView);
      finishView();
    } else {
      renderChat();
      if (followStream && !chatHasSelection()) $('#input').focus({preventScroll:true});
    }
    if(!generation.stopped)notifyBackground(errorText?'error':'done');
    if(queuedFollowUp)setTimeout(flushQueuedFollowUp,0);
  }
}
// Notify only when the window is in the background; restore the title as soon as the user returns.
let baseDocumentTitle=document.title||'V-Agent';
function restoreDocumentTitle(){if(document.title!==baseDocumentTitle)document.title=baseDocumentTitle;}
document.addEventListener('visibilitychange',()=>{if(!document.hidden)restoreDocumentTitle();});
window.addEventListener('focus',restoreDocumentTitle);
function notifyBackground(kind){
  if(!document.hidden)return;
  let enabled=true;try{enabled=localStorage.getItem('valNotifyOnDone')!=='0';}catch{}
  if(!enabled)return;
  const labels={done:'Respuesta lista',attention:'V-Agent necesita tu respuesta',error:'La respuesta terminó con un error'};
  const prefix=kind==='attention'?'! ':kind==='error'?'× ':'✓ ';
  const chatName=$('#chatTitle')?.textContent||'V-Agent';
  document.title=prefix+chatName+' — V-Agent';
  if(typeof Notification==='function'&&Notification.permission==='granted'){
    try{const n=new Notification(uiText(labels[kind]||labels.done),{body:chatName,tag:'v-agent-turn'});n.onclick=()=>{window.focus();n.close();};}catch{}
  }
}

// One row, always: when the composer's buttons do not fit, drop labels (icons stay) in this order until they do,
// instead of letting a button wrap onto a second row. Re-run on every resize and label change.
function fitComposerRow(){
  const row=document.querySelector('.composer-tools');if(!row)return;
  const sides=[document.getElementById('composerLeft'),document.getElementById('composerRight')].filter(Boolean);
  const overflowing=()=>sides.some(side=>side.scrollWidth>side.clientWidth+1)||row.scrollWidth>row.clientWidth+1;
  const prevFit=row.dataset.fit||'';
  if(!prevFit&&!overflowing())return;
  // The access label goes last (before the model name): it says what the agent may do, and it is longer in other
  // languages ("Sandbox · Preguntar" was the first thing dropped in Spanish while the context numbers stayed).
  const steps=['ctx','tools','response','scope','model'],applied=[];   // the model name shortens last
  if(prevFit)row.dataset.fit='';
  for(const step of steps){if(!overflowing())break;applied.push(step);row.dataset.fit=applied.join(' ');}
  const nextFit=applied.join(' ');
  if((row.dataset.fit||'')!==nextFit)row.dataset.fit=nextFit;
  // With the word hidden the button would be announced as just its number, so it keeps a name of its own.
  const mcpBtn=document.getElementById('mcpBtn');
  if(mcpBtn){if(applied.includes('tools'))mcpBtn.setAttribute('aria-label',uiText('Herramientas')+' '+(document.getElementById('toolCount')?.textContent||''));else mcpBtn.removeAttribute('aria-label');}
}
if(typeof window!=='undefined'&&typeof ResizeObserver==='function'){
  const startFit=()=>{
    const row=document.querySelector('.composer-tools');if(!row||row.dataset.fitWatch)return;
    row.dataset.fitWatch='1';let timer=0;
    const queue=()=>{clearTimeout(timer);timer=setTimeout(()=>requestAnimationFrame(fitComposerRow),busy?250:0);};
    new ResizeObserver(queue).observe(row);
    new MutationObserver(queue).observe(row,{subtree:true,childList:true,characterData:true});
    queue();
  };
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',startFit);else setTimeout(startFit,0);
}
