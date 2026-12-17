// Static and catalog guards for the Part 9 styles/i18n fixes.
const fs=require('fs'),path=require('path'),assert=require('assert');
const root=path.resolve(__dirname,'..'),read=file=>fs.readFileSync(path.join(root,file),'utf8');
const catalog=JSON.parse(read('agent/ui/locales.json'));
const ALL=['en','pt','fr','de','ja','zh','ko','hi','id','vi','th','tr','ar'];
for(const key of ['Finalizado','caracteres anteriores omitidos','Esperando argumentos…','No se pudo respaldar el borrador en disco: {}']){
  assert(catalog[key],'missing catalog key: '+key);
  for(const lang of ALL)assert(typeof catalog[key][lang]==='string'&&catalog[key][lang].trim(),key+' has no '+lang);
  const placeholders=s=>s.match(/\{[^{}]*\}/g)||[];
  for(const lang of ALL)assert.deepEqual(placeholders(catalog[key][lang]),placeholders(key),key+' placeholder mismatch in '+lang);
}

const base=read('agent/ui/styles/base/01-foundation.css');
assert(base.includes('#input:focus-visible { outline:0; }'),'the inner composer focus box is removed');
const composerFocus=read('agent/ui/styles/panels/10-unified-redesign.css');
assert(!composerFocus.includes('#chatwrap .compose-surface:focus-within'),'the extra composer focus halo is gone; it flickered when a mode button took focus');
assert(!base.includes('.breadcrumb>span:first-child'),'the chat title is not hidden on narrow screens');
assert(base.includes('[dir=rtl] #sidebar { transform:translateX(100%); }'),'the mobile sidebar mirrors in RTL');
assert(read('agent/ui/styles/base/02-workspace.css').includes('details.tool > summary:focus-visible'),'tool summary focus is not clipped');
assert(read('agent/ui/styles/base/02-workspace.css').includes('--ui-css-inv-zoom,1'),'viewer geometry compensates CSS zoom');
assert(read('agent/ui/app/core/startup.js').includes("root.setProperty('--ui-css-inv-zoom',String(1/scale));"),'startup publishes the zoom inverse');
assert(read('agent/ui/styles/panels/07-glass-switches-and-fields.css').includes('translateX(-14px)'),'RTL checkbox knob is mirrored');
const browserCss=read('agent/ui/styles/panels/02-windows-browser-and-notices.css');
const consoleRule=(browserCss.match(/\.console-output\{[^{}]*\}/)||[''])[0];
const consoleHitRule=(browserCss.match(/\.console-output mark\.console-hit\.active\{[^{}]*\}/)||[''])[0];
assert(consoleRule.includes('overflow:auto;'),'console body scrolls');
assert(consoleHitRule.includes('color:var(--accent-ink,#101216)'),'console hit uses the readable accent ink');
const conversation=read('agent/ui/styles/panels/04-conversation-and-sidebar.css');
assert(conversation.includes('body[data-theme-mode=day] #chat .tool-monogram'),'the day monogram rule uses the real theme attribute');
assert(conversation.includes('color:var(--accent-ink,#101216)'),'temporary-save hover uses the readable accent ink');
const presets=read('agent/ui/styles/panels/14-style-presets.css');
assert(presets.includes('body[data-theme-mode=day] :is(.err,'),'day error/warning inks are overridden');
const dayRedStart=presets.indexOf('body[data-theme-mode=day] :is(.err,');
const dayRedRule=dayRedStart<0?'':presets.slice(dayRedStart,presets.indexOf('}',dayRedStart)+1);
assert(dayRedRule.includes('color:#8f2c24;'),'the .err day ink override is present');
for(const file of ['agent/ui/styles/base/02-workspace.css','agent/ui/styles/panels/03-surfaces-and-decoration.css','agent/ui/styles/panels/05-sheets-and-tool-windows.css','agent/ui/styles/panels/07-glass-switches-and-fields.css','agent/ui/styles/panels/08-tour-header-and-projects.css','agent/ui/styles/panels/10-unified-redesign.css','agent/ui/styles/panels/13-engines-layout-and-states.css','agent/ui/styles/panels/14-style-presets.css']){
  const s=read(file);let depth=0;
  for(const c of s){if(c==='{')depth++;else if(c==='}')depth--;if(depth<0)break;}
  assert.equal(depth,0,'unbalanced CSS braces in '+file);
}
assert(read('agent/ui/styles/panels/10-unified-redesign.css').includes('#sidebar .conv-group-title'),'the conversation group selector matches the DOM');
assert(read('agent/ui/styles/panels/08-tour-header-and-projects.css').includes('overflow-y:auto'),'the tour card can scroll');

const chat=read('agent/ui/app/chat/chat.js');
assert(chat.includes("uiText('Esperando argumentos…')"),'waiting-for-arguments text is translated');
assert(chat.includes('uiText(call.draft_warning)'),'draft storage warning is translated');
assert(chat.includes('uiText(call.recovery.result)'),'draft recovery notice is translated');
const conversations=read('agent/ui/app/chat/conversations.js');
assert(conversations.includes("match.title==='Nuevo chat'?uiText('Nuevo chat')"),'search results translate the default chat title');

console.log('Part 9 style/i18n regression guards OK');
