const fs=require('fs'),vm=require('vm'),assert=require('assert'),path=require('path');
const media={matches:false},context={window:{},document:{addEventListener(){},documentElement:{style:{setProperty(key,value){this[key]=value;}}}},matchMedia:()=>media,requestAnimationFrame:f=>f(),getComputedStyle:e=>({opacity:e.opacity,transform:'none'})};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../agent/ui/standalone/motion.js'),'utf8'),context);
const api=context.window.VALMotion;
function element(){return {open:false,dataset:{},style:{},opacity:'1',animations:[],matches(){return this.open;},showPopover(){this.open=true;},hidePopover(){this.open=false;},animate(frames,timing){const animation={frames,timing,cancel(){this.cancelled=true;}};this.animations.push(animation);return animation;}};}
let e=element(),closed=0;
api.showPopover(e);assert(e.open);assert.equal(e.animations[0].timing.duration,200);
api.hidePopover(e,()=>closed++);assert(e.open,'Keep popover visible for its exit animation');assert.equal(closed,0);assert.equal(e.dataset.motionClosing,'true');assert.equal(e.inert,true,'closing popover cannot take a click');
e.animations.at(-1).onfinish();assert(!e.open);assert.equal(closed,1);assert.equal(e.inert,false);
e=element();closed=0;api.showPopover(e);api.hidePopover(e,()=>closed++);const staleExit=e.animations.at(-1);
api.showPopover(e);staleExit.onfinish();assert(e.open,'Old exit must not hide a reopened menu');assert.equal(closed,0);assert(!e.dataset.motionClosing);assert.equal(e.inert,false);
api.hidePopover(e,()=>closed++);api.hidePopover(e,()=>closed++,true);assert(!e.open);assert.equal(closed,1);
api.setDuration(1000);e=element();api.showPopover(e);assert.equal(e.animations[0].timing.duration,200);assert.equal(context.document.documentElement.style['--motion-duration'],'1000ms');api.setDuration(150);e=element();api.showPopover(e);assert.equal(e.animations[0].timing.duration,150);api.setDuration(-1);e=element();api.showPopover(e);assert.equal(e.animations[0].timing.duration,150);
media.matches=true;e=element();api.showPopover(e);assert(e.open);assert.equal(e.animations.length,0);api.hidePopover(e);assert(!e.open);
console.log('Menu entry/exit, interrupted closing and reduced motion passed.');

