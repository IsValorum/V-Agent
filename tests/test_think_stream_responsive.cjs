// A long live Think block must not re-parse and rebuild its Markdown on every frame while the model generates:
// while it grows it is appended as plain text, then formatted once it closes or the reply ends, at the same
// per-frame cadence as normal streamed text so it never appears slower than the model output.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(ROOT,rel),'utf8');

class TextNode{
  constructor(data){this.nodeType=3;this.data=data;}
  get length(){return this.data.length;}
  appendData(extra){this.data+=extra;}
}
class Element{
  constructor(){this.childNodes=[];this.parent=null;this.className='';this.writes=0;this._html='';this.classList={add(){},remove(){}};}
  set innerHTML(value){this._html=String(value);this.writes++;this.childNodes=[];}
  get innerHTML(){return this._html;}
  set textContent(value){const node=new TextNode(String(value));this.childNodes=[node];this._html='';}
  get textContent(){return this.childNodes.map(node=>node.nodeType===3?node.data:node.textContent||'').join('');}
  get firstChild(){return this.childNodes[0]||null;}
  get lastChild(){return this.childNodes.at(-1)||null;}
  insertBefore(node,before){if(node.parent)node.remove();const at=before?this.childNodes.indexOf(before):this.childNodes.length;this.childNodes.splice(at<0?this.childNodes.length:at,0,node);node.parent=this;}
  remove(){if(this.parent){this.parent.childNodes.splice(this.parent.childNodes.indexOf(this),1);this.parent=null;}}
}

const source=read('agent/ui/app/chat/markdown.js');
const slice=source.slice(source.indexOf('function escHTML('),source.indexOf('let viewerCode='));
const scope={document:{createElement:()=>new Element()},Node:{TEXT_NODE:3},console};
vm.createContext(scope);vm.runInContext(slice,scope);

const lead='Intro with **bold** text. ';
const long=lead+'palabra de razonamiento '.repeat(220);
assert.ok(long.length>4000,'sample reasoning is above the live plain threshold');

// 1. A long live block appears as plain text and appends without HTML rebuilds.
{
  const view=new Element();
  scope.renderRich(view,lead+'short',{streaming:true});
  const prose=view.childNodes[0],block=prose.childNodes[0];
  assert.match(block.innerHTML,/<strong>bold<\/strong>/,'short blocks keep live Markdown formatting');
  scope.renderRich(view,long,{streaming:true});
  assert.equal(block.className,'stream-plain','long live block switches to plain append mode');
  const writes=block.writes;
  for(let i=1;i<=5;i++){
    scope.renderRich(view,long+' más'+i,{streaming:true});
    assert.equal(block.writes,writes,'no innerHTML rebuild per update in plain live mode');
    assert.equal(block.textContent,long+' más'+i,'the whole live text stays in the DOM');
  }
  scope.renderRich(view,long+' más5',{streaming:false});
  assert.ok(!block.className.includes('stream-plain'),'the finished block leaves plain mode');
  assert.match(block.innerHTML,/<strong>bold<\/strong>/,'the finished block is formatted as Markdown');
  assert.ok(block.writes>writes,'finalizing formats the block once');
}

// 2. When a blank line closes a long plain block, it is formatted and the next block goes live on its own.
{
  const view=new Element();
  const first='First paragraph with **one**\n\n'+long;
  scope.renderRich(view,first,{streaming:true});
  let blocks=view.childNodes[0].childNodes;
  assert.match(blocks[0].innerHTML,/<strong>one<\/strong>/,'closed first paragraph is formatted');
  assert.equal(blocks[1].className,'stream-plain','long second paragraph is plain while live');
  const writes=blocks[1].writes;
  scope.renderRich(view,first+' tail',{streaming:true});
  blocks=view.childNodes[0].childNodes;
  assert.equal(blocks[1].writes,writes,'a long final paragraph after another block also appends without HTML rebuilds');
  assert.ok(blocks[1].textContent.endsWith(' tail'),'the long final paragraph keeps its full text');
  scope.renderRich(view,first+' tail\n',{streaming:true});
  scope.renderRich(view,first+' tail\n\nNext paragraph.',{streaming:true});
  blocks=view.childNodes[0].childNodes;
  assert.equal(blocks[0].innerHTML.match(/<strong>one<\/strong>/)?.[0],'<strong>one</strong>','the first paragraph is untouched');
  assert.equal(blocks.length,3,'a new paragraph creates its own block even when the separator spans two batches');
  assert.ok(!blocks[1].className.includes('stream-plain'),'the closed long paragraph leaves plain mode');
  assert.match(blocks[1].innerHTML,/<strong>bold<\/strong>/,'the closed long paragraph is formatted as Markdown');
  assert.match(blocks[2].innerHTML,/Next paragraph\./,'the next paragraph renders normally');
}

