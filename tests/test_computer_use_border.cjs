const fs = require('node:fs');
const assert = require('node:assert/strict');
const path = require('node:path');

const root = path.join(__dirname, '..');
const read = rel => fs.readFileSync(path.join(root, rel), 'utf8');
const html = read('agent/ui/v-agent.html');
const composer = read('agent/ui/app/chat/composer.js');
const unifiedCss = read('agent/ui/styles/panels/10-unified-redesign.css');
const overlay = read('agent/computer_overlay.py');
const prompt = read('agent/mcp_prompt.py');
const computer = read('agent/computer_mcp.py');

// The indicator is a native desktop overlay now; the web page must not duplicate it.
for (const [name, text] of [['html', html], ['composer', composer], ['css', unifiedCss]]) {
  assert.doesNotMatch(text, /computerUseBorder|computerUseControls|computerUseCancel|computerUseSession|computer_overlay/,
    name + ' must not keep the old in-app overlay/cancel widget');
}
assert.doesNotMatch(composer, /X-V-Agent-UI/, 'no overlay hide handshake header remains in the page');

// Desktop-wide overlay: topmost frame on every monitor, click-through windows, capture exclusion,
// physical-only mouse hook for the user, and the cancel callback wired into the core.
assert.match(overlay, /SetWindowDisplayAffinity\(hwnd, WDA_EXCLUDEFROMCAPTURE\)/, 'overlay is excluded from screen capture');
assert.match(overlay, /WDA_EXCLUDEFROMCAPTURE = 0x11/, 'exclusion uses WDA_EXCLUDEFROMCAPTURE');
assert.match(overlay, /WS_EX_TRANSPARENT/, 'overlay windows let clicks pass through');
assert.match(overlay, /WS_EX_NOACTIVATE/, 'overlay never steals focus from the app being controlled');
assert.match(overlay, /WH_MOUSE_LL = 14/, 'a low-level mouse hook distinguishes physical clicks');
assert.match(overlay, /LLMHF_INJECTED/, 'injected Computer Use clicks are recognised');
assert.match(overlay, /def _is_injected\(flags\)/, 'injected click filtering is isolated and testable');
assert.match(overlay, /_hit_button\(self\.button_rects, x, y\)/, 'only a click on a cancel button cancels');
assert.match(overlay, /threading\.Thread\(target=self\._fire_cancel/, 'physical button click invokes the cancel callback');
assert.match(overlay, /_border_strips\(\[m\['rect'\] for m in monitors\]/, 'the blue frame is drawn around every monitor');
assert.match(overlay, /_button_rects\(monitors, width=button_width\)/, 'a cancel button is placed on every monitor, sized for its label');
assert.match(overlay, /Cancelar Computer use/, 'locale key is used for the button text');
assert.match(overlay, /AppPreferences\(\)\.get\(\)\.get\('language'\)/, 'the button follows the interface language');

// The model never sees the overlay or the button.
for (const modelFacing of [prompt, computer]) {
  assert.doesNotMatch(modelFacing, /WDA_EXCLUDEFROMCAPTURE|SetWindowDisplayAffinity|WH_MOUSE_LL|computerUseCancel|computer_overlay|Cancelar Computer use/,
    'model-facing prompts/MCP server never mention the user-only overlay or cancel control');
}
console.log('Computer use border overlay OK');
