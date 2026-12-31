"""Local persistence services usable by web, CLI or future desktop clients."""
import copy
from contextlib import contextmanager
import json
import os
from pathlib import Path
import queue
import secrets
import shutil
import sqlite3
import threading
import time
from access_policy import conversation_id
from runtime_paths import DATA_ROOT
from ui_preferences import atomic_json

DATA = Path(os.environ.get('STRATA_AGENT_DATA') or DATA_ROOT).resolve()
RUN_KEEP_SECONDS = 24 * 3600

class Conflict(ValueError):pass

class Sessions:
    def __init__(self, root=DATA):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.db=self.root/'sessions.sqlite3'
        with self.connect() as db:
            db.executescript('PRAGMA journal_mode=WAL; CREATE TABLE IF NOT EXISTS chats(id TEXT PRIMARY KEY,revision INTEGER NOT NULL,body TEXT NOT NULL,deleted INTEGER NOT NULL DEFAULT 0);')
    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.db,timeout=15)
        try:
            db.execute('PRAGMA synchronous=FULL')
            with db:yield db
        finally:db.close()
    def list(self):
        with self.connect() as db:
            chats = []
            for revision, body in db.execute('SELECT revision,body FROM chats WHERE deleted=0'):
                try:
                    chat = json.loads(body)
                except (TypeError, ValueError):
                    continue
                if isinstance(chat, dict):
                    chats.append(dict(chat, revision=revision))
            return chats
    def ids(self):
        """Just the live identifiers, for the interface to notice deleted chats cheaply."""
        with self.connect() as db:
            return [row[0] for row in db.execute('SELECT id FROM chats WHERE deleted=0')]
    def get(self, ident):
        with self.connect() as db:row=db.execute('SELECT revision,body FROM chats WHERE id=? AND deleted=0',(ident,)).fetchone()
        if not row:
            return None
        try:
            chat = json.loads(row[1])
        except (TypeError, ValueError):
            return None
        return dict(chat, revision=row[0]) if isinstance(chat, dict) else None
    def save(self, chat, expected=None, importing=False, api_fallback=False):
        chat=copy.deepcopy(chat);ident=conversation_id(chat.get('id'))
        if not isinstance(chat.get('messages'),list):raise ValueError('Mensajes no válidos.')
        chat.pop('revision',None)
        chat.pop('_source',None)
        if api_fallback:chat['_source']='api_fallback'
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT revision,body,deleted FROM chats WHERE id=?',(ident,)).fetchone()
            if importing and row:
                old=json.loads(row[1])
                if not row[2] and old.get('_source')=='api_fallback' and chat.get('ts',0)>=old.get('ts',0):expected=row[0]
                else:return dict(old,revision=row[0]) if not row[2] else None
            if row and (row[2] or expected!=row[0]):raise Conflict('El chat cambió en otra ventana. Conserva esta copia y vuelve a abrirlo.')
            if not row and expected not in (None,0):raise Conflict('Revisión no válida.')
            revision=(row[0] if row else 0)+1
            db.execute('INSERT OR REPLACE INTO chats VALUES(?,?,?,0)',(ident,revision,json.dumps(chat,ensure_ascii=False)))
            return dict(chat,revision=revision)
    def delete(self, ident, expected):
        conversation_id(ident)
        with self.connect() as db:
            cursor=db.execute('UPDATE chats SET deleted=1,revision=revision+1 WHERE id=? AND revision=? AND deleted=0',(ident,expected))
            if not cursor.rowcount:raise Conflict('El chat cambió antes de borrarlo.')
    def recover_runs(self, run_id=None):
        """Recover completed/interrupted output only over the exact originating revision."""
        folder=self.root/'runs'
        if run_id is not None and (not isinstance(run_id,str) or len(run_id)!=32 or any(c not in '0123456789abcdef' for c in run_id)):
            raise ValueError('Invalid run ID.')
        records=[folder/run_id/'meta.json'] if run_id else sorted(folder.glob('*/meta.json'))
        for meta in records:
            try:
                record=json.loads(meta.read_text(encoding='utf-8'))
                if not isinstance(record,dict):raise ValueError('Invalid run record.')
                if record.get('acknowledged'):
                    # A run already in its chat is not read again. Each one holds the whole conversation as it was
                    # sent (request.json): kept a day for diagnosis, then removed (they used to pile up forever).
                    if time.time()-float(record.get('created') or 0)>RUN_KEEP_SECONDS:shutil.rmtree(meta.parent,ignore_errors=True)
                    continue
                if record.get('pid')==os.getpid() and record.get('status')=='running':continue
                chat=self.get(record['conversation_id'])
                if not chat or chat['revision']!=record.get('revision'):
                    record['acknowledged']=True;atomic_json(meta,record);continue
                reply={'role':'assistant','content':'','reasoning_content':'','run_id':record['id'],'status':'stopped'}
                traces={}
                sse=meta.parent/'events.sse'
                for line in (sse.read_text(encoding='utf-8',errors='replace').splitlines() if sse.exists() else ()):
                    if not line.startswith('data:'):continue
                    try:event=json.loads(line[5:])
                    except ValueError:continue
                    if not isinstance(event,dict):continue
                    kind=event.get('type')
                    if kind=='prompt_suffix':
                        # What the core added to the user message the engine read (date, recovery note).
                        asked=next((m for m in reversed(chat['messages']) if isinstance(m,dict) and m.get('role')=='user'),None)
                        if asked is not None and isinstance(event.get('text'),(str,list)):asked['model_suffix']=event['text']
                    elif kind in ('content','reasoning'):reply['content' if kind=='content' else 'reasoning_content']+=event.get('text','')
                    elif kind in ('content_fixed','reasoning_fixed'):reply['content' if kind=='content_fixed' else 'reasoning_content']=event.get('text','')
                    elif kind in ('tool','tool_draft','tool_state','tool_result'):
                        # where the text and the thinking stood when the call began, as the page records them
                        # (chat.js recordToolEvent): the reply shows its updates and later thinking between rounds
                        trace=traces.setdefault(event['id'],{'textAt':len(reply['content']),'thinkAt':len(reply['reasoning_content'])})
                        if kind=='tool_draft':trace['draftText']=trace.get('draftText','')+event.get('delta','')
                        trace.update({k:v for k,v in event.items() if k not in ('type','delta')})
                    elif kind=='done':
                        if isinstance(event.get('turn'),list):reply['model_turn']=event['turn']
                        if isinstance(event.get('final'),dict):reply['model_final']=event['final']
                        reply['content']=event.get('content',reply['content'])
                        if not reply['reasoning_content']:reply['reasoning_content']=event.get('reasoning_content','')
                        reply.pop('status',None)
                    elif kind=='usage':reply['usage']=event.get('usage') or {}
                    if isinstance(event.get('usage'),dict):reply['usage']=event['usage']
                    timings=event.get('timings')
                    if isinstance(timings,dict):
                        rates={key:timings.get(source) for key,source in [('decode','predicted_per_second'),('prefill','prompt_per_second')] if isinstance(timings.get(source),(int,float)) and not isinstance(timings.get(source),bool) and 0<timings[source]<1e9}
                        if rates:reply['performance']={**reply.get('performance',{}),**rates}
                    for choice in event.get('choices',[]):
                        delta=choice.get('delta') or {}
                        reply['content']+=delta.get('content') or '';reply['reasoning_content']+=delta.get('reasoning_content') or ''
                        if choice.get('finish_reason') in ('stop','tool_calls'):reply.pop('status',None)
                if traces:
                    for trace in traces.values():
                        if trace.get('status') in ('drafting','validating','running'):trace['status']='interrupted'
                    reply['tool_trace']=list(traces.values())
                reply['model']=record.get('model')
                if record.get('model_name'):reply['model_name']=record['model_name']
                if reply.get('usage') and record.get('context_limit'):reply['usage']['limit']=record['context_limit']
                if reply['content'] or reply['reasoning_content'] or traces:
                    chat['messages'].append(reply);chat['last_run']=record['id'];self.save(chat,chat['revision'],api_fallback=chat.get('_source')=='api_fallback')
                record['acknowledged']=True;atomic_json(meta,record)
            except (OSError,ValueError,KeyError,TypeError,AttributeError):continue

