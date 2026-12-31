/* ---------- modelos / contexto ---------- */
function modelFileName(model){return model.gguf_name||(model.path&&/\.gguf$/i.test(model.path)?model.path.split(/[\\/]/).pop():null)||model.display_name||model.id;}


let modelCatalog=[],catalogRevision=0,catalogController=null;
// Favourite models stay at the top of the list (this device only).
function modelFavorites(){try{const list=JSON.parse(localStorage.getItem('val-model-favorites')||'[]');return new Set(Array.isArray(list)?list:[]);}catch{return new Set();}}
function toggleModelFavorite(id){const set=modelFavorites();set.has(id)?set.delete(id):set.add(id);try{localStorage.setItem('val-model-favorites',JSON.stringify([...set]));}catch{}renderModelList($('#model').value);}
// Whether each local model fits this computer: the same pre-load estimate the model window shows, with the
// model's saved context and cache, computed one model at a time while the list is open.
// Each verdict is kept 60 s: free memory changes when a model loads, and a model's context can change.
const modelFit=new Map(),FIT_TTL_MS=60000;let fitQueue=[],fitRunning=false;
function cachedFit(key){const entry=modelFit.get(key);return entry&&Date.now()-entry.at<FIT_TTL_MS?entry:null;}
function fitVerdict(result){
  const m=result?.memory,h=m?.hardware||{};if(!m||typeof m.total!=='number')return null;
  const freeGpu=typeof h.gpu_effective_available==='number'?h.gpu_effective_available:h.gpu_available;
  const ram=typeof h.ram_available==='number'?h.ram_available:null;
  const gib=value=>(value/2**30).toLocaleString(window.VALI18n?.locale||undefined,{maximumFractionDigits:1})+' GB';
  const detail=uiText('Estimación con su contexto y caché guardados')+': '+gib(m.total)+(typeof freeGpu==='number'?' · '+uiText('VRAM libre')+' '+gib(freeGpu):'')+(ram!==null?' · '+uiText('RAM libre')+' '+gib(ram):'');
  if(typeof freeGpu==='number'&&m.total<=freeGpu)return {level:'gpu',label:'Cabe en la GPU',detail};
  if(ram!==null&&m.total<=ram+(freeGpu||0))return {level:'mixed',label:'GPU + RAM, más lento',detail};
  return null;
}
function paintModelFit(id){
  const verdict=cachedFit(activeEngine+'|'+id)?.verdict;
  for(const badge of document.querySelectorAll('#modelResults .model-fit[data-id="'+CSS.escape(id)+'"]')){
    badge.hidden=!verdict;if(!verdict)continue;
    badge.dataset.level=verdict.level;badge.textContent=uiText(verdict.label);badge.title=verdict.detail;
  }
}
async function runFitQueue(){
  // Only while the model window is open: never at start-up or for a list nobody is looking at.
  if(fitRunning||!window.VALWindows?.isOpen('model'))return;fitRunning=true;
  const worker=async()=>{
    while(fitQueue.length&&window.VALWindows?.isOpen('model')){
      const {id,engine}=fitQueue.shift();
      if(engine!==activeEngine||cachedFit(engine+'|'+id)||!document.querySelector('#modelResults .model-fit[data-id="'+CSS.escape(id)+'"]'))continue;
      let verdict=null;
      try{verdict=fitVerdict(await requestJSON('/api/harness/memory-estimate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:id}),signal:AbortSignal.timeout(15000)}));}catch{}
      modelFit.set(engine+'|'+id,{verdict,at:Date.now()});
      paintModelFit(id);
    }
  };
  try{
    await Promise.all([worker(),worker(),worker()]);
  }finally{fitRunning=false;}
}
document.getElementById('composerControls')?.addEventListener('fw:open',()=>renderModelList($('#model').value));
function renderModelOptions(selected){
  const query=($('#modelFilter')?.value||'').trim().toLocaleLowerCase();
  const matches=modelCatalog.filter(model=>(modelFileName(model)+' '+model.id).toLocaleLowerCase().includes(query));
  const visible=modelCatalog.filter(model=>matches.includes(model)||model.id===selected);
  $('#model').replaceChildren(...visible.map(model=>{const option=new Option(modelFileName(model)+(model.status==='unavailable'?' · '+uiText('No disponible'):''),model.id);option.disabled=model.status==='unavailable';option.title=[modelFileName(model),model.problem].filter(Boolean).join(' · ');return option;}));
  if(!visible.length)$('#model').add(new Option(query?uiText('Sin coincidencias'):uiText('No hay modelos instalados'),''));
  if(visible.some(model=>model.id===selected))$('#model').value=selected;
  if($('#modelCount')){$('#modelCount').textContent=query?matches.length+'/'+modelCatalog.length:modelCatalog.length+' '+uiText('modelos');$('#modelCount').title=query&&!matches.length?uiText('Sin coincidencias. Se conserva el modelo seleccionado.'):'';}
  renderModelList(selected);
}
function renderModelList(selected){
  const box=$('#modelResults');if(!box)return;
  const query=($('#modelFilter')?.value||'').trim().toLocaleLowerCase();
  const favorites=modelFavorites();
  const matches=modelCatalog.filter(model=>(modelFileName(model)+' '+model.id+' '+(model.backend||'')).toLocaleLowerCase().includes(query)).sort((a,b)=>{const score=m=>m.id===loadedModel?0:m.status==='loaded'?1:m.status==='unavailable'?4:favorites.has(m.id)?2:3;return score(a)-score(b)||modelFileName(a).localeCompare(modelFileName(b));});
  const estimateFit=['llama','strata','rust'].includes(activeEngine);
  box.replaceChildren();box.classList.toggle('remote-models',activeEngine==='api');
  if(!matches.length){const empty=document.createElement('div');empty.className='model-empty';empty.textContent=query?uiText('Ningún modelo coincide con')+' «'+query+'».':activeEngine==='api'?uiText('Conecta una API para ver sus modelos.'):uiText('No hay modelos instalados.');box.append(empty);}
  for(const model of matches){
    const unavailable=model.status==='unavailable';
    const row=document.createElement('button');row.type='button';row.className='model-option';row.dataset.id=model.id;row.setAttribute('role','option');row.setAttribute('aria-selected',String(model.id===selected));row.disabled=unavailable;if(unavailable)row.dataset.unavailable='1';
    const name=document.createElement('span');name.className='model-option-name';name.textContent=modelFileName(model);
    const meta=document.createElement('span');meta.className='model-option-meta';meta.textContent=[model.backend||'',model.context?model.context.toLocaleString()+' tokens':model.remote?'Contexto no informado':'',model.quantization||''].filter(Boolean).join(' · ');
    if(estimateFit&&!unavailable){const fit=document.createElement('span');fit.className='model-fit';fit.dataset.id=model.id;fit.hidden=true;meta.append(fit);if(!fitQueue.some(item=>item.id===model.id&&item.engine===activeEngine))fitQueue.push({id:model.id,engine:activeEngine});}
    const state=document.createElement('span');state.className='model-option-state';state.textContent=unavailable?uiText('No disponible'):(model.id===loadedModel?(model.remote?'En uso':'En memoria'):'');
    if(model.problem)row.title=uiText(model.problem);
    row.append(name,meta,state);
    const holder=document.createElement('div');holder.className='model-option-wrap';if(unavailable)holder.dataset.unavailable='1';
    const star=document.createElement('button');star.type='button';star.className='model-fav';const favorite=favorites.has(model.id);
    star.dataset.on=String(favorite);star.textContent=favorite?'★':'☆';star.setAttribute('aria-pressed',String(favorite));
    star.setAttribute('aria-label',uiText(favorite?'Quitar de favoritos':'Añadir a favoritos')+': '+modelFileName(model));star.title=uiText(favorite?'Quitar de favoritos':'Añadir a favoritos');
    star.onclick=event=>{event.stopPropagation();toggleModelFavorite(model.id);};
    holder.append(row,star);
    if(unavailable&&['llama','rust','strata'].includes(activeEngine)){
      const forget=document.createElement('button');forget.type='button';forget.className='model-remove';forget.textContent='×';
      forget.setAttribute('aria-label',uiText('Quitar')+': '+modelFileName(model));forget.title=uiText('Quitar');
      forget.onclick=async event=>{
        event.stopPropagation();
        if(refuseWhileBusy())return;
        try{
          await requestJSON('/api/harness/external/forget',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:model.id}),signal:AbortSignal.timeout(60000)});
          await loadModels();if(typeof refreshCombinedCard==='function')await refreshCombinedCard();note(uiText('Modelo quitado de la lista.'));
        }catch(err){note(uiText(err.message));}
      };
      holder.append(forget);
    }
    row.onclick=()=>{const select=$('#model');select.value=model.id;select.dispatchEvent(new Event('change'));box.querySelectorAll('.model-option').forEach(item=>item.setAttribute('aria-selected',String(item.dataset.id===model.id)));syncModelSelectionSummary();};
    box.append(holder);
    paintModelFit(model.id);
  }
  runFitQueue();
  const selectedRow=box.querySelector('.model-option[aria-selected=true]');
  if(selectedRow)box.scrollTop=Math.max(0,selectedRow.offsetTop-box.clientHeight/2+selectedRow.offsetHeight/2);
  syncModelSelectionSummary();
}
const REMOTE_EFFORT_ORDER=['none','minimal','low','medium','high','xhigh','max'];
function renderRemoteEffortChips(model,resetToAuto=false){
  const box=$('#remoteEffortChips'),hint=$('#remoteEffortsHint'),sum=$('#remoteEffortsSummary'),panel=$('#remoteModelInfo');
  if(!box)return;
  const active=resetToAuto
    ?(Array.isArray(model?.reported_reasoning_efforts)?model.reported_reasoning_efforts:['none','low','medium','high','xhigh','max'])
    :(Array.isArray(model?.reasoning_efforts)?model.reasoning_efforts:['none','low','medium','high','xhigh','max']);
  const activeSet=new Set(active);
  const updateSummary=()=>{
    if(!sum)return;
    const count=box.querySelectorAll('input[type=checkbox]:checked').length;
    sum.textContent=count===0?uiText('Desactivado'):String(count)+' / '+REMOTE_EFFORT_ORDER.length;
  };
  box.replaceChildren(...REMOTE_EFFORT_ORDER.map(level=>{
    const label=document.createElement('label');label.className='chk remote-effort-opt';
    const chk=document.createElement('input');chk.type='checkbox';chk.dataset.effort=level;chk.checked=activeSet.has(level);
    chk.onchange=()=>{if(panel)panel.dataset.effortsManual='1';updateSummary();};
    const span=document.createElement('span');span.textContent=typeof thinkLabel==='function'?thinkLabel(level,{labels:{}}):level;
    label.append(chk,span);
    return label;
  }));
  updateSummary();
  if(hint){
    const src=resetToAuto?'default':(model?.reasoning_efforts_source||'default');
    hint.textContent=src==='manual'?uiText('Niveles elegidos por ti para este modelo.'):src==='provider'?uiText('Niveles declarados por la API.'):src==='catalog'?uiText('Niveles detectados del catálogo de modelos.'):uiText('Niveles por defecto (puedes activar o desactivar cada nivel).');
  }
}
function updateRemoteContextSlider(){
  const input=$('#remoteContextInput'),num=$('#remoteContextNumber');if(!input)return;
  const val=Number(num?.value)||Number(input.value)||0;
  const label=formatTokens(val)+' tokens';
  if($('#remoteContextOutput'))$('#remoteContextOutput').textContent=label;
  input.setAttribute('aria-valuetext',label);
}
function syncRemoteContextSlider(model){
  const input=$('#remoteContextInput'),num=$('#remoteContextNumber');if(!input)return;
  const native=Number(model?.max_context||model?.reported_context)||0;
  const current=Number(model?.context)||native||131072;
  const top=Math.max(native>=2048?native:1048576,current);
  input.max=String(top);
  const ticks=[2048,top/4,top/2,top*3/4,top].map(value=>{const span=document.createElement('span');span.textContent=shortTokens(Math.round(value));return span;});
  $('#remoteContextTicks').replaceChildren(...ticks);
  const src=model?.context_source||'unknown';
  $('#remoteContextMax').textContent=src==='provider'?uiText('Máximo del modelo')+': '+formatTokens(native)+' tokens':src==='catalog'?uiText('Detectado por catálogo')+': '+formatTokens(current)+' tokens':uiText('Puedes escribir cualquier límite o mover el control.');
  if(document.activeElement!==input)input.value=String(Math.max(2048,Math.min(top,current)));
  if(num&&document.activeElement!==num)num.value=String(current);
  const nameIn=$('#remoteModelNameInput');
  if(nameIn&&document.activeElement!==nameIn){
    nameIn.placeholder=model?.reported_display_name||model?.remote_id||uiText('Nombre del proveedor');
    nameIn.value=model?.custom_name?(model.display_name||''):'';
  }
  const outIn=$('#remoteMaxOutputInput'),outHint=$('#remoteMaxOutputHint');
  if(outIn&&document.activeElement!==outIn)outIn.value=model?.max_output_tokens?String(model.max_output_tokens):'';
  if(outHint){
    const osrc=model?.max_output_source||'unknown';
    outHint.textContent=osrc==='manual'?uiText('Salida máxima indicada por ti.'):osrc==='provider'?uiText('Declarado por la API.'):osrc==='catalog'?uiText('Detectado por catálogo (puedes cambiarlo).'):uiText('Vacío = automático.');
  }
  const panel=$('#remoteModelInfo');if(panel)panel.dataset.effortsManual='0';
  renderRemoteEffortChips(model);
  updateRemoteContextSlider();
}
function syncModelSelectionSummary(){
  const model=modelCatalog.find(item=>item.id===$('#model')?.value);
  const name=$('#modelSelectedName'),meta=$('#modelSelectedMeta'),state=$('#modelLoadState')||$('#modelSelectedState');
  if(name)name.textContent=model?modelFileName(model):uiText('Ningún modelo seleccionado');
  if(meta)meta.textContent=model?[model.backend||'',model.context?uiNumber(model.context)+' '+uiText('tokens de contexto'):model.remote?uiText('Contexto no informado por la API'):'',model.quantization||''].filter(Boolean).join(' · '):uiText('Elige un modelo de la lista para continuar.');
  if(state){
    const loading=!!model&&loadingModelId===model.id,inMemory=!!model&&model.id===loadedModel;
    state.dataset.state=loading?'loading':inMemory?'loaded':'idle';
    state.textContent=!model?'':loading?uiText('Cargando…'):inMemory?uiText(model.remote?'En uso':'En memoria'):uiText('Sin cargar');
    state.title=loadedModel&&!inMemory?uiText('En memoria:')+' '+(modelNames[loadedModel]||loadedModel):'';
  }
  if($('#remoteContextValue')){$('#remoteContextValue').textContent=model?.context?model.context.toLocaleString()+' tokens':uiText('No informado');$('#remoteContextOrigin').textContent=model?.context_source==='manual'?uiText('Límite indicado por ti'):model?.context_source==='provider'?uiText('Declarado por la API'):model?.context_source==='catalog'?uiText('Detectado por catálogo'):uiText('La API no publica este dato');}
  syncRemoteContextSlider(model);
  if($('#remoteVisionMode')){
    const mode=model?.vision_mode||'auto',reported=model?.vision_reported;
    $('#remoteVisionMode').value=mode;
    $('#remoteVisionHint').textContent=mode==='on'?uiText(reported===false?'Permitir imágenes aunque la API diga que este modelo no las admite.':'Se permiten imágenes para este modelo.'):mode==='off'?uiText('No se envían imágenes a este modelo.'):reported===true?uiText('La API declara que este modelo admite imágenes.'):reported===false?uiText('La API declara que este modelo no admite imágenes.'):uiText('La API no informa de imágenes para este modelo; se permiten por defecto.');
  }
  const action=$('#modelSummaryAction');if(action){const loaded=!!model&&model.id===loadedModel;action.hidden=!model;action.textContent=model?.remote?(loaded?uiText('Dejar de usar'):uiText('Usar modelo')):(loaded?uiText('Expulsar'):uiText('Cargar'));const switching=!!model&&!!loadedModel&&!loaded;if(switching)action.textContent=uiText('Cambiar a este modelo');action.dataset.primary=String(!loaded);action.disabled=!model||model.status==='unavailable'||busy||engineBusy||engineFormDirty();action.title=model?.remote?uiText('Seleccionar o dejar de usar este modelo de la API'):loaded?uiText('Expulsar el modelo de memoria'):uiText('Cargar el modelo seleccionado');action.onclick=async()=>{if(switching){await unloadModel();if(!loadedModel)await loadModel();return;}if(loaded)await unloadModel();else await loadModel();};}
}

