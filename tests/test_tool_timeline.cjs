// A reply shows its updates between the groups of tools they introduce (toolSegments in chat.js).
const fs=require('fs'),path=require('path'),assert=require('assert');
const source=fs.readFileSync(path.join(__dirname,'..','agent/ui/app/chat/chat.js'),'utf8');
const start=source.indexOf('function toolSegments(');
const end=source.indexOf('\nfunction renderToolTimeline(',start);
const computerStart=source.indexOf('function isComputerTraceCall(');
const computerEnd=source.indexOf('\n}',computerStart)+2;
assert.ok(start>=0&&end>start,'toolSegments is in chat.js');
assert.ok(computerStart>=0&&computerEnd>computerStart,'isComputerTraceCall is in chat.js');
const {toolSegments,thinkingLayout,topReasoningInComputerSession}=new Function(
  source.slice(computerStart,computerEnd)+'\n'+source.slice(start,end)
  +'\nreturn {toolSegments,thinkingLayout,topReasoningInComputerSession};')();

const text='Reading the config. Found the port; now writing. Done: the port is 8080.';
const first=text.indexOf('Found'),second=text.indexOf('Done');
const trace=[{id:'a',textAt:first},{id:'b',textAt:first},{id:'c',textAt:second}];
const segments=toolSegments(text,trace);
assert.deepStrictEqual(segments.map(s=>s.calls?s.calls.map(c=>c.id).join(''):'text:'+s.text.trim()),[
  'text:Reading the config.','ab','text:Found the port; now writing.','c','text:Done: the port is 8080.']);

