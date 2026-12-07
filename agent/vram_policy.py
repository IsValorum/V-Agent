"""Politica de VRAM para el Strata Agent (tarjetas pequenas, 6 GB aqui).

Que hace y por que:

* El motor reparte la VRAM libre entre tres cosas: la cache de expertos, el KV y el
  buffer de paso (staging). Lo que se deja apartado para otros programas es
  `--vram-reserve-mib` (suelo duro 256 MiB: `src/poly/engine.cpp:1364`).
* **Strata usa toda la VRAM que puede**: la reserva queda siempre en el suelo del motor
  (256 MiB) y la cache de expertos se queda con el resto. Medido en este PC (RTX 4050 6 GB,
  Qwen3.6-35B-A3B APEX, `POST /v1/vram` en caliente): reserva 256 -> 1567 expertos en cache
  (1889 MiB) | 512 -> 1354 (1633) | 768 -> 1140 (1376); o sea ~1,205 MiB por experto y cada
  256 MiB de reserva cuestan ~212 expertos (-13,6%).
* Una reserva mayor solo se aplica si se fija a mano (`POST /api/vram`): se conserva mientras
  el modelo siga cargado (ni el turno siguiente ni la liberacion en reposo la bajan) y la
  siguiente carga vuelve al suelo. Con un contexto muy largo la KV crece en piezas de 4096
  filas (46,6 MiB con q8_0) y el motor puede quedarse sin sitio para los grafos de CUDA
  (`cudaGraphInstantiate: out of memory` con 128K y reserva 256, `docs/Q8_KV.md:110-119`):
  ese es el caso para subirla a mano.
* `--stage-mib 1024` fija el buffer de paso para siempre y apaga `--stage-read-mib`
  (`src/poly/engine.hpp:66-74`: con el default de 128 vale 2048). Sin la flag, el staging
  vale 128 MiB y solo se presta del cache mientras se lee un prompt, que es lo que midio
  +268 expertos residentes (`docs/BACKENDS.md:2026-2029`). Por eso la politica lo quita.

Nada de esto toca los ficheros del modelo ni las demas opciones del config.
"""
from __future__ import annotations

import json
import threading
import urllib.request

# MiB de VRAM que el motor deja libres: su suelo (el motor refuses menos).
FLOOR_MIB = 256
# A reserve set by hand (POST /api/vram) for the model now loaded; None = the floor.
_MANUAL_MIB = None


def set_manual(reserve_mib):
    """Keep `reserve_mib` while this model stays loaded (None: back to the floor).  Without it the next turn and
    the idle release would take a hand-set reserve straight back down to the floor."""
    global _MANUAL_MIB
    _MANUAL_MIB = None if reserve_mib is None else max(FLOOR_MIB, int(reserve_mib))


def wanted_mib() -> int:
    """The reserve the engine should keep now: the one set by hand, or the engine's floor."""
    return _MANUAL_MIB if _MANUAL_MIB is not None else FLOOR_MIB
KV_BYTES_PER_TOKEN = {"q8_0": 11968, "fp16": 22528, "fp8": 11264, "q4_0": 6400, "int8": 11264, "int8k": 11552}
KV_CHUNK_ROWS = 4096                     # cover() crece de 4096 en 4096 filas + 1024 por delante

DROP_ARGS = ("--stage-mib", "--stage-read-mib")     # se deja el default del motor (128 + 2048)


def kv_mib(tokens: int, kv: str = "q8_0") -> float:
    """Lo que vale ese contexto en la KV cache (aproximado, el formato por defecto q8_0)."""
    return tokens * KV_BYTES_PER_TOKEN.get(kv, KV_BYTES_PER_TOKEN["fp16"]) / (2 ** 20)


def reserve_for(tokens: int, kv: str = "q8_0") -> int:
    """The VRAM the engine keeps back: its own floor, always.

    Strata is to use every MiB the card has: the expert cache gets what a "reserve for the context that might
    come" policy used to keep (up to 768 MiB here).  The floor is the engine's (256 MiB,
    `src/poly/engine.cpp:1364`): a smaller value is refused.  A very long context can then find no room for its
    CUDA graphs (seen at 128K with 256 MiB in `docs/Q8_KV.md`); `POST /api/vram` raises the reserve of the running
    engine for as long as it stays up.
    """
    return FLOOR_MIB


def argument_value(args: list, flag: str):
    """The value `flag` has in `args`, or None when it is not there."""
    return args[args.index(flag) + 1] if flag in args[:-1] else None


def set_reserve(args: list, reserve: int) -> list:
    """`args` with `--vram-reserve-mib` set to `reserve`; nothing else in the list is touched."""
    out, skip = [], False
    for a in args:
        if skip:
            skip = False
            continue
        if a == '--vram-reserve-mib':
            skip = True
            continue
        out.append(a)
    return out + ['--vram-reserve-mib', str(int(reserve))]


