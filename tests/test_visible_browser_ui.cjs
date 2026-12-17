// Visible browser only: the autonomous browser is gone; background use keeps the panel closed and pulses the icon green.
const fs=require('node:fs'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(ROOT,rel),'utf8');
const tools=read('agent/ui/app/agent/tools.js');
const start=tools.indexOf('async function bridgeCommand('),end=tools.indexOf('async function pollBridge(',start);
assert.ok(start>=0&&end>start,'bridgeCommand exists');
const bridge=tools.slice(start,end);
assert.doesNotMatch(bridge,/openDock\s*\(/,'the model never opens the browser panel');
assert.match(bridge,/markAgentUse\(true\)/,'the model use starts the green pulse');
assert.match(bridge,/markAgentUse\(false\)/,'the pulse ends when the model stops');
assert.match(bridge,/newTab\('',true\)/,'a closed panel gets a background tab');
assert.match(tools,/window\.VALBrowser=\{open:url=>\{openDock\(\);navigateActive\(url\);\}/,'the user can still open the panel to watch');
const nstart=tools.indexOf('function normalUrl('),nend=tools.indexOf('function hostOf(',nstart);
assert.ok(nstart>=0&&nend>nstart,'normalUrl exists');
const normalUrl=new Function(tools.slice(nstart,nend)+'; return normalUrl;')();
assert.equal(normalUrl('python 3.13'),'https://www.google.com/search?q=python%203.13','the omnibox searches with Google by default');
assert.equal(normalUrl('https://example.com/a'),'https://example.com/a','explicit URLs still work');
assert.doesNotMatch(tools,/duckduckgo\.com\/\?q=/,'the omnibox no longer defaults to DuckDuckGo');
assert.match(tools,/const show=open&&!agentControlLocked;/,'the tab is shown only when the user has the panel open and the agent is not locking it');
assert.match(tools,/visible:show/,'Tauri receives the visible flag');
assert.match(tools,/let agentPulseTimer=0/,'pulse timer state exists');
assert.match(tools,/function markAgentUse\(active=false\)/,'pulse helper exists');
const css=read('agent/ui/styles/panels/02-windows-browser-and-notices.css');
assert.match(css,/@keyframes browserAgentPulse/,'green pulse animation exists');
assert.match(css,/#22c55e/,'pulse is green');
assert.match(css,/#openBrowser\.agent-active\{/,'the browser logo/button gets the active style');
assert.match(css,/prefers-reduced-motion:reduce\)\{#openBrowser\.agent-active/,'reduced motion keeps a static green state');
const rust=read('desktop/src-tauri/src/main.rs');
assert.match(rust,/async fn browser_tab_open\(app:AppHandle,label:String,url:String,x:f64,y:f64,w:f64,h:f64,visible:Option<bool>\)/,'tab open accepts background visibility');
assert.match(rust,/fn browser_tab_navigate\(app:AppHandle,label:String,url:String,visible:Option<bool>\)/,'tab navigate accepts background visibility');
assert.match(rust,/if show\{let _=view\.show\(\);let _=view\.set_focus\(\);\}else\{let _=view\.hide\(\);\}/,'hidden tabs are not shown or focused');
assert.match(rust,/if visible\.unwrap_or\(true\)\{let _=view\.show\(\);let _=view\.set_focus\(\);\}/,'background navigation does not show or focus the panel');
const html=read('agent/ui/v-agent.html');
assert.doesNotMatch(html,/f_autobrowser|Navegador autónomo/,'the autonomous browser switch is gone');
assert.match(html,/id="browserAgentLock"[^>]*aria-modal="true"/,'the browser lock is a modal dialog');
assert.match(html,/id="browserAgentStop"[^>]*>Detener y tomar el control</,'the user has a visible stop-and-take-control button');
const browserCss=read('agent/ui/styles/panels/02-windows-browser-and-notices.css');
assert.match(browserCss,/\.browser-agent-lock\{position:absolute;inset:0;z-index:80/,'the lock covers the browser dock');
const startup=read('agent/ui/app/core/startup.js');
assert.doesNotMatch(startup,/autobrowser/,'autonomous browser is not a tool switch');
assert.doesNotMatch(read('agent/agent.py'),/fn\.get\("autobrowser"\)/,'the backend no longer enables autonomous browser tools');
assert.match(read('agent/runtime_paths.py'),/existing\['mcpServers'\]\.pop\('autobrowser',None\)/,'old bundled autonomous servers are removed from mcp.json');
assert.doesNotMatch(read('agent/agent_profiles.py'),/autobrowser/,'autonomous browser tools are out of the profile matrix');
assert.match(read('agent/mcp_prompt.py'),/pc__browser.*runs in the background even while the browser panel is closed/s,'the visible browser description explains background use');
assert.match(read('agent/mcp_prompt.py'),/action="search" with query \(Google by default/,'the model knows browser search defaults to Google');
assert.match(read('agent/mcp_prompt.py'),/click a result selector.*do not try to decode redirect hrefs with eval/s,'the model is told to click search results instead of decoding redirects');
assert.match(tools,/function setAgentControl\(locked\)/,'the browser lock state helper exists');
assert.match(tools,/child\.toggleAttribute\('inert',agentControlLocked\)/,'locked browser controls are inert');
assert.match(tools,/agentControlStopped=true;[\s\S]*?\/api\/harness\/browser\/stop/,'the stop button cancels pending browser calls');
assert.match(tools,/const AGENT_STOPPED_MESSAGE="The user stopped the agent's use of the browser/,'the user-stop notice to the model is English');
assert.match(tools,/if\(agentControlLocked&&open\)return;/,'the open panel cannot be closed around the lock');
assert.match(tools,/if\(agentControlLocked&&!agentControlStopped&&!agentTurnRunning\(\)\)setAgentControl\(false\)/,'the browser unlocks when the agent turn ends');
const locales=JSON.parse(read('agent/ui/locales.json'));
for(const key of ['Punto intermedio: añade navegador, HTTP/API, descargas y Hugging Face. El acceso y las aprobaciones se eligen por separado.',
  'Activa todas las herramientas normales, incluidas consola, navegador, control del equipo y administrador. Los extras opcionales siguen apagados y el alcance y las aprobaciones no cambian.'])
  assert.equal(Object.keys(locales[key]||{}).length,13,'updated mode text is translated: '+key);
for(const key of ['El agente está usando el navegador',
  'La página y la barra están bloqueadas mientras el agente trabaja. Puedes detenerlo y recuperar el control.',
  'Detener y tomar el control','Has detenido al agente. El navegador vuelve a estar bajo tu control.'])
  assert.equal(Object.keys(locales[key]||{}).length,13,'browser lock text is translated: '+key);
console.log('Visible browser: background tab, green pulse and panel independent of the model.');
