/* ---------- ajustes ---------- */
// Any edit to a setting of an already loaded model leaves the loaded copy stale, so it lights the
// red "Aplicar y recargar" banner: one button then applies every pending change at once instead of
// reloading once per field.
function markSettingsChangedForReload() { window.markModelReloadNeeded?.(); }
function markCustomProfile() { queueModelPreferences(); S.profile="custom"; $("#workProfile").value="custom"; $("#profileNote").textContent="Tus valores personalizados."; markSettingsChangedForReload(); }
function bindSampling(id, out, key, fmt) {
  const el = $("#p_" + id), o = $("#o_" + out);
  el.value = S.sampling[key];
  o.textContent = fmt ? fmt(el.value) : el.value;
  el.oninput = () => { S.sampling[key] = Number(el.value); markCustomProfile(); o.textContent = fmt ? fmt(el.value) : el.value; saveSettings(); };
}
bindSampling("temp", "temp", "temperature", (v) => uiDecimal(v, 2));
bindSampling("topp", "topp", "top_p", (v) => uiDecimal(v, 2));
bindSampling("topk", "topk", "top_k");
bindSampling("minp", "minp", "min_p", (v) => uiDecimal(v, 2));
bindSampling("rep", "rep", "repetition_penalty", (v) => uiDecimal(v, 2));
bindSampling("presence", "presence", "presence_penalty", v=>uiDecimal(v, 1));
bindSampling("frequency", "frequency", "frequency_penalty", v=>uiDecimal(v, 1));
function apiResponseCeiling(){
  if(activeEngine!=='api')return 0;
  const model=modelCatalog.find(item=>item.id===$('#model').value);if(!model)return 0;
  const reported=Number(model.max_output_tokens),context=Number(model.context||model.reported_context);
  const maxOut=reported>0?reported:32000;
  return Math.floor(Math.min(maxOut,context>0?context:2000000,2000000));
}
function applyApiResponseMaximum(){
  if(activeEngine!=='api'||$('#p_max').value!=='0')return false;
  const ceiling=apiResponseCeiling();if(!(ceiling>0))return false;
  S.sampling.max_tokens=ceiling;$('#p_max').value=ceiling;
  $('#p_max').title=uiText('Máximo permitido para este modelo según la API.');
  markCustomProfile();saveSettings();return true;
}
$("#p_max").value = S.sampling.max_tokens;
$("#p_max").oninput = () => { S.sampling.max_tokens = Number($("#p_max").value) || 0; markCustomProfile(); if($("#p_max").value==='0')applyApiResponseMaximum(); saveSettings(); };
$("#p_max").onchange = () => { applyApiResponseMaximum(); };
$("#p_seed").value = S.sampling.seed;
$("#p_seed").oninput = () => { S.sampling.seed = Number($("#p_seed").value) || 0; markCustomProfile(); saveSettings(); };
$("#effort").value = S.effort;
$("#effort").onchange = () => { S.effort = $("#effort").value; markCustomProfile(); saveSettings(); syncComposerLabels(); };
$("#preserveThinking").checked = S.preserve_thinking !== false;
$("#preserveThinking").onchange = () => { S.preserve_thinking = $("#preserveThinking").checked; markCustomProfile(); saveSettings(); };
$("#keepCurrentThinking").checked = S.keep_current_thinking === true;
$("#keepCurrentThinking").onchange = () => { S.keep_current_thinking = $("#keepCurrentThinking").checked; markSettingsChangedForReload(); saveSettings(); };
$("#allowLocalSubagentCacheReset").checked = S.allow_local_subagent_cache_reset === true;
$("#allowLocalSubagentCacheReset").onchange = () => { S.allow_local_subagent_cache_reset = $("#allowLocalSubagentCacheReset").checked; markSettingsChangedForReload(); saveSettings(); };
$("#keepToolsOnWrapUp").checked = S.keep_tools_on_wrap_up !== false;
$("#keepToolsOnWrapUp").onchange = () => { S.keep_tools_on_wrap_up = $("#keepToolsOnWrapUp").checked; markSettingsChangedForReload(); saveSettings(); };

