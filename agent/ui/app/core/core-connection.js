(()=>{
  const base=window.VALDesktop?.isDesktop?'http://127.0.0.1:19380':'';
  window.VAL_CORE_BASE=base;
  if(!base)return;
  const nativeFetch=window.fetch.bind(window);
  window.fetch=(input,init)=>{if(typeof input==='string'&&input.startsWith('/'))input=base+input;return nativeFetch(input,init);};
  const nativeBeacon=navigator.sendBeacon.bind(navigator);
  navigator.sendBeacon=(url,data)=>{if(typeof url==='string'&&url.startsWith('/'))url=base+url;return nativeBeacon(url,data);};
})();
async function waitForCore(){
  for(let attempt=0;attempt<120;attempt++){
    try{const response=await fetch('/api/harness/state',{cache:'no-store',signal:AbortSignal.timeout(2500)});if(response.ok)return true;}catch{}
    await new Promise(resolve=>setTimeout(resolve,500));
  }
  return false;
}
// Interface fixes published through the signed minor-updates channel: a stylesheet and a script
// served by the core (empty when no update is applied), loaded on top of the bundled interface.
function loadUiPatch(force=false){
  const stamp=Date.now();
  const cssReq=(loadUiPatch.cssRequest=(loadUiPatch.cssRequest||0)+1);
  fetch('/assets/ui-patch.css?t='+stamp,{cache:'no-store'}).then(response=>response.ok?response.text():'').then(css=>{
    if(cssReq!==loadUiPatch.cssRequest)return;
    let style=document.getElementById('uiPatchCss');
    if(!css.trim()){if(style)style.remove();return;}
    if(!style||style.tagName!=='STYLE'){
      if(style)style.remove();
      style=document.createElement('style');style.id='uiPatchCss';document.head.append(style);
    }
    style.textContent=css;
  }).catch(()=>{});
  const existing=document.getElementById('uiPatchJs');
  if(existing&&!force)return;
  const request=(loadUiPatch.request=(loadUiPatch.request||0)+1);
  fetch('/assets/ui-patch.js?t='+stamp,{cache:'no-store'}).then(response=>response.ok?response.text():'').then(code=>{
    if(request!==loadUiPatch.request)return;            // only the latest request may touch the patch
    const current=document.getElementById('uiPatchJs');
    if(!code.trim()){if(force&&current)current.remove();return;}
    if(current&&!force)return;
    if(current)current.remove();
    const script=document.createElement('script');script.id='uiPatchJs';script.textContent=code;document.body.append(script);
  }).catch(()=>{});
}
// Every notification card (V-Agent update, maintainer notices, engine updates) lives in one column at the top
// right, under the header, in a fixed order (CSS `order`): nothing follows the composer up to mid-screen.
function notificationDock(){
  if(typeof document==='undefined')return null;
  let dock=typeof document.getElementById==='function'?document.getElementById('notificationDock'):null;
  if(!dock){
    dock=document.createElement('div');dock.id='notificationDock';dock.className='notification-dock';
    document.body.append(dock);
  }
  return dock;
}
// The release notes as the notes window draws them: Markdown, without GitHub's <details> wrappers.
// The renderer (chat/markdown.js mdHTML) lives in the app's own scope and is handed over by watchAutomaticUpdates.
let notesMarkdown=null;
function releaseNotesHTML(notes){
  const text=String(notes||'').replace(/<\/?(?:details|summary)\b[^>]*>/gi,'').replace(/\n{3,}/g,'\n\n').replace(/<(https?:\/\/[^<>\s]+)>/g,'[$1]($1)');
  if(typeof notesMarkdown==='function')return notesMarkdown(text);
  const div=document.createElement('div');div.textContent=text;return div.innerHTML;
}
// "Release notes" unfolds a panel inside the notification itself (it slides open; no separate window).
// `load` returns the notes (or a promise of them); `id` keeps it open when the card is drawn again.
const openNoteDrawers=new Set();
function setNotesDrawer(card,button,{id='',load=()=>'',open,translate=text=>text}={}){
  let drawer=card.querySelector(':scope > .update-card-drawer');
  const next=open===undefined?!(drawer&&drawer.dataset.open==='true'):Boolean(open);
  button.setAttribute('aria-expanded',String(next));
  button.textContent=translate(next?'Ocultar notas':'Notas de versión');
  if(id){if(next)openNoteDrawers.add(id);else openNoteDrawers.delete(id);}
  if(!next){
    if(drawer){
      drawer.dataset.open='false';
      // After it slides shut it leaves the layout, so the card is exactly as tall as before it opened.
      const duration=parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--motion-duration'))||620;
      clearTimeout(drawer._hideTimer);
      drawer._hideTimer=setTimeout(()=>{if(drawer.dataset.open==='false')drawer.hidden=true;},matchMedia('(prefers-reduced-motion: reduce)').matches?0:duration*.45+40);
    }
    return;
  }
  if(!drawer){
    drawer=document.createElement('div');drawer.className='update-card-drawer';drawer.dataset.open='false';
    const inner=document.createElement('div');inner.className='update-card-drawer-inner';
    const body=document.createElement('div');body.className='release-notes-content md';body.tabIndex=0;
    inner.append(body);drawer.append(inner);card.append(drawer);
    button.setAttribute('aria-controls',body.id='notes-'+Math.random().toString(36).slice(2));
  }
  clearTimeout(drawer._hideTimer);drawer.hidden=false;
  const body=drawer.querySelector('.release-notes-content');
  if(drawer.dataset.notes===undefined)body.textContent=translate('Cargando notas…');
  // Next frame, so the closed state is painted first and the opening slides.
  requestAnimationFrame(()=>requestAnimationFrame(()=>{if(!drawer.hidden)drawer.dataset.open='true';}));
  Promise.resolve().then(load).then(notes=>{
    notes=String(notes||'').trim();
    if(drawer.dataset.notes===notes)return;
    drawer.dataset.notes=notes;
    if(notes)body.innerHTML=releaseNotesHTML(notes);else body.textContent=translate('Esta versión no tiene notas.');
  }).catch(()=>{body.textContent=translate('No se pudieron cargar las notas.');});
}
// V-Agent applies signed minor updates by itself shortly after starting (see desktop_runtime): when one
// lands while the window is open, its interface patch is loaded at once; a downloaded installer is announced.
async function watchAutomaticUpdates({requestJSON,uiText,uiDecimal,note,setDrawer,selectSettingsCategory,showReleaseNotes,markdown}){
  if(typeof markdown==='function')notesMarkdown=markdown;
  const DISMISS_KEY='valDismissedAppUpdate';
  const readDismissed=()=>{try{return typeof localStorage!=='undefined'?(localStorage.getItem(DISMISS_KEY)||''):'';}catch{return '';}};
  const writeDismissed=v=>{try{if(typeof localStorage!=='undefined')localStorage.setItem(DISMISS_KEY,v);}catch{}};
  let start=null,dismissed=readDismissed(),delay=1500,lastApp=null,lastMinor=null,pollTimer=0,pollWake=null;
  const wakePoll=(nextDelay=600)=>{delay=nextDelay;if(pollWake){clearTimeout(pollTimer);const fn=pollWake;pollWake=null;fn();}};
  const compactNotes=(notes,limit=160)=>{
    const clean=String(notes||'').replace(/\[([^\]]+)\]\([^)]+\)/g,'$1').replace(/^\s*(?:#{1,6}\s*|[-*+]\s+|\d+\.\s+)/gm,'').replace(/[`*_>~]+/g,'').replace(/\s+/g,' ').trim();
    return !clean?'':clean.length<=limit?clean:clean.slice(0,limit-1).trimEnd()+'…';
  };
  const notice=document.createElement('aside');notice.id='appUpdateNotice';notice.className='update-card';notice.hidden=true;notice.setAttribute('role','status');
  const head=document.createElement('div');head.className='update-card-head';
  const icon=document.createElement('span');icon.className='update-card-icon';icon.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12m-4-4 4 4 4-4M5 21h14"/></svg>';
  const headText=document.createElement('div');headText.className='update-card-text';
  const title=document.createElement('strong'),detail=document.createElement('span');
  headText.append(title,detail);head.append(icon,headText);
  const actions=document.createElement('div');actions.className='update-actions';
  const open=document.createElement('button'),close=document.createElement('button'),notesEl=document.createElement('p'),notesBtn=document.createElement('button'),downloadBtn=document.createElement('button'),laterBtn=document.createElement('button');
  // What only the notice could show before had to be found in Settings: the progress, a failed download
  // and, once the installer is verified, the button that installs it.
  const progressBox=document.createElement('div'),progressBar=document.createElement('progress'),errorEl=document.createElement('p'),installBtn=document.createElement('button');
  progressBox.className='update-progress';progressBox.hidden=true;progressBar.max=100;progressBox.append(progressBar);
  errorEl.className='update-card-error';errorEl.hidden=true;
  installBtn.type='button';installBtn.className='update-install';installBtn.hidden=true;
  installBtn.onclick=()=>{installBtn.disabled=true;document.dispatchEvent(new CustomEvent('v-agent-app-install'));setTimeout(()=>{installBtn.disabled=false;},4000);};
  notesEl.className='update-card-notes';notesEl.hidden=true;
  notesBtn.type='button';notesBtn.className='update-notes-btn';notesBtn.hidden=true;
  downloadBtn.type='button';downloadBtn.className='update-install';downloadBtn.hidden=true;
  laterBtn.type='button';laterBtn.className='update-notes-btn';laterBtn.hidden=true;
  open.type='button';open.className='update-notes-btn';close.type='button';close.className='update-card-close';close.textContent='×';
  actions.append(notesBtn,laterBtn,open,downloadBtn,installBtn);
  const openReleaseDialog=payload=>{
    if(typeof showReleaseNotes==='function')showReleaseNotes(payload);
    else if(typeof CustomEvent==='function')document.dispatchEvent(new CustomEvent('v-agent-show-notes',{detail:payload}));
  };
  const openSettings=()=>{setDrawer(true);selectSettingsCategory('general');document.getElementById('appUpdateBox')?.scrollIntoView({block:'nearest'});};
  const dismissNotice=()=>{dismissed=notice.dataset.version||'';writeDismissed(dismissed);notice.hidden=true;};
  open.onclick=openSettings;
  close.onclick=dismissNotice;
  laterBtn.onclick=dismissNotice;
  downloadBtn.onclick=async()=>{
    downloadBtn.disabled=true;
    try{
      const updated=await requestJSON('/api/harness/app-update',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'download',language:typeof window!=='undefined'?(window.VALI18n?.language||'en'):'en'})});
      lastApp=updated;wakePoll(600);
      document.dispatchEvent(new CustomEvent('v-agent-app-update',{detail:updated}));
      renderNotice();
    }catch(error){note(uiText(error?.message||String(error)));downloadBtn.disabled=false;}
  };
  // The notes unfold inside this notice; a different release closes what was open for the previous one.
  const showNotesFor=(id,load)=>{
    if(notice.dataset.notesId!==id){
      if(notice.dataset.notesId&&typeof notice.querySelector==='function'){notice.querySelector(':scope > .update-card-drawer')?.remove();notesBtn.setAttribute('aria-expanded','false');notesBtn.textContent=uiText('Notas de versión');}
      notice.dataset.notesId=id;
    }
    notesBtn.onclick=()=>setNotesDrawer(notice,notesBtn,{id,load,translate:uiText});
  };
  const renderNotice=()=>{
    close.setAttribute('aria-label',uiText('Descartar aviso'));
    open.textContent=uiText('Ver actualización');
    notesBtn.textContent=uiText(notesBtn.getAttribute?.('aria-expanded')==='true'?'Ocultar notas':'Notas de versión');
    laterBtn.textContent=uiText('Más tarde');
    installBtn.textContent=uiText('Instalar y reiniciar');
    const u=lastApp,version=u?.available?.version||'';
    // Settings is reachable from anywhere: the badge stays while an update waits, even after "Later".
    if(typeof markUpdateBadge==='function')markUpdateBadge('app',Boolean(version));
    notice.classList?.toggle('update-card-major',Boolean(version));
    if(version&&dismissed!==version){
      title.textContent=uiText('Nueva versión de V-Agent disponible');
      const downloading=Boolean(u.busy&&u.progress?.total&&!u.ready);
      const percent=downloading?Math.min(100,Math.round(u.progress.received/u.progress.total*100)):0;
      const mbText=downloading?' ('+uiDecimal(u.progress.received/1048576,1)+' / '+uiDecimal(u.progress.total/1048576,1)+' MB)':'';detail.textContent=(u.version?u.version+' → ':'')+version+(u.ready?' · '+uiText('Actualización descargada y verificada.'):downloading?' · '+uiText('Descargando')+' '+percent+' %'+mbText:'');
      progressBox.hidden=!downloading;progressBar.value=percent;
      errorEl.textContent=u.error&&!downloading?uiText(u.error):'';errorEl.hidden=!errorEl.textContent;
      installBtn.hidden=!u.ready;
      const fullNotes=String(u.available?.notes||'').trim();
      const snippet=compactNotes(fullNotes);
      notesEl.textContent=snippet;notesEl.hidden=!snippet;
      notesBtn.hidden=!fullNotes&&!u.available?.release_url;
      const releaseUrl=u.available?.release_url||u.available?.url||'';
      showNotesFor('app:'+version,()=>fullNotes||(releaseUrl?'['+releaseUrl+']('+releaseUrl+')':''));
      downloadBtn.textContent=uiText('Descargar versión')+' '+version;
      // A check is "busy" too: only a real download (with bytes coming in) hides the button.
      downloadBtn.hidden=Boolean(u.ready||downloading);
      downloadBtn.disabled=Boolean(downloading);
      if(u.error&&!u.ready&&!u.busy)downloadBtn.textContent=uiText('Reintentar descarga');
      laterBtn.hidden=false;
      notice.hidden=false;notice.dataset.version=version;
      return;
    }
    const m=lastMinor;
    if(m&&dismissed!==('minor:'+m.revision)){
      const tag=(m.version?m.version+' ':'')+'C'+m.revision;
      title.textContent=uiText('Actualización menor aplicada');
      detail.textContent=tag+(m.restart?' · '+uiText('Se aplicarán al reiniciar V-Agent.'):'');
      const fullNotes=String(m.notes||'').trim();
      const snippet=compactNotes(fullNotes);
      notesEl.textContent=snippet;notesEl.hidden=!snippet;
      notesBtn.hidden=!fullNotes;
      showNotesFor('minor:'+m.revision,()=>fullNotes);
      downloadBtn.hidden=true;laterBtn.hidden=false;installBtn.hidden=true;progressBox.hidden=true;errorEl.hidden=true;
      notice.hidden=false;notice.dataset.version='minor:'+m.revision;
      return;
    }
    notice.hidden=true;
  };
  renderNotice();
  notice.append(close,head,progressBox,notesEl,errorEl,actions);(typeof notificationDock==='function'&&notificationDock()||document.body).append(notice);
  if(typeof document!=='undefined'&&typeof document.addEventListener==='function')document.addEventListener('v-agent-app-state',event=>{if(!event.detail)return;lastApp=event.detail;renderNotice();if(lastApp.busy)wakePoll(800);});if(typeof window!=='undefined'){window.VALI18n?.onChange?.(renderNotice);window.VALI18n?.observe?.(notice);}
  for(;;){
    await new Promise(resolve=>{pollWake=resolve;pollTimer=setTimeout(()=>{pollWake=null;resolve();},delay);});
    try{
      const [componentResult,appResult]=await Promise.allSettled([requestJSON('/api/harness/components'),requestJSON('/api/harness/app-update')]);
      const c=componentResult.status==='fulfilled'?componentResult.value:null;
      const u=appResult.status==='fulfilled'?appResult.value:null;
      if(!u){delay=60000;continue;}
      lastApp=u;
      if(c){
        if(start===null)start=c.revision||0;
        if((c.revision||0)>start){
          start=c.revision;loadUiPatch(true);
          const version=u.version||'';
          const tag=(version?version+' ':'')+'C'+c.revision;
          const snippet=compactNotes(c.notes||'');
          lastMinor={revision:c.revision,version,notes:c.notes||'',restart:!!c.restart_needed};
          note(uiText('Actualización menor aplicada')+': '+tag+(snippet?' — '+snippet:''));
        }
        document.dispatchEvent(new CustomEvent('v-agent-components-update',{detail:c}));
      }
      document.dispatchEvent(new CustomEvent('v-agent-app-update',{detail:u}));
      renderNotice();
      delay=u.busy?800:(c?.busy||(c&&!c.checked_at)||!u.checked_at||(c&&c.error&&!c.revision))?3000:60000;
    }catch{delay=60000;}
  }
}