// Calls with no text before them: one group on top, the whole text after.
assert.deepStrictEqual(toolSegments('Answer.',[{id:'a',textAt:0},{id:'b',textAt:0}]).map(s=>s.calls?s.calls.length:s.text),[2,'Answer.']);
// Only blank text between two calls keeps them in one group.
assert.deepStrictEqual(toolSegments('Hi.\n\nBye.',[{id:'a',textAt:3},{id:'b',textAt:5}]).map(s=>s.calls?s.calls.length:s.text),['Hi.',2,'\n\nBye.']);
// Replies saved before calls kept their place keep the former layout.
assert.strictEqual(toolSegments('x',[{id:'a'}]),null);
assert.strictEqual(toolSegments('x',[]),null);
// A text replaced by a shorter one never cuts past its end.
assert.deepStrictEqual(toolSegments('Short.',[{id:'a',textAt:40}]).map(s=>s.calls?'calls':s.text),['Short.','calls','']);
// Thinking after a tool round is its own block after those tools, not more of the first block.
{
  const reasoning='Plan the page. The save worked; check the colours.';
  const later=reasoning.indexOf('The save');
  const call={id:'w',textAt:'Saving it.'.length,thinkAt:later};
  const kind=s=>s.calls?'calls':s.think!==undefined?'think:'+s.think.trim():'text:'+s.text.trim();
  assert.deepStrictEqual(toolSegments('Saving it. All done.',[call],reasoning).map(kind),
    ['think:Plan the page.','text:Saving it.','calls','think:The save worked; check the colours.','text:All done.']);
  const layout=thinkingLayout('Saving it. All done.',[call],reasoning);
  assert.strictEqual(layout.top,'Plan the page. ','the first round keeps the top block');
  assert.deepStrictEqual(layout.timeline.map(s=>kind(s).split(':')[0]),['text','calls','think']);
  assert.strictEqual(layout.tail,' All done.');
  // Two rounds of tools: each round's thinking follows its own tools.
  assert.deepStrictEqual(toolSegments('',[{id:'1',textAt:0,thinkAt:3},{id:'2',textAt:0,thinkAt:6}],'A. B. C.').map(kind),
    ['think:A.','calls','think:B.','calls','think:C.','text:']);
  // No thinking before the first call: nothing on top, the later thinking below the tools.
  assert.strictEqual(thinkingLayout('',[{id:'1',textAt:0,thinkAt:0}],'After.').top,'');
  // Replies saved before calls kept where the thinking stood keep it whole on top.
  const old=thinkingLayout('Done.',[{id:'1',textAt:0}],'All of it.');
  assert.strictEqual(old.top,'All of it.');
  assert.ok(old.timeline.every(s=>s.think===undefined));
  // A reply without tools keeps the whole thinking on top.
  assert.strictEqual(thinkingLayout('Hi.',[],'Think.').top,'Think.');
  // A reasoning shortened afterwards (reasoning_fixed) never cuts past its end.
  assert.deepStrictEqual(toolSegments('',[{id:'1',textAt:0,thinkAt:99}],'Short.').map(kind),['think:Short.','calls','text:']);
}
// Only the reasoning before the very first Computer Use group is moved into that notification. If a normal
// tool or visible text came first, moving the top block would put it out of chronological order.
{
  const computer={id:'c',name:'computer__screen_capture',textAt:0,thinkAt:3};
  const normal={id:'n',name:'pc__fs_read',textAt:0,thinkAt:3};
  assert.strictEqual(topReasoningInComputerSession(thinkingLayout('',[computer],'A. B.')),true,
    'a reply that starts with Computer Use keeps its top thinking inside the notification');
  const afterNormal=thinkingLayout('Uno. Dos.',[normal,{...computer,textAt:5}],'A. B.');
  assert.strictEqual(afterNormal.timeline[0].calls[0].name,'pc__fs_read');
  assert.strictEqual(topReasoningInComputerSession(afterNormal),false,
    'top thinking stays above a normal tool that came before Computer Use');
  const afterText=thinkingLayout('Hola. ',[{...computer,textAt:6}],'A. B.');
  assert.strictEqual(afterText.timeline[0].text,'Hola. ');
  assert.strictEqual(topReasoningInComputerSession(afterText),false,
    'visible text before Computer Use is not reordered below the top thinking');
  assert.ok(source.includes('if(computer&&layout.top&&topReasoningInComputerSession(layout))'),
    'the saved render path uses the same top-reasoning condition');
}
// Contiguous browser rounds (even with intermediate notes/thinking between them) collapse into one unified browser status session.
{
  const bStart=source.indexOf('function isBrowserTraceCall(');
  const bEnd=source.indexOf('\nfunction renderToolTrace(',bStart);
  const cStart=source.indexOf('function traceSessionKind(');
  const cEnd=source.indexOf('\nfunction recordToolEvent(',cStart);
  assert.ok(bStart>=0&&bEnd>bStart&&cStart>=0&&cEnd>cStart,'session helpers exist in chat.js');
  const {isBrowserTraceCall,isComputerTraceCall,browserSessionReleased,computerSessionReleased,browserStepInfo,collapseBrowserTimeline,collapseToolSessions}=new Function(
    'const uiText=s=>s; const toolName=c=>String(c?.name||"").split("__").pop();'
    +source.slice(bStart,bEnd)+'\n'+source.slice(cStart,cEnd)
    +'\nreturn {isBrowserTraceCall,isComputerTraceCall,browserSessionReleased,computerSessionReleased,browserStepInfo,collapseBrowserTimeline,collapseToolSessions};'
  )();
  const mk=(id,action,extra={})=>({id,name:'pc__browser',args:{action,...extra},status:'completed'});
  assert.strictEqual(isBrowserTraceCall(mk('1','open')),true);
  assert.strictEqual(isBrowserTraceCall({id:'2',name:'fs_read',args:{}}),false);
  assert.strictEqual(browserSessionReleased([mk('1','release')]),true,'browser release marks the session as finished');
  assert.strictEqual(browserSessionReleased([mk('1','close')]),true,'browser close also releases it');
  assert.strictEqual(browserSessionReleased([mk('1','snapshot')]),false,'a browser session without release is still active');
  assert.strictEqual(browserSessionReleased([mk('1','release'),mk('2','snapshot')]),false,
    'a browser call after release starts the session again');
  assert.strictEqual(computerSessionReleased([{name:'computer__screen_capture',status:'completed',ok:true},
                                              {name:'computer__release',status:'completed',ok:true}]),true);
  assert.strictEqual(computerSessionReleased([{name:'computer__screen_capture',status:'completed',ok:true}]),false);
  assert.strictEqual(computerSessionReleased([{name:'computer__release',status:'blocked',ok:false}]),false);
  assert.strictEqual(browserStepInfo(mk('1','open',{url:'https://science.nasa.gov/roman'})).verb,'Visitando página');
  assert.strictEqual(browserStepInfo(mk('2','search',{queries:['a','b']})).verb,'Realizando búsquedas');
  assert.strictEqual(browserStepInfo(mk('3','open_tabs',{urls:['https://a.test','https://b.test']})).verb,'Visitando páginas');
  assert.strictEqual(browserStepInfo({id:'4',name:'web__download',args:{url:'https://a.test/f.pdf'}}).verb,'Descargando');
  const timeline=[
    {text:'Voy a abrir la página de NASA.'},
    {calls:[mk('1','open',{url:'https://nasa.gov/old'})]},
    {think:'Checking 404'},
    {text:'Esa URL da 404; busco la correcta.'},
    {calls:[mk('2','search',{query:'NASA Roman'})]},
    {text:'Encontré science.nasa.gov; entro.'},
    {calls:[mk('3','open',{url:'https://science.nasa.gov/mission/roman/'})]},
    {calls:[mk('4','snapshot')]},
  ];
  const collapsed=collapseBrowserTimeline(timeline,false);
  assert.strictEqual(collapsed.length,4,'short updates stay visible in order above; intermediate Think blocks move inside Usando navegador history');
  assert.strictEqual(collapsed[0].text,'Voy a abrir la página de NASA.');
  assert.strictEqual(collapsed[1].text,'Esa URL da 404; busco la correcta.');
  assert.strictEqual(collapsed[2].text,'Encontré science.nasa.gov; entro.');
  assert.strictEqual(collapsed[3].browserSession,true,'Usando navegador stays pinned at the bottom');
  assert.strictEqual(collapsed[3].calls.length,4);
  assert.strictEqual(collapsed[3].history.length,5,'4 browser calls + 1 intermediate Think block in chronological order');
  assert.strictEqual(collapsed[3].history[1].think,'Checking 404','intermediate Think block sits inside Usando navegador history');
  // Live streaming thinking keeps updates above Usando navegador and tucks live Think inside history with thinkingNow=true.
  const live=collapseBrowserTimeline([
    {calls:[mk('1','search',{query:'x'})]},
    {text:'Buscando otra fuente.'},
    {think:'Deciding next page'},
  ],true,true);
  assert.strictEqual(live.length,2);
  assert.strictEqual(live[0].text,'Buscando otra fuente.');
  assert.strictEqual(live[1].browserSession,true);
  assert.strictEqual(live[1].thinkingNow,true);
  assert.strictEqual(live[1].history[1].think,'Deciding next page');
  assert.strictEqual(live[1].history[1].live,true);
  // When a live short update is already streaming after Think, Think stays inside Usando navegador history with thinkingNow=false.
  const liveTyping=collapseBrowserTimeline([
    {calls:[mk('1','search',{query:'x'})]},
    {think:'Deciding next page'},
  ],true,false);
  assert.strictEqual(liveTyping.length,1);
  assert.strictEqual(liveTyping[0].browserSession,true);
  assert.strictEqual(liveTyping[0].thinkingNow,false);
  assert.strictEqual(liveTyping[0].history[1].think,'Deciding next page');
  assert.strictEqual(liveTyping[0].history[1].live,false);
  // Non-browser turns after the browser session never bury the notification in the middle:
  // the session stays last and every later text/think group stays above it.
  const mixed=collapseBrowserTimeline([
    {calls:[mk('1','open',{url:'https://a.test'})]},
    {text:'Navegador listo.'},
    {calls:[{id:'w',name:'computer__window',args:{},status:'completed'}]},
    {text:'Ventana enfocada.'},
    {think:'Sigo con el informe.'},
  ],false);
  assert.strictEqual(mixed.at(-1).computerSession,true,'Computer Use is pinned at the very end of all generated blocks');
  assert.strictEqual(mixed.at(-2).browserSession,true,'Usando navegador stays pinned too');
  assert.strictEqual(mixed.at(-3).think,'Sigo con el informe.');
  assert.strictEqual(mixed.find(seg=>seg.computerSession).calls[0].name,'computer__window','a lone computer call also gets the Computer Use notification');
  // Two separated browser rounds merge into one pinned notification at the end.
  const twice=collapseBrowserTimeline([
    {calls:[mk('1','open',{url:'https://a.test'})]},
    {calls:[{id:'r',name:'pc__fs_read',args:{path:'a'},status:'completed'}]},
    {calls:[mk('2','snapshot')]},
  ],false);
  assert.strictEqual(twice.filter(seg=>seg.browserSession).length,1);
  assert.strictEqual(twice.at(-1).browserSession,true);
  assert.deepStrictEqual(twice.at(-1).calls.map(c=>c.id),['1','2']);
  const composerSrc=fs.readFileSync(path.join(__dirname,'..','agent/ui/app/chat/composer.js'),'utf8');
  assert.ok(!composerSrc.includes('previousSession.after(view)'),'streamed session notifications are not moved below the answer bubble');
  const chatSrc=fs.readFileSync(path.join(__dirname,'..','agent/ui/app/chat/chat.js'),'utf8');
  assert.ok(!chatSrc.includes("row.querySelectorAll(':scope > .tool-trace.tool-trace-browser, :scope > .tool-trace.tool-trace-computer')"),'saved session notifications are not moved below the answer bubble');
  assert.ok(chatSrc.includes('const textContent=message.role===\'assistant\'?renderToolTimeline(row,String(message.content||\'\'),message.tool_trace,message.reasoning_content||\'\'):String(message.content||\'\');'),'the timeline (with its session notification) is laid out before the final answer bubble');
}