async function loadModels() {
  const revision=modelStateRevision,requestId=++catalogRevision;
  catalogController?.abort();catalogController=new AbortController();const controller=catalogController;
  try {
    const d = await requestJSON("/api/models", {signal:AbortSignal.any([controller.signal,AbortSignal.timeout(30000)])});
    if(revision!==modelStateRevision||requestId!==catalogRevision)return;
    baseProfiles=d.profiles || baseProfiles;
    const models = (d.data || []).filter(m => typeof m.id === "string");
    for(const m of models)if(!modelPreferences[m.id]&&m.preferences)modelPreferences[m.id]=m.preferences;
    modelProfiles=Object.fromEntries(models.map(m=>[m.id,m.agent_profiles || baseProfiles]));
    modelContexts=Object.fromEntries(models.map(m=>[m.id,m.context]));
    modelKV=Object.fromEntries(models.map(m=>[m.id,m.kv]));
    modelVision=Object.fromEntries(models.map(m=>[m.id,m.vision_settings]));
    modelDrafts=Object.fromEntries(models.map(m=>[m.id,m.draft]));
    modelNames=Object.fromEntries(models.map(model=>[model.id,modelFileName(model)]));
    updatePreparation(d.preparation);
    const available = models.filter(m => m.status !== "unavailable");
    let selected = $("#model").value || S.model || models.find(m=>m.current)?.id || d.default_model;
    // Each engine names the same GGUF differently (llama--local-…, rust--local-…): after switching
    // engine, keep the same file instead of falling back to the first model of the new list.
    if(selected&&!models.some(m=>m.id===selected)){
      const before=modelCatalog.find(m=>m.id===selected),path=String(before?.path||'').toLowerCase(),tail=selected.split('--').pop();
      const same=models.find(m=>path&&String(m.path||'').toLowerCase()===path)||models.find(m=>m.id.split('--').pop()===tail);
      if(same){selected=same.id;S.model=same.id;saveSettings();}
    }
    modelCatalog=models;$('#modelFilter').disabled=busy||engineBusy||!models.length;
    const preferred=available.some(m=>m.id===selected)?selected:(available.find(m=>m.id===d.default_model)||available[0])?.id||'';
    renderModelOptions(preferred);$('#modelStatus').textContent='';
    syncModelPicker();
    if(typeof applyApiResponseMaximum==='function')applyApiResponseMaximum();
    syncContextSelection();
    syncKVSettings();syncVisionSettings();syncEngineCapabilities();
    if(!draftSaving)syncDraftSettings();
    if (!profilesReady && Object.keys(baseProfiles).length) {profilesReady=true;restoreModelPreferences();}
    if (typeof d.engine_online === "boolean") {
      setEngineState(d.engine_online);
      setLoadedModel(d.engine_online?(d.loaded_model||models.find(model=>model.status==='loaded')?.id||null):null);
    }
  } catch (e) {
    if(revision!==modelStateRevision||requestId!==catalogRevision)return;
    console.warn('Model catalogue:',e);
    $("#modelStatus").textContent = uiText("No se pudo leer la lista de modelos:") + " " + e.message;
    if (!$("#model").options.length || !$("#model").value) $("#model").replaceChildren(new Option(uiText("No se pudo leer la lista"), ""));
    syncModelPicker();
  }
}
async function powerEngine() {
  if (refuseWhileBusy()) return;
  if (engineOnline === null) { note('Comprobando el estado del motor… inténtalo en un momento.'); return; }
  {const reason=await modelActionBlocker();if(reason){note(reason);return;}}
  const starting = !engineOnline, api = activeEngine === 'api'; modelStateRevision++; setEngineBusy(true);
  const status=$("#modelStatus"); status.textContent=api?(starting?'Conectando la API…':'Desconectando la API…'):(starting?"Iniciando el motor…":"Apagando el motor y liberando memoria…");
  syncComposerLabels();
  try {
    const d=await requestJSON(starting?"/api/engine/start":"/api/engine/stop", {
      method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(starting?{model:$("#model").value || undefined}:{})
    });
    setEngineState(d.engine_online ?? starting);
    await loadModels();
    if(api){
      const doneText=uiText(starting?'API conectada. Elige un modelo.':'API desconectada.');
      status.textContent=doneText; note(doneText);
    }else{
      status.textContent=uiText(starting?"Motor encendido. Pulsa Cargar modelo para preparar el modelo seleccionado.":"Motor apagado. Puedes encenderlo cuando lo necesites.");
      note(starting?"Motor encendido.":"Motor apagado y memoria del modelo liberada.");
    }
  } catch(e) { status.textContent=uiText(starting?"No se pudo encender el motor:":"No se pudo apagar el motor:")+" "+uiText(e.message); note(status.textContent); }
  finally { modelStateRevision++; setEngineBusy(false); pollStats(); }
}
$("#engineToggle").onclick=powerEngine;
// Why a load or unload cannot start now, said to the user instead of ignoring the click. A "preparing"
// state left over from an earlier load (a failed or interrupted one, another engine) is checked with the
// core first: if nothing is loading there, it is cleared and the action goes ahead.
async function modelActionBlocker(){
  if(engineBusy)return uiText('Espera a que termine la operación del motor.');
  if(localPreparing()){
    try{const state=await requestJSON('/api/load/status',{cache:'no-store',signal:AbortSignal.timeout(4000)});if(state&&!state.active){preparationState=state;updateControls();}}catch{}
    if(localPreparing())return uiText('Ya hay una carga de modelo en curso. Espera a que termine o cancélala.');
  }
  if(typeof accessChanging!=='undefined'&&accessChanging)return uiText('Espera a que termine el cambio de acceso.');
  return '';
}
async function unloadModel() {
  {const reason=await modelActionBlocker();if(reason){note(reason);return;}}
  modelStateRevision++;setEngineBusy(true);const button=$('#unload');button.textContent=uiText(busy?'Deteniendo…':'Expulsando…');
  try {
    if(busy){stopGeneration();const deadline=Date.now()+9000;while(busy&&Date.now()<deadline)await new Promise(resolve=>setTimeout(resolve,50));if(busy)throw new Error(uiText('La respuesta todavía se está deteniendo. Inténtalo de nuevo.'));}
    button.textContent=uiText('Expulsando…');
    const result=await requestJSON('/api/unload',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}',signal:AbortSignal.timeout(130000)});
    setLoadedModel(null);clearModelReloadNeeded();if(typeof result.engine_online==='boolean')setEngineState(result.engine_online);
    await loadModels();
    const msg=activeEngine==='api'?'Modelo desconectado. Selecciona otro y pulsa Usar modelo.':'Modelo expulsado. Selecciona otro y pulsa Cargar modelo.';
    $('#modelStatus').textContent=uiText(msg);note(uiText(activeEngine==='api'?'Modelo desconectado.':'Modelo expulsado.'));
  }catch(error){$('#modelStatus').textContent=uiText('No se pudo expulsar:')+' '+uiText(error.message);note($('#modelStatus').textContent);await loadModels();}
  finally{modelStateRevision++;setEngineBusy(false);syncEngineCapabilities();pollStats();}
}
async function savePendingVision(model, values=null) {
  if(!model||!$('#visionSettings'))return null;
  const edits=values||{enabled:$('#visionEnabled').checked,mmproj:visionPathValue('visionPath'),encoder:visionPathValue('visionEncoder')};
  const result=await requestJSON('/api/models/vision',{
    method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({model,...edits})
  });
  modelVision[model]=result.vision;
  if($('#model').value===model){visionDirty=false;syncVisionSettings();}
  return result;
}
async function loadModel(requestedModel=null) {
  if(typeof requestedModel!=='string')requestedModel=null;
  if(busy){note('Espera a que termine la respuesta en curso o detenla.');return false;}
  {const reason=await modelActionBlocker();if(reason){note(reason);return false;}}
  const selected=requestedModel||$('#model').value;
  if(!selected){note('Selecciona un modelo disponible.');return false;}
  if(loadedModel){note('Expulsa primero el modelo en memoria.');return false;}
  const name=modelNames[selected]||selected;
  // Saving the model's settings must never swallow the click: if it fails, say so and load anyway
  // (a refused setting used to stop "Use model" silently on every click).
  try{await flushModelPreferences();}catch(error){note(uiText('No se pudieron guardar los ajustes del modelo:')+' '+uiText(error.message));}
  // "Activar al cargar el modelo" also applies to the ordinary Load button, not only Reload.
  // Without this, a first load read the old config and then showed an un-applied change.
  if(selected===$('#model').value&&typeof visionDirty==='boolean'&&visionDirty&&$('#visionSettings')){
    try{await savePendingVision(selected);}
    catch(error){
      const message=uiText('No se pudo guardar la visión:')+' '+uiText(error.message);
      $('#modelStatus').textContent=message;note(message);return false;
    }
  }
  const context=pendingModelContexts.get(selected)??modelPreferences[selected]?.context;
  S.model=selected;saveSettings();modelStateRevision++;loadingModelId=selected;setEngineBusy(true);schedulePreparationPoll();syncModelSelectionSummary();
  const button=$('#load');button.textContent=uiText('Cargando…');const started=Date.now();
  $('#modelStatus').textContent=uiText('Cargando')+' '+name+'…';
  const timer=setInterval(()=>{syncPreparationView();$('#modelStatus').textContent=preparationState?.cancel_requested?uiText('Cancelando la carga…'):uiText('Preparando')+' '+name+' · '+Math.floor((Date.now()-started)/1000)+' s';},1000);
  let loaded=false;
  try {
    const result=await requestJSON('/api/load',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:selected,context}),signal:AbortSignal.timeout(activeEngine==='maya'?1810000:910000)});
    if(result.status==='cancelled'){
      updatePreparation(result.preparation);setLoadedModel(null);setEngineState(result.engine_online===true);await loadModels();$('#modelStatus').textContent=uiText('Carga cancelada.');note('Carga cancelada.');return false;
    }
    const actual=result.loaded_model||result.model?.id;
    if(actual!==selected)throw new Error(uiText('El motor no confirmó el modelo seleccionado.'));
    pendingModelContexts.delete(selected);
    clearModelReloadNeeded(selected);
    updatePreparation(result.preparation);setEngineState(true);setLoadedModel(actual,true,result.context??null);await loadModels();$('#modelStatus').textContent=result.preparation?.mode==='on_demand'?uiText(result.preparation.message):uiText('Modelo listo.');note(result.preparation?.mode==='on_demand'?'Modelo cargado con lectura bajo demanda.':'Modelo listo.');
    plantillaRequest++;
    // The Jinja tool-protocol check is a Strata-only load report. Other local engines
    // (llama.cpp, Strata Rust, Maya) do not return it; that means "not applicable", not
    // "failed", so never bind their loaded model to a missing template result.
    if(activeEngine==='strata'){pintarPlantilla(result.template);plantillaConsultada=actual;}
    else{pintarPlantilla(null);plantillaConsultada='';}
    if(typeof syncAgentControls==='function')syncAgentControls();
    if(result.notice)note(uiText(result.notice));
    else if(result.warning)note(uiText('Plantilla jinja:')+' '+uiText(result.warning));
    else if(result.template&&result.template.reaplicacion)note(uiText('Plantilla jinja:')+' '+uiText(result.template.reaplicacion));
    loaded=true;
  }catch(error){await loadModels();$('#modelStatus').textContent=uiText('No se pudo cargar:')+' '+uiText(error.message);note($('#modelStatus').textContent);}
  finally{clearInterval(timer);loadingModelId=null;syncModelSelectionSummary();clearTimeout(preparationTimer);preparationTimer=null;modelStateRevision++;syncModelPicker();setEngineBusy(false);syncEngineCapabilities();pollStats();}
  return loaded;
}