def plan(max_context: int, kv: str = "q8_0", current_reserve: int | None = None) -> dict:
    """Los argumentos que la politica quiere para ese contexto, y por que.

    `current_reserve` (la reserva que ya tenia el config) ya no manda: Strata usa toda la VRAM que puede, y una
    reserva mayor solo se sostiene mientras el motor esta en marcha (`POST /api/vram`); la siguiente carga la
    vuelve al suelo.
    """
    reserve = reserve_for(max_context, kv)
    return {
        "max_context": max_context,
        "kv": kv,
        "vram_reserve_mib": reserve,
        "kv_total_mib": round(kv_mib(max_context, kv), 1),
        "drop": list(DROP_ARGS),
        "note": ("Strata usa toda la VRAM que puede: la reserva queda en el suelo del motor (%d MiB) y el "
                 "staging vuelve a su default (128 MiB fijos + 2048 MiB prestados mientras se lee)" % reserve),
    }


def apply_to_args(args: list, p: dict) -> list:
    """Reescribe la lista de argumentos del motor con el plan; no toca lo demas."""
    out = []
    skip = False
    for a in args:
        if skip:
            skip = False
            continue
        if a in DROP_ARGS or a == "--vram-reserve-mib" or a == "--max-context":
            skip = True                                   # su valor va detras
            continue
        out.append(a)
    out += ["--max-context", str(p["max_context"]), "--vram-reserve-mib", str(p["vram_reserve_mib"])]
    return out


def _write_json_atomic(path: str, cfg: dict) -> None:
    from pathlib import Path
    target = Path(path)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(cfg, indent=1) + "\n", encoding="utf-8")
    tmp.replace(target)


def apply_to_config(path: str, p: dict) -> dict:
    """Aplica el plan a un `strata-*.json` y devuelve {antes, despues} para poder revertir."""
    with open(path, encoding="utf-8-sig") as h:
        cfg = json.load(h)
    before = list(cfg.get("args") or [])
    cfg["args"] = apply_to_args(before, p)
    _write_json_atomic(path, cfg)
    return {"config": path, "before": before, "after": cfg["args"]}


def restore_config(info: dict) -> None:
    with open(info["config"], encoding="utf-8-sig") as h:
        cfg = json.load(h)
    cfg["args"] = info["before"]
    _write_json_atomic(info["config"], cfg)


