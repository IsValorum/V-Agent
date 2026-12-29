

function currentThinking(){return modelCatalog?.find(m=>m.id===$('#model').value)?.thinking||{mode:'fixed',choices:[],default:'default'};}
// Spanish base phrases go through uiText like the rest of the interface.
const THINK_LABELS=new Proxy({none:'Sin pensar',think:'Pensar',minimal:'Mínimo',low:'Bajo',medium:'Medio',high:'Alto',xhigh:'Muy alto',max:'Máximo',default:'Auto'},{get:(labels,key)=>typeof key==='string'&&labels[key]?uiText(labels[key]):undefined});
// A level is shown with the name the model's template gives it; only toggles and Auto use the phrases above.
function thinkLabel(value,info=currentThinking()){return info.labels?.[value]||THINK_LABELS[value]||value;}
function syncAgentControls(){
  if(!$('#thinkingMenu'))return;
  $('#scopeLabel').textContent=uiText(pcAccess.mode==='full_pc'?'Toda la PC':'Sandbox')+' · '+uiText(S.permissionMode==='ask'?'Preguntar':S.permissionMode==='auto'?'Confirmar cambios':'Automático');
  const info=currentThinking();if(!info.choices.includes(S.effort))S.effort=info.default;
  $('#responseBtnLabel').textContent=thinkLabel(S.effort,info);$('#responseBtn').setAttribute('aria-label',uiText('Pensamiento')+': '+$('#responseBtnLabel').textContent);$('#responseBtn').disabled=busy||!info.choices.length;
  const signature=JSON.stringify([info.choices,info.labels||{}]);if($('#effort').dataset.choices!==signature){$('#effort').replaceChildren(...(info.choices.length?info.choices:['default']).map(value=>{const option=document.createElement('option');option.value=value;option.textContent=thinkLabel(value,info);return option;}));$('#effort').dataset.choices=signature;}$('#effort').value=S.effort;
  const webSearchOn=!!effectiveFunc('search')&&!!effectiveFunc('visit');
  $('#searchToggle').setAttribute('aria-pressed',String(webSearchOn));$('#searchToggle').disabled=busy||engineBusy;
  const menu=$('#thinkingMenu');
  if(menu.matches(':popover-open')){for(const button of menu.children)button.setAttribute('aria-checked',String(button.dataset.value===S.effort));}
  else{menu.replaceChildren(...info.choices.map(value=>{const button=document.createElement('button');button.type='button';button.textContent=thinkLabel(value,info);button.dataset.value=value;button.setAttribute('role','menuitemradio');button.setAttribute('aria-checked',String(value===S.effort));button.onclick=()=>{S.effort=value;$('#effort').value=value;markCustomProfile();saveSettings();syncComposerLabels();window.VALMotion.hidePopover(menu);};return button;}));}
  for(const key of Object.keys(DEF_FUNCS)){
    const box=document.getElementById('f_'+key);if(!box)continue;
    const usable=modeAllowsFunc(key)&&funcAccessReady(key);
    box.checked=effectiveFunc(key);
    box.disabled=busy||engineBusy||!usable;
  }
  const learningBox=document.getElementById('f_learning');if(learningBox)learningBox.disabled=busy||engineBusy||!modeAllowsFunc('learning')||!extrasAccessReady();
  const browserUse=document.getElementById('browserAgentUse');if(browserUse)browserUse.disabled=busy||engineBusy||!modeAllowsFunc('browser');
  syncAgentModeSeat();
  if(typeof syncCapabilityPolicyUI==='function')syncCapabilityPolicyUI();
}
function bindAgentMenuKeyboard(menu){
  if(menu._keyboardBound)return;
  menu._keyboardBound=true;
  menu.addEventListener('keydown',event=>{
    const items=[...menu.querySelectorAll('button:not(:disabled),select:not(:disabled)')].filter(el=>!el.hidden);
    if(!items.length)return;
    if(event.key==='Escape'){
      event.preventDefault();event.stopPropagation();
      const anchor=menu._anchor;
      window.VALMotion.hidePopover(menu,()=>anchor?.focus?.({preventScroll:true}));
      return;
    }
    if(!['ArrowDown','ArrowUp','Home','End'].includes(event.key))return;
    event.preventDefault();
    const at=items.indexOf(document.activeElement);
    const next=event.key==='Home'?0:event.key==='End'?items.length-1:
      event.key==='ArrowDown'?(at<0?0:(at+1)%items.length):(at<0?items.length-1:(at-1+items.length)%items.length);
    items[next].focus({preventScroll:true});
  });
}
function showAgentMenu(menu,anchor){
  if(menu.id==='permissionMenu'&&agentModeKey()==='text')return;
  if(menu.matches(':popover-open')&&menu.dataset.motionClosing!=='true'){window.VALMotion.hidePopover(menu);return;}
  closeChatControls(false,true);for(const other of document.querySelectorAll('.agent-small-menu'))if(other!==menu&&other.matches(':popover-open'))window.VALMotion.hidePopover(other);
  menu._anchor=anchor;bindAgentMenuKeyboard(menu);
  if(menu.id==='permissionMenu'){for(const button of menu.querySelectorAll('[data-mode]'))button.setAttribute('aria-checked',String(button.dataset.mode===(S.permissionMode||'ask')));for(const button of menu.querySelectorAll('[data-scope]'))button.setAttribute('aria-checked',String(button.dataset.scope===pcAccess.mode));}
  window.VALMotion.showPopover(menu,()=>{
    // Position before WAAPI starts so the menu never flashes at (0,0) or with the wrong slide direction.
    const rect=anchor.getBoundingClientRect();menu.style.maxHeight='';menu.dataset.side='below';
    const below=innerHeight-rect.bottom-14,above=rect.top-14,natural=menu.scrollHeight+menu.offsetHeight-menu.clientHeight+2;
    const up=below<Math.min(natural,220)&&above>below;menu.dataset.side=up?'above':'below';
    const room=Math.max(160,up?above:below);menu.style.maxHeight=Math.min(natural,room)+'px';
    menu.style.left=Math.min(innerWidth-menu.offsetWidth-12,Math.max(12,rect.left))+'px';
    menu.style.top=(up?Math.max(8,rect.top-Math.min(natural,room)-6):rect.bottom+6)+'px';
  });
  anchor.setAttribute('aria-expanded','true');
  menu.querySelector('button,select')?.focus({preventScroll:true});
}
function setupAgentControls(){
  for(const id of ['thinkingMenu','permissionMenu']){const menu=document.createElement('div');menu.id=id;menu.className='agent-small-menu';menu.setAttribute('popover','manual');menu.setAttribute('role','menu');menu.addEventListener('toggle',()=>{const open=String(menu.matches(':popover-open'));const button=id==='thinkingMenu'?$('#responseBtn'):$('#scopeBtn');button.setAttribute('aria-expanded',open);if(id==='permissionMenu')document.getElementById('executionChangeAccess')?.setAttribute('aria-expanded',open);});document.body.append(menu);}
  const thought=$('#responseBtn');thought.removeAttribute('data-controls');thought.setAttribute('aria-controls','thinkingMenu');thought.onclick=()=>{syncAgentControls();showAgentMenu($('#thinkingMenu'),thought);};
  const permission=$('#permissionMenu');permission.innerHTML='<div class="mini">Acceso a archivos</div>';
  for(const [scope,label,detail] of [['sandbox','Sandbox','Solo el proyecto o la carpeta del chat.'],['full_pc','Toda la PC','Rutas accesibles con los permisos de tu usuario.']]){const button=document.createElement('button');button.type='button';button.dataset.scope=scope;button.setAttribute('role','menuitemradio');button.innerHTML='<strong></strong><small></small>';button.querySelector('strong').textContent=label;button.querySelector('small').textContent=detail;button.onclick=async()=>{if(refuseWhileBusy())return;$('#pcAccess').value=scope;await $('#pcAccess').onchange();syncAgentControls();for(const item of permission.querySelectorAll('[data-scope]'))item.setAttribute('aria-checked',String(item.dataset.scope===pcAccess.mode));};permission.append(button);}
  const openSandbox=document.createElement('button');openSandbox.type='button';openSandbox.id='permissionOpenSandbox';openSandbox.textContent=uiText('Abrir carpeta del Sandbox');openSandbox.onclick=()=>{window.VALMotion.hidePopover(permission);openConversationSandbox();};permission.append(openSandbox);
  const heading=document.createElement('div');heading.className='mini permission-heading';heading.textContent='Aprobaciones';permission.append(heading);
  const modes=[['ask','Preguntar siempre','Confirmar cada herramienta o acceso a Internet.'],['auto','Confirmar cambios','Lecturas automáticas; confirmar escrituras, ejecución y acciones desconocidas.'],['run','Automático','Ejecutar las herramientas activadas sin preguntar.']];
  for(const [mode,label,detail] of modes){const button=document.createElement('button');button.type='button';button.dataset.mode=mode;button.setAttribute('role','menuitemradio');button.innerHTML='<strong></strong><small></small>';button.querySelector('strong').textContent=label;button.querySelector('small').textContent=detail;button.onclick=()=>{S.permissionMode=mode;saveSettings();syncAgentControls();for(const item of permission.querySelectorAll('[data-mode]'))item.setAttribute('aria-checked',String(item.dataset.mode===mode));const conversation=typeof activeChatId==='function'?activeChatId():null;if(conversation&&typeof activeGeneration!=='undefined'&&activeGeneration)requestJSON('/api/harness/permission-mode',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({conversation_id:conversation,mode})}).catch(()=>{});};permission.append(button);}
  const hint=document.createElement('p');hint.className='mini';hint.textContent='El aislamiento de comandos se comprueba antes de usarse.';permission.append(hint);window.VALI18n?.observe(permission);
  const scope=$('#scopeBtn');scope.removeAttribute('data-controls');scope.setAttribute('aria-controls','permissionMenu');scope.onclick=()=>showAgentMenu(permission,scope);
  const search=document.createElement('button');search.type='button';search.id='searchToggle';search.className='composer-control icon-only';search.innerHTML='<svg class="ico-web" viewBox="0 0 24 24" aria-hidden="true"><g class="ico-globe"><circle class="ico-fill" cx="10.8" cy="10.8" r="7.1"/><path d="M17.5 10.1A7.1 7.1 0 1 0 10.1 17.8"/><path d="M3.8 10.8h13.7M10.8 3.7c-2.5 2.7-2.5 10.9 0 14.1M10.8 3.7c1.6 1.7 2.3 4.4 2.2 7.4"/></g><g class="ico-lens"><circle class="ico-fill" cx="16.5" cy="16.4" r="3.4"/><circle cx="16.5" cy="16.4" r="3.4"/><path d="m19.1 19 2.2 2.2"/></g></svg>';search.setAttribute('aria-label','Internet: buscar y leer páginas web');search.onclick=()=>{$('#s_ddg').checked=!(effectiveFunc('search')&&effectiveFunc('visit'));$('#s_ddg').onchange();syncAgentControls();};$('#mcpBtn').before(search);if(typeof bindComposerButtonDrag==='function')bindComposerButtonDrag(search);if(typeof applyComposerLayout==='function')applyComposerLayout();
  document.addEventListener('pointerdown',event=>{for(const id of ['thinkingMenu','permissionMenu']){const menu=$('#'+id);if(menu.matches(':popover-open')&&!event.target.closest('#'+id+',#responseBtn,#scopeBtn,#executionChangeAccess'))window.VALMotion.hidePopover(menu);}});
  document.addEventListener('keydown',event=>{if(event.key==='Escape')for(const id of ['thinkingMenu','permissionMenu']){const menu=$('#'+id);if(menu.matches(':popover-open')){const anchor=menu._anchor;window.VALMotion.hidePopover(menu,()=>anchor?.focus?.({preventScroll:true}));}}});
}
// In-app replacement for window.confirm: follows the palette, translates, and keeps focus on the
// safe choice. Resolves true only when the user presses the confirm button.
function valConfirm({title,message='',confirm='Aceptar',cancel='Cancelar',danger=false,input=null}={}){
  return new Promise(resolve=>{
    const dialog=document.createElement('dialog');dialog.className='val-confirm';
    const heading=document.createElement('h3');heading.textContent=uiText(title||'¿Continuar?');
    const body=document.createElement('p');body.textContent=uiText(message);body.hidden=!message;
    const actions=document.createElement('div');actions.className='val-confirm-actions';
    const no=document.createElement('button');no.type='button';no.className='soft-btn';no.textContent=uiText(cancel);
    const yes=document.createElement('button');yes.type='button';yes.className='soft-btn '+(danger?'danger':'primary');yes.textContent=uiText(confirm);
    let answered=false;const finish=value=>{if(answered)return;answered=true;resolve(value);dialog.close();dialog.remove();};
    // With `input`, the dialog asks for a line of text and resolves with it (false when cancelled or empty).
    let field=null;
    if(input){field=document.createElement('input');field.type='text';field.className='val-confirm-input';field.value=input.value||'';field.maxLength=input.maxLength||120;field.setAttribute('aria-label',uiText(input.label||title||''));
      field.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();yes.click();}});}
    no.onclick=()=>finish(false);yes.onclick=()=>finish(field?(field.value.trim()||false):true);
    dialog.addEventListener('cancel',event=>{event.preventDefault();finish(false);});
    dialog.addEventListener('click',event=>{if(event.target===dialog)finish(false);});
    actions.append(no,yes);dialog.append(heading,body,...(field?[field]:[]),actions);document.body.append(dialog);dialog.showModal();if(field){field.focus();field.select();}else no.focus();
  });
}
window.valConfirm=valConfirm;
function showToolApproval(event){
  // Plain language first (what and where), readable content second, raw call folded for experts.
  // Laid out as a card: an icon for the kind of tool, its name, the target as a chip, the content in a
  // framed preview, and "Deny" apart from the two ways to allow.
  const dialog=document.createElement('dialog');dialog.className='tool-approval tool-approval-card';
  const input=event.args&&typeof event.args==='object'?event.args:{};
  const target=String(input.path||input.url||input.query||input.destination||input.destino||input.source||input.desde||'');
  const tool=String(event.name||'').split('__').pop();
  const kind=/shell|console|command|exec/.test(tool)?'shell':/^fs_|file|write|edit|copy|delete|move/.test(tool)?'file':/web|browser|url|search|fetch/.test(tool)?'web':'tool';
  const icons={
    shell:'<path d="M4 6l5 5-5 5"/><path d="M12 18h8"/>',
    file:'<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/><path d="M9 14l2 2 4-4"/>',
    web:'<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
    tool:'<path d="M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z"/><path d="M9 12l2 2 4-4"/>'};
  const head=document.createElement('div');head.className='tool-approval-head';
  const badge=document.createElement('span');badge.className='tool-approval-icon';badge.dataset.kind=kind;
  badge.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true">'+icons[kind]+'</svg>';
  const titles=document.createElement('div');titles.className='tool-approval-titles';
  const title=document.createElement('h3');title.textContent=uiText('Autorizar herramienta');
  const name=document.createElement('strong');name.className='tool-approval-name';name.textContent=uiText(toolTitle(event));
  titles.append(title,name);head.append(badge,titles);
  const body=typeof input.content==='string'?input.content:typeof input.command==='string'?input.command:typeof input.new_text==='string'?input.new_text:'';
  const parts=[head];
  if(target){const chip=document.createElement('code');chip.className='tool-approval-target';chip.textContent=target;chip.title=target;parts.push(chip);}
  // A bare {path}/{url}/{query} is already in the chip; showing it again as JSON adds nothing.
  const onlyTarget=!body&&Object.keys(input).every(key=>['path','url','query'].includes(key));
  if(!onlyTarget){
    const preview=document.createElement('section');preview.className='tool-approval-preview';
    const label=document.createElement('div');label.className='tool-approval-label';
    label.textContent=uiText(typeof input.command==='string'?'Comando':body?'Contenido':'Parámetros');
    const args=document.createElement('pre');args.tabIndex=0;args.textContent=body||JSON.stringify(input,null,2);
    preview.append(label,args);parts.push(preview);
  }
  if(body){
    const raw=document.createElement('details');raw.className='tool-approval-raw';const rawSummary=document.createElement('summary');rawSummary.textContent=uiText('Detalles técnicos');const rawText=document.createElement('pre');rawText.textContent=event.name+'\n'+JSON.stringify(input,null,2);raw.append(rawSummary,rawText);parts.push(raw);
  }
  const actions=document.createElement('div');actions.className='tool-approval-actions';
  const status=document.createElement('p');status.className='tool-approval-status';status.setAttribute('role','status');
  let sent=false;
  const reply=async(allowed,remember=false)=>{if(sent)return;sent=true;for(const button of actions.querySelectorAll('button'))button.disabled=true;try{await requestJSON('/api/harness/approval',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:event.id,allowed,remember})});dialog.close();dialog.remove();event.onAnswered?.(allowed);}catch(error){if(activeGeneration?.controller.signal.aborted||error.status===400){try{dialog.close();}catch{}dialog.remove();return;}sent=false;status.textContent=error.message;for(const button of actions.querySelectorAll('button'))button.disabled=false;}};
  const choices=[['Denegar',false,false],...(event.rememberable?[['Permitir siempre en este chat',true,true]]:[]),['Permitir una vez',true,false]];
  for(const [label,allowed,remember] of choices){const button=document.createElement('button');button.type='button';button.textContent=uiText(label);if(remember)button.title=uiText('No volverá a preguntar por esta herramienta en esta conversación hasta que cierres V-Agent.');button.className='soft-btn'+(label==='Permitir una vez'?' primary':label==='Denegar'?' tool-approval-deny':'');button.onclick=()=>reply(allowed,remember);actions.append(button);}
  const close=document.createElement('button');close.type='button';close.className='soft-btn';close.textContent=uiText('Cerrar');close.onclick=()=>{try{dialog.close();}catch{}dialog.remove();};actions.append(close);
  dialog.append(...parts,status,actions);dialog.addEventListener('cancel',e=>{e.preventDefault();reply(false);});activeGeneration?.controller.signal.addEventListener('abort',()=>dialog.remove(),{once:true});document.body.append(dialog);dialog.tabIndex=-1;dialog.showModal();
  // The card itself takes the focus: no button looks pressed on arrival, and Tab reaches each in order.
  dialog.focus({preventScroll:true});window.VALI18n?.observe(dialog);
}

