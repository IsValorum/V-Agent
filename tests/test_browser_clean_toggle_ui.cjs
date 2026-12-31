// Static guards for the "clean browsing" switch beside the browser tool switch.
const fs=require('fs'),path=require('path'),assert=require('assert');
const root=path.resolve(__dirname,'..'),read=file=>fs.readFileSync(path.join(root,file),'utf8');

const events=read('agent/ui/app/core/events.js');
assert(events.includes('function setupBrowserCleanToggle()'),'the browser cleaning switch is created beside the browser switch');
assert(events.includes("button.id='browserCleanToggle'"),'the switch has a stable id');
assert(events.includes("button.className='browser-clean-toggle pill-switch pill-switch--small'"),'the switch uses the compact shared pill-switch style (a switch, not a button)');
assert(events.includes("button.setAttribute('role','switch')"),'the control exposes switch semantics');
assert(events.includes("button.setAttribute('aria-checked'"),'the switch reports its on/off state');
assert(events.includes("uiText('Navegación limpia')"),'the switch has a name that says what it does, not "Limpiar"');
assert(!events.includes("uiText('Limpiar')"),'the old ambiguous "Limpiar" button label is gone');
assert(events.includes('Elimina anuncios, menús, avisos y texto repetido de las páginas antes de que los lea el agente. No cambia lo que ves en el navegador.'),'the switch explains what it removes and what it does not touch');
assert(events.includes('browser_clean:!on'),'the switch saves the cleaning option');
assert(events.includes("data.pc&&data.pc.browser_clean===false"),'the switch reads the saved cleaning option');

const mcp=read('agent/ui/standalone/mcp.js');
assert(mcp.includes("['browser_clean','Navegación limpia','checkbox']"),'Settings also exposes the cleaning option under the same name');

const css=read('agent/ui/styles/panels/16-browser-clean-toggle.css');
assert(css.includes('.browser-clean-toggle.pill-switch--small{')&&css.includes('height:18px'),'the switch is smaller than the browser tool switch (34×20)');
assert(css.includes('.browser-clean-toggle.pill-switch--small[aria-checked=true]::after'),'the small switch moves its thumb when enabled');

const catalog=JSON.parse(read('agent/ui/locales.json'));
const languages=['en','pt','fr','de','ja','zh','ko','hi','id','vi','th','tr','ar'];
for(const phrase of [
  'Navegación limpia',
  'Elimina anuncios, menús, avisos y texto repetido de las páginas antes de que los lea el agente. No cambia lo que ves en el navegador.'
]) for(const lang of languages) assert(catalog[phrase]?.[lang],`missing ${lang} translation for ${phrase}`);

console.log('Clean browsing switch UI guards OK');
