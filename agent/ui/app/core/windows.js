/* Floating, non-modal panels: automatic tiling, persisted sizes and motion. */
(()=>{
  const MIN_WIDTH=240,MIN_HEIGHT=180,EDGE=12,GAP=12,TOP=64;
  const DEFAULTS={settings:{width:860,height:660},model:{width:490,height:680},engineConfig:{width:440,height:340},engineOptions:{width:440,height:420},transfer:{width:500,height:440},tools:{width:490,height:620},project:{width:420,height:420},import:{width:500,height:660},console:{width:680,height:450},browser:{width:540,height:700},models:{width:1080,height:720},goal:{width:380,height:320},plan:{width:380,height:340}};
  const AUTO_HEIGHT=new Set(['engineConfig','engineOptions','transfer','goal','plan']);
  const entries=new Map(),sizes={},dirtySizes=new Set(),animationsMap=new WeakMap(),layoutAnims=new WeakMap(),reduce=matchMedia('(prefers-reduced-motion: reduce)');
  let layer=null,stack=75,saveTimer=0,saving=false,saveAgain=false,prefsLoaded=false,needsSave=false,retried=false,orderCounter=0,layoutTimer=0;
  let animateWindows=true;
  try{animateWindows=localStorage.getItem('valWindowAnimations')!=='0';}catch{}
  function cssZoom(){return window.__valCssZoom||1;}
  function vw(){return innerWidth/cssZoom();}
  function vh(){return innerHeight/cssZoom();}
  function vrect(el){const r=el.getBoundingClientRect(),z=cssZoom();return z===1?r:{left:r.left/z,top:r.top/z,right:r.right/z,bottom:r.bottom/z,width:r.width/z,height:r.height/z};}
  function clamp(value,min,max){return Math.max(min,Math.min(max,value));}
  function ensureLayer(){
    if(layer&&layer.isConnected)return layer;
    layer=document.getElementById('floatLayer');
    if(!layer){layer=document.createElement('div');layer.id='floatLayer';document.body.append(layer);}
    return layer;
  }
  function startTop(){return vw()<=760?56:TOP;}
  // The free band between the sidebar and the browser dock. Each sits on either side depending on the
  // writing direction (in Arabic the sidebar is on the right and the dock on the left), so the side is
  // read from where the element really is, not assumed.
  function area(){
    const width=vw(),height=vh();
    let left=EDGE,right=width-EDGE;
    const sidebar=document.getElementById('sidebar');
    if(width>760&&sidebar){
      const box=vrect(sidebar);
      if(box.width>0&&box.right>0&&box.left<width){
        if(box.left+box.width/2<width/2)left=Math.max(left,Math.round(box.right+GAP));
        else right=Math.min(right,Math.round(box.left-GAP));
      }
    }
    const dock=document.body.classList.contains('browser-open')?document.getElementById('browserDock'):null;
    if(dock&&!dock.hidden){
      const box=vrect(dock);
      if(box.width>0){
        if(box.left+box.width/2>=width/2)right=Math.min(right,box.left-GAP);
        else left=Math.max(left,box.right+GAP);
      }
    }
    const top=startTop(),bottom=height-EDGE;
    return {left,top,right:Math.max(left+MIN_WIDTH,right),bottom:Math.max(top+MIN_HEIGHT,bottom)};
  }
  function naturalHeight(item,targetWidth){
    const header=item.el.querySelector('.fw-head,.drawer-head,.controls-head,.dlg-head');
    const body=item.el.querySelector('.fw-body');
    if(!body)return null;
    const prevElW=item.el.style.width,prevElH=item.el.style.height,prevBodyH=body.style.height,prevBodyFlex=body.style.flex;
    if(targetWidth)item.el.style.width=targetWidth+'px';
    item.el.style.height='auto';body.style.height='auto';body.style.flex='0 0 auto';
    const measured=Math.ceil((header?header.offsetHeight:44)+body.scrollHeight+12);
    item.el.style.width=prevElW;item.el.style.height=prevElH;body.style.height=prevBodyH;body.style.flex=prevBodyFlex;
    return Number.isFinite(measured)&&measured>0?measured:null;
  }
  function sizeFor(id){
    const box=sizes[id]||DEFAULTS[id]||{width:360,height:420};
    const w=clamp(Math.round(box.width),MIN_WIDTH,Math.max(MIN_WIDTH,vw()-EDGE*2));
    let h=box.height;
    const item=entries.get(id);
    if(AUTO_HEIGHT.has(id)&&item&&!item.userSized&&!sizes[id]&&!item.el.hidden){
      const nat=naturalHeight(item,w);
      if(nat)h=nat;
    }
    return {width:w,height:clamp(Math.round(h),MIN_HEIGHT,Math.max(MIN_HEIGHT,vh()-startTop()-EDGE))};
  }
  function motionDuration(){
    const raw=getComputedStyle(document.documentElement).getPropertyValue('--motion-duration').trim();
    const value=parseFloat(raw);
    return Number.isFinite(value)?Math.max(0,value):620;
  }
  // Windows are a fraction of the chosen speed. The ratios are the caps this had at the default 620 ms
  // (240 / 180 / 280 ms), so the default looks exactly as before and every other speed scales with it:
  // the caps themselves made the slider do nothing above 240 ms.
  function motionPart(ms){return Math.round(motionDuration()*ms/620);}
  function cancelAnim(el){
    const animation=animationsMap.get(el);
    if(animation){try{animation.cancel();}catch{}animationsMap.delete(el);}
    el.style.opacity='';el.style.transform='';
  }
  // Clear data-motion synchronously when animations settle so there is no 1-frame flicker.
  function track(el,animation){
    el.dataset.motion='1';
    const done=()=>{if(!animationsMap.has(el)&&!layoutAnims.has(el))delete el.dataset.motion;};
    if(typeof animation.addEventListener==='function'){animation.addEventListener('finish',done);animation.addEventListener('cancel',done);}else animation.finished?.then?.(done,done);
  }
  function animateIn(el){
    if(!animateWindows||reduce.matches||!el.animate)return;
    cancelAnim(el);
    // Fade and a small slide only. A scale() made WebView2 draw the whole window's text at another size
    // while it opened and redraw it sharp at the end, which looked like a flicker every time settings opened.
    // fill:backwards holds the first frame (invisible) until the animation really starts.
    const animation=el.animate([{opacity:0,transform:'translate3d(0,8px,0)'},{opacity:1,transform:'translate3d(0,0,0)'}],
      {duration:motionPart(240),easing:'cubic-bezier(.22,1,.36,1)',fill:'backwards'});
    animationsMap.set(el,animation);
    animation.onfinish=()=>{if(animationsMap.get(el)===animation)animationsMap.delete(el);};
    track(el,animation);
  }
  function animateOut(el,finished){
    if(!animateWindows||reduce.matches||!el.animate){finished();return;}
    cancelAnim(el);
    const animation=el.animate([{opacity:1,transform:'translate3d(0,0,0)'},{opacity:0,transform:'translate3d(0,8px,0)'}],
      {duration:motionPart(180),easing:'cubic-bezier(.32,0,.67,0)',fill:'forwards'});
    animationsMap.set(el,animation);
    // Held invisible until hidden, then dropped (a held animation would keep a reopened window transparent).
    animation.onfinish=()=>{if(animationsMap.get(el)!==animation)return;animationsMap.delete(el);finished();try{animation.cancel();}catch{}};
    track(el,animation);
  }
  function cancelLayout(el){
    const animation=layoutAnims.get(el);
    if(animation){try{animation.cancel();}catch{}layoutAnims.delete(el);}
    el.style.transformOrigin='';
  }
  function animateLayout(el,from,to){
    if(!animateWindows||reduce.matches||!el.animate)return;
    const duration=motionPart(280);
    if(duration<10)return;
    // Only the position glides. Animating the size with scale() squashed and stretched the whole window,
    // text included, for a moment every time its content grew or shrank (it looked like a flicker);
    // a new size now applies at once.
    const dx=from.left-to.left,dy=from.top-to.top;
    if(Math.abs(dx)<1&&Math.abs(dy)<1)return;
    cancelLayout(el);
    const animation=el.animate([
      {transform:`translate3d(${dx}px,${dy}px,0)`},
      {transform:'translate3d(0,0,0)'}
    ],{duration,easing:'cubic-bezier(.22,1,.36,1)'});
    layoutAnims.set(el,animation);
    const clear=()=>{if(layoutAnims.get(el)===animation){layoutAnims.delete(el);el.style.transformOrigin='';}};
    animation.onfinish=clear;
    animation.oncancel=clear;
    track(el,animation);
  }
  function freezeLayout(item){
    const animation=layoutAnims.get(item.el);
    if(!animation)return;
    const rect=vrect(item.el);
    animation.cancel();layoutAnims.delete(item.el);
    item.el.style.transformOrigin='';
    if(!animationsMap.has(item.el))delete item.el.dataset.motion;
    item.el.style.left=rect.left+'px';item.el.style.top=rect.top+'px';
    item.el.style.width=rect.width+'px';item.el.style.height=rect.height+'px';
  }
  // Goal and plan panels are dropdowns anchored under their top-bar buttons, not tiled windows.
  function placeDropdown(id,item,buttonId,animate){
    const box=sizes[id]||DEFAULTS[id];
    const width=clamp(Math.round(box.width),MIN_WIDTH,Math.max(MIN_WIDTH,vw()-EDGE*2));
    let height=box.height;
    if(AUTO_HEIGHT.has(id)&&!item.userSized&&!sizes[id]){
      const nat=naturalHeight(item,width);
      if(nat)height=nat;
    }
    const button=document.getElementById(buttonId);
    const rect=button&&button.getClientRects?.().length?vrect(button):null;
    const top=Math.round(rect&&rect.width>0?rect.bottom+8:startTop()+4);
    let left=Math.round(rect&&rect.width>0?rect.right-width:vw()-EDGE-width);
    left=clamp(left,EDGE,Math.max(EDGE,vw()-EDGE-width));
    const maxHeight=Math.max(MIN_HEIGHT,vh()-top-EDGE);
    height=clamp(Math.round(height),MIN_HEIGHT,maxHeight);
    const prev=animate&&!item.entering?vrect(item.el):null;
    item.el.style.width=width+'px';
    item.el.style.height=height+'px';
    item.el.style.left=left+'px';
    item.el.style.top=top+'px';
    item.el.style.right='auto';item.el.style.bottom='auto';
    item.el.style.maxWidth='none';item.el.style.maxHeight='none';
    item.el.style.minHeight=Math.min(160,maxHeight)+'px';
    if(prev&&prev.width>0&&prev.height>0)animateLayout(item.el,prev,{left,top,width,height});
  }
  function arrange(animate=true){
    const open=[...entries.values()].filter(item=>!item.el.hidden&&!item.closing);
    if(!animate)for(const item of open)cancelLayout(item.el);
    if(!open.length)return;
    open.sort((a,b)=>(a.order||0)-(b.order||0));
    const goal=open.find(item=>item.id==='goal');
    if(goal)placeDropdown('goal',goal,'openGoal',animate);
    const plan=open.find(item=>item.id==='plan');
    if(plan)placeDropdown('plan',plan,'openPlan',animate);
    const tiled=open.filter(item=>item.id!=='goal'&&item.id!=='plan');
    if(!tiled.length)return;
    const box=area(),width=Math.max(MIN_WIDTH,box.right-box.left),height=Math.max(MIN_HEIGHT,box.bottom-box.top);
    const rows=[];let row=null,used=0;
    for(const item of tiled){
      const desired=sizeFor(item.id);
      if(row&&used+GAP+desired.width>width){rows.push(row);row=null;used=0;}
      if(!row)row={items:[],widths:[],heights:[],total:0};
      const itemWidth=Math.min(desired.width,width);
      if(row.items.length)used+=GAP;
      used+=itemWidth;
      row.items.push(item);row.widths.push(itemWidth);row.heights.push(desired.height);row.total+=itemWidth;
    }
    if(row)rows.push(row);
    const gaps=(rows.length-1)*GAP;
    const maxHeights=rows.map(current=>Math.max(...current.heights));
    const desiredTotal=maxHeights.reduce((sum,value)=>sum+value,0)+gaps;
    // If the stack cannot fit, give every row an equal slice of the free height.  The old proportional
    // scale still forced MIN_HEIGHT on each row, so the last rows ended below the viewport and could not
    // be reached (the float layer is not scrollable).  When everything fits this is exactly Infinity.
    const perRow=desiredTotal>height?Math.max(1,Math.floor((height-gaps)/Math.max(1,rows.length))):Infinity;
    const before=new Map();
    if(animate)for(const current of rows)for(const item of current.items){
      if(item.entering)continue;
      const rect=vrect(item.el);
      if(rect.width>0&&rect.height>0)before.set(item,{left:rect.left,top:rect.top,width:rect.width,height:rect.height});
    }
    let y=box.top;
    for(let index=0;index<rows.length;index++){
      const current=rows[index];
      const rowGaps=(current.items.length-1)*GAP;
      let widths=current.widths.slice();
      const sum=widths.reduce((total,value)=>total+value,0)+rowGaps;
      if(sum>width){
        const factor=(width-rowGaps)/Math.max(1,sum-rowGaps);
        widths=widths.map(value=>Math.max(160,Math.floor(value*factor)));
      }
      const rowHeight=Math.min(maxHeights[index],perRow);
      let x=box.left;
      for(let position=0;position<current.items.length;position++){
        const item=current.items[position];
        const itemHeight=Math.max(Math.min(MIN_HEIGHT,rowHeight),Math.min(current.heights[position],rowHeight));
        item.el.style.width=widths[position]+'px';
        item.el.style.height=itemHeight+'px';
        item.el.style.left=x+'px';
        item.el.style.top=y+'px';
        item.el.style.right='auto';item.el.style.bottom='auto';
        item.el.style.maxWidth='none';item.el.style.maxHeight='none';item.el.style.minHeight=Math.min(160,rowHeight)+'px';
        if(before.has(item))animateLayout(item.el,before.get(item),{left:x,top:y,width:widths[position],height:itemHeight});
        x+=widths[position]+GAP;
      }
      y+=rowHeight+GAP;
    }
  }
  function scheduleArrange(){
    clearTimeout(layoutTimer);
    layoutTimer=setTimeout(()=>arrange(),60);
  }
  // While the app window is being resized the layout is recomputed many times a second; gliding every
  // window each time made them shimmer, so they follow the new size directly.
  function scheduleResizeArrange(){
    clearTimeout(layoutTimer);
    layoutTimer=setTimeout(()=>arrange(false),60);
  }
  function raise(item){item.el.style.zIndex=String(++stack);}
  function beginDrag(item,event,handle){
    if(event.button!==0)return;
    if(event.target.closest('button,input,select,textarea,a,summary,label'))return;
    raise(item);
    const z=cssZoom(),rect=vrect(item.el),startX=event.clientX/z,startY=event.clientY/z;
    freezeLayout(item);
    const limits=area(),dpr=window.devicePixelRatio||1,liquid=document.documentElement.dataset.uiStyle==='liquid';
    let dx=0,dy=0,dragRaf=0;
    const paint=()=>{
      dragRaf=0;
      const sx=Math.round(dx*dpr)/dpr,sy=Math.round(dy*dpr)/dpr;
      if(liquid){item.el.style.left=(rect.left+sx)+'px';item.el.style.top=(rect.top+sy)+'px';}
      else item.el.style.transform=`translate3d(${sx}px,${sy}px,0)`;
    };
    const move=moveEvent=>{
      const x=clamp(rect.left+moveEvent.clientX/z-startX,limits.left-80,limits.right-80);
      const y=clamp(rect.top+moveEvent.clientY/z-startY,0,vh()-56);
      dx=x-rect.left;dy=y-rect.top;
      if(!dragRaf)dragRaf=requestAnimationFrame(paint);
    };
    const finish=()=>{
      if(dragRaf){cancelAnimationFrame(dragRaf);dragRaf=0;}
      handle.removeEventListener('pointermove',move);
      handle.removeEventListener('pointerup',finish);
      handle.removeEventListener('pointercancel',finish);
      item.el.style.transform='';
      item.el.style.left=(rect.left+dx)+'px';item.el.style.top=(rect.top+dy)+'px';
      item.el.classList.remove('fw-dragging');
      try{handle.releasePointerCapture(event.pointerId);}catch{}
    };
    item.el.classList.add('fw-dragging');
    try{handle.setPointerCapture(event.pointerId);}catch{}
    handle.addEventListener('pointermove',move);
    handle.addEventListener('pointerup',finish);
    handle.addEventListener('pointercancel',finish);
    event.preventDefault();
  }
  function beginResize(item,event,handle){
    if(event.button!==0)return;
    event.preventDefault();event.stopPropagation();raise(item);
    const z=cssZoom(),rect=vrect(item.el),startX=event.clientX/z,startY=event.clientY/z,limits=area();
    freezeLayout(item);
    item.userSized=true;
    let nextW=rect.width,nextH=rect.height,resizeRaf=0;
    const paint=()=>{resizeRaf=0;item.el.style.width=nextW+'px';item.el.style.height=nextH+'px';};
    const move=moveEvent=>{
      nextW=clamp(rect.width+moveEvent.clientX/z-startX,MIN_WIDTH,Math.max(MIN_WIDTH,limits.right-rect.left-EDGE));
      nextH=clamp(rect.height+moveEvent.clientY/z-startY,MIN_HEIGHT,Math.max(MIN_HEIGHT,vh()-rect.top-EDGE));
      if(!resizeRaf)resizeRaf=requestAnimationFrame(paint);
    };
    const finish=()=>{
      if(resizeRaf){cancelAnimationFrame(resizeRaf);resizeRaf=0;paint();}
      handle.removeEventListener('pointermove',move);
      handle.removeEventListener('pointerup',finish);
      handle.removeEventListener('pointercancel',finish);
      try{handle.releasePointerCapture(event.pointerId);}catch{}
      const box=vrect(item.el);
      sizes[item.id]={width:Math.round(box.width),height:Math.round(box.height)};
      item.el.classList.remove('fw-resizing');
      queueSave(item.id);
    };
    item.el.classList.add('fw-resizing');
    try{handle.setPointerCapture(event.pointerId);}catch{}
    handle.addEventListener('pointermove',move);
    handle.addEventListener('pointerup',finish);
    handle.addEventListener('pointercancel',finish);
  }
  function register(id,el,options={}){
    if(!el)return null;
    if(entries.has(id))return entries.get(id);
    ensureLayer();
    el.classList.add('fw');
    el.dataset.windowId=id;
    el.style.right='auto';el.style.bottom='auto';el.style.margin='0';
    if(el.parentElement!==layer)layer.append(el);
    el.hidden=true;
    const item={id,el,options,placed:false,userSized:false,closing:false,order:0};
    const header=options.header?el.querySelector(options.header):el.querySelector('.fw-head,.drawer-head,.controls-head,.dlg-head');
    if(header){header.classList.add('fw-drag');header.addEventListener('pointerdown',event=>beginDrag(item,event,header));}
    let grip=el.querySelector('.fw-resize');
    if(!grip){grip=document.createElement('span');grip.className='fw-resize';grip.title='Redimensionar';grip.setAttribute('aria-hidden','true');el.append(grip);}
    grip.addEventListener('pointerdown',event=>beginResize(item,event,grip));
    el.querySelectorAll('[data-fw-close]').forEach(button=>button.addEventListener('click',()=>close(id)));
    el.addEventListener('pointerdown',()=>raise(item),true);
    el.addEventListener('focusin',()=>raise(item));
    entries.set(id,item);
    return item;
  }
  function open(id){
    const item=entries.get(id);
    if(!item)return false;
    const wasOpen=!item.el.hidden&&!item.closing;
    if(!wasOpen){
      cancelAnim(item.el);
      item.closing=false;item.entering=true;item.el.hidden=false;item.order=++orderCounter;
      raise(item);
      arrange();
      item.entering=false;
      animateIn(item.el);
      item.options.onOpen?.();
      item.el.dispatchEvent(new CustomEvent('fw:open'));
    }else raise(item);
    return true;
  }
  function close(id){
    const item=entries.get(id);
    if(!item||item.el.hidden||item.closing)return false;
    if(item.el.contains(document.activeElement))document.activeElement.blur();
    freezeLayout(item);
    item.closing=true;item.options.onClose?.();
    item.el.dispatchEvent(new CustomEvent('fw:close'));
    arrange();
    animateOut(item.el,()=>{
      if(!item.closing)return;
      item.el.hidden=true;item.closing=false;
    });
    return true;
  }
  function toggle(id){
    const item=entries.get(id);
    if(!item)return false;
    return item.el.hidden||item.closing?open(id):close(id);
  }
  function isOpen(id){return !!entries.get(id)&&!entries.get(id).el.hidden&&!entries.get(id).closing;}
  function closeTop(){
    let best=null,top=-1;
    for(const item of entries.values()){
      if(item.el.hidden||item.closing)continue;
      const value=Number(item.el.style.zIndex)||0;
      if(value>=top){top=value;best=item;}
    }
    return best?close(best.id):false;
  }
  function reconcile(){arrange();}
  function getSize(id){return sizes[id]?{...sizes[id]}:null;}
  function setSize(id,width,height){
    if(!DEFAULTS[id])return;
    if(!Number.isInteger(width)||!Number.isInteger(height))return;
    if(width<160||width>5000||height<160||height>5000)return;
    sizes[id]={width,height};queueSave(id);
  }
  function setWindowAnimations(value){
    animateWindows=!!value;
    try{localStorage.setItem('valWindowAnimations',animateWindows?'1':'0');}catch{}
    if(!animateWindows)for(const item of entries.values()){
      cancelAnim(item.el);cancelLayout(item.el);
      if(item.closing){item.el.hidden=true;item.closing=false;}
    }
  }
  function queueSave(id){dirtySizes.add(id);clearTimeout(saveTimer);saveTimer=setTimeout(flush,420);}
  function flush(){
    clearTimeout(saveTimer);saveTimer=0;
    if(!prefsLoaded){needsSave=true;return;}
    if(saving){saveAgain=true;return;}
    const map={};
    for(const id of dirtySizes){
      const box=sizes[id];
      if(!DEFAULTS[id]||!box)continue;
      if(!Number.isInteger(box.width)||!Number.isInteger(box.height))continue;
      map[id]={width:box.width,height:box.height};
    }
    if(!Object.keys(map).length)return;
    for(const id of Object.keys(map))dirtySizes.delete(id);
    saving=true;
    fetch('/api/harness/preferences',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({windows:map})})
      .then(response=>{if(!response.ok)throw new Error('No se pudo guardar el tamaño.');return response.json();})
      .then(()=>{saving=false;retried=false;if(saveAgain){saveAgain=false;flush();}})
      .catch(()=>{for(const id of Object.keys(map))dirtySizes.add(id);saving=false;if(!retried){retried=true;setTimeout(()=>{saveAgain=false;flush();},1600);}});
  }
  function loadSizes(){
    fetch('/api/harness/preferences',{cache:'no-store'})
      .then(response=>response.ok?response.json():null)
      .then(data=>{
        const boxes=data&&data.windows;
        let migrated=true;
        try{migrated=typeof localStorage!=='undefined'&&localStorage.getItem('valUiLayoutV2')==='1';}catch{}
        if(boxes&&typeof boxes==='object')for(const [id,box] of Object.entries(boxes)){
          if(!DEFAULTS[id]||!box||dirtySizes.has(id))continue;
          if(!Number.isInteger(box.width)||!Number.isInteger(box.height))continue;
          if(box.width<160||box.width>5000||box.height<160||box.height>5000)continue;
          const d=DEFAULTS[id];
          const w=migrated?box.width:Math.max(box.width,d.width);
          const h=migrated?box.height:Math.max(box.height,d.height);
          if(!migrated&&(w!==box.width||h!==box.height)){dirtySizes.add(id);needsSave=true;}
          sizes[id]={width:w,height:h};
        }
        try{if(!migrated&&typeof localStorage!=='undefined')localStorage.setItem('valUiLayoutV2','1');}catch{}
      })
      .catch(()=>{})
      .finally(()=>{
        prefsLoaded=true;
        arrange();
        if(needsSave){needsSave=false;flush();}
      });
  }
  window.VALWindows={register,open,close,toggle,isOpen,closeTop,raise,reconcile,arrange:scheduleArrange,getSize,setSize,setWindowAnimations,load:loadSizes};
  for(const [id,element] of [['settings',document.getElementById('drawer')],['model',document.getElementById('composerControls')],['tools',document.getElementById('toolsWindow')],['console',document.getElementById('consoleWindow')],['goal',document.getElementById('goalWindow')],['plan',document.getElementById('planWindow')]])register(id,element);
  window.addEventListener('resize',scheduleResizeArrange);
  window.addEventListener('val:browser-layout',scheduleArrange);
  loadSizes();
})();
