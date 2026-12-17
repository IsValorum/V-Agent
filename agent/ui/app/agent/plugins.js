/* Local plugin bundles: instructions and commands. MCP servers stay in Mercado. */
let pluginItems = [], pluginRootPath = '', pluginBusy = false, pluginLoading = false, pluginReloadPending = false, pluginEditingId = '';
const PLUGIN_EXAMPLE = {
  name: 'Mi plugin',
  version: '1.0.0',
  description: 'Instrucciones y comandos para este agente.',
  instructions: 'Cuando la tarea lo requiera, sigue estas instrucciones del plugin.',
  commands: [
    { name: 'Revisar', prompt: 'Revisa el cambio actual y señala riesgos concretos antes de responder.' }
  ]
};

function pluginIcon(kind) {
  if (kind === 'market') return '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9h16l-1 11H5L4 9Zm2 0V6a6 6 0 0 1 12 0v3"/><path d="M9 13h6"/></svg>';
  return '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4h6v3a2 2 0 1 0 3 2v2h-3a2 2 0 1 0-2 3H9v-3a2 2 0 1 0-2-2V7h3a2 2 0 1 0 2-3Z"/><path d="M5 16h14v4H5z"/></svg>';
}

function setupPluginManager() {
  const convs = document.getElementById('convs');
  if (convs && !document.getElementById('sidebarExtras')) {
    const extras = document.createElement('section');
    extras.id = 'sidebarExtras';
    extras.className = 'sidebar-extras';
    extras.innerHTML = '<button id="sidebarMarket" type="button" class="sidebar-extra" title="' + uiText('Servidores MCP y plugins') + '">' + pluginIcon('plugin') +
      '<span class="extra-text"><strong>' + uiText('Extensiones') + '</strong></span><span id="sidebarPluginBadge" class="extra-count" title="' + uiText('Extensiones activas') + '">0</span></button>';
    const conversationsHead = document.querySelector('#sidebar > .side-head');
    if (conversationsHead) conversationsHead.before(extras); else convs.before(extras);
    document.getElementById('sidebarMarket').onclick = () => openPluginPage('market');
  }
  const page = document.getElementById('settings-plugins');
  if (page && page.dataset.ready !== '1') {
    page.dataset.ready = '1';
    page.innerHTML =
      '<h3>' + uiText('Plugins') + '</h3>' +
      '<p class="mini">' + uiText('Plugins locales de instrucciones y comandos rápidos (Ctrl+K). Los servidores MCP se gestionan desde Mercado y MCPs.') + '</p>' +
      '<div class="plugin-toolbar">' +
        '<button id="pluginNewBtn" type="button" class="soft-btn">' + uiText('+ Nuevo plugin') + '</button>' +
        '<button id="pluginInstallFolder" type="button">' + uiText('Instalar desde carpeta') + '</button>' +
        '<button id="pluginRefresh" type="button">' + uiText('Actualizar') + '</button>' +
      '</div>' +
      '<p id="pluginStatus" class="mini ext-status" role="status"></p>' +
      '<details class="settings-group ext-editor-box" id="pluginEditorBox">' +
        '<summary id="pluginEditorSummary">' + uiText('Crear o editar plugin') + '</summary>' +
        '<div class="group-body">' +
          '<div class="ext-mode-tabs" role="tablist">' +
            '<button id="pluginTabForm" type="button" role="tab" aria-selected="true">' + uiText('Formulario') + '</button>' +
            '<button id="pluginTabJson" type="button" role="tab" aria-selected="false">JSON</button>' +
          '</div>' +
          '<div id="pluginFormPane" class="ext-form">' +
            '<div class="ext-field-row">' +
              '<label class="ext-field"><span>' + uiText('Nombre') + '</span><input id="pluginName" type="text" placeholder="Mi plugin" autocomplete="off"></label>' +
              '<label class="ext-field ext-field-sm"><span>' + uiText('Versión') + '</span><input id="pluginVersion" type="text" value="1.0.0" autocomplete="off"></label>' +
            '</div>' +
            '<label class="ext-field"><span>' + uiText('Descripción') + '</span><input id="pluginDesc" type="text" placeholder="' + uiText('Qué aporta este plugin al agente') + '"></label>' +
            '<label class="ext-field"><span>' + uiText('Instrucciones para el agente') + '</span><textarea id="pluginInstructions" rows="5" placeholder="' + uiText('Reglas o guía que se añadirán al mensaje del sistema cuando esté activo…') + '"></textarea></label>' +
            '<div class="ext-field">' +
              '<div class="ext-section-head"><span>' + uiText('Comandos rápidos') + '</span><button id="pluginAddCmd" type="button" class="text-btn">' + uiText('+ Añadir comando') + '</button></div>' +
              '<div id="pluginCmdRows" class="ext-cmd-rows"></div>' +
            '</div>' +
            '<div class="ext-form-actions">' +
              '<button id="pluginCancelEdit" type="button" class="text-btn" hidden>' + uiText('Cancelar') + '</button>' +
              '<button id="pluginSaveForm" type="button" class="soft-btn primary">' + uiText('Guardar plugin') + '</button>' +
            '</div>' +
          '</div>' +
          '<div id="pluginJsonPane" class="ext-form" hidden>' +
            '<textarea id="pluginManifest" rows="9" spellcheck="false" aria-label="Manifiesto del plugin"></textarea>' +
            '<div class="ext-form-actions">' +
              '<button id="pluginTemplate" type="button" class="text-btn">' + uiText('Usar ejemplo') + '</button>' +
              '<button id="pluginInstallJson" type="button" class="soft-btn primary">' + uiText('Instalar') + '</button>' +
            '</div>' +
            '<p class="mini">' + uiText('plugin.json admite name, version, description, instructions o instructions_file y commands. Las instrucciones se añaden al agente; el plugin no ejecuta JavaScript.') + '</p>' +
          '</div>' +
        '</div>' +
      '</details>' +
      '<div id="pluginList" class="ext-list"></div>' +
      '<p id="pluginRoot" class="mini"></p>';

    document.getElementById('pluginRefresh').onclick = () => pluginLoad();
    document.getElementById('pluginInstallFolder').onclick = () => pluginInstallFolder();
    document.getElementById('pluginInstallJson').onclick = () => pluginInstallJson();
    document.getElementById('pluginSaveForm').onclick = () => pluginSaveForm();
    document.getElementById('pluginAddCmd').onclick = () => pluginAppendCmdRow('', '');
    document.getElementById('pluginTabForm').onclick = () => pluginSetMode('form');
    document.getElementById('pluginTabJson').onclick = () => pluginSetMode('json');
    document.getElementById('pluginNewBtn').onclick = () => {
      pluginResetForm();
      pluginSetMode('form');
      const box = document.getElementById('pluginEditorBox');
      box.open = true;
      box.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      document.getElementById('pluginName').focus();
    };
    document.getElementById('pluginCancelEdit').onclick = () => {
      pluginResetForm();
      document.getElementById('pluginEditorBox').open = false;
    };
    document.getElementById('pluginTemplate').onclick = () => {
      document.getElementById('pluginManifest').value = JSON.stringify(PLUGIN_EXAMPLE, null, 2);
      document.getElementById('pluginEditorBox').open = true;
    };
    pluginLoad();
  }
}

