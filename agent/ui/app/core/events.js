/* ---------- eventos (solo los que no tienen handler previo) ---------- */
function bind(id, ev, fn) { const el = document.getElementById(id); if (el) el.addEventListener(ev, fn); }
bind("send", "click", ()=>!busy?sendMsg():(typeof composerHasDraft==='function'&&composerHasDraft()?queueFollowUp():stopGeneration()));
bind("input", "keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (busy) queueFollowUp(e.ctrlKey || e.metaKey); else sendMsg(); } });
bind("input", "input", ()=>{if(typeof syncSendButton==='function')syncSendButton();});
bind("newchat", "click", ()=>newConv());
bind("newTempChat", "click", newTempConv);
bind("promoteTempChat", "click", promoteTemporaryChat);
bind("turnPrev", "click", ()=>jumpTurn(-1));
bind("turnNext", "click", ()=>jumpTurn(1));
document.addEventListener("keydown", (e) => {
  if (e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey && (e.key === "ArrowUp" || e.key === "ArrowDown")) {
    if (document.querySelector('dialog[open], :popover-open')) return;
    if (e.target?.closest?.('input,textarea,select,[contenteditable]')) return;
    const nodes = typeof turnNodes === 'function' ? turnNodes() : [];
    if (nodes.length >= 2) { e.preventDefault(); jumpTurn(e.key === "ArrowUp" ? -1 : 1); }
  }
});
bind("load", "click", ()=>loadModel());
bind("unload", "click", unloadModel);

const HELP={
  t_responseOpacity:['Opacidad','Intensidad del fondo de las respuestas. En 100 es sólido; en 0 desaparece.'],
  t_responseBlur:['Desenfoque del cristal','Difumina la imagen detrás de las respuestas. En 0 no aplica desenfoque.'],
  t_responseRadius:['Redondez','Redondea las esquinas de las tarjetas de respuesta.'],
  kvCache:['Caché KV','Guarda las claves y valores de la conversación. Menos bits reduce la memoria usada, pero puede reducir la precisión. Solo aparecen formatos admitidos por este modelo y motor. Se guarda por modelo en el equipo y se aplica al cargarlo manualmente.'],
  modelPath:['Archivo GGUF','Selecciona un modelo que ya tengas en tu equipo. Se registra su ubicación sin copiar sus pesos. Después podrás cargarlo junto al cuadro de mensaje.'],modelTemplate:['Plantilla Jinja','Si tienes una plantilla corregida para este modelo, selecciónala aquí. Automática busca chat_template.jinja junto al GGUF o usa la incluida en el modelo.'],modelName:['Nombre','Nombre que verás en el selector. No cambia el archivo original.'],
  t_accent:['Acento','Color de botones, detalles y elementos seleccionados.'],t_bg:['Base','Color que queda detrás de todo el fondo.'],t_panel:['Paneles','Color de la barra lateral, los ajustes y el cuadro de mensaje.'],t_text:['Texto','Color principal de lectura. Elige uno que contraste con el fondo.'],
  t_gradient:['Tipo de fondo','Liso usa un solo color. Degradado mezcla colores en una dirección; Radial parte de un centro y Bruma los reparte en manchas suaves.'],t_g1:['Color 1','Primer color del fondo. Se mezcla con los otros dos.'],t_g2:['Color 2','Segundo color del fondo.'],t_g3:['Color 3','Tercer color del fondo.'],t_strength:['Intensidad','Cuánto se ven los colores sobre la base. En 0 el fondo queda liso.'],t_angle:['Dirección','Gira el degradado o la bruma. No se aplica al fondo radial.'],t_backgroundBlur:['Difuminado del fondo','Suaviza la mezcla entre colores. No desenfoca los mensajes.'],t_grain:['Grano','Añade una textura muy fina al fondo. En 0 queda limpio.'],
  t_blur:['Desenfoque del cristal','Difumina lo que se ve detrás de los paneles. Se nota más cuando su opacidad es baja.'],t_alpha:['Barra lateral','Su opacidad: 100% la hace sólida; un valor menor deja ver el fondo.'],t_composerAlpha:['Cuadro de mensaje','Opacidad de la zona donde escribes y del fondo de tus mensajes.'],t_drawerAlpha:['Ajustes','Opacidad de este panel. Puedes bajarla para ver el fondo a través de él.'],t_border:['Bordes','Cuánto se marcan los límites de paneles y controles.'],t_radius:['Esquinas','Redondea los paneles y mensajes. En 0 las esquinas son rectas.'],t_sidebarWidth:['Ancho lateral','Espacio para el historial. En pantallas pequeñas se abre como un panel.'],t_chatWidth:['Ancho del chat','Anchura máxima de los mensajes del chat.'],t_composerWidth:['Ancho del cuadro de mensaje','Anchura máxima de la caja donde escribes, independiente del ancho del chat.'],t_fontSize:['Tamaño de texto','Cambia el tamaño de los mensajes y del texto que escribes.'],t_uiScale:['Escala de la interfaz','Reduce o amplía toda la aplicación (barra lateral, textos, botones y ventanas). Útil en monitores grandes o de alta resolución.'],t_font:['Letra','Tipografía del chat y de los controles. Los bloques de código conservan su letra de ancho fijo.'],t_density:['Espaciado','Compacto muestra más contenido; Amplio deja más espacio entre mensajes y controles.'],t_showMark:['Símbolo inicial','Muestra el pequeño símbolo de V-Agent cuando no hay mensajes.'],workspaceName:['Nombre','Nombre que aparece en tu barra lateral. Se guarda en el navegador y en el disco del agente.'],
  model:['Modelo','El archivo de inteligencia que responderá. Elegirlo no lo carga. Expulsa el que esté en memoria y pulsa Cargar modelo.'],workProfile:['Perfil','Aplica los ajustes para código, trabajo con herramientas o investigación. Las herramientas y la fecha se activan por separado con sus casillas.'],effort:['Razonamiento','Cuánto trabajo dedica el modelo a resolver la tarea antes de responder. Profundo suele tardar más; puedes cambiarlo aquí.'],p_temp:['Temperatura','Cuánta variación hay en las respuestas. Un valor menor hace que cambien menos. Para código, el perfil parte de 0,60.'],p_topp:['Top P','Limita las opciones que el modelo considera al escribir. Puedes dejar el valor del perfil.'],p_topk:['Top K','Número máximo de opciones que considera para cada fragmento. 20 es el valor habitual de estos perfiles.'],p_minp:['Min P','Descarta opciones poco probables. En 0 no añade ese filtro.'],p_rep:['Repetición','1,00 deja la repetición sin penalizar. Subirlo puede deformar signos, nombres o indentación en el código.'],p_presence:['Presencia','Penaliza volver a usar elementos que ya aparecieron. Para código y herramientas se deja en 0.'],p_max:['Límite de respuesta','Máximo de fragmentos de texto que puede generar, incluido el razonamiento. Más permite respuestas largas; 0 usa el espacio disponible.'],p_seed:['Semilla','Un número fijo ayuda a repetir resultados. En 0 el agente no fija una semilla.'],p_rounds:['Rondas de herramientas','Cuántos pasos de consulta y respuesta puede encadenar el agente. La última ronda se reserva para la respuesta final.'],
  f_search:['Buscar','Permite localizar información y enlaces en internet.'],f_visit:['Leer páginas','Abre el texto de una página para comprobar su contenido; no se limita al resumen del buscador.'],f_files:['Archivos','Lista, lee y guarda texto. En Sandbox solo accede a la carpeta de trabajo; en Toda la PC puede usar otras rutas.'],pcAccess:['Acceso del agente','Carpeta limita los archivos al proyecto o chat. CMD puede ejecutarse con aislamiento de Windows si está disponible. Toda la PC permite usar otras rutas y comandos con tus permisos. Al reiniciar vuelve a Carpeta.'],f_shell:['Comandos','En Carpeta ejecuta CMD y Windows PowerShell aislados, sin red y solo si la comprobación de Windows tiene éxito. En Toda la PC permite CMD y PowerShell con tus permisos.'],f_browser:['Navegador del agente','El agente usa la misma ventana de navegador que ves: puede abrir páginas, leer su texto, pulsar elementos y escribir en formularios. Tú puedes seguir usando la barra y la ventana. No es un iframe; las páginas no se incrustan dentro del chat.'],f_web:['HTTP y descargas','Peticiones HTTP reales con cabeceras, cookies y cuerpo; descarga y guarda archivos; extrae HTML a Markdown. Solo en Agente estándar o completo.'],f_console:['Consola compartida','El agente puede ejecutar comandos en la misma consola persistente que ves, conservando carpeta y variables. Requiere «Toda la PC». No es un terminal interactivo completo: los programas que piden entrada no funcionan.'],f_date:['Fecha y hora','Añade solo la fecha y hora actual del equipo cuando marcas esta casilla. No añade identidad ni instrucciones.'],s_ddg:['Internet','Activa o desactiva las dos herramientas de búsqueda y lectura.'],f_memory:['Memoria del asistente','Notas y preferencias que el asistente guarda entre chats. Se pueden revisar y editar en Ajustes → General.'],f_skills:['Skills','Procedimientos que el asistente carga cuando hacen falta. Se gestionan en Ajustes → Plugins.'],f_learning:['Aprendizaje continuo','Con Aprendizaje continuo activado, el asistente guarda por su cuenta lo que conviene recordar: hechos y preferencias duraderas en su memoria y procedimientos reutilizables como skills. Está desactivado por defecto y puedes activarlo o desactivarlo aquí o en la ventana Herramientas; según tu modo de acceso, puede pedirte permiso antes de guardar. Las tareas programadas nunca escriben memoria ni skills.'],f_history:['Buscar en chats','Solo busca o lee tus conversaciones anteriores cuando se lo pidas. Desactivado por defecto; no está disponible en los modos Chat ni Agente ligero, y pide permiso antes de leer salvo en modo Automático.'],f_plan:['Plan de tareas','Lista ordenada de pasos para tareas largas; el agente la actualiza y la conserva durante la conversación.'],f_subagent:['Subagentes','Permite delegar una tarea concreta a un agente hijo con el mismo modelo, carpeta y permisos. Vuelve con un informe; sus herramientas siguen pidiendo aprobación cuando corresponde.'],f_goal:['Objetivo de la tarea','Guarda un objetivo explícito de la conversación para retomarlo entre turnos. No cambia permisos ni ejecuta nada.'],f_schedule:['Programar tareas','El agente puede crear, editar, pausar o ejecutar tareas programadas. Se ejecutan solas mientras V-Agent esté abierto, con el acceso actual y sin preguntar.'],f_ask_user:['Preguntar al usuario','Permite al agente hacerte una pregunta breve y esperar tu respuesta cuando le falta una decisión o un dato que no puede obtener.'],s_pc:['Mi equipo','Activa o desactiva las herramientas de archivos y comandos.'],
  draftSource:['MTP','Integrado usa la cabeza incluida en el modelo. Para una cabeza externa, selecciona el GGUF del mismo modelo. La elección se guarda por modelo.'],
  draftTokens:['Tokens del borrador','Cuántos tokens propone por adelantado y verifica el modelo. 0 lo desactiva. Los cambios se guardan y se aplican en la próxima carga, o con Aplicar y recargar.'],
  local:['Local','Los chats y el aspecto se guardan en el disco de este equipo. Puedes exportar el historial desde Ajustes. El navegador conserva las preferencias de herramientas.'],compose:['Escritura','Enter envía el mensaje. Shift + Enter añade una línea. El botón + abre adjuntos, búsqueda y herramientas.'],metrics:['Rendimiento','Generación: tokens que escribe por segundo. Lectura: tokens del contexto que procesa por segundo. En reposo se muestra la última medición. Las barras indican la memoria total usada por el equipo: VRAM en la tarjeta gráfica y RAM en el sistema. No es solo el consumo del modelo.'],mcp:['Conexiones','Los MCP conectan el agente con internet y con tu equipo. “Conectado” significa que el servidor está listo; las casillas deciden qué puede usar.'],context:['Contexto','Cantidad de texto que el modelo puede tener presente. Aumentarlo requiere más memoria. Se guarda por modelo y se aplica en su próxima carga manual.'],ctxInput:['Contexto','Cantidad de texto que el modelo puede tener presente, medida en tokens. Se guarda por modelo y se aplica en su próxima carga manual.'],
  load:['Cargar modelo','Carga únicamente el modelo seleccionado. Expulsa antes el que esté en memoria. Si el motor está apagado, enciende el servicio.'],unload:['Expulsar modelo','Detiene la respuesta si está generando y libera el modelo de la memoria. El motor permanece encendido y no carga otro modelo automáticamente.'],exportTheme:['Exportar tema','Guarda un archivo con tus colores y efectos. No incluye chats ni ajustes del modelo.'],importTheme:['Importar tema','Restaura los colores y efectos desde un archivo de tema de V-Agent.'],resetTheme:['Restablecer','Vuelve a los valores iniciales del modo claro u oscuro que estés editando.']
};
Object.assign(HELP,{
  f_computer:['Control del equipo','Controla ventanas, ratón, teclado, capturas y OCR del equipo. Requiere el modo Completo y «Toda la PC»; las acciones siguen las aprobaciones elegidas.'],
  f_admin:['Administrador elevado','Ejecuta comandos con permisos de administrador de Windows mediante una sesión elevada. Requiere el modo Completo y «Toda la PC». La seguridad se acepta en el aviso al elegir Completo; Windows solo mostrará UAC si la política de UAC del equipo lo pide.']
});
function helpButton(key) {
  const button=document.createElement('button');button.type='button';button.className='help-trigger';button.textContent='?';button.dataset.help=key;button.setAttribute('aria-label',uiText('Ayuda')+': '+uiText(HELP[key][0]));button.setAttribute('aria-expanded','false');return button;
}
for(const [key] of Object.entries(HELP)) {
  const control=document.getElementById(key);if(!control)continue;
  const label=document.querySelector('label[for="'+key+'"]');
  if(label){let wrapper=label.parentElement;if(!wrapper.classList.contains('field-label')){wrapper=document.createElement('span');wrapper.className='field-label';label.replaceWith(wrapper);wrapper.append(label);}wrapper.append(helpButton(key));}
  else if(control.closest('label.chk')){const label=control.closest('label');const line=document.createElement('div');line.className='check-line';label.replaceWith(line);line.append(label,helpButton(key));}
}
for(const [id,key] of [['localHelpAnchor','local'],['composeHelpAnchor','compose'],['metricsHelpAnchor','metrics'],['mcpHelpAnchor','mcp'],['contextHelpAnchor','context']])$('#'+id).append(helpButton(key));
for(const id of ['load','unload','exportTheme','importTheme','resetTheme']) {
  const control=$('#'+id);const wrapper=document.createElement('span');wrapper.className='action-with-help';control.replaceWith(wrapper);wrapper.append(control,helpButton(id));
}

(function setupBrowserCleanToggle(){
  const control=document.getElementById('f_browser');
  const line=control?.closest('.check-line');
  if(!line)return;
  const button=document.createElement('button');
  button.type='button';button.id='browserCleanToggle';
  button.className='browser-clean-toggle pill-switch pill-switch--small';
  button.setAttribute('role','switch');button.setAttribute('aria-checked','true');
  const apply=on=>{
    button.setAttribute('aria-checked',String(on));button.dataset.on=String(on);
    button.textContent=uiText('Navegación limpia');
    const title=uiText('Navegación limpia')+' · '+uiText(on?'Activado':'Desactivado')+'. '+uiText('Elimina anuncios, menús, avisos y texto repetido de las páginas antes de que los lea el agente. No cambia lo que ves en el navegador.');
    button.title=title;button.setAttribute('aria-label',title);
  };
  let changing=false;
  button.onclick=async()=>{
    if(changing)return;changing=true;button.disabled=true;button.setAttribute('aria-busy','true');
    try{
      const data=await requestJSON('/api/harness/mcp-options');
      const on=!(data.pc&&data.pc.browser_clean===false);
      data.pc={...(data.pc||{}),browser_clean:!on};
      const saved=await requestJSON('/api/harness/mcp-options',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
      apply(!(saved.pc&&saved.pc.browser_clean===false));
    }catch(error){note(error.message);}
    finally{changing=false;button.disabled=false;button.removeAttribute('aria-busy');}
  };
  window.syncBrowserClean=async()=>{
    try{const data=await requestJSON('/api/harness/mcp-options');apply(!(data.pc&&data.pc.browser_clean===false));}catch{}
  };
  apply(true);
  line.insertBefore(button,line.querySelector('.help-trigger'));
  window.syncBrowserClean();
  document.getElementById('toolsWindow')?.addEventListener('fw:open',()=>window.syncBrowserClean());
  window.addEventListener('val:mcp-options-changed',()=>window.syncBrowserClean());
  window.VALI18n?.onChange?.(()=>apply(button.getAttribute('aria-checked')==='true'));
})();

let helpAnchor=null,helpPinned=false,helpTimer;
function hideHelp(){
  clearTimeout(helpTimer);const card=$('#helpCard'),finish=()=>{card.hidden=true;};
  if(card.matches(':popover-open')){
    if(window.VALMotion?.hidePopover)window.VALMotion.hidePopover(card,finish);
    else{card.hidePopover();finish();}
  }else finish();
  if(helpAnchor){helpAnchor.setAttribute('aria-expanded','false');helpAnchor.removeAttribute('aria-describedby');}helpAnchor=null;helpPinned=false;
}
function showHelp(button,pin=false){
  try{if(localStorage.getItem('valShowTooltips')==='0'){hideHelp();return;}}catch{}
  clearTimeout(helpTimer);if(helpPinned&&helpAnchor!==button&&!pin)return;
  if(helpAnchor&&helpAnchor!==button){helpAnchor.setAttribute('aria-expanded','false');helpAnchor.removeAttribute('aria-describedby');}
  helpAnchor=button;helpPinned=pin;const [title,text]=HELP[button.dataset.help];$('#helpTitle').textContent=uiText(title);$('#helpText').textContent=uiText(text);
  const card=$('#helpCard');card.hidden=false;
  const place=()=>{
const z=window.__valCssZoom||1,box=button.getBoundingClientRect(),vw=innerWidth/z,vh=innerHeight/z,bLeft=box.left/z,bTop=box.top/z,bBottom=box.bottom/z,bWidth=box.width/z,height=card.offsetHeight,width=card.offsetWidth;
const below=bBottom+8+height<=vh-12;card.dataset.side=below?'below':'above';
card.style.left=Math.max(12,Math.min(vw-width-12,bLeft+bWidth/2-width/2))+'px';card.style.top=Math.max(12,Math.min(vh-height-12,below?bBottom+8:bTop-height-8))+'px';
  };
  if(window.VALMotion?.showPopover){
    if(card.matches(':popover-open')&&card.dataset.motionClosing!=='true')place();
    else window.VALMotion.showPopover(card,place);
  }else{if(card.showPopover&&!card.matches(':popover-open'))card.showPopover();place();}
  button.setAttribute('aria-expanded','true');button.setAttribute('aria-describedby','helpCard');
}
document.querySelectorAll('.help-trigger').forEach(button=>{
  // Help opens explicitly; moving across a menu never opens/closes top-layer surfaces.
  button.addEventListener('focus',()=>{if(button.matches(':focus-visible'))showHelp(button,false);});
  button.addEventListener('blur',()=>{if(!helpPinned)hideHelp();});
  button.addEventListener('click',event=>{event.stopPropagation();if(helpPinned&&helpAnchor===button)hideHelp();else showHelp(button,true);});
});
$('#helpCard').addEventListener('pointerenter',()=>clearTimeout(helpTimer));$('#helpCard').addEventListener('pointerleave',()=>{if(!helpPinned)hideHelp();});
document.addEventListener('pointerdown',event=>{if(helpAnchor&&!event.target.closest('.help-trigger')&&!$('#helpCard').contains(event.target))hideHelp();});
document.addEventListener('keydown',event=>{if(event.key==='Escape'&&helpAnchor){event.preventDefault();event.stopImmediatePropagation();hideHelp();}},true);
window.addEventListener('resize',hideHelp);window.addEventListener('val:tooltips-change',()=>{try{if(localStorage.getItem('valShowTooltips')==='0')hideHelp();}catch{}});document.addEventListener('scroll',event=>{if(helpAnchor&&!$('#helpCard').contains(event.target))hideHelp();},{capture:true,passive:true});


let importBusy=false,importInfo=null,importVersion=0;
const importDialog=$('#addModelDialog');window.VALWindows?.register('import',importDialog);
function importPayload(){return {path:$('#modelPath').value.trim(),template_path:$('#modelTemplate').value.trim()||null};}
function setImportBusy(value){importBusy=value;for(const id of ['modelPath','modelTemplate','modelName','browseModel','browseTemplate','registerModel','cancelAddModel','closeAddModel'])$('#'+id).disabled=value;importDialog.setAttribute('aria-busy',String(value));}
function resetInspection(){importVersion++;importInfo=null;$('#modelInspection').hidden=true;$('#registerModel').textContent='Comprobar';$('#importStatus').textContent='';}
async function inspectImport(){
  const version=importVersion;setImportBusy(true);$('#importStatus').textContent='Comprobando archivo y plantilla…';
  try {
    const info=await requestJSON('/api/models/inspect',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(importPayload()),signal:AbortSignal.timeout(120000)});
    if(version!==importVersion)return;
    importInfo=info;$('#modelInspection').hidden=false;$('#modelName').value=info.name;
    // Any part of a split model may be picked: the server answers with the model's first part, shown in the field.
    if(info.path&&info.path!==$('#modelPath').value.trim())$('#modelPath').value=info.path;
    const split=info.parts>1?' · '+info.parts+' '+uiText('partes')+(info.missing?.length?' ('+uiText('faltan')+': '+info.missing.join(', ')+')':''):'';$('#modelName').parentElement.hidden=!!info.already_registered;
    $('#modelInfo').textContent=info.already_registered?uiText('Este modelo ya está en tu lista.')+split:`${info.family||info.architecture||info.backend} · ${info.size_gib??(info.size_bytes/2**30).toFixed(2)} GB${split} · ${uiText('Plantilla')}: ${info.template_name||info.template_source}`;
    $('#registerModel').textContent=info.already_registered?'Seleccionar':'Añadir';$('#importStatus').textContent=(info.warnings||[]).map(text=>uiText(text)).join(' ');
  }catch(error){$('#importStatus').textContent=error.message;}finally{setImportBusy(false);}
}
$('#addModel').onclick=()=>{if(refuseWhileBusy())return;if(activeEngine==='maya'){window.prepareMayaModel?.();return;}hideHelp();resetInspection();$('#modelPath').value='';$('#modelTemplate').value='';$('#modelName').value='';window.VALWindows?.open('import');$('#modelPath').focus();};
function closeImport(){if(importBusy)return;hideHelp();window.VALWindows?.close('import');$('#addModel').focus();}
$('#closeAddModel').onclick=$('#cancelAddModel').onclick=closeImport;
for(const id of ['modelPath','modelTemplate'])$('#'+id).addEventListener('input',resetInspection);
for(const [button,kind,field] of [['browseModel','model','modelPath'],['browseTemplate','template','modelTemplate']])$('#'+button).onclick=async()=>{
  setImportBusy(true);$('#importStatus').textContent='Elige el archivo en la ventana de Windows…';let chosen=false;
  try{const result=await requestJSON('/api/models/pick',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind}),signal:AbortSignal.timeout(310000)});if(result.path){$('#'+field).value=result.path;resetInspection();chosen=true;}else $('#importStatus').textContent='';}
  catch(error){$('#importStatus').textContent=error.message;}finally{setImportBusy(false);}
  if(chosen&&$('#modelPath').value.trim())await inspectImport();
};
$('#registerModel').onclick=async()=>{
  if(importBusy)return;if(!importInfo){await inspectImport();return;}
  setImportBusy(true);$('#importStatus').textContent='Preparando el modelo…';
  try{
    const result=await requestJSON('/api/models/register',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...importPayload(),name:$('#modelName').value.trim()}),signal:AbortSignal.timeout(180000)});
    await loadModels();const id=result.model.id;
    if(!Array.from($('#model').options).some(option=>option.value===id))throw new Error('El modelo se añadió, pero no aparece en la lista. Pulsa Actualizar.');
    $('#model').value=id;S.model=id;syncModelPicker();syncContextSelection();restoreModelPreferences();saveSettings();
    setImportBusy(false);closeImport();note(result.status==='already_registered'?'Modelo seleccionado.':'Modelo añadido. Pulsa Cargar para usarlo.');
  }catch(error){$('#importStatus').textContent=error.message;}finally{setImportBusy(false);}
};
for(const id of ['modelPath','modelTemplate'])$('#'+id).addEventListener('keydown',event=>{if(event.key==='Enter'&&!importBusy){event.preventDefault();$('#registerModel').click();}});


