"""CPU-only context projection. Original messages remain in the local run journal."""
import copy
import hashlib
import re

def project_messages(messages, workspace, keep_batches=4, block=1):
    """Offload old, complete tool batches without splitting call/result pairs.

    `block` > 1 archives old batches only in whole blocks of that many. Each archived batch rewrites a
    message in the middle of the history, and a local engine must then read the prompt again from that
    point (hybrid models from a checkpoint, issue #2): archiving one batch per new batch did that on every
    tool round; in blocks it happens once every `block` batches."""
    groups=[];i=0
    while i<len(messages):
        calls=messages[i].get('tool_calls') if messages[i].get('role')=='assistant' else None
        if not calls:i+=1;continue
        ids={call.get('id') for call in calls};end=i+1
        while end<len(messages) and messages[end].get('role')=='tool':end+=1
        results=messages[i+1:end]
        if all(isinstance(ident,str) and ident for ident in ids) and len(ids)==len(calls) and {r.get('tool_call_id') for r in results}==ids:groups.append((i,end))
        i=end
    replacements={}
    old=groups[:-keep_batches] if keep_batches else groups
    if block>1:old=old[:len(old)//block*block]
    for start,end in old:
        batch=messages[start:end]
        import json
        raw=json.dumps(batch,ensure_ascii=False)
        if len(raw)<4000:continue
        digest=hashlib.sha256(raw.encode()).hexdigest()[:24]
        relative='context/'+digest+'.json';path=workspace.path(relative)
        path.parent.mkdir(parents=True,exist_ok=True)
        if not path.exists():
            from ui_preferences import atomic_json
            atomic_json(path,batch)
        # The batch keeps its shape: the same call (long texts inside its arguments shortened) and one short
        # result per call. Written as plain assistant text ("[Archived tool data] {...calls...}"), Qwen4 took
        # its own past calls for that text format, wrote its next call the same way and the turn ended there,
        # with nothing delivered (2026-12-07).
        def short(value):
            if isinstance(value,str) and len(value)>300:
                return value[:120]+' [... %d characters, archived in %s]'%(len(value),relative)
            if isinstance(value,list):return [short(item) for item in value]
            if isinstance(value,dict):return {key:short(item) for key,item in value.items()}
            return value
        assistant=copy.deepcopy(batch[0])
        for call in assistant.get('tool_calls') or []:
            function=call.get('function') or {};raw=function.get('arguments')
            try:parsed=json.loads(raw) if isinstance(raw,str) else raw
            except ValueError:parsed=None
            if isinstance(parsed,dict):
                function['arguments']=json.dumps(short(parsed),ensure_ascii=False) if isinstance(raw,str) else short(parsed)
        results=[]
        for result in batch[1:]:
            result=copy.deepcopy(result);text=str(result.get('content',''))
            # Verbatim short outcome, not a model-invented success claim.
            result['content']=('[Archived tool data: the full result is in %s; read it with fs_read if you need it.]\n%s'
                               %(relative,text[:240]+(' [...]' if len(text)>240 else '')))
            results.append(result)
        replacements[start]=(end,[assistant,*results])
    output=[];i=0
    while i<len(messages):
        if i in replacements:
            end,summary=replacements[i];output.extend(summary);i=end
        else:output.append(copy.deepcopy(messages[i]));i+=1
    return output,{'offloaded_batches':len(replacements),'summarization':'none','original_preserved':True}

def project_map(workspace, relative='.', full_access=False):
    root=workspace.path(relative,full_access)
    if not root.is_dir():raise ValueError('Project path must be a directory.')
    skip={'.git','node_modules','.venv','venv','drafts','outputs','context','__pycache__'}
    rows=[];scanned=0
    def visit(directory,depth=0):
        nonlocal scanned
        if depth>4:return
        try:items=sorted(directory.iterdir(),key=lambda p:p.name)[:250]
        except OSError:return
        for item in items:
            if scanned>=1000 or len(rows)>=60:return
            scanned+=1
            try:
                if item.name in skip or item.is_symlink():continue
                path=workspace.path(str(item),full_access)
                if path.is_dir():visit(path,depth+1)
                elif path.suffix.lower() in ('.py','.js','.ts','.tsx','.jsx','.html','.json','.md') and path.stat().st_size<=1024*1024:
                    text=path.read_text(encoding='utf-8',errors='replace')
                    symbols=re.findall(r'(?m)^\s*(?:export\s+)?(?:async\s+)?(?:def|class|function)\s+([\w$]+)',text)[:12]
                    rows.append(str(path.relative_to(root))+(': '+', '.join(symbols) if symbols else ''))
            except (OSError,ValueError):continue
    visit(root)
    return '\n'.join(rows)[:6000] or '(No supported files.)'
