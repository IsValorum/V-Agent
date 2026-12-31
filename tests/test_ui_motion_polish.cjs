// Richer motion layer: the local Motion runtime follows the speed preference and reduced motion,
// toasts can be interrupted safely, and the newly animated controls keep their accessible state.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const root=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(root,rel),'utf8');
const motionSource=read('agent/ui/standalone/motion.js');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const timers=()=>new Promise(resolve=>setTimeout(resolve,5));

function load({motion=true,reduce=false,duration='620ms',manual=false,toastShift='',animateResult=true,animateThrows=false}={}){
  const calls=[],pending=[],media={matches:reduce};
  const context={
    window:{},
    document:{addEventListener(){},documentElement:{style:{setProperty(){}}}},
    matchMedia:()=>media,
    setTimeout,clearTimeout,
    getComputedStyle:()=>({getPropertyValue:name=>name==='--motion-duration'?duration:name==='--toast-shift'?toastShift:''}),
  };
  if(motion){
    context.window.Motion={
      animate(targets,keyframes,options){
        if(animateThrows)throw new Error('runtime failure');
        const entry={targets,keyframes,options,stopped:false};
        if(!animateResult)return null;
        if(manual)entry.finished=new Promise(resolve=>{entry.resolve=resolve;});
        else entry.finished=Promise.resolve();
        calls.push(entry);pending.push(entry);
        return {finished:entry.finished,stop(){entry.stopped=true;}};
      },
      stagger(step,{startDelay=0}={}){return index=>startDelay+index*step;},
    };
  }
  vm.runInNewContext(motionSource,context);
  return {api:context.window.VALMotion,calls,pending,media};
}

function target(connected=true){return {isConnected:connected,dataset:{}};}

