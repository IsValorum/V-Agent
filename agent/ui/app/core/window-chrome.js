function applyDecoration(d={}){window.VALPalette.apply(d);}
function setupDecoration(){window.VALPalette.setup();}

function organizeExecutionSettings(){
  const profile=document.getElementById('agentProfile').closest('.agent-profile-row').parentElement;
  profile.id='executionSettings';profile.classList.add('execution-settings');
  const title=document.createElement('h3');title.textContent='Agente y permisos';profile.prepend(title);
  profile.append(document.getElementById('pcAccess').closest('.row'),document.getElementById('sandboxPath'),document.getElementById('openSandbox'),document.getElementById('accessStatus'));
  // No duplicates: the mode is chosen in the bar above the message box and access in the composer's access menu.
  // This block says what is in use and opens that same access menu; the selects stay (hidden) as the state.
  document.getElementById('agentProfile').closest('.agent-profile-row').hidden=true;
  document.getElementById('pcAccess').closest('.row').hidden=true;
  document.getElementById('openSandbox').hidden=true;
  const summary=document.createElement('div');summary.id='executionSummary';summary.className='execution-summary';
  summary.innerHTML='<p><span class="execution-summary-label" data-text="Modo"></span> <strong id="executionModeName"></strong></p>'+
    '<p><span class="execution-summary-label" data-text="Acceso"></span> <strong id="executionAccessName"></strong></p>'+
    '<button type="button" id="executionChangeAccess" class="soft-btn" aria-haspopup="menu" aria-controls="permissionMenu"></button>'+
    '<p class="mini" id="executionModeHint"></p>';
  title.after(summary);
  summary.querySelector('#executionChangeAccess').onclick=event=>{const menu=document.getElementById('permissionMenu');if(menu&&typeof showAgentMenu==='function')showAgentMenu(menu,event.currentTarget);};
  const sync=()=>{
    for(const node of summary.querySelectorAll('[data-text]'))node.textContent=uiText(node.dataset.text)+':';
    const mode=document.getElementById('agentProfile');document.getElementById('executionModeName').textContent=mode?.selectedOptions?.[0]?.textContent||'';
    document.getElementById('executionAccessName').textContent=(document.getElementById('scopeLabel')?.textContent||'').trim();
    document.getElementById('executionChangeAccess').textContent=uiText('Cambiar acceso…');
    document.getElementById('executionModeHint').textContent=uiText('El modo se cambia en la barra Chat · Ligero · Estándar · Completo, encima del mensaje.');
  };
  sync();
  for(const id of ['agentProfile','scopeLabel']){const node=document.getElementById(id);if(node)new MutationObserver(sync).observe(node,{subtree:true,childList:true,characterData:true,attributes:true});}
  document.getElementById('agentProfile')?.addEventListener('change',sync);
  window.VALI18n?.onChange?.(sync);
  const limits=document.createElement('details');limits.className='settings-group';limits.id='executionLimits';limits.innerHTML='<summary>Límites de ejecución</summary>';limits.append(document.getElementById('p_rounds').closest('.row'));profile.append(limits);
}

/* Appearance work is deduplicated and runs only when appearance or the viewport changes. */
function syncDesktopChrome(p,mode){
  if(!window.VALDesktop?.invoke)return;
  const args={dark:mode!=='day',background:p.panel,radius:Math.max(2,p.radius)};
  const signature=JSON.stringify(args);if(syncDesktopChrome.signature===signature)return;
  clearTimeout(syncDesktopChrome.timer);syncDesktopChrome.signature=signature;syncDesktopChrome.timer=setTimeout(()=>{
    window.VALDesktop.invoke('window_appearance',args).catch(error=>{if(syncDesktopChrome.signature===signature)syncDesktopChrome.signature='';console.warn('Window appearance:',error);});
  },70);
}
function syncApplicationIcon(logo){
  if(!window.VALDesktop?.invoke||syncApplicationIcon.selected===logo)return;
  syncApplicationIcon.selected=logo;
  window.VALDesktop.invoke('window_brand_icon',{logo}).then(()=>{const status=document.getElementById('decoIconStatus');if(status)status.textContent='';}).catch(error=>{if(syncApplicationIcon.selected===logo)syncApplicationIcon.selected='';const status=document.getElementById('decoIconStatus');if(status){status.textContent=uiText('No se pudo actualizar el icono de Windows. Vuelve a elegirlo.');status.title=String(error);}console.warn('Application icon:',error);});
}

