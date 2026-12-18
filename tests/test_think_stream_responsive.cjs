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

// 3. Think blocks keep the normal per-frame cadence (never throttled below the model output) and smooth text
//    keeps the displayed text at the arrival rate instead of falling behind.
const composer=read('agent/ui/app/chat/composer.js');
assert.match(source,/const STREAM_PLAIN_LIMIT=4000;/,'the live plain threshold is defined');
assert.doesNotMatch(composer,/THINK_PAINT_GAP|paintThink/,'Think updates are not throttled below the normal streaming cadence');
assert.match(composer,/if\(view\._think!==shownThink\)\{renderRich\(view\.querySelector\('\.think-body'\),shownThink,\{streaming:!streamComplete\}\);view\._think=shownThink;\}/,'timeline Think blocks render every revealed frame');
assert.match(composer,/if\(shownReasoning!==paintedReasoning\)\{renderRich\(thinkBody,shownReasoning,\{streaming:!streamComplete\}\);paintedReasoning=shownReasoning;\}/,'the top Think block renders every revealed frame');
{
  const block=composer.slice(composer.indexOf('const REVEAL_LAG'),composer.indexOf('function queuePaint('));
  let clock=0;const context={};vm.createContext(context);
  const api=vm.runInContext(`(function(streamComplete,localStorage,matchMedia,performance){${block};return {revealed,revealPending};})`,context)(false,{getItem:()=>null},()=>({matches:false}),{now:()=>clock});
  let text='',lag=0;const step=120;
  for(let frame=0;frame<50;frame++){
    text+='x'.repeat(step);clock+=16;
    const shown=api.revealed('think',text).length;
    lag=Math.max(lag,text.length-shown);
  }
  assert.ok(lag<=step,'smooth streaming keeps up with what the model generates (max lag '+lag+' chars)');
}
const css=read('agent/ui/styles/panels/04-conversation-and-sidebar.css');
assert.match(css,/\.markdown-prose>\.stream-plain\{white-space:pre-wrap;overflow-wrap:anywhere;\}/,'plain live text keeps its line breaks');
console.log('Long live Think blocks append efficiently, format on completion and follow the generation at per-frame cadence.');
