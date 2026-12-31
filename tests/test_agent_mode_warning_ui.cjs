// "Activar Agente completo" warning: two opt-out checkboxes ("this session" / "never again"),
// a Settings switch to turn the warning back on, square-checkbox styling and translations.
const fs=require('fs'),vm=require('vm'),assert=require('assert'),path=require('path');
const root=path.join(__dirname,'..'),read=file=>fs.readFileSync(path.join(root,file),'utf8');
const modes=read('agent/ui/app/agent/agent-modes.js');

assert(modes.includes("dialog.id='agentModeWarning'"),'the warning dialog exists');
assert(modes.includes('<label class="agent-mode-choice"><input type="checkbox" data-no-session> No mostrar más en esta sesión</label>'),'first opt-out checkbox: this session');
assert(modes.includes('<label class="agent-mode-choice"><input type="checkbox" data-no-forever> No volver a mostrar</label>'),'second opt-out checkbox: never again');
assert(modes.includes("if(value==='activate')markAgentModeWarning(dialog.querySelector('[data-no-session]').checked,dialog.querySelector('[data-no-forever]').checked);"),'opt-outs are stored only when the user confirms');
assert(modes.includes("sessionStorage.setItem(AGENT_MODE_WARNING_SESSION,'1')"),'the session opt-out uses sessionStorage');
assert(modes.includes("localStorage.setItem(AGENT_MODE_WARNING_FOREVER,'1')"),'the permanent opt-out uses localStorage');
assert(modes.includes("let skipWarning=false;")&&modes.includes("skipWarning=hideWarning.session||hideWarning.forever;"),'either opt-out skips the warning on later switches to Complete');
assert(modes.includes("if(key==='advanced'&&!options.silent&&!skipWarning&&!await showAgentModeWarning())"),'with no active opt-out the warning is asked again');

const storage=()=>{const map=new Map();return{getItem:key=>map.has(key)?map.get(key):null,setItem:(key,value)=>map.set(key,String(value)),removeItem:key=>map.delete(key),dump:()=>Object.fromEntries(map)};};
const begin=modes.indexOf('const AGENT_MODE_WARNING_SESSION='),end=modes.indexOf('function showAgentModeWarning()');
assert(begin>=0&&end>begin);
const context={sessionStorage:storage(),localStorage:storage()};
vm.createContext(context);
vm.runInContext(modes.slice(begin,end)+';globalThis.__mark=markAgentModeWarning;globalThis.__hidden=agentModeWarningHidden;',context);
context.__mark(false,false);
assert.deepEqual({...context.__hidden()},{session:false,forever:false},'nothing is hidden by default');
context.__mark(true,false);
assert.deepEqual({...context.__hidden()},{session:true,forever:false},'session opt-out hides only for this session');
context.__mark(false,true);
assert.deepEqual({...context.__hidden()},{session:true,forever:true},'permanent opt-out hides the warning');
context.__mark(false,false);
assert.deepEqual({...context.__hidden()},{session:true,forever:true},'canceling does not clear an active opt-out');

const hub=read('agent/ui/app/settings/settings-hub.js');
assert(hub.includes('id="showAgentFullWarning" type="checkbox" checked> Mostrar el aviso al activar Agente completo'),'Settings -> General has a switch to re-enable the warning');
assert(hub.includes("localStorage.removeItem('valAgentModeWarningHidden');sessionStorage.removeItem('valAgentModeWarningSession');"),'turning it on clears both opt-outs');
assert(hub.includes("localStorage.setItem('valAgentModeWarningHidden','1')"),'turning it off silences the warning permanently');
assert(hub.includes('syncAgentWarningCheck();'),'the Settings switch is refreshed when the drawer opens');
assert(hub.includes("document.getElementById('drawer')?.addEventListener('fw:open',()=>{loadGlobalInstructions();loadMemory();loadSkills();loadScheduled();syncAgentWarningCheck();});"),'the drawer open hook refreshes the warning switch');

const css=read('agent/ui/styles/panels/01-inspector-and-settings.css');
assert(css.includes('#agentModeWarning .agent-mode-choice input[type=checkbox]{'),'the dialog checkboxes have their own square-box rules');
assert(css.includes('width:16px!important;height:16px!important;'),'the opt-out boxes are 16px square, not the 34x20 switch');
assert(css.includes('border-radius:4px!important'),'the opt-out boxes are rounded squares, not pills');
assert(css.includes('#agentModeWarning .agent-mode-choice input[type=checkbox]::after{content:none!important;display:none!important;}'),'the sliding-switch thumb is removed inside the warning');
assert(css.includes('input[type=checkbox]:checked::before{'),'the square box draws its tick when checked');

const catalog=JSON.parse(read('agent/ui/locales.json'));
const languages=['en','pt','fr','de','ja','zh','ko','hi','id','vi','th','tr','ar'];
for(const phrase of ['No mostrar más en esta sesión','No volver a mostrar','Mostrar el aviso al activar Agente completo'])
  for(const lang of languages) assert(catalog[phrase]?.[lang],`missing ${lang} translation for ${phrase}`);

console.log('Agent-mode warning checkboxes, session/permanent memory and Settings reset are wired.');
