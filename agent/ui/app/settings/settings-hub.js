/* Settings own application preferences; the side inspector owns per-model controls. */
let settingsCategory='general',lastHardwareState=null,uiPreferences={language:'es'};
function uiText(text){return window.VALI18n?.t(text)||text;}
// Core texts made of facts and phrases joined by " · " (GPU name, driver, a recommendation): each
// part is translated on its own; a number inside a phrase is kept ("…driver {n} or newer").
function uiParts(text){
  return String(text||'').split(' · ').map(part=>{
    const whole=uiText(part);if(whole!==part)return whole;
    const numbers=part.match(/\d+(?:[.,]\d+)?/g);if(!numbers)return part;
    const pattern=part.replace(/\d+(?:[.,]\d+)?/g,'{n}'),translated=uiText(pattern);
    if(translated===pattern)return part;let i=0;return translated.replace(/\{n\}/g,()=>numbers[i++]??'');
  }).join(' · ');
}
function uiNumber(value){return Number(value).toLocaleString(window.VALI18n?.locale||undefined);}
function uiDecimal(value,digits=1){return Number(value).toLocaleString(window.VALI18n?.locale||undefined,{minimumFractionDigits:digits,maximumFractionDigits:digits});}
function setupSettingsHub(){
  const drawer=$('#drawer'),body=$('#drawer .drawer-body'),appearance=$('#settings-appearance');
  const layout=$('#settings-layout'),history=$('#settings-history');
  appearance.querySelector('[role=tablist]')?.remove();
  for(const panel of [$('#settings-look'),layout,history]){panel.hidden=false;panel.removeAttribute('role');panel.removeAttribute('aria-labelledby');}
  drawer.querySelector('h2').textContent='Configuración';
  const navigation=document.createElement('nav');navigation.className='settings-navigation';navigation.setAttribute('aria-label','Configuración');
  navigation.innerHTML='<input id="settingsSearch" type="search" placeholder="Buscar ajustes…" aria-label="Buscar ajustes…"><div id="settingsNav" role="tablist" aria-orientation="vertical"></div>';
  drawer.insertBefore(navigation,body);
  const general=document.createElement('section');general.id='settings-general';general.className='settings-page';
  general.innerHTML='<h3>General</h3><div class="setting-row"><label for="uiLanguage">Idioma de la interfaz</label><select id="uiLanguage" aria-label="Seleccionar idioma"><option value="es">Español</option><option value="en">English</option><option value="pt">Português</option><option value="fr">Français</option><option value="de">Deutsch</option><option value="ja">日本語</option><option value="zh">简体中文</option><option value="ko">한국어</option><option value="hi">हिन्दी</option><option value="id">Bahasa Indonesia</option><option value="vi">Tiếng Việt</option><option value="th">ไทย</option><option value="tr">Türkçe</option><option value="ar">العربية</option></select></div><p id="languageSaveState" class="mini" role="status">Guardado en este equipo</p><label class="chk"><input id="notifyOnDone" type="checkbox" checked> Avisar al terminar una respuesta en segundo plano</label><label class="chk"><input id="smoothStream" type="checkbox" checked> Texto suave al generar</label><label class="chk"><input id="showTooltips" type="checkbox" checked> Mostrar viñetas de ayuda</label><label class="chk"><input id="autoLearning" type="checkbox"> Aprendizaje continuo</label><label class="chk"><input id="showAgentFullWarning" type="checkbox" checked> Mostrar el aviso al activar Agente completo</label><p class="mini">Con Aprendizaje continuo activado, el asistente guarda por su cuenta lo que conviene recordar: hechos y preferencias duraderas en su memoria y procedimientos reutilizables como skills. Está desactivado por defecto y puedes activarlo o desactivarlo aquí o en la ventana Herramientas; según tu modo de acceso, puede pedirte permiso antes de guardar. Las tareas programadas nunca escriben memoria ni skills.</p><div class="settings-data settings-instructions" id="instructionsBox"><h4>Instrucciones permanentes (AGENTS.md)</h4><p class="mini">Se aplican a todos tus chats. Si un proyecto tiene su propio archivo AGENTS.md, también se carga automáticamente.</p><textarea id="globalInstructions" rows="4" placeholder="Por ejemplo: responde de forma concisa, usa Python 3.12…" aria-label="Instrucciones permanentes" data-ui-aria="Instrucciones permanentes"></textarea><div class="instructions-actions"><button id="saveGlobalInstructions" type="button">Guardar instrucciones</button><span id="instructionsSaveState" class="mini" role="status"></span></div><p id="projectInstructionsHint" class="mini" hidden></p></div><div class="settings-data settings-instructions" id="memoryBox"><h4>Memoria del agente</h4><p class="mini">Aquí están las notas duraderas del asistente: las guarda cuando se lo pides o, con Aprendizaje continuo activado, por su cuenta. Puedes añadirlas, activarlas, desactivarlas o borrarlas; las activas se usan en los chats si «Memoria del asistente» está activada en la ventana Herramientas.</p><div class="memory-add"><select id="memoryTarget" aria-label="Hechos y preferencias (memoria)"><option value="memory">Hechos y preferencias (memoria)</option><option value="profile">Perfil del usuario</option></select><input id="memoryText" type="text" maxlength="2200" aria-label="Añadir memoria"><button id="addMemory" type="button">Añadir memoria</button></div><p id="memoryAddState" class="mini" role="status"></p><p id="memoryCounts" class="mini" role="status"></p><div id="memoryList" class="memory-list"><p class="mini">Cargando…</p></div><div class="instructions-actions"><button id="deleteAllMemory" type="button" class="soft-btn danger">Borrar todas</button><span id="memoryDeleteState" class="mini" role="status"></span></div></div><div class="settings-data"><h4>Datos locales</h4><code id="settingsDataPath"></code><button id="copyDataPath" type="button">Copiar ruta</button><a id="userGuide" href="/guide.html" target="_blank" rel="noopener">Guía de uso</a></div>';
  const notifyCheck=general.querySelector('#notifyOnDone');
  try{notifyCheck.checked=localStorage.getItem('valNotifyOnDone')!=='0';}catch{}
  notifyCheck.onchange=()=>{
    try{localStorage.setItem('valNotifyOnDone',notifyCheck.checked?'1':'0');}catch{}
    if(notifyCheck.checked&&typeof Notification==='function'&&Notification.permission==='default'){Notification.requestPermission().catch(()=>{});}
  };
  // The switch composer.js reads when a reply is generated (valSmoothStream).
  const smoothCheck=general.querySelector('#smoothStream');
  try{smoothCheck.checked=localStorage.getItem('valSmoothStream')!=='0';}catch{}
  smoothCheck.onchange=()=>{try{localStorage.setItem('valSmoothStream',smoothCheck.checked?'1':'0');}catch{}window.dispatchEvent(new Event('val:smooth-stream-change'));};
  // Global switch to show or hide all help tooltips, pop-up hints and "?" help cards (valShowTooltips).
  const tooltipsCheck=general.querySelector('#showTooltips');
  const applyTooltipsPref=enabled=>{document.documentElement.dataset.tooltips=enabled?'on':'off';};
  let tooltipsOn=true;try{tooltipsOn=localStorage.getItem('valShowTooltips')!=='0';}catch{}
  if(tooltipsCheck){tooltipsCheck.checked=tooltipsOn;applyTooltipsPref(tooltipsOn);tooltipsCheck.onchange=()=>{const on=tooltipsCheck.checked;try{localStorage.setItem('valShowTooltips',on?'1':'0');}catch{}applyTooltipsPref(on);window.dispatchEvent(new Event('val:tooltips-change'));};}
  // The Full-agent safety warning can be silenced from the dialog itself ("this session" or "never again").
  // This switch shows whether it is silenced and turns it back on, clearing both opt-outs.
  const agentWarningCheck=general.querySelector('#showAgentFullWarning');
  const syncAgentWarningCheck=()=>{if(!agentWarningCheck)return;let hidden=false;try{hidden=sessionStorage.getItem('valAgentModeWarningSession')==='1'||localStorage.getItem('valAgentModeWarningHidden')==='1';}catch{}agentWarningCheck.checked=!hidden;};
  if(agentWarningCheck){
    syncAgentWarningCheck();
    agentWarningCheck.onchange=()=>{try{if(agentWarningCheck.checked){localStorage.removeItem('valAgentModeWarningHidden');sessionStorage.removeItem('valAgentModeWarningSession');}else{localStorage.setItem('valAgentModeWarningHidden','1');sessionStorage.removeItem('valAgentModeWarningSession');}}catch{}syncAgentWarningCheck();};
  }
  // Continuous learning: S.learning, sent as "learning" in /api/chat (off by default; enabled only by choice).
  const learningCheck=general.querySelector('#autoLearning');
  if(learningCheck){const learningAllowed=modeAllowsFunc('learning');learningCheck.checked=effectiveFunc('learning');learningCheck.disabled=!learningAllowed||!extrasAccessReady();learningCheck.onchange=()=>{S.learning=learningCheck.checked;saveSettings();const other=document.getElementById('f_learning');if(other)other.checked=effectiveFunc('learning');if(typeof syncCapabilityPolicyUI==='function')syncCapabilityPolicyUI();};}
  async function loadGlobalInstructions(){
    try{
      const q=currentId&&!temporaryChat?'?conversation_id='+encodeURIComponent(currentId):'';
      const data=await requestJSON('/api/harness/instructions'+q);
      const area=$('#globalInstructions'),hint=$('#projectInstructionsHint');
      if(area&&document.activeElement!==area)area.value=data.content||'';
      if(hint){hint.hidden=!data.project_active;if(data.project_active)hint.textContent=uiText('Proyecto activo con AGENTS.md')+': '+data.project_path;}
    }catch{}
  }
  window.loadGlobalInstructions=loadGlobalInstructions;
  general.querySelector('#saveGlobalInstructions').onclick=async()=>{
    const area=$('#globalInstructions'),state=$('#instructionsSaveState'),btn=$('#saveGlobalInstructions');
    if(!area||!btn)return;btn.disabled=true;if(state)state.textContent=uiText('Guardando…');
    try{
      await requestJSON('/api/harness/instructions',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({content:area.value})});
      if(state)state.textContent=uiText('Guardado en este equipo');
    }catch(error){if(state)state.textContent=uiText(error?.message||'No se pudieron guardar las instrucciones.');}
    finally{btn.disabled=false;}
  };
  document.getElementById('drawer')?.addEventListener('fw:open',()=>{loadGlobalInstructions();loadMemory();loadSkills();loadScheduled();syncAgentWarningCheck();});
  // The General page is still detached from the document here, so query inside it (getElementById would find nothing).
  const memoryList=general.querySelector('#memoryList'),memoryCounts=general.querySelector('#memoryCounts');
  const memoryTarget=general.querySelector('#memoryTarget'),memoryText=general.querySelector('#memoryText');
  const memoryAddState=general.querySelector('#memoryAddState'),memoryDeleteState=general.querySelector('#memoryDeleteState');
  const deleteAllMemory=general.querySelector('#deleteAllMemory');
  const MEMORY_LABELS={memory:'Hechos y preferencias (memoria)',profile:'Perfil del usuario'};
  let memoryFocusId=null;
  // First click arms the button ("Confirmar borrado"), the second deletes; one armed button at a time.
  let pendingDelete=null;
  function resetPendingDelete(){
    if(!pendingDelete)return;
    clearTimeout(pendingDelete.timer);
    const button=pendingDelete.button;
    button.dataset.armed='false';
    button.textContent=button.dataset.label||uiText('Quitar');
    pendingDelete=null;
  }
  function armDelete(button,run){
    if(pendingDelete&&pendingDelete.button!==button)resetPendingDelete();
    if(button.dataset.armed==='true'){resetPendingDelete();run();return;}
    button.dataset.armed='true';button.dataset.label=button.textContent;
    button.textContent=uiText('Confirmar borrado');
    pendingDelete={button,timer:setTimeout(resetPendingDelete,4000)};
  }
  const syncMemoryMax=()=>{if(memoryText)memoryText.maxLength=memoryTarget.value==='profile'?1375:2200;};
  memoryTarget?.addEventListener('change',syncMemoryMax);syncMemoryMax();
  const paintMemory=data=>{
    const items=Array.isArray(data.items)?data.items:[];
    memoryList.replaceChildren();
    if(!items.length){const empty=document.createElement('p');empty.className='mini';empty.textContent=uiText('Sin memorias guardadas.');memoryList.append(empty);}
    for(const item of items){
      const row=document.createElement('div');row.className='memory-row';row.dataset.enabled=String(!!item.enabled);row.dataset.id=item.id;
      const toggle=document.createElement('input');toggle.type='checkbox';toggle.checked=!!item.enabled;
      toggle.title=uiText('Se usa en los chats');toggle.setAttribute('aria-label',uiText('Se usa en los chats'));
      toggle.onchange=()=>{memoryFocusId=item.id;memoryAction({action:'toggle',id:item.id,enabled:toggle.checked}).catch(error=>note(error.message));};
      const text=document.createElement('span');text.className='memory-text';text.textContent=item.text;
      const chip=document.createElement('span');chip.className='memory-chip';chip.textContent=uiText(MEMORY_LABELS[item.target]||item.target);
      const remove=document.createElement('button');remove.type='button';remove.className='soft-btn danger';remove.textContent=uiText('Quitar');
      remove.onclick=()=>armDelete(remove,()=>memoryAction({action:'delete',id:item.id}).catch(error=>note(error.message)));
      row.append(toggle,text,chip,remove);memoryList.append(row);
    }
    if(memoryFocusId){
      const input=memoryList.querySelector('.memory-row[data-id="'+memoryFocusId+'"] input[type="checkbox"]');
      memoryFocusId=null;input?.focus();
    }
    const limits=data.limits||{},chars=data.chars||{};
    memoryCounts.textContent=uiText(MEMORY_LABELS.memory)+': '+(chars.memory||0)+' / '+(limits.memory||0)+' · '+
      uiText(MEMORY_LABELS.profile)+': '+(chars.profile||0)+' / '+(limits.profile||0);
  };
  async function memoryAction(body){
    try{const data=await requestJSON('/api/harness/memory',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});paintMemory(data);return data;}
    catch(error){await loadMemory();throw error;}
  }
  async function loadMemory(){
    try{paintMemory(await requestJSON('/api/harness/memory'));}
    catch(error){memoryList.replaceChildren();const p=document.createElement('p');p.className='mini';p.textContent=uiText(error?.message||'No se pudo cargar la memoria.');memoryList.append(p);}
  }
  window.loadMemory=loadMemory;
  let memoryAddBusy=false;
  general.querySelector('#addMemory')?.addEventListener('click',async()=>{
    if(memoryAddBusy)return;
    const text=memoryText.value.trim();
    if(!text){memoryText.focus();return;}
    memoryAddBusy=true;const addButton=general.querySelector('#addMemory');if(addButton)addButton.disabled=true;
    try{
      await memoryAction({action:'add',target:memoryTarget.value,text});
      memoryText.value='';memoryAddState.textContent=uiText('Guardado en este equipo');
    }catch(error){memoryAddState.textContent=uiText(error?.message||'No se pudo guardar la memoria.');}
    finally{memoryAddBusy=false;if(addButton)addButton.disabled=false;}
  });
  deleteAllMemory?.addEventListener('click',()=>armDelete(deleteAllMemory,async()=>{
    try{await memoryAction({action:'delete_all'});memoryDeleteState.textContent=uiText('Borrado.');}
    catch(error){memoryDeleteState.textContent=uiText(error?.message||'Error');}
  }));
  const guideLink=general.querySelector('#userGuide');if(guideLink)guideLink.onclick=event=>{const invoke=window.VALDesktop?.invoke;if(!invoke)return;event.preventDefault();invoke('open_guide').catch(()=>window.open('/guide.html','_blank','noopener'));};
  const uninstall=document.createElement('div');uninstall.className='settings-data';uninstall.innerHTML='<h4>Desinstalar V-Agent</h4><p class="mini">Se abrirá el desinstalador y se cerrará V-Agent. Puedes elegir si conservar tus datos.</p><button id="openUninstaller" type="button">Abrir desinstalador</button>';general.append(uninstall);
  uninstall.querySelector('button').onclick=async()=>{try{if(busy||engineBusy||preparationState?.active){note('Detén la operación actual antes de desinstalar.');return;}const invoke=window.VALDesktop?.invoke;if(!invoke){note('Disponible en la aplicación de escritorio.');return;}await flushSessionSaves();await invoke('open_uninstaller');await window.VALDesktop.getCurrentWindow().close();}catch(error){note(String(error));}};
  const chat=document.createElement('section');chat.id='settings-chat';chat.className='settings-page';chat.innerHTML='<h3>Cuadro de mensaje</h3>';chat.append(layout);
  const visualLayout=layout.querySelector('details');if(visualLayout){visualLayout.open=false;appearance.append(visualLayout);}
  const system=document.createElement('section');system.id='settings-system';system.className='settings-page';
  system.innerHTML='<h3>Sistema y motores</h3><div class="system-metrics"><div><span>CPU</span><strong id="systemCPU">—</strong><meter id="systemCPUMeter" min="0" max="100" value="0"></meter></div><div><span>Memoria</span><strong id="systemRAM">—</strong><meter id="systemRAMMeter" min="0" max="100" value="0"></meter></div><div><span>Memoria gráfica</span><strong id="systemVRAM">—</strong><meter id="systemVRAMMeter" min="0" max="100" value="0"></meter></div><div><span>Almacenamiento</span><strong id="systemDisk">—</strong><meter id="systemDiskMeter" min="0" max="100" value="0"></meter></div></div><div id="settingsEngineHost"><button id="openModelSettings" type="button">Modelo y motor</button></div>';
  const tools=document.createElement('section');tools.id='settings-tools';tools.className='settings-page';tools.innerHTML='<h3>Herramientas</h3><p class="mini">Ajusta cómo funcionan las herramientas y sus conexiones MCP. Para activarlas en un chat y elegir permisos, usa la ventana de Herramientas.</p><button id="openToolsWindow" type="button">Abrir ventana de Herramientas</button><div id="settingsToolsHost"></div>';
  const historyPage=document.createElement('section');historyPage.id='settings-history-page';historyPage.className='settings-page';historyPage.innerHTML='<h3>Historial</h3>';historyPage.append(history);
  const market=document.createElement('section');market.id='settings-market';market.className='settings-page';market.innerHTML='<h3>Mercado y MCPs</h3>';
  const pluginsPage=document.createElement('section');pluginsPage.id='settings-plugins';pluginsPage.className='settings-page';pluginsPage.innerHTML='<h3>Plugins</h3>';
  const skillsBox=document.createElement('div');skillsBox.className='settings-data';skillsBox.id='skillsBox';
  skillsBox.innerHTML='<h4>Skills del agente</h4><p class="mini">Procedimientos que el asistente carga solo cuando hacen falta. Se crean pidiéndoselo en el chat, con Aprendizaje continuo activado o colocando un SKILL.md en la carpeta. Actívalos o desactívalos en la ventana Herramientas.</p><button id="openSkillsFolder" type="button">Abrir carpeta</button><div id="skillsList" class="skills-list"><p class="mini">Cargando…</p></div>';
  pluginsPage.append(skillsBox);
  const skillsList=skillsBox.querySelector('#skillsList');
  async function loadSkills(){
    if(!skillsList)return;
    // The Plugins page is also filled by the plugins module (it replaces its content once):
    // keep the skills block attached to it on every load instead of assuming one render order.
    if(!skillsBox.isConnected&&pluginsPage.isConnected){
      // Right under the page intro (above the plugin toolbar) so the skills list is easy to find.
      const intro=pluginsPage.querySelector('p.mini');
      if(intro)intro.after(skillsBox);else pluginsPage.append(skillsBox);
    }
    try{
      const data=await requestJSON('/api/harness/skills');
      const items=Array.isArray(data.skills)?data.skills:[];
      skillsList.replaceChildren();
      if(!items.length){const empty=document.createElement('p');empty.className='mini';empty.textContent=uiText('Sin skills todavía.');skillsList.append(empty);return;}
      for(const skill of items){
        const item=document.createElement('details');item.className='skill-entry';
        const head=document.createElement('summary');head.textContent=skill.name+(skill.description?' · '+skill.description:'');
        const actions=document.createElement('div');actions.className='instructions-actions';
        const view=document.createElement('button');view.type='button';view.textContent=uiText('Ver');
        const remove=document.createElement('button');remove.type='button';remove.className='soft-btn danger';remove.textContent=uiText('Quitar');
        const body=document.createElement('pre');body.className='skill-body';body.hidden=true;
        view.onclick=async()=>{
          try{
            const detail=await requestJSON('/api/harness/skills',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'view',name:skill.name})});
            body.textContent=detail.content||'';body.hidden=!body.hidden;
          }catch(error){note(error.message);}
        };
        remove.onclick=()=>armDelete(remove,async()=>{
          remove.disabled=true;
          try{
            await requestJSON('/api/harness/skills',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'delete',name:skill.name})});
            await loadSkills();
          }catch(error){note(error.message);remove.disabled=false;}
        });
        actions.append(view,remove);item.append(head,actions,body);skillsList.append(item);
      }
    }catch(error){skillsList.replaceChildren();const p=document.createElement('p');p.className='mini';p.textContent=uiText(error?.message||'Error');skillsList.append(p);}
  }
  window.loadSkills=loadSkills;
  skillsBox.querySelector('#openSkillsFolder').onclick=async()=>{
    try{
      const invoke=window.VALDesktop?.invoke;
      if(invoke)await invoke('open_engine_folder',{folder:'skills'});
      else await requestJSON('/api/harness/skills',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'open-folder'})});
    }catch(error){note(String(error?.message||error));}
  };
  const tasksPage=document.createElement('section');tasksPage.id='settings-scheduled';tasksPage.className='settings-page';
  tasksPage.innerHTML='<h3>Tareas programadas</h3><p class="mini">Se ejecutan solas mientras V-Agent esté abierto, sin preguntar, con el acceso que tengas elegido (Sandbox por defecto). La respuesta queda en la conversación de la tarea.</p>'+
    '<div class="settings-data" id="taskFormBox"><label class="mini" for="taskName">Nombre</label><input id="taskName" type="text" maxlength="80">'+
    '<label class="mini" for="taskPrompt">Qué debe hacer</label><textarea id="taskPrompt" rows="3"></textarea>'+
    '<div class="setting-row"><label for="taskEvery">Frecuencia</label><select id="taskEvery"><option value="15">Cada 15 minutos</option><option value="30">Cada 30 minutos</option><option value="60">Cada hora</option><option value="120">Cada 2 horas</option><option value="360">Cada 6 horas</option><option value="720">Cada 12 horas</option><option value="1440">Cada 24 horas</option><option value="daily">Cada día a las…</option></select></div>'+
    '<div class="setting-row" id="taskTimeRow" hidden><label for="taskTime">Cada día a las…</label><input id="taskTime" type="time" value="09:00"></div>'+
    '<div class="instructions-actions"><button id="saveTask" type="button">Guardar tarea</button><button id="cancelTaskEdit" type="button" hidden>Cancelar</button><span id="taskSaveState" class="mini" role="status"></span></div></div>'+
    '<div id="taskList" class="task-list"><p class="mini">Cargando…</p></div>';
  let editingTaskId=null,editingTaskEnabled=true;
  const taskList=tasksPage.querySelector('#taskList');
  const taskEvery=tasksPage.querySelector('#taskEvery'),taskTimeRow=tasksPage.querySelector('#taskTimeRow');
  taskEvery.onchange=()=>{taskTimeRow.hidden=taskEvery.value!=='daily';};
  const resetTaskForm=()=>{
    editingTaskId=null;editingTaskEnabled=true;
    tasksPage.querySelector('#taskName').value='';tasksPage.querySelector('#taskPrompt').value='';
    taskEvery.value='30';taskTimeRow.hidden=true;tasksPage.querySelector('#taskTime').value='09:00';
    tasksPage.querySelector('#cancelTaskEdit').hidden=true;tasksPage.querySelector('#taskSaveState').textContent='';
  };
  const taskStatus=task=>{
    if(task.running)return uiText('En curso');
    if(!task.last_at)return uiText('Nunca ejecutada');
    // last_at/last_finished are seconds since the epoch; Date wants milliseconds.
    const date=new Date((task.last_finished||task.last_at)*1000).toLocaleString(window.VALI18n?.locale||'es-ES',{dateStyle:'short',timeStyle:'short'});
    let text=uiText('Última ejecución')+': '+date;
    if(task.last_status==='error'&&task.last_error)text+=' · '+uiText('Error')+': '+task.last_error;
    return text;
  };
  const TASK_WHEN={15:'Cada 15 minutos',30:'Cada 30 minutos',60:'Cada hora',120:'Cada 2 horas',360:'Cada 6 horas',720:'Cada 12 horas',1440:'Cada 24 horas'};
  const taskWhen=task=>task.daily_at?uiText('Cada día a las…')+' '+task.daily_at:uiText(TASK_WHEN[task.every_minutes]||uiText('Cada {} min').replace('{}',String(task.every_minutes||'')));
  const renderTasks=data=>{
    const items=Array.isArray(data.tasks)?data.tasks:[];
    taskList.replaceChildren();
    if(!items.length){const empty=document.createElement('p');empty.className='mini';empty.textContent=uiText('Sin tareas todavía.');taskList.append(empty);return;}
    for(const task of items){
      const entry=document.createElement('div');entry.className='task-entry';
      const head=document.createElement('label');head.className='chk';
      const toggle=document.createElement('input');toggle.type='checkbox';toggle.checked=task.enabled!==false;
      toggle.onchange=()=>postScheduled({action:'enable',id:task.id,enabled:toggle.checked});
      const name=document.createElement('strong');name.textContent=task.name;
      head.append(toggle,name);
      const when=document.createElement('p');when.className='mini';when.textContent=taskWhen(task)+' · '+taskStatus(task);
      const actions=document.createElement('div');actions.className='instructions-actions';
      const edit=document.createElement('button');edit.type='button';edit.textContent=uiText('Editar');
      edit.onclick=()=>{
        editingTaskId=task.id;editingTaskEnabled=task.enabled!==false;
        tasksPage.querySelector('#taskName').value=task.name||'';tasksPage.querySelector('#taskPrompt').value=task.prompt||'';
        taskEvery.value=task.daily_at?'daily':String(task.every_minutes||30);taskTimeRow.hidden=taskEvery.value!=='daily';
        if(task.daily_at)tasksPage.querySelector('#taskTime').value=task.daily_at;
        tasksPage.querySelector('#cancelTaskEdit').hidden=false;
      };
      const run=document.createElement('button');run.type='button';run.textContent=uiText('Ejecutar ahora');run.disabled=!!task.running;
      run.onclick=()=>{postScheduled({action:'run',id:task.id});setTimeout(loadScheduled,4000);setTimeout(loadScheduled,12000);};
      const remove=document.createElement('button');remove.type='button';remove.className='soft-btn danger';remove.textContent=uiText('Quitar');
      remove.onclick=()=>armDelete(remove,async()=>{await postScheduled({action:'delete',id:task.id});if(editingTaskId===task.id)resetTaskForm();});
      actions.append(edit,run,remove);entry.append(head,when,actions);taskList.append(entry);
    }
  };
  async function postScheduled(body){
    try{const data=await requestJSON('/api/harness/scheduled',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});renderTasks(data);}
    catch(error){note(error.message);await loadScheduled();}
  }
  async function loadScheduled(){
    try{const data=await requestJSON('/api/harness/scheduled');renderTasks(data);}
    catch(error){taskList.replaceChildren();const p=document.createElement('p');p.className='mini';p.textContent=uiText(error?.message||'Error');taskList.append(p);}
  }
  window.loadScheduled=loadScheduled;
  // Finished tasks are announced once, wherever you are in the app (system notification when hidden).
  let scheduledPrimed=false;
  const notifiedTasks=new Map();
  const runningTasks=new Set();
  const announce=text=>{
    if(document.hidden&&typeof Notification==='function'&&Notification.permission==='granted'){
      try{new Notification('V-Agent',{body:text});}catch{}
    }else note(text);
  };
  async function pollScheduledNotices(){
    try{
      const data=await requestJSON('/api/harness/scheduled');
      const tasks=Array.isArray(data.tasks)?data.tasks:[];
      if(!scheduledPrimed){
        for(const task of tasks){notifiedTasks.set(task.id,task.last_finished||0);if(task.running)runningTasks.add(task.id);}
        scheduledPrimed=true;return;
      }
      const finishedIds=[];
      for(const task of tasks){
        if(task.running&&!runningTasks.has(task.id)){
          runningTasks.add(task.id);
          // A task queued behind the current reply used to start generating in another conversation
          // with no visible notice until it finished; say when it starts.
          announce(uiText('Tarea programada en ejecución: {}').replace('{}',task.name||''));
        }else if(!task.running)runningTasks.delete(task.id);
        const stamp=task.last_finished||0,before=notifiedTasks.get(task.id)||0;
        if(!stamp||stamp<=before)continue;
        notifiedTasks.set(task.id,stamp);
        if(task.conversation_id)finishedIds.push(task.conversation_id);
        announce(uiText(task.last_status==='error'?'Tarea con error: {}':'Tarea completada: {}').replace('{}',task.name||''));
      }
      if(finishedIds.length&&typeof window.refreshBackgroundSessions==='function')await window.refreshBackgroundSessions(finishedIds);
    }catch{}
  }
  // Prime right away so completions from now on are announced; the first run of the app doesn't
  // toast old results.
  pollScheduledNotices();
  setInterval(pollScheduledNotices,8000);
  tasksPage.querySelector('#saveTask').onclick=async()=>{
    const saveBtn=tasksPage.querySelector('#saveTask');
    if(saveBtn.disabled)return;
    const name=tasksPage.querySelector('#taskName').value.trim(),prompt=tasksPage.querySelector('#taskPrompt').value.trim();
    const state=tasksPage.querySelector('#taskSaveState');
    if(!name||!prompt){state.textContent=uiText('Pon un nombre y las instrucciones de la tarea.');return;}
    const daily=taskEvery.value==='daily';
    const body={action:'save',name,prompt,every_minutes:daily?null:Number(taskEvery.value),
                daily_at:daily?tasksPage.querySelector('#taskTime').value:'',enabled:editingTaskId?editingTaskEnabled:true};
    if(editingTaskId)body.id=editingTaskId;
    saveBtn.disabled=true;state.textContent=uiText('Guardando…');
    try{
      const data=await requestJSON('/api/harness/scheduled',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
      renderTasks(data);resetTaskForm();state.textContent=uiText('Guardado en este equipo');
    }catch(error){state.textContent=uiText(error?.message||'Error');}
    finally{saveBtn.disabled=false;}
  };
  tasksPage.querySelector('#cancelTaskEdit').onclick=resetTaskForm;
  setInterval(()=>{if(!document.getElementById('drawer')?.hidden&&!tasksPage.hidden)loadScheduled();},15000);
  const pages={general,appearance,system,chat,tools,market,plugins:pluginsPage,scheduled:tasksPage,history:historyPage};
  appearance.classList.add('settings-page');appearance.insertAdjacentHTML('afterbegin','<h3>Apariencia</h3><div class="animation-setting"><div class="setting-row"><label for="animationSpeed">Velocidad de animación</label><output id="animationSpeedValue" for="animationSpeed">620 ms</output></div><input id="animationSpeed" type="range" min="100" max="1600" step="20" value="620"><div class="animation-endpoints mini"><span>Rápidas</span><span>Pausadas</span></div><label class="chk"><input type="checkbox" id="windowAnimations" checked> Animar apertura y cierre de ventanas flotantes</label><p class="mini">La velocidad de arriba también se usa en las ventanas flotantes.</p><p id="animationSaveState" class="mini" role="status"></p></div>');
  // Export / import / reset act on the whole look, so they close the page instead of splitting groups.
  for(const element of appearance.querySelectorAll('.theme-actions,.theme-save-line'))appearance.append(element);
  body.replaceChildren(...Object.values(pages));
  // Ordered by how often people need them; names match the buttons they configure.
  const entries=[['general','General','idioma language langue Sprache dados data datos AGENTS.md memoria memory instrucciones instructions notificaciones notifications avisos'],['appearance','Apariencia','colores colors cores couleurs Farben blur theme logo escala scale zoom monitor ancho width texto font fuente letra tamaño grande pequeña'],['chat','Cuadro de mensaje','layout font fuente letra botones buttons chat composer'],['tools','Herramientas','tools herramientas MCP Internet buscar arquivos files search'],['market','Mercado y MCPs','plugins MCP marketplace extensions extensiones mercado'],['plugins','Plugins','plugins skills extensiones comandos instructions commands'],['scheduled','Tareas','tareas programadas cron scheduled programar auto'],['system','Sistema y motores','CPU RAM VRAM Strata llama.cpp API engine motor memory storage hardware actualizaciones updates'],['history','Historial','export import conversations chats historial histórico']];
  for(const [id,label,keywords] of entries){
    const button=document.createElement('button');button.type='button';button.id='nav-'+id;button.dataset.category=id;button.dataset.keywords=label+' '+keywords;button.setAttribute('role','tab');button.setAttribute('aria-controls',pages[id].id);button.textContent=label;
    pages[id].setAttribute('role','tabpanel');pages[id].setAttribute('aria-labelledby',button.id);
    button.onclick=()=>selectSettingsCategory(id);$('#settingsNav').append(button);
  }
  $('#settingsNav').addEventListener('keydown',event=>{if(!['ArrowDown','ArrowUp','Home','End'].includes(event.key))return;event.preventDefault();const buttons=[...$('#settingsNav').children].filter(button=>!button.hidden),index=buttons.indexOf(document.activeElement),target=event.key==='Home'?0:event.key==='End'?buttons.length-1:(index+(event.key==='ArrowDown'?1:-1)+buttons.length)%buttons.length;buttons[target]?.click();buttons[target]?.focus();});
  const searchNotice=document.createElement('p');searchNotice.id='settingsNoResults';searchNotice.className='mini';searchNotice.hidden=true;searchNotice.setAttribute('role','status');searchNotice.textContent='Sin resultados';navigation.append(searchNotice);
  $('#settingsSearch').oninput=()=>{
    const query=$('#settingsSearch').value.trim().toLocaleLowerCase();const matches=[];
    for(const button of $('#settingsNav').children){if(button.dataset.sidebarOnly)continue;const page=$('#'+button.getAttribute('aria-controls'));const haystack=button.textContent+' '+button.dataset.keywords+' '+page.textContent;button.hidden=!haystack.toLocaleLowerCase().includes(query);if(!button.hidden)matches.push(button);}
    searchNotice.hidden=matches.length>0;
    if(matches.length&&!matches.some(button=>button.dataset.category===settingsCategory))selectSettingsCategory(matches[0].dataset.category);
  };
  $('#openModelSettings').onclick=()=>setChatControls('model');
  const engineConfigWin=$('#engineConfigWindow'),engineOptions=$('#modelEngineOptions');
  if(engineOptions)engineOptions.append($('#engineSettings'));
  const syncEngineConfigBtn=()=>$('#engineQuickSettings')?.setAttribute('aria-expanded',String(!!window.VALWindows?.isOpen('engineConfig')));
  window.openEngineConfigWindow=(toggle=false)=>{
    // With "APIs" chosen the connection form is in the model window: this one would have nothing in it.
    if($('#engineKind')?.value==='api'){if(window.VALWindows?.isOpen('engineConfig'))window.VALWindows.close('engineConfig');syncEngineConfigBtn();return;}
    if(toggle&&window.VALWindows?.isOpen('engineConfig')){window.VALWindows.close('engineConfig');syncEngineConfigBtn();return;}
    window.VALWindows?.open('engineConfig');syncEngineConfigBtn();
    $('#engineKind')?.focus({preventScroll:true});
  };
  if(engineConfigWin){
    window.VALWindows?.register('engineConfig',engineConfigWin,{onOpen:syncEngineConfigBtn,onClose:()=>{cancelPendingEngineEdits();syncEngineConfigBtn();}});
  }
  const quick=document.createElement('div');quick.className='engine-quick';quick.innerHTML='<span class="engine-quick-label">Motor</span><span id="engineQuickName"></span><button id="engineQuickSettings" type="button" aria-controls="engineConfigWindow" aria-expanded="false"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 7h11l-3-3M17 17H6l3 3"/></svg><span>Cambiar motor</span></button>';
  const mayaAdvanced=document.createElement('button');
  mayaAdvanced.id='mayaQuickAdvanced';mayaAdvanced.type='button';mayaAdvanced.hidden=true;
  mayaAdvanced.className='engine-advanced-btn';
  // Easy to see (icon, accent border, count of changed options): it used to be a faint text button.
  mayaAdvanced.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx="16" cy="7" r="2"/><circle cx="10" cy="17" r="2"/></svg><span id="engineOptionsBtnLabel">Opciones del motor</span><span id="engineOptionsBadge" class="engine-advanced-badge" hidden></span><svg class="engine-advanced-go" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>';
  mayaAdvanced.setAttribute('aria-controls','engineOptionsWindow');
  mayaAdvanced.setAttribute('aria-expanded','false');
  quick.append(mayaAdvanced);
  // Every engine (Project Maya too) opens its options in the floating side window.
  mayaAdvanced.onclick=()=>{if(typeof toggleEngineOptions==='function')toggleEngineOptions();};
  const powerHome=document.createElement('div');powerHome.id='modelPowerHome';powerHome.append(engineOptions.querySelector('#engineToggle').closest('.power-row'));
  const sourceTabs=engineOptions.querySelector('#modelSourceTabs');
  $('#controls-model').prepend(sourceTabs,quick,powerHome);
  // The API connection form belongs under the engine card in this window: choosing "APIs" shows it here
  // instead of opening a second window that would hold nothing else.
  const apiOptions=engineOptions.querySelector('#apiOptions');if(apiOptions)quick.after(apiOptions);
  $('#engineQuickSettings').onclick=()=>window.openEngineConfigWindow(true);
  const remoteInfo=$('#remoteModelInfo');if(remoteInfo)$('#controls-model .model-top').after(remoteInfo);
  if(typeof arrangeLoadPane==='function')arrangeLoadPane();   // draft and vision under the context, the template in the engine's window
  $('#controls-response details').open=false;
  $('#controls-tools .tool-group:last-child').append($('#p_rounds').closest('.row'));
  $('#copyDataPath').onclick=async()=>{try{await navigator.clipboard.writeText($('#settingsDataPath').textContent);note(uiText('Copiado.'));}catch{note(uiText('No se pudo copiar la ruta.'));}};
  $('#uiLanguage').onchange=async()=>{
    const next=$('#uiLanguage').value,previous=uiPreferences.language;$('#uiLanguage').disabled=true;
    try{uiPreferences=await requestJSON('/api/harness/preferences',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({language:next})});window.VALI18n.setLanguage(next);$('#languageSaveState').textContent=uiText('Guardado en este equipo');}
    catch(error){$('#uiLanguage').value=previous;$('#languageSaveState').textContent=uiText('No se pudo guardar el idioma.');}
    finally{$('#uiLanguage').disabled=false;}
  };
  let motionSave=0,motionQueue=Promise.resolve();
  const windowAnimations=$('#windowAnimations');
  try{windowAnimations.checked=localStorage.getItem('valWindowAnimations')!=='0';}catch{}
  windowAnimations.onchange=()=>{window.VALWindows?.setWindowAnimations(windowAnimations.checked);};
  $('#animationSpeed').oninput=()=>{const value=Number($('#animationSpeed').value);window.VALMotion?.setDuration(value);$('#animationSpeedValue').textContent=value+' ms';};
  $('#animationSpeed').onchange=()=>{const sequence=++motionSave,value=Number($('#animationSpeed').value);motionQueue=motionQueue.then(async()=>{if(sequence!==motionSave)return;try{const saved=await requestJSON('/api/harness/preferences',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({animation_ms:value})});if(sequence!==motionSave)return;uiPreferences.animation_ms=saved.animation_ms;$('#animationSaveState').textContent=uiText('Guardado en este equipo');}catch(error){if(sequence===motionSave)$('#animationSaveState').textContent=uiText('No se pudieron guardar los ajustes.');}});};
  setupDecoration();setupMarket();
  const backgroundGroup=document.getElementById('t_gradient')?.closest('details');if(backgroundGroup)backgroundGroup.hidden=true;
  const workspaceRow=document.getElementById('workspaceName')?.closest('.row');if(workspaceRow)workspaceRow.hidden=true;
  window.setupMCPOptions?.();
  const configureMCPs=document.createElement('button');configureMCPs.id='configureMCPs';configureMCPs.type='button';configureMCPs.className='configure-mcp-link';configureMCPs.textContent='Opciones de las herramientas';   // timeouts and result limits (it said "Configurar MCPs", next to the marketplace button)
  configureMCPs.onclick=()=>{setDrawer(true);selectSettingsCategory('tools');const options=$('#mcpOptions');if(options){options.scrollIntoView({block:'start'});requestAnimationFrame(()=>options.querySelector('select,input,summary')?.focus({preventScroll:true}));}};
  $('#controls-tools').prepend(configureMCPs);
  $('#controls-tools').removeAttribute('data-controls-pane');$('#controls-tools').hidden=false;
  $('#toolsHost').append($('#controls-tools'));
  $('#openToolsWindow').onclick=()=>{if(agentModeKey()==='text'){note(uiText('Modo Chat: sin carpeta de trabajo, permisos ni otras herramientas.'));return;}window.VALWindows?.open('tools');};
  setupComposerMenu();setupAgentControls();setupAgentProfilesAndUpdates();organizeExecutionSettings();
  if(typeof setupCapabilityPolicyUI==='function')setupCapabilityPolicyUI();
  selectSettingsCategory('general');
}
function selectSettingsCategory(category){
  settingsCategory=category;
  for(const button of $('#settingsNav').children){const active=button.dataset.category===category;button.setAttribute('aria-selected',String(active));button.tabIndex=active?0:-1;$('#'+button.getAttribute('aria-controls')).hidden=!active;}
  $('#drawer .drawer-body').scrollTop=0;
  if(lastHardwareState)renderSystemMetrics(lastHardwareState);
  window.VALI18n?.refresh();
}
function restoreInspectorContent(){
  $('#modelPowerHome')?.append($('#engineToggle').closest('.power-row'));
}
function syncSettingsSummary(){
  if(!$('#engineQuickName')||!engineSnapshot)return;
  // Hidden while the APIs tab is chosen too: "Opciones de llama.cpp" under an external API only confused.
  $('#mayaQuickAdvanced').hidden=!['maya','llama','strata','rust'].includes(activeEngine)||$('#engineKind')?.value==='api';
  $('#mayaQuickAdvanced').setAttribute('aria-controls','engineOptionsWindow');
  // Named after the engine: it opens that engine's own options (it said "Ajustes avanzados", like two other things).
  {const label=$('#engineOptionsBtnLabel'),names={llama:'llama.cpp',strata:'Strata',rust:'Strata Rust',maya:'Project Maya'};if(label)label.textContent=names[activeEngine]?uiText('Opciones de {}').replace('{}',names[activeEngine]):uiText('Opciones del motor');}
  if(typeof syncLoadPaneTexts==='function')syncLoadPaneTexts();
  // The card follows the tab and the engine chosen in the form; until it is applied it says so, instead of
  // showing the engine still in use under the other tab.
  const chosen=$('#engineKind')?.value||activeEngine,kind=chosen,builds=engineSnapshot.builds||{},info=kind==='strata'?builds.strata:kind==='rust'?builds.rust:kind==='maya'?builds.maya:builds[$('#llamaVariant')?.value||engineSnapshot.llama?.variant||'cuda'];
  const apiName=activeEngine==='api'?(engineSnapshot.api?.name||'API'):($('#apiConnection')?.selectedOptions?.[0]?.value?$('#apiConnection').selectedOptions[0].textContent:uiText('API externa'));
  const name=kind==='api'?apiName:[kind==='strata'?'Strata':kind==='rust'?'Strata Rust':kind==='maya'?'Project Maya':'llama.cpp',info?.build||info?.version||uiText('sin instalar')].join(' · ');
  const pending=chosen!==activeEngine;
  $('#engineQuickName').textContent=name+(pending?' · '+uiText('Pendiente de aplicar.'):'');
  $('#engineQuickName').dataset.pending=String(pending);
  $('#settingsDataPath').textContent=engineSnapshot.data_dir||'';
}
function renderSystemMetrics(stats){
  if(!stats||!$('#systemCPU'))return;
  const cpu=stats.cpu||{},ram=stats.ram||{},gpu=stats.gpu||{},disk=stats.storage||{};
  function memory(id,used,total){const known=typeof used==='number'&&total>0;$('#'+id).textContent=known?uiDecimal(used)+' / '+uiDecimal(total)+' GB':'—';$('#'+id+'Meter').value=known?Math.min(100,used/total*100):0;}
  $('#systemCPU').textContent=typeof cpu.percent==='number'?Math.round(cpu.percent)+' %':'—';$('#systemCPUMeter').value=cpu.percent||0;
  memory('systemRAM',ram.used_gib,ram.total_gib);memory('systemVRAM',typeof gpu.vram_mib==='number'?gpu.vram_mib/1024:null,gpu.vram_total_mib/1024);memory('systemDisk',disk.used_gib,disk.total_gib);
}
