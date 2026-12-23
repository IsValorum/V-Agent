// Browser fluency: steady browsing must not rebuild/rewrite/rerun work for unchanged tabs.
const fs=require('fs'),path=require('path'),assert=require('assert');
const root=path.join(__dirname,'..');
const tools=fs.readFileSync(path.join(root,'agent/ui/app/agent/tools.js'),'utf8');
const css=fs.readFileSync(path.join(root,'agent/ui/styles/panels/02-windows-browser-and-notices.css'),'utf8');

const start=tools.indexOf('async function refreshTab('),end=tools.indexOf('function toggleBookmark(',start);
assert.ok(start>=0&&end>start);
const state={evals:0,inputs:0,tabs:0,records:0,guards:0,value:{url:'https://same.test/',title:'Same',guarded:true}};
const api=new Function('state',`
  let refreshing=false,activeId='tab1',agentControlLocked=true,history=[];let writes=0,recents=0;
  const HISTORY_KEY='h',hostOf=u=>new URL(u).host;
  async function tauri(){state.evals++;return {ok:true,value:state.value};}
  function renderInput(){state.inputs++;} function renderTabs(){state.tabs++;}
  function guardPage(){state.guards++;}
  function write(){writes++;} function renderRecent(){recents++;}
  const tab={id:'tab1',label:'browser1',url:'https://same.test/',title:'Same',view:true};
  ${tools.slice(start,end)}
  return {refreshTab,record,tab,stats:()=>({writes,recents})};
`) (state);
(async()=>{
  await api.refreshTab(api.tab);
  assert.equal(state.evals,1);
  assert.equal(state.inputs+state.tabs+state.records+state.guards,0,
    'unchanged URL/title must not rerender the tab strip, input or history or reproject the guard');
  state.value={url:'https://next.test/',title:'Next',guarded:false};
  await api.refreshTab(api.tab);
  assert.equal(state.inputs,1);assert.equal(state.tabs,1);assert.equal(state.guards,1);
  assert.equal(api.tab.url,'https://next.test/');assert.equal(api.tab.title,'Next');
  assert.deepEqual(api.stats(),{writes:1,recents:1});
  await api.refreshTab(api.tab);
  assert.equal(state.guards,2,'a same-URL reload/SPA that lost the input guard gets it reinstalled');
  assert.equal(state.inputs,1);assert.equal(state.tabs,1);
  state.value.guarded=true;
  await api.refreshTab(api.tab);
  assert.equal(state.guards,2,'a healthy guard stays untouched');
  api.record('https://next.test/','Next');
  assert.deepEqual(api.stats(),{writes:1,recents:1},'the periodic unchanged-title case does not rewrite localStorage');

  assert.match(tools,/const WAVE=2;/,'browser tab startup is paced in pairs');
  assert.match(tools,/if\(document\.hidden\)return;const tab=active\(\)/,'hidden window does not poll the tab DOM');
  assert.match(tools,/guarded:!!\(window\.__valAgentInputGuard\?\.block&&document\.getElementById\(\\'val-agent-input-guard\\'\)\)/,
    'the guard check covers both its listeners and the pointer-blocking overlay');
  assert.match(tools,/const paceTabWave=\(\)=>new Promise\(resolve=>\{[\s\S]{0,300}requestAnimationFrame\(\(\)=>requestAnimationFrame\(done\)\);setTimeout\(done,100\);/,
    'each wave waits for a painted frame (double rAF) with a bounded fallback when rAF is throttled');
  assert.match(tools,/for\(let startIdx=0;startIdx<created\.length;startIdx\+=WAVE\)\{\s*await paceTabWave\(\);/,
    'the first wave also waits for a frame');
  assert.ok((tools.match(/if\(previous&&previous\.id!==tab\.id&&previous\.view\)tauri\('browser_tab_hide',\{label:previous\.label\}\)/g)||[]).length>=2,
    'newTab and navigateTab hide the previous visible WebView without O(N) IPC per navigation');
  assert.match(tools,/function closeDock\(\)\{[\s\S]{0,700}for\(const tab of tabs\)if\(tab\.view\)tauri\('browser_tab_hide',\{label:tab\.label\}\)/,
    'closing the dock hides every loaded WebView, not just the active tab');
  const key=css.indexOf('@keyframes browserAgentPulse');
  assert.ok(key>=0&&css.slice(key,css.indexOf('\n',key)).indexOf('filter:')<0,
    'the active-browser pulse must not animate filter brightness every frame');
  assert.doesNotMatch(css,/#openBrowser\.agent-active svg\{stroke:currentColor!important;filter:drop-shadow/,
    'the active browser icon has no permanent filter layer');
  console.log(JSON.stringify({browser_fluency:true}));
})().catch(error=>{console.error(error);process.exit(1)});