for (const k of Object.keys(DEF_FUNCS)) {
  const el = $("#f_" + k);
  el.checked = !!S.functions[k];
  el.onchange = () => { S.functions[k] = el.checked; if(k==='admin'&&!el.checked)requestJSON('/api/harness/admin/stop',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}',signal:AbortSignal.timeout(10000)}).catch(()=>{}); if(typeof syncFunctionControls==='function')syncFunctionControls(); syncServerSwitches(); if(typeof syncAgentControls==='function')syncAgentControls(); saveSettings(); };
}
const learningBox = document.getElementById('f_learning');
if (learningBox) {
  learningBox.checked = S.learning === true;
  learningBox.onchange = () => {
    S.learning = learningBox.checked; saveSettings();
    const other = document.getElementById('autoLearning'); if (other) other.checked = S.learning;
    if (typeof syncCapabilityPolicyUI === 'function') syncCapabilityPolicyUI();
  };
}
function syncServerSwitches() {
  syncComposerMenu();
  updateToolCount();
  for(const [id,keys] of [['s_ddg',['search','visit']],['s_pc',['files','shell'].filter(funcAccessReady)]]) {
    const count=keys.filter(key=>effectiveFunc(key)).length;$('#'+id).checked=keys.length>0&&count===keys.length;$('#'+id).indeterminate=count>0&&count<keys.length;
  }
  if(typeof syncCapabilityPolicyUI==='function')syncCapabilityPolicyUI();
}
$("#s_ddg").onchange = () => {
  S.functions.search = S.functions.visit = $("#s_ddg").checked;
  syncServerSwitches();saveSettings();syncFunctionControls();syncAgentControls();
};
$("#s_pc").onchange = () => {
  const on = $("#s_pc").checked;
  S.functions.files = on;
  S.functions.shell = on && funcAccessReady('shell');
  syncServerSwitches();saveSettings();syncFunctionControls();syncAgentControls();
};
syncServerSwitches();
// Small switch in the tools window header: "Bajo demanda" replaces the tool schemas with the two bridges.
const deferButton=$('#deferToolsBtn');
let deferChanging=false;
let deferRevision=0;
if(deferButton){deferButton.disabled=true;deferButton.setAttribute('aria-busy','true');}
async function syncDeferTools(){
  if(!deferButton||deferChanging)return;
  const revision=++deferRevision;
  deferButton.title=uiText('Envía solo unas pocas herramientas y carga las demás cuando se usan; ahorra tokens en cada mensaje.');
  try{
    const data=await requestJSON('/api/harness/mcp-options');
    // A click may have saved a newer value while this read was in flight; never overwrite it.
    if(revision!==deferRevision||deferChanging)return;
    const on=!!(data.tools&&data.tools.defer);
    const prev=deferButton.getAttribute('aria-checked');
    deferButton.setAttribute('aria-checked',String(on));
    const box=document.getElementById('mcpopt-tools-defer');if(box)box.checked=on;
    if(prev!==String(on)||(lastToolCost&&Boolean(lastToolCost.tool_defer)!==on))refreshToolCost();
  }catch{}finally{
    if(revision===deferRevision&&!deferChanging){deferButton.disabled=false;deferButton.removeAttribute('aria-busy');}
  }
}
function refreshToolCost(){toolCostRequestKey='';lastToolCost=null;updateToolCount();}
window.syncDeferTools=syncDeferTools;
window.refreshToolCost=refreshToolCost;
if(deferButton){
  // Load the persisted value before the window opens, so the first click never inverts an
  // unloaded aria-checked="false" instead of the real server value (which looked like needing a double click).
  syncDeferTools();
  $('#toolsWindow')?.addEventListener('fw:open',()=>{syncDeferTools();if(typeof pollMCP==='function')pollMCP();});
  deferButton.onclick=async()=>{
    if(deferChanging)return;
    deferChanging=true;
    const revision=++deferRevision;
    deferButton.disabled=true;deferButton.setAttribute('aria-busy','true');
    try{
      const data=await requestJSON('/api/harness/mcp-options');
      data.tools={...(data.tools||{}),defer:!(data.tools&&data.tools.defer)};
      const saved=await requestJSON('/api/harness/mcp-options',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
      const on=!!(saved.tools&&saved.tools.defer);
      deferButton.setAttribute('aria-checked',String(on));
      const box=document.getElementById('mcpopt-tools-defer');if(box)box.checked=on;
      if(typeof busy!=='undefined'&&busy)note(uiText('Herramientas bajo demanda se aplicará al siguiente mensaje. La respuesta en curso ya tiene sus herramientas.'));
      refreshToolCost();
    }catch(error){note(error.message);}
    finally{
      if(revision===deferRevision){deferChanging=false;deferButton.disabled=false;deferButton.removeAttribute('aria-busy');}
    }
  };
}
function syncModelPicker() { updateControls(); }
$("#model").onchange = () => { S.model = $("#model").value; syncContextSelection(); syncDraftSettings(); $("#modelStatus").textContent=""; syncModelPicker(); restoreModelPreferences(); applyApiResponseMaximum(); saveSettings(); updateControls(); };
$("#refreshModels").onclick=async()=>{if(refuseWhileBusy())return;if(activeEngine!=='api'){await loadModels();return;}setEngineBusy(true);try{engineSnapshot=await requestJSON('/api/harness/connect',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}',signal:AbortSignal.timeout(120000)});await loadModels();}catch(error){note(error.message);}finally{setEngineBusy(false);}};
function syncProfileControls() {
  for (const [id,key,digits] of [["temp","temperature",2],["topp","top_p",2],["topk","top_k",0],["minp","min_p",2],["rep","repetition_penalty",2],["presence","presence_penalty",1],["frequency","frequency_penalty",1]]) {
    $("#p_"+id).value=S.sampling[key]; $("#o_"+id).textContent=digits?uiDecimal(S.sampling[key],digits):String(Number(S.sampling[key]));
  }
  $("#p_max").value=S.sampling.max_tokens;$("#p_seed").value=S.sampling.seed;$("#p_rounds").value=S.rounds;$("#effort").value=S.effort;
  $("#preserveThinking").checked=S.preserve_thinking!==false;
  $("#keepCurrentThinking").checked=S.keep_current_thinking===true;
  $("#allowLocalSubagentCacheReset").checked=S.allow_local_subagent_cache_reset===true;
  $("#keepToolsOnWrapUp").checked=S.keep_tools_on_wrap_up!==false;
  $("#workProfile").value=S.profile;
  for(const k of Object.keys(DEF_FUNCS)) $("#f_"+k).checked=!!S.functions[k];
  syncServerSwitches();syncComposerLabels();
}
function applyWorkProfile(profile,changeTools=true) {
  S.profile=["code","agent","research","custom"].includes(profile)?profile:"code";
  if(S.profile!=="custom") {
    const entry=(modelProfiles[$("#model").value] || baseProfiles)[S.profile];
    if(entry){ S.sampling={...DEF_SAMPLING,...entry.sampling};S.effort=entry.effort;S.rounds=entry.rounds; }
  }
  $("#profileNote").textContent=S.profile==="custom"?"Tus valores personalizados.":"Perfil adaptado al modelo. Puedes ajustar cualquier valor; las herramientas del equipo se controlan por separado.";
  syncProfileControls();saveSettings();
}
$("#workProfile").onchange=()=>{applyWorkProfile($("#workProfile").value,true);queueModelPreferences();};
$("#p_rounds").value=S.rounds;
$("#p_rounds").onchange=()=>{S.rounds=Math.min(100,Math.max(2,Number($("#p_rounds").value)||50));markCustomProfile();saveSettings();};
async function pollMCP() {
  const health = $('#mcpHealth');
  try {
    const selection=herramientasActivas(),profile=S.agentProfile||'balanced';const data = await requestJSON('/api/mcp?on=' + encodeURIComponent(selection)+'&agent_profile='+encodeURIComponent(profile));
    if(selection!==herramientasActivas()||profile!==(S.agentProfile||'balanced'))return;
    const accessMode=data.access?.mode||pcAccess.mode;
    const deferKey=data.tool_defer===true?'1':($('#deferToolsBtn')?.getAttribute('aria-checked')==='true'?'1':'0');
    const costKey=selection+'|'+profile+'|'+accessMode+'|defer:'+deferKey;
    if(typeof data.active_tools==='number'){
      toolCostRequestKey=costKey;
      lastToolCost={...data,signature:costKey};
      toolCostCache.set(costKey,lastToolCost);
    }
    if (data.access && !accessChanging && (!S.pcAccessMode || data.access.mode === S.pcAccessMode)) {
      const nextAccess = {...data.access,isolation:data.access.isolation||pcAccess.isolation};
      const changed = nextAccess.mode!==pcAccess.mode || nextAccess.root!==pcAccess.root || nextAccess.isolation?.available!==pcAccess.isolation?.available;
      pcAccess = nextAccess;
      if(changed)syncAccessControls();
    } else if (data.access?.isolation) {
      pcAccess.isolation = data.access.isolation;
    }
    health.replaceChildren(...(data.servers || []).map(server => {
      const row = document.createElement('div');
      row.className = 'mcp-server-row';
      row.dataset.state = server.error ? 'error' : server.status;
      const dot = document.createElement('span');
      dot.className = 'status-dot';
      dot.setAttribute('aria-hidden', 'true');
      const name = document.createElement('span');
      name.textContent = {pc: 'Equipo local', search: 'Internet', duckduckgo: 'Internet'}[server.name] || server.name;
      const state = document.createElement('small');
      state.textContent = server.status === 'ready' ? 'Conectado · ' + (server.tools?.length || 0) + ' herramientas'
        : server.error ? 'Error' : 'Sin conexión';
      row.append(dot, name, state);
      if (server.error) {
        const details = document.createElement('p');
        details.textContent = server.error;
        row.append(details);
      }
      return row;
    }));
    if (!health.children.length) health.textContent = 'Sin servidores configurados.';
    if($('#connectionsCount'))$('#connectionsCount').textContent=(data.servers||[]).filter(server=>server.status==='ready').length+'/'+(data.servers||[]).length;
    if((data.servers||[]).some(server=>server.error)&&$('#mcpConnections'))$('#mcpConnections').open=true;
    pintarToolCost(data);
  } catch {
    health.textContent = 'No se pudo comprobar la conexión con los servidores.';
  }
}
$("#mcpReconnect").onclick=async()=>{if(refuseWhileBusy())return;setEngineBusy(true);$("#mcpHealth").textContent="Reconectando…";try{await requestJSON("/api/mcp/reconnect",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});await pollMCP();}catch(e){$("#mcpHealth").textContent=e.message;}finally{setEngineBusy(false);}};
pollMCP();
function syncAccessControls(){
  $('#pcAccess').value=pcAccess.mode;
  syncWorkspacePath();
  $('#accessStatus').textContent=pcAccess.mode==='sandbox'?(pcAccess.isolation?.available?'Archivos en la carpeta de trabajo. CMD y PowerShell aislados disponibles; sin red.':'Archivos en la carpeta de trabajo. Comandos aislados no disponibles.'):'Acceso a toda la PC habilitado.';
  if(typeof syncFunctionControls==='function')syncFunctionControls();
  updateControls();syncServerSwitches();
  $('#scopeLabel').textContent=uiText(pcAccess.mode==='full_pc'?'Toda la PC':'Sandbox')+' · '+uiText(S.permissionMode==='ask'?'Preguntar':S.permissionMode==='auto'?'Confirmar cambios':'Automático');
  $('#scopeBtn').dataset.scope=pcAccess.mode;
  $('#scopeBtn').setAttribute('aria-label','Acceso del agente: '+$('#scopeLabel').textContent+'. Cambiar acceso');
  if(typeof window.refreshConsoleAccess==='function')window.refreshConsoleAccess();
}
$('#pcAccess').onchange=async()=>{
  const mode=$('#pcAccess').value;if(busy||engineBusy||accessChanging){syncAccessControls();return;}
  accessChanging=true;updateControls();
  try{pcAccess=await requestJSON('/api/access',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode})});S.pcAccessMode=pcAccess.mode;saveSettings();}
  catch(error){note(error.message);}
  finally{accessChanging=false;syncAccessControls();pollMCP();}
};
syncAccessControls();
document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible')pollMCP();});