// Computer Use rounds, intermediate thinking and text updates collapse into ONE pinned notification.
{
  const bStart=source.indexOf('function isBrowserTraceCall(');
  const bEnd=source.indexOf('\nfunction renderToolTrace(',bStart);
  const cStart=source.indexOf('function traceSessionKind(');
  const cEnd=source.indexOf('\nfunction recordToolEvent(',cStart);
  const {isComputerTraceCall,collapseToolSessions}=new Function(
    'const uiText=s=>s; const toolName=c=>String(c?.name||"").split("__").pop();'
    +source.slice(bStart,bEnd)+'\n'+source.slice(cStart,cEnd)
    +'\nreturn {isComputerTraceCall,collapseToolSessions};'
  )();
  const ck=(id,short,args={})=>({id,name:'computer__'+short,args,status:'completed'});
  assert.strictEqual(isComputerTraceCall(ck('1','screen_capture')),true);
  assert.strictEqual(isComputerTraceCall(ck('1','release')),true);
  assert.strictEqual(isComputerTraceCall({id:'x',name:'pc__fs_read'}),false);
  const timeline=[
    {calls:[ck('1','screen_capture')]},
    {think:'Miro la pantalla.'},
    {text:'Capturo para localizar el botón.'},
    {calls:[ck('2','mouse',{action:'click',x:1,y:2})]},
    {think:'Pulso el botón.'},
    {calls:[ck('3','keyboard',{action:'type',text:'hola'})]},
    {calls:[ck('4','screen_capture')]},
  ];
  const collapsed=collapseToolSessions(timeline,kind=>kind==='computer',false);
  assert.strictEqual(collapsed.length,2,'one text update stays above one Computer Use notification');
  assert.strictEqual(collapsed[0].text,'Capturo para localizar el botón.');
  assert.strictEqual(collapsed[1].computerSession,true,'the Computer Use notification is pinned at the end');
  assert.deepStrictEqual(collapsed[1].calls.map(c=>c.id),['1','2','3','4']);
  assert.strictEqual(collapsed[1].history.length,6,'four calls and two thinking blocks in chronological order');
  assert.strictEqual(collapsed[1].history[1].think,'Miro la pantalla.');
  assert.strictEqual(collapsed[1].history[3].think,'Pulso el botón.');
  assert.strictEqual(collapsed.filter(s=>s.computerSession).length,1);
  // Trailing thinking stays inside when requested (the saved reply and live streaming do this for Computer Use).
  const trailing=collapseToolSessions([{calls:[ck('1','screen_capture')]},{think:'Reviso el resultado.'}],kind=>kind==='computer',false);
  assert.strictEqual(trailing.length,1);
  assert.strictEqual(trailing[0].computerSession,true);
  assert.strictEqual(trailing[0].history[1].think,'Reviso el resultado.');
  // Live thinking is marked inside the notification and intermediate text stays above it.
  const live=collapseToolSessions([{calls:[ck('1','screen_capture')]},{text:'Capturando otra vez.'},{think:'Decido el siguiente paso.'}],kind=>kind==='computer',kind=>kind==='computer');
  assert.strictEqual(live.length,2);
  assert.strictEqual(live[0].text,'Capturando otra vez.');
  assert.strictEqual(live[1].computerSession,true);
  assert.strictEqual(live[1].thinkingNow,true);
  assert.strictEqual(live[1].history[1].live,true);
  // Two separated Computer Use runs merge into the same one notification, and the file read made between
  // them travels inside it too: every round of the task is in the one notification.
  const twice=collapseToolSessions([
    {calls:[ck('1','screen_capture')]},
    {calls:[{id:'r',name:'pc__fs_read',args:{path:'a'},status:'completed'}]},
    {calls:[ck('2','mouse',{action:'click',x:1,y:2})]},
  ],false);
  assert.strictEqual(twice.filter(s=>s.computerSession).length,1);
  assert.strictEqual(twice.at(-1).computerSession,true);
  assert.deepStrictEqual(twice.at(-1).calls.map(c=>c.id),['1','r','2']);
  assert.ok(twice.at(-1).history.some(h=>h.call&&h.call.id==='r'),'the intermediate file read is inside the Computer Use history');
  // A tool used after the last Computer Use call keeps its own group; the notification stays pinned below.
  const after=collapseToolSessions([
    {calls:[ck('1','screen_capture')]},
    {calls:[{id:'r2',name:'pc__fs_read',args:{path:'b'},status:'completed'}]},
  ],false);
  assert.strictEqual(after.at(-1).computerSession,true);
  assert.ok(after.some(s=>s.calls&&s.calls[0].id==='r2'),'tools after the last Computer Use call keep their own group');
  // A mixed round (a file read next to a keyboard call) belongs to the Computer Use session.
  const mixedRound=collapseToolSessions([
    {calls:[ck('1','screen_capture')]},
    {calls:[{id:'r3',name:'pc__fs_read',args:{path:'c'},status:'completed'},ck('2','keyboard',{action:'key',keys:'Enter'})]},
  ],false);
  assert.strictEqual(mixedRound.filter(s=>s.computerSession).length,1);
  assert.deepStrictEqual(mixedRound.at(-1).calls.map(c=>c.id),['1','r3','2']);
  // The reply keeps the first thinking inside the Computer Use notification, not on top of the message.
  const chatSrc=fs.readFileSync(path.join(__dirname,'..','agent/ui/app/chat/chat.js'),'utf8');
  assert.ok(chatSrc.includes("computer.history.unshift({think:layout.top,id:'cthink-top',live:false})"),'first-round thinking goes inside Computer Use');
  assert.ok(chatSrc.includes('const topInComputer=Boolean(top&&topReasoningInComputerSession(layout));'),'renderChat skips the top think only when Computer Use opens the reply');
  const composerSrc=fs.readFileSync(path.join(__dirname,'..','agent/ui/app/chat/composer.js'),'utf8');
  assert.ok(composerSrc.includes("collapseToolSessions(rawTimeline,kind=>kind==='computer'||keepBrowserTrailing,kind=>kind==='computer'?activeComputerPending&&!tailTrim&&!toolsRunning:activeBrowserPending&&!tailTrim&&!toolsRunning)"),'live timeline collapses Computer Use with browser sessions');
  assert.ok(composerSrc.includes("computer.history.unshift({think:topReasoning,id:'cthink-top',live:false})"),'live top reasoning moves inside Computer Use');
  assert.ok(composerSrc.includes('if(topReasoning&&typeof topReasoningInComputerSession===\'function\'&&topReasoningInComputerSession(layout))'),'live top reasoning uses the same first-tool condition');
  assert.ok(!composerSrc.includes('const sessionViews=traceViews.filter(view=>view&&(view._browserMeta?.browserSession||view._browserMeta?.computerSession));'),'streamed session notifications stay before the streaming answer bubble');
  assert.ok(chatSrc.includes('const computerOnly=Boolean(browserMeta?.computerSession||(trace.length>0&&trace.every(isComputerTraceCall)));'),'updateToolTrace recognises a Computer Use session');
  assert.ok(chatSrc.includes("section.classList.toggle('tool-trace-computer',computerOnly);"),'the Computer Use notification gets its own style hook');
  assert.ok(chatSrc.includes("const sessionActive=browserOnly?'Usando navegador':computerOnly?'Usando Computer Use':'';"),'the Computer Use summary is labelled while active');
  assert.ok(chatSrc.includes("const sessionLabel=released?(browserOnly?'Usé Navegador':'Usé Computer Use'):sessionActive;"),'released sessions use the past-tense labels');
  const css=fs.readFileSync(path.join(__dirname,'..','agent/ui/styles/panels/04-conversation-and-sidebar.css'),'utf8');
  assert.ok(css.includes(':is(.tool-trace-browser,.tool-trace-computer)>details.tool-trace-group>summary.tool-overview'),'Computer Use uses the browser notification style');
}

