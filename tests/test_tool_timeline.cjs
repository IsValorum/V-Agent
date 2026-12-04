// A reply shows its updates between the groups of tools they introduce (toolSegments in chat.js).
const fs=require('fs'),path=require('path'),assert=require('assert');
const source=fs.readFileSync(path.join(__dirname,'..','agent/ui/app/chat/chat.js'),'utf8');
const start=source.indexOf('function toolSegments(');
const end=source.indexOf('\nfunction renderToolTimeline(',start);
assert.ok(start>=0&&end>start,'toolSegments is in chat.js');
const toolSegments=new Function(source.slice(start,end)+'\nreturn toolSegments;')();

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
console.log(JSON.stringify({tool_timeline:true}));