function toolCostKey() {
  return herramientasActivas() + '|' + (S.agentProfile || 'balanced') + '|' + pcAccess.mode + '|defer:' + ($('#deferToolsBtn')?.getAttribute('aria-checked') === 'true' ? '1' : '0');
}
function updateToolCount() {
  const signature = typeof toolCostKey === 'function' ? toolCostKey() : ((S.agentProfile || 'balanced') + '|' + pcAccess.mode);
  const cached=toolCostCache.get(signature);
  if(cached&&typeof cached.active_tools==='number'){
    // Switching back to a mode already measured shows its real count immediately; refreshing
    // the full token estimate continues in the background.
    lastToolCost=cached;$("#toolCount").textContent=String(cached.active_tools);
    consultarToolCost();
    return;
  }
  if (lastToolCost && (!('signature' in lastToolCost) || lastToolCost.signature === signature) && typeof lastToolCost.active_tools === 'number') {
    $("#toolCount").textContent = String(lastToolCost.active_tools);
    consultarToolCost();
    return;
  }
  const CUENTA = {files:13, search:1, visit:1, shell:pcAccess.mode==='full_pc'?5:1, browser:1, console:1, web:2, computer:9, admin:4, memory:1, history:2, skills:3, ask_user:1, plan:1, subagent:1, goal:1, schedule:1};
  const profile = currentAgentMode();
  $("#toolCount").textContent = Object.entries(S.functions).filter(([k,v]) =>
    k !== "date" && v && modeAllowsFunc(k, profile) && funcAccessReady(k)
  ).reduce((n,[k]) => n + (CUENTA[k]||1),0);
  consultarToolCost();
}
function herramientasActivas(){const profile=currentAgentMode();return Object.entries(S.functions).filter(([k,v])=>k!=='date'&&v&&modeAllowsFunc(k,profile)&&funcAccessReady(k)).map(([k])=>k).sort().join(',');}
async function consultarToolCost(){
  const activo=herramientasActivas(),profile=S.agentProfile||'balanced',signature=typeof toolCostKey==='function'?toolCostKey():(activo+'|'+profile+'|'+pcAccess.mode);
  if(signature===toolCostRequestKey){if(lastToolCost&&lastToolCost.signature===signature&&typeof lastToolCost.active_tools==='number')$('#toolCount').textContent=String(lastToolCost.active_tools);return;}            // same set: no volver a medir por cada ajuste de muestreo
  toolCostRequestKey=signature;$('#mcpTokens').textContent=uiText(activo?'Calculando herramientas…':'Sin herramientas activas: no se inyecta bloque de tools.');
  clearTimeout(toolCostTimer);toolCostTimer=setTimeout(async()=>{
    try{const d=await requestJSON('/api/mcp?on='+encodeURIComponent(activo)+'&agent_profile='+encodeURIComponent(profile),{cache:'no-store',signal:AbortSignal.timeout(60000)});if(signature===toolCostKey())pintarToolCost(d,signature);}
    catch{if(toolCostRequestKey===signature){toolCostRequestKey='';$('#mcpTokens').textContent='';}}
  },500);
}
function pintarToolCost(p,signature=toolCostKey()){
  lastToolCost=p&&typeof p==='object'?{...p,signature}:p;
  if(lastToolCost&&typeof lastToolCost.active_tools==='number')toolCostCache.set(signature,lastToolCost);
  const el=$('#mcpTokens');if(!el)return;
  if(!p||p.tool_tokens_error){el.textContent=p&&p.tool_tokens_error?('No se pudo medir el coste de las herramientas: '+p.tool_tokens_error):'';el.dataset.bad=p&&p.tool_tokens_error?'1':'';return;}
  const total=p.active_tools||0;$('#toolCount').textContent=String(total);const tokens=p.tool_tokens||0;
  if(!total){el.textContent='Sin herramientas activas: no se inyecta bloque de tools.';el.dataset.bad='';return;}
  el.textContent=`${total} ${uiText(total===1?'Herramienta':'herramientas').toLocaleLowerCase()} · ~${formatTokens(tokens)} ${uiText('tokens en el prompt')}${p.tool_tokens_approximate?' ('+uiText('estimado')+')':''}`;
  el.title='';el.dataset.bad='';
}
function themeUnit(key) {return ['alpha','composerAlpha','drawerAlpha','outsideOpacity','textShadow','responseOpacity','strength','grain','border','lineHeight','uiScale'].includes(key)?'%':key==='angle'?'°':'px';}
function composerMotionDuration(){
  if(matchMedia('(prefers-reduced-motion: reduce)').matches)return 0;
  const raw=parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--motion-duration'));
  const base=Number.isFinite(raw)?Math.max(0,raw):420;
  return base<10?0:Math.min(460,Math.max(120,Math.round(base*0.65)));
}
function applyComposerLayout(animate=false){
  const layout=TH.composerLayout;
  const beforeRects=new Map();
  if(animate){
    for(const id of COMPOSER_IDS){
      const el=$('#'+id);
      if(el&&el.getClientRects().length)beforeRects.set(id,el.getBoundingClientRect());
    }
  }
  for(const side of ['left','right']){
    const group=$(side==='left'?'#composerLeft':'#composerRight');
    if(!group)continue;
    let pos=0;
    for(const id of layout[side]){
      const button=$('#'+id);
      if(!button)continue;
      if(group.children[pos]!==button)group.insertBefore(button,group.children[pos]||null);
      pos+=1;
    }
  }
  if(animate&&beforeRects.size){
    const duration=composerMotionDuration();
    if(duration>0){
      for(const [id,prev] of beforeRects){
        const el=$('#'+id);if(!el||!el.animate||!el.getClientRects().length)continue;
        const next=el.getBoundingClientRect();
        const dx=prev.left-next.left,dy=prev.top-next.top;
        if(Math.abs(dx)<1&&Math.abs(dy)<1)continue;
        el.animate([{transform:`translate(${dx}px,${dy}px)`},{transform:'none'}],{duration,easing:'cubic-bezier(.2,.8,.2,1)'});
      }
    }
  }
  $('#chatwrap').dataset.raised=String(layout.emptyRaised);
  $('#emptyComposerRaised').checked=layout.emptyRaised;
  renderComposerEditor();
}
function changeComposerControl(id,side,before=null,animate=true){
  if(busy||engineBusy||!COMPOSER_IDS.includes(id)||!['left','right'].includes(side)||id===before)return;
  const next=structuredClone(TH.composerLayout);
  for(const key of ['left','right'])next[key]=next[key].filter(value=>value!==id);
  const index=before?next[side].indexOf(before):-1;
  next[side].splice(index<0?next[side].length:index,0,id);
  const changed=JSON.stringify(next)!==JSON.stringify(TH.composerLayout);
  if(!changed)return;
  TH.composerLayout=next;
  applyComposerLayout(animate);
  applyTheme();
}
function renderComposerEditor(){
  const editor=$('#composerLayoutEditor'),layout=TH.composerLayout,signature=JSON.stringify(layout)+'|'+busy+'|'+engineBusy;
  if(editor.dataset.signature===signature)return;
  editor.dataset.signature=signature;editor.replaceChildren();
  for(const side of ['left','right']){
    const title=document.createElement('div');title.className='layout-divider';title.textContent=side==='left'?'Izquierda':'Derecha';editor.append(title);
    layout[side].forEach((id,index)=>{
      const row=document.createElement('div');row.className='layout-item';row.dataset.control=id;
      const name=document.createElement('span');name.className='layout-label';name.textContent=COMPOSER_LABELS[id];
      const select=document.createElement('select');select.setAttribute('aria-label','Lado de '+COMPOSER_LABELS[id]);select.add(new Option('Izquierda','left'));select.add(new Option('Derecha','right'));select.value=side;
      select.disabled=busy||engineBusy;select.onchange=()=>{changeComposerControl(id,select.value,null,true);editor.querySelector('[data-control="'+id+'"] select')?.focus({preventScroll:true});};row.append(name,select);
      for(const [symbol,label,delta,dir] of [['↑','Subir',-1,'up'],['↓','Bajar',1,'down']]){
        const button=document.createElement('button');button.type='button';button.textContent=symbol;button.dataset.move=dir;button.setAttribute('aria-label',label+' '+COMPOSER_LABELS[id]);button.disabled=busy||engineBusy||(delta<0?index===0:index===layout[side].length-1);
        button.onclick=()=>{const before=layout[side][index+(delta<0?-1:2)]||null;changeComposerControl(id,side,before,true);editor.querySelector('[data-control="'+id+'"] button[data-move="'+dir+'"]')?.focus({preventScroll:true});};row.append(button);
      }
      editor.append(row);
    });
  }
}
const composerDropIndicator=document.createElement('span');
composerDropIndicator.className='composer-drop-indicator';
composerDropIndicator.setAttribute('aria-hidden','true');
let composerDropPlan=null,draggingButtonEl=null;
function finishComposerDrag(){
  draggingControl=null;composerDropPlan=null;
  if(draggingButtonEl){draggingButtonEl.classList.remove('is-dragging','is-dragging-hidden');draggingButtonEl=null;}
  composerDropIndicator.remove();
  composerDropIndicator.textContent='';
  composerDropIndicator.style.width='';composerDropIndicator.style.height='';
  $('.composer-tools')?.classList.remove('dragging');
  document.querySelectorAll('.composer-tools .is-dragging,.composer-tools .is-dragging-hidden').forEach(node=>node.classList.remove('is-dragging','is-dragging-hidden'));
  document.querySelectorAll('.composer-tools .drop-zone-active').forEach(node=>node.classList.remove('drop-zone-active'));
}
function computeComposerDrop(group,clientX,clientY,draggedId){
  const items=[...group.children].filter(node=>node!==composerDropIndicator&&node.id&&COMPOSER_IDS.includes(node.id)&&node.id!==draggedId&&!node.hidden&&node.getClientRects().length);
  for(const item of items){
    const box=item.getBoundingClientRect();
    if(clientY<box.top)return item;
    if(clientY<=box.bottom&&clientX<box.left+box.width/2)return item;
  }
  return null;
}
function showComposerDrop(group,clientX,clientY){
  if(!draggingControl||!group)return;
  const beforeEl=computeComposerDrop(group,clientX,clientY,draggingControl);
  const side=group.dataset.composerSide,beforeId=beforeEl?beforeEl.id:null;
  for(const zone of document.querySelectorAll('[data-composer-side]'))zone.classList.toggle('drop-zone-active',zone===group);
  if(composerDropPlan&&composerDropPlan.side===side&&composerDropPlan.before===beforeId&&composerDropIndicator.parentElement===group)return;
  composerDropPlan={side,before:beforeId};
  const beforeRects=new Map();
  const duration=composerMotionDuration();
  if(duration>0){
    for(const id of COMPOSER_IDS){
      if(id===draggingControl)continue;
      const el=$('#'+id);if(el&&el.getClientRects().length)beforeRects.set(id,el.getBoundingClientRect());
    }
  }
  if(beforeEl){
    group.insertBefore(composerDropIndicator,beforeEl);
  }else{
    group.append(composerDropIndicator);
  }
  if(duration>0&&beforeRects.size){
    const shiftDur=Math.min(260,Math.max(110,Math.round(duration*0.65)));
    for(const [id,prev] of beforeRects){
      const el=$('#'+id);if(!el||!el.animate||!el.getClientRects().length)continue;
      const next=el.getBoundingClientRect(),dx=prev.left-next.left,dy=prev.top-next.top;
      if(Math.abs(dx)<1&&Math.abs(dy)<1)continue;
      el.animate([{transform:`translate(${dx}px,${dy}px)`},{transform:'none'}],{duration:shiftDur,easing:'cubic-bezier(.2,.8,.2,1)'});
    }
  }
}
function bindComposerButtonDrag(button){
  if(!button||button.dataset.dragBound==='1')return;
  button.dataset.dragBound='1';
  if(button.getAttribute('draggable')==='true')button.removeAttribute('draggable');
  let gesture=null;
  const lostFocus=event=>{if(event.target===window)cancel();};
  function suppressComposerClick(){
    const swallow=event=>{
      if(event.isTrusted){event.preventDefault();event.stopPropagation();}
      button.removeEventListener('click',swallow,true);
    };
    button.addEventListener('click',swallow,true);
    setTimeout(()=>button.removeEventListener('click',swallow,true),300);
  }
  function stopGesture(){
    if(!gesture)return;
    document.removeEventListener('pointermove',move,true);
    document.removeEventListener('pointerup',up,true);
    document.removeEventListener('pointercancel',cancel,true);
    window.removeEventListener('blur',lostFocus,true);
    try{if(gesture.pointerId!=null&&button.hasPointerCapture?.(gesture.pointerId))button.releasePointerCapture(gesture.pointerId);}catch{}
    gesture=null;
  }
  function withinToolbar(x,y){
    const bar=$('.composer-tools');if(!bar)return false;
    const box=bar.getBoundingClientRect();
    return x>=box.left-28&&x<=box.right+28&&y>=box.top-48&&y<=box.bottom+48;
  }
  function clearDropHover(){
    composerDropPlan=null;
    composerDropIndicator.remove();
    document.querySelectorAll('.composer-tools .drop-zone-active').forEach(node=>node.classList.remove('drop-zone-active'));
  }
  function move(event){
    if(!gesture||event.pointerId!==gesture.pointerId)return;
    const dx=event.clientX-gesture.x,dy=event.clientY-gesture.y;
    if(!gesture.active){
      if(Math.hypot(dx,dy)<10)return;
      gesture.active=true;
      draggingControl=button.id;draggingButtonEl=button;
      const rect=button.getBoundingClientRect();
      composerDropIndicator.style.width=Math.max(38,Math.round(rect.width))+'px';
      composerDropIndicator.style.height=Math.max(28,Math.round(rect.height))+'px';
      composerDropIndicator.textContent=rect.width>=58?uiText(COMPOSER_LABELS[button.id]||''):'';
      $('.composer-tools')?.classList.add('dragging');
      button.classList.add('is-dragging');
      try{button.setPointerCapture?.(event.pointerId);}catch{}
      gesture.inside=withinToolbar(event.clientX,event.clientY);
      if(gesture.inside)showComposerDrop(button.parentElement?.matches?.('[data-composer-side]')?button.parentElement:null,event.clientX,event.clientY);
      requestAnimationFrame(()=>{
        if(draggingControl!==button.id)return;
        button.classList.add('is-dragging-hidden');
        const parent=button.parentElement;
        if(parent?.matches?.('[data-composer-side]')&&gesture?.inside&&!composerDropPlan){
          parent.insertBefore(composerDropIndicator,button);
          composerDropPlan={side:parent.dataset.composerSide,before:button.nextElementSibling?.id||null};
        }
      });
    }
    event.preventDefault();
    gesture.inside=withinToolbar(event.clientX,event.clientY);
    if(!gesture.inside){clearDropHover();return;}
    const hit=document.elementFromPoint?.(event.clientX,event.clientY);
    let group=hit?.closest?.('[data-composer-side]');
    if(!group){
      const right=$('#composerRight'),rbox=right?.getBoundingClientRect();
      group=(rbox&&event.clientX>=rbox.left-24)?right:$('#composerLeft');
    }
    if(group)showComposerDrop(group,event.clientX,event.clientY);
  }
  function up(event){
    if(!gesture||event.pointerId!==gesture.pointerId)return;
    const g=gesture,plan=gesture.active?composerDropPlan:null;
    stopGesture();
    if(!g.active)return;
    event.preventDefault();
    suppressComposerClick();
    const id=g.id;
    finishComposerDrag();
    if(plan)changeComposerControl(id,plan.side,plan.before,true);
  }
  function cancel(){
    if(!gesture)return;
    const active=gesture.active;
    stopGesture();
    if(active)finishComposerDrag();
  }
  button.addEventListener('pointerdown',event=>{
    if(event.button!==0||event.buttons===0||button.disabled||busy||engineBusy)return;
    if(gesture){if(event.pointerId!==gesture.pointerId)return;cancel();}
    gesture={pointerId:event.pointerId,x:event.clientX,y:event.clientY,id:button.id,active:false};
    document.addEventListener('pointermove',move,true);
    document.addEventListener('pointerup',up,true);
    document.addEventListener('pointercancel',cancel,true);
    window.addEventListener('blur',lostFocus,true);
  });
}
for(const id of COMPOSER_IDS)bindComposerButtonDrag($('#'+id));
$('#emptyComposerRaised').onchange=()=>{TH.composerLayout={...TH.composerLayout,emptyRaised:$('#emptyComposerRaised').checked};applyTheme();};
$('#resetComposerLayout').onclick=async()=>{if(!await valConfirm({title:'Restablecer',confirm:'Restablecer',danger:true}))return;TH.composerLayout=structuredClone(DEFAULT_COMPOSER);applyComposerLayout(true);applyTheme();};
function applyTopbarLayout(animate=false){
  const bar=$('.topbar .top-actions');if(!bar||!Array.isArray(TH.topbarLayout))return;
  const beforeRects=new Map();
  if(animate){
    for(const id of TOPBAR_IDS){
      const el=$('#'+id);if(el&&el.getClientRects().length)beforeRects.set(id,el.getBoundingClientRect());
    }
  }
  let pos=0;
  for(const id of TH.topbarLayout){
    const button=$('#'+id);if(!button)continue;
    if(bar.children[pos]!==button)bar.insertBefore(button,bar.children[pos]||null);
    pos+=1;
  }
  if(animate&&beforeRects.size){
    const duration=composerMotionDuration();
    if(duration>0){
      for(const [id,prev] of beforeRects){
        const el=$('#'+id);if(!el||!el.animate||!el.getClientRects().length)continue;
        const next=el.getBoundingClientRect(),dx=prev.left-next.left,dy=prev.top-next.top;
        if(Math.abs(dx)<1&&Math.abs(dy)<1)continue;
        el.animate([{transform:`translate(${dx}px,${dy}px)`},{transform:'none'}],{duration,easing:'cubic-bezier(.2,.8,.2,1)'});
      }
    }
  }
}
function changeTopbarControl(id,before=null,animate=true){
  if(!TOPBAR_IDS.includes(id)||id===before)return;
  const current=normalizeTopbar(TH.topbarLayout);
  const next=current.filter(value=>value!==id);
  const index=before?next.indexOf(before):-1;
  next.splice(index<0?next.length:index,0,id);
  if(JSON.stringify(next)===JSON.stringify(current))return;
  TH.topbarLayout=next;
  applyTopbarLayout(animate);
  applyTheme();
}
const topbarDropIndicator=document.createElement('span');
topbarDropIndicator.className='topbar-drop-indicator';
topbarDropIndicator.setAttribute('aria-hidden','true');
let draggingTopbarId=null,topbarDropBefore=null,topbarDropActive=false,draggingTopbarEl=null;
function finishTopbarDrag(){
  draggingTopbarId=null;topbarDropBefore=null;topbarDropActive=false;
  if(draggingTopbarEl){draggingTopbarEl.classList.remove('is-dragging','is-dragging-hidden');draggingTopbarEl=null;}
  topbarDropIndicator.remove();
  topbarDropIndicator.style.width='';topbarDropIndicator.style.height='';
  $('.topbar .top-actions')?.classList.remove('dragging');
  document.querySelectorAll('.topbar .top-actions .is-dragging,.topbar .top-actions .is-dragging-hidden').forEach(node=>node.classList.remove('is-dragging','is-dragging-hidden'));
}
function computeTopbarDrop(bar,clientX,draggedId){
  const items=[...bar.children].filter(node=>node!==topbarDropIndicator&&node.id&&TOPBAR_IDS.includes(node.id)&&node.id!==draggedId&&!node.hidden&&node.getClientRects().length);
  for(const item of items){
    const box=item.getBoundingClientRect();
    if(clientX<box.left+box.width/2)return item;
  }
  return null;
}
function showTopbarDrop(bar,clientX){
  if(!draggingTopbarId||!bar)return;
  const beforeEl=computeTopbarDrop(bar,clientX,draggingTopbarId);
  const beforeId=beforeEl?beforeEl.id:null;
  if(topbarDropActive&&topbarDropBefore===beforeId&&topbarDropIndicator.parentElement===bar)return;
  topbarDropActive=true;topbarDropBefore=beforeId;
  const beforeRects=new Map();
  const duration=composerMotionDuration();
  if(duration>0){
    for(const id of TOPBAR_IDS){
      if(id===draggingTopbarId)continue;
      const el=$('#'+id);if(el&&el.getClientRects().length)beforeRects.set(id,el.getBoundingClientRect());
    }
  }
  if(beforeEl)bar.insertBefore(topbarDropIndicator,beforeEl);
  else bar.append(topbarDropIndicator);
  if(duration>0&&beforeRects.size){
    const shiftDur=Math.min(260,Math.max(110,Math.round(duration*0.65)));
    for(const [id,prev] of beforeRects){
      const el=$('#'+id);if(!el||!el.animate||!el.getClientRects().length)continue;
      const next=el.getBoundingClientRect(),dx=prev.left-next.left,dy=prev.top-next.top;
      if(Math.abs(dx)<1&&Math.abs(dy)<1)continue;
      el.animate([{transform:`translate(${dx}px,${dy}px)`},{transform:'none'}],{duration:shiftDur,easing:'cubic-bezier(.2,.8,.2,1)'});
    }
  }
}
function bindTopbarButtonDrag(button){
  if(!button||button.dataset.dragBound==='1')return;
  button.dataset.dragBound='1';
  if(button.getAttribute('draggable')==='true')button.removeAttribute('draggable');
  let gesture=null;
  const lostFocus=event=>{if(event.target===window)cancel();};
  const onKey=event=>{if(event.key==='Escape'){event.preventDefault();cancel();}};
  function suppressTopbarClick(){
    const swallow=event=>{
      if(event.isTrusted){event.preventDefault();event.stopPropagation();}
      button.removeEventListener('click',swallow,true);
    };
    button.addEventListener('click',swallow,true);
    setTimeout(()=>button.removeEventListener('click',swallow,true),300);
  }
  function stopGesture(){
    if(!gesture)return;
    document.removeEventListener('pointermove',move,true);
    document.removeEventListener('pointerup',up,true);
    document.removeEventListener('pointercancel',cancel,true);
    document.removeEventListener('keydown',onKey,true);
    window.removeEventListener('blur',lostFocus,true);
    try{if(gesture.pointerId!=null&&button.hasPointerCapture?.(gesture.pointerId))button.releasePointerCapture(gesture.pointerId);}catch{}
    gesture=null;
  }
  function withinTopbar(x,y){
    const bar=$('.topbar .top-actions');if(!bar)return false;
    const box=bar.getBoundingClientRect();
    return x>=box.left-28&&x<=box.right+28&&y>=box.top-28&&y<=box.bottom+28;
  }
  function clearDropHover(){
    topbarDropActive=false;topbarDropBefore=null;
    topbarDropIndicator.remove();
  }
  function move(event){
    if(!gesture||event.pointerId!==gesture.pointerId)return;
    const bar=$('.topbar .top-actions');if(!bar)return;
    const dx=event.clientX-gesture.x,dy=event.clientY-gesture.y;
    if(!gesture.active){
      if(Math.hypot(dx,dy)<10)return;
      gesture.active=true;
      draggingTopbarId=button.id;draggingTopbarEl=button;
      const rect=button.getBoundingClientRect();
      topbarDropIndicator.style.width=Math.max(28,Math.round(rect.width))+'px';
      topbarDropIndicator.style.height=Math.max(28,Math.round(rect.height))+'px';
      bar.classList.add('dragging');
      button.classList.add('is-dragging');
      try{button.setPointerCapture?.(event.pointerId);}catch{}
      gesture.inside=withinTopbar(event.clientX,event.clientY);
      if(gesture.inside)showTopbarDrop(bar,event.clientX);
      requestAnimationFrame(()=>{
        if(draggingTopbarId!==button.id)return;
        button.classList.add('is-dragging-hidden');
        if(gesture?.inside&&!topbarDropActive&&button.parentElement===bar){
          const nextBtn=[...bar.children].find(node=>node!==topbarDropIndicator&&node.compareDocumentPosition&&button.compareDocumentPosition(node)&4&&TOPBAR_IDS.includes(node.id)&&!node.hidden);
          bar.insertBefore(topbarDropIndicator,button);
          topbarDropActive=true;topbarDropBefore=nextBtn?nextBtn.id:null;
        }
      });
    }
    event.preventDefault();
    gesture.inside=withinTopbar(event.clientX,event.clientY);
    if(!gesture.inside){clearDropHover();return;}
    showTopbarDrop(bar,event.clientX);
  }
  function up(event){
    if(!gesture||event.pointerId!==gesture.pointerId)return;
    const g=gesture,shouldMove=gesture.active&&topbarDropActive,before=topbarDropBefore;
    stopGesture();
    if(!g.active)return;
    event.preventDefault();
    suppressTopbarClick();
    const id=g.id;
    finishTopbarDrag();
    if(shouldMove)changeTopbarControl(id,before,true);
  }
  function cancel(){
    if(!gesture)return;
    const active=gesture.active;
    stopGesture();
    if(active)finishTopbarDrag();
  }
  button.addEventListener('pointerdown',event=>{
    if(event.button!==0||event.buttons===0||button.disabled)return;
    if(gesture){if(event.pointerId!==gesture.pointerId)return;cancel();}
    gesture={pointerId:event.pointerId,x:event.clientX,y:event.clientY,id:button.id,active:false};
    document.addEventListener('pointermove',move,true);
    document.addEventListener('pointerup',up,true);
    document.addEventListener('pointercancel',cancel,true);
    document.addEventListener('keydown',onKey,true);
    window.addEventListener('blur',lostFocus,true);
  });
}
for(const id of TOPBAR_IDS)bindTopbarButtonDrag($('#'+id));
applyTopbarLayout();
function syncThemeControls() {
  const p=TH[TH.mode];
  for(const key of [...THEME_COLORS,...Object.keys(THEME_RANGES),...Object.keys(THEME_ENUMS)]) {
    $('#t_'+key).value=p[key];const out=$('#o_'+key);if(out)out.textContent=p[key]+themeUnit(key);
  }
  document.querySelectorAll('[data-ui-scale]').forEach(btn=>btn.setAttribute('aria-pressed',String(Number(btn.dataset.uiScale)===Number(p.uiScale))));
  $('#workspaceName').value=TH.name;
  const flat=p.gradient==='none';
  for(const key of ['g1','g2','g3','strength','backgroundBlur'])$('#t_'+key).disabled=flat;
  $('#t_angle').disabled=flat||p.gradient==='radial';
}
const SHARED_LAYOUT_FIELDS=new Set(['uiScale','chatWidth','composerWidth','fontSize']);
function setUiScale(value) {
  const [min,max]=THEME_RANGES.uiScale;
  const clamped=Math.max(min,Math.min(max,Math.round(Number(value)||100)));
  TH.night.uiScale=clamped;
  TH.day.uiScale=clamped;
  applyTheme();
  syncThemeControls();
}
window.setUiScale=setUiScale;
window.stepUiScale=delta=>setUiScale((Number(TH[TH.mode]?.uiScale)||100)+delta);
document.querySelectorAll('[data-ui-scale]').forEach(btn=>{btn.onclick=()=>setUiScale(Number(btn.dataset.uiScale));});
for(const key of [...THEME_COLORS,...Object.keys(THEME_RANGES)]) {
  $('#t_'+key).oninput=()=>{const el=$('#t_'+key);if(key==='uiScale'){setUiScale(Number(el.value));return;}const val=THEME_COLORS.includes(key)?el.value:Number(el.value);TH[TH.mode][key]=val;if(SHARED_LAYOUT_FIELDS.has(key))TH[TH.mode==='night'?'day':'night'][key]=val;applyTheme();const o=$('#o_'+key);if(o)o.textContent=el.value+themeUnit(key);};
}
for(const key of Object.keys(THEME_ENUMS))$('#t_'+key).onchange=()=>{TH[TH.mode][key]=$('#t_'+key).value;applyTheme();syncThemeControls();};
$('#t_solidResponses').onchange=()=>{localStorage.setItem('valSolidResponses',$('#t_solidResponses').checked?'0':'1');applyTheme();};
$('#workspaceName').oninput=()=>{TH.name=$('#workspaceName').value.trim().slice(0,32)||'V-Agent';applyTheme();};
function setMode(mode){TH.mode=mode;applyTheme();syncThemeControls();}
$('#themeBtn').onclick=()=>setMode(TH.mode==='night'?'day':'night');
document.querySelectorAll('[data-mode]').forEach(b=>b.onclick=()=>setMode(b.dataset.mode));
$('#resetTheme').onclick=async()=>{if(!await valConfirm({title:'Restablecer',confirm:'Restablecer',danger:true}))return;TH[TH.mode]={...DEF_THEME[TH.mode]};window.VALPalette?.applyCurrentPreset?.(TH.mode);applyTheme();syncThemeControls();};
$('#exportTheme').onclick=async()=>{
  try{await downloadToolDraft('V-Agent-tema.json',JSON.stringify({type:'strata-theme',version:2,theme:TH},null,2),'application/json');}
  catch(error){note(error?.message||String(error));}
};
$('#importTheme').onclick=()=>$('#themeFile').click();
$('#themeFile').onchange=async e=>{
  try {const file=e.target.files[0];if(!file)return;if(file.size>100000)throw new Error('El archivo es demasiado grande.');const data=JSON.parse(await file.text()),candidate=data.theme||data;
    if(!candidate||typeof candidate!=='object'||!candidate.night||!candidate.day)throw new Error('No es un tema de V-Agent.');
    TH=normalizeTheme(candidate);applyTheme();syncThemeControls();note('Tema importado.');
  }catch(error){note('No se pudo importar: '+error.message);}finally{e.target.value='';}
};
syncThemeControls();

