"""Local skills MCP: list, read and write the user's SKILL.md procedures in the data folder."""
import json
import sys

from skills_store import list_skills, save, view

for stream in (sys.stdin, sys.stdout, sys.stderr):
    if hasattr(stream, 'reconfigure'):
        stream.reconfigure(encoding='utf-8')

TOOLS = [
    {'name': 'skill',
     'description': ('List, view, or save reusable local skills (SKILL.md procedures). '
                     'action="list": list skill names and short descriptions; '
                     'action="view": read one skill\'s full steps (requires name); '
                     'action="save": create/update a skill (requires name and content, optional one-line description).'),
     'inputSchema': {'type': 'object', 'properties': {
         'action': {'type': 'string', 'enum': ['list', 'view', 'save'], 'default': 'list',
                    'description': 'list, view one skill, or save.'},
         'name': {'type': 'string', 'description': 'Lowercase skill name (e.g. "release-checklist"); required for view/save.'},
         'description': {'type': 'string', 'description': 'One-line summary (optional for save).'},
         'content': {'type': 'string', 'description': 'Markdown procedure steps (required for save).'}},
         'required': ['action']}},
    {'name': 'list',
     'description': ('List the user\'s skills: short procedures saved for specific tasks, each with a name and '
                     'a one-line description. Load one with skills__view when it matches what you are about to do.'),
     'inputSchema': {'type': 'object', 'properties': {}}},
    {'name': 'view',
     'description': ('Read one skill in full (its steps). Follow it when it matches the task; do not follow it '
                     'for unrelated work.'),
     'inputSchema': {'type': 'object', 'properties': {'name': {'type': 'string'}}, 'required': ['name']}},
    {'name': 'save',
     'description': ('Create or update a skill: a reusable procedure worth keeping for future chats (a checklist, '
                     'the steps for a recurring task, a house style). Use it when the user asks you to remember '
                     'how to do something or teaches a process, or when the system prompt learning rule asks you '
                     'to save a reusable procedure; never save on your own otherwise. name is short and lowercase '
                     '(e.g. "release-checklist"); description is one line; content is the procedure in Markdown.'),
     'inputSchema': {'type': 'object', 'properties': {
         'name': {'type': 'string', 'description': 'Short lowercase skill name, e.g. "release-checklist".'},
         'description': {'type': 'string', 'description': 'One-line summary.'},
         'content': {'type': 'string', 'description': 'Procedure steps in Markdown.'}},
         'required': ['name', 'content']}},
]


def call(name, args):
    args = args or {}
    if name == 'skill':
        action = str(args.get('action') or 'list').strip().lower()
        if action == 'list':
            return {'skills': list_skills()}
        if action == 'view':
            return view(args.get('name'))
        if action == 'save':
            return save(args.get('name'), args.get('description'), args.get('content'))
        raise ValueError(f'Invalid skill action {action!r}; valid actions are: list, view, save.')
    if name == 'list':
        return {'skills': list_skills()}
    if name == 'view':
        return view(args.get('name'))
    if name == 'save':
        return save(args.get('name'), args.get('description'), args.get('content'))
    raise ValueError('Unknown skills tool.')


def execute_request(params):
    try:
        args = dict(params.get('arguments') or {})
        for key in [key for key in args if key.startswith('_pc_')]:
            args.pop(key)
        value = call(params.get('name'), args)
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        return {'content': [{'type': 'text', 'text': text}]}
    except Exception as error:
        return {'isError': True, 'content': [{'type': 'text', 'text': str(error) or error.__class__.__name__}]}


def main():
    from stdio_worker import serve
    serve(__file__, TOOLS, 'skills-local', '1.0', timeout=120, persistent=True)


if __name__ == '__main__':
    if '--mcp-worker' in sys.argv:
        from stdio_worker import serve_worker
        serve_worker(execute_request)
    else:
        main()
