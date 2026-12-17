/* Custom MCP server manager and public MCP/plugin marketplace. */
let customMcpActiveCount = 0;

function syncExtensionsBadge() {
  const badge = document.getElementById('sidebarPluginBadge');
  if (!badge) return;
  const pluginActive = (typeof pluginItems !== 'undefined' && Array.isArray(pluginItems))
    ? pluginItems.filter(item => item.enabled).length
    : 0;
  badge.textContent = String(pluginActive + customMcpActiveCount);
}
window.syncExtensionsBadge = syncExtensionsBadge;

function setupMarket() {
  const page = document.getElementById('settings-market');
  if (!page || page.dataset.ready === '1') return;
  page.dataset.ready = '1';
  page.innerHTML =
    '<h3>' + uiText('Mercado y MCPs') + '</h3>' +
    '<p class="mini">' + uiText('Añade servidores MCP personalizados (stdio o Streamable HTTP) o explora catálogos públicos. Los MCPs externos requieren «Toda la PC».') + '</p>' +
    '<div class="ext-section-head"><h4>' + uiText('Mis MCPs') + '</h4>' +
      '<button id="mcpNewBtn" type="button" class="soft-btn">' + uiText('+ Añadir MCP') + '</button></div>' +
    '<p id="marketStatus" class="mini ext-status" role="status"></p>' +
    '<div id="installedMCPs" class="ext-list"></div>' +
    '<details class="settings-group ext-editor-box" id="mcpEditorBox">' +
      '<summary id="mcpEditorSummary">' + uiText('Añadir MCP personalizado') + '</summary>' +
      '<div class="group-body">' +
        '<div class="ext-mode-tabs" role="tablist">' +
          '<button id="mcpTabForm" type="button" role="tab" aria-selected="true">' + uiText('Formulario') + '</button>' +
          '<button id="mcpTabJson" type="button" role="tab" aria-selected="false">JSON</button>' +
        '</div>' +
        '<div id="mcpFormPane" class="ext-form">' +
          '<div class="ext-field-row">' +
            '<label class="ext-field"><span>' + uiText('Nombre') + '</span><input id="mcpName" type="text" placeholder="mi-mcp" autocomplete="off" spellcheck="false"></label>' +
            '<label class="ext-field"><span>' + uiText('Transporte') + '</span><select id="mcpTransport"><option value="stdio">' + uiText('Comando local (stdio)') + '</option><option value="http">Streamable HTTP (URL)</option></select></label>' +
          '</div>' +
          '<div id="mcpStdioFields" class="ext-form">' +
            '<label class="ext-field"><span>' + uiText('Comando') + '</span><input id="mcpCommand" type="text" placeholder="npx" autocomplete="off" spellcheck="false"></label>' +
            '<label class="ext-field"><span>' + uiText('Argumentos (uno por línea)') + '</span><textarea id="mcpArgs" rows="3" spellcheck="false" placeholder="-y&#10;@modelcontextprotocol/server-filesystem&#10;C:\\ruta"></textarea></label>' +
            '<label class="ext-field"><span>' + uiText('Carpeta de trabajo (opcional)') + '</span><input id="mcpCwd" type="text" placeholder="" autocomplete="off" spellcheck="false"></label>' +
            '<label class="ext-field"><span>' + uiText('Variables de entorno (CLAVE=valor, una por línea)') + '</span><textarea id="mcpEnv" rows="2" spellcheck="false" placeholder="API_KEY=tu_clave"></textarea></label>' +
          '</div>' +
          '<div id="mcpHttpFields" class="ext-form" hidden>' +
            '<label class="ext-field"><span>URL</span><input id="mcpUrl" type="url" placeholder="https://servidor.ejemplo/mcp" autocomplete="off" spellcheck="false"></label>' +
            '<label class="ext-field"><span>' + uiText('Cabeceras HTTP (Nombre: valor, una por línea)') + '</span><textarea id="mcpHeaders" rows="2" spellcheck="false" placeholder="Authorization: Bearer ..."></textarea></label>' +
          '</div>' +
          '<div class="ext-form-actions">' +
            '<button id="mcpExampleStdio" type="button" class="text-btn">' + uiText('Ejemplo stdio') + '</button>' +
            '<button id="mcpExampleHttp" type="button" class="text-btn">' + uiText('Ejemplo HTTP') + '</button>' +
            '<button id="mcpCancelEdit" type="button" class="text-btn" hidden>' + uiText('Cancelar') + '</button>' +
            '<button id="mcpSaveForm" type="button" class="soft-btn primary">' + uiText('Guardar MCP') + '</button>' +
          '</div>' +
        '</div>' +
        '<div id="mcpJsonPane" class="ext-form" hidden>' +
          '<p class="mini">' + uiText('Pega un objeto mcpServers en formato JSON. Se guarda desactivado hasta que lo actives.') + '</p>' +
          '<textarea id="customMCPJson" rows="7" spellcheck="false" aria-label="Configuración MCP" placeholder=\'{"mcpServers": {"ejemplo": {"command": "npx", "args": ["-y", "paquete"]}}}\'></textarea>' +
          '<div class="ext-form-actions">' +
            '<button id="mcpJsonExample" type="button" class="text-btn">' + uiText('Usar ejemplo') + '</button>' +
            '<button id="addCustomMCP" type="button" class="soft-btn primary">' + uiText('Añadir desde JSON') + '</button>' +
          '</div>' +
        '</div>' +
      '</div>' +
    '</details>' +
    '<div class="ext-section-head"><h4>' + uiText('Catálogo público') + '</h4></div>' +
    '<p id="marketCatalogStatus" class="mini ext-status" role="status"></p>' +
    '<div class="market-toolbar">' +
      '<input id="marketSearch" type="search" placeholder="' + uiText('Buscar plugins y MCPs…') + '">' +
      '<select id="marketSource"><option value="">' + uiText('Todos') + '</option><option value="mcp">MCP Registry</option><option value="claude">' + uiText('Claude oficial') + '</option></select>' +
      '<select id="marketCompat"><option value="">' + uiText('Cualquier tipo') + '</option><option value="ready">' + uiText('Listos para usar') + '</option></select>' +
      '<button id="marketFind" type="button">' + uiText('Buscar') + '</button>' +
      '<button id="marketRefresh" type="button">' + uiText('Actualizar') + '</button>' +
    '</div>' +
    '<div id="marketItems" class="ext-catalog-list"></div>';

let items = [], editingName = '', fastPollTimer = 0, fastPollLeft = 0, catalogPollTimer = 0, loadSeq = 0, prepareSeq = 0;

  const statusEl = document.getElementById('marketStatus');
  const status = (text, err = false, reveal = false) => {
    if (!statusEl) return;
    statusEl.textContent = text || '';
    statusEl.dataset.error = err ? '1' : '';
    // This line sits above the form; an error from "Guardar MCP" at the bottom was printed out of view and the
    // button seemed to do nothing. Only for what the user just pressed: background reloads do not move the view.
    if (reveal && text) statusEl.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  };
  // Catalog messages (count, search, refresh) go under "Catálogo público"; `status` is for the user's own MCPs.
  const catalogStatus = (text, err = false) => {
    const el = document.getElementById('marketCatalogStatus');
    if (!el) return;
    el.textContent = text || '';
    el.dataset.error = err ? '1' : '';
  };

  async function action(body) {
    return requestJSON('/api/harness/market', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    });
  }

  function setMode(mode) {
    const isForm = mode === 'form';
    document.getElementById('mcpTabForm').setAttribute('aria-selected', String(isForm));
    document.getElementById('mcpTabJson').setAttribute('aria-selected', String(!isForm));
    document.getElementById('mcpFormPane').hidden = !isForm;
    document.getElementById('mcpJsonPane').hidden = isForm;
  }

  function syncTransportFields() {
    const isHttp = document.getElementById('mcpTransport').value === 'http';
    document.getElementById('mcpStdioFields').hidden = isHttp;
    document.getElementById('mcpHttpFields').hidden = !isHttp;
  }

  function resetForm() {
    editingName = '';
    document.getElementById('mcpEditorSummary').textContent = uiText('Añadir MCP personalizado');
    document.getElementById('mcpSaveForm').textContent = uiText('Guardar MCP');
    document.getElementById('mcpCancelEdit').hidden = true;
    document.getElementById('mcpName').value = '';
    document.getElementById('mcpTransport').value = 'stdio';
    document.getElementById('mcpCommand').value = '';
    document.getElementById('mcpArgs').value = '';
    document.getElementById('mcpCwd').value = '';
    document.getElementById('mcpEnv').value = '';
    document.getElementById('mcpUrl').value = '';
    document.getElementById('mcpHeaders').value = '';
    syncTransportFields();
  }

  function openEditForm(entry) {
    const cfg = entry.config || {};
    editingName = entry.name;
    setMode('form');
    document.getElementById('mcpEditorSummary').textContent = uiText('Editando MCP') + ': ' + entry.name;
    document.getElementById('mcpSaveForm').textContent = uiText('Guardar cambios');
    document.getElementById('mcpCancelEdit').hidden = false;
    document.getElementById('mcpName').value = entry.name;
    const isHttp = Boolean(cfg.url);
    document.getElementById('mcpTransport').value = isHttp ? 'http' : 'stdio';
    document.getElementById('mcpCommand').value = cfg.command || '';
    document.getElementById('mcpArgs').value = Array.isArray(cfg.args) ? cfg.args.join('\n') : '';
    document.getElementById('mcpCwd').value = cfg.cwd || '';
    document.getElementById('mcpEnv').value = cfg.env && typeof cfg.env === 'object'
      ? Object.entries(cfg.env).map(([k, v]) => `${k}=${v}`).join('\n')
      : '';
    document.getElementById('mcpUrl').value = cfg.url || '';
    document.getElementById('mcpHeaders').value = cfg.headers && typeof cfg.headers === 'object'
      ? Object.entries(cfg.headers).map(([k, v]) => `${k}: ${v}`).join('\n')
      : '';
    syncTransportFields();
    const box = document.getElementById('mcpEditorBox');
    box.open = true;
    box.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    document.getElementById('mcpName').focus();
  }

  function parseKeyValues(raw, sep) {
    const out = {};
    for (const line of String(raw || '').split(/\r?\n/)) {
      const trimmed = line.trim();
      if (!trimmed || trimmed.startsWith('#')) continue;
      const idx = trimmed.indexOf(sep);
      if (idx <= 0) throw new Error(uiText('Formato inválido en línea') + ': ' + trimmed);
      const key = trimmed.slice(0, idx).trim();
      const val = trimmed.slice(idx + 1).trim();
      if (!key) throw new Error(uiText('Formato inválido en línea') + ': ' + trimmed);
      out[key] = val;
    }
    return out;
  }

  function scheduleFastPoll(steps = 10) {
    clearTimeout(fastPollTimer);
    fastPollLeft = Math.max(fastPollLeft, steps);
    fastPollTimer = setTimeout(() => {
      if (fastPollLeft > 0) {
        fastPollLeft--;
        load(true);
      }
    }, 1500);
  }

  function paintCatalog() {
    const query = document.getElementById('marketSearch').value.toLowerCase().trim();
    const source = document.getElementById('marketSource').value;
    const compat = document.getElementById('marketCompat').value;
    const box = document.getElementById('marketItems');
    box.replaceChildren();
    const matches = items.filter(item => {
      if (source && source !== item.source) return false;
      if (compat === 'ready' && !item.manifest) return false;
      if (query && !(String(item.name || '') + ' ' + String(item.description || '')).toLowerCase().includes(query)) return false;
      return true;
    });
    for (const item of matches.slice(0, 80)) {
      const row = document.createElement('article');
      row.className = 'market-item';
      const head = document.createElement('div');
      head.className = 'ext-card-head';
      const name = document.createElement('strong');
      name.textContent = item.name;
      const pill = document.createElement('span');
      pill.className = 'ext-pill' + (item.manifest ? ' ready' : '');
      pill.textContent = item.source === 'mcp' ? 'MCP Registry' : uiText('Claude oficial');
      head.append(name, pill);
      const description = document.createElement('p');
      description.className = 'mini';
      description.textContent = item.description || uiText('Sin descripción.');
      const foot = document.createElement('div');
      foot.className = 'ext-card-foot';
      const type = document.createElement('small');
      type.textContent = item.compatibility || '';
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'soft-btn';
      button.textContent = uiText('Revisar configuración');
      button.onclick = async () => {
        const request = ++prepareSeq, editor = document.getElementById('customMCPJson'), before = editor.value;
        button.disabled = true;
        try {
          const result = await action({ action: 'prepare', item: { name: item.name, source: item.source } });
          if (request !== prepareSeq || editor.value !== before) return;   // stale answer or user edits since
          setMode('json');
          editor.value = JSON.stringify(result.manifest, null, 2);
          const boxEl = document.getElementById('mcpEditorBox');
          boxEl.open = true;
          boxEl.scrollIntoView({ block: 'center', behavior: 'smooth' });
          status(result.message);
        } catch (error) {
          if (request === prepareSeq) status(error.message, true);
        } finally {
          button.disabled = false;
        }
      };
      foot.append(type, button);
      row.append(head, description, foot);
      box.append(row);
    }
    if (!matches.length) {
      const empty = document.createElement('p');
      empty.className = 'mini plugin-empty';
      empty.textContent = uiText('Sin resultados en este catálogo.');
      box.append(empty);
    }
  }

  function renderInstalled(installedList, healthData) {
    const host = document.getElementById('installedMCPs');
    if (!host) return;
    host.replaceChildren();
    customMcpActiveCount = installedList.filter(entry => entry.enabled).length;
    syncExtensionsBadge();
    if (!installedList.length) {
      const empty = document.createElement('p');
      empty.className = 'mini plugin-empty';
      empty.textContent = uiText('Ningún MCP personalizado.');
      host.append(empty);
      return;
    }
    let anyStarting = false;
    for (const entry of installedList) {
      const health = (healthData?.servers || []).find(s => s.name === entry.name);
      const rawStatus = health?.status || (entry.enabled ? 'starting' : 'off');
      const stateKind = !entry.enabled ? 'off'
        : rawStatus === 'ready' ? 'ready'
        : rawStatus === 'error' ? 'error'
        : 'starting';
      if (stateKind === 'starting') anyStarting = true;

      const card = document.createElement('article');
      card.className = 'ext-card';
      card.dataset.mcp = entry.name;

      const head = document.createElement('div');
      head.className = 'ext-card-head';
      const dot = document.createElement('span');
      dot.className = 'ext-dot';
      dot.dataset.state = stateKind;
      dot.setAttribute('aria-hidden', 'true');
      const title = document.createElement('strong');
      title.textContent = entry.name;
      const pill = document.createElement('span');
      pill.className = 'ext-pill';
      pill.textContent = entry.transport === 'http' ? 'HTTP' : 'stdio';
      const toggle = document.createElement('label');
      toggle.className = 'chk plugin-toggle';
      const check = document.createElement('input');
      check.type = 'checkbox';
      check.checked = Boolean(entry.enabled);
      check.disabled = busy;
      check.setAttribute('aria-label', uiText('Activar MCP') + ': ' + entry.name);
      check.onchange = async () => {
        check.disabled = true;
        status('');
        try {
          await action({ action: 'toggle', name: entry.name, enabled: check.checked });
          toolCostRequestKey = '';
          consultarToolCost();
          await load();
          if (typeof pollMCP === 'function') pollMCP();
          if (check.checked) scheduleFastPoll(10);
        } catch (error) {
          check.checked = !check.checked;
          check.disabled = false;
          status(error.message, true);
        }
      };
      toggle.append(check, document.createTextNode(uiText('Activo')));
      head.append(dot, title, pill, toggle);

      const target = document.createElement('div');
      target.className = 'ext-target';
      const cfg = entry.config || {};
      target.textContent = cfg.url
        ? cfg.url
        : [cfg.command || '', ...(Array.isArray(cfg.args) ? cfg.args : [])].filter(Boolean).join(' ');

      const meta = document.createElement('div');
      meta.className = 'ext-meta';
      const toolList = Array.isArray(health?.tools) ? health.tools : [];
      const toolCount = Array.isArray(health?.tools) ? toolList.length : Number(health?.tools || 0);
      if (!entry.enabled) {
        meta.textContent = uiText('Desactivado');
      } else if (stateKind === 'ready') {
        meta.textContent = uiText('Conectado') + ' · ' + toolCount + ' ' + uiText(toolCount === 1 ? 'herramienta' : 'herramientas');
        if (toolList.length) meta.title = toolList.map(t => t.tool || t.name).filter(Boolean).join(', ');
      } else if (stateKind === 'error') {
        meta.dataset.error = '1';
        meta.textContent = uiText('Error') + (health?.error ? ': ' + health.error : '');
      } else {
        meta.textContent = uiText('Iniciando…');
      }

      const actions = document.createElement('div');
      actions.className = 'ext-card-actions';
      if (entry.enabled) {
        const retry = document.createElement('button');
        retry.type = 'button';
        retry.className = 'text-btn';
        retry.textContent = uiText('Reconectar');
        retry.disabled = busy;
        retry.onclick = async () => {
          retry.disabled = true;
          try {
            await action({ action: 'reconnect', name: entry.name });
            status(uiText('Reconectando MCP…'));
            await load();
            if (typeof pollMCP === 'function') pollMCP();
            scheduleFastPoll(10);
          } catch (error) {
            status(error.message, true);
            retry.disabled = false;
          }
        };
        actions.append(retry);
      }
      const edit = document.createElement('button');
      edit.type = 'button';
      edit.className = 'text-btn';
      edit.textContent = uiText('Editar');
      edit.onclick = () => openEditForm(entry);
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'text-btn ext-danger';
      remove.textContent = uiText('Quitar');
      remove.disabled = busy;
      remove.onclick = async () => {
        const ok = await valConfirm({
          title: uiText('¿Quitar este MCP?'),
          message: uiText('Se detendrá y eliminará su configuración personalizada de este equipo.'),
          confirm: uiText('Quitar')
        });
        if (!ok) return;
        try {
          await action({ action: 'remove', name: entry.name });
          if (editingName === entry.name) resetForm();
          toolCostRequestKey = '';
          consultarToolCost();
          status(uiText('MCP eliminado.'));
          await load();
          if (typeof pollMCP === 'function') pollMCP();
        } catch (error) {
          status(error.message, true);
        }
      };
      actions.append(edit, remove);
      card.append(head, target, meta, actions);
      host.append(card);
    }
    if (anyStarting && fastPollLeft > 0) scheduleFastPoll(fastPollLeft);
  }

  async function load(fromFastPoll = false) {
    const request = ++loadSeq;
    try {
      const data = await requestJSON('/api/harness/market', { cache: 'no-store' });
      if (request !== loadSeq) return;
      items = data.catalog.items || [];
      if (!fromFastPoll) {
        catalogStatus(
          data.catalog.busy
            ? uiText('Actualizando catálogo…')
            : data.catalog.errors?.join(' · ') ||
              (items.length + ' ' + uiText('entradas') + (data.catalog.checked_at ? ' · ' + new Date(data.catalog.checked_at * 1000).toLocaleString(window.VALI18n?.locale || undefined) : '')),
          !data.catalog.busy && !!data.catalog.errors?.length
        );
      }
      paintCatalog();
      renderInstalled(data.installed || [], data.health || {});
      if (data.catalog.busy) {
        clearTimeout(catalogPollTimer);
        catalogPollTimer = setTimeout(() => load(false), 2000);
      }
    } catch (error) {
      if (request === loadSeq) {
        status(error.message, true);
        if (fastPollLeft > 0) scheduleFastPoll(fastPollLeft);
      }
    }
  }

  document.getElementById('mcpTabForm').onclick = () => setMode('form');
  document.getElementById('mcpTabJson').onclick = () => setMode('json');
  document.getElementById('mcpTransport').onchange = syncTransportFields;
  document.getElementById('mcpNewBtn').onclick = () => {
    resetForm();
    setMode('form');
    const box = document.getElementById('mcpEditorBox');
    box.open = true;
    box.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    document.getElementById('mcpName').focus();
  };
  document.getElementById('mcpCancelEdit').onclick = () => {
    resetForm();
    document.getElementById('mcpEditorBox').open = false;
  };
  document.getElementById('mcpExampleStdio').onclick = () => {
    document.getElementById('mcpTransport').value = 'stdio';
    syncTransportFields();
    if (!editingName) document.getElementById('mcpName').value = 'filesystem';
    document.getElementById('mcpCommand').value = 'npx';
    document.getElementById('mcpArgs').value = '-y\n@modelcontextprotocol/server-filesystem\nC:\\ruta\\permitida';
    document.getElementById('mcpEnv').value = '';
  };
  document.getElementById('mcpExampleHttp').onclick = () => {
    document.getElementById('mcpTransport').value = 'http';
    syncTransportFields();
    if (!editingName) document.getElementById('mcpName').value = 'mi_api_mcp';
    document.getElementById('mcpUrl').value = 'https://ejemplo.com/mcp';
    document.getElementById('mcpHeaders').value = 'Authorization: Bearer tu_token';
  };
  document.getElementById('mcpJsonExample').onclick = () => {
    document.getElementById('customMCPJson').value = JSON.stringify({
      mcpServers: {
        mi_servidor: {
          command: 'npx',
          args: ['-y', '@modelcontextprotocol/server-memory']
        }
      }
    }, null, 2);
  };
  document.getElementById('mcpSaveForm').onclick = async () => {
    const btn = document.getElementById('mcpSaveForm');
    const name = document.getElementById('mcpName').value.trim();
    const transport = document.getElementById('mcpTransport').value;
    let config;
    try {
      if (!name) throw new Error(uiText('Escribe un nombre para el MCP.'));
      if (transport === 'http') {
        const url = document.getElementById('mcpUrl').value.trim();
        if (!url) throw new Error(uiText('Escribe la URL del servidor MCP.'));
        const headers = parseKeyValues(document.getElementById('mcpHeaders').value, ':');
        config = { url, type: 'streamable-http', ...(Object.keys(headers).length ? { headers } : {}) };
      } else {
        const command = document.getElementById('mcpCommand').value.trim();
        if (!command) throw new Error(uiText('Escribe el comando para iniciar el MCP.'));
        const args = document.getElementById('mcpArgs').value.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
        const cwd = document.getElementById('mcpCwd').value.trim();
        const env = parseKeyValues(document.getElementById('mcpEnv').value, '=');
        config = { command, args, ...(cwd ? { cwd } : {}), ...(Object.keys(env).length ? { env } : {}) };
      }
    } catch (error) {
      status(error.message, true, true);
      return;
    }
    btn.disabled = true;
    try {
      const wasEditing = Boolean(editingName);
      await action({ action: 'save', name, config, previous_name: editingName || undefined });
      resetForm();
      document.getElementById('mcpEditorBox').open = false;
      toolCostRequestKey = '';
      consultarToolCost();
      status(uiText(wasEditing ? 'MCP actualizado.' : 'Añadido y desactivado. Actívalo cuando lo necesites.'));
      await load();
      if (typeof pollMCP === 'function') pollMCP();
      if (wasEditing) scheduleFastPoll(8);
    } catch (error) {
      status(error.message, true, true);
    } finally {
      btn.disabled = false;
    }
  };
  document.getElementById('addCustomMCP').onclick = async () => {
    const btn = document.getElementById('addCustomMCP');
    let manifest;
    try {
      manifest = JSON.parse(document.getElementById('customMCPJson').value || '{}');
    } catch {
      status(uiText('El JSON de configuración MCP no es válido.'), true, true);
      return;
    }
    btn.disabled = true;
    try {
      await action({ action: 'register', manifest });
      document.getElementById('customMCPJson').value = '';
      document.getElementById('mcpEditorBox').open = false;
      status(uiText('Añadido y desactivado. Actívalo cuando lo necesites.'));
      await load();
    } catch (error) {
      status(error.message, true, true);
    } finally {
      btn.disabled = false;
    }
  };
  document.getElementById('marketFind').onclick = async () => {
    const button = document.getElementById('marketFind');
    button.disabled = true;
    try {
      const data = await action({ action: 'search', query: document.getElementById('marketSearch').value });
      items = [...items.filter(i => i.source !== 'mcp'), ...data.items];
      paintCatalog();
      catalogStatus(data.items.length + ' ' + uiText('MCPs encontrados en el registro.'));
    } catch (error) {
      catalogStatus(error.message, true);
    } finally {
      button.disabled = false;
    }
  };
  document.getElementById('marketSearch').onkeydown = e => { if (e.key === 'Enter') document.getElementById('marketFind').click(); };
  document.getElementById('marketSearch').oninput = paintCatalog;
  document.getElementById('marketSource').onchange = paintCatalog;
  document.getElementById('marketCompat').onchange = paintCatalog;
  document.getElementById('marketRefresh').onclick = async () => {
    const btn = document.getElementById('marketRefresh');
    btn.disabled = true;
    try {
      await action({ action: 'refresh' });
      await load();
    } catch (error) {
      catalogStatus(error.message, true);
    } finally {
      btn.disabled = false;
    }
  };
  const quick = document.createElement('button');
  quick.type = 'button';
  quick.className = 'configure-mcp-link';
  quick.textContent = uiText('Añadir MCPs y plugins');
  quick.onclick = () => { setDrawer(true); selectSettingsCategory('market'); };
  document.getElementById('controls-tools')?.prepend(quick);
  load();
  setInterval(() => { if (!document.hidden && !document.getElementById('drawer')?.hidden && settingsCategory === 'market') load(false); }, 60000);
}