/* ---------- custom chat-only wallpaper (IndexedDB + live fit/zoom/Liquid Glass) ---------- */
(()=>{
  const CFG_KEY='valChatWallpaperCfgV1',DB_NAME='valChatWallpaperDB',STORE='images',IMG_KEY='chat';
  const DEF_WP={fit:'cover',zoom:100,posX:50,posY:50,blur:0,brightness:100,veil:25,veilTone:'auto',liquidGlass:true,name:''};
  let cfg={...DEF_WP},imgUrl='';
  try{const saved=JSON.parse(localStorage.getItem(CFG_KEY)||'null');if(saved&&typeof saved==='object')cfg={...DEF_WP,...saved};}catch{}
  function saveCfg(){try{localStorage.setItem(CFG_KEY,JSON.stringify(cfg));}catch{}}
  function openDb(){
    return new Promise((resolve,reject)=>{
      if(!window.indexedDB){reject(new Error('No IndexedDB'));return;}
      const req=indexedDB.open(DB_NAME,1);
      req.onupgradeneeded=()=>{if(!req.result.objectStoreNames.contains(STORE))req.result.createObjectStore(STORE);};
      req.onsuccess=()=>resolve(req.result);
      req.onerror=()=>reject(req.error);
    });
  }
  async function dbGet(){
    try{const db=await openDb();return await new Promise((res,rej)=>{const tx=db.transaction(STORE,'readonly');const r=tx.objectStore(STORE).get(IMG_KEY);r.onsuccess=()=>res(r.result||null);r.onerror=()=>rej(r.error);});}catch{return null;}
  }
  async function dbPut(blob){
    const db=await openDb();return new Promise((res,rej)=>{const tx=db.transaction(STORE,'readwrite');tx.objectStore(STORE).put(blob,IMG_KEY);tx.oncomplete=()=>res();tx.onerror=()=>rej(tx.error);});
  }
  async function dbDel(){
    try{const db=await openDb();await new Promise((res,rej)=>{const tx=db.transaction(STORE,'readwrite');tx.objectStore(STORE).delete(IMG_KEY);tx.oncomplete=()=>res();tx.onerror=()=>rej(tx.error);});}catch{}
  }
  function applyLayer(container){
    if(!container)return;
    const imgEl=container.querySelector('.chat-wp-img'),veilEl=container.querySelector('.chat-wp-veil');
    if(!imgEl||!veilEl)return;
    const active=Boolean(imgUrl);
    container.hidden=!active;
    if(!active){imgEl.style.backgroundImage='';return;}
    imgEl.style.backgroundImage=`url("${imgUrl}")`;
    const fit=cfg.fit||'cover',zoom=Math.max(50,Math.min(300,Number(cfg.zoom)||100));
    const x=Math.max(0,Math.min(100,Number(cfg.posX??50))),y=Math.max(0,Math.min(100,Number(cfg.posY??50)));
    if(fit==='tile'){
      imgEl.style.backgroundRepeat='repeat';
      imgEl.style.backgroundSize=zoom===100?'auto':`${Math.round(zoom*2.5)}px auto`;
      imgEl.style.backgroundPosition=`${x}% ${y}%`;
      imgEl.style.transform='none';
    }else{
      imgEl.style.backgroundRepeat='no-repeat';
      imgEl.style.backgroundSize=fit==='stretch'?'100% 100%':fit==='center'?'auto':fit;
      imgEl.style.backgroundPosition=`${x}% ${y}%`;
      imgEl.style.transformOrigin=`${x}% ${y}%`;
      imgEl.style.transform=zoom===100?'none':`scale(${(zoom/100).toFixed(3)})`;
    }
    const blur=Math.max(0,Math.min(32,Number(cfg.blur)||0));
    const bright=Math.max(20,Math.min(180,Number(cfg.brightness)||100));
    const sat=cfg.liquidGlass?118:100;
    const pad=blur>0?Math.min(40,Math.ceil(blur*1.5)):0;
    imgEl.style.inset=pad?`-${pad}px`:'0';
    imgEl.style.filter=`blur(${blur}px) brightness(${bright}%) saturate(${sat}%)`;
    const veilPct=Math.max(0,Math.min(90,Number(cfg.veil??25)));
    const tone=cfg.veilTone==='light'?'255 255 255':cfg.veilTone==='dark'?'8 11 16':null;
    const baseVeil=tone?`rgb(${tone} / ${veilPct}%)`:`color-mix(in srgb,var(--bg) ${veilPct}%,transparent)`;
    if(cfg.liquidGlass){
      const sheen=cfg.veilTone==='light'||(cfg.veilTone==='auto'&&TH.mode==='day')
        ?'linear-gradient(155deg,rgba(255,255,255,.22) 0%,rgba(255,255,255,.04) 48%,rgba(15,23,42,.06) 100%)'
        :'linear-gradient(155deg,rgba(255,255,255,.11) 0%,rgba(255,255,255,.02) 45%,rgba(0,0,0,.18) 100%)';
      veilEl.style.background=`${sheen}, ${baseVeil}`;
      veilEl.style.backdropFilter='saturate(135%)';
    }else{
      veilEl.style.background=baseVeil;
      veilEl.style.backdropFilter='none';
    }
  }
  function render(){
    const wrap=$('#chatwrap'),layer=$('#chatWallpaperLayer'),preview=$('#wpPreview');
    const has=Boolean(imgUrl);
    if(wrap)wrap.dataset.hasWallpaper=String(has);
    applyLayer(layer);applyLayer(preview);
    const nameEl=$('#wpFileName');if(nameEl)nameEl.textContent=cfg.name||'';
    for(const id of ['wpClearBtn','wpResetPosBtn','wp_fit','wp_zoom','wp_posX','wp_posY','wp_liquidGlass','wp_blur','wp_brightness','wp_veil','wp_veilTone']){
      const el=$('#'+id);if(el)el.disabled=!has;
    }
  }
  function syncInputs(){
    const setVal=(id,v,out,unit)=>{const el=$('#'+id);if(el)el.value=v;if(out){const o=$('#'+out);if(o)o.textContent=v+unit;}};
    setVal('wp_fit',cfg.fit);setVal('wp_zoom',cfg.zoom,'o_wp_zoom','%');
    setVal('wp_posX',cfg.posX,'o_wp_posX','%');setVal('wp_posY',cfg.posY,'o_wp_posY','%');
    setVal('wp_blur',cfg.blur,'o_wp_blur','px');setVal('wp_brightness',cfg.brightness,'o_wp_brightness','%');
    setVal('wp_veil',cfg.veil,'o_wp_veil','%');setVal('wp_veilTone',cfg.veilTone);
    const lg=$('#wp_liquidGlass');if(lg)lg.checked=Boolean(cfg.liquidGlass);
  }
  function setBlobUrl(blob){
    if(imgUrl&&imgUrl.startsWith('blob:'))URL.revokeObjectURL(imgUrl);
    imgUrl=blob?URL.createObjectURL(blob):'';
    render();
  }
  $('#wpPickBtn')?.addEventListener('click',()=>$('#wpFileInput')?.click());
  $('#wpFileInput')?.addEventListener('change',async e=>{
    const file=e.target.files?.[0];e.target.value='';
    if(!file)return;
    if(file.size>25*1024*1024){note('La imagen supera el límite de 25 MB.');return;}
    try{
      await dbPut(file);
      cfg.name=file.name||'';saveCfg();setBlobUrl(file);syncInputs();
    }catch(err){note('No se pudo guardar el fondo: '+(err?.message||err));}
  });
  $('#wpClearBtn')?.addEventListener('click',async()=>{
    await dbDel();cfg.name='';saveCfg();setBlobUrl(null);
  });
  $('#wpResetPosBtn')?.addEventListener('click',()=>{
    cfg.zoom=100;cfg.posX=50;cfg.posY=50;saveCfg();syncInputs();render();
  });
  for(const [id,key,out,unit] of [['wp_zoom','zoom','o_wp_zoom','%'],['wp_posX','posX','o_wp_posX','%'],['wp_posY','posY','o_wp_posY','%'],['wp_blur','blur','o_wp_blur','px'],['wp_brightness','brightness','o_wp_brightness','%'],['wp_veil','veil','o_wp_veil','%']]){
    $('#'+id)?.addEventListener('input',e=>{cfg[key]=Number(e.target.value);const o=$('#'+out);if(o)o.textContent=cfg[key]+unit;saveCfg();render();});
  }
  $('#wp_fit')?.addEventListener('change',e=>{cfg.fit=e.target.value;saveCfg();render();});
  $('#wp_veilTone')?.addEventListener('change',e=>{cfg.veilTone=e.target.value;saveCfg();render();});
  $('#wp_liquidGlass')?.addEventListener('change',e=>{cfg.liquidGlass=e.target.checked;saveCfg();render();});
  const preview=$('#wpPreview');
  if(preview){
    let dragging=false,sx=0,sy=0,ox=50,oy=50;
    preview.addEventListener('pointerdown',e=>{
      if(!imgUrl)return;dragging=true;sx=e.clientX;sy=e.clientY;ox=cfg.posX;oy=cfg.posY;
      preview.setPointerCapture?.(e.pointerId);preview.classList.add('is-dragging');
    });
    preview.addEventListener('pointermove',e=>{
      if(!dragging)return;
      const rect=preview.getBoundingClientRect();
      const dx=((e.clientX-sx)/Math.max(40,rect.width))*100;
      const dy=((e.clientY-sy)/Math.max(40,rect.height))*100;
      cfg.posX=Math.max(0,Math.min(100,Math.round(ox-dx)));
      cfg.posY=Math.max(0,Math.min(100,Math.round(oy-dy)));
      syncInputs();render();
    });
    const end=()=>{if(!dragging)return;dragging=false;preview.classList.remove('is-dragging');saveCfg();};
    preview.addEventListener('pointerup',end);preview.addEventListener('pointercancel',end);
  }
  window.VALChatWallpaper={refresh:render};
  syncInputs();render();
  dbGet().then(blob=>{if(blob)setBlobUrl(blob);});
})();


