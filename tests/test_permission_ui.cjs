const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync('agent/ui/app/agent/agent-modes.js','utf8');
const begin=source.indexOf('async function setAgentMode('),end=source.indexOf('function setupAgentModeSeat()',begin);
assert(begin>=0&&end>begin);
const calls=[],switches=[];
const context={AGENT_MODES:{light:{},balanced:{},advanced:{}},busy:false,engineBusy:false,
 S:{agentProfile:'balanced',permissionMode:'ask',functions:{shell:false,computer:false,admin:true}},
 pcAccess:{mode:'sandbox'},showAgentModeWarning:async()=>true,saveSettings(){},syncFunctionControls(){},
 syncServerSwitches(){},syncAgentControls(){},syncAgentModeSeat(){},syncAccessControls(){},
 toolCostRequestKey:'',consultarToolCost(){},note(){},AbortSignal:{timeout(){return null;}},requestJSON:async(url)=>{calls.push(url);return{};},
 currentAgentMode:()=>context.S.agentProfile||'balanced',switchModeTools:(from,to)=>{switches.push([from,to]);}};
vm.createContext(context);vm.runInContext(source.slice(begin,end),context);
(async()=>{
 const original=JSON.stringify(context.S.functions);
 await context.setAgentMode('advanced',{silent:true});
 assert.deepEqual(switches,[['balanced','advanced']],'switching mode saves/restores per-mode tool selections');
 assert.equal(context.pcAccess.mode,'sandbox');assert.equal(context.S.permissionMode,'ask');
 assert.equal(JSON.stringify(context.S.functions),original,'the mode switch itself leaves tool mutation to the per-mode policy');assert(!calls.includes('/api/harness/admin/start'));
 context.pcAccess.mode='full_pc';context.S.permissionMode='auto';
 await context.setAgentMode('light',{silent:true});
 assert.deepEqual(switches,[['balanced','advanced'],['advanced','light']]);
 assert.equal(context.pcAccess.mode,'full_pc');assert.equal(context.S.permissionMode,'auto');
 assert.equal(JSON.stringify(context.S.functions),original);
 const beforeFail=context.S.agentProfile;
 context.requestJSON=async()=>{throw new Error('network down');};
 assert.equal(await context.setAgentMode('balanced',{silent:true}),false,'a failed save is not reported as a mode change');
 assert.equal(context.S.agentProfile,beforeFail,'the local mode stays as it was before the failed save');
 assert.equal(switches.length,2,'no local tool policy changes on failure');
 const settingsSource=fs.readFileSync('agent/ui/app/settings/settings.js','utf8');
 const uBegin=settingsSource.indexOf('function updateToolCount()'),uEnd=settingsSource.indexOf('function pintarToolCost(',uBegin);
 assert(uBegin>=0&&uEnd>uBegin);
 let displayedCount='';
 const sCtx={S:{agentProfile:'advanced',functions:{files:true,search:true,visit:true,sys:true,shell:true,hf:false,browser:true,console:true,web:true,computer:true,admin:true}},
  pcAccess:{mode:'full_pc',isolation:{available:true}},toolCostRequestKey:'',lastToolCost:null,toolCostTimer:null,
  currentAgentMode:()=>'advanced',modeAllowsFunc:()=>true,funcAccessReady:()=>true,
  $:sel=>({set textContent(v){if(sel==='#toolCount')displayedCount=String(v);}}),uiText:s=>s,clearTimeout(){},setTimeout(){}};
 vm.createContext(sCtx);vm.runInContext(settingsSource.slice(uBegin,uEnd),sCtx);
 sCtx.updateToolCount();
 assert.equal(displayedCount,'38');
 sCtx.lastToolCost={active_tools:38};
 sCtx.updateToolCount();
 assert.equal(displayedCount,'38');
 console.log('Profiles preserve access, approvals and use the per-mode tool policy.');
})().catch(error=>{console.error(error);process.exitCode=1;});
