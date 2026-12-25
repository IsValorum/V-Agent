"""Mas herramientas en flujos reales con el modelo real.

Consola persistente, navegador real, busqueda + archivo, y un trabajo de varios pasos que
encadena herramientas. Se ejecuta contra el motor real, no contra dobles.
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

LOG = ROOT / 'build' / 'flows2.log'
lines = []


def say(text):
    lines.append(text)
    print(text, flush=True)
    LOG.write_text('\n'.join(lines), encoding='utf-8')


FUNCS = {'files': True, 'shell': True, 'sys': True, 'search': True, 'web': True, 'date': True,
         'browser': True, 'console': True, 'hf': True, 'autobrowser': True}

CASES = [
    ('consola persistente', 'Abre una consola, ejecuta el comando echo PRIMERO, y despues en la '
                            'misma consola ejecuta echo SEGUNDO. Dime las dos salidas.', {}),
    ('navegador real', 'Abre con el navegador la pagina https://example.com y dime el titulo exacto '
                       'que muestra.', {}),
    ('buscar y guardar', 'Busca en la web la altura del Everest y guarda el dato en everest.txt con '
                         'una frase.', {}),
    ('flujo de varios pasos', 'Crea una carpeta llamada proyecto, dentro crea datos.txt con los '
                              'numeros 1 2 3, y despues dime cuantos numeros hay.', {}),
]


def tools_of(events):
    return [str(e.get('name') or '').split('__')[-1] for e in events if e.get('type') == 'tool']


def results_of(events):
    return [(str(e.get('name') or '').split('__')[-1], str(e.get('result') or '')[:220])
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

    for name, prompt, setup in CASES:
        conversation = 'f2-' + name.replace(' ', '-')
        work = core.workspace(conversation)
        work.mkdir(parents=True, exist_ok=True)
        for rel, content in setup.items():
            (work / rel).write_text(content, encoding='utf-8')
        begin = time.time()
        try:
            events = core.chat(conversation, prompt, 'qwen4-35b-a3b', permission='auto',
                               functions=FUNCS, rounds=14, effort='none')
            used, got, reply = tools_of(events), results_of(events), reply_of(events)
            ok = bool(used) and bool(reply)
            note = 'reply=%r' % reply[:120]
        except Exception as error:
            used, got, reply, ok = [], [], '', False
            note = '%s: %s' % (type(error).__name__, str(error)[:160])
        files = sorted(p.name for p in work.iterdir())
        records.append({'case': name, 'ok': ok, 'seconds': round(time.time() - begin),
                        'tools': used, 'files': files, 'reply': reply[:500], 'note': note})
        say(('OK   ' if ok else 'FALLO') + ' %-24s %4ss tools=%s files=%s'
            % (name, records[-1]['seconds'], used, files))
        for tool, result in got[:5]:
            say('        %-16s %s' % (tool, result.replace('\n', ' ')[:150]))

(ROOT / 'build' / 'flows2.json').write_text(json.dumps(records, ensure_ascii=False, indent=1),
                                            encoding='utf-8')
passed = sum(1 for r in records if r['ok'])
say('== %d/%d' % (passed, len(records)))
