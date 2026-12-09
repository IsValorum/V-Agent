/* A module included before initializeAgent() cannot see the helpers declared inside it; it has to be handed them. */
const fs = require('node:fs');
const assert = require('node:assert/strict');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..');
const page = fs.readFileSync(path.join(ROOT, 'agent/ui/v-agent.html'), 'utf8');
const boot = page.indexOf('(async function initializeAgent()');
assert(boot > 0, 'the interface still starts inside initializeAgent');
const outer = [...page.slice(0, boot).matchAll(/@include (app\/[^*]+?\.js)\*\//g)].map(match => match[1]);
assert(outer.length, 'some module is expected outside the boot function');

for (const name of outer) {
  const src = fs.readFileSync(path.join(ROOT, 'agent/ui', name), 'utf8');
  const known = new Set([...src.matchAll(/(?:function|const|let|var)\s+([A-Za-z_$][\w$]*)/g)].map(match => match[1]));
  for (const match of src.matchAll(/\(([^()]*)\)/g)) {
    if (!match[1].includes('{')) continue;
    for (const part of match[1].replace(/[{}]/g, ',').split(',')) {
      const word = part.trim();
      if (/^[A-Za-z_$][\w$]*$/.test(word)) known.add(word);
    }
  }
  for (const match of src.matchAll(/\b(ui[A-Z]\w*)\s*\(/g)) {
    const line = src.slice(0, match.index).split('\n').length;
    assert(known.has(match[1]), `${name}:${line} calls ${match[1]}(), which lives inside initializeAgent and is never passed in`);
  }
}

console.log('ok  modules outside the boot function receive every helper they call');