// The settings drawer is faded by the window system (windows.js animateIn, 240 ms). A CSS opacity transition on it
// ran at the same time (a @starting-style fade of --motion-duration): the short one won while it lasted and the
// long one took over at ~67 % when it ended, so the drawer went see-through and faded in again on every opening.
{
  const css=fs.readFileSync(path.join(__dirname,'../agent/ui/styles/panels/01-inspector-and-settings.css'),'utf8').replace(/\/\*[\s\S]*?\*\//g,'');
  assert(!/@starting-style[^}]*#drawer/.test(css),'the drawer must not start a CSS fade of its own');
  const drawerRules=[...css.matchAll(/#drawer\s*\{([^}]*)\}/g)].map(m=>m[1]);
  const withTransition=drawerRules.filter(body=>/transition\s*:/.test(body)&&!/transition\s*:\s*none/.test(body));
  assert.equal(withTransition.length,0,'no #drawer rule may transition opacity or visibility: '+withTransition.join(' | ').slice(0,200));
  // and the window system still fades it
  const windows=fs.readFileSync(path.join(__dirname,'../agent/ui/app/core/windows.js'),'utf8');
  assert(/el\.animate\(\[\{opacity:0,transform:'translate3d\(0,8px,0\)'\}/.test(windows),'windows.js fades windows in');
}

// Active chat strip docking, slim bottom fade mask, FLIP motion speed, and wider chat column.
{
  const chatSrc = fs.readFileSync(path.join(__dirname, '../agent/ui/app/chat/chat.js'), 'utf8');
  const start = chatSrc.indexOf('let composerMoveAnimation=null;');
  const end = chatSrc.indexOf('function renderChat(', start);
  assert(start >= 0 && end > start, 'composer position/dock helpers exist in chat.js');
  const styleVars = {};
  const boxAnims = [], projAnims = [], modeAnims = [];
  let reduceMotion = false, motionMs = '480ms', wrapWidth = 1100;
  function makeRectNode(id, rectFn) {
    return {
      id, hidden: false, dataset: {}, offsetHeight: 160,
      getClientRects() { return [this.getBoundingClientRect()]; },
      getBoundingClientRect() { return rectFn(); },
      animate(frames, timing) {
        const a = {frames, timing, cancel() { this.cancelled = true; }};
        (id === 'composerBox' ? boxAnims : id === 'projectBtn' ? projAnims : modeAnims).push(a);
        return a;
      },
    };
  }
  const wrap = {
    dataset: {empty: 'true'},
    get clientWidth() { return wrapWidth; },
    style: {setProperty(k, v) { styleVars[k] = v; }},
  };
  const queued = {hidden: true}, promptStrip = {hidden: true}, activity = {hidden: true};
  const projectBtn = makeRectNode('projectBtn', () => wrap.dataset.stripDocked === 'left'
    ? {left: 16, top: 610, bottom: 639, width: 176}
    : {left: 140, top: 300, bottom: 329, width: 120});
  const modeSegs = makeRectNode('agentModeSegments', () => wrap.dataset.stripDocked === 'left'
    ? {left: 16, top: 645, bottom: 699, width: 176}
    : {left: 268, top: 300, bottom: 329, width: 260});
  const strip = {getBoundingClientRect: () => ({top: wrap.dataset.stripDocked === 'left' ? 610 : 300})};
  const surface = {getBoundingClientRect: () => ({top: wrap.dataset.empty === 'true' ? 338 : 600, bottom: wrap.dataset.empty === 'true' ? 470 : 732})};
  const box = {
    ...makeRectNode('composerBox', () => ({top: wrap.dataset.empty === 'true' ? 300 : 588, bottom: wrap.dataset.empty === 'true' ? 500 : 768})),
    querySelector(s) {
      if (s === '.compose-surface') return surface;
      if (s === '.project-strip') return strip;
      return null;
    },
  };
  const nodes = {'#chatwrap': wrap, '#composerBox': box, '#projectBtn': projectBtn, '#agentModeSegments': modeSegs, '#activityChip': activity, queuedMessage: queued, modelPromptStrip: promptStrip};
  const ctx = {
    $: s => nodes[s] || null,
    document: {
      documentElement: {},
      querySelector: s => nodes[s] || null,
      getElementById: id => nodes[id] || null,
    },
    window: {},
    matchMedia: () => ({matches: reduceMotion}),
    getComputedStyle: () => ({getPropertyValue: name => name === '--motion-duration' ? motionMs : ''}),
    addEventListener() {},
  };
  vm.runInNewContext(chatSrc.slice(start, end), ctx);
  ctx.updateComposerPosition(false);
  assert.equal(wrap.dataset.empty, 'false');
  assert.equal(wrap.dataset.stripDocked, 'left', 'wide chat docks project/mode strip on the left');
  assert.equal(styleVars['--composer-box-height'], '168px', 'fade height stops at message box, excluding left-docked strip');
  assert.equal(boxAnims.at(-1).timing.duration, 480, 'composer move uses configured --motion-duration');
  assert.equal(projAnims.at(-1).timing.duration, 480, 'project button dock motion uses configured --motion-duration');
  assert.equal(modeAnims.at(-1).timing.duration, 480, 'mode segments dock motion uses configured --motion-duration');
  assert.doesNotMatch(modeAnims.at(-1).frames[0].transform, /translate(?:3d)?\(\s*[1-9]/, 'dock transition never slides mode bar over the composer');
  wrapWidth = 680;
  ctx.syncProjectStripDock(false);
  assert.equal(wrap.dataset.stripDocked, 'top', 'narrow chat falls back cleanly to top strip');
  reduceMotion = true;
  wrapWidth = 1100;
  const prevCount = projAnims.length;
  ctx.updateComposerPosition(true);
  assert.equal(wrap.dataset.stripDocked, 'top');
  assert.equal(projAnims.length, prevCount, 'reduced motion skips layout FLIP animations');

  ctx.window.__valCssZoom = 0.8;
  ctx.updateComposerPosition(false);
  assert.equal(styleVars['--composer-box-height'], '210px', 'composer fade metric stays unscaled under CSS zoom fallback');
  ctx.window.__valCssZoom = 1;

  const startupSrc = fs.readFileSync(path.join(__dirname, '../agent/ui/app/core/startup.js'), 'utf8');
  assert.match(startupSrc, /chatWidth:\s*\[560,\s*1800\]/, 'wider chatWidth slider ceiling');
  assert.match(startupSrc, /fontSize:\s*\[11,\s*24\]/, 'broader fontSize range');
  assert.match(startupSrc, /chatWidth:\s*960/, 'wider default chatWidth');
  assert.match(startupSrc, /uiScale:\s*\[75,\s*130\]/, 'uiScale slider bounds');
  assert.match(startupSrc, /uiScale:\s*100/, 'default uiScale 100');
  assert.match(startupSrc, /visualVersion===?3|visualVersion:3/, 'theme visualVersion bumped for 960px upgrade');
  const presetsCss = fs.readFileSync(path.join(__dirname, '../agent/ui/styles/panels/14-style-presets.css'), 'utf8');
  assert.match(presetsCss, /#chatwrap\[data-empty="false"\]\[data-strip-docked="left"\]\s*#chat\{\s*padding-inline:max\(24px,calc\(\(100% - var\(--chat-width\)\) \/ 2\)\);/, 'active chat messages remain symmetrically centered');
  assert.match(presetsCss, /--composer-pad:max\(var\(--strip-lane\),calc\(\(100% - var\(--chat-width\)\) \/ 2\)\);[\s\S]*#composerBox\{\s*padding-inline:var\(--composer-pad\);/, 'composer uses symmetric padding so the box stays centered');
  assert.match(presetsCss, /grid-template-columns:minmax\(0,1fr\);/, 'agent mode segments stack in a vertical column along the composer');
  assert.match(presetsCss, /--strip-width:\s*78px;/, 'compact left strip width hugs the composer cleanly');
  const fadeCss = fs.readFileSync(path.join(__dirname, '../agent/ui/styles/panels/05-sheets-and-tool-windows.css'), 'utf8');
  assert.match(fadeCss, /--bottom-fade:\s*16px/, 'slimmer 16px bottom fade mask');
  assert.match(fadeCss, /--composer-box-height/, 'bottom fade tracks message box top edge');
}
console.log('Menu entry/exit, interrupted closing, reduced motion and the settings drawer fade passed.');
