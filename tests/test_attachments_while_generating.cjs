// Attachments while the model generates: the composer stays usable and the queued next message
// carries the attached files (text optional). The files must never be dropped.
const fs=require('fs'),vm=require('vm'),assert=require('assert'),path=require('path');
const root=path.join(__dirname,'..'),read=file=>fs.readFileSync(path.join(root,file),'utf8');
const composer=read('agent/ui/app/chat/composer.js');

const controls=composer.slice(composer.indexOf('function updateControls()'),composer.indexOf('function updatePreparation('));
const attachLine=controls.split('\n').find(line=>line.includes("for(const id of ['attach','file'])"))||'';
assert(attachLine.includes("for(const id of ['attach','file'])$('#'+id).disabled=blocked||accessChanging;"),'the attach button and file input are not disabled by an active reply');
assert(!attachLine.includes('busy'),'busy (a streaming reply) must not lock attaching');
assert(composer.includes("const draft=!!($('#input').value.trim()||(typeof attachments!=='undefined'&&attachments.length));"),'a draft with only files counts');

const queue=composer.slice(composer.indexOf('let queuedFollowUp=null;'),composer.indexOf('function stopGeneration('));
assert(queue.includes('function queueFollowUp(redirect=false){'),'queueFollowUp exists');
assert(queue.includes("if(attachmentReads){note(uiText('Espera a que termine la operación actual.'));return false;}"),'queueing waits for a file still being read');
assert(queue.includes('const files=(typeof attachments!==\'undefined\'&&attachments.length)?attachments.slice():[];'),'the queued draft captures the attached files');
assert(queue.includes('queuedFollowUp={text:mergedText,attachments:[...priorFiles,...files]'),'the queued message keeps its files alongside the text');
assert(queue.includes('if(queued.attachments?.length)attachments=[...(queued.attachments||[]),...(attachments||[])];'),'flushing restores the queued files into the composer before sending');
assert(queue.includes("attachments=[];renderAttachments();"),'queueing clears the composer attachments');

// Run queueFollowUp in a VM: a files-only draft during a reply becomes a queued message with the file.
const context={attachments:[{name:'nota.txt',content:'hola'}],attachmentReads:0,busy:true,uiText:s=>s,renderAttachments(){},resizeInput(){},
  stopGeneration(){},$:(id)=>id==='#input'?{value:'',focus(){}}:null};
vm.createContext(context);
vm.runInContext(composer.slice(composer.indexOf("let queuedFollowUp=null;"),composer.indexOf('function flushQueuedFollowUp(')),context);
const queued=vm.runInContext("queueFollowUp(false); queuedFollowUp",context);
assert.ok(queued,'a files-only draft queues during a reply');
assert.equal(queued.attachments.length,1,'the queued message carries the file');
assert.equal(queued.attachments[0].name,'nota.txt');
assert.equal(queued.text,'','no invented text is added');
assert.equal(context.attachments.length,0,'the composer attachments move to the queue');

console.log('Attachments during generation: enabled while busy, queued with their files.');