function pluginSetMode(mode) {
  const isForm = mode === 'form';
  document.getElementById('pluginTabForm')?.setAttribute('aria-selected', String(isForm));
  document.getElementById('pluginTabJson')?.setAttribute('aria-selected', String(!isForm));
  const formPane = document.getElementById('pluginFormPane');
  const jsonPane = document.getElementById('pluginJsonPane');
  if (formPane) formPane.hidden = !isForm;
  if (jsonPane) jsonPane.hidden = isForm;
}

function pluginAppendCmdRow(name, prompt) {
  const host = document.getElementById('pluginCmdRows');
  if (!host) return;
  const row = document.createElement('div');
  row.className = 'ext-cmd-row';
  const nameIn = document.createElement('input');
  nameIn.type = 'text';
  nameIn.className = 'ext-cmd-name';
  nameIn.placeholder = uiText('Nombre del comando');
  nameIn.value = name || '';
  const promptIn = document.createElement('input');
  promptIn.type = 'text';
  promptIn.className = 'ext-cmd-prompt';
  promptIn.placeholder = uiText('Prompt que insertará en el chat');
  promptIn.value = prompt || '';
  const del = document.createElement('button');
  del.type = 'button';
  del.className = 'text-btn';
  del.textContent = '×';
  del.title = uiText('Quitar');
  del.onclick = () => row.remove();
  row.append(nameIn, promptIn, del);
  host.append(row);
}