/* ---------- plantilla jinja del modelo cargado ---------- */
const PLANTILLA_MAL=['sin_plantilla','correccion_no_aplicada','desactualizada','error','sin_comprobacion'];
let plantillaEstado=null,plantillaConsultada='',plantillaRequest=0;
// A local model whose template fails the tool-protocol check cannot call any of the optional assistant tools.
function localToolsUsable(){
  if(activeEngine==='api')return true;
  // Only the Strata core loads and checks a tokenizer chat template on the model's behalf.
  // Other local engines use their own native tool handling, so a missing Strata report
  // must not disable Memory, Skills, Chat Search or Continuous Learning.
  if(activeEngine!=='strata')return true;
  if(!loadedModel||plantillaConsultada!==loadedModel)return true;
  const check=plantillaEstado&&plantillaEstado.tools;
  return Boolean(check&&check.ok===true);
}
function pintarPlantilla(t){
  const fila=$('#templateRow'),txt=$('#templateTxt');if(!fila||!txt)return;
  if(!t){fila.hidden=true;plantillaEstado=null;return;}
  plantillaEstado=t;fila.hidden=false;
  const malo=PLANTILLA_MAL.includes(t.estado);
  const bytes=Number.isFinite(Number(t.bytes))?Number(t.bytes):null;
  const statusMap={
    aplicada:bytes!==null?uiText('plantilla del repo aplicada ({} B)').replace('{}',bytes):uiText('plantilla del repo aplicada'),
    sin_plantilla:uiText('FALTA la plantilla del modelo: el motor usará la general de serve/'),
    correccion_no_aplicada:uiText('activa la incrustada del GGUF: falta la corrección del repo'),
    desactualizada:uiText('la copia local no es la del repo: hay versión nueva'),
    sin_repo:bytes!==null?uiText('sin repo registrado: se usa la copia local ({} B)').replace('{}',bytes):uiText('sin repo registrado: se usa la copia local'),
    sin_correccion_en_repo:bytes!==null?uiText('el repo no publica plantilla: se usa la incrustada ({} B)').replace('{}',bytes):uiText('el repo no publica plantilla: se usa la incrustada'),
    sin_comprobacion:bytes!==null?uiText('sin red: se confía en la copia local ({} B)').replace('{}',bytes):uiText('sin red: se confía en la copia local')
  };
  const lineText=statusMap[t.estado]||uiText(t.linea||t.estado||'');
  // "llamadas json|xml" es lo que declara la plantilla de ESTE modelo: se lee de ella, no se
  // supone. Si alguna vez sale xml en un modelo que no lo pide, ahi se ve antes de la ronda.
  txt.textContent=lineText+(t.formato?' · '+uiText('llamadas')+': '+t.formato:'')+(t.reaplicacion?' · '+uiText(t.reaplicacion):'');
  txt.title=[t.repo||uiText('sin repo registrado'),t.archivo,t.sha_local?('sha '+t.sha_local):'',t.sha_repo?('repo '+t.sha_repo):'',t.revision?('revision '+t.revision):'',t.detalle||''].join(' · ');
  txt.dataset.bad=malo?'1':'';txt.dataset.ok=malo?'':'1';
  $('#templateFix').textContent=uiText(malo?'Aplicar la del repo':'Reaplicar del repo');
}
async function consultarPlantilla(modelo,aplicar){
  if(!modelo)return;
  if(activeEngine!=='strata'){pintarPlantilla(null);plantillaConsultada='';return;}
  const request=++plantillaRequest;
  const url=aplicar?'/api/template':'/api/template?model='+encodeURIComponent(modelo);
  try{
    const d=await requestJSON(url,{cache:'no-store',...(aplicar?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:modelo})}:{}),signal:AbortSignal.timeout(aplicar?180000:30000)});
    if(request!==plantillaRequest)return;
    pintarPlantilla(d);plantillaConsultada=modelo;
    if(typeof syncFunctionControls==='function')syncFunctionControls();
    if(typeof syncAgentControls==='function')syncAgentControls();
    if(aplicar)note('Plantilla jinja: '+(d.linea||d.estado));
  }catch(error){
    if(request!==plantillaRequest)return;
    pintarPlantilla({estado:'error',linea:'No se pudo comprobar la plantilla: '+error.message});
    plantillaConsultada=modelo;
    if(typeof syncFunctionControls==='function')syncFunctionControls();
    if(typeof syncAgentControls==='function')syncAgentControls();
  }
}
$('#templateFix').onclick=async()=>{
  const modelo=loadedModel||$('#model').value;if(!modelo){note('Selecciona un modelo.');return;}
  const b=$('#templateFix');b.disabled=true;b.textContent='Aplicando…';
  try{await consultarPlantilla(modelo,true);}finally{b.disabled=false;pintarPlantilla(plantillaEstado);}
};

