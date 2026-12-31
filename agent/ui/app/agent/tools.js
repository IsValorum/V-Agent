/* Local console and integrated browser with its agent bridge. */
(()=>{
  const tauri=(command,args)=>{const api=window.VALDesktop;return api&&api.invoke?api.invoke(command,args):Promise.reject(new Error('La aplicación de escritorio no está disponible.'));};
  const hasTauri=()=>!!window.VALDesktop?.invoke;
  window.__VAL_BRIDGE={polls:0,took:0,last:'',error:'',tauri:hasTauri()};
  const nextFrame=()=>new Promise(resolve=>requestAnimationFrame(()=>resolve()));
  // Pacing yield for a batch of new WebViews: let the UI paint at the monitor's native frame
  // cadence, but never wait forever if Windows/WebView2 throttles rAF for a hidden window.
  const paceTabWave=()=>new Promise(resolve=>{
    if(document.hidden){resolve();return;}
    let settled=false;const done=()=>{if(settled)return;settled=true;resolve();};
    requestAnimationFrame(()=>requestAnimationFrame(done));setTimeout(done,100);
  });

  const consoleWindow=document.getElementById('consoleWindow');
  const openConsole=document.getElementById('openConsole');
  if(openConsole)openConsole.onclick=()=>window.VALWindows?.toggle('console');
  if(consoleWindow){
    const output=document.getElementById('consoleOutput');
    const tabsBox=document.getElementById('consoleTabs');
    const shellSel=document.getElementById('consoleShell');
    const commandInput=document.getElementById('consoleCommand');
    const runBtn=document.getElementById('consoleRun');
    const ctrlCBtn=document.getElementById('consoleCtrlC');
    const eofBtn=document.getElementById('consoleEof');
    const stopBtn=document.getElementById('consoleStop');
    const hintEl=document.getElementById('consoleHint');
    const findBar=document.getElementById('consoleFindBar');
    const findInput=document.getElementById('consoleFindInput');
    const findCount=document.getElementById('consoleFindCount');
    const findCaseBtn=document.getElementById('consoleFindCase');
    const findRegexBtn=document.getElementById('consoleFindRegex');
    const historyBtn=document.getElementById('consoleHistoryBtn');
    const historyBar=document.getElementById('consoleHistoryBar');
    const historyInput=document.getElementById('consoleHistoryInput');
    const historyList=document.getElementById('consoleHistoryList');
    const cwdBtn=document.getElementById('consoleCwd');
    const cwdChangeBtn=document.getElementById('consoleCwdBtn');
    const modeToggleBtn=document.getElementById('consoleModeToggle');
    const accessBadgeEl=document.getElementById('consoleAccessBadge');
    const directBadgeEl=document.getElementById('consoleDirectBadge');
    const elapsedEl=document.getElementById('consoleElapsed');
    const exitBadgeEl=document.getElementById('consoleExitBadge');
    const newPtyBtn=document.getElementById('consoleNewPtyTab');
    const scrollBottomBtn=document.getElementById('consoleScrollBottom');
    const compBox=document.getElementById('consoleCompletions');
    const HIST_KEY='valConsoleHistoryV1',FONT_KEY='valConsoleFontV1',WRAP_KEY='valConsoleWrapV1';
    let history=[];try{const saved=JSON.parse(localStorage.getItem(HIST_KEY)||'[]');if(Array.isArray(saved))history=saved.slice(-250);}catch{}
    let historyIndex=history.length;
    let fontSize=12;try{const s=Number(localStorage.getItem(FONT_KEY));if(s>=9&&s<=22)fontSize=s;}catch{}
    let wordWrap=true;try{wordWrap=localStorage.getItem(WRAP_KEY)!=='0';}catch{}
    let polling=0,consoleStream=null,running=false,lastKey='',reqEpoch=0,activeTabId='t1',lastRawText='',findHits=[],findIdx=-1,consoleSubmitting=false,warmSeq=0,warmingShell='';
    let activeMode='structured',ptyAvailable=false,ptyAlive=false,activeCwd='',lastSession=0,findCase=false,findRegex=false,serverAccessMode='';
    const isFullAccess=()=>(serverAccessMode?serverAccessMode==='full_pc':pcAccess.mode==='full_pc');
    let runStartClient=0,elapsedTimer=0,renderRaf=0,pendingDelta='',resizeTimer=0,lastCols=0,lastRows=0;
    const ansiState={fg:'',bg:'',bold:false,dim:false,italic:false,under:false,strike:false,inv:false};
    const resetAnsiState=()=>{ansiState.fg='';ansiState.bg='';ansiState.bold=ansiState.dim=ansiState.italic=ansiState.under=ansiState.strike=ansiState.inv=false;};

    const applyConsoleViewPrefs=()=>{
      output.style.setProperty('--console-font-size',fontSize+'px');
      output.classList.toggle('no-wrap',!wordWrap);
      document.getElementById('consoleWrapBtn')?.setAttribute('aria-pressed',String(wordWrap));
    };
    applyConsoleViewPrefs();

    const escHtml=s=>String(s||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
    const ANSI16=['#1e1e1e','#e06c75','#98c379','#e5c07b','#61afef','#c678dd','#56b6c2','#dcdfe4'];
    const ANSI16_BRIGHT=['#636d83','#ff7b86','#a8e08a','#ffd68a','#7cc4ff','#e091ff','#6cd6e3','#ffffff'];
    const ansi256=n=>{
      if(n<8)return ANSI16[n];
      if(n<16)return ANSI16_BRIGHT[n-8];
      if(n>=232){const v=8+(n-232)*10;return `rgb(${v},${v},${v})`;}
      const idx=n-16,r=Math.floor(idx/36),g=Math.floor((idx%36)/6),b=idx%6;
      const toC=x=>x?55+x*40:0;
      return `rgb(${toC(r)},${toC(g)},${toC(b)})`;
    };
    const ESC=String.fromCharCode(27),BEL=String.fromCharCode(7);
    const RE_OSC8=new RegExp(ESC+'\\]8;;([^'+BEL+ESC+']*)(?:'+BEL+'|'+ESC+'\\\\)([^'+ESC+']*)'+ESC+'\\]8;;(?:'+BEL+'|'+ESC+'\\\\)','g');
    const RE_OSC=new RegExp(ESC+'\\][^'+BEL+ESC+']*(?:'+BEL+'|'+ESC+'\\\\)','g');
    const RE_CSI_NON_SGR=new RegExp(ESC+'\\[[0-9:;?><=!]*[A-LN-Za-ln-z]|'+ESC+'\\[[0-9;]*:[0-9:;]*m','g');
    const RE_SGR_SPLIT=new RegExp('('+ESC+'\\[[0-9;]*m)');
    const RE_ALL_ANSI=new RegExp(ESC+'\\[[0-9:;?><=!]*[A-Za-z]','g');
    function normalizeCarriageReturns(text){
      const lines=String(text||'').replace(/\r\n/g,'\n').split('\n');
      return lines.map(line=>{
        if(!line.includes('\r'))return line;
        const segs=line.split('\r');
        let last='';
        for(const s of segs){if(s)last=s;}
        return last;
      }).join('\n');
    }
    const linkifyText=txt=>escHtml(txt)
      .replace(/https?:\/\/(?:&amp;|[^\s<>"'`&\uE000\uE001])+/g,url=>'<a href="'+url+'" target="_blank" rel="noopener noreferrer">'+url+'</a>')
      .replace(/\b([A-Za-z]:\\(?:&amp;|[^\s<>"'`|*?;&\uE000\uE001])+(?::\d+)?)/g,raw=>{
        const trimmed=raw.replace(/[.,:)]+$/,'');
        const tail=raw.slice(trimmed.length);
        return '<span class="console-path-link" data-path="'+trimmed+'" title="'+escHtml(uiText('Copiar ruta'))+'">'+trimmed+'</span>'+tail;
      });
    function ansiChunkToHtml(raw,st){
      const oscLinks=[];
      const withLinks=String(raw||'').replace(RE_OSC8,(_,href,label)=>{
        const safe=/^https?:\/\//i.test(href)?href:'';
        const token='\uE000OSC'+oscLinks.length+'\uE001';
        oscLinks.push(safe?'<a href="'+escHtml(safe)+'" target="_blank" rel="noopener noreferrer">'+escHtml(label||safe)+'</a>':escHtml(label));
        return token;
      });
      const cleaned=normalizeCarriageReturns(withLinks).replace(RE_OSC,'').replace(RE_CSI_NON_SGR,'');
      const parts=cleaned.split(RE_SGR_SPLIT);
      const out=[];
      for(const part of parts){
        if(!part)continue;
        if(part.startsWith(ESC+'[')&&part.endsWith('m')){
          const codes=part.slice(2,-1).split(';').map(x=>x===''?0:Number(x));
          for(let i=0;i<codes.length;i++){
            const c=codes[i];
            if(c===0){st.fg='';st.bg='';st.bold=st.dim=st.italic=st.under=st.strike=st.inv=false;}
            else if(c===1)st.bold=true;
            else if(c===2)st.dim=true;
            else if(c===3)st.italic=true;
            else if(c===4)st.under=true;
            else if(c===7)st.inv=true;
            else if(c===9)st.strike=true;
            else if(c===22){st.bold=false;st.dim=false;}
            else if(c===23)st.italic=false;
            else if(c===24)st.under=false;
            else if(c===27)st.inv=false;
            else if(c===29)st.strike=false;
            else if(c>=30&&c<=37)st.fg=ANSI16[c-30];
            else if(c===39)st.fg='';
            else if(c>=90&&c<=97)st.fg=ANSI16_BRIGHT[c-90];
            else if(c>=40&&c<=47)st.bg=ANSI16[c-40];
            else if(c===49)st.bg='';
            else if(c>=100&&c<=107)st.bg=ANSI16_BRIGHT[c-100];
            else if((c===38||c===48)&&codes[i+1]===5&&i+2<codes.length){const col=ansi256(codes[i+2]);if(c===38)st.fg=col;else st.bg=col;i+=2;}
            else if((c===38||c===48)&&codes[i+1]===2&&i+4<codes.length){const col=`rgb(${codes[i+2]},${codes[i+3]},${codes[i+4]})`;if(c===38)st.fg=col;else st.bg=col;i+=4;}
          }
          continue;
        }
        const styles=[];
        const effFg=st.inv?(st.bg||'var(--bg)'):st.fg;
        const effBg=st.inv?(st.fg||'var(--text)'):st.bg;
        if(effFg)styles.push('color:'+effFg);
        if(effBg)styles.push('background:'+effBg);
        if(st.bold)styles.push('font-weight:700');
        if(st.dim)styles.push('opacity:.68');
        if(st.italic)styles.push('font-style:italic');
        const deco=[st.under?'underline':'',st.strike?'line-through':''].filter(Boolean).join(' ');
        if(deco)styles.push('text-decoration:'+deco);
        let chunk=linkifyText(part);
        if(oscLinks.length)chunk=chunk.replace(/\uE000OSC(\d+)\uE001/g,(_,idx)=>oscLinks[Number(idx)]||'');
        out.push(styles.length?'<span style="'+styles.join(';')+'">'+chunk+'</span>':chunk);
      }
      return out.join('');
    }
    function ansiToHtml(raw){
      resetAnsiState();
      // When a ConPTY shell emits an initial Clear Screen (\x1b[2J), start from the cleared frame
      // and trim leading empty lines so the prompt sits cleanly at the top of the viewport.
      let src=String(raw||'');
      const clsIdx=src.lastIndexOf(ESC+'[2J');
      if(clsIdx>=0)src=src.slice(clsIdx+4);
      const html=ansiChunkToHtml(src,ansiState);
      return activeMode==='pty'?html.replace(/^(?:\s*\n)+/,''):html;
    }
    const stripAnsi=s=>String(s||'').replace(RE_OSC,'').replace(RE_ALL_ANSI,'');

    function updateScrollBtn(){
      if(!scrollBottomBtn)return;
      const dist=output.scrollHeight-output.scrollTop-output.clientHeight;
      scrollBottomBtn.hidden=dist<72;
    }
    output.addEventListener('scroll',updateScrollBtn,{passive:true});
    if(scrollBottomBtn)scrollBottomBtn.onclick=()=>{output.scrollTop=output.scrollHeight;updateScrollBtn();};

    function applyFind(){
      findHits=[];findIdx=-1;
      const query=(findInput?.value||'').trim();
      output.innerHTML=ansiToHtml(lastRawText);
      if(!query||findBar.hidden){if(findCount)findCount.textContent='';return;}
      let matcher=null;
      if(findRegex){
        try{matcher=new RegExp(query,findCase?'g':'gi');}
        catch{if(findCount)findCount.textContent='!';return;}
      }
      const low=findCase?query:query.toLowerCase();
      const walker=document.createTreeWalker(output,NodeFilter.SHOW_TEXT);
      const nodes=[];let n;while((n=walker.nextNode()))nodes.push(n);
      for(const node of nodes){
        const val=node.nodeValue;if(!val)continue;
        if(matcher){
          matcher.lastIndex=0;
          if(!matcher.test(val))continue;
          matcher.lastIndex=0;
          const frag=document.createDocumentFragment();let pos=0,m;
          while((m=matcher.exec(val))!==null){
            if(!m[0].length){matcher.lastIndex++;continue;}
            if(m.index>pos)frag.append(val.slice(pos,m.index));
            const mark=document.createElement('mark');mark.className='console-hit';mark.textContent=m[0];
            frag.append(mark);findHits.push(mark);pos=m.index+m[0].length;
            if(findHits.length>=800)break;
          }
          if(pos<val.length)frag.append(val.slice(pos));
          node.parentNode.replaceChild(frag,node);
        }else{
          const hay=findCase?val:val.toLowerCase();
          if(!hay.includes(low))continue;
          const frag=document.createDocumentFragment();let pos=0,idx;
          while((idx=hay.indexOf(low,pos))>=0){
            if(idx>pos)frag.append(val.slice(pos,idx));
            const mark=document.createElement('mark');mark.className='console-hit';mark.textContent=val.slice(idx,idx+query.length);
            frag.append(mark);findHits.push(mark);pos=idx+query.length;
          }
          if(pos<val.length)frag.append(val.slice(pos));
          node.parentNode.replaceChild(frag,node);
        }
      }
      if(findHits.length){findIdx=0;highlightFind();}
      else if(findCount)findCount.textContent='0 / 0';
    }
    function highlightFind(){
      findHits.forEach((m,i)=>m.classList.toggle('active',i===findIdx));
      if(findHits[findIdx])findHits[findIdx].scrollIntoView({block:'nearest'});
      if(findCount)findCount.textContent=(findIdx+1)+' / '+findHits.length;
    }

    function flushDelta(){
      renderRaf=0;
      if(!pendingDelta)return;
      const chunk=pendingDelta;pendingDelta='';
      const nearBottom=output.scrollHeight-output.scrollTop-output.clientHeight<48;
      if(!findBar.hidden&&findInput.value.trim()){
        applyFind();
      }else if(chunk.includes(ESC+'[2J')||(chunk.includes('\r')&&!chunk.includes('\r\n'))){
        output.innerHTML=ansiToHtml(lastRawText);
      }else{
        output.insertAdjacentHTML('beforeend',ansiChunkToHtml(chunk,ansiState));
      }
      if(nearBottom)output.scrollTop=output.scrollHeight;
      updateScrollBtn();
    }

    const state=text=>{document.getElementById('consoleState').textContent=uiText(text);};
    const shellLabel=s=>s==='pwsh'?'PowerShell 7':s==='cmd'?'CMD':'PowerShell';
    const shellShort=s=>s==='pwsh'?'PS7':s==='cmd'?'CMD':'PS';
    function syncShellOptions(shells){
      if(!Array.isArray(shells)||!shells.length||!shellSel)return;
      const cur=shellSel.value;
      const sig=shells.join(',');
      if(shellSel.dataset.shells===sig)return;
      shellSel.dataset.shells=sig;
      shellSel.replaceChildren(...shells.map(s=>new Option(shellLabel(s),s)));
      if(shells.includes(cur))shellSel.value=cur;
    }
    function stopElapsedTimer(){
      if(elapsedTimer){clearInterval(elapsedTimer);elapsedTimer=0;}
    }
    function syncElapsed(isRunning,durationMs){
      if(!elapsedEl)return;
      if(isRunning){
        if(!runStartClient)runStartClient=Date.now();
        const render=()=>{
          const s=(Date.now()-runStartClient)/1000;
          elapsedEl.textContent=s<10?s.toFixed(1)+' s':Math.round(s)+' s';
        };
        elapsedEl.hidden=false;render();
        if(!elapsedTimer)elapsedTimer=setInterval(render,200);
      }else{
        stopElapsedTimer();runStartClient=0;
        if(typeof durationMs==='number'){
          elapsedEl.hidden=false;
          elapsedEl.textContent=durationMs<1000?durationMs+' ms':(durationMs/1000).toFixed(1)+' s';
        }else{
          elapsedEl.hidden=true;
        }
      }
    }
    function paintTabs(tabs,activeId){
      if(!tabsBox||!Array.isArray(tabs))return;
      tabsBox.replaceChildren();
      for(const t of tabs){
        const btn=document.createElement('button');btn.type='button';btn.className='console-tab';
        btn.setAttribute('role','tab');btn.setAttribute('aria-selected',String(t.id===activeId));
        if(t.running){const dot=document.createElement('span');dot.className='console-tab-dot';btn.append(dot);}
        else if(t.exit_code!==null&&t.exit_code!==undefined){
          const dot=document.createElement('span');dot.className='console-tab-dot '+(t.exit_code===0?'ok':'err');btn.append(dot);
        }
        const sh=document.createElement('span');sh.className='console-tab-badge';sh.textContent=shellShort(t.shell);btn.append(sh);
        if(t.mode==='pty'){const pb=document.createElement('span');pb.className='console-tab-badge pty';pb.textContent='PTY';btn.append(pb);}
        if(t.is_agent){const ab=document.createElement('span');ab.className='console-tab-badge agent';ab.textContent=uiText('Agente');btn.append(ab);}
        const name=document.createElement('span');name.textContent=t.title||t.id;btn.append(name);
        btn.onclick=()=>{if(t.id!==activeTabId)postConsole({action:'select_tab',tab_id:t.id});};
        btn.onauxclick=ev=>{if(ev.button===1&&tabs.length>1){ev.preventDefault();postConsole({action:'close_tab',tab_id:t.id});}};
        btn.ondblclick=async ev=>{
          ev.stopPropagation();
          const next=await valConfirm({title:'Renombrar pestaña',confirm:'Guardar',input:{label:'Nombre',value:t.title||t.id,maxLength:40}});
          if(next&&next!==t.title)postConsole({action:'rename_tab',tab_id:t.id,title:next});
        };
        if(tabs.length>1){
          const x=document.createElement('span');x.className='console-tab-close';x.textContent='×';x.title=uiText('Cerrar');
          x.onclick=ev=>{ev.stopPropagation();postConsole({action:'close_tab',tab_id:t.id});};
          x.ondblclick=ev=>ev.stopPropagation();
          btn.append(x);
        }
        tabsBox.append(btn);
      }
    }
    function paint(snapshot){
      if(!snapshot)return;
      if(snapshot.access_mode)serverAccessMode=snapshot.access_mode;
      const isFullPc=isFullAccess();
      if(accessBadgeEl){
        accessBadgeEl.textContent=uiText(isFullPc?'Toda la PC':'Sandbox');
        accessBadgeEl.className='console-pill console-access-badge '+(isFullPc?'full':'sandbox');
        accessBadgeEl.title=uiText(isFullPc?'Acceso a toda la PC habilitado.':'Ejecución aislada en Sandbox sin red.');
      }
      if(snapshot.available_shells)syncShellOptions(snapshot.available_shells);
      if(typeof snapshot.pty_available==='boolean'){
        ptyAvailable=isFullPc&&snapshot.pty_available;
        if(newPtyBtn)newPtyBtn.hidden=!ptyAvailable;
      }
      if(cwdChangeBtn)cwdChangeBtn.hidden=!isFullPc;
      const restartBtn=document.getElementById('consoleRestart');
      if(restartBtn)restartBtn.hidden=!isFullPc;
      if(openConsole)openConsole.classList.toggle('agent-active',Boolean(snapshot.agent_running));
      const tabChanged=!!snapshot.tab_id&&snapshot.tab_id!==activeTabId;
      if(tabChanged){warmingShell='';runStartClient=0;pendingDelta='';}
      if(snapshot.tab_id)activeTabId=snapshot.tab_id;
      if(snapshot.mode)activeMode=snapshot.mode;
      if(snapshot.tabs)paintTabs(snapshot.tabs,activeTabId);
      if(snapshot.shell&&shellSel&&(tabChanged||snapshot.session>0)&&!warmingShell&&document.activeElement!==shellSel&&[...shellSel.options].some(o=>o.value===snapshot.shell))shellSel.value=snapshot.shell;

      const isDelta=typeof snapshot.delta==='string'&&!snapshot.full_replace&&!tabChanged&&snapshot.session===lastSession;
      if(isDelta){
        if(snapshot.delta){
          lastRawText+=snapshot.delta;
          if(lastRawText.length>1000000)lastRawText=lastRawText.slice(-1000000);
          pendingDelta+=snapshot.delta;
          if(!renderRaf)renderRaf=requestAnimationFrame(flushDelta);
        }
      }else{
        let textVal=typeof snapshot.display_text==='string'?snapshot.display_text:(typeof snapshot.text==='string'?snapshot.text:'');
        if(snapshot.display_command&&snapshot.echo_command&&snapshot.display_command!==snapshot.echo_command){
          const shownAt=textVal.indexOf(snapshot.echo_command);
          if(shownAt>=0)textVal=textVal.slice(0,shownAt)+snapshot.display_command+textVal.slice(shownAt+snapshot.echo_command.length);
        }
        const key=(snapshot.tab_id||'')+'|'+(snapshot.mode||'')+'|'+(snapshot.id||'')+'|'+(snapshot.session||'')+'|'+snapshot.offset+'|'+textVal.length+'|'+snapshot.running+'|'+snapshot.exit_code+'|'+(snapshot.cwd||'')+'|'+(snapshot.duration_ms??'');
        if(key!==lastKey||(snapshot.full_replace&&textVal!==lastRawText)){
          lastKey=key;
          pendingDelta='';
          const nearBottom=output.scrollHeight-output.scrollTop-output.clientHeight<48;
          lastRawText=textVal;
          if(!findBar.hidden&&findInput.value.trim())applyFind();
          else output.innerHTML=ansiToHtml(lastRawText);
          if(nearBottom||snapshot.running)output.scrollTop=output.scrollHeight;
          updateScrollBtn();
        }
        lastSession=snapshot.session||0;
      }

      running=!!snapshot.running;
      ptyAlive=Boolean(snapshot.pty_alive);
      const isPty=activeMode==='pty';
      output.classList.toggle('direct-keys',isPty&&ptyAlive);
      if(directBadgeEl)directBadgeEl.hidden=!(isPty&&ptyAlive&&document.activeElement===output);
      state(isPty?(running?'Ejecutando':(ptyAlive?'PTY listo':'Inactiva')):(running?'Ejecutando':'Inactiva'));
      stopBtn.disabled=!(running||ptyAlive);
      if(ctrlCBtn)ctrlCBtn.hidden=!(isFullPc&&(running||ptyAlive));
      if(eofBtn)eofBtn.hidden=!(isFullPc&&ptyAlive);
      runBtn.disabled=running&&!isFullPc;
      runBtn.textContent=uiText(running&&isFullPc?'Enviar':'Ejecutar');
      commandInput.placeholder=uiText(isPty&&ptyAlive?(running?'Enviar entrada al terminal interactivo…':'Escribe un comando o haz clic en la pantalla para teclear directo…'):running?'Enviar entrada (stdin) al proceso…':'Escribe un comando y pulsa Enter');
      if(cwdBtn){
        activeCwd=snapshot.cwd||'';
        cwdBtn.textContent=activeCwd||'—';
        cwdBtn.title=activeCwd?(activeCwd+' — '+uiText('Copiar ruta')):uiText('Copiar ruta');
      }
      if(modeToggleBtn){
        modeToggleBtn.hidden=!ptyAvailable;
        modeToggleBtn.textContent=isPty?'ConPTY':'STD';
        modeToggleBtn.setAttribute('aria-pressed',String(isPty));
        modeToggleBtn.title=uiText(isPty?'Modo ConPTY interactivo':'Modo estándar');
        modeToggleBtn.disabled=running;
      }
      syncElapsed(running,snapshot.duration_ms);
      if(exitBadgeEl){
        if(!running&&snapshot.exit_code!==null&&snapshot.exit_code!==undefined){
          exitBadgeEl.hidden=false;
          exitBadgeEl.className='console-pill console-exit '+(snapshot.exit_code===0?'ok':'err');
          exitBadgeEl.textContent=(snapshot.exit_code===0?'✓ ':'✕ ')+snapshot.exit_code;
        }else{
          exitBadgeEl.hidden=true;
        }
      }
      const bits=[];
      if(snapshot.shell)bits.push(shellLabel(snapshot.shell));
      if(isPty)bits.push(`ConPTY ${snapshot.cols||120}×${snapshot.rows||32}`);
      if(snapshot.cwd)bits.push(snapshot.cwd);
      bits.push(running?uiText('Ejecutando'):snapshot.id?(uiText('Finalizado')+(snapshot.exit_code!==null&&snapshot.exit_code!==undefined?' · '+uiText('código')+' '+snapshot.exit_code:'')+(typeof snapshot.duration_ms==='number'?' · '+(snapshot.duration_ms<1000?snapshot.duration_ms+' ms':(snapshot.duration_ms/1000).toFixed(1)+' s'):'')):uiText(isPty&&ptyAlive?'PTY listo':'Sin ejecuciones en esta sesión'));
      if(snapshot.offset)bits.push(snapshot.offset+' '+uiText('caracteres anteriores omitidos'));
      document.getElementById('consoleMeta').textContent=bits.join(' · ');
      if(isPty&&ptyAlive)schedulePtyResize();
    }
    async function postConsole(body){
      const epoch=++reqEpoch;
      try{
        const response=await fetch('/api/harness/console',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({tab_id:activeTabId,...body})});
        const data=await response.json();
        if(!response.ok)throw new Error(data.error||'No se pudo completar la acción.');
        if(epoch===reqEpoch){lastKey='';paint(data);}
        return data;
      }catch(error){hintEl.textContent=uiText(error.message);return null;}
    }
    function schedulePtyResize(){
      if(activeMode!=='pty'||consoleWindow.hidden)return;
      clearTimeout(resizeTimer);
      resizeTimer=setTimeout(()=>{
        const rect=output.getBoundingClientRect();
        if(rect.width<120||rect.height<60)return;
        const charW=fontSize*0.605,lineH=fontSize*1.5;
        const cols=Math.max(40,Math.min(300,Math.floor((rect.width-24)/charW)));
        const rows=Math.max(8,Math.min(120,Math.floor((rect.height-18)/lineH)));
        if(cols===lastCols&&rows===lastRows)return;
        lastCols=cols;lastRows=rows;
        fetch('/api/harness/console',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'resize',tab_id:activeTabId,cols,rows})}).catch(()=>{});
      },140);
    }
    if(typeof ResizeObserver==='function'){
      new ResizeObserver(()=>schedulePtyResize()).observe(output);
    }
    function stopConsoleStream(){
      if(consoleStream){try{consoleStream.close();}catch{}consoleStream=null;}
    }
    function startConsoleStream(){
      if(typeof EventSource!=='function'||consoleWindow.hidden)return false;
      stopConsoleStream();
      try{
        const src=new EventSource((window.VAL_CORE_BASE||'')+'/api/harness/console/stream?delta=1');
        consoleStream=src;
        src.onmessage=ev=>{try{paint(JSON.parse(ev.data));}catch{}};
        src.onerror=()=>{stopConsoleStream();if(!consoleWindow.hidden)polling=setTimeout(poll,running?120:1500);};
        return true;
      }catch{stopConsoleStream();return false;}
    }
    async function warm(modeOverride){
      if((running&&activeMode==='structured')||!isFullAccess())return;
      const targetShell=shellSel.value;
      const epoch=reqEpoch,seq=++warmSeq;
      warmingShell=targetShell;
      try{
        const payload={action:'warm',tab_id:activeTabId,shell:targetShell,conversation_id:currentId||undefined};
        if(modeOverride)payload.mode=modeOverride;
        const response=await fetch('/api/harness/console',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
        if(seq===warmSeq)warmingShell='';
        if(response.ok&&epoch===reqEpoch&&seq===warmSeq){lastKey='';paint(await response.json());}
      }catch{if(seq===warmSeq)warmingShell='';}
    }
    async function poll(){
      clearTimeout(polling);
      const epoch=reqEpoch;
      try{const response=await fetch('/api/harness/console?ui=1',{cache:'no-store'});if(response.ok&&epoch===reqEpoch)paint(await response.json());}catch{}
      if(!consoleWindow.hidden&&!consoleStream)polling=setTimeout(poll,running?80:1500);
    }
    function recordHistory(command){
      const clean=String(command||'').trim();
      if(!clean)return;
      const idx=history.indexOf(clean);
      if(idx>=0)history.splice(idx,1);
      history.push(clean);
      if(history.length>250)history=history.slice(-250);
      historyIndex=history.length;
      try{localStorage.setItem(HIST_KEY,JSON.stringify(history));}catch{}
    }
    async function run(){
      if(consoleSubmitting)return;
      const command=commandInput.value;
      hideCompletions();
      if(running){
        if(!isFullAccess())return;
        if(command===undefined)return;
        if(command.trim())recordHistory(command);
        commandInput.value='';resizeCmd();
        await postConsole({action:'input',text:command});
        commandInput.focus({preventScroll:true});
        return;
      }
      if(!command.trim())return;
      hintEl.textContent='';
      recordHistory(command);
      const epoch=++reqEpoch;
      consoleSubmitting=true;
      runBtn.disabled=true;state('Iniciando');runStartClient=Date.now();
      try{
        const payload={action:'run',tab_id:activeTabId,command,shell:shellSel.value,conversation_id:currentId||undefined};
        if(isFullAccess()&&activeMode==='pty')payload.pty=true;
        const response=await fetch('/api/harness/console',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
        const data=await response.json();
        if(!response.ok)throw new Error(data.error||'No se pudo ejecutar el comando.');
        commandInput.value='';resizeCmd();
        if(epoch===reqEpoch){lastKey='';paint(data);}
        if(!consoleWindow.hidden&&!consoleStream){clearTimeout(polling);polling=setTimeout(poll,running?80:1500);}
        commandInput.focus({preventScroll:true});
      }catch(error){hintEl.textContent=uiText(error.message);runBtn.disabled=false;state('Error');}
      finally{consoleSubmitting=false;}
    }
    async function sendSignal(sig){
      await postConsole({action:'signal',signal:sig});
      commandInput.focus({preventScroll:true});
    }
    async function stop(){
      const epoch=++reqEpoch;
      stopBtn.disabled=true;
      try{
        const act=activeMode==='pty'?'stop':'interrupt';
        const response=await fetch('/api/harness/console',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:act,tab_id:activeTabId})});
        if(response.ok&&epoch===reqEpoch){
          const data=await response.json();
          if(!data.stopped&&data.note)hintEl.textContent=data.note;
          lastKey='';paint(data);
        }
      }catch{lastKey='';}
      if(!consoleStream){clearTimeout(polling);polling=setTimeout(poll,120);}
    }

    function renderHistoryList(){
      if(!historyList)return;
      const q=(historyInput?.value||'').trim().toLowerCase();
      const items=[...history].reverse().filter(cmd=>!q||cmd.toLowerCase().includes(q)).slice(0,40);
      historyList.replaceChildren();
      if(!items.length){
        const empty=document.createElement('div');empty.className='mini';empty.textContent=uiText('Sin comandos en el historial.');
        historyList.append(empty);return;
      }
      for(const cmd of items){
        const btn=document.createElement('button');btn.type='button';btn.className='console-history-item';
        const span=document.createElement('span');span.textContent=cmd;btn.append(span);
        btn.onclick=()=>{commandInput.value=cmd;resizeCmd();closeHistory();commandInput.focus({preventScroll:true});};
        btn.ondblclick=()=>{commandInput.value=cmd;resizeCmd();closeHistory();run();};
        historyList.append(btn);
      }
    }
    const openHistory=()=>{
      if(!historyBar)return;
      historyBar.hidden=false;
      historyBtn?.setAttribute('aria-pressed','true');
      if(historyInput){historyInput.value='';historyInput.focus();}
      renderHistoryList();
    };
    const closeHistory=()=>{
      if(!historyBar)return;
      historyBar.hidden=true;
      historyBtn?.setAttribute('aria-pressed','false');
      commandInput.focus({preventScroll:true});
    };
    if(historyBtn)historyBtn.onclick=()=>historyBar?.hidden?openHistory():closeHistory();
    document.getElementById('consoleHistoryClose')?.addEventListener('click',closeHistory);
    historyInput?.addEventListener('input',renderHistoryList);
    historyInput?.addEventListener('keydown',ev=>{
      if(ev.key==='Escape'){ev.preventDefault();closeHistory();}
      else if(ev.key==='Enter'){
        ev.preventDefault();
        const first=historyList?.querySelector('.console-history-item');
        if(first)first.click();
      }
    });

    runBtn.onclick=run;
    stopBtn.onclick=stop;
    if(ctrlCBtn)ctrlCBtn.onclick=()=>sendSignal('ctrl_c');
    if(eofBtn)eofBtn.onclick=()=>sendSignal('ctrl_d');
    shellSel?.addEventListener('change',()=>{if(!consoleWindow.hidden&&(!running||activeMode==='pty'))warm();});
    document.getElementById('consoleNewTab').onclick=()=>postConsole({action:'new_tab',shell:shellSel.value,mode:'structured',conversation_id:currentId||undefined});
    if(newPtyBtn)newPtyBtn.onclick=async()=>{
      if(!isFullAccess()){hintEl.textContent=uiText('Activa «Toda la PC» en el botón Acceso del chat antes de ejecutar comandos.');return;}
      const created=await postConsole({action:'new_tab',shell:shellSel.value,mode:'pty',conversation_id:currentId||undefined});
      if(created)await warm('pty');
    };
    if(modeToggleBtn)modeToggleBtn.onclick=async()=>{
      if(!isFullAccess()){hintEl.textContent=uiText('Activa «Toda la PC» en el botón Acceso del chat antes de ejecutar comandos.');return;}
      const nextMode=activeMode==='pty'?'structured':'pty';
      await postConsole({action:'restart',shell:shellSel.value,mode:nextMode,conversation_id:currentId||undefined});
    };
    if(cwdBtn)cwdBtn.onclick=async()=>{
      if(!activeCwd)return;
      try{await navigator.clipboard.writeText(activeCwd);note(uiText('Carpeta copiada.'));}catch{}
    };
    if(cwdChangeBtn)cwdChangeBtn.onclick=async()=>{
      if(!isFullAccess()){hintEl.textContent=uiText('Activa «Toda la PC» en el botón Acceso del chat antes de ejecutar comandos.');return;}
      const next=await valConfirm({title:'Cambiar carpeta de la consola',confirm:'Guardar',input:{label:'Ruta de carpeta',value:activeCwd||'',maxLength:400}});
      if(next&&next.trim()&&next.trim()!==activeCwd)await postConsole({action:'cwd',cwd:next.trim()});
    };
    document.getElementById('consoleRestart').onclick=async()=>{
      if(!isFullAccess()){hintEl.textContent=uiText('Activa «Toda la PC» en el botón Acceso del chat antes de ejecutar comandos.');return;}
      await postConsole({action:'restart',shell:shellSel.value,mode:activeMode,conversation_id:currentId||undefined});
    };
    document.getElementById('consoleSaveBtn')?.addEventListener('click',()=>{
      const text=stripAnsi(lastRawText);
      const blob=new Blob([text],{type:'text/plain;charset=utf-8'});
      const url=URL.createObjectURL(blob);
      const a=document.createElement('a');a.href=url;a.download=`v-agent-console-${activeTabId}.log`;
      document.body.append(a);a.click();a.remove();
      setTimeout(()=>URL.revokeObjectURL(url),1500);
      note(uiText('Salida guardada.'));
    });
    document.getElementById('consoleWrapBtn').onclick=()=>{wordWrap=!wordWrap;try{localStorage.setItem(WRAP_KEY,wordWrap?'1':'0');}catch{}applyConsoleViewPrefs();};
    document.getElementById('consoleFontDown').onclick=()=>{fontSize=Math.max(9,fontSize-1);try{localStorage.setItem(FONT_KEY,String(fontSize));}catch{}applyConsoleViewPrefs();schedulePtyResize();};
    document.getElementById('consoleFontUp').onclick=()=>{fontSize=Math.min(22,fontSize+1);try{localStorage.setItem(FONT_KEY,String(fontSize));}catch{}applyConsoleViewPrefs();schedulePtyResize();};
    const openFind=()=>{findBar.hidden=false;findInput.focus();findInput.select();applyFind();};
    const closeFind=()=>{findBar.hidden=true;findInput.value='';applyFind();commandInput.focus({preventScroll:true});};
    document.getElementById('consoleFindBtn').onclick=()=>findBar.hidden?openFind():closeFind();
    document.getElementById('consoleFindClose').onclick=closeFind;
    if(findCaseBtn)findCaseBtn.onclick=()=>{findCase=!findCase;findCaseBtn.setAttribute('aria-pressed',String(findCase));applyFind();};
    if(findRegexBtn)findRegexBtn.onclick=()=>{findRegex=!findRegex;findRegexBtn.setAttribute('aria-pressed',String(findRegex));applyFind();};
    findInput.oninput=applyFind;
    findInput.onkeydown=ev=>{if(ev.key==='Enter'){ev.preventDefault();if(findHits.length){findIdx=(findIdx+(ev.shiftKey?-1:1)+findHits.length)%findHits.length;highlightFind();}}else if(ev.key==='Escape'){ev.preventDefault();closeFind();}};
    document.getElementById('consoleFindPrev').onclick=()=>{if(findHits.length){findIdx=(findIdx-1+findHits.length)%findHits.length;highlightFind();}};
    document.getElementById('consoleFindNext').onclick=()=>{if(findHits.length){findIdx=(findIdx+1)%findHits.length;highlightFind();}};
    consoleWindow.addEventListener('keydown',ev=>{
      if((ev.ctrlKey||ev.metaKey)&&ev.key.toLowerCase()==='f'){ev.preventDefault();ev.stopPropagation();openFind();return;}
      if((ev.ctrlKey||ev.metaKey)&&ev.key.toLowerCase()==='r'){ev.preventDefault();ev.stopPropagation();historyBar?.hidden?openHistory():closeHistory();return;}
      if((ev.ctrlKey||ev.metaKey)&&ev.key.toLowerCase()==='l'&&(!running||activeMode==='pty')){ev.preventDefault();document.getElementById('consoleClear').click();return;}
      if(ev.ctrlKey&&ev.key.toLowerCase()==='c'&&running&&!window.getSelection()?.toString()){ev.preventDefault();if(isFullAccess())sendSignal('ctrl_c');else stop();return;}
      if(ev.ctrlKey&&ev.key.toLowerCase()==='d'&&running&&activeMode==='pty'&&!commandInput.value){ev.preventDefault();sendSignal('ctrl_d');return;}
    });

    let tabComp=null;
    const hideCompletions=()=>{tabComp=null;if(compBox){compBox.hidden=true;compBox.replaceChildren();}};
    function paintCompletions(){
      if(!compBox||!tabComp||tabComp.matches.length<=1){if(compBox)compBox.hidden=true;return;}
      compBox.replaceChildren();
      tabComp.matches.slice(0,24).forEach((m,i)=>{
        const chip=document.createElement('button');chip.type='button';chip.className='console-comp-chip'+(i===tabComp.index?' active':'');
        chip.textContent=m;
        chip.onclick=()=>{
          commandInput.value=tabComp.prefix+m;
          hideCompletions();resizeCmd();commandInput.focus({preventScroll:true});
        };
        compBox.append(chip);
      });
      compBox.hidden=false;
    }
    const resizeCmd=()=>{commandInput.style.height='auto';commandInput.style.height=Math.min(86,Math.max(30,commandInput.scrollHeight))+'px';};
    commandInput.addEventListener('input',()=>{hideCompletions();resizeCmd();});
    output.addEventListener('click',async ev=>{
      if(ev.target.closest('a'))return;
      const pathEl=ev.target.closest('.console-path-link');
      if(pathEl&&!window.getSelection()?.toString()){
        try{await navigator.clipboard.writeText(pathEl.dataset.path||'');note(uiText('Carpeta copiada.'));}catch{}
        return;
      }
      if(window.getSelection()?.toString())return;
      if(activeMode==='pty'&&ptyAlive){output.focus({preventScroll:true});return;}
      commandInput.focus({preventScroll:true});
    });
    output.addEventListener('focus',()=>{if(directBadgeEl)directBadgeEl.hidden=!(activeMode==='pty'&&ptyAlive);});
    output.addEventListener('blur',()=>{if(directBadgeEl)directBadgeEl.hidden=true;});
    const sendRawPty=text=>fetch('/api/harness/console',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'input',tab_id:activeTabId,text,raw:true})}).catch(()=>{});
    const PTY_KEY_MAP={Enter:'\r',Backspace:'\x7f',Tab:'\t',Escape:'\x1b',ArrowUp:'\x1b[A',ArrowDown:'\x1b[B',ArrowRight:'\x1b[C',ArrowLeft:'\x1b[D',Home:'\x1b[H',End:'\x1b[F',Delete:'\x1b[3~',PageUp:'\x1b[5~',PageDown:'\x1b[6~'};
    output.addEventListener('keydown',ev=>{
      if(activeMode!=='pty'||!ptyAlive)return;
      if((ev.ctrlKey||ev.metaKey)&&['f','r'].includes(ev.key.toLowerCase()))return;
      if((ev.ctrlKey||ev.metaKey)&&ev.key.toLowerCase()==='c'){
        if(window.getSelection()?.toString())return;
        ev.preventDefault();sendSignal('ctrl_c');return;
      }
      if((ev.ctrlKey||ev.metaKey)&&ev.key.toLowerCase()==='v')return;
      if(ev.ctrlKey&&ev.key.toLowerCase()==='d'){ev.preventDefault();sendSignal('ctrl_d');return;}
      if(ev.ctrlKey&&ev.key.toLowerCase()==='z'){ev.preventDefault();sendSignal('ctrl_z');return;}
      if(ev.ctrlKey&&ev.key.toLowerCase()==='l'){ev.preventDefault();sendRawPty('\x0c');return;}
      if(Object.prototype.hasOwnProperty.call(PTY_KEY_MAP,ev.key)){ev.preventDefault();sendRawPty(PTY_KEY_MAP[ev.key]);return;}
      if(ev.key.length===1&&!ev.ctrlKey&&!ev.metaKey&&!ev.altKey){ev.preventDefault();sendRawPty(ev.key);}
    });
    output.addEventListener('paste',ev=>{
      if(activeMode!=='pty'||!ptyAlive)return;
      const txt=ev.clipboardData?.getData('text');
      if(txt){ev.preventDefault();sendRawPty(txt.replace(/\r\n/g,'\r').replace(/\n/g,'\r'));}
    });
    async function completeTab(reverse=false){
      if(running&&activeMode==='structured')return;
      if(tabComp&&tabComp.matches.length>1){
        tabComp.index=(tabComp.index+(reverse?-1:1)+tabComp.matches.length)%tabComp.matches.length;
        commandInput.value=tabComp.prefix+tabComp.matches[tabComp.index];
        paintCompletions();resizeCmd();return;
      }
      try{
        const response=await fetch('/api/harness/console',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'complete',tab_id:activeTabId,text:commandInput.value,conversation_id:currentId||undefined})});
        if(!response.ok)return;
        const data=await response.json();
        if(!Array.isArray(data.matches)||!data.matches.length)return;
        tabComp={prefix:data.prefix||'',matches:data.matches,index:0};
        commandInput.value=tabComp.prefix+tabComp.matches[0];
        paintCompletions();resizeCmd();
      }catch{}
    }
    commandInput.addEventListener('keydown',event=>{
      if(event.key==='Escape'&&tabComp){event.preventDefault();hideCompletions();return;}
      if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();hideCompletions();run();resizeCmd();return;}
      if(event.key==='Tab'&&(!running||activeMode==='pty')){event.preventDefault();completeTab(event.shiftKey);return;}
      if((!running||activeMode==='pty')&&event.key==='ArrowUp'&&history.length&&!commandInput.value.includes('\n')){event.preventDefault();hideCompletions();historyIndex=Math.max(0,historyIndex-1);commandInput.value=history[historyIndex]||'';resizeCmd();return;}
      if((!running||activeMode==='pty')&&event.key==='ArrowDown'&&history.length&&!commandInput.value.includes('\n')){event.preventDefault();hideCompletions();historyIndex=Math.min(history.length,historyIndex+1);commandInput.value=history[historyIndex]||'';resizeCmd();}
    });
    document.getElementById('consoleCopy').onclick=async()=>{try{await navigator.clipboard.writeText(stripAnsi(lastRawText));note(uiText('Salida copiada.'));}catch{note(uiText('No se pudo copiar la salida.'));}};
    document.getElementById('consoleClear').onclick=()=>postConsole({action:'clear'});
    window.refreshConsoleAccess=()=>{
      serverAccessMode='';
      lastKey='';
      hintEl.textContent='';
      poll().then(()=>{if(!consoleWindow.hidden&&isFullAccess())warm();});
    };
    consoleWindow.addEventListener('fw:open',()=>{warm();if(!startConsoleStream())poll();commandInput.focus({preventScroll:true});schedulePtyResize();});
    consoleWindow.addEventListener('fw:close',()=>{clearTimeout(polling);stopConsoleStream();stopElapsedTimer();});
    poll();
  }

  const dock=document.getElementById('browserDock');
  if(dock){
    const page=document.getElementById('browserPage');
    const start=document.getElementById('browserStart');
    const listView=document.getElementById('browserListView');
    const tabsBar=document.getElementById('browserTabs');
    const urlInput=document.getElementById('browserUrl');
    const status=document.getElementById('browserStatus');
    const stateLabel=document.getElementById('browserState');
    const recent=document.getElementById('browserRecentList');
    const agentUse=document.getElementById('browserAgentUse');
    const incognitoUse=document.getElementById('browserIncognito');
    const agentLock=document.getElementById('browserAgentLock');
    const agentStop=document.getElementById('browserAgentStop');
    const agentClose=document.getElementById('browserAgentClose');
    const HISTORY_KEY='valBrowserHistoryV1',BOOKMARKS_KEY='valBrowserBookmarksV1',COUNTER_KEY='valBrowserCounterV1',WIDTH_KEY='valBrowserWidthV1',INCOGNITO_KEY='valBrowserIncognitoEnginesV1';
    const tabs=[];let activeId=null,nextId=1,listMode='',open=false,boundsTimer=0,pollTimer=0,refreshing=false,bridgeActive=false;
    let agentPulseTimer=0;
    let agentControlLocked=false,agentControlStopped=false,stoppedBridgeId='',bridgeCurrent=null;
    // Visible browser downloads land in the active conversation's Sandbox folder. Full-PC is not needed.
    function conversationDownloadDir(){
      // A new empty chat gets its identifier now (exactly as a goal or a first message would) so the
      // download never falls back to the application's global folder; the workspace follows that chat.
      const id=(typeof ensureConversationId==='function'?ensureConversationId():(typeof activeChatId==='function'?activeChatId():''))||'';
      if(!id)return '';
      const base=(typeof pcAccess!=='undefined'&&pcAccess.workspaces)?pcAccess.workspaces:(typeof pcAccess!=='undefined'&&pcAccess.root)?String(pcAccess.root).replace(/\\+$/,'')+'\\conversations':'';
      if(!base)return '';
      const separator=base.includes('/')&&!base.includes('\\')?'/':'\\';
      return String(base).replace(/[\\/]+$/,'')+separator+id;
    }
    // A tab remembers the folder it was created for (a chat may change while a tab is still open).
    // An explicit model-chosen folder (validated by the core against the workspace policy) wins.
    function applyTabDownloadDir(tab,explicit){
      if(explicit)tab.explicitDownloadDir=String(explicit);
      const dir=tab.explicitDownloadDir||conversationDownloadDir();
      tab.downloadDir=dir;
      // The command only records the folder for this tab label, so it can (and should) be sent
      // before the WebView exists: an early download must never fall back to the global folder.
      if(hasTauri())tauri('browser_tab_download_dir',{label:tab.label,dir:dir||null}).catch(()=>{});
      return dir;
    }
    // Downloads the user or the model triggered in a tab, so the agent learns where each file landed.
    async function attachDownloads(tab,result){
      if(!tab||!hasTauri())return result;
      try{
        const state=await tauri('browser_tab_state',{label:tab.label});
        if(state&&Array.isArray(state.downloads)&&state.downloads.length){
          const list=state.downloads.slice(-10);
          if(result&&typeof result==='object')result.downloads=list;
        }
      }catch{}
      return result;
    }
    const AGENT_PULSE_HOLD=1600;
    const AGENT_STOPPED_MESSAGE="The user stopped the agent's use of the browser and took control. Do not retry browser actions until the user asks you to continue.";
    function markAgentUse(active=false,immediate=false){
      const button=document.getElementById('openBrowser');if(!button)return;
      clearTimeout(agentPulseTimer);
      if(active){button.classList.add('agent-active');return;}
      if(immediate){button.classList.remove('agent-active');return;}
      agentPulseTimer=setTimeout(()=>button.classList.remove('agent-active'),AGENT_PULSE_HOLD);
    }
    function pageGuardScript(locked){
      return `(() => {
        const guard=window.__valAgentInputGuard||(window.__valAgentInputGuard={});
        if((${locked ? 'true' : 'false'})) {
          if(!document.getElementById('val-agent-input-guard')) {
            const overlay=document.createElement('div');
            overlay.id='val-agent-input-guard';
            overlay.setAttribute('aria-hidden','true');
            overlay.style.cssText='position:fixed;inset:0;z-index:2147483647;background:transparent;cursor:progress;touch-action:none;';
            (document.documentElement||document.body).appendChild(overlay);
          }
          if(!guard.block) {
            guard.block=event=>{if(event.isTrusted){event.preventDefault();event.stopImmediatePropagation();}};
            for(const type of ['keydown','keypress','keyup','beforeinput','paste','drop']) window.addEventListener(type,guard.block,true);
            const focused=document.activeElement;
            if(focused&&focused!==document.body&&typeof focused.blur==='function')focused.blur();
          }
        } else {
          document.getElementById('val-agent-input-guard')?.remove();
          if(guard.block){for(const type of ['keydown','keypress','keyup','beforeinput','paste','drop']) window.removeEventListener(type,guard.block,true);guard.block=null;}
        }
        return !!guard.block;
      })()`;
    }
    function guardPage(tab,locked){
      if(!hasTauri()||!tab||!tab.view)return;
      tauri('browser_tab_dom',{label:tab.label,action:'eval',script:pageGuardScript(locked),selector:null,text:null,key:null,max_chars:null})
        .then(value=>{window.__VAL_BRIDGE.pageGuard=value&&value.ok===false?'error':'applied';})
        .catch(()=>{window.__VAL_BRIDGE.pageGuard='error';});
    }
    function applyAgentControlUi(){
      dock.classList.toggle('agent-locked',agentControlLocked);
      agentLock.hidden=!agentControlLocked;
      const locked=[tabsBar,document.getElementById('browserNewTab'),document.querySelector('.browser-toolbar'),page];
      for(const node of locked)if(node)node.toggleAttribute('inert',agentControlLocked);
    }
    function setAgentControl(locked){
      // Marked before the early return: consecutive actions with the same lock state still refresh
      // the badge, so it never fades while the agent keeps working.
      if(locked)markAgentUse(true);
      if(agentControlLocked===locked)return;
      agentControlLocked=locked;
      applyAgentControlUi();
      const tab=active();
      guardPage(tab,locked);
      if(locked){
        if(!open)return;
        if(tab&&tab.view){
          start.hidden=true;listView.hidden=true;listMode='';
          tauri('browser_tab_show',{label:tab.label}).then(syncBounds).catch(()=>{});
        }
        setState('Agente');
      }else{
        if(document.activeElement===agentStop||document.activeElement===agentClose)document.activeElement.blur();
        if(!bridgeActive)markAgentUse(false);
        if(open&&tab&&tab.view&&!listMode){
          start.hidden=true;listView.hidden=true;
          tauri('browser_tab_show',{label:tab.label}).then(syncBounds).catch(()=>{});
          setState('Abierta');
        }
      }
    }
    function read(key,fallback){try{return JSON.parse(localStorage.getItem(key))??fallback}catch{return fallback}}
    function write(key,value){try{localStorage.setItem(key,JSON.stringify(value))}catch{}}
    let history=read(HISTORY_KEY,[]);let bookmarks=read(BOOKMARKS_KEY,[]);
    let incognitoEngines=read(INCOGNITO_KEY,{});
    if(!incognitoEngines||typeof incognitoEngines!=='object'||Array.isArray(incognitoEngines))incognitoEngines={};
    const browserEngine=()=>typeof activeEngine==='string'&&activeEngine?activeEngine:'strata';
    const incognitoActive=()=>incognitoEngines[browserEngine()]===true;
    function syncIncognitoToggle(){
      const box=document.getElementById('browserIncognito');if(box)box.checked=incognitoActive();
    }
    window.syncBrowserIncognito=syncIncognitoToggle;
    nextId=Math.max(1,Number(localStorage.getItem(COUNTER_KEY)||1)||1);
    const active=()=>tabs.find(tab=>tab.id===activeId)||null;
    const setState=text=>{stateLabel.textContent=text;};
    const setStatus=text=>{status.textContent=text;};
    function normalUrl(value){
      let text=String(value||'').trim();if(!text)return '';
      if(/^file:/i.test(text)){
        try{const url=new URL(text);if(url.protocol==='file:')return url.href;}catch{}
        return '';
      }
      if(/^[a-zA-Z]:[\\/]/.test(text)){
        try{const url=new URL('file:///'+text.replace(/\\/g,'/'));return url.protocol==='file:'?url.href:'';}catch{return '';}
      }
      if(text.startsWith('\\\\')){
        try{const url=new URL('file:'+text.replace(/\\/g,'/'));return url.protocol==='file:'?url.href:'';}catch{return '';}
      }
      if(!/^[a-z][a-z0-9+.-]*:\/\//i.test(text)){
        if(/^(localhost|127\.|\[::1\])(?::\d+)?(?:\/|$)/i.test(text))text='http://'+text;
        // Same default as pc__browser action="search": a query in the omnibox goes to Google.
        else if(!text.includes('.')||/\s/.test(text))return 'https://www.google.com/search?q='+encodeURIComponent(text);
        else text='https://'+text;
      }
      try{const url=new URL(text);return ['http:','https:'].includes(url.protocol)?url.href:'';}catch{return '';}
    }
    function hostOf(url){try{return new URL(url).hostname.replace(/^www\./,'')||url}catch{return 'Nueva pestaña'}}
    function maxWidth(){
      if(innerWidth<=760)return innerWidth-2;
      const sidebar=document.getElementById('sidebar');
      const sidebarWidth=sidebar?Math.round(sidebar.getBoundingClientRect().width)||246:246;
      return Math.max(360,innerWidth-sidebarWidth-CHAT_MIN-12);
    }
    // Below this the composer's controls fall apart into a column (seen at 800 px: the chat was 194 px).
    const CHAT_MIN=520;
    function sidebarSpace(){const sidebar=document.getElementById('sidebar');return sidebar&&sidebar.offsetParent?Math.round(sidebar.getBoundingClientRect().width):0;}
    function currentWidth(){return Math.min(maxWidth(),Math.max(360,Number(localStorage.getItem(WIDTH_KEY)||520)||520));}
    const fullscreenBtn=document.getElementById('browserDockFullscreen');
    let fullscreen=false;
    function syncFullscreenButton(){
      if(!fullscreenBtn)return;
      const label=uiText(fullscreen?'Salir de pantalla completa':'Pantalla completa');
      fullscreenBtn.setAttribute('aria-pressed',String(fullscreen));
      fullscreenBtn.setAttribute('aria-label',label);fullscreenBtn.title=label;
      fullscreenBtn.innerHTML=fullscreen
        ?'<svg class="ico-b-fs" viewBox="0 0 24 24" aria-hidden="true"><rect class="ico-fill" x="6" y="6" width="12" height="12" rx="2.5"/><path class="b-fs-sw" d="M4.5 14.5H9.5V19.5M9.5 14.5L4.5 19.5"/><path class="b-fs-ne" d="M19.5 9.5H14.5V4.5M14.5 9.5L19.5 4.5"/></svg>'
        :'<svg class="ico-b-fs" viewBox="0 0 24 24" aria-hidden="true"><rect class="ico-fill" x="5" y="5" width="14" height="14" rx="3"/><path class="b-fs-ne" d="M14.5 4.5H19.5V9.5M19.5 4.5L14 10"/><path class="b-fs-sw" d="M9.5 19.5H4.5V14.5M4.5 19.5L10 14"/></svg>';
    }
    function applyWidth(){
      const width=currentWidth();
      // Not enough room for a usable chat beside the browser: the browser floats over the chat
      // instead of squeezing it (the chat keeps its full width underneath).
      document.body.classList.toggle('browser-overlay',!fullscreen&&innerWidth>760&&innerWidth-sidebarSpace()-width<CHAT_MIN);
      document.documentElement.style.setProperty('--browser-width',width+'px');
      dock.style.width=fullscreen?'':width+'px';
    }
    function setFullscreen(next){
      fullscreen=Boolean(next)&&open;
      document.body.classList.toggle('browser-fullscreen',fullscreen);
      applyWidth();syncFullscreenButton();
      if(open){requestAnimationFrame(()=>syncBounds());setTimeout(()=>{syncBounds();window.VALWindows?.arrange();},70);}
    }
    // The page's CSS pixels in window (logical) pixels: with the interface scale applied as the webview's own
    // zoom, one CSS pixel covers __valNativeZoom logical pixels of the window the browser tab is placed in.
    function windowBox(rect){
      const z=Number(window.__valNativeZoom)||1;
      return {x:rect.left*z,y:rect.top*z,w:rect.width*z,h:rect.height*z};
    }
    async function syncBounds(){
      const tab=active();
      if(!open||dock.dataset.motion==='1'||!tab||!tab.view||!hasTauri())return;
      const rect=page.getBoundingClientRect();
      if(rect.width<40||rect.height<40)return;
      try{await tauri('browser_tab_bounds',{label:tab.label,...windowBox(rect)});}catch{}
    }
    function syncSoon(){clearTimeout(boundsTimer);boundsTimer=setTimeout(syncBounds,70);}
    function renderTabs(){
      tabsBar.replaceChildren();
      for(const tab of tabs){
        const item=document.createElement('div');item.className='browser-tab';item.dataset.tab=tab.id;item.setAttribute('role','tab');item.tabIndex=tab.id===activeId?0:-1;item.setAttribute('aria-selected',String(tab.id===activeId));
        if(tab.incognito){item.dataset.incognito='true';item.title=uiText('Pestaña incógnita');}
        const title=document.createElement('span');title.className='browser-tab-title';title.textContent=tab.title||hostOf(tab.url)||'Nueva pestaña';
        const close=document.createElement('button');close.type='button';close.className='browser-tab-close';close.setAttribute('aria-label','Cerrar pestaña');close.textContent='×';
        close.onclick=event=>{event.stopPropagation();closeTab(tab.id);};
        item.onclick=()=>activateTab(tab.id);
        item.onkeydown=event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();activateTab(tab.id);}};
        item.append(title,close);tabsBar.append(item);
      }
    }
    function renderInput(){
      const tab=active();
      if(tab&&tab.url&&document.activeElement!==urlInput)urlInput.value=tab.url;
      if(!tab||!tab.url)urlInput.value='';
      renderBookmark();
    }
    function renderBookmark(){
      const tab=active();const bookmarked=!!tab&&!!tab.url&&bookmarks.some(item=>item.url===tab.url);
      const button=document.getElementById('browserBookmark');
      button.classList.toggle('is-bookmarked',bookmarked);
      button.setAttribute('aria-pressed',String(bookmarked));
      const label=uiText(bookmarked?'Quitar marcador':'Guardar marcador');
      button.title=label;button.setAttribute('aria-label',label);
      button.disabled=!tab||!tab.url;
    }
    function renderRecent(){
      recent.replaceChildren();
      const items=history.slice(0,4);
      if(!items.length){const empty=document.createElement('span');empty.className='browser-list-empty';empty.textContent='Aún no hay páginas visitadas.';recent.append(empty);return;}
      for(const entry of items){
        const button=document.createElement('button');button.type='button';button.className='browser-recent-item';
        const title=document.createElement('span');title.textContent=entry.title||hostOf(entry.url);
        const small=document.createElement('small');small.textContent=entry.url;
        button.append(title,small);button.onclick=()=>navigateTab(active(),entry.url);recent.append(button);
      }
    }
    function showList(kind){
      listMode=kind;start.hidden=true;listView.hidden=false;
      document.getElementById('browserListTitle').textContent=kind==='bookmarks'?'Marcadores':kind==='history'?'Historial':'Descargas';
      document.getElementById('browserClearHistory').hidden=kind!=='history';
      renderListItems();
      const tab=active();if(tab&&tab.view)tauri('browser_tab_hide',{label:tab.label}).catch(()=>{});
    }
    function renderListItems(){
      const items=document.getElementById('browserListItems');items.replaceChildren();
      if(listMode==='downloads'){
        renderDownloadsList(items);return;
      }
      const source=listMode==='bookmarks'?bookmarks:history;
      if(!source.length){const note=document.createElement('p');note.className='browser-list-empty';note.textContent=listMode==='bookmarks'?'No hay marcadores guardados.':'No hay páginas en el historial.';items.append(note);return;}
      for(const entry of source){
        const button=document.createElement('button');button.type='button';button.className='browser-list-item';
        const title=document.createElement('span');title.textContent=entry.title||hostOf(entry.url);
        const small=document.createElement('small');small.textContent=entry.url;
        button.append(title,small);button.onclick=()=>{hideList();navigateTab(active(),entry.url);};items.append(button);
      }
    }
    // Real downloads of the visible browser: every tab remembers where its files landed
    // (the conversation Sandbox by default; another allowed folder if the model chose one).
    let downloadsRefreshTimer=0;
    async function renderDownloadsList(items){
      clearTimeout(downloadsRefreshTimer);
      const note=document.createElement('p');note.className='browser-list-empty';
      let all=[];
      if(hasTauri()){
        const states=await Promise.all(tabs.filter(t=>t.view).map(t=>tauri('browser_tab_state',{label:t.label}).catch(()=>null)));
        for(const state of states)if(state&&Array.isArray(state.downloads))all.push(...state.downloads);
      }
      all=all.sort((a,b)=>Number(b.id||0)-Number(a.id||0));
      items.replaceChildren();
      if(!all.length){
        note.textContent=uiText('Aún no hay descargas. Los archivos que descarga el navegador se guardan en la carpeta del chat.');
        items.append(note);
      }else if(listMode==='downloads'){
        for(const item of all){
        const row=document.createElement('div');row.className='browser-download-item';
        const title=document.createElement('strong');title.textContent=item.name||'';
        const info=document.createElement('small');
        const state={downloading:uiText('Descargando…'),completed:uiText('Completado'),failed:uiText('Error')}[item.state]||item.state||'';
        info.textContent=state+' · '+String(item.path||'');
        info.title=String(item.path||'');
        row.append(title,info);items.append(row);
        }
      }
      // While the list is open, a download that is still running finishes in view.
      if(listMode==='downloads'&&!listView.hidden)downloadsRefreshTimer=setTimeout(()=>{if(listMode==='downloads'&&!listView.hidden)renderListItems();},1200);
    }
    function showStart(){
      start.hidden=false;listView.hidden=true;listMode='';
      syncIncognitoToggle();
      renderRecent();
    }
    function hideList(){
      listView.hidden=true;listMode='';
      const tab=active();
      if(tab&&tab.view){start.hidden=true;tauri('browser_tab_show',{label:tab.label}).then(syncBounds).catch(()=>{});}
      else showStart();
    }
    async function clearBrowserHistory(){
      if(!await valConfirm({title:'¿Borrar el historial del navegador?',message:'Se borrarán las páginas de Recientes y el historial del navegador. Las cookies y los inicios de sesión se conservarán.',confirm:'Borrar historial',cancel:'Cancelar',danger:true}))return;
      const button=document.getElementById('browserClearHistory');button.disabled=true;
      try{
        await tauri('browser_clear_history',{});
        history=[];write(HISTORY_KEY,history);
        for(const tab of tabs)if(tab.view&&!tab.incognito)tab.skipHistory=true;
        renderListItems();renderRecent();setStatus(uiText('Historial borrado.'));
      }catch(error){setStatus(uiText('No se pudo borrar el historial:')+' '+String(error&&error.message||error));}
      finally{button.disabled=false;}
    }
    async function openLocalFile(){
      try{
        const result=await requestJSON('/api/models/pick',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind:'browser'}),signal:AbortSignal.timeout(310000)});
        if(!result||!result.path)return;
        const tab=newTab('',false);await navigateTab(tab,result.path);
      }catch(error){setStatus(String(error&&error.message||error));}
    }
    function newTab(url='',background=false){
      const tab={id:'tab'+nextId,label:'browser'+nextId,url:'',title:'Nueva pestaña',view:false,incognito:incognitoActive()};
      applyTabDownloadDir(tab);
      const previous=active();
      nextId+=1;localStorage.setItem(COUNTER_KEY,String(nextId));tabs.push(tab);activeId=tab.id;
      if(previous&&previous.id!==tab.id&&previous.view)tauri('browser_tab_hide',{label:previous.label}).catch(()=>{});
      renderTabs();renderInput();
      if(url)navigateTab(tab,url,background?true:false);else if(!background){activateTab(tab.id);showStart();}
      return tab;
    }
    function activateTab(id){
      const tab=tabs.find(item=>item.id===id);if(!tab)return;
      activeId=id;listMode='';
      for(const other of tabs){if(other.view&&other.label!==tab.label)tauri('browser_tab_hide',{label:other.label}).catch(()=>{});}
      renderTabs();renderInput();
      if(tab.view){
        start.hidden=true;listView.hidden=true;
        if(open&&dock.dataset.motion!=='1')tauri('browser_tab_show',{label:tab.label}).then(syncBounds).catch(()=>{tab.view=false;showStart();});
        guardPage(tab,agentControlLocked);
        setState(uiText(!open?'Oculto':agentControlLocked?'Agente':'Visible'));
      }else{
        showStart();setState(uiText(!open?'Oculto':agentControlLocked?'Agente':'Visible'));
      }
    }
    function closeTab(id,background=false){
      const tab=tabs.find(item=>item.id===id);if(!tab)return;
      if(tab.view)tauri('browser_tab_close',{label:tab.label}).catch(()=>{});
      const index=tabs.indexOf(tab);tabs.splice(index,1);
      if(activeId===id){
        const next=tabs[index]||tabs[index-1]||null;
        if(next){activeId=next.id;activateTab(next.id);}
        else{activeId=null;newTab('',background||!open);}
      }
      renderTabs();renderInput();
      window.VALWindows?.arrange();
    }
    async function waitReady(tab){
      for(let i=0;i<40;i++){
        try{
          const value=await tauri('browser_tab_dom',{label:tab.label,action:'eval',script:'location.href + "|" + document.readyState',selector:null,text:null,key:null,max_chars:null});
          if(value&&value.ok&&String(value.value).endsWith('|complete')&&!String(value.value).startsWith('about:blank'))return true;
        }catch{return false;}
        await new Promise(resolve=>setTimeout(resolve,250));
      }
      return false;
    }
    async function refreshTab(tab){
      if(!tab||!tab.view||refreshing)return;
      refreshing=true;
      try{
        const value=await tauri('browser_tab_dom',{label:tab.label,action:'eval',script:'({title:document.title,url:location.href,guarded:!!(window.__valAgentInputGuard?.block&&document.getElementById(\'val-agent-input-guard\'))})',selector:null,text:null,key:null,max_chars:null});
        if(value&&value.ok&&value.value){
          const url=String(value.value.url||tab.url);const title=String(value.value.title||hostOf(url));
          const changed=url!==tab.url||title!==tab.title;
          if(!changed){
            // A same-URL reload or SPA DOM replacement can discard the input-guard overlay; the
            // tiny guarded flag comes in the same eval, so reapply it only when it is really gone.
            if(agentControlLocked&&!value.value.guarded)guardPage(tab,true);
            return;
          }
          tab.url=url;tab.title=title;
          if(tab.id===activeId)renderInput();
          renderTabs();record(url,title,tab);
          if(agentControlLocked)guardPage(tab,true);
        }
      }catch{}finally{refreshing=false;}
    }
    function record(url,title,tab=null){
      if(!url||!/^https?:/i.test(url))return;
      if(tab&&(tab.incognito||tab.skipHistory))return;
      const top=history[0],nextTitle=title||hostOf(url);
      if(top&&top.url===url&&top.title===nextTitle)return;
      history=[{url,title:title||hostOf(url),ts:Date.now()},...history.filter(entry=>entry.url!==url)].slice(0,60);
      write(HISTORY_KEY,history);
      renderRecent();
    }
    function toggleBookmark(){
      const tab=active();if(!tab||!tab.url)return;
      const exists=bookmarks.some(item=>item.url===tab.url);
      bookmarks=exists?bookmarks.filter(item=>item.url!==tab.url):[{url:tab.url,title:tab.title||hostOf(tab.url)},...bookmarks].slice(0,80);
      write(BOOKMARKS_KEY,bookmarks);renderBookmark();
    }
    async function navigateTab(tab,value,background=false){
      const url=normalUrl(value);
      if(!url){if(!background)setStatus('Escribe una dirección web o una ruta de archivo válida.');return false;}
      if(!background&&!open)openDock();
      tab=tab||active()||newTab('',background);
      const previous=active();
      tab.skipHistory=false;
      activeId=tab.id;listMode='';tab.url=url;tab.title=hostOf(url);
      // Only the tab being navigated stays visible. Opening a new tab (open/new_tab, tabs new)
      // used to show the new WebView on top while the previous one kept rendering underneath.
      if(previous&&previous.id!==tab.id&&previous.view)tauri('browser_tab_hide',{label:previous.label}).catch(()=>{});
      renderTabs();renderInput();
      if(open){start.hidden=true;listView.hidden=true;setStatus('Cargando '+hostOf(url)+'…');}
      const rect=page.getBoundingClientRect();
      const bounds=(open&&rect.width>=40&&rect.height>=40)?windowBox(rect):{x:0,y:0,w:1200,h:800};
      const show=open;
      try{
        if(tab.pendingDownloadDir)tab.explicitDownloadDir=tab.pendingDownloadDir;
        applyTabDownloadDir(tab,tab.explicitDownloadDir);
        delete tab.pendingDownloadDir;
        if(tab.view)await tauri('browser_tab_navigate',{label:tab.label,url,visible:show});
        else{await tauri('browser_tab_open',{label:tab.label,url,...bounds,visible:show,incognito:!!tab.incognito});tab.view=true;}
        await waitReady(tab);await refreshTab(tab);if(agentControlLocked)guardPage(tab,true);record(tab.url,tab.title,tab);
        if(open){setStatus('');setState(agentControlLocked?'Agente':'Abierta');syncBounds();}
        return true;
      }catch(error){
        if(tab.view){tauri('browser_tab_close',{label:tab.label}).catch(()=>{});tab.view=false;}
        setStatus(String(error&&error.message||error));
        if(open){showStart();setState(agentControlLocked?'Agente':'Abierta');}
        return false;
      }
    }
    function navigateActive(value){const tab=active()||newTab();navigateTab(tab,value);}
    async function historyAction(kind){
      const tab=active();if(!tab||!tab.view)return;
      tab.skipHistory=false;
      try{await tauri('browser_tab_'+kind,{label:tab.label});await new Promise(resolve=>setTimeout(resolve,350));await waitReady(tab);await refreshTab(tab);if(agentControlLocked)guardPage(tab,true);syncBounds();}catch(error){setStatus(String(error&&error.message||error));}
    }
    let dockSettleTimer=0,dockTransitionHandler=null;
    function dockMotionMs(){
      const raw=parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--motion-duration'));
      const ms=Number.isFinite(raw)&&raw>0?Math.round(raw*0.56):347;
      return Math.max(240,Math.min(440,ms));
    }
    function cancelDockAnim(){
      if(dockSettleTimer){clearTimeout(dockSettleTimer);dockSettleTimer=0;}
      if(dockTransitionHandler){dock.removeEventListener('transitionend',dockTransitionHandler);dockTransitionHandler=null;}
      dock.style.opacity='';dock.style.transform='';
      delete dock.dataset.motion;
      document.body.classList.remove('browser-animating');
    }
    function watchDockTransition(onSettled){
      const dur=dockMotionMs();
      let settled=false;
      const finish=()=>{
        if(settled)return;
        settled=true;
        if(dockSettleTimer){clearTimeout(dockSettleTimer);dockSettleTimer=0;}
        if(dockTransitionHandler){dock.removeEventListener('transitionend',dockTransitionHandler);dockTransitionHandler=null;}
        delete dock.dataset.motion;
        document.body.classList.remove('browser-animating');
        window.dispatchEvent(new CustomEvent('val:browser-dock-settled'));
        onSettled();
      };
      dockTransitionHandler=event=>{
        if(event.target!==dock||event.propertyName!=='transform')return;
        finish();
      };
      dock.addEventListener('transitionend',dockTransitionHandler);
      dockSettleTimer=setTimeout(finish,dur+60);
    }
    function openDock(){
      if(open)return;
      const reduce=matchMedia('(prefers-reduced-motion: reduce)').matches;
      const wasHidden=dock.hidden;
      cancelDockAnim();
      open=true;
      dock.dataset.motion='1';
      applyWidth();
      syncFullscreenButton();
      setState(uiText(agentControlLocked?'Agente':'Visible'));
      if(!tabs.length)newTab();else activateTab(activeId||tabs[0].id);
      if(agentControlLocked)applyAgentControlUi();
      if(wasHidden){
        dock.hidden=false;
        // Commit the off-screen translate3d(100%,0,0) start state in one flush so #browserDock,
        // #chatwrap, .topbar, #windowControls::before, and #notificationDock begin moving on the
        // exact same compositor frame with identical duration and easing.
        if(!reduce)void dock.offsetWidth;
      }
      if(!reduce)document.body.classList.add('browser-animating');
      document.body.classList.add('browser-open');
      document.body.classList.toggle('browser-fullscreen',fullscreen);
      const afterOpen=()=>{
        if(!open)return;
        const tab=active();
        if(tab&&tab.view&&listView.hidden){
          tauri('browser_tab_show',{label:tab.label}).then(syncBounds).catch(()=>{});
        }else{
          syncBounds();
        }
        window.VALWindows?.arrange();
      };
      if(!reduce){
        watchDockTransition(afterOpen);
      }else{
        delete dock.dataset.motion;
        setTimeout(afterOpen,30);
      }
      clearInterval(pollTimer);pollTimer=setInterval(()=>{if(document.hidden)return;const tab=active();if(tab&&tab.view&&listView.hidden&&!bridgeActive)refreshTab(tab);},1400);
    }
    function closeDock(){
      if(!open)return;
      const reduce=matchMedia('(prefers-reduced-motion: reduce)').matches;
      const wasFullscreen=fullscreen;
      cancelDockAnim();
      open=false;fullscreen=false;
      syncFullscreenButton();setState(uiText('Oculto'));
      for(const tab of tabs)if(tab.view)tauri('browser_tab_hide',{label:tab.label}).catch(()=>{});
      clearInterval(pollTimer);pollTimer=0;
      if(!reduce){
        dock.dataset.motion='1';
        document.body.classList.add('browser-animating');
        // Keep browser-fullscreen until the slide-out finishes so fullscreen close glides smoothly
        // off-screen instead of snapping width to 520px on frame 0.
        document.body.classList.remove('browser-open');
        watchDockTransition(()=>{
          if(open)return;
          if(wasFullscreen)document.body.classList.remove('browser-fullscreen');
          dock.hidden=true;
          window.VALWindows?.arrange();
        });
      }else{
        document.body.classList.remove('browser-open','browser-fullscreen');
        dock.hidden=true;
        window.VALWindows?.arrange();
      }
    }
    function toggleDock(){
      open?closeDock():openDock();
    }
    window.VALBrowser={open:url=>{openDock();navigateActive(url);},navigate:navigateActive,toggle:toggleDock,close:closeDock,isAgentControlling:()=>agentControlLocked,
      // The open chat changed: tabs without an explicit model-chosen folder follow the new chat's Sandbox.
      syncDownloadDir:()=>{for(const tab of tabs)if(!tab.explicitDownloadDir)applyTabDownloadDir(tab);}};
    document.addEventListener('click',event=>{
      if(event.defaultPrevented||event.button!==0||event.metaKey||event.ctrlKey||event.shiftKey||event.altKey)return;
      if(!hasTauri())return;
      const link=event.target.closest('a[href]');if(!link||link.hasAttribute('download'))return;
      const href=link.getAttribute('href')||'';if(!/^https?:\/\//i.test(href))return;
      event.preventDefault();window.VALBrowser.open(href);
    });
    document.getElementById('openBrowser').onclick=toggleDock;
    agentStop.addEventListener('click',()=>{
      if(!agentControlLocked)return;
      agentControlStopped=true;
      stoppedBridgeId=bridgeCurrent?bridgeCurrent.id:'';
      setAgentControl(false);
      markAgentUse(false);
      setStatus(uiText('Has detenido al agente. El navegador vuelve a estar bajo tu control.'));
      fetch('/api/harness/browser/stop',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).catch(()=>{});
    });
    agentClose.addEventListener('click',()=>closeDock());
    window.addEventListener('val:turn-finished',()=>{
      agentControlStopped=false;stoppedBridgeId='';
      if(agentControlLocked)setAgentControl(false);
    });
    document.getElementById('browserDockClose').onclick=closeDock;
    if(fullscreenBtn){fullscreenBtn.onclick=()=>{if(!open)openDock();setFullscreen(!fullscreen);};syncFullscreenButton();window.VALI18n?.onChange?.(syncFullscreenButton);}
    document.addEventListener('keydown',event=>{if(event.key==='Escape'&&open&&fullscreen&&!document.querySelector('dialog[open]')&&!document.querySelector(':popover-open'))setFullscreen(false);});
    document.getElementById('browserNewTab').onclick=()=>{if(!open)openDock();newTab();};
    document.getElementById('browserGo').onclick=()=>navigateActive(urlInput.value);
    document.getElementById('browserBack').onclick=()=>historyAction('back');
    document.getElementById('browserForward').onclick=()=>historyAction('forward');
    document.getElementById('browserReload').onclick=()=>historyAction('reload');
    document.getElementById('browserBookmark').onclick=toggleBookmark;
    document.getElementById('browserBookmarksCard').onclick=()=>showList('bookmarks');
    document.getElementById('browserHistoryCard').onclick=()=>showList('history');
    document.getElementById('browserDownloadsCard').onclick=()=>showList('downloads');
    document.getElementById('browserLocalFile').onclick=openLocalFile;
    document.getElementById('browserClearHistory').onclick=clearBrowserHistory;
    document.getElementById('browserListClose').onclick=hideList;
    urlInput.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();navigateActive(urlInput.value);}});
    agentUse.checked=typeof S!=='undefined'&&!!S.functions?.browser;
    agentUse.onchange=()=>{
      S.functions.browser=agentUse.checked;
      const checkbox=document.getElementById('f_browser');if(checkbox)checkbox.checked=agentUse.checked;
      syncServerSwitches();saveSettings();
      setStatus(agentUse.checked?'El agente puede usar este navegador.':'El agente no puede usar este navegador.');
    };
    document.getElementById('f_browser')?.addEventListener('change',()=>{agentUse.checked=!!S.functions.browser;});
    incognitoUse.checked=incognitoActive();
    incognitoUse.onchange=()=>{
      incognitoEngines[browserEngine()]=incognitoUse.checked;
      write(INCOGNITO_KEY,incognitoEngines);
      if(incognitoUse.checked)newTab('',false);
      syncIncognitoToggle();
    };
    const resize=document.getElementById('browserDockResize');
    resize.addEventListener('pointerdown',event=>{
      if(event.button!==0)return;event.preventDefault();
      const startX=event.clientX,startWidth=currentWidth();document.body.classList.add('browser-resizing');
      resize.setPointerCapture(event.pointerId);
      const move=moveEvent=>{const width=Math.min(maxWidth(),Math.max(360,startWidth+(startX-moveEvent.clientX)));localStorage.setItem(WIDTH_KEY,String(Math.round(width)));applyWidth();syncSoon();};
      const finish=()=>{resize.removeEventListener('pointermove',move);resize.removeEventListener('pointerup',finish);resize.removeEventListener('pointercancel',finish);document.body.classList.remove('browser-resizing');try{resize.releasePointerCapture(event.pointerId);}catch{}window.VALWindows?.arrange();syncSoon();};
      resize.addEventListener('pointermove',move);resize.addEventListener('pointerup',finish);resize.addEventListener('pointercancel',finish);
    });
    const observer=new ResizeObserver(()=>syncSoon());observer.observe(page);
    window.addEventListener('resize',()=>{applyWidth();syncSoon();window.VALWindows?.arrange();});
      applyWidth();renderTabs();renderRecent();renderInput();
    if(typeof S!=='undefined'&&S.functions)agentUse.checked=!!S.functions.browser;

    function tabsSnapshot(){
      const activeIdx=tabs.findIndex(item=>item.id===activeId);
      return {
        active_index:activeIdx>=0?activeIdx:0,
        tab_count:tabs.length,
        tabs:tabs.map((item,index)=>({index,active:item.id===activeId,title:(item.title&&item.title!=='Nueva pestaña'?item.title:hostOf(item.url)||'New tab'),url:item.url||''})),
      };
    }
    function resolveTargetTab(args){
      if(args.tab_id){
        const byId=tabs.find(item=>item.id===args.tab_id);
        if(!byId)throw new Error('Target browser tab no longer exists.');
        return byId;
      }
      if(args.tab_index!=null){
        const idx=Number(args.tab_index);
        if(!Number.isInteger(idx)||idx<0||idx>=tabs.length)throw new Error('Tab index out of range (0..'+(Math.max(0,tabs.length-1))+').');
        return tabs[idx];
      }
      return active();
    }
    async function loadTabParallel(tab,rawUrl,showThis){
      const url=normalUrl(rawUrl);
      if(!url)throw new Error('Invalid URL: '+String(rawUrl||''));
      tab.skipHistory=false;tab.url=url;tab.title=hostOf(url);
      const rect=page.getBoundingClientRect();
      const bounds=(open&&rect.width>=40&&rect.height>=40)?windowBox(rect):{x:0,y:0,w:1200,h:800};
      const show=Boolean(open&&showThis);
      if(tab.pendingDownloadDir)tab.explicitDownloadDir=tab.pendingDownloadDir;
      applyTabDownloadDir(tab,tab.explicitDownloadDir);
      if(tab.view)await tauri('browser_tab_navigate',{label:tab.label,url,visible:show});
      else{await tauri('browser_tab_open',{label:tab.label,url,...bounds,visible:show,incognito:!!tab.incognito});tab.view=true;}
      delete tab.pendingDownloadDir;
      await waitReady(tab);
      const meta=await tauri('browser_tab_dom',{label:tab.label,action:'eval',script:'({title:document.title,url:location.href})',selector:null,text:null,key:null,max_chars:null}).catch(()=>null);
      if(meta&&meta.ok&&meta.value){
        tab.url=String(meta.value.url||tab.url);
        tab.title=String(meta.value.title||hostOf(tab.url));
      }
      if(agentControlLocked)guardPage(tab,true);
      record(tab.url,tab.title,tab);
      return tab;
    }
    window.__VAL_BRIDGE.tauri=hasTauri();
    async function bridgeCommand(item){
      let result=null,error=null;const action=item.action,args=item.args||{};
      if(agentControlStopped){
        try{await fetch('/api/harness/browser/result',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:item.id,result:null,error:AGENT_STOPPED_MESSAGE})});}catch{}
        return;
      }
      bridgeActive=true;bridgeCurrent=item;
      try{
        if(!S.functions.browser)throw new Error('Agent browser use is disabled in settings.');
        if(!hasTauri())throw new Error('Desktop browser window is not available.');
        if(action==='release'){
          setAgentControl(false);markAgentUse(false,true);result={released:true};
        }else{
          markAgentUse(true);
          if(!agentControlLocked)setAgentControl(true);
          if(action==='open'||action==='navigate'){
            if(open)setState(uiText('Agente'));
            const explicitTarget=args.tab_index!=null||Boolean(args.tab_id);
            let tab=args.new_tab?newTab('',true):(explicitTarget?resolveTargetTab(args):active());
            if(!tab||(!explicitTarget&&!!tab.incognito!==incognitoActive()))tab=newTab('',true);
            if(args.download_dir)tab.pendingDownloadDir=String(args.download_dir);
            const ok=await navigateTab(tab,String(args.url||''),true);
            if(!ok)throw new Error('Could not open page: '+String(args.url||''));
            const idx=tabs.indexOf(tab);
            result={open:true,url:tab.url,title:tab.title||'',tab_id:tab.id,tab_index:idx>=0?idx:0,tab_count:tabs.length};
            if(open&&!agentControlLocked)setState(uiText('Visible'));
          }else if(action==='open_tabs'){
            const urls=Array.isArray(args.urls)?args.urls.filter(Boolean):[];
            if(!urls.length)throw new Error('open_tabs requires a non-empty urls list.');
            if(open){start.hidden=true;listView.hidden=true;setState(uiText('Agente'));}
            const mode=(args.mode==='snapshot'||args.mode==='none')?args.mode:'text';
            const created=urls.map(()=>{
              const tab={id:'tab'+nextId,label:'browser'+nextId,url:'',title:'Nueva pestaña',view:false,incognito:incognitoActive()};
              if(args.download_dir)tab.pendingDownloadDir=String(args.download_dir);
              applyTabDownloadDir(tab);
              nextId+=1;tabs.push(tab);return tab;
            });
            localStorage.setItem(COUNTER_KEY,String(nextId));
            if(created.length){
              activeId=created[0].id;
              for(const other of tabs){if(other.view&&other.id!==activeId)tauri('browser_tab_hide',{label:other.label}).catch(()=>{});}
            }
            renderTabs();
            const entries=new Array(created.length);
            // Start at most two child WebViews at once and yield a real display frame between groups:
            // opening six heavy tabs together (and immediately the next six) starved both the UI and
            // the pages themselves. This is a pacing yield, not an FPS cap: the browser keeps its own
            // cadence and rAF follows whatever the monitor reports.
            const WAVE=2;
            for(let startIdx=0;startIdx<created.length;startIdx+=WAVE){
              await paceTabWave();
              const slice=created.slice(startIdx,startIdx+WAVE);
              await Promise.all(slice.map(async(tab,offset)=>{
                const i=startIdx+offset;
                try{
                  await loadTabParallel(tab,urls[i],i===0);
                  const idx=tabs.indexOf(tab);
                  if(mode==='none'){entries[i]={ok:true,tab_index:idx,tab_id:tab.id,title:tab.title,url:tab.url};return;}
                  const dom=await tauri('browser_tab_dom',{label:tab.label,action:mode,selector:null,text:null,key:null,script:null,max_chars:null,files:null});
                  entries[i]={ok:true,tab_index:idx,tab_id:tab.id,title:tab.title,url:tab.url,data:dom};
                }catch(err){
                  entries[i]={ok:false,tab_index:tabs.indexOf(tab),tab_id:tab.id,url:String(urls[i]||''),error:String(err&&err.message||err)};
                }
              }));
              await paceTabWave();
            }
            renderTabs();renderInput();if(open)syncBounds();
            if(open&&!agentControlLocked)setState(uiText('Visible'));
            result={tab_count:tabs.length,active_index:tabs.findIndex(t=>t.id===activeId),results:entries};
          }else if(action==='read_tabs'){
            const mode=args.mode==='snapshot'?'snapshot':'text';
            let targets=[];
            if(Array.isArray(args.tab_indices)&&args.tab_indices.length){
              for(const rawIdx of args.tab_indices){
                const idx=Number(rawIdx);
                if(!Number.isInteger(idx)||idx<0||idx>=tabs.length)throw new Error('Tab index out of range (0..'+(Math.max(0,tabs.length-1))+').');
                if(!targets.includes(tabs[idx]))targets.push(tabs[idx]);
              }
            }else{
              targets=tabs.filter(t=>t.view);
            }
            if(!targets.length)throw new Error('No loaded browser tabs are open to read.');
            if(open)setState(uiText('Agente'));
            const entries=await Promise.all(targets.map(async tab=>{
              const idx=tabs.indexOf(tab);
              if(!tab.view)return {ok:false,tab_index:idx,tab_id:tab.id,title:tab.title||'',url:tab.url||'',error:'Tab has no loaded page.'};
              try{
                const dom=await tauri('browser_tab_dom',{label:tab.label,action:mode,selector:null,text:null,key:null,script:null,max_chars:null,files:null});
                return {ok:true,tab_index:idx,tab_id:tab.id,title:tab.title||dom?.title||'',url:tab.url||dom?.url||'',data:dom};
              }catch(err){
                return {ok:false,tab_index:idx,tab_id:tab.id,title:tab.title||'',url:tab.url||'',error:String(err&&err.message||err)};
              }
            }));
            if(open&&!agentControlLocked)setState(uiText('Visible'));
            result={tab_count:tabs.length,active_index:tabs.findIndex(t=>t.id===activeId),results:entries};
          }else if(action==='tabs'){
            const tabAction=String(args.tab_action||'list').toLowerCase();
            if(tabAction==='list'){
              result=tabsSnapshot();
            }else if(tabAction==='new'){
              const tab=newTab('',true);
              if(args.download_dir)applyTabDownloadDir(tab,args.download_dir);
              if(args.url){
                const ok=await navigateTab(tab,String(args.url),true);
                if(!ok)throw new Error('Could not open page: '+String(args.url||''));
              }else{
                activateTab(tab.id);
              }
              result={created:true,url:tab.url||'',...tabsSnapshot()};
            }else if(tabAction==='switch'){
              const idx=Number(args.tab_index);
              if(!Number.isInteger(idx)||idx<0||idx>=tabs.length)throw new Error('Tab index out of range (0..'+(Math.max(0,tabs.length-1))+').');
              const target=tabs[idx];
              activateTab(target.id);
              if(target.view){await refreshTab(target);if(agentControlLocked)guardPage(target,true);}
              result={switched:true,title:target.title||'',url:target.url||'',...tabsSnapshot()};
            }else if(tabAction==='close'){
              const idx=args.tab_index==null?tabs.findIndex(t=>t.id===activeId):Number(args.tab_index);
              if(!Number.isInteger(idx)||idx<0||idx>=tabs.length)throw new Error('Tab index out of range (0..'+(Math.max(0,tabs.length-1))+').');
              closeTab(tabs[idx].id,true);
              result={closed:true,...tabsSnapshot()};
            }else{
              throw new Error('Unsupported tab action. Use list, new, switch, or close.');
            }
          }else if(action==='close'){
            closeDock();setAgentControl(false);markAgentUse(false,true);result={open:false,url:'',released:true};
          }else{
            const tab=resolveTargetTab(args);
            if(!tab||!tab.view)throw new Error('No page is open in that browser tab. Use action="open" or action="search" first.');
            if(args.download_dir)applyTabDownloadDir(tab,args.download_dir);
            if(open)setState(uiText('Agente'));
            if(action==='snapshot'||action==='text'||action==='click'||action==='fill'||action==='press'||action==='eval'||action==='upload'||action==='scroll'){
              const prevUrl=tab.url||'';
              const domText=action==='scroll'?(args.direction??args.text??'down'):(args.text??null);
              result=await tauri('browser_tab_dom',{label:tab.label,action,selector:args.selector??null,text:domText,key:args.key??null,script:args.script??null,max_chars:args.max_chars??null,files:args.files??null});
              const idx=tabs.indexOf(tab);
              if((action==='snapshot'||action==='text')&&result&&typeof result==='object'&&tabs.length>1&&idx>=0){
                result.tab_index=idx;result.tab_count=tabs.length;
              }
              if(action==='upload'){await new Promise(resolve=>setTimeout(resolve,200));if(agentControlLocked)guardPage(tab,true);}
            if(action==='click'||(action==='press'&&(!args.key||args.key==='Enter'))){
              await new Promise(resolve=>setTimeout(resolve,350));await waitReady(tab);await refreshTab(tab);
              if(agentControlLocked)guardPage(tab,true);
              if(result&&typeof result==='object'&&tab.url&&tab.url!==prevUrl){
                result.navigated=true;result.url=tab.url;
                if(action==='press')result.submitted=true;
              }
            }
            if(['click','press','reload','back','forward','snapshot','text'].includes(action))result=await attachDownloads(tab,result);
            }else if(action==='back'||action==='forward'||action==='reload'){
              await tauri('browser_tab_'+action,{label:tab.label});await new Promise(resolve=>setTimeout(resolve,350));await waitReady(tab);await refreshTab(tab);if(agentControlLocked)guardPage(tab,true);if(open)syncBounds();
              result={open:true,url:tab.url,tab_index:tabs.indexOf(tab),tab_count:tabs.length};
            }else throw new Error('Unsupported browser action.');
            if(open&&!agentControlLocked)setState(uiText('Visible'));
          }
        }
        if(agentControlStopped&&stoppedBridgeId===item.id)return;
      }catch(caught){
        if(agentControlStopped&&stoppedBridgeId===item.id)return;
        error=String(caught&&caught.message||caught);
        if(open&&!agentControlLocked)setState(uiText('Visible'));
      }
      finally{
        bridgeActive=false;bridgeCurrent=null;
      }
      if(agentControlStopped&&stoppedBridgeId===item.id)return;
      try{await fetch('/api/harness/browser/result',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:item.id,result,error})});}catch{}
      if(error)setStatus(error);
    }
    async function pollBridge(){
      window.__VAL_BRIDGE.polls++;window.__VAL_BRIDGE.tauri=hasTauri();
      try{
        const response=await fetch('/api/harness/browser/pending',{cache:'no-store'});
        if(response.ok){const data=await response.json();for(const item of data.items||[]){window.__VAL_BRIDGE.took++;window.__VAL_BRIDGE.last=item.action;await bridgeCommand(item);}}
      }catch(error){window.__VAL_BRIDGE.error=String(error&&error.message||error);}
      setTimeout(pollBridge,400);
    }
    if(hasTauri())setTimeout(pollBridge,800);
  }
})();
