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

// 2. Combined models UI never scans folders on load or after picking a file; every pick opens the file selector,
//    the generic one asks which part to use, and its buttons are real outlined controls.
{
  const combinedJs = fs.readFileSync(path.join(root, 'agent/ui/app/models/combined.js'), 'utf8');
  assert.doesNotMatch(combinedJs, /\?folder=/, 'combined.js must never trigger ?folder= directory scans');
  assert.match(combinedJs, /action:\s*'remember'/, 'combinedPick records only the explicitly chosen file');
  assert.ok(!html.includes('id="combineOpenModelsFolder"'), 'the old folder-opening button is gone');
  for (const id of ['combinePickFile', 'combineMainPick', 'combineSecondPick']) assert.ok(html.includes(`id="${id}"`), `combined dialog includes ${id}`);
  assert.ok(!html.includes('<option>Elegir otro archivo…</option>'), 'pick buttons are not <option> items in the select');
  assert.match(combinedJs, /\/api\/models\/pick/, 'the Models button uses the native file picker');
  assert.doesNotMatch(combinedJs, /open_engine_folder|harness\/hub\/open-folder/, 'the Models button no longer only opens a folder');
  assert.match(combinedJs, /function combinedAskPart\(path\)/, 'a file picked from Models asks if it is part 1 or 2');
  assert.match(combinedJs, /chosen==='first'\?picked\.path:beforeMain/, 'the chosen file can become part 1');
  assert.match(combinedJs, /chosen==='second'\?picked\.path:beforeSecond/, 'the chosen file can become part 2');
  assert.match(panelsCss, /\.combine-pick-btn\{[^}]*border-color:color-mix/, 'choose-another-file is a visibly outlined button');
  assert.match(panelsCss, /\.combine-pick-btn:focus-visible\{[^}]*outline:2px solid/, 'the choose-another-file button has a visible focus ring');
  assert.match(panelsCss, /#composerControls #draftSettings #draftBrowse\{[^}]*border:1px solid color-mix\(in srgb,var\(--accent\) 42%,var\(--border\)\)/, 'the draft chooser has a persistent button outline');
  assert.match(panelsCss, /#composerControls #draftSettings #draftBrowse:focus-visible\{[^}]*outline:2px solid/, 'the draft chooser has a visible keyboard focus ring');
  const stemStart = combinedJs.indexOf('function combinedPartStem(item)');
  const stemEnd = combinedJs.indexOf('function combinedSuggestName()', stemStart);
  assert.ok(stemStart >= 0 && stemEnd > stemStart, 'combinedPartStem exists before combinedSuggestName');
  const stemContext = {};
  vm.createContext(stemContext);
  vm.runInContext(combinedJs.slice(stemStart, stemEnd) + '\nthis.stem=combinedPartStem;', stemContext);
  assert.equal(stemContext.stem({name: 'Hf_Model', file: 'Swift-Qwen4-35B-A3B-VAL-APEX-MiniPlus-V3-Abliterated-00001-of-00002.gguf'}), 'Swift-Qwen4-35B-A3B-VAL-APEX-MiniPlus-V3-Abliterated', 'Hf_Model metadata falls back to the real file name');
  assert.equal(stemContext.stem({name: 'Qwen4 35B A3B', file: 'q.gguf'}), 'Qwen4 35B A3B', 'a real short metadata name is still used');
  const picker = fs.readFileSync(path.join(root, 'agent/pick_model_file.py'), 'utf8');
  assert.match(picker, /def initial_folder\(kind/, 'the native picker remembers a folder per kind');
  assert.match(picker, /Downloads/, 'the first open starts in Downloads');
  assert.match(picker, /remember_selection\(kind, path\)/, 'a successful pick remembers its folder');

  assert.match(panelsCss, /\.pill-switch\{[^}]*border:1\.5px solid/, '#deferToolsBtn and the other pill switches always display a crisp border');
  assert.match(panelsCss, /\.pill-switch\[aria-checked=true\]\{[^}]*background:var\(--accent\)/, '#deferToolsBtn and the other pill switches fill with accent color when enabled');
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
    document: { addEventListener() {}, body: { classList: { contains: () => false } } },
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