/* ---------- MTP ---------- */
function syncDraftSettings() {
  const info=modelDrafts[$('#model').value]||{};
  const select=$('#draftSource');
  const options=[new Option('Desactivado','')];
  if(info.integrated)options.push(new Option('MTP integrado','integrated'));
  for(const file of info.files||[])options.push(new Option(file.name,file.path));
  if(info.source&&!options.some(option=>option.value===info.source))options.push(new Option(info.source,info.source));
  select.replaceChildren(...options);
  select.value=info.source||'';
  // A count saved outside the list (the engine takes what its own block guesses) is shown as it is.
  const tokens=$('#draftTokens'),saved=String(info.tokens||0);
  if(![...tokens.options].some(option=>option.value===saved))tokens.add(new Option(saved,saved));
  tokens.value=saved;
  const dflash2=(info.files||[]).some(file=>file.path===info.source&&/\(DFlash2\)$/.test(file.name));
  const dmtp=(info.files||[]).some(file=>file.path===info.source&&/\(DMTP\)$/.test(file.name));
  $('#draftStatus').textContent=info.pending?'Guardado. Se aplicará al recargar.':info.source==='integrated'?'MTP integrado':dmtp?'Borrador DMTP externo':dflash2?'Borrador DFlash2 externo':info.source?'Cabeza MTP externa':info.integrated?'MTP integrado':'Sin MTP integrado';
  updateControls();
}
async function saveDraftSettings(reload=false) {
  if(draftSaving||busy||engineBusy)return;
  const model=$('#model').value;
  if(!model)return;
  const source=$('#draftSource').value,tokens=Number($('#draftTokens').value);
  draftSaving=true;
  if(reload){modelStateRevision++;loadingModelId=model;setEngineBusy(true);schedulePreparationPoll();}
  updateControls();$('#draftStatus').textContent=reload?'Aplicando y recargando…':'Guardando…';
  try {
    const result=await requestJSON('/api/models/draft',{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({model,source,tokens,reload}),signal:AbortSignal.timeout(reload?910000:15000)
    });
    modelDrafts[model]={...result.draft,pending:result.pending};
    // A DFlash2 drafter is kept as its folder: the list shows it by name, not as the model.safetensors picked.
    if($('#model').value===model)syncDraftSettings();
    if($('#model').value===model)$('#draftStatus').textContent=result.cancelled?'Carga cancelada. Ajustes guardados.':result.reloaded?'Configuración aplicada.':result.pending?'Guardado. Se aplicará al recargar.':'Guardado para la próxima carga.';
    if(result.reloaded||result.cancelled)await loadModels();
  } catch(error) {$('#draftStatus').textContent='No se pudo guardar: '+error.message;}
  finally {
    draftSaving=false;
    if(reload){clearTimeout(preparationTimer);preparationTimer=null;modelStateRevision++;loadingModelId=null;setEngineBusy(false);syncModelSelectionSummary();pollStats();}
    updateControls();
  }
}
$('#draftSource').onchange=()=>{
  $('#draftTokens').value=$('#draftSource').value?($('#draftTokens').value==='0'?'2':$('#draftTokens').value):'0';
  markModelReloadNeeded();
  saveDraftSettings();
};
$('#draftTokens').onchange=()=>{markModelReloadNeeded();saveDraftSettings();};
$('#draftReload').onclick=()=>applyAndReloadModel();
const pickDraftPath=async(kind)=>{
  if(busy||engineBusy||draftSaving)return;
  const model=$('#model').value;
  try {
    const result=await requestJSON('/api/models/pick',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind})});
    if(result.cancelled||!result.path||$('#model').value!==model)return;
    const select=$('#draftSource');
    if(![...select.options].some(option=>option.value===result.path))select.add(new Option(result.path.split(/[\\/]/).pop(),result.path));
    select.value=result.path;if($('#draftTokens').value==='0')$('#draftTokens').value='2';
    markModelReloadNeeded();
    await saveDraftSettings();
  }catch(error){$('#draftStatus').textContent=error.message;}
};
$('#draftBrowse').onclick=()=>pickDraftPath('strata-draft');
if($('#draftBrowseFolder'))$('#draftBrowseFolder').onclick=()=>pickDraftPath('draft-folder');