// The agent asks something it cannot decide alone; the turn waits for this answer. One or several
// questions share one clean dialog: numbered choices, optional detail, recommended tag, free text and
// explicit navigation. Closing the dialog never abandons the pending turn silently.
function showAgentQuestion(event){
  const raw=(Array.isArray(event.questions)&&event.questions.length)
    ?event.questions
    :[{question:String(event.question||''),options:event.options||[],multi:event.multi===true}];
  const questions=raw.map(item=>{
    const q=item&&typeof item==='object'?item:{question:String(item||'')};
    const options=(Array.isArray(q.options)?q.options:[]).map(option=>{
      const source=option&&typeof option==='object'?option:{label:option,detail:'',recommended:false};
      const label=String(source.label??source.text??option??'').replace(/\s*\((Recommended|Recomendado)\)\s*$/i,'').trim();
      return {label,detail:String(source.detail||''),recommended:source.recommended===true};
    }).filter(option=>option.label).slice(0,4);
    return {question:String(q.question||''),options,multi:q.multi===true};
  }).filter(q=>q.question);
  if(!questions.length)questions.push({question:'',options:[],multi:false});
  const selected=questions.map(()=>[]);
  const freeText=questions.map(()=>'');
  let index=0,sent=false,freeInput=null;

  const dialog=document.createElement('dialog');dialog.className='tool-approval agent-question';
  const head=document.createElement('header');head.className='agent-question-head';
  const title=document.createElement('h3');title.textContent=uiText('El agente necesita tu respuesta');
  const nav=document.createElement('div');nav.className='agent-question-nav';
  const back=document.createElement('button');back.type='button';back.className='icon-btn agent-question-back';
  back.textContent='‹';back.title=uiText('Pregunta anterior');back.setAttribute('aria-label',uiText('Pregunta anterior'));
  const counter=document.createElement('span');counter.className='agent-question-counter';counter.setAttribute('aria-live','polite');
  const forward=document.createElement('button');forward.type='button';forward.className='icon-btn agent-question-next';
  forward.textContent='›';forward.title=uiText('Pregunta siguiente');forward.setAttribute('aria-label',uiText('Pregunta siguiente'));
  nav.append(back,counter,forward);head.append(title,nav);
  const body=document.createElement('div');body.className='agent-question-body';
  const status=document.createElement('p');status.className='mini agent-question-status';status.setAttribute('role','status');
  const actions=document.createElement('div');actions.className='agent-question-actions';
  const decide=document.createElement('button');decide.type='button';decide.className='soft-btn agent-question-decide';
  decide.textContent=uiText('Que decida el agente');
  decide.title=uiText('El agente seguirá con su mejor criterio y te dirá qué supuso.');
  decide.onclick=()=>reply(true);
  const send=document.createElement('button');send.type='button';send.className='soft-btn primary agent-question-send';
  actions.append(decide,send);

  const answerFor=(i)=>{
    const ft=freeText[i].trim().replace(/\s+/g,' ');
    if(questions[i].multi){
      const parts=selected[i].slice();
      if(ft&&!parts.includes(ft))parts.push(ft);
      return parts.join(' · ');
    }
    return ft||selected[i][0]||'';
  };
  const syncNav=()=>{
    const many=questions.length>1;
    nav.hidden=!many;counter.hidden=!many;
    counter.textContent=(index+1)+' / '+questions.length;
    back.disabled=index===0;forward.disabled=index>=questions.length-1;
    send.textContent=many&&index<questions.length-1?uiText('Siguiente'):uiText('Enviar respuesta');
  };
  const render=()=>{
    const q=questions[index];
    body.textContent='';
    const text=document.createElement('p');text.className='agent-question-text';text.textContent=q.question;
    body.append(text);
    let list=null;
    if(q.options.length){
      list=document.createElement('div');list.className='agent-question-options';
      list.setAttribute('role',q.multi?'group':'radiogroup');
      list.setAttribute('aria-label',q.question);
      q.options.forEach((option,i)=>{
        const button=document.createElement('button');button.type='button';
        button.className='agent-question-option';button.dataset.choice=option.label;
        button.setAttribute('role',q.multi?'checkbox':'radio');
        const badge=document.createElement('span');badge.className='agent-question-number';badge.textContent=String(i+1);
        const main=document.createElement('span');main.className='agent-question-option-main';
        const row=document.createElement('span');row.className='agent-question-option-row';
        const name=document.createElement('span');name.className='agent-question-option-label';name.textContent=option.label;
        row.append(name);
        if(option.recommended){const tag=document.createElement('span');tag.className='agent-question-recommended';tag.textContent=uiText('Recomendada');row.append(tag);}
        main.append(row);
        if(option.detail){const help=document.createElement('span');help.className='agent-question-option-detail';help.textContent=option.detail;main.append(help);}
        button.append(badge,main);
        button.onclick=()=>{
          if(q.multi){
            const at=selected[index].indexOf(option.label);
            if(at>=0)selected[index].splice(at,1);else selected[index].push(option.label);
          }else{
            selected[index]=[option.label];
            freeText[index]='';
            if(freeInput)freeInput.value='';
          }
          syncOptions();
          status.textContent='';
        };
        list.append(button);
      });
      body.append(list);
    }
    freeInput=document.createElement('textarea');freeInput.className='agent-question-answer';freeInput.rows=2;freeInput.maxLength=4000;
    freeInput.value=freeText[index];
    freeInput.placeholder=uiText('Escribe tu propia respuesta…');freeInput.setAttribute('aria-label',uiText('Tu respuesta'));
    freeInput.addEventListener('input',()=>{freeText[index]=freeInput.value;status.textContent='';});
    freeInput.addEventListener('keydown',e=>{if(e.key==='Enter'&&(e.ctrlKey||e.metaKey)){e.preventDefault();reply(false);}});
    body.append(freeInput);
    function syncOptions(){
      if(!list)return;
      for(const button of list.querySelectorAll('.agent-question-option')){
        const chosen=selected[index].includes(button.dataset.choice);
        button.classList.toggle('is-chosen',chosen);
        button.setAttribute('aria-checked',chosen?'true':'false');
      }
    }
    syncOptions();syncNav();
    const chosenButton=list?.querySelector('.agent-question-option[aria-checked=true]')||list?.querySelector('.agent-question-option');
    (chosenButton||freeInput).focus();
  };
  const goTo=next=>{if(next>=0&&next<questions.length){index=next;render();}};
  back.onclick=()=>goTo(index-1);
  forward.onclick=()=>goTo(index+1);
  send.onclick=()=>{if(questions.length>1&&index<questions.length-1)goTo(index+1);else reply(false);};

  const reply=async(skip=false)=>{
    if(sent)return;
    if(!skip){
      const missing=questions.findIndex((q,i)=>!answerFor(i).trim());
      if(missing>=0){
        const message=questions[missing].options.length
          ?uiText('Elige una opción o escribe tu respuesta.')
          :uiText('Escribe una respuesta o deja que decida el agente.');
        index=missing;render();status.textContent=message;return;
      }
    }
    const lines=questions.map((q,i)=>answerFor(i).trim());
    const answer=questions.length>1?lines.map((line,i)=>(i+1)+'. '+line).join('\n'):(lines[0]||'');
    sent=true;
    for(const button of dialog.querySelectorAll('button'))button.disabled=true;
    if(freeInput)freeInput.disabled=true;
    try{
      await requestJSON('/api/harness/question',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:event.id,answer:skip?null:answer,skip})});
      try{dialog.close();}catch{}dialog.remove();
    }catch(error){
      if(activeGeneration?.controller.signal.aborted||/no longer waiting/i.test(String(error?.message||''))){try{dialog.close();}catch{}dialog.remove();return;}
      sent=false;
      for(const button of dialog.querySelectorAll('button'))button.disabled=false;
      if(freeInput)freeInput.disabled=false;
      syncNav();status.textContent=error.message;
    }
  };

  dialog.append(head,body,status,actions);
  dialog.addEventListener('cancel',e=>{e.preventDefault();reply(true);});
  activeGeneration?.controller.signal.addEventListener('abort',()=>{try{dialog.close();}catch{}dialog.remove();},{once:true});
  document.body.append(dialog);dialog.showModal();window.VALI18n?.observe(dialog);
  render();
  return dialog;
}

window.dismissAgentDialogs=()=>{for(const dialog of document.querySelectorAll('dialog.tool-approval-card,dialog.agent-question')){try{if(dialog.open)dialog.close();}catch{}dialog.remove();}};
window.showAgentQuestion=showAgentQuestion;
