// The conversation context meter must always show that conversation's own last measure, even with no model
// loaded (ejected), after switching chats, and for both API and local engines.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const source=fs.readFileSync(path.join(ROOT,'agent/ui/app/models/model-controls.js'),'utf8');
const block=source.slice(source.indexOf('function messageContextUsage('),source.indexOf('function updateContextMeter('));
const calls=[];
const selected={value:''};
const context={
  calls,
  updateContextMeter:usage=>calls.push(usage),
  document:{getElementById:id=>id==='model'?selected:null},
};
vm.createContext(context);
vm.runInContext(`
let loadedModel=null,contextCapacity=null,modelContexts={},messages=[],activeGeneration=null;
${block}
this.api={
  sync:syncContextMeter,
  set(state){
    if('loadedModel' in state)loadedModel=state.loadedModel;
    if('contextCapacity' in state)contextCapacity=state.contextCapacity;
    if('modelContexts' in state)modelContexts=state.modelContexts;
    if('messages' in state)messages=state.messages;
    if('activeGeneration' in state)activeGeneration=state.activeGeneration;
    this.selected=state.selected||'';
  },
  get selected(){return selected;},
};
`,context);
// Expose the selected <select> value setter through the shared object.
let selectedModel='';
context.document.getElementById=id=>id==='model'?{get value(){return selectedModel;}}:null;
function measure(state){calls.length=0;selectedModel=state.selected||'';context.api.set(state);context.api.sync();return JSON.parse(JSON.stringify(calls.at(-1)));}

const localMsg={role:'assistant',model:'llama--m1',usage:{prompt_tokens:1200,completion_tokens:300,limit:32768}};
const apiMsg={role:'assistant',model:'api--conn--gpt',usage:{prompt_tokens:50000,completion_tokens:1000,limit:262144}};
const user={role:'user',content:'hola'};

// 1. Local model ejected: the chat keeps showing its last measured context and percentage.
assert.deepEqual(measure({loadedModel:null,contextCapacity:null,modelContexts:{'llama--m1':32768},messages:[user,localMsg],selected:'llama--m1'}),
  {limit:32768,used:1500,prompt_tokens:1200,completion_tokens:300,source:'last'});
// 2. API model released/ejected or another conversation opened: its saved measure and limit remain visible.
assert.deepEqual(measure({loadedModel:null,contextCapacity:null,modelContexts:{},messages:[user,apiMsg],selected:''}),
  {limit:262144,used:51000,prompt_tokens:50000,completion_tokens:1000,source:'last'});
// 3. API model in use shows the same last measure.
assert.deepEqual(measure({loadedModel:'api--conn--gpt',contextCapacity:262144,modelContexts:{'api--conn--gpt':262144},messages:[user,apiMsg],selected:'api--conn--gpt'}),
  {limit:262144,used:51000,prompt_tokens:50000,completion_tokens:1000,source:'last'});
// 4. A different loaded model does not hide the conversation's own record.
assert.deepEqual(measure({loadedModel:'llama--m2',contextCapacity:8192,modelContexts:{'llama--m1':32768,'llama--m2':8192},messages:[user,localMsg],selected:'llama--m2'}),
  {limit:32768,used:1500,prompt_tokens:1200,completion_tokens:300,source:'last'});
// 5. Reloading the same model with another context limit updates the percentage against the current limit.
assert.deepEqual(measure({loadedModel:'llama--m1',contextCapacity:65536,modelContexts:{'llama--m1':65536},messages:[user,localMsg],selected:'llama--m1'}),
  {limit:65536,used:1500,prompt_tokens:1200,completion_tokens:300,source:'last'});
// 6. A live request overrides the saved measure while it runs.
const live={provenance:{model:'llama--m1'},usage:{prompt_tokens:4000,completion_tokens:100,limit:32768}};
assert.deepEqual(measure({loadedModel:'llama--m1',contextCapacity:32768,modelContexts:{'llama--m1':32768},messages:[user,localMsg],activeGeneration:live,selected:'llama--m1'}),
  {limit:32768,used:4100,prompt_tokens:4000,completion_tokens:100,source:'live'});
// 7. Older messages without usage still expose their measured detail counts.
const detailMsg={role:'assistant',model:'llama--m1',performance:{detail:{promptNew:1000,cached:200,generated:50}}};
assert.deepEqual(measure({loadedModel:null,contextCapacity:null,modelContexts:{'llama--m1':32768},messages:[user,detailMsg],selected:'llama--m1'}),
  {limit:32768,used:1250,prompt_tokens:1200,completion_tokens:50,source:'last'});
// 8. A new empty conversation with NO model loaded stays blank (never leaks an unloaded model's context).
assert.deepEqual(measure({loadedModel:null,contextCapacity:null,modelContexts:{'llama--m1':32768},messages:[],selected:'llama--m1'}),
  {limit:null,used:null,prompt_tokens:0,completion_tokens:0,source:null});
// 8b. A new empty conversation WITH a loaded model starts at 0 / loaded model context.
assert.deepEqual(measure({loadedModel:'llama--m1',contextCapacity:32768,modelContexts:{'llama--m1':32768},messages:[],activeGeneration:null,selected:'llama--m1'}),
  {limit:32768,used:0,prompt_tokens:0,completion_tokens:0,source:null});
// 9. Without any model or saved measure it stays unavailable instead of inventing numbers.
assert.deepEqual(measure({loadedModel:null,contextCapacity:null,modelContexts:{},messages:[user],selected:''}),
  {limit:null,used:null,prompt_tokens:0,completion_tokens:0,source:null});

// The composer label shows the whole ratio (number and percentage) and the ring no longer requires a loaded model.
assert.match(source,/if\(ring\)\{ring\.hidden=!limit;/,'context ring stays visible without a loaded model');
assert.doesNotMatch(source,/ring\.hidden=!limit\|\|!loadedModel/,'ring visibility does not depend on a loaded model');
const chrome=fs.readFileSync(path.join(ROOT,'agent/ui/styles/base/03-chrome.css'),'utf8');
assert.match(chrome,/#ctxLabel \{min-inline-size:22ch;white-space:nowrap;\}/,'the context label grows to show number and percentage');
console.log('Context meter keeps each conversation measure with no model loaded, for APIs and local engines.');