// While streaming, text with no tool call after it is indistinguishable from a final answer.
// Never guess by length or shape: the uncommitted tail stays in the normal reply bubble, and it
// becomes an intermediate update capsule only once a tool call actually starts (then it is a
// timeline text segment, so it never flips back as it grows). Final answers keep that normal bubble.
assert.ok(!source.includes('function isLiveUpdateTail('),'no length/shape heuristic classifies live text');
const composer=fs.readFileSync(path.join(__dirname,'..','agent/ui/app/chat/composer.js'),'utf8');
for(const banned of ['initialLiveUpdate','liveTailShape','isLiveUpdateTail','_liveTail','mayUseTools'])
  assert.ok(!composer.includes(banned),'composer has no speculative update classification: '+banned);
assert.match(composer,/let renderTail=tail;/,'the tail stays in the normal reply bubble until a tool call exists');
assert.match(composer,/hasReasoning\|\|hasTools\|\|streamComplete/,
  'the placeholder bubble is hidden under reasoning/tools or once the reply is complete');
// Saved replies start with a top thinking block (renderChat) and renderToolTimeline must not add it
// again when the first timeline segment is a text update or a browser session instead of a tool group.
assert.ok(source.includes("if(merged.top&&!row.querySelector(':scope > details.think'))row.append(thinkBlock(merged.top));"),
  'the saved timeline never duplicates the top-level Pensamiento block');