/* ---------- contexto ---------- */
function updateContextSlider() {
  const input = $('#ctxInput');
  const label = formatTokens(input.valueAsNumber) + ' tokens';
  $('#ctxValue').textContent = label;
  input.setAttribute('aria-valuetext', label);
}
// The slider reaches the selected model's own maximum context (max_context: its GGUF, or what the provider
// reports), on every engine; a model that does not say keeps V-Agent's former limit.
const CONTEXT_FALLBACK=262144;
function shortTokens(n){return n>=1048576&&n%1048576===0?(n/1048576)+' M':Math.round(n/1024)+' k';}
function syncContextRange(model){
  const entry=modelCatalog?.find(m=>m.id===model),native=Number(entry?.max_context)||0,top=native>=2048?native:CONTEXT_FALLBACK;
  const input=$('#ctxInput');if(Number(input.max)!==top)input.max=String(top);
  const ticks=[2048,top/4,top/2,top*3/4,top].map(n=>{const span=document.createElement('span');span.textContent=shortTokens(Math.round(n));return span;});
  $('#ctxTicks').replaceChildren(...ticks);
  $('#ctxModelMax').textContent=!model?'':native?uiText('Máximo del modelo')+': '+formatTokens(native)+' tokens':uiText('El modelo no indica su máximo; se usa el de V-Agent')+': '+formatTokens(CONTEXT_FALLBACK)+' tokens';
}
function syncContextSelection() {
  const model = $('#model').value;
  syncContextRange(model);
  // A loaded model shows the context the engine really has (it may have been loaded from the API or
  // another window), unless the user is changing it right now.
  const running = model && model === loadedModel && contextCapacity ? contextCapacity : null;
  $('#ctxInput').value = pendingModelContexts.get(model) ?? running ?? modelPreferences[model]?.context ?? (modelContexts[model] || 16384);
  $('#ctxTarget').textContent = model ? modelNames[model] || model : uiText('Selecciona un modelo.');
  $('#ctxStatus').textContent = pendingModelContexts.has(model) && loadedModel!==model?'Se aplicará al cargar este modelo.':'';
  updateContextSlider();
  syncModelReloadBanners();
}
const pendingModelReload = new Set();
function ensureReloadBanner(id, host) {
  if (!host) return null;
  let banner = document.getElementById(id);
  if (!banner) {
    banner = document.createElement('div');
    banner.id = id;
    banner.className = 'model-reload-banner';
    banner.hidden = true;
    banner.innerHTML = '<span class="model-reload-text"></span><button type="button" class="model-reload-btn pill-btn"></button>';
    banner.querySelector('.model-reload-btn').onclick = () => applyAndReloadModel();
  }
  // Pinned directly under the window header: outside the sections that rearrange themselves below.
  if (banner.parentElement !== host || host.firstElementChild !== banner) host.prepend(banner);
  return banner;
}
function modelHasPendingReload(model = $('#model')?.value) {
  if (!model || loadedModel !== model || activeEngine === 'api') return false;
  return Boolean(
    pendingModelReload.has(model)
    || pendingModelContexts.has(model)
    || modelDrafts[model]?.pending
    || (typeof visionDirty === 'boolean' && visionDirty)
  );
}
function syncModelReloadBanners() {
  const model = $('#model')?.value;
  const show = modelHasPendingReload(model);
  const disabled = Boolean(busy || engineBusy || draftSaving || !model);
  const text = uiText('Hay cambios sin aplicar. Recarga el modelo para aplicarlos.');
  const btnLabel = uiText('Aplicar y recargar');
  // One banner per window, each at the very top of its own scrolling body. Both open at once only
  // when the user has two separate windows open, so the same action never repeats inside a window.
  const pairs = [
    ['modelReloadBanner', document.querySelector('#composerControls .controls-body') || document.getElementById('controls-model')],
    ['engineOptionsReloadBanner', document.getElementById('engineOptions')],
  ];
  for (const [id, host] of pairs) {
    if (!host) continue;
    const banner = ensureReloadBanner(id, host);
    if (!banner) continue;
    banner.hidden = !show;
    banner.querySelector('.model-reload-text').textContent = text;
    const btn = banner.querySelector('.model-reload-btn');
    btn.textContent = btnLabel;
    btn.disabled = disabled;
  }
}
function markModelReloadNeeded(model = $('#model')?.value) {
  if (model && loadedModel === model && activeEngine !== 'api') pendingModelReload.add(model);
  syncModelReloadBanners();
}
function clearModelReloadNeeded(model = null) {
  if (model) pendingModelReload.delete(model);
  else pendingModelReload.clear();
  syncModelReloadBanners();
}
window.markModelReloadNeeded = markModelReloadNeeded;
window.syncModelReloadBanners = syncModelReloadBanners;
window.applyAndReloadModel = applyAndReloadModel;

async function applyAndReloadModel() {
  const model = $('#model').value;
  if (busy || engineBusy || draftSaving || !model) return;
  const isLoaded = loadedModel === model;
  const status = $('#ctxStatus');
  // The user may change the selection while these requests are in flight. Keep the values that
  // belong to the captured model and do not let later UI reads save another model's settings.
  const visionValues=typeof visionDirty==='boolean'&&visionDirty&&$('#visionSettings')?{enabled:$('#visionEnabled').checked,mmproj:visionPathValue('visionPath'),encoder:visionPathValue('visionEncoder')}:null;
  const draftBox=document.getElementById('draftSettings');
  const draftValues=draftBox&&!draftBox.hidden&&$('#draftSource')&&$('#draftTokens')?{source:$('#draftSource').value,tokens:Number($('#draftTokens').value)}:null;
  const tokens=$('#ctxInput')?.valueAsNumber;
  if (status) status.textContent = isLoaded ? uiText('Aplicando y recargando el modelo…') : uiText('Guardando ajustes…');
  try {
    // 1. Flush all model preferences (context, KV cache, load settings, engine options, profiles, llama/rust draft)
    queueModelPreferences();
    await flushModelPreferences();
    // 2. Save pending Vision / mmproj edits if modified
    if (visionValues) await savePendingVision(model, visionValues);
    // 3. Save Strata MTP / draft selection (without separate partial reload)
    if (draftValues) {
      const dRes = await requestJSON('/api/models/draft', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({model, ...draftValues, reload: false}),
        signal: AbortSignal.timeout(15000)
      });
      modelDrafts[model] = {...dRes.draft, pending: dRes.pending};
    }
    // 4. Persist context explicitly to backend config (even if not loaded yet)
    if (!isLoaded) {
      if (Number.isFinite(tokens) && tokens > 0) {
        await requestJSON('/api/context', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({tokens, model})
        });
      }
      pendingModelContexts.delete(model);
      clearModelReloadNeeded(model);
      await loadModels();
      if (status && $('#model').value===model) status.textContent = uiText('Ajustes guardados para la próxima carga.');
      note(uiText('Ajustes guardados para la próxima carga.'));
      return;
    }
    // 5. Full clean unload + load so EVERY changed parameter (context, KV, MTP, mmproj, engine options) applies together
    modelStateRevision++;
    setEngineBusy(true);
    try {
      await requestJSON('/api/unload', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}', signal: AbortSignal.timeout(130000)});
      setLoadedModel(null);
    } finally {
      modelStateRevision++;
      setEngineBusy(false);
    }
    const reloaded=await loadModel(model);
    if(!reloaded)return;
    pendingModelContexts.delete(model);
    clearModelReloadNeeded(model);
    if (status && $('#model').value===model) status.textContent = uiText('Contexto aplicado.');
  } catch (error) {
    if (status) status.textContent = uiText('Error: ') + error.message;
    note(uiText('Error: ') + error.message);
    await loadModels();
  } finally {
    syncModelReloadBanners();
    pollStats();
  }
}

$('#ctxInput').addEventListener('input', () => {
  const model=$('#model').value;
  if(model){pendingModelContexts.set(model,$('#ctxInput').valueAsNumber);queueModelPreferences();requestMemoryEstimate(false,75);markModelReloadNeeded(model);}
  if(model&&loadedModel!==model)$('#ctxStatus').textContent='Se aplicará al cargar este modelo.';
  updateContextSlider();
  if(model&&loadedModel===model)$('#ctxStatus').textContent=uiText('Pulsa Aplicar y recargar para usarlo ahora.');updateControls();
});
$('#ctxApply').onclick = () => applyAndReloadModel();

