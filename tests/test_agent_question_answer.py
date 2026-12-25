"""The agent's question dialog: real behavior in Node plus argument cleaning.

Executes the shipped showAgentQuestion from agent-controls.js in Node against a small DOM shim and
drives its buttons, options, free text and cancel path, checking what is posted to the core.
"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent'), str(ROOT)]

CONTROLS = (ROOT / 'agent' / 'ui' / 'app' / 'agent' / 'agent-controls.js').read_text(encoding='utf-8')
STYLES = (ROOT / 'agent' / 'ui' / 'styles' / 'panels' / '13-engines-layout-and-states.css').read_text(encoding='utf-8')
BLOCK = CONTROLS[CONTROLS.index('function showAgentQuestion(event){'):CONTROLS.index('window.dismissAgentDialogs=')]

DOM_SHIM = r"""
const assert = require('node:assert/strict');

class NodeEl {
  constructor(tag) {
    this.tagName = (tag || 'div').toUpperCase();
    this.children = [];
    this.parentElement = null;
    this.attrs = {};
    this.dataset = {};
    this.className = '';
    this._text = '';
    this.hidden = false;
    this.disabled = false;
    this.value = '';
    this._events = {};
    this._removed = false;
    const self = this;
    this.classList = {
      add(...cs) { const set = new Set(self.className.split(/\s+/).filter(Boolean)); cs.forEach(c => set.add(c)); self.className = [...set].join(' '); },
      remove(...cs) { self.className = self.className.split(/\s+/).filter(c => c && !cs.includes(c)).join(' '); },
      toggle(c, force) { const has = self.className.split(/\s+/).includes(c); const next = force === undefined ? !has : !!force; if (next) this.add(c); else this.remove(c); return next; }
    };
  }
  set textContent(v) { this._text = String(v); this.children = [];  }
  get textContent() { return this.children.length ? this.children.map(c => c.textContent).join('') : this._text; }
  set innerHTML(v) { this._html = v; }
  append(...nodes) { for (const n of nodes) { if (!n) continue; if (n.parentElement) n.parentElement.removeChild(n); n.parentElement = this; n._removed = false; this.children.push(n); } }
  appendChild(n) { this.append(n); return n; }
  removeChild(n) { const i = this.children.indexOf(n); if (i >= 0) this.children.splice(i, 1); n.parentElement = null; }
  remove() { if (this.parentElement) this.parentElement.removeChild(this); this._removed = true; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(type, fn) { this._events[type] = fn; }
  focus() { global.focusedNode = this; }
  showModal() { this.open = true; }
  close() { this.open = false; }
  matches(sel) {
    // Supports tag, .cls, [attr=val] and combinations such as .a[aria-checked=true].
    const parts = sel.split(/(?=[.[])/);
    for (const part of parts) {
      if (!part) continue;
      if (part.startsWith('.')) { if (!this.className.split(/\s+/).includes(part.slice(1))) return false; }
      else if (part.startsWith('[')) {
        const m = part.slice(1, -1).split('=');
        const want = (m[1] || '').replace(/"/g, '');
        if (this.getAttribute(m[0]) !== want) return false;
      } else if (this.tagName !== part.toUpperCase()) return false;
    }
    return true;
  }
  querySelectorAll(sel) {
    const out = [];
    const walk = node => { for (const c of node.children) { if (c.matches(sel)) out.push(c); walk(c); } };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

const bodyEl = new NodeEl('body');
global.document = {
  body: bodyEl,
  createElement: tag => new NodeEl(tag),
};
global.window = {VALI18n: {observe() {}}};
global.uiText = s => s;
let activeGeneration = {controller: {signal: {aborted: false, addEventListener() {}}}};

function findButton(root, label) {
  return root.querySelectorAll('button').find(b => b.textContent === label) || null;
}
async function settle() { await new Promise(r => setTimeout(r, 5)); }

async function main() {
  const report = {};
  // 1. Two-question flow: single choice + recommended badge, then multi choice plus free text.
  {
    const calls = [];
    global.requestJSON = async (url, opts) => { calls.push({url, body: JSON.parse(opts.body)}); return {ok: true}; };
    const dialog = showAgentQuestion({id: 'a'.repeat(32), questions: [
      {question: 'Choose color', options: [{label: 'Green', detail: 'Calm', recommended: true}, {label: 'Blue'}]},
      {question: 'Pick toppings', options: ['Cheese', 'Olives'], multi: true}
    ]});
    assert.equal(dialog.open, true);
    assert.equal(dialog.querySelector('.agent-question-text').textContent, 'Choose color');
    assert.equal(dialog.querySelector('.agent-question-recommended').textContent, 'Recomendada');
    assert.ok(dialog.querySelector('.agent-question-option-detail'));
    const opts1 = dialog.querySelectorAll('.agent-question-option');
    assert.equal(opts1.length, 2);
    opts1[0].onclick();
    assert.equal(opts1[0].getAttribute('aria-checked'), 'true');
    assert.ok(opts1[0].className.split(/\s+/).includes('is-chosen'));
    // Clicking an option must not jump away to the next screen before the user is ready.
    assert.equal(dialog.querySelector('.agent-question-text').textContent, 'Choose color');
    const nextBtn = findButton(dialog, 'Siguiente');
    assert.ok(nextBtn, 'primary button says Siguiente on first of two');
    nextBtn.onclick();
    assert.equal(dialog.querySelector('.agent-question-text').textContent, 'Pick toppings');
    assert.equal(dialog.querySelector('.agent-question-counter').textContent, '2 / 2');
    const opts2 = dialog.querySelectorAll('.agent-question-option');
    opts2[0].onclick(); opts2[1].onclick();
    assert.equal(opts2[0].getAttribute('aria-checked'), 'true');
    assert.equal(opts2[1].getAttribute('aria-checked'), 'true');
    const free = dialog.querySelector('.agent-question-answer');
    free.value = 'Extra onions';
    free._events.input();
    findButton(dialog, 'Enviar respuesta').onclick();
    await settle();
    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, '/api/harness/question');
    assert.equal(calls[0].body.answer, '1. Green\n2. Cheese · Olives · Extra onions');
    assert.equal(calls[0].body.skip, false);
    assert.equal(dialog._removed, true);
    report.twoStep = true;
  }

  // 2. Missing answer never posts an empty answer and jumps to the first missing question.
  {
    const calls = [];
    global.requestJSON = async (url, opts) => { calls.push({url, body: JSON.parse(opts.body)}); return {ok: true}; };
    const dialog = showAgentQuestion({id: 'b'.repeat(32), questions: [
      {question: 'Need choice', options: ['A', 'B']},
      {question: 'Open question', options: []}
    ]});
    dialog.querySelector('.agent-question-next').onclick();
    assert.equal(dialog.querySelector('.agent-question-text').textContent, 'Open question');
    findButton(dialog, 'Enviar respuesta').onclick();
    await settle();
    assert.equal(calls.length, 0, 'no POST while a question is unanswered');
    assert.equal(dialog._removed, false);
    assert.equal(dialog.querySelector('.agent-question-counter').textContent, '1 / 2');
    assert.ok(dialog.querySelector('.agent-question-status').textContent.length > 0);
    report.validationBlockedEmpty = true;
  }

  // 3. A 400 from the core must NOT close the dialog (otherwise the agent waits 15 minutes).
  {
    const bodies = [];
    let failNext = true;
    global.requestJSON = async (url, opts) => {
      const body = JSON.parse(opts.body);
      bodies.push(body);
      if (failNext) { failNext = false; const err = new Error('Write an answer or let the agent decide.'); err.status = 400; throw err; }
      return {ok: true};
    };
    const dialog = showAgentQuestion({id: 'c'.repeat(32), question: 'Type something'});
    const field = dialog.querySelector('.agent-question-answer');
    field.value = 'my answer'; field._events.input();
    findButton(dialog, 'Enviar respuesta').onclick();
    await settle();
    assert.equal(dialog._removed, false, 'dialog stays open on 400 error');
    const sendBtn = findButton(dialog, 'Enviar respuesta');
    assert.equal(sendBtn.disabled, false, 'send button re-enabled after error');
    assert.ok(dialog.querySelector('.agent-question-status').textContent.includes('Write an answer'));
    sendBtn.onclick();
    await settle();
    assert.equal(bodies.length, 2);
    assert.equal(bodies[1].answer, 'my answer');
    assert.equal(dialog._removed, true);
    report.keptOpenOn400 = true;
  }

  // 4. Escape (cancel event) lets the agent decide and posts skip=true so the turn never hangs.
  {
    const bodies = [];
    global.requestJSON = async (url, opts) => { bodies.push(JSON.parse(opts.body)); return {ok: true}; };
    const dialog = showAgentQuestion({id: 'd'.repeat(32), question: 'Cancel via Esc'});
    dialog._events.cancel({preventDefault() {}});
    await settle();
    assert.equal(bodies.length, 1);
    assert.equal(bodies[0].skip, true);
    assert.equal(bodies[0].answer, null);
    assert.equal(dialog._removed, true);
    report.escSkipsCleanly = true;
  }
  console.log(JSON.stringify(report));
}
"""


def run_node(program):
    result = subprocess.run(['node', '-e', program], capture_output=True, text=True, encoding='utf-8')
    if result.returncode != 0:
        raise AssertionError(result.stderr[:1500])
    return json.loads(result.stdout)


class AgentQuestionAnswerTests(unittest.TestCase):
    def test_dialog_behaves_correctly_in_node(self):
        report = run_node(DOM_SHIM + '\n' + BLOCK + '\nmain().catch(err => { console.error(err.stack || String(err)); process.exit(1); });')
        self.assertEqual(report, {
            'twoStep': True, 'validationBlockedEmpty': True,
            'keptOpenOn400': True, 'escSkipsCleanly': True})

    def test_options_are_limited_to_four_and_deduplicated(self):
        from ask_user import clean_args
        question, options = clean_args({'question': 'Which one?', 'options': ['a', 'A', 'b', 'c', 'd', 'e']})
        self.assertEqual(question, 'Which one?')
        self.assertEqual([item['label'] for item in options], ['a', 'b', 'c', 'd'])

    def test_clean_questions_shapes_and_errors(self):
        from ask_user import clean_questions
        questions = clean_questions({'questions': [
            {'question': 'First?', 'options': [{'label': 'One', 'detail': 'why', 'recommended': True}]},
            {'question': 'Second?', 'options': ['Two'], 'multi': True}]})
        self.assertEqual(len(questions), 2)
        self.assertTrue(questions[0]['options'][0]['recommended'])
        self.assertEqual(questions[1]['options'][0]['label'], 'Two')
        self.assertTrue(questions[1]['multi'])
        plain = clean_questions({'question': 'Only one?', 'options': ['Yes', 'No']})
        self.assertEqual(len(plain), 1)
        with self.assertRaises(ValueError):
            clean_questions({'questions': []})
        with self.assertRaises(ValueError):
            clean_questions({})

    def test_numeric_options_are_kept_as_labels(self):
        from ask_user import clean_questions
        questions = clean_questions({'question': 'Context size?', 'options': [4096, 8192, 16384]})
        self.assertEqual([item['label'] for item in questions[0]['options']], ['4096', '8192', '16384'])

    def test_schema_allows_string_or_object_options_and_omits_empty_required(self):
        from ask_user import TOOL
        params = TOOL['function']['parameters']
        self.assertNotIn('required', params)
        self.assertIn('anyOf', params['properties']['options']['items'])
        self.assertEqual(params['properties']['options']['maxItems'], 4)
        self.assertEqual(params['properties']['questions']['items']['properties']['options']['maxItems'], 4)

    def test_styles_keep_labels_wrapped_without_hover_overflow_or_flex_leak(self):
        self.assertIn('.tool-approval.agent-question>.agent-question-body{display:block;', STYLES)
        self.assertNotIn('data-overflow-tip', STYLES)
        self.assertIn('white-space:normal;overflow-wrap:anywhere;', STYLES)


if __name__ == '__main__':
    unittest.main()