assert.ok(source.includes("const sessionActive=browserOnly?'Usando navegador':computerOnly?'Usando Computer Use':'';"));
assert.ok(source.includes("const sessionLabel=released?(browserOnly?'Usé Navegador':'Usé Computer Use'):sessionActive;"));
assert.ok(source.includes('const released=browserOnly?browserSessionReleased(trace):computerOnly?computerSessionReleased(trace):false;'));
// Once a tool call exists, text already split into its capsule is settled: it must render complete
// Markdown (not streaming/plain), and the end of streaming must force the final rendering.
assert.match(composer,/const streamingText=!streamComplete&&liveText;/,'settled update capsules render complete');
assert.match(composer,/view\._streaming!==streamingText/,'streaming state changes force a final render');
// Mixed rounds combining integrated browser, Computer Use and plan/goal calls must keep both
// session pills visible and never swallow plan/goal into Computer Use.
{
  const bStart=source.indexOf('function isBrowserTraceCall(');
  const bEnd=source.indexOf('\nfunction renderToolTrace(',bStart);
  const cStart=source.indexOf('function traceSessionKind(');
  const cEnd=source.indexOf('\nfunction recordToolEvent(',cStart);
  const {collapseToolSessions,browserSessionReleased,computerSessionReleased}=new Function(
    'const uiText=s=>s; const toolName=c=>String(c?.name||"").split("__").pop();'
    +source.slice(bStart,bEnd)+'\n'+source.slice(cStart,cEnd)
    +'\nreturn {collapseToolSessions,browserSessionReleased,computerSessionReleased};'
  )();
  const mixed=collapseToolSessions([
    {calls:[{id:'v1',name:'search__web_visit',status:'completed'},{id:'b1',name:'pc__browser',args:{action:'open'},status:'completed'},{id:'co1',name:'pc__console',status:'completed'}]},
    {calls:[{id:'v2',name:'search__web_visit',status:'completed'},{id:'b2',name:'pc__browser',args:{action:'snapshot'},status:'completed'},{id:'c1',name:'computer__screen_capture',status:'completed'}]},
    {calls:[{id:'c2',name:'computer__mouse',args:{action:'click'},status:'completed'},{id:'b3',name:'pc__browser',args:{action:'release'},status:'completed'},{id:'d1',name:'pc__doc_read',status:'completed'}]},
    {calls:[{id:'c3',name:'computer__release',status:'completed'},{id:'p1',name:'agent__plan',status:'completed'},{id:'g1',name:'agent__goal',status:'completed'}]},
  ],kind=>kind==='computer',false);
  const browserSeg=mixed.find(s=>s.browserSession);
  const computerSeg=mixed.find(s=>s.computerSession);
  assert.ok(browserSeg,'browser pill must appear even when pc__browser shares a round with other tools');
  assert.deepStrictEqual(browserSeg.calls.map(c=>c.id),['b1','b2','b3']);
  assert.strictEqual(browserSessionReleased(browserSeg.calls),true);
  assert.ok(computerSeg,'Computer Use pill must appear in mixed rounds');
  assert.ok(computerSeg.calls.every(c=>c.name!=='pc__browser'&&c.name!=='agent__plan'&&c.name!=='agent__goal'));
  assert.strictEqual(computerSessionReleased(computerSeg.calls),true);
  assert.ok(mixed.some(s=>s.calls&&s.calls.some(c=>c.name==='agent__plan')&&s.calls.some(c=>c.name==='agent__goal')),'plan and goal stay in normal rounds');
}

// A unified work group opens fluidly: headers paint synchronously for the height animation, but
// tool bodies and nested Pensamiento Markdown are built only when their own disclosure opens.
assert.ok(source.includes('if (!group.open || !card.open) return;'),
  'closed tool cards never build their parameters/results inside a group');
assert.ok(source.includes('if(thinkEl.open){')&&!source.includes('if((group.open&&thinkEl.open)||!live){'),
  'nested Pensamiento content renders only when its own disclosure is open');
assert.ok(source.includes("val:details-opening"),'tool trace disclosures render before the motion policy measures them');
const motionSource=fs.readFileSync(path.join(__dirname,'..','agent/ui/standalone/motion.js'),'utf8');
const dispatchAt=motionSource.indexOf("details.dispatchEvent(new CustomEvent('val:details-opening'))");
const measureAt=motionSource.indexOf('const end=next?details.getBoundingClientRect().height',dispatchAt);
assert.ok(dispatchAt>0&&measureAt>dispatchAt,
  'the lazy disclosure renders before its end height is measured for the animation');
console.log(JSON.stringify({tool_timeline:true}));