// Desktop window frame: the native Windows title bar left an empty band above the sidebar. In the
// desktop app the frame is drawn here instead: drag from the header, double-click to maximize, and
// minimize / maximize / close buttons that follow the palette. Browsers never see any of this.
function setupWindowFrame(){
  const api=window.VALDesktop;if(!api?.getCurrentWindow||document.getElementById('windowControls'))return;
  const win=api.getCurrentWindow();document.body.classList.add('desktop-frame');
  for(const element of document.querySelectorAll('.topbar,.topbar .breadcrumb,.topbar .breadcrumb span,.topbar .spacer,#sidebar .sidebar-chrome,#sidebar .chrome-status'))element.setAttribute('data-tauri-drag-region','');
  const icons={minimize:'<path d="M6 12h12"/>',maximize:'<rect x="6" y="6" width="12" height="12" rx="1.5"/>',restore:'<rect x="8" y="5" width="11" height="11" rx="1.5"/><path d="M5 9v8.5A1.5 1.5 0 0 0 6.5 19H15"/>',close:'<path d="m7 7 10 10M17 7 7 17"/>'};
  const bar=document.createElement('div');bar.id='windowControls';bar.setAttribute('data-tauri-drag-region','');bar.setAttribute('role','group');bar.setAttribute('aria-label',uiText('Ventana'));
  const make=(id,label,run)=>{const button=document.createElement('button');button.type='button';button.className='window-control';button.dataset.control=id;button.setAttribute('aria-label',uiText(label));button.title=uiText(label);button.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true">'+icons[id]+'</svg>';button.onclick=()=>run().catch(error=>console.warn('Window control:',error));bar.append(button);return button;};
  make('minimize','Minimizar',()=>win.minimize());
  const maximize=make('maximize','Maximizar',()=>win.toggleMaximize());
  make('close','Cerrar',()=>win.close());
  document.body.append(bar);
  let closingPrompt=null;
  win.onCloseRequested?.(async event=>{
    const working=document.getElementById('chatwrap')?.dataset.generating==='true'||!!window.VALBrowser?.isAgentControlling?.();
    if(!working)return;
    if(closingPrompt){event.preventDefault();return;}
    closingPrompt=valConfirm({
      title:'¿Cerrar V-Agent mientras el agente trabaja?',
      message:'Si cierras ahora, se interrumpirá la tarea en curso. ¿Quieres cerrar de todos modos?',
      confirm:'Cerrar de todos modos',cancel:'Seguir trabajando',danger:true}).finally(()=>{closingPrompt=null;});
    if(!(await closingPrompt))event.preventDefault();
  })?.catch(error=>console.warn('Window close request:',error));
  const sync=async()=>{try{const max=await win.isMaximized();maximize.querySelector('svg').innerHTML=max?icons.restore:icons.maximize;const label=uiText(max?'Restaurar':'Maximizar');maximize.setAttribute('aria-label',label);maximize.title=label;document.body.classList.toggle('window-maximized',max);}catch{}};
  sync();win.onResized?.(()=>sync());
}
setupWindowFrame();

// Segmented controls (pick one of a few): a pill slides to the chosen option with spring physics.
// Supports both horizontal and vertical bars (e.g. left-docked Chat/Ligero/Estándar/Completo)
// with continuous pointer tracking and subtle rubber-band resistance while dragging.
function setupSegmentedSliders(){
  const groups='#agentModeSegments,.model-source-tabs,.section-tabs,.load-mode,.mode-toggle,.add-mode,.engine-profile-mode';
  const buttonsOf=group=>[...group.children].filter(el=>el.tagName==='BUTTON');
  const isVerticalBar=group=>{
    const btns=buttonsOf(group);
    if(btns.length<2)return false;
    const first=btns[0],last=btns[btns.length-1];
    return Math.abs(last.offsetTop-first.offsetTop)>Math.abs(last.offsetLeft-first.offsetLeft);
  };
  const clearHover=group=>{for(const b of buttonsOf(group))if(b.dataset?.segHover)delete b.dataset.segHover;};
  const place=(group,override)=>{
    if(!override&&group.classList.contains('seg-dragging'))return;
    const pill=group.querySelector(':scope>.seg-pill');if(!pill)return;
    const realActive=buttonsOf(group).find(el=>el.getAttribute('aria-pressed')==='true'||el.getAttribute('aria-selected')==='true');
    if(group._segPending&&realActive===group._segPending)group._segPending=null;
    const active=override||group._segPending||realActive;
    if(!active||!active.offsetWidth){pill.style.opacity='0';return;}
    pill.style.opacity='1';pill.style.width=active.offsetWidth+'px';pill.style.height=active.offsetHeight+'px';
    pill.style.transform='translate('+active.offsetLeft+'px,'+active.offsetTop+'px)';
  };
  // Continuous GPU-composited elastic pill physics while dragging in a real browser.
  // Strictly clamped inside the capsule; velocity drives vivid jelly stretch/squash, and edge
  // overscroll produces inward elastic compression without ever leaving the track.
  const renderLivePill=(group,drag,now)=>{
    const pill=group.querySelector(':scope>.seg-pill');if(!pill)return;
    const btns=buttonsOf(group).filter(b=>b.offsetWidth>0&&b.offsetHeight>0);
    if(!btns.length)return;
    const first=btns[0],last=btns[btns.length-1];
    const dt=Math.max(4,Math.min(34,now-(drag.lastFrame||now)));
    drag.lastFrame=now;
    const alpha=1-Math.exp(-0.036*dt); // snappy elastic chase (60-240 Hz frame-rate independent)
    const prevX=drag.curX,prevY=drag.curY;
    drag.curX+=(drag.targetX-drag.curX)*alpha;
    drag.curY+=(drag.targetY-drag.curY)*alpha;
    const vx=(drag.curX-prevX)/(dt/16.67),vy=(drag.curY-prevY)/(dt/16.67);
    const speed=drag.vertical?Math.abs(vy):Math.abs(vx);
    const stretch=Math.min(0.16,speed*0.015);
    const edgeSquash=Math.min(0.10,Math.tanh(Math.abs(drag.overshoot)/70)*0.10);
    let sx=1,sy=1;
    if(drag.vertical){
      sy=1.03+stretch-edgeSquash;
      sx=1.02-stretch*0.42+edgeSquash*0.5;
      const y=Math.max(first.offsetTop,Math.min(last.offsetTop,drag.curY));
      let ref=first;
      for(const b of btns){if(Math.abs((b.offsetTop+b.offsetHeight*0.5)-(y+b.offsetHeight*0.5))<Math.abs((ref.offsetTop+ref.offsetHeight*0.5)-(y+ref.offsetHeight*0.5)))ref=b;}
      pill.style.opacity='1';pill.style.width=ref.offsetWidth+'px';pill.style.height=ref.offsetHeight+'px';
      pill.style.transform='translate('+ref.offsetLeft+'px,'+y.toFixed(1)+'px) scale('+sx.toFixed(3)+','+sy.toFixed(3)+')';
    }else{
      sx=1.03+stretch-edgeSquash;
      sy=1.02-stretch*0.42+edgeSquash*0.5;
      const x=Math.max(first.offsetLeft,Math.min(last.offsetLeft,drag.curX));
      let leftBtn=first,rightBtn=last;
      for(let i=0;i<btns.length-1;i++){
        if(x>=btns[i].offsetLeft&&x<=btns[i+1].offsetLeft){leftBtn=btns[i];rightBtn=btns[i+1];break;}
      }
      if(x<=first.offsetLeft){leftBtn=rightBtn=first;}
      else if(x>=last.offsetLeft){leftBtn=rightBtn=last;}
      const span=Math.max(1,rightBtn.offsetLeft-leftBtn.offsetLeft);
      const t=Math.max(0,Math.min(1,(x-leftBtn.offsetLeft)/span));
      const w=leftBtn.offsetWidth+(rightBtn.offsetWidth-leftBtn.offsetWidth)*t;
      pill.style.opacity='1';pill.style.width=w.toFixed(1)+'px';pill.style.height=leftBtn.offsetHeight+'px';
      pill.style.transform='translate('+x.toFixed(1)+'px,'+leftBtn.offsetTop+'px) scale('+sx.toFixed(3)+','+sy.toFixed(3)+')';
    }
    const stillMoving=Math.abs(drag.targetX-drag.curX)>0.3||Math.abs(drag.targetY-drag.curY)>0.3||stretch>0.004;
    if(drag.active&&stillMoving&&typeof requestAnimationFrame==='function'){
      drag.raf=requestAnimationFrame(ts=>renderLivePill(group,drag,ts||performance.now()));
    }else{
      drag.raf=0;
    }
  };
  const updateLiveTarget=(group,clientX,clientY,drag)=>{
    const btns=buttonsOf(group).filter(b=>b.offsetWidth>0&&b.offsetHeight>0);
    if(!btns.length||typeof group.getBoundingClientRect!=='function')return;
    const gRect=group.getBoundingClientRect();
    const first=btns[0],last=btns[btns.length-1];
    if(drag.vertical){
      const minY=first.offsetTop,maxY=last.offsetTop;
      const rawY=(clientY-gRect.top)-drag.grabY;
      drag.targetY=Math.max(minY,Math.min(maxY,rawY));
      drag.overshoot=rawY<minY?(rawY-minY):(rawY>maxY?(rawY-maxY):0);
    }else{
      const minX=first.offsetLeft,maxX=last.offsetLeft;
      const rawX=(clientX-gRect.left)-drag.grabX;
      drag.targetX=Math.max(minX,Math.min(maxX,rawX));
      drag.overshoot=rawX<minX?(rawX-minX):(rawX>maxX?(rawX-maxX):0);
    }
    if(!drag.raf&&typeof requestAnimationFrame==='function'){
      drag.lastFrame=typeof performance!=='undefined'&&performance.now?performance.now():Date.now();
      drag.raf=requestAnimationFrame(ts=>renderLivePill(group,drag,ts||drag.lastFrame));
    }
  };
  // Drag the selection: press anywhere on the bar, glide smoothly over an option and release to choose it.
  // The real click only happens after release, so a mode that asks for confirmation does not open mid-drag.
  const enableDrag=(group,place)=>{
    let drag=null;
    // Capturing blur on window also receives blur events from focused descendants when the focus
    // moves to another option; only the window itself losing focus must cancel the gesture.
    const lostFocus=event=>{if(event.target===window)cancel();};
    const done=()=>{if(drag?.raf&&typeof cancelAnimationFrame==='function')cancelAnimationFrame(drag.raf);drag=null;document.removeEventListener('pointermove',move,true);document.removeEventListener('pointerup',up,true);document.removeEventListener('pointercancel',cancel,true);window.removeEventListener('blur',lostFocus,true);group.classList.remove('seg-dragging');clearHover(group);};
    // A pointerup can be lost (another handler swallowed it, the window lost focus mid-gesture).
    // Without this the next press would find `drag` still set and ignore the whole gesture.
    const stale=gesture=>setTimeout(()=>{if(drag===gesture){group._segPending=null;done();place(group);}},4000);
    // The browser fires a click right after pointerup; that one must not trigger the action,
    // because the gesture chose its target itself. Only the trusted click is discarded, so the
    // selection below can still run.
    const suppressNextClick=()=>{
      const swallow=event=>{
        if(event.isTrusted){event.preventDefault();event.stopPropagation();}
        group.removeEventListener('click',swallow,true);
      };
      group.addEventListener('click',swallow,true);
      setTimeout(()=>group.removeEventListener('click',swallow,true),120);
    };
    const targetAt=(x,y,magnetic=false)=>{
      const element=document.elementFromPoint(x,y);
      const button=element&&element.closest('button');
      if(button&&button.parentElement===group&&!button.disabled)return button;
      // In a real browser, forgive slight vertical/edge drift (±28px) around the slim capsule so
      // releasing a drag slightly above/below or just past Chat/Completo still activates that option.
      if(magnetic&&typeof group.getBoundingClientRect==='function'){
        const gRect=group.getBoundingClientRect();
        const pad=28;
        if(x>=gRect.left-pad&&x<=gRect.right+pad&&y>=gRect.top-pad&&y<=gRect.bottom+pad){
          const btns=buttonsOf(group).filter(b=>!b.disabled&&b.offsetWidth>0&&b.offsetHeight>0);
          if(!btns.length)return null;
          const vert=drag?drag.vertical:isVerticalBar(group);
          const rel=vert?(y-gRect.top):(x-gRect.left);
          let best=btns[0],bestDist=Infinity;
          for(const b of btns){
            const center=vert?(b.offsetTop+b.offsetHeight*0.5):(b.offsetLeft+b.offsetWidth*0.5);
            const dist=Math.abs(rel-center);
            if(dist<bestDist){bestDist=dist;best=b;}
          }
          return best;
        }
      }
      return null;
    };
    function move(event){
      if(!drag||event.pointerId!==drag.pointerId)return;
      const dx=event.clientX-drag.x,dy=event.clientY-drag.y;
      if(!drag.active){
        if(Math.abs(dx)<5&&Math.abs(dy)<5)return;
        // Drift perpendicular to the bar orientation is not a drag: leave it to the browser.
        if(drag.vertical?Math.abs(dx)>Math.abs(dy)*1.25:Math.abs(dy)>Math.abs(dx)*1.25){done();return;}
        drag.active=true;group.classList.add('seg-dragging');
        try{group.setPointerCapture(event.pointerId);}catch{}
      }
      event.preventDefault();
      const target=targetAt(event.clientX,event.clientY,true);
      if(target&&target!==drag.target){
        clearHover(group);
        drag.target=target;
        if(target.dataset)target.dataset.segHover='true';
        if(typeof group.getBoundingClientRect!=='function')place(group,target);
      }
      if(typeof group.getBoundingClientRect==='function')updateLiveTarget(group,event.clientX,event.clientY,drag);
    }
    function up(event){
      if(!drag||event.pointerId!==drag.pointerId)return;
      const chosen=drag.target,active=drag.active;
      // Pointer capture retargets the native click to the group, so the gesture activates the
      // option actually under the pointer when released (with gentle magnetic tolerance around the bar).
      const released=active&&typeof document.elementFromPoint==='function'?targetAt(event.clientX,event.clientY,true):chosen;
      if(active)suppressNextClick();
      done();
      // Snap smoothly with spring transition onto the released option (or back if outside).
      if(active&&released&&!released.disabled){group._segPending=released;place(group,released);}
      // Applied after the native click that follows this pointerup, so it is not swallowed.
      if(active&&released)setTimeout(()=>{
        if(!released.isConnected){group._segPending=null;return;}
        if(released.disabled){group._segPending=null;place(group);return;}
        released.click();
        // If the option refused or failed the change, snap the preview pill back to the real selection
        // instead of leaving it animated onto an option that never became active.
        setTimeout(()=>{
          if(group._segPending===released)group._segPending=null;
          if(!released.isConnected)return;
          if(released.getAttribute('aria-pressed')==='true'||released.getAttribute('aria-selected')==='true')return;
          if(group.classList.contains('seg-dragging'))return;
          place(group);
        },400);
      },0);
      // Released far outside the bar or over a disabled option: no click is coming, so restore the pill now.
      if(active&&!released){group._segPending=null;place(group);}
    }
    function cancel(){if(drag){group._segPending=null;suppressNextClick();done();place(group);}}
    group.addEventListener('pointerdown',event=>{
      if(event.button!==0||event.buttons===0)return;
      group._segPending=null;
      // A lost pointerup leaves the previous gesture open; a new press on the same pointer starts over
      // instead of being ignored until the fallback timer fires.
      if(drag){if(event.pointerId!==drag.pointerId)return;done();}
      const button=event.target.closest('button');
      if(!button||button.parentElement!==group||button.disabled||event.target.closest('.engine-profile-chip-more'))return;
      const vertical=isVerticalBar(group);
      const activeBtn=buttonsOf(group).find(el=>el.getAttribute('aria-pressed')==='true'||el.getAttribute('aria-selected')==='true')||button;
      let grabX=button.offsetWidth*0.5,grabY=button.offsetHeight*0.5;
      if(button===activeBtn&&typeof group.getBoundingClientRect==='function'){
        const gRect=group.getBoundingClientRect();
        grabX=Math.max(8,Math.min(activeBtn.offsetWidth-8,(event.clientX-gRect.left)-activeBtn.offsetLeft));
        grabY=Math.max(6,Math.min(activeBtn.offsetHeight-6,(event.clientY-gRect.top)-activeBtn.offsetTop));
      }
      drag={pointerId:event.pointerId,x:event.clientX,y:event.clientY,start:button,target:button,active:false,vertical,grabX,grabY,curX:activeBtn.offsetLeft,curY:activeBtn.offsetTop,targetX:activeBtn.offsetLeft,targetY:activeBtn.offsetTop,overshoot:0,raf:0,lastFrame:0};
      stale(drag);
      document.addEventListener('pointermove',move,true);
      document.addEventListener('pointerup',up,true);
      document.addEventListener('pointercancel',cancel,true);
      window.addEventListener('blur',lostFocus,true);
    });
  };
  const attach=group=>{
    if(group.dataset.segmented)return;group.dataset.segmented='1';
    const pill=document.createElement('span');pill.className='seg-pill';pill.setAttribute('aria-hidden','true');group.prepend(pill);
    new MutationObserver(()=>place(group)).observe(group,{subtree:true,attributes:true,attributeFilter:['aria-pressed','aria-selected']});
    if(window.ResizeObserver)new ResizeObserver(()=>place(group)).observe(group);
    enableDrag(group,place);
    // First placement without a slide from the left edge.
    pill.classList.add('seg-instant');place(group);requestAnimationFrame(()=>requestAnimationFrame(()=>pill.classList.remove('seg-instant')));
  };
  const syncAll=()=>{for(const group of document.querySelectorAll('[data-segmented]'))if(group.offsetWidth)place(group);};
  const scan=()=>{document.querySelectorAll(groups).forEach(attach);syncAll();};
  scan();
  // Groups made after this first scan (the agent mode selector is built once the core answers) attach
  // themselves through this; without it their pill only appeared after some window opened.
  window.VALSegmented={scan};
  // The web font changes every button's width once it loads: place the pills again then.
  document.fonts?.ready?.then(()=>requestAnimationFrame(syncAll));
  // Event-driven refresh when windows/sections open or the viewport changes (no global MutationObserver or polling timer).
  // A window that opens places its pills at once, without sliding: one frame later (as before) they slid
  // in from where they were while the window faded in, a twitch on every opening.
  document.addEventListener('fw:open',event=>{
    const inside=[...(event.target.querySelectorAll?.(groups)||[])];
    inside.forEach(attach);
    for(const group of inside){const pill=group.querySelector(':scope>.seg-pill');if(!pill)continue;pill.classList.add('seg-instant');place(group);requestAnimationFrame(()=>requestAnimationFrame(()=>pill.classList.remove('seg-instant')));}
    requestAnimationFrame(scan);
  },true);
  document.addEventListener('toggle',()=>requestAnimationFrame(syncAll),true);
  window.addEventListener('resize',()=>requestAnimationFrame(syncAll));
}
setupSegmentedSliders();
// Arrow-key navigation across horizontal toolbars (composer controls, segmented bars, action rows)
// so keyboard users can move with Left/Right/Home/End in addition to Tab.
document.addEventListener('keydown',event=>{
  if(!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End'].includes(event.key))return;
  const active=document.activeElement;
  if(!active||active.matches('input,textarea,select,[contenteditable]'))return;
  const container=active.closest('.composer-tools,.project-strip,[data-segmented],.remote-context-actions,.remote-api-bar');
  if(!container)return;
  const items=[...container.querySelectorAll('button:not(:disabled)')].filter(el=>!el.hidden&&el.offsetWidth>0&&el.offsetHeight>0);
  const idx=items.indexOf(active);
  if(idx<0||items.length<2)return;
  const rtl=document.documentElement.dir==='rtl';
  const prevKey=rtl?'ArrowRight':'ArrowLeft',nextKey=rtl?'ArrowLeft':'ArrowRight';
  let next=-1;
  if(event.key===prevKey||event.key==='ArrowUp')next=(idx-1+items.length)%items.length;
  else if(event.key===nextKey||event.key==='ArrowDown')next=(idx+1)%items.length;
  else if(event.key==='Home')next=0;
  else if(event.key==='End')next=items.length-1;
  if(next>=0&&next!==idx){event.preventDefault();items[next].focus({preventScroll:true});}
});
// Screen-reader names of the page regions (sidebar, chat, composer): set here because the chat region is
// deliberately not observed by the translator (its content is the conversation).
function translateRegionLabels(){for(const el of document.querySelectorAll('[data-ui-aria]'))el.setAttribute('aria-label',uiText(el.dataset.uiAria));}
