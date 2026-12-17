// PolyStrata DMTP draft: the draft panel must distinguish it from DFlash2 and keep the locale entry complete.
const fs = require('node:fs'), path = require('node:path'), assert = require('node:assert/strict');
const root = path.join(__dirname, '..');
const controls = fs.readFileSync(path.join(root, 'agent/ui/app/models/model-controls.js'), 'utf8');
const locales = JSON.parse(fs.readFileSync(path.join(root, 'agent/ui/locales.json'), 'utf8'));
const labels = locales['Borrador DMTP externo'];
assert.equal(Object.keys(labels).length, 13);
assert(Object.values(labels).every(value => typeof value === 'string' && value.trim()));
assert(controls.includes("const dmtp=(info.files||[]).some(file=>file.path===info.source&&/\\(DMTP\\)$/.test(file.name));"));
assert(controls.includes("dmtp?'Borrador DMTP externo'"));
console.log('DMTP draft UI labels and localisation passed.');
