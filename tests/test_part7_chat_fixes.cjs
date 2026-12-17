// Static guards for the Part 7 chat fixes that need a live UI to exercise end to end.
const fs=require('fs'),path=require('path'),assert=require('assert');
const root=path.resolve(__dirname,'..'),read=file=>fs.readFileSync(path.join(root,file),'utf8');

const md=read('agent/ui/app/chat/markdown.js');
assert(md.includes('.replace(/"/g, "&quot;").replace(/\'/g, "&#39;")'),'escHTML escapes attribute quotes');
assert(md.includes('if(url.includes("\\u0000"))return whole;'),'a code span inside a URL is not link markup');
assert(md.includes('/\\[([^\\[\\]]+)\\]\\('),'the inline-link regex cannot backtrack across [ characters');
assert(md.includes('if(ch==="|"&&!code)'),'table cells ignore pipes inside code spans');
assert(md.includes('!/^\\s*(?:#{1,6}\\s|>|[-*+]\\s|\\d+[.)]\\s|```|~~~)/.test(lines[i+1])'),'a following block ends the table');

const sessions=read('agent/ui/app/chat/sessions.js');
assert(sessions.includes('const inFlightSessionSaves=new Set(),deletedSessionIds=new Set();'),'in-flight saves and deleted ids are tracked');
assert(sessions.includes('inFlightSessionSaves.has(serverChat.id)||deletedSessionIds.has(serverChat.id)'),'a stale refresh cannot overwrite a saving/deleted chat');
assert(sessions.includes('Number(localBefore.revision||0)>Number(serverChat.revision||0)'),'an old server snapshot is ignored');
assert(sessions.includes('pendingSessionSaves.size){clearTimeout(sessionTimer);sessionTimer=setTimeout('),'a failed flush retries while edits stay pending');
assert(sessions.includes('async function applyImportedSessions(result)'),'import rebuilds the live session state');
assert(sessions.includes("readStorage('strataSessionsPendingV1',false)"),'offline edits are recovered on the next healthy start');

const composer=read('agent/ui/app/chat/composer.js');
assert(composer.includes('let attachmentReads=0;'),'attachment reads are counted');
assert(composer.includes('if(attachmentReads){note(uiText('),'send waits while an attachment is being read');
assert(composer.includes('activeChatId()!==startChat||attachments!==startAttachments'),'an attachment read cannot cross conversations');
assert(composer.includes('const startChat=activeChatId(),startMessages=messages;'),'compaction captures its conversation');
assert(composer.includes('if(activeChatId()!==startChat||messages!==startMessages)'),'a stale compaction result is discarded');

const conversations=read('agent/ui/app/chat/conversations.js');
assert(conversations.includes('deletedSessionIds.add(id)'),'a successful delete leaves a tombstone');
assert(conversations.includes('inFlightSessionSaves.delete(id)'),'delete clears a leftover in-flight marker');
const settings=read('agent/ui/app/settings/settings.js');
assert(settings.includes('const targetId=previousId||crypto.randomUUID();'),'project selection captures its chat id');
assert(settings.includes('conversation_id:targetId'),'project selection targets that chat');
assert(settings.includes('if(!previousId){convs=convs.filter(c=>c.id!==targetId)'),'a failed project selection removes only its own chat');

console.log('Part 7 chat regression guards OK');
