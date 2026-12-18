// Combined models: the main part of a model put together with the second part the user picks (another version of
// its n-gram table, or the other half of any model published in two files), under a name of their own.  The server
// links the two files without copying or renaming them (combined_models.py); here they are chosen and listed.
const combined={items:[],first:[],second:[],editing:'',named:false,busy:false};
let combinedPicking=false;
function combinedSize(value){return typeof value==='number'&&value>0?memoryGiB(value):'';}
// The folder of a file; for a file at the root of a drive that is 'C:\', not 'C:' (the current folder of drive C).
function combinedFolderOf(path){const folder=String(path||'').replace(/[\\/][^\\/]*$/,'');return /^[A-Za-z]:$/.test(folder)?folder+'\\':folder;}
function combinedFolderLabel(folder){const parts=String(folder||'').split(/[\\/]/).filter(Boolean);return parts.slice(-2).join(' / ')||folder;}
function combinedFill(select,list,chosen,preferFolder){
  const groups=new Map();
  // The main part's own folder first: that is where its other versions usually are.
  const sorted=[...list].sort((a,b)=>(b.folder===preferFolder)-(a.folder===preferFolder)||a.folder.localeCompare(b.folder)||a.file.localeCompare(b.file));
  for(const item of sorted){if(!groups.has(item.folder))groups.set(item.folder,[]);groups.get(item.folder).push(item);}
  const nodes=[new Option(uiText('Elige un archivo…'),'')];
  for(const [folder,items] of groups){
    const group=document.createElement('optgroup');group.label=combinedFolderLabel(folder);
    for(const item of items){const option=new Option(item.file,item.path);option.title=item.path;group.append(option);}
    nodes.push(group);
  }
  // A file picked by hand that is not a part by its header still goes to the engine as it is.
  if(chosen&&!list.some(item=>item.path===chosen)){const option=new Option(chosen.split(/[\\/]/).pop(),chosen);option.title=chosen;nodes.push(option);}
  select.replaceChildren(...nodes);select.value=chosen||'';
}
function combinedEntry(path){return [...combined.first,...combined.second].find(item=>item.path===path);}
function combinedPartStem(item){
  const file=String(item?.file||item?.path||'').split(/[\\/]/).pop().replace(/\.gguf(_file)?$/i,'').replace(/-\d{5}-of-\d{5}$/i,'');
  const name=String(item?.name||'').trim();
  // Some GGUF metadata writers leave placeholders such as Hf_Model in general.name.
  const placeholder=/^(?:hf[_\s-]?model|src_[0-9a-f]+|df2_hf|model|llm|gguf|ggml(?:[-_\s]?model)?|unknown|unnamed)$/i.test(name);
  return name&&!placeholder?name:file;
}
function combinedSuggestName(){
  if(combined.named)return;
  const main=combinedEntry($('#combineMain').value),second=$('#combineSecond').value;
  if(!main||!second){$('#combineName').value='';return;}
  const left=combinedPartStem(main);
  $('#combineName').value=(left+' + '+second.split(/[\\/]/).pop().replace(/\.gguf(_file)?$/i,'').replace(/-\d{5}-of-\d{5}$/i,'')).slice(0,120);
}
function combinedSummary(){
  const main=combinedEntry($('#combineMain').value),second=combinedEntry($('#combineSecond').value);
  const total=(main?.size||0)+(second?.size||0);
  $('#combineSummary').textContent=main&&second?uiText('Tamaño total')+': '+combinedSize(total):'';
  // Under each list, always visible: its size and the folder it is in (nothing hidden behind the pointer).
  for(const [id,entry] of [['#combineMainInfo',main],['#combineSecondInfo',second]]){
    const path=$(id.replace('Info','')).value,info=$(id);if(!info)continue;
    const folder=entry?.folder||(path?combinedFolderOf(path):'');
    info.textContent=path?[entry?.size?combinedSize(entry.size):'',folder].filter(Boolean).join('  ·  '):'';
  }
  $('#combineSave').disabled=combined.busy||!$('#combineMain').value||!$('#combineSecond').value||!$('#combineName').value.trim();
}
const COMBINED_ICONS={edit:'<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>',remove:'<path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/>'};
function combinedIconButton(kind,label){
  const button=document.createElement('button');button.type='button';button.className='combine-action '+kind;
  button.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true">'+COMBINED_ICONS[kind]+'</svg>';
  const text=document.createElement('span');text.textContent=label;button.append(text);return button;
}
function combinedRenderList(){
  const box=$('#combineSaved'),list=$('#combineList');
  box.hidden=!combined.items.length;
  list.replaceChildren(...combined.items.map(item=>{
    const row=document.createElement('div');row.className='combine-row'+(item.id===combined.editing?' editing':'');
    const text=document.createElement('div');text.className='combine-row-text';
    const name=document.createElement('strong');name.textContent=item.name;
    text.append(name);
    // Both files written out in full, one per line.
    (item.parts||[]).forEach((part,index)=>{const line=document.createElement('span');line.className='mini combine-row-part';line.textContent=(index?'+ ':'')+part.split(/[\\/]/).pop();text.append(line);});
    if(item.missing?.length){const warn=document.createElement('span');warn.className='mini combine-missing';warn.textContent=uiText('Falta')+': '+item.missing.join(', ');text.append(warn);}
    const edit=combinedIconButton('edit',uiText('Editar'));edit.onclick=()=>combinedEdit(item.id);
    const remove=combinedIconButton('remove',uiText('Quitar'));remove.onclick=()=>combinedDelete(item);
    row.append(text,edit,remove);return row;
  }));
}
async function combinedLoad(){
  try{
    const data=await requestJSON('/api/harness/external/combined',{cache:'no-store',signal:AbortSignal.timeout(30000)});
    combined.items=data.items||[];combined.first=data.first||[];combined.second=data.second||[];
    $('#combineStatus').textContent=combined.first.length||combined.second.length?'':uiText('Todavía no hay archivos elegidos de combinaciones anteriores. Usa «Elegir otro archivo…».');
  }catch(error){$('#combineStatus').textContent=uiText(error.message);}
}
// With nothing chosen yet, start from the selected model's main part, or from the only one there is.
function combinedDefaultMain(){
  const current=combined.items.find(entry=>entry.model===$('#model').value)?.parts?.[0];
  if(current&&combined.first.some(item=>item.path===current))return current;
  const model=(Array.isArray(modelCatalog)?modelCatalog:[]).find(entry=>entry.id===$('#model').value);
  if(model?.path&&combined.first.some(item=>item.path===model.path))return model.path;
  return combined.first.length===1?combined.first[0].path:'';
}
function combinedDraw(main='',second=''){
  main=main||combinedDefaultMain();
  combinedFill($('#combineMain'),combined.first,main,'');
  const folder=combinedEntry(main)?.folder||'';
  combinedFill($('#combineSecond'),combined.second,second,folder);
  combinedRenderList();combinedSuggestName();combinedSummary();
  $('#combineSave').textContent=uiText(combined.editing?'Guardar cambios':'Crear modelo');
  $('#combineNew').hidden=!combined.editing;
}
function setAddMode(mode){
  const combine=mode==='combine';
  $('#addFilePane').hidden=combine;$('#combinePane').hidden=!combine;
  $('#addModeFile').setAttribute('aria-selected',String(!combine));$('#addModeCombine').setAttribute('aria-selected',String(combine));
  $('#addModelTitle').textContent=uiText(combine?'Modelo combinado':'Añadir modelo');
}
async function openCombined(editId=''){
  if(refuseWhileBusy())return;
  if(activeEngine==='maya'||activeEngine==='api'){note(uiText('Los modelos combinados se cargan con llama.cpp, Strata o Strata Rust.'));return;}
  if(!$('#addModelDialog').hidden&&!$('#combinePane').hidden&&!editId){setAddMode('combine');return;}
  combined.editing='';combined.named=false;$('#combineName').value='';
  $('#addModel').click();setAddMode('combine');
  combinedDraw();await combinedLoad();
  if(editId)combinedEdit(editId);else combinedDraw();
}
function combinedEdit(id){
  const item=combined.items.find(entry=>entry.id===id);if(!item)return;
  combined.editing=id;combined.named=true;$('#combineName').value=item.name;
  combinedDraw(item.parts?.[0]||'',item.parts?.[1]||'');
  $('#combineStatus').textContent=uiText('Cambia las partes o el nombre y guarda.');
}
function combinedPickName(path){return String(path||'').split(/[\\/]/).pop()||String(path||'');}
function combinedAskPart(path){
  return new Promise(resolve=>{
    const dialog=document.createElement('dialog');dialog.className='val-confirm combine-part-dialog';
    const opener=document.activeElement;
    const heading=document.createElement('h3');heading.id='combinePartHeading';heading.textContent=uiText('¿Cómo quieres añadir este archivo?');dialog.setAttribute('aria-labelledby',heading.id);
    const file=document.createElement('strong');file.className='combine-part-file';file.textContent=combinedPickName(path);
    const where=document.createElement('p');where.className='mini combine-part-path';where.textContent=path;
    const actions=document.createElement('div');actions.className='val-confirm-actions';
    const cancel=document.createElement('button');cancel.type='button';cancel.className='soft-btn';cancel.textContent=uiText('Cancelar');
    const main=document.createElement('button');main.type='button';main.className='soft-btn primary';main.textContent=uiText('Parte principal')+' (1)';
    const second=document.createElement('button');second.type='button';second.className='soft-btn primary';second.textContent=uiText('Segunda parte')+' (2)';
    let answered=false;
    const finish=slot=>{if(answered)return;answered=true;resolve(slot);dialog.close();dialog.remove();opener?.focus?.({preventScroll:true});};
    cancel.onclick=()=>finish(null);main.onclick=()=>finish('first');second.onclick=()=>finish('second');
    dialog.addEventListener('cancel',event=>{event.preventDefault();finish(null);});
    dialog.addEventListener('click',event=>{if(event.target===dialog)finish(null);});
    actions.append(cancel,main,second);dialog.append(heading,file,where,actions);
    document.body.append(dialog);dialog.showModal();main.focus();
  });
}
async function combinedPick(slot=''){
  if(combinedPicking)return;
  const beforeMain=$('#combineMain').value,beforeSecond=$('#combineSecond').value;
  combinedPicking=true;
  try{
    const kind=slot?'shard':'shard-models';
    const picked=await requestJSON('/api/models/pick',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind}),signal:AbortSignal.timeout(310000)});
    if(!picked.path)return;
    const chosen=slot||await combinedAskPart(picked.path);
    if(!chosen)return;
    const data=await requestJSON('/api/harness/external/combined',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'remember',slot:chosen,path:picked.path}),signal:AbortSignal.timeout(30000)});
    combined.items=data.items||combined.items;combined.first=data.first||combined.first;combined.second=data.second||combined.second;
    $('#combineStatus').textContent='';
    combinedDraw(chosen==='first'?picked.path:beforeMain,chosen==='second'?picked.path:beforeSecond);
  }catch(error){$('#combineStatus').textContent=uiText(error.message);}
  finally{combinedPicking=false;}
}
async function combinedSave(){
  if(combined.busy||refuseWhileBusy())return;
  combined.busy=true;combinedSummary();$('#combineStatus').textContent=uiText('Creando el modelo combinado…');
  try{
    const result=await requestJSON('/api/harness/external/combined',{method:'POST',headers:{'Content-Type':'application/json'},signal:AbortSignal.timeout(180000),
      body:JSON.stringify({action:'save',id:combined.editing||null,name:$('#combineName').value.trim(),main:$('#combineMain').value,second:$('#combineSecond').value})});
    combined.items=result.items||[];
    await loadModels();
    const id=result.saved?.model;
    // Chosen the same way as a click in the list, so the list, the card and the settings follow.
    if(id&&Array.from($('#model').options).some(option=>option.value===id)){$('#model').value=id;$('#model').dispatchEvent(new Event('change'));renderModelList(id);}
    combined.busy=false;$('#combineStatus').textContent='';$('#cancelAddModel').click();
    note(uiText(combined.editing?'Modelo combinado guardado. Pulsa Cargar para usarlo.':'Modelo combinado creado. Pulsa Cargar para usarlo.'));
    refreshCombinedCard();
  }catch(error){$('#combineStatus').textContent=uiText(error.message);}
  finally{combined.busy=false;combinedSummary();}
}
async function combinedDelete(item){
  if(combined.busy||refuseWhileBusy())return;
  if(!await valConfirm({title:uiText('¿Quitar este modelo combinado?'),message:uiText('Se quita de la lista. Tus dos archivos se quedan donde están.'),confirm:uiText('Quitar')}))return;
  combined.busy=true;
  try{
    const result=await requestJSON('/api/harness/external/combined',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'delete',id:item.id}),signal:AbortSignal.timeout(60000)});
    combined.items=result.items||[];if(combined.editing===item.id)combined.editing='';
    combinedDraw($('#combineMain').value,$('#combineSecond').value);await loadModels();refreshCombinedCard();
    $('#combineStatus').textContent=uiText('Modelo combinado quitado.');
  }catch(error){$('#combineStatus').textContent=uiText(error.message);}
  finally{combined.busy=false;combinedSummary();}
}
// Under the model list: what the selected model is made of, when it is a combined one.
async function refreshCombinedCard(fetch=true){
  if(fetch&&['llama','rust','strata'].includes(activeEngine)){
    try{combined.items=(await requestJSON('/api/harness/external/combined?list=1',{cache:'no-store',signal:AbortSignal.timeout(15000)})).items||[];}catch{}
  }
  const matches=combined.items.filter(entry=>entry.model===$('#model').value);
  const item=matches.find(entry=>!entry.missing?.length)||matches[0];
  const card=$('#combinedCard');if(!card)return;
  // Inside the model card, right under the chosen model's name.
  const chooser=$('#modelChooser');if(chooser&&card.previousElementSibling!==chooser)chooser.after(card);
  markCombinedOptions();syncForgetButton();
  card.hidden=!item||!['llama','rust','strata'].includes(activeEngine);
  if(item){
    // One row per part: what it is, its file and its size; a missing file is said so.
    const labels=['Parte principal','Segunda parte'];
    $('#combinedParts').replaceChildren(...(item.parts||[]).map((part,index)=>{
      const row=document.createElement('li');row.title=part;
      const missing=(item.missing||[]).includes(part.split(/[\\/]/).pop());row.classList.toggle('missing',missing);
      const label=document.createElement('span');label.className='combined-part-label';label.textContent=uiText(labels[index]||labels[1]);
      const file=document.createElement('span');file.className='combined-part-file';file.textContent=part.split(/[\\/]/).pop();
      const size=document.createElement('span');size.className='combined-part-size';size.textContent=missing?uiText('Falta'):combinedSize(item.sizes?.[index]);
      row.append(label,file,size);return row;
    }));
    $('#combinedEdit').onclick=()=>openCombined(item.id);
  }
}
// «Quitar» on the chosen model's card, beside «Cargar»: takes it off the list, whether it is a combined model or a
// single file. The files on disk always stay where they are; the server refuses while the model is in memory.
function syncForgetButton(){
  const actions=document.querySelector('#modelCard .model-card-actions');if(!actions)return;
  let button=$('#modelForget');
  if(!button){button=combinedIconButton('remove',uiText('Quitar'));button.id='modelForget';button.classList.add('model-forget');button.onclick=forgetSelectedModel;actions.insertBefore(button,$('#modelSummaryAction'));}
  button.hidden=!$('#model').value||!['llama','rust','strata'].includes(activeEngine);
}
async function forgetSelectedModel(){
  const id=$('#model').value;if(!id||refuseWhileBusy())return;
  const name=[...$('#model').options].find(option=>option.value===id)?.text||id;
  const item=combined.items.find(entry=>entry.model===id);
  const message=uiText(item?'Se quita de la lista. Tus dos archivos se quedan donde están.':'Se quita de la lista. El archivo se queda donde está y puedes volver a añadirlo cuando quieras.');
  if(!await valConfirm({title:uiText('¿Quitar este modelo de la lista?'),message:'«'+name+'» — '+message,confirm:uiText('Quitar'),danger:true}))return;
  try{
    await requestJSON('/api/harness/external/forget',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:id}),signal:AbortSignal.timeout(60000)});
    await loadModels();await refreshCombinedCard();note(uiText('Modelo quitado de la lista.'));
  }catch(error){note(uiText(error.message));}
}
// The list of models marks the combined ones, with the two files they are made of on hover.
let combinedResultsWatched=null;
function markCombinedOptions(){
  // The list is built after this file runs and again on each engine change: watch whichever list is there now.
  const results=$('#modelResults');
  if(results&&combinedResultsWatched!==results){combinedResultsWatched=results;new MutationObserver(markCombinedOptions).observe(results,{childList:true});}
  for(const row of document.querySelectorAll('#modelResults .model-option')){
    const matches=combined.items.filter(entry=>entry.model===row.dataset.id);
    const item=matches.find(entry=>!entry.missing?.length)||matches[0],name=row.querySelector('.model-option-name');
    if(!name)continue;
    let badge=name.querySelector('.combined-badge');
    if(item&&!badge){badge=document.createElement('span');badge.className='combined-badge';name.append(badge);}
    if(item){badge.textContent=uiText('Combinado');row.title=(item.parts||[]).map(part=>part.split(/[\\/]/).pop()).join('  +  ');}
    else badge?.remove();
  }
}
function setupCombinedModels(){
  if(!$('#combinePane'))return;
  $('#addModeFile').onclick=()=>setAddMode('file');
  $('#addModeCombine').onclick=()=>openCombined();
  $('#combineModel').onclick=()=>openCombined();
  const pickFile=$('#combinePickFile');if(pickFile)pickFile.onclick=()=>combinedPick();
  for(const [id,slot] of [['#combineMainPick','first'],['#combineSecondPick','second']]){
    const button=$(id);if(button)button.onclick=()=>combinedPick(slot);
  }
  // «+ Añadir modelo» always opens on a single file.
  $('#addModel').addEventListener('click',()=>setAddMode('file'));
  for(const select of [$('#combineMain'),$('#combineSecond')]){
    select.onchange=()=>{
      if(select.id==='combineMain')combinedDraw(select.value,$('#combineSecond').value);else{combinedSuggestName();combinedSummary();}
    };
  }
  $('#combineName').oninput=()=>{combined.named=!!$('#combineName').value.trim();combinedSummary();};
  $('#combineSave').onclick=combinedSave;
  $('#combineCancel').onclick=()=>$('#cancelAddModel').click();
  $('#combineNew').onclick=()=>{combined.editing='';combined.named=false;$('#combineName').value='';combinedDraw();$('#combineStatus').textContent='';};
  $('#model').addEventListener('change',()=>refreshCombinedCard(false));
  let combinedRefreshTimer=0;
  new MutationObserver(()=>{clearTimeout(combinedRefreshTimer);combinedRefreshTimer=setTimeout(()=>refreshCombinedCard(true),120);}).observe($('#model'),{childList:true});
  refreshCombinedCard(true);
}
setupCombinedModels();
