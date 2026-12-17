// The maintainer's notices (core-connection.js watchNotices): cards for what applies and was not dismissed,
// in the user's language, and a dismissal that sticks.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'..','agent/ui/app/core/core-connection.js'),'utf8');
const begin=source.indexOf('async function watchNotices('),end=source.indexOf('\n// Pending updates marked',begin);
assert.ok(begin>=0&&end>begin,'watchNotices is in core-connection.js');

function element(tag){
  const node={tag,children:[],hidden:false,textContent:'',className:'',dataset:{},attributes:{},parent:null,
    append(...kids){for(const kid of kids){kid.parent=this;this.children.push(kid);}},
    remove(){if(this.parent)this.parent.children=this.parent.children.filter(kid=>kid!==this);this.parent=null;},
    setAttribute(name,value){this.attributes[name]=value;},
    find(predicate){return this.children.find(predicate);}};
  return node;
}
const store={'valDismissedNotices':JSON.stringify(['already-seen'])};
const posted=[];
const context={
  localStorage:{getItem:key=>store[key]??null,setItem:(key,value)=>{store[key]=value;}},
  document:{createElement:element,body:element('body')},
  window:{VALI18n:{language:'es',observe(){},onChange(callback){context.onLanguage=callback;}}},
  uiText:text=>text,note:message=>{context.noted=message;},noted:'',
  requestJSON:async(url,options)=>{
    if(options){posted.push({url,body:JSON.parse(options.body)});return {opened:true};}
    return {revision:2,notices:[
      {id:'already-seen',severity:'info',title:{es:'Viejo',en:'Old'},body:{es:'No',en:'No'}},
      {id:'qwen4-strata',severity:'warning',title:{es:'Aviso',en:'Notice'},body:{es:'Texto',en:'Text'},url:'https://example.com/a'},
      {id:'english-only',severity:'critical',title:{en:'Only English'},body:{en:'Body'}}]};
  },
  setTimeout:()=>0,          // the watcher parks after its first look
};
vm.createContext(context);
vm.runInContext(source.slice(begin,end),context);

(async()=>{
  context.watchNotices({requestJSON:context.requestJSON,uiText:context.uiText,note:context.note});
  for(let i=0;i<5;i++)await Promise.resolve();
  const stack=context.document.body.children[0];
  assert.equal(stack.id,'noticeStack');
  assert.equal(stack.hidden,false,'notices show');
  assert.deepEqual(stack.children.map(card=>card.dataset.severity),['warning','critical'],'the dismissed one is not shown');
  let [first,second]=stack.children;
  assert.equal(first.find(kid=>kid.tag==='h4').textContent,'Aviso','the text is shown in the chosen language');
  assert.equal(first.find(kid=>kid.className==='update-card-notes').textContent,'Texto');
  assert.equal(second.find(kid=>kid.tag==='h4').textContent,'Only English','a language the notice lacks falls back');
  // the link of a notice is opened by the core, which only opens links of verified notices
  const link=first.find(kid=>kid.className==='update-notes-btn');
  assert.ok(link,'a notice with a link has a button');
  link.onclick();
  for(let i=0;i<5;i++)await Promise.resolve();
  assert.deepEqual(posted,[{url:'/api/harness/notices',body:{action:'open',id:'qwen4-strata'}}]);
  // the language can change while they are shown: they are drawn again in the new one
  context.window.VALI18n.language='en';
  context.onLanguage();
  assert.equal(stack.children.length,2,'notices are redrawn, not only removed');
  [first,second]=stack.children;
  assert.equal(first.find(kid=>kid.tag==='h4').textContent,'Notice','the card uses the new language');
  assert.equal(second.find(kid=>kid.tag==='h4').textContent,'Only English');
  // dismissing keeps it away
  first.find(kid=>kid.className==='update-card-close').onclick();
  assert.deepEqual(stack.children.map(card=>card.dataset.severity),['critical']);
  assert.deepEqual(JSON.parse(store.valDismissedNotices),['already-seen','qwen4-strata']);
  second.find(kid=>kid.className==='update-card-close').onclick();
  assert.equal(stack.hidden,true,'no notices left: the stack is hidden');
  assert.equal(stack.children.length,0,'dismissed notices stay dismissed');
  console.log('Signed notices show in the chosen language, open their link through the core and stay dismissed.');
})().catch(error=>{console.error(error);process.exitCode=1;});
