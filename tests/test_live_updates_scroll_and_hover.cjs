// Scrolling the chat while a reply is generating must not freeze the reply, tool progress, activity chip or
// statistics; model rows must not show a redundant hover card repeating their own name.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(ROOT,rel),'utf8');
const composer=read('agent/ui/app/chat/composer.js'),chat=read('agent/ui/app/chat/chat.js'),controls=read('agent/ui/app/models/model-controls.js');

// 1. The paint scheduler runs directly on requestAnimationFrame at native display Hz (60/120/144/240 Hz)
//    when following, and keeps running promptly while scrolled up or actively scrolling (no scroll-settle pause).
{
  const block=composer.slice(composer.indexOf('function queuePaint(){'),composer.indexOf('onFollowResumed ='));
  // 1a. Active following: direct rAF with zero setTimeout wrapper (supports 120Hz+ monitors).
  {
    const scheduled={};
    const ctx={
      performance:{now:()=>1000},paintCost:2,revealOn:true,followStream:true,userScrollingUntil:0,
      paintStream(){},setTimeout:(fn,delay)=>{scheduled.delay=delay;scheduled.fn=fn;return 7;},
      requestAnimationFrame:fn=>{scheduled.raf=fn;return 8;},
    };
    vm.createContext(ctx);
    vm.runInContext(`let paintFrame=0,paintTimer=0,lastPaint=995;${block}\nthis.queuePaint=queuePaint;`,ctx);
    ctx.queuePaint();
    assert.equal(scheduled.fn,undefined,'normal streaming schedules direct rAF with no setTimeout cap');
    assert.equal(typeof scheduled.raf,'function','direct rAF runs at native display refresh rate');
  }
  // 1b. Scrolling / not-following: keeps painting promptly without waiting for scroll to settle.
  {
    const scheduled={};
    const ctx={
      performance:{now:()=>1000},paintCost:0,revealOn:true,followStream:false,userScrollingUntil:1e9,
      paintStream(){},setTimeout:(fn,delay)=>{scheduled.delay=delay;scheduled.fn=fn;return 7;},
      requestAnimationFrame:fn=>{scheduled.raf=fn;return 8;},
    };
    vm.createContext(ctx);
    vm.runInContext(`let paintFrame=0,paintTimer=0,lastPaint=992;${block}\nthis.queuePaint=queuePaint;`,ctx);
    ctx.queuePaint();
    if (scheduled.fn) {
      assert.ok(scheduled.delay<=32,'scrolling/not-following paints are scheduled promptly, got delay '+scheduled.delay);
      scheduled.fn();
    }
    assert.equal(typeof scheduled.raf,'function','the paint frame runs during scrolling instead of waiting for scroll to settle');
  }
}
// 1c. Backend stats stream and llama.cpp live telemetry coalesce per-token ticks instead of spamming 60 Hz snapshots.
{
  const agentPy=read('agent/agent.py');
  const emPy=read('agent/engine_manager.py');
  assert.match(agentPy,/now - last_write_at >= 0\.25/,'/api/stats/stream coalesces steady live snapshots while keeping transitions immediate');
  assert.match(emPy,/def _emit_live\(self,force=False\):[\s\S]*?0\.2/,'engine_manager._emit_live throttles steady per-token wakes');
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
