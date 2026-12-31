

const AGENT_MODES={
  text:{name:'Chat',short:'Chat',desc:'Conversación con búsqueda web opcional (botón del mundo) y archivos adjuntos. Sin carpeta de trabajo, permisos ni otras herramientas.'},
  light:{name:'Agente ligero',short:'Ligero',desc:'Herramientas esenciales, plan opcional, comandos y consola. El acceso y las aprobaciones se eligen por separado.'},
  balanced:{name:'Agente estándar',short:'Estándar',desc:'Punto intermedio: añade navegador, HTTP/API, descargas, Hugging Face, plan y subagentes opcionales. El acceso y las aprobaciones se eligen por separado.'},
  advanced:{name:'Agente completo',short:'Completo',desc:'Todas las herramientas normales y de planificación activadas por defecto, incluidas consola, navegador, control del equipo, administrador, subagentes y tareas programadas. Memoria, skills, historial y aprendizaje siguen opcionales. El acceso y las aprobaciones se eligen por separado.'}
};
const AGENT_MODE_ORDER=['text','light','balanced','advanced'];
function agentModeKey(){return AGENT_MODES[S.agentProfile]?S.agentProfile:'balanced';}
function syncFunctionControls(){
  for(const key of Object.keys(DEF_FUNCS)){const box=document.getElementById('f_'+key);if(box)box.checked=effectiveFunc(key);}
  const learning=document.getElementById('f_learning');if(learning)learning.checked=effectiveFunc('learning');
  const generalLearning=document.getElementById('autoLearning');if(generalLearning){generalLearning.checked=effectiveFunc('learning');generalLearning.disabled=!modeAllowsFunc('learning')||!extrasAccessReady();}
  const dock=document.getElementById('browserAgentUse');if(dock)dock.checked=!!S.functions.browser&&modeAllowsFunc('browser');
  const search=document.getElementById('s_ddg');if(search){const count=['search','visit'].filter(key=>effectiveFunc(key)).length;search.checked=count===2;search.indeterminate=count===1;}
  const pc=document.getElementById('s_pc');if(pc){const keys=['files','shell'].filter(key=>funcAccessReady(key));const count=keys.filter(key=>effectiveFunc(key)).length;pc.checked=keys.length>0&&count===keys.length;pc.indeterminate=count>0&&count<keys.length;}
  if(typeof syncCapabilityPolicyUI==='function')syncCapabilityPolicyUI();
}
function syncAgentModeSeat(){
  const key=agentModeKey(),meta=AGENT_MODES[key],button=document.getElementById('agentModeBtn');
  if(button){const label=document.getElementById('agentModeLabel');if(label)label.textContent=uiText(meta.name);button.dataset.mode=key;button.title=uiText(meta.desc);button.disabled=!!busy;button.setAttribute('aria-label',uiText('Modo del agente')+': '+uiText(meta.name)+'. '+uiText('Cambiar modo'));}
  const menu=document.getElementById('agentModeMenu');
  if(menu)for(const item of menu.querySelectorAll('[data-mode]'))item.setAttribute('aria-checked',String(item.dataset.mode===key));
  const select=document.getElementById('agentProfile');if(select&&select.value!==key){select.value=key;select.dispatchEvent(new Event('val-profile-restored'));}
  for(const option of document.querySelectorAll('#agentModeSegments button')){option.setAttribute('aria-pressed',String(option.dataset.agentMode===key));option.disabled=!!busy;}
  // Chat mode works with no folder, no access level and no tools but web search: those controls are locked
  // (and their menus closed) so the globe button is the only switch left, with the reason in their title.
  const chat=key==='text';
  for(const id of ['openToolsMenu','openProjectMenu']){const item=document.getElementById(id);if(item){item.disabled=chat;item.classList.toggle('locked-by-mode',chat);}}
  for(const id of ['projectBtn','scopeBtn','mcpBtn']){
    const control=document.getElementById(id);if(!control)continue;
    control.disabled=chat;control.classList.toggle('locked-by-mode',chat);
    if(chat){if(!control.dataset.modeTitle)control.dataset.savedTitle=control.title||'';control.dataset.modeTitle='1';control.title=uiText('Modo Chat: sin carpeta de trabajo, permisos ni otras herramientas.');control.setAttribute('aria-disabled','true');}
    else if(control.dataset.modeTitle){control.title=control.dataset.savedTitle||'';delete control.dataset.modeTitle;delete control.dataset.savedTitle;control.removeAttribute('aria-disabled');}
  }
  const access=document.getElementById('executionChangeAccess');
  if(access){access.disabled=chat;access.classList.toggle('locked-by-mode',chat);}
  if(chat){
    for(const id of ['permissionMenu']){const menu=document.getElementById(id);if(menu?.matches?.(':popover-open'))window.VALMotion?.hidePopover(menu);}
    if(document.getElementById('scopeBtn')?.getAttribute('aria-expanded')==='true'||document.getElementById('mcpBtn')?.getAttribute('aria-expanded')==='true')window.closeChatControls?.(false,true);
  }
}
// The warning appears every time the Complete mode is chosen, unless the user asked not to see it
// again: "No mostrar más en esta sesión" lasts until the window is closed (sessionStorage); "No volver
// a mostrar" lasts on this device until it is re-enabled in Settings → General (localStorage).
const AGENT_MODE_WARNING_SESSION='valAgentModeWarningSession';
const AGENT_MODE_WARNING_FOREVER='valAgentModeWarningHidden';
function markAgentModeWarning(hiddenSession,hiddenForever){
  try{if(hiddenSession)sessionStorage.setItem(AGENT_MODE_WARNING_SESSION,'1');}catch{}
  try{if(hiddenForever)localStorage.setItem(AGENT_MODE_WARNING_FOREVER,'1');}catch{}
}
function agentModeWarningHidden(){
  let session=false,forever=false;
  try{session=sessionStorage.getItem(AGENT_MODE_WARNING_SESSION)==='1';}catch{}
  try{forever=localStorage.getItem(AGENT_MODE_WARNING_FOREVER)==='1';}catch{}
  return {session,forever};
}
function showAgentModeWarning(){
  return new Promise(resolve=>{
    // Both boxes unchecked by default, so the warning keeps appearing until the user opts out.
    const dialog=document.createElement('dialog');dialog.id='agentModeWarning';dialog.className='tool-approval agent-mode-warning';
    dialog.innerHTML='<h3>Activar Agente completo</h3><p>Activa todas las herramientas normales y de planificación, incluidas consola, navegador, control del equipo, administrador, subagentes y tareas programadas. Memoria, skills, historial y aprendizaje siguen opcionales y el alcance y las aprobaciones no cambian.</p><p class="mini">Control del equipo, consola y administrador requieren «Toda la PC». Esta ventana es el aviso de seguridad del modo: al usar administrador, V-Agent eleva su ayudante según la política de UAC de Windows (si Windows eleva sin preguntar no aparece ningún UAC; si pide UAC, solo una vez por sesión). Al salir de Completo se detiene el ayudante elevado.</p><label class="agent-mode-choice"><input type="checkbox" data-no-session> No mostrar más en esta sesión</label><label class="agent-mode-choice"><input type="checkbox" data-no-forever> No volver a mostrar</label><div><button type="button" data-cancel>Cancelar</button><button type="button" class="danger" data-confirm>Activar de todos modos</button></div>';
    const finish=value=>{
      // The opt-out only counts when the user confirms: Cancelar (or Escape) must not silence a later warning.
      if(value==='activate')markAgentModeWarning(dialog.querySelector('[data-no-session]').checked,dialog.querySelector('[data-no-forever]').checked);
      if(!dialog.open&&!dialog.isConnected)return;if(dialog.open)dialog.close();dialog.remove();resolve(value==='activate');
    };
    dialog.querySelector('[data-cancel]').onclick=()=>finish('cancel');
    dialog.querySelector('[data-confirm]').onclick=()=>finish('activate');
    dialog.oncancel=event=>{event.preventDefault();finish('cancel');};
    document.body.append(dialog);window.VALI18n?.observe(dialog);dialog.showModal();dialog.querySelector('[data-cancel]').focus();
  });
}
async function setAgentMode(key,options={}){
  // A model loading does not block a mode change: the mode only shapes the next message (read per request).
  const resetModeChoice=()=>{
    try{if(typeof syncAgentModeSeat==='function')syncAgentModeSeat();}catch{}
    try{if(typeof window!=='undefined'&&window.VALSegmented?.scan)window.VALSegmented.scan();}catch{}
  };
  if(!AGENT_MODES[key]||busy||setAgentMode.saving){if(AGENT_MODES[key])resetModeChoice();return false;}
  setAgentMode.saving=true;
  try{
    // The warning is skipped only while an opt-out from a previous confirmation is active: "this session"
    // (until the window closes) or "never again" (until re-enabled in Settings → General).
    let skipWarning=false;
    if(key==='advanced'&&!options.silent){const hideWarning=agentModeWarningHidden();skipWarning=hideWarning.session||hideWarning.forever;}
    if(key==='advanced'&&!options.silent&&!skipWarning&&!await showAgentModeWarning()){resetModeChoice();return false;}
    // Save first: a failed request must not leave the UI saying a mode was saved when a reload
    // will restore the previous one. While this is in flight other mode clicks are ignored.
    try{await requestJSON('/api/harness/preferences',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({agent_profile:key})});}
    catch(error){note(error.message);resetModeChoice();return false;}
    const previous=currentAgentMode();
    if(key!==previous)switchModeTools(previous,key);
    S.agentProfile=key;
    saveSettings();syncFunctionControls();syncServerSwitches();syncAgentControls();syncAgentModeSeat();
    try{if(typeof window!=='undefined'&&window.VALSegmented?.scan)window.VALSegmented.scan();}catch{}
    if(typeof syncAccessControls==='function')syncAccessControls();
    if(typeof updateControls==='function')updateControls();   // shell/console switches follow the new mode at once
    toolCostRequestKey='';if(typeof consultarToolCost==='function')consultarToolCost();
    if(key!=='advanced'){
      requestJSON('/api/harness/admin/stop',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}',signal:AbortSignal.timeout(10000)}).catch(()=>{});
    }
    return true;
  } finally {
    setAgentMode.saving=false;
  }
}
function setupAgentModeSeat(){
  if(document.getElementById('agentModeBtn'))return;
  const strip=document.querySelector('.project-strip');if(!strip)return;
  const button=document.createElement('button');button.id='agentModeBtn';button.type='button';button.className='composer-control agent-mode-seat';
  button.setAttribute('aria-haspopup','menu');button.setAttribute('aria-expanded','false');
  button.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 4 7v5c0 5 8 9 8 9s8-4 8-9V7l-8-4Z"/><path d="M9 12h6M12 9v6"/></svg><span id="agentModeLabel">Agente estándar</span><span class="control-chevron" aria-hidden="true">⌄</span>';
  strip.append(button);
  const segments=document.createElement('div');segments.id='agentModeSegments';segments.setAttribute('role','group');segments.setAttribute('aria-label','Modo del agente');
  for(const key of AGENT_MODE_ORDER){const option=document.createElement('button');option.type='button';option.dataset.agentMode=key;option.textContent=uiText(AGENT_MODES[key].short);option.dataset.modeDescription=uiText(AGENT_MODES[key].desc);option.setAttribute('aria-label',uiText(AGENT_MODES[key].name));option.onclick=()=>setAgentMode(key);segments.append(option);}
  strip.append(segments);button.hidden=true;window.VALI18n?.observe(segments);
  syncAgentModeSeat();window.VALSegmented?.scan();   // drawn with its chosen mode and pill from the first frame
  const tip=document.createElement('div');tip.id='agentModeTooltip';tip.setAttribute('role','tooltip');tip.setAttribute('popover','manual');document.body.append(tip);
  let tipAnchor=null,activeTitleEl=null,activeTitleText='',activeLeaveEl=null,activeBlurEl=null;
  const tooltipsEnabled=()=>{try{return localStorage.getItem('valShowTooltips')!=='0';}catch{return true;}};
  const restoreNativeTitle=()=>{if(activeTitleEl){if(activeTitleText&&!activeTitleEl.hasAttribute('title'))activeTitleEl.setAttribute('title',activeTitleText);activeTitleEl=null;activeTitleText='';}};
  const dismissTip=()=>{
    restoreNativeTitle();
    if(activeLeaveEl){activeLeaveEl.removeEventListener('pointerleave',dismissTip);activeLeaveEl=null;}
    if(activeBlurEl){activeBlurEl.removeEventListener('blur',dismissTip);activeBlurEl=null;}
    if(tipAnchor){tipAnchor.removeAttribute('aria-describedby');tipAnchor=null;}
    if(tip.matches(':popover-open')){if(window.VALMotion)window.VALMotion.hidePopover(tip,()=>{},true);else tip.hidePopover();}
  };
  const showTip=(anchor,text,{compact=false,center=false}={})=>{
    if(!text||!tooltipsEnabled())return;
    if(segments.classList.contains('seg-dragging'))return;
    if(activeTitleEl&&activeTitleEl!==anchor)restoreNativeTitle();
    tipAnchor=anchor;tip.dataset.compact=compact?'true':'false';tip.textContent=text;
    anchor.setAttribute('aria-describedby',tip.id);
    const placeTip=()=>{
      const z=window.__valCssZoom||1,r=anchor.getBoundingClientRect(),vw=innerWidth/z,vh=innerHeight/z,rLeft=r.left/z,rWidth=r.width/z,rTop=r.top/z,rBottom=r.bottom/z;
      const desiredLeft=(center&&rWidth<=220)?(rLeft+rWidth/2-tip.offsetWidth/2):rLeft;
      tip.style.left=Math.max(10,Math.min(vw-tip.offsetWidth-10,desiredLeft))+'px';
      const aboveTop=rTop-tip.offsetHeight-(compact?8:10);
      const top=aboveTop>=10?aboveTop:Math.min(vh-tip.offsetHeight-10,rBottom+(compact?8:10));
      tip.style.top=Math.max(10,top)+'px';
    };
    if(window.VALMotion)window.VALMotion.showPopover(tip,placeTip);else{tip.showPopover();placeTip();}
  };
  for(const option of segments.children){option.addEventListener('pointerenter',()=>showTip(option,uiText(option.dataset.modeDescription)));option.addEventListener('focus',()=>showTip(option,uiText(option.dataset.modeDescription)));option.addEventListener('pointerleave',dismissTip);option.addEventListener('blur',dismissTip);option.addEventListener('pointerdown',dismissTip);option.addEventListener('click',dismissTip);}
  const searchBtn=document.getElementById('searchToggle');
  if(searchBtn&&!searchBtn.dataset.tipBound){
    searchBtn.dataset.tipBound='1';
    const showSearchTip=()=>showTip(searchBtn,uiText(searchBtn.getAttribute('aria-pressed')==='true'?'Búsqueda web activada':'Búsqueda web desactivada'),{compact:true,center:true});
    searchBtn.addEventListener('pointerenter',showSearchTip);searchBtn.addEventListener('focus',showSearchTip);searchBtn.addEventListener('pointerleave',dismissTip);searchBtn.addEventListener('blur',dismissTip);
  }
  // Route ALL native [title] tooltips and icon-only [aria-label] controls through the themed tooltip popover so none fall back to unstyled browser/OS boxes.
  const tipTarget=target=>{
    if(!target||typeof target.closest!=='function')return null;
    if(target.closest('option, optgroup, iframe, .help-trigger'))return null;
    const hit=target.closest('[title], button[aria-label]');
    if(!hit||hit.closest('#agentModeSegments')||hit.dataset.tipBound)return null;
    if(hit.getAttribute('title'))return {el:hit,kind:'title'};
    if(hit.tagName==='BUTTON'&&hit.getAttribute('aria-label')&&!hit.innerText.trim())return {el:hit,kind:'aria'};
    const outer=hit.parentElement?.closest?.('[title]');
    if(outer&&outer.getAttribute('title')&&!outer.closest('#agentModeSegments')&&!outer.dataset.tipBound)return {el:outer,kind:'title'};
    return null;
  };
  const showTargetTip=found=>{
    const {el,kind}=found;
    if(el===tipAnchor)return;
    if(kind==='title'){
      const rawTitle=el.getAttribute('title');if(!rawTitle)return;
      if(activeTitleEl!==el){restoreNativeTitle();activeTitleEl=el;activeTitleText=rawTitle;el.removeAttribute('title');}
      const isLiteral=/^[A-Za-z]:[\\/]|^https?:\/\//i.test(rawTitle);
      const text=isLiteral?rawTitle:uiText(rawTitle);
      const compact=text.length<=36&&!text.includes('\n');
      showTip(el,text,{compact,center:true});
    }else{
      showTip(el,uiText(el.getAttribute('aria-label')),{compact:true,center:true});
    }
  };
  document.addEventListener('pointerover',event=>{
    if(!tooltipsEnabled()){
      const titled=event.target?.closest?.('[title]');
      if(titled&&titled.getAttribute('title')){
        if(activeTitleEl!==titled){restoreNativeTitle();activeTitleEl=titled;activeTitleText=titled.getAttribute('title');titled.removeAttribute('title');}
        if(activeLeaveEl&&activeLeaveEl!==titled)activeLeaveEl.removeEventListener('pointerleave',dismissTip);
        activeLeaveEl=titled;activeLeaveEl.addEventListener('pointerleave',dismissTip,{once:true});
      }
      return;
    }
    const found=tipTarget(event.target);if(!found)return;showTargetTip(found);if(activeLeaveEl&&activeLeaveEl!==found.el)activeLeaveEl.removeEventListener('pointerleave',dismissTip);activeLeaveEl=found.el;activeLeaveEl.addEventListener('pointerleave',dismissTip,{once:true});
  });
  document.addEventListener('focusin',event=>{if(!tooltipsEnabled())return;const found=tipTarget(event.target);if(found&&found.el.matches(':focus-visible')){showTargetTip(found);if(activeBlurEl&&activeBlurEl!==found.el)activeBlurEl.removeEventListener('blur',dismissTip);activeBlurEl=found.el;activeBlurEl.addEventListener('blur',dismissTip,{once:true});}});
  window.addEventListener('val:tooltips-change',()=>{if(!tooltipsEnabled())dismissTip();});
  addEventListener('resize',dismissTip);document.addEventListener('scroll',dismissTip,{capture:true,passive:true});document.addEventListener('pointerdown',e=>{if(!e.target.closest?.('#searchToggle,#agentModeSegments button'))dismissTip();});document.addEventListener('keydown',e=>{if(e.key==='Escape')dismissTip();});

  const menu=document.createElement('div');menu.id='agentModeMenu';menu.className='agent-small-menu agent-mode-menu';menu.setAttribute('popover','manual');menu.setAttribute('role','menu');menu.setAttribute('aria-label',uiText('Modo del agente'));
  for(const key of AGENT_MODE_ORDER){
    const meta=AGENT_MODES[key],item=document.createElement('button');item.type='button';item.dataset.mode=key;item.setAttribute('role','menuitemradio');
    const strong=document.createElement('strong');strong.textContent=uiText(meta.name);const small=document.createElement('small');small.textContent=uiText(meta.desc);const check=document.createElement('span');check.className='mode-check';check.setAttribute('aria-hidden','true');check.textContent='✓';
    item.append(strong,check,small);
    item.onclick=async()=>{const changed=await setAgentMode(key);if(changed&&menu.matches(':popover-open'))window.VALMotion.hidePopover(menu);};
    menu.append(item);
  }
  document.body.append(menu);
  button.onclick=()=>{
    if(menu.matches(':popover-open')&&menu.dataset.motionClosing!=='true'){window.VALMotion.hidePopover(menu);return;}
    closeChatControls(false,true);showAgentMenu(menu,button);
  };
  document.addEventListener('pointerdown',event=>{if(menu.matches(':popover-open')&&!event.target.closest('#agentModeMenu,#agentModeBtn'))window.VALMotion.hidePopover(menu);});
  document.addEventListener('keydown',event=>{if(event.key==='Escape'&&menu.matches(':popover-open')){const anchor=menu._anchor;window.VALMotion.hidePopover(menu,()=>anchor?.focus?.({preventScroll:true}));}});
  syncAgentModeSeat();
}
