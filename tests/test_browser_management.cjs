// Real-browser controls: local files, per-engine incognito tabs, and clearing history.
const fs=require('node:fs'),assert=require('node:assert/strict'),path=require('node:path');
const root=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(root,rel),'utf8');
const tools=read('agent/ui/app/agent/tools.js');
const html=read('agent/ui/v-agent.html');
const rust=read('desktop/src-tauri/src/main.rs');
const adblock=read('desktop/src-tauri/src/browser_adblock.rs');
const capability=read('desktop/src-tauri/capabilities/main.json');
const composer=read('agent/ui/app/chat/composer.js');

assert.match(tools,/INCOGNITO_KEY='valBrowserIncognitoEnginesV1'/,'incognito state is stored per engine');
assert.match(tools,/incognitoEngines\[browserEngine\(\)\]===true/,'the active AI engine selects its incognito setting');
assert.match(tools,/incognito:incognitoActive\(\)/,'new tabs inherit that engine incognito setting');
assert.match(tools,/browser_tab_open',\{label:tab\.label,url,\.\.\.bounds,visible:show,incognito:!!tab\.incognito\}/,
  'new WebView2 tabs receive the incognito flag');
assert.match(tools,/if\(tab&&\(tab\.incognito\|\|tab\.skipHistory\)\)return;/,'incognito tabs never enter the history list');
assert.match(tools,/if\(tab\.incognito\)\{item\.dataset\.incognito='true'/,'incognito tabs are marked in the tab strip');
assert.match(tools,/window\.syncBrowserIncognito=syncIncognitoToggle/,'engine changes refresh the incognito switch');
assert.match(composer,/window\.syncBrowserIncognito\?\.\(\)/,'composer controls resynchronise the switch');

assert.match(tools,/await tauri\('browser_clear_history',\{\}\)/,'history clearing asks WebView2 too');
assert.match(tools,/if\(!await valConfirm\(\{title:'¿Borrar el historial del navegador\?'/,'clearing asks for confirmation');
assert.match(tools,/history=\[\];write\(HISTORY_KEY,history\)/,'the visible history list is cleared');
assert.match(tools,/tab\.skipHistory=true/,'the current normal page is not re-recorded immediately');
assert.match(tools,/body:JSON\.stringify\(\{kind:'browser'\}\)/,'the local-file picker uses its own file kind');
assert.match(tools,/const tab=newTab\('',false\);await navigateTab\(tab,result\.path\)/,'a picked file opens in a new tab');
assert.match(read('agent/model_import.py'),/pick_local_file\(kind='model'\)/,'the picker API still exists');
assert.ok(read('agent/model_import.py').includes("'models','browser'"),'the browser file kind is whitelisted');
assert.match(read('agent/pick_model_file.py'),/if kind == 'browser':[\s\S]*?return 'Abrir archivo local'/,'the picker has a browser title');

assert.match(html,/id="browserLocalFile"/,'the start page offers local files');
assert.match(html,/id="browserIncognito"/,'the start page offers per-engine incognito');
assert.match(html,/id="browserClearHistory"/,'the history list offers clearing');
assert.match(html,/id="browserIncognito"[^>]*>/,'the incognito switch exists');
assert.match(read('agent/ui/styles/panels/02-windows-browser-and-notices.css'),/\.browser-tab\[data-incognito="true"\]/,'incognito tabs have a visual marker');

assert.match(rust,/if url\.scheme\(\)=="file"/,'file URLs are accepted by the browser URL validator');
assert.match(rust,/matches!\(url\.scheme\(\),"http"\|"https"\|"about"\|"file"\)/,'file navigation is allowed');
assert.match(rust,/\.incognito\(incognito\.unwrap_or\(false\)\)/,'WebView2 is created in InPrivate when requested');
assert.match(rust,/async fn browser_clear_history/,'the clear-history Tauri command exists');
assert.match(rust,/generate_handler!\[[^\]]*browser_clear_history/s,'the clear-history command is registered');
assert.match(capability,/"allow-browser-clear-history"/,'the main webview is allowed to call clear-history');
assert.match(adblock,/COREWEBVIEW2_BROWSING_DATA_KINDS_BROWSING_HISTORY/,'WebView2 clears the history category only');

console.log('Browser management: local files, engine incognito and history clearing.');
