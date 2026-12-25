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
    this.captureListeners = {};
    this.listeners = {};
    this.disabled = false;
    this.offsetWidth = 50;
    this.offsetHeight = 30;
    this.offsetLeft = 0;
    this.offsetTop = 0;
    this.clicks = 0;
    this.isConnected = true;
    this._captured = new Set();
  }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k] ?? null; }
  addEventListener(type, fn, capture = false) {
    const bucket = capture ? this.captureListeners : this.listeners;
    (bucket[type] ||= []).push(fn);
  }
  removeEventListener(type, fn, capture = false) {
    const bucket = capture ? this.captureListeners : this.listeners;
    if (bucket[type]) bucket[type] = bucket[type].filter(item => item !== fn);
  }
  prepend(node) {
    if (node.parentElement) node.parentElement.children = node.parentElement.children.filter(c => c !== node);
    node.parentElement = this;
    this.children.unshift(node);
  }
  append(node) {
    if (node && node.parentElement) node.parentElement.children = node.parentElement.children.filter(c => c !== node);
    if (node) node.parentElement = this;
    this.children.push(node);
  }
  querySelector(selector) {
    if (selector === ':scope>.seg-pill') return this.children.find(c => c.classList.contains('seg-pill') && c.parentElement === this) || null;
    return null;
  }
  closest(selector) {
    if (selector === 'button') return this.tagName === 'BUTTON' ? this : null;
    if (selector === '.engine-profile-chip-more') return null;
    if (selector === '[data-composer-side]') return this.dataset.composerSide ? this : null;
    return null;
  }
  matches(selector) { return selector === '[data-composer-side]' && !!this.dataset.composerSide; }
  setPointerCapture(id) { this._captured.add(id); }
  hasPointerCapture(id) { return this._captured.has(id); }
  releasePointerCapture(id) { this._captured.delete(id); }
  click() { this.clicks += 1; }
  dispatchTrustedClick() {
    const event = {type: 'click', isTrusted: true, defaultPrevented: false, stopped: false,
      preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; }};
    for (const fn of [...(this.captureListeners.click || [])]) fn(event);
    if (!event.stopped) for (const fn of [...(this.listeners.click || [])]) fn(event);
    return event;
  }
}

function wait(ms) { return new Promise(resolve => setTimeout(resolve, ms)); }

