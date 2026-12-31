/* ---------- chat ---------- */

const chatView = $("#chat");
let followStream = true, programScrollTop = null, programScrollAt = 0, selectingChat = false;
let scrollIntent=0,scrollIntentUntil=0,touchScrollY=null,userScrollingUntil=0,programFollowUntil=0,followBtnShown=null,turnNavTimer=0,onFollowResumed=null;
function markUserScrolling(ms=420){userScrollingUntil=Math.max(userScrollingUntil,performance.now()+ms);}
function userScrollIntent(direction){scrollIntent=direction;scrollIntentUntil=performance.now()+700;markUserScrolling(420);if(direction<0)setFollow(false);}
chatView.dataset.follow = "true";
function chatHasSelection(root=chatView) {
  const selection = window.getSelection();
  return Boolean(selection && !selection.isCollapsed &&
    (root.contains(selection.anchorNode) || root.contains(selection.focusNode)));
}
function nearBottom(chat) { return chat.scrollHeight - chat.scrollTop - chat.clientHeight < 40; }
function syncFollowButton(knownDist=null) {
  const btn = $("#followBtn");
  if (!btn) return;
  const maxScroll = Math.max(0, chatView.scrollHeight - chatView.clientHeight);
  const dist = knownDist === null ? (chatView.scrollHeight - chatView.scrollTop - chatView.clientHeight) : knownDist;
  const hasOverflow = maxScroll > 60;
  const show = messages.length > 0 && hasOverflow && performance.now() >= programFollowUntil && (busy ? (!followStream && dist >= 48) : dist > 160);
  if (followBtnShown !== show) { followBtnShown = show; btn.classList.toggle("show", show); }
}
function setFollow(value, knownDist=null) {
  const next = Boolean(value);
  if (followStream === next) return;
  followStream = next;
  chatView.dataset.follow = String(next);
  syncFollowButton(knownDist);
  if (next && typeof onFollowResumed === 'function') onFollowResumed();
}
let followGlideRaf = 0;
function scrollDown(force=false) {
  if (!force) {
    if (followStream && chatHasSelection()) setFollow(false);
    if (selectingChat || !followStream || performance.now() < userScrollingUntil) {
      if (followGlideRaf) { cancelAnimationFrame(followGlideRaf); followGlideRaf = 0; }
      return;
    }
    if (typeof window !== 'undefined' && window.VALSmoothScroll?.isScrolling?.(chatView)) {
      if (followGlideRaf) { cancelAnimationFrame(followGlideRaf); followGlideRaf = 0; }
      return;
    }
  } else {
    if (followGlideRaf) { cancelAnimationFrame(followGlideRaf); followGlideRaf = 0; }
    if (typeof window !== 'undefined') window.VALSmoothScroll?.cancel?.(chatView);
  }
  const target = chatView.scrollHeight - chatView.clientHeight;
  const gap = target - chatView.scrollTop;
  if (target <= 0 || Math.abs(gap) < 1) return;
  const now = performance.now();
  let nextTop = target;
  if (!force && gap > 1.5 && gap < 320 && typeof window !== 'undefined' && window.VALDisplay) {
    const dtSec = Math.min(0.05, Math.max(0.002, (programScrollAt ? (now - programScrollAt) : window.VALDisplay.frameMs()) / 1000));
    const step = gap * (1 - Math.exp(-22 * dtSec));
    nextTop = gap - step < 1 ? target : chatView.scrollTop + Math.max(1, step);
  }
  chatView.scrollTop = nextTop;
  programScrollTop = nextTop;
  programScrollAt = now;
  if (!force && nextTop < target && !followGlideRaf && typeof requestAnimationFrame === 'function') {
    followGlideRaf = requestAnimationFrame(() => { followGlideRaf = 0; scrollDown(false); });
  }
}
function scheduleTurnNav() {
  clearTimeout(turnNavTimer);
  turnNavTimer = setTimeout(() => {
    turnNavTimer = 0;
    if (performance.now() < userScrollingUntil) { scheduleTurnNav(); return; }
    syncTurnNav();
  }, busy ? 280 : 80);
}
let scrollUiFrame = 0;
function scheduleScrollUi() {
  if (scrollUiFrame) return;
  scrollUiFrame = requestAnimationFrame(() => {
    scrollUiFrame = 0;
    const dist = chatView.scrollHeight - chatView.scrollTop - chatView.clientHeight;
    if (!(chatHasSelection() || selectingChat)) {
      if (performance.now() < programFollowUntil) {
        if (dist < 40) programFollowUntil = 0;
        syncFollowButton(0);
        return;
      }
      if (scrollIntent > 0 && performance.now() < scrollIntentUntil && dist < 40) setFollow(true, dist);
      else if (dist > 120) setFollow(false, dist);
    } else {
      setFollow(false, dist);
    }
    syncFollowButton(dist);
  });
}
// Scrolls inside a Think block or code block stay in that block; they must not flip follow mode or
// steal the wheel while the model keeps writing.
function nestedScrollTarget(target,delta){
  for(let el=target?.closest?.('pre,.think-body');el;el=el.parentElement?.closest?.('pre,.think-body')){
    if(el.scrollHeight<=el.clientHeight+1)continue;
    const down=delta>0;
    if(down?el.scrollHeight-el.scrollTop-el.clientHeight>1:el.scrollTop>0)return el;
    if(el.classList?.contains?.('think-body'))return el;
    if(!el.classList&&typeof getComputedStyle==='function'&&getComputedStyle(el).overscrollBehaviorY==='contain')return el;
  }
  return null;
}
chatView.addEventListener("scroll", () => {
  const now = performance.now();
  const smoothGliding = typeof window !== 'undefined' && Boolean(window.VALSmoothScroll?.isScrolling?.(chatView));
  const userUp = scrollIntent < 0 && now < scrollIntentUntil;
  const snapped = !smoothGliding && programScrollTop !== null && (
    Math.abs(chatView.scrollTop - programScrollTop) < 6 ||
    (now - programScrollAt < 120 && !userUp && !selectingChat && chatView.scrollHeight - chatView.scrollTop - chatView.clientHeight < 48)
  );
  programScrollTop = null;
  if (snapped) return;
  markUserScrolling(smoothGliding ? 220 : 420);
  if (selectingChat) setFollow(false);
  scheduleScrollUi();
  scheduleTurnNav();
}, {passive:true});
chatView.addEventListener("wheel", event => {
  if(event.deltaY&&nestedScrollTarget(event.target,event.deltaY))return;
  if(event.deltaY)userScrollIntent(Math.sign(event.deltaY));
  if (followStream && chatHasSelection()) setFollow(false);
  else if (!followStream && event.deltaY>0) scheduleScrollUi();
}, {passive:true});
chatView.addEventListener('touchstart',event=>{touchScrollY=event.touches[0]?.clientY??null;},{passive:true});
chatView.addEventListener('touchmove',event=>{const y=event.touches[0]?.clientY;if(touchScrollY!==null&&y!==undefined&&Math.abs(y-touchScrollY)>1){const delta=touchScrollY-y;if(!nestedScrollTarget(event.target,delta))userScrollIntent(Math.sign(delta));}touchScrollY=y??null;},{passive:true});
chatView.addEventListener('touchend',()=>{touchScrollY=null;},{passive:true});
chatView.addEventListener("keydown", event => { if(event.target?.closest?.('pre,.think-body'))return; if (["PageUp","Home","ArrowUp"].includes(event.key)) userScrollIntent(-1);else if(['PageDown','End','ArrowDown'].includes(event.key))userScrollIntent(1); });
chatView.addEventListener("pointerdown", event => {
  if (event.pointerType === "mouse" && event.button === 0 && !event.target.closest("button,a,input,textarea,summary")) {
    scrollIntent=0;scrollIntentUntil=0;
    selectingChat = true;
  }
});
window.addEventListener("pointerup", () => {
  const wasSelecting = selectingChat;
  selectingChat = false;
  if(!wasSelecting)return;
  const dist = chatView.scrollHeight - chatView.scrollTop - chatView.clientHeight;
  // Dragging the scrollbar to the bottom resumes following without needing a wheel event.
  if(!followStream && !chatHasSelection() && dist < 40) setFollow(true, dist);
  syncFollowButton(dist);
});
window.addEventListener("pointercancel", () => { selectingChat = false; });
window.addEventListener("blur", () => { selectingChat = false; });
document.addEventListener("selectionchange", () => { if (chatHasSelection()) setFollow(false); });
$("#followBtn").onclick = () => {
  programFollowUntil = performance.now() + 900;
  setFollow(true, 0);
  syncFollowButton(0);
  const target = Math.max(0, chatView.scrollHeight - chatView.clientHeight);
  if (typeof window !== 'undefined' && window.VALSmoothScroll?.scrollTo && target - chatView.scrollTop > 40) {
    window.VALSmoothScroll.scrollTo(chatView, target);
  } else {
    scrollDown(true);
  }
};
/* el boton se sienta encima del compositor, que cambia de alto mientras escribes */
(function placeFollow() { const box = $("#composerBox"), b = $("#followBtn"); if (!box || !b) return;
  const move = () => { if (document.body.classList.contains('browser-animating') || document.body.classList.contains('sidebar-resizing')) return; b.style.bottom = (box.offsetHeight + 14) + "px"; };
  move(); if (window.ResizeObserver) new ResizeObserver(move).observe(box); else addEventListener("resize", move); addEventListener('val:browser-dock-settled', move); addEventListener('val:sidebar-resize-settled', move); })();
function renderWelcome() {
  // No greeting or logo in the chat (owner's choice); the composer placeholder carries the hint.
  $("#chat").replaceChildren();syncWelcomeHint();syncFollowButton(0);
}
function syncWelcomeHint(){
  const input=$('#input');if(!input)return;
  const state=$('#modelBtn')?.dataset.state;
  input.placeholder=uiText(busy?'Enter: en cola · Ctrl+Enter: redirigir la respuesta':state==='off'||state==='empty'?'Carga un modelo para empezar…':state==='preparing'?'El modelo se está preparando…':'Mensaje…');
}


