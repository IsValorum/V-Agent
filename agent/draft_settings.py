"""Per-model MTP capabilities and persisted engine arguments."""
from functools import lru_cache
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from model_import import _atomic_json


_DRAFT_HINTS = ("mtp", "dspark", "dflash", "draft", "assistant")


@lru_cache(maxsize=128)
def _header(path, size, modified):
    from gguf_catalog import inspect
    info = inspect(path)
    meta = info['metadata']
    arch = meta.get("general.architecture")
    embd = meta.get(str(arch) + ".embedding_length")
    return {
        "path": path,
        "head": info['head'],
        "arch": arch,
        "embedding": embd,
        "pre": meta.get("tokenizer.ggml.pre"),
        "markov_rank": meta.get(str(arch) + ".dspark.markov_rank"),
        "blocks": meta.get(str(arch) + ".block_count"),
        "types": list((info.get("types") or {}).keys()),
        "signature": (arch, embd, meta.get(str(arch) + ".expert_count")),
    }


def safetensors_drafter(path):
    """A DFlash2 drafter in safetensors (Qwen4's, as RadixArk publishes it): a folder with config.json (it has a
    dflash_config) and the weights, or one of its .safetensors files.  PolyStrata takes it in --draft-model and
    converts it at load.  None when `path` is not one (used to find and name them; what loads is the engine's
    call)."""
    try:
        given = Path(path).resolve()
        folder = given if given.is_dir() else given.parent if given.suffix.lower() == ".safetensors" else None
        if folder is None:
            return None
        cfg = json.loads((folder / "config.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RuntimeError):
        return None
    dflash = cfg.get("dflash_config") if isinstance(cfg, dict) else None
    if not isinstance(dflash, dict):
        return None
    weights = sorted(folder.glob("*.safetensors")) if given.is_dir() else [given]
    if not weights or not all(w.is_file() for w in weights):
        return None
    # The folder is what the engine was checked with; a lone file of another name is passed as it is.
    source = folder if given.is_dir() or (folder / "model.safetensors").is_file() else given
    layers = dflash.get("target_layer_ids") or []
    return {"path": str(source), "name": folder.name, "embedding": cfg.get("hidden_size"),
            "layers": [int(x) for x in layers if isinstance(x, int)]}


def dmtp_drafter(path):
    """A Qwen4 DMTP cascade drafter (dflash_config.mtp_t1_residual) uses --dmtp, not --draft-model."""
    drafter = safetensors_drafter(path)
    if not drafter:
        return None
    try:
        cfg = json.loads((Path(drafter["path"]) / "config.json").read_text(encoding="utf-8-sig"))
        dflash = cfg.get("dflash_config") if isinstance(cfg, dict) else None
    except (OSError, ValueError, RuntimeError):
        return None
    if not isinstance(dflash, dict) or dflash.get("mtp_t1_residual") is not True:
        return None
    return drafter


def _drafter_candidates(weight):
    """Safetensors drafters in the model's folder, its subfolders and the folders beside it named for DFlash."""
    folders = []
    try:
        folders += [p for p in weight.parent.iterdir() if p.is_dir()]
        folders += [p for p in weight.parent.parent.iterdir() if p.is_dir() and "dflash" in p.name.lower()
                    and p != weight.parent]
    except OSError:
        pass
    return [f for f in folders[:200] if (f / "config.json").is_file()]


def header(path):
    path = Path(path).resolve()
    stat = path.stat()
    return _header(str(path), stat.st_size, stat.st_mtime_ns)


def argument(args, flag, default=None):
    return args[args.index(flag) + 1] if flag in args[:-1] else default


def describe(config_path):
    try:
        cfg = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {"integrated": False, "source": "", "tokens": 0, "files": [], "available": False}
    args = cfg.get("args") or []
    weight = Path(argument(args, "--model", ""))
    if not weight.is_absolute():
        weight = Path(cfg.get("cwd") or Path(config_path).parent) / weight
    try:
        main = header(weight)
    except (OSError, ValueError, EOFError, KeyError):
        return {"integrated": False, "source": "", "tokens": 0, "files": [], "available": False}
    external = argument(args, "--draft-model", "")
    dmtp_external = argument(args, "--dmtp", "")
    source = dmtp_external or external or ("integrated" if main["head"] else "")
    files = []
    seen = set()
    drafter_folders = _drafter_candidates(weight)
    if external:
        drafter_folders.append(Path(external))
    if dmtp_external:
        drafter_folders.append(Path(dmtp_external))
    for folder in drafter_folders:
        dmtp = dmtp_drafter(folder)
        drafter = dmtp or safetensors_drafter(folder)
        if drafter and drafter["path"].lower() not in seen:
            seen.add(drafter["path"].lower())
            files.append({"path": drafter["path"],
                          "name": drafter["name"] + (" (DMTP)" if dmtp else " (DFlash2)")})
    weight_resolved = str(weight.resolve()).lower()
    candidates = [
        p for p in weight.parent.glob("*.gguf")
        if str(p.resolve()).lower() != weight_resolved and any(h in p.name.lower() for h in _DRAFT_HINTS)
    ]
    if external and not safetensors_drafter(external):
        if Path(external).suffix.lower() == ".gguf":
            candidates.append(Path(external))
        else:
            # Another kind of draft the engine was given (a safetensors file or folder): listed as it is.
            seen.add(str(Path(external).resolve()).lower())
            files.append({"path": external, "name": Path(external).name})
    for path in candidates:
        path = path.resolve()
        if str(path).lower() in seen:
            continue
        seen.add(str(path).lower())
        # Every draft-named file next to the model is offered: whether it fits this model is the engine's call.
        files.append({"path": str(path), "name": path.name})
    tokens = 0 if "--no-draft" in args or not source else max(0, int(argument(args, "--window", 8)) - 1)
    return {"integrated": main["head"], "source": source, "tokens": tokens, "files": files, "available": True}


def save(config_path, source, tokens):
    if type(tokens) is not int or tokens < 0:
        raise ValueError("Los tokens del borrador deben ser un número entero.")
    if not isinstance(source, str):
        raise ValueError("Selecciona una fuente MTP.")
    path = Path(config_path)
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    info = describe(path)
    if not info["available"]:
        raise ValueError("No se pudo comprobar el modelo.")
    if source == "integrated":
        # The model's own head, whatever this build calls it: a model without one is the engine's to refuse.
        source = "integrated"
    elif source:
        candidate = Path(source).resolve()
        if not candidate.exists():
            raise ValueError("El archivo de borrador seleccionado no existe.")
        args = cfg["args"]
        main = Path(argument(args, "--model", ""))
        if not main.is_absolute():
            main = Path(cfg.get("cwd") or path.parent) / main
        # Any draft goes to the engine as it is (a GGUF, a safetensors file or folder): whether this model takes it
        # is the engine's call, said in its own error at load.  V-Agent keeps no rules of its own about it.
        dmtp = dmtp_drafter(candidate)
        drafter = dmtp or safetensors_drafter(candidate)
        if drafter:
            source = drafter["path"]
        elif info["integrated"] and str(candidate).lower() == str(main.resolve()).lower():
            source = "integrated"
        else:
            source = str(candidate)
    if not source and tokens:
        raise ValueError("Selecciona primero una fuente MTP.")
    before = json.loads(json.dumps(cfg))
    args = cfg["args"]
    for flag in ("--draft-model", "--dmtp", "--window", "--no-draft"):
        while flag in args:
            index = args.index(flag)
            del args[index:index + (1 if flag == "--no-draft" else 2)]
    if source and source != "integrated":
        args.extend(["--dmtp" if dmtp_drafter(source) else "--draft-model", source])
    args.extend(["--window", str(tokens + 1)])
    if not tokens or not source:
        args.append("--no-draft")
    if cfg != before:
        _atomic_json(path, cfg)
    return describe(path), before, cfg != before
