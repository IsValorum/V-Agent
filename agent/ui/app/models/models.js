/* Modelos: discover GGUF models on Hugging Face (stats, rendered README, verified download) and
   move models with their settings between V-Agent, LM Studio and Unsloth Studio. */
(()=>{
  const T=text=>typeof uiText==='function'?uiText(text):text;
  const api=(url,body)=>requestJSON(url,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const bytes=n=>{n=Number(n)||0;if(n<=0)return '0 GB';if(n<2**20)return uiNumber(Math.max(1,Math.round(n/1024)))+' KB';if(n<2**30)return uiNumber(Math.round(n/2**20))+' MB';return uiDecimal(n/2**30,n<10*2**30?2:1)+' GB';};
  const count=n=>{n=Number(n)||0;return n>=1e9?(n/1e9).toFixed(n>=1e10?0:1)+' B':n>=1e6?(n/1e6).toFixed(n>=1e7?0:1)+' M':n>=1e3?(n/1e3).toFixed(n>=1e4?0:1)+' k':String(n);};
  const paramCount=n=>{n=Number(n)||0;if(n>=1e9)return (n/1e9).toFixed(1).replace(/\.0$/,'')+'B';if(n>=1e6)return (n/1e6).toFixed(1).replace(/\.0$/,'')+'M';return count(n).replace(' ','');};
  const ctxCount=n=>{n=Number(n)||0;if(n>=1048576&&n%1048576===0)return (n/1048576)+'M';if(n>=1024&&n%1024===0)return (n/1024)+'K';return count(n);};
  const date=value=>{if(!value)return '';const d=new Date(value);return isNaN(d)?'':d.toLocaleDateString(window.VALI18n?.language||undefined,{year:'numeric',month:'short',day:'numeric'});};
  const icon=path=>'<svg viewBox="0 0 24 24" aria-hidden="true">'+path+'</svg>';
  const ICONS={models:'<path d="M12 3 4 7.5v9L12 21l8-4.5v-9L12 3Z"/><path d="m4 7.5 8 4.5 8-4.5M12 12v9"/>',down:'<path d="M12 4v11m-5-5 5 5 5-5M5 20h14"/>',heart:'<path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10Z"/>',
    clock:'<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',chip:'<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 3v3m6-3v3M9 18v3m6-3v3M3 9h3m-3 6h3m12-6h3m-3 6h3"/>',ext:'<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',search:'<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4 4"/>',
    folder:'<path d="M3 6.5A1.5 1.5 0 0 1 4.5 5h4.2l1.6 1.8H19.5A1.5 1.5 0 0 1 21 8.3v9.2a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5V6.5Z"/>',
    file:'<path d="M6 3.5h8l4 4V19a1.5 1.5 0 0 1-1.5 1.5h-10A1.5 1.5 0 0 1 5 19V5A1.5 1.5 0 0 1 6.5 3.5Z"/><path d="M14 3.5V7.5h4"/>',
    stack:'<path d="m12 3 8 4.5-8 4.5-8-4.5L12 3Z"/><path d="m4 12 8 4.5 8-4.5M4 16.5 12 21l8-4.5"/>',
    chev:'<path d="m9 6 6 6-6 6"/>'};
  let win=null,transfer=null,current=null,currentFolder='',hardware={vram_mib:0,ram_gib:0},jobs=[],jobsSeq=0,folder='',poll=0,searchTimer=0,scanData=null,searchSeq=0,detailSeq=0,scanSeq=0;
  const seenHubModels=new Set();
  const detailCache=new Map();

  // ---------------------------------------------------------------- README rendering (safe subset)
  const TAGS=new Set(['p','div','span','a','img','br','hr','h1','h2','h3','h4','h5','h6','ul','ol','li','table','thead','tbody','tfoot','tr','th','td','caption','colgroup','col','strong','em','b','i','u','s','del','code','pre','blockquote','details','summary','sup','sub','center','picture','source','kbd','small','dl','dt','dd','mark','figure','figcaption']);
  const ATTRS={a:['href','title'],img:['src','alt','width','height','title'],source:['srcset','media'],td:['colspan','rowspan','align'],th:['colspan','rowspan','align'],p:['align'],div:['align'],h1:['align'],h2:['align'],h3:['align'],h4:['align'],details:['open']};
  function absolute(url,repo,raw){
    url=String(url||'').trim();if(!url||/^(javascript|data|vbscript):/i.test(url))return '';
    if(/^https?:\/\//i.test(url))return url.replace(/^http:/i,'https:');
    if(url.startsWith('#'))return '';
    const clean=url.replace(/^\.?\//,'');
    return 'https://huggingface.co/'+repo+(raw?'/resolve/main/':'/blob/main/')+clean;
  }
  function rewriteAttrs(html,repo){
    return html.replace(/\b(src|href)=(["'])([^"']*)\2/gi,(_,attr,q,url)=>{
      const abs=absolute(url,repo,attr.toLowerCase()==='src');
      return abs?attr+'="'+esc(abs)+'"':'';
    });
  }
  function inline(text,repo){
    const slots=[];
    const stash=val=>'\u0000'+(slots.push(val)-1)+'\u0000';
    let out=esc(text).replace(/`([^`]+)`/g,(_,c)=>stash('<code>'+c+'</code>'));
    // Images first (including inside linked badges [![alt](img)](href))
    out=out.replace(/!\[([^\]]*)\]\(([^)\s]+(?:\([^)]*\)[^)\s]*)*)(?:\s+&quot;[^&]*&quot;)?\)/g,(_,alt,src)=>{
      const url=absolute(src.replace(/&amp;/g,'&'),repo,true);
      return url?stash('<img alt="'+alt+'" src="'+esc(url)+'">'):alt;
    });
    // Links (label may contain a stashed <img> badge)
    out=out.replace(/\[([^\]]+)\]\(([^)\s]+(?:\([^)]*\)[^)\s]*)*)(?:\s+&quot;[^&]*&quot;)?\)/g,(_,label,href)=>{
      const url=absolute(href.replace(/&amp;/g,'&'),repo,false);
      return url?stash('<a href="'+esc(url)+'">'+label+'</a>'):label;
    });
    // Bare URLs
    out=out.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g,(_,pre,url)=>pre+stash('<a href="'+url+'">'+url+'</a>'));
    // Inline HTML tags commonly used in HF READMEs (restored and sanitized later)
    out=out.replace(/&lt;(\/?(?:img|a|br|sup|sub|b|i|u|strong|em|span|kbd|small|code|picture|source|center|div|p|details|summary|hr|mark)\b(?:(?!&gt;|&lt;).)*?)&gt;/gi,(_,tag)=>{
      const decoded=tag.replace(/&quot;/g,'"').replace(/&#39;/g,"'").replace(/&amp;/g,'&');
      return stash('<'+rewriteAttrs(decoded,repo)+'>');
    });
    out=out.replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>').replace(/__([^_]+)__/g,'<strong>$1</strong>')
      .replace(/(^|[^*])\*([^*\s][^*]*)\*/g,'$1<em>$2</em>').replace(/~~([^~]+)~~/g,'<del>$1</del>');
    // Unwrap nested slots (e.g. linked badges [![...](...)](...))
    for(let pass=0;pass<3&&out.includes('\u0000');pass++){
      out=out.replace(/\u0000(\d+)\u0000/g,(_,i)=>slots[+i]??'');
    }
    return out;
  }
  function splitTableRow(line){
    let s=line.trim();
    if(s.startsWith('|'))s=s.slice(1);
    if(s.endsWith('|')&&!s.endsWith('\\|'))s=s.slice(0,-1);
    const out=[];let cur='',inCode=false;
    for(let i=0;i<s.length;i++){
      const ch=s[i];
      if(ch==='\\'&&s[i+1]==='|'&&!inCode){cur+='|';i++;continue;}
      if(ch==='`'){inCode=!inCode;cur+=ch;continue;}
      if(ch==='|'&&!inCode){out.push(cur.trim());cur='';continue;}
      cur+=ch;
    }
    out.push(cur.trim());
    return out;
  }
  function parseTableAligns(sepLine){
    return splitTableRow(sepLine).map(cell=>{
      const c=cell.trim();
      if(c.startsWith(':')&&c.endsWith(':'))return 'center';
      if(c.endsWith(':'))return 'right';
      if(c.startsWith(':'))return 'left';
      return '';
    });
  }
  const TABLE_SEP_RE=/^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$/;
  const WRAPPER_TAG_LINE_RE=/^\s*(?:<\/?(?:div|details|summary|center|section|figure|figcaption|picture|p)\b[^>]*>\s*)+$/i;
  function markdown(source,repo){
    source=String(source||'').replace(/\r\n?/g,'\n').replace(/^---\n[\s\S]*?\n---\n?/,'').replace(/<!--[\s\S]*?-->/g,'');
    const lines=source.split('\n');let html='',list=[],para=[];
    const flush=()=>{if(para.length){html+='<p>'+inline(para.join(' '),repo)+'</p>';para=[];}};
    const closeLists=(depth=0)=>{while(list.length>depth)html+='</'+list.pop().kind+'>';};
    for(let i=0;i<lines.length;i++){
      const line=lines[i];
      const fence=line.match(/^\s*(```|~~~)\s*([\w+-]*)/);
      if(fence){flush();closeLists();const body=[];i++;while(i<lines.length&&!lines[i].trim().startsWith(fence[1])){body.push(lines[i]);i++;}html+='<pre><code>'+esc(body.join('\n'))+'</code></pre>';continue;}
      // Standalone HTML container tags (<div align="center">, <details>, </details>, <summary>...</summary>):
      // emit the tag wrapper directly and keep parsing inner Markdown (tables, headings, lists, links)!
      if(WRAPPER_TAG_LINE_RE.test(line)){
        flush();closeLists();
        html+=rewriteAttrs(line,repo)+'\n';
        continue;
      }
      if(/^\s*<summary\b[^>]*>[\s\S]*<\/summary>\s*$/i.test(line)){
        flush();closeLists();
        html+=line.replace(/^(\s*<summary\b[^>]*>)([\s\S]*)(<\/summary>\s*)$/i,(_,open,inner,close)=>open+inline(inner,repo)+close)+'\n';
        continue;
      }
      // Raw HTML table blocks: keep the whole <table>...</table> intact even across blank lines
      if(/^\s*<table\b/i.test(line)){
        flush();closeLists();
        const block=[line];
        if(!/<\/table>/i.test(line)){
          while(i+1<lines.length){i++;block.push(lines[i]);if(/<\/table>/i.test(lines[i]))break;}
        }
        html+=rewriteAttrs(block.join('\n'),repo)+'\n';
        continue;
      }
      if(/^\s*<(?:h[1-6]|ul|ol|blockquote|hr|pre)\b/i.test(line)){
        flush();closeLists();
        const block=[line];
        while(i+1<lines.length&&lines[i+1].trim()&&!WRAPPER_TAG_LINE_RE.test(lines[i+1])){i++;block.push(lines[i]);}
        html+=rewriteAttrs(block.join('\n'),repo)+'\n';
        continue;
      }
      if(line.includes('|')&&i+1<lines.length&&TABLE_SEP_RE.test(lines[i+1])){
        flush();closeLists();
        const headers=splitTableRow(line);
        const aligns=parseTableAligns(lines[i+1]);
        const thAttr=idx=>aligns[idx]?' align="'+aligns[idx]+'"':'';
        html+='<table><thead><tr>'+headers.map((c,idx)=>'<th'+thAttr(idx)+'>'+inline(c,repo)+'</th>').join('')+'</tr></thead><tbody>';
        i++;
        while(i+1<lines.length&&lines[i+1].includes('|')&&lines[i+1].trim()&&!WRAPPER_TAG_LINE_RE.test(lines[i+1])){
          i++;
          const rowCells=splitTableRow(lines[i]);
          while(rowCells.length<headers.length)rowCells.push('');
          html+='<tr>'+rowCells.slice(0,Math.max(headers.length,rowCells.length)).map((c,idx)=>'<td'+thAttr(idx)+'>'+inline(c,repo)+'</td>').join('')+'</tr>';
        }
        html+='</tbody></table>';continue;
      }
      const heading=line.match(/^(#{1,6})\s+(.*?)\s*#*$/);
      if(heading){flush();closeLists();const level=Math.min(6,heading[1].length+1);html+='<h'+level+'>'+inline(heading[2],repo)+'</h'+level+'>';continue;}
      if(/^\s*([-*_])\s*\1\s*\1[\s\1]*$/.test(line)){flush();closeLists();html+='<hr>';continue;}
      const item=line.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
      if(item){
        flush();const depth=Math.floor(item[1].replace(/\t/g,'    ').length/2)+1,kind=/\d/.test(item[2])?'ol':'ul';
        while(list.length<depth){list.push({kind});html+='<'+kind+'>';}
        closeLists(depth);if(list[depth-1].kind!==kind){html+='</'+list.pop().kind+'>';list.push({kind});html+='<'+kind+'>';}
        html+='<li>'+inline(item[3].replace(/^\[( |x)\]\s*/i,(_,x)=>x.trim()?'☑ ':'☐ '),repo)+'</li>';continue;
      }
      if(/^\s*>/.test(line)){flush();closeLists();const quote=[];while(i<lines.length&&/^\s*>/.test(lines[i])){quote.push(lines[i].replace(/^\s*>\s?/,''));i++;}i--;html+='<blockquote>'+markdown(quote.join('\n'),repo)+'</blockquote>';continue;}
      if(!line.trim()){flush();closeLists();continue;}
      if(list.length&&/^\s{2,}\S/.test(line)){html=html.replace(/<\/li>$/,' '+inline(line.trim(),repo)+'</li>');continue;}
      closeLists();para.push(line.trim());
    }
    flush();closeLists();return html;
  }
  function sanitize(html){
    const doc=new DOMParser().parseFromString('<div>'+html+'</div>','text/html'),root=doc.body.firstChild;
    const walk=node=>{
      for(const child of [...node.childNodes]){
        if(child.nodeType===3)continue;
        if(child.nodeType!==1){child.remove();continue;}
        const tag=child.tagName.toLowerCase();
        if(!TAGS.has(tag)){if(['script','style','iframe','object','embed','form','input','button','textarea','select','svg','math','link','meta'].includes(tag))child.remove();else{walk(child);child.replaceWith(...child.childNodes);}continue;}
        const allowed=ATTRS[tag]||[];
        for(const attr of [...child.attributes]){
          const name=attr.name.toLowerCase();
          if(!allowed.includes(name)){child.removeAttribute(attr.name);continue;}
          if((name==='href'||name==='src')&&!/^https:\/\//i.test(attr.value))child.removeAttribute(attr.name);
          if(name==='srcset'&&!/^https:\/\//i.test(attr.value.trim()))child.removeAttribute(attr.name);
        }
        if(tag==='a'){child.target='_blank';child.rel='noopener noreferrer';}
        if(tag==='img'){child.loading='lazy';child.decoding='async';child.referrerPolicy='no-referrer';}
        walk(child);
      }
    };
    walk(root);
    for(const tbl of [...root.querySelectorAll('table')]){
      if(tbl.parentElement&&tbl.parentElement.classList.contains('hub-table-wrap'))continue;
      const wrap=doc.createElement('div');wrap.className='hub-table-wrap';
      tbl.replaceWith(wrap);wrap.append(tbl);
    }
    return root.innerHTML;
  }
  const readmeHTML=(text,repo)=>sanitize(markdown(text,repo));

  // ---------------------------------------------------------------- window
  function build(){
    win=document.createElement('section');win.id='modelsWindow';win.setAttribute('role','dialog');win.setAttribute('aria-labelledby','modelsTitle');win.hidden=true;
    win.innerHTML='<header class="fw-head models-head"><h2 id="modelsTitle">Modelos</h2>'+
      '<button class="icon-btn" type="button" data-fw-close aria-label="Cerrar" title="Cerrar">×</button></header>'+
      '<div class="models-body">'+
      '<div class="models-pane" data-pane="discover">'+
        '<aside class="hub-list"><div class="hub-search"><span class="hub-search-icon">'+icon(ICONS.search)+'</span><input id="hubQuery" type="search" placeholder="Buscar en Hugging Face…" aria-label="Buscar modelos GGUF en Hugging Face" autocomplete="off"></div>'+
        '<div class="hub-filters"><select id="hubKind" aria-label="Tipo de modelo"><option value="all" selected>Todos</option><option value="text">Texto</option><option value="vision">Visión</option></select>'+
        '<select id="hubSort" aria-label="Ordenar"><option value="downloads">Más descargados</option><option value="trending">Tendencia</option><option value="likes">Más valorados</option><option value="updated">Actualizados</option></select></div>'+
        '<div id="hubResults" class="hub-results" role="listbox" aria-label="Resultados"></div></aside>'+
        '<article id="hubDetail" class="hub-detail"><div class="hub-empty">'+icon(ICONS.models)+'<p>Elige un modelo para ver sus estadísticas, archivos y ficha.</p></div></article>'+
      '</div>'+
      '<div class="models-pane" data-pane="transfer" hidden>'+
        '<section class="transfer-block"><div class="transfer-head"><div><h3>Modelos en este equipo</h3><p class="mini" id="transferSources"></p></div><div class="transfer-head-actions"><button id="transferAddFolder" type="button">Añadir carpeta…</button><button id="transferScan" type="button">Buscar de nuevo</button></div></div>'+
        '<div id="transferFolders" class="transfer-folders"></div>'+
        '<div class="transfer-tools"><label class="chk"><input type="checkbox" id="transferAll"> Seleccionar todo</label><span id="transferCount" class="mini"></span><button id="transferImport" type="button" disabled>Importar seleccionados</button></div>'+
        '<label class="chk transfer-move-option"><input type="checkbox" id="transferMoveFiles"> <span>Mover archivos dentro de V-Agent (models / creador / modelo)</span></label>'+
        '<div id="transferMoveBox" class="transfer-move-box" hidden><div class="transfer-move-head"><span id="transferMoveLabel"></span><span id="transferMoveMeta"></span><button id="transferMoveCancel" type="button" class="text-btn">Cancelar</button></div><progress id="transferMoveBar" max="100" value="0"></progress></div>'+
        '<div id="transferList" class="transfer-list"></div><p id="transferStatus" class="mini" role="status"></p></section>'+
        '<section class="transfer-block"><h3>Enviar ajustes de V-Agent</h3><p class="mini">Parámetros de muestreo, contexto, caché KV y plantilla de chat del modelo elegido.</p>'+
        '<div class="transfer-export"><select id="exportModel" aria-label="Modelo de V-Agent"></select><button id="exportLm" type="button">A LM Studio</button><button id="exportUnsloth" type="button">A Unsloth Studio</button><button id="exportFile" type="button">Guardar archivo</button></div>'+
        '<div class="transfer-export"><input type="file" id="importFile" accept=".json,application/json" hidden><button id="importFileBtn" type="button" class="text-btn">Importar archivo de ajustes…</button></div>'+
        '<p id="exportStatus" class="mini" role="status"></p></section>'+
      '</div></div>'+
      '<footer class="models-foot"><span class="models-folder">'+icon(ICONS.down)+'<span id="hubFolder"></span></span><button id="hubFolderOpen" type="button" class="text-btn">Abrir carpeta</button><button id="hubFolderChange" type="button" class="text-btn">Cambiar carpeta</button><div id="hubJobs" class="hub-jobs"></div></footer>';
    document.body.append(win);
    const transferWin=document.getElementById('transferWindow'),transferHost=document.getElementById('modelTransfer');
    const transferTrigger=document.createElement('button');transferTrigger.id='openTransferWindow';transferTrigger.type='button';transferTrigger.className='engine-advanced-btn transfer-window-btn';transferTrigger.setAttribute('aria-controls','transferWindow');transferTrigger.setAttribute('aria-expanded','false');transferTrigger.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12m-4-4 4 4 4-4M4 19h16"/></svg><span>Importar y exportar</span><svg class="engine-advanced-go" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>';
    transfer=win.querySelector('[data-pane="transfer"]');transfer.hidden=false;if(transferHost)transferHost.append(transfer);
    // Right under the model selector and "+ Add model", where bringing models in belongs, not at the panel's end.
    const libraryActions=document.querySelector('#controls-model .model-library-actions');
    if(libraryActions)libraryActions.after(transferTrigger);else document.getElementById('controls-model').append(transferTrigger);
    const syncTransferBtn=()=>transferTrigger.setAttribute('aria-expanded',String(!!window.VALWindows?.isOpen('transfer')));transferTrigger.onclick=()=>{if(window.VALWindows?.isOpen('transfer'))window.VALWindows.close('transfer');else window.VALWindows?.open('transfer');syncTransferBtn();};if(transferWin)window.VALWindows?.register('transfer',transferWin,{onOpen:()=>{scan();fillExportModels();pollMove();syncTransferBtn();},onClose:syncTransferBtn});
    window.VALWindows?.register('models',win,{onOpen:()=>{refreshJobs();if(!document.querySelector('#hubResults .hub-item'))search();},onClose:()=>{}});
    // Downloads keep being followed with the window closed (a 26 GB download is rarely watched): when one
    // ends, the model selector is refreshed. Stopping here left a downloaded, registered model out of the
    // selector until the window was opened again. Polling stops by itself once nothing is downloading.
    const query=win.querySelector('#hubQuery');query.oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(search,380);};
    query.onkeydown=event=>{if(event.key==='Enter'){clearTimeout(searchTimer);search();}};
    win.querySelector('#hubSort').onchange=search;win.querySelector('#hubKind').onchange=search;
    win.querySelector('#hubFolderChange').onclick=changeFolder;
    win.querySelector('#hubFolderOpen').onclick=openFolder;
    transfer.querySelector('#transferScan').onclick=scan;
    transfer.querySelector('#transferAddFolder').onclick=addFolder;
    transfer.querySelector('#transferAll').onchange=event=>{transfer.querySelectorAll('#transferList input[type=checkbox]:not(:disabled)').forEach(box=>box.checked=event.target.checked);syncTransfer();};
    transfer.querySelector('#transferImport').onclick=importSelected;
    transfer.querySelector('#transferMoveCancel').onclick=cancelMove;
    transfer.querySelector('#exportLm').onclick=()=>exportTo('lmstudio');
    transfer.querySelector('#exportUnsloth').onclick=()=>exportTo('unsloth');
    transfer.querySelector('#exportFile').onclick=()=>exportTo('file');
    transfer.querySelector('#importFileBtn').onclick=()=>transfer.querySelector('#importFile').click();
    transfer.querySelector('#importFile').onchange=importFile;
    window.VALI18n?.observe?.(win);window.VALI18n?.observe?.(transferTrigger);if(transferWin)window.VALI18n?.observe?.(transferWin);
  }
  function open(tab){if(!win)build();if(tab==='transfer'){window.VALWindows?.open('transfer');}else window.VALWindows?.open('models');}

  // ---------------------------------------------------------------- discover
  async function search(){
    const seq=++searchSeq,box=win.querySelector('#hubResults');
    box.setAttribute('aria-busy','true');if(!box.children.length)box.innerHTML='<p class="mini hub-note">'+esc(T('Buscando…'))+'</p>';
    try{
      const q=win.querySelector('#hubQuery').value.trim(),sort=win.querySelector('#hubSort').value,kind=win.querySelector('#hubKind').value;
      const data=await api('/api/harness/hub/search?q='+encodeURIComponent(q)+'&sort='+encodeURIComponent(sort)+'&kind='+encodeURIComponent(kind));
      if(seq!==searchSeq)return;
      if(!data.models.length){box.innerHTML='<p class="mini hub-note">'+esc(T('Sin resultados.'))+'</p>';return;}
      box.replaceChildren(...data.models.map(model=>{
        const [author,name]=model.id.split('/');const item=document.createElement('button');item.type='button';item.className='hub-item';item.setAttribute('role','option');item.dataset.repo=model.id;
        item.innerHTML='<span class="hub-item-name">'+esc(name)+'</span><span class="hub-item-author">'+esc(author)+'</span><span class="hub-item-stats"><span>'+icon(ICONS.down)+count(model.downloads)+'</span><span>'+icon(ICONS.heart)+count(model.likes)+'</span><span>'+esc(date(model.updated))+'</span></span>';
        item.onclick=()=>show(model.id);if(current?.id===model.id)item.setAttribute('aria-selected','true');return item;
      }));
      // Keep already-seen results still while typing; only unseen models get the entrance.
      const fresh=[...box.querySelectorAll('.hub-item')].filter(item=>!seenHubModels.has(item.dataset.repo));
      for(const item of fresh)seenHubModels.add(item.dataset.repo);
      if(fresh.length)window.VALMotion?.staggerIn?.(fresh,{y:8,base:320,each:.022,limit:16});
    }catch(error){if(seq===searchSeq)box.innerHTML='<p class="mini hub-note" data-error="1">'+esc(T(error.message))+'</p>';}
    finally{if(seq===searchSeq)box.removeAttribute('aria-busy');}
  }
  function legacyTree(files){
    const out=[];
    for(const g of files||[])for(const [idx,p] of (g.parts||[]).entries()){
      const path=String(p.name||'').replace(/\\/g,'/'),slash=path.lastIndexOf('/');
      out.push({path,folder:slash>=0?path.slice(0,slash):'',name:slash>=0?path.slice(slash+1):path,size:p.size||0,kind:g.mmproj?'mmproj':g.draft?'draft':g.ngram?'ngram':(g.parts.length>1?'shard':'main'),quant:g.quant||'',split_key:g.parts.length>1?g.name:'',part:g.parts.length>1?idx+1:null,total:g.parts.length>1?g.parts.length:null,downloadable:true,present:!!p.present});
    }
    return out;
  }
  function fit(size){
    const vram=(hardware.vram_mib||0)*2**20,ram=(hardware.ram_gib||0)*2**30;
    if(vram&&size<=vram*0.85)return ['gpu',T('Cabe en la GPU')];
    if(size<=vram*0.85+ram*0.55)return ['mixed',vram?T('GPU + RAM'):T('Cabe en RAM')];
    return ['big',T('Demasiado grande')];
  }
  function kindBadge(item){
    if(item.kind==='mmproj')return '<span class="fit-badge" data-fit="vision">'+esc(T('Visión (mmproj)'))+'</span>';
    if(item.kind==='draft')return '<span class="fit-badge" data-fit="vision">'+esc(T('Borrador (MTP)'))+'</span>';
    if(item.kind==='ngram')return '<span class="fit-badge" data-fit="vision">'+esc(T('Tabla n-gram'))+'</span>';
    if(item.kind==='shard')return '<span class="fit-badge" data-fit="mixed">'+esc(T('Parte {} de {}').replace('{}',item.part||'?').replace('{}',item.total||'?'))+'</span>';
    if(item.kind==='other')return '<span class="fit-badge" data-fit="vision">'+esc(T('Archivo'))+'</span>';
    const [k,label]=fit(item.size);
    return '<span class="fit-badge" data-fit="'+k+'">'+esc(label)+'</span>';
  }
  function renderDetail(box){
    const data=current;if(!data)return;
    const entries=Array.isArray(data.tree)?data.tree:legacyTree(data.files);
    const chips=[[ICONS.down,count(data.downloads)+' '+T('descargas')],[ICONS.heart,count(data.likes)],[ICONS.clock,date(data.updated)],
      data.architecture&&[ICONS.chip,data.architecture],data.context&&[null,ctxCount(data.context)+' '+T('de contexto')],data.parameters&&[null,paramCount(data.parameters)+' '+T('parámetros')],data.license&&[null,data.license]].filter(Boolean);
    const main=(data.files||[]).filter(file=>!file.mmproj&&!file.draft&&!file.ngram);
    const vramBytes=(hardware.vram_mib||0)*2**20,ramBytes=(hardware.ram_gib||0)*2**30;
    const inGpu=main.filter(file=>fit(file.size)[0]==='gpu'),inBoth=main.filter(file=>fit(file.size)[0]==='mixed'&&file.size<=vramBytes*0.85+ramBytes*0.4);
    const best=(inGpu.length?inGpu:inBoth).reduce((top,file)=>!top||file.size>top.size?file:top,null);
    const folderPrefix=currentFolder?currentFolder+'/':'';
    const childFolders=new Map();
    let hasSubfolders=false;
    for(const item of entries){
      if(item.folder)hasSubfolders=true;
      if(!item.folder||!item.folder.startsWith(folderPrefix))continue;
      const rest=item.folder.slice(folderPrefix.length);
      if(!rest)continue;
      const seg=rest.split('/')[0],full=folderPrefix+seg;
      const info=childFolders.get(full)||{name:seg,path:full,count:0,size:0};
      info.count+=1;info.size+=(item.size||0);
      childFolders.set(full,info);
    }
    const here=entries.filter(item=>item.folder===currentFolder);
    const rank={main:0,shard:1,draft:2,ngram:3,mmproj:4,other:5};
    here.sort((a,b)=>(rank[a.kind]??9)-(rank[b.kind]??9)||String(a.split_key||'').localeCompare(String(b.split_key||''))||((a.part||0)-(b.part||0))||a.name.localeCompare(b.name));
    const folderRows=[...childFolders.values()].sort((a,b)=>a.name.localeCompare(b.name)).map(f=>
      '<tr class="hub-folder-row" data-open-folder="'+esc(f.path)+'"><td><div class="hub-row-main"><span class="hub-row-ico is-folder">'+icon(ICONS.folder)+'</span><strong>'+esc(f.name)+'</strong><span class="hub-row-meta">'+esc(T('{} archivos').replace('{}',f.count))+'</span></div></td>'+
      '<td class="num">'+bytes(f.size)+'</td><td><span class="fit-badge" data-fit="folder">'+esc(T('Carpeta'))+'</span></td>'+
      '<td class="act"><button type="button" class="text-btn hub-open-folder-btn" data-open-folder="'+esc(f.path)+'"><span>'+esc(T('Abrir'))+'</span>'+icon(ICONS.chev)+'</button></td></tr>'
    );
    const groupByPath=new Map();
    for(const g of data.files||[])for(const p of g.parts||[])groupByPath.set(p.name,g);
    const seenGroups=new Set(),fileRows=[];
    for(const item of here){
      const group=groupByPath.get(item.path);
      if(item.kind==='shard'&&group&&group.parts.length>1&&!seenGroups.has(group.name)){
        seenGroups.add(group.name);
        const [gk,glabel]=fit(group.size),gjob=lastJob(data.id,group.name,false),allDone=group.parts.every(p=>p.present);
        const rec=group===best?'<span class="fit-badge" data-fit="recommended">'+esc(T('Recomendado'))+'</span>':'';
        const gtitle=group.quant||(group.name.split('/').pop().replace(/\.gguf$/i,'').replace(/-\d{5}-of-\d{5}$/,''));
        fileRows.push('<tr class="hub-split-group" data-file="'+esc(group.name)+'"'+(group===best?' data-recommended="1"':'')+'><td><div class="hub-row-main"><span class="hub-row-ico is-stack">'+icon(ICONS.stack)+'</span><strong>'+esc(gtitle)+'</strong>'+rec+'<span class="hub-row-meta">'+esc(group.parts.length+' '+T('partes'))+'</span></div></td>'+
          '<td class="num">'+bytes(group.size)+'</td><td><span class="fit-badge" data-fit="'+gk+'">'+esc(glabel)+'</span></td>'+
          '<td class="act">'+(allDone?'<span class="hub-done">'+esc(T('Descargado'))+'</span>':downloadCell(gjob,T('Descargar todo')))+'</td></tr>');
      }
      const job=lastJob(data.id,item.path,true);
      const isRec=!item.split_key&&group&&group===best;
      const isShard=item.kind==='shard';
      const showQuant=item.quant&&!item.name.toLowerCase().includes(item.quant.toLowerCase());
      const actHtml=!item.downloadable?'<span class="mini">—</span>':item.present?'<span class="hub-done">'+esc(T('Descargado'))+'</span>':downloadCell(job);
      fileRows.push('<tr data-path="'+esc(item.path)+'" data-single="1"'+(isShard?' class="hub-file-part"':'')+(isRec?' data-recommended="1"':'')+'><td><div class="hub-row-main"><span class="hub-row-ico">'+(isShard?'<span class="hub-part-dot"></span>':icon(ICONS.file))+'</span><strong title="'+esc(item.name)+'">'+esc(item.name)+'</strong>'+(isRec?'<span class="fit-badge" data-fit="recommended">'+esc(T('Recomendado'))+'</span>':'')+(showQuant?'<span class="hub-row-meta">'+esc(item.quant)+'</span>':'')+'</div></td>'+
        '<td class="num">'+bytes(item.size)+'</td><td>'+kindBadge(item)+'</td>'+
        '<td class="act">'+actHtml+'</td></tr>');
    }
    const rows=[...folderRows,...fileRows].join('')||'<tr><td colspan="4" class="mini">'+esc(T('Esta carpeta no tiene archivos.'))+'</td></tr>';
    let nav='';
    if(hasSubfolders||currentFolder){
      const segs=currentFolder?currentFolder.split('/'):[];
      let acc='';
      const rootBtn='<button type="button" class="hub-crumb" data-open-folder=""'+(segs.length?'':' data-current="1"')+'>'+icon(ICONS.models)+'<span>'+(segs.length?esc(data.id.split('/')[1]||data.id):esc(T('Raíz')))+'</span></button>';
      const crumbs=[rootBtn];
      for(let i=0;i<segs.length;i++){
        const s=segs[i];acc=acc?acc+'/'+s:s;const last=i===segs.length-1;
        crumbs.push('<span class="hub-crumb-sep">'+icon(ICONS.chev)+'</span><button type="button" class="hub-crumb" data-open-folder="'+esc(acc)+'"'+(last?' data-current="1"':'')+'>'+icon(ICONS.folder)+'<span>'+esc(s)+'</span></button>');
      }
      const parent=segs.slice(0,-1).join('/');
      const summary=[];
      if(folderRows.length)summary.push(T('{} carpetas').replace('{}',folderRows.length));
      if(here.length)summary.push(T('{} archivos').replace('{}',here.length));
      nav='<div class="hub-breadcrumbs" data-in-folder="'+String(!!currentFolder)+'">'+(currentFolder?'<button type="button" class="text-btn hub-up" data-open-folder="'+esc(parent)+'">← '+esc(T('Subir'))+'</button>':'')+'<div class="hub-crumb-path">'+crumbs.join('')+'</div>'+(summary.length?'<span class="hub-crumb-count">'+esc(summary.join(' · '))+'</span>':'')+'</div>';
    }
    box.innerHTML='<header class="hub-detail-head"><div><span class="hub-detail-author">'+esc(data.author)+'</span><h3>'+esc(data.id.split('/')[1]||data.id)+'</h3></div>'+
      '<a class="hub-open" href="'+esc(data.url)+'" target="_blank" rel="noopener noreferrer">'+icon(ICONS.ext)+'<span>'+esc(T('Abrir en Hugging Face'))+'</span></a></header>'+
      '<div class="hub-chips">'+chips.map(([path,text])=>'<span class="hub-chip">'+(path?icon(path):'')+esc(text)+'</span>').join('')+(data.gated?'<span class="hub-chip" data-warn="1">'+esc(T('Acceso restringido'))+'</span>':'')+'</div>'+
      nav+
      '<table class="hub-files"><thead><tr><th>'+esc(T('Archivo'))+'</th><th class="num">'+esc(T('Tamaño'))+'</th><th>'+esc(T('Tu equipo'))+'</th><th></th></tr></thead><tbody>'+rows+'</tbody></table>'+
      '<div class="hub-readme markdown-prose">'+(data.readme?readmeHTML(data.readme,data.id):'<p class="mini">'+esc(T('Este modelo no publica una ficha (README).'))+'</p>')+'</div>';
    box.querySelectorAll('[data-open-folder]').forEach(el=>el.onclick=event=>{
      if(event.target.closest('button')&&el.tagName==='TR')return;
      currentFolder=el.dataset.openFolder||'';renderDetail(box);box.scrollTop=0;
    });
    box.querySelectorAll('[data-download]').forEach(button=>button.onclick=()=>{
      const row=button.closest('tr');
      if(row.dataset.single==='1')download(data.id,row.dataset.path,{single:true});
      else download(data.id,row.dataset.file,{single:false});
    });
    box.querySelectorAll('[data-cancel]').forEach(button=>button.onclick=()=>cancel(button.dataset.cancel));
  }
  async function show(repo,keepFolder=false){const seq=++detailSeq;
    if(!keepFolder||current?.id!==repo)currentFolder='';
    current=null;   // a pending detail must not let a finished job of the previous one redraw or replace it
    win.querySelectorAll('.hub-item').forEach(item=>item.setAttribute('aria-selected',String(item.dataset.repo===repo)));
    const box=win.querySelector('#hubDetail');
    const cached=!keepFolder&&detailCache.get(repo);
    if(cached&&cached.exp>Date.now()){
      current=cached.data;hardware=cached.data.hardware||hardware;
      renderDetail(box);box.scrollTop=0;
      return;
    }
    box.setAttribute('aria-busy','true');
    box.innerHTML='<div class="hub-empty"><p>'+esc(T('Cargando ficha…'))+'</p></div>';
    try{
      const data=await api('/api/harness/hub/model?repo='+encodeURIComponent(repo));if(seq!==detailSeq)return;
      detailCache.set(repo,{exp:Date.now()+180000,data});
      if(detailCache.size>30)detailCache.delete(detailCache.keys().next().value);
      current=data;hardware=data.hardware||hardware;
      renderDetail(box);
      if(!keepFolder)box.scrollTop=0;
    }catch(error){if(seq===detailSeq){current=null;box.innerHTML='<div class="hub-empty"><p data-error="1">'+esc(T(error.message))+'</p></div>';}}
    finally{if(seq===detailSeq)box.removeAttribute('aria-busy');}
  }
  function lastJob(repo,name,single=null){return jobs.filter(job=>job.repo===repo&&job.name===name&&(single===null||Boolean(job.single)===single)).pop();}
  function downloadCell(job,buttonLabel){
    const label=buttonLabel||T('Descargar');
    if(!job||job.state==='cancelled')return '<button type="button" data-download>'+icon(ICONS.down)+'<span>'+esc(label)+'</span></button>';
    // Part of the model is still missing: said, and the button stays to download it (or to use a file you have).
    if(job.state==='done'&&job.missing?.length)return '<div class="hub-missing"><span class="hub-done" title="'+esc(T('Descarga las partes que faltan (o elige un archivo que ya tengas) y el modelo se añadirá.'))+'">'+esc(T('Descargado · faltan partes: {}').replace('{}',job.missing.join(', ')))+'</span><button type="button" data-download>'+icon(ICONS.down)+'<span>'+esc(label)+'</span></button></div>';
    if(job.state==='done')return '<span class="hub-done">'+esc(T(job.model?'Añadido':'Descargado'))+'</span>';
    if(job.state==='error')return '<button type="button" data-download title="'+esc(T(job.error))+'">'+esc(T('Reintentar'))+'</button>';
    const pct=job.total?Math.floor(job.received*100/job.total):0;
    return '<div class="hub-progress"><progress max="100" value="'+pct+'"></progress><span>'+(job.state==='verifying'?esc(T('Verificando…')):pct+'%')+'</span><button type="button" class="text-btn" data-cancel="'+esc(job.id)+'">'+esc(T('Cancelar'))+'</button></div>';
  }
  async function download(repo,file,{single=false}={}){
    const seq=++jobsSeq;
    try{const data=await api('/api/harness/hub/download',{repo,file,single});if(seq===jobsSeq){applyJobs(data);startPolling();}}catch(error){note(error.message);}
  }
  async function cancel(id){const seq=++jobsSeq;try{const data=await api('/api/harness/hub/cancel',{id});if(seq===jobsSeq)applyJobs(data);}catch(error){note(error.message);}}
  function applyJobs(data){
    const before=new Map(jobs.map(job=>[job.id,job.state]));
    jobs=data.jobs||[];folder=data.folder||folder;
    win.querySelector('#hubFolder').textContent=folder;win.querySelector('#hubFolder').title=folder;
    const active=jobs.filter(job=>['queued','downloading','verifying'].includes(job.state));
    win.querySelector('#hubJobs').innerHTML=active.map(job=>{const pct=job.total?Math.floor(job.received*100/job.total):0;return '<span class="hub-job" title="'+esc(job.repo+' · '+job.name)+'"><span>'+esc(job.name.split('/').pop())+'</span><progress max="100" value="'+pct+'"></progress><b>'+(job.state==='verifying'?esc(T('Verificando…')):pct+'%')+'</b></span>';}).join('');
    if(current){
      for(const row of win.querySelectorAll('#hubDetail tr[data-file]')){
        const job=lastJob(current.id,row.dataset.file,false);
        if(row.querySelector('.hub-done')&&!job)continue;
        const cell=row.querySelector('.act');const html=downloadCell(job,T('Descargar todo'));
        if(cell.dataset.html!==html){cell.dataset.html=html;cell.innerHTML=html;cell.querySelector('[data-download]')?.addEventListener('click',()=>download(current.id,row.dataset.file,{single:false}));cell.querySelector('[data-cancel]')?.addEventListener('click',event=>cancel(event.currentTarget.dataset.cancel));}
      }
      for(const row of win.querySelectorAll('#hubDetail tr[data-path]')){
        const job=lastJob(current.id,row.dataset.path,true);if(!job)continue;
        const cell=row.querySelector('.act');const html=downloadCell(job);
        if(cell.dataset.html!==html){cell.dataset.html=html;cell.innerHTML=html;cell.querySelector('[data-download]')?.addEventListener('click',()=>download(current.id,row.dataset.path,{single:true}));cell.querySelector('[data-cancel]')?.addEventListener('click',event=>cancel(event.currentTarget.dataset.cancel));}
      }
    }
    let redraw=false;
    for(const job of jobs){
      if(job.state==='done'&&before.has(job.id)&&before.get(job.id)!=='done'){
        detailCache.delete(job.repo);
        note(job.missing?.length?T('Descargado · faltan partes: {}').replace('{}',job.missing.join(', ')):T(job.model?'Modelo descargado y añadido.':'Archivo descargado.'));loadModels();
        if(current&&job.repo===current.id)redraw=true;
      }
      if(job.state==='error'&&before.get(job.id)!=='error'&&before.has(job.id))note(job.error);
    }
    if(!active.length)clearInterval(poll);
    if(redraw){const box=win.querySelector('#hubDetail'),top=box?.scrollTop||0;show(current.id,true).then(()=>{if(box)box.scrollTop=top;});}
  }
  async function refreshJobs(){const seq=++jobsSeq;try{const data=await api('/api/harness/hub/downloads');if(seq!==jobsSeq)return;applyJobs(data);if(jobs.some(job=>['queued','downloading','verifying'].includes(job.state)))startPolling();}catch{}}
  function startPolling(){clearInterval(poll);poll=setInterval(refreshJobs,1000);}
  // The models folder in use, default or chosen: the desktop window opens it in front (as its other folders);
  // the browser interface asks the core.
  async function openFolder(){
    try{
      const invoke=window.VALDesktop?.invoke;
      if(invoke)await invoke('open_engine_folder',{folder:'models'});
      else await api('/api/harness/hub/open-folder',{});
    }catch(error){note(T(typeof error==='string'?error:(error?.message||String(error))));}
  }
  async function changeFolder(){
    try{const picked=await requestJSON('/api/models/pick',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind:'models'}),signal:AbortSignal.timeout(310000)});
      if(picked.path){detailCache.clear();const seq=++jobsSeq;const data=await api('/api/harness/hub/folder',{path:picked.path});if(seq===jobsSeq)applyJobs(data);}}catch(error){note(error.message);}
  }

  // ---------------------------------------------------------------- import / export
  // Where the file really is (a file reached through a link in LM Studio's folder is shown by its own folder).
  const SOURCE={folder:'Carpeta',lmstudio:'LM Studio',unsloth:'Unsloth Studio',hf_cache:'Caché de Hugging Face'};
  const sourceName=key=>T(SOURCE[key]||key);
  async function addFolder(){
    const status=transfer.querySelector('#transferStatus');
    try{
      const picked=await requestJSON('/api/models/pick',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind:'models'}),signal:AbortSignal.timeout(310000)});
      if(!picked.path)return;
      await api('/api/harness/external/folders',{action:'add',path:picked.path});await scan();
    }catch(error){status.textContent=T(error?.message||String(error));}
  }
  async function removeFolder(path){
    try{await api('/api/harness/external/folders',{action:'remove',path});await scan();}
    catch(error){transfer.querySelector('#transferStatus').textContent=T(error?.message||String(error));}
  }
  function paintFolders(list){
    const box=transfer.querySelector('#transferFolders');if(!box)return;
    box.replaceChildren(...(list||[]).map(path=>{
      const chip=document.createElement('span');chip.className='transfer-folder';
      const label=document.createElement('code');label.textContent=path;
      const remove=document.createElement('button');remove.type='button';remove.className='text-btn';remove.textContent=T('Quitar');
      remove.setAttribute('aria-label',T('Quitar')+' '+path);remove.onclick=()=>removeFolder(path);
      chip.append(label,remove);return chip;
    }));
    box.hidden=!(list||[]).length;
  }
  let moveTimer=0,moveWasActive=false,moveActive=false;
  function paintMove(state){
    const box=transfer?.querySelector('#transferMoveBox');if(!box)return;
    const active=!!state?.active;
    moveActive=active;
    box.hidden=!active;
    if(active){
      const pct=Math.min(100,Math.max(0,Number(state.percent)||0));
      const label=state.cancel_requested?T('Cancelando movimiento…'):state.phase==='registering'?T('Registrando modelo…'):(T('Moviendo')+': '+(state.current_file||state.current_model||''));
      box.querySelector('#transferMoveLabel').textContent=label;
      box.querySelector('#transferMoveMeta').textContent=bytes(state.bytes_done||0)+' / '+bytes(state.bytes_total||0)+' · '+Math.round(pct)+'%';
      box.querySelector('#transferMoveBar').value=pct;
      box.querySelector('#transferMoveCancel').disabled=!!state.cancel_requested;
    }else if(moveWasActive){
      const status=transfer.querySelector('#transferStatus');
      const results=state?.results||[];
      const ok=results.filter(r=>!r.error),bad=results.filter(r=>r.error);
      if(state?.phase==='cancelled')status.textContent=T('Movimiento cancelado.');
      else if(ok.length||bad.length){
        const files=ok.reduce((sum,r)=>sum+(r.files_moved||1),0);
        status.textContent=ok.length+' '+T('movidos a V-Agent')+' ('+files+' '+T('archivos')+')'+(bad.length?' · '+bad.length+' '+T('con error')+': '+bad.map(r=>T(r.error)).join(' · '):'');
      }
      loadModels();scan();
    }
    moveWasActive=active;
    syncTransfer();
  }
  async function pollMove(){
    clearTimeout(moveTimer);
    try{
      const state=await api('/api/harness/external/move-status');
      paintMove(state);
      if(state.active)moveTimer=setTimeout(pollMove,350);
    }catch{}
  }
  async function startMove(items){
    const status=transfer.querySelector('#transferStatus');
    if(!items.length)return;
    if(!await valConfirm({title:T('Mover a V-Agent'),confirm:T('Mover a V-Agent'),danger:true}))return;
    status.textContent=T('Preparando movimiento…');
    try{
      const state=await api('/api/harness/external/move',{items:items.map(item=>({path:item.path,name:item.name,group:item.group,sampling:item.sampling,context:item.context,kv:item.kv,template:item.template}))});
      moveWasActive=true;paintMove(state);
      clearTimeout(moveTimer);if(state.active)moveTimer=setTimeout(pollMove,350);
    }catch(error){status.textContent=T(error?.message||String(error));}
  }
  async function cancelMove(){
    try{const state=await api('/api/harness/external/move-cancel',{});paintMove(state);}catch(error){note(error.message);}
  }
  function summary(item){
    const parts=[];const s=item.sampling||{};
    if(item.companions>0)parts.push('+'+item.companions+' '+T(item.companions===1?'archivo asociado':'archivos asociados'));
    if(item.context)parts.push(count(item.context)+' ctx');
    if(item.kv)parts.push('KV '+item.kv.toUpperCase());
    if(s.temperature!==undefined)parts.push('T '+s.temperature);
    if(s.top_p!==undefined)parts.push('top-p '+s.top_p);
    if(s.top_k!==undefined)parts.push('top-k '+s.top_k);
    if(s.min_p!==undefined)parts.push('min-p '+s.min_p);
    if(s.repetition_penalty!==undefined)parts.push(T('rep.')+' '+s.repetition_penalty);
    if(item.template)parts.push(T('plantilla propia'));
    return parts.join(' · ')||T('Sin ajustes guardados; usará los predeterminados.');
  }
  async function scan(){
    const seq=++scanSeq;
    const list=transfer.querySelector('#transferList');list.innerHTML='<p class="mini hub-note">'+esc(T('Buscando modelos en este equipo…'))+'</p>';
    try{
      const next=await api('/api/harness/external/scan');
      if(seq!==scanSeq)return;
      scanData=next;
      const apps=['lmstudio','unsloth','hf_cache'].filter(key=>scanData.sources[key]).map(key=>{const src=scanData.sources[key];return sourceName(key)+': '+(src.available?src.folder:T('no encontrado'));}).join(' · ');
      transfer.querySelector('#transferSources').textContent=apps;
      paintFolders(scanData.sources.folders);
      if(!scanData.models.length){list.innerHTML='<p class="mini hub-note">'+esc(T('No se encontraron modelos GGUF. Añade la carpeta donde los guardas.'))+'</p>';syncTransfer();return;}
      list.replaceChildren(...scanData.models.map((item,index)=>{
        const row=document.createElement('label');row.className='transfer-row'+(item.registered?' is-registered':'');
        row.innerHTML='<input type="checkbox" data-index="'+index+'"><span class="transfer-main"><strong></strong><small></small><small class="transfer-path"></small></span><span class="transfer-source" data-source="'+item.source+'"></span><span class="transfer-size">'+bytes(item.size)+'</span>';
        row.querySelector('.transfer-source').textContent=sourceName(item.source);
        // The real folder, always visible; and the apps that also list the same file.
        row.querySelector('.transfer-path').textContent=item.folder+((item.seen_in||[]).length?' · '+T('También aparece en')+' '+item.seen_in.map(sourceName).join(', '):'');
        const box=row.querySelector('input');
        if(item.registered){box.disabled=true;box.checked=false;}
        row.querySelector('strong').textContent=item.name;
        const stateTag=item.registered?(item.inside_vagent?T('Ya está en V-Agent'):T('Ya importado (en otra carpeta)')):'' ;
        row.querySelector('small').textContent=(stateTag?stateTag+' · ':'')+summary(item);row.title=item.path;
        if(item.registered&&!item.inside_vagent){
          const moveBtn=document.createElement('button');moveBtn.type='button';moveBtn.className='transfer-move-btn';moveBtn.textContent=T('Mover a V-Agent');
          moveBtn.onclick=event=>{event.preventDefault();event.stopPropagation();startMove([item]);};
          row.append(moveBtn);
        }
        box.onchange=syncTransfer;return row;
      }));
    }catch(error){if(seq===scanSeq)list.innerHTML='<p class="mini hub-note" data-error="1">'+esc(T(error.message))+'</p>';}
    syncTransfer();
  }
  function selected(){return [...transfer.querySelectorAll('#transferList input:checked:not(:disabled)')].map(box=>scanData.models[+box.dataset.index]);}
  function syncTransfer(){
    const boxes=[...transfer.querySelectorAll('#transferList input[type=checkbox]:not(:disabled)')];
    const available=boxes.length,checked=boxes.filter(box=>box.checked).length;
    const allBox=transfer.querySelector('#transferAll');if(allBox){allBox.disabled=!available;allBox.checked=available>0&&checked===available;allBox.indeterminate=checked>0&&checked<available;}
    const n=selected().length;transfer.querySelector('#transferImport').disabled=!n||moveActive;transfer.querySelector('#transferCount').textContent=n?n+' '+T('seleccionados'):'';
  }
  async function importItems(items,status){
    status.textContent=T('Importando…');
    try{
      const data=await api('/api/harness/external/import',{items:items.map(item=>({path:item.path,name:item.name,sampling:item.sampling,context:item.context,kv:item.kv,template:item.template}))});
      const ok=data.results.filter(r=>!r.error),bad=data.results.filter(r=>r.error);
      const warnings=ok.flatMap(r=>r.warnings||[]);
      status.textContent=ok.length+' '+T('importados')+(bad.length?' · '+bad.length+' '+T('con error')+': '+bad.map(r=>T(r.error)).join(' · '):'')+(warnings.length?' · '+warnings.map(w=>T(w)).join(' · '):'');
      loadModels();
      return data;
    }catch(error){status.textContent=T(error?.message||String(error));}
  }
  async function importSelected(){
    const items=selected();if(!items.length)return;
    const button=transfer.querySelector('#transferImport');button.disabled=true;
    try{
      if(transfer.querySelector('#transferMoveFiles')?.checked){await startMove(items);}
      else{await importItems(items,transfer.querySelector('#transferStatus'));await scan();}
    }finally{syncTransfer();}
  }
  async function fillExportModels(){
    const select=transfer.querySelector('#exportModel');
    try{const data=await api('/api/models');const chosen=select.value,models=(data.models||data.data||[]).filter(m=>!m.remote);
      select.replaceChildren(...models.map(m=>{const o=document.createElement('option');o.value=m.id;o.textContent=m.display_name||m.gguf_name||m.id;return o;}));
      if(!models.length){const o=document.createElement('option');o.value='';o.textContent=T('No hay modelos locales');select.append(o);}
      if(chosen&&[...select.options].some(option=>option.value===chosen))select.value=chosen;
    }catch{}
  }
  async function exportTo(target){
    const model=transfer.querySelector('#exportModel').value,status=transfer.querySelector('#exportStatus');
    if(!model){status.textContent=T('Elige un modelo.');return;}
    try{
      await flushModelPreferences();
      const data=await api('/api/harness/external/export',{model,target});
      if(target==='file'){
        const filename='v-agent-'+(data.file.models?.[0]?.name||'modelo').replace(/[^\p{L}\p{N}_.-]+/gu,'-').slice(0,60)+'.json';
        const content=JSON.stringify(data.file,null,2);
        const saved=window.downloadToolDraft?await window.downloadToolDraft(filename,content,'application/json',{silent:true}):null;
        status.textContent=saved?(T('Guardado en')+' '+saved):T('Exportación cancelada.');
      }else status.textContent=T('Ajustes escritos en')+' '+data.written;
    }catch(error){status.textContent=T(error?.message||String(error));}
  }
  async function importFile(event){
    const file=event.target.files[0];event.target.value='';if(!file)return;const status=transfer.querySelector('#exportStatus');
    try{
      const data=JSON.parse(await file.text());
      if(data.type!=='v-agent-model-settings'||!Array.isArray(data.models))throw new Error(T('No es un archivo de ajustes de V-Agent.'));
      await importItems(data.models,status);
    }catch(error){status.textContent=T(error?.message||String(error));}
  }

  // ---------------------------------------------------------------- entry points
  function addSidebarEntry(){
    const extras=document.getElementById('sidebarExtras');if(!extras||document.getElementById('sidebarModels'))return !!extras;
    const button=document.createElement('button');button.id='sidebarModels';button.type='button';button.className='sidebar-extra';button.title=T('Descubrir, descargar, importar y exportar modelos');
    button.innerHTML=icon(ICONS.models)+'<span class="extra-text"><strong>'+esc(T('Modelos'))+'</strong></span>';
    button.onclick=()=>open('discover');extras.append(button);return true;
  }
  if(!addSidebarEntry()){const retry=setInterval(()=>{if(addSidebarEntry())clearInterval(retry);},300);setTimeout(()=>clearInterval(retry),8000);}
  window.VALModels={open,readmeHTML,setupTransfer:()=>{if(!win)build();}};
})();