async function testSegmentedControls() {
  const group = new FakeElement('div');
  group.offsetWidth = 100;
  const buttonA = new FakeElement('button');
  buttonA.id = 'a'; buttonA.setAttribute('aria-pressed', 'true'); buttonA.offsetLeft = 0; buttonA.parentElement = group;
  const buttonB = new FakeElement('button');
  buttonB.id = 'b'; buttonB.setAttribute('aria-pressed', 'false'); buttonB.offsetLeft = 50; buttonB.parentElement = group;
  group.children = [buttonA, buttonB];
  const rects = new Map();
  const elementFromPoint = (x, y) => {
    if (y < 0 || y > 30) return null;
    if (x >= 0 && x < 50) return buttonA;
    if (x >= 50 && x < 100) return buttonB;
    return null;
  };
  const docListeners = { capture: {}, bubble: {} };
  const document = {
    hidden: false,
    body: new FakeElement('body'),
    documentElement: {style: {setProperty() {}}},
    getElementById: id => id === 'windowControls' ? new FakeElement('div') : null,
    createElement: tag => new FakeElement(tag),
    elementFromPoint,
    addEventListener(type, fn, capture = false) {
      const bucket = capture ? docListeners.capture : docListeners.bubble;
      (bucket[type] ||= []).push(fn);
    },
    removeEventListener(type, fn, capture = false) {
      const bucket = capture ? docListeners.capture : docListeners.bubble;
      if (bucket[type]) bucket[type] = bucket[type].filter(item => item !== fn);
    },
    querySelectorAll(selector) {
      if (selector.includes('data-segmented')) return group.dataset.segmented ? [group] : [];
      if (selector.includes('agentModeSegments') || selector.includes('section-tabs')) return [group];
      return [];
    },
    fonts: null,
  };
  const context = {
    window: null,
    document,
    matchMedia: () => ({matches: false}),
    getComputedStyle: () => ({getPropertyValue: () => '0'}),
    requestAnimationFrame: fn => { fn(0); return 1; },
    setTimeout: (fn, ms) => ms >= 1000 ? 0 : setTimeout(fn, ms),
    clearTimeout,
    MutationObserver: class { observe() {} disconnect() {} },
    ResizeObserver: class { observe() {} disconnect() {} },
  };
  const winListeners = {capture: {}, bubble: {}};
  const winAdd = (type, fn, capture = false) => { ((capture ? winListeners.capture : winListeners.bubble)[type] ||= []).push(fn); };
  const winRemove = (type, fn, capture = false) => {
    const bucket = (capture ? winListeners.capture : winListeners.bubble)[type];
    if (bucket) (capture ? winListeners.capture : winListeners.bubble)[type] = bucket.filter(item => item !== fn);
  };
  context.window = context;
  context.addEventListener = winAdd;
  context.removeEventListener = winRemove;
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(__dirname, '..', 'agent/ui/app/core/window-chrome.js'), 'utf8'), context);
  const vmWindow = vm.runInContext('window', context);
  assert.ok(context.VALSegmented && typeof context.VALSegmented.scan === 'function');
  assert.ok(group.querySelector(':scope>.seg-pill'), 'segmented pill was attached');
  const emitDoc = (type, event) => {
    for (const fn of [...(docListeners.capture[type] || [])]) fn(event);
  };
  const emitWin = (type, event) => {
    for (const fn of [...(winListeners.capture[type] || [])]) fn(event);
  };
  const pointer = (x, y, target) => ({pointerId: 1, button: 0, buttons: 1, clientX: x, clientY: y, target,
    preventDefault() {}, stopPropagation() {}});

  // Small horizontal movement (8 px) still on the same option must activate that option on release.
  buttonA.dispatchEvent = undefined;
  for (const fn of [...(group.listeners.pointerdown || [])]) fn(pointer(10, 10, buttonA));
  emitDoc('pointermove', pointer(18, 10, buttonA));
  emitDoc('pointerup', pointer(18, 10, buttonA));
  await wait(60);
  assert.equal(buttonA.clicks, 1, 'micro-move click activates the original option');
  assert.equal(buttonB.clicks, 0);

  // Sliding to the other option and releasing still chooses the option under the pointer.
  for (const fn of [...(group.listeners.pointerdown || [])]) fn(pointer(10, 10, buttonA));
  emitDoc('pointermove', pointer(20, 10, buttonA));
  emitDoc('pointermove', pointer(60, 10, buttonB));
  emitDoc('pointerup', pointer(60, 10, buttonB));
  await wait(60);
  assert.equal(buttonA.clicks, 1);
  assert.equal(buttonB.clicks, 1, 'dragged option activates once on release');
  const pill = group.querySelector(':scope>.seg-pill');
  assert.equal(pill.style.transform, 'translate(50px,0px)', 'drag preview follows the option under the pointer');
  // The simulated handler did not mark B active (kept A selected): the preview must snap back to A.
  await wait(420);
  assert.equal(pill.style.transform, 'translate(0px,0px)', 'a refused click snaps the pill back to the real selection');

  // Releasing outside every option does not activate anything, and the preview pill returns to the real selection.
  for (const fn of [...(group.listeners.pointerdown || [])]) fn(pointer(10, 10, buttonA));
  emitDoc('pointermove', pointer(20, 10, buttonA));
  emitDoc('pointermove', pointer(60, 10, buttonB));
  assert.equal(pill.style.transform, 'translate(50px,0px)', 'preview follows the pointer before release');
  emitDoc('pointerup', pointer(300, 10, buttonA));
  await wait(60);
  assert.equal(buttonA.clicks, 1, 'release outside the group chooses nothing');
  assert.equal(buttonB.clicks, 1, 'release outside the group activates no other option');
  assert.equal(pill.style.transform, 'translate(0px,0px)', 'release outside restores the pill to the real selection');

  // Moving focus from a previously clicked option fires blur on that descendant button; that blur
  // reaches window capture listeners but must not cancel the new drag gesture.
  for (const fn of [...(group.listeners.pointerdown || [])]) fn(pointer(60, 10, buttonB));
  emitWin('blur', {target: buttonA});
  emitDoc('pointermove', pointer(68, 10, buttonB));
  emitDoc('pointerup', pointer(68, 10, buttonB));
  await wait(60);
  assert.equal(buttonB.clicks, 2, 'descendant blur does not cancel a segmented drag');

  // The window itself losing focus cancels the gesture and restores the preview pill.
  for (const fn of [...(group.listeners.pointerdown || [])]) fn(pointer(10, 10, buttonA));
  emitDoc('pointermove', pointer(20, 10, buttonA));
  emitDoc('pointermove', pointer(60, 10, buttonB));
  assert.equal(pill.style.transform, 'translate(50px,0px)');
  emitWin('blur', {target: vmWindow});
  await wait(60);
  emitDoc('pointermove', pointer(20, 10, buttonA));
  emitDoc('pointerup', pointer(20, 10, buttonA));
  assert.equal(buttonA.clicks, 1, 'window blur cancels the segmented drag');
  assert.equal(pill.style.transform, 'translate(0px,0px)', 'cancelled drag restores the pill');
}

