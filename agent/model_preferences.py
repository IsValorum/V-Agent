"""Per-model user settings, separate from creator sources and engine lifecycle."""
import copy
from functools import lru_cache
import json
import math
import re
import sys
from pathlib import Path
import threading
from ui_preferences import atomic_json

from runtime_paths import SETTINGS_ROOT,CONFIG_ROOT,SOURCE_ROOT
BASE = SETTINGS_ROOT
RANGES = {'temperature':(0,2),'top_p':(0,1),'top_k':(0,1000),'min_p':(0,1),
          'repetition_penalty':(.8,2),'presence_penalty':(-2,2),'frequency_penalty':(-2,2),
          'max_tokens':(0,262144),'seed':(0,2147483647)}

# Published sampling defaults per model family (official model cards; repetition_penalty stays 1.0).
FAMILY_SAMPLING = {
    'qwen4':    ('Qwen 4',   {'temperature': 1.0, 'top_p': 0.95, 'top_k': 20, 'min_p': 0.0, 'presence_penalty': 0.0, 'repetition_penalty': 1.0}),
    'qwen3':    ('Qwen 3',   {'temperature': 0.6, 'top_p': 0.95, 'top_k': 20, 'min_p': 0.0, 'repetition_penalty': 1.0}),
    'gemma':    ('Gemma',    {'temperature': 1.0, 'top_p': 0.95, 'top_k': 64, 'min_p': 0.0, 'repetition_penalty': 1.0}),
    'deepseek': ('DeepSeek', {'temperature': 0.6, 'top_p': 0.95, 'top_k': 0,  'min_p': 0.0, 'repetition_penalty': 1.0}),
    'glm':      ('GLM',      {'temperature': 1.0, 'top_p': 0.95, 'top_k': 0,  'min_p': 0.0, 'repetition_penalty': 1.0}),
    'lfm2':     ('LFM2',     {'temperature': 0.3, 'top_p': 0.95, 'top_k': 50, 'min_p': 0.15, 'repetition_penalty': 1.0}),
    'llama':    ('Llama',    {'temperature': 0.6, 'top_p': 0.9,  'top_k': 0,  'min_p': 0.0, 'repetition_penalty': 1.0}),
    'mistral':  ('Mistral',  {'temperature': 0.3, 'top_p': 0.95, 'top_k': 0,  'min_p': 0.0, 'repetition_penalty': 1.0}),
    'minimax':  ('MiniMax',  {'temperature': 1.0, 'top_p': 0.95, 'top_k': 40, 'min_p': 0.0, 'repetition_penalty': 1.0}),
}

_ARCH_FAMILY = {
    'qwen4exp': 'qwen4',
    'qwen3': 'qwen3', 'qwen3moe': 'qwen3', 'qwen3next': 'qwen3', 'qwen35': 'qwen3', 'qwen35moe': 'qwen3',
    'gemma4': 'gemma', 'gemma3': 'gemma',
    'deepseek': 'deepseek', 'deepseek2': 'deepseek', 'deepseek4': 'deepseek',
    'glm4': 'glm', 'glm4moe': 'glm', 'glm5-next': 'glm', 'glm5next': 'glm',
    'lfm2': 'lfm2', 'lfm2moe': 'lfm2',
    'minimax': 'minimax',
}

_NAME_FAMILIES = (
    (re.compile(r'\bqwen[\s._-]?4\b', re.I), 'qwen4'),
    (re.compile(r'\bqwen[\s._-]?3(?:\.\d+)?\b', re.I), 'qwen3'),
    (re.compile(r'\bgemma[\s._-]?[34]\b', re.I), 'gemma'),
    (re.compile(r'\bdeepseek\b', re.I), 'deepseek'),
    (re.compile(r'\bglm[\s._-]?[45]\b', re.I), 'glm'),
    (re.compile(r'\blfm[\s._-]?2(?:\.\d+)?\b', re.I), 'lfm2'),
    (re.compile(r'\b(?:mistral|ministral|devstral|codestral)\b', re.I), 'mistral'),
    (re.compile(r'\bminimax\b', re.I), 'minimax'),
    (re.compile(r'\bllama[\s._-]?[34]\b', re.I), 'llama'),
)


@lru_cache(maxsize=128)
def _gguf_family_hints(path_str, size, modified):
    tools_dir = str(SOURCE_ROOT / 'tools')
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    from gguf_reader import GGUFFile
    try:
        gguf = GGUFFile(path_str, skip_tokenizer=True)
        meta = gguf.metadata or {}
        return str(meta.get('general.architecture') or '').lower(), str(meta.get('general.name') or '')
    except Exception:
        return '', ''


