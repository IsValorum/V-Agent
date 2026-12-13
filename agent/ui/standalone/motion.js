/* One motion policy for menu geometry; never observes streamed chat text. */
(()=>{
  const reduce=matchMedia('(prefers-reduced-motion: reduce)'),running=new WeakMap(),original=new WeakMap(),targets=new WeakMap();
  const timing={duration:620,easing:'cubic-bezier(.22,1,.36,1)'};
  const snappy=(cap=240)=>({duration:Math.min(timing.duration,cap),easing:'cubic-bezier(.22,1,.36,1)'});
  function setDuration(value){const duration=Number(value);if(!Number.isInteger(duration)||duration<100||duration>1600)return;timing.duration=duration;document.documentElement.style.setProperty('--motion-duration',duration+'ms');}
  const visibility=new WeakMap();
  function cancelVisibility(el){const old=visibility.get(el);visibility.delete(el);old?.cancel();}
  // Clear data-motion synchronously on finish/cancel so there is never a 1-frame post-animation pop.
  function settle(el,motion){el.dataset.motion='1';const done=()=>{if(visibility.get(el)!==motion||motion.playState==='finished')delete el.dataset.motion;};if(typeof motion.addEventListener==='function'){motion.addEventListener('finish',done);motion.addEventListener('cancel',done);}else motion.finished?.then?.(done,done);}
  function showPopover(el,position){
    const visible=el.matches(':popover-open'),closing=el.dataset.motionClosing==='true';
    if(visible&&!closing)return;
    const current=visible?getComputedStyle(el):null;
    cancelVisibility(el);delete el.dataset.motionClosing;
    if(!visible)el.showPopover();
    if(typeof position==='function')position();
    if(reduce.matches||!el.animate)return;
    const offset=el.dataset.side==='below'?'translate3d(0,-5px,0) scale(.97)':'translate3d(0,6px,0) scale(.97)';
    const from=visible?{opacity:current.opacity,transform:current.transform}:{opacity:0,transform:offset};
    const motion=el.animate([from,{opacity:1,transform:'translate3d(0,0,0) scale(1)'}],{...timing,fill:'backwards'});visibility.set(el,motion);
    motion.onfinish=()=>{if(visibility.get(el)===motion)visibility.delete(el);};
    settle(el,motion);
  }
  function hidePopover(el,finished=()=>{},immediate=false){
    if(!el.matches(':popover-open')){finished();return;}
    if(el.dataset.motionClosing==='true'&&!immediate)return;
    const current=getComputedStyle(el),from={opacity:current.opacity,transform:current.transform};
    cancelVisibility(el);
    const finish=()=>{delete el.dataset.motionClosing;if(el.matches(':popover-open'))el.hidePopover();finished();};
    if(immediate||reduce.matches||!el.animate){finish();return;}
    el.dataset.motionClosing='true';
    const motion=el.animate([from,{opacity:0,transform:el.dataset.side==='below'?'translate3d(0,-5px,0) scale(.97)':'translate3d(0,6px,0) scale(.97)'}],{...timing,fill:'forwards'});visibility.set(el,motion);settle(el,motion);
    motion.onfinish=()=>{if(visibility.get(el)!==motion)return;visibility.delete(el);finish();};
  }
  window.VALMotion={showPopover,hidePopover,setDuration};
  function stop(el){
    const motion=running.get(el);if(!motion)return;
    running.delete(el);motion.cancel();el.style.overflow=original.get(el)??'';el.style.willChange='';original.delete(el);
  }
  function resize(el,start,end,finish){
    stop(el);
    if(reduce.matches||!el.animate||Math.abs(end-start)<1){finish?.();return;}
    const previous=el.style.overflow;original.set(el,previous);el.style.overflow='hidden';el.style.willChange='height';
    const motion=el.animate([{height:start+'px'},{height:end+'px'}],snappy(220));running.set(el,motion);
    motion.onfinish=()=>{if(running.get(el)!==motion)return;el.style.overflow=previous;el.style.willChange='';running.delete(el);original.delete(el);finish?.();};
    motion.oncancel=()=>{if(running.get(el)!==motion)return;el.style.overflow=previous;el.style.willChange='';running.delete(el);original.delete(el);};
  }
  document.addEventListener('click',event=>{
    const summary=event.target.closest('summary');
    if(summary&&summary.parentElement.matches('#drawer details,#composerControls details,#chat details,#engineMetrics,#engineMetrics details')&&!reduce.matches){
      if(event.defaultPrevented)return;
      event.preventDefault();
      const details=summary.parentElement,start=details.getBoundingClientRect().height;
      const next=!(targets.get(details)??details.open);targets.set(details,next);
      stop(details);details.open=true;
      const end=next?details.getBoundingClientRect().height:summary.getBoundingClientRect().height;
      resize(details,start,end,()=>{details.open=next;targets.delete(details);});return;
    }
  },true);
})();

