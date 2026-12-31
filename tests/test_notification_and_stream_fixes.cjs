// Notification cards, the API connection form and the smooth reply text: each fix below fails without its change.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(ROOT,rel),'utf8');

// 1. Notification cards keep their current elevated frosted surface in Glass and Liquid Glass, and
//    the engine performance card keeps its Liquid Glass treatment. The old opaque-fill override for
//    notifications was superseded by the current translucent card design.
{
  const css=read('agent/ui/styles/panels/14-style-presets.css').replace(/\/\*[\s\S]*?\*\//g,'');
  const rules=[...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(m=>({selector:m[1].trim(),body:m[2]}))
    .filter(r=>/\[data-ui-style=(glass|liquid)\]/.test(r.selector)&&r.selector.includes('#updateStack .update-card')&&/background\s*:/.test(r.body));
  assert.ok(rules.length>0,'a Glass/Liquid rule must set the background of the engine notification card');
  const lastFor=style=>rules.filter(r=>r.selector.includes('[data-ui-style='+style+']')).at(-1);
  const glass=lastFor('glass'),liquid=lastFor('liquid');
  assert.ok(glass&&liquid,'Glass and Liquid each style the notification card');
  assert.match(glass.body,/background\s*:\s*color-mix\(in srgb,\s*var\(--panel\)\s*84%,\s*transparent\)\s*!important/,'Glass notifications keep the frosted 84 % panel fill, got: '+glass.body.replace(/\s+/g,' ').slice(0,160));
  assert.match(glass.body,/backdrop-filter\s*:\s*blur\(16px\) saturate\(165%\)\s*!important/,'Glass notifications keep their crisp frosted blur');
  assert.match(liquid.body,/background\s*:\s*var\(--liquid-window\)\s*!important/,'Liquid notifications use the shared Liquid Glass window fill');
  assert.match(liquid.body,/box-shadow\s*:\s*var\(--liquid-rim\)\s*!important/,'Liquid notifications keep the specular rim');
  assert.match(liquid.body,/backdrop-filter\s*:\s*var\(--glass-filter\)\s*!important/,'Liquid notifications keep the Liquid Glass backdrop filter');
  const engine=[...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(m=>({selector:m[1].trim(),body:m[2]}))
    .filter(r=>r.selector.includes('[data-ui-style=liquid]')&&r.selector.includes('#engineCard')&&/background\s*:/.test(r.body)).at(-1);
  assert.ok(engine,'the engine performance card has a Liquid Glass rule');
  assert.match(engine.body,/background\s*:\s*var\(--glass-fill\)\s*!important/,'the engine card keeps its Liquid Glass fill');
  assert.match(engine.body,/box-shadow\s*:\s*var\(--liquid-rim\)\s*!important/,'the engine card keeps its Liquid Glass rim');
  const glassBase=read('agent/ui/styles/panels/07-glass-switches-and-fields.css');
  assert.ok(glassBase.includes('#updateStack .update-card'),'Glass still styles the card (the override in 14 must come later)');
}

// 2. Choosing "APIs" shows the connection form in the model window; the engine window would hold nothing else.
{
  const hub=read('agent/ui/app/settings/settings-hub.js');
  const controls=read('agent/ui/app/models/engine-controls.js');
  assert.match(hub,/const apiOptions=engineOptions\.querySelector\('#apiOptions'\);if\(apiOptions\)quick\.after\(apiOptions\);/,'the API form is placed under the engine card of the model window');
  assert.match(controls,/const quickBtn=\$\('#engineQuickSettings'\);if\(quickBtn\)quickBtn\.hidden=kind==='api';/,'the button that opens the engine window is hidden while the API form is on screen');
  // The tabs, run for real: "APIs" keeps everything here and closes an open engine window; "En este
  // equipo" only switches the view and never opens the engine window. After API is active it restores
  // the local engine that was active before.
  const handler=controls.slice(controls.indexOf("$('#modelSourceTabs').querySelectorAll('button')"),controls.indexOf("$('#engineKind').addEventListener('change',"));
  const state={kind:{value:'strata'},opened:0,closed:0,open:false,engineSnapshot:{last_local:'llama'}};
  const buttons=[{dataset:{source:'local'}},{dataset:{source:'api'}}];
  const tabContext={$:sel=>sel==='#engineKind'?state.kind:{querySelectorAll:()=>buttons},activeEngine:'llama',engineSnapshot:state.engineSnapshot,form(){},syncSettingsSummary(){},
    window:{openEngineConfigWindow:()=>{state.opened++},VALWindows:{isOpen:()=>state.open,close:()=>{state.closed++;state.open=false;}}}};
  vm.createContext(tabContext);vm.runInContext(handler,tabContext);
  state.open=true;
  buttons[1].onclick();
  assert.equal(state.kind.value,'api','"APIs" selects the API engine');
  assert.equal(state.opened,0,'"APIs" must not open the engine window');
  assert.equal(state.closed,1,'an open engine window is closed when "APIs" is chosen');
  tabContext.activeEngine='api';
  buttons[0].onclick();
  assert.equal(state.kind.value,'llama','the local tab restores the engine selected before switching to API');
  assert.equal(state.opened,0,'the local tab must not open the engine window');
  const open=hub.slice(hub.indexOf('window.openEngineConfigWindow='),hub.indexOf('if(engineConfigWin){'));
  assert.match(open,/if\(\$\('#engineKind'\)\?\.value==='api'\)\{if\(window\.VALWindows\?\.isOpen\('engineConfig'\)\)window\.VALWindows\.close\('engineConfig'\);syncEngineConfigBtn\(\);return;\}/,'the engine window does not open while the API engine is chosen');
  // What the model window hides when "APIs" is chosen must not include the form itself, or the window stays blank.
  const surfaces=read('agent/ui/styles/panels/03-surfaces-and-decoration.css').replace(/\/\*[\s\S]*?\*\//g,'');
  assert.match(surfaces,/#controls-model #apiOptions\{display:grid;grid-template-columns:minmax\(0,1fr\);gap:6px;\}/,
    'the moved form keeps the single-column grid it had in the engine window (the old drawer grid squeezed the row and the footer)');
  const hiddenForApi=[...surfaces.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter(m=>/display\s*:\s*none/.test(m[2])&&/data-source=api/.test(m[1]));
  assert.ok(hiddenForApi.length>0,'the API state still hides the local panes');
  assert.ok(hiddenForApi.every(m=>!m[1].includes('apiOptions')),'the API form must stay visible when "APIs" is chosen');
}

// 3. The engine options window says what is going on instead of drawing nothing.
{
  const load=read('agent/ui/app/models/load-settings.js');
  const empty=load.slice(load.indexOf('if(!data||data.engine!==activeEngine)'),load.indexOf('if(!data||data.engine!==activeEngine)')+220);
  assert.match(empty,/status\.textContent=uiText\('Leyendo las opciones del motor…'\)/,'an empty engine options window must show a message');
}

// 4. Smooth reply text: a block that appears already written shows whole, storage failures do not break a reply,
//    and the off switch exists in Settings.
{
  const source=read('agent/ui/app/chat/composer.js');
  const block=source.slice(source.indexOf('const REVEAL_LAG'),source.indexOf('function queuePaint('));
  assert.ok(block.includes('function revealed('),'the reveal block is in composer.js');
  const context={};
  vm.createContext(context);
  const make=env=>vm.runInContext(`(function(streamComplete,localStorage,matchMedia,performance){${block};return {revealed,revealPending,isOn:()=>revealOn};})`,context)(env.streamComplete,env.localStorage,env.matchMedia,env.performance);
  const env={streamComplete:false,localStorage:{getItem:()=>null},matchMedia:()=>({matches:false})};
  let clock=0;env.performance={now:()=>clock};

  // Guard (unchanged behaviour): a block opened late appears whole, it is not typed from zero.
  let api=make(env);
  assert.equal(api.revealed('think','Pensamiento ya escrito'),'Pensamiento ya escrito');

  // New text is still revealed over the next frames instead of all at once.
  api=make(env);clock=0;
  assert.equal(api.revealed('tail','abc'),'abc');
  clock=1000;
  const big='x'.repeat(500);
  const first=api.revealed('tail',big);
  assert.ok(first.length>3&&first.length<big.length,'a large batch is drawn over several frames, got '+first.length+' of '+big.length);
  assert.ok(api.revealPending(),'text is still pending');
  for(let i=0;i<400&&api.revealPending();i++){clock+=16;api.revealed('tail',big);}
  assert.equal(api.revealed('tail',big),big,'the whole text is shown in the end');

  // Reduced motion and the end of the reply show everything at once.
  api=make({...env,matchMedia:()=>({matches:true}),performance:{now:()=>0}});
  assert.equal(api.revealed('tail','texto'),'texto');
  api=make({...env,streamComplete:true,performance:{now:()=>0}});
  assert.equal(api.revealed('tail','texto'),'texto');

  // Storage that refuses to answer must not take the reply down with it.
  api=make({...env,localStorage:{getItem(){throw new Error('storage denied');}},performance:{now:()=>0}});
  assert.equal(api.isOn(),true,'smooth text stays on when the preference cannot be read');
  assert.equal(api.revealed('tail','texto'),'texto');

  // The switch itself: Settings writes the key composer.js reads.
  const hub=read('agent/ui/app/settings/settings-hub.js');
  assert.match(hub,/id="smoothStream" type="checkbox"/,'Settings has the switch');
  assert.match(hub,/localStorage\.setItem\('valSmoothStream'/,'the switch writes the key composer.js reads');
  const locales=JSON.parse(read('agent/ui/locales.json'));
  assert.equal(Object.keys(locales['Texto suave al generar']||{}).length,13,'the switch label is translated into the 13 written languages');
}

console.log('Notification cards, API form in the model window, engine options message and smooth text passed.');