// The maintainer's signed notices (notifications.py): what applies to this version and was not dismissed yet,
// as cards in the bottom-right stack. Their texts come from the signed file, in the language it was written in.
async function watchNotices({requestJSON,uiText,note}){
  const KEY='valDismissedNotices';
  const read=()=>{try{return JSON.parse((typeof localStorage!=='undefined'&&localStorage.getItem(KEY))||'[]');}catch{return [];}};
  const write=list=>{try{if(typeof localStorage!=='undefined')localStorage.setItem(KEY,JSON.stringify(list.slice(-200)));}catch{}};
  const stored=read();
  let dismissed=new Set(Array.isArray(stored)?stored:[]),last=null;
  const stack=document.createElement('div');stack.id='noticeStack';stack.className='update-stack';stack.hidden=true;(typeof notificationDock==='function'&&notificationDock()||document.body).append(stack);
  const cards=new Map();
  const inLanguage=map=>map?.[window.VALI18n?.language]||map?.en||map?.es||Object.values(map||{})[0]||'';
  const remove=id=>{cards.get(id)?.remove();cards.delete(id);stack.hidden=!cards.size;};
  const render=()=>{
    const notices=(last?.notices||[]).filter(item=>!dismissed.has(item.id));
    const ids=new Set(notices.map(item=>item.id));
    for(const id of [...cards.keys()])if(!ids.has(id))remove(id);
    for(const item of notices){
      if(cards.has(item.id))continue;
      const card=document.createElement('aside');card.className='update-card notice-card';card.dataset.severity=item.severity;card.setAttribute('role','status');
      const title=document.createElement('h4');title.textContent=inLanguage(item.title);
      const body=document.createElement('p');body.className='update-card-notes';body.textContent=inLanguage(item.body);
      const close=document.createElement('button');close.type='button';close.className='update-card-close';close.textContent='×';
      close.setAttribute('aria-label',uiText('Descartar aviso'));
      close.onclick=()=>{dismissed.add(item.id);write([...dismissed]);remove(item.id);};
      card.append(title,body);
      if(item.url){
        const link=document.createElement('button');link.type='button';link.className='update-notes-btn';link.textContent=uiText('Más información');
        link.onclick=async()=>{link.disabled=true;try{await requestJSON('/api/harness/notices',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'open',id:item.id})});}catch(error){note(uiText(error?.message||String(error)));}finally{link.disabled=false;}};
        card.append(link);
      }
      card.append(close);stack.append(card);cards.set(item.id,card);
      window.VALI18n?.observe?.(card);
    }
    stack.hidden=!cards.size;
  };
  window.VALI18n?.onChange?.(()=>{for(const id of [...cards.keys()])remove(id);render();});
  for(;;){
    try{last=await requestJSON('/api/harness/notices');render();}catch{}
    await new Promise(resolve=>setTimeout(resolve,60000));
  }
}