function pluginResetForm() {
  pluginEditingId = '';
  const sum = document.getElementById('pluginEditorSummary');
  if (sum) sum.textContent = uiText('Crear o editar plugin');
  const save = document.getElementById('pluginSaveForm');
  if (save) save.textContent = uiText('Guardar plugin');
  const cancel = document.getElementById('pluginCancelEdit');
  if (cancel) cancel.hidden = true;
  const name = document.getElementById('pluginName'); if (name) name.value = '';
  const ver = document.getElementById('pluginVersion'); if (ver) ver.value = '1.0.0';
  const desc = document.getElementById('pluginDesc'); if (desc) desc.value = '';
  const inst = document.getElementById('pluginInstructions'); if (inst) inst.value = '';
  const rows = document.getElementById('pluginCmdRows'); if (rows) rows.replaceChildren();
}

function pluginOpenEdit(item) {
  pluginEditingId = item.id;
  pluginSetMode('form');
  document.getElementById('pluginEditorSummary').textContent = uiText('Editando plugin') + ': ' + item.name;
  document.getElementById('pluginSaveForm').textContent = uiText('Guardar cambios');
  document.getElementById('pluginCancelEdit').hidden = false;
  document.getElementById('pluginName').value = item.name || '';
  document.getElementById('pluginVersion').value = item.version || '1.0.0';
  document.getElementById('pluginDesc').value = item.description || '';
  document.getElementById('pluginInstructions').value = item.instructions || '';
  const rows = document.getElementById('pluginCmdRows');
  rows.replaceChildren();
  for (const cmd of item.commands || []) pluginAppendCmdRow(cmd.name, cmd.prompt);
  const box = document.getElementById('pluginEditorBox');
  box.open = true;
  box.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  document.getElementById('pluginName').focus();
}

function openPluginPage(category) {
  if (typeof setDrawer === 'function') setDrawer(true);
  if (typeof selectSettingsCategory === 'function') selectSettingsCategory(category);
  if (category === 'plugins') pluginLoad();
}

function pluginSetStatus(message, error, reveal) {
  const node = document.getElementById('pluginStatus');
  if (node) {
    node.textContent = message || '';
    node.dataset.error = error ? '1' : '';
    // Above the form: an error from "Guardar plugin" at the bottom was otherwise out of view. Only for what
    // the user just pressed; background reloads do not move the view.
    if (reveal && message) node.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }
}

function pluginSetBusy(value) {
  pluginBusy = Boolean(value);
  for (const id of ['pluginInstallFolder', 'pluginInstallJson', 'pluginSaveForm', 'pluginRefresh']) {
    const button = document.getElementById(id);
    if (button) button.disabled = pluginBusy;
  }
  for (const check of document.querySelectorAll('#pluginList .plugin-toggle input[type=checkbox]')) {
    check.disabled = pluginBusy;
  }
}

async function pluginAction(body) {
  return requestJSON('/api/harness/plugins', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body)
  });
}

async function pluginLoad(keepStatus = false) {
if (pluginLoading) { pluginReloadPending = true; return; }
  pluginLoading = true;
  pluginSetBusy(true);
  try {
    const data = await requestJSON('/api/harness/plugins', { cache: 'no-store' });
    pluginItems = Array.isArray(data.plugins) ? data.plugins : [];
    pluginRootPath = data.root || '';
    pluginRender();
    if (!keepStatus) pluginSetStatus('');
  } catch (error) {
    pluginSetStatus(error.message, true);
  } finally {
pluginLoading = false;
pluginSetBusy(false);
if (pluginReloadPending) { pluginReloadPending = false; pluginLoad(keepStatus); }
  }
}

