// Capability policy UI: per-level defaults, opt-in subagent, persistence, reset and honest locks.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const {JSDOM}=require(path.join(__dirname,'..','build','ui-test','node_modules','jsdom'));
const ROOT=path.join(__dirname,'..');const read=rel=>fs.readFileSync(path.join(ROOT,rel),'utf8');
const source=read('agent/ui/app/core/startup.js');
const begin=source.indexOf('const DEF_FUNCS ='),end=source.indexOf('let toolCostTimer=',begin);
assert.ok(begin>=0&&end>begin);

function makeContext(){
  const full=new JSDOM(read('agent/ui/v-agent.html'));
  const controls=full.window.document.getElementById('controls-tools').innerHTML;
  const dom=new JSDOM('<!doctype html><section id="toolsWindow"><div id="toolsHost"><div id="controls-tools">'+controls+'</div></div></section>');
  const document=dom.window.document;
  const host=document.getElementById('controls-tools');const anchor=document.createElement('button');anchor.id='configureMCPs';host.prepend(anchor);
  dom.window.VALI18n={onChange(){}};
  const context={window:dom.window,document,console,localStorage:{getItem(){return null},setItem(){}},
    saveSettings(){},syncFunctionControls(){},syncServerSwitches(){},syncAgentControls(){},syncAccessControls(){},consultarToolCost(){},
    busy:false,engineBusy:false,uiText:t=>t};
  vm.createContext(context);
  vm.runInContext(source.slice(begin,end),context);
  context.S={agentProfile:'balanced',learning:false,functions:{},modeToolSelections:{}};
  vm.runInContext(`
    S.functions=Object.fromEntries(Object.keys(DEF_FUNCS).map(k=>[k,!!DEF_FUNCS[k]]));
    initModeTools('balanced',{preserveExtras:true});
    activeEngine='strata';pcAccess={mode:'sandbox',root:'',isolation:{available:true}};
  `,context);
  context.defKeys=JSON.parse(vm.runInContext('JSON.stringify(Object.keys(DEF_FUNCS))',context));
  vm.runInContext(read('agent/ui/app/agent/capability-panel.js'),context);
  vm.runInContext(`for(const key of Object.keys(DEF_FUNCS)){const el=document.getElementById('f_'+key);if(el)el.checked=effectiveFunc(key);}
    setupCapabilityPolicyUI();`,context);
  return context;
}
function row(context,key){
  return context.document.querySelector('#toolsWindow .capability-row[data-capability="'+key+'"]');
}
function state(context,key){
  const r=row(context,key),i=r.querySelector('input');
  return {checked:i.checked,disabled:i.disabled,state:r.dataset.capabilityState,badge:r.querySelector('.tool-capability-badge').textContent};
}
function refresh(context){
  for(const input of context.document.querySelectorAll('#toolsWindow input[type="checkbox"][id^="f_"]')){
    const key=input.id.slice(2);if(context.defKeys.includes(key))input.checked=context.effectiveFunc(key);
  }
  context.syncCapabilityPolicyUI();
}
function applyMode(context,mode){
  context.S.agentProfile=mode;
  const defaults=context.modeDefaultFunctions(mode);
  for(const key of context.defKeys)context.S.functions[key]=Object.hasOwn(defaults,key)?defaults[key]:false;
  refresh(context);
}

const c=makeContext();
const allRows=[...c.document.querySelectorAll('#toolsWindow .capability-row')];
const expectedRows=c.defKeys.length+1; // DEF_FUNCS plus continuous learning
assert.equal(allRows.length,expectedRows,'every built-in capability has its own row, including computer and admin');
assert.equal(new Set(allRows.map(r=>r.dataset.capability)).size,expectedRows,'no two capabilities share a policy row or badge');
assert.equal(c.document.querySelectorAll('#toolsWindow .capability-row > .tool-capability-badge').length,expectedRows,'each row owns exactly one direct badge');
assert.equal(row(c,'computer').dataset.capability,'computer');assert.equal(row(c,'admin').dataset.capability,'admin');

// Standard: offered from Standard, but opt-in; plan and ask-user are on; optional memory/skills stay off.
assert.deepEqual(state(c,'subagent'),{checked:false,disabled:false,state:'off',badge:'Estándar+'});
assert.deepEqual(state(c,'goal'),{checked:false,disabled:false,state:'off',badge:'Estándar+'});
assert.deepEqual(state(c,'schedule'),{checked:false,disabled:false,state:'off',badge:'Estándar+'});
assert.equal(state(c,'plan').checked,true);assert.equal(state(c,'plan').badge,'Ligero+');
assert.equal(state(c,'ask_user').checked,true);assert.equal(state(c,'ask_user').disabled,false);
assert.equal(state(c,'memory').checked,false);assert.equal(state(c,'memory').disabled,false);
assert.deepEqual(state(c,'computer'),{checked:false,disabled:true,state:'locked',badge:'Solo Completo'});
assert.deepEqual(state(c,'console'),{checked:false,disabled:true,state:'locked',badge:'Requiere Toda la PC'});

// Complete + Sandbox: subagent/goal/schedule start on, but PC-only functions remain locked.
applyMode(c,'advanced');
assert.equal(state(c,'subagent').checked,true);assert.equal(state(c,'subagent').disabled,false);
assert.equal(state(c,'goal').checked,true);assert.equal(state(c,'schedule').checked,true);
assert.equal(state(c,'memory').checked,false,'optional memory, skills and history stay opt-in in Complete');
assert.deepEqual(state(c,'computer'),{checked:false,disabled:true,state:'locked',badge:'Requiere Toda la PC'});
assert.deepEqual(state(c,'admin'),{checked:false,disabled:true,state:'locked',badge:'Requiere Toda la PC'});
assert.equal(state(c,'console').disabled,true);

