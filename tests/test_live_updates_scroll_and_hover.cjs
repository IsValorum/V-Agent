// Scrolling the chat while a reply is generating must not freeze the reply, tool progress, activity chip or
// statistics; model rows must not show a redundant hover card repeating their own name.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(ROOT,rel),'utf8');
const composer=read('agent/ui/app/chat/composer.js'),chat=read('agent/ui/app/chat/chat.js'),controls=read('agent/ui/app/models/model-controls.js');

// 1. The paint scheduler keeps running while scrolled up or actively scrolling (capped cadence, no pause).
{
  const block=composer.slice(composer.indexOf('function queuePaint(){'),composer.indexOf('onFollowResumed ='));
  const scheduled={};
  const ctx={
    performance:{now:()=>1000},paintCost:0,revealOn:true,followStream:false,userScrollingUntil:1e9,
    paintStream(){},setTimeout:(fn,delay)=>{scheduled.delay=delay;scheduled.fn=fn;return 7;},
    requestAnimationFrame:fn=>{scheduled.raf=fn;return 8;},
  };
  vm.createContext(ctx);
  vm.runInContext(`let paintFrame=0,paintTimer=0,lastPaint=0;${block}\nthis.queuePaint=queuePaint;`,ctx);
  ctx.queuePaint();
  assert.ok(scheduled.delay<=32,'scrolling/not-following paints are scheduled promptly, got delay '+scheduled.delay);
  scheduled.fn();
  assert.equal(typeof scheduled.raf,'function','the paint frame runs during scrolling instead of waiting for scroll to settle');
}
assert.doesNotMatch(composer,/const scrollWait\s*=/, 'no scroll-settle wait blocks paint');
assert.doesNotMatch(composer,/!following\s*\?\s*900/, 'not-following replies are no longer repainted only every 900 ms');
assert.doesNotMatch(composer,/if \(typeof userScrollingUntil === 'number' && performance\.now\(\) < userScrollingUntil\) return;/,'the activity chip keeps updating while scrolling');
assert.doesNotMatch(composer,/typeof userScrollingUntil === 'number' && now < userScrollingUntil\) \|\| now - lastTelemetryPaint/, 'live telemetry is not discarded while scrolling');
assert.match(chat,/window\.__valToolTicker=setInterval\(\(\)=>\{if\(document\.hidden\|\|!busy\)return;/, 'tool elapsed time keeps ticking while scrolling');
assert.doesNotMatch(controls,/generation\.contextSeen&&!\(typeof userScrollingUntil/, 'live context usage is not frozen while scrolling');
assert.doesNotMatch(controls,/statsScrollTimer/, 'statistics stream updates are not deferred while scrolling');

// 2. Model rows no longer carry the model name as a hover title; only a real problem is shown.
assert.doesNotMatch(controls,/row\.title=\[modelFileName\(model\),model\.problem\]/, 'the duplicate model-name tooltip is gone');
assert.match(controls,/if\(model\.problem\)row\.title=uiText\(model\.problem\);/, 'only an actual model problem becomes the row tooltip');
console.log('Live updates continue while scrolling and model hover tooltips no longer repeat the model name.');