function extractFunction(source, signature) {
  const start = source.indexOf(signature);
  assert.ok(start >= 0, 'function not found: ' + signature);
  let index = source.indexOf('{', start);
  let depth = 0;
  let quote = null;
  let lineComment = false;
  let blockComment = false;
  for (let i = index; i < source.length; i++) {
    const ch = source[i], next = source[i + 1];
    if (lineComment) { if (ch === '\n') lineComment = false; continue; }
    if (blockComment) { if (ch === '*' && next === '/') { blockComment = false; i++; } continue; }
    if (quote) { if (ch === '\\') { i++; continue; } if (ch === quote) quote = null; continue; }
    if (ch === '/' && next === '/') { lineComment = true; i++; continue; }
    if (ch === '/' && next === '*') { blockComment = true; i++; continue; }
    if (ch === "'" || ch === '"' || ch === '`') { quote = ch; continue; }
    if (ch === '{') depth++;
    if (ch === '}') { depth--; if (depth === 0) return source.slice(start, i + 1); }
  }
  throw new Error('unterminated function: ' + signature);
}

async function testComposerButtonDrag() {
  const source = fs.readFileSync(path.join(__dirname, '..', 'agent/ui/app/settings/settings.js'), 'utf8');
  const fnSource = extractFunction(source, 'function bindComposerButtonDrag(button)');
  const button = new FakeElement('button');
  button.id = 'mcpBtn';
  button.getAttribute = name => name === 'draggable' ? null : null;
  button.removeAttribute = () => {};
  button.getBoundingClientRect = () => ({left: 100, top: 500, width: 36, height: 28});
  const groupLeft = new FakeElement('div');
  groupLeft.dataset.composerSide = 'left';
  groupLeft.getBoundingClientRect = () => ({left: 0, top: 0, width: 200, height: 40});
  groupLeft.children.push(button);
  button.parentElement = groupLeft;
  const groupRight = new FakeElement('div');
  groupRight.dataset.composerSide = 'right';
  groupRight.getBoundingClientRect = () => ({left: 300, top: 0, width: 100, height: 40});
  const toolbar = new FakeElement('div');
  toolbar.className = 'composer-tools';
  toolbar.getBoundingClientRect = () => ({left: 0, top: 0, right: 500, bottom: 100, width: 500, height: 100});
  const indicator = new FakeElement('span');
  indicator.remove = () => { indicator.parentElement = null; };
  const docListeners = {};
  const document = {
    addEventListener(type, fn, capture = false) { if (capture) (docListeners[type] ||= []).push(fn); },
    removeEventListener(type, fn, capture = false) { if (docListeners[type]) docListeners[type] = docListeners[type].filter(item => item !== fn); },
    querySelectorAll() { return []; },
    elementFromPoint(x, y) { return y >= 0 && y <= 100 && x >= 0 && x <= 500 ? groupLeft : null; },
  };
  const state = {dropCalls: 0, finishCalls: 0, changeCalls: []};
  const context = {
    window: null,
    document,
    button,
    busy: false,
    engineBusy: false,
    draggingControl: null,
    draggingButtonEl: null,
    composerDropPlan: null,
    composerDropIndicator: indicator,
    COMPOSER_LABELS: {mcpBtn: 'Herramientas'},
    uiText: value => value,
    requestAnimationFrame: fn => { fn(0); return 1; },
    setTimeout, clearTimeout,
    $: selector => selector === '.composer-tools' ? toolbar : selector === '#composerRight' ? groupRight : selector === '#composerLeft' ? groupLeft : null,
    __state: state,
  };
  const winListeners = {capture: {}, bubble: {}};
  const winAdd = (type, fn, capture = false) => { ((capture ? winListeners.capture : winListeners.bubble)[type] ||= []).push(fn); };
  const winRemove = (type, fn, capture = false) => {
    const bucket = (capture ? winListeners.capture : winListeners.bubble)[type];
    if (bucket) (capture ? winListeners.capture : winListeners.bubble)[type] = bucket.filter(item => item !== fn);
  };
  context.window = context;
  context.addEventListener = winAdd;
  context.removeEventListener = winRemove;
  vm.createContext(context);
  vm.runInContext(`
    function showComposerDrop(group){
      __state.dropCalls += 1;
      composerDropPlan = {side: group && group.dataset.composerSide || 'left', before: null};
    }
    function finishComposerDrag(){
      __state.finishCalls += 1;
      draggingControl = null; composerDropPlan = null; draggingButtonEl = null;
      composerDropIndicator.remove();
    }
    function changeComposerControl(id, side, before, animate){
      __state.changeCalls.push([id, side, before, animate]);
    }
  `, context);
  vm.runInContext(fnSource, context);
  const vmWindow = vm.runInContext('window', context);
  context.bindComposerButtonDrag(button);
  assert.notEqual(button.draggable, true, 'composer buttons are not HTML5 draggable (which cancels clicks)');
  assert.notEqual(button.getAttribute('draggable'), 'true', 'no draggable attribute is set');
  let clicks = 0;
  button.addEventListener('click', () => { clicks += 1; });
  const pointer = (x, y) => ({pointerId: 1, button: 0, buttons: 1, clientX: x, clientY: y, target: button,
    preventDefault() { this.defaultPrevented = true; }, stopPropagation() {}});
  const emit = (type, event) => { for (const fn of [...(docListeners[type] || [])]) fn(event); };
  const emitWin = (type, event) => { for (const fn of [...(winListeners.capture[type] || [])]) fn(event); };

  // Clean click.
  for (const fn of [...(button.listeners.pointerdown || [])]) fn(pointer(10, 10));
  emit('pointerup', pointer(10, 10));
  button.dispatchTrustedClick();
  assert.equal(clicks, 1, 'clean click activates the button');

  // Slight movement under the drag threshold still clicks.
  for (const fn of [...(button.listeners.pointerdown || [])]) fn(pointer(10, 10));
  emit('pointermove', pointer(17, 10));
  emit('pointerup', pointer(17, 10));
  button.dispatchTrustedClick();
  assert.equal(clicks, 2, 'click with small movement is not cancelled');
  assert.equal(state.changeCalls.length, 0, 'small movement does not reorder');

  // Real drag: threshold reached, drop shown, reorder on release, click swallowed even for a long drag.
  for (const fn of [...(button.listeners.pointerdown || [])]) fn(pointer(10, 10));
  emit('pointermove', pointer(30, 10));
  assert.ok(state.dropCalls >= 1, 'dragging shows the drop indicator');
  await wait(350);
  emit('pointerup', pointer(30, 10));
  assert.equal(JSON.stringify(state.changeCalls), JSON.stringify([['mcpBtn', 'left', null, true]]), 'release applies the reorder once');
  const swallowed = button.dispatchTrustedClick();
  assert.equal(clicks, 2, 'the click generated by a drag is suppressed');
  assert.equal(swallowed.defaultPrevented, true);
  assert.equal(state.finishCalls >= 1, true);

  // Releasing outside the toolbar cancels the reorder.
  state.changeCalls.length = 0;
  for (const fn of [...(button.listeners.pointerdown || [])]) fn(pointer(10, 10));
  emit('pointermove', pointer(30, 10));
  emit('pointermove', pointer(900, 900));
  emit('pointerup', pointer(900, 900));
  assert.equal(state.changeCalls.length, 0, 'release outside the toolbar does not reorder');

  // Focus moving between composer buttons emits a descendant blur; the drag must keep working.
  state.changeCalls.length = 0;
  for (const fn of [...(button.listeners.pointerdown || [])]) fn(pointer(10, 10));
  emitWin('blur', {target: groupLeft});
  emit('pointermove', pointer(30, 10));
  emit('pointerup', pointer(30, 10));
  assert.equal(JSON.stringify(state.changeCalls), JSON.stringify([['mcpBtn', 'left', null, true]]), 'descendant blur does not cancel a composer drag');

  // The window losing focus still cancels a composer drag.
  state.changeCalls.length = 0;
  for (const fn of [...(button.listeners.pointerdown || [])]) fn(pointer(10, 10));
  emitWin('blur', {target: vmWindow});
  emit('pointermove', pointer(30, 10));
  emit('pointerup', pointer(30, 10));
  assert.equal(state.changeCalls.length, 0, 'window blur cancels a composer drag');
}

