const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');

const registry = new Map();

class FakeElement {
  constructor(tag = 'div') {
    this.tagName = String(tag).toUpperCase();
    this._id = '';
    this.className = '';
    this.dataset = {};
    this.style = {};
    this.children = [];
    this.parentElement = null;
    this.attributes = {};
    this.listeners = {};
    this.textContent = '';
    this.value = '';
    this.checked = false;
    this.disabled = false;
    this.required = false;
    this.type = '';
    this.onclick = null;
    this.innerHTML = '';
    this._valid = true;
  }
  set id(value) { this._id = String(value); registry.set(this._id, this); }
  get id() { return this._id; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  append(...nodes) {
    for (const node of nodes) {
      if (node && typeof node === 'object') this.appendChild(node);
      else this.textContent += String(node ?? '');
    }
  }
  appendChild(child) {
    if (child.parentElement) child.parentElement.children = child.parentElement.children.filter(c => c !== child);
    child.parentElement = this;
    this.children.push(child);
    return child;
  }
  insertBefore(child, before) {
    if (child.parentElement) child.parentElement.children = child.parentElement.children.filter(c => c !== child);
    const index = this.children.indexOf(before);
    child.parentElement = this;
    if (index < 0) this.children.push(child);
    else this.children.splice(index, 0, child);
    return child;
  }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  checkValidity() { return this._valid; }
  reportValidity() {}
}

async function main() {
  const make = (tag, id) => { const el = new FakeElement(tag); el.id = id; return el; };
  const settingsTools = make('section', 'settings-tools');
  const settingsToolsHost = make('div', 'settingsToolsHost');
  settingsTools.append(settingsToolsHost);
  registry.set('mcpOptionsFields', make('div', 'mcpOptionsFields'));
  const save = make('button', 'saveMCPOptions');
  save.disabled = true;
  registry.set('mcpOptionsState', make('span', 'mcpOptionsState'));
  const deferButton = make('button', 'deferToolsBtn');
  deferButton.setAttribute('aria-checked', 'true');

  let serverDefer = true;
  const requests = [];
  const fetch = async (url, init) => {
    if (init && init.method === 'POST') {
      const body = JSON.parse(init.body);
      requests.push({url, body});
      serverDefer = !!(body.tools && body.tools.defer);
      return {ok: true, status: 200, json: async () => ({...body})};
    }
    return {
      ok: true, status: 200,
      json: async () => ({
        search: {provider: 'exa', region: 'wt-wt', language: 'auto', timelimit: '', count: 5, safesearch: 'off',
          filter_ads: true, timeout: 10, visit_tokens: 1500, include_links: true, include_tables: true, max_result_chars: 0},
        documents: {extract_mode: 'auto', max_pages: 0, max_chars: 24000, include_tables: true, ocr_scanned: true, include_metadata: true},
        pc: {command_timeout: 60, max_result_chars: 8000, browser_clean: true},
        tools: {defer: serverDefer},
      }),
    };
  };
  const document = {
    getElementById: id => registry.get(id) || null,
    createElement: tag => new FakeElement(tag),
  };
  let refreshed = 0;
  const context = {
    document,
    window: null,
    fetch,
    setTimeout, clearTimeout,
    IntersectionObserver: class {
      constructor(cb) { this.cb = cb; }
      observe() { this.cb([{isIntersecting: true}]); }
      disconnect() { this.disconnected = true; }
    },
    VALI18n: {t: value => value, observe() {}},
    refreshToolCost: () => { refreshed += 1; },
  };
  context.window = context;
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(__dirname, '..', 'agent/ui/standalone/mcp.js'), 'utf8'), context);
  context.setupMCPOptions();
  await new Promise(resolve => setTimeout(resolve, 0));
  await new Promise(resolve => setTimeout(resolve, 0));

  assert.equal(save.disabled, false, 'options load successfully and enable Save');
  assert.equal(registry.get('mcpOptionsState').textContent, '', 'no load error is shown');
  const deferBox = registry.get('mcpopt-tools-defer');
  assert.ok(deferBox, 'the on-demand checkbox exists');
  assert.equal(deferBox.checked, true, 'saved defer value reaches the checkbox');
  assert.equal(registry.get('mcpopt-pc-command_timeout').value, 60);
  assert.equal(registry.get('mcpopt-pc-browser_clean').checked, true, 'the browser cleaning option reaches its checkbox');
  assert.equal(registry.get('mcpopt-search-provider').value, 'exa');

  deferBox.checked = false;
  await save.onclick();
  assert.equal(requests.length, 1, 'Save posts the options once');
  const body = requests[0].body;
  assert.equal('hf' in body, false, 'the removed Hugging Face section is not sent');
  assert.deepEqual(Object.keys(body).sort(), ['documents', 'pc', 'search', 'tools']);
  assert.equal(body.tools.defer, false, 'the on-demand checkbox is persisted');
  assert.equal(body.pc.command_timeout, 60);
  assert.equal(body.pc.browser_clean, true, 'the browser cleaning option is persisted');
  assert.equal(registry.get('mcpOptionsState').textContent, 'Guardado en este equipo');
  assert.equal(deferButton.getAttribute('aria-checked'), 'false', 'the tools-window switch follows the saved value');
  assert.ok(refreshed >= 1, 'tool cost is refreshed after saving');
  console.log('MCP options UI OK');
}

main().catch(error => { console.error(error); process.exitCode = 1; });