/* ---------- estadísticas ---------- */
let contextCapacity=null;
// Within one reply the context only grows; a sample or round count a few tokens below what is already
// shown (llama.cpp counts its live tokens slightly differently) must not move the meter backwards.
// The exact final count is shown when the reply ends.
function raiseGenerationUsage(generation,usage){
  if(!usage||!Number.isFinite(usage.prompt_tokens))return;
  const norm={...usage,prompt_tokens:usage.prompt_tokens,completion_tokens:Number.isFinite(usage.completion_tokens)?usage.completion_tokens:0,limit:usage.limit??generation.usage?.limit};
  const total=value=>value?(value.prompt_tokens||0)+(value.completion_tokens||0):0;
  generation.contextSeen=true;
  if(generation.usage&&total(norm)<total(generation.usage))return;
  generation.usage=norm;syncContextMeter();
}
async function pollLiveContext(generation){
  if(activeGeneration!==generation||generation.stopped||generation.contextDone)return;
  try{
    const signal=typeof AbortSignal!=='undefined'&&typeof AbortSignal.any==='function'&&typeof AbortSignal.timeout==='function'
      ?AbortSignal.any([generation.controller.signal,AbortSignal.timeout(2500)]):generation.controller.signal;
    const data=await requestJSON('/api/context/usage',{cache:'no-store',signal});
    const usage=data.usage;
    // A run id the response headers could not show (an older core, a proxy): this chat's own run is the one
    // the core reports for this conversation and model while this reply is the active generation.
    if(!generation.runId&&data.run_id&&data.conversation_id===activeChatId()&&data.model===generation.provenance.model)generation.runId=data.run_id;
    if(activeGeneration===generation&&!generation.contextDone&&data.run_id===generation.runId&&data.conversation_id===activeChatId()&&data.model===generation.provenance.model&&usage&&Number.isFinite(usage.used)){
      if(usage.source==='live')generation.contextSeen=true;
      if(generation.contextSeen)raiseGenerationUsage(generation,{prompt_tokens:usage.prompt_tokens,completion_tokens:usage.completion_tokens,limit:usage.limit});
    }
  }catch{}
  finally{if(activeGeneration===generation&&!generation.stopped&&!generation.contextDone)generation.contextTimer=setTimeout(()=>pollLiveContext(generation),900);}
}
function formatTokens(value) {return Math.round(value).toLocaleString(window.VALI18n?.locale||'es-ES');}
function messageContextUsage(message){
  const usage=message?.usage;
  if(usage&&Number.isFinite(usage.prompt_tokens)&&Number.isFinite(usage.completion_tokens))return {prompt_tokens:usage.prompt_tokens,completion_tokens:usage.completion_tokens,limit:usage.limit};
  const detail=message?.performance?.detail;
  if(detail&&(Number.isFinite(detail.promptNew)||Number.isFinite(detail.cached))&&Number.isFinite(detail.generated)){
    return {prompt_tokens:(Number.isFinite(detail.promptNew)?detail.promptNew:0)+(Number.isFinite(detail.cached)?detail.cached:0),completion_tokens:detail.generated,limit:usage?.limit};
  }
  return null;
}
function syncContextMeter() {
  const currentLimit=loadedModel?(contextCapacity||modelContexts[loadedModel]||null):null;
  const selectedId=document.getElementById('model')?.value||null;
  const fallbackLimit=currentLimit||(selectedId?modelContexts[selectedId]||null:null);
  let previous=null,previousUsage=null;
  for(let index=messages.length-1;index>=0;index--){
    const message=messages[index];
    if(message.pre_compaction||(message.role!=='assistant'&&!message.compacted))continue;
    const usage=messageContextUsage(message);
    if(usage){previous=message;previousUsage=usage;break;}
  }
  const live=activeGeneration&&activeGeneration.provenance?.model===loadedModel&&activeGeneration.usage&&Number.isFinite(activeGeneration.usage.prompt_tokens)&&Number.isFinite(activeGeneration.usage.completion_tokens)?activeGeneration:null;
  // The conversation keeps its own last measure even when no model is loaded, the model was ejected or another
  // chat is opened; the live request overrides it while it runs.
  const usage=live?live.usage:previousUsage;
  const usageModel=live?live.provenance.model:(previous?.model||null);
  if(usage){
    let limit=Number.isFinite(usage.limit)&&usage.limit>0?usage.limit:null;
    if(!limit){
      if(usageModel&&usageModel===loadedModel&&contextCapacity)limit=contextCapacity;
      else if(usageModel&&modelContexts[usageModel])limit=modelContexts[usageModel];
      else limit=fallbackLimit;
    }else if(!live&&usageModel&&usageModel===loadedModel&&currentLimit&&limit!==currentLimit){
      // After applying a new context size to the same model, keep the conversation measure with the current limit.
      limit=currentLimit;
    }
    updateContextMeter({limit,used:usage.prompt_tokens+usage.completion_tokens,prompt_tokens:usage.prompt_tokens,completion_tokens:usage.completion_tokens,source:live?'live':'last'});
    return;
  }
  const empty=!messages.length;
  // An empty chat with no model loaded must stay blank (— / —) rather than inventing 0 / <selected model>.
  updateContextMeter({limit:currentLimit,used:empty&&currentLimit?0:null,prompt_tokens:0,completion_tokens:0,source:null});
}
function updateContextMeter(usage) {
  const limit=Number.isFinite(usage?.limit)&&usage.limit>0?usage.limit:null;
  const used=Number.isFinite(usage?.used)&&usage.used>=0?usage.used:null;
  const percent=used!==null&&limit?used*100/limit:null;
  const numbers=(used===null?'—':formatTokens(used))+' / '+(limit?formatTokens(limit):'—');
  const ratio=percent===null?'—':percent.toLocaleString(window.VALI18n?.locale||'es-ES',{maximumFractionDigits:1})+' %';
  $('#ctxLabel').textContent=numbers+' · '+ratio;
  // The same measure, always in sight in the chat's header (the composer's button can be hidden or moved).
  const ring=$('#ctxRing');
  if(ring){ring.hidden=!limit;$('#ctxRingLabel').textContent=(used===null?'—':formatTokens(used))+' / '+formatTokens(limit||0);
    ring.querySelector('.ctx-ring-fill').setAttribute('stroke-dasharray',(percent===null?0:Math.min(100,percent)).toFixed(1)+' 100');
    ring.dataset.level=percent>=95?'full':percent>=80?'high':'normal';ring.setAttribute('aria-label',uiText('Contexto')+': '+numbers+' tokens · '+ratio);ring.title=uiText('Contexto')+': '+numbers+' tokens · '+ratio;}
  const contextSummary=uiText('Contexto')+': '+numbers+' tokens · '+ratio;
  $('#ctxBtn').setAttribute('aria-label',contextSummary);
  $('#contextUsageNumbers').textContent=numbers;$('#contextUsagePercent').textContent=ratio;
  const meter=$('#contextUsageBar');meter.style.setProperty('--context-fill',percent===null?'0%':Math.min(100,percent)+'%');meter.dataset.level=percent>=95?'full':percent>=80?'high':'normal';
  if(percent===null){meter.removeAttribute('aria-valuenow');meter.setAttribute('aria-valuetext',uiText('Sin medida disponible'));}
  else {meter.setAttribute('aria-valuenow',Math.min(100,percent).toFixed(1));meter.setAttribute('aria-valuetext',numbers+' tokens, '+ratio);}
  const title=used===null?uiText('Sin medida para este chat y modelo.'):!usage.source?uiText('Chat nuevo.'):uiText(usage.source==='live'?'Petición en curso':'Última medida de este chat')+': '+formatTokens(usage.prompt_tokens||0)+' '+uiText('tokens de entrada')+' + '+formatTokens(usage.completion_tokens||0)+' '+uiText('de salida, incluido el razonamiento. Incluye la plantilla y las herramientas activadas. No cuenta el texto aún sin enviar.');
  $('#contextUsage').title=title;
}

