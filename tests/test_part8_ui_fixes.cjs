// Static guards for the Part 8 UI fixes.
const fs=require('fs'),path=require('path'),assert=require('assert');
const root=path.resolve(__dirname,'..'),read=file=>fs.readFileSync(path.join(root,file),'utf8');
const ordered=(text,a,b)=>{const ia=text.indexOf(a),ib=text.indexOf(b);return ia>=0&&ib>=0&&ia<ib;};

const mc=read('agent/ui/app/models/model-controls.js');
assert(mc.includes('return Boolean(check&&check.ok===true);'),'the local gating requires a passing template check');
assert(mc.includes('const request=++plantillaRequest;'),'template checks are sequenced');
assert(mc.includes('async function loadModel(requestedModel=null)'),'loadModel can load the captured model');
assert(mc.includes('const reloaded=await loadModel(model);'),'applyAndReload reloads the captured model');
assert(mc.includes('if(!reloaded)return;'),'a failed reload is not reported as applied');

const ls=read('agent/ui/app/models/load-settings.js');
assert(ls.includes('memoryKey=key;'),'memoryKey is fixed at schedule time');
assert(ls.includes('activeEngine!==engine||document.getElementById(\'model\')?.value!==model'),'a stale memory estimate is discarded');
assert(ls.includes('if(data.capabilities!==undefined)loadCapabilities=data.capabilities;'),'an error estimate keeps the known capabilities');

const ac=read('agent/ui/app/agent/agent-controls.js');
assert(ac.includes('window.dismissAgentDialogs='),'open dialogs can be dismissed at the end of a generation');
assert(ac.includes('activeGeneration?.controller.signal.aborted||error.status===400'),'expired dialogs close instead of trapping the UI');
assert(ac.includes('const webSearchOn=!!effectiveFunc(\'search\')&&!!effectiveFunc(\'visit\');'),'the globe reflects both web tools');
assert(ac.includes("close.textContent=uiText('Cerrar')"),'approval/question dialogs have an explicit close control');
assert(ac.includes("if(menu.id==='permissionMenu'&&agentModeKey()==='text')return;"),'Chat mode cannot open the permission menu');

const am=read('agent/ui/app/agent/agent-modes.js');
assert(am.includes('setAgentMode.saving'),'mode changes are serialized');
assert(ordered(am,"await requestJSON('/api/harness/preferences'",'if(key!==previous)switchModeTools(previous,key)'),'the mode is saved before local application');
assert(am.includes('access.disabled=chat'),'Chat mode disables the settings access shortcut');

assert(read('agent/ui/app/settings/settings-hub.js').includes('let memoryAddBusy=false;'),'Add memory has a reentry guard');
const st=read('agent/ui/app/settings/settings.js');
assert(st.includes('syncServerSwitches();saveSettings();syncFunctionControls();syncAgentControls();'),'group switches sync child boxes');
assert(st.includes("S.functions.shell = on && funcAccessReady('shell');"),'group switches do not enable an unusable shell');

const models=read('agent/ui/app/models/models.js');
assert(models.includes('current=null;   // a pending detail'),'a pending model detail clears the stale current card');
assert(models.includes('jobsSeq'),'job snapshots are sequenced');
const combined=read('agent/ui/app/models/combined.js');
assert(ordered(combined,"if(!$('#addModelDialog').hidden&&!$('#combinePane').hidden&&!editId)","combined.editing='';combined.named=false"),'openCombined returns before clearing the edit state');

const tools=read('agent/ui/app/agent/tools.js');
assert(tools.includes('consoleSubmitting'),'console run submissions are guarded against double Enter');
const market=read('agent/ui/app/agent/market.js');
assert(market.includes('const request = ++prepareSeq'),'prepare answers are sequenced');
assert(market.includes('const request = ++loadSeq'),'market snapshots are sequenced');
assert(read('agent/ui/app/chat/composer.js').includes('window.dismissAgentDialogs?.();'),'the generation finally dismisses leftover approval dialogs');

console.log('Part 8 UI regression guards OK');
