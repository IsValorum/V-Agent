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
    this.listeners = {};
    this.hidden = false;
    this.isConnected = true;
    this.offsetHeight = 0;
    this.scrollHeight = 0;
  }
  append(child) { if (child.parentElement) child.parentElement.children = child.parentElement.children.filter(c => c !== child); child.parentElement = this; this.children.push(child); return child; }
  appendChild(child) { return this.append(child); }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  dispatchEvent() {}
  setAttribute() {}
}

function main() {
  const goalWindow = new FakeElement('section');
  goalWindow.id = 'goalWindow';
  const header = new FakeElement('header');
  header.offsetHeight = 44;
  const body = new FakeElement('div');
  body.className = 'fw-body';
  body.scrollHeight = 220;
  goalWindow.querySelector = sel => sel.includes('.fw-body') ? body : (sel.includes('.fw-head') ? header : null);
  goalWindow.getBoundingClientRect = () => {
    const left = parseFloat(goalWindow.style.left) || 0, top = parseFloat(goalWindow.style.top) || 0;
    const width = parseFloat(goalWindow.style.width) || 0, height = parseFloat(goalWindow.style.height) || 0;
    return {left, top, width, height, right: left + width, bottom: top + height};
  };
  const openGoal = new FakeElement('button');
  openGoal.id = 'openGoal';
  openGoal.getClientRects = () => [{width: 32, height: 32}];
  openGoal.getBoundingClientRect = () => ({left: 900, top: 14, right: 932, bottom: 46, width: 32, height: 32});

  const byId = {goalWindow, openGoal};
  let layer = null;
  const document = {
    hidden: false,
    body: new FakeElement('body'),
    documentElement: {style: {setProperty() {}}},
    getElementById: id => byId[id] || null,
    createElement: tag => new FakeElement(tag),
    addEventListener() {},
  };
  const context = {
    window: null,
    document,
    innerWidth: 1000,
    innerHeight: 700,
    matchMedia: () => ({matches: false}),
    getComputedStyle: () => ({getPropertyValue: () => '0'}),
    localStorage: {getItem: () => null, setItem() {}},
    fetch: () => Promise.resolve({ok: true, json: () => Promise.resolve({})}),
    setTimeout, clearTimeout, requestAnimationFrame: fn => { fn(0); return 1; }, cancelAnimationFrame() {},
    CustomEvent: class { constructor(type) { this.type = type; } },
  };
  context.window = context;
  context.addEventListener = () => {};
  vm.createContext(context);
  const source = fs.readFileSync(path.join(__dirname, '..', 'agent/ui/app/core/windows.js'), 'utf8');
  vm.runInContext(source, context);
  assert.ok(context.VALWindows && context.VALWindows.open, 'VALWindows is exposed');
  assert.equal(context.VALWindows.open('goal'), true);
  const style = goalWindow.style;
  assert.equal(style.width, '380px', 'goal window keeps its dropdown width');
  assert.equal(style.left, '552px', 'right edge aligns with the top-bar goal button');
  assert.equal(style.top, '54px', 'top edge sits 8px below the goal button');
  assert.ok(parseInt(style.height, 10) >= 240, 'auto height measures its content: ' + style.height);

  // Narrow viewport: the dropdown stays inside the screen without covering the button.
  context.innerWidth = 400;
  context.VALWindows.reconcile();
  assert.equal(style.left, '12px', 'clamped to the left edge on a narrow viewport');
  assert.ok(parseInt(style.width, 10) <= 376, 'width shrinks to fit the viewport');
  console.log('goal window layout OK');
}

main();
