"""Conservative pre-load memory estimates from GGUF headers, without reading weights."""
import math,subprocess,time,threading
from pathlib import Path
from gguf_catalog import inspect
from load_settings import effective
GIB=2**30
_hardware=(0,{})
_hardware_pids=()
_idle_gpu_used=None
_hw_lock=threading.Lock()
def invalidate_hardware_cache():
    global _hardware,_hardware_pids
    with _hw_lock:_hardware=(0,{});_hardware_pids=()
def _pid_vram(engine_pids):
    pids={int(p) for p in (engine_pids or ()) if p}
    if not pids:return 0,False
    try:r=subprocess.run(['nvidia-smi','--query-compute-apps=pid,used_gpu_memory','--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=2,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    except (OSError,subprocess.TimeoutExpired):return 0,False
    total=0;matched=False
    for line in r.stdout.splitlines():
        parts=[part.strip() for part in line.split(',')]
        if len(parts)<2:continue
        try:pid=int(parts[0])
        except ValueError:continue
        if pid not in pids:continue
        try:total+=int(parts[1])*2**20;matched=True
        except ValueError:pass
    return total,matched
def hardware(reclaimable_bytes=0,engine_pids=None,force=False):
    global _hardware,_hardware_pids,_idle_gpu_used
    pid_sig=tuple(sorted({int(p) for p in (engine_pids or ()) if p}))
    with _hw_lock:
        if not force and pid_sig==_hardware_pids and time.monotonic()-_hardware[0]<5 and _hardware[1]:
            base=dict(_hardware[1])
        else:
            import psutil
            ram=psutil.virtual_memory();base={'ram_available':ram.available,'ram_total':ram.total,'gpu_available':None,'gpu_total':None}
            try:
                r=subprocess.run(['nvidia-smi','--query-gpu=memory.free,memory.total','--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=2,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                parts=r.stdout.splitlines()[0].split(',');base.update(gpu_available=int(parts[0])*2**20,gpu_total=int(parts[1])*2**20)
            except (OSError,ValueError,IndexError,subprocess.TimeoutExpired):pass
            if base.get('gpu_available') is not None:
                # What is usable is the card's physically free VRAM (nvidia-smi), not Windows' WDDM budget: measured on
                # a 6 GiB RTX 4050 that draws no desktop, memory past the 5152 MiB budget ran at full VRAM speed (190
                # GB/s held for 2 minutes under load) up to 5824 MiB. The budget is kept as information only: an engine
                # that sizes itself from cudaMemGetInfo is capped by it (PolyStrata issue #579).
                try:
                    import hardware_stats
                    budget=hardware_stats.gpu_budget_bytes()
                except Exception:
                    budget=None
                if budget:base['gpu_budget']=budget
            pid_vram,pid_matched=_pid_vram(pid_sig) if base.get('gpu_total') is not None else (0,False)
            base['_pid_vram']=pid_vram;base['_pid_matched']=pid_matched
            if base.get('gpu_available') is not None and base.get('gpu_total') is not None and not pid_sig and not reclaimable_bytes:
                _idle_gpu_used=max(0,base['gpu_total']-base['gpu_available'])
            _hardware=(time.monotonic(),base);_hardware_pids=pid_sig
    result={k:v for k,v in base.items() if not k.startswith('_')}
    gpu_avail=result.get('gpu_available');gpu_total=result.get('gpu_total')
    reclaim=0
    if gpu_avail is not None and gpu_total is not None and (pid_sig or reclaimable_bytes):
        used_now=max(0,gpu_total-gpu_avail)
        delta=max(0,used_now-_idle_gpu_used) if _idle_gpu_used is not None else 0
        if base.get('_pid_matched') and base.get('_pid_vram',0)>0:reclaim=min(used_now,base['_pid_vram'])
        else:reclaim=min(used_now,max(delta,int(reclaimable_bytes or 0)))
        result['gpu_effective_available']=min(gpu_total,gpu_avail+reclaim)
    else:
        result['gpu_effective_available']=gpu_avail
    result['gpu_reclaimable']=reclaim
    return result

# Bytes per value of K and V. Strata Rust's q2 and turbo* are its USAGE.md shares of f16 (q2 19%, turbo4 28%); turbo3
# and turbo2 are estimates from their bit widths, and turbo4-3 style names are K in the first type, V in the second.
_KV_BPE={'fp16':(2,2),'f16':(2,2),'bf16':(2,2),'f32':(4,4),'fp8':(1,1),'f8_e4m3':(1,1),'fp4':(0.5,0.5),'nvfp4':(9/16,9/16),'q2':(0.38,0.38),'turbo4':(0.56,0.56),'turbo3':(0.44,0.44),'turbo2':(0.31,0.31),'turbo4-3':(0.56,0.44),'turbo4-2':(0.56,0.31),'turbo3-2':(0.44,0.31),'q8_0':(34/32,34/32),'q5_1':(24/32,24/32),'q5_0':(22/32,22/32),'q4_1':(20/32,20/32),'q4_0':(18/32,18/32),'iq4_nl':(18/32,18/32),'int8':(1,1),'int8k':(1,2),'k8v4':(1,18/32)}

def _meta_num(meta,arch,key,default=0):
    val=meta.get(arch+'.'+key,default)
    return val if isinstance(val,(int,float)) and not isinstance(val,bool) else default

def _layer_kv_heads(meta,arch,layers,kvheads,interval):
    recurrent=meta.get(arch+'.attention.recurrent_layers')
    if isinstance(kvheads,list):
        return [float(h) if isinstance(h,(int,float)) and not isinstance(h,bool) and h>0 else 0.0 for h in kvheads[:layers]]+[0.0]*max(0,layers-len(kvheads))
    h=float(kvheads)
    if h<=0:return [0.0]*layers
    if isinstance(recurrent,list) and len(recurrent)>=layers:
        return [0.0 if recurrent[i] else h for i in range(layers)]
    if interval>0:
        if layers<interval:return [h]+[0.0]*(layers-1)
        return [h if (i+1)%interval==0 else 0.0 for i in range(layers)]
    return [h]*layers

def _swa_layer_mask(meta,arch,layers,layer_heads,window):
    if window<=0:return [False]*layers
    pattern=meta.get(arch+'.attention.sliding_window_pattern')
    if isinstance(pattern,list) and pattern:
        return [bool(pattern[i%len(pattern)]) for i in range(layers)]
    pos=[h for h in layer_heads if h>0]
    if len(set(pos))>1:
        low=min(pos)
        return [h>low for h in layer_heads]
    if arch.startswith(('gemma4','gemma3')):
        return [(i+1)%6!=0 for i in range(layers)]
    if arch.startswith('gemma2'):
        return [i%2==0 for i in range(layers)]
    return [True]*layers

def _recurrent_floats(meta,arch,embed,heads):
    inner=_meta_num(meta,arch,'ssm.inner_size');size=_meta_num(meta,arch,'ssm.state_size')
    groups=_meta_num(meta,arch,'ssm.group_count');kernel=_meta_num(meta,arch,'ssm.conv_kernel')
    if inner and size:
        return inner*size+max(0,kernel-1)*(inner+2*groups*size)
    kda=_meta_num(meta,arch,'kda.head_dim')
    if kda and heads:
        return heads*kda*kda+3*max(0,kernel-1)*heads*kda
    l_cache=int(_meta_num(meta,arch,'shortconv.l_cache'))
    if l_cache>1 and embed:
        return (l_cache-1)*embed
    return 0

def estimate_facts(facts,context,kv,settings,kind='llama',gpu_layers='auto',caps=None):
    m=facts['metadata'];a=str(m.get('general.architecture',''));v=effective(settings,caps,'llama' if kind=='llama' else 'strata');slots=v['parallel'] if kind=='llama' else 1
    def num(key,default=0):return _meta_num(m,a,key,default)
    layers=int(num('block_count'));embed=int(num('embedding_length'));heads=num('attention.head_count');kvheads=m.get(a+'.attention.head_count_kv',heads)
    lora=num('attention.kv_lora_rank');rope=num('rope.dimension_count')
    kd=num('attention.key_length') or num('attention.key_length_mla') or ((lora+rope) if lora else (embed/heads if heads else 0))
    vd=num('attention.value_length') or num('attention.value_length_mla') or kd
    kd_swa=num('attention.key_length_swa') or kd;vd_swa=num('attention.value_length_swa') or num('attention.key_length_swa') or vd
    kbpe,vbpe=_KV_BPE.get(kv,(2,2))
    per_layer_rec=_recurrent_floats(m,a,embed,heads)
    kv_defined=(a+'.attention.head_count_kv' in m) or bool(heads)
    interval=int(num('full_attention_interval'))
    layer_heads=_layer_kv_heads(m,a,layers,kvheads,interval) if (layers and kv_defined) else [0.0]*layers
    has_attn=any(h>0 for h in layer_heads)
    notes=[];cache=None;state=0;live_state=0
    if layers and ((has_attn and kd and vd) or (not has_attn and per_layer_rec>0)):
        shared_kv=max(0,int(num('attention.shared_kv_layers')))
        kv_limit=max(0,layers-shared_kv)
        window=max(0,int(num('attention.sliding_window')))
        swa_mask=_swa_layer_mask(m,a,layers,layer_heads,window)
        full_cells=math.ceil(context/256)*256
        swa_cells=min(full_cells,math.ceil((window+v['batch'])/256)*256) if window else full_cells
        used_swa=False;per_slot_bytes=0
        for i in range(kv_limit):
            h=layer_heads[i]
            if h<=0:continue
            if swa_mask[i]:
                per_slot_bytes+=swa_cells*h*(kd_swa*kbpe+vd_swa*vbpe);used_swa=True
            else:
                per_slot_bytes+=full_cells*h*(kd*kbpe+vd*vbpe)
        cache=slots*per_slot_bytes
        rec_list=m.get(a+'.attention.recurrent_layers')
        if isinstance(rec_list,list) and len(rec_list)>=layers:
            recurrent=sum(1 for flag in rec_list[:layers] if flag)
        elif layer_heads:
            recurrent=sum(1 for h in layer_heads if h<=0)
        else:
            recurrent=layers
        if recurrent>0 and (has_attn or interval>0):
            notes.append('Arquitectura híbrida: KV solo para las capas de atención completa.')
        if recurrent>0 and per_layer_rec>0:
            # The live state sits next to the KV cache; each context checkpoint is a copy kept in host RAM.
            live_state=recurrent*per_layer_rec*4*slots;state=live_state*(1+v['checkpoints'])
        if used_swa:notes.append('Caché SWA acotada a la ventana deslizante del modelo.')
    else:notes.append('No hay metadatos suficientes para estimar la caché KV.')
    split=facts.get('split') or {}
    # The other parts of a split model hold more weights: their MoE experts and the rest count like the first part's
    # (before, all of it was dense, so the experts --n-cpu-moe or Strata keep in RAM were counted as VRAM).
    other=int(split.get('other_bytes') or 0);other_experts=min(other,int(split.get('other_expert_bytes') or 0))
    facts={**facts,'dense_bytes':int(facts.get('dense_bytes',0))+other-other_experts,'expert_bytes':int(facts.get('expert_bytes',0))+other_experts}
    weights=int(facts['dense_bytes']+facts['expert_bytes'])
    # A table inside the model file (single-file Qwen4) is mapped and read on demand like a split one: not VRAM,
    # not resident RAM. Without this a model that runs on 6 GB of VRAM was marked as not fitting at all.
    main_table=min(int(split.get('main_table_bytes') or 0),int(facts.get('dense_bytes',0)))
    weights-=main_table
    buffers=max(96*2**20,96*2**20+v['ubatch']*max(embed,1024)*32+v['batch']*max(embed,1024)*4)
    ratio=1.0
    eff_gpu_layers=layers
    eff_cpu_moe=0
    if kind=='strata':
        buffers=max(buffers,int((caps or {}).get('prompt_batch',1024)*1.4*2**20))
        # Expert streaming differs fundamentally from all-weights-on-GPU llama.cpp.
        gpu_weights=max(0,int(facts.get('dense_bytes',weights))-main_table);notes.append('Strata mueve expertos entre RAM y VRAM; la caché de expertos añade consumo variable.')
    else:
        if str(gpu_layers)=='0':
            ratio=0.0;eff_gpu_layers=0
        elif str(gpu_layers).isdigit():
            eff_gpu_layers=min(layers,max(0,int(gpu_layers))) if layers else int(gpu_layers)
            ratio=min(1.0,max(0.0,int(gpu_layers))/max(1,layers))
        else:
            ratio=1.0;eff_gpu_layers=layers
        dense_w=max(0,weights-int(facts.get('expert_bytes') or 0))
        exp_w=min(weights,int(facts.get('expert_bytes') or 0))
        moe=0 if v['auto'] else v.get('cpu_moe',0)
        if moe and layers and exp_w:
            # --n-cpu-moe keeps the experts of the first N layers in RAM without affecting dense GPU weights.
            eff_cpu_moe=min(layers,max(0,int(moe)))
            exp_gpu_ratio=max(0.0,ratio-min(1.0,eff_cpu_moe/layers))
            gpu_weights=dense_w*ratio+exp_w*exp_gpu_ratio
            notes.append('Parte de los expertos MoE se queda en la RAM (--n-cpu-moe).')
        else:
            gpu_weights=weights*ratio
    cpu=str(gpu_layers)=='0';total=None if cache is None else weights+cache+state+buffers
    if total is None:
        gpu=None;ram=None
    elif cpu:
        gpu=0;ram=total
    elif kind=='llama' and ratio<1.0:
        gpu_cache=cache*ratio
        gpu_live=live_state*ratio
        gpu_buf=buffers*max(0.25,ratio)
        gpu=gpu_weights+gpu_cache+gpu_live+gpu_buf
        ram=max(0,total-gpu)
    else:
        gpu=gpu_weights+cache+live_state+buffers
        ram=max(0,total-gpu)
    if split.get('missing'):
        notes.append('Faltan partes del modelo: '+', '.join(split['missing']));total=None;gpu=None;ram=None
    elif split.get('table_bytes'):
        # Qwen4's n-gram table: mapped and read on demand, so it is neither VRAM nor resident RAM.
        notes.append('La tabla n-gram (%.1f GB) se lee del disco bajo demanda y no ocupa VRAM.' % (split['table_bytes']/2**30))  # same unit as every other size in the panel
    elif m.get('split.count',1)>1:notes.append('Archivo GGUF dividido: pesos sumados de todas las partes.')
    notes.append('Buffers aproximados; visión, draft, controladores y asignaciones temporales pueden añadir memoria.')
    return {'estimated':True,'weights':weights,'kv':cache,'recurrent':state,'buffers':buffers,'total':total,'gpu_full_offload':gpu,'gpu_bytes':gpu,'ram_bytes':ram,'cpu_weights':weights-gpu_weights,'gpu_layers_effective':eff_gpu_layers,'cpu_moe_effective':eff_cpu_moe,'context_per_slot':context,'slots':slots,'kv_type':kv,'effective':v,'notes':notes,'architecture':a,
            'block_count':layers,'moe':bool(facts.get('expert_bytes')),'table_bytes':split.get('table_bytes',0)}

def estimate(model,context,kv,settings,kind,layers,caps=None,*,reclaimable_bytes=0,engine_pids=None):
    from engram import describe
    facts={**inspect(Path(model['path'])),'split':describe(model['path'])}
    result=estimate_facts(facts,context,kv,settings,kind,layers,caps)
    result['hardware']=hardware(reclaimable_bytes=reclaimable_bytes,engine_pids=engine_pids) if (reclaimable_bytes or engine_pids) else hardware()
    return result
