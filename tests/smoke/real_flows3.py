"""Las herramientas que NO se probaron en real_flows: memoria, skills, historial, plan, etc.

Cubre lo que faltaba para poder decir si TODAS las tools funcionan con el modelo real.
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'tests' / 'smoke'), str(ROOT / 'agent')]
from isolated_core import IsolatedCore  # noqa: E402

DATA = Path.home() / 'AppData' / 'Local' / 'V-Agent-Data'
COMBO = (DATA / 'models' / 'IsValorum' / 'Qwen4-35B-A3B-VAL-APEX-MiniPlus-V3-GGUF'
         / '.v-agent-combinaciones' / 'qwen4-35b-a3b-ngram-q8-0')
FIRST = COMBO / 'qwen4-35b-a3b-ngram-q8-0-00001-of-00002.gguf'
MTP = (DATA / 'models' / 'IsValorum' / 'Qwen4-35B-A3B-VAL-APEX-MiniPlus-V3-Abliterated-GGUF'
       / 'Strata_mtp-Qwen4-35B-A3B-Q4_0.gguf')

LOG = ROOT / 'build' / 'flows3.log'
lines = []


def say(text):
    lines.append(text)
    print(text, flush=True)
    LOG.write_text('\n'.join(lines), encoding='utf-8')


# Todo encendido menos lo que abre ventanas ajenas (computer/admin) salvo el caso que lo pide.
FUNCS = {'files': True, 'shell': True, 'sys': True, 'search': True, 'web': True, 'date': True,
         'browser': True, 'console': True, 'hf': True, 'computer': True, 'autobrowser': True}

CASES = [
    # nombre, peticion, setup, herramientas que deben aparecer
    ('memoria guardar', 'Guarda en tu memoria permanente que el color favorito del usuario es el verde.',
     {}, ['memory__save']),
    ('memoria recordar', 'Que color favorito te dije que tengo? Buscalo en tu memoria.',
     {}, ['memory__search_sessions', 'memory__save']),
    ('skills', 'Crea una skill llamada revisar-css que explique como revisar un archivo CSS.',
     {}, ['skills__save']),
    ('historial de version', 'Crea config.json con {"a": 1}. Despues cambialo a {"a": 2}. '
                             'Ahora restaura la version anterior con el historial del archivo.',
     {}, ['file_history']),
    ('mapa del proyecto', 'Dime la estructura del proyecto de esta carpeta.',
     {'main.py': 'print(1)\n', 'src/util.py': 'x=1\n', 'README.md': '# x\n'},
     ['project_map', 'fs_list']),
    ('captura de pantalla', 'Haz una captura de pantalla y dime que ventanas hay abiertas.',
     {}, ['screen_capture', 'window_list']),
    ('hugging face', 'Consulta tu cuenta de Hugging Face y dime el nombre de usuario.',
     {}, ['hf__hf_account', 'hf__hf_cli']),
    ('render html', 'Crea pagina.html con un titulo h1 que diga Hola y comprueba que se renderiza '
                    'sin errores en el navegador.',
     {}, ['web_render', 'fs_write']),
]

CHAIN = ('Cadena larga de herramientas: crea una carpeta llamada cadena, dentro escribe a.txt con la '
         'palabra UNO, lee a.txt para confirmar, crea b.txt con la palabra DOS, lista la carpeta, y al '
         'final dime cuantos archivos hay y que contiene cada uno.')


def tools_of(events):
    return [str(e.get('name') or '').split('__')[-1] for e in events if e.get('type') == 'tool']


def results_of(events):
    return [(str(e.get('name') or '').split('__')[-1], str(e.get('result') or '')[:250])
            for e in events if e.get('type') == 'tool_result']


def reply_of(events):
    text = ''.join(str(e.get('text') or '') for e in events if e.get('type') == 'content')
    for event in events:
        if event.get('type') == 'done':
            text = event.get('content') or text
    return text.strip()


records = []
with IsolatedCore(engines_from=DATA) as core:
    core.post('/api/harness/configure', {'engine': 'strata', 'variant': 'official'})
    core.post('/api/models/register', {'path': str(FIRST)})
    draft = {'enabled': True, 'path': str(MTP), 'type': 'draft-mtp', 'max': 2, 'min': 0}
    loaded = core.post('/api/load', {'model': 'qwen4-35b-a3b', 'draft': draft, 'context': 32768},
                       timeout=1800)
    say('cargado mtp=%r' % loaded.get('model', {}).get('mtp'))

    def run(name, prompt, setup, want):
        conversation = 'f3-' + name.replace(' ', '-')
        work = core.workspace(conversation)
        work.mkdir(parents=True, exist_ok=True)
        for rel, content in setup.items():
            (work / rel).parent.mkdir(parents=True, exist_ok=True)
            (work / rel).write_text(content, encoding='utf-8')
        begin = time.time()
        try:
            events = core.chat(conversation, prompt, 'qwen4-35b-a3b', permission='auto',
                               functions=FUNCS, rounds=16, effort='none')
            used, got, reply = tools_of(events), results_of(events), reply_of(events)
            hit = [w for w in want if w in used]
            ok = bool(hit) and bool(reply)
            note = 'reply=%r' % reply[:110]
        except Exception as error:
            used, got, reply, hit, ok = [], [], '', [], False
            note = '%s: %s' % (type(error).__name__, str(error)[:150])
        record = {'case': name, 'ok': ok, 'seconds': round(time.time() - begin), 'tools': used,
                  'wanted': want, 'hit': hit, 'reply': reply[:400], 'note': note}
        records.append(record)
        say(('OK   ' if ok else 'FALLO') + ' %-20s %4ss pedidas=%s usadas=%s'
            % (name, record['seconds'], want, used))
        if not hit:
            say('        no uso ninguna de las pedidas')
        for tool, result in got[:3]:
            say('        %-18s %s' % (tool, result.replace('\n', ' ')[:140]))

    for case in CASES:
        run(*case)

    # La prueba de que el modelo no se pierde: muchas herramientas seguidas en un turno.
    run('cadena larga de 6+ pasos', CHAIN, {}, ['fs_manage', 'fs_write', 'fs_read', 'fs_list'])

(ROOT / 'build' / 'flows3.json').write_text(json.dumps(records, ensure_ascii=False, indent=1),
                                            encoding='utf-8')
passed = sum(1 for r in records if r['ok'])
say('== %d/%d' % (passed, len(records)))
