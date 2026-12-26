const fs = require('node:fs');
const assert = require('node:assert/strict');
const path = require('node:path');

const root = path.join(__dirname, '..');
const chat = fs.readFileSync(path.join(root, 'agent/ui/app/chat/chat.js'), 'utf8');
const locales = JSON.parse(fs.readFileSync(path.join(root, 'agent/ui/locales.json'), 'utf8'));
const start = chat.indexOf('function toolTitle(call) {');
assert.ok(start >= 0, 'toolTitle exists');
const block = chat.slice(start, chat.indexOf('\n}', start));
const languages = ['en', 'pt', 'fr', 'de', 'ja', 'zh', 'ko', 'hi', 'id', 'vi', 'th', 'tr', 'ar'];

// Every Computer Use tool the model can call has a friendly title: before this, screen_capture,
// ocr_image and release appeared in the chat as their raw internal names.
for (const name of ['screen_capture', 'ocr_image', 'release', 'mouse_click', 'mouse_move', 'mouse_scroll',
  'keyboard_type', 'keyboard_key', 'window_list', 'window_focus']) {
  assert.match(block, new RegExp('[,{ ]' + name + ":\\s*'"), name + ' needs a friendly title in toolTitle');
}
for (const phrase of ['Captura de pantalla', 'Leer texto de imagen', 'Finalizar Computer Use']) {
  const entry = locales[phrase];
  assert.ok(entry, 'missing locale entry: ' + phrase);
  for (const language of languages) {
    assert.ok(typeof entry[language] === 'string' && entry[language].trim(), `${phrase} has no ${language} translation`);
  }
  assert.notEqual(entry.en, phrase, phrase + ' needs a real English translation');
}
// The single Computer Use notification has its own translated label.
const notification = locales['Computer Use'];
assert.ok(notification, 'missing locale entry: Computer Use');
for (const language of languages) {
  assert.ok(typeof notification[language] === 'string' && notification[language].trim(), `Computer Use has no ${language} translation`);
}
assert.equal(notification.en, 'Computer Use');
assert.notEqual(notification.de, 'Computer Use', 'the notification label is translated in the interface languages');
console.log('Computer use tool labels OK');
