"""Local skills MCP: list, read and write the user's SKILL.md procedures in the data folder."""
import json
import sys

from skills_store import list_skills, save, view

for stream in (sys.stdin, sys.stdout, sys.stderr):
    if hasattr(stream, 'reconfigure'):
        stream.reconfigure(encoding='utf-8')

TOOLS = [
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
                     'how to do something or teaches a process. name is short and lowercase (e.g. '
                     '"release-checklist"); description is one line; content is the procedure in Markdown.'),
     'inputSchema': {'type': 'object', 'properties': {
         'name': {'type': 'string'}, 'description': {'type': 'string'}, 'content': {'type': 'string'}},
         'required': ['name', 'content']}},
]


def call(name, args):
    args = args or {}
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
