// Per-mode tool policy: capability matrix, last selection preserved per mode, restore-defaults.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(ROOT,rel),'utf8');
const source=read('agent/ui/app/core/startup.js');
const begin=source.indexOf('const DEF_FUNCS ='),end=source.indexOf('let toolCostTimer=',begin);
assert.ok(begin>=0&&end>begin,'the mode policy block lives in startup.js');
const context={S:null,saveSettings(){context.saved++;},saved:0,toolCostRequestKey:'',modeAllowsFunc(){},syncFunctionControls(){},syncServerSwitches(){},syncAgentControls(){},syncAccessControls(){},consultarToolCost(){}};
vm.createContext(context);
vm.runInContext(source.slice(begin,end),context);
const DEF_FUNCS=JSON.parse(vm.runInContext('JSON.stringify(DEF_FUNCS)',context));
context.S={agentProfile:'balanced',learning:false,functions:{...DEF_FUNCS},modeToolSelections:{}};
vm.runInContext("initModeTools('balanced',{preserveExtras:true})",context);
assert.equal(context.S.functions.browser,true,'Standard enables the browser by default');
assert.equal(context.S.functions.shell,true,'Standard enables commands by default');
assert.equal(Object.hasOwn(context.S.functions,'hf'),false,'Hugging Face is no longer a built-in switch');
assert.equal(context.S.functions.admin,false,'Standard keeps administrator off');
assert.equal(context.S.functions.computer,false,'Standard keeps desktop control off');

// User disables allowed tools in Standard and enables an optional extra.
context.S.functions.browser=false;
context.S.functions.shell=false;
context.S.learning=true;
vm.runInContext("switchModeTools('balanced','light')",context);
const light=context.S.functions;
for(const key of ['search','visit','files','shell','console']) assert.equal(light[key],true,'Light default '+key);
for(const key of ['browser','web','computer','admin','memory','skills','history']) assert.equal(light[key],false,'Light hides '+key);
assert.equal(context.S.learning,false,'Light starts with continuous learning off when not chosen before');
assert.equal(context.S.modeToolSelections.balanced.browser,false,'Standard remembers the disabled browser');
assert.equal(context.S.modeToolSelections.balanced.learning,true,'Standard remembers continuous learning');

// Change selections in Light (allowed ones only), then visit Complete for the first time.
context.S.functions.files=false;
context.S.functions.memory=true;
vm.runInContext("switchModeTools('light','advanced')",context);
for(const key of ['search','visit','files','shell','console','browser','web','computer','admin']) assert.equal(context.S.functions[key],true,'Complete default '+key);
for(const key of ['memory','skills','history']) assert.equal(context.S.functions[key],false,'Complete keeps optional extras off by default');
assert.equal(context.S.learning,false,'Complete keeps continuous learning off by default');

// Returning to Standard restores its last selection; returning to Light restores its last selection.
vm.runInContext("switchModeTools('advanced','balanced')",context);
assert.equal(context.S.functions.browser,false,'Standard keeps browser off');
assert.equal(context.S.functions.shell,false,'Standard keeps commands off');
assert.equal(context.S.functions.web,true,'Standard keeps other defaults');
assert.equal(context.S.learning,true,'Standard keeps continuous learning on');
vm.runInContext("switchModeTools('balanced','light')",context);
assert.equal(context.S.functions.files,false,'Light keeps files off');
assert.equal(context.S.functions.memory,true,'Light keeps memory on');
assert.equal(context.S.functions.browser,false,'Light never carries the browser');
assert.equal(context.S.functions.shell,true,'Light keeps its own commands default');

// Restore defaults for the current mode: all allowed normal tools on, extras and learning off, date on.
context.S.functions.date=false;
vm.runInContext("resetModeTools('light')",context);
for(const key of ['search','visit','files','shell','console','date']) assert.equal(context.S.functions[key],true,'Light restored '+key);
for(const key of ['browser','web','computer','admin','memory','skills','history']) assert.equal(context.S.functions[key],false,'Light restored off '+key);
assert.equal(context.S.learning,false,'Restore turns continuous learning off');
assert.equal(context.S.modeToolSelections.light,undefined,'Restore forgets the old Light snapshot');

