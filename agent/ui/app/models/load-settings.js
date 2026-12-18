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
    loadCurrent={...loadCurrent,auto:false};
  }else{
    const prof=activeEngineProfiles().find(p=>p.id===mode);
    if(!prof)return;
    engineProfileMode=prof.id;
    loadCurrent={...LOAD_DEFAULTS,...(prof.load||{}),auto:false};
    engineCurrent=structuredClone(prof.engine||{});
  }
  if(prevModel){
    modelPreferences[prevModel]={...modelPreferences[prevModel],load:structuredClone(loadCurrent),engine:structuredClone(engineCurrent),engine_profile:engineProfileMode};
  }
  queueModelPreferences();
  typeof markModelReloadNeeded==='function'&&markModelReloadNeeded();
  syncLoadSettings();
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
function renderEngineProfileBar(){
  const bar=document.getElementById('engineProfileBar');if(!bar)return;
  const visible=ENGINE_OPTION_KINDS.includes(activeEngine);
  bar.hidden=!visible;if(!visible)return;
  const sel=document.getElementById('engineProfileSelect');
  const profiles=activeEngineProfiles();
  if(engineProfileMode!=='auto'&&engineProfileMode!=='custom'&&!profiles.some(p=>p.id===engineProfileMode)){
    engineProfileMode=loadCurrent.auto&&!engineOptionsChanged()?'auto':'custom';
  }
  if(sel){
    sel.replaceChildren(
      new Option(uiText('Automático (predeterminado del motor)'),'auto'),
      new Option(uiText('Personalizado'),'custom'),
      ...profiles.map(p=>new Option(p.name,p.id))
    );
    sel.value=engineProfileMode;
    sel.disabled=busy||engineBusy;
  }
  const prof=currentEngineProfile();
  const isAuto=isEngineAutoMode();
  const saveAs=document.getElementById('engineProfileSaveAs');
  const upd=document.getElementById('engineProfileUpdate');
  const ren=document.getElementById('engineProfileRename');
  const del=document.getElementById('engineProfileDelete');
  if(saveAs){saveAs.disabled=busy||engineBusy||isAuto;saveAs.textContent=uiText('Añadir nuevo');}
  if(upd){upd.hidden=!prof;upd.disabled=busy||engineBusy||!prof;upd.textContent=uiText('Guardar');}
  if(ren){ren.hidden=!prof;ren.disabled=busy||engineBusy||!prof;ren.textContent=uiText('Renombrar');}
  if(del){del.hidden=!prof;del.disabled=busy||engineBusy||!prof;del.textContent=uiText('Eliminar');}
  const title=bar.querySelector('h4');
  if(title)title.textContent=uiText('Perfil de configuración');
}
function modelHasIntegratedMtp(id){return ['llama','rust'].includes(activeEngine)&&!!id&&!!modelDrafts[id]?.integrated;}
function sameModelPath(a,b){if(!a||!b)return false;const norm=value=>String(value).replace(/\//g,'\\').toLowerCase();return norm(a)===norm(b);}
function setupLoadSettings(){
  const group=document.createElement('section');group.id='modelLoadSettings';group.className='sec';group.innerHTML='<h4>Carga del motor</h4><div class="load-mode"><button type="button" data-load-auto="true">Automático</button><button type="button" data-load-auto="false">Personalizado</button></div>'+[['parallel','Slots paralelos','Un slot para un agente personal. Auto usa 1; más slots multiplican el contexto reservado.'],['batch','Tamaño de lote','Tokens máximos procesados juntos. Auto usa el valor del motor.'],['ubatch','Tamaño de microlote','Lote físico: bajarlo puede reducir memoria. El tamaño que acepta el motor lo dice el motor.'],['checkpoints','Puntos de control del contexto','Estados reutilizables de contexto. Más checkpoints pueden consumir más memoria.'],['fit_target','Margen de VRAM (MiB)','Memoria que --fit deja libre en la GPU. Auto usa 1024 MiB.'],['gpu_layers','Capas en GPU','Cuántas capas van a la VRAM (-ngl). Escribe un número o Todas; Auto usa el ajuste del motor.'],['cpu_moe','Capas con expertos en la CPU','Capas cuyos expertos se quedan en la RAM (--n-cpu-moe). Ideal para modelos MoE en GPU pequeña.']].map(([key,label,help])=>'<div class="setting-row" data-load-field="'+key+'"><label for="load_'+key+'" title="'+help+'">'+label+' <span class="load-help" aria-hidden="true">?</span></label><input id="load_'+key+'" inputmode="numeric" autocomplete="off" placeholder="Auto" aria-label="'+label+'" title="'+help+'"></div>').join('')+'<p id="loadSettingsStatus" class="mini" role="status"></p>';
  const pane=document.getElementById('model-load-pane');pane.append(group);
  const memory=document.createElement('details');memory.id='modelMemoryEstimate';memory.className='settings-group';memory.open=false;memory.innerHTML='<summary><span>Desglose de memoria</span><span id="memoryHeadline" class="mini"></span></summary><div class="memory-estimate-body"><div class="memory-total"><span id="memoryGpuLabel">GPU</span><strong id="memoryGpu">—</strong><span>Total</span><strong id="memoryTotal">—</strong></div><div id="memoryBreakdown"></div><p id="memoryShape" class="mini"></p><p id="memoryWarning" role="status"></p><p id="memoryNotes" class="mini memory-notes"></p></div>';
  const contextBlock=document.getElementById('contextBlock'),contextWarn=document.getElementById('contextMemoryWarning');
  if(contextBlock){if(contextWarn)contextWarn.before(memory);else contextBlock.append(memory);}else pane.prepend(memory);
  pane.prepend(group);
  for(const button of group.querySelectorAll('[data-load-auto]'))button.onclick=()=>{applyEngineProfileMode(button.dataset.loadAuto==='true'?'auto':'custom');};
  for(const key of ['parallel','batch','ubatch','checkpoints','gpu_layers','cpu_moe','fit_target']){
    const input=document.getElementById('load_'+key);
    input.onchange=()=>{const text=input.value.trim().toLowerCase(),automatic=text===''||text==='auto'||text===uiText('Auto').toLowerCase();
      const all=key==='gpu_layers'&&['todas','all',uiText('Todas').toLowerCase()].includes(text);
      const value=all?999:automatic?((key==='checkpoints'||key==='gpu_layers')?-1:0):Number(text);const valid=Number.isSafeInteger(value);
      input.setAttribute('aria-invalid',String(!valid));if(!valid){document.getElementById('loadSettingsStatus').textContent=uiText('Escribe Auto o un número válido.');return;}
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
  document.getElementById('composerControls').addEventListener('fw:close',()=>{clearTimeout(memoryTimer);memoryController?.abort();memoryController=null;memoryKey='';});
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
      const hasLoadCustom=['llama','strata'].includes(activeEngine)&&!loadCurrent.auto;
      engineProfileMode=(hasEngineCustom||hasLoadCustom)?'custom':'auto';
    }
    engineProfileModel=currentModel;
  }
  if(isEngineAutoMode()){loadCurrent={...LOAD_DEFAULTS,auto:true};}
  else if(['llama','strata'].includes(activeEngine)){loadCurrent={...loadCurrent,auto:false};}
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
  for(const key of ['parallel','batch','ubatch','checkpoints']){const input=document.getElementById('load_'+key);input.closest('.setting-row').hidden=isRust||(activeEngine==='strata'&&key!=='checkpoints');if(document.activeElement!==input)input.value=loadCurrent.auto&&key!=='checkpoints'?uiText('Auto'):loadCurrent[key]===0&&key!=='checkpoints'?uiText('Auto'):key==='checkpoints'?shownCheckpoints(loadCurrent):loadCurrent[key];input.disabled=isEngineAutoMode()||loadCurrent.auto||busy||engineBusy||(key==='checkpoints'&&activeEngine==='llama'&&loadCapabilities?.checkpoints===false);}
  // llama.cpp: the VRAM margin belongs to automatic (--fit); layers and MoE experts to manual.
  const layers=memoryLast?.memory?.block_count,moe=memoryLast?.memory?.moe!==false;
  for(const key of LOAD_LLAMA_FIELDS){const input=document.getElementById('load_'+key),row=input.closest('.setting-row');
    row.hidden=activeEngine!=='llama'||(key==='fit_target'?!loadCurrent.auto||loadCapabilities?.fit===false:loadCurrent.auto)||(key==='cpu_moe'&&(!moe||loadCapabilities?.cpu_moe===false));
    const value=loadCurrent[key];if(document.activeElement!==input)input.value=key==='gpu_layers'?(value<0?uiText('Auto'):value>=999?uiText('Todas'):value):value?value:uiText('Auto');
    input.placeholder=key==='gpu_layers'&&layers?uiText('Auto')+' · '+layers+' '+uiText('capas'):uiText('Auto');input.disabled=isEngineAutoMode()||loadCurrent.auto||busy||engineBusy;}
  for(const button of group.querySelectorAll('[data-load-auto]')){button.setAttribute('aria-pressed',String(button.dataset.loadAuto==='true'?isEngineAutoMode():!isEngineAutoMode()));button.disabled=busy||engineBusy;}
  const status=document.getElementById('loadSettingsStatus');
  status.hidden=isRust;
  if(activeEngine==='llama')status.textContent=loadCurrent.auto?uiText('Automático: llama.cpp ajusta capas y contexto a tu memoria (--fit).'):uiText('Personalizado: tú eliges las capas (sin --fit). Se aplicará en la próxima carga.')+(layers?' '+uiText('El modelo tiene')+' '+layers+' '+uiText('capas')+'.':'');
  else if(activeEngine==='strata')status.textContent=loadCurrent.auto?uiText('Automático: valores predeterminados del motor')+' ('+shownCheckpoints(loadCurrent)+' '+uiText('checkpoints')+').':uiText('Se aplicará en la próxima carga manual.');
  // A hybrid (SSM + attention) model with 0 or 1 checkpoint reads the whole conversation again every turn.
  if(['llama','strata'].includes(activeEngine)&&(memoryLast?.memory?.recurrent||0)>0&&shownCheckpoints(loadCurrent)<=1)
    status.textContent+=' '+uiText('Este modelo es híbrido: con 1 checkpoint o menos vuelve a leer toda la conversación en cada turno. Usa 4 o más.');
  syncEngineOptions();
  if(estimate)requestMemoryEstimate();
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
function memoryGiB(value){return typeof value==='number'?'≈ '+(value/2**30).toLocaleString(window.VALI18n?.locale||undefined,{maximumFractionDigits:2})+' GB':uiText('No disponible');}
function paintMemory(data,resync=true){
  memoryLast=data;if(data.capabilities!==undefined)loadCapabilities=data.capabilities;
  if(!data.memory){
    const warning=document.getElementById('memoryWarning');
    document.getElementById('memoryHeadline').textContent=uiText('No disponible');
    for(const id of ['memoryGpu','memoryTotal'])document.getElementById(id).textContent='—';
    document.getElementById('memoryGpu').dataset.exceeds='false';
    document.getElementById('memoryGpuLabel').textContent='GPU';
    document.getElementById('memoryBreakdown').replaceChildren();
    for(const id of ['memoryShape','memoryNotes','contextMemory','contextMemoryWarning']){
      const element=document.getElementById(id);if(element)element.textContent='';
    }
    showMemoryWarning(uiText(data.reason||''));
    return;
  }
  if(resync)syncLoadSettings();const m=data.memory,h=m.hardware||{};document.getElementById('memoryHeadline').textContent=memoryGiB(m.total);{const cm=document.getElementById('contextMemory');if(cm)cm.textContent=uiText('Memoria')+' '+memoryGiB(m.total);}document.getElementById('memoryTotal').textContent=memoryGiB(m.total);
  document.getElementById('memoryGpuLabel').textContent=uiText(['strata','rust'].includes(activeEngine)?'GPU (base)':'Todo en la GPU');document.getElementById('memoryGpu').textContent=memoryGiB(m.gpu_full_offload);
  const breakdown=document.getElementById('memoryBreakdown');breakdown.replaceChildren();for(const [label,key] of [['Pesos','weights'],['Caché KV','kv'],['Estados y checkpoints','recurrent'],['Buffers','buffers']]){const row=document.createElement('div'),title=document.createElement('span'),value=document.createElement('span');row.className='memory-detail';title.textContent=uiText(label);value.textContent=memoryGiB(m[key]);row.append(title,value);breakdown.append(row);}
  document.getElementById('memoryShape').textContent=m.kv_type+' · '+m.context_per_slot.toLocaleString(window.VALI18n?.locale||undefined)+' tokens/slot · '+m.slots+' slots';
  const warning=document.getElementById('memoryWarning'),gpu=document.getElementById('memoryGpu');const isLlama=activeEngine==='llama';const freeGpu=typeof h.gpu_effective_available==='number'?h.gpu_effective_available:h.gpu_available;const exceeds=isLlama&&typeof freeGpu==='number'&&m.gpu_full_offload>freeGpu;gpu.dataset.exceeds=String(exceeds);
  showMemoryWarning(exceeds?uiText('Todo en la GPU no cabe en la VRAM libre. Automático puede dejar capas en CPU; la generación será más lenta.'):typeof h.ram_available==='number'&&m.total>h.ram_available+(freeGpu||0)?uiText('La estimación supera la memoria libre del equipo. Reduce contexto o cambia la caché KV.'):'');
  document.getElementById('memoryNotes').textContent=uiText('Estimación, no reserva de memoria.')+' '+m.notes.map(note=>uiText(note)).join(' ');
}
window.refreshLoadSettingsTranslations=()=>{syncLoadSettings(false);if(memoryLast&&document.getElementById('modelMemoryEstimate'))paintMemory(memoryLast,false);};
function requestMemoryEstimate(force=false){
  if(!document.getElementById('modelMemoryEstimate'))return;
  const model=document.getElementById('model')?.value;
  if(!model||activeEngine==='api'){
    clearTimeout(memoryTimer);memoryTimer=0;memoryController?.abort();memoryController=null;memoryKey='';
    return;
  }
  if(!window.VALWindows?.isOpen('model'))return;
  const draftPayload=(!draftCurrent.enabled||!!draftCurrent.path||draftCurrent.type==='draft-mtp')?{...draftCurrent}:{...DRAFT_DEFAULTS};
  const payload={model,context:Number(document.getElementById('ctxInput').value),kv:document.getElementById('kvCache').value,load:{...loadCurrent},draft:draftPayload};
  const key=JSON.stringify([activeEngine,engineSnapshot?.llama,payload]);if(!force&&key===memoryKey)return;
  clearTimeout(memoryTimer);memoryTimer=0;memoryController?.abort();
  const controller=new AbortController();memoryController=controller;memoryKey=key;
  const engine=activeEngine;
  memoryTimer=setTimeout(async()=>{
    memoryTimer=0;
    for(const id of ['memoryGpu','memoryTotal'])document.getElementById(id).textContent='—';
    document.getElementById('memoryBreakdown').replaceChildren();document.getElementById('memoryShape').textContent='';showMemoryWarning('');document.getElementById('memoryHeadline').textContent=uiText('Calculando…');
    try{
      const result=await requestJSON('/api/harness/memory-estimate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),signal:controller.signal});
      if(memoryController!==controller||activeEngine!==engine||document.getElementById('model')?.value!==model)return;
      paintMemory(result);
    }catch(error){
      if(error.name==='AbortError'||memoryController!==controller)return;
      memoryKey='';memoryController=null;paintMemory({memory:null,reason:error.message},false);
    }
  },240);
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
    bar.innerHTML='<h4>Perfil de configuración</h4><div class="engine-profile-row"><select id="engineProfileSelect" aria-label="Perfil de configuración"></select></div><div class="engine-profile-actions"><button type="button" id="engineProfileSaveAs">Añadir nuevo</button><button type="button" id="engineProfileUpdate" hidden>Guardar</button><button type="button" id="engineProfileRename" hidden>Renombrar</button><button type="button" id="engineProfileDelete" class="soft-btn danger" hidden>Eliminar</button></div><p id="engineProfileStatus" class="mini" role="status"></p>';
    host.prepend(bar);
    const status=bar.querySelector('#engineProfileStatus');
    bar.querySelector('#engineProfileSelect').onchange=ev=>{
      applyEngineProfileMode(ev.target.value);
      status.textContent=ev.target.value==='auto'?uiText('Modo Automático: el motor decide.'):ev.target.value==='custom'?uiText('Modo Personalizado: puedes editar los valores.'):uiText('Perfil aplicado. Se usará en la próxima carga.');
    };
    bar.querySelector('#engineProfileSaveAs').onclick=async()=>{
      if(busy||engineBusy||isEngineAutoMode())return;
      const engine=activeEngine,load={...loadCurrent,auto:false},options=cleanEngineValues(engineCurrent);
      const name=await valConfirm({title:'Añadir nuevo perfil',message:'Guarda los valores actuales exactos para este motor.',confirm:'Guardar',input:{label:'Nombre del perfil',value:'',maxLength:80}});
      if(!name||engine!==activeEngine)return;
      try{
        const res=await requestJSON('/api/harness/engine-profiles',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'save',engine,name,load,engine_options:options})});
        engineProfilesByKind[engine]=res.profiles||[];engineProfilesLoaded=true;
        if(engine!==activeEngine)return;
        engineProfileMode=res.profile.id;
        queueModelPreferences();syncLoadSettings();
        status.textContent=uiText('Perfil guardado.');
      }catch(error){if(engine===activeEngine)status.textContent=uiText(error.message);}
    };
    bar.querySelector('#engineProfileUpdate').onclick=async()=>{
      const prof=currentEngineProfile();if(!prof||busy||engineBusy)return;
      const engine=activeEngine;
      try{
        const res=await requestJSON('/api/harness/engine-profiles',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'save',engine,id:prof.id,name:prof.name,load:{...loadCurrent,auto:false},engine_options:cleanEngineValues(engineCurrent)})});
        engineProfilesByKind[engine]=res.profiles||[];
        if(engine!==activeEngine)return;
        renderEngineProfileBar();
        status.textContent=uiText('Perfil actualizado.');
      }catch(error){if(engine===activeEngine)status.textContent=uiText(error.message);}
    };
    bar.querySelector('#engineProfileRename').onclick=async()=>{
      const prof=currentEngineProfile();if(!prof||busy||engineBusy)return;
      const engine=activeEngine;
      const name=await valConfirm({title:'Renombrar perfil',confirm:'Guardar',input:{label:'Nombre del perfil',value:prof.name,maxLength:80}});
      if(!name||name===prof.name||engine!==activeEngine)return;
      try{
        const res=await requestJSON('/api/harness/engine-profiles',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'rename',engine,id:prof.id,name})});
        engineProfilesByKind[engine]=res.profiles||[];
        if(engine!==activeEngine)return;
        renderEngineProfileBar();
        status.textContent=uiText('Perfil renombrado.');
      }catch(error){if(engine===activeEngine)status.textContent=uiText(error.message);}
    };
    bar.querySelector('#engineProfileDelete').onclick=async()=>{
      const prof=currentEngineProfile();if(!prof||busy||engineBusy)return;
      const engine=activeEngine;
      if(!await valConfirm({title:'¿Eliminar este perfil?',message:prof.name,confirm:'Eliminar',danger:true}))return;
      if(engine!==activeEngine)return;
      try{
        const res=await requestJSON('/api/harness/engine-profiles',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'delete',engine,id:prof.id})});
        engineProfilesByKind[engine]=res.profiles||[];
        if(engine!==activeEngine)return;
        engineProfileMode='custom';
        queueModelPreferences();syncLoadSettings();
        status.textContent=uiText('Perfil eliminado.');
      }catch(error){if(engine===activeEngine)status.textContent=uiText(error.message);}
    };
  }
  window.VALWindows?.register('engineOptions',win);
  win.addEventListener('fw:open',()=>{loadEngineProfiles();loadEngineOptions();syncEngineOptionsButton();});
  win.addEventListener('fw:close',()=>syncEngineOptionsButton());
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
  engineCurrent={...engineCurrent,[option.key]:value};
  // The value is already on screen: mark it drawn so saving it does not redraw the list.
  const box=document.getElementById('engineOptions'),model=document.getElementById('model')?.value;
  box.dataset.signature=JSON.stringify([activeEngine,model,engineProfileMode,engineCurrent,!!engineOptionsCatalog,busy||engineBusy,!!window.VALWindows?.isOpen('engineOptions')]);
  queueModelPreferences();
  syncEngineOptionsButton();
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
