const fs=require('fs'),vm=require('vm'),assert=require('assert'),path=require('path');
const media={matches:false},context={window:{},document:{addEventListener(){},documentElement:{style:{setProperty(key,value){this[key]=value;}}}},matchMedia:()=>media,requestAnimationFrame:f=>f(),getComputedStyle:e=>({opacity:e.opacity,transform:'none'})};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../agent/ui/standalone/motion.js'),'utf8'),context);
const api=context.window.VALMotion;
function element(){return {open:false,dataset:{},style:{},opacity:'1',animations:[],matches(){return this.open;},showPopover(){this.open=true;},hidePopover(){this.open=false;},animate(frames,timing){const animation={frames,timing,cancel(){this.cancelled=true;}};this.animations.push(animation);return animation;}};}
let e=element(),closed=0;
api.showPopover(e);assert(e.open);assert.equal(e.animations[0].timing.duration,620);
api.hidePopover(e,()=>closed++);assert(e.open,'Keep popover visible for its exit animation');assert.equal(closed,0);assert.equal(e.dataset.motionClosing,'true');
e.animations.at(-1).onfinish();assert(!e.open);assert.equal(closed,1);
e=element();closed=0;api.showPopover(e);api.hidePopover(e,()=>closed++);const staleExit=e.animations.at(-1);
api.showPopover(e);staleExit.onfinish();assert(e.open,'Old exit must not hide a reopened menu');assert.equal(closed,0);assert(!e.dataset.motionClosing);
api.hidePopover(e,()=>closed++);api.hidePopover(e,()=>closed++,true);assert(!e.open);assert.equal(closed,1);
api.setDuration(1000);e=element();api.showPopover(e);assert.equal(e.animations[0].timing.duration,1000);assert.equal(context.document.documentElement.style['--motion-duration'],'1000ms');api.setDuration(-1);e=element();api.showPopover(e);assert.equal(e.animations[0].timing.duration,1000);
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
console.log('Menu entry/exit, interrupted closing, reduced motion and the settings drawer fade passed.');
