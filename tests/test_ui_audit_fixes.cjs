// Regression checks for the full UI code & UX audit fixes.
const fs = require('node:fs'), assert = require('node:assert/strict'), path = require('node:path');
const ROOT = path.join(__dirname, '..');
const read = rel => fs.readFileSync(path.join(ROOT, rel), 'utf8');

// 1. Agent controls: no shadowing of global note(), no early return skipping tool checkboxes,
//    and showToolApproval guards against duplicate Escape replies while POST is in flight.
{
  const src = read('agent/ui/app/agent/agent-controls.js');
  assert.doesNotMatch(src, /const note=document\.createElement\('p'\)/, 'must not shadow global note()');
  const syncBody = src.slice(src.indexOf('function syncAgentControls()'), src.indexOf('function showAgentMenu('));
  assert.doesNotMatch(syncBody, /matches\(':popover-open'\).*return;/, 'open thinkingMenu must not skip syncing tool checkboxes');
  const approvalBody = src.slice(src.indexOf('function showToolApproval('), src.indexOf('function showAgentQuestion('));
  assert.match(approvalBody, /let sent=false;/, 'tool approval must guard against duplicate replies');
  assert.match(src, /#executionChangeAccess/, 'permissionMenu must coordinate with #executionChangeAccess');
}

// 2. Settings hub: #userGuide queried on detached general section, saveTask disabled while saving,
//    and load failures show an error instead of staying stuck on "Cargando…".
{
  const src = read('agent/ui/app/settings/settings-hub.js');
  assert.match(src, /general\.querySelector\('#userGuide'\)/, '#userGuide must be queried inside detached general');
  assert.match(src, /saveBtn\.disabled=true;/, 'saveTask must disable button while saving');
  assert.match(src, /if\(editingTaskId===task\.id\)resetTaskForm\(\)/, 'deleting edited task must reset the form');
}

// 3. Palette: rememberPalette only stores customized palettes so cycling palettes never exceeds 4096 B.
{
  const src = read('agent/ui/app/settings/palette.js');
  const fn = src.slice(src.indexOf('function rememberPalette()'), src.indexOf('function syncVisibleGroup()'));
  assert.match(fn, /if\(customized\)saved\[current\.palette\]=modes;else delete saved\[current\.palette\];/);
}

// 4. Plugins & Market: pluginLoad preserves status when requested; market stops background polling when drawer closed.
{
  const plugins = read('agent/ui/app/agent/plugins.js');
  assert.match(plugins, /async function pluginLoad\(keepStatus = false\)/);
  assert.match(plugins, /if \(!keepStatus\) pluginSetStatus\(''\);/);
  const market = read('agent/ui/app/agent/market.js');
  assert.match(market, /!document\.getElementById\('drawer'\)\?\.hidden && settingsCategory === 'market'/);
  assert.match(market, /check\.disabled = true;\s*status\(''\);/, 'toggling an MCP clears the previous status line');
  assert.match(market, /if \(typeof pollMCP === 'function'\) pollMCP\(\);/, 'MCP changes refresh the connections list');
  const settings = read('agent/ui/app/settings/settings.js');
  assert.match(settings, /\$\('#toolsWindow'\)\?\.addEventListener\('fw:open',\(\)=>\{syncDeferTools\(\);if\(typeof pollMCP==='function'\)pollMCP\(\);\}\);/,
    'opening the tools window refreshes MCP connections');
}

// 5. Chat: queuedSendNow clears held, navigateChat checks openConv result, openConv checks before leaveTemporary,
//    sessions flush doesn't clobber newer pending saves, markdown protects links from emphasis regexes.
{
  const composer = read('agent/ui/app/chat/composer.js');
  assert.match(composer, /queuedFollowUp\.held=false;queuedFollowUp\.redirect=true;/);
  assert.match(composer, /reader\.onerror=\(\)=>reject\(reader\.error\|\|new Error/);
  const convs = read('agent/ui/app/chat/conversations.js');
  assert.match(convs, /const opened=await openConv\(chatTrail\[next\],false\);\r?\n\s*if\(opened\)chatTrailCursor=next;/);
  const openBody = convs.slice(convs.indexOf('async function openConv('), convs.indexOf('async function delConv('));
  const findAt = openBody.indexOf('const c = convs.find'), leaveAt = openBody.indexOf('leaveTemporary()');
  assert.ok(findAt >= 0 && leaveAt > findAt, 'openConv must verify target before leaveTemporary()');
  const sessions = read('agent/ui/app/chat/sessions.js');
  assert.match(sessions, /if\(!pendingSessionSaves\.has\(id\)\)pendingSessionSaves\.set\(id,body\);/);
  const md = read('agent/ui/app/chat/markdown.js');
  assert.match(md, /const codes = \[\], links = \[\], images = \[\];/, 'inlineMD must protect link hrefs from emphasis regexes');
  assert.match(md, /if\(refuseWhileBusy\(\)\)return;/, 'save-fix-btn must not clobber input while busy');
}

// 6. Models: API errors/status visible in #apiConnectionHelp + toast, #apiOptions disabled while busy,
//    parseExtraHeadersInput only runs for API, Maya manage button selects maya, model-panel guards null pref.
{
  const engine = read('agent/ui/app/models/engine-controls.js');
  assert.match(engine, /selectedKind==='api'\?parseExtraHeadersInput/);
  assert.match(engine, /const presetNames=\{anthropic:'Claude · Anthropic'/,'saved connections show friendly provider names');
  assert.match(engine, /if\(selectedKind==='api'\|\|connect\)\{if\(\$\('#apiConnectionHelp'\)\)/);
  assert.match(engine, /\$\('#apiOptions'\)\?\.querySelectorAll/);
  assert.match(engine, /isOpen\('engineConfig'\)/);
  const updates = read('agent/ui/app/models/engines-and-updates.js');
  assert.match(updates, /kind\.value='maya';kind\.onchange\?\.\(\);/);
  const panel = read('agent/ui/app/models/model-panel.js');
  assert.match(panel, /if\(!pref\?\.creator\?\.sampling\)return;/);
  assert.match(panel, /S\.effort=pref\.effort\?\?S\.effort;S\.rounds=pref\.rounds\?\?S\.rounds;/);
  const load = read('agent/ui/app/models/load-settings.js');
  assert.match(load, /let engineOptionsSeq=0;/, 'loadEngineOptions must guard against stale responses');
}

// 7. Core & standalone: bootCover dismissed on core failure, setDrawer exposed on window,
//    Ctrl+/ works with Shift (Spanish keyboards), Escape closes findBar, i18n template uses optional chaining,
//    notice link re-enabled in finally, setWindowAnimations finishes closing windows, #queuedMessage observed.
{
  const startup = read('agent/ui/app/core/startup.js');
  assert.match(startup, /if\(!coreReady\)[\s\S]*?bootCover/);
  const controls = read('agent/ui/app/core/controls.js');
  assert.match(controls, /window\.setDrawer=setDrawer;/);
  const tour = read('agent/ui/app/core/tour.js');
  assert.match(tour, /if\(prefs&&!prefs\.tour_done\)/);
  const coreConn = read('agent/ui/app/core/core-connection.js');
  assert.match(coreConn, /finally\{link\.disabled=false;\}/);
  const windows = read('agent/ui/app/core/windows.js');
  assert.match(windows, /if\(item\.closing\)\{item\.el\.hidden=true;item\.closing=false;\}/);
  const polish = read('agent/ui/app/core/polish.js');
  assert.match(polish, /else if \(event\.key === '\/'\)/, 'Ctrl+/ must work when Shift is needed for /');
  assert.match(polish, /else if \(!findBar\.hidden\) \{ event\.preventDefault\(\); closeChatFind\(\); \}/);
  const i18n = read('agent/ui/standalone/i18n.js');
  assert.match(i18n, /const tpl=catalog\[key\]\?\.\[language\];if\(!tpl\)continue;/);
  const html = read('agent/ui/v-agent.html');
  assert.match(html, /id="mcpBtn"[^>]*aria-controls="toolsWindow"/);
  const prefs = read('agent/ui/app/settings/client-preferences.js');
  assert.match(prefs, /'#queuedMessage'/);
}

// 8. Shadow slider removed, engine profiles + Auto lock present, and composer double border always visible.
{
  const html = read('agent/ui/v-agent.html');
  assert.ok(!html.includes('t_shadow'), 'shadow slider must be removed from HTML');
  const startup = read('agent/ui/app/core/startup.js');
  assert.ok(!startup.includes('--panel-shadow'), '--panel-shadow must be removed from startup.js');
  const load = read('agent/ui/app/models/load-settings.js');
  assert.match(load, /id="engineProfileBar"|bar\.id='engineProfileBar'/);
  assert.match(load, /const locked=busy\|\|engineBusy\|\|autoMode;/, 'Auto mode must lock advanced engine options');
  assert.match(load, /input\.disabled=isEngineAutoMode\(\)\|\|busy\|\|engineBusy/, 'Auto mode must lock load fields');
  assert.match(load, /const lockedByLayerMode=key==='fit_target'\?!loadCurrent\.auto:loadCurrent\.auto;/, 'Personalizado keeps fit_target editable with --fit on and layer fields with Por capas');
  const css13 = read('agent/ui/styles/panels/13-engines-layout-and-states.css');
  assert.match(css13, /outline:1px solid color-mix\(in srgb,var\(--text\) 22%,transparent\)!important;/);
  const css14 = read('agent/ui/styles/panels/14-style-presets.css');
  assert.doesNotMatch(css14, /:root\[data-ui-style=cli\] \.compose-surface\{[^}]*outline:none!important;/);
}

console.log('All full UI audit regression checks passed.');
