// The desktop window gets a small VALDesktop bridge instead of the full window.__TAURI__ API.
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict'), path = require('node:path');
const root = path.join(__dirname, '..');
const source = fs.readFileSync(path.join(root, 'agent/ui/app/core/desktop-bridge.js'), 'utf8');

(async () => {
  const calls = [], listeners = {};
  const internals = {
    metadata: {currentWindow: {label: 'main'}},
    invoke(command, args) { calls.push([command, args]); return Promise.resolve(true); },
  };
  const window = {
    __TAURI_INTERNALS__: internals, innerWidth: 800, innerHeight: 600,
    addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
    removeEventListener(type, fn) { listeners[type] = (listeners[type] || []).filter(x => x !== fn); },
  };
  vm.runInNewContext(source, {window, console});
  const bridge = window.VALDesktop;
  assert.equal(bridge.isDesktop, true);
  await bridge.invoke('window_appearance', {dark: true});
  assert.deepEqual(calls.at(-1), ['window_appearance', {dark: true}]);
  const win = bridge.getCurrentWindow();
  assert.equal(win.label, 'main');
  await win.minimize(); await win.toggleMaximize(); await win.close(); await win.isMaximized();
  assert.deepEqual(calls.slice(-4).map(x => x[0]),
    ['plugin:window|minimize', 'plugin:window|toggle_maximize', 'plugin:window|close', 'plugin:window|is_maximized']);
  assert(calls.slice(-4).every(x => x[1].label === 'main'));
  let resized = null;
  const stop = win.onResized(event => { resized = event; });
  listeners.resize.forEach(fn => fn());
  assert.equal(resized.payload.width, 800);
  stop();
  assert.equal((listeners.resize || []).length, 0);

  const browserWindow = {};
  vm.runInNewContext(source, {window: browserWindow, console});
  assert.equal(browserWindow.VALDesktop.isDesktop, false);
  assert.equal(browserWindow.VALDesktop.invoke, null);
  assert.equal(browserWindow.VALDesktop.getCurrentWindow, null);
  const built = fs.readFileSync(path.join(root, 'agent/ui/dist/v-agent.html'), 'utf8');
  assert(built.includes('window.VALDesktop = invoke'), 'the built page includes the desktop bridge');
  assert(!built.includes('window.__TAURI__?.'), 'the built page no longer probes the global Tauri API');
  console.log('VALDesktop bridge commands and browser fallback passed.');
})().catch(error => { console.error(error); process.exitCode = 1; });