function pluginRender() {
  const list = document.getElementById('pluginList');
  if (!list) return;
  list.replaceChildren();
  if (typeof window.syncExtensionsBadge === 'function') window.syncExtensionsBadge();
  else {
    const badge = document.getElementById('sidebarPluginBadge');
    if (badge) badge.textContent = String(pluginItems.filter(item => item.enabled).length);
  }
  if (!pluginItems.length) {
    const empty = document.createElement('p');
    empty.className = 'mini plugin-empty';
    empty.textContent = uiText('No hay plugins instalados.');
    list.append(empty);
  }
  for (const item of pluginItems) {
    const card = document.createElement('article');
    card.className = 'plugin-card ext-card';
    card.dataset.plugin = item.id;

    const head = document.createElement('div');
    head.className = 'plugin-head ext-card-head';
    const dot = document.createElement('span');
    dot.className = 'ext-dot';
    dot.dataset.state = item.enabled ? 'ready' : 'off';
    dot.setAttribute('aria-hidden', 'true');
    const title = document.createElement('strong');
    title.textContent = item.name;
    const version = document.createElement('span');
    version.className = 'ext-pill';
    version.textContent = 'v' + (item.version || '1.0');
    const toggle = document.createElement('label');
    toggle.className = 'chk plugin-toggle';
    const check = document.createElement('input');
    check.type = 'checkbox';
    check.checked = Boolean(item.enabled);
    check.setAttribute('aria-label', uiText('Activar plugin') + ': ' + item.name);
    check.disabled = pluginBusy;
    check.onchange = async () => {
      check.disabled = true;
      try {
        await pluginAction({ action: 'toggle', id: item.id, enabled: check.checked });
        await pluginLoad();
      } catch (error) {
        check.checked = !check.checked;
        pluginSetStatus(error.message, true);
      } finally {
        check.disabled = pluginBusy;
      }
    };
    toggle.append(check, document.createTextNode(uiText('Activo')));
    head.append(dot, title, version, toggle);

    const description = document.createElement('p');
    description.className = 'mini';
    description.textContent = item.description || uiText('Sin descripción.');

    const meta = document.createElement('div');
    meta.className = 'plugin-meta';
    const size = item.instruction_chars ? uiDecimal(item.instruction_chars / 1024, 1) + ' KB' : uiText('Sin instrucciones');
    const cmdCount = item.commands ? item.commands.length : 0;
    meta.textContent = size + ' · ' + cmdCount + ' ' + uiText(cmdCount === 1 ? 'comando' : 'comandos') +
      (item.source && item.source !== 'local' ? ' · ' + item.source : '');
    card.append(head, description, meta);

    if (item.instructions) {
      const preview = document.createElement('details');
      preview.className = 'plugin-instructions-preview';
      const sum = document.createElement('summary');
      sum.textContent = uiText('Ver instrucciones');
      const pre = document.createElement('pre');
      pre.textContent = item.instructions;
      preview.append(sum, pre);
      card.append(preview);
    }

    if (item.commands && item.commands.length) {
      const commands = document.createElement('div');
      commands.className = 'plugin-commands';
      for (const command of item.commands) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'plugin-command';
        button.textContent = command.name;
        button.setAttribute('aria-label', uiText('Usar comando') + ': ' + command.name);
        button.onclick = () => {
          const input = document.getElementById('input');
          if (!input) return;
          input.value = command.prompt;
          input.dispatchEvent(new Event('input', { bubbles: true }));
          if (typeof setDrawer === 'function') setDrawer(false);
          input.focus();
        };
        commands.append(button);
      }
      card.append(commands);
    }

    const actions = document.createElement('div');
    actions.className = 'ext-card-actions';
    const edit = document.createElement('button');
    edit.type = 'button';
    edit.className = 'text-btn';
    edit.textContent = uiText('Editar');
    edit.onclick = () => pluginOpenEdit(item);
    actions.append(edit);

    if (item.can_reload) {
      const reload = document.createElement('button');
      reload.type = 'button';
      reload.className = 'text-btn';
      reload.textContent = uiText('Recargar');
      reload.title = uiText('Volver a leer plugin.json / SKILL.md desde su carpeta');
      reload.onclick = async () => {
        reload.disabled = true;
        try {
          await pluginAction({ action: 'reload', id: item.id });
          pluginSetStatus(uiText('Plugin recargado desde su carpeta.'));
          await pluginLoad(true);
        } catch (error) {
          pluginSetStatus(error.message, true);
          reload.disabled = false;
        }
      };
      actions.append(reload);
    }

    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'text-btn ext-danger';
    remove.textContent = uiText('Quitar');
    remove.onclick = async () => {
      if (!await valConfirm({
        title: uiText('¿Quitar este plugin?'),
        message: uiText('Se eliminará de tu lista de plugins. Los archivos originales de tu carpeta no se borran.'),
        confirm: uiText('Quitar'),
        danger: true
      })) return;
      remove.disabled = true;
      try {
        await pluginAction({ action: 'remove', id: item.id });
        if (pluginEditingId === item.id) pluginResetForm();
        await pluginLoad();
      } catch (error) {
        pluginSetStatus(error.message, true);
        remove.disabled = false;
      }
    };
    actions.append(remove);
    card.append(actions);
    list.append(card);
  }
  const root = document.getElementById('pluginRoot');
  if (root) root.textContent = pluginRootPath ? uiText('Carpeta de plugins') + ': ' + pluginRootPath : '';
}