// 3. Live Think blocks (`livePlain: true`) append every active paragraph as plain text (0 innerHTML rebuilds
//    even below 4000 chars), format each paragraph as soon as it closes and format the tail as soon as thinking ends.
{
  const view=new Element();
  scope.renderRich(view,'Paso 1 con **énfasis**',{streaming:true,livePlain:true});
  const prose=view.childNodes[0],firstBlock=prose.childNodes[0];
  assert.equal(firstBlock.className,'stream-plain','Think live paragraph starts in O(1) plain append mode');
  const writes0=firstBlock.writes;
  for(let i=1;i<=10;i++){
    scope.renderRich(view,'Paso 1 con **énfasis**'+' mas'+i,{streaming:true,livePlain:true});
    assert.equal(firstBlock.writes,writes0,'no innerHTML rebuild while Think paragraph grows');
  }
  scope.renderRich(view,'Paso 1 con **énfasis** mas10\n\nPaso 2 con `codigo`',{streaming:true,livePlain:true});
  assert.match(prose.childNodes[0].innerHTML,/<strong>énfasis<\/strong>/,'closed Think paragraph formats immediately to Markdown');
  assert.equal(prose.childNodes[1].className,'stream-plain','new live Think paragraph enters plain append mode');
  scope.renderRich(view,'Paso 1 con **énfasis** mas10\n\nPaso 2 con `codigo`',{streaming:false,livePlain:false});
  assert.match(prose.childNodes[1].innerHTML,/<code>codigo<\/code>/,'final Think paragraph formats as soon as thinking ends');
}

// 4. Think blocks keep native display refresh cadence (never throttled below model output) and smooth text
//    keeps up at 60 Hz, 120 Hz and across slow frames without resetting short blocks after scrolling.
const composer=read('agent/ui/app/chat/composer.js');
assert.match(source,/const STREAM_PLAIN_LIMIT=4000;/,'the live plain threshold is defined');
assert.doesNotMatch(composer,/THINK_PAINT_GAP|paintThink/,'Think updates are not throttled below the normal streaming cadence');
assert.match(composer,/renderRich\(body,shownThink,\{streaming:live,livePlain:live\}\);/,'timeline Think blocks render live plain and finalize when thinking ends');
assert.match(composer,/renderRich\(thinkBody,shownReasoning,\{streaming:activelyThinking,livePlain:activelyThinking\}\);/,'top Think block renders live plain and finalizes when thinking ends');
assert.match(composer,/val:smooth-stream-change/,'Smooth text toggle applies immediately to an active reply across every engine');
{
  const block=composer.slice(composer.indexOf('const REVEAL_LAG'),composer.indexOf('function queuePaint('));
  for (const [label, frameStep, chunkStep] of [['60Hz', 16, 120], ['120Hz', 8.33, 60], ['slow-50ms', 50, 240]]) {
    let clock=0;const context={};vm.createContext(context);
    const api=vm.runInContext(`(function(streamComplete,localStorage,matchMedia,performance,frameMs){${block};return {revealed,revealPending};})`,context)(false,{getItem:()=>null},()=>({matches:false}),{now:()=>clock},frameStep);
    let text='',lag=0;
    for(let frame=0;frame<50;frame++){
      text+='x'.repeat(chunkStep);clock+=frameStep;
      const shown=api.revealed('think',text).length;
      lag=Math.max(lag,text.length-shown);
    }
    assert.ok(lag<=chunkStep,`${label}: smooth streaming keeps up with generation (max lag ${lag} chars)`);
  }
  // Zero artificial lag at both slow (6 tok/s) and fast (500 tok/s) decode speeds on 60Hz and 120Hz displays.
  for (const [label, frameStep, intervalMs, charsPerBatch] of [
    ['6tok/s-60Hz', 16.67, 167, 4],
    ['6tok/s-120Hz', 8.33, 167, 4],
    ['500tok/s-60Hz', 16.67, 16, 33],
    ['500tok/s-120Hz', 8.33, 8.33, 17],
  ]) {
    let clock=0,nextBatch=0,text='';const c={};vm.createContext(c);
    const api=vm.runInContext(`(function(streamComplete,localStorage,matchMedia,performance,frameMs){${block};return {revealed};})`,c)(false,{getItem:()=>null},()=>({matches:false}),{now:()=>clock},frameStep);
    for(let frame=0;frame<30;frame++){
      if(clock>=nextBatch){text+='a'.repeat(charsPerBatch);nextBatch=clock+intervalMs;}
      const shown=api.revealed('tail',text).length;
      assert.equal(shown,text.length,`${label}: zero artificial lag expected on frame ${frame} (${shown}/${text.length})`);
      clock+=frameStep;
    }
  }
  // Scrolling over a short (<400 char) block must not reset its reveal progress back to 0 when scrolling stops.
  let clock=100,scrollingUntil=0;const ctx={};vm.createContext(ctx);
  const api=vm.runInContext(`(function(streamComplete,localStorage,matchMedia,performance){let userScrollingUntil=0;${block};return {revealed,setScroll:v=>{userScrollingUntil=v;}};})`,ctx)(false,{getItem:()=>null},()=>({matches:false}),{now:()=>clock});
  const shortText='Texto corto de razonamiento que no debe reiniciarse al hacer scroll.';
  api.setScroll(500);
  assert.equal(api.revealed('think',shortText),shortText,'shows full text while scrolling');
  clock=600;
  const afterScroll=api.revealed('think',shortText+' +');
  assert.ok(afterScroll.startsWith(shortText)&&afterScroll.length>shortText.length,'keeps full progress after scroll stops instead of re-typing from char 0');
}
const css=read('agent/ui/styles/panels/04-conversation-and-sidebar.css');
assert.match(css,/\.markdown-prose>\.stream-plain\{white-space:pre-wrap;overflow-wrap:anywhere;\}/,'plain live text keeps its line breaks');
console.log('Long live Think blocks append efficiently, format on completion and follow the generation at per-frame cadence.');
