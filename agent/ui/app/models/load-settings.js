/* Load controls are per-model. Estimates are debounced and only requested in the open model window. */
const LOAD_DEFAULTS={auto:true,parallel:1,batch:0,ubatch:0,checkpoints:-1,gpu_layers:-1,cpu_moe:0,fit_target:0};
// Automatic llama.cpp keeps 8 context checkpoints (load_settings.AUTO_CHECKPOINTS): hybrid and sliding-window
// models reuse the conversation from them instead of reading it again every turn (issue #2). Strata uses its
// own engine default (probed from `strata-poly --help`, 6 in v0.2.20-poly.12).
const LLAMA_AUTO_CHECKPOINTS=8;
function engineAutoCheckpoints(){
  if(activeEngine==='llama')return loadCurrent.auto?LLAMA_AUTO_CHECKPOINTS:(loadCapabilities?.checkpoints_default??32);
  if(activeEngine==='strata')return loadCapabilities?.checkpoints_default??6;
  return 1;
}
function shownCheckpoints(load){return load.checkpoints<0?engineAutoCheckpoints():load.checkpoints;}
// llama.cpp only: automatic = --fit (fit_target is its VRAM margin); manual = layers by hand.
const LOAD_LLAMA_FIELDS=new Set(['gpu_layers','cpu_moe','fit_target']);
const DRAFT_DEFAULTS={enabled:false,path:'',type:'auto',max:3,min:0};
let loadCurrent={...LOAD_DEFAULTS},draftCurrent={...DRAFT_DEFAULTS},memoryTimer=0,memoryController=null,memoryKey='',memoryLast=null,loadCapabilities=null;
let engineProfilesByKind={strata:[],llama:[],rust:[],maya:[]},engineProfilesLoaded=false,engineProfileMode='auto',engineProfileModel=null;
function isEngineAutoMode(){return engineProfileMode==='auto';}
function activeEngineProfiles(){return engineProfilesByKind[activeEngine]||[];}
function currentEngineProfile(){return activeEngineProfiles().find(p=>p.id===engineProfileMode)||null;}
function cleanEngineValues(obj){const out={};for(const [k,v] of Object.entries(obj||{}))if(v!==null&&v!==undefined&&v!=='')out[k]=v;return out;}
function applyEngineProfileMode(mode){
  const prevModel=document.getElementById('model')?.value;
  if(mode==='auto'){
    engineProfileMode='auto';
    loadCurrent={...LOAD_DEFAULTS,auto:true};
    engineCurrent={};
  }else if(mode==='custom'){
    engineProfileMode='custom';
    // Keep Auto (--fit) enabled by default in Personalizado so the user can edit individual options
    // while letting --fit manage GPU layers unless they explicitly switch to "Por capas".
    loadCurrent={...LOAD_DEFAULTS,...loadCurrent};
  }else{
    const prof=activeEngineProfiles().find(p=>p.id===mode);
    if(!prof)return;
    engineProfileMode=prof.id;
    loadCurrent={...LOAD_DEFAULTS,...(prof.load||{})};
    engineCurrent=structuredClone(prof.engine||{});
  }
  if(prevModel){
    modelPreferences[prevModel]={...modelPreferences[prevModel],load:structuredClone(loadCurrent),engine:structuredClone(engineCurrent),engine_profile:engineProfileMode};
  }
  queueModelPreferences();
  typeof markModelReloadNeeded==='function'&&markModelReloadNeeded();
  syncLoadSettings();
  if(window.VALWindows?.isOpen('engineOptions'))window.VALWindows.arrange();
}
function setGpuLayersAuto(isAuto){
  const prevModel=document.getElementById('model')?.value;
  if(isAuto){
    // Turning Auto (--fit) on does not kick the user out of Personalizado or a saved profile.
    loadCurrent={...loadCurrent,auto:true};
  }else{
    if(isEngineAutoMode())engineProfileMode='custom';
    const detected=selectedModelLayerInfo().layers;
    const nextLayers=activeEngine==='llama'&&loadCurrent.gpu_layers<0?(detected||999):loadCurrent.gpu_layers;
    loadCurrent={...loadCurrent,auto:false,gpu_layers:nextLayers};
  }
  if(prevModel){
    modelPreferences[prevModel]={...modelPreferences[prevModel],load:structuredClone(loadCurrent),engine:structuredClone(engineCurrent),engine_profile:engineProfileMode};
  }
  queueModelPreferences();
  typeof markModelReloadNeeded==='function'&&markModelReloadNeeded();
  syncLoadSettings();
  if(window.VALWindows?.isOpen('engineOptions'))window.VALWindows.arrange();
}
function selectedModelLayerInfo(){
  const id=document.getElementById('model')?.value||'';
  const catalog=typeof modelCatalog!=='undefined'&&Array.isArray(modelCatalog)?modelCatalog.find(item=>item.id===id):null;
  const memMatch=memoryLast?.memory&&(!memoryLast._model||memoryLast._model===id)?memoryLast.memory:null;
  const rawLayers=memMatch?.block_count||catalog?.block_count||null;
  const layers=Number.isInteger(rawLayers)&&rawLayers>0?rawLayers:null;
  const moe=memMatch?memMatch.moe!==false:Boolean(catalog?.moe);
  return {id,layers,moe};
}
async function loadEngineProfiles(force=false){
  if(!ENGINE_OPTION_KINDS.includes(activeEngine))return;
  if(engineProfilesLoaded&&!force){renderEngineProfileBar();return;}
  try{
    const data=await requestJSON('/api/harness/engine-profiles',{cache:'no-store',signal:AbortSignal.timeout(15000)});
    if(data&&typeof data.profiles==='object'){
      for(const k of ENGINE_OPTION_KINDS)engineProfilesByKind[k]=Array.isArray(data.profiles[k])?data.profiles[k]:[];
      engineProfilesLoaded=true;
    }
  }catch{}
  renderEngineProfileBar();
}
function engineProfileStatus(text){
  const status=document.getElementById('engineProfileStatus');
  if(status)status.textContent=text||'';
}
// Only the values the user changed: an untouched field stays on Auto in the saved profile.
function currentProfileLoad(){
  const load={};
  for(const [key,value] of Object.entries(loadCurrent||{})){
    if(value===null||value===undefined)continue;
    if(key==='auto'){load.auto=value!==false;continue;}
    if(!(key in LOAD_DEFAULTS)||value===LOAD_DEFAULTS[key])continue;
    load[key]=value;
  }
  load.auto=load.auto!==false;
  return load;
}
async function saveNewEngineProfile(){
  if(busy||engineBusy||isEngineAutoMode())return;
  const engine=activeEngine,load=currentProfileLoad(),options=cleanEngineValues(engineCurrent);
  const name=await valConfirm({title:'Guardar perfil',message:'Se guardan solo los ajustes que has cambiado; lo que sigue en Auto no se fija.',confirm:'Guardar',input:{label:'Nombre del perfil',value:'',maxLength:80}});
  if(!name||engine!==activeEngine)return;
  try{
    const res=await requestJSON('/api/harness/engine-profiles',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'save',engine,name,load,engine_options:options})});
    engineProfilesByKind[engine]=res.profiles||[];engineProfilesLoaded=true;
    if(engine!==activeEngine)return;
    engineProfileMode=res.profile.id;
    queueModelPreferences();syncLoadSettings();
    engineProfileStatus(uiText('Perfil guardado.'));
  }catch(error){if(engine===activeEngine)engineProfileStatus(uiText(error.message));}
}
async function openEngineProfileMenu(anchor,prof){
  if(busy||engineBusy||!prof)return;
  const menu=document.createElement('div');menu.className='engine-profile-menu';
  const rename=document.createElement('button');rename.type='button';rename.textContent=uiText('Renombrar…');
  const remove=document.createElement('button');remove.type='button';remove.className='danger';remove.textContent=uiText('Eliminar…');
  menu.append(rename,remove);
  const box=anchor.getBoundingClientRect();
  menu.style.left=Math.max(8,Math.min(window.innerWidth-190,box.left))+'px';
  menu.style.top=(box.bottom+6)+'px';
  document.body.append(menu);
  const close=()=>{menu.remove();document.removeEventListener('pointerdown',outside,true);document.removeEventListener('keydown',escape,true);};
  const outside=event=>{if(!menu.contains(event.target))close();};
  const escape=event=>{if(event.key==='Escape')close();};
  document.addEventListener('pointerdown',outside,true);document.addEventListener('keydown',escape,true);
  rename.onclick=async()=>{
    close();
    const engine=activeEngine;
    const name=await valConfirm({title:'Renombrar perfil',confirm:'Guardar',input:{label:'Nombre del perfil',value:prof.name,maxLength:80}});
    if(!name||name===prof.name||engine!==activeEngine)return;
    try{
      const res=await requestJSON('/api/harness/engine-profiles',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'rename',engine,id:prof.id,name})});
      engineProfilesByKind[engine]=res.profiles||[];
      if(engine!==activeEngine)return;
      renderEngineProfileBar();
      engineProfileStatus(uiText('Perfil renombrado.'));
    }catch(error){if(engine===activeEngine)engineProfileStatus(uiText(error.message));}
  };
  remove.onclick=async()=>{
    close();
    const engine=activeEngine;
    if(!await valConfirm({title:'¿Eliminar este perfil?',message:prof.name,confirm:'Eliminar',danger:true}))return;
    if(engine!==activeEngine)return;
    try{
      const res=await requestJSON('/api/harness/engine-profiles',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'delete',engine,id:prof.id})});
      engineProfilesByKind[engine]=res.profiles||[];
      if(engine!==activeEngine)return;
      engineProfileMode='custom';
      queueModelPreferences();syncLoadSettings();
      engineProfileStatus(uiText('Perfil eliminado.'));
    }catch(error){if(engine===activeEngine)engineProfileStatus(uiText(error.message));}
  };
}
function renderEngineProfileBar(){
  const bar=document.getElementById('engineProfileBar');if(!bar)return;
  const visible=ENGINE_OPTION_KINDS.includes(activeEngine);
  bar.hidden=!visible;if(!visible)return;
  const profiles=activeEngineProfiles();
  if(engineProfileMode!=='auto'&&engineProfileMode!=='custom'&&!profiles.some(p=>p.id===engineProfileMode)){
    engineProfileMode=loadCurrent.auto&&!engineOptionsChanged()?'auto':'custom';
  }
  const prof=currentEngineProfile();
  const isAuto=isEngineAutoMode();
  const mode=isAuto?'auto':'custom';   // a saved profile is an explicit configuration too
  for(const button of bar.querySelectorAll('[data-profile-mode]')){
    button.setAttribute('aria-pressed',String(button.dataset.profileMode===mode));
    button.disabled=busy||engineBusy;
  }
  // The saved profiles are chips: clicking one applies it, and it can be renamed or deleted
  // straight from its own menu instead of selecting it first.
  const chips=bar.querySelector('#engineProfileChips');
  if(chips){
    chips.hidden=!profiles.length;
    chips.replaceChildren(...profiles.map(item=>{
      const chip=document.createElement('button');
      chip.type='button';chip.className='engine-profile-chip';chip.dataset.profile=item.id;
      chip.setAttribute('aria-pressed',String(item.id===engineProfileMode));
      chip.disabled=busy||engineBusy;
      chip.append(document.createTextNode(item.name));
      const menu=document.createElement('span');
      menu.className='engine-profile-chip-more';menu.setAttribute('aria-hidden','true');menu.textContent='⋯';
      chip.append(menu);
      chip.onclick=event=>{
        if(event.target.closest('.engine-profile-chip-more')){openEngineProfileMenu(chip,item);return;}
        applyEngineProfileMode(item.id);
        engineProfileStatus(engineProfileMode===item.id?uiText('Perfil aplicado. Se usará en la próxima carga.'):'');
      };
      return chip;
    }));
  }
  const saveAs=document.getElementById('engineProfileSaveAs');
  // In Automatic nothing is set, so there is no configuration to save yet.
  if(saveAs){saveAs.disabled=busy||engineBusy||isAuto;saveAs.textContent=uiText('Guardar como perfil');}
  const upd=document.getElementById('engineProfileUpdate');
  if(upd){upd.hidden=!prof;upd.disabled=busy||engineBusy||!prof;upd.textContent=uiText('Guardar cambios');}
  const hint=bar.querySelector('#engineProfileHint');
  if(hint)hint.textContent=isAuto
    ?uiText('El motor decide todos los ajustes; no se le pasa nada por tu cuenta.')
    :prof?uiText('Perfil «{}». Lo que cambies se guarda en él con «Guardar cambios».').replace('{}',prof.name)
    :uiText('Cambia solo lo que quieras; todo lo demás sigue en Auto.');
  const title=bar.querySelector('h4');
  if(title)title.textContent=uiText('Perfil de configuración');
}
function modelHasIntegratedMtp(id){return ['llama','rust'].includes(activeEngine)&&!!id&&!!modelDrafts[id]?.integrated;}
function sameModelPath(a,b){if(!a||!b)return false;const norm=value=>String(value).replace(/\//g,'\\').toLowerCase();return norm(a)===norm(b);}
function setupLoadSettings(){
  const makeRow=([key,label,help])=>'<div class="setting-row" data-load-field="'+key+'"><label for="load_'+key+'" title="'+help+'">'+label+' <span class="load-help" aria-hidden="true">?</span></label><input id="load_'+key+'" inputmode="numeric" autocomplete="off" placeholder="Auto" aria-label="'+label+'" title="'+help+'"></div>';
  const group=document.createElement('section');group.id='modelLoadSettings';group.className='sec';
  group.innerHTML=
    '<div id="gpuLayersCard" class="engine-load-card">'
      +'<div class="gpu-layers-head"><h4>Capas en GPU</h4><span id="gpuLayersModelBadge" class="mini gpu-layers-badge"></span></div>'
      +'<div class="load-mode" role="group" aria-label="Modo de capas en GPU"><button type="button" data-load-auto="true">Auto (--fit)</button><button type="button" data-load-auto="false">Por capas</button></div>'
      +'<div id="gpuLayersMemoryLive" class="gpu-layers-mem-live" aria-live="polite" hidden>'
        +'<div class="gpu-mem-pill"><span id="gpuLiveGpuLabel">GPU</span><strong id="gpuLiveGpu">—</strong></div>'
        +'<div class="gpu-mem-pill"><span id="gpuLiveRamLabel">RAM</span><strong id="gpuLiveRam">—</strong></div>'
        +'<div class="gpu-mem-pill"><span id="gpuLiveTotalLabel">GPU + RAM</span><strong id="gpuLiveTotal">—</strong></div>'
      +'</div>'
      +'<p id="gpuLayersMemoryWarn" class="mini gpu-layers-mem-warn" role="status" hidden></p>'
      +'<p id="gpuLayersAutoHint" class="mini gpu-layers-hint"></p>'
      +makeRow(['fit_target','Margen de VRAM (MiB)','Memoria que --fit deja libre en la GPU. Auto usa 256 MiB.'])
      +'<div id="gpuLayersSliderBox" class="gpu-layers-slider-box" hidden>'
        +'<div class="gpu-layers-readout-row" data-load-field="gpu_layers"><label for="load_gpu_layers_range" id="gpuLayersReadout" class="gpu-layers-readout"></label><input id="load_gpu_layers" class="gpu-layers-num" inputmode="numeric" autocomplete="off" placeholder="Auto" aria-label="Capas en GPU" title="Cuántas capas van a la VRAM (-ngl). Escribe un número o Todas; Auto usa el ajuste del motor."></div>'
        +'<input id="load_gpu_layers_range" type="range" min="0" max="99" step="1" value="99" aria-label="Capas en GPU">'
        +'<div id="gpuLayersTicks" class="gpu-layers-ticks" aria-hidden="true"><span>0 · CPU</span><span></span><span>Todas</span></div>'
      +'</div>'
      +'<div id="cpuMoeSliderBox" class="gpu-layers-slider-box gpu-moe-slider-box" data-load-field="cpu_moe" hidden>'
        +'<div class="gpu-layers-readout-row"><label for="load_cpu_moe_range" id="cpuMoeReadout" class="gpu-layers-readout" title="Capas cuyos expertos se quedan en la RAM (--n-cpu-moe). Ideal para modelos MoE en GPU pequeña.">Capas MoE en la CPU <span class="load-help" aria-hidden="true">?</span></label><input id="load_cpu_moe" class="gpu-layers-num" inputmode="numeric" autocomplete="off" placeholder="0" aria-label="Capas con expertos en la CPU" title="Capas cuyos expertos se quedan en la RAM (--n-cpu-moe). Ideal para modelos MoE en GPU pequeña."></div>'
        +'<input id="load_cpu_moe_range" type="range" min="0" max="99" step="1" value="0" aria-label="Capas con expertos en la CPU">'
        +'<div id="cpuMoeTicks" class="gpu-layers-ticks" aria-hidden="true"><span>0 · GPU</span><span></span><span>Todas · CPU</span></div>'
      +'</div>'
    +'</div>'
    +'<div id="loadBatchCard" class="engine-load-card">'
      +'<h4 id="loadBatchTitle">Contexto y lotes</h4>'
      +[['checkpoints','Puntos de control del contexto','Estados reutilizables de contexto. Más checkpoints pueden consumir más memoria.'],
        ['parallel','Slots paralelos','Un slot para un agente personal. Auto usa 1; más slots multiplican el contexto reservado.'],
        ['batch','Tamaño de lote','Tokens máximos procesados juntos. Auto usa el valor del motor.'],
        ['ubatch','Tamaño de microlote','Lote físico: bajarlo puede reducir memoria. El tamaño que acepta el motor lo dice el motor.']].map(makeRow).join('')
      +'<p id="loadSettingsStatus" class="mini" role="status"></p>'
    +'</div>';
  const pane=document.getElementById('model-load-pane');pane.append(group);
  const memory=document.createElement('details');memory.id='modelMemoryEstimate';memory.className='settings-group';memory.open=false;memory.innerHTML='<summary><span>Desglose de memoria</span><span id="memoryHeadline" class="mini"></span></summary><div class="memory-estimate-body"><div class="memory-total memory-total-split"><div class="memory-stat"><span id="memoryGpuLabel">GPU</span><strong id="memoryGpu">—</strong></div><div class="memory-stat"><span id="memoryRamLabel">RAM</span><strong id="memoryRam">—</strong></div><div class="memory-stat"><span id="memoryTotalLabel">GPU + RAM</span><strong id="memoryTotal">—</strong></div></div><div id="memoryBreakdown"></div><p id="memoryShape" class="mini"></p><p id="memoryWarning" role="status"></p><p id="memoryNotes" class="mini memory-notes"></p></div>';
  const contextBlock=document.getElementById('contextBlock'),contextWarn=document.getElementById('contextMemoryWarning');
  if(contextBlock){if(contextWarn)contextWarn.before(memory);else contextBlock.append(memory);}else pane.prepend(memory);
  pane.prepend(group);
  for(const button of group.querySelectorAll('[data-load-auto]'))button.onclick=()=>{setGpuLayersAuto(button.dataset.loadAuto==='true');};
  const gpuRange=document.getElementById('load_gpu_layers_range');
  if(gpuRange){
    const applyRange=(commit)=>{
      const info=selectedModelLayerInfo();
      const maxLayers=info.layers||Number(gpuRange.max)||99;
      const picked=Math.max(0,Math.min(maxLayers,Math.round(Number(gpuRange.value)||0)));
      const stored=(!info.layers&&picked>=maxLayers)?999:picked;
      const id=document.getElementById('model')?.value;
      if(typeof isEngineAutoMode==='function'&&isEngineAutoMode())engineProfileMode='custom';
      loadCurrent={...loadCurrent,auto:false,gpu_layers:stored};
      if(id)modelPreferences[id]={...modelPreferences[id],load:structuredClone(loadCurrent),engine_profile:engineProfileMode};
      const numInput=document.getElementById('load_gpu_layers');
      if(numInput&&document.activeElement!==numInput)numInput.value=stored>=999?uiText('Todas'):String(stored);
      paintGpuLayersReadout(stored,info.layers,engineSnapshot?.llama?.variant==='cpu');
      if(commit){queueModelPreferences();typeof markModelReloadNeeded==='function'&&markModelReloadNeeded();syncLoadSettings();}
      else requestMemoryEstimate(false,75);
    };
    gpuRange.oninput=()=>applyRange(false);
    gpuRange.onchange=()=>applyRange(true);
  }
  const moeRange=document.getElementById('load_cpu_moe_range');
  if(moeRange){
    const applyMoeRange=(commit)=>{
      const info=selectedModelLayerInfo();
      const maxLayers=info.layers||Number(moeRange.max)||99;
      const picked=Math.max(0,Math.min(maxLayers,Math.round(Number(moeRange.value)||0)));
      const id=document.getElementById('model')?.value;
      if(isEngineAutoMode())engineProfileMode='custom';
      loadCurrent={...loadCurrent,auto:false,cpu_moe:picked};
      if(id)modelPreferences[id]={...modelPreferences[id],load:structuredClone(loadCurrent),engine_profile:engineProfileMode};
      const numInput=document.getElementById('load_cpu_moe');
      if(numInput&&document.activeElement!==numInput)numInput.value=picked?String(picked):uiText('Auto');
      paintCpuMoeReadout(picked,info.layers);
      if(commit){queueModelPreferences();typeof markModelReloadNeeded==='function'&&markModelReloadNeeded();syncLoadSettings();}
      else requestMemoryEstimate(false,75);
    };
    moeRange.oninput=()=>applyMoeRange(false);
    moeRange.onchange=()=>applyMoeRange(true);
  }
  for(const key of ['parallel','batch','ubatch','checkpoints','gpu_layers','cpu_moe','fit_target']){
    const input=document.getElementById('load_'+key);
    input.onchange=()=>{const text=input.value.trim().toLowerCase(),automatic=text===''||text==='auto'||text===uiText('Auto').toLowerCase();
      const all=key==='gpu_layers'&&['todas','all',uiText('Todas').toLowerCase()].includes(text);
      const value=all?999:automatic?((key==='checkpoints'||key==='gpu_layers')?-1:0):Number(text);const valid=Number.isSafeInteger(value);
      input.setAttribute('aria-invalid',String(!valid));if(!valid){document.getElementById('loadSettingsStatus').textContent=uiText('Escribe Auto o un número válido.');return;}
      // Editing a load field is leaving full Auto; otherwise the next load would reset it.
      if(typeof isEngineAutoMode==='function'&&isEngineAutoMode())engineProfileMode='custom';
      loadCurrent={...loadCurrent,[key]:value};queueModelPreferences();typeof markModelReloadNeeded==='function'&&markModelReloadNeeded();syncLoadSettings();};
    input.onblur=()=>{if(input.getAttribute('aria-invalid')!=='true')syncLoadSettings(false);};
  }
  const draft=document.createElement('div');draft.id='modelDraftSettings';draft.className='draft-speculative';
  draft.innerHTML='<h5>Modelo borrador (especulativo)</h5><label class="chk"><input id="llamaDraftEnabled" type="checkbox"> Usar modelo borrador</label>'+
    '<div class="draft-path"><input id="llamaDraftPath" type="text" readonly placeholder="Ningún GGUF borrador" aria-label="Archivo del borrador"><button id="llamaDraftBrowse" type="button">Elegir…</button><button id="llamaDraftClear" type="button" hidden>Quitar</button></div>'+
    '<div class="setting-row"><label for="llamaDraftType">Tipo de borrador</label><input id="llamaDraftType" type="text" list="llamaDraftTypes" spellcheck="false" autocomplete="off"><datalist id="llamaDraftTypes"><option value="auto"></option><option value="draft-simple"></option><option value="draft-eagle3"></option><option value="draft-mtp"></option><option value="draft-dflash"></option><option value="draft-dflash2"></option><option value="draft-dspark"></option><option value="draft-lilicorr"></option></datalist></div>'+
    '<div class="setting-row"><label for="llamaDraftMax">Tokens propuestos (máx.)</label><input id="llamaDraftMax" type="number" inputmode="numeric"></div>'+
    '<div class="setting-row"><label for="llamaDraftMin">Tokens propuestos (mín.)</label><input id="llamaDraftMin" type="number" inputmode="numeric"></div>'+
    '<p id="llamaDraftStatus" class="mini" role="status"></p>';
  document.getElementById('loadSettingsStatus').before(draft);
  // The types this build of llama.cpp lists for --spec-type, so a new one (ngram-simple, …) shows without a
  // V-Agent update.  The field is free text: anything else typed goes to the engine as it is.
  requestJSON('/api/harness/engine-options',{cache:'no-store',signal:AbortSignal.timeout(30000)}).then(cat=>{if(cat?.draft_types)fillDraftTypes(cat.draft_types);}).catch(()=>{});
  const saveDraftPreference=()=>{
    const id=document.getElementById('model')?.value;
    if(id)modelPreferences[id]={...modelPreferences[id],draft:structuredClone(draftCurrent)};
    queueModelPreferences();typeof markModelReloadNeeded==='function'&&markModelReloadNeeded();syncLoadSettings();requestMemoryEstimate(true);
  };
  const draftChanged=()=>{
    const type=String(document.getElementById('llamaDraftType').value||'').trim().toLowerCase()||'auto';
    draftCurrent={...draftCurrent,enabled:document.getElementById('llamaDraftEnabled').checked,type,max:Number(document.getElementById('llamaDraftMax').value)||0,min:Number(document.getElementById('llamaDraftMin').value)||0};
    saveDraftPreference();
  };
  document.getElementById('llamaDraftEnabled').onchange=()=>{
    const checked=document.getElementById('llamaDraftEnabled').checked;
    const id=document.getElementById('model')?.value;
    draftCurrent.enabled=checked;
    if(checked&&!draftCurrent.path){
      if(modelHasIntegratedMtp(id)){
        draftCurrent.type='draft-mtp';
        document.getElementById('llamaDraftType').value='draft-mtp';
        saveDraftPreference();
        return;
      }
      document.getElementById('llamaDraftBrowse').click();
      return;
    }
    draftChanged();
  };
  document.getElementById('llamaDraftType').onchange=draftChanged;
  // No clamp of its own: whatever is typed goes to the engine, which answers with its own error when it does not take it.
  document.getElementById('llamaDraftMax').onchange=draftChanged;
  document.getElementById('llamaDraftMin').onchange=draftChanged;
  document.getElementById('llamaDraftClear').onclick=()=>{
    if(refuseWhileBusy())return;
    const id=document.getElementById('model')?.value;
    if(modelHasIntegratedMtp(id)){
      draftCurrent={...draftCurrent,path:'',type:'draft-mtp',enabled:true};
    }else{
      draftCurrent={...draftCurrent,path:'',enabled:false};
    }
    document.getElementById('llamaDraftEnabled').checked=draftCurrent.enabled;
    document.getElementById('llamaDraftType').value=draftCurrent.type;
    saveDraftPreference();
  };
  document.getElementById('llamaDraftBrowse').onclick=async()=>{
    if(refuseWhileBusy())return;
    try{
      const picked=await requestJSON('/api/models/pick',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind:activeEngine==='rust'?'strata-draft':'draft'}),signal:AbortSignal.timeout(310000)});
      const id=document.getElementById('model')?.value;
      const mainPath=modelCatalog.find(item=>item.id===id)?.path;
      if(picked.path){
        if(sameModelPath(picked.path,mainPath)){
          draftCurrent={...draftCurrent,path:'',type:'draft-mtp',enabled:true};
        }else{
          draftCurrent={...draftCurrent,path:picked.path,type:'auto',enabled:true};
        }
        document.getElementById('llamaDraftEnabled').checked=true;
        document.getElementById('llamaDraftType').value=draftCurrent.type;
        saveDraftPreference();
      }else if(!draftCurrent.path&&draftCurrent.type!=='draft-mtp'){
        draftCurrent.enabled=false;
        document.getElementById('llamaDraftEnabled').checked=false;
        syncLoadSettings(false);
      }
    }catch(error){document.getElementById('llamaDraftStatus').textContent=error.message;}
  };
  document.getElementById('composerControls').addEventListener('fw:open',()=>requestMemoryEstimate(true));
  document.getElementById('composerControls').addEventListener('fw:close',()=>{if(!window.VALWindows?.isOpen('engineOptions')){clearTimeout(memoryTimer);memoryController?.abort();memoryController=null;memoryKey='';}});
  syncLoadSettings();
  if(typeof attachLoadSettingsToPanel==='function')attachLoadSettingsToPanel();
  setupEngineOptions();
  if(typeof arrangeLoadPane==='function')arrangeLoadPane();
}
function syncLoadSettings(estimate=true){
  const group=document.getElementById('modelLoadSettings');if(!group)return;
  const currentModel=document.getElementById('model').value;
  if(currentModel){
    loadCurrent={...LOAD_DEFAULTS,...modelPreferences[currentModel]?.load};
    const savedProfile=modelPreferences[currentModel]?.engine_profile;
    const savedEngine=modelPreferences[currentModel]?.engine||{};
    if(savedProfile==='auto'||savedProfile==='custom'||activeEngineProfiles().some(p=>p.id===savedProfile)){
      engineProfileMode=savedProfile;
    }else if(currentModel!==engineProfileModel){
      const hasEngineCustom=Object.values(savedEngine).some(v=>v!==null&&v!==undefined);
      const hasLoadCustom=['llama','strata'].includes(activeEngine)&&(!loadCurrent.auto||loadCurrent.fit_target>0||loadCurrent.checkpoints>=0||(loadCurrent.parallel>0&&loadCurrent.parallel!==1)||loadCurrent.batch>0||loadCurrent.ubatch>0);
      engineProfileMode=(hasEngineCustom||hasLoadCustom)?'custom':'auto';
    }
    engineProfileModel=currentModel;
  }
  if(isEngineAutoMode()){loadCurrent={...LOAD_DEFAULTS,auto:true};}
  const savedDraft=modelPreferences[currentModel]?.draft;
  const hasIntegratedMtp=modelHasIntegratedMtp(currentModel);
  const detectedMtp=activeEngine==='llama'?(modelDrafts[currentModel]?.detected_path||''):'';
  if(savedDraft&&typeof savedDraft.enabled==='boolean'){
    draftCurrent={...DRAFT_DEFAULTS,...savedDraft};
  }else if(hasIntegratedMtp){
    draftCurrent={...DRAFT_DEFAULTS,enabled:true,path:'',type:'draft-mtp'};
  }else if(detectedMtp){
    draftCurrent={...DRAFT_DEFAULTS,enabled:true,path:detectedMtp,type:'draft-mtp'};
  }else{
    draftCurrent={...DRAFT_DEFAULTS};
  }
  const isRust=activeEngine==='rust';
  // The load settings (in the engine window) are for the engines that have them.
  group.hidden=!['llama','strata'].includes(activeEngine);
  const loadMode=group.querySelector('.load-mode');if(loadMode)loadMode.hidden=isRust;
  document.getElementById('modelMemoryEstimate').hidden=activeEngine==='api';
  const draftBox=document.getElementById('modelDraftSettings');
  if(draftBox){
    // Strata Rust drafts with its MTP head, an MTP head file (--mtp-model) or a DFlash / DFlash2 / DSpark draft file
    // (--draft-model); it reads the kind from the file itself, so only llama.cpp shows the kind and the minimum.
    draftBox.hidden=activeEngine!=='llama'&&!isRust;
    const enabled=document.getElementById('llamaDraftEnabled'),path=document.getElementById('llamaDraftPath'),clearBtn=document.getElementById('llamaDraftClear'),type=document.getElementById('llamaDraftType'),max=document.getElementById('llamaDraftMax'),min=document.getElementById('llamaDraftMin');
    const pathRow=draftBox.querySelector('.draft-path'),typeRow=type.closest('.setting-row'),minRow=min.closest('.setting-row');
    // Off, only the switch and its one-line status show: the file, the kind and the token counts appear when it is
    // turned on (they were greyed out but always there, a wall of settings for someone who does not use a draft).
    const off=!draftCurrent.enabled,maxRow=max.closest('.setting-row');
    if(pathRow)pathRow.hidden=off;if(typeRow)typeRow.hidden=isRust||off;if(minRow)minRow.hidden=isRust||off;if(maxRow)maxRow.hidden=off;
    enabled.checked=!!draftCurrent.enabled;
    path.value=draftCurrent.path||'';
    path.placeholder=hasIntegratedMtp&&!draftCurrent.path?uiText('MTP integrado en el modelo'):uiText('Ningún GGUF borrador');
    if(clearBtn){clearBtn.hidden=!draftCurrent.path;clearBtn.disabled=busy||engineBusy;}
    type.value=draftCurrent.type||'auto';max.value=draftCurrent.max??3;min.value=draftCurrent.min??0;
    enabled.disabled=busy||engineBusy;
    for(const input of [path,type,max,min])input.disabled=busy||engineBusy||!draftCurrent.enabled;
    const label=isRust?uiText('Automático'):(draftCurrent.type||'auto');
    const status=document.getElementById('llamaDraftStatus');
    const builtInMtp=draftCurrent.enabled&&!draftCurrent.path&&draftCurrent.type==='draft-mtp';
    status.textContent=!draftCurrent.enabled?uiText('Sin borrador: el modelo principal responde solo.')
      :builtInMtp?(uiText('MTP integrado')+' · '+draftCurrent.max+' '+uiText('tokens')+' · '+uiText('sin memoria adicional.'))
      :!draftCurrent.path?uiText('Elige un GGUF borrador compatible.')
      :(draftCurrent.path.split(/[\\/]/).pop()+' · '+uiText(label)+' · '+draftCurrent.max+' '+uiText('tokens')+' · '+uiText('suma memoria y debe ser compatible con el modelo principal.'));
  }
  if(typeof syncLoadPaneTexts==='function')syncLoadPaneTexts();
  const isLlama=activeEngine==='llama',isCpuBuild=isLlama&&engineSnapshot?.llama?.variant==='cpu';
  const layerInfo=selectedModelLayerInfo(),layers=layerInfo.layers,moe=layerInfo.moe;
  const gpuCard=document.getElementById('gpuLayersCard');
  if(gpuCard){
    gpuCard.hidden=!isLlama;
    const badge=document.getElementById('gpuLayersModelBadge');
    if(badge){
      badge.textContent=layers?(layers+' '+uiText('capas detectadas')):(currentModel?uiText('Capas no detectadas'):uiText('Elige un modelo'));
    }
    const autoHint=document.getElementById('gpuLayersAutoHint');
    if(autoHint){
      autoHint.hidden=!loadCurrent.auto&&!isCpuBuild;
      autoHint.textContent=isCpuBuild
        ?uiText('Compilación CPU: todas las capas se ejecutan en la CPU (0 en GPU).')
        :uiText('llama.cpp ajusta capas y contexto a tu VRAM (--fit).');
    }
    const sliderBox=document.getElementById('gpuLayersSliderBox');
    if(sliderBox){
      sliderBox.hidden=loadCurrent.auto;
      const range=document.getElementById('load_gpu_layers_range');
      const maxLayers=layers||99;
      if(range){
        range.max=String(maxLayers);
        const eff=isCpuBuild?0:(loadCurrent.gpu_layers<0||loadCurrent.gpu_layers>=999)?maxLayers:Math.max(0,Math.min(maxLayers,loadCurrent.gpu_layers));
        range.value=String(eff);
        range.disabled=isEngineAutoMode()||loadCurrent.auto||isCpuBuild||busy||engineBusy;
      }
      const ticks=document.getElementById('gpuLayersTicks');
      if(ticks&&ticks.children.length>=3){
        ticks.children[0].textContent='0 · CPU';
        ticks.children[1].textContent=layers?String(Math.round(layers/2)):'';
        ticks.children[2].textContent=layers?(layers+' · '+uiText('Todas')):uiText('Todas');
      }
      paintGpuLayersReadout(isCpuBuild?0:loadCurrent.gpu_layers,layers,isCpuBuild);
    }
    const moeRangeEl=document.getElementById('load_cpu_moe_range');
    if(moeRangeEl){
      const maxLayers=layers||99;
      moeRangeEl.max=String(maxLayers);
      const effMoe=Math.max(0,Math.min(maxLayers,Number(loadCurrent.cpu_moe)||0));
      moeRangeEl.value=String(effMoe);
      moeRangeEl.disabled=isEngineAutoMode()||loadCurrent.auto||isCpuBuild||busy||engineBusy;
      const moeTicks=document.getElementById('cpuMoeTicks');
      if(moeTicks&&moeTicks.children.length>=3){
        moeTicks.children[0].textContent='0 · GPU';
        moeTicks.children[1].textContent=layers?String(Math.round(layers/2)):'';
        moeTicks.children[2].textContent=layers?(layers+' · CPU'):uiText('Todas');
      }
      paintCpuMoeReadout(effMoe,layers);
    }
  }
  const batchTitle=document.getElementById('loadBatchTitle');
  if(batchTitle)batchTitle.textContent=uiText(activeEngine==='strata'?'Carga del motor':'Contexto y lotes');
  for(const key of ['parallel','batch','ubatch','checkpoints']){
    const input=document.getElementById('load_'+key);
    const hideInAuto=isLlama&&isEngineAutoMode()&&key!=='checkpoints';
    input.closest('.setting-row').hidden=isRust||hideInAuto||(activeEngine==='strata'&&key!=='checkpoints');
    if(document.activeElement!==input){
      if(isEngineAutoMode()&&key!=='checkpoints')input.value=uiText('Auto');
      else if(key==='checkpoints')input.value=loadCurrent.checkpoints<0?(isEngineAutoMode()?shownCheckpoints(loadCurrent):uiText('Auto')):loadCurrent.checkpoints;
      else input.value=loadCurrent[key]===0?uiText('Auto'):loadCurrent[key];
    }
    input.disabled=isEngineAutoMode()||busy||engineBusy||(key==='checkpoints'&&isLlama&&loadCapabilities?.checkpoints===false);
  }
  // llama.cpp: the VRAM margin belongs to automatic (--fit); layers and MoE experts to Por capas.
  for(const key of LOAD_LLAMA_FIELDS){
    const input=document.getElementById('load_'+key),row=input.closest('[data-load-field]');
    if(key!=='gpu_layers'){
      row.hidden=!isLlama||(key==='fit_target'?!loadCurrent.auto||isCpuBuild||loadCapabilities?.fit===false:loadCurrent.auto)||(key==='cpu_moe'&&(!moe||isCpuBuild||loadCapabilities?.cpu_moe===false));
    }
    const value=loadCurrent[key];
    if(document.activeElement!==input){
      if(key==='gpu_layers')input.value=isCpuBuild?'0':(value<0?uiText('Auto'):value>=999?uiText('Todas'):value);
      else input.value=value?value:uiText('Auto');
    }
    input.placeholder=key==='gpu_layers'&&layers?String(layers):key==='cpu_moe'&&layers?uiText('Auto')+' · 0–'+layers:uiText('Auto');
    const lockedByLayerMode=key==='fit_target'?!loadCurrent.auto:loadCurrent.auto;
    input.disabled=isEngineAutoMode()||lockedByLayerMode||(key==='gpu_layers'&&isCpuBuild)||busy||engineBusy;
  }
  for(const button of group.querySelectorAll('[data-load-auto]')){
    button.setAttribute('aria-pressed',String(button.dataset.loadAuto==='true'?loadCurrent.auto:!loadCurrent.auto));
    button.disabled=busy||engineBusy;
  }
  window.VALSegmented?.scan?.();
  const status=document.getElementById('loadSettingsStatus');
  status.hidden=isRust;
  if(isLlama)status.textContent=loadCurrent.auto?'':uiText('Modo por capas (sin --fit). Se aplicará en la próxima carga.');
  else if(activeEngine==='strata')status.textContent=loadCurrent.auto?uiText('Automático: valores predeterminados del motor')+' ('+shownCheckpoints(loadCurrent)+' '+uiText('checkpoints')+').':uiText('Se aplicará en la próxima carga manual.');
  // A hybrid (SSM + attention) model with 0 or 1 checkpoint reads the whole conversation again every turn.
  if(['llama','strata'].includes(activeEngine)&&(memoryLast?.memory?.recurrent||0)>0&&shownCheckpoints(loadCurrent)<=1)
    status.textContent=(status.textContent?status.textContent+' ':'')+uiText('Este modelo es híbrido: con 1 checkpoint o menos vuelve a leer toda la conversación en cada turno. Usa 4 o más.');
  status.hidden=isRust||!status.textContent;
  syncEngineOptions();
  if(estimate)requestMemoryEstimate();
}
function paintGpuLayersReadout(value,layers,isCpuBuild){
  const el=document.getElementById('gpuLayersReadout');if(!el)return;
  if(isCpuBuild){el.textContent=layers?('0 / '+layers+' · '+uiText('Solo CPU')):('0 · '+uiText('Solo CPU'));return;}
  if(value<0){el.textContent=layers?(uiText('Auto')+' ('+layers+' '+uiText('capas')+')'):uiText('Auto');return;}
  if(value===0){el.textContent=layers?('0 / '+layers+' · '+uiText('Solo CPU')):('0 · '+uiText('Solo CPU'));return;}
  if(layers){
    if(value>=layers||value>=999)el.textContent=layers+' / '+layers+' · '+uiText('Todas en GPU');
    else el.textContent=value+' / '+layers+' '+uiText('capas en GPU');
  }else{
    el.textContent=value>=999?uiText('Todas en GPU'):(value+' '+uiText('capas en GPU'));
  }
}
function paintCpuMoeReadout(value,layers){
  const el=document.getElementById('cpuMoeReadout');if(!el)return;
  const n=Math.max(0,Number(value)||0);
  const label=layers
    ?(n===0?(uiText('Capas MoE en la CPU')+' · 0 / '+layers):(n>=layers?(uiText('Capas MoE en la CPU')+' · '+layers+' / '+layers):(uiText('Capas MoE en la CPU')+' · '+n+' / '+layers)))
    :(uiText('Capas MoE en la CPU')+(n?(' · '+n):''));
  el.textContent=label+' ';
  const q=document.createElement('span');q.className='load-help';q.setAttribute('aria-hidden','true');q.textContent='?';
  el.append(q);
}
function paintLiveEngineMemory(m,exceedsGpu,exceedsTotal,warnText){
  const strip=document.getElementById('gpuLayersMemoryLive');
  const warn=document.getElementById('gpuLayersMemoryWarn');
  if(!strip)return;
  if(!m||activeEngine!=='llama'){strip.hidden=true;if(warn){warn.hidden=true;warn.textContent='';}return;}
  const gpuVal=typeof m.gpu_bytes==='number'?m.gpu_bytes:m.gpu_full_offload;
  const ramVal=typeof m.ram_bytes==='number'?m.ram_bytes:(typeof m.total==='number'&&typeof gpuVal==='number'?Math.max(0,m.total-gpuVal):null);
  const h=m.hardware||{};
  const exceedsRam=typeof h.ram_available==='number'&&typeof ramVal==='number'&&ramVal>h.ram_available;
  strip.hidden=false;
  const gEl=document.getElementById('gpuLiveGpu'),rEl=document.getElementById('gpuLiveRam'),tEl=document.getElementById('gpuLiveTotal');
  if(gEl){gEl.textContent=memoryGiB(gpuVal);gEl.dataset.exceeds=String(Boolean(exceedsGpu));}
  if(rEl){rEl.textContent=memoryGiB(ramVal);rEl.dataset.exceeds=String(Boolean(exceedsRam));}
  if(tEl){tEl.textContent=memoryGiB(m.total);tEl.dataset.exceeds=String(Boolean(exceedsTotal));}
  if(warn){warn.textContent=warnText||'';warn.hidden=!warnText;}
}
// A memory warning goes under the context control, where it is seen; the copy inside the folded
// "Desglose de memoria" is used only when that control is missing.
function showMemoryWarning(text){
  const warning=document.getElementById('memoryWarning'),block=document.getElementById('contextBlock');
  let shown=document.getElementById('contextMemoryWarning');
  if(!shown&&block){shown=document.createElement('p');shown.id='contextMemoryWarning';shown.className='context-memory-warning';shown.setAttribute('role','status');block.append(shown);}
  if(shown){shown.textContent=text;shown.hidden=!text;}
  if(warning){warning.textContent=shown?'':text;warning.hidden=!!shown||!text;}
}
function memoryGiB(value){if(typeof value!=='number')return uiText('No disponible');if(value===0)return '0 GB';return '≈ '+(value/2**30).toLocaleString(window.VALI18n?.locale||undefined,{maximumFractionDigits:2})+' GB';}
function paintMemory(data,resync=true){
  memoryLast=data;if(data.capabilities!==undefined)loadCapabilities=data.capabilities;
  if(!data.memory){
    document.getElementById('memoryHeadline').textContent=uiText('No disponible');
    for(const id of ['memoryGpu','memoryRam','memoryTotal']){const el=document.getElementById(id);if(el)el.textContent='—';}
    document.getElementById('memoryGpu').dataset.exceeds='false';
    if(document.getElementById('memoryRam'))document.getElementById('memoryRam').dataset.exceeds='false';
    if(document.getElementById('memoryTotal'))document.getElementById('memoryTotal').dataset.exceeds='false';
    document.getElementById('memoryGpuLabel').textContent='GPU';
    document.getElementById('memoryBreakdown').replaceChildren();
    for(const id of ['memoryShape','memoryNotes','contextMemory','contextMemoryWarning']){
      const element=document.getElementById(id);if(element)element.textContent='';
    }
    paintLiveEngineMemory(null,false,false,'');
    showMemoryWarning(uiText(data.reason||''));
    return;
  }
  if(resync)syncLoadSettings(false);const m=data.memory,h=m.hardware||{};
  const gpuVal=typeof m.gpu_bytes==='number'?m.gpu_bytes:m.gpu_full_offload;
  const ramVal=typeof m.ram_bytes==='number'?m.ram_bytes:(typeof m.total==='number'&&typeof gpuVal==='number'?Math.max(0,m.total-gpuVal):null);
  const hasSplit=activeEngine==='llama'&&typeof ramVal==='number'&&ramVal>=64*2**20;
  document.getElementById('memoryHeadline').textContent=hasSplit?(uiText('GPU')+' '+memoryGiB(gpuVal)+' · '+uiText('RAM')+' '+memoryGiB(ramVal)):memoryGiB(m.total);
  {
    const cm=document.getElementById('contextMemory');
    if(cm)cm.textContent=hasSplit?(uiText('GPU')+' '+memoryGiB(gpuVal)+' · '+uiText('RAM')+' '+memoryGiB(ramVal)):(uiText('Memoria')+' '+memoryGiB(m.total));
  }
  document.getElementById('memoryTotal').textContent=memoryGiB(m.total);
  document.getElementById('memoryGpuLabel').textContent=uiText(['strata','rust'].includes(activeEngine)?'GPU (base)':'GPU (VRAM)');
  document.getElementById('memoryGpu').textContent=memoryGiB(gpuVal);
  const ramEl=document.getElementById('memoryRam');if(ramEl)ramEl.textContent=memoryGiB(ramVal);
  const breakdown=document.getElementById('memoryBreakdown');breakdown.replaceChildren();for(const [label,key] of [['Pesos','weights'],['Caché KV','kv'],['Estados y checkpoints','recurrent'],['Buffers','buffers']]){const row=document.createElement('div'),title=document.createElement('span'),value=document.createElement('span');row.className='memory-detail';title.textContent=uiText(label);value.textContent=memoryGiB(m[key]);row.append(title,value);breakdown.append(row);}
  document.getElementById('memoryShape').textContent=m.kv_type+' · '+m.context_per_slot.toLocaleString(window.VALI18n?.locale||undefined)+' tokens/slot · '+m.slots+' slots';
  const gpu=document.getElementById('memoryGpu'),totalEl=document.getElementById('memoryTotal');
  const isLlama=activeEngine==='llama';const freeGpu=typeof h.gpu_effective_available==='number'?h.gpu_effective_available:h.gpu_available;
  const exceedsGpu=isLlama&&typeof freeGpu==='number'&&typeof gpuVal==='number'&&gpuVal>freeGpu;
  const exceedsRam=typeof h.ram_available==='number'&&typeof ramVal==='number'&&ramVal>h.ram_available;
  const exceedsTotal=typeof h.ram_available==='number'&&typeof m.total==='number'&&m.total>h.ram_available+(freeGpu||0);
  gpu.dataset.exceeds=String(exceedsGpu);
  if(ramEl)ramEl.dataset.exceeds=String(exceedsRam);
  if(totalEl)totalEl.dataset.exceeds=String(exceedsTotal);
  const warnText=exceedsTotal
    ?uiText('Supera la memoria combinada de GPU y RAM. Reduce el contexto o cambia la caché KV.')
    :exceedsGpu
      ?uiText(loadCurrent.auto?'Todo en la GPU no cabe en la VRAM libre. Automático puede dejar capas en CPU; la generación será más lenta.':'Supera la VRAM libre de tu GPU. Baja las capas en GPU o pasa expertos MoE a la CPU.')
      :'';
  showMemoryWarning(warnText);
  paintLiveEngineMemory(m,exceedsGpu,exceedsTotal,warnText);
  document.getElementById('memoryNotes').textContent=uiText('Estimación, no reserva de memoria.')+' '+m.notes.map(note=>uiText(note)).join(' ');
}
window.refreshLoadSettingsTranslations=()=>{syncLoadSettings(false);if(memoryLast&&document.getElementById('modelMemoryEstimate'))paintMemory(memoryLast,false);};
function requestMemoryEstimate(force=false,delayMs=220){
  if(!document.getElementById('modelMemoryEstimate'))return;
  const model=document.getElementById('model')?.value;
  if(!model||activeEngine==='api'){
    clearTimeout(memoryTimer);memoryTimer=0;memoryController?.abort();memoryController=null;memoryKey='';
    return;
  }
  if(!window.VALWindows?.isOpen('model')&&!window.VALWindows?.isOpen('engineOptions'))return;
  const draftPayload=(!draftCurrent.enabled||!!draftCurrent.path||draftCurrent.type==='draft-mtp')?{...draftCurrent}:{...DRAFT_DEFAULTS};
  const payload={model,context:Number(document.getElementById('ctxInput').value),kv:document.getElementById('kvCache').value,load:{...loadCurrent},draft:draftPayload};
  const key=JSON.stringify([activeEngine,engineSnapshot?.llama,payload]);if(!force&&key===memoryKey)return;
  clearTimeout(memoryTimer);memoryTimer=0;memoryController?.abort();
  const controller=new AbortController();memoryController=controller;memoryKey=key;
  const engine=activeEngine;
  memoryTimer=setTimeout(async()=>{
    memoryTimer=0;
    const sameModel=Boolean(typeof memoryLast!=='undefined'&&memoryLast&&memoryLast._model===model);
    const hasPainted=sameModel&&Boolean(document.getElementById('memoryGpu')?.textContent&&document.getElementById('memoryGpu').textContent!=='—');
    if(!hasPainted){
      for(const id of ['memoryGpu','memoryRam','memoryTotal']){const el=document.getElementById(id);if(el)el.textContent='—';}
      document.getElementById('memoryBreakdown').replaceChildren();document.getElementById('memoryShape').textContent='';showMemoryWarning('');document.getElementById('memoryHeadline').textContent=uiText('Calculando…');
    }
    try{
      const result=await requestJSON('/api/harness/memory-estimate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),signal:controller.signal});
      if(memoryController!==controller||activeEngine!==engine||document.getElementById('model')?.value!==model)return;
      result._model=model;
      paintMemory(result);
    }catch(error){
      if(error.name==='AbortError'||memoryController!==controller)return;
      memoryKey='';memoryController=null;paintMemory({memory:null,reason:error.message},false);
    }
  },delayMs);
}

/* Engine options: everything else llama.cpp, Strata, Strata Rust and Project Maya accept (Flash Attention,
   threads, RoPE, LoRA, expert placement…). Opens in its own floating window beside the Model window. */
const ENGINE_OPTION_KINDS=['llama','strata','rust','maya'];
const ENGINE_CHOICE_LABELS={auto:'Automático',on:'Activado',off:'Desactivado',none:'Ninguno',layer:'Por capas',row:'Por filas',
  tensor:'Por tensores',linear:'Lineal',yarn:'YaRN',distribute:'Distribuir',isolate:'Aislar',numactl:'numactl',dio:'DirectIO',
  cuda:'CUDA',vulkan:'Vulkan'};
const ENGINE_OPTION_NAMES={llama:'llama.cpp',strata:'Strata',rust:'Strata Rust',maya:'Project Maya'};
let engineOptionsCatalog=null,engineCurrent={};
function engineOptionsChanged(){return Object.values(engineCurrent).filter(value=>value!==null&&value!==undefined).length;}
// The types this build of llama.cpp lists for --spec-type, as suggestions for the free-text field.
function fillDraftTypes(types){
  const list=document.getElementById('llamaDraftTypes');
  if(!list||!Array.isArray(types)||!types.length)return;
  const values=[...new Set(['auto',...types.map(type=>String(type).trim().toLowerCase()).filter(Boolean)])];
  list.replaceChildren(...values.map(value=>{const option=document.createElement('option');option.value=value;return option;}));
}
function setupEngineOptions(){
  const win=document.getElementById('engineOptionsWindow');if(!win)return;
  const host=document.getElementById('engineOptions')||win.querySelector('.fw-body');
  if(host&&!document.getElementById('engineProfileBar')){
    const bar=document.createElement('section');bar.id='engineProfileBar';bar.className='sec engine-profile-bar';
    bar.innerHTML=
      '<h4>Perfil de configuración</h4>'
      +'<div class="engine-profile-mode" role="group" aria-label="Modo del perfil"><button type="button" data-profile-mode="auto">Automático</button><button type="button" data-profile-mode="custom">Personalizado</button></div>'
      +'<p id="engineProfileHint" class="mini engine-profile-hint"></p>'
      +'<div id="engineProfileChips" class="engine-profile-chips" role="group" aria-label="Perfiles guardados"></div>'
      +'<div class="engine-profile-actions"><button type="button" id="engineProfileSaveAs">Guardar como perfil</button><button type="button" id="engineProfileUpdate" hidden>Guardar cambios</button></div>'
      +'<p id="engineProfileStatus" class="mini" role="status"></p>';
    host.prepend(bar);
    window.VALSegmented?.scan();
    const status=bar.querySelector('#engineProfileStatus');
    for(const button of bar.querySelectorAll('[data-profile-mode]')){
      button.onclick=()=>{
        if(button.dataset.profileMode==='auto')applyEngineProfileMode('auto');
        else applyEngineProfileMode('custom');
        engineProfileStatus(button.dataset.profileMode==='auto'
          ?uiText('Modo Automático: el motor decide; nada se le pasa por tu cuenta.')
          :uiText('Modo Personalizado: cambia solo lo que quieras; el resto sigue en Auto.'));
      };
    }
    bar.querySelector('#engineProfileSaveAs').onclick=()=>saveNewEngineProfile();
    bar.querySelector('#engineProfileUpdate').onclick=async()=>{
      const prof=currentEngineProfile();if(!prof||busy||engineBusy)return;
      const engine=activeEngine;
      try{
        const res=await requestJSON('/api/harness/engine-profiles',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'save',engine,id:prof.id,name:prof.name,load:currentProfileLoad(),engine_options:cleanEngineValues(engineCurrent)})});
        engineProfilesByKind[engine]=res.profiles||[];
        if(engine!==activeEngine)return;
        engineProfileMode=prof.id;
        queueModelPreferences();
        renderEngineProfileBar();
        status.textContent=uiText('Perfil actualizado.');
      }catch(error){if(engine===activeEngine)status.textContent=uiText(error.message);}
    };
  }
  window.VALWindows?.register('engineOptions',win);
  win.addEventListener('fw:open',()=>{loadEngineProfiles();loadEngineOptions();syncLoadSettings(true);syncEngineOptionsButton();});
  win.addEventListener('fw:close',()=>{syncEngineOptionsButton();if(!window.VALWindows?.isOpen('model')){clearTimeout(memoryTimer);memoryController?.abort();memoryController=null;memoryKey='';}});
  document.getElementById('composerControls')?.addEventListener('fw:open',()=>{engineOptionsCatalog=null;loadEngineProfiles();syncEngineOptions();});
  window.VALI18n?.onChange?.(()=>{renderEngineProfileBar();renderEngineOptions();});
  loadEngineProfiles();
  syncEngineOptions();
}
function syncEngineOptionsButton(){
  const open=!!window.VALWindows?.isOpen('engineOptions');
  // The engine card's button opens this window: it shows whether the window is open.
  document.getElementById('mayaQuickAdvanced')?.setAttribute('aria-expanded',String(open));
  const count=engineOptionsChanged();
  for(const badge of document.querySelectorAll('#composerControls .engine-advanced-badge')){badge.hidden=!count;badge.textContent=count?String(count):'';badge.title=count?uiText('Cambiadas')+': '+count:'';}
  const counter=document.getElementById('engineOptionsCount');
  if(counter){counter.hidden=!count;counter.textContent=count?uiText('Cambiadas')+': '+count:'';}
}
function toggleEngineOptions(){
  if(!ENGINE_OPTION_KINDS.includes(activeEngine))return;
  if(window.VALWindows?.isOpen('engineOptions'))window.VALWindows.close('engineOptions');
  else window.VALWindows?.open('engineOptions');
  syncEngineOptionsButton();
}
function syncEngineOptions(){
  const box=document.getElementById('engineOptions');if(!box)return;
  if(!ENGINE_OPTION_KINDS.includes(activeEngine)){
    if(window.VALWindows?.isOpen('engineOptions'))window.VALWindows.close('engineOptions');
    syncEngineOptionsButton();
    return;
  }
  const model=document.getElementById('model')?.value;engineCurrent=isEngineAutoMode()?{}:{...(modelPreferences[model]?.engine||{})};
  renderEngineProfileBar();
  syncEngineOptionsButton();
  if(engineOptionsCatalog&&(engineOptionsCatalog.engine!==activeEngine||activeEngine==='maya'&&(engineOptionsCatalog.model||'')!==(model||'')))engineOptionsCatalog=null;
  // Called on every memory estimate: redraw only when something shown changed, so a value being
  // typed, its focus and an "invalid" mark are not wiped out.
  const open=!!window.VALWindows?.isOpen('engineOptions');
  const signature=JSON.stringify([activeEngine,model,engineProfileMode,engineCurrent,!!engineOptionsCatalog,busy||engineBusy,open]);
  if(box.dataset.signature===signature)return;
  if(open)loadEngineOptions();else renderEngineOptions();
}
let engineOptionsSeq=0;
async function loadEngineOptions(){
  if(!ENGINE_OPTION_KINDS.includes(activeEngine))return;
  // Each Project Maya model runs its own binary, so its options are read per model.
  const model=document.getElementById('model')?.value||'';
  const forEngine=activeEngine,forModel=forEngine==='maya'?model:'';
  if(engineOptionsCatalog?.engine===activeEngine&&(engineOptionsCatalog.model||'')===forModel){renderEngineOptions();return;}
  const seq=++engineOptionsSeq;
  const status=document.getElementById('engineOptionsStatus');if(status)status.textContent=uiText('Leyendo las opciones del motor…');
  try{const catalog=await requestJSON('/api/harness/engine-options'+(forModel?'?model='+encodeURIComponent(forModel):''),{cache:'no-store',signal:AbortSignal.timeout(30000)});
    if(seq!==engineOptionsSeq||forEngine!==activeEngine||(forEngine==='maya'&&forModel!==(document.getElementById('model')?.value||'')))return;
    engineOptionsCatalog=catalog;
    engineOptionsCatalog.model=forModel;if(engineOptionsCatalog.draft_types)fillDraftTypes(engineOptionsCatalog.draft_types);if(engineOptionsCatalog.capabilities){loadCapabilities=engineOptionsCatalog.capabilities;syncLoadSettings(false);}}
  catch(error){if(seq!==engineOptionsSeq||forEngine!==activeEngine||(forEngine==='maya'&&forModel!==(document.getElementById('model')?.value||'')))return;if(status)status.textContent=uiText('No se pudieron leer las opciones del motor.')+' '+uiText(error.message);return;}
  renderEngineOptions();
}
function engineOptionSet(option,value){
  // Editing any option means the user left full Auto: otherwise the next load would ignore the
  // change because the automatic profile passes nothing.
  if(isEngineAutoMode())engineProfileMode='custom';
  engineCurrent={...engineCurrent,[option.key]:value};
  // The value is already on screen: mark it drawn so saving it does not redraw the list.
  const box=document.getElementById('engineOptions'),model=document.getElementById('model')?.value;
  box.dataset.signature=JSON.stringify([activeEngine,model,engineProfileMode,engineCurrent,!!engineOptionsCatalog,busy||engineBusy,!!window.VALWindows?.isOpen('engineOptions')]);
  queueModelPreferences();
  syncEngineOptionsButton();
  renderEngineProfileBar();
  typeof markModelReloadNeeded==='function'&&markModelReloadNeeded();
  document.getElementById('engineOptionsStatus').textContent=uiText('Se aplicará en la próxima carga del modelo.');
}
function renderEngineOptions(){
  const body=document.getElementById('engineOptionsBody');if(!body)return;
  const box=document.getElementById('engineOptions'),model=document.getElementById('model')?.value;
  box.dataset.signature=JSON.stringify([activeEngine,model,engineProfileMode,engineCurrent,!!engineOptionsCatalog,busy||engineBusy,!!window.VALWindows?.isOpen('engineOptions')]);
  document.getElementById('engineOptionsTitle').textContent=ENGINE_OPTION_NAMES[activeEngine]?uiText('Opciones de {}').replace('{}',ENGINE_OPTION_NAMES[activeEngine]):uiText('Opciones del motor');
  const data=engineOptionsCatalog;body.replaceChildren();
  const status=document.getElementById('engineOptionsStatus');
  syncEngineOptionsButton();
  // Nothing to draw yet (the catalog is still being read, or belongs to another engine): say so, an empty
  // window with no message reads as a broken one.
  if(!data||data.engine!==activeEngine){if(status)status.textContent=uiText('Leyendo las opciones del motor…');return;}
  // Project Maya runs one binary per model: without a model, or before it is prepared, there is no binary to ask.
  if(!data.options.length){status.textContent=uiText(data.probed?'Este motor no ofrece más opciones.':activeEngine==='maya'?(model?'Prepara este modelo con Project Maya para ver las opciones de su binario.':'Elige un modelo de Project Maya para ver las opciones de su binario.'):'Instala el motor para ver sus opciones.');return;}
  const autoMode=isEngineAutoMode();
  status.textContent=autoMode?uiText('Modo Automático: el motor decide todos los ajustes. Cambia a Personalizado o a un perfil para editar.'):uiText('Auto = el motor decide. Lo que cambies se guarda para este modelo y se aplica al cargarlo.');
  const locked=busy||engineBusy||autoMode;
  const arch=(modelKV[model]?.architecture||'').toLowerCase();
  for(const group of data.groups){
    const options=data.options.filter(option=>option.group===group.id&&(!option.archs||!arch||option.archs.includes(arch)));if(!options.length)continue;
    const heading=document.createElement('h5');heading.textContent=uiText(group.label);body.append(heading);
    for(const option of options){
      const row=document.createElement('div');row.className='setting-row engine-option';row.dataset.option=option.key;
      const id='engopt_'+option.key,label=document.createElement('label');label.htmlFor=id;label.textContent=uiText(option.label);
      const help=document.createElement('p');help.className='mini engine-option-help';help.textContent=uiText(option.help);
      // Information only: how the engine handles something it has no option for (Strata and Qwen4's n-gram table).
      if(option.kind==='note'){row.classList.add('engine-option-note');const title=document.createElement('strong');title.textContent=uiText(option.label);row.append(title,help);body.append(row);continue;}
      const current=engineCurrent[option.key];let control;
      // Every option starts at "Auto": nothing is passed and the engine (or V-Agent) decides. A switch the user
      // can only turn on is a list too, so it has that state; an engine's own "auto" value is the same Auto.
      if(option.kind==='bool'||option.kind==='switch'||option.kind==='choice'){
        control=document.createElement('select');
        const values=option.kind==='bool'?[['',uiText('Auto')],['true',uiText('Activado')]]
          :option.kind==='switch'?[['',uiText('Auto')],['true',uiText('Activado')],['false',uiText('Desactivado')]]
          :[['',uiText('Auto')],...option.choices.filter(value=>value!=='auto').map(value=>[value,uiText(option.labels?.[value]||ENGINE_CHOICE_LABELS[value]||value)])];
        for(const [value,text] of values){const item=document.createElement('option');item.value=value;item.textContent=text;control.append(item);}
        control.value=current===null||current===undefined||current==='auto'||current===false&&option.kind==='bool'?'':String(current);
        control.onchange=()=>engineOptionSet(option,control.value===''?null:option.kind==='choice'?control.value:control.value==='true');
      }else{
        control=document.createElement('input');control.type='text';control.spellcheck=false;
        control.placeholder=uiText('Auto');control.value=current===null||current===undefined?'':String(current);
        if(option.kind!=='text')control.inputMode=option.kind==='int'?'numeric':'decimal';
        control.onchange=()=>{
          let text=control.value.trim();
          if(!text){control.setAttribute('aria-invalid','false');engineOptionSet(option,null);return;}
          if(option.kind==='float')text=text.replace(',','.');
          let value=text,valid;
          if(option.kind!=='text'){value=Number(text);valid=Number.isFinite(value)&&(option.kind!=='int'||Number.isInteger(value))&&value>=option.min&&value<=option.max;}
          else valid=new RegExp('^(?:'+option.pattern+')$').test(text);
          control.setAttribute('aria-invalid',String(!valid));
          if(!valid){status.textContent=uiText('Valor no válido para')+' «'+uiText(option.label)+'»'+(option.kind==='text'?'':' ('+option.min+'–'+option.max+')');return;}
          engineOptionSet(option,value);
        };
      }
      control.id=id;control.disabled=locked;control.title=option.flag||'';
      row.append(label,control,help);body.append(row);
    }
  }
  if(window.VALWindows?.isOpen('engineOptions'))window.VALWindows.arrange();
}
