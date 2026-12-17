"""Resume saved work within one conversation, without regenerating its contents."""
import json
import re
from pathlib import Path


def extract_file(snapshot):
    if not isinstance(snapshot, dict):
        return None
    args = snapshot.get('args')
    if not isinstance(args, dict):
        args = {}
    if isinstance(args.get('content'), str):
        name = args.get('path') if isinstance(args.get('path'), str) else ''
        return name or 'file.txt', args['content'], True
    raw = snapshot.get('raw')
    if not isinstance(raw, str):
        raw = ''
    from tool_markup import complete_draft_call
    try:
        decoded = complete_draft_call(raw, {'pc__fs_write': {}})
    except (ValueError, TypeError):
        decoded = None
    if decoded and isinstance(decoded[1], dict) and isinstance(decoded[1].get('content'), str):
        name = decoded[1].get('path') if isinstance(decoded[1].get('path'), str) else ''
        return name or 'file.txt', decoded[1]['content'], True
    # A stopped JSON string: keep only complete decoded characters. Never invent
    # missing escapes, closing HTML or the rest of the program.
    match = re.search(r'"content"\s*:\s*"', raw)
    if match:
        encoded = raw[match.end():]
        pieces = []
        i = 0
        complete = False
        while i < len(encoded):
            char = encoded[i]
            if char == '"':
                complete = True
                break
            if char != '\\':
                pieces.append(char)
                i += 1
                continue
            size = 6 if encoded[i:i+2] == '\\u' else 2
            token = encoded[i:i+size]
            try:
                if len(token) != size:
                    break
                json.loads('"' + token + '"')
                pieces.append(token)
            except ValueError:
                break
            i += size
        content = json.loads('"' + ''.join(pieces) + '"', strict=False)
        if not complete and content and 0xD800 <= ord(content[-1]) <= 0xDBFF:
            content = content[:-1]
        path = re.search(r'"path"\s*:\s*("(?:[^"\\]|\\.)*")', raw)
        try:
            name = json.loads(path[1]) if path else 'file.html'
        except (ValueError, TypeError):
            name = 'file.html'
        return name, content, complete
    match = re.search(r'<parameter=content>\r?\n?', raw)
    if match:
        tail = raw[match.end():]
        closed = '</parameter>' in tail
        text = tail.split('</parameter>', 1)[0]
        if closed and text.endswith('\n'):
            text = text[:-1]
        path = re.search(r'<parameter=path>\s*(.*?)\s*</parameter>', raw, re.S)
        return (path[1].strip() if path else '') or 'file.html', text, closed
    return None


def pending_draft(workspace, draft_id=None):
    from draft_store import read_draft
    folder = workspace.path('drafts')
    try:
        candidates = [folder / (draft_id + '.json')] if draft_id else sorted(
            folder.glob('*.json'), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    except OSError:
        return None
    for path in candidates:
        if not re.fullmatch(r'[0-9a-f]{32}', path.stem):
            continue
        try:
            snapshot = read_draft(workspace, path.stem)
        except (OSError, ValueError):
            continue
        if not isinstance(snapshot, dict) or snapshot.get('id') not in (None, path.stem):
            continue
        snapshot['id'] = path.stem
        if snapshot.get('name') not in ('pc__fs_write', 'mcp__draft'):
            continue
        if not draft_id and snapshot.get('status') == 'completed':
            return None
        try:
            file = extract_file(snapshot)
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if file and file[1]:
            return snapshot, file
    return None


def resume_draft(workspace, draft_id=None):
    if draft_id is not None and (not isinstance(draft_id, str) or not re.fullmatch(r'[0-9a-f]{32}', draft_id)):
        raise ValueError('Invalid draft identifier.')
    found = pending_draft(workspace, draft_id)
    if not found:
        raise ValueError('No recoverable file draft found in this conversation.')
    snapshot, (name, content, complete) = found
    filename = re.sub(r'[^\w. -]', '_', Path(str(name).replace('\\', '/')).name)[:100] or 'file.txt'
    relative = 'recuperados/' + snapshot['id'] + '-' + filename
    target = workspace.path(relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open('x', encoding='utf-8', newline='') as file:
            file.write(content)
    except FileExistsError:
        pass  # A later resume must preserve edits already made to this copy.
    text = target.read_text(encoding='utf-8')
    return {'draft_id': snapshot['id'], 'path': relative, 'target_path': filename, 'complete': complete,
            'chars': len(text),
            'lines': (text.count('\n') + 1) if text else 0,
            'note': 'Continue working on this file; copy/edit only what is needed with pc__fs_copy and pc__fs_edit to produce the final target file (' + filename + ').' if complete else
                    'Generation interrupted: this file contains only the partial prefix received so far. Copy it with pc__fs_copy(source=' + repr(relative) + ', destination=' + repr(filename) + ', mode="new") and inspect/complete the cut ending with pc__fs_edit instead of rewriting from scratch.'}
