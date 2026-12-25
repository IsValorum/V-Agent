"""Repeticion corregida: enciende skills/memory/history y usa el perfil complete.

La ronda anterior marcaba como fallo lo que era configuracion de la prueba:
- functions.skills/memory/history no iban encendidas, y feature_flags las apaga.
- el perfil 'balanced' excluye las herramientas de escritorio (screen_capture...).
Aqui van como las enciende la interfaz, y se aisla el caso que devolvio 0 s sin respuesta.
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

LOG = ROOT / 'build' / 'flows4.log'
lines = []


def say(text):
    lines.append(text)
    print(text, flush=True)
    LOG.write_text('\n'.join(lines), encoding='utf-8')


FUNCS = {'files': True, 'shell': True, 'sys': True, 'search': True, 'web': True, 'date': True,
         'browser': True, 'console': True, 'hf': True, 'computer': True, 'autobrowser': True,
         'skills': True, 'memory': True, 'history': True}

CASES = [
    ('memoria guardar', 'Guarda en tu memoria permanente que el color favorito del usuario es el verde.',
     {}, ['memory__save', 'save']),
    ('memoria recordar', 'Que color favorito te dije que tengo? Buscalo en tu memoria.',
     {}, ['memory__search_sessions', 'search_sessions', 'save']),
    ('skills', 'Crea una skill llamada revisar-css que explique como revisar un archivo CSS.',
     {}, ['skills__save', 'skills__skill', 'save']),
    ('captura de pantalla', 'Haz una captura de pantalla y dime que ventanas hay abiertas.',
     {}, ['screen_capture', 'window_list', 'window']),
    ('hugging face', 'Consulta tu cuenta de Hugging Face y dime el nombre de usuario.',
     {}, ['hf_account', 'hf__hf_account']),
    ('cadena larga', 'Haz estas cosas en orden y ninguna otra: 1) crea una carpeta llamada cadena, '
                     '2) dentro escribe a.txt con la palabra UNO, 3) lee a.txt para confirmar, '
                     '4) crea b.txt con la palabra DOS, 5) lista la carpeta, 6) dime cuantos '
                     'archivos hay y que contiene cada uno.',
     {}, ['fs_manage', 'fs_write', 'fs_read', 'fs_list']),
]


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

    for name, prompt, setup, want in CASES:
        conversation = 'f4-' + name.replace(' ', '-')
        work = core.workspace(conversation)
        work.mkdir(parents=True, exist_ok=True)
        for rel, content in setup.items():
            (work / rel).write_text(content, encoding='utf-8')
        begin = time.time()
        raw = ''
        try:
            events = core.chat(conversation, prompt, 'qwen4-35b-a3b', permission='auto',
                               functions=FUNCS, rounds=18, effort='none', profile='complete')
            used, got, reply = tools_of(events), results_of(events), reply_of(events)
            raw = json.dumps([e.get('type') for e in events])
            hit = [w for w in want if w in used]
            ok = bool(hit) and bool(reply)
            note = 'reply=%r' % reply[:110]
        except Exception as error:
            used, got, reply, hit, ok = [], [], '', [], False
            note = '%s: %s' % (type(error).__name__, str(error)[:200])
        record = {'case': name, 'ok': ok, 'seconds': round(time.time() - begin), 'tools': used,
                  'wanted': want, 'hit': hit, 'reply': reply[:400], 'note': note, 'events': raw[:400]}
        records.append(record)
        say(('OK   ' if ok else 'FALLO') + ' %-20s %4ss pedidas=%s usadas=%s'
            % (name, record['seconds'], want, used))
        if not ok:
            say('        eventos=%s' % raw[:200])
        for tool, result in got[:4]:
            say('        %-18s %s' % (tool, result.replace('\n', ' ')[:140]))

(ROOT / 'build' / 'flows4.json').write_text(json.dumps(records, ensure_ascii=False, indent=1),
                                            encoding='utf-8')
passed = sum(1 for r in records if r['ok'])
say('== %d/%d' % (passed, len(records)))
