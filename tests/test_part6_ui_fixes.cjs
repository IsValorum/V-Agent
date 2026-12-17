// Regression guards for the Part 6 UI fixes that need a live browser to exercise end to end.
const fs=require('fs'),path=require('path'),assert=require('assert');
const root=path.resolve(__dirname,'..');
const read=file=>fs.readFileSync(path.join(root,file),'utf8');

const startup=read('agent/ui/app/core/startup.js');
assert(startup.includes('if(sequence!==themeSequence)return;'),'a stale theme response must not overwrite a newer save');
assert(startup.includes('if(appliedUiZoom!==scale)return;'),'an older failed native zoom must not reapply a newer zoom');
assert(startup.includes('themeExternalPending=true;return;'),'a storage event during a save is deferred');
assert(startup.includes('reloadThemeAfterExternalChange()'),'a deferred external theme is reconciled');

const coreConn=read('agent/ui/app/core/core-connection.js');
assert(coreConn.includes('loadUiPatch.request'),'only the latest UI patch request may append its script');
assert(coreConn.includes('Array.isArray(stored)?stored:[]'),'dismissed notices cannot be a non-iterable JSON value');

const polish=read('agent/ui/app/core/polish.js');
assert(polish.includes('window.refreshChatFind ='),'chat find exposes its refresh to renderChat');
assert(polish.includes('event.stopPropagation(); closeChatFind();'),'Escape in the find input does not reach the window manager');
assert(polish.includes(':not(#commandPalette):not(#shortcutsDialog)'),'shortcuts keep working for their own dialogs');
assert(polish.includes('editing.id !== \'input\' && editing.id !== \'cmdInput\''),'the composer and palette accept Ctrl+K');
assert(polish.includes("document.querySelector('dialog[open]')) return;"),'global shortcuts ignore native dialogs');

const chat=read('agent/ui/app/chat/chat.js');
assert.equal(chat.split('window.refreshChatFind?.();').length-1,2,'renderChat refreshes find matches on both exits');

const events=read('agent/ui/app/core/events.js');
assert(events.includes("dialog[open], :popover-open"),'Alt+arrows ignore popovers');
assert(events.includes('input,textarea,select,[contenteditable]'),'Alt+arrows ignore editable controls');

const tour=read('agent/ui/app/core/tour.js');
assert(tour.includes('resizeHandler=()=>place(visibleTarget(steps[index]))'),'resize only repositions the tour');
assert(tour.includes('mySession!==session'),'an old tour install stops after close/restart');
assert(tour.includes('installing=true;syncNavigation()'),'navigation is disabled while installing');

const windows=read('agent/ui/app/core/windows.js');
assert(windows.includes('const perRow=desiredTotal>height?'),'overflow rows share the viewport height');
assert(windows.includes("item.el.style.minHeight=Math.min(160,rowHeight)+'px'"),'the CSS min-height cannot defeat the fit');

console.log('Part 6 UI regression guards OK');
