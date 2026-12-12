const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const path = require('path');

const root = path.resolve(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'agent/ui/dist/v-agent.html'), 'utf8');
const panelsCss = fs.readFileSync(path.join(root, 'agent/ui/dist/assets/ui-panels.css'), 'utf8');

// 1. All notifications, floating windows/dialogs and dropdown menus have shadows disabled,
// and #chat no longer uses a per-frame mask-image on the scroll container.
{
  const mustHaveNoShadow = [
    '#notificationDock',
    '#updateStack .update-card',
    '#appUpdateNotice',
    '.update-card',
    '#toast',
    '.fw',
    '#drawer',
    '#composerControls',
    'dialog',
    '.val-sheet',
    '.val-confirm',
    '.tool-approval',
    '.agent-small-menu',
    '#composerAddMenu',
    '#helpCard',
    '#agentModeTooltip',
    '.metrics-detail',
    '::picker(select)',
    '.compose-surface',
    '#projectBtn',
    '#agentModeSegments',
    '.seg-pill',
    '#composerBox .composer-control',
    '#composerBox #send',
  ];
  for (const selector of mustHaveNoShadow) {
    assert.ok(panelsCss.includes(selector), `expected flat no-shadow rule referencing ${selector}`);
  }
  assert.match(panelsCss, /box-shadow:\s*none\s*!important/, 'universal box-shadow:none!important override present');
  assert.doesNotMatch(
    panelsCss,
    /#chatwrap\[data-empty=false\]\s*#chat\s*\{[^}]*mask-image/,
    '#chat scroll container must not carry a per-frame mask-image'
  );
  assert.match(
    panelsCss,
    /#chatwrap\[data-empty=false\]::after\s*\{/,
    'bottom fade moved to GPU overlay pseudo-element on #chatwrap'
  );
  assert.match(
    panelsCss,
    /#chatwrap\[data-generating="true"\]\s*\.topbar\s*\{[^}]*backdrop-filter:\s*none\s*!important/,
    'topbar disables backdrop-filter while model is generating'
  );
}

