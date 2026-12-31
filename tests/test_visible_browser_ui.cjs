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
assert.match(bridge,/markAgentUse\(false(?:,true)?\)/,'release ends the use pulse');
assert.match(bridge,/newTab\('',true\)/,'a closed panel gets a background tab');
assert.match(tools,/window\.VALBrowser=\{open:url=>\{openDock\(\);navigateActive\(url\);\}/,'the user can still open the panel to watch');
const nstart=tools.indexOf('function normalUrl('),nend=tools.indexOf('function hostOf(',nstart);
assert.ok(nstart>=0&&nend>nstart,'normalUrl exists');
const normalUrl=new Function(tools.slice(nstart,nend)+'; return normalUrl;')();
assert.equal(normalUrl('python 3.13'),'https://www.google.com/search?q=python%203.13','the omnibox searches with Google by default');
assert.equal(normalUrl('https://example.com/a'),'https://example.com/a','explicit URLs still work');
assert.equal(normalUrl('C:\\Users\\SS\\foto.png'),'file:///C:/Users/SS/foto.png','absolute Windows paths open as local file URLs');
assert.equal(normalUrl('C:\\Users\\SS\\a b.html'),'file:///C:/Users/SS/a%20b.html','spaces in local paths are encoded');
assert.equal(normalUrl('file:///C:/Users/SS/a%20b.html'),'file:///C:/Users/SS/a%20b.html','explicit file URLs are kept');
assert.doesNotMatch(tools,/duckduckgo\.com\/\?q=/,'the omnibox no longer defaults to DuckDuckGo');
assert.match(tools,/const show=open;/,'the tab stays visible when the browser panel is open, even under agent control');
assert.match(tools,/visible:show/,'Tauri receives the visible flag');
assert.match(tools,/let agentPulseTimer=0/,'pulse timer state exists');
assert.match(tools,/function markAgentUse\(active=false(?:,immediate=false)?\)/,'pulse helper exists');
const css=read('agent/ui/styles/panels/02-windows-browser-and-notices.css');
assert.match(css,/@keyframes browserAgentPulse/,'green pulse animation exists');
assert.match(css,/#22c55e/,'pulse is green');
assert.match(css,/#openBrowser\.agent-active\{/,'the browser logo/button gets the active style');
assert.match(css,/prefers-reduced-motion:reduce\)\{#openBrowser\.agent-active/,'reduced motion keeps a static green state');
const rust=read('desktop/src-tauri/src/main.rs');
assert.match(rust,/async fn browser_tab_open\(app:AppHandle,label:String,url:String,x:f64,y:f64,w:f64,h:f64,visible:Option<bool>,incognito:Option<bool>\)/,'tab open accepts background visibility and incognito');
assert.match(rust,/\.incognito\(incognito\.unwrap_or\(false\)\)/,'new tabs use WebView2 InPrivate when requested');
assert.match(rust,/fn browser_tab_navigate\(app:AppHandle,label:String,url:String,visible:Option<bool>\)/,'tab navigate accepts background visibility');
assert.match(rust,/if show\{let _=view\.show\(\);let _=view\.set_focus\(\);\}else\{let _=view\.hide\(\);\}/,'hidden tabs are not shown or focused');
assert.match(rust,/if visible\.unwrap_or\(true\)\{let _=view\.show\(\);let _=view\.set_focus\(\);\}/,'background navigation does not show or focus the panel');
const html=read('agent/ui/v-agent.html');
assert.doesNotMatch(html,/f_autobrowser|Navegador autónomo/,'the autonomous browser switch is gone');
assert.match(html,/id="browserAgentLock"[^>]*role="region"/,'the browser lock is an inline status region, not a modal');
assert.doesNotMatch(html,/id="browserAgentLock"[^>]*aria-modal=/,'the visible page is not hidden behind a modal');
assert.match(html,/id="browserAgentStop"[^>]*>Detener y tomar el control</,'the user has a visible stop-and-take-control button');
assert.match(html,/id="browserAgentClose"[^>]*>Cerrar panel</,'the panel can be closed without releasing the agent');
assert.ok(html.indexOf('id="browserAgentLock"')<html.indexOf('class="browser-dock-foot"'),'the control bar sits at the bottom of the dock');
const browserCss=read('agent/ui/styles/panels/02-windows-browser-and-notices.css');
assert.match(browserCss,/\.browser-agent-lock\{flex:none;z-index:80/,'the control bar takes bottom layout space instead of covering the page');
assert.doesNotMatch(browserCss,/\.browser-agent-lock\{position:absolute/,'the lock is not a full-screen overlay');
assert.doesNotMatch(browserCss,/\.browser-agent-lock\{[^}]*var\(--bg\) 94%/,'the page is no longer darkened by the lock');
assert.match(browserCss,/\.browser-dock-resize\{[^}]*top:0;bottom:0;width:14px/,'the resize edge spans the full dock and has a larger hit area');
const windowCss=read('agent/ui/styles/panels/14-style-presets.css');
assert.match(windowCss,/#windowControls \.window-control\{width:48px;height:100%/,'window buttons have full flush square hit areas');
assert.match(windowCss,/\.window-control::before\{border-radius:/,'the visible hover highlight is smaller than the hit area');
const startup=read('agent/ui/app/core/startup.js');
assert.doesNotMatch(startup,/autobrowser/,'autonomous browser is not a tool switch');
assert.doesNotMatch(read('agent/agent.py'),/fn\.get\("autobrowser"\)/,'the backend no longer enables autonomous browser tools');
assert.match(read('agent/runtime_paths.py'),/existing\['mcpServers'\]\.pop\('autobrowser',None\)/,'old bundled autonomous servers are removed from mcp.json');
assert.doesNotMatch(read('agent/agent_profiles.py'),/autobrowser/,'autonomous browser tools are out of the profile matrix');
assert.match(read('agent/mcp_prompt.py'),/pc__browser.*works with panel closed/s,'the visible browser description explains background use');
assert.match(read('agent/mcp_prompt.py'),/Search engine for action="search" \(default google\)/,'the model knows browser search defaults to Google');
assert.match(read('agent/mcp_prompt.py'),/Search results may redirect.*never decode redirects with eval/s,'the model is told to click search results instead of decoding redirects');
assert.match(read('agent/mcp_prompt.py'),/upload=selector,paths/,'the model knows the upload action');
assert.match(tools,/action==='upload'/,'the UI bridge passes upload commands');
assert.match(rust,/if \(action === 'upload'\)/,'the DOM bridge fills file inputs with DataTransfer');
assert.match(rust,/else if \(action !== 'press'\)\s*\{\s*return \{ok: false, error: 'Missing selector\.'\}/,'selector stays required for every DOM action except press');
assert.match(rust,/const target = el \|\| \(document\.activeElement/,'press without a selector goes to the focused control');
assert.match(rust,/const notPrevented = target\.dispatchEvent\(new KeyboardEvent\('keydown', options\)\)/,'press dispatches the key on the resolved target');
assert.match(tools,/function setAgentControl\(locked\)/,'the browser lock state helper exists');
assert.match(tools,/node\.toggleAttribute\('inert',agentControlLocked\)/,'locked browser controls are inert');
assert.match(tools,/agentControlStopped=true;[\s\S]*?\/api\/harness\/browser\/stop/,'the stop button cancels pending browser calls');
assert.match(tools,/const AGENT_STOPPED_MESSAGE="The user stopped the agent's use of the browser/,'the user-stop notice to the model is English');
assert.doesNotMatch(tools,/if\(agentControlLocked&&open\)return;/,'the panel can be closed while the agent controls it');
assert.match(tools,/agentClose\.addEventListener\('click',\(\)=>closeDock\(\)\)/,'the new close-panel button keeps the lock');
assert.match(tools,/window\.addEventListener\('val:turn-finished'[\s\S]*?setAgentControl\(false\)/,'the browser unlocks at the real end of the turn');
assert.match(tools,/if\(action==='release'\)\{[\s\S]*?setAgentControl\(false\)/,'the model can release control explicitly');
assert.match(tools,/if\(action==='close'\)\{[\s\S]*?setAgentControl\(false\)/,'closing from the model also releases control');
assert.match(tools,/if\(action==='close'\)\{[^}]*setAgentControl\(false\);markAgentUse\(false(?:,true)?\)/,'closing from the model also ends the use pulse');
assert.doesNotMatch(tools,/agentTurnRunning/,'thinking or other tool calls do not release the browser lock');
assert.match(tools,/id='val-agent-input-guard'/,'agent-controlled pages get a guard that keeps the user from interfering while remaining visible');
assert.match(read('agent/ui/app/chat/composer.js'),/window\.dispatchEvent\(new Event\('val:turn-finished'\)\)/,'setBusy(false) announces the true end of the turn');
const locales=JSON.parse(read('agent/ui/locales.json'));
for(const key of ['Punto intermedio: añade navegador, HTTP/API, descargas y Hugging Face. El acceso y las aprobaciones se eligen por separado.',
  'Activa todas las herramientas normales, incluidas consola, navegador, control del equipo y administrador. Los extras opcionales siguen apagados y el alcance y las aprobaciones no cambian.'])
  assert.equal(Object.keys(locales[key]||{}).length,13,'updated mode text is translated: '+key);
for(const key of ['El agente está usando el navegador',
  'La página queda bloqueada mientras el agente trabaja. Cerrar el panel no lo interrumpe; toma el control solo si quieres usar la página tú.',
  'Cerrar panel','Detener y tomar el control','Has detenido al agente. El navegador vuelve a estar bajo tu control.',
  '¿Cerrar V-Agent mientras el agente trabaja?',
  'Si cierras ahora, se interrumpirá la tarea en curso. ¿Quieres cerrar de todos modos?',
  'Cerrar de todos modos','Seguir trabajando','Ocultar navegador'])
  assert.equal(Object.keys(locales[key]||{}).length,13,'browser lock text is translated: '+key);
assert.match(html,/id="browserDockClose"[^>]*title="Ocultar navegador"/,'browser dock button clearly says Ocultar navegador');
for(const cls of ['ico-b-plus','ico-b-fs','ico-b-hide','ico-b-back','ico-b-fwd','ico-b-reload','ico-b-star','ico-b-hero']){
  assert.ok(html.includes(cls),'browser dock includes redesigned duotone icon '+cls);
}
assert.match(tools,/function dockMotionMs\(\)/,'browser dock open/close animation follows --motion-duration');
assert.match(tools,/getPropertyValue\('--motion-duration'\)/,'browser dock motion is derived from the configured --motion-duration');
assert.match(tools,/Math\.max\(240,Math\.min\(440,ms\)\)/,'browser dock motion is clamped to its current 240–440 ms range');
assert.match(tools,/function watchDockTransition\(onSettled\)/,'browser dock waits for its CSS transition to settle');
assert.match(tools,/dock\.addEventListener\('transitionend',dockTransitionHandler\)/,'the dock listens to the transform transition end');
assert.match(tools,/dock\.dataset\.motion='1'/,'the dock marks its active CSS motion state');
const dockCss=read('agent/ui/styles/panels/02-windows-browser-and-notices.css');
assert.match(dockCss,/--browser-dock-dur:clamp\(240ms,calc\(var\(--motion-duration,620ms\) \* \.56\),440ms\)/,'the dock duration follows the shared motion variable with its current clamp');
assert.match(dockCss,/#browserDock\{[^}]*transition:transform var\(--browser-dock-dur\) var\(--browser-dock-ease\)/,'browser dock animates smoothly when opening and hiding through its CSS transform transition');
console.log('Visible browser: background tab, green pulse, smooth animations, icons and panel independent of the model.');
