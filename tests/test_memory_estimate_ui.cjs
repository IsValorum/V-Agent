// The memory breakdown must request a fresh estimate for every model/context/KV/engine change. A second
// requestMemoryEstimate() call for the same settings used to clear the pending timer and return early,
// leaving the breakdown stale; these checks fail without the fix.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const source=fs.readFileSync(path.join(ROOT,'agent/ui/app/models/load-settings.js'),'utf8');
const fn=source.slice(source.indexOf('function requestMemoryEstimate('),source.indexOf('/* Engine options:',source.indexOf('function requestMemoryEstimate(')));

const elements={};
const element=(id,extra={})=>elements[id]=Object.assign({textContent:'',replaceChildren(){},dataset:{}},extra);
element('modelMemoryEstimate');element('model',{value:'m1'});element('ctxInput',{value:'8192'});element('kvCache',{value:'fp16'});
for(const id of ['memoryGpu','memoryTotal','memoryBreakdown','memoryShape','memoryHeadline','memoryWarning'])element(id);

let timerId=1,now=0;const timers=new Map(),requests=[],paints=[];
const wire={auto:true};
class FakeAbortController{constructor(){this.signal={aborted:false};}abort(){this.signal.aborted=true;}}
const context={
  document:{getElementById:id=>elements[id]||null},
  window:{VALWindows:{isOpen:()=>true}},
  activeEngine:'strata',engineSnapshot:{llama:{}},uiText:value=>value,showMemoryWarning(){},
  paintMemory:data=>paints.push(data),
  requestJSON:(url,opts)=>{
    const payload=JSON.parse(opts.body);let resolve,reject;
    const promise=new Promise((res,rej)=>{resolve=res;reject=rej;});
    const request={url,payload,signal:opts.signal,resolve,reject};requests.push(request);
    if(wire.auto)resolve({memory:{total:requests.length}});
    return promise;
  },
  AbortController:FakeAbortController,
  setTimeout:(callback,delay)=>{const id=timerId++;timers.set(id,{callback,at:now+delay});return id;},
  clearTimeout:id=>{timers.delete(id);},
};
vm.createContext(context);
vm.runInContext(`
let memoryTimer=0,memoryController=null,memoryKey='',loadCurrent={auto:true},draftCurrent={enabled:false,path:'',type:'auto',max:3,min:0};
const DRAFT_DEFAULTS={enabled:false,path:'',type:'auto',max:3,min:0};
${fn}
this.api={requestMemoryEstimate,state:()=>({memoryTimer,memoryController,memoryKey})};
`,context);
const api=context.api;
const flushMicrotasks=()=>new Promise(resolve=>setImmediate(resolve));
async function runTimers(){
  for(let guard=0;guard<50&&timers.size;guard++){
    const [id,entry]=[...timers.entries()].sort((a,b)=>a[1].at-b[1].at)[0];
    timers.delete(id);now=Math.max(now,entry.at);entry.callback();
    await flushMicrotasks();
  }
}
(async()=>{
  // 1. KV/model sync handlers call requestMemoryEstimate twice for the same settings: the pending estimate
  //    must survive the duplicate call and still paint.
  api.requestMemoryEstimate();
  api.requestMemoryEstimate();
  assert.notEqual(api.state().memoryTimer,0,'the pending estimate stays scheduled after a duplicate request');
  await runTimers();
  assert.equal(requests.length,1,'a duplicate same-settings request does not cancel the pending estimate');
  assert.equal(paints.length,1,'the estimate is painted once');
  assert.equal(requests[0].payload.context,8192);

  // 2. Moving the context slider requests a new estimate with the new token count.
  elements.ctxInput.value='16384';
  api.requestMemoryEstimate();
  await runTimers();
  assert.equal(requests.length,2,'changing context requests a new estimate');
  assert.equal(requests[1].payload.context,16384,'the new context reaches the core');
  assert.equal(paints.length,2);

  // 3. Every local engine can request its estimate (the core answers for its engine).
  let value=20000;
  for(const engine of ['llama','strata','rust','maya']){
    context.activeEngine=engine;elements.ctxInput.value=String(++value);
    api.requestMemoryEstimate();await runTimers();
    assert.equal(requests.at(-1).payload.model,'m1','estimate requested for '+engine);
    assert.equal(requests.at(-1).payload.context,value,'context sent for '+engine);
    assert.equal(paints.at(-1).memory.total,requests.length,'estimate painted for '+engine);
  }

  // 4. A change while an estimate is in flight aborts the old request and paints only the newest result.
  context.activeEngine='llama';elements.ctxInput.value='1111';elements.kvCache.value='fp16';
  wire.auto=false;
  api.requestMemoryEstimate();
  await runTimers(); // starts the first request, still pending
  const first=requests.at(-1),paintCount=paints.length;
  assert.equal(first.signal.aborted,false);
  elements.kvCache.value='q8_0';
  api.requestMemoryEstimate();
  assert.equal(first.signal.aborted,true,'the superseded request is aborted');
  await runTimers();
  const second=requests.at(-1);
  assert.equal(second.payload.kv,'q8_0');
  second.resolve({memory:{total:999}});
  await flushMicrotasks();
  assert.equal(paints.length,paintCount+1,'the newest estimate is painted');
  assert.equal(paints.at(-1).memory.total,999);
  first.resolve({memory:{total:111}});
  await flushMicrotasks();
  assert.equal(paints.length,paintCount+1,'a stale response is ignored');
  assert.equal(paints.at(-1).memory.total,999);

  // 5. Forcing a refresh (opening the model window) fetches again even for the same settings.
  wire.auto=true;
  const beforeForce=requests.length;
  api.requestMemoryEstimate(true);
  await runTimers();
  assert.equal(requests.length,beforeForce+1,'force refreshes the same settings');

  // 6. The API engine has no local memory estimate: any pending request is cancelled and cleared.
  api.requestMemoryEstimate();
  context.activeEngine='api';
  api.requestMemoryEstimate();
  assert.equal(api.state().memoryKey,'','API clears the cached estimate key');
  assert.equal(api.state().memoryTimer,0,'API cancels any pending estimate timer');
  assert.equal(timers.size,0,'nothing is left scheduled for API');
  console.log('Memory breakdown requests survive duplicate sync calls and refresh for every engine.');
})().catch(error=>{console.error(error);process.exit(1);});
