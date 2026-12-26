/* ---------- markdown + código ---------- */
function escHTML(s) { return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }

function mdImageSrc(raw) {
  const value = String(raw || '').trim().replace(/^["']|["']$/g, '').trim();
  if (!value) return '';
  if (/^(?:data:image\/(?:png|jpe?g|webp|gif|bmp);base64,|https?:\/\/|blob:)/i.test(value)) return value;
  if ((/^[a-z][a-z0-9+.-]*:/i.test(value) && !/^[a-z]:[\\/]/i.test(value)) || typeof activeChatId !== 'function' || !activeChatId()) return '';
  return '/api/v1/files/image?conversation_id=' + encodeURIComponent(activeChatId()) + '&path=' + encodeURIComponent(value);
}
function mdImageSize(attrs) {
  const m = String(attrs || '').toLowerCase().match(/(?:^|[\s,])(?:size\s*=\s*|\.)?(small|normal|large)\b/);
  return m ? m[1] : '';
}
const MD_IMAGE_TOKEN = /!\[[^\]]*\]\((?:<[^>\n]+>|[^)\n]+)\)(?:[ \t]*\{[^{}\n]*\})?/g;
function mdImageLineHTML(line) {
  const trimmed = String(line || '').trim();
  if (!trimmed) return null;
  const tokens = trimmed.match(MD_IMAGE_TOKEN) || [];
  if (!tokens.length || trimmed.replace(MD_IMAGE_TOKEN, '').trim()) return null;
  const rendered = tokens.map(inlineMD);
  // Reject lines containing non-rendered schemes (e.g. javascript:, ftp:) so plain text never wraps as a gallery.
  if (rendered.some(part => !part.startsWith('<img class="md-image'))) return null;
  return { count: rendered.length, html: rendered.join('') };
}
function inlineMD(s) {
  const codes = [], links = [], images = [];
  const rawCodes = [];
  let text = String(s).replace(/`([^`]+)`/g, (_, code) => {
    rawCodes.push('`' + code + '`');
    return "\u0000" + (codes.push(escHTML(code))-1) + "\u0000";
  });
  const restoreRawCodes = value => String(value || '').replace(/\u0000(\d+)\u0000/g, (_, i) => rawCodes[+i]);
  text = text.replace(/!\[([^\]]*)\]\((?:<([^>\n]+)>|([^)\n]+))\)(?:[ \t]*\{([^{}\n]*)\})?/g, (whole, alt, angled, plain, attrs) => {
    const src = mdImageSrc(restoreRawCodes(angled ?? plain));
    if (!src) return whole;
    const title = escHTML(restoreRawCodes(alt || ''));
    const size = mdImageSize(restoreRawCodes(attrs));
    const cls = 'md-image' + (size && size !== 'normal' ? ' size-' + size : '');
    return "\u0002" + (images.push('<img class="' + cls + '" src="' + escHTML(src) + '" alt="' + title + '" title="' + title + '" loading="lazy" draggable="false" tabindex="0" role="button">')-1) + "\u0002";
  });
  text = escHTML(text);
  text = text.replace(/\[([^\[\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (whole, label, url) => {
    // A code span inside a URL is still a NUL marker here; restoring its <code> later would put markup
    // inside href and could break out of the attribute. Leave such a link as plain text.
    if(url.includes("\u0000"))return whole;
    return "\u0001" + (links.push('<a target="_blank" rel="noopener noreferrer" href="' + url.replace(/"/g, "&quot;").replace(/'/g, "&#39;") + '">' + label + '</a>')-1) + "\u0001";
  })
    .replace(/~~([^~]+)~~/g, "<del>$1</del>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>").replace(/\*([^*]+)\*/g, "<em>$1</em>");
  return text.replace(/\u0001(\d+)\u0001/g, (_, i) => links[+i]).replace(/\u0000(\d+)\u0000/g, (_, i) => "<code>" + codes[+i] + "</code>").replace(/\u0002(\d+)\u0002/g, (_, i) => images[+i]);
}
function mdHTML(text) {
  const lines = text.split(/\r?\n/); let html = "", list = "", quoteLines = [], lastWasBlock = true, pendingBreak = false;
  const closeList = () => { if (list) { html += "</"+list+">"; list = ""; lastWasBlock = true; } };
  const closeQuote = () => { if (quoteLines.length) { html += "<blockquote>"+quoteLines.map(inlineMD).join("<br>")+"</blockquote>"; quoteLines = []; lastWasBlock = true; } };
  const flushBreak = () => { if (pendingBreak && !lastWasBlock && html) html += "<br>"; pendingBreak = false; };
  const cells = line => {
    let s=line.trim();
    if(s.startsWith("|"))s=s.slice(1);
    if(s.endsWith("|")&&!s.endsWith("\\|"))s=s.slice(0,-1);
    const out=[];let cell="",code=false;
    for(let i=0;i<s.length;i++){
      const ch=s[i];
      if(ch==="\\"&&s[i+1]==="|"){cell+="|";i++;continue;}
      if(ch==="`"){code=!code;cell+=ch;continue;}
      if(ch==="|"&&!code){out.push(cell.trim());cell="";continue;}
      cell+=ch;
    }
    out.push(cell.trim());
    return out;
  };
  for (let i=0; i<lines.length; i++) {
    const line = lines[i];
    if (!line.trim()) { closeQuote(); closeList(); pendingBreak = true; continue; }
    if (line.includes("|") && i+1 < lines.length && /^\s*\|?\s*:?-{3,}:?\s*\|/.test(lines[i+1])) {
      closeQuote(); closeList(); pendingBreak = false;
      html += '<div class="table-wrap"><table><thead><tr>'+cells(line).map(c => "<th>"+inlineMD(c)+"</th>").join("")+"</tr></thead><tbody>"; i++;
      while (i+1<lines.length && lines[i+1].includes("|") && lines[i+1].trim()
             && !/^\s*(?:#{1,6}\s|>|[-*+]\s|\d+[.)]\s|```|~~~)/.test(lines[i+1])) { i++; html += "<tr>"+cells(lines[i]).map(c => "<td>"+inlineMD(c)+"</td>").join("")+"</tr>"; }
      html += "</tbody></table></div>"; lastWasBlock = true; continue;
    }
    if (/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
      closeQuote(); closeList(); pendingBreak = false;
      html += "<hr>"; lastWasBlock = true; continue;
    }
    if (/^>\s?/.test(line)) {
      closeList(); pendingBreak = false;
      quoteLines.push(line.replace(/^>\s?/, "")); continue;
    }
    closeQuote();
    const li = line.match(/^\s*(?:([-*])|(\d+)[.)])\s+(.*)$/);
    if (li) {
      pendingBreak = false;
      const kind = li[1] ? "ul" : "ol";
      // Keep the written number: a numbered list split by a paragraph continues instead of restarting at 1.
      const start = kind === "ol" && Number(li[2]) > 1 ? ' start="'+Math.min(Number(li[2]), 99999)+'"' : "";
      if (list !== kind) { closeList(); list = kind; html += "<"+kind+start+">"; }
      const task = li[1] ? li[3].match(/^\[([ xX])\]\s+(.*)$/) : null;
      if (task) {
        const checked = task[1].toLowerCase() === "x";
        html += '<li class="task-item"><span class="task-box'+(checked?' checked':'')+'" aria-hidden="true">'+(checked?'✓':'')+'</span><span>'+inlineMD(task[2])+'</span></li>';
      } else {
        html += "<li>"+inlineMD(li[3])+"</li>";
      }
      lastWasBlock = true; continue;
    }
    closeList();
    const h = line.match(/^(#{1,6})\s+(.*)$/);
    if (h) {
      pendingBreak = false;
      const lv = Math.min(6, h[1].length + 1);
      html += `<h${lv}>`+inlineMD(h[2])+`</h${lv}>`;
      lastWasBlock = true;
    } else {
      const prevBlank = i === 0 || !lines[i-1].trim();
      const firstImg = prevBlank ? mdImageLineHTML(line) : null;
      if (firstImg) {
        let j = i + 1, count = firstImg.count, parts = [firstImg.html];
        while (j < lines.length) {
          const nextImg = mdImageLineHTML(lines[j]);
          if (!nextImg) break;
          count += nextImg.count; parts.push(nextImg.html); j++;
        }
        const nextBlank = j >= lines.length || !lines[j].trim();
        if (count >= 2 && nextBlank) {
          flushBreak();
          html += '<div class="md-gallery">' + parts.join('') + '</div>';
          lastWasBlock = true;
          i = j - 1;
          continue;
        }
      }
      flushBreak();
      html += "<div>"+inlineMD(line)+"</div>";
      lastWasBlock = false;
    }
  }
  closeQuote(); closeList(); return html;
}


const richViews=new WeakMap();
const STREAM_PLAIN_LIMIT=4000;
const PREVIEW_LANGS=new Set(['html','svg','javascript','css']);
function codeLanguage(label,code=''){
  const value=String(label||'').trim().split(/\s+/)[0].toLowerCase().replace(/^\{\.?|\}$/g,'');
  const aliases={htm:'html',html5:'html',xhtml:'html','text/html':'html','index.html':'html',js:'javascript',mjs:'javascript',node:'javascript','application/javascript':'javascript',py:'python',sh:'bash','image/svg+xml':'svg'};
  if(value)return aliases[value]||value;
  const start=code.trimStart();
  if(/^<svg\b/i.test(start))return 'svg';
  if(/^<!doctype\s+html\b|^<(?:html|head|body|div|main|section|style|script)\b/i.test(start))return 'html';
  return '';
}
function rawCodeEnd(text,start,root){
  // Skip raw-text elements, comments and CDATA, preserving exact source offsets.
  const tags=/<!--[\s\S]*?(?:-->|$)|<!\[CDATA\[[\s\S]*?(?:\]\]>|$)|<(script|style|textarea|title)\b[^>]*>[\s\S]*?(?:<\/\1\s*>|$)|<\/?([a-z][\w:-]*)\b(?:[^"'<>]|"[^"]*"|'[^']*')*>/gi;
  tags.lastIndex=start;let match,depth=0;
  while((match=tags.exec(text))){
    if(match[1]){
      if(match.index===start&&match[1].toLowerCase()===root)return {end:tags.lastIndex,complete:new RegExp('</'+root+'\\s*>$','i').test(match[0])};
      continue;
    }
    if(!match[2]||match[2].toLowerCase()!==root)continue;
    const closing=/^<\//.test(match[0]),selfClosing=/\/>$/.test(match[0]);
    if(closing){if(root==='html'||--depth<=0)return {end:tags.lastIndex,complete:true};}
    else if(!selfClosing)depth++;
    else if(depth===0)return {end:tags.lastIndex,complete:true};
  }
  return {end:text.length,complete:false};
}
function splitRawCode(text,streaming,baseOffset=0){
  const result=[],roots=/<!doctype\s+html\b[^>]*>|<(html|svg|head|body|main|section|article|div|form|style|script)\b(?:[^"'<>]|"[^"]*"|'[^']*')*>/gi;
  let offset=0,match;
  while((match=roots.exec(text))){
    const lineStart=text.lastIndexOf('\n',match.index-1)+1;
    if(text.slice(lineStart,match.index).trim())continue;
    const root=(match[1]||'html').toLowerCase(),end=rawCodeEnd(text,match.index,root);
    if(match.index>offset)result.push({kind:'text',text:text.slice(offset,match.index),start:baseOffset+offset});
    const trailing=/^\r?\n/.exec(text.slice(end.end));if(trailing)end.end+=trailing[0].length;
    result.push({kind:'code',lang:root==='svg'?'svg':'html',text:text.slice(match.index,end.end),partial:streaming&&!end.complete,raw:true,start:baseOffset+match.index});
    offset=end.end;roots.lastIndex=offset;if(offset===text.length)break;
  }
  if(offset<text.length)result.push({kind:'text',text:text.slice(offset),start:baseOffset+offset});
  if(!result.length&&text)result.push({kind:'text',text,start:baseOffset});
  // Infer other unfenced languages only for source-only messages.
  if(result.length===1&&result[0].kind==='text'){
    const source=text.trimStart();let lang='';
    if(/^(?:#!.*python[^\n]*\n|(?:from\s+[\w.]+\s+import\s+|import\s+\w+|(?:async\s+)?def\s+\w+\s*\())/.test(source))lang='python';
    else if(/^(?:(?:export\s+)?(?:async\s+)?function\s+\w+\s*\(|(?:const|let|var)\s+[\w$]+\s*=)/.test(source))lang='javascript';
    else if(/^(?::root|[.#][\w-]+)\s*\{/.test(source)&&/:\s*[^;\n]+;/.test(source))lang='css';
    if(lang)result[0]={kind:'code',lang,text,partial:streaming,raw:true,start:baseOffset};
  }
  return result;
}
function richSegments(text,streaming=false){
  const result=[],fences=/^[ \t]{0,3}(\x60{3,}|~{3,})([^\r\n]*)\r?\n/gm;
  let offset=0,match;
  while((match=fences.exec(text))){
    if(match.index<offset)continue;
    if(match.index>offset)result.push(...splitRawCode(text.slice(offset,match.index),streaming,offset));
    const marker=match[1],bodyStart=fences.lastIndex;
    const closer=new RegExp('^[ \\t]{0,3}'+marker[0]+'{'+marker.length+',}[ \\t]*(?:\\r?\\n|$)','gm');
    closer.lastIndex=bodyStart;const end=closer.exec(text),code=text.slice(bodyStart,end?end.index:text.length);
    result.push({kind:'code',lang:codeLanguage(match[2],code),text:code,partial:streaming&&!end,start:match.index});
    offset=end?closer.lastIndex:text.length;fences.lastIndex=offset;if(offset===text.length)break;
  }
  if(offset<text.length)result.push(...splitRawCode(text.slice(offset),streaming,offset));
  const merged=[];
  for(const part of result){
    const last=merged.at(-1),gap=merged.at(-2);
    if(part.kind==='code'&&part.raw&&last?.kind==='code'&&last.raw&&last.lang===part.lang){last.text+=part.text;last.partial=part.partial;}
    else if(part.kind==='code'&&part.raw&&last?.kind==='text'&&!last.text.trim()&&gap?.kind==='code'&&gap.raw&&gap.lang===part.lang){gap.text+=last.text+part.text;gap.partial=part.partial;merged.pop();}
    else merged.push(part);
  }
  return merged;
}
function setLiveText(element, value) {
  const node = element.firstChild;
  if (node?.nodeType === Node.TEXT_NODE && node === element.lastChild) {
    if (value === node.data) return;
    if (value.startsWith(node.data)) {
      node.appendData(value.slice(node.length));
      return;
    }
  }
  element.textContent = value;
}
function codeBlock(lang,code,partial=false){
  const wrap=document.createElement('div');wrap.className='codeblock';
  const head=document.createElement('div');head.className='codehead';
  head.innerHTML='<span class="lang"></span><span class="code-progress" hidden>En curso</span><button class="fold" type="button" hidden>Contraer</button><button class="copy" type="button">Copiar</button><button class="save" type="button" title="Guardar el bloque en un fichero y comprobar que arranca">Guardar</button><button class="eye" type="button" title="Abrir visor de código">Ver código</button><button class="preview" type="button">Vista previa</button>';
  head.querySelector('.code-progress').textContent=uiText('En curso');
  const foldButton=head.querySelector('.fold');foldButton.textContent=uiText('Contraer');
  head.querySelector('.copy').textContent=uiText('Copiar');
  const saveButton=head.querySelector('.save');saveButton.textContent=uiText('Guardar');saveButton.title=uiText('Guardar el bloque en un fichero y comprobar que arranca');
  const eyeButton=head.querySelector('.eye');eyeButton.textContent=uiText('Ver código');eyeButton.title=uiText('Abrir visor de código');
  head.querySelector('.preview').textContent=uiText('Vista previa');
  const pre=document.createElement('pre'),source=document.createElement('code');pre.append(source);
  const saveRow=document.createElement('div');saveRow.className='saverow';saveRow.hidden=true;
  wrap.append(head,saveRow,pre);
  foldButton.onclick=()=>{
    const folded=wrap.classList.toggle('folded');
    foldButton.textContent=uiText(folded?'Expandir':'Contraer');
    foldButton.setAttribute('aria-expanded',String(!folded));
  };
  wrap._setCode=(language,value,incomplete)=>{
    wrap._codeSource={lang:codeLanguage(language,value),code:value,partial:incomplete};
    const trimmed=String(value||'').replace(/\r?\n$/,'');
    const lines=trimmed?trimmed.split(/\r?\n/).length:0;
    const baseLang=wrap._codeSource.lang||uiText('código');
    head.querySelector('.lang').textContent=lines>0?`${baseLang} · ${lines} ${uiText(lines===1?'línea':'líneas')}`:baseLang;
    head.querySelector('.code-progress').hidden=!incomplete;
    foldButton.hidden=lines<18;
    head.querySelector('.preview').hidden=!PREVIEW_LANGS.has(wrap._codeSource.lang);
    setLiveText(source, value);
    refreshOpenViewer(wrap);
  };
  head.querySelector('.copy').onclick=()=>navigator.clipboard.writeText(wrap._codeSource.code).then(()=>{head.querySelector('.copy').textContent=uiText('Copiado');setTimeout(()=>head.querySelector('.copy').textContent=uiText('Copiar'),1200);}).catch(()=>note('No se pudo copiar. Selecciona el código y pulsa Ctrl+C.'));
  head.querySelector('.eye').onclick=()=>openViewer(wrap._codeSource.lang,wrap._codeSource.code,wrap);
  head.querySelector('.preview').onclick=()=>{openViewer(wrap._codeSource.lang,wrap._codeSource.code,wrap);previewViewer();};
  // Guardar lo hace el harness, no el modelo: escribe el fichero y comprueba de verdad que
  // arranca. Si falla, el error se convierte en la orden de corrección (con la ruta ya dicha).
  head.querySelector('.save').onclick=()=>{
    if(!saveRow.hidden){saveRow.hidden=true;return;}
    saveRow.hidden=false;saveRow.replaceChildren();
    const lang=(wrap._codeSource||{}).lang||'';
    const nombre=({html:'index.html',css:'styles.css',javascript:'script.js',python:'main.py',json:'data.json',typescript:'main.ts',ts:'main.ts',markdown:'notes.md',bash:'script.sh'})[lang]||'archivo.txt';
    const inp=document.createElement('input');inp.type='text';inp.className='savepath';inp.value=nombre;
    inp.title=uiText('Ruta relativa dentro de la carpeta de trabajo del agente (absoluta solo con "Toda la PC")');
    const go=document.createElement('button');go.type='button';go.textContent=uiText('Guardar y comprobar');
    const salida=document.createElement('span');salida.className='saveout';
    go.onclick=async()=>{
      go.disabled=true;salida.dataset.bad='';salida.textContent=uiText('Comprobando…');saveRow.querySelector('.save-fix-btn')?.remove();
      try{
        const r=await fetch('/api/save',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({path:inp.value.trim(),content:wrap._codeSource.code,conversation_id:activeChatId()})});
        let d={};try{d=await r.json();}catch{}
        if(!r.ok||d.error){salida.dataset.bad='1';salida.textContent=uiText('No se guardó:')+' '+(d.error||('HTTP '+r.status));return;}
        const v=d.verificacion||{};const ej=v.ejecucion||{};
        if(v.ok===null||v.checked===false){salida.textContent=uiText('Guardado en')+' '+d.path+'. '+uiText('Sin comprobar:')+' '+(v.avisos?.length?v.avisos:v.errores||[]).join(' · ');return;}
        if(v.ok){salida.textContent=uiText('Guardado en')+' '+d.path+' ('+d.bytes+' bytes): '+uiText('sintaxis sin errores')
          +(ej.ok?' '+uiText('y ejecutada en')+' '+ej.navegador+', '+ej.nodos+' '+uiText('nodos, sin errores de consola'):'')+'.';return;}
        salida.dataset.bad='1';
        salida.textContent=uiText('Guardado en')+' '+d.path+'. '+uiText('Errores de comprobación:')+' '+(v.errores||[]).join(' · ');
        const fix=document.createElement('button');fix.type='button';fix.className='save-fix-btn';fix.textContent=uiText('Que lo corrija');
        fix.onclick=()=>{
          if(refuseWhileBusy())return;
          $('#input').value='El archivo '+d.path+' presenta estos errores de comprobación: '+
            (v.errores||[]).join(' · ')+((v.avisos||[]).length?' Avisos: '+v.avisos.join(' · '):'')+
            '. Corrige el archivo existente, conserva el resto y verifica el cambio. Si faltan herramientas, muestra el cambio necesario.';
          saveRow.hidden=true;sendMsg();
        };
        saveRow.append(fix);
      }catch(e){salida.dataset.bad='1';salida.textContent=uiText('Fallo al guardar:')+' '+(e?.message||e);}
      finally{go.disabled=false;}
    };
    inp.onkeydown=ev=>{if(ev.key==='Enter'){ev.preventDefault();go.click();}else if(ev.key==='Escape'){ev.preventDefault();saveRow.hidden=true;}};
    saveRow.append(inp,go,salida);inp.focus();inp.select();
  };
  wrap._setCode(lang,code,partial);return wrap;
}
// Notices the core appends to a reply (agent.py) are written in Spanish, the interface's base language. The
// translator skips #chat, so only these known paragraphs are translated here; the model's own text never is.
const CORE_NOTES=['Se alcanzó el límite de rondas de herramientas. Las llamadas pendientes quedaron sin ejecutar.',
  'El modelo no pudo completar otra llamada. Las acciones pendientes quedaron sin ejecutar.',
  'El archivo quedó como borrador. Ábrelo en la llamada Guardar archivo para copiarlo o descargarlo.',
  'El modelo repitió el inicio de la llamada sin escribir argumentos. La llamada no se ejecutó.',
  'La llamada quedó interrumpida por el límite de generación. La llamada no se ejecutó.',
  'El modelo emitió una llamada con formato o argumentos inválidos. La llamada no se ejecutó.',
  'No he ejecutado `{}` porque denegaste el permiso. Dime cómo quieres continuar.',
  'No se pudo guardar el archivo. Puedes copiarlo o descargarlo desde la llamada Guardar archivo.',
  'Borrador conservado en {}.'].map(key=>new RegExp('^'+key.split('{}').map(part=>part.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).join('[\\s\\S]+?')+'$'));
const CORE_CUT=/^\(Se cortó la respuesta: ([\s\S]+?)\. ((?:No se guardó nada|Lo guardado en este turno)[\s\S]*)\)$/;
function coreNote(block){
  const i18n=globalThis.VALI18n,text=block.trim();
  if(!i18n||i18n.language==='es'||!text)return block;
  const cut=text.match(CORE_CUT);
  if(cut){const T=value=>i18n.t(value);const motive=cut[1].replace(/^(\d+) /,'{} ');const count=cut[1].match(/^\d+/)?.[0]||'';
    const said=T(motive).replace('{}',count);
    return T('(Se cortó la respuesta: {}. {})').replace('{}',()=>said).replace('{}',()=>T(cut[2]));}
  return CORE_NOTES.some(pattern=>pattern.test(text))?i18n.t(text):block;
}
function paintProseBlock(block,source,streaming,live,livePlain=false){
  // A live Think block (livePlain) or long live block is appended as plain text (O(1) DOM per frame) and formatted once it closes or the reply ends.
  if(streaming&&live&&(livePlain||source.length>STREAM_PLAIN_LIMIT)){
    if(!block.plain){
      block.node.className='stream-plain';block.plain=true;block.node.textContent='';block.source='';
    }
    if(block.source!==source){setLiveText(block.node,source);block.source=source;}
    return;
  }
  if(block.plain||block.source!==source){
    if(block.plain){block.node.className='';block.plain=false;}
    block.node.innerHTML=mdHTML(source);
    block.source=source;
  }
}
function renderMarkdownProse(view,text,streaming=false,livePlain=false){
  if(view.node.className!=='markdown-prose')view.node.className='markdown-prose';
  const previous=view.proseBlocks||[];
  const liveBlock=previous.at(-1);
  // The live plain block is append-only: skip splitting and scanning the whole paragraph on every update.
  if(streaming&&liveBlock?.plain&&typeof view.lastText==='string'&&(livePlain||text.length>STREAM_PLAIN_LIMIT)&&text.startsWith(view.lastText)){
    const added=text.slice(view.lastText.length);
    if(!/\r?\n[ \t]*\r?\n/.test(view.lastText.slice(-2)+added)){
      const node=liveBlock.node.firstChild;
      if(node?.nodeType===3&&node===liveBlock.node.lastChild){
        if(added){node.appendData(added);liveBlock.source=(liveBlock.source||'')+added;}
      }else{
        paintProseBlock(liveBlock,text.slice(view.lastTailOffset||0),streaming,true,livePlain);
      }
      view.lastText=text;
      return;
    }
  }
  // Fast incremental path while streaming: when text only grew at the end, keep all prior paragraphs untouched
  // and only re-parse from the start of the last paragraph (turns O(N^2) streaming into O(1) per frame).
  if(streaming&&previous.length>0&&typeof view.lastText==='string'&&text.startsWith(view.lastText)){
    const tailStart=view.lastTailOffset||0;
    const tailBlocks=text.slice(tailStart).split(/\r?\n[ \t]*\r?\n/).map(coreNote);
    const keepCount=previous.length-1;
    const next=previous.slice(0,keepCount);
    const rawTail=text.slice(tailStart);
    const sepRe=/\r?\n[ \t]*\r?\n/g;
    const rawParts=[];let m,p=0;
    while((m=sepRe.exec(rawTail))){rawParts.push({start:tailStart+p,len:m.index-p});p=m.index+m[0].length;}
    rawParts.push({start:tailStart+p,len:rawTail.length-p});
    tailBlocks.forEach((source,i)=>{
      const idx=keepCount+i;
      const block=previous[idx]||{node:document.createElement('div')};
      paintProseBlock(block,source,streaming,i===tailBlocks.length-1,livePlain);
      if(view.node.childNodes[idx]!==block.node)view.node.insertBefore(block.node,view.node.childNodes[idx]||null);
      next.push(block);
    });
    while(view.node.childNodes.length>next.length)view.node.lastChild.remove();
    view.proseBlocks=next;
    view.lastText=text;
    view.lastTailOffset=rawParts.at(-1)?.start??tailStart;
    return;
  }
  const blocks=text.split(/\r?\n[ \t]*\r?\n/).map(coreNote),next=[];
  const sepRe=/\r?\n[ \t]*\r?\n/g;let m,lastStart=0;
  while((m=sepRe.exec(text)))lastStart=m.index+m[0].length;
  blocks.forEach((source,index)=>{
    const block=previous[index]||{node:document.createElement('div')};
    paintProseBlock(block,source,streaming,index===blocks.length-1,livePlain);
    if(view.node.childNodes[index]!==block.node)view.node.insertBefore(block.node,view.node.childNodes[index]||null);
    next.push(block);
  });
  while(view.node.childNodes.length>next.length)view.node.lastChild.remove();
  view.proseBlocks=next;
  view.lastText=text;
  view.lastTailOffset=lastStart;
}
const richStreamCache=new WeakMap();
function renderRich(el,text,{streaming=false,livePlain=false}={}){
  el.classList.add('md');text=String(text||'');
  const previous=richViews.get(el)||[],cache=richStreamCache.get(el);
  let parts=null,prefixCount=0;
  // Single growing prose paragraph (long reasoning): skip rescanning all text when the new tail cannot open a code block or raw HTML.
  if(streaming&&cache?.singleText&&previous.length===1&&text.startsWith(cache.text)){
    const probe=cache.text.slice(-16)+text.slice(cache.text.length);
    if(!/(?:^|\n)[ \t]{0,3}(?:```|~~~)|<!doctype\s+html\b|<(?:html|svg|head|body|main|section|article|div|form|style|script)\b/i.test(probe))parts=[{kind:'text',text,start:0}];
  }
  // While streaming, reuse closed leading segments when text only appends to the tail.
  if(!parts){
    if(streaming&&cache&&previous.length>0&&text.startsWith(cache.text)&&cache.tailOffset>0&&cache.tailOffset<=text.length){
      const tailParts=richSegments(text.slice(cache.tailOffset),true).map(p=>({...p,start:p.start+cache.tailOffset}));
      parts=[...cache.closedParts,...tailParts];
      prefixCount=cache.closedParts.length;
    }else{
      parts=richSegments(text,streaming);
    }
  }
  const next=[];
  for(let index=0;index<parts.length;index++){
    const part=parts[index];
    let view=previous[index];
    if(index<prefixCount&&view&&view.kind===part.kind&&view.lang===part.lang&&view.text===part.text){
      next.push(view);
      continue;
    }
    if(!view||view.kind!==part.kind||view.lang!==part.lang)view={kind:part.kind,lang:part.lang,node:part.kind==='code'?codeBlock(part.lang,part.text,part.partial):document.createElement('div')};
    if(view.text!==part.text||view.streaming!==streaming||view.partial!==part.partial||view.livePlain!==livePlain){
      if(part.kind==='code')view.node._setCode(part.lang,part.text,part.partial);
      else renderMarkdownProse(view,part.text,streaming,livePlain);
      view.text=part.text;view.streaming=streaming;view.partial=part.partial;view.livePlain=livePlain;
    }
    if(el.childNodes[index]!==view.node)el.insertBefore(view.node,el.childNodes[index]||null);
    next.push(view);
  }
  while(el.childNodes.length>next.length)el.lastChild.remove();
  richViews.set(el,next);
  if(streaming&&parts.length>1){
    // Compute the exact character offset where the last segment begins so the next tick only parses the tail (prose or fenced code).
    const last=parts.at(-1);
    const tailOffset=last&&Number.isInteger(last.start)&&last.start>0&&!last.raw?last.start:(last&&last.kind==='text'?text.lastIndexOf(last.text):-1);
    const validEnd=last&&(tailOffset===last.start||tailOffset+last.text.length===text.length);
    if(tailOffset>0&&validEnd&&!parts.slice(0,-1).some(p=>p.partial)){
      richStreamCache.set(el,{text,tailOffset,closedParts:parts.slice(0,-1)});
    }else{
      richStreamCache.delete(el);
    }
  }else if(streaming&&parts.length===1&&parts[0].kind==='text'){
    richStreamCache.set(el,{text,singleText:true});
  }else{
    richStreamCache.delete(el);
  }
}
let viewerCode='',viewerLang='',viewerSource=null,viewerPreviewCode=null,viewerURL=null,viewerTicket=null,viewerWaiting=false;
function previewStatus(text='',error=false){
  const status=$('#vstatus');status.textContent=text;status.hidden=!text;status.dataset.error=String(error);
}
function clearPreview(){
  viewerTicket=null;viewerWaiting=false;
  const old=$('#vframe'),frame=document.createElement('iframe');
  frame.id='vframe';frame.title=uiText('Vista previa del código');frame.setAttribute('sandbox','allow-scripts allow-modals');
  frame.style.display='none';old.replaceWith(frame);
  if(viewerURL){URL.revokeObjectURL(viewerURL);viewerURL=null;}
  previewStatus();
}
function refreshOpenViewer(source){
  if(viewerSource!==source||!$('#viewer').open)return;
  const value=source._codeSource;viewerCode=value.code;viewerLang=value.lang;
  $('#vcode').textContent=viewerCode;
  $('#vtitle').textContent=uiText('Código')+(viewerLang?' · '+viewerLang:'')+(value.partial?' · '+uiText('en curso'):'');
  $('#vtabPrev').textContent=uiText(viewerPreviewCode!==null&&viewerPreviewCode!==viewerCode?'Actualizar vista':'Vista previa');
  if(viewerWaiting&&!value.partial)previewViewer();
}
function openViewer(lang,code,source=null){
  viewerLang=codeLanguage(lang,code);viewerCode=code;viewerSource=source;viewerPreviewCode=null;
  hideHelp();closeChatControls(false);
  $('#vtitle').textContent=uiText('Código')+(viewerLang?' · '+viewerLang:'')+(source?._codeSource.partial?' · '+uiText('en curso'):'');
  clearPreview();$('#vcode').textContent=code;$('#vcode').style.display='block';
  $('#vtabPrev').hidden=!PREVIEW_LANGS.has(viewerLang);$('#vtabPrev').style.display='';$('#vtabPrev').textContent=uiText('Vista previa');
  $('#vtabCode').setAttribute('aria-pressed','true');$('#vtabPrev').setAttribute('aria-pressed','false');
  if(!$('#viewer').open)$('#viewer').showModal();
}
function previewViewer(){
  // Never run a half-written page/script. A requested preview opens once its
  // block is complete, without restarting a timer on every streamed token.
  clearPreview();
  $('#vtabCode').setAttribute('aria-pressed','false');$('#vtabPrev').setAttribute('aria-pressed','true');
  $('#vcode').style.display='none';
  if(viewerSource?._codeSource.partial){
    viewerWaiting=true;previewStatus(uiText('Esperando a que termine el bloque…'));return;
  }
  let doc=viewerCode;
  if(viewerLang==='svg')doc='<!doctype html><html><body>'+viewerCode+'</body></html>';
  else if(viewerLang==='css')doc='<!doctype html><html><head><style>'+viewerCode.replace(/<\/style/gi,'<\\/style')+'</style></head><body><h1>'+uiText('Vista previa')+'</h1><p>'+uiText('Texto de ejemplo.')+'</p><button>'+uiText('Botón')+'</button></body></html>';
  else if(viewerLang==='javascript'){
    const closeScript='<'+'/script>',source=viewerCode.replace(/<\/script/gi,'<\\/script');
    doc='<!doctype html><html><body><pre id="log" style="font:12px monospace;white-space:pre-wrap"></pre><script>(()=>{const output=(...a)=>{document.getElementById("log").textContent+=a.join(" ")+"\\n"};console.log=output;console.error=output;window.onerror=(m)=>output("Error: "+m);})();'+closeScript+'<script>'+source+closeScript+'</body></html>';
  }
  const ticket=crypto.randomUUID();viewerTicket=ticket;
  // The monitor belongs only to the local preview, not to the copied code or
  // model prompt. Opaque-origin sandboxing remains in place.
  const closeScript='<'+'/script>';
  const monitor='<script>(()=>{const send=(state,detail="")=>parent.postMessage({strataPreview:'+JSON.stringify(ticket)+',state,detail},"*");window.addEventListener("error",e=>send("error",e.message||"Error al ejecutar el código"));window.addEventListener("unhandledrejection",e=>send("error",String(e.reason?.message||e.reason||"Promesa rechazada")));window.addEventListener("DOMContentLoaded",()=>{const body=document.body,visible=body&&[...body.querySelectorAll("*")].some(e=>!e.matches("script,style,link,meta,template")&&e.getBoundingClientRect().width>0&&e.getBoundingClientRect().height>0);send(visible||body?.innerText.trim()?"ready":"empty");});})();'+closeScript;
  const opening=/<head\b[^>]*>/i.exec(doc)||/<html\b[^>]*>/i.exec(doc)||/<!doctype\b[^>]*>/i.exec(doc);
  doc=opening?doc.slice(0,opening.index+opening[0].length)+monitor+doc.slice(opening.index+opening[0].length):monitor+doc;
  const frame=$('#vframe');
  frame.style.display='block';
  previewStatus(uiText('Cargando vista previa…'));
  viewerPreviewCode=viewerCode;$('#vtabPrev').textContent=uiText('Vista previa');
  frame.onload=()=>{setTimeout(()=>{if(viewerTicket===ticket&&$('#vstatus').dataset.error!=='true'&&!$('#vstatus').hidden)previewStatus();},600);};
  // Serve via the local preview endpoint so Tauri's parent nonce CSP is not inherited by a blob: iframe
  // (which blocked inline <style> and <script> tags); sandbox="allow-scripts allow-modals" keeps an opaque origin.
  fetch('/api/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({html:doc})})
    .then(r=>r.ok?r.json():Promise.reject(new Error('preview_endpoint')))
    .then(data=>{
      if(viewerTicket!==ticket||!data?.url)return;
      frame.src=(window.VAL_CORE_BASE||'')+data.url;
    })
    .catch(()=>{
      if(viewerTicket!==ticket)return;
      viewerURL=URL.createObjectURL(new Blob([doc],{type:'text/html;charset=utf-8'}));
      frame.src=viewerURL;
    });
}
window.addEventListener('message',event=>{
  if(event.source!==$('#vframe').contentWindow||event.data?.strataPreview!==viewerTicket||!viewerTicket)return;
  if(event.data.state==='error')previewStatus(uiText('Error en la vista previa:')+' '+String(event.data.detail?uiText(event.data.detail):uiText('No se pudo ejecutar el código.')).slice(0,500),true);
  else if($('#vstatus').dataset.error!=='true'){
    if(event.data.state==='ready')previewStatus();
    else if(event.data.state==='empty')previewStatus(uiText('El bloque no contiene elementos visibles. Revisa que incluya el HTML completo.'));
  }
});
$('#vtabCode').onclick=()=>{viewerWaiting=false;previewStatus();$('#vcode').style.display='block';$('#vframe').style.display='none';$('#vtabCode').setAttribute('aria-pressed','true');$('#vtabPrev').setAttribute('aria-pressed','false');};
$('#vtabPrev').onclick=previewViewer;
$('#vcopy').onclick=()=>navigator.clipboard.writeText(viewerCode).then(()=>note('Código copiado.')).catch(()=>note('No se pudo copiar. Selecciona el código y pulsa Ctrl+C.'));
$('#vclose').onclick=()=>$('#viewer').close();
$('#viewer').addEventListener('close',()=>{clearPreview();viewerSource=null;viewerPreviewCode=null;});