function testClickMotionCss() {
  const fs = require('node:fs');
  const path = require('node:path');
  const read = rel => fs.readFileSync(path.join(__dirname, '..', rel), 'utf8');
  const settingsCss = read('agent/ui/styles/panels/01-inspector-and-settings.css');
  assert.doesNotMatch(settingsCss, /button\{transition-duration:var\(--motion-duration\);\}/, 'buttons must not animate every property at the full 620 ms speed');
  const buttonRule = [...settingsCss.matchAll(/(?:^|\n)button\{([^}]*)\}/g)].map(m => m[1]).find(body => /transition-duration/.test(body));
  assert.ok(buttonRule, 'generic buttons keep a short transition');
  assert.match(buttonRule, /min\(var\(--motion-duration,620ms\),\s*140ms\)/, 'generic button transitions are capped to 140 ms');
  const dialogRule = [...settingsCss.matchAll(/dialog\[open\]\{([^}]*)\}/g)].map(m => m[1]).find(body => /animation\s*:/.test(body));
  assert.ok(dialogRule);
  assert.match(dialogRule, /calc\(var\(--motion-duration\) \* \.3\)/, 'dialog entrance follows the speed at a snappy 30%');
}

async function main() {
  testClickMotionCss();
  await testSegmentedControls();
  await testComposerButtonDrag();
  console.log('UI click gestures OK');
}

main().catch(error => { console.error(error); process.exitCode = 1; });