// Pending updates marked where Settings opens, with words and not just a dot: a V-Agent release (most
// important, accent) or an engine update for an installed engine (quieter). Each tab says what waits there.
const updateBadges={app:false,engine:false};
// this file's own uiText lives inside watchAutomaticUpdates; the badge uses the global translator
const badgeText=text=>(typeof window!=='undefined'&&window.VALI18n?.t?.(text))||text;
function markUpdateBadge(kind,on){
  if(typeof document==='undefined'||typeof document.querySelector!=='function')return;
  if(updateBadges[kind]===Boolean(on)&&document.querySelector('#gear .update-pill')?.dataset.lang===(window.VALI18n?.language||'es'))return;
  updateBadges[kind]=Boolean(on);
  const gear=document.getElementById('gear');if(!gear)return;
  const any=updateBadges.app||updateBadges.engine;
  let pill=gear.querySelector('.update-pill');
  if(any&&!pill){pill=document.createElement('span');pill.className='update-pill';gear.append(pill);}
  if(pill){
    pill.hidden=!any;pill.dataset.level=updateBadges.app?'app':'engine';pill.dataset.lang=window.VALI18n?.language||'es';
    pill.textContent=badgeText(updateBadges.app?'Nueva versión':'Actualización');
  }
  gear.classList.toggle('has-update',any);
  // A narrow sidebar shrinks the pill to a dot; the tooltip still says what is waiting.
  if(any)gear.title=badgeText('Configuración')+' · '+badgeText(updateBadges.app?'Nueva versión':'Actualización');else gear.removeAttribute('title');
  for(const [category,kindFor] of [['general','app'],['system','engine']]){
    const tab=document.querySelector('#settingsNav [data-category="'+category+'"]');if(!tab)continue;
    let dot=tab.querySelector('.update-tab-pill');
    if(updateBadges[kindFor]&&!dot){dot=document.createElement('span');dot.className='update-tab-pill';tab.append(dot);}
    if(dot){dot.hidden=!updateBadges[kindFor];dot.dataset.level=kindFor;dot.textContent=badgeText(kindFor==='app'?'Nueva versión':'Actualización');}
  }
}
if(typeof window!=='undefined'){window.markUpdateBadge=markUpdateBadge;window.VALI18n?.onChange?.(()=>{markUpdateBadge('app',updateBadges.app);markUpdateBadge('engine',updateBadges.engine);});}