// 2. Combined models UI never scans folders on load or after picking a file, exposes the Models folder shortcut,
//    on-demand button has persistent border + filled active state, and global [title] tooltips use the themed popover.
{
  const combinedJs = fs.readFileSync(path.join(root, 'agent/ui/app/models/combined.js'), 'utf8');
  assert.doesNotMatch(combinedJs, /\?folder=/, 'combined.js must never trigger ?folder= directory scans');
  assert.match(combinedJs, /action:\s*'remember'/, 'combinedPick records only the explicitly chosen file');
  assert.ok(html.includes('id="combineOpenModelsFolder"'), 'combined dialog includes Models folder button');
  assert.match(combinedJs, /open_engine_folder['"],\s*\{folder:\s*'models'\}/, 'combined Models folder button uses Tauri open_engine_folder');
  assert.match(combinedJs, /\/api\/harness\/hub\/open-folder/, 'combined Models folder button supports browser fallback');

  assert.match(panelsCss, /\.fw-head #deferToolsBtn\{[^}]*border:1\.5px solid/, '#deferToolsBtn always displays a crisp border');
  assert.match(panelsCss, /\.fw-head #deferToolsBtn\[aria-pressed=true\]\{[^}]*background:var\(--accent\)/, '#deferToolsBtn fills with accent color when enabled');
  const modesJs = fs.readFileSync(path.join(root, 'agent/ui/app/agent/agent-modes.js'), 'utf8');
  assert.match(modesJs, /target\.closest\('\[title\][^']*'\)/, 'global themed tooltip intercepts native [title] attributes');
  assert.match(panelsCss, /:root\[data-ui-style=cli\][^}]*#agentModeTooltip/, 'Terminal style covers themed tooltips');
}

// 3. Fenced code block streaming caches prefix parts cleanly without repainting prior prose.
{
  class Element {
    constructor() {
      this.childNodes = [];
      this.classList = { add() {}, toggle() { return false; }, contains() { return false; } };
      this.className = '';
      this.writes = 0;
      this._html = '';
      this._text = '';
      this.dataset = {};
      this.firstChild = null;
      this.lastChild = null;
    }
    set innerHTML(value) { this._html = value; this.writes++; }
    get innerHTML() { return this._html; }
    set textContent(value) { this._text = String(value); }
    get textContent() { return this._text; }
    querySelector() { return new Element(); }
    append(...nodes) { for (const n of nodes) this.insertBefore(n, null); }
    insertBefore(node, before) {
      if (node.parent) node.remove();
      const at = before ? this.childNodes.indexOf(before) : this.childNodes.length;
      this.childNodes.splice(at, 0, node);
      node.parent = this;
      this.firstChild = this.childNodes[0] || null;
      this.lastChild = this.childNodes.at(-1) || null;
    }
    remove() {
      if (this.parent) {
        this.parent.childNodes.splice(this.parent.childNodes.indexOf(this), 1);
        this.parent.firstChild = this.parent.childNodes[0] || null;
        this.parent.lastChild = this.parent.childNodes.at(-1) || null;
        this.parent = null;
      }
    }
    setAttribute() {}
  }
  const scope = { document: { createElement: () => new Element() }, Node: { TEXT_NODE: 3 }, refreshOpenViewer() {}, uiText: x => x, console };
  vm.createContext(scope);
  vm.runInContext(html.slice(html.indexOf('function escHTML('), html.indexOf('let viewerCode=')), scope);

  const root = new Element();
  const intro = 'Intro paragraph before code.\n\n';
  scope.renderRich(root, intro + '```python\nprint(1)\n', { streaming: true });
  const proseNode = root.childNodes[0];
  const writesAfterFirst = proseNode.childNodes[0].writes;
  scope.renderRich(root, intro + '```python\nprint(1)\nprint(2)\n', { streaming: true });
  assert.strictEqual(root.childNodes[0], proseNode, 'prior prose node is reused across codeblock stream ticks');
  assert.equal(proseNode.childNodes[0].writes, writesAfterFirst, 'prior prose block does not re-render while code streams');
}

// 4. scrollDown early-outs with zero scrollHeight reads when user scrolled up (!followStream).
{
  const chatJs = fs.readFileSync(path.join(root, 'agent/ui/app/chat/chat.js'), 'utf8');
  const slice = chatJs.slice(chatJs.indexOf('const chatView'), chatJs.indexOf('function renderWelcome'));
  let heightReads = 0;
  let followDatasetWrites = 0;
  const chatEl = {
    scrollTop: 10,
    clientHeight: 500,
    get scrollHeight() { heightReads++; return 2000; },
    dataset: new Proxy({}, {
      set(target, prop, val) {
        if (prop === 'follow') followDatasetWrites++;
        target[prop] = val;
        return true;
      }
    }),
    addEventListener() {},
  };
  const followBtn = { classList: { toggle() {} }, style: {} };
  const ctx = {
    $: sel => (sel === '#chat' ? chatEl : followBtn),
    messages: [{ role: 'assistant', content: 'hi' }],
    busy: true,
    window: { getSelection: () => null, addEventListener() {}, ResizeObserver: undefined },
    document: { addEventListener() {} },
    addEventListener() {},
    requestAnimationFrame() { return 1; },
    syncTurnNav() {},
    performance: { now: () => 1000 },
  };
  vm.createContext(ctx);
  vm.runInContext(slice + '\nthis.setFollow = setFollow; this.scrollDown = scrollDown;', ctx);
  ctx.setFollow(false);
  heightReads = 0;
  followDatasetWrites = 0;
  ctx.scrollDown(false);
  assert.equal(heightReads, 0, 'scrollDown skips reading scrollHeight when user scrolled up');
  assert.equal(followDatasetWrites, 0, 'scrollDown does not redundantly mutate dataset.follow when already false');
}

// 5. Combined model card stays compact vertically with single-line part names and all controls visible.
{
  assert(panelsCss.includes('.combined-part-file{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;'), 'combined part filenames truncate on one line cleanly');
  assert(panelsCss.includes('#composerControls #modelCard .combined-card .combined-edit{min-height:0;height:auto;padding:2px 8px;font-size:10.5px;'), 'combined-edit button uses compact height');
}

console.log('No-shadow CSS, mask-free chat scroll fade, combined no-scan UI and zero-reflow scrollDown passed.');
