/* First run, interactive tour and V-Agent's own signed updates.
   Texts are Spanish base phrases translated through uiText (locales.json), so the tour follows the
   language picked in the installer. */
const VAL_TOUR=(()=>{
  // The first run shows only what is needed to start (ESSENTIAL); "Ver más" on its last card goes on with every
  // other button (MORE).  Before, all 24 steps came in one go, too long for someone who just wants to start.
  const ESSENTIAL=[
    {title:'Bienvenido a V-Agent',text:'Un agente de IA que funciona en tu equipo. En unos pocos pasos verás lo necesario para empezar. Puedes salir con Esc y repetirlo desde Configuración.'},
    {engine:true},
    {sel:'#modelBtn',title:'Modelo',text:'Aquí eliges el modelo y lo cargas. Si aún no tienes ninguno, ábrelo desde Modelos en la barra lateral: te marca el recomendado para tu equipo.'},
    {sel:'#input',title:'Escribe aquí',text:'Pide lo que necesites y pulsa Enter (o la flecha) para enviar; Mayús+Enter añade una línea. Puedes pegar o arrastrar archivos e imágenes. Mientras responde, la flecha lo detiene.'},
    {sel:'#scopeBtn',title:'Acceso y permisos',text:'Decide si el agente trabaja en su carpeta aislada o en todo tu equipo, y cuándo debe pedirte permiso.'},
    {title:'¡Listo!',text:'Ya puedes empezar: carga un modelo y escribe tu primera petición. Si quieres conocer el resto de botones (modos, herramientas, contexto, atajos…), pulsa Ver más.',more:true}
  ];
  const MORE=[
    {sel:'#agentModeSegments',title:'Modo del agente',text:'Chat solo conversa y puede buscar en la web; Ligero, Estándar y Completo dan al agente más herramientas y autonomía. El acceso y los permisos se eligen aparte.'},
    {sel:'#newchat',title:'Nuevo chat',text:'Empieza una conversación. Cada chat tiene su propia carpeta de trabajo aislada, donde el agente guarda los archivos que crea.'},
    {sel:'#newTempChat',title:'Chat temporal',text:'Una conversación que no se guarda en el historial. Si quieres conservarla, pulsa Guardar chat.'},
    {sel:'#convs',title:'Tus conversaciones',text:'Se guardan solo en este equipo. Con ⋯ puedes archivarlas, exportarlas o borrarlas; con muchas, aparece un buscador.'},
    {sel:'#projectBtn',title:'Proyectos',text:'Trabaja sobre una carpeta tuya en lugar de la carpeta aislada del chat.'},
    {sel:'#attach',title:'Añadir',text:'Adjunta archivos de texto, código o imágenes (si el modelo admite visión).'},
    {sel:'#searchToggle',title:'Búsqueda web',text:'Actívala o desactívala: el agente busca en internet y lee las páginas antes de responder. Es lo único que se puede usar en modo Chat.'},
    {sel:'#responseBtn',title:'Pensamiento',text:'Cuánto razona el modelo antes de responder. Más pensamiento es más preciso pero más lento.'},
    {sel:'#mcpBtn',title:'Herramientas',text:'Activa lo que el agente puede usar: internet, archivos, comandos, navegador, información del equipo y más.'},
    {sel:'#ctxBtn',title:'Contexto',text:'Cuánta memoria de la conversación usa el modelo. Al llenarse, conviene empezar un chat nuevo.'},
    {sel:'.composer-tools',title:'Ordena los botones',text:'Puedes arrastrar cualquier botón de esta barra para reordenarlo o moverlo entre la izquierda y la derecha. También puedes ajustarlos o restablecerlos desde Configuración → Personalización → Distribución.'},
    {title:'Atajos',text:'Ctrl+K abre la paleta de comandos para buscar acciones, chats y modelos; Ctrl+F busca en la conversación y Ctrl+/ muestra todos los atajos.'},
    {sel:'#openConsole',title:'Consola',text:'Una terminal compartida con el agente cuando le das acceso a todo el equipo.'},
    {sel:'#openBrowser',title:'Navegador',text:'Un navegador integrado que tú y el agente pueden usar.'},
    {sel:'#sidebarMarket',title:'Extensiones',text:'Instala plugins y servidores MCP para darle nuevas habilidades al agente.'},
    {sel:'#engineCard',title:'Rendimiento',text:'Velocidad de generación y de lectura, memoria de la GPU y del sistema mientras el modelo trabaja.'},
    {sel:'#gear',title:'Configuración',text:'Idioma (14 disponibles), apariencia, instrucciones permanentes (AGENTS.md), herramientas, motores y actualizaciones. Cuando hay una versión nueva, aquí aparece una etiqueta. Desde General puedes repetir este recorrido.'},
    {title:'¡Listo!',text:'Ya conoces V-Agent. Carga un modelo y escribe tu primera petición.'}
  ];
  let index=0,layer=null,ring=null,card=null,steps=ESSENTIAL,resizeHandler=null,installing=false,session=0;

  async function state(){try{return await requestJSON('/api/harness/state');}catch{return null;}}
  function hasEngine(snapshot){const found=snapshot?.installed_engines||{};return Object.values(found).some(Boolean)||(snapshot?.connections||[]).length>0;}

  function close(done=true){
    session++;
    layer?.remove();layer=ring=card=null;removeEventListener('keydown',keys,true);if(resizeHandler)removeEventListener('resize',resizeHandler);
    installing=false;
    if(done)requestJSON('/api/harness/preferences',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({tour_done:true})}).catch(()=>{});
  }
  function keys(event){
    if(!layer)return;
    const tag=event.target?.tagName;
    if(event.key==='Escape'){event.preventDefault();event.stopImmediatePropagation();close();}
    else if(tag==='SELECT'||tag==='INPUT'||tag==='TEXTAREA')return;
    else if(event.key==='ArrowRight'||event.key==='Enter'&&event.target===card.querySelector('.tour-next')){event.preventDefault();go(1);}
    else if(event.key==='ArrowLeft'){event.preventDefault();go(-1);}
  }
  function go(delta){if(installing)return;const next=index+delta;if(next<0)return;if(next>=steps.length){close();return;}index=next;render();}

  function place(target){
    const pad=6,vw=innerWidth,vh=innerHeight;
    if(!target){ring.hidden=true;card.style.left=Math.max(16,(vw-card.offsetWidth)/2)+'px';card.style.top=Math.max(16,(vh-card.offsetHeight)/2)+'px';return;}
    const r=target.getBoundingClientRect();ring.hidden=false;
    Object.assign(ring.style,{left:r.left-pad+'px',top:r.top-pad+'px',width:r.width+pad*2+'px',height:r.height+pad*2+'px'});
    const below=vh-r.bottom,cw=card.offsetWidth,ch=card.offsetHeight;
    let top=below>ch+24?r.bottom+14:r.top-ch-14;top=Math.min(vh-ch-12,Math.max(12,top));
    let left=r.left+r.width/2-cw/2;left=Math.min(vw-cw-12,Math.max(12,left));
    card.style.left=left+'px';card.style.top=top+'px';
  }
  function visibleTarget(step){
    const target=step.sel?document.querySelector(step.sel):null;
    return target&&target.getClientRects().length&&getComputedStyle(target).visibility!=='hidden'?target:null;
  }
  function syncNavigation(){
    if(!card)return;
    card.querySelector('.tour-back').disabled=installing||index===0;
    card.querySelector('.tour-next').disabled=installing;
  }
  function render(){
    const step=steps[index],body=card.querySelector('.tour-body');
    const extra=index>=ESSENTIAL.length;
    card.querySelector('.tour-count').textContent=extra?uiText('Más')+' · '+(index-ESSENTIAL.length+1)+' / '+MORE.length:(index+1)+' / '+ESSENTIAL.length;
    syncNavigation();
    card.querySelector('.tour-skip').hidden=index===steps.length-1;   // on the last card it would do what Terminar does
    card.querySelector('.tour-next').textContent=uiText(index===steps.length-1?'Terminar':'Siguiente');
    body.replaceChildren();
    if(step.engine){renderEngine(body);place(null);return;}
    const h=document.createElement('h3');h.textContent=uiText(step.title);const p=document.createElement('p');p.textContent=uiText(step.text);body.append(h,p);
    if(step.more&&steps===ESSENTIAL){
      const more=document.createElement('button');more.type='button';more.className='soft-btn tour-more';
      more.textContent=uiText('Ver más ({})').replace('{}',MORE.length);
      more.onclick=()=>{steps=[...ESSENTIAL,...MORE];go(1);};
      body.append(more);
    }
    const target=visibleTarget(step);
    if(target)target.scrollIntoView({block:'nearest',inline:'nearest'});
    requestAnimationFrame(()=>place(target));
    card.querySelector('.tour-next').focus({preventScroll:true});
  }

  // Engine step: optional choice of local engine or remote API; never force an engine install.
  async function renderEngine(body){
    const h=document.createElement('h3');h.textContent=uiText('Motor o API (opcional)');
    const p=document.createElement('p');p.textContent=uiText('Comprobando tu equipo…');
    const select=document.createElement('select');select.className='tour-engine-select';select.hidden=true;
    select.setAttribute('aria-label',uiText('Motor local opcional'));
    const status=document.createElement('p');status.className='tour-status';status.setAttribute('role','status');
    const actions=document.createElement('div');actions.className='tour-engine-actions';
    body.append(h,p,select,status,actions);
    const snapshot=await state();
    if(hasEngine(snapshot)){p.textContent=uiText('Ya tienes un motor instalado. Puedes cambiarlo cuando quieras desde Modelo → Cambiar motor.');return;}
    let hardware={};try{hardware=await requestJSON('/api/harness/hardware');}catch{}
    const variant=snapshot?.recommended_variant||'cpu',recommendedKey='llama-'+variant;
    const labels={'llama-cuda':'llama.cpp · CUDA (NVIDIA)','llama-vulkan':'llama.cpp · Vulkan (AMD, Intel Arc, NVIDIA)','llama-cpu':'llama.cpp · CPU',strata:'Strata · PolyStrata',rust:'Strata Rust',maya:'Project Maya (Compilación local opcional)'};
    const choices=[recommendedKey,...['llama-cuda','llama-vulkan','llama-cpu','strata','rust','maya'].filter(k=>k!==recommendedKey)];
    for(const item of choices)select.add(new Option(uiText(labels[item]||item),item));
    select.value=recommendedKey;select.hidden=false;
    p.textContent=uiText('Instalar un motor local es opcional: elige llama.cpp, Strata, Strata Rust o Project Maya (compilación local opcional) solo si vas a ejecutar modelos locales, selecciona tu propia compilación si ya tienes una, conecta una API externa o pulsa Siguiente para decidir luego.')+' '+uiParts(hardware.hardware_summary||hardware.summary||'');
    const install=document.createElement('button');install.type='button';install.className='soft-btn primary';
    const syncBtn=()=>{install.textContent=select.value==='maya'?uiText('Comprobar requisitos de Project Maya'):(uiText('Instalar elegido')+' · '+uiText(labels[select.value]||select.value));};
    syncBtn();select.onchange=syncBtn;
    const api=document.createElement('button');api.type='button';api.className='soft-btn';api.textContent=uiText('Prefiero conectar una API');
    api.onclick=()=>{close(true);document.querySelector('#modelBtn')?.click();setTimeout(()=>document.querySelector('#modelSourceTabs [data-source=api]')?.click(),400);};
    actions.append(install,api);
    install.onclick=async()=>{
      if(installing)return;
      const chosenKey=select.value,mySession=session;
      if(chosenKey==='maya'){
        install.disabled=api.disabled=select.disabled=true;
        installing=true;syncNavigation();
        try{
          status.textContent=uiText('Comprobando requisitos locales…');
          await requestJSON('/api/harness/configure',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({engine:'maya'})});
          const maya=await requestJSON('/api/harness/maya/status');
          const prereqs=maya?.prerequisites||{};
          if(maya?.installed){
            status.textContent=uiText('Project Maya ya está compilado en este equipo.');
          }else if(prereqs.ok){
            status.textContent=uiText('Requisitos listos. Clona y compila Project Maya opcionalmente desde Modelo → Motor y conexión.');
          }else{
            const missing=(prereqs.missing||[]).map(item=>uiText(item)).join(', ');
            status.textContent=uiText('Faltan requisitos para compilar Project Maya: {items}').replace('{items}',missing||'—');
          }
        }catch(error){status.textContent=uiText(error.message);}
        finally{if(mySession===session){install.disabled=api.disabled=select.disabled=false;installing=false;syncNavigation();}}
        return;
      }
      install.disabled=api.disabled=select.disabled=true;
      installing=true;syncNavigation();
      try{
        status.textContent=uiText('Buscando la versión oficial…');
        await requestJSON('/api/harness/updates/check',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
        let release=null;
        for(let i=0;i<60&&!release;i++){await new Promise(r=>setTimeout(r,1000));if(!layer||mySession!==session)return;const u=await requestJSON('/api/harness/updates');const item=u.releases?.[chosenKey];if(item?.asset)release=item;else if(item?.error||item?.message)throw new Error(item.error||item.message);}
        if(!release)throw new Error(uiText('No se pudo consultar GitHub. Revisa tu conexión.'));
        await requestJSON('/api/harness/updates/install',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({engine:chosenKey})});
        for(;;){
          await new Promise(r=>setTimeout(r,800));if(!layer||mySession!==session)return;const u=await requestJSON('/api/harness/updates');const g=u.progress;
          if(g&&g.engine===chosenKey)status.textContent=uiText({download:'Descargando',link:'Vinculando',extract:'Extrayendo',verify:'Verificando',complete:'Completado',error:'Error'}[g.phase]||'Procesando')+(g.total?' · '+Math.round(g.received/g.total*100)+' % · '+(g.total/1048576).toFixed(0)+' MB':'');
          if(u.error)throw new Error(u.error);
          if(!u.busy){if(u.installed?.[chosenKey])break;throw new Error(uiText('No se pudo completar la instalación.'));}
        }
        const engineCfg=chosenKey.startsWith('llama-')?{engine:'llama',variant:chosenKey.slice(6),gpu_layers:'auto'}:{engine:chosenKey};
        await requestJSON('/api/harness/configure',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(engineCfg)});
        status.textContent=uiText('Motor instalado y verificado. Ahora añade o carga un modelo desde Modelo.');
      }catch(error){status.textContent=uiText('No se pudo instalar')+': '+error.message;install.disabled=api.disabled=select.disabled=false;}
      finally{if(mySession===session){installing=false;syncNavigation();}}
    };
  }

  function start(){
    if(layer)return;index=0;steps=ESSENTIAL;session++;installing=false;
    layer=document.createElement('div');layer.className='tour-layer';layer.setAttribute('role','dialog');layer.setAttribute('aria-modal','true');layer.setAttribute('aria-label',uiText('Tutorial de V-Agent'));
    ring=document.createElement('div');ring.className='tour-ring';
    card=document.createElement('div');card.className='tour-card';
    card.innerHTML='<div class="tour-body"></div><div class="tour-foot"><span class="tour-count"></span><button type="button" class="soft-btn tour-skip"></button><button type="button" class="soft-btn tour-back"></button><button type="button" class="soft-btn primary tour-next"></button></div>';
    card.querySelector('.tour-skip').textContent=uiText('Saltar');card.querySelector('.tour-back').textContent=uiText('Atrás');
    card.querySelector('.tour-skip').onclick=()=>close();card.querySelector('.tour-back').onclick=()=>go(-1);card.querySelector('.tour-next').onclick=()=>go(1);
    layer.append(ring,card);document.body.append(layer);
    addEventListener('keydown',keys,true);resizeHandler=()=>place(visibleTarget(steps[index]));addEventListener('resize',resizeHandler);
    render();
  }

  // V-Agent updates (signed, from the maintainer's GitHub releases) in Settings → General.
  function setupUpdates(){
    const general=document.getElementById('settings-general');if(!general||document.getElementById('appUpdateBox'))return;
    const box=document.createElement('section');box.id='appUpdateBox';box.className='app-update';
    box.innerHTML='<h4></h4><p class="mini" id="appUpdateStatus" role="status"></p><div class="app-update-actions"><button type="button" class="soft-btn" id="appUpdateCheck"></button><button type="button" class="soft-btn" id="appUpdateNotes" hidden></button><button type="button" class="soft-btn primary" id="appUpdateGo" hidden></button><button type="button" class="soft-btn" id="tourAgain"></button></div><p class="mini" id="componentStatus" role="status" hidden></p><div class="app-update-actions" id="componentActions" hidden><button type="button" class="soft-btn primary" id="componentApply" hidden></button><button type="button" class="soft-btn" id="componentReset" hidden></button></div>';
    box.querySelector('h4').textContent=uiText('Actualizaciones de V-Agent');
    box.querySelector('#appUpdateCheck').textContent=uiText('Buscar actualizaciones');
    box.querySelector('#tourAgain').textContent=uiText('Ver el tutorial');
    // Updates above "Uninstall V-Agent": the everyday action first, the destructive one last.
    const uninstall=document.getElementById('openUninstaller')?.closest('.settings-data');
    if(uninstall&&uninstall.parentElement===general)general.insertBefore(box,uninstall);else general.append(box);
    const status=box.querySelector('#appUpdateStatus'),go=box.querySelector('#appUpdateGo'),notesBtn=box.querySelector('#appUpdateNotes');
    notesBtn.textContent=uiText('Notas de versión');
    // Minor updates never change the version number: they show as "1.0.0 C1", "1.0.0 C2"…
    let componentRevision=0,lastApp=null,lastComponents=null;
    const label=version=>version+(componentRevision?' C'+componentRevision:'');
    const syncNotesButton=()=>{
      const avail=lastApp?.available;
      const appNotes=String(avail?.notes||'').trim();
      const compNotes=String(lastComponents?.available?.notes||lastComponents?.notes||'').trim();
      if(avail&&appNotes){
        notesBtn.hidden=false;
        notesBtn.onclick=()=>document.dispatchEvent(new CustomEvent('v-agent-show-notes',{detail:{tag:'V-Agent '+avail.version,notes:appNotes,url:avail.release_url||avail.url||''}}));
      }else if(compNotes){
        const rev=lastComponents?.available?.revision||lastComponents?.revision||componentRevision;
        const ver=lastApp?.version||'';
        notesBtn.hidden=false;
        notesBtn.onclick=()=>document.dispatchEvent(new CustomEvent('v-agent-show-notes',{detail:{tag:'V-Agent '+(ver?ver+' ':'')+'C'+rev,notes:compNotes,url:''}}));
      }else{
        notesBtn.hidden=true;
      }
    };
    const paint=s=>{
      if(!s)return;lastApp=s;
      // Every state sets the button from scratch: a stale "Download" or a disabled "Install" never stays.
      go.hidden=true;go.disabled=false;delete go.dataset.action;
      box.classList.toggle('has-update',Boolean(s.available));
      if(!s.configured){status.textContent=uiText('Versión')+' '+label(s.version)+' · '+uiText('Las actualizaciones automáticas se activarán cuando se publique el repositorio oficial.');syncNotesButton();return;}
      if(s.error&&!s.available){status.textContent=uiText('No se pudo comprobar')+': '+uiText(s.error);}
      else if(s.error&&!s.busy&&!s.ready){status.textContent=uiText('Nueva versión disponible')+': '+s.available.version+' · '+uiText('La descarga falló')+': '+uiText(s.error);go.textContent=uiText('Reintentar descarga');go.hidden=false;go.dataset.action='download';}
      else if(s.ready){status.textContent=uiText('Actualización descargada y verificada.')+(s.available?.notes?' · '+s.available.notes.slice(0,140):'');go.textContent=uiText('Instalar y reiniciar');go.hidden=false;go.dataset.action='launch';}
      else if(s.busy&&s.progress){status.textContent=uiText('Descargando')+(s.progress.total?' · '+Math.round(s.progress.received/s.progress.total*100)+' % · '+(s.progress.received/1048576).toFixed(1)+' / '+(s.progress.total/1048576).toFixed(1)+' MB':'');}
      else if(s.available){status.textContent=uiText('Nueva versión disponible')+': '+s.available.version+(s.available.notes?' · '+s.available.notes.slice(0,140):'');go.textContent=uiText('Descargar versión')+' '+s.available.version;go.hidden=false;go.dataset.action='download';}
      else status.textContent=uiText('Versión')+' '+label(s.version)+(s.checked_at?' · '+uiText('Estás al día.'):'');
      syncNotesButton();
    };
    const post=action=>requestJSON('/api/harness/app-update',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,language:window.VALI18n?.language||'en'})});
    const showUpdateOverlay=version=>{
      let overlay=document.getElementById('appUpdateOverlay');
      if(!overlay){
        overlay=document.createElement('div');
        overlay.id='appUpdateOverlay';
        overlay.className='app-update-overlay';
        overlay.setAttribute('role','status');
        overlay.setAttribute('aria-live','polite');
        overlay.innerHTML='<div class="app-update-modal"><strong class="app-update-title"></strong><p class="app-update-step"></p><div class="app-update-bar" aria-hidden="true"><span></span></div><small class="app-update-note"></small></div>';
        document.body.append(overlay);
        window.VALI18n?.observe?.(overlay);
      }
      const ver=version?' · '+version:'';
      overlay.querySelector('.app-update-title').textContent=uiText('Actualización de V-Agent')+ver;
      overlay.querySelector('.app-update-step').textContent=uiText('Instalando nueva actualización de V-Agent…');
      overlay.querySelector('.app-update-note').textContent=uiText('V-Agent se cerrará un momento y volverá a abrirse automáticamente al terminar.');
    };
    // Minor updates channel (MCP servers, tools): signed components for this exact version.
    const cStatus=box.querySelector('#componentStatus'),cActions=box.querySelector('#componentActions'),cApply=box.querySelector('#componentApply'),cReset=box.querySelector('#componentReset');
    const cPost=action=>requestJSON('/api/harness/components',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action})});
    const paintComponents=c=>{
      if(!c||!c.configured){cStatus.hidden=cActions.hidden=true;return;}
      lastComponents=c;
      cApply.textContent=uiText('Aplicar mejoras');cReset.textContent=uiText('Volver a los originales');
      cStatus.hidden=cActions.hidden=false;
      const version=lastApp?.version||'';
      if(componentRevision!==(c.revision||0)){componentRevision=c.revision||0;if(lastApp)paint(lastApp);}
      let text=uiText('Actualizaciones menores')+': '+(c.revision?version+' C'+c.revision:uiText('ninguna instalada'));
      if(c.restart_needed)text+=' · '+uiText('Se aplicarán al reiniciar V-Agent.');
      else if(c.available)text+=' · '+uiText('Disponible')+': '+version+' C'+c.available.revision+(c.available.notes?' — '+c.available.notes.slice(0,140):'');
      else if(c.revision&&c.notes)text+=' — '+c.notes.slice(0,140);
      if(c.error)text+=' · '+c.error;
      cStatus.textContent=text;cApply.hidden=!c.available||c.restart_needed;cReset.hidden=!c.revision;
      syncNotesButton();
    };
    window.VALI18n?.onChange?.(()=>{
      box.querySelector('h4').textContent=uiText('Actualizaciones de V-Agent');
      box.querySelector('#appUpdateCheck').textContent=uiText('Buscar actualizaciones');
      notesBtn.textContent=uiText('Notas de versión');
      box.querySelector('#tourAgain').textContent=uiText('Ver el tutorial');
      if(lastApp)paint(lastApp);
      if(lastComponents)paintComponents(lastComponents);
    });
    cApply.onclick=async()=>{cApply.disabled=true;try{paintComponents(await cPost('apply'));}catch(e){cStatus.textContent=e.message;}finally{cApply.disabled=false;}};
    cReset.onclick=async()=>{if(!await valConfirm({title:'¿Volver a los componentes originales?',message:'Se quitarán las mejoras menores instaladas. Se aplicará al reiniciar V-Agent.',confirm:'Volver a los originales'}))return;try{paintComponents(await cPost('reset'));}catch(e){cStatus.textContent=e.message;}};
    box.querySelector('#appUpdateCheck').onclick=async()=>{const btn=box.querySelector('#appUpdateCheck');btn.disabled=true;status.textContent=uiText('Comprobando…');try{const appState=await post('check');paint(appState);document.dispatchEvent(new CustomEvent('v-agent-app-state',{detail:appState}));paintComponents(await cPost('check'));}catch(e){status.textContent=e.message;}finally{btn.disabled=false;}};
    go.onclick=async()=>{
      try{
        if(go.dataset.action==='launch'){go.disabled=true;try{if(typeof flushThemeSave==='function')await flushThemeSave();}catch{}const r=await post('launch');if(r.launched){const ver=r.available?.version||'';status.textContent=uiText('Cerrando V-Agent para instalar la actualización…');showUpdateOverlay(ver);setTimeout(()=>window.VALDesktop?.getCurrentWindow?.().close(),700);}else go.disabled=false;return;}
        go.disabled=true;
        const started=await post('download');
        paint(started);document.dispatchEvent(new CustomEvent('v-agent-app-state',{detail:started}));
        // One poll at a time; a failed request ends it instead of leaving the bar frozen forever.
        clearTimeout(go._poll);
        const poll=async()=>{try{const s=await requestJSON('/api/harness/app-update');paint(s);document.dispatchEvent(new CustomEvent('v-agent-app-state',{detail:s}));if(s.busy)go._poll=setTimeout(poll,800);}catch(e){status.textContent=e.message;}};
        go._poll=setTimeout(poll,800);
      }catch(e){
        go.disabled=false;status.textContent=uiText(e.message);
        // "Install and restart" in the notice runs this with Settings closed: show where the reason is written.
        if(go.dataset.action==='launch'){window.setDrawer?.(true);selectSettingsCategory?.('general');box.scrollIntoView({block:'nearest'});}
      }
    };
    // "Install and restart" from the update notice runs the same path as this button.
    document.addEventListener('v-agent-app-install',()=>{if(go.dataset.action==='launch'&&!go.disabled)go.click();else{window.setDrawer?.(true);selectSettingsCategory?.('general');box.scrollIntoView({block:'nearest'});}});
    box.querySelector('#tourAgain').onclick=()=>{window.setDrawer?.(false);document.querySelector('#gear')?.getAttribute('aria-expanded')==='true'&&document.querySelector('#gear').click();setTimeout(start,350);};
    requestJSON('/api/harness/app-update').then(paint).catch(()=>{});
    document.addEventListener('v-agent-app-update',event=>paint(event.detail));
    requestJSON('/api/harness/components').then(paintComponents).catch(()=>{});
    document.addEventListener('v-agent-components-update',event=>paintComponents(event.detail));
  }

  async function boot(){
    // Settings → General is built later during start-up; attach the updates box once it exists.
    let tries=0;const wait=setInterval(()=>{if(document.getElementById('settings-general')||++tries>60){clearInterval(wait);setupUpdates();}},250);
    let prefs=null;try{prefs=await requestJSON('/api/harness/preferences');}catch{}
    if(prefs&&!prefs.tour_done)setTimeout(start,900);
  }
  return {start,boot,steps:[...ESSENTIAL,...MORE]};
})();
VAL_TOUR.boot();
