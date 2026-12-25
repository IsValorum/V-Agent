// A reply shows its updates between the groups of tools they introduce (toolSegments in chat.js).
const fs=require('fs'),path=require('path'),assert=require('assert');
const source=fs.readFileSync(path.join(__dirname,'..','agent/ui/app/chat/chat.js'),'utf8');
const start=source.indexOf('function toolSegments(');
const end=source.indexOf('\nfunction renderToolTimeline(',start);
assert.ok(start>=0&&end>start,'toolSegments is in chat.js');
const {toolSegments,thinkingLayout,isLiveUpdateTail}=new Function(source.slice(start,end)+'\nreturn {toolSegments,thinkingLayout,isLiveUpdateTail};')();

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
// Contiguous browser rounds (even with intermediate notes/thinking between them) collapse into one unified browser status session.
{
  const bStart=source.indexOf('function isBrowserTraceCall(');
  const bEnd=source.indexOf('\nfunction renderToolTrace(',bStart);
  const cStart=source.indexOf('function collapseBrowserTimeline(');
  const cEnd=source.indexOf('\nfunction recordToolEvent(',cStart);
  assert.ok(bStart>=0&&bEnd>bStart&&cStart>=0&&cEnd>cStart,'browser helpers exist in chat.js');
  const {isBrowserTraceCall,browserStepInfo,collapseBrowserTimeline}=new Function(
    'const uiText=s=>s; const toolName=c=>String(c?.name||"").split("__").pop();'
    +source.slice(bStart,bEnd)+'\n'+source.slice(cStart,cEnd)
    +'\nreturn {isBrowserTraceCall,browserStepInfo,collapseBrowserTimeline};'
  )();
  const mk=(id,action,extra={})=>({id,name:'pc__browser',args:{action,...extra},status:'completed'});
  assert.strictEqual(isBrowserTraceCall(mk('1','open')),true);
  assert.strictEqual(isBrowserTraceCall({id:'2',name:'fs_read',args:{}}),false);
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
  assert.strictEqual(mixed.at(-1).browserSession,true,'Usando navegador stays at the very end of all generated blocks');
  assert.strictEqual(mixed[mixed.length-2].think,'Sigo con el informe.');
  assert.ok(mixed.some(seg=>seg.calls&&seg.calls[0].name==='computer__window'));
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
  assert.match(composerSrc,/bubble\.after\(browserView\)/,'streamed browser status is pinned below the answer bubble');
  const chatSrc=fs.readFileSync(path.join(__dirname,'..','agent/ui/app/chat/chat.js'),'utf8');
  assert.match(chatSrc,/querySelectorAll\(':scope > \.tool-trace\.tool-trace-browser'\)\)row\.append\(browser\)/,'saved browser status is rendered at the end of the reply');
}

// A short update after any tool is a live tool-update from its first character, exactly like
// browser updates already were; long or multi-paragraph text keeps the ordinary tail.
assert.strictEqual(isLiveUpdateTail('Short intermediate update.'),true);
assert.strictEqual(isLiveUpdateTail(''),false);
assert.strictEqual(isLiveUpdateTail('x'.repeat(321)),false);
assert.strictEqual(isLiveUpdateTail('one\n\ntwo'),false);
assert.strictEqual(isLiveUpdateTail('```js\nx\n```'),false);
const composer=fs.readFileSync(path.join(__dirname,'..','agent/ui/app/chat/composer.js'),'utf8');
assert.match(composer,/const liveTailShape=Boolean\(layout\.segments\)&&typeof isLiveUpdateTail==='function'&&isLiveUpdateTail\(tail\);/);
assert.match(composer,/if\(!streamComplete&&liveTailShape&&toolTrace\.length>0\)/);
assert.match(composer,/timeline\.splice\(bIdx>=0\?bIdx:timeline\.length,0,\{text:tail,_liveTail:true\}\);renderTail='';/);
// Once a tool call exists, text already split into its capsule is settled: it must render complete
// Markdown (not streaming/plain), and the end of streaming must force the final rendering.
assert.match(composer,/const streamingText=!streamComplete&&liveText;/,'settled update capsules render complete');
assert.match(composer,/view\._streaming!==streamingText/,'streaming state changes force a final render');
console.log(JSON.stringify({tool_timeline:true}));