/* ---------- panel ---------- */

let modelVision={},visionDirty=false,projectRequest=0;
function visionFileName(path){
  const text=String(path||'').trim();
  return text?text.split(/[\\/]/).filter(Boolean).pop()||text:'';
}
function setVisionPath(id,path){
  const input=document.getElementById(id);if(!input)return;
  const full=String(path||'').trim();input.dataset.fullPath=full;input.value=visionFileName(full);input.title=full;
}
function visionPathValue(id){
  const input=document.getElementById(id);if(!input)return '';
  return input.dataset.fullPath!==undefined?input.dataset.fullPath:(input.value||'');
}
function setupVisionSettings(container){
  const section=document.createElement('details');section.id='visionSettings';section.className='settings-group';
  section.innerHTML='<summary>Visión · mmproj</summary><label class="chk"><input type="checkbox" id="visionEnabled"> Activar al cargar el modelo</label><div class="vision-path"><input id="visionPath" type="text" readonly placeholder="Proyector mmproj.gguf" aria-label="Archivo mmproj"><button id="browseVision" type="button">Elegir…</button></div><h5 class="block-title">Codificador</h5><div class="vision-path"><input id="visionEncoder" type="text" readonly aria-label="Codificador strata-vision"><button id="browseEncoder" type="button">Elegir…</button></div><p id="visionStatus" role="status"></p>';
  container.append(section);
  HELP.visionConfig=['Visión y mmproj','El mmproj convierte imágenes para el modelo y debe ser compatible con él. Se guarda por modelo. Activarlo se aplica en la próxima carga manual; elegir un archivo no carga nada. El codificador trabaja en CPU cuando adjuntas una imagen.'];
  const help=helpButton('visionConfig');section.querySelector('summary').append(help);help.onclick=event=>{event.preventDefault();event.stopPropagation();if(helpPinned&&helpAnchor===help)hideHelp();else showHelp(help,true);};
  for(const id of ['visionEnabled','visionPath','visionEncoder'])$('#'+id).addEventListener('input',()=>{visionDirty=true;window.markModelReloadNeeded?.();$('#visionStatus').textContent=uiText('Se guarda al cargar o aplicar.');});
  for(const [button,kind,input] of [['browseVision','mmproj','visionPath'],['browseEncoder','encoder','visionEncoder']])$('#'+button).onclick=async()=>{
    const model=$('#model').value;$('#'+button).disabled=true;
    try{const result=await requestJSON('/api/models/pick',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind}),signal:AbortSignal.timeout(310000)});if(result.path&&model===$('#model').value){setVisionPath(input,result.path);visionDirty=true;window.markModelReloadNeeded?.();$('#visionStatus').textContent=uiText('Se guarda al cargar o aplicar.');}}
    catch(error){$('#visionStatus').textContent=error.message;}finally{$('#'+button).disabled=false;}
  };
}
function syncVisionSettings(){
  if(!$('#visionSettings'))return;
  const model=$('#model').value,section=$('#visionSettings');
  if(section.dataset.model!==model){visionDirty=false;section.dataset.model=model;}
  if(visionDirty)return;
  const v=modelVision[model]||{};
  $('#visionEnabled').checked=!!v.enabled;setVisionPath('visionPath',v.mmproj||'');setVisionPath('visionEncoder',v.encoder||'');
  $('#visionEnabled').disabled=false;
  $('#visionStatus').textContent=uiText(!v.encoder_available?'Falta el codificador visual. Puedes guardar el mmproj y seleccionar el codificador cuando lo instales.':'Usa un mmproj compatible con este modelo. Codificación en CPU, bajo demanda; elegir archivos no carga nada. Si el motor no lo admite, lo dirá al cargar.')+' '+uiText('Se guarda al cargar o aplicar.');
}
async function syncProjectButton(){
  const request=++projectRequest,chat=currentId;
  try{
    const data=await requestJSON('/api/projects'+(chat?'?conversation_id='+encodeURIComponent(chat):''));
    if(request!==projectRequest||chat!==currentId)return;
    const project=data.projects.find(item=>item.id===data.selected);selectedProject=project||null;selectedProjectChat=chat;syncWorkspacePath();
    if(chat){const before=projectAssignments[chat]||null,now=project?.id||null;projectAssignments[chat]=now;projectNames=Object.fromEntries((data.projects||[]).map(item=>[item.id,item]));if(before!==now)renderConvs();}
    $('#projectBtn span').textContent=project?.name||uiText('Sin proyecto');$('#projectBtn').dataset.selected=String(!!project);
    $('#projectBtn').title=project?project.path:uiText('Carpeta independiente de esta conversación');
    if(pcAccess.mode==='sandbox')$('#accessStatus').textContent=pcAccess.isolation?.available?uiText('Archivos en la carpeta de trabajo. CMD y PowerShell aislados disponibles; sin red.'):uiText('Archivos en la carpeta de trabajo. Comandos aislados no disponibles.');
    return data;
  }catch(error){if(request===projectRequest)$('#projectBtn').title=error.message;}
}
function setupProjectControl(){
  const dialog=document.createElement('section');dialog.id='projectDialog';dialog.hidden=true;dialog.setAttribute('role','dialog');
  dialog.innerHTML='<div class="fw-head"><h2>Proyecto</h2><button id="closeProject" class="icon-btn" type="button" data-fw-close aria-label="Cerrar">×</button></div><div class="fw-body"><div id="projectList" class="project-list"></div><div class="project-path"><input id="projectPath" type="text" placeholder="Carpeta del proyecto" aria-label="Ruta del proyecto"><button id="browseProject" type="button">Elegir carpeta…</button></div><p class="mini" id="projectStatus" role="status">El agente trabajará en esta carpeta. Para ejecutar comandos necesita «Toda la PC».</p><button id="useProjectPath" type="button">Usar carpeta</button></div>';
  document.body.append(dialog);window.VALWindows?.register('project',dialog);
  const closeProject=()=>window.VALWindows?.close('project');
  const choose=async value=>{
    if(busy||engineBusy)return;
    $('#projectStatus').textContent='Guardando…';
    const previousId=currentId;
    const targetId=previousId||crypto.randomUUID();
    if(!previousId){currentId=targetId;convs.push({id:targetId,title:'Nuevo chat',ts:Date.now(),messages:[]});}
    try{
      await requestJSON('/api/projects/select',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({conversation_id:targetId,...value})});
      saveConvsLS();renderConvs();
      if(currentId===targetId)await syncProjectButton();
      closeProject();
    }catch(error){
      if(!previousId){convs=convs.filter(c=>c.id!==targetId);if(currentId===targetId)currentId=null;}
      if(currentId===targetId)$('#projectStatus').textContent=error.message;
    }
  };
  $('#projectBtn').onclick=async()=>{
    if(busy||engineBusy){note('Detén la generación antes de cambiar de proyecto.');return;}
    if(typeof temporaryChat!=='undefined'&&temporaryChat){note(uiText('Guarda el chat temporal antes de asignarle un proyecto.'));return;}
    const data=await syncProjectButton();if(!data)return;
    closeComposerMenu(false);$('#projectList').replaceChildren();
    for(const item of [{id:null,name:'Sin proyecto',path:'Carpeta independiente para este chat'},...data.projects]){
      const button=document.createElement('button');button.className='project-item';button.type='button';button.setAttribute('aria-pressed',String((data.selected||null)===item.id));
      const name=document.createElement('span'),path=document.createElement('small');name.textContent=item.name;path.textContent=item.path;button.append(name,path);button.onclick=()=>choose({project_id:item.id});
      const row=document.createElement('div');row.className='project-item-row';row.append(button);
      if(item.id){const remove=document.createElement('button');remove.type='button';remove.className='project-remove';remove.textContent=uiText('Quitar');remove.setAttribute('aria-label',uiText('Quitar proyecto'));remove.onclick=()=>removeProject(item);row.append(remove);}
      $('#projectList').append(row);
    }
    $('#projectStatus').textContent=uiText('El agente trabajará en esta carpeta. Para ejecutar comandos necesita «Toda la PC».');window.VALWindows?.open('project');
  };
  $('#closeProject').onclick=closeProject;
  window.__chooseProject=choose;
  const addProject=document.getElementById('addProject');
  if(addProject)addProject.onclick=async()=>{
    if(busy||engineBusy){note(uiText('Detén la generación antes de cambiar de proyecto.'));return;}
    addProject.disabled=true;
    try{
      const picked=await requestJSON('/api/models/pick',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind:'project'}),signal:AbortSignal.timeout(310000)});
      if(!picked.path)return;
      const data=await requestJSON('/api/projects/add',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({path:picked.path})});
      projectAssignments=data.conversations||{};projectNames=Object.fromEntries((data.projects||[]).map(item=>[item.id,item]));
      renderConvs();const entry=document.querySelector('#projectsNav details[data-project="'+data.added.id+'"]');if(entry)entry.open=true;
      note(uiText('Proyecto añadido.'));
    }catch(error){note(error.message);}finally{addProject.disabled=false;}
  };
  $('#useProjectPath').onclick=()=>{if($('#projectPath').value.trim())choose({path:$('#projectPath').value.trim()});};
  $('#browseProject').onclick=async()=>{
    $('#browseProject').disabled=true;
    try{const result=await requestJSON('/api/models/pick',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind:'project'}),signal:AbortSignal.timeout(310000)});if(result.path){$('#projectPath').value=result.path;await choose({path:result.path});}}
    catch(error){$('#projectStatus').textContent=error.message;}finally{$('#browseProject').disabled=false;}
  };
}
