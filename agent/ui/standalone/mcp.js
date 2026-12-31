/* Local MCP defaults. Does not activate tools or modify their schemas. */
(()=>{
  const fields={
    search:[
      ['provider','Motor de búsqueda prioritario','select',[['exa','Exa (predeterminado)'],['auto','Automático (ddgs)'],['yandex','Yandex'],['bing','Bing'],['yahoo','Yahoo (índice Bing)'],['brave','Brave']]],
      ['region','Región','select',[['wt-wt','Global'],['sv-es','El Salvador'],['us-en','United States'],['uk-en','United Kingdom'],['es-es','España'],['mx-es','México'],['ar-es','Argentina'],['de-de','Deutschland'],['fr-fr','France'],['br-pt','Brasil'],['pt-pt','Portugal'],['jp-jp','日本']]],
      ['language','Idioma de búsqueda','select',[['auto','Según la región'],['es','Español'],['en','English'],['pt','Português'],['fr','Français'],['de','Deutsch'],['ja','日本語']]],
      ['timelimit','Antigüedad','select',[['','Sin límite'],['d','Último día'],['w','Última semana'],['m','Último mes'],['y','Último año']]],
      ['count','Cantidad de resultados','number',[1,10]],
      ['safesearch','Filtro de contenido','select',[['off','Desactivado'],['moderate','Moderado'],['on','Estricto']]],
      ['filter_ads','Excluir anuncios identificados','checkbox'],
      ['timeout','Tiempo de espera por petición (s)','number',[5,30]],
      ['visit_tokens','Web Visit · tokens por página ≈ (0 = sin límite)','number',[0,1000000]],
      ['include_links','Web Visit · incluir enlaces','checkbox'],
      ['include_tables','Web Visit · incluir tablas','checkbox'],
      ['max_result_chars','Límite de salida (caracteres, 0 = sin límite)','number',[0,1000000]],
    ],
    documents:[
      ['extract_mode','Modo de extracción predeterminado','select',[['auto','Automático (Markdown + tablas)'],['markdown','Markdown estructurado'],['text','Texto plano'],['tables','Solo tablas']]],
      ['max_pages','Páginas máx. en PDF (0 = sin límite)','number',[0,5000]],
      ['max_chars','Caracteres máx. por lectura (0 = sin límite)','number',[0,1000000]],
      ['include_tables','Extraer tablas como Markdown','checkbox'],
      ['ocr_scanned','OCR en páginas escaneadas (Windows OCR)','checkbox'],
      ['include_metadata','Incluir metadatos del documento','checkbox'],
    ],
    pc:[['command_timeout','Comandos · espera predeterminada (s)','number',[5,300]],['max_result_chars','Límite de salida (caracteres)','number',[1000,1000000]],['browser_clean','Navegación limpia','checkbox']],
    tools:[['defer','Herramientas bajo demanda','checkbox']],
  };
  async function requestJSON(url,init){const response=await fetch(url,init);const data=await response.json();if(!response.ok||data.error)throw new Error(data.error||('HTTP '+response.status));return data;}
  let loaded=null,loading=null;
  const t=value=>window.VALI18n?.t(value)||value;
  function applyOptions(data){
    for(const server in fields){const values=(data&&data[server])||{};for(const [key] of fields[server]){const input=document.getElementById('mcpopt-'+server+'-'+key);if(!input)continue;const value=values[key];if(input.type==='checkbox')input.checked=!!value;else if(value!==undefined)input.value=value;}}
  }
  async function load(){
    if(loading)return loading;
    loading=(async()=>{try{const data=await requestJSON('/api/harness/mcp-options');applyOptions(data);loaded=data;document.getElementById('saveMCPOptions').disabled=false;document.getElementById('mcpOptionsState').textContent='';}catch(error){document.getElementById('mcpOptionsState').textContent=t('No se pudieron cargar los ajustes.')+' '+error.message;}finally{loading=null;}})();return loading;
  }
  window.setupMCPOptions=()=>{
    const host=document.createElement('section');host.id='mcpOptions';host.className='mcp-options';
    host.innerHTML='<h4 class="block-title">Configuración de MCPs</h4><div class="mcp-options-body"><p class="mini">Se aplican a las próximas llamadas. No activa herramientas.</p><div id="mcpOptionsFields"></div><div class="mcp-options-actions"><button id="saveMCPOptions" type="button" disabled>Guardar ajustes</button><span id="mcpOptionsState" class="mini" role="status"></span></div></div>';
    document.getElementById('settings-tools').insertBefore(host,document.getElementById('settingsToolsHost'));
    for(const [server,title] of [['search','Web Search / Web Visit'],['documents','Extractor de PDF y documentos'],['pc','PC · archivos y código'],['tools','Agente · herramientas']]){
      const group=document.createElement('details');group.className='mcp-option-server';const summary=document.createElement('summary');summary.textContent=title;group.append(summary);
      const content=document.createElement('div');content.className='mcp-option-fields';
      for(const [key,label,type,values] of fields[server]){
        const row=document.createElement('label');row.className='setting-row';const text=document.createElement('span');text.textContent=label;
        const input=document.createElement(type==='select'?'select':'input');input.id='mcpopt-'+server+'-'+key;input.dataset.server=server;input.dataset.option=key;
        if(type==='select')for(const [value,title] of values){const option=document.createElement('option');option.value=value;option.textContent=title;input.append(option);}
        else{input.type=type;if(values){input.min=values[0];input.max=values[1];input.step='1';}if(type==='number')input.required=true;}
        row.append(text,input);content.append(row);
      }
      if(server==='search'){
        const hint=document.createElement('p');hint.className='mini';hint.textContent='La región y el idioma son una preferencia: el buscador da prioridad a esas páginas. La antigüedad y el filtro de contenido se aplican siempre. Web Visit usa un presupuesto aproximado: 4 caracteres por token. Pon 0 = sin límite para extraer la página completa. Se excluyen los anuncios marcados.';content.append(hint);
      }else if(server==='documents'){
        const hint=document.createElement('p');hint.className='mini';hint.textContent='Admite PDF (texto, tablas y OCR opcional), Word (.docx), Excel (.xlsx), PowerPoint (.pptx), OpenDocument, EPUB, RTF, HTML, XML y CSV. Pon 0 = sin límite en páginas o caracteres. También se aplica cuando Web Visit abre un PDF o documento remoto.';content.append(hint);
      }
      group.append(content);document.getElementById('mcpOptionsFields').append(group);
    }
    // A section now (it was a fold whose opening loaded the values): load when it is first on screen.
    const seen=new IntersectionObserver(entries=>{if(entries.some(entry=>entry.isIntersecting)&&!loaded){load().then(()=>{if(loaded)seen.disconnect();});}});
    seen.observe(host);
    document.getElementById('saveMCPOptions').onclick=async()=>{
      const button=document.getElementById('saveMCPOptions'),status=document.getElementById('mcpOptionsState'),body={};
            for(const server in fields){body[server]={};for(const [key,,type] of fields[server]){const input=document.getElementById('mcpopt-'+server+'-'+key);if(!input)continue;if(input.checkValidity&&!input.checkValidity()){input.reportValidity?.();return;}body[server][key]=type==='checkbox'?!!input.checked:type==='number'?Number(input.value):input.value;}}
      button.disabled=true;
try{const saved=await requestJSON('/api/harness/mcp-options',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});loaded=saved;applyOptions(saved);status.textContent=t('Guardado en este equipo');const deferBtn=document.getElementById('deferToolsBtn');if(deferBtn)deferBtn.setAttribute('aria-checked',String(!!(saved?.tools&&saved.tools.defer)));if(typeof CustomEvent==='function')window.dispatchEvent?.(new CustomEvent('val:mcp-options-changed',{detail:saved}));if(typeof window.refreshToolCost==='function')window.refreshToolCost();}
      catch(error){status.textContent=t('No se pudieron guardar los ajustes.')+(error?.message?' '+error.message:'');}finally{button.disabled=false;}
    };
    window.VALI18n?.observe?.(host);
  };
})();