// Access gating: console/computer/admin need Whole PC; commands need Whole PC or isolated sandbox.
vm.runInContext("S.agentProfile='advanced'; S.functions.computer=true; S.functions.admin=true; pcAccess={mode:'sandbox',isolation:{available:false}}",context);
assert.equal(context.effectiveFunc('console'),false);
assert.equal(context.effectiveFunc('computer'),false);
assert.equal(context.effectiveFunc('admin'),false);
assert.equal(context.effectiveFunc('shell'),false);
vm.runInContext("pcAccess={mode:'sandbox',isolation:{available:true}}",context);
assert.equal(context.effectiveFunc('shell'),true);
assert.equal(context.effectiveFunc('console'),false);
vm.runInContext("pcAccess={mode:'full_pc',isolation:{available:false}}",context);
assert.equal(context.effectiveFunc('console'),true);
assert.equal(context.effectiveFunc('computer'),true);
assert.equal(context.effectiveFunc('admin'),true);

// The Tools window exposes the restore button and the composer sends only effective switches.
const updates=read('agent/ui/app/models/engines-and-updates.js');
assert.match(updates,/id="resetModeToolsBtn"/,'Tools window has the restore-defaults button');
assert.match(updates,/id="resetModeToolsBtn"[^>]*type="button"[^>]*class="soft-btn reset-defaults-btn"[^>]*aria-haspopup="dialog"/,
  'restore defaults is a real, explicit button that opens a confirmation dialog');
assert.match(updates,/id="resetModeToolsBtn"[\s\S]*?<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">[\s\S]*?<span>Restaurar herramientas predeterminadas<\/span>/,
  'restore defaults shows its own icon and label');
assert.doesNotMatch(updates,/id="resetModeToolsBtn"[^>]*text-btn/,'restore defaults is no longer a faint text link');
assert.match(updates,/resetModeTools\(\)/,'the button restores the current mode defaults');
assert.match(updates,/resetTools\.onclick=async\(\)=>\{if\(!await valConfirm\(\{[\s\S]*?\}\)\)return;resetModeTools\(\);/,
  'restore defaults only runs after the confirmation resolves true');
for(const expected of ["title:'¿Restaurar herramientas predeterminadas?'",'confirm:\'Restaurar\'','cancel:\'Cancelar\''])
  assert.ok(updates.includes(expected),'confirmation asks before resetting: '+expected);
const resetCss=read('agent/ui/styles/panels/12-windows-and-inspectors.css');
const resetRule=resetCss.slice(resetCss.indexOf('#toolsWindow #resetModeToolsBtn.reset-defaults-btn{'));
assert.match(resetRule,/background:color-mix\(in srgb,var\(--accent\) 12%,var\(--panel\)\)!important/,'restore button has a visible fill in every theme');
assert.match(resetRule,/border:1px solid color-mix\(in srgb,var\(--accent\) 48%,var\(--border\)\)!important/,'restore button has a visible boundary');
assert.match(resetRule,/min-height:34px/,'restore button has a real button target size');
assert.match(resetRule,/#resetModeToolsBtn\.reset-defaults-btn:hover:not\(:disabled\)\{[\s\S]*?background:color-mix\(in srgb,var\(--accent\) 22%/,'restore button reacts clearly to hover');
assert.match(resetRule,/#resetModeToolsBtn\.reset-defaults-btn:focus-visible\{outline:2px solid var\(--accent\)/,'restore button shows a keyboard focus ring');
assert.match(resetRule,/prefers-reduced-motion:reduce\)\{[\s\S]*?#resetModeToolsBtn\.reset-defaults-btn\{transition:none!important;\}/,'restore button motion respects reduced motion');
assert.match(read('agent/ui/app/agent/agent-modes.js'),/switchModeTools\(previous,key\)/,'switching modes preserves per-mode selections');
assert.doesNotMatch(read('agent/ui/app/agent/agent-modes.js'),/con aprobación/,'mode descriptions do not promise fixed approvals; the approval level decides');
assert.match(read('agent/ui/app/chat/composer.js'),/Object\.fromEntries\(Object\.keys\(DEF_FUNCS\)\.map\(key=>\[key,effectiveFunc\(key\)\]\)\)/,'the chat request only sends switches allowed and available in the mode');
const composerUi=read('agent/ui/app/chat/composer.js');
assert.match(composerUi,/try\{if\(typeof syncAgentModeSeat==='function'\)syncAgentModeSeat\(\);\}catch/,'busy transitions disable/resync the agent mode segments');
const locales=JSON.parse(read('agent/ui/locales.json'));
for(const key of ['¿Restaurar herramientas predeterminadas?','Restaurar herramientas predeterminadas','Herramientas restablecidas para este modo.','Vuelve a las herramientas activadas por defecto de este modo; los extras opcionales quedan apagados.'])
  assert.equal(Object.keys(locales[key]||{}).length,13,'restore-defaults strings are translated: '+key);
console.log('Mode tools: capability matrix, per-mode selections and restore defaults are wired.');