// Complete + Full PC unlocks all three; the badge still shows their minimum level.
vm.runInContext("pcAccess={mode:'full_pc',root:'',isolation:{available:false}}",c);
refresh(c);
assert.equal(state(c,'computer').disabled,false);assert.equal(state(c,'computer').checked,true);assert.equal(state(c,'computer').badge,'Solo Completo');
assert.equal(state(c,'admin').disabled,false);assert.equal(state(c,'admin').badge,'Solo Completo');
assert.equal(state(c,'console').disabled,false);assert.equal(state(c,'console').badge,'Ligero+');

// Light: subagent is not offered, plan is available but off by default, asking is available and on.
vm.runInContext("pcAccess={mode:'sandbox',root:'',isolation:{available:true}}",c);
applyMode(c,'light');
assert.deepEqual(state(c,'subagent'),{checked:false,disabled:true,state:'locked',badge:'Estándar+'});
assert.equal(state(c,'goal').disabled,true);assert.equal(state(c,'schedule').disabled,true);
assert.equal(state(c,'plan').checked,false);assert.equal(state(c,'plan').disabled,false);
assert.equal(state(c,'ask_user').checked,true);assert.equal(state(c,'ask_user').disabled,false);
assert.equal(state(c,'memory').disabled,false,'memory can be enabled from Light even though it starts off');
assert.equal(c.modeAllowsFunc('plan','light'),true);assert.equal(c.modeAllowsFunc('subagent','light'),false);

// Per-mode memory: disabling subagent in Complete survives a round trip and Restore brings it back.
applyMode(c,'balanced');c.S.agentProfile='balanced';c.S.modeToolSelections={};
c.switchModeTools('balanced','advanced');
assert.equal(c.S.functions.subagent,true);assert.equal(c.S.functions.plan,true);
c.S.functions.subagent=false;
c.switchModeTools('advanced','balanced');
assert.equal(c.S.functions.subagent,false);
c.switchModeTools('balanced','advanced');
assert.equal(c.S.functions.subagent,false,'Complete remembers that the user disabled subagent');
c.switchModeTools('advanced','balanced');
assert.equal(c.S.functions.subagent,false,'Standard keeps its own opt-in default');
c.switchModeTools('balanced','advanced');
c.resetModeTools('advanced');
assert.equal(c.S.functions.subagent,true,'Restore puts Complete back on its declared defaults');

// Migration for an existing Complete user: new capabilities adopt Complete's policy without touching old keys.
c.S.agentProfile='advanced';c.S.functions={files:false,shell:true};
c.applyNewCapabilityDefaults();
assert.equal(c.S.functions.subagent,true);assert.equal(c.S.functions.plan,true);assert.equal(c.S.functions.ask_user,true);
assert.equal(c.S.functions.memory,undefined,'migration only initializes the new capabilities');

// New UI strings and help bodies are genuinely translated in all thirteen languages.
const locales=JSON.parse(read('agent/ui/locales.json'));
const keys=['Plan de tareas','Subagentes','Subagente','Objetivo de la tarea','Programar tareas','Preguntar al usuario',
  'Planificación y subagentes','Todos los modos','Ligero+','Estándar+','Solo Completo','Requiere Toda la PC','Requiere aislamiento','No disponible ahora',
  'Las bloqueadas indican el nivel o acceso que necesitan. Cada modo recuerda tus interruptores.',
  'Lista ordenada de pasos para tareas largas; el agente la actualiza y la conserva durante la conversación.',
  'Permite delegar una tarea concreta a un agente hijo con el mismo modelo, carpeta y permisos. Vuelve con un informe; sus herramientas siguen pidiendo aprobación cuando corresponde.',
  'Guarda un objetivo explícito de la conversación para retomarlo entre turnos. No cambia permisos ni ejecuta nada.',
  'El agente puede crear, editar, pausar o ejecutar tareas programadas. Se ejecutan solas mientras V-Agent esté abierto, con el acceso actual y sin preguntar.',
  'Permite al agente hacerte una pregunta breve y esperar tu respuesta cuando le falta una decisión o un dato que no puede obtener.',
  'Control del equipo','Administrador elevado',
  'Controla ventanas, ratón, teclado, capturas y OCR del equipo. Requiere el modo Completo y «Toda la PC»; las acciones siguen las aprobaciones elegidas.',
  'Ejecuta comandos con permisos de administrador de Windows mediante UAC. Requiere el modo Completo y «Toda la PC»; Windows pedirá confirmación al elevarlo.'];
for(const key of keys)assert.equal(Object.keys(locales[key]||{}).length,13,'translated in 13 languages: '+key);
const css=read('agent/ui/styles/panels/12-windows-and-inspectors.css');
assert.match(css,/#toolsWindow \.capability-row\{[^}]*transition:/,'capability rows have animated state transitions');
assert.match(css,/#toolsWindow \.capability-row>\.tool-capability-badge\{[\s\S]*?transition:/,'capability badges animate');
assert.match(css,/prefers-reduced-motion:reduce\)\{#toolsWindow \.capability-row/,'policy animation respects reduced motion');
console.log(JSON.stringify({native_capabilities_ui:true,rows:allRows.length}));
