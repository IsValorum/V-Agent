// Combined-model picker folder, approvals changeable while generating, themed composer borders,
// browser active glow and nested Think scrolling.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(ROOT,rel),'utf8');

// 1. "Elegir archivo de Models" asks the core for the V-Agent models folder; "Elegir otro archivo…" keeps its last folder.
const combined=read('agent/ui/app/models/combined.js');
assert.match(combined,/const kind=slot\?'shard':'shard-models';/,'the main Models button uses the models-folder picker');
assert.match(combined,/JSON\.stringify\(\{kind\}\)/,'the chosen picker kind reaches the core');
assert.match(read('agent/model_import.py'),/'shard-models'/,'the core accepts the models-folder shard picker');
const picker=read('agent/pick_model_file.py');
assert.match(picker,/kind == 'shard-models'/,'the picker knows the models-folder shard kind');
assert.match(picker,/def _vagent_models_folder\(\):/,'the picker resolves the V-Agent models folder');

// 2. Approvals can change during generation for local engines and APIs; the running turn picks it up live.
const controls=read('agent/ui/app/agent/agent-controls.js');
const modeBlock=controls.slice(controls.indexOf('const modes='),controls.indexOf('const hint=',controls.indexOf('const modes=')));
assert.doesNotMatch(modeBlock,/if\(busy\)\{note\(/,'the approval menu is no longer blocked while generating');
assert.match(modeBlock,/S\.permissionMode=mode;saveSettings\(\);syncAgentControls\(\);/,'choosing an approval mode saves it at once');
assert.match(modeBlock,/\/api\/harness\/permission-mode/,'the live choice reaches the running core');
assert.match(modeBlock,/conversation_id:conversation,mode/,'the live update names the active conversation');
const agentPy=read('agent/agent.py');
assert.match(agentPy,/from tool_approvals import APPROVALS,needs_approval,live_mode/,'the tool loop reads the live approval mode');
assert.match(agentPy,/mode=live_mode\(approval_chat_id,body\.get\('permission_mode','ask'\)\)/,'a running turn (and its subagents) uses the latest approval choice');
assert.match(agentPy,/clear_live_mode\(body\.get\('conversation_id'\)\)/,'the live choice is cleared when the turn ends');
const runtime=read('agent/desktop_runtime.py');
assert.match(runtime,/'\/api\/harness\/permission-mode'/,'the core exposes the live approval endpoint');
assert.match(runtime,/active\.get\('conversation_id'\)==chat:set_live_mode\(chat,mode\)/,'live approval changes apply only to the active turn');
const approvals=read('agent/tool_approvals.py');
for(const name of ['set_live_mode','live_mode','clear_live_mode'])assert.match(approvals,new RegExp('def '+name+'\\(conversation'),'live approval helper '+name+' exists');

// 3. Composer controls keep a visible themed border; theme presets supply the edge/fill, Art Deco and Terminal keep theirs.
const workspace=read('agent/ui/styles/base/02-workspace.css');
assert.match(workspace,/\.composer-control \{[^}]*border:1px solid var\(--composer-edge,color-mix\(in srgb,var\(--text\) 16%,transparent\)\)/,'composer controls have a visible edge by default');
assert.match(workspace,/#composerBox #attach \{[^}]*border:1px solid var\(--composer-edge/,'the attach button has the same themed edge');
assert.match(workspace,/#send \{[^}]*border:1px solid color-mix\(in srgb,var\(--accent\) 55%,var\(--composer-edge/,'the send button has a themed accent edge');
const presets=read('agent/ui/styles/panels/14-style-presets.css');
assert.match(presets,/:root\{--composer-edge:color-mix\(in srgb,var\(--text\) 16%,transparent\);--composer-fill:/,'the composer edge/fill variables follow the palette');
assert.match(presets,/:root\[data-ui-style=cli\]\{--composer-edge:var\(--cli-line\)/,'Terminal style uses its own line color');
assert.match(read('agent/ui/styles/panels/11-art-deco.css'),/:root\[data-ui-style=deco\] #composerBox #attach\{/,'Art Deco draws its own frame on the attach button');

// 4. The green agent-use pulse on the browser button is not replaced by the grey hover fill.
const unified=read('agent/ui/styles/panels/10-unified-redesign.css');
assert.match(unified,/#chatwrap \.topbar \.icon-btn:not\(\.agent-active\)\{/,'the generic top-bar icon style skips the active browser button');
assert.match(unified,/#chatwrap \.topbar \.icon-btn:hover:not\(:disabled\):not\(\.agent-active\)\{/,'the grey hover fill skips the active browser button');
assert.match(presets,/:root :is\(\.top-actions \.icon-btn:not\(\.agent-active\),#newTempChat\):is\(:hover,:focus-visible\)/,'theme top-bar hover does not tint the active browser button');
assert.match(presets,/:root\[data-ui-style=liquid\] \.topbar \.icon-btn:not\(\.agent-active\)/,'Liquid pills skip the active browser button');
assert.match(presets,/:root\[data-ui-style=liquid\]:not\(\[data-composer-glass=off\]\) :is\(#projectBtn,#agentModeSegments\)/,'Liquid pills style project and agent mode controls when composer glass is enabled');
const browserCss=read('agent/ui/styles/panels/02-windows-browser-and-notices.css');
assert.match(browserCss,/#openBrowser\.agent-active\{color:#22c55e!important;border-color:#22c55e!important;background:color-mix\(in srgb,#22c55e 16%,var\(--panel\)\)!important;/,'the active browser button stays green');
assert.match(unified,/#chatwrap \.topbar \.icon-btn\.agent-active:not\(#openBrowser\)\{/,'the generic active icon style never overrides the green browser pulse');

// 5. Wheeling, touching or using the keyboard inside an open Think body or code block scrolls that block
//    without marking the chat as scrolling or stopping live updates.
const chat=read('agent/ui/app/chat/chat.js');
assert.match(chat,/function nestedScrollTarget\(target,delta\)\{/,'nested scroll containers are resolved upward through pre and Think bodies');
assert.match(chat,/if\(event\.deltaY&&nestedScrollTarget\(event\.target,event\.deltaY\)\)return;/,'wheel inside a nested Think/code scroller stays in it');
assert.match(chat,/if\(!nestedScrollTarget\(event\.target,delta\)\)userScrollIntent\(Math\.sign\(delta\)\)/,'touch scrolling inside Think/code does not flip chat follow');
assert.match(chat,/chatView\.addEventListener\("keydown", event => \{ if\(event\.target\?\.closest\?\.\('pre,\.think-body'\)\)return;/,'keyboard scrolling inside Think/code is left to that block');
assert.match(chat,/if\(!followStream && !chatHasSelection\(\) && dist < 40\) setFollow\(true, dist\);/,'releasing a scrollbar drag at the bottom resumes following');
assert.match(read('agent/ui/styles/panels/04-conversation-and-sidebar.css'),/#chat \.think-body\{overscroll-behavior:contain;\}/,'Think blocks contain their scroll at their edges without trapping nested code blocks');
{
  const source=chat.slice(chat.indexOf('function nestedScrollTarget('),chat.indexOf('chatView.addEventListener("scroll"'));
  const ctx={getComputedStyle:el=>({overscrollBehaviorY:el.tag==='THINK'?'contain':'auto'}),console};
  vm.createContext(ctx);vm.runInContext(source+';this.nestedScrollTarget=nestedScrollTarget;',ctx);
  const node=(tag,props,parent)=>({tag,parentElement:parent||null,scrollHeight:100,clientHeight:100,scrollTop:0,...props,closest(sel){for(let el=this;el;el=el.parentElement){if((sel.includes('pre')&&el.tag==='PRE')||(sel.includes('.think-body')&&el.tag==='THINK'))return el;}return null;}});
  const think=node('THINK',{scrollHeight:900,clientHeight:220,scrollTop:100});
  const pre=node('PRE',{parentElement:think,scrollHeight:500,clientHeight:180,scrollTop:50});
  assert.equal(ctx.nestedScrollTarget(pre,1),pre,'wheel down inside a long code block scrolls the code block');
  assert.equal(ctx.nestedScrollTarget(pre,-1),pre,'wheel up inside a long code block scrolls the code block');
  pre.scrollTop=0;
  assert.equal(ctx.nestedScrollTarget(pre,-1),think,'at the code top, wheel up continues into the parent Think body');
  assert.equal(ctx.nestedScrollTarget(pre,1),pre,'at the code top, wheel down stays in the code block');
  think.scrollTop=900-220;
  assert.equal(ctx.nestedScrollTarget(think,1),think,'at the Think bottom, contained scrolling does not flip the chat follow state');
  const short=node('PRE',{parentElement:node('THINK',{}),scrollHeight:90,clientHeight:180,scrollTop:0});
  assert.equal(ctx.nestedScrollTarget(short,1),null,'a short non-scrollable block lets the chat handle the wheel');
}
// 6. Top-bar and composer icons are optically centered duotone SVGs with --motion-duration click animations,
//    and engine updates provide immediate download progress without blocking on an offline engine stop.
{
  const html=read('agent/ui/v-agent.html');
  const sheetsCss=read('agent/ui/styles/panels/05-sheets-and-tool-windows.css');
  const motionJs=read('agent/ui/standalone/motion.js');
  const updatesJs=read('agent/ui/app/models/engines-and-updates.js');
  const runtimePy=read('agent/desktop_runtime.py');
  for(const cls of ['ico-search','ico-bookmark','ico-console','ico-browser','ico-sun','ico-folder','ico-plus','ico-think','ico-ctx','ico-tools','ico-shield','ico-send']){
    assert.ok(html.includes(cls),`v-agent.html carries redesigned icon class ${cls}`);
  }
  assert.match(sheetsCss,/#chatwrap \.topbar \.top-actions \.icon-btn\{[^}]*padding:0!important/,'top-bar icon buttons drop asymmetric padding so SVGs stay centered');
  assert.match(sheetsCss,/--ico-dur:calc\(var\(--motion-duration,620ms\)/,'icon click animations follow V-Agent animation speed setting');
  assert.match(motionJs,/btn\.classList\.add\('ico-play'\)/,'clicking top-bar or composer icon buttons plays their animation');
  assert.match(updatesJs,/const pendingProgress=\{engine:body\.engine,phase:'download'/,'engine update click paints download progress immediately');
  assert.match(runtimePy,/before_start=_stop_if_running/,'engine install does not block HTTP response on stopping an offline engine');
}
// 7. Attach button is circular everywhere except Terminal (cli), and Modern Art Deco uses curved frames & sliding toggles.
{
  const unified=read('agent/ui/styles/panels/10-unified-redesign.css');
  const presets=read('agent/ui/styles/panels/14-style-presets.css');
  const switches=read('agent/ui/styles/panels/07-glass-switches-and-fields.css');
  const deco=read('agent/ui/styles/panels/11-art-deco.css');
  assert.match(unified,/:root:not\(\[data-ui-style=cli\]\) #composerBox #attach\{border-radius:50%!important;\}/,'attach button is circular outside Terminal style');
  assert.match(presets,/:root\[data-ui-style=cli\] :is\([^)]*#composerBox #attach[^)]*\)\{[\s\S]*?border-radius:0!important;/,'attach button stays sharp square in Terminal style');
  assert.match(presets,/:root\[data-ui-style=cli\] #chatwrap :is\(\.compose-surface,#composer\),[\s\S]*?border-radius:0!important;/,'Terminal composer is completely sharp with 0px corners');
  assert.doesNotMatch(switches,/:root:not\(\[data-ui-style=deco\]\) body input\[type=checkbox\]/,'Art Deco no longer falls back to boxed checkboxes');
  assert.doesNotMatch(switches,/:root\[data-ui-style=deco\] \.seg-pill\{display:none;\}/,'Art Deco uses sliding segmented pills');
  assert.match(deco,/--control-radius:clamp\(10px,/,'Modern Art Deco uses curved control radii');
  assert.match(deco,/--panel-radius:clamp\(14px,/,'Modern Art Deco uses curved panel radii');
  assert.match(deco,/--deco-crest:/,'Modern Art Deco provides curved filigree ornaments');
}
console.log('Picker folder, live approvals, themed composer borders, browser active glow, icons, instant engine updates and Think scrolling passed.');