async function pluginSaveForm() {
  if (pluginBusy) return;
  const name = document.getElementById('pluginName').value.trim();
  const version = document.getElementById('pluginVersion').value.trim() || '1.0.0';
  const description = document.getElementById('pluginDesc').value.trim();
  const instructions = document.getElementById('pluginInstructions').value.trim();
  const commands = [];
  for (const row of document.querySelectorAll('#pluginCmdRows .ext-cmd-row')) {
    const cname = row.querySelector('.ext-cmd-name')?.value.trim() || '';
    const cprompt = row.querySelector('.ext-cmd-prompt')?.value.trim() || '';
    if (!cname && !cprompt) continue;
    commands.push({ name: cname, prompt: cprompt });
  }
  if (!name) {
    pluginSetStatus(uiText('Escribe un nombre para el plugin.'), true, true);
    return;
  }
  const manifest = { name, version, description, instructions, commands };
  pluginSetBusy(true);
  try {
    if (pluginEditingId) {
      await pluginAction({ action: 'update', id: pluginEditingId, manifest });
      pluginSetStatus(uiText('Plugin actualizado.'));
    } else {
      await pluginAction({ action: 'install_manifest', manifest });
      pluginSetStatus(uiText('Plugin instalado.'));
    }
    pluginResetForm();
    document.getElementById('pluginEditorBox').open = false;
    await pluginLoad(true);
  } catch (error) {
    pluginSetStatus(error.message, true, true);
  } finally {
    pluginSetBusy(false);
  }
}

async function pluginInstallFolder() {
  if (pluginBusy) return;
  pluginSetBusy(true);
  try {
    const picked = await requestJSON('/api/models/pick', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind: 'plugin' }),
      signal: AbortSignal.timeout(310000)
    });
    if (!picked.path) return;
    await pluginAction({ action: 'install_path', path: picked.path });
    pluginSetStatus(uiText('Plugin instalado.'));
    await pluginLoad(true);
  } catch (error) {
    pluginSetStatus(error.message, true);
  } finally {
    pluginSetBusy(false);
  }
}

async function pluginInstallJson() {
  if (pluginBusy) return;
  let manifest;
  try {
    manifest = JSON.parse(document.getElementById('pluginManifest').value || '{}');
  } catch {
    pluginSetStatus(uiText('El JSON del plugin no es válido.'), true, true);
    return;
  }
  pluginSetBusy(true);
  try {
    await pluginAction({ action: 'install_manifest', manifest });
    document.getElementById('pluginManifest').value = '';
    document.getElementById('pluginEditorBox').open = false;
    pluginSetStatus(uiText('Plugin instalado.'));
    await pluginLoad(true);
  } catch (error) {
    pluginSetStatus(error.message, true, true);
  } finally {
    pluginSetBusy(false);
  }
}
