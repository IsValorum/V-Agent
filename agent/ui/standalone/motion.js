/* One motion policy for menu geometry; never observes streamed chat text. */
(()=>{
  const reduce=matchMedia('(prefers-reduced-motion: reduce)'),running=new WeakMap(),original=new WeakMap(),targets=new WeakMap();
  const timing={duration:620,easing:'cubic-bezier(.22,1,.36,1)'};
  const snappy=(cap=240)=>({duration:Math.min(timing.duration,cap),easing:'cubic-bezier(.22,1,.36,1)'});
  function setDuration(value){const duration=Number(value);if(!Number.isInteger(duration)||duration<100||duration>1600)return;timing.duration=duration;document.documentElement.style.setProperty('--motion-duration',duration+'ms');}
  const visibility=new WeakMap();
  function cancelVisibility(el){
    const old=visibility.get(el);visibility.delete(el);
    if(old){try{old.cancel();}catch{}}
    if(typeof el.getAnimations==='function'){for(const anim of el.getAnimations()){try{anim.cancel();}catch{}}}
  }
  // Clear data-motion synchronously on finish/cancel so there is never a 1-frame post-animation pop.
  function settle(el,motion){el.dataset.motion='1';const done=()=>{if(visibility.get(el)===motion||!visibility.has(el))delete el.dataset.motion;};if(typeof motion.addEventListener==='function'){motion.addEventListener('finish',done);motion.addEventListener('cancel',done);}else motion.finished?.then?.(done,done);}
  function showPopover(el,position){
    const visible=el.matches(':popover-open'),closing=el.dataset.motionClosing==='true';
    if(visible&&!closing)return;
    const current=visible?getComputedStyle(el):null;
    cancelVisibility(el);delete el.dataset.motionClosing;
    if(el.inert)el.inert=false;
    if(!visible)el.showPopover();
    if(typeof position==='function')position();
    if(reduce.matches||!el.animate)return;
    const offset=el.dataset.side==='below'?'translate3d(0,-5px,0) scale(.97)':'translate3d(0,6px,0) scale(.97)';
    const from=visible?{opacity:current.opacity,transform:current.transform}:{opacity:0,transform:offset};
    const motion=el.animate([from,{opacity:1,transform:'translate3d(0,0,0) scale(1)'}],{...snappy(200),fill:'backwards'});visibility.set(el,motion);
    motion.onfinish=()=>{if(visibility.get(el)===motion)visibility.delete(el);};
    settle(el,motion);
  }
  function hidePopover(el,finished=()=>{},immediate=false){
    if(!el.matches(':popover-open')){cancelVisibility(el);delete el.dataset.motionClosing;if(el.inert)el.inert=false;finished();return;}
    if(el.dataset.motionClosing==='true'&&!immediate)return;
    const current=getComputedStyle(el),from={opacity:current.opacity,transform:current.transform};
    cancelVisibility(el);
    const finish=()=>{delete el.dataset.motionClosing;if(el.inert)el.inert=false;if(el.matches(':popover-open'))el.hidePopover();finished();};
    if(immediate||reduce.matches||!el.animate){finish();return;}
    el.dataset.motionClosing='true';
    el.inert=true;
    const motion=el.animate([from,{opacity:0,transform:el.dataset.side==='below'?'translate3d(0,-5px,0) scale(.97)':'translate3d(0,6px,0) scale(.97)'}],{...snappy(180),fill:'forwards'});visibility.set(el,motion);settle(el,motion);
    motion.onfinish=()=>{if(visibility.get(el)!==motion)return;visibility.delete(el);finish();try{motion.cancel();}catch{}};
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
    // Every disclosure (settings, dialogs, library, sidebar and live chat) uses the same height animation.
    // A thinking block that is still streaming updates on its own; leave that one alone.
    if(summary&&summary.parentElement.matches('details:not(.think[data-streaming="true"])')&&!reduce.matches){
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

/* Richer entrances use the vendored Motion runtime (motion-engine.js). Motion is optional on purpose:
   without it, or with reduced motion, elements simply stay visible. Durations follow the same
   --motion-duration preference as the CSS and Web Animations policy above. */
(()=>{
  const reduce=matchMedia('(prefers-reduced-motion: reduce)'),entries=new WeakMap(),toasts=new WeakMap(),toastCleanups=new WeakMap();
  function factor(){
    const raw=parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--motion-duration'));
    return Number.isFinite(raw)&&raw>0?Math.max(.16,Math.min(2.6,raw/620)):1;
  }
  function milliseconds(value){
    if(!(value>0))return 0;
    return Math.max(40,scaled(value));
  }
  function scaled(value){return Math.max(0,Math.round(value*factor()));}
  function enabled(){return !reduce.matches&&!!window.Motion?.animate;}
  function stop(animation){
    if(!animation)return;
    try{animation.stop();}catch{try{animation.cancel?.();}catch{}}
  }
  function runAnimate(target,keyframes,options){
    try{return window.Motion.animate(target,keyframes,options);}catch{return null;}
  }
  function spring(base,bounce){return {type:'spring',visualDuration:milliseconds(base)/1000,bounce};}
  function release(el,animation){
    if(!animation?.finished)return;
    animation.finished.then(()=>{if(entries.get(el)===animation)entries.delete(el);},()=>{});
  }
  function enter(el,{y=10,x=0,scale=1,delay=0,base=380,bounce=.22}={}){
    if(!el||!enabled())return null;
    stop(entries.get(el));entries.delete(el);
    const start=`translate3d(${x}px,${y}px,0)`+(scale===1?'':` scale(${scale})`);
    const end='translate3d(0px,0px,0px)'+(scale===1?'':' scale(1)');
    const animation=runAnimate(el,{opacity:[0,1],transform:[start,end]},{...spring(base,bounce),delay:scaled(delay)/1000});
    if(!animation)return null;
    entries.set(el,animation);release(el,animation);
    return animation;
  }
  function staggerIn(elements,{y=8,scale=1,base=330,bounce=.22,each=.026,limit=18,delay=0}={}){
    if(!enabled())return null;
    const all=Array.from(elements||[]).filter(el=>el&&el.isConnected);
    if(!all.length)return null;
    const targets=all.slice(0,limit);
    for(const el of targets){stop(entries.get(el));entries.delete(el);}
    const start=`translate3d(0px,${y}px,0px)`+(scale===1?'':` scale(${scale})`);
    const end='translate3d(0px,0px,0px)'+(scale===1?'':' scale(1)');
    const step=scaled(each*1000)/1000;
    let staggerDelay=0;
    try{if(window.Motion.stagger)staggerDelay=window.Motion.stagger(step,{startDelay:scaled(delay)/1000});}catch{}
    const animation=runAnimate(targets,{opacity:[0,1],transform:[start,end]},
      {...spring(base,bounce),delay:staggerDelay});
    if(!animation)return null;
    for(const el of targets)entries.set(el,animation);
    if(animation.finished)animation.finished.then(()=>{for(const el of targets)if(entries.get(el)===animation)entries.delete(el);},()=>{});
    return animation;
  }
  function releaseToast(el){
    const timer=toastCleanups.get(el);
    if(timer){clearTimeout(timer);toastCleanups.delete(el);}
    const current=toasts.get(el);
    if(current){stop(current.animation);toasts.delete(el);}
    if(el)delete el.dataset.motionClosing;
  }
  function clearToastStyles(el){
    if(!el?.style)return;
    el.style.opacity='';el.style.transform='';
  }
  function scheduleToastCleanup(el){
    const timer=setTimeout(()=>{
      toastCleanups.delete(el);
      if(!toasts.has(el))clearToastStyles(el);
    },0);
    toastCleanups.set(el,timer);
  }
  function toastIn(el){
    if(!el)return null;
    const previous=getComputedStyle(el);
    const visibleOpacity=parseFloat(previous.opacity), visibleTransform=previous.transform;
    const from=visibleOpacity>0.05&&visibleTransform&&visibleTransform!=='none'
      ?{opacity:previous.opacity,transform:visibleTransform}
      :{opacity:0,transform:`translate3d(${getComputedStyle(el).getPropertyValue('--toast-shift').trim()||'-50%'},16px,0)`};
    releaseToast(el);
    if(!enabled()){clearToastStyles(el);return null;}
    const shift=getComputedStyle(el).getPropertyValue('--toast-shift').trim()||'-50%';
    const animation=runAnimate(el,{opacity:[from.opacity,1],transform:[from.transform,`translate3d(${shift},0,0)`]},spring(340,.24));
    if(!animation){clearToastStyles(el);return null;}
    toasts.set(el,{animation,closing:false});
    if(animation.finished)animation.finished.then(()=>{
      const current=toasts.get(el);if(current?.animation===animation&&!current.closing)toasts.delete(el);
    },()=>{});
    return animation;
  }
  function toastOut(el,finished){
    if(!el){finished?.();return null;}
    if(el.dataset.motionClosing==='true')return null;
    releaseToast(el);
    if(!enabled()){clearToastStyles(el);finished?.();return null;}
    el.dataset.motionClosing='true';
    const shift=getComputedStyle(el).getPropertyValue('--toast-shift').trim()||'-50%';
    const animation=runAnimate(el,{opacity:0,transform:`translate3d(${shift},12px,0)`},
      {type:'tween',duration:milliseconds(170)/1000,ease:[.32,0,.67,0]});
    if(!animation){delete el.dataset.motionClosing;clearToastStyles(el);finished?.();return null;}
    toasts.set(el,{animation,closing:true});
    animation.finished.then(()=>{
      if(toasts.get(el)?.animation!==animation)return;
      toasts.delete(el);delete el.dataset.motionClosing;clearToastStyles(el);finished?.();
      scheduleToastCleanup(el);
    },()=>{});
    return animation;
  }
  window.VALMotion={...(window.VALMotion||{}),enter,staggerIn,toastIn,toastOut};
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
    if(details.matches('details.think[data-streaming="true"]')){pressed=null;return;}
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
