// Browser downloads: automatic permission, per-tab folder (conversation Sandbox by default), and
// a report back to the UI/agent with the saved path.
const fs=require('fs'),assert=require('assert'),path=require('path');
const root=path.join(__dirname,'..'),read=rel=>fs.readFileSync(path.join(root,rel),'utf8');

const rust=read('desktop/src-tauri/src/main.rs');
const tools=read('agent/ui/app/agent/tools.js');
const pc=read('agent/pc_mcp.py');
const prompt=read('agent/mcp_prompt.py');

assert(rust.includes('.on_permission_request(|_,kind|match kind{'),'the visible browser handles permission requests itself');
assert(rust.includes('PermissionKind::AutomaticDownloads=>PermissionResponse::Allow'),'repeated downloads are allowed without the multi-download prompt');
assert(rust.includes('.on_download(|webview,event|{'),'downloads are captured to set their destinations');
assert(rust.includes('fn browser_download_dir(label:&str,dir:Option<String>)'),'a per-tab download folder can be set');
assert(rust.includes('fn allocate_download_path('),'two downloads with the same name do not overwrite each other');
assert(rust.includes('browser_download_records(label)'),'the UI receives the downloads of each tab');
assert(rust.includes('browser_tab_download_dir'),'the Tauri command is registered');
assert(read('desktop/src-tauri/capabilities/main.json').includes('allow-browser-tab-download-dir'),'the command is allowed in the main capability');
assert(read('desktop/src-tauri/build.rs').includes('browser_tab_download_dir'),'the command is in the manifest');

assert(tools.includes('function conversationDownloadDir(){'),'the chat Sandbox is the default download folder');
assert(tools.includes("tauri('browser_tab_download_dir',{label:tab.label,dir:dir||null})"),'each tab gets the folder through Tauri');
assert(tools.includes("if(args.download_dir)tab.pendingDownloadDir=String(args.download_dir)"),'a model-chosen folder reaches the tab');
assert(tools.includes("if(args.download_dir)applyTabDownloadDir(tab,args.download_dir)"),'a chosen folder applies to the active tab');
assert(tools.includes('syncDownloadDir:()=>{for(const tab of tabs)if(!tab.explicitDownloadDir)applyTabDownloadDir(tab);}'),'chat switches move tabs without an explicit folder');
assert(read('agent/ui/app/chat/conversations.js').includes("window.VALBrowser?.syncDownloadDir?.()"),'opening another chat updates the download folder');
assert(tools.includes("state.downloads")||tools.includes('state.downloads'),'the UI reads the downloads of each tab');
assert(tools.includes("row.className='browser-download-item'"),'the download list shows the real downloads');

assert(pc.includes('"save_dir": {"type": "string"'),'the browser tool offers an optional save_dir');
assert(pc.includes('payload[\'download_dir\'] = download_dir'),'the core forwards the validated folder');
assert(pc.includes('downloads = result.get(\'downloads\')'),'the formatting reports downloads to the model');
assert(pc.includes('save_dir')&&prompt.includes("'save_dir':"),'the parameter is described to the model');
assert(!pc.split('"save_dir"')[0].endsWith('"download_dir"'),'the host-only download_dir is not the model-facing name');

console.log('Browser download guards OK: automatic, per-chat Sandbox by default, model can choose.');
