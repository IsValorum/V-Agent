const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');

class FakeClassList {
  constructor(el) { this.el = el; }
  _list() { return String(this.el.className || '').split(/\s+/).filter(Boolean); }
  contains(name) { return this._list().includes(name); }
  add(...names) { const s = new Set(this._list()); names.forEach(n => n && s.add(n)); this.el.className = [...s].join(' '); }
  remove(...names) { const r = new Set(names); this.el.className = this._list().filter(n => !r.has(n)).join(' '); }
  toggle(name, force) { const on = force === undefined ? !this.contains(name) : !!force; if (on) this.add(name); else this.remove(name); return on; }
}

class FakeElement {
  constructor(tag = 'div') {
    this.tagName = String(tag).toUpperCase();
    this.id = '';
    this.className = '';
    this.classList = new FakeClassList(this);
    this.dataset = {};
    this.style = {};
    this.children = [];
    this.parentElement = null;
    this.attributes = {};
    this.listeners = {};
    this._text = '';
    this.value = '';
  }
  set textContent(v) { this._text = String(v ?? ''); this.children = []; }
  get textContent() { return this.children.length ? this.children.map(c => c.textContent).join('') : this._text; }
  setAttribute(k, v) { this.attributes[k] = String(v); if (k === 'id') this.id = String(v); }
  getAttribute(k) { return k === 'id' ? this.id : (this.attributes[k] ?? null); }
  appendChild(child) { if (child.parentElement) child.parentElement.children = child.parentElement.children.filter(c => c !== child); child.parentElement = this; this.children.push(child); return child; }
  append(...nodes) { for (const n of nodes) { if (n && typeof n === 'object') this.appendChild(n); else this._text += String(n ?? ''); } }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  querySelectorAll(sel) {
    const wanted = sel.startsWith('.') ? sel.slice(1) : null;
    const out = [];
    const walk = node => {
      for (const c of node.children) {
        if ((wanted && c.classList.contains(wanted)) || (!wanted && c.tagName.toLowerCase() === sel.toLowerCase())) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
}

async function main() {
  const openPlan = new FakeElement('button');
  openPlan.id = 'openPlan';
  const planHost = new FakeElement('div');
  planHost.id = 'planHost';
  const planWindow = new FakeElement('section');
  planWindow.id = 'planWindow';
  const byId = {openPlan, planHost, planWindow};
  const document = {getElementById: id => byId[id] || null, createElement: tag => new FakeElement(tag)};
  let todos = [];
  const posts = [];
  const context = {
    document,
    requestJSON: async (url, opts) => {
      if (opts?.method === 'POST') {
        const body = JSON.parse(opts.body);
        posts.push(body);
        if (body.action === 'add') todos = [...todos, {content: body.text, status: 'pending'}];
        else if (body.action === 'status') todos = todos.map((t, i) => i === body.index ? {...t, status: body.status} : (body.status === 'in_progress' && t.status === 'in_progress' ? {...t, status: 'pending'} : t));
        else if (body.action === 'remove') todos = todos.filter((_, i) => i !== body.index);
        else if (body.action === 'clear') todos = [];
        return {todos};
      }
      return {todos};
    },
    activeChatId: () => 'chat-1',
    ensureConversationId: () => 'chat-1',
    uiText: s => s,
    VALWindows: {isOpen: () => false, toggle: () => {}, arrange: () => {}},
    VALI18n: {onChange: () => {}},
  };
  context.window = context;
  vm.createContext(context);
  const src = fs.readFileSync(path.join(__dirname, '..', 'agent', 'ui', 'app', 'chat', 'plan-window.js'), 'utf8');
  vm.runInContext(src, context);

  // Empty plan leaves the button unlit.
  await context.VALPlanWindow.load();
  assert.equal(openPlan.classList.contains('agent-active'), false);
  assert.equal(openPlan.dataset.planStatus, '');

  // Active plan lights the button yellow and renders checklist rows.
  todos = [{content: 'First step', status: 'in_progress'}, {content: 'Second step', status: 'pending'}];
  await context.VALPlanWindow.load();
  assert.equal(openPlan.classList.contains('agent-active'), true);
  assert.equal(openPlan.classList.contains('plan-active'), true);
  assert.equal(openPlan.dataset.planStatus, 'active');
  assert.equal(planHost.querySelectorAll('.plan-item').length, 2);
  assert.equal(planHost.querySelectorAll('.plan-item-text')[0].dataset.userContent, '1',
    'step content must opt out of generic i18n replacement');

  // Clicking the first checkbox advances in_progress -> completed.
  planHost.querySelectorAll('.plan-check')[0].onclick();
  await new Promise(r => setImmediate(r));
  assert.deepEqual(posts.at(-1), {conversation_id: 'chat-1', action: 'status', index: 0, status: 'completed'});

  // When all steps are completed the button turns green.
  todos = [{content: 'First step', status: 'completed'}];
  await context.VALPlanWindow.load();
  assert.equal(openPlan.classList.contains('plan-completed'), true);
  assert.equal(openPlan.classList.contains('plan-active'), false);
  assert.equal(openPlan.dataset.planStatus, 'completed');

  // Verify the "Eliminar" -> "Uninstall" bug is fixed in goal-window.js and load-settings.js.
  const goalSrc = fs.readFileSync(path.join(__dirname, '..', 'agent', 'ui', 'app', 'chat', 'goal-window.js'), 'utf8');
  assert.ok(!goalSrc.includes("uiText('Eliminar')"), 'goal-window must not use Eliminar (translated as Uninstall)');
  const loadSrc = fs.readFileSync(path.join(__dirname, '..', 'agent', 'ui', 'app', 'models', 'load-settings.js'), 'utf8');
  assert.ok(!loadSrc.includes("confirm:'Eliminar'"), 'profile delete confirm must not use Eliminar');

  // The plan window title/close labels are static HTML: they are only translated when the
  // window root is registered with the i18n observer (goalWindow already is).
  const prefs = fs.readFileSync(path.join(__dirname, '..', 'agent', 'ui', 'app', 'settings', 'client-preferences.js'), 'utf8');
  assert.ok(prefs.includes("'#planWindow'"), 'planWindow must be included in the i18n-observed selectors');
  const locales = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'agent', 'ui', 'locales.json'), 'utf8'));
  assert.equal(locales['Plan de tareas'].en, 'Task plan');
  assert.equal(Object.keys(locales['Plan de tareas']).length, 13);

  console.log(JSON.stringify({plan_window: true}));
}

main().catch(err => { console.error(err); process.exit(1); });
