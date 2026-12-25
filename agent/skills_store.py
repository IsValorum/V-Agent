"""On-demand skills: SKILL.md documents in the data folder.

Each skill is a folder with a SKILL.md (agentskills.io layout: YAML frontmatter with name and
description, then the procedure). The system prompt carries only a compact index at its volatile
end; the model loads the full document with skills__skill (action="view") when the index matches the task.
"""
import os
import re
import shutil
import tempfile
from pathlib import Path
from runtime_paths import DATA_ROOT

MAX_LIST = 60
MAX_DESCRIPTION = 160
MAX_INDEX_DESCRIPTION = 120
MAX_VIEW = 16000
MAX_SAVE = 32000
NAME = re.compile(r'[a-z0-9][a-z0-9_-]{0,47}')


def folder(data_dir=None):
    return Path(data_dir or DATA_ROOT) / 'skills'


def _split(text):
    """(frontmatter dict, body) of a SKILL.md; the frontmatter is the small YAML block with --- fences."""
    meta = {}
    lines = str(text or '').replace('\r\n', '\n').splitlines()
    if lines and lines[0].strip() == '---':
        for index, line in enumerate(lines[1:], 1):
            if line.strip() == '---':
                body = '\n'.join(lines[index + 1:]).strip()
                return meta, body
            match = re.match(r'\s*([A-Za-z_]+)\s*:\s*(.*)$', line)
            if match:
                meta[match.group(1).lower()] = match.group(2).strip().strip('"\'')
    return meta, '\n'.join(lines).strip()


def _read_skill(path):
    try:
        text = path.read_text(encoding='utf-8-sig', errors='replace')[:MAX_SAVE]
    except OSError:
        return None
    meta, body = _split(text)
    name = (meta.get('name') or path.parent.name).strip()
    description = (meta.get('description') or '').strip()
    if not description:
        first = next((line.strip() for line in body.splitlines() if line.strip()), '')
        description = first[:MAX_DESCRIPTION]
    return {'name': name, 'description': description[:MAX_DESCRIPTION], 'content': body}


def list_skills(data_dir=None):
    skills = []
    try:
        paths = sorted(folder(data_dir).glob('*/SKILL.md'))
    except OSError:
        return skills
    for path in paths[:MAX_LIST]:
        skill = _read_skill(path)
        if skill:
            skills.append({'name': skill['name'], 'description': skill['description'], 'chars': len(skill['content'])})
    return skills


def view(name, data_dir=None):
    name = str(name or '').strip()
    if not NAME.fullmatch(name):
        raise ValueError('Skill names use lowercase letters, digits, - and _ (max 48).')
    path = folder(data_dir) / name / 'SKILL.md'
    if not path.is_file():
        raise ValueError(f'There is no skill named "{name}". List saved skills with skills__skill(action="list").')
    skill = _read_skill(path)
    if not skill:
        raise ValueError('That skill could not be read.')
    content = skill['content']
    if len(content) > MAX_VIEW:
        content = content[:MAX_VIEW].rstrip() + f'\n\n[Truncated at {MAX_VIEW} characters.]'
    return {'name': skill['name'], 'description': skill['description'], 'content': content}


def save(name, description, content, data_dir=None):
    name = str(name or '').strip().lower()
    if not NAME.fullmatch(name):
        raise ValueError('Use a skill name of lowercase letters, digits, - and _ (max 48), e.g. "deploy-checklist".')
    body = str(content or '').strip()
    if not body:
        raise ValueError('Write the skill steps in "content".')
    if len(body) > MAX_SAVE:
        raise ValueError(f'A skill holds up to {MAX_SAVE} characters; this one has {len(body)}.')
    head = (' '.join(str(description or '').split()) or ' '.join(body.splitlines()[0].split()))[:MAX_DESCRIPTION]
    target = folder(data_dir) / name / 'SKILL.md'
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=target.parent, delete=False, newline='\n') as stream:
            temporary = Path(stream.name)
            stream.write(f'---\nname: {name}\ndescription: {head}\n---\n\n{body}\n')
            stream.flush()
        os.replace(temporary, target)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {'name': name, 'description': head, 'chars': len(body)}


def delete(name, data_dir=None):
    name = str(name or '').strip()
    if not NAME.fullmatch(name):
        raise ValueError('Invalid skill name.')
    target = folder(data_dir) / name
    if not (target / 'SKILL.md').is_file():
        raise ValueError(f'There is no skill named "{name}".')
    shutil.rmtree(target)
    return {'deleted': name}


def prompt_index(data_dir=None, learning=False, defer=False):
    skills = list_skills(data_dir)
    if not skills:
        return ''
    if defer:
        rule = ('The user keeps these procedures for specific tasks. Before replying, scan them: when one clearly '
                'matches, load it via tools__call with name="skills__skill" and arguments={"action":"view","name":...} '
                'and follow it.')
        if learning:
            rule += (' Save reusable procedures via tools__call with name="skills__skill" and '
                     'arguments={"action":"save","name":...,"content":...}.')
    else:
        rule = ('The user keeps these procedures for specific tasks. Before replying, scan them: when one clearly '
                'matches, load it with skills__skill (action "view", name) and follow it.')
        if learning:
            rule += (' When you work out a better procedure or finish a reusable workflow, update or save it with '
                     'skills__skill (action "save") so future chats reuse it.')
    lines = ['## Skills', rule]
    for skill in skills:
        description = skill['description'][:MAX_INDEX_DESCRIPTION]
        lines.append(f'- {skill["name"]}: {description}')
    return '\n'.join(lines)
