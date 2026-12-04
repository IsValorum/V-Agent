// A reply shows its updates between the groups of tools they introduce (toolSegments in chat.js).
const fs=require('fs'),path=require('path'),assert=require('assert');
const source=fs.readFileSync(path.join(__dirname,'..','agent/ui/app/chat/chat.js'),'utf8');
const start=source.indexOf('function toolSegments(');
const end=source.indexOf('\nfunction renderToolTimeline(',start);
assert.ok(start>=0&&end>start,'toolSegments is in chat.js');
const {toolSegments,thinkingLayout}=new Function(source.slice(start,end)+'\nreturn {toolSegments,thinkingLayout};')();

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
console.log(JSON.stringify({tool_timeline:true}));