function apiUsageNumber(value){
  if(typeof value==='number'&&Number.isFinite(value)&&value>=0)return value;
  if(typeof value==='string'&&value.trim()!==''&&Number.isFinite(Number(value)))return Number(value);
  return null;
}
function apiUsageCached(usage){
  if(!usage||typeof usage!=='object')return null;
  const details=usage.prompt_tokens_details||{},inputDetails=usage.input_tokens_details||{};
  for(const value of [details.cached_tokens,inputDetails.cached_tokens,usage.prompt_cache_hit_tokens,usage.cached_tokens,usage.cache_read_input_tokens]){
    const number=apiUsageNumber(value);if(number!==null)return number;
  }
  return null;
}
function apiUsageLeaves(usage){
  const rows=[];const walk=(value,prefix,depth)=>{
    if(!value||typeof value!=='object'||Array.isArray(value)||depth>3)return;
    for(const [key,item] of Object.entries(value)){
      const path=prefix?prefix+'.'+key:key;
      if(typeof item==='number'&&Number.isFinite(item))rows.push([path,item]);
      else if(typeof item==='boolean')rows.push([path,item]);
      else if(item&&typeof item==='object'&&!Array.isArray(item))walk(item,path,depth+1);
    }
  };
  walk(usage,'',0);return rows;
}
function renderApiTelemetry(s){
  const api=activeEngine==='api',panel=$('#apiTelemetry');if(!panel)return;
  if(!api&&panel.hidden&&panel._localHiddenSet)return;
  const localBlocks=[...document.querySelectorAll('.telemetry>.telemetry-memory,.telemetry>.metrics-more')];
  for(const block of localBlocks)block.hidden=api;
  panel.hidden=!api;panel._localHiddenSet=!api;if(!api)return;
  const usage=s?.last_usage&&typeof s.last_usage==='object'?s.last_usage:null;
  const number=value=>apiUsageNumber(value);
  const show=(id,text)=>{const node=$('#'+id);if(node)node.textContent=text;};
  const fmtPct=pct=>pct===null?'—':(pct>=90?uiDecimal(pct,1):String(Math.round(pct)))+' %';
  const prompt=number(usage?.prompt_tokens),completion=number(usage?.completion_tokens),cached=apiUsageCached(usage);
  const hit=prompt>0&&cached!==null?(cached/prompt*100):null;
  show('st-api-prompt',prompt===null?'—':formatTokens(prompt));
  show('st-api-completion',completion===null?'—':formatTokens(completion));
  show('st-api-cached',cached===null?'—':formatTokens(cached));
  show('st-api-hit',fmtPct(hit));
  show('st-api-last-note',usage?formatTokens(prompt===null?0:prompt+(completion||0))+' tokens':'—');
  const hitNode=$('#st-api-hit');if(hitNode){hitNode.dataset.level=hit===null?'unknown':hit>=90?'good':hit>=50?'medium':'low';hitNode.title=uiText('Porcentaje de tokens de entrada servidos por la caché de la API en la última petición.');}
  const reasoning=number(usage?.completion_tokens_details?.reasoning_tokens);
  if($('#st-api-reasoning-row'))$('#st-api-reasoning-row').hidden=reasoning===null;
  show('st-api-reasoning',reasoning===null?'—':formatTokens(reasoning));
  const cost=number(usage?.cost);
  if($('#st-api-cost-row'))$('#st-api-cost-row').hidden=cost===null;
  show('st-api-cost',cost===null?'—':cost.toLocaleString(window.VALI18n?.locale||'es-ES',{maximumFractionDigits:6}));
  const leaves=usage?apiUsageLeaves(usage):[],details=$('#apiUsageDetails'),leafBox=$('#apiUsageLeaves');
  if(details&&leafBox){details.hidden=!leaves.length;leafBox.replaceChildren();for(const [key,value] of leaves){const line=document.createElement('div');const dt=document.createElement('dt');dt.textContent=key;const dd=document.createElement('dd');dd.textContent=String(value);line.append(dt,dd);leafBox.append(line);}}
  let promptTotal=0,completionTotal=0,cachedTotal=0,requests=0;
  for(const message of Array.isArray(messages)?messages:[]){
    if(!message||message.pre_compaction||message.role!=='assistant')continue;
    const detail=message.performance?.detail;
    if(detail&&(detail.promptNew!=null||detail.cached!=null||detail.generated!=null)){
      const fresh=number(detail.promptNew)||0,cTok=number(detail.cached)||0;
      promptTotal+=fresh+cTok;cachedTotal+=cTok;completionTotal+=number(detail.generated)||0;
      requests+=Math.max(1,number(detail.rounds)||1);continue;
    }
    const item=message.usage;if(!item||typeof item!=='object')continue;
    const p=number(item.prompt_tokens)||0,c=number(item.completion_tokens)||0;
    if(!p&&!c)continue;
    promptTotal+=p;completionTotal+=c;cachedTotal+=apiUsageCached(item)||0;requests++;
  }
  // Include live rounds already finished inside the active in-flight generation so both sections stay synchronized in real time.
  const liveUsageList=typeof activeGeneration!=='undefined'&&Array.isArray(activeGeneration?.liveUsages)?activeGeneration.liveUsages:null;
  if(liveUsageList&&liveUsageList.length){
    for(const item of liveUsageList){
      const p=number(item?.prompt_tokens)||0,c=number(item?.completion_tokens)||0;
      if(!p&&!c)continue;
      promptTotal+=p;completionTotal+=c;cachedTotal+=apiUsageCached(item)||0;requests++;
    }
  }
  const sessionHit=promptTotal>0?(cachedTotal/promptTotal*100):null;
  show('st-api-session-requests',requests?requests+' '+uiText('peticiones'):'—');
  show('st-api-session-prompt',requests?formatTokens(promptTotal):'—');
  show('st-api-session-completion',requests?formatTokens(completionTotal):'—');
  show('st-api-session-total',requests?formatTokens(promptTotal+completionTotal):'—');
  show('st-api-session-cached',requests?formatTokens(cachedTotal):'—');
  show('st-api-session-hit',fmtPct(sessionHit));
  const sessionHitNode=$('#st-api-session-hit');if(sessionHitNode)sessionHitNode.dataset.level=sessionHit===null?'unknown':sessionHit>=90?'good':sessionHit>=50?'medium':'low';
}
function renderHardwareStats(s) {
  lastHardwareState=s;if(!$('#drawer')?.classList.contains('closed'))renderSystemMetrics(s);
  renderApiTelemetry(s);
  const number=value=>typeof value==='number'&&Number.isFinite(value)&&value>=0?value:null;
  const setText=(el,val)=>{if(el&&el.textContent!==val)el.textContent=val;};
  const g=s?.gpu||{}, ram=s?.ram||{}, live=s?.live||{}, last=s?.last||{}, ex=s?.expert||{}, disk=s?.disk||{};
  const active=!!s?.loaded&&['reading','generating','decoding'].includes(live.state);
  const card=$('#engineCard');if(card&&card.dataset.active!==String(active))card.dataset.active=String(active);
  setText($('#st-state'),!s?'Sin conexión':s.engine_online===false?'Motor apagado':!s.loaded?'Sin modelo':live.state==='reading'?(number(live.prompt_total)>0&&number(live.prompt_read)!==null?uiText('Leyendo')+' · '+Math.min(100,Math.floor(100*live.prompt_read/live.prompt_total))+' %':'Leyendo'):active?'Generando':'En reposo');
  const dec=s?.loaded?(active&&number(live.tok_s)!==null?number(live.tok_s):number(last.decode)):null;
  const promptMs=number(last.prompt_ms), promptRead=number(last.prompt_read);
  const pre=s?.loaded?(active&&number(live.prefill)!==null?number(live.prefill):number(last.prefill)??(promptMs>0&&promptRead!==null?promptRead/(promptMs/1000):null)):null;
  setText($('#st-speed-label'),active?'Generación':'Última generación');
  setText($('#st-prefill-label'),active?'Lectura':'Última lectura');
  setText($('#st-speed'),dec===null?'—':uiDecimal(dec,1));
  setText($('#st-prefill'),pre===null?'—':pre.toLocaleString(window.VALI18n?.locale||'es-ES',{maximumFractionDigits:pre<100?1:0}));
  const liveBox=activeGeneration?.box?.isConnected?activeGeneration.box:null;
  if(liveBox&&activeGeneration?.modelConfirmed&&active&&s.model===activeGeneration.provenance.model){const liveRates={};if(number(live.tok_s)>0)liveRates.predicted_per_second=live.tok_s;if(live.state==='reading'&&number(live.prefill)>0)liveRates.prompt_per_second=live.prefill;updateResponsePerformance(activeGeneration,liveRates,true);showLiveResponseMetrics(activeGeneration,liveBox);}
  function memory(id,used,total) {
    used=number(used);total=number(total);
    const known=used!==null&&total>0, meter=$('#'+id+'-meter');
    const pct=known?Math.max(0,Math.min(100,used/total*100)):0;
    const label=known?uiDecimal(used,1)+' / '+uiDecimal(total,1)+' GB':'—';
    setText($('#'+id),label);
    const fill=pct.toFixed(1)+'%';
    if(meter._lastFill!==fill){meter._lastFill=fill;meter.style.setProperty('--fill',fill);}
    const high=String(known&&pct>=90);if(meter.dataset.high!==high)meter.dataset.high=high;
    const valueText=known?label+' · '+uiDecimal(pct,1)+'%':uiText('Sin datos');
    if(meter._lastAria!==valueText){meter._lastAria=valueText;meter.setAttribute('aria-valuetext',valueText);if(known)meter.setAttribute('aria-valuenow',pct.toFixed(1));else meter.removeAttribute('aria-valuenow');}
  }
  memory('st-vram',number(g.vram_mib)===null?null:g.vram_mib/1024,number(g.vram_total_mib)===null?null:g.vram_total_mib/1024);
  memory('st-ram',ram.used_gib,ram.total_gib);
  const gpuTitle=g.name||uiText('No disponible en este equipo');if($('#st-gpu').title!==gpuTitle)$('#st-gpu').title=gpuTitle;
  setText($('#st-gpu'),[number(g.util)===null?null:g.util+'%',number(g.temp)===null?null:g.temp+' °C',number(g.power)===null?null:Math.round(g.power)+' W'].filter(v=>v!==null).join(' · ')||'—');
  setText($('#st-disk'),number(disk.read_mbs)===null?'—':uiDecimal(disk.read_mbs,1)+' MB/s');
  const cacheTip=uiText('Disponible solo si el motor informa de la caché de expertos.');
  if($('#st-cache').title!==cacheTip)$('#st-cache').title=cacheTip;
  if($('#st-hit').title!==cacheTip)$('#st-hit').title=cacheTip;
  const cacheText=number(ex.slots)===null?uiText('No disponible'):ex.slots+' exp'+(number(ex.mib)===null?'':' · '+uiDecimal(ex.mib/1024,1)+' GB');
  const hitText=number(last.hit)===null?uiText('No disponible'):Math.round(Math.min(1,last.hit)*100)+'%';
  setText($('#st-cache'),cacheText);
  setText($('#st-hit'),hitText);
  // Expert cache rows only mean something on engines that report them (Strata): hide them otherwise.
  for(const id of ['st-cache','st-hit']){const row=$('#'+id).closest('div');if(row){const hide=$('#'+id).textContent===uiText('No disponible');if(row.hidden!==hide)row.hidden=hide;}}
  const nextTitle=(active&&dec!==null?Math.round(dec)+' t/s · ':'')+'V-Agent';
  if(document.title!==nextTitle)document.title=nextTitle;
}

