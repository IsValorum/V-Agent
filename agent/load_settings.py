"""Validated per-model load controls. Probes help only; never starts inference.

Two llama.cpp modes:
  * automatic — llama.cpp's own --fit: GPU layers stay 'auto' so it can place layers and size the
    context to the free memory, keeping fit_target MiB free on the GPU (0 = engine default);
  * manual — --fit off and the user decides per layer: gpu_layers (-ngl; -1 = the engine-wide
    setting) and cpu_moe (--n-cpu-moe: layers whose MoE experts stay in RAM).
"""
from functools import lru_cache
import re,subprocess
DEFAULT={'auto':True,'parallel':1,'batch':0,'ubatch':0,'checkpoints':-1,'gpu_layers':-1,'cpu_moe':0,'fit_target':0}
# Context checkpoints per slot when set to Auto (-1):
# - llama.cpp keeps 8 in automatic mode (issue #2; pure attention models create none, hybrids keep ~63 MiB/slot
#   each vs 2 GiB with llama.cpp's own 32; in manual mode Auto leaves llama.cpp's own default).
# - Strata uses its own built-in default (probed from `strata-poly --help`, 6 in v0.2.20-poly.12), and V-Agent
#   omits `--prompt-cache` so the engine applies its real automatic value instead of forcing 1.
AUTO_CHECKPOINTS={'llama':8}
# Universal high-prefill defaults for llama.cpp --fit mode (works on Nvidia, AMD, Intel):
# - 256 MiB free VRAM margin (instead of llama.cpp's 1024 MiB default) keeps more layers on GPU.
# - 2048 batch/ubatch boosts MoE & dense prefill throughput (~+65% measured) while --fit accounts for the buffer.
# Users can override any of these individually in Personalizado while keeping Auto (--fit) enabled.
AUTO_FIT_TARGET_MIB=256
AUTO_BATCH_MAX=2048
AUTO_UBATCH_MAX=2048
LIMITS={'parallel':(0,32),'batch':(0,65536),'ubatch':(0,8192),'checkpoints':(-1,64),'gpu_layers':(-1,999),'cpu_moe':(0,999),'fit_target':(0,65536)}
def validate(value,previous=None):
    """The saved shape only: whole numbers and a yes/no.  Whether the engine takes a value (or a batch smaller than
    its microbatch) is its own answer when it starts; LIMITS is what the interface offers, not a rule."""
    if not isinstance(value,dict) or set(value)-DEFAULT.keys():raise ValueError('Ajustes de carga no válidos.')
    result={**DEFAULT,**(previous or {}),**value}
    if type(result['auto']) is not bool:raise ValueError('Modo automático no válido.')
    for key in LIMITS:
        if type(result[key]) is not int:raise ValueError('Valor de carga no válido: '+key)
    return result
@lru_cache(maxsize=16)
def _probe(path,size,mtime):
    try:
        r=subprocess.run([path,'--help'],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        text=r.stdout+r.stderr
        def default(flag,fallback):
            # Matches `(default: 2048)` (llama.cpp, including wrapped lines) and `(default 6;` / `(default 1024)` (Strata).
            m=re.search(re.escape(flag)+r'\b[^\n]*?(?:\n[^\n]*?)?\(default:?\s*(\d+)',text)
            return int(m[1]) if m else fallback
        has_prompt_cache='--prompt-cache' in text
        ckpt_default=default('--prompt-cache',6) if has_prompt_cache else default('--ctx-checkpoints',32)
        return {'checkpoints':('--ctx-checkpoints' in text) or has_prompt_cache,'checkpoints_default':ckpt_default,
                'prompt_batch':default('--prompt-batch',1024),'fit':'--fit ' in text,'fit_target':'--fit-target' in text,
                'cpu_moe':'--n-cpu-moe' in text,'batch':default('--batch-size',2048),'ubatch':default('--ubatch-size',512)}
    except (OSError,subprocess.TimeoutExpired):
        return {'checkpoints':False,'checkpoints_default':32,'prompt_batch':1024,'fit':False,'fit_target':False,'cpu_moe':False,'batch':2048,'ubatch':512}
def capabilities(exe):
    stat=exe.stat();return _probe(str(exe),stat.st_size,stat.st_mtime_ns)
def effective(value,caps=None,kind='llama'):
    v=validate(value or {});caps=caps or {}
    engine_default=caps.get('checkpoints_default',6 if kind=='strata' else 32)
    if v['auto']:
        # Automatic (--fit on) places layers automatically while honoring any explicit batch/ubatch/parallel/
        # checkpoints/fit_target the user customized. -1 checkpoints uses the automatic count.
        chosen=v['checkpoints'] if v['checkpoints']>=0 else AUTO_CHECKPOINTS.get(kind,engine_default)
        fit_margin=v['fit_target'] or (AUTO_FIT_TARGET_MIB if kind=='llama' and caps.get('fit_target') else 0)
        v={**v,'gpu_layers':-1,'cpu_moe':0,'checkpoints':chosen,'fit_target':fit_margin}
    elif v['checkpoints']<0:
        v={**v,'checkpoints':engine_default}
    v['parallel']=v['parallel'] or 1
    default_batch=AUTO_BATCH_MAX if (v['auto'] and kind=='llama' and caps.get('fit')) else caps.get('batch',2048)
    default_ubatch=AUTO_UBATCH_MAX if (v['auto'] and kind=='llama' and caps.get('fit')) else caps.get('ubatch',512)
    v['batch']=v['batch'] or default_batch
    v['ubatch']=min(v['ubatch'] or default_ubatch,v['batch'])
    return v
def gpu_layers(value,engine_layers):
    """The -ngl value llama.cpp gets: 'auto' in automatic mode so --fit can move layers."""
    saved=validate(value or {})
    if saved['auto']:return 'auto'
    return str(engine_layers) if saved['gpu_layers']<0 else str(saved['gpu_layers'])
def arguments(value,context,caps):
    saved=validate(value or {});v=effective(saved,caps)
    args=['--ctx-size',str(context*v['parallel']),'--parallel',str(v['parallel'])]
    if saved['auto'] and caps.get('fit'):
        batch_val=saved['batch'] if saved['batch'] else min(AUTO_BATCH_MAX,context)
        ubatch_val=saved['ubatch'] if saved['ubatch'] else min(AUTO_UBATCH_MAX,batch_val)
        if batch_val:args+=['--batch-size',str(batch_val)]
        if ubatch_val:args+=['--ubatch-size',str(ubatch_val)]
    else:
        if saved['batch']:args+=['--batch-size',str(saved['batch'])]
        if saved['ubatch']:args+=['--ubatch-size',str(saved['ubatch'])]
        if not saved['auto'] and saved['cpu_moe']:
            args+=['--n-cpu-moe',str(saved['cpu_moe'])]
    # Explicit count (>= 0) is always passed (an old build rejects it itself); Auto (-1) in automatic mode sets
    # llama's hybrid-safe count when supported, and in custom mode omits the flag so the engine uses its own default.
    if saved['checkpoints']>=0 or (saved['auto'] and caps.get('checkpoints')):
        args+=['--ctx-checkpoints',str(v['checkpoints'])]
    if caps.get('fit'):
        args+=['--fit','on' if saved['auto'] else 'off']
        if saved['auto'] and caps.get('fit_target'):
            fit_margin=saved['fit_target'] if saved['fit_target'] else AUTO_FIT_TARGET_MIB
            if fit_margin:args+=['--fit-target',str(fit_margin)]
    return args