(async()=>{
  {
    const {api,calls}=load({duration:'1240ms'});
    const el=target();
    api.enter(el,{y:12,base:420});
    assert.equal(calls.length,1,'enter uses Motion.animate');
    assert.equal(calls[0].options.type,'spring');
    assert.equal(calls[0].options.visualDuration,.84,'spring duration follows --motion-duration');
    assert.deepEqual([...calls[0].keyframes.opacity],[0,1]);
    assert.deepEqual([...calls[0].keyframes.transform],['translate3d(0px,12px,0)','translate3d(0px,0px,0px)']);

    const items=[target(),target(false),target(),target()];
    api.staggerIn(items,{each:.026,base:320,limit:2,delay:100});
    assert.equal(calls[1].targets.length,2,'staggerIn animates only connected targets up to the limit');
    assert.equal(calls[1].options.delay(0),.2,'stagger delay starts at the scaled delay');
    assert.equal(calls[1].options.delay(1),.252,'stagger step is scaled with the animation speed');
    assert.equal(calls[1].options.visualDuration,.64);
  }

  {
    const {api,calls}=load();
    api.staggerIn([target(),target(),target()],{each:.026,delay:100});
    assert.equal(calls[0].options.delay(0),.1,'a 100 ms delay is not raised to the duration floor');
    assert.equal(calls[0].options.delay(1),.126,'default-speed stagger steps keep their small value');
    const fast=load({duration:'100ms'});
    fast.api.staggerIn([target(),target(),target()],{each:.026});
    assert.equal(fast.calls[0].options.delay(1),.004,'fast stagger steps shrink with the animation speed');
  }

  {
    const {api,calls}=load({reduce:true});
    const el={dataset:{},style:{opacity:'0',transform:'translate3d(-50%, 12px, 0) scale(.96)'}};
    assert.equal(api.enter(target()),null,'reduced motion skips entrances');
    assert.equal(api.toastIn(el),null,'reduced motion does not start a toast entrance');
    assert.equal(el.style.opacity,'','reduced motion clears stale inline opacity');
    assert.equal(el.style.transform,'','reduced motion clears stale inline transforms');
    assert.equal(calls.length,0);
  }

  {
    const {api,calls}=load({motion:false});
    const el=target();let done=0;
    assert.equal(api.enter(el),null,'the layer is optional');
    assert.equal(api.toastOut(el,()=>done++),null);
    assert.equal(done,1,'without Motion a toast still closes');
    assert.equal(calls.length,0);
  }

  {
    const {api}=load({animateResult:false});
    const el={dataset:{},style:{opacity:'0',transform:'translate3d(-50%, 12px, 0)'}};let done=0;
    assert.equal(api.toastIn(el),null,'a failing runtime leaves the toast usable');
    assert.equal(el.style.opacity,'');
    assert.equal(el.style.transform,'');
    assert.equal(api.toastOut(el,()=>done++),null);
    assert.equal(done,1);
    assert.equal(el.dataset.motionClosing,undefined);
  }

  {
    const {api}=load({animateThrows:true});
    const el={dataset:{},style:{opacity:'0',transform:'translate3d(-50%, 12px, 0)'}};let done=0;
    assert.equal(api.enter(target()),null,'a throwing runtime does not break entrances');
    assert.equal(api.staggerIn([target(),target()]),null);
    assert.equal(api.toastIn(el),null);
    assert.equal(el.style.opacity,'','a throwing runtime clears stale toast styles');
    assert.equal(el.style.transform,'');
    assert.equal(api.toastOut(el,()=>done++),null);
    assert.equal(done,1);
    assert.equal(el.dataset.motionClosing,undefined);
  }

  {
    const {api,calls,media}=load();
    const el={dataset:{},style:{}};let closed=0;
    api.toastIn(el);
    assert.equal(calls[0].options.type,'spring');
    assert.equal(calls[0].keyframes.transform[0],'translate3d(-50%,16px,0)');
    el.style.opacity='0.5';el.style.transform='translate3d(-50%, 12px, 0)';
    api.toastOut(el,()=>closed++);
    assert.equal(el.dataset.motionClosing,'true');
    assert.equal(calls[1].options.type,'tween');
    assert.equal(calls[1].options.duration,.17);
    assert.equal(calls[1].keyframes.opacity,0);
    api.toastOut(el,()=>closed++);
    assert.equal(calls.length,2,'a second close request while closing is ignored');
    await tick();
    assert.equal(closed,1);
    assert.equal(el.dataset.motionClosing,undefined,'the closing marker is cleared');
    await timers();
    assert.equal(el.style.opacity,'','a finished toast leaves no inline opacity');
    assert.equal(el.style.transform,'','a finished toast leaves no inline transform');
    el.style.opacity='0';el.style.transform='translate3d(-50%, 12px, 0)';
    media.matches=true;
    api.toastIn(el);
    assert.equal(el.style.opacity,'','turning reduced motion on while open keeps the next toast visible');
    assert.equal(el.style.transform,'');
  }

  {
    const {api,calls}=load({toastShift:'50%'});
    api.toastIn({dataset:{},style:{}});
    assert.equal(calls[0].keyframes.transform[0],'translate3d(50%,16px,0)','redirected toast entrance follows RTL centering');
    assert.match(read('agent/ui/styles/base/01-foundation.css'),/\[dir=rtl\] #toast \{ --toast-shift:50%; \}/);
  }

  {
    const {api,calls,pending}=load({manual:true});
    const el={dataset:{},style:{}};let closed=0;
    api.toastIn(el);pending[0].resolve();await tick();
    api.toastOut(el,()=>closed++);
    api.toastIn(el);
    pending[1].resolve();await tick();
    assert.equal(closed,0,'an old exit must not hide a toast shown again');
    assert.equal(el.dataset.motionClosing,undefined);
    assert.equal(calls.at(-1).options.type,'spring');
    pending[2].resolve();await tick();
  }

  {
    const {api,pending}=load({manual:true});
    const el={dataset:{},style:{}};
    api.toastIn(el);
    api.toastOut(el,()=>{});
    assert.equal(pending[0].stopped,true,'closing stops a toast entrance still running');
    api.toastIn(el);
    assert.equal(pending[1].stopped,true,'showing a new toast stops its exit still running');
  }

  // The real vendor bundle is local, licensed, and loaded before the wrapper.
  const engine=read('agent/ui/standalone/motion-engine.js');
  assert.match(engine,/^\/\*! Motion 15\.0\.3 .*MIT License/s);
  assert(engine.length>60000,'the browser subset is bundled, not a CDN stub');
  const page=read('agent/ui/v-agent.html');
  assert(page.indexOf('/assets/ui-motion-engine.js')>0&&page.indexOf('/assets/ui-motion-engine.js')<page.indexOf('/assets/ui-motion.js'),'the engine loads before its policy wrapper');
  assert.match(read('scripts/build-ui.py'),/'ui-motion-engine\.js':\s*'standalone\/motion-engine\.js'/);
  const runtime=read('agent/desktop_runtime.py');
  for(const asset of ['ui-mcp.js','ui-motion-engine.js','ui-motion.js','ui-i18n.js','ui-panels.css','locales.json'])
    assert(runtime.includes(`'/assets/${asset}'`),`the core serves /assets/${asset}`);

  // On-demand is an accessible switch now, with the same state read by every module.
  assert.match(page,/id="deferToolsBtn"[^>]*role="switch"[^>]*aria-checked="false"/);
  assert.doesNotMatch(page,/id="deferToolsBtn"[^>]*aria-pressed/);
  assert.match(read('agent/ui/app/settings/settings.js'),/deferButton\.setAttribute\('aria-checked',String\(on\)\)/);
  assert.match(read('agent/ui/standalone/mcp.js'),/deferBtn\.setAttribute\('aria-checked'/);
  const switchCss=read('agent/ui/styles/panels/05-sheets-and-tool-windows.css');
  const pillCss=read('agent/ui/styles/panels/17-shared-pill-controls.css');
  assert.match(pillCss,/\.pill-switch\[aria-checked=true\]::after\{inset-inline-end:8px/);
  assert.match(pillCss,/--pill-motion:min\(calc\(var\(--motion-duration,620ms\) \* \.35\),260ms\)/,'shared pills follow the animation-speed preference');
  assert.match(pillCss,/\.pill-switch::after\{[^}]*transition:inset-inline-end var\(--pill-motion\)/);
  assert.match(switchCss,/\.fw-head #deferToolsBtn\{[^}]*margin-inline-start:auto/,'the tools switch keeps only its header placement here');

  // New turns only (not a re-render of old history), and the new lists, use the Motion helpers.
  assert.match(read('agent/ui/app/chat/chat.js'),/markMessageEntry\(edited\)/);
  assert.match(read('agent/ui/app/chat/composer.js'),/markMessageEntry\(outgoing\)/);
  assert.match(read('agent/ui/app/chat/chat.js'),/message===enteredMessage\)window\.VALMotion\?\.enter\(row,\{y:12,base:420,bounce:\.2\}\)/);
  assert.match(read('agent/ui/app/models/models.js'),/seenHubModels/);
  assert.match(read('agent/ui/app/models/models.js'),/VALMotion\?\.staggerIn\?\.\(fresh/);
  assert.match(read('agent/ui/app/chat/conversations.js'),/let convsSeeded=false/);
  assert.match(read('agent/ui/app/chat/conversations.js'),/const fresh=convsSeeded&&!seenConvs\.has\(chat\.id\)/);
  assert.match(read('agent/ui/app/chat/conversations.js'),/if\(convsSeeded&&entering\.length\)window\.VALMotion/);
  assert.match(read('agent/ui/app/chat/conversations.js'),/if\(!convsSeeded\)\{for\(const chat of convs\)seenConvs\.add\(chat\.id\);convsSeeded=true;\}/);
  assert.match(read('agent/ui/app/core/events.js'),/VALMotion\.showPopover\(card,place\)/);

  // CSS motion follows the speed preference and switches off for reduced motion.
  const conversationCss=read('agent/ui/styles/panels/04-conversation-and-sidebar.css');
  assert.match(conversationCss,/@keyframes metricsDetailIn/);
  assert.match(conversationCss,/animation:metricsDetailIn calc\(var\(--motion-duration,620ms\) \* \.24\)/);
  assert.match(read('agent/ui/styles/base/01-foundation.css'),/dialog\[open\]::backdrop \{ animation:valBackdropIn/);
  assert.match(read('agent/ui/styles/panels/05-sheets-and-tool-windows.css'),/\.usage-bar-fill\{[^}]*transition:width/);
  assert.match(read('agent/ui/styles/base/03-chrome.css'),/\.telemetry-track>span \{[^}]*transition:width/);
  assert.match(read('agent/ui/app/core/window-chrome.js'),/\.mode-toggle,\.add-mode,\.engine-profile-mode'/);
  assert.match(read('agent/ui/styles/panels/09-models-window.css'),/#addModelDialog \.add-mode\{position:relative;display:flex/);

  // Dropdown audit: every disclosure uses the shared height animation (except live-streaming thought),
  // and every native select picker follows the configured duration and skips animation when motion is reduced.
  const motion=read('agent/ui/standalone/motion.js');
  assert.ok(motion.includes("summary.parentElement.matches('details:not(.think[data-streaming=\"true\"])')"),'all details use the dropdown height animation');
  assert.ok(!motion.includes('#drawer details,#composerControls details'),'no dropdown is limited to chosen containers');
  const pickerCss=read('agent/ui/styles/panels/14-style-presets.css');
  assert.match(pickerCss,/--picker-motion:min\(var\(--motion-duration,620ms\),200ms\)/,'select pickers follow the animation-speed preference');
  assert.match(pickerCss,/transition:opacity var\(--picker-motion\) ease,transform var\(--picker-motion\)/,'select picker entrance uses the shared timing');
  assert.match(pickerCss,/@media\(prefers-reduced-motion:reduce\)\{\s*select:not\(\.model-native-hidden\)::picker\(select\),\s*select:not\(\.model-native-hidden\)::picker-icon\{transition:none!important;\}/,'select pickers stop moving with reduced motion');

  console.log('Richer Motion entrances, toast interruption, switch semantics and new UI hooks passed.');
})().catch(error=>{console.error(error);process.exitCode=1;});
