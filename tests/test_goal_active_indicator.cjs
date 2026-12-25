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
    this.children = [];
    this.parentElement = null;
    this.attributes = {};
    this.listeners = {};
    this._text = '';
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
  const openGoal = new FakeElement('button');
  openGoal.id = 'openGoal';
  const goalHost = new FakeElement('div');
  goalHost.id = 'goalHost';
  const goalWindow = new FakeElement('section');
  goalWindow.id = 'goalWindow';
  const byId = {openGoal, goalHost, goalWindow};
  const document = {getElementById: id => byId[id] || null, createElement: tag => new FakeElement(tag)};
  let currentGoal = null;
  let requests = 0;
  let fail = false;
  const context = {
    document,
    requestJSON: async () => {
      requests += 1;
      if (fail) throw new Error('sin conexión');
      return {goal: currentGoal ? {...currentGoal} : null};
    },
    activeChatId: () => 'chat-goal',
    uiText: value => value,
  };
  context.window = context;
  let arranged = 0;
  context.VALWindows = {isOpen: () => false, toggle: () => {}, arrange: () => { arranged += 1; }};
  vm.createContext(context);
  const source = fs.readFileSync(path.join(__dirname, '..', 'agent/ui/app/chat/goal-window.js'), 'utf8');
  vm.runInContext(source, context);
  assert.equal(openGoal.classList.contains('agent-active'), false);

  // The goal window is closed, but a goal update must still light the top-bar target.
  currentGoal = {text: 'Terminar la tarea', status: 'active'};
  context.VALGoalWindow.refresh();
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(requests, 1, 'refresh loads the goal even with the window closed');
  assert.equal(openGoal.classList.contains('agent-active'), true, 'active goal lights the button');
  assert.equal(openGoal.classList.contains('goal-active'), true, 'active goal uses the yellow state');
  assert.equal(openGoal.classList.contains('goal-completed'), false);
  assert.equal(openGoal.dataset.goalStatus, 'active');
  assert.equal(openGoal.getAttribute('aria-expanded'), 'false', 'the lit goal button is not an open window');

  currentGoal = {text: 'Terminar la tarea', status: 'completed'};
  context.VALGoalWindow.refresh();
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(openGoal.classList.contains('agent-active'), true, 'completed goal stays lit');
  assert.equal(openGoal.classList.contains('goal-completed'), true, 'completed goal uses the green state');
  assert.equal(openGoal.classList.contains('goal-active'), false);
  assert.equal(openGoal.dataset.goalStatus, 'completed');

  currentGoal = {text: 'Terminar la tarea', status: 'paused'};
  context.VALGoalWindow.refresh();
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(openGoal.classList.contains('agent-active'), false, 'paused goal is not in progress');
  assert.equal(openGoal.classList.contains('goal-active'), false);
  assert.equal(openGoal.classList.contains('goal-completed'), false);
  assert.equal(openGoal.dataset.goalStatus, 'paused');

  currentGoal = {text: 'Terminar la tarea', status: 'active'};
  context.VALGoalWindow.refresh();
  await new Promise(resolve => setTimeout(resolve, 0));
  currentGoal = null;
  context.VALGoalWindow.refresh();
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(openGoal.classList.contains('agent-active'), false, 'cleared goal removes the lit state');
  assert.equal(openGoal.classList.contains('goal-completed'), false);
  assert.equal(openGoal.dataset.goalStatus, '');

  // With the window open, new content asks the layout manager to fit the AUTO_HEIGHT window.
  context.VALWindows.isOpen = id => id === 'goal';
  const arrangedBefore = arranged;
  currentGoal = {text: 'Objetivo visible', status: 'active'};
  context.VALGoalWindow.refresh();
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.ok(arranged > arrangedBefore, 'rendered goal content relayouts the open goal window');

  currentGoal = {text: 'Otra tarea', status: 'active'};
  context.VALGoalWindow.refresh();
  await new Promise(resolve => setTimeout(resolve, 0));
  fail = true;
  context.VALGoalWindow.refresh();
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(openGoal.classList.contains('agent-active'), false, 'a failed goal read does not leave a stale glow');

  // New chat without a conversation id: the goal window still offers its interface, and saving creates
  // the conversation id first so the first message later keeps the same goal.
  const fresh = new FakeElement('div');
  const freshHost = new FakeElement('div');
  freshHost.id = 'goalHost';
  const freshWin = new FakeElement('section');
  freshWin.id = 'goalWindow';
  const freshOpen = new FakeElement('button');
  freshOpen.id = 'openGoal';
  const freshById = {openGoal: freshOpen, goalHost: freshHost, goalWindow: freshWin};
  let created = false;
  let activeId = '';
  let savedGoal = null;
  const posts = [];
  const freshContext = {
    document: {getElementById: id => freshById[id] || null, createElement: tag => new FakeElement(tag)},
    requestJSON: async (url, init) => {
      if (init && init.method === 'POST') {
        const body = JSON.parse(init.body);
        posts.push(body);
        if (body.action === 'set') savedGoal = {text: body.text, status: 'active'};
        return {goal: savedGoal};
      }
      return {goal: savedGoal && url.includes('chat-new') ? {...savedGoal} : null};
    },
    activeChatId: () => activeId,
    ensureConversationId: () => { created = true; activeId = 'chat-new'; return activeId; },
    uiText: value => value,
  };
  freshContext.window = freshContext;
  freshContext.VALWindows = {isOpen: () => false, toggle: () => {}, arrange: () => {}};
  vm.createContext(freshContext);
  vm.runInContext(source, freshContext);
  await freshContext.VALGoalWindow.load();
  await new Promise(resolve => setTimeout(resolve, 0));
  const field = freshHost.querySelector('.goal-text');
  assert.ok(field, 'a brand-new chat shows the goal form instead of a dead message');
  assert.ok(freshHost.textContent.includes('chat nuevo'));
  const save = freshHost.querySelectorAll('button').find(button => button.textContent.includes('Guardar objetivo'));
  assert.ok(save, 'the new-chat goal form has a save button');
  field.value = 'Preparar el informe';
  save.onclick();
  await new Promise(resolve => setTimeout(resolve, 0));
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(created, true, 'saving a goal in a new chat creates its conversation id');
  assert.equal(posts.length, 1);
  assert.equal(posts[0].conversation_id, 'chat-new');
  assert.equal(posts[0].action, 'set');
  assert.equal(posts[0].text, 'Preparar el informe');
  assert.equal(freshOpen.classList.contains('goal-active'), true, 'the saved new-chat goal lights yellow');
  assert.equal(freshHost.querySelector('.goal-title')?.textContent, 'Preparar el informe');
  console.log('goal active indicator OK');
}

main().catch(error => { console.error(error); process.exitCode = 1; });