setupProjectControl();
setupConvMenus();
setupConvSelection();
setupSidebarChrome();
await restoreLocalSessions();
await refreshProjectAssignments();
// A chat's sandbox folder can be removed from Explorer while V-Agent stays open: ask the core
// (cheap ids only) every few seconds and when the window regains attention, then drop those chats.
window.reconcileDeletedWorkspaces?.();
setInterval(()=>{if(!document.hidden)window.reconcileDeletedWorkspaces?.();},4000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)window.reconcileDeletedWorkspaces?.();});
window.addEventListener('focus',()=>window.reconcileDeletedWorkspaces?.());
window.addEventListener('val:turn-finished',()=>window.reconcileDeletedWorkspaces?.());
setupModelWindow();
setupCompactSections();
setupSettingsHub();
window.VALModels?.setupTransfer();
watchAutomaticUpdates({requestJSON,uiText,uiDecimal,note,setDrawer,selectSettingsCategory,showReleaseNotes,markdown:mdHTML});
watchNotices({requestJSON,uiText,note});
setupLoadSettings();
setupPluginManager();
await restoreEngine();
await restoreClientPreferences();
if(typeof syncFunctionControls==='function')syncFunctionControls();
syncProjectButton();
syncComposerLabels();
loadModels();
renderConvs();
renderChat();
// The translator skips the chat list and the engine name (user titles, model names): their own
// fixed texts ("Sin chats", "sin instalar") are painted again in the new language.
window.VALI18n?.onChange?.(()=>{renderConvs();try{syncSettingsSummary();}catch{}});
syncServerSwitches();
// True real-time telemetry: event-driven SSE stream while visible (0 ms token/state wakeups, VSync-paced UI), adaptive fallback only if SSE is unavailable.
let statsTimer=0;
async function pollLoop() {
  clearTimeout(statsTimer);
  if(document.hidden){
    stopStatsStream?.();
    await pollStats();
    statsTimer=setTimeout(pollLoop,20000);
    return;
  }
  const streaming=startStatsStream?.();
  if(!streaming||!statsStreamOk)await pollStats();
  statsTimer=setTimeout(pollLoop,streaming&&statsStreamOk?1000:(typeof activeGeneration!=='undefined'&&activeGeneration?33:250));
}
document.addEventListener('visibilitychange',()=>{if(document.hidden)stopStatsStream?.();else pollLoop();});
pollLoop();
function finishBoot(force=false){
  document.body.classList.add("app-ready");
  const cover=document.getElementById("bootCover");if(!cover)return;
  const reduce=matchMedia("(prefers-reduced-motion: reduce)").matches;
  if(force||reduce){cover.remove();return;}
  const wait=Math.max(0,1000-performance.now());
  setTimeout(()=>{cover.classList.add("boot-leaving");setTimeout(()=>cover.remove(),660);},wait);
}
window.__finishBoot=finishBoot;
const inp = document.getElementById("input"); if (inp) inp.focus();finishBoot();