class RunJournal:
    def __init__(self, body, sessions):
        self.id=secrets.token_hex(16);self.root=sessions.root/'runs'/self.id;self.root.mkdir(parents=True)
        # A temporary chat is never written to the history, and its run folder is removed when the run ends.
        self.temporary=body.get('temporary') is True
        with sessions.connect() as db:row=db.execute('SELECT revision FROM chats WHERE id=? AND deleted=0',(body['conversation_id'],)).fetchone()
        if row is None and not self.temporary:
            messages=body.get('messages') or []
            first=next((str(m.get('content','')) for m in messages if m.get('role')=='user'),'Chat')
            saved=sessions.save({'id':body['conversation_id'],'messages':messages,'title':first[:48],'ts':int(time.time()*1000)},api_fallback=True)
            row=(saved['revision'],)
        self.meta={'id':self.id,'conversation_id':body['conversation_id'],'revision':row[0] if row else None,
                   'pid':os.getpid(),'status':'running','model':body.get('model'),'model_name':body.get('model_name'),
                   'context_limit':body.get('context_limit'),'created':time.time(),**({'acknowledged':True} if self.temporary else {})}
        atomic_json(self.root/'meta.json',self.meta)
        if not self.temporary:atomic_json(self.root/'request.json',body)
        self.queue=queue.Queue(256);self.error=None
        self.thread=threading.Thread(target=self._write,daemon=True);self.thread.start()
    def _write(self):
        try:
            with (self.root/'events.sse').open('ab',buffering=65536) as file:
                last=time.monotonic()
                while True:
                    try:item=self.queue.get(timeout=.5)
                    except queue.Empty:file.flush();continue
                    if item is None:break
                    file.write(item)
                    if time.monotonic()-last>1:file.flush();last=time.monotonic()
                file.flush();os.fsync(file.fileno())
        except OSError as error:self.error=str(error)
    def append(self, data):
        while self.thread.is_alive():
            try:self.queue.put(data,timeout=.2);return
            except queue.Full:continue
        raise OSError(self.error or 'Local run journal stopped.')
    def close(self, status):
        if self.thread.is_alive():
            try:self.queue.put(None,timeout=2)
            except queue.Full:pass
            self.thread.join(10)
        if self.temporary:
            shutil.rmtree(self.root,ignore_errors=True);return
        self.meta['status']=status;self.meta['error']=self.error;atomic_json(self.root/'meta.json',self.meta)

SESSIONS=Sessions()
