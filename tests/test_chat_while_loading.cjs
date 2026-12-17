// While a model loads (any engine) the composer stays writable and the chat stays usable; only sending waits.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const source=fs.readFileSync(path.join(ROOT,'agent/ui/app/chat/composer.js'),'utf8');

function slice(from,to){
  const begin=source.indexOf(from),end=source.indexOf(to,begin);
  assert.ok(begin>=0&&end>begin,`${from} … ${to} is in composer.js`);
  return source.slice(begin,end);
}
// The controls (updateControls) and the send path (sendMsg), with everything they touch stubbed.
const context={
  busy:false,engineBusy:false,accessChanging:false,draftSaving:false,attachmentReads:0,activeEngine:'llama',
  preparationState:null,loadedModel:'m1',modelStateKnown:true,engineOnline:true,
  modelKV:{},messages:[],attachments:[],profilesReady:true,activeGeneration:null,
  pendingModelContexts:new Map(),modelCatalog:['m1'],modelNames:{},
  S:{agentProfile:'balanced'},pcAccess:{mode:'full_pc',isolation:{available:true}},
  uiText:s=>s,notes:[],sent:0,modeAllowsFunc:()=>true,funcAccessReady:()=>true,
  note:t=>context.notes.push(t),
  persistConv(){},renderAttachments(){},resizeInput(){},setFollow(){},setChatControls(){},
  renderComposerEditor(){},syncComposerLabels(){},syncPreparationView(){},syncEngineCapabilities(){},syncContextMeter(){},
  generateResponse:async()=>{context.sent++;},
  document:{querySelector:()=>null},window:{},
};
const elements={};
context.$=sel=>elements[sel]||(elements[sel]={disabled:false,hidden:false,title:'',textContent:'',value:sel==='#model'?'m1':'',
  dataset:{},classList:{toggle(){}},setAttribute(){},removeAttribute(){}});
vm.createContext(context);
vm.runInContext(slice('function localModelLoaded()','function updatePreparation('),context);
vm.runInContext(slice('async function sendMsg(','async function regenerateResponse('),context);

(async()=>{
  const input=context.$('#input'),send=context.$('#send');

  // Idle: everything as before.
  context.updateControls();
  assert.equal(input.disabled,false,'the composer is writable when nothing is happening');
  assert.equal(send.disabled,false,'sending is possible when nothing is happening');
  assert.equal(send.title,'');

  // A model being loaded by the engine (llama.cpp, Strata, Strata Rust, Maya): write yes, send no.
  context.engineBusy=true;
  context.updateControls();
  assert.equal(input.disabled,false,'typing stays possible while a model loads');
  assert.equal(send.disabled,true,'sending waits for the model');
  assert.equal(send.title,'Espera a que termine la carga del modelo.');
  assert.equal(elements['#model'].disabled,true,'the model selector stays locked while a model loads');

  // A preparation left running by an earlier session (the engine itself is idle).
  context.engineBusy=false;context.preparationState={active:true,model:'m1',stage:'reading',percent:40};
  context.updateControls();
  assert.equal(input.disabled,false,'typing stays possible while a model is being prepared');
  assert.equal(send.disabled,true,'sending waits for the preparation');

  // The provider (API) engine prepares nothing: a local preparation must not lock it.
  context.preparationState={active:true,model:'m1'};context.activeEngine='api';
  context.updateControls();
  assert.equal(send.disabled,false,'an API model is not held back by a local preparation');
  context.activeEngine='llama';

  // Sending while a model loads says why and keeps the text.
  context.preparationState=null;context.engineBusy=true;input.value='hola';
  await context.sendMsg();
  assert.equal(context.messages.length,0,'nothing is sent while a model loads');
  assert.equal(context.sent,0);
  assert.deepEqual(context.notes,['Espera a que termine la operación del motor.']);
  assert.equal(input.value,'hola','the text stays in the composer');

  context.notes.length=0;context.engineBusy=false;context.preparationState={active:true,model:'m1'};
  await context.sendMsg();
  assert.equal(context.messages.length,0,'nothing is sent while a model is being prepared');
  assert.deepEqual(context.notes,['Espera a que termine la carga del modelo.']);
  assert.equal(input.value,'hola');

  // A file still being read keeps the message where it is (it could otherwise be sent without it).
  context.engineBusy=false;context.preparationState=null;context.attachmentReads=1;context.notes.length=0;
  await context.sendMsg();
  assert.equal(context.messages.length,0,'nothing is sent while an attachment is still being read');
  assert.deepEqual(context.notes,['Espera a que termine la operación actual.']);
  context.attachmentReads=0;context.notes.length=0;

  // Ready: the message goes out.
  context.preparationState=null;context.notes.length=0;
  await context.sendMsg();
  assert.equal(context.messages.length,1);
  assert.equal(context.messages[0].content,'hola');
  assert.equal(context.sent,1);
  assert.equal(context.notes.length,0);

  console.log('Typing and moving in the chat work while a model loads; sending waits for it.');
})().catch(error=>{console.error(error);process.exitCode=1;});
