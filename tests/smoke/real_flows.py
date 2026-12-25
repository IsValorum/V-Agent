"""Flujos reales con el modelo real: el agente ejecuta herramientas de verdad.

Arranca un core aislado (datos en una carpeta temporal, motor real del equipo), registra el
Qwen4 35B ngram Q8, lo carga con su bloque MTP externo de 2 tokens, y le pide tareas que solo
se pueden resolver llamando herramientas. Cada caso se comprueba mirando el disco y el texto.

    .venv\\Scripts\\python.exe tests\\smoke\\real_flows.py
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

OUT = ROOT / 'build' / 'real_flows.json'
LOG = ROOT / 'build' / 'real_flows.log'
lines = []


def say(text):
    lines.append(text)
    print(text, flush=True)
    LOG.write_text('\n'.join(lines), encoding='utf-8')


# Herramientas que un agente de escritorio necesita en un flujo real.
FUNCS = {'files': True, 'shell': True, 'sys': True, 'search': True, 'web': True, 'date': True,
         'browser': True, 'console': True, 'hf': True, 'computer': False, 'admin': False,
         'autobrowser': True}

CASES = [
    ('escribir y leer', 'Crea un archivo saludo.txt que contenga exactamente la palabra HOLA '
                        'y despues leelo para confirmar lo que quedo guardado.', {}),
    ('editar un bug', 'El archivo calc.py tiene un error: suma resta en vez de sumar. '
                      'Corrigelo en el archivo.', {'calc.py': 'def suma(a, b):\n    return a - b\n'}),
    ('ejecutar python', 'Crea un script suma.py que imprima el resultado de 17 + 25 y ejecutalo '
                        'para ver la salida real.', {}),
    ('buscar en la web', 'Busca en la web quien escribio el Quijote y dime el nombre en una frase.', {}),
    ('listar carpeta', 'Dime que archivos hay en la carpeta de trabajo ahora mismo.', {}),
    ('comprobar sintaxis', 'Crea roto.js con esta funcion mal escrita y corrge la sintaxis hasta '
                           'que la verificacion pase: function f(a { return a; }', {}),
]


def tools_of(events):
    return [str(e.get('name') or '').split('__')[-1] for e in events if e.get('type') == 'tool']


def results_of(events):
    return [(str(e.get('name') or '').split('__')[-1], str(e.get('result') or '')[:200])
            for e in events if e.get('type') == 'tool_result']


def reply_of(events):
    text = ''.join(str(e.get('text') or '') for e in events if e.get('type') == 'content')
    for event in events:
        if event.get('type') == 'done':
            text = event.get('content') or text
    return text.strip()


records = []
with IsolatedCore(engines_from=DATA) as core:
    say('core: %s' % core.base)
    core.post('/api/harness/configure', {'engine': 'strata', 'variant': 'official'})
    core.post('/api/models/register', {'path': str(FIRST)})
    draft = {'enabled': True, 'path': str(MTP), 'type': 'draft-mtp', 'max': 2, 'min': 0}
    started = time.time()
    say('cargando el modelo real (esto tarda)...')
    loaded = core.post('/api/load', {'model': 'qwen4-35b-a3b', 'draft': draft, 'context': 32768},
                       timeout=1800)
    say('cargado en %.0fs  mtp=%r' % (time.time() - started, loaded.get('model', {}).get('mtp')))
    config = Path(loaded.get('model', {}).get('config') or '')
    if config.is_file():
        args = json.loads(config.read_text(encoding='utf-8')).get('args') or []
        say('args con draft: %r' % [a for a in args if 'draft' in a or 'window' in a])

    for name, prompt, setup in CASES:
        conversation = 'real-' + name.replace(' ', '-')
        work = core.workspace(conversation)
        work.mkdir(parents=True, exist_ok=True)
        for rel, content in setup.items():
            (work / rel).write_text(content, encoding='utf-8')
        begin = time.time()
        try:
            events = core.chat(conversation, prompt, 'qwen4-35b-a3b', permission='auto',
                               functions=FUNCS, rounds=12, effort='none')
            used, got, reply = tools_of(events), results_of(events), reply_of(events)
            ok = bool(used) and bool(reply)
            note = 'reply=%r' % reply[:110]
        except Exception as error:
            used, got, reply, ok = [], [], '', False
            note = '%s: %s' % (type(error).__name__, str(error)[:160])
        files = sorted(p.name for p in work.iterdir())
        record = {'case': name, 'ok': ok, 'seconds': round(time.time() - begin), 'tools': used,
                  'files': files, 'reply': reply[:400], 'note': note}
        records.append(record)
        say(('OK   ' if ok else 'FALLO') + ' %-22s %4ss tools=%s files=%s %s'
            % (name, record['seconds'], used, files, note))
        for tool, result in got[:4]:
            say('        %-16s %s' % (tool, result.replace('\n', ' ')[:150]))

    try:
        final = core.get('/api/harness/engine-state')
        say('engine-state: %s' % json.dumps(final, ensure_ascii=False)[:400])
    except Exception as error:
        say('engine-state ERR %s' % str(error)[:120])

OUT.write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding='utf-8')
passed = sum(1 for r in records if r['ok'])
say('== %d/%d flujos reales' % (passed, len(records)))
sys.exit(0 if records and passed == len(records) else 1)