let statsPending = false, statsStream = null, statsStreamOk = false, statsRaf = 0, pendingStatsSnap = null;
function connectionView(s){
  if(s&&s.loaded)return {online:true,text:'Agente conectado'};
  if(!s||s.engine_online===false)return {online:false,text:'Sin conexión'};
  if(s.preparation&&s.preparation.active)return {online:false,text:'Cargando…'};
  return {online:false,text:'Sin modelo'};
}
function renderConnection(s){
  const view=connectionView(s);
  const connection=$('#connection'),text=$('#connectionText');
  if(connection)connection.classList.toggle('online',view.online);
  if(text)text.textContent=view.text;
}
function applyStatsSnapshot(s, { hardwareOnly = false } = {}){
  updatePreparation(s.preparation);
  renderConnection(s);
  renderHardwareStats(s);
  if(hardwareOnly)return;
  const loaded=Boolean(s.loaded);
  $("#engineCard").classList.toggle("online", loaded);
  const nextOnline=s.engine_online !== false;
  if(engineOnline!==nextOnline)setEngineState(nextOnline);
  const nextModel=loaded?(s.model||loadedModel):null;
  const nextCap=s.context_usage?.limit??s.context??null;
  const capChanged=nextCap!==null&&nextCap!==contextCapacity;
  if(loadedModel!==nextModel||!modelStateKnown||capChanged)setLoadedModel(nextModel,true,nextCap);
}
function applyStatsOffline(){
  renderConnection(null);
  setLoadedModel(null,false);
  $("#engineCard").classList.remove("online");
  renderHardwareStats(null); updateContextMeter(null);
}
function flushStatsFrame(){
  statsRaf=0;
  const s=pendingStatsSnap;pendingStatsSnap=null;
  if(s)applyStatsSnapshot(s,{hardwareOnly:engineBusy});
}
function stopStatsStream(){
  statsStreamOk=false;
  pendingStatsSnap=null;
  if(statsRaf){cancelAnimationFrame(statsRaf);statsRaf=0;}
  if(statsStream){try{statsStream.close();}catch{}statsStream=null;}
}
function startStatsStream(){
  if(typeof EventSource!=='function'||document.hidden)return false;
  if(statsStream&&statsStream.readyState!==2)return true;
  if(statsStream)stopStatsStream();
  try{
    const src=new EventSource((window.VAL_CORE_BASE||'')+'/api/stats/stream');
    statsStream=src;
    src.onmessage=event=>{
      statsStreamOk=true;
      let s;try{s=JSON.parse(event.data);}catch{return;}
      if(document.hidden||typeof requestAnimationFrame!=='function'){applyStatsSnapshot(s,{hardwareOnly:engineBusy});return;}
      pendingStatsSnap=s;
      if(!statsRaf)statsRaf=requestAnimationFrame(flushStatsFrame);
    };
    src.onerror=()=>{stopStatsStream();};
    return true;
  }catch{stopStatsStream();return false;}
}
async function pollStats() {
  if (statsPending) return; statsPending = true; const stateRevision=modelStateRevision;
  try {
    const s = await requestJSON("/api/stats", {signal:AbortSignal.timeout(20000)});
    applyStatsSnapshot(s, { hardwareOnly: stateRevision!==modelStateRevision||engineBusy });
  } catch (e) {
    if(stateRevision!==modelStateRevision||engineBusy)return;
    applyStatsOffline();
  } finally { statsPending=false; }
}

/* ---------- administrador de modelos de la API ---------- */
let apiModelsManagerRows=[],apiModelsHiddenOnly=false;
function paintApiModelsManager(){
  const box=$('#apiModelsList');if(!box)return;
  const query=($('#apiModelsSearch')?.value||'').trim().toLocaleLowerCase();
  const rows=apiModelsManagerRows.filter(row=>{
    if(apiModelsHiddenOnly&&!row.hidden)return false;
    return !query||((row.name||'')+' '+(row.model_id||'')+' '+(row.id||'')).toLocaleLowerCase().includes(query);
  });
  const hiddenTotal=apiModelsManagerRows.filter(row=>row.hidden).length;
  if($('#apiModelsHiddenCount'))$('#apiModelsHiddenCount').textContent=String(hiddenTotal);
  if($('#apiModelsCount'))$('#apiModelsCount').textContent=rows.length+' / '+apiModelsManagerRows.length+' '+uiText('modelos');
  $('#apiModelsHiddenOnly')?.setAttribute('aria-pressed',String(apiModelsHiddenOnly));
  box.replaceChildren();
  if(!rows.length){
    const empty=document.createElement('div');empty.className='api-models-empty';
    empty.textContent=query?uiText('Ningún modelo coincide.'):apiModelsHiddenOnly?uiText('No hay modelos ocultados.'):uiText('La conexión API no devolvió modelos.');
    box.append(empty);return;
  }
  for(const model of rows){
    const row=document.createElement('div');row.className='api-model-row';row.setAttribute('role','listitem');row.dataset.hidden=String(!!model.hidden);
    const text=document.createElement('div');text.className='api-model-text';
    const name=document.createElement('strong');name.textContent=model.name||model.model_id||model.id;
    const meta=document.createElement('small');meta.className='mini';
    meta.textContent=[model.model_id||'',model.context?uiNumber(model.context)+' '+uiText('tokens de contexto'):'',model.max_output_tokens?uiText('Salida máxima')+' '+uiNumber(model.max_output_tokens):''].filter(Boolean).join(' · ');
    text.append(name,meta);
    const badge=document.createElement('span');badge.className='api-model-state';badge.textContent=uiText(model.hidden?'Oculto':'Visible');
    const renameBtn=document.createElement('button');renameBtn.type='button';renameBtn.className='api-model-rename';renameBtn.textContent=uiText('Renombrar');
    renameBtn.onclick=async()=>{
      const nextName=await valConfirm({title:uiText('Renombrar modelo'),message:model.model_id||model.id,confirm:uiText('Guardar'),input:{value:model.custom_name?(model.name||''):'',placeholder:model.reported_display_name||model.model_id||''}});
      if(nextName===false||nextName===null||nextName===undefined)return;
      const status=$('#apiModelsStatus');status.textContent=uiText('Guardando…');
      try{
        await requestJSON('/api/harness/remote-model-config',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:model.id,display_name:String(nextName).trim()})});
        const data=await requestJSON('/api/harness/api-models',{cache:'no-store'});
        apiModelsManagerRows=Array.isArray(data.models)?data.models:[];
        paintApiModelsManager();await loadModels();
        $('#apiModelsStatus').textContent=uiText('Nombre del modelo actualizado.');
      }catch(error){$('#apiModelsStatus').textContent=error.message;}
    };
    const toggle=document.createElement('button');toggle.type='button';toggle.className='api-model-toggle';toggle.dataset.hidden=String(!!model.hidden);
    toggle.textContent=uiText(model.hidden?'Mostrar':'Ocultar');
    toggle.disabled=!!model.in_use&&!model.hidden;
    if(toggle.disabled)toggle.title=uiText('Está en uso. Deja de usarlo para poder ocultarlo.');
    toggle.onclick=async()=>{
      toggle.disabled=true;const status=$('#apiModelsStatus');status.textContent=uiText('Guardando…');
      try{
        const data=await requestJSON('/api/harness/api-models',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:model.id,hidden:!model.hidden})});
        apiModelsManagerRows=Array.isArray(data.models)?data.models:[];
        paintApiModelsManager();await loadModels();
        $('#apiModelsStatus').textContent=uiText(model.hidden?'El modelo vuelve a estar disponible.':'El modelo queda oculto del selector rápido.');
      }catch(error){$('#apiModelsStatus').textContent=error.message;paintApiModelsManager();}
    };
    row.append(text,badge,renameBtn,toggle);box.append(row);
  }
}
async function openApiModelsManager(){
  const dialog=$('#apiModelsDialog');if(!dialog)return;
  $('#apiModelsSearch').value='';apiModelsHiddenOnly=false;apiModelsManagerRows=[];
  $('#apiModelsStatus').textContent=uiText('Leyendo modelos de la API…');paintApiModelsManager();
  if(!dialog.open)dialog.showModal();window.VALI18n?.observe?.(dialog);
  try{const data=await requestJSON('/api/harness/api-models',{cache:'no-store'});apiModelsManagerRows=Array.isArray(data.models)?data.models:[];$('#apiModelsStatus').textContent='';}
  catch(error){$('#apiModelsStatus').textContent=error.message;}
  paintApiModelsManager();
}
if($('#apiModelsDialog')){
  const apiModelsDialog=$('#apiModelsDialog');
  $('#closeApiModels').onclick=()=>apiModelsDialog.close();
  $('#apiModelsDone').onclick=()=>apiModelsDialog.close();
  apiModelsDialog.addEventListener('click',event=>{if(event.target===apiModelsDialog)apiModelsDialog.close();});
  $('#apiModelsSearch').addEventListener('input',paintApiModelsManager);
  $('#apiModelsHiddenOnly').onclick=()=>{apiModelsHiddenOnly=!apiModelsHiddenOnly;paintApiModelsManager();};
  if($('#apiModelsFetch'))$('#apiModelsFetch').onclick=async()=>{
    const btn=$('#apiModelsFetch'),status=$('#apiModelsStatus');btn.disabled=true;status.textContent=uiText('Actualizando modelos desde la API…');
    try{
      const data=await requestJSON('/api/harness/api-models/fetch',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}',signal:AbortSignal.timeout(70000)});
      apiModelsManagerRows=Array.isArray(data.models)?data.models:[];paintApiModelsManager();await loadModels();
      status.textContent=uiText('Modelos actualizados')+': '+(data.total||0);
    }catch(error){status.textContent=error.message;}finally{btn.disabled=false;}
  };
  const setAllApiVisibility=async hideAll=>{
    const status=$('#apiModelsStatus');status.textContent=uiText('Guardando…');
    try{
      const data=await requestJSON('/api/harness/api-models',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({hidden_all:hideAll})});
      apiModelsManagerRows=Array.isArray(data.models)?data.models:[];paintApiModelsManager();await loadModels();
      status.textContent=uiText(hideAll?'Modelos ocultados (se mantuvo visible el que está en uso).':'Todos los modelos vuelven a estar visibles.');
    }catch(error){status.textContent=error.message;}
  };
  if($('#apiModelsShowAll'))$('#apiModelsShowAll').onclick=()=>setAllApiVisibility(false);
  if($('#apiModelsHideAll'))$('#apiModelsHideAll').onclick=()=>setAllApiVisibility(true);
}