/* A section the user unfolds is brought into view: opening "Execution limits" or "Connections" at the bottom of a
   window used to leave what opened below the edge. Only for a summary the user just clicked or pressed (sections the
   interface opens by itself never move the view), after the unfold animation, and only as far as needed. */
(()=>{
  let pressed=null;
  const mark=event=>{const summary=event.target.closest&&event.target.closest('summary');pressed=summary?{summary,at:performance.now()}:pressed;};
  document.addEventListener('click',mark,true);
  document.addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' ')mark(event);},true);
  document.addEventListener('toggle',event=>{
    const details=event.target;
    if(!(details instanceof HTMLDetailsElement)||!details.open||!pressed)return;
    if(pressed.summary.parentElement!==details||performance.now()-pressed.at>1500)return;
    pressed=null;
    const reduce=matchMedia('(prefers-reduced-motion: reduce)').matches;
    setTimeout(()=>{
      if(!details.open||!details.isConnected)return;
      const box=details.getBoundingClientRect(),view=window.innerHeight;
      // Taller than the screen: its top is what matters; otherwise its bottom must be visible.
      details.scrollIntoView({block:box.height>view*0.8?'start':'nearest',behavior:reduce?'auto':'smooth'});
    },reduce?0:260);
  },true);
})();

/* Silky interpolated wheel scrolling for menus, drawers, settings and floating windows:
   Windows mouse wheels jump ~100 px per notch on inner scroll containers; interpolating those coarse
   steps with exponential damping makes scrolling feel fluid (60–120 FPS) while leaving fine trackpad
   gestures and reduced-motion untouched. */
(()=>{
  const reduce=matchMedia('(prefers-reduced-motion: reduce)');
  const SCROLLER_SEL='.fw-body,.drawer-body,.controls-body,.settings-navigation,.agent-small-menu,.conv-list,.dlg-body,.browser-start,#browserListItems';
  const active=new Map();
  let raf=0,lastTs=0;
  function findScroller(node,dy){
    let el=node&&node.nodeType===1?node:node?.parentElement;
    while(el&&el!==document.body&&el!==document.documentElement){
      const max=el.scrollHeight-el.clientHeight;
      if(max>1&&((dy>0&&el.scrollTop<max-0.5)||(dy<0&&el.scrollTop>0.5))){
        if(el.matches&&el.matches(SCROLLER_SEL))return el;
        const ov=getComputedStyle(el).overflowY;
        if(ov==='auto'||ov==='scroll')return null;
      }
      el=el.parentElement;
    }
    return null;
  }
  function step(ts){
    const dt=lastTs?Math.min(48,Math.max(4,ts-lastTs)):16;
    lastTs=ts;
    const factor=1-Math.exp(-dt*0.0155);
    for(const [el,st] of active){
      if(!el.isConnected){active.delete(el);continue;}
      const max=el.scrollHeight-el.clientHeight;
      st.target=Math.max(0,Math.min(max,st.target));
      const diff=st.target-st.pos;
      if(Math.abs(diff)<0.45){
        el.scrollTop=st.target;
        active.delete(el);
      }else{
        st.pos+=diff*factor;
        el.scrollTop=st.pos;
      }
    }
    if(active.size)raf=requestAnimationFrame(step);
    else{raf=0;lastTs=0;}
  }
  document.addEventListener('wheel',ev=>{
    if(reduce.matches||ev.ctrlKey||ev.metaKey||ev.shiftKey||ev.defaultPrevented)return;
    if(Math.abs(ev.deltaX)>Math.abs(ev.deltaY))return;
    // Let high-resolution trackpad gestures scroll natively; smooth only notched mouse wheels.
    let dy=ev.deltaY;
    if(ev.deltaMode===1)dy*=32;
    else if(ev.deltaMode===2)dy*=320;
    else if(Math.abs(dy)<44)return;
    const scroller=findScroller(ev.target,dy);
    if(!scroller)return;
    ev.preventDefault();
    const max=scroller.scrollHeight-scroller.clientHeight;
    const cur=active.get(scroller);
    const pos=cur?cur.pos:scroller.scrollTop;
    const base=cur?cur.target:scroller.scrollTop;
    const target=Math.max(0,Math.min(max,base+dy));
    active.set(scroller,{pos,target});
    if(!raf)raf=requestAnimationFrame(step);
  },{passive:false});
  document.addEventListener('pointerdown',ev=>{
    const el=ev.target&&ev.target.closest?ev.target.closest(SCROLLER_SEL):null;
    if(el&&active.has(el))active.delete(el);
  },{passive:true});
})();
