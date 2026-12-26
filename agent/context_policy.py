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
        def _strip_data_images(value):
            if isinstance(value, str) and value.startswith('data:image/') and ';base64,' in value[:64]:
                return '[image omitted from archive; %d chars]' % len(value)
            if isinstance(value, list):
                return [_strip_data_images(item) for item in value]
            if isinstance(value, dict):
                return {key: _strip_data_images(item) for key, item in value.items()}
            return value
        raw=json.dumps(batch,ensure_ascii=False)
        if len(raw)<4000:continue
        archived_batch=_strip_data_images(batch)
        archived_raw=json.dumps(archived_batch,ensure_ascii=False)
        digest=hashlib.sha256(archived_raw.encode()).hexdigest()[:24]
        relative='context/'+digest+'.json';path=workspace.path(relative)
        path.parent.mkdir(parents=True,exist_ok=True)
        if not path.exists():
            from ui_preferences import atomic_json
            atomic_json(path,archived_batch)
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
            result=copy.deepcopy(result);content=result.get('content','')
            if isinstance(content,list):
                has_img=any(isinstance(part,dict) and part.get('type') in ('image_url','input_image','image') for part in content)
                text='\n'.join(part['text'] for part in content if isinstance(part,dict) and part.get('type') in ('text','input_text','output_text') and isinstance(part.get('text'),str))
                note='; images were omitted to save space' if has_img else ''
                result['content']=('[Archived tool data: the full text is in %s%s; read it with fs_read if you need it.]\n%s'
                                   %(relative,note,text[:240]+(' [...]' if len(text)>240 else '')))
            else:
                text=str(content)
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

PROJECT_MAP_MAX_ROWS = 60
PROJECT_MAP_MAX_SCANNED = 1000
PROJECT_MAP_MAX_DEPTH = 4
PROJECT_MAP_MAX_CHARS = 6000
PROJECT_MAP_MAX_DIR_ITEMS = 250
PROJECT_MAP_SYMBOL_RE = re.compile(
    r'(?m)^\s*(?:'
    r'(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:def|class|function\*?)\s+([\w$]+)'
    r'|(?:export\s+)?(?:const|let|var)\s+([\w$]+)\s*=\s*(?:async\s+)?(?:function\b|\([^)]*\)\s*=>|[\w$]+\s*=>)'
    r')')


def project_map(workspace, relative='.', full_access=False):
    root = workspace.path(relative, full_access)
    if not root.is_dir():
        raise ValueError('Project path must be a directory.')
    skip = {'.git', 'node_modules', '.venv', 'venv', 'drafts', 'outputs', 'context', '__pycache__'}
    supported = ('.py', '.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx', '.html', '.htm', '.css', '.scss', '.json', '.md',
                 '.txt', '.csv', '.tsv', '.xml', '.yaml', '.yml', '.toml', '.ini', '.cfg', '.sql', '.rtf', '.pdf',
                 '.sh', '.ps1', '.bat', '.cmd', '.c', '.h', '.cpp', '.hpp', '.cs', '.go', '.rs', '.java', '.rb', '.php', '.vue', '.svelte')
    documents = {'.rtf', '.pdf'}
    rows = []
    scanned = 0
    skipped_large = 0
    limits = []

    def note(label):
        if label not in limits:
            limits.append(label)

    def visit(directory, depth=0):
        nonlocal scanned, skipped_large
        if depth > PROJECT_MAP_MAX_DEPTH:
            note('depth limit %d' % PROJECT_MAP_MAX_DEPTH)
            return
        if scanned >= PROJECT_MAP_MAX_SCANNED or len(rows) >= PROJECT_MAP_MAX_ROWS:
            return
        try:
            entries = sorted(directory.iterdir(), key=lambda p: p.name)
        except OSError:
            note('unreadable folders')
            return
        if len(entries) > PROJECT_MAP_MAX_DIR_ITEMS:
            entries = entries[:PROJECT_MAP_MAX_DIR_ITEMS]
            note('folder listing limit %d entries' % PROJECT_MAP_MAX_DIR_ITEMS)
        for item in entries:
            if scanned >= PROJECT_MAP_MAX_SCANNED:
                note('scan limit %d entries' % PROJECT_MAP_MAX_SCANNED)
                return
            if len(rows) >= PROJECT_MAP_MAX_ROWS:
                note('file limit %d entries' % PROJECT_MAP_MAX_ROWS)
                return
            scanned += 1
            try:
                if item.name in skip or item.is_symlink():
                    continue
                path = workspace.path(str(item), full_access)
                if path.is_dir():
                    visit(path, depth + 1)
                elif path.suffix.lower() in supported:
                    if path.stat().st_size > 1024 * 1024:
                        skipped_large += 1
                        continue
                    names = []
                    if path.suffix.lower() not in documents:
                        text = path.read_text(encoding='utf-8', errors='replace')
                        for match in PROJECT_MAP_SYMBOL_RE.finditer(text):
                            name = match.group(1) or match.group(2)
                            if name and name not in names:
                                names.append(name)
                            if len(names) >= 12:
                                break
                    rows.append(str(path.relative_to(root)) + (': ' + ', '.join(names) if names else ''))
            except (OSError, ValueError):
                note('unreadable files')
                continue

    visit(root)
    text = '\n'.join(rows)
    if len(text) > PROJECT_MAP_MAX_CHARS:
        cut = text[:PROJECT_MAP_MAX_CHARS]
        if '\n' in cut:
            cut = cut[:cut.rfind('\n')]
        text = cut.rstrip()
        note('output limit %d characters' % PROJECT_MAP_MAX_CHARS)
    if skipped_large:
        note('%d large files over 1 MB skipped' % skipped_large)
    if limits:
        text = ((text + '\n') if text else '') + '[truncated: ' + '; '.join(limits) + '. Narrow with path.]'
    return text or (
        '(No supported files found. Supported: code (.py, .js, .ts, .html, .css, .go, .rs, ...), '
        'config/data (.json, .yaml, .toml, .csv, .sql, .xml, .ini) and docs (.md, .txt, .pdf, .rtf).)'
    )
