// The chosen animation speed (Ajustes → Apariencia → Velocidad de animación, 100–1600 ms) must reach every window.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(ROOT,rel),'utf8');

// 1. Floating windows (settings, model, tools, console, engine, transfer, models…): opening, closing and gliding.
{
  const src=read('agent/ui/app/core/windows.js');
  const slice=src.slice(src.indexOf('function motionDuration(){'),src.indexOf('function freezeLayout(item){'));
  assert.ok(slice.includes('function animateIn(')&&slice.includes('function animateLayout('),'the window animations are in windows.js');
  const make=speed=>{
    const context={document:{documentElement:{}},getComputedStyle:()=>({getPropertyValue:()=>speed+'ms'}),reduce:{matches:false},animateWindows:true,animationsMap:new WeakMap(),layoutAnims:new WeakMap()};
    vm.createContext(context);
    vm.runInContext(slice+'\nglobalThis.api={animateIn,animateOut,animateLayout};',context);
    return context.api;
  };
  const node=()=>({style:{},dataset:{},timing:null,animate(frames,timing){this.timing=timing;return {addEventListener(){},cancel(){},onfinish:null};}});
  const measure=speed=>{
    const api=make(speed),a=node(),b=node(),c=node();
    api.animateIn(a);api.animateOut(b,()=>{});api.animateLayout(c,{left:100,top:100},{left:0,top:0});
    return {in:a.timing.duration,out:b.timing.duration,layout:c.timing.duration};
  };
  // The default speed keeps the look it always had.
  assert.deepEqual(measure(620),{in:240,out:180,layout:280},'the default 620 ms must look exactly as before');
  // Every other speed has to reach the windows: they used to stay at those caps.
  assert.deepEqual(measure(1240),{in:480,out:360,layout:560},'a slower speed must slow the windows down');
  assert.deepEqual(measure(1600),{in:619,out:465,layout:723},'the slowest setting must still be followed');
  const fast=measure(310);
  assert.ok(fast.in<240&&fast.out<180&&fast.layout<280,'a faster speed must make the windows faster, got '+JSON.stringify(fast));
}

// 2. The confirmation dialogs follow the same speed instead of a fixed 180 ms.
{
  const css=read('agent/ui/styles/panels/06-soft-style.css').replace(/\/\*[\s\S]*?\*\//g,'');
  const rule=[...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].find(m=>/\.val-confirm\[open\]/.test(m[1])&&/animation\s*:/.test(m[2]));
  assert.ok(rule,'the confirm dialog has an opening animation');
  assert.match(rule[2],/animation\s*:\s*valDialogIn calc\(var\(--motion-duration\)/,'the confirm dialogs must follow the chosen speed, got: '+rule[2].slice(0,140));
}

// 3. Reduced motion and the "animate windows" switch still win over the speed.
{
  const src=read('agent/ui/app/core/windows.js');
  assert.match(src,/function animateIn\(el\)\{\s*if\(!animateWindows\|\|reduce\.matches\|\|!el\.animate\)return;/,'reduced motion and the switch still skip the animation');
  assert.match(src,/function animateOut\(el,finished\)\{\s*if\(!animateWindows\|\|reduce\.matches\|\|!el\.animate\)\{finished\(\);return;\}/,'closing still skips the animation');
}

console.log('The chosen animation speed reaches the windows and the confirmation dialogs.');