function userMessageRawText(message) {const c=message?.content;return Array.isArray(c)?c.map(p=>(p&&typeof p==='object'?p.text||'':String(p||''))).join('\n'):String(c||'');}
function displayUserText(message) {return userMessageRawText(message).split('\n\n[Adjuntos]\n')[0];}
function attachmentSummary(message) {
  const files=userMessageRawText(message).split('\n\n[Adjuntos]\n')[1];
  return [...(files?[...files.matchAll(/^--- (.+) ---$/gm)].map(match=>match[1]):[]),...(message.images||[]).map(image=>image.name)].join(', ');
}
function responseVersion(message) {
  const version={content:message.content||'',reasoning_content:message.reasoning_content||''};
  for(const key of ['tool_trace','model_turn','model_final','status','error','usage','performance','model','model_name','generated_at'])if(message[key])version[key]=message[key];
  return version;
}
function selectResponseVersion(index,offset) {
  if(busy||engineBusy)return;
  const message=messages[index],variants=message.variants||[];
  const selected=Math.max(0,Math.min(variants.length-1,(message.variantIndex??variants.length-1)+offset));
  const response={role:'assistant',...variants[selected],variants,variantIndex:selected};
  if(index<messages.length-1){
    messages=JSON.parse(JSON.stringify(messages.slice(0,index)));messages.push(response);currentId=null;persistConv();
    const branch=convs.find(c=>c.id===currentId);if(branch){branch.title+=' · '+uiText('variante');saveConvsLS();renderConvs();}
  }else {messages[index]=response;persistConv();}
  renderChat();
}
function messageActions(row,message,index) {
  const actions=document.createElement('div');actions.className='message-actions';
  const button=(text,title,action)=>{const element=document.createElement('button');element.type='button';element.textContent=text;element.title=title;element.onclick=action;actions.append(element);return element;};
  const copyBtn=button(uiText('Copiar'),uiText('Copiar el texto del mensaje'),()=>navigator.clipboard.writeText(String(message.content||'')).then(()=>{clearTimeout(copyBtn._t);copyBtn.textContent=uiText('Copiado ✓');copyBtn._t=setTimeout(()=>{copyBtn.textContent=uiText('Copiar');},1400);note('Copiado.');}).catch(()=>note('No se pudo copiar. Selecciona el texto y pulsa Ctrl+C.')));copyBtn.disabled=!message.content;
  if(message.role==='user')button(uiText('Editar'),uiText('Editar y reenviar en una copia del chat'),()=>openMessageEditor(index)).disabled=busy||engineBusy;
  if(message.role==='assistant') {
    if(message.variants?.length>1) {
      const selected=message.variantIndex??message.variants.length-1;
      const previous=button('‹',uiText('Respuesta anterior'),()=>selectResponseVersion(index,-1));previous.setAttribute('aria-label',uiText('Respuesta anterior'));previous.disabled=busy||engineBusy||selected===0;
      const count=document.createElement('span');count.className='version-count';count.textContent=`${selected+1} / ${message.variants.length}`;count.setAttribute('aria-label',uiText('Respuesta')+' '+(selected+1)+' / '+message.variants.length);actions.append(count);
      const next=button('›',uiText('Respuesta siguiente'),()=>selectResponseVersion(index,1));next.setAttribute('aria-label',uiText('Respuesta siguiente'));next.disabled=busy||engineBusy||selected===message.variants.length-1;
    }
    if(index===messages.length-1&&messages.slice(0,index).some(m=>m.role==='user'))button(uiText('Regenerar'),uiText('Generar otra respuesta y conservar esta versión'),()=>regenerateResponse(index)).disabled=busy||engineBusy;
  }
  row.append(actions);
}
function toolName(call) {return String(call.name||'').split('__').at(-1);}
// While a file is being written/edited the model streams JSON or XML parameters. Extract the live target
// (path/query/url/command) for headers and decode the main body incrementally as readable text.
const draftViews=new WeakMap();
function draftHint(call) {
  const raw=call&&typeof call.draftText==='string'?call.draftText:'';
  if(!raw)return '';
  const head=raw.length>3072?raw.slice(0,1024)+'\n'+raw.slice(-2048):raw;
  const jsonMatch=/"(?:path|file|filename|destination|destino|url|query|command|cmd)"\s*:\s*"((?:[^"\\]|\\.)+)"/.exec(head);
  if(jsonMatch){try{return JSON.parse('"'+jsonMatch[1]+'"');}catch{return jsonMatch[1];}}
  const xmlMatch=/<parameter=(?:path|file|filename|destination|destino|url|query|command|cmd)>\s*([^\n<]{1,240})/.exec(head);
  if(xmlMatch)return xmlMatch[1].trim();
  return '';
}
function readableDraft(call) {
  const raw=call.draftText||'';
  let state=draftViews.get(call);
  // Not stored on the call: tool traces are saved with the conversation.
  if(!state||state.raw.length>raw.length||!raw.startsWith(state.raw.slice(0,64))){state={start:-1,pos:0,out:'',raw:'',mode:'json'};draftViews.set(call,state);}
  state.raw=raw;
  if(state.start<0){
    const match=/"(?:content|text|new_text|replacement|code|body)"\s*:\s*"/.exec(raw);
    if(match){state.start=state.pos=match.index+match[0].length;state.mode='json';}
    else{
      const xml=/<parameter=(?:content|text|new_text|replacement|code|body)>\r?\n?/.exec(raw);
      if(!xml)return raw;
      state.start=state.pos=xml.index+xml[0].length;state.mode='xml';
    }
  }
  if(state.mode==='xml'){
    const tail=raw.slice(state.start);
    const end=tail.indexOf('</parameter>');
    return end>=0?tail.slice(0,end):tail;
  }
  if(state.done)return state.out;
  const escapes={n:'\n',t:'\t',r:'\r','"':'"','\\':'\\','/':'/',b:'\b',f:'\f'};let i=state.pos,out='';
  while(i<raw.length){
    const ch=raw[i];
    if(ch==='"'){state.done=true;break;}
    if(ch!=='\\'){out+=ch;i++;continue;}
    const next=raw[i+1];if(next===undefined)break;
    if(next==='u'){const hex=raw.slice(i+2,i+6);if(hex.length<4)break;out+=String.fromCharCode(parseInt(hex,16)||0xfffd);i+=6;continue;}
    out+=escapes[next]??next;i+=2;
  }
  state.out+=out;state.pos=i;return state.out;
}
function readableEditDraft(call) {
  const raw=call&&call.draftText||'', key=/"new_text"\s*:\s*"/g;
  const result=[]; let match;
  while((match=key.exec(raw))){
    const escapes={n:'\n',t:'\t',r:'\r','"':'"','\\':'\\','/':'/','b':'\b','f':'\f'};
    let i=key.lastIndex, out='', closed=false;
    while(i<raw.length){
      const ch=raw[i];
      if(ch==='"'){closed=true;i+=1;break;}
      if(ch!=='\\'){out+=ch;i+=1;continue;}
      const next=raw[i+1];if(next===undefined)break;
      if(next==='u'){const hex=raw.slice(i+2,i+6);if(hex.length<4)break;out+=String.fromCharCode(parseInt(hex,16)||0xfffd);i+=6;continue;}
      out+=escapes[next]??next;i+=2;
    }
    result.push(out);
    if(!closed)break;
    key.lastIndex=i;
  }
  return result.length?result.join('\n\n'):readableDraft(call);
}
function toolTitle(call) {
  const full=({memory__save:'Guardar en memoria',memory__sessions:'Buscar en chats',memory__search_sessions:'Buscar en chats',memory__read_session:'Leer conversación',skills__skill:'Habilidades',skills__list:'Listar habilidades',skills__view:'Ver habilidad',skills__save:'Guardar habilidad'})[String(call&&call.name||'')];
  if(full)return uiText(full);
  const name=toolName(call);
  return uiText(({web_search:'Web Search',web_visit:'Web Visit',http_request:'Petición HTTP',download:'Descargar archivo',fs_list:'Listar archivos',fs_read:'Leer archivo',doc_read:'Leer documento',fs_write:'Guardar archivo',fs_edit:'Editar archivo',fs_copy:'Copiar texto',fs_manage:'Gestionar archivos',fs_search:'Buscar en archivos',draft_resume:'Continuar borrador',file_history:'Versiones del archivo',code_check:'Comprobar código',project_map:'Mapa del proyecto',web_render:'Renderizar HTML',invalid_call:'Llamada inválida',ask_user:'Pregunta al usuario',retry:'Reintento automático',context:'Contexto acotado',draft:'Herramienta',shell_run:'Comandos',terminal:'Terminal',job:'Trabajos',job_wait:'Esperar trabajo',job_status:'Estado del trabajo',job_list:'Lista de trabajos',job_stop:'Detener trabajo',admin:'Administrador',skill:'Habilidades',window:'Ventana',window_list:'Ventana',window_focus:'Ventana',mouse:'Ratón',mouse_click:'Ratón',mouse_move:'Ratón',mouse_scroll:'Ratón',keyboard:'Teclado',keyboard_type:'Teclado',keyboard_key:'Teclado',screen_capture:'Captura de pantalla',ocr_image:'Leer texto de imagen',release:'Finalizar Computer Use',browser:'Navegador',console:'Consola',sys_info:'Información del equipo',plan:'Plan de tareas',subagent:'Subagente',goal:'Objetivo de la tarea',schedule:'Tareas programadas'})[name]||name||'Herramienta');
}
// What the agent did on its own (retry, trimmed context) or asked, in the interface language.
function toolNotice(call) {
  const n=call&&call.notice;if(!n||typeof n!=='object')return '';
  const attempt=n.attempt?' '+uiText('Intento')+' '+n.attempt+(n.max?'/'+n.max:'')+'.':'';
  const wait=n.wait?' '+uiText('Espera')+': '+n.wait+' s.':'';
  if(n.kind==='transient'||n.kind==='timeout')return uiText('Error transitorio del motor o del proveedor; se repite automáticamente.')+attempt+wait;
  if(n.kind==='empty')return uiText('El modelo devolvió una respuesta vacía; se repite la misma petición.')+attempt;
  if(n.kind==='unreachable')return uiText('Sin conexión con el proveedor; se sigue intentando hasta 1 hora.')+attempt+wait;
  if(n.kind==='overflow')return uiText('El modelo rechazó la petición por superar su contexto; se acortó el historial y se repite.')+attempt;
  if(n.kind==='context')return uiText('Se apartaron resultados antiguos del contexto para seguir trabajando.')+' '+formatTokens(n.before||0)+' → '+formatTokens(n.after||0)+' '+uiText('caracteres')+(n.archived?' · '+n.archived+' '+uiText('bloques guardados en la carpeta context/ del chat'):'')+'.';
  if(n.kind==='question'){
    if(n.outcome==='answered')return uiText('Tu respuesta')+': '+String(n.answer||'');
    if(n.outcome==='skipped')return uiText('Dejaste que el agente decidiera.');
    if(n.outcome==='timeout')return uiText('Sin respuesta en 15 minutos; el agente siguió con su criterio.');
  }
  return '';
}
// Human-readable compact rendering for tool cards (Web Search list with local privacy-safe domain monograms,
// Markdown pages, command output, file lists, key-value tables) with a Raw/Formatted toggle.
const TOOL_PARAM_LABELS={query:'Consulta',q:'Consulta',url:'URL',href:'URL',link:'Enlace',path:'Ruta',file:'Archivo',filename:'Archivo',destination:'Destino',destino:'Destino',source:'Origen',src:'Origen',dir:'Carpeta',directory:'Carpeta',folder:'Carpeta',cwd:'Carpeta',command:'Comando',cmd:'Comando',pattern:'Patrón',regex:'Patrón',method:'Método',max_results:'Resultados',limit:'Límite',timeout:'Tiempo límite',encoding:'Codificación',mode:'Modo',recursive:'Recursivo',content:'Contenido',text:'Texto',body:'Cuerpo',headers:'Cabeceras',action:'Acción',target:'Ámbito',old_text:'Texto anterior',max_chars:'Máx. caracteres',name:'Nombre',description:'Descripción'};
function safeHttpUrl(value){const s=String(value||'').trim();return /^https?:\/\/[^\s<>"]+$/i.test(s)?s:'';}
function toolHost(url){try{return new URL(url).hostname.replace(/^www\./,'');}catch{return '';}}
function toolBytesLabel(n){const v=Number(n);if(!Number.isFinite(v)||v<0)return '';if(v<1024)return v+' B';if(v<1048576)return uiDecimal(v/1024,1)+' KB';if(v<1073741824)return uiDecimal(v/1048576,1)+' MB';return uiDecimal(v/1073741824,2)+' GB';}
function domainMonogram(host){
  const label=(host||'?').replace(/^www\./,'');
  const ch=(label.match(/[a-z0-9]/i)?.[0]||'?').toUpperCase();
  let hash=0;for(let i=0;i<label.length;i++)hash=(hash*31+label.charCodeAt(i))>>>0;
  const hue=hash%360;
  const badge=document.createElement('span');badge.className='tool-monogram';badge.textContent=ch;
  badge.style.setProperty('--mono-hue',String(hue));badge.setAttribute('aria-hidden','true');
  return badge;
}
function siteIcon(url,fallbackLabel=''){
  const host=toolHost(url);
  const badge=domainMonogram(host||fallbackLabel);
  if(!url)return badge;
  let origin='';
  try{const u=new URL(url);if(u.protocol==='https:'||u.protocol==='http:')origin=u.origin;}catch{}
  if(!origin)return badge;
  const img=document.createElement('img');
  img.className='tool-favicon';img.alt='';img.loading='lazy';img.decoding='async';img.referrerPolicy='no-referrer';
  img.onload=()=>{if(img.naturalWidth>0&&img.naturalHeight>0)badge.classList.add('has-favicon');else img.remove();};
  img.onerror=()=>img.remove();
  img.src=origin+'/favicon.ico';
  badge.append(img);
  return badge;
}
function toolFileSvg(isDir){
  return isDir
    ?'<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M1.8 4.2A1.2 1.2 0 0 1 3 3h2.8l1.2 1.3h6A1.2 1.2 0 0 1 14.2 5.5v6.3A1.2 1.2 0 0 1 13 13H3a1.2 1.2 0 0 1-1.2-1.2V4.2Z"/></svg>'
    :'<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 2.2h5.2L12.5 5.5v8.3H4V2.2Zm5 0v3.5h3.5"/></svg>';
}
function tryParseToolJson(raw){
  const s=String(raw||'').trim();
  if(!s||!'{["'.includes(s[0]))return {ok:false,value:null};
  try{return {ok:true,value:JSON.parse(s)};}catch{return {ok:false,value:null};}
}
function unescapeInlineNewlines(text){
  const s=String(text||'');
  if(!s.includes('\n')&&/\\n/.test(s))return s.replace(/\\r\\n|\\n/g,'\n').replace(/\\t/g,'\t').replace(/\\"/g,'"');
  return s;
}
function looksLikeMarkdown(text){
  const s=String(text||'');
  return /(?:^|\n)#{1,6}\s+\S/.test(s)||/(?:^|\n)\s*\|?.+\|\s*\n\s*\|?\s*:?-{3,}:?\s*\|/.test(s)||/\[[^\]]+\]\(https?:\/\/[^\s)]+\)/.test(s)||/(?:^|\n)\s*[-*]\s+\S/.test(s);
}
function primaryArgKey(args){
  if(!args||typeof args!=='object')return '';
  for(const k of ['url','query','path','command'])if(args[k])return k;
  return '';
}
function renderToolKeyValue(obj){
  const entries=Object.entries(obj||{});
  if(!entries.length)return null;
  const list=document.createElement('dl');list.className='tool-kv';
  for(const [key,val] of entries){
    const dt=document.createElement('dt');dt.textContent=uiText(TOOL_PARAM_LABELS[key.toLowerCase()]||key.replace(/_/g,' '));
    const dd=document.createElement('dd');
    if(typeof val==='string'){
      const url=safeHttpUrl(val);
      if(url){
        const a=document.createElement('a');a.href=url;a.target='_blank';a.rel='noopener noreferrer';a.textContent=url;dd.append(a);
      }else if(val.length>200||val.includes('\n')){
        const pre=document.createElement('pre');pre.tabIndex=0;pre.textContent=val;dd.append(pre);
      }else if(['command','cmd','path','file','filename','cwd','dir','directory','folder','pattern','regex'].includes(key.toLowerCase())){
        const code=document.createElement('code');code.textContent=val;dd.append(code);
      }else{
        dd.textContent=val;
      }
    }else if(typeof val==='boolean'){
      dd.textContent=uiText(val?'Sí':'No');
    }else if(typeof val==='number'){
      dd.textContent=uiNumber(val);
    }else if(val===null||val===undefined){
      dd.textContent='—';
    }else{
      const pre=document.createElement('pre');pre.tabIndex=0;pre.textContent=JSON.stringify(val,null,2);dd.append(pre);
    }
    list.append(dt,dd);
  }
  return list;
}
function renderSearchList(items){
  const valid=items.filter(item=>item&&typeof item==='object');
  if(!valid.length)return null;
  const wrap=document.createElement('div');wrap.className='tool-panel';
  const head=document.createElement('div');head.className='tool-panel-head';
  const left=document.createElement('div');left.className='tool-panel-lead';
  const stack=document.createElement('span');stack.className='tool-monogram-stack';
  const seenHosts=new Set();
  for(const item of valid){
    const u=safeHttpUrl(item.link||item.url||item.href),host=toolHost(u);
    if(host&&!seenHosts.has(host)){seenHosts.add(host);stack.append(siteIcon(u,host));if(seenHosts.size>=3)break;}
  }
  if(stack.children.length)left.append(stack);
  const count=document.createElement('span');count.className='tool-panel-count';
  count.textContent=uiNumber(valid.length)+' '+uiText(valid.length===1?'resultado':'resultados');
  left.append(count);
  head.append(left);
  const list=document.createElement('div');list.className='tool-search-list';
  for(const item of valid){
    const url=safeHttpUrl(item.link||item.url||item.href);
    const host=toolHost(url);
    const titleText=String(item.title||item.name||url||'').trim();
    const snippet=unescapeInlineNewlines(item.snippet||item.description||item.body||item.summary||'').trim();
    const row=document.createElement(url?'a':'div');row.className='tool-search-row';
    if(url){row.href=url;row.target='_blank';row.rel='noopener noreferrer';}
    row.append(siteIcon(url,host||titleText));
    const text=document.createElement('div');text.className='tool-search-text';
    const title=document.createElement('div');title.className='tool-search-title';title.textContent=titleText||url;text.append(title);
    if(host){const h=document.createElement('div');h.className='tool-search-host';h.textContent=host;text.append(h);}
    if(snippet)row.title=snippet;
    row.append(text);
    list.append(row);
  }
  wrap.append(head,list);
  return {node:wrap,head};
}
function renderFileEntries(items){
  const wrap=document.createElement('div');wrap.className='tool-panel';
  const head=document.createElement('div');head.className='tool-panel-head';
  const left=document.createElement('div');left.className='tool-panel-lead';
  const count=document.createElement('span');count.className='tool-panel-count';
  count.textContent=uiNumber(items.length)+' '+uiText(items.length===1?'elemento':'elementos');
  left.append(count);head.append(left);
  const list=document.createElement('ul');list.className='tool-file-list';
  for(const item of items.slice(0,200)){
    const li=document.createElement('li');
    if(typeof item==='string'){
      const icon=document.createElement('span');icon.className='tool-file-ico';icon.innerHTML=toolFileSvg(false);
      const code=document.createElement('code');code.textContent=item;li.append(icon,code);
    }else if(item&&typeof item==='object'){
      const isDir=item.type==='dir'||item.type==='directory'||item.is_dir===true;
      const icon=document.createElement('span');icon.className='tool-file-ico';icon.dataset.dir=String(isDir);icon.innerHTML=toolFileSvg(isDir);
      const name=document.createElement('code');name.textContent=String(item.name||item.path||'');
      li.append(icon,name);
      const sz=item.size??item.bytes;
      if(typeof sz==='number'&&!isDir){const size=document.createElement('span');size.className='tool-file-size';size.textContent=toolBytesLabel(sz);li.append(size);}
    }
    list.append(li);
  }
  if(items.length>200){const more=document.createElement('li');more.className='tool-file-more';more.textContent='… +'+uiNumber(items.length-200);list.append(more);}
  wrap.append(head,list);
  return {node:wrap,head};
}
function renderRichToolBox(text,title='',url='',totalChars=0){
  const wrap=document.createElement('div');wrap.className='tool-panel';
  const head=document.createElement('div');head.className='tool-panel-head';
  const left=document.createElement('div');left.className='tool-panel-lead';
  const safe=safeHttpUrl(url),host=toolHost(safe);
  if(host)left.append(siteIcon(safe,host));
  if(safe){
    const a=document.createElement('a');a.className='tool-panel-link';a.href=safe;a.target='_blank';a.rel='noopener noreferrer';a.textContent=title||host||safe;left.append(a);
  }else if(title){
    const strong=document.createElement('span');strong.className='tool-panel-count';strong.textContent=title;left.append(strong);
  }
  if(totalChars){
    const size=document.createElement('span');size.className='tool-panel-sub';size.textContent=formatTokens(totalChars)+' '+uiText('caracteres');left.append(size);
  }
  head.append(left);
  const body=document.createElement('div');body.className='tool-rich';body.tabIndex=0;
  const limit=48000;
  const shown=text.length>limit?text.slice(0,limit)+'\n\n…':text;
  renderRich(body,shown);
  wrap.append(head,body);
  return {node:wrap,head};
}
function renderPrettyToolResult(call,raw){
  const name=toolName(call);
  const parsed=tryParseToolJson(raw);
  if(parsed.ok){
    const val=parsed.value;
    if(typeof val==='string'){
      const clean=unescapeInlineNewlines(val).trim();
      if(!clean)return null;
      if(name==='web_visit'||name==='doc_read'||looksLikeMarkdown(clean))return renderRichToolBox(clean,'',call.args?.url||'',clean.length);
      const wrap=document.createElement('div');wrap.className='tool-panel';
      const head=document.createElement('div');head.className='tool-panel-head';
      const sub=document.createElement('span');sub.className='tool-panel-sub';sub.textContent=formatTokens(clean.length)+' '+uiText('caracteres');head.append(sub);
      const pre=document.createElement('pre');pre.className='tool-panel-pre';pre.tabIndex=0;pre.textContent=clean;wrap.append(head,pre);return {node:wrap,head};
    }
    if(Array.isArray(val)&&val.length){
      if(val.every(x=>x&&typeof x==='object'&&(x.title||x.link||x.url)&&(x.link||x.url||x.snippet||x.description)))return renderSearchList(val);
      if(val.every(x=>typeof x==='string'||(x&&typeof x==='object'&&(x.name||x.path))))return renderFileEntries(val);
    }
    if(val&&typeof val==='object'&&!Array.isArray(val)){
      if(Array.isArray(val.results)&&val.results.length&&val.results[0]&&(val.results[0].title||val.results[0].link||val.results[0].url))return renderSearchList(val.results);
      if(Array.isArray(val.entries||val.files||val.items)&&(val.entries||val.files||val.items).length){
        const arr=val.entries||val.files||val.items;
        if(arr.every(x=>typeof x==='string'||(x&&typeof x==='object'&&(x.name||x.path))))return renderFileEntries(arr);
      }
      if('stdout' in val||'stderr' in val||'exit_code' in val||'returncode' in val){
        const wrap=document.createElement('div');wrap.className='tool-panel';
        const head=document.createElement('div');head.className='tool-panel-head';
        const left=document.createElement('div');left.className='tool-panel-lead';
        const code=val.exit_code??val.returncode??val.code;
        if(typeof code==='number'){
          const pill=document.createElement('span');pill.className='tool-exit-pill';pill.dataset.ok=String(code===0);
          pill.textContent=(code===0?uiText('Correcto'):uiText('Error'))+' · '+uiText('código')+' '+code;
          left.append(pill);
        }
        head.append(left);wrap.append(head);
        const out=unescapeInlineNewlines(val.stdout||'');
        const err=unescapeInlineNewlines(val.stderr||'');
        if(out){const pre=document.createElement('pre');pre.className='tool-panel-pre';pre.tabIndex=0;pre.textContent=out;wrap.append(pre);}
        if(err){const pre=document.createElement('pre');pre.className='tool-panel-pre tool-stderr';pre.tabIndex=0;pre.textContent=err;wrap.append(pre);}
        if(wrap.children.length>1)return {node:wrap,head};
      }
      const textField=val.markdown||val.content||val.text||val.body;
      if(typeof textField==='string'&&textField.trim()){
        const clean=unescapeInlineNewlines(textField).trim();
        if(name==='web_visit'||name==='doc_read'||looksLikeMarkdown(clean))return renderRichToolBox(clean,String(val.title||''),String(val.url||call.args?.url||''),clean.length);
        const wrap=document.createElement('div');wrap.className='tool-panel';
        const head=document.createElement('div');head.className='tool-panel-head';
        const left=document.createElement('div');left.className='tool-panel-lead';
        if(val.path){const c=document.createElement('code');c.className='tool-panel-code';c.textContent=String(val.path);left.append(c);}
        const sub=document.createElement('span');sub.className='tool-panel-sub';sub.textContent=formatTokens(clean.length)+' '+uiText('caracteres');left.append(sub);
        head.append(left);
        const pre=document.createElement('pre');pre.className='tool-panel-pre';pre.tabIndex=0;pre.textContent=clean;wrap.append(head,pre);return {node:wrap,head};
      }
      const kv=renderToolKeyValue(val);
      if(kv){
        const wrap=document.createElement('div');wrap.className='tool-panel';
        const head=document.createElement('div');head.className='tool-panel-head';
        const sub=document.createElement('span');sub.className='tool-panel-sub';sub.textContent=formatTokens(raw.length)+' '+uiText('caracteres');head.append(sub);
        wrap.append(head,kv);return {node:wrap,head};
      }
    }
  }
  const clean=unescapeInlineNewlines(raw);
  if(name==='web_visit'||name==='doc_read'||looksLikeMarkdown(clean))return renderRichToolBox(clean,'',call.args?.url||'',clean.length);
  return null;
}
function toolCallSignature(call){
  const res=Object.hasOwn(call,'result')?String(call.result??''):null;
  const argKeys=call.args&&typeof call.args==='object'?Object.keys(call.args).join(','):'';
  return [call.status||'',call.ok,call.elapsed_ms??'',call.round??'',call.draftChars??0,argKeys,res===null?-1:res.length,res?res.slice(0,48):'',res?res.slice(-24):'',call.truncated?1:0,call.draft_warning||''].join('|');
}
function toolState(call) {
  return uiText(({drafting:'Redactando',validating:'Validando',running:'Ejecutando',awaiting:'Esperando permiso',completed:'Resultado recibido',error:'Error',blocked:'No ejecutada',interrupted:'Interrumpida',missing:'Sin resultado recibido'})[call.status]||(Object.hasOwn(call,'result')?(call.ok===false?'Error':'Resultado recibido'):'Sin resultado guardado'));
}
async function downloadToolDraft(filename,text,mime='text/plain;charset=utf-8',options={}) {
  const content=String(text??'');
  const invoke=window.VALDesktop?.invoke;
  if(invoke){
    const savedPath=await invoke('save_export_file',{filename,content});
    if(!savedPath)return null;
    if(!options.silent)note(uiText('Guardado en')+' '+savedPath);
    return savedPath;
  }
  const url=URL.createObjectURL(new Blob([content],{type:mime}));
  const link=document.createElement('a');link.href=url;link.download=filename;link.hidden=true;
  document.body.append(link);link.click();link.remove();
  setTimeout(()=>URL.revokeObjectURL(url),1500);
  if(!options.silent)note(uiText('Archivo guardado.')+' ('+filename+')');
  return filename;
}
window.downloadToolDraft=downloadToolDraft;
function fileFromDraft(call) {
  if(!/^fs_write(?:$|[",])/.test(toolName(call)))return null;
  let args=call.args||{};
  if(typeof args.content!=='string'&&call.draftText) {
    const draft=call.draftText.trim();
    try {
      const decoded=JSON.parse(draft.replace(/^<tool_call>\s*|\s*<\/tool_call>$/g,''));
      args={...(decoded.arguments||decoded)};
      if(typeof args.content!=='string'&&typeof decoded.text==='string')args.content=decoded.text;
    } catch {
      // A complete string can be read even if the outer object did not close.
      const content=draft.match(/[{,]\s*"(?:content|text)"\s*:\s*("(?:[^"\\]|\\[\s\S])*")/);
      const path=draft.match(/[{,]\s*"path"\s*:\s*("(?:[^"\\]|\\[\s\S])*")/);
      try {
        if(content)args={content:JSON.parse(content[1]),path:path?JSON.parse(path[1]):null};
      } catch {}
      if(typeof args.content!=='string') {
        const html=draft.match(/<!DOCTYPE\s+html[\s\S]*?<\/html>/i);
        if(html) {
          try {args={content:JSON.parse('"'+html[0]+'"'),path:path?JSON.parse(path[1]):'archivo-recuperado.html'};}
          catch {
            if(html[0].includes('\n')&&!html[0].includes('\\"'))args={content:html[0],path:'archivo-recuperado.html'};
          }
        }
      }
    }
  }
  if(typeof args.content!=='string'||!args.content)return null;
  const filename=typeof args.path==='string'?args.path.split(/[\\/]/).pop():null;
  return {filename:filename||'archivo-recuperado.txt',content:args.content};
}
function draftActions(heading,call,text) {
  const actions=document.createElement('span');actions.className='tool-recovery-actions';
  const action=(label,run)=>{
    const button=document.createElement('button');button.type='button';button.className='text-btn';
    button.textContent=uiText(label);button.onclick=()=>run(button);actions.append(button);
  };
  const copy=(value)=>navigator.clipboard.writeText(value).then(()=>note('Borrador copiado.')).catch(()=>note('No se pudo copiar. Usa Descargar borrador.'));
  const file=fileFromDraft(call);
  if(file){
    action('Guardar en este chat',async button=>{
      if(!activeChatId()){note('Abre la conversación para guardar su borrador.');return;}
      button.disabled=true;
      button.textContent=uiText('Guardando…');
      try {
        const result=await requestJSON('/api/save',{
          method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({path:file.filename,content:file.content,conversation_id:activeChatId(),create_only:true})
        });
        button.textContent=uiText('Guardado');
        button.title=result.path||file.filename;
        call.recovery={path:result.path||file.filename,result:'Guardado por recuperación del borrador. '+(result.path||file.filename)};
        persistConv();
        note(uiText(result.verificacion?.ok===false?'Guardado. La comprobación encontró errores en':'Guardado en')+' '+(result.path||file.filename));
      } catch(error) {
        button.disabled=false;
        button.textContent=uiText('Guardar en este chat');
        note(error.message);
      }
    });
    action('Ver código',()=>openViewer(file.filename.split('.').at(-1),file.content));
    action('Copiar código',()=>copy(file.content));
    action('Descargar archivo',()=>{downloadToolDraft(file.filename,file.content).catch(error=>note(error?.message||String(error)));});
  }
  if(call.draft_id&&call.status!=='completed')action('Continuar borrador',async()=>{
    if(busy||engineBusy){note('Detén la generación antes de continuar un borrador.');return;}
    if(!S.functions.files){note('Activa Archivos en MCPs para continuar el borrador.');return;}
    if(!$('#input').value.trim())$('#input').value='Continue from the recovered draft. Preserve the existing work and fix or complete only what is needed.';
    await sendMsg(call.draft_id);
  });
  if(call.draft_id)action('Recuperar del disco',async button=>{
    if(!activeChatId()){note('Abre la conversación del borrador.');return;}
    button.disabled=true;button.textContent=uiText('Recuperando…');
    try {
      const saved=await requestJSON('/api/draft',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({conversation_id:activeChatId(),draft_id:call.draft_id})
      });
      call.draftText=saved.raw;
      call.draftChars=saved.raw.length;
      if(saved.args&&Object.keys(saved.args).length)call.args=saved.args;
      persistConv();
      const section=heading.closest('.tool-trace');
      if(section?._trace)updateToolTrace(section,section._trace);
      note('Borrador recuperado del disco. Ya puedes guardarlo o descargarlo.');
    } catch(error) {button.disabled=false;button.textContent=uiText('Recuperar del disco');note(error.message);}
  });
  action('Copiar borrador',()=>copy(text));
  action('Descargar borrador',()=>{downloadToolDraft('llamada-borrador.txt',text).catch(error=>note(error?.message||String(error)));});
  heading.append(actions);
}
async function openFileHistory(path){
  if(busy){note('Espera a que termine la ejecución.');return;}
  if(!activeChatId()){note(uiText('Abre la conversación del archivo.'));return;}
  const chatId=activeChatId(),dialog=document.createElement('dialog');dialog.style.cssText='max-width:min(700px,92vw);max-height:80vh;background:var(--panel);color:var(--text);border:1px solid var(--border);border-radius:var(--radius);padding:20px';
  const title=document.createElement('h3');title.textContent=path;dialog.append(title);
  const close=document.createElement('button');close.textContent=uiText('Cerrar');close.onclick=()=>dialog.close();dialog.append(close);
  dialog.addEventListener('close',()=>dialog.remove());document.body.append(dialog);dialog.showModal();
  try{
    const data=await requestJSON('/api/v1/files/history',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({conversation_id:chatId,path})});
    if(!data.result.length){const text=document.createElement('p');text.textContent=uiText('Sin versiones anteriores registradas.');dialog.append(text);}
    for(const version of data.result){const row=document.createElement('p'),label=document.createElement('span'),restore=document.createElement('button');label.textContent=new Date(version.created*1000).toLocaleString()+' · '+version.bytes+' bytes ';restore.textContent=uiText('Restaurar');restore.onclick=async()=>{
      restore.disabled=true;try{const saved=await requestJSON('/api/v1/files/history',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({conversation_id:chatId,path,revision:version.id})});const diff=document.createElement('pre');diff.textContent=saved.result.diff;dialog.append(diff);note('Versión restaurada; el estado anterior también quedó guardado.');}catch(error){note(error.message);restore.disabled=false;}
    };row.append(label,restore);dialog.append(row);}
  }catch(error){note(error.message);dialog.close();}
}

function isBrowserTraceCall(call){
  const full=String(call&&call.name||'');
  const short=toolName(call);
  return short==='browser'||full==='pc__browser'||full.startsWith('autobrowser__')||full==='web__download'||short==='download';
}
function isBrowserSessionCall(call){
  const full=String(call&&call.name||'');
  const short=toolName(call);
  return short==='browser'||full==='pc__browser'||full.startsWith('autobrowser__');
}
function isSessionIndependentCall(call){
  return ['agent__plan','agent__goal','agent__schedule','agent__ask_user','agent__subagent'].includes(String(call&&call.name||''));
}
function isComputerTraceCall(call){
  return String(call&&call.name||'').startsWith('computer__');
}
function browserSessionReleased(calls){
  if(!Array.isArray(calls))return false;
  let last=null;
  for(const call of calls){
    const full=String(call&&call.name||'');
    if(full!=='pc__browser'&&full!=='browser')continue;
    if(call.status==='completed'&&call.ok!==false)last=call;
  }
  if(!last)return false;
  return ['release','close'].includes(String(last.args?.action||'').toLowerCase());
}
function computerSessionReleased(calls){
  if(!Array.isArray(calls))return false;
  let last=null;
  for(const call of calls)if(isComputerTraceCall(call)&&call.status==='completed'&&call.ok!==false)last=call;
  return Boolean(last&&String(last.name||'').split('__').pop()==='release');
}
function browserHostHint(url){
  const raw=String(url||'').trim();
  if(!raw)return '';
  try{return new URL(raw).hostname.replace(/^www\./i,'');}catch{return raw.slice(0,48);}
}
function browserStepInfo(call){
  const full=String(call&&call.name||'');
  const short=toolName(call);
  const args=call&&call.args&&typeof call.args==='object'?call.args:{};
  const step=(key,target='')=>({key,verb:uiText(key),target});
  if(full==='web__download'||short==='download'||full==='autobrowser__browser_download'||String(args.action||'').toLowerCase()==='download'){
    return step('Descargando',browserHostHint(args.url||args.path));
  }
  if(full.startsWith('autobrowser__')){
    const act=full.slice('autobrowser__'.length).replace(/^browser_/,'');
    if(act==='open'||act==='navigate')return step('Visitando página',browserHostHint(args.url));
    if(act==='snapshot'||act==='text')return step('Leyendo página');
    if(act==='tabs')return step('Gestionando pestañas');
    if(act==='screenshot')return step('Capturando página');
    return step('Navegando en la página');
  }
  let action=String(args.action||'').toLowerCase();
  if(!action&&typeof call?.draftText==='string'){
    const m=/"action"\s*:\s*"([a-z_]+)"/i.exec(call.draftText);
    if(m)action=m[1].toLowerCase();
  }
  if(action==='search'){
    if(Array.isArray(args.queries)&&args.queries.length>1)return step('Realizando búsquedas',args.queries.length+' · '+String(args.queries[0]||'').slice(0,42));
    return step('Realizando búsqueda',String(args.query||'').slice(0,56));
  }
  if(action==='open_tabs'){
    const n=Array.isArray(args.urls)?args.urls.length:0;
    const first=n?browserHostHint(args.urls[0]):'';
    return step(n>1?'Visitando páginas':'Visitando página',n>1?(n+' '+uiText('páginas')+(first?' · '+first:'')):first);
  }
  if(action==='open'||action==='navigate')return step('Visitando página',browserHostHint(args.url));
  if(action==='read_tabs'){
    const n=Array.isArray(args.tab_indices)?args.tab_indices.length:0;
    return step('Leyendo páginas',n?(n+' '+uiText('páginas')):'');
  }
  if(action==='snapshot'||action==='text')return step('Leyendo página');
  if(action==='tabs')return step('Gestionando pestañas');
  if(action==='upload')return step('Subiendo archivo');
  if(action==='close'||action==='release')return step('Finalizando navegador');
  if(['click','fill','press','scroll','back','forward','reload'].includes(action))return step('Navegando en la página');
  return step('Usando navegador');
}
function renderToolTrace(row,trace,full=trace,revealFn=null,browserMeta=null) {
  if(!trace?.length)return null;
  const section=document.createElement('section');section.className='tool-trace';section.setAttribute('aria-label',uiText('Actividad de herramientas'));row.append(section);
  updateToolTrace(section,trace,full,revealFn,browserMeta);return section;
}
// trace: the calls this group shows; full: every call of the reply (a file a later group wrote again is no
// pending draft here).
function updateToolTrace(section,trace,full=section._full||trace,revealFn=null,browserMeta=null) {
  section._trace=trace;section._full=full;section._browserMeta=browserMeta||null;
  const browserOnly=Boolean(browserMeta?.browserSession||(trace.length>0&&trace.every(isBrowserTraceCall)));
  const computerOnly=Boolean(browserMeta?.computerSession||(trace.length>0&&trace.every(isComputerTraceCall)));
  section.classList.toggle('tool-trace-browser',browserOnly);
  section.classList.toggle('tool-trace-computer',computerOnly);
  let group=section.querySelector(':scope > details.tool-trace-group');
  if(!group){
    group=document.createElement('details');group.className='tool-trace-group';group.open=false;
    group.addEventListener('toggle',()=>{if(group.open&&section._trace)updateToolTrace(section,section._trace,section._full,null,section._browserMeta);});
    group.addEventListener('val:details-opening',()=>{if(group.open&&section._trace)updateToolTrace(section,section._trace,section._full,null,section._browserMeta);});
    const overview=document.createElement('summary');overview.className='tool-overview';overview.title=uiText('Expandir o retraer el historial de herramientas');
    const chevron=document.createElement('span');chevron.className='tool-overview-chevron';chevron.setAttribute('aria-hidden','true');chevron.textContent='▸';
    const label=document.createElement('span');label.className='tool-overview-label';
    const detail=document.createElement('span');detail.className='tool-overview-detail';
    overview.append(chevron,label,detail);
    const list=document.createElement('div');list.className='tool-trace-list';
    group.append(overview,list);section.prepend(group);
  }
  section._group=group;
  const overview=group.querySelector(':scope > .tool-overview'),labelEl=overview.querySelector('.tool-overview-label'),detailEl=overview.querySelector('.tool-overview-detail'),list=group.querySelector(':scope > .tool-trace-list');
  const activeCall=[...trace].reverse().find(call=>['running','drafting','validating','awaiting'].includes(call.status));
  const thinkingNow=Boolean((browserOnly||computerOnly||browserMeta?.workGroup)&&browserMeta?.thinkingNow&&!activeCall);
  const running=Boolean(activeCall||thinkingNow);
  const failedCount=trace.filter(call=>call.ok===false||['error','blocked','interrupted','missing'].includes(call.status)).length;
  overview.dataset.running=String(running);
  overview.dataset.browser=String(browserOnly);
  overview.dataset.computer=String(computerOnly);
  if(running)section._started=section._started||Date.now();else delete section._started;
  const seconds=section._started?Math.max(0,Math.round((Date.now()-section._started)/1000)):0;
  section._waiting=activeCall?.status==='awaiting';
  const sessionActive=browserOnly?'Usando navegador':computerOnly?'Usando Computer Use':'';
  const released=browserOnly?browserSessionReleased(trace):computerOnly?computerSessionReleased(trace):false;
  const sessionLabel=released?(browserOnly?'Usé Navegador':'Usé Computer Use'):sessionActive;
  section._baseLabel=browserOnly||computerOnly?(section._waiting?'Esperando permiso':sessionActive):(section._waiting?'Esperando permiso':'Ejecutando');
  if(browserOnly||computerOnly){
    labelEl.textContent=running?(uiText(section._baseLabel)+' · '+seconds+' s'):uiText(sessionLabel);
    if(thinkingNow){
      detailEl.textContent=uiText('Pensando…');
    }else if(running&&activeCall){
      if(browserOnly){
        const step=browserStepInfo(activeCall);
        detailEl.textContent=step.key==='Usando navegador'?'':(step.verb+(step.target?' · '+step.target:''));
      }else{
        detailEl.textContent=toolTitle(activeCall);
      }
    }else if(failedCount){
      const errorPart=document.createElement('span');errorPart.className='tool-overview-error';
      errorPart.textContent=failedCount+' '+uiText(failedCount===1?'error':'errores');
      detailEl.replaceChildren(errorPart);
    }else{
      detailEl.textContent='';
    }
  }else{
    const workGroup=Boolean(browserMeta?.workGroup);
    const hasThinking=workGroup&&Array.isArray(browserMeta?.history)&&browserMeta.history.some(e=>e.think!==undefined);
    const toolCountLabel=trace.length+' '+uiText(trace.length===1?'herramienta':'herramientas');
    labelEl.textContent=running
      ?uiText(section._waiting?'Esperando permiso':thinkingNow?'Pensando…':'Ejecutando')+(thinkingNow?'':' · '+seconds+' s')
      :(hasThinking?uiText('Pensamiento y {}').replace('{}',toolCountLabel):toolCountLabel);
    if(thinkingNow&&!activeCall){
      detailEl.textContent=toolCountLabel;
    }else if(running&&activeCall){
      const activeArgs=activeCall.args&&typeof activeCall.args==='object'?activeCall.args:{};
      const activeHint=String(activeArgs.url||activeArgs.query||activeArgs.path||activeArgs.command||'')||draftHint(activeCall);
      const activeChars=activeCall.status==='drafting'&&activeCall.draftChars?' · '+formatTokens(activeCall.draftChars)+' '+uiText('caracteres'):'';
      detailEl.textContent=toolTitle(activeCall)+(activeHint?' · '+activeHint:'')+activeChars;
    }else{
      const counts=new Map();
      for(const call of trace){const t=toolTitle(call);counts.set(t,(counts.get(t)||0)+1);}
      const parts=[...counts.entries()].slice(0,4).map(([title,n])=>n>1?`${title} ×${n}`:title);
      if(counts.size>4)parts.push('+'+(counts.size-4));
      const summaryKey=parts.join('|')+'#'+failedCount;
      if(detailEl._summaryKey!==summaryKey){
        detailEl._summaryKey=summaryKey;
        // Only the failure count is red; successful tool names keep the normal summary colour.
        // A single data-error on the whole detail used to paint every tool name red.
        detailEl.replaceChildren();
        if(parts.length){
          const namesPart=document.createElement('span');namesPart.className='tool-overview-names';
          namesPart.textContent=parts.join(' · ')+(failedCount?' · ':'');
          detailEl.append(namesPart);
        }
        if(failedCount){
          const errorPart=document.createElement('span');errorPart.className='tool-overview-error';
          errorPart.textContent=failedCount+' '+uiText(failedCount===1?'error':'errores');
          detailEl.append(errorPart);
        }
      }
    }
  }
  // Keep the data flag for compatibility; CSS paints only .tool-overview-error, not the whole line.
  detailEl.dataset.error=String(!running&&failedCount>0);
  section.querySelector(':scope > .browser-trace-note')?.remove();
  // During high-speed live streaming (e.g. 200+ tok/s APIs or fast local engines), skip rebuilding
  // hidden list children while the consolidated dropdown is collapsed; expanding it via toggle
  // or finishing the stream renders immediately.
  if(!group.open&&Boolean(revealFn)){
    section._listDeferred=true;
    return;
  }
  section._listDeferred=false;
  const entries=Array.isArray(browserMeta?.history)&&browserMeta.history.length?browserMeta.history:trace.map(call=>({call}));
  if(!section._thinkMap)section._thinkMap=new Map();
  if(!section._cardMap)section._cardMap=new Map();
  const activeThinkIds=new Set(entries.filter(e=>e.think!==undefined).map(e=>e.id));
  for(const [tid,el] of section._thinkMap){
    if(!activeThinkIds.has(tid)){el.remove();section._thinkMap.delete(tid);}
  }
  const activeCardIds=new Set();
  let _ci=0;
  for(const e of entries){if(e.think===undefined){activeCardIds.add(e.call.id||'legacy-'+(_ci++));}}
  for(const [cid,el] of section._cardMap){
    if(!activeCardIds.has(cid)){el.remove();section._cardMap.delete(cid);}
  }
  let pos=0,callIndex=0;
  entries.forEach(entry=>{
    if(entry.think!==undefined){
      const tid=entry.id||'bthink-'+pos;
      let thinkEl=section._thinkMap.get(tid);
      if(!thinkEl){
        thinkEl=document.createElement('details');thinkEl.className='think browser-history-think';thinkEl.dataset.thinkId=tid;thinkEl.open=false;
        const summary=document.createElement('summary');summary.textContent=uiText('Pensamiento');
        const body=document.createElement('div');body.className='think-body';
        body._followThink=true;
        body.addEventListener('wheel',ev=>{if(ev.deltaY<0)body._followThink=false;else if(ev.deltaY>0&&body.scrollHeight-body.scrollTop-body.clientHeight<24)body._followThink=true;},{passive:true});
        body.addEventListener('pointerdown',()=>{body._followThink=false;});
        body.addEventListener('scroll',()=>{if(body.scrollHeight-body.scrollTop-body.clientHeight>=24)body._followThink=false;},{passive:true});
        thinkEl.append(summary,body);
        thinkEl.addEventListener('toggle',()=>{if(thinkEl.open&&section._trace)updateToolTrace(section,section._trace,section._full,null,section._browserMeta);});
        thinkEl.addEventListener('val:details-opening',()=>{if(thinkEl.open&&section._trace)updateToolTrace(section,section._trace,section._full,null,section._browserMeta);});
        section._thinkMap.set(tid,thinkEl);
        list.append(thinkEl);
      }
      if(list.children[pos]!==thinkEl)list.insertBefore(thinkEl,list.children[pos]||null);
      pos+=1;
      const live=Boolean(entry.live);
      const streaming=String(live);if(thinkEl.dataset.streaming!==streaming)thinkEl.dataset.streaming=streaming;
      const sum=thinkEl.querySelector('summary');if(sum){const txt=uiText(live?'Pensando…':'Pensamiento');if(sum.textContent!==txt)sum.textContent=txt;}
      // Settled thinking inside a closed Pensamiento must not build its Markdown when the outer
      // unified group opens: render it only when this nested disclosure is actually open.
      if(thinkEl.open){
        const body=thinkEl.querySelector('.think-body');
        const shownThink=live&&revealFn?revealFn(tid,entry.think):entry.think;
        if(thinkEl._think!==shownThink||thinkEl._thinkStreaming!==live){
          renderRich(body,shownThink,{streaming:live,livePlain:live});
          thinkEl._think=shownThink;thinkEl._thinkStreaming=live;
          if(live&&group.open&&thinkEl.open&&body._followThink!==false&&!chatHasSelection(body)&&!selectingChat){
            body.scrollTop=body.scrollHeight;
          }
        }
      }
      return;
    }
    const call=entry.call;
    const index=callIndex++;
    const id=call.id||'legacy-'+index;
    let card=section._cardMap.get(id);
    if(!card){
      card=document.createElement('details');card.className='tool';card.dataset.traceId=id;card.open=false;
      card.addEventListener('toggle',()=>{if(card.open&&section._trace)updateToolTrace(section,section._trace,section._full,null,section._browserMeta);});
      card.addEventListener('val:details-opening',()=>{if(card.open&&section._trace)updateToolTrace(section,section._trace,section._full,null,section._browserMeta);});
      const summary=document.createElement('summary'),name=document.createElement('strong'),hint=document.createElement('span'),state=document.createElement('span');name.className='tool-name';hint.className='tool-hint';state.className='tool-status';summary.append(name,hint,state);
      const body=document.createElement('div');body.className='tool-body';card.append(summary,body);
      section._cardMap.set(id,card);
      list.append(card);
    }
    if(list.children[pos]!==card)list.insertBefore(card,list.children[pos]||null);
    pos+=1;
    const args=call.args&&typeof call.args==='object'?call.args:{};
    const progress = call.status === 'drafting' && call.draftChars ? ' · ' + formatTokens(call.draftChars) + ' caracteres' : '';
    const failedState=['error','blocked','interrupted','missing'].includes(call.status);
    const duration=Number.isFinite(call.elapsed_ms)?(call.elapsed_ms<1000?call.elapsed_ms+' ms':uiDecimal(call.elapsed_ms/1000,1)+' s'):'';
    const stateLabel=failedState?toolState(call)+(duration?' · '+duration:''):call.status==='running'||call.status==='drafting'||call.status==='validating'?toolState(call)+progress:duration;
    const stepInfo=browserOnly?browserStepInfo(call):null;
    const cardLabelKey=stepInfo?stepInfo.key:toolTitle(call);
    const cardHint=stepInfo?(stepInfo.target||String(args.url||args.query||'')):(String(args.url||args.query||args.path||args.command||'')||draftHint(call));
    const headerSig=`${call.status||''}|${cardLabelKey}|${cardHint}|${stateLabel}`;
    if(card._headerSig!==headerSig){
      card._headerSig=headerSig;
      card.dataset.status=call.status||'legacy';
      const nameEl=card.querySelector('.tool-name');nameEl.dataset.uiLabel=cardLabelKey;nameEl.textContent=stepInfo?stepInfo.verb:uiText(cardLabelKey);
      card.querySelector('.tool-hint').textContent=cardHint;
      const statusEl=card.querySelector('.tool-status');statusEl.dataset.uiLabel=stateLabel;statusEl.textContent=uiText(stateLabel);
    }
    const body=card.querySelector('.tool-body');
    // Card bodies (parameters, results, pretty renderers) are expensive. Build them only for the
    // card the user actually opened; a closed card keeps just its header until requested.
    if (!group.open || !card.open) return;
    if (call.status === 'drafting') {
      let preview = body.querySelector('.tool-draft-preview');
      if (!preview) {
        const label = document.createElement('div');
        label.className = 'tool-block-head';
        label.textContent = uiText('Argumentos en directo');
        preview = document.createElement('pre');
        preview.className = 'tool-draft-preview';
        preview.tabIndex = 0;
        preview._followDraft=true;
        let direction=0,intentUntil=0,touchY=null;
        const intent=value=>{direction=value;intentUntil=performance.now()+700;if(value<0)preview._followDraft=false;else if(value>0&&preview.scrollHeight-preview.scrollTop-preview.clientHeight<22)preview._followDraft=true;};
        preview.addEventListener('wheel',event=>{if(event.deltaY)intent(Math.sign(event.deltaY));},{passive:true});
        preview.addEventListener('keydown',event=>{if(['PageUp','Home','ArrowUp'].includes(event.key))intent(-1);else if(['PageDown','End','ArrowDown'].includes(event.key))intent(1);});
        preview.addEventListener('pointerdown',()=>{direction=0;preview._followDraft=false;});
        preview.addEventListener('touchstart',event=>{touchY=event.touches[0]?.clientY??null;},{passive:true});
        preview.addEventListener('touchmove',event=>{const y=event.touches[0]?.clientY;if(touchY!==null&&y!==undefined&&Math.abs(y-touchY)>1)intent(Math.sign(touchY-y));touchY=y??null;},{passive:true});
        preview.addEventListener('scroll',()=>{const bottom=preview.scrollHeight-preview.scrollTop-preview.clientHeight<22;if(direction>0&&performance.now()<intentUntil&&bottom)preview._followDraft=true;else if(!bottom)preview._followDraft=false;},{passive:true});
        body.replaceChildren(label, preview);
      }
      const rawDraft = toolName(call)==='fs_edit' ? readableEditDraft(call) : readableDraft(call);
      const shownDraft = revealFn ? revealFn('tool-' + id, rawDraft) : rawDraft;
      const follow = preview._followDraft && !chatHasSelection(preview) && !selectingChat;
  setLiveText(preview, shownDraft || uiText('Esperando argumentos…'));
      if (follow) preview.scrollTop = preview.scrollHeight;
      return;
    }
    // Keep expanded cards and text selections intact during unrelated streamed tokens.
    const signature=toolCallSignature(call);if(card._traceSignature===signature)return;card._traceSignature=signature;body.replaceChildren();
    if(['fs_write','fs_edit','fs_copy'].includes(toolName(call))&&(args.path||args.destino||args.destination)){
      const history=document.createElement('button');history.type='button';history.className='text-btn';history.textContent=uiText('Versiones / deshacer');
      history.onclick=()=>openFileHistory(args.path||args.destino||args.destination);body.append(history);
    }
    const notice=toolNotice(call);
    if(notice){const text=document.createElement('p');text.className='tool-note tool-notice';text.textContent=notice;body.append(text);}
    const block=(title,text)=>{const heading=document.createElement('div');heading.className='tool-block-head';const label=document.createElement('span');label.textContent=title;heading.append(label);const pre=document.createElement('pre');pre.tabIndex=0;pre.textContent=text;body.append(heading,pre);return heading;};
    const failed=call.ok===false||['error','blocked','interrupted','missing'].includes(call.status);
    const hasParsedArgs=args&&typeof args==='object'&&Object.keys(args).length>0;
    // Skip repeating the primary arg (query/url/path/command) that is already shown in the tool header;
    // only render extra args inline, and keep the full JSON behind the Raw toggle.
    const shownKey=primaryArgKey(args);
    const extraArgs=hasParsedArgs?Object.fromEntries(Object.entries(args).filter(([k])=>k!==shownKey)):{};
    if (call.draftText && failed && !hasParsedArgs) {
      const title = uiText(call.draftChars > call.draftText.length ? 'Borrador antiguo · tramo disponible' : 'Borrador recibido');
      const heading=block(title,call.draftText);
      draftActions(heading,call,call.draftText);
    } else if (Object.keys(extraArgs).length>0 || (failed&&fileFromDraft(call))) {
      const kv=renderToolKeyValue(Object.keys(extraArgs).length?extraArgs:args);
      if(kv){kv.classList.add('tool-kv-standalone');body.append(kv);}
      if(failed&&fileFromDraft(call)){const head=document.createElement('div');head.className='tool-block-head';draftActions(head,call,JSON.stringify(args,null,2));body.append(head);}
    }
    if(call.draft_warning){const warning=document.createElement('p');warning.className='tool-note';warning.textContent=uiText(call.draft_warning);body.append(warning);}
    if(Object.hasOwn(call,'result')) {
      const result=String(call.result??'');
      const pretty=result?renderPrettyToolResult(call,result):null;
      const rawPre=document.createElement('pre');rawPre.className='tool-panel-pre';rawPre.tabIndex=0;rawPre.textContent=result;
      const actions=document.createElement('span');actions.className='tool-head-actions';
      if(pretty){
        rawPre.hidden=true;
        const toggle=document.createElement('button');toggle.type='button';toggle.className='tool-mini-btn';toggle.textContent=uiText('Crudo');
        toggle.onclick=()=>{
          const showRaw=rawPre.hidden;rawPre.hidden=!showRaw;
          for(const child of [...pretty.node.children])if(child!==pretty.head&&child!==rawPre)child.hidden=showRaw;
          toggle.textContent=uiText(showRaw?'Legible':'Crudo');
        };
        actions.append(toggle);
        const copy=document.createElement('button');copy.type='button';copy.className='tool-mini-btn';copy.textContent=uiText('Copiar');copy.setAttribute('aria-label',uiText('Copiar resultado de ')+toolTitle(call));copy.onclick=()=>navigator.clipboard.writeText(result).then(()=>note('Resultado copiado.')).catch(()=>note('No se pudo copiar. Selecciona el resultado y pulsa Ctrl+C.'));
        actions.append(copy);
        pretty.head.append(actions);
        pretty.node.append(rawPre);
        body.append(pretty.node);
      }else{
        const wrap=document.createElement('div');wrap.className='tool-panel';
        const head=document.createElement('div');head.className='tool-panel-head';
        const sub=document.createElement('span');sub.className='tool-panel-sub';sub.textContent=formatTokens(result.length)+' '+uiText('caracteres');
        const copy=document.createElement('button');copy.type='button';copy.className='tool-mini-btn';copy.textContent=uiText('Copiar');copy.setAttribute('aria-label',uiText('Copiar resultado de ')+toolTitle(call));copy.onclick=()=>navigator.clipboard.writeText(result).then(()=>note('Resultado copiado.')).catch(()=>note('No se pudo copiar. Selecciona el resultado y pulsa Ctrl+C.'));
        actions.append(copy);head.append(sub,actions);wrap.append(head,rawPre);body.append(wrap);
      }
    if(call.recovery){const recovered=document.createElement('p');recovered.className='tool-note';recovered.textContent=uiText(call.recovery.result);body.append(recovered);}
      if(!result){const empty=document.createElement('p');empty.className='tool-note';empty.textContent=uiText('La herramienta devolvió un resultado vacío.');body.append(empty);}
      if(call.source_truncated){const note=document.createElement('p');note.className='tool-note';note.textContent=uiText('El servidor MCP entregó este resultado recortado')+(call.source_chars?' ('+formatTokens(call.source_chars)+' '+uiText('caracteres originales')+').':'.');body.append(note);}
      if(call.truncated&&typeof call.model_result==='string') {
        const note=document.createElement('p');note.className='tool-note';note.textContent=uiText('Aquí se conserva todo el resultado recibido.')+' '+uiText('El modelo recibió')+' '+formatTokens(call.model_result.length)+' / '+formatTokens(result.length)+' '+uiText('caracteres')+'.';body.append(note);
        const sent=document.createElement('details');sent.className='model-result';const summary=document.createElement('summary');summary.textContent=uiText('Ver lo enviado al modelo');const pre=document.createElement('pre');pre.tabIndex=0;pre.textContent=call.model_result;sent.append(summary,pre);body.append(sent);
      }
    }else{
      const pending=document.createElement('p');pending.className='tool-note';pending.textContent=uiText(call.status==='awaiting'?'Esperando permiso':['running','drafting','validating'].includes(call.status)?'Esperando resultado…':call.status==='interrupted'?'Se detuvo la respuesta antes de recibir el resultado.':call.status==='missing'?'No llegó el resultado de esta llamada.':'Este chat no guardó el resultado. Regenera la respuesta para registrar nuevas llamadas.');body.append(pending);
    }
  });
  const completedTargets=new Set(full.filter(c=>c.status==='completed'&&c.ok!==false&&(['fs_write','fs_edit'].includes(toolName(c))&&c.args?.path||toolName(c)==='fs_copy'&&(c.args?.destination||c.args?.destino))).map(c=>String(toolName(c)==='fs_copy'?(c.args.destination||c.args.destino):c.args.path).split(/[\\/]/).pop().toLowerCase()));
  const callTarget=c=>c.args?.path?String(c.args.path).split(/[\\/]/).pop():c.file_path?String(c.file_path).split(/[\\/]/).pop().replace(/^[0-9a-f]{32}-/i,''):'';
  const anyRunning=full.some(c=>['running','drafting','validating','awaiting'].includes(c.status));
  // A draft the agent already recovered by itself is no draft to recover: the banner confused people when the
  // agent repeated the write (a retry, draft_resume) in this reply or a later one. Recovered = a later write
  // saved the same file, or, when the failed call never said which file, any later write saved one.
  const savedName=c=>c.status==='completed'&&c.ok!==false&&['fs_write','fs_edit','fs_copy'].includes(toolName(c))?String((toolName(c)==='fs_copy'?(c.args?.destination||c.args?.destino):c.args?.path)||'').split(/[\\/]/).pop().toLowerCase():null;
  const owner=typeof messages!=='undefined'&&Array.isArray(messages)?messages.findIndex(m=>m.tool_trace===full):-1;
  const laterReplies=owner>=0?messages.slice(owner+1).flatMap(m=>m.role==='assistant'&&Array.isArray(m.tool_trace)?m.tool_trace:[]):[];
  const latest=!anyRunning?full.findLast((c,index)=>{
    const failed=c.ok===false||['error','blocked','interrupted','missing'].includes(c.status);
    if(!failed||toolName(c)!=='fs_write')return false;
    const t=(callTarget(c)||fileFromDraft(c)?.filename||'').toLowerCase();
    const after=[...full.slice(index+1),...laterReplies].map(savedName).filter(name=>name!==null);
    if(t?completedTargets.has(t)||after.includes(t):after.length>0)return false;
    return Boolean(c.draft_id||fileFromDraft(c));
  }):null;
  const pendingCall=latest&&trace.includes(latest)?latest:null;
  section.querySelector('.draft-recovery-banner')?.remove();
  if(pendingCall){
    const file=fileFromDraft(pendingCall),target=callTarget(pendingCall)||file?.filename||'';
    const banner=document.createElement('div');banner.className='draft-recovery-banner';
    const info=document.createElement('div');info.className='draft-recovery-info';
    const label=document.createElement('span');label.textContent=uiText('Borrador disponible');info.append(label);
    if(target){const code=document.createElement('code');code.textContent=target;info.append(code);}
    const buttons=document.createElement('div');buttons.className='draft-recovery-buttons';
    if(pendingCall.draft_id){
      const cont=document.createElement('button');cont.type='button';cont.className='soft-btn primary';cont.textContent=uiText('Continuar borrador');
      cont.onclick=async()=>{
        if(busy||engineBusy){note('Detén la generación antes de continuar un borrador.');return;}
        if(!S.functions.files){note('Activa Archivos en MCPs para continuar el borrador.');return;}
        if(!$('#input').value.trim())$('#input').value='Continue from the recovered draft. Preserve the existing work and fix or complete only what is needed.';
        await sendMsg(pendingCall.draft_id);
      };
      buttons.append(cont);
    }
    if(file){
      const view=document.createElement('button');view.type='button';view.className='soft-btn';view.textContent=uiText('Ver código');
      view.onclick=()=>openViewer(file.filename.split('.').at(-1),file.content);
      buttons.append(view);
    }
    banner.append(info,buttons);section.append(banner);
  }
}
if(!window.__valToolTicker)window.__valToolTicker=setInterval(()=>{if(document.hidden||!busy)return;for(const section of document.querySelectorAll('#chat .tool-trace')){if(!section._started)continue;const label=section.querySelector('.tool-overview-label');if(label)label.textContent=uiText(section._baseLabel||(section._waiting?'Esperando permiso':'Ejecutando'))+' · '+Math.max(0,Math.round((Date.now()-section._started)/1000))+' s';}},1000);
// The reply as it happened: text the model wrote, then the tools it ran, then more text... Each call keeps
// where the text stood when it began (textAt), so updates written between tool rounds show between their
// groups instead of all tools on top and all text below. Calls with no text between them form one group.
// Null for replies saved before calls kept their place (they keep the old layout).
// With the reasoning and calls that also kept where it stood (thinkAt), the thinking of each round shows as its own
// block ({think}) after the tools before it, instead of growing the first block.
function toolSegments(text,trace,reasoning){
  if(!trace?.length||!trace.every(call=>Number.isFinite(call.textAt)))return null;
  const thinking=typeof reasoning==='string'&&reasoning.length>0&&trace.every(call=>Number.isFinite(call.thinkAt));
  const segments=[];let pos=0,rpos=0,group=null;
  for(const call of trace){
    if(thinking){
      const at=Math.min(Math.max(call.thinkAt,rpos),reasoning.length),piece=reasoning.slice(rpos,at);
      if(piece.trim()){segments.push({think:piece});group=null;}
      rpos=at;
    }
    const at=Math.min(Math.max(call.textAt,pos),text.length),between=text.slice(pos,at);
    if(between.trim()){segments.push({text:between});group=null;pos=at;}
    if(!group){group={calls:[]};segments.push(group);}
    group.calls.push(call);
  }
  if(thinking&&reasoning.slice(rpos).trim())segments.push({think:reasoning.slice(rpos)});
  segments.push({text:text.slice(pos)});
  return segments;
}
// The first block of thinking (the reply's top "Thinking") and the timeline below it: a reasoning split by round
// keeps its first piece on top; one that is not (no calls, an older reply) stays whole on top.
function thinkingLayout(text,trace,reasoning){
  const segments=toolSegments(text,trace,reasoning);
  const split=Boolean(segments&&reasoning&&trace.every(call=>Number.isFinite(call.thinkAt)));
  const top=!split?(reasoning||''):segments[0]?.think!==undefined?segments[0].think:'';
  const timeline=segments?segments.slice(0,-1).filter((segment,index)=>!(split&&index===0&&segment.think!==undefined)):null;
  return {segments,top,timeline,tail:segments?segments.at(-1).text:text};
}
function topReasoningInComputerSession(layout){
  const first=layout&&Array.isArray(layout.timeline)?layout.timeline[0]:null;
  return Boolean(first&&Array.isArray(first.calls)&&first.calls.some(isComputerTraceCall));
}
function thinkBlock(text){
  const think=document.createElement('details');think.className='think';
  const summary=document.createElement('summary');summary.textContent=uiText('Pensamiento');
  const body=document.createElement('div');body.className='think-body';renderRich(body,text);
  think.append(summary,body);return think;
}
function consolidateWorkGroups(timeline,topReasoning='',liveTail=false){
  if(!Array.isArray(timeline)||!timeline.length)return {timeline:timeline||[],top:topReasoning||''};
  let top=topReasoning||'';
  const items=[];
  // If top reasoning immediately precedes a plain work segment (not a text update or Computer Use session),
  // fold it into that same collapsible work group so Thinking + Tools stay together in chronological order.
  const first=timeline[0];
  if(top&&first&&!first.text&&!first.browserSession&&!first.computerSession){
    items.push({think:top,_topFolded:true});
    top='';
  }
  for(const seg of timeline)items.push(seg);
  const out=[];
  let run=[];
  const flush=(isFinalRun=false)=>{
    if(!run.length)return;
    const calls=[];
    const history=[];
    let thinkCount=0,segCount=run.length;
    run.forEach((seg,idx)=>{
      if(seg.think!==undefined){
        thinkCount++;
        const isLast=liveTail&&isFinalRun&&idx===run.length-1;
        history.push({think:seg.think,id:seg._topFolded?'wthink-top':('wthink-'+out.length+'-'+idx),live:Boolean(seg._live||isLast)});
      }else if(seg.calls){
        for(const c of seg.calls){calls.push(c);history.push({call:c});}
      }
    });
    if(calls.length>0&&(thinkCount>0||segCount>1)){
      const lastEntry=history.at(-1);
      const thinkingNow=Boolean(lastEntry&&lastEntry.think!==undefined&&lastEntry.live);
      out.push({workGroup:true,calls,history,historySig:sessionHistorySig(history),thinkingNow});
    }else{
      for(const seg of run)out.push(seg);
    }
    run=[];
  };
  for(const seg of items){
    if(seg.text!==undefined||seg.browserSession||seg.computerSession){
      flush(false);
      out.push(seg);
    }else{
      run.push(seg);
    }
  }
  flush(true);
  return {timeline:out,top};
}
function renderToolTimeline(row,text,trace,reasoning){
  const layout=thinkingLayout(text,trace,reasoning);
  if(!layout.segments){renderToolTrace(row,trace);return text;}
  let compact=typeof collapseToolSessions==='function'
    ?collapseToolSessions(layout.timeline,kind=>kind==='computer',false)
    :collapseBrowserTimeline(layout.timeline,false);
  let top=layout.top;
  const computer=compact.find(segment=>segment.computerSession);
  if(computer&&layout.top&&topReasoningInComputerSession(layout)){
    // The first round's thinking also belongs inside the single Computer Use notification.
    computer.history.unshift({think:layout.top,id:'cthink-top',live:false});
    computer.historySig=sessionHistorySig(computer.history);
    top='';
  }
  const merged=consolidateWorkGroups(compact,top,false);
  compact=merged.timeline;
  // renderChat already painted the first-round thinking above the timeline. Only draw it here when
  // no top block exists yet; otherwise a reply that starts with text before its first tool call
  // showed the same Pensamiento twice.
  if(merged.top&&!row.querySelector(':scope > details.think'))row.append(thinkBlock(merged.top));
  for(const segment of compact){
    if(segment.calls)renderToolTrace(row,segment.calls,trace,null,(segment.browserSession||segment.computerSession||segment.workGroup)?segment:null);
    else if(segment.think!==undefined)row.append(thinkBlock(segment.think));
    else{const update=document.createElement('div');update.className='bubble tool-update';renderRich(update,segment.text.trim());row.append(update);}
  }
  return layout.tail;
}
function traceSessionKind(calls){
  if(!Array.isArray(calls)||!calls.length)return null;
  if(calls.every(isBrowserTraceCall))return 'browser';
  if(calls.some(isComputerTraceCall))return 'computer';
  return null;
}
function sessionHistorySig(history){return history.map(h=>h.call?('c:'+(h.call.id||'')):('t:'+h.id+':'+h.think.length+':'+(h.live?1:0))).join('|');}
// One collapsible notification per session family: browser calls and Computer Use calls each become one
// pinned session at the end of the reply, with their intermediate thinking blocks kept inside in order.
function collapseToolSessions(rawTimeline,keepTrailingAbove=false,thinkingAtTail=keepTrailingAbove){
  if(!Array.isArray(rawTimeline)||!rawTimeline.length)return rawTimeline||[];
  // Split mixed rounds that combine integrated browser calls or independent agent tools (plan/goal/
  // schedule/ask_user/subagent) with other calls so browser and Computer Use pills never disappear
  // or swallow unrelated workflow calls. Plain rounds mixing file reads with computer calls stay
  // grouped together with Computer Use.
  const timeline=[];
  for(const seg of rawTimeline){
    if(seg.calls&&seg.calls.length>1){
      const hasBrowser=seg.calls.some(isBrowserSessionCall);
      const hasComputer=seg.calls.some(isComputerTraceCall);
      const hasIndependent=seg.calls.some(isSessionIndependentCall);
      if(hasBrowser&&!seg.calls.every(isBrowserTraceCall)){
        const browserCalls=seg.calls.filter(isBrowserSessionCall);
        const rest=seg.calls.filter(c=>!isBrowserSessionCall(c));
        const indepCalls=hasComputer?rest.filter(isSessionIndependentCall):[];
        const nonBrowser=hasComputer?rest.filter(c=>!isSessionIndependentCall(c)):rest;
        if(hasComputer){
          const compCalls=nonBrowser.filter(isComputerTraceCall);
          const plainCalls=nonBrowser.filter(c=>!isComputerTraceCall(c));
          if(plainCalls.length)timeline.push({calls:plainCalls});
          if(indepCalls.length)timeline.push({calls:indepCalls});
          timeline.push({calls:browserCalls});
          timeline.push({calls:compCalls});
        }else{
          if(nonBrowser.length)timeline.push({calls:nonBrowser});
          timeline.push({calls:browserCalls});
        }
        continue;
      }
      if(hasComputer&&hasIndependent){
        const indepCalls=seg.calls.filter(isSessionIndependentCall);
        const compCalls=seg.calls.filter(c=>!isSessionIndependentCall(c));
        if(indepCalls.length)timeline.push({calls:indepCalls});
        if(compCalls.length)timeline.push({calls:compCalls});
        continue;
      }
    }
    timeline.push(seg);
  }
  const keepTail=typeof keepTrailingAbove==='function'?keepTrailingAbove:()=>Boolean(keepTrailingAbove);
  const liveTail=typeof thinkingAtTail==='function'?thinkingAtTail:()=>Boolean(thinkingAtTail);
  const out=[];
  let i=0;
  let thinkSeq=0;
  let lastComputer=-1;
  for(let index=0;index<timeline.length;index+=1){
    const calls=timeline[index].calls;
    if(calls&&calls.length&&calls.some(isComputerTraceCall))lastComputer=index;
  }
  while(i<timeline.length){
    const seg=timeline[i];
    const kind=seg.calls&&seg.calls.length?traceSessionKind(seg.calls):null;
    if(kind){
      const merged=kind==='browser'
        ?{browserSession:true,calls:[...seg.calls],history:seg.calls.map(c=>({call:c})),thinkingNow:false,historySig:''}
        :{computerSession:true,calls:[...seg.calls],history:seg.calls.map(c=>({call:c})),thinkingNow:false,historySig:''};
      const interleaved=[];
      let j=i+1;
      while(j<timeline.length){
        const next=timeline[j];
        // A Computer Use session also absorbs the file reads and other calls made between its rounds:
        // the whole task stays in one notification instead of being split into several tool rounds.
        // Browser sessions and independent agent tools (plan/goal/schedule/ask_user/subagent) stay out.
        if(next.calls&&next.calls.length&&(traceSessionKind(next.calls)===kind||(kind==='computer'&&j<=lastComputer&&traceSessionKind(next.calls)!=='browser'&&!next.calls.every(isSessionIndependentCall)))){
          merged.calls.push(...next.calls);
          for(const c of next.calls)merged.history.push({call:c});
          j+=1;
          continue;
        }
        // Keep short text updates visible ABOVE the notification, while tucking intermediate
        // thinking blocks INSIDE its chronological history so they don't clutter the timeline outside.
        if(next.think!==undefined||next.text!==undefined){
          let look=j+1;
          while(look<timeline.length&&(timeline[look].think!==undefined||timeline[look].text!==undefined))look+=1;
          const followedBySame=look<timeline.length&&timeline[look].calls&&timeline[look].calls.length
            &&(traceSessionKind(timeline[look].calls)===kind||(kind==='computer'&&look<=lastComputer&&traceSessionKind(timeline[look].calls)!=='browser'&&!timeline[look].calls.every(isSessionIndependentCall)));
          const trailingAtEnd=keepTail(kind)&&look===timeline.length;
          if(followedBySame||trailingAtEnd){
            for(let k=j;k<look;k+=1){
              const item=timeline[k];
              if(item.think!==undefined&&item.think.trim()){
                merged.history.push({think:item.think,id:(kind==='browser'?'bthink-':'cthink-')+(thinkSeq++),live:false});
              }else if(item.text!==undefined&&item.text.trim()){
                interleaved.push(item);
              }
            }
            if(trailingAtEnd&&liveTail(kind)&&timeline[timeline.length-1].think!==undefined){
              merged.thinkingNow=true;
              const lastEntry=merged.history[merged.history.length-1];
              if(lastEntry&&lastEntry.think!==undefined)lastEntry.live=true;
            }
            j=look;
            continue;
          }
        }
        break;
      }
      merged.historySig=sessionHistorySig(merged.history);
      for(const item of interleaved)out.push(item);
      out.push(merged);
      i=j;
      continue;
    }
    out.push(seg);
    i+=1;
  }
  // Session notifications stay pinned at the end of the reply, one per family, in first-appearance order.
  const sessions=out.filter(segment=>segment.browserSession||segment.computerSession);
  if(sessions.length){
    const kinds=[];
    const byKind=new Map();
    for(const session of sessions){
      const kind=session.browserSession?'browser':'computer';
      if(!byKind.has(kind)){byKind.set(kind,session);kinds.push(kind);continue;}
      const target=byKind.get(kind);
      target.calls.push(...session.calls);
      target.history.push(...session.history);
      if(session.thinkingNow)target.thinkingNow=true;
    }
    const ordered=out.filter(segment=>!segment.browserSession&&!segment.computerSession);
    for(const kind of kinds){
      const session=byKind.get(kind);
      session.historySig=sessionHistorySig(session.history);
      ordered.push(session);
    }
    return ordered;
  }
  return out;
}
function collapseBrowserTimeline(timeline,keepTrailingAbove=false,thinkingAtTail=keepTrailingAbove){
  return collapseToolSessions(timeline,keepTrailingAbove,thinkingAtTail);
}
function recordToolEvent(trace,event,textAt,thinkAt) {
  let call=event.id?trace.find(item=>item.id===event.id):null;
  if(!call&&event.type==='tool_result')call=trace.findLast(item=>item.name===event.name&&!Object.hasOwn(item,'result'));
  if(!call){call={id:event.id||'tool-'+(trace.length+1),name:event.name,args:event.args||{}};if(Number.isFinite(textAt))call.textAt=textAt;if(Number.isFinite(thinkAt))call.thinkAt=thinkAt;trace.push(call);}
  const {type,delta,...fields}=event;
  Object.assign(call,fields);
  if (type === 'tool_draft' && typeof delta === 'string') {
    call.draftChars = (call.draftChars || 0) + delta.length;
    call.draftText = (call.draftText || '') + delta;
  }
  if (type === 'tool_result' && event.ok === true) {
    delete call.draftText;
    delete call.draftChars;
  }
  if(type==='tool'&&!call.status)call.status='running';
  return call;
}

let renderedMessages=new WeakMap(),pendingMessageEntry=null;
function markMessageEntry(message){pendingMessageEntry=message;}
function refreshChatTranslations(){if(!busy){renderedMessages=new WeakMap();renderChat();}}
window.refreshChatTranslations=refreshChatTranslations;
function formatResponseTime(iso){
  if(!iso||typeof iso!=='string')return null;
  const date=new Date(iso);if(Number.isNaN(date.getTime()))return null;
  const locale=window.VALI18n?.locale||undefined;
  return {short:date.toLocaleTimeString(locale,{hour:'2-digit',minute:'2-digit'}),full:date.toLocaleString(locale)};
}
function showResponseModel(row,message){
  let label=row.querySelector(':scope > .response-model');
  if(!label){label=document.createElement('div');label.className='response-model';row.append(label);}
  const id=typeof message.model==='string'?message.model:'',storedName=typeof message.model_name==='string'?message.model_name:'';
  const name=storedName||(id&&(modelNames[id]||id))||uiText('Modelo no registrado');
  label.replaceChildren(document.createTextNode(name));
  const stamp=formatResponseTime(message.generated_at);
  if(stamp){
    const time=document.createElement('time');time.className='response-time';time.dateTime=message.generated_at;time.textContent=stamp.short;time.title=stamp.full;
    label.append(' · ',time);
  }
  label.dataset.model=id;label.dataset.unknown=String(!id&&!storedName);
  label.title=id||uiText('Esta respuesta no guardó qué modelo la generó.');
  label.setAttribute('aria-label',uiText('Modelo que generó la respuesta: ')+name+(stamp?' · '+stamp.short:''));
}
function updateResponsePerformance(generation,timings,live=false){
  if(!timings||typeof timings!=='object')return;
  // Almost everything came from the prompt cache: there is no reading speed to show, say so instead.
  const cachedOnly=!live&&Number.isFinite(timings.cache_n)&&timings.cache_n>0&&Number.isFinite(timings.prompt_n)&&timings.prompt_n<8;
  if(cachedOnly)(generation.performance??={}).prefillCached=true;
  for(const [key,source] of [['decode','predicted_per_second'],['prefill','prompt_per_second']]){
    const value=timings[source];if(typeof value==='number'&&Number.isFinite(value)&&value>0&&value<1e9&&(!live||!generation.exactPerformance?.[key])){(generation.performance??={})[key]=value;if(!live)(generation.exactPerformance??={})[key]=true;}
  }
  if(cachedOnly&&!(timings.prompt_per_second>0)&&!generation.exactPerformance?.prefill&&generation.performance)delete generation.performance.prefill;
  if(live)return;
  // One entry per model round (a turn with tools has several): the engine's own counts and clocks, added up.
  // A provider that reports only a rate gets its time back from that rate; a missing figure stays missing.
  const n=key=>typeof timings[key]==='number'&&Number.isFinite(timings[key])&&timings[key]>=0?timings[key]:null;
  const detail=(generation.detail??={rounds:0,promptNew:0,cached:0,promptMs:0,generated:0,genMs:0});detail.rounds++;
  if(n('prompt_n')!==null)detail.promptNew+=n('prompt_n');
  if(n('cache_n')!==null)detail.cached+=n('cache_n');
  if(n('prompt_ms')!==null)detail.promptMs+=n('prompt_ms');else if(n('prompt_n')&&n('prompt_per_second'))detail.promptMs+=n('prompt_n')/n('prompt_per_second')*1000;
  if(n('predicted_n')!==null)detail.generated+=n('predicted_n');
  if(n('predicted_ms')!==null)detail.genMs+=n('predicted_ms');else if(n('predicted_n')&&n('predicted_per_second'))detail.genMs+=n('predicted_n')/n('predicted_per_second')*1000;
  if(detail.rounds>1){
    if(detail.generated>0&&detail.genMs>0)(generation.performance??={}).decode=Math.round(detail.generated/(detail.genMs/1000)*10)/10;
    if(detail.promptNew>0&&detail.promptMs>0)(generation.performance??={}).prefill=Math.round(detail.promptNew/(detail.promptMs/1000)*10)/10;
  }
}
const FINISH_LABELS={stop:'Terminó por sí mismo',length:'Llegó al límite de salida',tool_calls:'Llamada de herramienta',stopped:'Detenida por ti',error:'Error'};
function formatSeconds(ms){return ms<1000?Math.round(ms)+' ms':(ms/1000).toLocaleString(window.VALI18n?.locale||'es-ES',{maximumFractionDigits:ms<10000?2:1})+' s';}
function responseMetricsDetail(performance){
  const d=performance?.detail;if(!d)return null;
  const locale=window.VALI18n?.locale||'es-ES',count=value=>Math.round(value).toLocaleString(locale),rate=(tokens,ms,exact)=>{if(d.rounds===1&&typeof exact==='number'&&Number.isFinite(exact)&&exact>0&&exact<1e9)return exact.toLocaleString(locale,{maximumFractionDigits:1})+' tok/s';return tokens>0&&ms>0?(tokens/(ms/1000)).toLocaleString(locale,{maximumFractionDigits:1})+' tok/s':null;};
  const rows=[];
  if(d.promptNew>0||d.cached>0)rows.push([uiText('Lectura del prompt'),[count(d.promptNew)+' '+uiText('tokens nuevos'),d.cached>0?count(d.cached)+' '+uiText('en caché'):null,d.promptMs>0?formatSeconds(d.promptMs):null,rate(d.promptNew,d.promptMs,performance?.prefill)].filter(Boolean).join(' · ')]);
  if(d.cached>0&&d.promptNew+d.cached>0)rows.push([uiText('Aciertos caché'),Math.round(100*d.cached/(d.promptNew+d.cached))+' %']);
  if(d.generated>0)rows.push([uiText('Generación'),[count(d.generated)+' tokens',d.genMs>0?formatSeconds(d.genMs):null,rate(d.generated,d.genMs,performance?.decode)].filter(Boolean).join(' · ')]);
  if(Number.isFinite(d.firstMs))rows.push([uiText('Primer token'),formatSeconds(d.firstMs)]);
  if(Number.isFinite(d.totalMs))rows.push([uiText('Total'),formatSeconds(d.totalMs)]);
  if(d.rounds>1)rows.push([uiText('Rondas'),count(d.rounds)]);
  if(d.tools>0)rows.push([uiText('Herramientas'),count(d.tools)]);
  if(d.finish&&FINISH_LABELS[d.finish])rows.push([uiText('Final'),uiText(FINISH_LABELS[d.finish])]);
  if(!rows.length)return null;
  const box=document.createElement('div');box.className='metrics-detail';box.setAttribute('role','tooltip');box.id='metrics-'+Math.random().toString(36).slice(2,9);
  const list=document.createElement('dl');let totalValue=null;
  for(const [label,value] of rows){const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=label;dd.textContent=value;list.append(dt,dd);if(label===uiText('Total'))totalValue=dd;}
  box.append(list);if(totalValue)box._totalValue=totalValue;return box;
}
function showResponseMetrics(row,performance){
  const valid=value=>typeof value==='number'&&Number.isFinite(value)&&value>0&&value<1e9;
  let el=row.querySelector(':scope > .response-metrics');
  const detail=responseMetricsDetail(performance);
  if(!valid(performance?.decode)&&!valid(performance?.prefill)&&!performance?.prefillCached&&!detail){el?.remove();return;}
  if(!el){el=document.createElement('div');el.className='response-metrics';row.append(el);}
  el.hidden=false;
  const locale=window.VALI18n?.locale||'es-ES';
  const decodeText=valid(performance?.decode)?performance.decode.toLocaleString(locale,{minimumFractionDigits:1,maximumFractionDigits:1}):'';
  const prefillText=valid(performance?.prefill)?performance.prefill.toLocaleString(locale,{maximumFractionDigits:performance.prefill<100?1:0}):'';
  const cachedOnly=!prefillText&&Boolean(performance?.prefillCached);
  const liveSig=!detail?(decodeText?'d':'')+(prefillText?'p':cachedOnly?'c':''):'';
  if(!detail&&liveSig&&el._liveSig===liveSig){
    if(decodeText&&el._decodeVal&&el._decodeVal.textContent!==decodeText)el._decodeVal.textContent=decodeText;
    if(prefillText&&el._prefillVal&&el._prefillVal.textContent!==prefillText)el._prefillVal.textContent=prefillText;
    return;
  }
  // A live turn calls this several times a second: only the elapsed Total changes between
  // engine rounds, so update those two text nodes without rebuilding the buttons/detail box.
  const detailSig=detail?JSON.stringify([performance.detail,decodeText,prefillText,cachedOnly,performance.decode??null,performance.prefill??null],(key,value)=>key==='totalMs'?undefined:value):'';
  if(detail&&el._detailSig===detailSig){
    if(Number.isFinite(performance.detail.totalMs)){
      const totalText=formatSeconds(performance.detail.totalMs);
      if(el._totalVal&&el._totalVal.textContent!==totalText)el._totalVal.textContent=totalText;
      if(el._detailTotalVal&&el._detailTotalVal.textContent!==totalText)el._detailTotalVal.textContent=totalText;
    }
    return;
  }
  const wasOpen=Boolean(el.dataset.open==='true');
  el._liveSig=liveSig;el._detailSig=detailSig;el._decodeVal=null;el._prefillVal=null;el._totalVal=null;el._detailTotalVal=null;
  el.replaceChildren();
  if(detail){el.dataset.detail='true';el.setAttribute('aria-describedby',detail.id);}else{delete el.dataset.detail;el.removeAttribute('aria-describedby');}
  el.removeAttribute('tabindex');
  for(const [key,label,text] of [['decode','Generación',decodeText],['prefill','Lectura',prefillText]])if(text){
    const group=document.createElement('span'),small=document.createElement('small'),value=document.createElement('strong'),unit=document.createElement('em');
    small.textContent=uiText(label);value.textContent=text;unit.textContent='tok/s';group.append(small,value,unit);el.append(group);
    if(key==='decode')el._decodeVal=value;else el._prefillVal=value;
  }
  if(cachedOnly){
    const group=document.createElement('span'),small=document.createElement('small'),value=document.createElement('strong');
    small.textContent=uiText('Lectura');value.textContent=uiText('desde caché');group.append(small,value);el.append(group);
  }
  if(detail){
    if(Number.isFinite(performance.detail.totalMs)){
      const group=document.createElement('span'),small=document.createElement('small'),value=document.createElement('strong');
      small.textContent=uiText('Total');value.textContent=formatSeconds(performance.detail.totalMs);group.append(small,value);el.append(group);el._totalVal=value;
    }
    const more=document.createElement('button');more.type='button';more.className='metrics-more';more.textContent=uiText('Detalle');
    more.setAttribute('aria-expanded','false');more.setAttribute('aria-controls',detail.id);
    more.onclick=event=>{event.stopPropagation();const open=el.dataset.open!=='true';closeMetricsDetails();if(open){el.dataset.open='true';more.setAttribute('aria-expanded','true');}};
    el._detailTotalVal=detail._totalValue||null;
    if(wasOpen){el.dataset.open='true';more.setAttribute('aria-expanded','true');}
    el.append(more,detail);
  }
}
function liveResponsePerformance(generation,now=performance.now()){
  if(!generation||(!generation.performance&&!generation.detail))return null;
  // Before the first engine round there are only live rates: keep the original cheap path and
  // do not build the aggregate detail yet (it would otherwise be rebuilt as those rates change).
  if(!generation.detail)return generation.performance;
  const detail=generation.detail;
  return {...(generation.performance||{}),detail:{...detail,
    firstMs:generation.startAt&&generation.firstAt?Math.round(generation.firstAt-generation.startAt):null,
    totalMs:generation.startAt?Math.max(0,Math.round(now-generation.startAt)):null,
    tools:Array.isArray(generation.trace)?generation.trace.length:0}};
}
function showLiveResponseMetrics(generation,row){
  if(!generation||!generation.box)return;
  const snapshot=liveResponsePerformance(generation);
  if(snapshot)showResponseMetrics(row||generation.box,snapshot);
}
function closeMetricsDetails(){for(const open of document.querySelectorAll('.response-metrics[data-open="true"]')){open.dataset.open='false';open.querySelector('.metrics-more')?.setAttribute('aria-expanded','false');}}
document.addEventListener?.('click',event=>{if(!event.target.closest?.('.response-metrics'))closeMetricsDetails();});
document.addEventListener?.('keydown',event=>{if(event.key==='Escape')closeMetricsDetails();});
function messageFileList(message) {
  if(message.role!=='assistant'||!Array.isArray(message.tool_trace))return [];
  const out=[],seen=new Set();
  for(const call of message.tool_trace){
    const name=toolName(call),args=call.args&&typeof call.args==='object'?call.args:{};
    if(!['fs_write','fs_edit','fs_copy','fs_manage'].includes(name))continue;
    if(call.ok===false||['error','blocked','interrupted','missing'].includes(call.status))continue;
    if(!Object.hasOwn(call,'result')&&call.status!=='completed')continue;
    let path='';
    if(name==='fs_copy')path=args.destination||args.destino||args.source||args.desde||'';
    else if(name==='fs_manage'){if(!['move','copy'].includes(String(args.action||'')))continue;path=args.destination||'';}
    else path=args.path||'';
    if(typeof path!=='string'||!path.trim())continue;
    const normalized=path.split(String.fromCharCode(92)).join('/');
    const key=normalized.toLowerCase();if(seen.has(key))continue;seen.add(key);
    const parts=normalized.split('/').filter(Boolean);
    const fallback=name==='fs_write'&&typeof args.content==='string'&&args.content.length<=1024*1024?args.content:'';out.push({path,name:parts.at(-1)||path,folder:parts.slice(-2,-1)[0]||'',text:fallback});
    if(out.length>=8)break;
  }
  return out;
}
function renderMessageFiles(row,message) {
  const files=messageFileList(message);
  let box=row.querySelector(':scope > .message-files');
  if(!files.length){box?.remove();return;}
  const signature=files.map(file=>file.path).join('|');
  if(box&&box.dataset.signature===signature)return;
  if(!box){
    box=document.createElement('div');box.className='message-files';box.setAttribute('aria-label',uiText('Archivos creados o editados'));
    // After the answer: the last bubble (updates between tool groups are bubbles too), else the last tool group.
    const anchor=[...row.querySelectorAll(':scope > .bubble:not(.tool-update)')].at(-1)||[...row.querySelectorAll(':scope > .tool-trace, :scope > .bubble')].at(-1)||row.querySelector(':scope > details.think');
    if(anchor)anchor.after(box);else row.append(box);
  }
  box.dataset.signature=signature;box.replaceChildren();
  for(const file of files){
    const chip=document.createElement('button');chip.type='button';chip.className='file-chip';
    chip.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3h8l4 4v14H6V3Zm8 0v5h4M9 13h6M9 17h4"/></svg>';
    const text=document.createElement('span');text.className='file-chip-text';
    const name=document.createElement('strong');name.textContent=file.name;
    const folder=document.createElement('small');folder.textContent=file.folder||uiText('archivo');
    text.append(name,folder);chip.append(text);
    chip.setAttribute('aria-label',uiText('Abrir')+' '+file.name);
    chip.onclick=()=>openFileAttachment(file);
    box.append(chip);
  }
}
async function openFileAttachment(file) {
  if(!activeChatId()){note(uiText('Abre la conversación del archivo.'));return;}
  try{
    const data=await requestJSON('/api/v1/files/read',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({conversation_id:activeChatId(),path:file.path})});
    const extension=(file.name.split('.').pop()||'').toLowerCase();
    openViewer(extension,data.text);
  }catch(error){if(file.text){const extension=(file.name.split('.').pop()||'').toLowerCase();openViewer(extension,file.text);}else note(error.message);}
}
let composerMoveAnimation=null;
let stripMoveAnimations=[];
function motionDurationMs(){
  if(matchMedia('(prefers-reduced-motion: reduce)').matches)return 0;
  const raw=parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--motion-duration'));
  return Number.isFinite(raw)?Math.max(0,raw):620;
}
function cancelStripAnimations(){
  for(const anim of stripMoveAnimations)try{anim.cancel();}catch{}
  stripMoveAnimations=[];
}
function snapSegmentedPills(root=document){
  const pills=root?.querySelectorAll?.('#agentModeSegments > .seg-pill');
  if(!pills?.length)return;
  for(const pill of pills)pill.classList.add('seg-instant');
  const raf=typeof requestAnimationFrame==='function'?requestAnimationFrame:fn=>fn();
  raf(()=>raf(()=>{for(const pill of pills)pill.classList.remove('seg-instant');}));
}
function animateFlipNodes(targets,boxDelta=0,duration=motionDurationMs(),dockChanged=false){
  cancelStripAnimations();
  if(!duration)return;
  const z=window.__valCssZoom||1;
  const easing='cubic-bezier(.22,1,.36,1)';
  for(const {el,from} of targets){
    if(!el||!el.animate||!from||!el.getClientRects().length)continue;
    let frames;
    if(dockChanged){
      // Switch top <-> left purely within the target lane behind .compose-surface so pills never cross the composer box.
      const toLeft=el.closest?.('#chatwrap')?.dataset.stripDocked==='left';
      frames=[{opacity:0,transform:toLeft?'translate3d(-10px,8px,0)':'translate3d(0,6px,0)'},{opacity:1,transform:'translate3d(0,0,0)'}];
    }else{
      const to=el.getBoundingClientRect();
      const dx=(from.left-to.left)/z, dy=((from.top-to.top)/z)-boxDelta;
      if(Math.abs(dx)<1&&Math.abs(dy)<1)continue;
      frames=[{transform:`translate3d(${dx}px,${dy}px,0)`},{transform:'translate3d(0,0,0)'}];
    }
    const anim=el.animate(frames,{duration,easing});
    anim.onfinish=()=>{stripMoveAnimations=stripMoveAnimations.filter(item=>item!==anim);};
    stripMoveAnimations.push(anim);
  }
}
function syncProjectStripDock(animate=false){
  const wrap=$('#chatwrap');if(!wrap)return;
  const prevDock=wrap.dataset.stripDocked||'top';
  const nextDock=(wrap.dataset.empty==='false'&&wrap.clientWidth>=720)?'left':'top';
  if(wrap.dataset.stripDocked===nextDock)return;
  const targets=animate?['#projectBtn','#agentModeSegments','#activityChip'].map(sel=>{
    const el=document.querySelector(sel);
    return el&&!el.hidden&&el.getClientRects().length?{el,from:el.getBoundingClientRect()}:null;
  }).filter(Boolean):[];
  wrap.dataset.stripDocked=nextDock;
  snapSegmentedPills(wrap);
  if(animate&&targets.length)animateFlipNodes(targets,0,motionDurationMs(),prevDock!==nextDock);
}
function updateComposerMetrics(){
  if(document.body.classList.contains('browser-animating')||document.body.classList.contains('sidebar-resizing'))return;
  const box=$('#composerBox'),wrap=$('#chatwrap');if(!box||!wrap)return;
  const hadDock=!!wrap.dataset.stripDocked;
  syncProjectStripDock(hadDock&&wrap.dataset.empty==='false');
  const z=window.__valCssZoom||1;
  const boxRect=box.getBoundingClientRect();
  const surface=box.querySelector('.compose-surface');
  const strip=box.querySelector('.project-strip');
  const queued=document.getElementById('queuedMessage');
  const promptStrip=document.getElementById('modelPromptStrip');
  const candidates=[surface];
  if(queued&&!queued.hidden)candidates.push(queued);
  if(promptStrip&&!promptStrip.hidden)candidates.push(promptStrip);
  if(wrap.dataset.stripDocked!=='left'&&strip)candidates.push(strip);
  let topEdge=boxRect.top;
  const tops=candidates.filter(Boolean).map(el=>el.getBoundingClientRect().top).filter(v=>Number.isFinite(v)&&v>0);
  if(tops.length)topEdge=Math.min(...tops);
  const boxHeight=Math.max(0,Math.round((boxRect.bottom-topEdge)/z));
  wrap.style.setProperty('--composer-height',box.offsetHeight+'px');
  wrap.style.setProperty('--composer-box-height',boxHeight+'px');
  if(surface){
    const sRect=surface.getBoundingClientRect();
    wrap.style.setProperty('--strip-bottom',Math.max(0,Math.round((boxRect.bottom-sRect.bottom)/z))+'px');
  }
}
function updateComposerPosition(empty){
  const wrap=$('#chatwrap'), box=$('#composerBox'), next=String(empty);
  if(wrap.dataset.empty===next){syncProjectStripDock(false);return;}
  const prevDock=wrap.dataset.stripDocked||'top';
  const nextDock=(next==='false'&&wrap.clientWidth>=720)?'left':'top';
  const dockChanged=prevDock!==nextDock;
  const z=window.__valCssZoom||1;
  const from=box.getBoundingClientRect();
  const stripTargets=['#projectBtn','#agentModeSegments','#activityChip'].map(sel=>{
    const el=document.querySelector(sel);
    return el&&!el.hidden&&el.getClientRects().length?{el,from:el.getBoundingClientRect()}:null;
  }).filter(Boolean);
  composerMoveAnimation?.cancel();
  cancelStripAnimations();
  wrap.dataset.empty=next;
  wrap.dataset.stripDocked=nextDock;
  if(dockChanged)snapSegmentedPills(wrap);
  updateComposerMetrics();
  const to=box.getBoundingClientRect(), delta=(from.top-to.top)/z;
  const duration=motionDurationMs();
  if(duration>0){
    if(Math.abs(delta)>1 && box.animate){
      composerMoveAnimation=box.animate([{transform:`translate3d(0,${delta}px,0)`},{transform:'translate3d(0,0,0)'}],{duration,easing:'cubic-bezier(.22,1,.36,1)'});
      composerMoveAnimation.onfinish=()=>{composerMoveAnimation=null;};
    }
    animateFlipNodes(stripTargets,delta,duration,dockChanged);
  }
}
(function reserveComposerSpace(){
  const box=$('#composerBox'),wrap=$('#chatwrap');
  updateComposerMetrics();
  if(window.ResizeObserver){const ro=new ResizeObserver(updateComposerMetrics);ro.observe(box);ro.observe(wrap);}
  else addEventListener('resize',updateComposerMetrics);
  addEventListener('val:browser-dock-settled',updateComposerMetrics);
  addEventListener('val:sidebar-resize-settled',updateComposerMetrics);
})();
function renderChat(skipIndex=-1) {
  syncContextMeter();
  updateComposerPosition(!messages.length);
  const enteredMessage=pendingMessageEntry;pendingMessageEntry=null;
  const chat=$('#chat'),views=new Map(),traceGroups=new Map(),thinkOpen=new Map();
  for(const row of chat.querySelectorAll('.msg[data-index]')){
    const th=row.querySelector(':scope > details.think');if(th?.open)thinkOpen.set(row.dataset.index,true);
    const grp=row.querySelector('.tool-trace-group');if(grp?.open)traceGroups.set(row.dataset.index,true);
    for(const card of row.querySelectorAll('details.tool[open]'))views.set(row.dataset.index+':'+card.dataset.traceId,{sent:!!card.querySelector('.model-result[open]'),scroll:[...card.querySelectorAll('pre')].map(pre=>pre.scrollTop)});
  }
  if(!messages.length){renderWelcome();window.refreshChatFind?.();return;}
  let position = 0;
  messages.forEach((message,index)=>{
    if(index===skipIndex)return;
    const row=renderedMessages.get(message)||document.createElement('div');
    const cached=renderedMessages.has(message);
    row.className='msg '+(message.compacted?'compacted':message.role==='user'?'user':'assistant');row.dataset.index=index;
    if(!cached){
    if(message.compacted){
      const card=document.createElement('details');card.className='compact-card';
      const summary=document.createElement('summary');
      const info=message.compacted;
      summary.textContent=uiText('Contexto comprimido')+' · '+(info.compressed_count||0)+' '+uiText('mensajes')+' · '+uiText(info.method_label||info.method||'API');
      const body=document.createElement('div');body.className='compact-body bubble';
      renderRich(body,String(message.content||''));
      card.append(summary,body);row.append(card);
    }else{
    if(message.role==='assistant') {
      // the first round's thinking on top; later rounds' thinking shows after the tools before it (renderToolTimeline)
      const layout=thinkingLayout(String(message.content||''),message.tool_trace,message.reasoning_content||'');
      const top=layout.top;
      // A Computer Use reply keeps its first thinking inside the single Computer Use notification.
      const topInComputer=Boolean(top&&topReasoningInComputerSession(layout));
      if(top&&!topInComputer)row.append(thinkBlock(top));
    }
    // An assistant reply shows its updates between its tool groups; the bubble keeps what came after the last.
    const textContent=message.role==='assistant'?renderToolTimeline(row,String(message.content||''),message.tool_trace,message.reasoning_content||''):String(message.content||'');
    if(message.role==='user'||textContent.trim()){
      const bubble=document.createElement('div');bubble.className='bubble';
      if(message.role==='user'){
        const imgs=(message.images||[]).map(img=>({name:img?.name||'',src:img?.url||img?.data||''})).filter(img=>typeof img.src==='string'&&/^data:image\/(png|jpeg|webp);base64,/i.test(img.src));
        const text=displayUserText(message);
        const fileFiles=userMessageRawText(message).split('\n\n[Adjuntos]\n')[1];
        const docNames=fileFiles?[...fileFiles.matchAll(/^--- (.+) ---$/gm)].map(m=>m[1]):[];
        const fallbackImgNames=imgs.length?[]:(message.images||[]).map(i=>i.name).filter(Boolean);
        const names=[...docNames,...fallbackImgNames].join(', ');
        if(text||names){
          const bodyText=document.createElement('div');
          bodyText.textContent=text+(names?(text?'\n':'')+'📎 '+names:'');
          bubble.append(bodyText);
        }
        if(imgs.length){
          const strip=document.createElement('div');strip.className='user-images';
          for(const img of imgs){
            const pic=document.createElement('img');pic.className='user-img-thumb';pic.src=img.src;pic.alt=img.name;pic.title=img.name;pic.loading='lazy';
            strip.append(pic);
          }
          bubble.append(strip);
        }
      }else renderRich(bubble,textContent);
      row.append(bubble);
    }
    if(message.status){const state=document.createElement('div');state.className='response-state'+(message.status==='error'?' err':'');state.textContent=message.status==='stopped'?uiText('Respuesta detenida.'):message.error||uiText('No se pudo completar la respuesta.');row.append(state);}
    }
    renderedMessages.set(message,row);
    }
    if(message.role==='assistant'&&!message.compacted){
      renderMessageFiles(row,message);
      if(!cached){showResponseMetrics(row,message.performance);showResponseModel(row,message);}
    }
    const actionsSig=[index,messages.length,busy,engineBusy,Boolean(message.content),message.variants?.length||0,message.variantIndex??-1].join('|');
    if(!message.compacted&&row._actionsSig!==actionsSig){
      row.querySelector(':scope > .message-actions')?.remove();
      messageActions(row,message,index);
      row._actionsSig=actionsSig;
    }
    const current = chat.childNodes[position++];
    if (current !== row) chat.insertBefore(row, current || null);
    if(!cached && message===enteredMessage)window.VALMotion?.enter(row,{y:12,base:420,bounce:.2});
    const th=row.querySelector(':scope > details.think');if(th&&thinkOpen.get(String(index)))th.open=true;
    const grp=row.querySelector('.tool-trace-group');if(grp&&traceGroups.get(String(index)))grp.open=true;
    for(const card of row.querySelectorAll('details.tool')){const view=views.get(index+':'+card.dataset.traceId);if(view){card.open=true;const sent=card.querySelector('.model-result');if(sent)sent.open=view.sent;card.querySelectorAll('pre').forEach((pre,i)=>pre.scrollTop=view.scroll[i]||0);}}
  });
  while (chat.childNodes.length > position) chat.lastChild.remove();
  // Earlier replies keep their drawn rows: a draft banner there is checked again, since a later reply may
  // have saved that file since.
  for(const banner of chat.querySelectorAll('.draft-recovery-banner')){const section=banner.closest('.tool-trace');if(section?._trace)updateToolTrace(section,section._trace,section._full);}
  scrollDown();
  syncFollowButton();
  syncTurnNav();
  window.refreshChatFind?.();
}
function turnNodes(){return [...chatView.querySelectorAll(':scope > .msg.user')];}
function currentTurnIndex(nodes){
  if(!nodes.length)return 0;
  const top=chatView.scrollTop+32;let index=0;
  for(let i=0;i<nodes.length;i++){if(nodes[i].offsetTop<=top)index=i;else break;}
  return index;
}
function syncTurnNav(){
  const nav=$('#turnNav');if(!nav)return;
  const nodes=turnNodes();
  if(nodes.length<2){nav.hidden=true;return;}
  nav.hidden=false;
  const idx=currentTurnIndex(nodes);
  $('#turnPos').textContent=(idx+1)+' / '+nodes.length;
  $('#turnPrev').disabled=idx<=0;
  $('#turnNext').disabled=idx>=nodes.length-1;
}
function jumpTurn(step){
  const nodes=turnNodes();if(nodes.length<2)return;
  const target=Math.max(0,Math.min(nodes.length-1,currentTurnIndex(nodes)+step));
  setFollow(false);
  nodes[target].scrollIntoView({behavior:'smooth',block:'start'});
  $('#turnPos').textContent=(target+1)+' / '+nodes.length;
  $('#turnPrev').disabled=target<=0;
  $('#turnNext').disabled=target>=nodes.length-1;
}
function addAssistantBox() {
  const row=document.createElement('div');row.className='msg assistant';
  row.innerHTML='<details class="think" hidden><summary>Razonamiento</summary><div class="think-body"></div></details><div class="bubble"></div><div class="response-metrics" hidden><span><small></small><strong class="rm-decode">—</strong><em>tok/s</em></span><span><small></small><strong class="rm-prefill">—</strong><em>tok/s</em></span></div>';
  const thinkSummary=row.querySelector('.think summary');if(thinkSummary)thinkSummary.textContent=uiText('Pensamiento');$('#chat').append(row);scrollDown();
  window.VALMotion?.enter(row,{y:10,base:380,bounce:.2});
  return row;
}
let editingMessageIndex=null;
function openMessageEditor(index) {
  if(busy||engineBusy||messages[index]?.role!=='user')return;
  editingMessageIndex=index;$('#editMessageInput').value=displayUserText(messages[index]);$('#editMessageDialog').showModal();$('#editMessageInput').focus();
}
$('#cancelMessageEdit').onclick=$('#closeMessageEdit').onclick=()=>$('#editMessageDialog').close();
$('#saveMessageEdit').onclick=()=>{
  const index=editingMessageIndex,text=$('#editMessageInput').value.trim();
  if(busy||engineBusy||index===null)return;
  if(!text){$('#editMessageInput').focus();return;}
  if(!requireModelForChat())return;
  const original=messages[index],rawOriginal=userMessageRawText(original),suffix=rawOriginal.includes('\n\n[Adjuntos]\n')?'\n\n[Adjuntos]\n'+rawOriginal.split('\n\n[Adjuntos]\n').slice(1).join('\n\n[Adjuntos]\n'):'';
  messages=JSON.parse(JSON.stringify(messages.slice(0,index)));
  const edited={role:'user',content:text+suffix,...(original.images?{images:structuredClone(original.images)}:{})};
  messages.push(edited);if(typeof markMessageEntry==='function')markMessageEntry(edited);currentId=null;
  $('#editMessageDialog').close();persistConv();const branch=convs.find(c=>c.id===currentId);if(branch){branch.title+=' · '+uiText('edición');saveConvsLS();renderConvs();}
  setFollow(true);generateResponse();
};

function dismissToast() {
  clearTimeout(toastTimer);
  const toast=$("#toast");
  if(toast.hidden||toast.dataset.motionClosing==='true')return;
  if(window.VALMotion?.toastOut)window.VALMotion.toastOut(toast,()=>{toast.hidden=true;});
  else toast.hidden=true;
}
$("#dismissToast").onclick = dismissToast;
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && !$("#toast").hidden && !chatControlsOpen() && !helpAnchor && !window.VALWindows?.isOpen('settings') && !document.querySelector('dialog[open]')) {
    event.preventDefault(); event.stopImmediatePropagation(); dismissToast();
  }
}, true);
function note(text) {
  const toast=$("#toast");
  $("#toastText").textContent = uiText(text); toast.hidden = false;
  window.VALMotion?.toastIn?.(toast);
  clearTimeout(toastTimer); toastTimer = setTimeout(dismissToast, 6500);
}