def family_recommendation(model_id='', path=None, name=None):
    """Return creator-style sampling defaults for a recognised model family, or None."""
    arch, gguf_name = '', ''
    if path:
        try:
            resolved = Path(path).resolve()
            if resolved.is_file() and resolved.suffix.lower() == '.gguf':
                stat = resolved.stat()
                arch, gguf_name = _gguf_family_hints(str(resolved), stat.st_size, stat.st_mtime_ns)
        except OSError:
            pass
    family = _ARCH_FAMILY.get(arch)
    if not family:
        haystack = ' '.join(part for part in (gguf_name, name or '', str(model_id or '')) if part)
        for pattern, candidate in _NAME_FAMILIES:
            if pattern.search(haystack):
                family = candidate
                break
    if not family:
        return None
    title, sampling = FAMILY_SAMPLING[family]
    return {'sampling': dict(sampling), 'kind': 'family', 'label': f'Valores recomendados · {title}'}

class ModelPreferences:
    def __init__(self, path=BASE/'model-preferences.json'):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.load_error = None
        try:
            self.records = json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {}
            if not isinstance(self.records,dict) or any(not isinstance(value,dict) for value in self.records.values()):
                raise ValueError('Formato de preferencias no válido.')
        except (OSError,ValueError) as error:
            self.records = {}
            self.load_error = str(error)
        self._migrate_auto_checkpoints()
        # The user's copy is created on first start; before that (fresh clone, tests) use the bundled one.
        source = CONFIG_ROOT/'agent/creator-recommendations.json'
        if not source.is_file():source = SOURCE_ROOT/'agent/creator-recommendations.json'
        self.creators = json.loads(source.read_text(encoding='utf-8'))

    def _migrate_auto_checkpoints(self):
        # Earlier versions wrote checkpoints=1 into every automatic `load` block (Strata locked it at 1, llama
        # converted 1->8). Convert those legacy entries once to -1 (Auto) so users get the engine's real default
        # while still being able to pick an explicit 1 afterwards.
        # A file this version writes first (fresh install) is already in the new meaning: an explicit 1 the
        # user picks later must not be turned into Auto on the next start, so the marker is written then too.
        if self.load_error:
            return
        marker = self._checkpoints_marker()
        if marker.exists():
            return
        if not self.path.exists():
            self._mark_checkpoints_migrated()
            return
        changed = False
        for entry in self.records.values():
            load = entry.get('load') if isinstance(entry, dict) else None
            if isinstance(load, dict) and load.get('auto') is True and load.get('checkpoints') == 1:
                load['checkpoints'] = -1
                changed = True
        try:
            if changed:
                atomic_json(self.path, self.records)
        except OSError:
            return
        self._mark_checkpoints_migrated()

    def _checkpoints_marker(self):
        return self.path.with_name('.checkpoints-auto-v2')

    def _mark_checkpoints_migrated(self):
        marker = self._checkpoints_marker()
        try:
            if marker.parent.is_dir() and not marker.exists():
                marker.write_text('1\n', encoding='utf-8')
        except OSError:
            pass

    def load(self, model):
        with self.lock:
            return copy.deepcopy((self.records.get(model) or {}).get('load') or {})

    def get(self, model, baseline, path=None, name=None):
        with self.lock:
            creator = (self.creators.get(model)
                       or family_recommendation(model, path=path, name=name)
                       or {'sampling':{},'kind':'unpublished','label':'Sin recomendación pública verificada'})
            default = copy.deepcopy(baseline)
            default['sampling'].update(creator['sampling'])
            default['effort'] = creator.get('effort',default['effort'])
            # Existing explicit user preference: protect repeated code syntax.
            default['sampling']['repetition_penalty'] = 1.0
            saved = copy.deepcopy(self.records.get(model, {})) or self._from_other_engine(model)
            result = {**default, **saved, 'sampling':{**default['sampling'],**saved.get('sampling',{})}}
            return {**result, 'creator':copy.deepcopy(creator), 'saved':bool(saved), 'storage_warning':self.load_error}

    PORTABLE = ('sampling', 'effort', 'rounds', 'context', 'preserve_thinking')

    def _from_other_engine(self, model):
        """The same GGUF under another engine's name (llama--local-H, rust--local-H, rust--X / X):
        switching engine started it from the defaults, so the chosen context and sampling were lost.
        Only settings that mean the same on every engine are carried over."""
        base = str(model).split('--', 1)[1] if str(model).startswith(('llama--', 'rust--')) else str(model)
        for other, entry in self.records.items():
            if other == model or not entry:
                continue
            other_base = other.split('--', 1)[1] if other.startswith(('llama--', 'rust--')) else other
            if other_base == base:
                return {key: copy.deepcopy(entry[key]) for key in self.PORTABLE if key in entry}
        return {}

    def save(self, model, settings):
        if not isinstance(settings,dict):raise ValueError('Ajustes no válidos.')
        allowed = {'sampling','effort','rounds','context','kv','load','draft','engine','engine_profile','table','profiles','profile','preserve_thinking'}
        if set(settings)-allowed:raise ValueError('Ajuste desconocido.')
        with self.lock:
            entry = copy.deepcopy(self.records.get(model, {}))
            for key,value in settings.items():
                if key=='load':
                    from load_settings import validate
                    entry[key]=validate(value,entry.get(key))
                elif key=='engine':
                    # Every other option of the engine (Flash Attention, threads, RoPE, LoRA…), see engine_options.
                    from engine_options import validate
                    entry[key]=validate(value,entry.get(key))
                elif key=='engine_profile':
                    if not isinstance(value,str) or len(value)>64:raise ValueError('Perfil de motor no válido.')
                    entry[key]=value
                elif key=='draft':
                    from draft_models import validate
                    entry[key]=validate(value,entry.get(key))
                elif key=='table':
                    # The per-layer n-gram table to load this model with ('' = the one it came with): a path, and
                    # whether the engine takes it is its own answer at load.
                    if not isinstance(value,str) or len(value)>1024:raise ValueError('Ruta de tabla no válida.')
                    entry[key] = value
                elif key=='profiles':
                    # Named sets of shards to load this model with: [{'name', 'parts': [paths]}].  The files may
                    # have any name and live in any folder; nothing is copied (see engram.apply_parts).
                    if not isinstance(value,list) or len(value)>24:raise ValueError('Perfiles no válidos.')
                    clean=[]
                    for item in value:
                        if not isinstance(item,dict) or set(item)-{'name','parts'}:raise ValueError('Perfil no válido.')
                        name=str(item.get('name') or '').strip()[:60]
                        parts=item.get('parts') or []
                        if not name or not isinstance(parts,list) or len(parts)>16 or any(not isinstance(p,str) or len(p)>1024 for p in parts):
                            raise ValueError('Perfil no válido.')
                        clean.append({'name':name,'parts':[p for p in parts]})
                    entry[key]=clean
                elif key=='profile':
                    # The profile to load with ('' = the shards the model came with).
                    if not isinstance(value,str) or len(value)>60:raise ValueError('Perfil no válido.')
                    entry[key]=value
                elif key=='sampling':
                    # The shape only: the ranges of RANGES are what the sliders offer, and a value outside them is
                    # the engine's own answer (its error, or its own clamp), not a refusal here.
                    if not isinstance(value,dict) or set(value)-RANGES.keys():raise ValueError('Muestreo no válido.')
                    for name,number in value.items():
                        if isinstance(number,bool) or not isinstance(number,(int,float)) or not math.isfinite(number):raise ValueError('Valor no válido: '+name)
                        if name in ('top_k','seed','max_tokens') and int(number)!=number:raise ValueError('Valor entero requerido: '+name)
                    entry[key] = {**entry.get(key,{}),**value}
                elif key=='kv':
                    # Any format name an engine lists (formats of newer engine builds too); whether this engine and
                    # model take it is the engine's own answer at load.
                    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_.\-]{1,24}',value):raise ValueError('Formato KV no válido.')
                    entry[key] = value
                elif key=='effort':
                    # Any name a model's template gives its levels (thinking_policy.LEVEL), not a fixed list.
                    if not isinstance(value,str) or not re.match(r'^[A-Za-z][\w.-]{0,31}$',value):raise ValueError('Razonamiento no válido.')
                    entry[key] = value
                elif key=='preserve_thinking':
                    if type(value) is not bool:raise ValueError('Conservar razonamiento no válido.')
                    entry[key] = value
                elif key=='context':
                    # A whole number of tokens; how many this model and engine take is checked where it is applied
                    # (context_limits: the model's own context_length) and by the engine itself.
                    if type(value) is not int or value<1:raise ValueError('Contexto no válido.')
                    entry[key] = value
                else:
                    # The agent's own tool rounds: not an engine setting.
                    low,high = (2,100)
                    if type(value) is not int or not low<=value<=high:raise ValueError('Valor fuera de rango: '+key)
                    entry[key] = value
            records = {**self.records,model:entry}
            if self.load_error and self.path.exists():
                backup = self.path.with_suffix('.invalid.json')
                if not backup.exists():backup.write_bytes(self.path.read_bytes())
            atomic_json(self.path,records)
            self._mark_checkpoints_migrated()
            self.records = records
            self.load_error = None
            return copy.deepcopy(entry)

STORE = ModelPreferences()