def resize(port: int, reserve_mib: int | None, timeout: float = 60.0) -> dict:
    """`POST /v1/vram` en el motor: recolma la cache de expertos sin reiniciar nada.

    None vuelve a la reserva con la que arranco. Devuelve las cifras del motor
    (expert_slots, expert_cache_mib, vram_free_mib). Nada si el motor esta escribiendo.
    """
    url = f"http://127.0.0.1:{port}/v1/vram"
    body = b"{}" if reserve_mib is None else json.dumps({"reserve_mib": int(reserve_mib)}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def current(port: int, timeout: float = 8.0) -> dict:
    """Lo que el motor dice tener ahora: reserva aplicada, expertos y VRAM libre.

    `/v1/status` solo trae el bloque `vram` cuando el motor ya contestó a un VRAM; por eso
    se prueba primero el status y, si no viene, `/metrics`, que siempre lleva `engine.vram`.
    """
    out = {}
    for path in ("/v1/status", "/metrics"):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
                st = json.load(r)
        except Exception:
            continue
        eng = st.get("engine") or {}
        v = st.get("vram") or eng.get("vram") or {}
        out["loaded"] = st.get("loaded", out.get("loaded"))
        ctx = (st.get("context") or {}).get("native") or eng.get("max_context")
        if ctx:
            out["context"] = ctx
        for k in ("reserve_mib", "expert_slots", "expert_slots_full", "expert_cache_mib", "vram_free_mib"):
            if v.get(k) is not None and out.get(k) is None:
                out[k] = v[k]
        if out.get("reserve_mib") is not None and out.get("context"):
            break
    return out



def auto_reserve(messages, max_context: int, used_tokens: int = 0, kv: str = "q8_0",
                 step_mib: int = 128) -> int:
    """The reserve for this turn: the engine's floor (see reserve_for), or the one set by hand."""
    return wanted_mib()


_IDLE_TIMER = None
_IDLE_LOCK = threading.Lock()


def keep_reserve():
    """A request is about to run: a pending idle release must not take the headroom away under it."""
    global _IDLE_TIMER
    with _IDLE_LOCK:
        if _IDLE_TIMER is not None:
            _IDLE_TIMER.cancel()
            _IDLE_TIMER = None


def release_when_idle(port: int, delay: float = 3.0):
    """Nothing is running: the headroom the engine keeps for a request (the KV growing and the CUDA graphs) is
    not needed while the model only waits, so it goes back to the expert cache and the next reply starts with a
    fuller cache.  The next turn asks for what it needs again (`tune`).  The delay keeps two quick turns from
    paying the 262 ms refill twice."""
    global _IDLE_TIMER
    with _IDLE_LOCK:
        if _IDLE_TIMER is not None:
            _IDLE_TIMER.cancel()
        _IDLE_TIMER = threading.Timer(delay, _release_now, args=(port,))
        _IDLE_TIMER.daemon = True
        _IDLE_TIMER.start()


def _release_now(port: int):
    global _IDLE_TIMER
    with _IDLE_LOCK:
        _IDLE_TIMER = None
    try:
        now = current(port)
        if now.get('loaded') and (now.get('reserve_mib') or 0) > wanted_mib():
            resize(port, wanted_mib())
    except Exception:
        pass          # the engine may be busy, stopped or restarting: the reserve simply stays as it is


def tune(port: int, messages, max_context: int, used_tokens: int = 0, kv: str = "q8_0",
         step_mib: int = 128) -> dict:
    """Aplica `auto_reserve` si merece la pena; devuelve que hizo (y que no)."""
    now = current(port)
    want = auto_reserve(messages, max_context, used_tokens, kv)
    have = now.get("reserve_mib")
    if have is None:
        # El motor solo cuenta su reserva despues de un VRAM: la primera vuelta la fija y
        # a partir de ahi ya hay con que comparar.
        try:
            out = resize(port, want)
        except Exception as e:
            return {"applied": False, "wanted": want, "why": str(e)[:120]}
        return {"applied": True, "from": None, "to": out.get("reserve_mib", want),
                "expert_slots": out.get("expert_slots"), "expert_slots_full": out.get("expert_slots_full")}
    if abs(want - have) < step_mib:
        return {"applied": False, "reserve_mib": have, "wanted": want, "why": "dentro de la histeresis"}
    try:
        out = resize(port, want)
    except Exception as e:
        return {"applied": False, "reserve_mib": have, "wanted": want, "why": str(e)[:120]}
    return {"applied": True, "from": have, "to": out.get("reserve_mib"),
            "expert_slots": out.get("expert_slots"), "expert_slots_full": out.get("expert_slots_full")}


# ---------------------------------------------------------------- de linea de comandos
#   python agent/vram_policy.py show                 que hay ahora y que haria la politica
#   python agent/vram_policy.py apply [techo]        aplica a TODOS los strata-*.json
#   python agent/vram_policy.py apply [techo] solo   aplica solo al config del modelo cargado
#   python agent/vram_policy.py revert               vuelve a los args guardados en el backup
# apply escribe agent/vram-policy-backup.json con los args de antes; sin ese fichero no toca nada.
if __name__ == "__main__":
    import glob
    import os
    import sys

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # repository root
    BACKUP = os.path.join(ROOT, "agent", "vram-policy-backup.json")
    what = (sys.argv[1] if len(sys.argv) > 1 else "show").lower()
    caps = sorted({int(a[a.index("--max-context") + 1]) for f in glob.glob(ROOT + "/strata-*.json")
                   for a in [json.load(open(f, encoding="utf-8")).get("args") or []] if "--max-context" in a})
    if what == "show":
        print("techos declarados en los configs:", caps)
        for t in (16384, 32768, 65536, 98304, 131072):
            print("  %7d tokens -> reserva %3d MiB, KV %6.0f MiB" % (t, reserve_for(t), kv_mib(t)))
        for f in sorted(glob.glob(ROOT + "/strata-*.json"))[:3]:
            a = json.load(open(f, encoding="utf-8")).get("args") or []
            print("  %s: %s" % (f.rsplit("\\", 1)[-1], " ".join(x for x in a if x.startswith("--"))[:150]))
        print("(la politica quita --stage-mib/--stage-read-mib y fija --vram-reserve-mib por techo)")
    elif what in ("apply", "revert"):
        files = sorted(glob.glob(ROOT + "/strata-*.json"))
        if what == "revert":
            saved = json.load(open(BACKUP, encoding="utf-8"))
            for path, args in saved.items():
                cfg = json.load(open(path, encoding="utf-8"))
                cfg["args"] = args
                json.dump(cfg, open(path, "w", encoding="utf-8"), indent=1)
            print("restoredos %d configs desde el backup" % len(saved))
        else:
            top = int(sys.argv[2]) if len(sys.argv) > 2 else 16384
            only = "solo" in sys.argv[3:]
            if only:
                files = files[:1]
            before = {f: (json.load(open(f, encoding="utf-8")).get("args") or []) for f in files}
            json.dump(before, open(BACKUP, "w", encoding="utf-8"), indent=1)
            for f in files:
                a = before[f]
                kv = a[a.index("--kv") + 1] if "--kv" in a else "q8_0"
                cap = int(a[a.index("--max-context") + 1]) if "--max-context" in a else top
                apply_to_config(f, plan(cap, kv))
            print("aplicado a %d configs (techo propio de cada uno; backup en %s); "
                  "hay que recargar cada modelo para que suelte el stage fijo"
                  % (len(files), BACKUP))
    else:
        print("uso: vram_policy.py [show | apply [techo] [solo] | revert]")


