// fs_edit shows its incremental new_text in a card opened automatically while drafting.
const fs=require('fs'),path=require('path'),assert=require('assert');
const root=path.join(__dirname,'..');
const source=fs.readFileSync(path.join(root,'agent/ui/app/chat/chat.js'),'utf8');
const start=source.indexOf('const draftViews=new WeakMap();');
const end=source.indexOf('function toolTitle(',start);
assert.ok(start>=0&&end>start,'draft preview helpers exist');
const {readableEditDraft,draftHint}=new Function(source.slice(start,end)+'\nreturn {readableEditDraft,draftHint};')();
const call={draftText:'{"edits":[{"new_text": "hel'};
assert.strictEqual(readableEditDraft(call),'hel','the partial replacement streams');
call.draftText='{"edits":[{"new_text": "hello world"';
assert.strictEqual(readableEditDraft(call),'hello world');
call.draftText+=', "old_text": "hello there"}, {"new_text": "second"';
assert.strictEqual(readableEditDraft(call),'hello world\n\nsecond','all replacements stream, not only the first');
call.draftText+='"}';
assert.strictEqual(readableEditDraft(call),'hello world\n\nsecond');
const tricky='say "hi" \\ and\nnext';
assert.strictEqual(readableEditDraft({draftText:'{"edits":[{"new_text": '+JSON.stringify(tricky)+'}]}'}),tricky,
  'escaped quotes, backslashes and newlines decode like JSON');
const trailingPath=JSON.stringify({edits:[{new_text:'x'.repeat(4000)}],path:'isla-flotante.html'});
assert.ok(trailingPath.length>3072);
assert.strictEqual(draftHint({draftText:trailingPath}),'isla-flotante.html','the path at the end still names the draft');
assert.doesNotMatch(source,/claimLiveEditDraft|section\._liveEdits/,'draft cards are never opened automatically');
assert.doesNotMatch(source,/if\(call\.status==='drafting'&&toolName\(call\)==='fs_edit'[\s\S]{0,80}group\.open=true/,
  'fs_edit does not auto-open its group');
assert.match(source,/if \(!group\.open \|\| !card\.open\) return;\s*if \(call\.status === 'drafting'\) \{[\s\S]*?const rawDraft = toolName\(call\)==='fs_edit' \? readableEditDraft\(call\)/,
  'the live preview is drawn only after the user opens both details');
console.log(JSON.stringify({live_edit_preview_ui:true}));
