"""V-Agent: harness local con streaming. La API pública usa 127.0.0.1:19380 y el motor local 19382.

Las tools vienen de los servidores MCP de data/mcp.json; cada chat habilita solo
las marcadas por el modo y la interfaz. El agente ejecuta el bucle de tool calls y
envía eventos SSE al cliente Tauri (razonamiento, herramientas y texto en vivo).
"""
import datetime
import base64
import hashlib
import re
import http.client
import select
import socket
import json
import os
import subprocess
import sys
import threading
import tempfile
import time
import urllib.request
import urllib.error
import urllib.parse
import webbrowser
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from runtime_paths import CONFIG_ROOT,SOURCE_ROOT,DATA_ROOT,SETTINGS_ROOT,LOG_ROOT,UI_DIST,command
ROOT = CONFIG_ROOT
sys.path.insert(0, str(SOURCE_ROOT))
sys.path.insert(0, str(SOURCE_ROOT / "agent"))
from model_import import inspect_local_model, register_local_model, pick_local_file
from serve.mcp import McpCancelled, hub_from_config  # noqa: E402
from serve.frontend import declared_tool_name
from remote_protocols import split_tool_images
from serve import models as registry
from ui_preferences import AppearanceStore
import vram_policy
import verify
import templates
import tool_contract
from model_preferences import STORE as MODEL_PREFERENCES
from local_store import SESSIONS, RunJournal, Conflict
import tool_cost
import draft_settings
import context_limits
import kv_settings
import vision_settings
from projects import PROJECTS
from tool_markup import strip_tool_markup, CallFilter, complete_json_call, complete_draft_call, recover_text_calls, OPEN, CLOSE, LT, GT
from mcp_prompt import compact_tools, check_search_arguments, validate_tool_arguments, modern_tool_arguments
import memory_store
import skills_store
import prompt_cache
prompt_cache.SYSTEM_PROMPTS.bind_file(DATA_ROOT/'prompt-snapshots.json')
import planning_tools
planning_tools.bind_file(DATA_ROOT/'planning-state.json')
from model_preparation import ModelPreparation
from draft_store import DraftStore, read_draft
from access_policy import AccessPolicy, AccessDenied, PC_PRIVATE_ARGS, conversation_id, workspace_signature
import hardware_stats
ACCESS = AccessPolicy()
ACCESS_CHANGE_HOOKS = []
CONVERSATION_REMOVAL_HOOKS = []
_PRUNE_LOCK = threading.RLock()
PC_ACCESS_KEY = secrets.token_urlsafe(32)
APPEARANCE = AppearanceStore(SETTINGS_ROOT / "ui-preferences.json")
PREPARATION = ModelPreparation()
ACTIVE_CONTEXT_RUN = {}
ACTIVE_CONTEXT_LOCK = threading.Lock()
# The active /api/chat turn, so the desktop Computer Use cancel button can stop only Computer Use
# (the turn keeps running and the model receives a normal, non-error cancellation result).
ACTIVE_CONTROL = {}
ACTIVE_CONTROL_LOCK = threading.Lock()


def _run_conversation_removal_hooks(chat_id, workspace_root):
    """Let the console (and any other owner of processes) release a chat's folder before it is deleted."""
    for hook in list(CONVERSATION_REMOVAL_HOOKS):
        try:
            hook(chat_id, str(workspace_root) if workspace_root else None)
        except Exception:
            pass


def _retry_pending_workspace_removals(policy=None, sessions=None):
    """Retry folders of deleted chats that a running process kept locked at deletion time."""
    policy = policy or ACCESS
    sessions = sessions or SESSIONS
    for cid in policy.pending_removals():
        try:
            state = policy.conversation_workspace_state(cid)
            if state == 'missing':
                policy.clear_pending_removal(cid)
                continue
            if state != 'present':
                continue
            if sessions.get(cid):
                policy.clear_pending_removal(cid)
                continue
            _run_conversation_removal_hooks(cid, policy.conversation_workspace_path(cid))
            if policy.remove_conversation(cid):
                policy.clear_pending_removal(cid)
        except (ValueError, OSError):
            continue


def prune_missing_workspace_sessions(policy=None, sessions=None, projects=None):
    """Delete conversations whose own sandbox folder was removed from disk.

    Only conversations registered as folder owners are considered, so old chats that never had a
    folder are never touched by absence alone. External project folders are never followed: only
    the per-chat sandbox folder (workspaces/conversations/<id>) triggers this.
    """
    policy = policy or ACCESS
    sessions = sessions or SESSIONS
    projects = projects or PROJECTS
    removed = []
    with _PRUNE_LOCK:
        try:
            _retry_pending_workspace_removals(policy, sessions)
            live_ids = set(sessions.ids())
            policy.scan_conversation_folders(live_ids.__contains__)
            registered = policy.registered_conversations()
            if not registered or not policy.workspaces.is_dir():
                return removed
        except (ValueError, OSError, AttributeError):
            return removed
        with ACTIVE_CONTEXT_LOCK:
            active = ACTIVE_CONTEXT_RUN.get('conversation_id')
        for cid in sorted(registered):
            try:
                if policy.conversation_workspace_state(cid) != 'missing':
                    continue
                chat = sessions.get(cid)
                if not chat:
                    policy.forget_conversation(cid)
                    continue
                if cid == active:
                    continue
                sessions.delete(cid, chat['revision'])
                try:
                    projects.unassign(cid)
                except (ValueError, OSError):
                    pass
                try:
                    planning_tools.remove_conversation(cid)
                except (ValueError, OSError):
                    pass
                _run_conversation_removal_hooks(cid, policy.conversation_workspace_path(cid))
                policy.forget_conversation(cid)
                removed.append(cid)
            except (ValueError, OSError, Conflict):
                continue
    return removed
COMPUTER_CANCELLED_TEXT = (
    "User cancelled Computer Use. This is NOT an error: the user stopped Computer Use on purpose. "
    "Do not retry this call or call any computer tool again in this reply unless the user asks. "
    "Continue without controlling the computer or report what remains for the user."
)
# Two Computer Use habits that failed in a real session: Enter in Start opened a recent file instead of
# the app, and a double-click meant for a file name landed on the left navigation tree.
COMPUTER_USE_TIPS = (
    " After typing in Start or a search box, wait for the results, capture the screen and click the exact result;"
    " pressing Enter can open a recent file. In Explorer, double-click the file name line in the main list,"
    " not a label in the left pane. Each OCR line includes box=[x1,y1,x2,y2], the whole clickable line:"
    " click inside the box of the exact line you mean. OCR is enough to work; only if you decide you need"
    " to see the picture, set include_image=true on screen_capture (or ocr_image) when the model has vision."
)


def cancel_active_computer_use():
    """Ask the running turn to stop Computer Use without stopping the reply itself."""
    with ACTIVE_CONTROL_LOCK:
        control = ACTIVE_CONTROL.get('control')
    if control is None:
        return {'ok': True, 'active': False, 'cancelled': False}
    control.cancel_computer()
    return {'ok': True, 'active': True, 'cancelled': True}


def _cancel_from_overlay():
    cancel_active_computer_use()


def _show_computer_overlay():
    try:
        import computer_overlay
        computer_overlay.show(_cancel_from_overlay)
    except Exception:
        pass


def _hide_computer_overlay():
    try:
        import computer_overlay
        computer_overlay.hide()
        computer_overlay.reset_cursor()
    except Exception:
        pass


def _computer_overlay_visible():
    try:
        import sys
        module = sys.modules.get('computer_overlay')
        return bool(module and module.visible())
    except Exception:
        return False


def _show_computer_cursor(name, args):
    """Move the agent's own on-screen pointer for a mouse call; the system cursor belongs to the user."""
    try:
        import computer_overlay
        args = args if isinstance(args, dict) else {}
        short = str(name or '').split('__')[-1]
        action = str(args.get('action') or '').strip().lower()
        if short in ('mouse_click', 'mouse_move') or (short == 'mouse' and action in ('', 'click', 'move')):
            x, y = args.get('x'), args.get('y')
            if isinstance(x, (int, float)) and isinstance(y, (int, float)) and not isinstance(x, bool) and not isinstance(y, bool):
                computer_overlay.move_cursor(int(x), int(y))
    except Exception:
        pass


def _hide_computer_overlay_for_capture():
    """Hide the frame only on systems where capture exclusion is unavailable."""
    try:
        import computer_overlay
        if computer_overlay.visible() and not computer_overlay.capture_protected():
            computer_overlay.hide()
            return True
    except Exception:
        pass
    return False

ENGINE_PORT = 19382
STRATA = f"http://127.0.0.1:{ENGINE_PORT}"
PROFILE_PATH = ROOT / "agent" / "model-profiles.json"
# The user's copies of the starting model data exist from the first start on; create them now when
# this module is used before that (fresh clone, tests).
__import__('runtime_paths').seed_agent_files()
MCP_CONFIG = str(DATA_ROOT/"mcp.json")
WEB_MCP = str(DATA_ROOT/"engine-mcp.json")
DEFAULT_CONFIG = str(ROOT/"strata-qwen36-apex.json")
VRAM_AUTO = os.environ.get("STRATA_AGENT_VRAM_AUTO", "0") == "1"   # opt-in only; let engine/user control --vram-reserve-mib

# Umbrales de diagnóstico para fallos seguidos. No cierran la respuesta: los errores de
# herramienta son informacion para el modelo, no una razon para truncar el turno. REFLEXIONES_MAX
# tambien limita cuantas veces se reintenta una llamada que ni siquiera llego a ejecutarse.
REFLEXIONES_MAX = 5
COMPROBACIONES_MAX = 10


_CONT_RE = re.compile(
    r"\b(?:sigue|contin[uú]a\w*|seguir|prosigue\w*|termina\w*|completa\w*|retoma\w*|borrador\w*|recupera\w*|"
    r"continue\w*|resume|keep\s+going|go\s+on|go\s+ahead|finish\w*|draft\w*|recover\w*|"
    r"weiter\w*|fortfahren|repren\w*|continuer)\b",
    re.IGNORECASE,
)


# What a reply looks like when the model writes a tool call as text in the shape of an archived batch.
_FAKE_CALL_RE = re.compile(r'\[Archived tool data|\{\s*"file"\s*:\s*"context/[0-9a-f]+\.json"\s*,\s*"calls"\s*:')


_PROMISE_TO_ACT_RE = re.compile(
    r"\b(?:"
    r"voy\s+a\s+(?:escribir|crear|editar|modificar|corregir|completar|leer|revisar|guardar|ejecutar|verificar|probar|copiar|buscar|investigar|intentar|reintentar|comprobar|actualizar|a[ñn]adir|abrir|reparar|terminar|continuar\s+con)|"
    r"ahora\s+(?:escribo|creo|edito|completo|guardo|copio|verifico|busco|intento|reintento|actualizo|ejecuto|pruebo|reviso)|"
    r"(?:procedo\s+a|intentar[eé]|reintentar[eé]|a\s+continuaci[oó]n\s+(?:voy\s+a|escribir[eé]|crear[eé]|editar[eé]|verificar[eé]|ejecutar[eé]))|"
    r"i['’]?ll\s+(?:write|create|edit|fix|complete|read|save|run|check|copy|finish|search|try|retry|inspect|update|open|verify|test)|"
    r"i(?:\s+will|\s+am\s+going\s+to|['’]m\s+going\s+to)\s+(?:write|create|edit|fix|complete|read|save|run|check|copy|finish|search|try|retry|inspect|update|open|verify|test)|"
    r"let\s+me\s+(?:write|create|edit|fix|complete|read|save|run|check|copy|finish|search|try|retry|inspect|update|open|verify|test)"
    r")\b",
    re.IGNORECASE,
)


def _is_continuation_request(text, target_name=""):
    """True when a user prompt is asking to continue or finish an interrupted draft."""
    clean = str(text or "").strip()
    if not clean:
        return False
    low = clean.lower()
    if target_name and Path(str(target_name)).name.lower() in low:
        return True
    if "drafts/" in low or "drafts\\" in low:
        return True
    return len(clean) <= 180 and bool(_CONT_RE.search(clean))


def _should_nudge_incomplete_turn(content, messages, tools, workspace, wrote_file,
                                  llamadas, last_round_failed, resume_draft_flag, action_nudges,
                                  draft_nudged=False):
    """Decide whether a 0-tool assistant turn stopped mid-task and should be nudged to act."""
    if action_nudges >= 3 or not tools:
        return False, "", ""
    clean = str(content or "").strip()
    if clean.endswith("?"):
        return False, "", ""
    has_draft_tools = any(
        ((t.get("function") or {}).get("name") or "") in ("pc__fs_write", "pc__draft_resume")
        for t in (tools or [])
    )
    if not wrote_file and workspace and has_draft_tools:
        from draft_recovery import pending_draft as _pending_draft
        pending_now = _pending_draft(workspace)
        if pending_now:
            last_user = next(
                (str(m.get("content") or "") for m in reversed(messages) if m.get("role") == "user"),
                "",
            )
            # Turn notes (date, recovery, memory state) ride the message after "\n\n["; the question
            # the user actually asked is what decides a continuation, so the notes are cut out here.
            marker = last_user.find("\n\n[")
            if marker > 0:
                last_user = last_user[:marker]
            _, (target_hint, _, _) = pending_now
            target_hint = target_hint or "the target file"
            promised = bool(_PROMISE_TO_ACT_RE.search(clean))
            if promised or llamadas > 0 or last_round_failed:
                return True, "draft", target_hint
            if not draft_nudged and (resume_draft_flag or _is_continuation_request(last_user, target_hint)):
                return True, "draft", target_hint
    # A call written as text in the format of an archived batch: not a call, and not an answer either.
    if _FAKE_CALL_RE.search(clean):
        return True, "fake_call", ""
    if _PROMISE_TO_ACT_RE.search(clean):
        return True, "promise", ""
    # "Let me compact the probe output to a summary that fits:" and nothing after it: a reply that ends by
    # announcing a step is not an answer, whatever verb it uses.
    if clean.endswith(":"):
        return True, "promise", ""
    if last_round_failed:
        return True, "failed", ""
    return False, "", ""


def nota_presupuesto(rnd, rounds):
    """El aviso de presupuesto que acompana al ultimo resultado de la ronda.

    La nota sale solo durante el ultimo 10 % de las rondas configuradas (minimo una), no en cada
    vuelta: gastar contexto en avisos desde la mitad no ayudaba al modelo. Con las 50 rondas por
    defecto empieza en la 45; si se eligen 20 o 100, empieza en la 18 o la 90.
    """
    if rnd == rounds - 2:
        return ("\n[Tool budget reached. Answer now from results; do not call tools. "
                "Round %d/%d. Do not repeat completed calls.]" % (rnd + 1, rounds))
    if rounds >= 4 and rounds - 1 - rnd <= max(1, rounds // 10):
        return ("\n[Round %d/%d. Finish remaining work; reuse existing results.]" % (rnd + 1, rounds))
    return ""


def volcar_salida(trace_id, texto, workspace):
    """Vuelca una salida larga de herramienta y devuelve su ruta relativa.

    Goose vuelca los resultados enormes a un fichero y dice donde estan; aqui igual, para que el
    modelo la lea por partes con fs_read en lugar de perder el excedente por truncado.
    """
    try:
        nombre = re.sub(r"[^A-Za-z0-9_.-]", "_", str(trace_id))
        ruta = f"outputs/{nombre}-{secrets.token_hex(5)}.txt"
        write_workspace_text(workspace.path(ruta), texto)
        return ruta
    except Exception:
        return None


def presupuesto_resultado():
    """Cuantos caracteres de una salida de herramienta se mandan al modelo.

    Era fijo en 12.000, que sobre una ventana de 16K se comia ~3.000 tokens (una quinta parte del
    contexto) en cada vuelta. Unsloth baja el tope segun la ventana del modelo
    (`_tool_result_char_budget`); aqui igual, con el `max_context` que declara el motor: ~10 % de la
    ventana, entre 2.500 y 12.000 caracteres.
    """
    global _PRESUPUESTO_CACHE
    ahora = time.time()
    if _PRESUPUESTO_CACHE and ahora - _PRESUPUESTO_CACHE[0] < 60:
        return _PRESUPUESTO_CACHE[1]
    contexto = 0
    try:
        contexto = int((engine_health() or {}).get("max_context") or 0)
    except Exception:
        contexto = 0
    limite = int(min(12000, max(2500, contexto * 0.10 * 4.1))) if contexto else 12000
    _PRESUPUESTO_CACHE = (ahora, limite)
    return limite


_PRESUPUESTO_CACHE = ()


def cuenta_de_fallos(forma, contenido, ok, executed, status,
                     techo_forma=None, techo_contenido=None):
    """(forma, contenido, motivo) despues del resultado de una herramienta; el motivo es informativo.

    Distingue los dos fallos que antes valian lo mismo:
      * FORMA: el harness no llego a ejecutar nada (herramienta desconocida, argumentos que no
        pasan el esquema, presupuesto).
      * CONTENIDO: la herramienta se ejecuto y devolvio su prueba ("old_text aparece 3 veces",
        "NO APLICADO: el cambio deja errores nuevos", la consola del navegador). Aqui cada
        intento descarta una hipotesis sobre un fichero que ya existe.

    Un resultado correcto pone los dos a cero: el contador es de fallos SEGUIDOS. Estos contadores
    ya no cierran la respuesta: un error de herramienta es informacion para el modelo, no una
    razon para truncar el turno. El presupuesto de rondas sigue siendo el unico limite.
    """
    techo_forma = REFLEXIONES_MAX if techo_forma is None else int(techo_forma)
    techo_contenido = COMPROBACIONES_MAX if techo_contenido is None else int(techo_contenido)
    if ok:
        return 0, 0, ""
    if status not in ("blocked", "error", "interrupted"):
        return forma, contenido, ""
    if executed:
        forma, contenido = 0, contenido + 1
        if contenido >= techo_contenido:
            return forma, contenido, ("%d herramientas seguidas se ejecutaron y devolvieron error; "
                                      "seguir probando a ciegas no lo resuelve" % contenido)
    else:
        contenido, forma = 0, forma + 1
        if forma >= techo_forma:
            return forma, contenido, ("%d llamadas seguidas rechazadas antes de ejecutarse "
                                      "(herramienta, argumentos o llamada repetida)" % forma)
    return forma, contenido, ""


def _cierre_bucle(control, previo, guardado_en_turno):
    """El aviso con el que se cierra una respuesta cortada por la barrera (los dos caminos).

    `previo` es lo unico util que se conserva del texto cortado, recortado a 900 caracteres.
    """
    if guardado_en_turno:
        cierre = ("Lo guardado en este turno sigue en %s. Revisa el último error en la lista de "
                  "herramientas o pide un cambio concreto." % guardado_en_turno)
    else:
        # Said for every kind of cut: it must not claim a rewritten page when the model only
        # repeated a read (seen 2026-11-12: "pulsa Guardar" after three identical fs_read calls).
        cierre = ("No se guardó nada en este turno. Revisa el último resultado en la lista de "
                  "herramientas o pide el siguiente paso de forma concreta (qué archivo y qué cambio).")
    motivo = control.bucle or "un bucle"
    if motivo in ("blank output", "repeated empty output"):
        # One reply that turned into blank lines, not several empty replies: say what happened.
        motivo = "el modelo se quedó escribiendo solo líneas en blanco"
    recado = "\n\n(Se cortó la respuesta: " + motivo + ". " + cierre + ")"
    return (previo + recado) if previo else recado.strip()


RECUPERACIONES_TURNO = 60     # tope de seguridad: reintentos por errores del motor/proveedor en todo un turno


def _entero(value):
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def ventana_contexto():
    """Tokens of the loaded model's window (any engine), or 0 when the engine does not say."""
    try:
        return int(engine_context() or 0)
    except Exception:
        return 0


def _tarjeta_contexto(rnd, ajuste):
    """A trace card saying that old tool results left the prompt (and where they are)."""
    ident = "tool_%d_context_%s" % (rnd + 1, secrets.token_hex(3))
    partes = []
    if ajuste.get("archived_batches"):
        partes.append("%d bloques de resultados antiguos archivados en la carpeta context/ del chat"
                      % ajuste["archived_batches"])
    if ajuste.get("shortened_chars"):
        partes.append("%d caracteres de salidas antiguas acortados" % ajuste["shortened_chars"])
    texto = ("Contexto acotado para seguir trabajando: " + "; ".join(partes or ["historial reducido"]) +
             ". Tamaño: %d → %d caracteres." % (ajuste["before_chars"], ajuste["after_chars"]))
    yield {"type": "tool", "id": ident, "name": "agent__context", "args": {}, "round": rnd + 1, "status": "running"}
    yield {"type": "tool_result", "id": ident, "name": "agent__context", "result": texto, "ok": True,
           "executed": False, "status": "completed", "elapsed_ms": 0,
           "notice": {"kind": "context", "before": ajuste["before_chars"], "after": ajuste["after_chars"],
                      "archived": ajuste.get("archived_batches") or 0}}


def _tarjeta_reintento(rnd, intento, maximo, tipo, error, espera):
    """A trace card for an automatic retry after an engine/provider error."""
    ident = "tool_%d_retry_%d_%s" % (rnd + 1, intento, secrets.token_hex(3))
    motivo = str(error)[:300] or type(error).__name__
    de = (" de %d" % maximo) if maximo else ""
    if tipo == "overflow":
        texto = ("El modelo rechazó la petición por superar su contexto. Se acortó el historial y se repite "
                 "(intento %d%s). Detalle: %s" % (intento, de, motivo))
    elif tipo == "empty":
        texto = "El modelo devolvió una respuesta vacía; se repite la misma petición (intento %d%s)." % (intento, de)
    elif tipo == "unreachable":
        texto = ("No hay conexión con el proveedor. Se repite en %d s (intento %d; se sigue intentando hasta 1 hora). "
                 "Detalle: %s" % (round(espera), intento, motivo))
    else:
        texto = ("Error transitorio del motor o del proveedor. Se repite en %d s (intento %d%s). Detalle: %s"
                 % (round(espera), intento, de, motivo))
    yield {"type": "tool", "id": ident, "name": "agent__retry", "args": {}, "round": rnd + 1, "status": "running"}
    yield {"type": "tool_result", "id": ident, "name": "agent__retry", "result": texto, "ok": True,
           "executed": False, "status": "completed", "elapsed_ms": 0,
           "notice": {"kind": tipo, "attempt": intento, "max": maximo, "wait": round(espera)}}


PORT = int(os.environ.get("STRATA_HARNESS_PORT","19380"))
TAURI_ORIGINS = ('http://tauri.localhost','https://tauri.localhost','tauri://localhost')
def ui_origin_allowed(origin, port=None):
    target = PORT if port is None else port
    return origin in (f'http://127.0.0.1:{target}', f'http://localhost:{target}', *TAURI_ORIGINS)
HUB = None
PLANTILLA_ULTIMA = {}         # veredicto de la plantilla jinja de la ultima carga, por modelo
DIFERIDAS = {}                # con "herramientas bajo demanda": nombre -> función completa fuera del request


def deferred_bridges():
    """The two host-side tools that replace every deferred schema (they never reach a server)."""
    return [
        {'type': 'function', 'function': {
            'name': 'tools__search',
            'description': ('Discover on-demand tools: keywords or exact name in query gives full schemas, empty query gives compact catalog (* = required). Run found tools via tools__call.'),
            'parameters': {'type': 'object', 'properties': {
                'query': {'type': 'string', 'description': 'Tool action keywords (e.g. "web search", not topic) or exact full tool name; empty lists catalog.'},
                'group': {'type': 'string', 'description': 'Optional family filter (pc, search, web, admin, computer, skills, agent or an external MCP server); memory tools are direct.'},
                'limit': {'type': 'integer', 'minimum': 1, 'maximum': 50, 'description': 'Max matches (default 8) or catalog entries per family (default 50).'}},
                'required': []}}},
        {'type': 'function', 'function': {
            'name': 'tools__call',
            'description': ('Run a deferred tool: exact name from on-demand list and arguments object with all Required parameters. Access/approvals apply.'),
            'parameters': {'type': 'object', 'properties': {
                'name': {'type': 'string', 'description': 'Required. Exact full tool name from on-demand list or tools__search.'},
                'arguments': {'type': 'object', 'description': "Parameters object for that tool, containing every parameter marked Required."}},
                'required': ['name', 'arguments']}}},
    ]


def _compact_parameters(schema):
    """Names and required flags only: a catalog entry must not cost a full schema."""
    schema = schema if isinstance(schema, dict) else {}
    props = schema.get('properties') if isinstance(schema.get('properties'), dict) else {}
    required = set(schema.get('required') or [])
    fields = []
    for name in props:
        fields.append(name + ('*' if name in required else ''))
    return {'parameters': ', '.join(fields) if fields else '(no parameters)', 'required': sorted(required)}


# Tool discovery must work in the language the user writes in: the interface ships 13 languages, and
# searching "leer un archivo" used to return shell_run (or nothing). Each row maps words in those
# languages to the English terms the tool names and descriptions use.
DEFERRED_SYNONYMS = {
    'file': ('archivo', 'fichero', 'fichier', 'datei', 'arquivo', 'file', 'fil', 'bestand', 'ファイル', '文件', '파일', 'फ़ाइल', 'berkas', 'tệp', 'ไฟล์', 'dosya', 'ملف'),
    'folder': ('carpeta', 'directorio', 'dossier', 'verzeichnis', 'pasta', 'cartella', 'ordner', 'フォルダ', '文件夹', '폴더', 'फ़ोल्डर', 'folder', 'map', 'pasta', 'โฟลเดอร์', 'klasör', 'مجلد'),
    'read': ('leer', 'lee', 'ler', 'lire', 'lesen', 'leggi', 'ler', '読む', '读取', '읽기', 'पढ़ें', 'baca', 'đọc', 'อ่าน', 'oku', 'قراءة'),
    'write': ('escribir', 'escribe', 'gravar', 'escrever', 'écrire', 'schreiben', 'scrivere', '書く', '写入', '쓰기', 'लिखें', 'tulis', 'ghi', 'เขียน', 'yaz', 'كتابة'),
    'edit': ('editar', 'edita', 'modifier', 'bearbeiten', 'modifica', 'editar', '編集', '编辑', '편집', 'संपादित', 'ubah', 'sửa', 'แก้ไข', 'düzenle', 'تعديل'),
    'delete': ('borrar', 'eliminar', 'suprimir', 'excluir', 'supprimer', 'löschen', 'cancella', '削除', '删除', '삭제', 'हटाएँ', 'hapus', 'xóa', 'ลบ', 'sil', 'حذف'),
    'list': ('listar', 'lista', 'lister', 'auflisten', 'elencar', '一覧', '列表', '목록', 'सूची', 'daftar', 'danh sách', 'รายการ', 'listele', 'قائمة'),
    'browser': ('navegador', 'navegador', 'navigateur', 'browser', 'navegador', 'ブラウザ', '浏览器', '브라우저', 'ब्राउज़र', 'peramban', 'trình duyệt', 'เบราว์เซอร์', 'tarayıcı', 'متصفح'),
    'page': ('pagina', 'página', 'page', 'seite', 'página', 'ページ', '页面', '페이지', 'पेज', 'halaman', 'trang', 'หน้า', 'sayfa', 'صفحة'),
    'screen': ('pantalla', 'écran', 'bildschirm', 'tela', 'schermo', '画面', '屏幕', '화면', 'स्क्रीन', 'layar', 'màn hình', 'หน้าจอ', 'ekran', 'شاشة', 'capture', 'screenshot', 'captura'),
    'keyboard': ('teclado', 'clavier', 'tastatur', 'teclado', 'tastiera', 'キーボード', '键盘', '키보드', 'कीबोर्ड', 'papan tik', 'bàn phím', 'แป้นพิมพ์', 'klavye', 'لوحة مفاتيح'),
    'mouse': ('raton', 'ratón', 'souris', 'maus', 'mouse', 'マウス', '鼠标', '마우스', 'माउस', 'tetikus', 'chuột', 'เมาส์', 'fare', 'فأرة'),
    'command': ('comando', 'commande', 'befehl', 'comando', 'コマンド', '命令', '명령', 'कमांड', 'perintah', 'lệnh', 'คำสั่ง', 'komut', 'أمر', 'run', 'execute', 'ejecutar'),
    'terminal': ('terminal', 'konsole', 'terminale', '端末', '终端', '터미널', 'टर्मिनल', 'terminale', 'uçbirim', 'طرفية'),
    'search': ('buscar', 'busca', 'procurar', 'chercher', 'suchen', 'cercare', '検索', '搜索', '검색', 'खोजें', 'cari', 'tìm', 'ค้นหา', 'ara', 'بحث'),
    'web': ('web', 'internet', 'navegar', 'ウェブ', '网络', 'वेब', 'jaringan', 'mạng', 'เว็บ', 'ağ', 'ويب'),
    'goal': ('objetivo', 'meta', 'objectif', 'ziel', 'obiettivo', '目標', '目标', '목표', 'लक्ष्य', 'tujuan', 'mục tiêu', 'เป้าหมาย', 'hedef', 'هدف'),
    'plan': ('plan', 'planejar', 'planificar', 'planen', 'piano', '計画', '计划', '계획', 'योजना', 'rencana', 'kế hoạch', 'แผน', 'planla', 'خطة'),
    'schedule': ('programar', 'agendar', 'planifier', 'planen', 'agendar', 'スケジュール', '定时', '일정', 'अनुसूची', 'jadwal', 'lịch', 'กำหนดเวลา', 'zamanla', 'جدولة'),
    'question': ('pregunta', 'preguntar', 'pergunta', 'perguntar', 'question', 'frage', 'domanda', '質問', '问题', '질문', 'प्रश्न', 'pertanyaan', 'câu hỏi', 'คำถาม', 'soru', 'سؤال'),
    'download': ('descargar', 'descarga', 'baixar', 'télécharger', 'herunterladen', 'scarica', 'ダウンロード', '下载', '다운로드', 'डाउनलोड', 'unduh', 'tải', 'ดาวน์โหลด', 'indir', 'تنزيل'),
    'upload': ('subir', 'enviar', 'carregar', 'envoyer', 'hochladen', 'carica', 'アップロード', '上传', '업로드', 'अपलोड', 'unggah', 'tải lên', 'อัปโหลด', 'yükle', 'تحميل'),
    'image': ('imagen', 'photo', 'bild', 'immagine', '画像', '图片', '이미지', 'छवि', 'gambar', 'hình', 'รูป', 'görüntü', 'صورة'),
    'copy': ('copiar', 'copia', 'copier', 'kopieren', 'copiare', 'コピー', '复制', '복사', 'कॉपी', 'salin', 'sao chép', 'คัดลอก', 'kopyala', 'نسخ'),
    'move': ('mover', 'mueve', 'déplacer', 'verschieben', 'spostare', '移動', '移动', '이동', 'स्थानांतरित', 'pindah', 'di chuyển', 'ย้าย', 'taşı', 'نقل'),
    'rename': ('renombrar', 'renombra', 'renomear', 'renommer', 'umbenennen', 'rinominare', '名前変更', '重命名', '이름 바꾸기', 'नाम बदलें', 'ganti nama', 'đổi tên', 'เปลี่ยนชื่อ', 'yeniden adlandır', 'إعادة تسمية'),
    'document': ('documento', 'pdf', 'docx', 'xlsx', 'pptx', 'document', 'dokument', 'documento', 'ドキュメント', '文档', '문서', 'दस्तावेज़', 'dokumen', 'tài liệu', 'เอกสาร', 'belge', 'مستند'),
    'code': ('codigo', 'código', 'sintaxis', 'syntax', 'check', 'comprobar', 'verificar', 'code', 'código', 'コード', '代码', '코드', 'कोड', 'kode', 'mã', 'โค้ด', 'kod', 'شيفرة'),
    'subagent': ('subagente', 'subagent', 'delegar', 'delegate', 'subagente', 'サブエージェント', '子代理', '서브에이전트', 'उपएजेंट', 'subagen', 'tác nhân con', 'ตัวแทนย่อย', 'alt ajan', 'وكيل فرعي'),
    'memory': ('memoria', 'nota', 'notas', 'recuerdo', 'recordar', 'memória', 'mémoire', 'erinnerung', 'メモリ', '记忆', '메모리', 'स्मृति', 'memori', 'bộ nhớ', 'หน่วยความจำ', 'bellek', 'ذاكرة'),
    'history': ('historial', 'pasado', 'pasados', 'anterior', 'anteriores', 'historico', 'histórico', 'historique', 'verlauf', '履歴', '历史', '기록', 'इतिहास', 'riwayat', 'lịch sử', 'ประวัติ', 'geçmiş', 'سجل'),
    'window': ('ventana', 'ventanas', 'janela', 'fenêtre', 'fenster', 'finestra', 'ウィンドウ', '窗口', '창', 'विंडो', 'jendela', 'cửa sổ', 'หน้าต่าง', 'pencere', 'نافذة'),
    'ocr': ('ocr', 'leer imagen', 'texto de imagen', 'extraer texto', 'text from image'),
    'skill': ('habilidad', 'habilidades', 'procedimiento', 'procedure', 'workflow', 'compétence', 'fähigkeiten', 'スキル', '技能', '스킬', 'कौशल', 'keterampilan', 'kỹ năng', 'ทักษะ', 'beceri', 'مهارة'),
}

# Japanese and Chinese do not separate words with spaces, so a whole phrase has to be matched as it
# is written; otherwise "ファイルを読む" tokenises into one term no tool description contains.
DEFERRED_PHRASES = {
    'ファイルを読む': 'read file', 'ファイル読み込み': 'read file', '読み込み': 'read file',
    'ファイルに書く': 'write file', 'ファイル作成': 'write file', '書く': 'write',
    'ファイルを削除': 'delete file', '削除': 'delete', 'フォルダ': 'folder', '一覧': 'list',
    'ブラウザ': 'browser', '画面': 'screen', 'キーボード': 'keyboard', 'マウス': 'mouse',
    'コマンド': 'command', '検索': 'search', 'ダウンロード': 'download', 'アップロード': 'upload',
    'ファイルを読み込む': 'read file', '파일 읽기': 'read file', '파일 쓰기': 'write file',
    '파일 삭제': 'delete file', '브라우저': 'browser', '화면': 'screen', '검색': 'search',
}


_DEFERRED_ENGLISH_RELATED = {
    'folder': ('directory',), 'terminal': ('shell',), 'search': ('find',), 'command': ('shell', 'run'),
    'document': ('doc', 'pdf'), 'code': ('check', 'syntax'), 'history': ('session', 'sessions'),
    'rename': ('move', 'manage'), 'ocr': ('image',), 'move': ('manage', 'copy'),
}


def _deferred_terms(query):
    """Words of the query, with every synonym mapped to the English term tools are written in."""
    raw = str(query or '').lower()
    terms = [part for part in re.findall(r'\w+', raw, re.UNICODE) if len(part) >= 2]
    for phrase, english in DEFERRED_PHRASES.items():
        if phrase in raw:
            terms.extend(english.split())
    if 'python3' in terms:
        terms.append('python')
    expanded = list(terms)
    for canonical, words in DEFERRED_SYNONYMS.items():
        if canonical in terms or any(word in terms for word in words):
            expanded.append(canonical)
            expanded.extend(_DEFERRED_ENGLISH_RELATED.get(canonical, ()))
    return list(dict.fromkeys(expanded))


def _term_in_text(term, text):
    """Word match for ASCII terms: 'file' must match fs_write or 'file', never 'profile'."""
    if term.isascii() and term.isalnum():
        return re.search(r'(?<![a-z0-9])' + re.escape(term) + r'(?![a-z0-9])', text) is not None
    return term in text


def deferred_search(query, limit=None, group=None):
    """Rank deferred tools by query words (full schemas). With an empty query return compact field lists.

    ``group`` filters by family in both modes: with empty query it lists that family's compact catalog;
    with a query it searches only inside that family and returns full parameter schemas.
    """
    group = str(group or '').strip().lower()
    catalog_mode = not str(query or '').strip()
    try:
        limit = min(max(int(limit), 1), 50) if limit is not None else (50 if catalog_mode else 8)
    except (TypeError, ValueError):
        limit = 50 if catalog_mode else 8
    terms = _deferred_terms(query)
    if catalog_mode:
        groups = {}
        for name, function in sorted(DIFERIDAS.items()):
            family = name.split('__')[0]
            if group and family != group:
                continue
            raw_desc = str(function.get('description') or '')
            short_desc = raw_desc[:150] if len(raw_desc) <= 150 else raw_desc[:150].rsplit(' ', 1)[0] + '...'
            entry = {'name': name, 'description': short_desc}
            entry.update(_compact_parameters(function.get('parameters')))
            groups.setdefault(family, []).append(entry)
        listed = {family: rows[:limit] for family, rows in groups.items()}
        total = sum(len(rows) for rows in groups.values())
        shown = sum(len(rows) for rows in listed.values())
        result = {'catalog': listed, 'total': total, 'shown': shown,
                  'legend': 'Compact catalog: parameters lists field names (* = required). For full parameter types and options of one tool, call tools__search with query set to its exact name. If total > shown, pass limit=50 or group=<family>.'}
        if not listed:
            if not DIFERIDAS:
                result['hint'] = 'No on-demand tools are currently active; call the direct tools declared in your tool list directly.'
            else:
                result['hint'] = ('No deferred tools in group %r. Omit group to list every deferred family; '
                                  'memory tools are always direct, never deferred.' % group)
        return result
    scored = []
    for name, function in DIFERIDAS.items():
        if group and name.split('__')[0] != group:
            continue
        description = str(function.get('description') or '')
        lname, ldesc = name.lower(), description.lower()
        name_tokens = set(re.findall(r'[a-z0-9]+', lname))
        if 'fs' in name_tokens:
            name_tokens.add('file')
        score = 0
        for term in terms:
            in_name = (term in name_tokens) if (term.isascii() and term.isalnum()) else (term in lname)
            score += (3 if in_name else 0) + (1 if _term_in_text(term, ldesc) else 0)
        has_name_hit = any(((term in name_tokens) if (term.isascii() and term.isalnum()) else (term in lname)) for term in terms)
        # A single loose description word (e.g. "python" matching code_check for a web topic) misleads small models.
        if has_name_hit or score >= 3:
            scored.append((score, name, function, description))
    scored.sort(key=lambda item: (-item[0], item[1]))
    top_hits = scored[:limit]
    result = {'tools': [{'name': name, 'description': description,
                         'parameters': function.get('parameters') or {}} for _, name, function, description in top_hits]}
    if not result['tools']:
        if group:
            result['hint'] = ('No tools in group %r match those words. Omit group to search all families, '
                              'or pass empty query with group=%r to list its catalog.' % (group, group))
        else:
            result['hint'] = ('No matching tools found: tools__search looks for tool ACTIONS, not research topics or filenames. '
                              'Try a tool action query like "web search" (internet search), "read url" (open page), '
                              '"read file" (read local file), "write file", "run shell command" (run scripts/programs), '
                              'or list a family with empty query and group="search", "web", "pc", "computer", "skills".')
    return result


def permitted_families(tools, functions):
    """The tools window switches memory notes, skills and past-chat search independently."""
    functions = functions or {}
    out = []
    for tool in tools:
        name = tool['function']['name']
        family = name.split('__')[0]
        if family == 'skills' and functions.get('skills') is not True:
            continue
        if family == 'memory':
            if name == 'memory__save':
                if functions.get('memory') is not True:
                    continue
            elif functions.get('history') is not True:
                continue
        out.append(tool)
    return out


def system_volatile(functions, learning=False, agent_profile='balanced', deferred=False):
    """The volatile tail of the system prompt: skills index first, then the assistant's notes."""
    from agent_profiles import feature_flags
    flags = feature_flags(functions, agent_profile)
    skills_on, memory_on, history_on = flags['skills'], flags['memory'], flags['history']
    index = skills_store.prompt_index(learning=learning, defer=deferred) if skills_on else ''
    memory = memory_store.prompt_section(history=history_on, memory=memory_on, learning=learning,
                                         skills=skills_on) if (memory_on or history_on) else ''
    return index, memory


def gate_local_features(functions, learning, agent_profile, template_dir):
    """A local model gets the optional skills/memory/history blocks only when its template passes the tool protocol
    check.  Remote APIs keep the client's switches.  The saved settings are never modified: this is per request."""
    from agent_profiles import feature_flags
    flags = feature_flags(functions, agent_profile)
    extras = flags['skills'] or flags['memory'] or flags['history'] or learning
    if extras and template_dir and not REMOTE_ENGINE():
        try:
            ok = bool(tool_contract.check_template(Path(template_dir) / 'chat_template.jinja').get('ok'))
        except Exception:
            ok = False
        if not ok:
            functions = {**functions, 'skills': False, 'memory': False, 'history': False}
            learning = False
            flags = feature_flags(functions, agent_profile)
    return functions, learning, flags


def system_tail(functions, learning=False, agent_profile='balanced'):
    """The volatile end of the system prompt: skills index first, then the assistant's notes."""
    return '\n\n'.join(part for part in system_volatile(functions, learning, agent_profile, deferred=_tool_defer_enabled()) if part)


def learning_rule(learning, skills_on=True, memory_on=True, deferred=False):
    """Short, stable guidance for continuous learning: reusable procedures go to skills, lasting facts to memory."""
    skill_label = "skills__skill via tools__call" if deferred else "skills__skill (action 'save')"
    if not learning:
        if not deferred:
            names = (['memory__save'] if memory_on else []) + (
                ["skills__skill (action 'save')"] if skills_on else [])
            if not names:
                return ''
            subject = 'Notes and skills' if memory_on and skills_on else ('Skills' if skills_on else 'Memory')
            return (subject + '. Call ' + ' or '.join(names) + ' only when the user explicitly asks you to '
                    'save or remember something. Never save on your own.')
        parts = []
        if memory_on:
            parts.append('Save lasting facts/preferences (never goals, plans or procedures) with memory__save')
        if skills_on:
            parts.append('save/read skills and procedures with ' + skill_label
                         + (', not as memory notes' if memory_on else ''))
        if not parts:
            return ''
        return 'Only on explicit user request, never on your own: ' + ', or '.join(parts) + '.'
    parts = []
    if skills_on:
        if deferred:
            parts.append('Save reusable procedures with skills__skill via tools__call (pass {"action":"save","name":...,"content":...} in arguments). '
                         'Load matching skills with skills__skill via tools__call (pass {"action":"view","name":...} in arguments) before starting.')
        else:
            parts.append("Save reusable procedures as skills with skills__skill (action 'save'). Load matching "
                         "skills with skills__skill (action 'view') before starting.")
    if memory_on:
        parts.append("Save durable facts and preferences for every chat in memory with memory__save. Never "
                     "store secrets or one-off task details.")
    return ('Learning. ' + ' '.join(parts)) if parts else ''


LEARNING_SKILL_NOTE = (
    "System note: the previous task used several tool steps. If it produced a reusable procedure, save it for "
    "future chats with skills__skill (action 'save'; short lowercase name, one-line description, Markdown steps). "
    "If it was a one-off or an existing skill already covers it, ignore this note.")
LEARNING_MEMORY_NOTE = (
    "System note: review long-term memory. If this conversation has a durable preference or fact about the user "
    "that is not saved yet, save it with memory__save; otherwise ignore this note. Never save secrets or one-off "
    "task details.")

INSTRUCTIONS_CHANGED_PREFIX = "System note: the conversation instructions changed after its first message."


def learning_notes(messages, skills_on=True, memory_on=True):
    """One-shot learning nudges for the latest user message.

    They ride the last user message (behind the cached prefix) and therefore cost nothing cached.
    A complex previous turn (six or more tool calls, no skill saved) suggests saving a skill; every
    tenth user turn suggests reviewing long-term memory when memory is enabled."""
    notes = []
    user_positions = [i for i, m in enumerate(messages) if isinstance(m, dict) and m.get('role') == 'user']
    if skills_on and len(user_positions) >= 2:
        previous = messages[user_positions[-2] + 1:user_positions[-1]]
        tool_calls = 0
        saved_skill = False
        for message in previous:
            if not isinstance(message, dict):
                continue
            for call in message.get('tool_calls') or []:
                if not isinstance(call, dict):
                    continue
                function = call.get('function') or {}
                name = str(function.get('name') or '')
                if not name:
                    continue
                tool_calls += 1
                if name == 'skills__save':
                    saved_skill = True
                elif name == 'skills__skill':
                    try:
                        arguments = function.get('arguments')
                        if isinstance(arguments, str):
                            arguments = json.loads(arguments)
                    except (TypeError, ValueError):
                        arguments = {}
                    if isinstance(arguments, dict) and arguments.get('action') == 'save':
                        saved_skill = True
        if tool_calls >= 6 and not saved_skill:
            notes.append(LEARNING_SKILL_NOTE)
    if memory_on and user_positions and len(user_positions) % 10 == 0:
        notes.append(LEARNING_MEMORY_NOTE)
    return notes


def invalidate_prompt_cache(conversation_id=None):
    """Drop the frozen system prompt of one conversation (or all) after its inputs changed."""
    prompt_cache.invalidate_system_prompts(conversation_id)


def _tool_defer_enabled():
    try:
        from mcp_options import OPTIONS
        return bool((OPTIONS.get().get('tools') or {}).get('defer'))
    except Exception:
        return False


def apply_deferred(tools, store=None):
    """Keep the assistant's own notes resident and put every other schema behind the two bridges."""
    target = DIFERIDAS if store is None else store
    target.clear()
    resident = []
    for tool in tools:
        function = tool.get('function') or {}
        name = function.get('name') or ''
        if name.startswith('memory__'):
            resident.append(tool)
        elif name:
            target[name] = function
    return resident + deferred_bridges() if target else tools


_BRIDGE_TOOL_NAMES = frozenset(('tools__search', 'tools__call'))


def _compact_tool_signature(name, fn):
    """Compact one-line signature `name(req*, opt, ...)` for mid-chat added tools."""
    schema = (fn or {}).get('parameters') if isinstance((fn or {}).get('parameters'), dict) else {}
    props = schema.get('properties') if isinstance(schema.get('properties'), dict) else {}
    required = [k for k in (schema.get('required') or []) if k in props]
    shown = [k + '*' for k in required]
    if 'action' in props and 'action' not in required:
        shown.insert(0, 'action')
    has_extra = any(k not in required and k != 'action' for k in props)
    if shown:
        sig = ', '.join(shown) + (',...' if has_extra else '')
    elif has_extra:
        sig = '...'
    else:
        sig = ''
    return '%s(%s)' % (name, sig)


def reconcile_prefix_tools(current_tools, current_deferred, frozen_wire_tools=None, *, persistent_chat=True):
    """Keep the wire `tools` block byte-identical across mid-chat tool toggles (prefix cache stability).

    * On Turn 1 (with >= 1 active tool), direct tools are kept native and the two lightweight bridges
      (`tools__search`, `tools__call`) are appended once and frozen in `wire_tools`. Pure Chat (0 tools)
      never injects bridges.
    * Disabling a frozen direct tool mid-chat keeps its schema in `wire_tools` (100% cache intact) while
      removing it from `active_allowed` and recording it in `disabled_frozen` so execution is hard-blocked.
    * Enabling a new tool mid-chat routes it through `active_deferred` + the already-present bridges,
      keeping `wire_tools` byte-identical (100% cache intact). Re-enabling a previously frozen direct tool
      restores native direct execution immediately.
    """
    current_tools = list(current_tools or ())
    current_deferred = dict(current_deferred or {})
    if not persistent_chat:
        allowed = {t['function']['name']: (t['function'].get('parameters') or {})
                   for t in current_tools if isinstance(t, dict) and (t.get('function') or {}).get('name')}
        return current_tools, allowed, current_deferred, set(), set(), None

    active_fn_map = {}
    for tool in current_tools:
        fn = (tool.get('function') or {}) if isinstance(tool, dict) else {}
        name = fn.get('name') or ''
        if name and name not in _BRIDGE_TOOL_NAMES:
            active_fn_map[name] = fn
    for name, fn in current_deferred.items():
        if name and name not in _BRIDGE_TOOL_NAMES and name not in active_fn_map:
            active_fn_map[name] = fn

    frozen_list = [t for t in (frozen_wire_tools or ())
                   if isinstance(t, dict) and (t.get('function') or {}).get('name')]

    if not frozen_list:
        if not active_fn_map:
            return [], {}, {}, set(), set(), []
        wire = list(current_tools)
        present = {(t.get('function') or {}).get('name') for t in wire if isinstance(t, dict)}
        for bridge in deferred_bridges():
            if bridge['function']['name'] not in present:
                wire.append(bridge)
                present.add(bridge['function']['name'])
        allowed = {t['function']['name']: (t['function'].get('parameters') or {}) for t in wire}
        return wire, allowed, dict(current_deferred), set(), set(), json.loads(json.dumps(wire))

    frozen_direct_names = {t['function']['name'] for t in frozen_list
                           if t['function']['name'] not in _BRIDGE_TOOL_NAMES}
    has_bridges = _BRIDGE_TOOL_NAMES.issubset({t['function']['name'] for t in frozen_list})

    # Pre-upgrade snapshot without bridges: still soft-disable safely, only re-freeze if new tools need bridges.
    if not has_bridges and (set(active_fn_map) - frozen_direct_names):
        wire = list(current_tools)
        present = {(t.get('function') or {}).get('name') for t in wire if isinstance(t, dict)}
        for bridge in deferred_bridges():
            if bridge['function']['name'] not in present:
                wire.append(bridge)
                present.add(bridge['function']['name'])
        allowed = {t['function']['name']: (t['function'].get('parameters') or {}) for t in wire}
        return wire, allowed, dict(current_deferred), set(), set(), json.loads(json.dumps(wire))

    wire = list(frozen_list)
    disabled_frozen = frozen_direct_names - set(active_fn_map)
    active_deferred = {name: fn for name, fn in active_fn_map.items() if name not in frozen_direct_names}
    bridged_added = {name for name in active_deferred if name not in current_deferred}
    allowed = {}
    if active_fn_map:
        for tool in wire:
            name = tool['function']['name']
            if name in _BRIDGE_TOOL_NAMES or name in active_fn_map:
                allowed[name] = tool['function'].get('parameters') or {}
    return wire, allowed, active_deferred, disabled_frozen, bridged_added, frozen_list


def background_jobs_unavailable(name, args, allowed, deferred):
    """True when terminal/shell_run asks for background=true but no job tool is available to manage it."""
    if name not in ('pc__terminal', 'pc__shell_run') or not isinstance(args, dict) or not args.get('background'):
        return False
    return not any(tool in allowed or tool in deferred for tool in ('pc__job', 'pc__job_wait'))


_CONVERSATION_BG_JOBS = {}
_BG_JOBS_LOCK = threading.RLock()


def track_bg_job(chat_id, job_id):
    if not chat_id or not job_id:
        return
    with _BG_JOBS_LOCK:
        _CONVERSATION_BG_JOBS.setdefault(str(chat_id), set()).add(str(job_id))


def untrack_bg_job(chat_id, job_id):
    if not chat_id or not job_id:
        return
    with _BG_JOBS_LOCK:
        bucket = _CONVERSATION_BG_JOBS.get(str(chat_id))
        if bucket:
            bucket.discard(str(job_id))
            if not bucket:
                _CONVERSATION_BG_JOBS.pop(str(chat_id), None)


def poll_finished_bg_jobs(chat_id, hub, ticket=None, full_access=False, access_key=None):
    """Return a concise notification string for tracked background jobs that finished since last check."""
    if not chat_id or not full_access or hub is None:
        return ''
    with _BG_JOBS_LOCK:
        tracked = set(_CONVERSATION_BG_JOBS.get(str(chat_id)) or ())
    if not tracked:
        return ''
    payload = {'action': 'list'}
    if ticket is not None:
        payload['_pc_workspace'] = ticket
    if access_key:
        payload['_pc_access_key'] = access_key
    try:
        res = hub.call('pc__job', payload)
        raw = res.get('text') if isinstance(res, dict) else str(res)
        items = json.loads(raw or '[]')
    except Exception:
        return ''
    if not isinstance(items, list):
        return ''
    by_id = {str(item.get('job_id')): item for item in items if isinstance(item, dict) and item.get('job_id')}
    notices = []
    for jid in sorted(tracked):
        info = by_id.get(jid)
        if info is None:
            untrack_bg_job(chat_id, jid)
            continue
        state = info.get('status')
        if state in ('completed', 'stopped'):
            untrack_bg_job(chat_id, jid)
            notices.append(
                f'[Background job finished: job_id={jid} status={state} '
                f'exit_code={info.get("exit_code")} elapsed_s={info.get("elapsed_s")}; '
                f'read output with pc__job(action="status", job_id="{jid}")]'
            )
    return '\n'.join(notices)


def persistent_console_unavailable(name, args, allowed, deferred):
    """True when terminal/shell_run requests the shared visible console while it is unavailable in this mode."""
    if name not in ('pc__terminal', 'pc__shell_run') or not isinstance(args, dict):
        return False
    wants_console = (bool(args.get('persistent')) or bool(args.get('pty')) or bool(args.get('tab_id'))
                     or str(args.get('action') or 'run').strip().lower() != 'run')
    if not wants_console:
        return False
    if 'pc__console' in allowed or 'pc__console' in deferred:
        return False
    schema = (allowed.get(name) or deferred.get(name) or allowed.get('pc__terminal') or deferred.get('pc__terminal') or allowed.get('pc__shell_run') or deferred.get('pc__shell_run') or {})
    if not isinstance(schema, dict):
        return True
    # Runtime `allowed` maps tool_name -> parameters schema ({properties: ...}); tests may pass {parameters: {properties: ...}}.
    props = (schema.get('properties') if 'properties' in schema else (schema.get('parameters') or {}).get('properties')) or {}
    return 'persistent' not in props and 'action' not in props


def _bridge_args_for_direct_deferred(name, args):
    """Turn a deferred tool called directly by name into its canonical tools__call envelope.

    Small local models sometimes copy the bridge argument shape onto the inner tool
    (``name + arguments``) or add the mirrored tool ``name`` to its flat arguments, even though
    only the two bridge schemas were sent. The deferred schema still validates the real
    arguments after removing that envelope, so a wrong or missing field keeps failing cleanly.
    """
    if name not in DIFERIDAS or not isinstance(args, dict):
        return None
    function = DIFERIDAS.get(name) or {}
    properties = ((function.get('parameters') or {}).get('properties') or {})
    payload = args
    if 'arguments' not in properties and payload.get('name') == name and 'arguments' in payload:
        nested = payload.get('arguments')
        if isinstance(nested, str):
            try:
                nested = json.loads(nested)
            except ValueError:
                return None
        if not isinstance(nested, dict):
            return None
        payload = nested
    # Only drop the mirrored tool name when it is not a real field of that tool.
    if 'name' not in properties and payload.get('name') == name:
        payload = {key: value for key, value in payload.items() if key != 'name'}
    return {'name': name, 'arguments': payload}
_TOKENIZADORES_MEDIDOS = {}   # id de modelo -> carpeta del tokenizador (o None)
ENGINE_LOCK = threading.Lock()
_SERVER_PROCESS = None
SERVER_LOG = LOG_ROOT / "engine-server.log"
# English weekday for the model-facing date note (prompts are in English; strftime("%A") follows the locale).
DIAS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


class ModelStateError(RuntimeError):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def http_json(url, payload=None, timeout=60):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def vision_ready(timeout=3):
    """Whether the loaded model can take image parts right now (Strata, llama.cpp, Maya or a remote API)."""
    try:
        status = http_json("http://127.0.0.1:%d/api/vision/status" % PORT, timeout=timeout)
        vision = status.get("vision") if isinstance(status, dict) else None
        return bool(isinstance(vision, dict) and vision.get("enabled"))
    except Exception:
        return False


_SCREENSHOT_IMAGE_MAX = 24 * 1024 * 1024
_TOOL_IMAGE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".bmp": "image/bmp"}


def screenshot_tool_content(text, model_text):
    """A screenshot/ocr_image result with its image as an image part, for vision-capable models.

    Returns None when the result has no usable image; the caller then keeps the plain text result.
    """
    try:
        info = json.loads(text)
        if not isinstance(info, dict) or not info.get("ok"):
            return None
        path = Path(str(info.get("path") or ""))
        mime = _TOOL_IMAGE_MIME.get(path.suffix.lower())
        if not mime or not path.is_file():
            return None
        if path.stat().st_size > _SCREENSHOT_IMAGE_MAX:
            return None
        if mime == "image/bmp":
            # Anthropic only accepts PNG, JPEG, GIF or WebP image sources. Convert the BMP here
            # so every vision engine and API receives the same universal image format.
            import io
            from PIL import Image
            with Image.open(path) as picture:
                converted = io.BytesIO()
                picture.save(converted, "PNG")
                encoded = base64.b64encode(converted.getvalue()).decode("ascii")
            mime = "image/png"
        else:
            encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    note = ("\n[Image attached as an image part. Look at it directly for layout, colours, icons and controls "
            "that the OCR text cannot describe.]")
    return [{"type": "text", "text": model_text + note},
            {"type": "image_url", "image_url": {"url": "data:" + mime + ";base64," + encoded}}]


def strata_post(path, payload, timeout=600):
    """POST a los endpoints de control de Strata con el Origin que exigen."""
    req = urllib.request.Request(
        STRATA + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json",
                 "Origin": STRATA,
                 "Referer": STRATA + "/"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            error_body = json.load(e)
            detail = error_body.get("error")
            message = detail.get("message") if isinstance(detail, dict) else detail
            if not message and error_body.get("status") == "busy":
                message = "El motor sigue ocupado. Detén la respuesta antes de expulsar el modelo."
        except (ValueError, AttributeError):
            message = None
        raise ModelStateError(message or f"Strata devolvió un error HTTP {e.code}", e.code) from None


def installed_models():
    """List installed configs even when the Strata HTTP server is off."""
    try:
        data = http_json(STRATA + "/api/models", timeout=5)
        models = data["models"]
        online = True
    except (OSError, ValueError, KeyError):
        models = registry.discover(ROOT)
        online = False
    try:
        default = json.loads(Path(DEFAULT_CONFIG).read_text(encoding="utf-8-sig")).get("model_name")
    except (OSError, ValueError):
        default = None
    profile_data = json.loads(PROFILE_PATH.read_text(encoding="utf-8-sig"))
    ignored = set(profile_data.get("ignored_models", []))
    models = [model for model in models if model["id"] not in ignored]
    for model in models:
        model["gguf_name"] = Path(model["path"]).name if model.get("path") and Path(model["path"]).suffix.lower() == ".gguf" else None
        # A combined model's file is only a link named after its id: it is shown by the name the user gave it.
        if model.get("path") and ".v-agent-combinaciones" in Path(model["path"]).parts:
            model["gguf_name"] = model.get("display_name") or model["gguf_name"]
        model["agent_profiles"] = profile_data["models"].get(model["id"], {}).get("profiles", profile_data["profiles"])
        model["vision_settings"] = vision_settings.describe(model["config"])
        model["text_only"] = profile_data["models"].get(model["id"], {}).get("text_only", True)
        model["draft"] = draft_settings.describe(model["config"])
        model['kv'] = kv_settings.describe(model['config'])
        base = model['agent_profiles']['code']
        model['preferences'] = MODEL_PREFERENCES.get(model['id'], {
            'sampling':base['sampling'], 'effort':base['effort'], 'rounds':base['rounds'],
            'context':model.get('context') or 16384,'kv':model['kv']['current']},
            path=model.get('path'), name=model.get('display_name') or model.get('gguf_name'))
        saved_kv = model['preferences'].get('kv')
        if saved_kv == 'fp4' and any(o['value'] == 'nvfp4' for o in model['kv']['options']):
            model['preferences'] = {**model['preferences'], 'kv': 'nvfp4'}  # the engine's alias, shown as what it is
    loaded =next((m["id"] for m in models if m.get("status") == "loaded"), None)
    return {"loaded_model": loaded, "loaded": loaded is not None, "preparation": PREPARATION.snapshot(), "manual_loading": True, "data": models, "models": models, "current": next((m["id"] for m in models if m.get("current")), None), "engine_online": online, "default_model": default,
            "profiles": profile_data["profiles"], "profile_version": profile_data["version"]}


def selected_model(name):
    models = registry.discover(ROOT)
    target = registry.resolve(models, name)
    if target is None:
        raise ValueError("Ese modelo no está instalado. Actualiza la lista y elige uno disponible.")
    if target["status"] == "unavailable":
        raise ValueError("El modelo no se puede cargar: " + (target.get("problem") or target["id"]))
    return target


def engine_health():
    try:
        health = http_json(STRATA + "/health", timeout=3)
        return health if health.get("status") == "ok" else None
    except (OSError, ValueError, AttributeError):
        return None


def ensure_engine(config):
    """Called only by an explicit control action, never by a GET."""
    if PREPARATION.snapshot().get("active"):
        PREPARATION.check_cancelled()
    if engine_health():
        return
    process = _SERVER_PROCESS
    if not port_pid() and (process is None or process.poll() is not None):
        process = start_server(config, lazy=True)
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if PREPARATION.snapshot().get("active"):
            PREPARATION.check_cancelled()
        if engine_health():
            return
        if process is not None and process.poll() is not None:
            raise RuntimeError(f"Strata no pudo arrancar. Revisa el registro: {SERVER_LOG}")
        time.sleep(.5)
    raise RuntimeError(f"Strata no respondió al arrancar. Revisa el registro: {SERVER_LOG}")


def require_loaded_model(name):
    """A chat never loads or switches a model as a side effect."""
    if PREPARATION.snapshot().get("active"):
        raise ModelStateError("El modelo todavía se está preparando. Espera a que termine la carga.")
    health = engine_health()
    if not health or not health.get("loaded"):
        raise ModelStateError("No hay ningún modelo cargado. Selecciona uno y pulsa Cargar modelo en Motor.")
    actual = health.get("model")
    if name in (None, "", "any", "default") or name == actual:
        return actual
    target = selected_model(name)
    if target["id"] != actual:
        raise ModelStateError("El modelo seleccionado no está cargado. Expulsa el modelo en memoria y carga el seleccionado.")
    return actual


def unload_agent_model():
    health = engine_health()
    if health is None and port_pid():
        raise ModelStateError("El motor no responde todavía. Espera a que termine su operación antes de expulsar el modelo.", 503)
    if health and health.get("loaded"):
        result = strata_post("/api/models/unload", {}, timeout=120)
        if result.get("status") not in ("unloaded", "not loaded"):
            raise ModelStateError("El motor no confirmó que expulsó el modelo.")
        health = engine_health()
        if health and health.get("loaded"):
            raise ModelStateError("El modelo sigue en memoria. Espera a que termine la operación e inténtalo de nuevo.")
    PREPARATION.clear()
    return {"status": "unloaded", "loaded": False, "loaded_model": None, "engine_online": health is not None}


def plantilla_en_carga(target):
    """Cada carga de modelo comprueba SU plantilla jinja, individualmente, y re-aplica la
    correccion de su repo si falta.

    El motor elige la plantilla en serve/server.py (model_config): `<tokenizer>/chat_template.jinja`
    y, si no existe, la general de `serve/chat_template.jinja`. Con la general, o con la version
    incrustada en el GGUF, las llamadas a herramienta salen en el dialecto equivocado: son las
    correcciones que van al perfil de Hugging Face modelo por modelo, no una plantilla universal.

    Nunca bloquea la carga: sin red se compara contra el registro local
    (agent/template-provenance.json) y se informa.
    """
    config = target.get("config") or ""
    try:
        modelo = json.loads(Path(config).read_text(encoding="utf-8-sig")).get("model_name") or target["id"]
    except (OSError, ValueError):
        modelo = target["id"]
    try:
        est = templates.resumen_para_carga(modelo, config)
        if est.get("estado") in ("sin_plantilla", "correccion_no_aplicada", "desactualizada"):
            antes = est.get("estado")
            r = templates.aplicar(modelo, config)
            print("[plantilla] %s: %s -> %s" % (modelo, antes, r.get("accion")), flush=True)
            est = templates.resumen_para_carga(modelo, config)
            est["reaplicada"] = r.get("aplicada", False)
            est["reaplicacion"] = r.get("accion")
        print("[plantilla] %s: %s" % (modelo, est.get("linea")), flush=True)
        template_path, _, _ = templates.config_plantilla(config)
        est['tools'] = tool_contract.check_template(template_path)
        print('[tools] %s: %s' % (modelo, 'protocol OK' if est['tools']['ok'] else est['tools'].get('error')), flush=True)
        PLANTILLA_ULTIMA[modelo] = est
        return est
    except Exception as error:
        linea = "plantilla: no se pudo comprobar (%s)" % str(error)[:90]
        est = {"modelo": modelo, "estado": "error", "linea": linea, "detalle": str(error)[:200]}
        print("[plantilla] " + linea, flush=True)
        return est


def REMOTE_ENGINE():
    """True when the active engine is a remote API (replaced by desktop_runtime.install)."""
    return False


def ENGINE_KIND():
    """Local engine family ('strata' standalone; desktop_runtime replaces it with manager.kind)."""
    return "strata"


def LOCAL_SUBAGENT_CACHE_OK():
    """Whether a local engine can keep the parent's KV while a subagent runs.

    desktop_runtime.install replaces this with a real check for parked-conversation
    memory. Without it, subagents stay hidden on local engines unless the user explicitly
    accepts the cache reset.
    """
    return True


def gate_local_subagent_cache(functions, body):
    """Hide local subagents unless their KV cost is safe or the user opted in."""
    if (functions.get('subagent') and body.get('allow_local_subagent_cache_reset') is not True
            and not REMOTE_ENGINE() and not LOCAL_SUBAGENT_CACHE_OK()):
        return {**functions, 'subagent': False}
    return functions


def round_keeps_tools(tools, wrap_up, body):
    """Keep the stable tools block during wrap-up unless the user prefers the old drop."""
    return bool(tools) and not (wrap_up and body.get('keep_tools_on_wrap_up') is False)


def load_agent_model(name, context=None):
    target = selected_model(name)
    health = engine_health()
    if health and health.get("loaded"):
        if health.get("model") != target["id"]:
            raise ModelStateError("Expulsa primero el modelo que está en memoria con Expulsar modelo.")
        if context is not None and engine_context() != context:
            raise ModelStateError("El modelo está en memoria. Usa Aplicar y recargar para cambiar su contexto.")
        # Ya esta en memoria: la plantilla se leyo al hacer el switch, asi que si falta la
        # correccion se aplica al disco y se avisa de que hay que recargar para que cuente.
        est = plantilla_en_carga(target)
        aviso = ("Expulsa y vuelve a cargar el modelo para que use la plantilla re-aplicada."
                 if est.get("reaplicada") else None)
        return {"status": "loaded", "model": {**target, "status": "loaded", "current": True},
                "loaded_model": target["id"], "loaded": True, "engine_online": True,
                "preparation": PREPARATION.snapshot(), "template": est,
                **({"warning": aviso} if aviso else {})}
    if health and not health.get("loaded") and current_model()[0] == target["id"]:
        # A manual reload must reread optional encoder, KV and template settings.
        # Windows can hide the listener PID, so mtime-vs-PID is not reliable.
        stop_engine()
    PREPARATION.begin(target["id"])
    done = threading.Event()
    # The load POST may be blocked inside native initialization. Closing only
    # this verified Strata process tree releases that request, GPU and RAM.
    def watch_cancel():
        while not done.wait(.1):
            if PREPARATION.cancelled.is_set():
                try:
                    stop_engine(force=True, clear_preparation=False)
                except Exception:
                    pass  # The load worker retries and reports cleanup errors.
    watcher = threading.Thread(target=watch_cancel, daemon=True)
    watcher.start()
    context_change = None
    kv_change = None
    try:
        wanted_kv = MODEL_PREFERENCES.get(target['id'], {'sampling':{},'effort':'high'}).get('kv')
        if wanted_kv is not None:
            kv_change = kv_settings.apply(target['config'],wanted_kv)
            if kv_change and health and current_model()[0] == target['id']:
                stop_engine(clear_preparation=False)
        if context is not None and target.get("context") != context:
            _, context_change = set_context_for(target["config"], context)
            if health and current_model()[0] == target["id"]:
                # The idle server still holds the old settings for its current model.
                stop_engine(clear_preparation=False)
        PREPARATION.read_weights(target["config"])
        PREPARATION.check_cancelled()
        # La plantilla se comprueba ANTES de arrancar el motor: el servidor lee
        # <tokenizer>/chat_template.jinja al levantar el modelo, y esa lectura no se repite
        # si el proceso ya estaba en marcha con la copia mala.
        plantilla = plantilla_en_carga(target)
        PREPARATION.check_cancelled()
        ensure_engine(target["config"])
        PREPARATION.check_cancelled()
        PREPARATION.update(stage="loading", message="Inicializando el modelo en el motor…")
        result = strata_post("/api/models/load", {"model": target["id"]}, timeout=900)
        PREPARATION.check_cancelled()
        health = engine_health()
        if not health or not health.get("loaded") or health.get("model") != target["id"]:
            raise ModelStateError("El motor no confirmó la carga del modelo seleccionado.", 502)
        actual_context = engine_context() if context is not None else result.get("context")
        if context is not None and actual_context != context:
            raise ModelStateError("El motor no confirmó el límite de contexto solicitado.", 502)
        PREPARATION.settle(target["config"], port_pid())
        PREPARATION.finish()
    except Exception as error:
        done.set()
        watcher.join()
        if context_change is not None or kv_change is not None:
            try:
                if context_change is not None:vram_policy.restore_config(context_change)
                if kv_change is not None:vram_policy.restore_config(kv_change)
                if not PREPARATION.cancelled.is_set() and current_model()[0] == target["id"]:
                    # Discard the temporary settings held by the server after a failed load.
                    stop_engine(force=True, clear_preparation=False)
            except Exception as cleanup:
                message = "Falló la carga y no se pudo restaurar la configuración anterior: " + str(cleanup)
                PREPARATION.fail(message)
                raise ModelStateError(message, 502) from error
        if PREPARATION.cancelled.is_set():
            try:
                stop_engine(force=True, clear_preparation=False)
            except Exception as cleanup:
                PREPARATION.fail("No se pudo terminar de cancelar: " + str(cleanup))
                raise ModelStateError(PREPARATION.snapshot()["message"], 502) from None
            PREPARATION.finish_cancelled()
            return {"status": "cancelled", "loaded": False, "loaded_model": None,
                    "engine_online": False, "preparation": PREPARATION.snapshot()}
        # A failed native switch can restore a fallback. Manual mode stays empty.
        health = engine_health()
        if health and health.get("loaded"):
            try:
                unload_agent_model()
            except Exception as cleanup:
                PREPARATION.fail(error)
                raise ModelStateError("Falló la carga y no se pudo liberar el modelo de respaldo: " + str(cleanup), 502) from None
        PREPARATION.fail(error)
        raise
    finally:
        done.set()
        watcher.join()
    # The model is loaded and nothing is running: give the reserve back until the first request needs it.
    if VRAM_AUTO:
        vram_policy.release_when_idle(ENGINE_PORT)
    return {**result, "loaded_model": target["id"], "loaded": True, "engine_online": True,
            "context": actual_context, "preparation": PREPARATION.snapshot(), "template": plantilla}



def _catalog_model(name):
    """The catalogue entry of `name` in the current engine (the loaded one when no name is given), or {}."""
    try:
        models = installed_models().get("data") or []
    except (OSError, ValueError, RuntimeError):
        return {}
    name = name or next((m.get("id") for m in models if m.get("current")), None)
    return next((m for m in models if m.get("id") == name), {})


def configure_model_draft(body):
    if not isinstance(body, dict) or not body.get("model"):
        raise ValueError("Selecciona un modelo.")
    target = selected_model(body.get("model"))
    health = engine_health()
    was_loaded = bool(health and health.get("loaded") and health.get("model") == target["id"])
    reload_model = body.get("reload") is True and was_loaded
    info, before, changed = draft_settings.save(target["config"], body.get("source", ""), body.get("tokens"))
    try:
        if reload_model:
            stop_engine()
            result = load_agent_model(target["id"])
            if isinstance(result, dict) and result.get("status") == "cancelled":
                return {"draft": info, "reloaded": False, "cancelled": True, "pending": False}
    except Exception:
        from model_import import _atomic_json
        _atomic_json(Path(target["config"]), before)
        raise
    return {"draft": info, "reloaded": reload_model, "pending": was_loaded and changed and not reload_model}


def start_engine(name=None):
    if name:
        config = selected_model(name)["config"]
    else:
        models = registry.discover(ROOT)
        available = next((model for model in models if model.get('status') != 'unavailable'), None)
        if available is None:
            raise ValueError('Añade un modelo compatible primero; Strata se iniciará al cargarlo.')
        config = available['config']
    ensure_engine(config)
    return {"status": "running", "engine_online": True}


def is_engine_process(process):
    expected = os.path.normcase(str((SOURCE_ROOT / "serve" / "server.py").resolve()))
    try:
        return ("strata-server" in process.cmdline() and Path(process.exe()).resolve()==Path(sys.executable).resolve()) or any(os.path.normcase(os.path.abspath(arg)) == expected for arg in process.cmdline()[1:] if not arg.startswith("--"))
    except Exception:
        return False


def stop_engine(force=False, clear_preparation=True):
    """Stop only the verified Strata server tree, including its model and MCP children."""
    import psutil
    pid = port_pid()
    process = None
    try:
        if pid:
            process = psutil.Process(pid)
        elif _SERVER_PROCESS is not None and _SERVER_PROCESS.poll() is None:
            process = psutil.Process(_SERVER_PROCESS.pid)
    except psutil.NoSuchProcess:
        process = None
    if process is None:
        # Windows can report PID 0 for a live listener. Never treat that as
        # proof that Strata stopped: recover only an unambiguous, verified
        # server tree with our exact script path and private port.
        candidates = {}
        for candidate in psutil.process_iter():
            try:
                args = candidate.cmdline()
                if not is_engine_process(candidate) or "--port" not in args:
                    continue
                if args[args.index("--port") + 1] != str(ENGINE_PORT):
                    continue
                parent = candidate.parent()
                root = parent if parent and is_engine_process(parent) else candidate
                candidates[root.pid] = root
            except (psutil.Error, OSError, ValueError, IndexError):
                continue
        if len(candidates) == 1:
            process = next(iter(candidates.values()))
        elif candidates or engine_health():
            raise RuntimeError("No se pudo identificar de forma segura el proceso de Strata. El motor sigue encendido.")
        else:
            if clear_preparation:
                PREPARATION.clear()
            return {"status": "stopped", "engine_online": False}
    if not is_engine_process(process):
        raise RuntimeError(f"El puerto interno {ENGINE_PORT} pertenece a otro programa; no se ha detenido.")
    if not force and engine_health():
        # The server refuses this when an inference is active; never kill it mid-answer.
        result = strata_post("/api/models/unload", {}, timeout=120)
        if result.get("status") == "busy":
            raise RuntimeError("Hay una respuesta en curso. Espera a que termine para apagar el motor.")
    parent = process.parent()
    if parent and is_engine_process(parent):
        process = parent  # Include the virtualenv's Python launcher, when present.
    result = subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, encoding="utf-8", errors="replace", timeout=30, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if result.returncode and process.is_running():
        raise RuntimeError("No se pudo detener Strata.")
    deadline = time.monotonic() + 10
    while port_pid() and time.monotonic() < deadline:
        time.sleep(.2)
    if port_pid() or engine_health():
        raise RuntimeError("Strata sigue cerrándose. Comprueba el estado en unos segundos.")
    if clear_preparation:
        PREPARATION.clear()
    return {"status": "stopped", "engine_online": False}


def current_model():
    try:
        m = http_json(STRATA + "/api/models", timeout=10)
        for e in m.get("models", []):
            if e.get("current"):
                return e.get("id"), e.get("config")
    except Exception:
        pass
    try:
        return http_json(STRATA + "/health", timeout=5).get("model"), None
    except Exception:
        return None, None


def port_pid(port=ENGINE_PORT):
    try:
        out = subprocess.check_output(["netstat", "-ano"], text=True, encoding="utf-8", errors="replace", timeout=10, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        for line in out.splitlines():
            # A listening TCP socket has no remote end (0.0.0.0:0 or [::]:0). The state word itself is
            # translated by Windows ("ESCUCHANDO", "ABHÖREN"…), so it is not looked for.
            parts = line.split()
            if (len(parts) == 5 and parts[0].upper() == "TCP" and parts[1].rsplit(":", 1)[-1] == str(port)
                    and parts[2] in ("0.0.0.0:0", "[::]:0") and parts[4].isdigit()):
                return int(parts[4])
    except Exception:
        pass
    return None


def wait_health(timeout=240):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            if http_json(STRATA + "/health", timeout=3).get("status") == "ok":
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def set_context_for(cfg_path, tokens):
    """Aplica el contexto pedido y la politica de VRAM a UN config (el del modelo cargado).

    Antes se reescribian los 18 configs: cambiar el contexto de un modelo cambiaba el de
    todos los que no estan cargados, y sus reservas quedaban sin sentido.
    """
    kv = kv_of(cfg_path)
    try:
        with open(str(cfg_path), encoding="utf-8-sig") as f:
            a = json.load(f).get("args") or []
        cur = int(a[a.index("--vram-reserve-mib") + 1]) if "--vram-reserve-mib" in a else None
    except Exception:
        cur = None
    p = vram_policy.plan(tokens, kv, cur)
    return p, vram_policy.apply_to_config(str(cfg_path), p)


def kv_of(cfg_path):
    try:
        with open(str(cfg_path), encoding="utf-8-sig") as f:
            a = json.load(f).get("args") or []
        return a[a.index("--kv") + 1] if "--kv" in a else "fp16"
    except Exception:
        return "fp16"


def start_server(cfg, lazy=False):
    global _SERVER_PROCESS
    # A model added from a list is only registered: its tokenizer is extracted before its first load. Starting
    # the engine with that model ("Encender motor", or a start that picked it) skipped the step, and the
    # server refused to start ("the model's tokenizer is missing"). Every start finishes it first; once done
    # this only reads the config.
    from model_import import prepare_local_model
    prepare_local_model(cfg)
    argv = command("strata-server", "--engine", "strata",
               "--config", str(cfg), "--host", "127.0.0.1", "--port", str(ENGINE_PORT), "--mcp-config", WEB_MCP)
    if lazy:
        argv.append("--lazy")
    env = os.environ.copy()
    env.setdefault("POLY_DATE_INJECT", "1")
    flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    from runtime_paths import log_for_append
    with log_for_append(SERVER_LOG).open("a", encoding="utf-8") as log:
        _SERVER_PROCESS = subprocess.Popen(argv, cwd=str(ROOT), creationflags=flags, env=env,
                                           stdin=subprocess.DEVNULL, stdout=log, stderr=log)
    return _SERVER_PROCESS


def wait_port_free(port=ENGINE_PORT, seconds=40):
    """Espera a que el puerto del motor se libere de verdad.

    Sin esto pasaba: `taskkill` manda, pero el proceso viejo tarda en morir; se lanzaba el
    servidor nuevo, fallaba con "port 8082 is already in use", y `wait_health` contestaba
    OK por culpa del VIEJO, que seguia con el contexto anterior. El cambio de contexto
    parecia aplicado y no lo estaba.
    """
    t0 = time.time()
    while time.time() - t0 < seconds:
        if port_pid(port) is None:
            return True
        time.sleep(0.5)
    return False


def kill_server_tree():
    """MATa al servidor y a su motor (el engine es hijo; sin /T puede quedar con la VRAM)."""
    pid = port_pid()
    if not pid:
        return False
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, encoding="utf-8", errors="replace", timeout=30, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    return True


def count_local_prompt_tokens(messages, tools=None, model_id=None, engine_port=ENGINE_PORT):
    """Exact prompt token count from Strata's /v1/messages/count_tokens endpoint, or None when offline."""
    from remote_protocols import DEFAULT_ANTHROPIC_VERSION, claude_payload
    try:
        req = claude_payload({'model': str(model_id or 'strata'),
                              'messages': messages, **({'tools': tools} if tools else {})},
                             DEFAULT_ANTHROPIC_VERSION)
        req.pop('max_tokens', None); req.pop('stream', None); req.pop('tool_choice', None)
    except Exception:
        return None
    try:
        connection = http.client.HTTPConnection("127.0.0.1", engine_port, timeout=10)
        try:
            connection.request("POST", "/v1/messages/count_tokens",
                               json.dumps(req, ensure_ascii=False).encode(),
                               {"Content-Type": "application/json", "Accept": "application/json"})
            resp = connection.getresponse()
            raw = resp.read(256 * 1024).decode("utf-8", "replace")
            if resp.status != 200:
                return None
            data = json.loads(raw)
            val = data.get("input_tokens")
            return val if isinstance(val, int) and not isinstance(val, bool) and val >= 0 else None
        finally:
            connection.close()
    except Exception:
        return None


def _estimate_compacted_tokens(summary, method_label, kept_messages=None, token_counter=None):
    """Token size of the post-compaction history ([checkpoint] + kept_messages) for the context meter."""
    compacted = [
        {"role": "user", "content": f"Compressed prior context ({method_label}):\n\n{summary}"},
        {"role": "assistant", "content": "Understood. I will continue using this compressed context."},
    ]
    if isinstance(kept_messages, list) and kept_messages:
        compacted.extend(kept_messages)
    if token_counter is not None:
        try:
            counted = token_counter(compacted, None)
            if isinstance(counted, int) and counted > 0:
                return counted
        except Exception:
            pass
    try:
        return max(1, int(len(json.dumps(compacted, ensure_ascii=False)) / 3.5))
    except Exception:
        return max(1, int(len(str(summary or "")) / 3.5))


def _apply_compact_thinking(payload, model_id, kind='strata'):
    """Turn off thinking cleanly for the loaded model's template while keeping no_date=True."""
    payload["chat_template_kwargs"] = {"no_date": True, "enable_thinking": False}
    try:
        if model_id and callable(globals().get("selected_model")):
            import thinking_policy
            entry = selected_model(model_id)
            if isinstance(entry, dict) and entry.get("config"):
                info = thinking_policy.capability(entry, kind)
                if info.get("mode") != "fixed":
                    thinking_policy.apply(payload, "none", info)
                    payload.setdefault("chat_template_kwargs", {})["no_date"] = True
    except Exception:
        pass


def compact_local_context(model_id, messages, instructions=None, engine_port=ENGINE_PORT,
                          *, context_limit=None, kept_messages=None):
    from remote_protocols import (
        COMPACT_INSTRUCTIONS, clean_compaction_summary, compact_chunks, default_user_agent,
    )
    import app_updates
    window = _entero(context_limit) or (ventana_contexto() if engine_port == ENGINE_PORT else 0)
    counter = (lambda m, t=None: count_local_prompt_tokens(m, t, model_id=model_id, engine_port=engine_port)) if engine_port == ENGINE_PORT else None
    prompt = instructions or COMPACT_INSTRUCTIONS
    chunks = compact_chunks(messages, window_tokens=window, token_counter=counter, instructions=prompt)
    if not chunks:
        raise ValueError("No hay historial suficiente para comprimir.")
    max_tokens = min(4096, max(768, window // 6)) if window else 2048

    def _run_pass(user_text):
        payload = {
            "model": model_id,
            "stream": False,
            "max_tokens": max_tokens,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": user_text},
            ],
        }
        _apply_compact_thinking(payload, model_id, 'strata')
        connection = http.client.HTTPConnection("127.0.0.1", engine_port, timeout=600)
        try:
            connection.request("POST", "/v1/chat/completions", json.dumps(payload, ensure_ascii=False).encode(),
                               {"Content-Type": "application/json", "Accept": "application/json",
                                "Accept-Encoding": "identity", "User-Agent": default_user_agent(app_updates.VERSION)})
            response = connection.getresponse()
            raw = response.read(4 * 1024 * 1024).decode("utf-8", "replace")
            if response.status != 200:
                raise ValueError(f"Error del motor ({response.status}): {raw[:400]}")
            data = json.loads(raw)
            choice = (data.get("choices") or [None])[0] or {}
            msg = choice.get("message") or {}
            return clean_compaction_summary(msg.get("content") or "", msg.get("reasoning_content") or ""), data.get("usage")
        finally:
            connection.close()

    running = ""
    last_raw_usage = None
    for chunk in chunks:
        prefix = f"Previous summary so far:\n{running}\n\nAdditional conversation history to merge and compress:\n\n" if running else "Conversation history to compress:\n\n"
        summary, last_raw_usage = _run_pass(prefix + chunk)
        if not summary:
            raise ValueError("El modelo no devolvió texto al comprimir el contexto.")
        running = summary

    usage = None
    if isinstance(last_raw_usage, dict) and isinstance(last_raw_usage.get("prompt_tokens"), int):
        usage = {"prompt_tokens": last_raw_usage["prompt_tokens"],
                 "completion_tokens": int(last_raw_usage.get("completion_tokens") or 0)}
    method_label = "Resumen con modelo local"
    post_tokens = _estimate_compacted_tokens(running, method_label, kept_messages, token_counter=counter or PROMPT_TOKEN_COUNTER)
    return {"ok": True, "method": "local_chat_completions", "method_label": method_label,
            "summary": running, **({"usage": usage} if usage else {}),
            "post_usage": {"prompt_tokens": post_tokens, "completion_tokens": 0}}


def change_context(tokens, name=None):
    """Save the selected model's context and preserve the engine's loaded state."""
    health = engine_health()
    if health is None and port_pid():
        raise ModelStateError("El motor no responde. Espera a que termine su operación.", 503)
    current, current_cfg = current_model() if health else (None, None)
    loaded = bool(health and health.get("loaded"))
    if loaded and not current:
        raise ModelStateError("No se pudo identificar el modelo en memoria.", 503)

    target = selected_model(name) if name else None
    cfg = target["config"] if target else current_cfg or DEFAULT_CONFIG
    model = target["id"] if target else current
    if model is None:
        model = json.loads(Path(cfg).read_text(encoding="utf-8-sig")).get("model_name")
    # The server caches the active config even when unloaded. Refresh only that
    # config, using a lazy startup so an empty engine stays empty.
    refresh = bool(health and model == current)
    reload_model = refresh and loaded
    plan, info = set_context_for(cfg, tokens)
    stopped = False
    try:
        if refresh:
            stop_engine()
            stopped = True
            ensure_engine(cfg)
            if reload_model:
                strata_post("/api/models/load", {"model": model}, timeout=900)
                ready = engine_health()
                if not ready or not ready.get("loaded") or ready.get("model") != model or engine_context() != tokens:
                    raise RuntimeError("El motor no confirmó el modelo y contexto solicitados.")
    except Exception as error:
        vram_policy.restore_config(info)
        if stopped:
            try:
                stop_engine(force=True)
                ensure_engine(cfg)
                if reload_model:
                    strata_post("/api/models/load", {"model": model}, timeout=900)
            except Exception as rollback:
                raise RuntimeError(f"Contexto anterior restaurado en disco. No se pudo recuperar el motor: {rollback}") from error
        raise

    now = vram_policy.current(ENGINE_PORT) if reload_model else {}
    return {"status": "ok", "context": tokens, "model": model, "plan": plan,
            "reloaded": reload_model, "engine_online": health is not None,
            "engine": {"expert_slots": now.get("expert_slots"), "reserve_mib": now.get("reserve_mib"),
                       "vram_free_mib": now.get("vram_free_mib"), "context": tokens if reload_model else None}}


def engine_context():
    """El contexto que el motor tiene de verdad, para no fiarse de un health de otra copia."""
    try:
        st = http_json(STRATA + "/v1/status", timeout=8)
        return (st.get("context") or {}).get("native") or None
    except Exception:
        return None


def set_vram_reserve(reserve_mib):
    """`POST /v1/vram` en el motor: recolma la cache de expertos sin reiniciar nada."""
    out = vram_policy.resize(ENGINE_PORT, reserve_mib)
    vram_policy.set_manual(reserve_mib, clamp=False)  # kept while this model stays loaded
    return {"status": "ok", "applied": out, "plan_16k_128k": [
        {"context": t, "reserve_mib": vram_policy.reserve_for(t)} for t in (16384, 32768, 65536, 98304, 131072)]}


LANGUAGE_RULE = "Reply in the language of the user's latest message, even when tool results or web pages use another language."


def _web_choice_rule(names):
    """Say which available tool is for web search, without naming a disabled one."""
    if names <= {'web_search', 'web_visit'}:
        return ''
    parts = []
    if 'web_search' in names:
        parts.append('For web lookups, use search__web_search first.')
        if 'web_visit' in names:
            parts.append('Read the chosen results with search__web_visit.')
    elif 'browser' in names:
        parts.append('For a web query, use pc__browser action="search" first (Google by default).')
    if 'browser' in names and 'web_search' in names:
        parts.append('Use pc__browser for interactive pages or when a search or HTTP request is blocked.')
    if 'http_request' in names:
        parts.append('web__http_request is for a known URL or API, not a web search engine. Never use it for a web search.')
    return ' '.join(parts)


_PATH_PARAM_KEYS = {'path', 'paths', 'save_path', 'destination', 'source', 'directory', 'filename'}
_PATH_BEARING_TOOLS = {
    'fs_list', 'fs_read', 'doc_read', 'fs_write', 'fs_edit', 'fs_copy', 'fs_search', 'fs_manage',
    'web_render', 'draft_resume', 'file_history', 'code_check', 'project_map',
    'browser', 'http_request', 'download', 'ocr_image',
}


def _has_path_arguments(function):
    """True when a model-facing tool accepts a filesystem destination or source."""
    props = ((function or {}).get('parameters') or {}).get('properties') or {}
    return isinstance(props, dict) and any(key in props for key in _PATH_PARAM_KEYS)


def tool_rule(tools, full_access=False, deferred=None):
    """Say where the model works and how tools are called, matching what is actually declared in `tools`."""
    full_names = {t["function"]["name"] for t in tools or []}
    if not full_names:
        return ""
    if deferred is None:
        # Preserve the legacy bridge-only shape for callers that do not pass the explicit flag;
        # the chat loop always passes it so dormant bridges in direct mode stay out of the rule.
        deferred = "tools__search" in full_names and "tools__call" in full_names
    memory_on = 'memory__save' in full_names
    if deferred:
        resident_direct = sorted(n for n in full_names if n not in ("tools__search", "tools__call") and n not in DIFERIDAS)
        pool = {t["function"]["name"] for t in (tools or []) if t["function"]["name"] in DIFERIDAS} or set(DIFERIDAS)
        parts = [_deferred_rule(resident_direct)]
        path_context = bool(pool & _PATH_BEARING_TOOLS) or any(_has_path_arguments(fn) for fn in DIFERIDAS.values())
        if path_context:
            parts.append("Paths: Windows relative to working folder (notes.txt)" + (" or absolute (C:/...)" if full_access else "") + ", never POSIX /tmp/... or /workspace/... paths.")
        if "skills__skill" in pool:
            parts.append("Skills/procedures via tools__call: skills__skill action save/list/view"
                         + (" (not memory notes)." if memory_on else "."))
        if "agent__goal" in pool:
            parts.append("Chat goal via tools__call: agent__goal action set/get/pause/resume/complete/clear "
                         "(status only via matching action, clean text in goal"
                         + ("; not memory notes)." if memory_on else ")."))
        if "agent__plan" in pool:
            parts.append("Chat plan via tools__call: agent__plan todos=[{content,status}]"
                         + (" (not memory notes)." if memory_on else ".")
                         + " Keep it current: after each step mark it completed and the next in_progress; do not wait until the end.")
        if "agent__schedule" in pool:
            parts.append("Reminders via tools__call: agent__schedule action create (never cron/schtasks/scripts).")
        if "agent__ask_user" in pool:
            parts.append("User answers via tools__call: agent__ask_user (question+options or questions array), never plain text.")
        if "pc__fs_write" in pool:
            parts.append("pc__fs_write creates or replaces files via tools__call instead of only showing the code in your reply; check with code_check or web_render.")
        if any(str(name).startswith("computer__") for name in pool):
            parts.append("Computer control: when you will not use the computer again in this task, run computer__release via tools__call."
                         + COMPUTER_USE_TIPS)
        if "search__web_search" in pool:
            parts.append("Web search: find search tools via tools__search and run via tools__call instead of guessing.")
        if "web__http_request" in pool:
            parts.append("Never use http_request for web search.")
        if pool & _PATH_BEARING_TOOLS or any(str(name).startswith("computer__") for name in pool):
            parts.append(IMAGE_REPLY_RULE)
        parts.append(PROGRESS_RULE)
        return " ".join(parts)
    direct_full_names = full_names - _BRIDGE_TOOL_NAMES
    names = {name.split("__")[-1] for name in direct_full_names if name != "agent__ask_user"}
    if not direct_full_names:
        return ""
    full_names = direct_full_names
    extra = []
    if "agent__ask_user" in full_names:
        extra.append('Need user input? Call agent__ask_user (never plain text): question+options or questions=[{question,options}].')
    if "agent__schedule" in full_names:
        extra.append('Schedules/reminders: agent__schedule action="create" (never cron/schtasks/scripts).')
    if "skills__skill" in full_names:
        extra.append('Skills/procedures: skills__skill save/list/view'
                     + (', not memory notes.' if memory_on else '.'))
    if "agent__plan" in full_names:
        extra.append('Chat checklist: agent__plan todos=[{content,status}]'
                     + (' (not memory/table).' if memory_on else ' (not only a table).')
                     + ' Keep it current: mark each finished step completed and the next in_progress; do not wait until the end.')
    if "agent__goal" in full_names:
        extra.append('Chat goal: agent__goal set/get/pause/resume/complete/clear'
                     + (' (not memory)' if memory_on else '')
                     + '; clean text in goal, status only via pause/resume/complete.')
    if "agent__subagent" in full_names:
        extra.append('Delegate: agent__subagent spawns a real child AI agent, not a script.')
    if "memory__save" in full_names:
        extra.append('Memory writes: call memory__save (add; replace/remove need old_text), confirm only on success.')
    if any(str(name).startswith("computer__") for name in full_names):
        extra.append('Computer control: call computer__release when done.'
                     + COMPUTER_USE_TIPS)
    path_context = bool(names & _PATH_BEARING_TOOLS) or any(
        _has_path_arguments(t.get('function')) for t in (tools or []))
    rule = _tool_rule(names, full_access, path_context) if names else ""
    choice = _web_choice_rule(names) if names else ""
    show_images = not (names and names <= {"web_search", "web_visit"})
    tail = (REQUIRED_FIELDS_RULE, IMAGE_REPLY_RULE, PROGRESS_RULE) if show_images else (REQUIRED_FIELDS_RULE, PROGRESS_RULE)
    return " ".join(part for part in (rule, choice, *extra, *tail) if part)


PROGRESS_RULE = ("Before each tool group write one short sentence on what you are doing/found (not repeated in final reply).")

IMAGE_REPLY_RULE = ("Show images with ![desc](path) (optional {size=large|small}). 2+ on consecutive lines as their own paragraph = gallery. All open in viewer.")

REQUIRED_FIELDS_RULE = ("Send all Required fields plus action-required fields.")


def _deferred_rule(resident_direct=()):
    """How to run tools that are not declared directly, listing exact names and required fields."""
    direct = ("Direct (not via tools__call): " + ", ".join(resident_direct) + ". ") if resident_direct else ""
    manifest_rows = []
    for name, fn in sorted(DIFERIDAS.items()):
        schema = (fn or {}).get('parameters') if isinstance((fn or {}).get('parameters'), dict) else {}
        props = schema.get('properties') if isinstance(schema.get('properties'), dict) else {}
        required = [k for k in (schema.get('required') or []) if k in props]
        shown = [k + '*' for k in required]
        if 'action' in props and 'action' not in required:
            shown.insert(0, 'action')
        has_extra = any(k not in required and k != 'action' for k in props)
        if shown:
            sig = ', '.join(shown) + (',...' if has_extra else '')
        elif has_extra:
            sig = '...'
        else:
            sig = ''
        manifest_rows.append('%s(%s)' % (name, sig))
    manifest = ('On-demand (*=required; for any tool with ..., call tools__search(query="<exact tool name>") '
                'first so you do not guess fields): ' + '; '.join(manifest_rows) + '.') if manifest_rows else ''
    ex_name, ex_args = '', {}
    if 'pc__fs_read' in DIFERIDAS:
        ex_name, ex_args = 'pc__fs_read', {'path': 'notes.txt'}
    else:
        for cand in sorted(DIFERIDAS):
            cprops = ((DIFERIDAS[cand] or {}).get('parameters') or {}).get('properties') or {}
            if 'path' in cprops:
                ex_name, ex_args = cand, {'path': 'notes.txt'}
                break
        if not ex_name and DIFERIDAS:
            ex_name = sorted(DIFERIDAS)[0]
            params_s = (DIFERIDAS[ex_name] or {}).get('parameters') or {}
            props = params_s.get('properties') or {}
            req = [k for k in (params_s.get('required') or []) if isinstance(k, str) and k in props]
            ex_args = {req[0]: ('web search' if 'query' in req[0] else 'text')} if req else ({'query': 'web search'} if 'query' in props else {})
    example_str = (' Ex: tools__call ' + json.dumps({'name': ex_name, 'arguments': ex_args}, ensure_ascii=False) + '.') if ex_name else ' Use tools__search first.'
    return (
        direct + manifest
        + " Run via tools__call(name, arguments) with all * fields."
        + example_str
    )


def _tool_rule(names, full_access, has_paths=None):
    if names and names <= {"web_search", "web_visit"}:
        return ("Use the web tools listed above when an answer needs current or outside information. "
                "Search and read the sources instead of guessing. Otherwise answer directly.")
    fs_names = {"fs_list", "fs_read", "doc_read", "fs_write", "fs_edit", "fs_copy", "fs_search", "fs_manage"}
    if not (names & fs_names):
        base = "When the user's request needs a tool listed above, call it instead of describing what you would do."
        if not has_paths:
            return base
        scope = (
            "Paths on this Full-PC machine may be relative to the working folder or absolute anywhere on the PC; never use POSIX /tmp/... or /workspace/... paths."
            if full_access else
            "Paths are relative to the working folder; never use absolute or POSIX /tmp/... or /workspace/... paths."
        )
        return scope + ' ' + base
    scope = (
        "You have full-PC access on the user's computer through the tools above. File tools accept relative "
        "paths in the working folder and absolute paths anywhere on the PC (e.g. C:\\Users\\...). "
        "Never use POSIX /tmp/... or /workspace/... paths."
        if full_access else
        "You work inside a folder on the user's computer through the tools above. File tools take paths "
        "relative to that working folder (e.g. notes.txt or src/app.py). Never use POSIX /tmp/... or /workspace/... paths."
    )
    if "fs_write" not in names:
        return (scope + " When the user's request needs one of them, "
                "call it instead of describing what you would do.")
    verify = [n for n in ("code_check", "web_render") if n in names]
    rule = (scope + " When the user asks you to create, save or change a file, use the tools instead of only "
            "showing the code in your reply. pc__fs_write creates or replaces a file"
            + (", and pc__fs_edit changes part of one" if "fs_edit" in names else "") + ".")
    if verify:
        rule += " After writing, check it with " + " or ".join(verify) + " and fix what the check reports."
    return rule + " Then briefly tell the user what you created and what the check showed."


_CREATE_VERB = re.compile(r"\b(crea|cre[aá]|cr[eé]alo|genera|guarda|escribe|haz|create|make|write|save|generate|"
                          r"cria|gera|salva|escreve|cr[eé]e|[eé]cris|enregistre|g[eé]n[eè]re|erstell\w*|schreib\w*|speicher\w*)\b", re.I)
_FILE_NAME = re.compile(r"(?<![\w/\\.-])([\w-]+(?:[/\\][\w-]+)*\.(?:html?|css|m?js|ts|jsx|tsx|py|json|md|txt|csv|xml|svg|java|c|cpp|h|rs|go|"
                        r"sh|ps1|bat|cmd|ya?ml|toml|sql|ini|cfg))\b", re.I)


def archivo_no_creado(messages, tools, reply):
    """Name of the file the user asked for when the reply shows code but no file tool ran this turn."""
    names = {t["function"]["name"].split("__")[-1] for t in tools or []}
    if "fs_write" not in names or "```" not in (reply or ""):
        return None
    last = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=None)
    if last is None:
        return None
    text = messages[last].get("content")
    text = text if isinstance(text, str) else " ".join(p.get("text", "") for p in text or [] if isinstance(p, dict))
    if not _CREATE_VERB.search(text):
        return None
    for message in messages[last + 1:]:
        for call in message.get("tool_calls") or []:
            if (call.get("function") or {}).get("name", "").split("__")[-1] in ("fs_write", "fs_edit", "fs_copy", "fs_manage"):
                return None
    match = _FILE_NAME.search(text)
    return match.group(1) if match else None


def language_rule(messages=None):
    return LANGUAGE_RULE


def date_line():
    now = datetime.datetime.now()
    # Labelled as a system note: right after "…with the text: X" a small model copied the bare
    # "[Fecha y hora actual: …]" into the file it was asked to write (seen 2026-11-12).
    return f"[System note, not part of the user's message: current date and time {now.strftime('%Y-%m-%d %H:%M')} ({DIAS[now.weekday()]})]"


def with_date(messages, conversation_id=None):
    """Attach a stable date note to user turns without breaking the prompt cache across turns.

    Earlier user turns keep the exact date note they were originally sent with (remembered per
    conversation in SYSTEM_PROMPTS) so turns 1..N-1 remain byte-for-byte identical on turn N,
    preserving >98% prompt cache hit rates on long API and local conversations.
    """
    out = [dict(m) if isinstance(m, dict) else m for m in messages]
    now_block = date_line()
    user_indices = [i for i, m in enumerate(out) if isinstance(m, dict) and m.get("role") == "user"]
    if not user_indices:
        return out
    last_pos = len(user_indices) - 1
    for turn_idx, msg_idx in enumerate(user_indices):
        m = out[msg_idx]
        c = m.get("content")
        if not isinstance(c, str):
            continue
        if "[System note, not part of the user's message: current date and time " in c:
            continue
        if turn_idx == last_pos:
            block = prompt_cache.SYSTEM_PROMPTS.stable_user_date(conversation_id, turn_idx, now_block) if conversation_id else now_block
            if not c.rstrip().endswith(block):
                m["content"] = c + "\n\n" + block
        elif conversation_id:
            prev_block = prompt_cache.SYSTEM_PROMPTS.get_user_date(conversation_id, turn_idx)
            if isinstance(prev_block, str) and prev_block and not c.rstrip().endswith(prev_block):
                m["content"] = c + "\n\n" + prev_block
    return out


_DISK = {"t": 0.0, "read": 0, "write": 0}


PROMPT_TOKEN_COUNTER = None   # (messages, tools) -> exact prompt tokens or None; set by the desktop runtime


def exact_tool_tokens(tools, tpath=None):
    """Tokens the tool block adds to a prompt, counted for real, or None when nothing can count them."""
    if not tools:
        return 0
    probe = [{"role": "user", "content": "hola"}]
    try:
        if PROMPT_TOKEN_COUNTER:
            without, with_tools = PROMPT_TOKEN_COUNTER(probe, None), PROMPT_TOKEN_COUNTER(probe, tools)
            if isinstance(without, int) and isinstance(with_tools, int):
                return max(0, with_tools - without)
            return None
        if tpath:
            counted = tool_cost.coste(probe, tools, tpath)
            return counted if counted > 0 else None   # (0: the template could not be rendered)
    except Exception:
        return None
    return None


def context_usage(metrics, loaded):
    """Measured prompt + output tokens; cache reuse is already part of the prompt."""
    engine = metrics.get("engine") or {}
    live = metrics.get("live") or {}
    requests = metrics.get("requests") or []
    limit = engine.get("context") or engine.get("max_context")
    limit = int(limit) if isinstance(limit, (int, float)) and limit > 0 else None
    prompt = generated = source = None
    if loaded:
        # The request being answered, when the engine reports its prompt count; otherwise the last
        # measured request (an engine that counts the prompt only at the end), never an estimate.
        if live.get("state") in ("reading", "generating", "decoding") and isinstance(live.get("prompt_tokens"), (int, float)):
            prompt = live.get("prompt_tokens")
            generated = live.get("generated") or 0
            source = "live"
        elif requests:
            last = requests[0]
            prompt = last.get("prompt_tokens")
            generated = last.get("output_tokens")
            source = "last"
    known = all(isinstance(value, (int, float)) and value >= 0 for value in (prompt, generated))
    used = int(prompt) + int(generated) if known else None
    return {"used": used, "limit": limit,
            "percent": round(used * 100 / limit, 1) if used is not None and limit else None,
            "prompt_tokens": int(prompt) if known else None,
            "completion_tokens": int(generated) if known else None,
            "source": source if known else None}


def create_agent_hub():
    from extensions import enabled_configs, RESERVED
    # Legacy custom entries are imported disabled by extensions.configs(). Never
    # start them directly from mcp.json, especially when sandbox is selected.
    block=json.loads(Path(MCP_CONFIG).read_text(encoding='utf-8-sig'))
    servers={name:cfg for name,cfg in (block.get('mcpServers') or {}).items() if name in RESERVED}
    if ACCESS.snapshot()['mode']=='full_pc':servers.update(enabled_configs())
    else:enabled_configs()  # Import legacy entries without enabling them.
    hub = hub_from_config({'mcpServers':servers})
    if hub:
        # Keep the full returned text for inspection. The model's cap is separate.
        hub.settings["max_result_chars"] = 0
        hub.settings["max_rounds"] = 50
        for name in ('pc','web','autobrowser'):
            if name in hub.servers:hub.servers[name].cfg.setdefault('env', {})['STRATA_PC_ACCESS_KEY'] = PC_ACCESS_KEY
    return hub


LAST_TURN_LOCK = threading.Lock()
LAST_TURN_METRICS = None


def record_turn_timings(model, turn_timings):
    """Aggregate real engine timings for a completed turn so Rendimiento matches the message footer."""
    global LAST_TURN_METRICS
    items = [t for t in (turn_timings or []) if isinstance(t, dict)]
    if not items or not model:
        return
    num = lambda d, k: float(d[k]) if isinstance(d.get(k), (int, float)) and not isinstance(d.get(k), bool) and d[k] >= 0 else None
    gen_n = gen_ms = prompt_n = prompt_ms = 0.0
    last_dec = last_pre = None
    for t in items:
        dec = num(t, "predicted_per_second")
        pre = num(t, "prompt_per_second")
        if dec and 0 < dec < 1e9:
            last_dec = dec
        if pre and 0 < pre < 1e9:
            last_pre = pre
        pn, pms = num(t, "prompt_n"), num(t, "prompt_ms")
        gn, gms = num(t, "predicted_n"), num(t, "predicted_ms")
        if pn is not None:
            prompt_n += pn
        if pms is not None:
            prompt_ms += pms
        elif pn and pre and pre > 0:
            prompt_ms += pn / pre * 1000.0
        if gn is not None:
            gen_n += gn
        if gms is not None:
            gen_ms += gms
        elif gn and dec and dec > 0:
            gen_ms += gn / dec * 1000.0
    if len(items) == 1:
        decode = last_dec
        prefill = last_pre
    else:
        decode = round(gen_n / (gen_ms / 1000.0), 1) if gen_n > 0 and gen_ms > 0 else last_dec
        prefill = round(prompt_n / (prompt_ms / 1000.0), 1) if prompt_n > 0 and prompt_ms > 0 else last_pre
    if decode is None and prefill is None:
        return
    with LAST_TURN_LOCK:
        LAST_TURN_METRICS = {
            "model": model,
            "decode": decode,
            "prefill": prefill,
            "prompt_ms": round(prompt_ms, 1) if prompt_ms > 0 else None,
            "prompt_read": int(round(prompt_n)) if prompt_n > 0 else None,
            "raw_decode": last_dec,
            "raw_prefill": last_pre,
        }


def apply_turn_last_metrics(out):
    """Keep Rendimiento's idle `last` synced with the completed chat turn across all engines."""
    global LAST_TURN_METRICS
    if not isinstance(out, dict) or not out.get("loaded"):
        return out
    state = ((out.get("live") or {}).get("state") or "")
    if state in ("reading", "generating", "decoding"):
        return out
    with LAST_TURN_LOCK:
        snap = dict(LAST_TURN_METRICS) if LAST_TURN_METRICS else None
    if not snap or snap.get("model") != out.get("model"):
        return out
    last = out.setdefault("last", {})
    cur_dec = last.get("decode")
    cur_pre = last.get("prefill")
    # If the engine's latest single request still matches the turn's last round (or engine reported nothing
    # newer), surface the exact turn metrics matching the message footer; otherwise yield to newer requests.
    dec_match = (cur_dec is None or snap["raw_decode"] is None or abs(float(cur_dec) - float(snap["raw_decode"])) <= 0.15)
    pre_match = (cur_pre is None or snap["raw_prefill"] is None or abs(float(cur_pre) - float(snap["raw_prefill"])) <= 0.5)
    if dec_match and pre_match:
        if snap.get("decode") is not None:
            last["decode"] = snap["decode"]
        if snap.get("prefill") is not None:
            last["prefill"] = snap["prefill"]
        if snap.get("prompt_ms") is not None:
            last["prompt_ms"] = snap["prompt_ms"]
        if snap.get("prompt_read") is not None:
            last["prompt_read"] = snap["prompt_read"]
    else:
        with LAST_TURN_LOCK:
            if LAST_TURN_METRICS and LAST_TURN_METRICS.get("model") == snap.get("model"):
                LAST_TURN_METRICS = None
    return out


STATS_COND = threading.Condition()
STATS_SEQ = 0
_LAST_STATUS_LOCK = threading.Lock()
_LAST_STATUS_CACHE = None


def notify_stats():
    """Wake any open /api/stats/stream subscribers immediately (0 ms wait)."""
    global STATS_SEQ
    with STATS_COND:
        STATS_SEQ += 1
        STATS_COND.notify_all()


def stats():
    global _LAST_STATUS_CACHE
    out = {"preparation": PREPARATION.snapshot()}
    try:
        m = http_json(STRATA + "/metrics", timeout=3)
    except Exception:
        m = {}
    eng = m.get("engine") or {}
    live = m.get("live") or {}
    reqs = m.get("requests") or []
    last = reqs[0] if reqs else {}
    if eng and live.get("state"):
        out["engine_online"] = True
        out["loaded"] = live.get("state") != "unloaded" and bool(eng.get("model"))
        out["model"] = eng.get("model")
    else:
        try:
            h = http_json(STRATA + "/health", timeout=2)
            out["engine_online"] = True
            out["loaded"] = bool(h.get("loaded"))
            out["model"] = h.get("model")
        except Exception:
            out["loaded"] = False
            out["engine_online"] = False
    lt = {}
    if out.get("loaded"):
        totals = m.get("totals") or {}
        cache_key = (id(http_json), out.get("model"), totals.get("requests"), len(reqs), last.get("time"), last.get("decode_tok_s"))
        with _LAST_STATUS_LOCK:
            cached = _LAST_STATUS_CACHE if _LAST_STATUS_CACHE and _LAST_STATUS_CACHE[0] == cache_key else None
        if cached is not None:
            lt = cached[1]
        elif totals.get("requests") != 0 or reqs:
            try:
                st = http_json(STRATA + "/v1/status", timeout=2)
            except Exception:
                st = {}
            lt = st.get("last_timings") if isinstance(st, dict) and isinstance(st.get("last_timings"), dict) else {}
            if lt:
                with _LAST_STATUS_LOCK:
                    _LAST_STATUS_CACHE = (cache_key, lt)
    else:
        with _LAST_STATUS_LOCK:
            _LAST_STATUS_CACHE = None
    num = lambda value: value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
    out["model"] = out.get("model") or eng.get("model")
    out["context"] = eng.get("context") or eng.get("max_context")
    out["context_usage"] = context_usage(m, out["loaded"])
    out["live"] = {"state": live.get("state"), "tok_s": live.get("tok_s"),
                   "mean": live.get("tok_s_mean"), "prefill": live.get("prefill_tok_s_mean"),
                   "generated": live.get("generated"), "prompt_tokens": live.get("prompt_tokens"),
                   "prompt_read": live.get("prompt_read"), "prompt_total": live.get("prompt_total")}
    # Prefer Strata's exact /v1/status last_timings (identical to SSE timings) before /metrics fallback.
    out["last"] = {"decode": num(lt.get("predicted_per_second")) if num(lt.get("predicted_per_second")) is not None else last.get("decode_tok_s"),
                   "prompt_ms": num(lt.get("prompt_ms")) if num(lt.get("prompt_ms")) is not None else last.get("prompt_ms"),
                   "prompt_read": num(lt.get("prompt_n")) if num(lt.get("prompt_n")) is not None else last.get("prompt_read"),
                   "prefill": num(lt.get("prompt_per_second")) if num(lt.get("prompt_per_second")) is not None else (last.get("prompt_per_second") or last.get("prefill_tok_s")),
                   "hit": last.get("hit_rate"), "file_mb": last.get("file_mb")}
    vr = eng.get("vram") or {}
    out["expert"] = {"slots": eng.get("expert_slots"), "mib": eng.get("expert_cache_mib"),
                     "reserve_mib": vr.get("reserve_mib"), "free_mib": vr.get("vram_free_mib"),
                     "slots_full": vr.get("expert_slots_full"), "mib_full": vr.get("expert_cache_full_mib")}
    measured = hardware_stats.snapshot()
    out.update(measured)
    hardware = m.get("hardware") or {}
    if isinstance(hardware.get("gpu_mem_total"), (int, float)) and hardware["gpu_mem_total"] > 0:
        gpu = out.setdefault("gpu", {})
        source = {"util": hardware.get("gpu_util"), "vram_mib": hardware.get("gpu_mem_used") / 2 ** 20 if isinstance(hardware.get("gpu_mem_used"), (int,float)) else None,
                  "vram_total_mib": hardware["gpu_mem_total"] / 2 ** 20, "temp": hardware.get("gpu_temp"), "power": hardware.get("gpu_power")}
        for key,value in source.items():
            # Never overwrite real-time NVML measurements with Strata's 1 s telemetry cache; fill only missing sensors (AMD/Metal).
            if value is not None and gpu.get(key) is None:gpu[key]=value
    return apply_turn_last_metrics(out)


def tokenizer_del_modelo(model):
    """La carpeta del tokenizador del modelo en memoria, para medir tokens como los mide el motor.

    Es la misma que usa `serve/server.py` (`load_tokenizer(cfg["tokenizer"])`), asi que el numero
    que da este modulo es el que el motor va a pagar de verdad. None si el modelo no la tiene.
    """
    if model in _TOKENIZADORES_MEDIDOS:
        return _TOKENIZADORES_MEDIDOS[model]
    ruta = None
    try:
        config = Path(selected_model(model)["config"])
        cfg = json.loads(config.read_text(encoding="utf-8-sig"))
        carpeta = Path(cfg.get("tokenizer") or "")
        # Project Maya writes it relative to its checkout (the config sits there or in configs/).
        candidatas = ([] if not cfg.get("tokenizer") else [carpeta] if carpeta.is_absolute()
                      else [carpeta, config.parent / carpeta, config.parent.parent / carpeta])
        ruta = next((c for c in candidatas if (c / "vocab.json").exists()), None)
    except Exception:
        ruta = None
    # Only a folder found is remembered: a model imported from a list gets its tokenizer at its first load.
    if ruta is not None:
        _TOKENIZADORES_MEDIDOS[model] = ruta
    return ruta


COMPUTER_RELEASE_TOOL = {'type': 'function', 'function': {
    'name': 'computer__release',
    'description': 'End the current Computer Use session when you will not control the computer again in this task. Calling a computer tool later starts a new session.',
    'parameters': {'type': 'object', 'properties': {}}}}


def native_tools_for(functions, agent_profile="balanced", full_access=False):
    """Task-level native tools, gated by the same profile/access switches as MCP tools."""
    from agent_profiles import filter_enabled, normalize
    requested = {name for name in ('subagent', 'plan', 'goal', 'schedule', 'ask_user')
                 if (functions or {}).get(name) is True}
    allowed = filter_enabled(requested, agent_profile, full_access)
    tools = []
    if 'subagent' in allowed:
        from subagent import TOOL as subagent_tool
        tools.append(subagent_tool)
    if 'plan' in allowed or 'goal' in allowed:
        from planning_tools import GOAL_TOOL, PLAN_TOOL
        if 'plan' in allowed:
            tools.append(PLAN_TOOL)
        if 'goal' in allowed:
            tools.append(GOAL_TOOL)
    if 'schedule' in allowed:
        from schedule_tool import TOOL as schedule_tool
        tools.append(schedule_tool)
    if 'ask_user' in allowed:
        from ask_user import TOOL as ask_user_tool
        tools.append(ask_user_tool)
    if (functions or {}).get('computer') is True and full_access and normalize(agent_profile) == 'advanced':
        tools.append(COMPUTER_RELEASE_TOOL)
    return tools


def tools_for(fn, agent_profile="balanced", probe=False, learning=False):
    deferred_store = {} if probe else DIFERIDAS
    if not probe:
        # What a previous turn deferred must not stay callable after the switch (or a family) is turned off.
        DIFERIDAS.clear()
    enabled = set()
    if fn.get("search"):
        enabled.add("web_search")
    if fn.get("visit"):
        enabled.add("web_visit")
    if fn.get("files"):
        enabled.update({"fs_list", "fs_read", "doc_read", "fs_write", "fs_edit", "fs_copy", "fs_search", "fs_manage", "web_render", "draft_resume", "file_history", "code_check", "project_map"})
    if fn.get("browser"):
        enabled.add("browser")
    if fn.get("web"):
        enabled.update({"http_request","download"})
    full_access = ACCESS.snapshot()['mode'] == 'full_pc'
    if fn.get("shell"):
        enabled.add('terminal')
        if full_access:enabled.update({"job","job_wait","job_status","job_list","job_stop"})
    if fn.get("console") and full_access:
        enabled.add("console")
    # The assistant's own notes, skills and past-chat search: the switches decide which of them travel.
    enabled.update({"save","sessions","search_sessions","read_session","skill","list","view"})
    if fn.get('admin'):enabled.update({'admin','start','status','run','stop'})
    if fn.get('computer'):enabled.update({'screen_capture','ocr_image','window','window_list','window_focus','mouse','mouse_move','mouse_click','mouse_scroll','keyboard','keyboard_type','keyboard_key'})
    for key in ('plan', 'goal', 'subagent', 'schedule', 'ask_user'):
        if fn.get(key): enabled.add(key)
    from agent_profiles import external_allowed,filter_enabled
    enabled=filter_enabled(enabled,agent_profile,full_access)
    external=set()
    if external_allowed(agent_profile,full_access):
        from extensions import enabled_configs
        external=set(enabled_configs())
    if not enabled and not external:
        return []
    if not HUB:
        return native_tools_for(fn, agent_profile, full_access)
    # The tool servers start in the background while the window opens; the first reply waits for
    # those still starting (each has its own start timeout), as the whole start-up used to.
    HUB.wait(None)
    mcp_tools = [t for t in HUB.openai_tools() if (t["function"]["name"].split("__")[-1] in enabled and t["function"]["name"].split("__")[0] in ("pc","search","web","admin","computer","memory","skills")) or t["function"]["name"].split("__")[0] in external]
    # Native tools go through compact_tools too so PARAMETER_DESCRIPTIONS (agent__plan/goal/schedule) and
    # lean schemas reach the model instead of only the MCP schemas getting them.
    tools = permitted_families(mcp_tools + native_tools_for(fn, agent_profile, full_access), fn)
    tools = compact_tools(tools, learning=learning, full_pc=full_access)
    from mcp_prompt import lean_tools
    tools = lean_tools(tools)
    from agent_profiles import tools_for_profile,distinct_tools
    tools=distinct_tools(tools_for_profile(tools,agent_profile))
    # Sort deterministically by tool name so MCP server startup order never shifts the prompt prefix
    # and breaks API or local KV caches across turns or restarts.
    tools = sorted(tools, key=lambda item: str((item.get('function') or {}).get('name') or ''))
    # "Herramientas bajo demanda" (Ajustes → Herramientas): two bridge tools replace the schemas and the
    # model discovers the rest by itself. No instruction is shortened.
    tool_defer = _tool_defer_enabled()
    if tool_defer and tools:
        tools = apply_deferred(tools, store=deferred_store)
        return tools
    return tools


def web_tool_aliases(allowed, routes):
    """Recover an incorrect MCP prefix for unambiguous, enabled web reads."""
    qualified = [name.split("__", 1) for name in routes if "__" in name]
    namespaces = {server for server, _ in qualified}
    aliases = {}
    for canonical in ("search__web_search", "search__web_visit"):
        if canonical not in allowed or canonical not in routes:
            continue
        server, suffix = canonical.split("__", 1)
        if sum(tool == suffix for _, tool in qualified) != 1 or suffix in routes:
            continue
        for other in namespaces - {server}:
            alias = other + "__" + suffix
            if not declared_tool_name(alias, routes):
                aliases[alias] = canonical
    return aliases


def resolve_tool(name, routes, aliases):
    """Clean model tool names and resolve them against the current hub."""
    raw = name or ""
    clean = raw.strip().strip('"\'')
    for junk in ("</parameter>", "</function>", "</tool_call>", "</tool_call", "<", ">"):
        clean = clean.replace(junk, "")
    clean = clean.strip().strip('"\'')
    return declared_tool_name(clean, routes) or aliases.get(clean, clean)



def unknown_tool_text(name, allowed=None):
    import difflib
    names_list = sorted(set(allowed or ()))
    names = ", ".join(names_list) or "(none)"
    close = difflib.get_close_matches(str(name or ''), names_list, n=3, cutoff=0.6)
    hint = (' Did you mean: %s?' % ', '.join(repr(n) for n in close)) if close else ''
    deferred_hint = (' To find a tool by task, call tools__search first.' if 'tools__search' in names_list else '')
    return f"error: tool unavailable: {name!r}.{hint} Enabled tools: {names}.{deferred_hint}"


def _filter_server_gate_result(name, text, allowed, blocked_tools=None):
    """Strip disabled or server-blocked tools from server gate alternatives."""
    if not isinstance(text, str) or not text.lstrip().startswith("{") or '"server_blocked"' not in text:
        return text
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if not isinstance(data, dict) or not data.get("server_blocked"):
        return text
    blocked_set = set(blocked_tools or ())
    alts = []
    for item in (data.get("alternatives") if isinstance(data.get("alternatives"), list) else []):
        entry = str(item)
        refs = re.findall(r"\b(?:pc|hf|search|duckduckgo|web|autobrowser|admin|computer)__[a-z0-9_]+\b", entry)
        if any(ref not in allowed or ref in blocked_set or ref == name for ref in refs):
            continue
        alts.append(entry)
    is_interstitial = data.get("gate_kind") == "interstitial"
    if "pc__browser" in allowed and name != "pc__browser":
        data["user_suggestion"] = (
            "Site returned a temporary wait/JS interstitial instead of results; use pc__browser or suggest the user open/verify this URL in the visible browser."
            if is_interstitial
            else "Server-side block detected. Do not retry this blocked endpoint here; use pc__browser only if appropriate, or suggest to the user to open/verify this URL in the visible browser."
        )
    else:
        data["user_suggestion"] = (
            "Site returned a temporary wait/JS interstitial instead of results; inform the user and suggest opening this URL directly."
            if is_interstitial
            else "Server-side block detected. Do not retry this blocked endpoint; inform the user and suggest opening this URL directly."
        )
        if not alts:
            alts.append("Suggest the user open this URL directly.")
    data["alternatives"] = alts
    return json.dumps(data, ensure_ascii=False)


class _CombinedCancel:
    """Cancel view for one Computer Use call: normal stop or the user's Computer Use cancel button."""
    def __init__(self, *events):
        self.events = events

    def is_set(self):
        return any(event.is_set() for event in self.events)


class GenerationControl:
    """Close only this request's upstream socket when its browser disconnects."""
    def __init__(self):
        self.cancelled = threading.Event()
        self.computer_cancelled = threading.Event()
        self.lock = threading.Lock()
        self.connection = None
        self.bucle = ""      # motivo por el que la barrera corto la respuesta, si la corto

    def cancel_computer(self):
        # Deliberately distinct from cancel(): the model must still receive a tool result explaining
        # that the user stopped Computer Use, instead of the reply disappearing as an error.
        self.computer_cancelled.set()

    def cancel_signal(self, computer=False):
        return _CombinedCancel(self.cancelled, self.computer_cancelled) if computer else self.cancelled

    def attach(self, connection):
        with self.lock:
            self.connection = connection
        if self.cancelled.is_set():
            self.cancel()

    def detach(self, connection):
        with self.lock:
            if self.connection is connection:
                self.connection = None

    def cancel(self):
        self.cancelled.set()
        with self.lock:
            connection = self.connection
        sock = connection.sock if connection else None
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def engine_chat_stream(payload, control):
    connection = http.client.HTTPConnection("127.0.0.1", ENGINE_PORT, timeout=1800)
    try:
        if control.cancelled.is_set():
            return
        connection.connect()
        control.attach(connection)
        if control.cancelled.is_set():
            return
        import app_updates
        from remote_protocols import default_user_agent
        wire_payload = {k: v for k, v in payload.items() if k != "conversation_id" and not str(k).startswith("_")} if isinstance(payload, dict) else payload
        wire_headers = {
            "Content-Type": "application/json",
            "User-Agent": default_user_agent(app_updates.VERSION),
            "Accept": "text/event-stream" if (isinstance(wire_payload, dict) and wire_payload.get("stream", True)) else "application/json",
            "Accept-Encoding": "identity",
            **({"Cache-Control": "no-cache"} if (isinstance(wire_payload, dict) and wire_payload.get("stream", True)) else {}),
        }
        connection.request("POST", "/v1/chat/completions", json.dumps(wire_payload).encode(), wire_headers)
        response = connection.getresponse()
        # The engine sends Connection: close. Keep the response's socket available
        # after HTTPConnection transfers ownership, including while prefill blocks.
        if connection.sock is None and response.fp is not None:
            connection.sock = response.fp.raw._sock
        with response:
            if control.cancelled.is_set():
                control.cancel()
                return
            if response.status != 200:
                detail = response.read().decode("utf-8", "replace")
                raise RuntimeError(f"Error del motor ({response.status}): {detail[:1000]}")
            for line in response:
                if control.cancelled.is_set():
                    return
                yield line
    finally:
        control.detach(connection)
        connection.close()


def final_tool_text(text):
    """Ver agent/tool_markup.py: admite la llamada en la misma linea y la marca sin cerrar."""
    return strip_tool_markup(text)


def _formato_esperado(plantilla=None):
    """Give the model one valid example in its own template's format."""
    if plantilla is not None and templates.formato_llamada(plantilla, native=True) == 'glm':
        return 'Use your template syntax: <tool_call>tool_name<arg_key>argument</arg_key><arg_value>value</arg_value></tool_call>'
    if plantilla is not None and templates.formato_llamada(plantilla, native=True) == 'dsml':
        return 'Use your template syntax: <｜DSML｜tool_calls><｜DSML｜invoke name="tool_name"><｜DSML｜parameter name="argument" string="true">value</｜DSML｜parameter></｜DSML｜invoke></｜DSML｜tool_calls>'
    if plantilla is not None and templates.formato_llamada(plantilla, native=True) == 'lfm2':
        return "Use your template syntax: <|tool_call_start|>[tool_name(argument='value')]<|tool_call_end|>"
    if plantilla is not None and templates.formato_llamada(plantilla, native=True) == 'gemma':
        return 'Use your template\'s syntax: <|tool_call>call:tool_name{argument:<|"|>value<|"|>}<tool_call|>'
    formato = templates.formato_llamada(plantilla, native=True) if plantilla is not None else None
    ejemplos = {
        'inkling2': 'Use your template syntax: <|message_model|>tool_name<|content_invoke_tool_json|>{"name":"tool_name","args":{"argument":"value"}}<|end_message|>',
        'mistral': 'Use your template syntax: [TOOL_CALLS][{"name":"tool_name","arguments":{"argument":"value"}}]',
        'llama3': 'Use your template syntax: <|python_tag|>{"name":"tool_name","parameters":{"argument":"value"}}<|eom_id|>',
        'kimi': 'Use your template syntax: <|tool_calls_section_begin|><|tool_call_begin|>functions.tool_name:0<|tool_call_argument_begin|>{"argument":"value"}<|tool_call_end|><|tool_calls_section_end|>',
        'minimax': 'Use your template syntax: <minimax:tool_call><invoke name="tool_name"><parameter name="argument">value</parameter></invoke></minimax:tool_call>',
        'harmony': 'Use your template syntax: <|channel|>commentary to=functions.tool_name <|constrain|>json<|message|>{"argument":"value"}<|call|>',
    }
    if formato in ejemplos:
        return ejemplos[formato]
    if plantilla is not None and templates.formato_llamada(plantilla, native=True) == "xml":
        return ("Use your template's syntax: " + OPEN + "\n"
                + LT + "function=tool_name" + GT + "\n"
                + LT + "parameter=argument" + GT + "value" + LT + "/parameter" + GT + "\n"
                + LT + "/function" + GT + "\n" + CLOSE)
    return ("Emit valid JSON on its own line: " + OPEN + "\n"
            + '{"name":"tool_name","arguments":{"argument":"value"}}\n' + CLOSE)


def _responde_huerfanas(mensajes):
    """Cerrar las llamadas a herramienta que se quedaron sin respuesta en el historial.

    Si una vuelta se corto por la barrera o por cancelar, puede quedar en el historial un mensaje
    del asistente con `tool_calls` sin su `role: tool` correspondiente. La plantilla del modelo no
    sabe que hacer con eso (y el motor lo rechaza o lo renderiza raro), y el modelo tiende a
    reintentar la llamada colgada. Goose responde esas llamadas huérfanas con "This tool call was
    not handled"; aqui se contesta en castellano y con la verdad por delante: no se ejecuto.
    """
    if not any(m.get("role") == "assistant" and m.get("tool_calls") for m in mensajes):
        return mensajes
    salida = []
    for i, m in enumerate(mensajes):
        salida.append(m)
        if m.get("role") != "assistant" or not m.get("tool_calls"):
            continue
        contestadas = set()
        for siguiente in mensajes[i + 1:]:
            if siguiente.get("role") != "tool":
                break
            contestadas.add(siguiente.get("tool_call_id"))
        for c in m["tool_calls"]:
            cid = c.get("id") or ""
            if cid in contestadas:
                continue
            nombre = ((c.get("function") or {}).get("name") or "the tool").split("__")[-1]
            salida.append({"role": "tool", "tool_call_id": cid, "content":
                           "not executed: the previous reply was interrupted before calling %s. "
                           "Do not assume it ran; decide whether it is still needed." % nombre})
    return salida


def strip_older_reasoning(messages):
    """Keep a turn's own reasoning, but not reasoning from earlier user turns."""
    last_user = max((i for i, m in enumerate(messages)
                     if isinstance(m, dict) and m.get('role') == 'user'), default=-1)
    if last_user < 0:
        return messages
    return [({k: v for k, v in m.items() if k != 'reasoning_content'}
             if i < last_user and 'reasoning_content' in m else m)
            for i, m in enumerate(messages)]


def strip_all_reasoning(messages):
    """Payload copy without any prior reasoning; the stored transcript is not changed."""
    return [({k: v for k, v in m.items() if k != 'reasoning_content'}
             if isinstance(m, dict) and 'reasoning_content' in m else m)
            for m in messages]


def run_chat_stream(body, control=None):
    workspace = PROJECTS.workspace(ACCESS,body["conversation_id"]) if body.get("conversation_id") else None
    journal = DraftStore(workspace, write_workspace_text)
    stream = _run_chat_stream(body, control)
    try:
        for event in stream:
            if isinstance(event, dict):
                journal.observe(event)
                if event.get("type") == "done":
                    def base(record):
                        args = record.get("args") or {}
                        raw_path = str(args.get("path") or args.get("destination") or args.get("destino") or "").replace("\\", "/")
                        if raw_path:
                            return Path(raw_path).name
                        fp_name = Path(str(record.get("file_path") or "").replace("\\", "/")).name
                        if len(fp_name) > 33 and fp_name[32] == "-" and all(c in "0123456789abcdefABCDEF" for c in fp_name[:32]):
                            return fp_name[33:]
                        return fp_name
                    # A failed attempt later saved under the same name is not a lost draft.
                    saved = {base(r) for r in journal.records.values()
                             if r["status"] == "completed" and r.get("name") in ("pc__fs_write", "pc__fs_copy", "pc__fs_edit")}
                    files = [r["file_path"] for r in journal.records.values()
                             if r.get("file_path") and r["status"] != "completed" and base(r) not in saved]
                    if files:
                        suffix = "Borrador conservado en " + ", ".join(chr(96) + path + chr(96) for path in files) + "."
                        event["content"] = event.get("content", "").rstrip() + "\n\n" + suffix
                        yield {"type": "content_fixed", "text": event["content"]}
            yield event
    finally:
        stream.close()
        journal.flush()
        _hide_computer_overlay()
        # Nothing is running now: the headroom the engine keeps for a request goes back to the expert cache.
        if VRAM_AUTO:
            vram_policy.release_when_idle(ENGINE_PORT)


def attach_turn_note(messages, note):
    """`messages` with `note` appended to the latest user message (a copy; the list is not changed).

    Notes that change from turn to turn never go in the system prompt: a local engine reuses the prompt it
    already read only up to the first change, and hybrid models cannot reuse anything after it (issue #2)."""
    messages = list(messages)
    last_user = next((i for i in range(len(messages) - 1, -1, -1) if messages[i].get('role') == 'user'), None)
    text = '[' + note + ']'
    if last_user is None:
        messages.append({'role': 'user', 'content': text})
    elif isinstance(messages[last_user].get('content'), list):
        messages[last_user] = {**messages[last_user], 'content': list(messages[last_user]['content']) + [{'type': 'text', 'text': text}]}
    else:
        messages[last_user] = {**messages[last_user], 'content': str(messages[last_user].get('content') or '') + '\n\n' + text}
    return messages


_LEGACY_MEMORY_OFF_NOTE = ('Long-term memory has no active notes, so saving notes is unavailable this turn. If the user asks '
                           'you to remember something, do not claim it is saved: ask them to add or activate a '
                           'memory in Settings → General first.')
_ATTACH_NOTE_PREFIX = 'System note: attached file(s) saved as working copies in the workspace:'
_RECOVERY_NOTE_PREFIXES = ('Recovered working file:', 'Recovery state for this conversation:')
_LEARNING_SKILL_PREFIX = "System note: the previous task used several tool steps."
_LEARNING_MEMORY_PREFIX = "System note: review long-term memory."
TOOL_CHANGE_PREFIX = "System note: available tools changed after this chat's system prompt was fixed."


def tool_change_note(previous, current, rule='', deferred=False, bridged_tools=None):
    """Append-only note when tool switches change during a chat (never rewrites the cached prefix)."""
    before, now = set(previous or ()), set(current or ())
    added, removed = sorted(now - before), sorted(before - now)
    if not added and not removed:
        return None
    bridged_map = dict(bridged_tools or {})
    bridged_added = [name for name in added if name in bridged_map]
    direct_added = [name for name in added if name not in bridged_map]
    parts = [TOOL_CHANGE_PREFIX]
    if direct_added:
        parts.append('Tools now available: ' + ', '.join(direct_added) + '.')
    if bridged_added:
        sigs = [_compact_tool_signature(name, bridged_map[name]) for name in bridged_added]
        parts.append('Tools now available via tools__call (*=required; use tools__search(query="<exact tool name>") for full schema): '
                     + '; '.join(sigs) + '.')
    if removed:
        parts.append('Tools no longer available (blocked if called): ' + ', '.join(removed) + '.')
    if rule:
        parts.append('The current tool guidance follows and replaces the earlier tool guidance '
                     'in the system prompt:\n\n' + rule)
    elif not now:
        parts.append('No tools are available now.')
    if deferred and not bridged_added:
        parts.append('Use tools__search to discover current tool schemas and tools__call to run them.')
    return '\n'.join(parts)




def _strip_bracket_block(text, marker, require_separator=True):
    """Remove `[<marker>...]` blocks the core appended to a user message, leaving the user's own text."""
    needle = ('\n\n[' if require_separator else '[') + marker
    while True:
        at = text.find(needle)
        if at < 0:
            return text
        block_start = at + (2 if require_separator else 0)
        search = block_start + 1
        close = -1
        while True:
            candidate = text.find(']', search)
            if candidate < 0:
                break
            after = candidate + 1
            if after == len(text) or text.startswith('\n\n[', after):
                close = candidate
                break
            search = candidate + 1
        if close < 0:
            following = text.find('\n\n[', block_start + 1)
            if following < 0:
                return text[:at]
            text = text[:at] + text[following:]
            continue
        text = text[:at] + text[close + 1:]


def _strip_notes_from_text(text, markers, strip_date=False, require_separator=True):
    if strip_date:
        text = re.sub(r'\n\n\[System note, not part of the user\'s message: current date and time [^\]]*\]', '', text)
    for marker in markers:
        text = _strip_bracket_block(text, marker, require_separator)
    return text


def strip_stale_generated_notes(messages, functions, learning=False, agent_profile='balanced'):
    """Drop notes the core added to earlier user turns for switches that are now off.

    The interface stores injected turn notes with the message so the engine can reuse its prompt
    prefix. When a switch is turned off, those stored notes must not keep travelling to the model.
    """
    functions = functions or {}
    from agent_profiles import feature_flags
    flags = feature_flags(functions, agent_profile)
    markers = [_LEGACY_MEMORY_OFF_NOTE]
    strip_date = functions.get('date') is not True
    if flags['skills'] is not True:
        markers.append(prompt_cache.SKILL_NOTE_PREFIX)
    if not (learning and flags['skills'] is True):
        markers.append(_LEARNING_SKILL_PREFIX)
    if not (learning and flags['memory'] is True):
        markers.append(_LEARNING_MEMORY_PREFIX)
    if functions.get('files') is not True or agent_profile == 'text':
        markers.append(_ATTACH_NOTE_PREFIX)
        markers.extend(_RECOVERY_NOTE_PREFIXES)
    out = []
    for message in messages:
        if not isinstance(message, dict) or message.get('role') != 'user':
            out.append(message)
            continue
        content = message.get('content')
        if isinstance(content, str):
            clean = _strip_notes_from_text(content, markers, strip_date=strip_date)
            out.append(message if clean == content else {**message, 'content': clean})
        elif isinstance(content, list):
            parts, changed = [], False
            for part in content:
                if isinstance(part, dict) and part.get('type') == 'text' and isinstance(part.get('text'), str):
                    raw = part['text']
                    clean = _strip_notes_from_text(raw, markers, strip_date=strip_date, require_separator=False)
                    if clean != raw:
                        changed = True
                        if not clean.strip():
                            continue
                        part = {**part, 'text': clean}
                parts.append(part)
            out.append({**message, 'content': parts} if changed else message)
        else:
            out.append(message)
    return out


def turn_user_suffix(original, sent):
    """What this turn added to the latest user message (date line, recovery note), or None.

    The interface stores it with that message and sends it back on later turns: the engine already read the
    message with it, and the same message without it would make a local engine read everything from there
    again (hybrid models cannot reuse anything after a change; issue #2)."""
    def last_user(items):
        return next((m for m in reversed(items) if isinstance(m, dict) and m.get('role') == 'user'), None)
    before, after = last_user(original), last_user(sent)
    if before is None or after is None:
        return None
    old, new = before.get('content'), after.get('content')
    if isinstance(old, str) and isinstance(new, str) and len(new) > len(old) and new.startswith(old):
        return new[len(old):]
    if isinstance(old, list) and isinstance(new, list) and len(new) > len(old) and new[:len(old)] == old:
        return new[len(old):]
    return None


_ATTACH_HEADER_RE = re.compile(r"^--- ([^\r\n]+) ---\r?\n", re.MULTILINE)


def _safe_attachment_name(raw_name):
    base = Path(str(raw_name or "").replace("\\", "/")).name
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", base).strip(" .")
    if not clean or clean in (".", ".."):
        return "attachment.txt"
    return clean[:120].rstrip(" .") or "attachment.txt"


def extract_attachment_bytes(name, mime, raw):
    """Extract readable text from an attached document/text file; never rejects a format or size."""
    from doc_extractor import infer_extension, SUPPORTED_EXTENSIONS, extract_bytes
    ext = infer_extension(name, mime)
    if ext in SUPPORTED_EXTENSIONS:
        cfg = {'extract_mode': 'auto', 'max_pages': 0, 'max_chars': 0, 'include_tables': True,
               'ocr_scanned': True, 'include_metadata': False}
        result = extract_bytes(raw, name, mime, config=cfg)
        return str(result.get('text') or ''), str(result.get('format') or ext.lstrip('.')), False
    return raw.decode('utf-8-sig', errors='replace'), ext.lstrip('.') or 'txt', False


def _parse_inline_attachments(messages):
    """Extract (filename, content) pairs from the latest user message's [Adjuntos] block."""
    last_user = next((m for m in reversed(messages) if isinstance(m, dict) and m.get("role") == "user"), None)
    if not last_user:
        return []
    content = last_user.get("content")
    if isinstance(content, list):
        text = "\n".join(str(p.get("text") or "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    elif isinstance(content, str):
        text = content
    else:
        return []
    marker = "\n\n[Adjuntos]\n"
    if marker in text:
        block = text.split(marker, 1)[1]
    elif text.startswith("[Adjuntos]\n"):
        block = text[len("[Adjuntos]\n"):]
    else:
        return []
    # Strip trailing turn notes (e.g. [System note...]) if already appended on a retry.
    block = re.split(r"\n\n\[(?:System note|Attached file|Fecha y hora actual:|Recovery state)", block, maxsplit=1)[0]
    matches = list(_ATTACH_HEADER_RE.finditer(block))
    items = []
    for idx, m in enumerate(matches):
        name = m.group(1).strip()
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(block)
        body = block[start:end]
        if idx + 1 < len(matches) and body.endswith("\n\n"):
            body = body[:-2]
        items.append((name, body))
    return items


def _stage_user_attachments(messages, workspace, is_project=False):
    """Save working copies of attached chat files into the workspace so tools can copy/edit them directly."""
    items = _parse_inline_attachments(messages)
    if not items or workspace is None:
        return messages, []
    saved = []
    for raw_name, content in items:
        safe = _safe_attachment_name(raw_name)
        candidates = [f"attachments/{safe}"] if is_project else [safe, f"attachments/{safe}"]
        chosen_rel = None
        for rel in candidates:
            target = workspace.path(rel, False)
            if not target.exists():
                chosen_rel = rel
                break
            try:
                if target.is_file() and target.read_text(encoding="utf-8", errors="replace") == content:
                    chosen_rel = rel
                    break
            except OSError:
                pass
        if chosen_rel is None:
            stem, suf = Path(safe).stem, Path(safe).suffix
            for n in range(2, 50):
                rel = f"attachments/{stem}-{n}{suf}"
                target = workspace.path(rel, False)
                if not target.exists():
                    chosen_rel = rel
                    break
        if chosen_rel is None:
            continue
        target = workspace.path(chosen_rel, False)
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False, newline="\n") as fh:
                    tmp = Path(fh.name)
                    fh.write(content)
                    fh.flush()
                os.replace(tmp, target)
                tmp = None
            finally:
                if tmp is not None:
                    tmp.unlink(missing_ok=True)
        saved.append(chosen_rel)
    if saved:
        note = (
            "System note: attached file(s) saved as working copies in the workspace: "
            + ", ".join(saved)
            + ". Use pc__fs_copy, pc__fs_manage or pc__fs_edit on them directly instead of rewriting them from scratch."
        )
        messages = attach_turn_note(messages, note)
    return messages, saved


def _run_chat_stream(body, control=None, runtime=None):
    """Genera eventos: reasoning, content, tool, round, done, error."""
    finish_reason = None   # the last round's, reported with "done" (the reply's speed detail shows it)
    control = control or GenerationControl()
    runtime = runtime or {}
    chat_id = body.get("conversation_id")
    workspace_chat_id = runtime.get("workspace_chat_id", chat_id)
    approval_chat_id = runtime.get("approval_chat_id", chat_id)
    workspace = PROJECTS.workspace(ACCESS,workspace_chat_id) if workspace_chat_id is not None else ACCESS
    ticket = {"id": workspace_chat_id, "signature": workspace_signature(PC_ACCESS_KEY, workspace_chat_id)} if workspace_chat_id is not None else None
    messages = list(body.get("messages") or [])
    preserve_thinking = body.get("preserve_thinking") is not False
    keep_current_thinking = body.get("keep_current_thinking") is True
    stable_reasoning = not preserve_thinking and not keep_current_thinking
    messages = _responde_huerfanas(messages)
    if not preserve_thinking and keep_current_thinking:
        # The local templates read this flag; stripping covers engines/APIs that do not.
        messages = strip_older_reasoning(messages)
    from plugins import prompt_block
    import instructions
    project_root = None
    if workspace_chat_id is not None:
        try:
            snap = PROJECTS.snapshot(workspace_chat_id)
            proj = next((p for p in snap['projects'] if p['id'] == snap['selected']), None)
            if proj:
                project_root = proj.get('path')
        except Exception:
            project_root = None
    # Una sola regla fija (no rompe la caché): sin ella, tras leer paginas o salidas en ingles
    # los modelos pequeños contestan en ingles a quien escribio en español.
    # Chat mode has no working folder: a project's AGENTS.md is not its business (the global one still applies).
    if body.get("agent_profile") == "text":
        project_root = None
    custom_system = str(body.get("system_prompt") or "").strip()[:32000]
    functions = body.get('functions') or {}
    # Preserve the parent's local KV by default. The user can opt in explicitly to
    # local subagents that may evict it (or enable the engine's conversation cache).
    functions = gate_local_subagent_cache(functions, body)
    learning = body.get('learning') is True
    model = body.get("model") or "any"
    plantilla_del_modelo = tokenizer_del_modelo(model)
    from agent_profiles import normalize, PROFILES
    agent_profile = normalize(body.get("agent_profile"))
    functions, learning, flags = gate_local_features(functions, learning, agent_profile, plantilla_del_modelo)
    skills_on = flags['skills']
    memory_on = flags['memory']
    history_on = flags['history']
    messages = strip_stale_generated_notes(messages, functions, learning, agent_profile)
    original_messages = [
        ({**m, 'content': list(m['content'])} if isinstance(m, dict) and isinstance(m.get('content'), list)
         else (dict(m) if isinstance(m, dict) else m))
        for m in messages
    ]
    defer_tools = _tool_defer_enabled()
    skills_index_text, memory_section_text = system_volatile(functions, learning, agent_profile, deferred=defer_tools)
    volatile_text = '\n\n'.join(part for part in (skills_index_text, memory_section_text) if part)
    client_system_text = ''
    if messages and isinstance(messages[0], dict) and messages[0].get('role') == 'system' \
            and isinstance(messages[0].get('content'), str):
        client_system_text = messages[0]['content']
    learning_text = learning_rule(learning, skills_on, memory_on, deferred=defer_tools)
    instruction_text = instructions.prompt_section(project_root)
    plugin_text = prompt_block()
    stable_plugin = "\n\n".join(
        x for x in (custom_system, language_rule(messages), plugin_text, instruction_text,
                    learning_text) if x
    )
    plugin_instructions = "\n\n".join(x for x in (stable_plugin, volatile_text) if x)
    if plugin_instructions:
        if messages and messages[0].get('role') == 'system':
            messages[0] = {**messages[0], 'content': messages[0].get('content', '') + '\n\n' + plugin_instructions}
        else:
            messages.insert(0, {'role': 'system', 'content': plugin_instructions})
    profiles = json.loads(PROFILE_PATH.read_text(encoding="utf-8-sig"))
    model_profiles = profiles["models"].get(model, {}).get("profiles", profiles["profiles"])
    preset = model_profiles.get(body.get("profile") or "code", model_profiles["code"])
    effort = body.get("effort") or preset["effort"]
    sampling = {**preset["sampling"], **(body.get("sampling") or {})}
    tools = tools_for(functions, agent_profile, False, learning)
    import ask_user
    ask_user_allowed = (body.get("ask_user") is True and agent_profile != "text"
                        and functions.get("ask_user", True) is not False)
    has_resident_ask_user = any(t.get('function', {}).get('name') == ask_user.NAME for t in tools)
    has_deferred_ask_user = ask_user.NAME in DIFERIDAS
    if ask_user_allowed:
        if not has_resident_ask_user and not has_deferred_ask_user:
            # Only the interface can answer: API clients never get this tool.
            tools = tools + [ask_user.TOOL]
    elif has_resident_ask_user or has_deferred_ask_user:
        # A tool schema alone never exposes the frontend-only question tool to an API client.
        tools = [t for t in tools if t.get('function', {}).get('name') != ask_user.NAME]
        DIFERIDAS.pop(ask_user.NAME, None)
    if not DIFERIDAS:
        # Removing ask_user from the deferred store may leave bridges with nothing to discover.
        tools = [t for t in tools if t.get('function', {}).get('name') not in ('tools__search', 'tools__call')]
    full_access = ACCESS.snapshot()["mode"] == "full_pc"
    persistent_chat = bool(not runtime.get('ephemeral') and chat_id is not None)
    stable_plugin_no_lang = "\n\n".join(
        x for x in (custom_system, plugin_text, instruction_text, learning_text) if x
    )
    signature = None
    instruction_signature = None
    settings_signature = None
    existing_snapshot = None
    reusable_snapshot = None
    if persistent_chat:
        signature = prompt_cache.system_signature([
            'full_pc' if full_access else 'sandbox', client_system_text, stable_plugin_no_lang,
            str(project_root or ''), agent_profile,
            bool(skills_on), bool(memory_on), bool(history_on),
            learning_text,
            str(getattr(memory_store, 'DATA_ROOT', '')), str(getattr(skills_store, 'DATA_ROOT', '')),
        ])
        instruction_signature = prompt_cache.system_signature([instruction_text])
        settings_signature = prompt_cache.system_signature([
            'full_pc' if full_access else 'sandbox', client_system_text, custom_system, plugin_text,
            str(project_root or ''), agent_profile, bool(skills_on), bool(memory_on), bool(history_on),
            learning_text,
            str(getattr(memory_store, 'DATA_ROOT', '')), str(getattr(skills_store, 'DATA_ROOT', '')),
        ])
        existing_snapshot = prompt_cache.SYSTEM_PROMPTS.get(chat_id)
        if existing_snapshot is not None:
            prev_meta = existing_snapshot.get('meta') or {}
            if existing_snapshot.get('signature') == signature or prev_meta.get('settings') == settings_signature:
                reusable_snapshot = existing_snapshot
    frozen_wire_in = ((reusable_snapshot or {}).get('meta') or {}).get('wire_tools')
    tools, active_allowed, active_deferred, disabled_frozen, bridged_added, freeze_wire_tools = reconcile_prefix_tools(
        tools, DIFERIDAS, frozen_wire_in, persistent_chat=persistent_chat,
    )
    DIFERIDAS.clear()
    DIFERIDAS.update(active_deferred)
    # Build tool guidance from the currently ACTIVE tools (never from soft-disabled schemas or dormant bridges).
    active_direct_tools = [t for t in tools if t['function']['name'] in active_allowed
                           and t['function']['name'] not in _BRIDGE_TOOL_NAMES]
    rule_tools = active_direct_tools + [{'function': fn} for fn in DIFERIDAS.values()]
    rule_is_deferred = bool(defer_tools and DIFERIDAS)
    if rule_is_deferred:
        rule_tools = rule_tools + deferred_bridges()
    rule = tool_rule(rule_tools, full_access, deferred=rule_is_deferred)
    tool_names = sorted({str((t.get('function') or {}).get('name') or '') for t in rule_tools
                         if isinstance(t, dict)} - ({''} | _BRIDGE_TOOL_NAMES))
    if rule:
        if messages and messages[0].get('role') == 'system':
            messages[0] = {**messages[0], 'content': rule + '\n\n' + messages[0].get('content', '')}
        else:
            messages.insert(0, {'role': 'system', 'content': rule})
    # Cache-stable system prompt: frozen per conversation while its stable inputs stay equal. Skills saved
    # mid-chat travel as a note on the next user message and memory writes apply to new conversations, so
    # the prefix the local engine or provider already read is never rewritten mid-chat.
    prompt_snapshot = None
    system_static_prefix = ''
    if (persistent_chat
            and messages and isinstance(messages[0], dict) and messages[0].get('role') == 'system'
            and isinstance(messages[0].get('content'), str)):
        current_system = messages[0]['content']
        current_prefix = current_system[:-len(volatile_text)] if volatile_text and current_system.endswith(volatile_text) else ''
        snapshot_meta = {'instructions': instruction_signature, 'settings': settings_signature,
                         'tools': tool_names, 'wire_tools': freeze_wire_tools}

        def build_snapshot():
            baseline = prompt_cache.parse_skills_index(skills_index_text) if skills_on else {}
            return current_system, baseline, current_prefix

        previous_tools = ((existing_snapshot or {}).get('meta') or {}).get('tools')
        prompt_snapshot = None
        if existing_snapshot is not None and existing_snapshot.get('signature') != signature:
            # DSH-style append-only prefix: a changed instruction file never rewrites the system
            # message the provider already cached. Explicit settings changes still rebuild it.
            previous_meta = existing_snapshot.get('meta') or {}
            only_instructions = previous_meta.get('settings') == settings_signature
            if only_instructions:
                marker = 'Instruction update ref ' + instruction_signature[:12] + ' ' + secrets.token_hex(4)
                snapshot_meta['pending_instructions'] = marker
                updated = current_system
                if volatile_text and updated.endswith(volatile_text):
                    updated = updated[:-len(volatile_text)].rstrip()
                messages = attach_turn_note(
                    messages, INSTRUCTIONS_CHANGED_PREFIX + ' The current instructions follow; they replace '
                    'conflicting earlier instructions while the earlier conversation remains unchanged.\n\n'
                    + updated + '\n\n[' + marker + ']')
                prompt_snapshot = prompt_cache.SYSTEM_PROMPTS.refresh_signature(
                    chat_id, signature, meta=snapshot_meta) or existing_snapshot
        if (prompt_snapshot is None and existing_snapshot is not None
                and existing_snapshot.get('signature') == signature):
            pending = (existing_snapshot.get('meta') or {}).get('pending_instructions')
            if pending:
                if prompt_cache.instructions_update_seen(messages, pending):
                    prompt_snapshot = prompt_cache.SYSTEM_PROMPTS.refresh_signature(
                        chat_id, signature, meta=snapshot_meta) or existing_snapshot
                else:
                    updated = current_system
                    if volatile_text and updated.endswith(volatile_text):
                        updated = updated[:-len(volatile_text)].rstrip()
                    messages = attach_turn_note(
                        messages, INSTRUCTIONS_CHANGED_PREFIX + ' The current instructions follow; they replace '
                        'conflicting earlier instructions while the earlier conversation remains unchanged.\n\n'
                        + updated + '\n\n[' + pending + ']')
                    prompt_snapshot = existing_snapshot
        if prompt_snapshot is None:
            prompt_snapshot = prompt_cache.SYSTEM_PROMPTS.get_or_build(
                chat_id, signature, build_snapshot, meta=snapshot_meta)
        if prompt_snapshot['text'] != current_system:
            messages[0] = {**messages[0], 'content': prompt_snapshot['text']}
        system_static_prefix = prompt_snapshot.get('prefix') or ''
        if prompt_snapshot is existing_snapshot and isinstance(previous_tools, list):
            bridged_specs = {name: DIFERIDAS[name] for name in bridged_added if name in DIFERIDAS}
            change_note = tool_change_note(
                previous_tools, tool_names, rule, deferred=defer_tools, bridged_tools=bridged_specs,
            )
            if change_note:
                messages = attach_turn_note(messages, change_note)
        if skills_on:
            current_skills = prompt_cache.parse_skills_index(skills_index_text)
            delta_note = prompt_cache.skills_change_note(messages, prompt_snapshot['skills'], current_skills)
            if delta_note:
                messages = attach_turn_note(messages, delta_note)
    elif volatile_text and messages and isinstance(messages[0], dict) and messages[0].get('role') == 'system' \
            and isinstance(messages[0].get('content'), str) and messages[0]['content'].endswith(volatile_text):
        system_static_prefix = messages[0]['content'][:-len(volatile_text)]
    if (body.get("functions") or {}).get("date"):
        messages = with_date(messages, conversation_id=chat_id)
    if learning and chat_id is not None:
        for note in learning_notes(messages, skills_on, memory_on):
            messages = attach_turn_note(messages, note)
    if tools and plantilla_del_modelo:
        contract = tool_contract.check_template(plantilla_del_modelo / 'chat_template.jinja')
        if not contract['ok']:
            raise RuntimeError('Las herramientas de este modelo no superaron la comprobación de plantilla: ' +
                               contract.get('error', 'protocolo incompatible') + '. El chat sin MCP sigue disponible.')
    if workspace is not ACCESS and ('pc__draft_resume' in active_allowed or 'pc__draft_resume' in DIFERIDAS):
        from draft_recovery import extract_file, pending_draft, resume_draft
        pending = pending_draft(workspace)
        recovery_state = ''
        if body.get('resume_draft'):
            restored = resume_draft(workspace, body['resume_draft'])
            if restored:
                recovery_state = (
                    'Recovered working file: ' + restored['path'] + '. ' + restored['note'] +
                    ' Immediately inspect its end with pc__fs_read on `' + restored['path'] + '` (do not read `drafts/`), '
                    'then finish the final target file using pc__fs_copy and pc__fs_edit'
                    + (' (or pc__fs_write if needed).' if restored.get('complete') else '.')
                )
        if not recovery_state and pending:
            snapshot, (_, saved_content, complete) = pending
            target_hint = extract_file(snapshot)[0] or 'target file'
            recovery_state = (
                'Recovery state for this conversation: a saved file draft for `' + target_hint + '` is available (' +
                str(len(saved_content)) + ' characters; ' + ('complete' if complete else 'interrupted prefix') +
                '). If asked to continue or recover it (even with a brief prompt like "continue" or "sigue trabajando"), '
                'do NOT reply with text alone and do NOT try to read `drafts/`: immediately call pc__draft_resume() '
                'to restore a readable file, inspect its tail with pc__fs_read, and write/complete the target file. '
                'Ignore it for unrelated requests.')
        if recovery_state:
            # On the latest user message, never in the system prompt: this note comes and goes between
            # turns, and a changed system prompt makes a local engine read the whole conversation again
            # (hybrid models cannot reuse anything after it; issue #2).
            messages = attach_turn_note(messages, recovery_state)
    # Chat mode has no file tools: attachments stay in the message, with no note about tools it does not offer.
    if workspace is not ACCESS and (body.get('functions') or {}).get('files') and agent_profile != "text":
        messages, _staged_attachments = _stage_user_attachments(messages, workspace, is_project=bool(project_root))
        import agent_resilience
        ventana_pre = ventana_contexto() or _entero(body.get("context_limit"))
        if (ventana_pre > 0 and agent_resilience.needs_trim(messages, ventana_pre, token_counter=PROMPT_TOKEN_COUNTER, threshold=0.85)) or (ventana_pre == 0 and len(json.dumps(messages, ensure_ascii=False)) > 160000):
            from context_policy import project_messages
            messages,context_projection=project_messages(messages,workspace,block=8)
    if _computer_overlay_visible() and any(str((t.get('function') or {}).get('name') or '').startswith('computer__') for t in rule_tools):
        messages = attach_turn_note(messages, 'Computer Use is still active; call computer__release when finished.')
    if approval_chat_id and (active_allowed or DIFERIDAS):
        _bg_entry = poll_finished_bg_jobs(
            approval_chat_id, HUB, ticket=ticket,
            full_access=(ACCESS.snapshot()['mode'] == 'full_pc'), access_key=PC_ACCESS_KEY,
        )
        if _bg_entry and messages and messages[-1].get('role') == 'user':
            _last_u = dict(messages[-1])
            if isinstance(_last_u.get('content'), str):
                _last_u['content'] = _last_u['content'].rstrip() + '\n\n' + _bg_entry
                messages = list(messages[:-1]) + [_last_u]
    user_suffix = turn_user_suffix(original_messages, messages)
    # Every message this turn adds to the engine's history, exactly as the engine saw it. "done" carries it
    # so the interface sends the same rounds back next turn instead of a reconstruction.
    turn_log = []
    vision_available = None

    def add(message):
        messages.append(message)
        turn_log.append(message)
    full = []

    # La reserva se ajusta para el contexto que se va a usar, no para el techo: con una
    # charla corta la cache de expertos recupera ~213 expertos y escribe mas rapido; con
    # una larga deja sitio para la KV y los grafos. STRATA_AGENT_VRAM_AUTO=0 lo apaga.
    if VRAM_AUTO:
        try:
            vram_policy.keep_reserve()          # a pending idle release must not act under this request
            st = vram_policy.current(ENGINE_PORT)
            if st.get("loaded") and st.get("context"):
                move = vram_policy.tune(ENGINE_PORT, messages, int(st["context"]))
                if move.get("applied"):
                    print("[vram] reserva %s -> %s MiB, cache %s expertos"
                          % (move.get("from"), move.get("to"), move.get("expert_slots")), flush=True)
        except Exception as e:
            print("[vram] ajuste omitido: %s" % str(e)[:90], flush=True)

    # Reserve the last round for an answer; keep schemas so the engine can parse attempts.
    rounds = min(100, max(2, int(body.get("rounds") or 50)))
    allowed = dict(active_allowed)
    routes = HUB.routes() if HUB and (allowed or DIFERIDAS) else {}
    aliases = web_tool_aliases(allowed, routes)
    if ask_user.NAME in allowed:
        aliases.setdefault("ask_user", ask_user.NAME)
    preguntas = 0
    guardado_en_turno = None     # ruta guardada con exito en esta vuelta, si la hubo
    denegada = None               # herramienta que el usuario rechazo; corta el turno
    escrituras_fallidas = 0       # fs_write grandes que fallaron en este turno (1 reintento)
    archivo_recordado = False     # ya se pidió una vez crear el archivo que solo se mostró en el chat
    action_nudges = 0
    solo_razonamiento = 0         # rondas que acabaron solo pensando (sin texto ni llamada)
    respuestas_vacias = 0         # respuestas sin nada (ni texto, ni razonamiento, ni llamada): se repiten
    draft_nudged = False
    llamadas = 0
    last_round_failed = False
    wrote_file = False
    fallos_forma = 0              # fallos de FORMA seguidos (no se ejecuto nada)
    fallos_contenido = 0          # fallos de CONTENIDO seguidos (ejecuto y devolvio la prueba)
    blocked_search_tools = set()
    wrap_up = False
    reasoning = ""
    import agent_resilience
    ventana = (ventana_contexto() or _entero(body.get("context_limit"))) if tools else 0
    if workspace is not ACCESS and (body.get('functions') or {}).get('files') and agent_profile != "text":
        from context_policy import project_messages as _archivar
        archivar = lambda msgs, keep: _archivar(msgs, workspace, keep_batches=keep)  # noqa: E731
    else:
        archivar = None
    reintentos_turno = 0
    lineas_en_blanco = 0          # replies of this turn that ran into blank lines and were cut
    pending_plan_note = ''
    if user_suffix:
        yield {"type": "prompt_suffix", "text": user_suffix}
    for rnd in range(rounds):
        final_round = bool(tools) and (wrap_up or rnd == rounds - 1)
        if control.cancelled.is_set():
            return
        if rnd and tools:
            # A long autonomous turn: keep the prompt within the model's window only once it nears the end.
            messages, ajuste = agent_resilience.fit(messages, ventana, tools=tools, archive=archivar, token_counter=PROMPT_TOKEN_COUNTER)
            if ajuste:
                yield from _tarjeta_contexto(rnd, ajuste)
        wire_messages = strip_all_reasoning(messages) if stable_reasoning else list(messages)
        if pending_plan_note and wire_messages and wire_messages[-1].get('role') == 'tool' and isinstance(wire_messages[-1].get('content'), str):
            # Attach transient plan nudge only to the outgoing tail of this single round so earlier
            # messages stay byte-identical to turn_log and never invalidate the prompt cache on Turn 2+.
            wire_messages[-1] = {**wire_messages[-1], 'content': wire_messages[-1]['content'] + '\n' + pending_plan_note}
            pending_plan_note = ''
        payload = {
            "model": model,
            "messages": split_tool_images(wire_messages),
            "stream": True,
            "return_progress": True,
            "conversation_id": body.get("conversation_id"),
            "chat_template_kwargs": {"no_date": True, "enable_thinking": effort != "none",
                                     # With all reasoning removed, keep the template's empty
                                     # think wrappers consistent between turns instead of
                                     # letting them disappear when the turn becomes history.
                                     "preserve_thinking": True if stable_reasoning else preserve_thinking,
                                     "compact_tool_prompt": False, "strata_native_tools": True},
        }
        if system_static_prefix:
            payload["_cache_static_prefix"] = system_static_prefix
        if body.get("source"):
            payload["_cache_source"] = body.get("source")
        if body.get("_stateless_cache_scope"):
            payload["_cache_stateless_scope"] = True
        for k in ("temperature", "top_p", "top_k", "min_p", "repetition_penalty",
                  "presence_penalty", "frequency_penalty", "max_tokens"):
            v = sampling.get(k)
            if v is not None and v != "":
                payload[k] = v
        seed = sampling.get("seed")
        if isinstance(seed, int) and seed > 0:
            payload["seed"] = seed
        if effort != "none":
            payload["reasoning_effort"] = effort
        if round_keeps_tools(tools, wrap_up, body):
            payload["tools"] = tools
            payload["strata_tool_drafts"] = True
        if body.get("native_stream") is True and not tools:
            # No tool orchestration is needed. Preserve native SSE frames without
            # decoding and encoding every token through a second JSON protocol.
            frame = []
            empty_frames = 0
            for raw in engine_chat_stream(payload, control):
                frame.append(raw)
                if not raw.strip():
                    trozo = b"".join(frame)
                    if b'"reasoning_content"' not in trozo and b'"reasoning"' not in trozo and re.search(rb'"content"\s*:\s*"(?:(?:\\[nrt])|\s)*"',trozo):empty_frames+=1
                    elif b'"content"' in trozo:empty_frames=0
                    if empty_frames>64:
                        control.bucle='blank output'
                        yield b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
                        return
                    yield trozo
                    frame.clear()
            if frame and not control.cancelled.is_set():
                yield b"".join(frame)
            return
        calls = {}
        drafts = {}
        index_slots = {}

        def draft_event(key, name, delta, *, raw=False):
            if key not in drafts:
                drafts[key] = {"id": f"tool_{rnd + 1}_draft_{len(drafts) + 1}",
                               "name": "mcp__draft", "raw": raw}
            draft = drafts[key]
            if name:
                draft["name"] = resolve_tool(name, routes, aliases)
            draft["chars"] = draft.get("chars", 0) + len(delta)
            if raw:
                if "fingerprint" not in draft:
                    draft["fingerprint"] = hashlib.sha256()
                    draft["started"] = False
                piece = delta if draft["started"] else delta.lstrip()
                draft["started"] = draft["started"] or bool(piece)
                draft["fingerprint"].update(piece.encode("utf-8"))
                draft.setdefault("parts", []).append(piece)
                if draft["name"] == "mcp__draft":
                    draft["prefix"] = (draft.get("prefix", "") + piece)[:256]
                    match = (re.match(r'<function=\s*"([^"\n]+)"\s*,\s*"arguments"\s*:', draft["prefix"])
                             or re.search(r'<function=([A-Za-z0-9_.-]+)\s*>', draft["prefix"])
                             or re.search(r'"name"\s*:\s*"([^"\n]+)"', draft["prefix"]))
                    if match:
                        candidate = resolve_tool(match[1], routes, aliases)
                        if candidate in allowed:
                            draft["name"] = candidate
            return {"type": "tool_draft", "id": draft["id"], "name": draft["name"],
                    "delta": delta, "round": rnd + 1, "status": "drafting"}

        intento = 0
        primer_fallo = None
        while True:
            calls.clear()
            drafts.clear()
            index_slots.clear()
            finish_reason = None
            content_parts = []
            blank_tail = 0
            corte_blanco = False
            reasoning_parts = []
            f_content, f_reason = CallFilter(), CallFilter()   # para que la marca cruda no se vea ni un instante
            stream = engine_chat_stream(payload, control)
            try:
                for raw in stream:
                    line = raw.decode("utf-8", "ignore").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except ValueError:
                        continue
                    if obj.get("error"):
                        error = obj["error"]
                        raise RuntimeError(error.get("message", "El motor interrumpió la respuesta.") if isinstance(error, dict) else str(error))
                    draft = obj.get("strata_tool_draft")
                    if isinstance(draft, dict) and draft.get("id"):
                        yield draft_event(draft["id"], draft.get("name"), draft.get("delta", ""), raw=True)
                    complete = obj.get("strata_tool_complete")
                    if isinstance(complete, dict) and isinstance(complete.get("arguments"), dict):
                        slot = next((call for call in calls.values() if call["id"] == complete.get("id")), None)
                        if slot is not None and slot["name"] == complete.get("name"):
                            slot["arguments"] = json.dumps(complete["arguments"], ensure_ascii=False)
                    if isinstance(obj.get("usage"), dict):
                        yield {"type": "usage", "usage": obj["usage"], "round": rnd + 1}
                    if isinstance(obj.get("live_telemetry"), dict):
                        yield {"type": "live_telemetry", "live": obj["live_telemetry"], "round": rnd + 1}
                    elif isinstance(obj.get("prompt_progress"), dict):
                        lp = obj["prompt_progress"]
                        pt, pr, pm = lp.get("total"), lp.get("processed"), lp.get("time_ms")
                        pc = lp.get("cache") or 0
                        live_pp = {"state": "reading", "prompt_read": pr, "prompt_total": pt}
                        if isinstance(pm, (int, float)) and pm > 0 and isinstance(pr, (int, float)) and pr > pc:
                            live_pp["prefill"] = round((pr - pc) / (pm / 1000.0), 1)
                        yield {"type": "live_telemetry", "live": live_pp, "round": rnd + 1}
                    if isinstance(obj.get("timings"), dict):
                        yield {"type": "timings", "timings": obj["timings"], "round": rnd + 1}
                    ch = (obj.get("choices") or [{}])[0]
                    finish_reason = ch.get("finish_reason") or finish_reason
                    d = ch.get("delta") or {}
                    reason_chunk = d.get("reasoning_content") or d.get("reasoning")
                    if reason_chunk:
                        reasoning_parts.append(reason_chunk)
                        show = f_reason.feed(reason_chunk)
                        if show:
                            yield {"type": "reasoning", "text": show}
                        if tools and f_reason.empty_openers >= 3:
                            finish_reason = "tool_loop"
                            break
                    if d.get("content"):
                        fragment=d["content"]
                        blank_tail=0 if fragment.strip() else blank_tail+fragment.count("\n")
                        if blank_tail>64:
                            # A reply that runs into blank lines (Ling Tiny right after a context trim, 2026-12-07)
                            # is cut there and the model is asked to go on: ending the whole turn at the first one
                            # lost a task that was half done. A second one in the same turn ends it.
                            lineas_en_blanco+=1;corte_blanco=True
                            content_parts=["".join(content_parts).rstrip()]
                            if lineas_en_blanco>=2 or not tools or rnd>=rounds-1:
                                control.bucle="blank output";finish_reason="tool_loop"
                            else:
                                finish_reason="stop"
                            break
                        content_parts.append(d["content"])
                        show = f_content.feed(d["content"])
                        if show:
                            yield {"type": "content", "text": show}
                        if tools and f_content.empty_openers >= 3:
                            finish_reason = "tool_loop"
                            break
                    for tc in d.get("tool_calls") or []:
                        raw_index = tc.get("index", 0)
                        if not isinstance(raw_index, int):
                            try:
                                raw_index = int(raw_index)
                            except (TypeError, ValueError):
                                raw_index = 0
                        tid = tc.get("id") or ""
                        slot_index = index_slots.get(raw_index)
                        if slot_index is None:
                            slot_index = raw_index if raw_index not in calls else (max(calls) + 1 if calls else 0)
                            index_slots[raw_index] = slot_index
                        elif tid and calls[slot_index]["id"] and calls[slot_index]["id"] != tid:
                            # Numeric index reused for a different call id: separate slot, never merge arguments.
                            slot_index = (max(calls) + 1) if calls else 0
                            index_slots[raw_index] = slot_index
                        slot = calls.setdefault(slot_index, {"id": "", "name": "", "arguments": ""})
                        if tid:
                            slot["id"] = tid
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["name"] = fn["name"]
                        delta = fn.get("arguments") or ""
                        slot["arguments"] += delta
                        # Draft key bound to the slot number alone: independent of when the id chunk arrives.
                        key = slot.setdefault("draft_key", f"slot_{slot_index}")
                        prior = drafts.get(key)
                        if not prior or not prior["raw"]:
                            yield draft_event(key, slot["name"], delta)
                        slot["trace_id"] = drafts[key]["id"]
                break
            except Exception as error:
                stream.close()
                if control.cancelled.is_set():
                    return
                tipo = agent_resilience.classify(error)
                primer_fallo = primer_fallo or time.monotonic()
                if not tipo or not agent_resilience.allowed(tipo, intento + 1, time.monotonic() - primer_fallo) or \
                        reintentos_turno >= RECUPERACIONES_TURNO:
                    raise
                intento += 1
                reintentos_turno += 1
                # What this attempt already showed is withdrawn: the retry writes it again.
                if content_parts:
                    yield {"type": "content_fixed", "text": "".join(full)}
                for draft in drafts.values():
                    yield {"type": "tool_result", "id": draft["id"], "name": draft["name"], "ok": False,
                           "executed": False, "status": "interrupted",
                           "result": "La respuesta se interrumpió antes de completar la llamada; se repite."}
                if tipo == "overflow":
                    messages, ajuste = agent_resilience.fit(messages, ventana, tools=tools, archive=archivar, force=True, token_counter=PROMPT_TOKEN_COUNTER)
                    payload["messages"] = messages
                    if not ajuste:
                        raise
                    yield from _tarjeta_contexto(rnd, ajuste)
                    espera = 0.0
                else:
                    espera = agent_resilience.delay(intento, getattr(error, "retry_after_ms", None))
                yield from _tarjeta_reintento(rnd, intento, agent_resilience.ATTEMPTS.get(tipo), tipo, error, espera)
                if control.cancelled.wait(espera):
                    return

        stream.close()          # si la barrera corto la lectura, se suelta la peticion al motor
        if control.cancelled.is_set():
            return
        if control.bucle:
            # Se corto un desborde: la vuelta se cierra con un resumen util, no con las
            # versiones sin usar que venia acumulando.
            texto = "".join(content_parts)
            limpio, _ = final_tool_text(texto)
            previo = (limpio[:900].rstrip() + " ...") if len(limpio) > 900 else limpio
            full.append(_cierre_bucle(control, previo, guardado_en_turno))
            final = "".join(full)
            yield {"type": "content_fixed", "text": final}
            yield {"type": "done", "turn": turn_log, "finish_reason": finish_reason or "", "content": final, "reasoning_content": "".join(reasoning_parts)}
            return
        tail_reason, tail_content = f_reason.flush(), f_content.flush()   # lo retenido por si la marca venia partida
        if tail_reason:
            yield {"type": "reasoning", "text": tail_reason}
        if tail_content:
            yield {"type": "content", "text": tail_content}
        ordered = [calls[k] for k in sorted(calls)]
        large_write_drafts = {d["id"] for d in drafts.values()
                              if d["name"] == "pc__fs_write" and d["chars"] >= 512}
        for call in ordered:
            call["name"] = resolve_tool(call["name"], routes, aliases)
            try:
                parsed_args = json.loads(call["arguments"] or "{}")
            except ValueError:
                parsed_args = None
            if parsed_args == {} and not final_round and finish_reason in ("stop", "tool_calls"):
                draft = drafts.get(call["draft_key"], {})
                if draft.get("parts") and draft["name"] == call["name"] and call["name"] in allowed:
                    # The native parser reports {} for a flat envelope. Only
                    # recover fields from the raw draft with this same call ID.
                    flat = complete_json_call("".join(draft["parts"]), allowed, aliases, flat_only=True)
                    if flat and flat[0] == call["name"]:
                        parsed_args = flat[1]
            call["args_valid"] = isinstance(parsed_args, dict)
            call["parsed_args"] = {k: v for k, v in parsed_args.items() if k not in PC_PRIVATE_ARGS} if call["args_valid"] else {}
        raw_content = "".join(content_parts)
        raw_reasoning = "".join(reasoning_parts)
        eof_drafts = None
        if finish_reason == "stop" and not final_round and not ordered:
            eof_drafts = {d["fingerprint"].digest(): d["name"] for d in drafts.values()
                          if d.get("fingerprint") is not None and d["name"] in allowed}
        recovered, content, attempted = recover_text_calls(raw_content, allowed, eof_drafts=eof_drafts, aliases=aliases)
        thought_calls, reasoning, thought_attempted = recover_text_calls(raw_reasoning, allowed, terminal=True, aliases=aliases)
        cut_call = finish_reason in ("length", "content_filter", "tool_loop") and bool(ordered or attempted or thought_attempted)
        if reasoning != raw_reasoning:
            yield {"type": "reasoning_fixed", "text": reasoning}
        if final_round:
            for draft in drafts.values():
                yield {"type": "tool_result", "id": draft["id"], "name": draft["name"], "ok": False,
                       "executed": False, "status": "blocked", "result": "Se alcanzó el límite de rondas."}
            if ordered or drafts or attempted or thought_attempted or not content.strip():
                suffix = ("El modelo no pudo completar otra llamada. Las acciones pendientes quedaron sin ejecutar."
                          if wrap_up else "Se alcanzó el límite de rondas de herramientas. Las llamadas pendientes quedaron sin ejecutar.")
                content = content.rstrip() + ("\n\n" if content.strip() or any(full) else "") + suffix
            final = "".join(full) + content
            if content != raw_content:
                yield {"type": "content_fixed", "text": final}
            yield {"type": "done", "turn": turn_log, "finish_reason": finish_reason or "", "content": final, "reasoning_content": reasoning,
                   "final": {"content": content, "reasoning_content": reasoning}}
            return

        full.append(content)
        if content != raw_content:
            yield {"type": "content_fixed", "text": "".join(full)}
        if cut_call:
            ordered = []
        elif not ordered and allowed:
            ordered = recovered or (thought_calls if not content.strip() else [])
            if not ordered and finish_reason in ("stop", "tool_calls"):
                for draft in drafts.values():
                    decoded = complete_draft_call("".join(draft.get("parts", [])), allowed, aliases)
                    if decoded:
                        name, args = decoded
                        args = {k: v for k, v in args.items() if k not in PC_PRIVATE_ARGS}
                        ordered.append({"id": "", "name": name, "arguments": json.dumps(args, ensure_ascii=False),
                                        "args_valid": True, "parsed_args": args, "trace_id": draft["id"]})
        # A recovered textual call can correspond to the unfinished native
        # draft of the same tool. Preserve its card while transitioning to execution.
        used = {c["trace_id"] for c in ordered if c.get("trace_id")}
        for call in ordered:
            if call.get("trace_id"):
                continue
            candidate = next((draft for draft in drafts.values()
                              if draft["id"] not in used and draft["name"] == call["name"]), None)
            if candidate:
                call["trace_id"] = candidate["id"]
                used.add(candidate["id"])
        rejected = [draft for draft in drafts.values() if draft["id"] not in used]
        draft_error = ("Se alcanzó el límite de generación antes de completar la llamada."
                       if finish_reason == "length" else
                       "El borrador no contiene una llamada completa con el formato esperado.")
        for draft in rejected:
            yield {"type": "tool_result", "id": draft["id"], "name": draft["name"],
                   "result": draft_error + " La herramienta no se ejecutó.",
                   "ok": False, "executed": False, "status": "error"}
        if not ordered:
            if any(d["id"] in large_write_drafts for d in rejected):
                fallos_forma += 1
                fallos_contenido = 0
                last_round_failed = True
                retry_draft = bool(tools) and not wrap_up and fallos_forma < REFLEXIONES_MAX and rnd < rounds - 1
                if retry_draft:
                    has_resume = (
                        any(((t.get("function") or {}).get("name") or "") == "pc__draft_resume" for t in (tools or []))
                        or "pc__draft_resume" in DIFERIDAS
                    )
                    hint = (
                        "An incomplete large write was saved as a draft on disk and NOT written to the final file. "
                        "Do NOT stop and do NOT rewrite the whole file from scratch: call pc__draft_resume() to locate "
                        "the saved prefix, copy it to the target filename with pc__fs_copy(source=..., destination=..., mode='new'), "
                        "and finish the missing ending with pc__fs_edit."
                        if has_resume else
                        "Call not executed: your large write was truncated before completion. Retry cleanly with valid "
                        "JSON arguments, or split the file into smaller steps."
                    )
                    add({"role": "assistant", "content": content, "reasoning_content": reasoning})
                    add({"role": "tool", "content": "[Recovery: " + hint + "]"})
                    if content.strip():
                        full.append("\n\n")
                        yield {"type": "content", "text": "\n\n"}
                    continue
                final = "".join(full).rstrip()
                final += ("\n\n" if final else "") + "El archivo quedó como borrador. Ábrelo en la llamada Guardar archivo para copiarlo o descargarlo."
                yield {"type": "content_fixed", "text": final}
                yield {"type": "done", "turn": turn_log, "finish_reason": finish_reason or "", "content": final, "reasoning_content": reasoning}
                return
            if tools and (attempted or thought_attempted or cut_call or rejected or finish_reason == "tool_calls"):
                fallos_forma += 1
                fallos_contenido = 0
                last_round_failed = True
                if finish_reason == "tool_loop":
                    detail = "El modelo repitió el inicio de la llamada sin escribir argumentos."
                elif cut_call:
                    detail = "La llamada quedó interrumpida por el límite de generación."
                else:
                    detail = "El modelo emitió una llamada con formato o argumentos inválidos."
                retry = fallos_forma < REFLEXIONES_MAX and rnd < rounds - 2
                if not rejected:
                    trace_id = f"tool_{rnd + 1}_invalid"
                    yield {"type": "tool", "id": trace_id, "name": "mcp__invalid_call", "args": {},
                           "round": rnd + 1, "status": "running"}
                    yield {"type": "tool_result", "id": trace_id, "name": "mcp__invalid_call",
                           "result": detail + " La llamada no se ejecutó.", "ok": False, "executed": False,
                           "status": "error", "elapsed_ms": 0}
                if rnd < rounds - 1:
                    # Tool feedback carries recovery instructions without
                    # inventing a user message or executing the malformed call.
                    if retry:
                        instruction = ("Call not executed. Retry only if needed, with complete arguments. "
                                       "In JSON strings, escape quotes, backslashes and newlines. "
                                       + _formato_esperado(plantilla_del_modelo))
                    else:
                        wrap_up = True
                        instruction = ("Call not executed. Answer without further tool calls. "
                                       "Provide requested text or code in chat. State which actions remain undone.")
                    add({"role": "assistant", "content": content, "reasoning_content": reasoning})
                    add({"role": "tool", "content": instruction})
                    if content.strip():
                        full.append("\n\n")
                        yield {"type": "content", "text": "\n\n"}
                    continue
                suffix = detail + " La llamada no se ejecutó."
                final = "".join(full).rstrip()
                final = (final + "\n\n" if final else "") + suffix
                yield {"type": "content_fixed", "text": final}
                yield {"type": "done", "turn": turn_log, "finish_reason": finish_reason or "", "content": final, "reasoning_content": reasoning}
                return
            # Nothing at all (no text, no reasoning, no call): a provider hiccup more than an answer. Cline
            # (retry-empty-response middleware) and Roo Code repeat the same request; so does this, twice.
            if (not content.strip() and not (raw_reasoning or "").strip() and not drafts and not attempted
                    and not thought_attempted and not wrap_up and rnd < rounds - 1 and respuestas_vacias < 2):
                respuestas_vacias += 1
                yield from _tarjeta_reintento(rnd, respuestas_vacias, 2, "empty", "", 0)
                continue
            # Only thinking, no reply and no call (seen 2026-11-17 with an API model planning a voxel island:
            # the provider's output limit ran out inside the reasoning). Ending here showed "the model
            # finished without returning text" and the work was lost; ask it to act instead.
            if (tools and not content.strip() and (raw_reasoning or "").strip() and not wrap_up
                    and rnd < rounds - 1 and solo_razonamiento < 2):
                solo_razonamiento += 1
                if finish_reason == "length":
                    has_fs_write = (
                        any(((t.get("function") or {}).get("name") or "") == "pc__fs_write" for t in (tools or []))
                        or "pc__fs_write" in DIFERIDAS
                    )
                    part_hint = (" (for a large file, write the first part with pc__fs_write, then complete/extend "
                                 "the ending block with pc__fs_edit)") if has_fs_write else ""
                    aviso_vacio = ("[Recovery: your reasoning used up the whole output budget before you acted, so "
                                   "nothing was done. Do not plan again in detail. Act now: call the tool for the next "
                                   "step" + part_hint + ", or answer the user.]")
                else:
                    aviso_vacio = ("[Recovery: you ended the turn after thinking, with no reply and no tool call. "
                                   "Continue now: call the next tool, or give the user your answer.]")
                add({"role": "assistant", "content": "", "reasoning_content": reasoning})
                add({"role": "tool", "content": aviso_vacio})
                continue
            if not content.strip() and not "".join(full).strip() and (raw_reasoning or "").strip():
                # The interface translates this exact phrase (an error event, not reply text).
                yield {"type": "error", "text": (
                    "El modelo agotó su límite de salida mientras razonaba y no llegó a responder. Prueba con "
                    "menos esfuerzo de razonamiento o pide la tarea por partes."
                    if finish_reason == "length" else
                    "El modelo terminó de razonar sin escribir una respuesta. Puedes pedirle que continúe.")}
                return
            # The user asked for a named file, the model showed code in the reply and created nothing:
            # give it one more round to actually write it (models do this despite the tool rule).
            missing = None if archivo_recordado or rnd >= rounds - 1 else archivo_no_creado(messages, tools, content)
            if missing:
                archivo_recordado = True
                add({"role": "assistant", "content": content, "reasoning_content": reasoning})
                add({"role": "tool", "content": (
                    "[Recovery: %s was NOT created; the code only appeared in your reply. Call fs_write now with "
                    "path %s and the complete content, then verify it.]" % (missing, missing))})
                full.append("\n\n")
                yield {"type": "content", "text": "\n\n"}
                continue
            if not wrap_up and not final_round and rnd < rounds - 1:
                should_nudge, nudge_kind, target_hint = _should_nudge_incomplete_turn(
                    content, messages, tools, workspace, wrote_file,
                    llamadas, last_round_failed, bool(body.get("resume_draft")), action_nudges,
                    draft_nudged=draft_nudged,
                )
                if corte_blanco and not should_nudge and action_nudges < 3:
                    should_nudge, nudge_kind = True, "blank"
                if should_nudge:
                    action_nudges += 1
                    last_round_failed = False
                    if nudge_kind == "draft":
                        draft_nudged = True
                        msg_nudge = (
                            "[Recovery: your reply called 0 tools while a pending interrupted draft still exists for %s. "
                            "Do not narrate what you will do — call pc__draft_resume() or read the recovered file with "
                            "pc__fs_read right now, copy it with pc__fs_copy(source=..., destination=%r, mode='new'), "
                            "and finish the missing ending with pc__fs_edit.]" % (target_hint, target_hint)
                        )
                    elif nudge_kind == "fake_call":
                        # Keep only what came before the imitation, so the history does not teach the format again.
                        content = _FAKE_CALL_RE.split(content, 1)[0].rstrip()
                        msg_nudge = (
                            "[Recovery: you wrote a tool call as text (the archived-batch record), so nothing ran. "
                            "Archived records only describe earlier rounds; they are not a way to call tools. "
                            "Call the tool now through the normal tool-call interface.]"
                        )
                    elif nudge_kind == "blank":
                        msg_nudge = (
                            "[Recovery: your previous reply ran into blank lines and was cut off there. Continue the "
                            "task now: call the next tool, or give your final answer if everything is done.]"
                        )
                    elif nudge_kind == "promise":
                        msg_nudge = (
                            "[Recovery: you stated you were going to perform an action, but emitted 0 tool calls. "
                            "Do NOT stop or narrate — invoke the appropriate tool right now to complete the task.]"
                        )
                    else:
                        msg_nudge = (
                            "[Recovery: the previous tool step failed and no follow-up tool was called. "
                            "Rectify the arguments or approach and call the next tool now until the task is complete.]"
                        )
                    add({"role": "assistant", "content": content, "reasoning_content": reasoning})
                    add({"role": "tool", "content": msg_nudge})
                    full.append("\n\n")
                    yield {"type": "content", "text": "\n\n"}
                    continue
            yield {"type": "done", "finish_reason": finish_reason or "", "content": "".join(full), "reasoning_content": reasoning,
                   "turn": turn_log, "final": {"content": content, "reasoning_content": reasoning}}
            return

        for call in ordered:
            call["parsed_args"] = {key: value for key, value in call["parsed_args"].items() if key not in PC_PRIVATE_ARGS}
            # A deferred tool called directly (instead of through tools__call) is routed through
            # the bridge transparently. Keep the canonical call in history as well, so the next
            # round shows the model the format that actually works instead of repeating the bad one.
            if call.get("args_valid") and "tools__call" in allowed and call["name"] in DIFERIDAS:
                bridged = _bridge_args_for_direct_deferred(call["name"], call.get("parsed_args"))
                if bridged is not None:
                    call["name"] = "tools__call"
                    call["parsed_args"] = bridged
            # A call recovered from text has no id. The rounds are sent back verbatim on later turns, so the id
            # must be unique in the conversation (Anthropic refuses repeated tool_use ids), not call_0 each round.
            if not call["id"]:
                call["id"] = "call_" + secrets.token_hex(8)
        add({
            "role": "assistant",
            "content": content,
            "reasoning_content": reasoning,
            "tool_calls": [{"id": c["id"] or f"call_{i}", "type": "function",
                            "function": {"name": c["name"], "arguments": json.dumps(c["parsed_args"], ensure_ascii=False)}}
                           for i, c in enumerate(ordered)]})
        failed_file = False
        llamadas += len(ordered)
        round_had_failure = False
        round_used_computer = False
        turn_trace_ids = set()
        round_plan_updated = False
        parallel_futures = {}
        parallel_pool = None
        if len(ordered) >= 2 and HUB is not None:
            from concurrent.futures import ThreadPoolExecutor
            from output_paths import prepare_output_paths
            from tool_approvals import APPROVALS, needs_approval, live_mode
            _p_mode = live_mode(approval_chat_id, body.get('permission_mode', 'ask'))
            if _p_mode not in ('ask', 'auto', 'run', 'full'):
                _p_mode = 'ask'
            _p_full = ACCESS.snapshot()['mode'] == 'full_pc'
            _p_rem = approval_chat_id if agent_profile != "light" else None
            _p_candidates = []
            for _idx, _call in enumerate(ordered):
                _nm = _call.get('name')
                _ar = _call.get('parsed_args')
                if needs_approval(_p_mode, _nm, _ar, agent_profile, _p_full) and not APPROVALS.granted(_p_rem, _nm):
                    # Stop pre-launching once any earlier call requires interactive approval so denied
                    # turns never run later side effects speculatively.
                    break
                if (not _call.get('args_valid') or _nm not in ('pc__terminal', 'pc__shell_run')
                        or _nm not in allowed or not isinstance(_ar, dict)):
                    # Stop at the first non-stateless-terminal call (e.g. pc__fs_write) so later
                    # terminal calls never start before earlier file/tool side effects complete.
                    break
                if (str(_ar.get('action') or 'run').strip().lower() != 'run'
                        or _ar.get('persistent') or _ar.get('pty') or _ar.get('tab_id')
                        or _ar.get('background') or _ar.get('interactive')):
                    break
                try:
                    validate_tool_arguments(allowed.get(_nm), _ar, strict=True, tool_name=_nm)
                    _ca = prepare_output_paths(_nm, _ar, workspace, _p_full)
                    workspace.check_tool(_nm.split('__', 1)[1], _ca, _p_full)
                    if ticket is not None:
                        _ca['_pc_workspace'] = ticket
                    if _p_full:
                        _ca['_pc_access_key'] = PC_ACCESS_KEY
                    _p_candidates.append((_idx, _nm, _ca))
                except Exception:
                    continue
            if len(_p_candidates) >= 2:
                # Re-check live approval mode right before spawning futures so a live mode
                # tightening during prelaunch preparation can never speculatively execute denied calls.
                _cur_mode = live_mode(approval_chat_id, body.get('permission_mode', 'ask'))
                if _cur_mode not in ('ask', 'auto', 'run', 'full'):
                    _cur_mode = 'ask'
                _cur_full = ACCESS.snapshot()['mode'] == 'full_pc'
                _safe_candidates = []
                if _cur_full == _p_full:
                    for _idx, _nm, _ca in _p_candidates:
                        if needs_approval(_cur_mode, _nm, _ca, agent_profile, _cur_full) and not APPROVALS.granted(_p_rem, _nm):
                            break
                        _safe_candidates.append((_idx, _nm, _ca))
                if len(_safe_candidates) >= 2:
                    parallel_pool = ThreadPoolExecutor(max_workers=min(6, len(_safe_candidates)), thread_name_prefix='term-par')
                    _sig = control.cancel_signal(False)
                    for _idx, _nm, _ca in _safe_candidates:
                        parallel_futures[_idx] = parallel_pool.submit(HUB.call, _nm, _ca, _sig)
        for i, c in enumerate(ordered):
            if control.cancelled.is_set():
                if parallel_pool is not None:
                    parallel_pool.shutdown(wait=False, cancel_futures=True)
                return
            args = c["parsed_args"]
            name = c["name"]
            trace_id = c.get("trace_id") or f"tool_{rnd + 1}_{i + 1}"
            if trace_id in turn_trace_ids:
                trace_id = f"tool_{rnd + 1}_{i + 1}"
            while trace_id in turn_trace_ids:
                trace_id += "_x"
            turn_trace_ids.add(trace_id)
            c["trace_id"] = trace_id
            yield {"type": "tool", "id": trace_id, "call_id": c["id"] or f"call_{i}",
                   "name": name, "args": args, "round": rnd + 1, "status": "validating"}
            started = time.monotonic()
            ok = executed = False
            source_truncated = False
            source_chars = None
            aviso = None
            status = "error"
            try:
                bridge_answered = False
                from tool_approvals import APPROVALS, needs_approval, live_mode
                approval_mode = live_mode(approval_chat_id, body.get('permission_mode', 'ask'))
                if approval_mode not in ('ask', 'auto', 'run', 'full'):
                    approval_mode = 'ask'
                full_pc_access = ACCESS.snapshot()['mode'] == 'full_pc'
                if name == 'tools__search' and name in allowed:
                    text = json.dumps(deferred_search(args.get('query'), args.get('limit'),
                                                      args.get('group')), ensure_ascii=False)
                    ok = True; status = 'completed'; executed = True; bridge_answered = True
                elif name == 'tools__call' and name in allowed:
                    inner = str(args.get('name') or '').strip()
                    inner_args = args.get('arguments')

                    def _as_dict(value):
                        if isinstance(value, str):
                            try:
                                decoded = json.loads(value)
                                return decoded if isinstance(decoded, dict) else value
                            except ValueError:
                                return value
                        return value

                    # Some local chat templates append a trailing "<parameter=name> tool" marker inside the
                    # arguments string and drop the envelope name (observed as "(empty)"). Recover both.
                    if isinstance(inner_args, str):
                        marker = re.search(r'<\s*parameter\s*=\s*name\s*>\s*([A-Za-z0-9_.-]+)\s*(?:</\s*parameter\s*>)?', inner_args)
                        if marker:
                            if not inner:
                                inner = marker.group(1).strip()
                            cleaned = (inner_args[:marker.start()] + inner_args[marker.end():]).strip()
                            decoded = _as_dict(cleaned)
                            inner_args = decoded if isinstance(decoded, dict) else cleaned
                    inner_args = _as_dict(inner_args)

                    def _infer_deferred(provided):
                        # Missing envelope name: only recover when exactly one tool schema accepts the fields.
                        if not isinstance(provided, dict) or not provided:
                            return ''
                        found = []
                        for candidate in sorted(set(DIFERIDAS) | set(allowed)):
                            if candidate in ('tools__call', 'tools__search'):
                                continue
                            schema = allowed.get(candidate) or (DIFERIDAS.get(candidate) or {}).get('parameters') or {}
                            props = set((schema.get('properties') or {}))
                            required = set(schema.get('required') or [])
                            if set(provided) <= props and required <= set(provided):
                                found.append(candidate)
                        return found[0] if len(found) == 1 else ''

                    if not inner:
                        flat = {key: value for key, value in args.items() if key not in ('name', 'arguments')}
                        if isinstance(inner_args, dict) and inner_args:
                            nested_name = inner_args.get('name')
                            if isinstance(nested_name, str) and nested_name.strip():
                                inner = nested_name.strip()
                                inner_args = _as_dict(inner_args.get('arguments'))
                            else:
                                inner = _infer_deferred(inner_args)
                        elif not inner_args and flat:
                            inner = _infer_deferred(flat)
                            if inner:
                                inner_args = flat
                    # Small models sometimes wrap an extra tools__call layer inside another one:
                    # unwrap cleanly (bounded) to the real target tool call.
                    for _ in range(3):
                        if inner != 'tools__call' or not isinstance(inner_args, dict) or not isinstance(inner_args.get('name'), str):
                            break
                        inner = inner_args['name'].strip()
                        inner_args = _as_dict(inner_args.get('arguments'))

                    if inner == 'tools__search':
                        qargs = inner_args if isinstance(inner_args, dict) else {}
                        text = json.dumps(deferred_search(qargs.get('query'), qargs.get('limit'),
                                                          qargs.get('group')), ensure_ascii=False)
                        ok = True; status = 'completed'; executed = True; bridge_answered = True
                    elif inner in disabled_frozen:
                        text = 'error: tool "%s" was disabled by the user for this conversation. Do not retry it unless the user enables it.' % inner
                        status = 'blocked'; bridge_answered = True
                    elif inner not in allowed and inner not in DIFERIDAS:
                        matches = sorted(k for k in DIFERIDAS if k.endswith('__' + inner)) if inner else []
                        if not matches and inner:
                            # Natural phrases ('web search', 'write file') map to tool name tokens via synonym expansion.
                            qterms = set(t for t in _deferred_terms(inner) if t.isascii())
                            ranked = []
                            for cand_name in DIFERIDAS:
                                ctokens = set(re.findall(r'[a-z0-9]+', cand_name.lower()))
                                overlap = len(qterms & ctokens)
                                if overlap:
                                    ranked.append((overlap, cand_name))
                            ranked.sort(key=lambda item: (-item[0], item[1]))
                            matches = [name_c for _, name_c in ranked[:3]]
                        if not matches and inner:
                            import difflib
                            matches = difflib.get_close_matches(inner, sorted(DIFERIDAS), n=3, cutoff=0.45)
                            if matches:
                                text = ('error: unknown deferred tool "%s"; did you mean %s? Call tools__call with the exact name.'
                                        % (inner, ' or '.join(repr(m) for m in matches)))
                        elif matches:
                            text = ('error: "%s" is missing its server prefix; call tools__call with the exact full name %s.'
                                    % (inner, ' or '.join(repr(m) for m in matches[:3])))
                        if not inner:
                            text = ('error: tools__call needs "name" (the exact deferred tool) and "arguments" '
                                    '(an object with its parameters). Call tools__search with a few words about what '
                                    'you want to do, then tools__call with the exact name it returns.')
                        elif not matches:
                            text = ('error: "%s" is not an available deferred tool. Call tools__search with a few words '
                                    'about what you want to do, then tools__call with the exact name it returns.' % inner)
                        status = 'blocked'; bridge_answered = True
                    elif not isinstance(inner_args, dict):
                        text = 'error: tools__call "arguments" must be a JSON object with the parameters of "%s".' % inner
                        status = 'blocked'; bridge_answered = True
                    else:
                        name = inner; args = dict(inner_args)
                        modern_tool_arguments(name, args)
                        # Validate the real tool schema (resident or deferred) before any side effect.
                        deferred_schema = allowed.get(name) or (DIFERIDAS.get(name) or {}).get('parameters') or {}
                        try:
                            validate_tool_arguments(deferred_schema, args,
                                                    strict=name.startswith(("pc__", "search__", "web__")),
                                                    tool_name=name)
                        except ValueError as error:
                            required = deferred_schema.get('required') or []
                            props = deferred_schema.get('properties') or {}
                            fields = []
                            for key in required:
                                desc = str((props.get(key) or {}).get('description') or '')[:120]
                                fields.append('%s (%s)' % (key, desc) if desc else str(key))
                            detail = (' Required fields: %s.' % '; '.join(fields)) if fields else ''
                            text = ('error: %s.%s Retry tools__call for %s directly with corrected arguments.'
                                    % (str(error).rstrip('.'), detail, name))
                            status = 'blocked'; bridge_answered = True
                if bridge_answered:
                    pass
                elif denegada:
                    # Tras un "no" del usuario no se pide ni ejecuta nada mas en este turno.
                    text = "error: NOT EXECUTED: the user denied an earlier tool call in this turn."
                    status = "blocked"
                elif name in disabled_frozen:
                    text = 'error: tool "%s" was disabled by the user for this conversation. Do not retry it unless the user enables it.' % name
                    status = "blocked"
                elif name not in allowed and name not in DIFERIDAS:
                    text = "error: tool is not enabled for this conversation. Do not retry it unless the user enables it."
                    status = "blocked"
                elif not c["args_valid"]:
                    text = "error: tool arguments must be a valid JSON object."
                elif name.startswith("computer__") and name != "computer__release" and control.computer_cancelled.is_set():
                    # A non-error result tells the model the user stopped Computer Use; it must not
                    # treat this as a failure or keep trying computer tools in this reply.
                    text = COMPUTER_CANCELLED_TEXT
                    ok = True
                    status = "completed"
                    executed = False
                elif name == ask_user.NAME:
                    # One call can carry several questions. The interface shows them one per screen,
                    # numbered, and returns one line per question in the same order.
                    pending_questions = ask_user.clean_questions(args)
                    if preguntas >= ask_user.MAX_PER_TURN:
                        text = ("error: you already asked %d questions in this turn. Do not ask again; continue with "
                                "your best judgment and state your assumptions." % preguntas)
                        status = "blocked"
                    else:
                        preguntas += 1
                        yield {"type": "tool_state", "id": trace_id, "name": name, "status": "running"}
                        _hide_computer_overlay()
                        question = ask_user.QUESTIONS.create(pending_questions, chat_id)
                        yield {**question, "tool_id": trace_id}
                        executed = True
                        outcome, answer = ask_user.QUESTIONS.wait(question["id"], control.cancelled)
                        if outcome == "cancelled":
                            return
                        text, ok, status = ask_user.result_text(outcome, answer), True, "completed"
                        aviso = {"kind": "question", "outcome": outcome, "answer": answer}
                elif name in ('agent__plan', 'agent__goal', 'agent__schedule', 'agent__subagent', 'computer__release'):
                    schema = allowed.get(name)
                    if schema is None:
                        deferred_schema = DIFERIDAS.get(name) or {}
                        schema = deferred_schema.get('parameters') or deferred_schema
                    validate_tool_arguments(schema, args, strict=True, tool_name=name)
                    if name == 'computer__release':
                        _hide_computer_overlay()
                        text = 'Computer Use session ended. Call any computer tool again if you need the computer later.'
                        ok = executed = True
                        status = 'completed'
                    elif name == 'agent__plan':
                        from planning_tools import plan as write_plan
                        text = write_plan(chat_id, args)
                        ok = executed = True
                        status = 'completed'
                        round_plan_updated = True
                    elif name == 'agent__goal':
                        from planning_tools import goal as write_goal
                        text = write_goal(chat_id, args)
                        ok = executed = True
                        status = 'completed'
                    elif name == 'agent__schedule':
                        from schedule_tool import handle as schedule_action
                        remember_in = approval_chat_id if agent_profile != 'light' else None
                        if (needs_approval(approval_mode, name, args, agent_profile, full_pc_access)
                                and not APPROVALS.granted(remember_in, name)):
                            approval = APPROVALS.create(name, args, remember_in)
                            yield approval
                            if not APPROVALS.wait(approval['id'], control.cancelled):
                                if not control.cancelled.is_set():
                                    denegada = name
                                raise AccessDenied('User denied or cancelled this tool call. Do not retry it without new authorization.')
                        text = schedule_action(args)
                        ok = executed = True
                        status = 'completed'
                    else:
                        from subagent import child_body, clean_args as clean_subagent, result_text
                        task, context, max_rounds = clean_subagent(args)
                        child_rounds = max(2, min(max_rounds, rounds - rnd - 1))
                        child = child_body(body, task, context, child_rounds, approval_mode)
                        saved_deferred = dict(DIFERIDAS)
                        saved_bucle = control.bucle
                        child_report, child_error, child_tools = '', '', 0
                        try:
                            for child_event in _run_chat_stream(child, control, runtime={
                                    'workspace_chat_id': workspace_chat_id,
                                    'approval_chat_id': approval_chat_id,
                                    'ephemeral': True}):
                                if not isinstance(child_event, dict):
                                    continue
                                kind = child_event.get('type')
                                if kind in ('approval', 'question', 'computer_overlay'):
                                    yield child_event
                                elif kind == 'tool':
                                    child_tools += 1
                                elif kind == 'done':
                                    child_report = str(child_event.get('content') or '')
                                elif kind == 'error':
                                    child_error = str(child_event.get('text') or 'The subagent failed.')
                        finally:
                            DIFERIDAS.clear()
                            DIFERIDAS.update(saved_deferred)
                            if not control.cancelled.is_set():
                                control.bucle = saved_bucle
                        if control.cancelled.is_set():
                            return
                        if child_error:
                            raise RuntimeError(child_error)
                        text = result_text(child_report, child_tools)
                        ok = executed = True
                        status = 'completed'
                elif HUB and name in HUB.routes():
                    modern_tool_arguments(name, args)
                    validate_tool_arguments(allowed.get(name) or (DIFERIDAS.get(name) or {}).get('parameters') or {}, args, strict=name.startswith(("pc__","search__","web__","autobrowser__","admin__","computer__")), tool_name=name)
                    check_search_arguments(name, args, set(allowed) | set(DIFERIDAS))
                    if background_jobs_unavailable(name, args, allowed, DIFERIDAS):
                        raise ValueError('background=true is not available here: background jobs need Full-PC access with the background job tool enabled. Run the command in the foreground, or change access/mode to use pc__job.')
                    if persistent_console_unavailable(name, args, allowed, DIFERIDAS):
                        raise ValueError('persistent=true and action=status/stop/clear/input require Full-PC access with the shared visible console enabled.')
                    from output_paths import prepare_output_paths
                    call_args = prepare_output_paths(name,args,workspace,ACCESS.snapshot()['mode']=='full_pc')
                    if name == "computer__screen_capture" and ticket is not None:
                        # Same conversation id as the sandbox folder, so captures are grouped per chat.
                        call_args['pc_workspace'] = ticket['id']
                    if name.startswith(('pc__','web__')) or name == 'autobrowser__fill':
                        full_access = ACCESS.snapshot()['mode'] == 'full_pc'
                        if name.startswith('pc__'):workspace.check_tool(name.split('__', 1)[1], call_args, full_access)
                        web = name.startswith(('web__','autobrowser__'))
                        if ticket is not None:
                            call_args['pc_workspace' if web else '_pc_workspace'] = ticket
                        if full_access:
                            call_args['pc_access_key' if web else '_pc_access_key'] = PC_ACCESS_KEY
                    yield {"type": "tool_state", "id": trace_id, "name": name, "status": "running"}
                    if control.cancelled.is_set():
                        return
                    from tool_approvals import APPROVALS,needs_approval,live_mode
                    mode=live_mode(approval_chat_id,body.get('permission_mode','ask'))
                    if mode not in ('ask','auto','run','full'):mode='ask'
                    full_pc = ACCESS.snapshot()['mode'] == 'full_pc'
                    # The light profile insists on a prompt per command, so it never keeps grants.
                    remember_in = approval_chat_id if agent_profile != "light" else None
                    if needs_approval(mode,name,args,agent_profile,full_pc) and not APPROVALS.granted(remember_in,name):
                        _hide_computer_overlay()
                        approval=APPROVALS.create(name,args,remember_in)
                        yield approval
                        if not APPROVALS.wait(approval['id'],control.cancelled):
                            if not control.cancelled.is_set():denegada = name
                            raise AccessDenied('User denied or cancelled this tool call. Do not retry it without new authorization.')
                    executed = True
                    if name.startswith("computer__") and control.computer_cancelled.is_set():
                        text = COMPUTER_CANCELLED_TEXT
                        ok = True
                        status = "completed"
                        executed = False
                    else:
                        if name.startswith("computer__"):
                            round_used_computer = True
                            _show_computer_overlay()
                            _show_computer_cursor(name, call_args)
                        capture_hidden = False
                        try:
                            if name == "computer__screen_capture":
                                capture_hidden = _hide_computer_overlay_for_capture()
                            if i in parallel_futures:
                                res = parallel_futures.pop(i).result()
                            else:
                                res = HUB.call(name, call_args, cancel=control.cancel_signal(name.startswith("computer__")))
                        finally:
                            if capture_hidden and not control.cancelled.is_set() and not control.computer_cancelled.is_set():
                                _show_computer_overlay()
                        if isinstance(res, dict):
                            text = str(res.get("text") or "")
                            ok = res.get("ok") is not False
                            source_truncated = bool(res.get("truncated"))
                            source_chars = res.get("chars")
                        else:
                            text, ok = str(res), True
                        if name.startswith("computer__") and control.computer_cancelled.is_set() and ok and not control.cancelled.is_set():
                            text = COMPUTER_CANCELLED_TEXT
                            source_truncated = False
                            source_chars = None
                            ok = True
                            status = "completed"
                            executed = False
                        else:
                            if name == "search__web_search" and not ok:
                                blocked_search_tools.add(name)
                            if (name in ("pc__terminal", "pc__shell_run") and not ok and not full_access
                                    and not control.cancelled.is_set() and not denegada):
                                import shell_hygiene
                                if shell_hygiene.needs_sandbox_escalation(text):
                                    _hide_computer_overlay()
                                    esc_args = {**args, 'escalation': 'Run this ONE command outside Sandbox (Full-PC access)'}
                                    esc_approval = APPROVALS.create(name, esc_args, None)
                                    yield esc_approval
                                    if APPROVALS.wait(esc_approval['id'], control.cancelled):
                                        try:
                                            esc_call_args = dict(call_args)
                                            esc_call_args['_pc_access_key'] = PC_ACCESS_KEY
                                            workspace.check_tool(name.split('__', 1)[1], esc_call_args, True)
                                            esc_res = HUB.call(name, esc_call_args, cancel=control.cancel_signal(False))
                                            if isinstance(esc_res, dict):
                                                text = str(esc_res.get("text") or "")
                                                ok = esc_res.get("ok") is not False
                                                source_truncated = bool(esc_res.get("truncated"))
                                                source_chars = esc_res.get("chars")
                                            else:
                                                text, ok = str(esc_res), True
                                            text += "\n[note] Executed once outside Sandbox with user permission; chat remains in Sandbox mode."
                                        except Exception as esc_error:
                                            text, ok = f"error: {esc_error}", False
                                    elif not control.cancelled.is_set():
                                        text += "\n[note] User denied running this command outside Sandbox; chat remains in Sandbox mode."
                            text = _filter_server_gate_result(name, text, set(allowed) | set(DIFERIDAS), blocked_search_tools)
                            if (name in ('pc__terminal', 'pc__shell_run') and not ok
                                    and 'pc__job' not in allowed and 'pc__job' not in DIFERIDAS
                                    and 'pc__job_wait' not in allowed and 'pc__job_wait' not in DIFERIDAS
                                    and ('background=true' in text or 'job_wait' in text or 'pc__job' in text)):
                                text = re.sub(
                                    r'For servers,\s*watchers and long builds,\s*(?:run it|use pc__(?:terminal|shell_run)) with background=true[^;\n]*;\s*otherwise raise ',
                                    'Raise ', text, flags=re.I,
                                )
                                text = re.sub(
                                    r'Run the same command with background=true.*$',
                                    'Background jobs are not available in this mode; run the command without the trailing "&" or nohup (or switch to Standard/Complete mode to manage background jobs).',
                                    text, flags=re.I,
                                )
                            if not ok and not text.lower().startswith("error:"):
                                text = "error: " + (text or "Tool returned an error.")
                            status = "completed" if ok else "error"
                else:
                    text = unknown_tool_text(name, set(allowed) | set(DIFERIDAS))
            except Exception as error:
                if control.cancelled.is_set():
                    text, status = "error: " + str(error), "interrupted"
                elif isinstance(error, McpCancelled) and control.computer_cancelled.is_set():
                    text = COMPUTER_CANCELLED_TEXT
                    ok = True
                    status = "completed"
                    executed = False
                elif isinstance(error, AccessDenied):
                    # Visto el 2026-11-03: bloqueado el fs_write de una ruta absoluta y el
                    # modelo escribio despues "escrito: ... (21.723 caracteres)" como si
                    # hubiera funcionado. El mensaje no dejaba claro que no paso nada.
                    text = "error: NOT EXECUTED: " + str(error) + " Respect the denied operation; do not retry it without new authorization."
                    status = "blocked"
                else:
                    text, status = "error: " + str(error), "error"
            limite = min(presupuesto_resultado(),PROFILES[agent_profile]['result_chars'])
            try:
                from mcp_options import options as _mcp_opts
            except ImportError:
                _mcp_opts = None
            if name in ("pc__fs_read", "pc__doc_read") and ok:
                # Files the model asked to read are never cut by the per-profile command-output cap:
                # fs_read returns whole/line-range text and doc_read enforces its own max_chars budget.
                limite = len(text) + 100000   # room for any note added below
            elif name == "search__web_visit" and ok:
                # web_visit already budgets by visit_tokens and search.max_result_chars (0 = full page).
                limite = len(text) + 100000
            elif (name == "pc__browser" or name.startswith("autobrowser__")) and ok:
                # Antigravity-style generous direct read (~46 KB, scaled down only for small context windows);
                # anything larger is auto-saved intact to outputs/ via volcar_salida() below so nothing is lost.
                _bctx = ventana_contexto() or _entero(body.get("context_limit"))
                limite = min(46000, max(12000, int(_bctx * 0.35 * 4.1))) if 0 < _bctx < 32768 else 46000
            elif name in ("pc__code_check", "pc__web_render", "pc__fs_write", "pc__fs_edit",
                          "pc__fs_copy", "pc__draft_resume", "pc__file_history"):
                # Keep verification, scene diagnostics, diff receipts and line-fix hints intact.
                limite = max(limite, 16000)
            elif name == "search__web_search" and _mcp_opts:
                s_cap = int(_mcp_opts("search").get("max_result_chars") or 0)
                limite = s_cap if s_cap > 0 else len(text) + 100000
            elif name.startswith("pc__") and _mcp_opts:
                pc_cap = int(_mcp_opts("pc").get("max_result_chars") or 0)
                if pc_cap > 0:
                    limite = pc_cap
            limit_note = nota_presupuesto(rnd, rounds) if i == len(ordered) - 1 else ""
            if len(text) > limite - len(limit_note):
                if "pc__fs_read" in allowed or "pc__fs_read" in DIFERIDAS:
                    # Como hace Goose (`large_response_handler`): la salida larga no se tira, se vuelca
                    # a un fichero de la carpeta de trabajo y se le dice la ruta. El modelo puede leerla
                    # por partes con fs_read en vez de quedarse con la cabecera truncada.
                    destino = volcar_salida(trace_id, text, workspace)
                    if destino:
                        limit_note += ("\n[Full output saved at %s: read it with fs_read "
                                       "(whole, or line/end_line) instead of calling the tool again.]" % destino)
                else:
                    limit_note += ("\n[Output truncated (%d total characters); only this prefix reached you, "
                                   "the rest was not saved. Ask for a narrower range or use the tool's own "
                                   "offset/limit parameters.]" % len(text))
            result_limit = max(0, limite - len(limit_note))
            if source_truncated and "outputs/" not in limit_note and name not in ("pc__fs_read", "pc__doc_read"):
                # El propio servidor MCP recorto la salida (por ejemplo web_visit por paginas): lo que
                # falta no esta en ningun lado, asi que se le dice como se continua en vez de dejarle
                # releer el mismo trozo.
                if name == "search__web_visit":
                    limit_note += ("\n[Output truncated by the tool server: continue from the cutoff "
                                   "(web_visit with the same page_id and offset=next_offset) instead of "
                                   "repeating the same call.]")
                else:
                    limit_note += "\n[Output truncated by the tool server.]"
            result_limit = max(0, limite - len(limit_note))
            model_text = text[:result_limit] + limit_note
            tool_content = model_text
            # The model decides whether it needs the picture: OCR alone is the default and works for
            # every engine. include_image=true attaches the PNG only when the loaded model has vision.
            if (ok and name in ("computer__screen_capture", "computer__ocr_image")
                    and args.get("include_image") is True):
                if vision_available is None:
                    vision_available = vision_ready()
                if vision_available:
                    attached = screenshot_tool_content(text, model_text)
                    if attached is not None:
                        tool_content = attached
                    else:
                        model_text += "\n[Image not attached: the tool result has no readable image. Use the OCR text.]"
                        tool_content = model_text
                else:
                    model_text += "\n[Image not attached: vision is not enabled for the loaded model. Use the OCR text above.]"
                    tool_content = model_text
            yield {"type": "tool_result", "id": trace_id, "call_id": c.get("id") or "", "name": name,
                   "result": text, "model_result": model_text, "ok": ok,
                   "executed": executed, "status": status, "denied": bool(denegada) and not executed,
                   "elapsed_ms": round((time.monotonic() - started) * 1000),
                   "chars": len(text), "model_chars": len(model_text),
                   "truncated": len(text) > result_limit,
                   "source_truncated": source_truncated, "source_chars": source_chars,
                   **({"notice": aviso} if aviso else {})}
            if ok and status == "completed" and name in ("pc__fs_write", "pc__fs_edit", "pc__fs_copy"):
                wrote_file = True
                escrituras_fallidas = 0
            elif ok and status == "completed" and name == "pc__draft_resume":
                escrituras_fallidas = 0
            if not ok and not denegada and status == "error":
                round_had_failure = True
            file_content = args.get("content")
            if not ok and name == "pc__fs_write" and not denegada and (
                    trace_id in large_write_drafts or isinstance(file_content, str) and len(file_content) >= 512):
                # One correction attempt before giving up: ending at the first failure left fixable
                # mistakes (a wrong path) unrecovered. A second failure stops the turn so a long file
                # is not regenerated in a loop.
                escrituras_fallidas += 1
                if escrituras_fallidas >= 2:
                    failed_file = True
                else:
                    model_text += ("\n[Recovery: the file was NOT saved. Fix only the cause above and call "
                                   "fs_write once more with the same content.]")
                    tool_content = model_text
            if ok and name in ("pc__fs_write", "pc__fs_edit", "pc__fs_copy"):
                saved_args = args if isinstance(args, dict) else (c["parsed_args"] or {})
                guardado_en_turno = str(saved_args.get("path") or saved_args.get("destination") or saved_args.get("destino") or name)
            fallos_forma, fallos_contenido, _motivo = cuenta_de_fallos(
                fallos_forma, fallos_contenido, ok, executed, status)
            if control.cancelled.is_set():
                if parallel_pool is not None:
                    parallel_pool.shutdown(wait=False, cancel_futures=True)
                return
            if ok and name in ("pc__terminal", "pc__shell_run") and args.get("background") and approval_chat_id:
                try:
                    _bg_data = json.loads(text)
                    if isinstance(_bg_data, dict) and _bg_data.get("job_id"):
                        track_bg_job(approval_chat_id, _bg_data["job_id"])
                except (ValueError, TypeError):
                    pass
            elif ok and name in ("pc__job", "pc__job_wait", "pc__job_status", "pc__job_stop") and approval_chat_id:
                try:
                    _jd = json.loads(text)
                    if isinstance(_jd, dict) and _jd.get("job_id") and _jd.get("status") in ("completed", "stopped"):
                        untrack_bg_job(approval_chat_id, _jd["job_id"])
                except (ValueError, TypeError):
                    pass
            add({"role": "tool", "tool_call_id": c["id"] or f"call_{i}", "content": tool_content})
        if parallel_pool is not None:
            parallel_pool.shutdown(wait=False)
        if (not round_plan_updated and chat_id and messages and messages[-1].get("role") == "tool"
                and isinstance(messages[-1].get("content"), str)
                and ("agent__plan" in allowed or "agent__plan" in DIFERIDAS)):
            try:
                from planning_tools import plan_reminder
                _plan_note = plan_reminder(chat_id)
            except Exception:
                _plan_note = ''
            if _plan_note:
                # Transient per-round nudge attached only to the next outgoing request's tail (never
                # mutates persisted messages or turn_log, preserving >98% prompt cache hit rate).
                pending_plan_note = _plan_note
        if approval_chat_id and not control.cancelled.is_set():
            _bg_notice = poll_finished_bg_jobs(
                approval_chat_id, HUB, ticket=ticket,
                full_access=(ACCESS.snapshot()['mode'] == 'full_pc'), access_key=PC_ACCESS_KEY,
            )
            if _bg_notice and messages and messages[-1].get('role') == 'tool' and isinstance(messages[-1].get('content'), str):
                messages[-1]['content'] = messages[-1]['content'] + '\n' + _bg_notice
        last_round_failed = round_had_failure
        if not round_used_computer and _computer_overlay_visible():
            _hide_computer_overlay()
        if denegada:
            final = "".join(full).rstrip()
            final += ("\n\n" if final else "") + ("No he ejecutado `%s` porque denegaste el permiso. "
                                                  "Dime cómo quieres continuar." % denegada.split("__")[-1])
            yield {"type": "content_fixed", "text": final}
            yield {"type": "done", "turn": turn_log, "finish_reason": finish_reason or "", "content": final, "reasoning_content": reasoning}
            return
        if failed_file:
            final = "".join(full).rstrip()
            final += ("\n\n" if final else "") + "No se pudo guardar el archivo. Puedes copiarlo o descargarlo desde la llamada Guardar archivo."
            yield {"type": "content_fixed", "text": final}
            yield {"type": "done", "turn": turn_log, "finish_reason": finish_reason or "", "content": final, "reasoning_content": reasoning}
            return
        if control.bucle:
            # La vuelta se para con el aviso, no con otra ronda de prefill sobre lo mismo.
            limpio_final, _ = final_tool_text("".join(full))
            final = limpio_final + _cierre_bucle(control, "", guardado_en_turno)
            yield {"type": "content_fixed", "text": final}
            yield {"type": "done", "turn": turn_log, "finish_reason": finish_reason or "", "content": final, "reasoning_content": ""}
            return
        if content.strip():
            full.append("\n\n")
            yield {"type": "content", "text": "\n\n"}

    yield {"type": "done", "turn": turn_log, "finish_reason": finish_reason or "", "content": "".join(full), "reasoning_content": reasoning}


def con_ejecucion(veredicto, ruta, full_access=False, root=None):
    """Meter la pagina en el navegador sin cabeza y mezclar eso con lo que dijo el estatico.

    El analizador estatico atrapa API mal escritas; esto atrapa lo que solo se ve al ejecutar
    (ReferenceError, import que falla, escena que no llega a montar). La evidencia son los errores
    de consola reales, con fichero y linea, para poder editar solo ese punto con fs_edit.
    """
    if not full_access and not root:
        # No Sandbox workspace was supplied: do not run a real page outside the isolated renderer.
        veredicto["ejecucion"] = {"ok": None}
        return veredicto
    try:
        import render_check
    except ImportError as error:
        veredicto["ejecucion"] = {"ok": None, "aviso": "sin comprobacion en navegador: %s" % str(error)[:110]}
        return veredicto
    try:
        info = render_check.resumen(ruta) if full_access else render_check.resumen_sandbox(ruta, root)
    except Exception as error:
        veredicto["ejecucion"] = {"ok": None, "aviso": "el navegador fallo: %s" % str(error)[:110]}
        return veredicto
    if info.get("error"):
        veredicto["ejecucion"] = {"ok": None, "aviso": "no se pudo abrir la pagina: %s" % info["error"]}
        return veredicto
    errores = info.get("errores") or []
    veredicto["ejecucion"] = {"ok": bool(info.get("ok")), "navegador": info.get("navegador"),
                              "nodos": info.get("nodos"), "canvas": info.get("canvas"),
                              "webgl": bool(info.get("webgl")), "errores": errores,
                              "resumen": info.get("resumen")}
    if errores:
        veredicto["ok"] = False
        veredicto["errores"] = list(veredicto.get("errores") or []) + [
            "ejecutado en %s: %s" % (info.get("navegador"), e.replace("\n", " ")[:220]) for e in errores[:4]]
    elif not info.get("canvas") and str(ruta).lower().endswith((".html", ".htm")):
        veredicto.setdefault("avisos", []).append(
            "ejecutado en %s: la pagina no crea ningun canvas" % info.get("navegador"))
    return veredicto


def write_workspace_text(destination, content, *, create_only=False):
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=destination.parent,
                                         prefix=".strata-write-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        if create_only:
            os.link(temporary, destination)
        else:
            temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def guardar_y_verificar(path, content, workspace, *, create_only=False):
    """El harness escribe el fichero y lo verifica, sin depender de que el modelo acierte.

    La ruta pasa por la misma politica de acceso que las herramientas del PC: relativa
    dentro de la carpeta de trabajo, absoluta solo con 'Toda la PC' activado. Despues de
    escribir se comprueba de verdad (sintaxis con node + reglas estaticas) y se devuelve el
    veredicto, para que la interfaz lo pueda mostrar y, si falla, reenviarselo al modelo.
    """
    destino = workspace.path(path, full_access=(ACCESS.mode == "full_pc"))
    if not create_only:
        from file_versions import VERSIONS
        VERSIONS.capture(destino,workspace.root)
    write_workspace_text(destino, content, create_only=create_only)
    if destino.suffix.lower() in (".html", ".htm", ".js", ".mjs", ".cjs", ".py", ".json"):
        veredicto = verify.verificar_archivo(str(destino), full_access=(ACCESS.mode == "full_pc"), root=workspace.root)
        if destino.suffix.lower() in (".html", ".htm"):
            veredicto = con_ejecucion(veredicto, str(destino), ACCESS.mode == "full_pc", workspace.root)   # y ejecutarla de verdad
    else:
        veredicto = {"ok": None, "checked": False, "errores": [], "avisos": ["No checker configured for this extension."], "info": {}}
    return {"status": "saved", "path": str(destino), "bytes": destino.stat().st_size,
            "chars": len(content), "verificacion": veredicto}


class _CountedBody:
    """The request's input stream, counting what a handler read of its body (see Handler.handle_one_request)."""

    def __init__(self, raw):
        self.raw, self.taken = raw, 0

    def read(self, size=-1):
        data = self.raw.read(size)
        self.taken += len(data)
        return data

    def readline(self, *args):
        data = self.raw.readline(*args)
        self.taken += len(data)
        return data

    def __getattr__(self, name):
        return getattr(self.raw, name)


# The most of an unread body discarded to keep the connection; a larger one closes it instead.
_DRAIN_LIMIT = 8 * 2**20


_PREVIEW_LOCK = threading.Lock()
_PREVIEW_CACHE = {}

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def handle_one_request(self):
        """A handler that answers without reading the request body (e.g. POST /api/harness/admin/stop with "{}")
        left those bytes on the kept-alive connection: the next request on it was parsed from them and failed
        with 501 "Unsupported method". Whatever a handler leaves unread is discarded here, for every route."""
        try:
            super().handle_one_request()
        finally:
            counted = self.__dict__.get('rfile')
            if isinstance(counted, _CountedBody):
                self.rfile = counted.raw
                try:
                    left = int((self.headers or {}).get('Content-Length') or 0) - counted.taken
                except (TypeError, ValueError):
                    left, self.close_connection = 0, True
                if left > 0 and not self.close_connection:
                    if left > _DRAIN_LIMIT:
                        self.close_connection = True
                    else:
                        try:
                            while left > 0:
                                chunk = self.rfile.read(min(left, 2**16))
                                if not chunk:
                                    break
                                left -= len(chunk)
                        except OSError:
                            self.close_connection = True

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def log_message(self, *args):
        pass

    def parse_request(self):
        """DNS rebinding protection for every method. A page on any site can make its own domain
        resolve to 127.0.0.1 and then read this server as "same origin" (GET requests carry no
        Origin header), e.g. every saved conversation. Such a request still names that domain in
        Host, so only the loopback names this server really answers to are accepted."""
        if not super().parse_request():
            return False
        if not isinstance(self.rfile, _CountedBody):
            self.rfile = _CountedBody(self.rfile)      # what the handler reads of the body is counted
        if 'V-Agent-AutoBrowser' in (self.headers.get('User-Agent') or ''):
            # The agent's own browser (browser_mcp.AGENT_UA_MARK): a page of this address opened there would
            # have the interface's origin and could change access or settings in the user's place.
            self.close_connection = True
            self._json(403, {'error': "V-Agent's interface is not available to the agent's browser."})
            return False
        host = (self.headers.get('Host') or '').strip().lower()
        name = host.rsplit(':', 1)[0] if host.count(':') == 1 or host.startswith('[') and ']:' in host else host
        if name in ('127.0.0.1', 'localhost', '[::1]'):
            return True
        self.close_connection = True
        self._json(421, {'error': 'Host no permitido (protección contra DNS rebinding).'})
        return False

    def end_headers(self):
        origin = self.headers.get('Origin')
        if ui_origin_allowed(origin):
            self.send_header('Access-Control-Allow-Origin', origin)
            # The desktop window loads the interface from the app (tauri origin), so every request is cross-origin
            # and the browser hides custom response headers unless they are listed: without this the chat never saw
            # its run id, and the live context count matched nothing until the reply ended.
            self.send_header('Access-Control-Expose-Headers', 'X-Strata-Run-Id, X-Strata-Conversation-Id')
            self.send_header('Vary', 'Origin')
        super().end_headers()

    def do_OPTIONS(self):
        origin = self.headers.get('Origin')
        if not ui_origin_allowed(origin):
            self.send_response(403)
            self.end_headers()
            return
        self.send_response(204)
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', self.headers.get('Access-Control-Request-Headers') or 'Content-Type')
        self.send_header('Access-Control-Max-Age', '86400')
        self.end_headers()

    def _json(self, code, data):
        raw = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def proxy_engine(self):
        """Keep the existing OpenAI-compatible API at the same public address as the Agent UI."""
        headers = {key: value for key, value in self.headers.items()
                   if key.lower() not in ("host", "connection", "content-length", "origin", "referer")}
        headers.update(Origin=STRATA, Referer=STRATA + "/")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._json(400, {"error": "Content-Length no válido."})
            return
        if not 0 <= length <= 64 * 1024 * 1024:
            self._json(413, {"error": "Solicitud demasiado grande o inválida."})
            return
        body = self.rfile.read(length) if self.command == "POST" else None
        request = urllib.request.Request(STRATA + self.path, data=body, headers=headers, method=self.command)
        try:
            try:
                response = urllib.request.urlopen(request, timeout=1800)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                self.send_response(response.status)
                for key, value in response.headers.items():
                    if key.lower() not in ("connection", "transfer-encoding", "server", "date"):
                        self.send_header(key, value)
                self.send_header("Connection", "close")
                self.end_headers()
                stream = "text/event-stream" in response.headers.get("Content-Type", "")
                while True:
                    chunk = response.readline() if stream else response.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except urllib.error.URLError:
            self._json(503, {"error": "El motor está apagado o no responde. Enciéndelo desde Ajustes - Modelo."})
        finally:
            self.close_connection = True

    def engine_route(self):
        return self.path.startswith(("/v1/", "/slots")) or self.path in (
            "/health", "/api/health", "/metrics", "/models", "/props", "/mcp", "/api/models/current")

    def do_GET(self):
        if self.path == '/api/v1/sessions':
            SESSIONS.recover_runs()
            prune_missing_workspace_sessions()
            self._json(200, {'version':1,'sessions':SESSIONS.list()})
            return
        if self.path == '/api/v1/sessions/status':
            # Cheap polling target for the interface: removes chats whose sandbox folder is gone
            # and answers only identifiers, never the whole transcript archive.
            try:
                prune_missing_workspace_sessions()
            except (ValueError, OSError):
                pass
            self._json(200, {'version':1,'ids':SESSIONS.ids()})
            return
        if urllib.parse.urlsplit(self.path).path == '/api/v1/sessions/search':
            from session_search import SessionSearch
            query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            try:
                self._json(200,{'results':SessionSearch(SESSIONS).search((query.get('q') or [''])[0],(query.get('limit') or ['8'])[0])})
            except ValueError as error:self._json(400,{'error':str(error)})
            return
        if self.path == '/api/vision/status':
            try:
                status=http_json(STRATA+'/v1/status',timeout=3)
                self._json(200,{'model':status.get('model'),'vision':status.get('vision',{'enabled':False})})
            except (OSError,ValueError):self._json(200,{'model':None,'vision':{'enabled':False}})
            return
        if urllib.parse.urlsplit(self.path).path == '/api/projects':
            try:
                query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                self._json(200,PROJECTS.snapshot(query.get('conversation_id',[None])[0]))
            except (ValueError,OSError) as error:self._json(400,{'error':str(error)})
            return
        if self.path == '/api/v1/capabilities':
            self._json(200, {'version':1,'storage':'local','sessions':True,'run_journal':True,'file_versions':True,
                             'diagnostics':['python','json','javascript','html','toml','xml','yaml','project_checks'],'projects':True,'optional_vision':True,'context_projection':'selective_cpu',
                             'native_turn':True,'browser_required':False})
            return
        if urllib.parse.urlsplit(self.path).path == '/api/v1/files/image':
            try:
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                cid = conversation_id((query.get('conversation_id') or [''])[0])
                wanted = (query.get('path') or [''])[0].strip()
                if not wanted:
                    raise ValueError('Falta la ruta de la imagen.')
                full = ACCESS.snapshot()['mode'] == 'full_pc'
                candidates = []
                try:
                    candidates.append(PROJECTS.workspace(ACCESS, cid).path(wanted, full))
                except (ValueError, OSError, AccessDenied):
                    pass
                try:
                    candidates.append(ACCESS.for_conversation(cid).path(wanted, full))
                except (ValueError, OSError, AccessDenied):
                    pass
                # Computer Use captures live outside the sandbox, in screenshots/<conversation-id>.
                try:
                    shot_root = (DATA_ROOT / 'screenshots' / cid).resolve()
                    candidate = Path(wanted)
                    if not candidate.is_absolute():
                        candidate = shot_root / candidate
                    candidate = candidate.resolve()
                    if candidate.is_relative_to(shot_root):
                        candidates.append(candidate)
                except (ValueError, OSError):
                    pass
                path = next((item for item in candidates if item.is_file()), None)
                if path is None:
                    raise FileNotFoundError('La imagen ya no existe.')
                kinds = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
                         '.webp': 'image/webp', '.gif': 'image/gif', '.bmp': 'image/bmp'}
                kind = kinds.get(path.suffix.lower())
                if not kind:
                    raise ValueError('Ese archivo no es una imagen compatible.')
                if path.stat().st_size > 24 * 1024 * 1024:
                    raise ValueError('La imagen supera 24 MB.')
                raw = path.read_bytes()
                self.send_response(200)
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(raw)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.end_headers()
                self.wfile.write(raw)
            except (ValueError, OSError, AccessDenied) as error:
                self._json(400, {'error': str(error)})
            return
        if self.engine_route():
            self.proxy_engine()
            return
        if self.path.startswith("/api/preview/"):
            token = self.path.split("/api/preview/", 1)[1].split("?", 1)[0]
            with _PREVIEW_LOCK:
                raw = _PREVIEW_CACHE.get(token)
            if raw is None:
                self._json(404, {"error": "Vista previa no encontrada."})
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            # Fresh preview CSP without parent nonces so inline <style>/<script> render inside the sandboxed iframe.
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self' data: blob: http: https:; script-src 'unsafe-inline' 'unsafe-eval' data: blob: http: https:; "
                "style-src 'unsafe-inline' data: blob: http: https:; img-src * data: blob:; font-src * data: blob:; "
                "frame-ancestors 'self' http://127.0.0.1:* http://localhost:* http://tauri.localhost https://tauri.localhost tauri://localhost"
            )
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if self.path in ("/guide.html", "/guide"):
            guide = UI_DIST / "guide.html"
            if not guide.is_file():
                self._json(404, {"error": "La guía no está disponible."})
                return
            raw = guide.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if self.path in ("/", "/index.html", "/v-agent.html"):
            page = UI_DIST / "v-agent.html"
            if not page.is_file():
                self._json(503, {"error": "The interface is not built yet. Run: python scripts/build-ui.py"})
                return
            raw = page.read_bytes()
            appearance = json.dumps(APPEARANCE.get(), ensure_ascii=False).replace("<", chr(92) + "u003c").encode("utf-8")
            raw = raw.replace(b'<script id="savedAppearance" type="application/json">null</script>',
                              b'<script id="savedAppearance" type="application/json">' + appearance + b'</script>', 1)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        elif urllib.parse.urlsplit(self.path).path == "/api/ui/theme":
            client_id = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("client_id", [None])[0]
            self._json(200, APPEARANCE.get(client_id))
        elif urllib.parse.urlsplit(self.path).path == "/api/mcp":
            from sandbox_exec import status as isolation_status
            access = ACCESS.snapshot();isolation=isolation_status()
            if HUB:HUB.wait(None)  # servers start in the background at launch: report them once settled
            info = {**(HUB.status() if HUB else {"servers": [], "tools": 0}), 'access': {**access,'isolation':isolation,'shell_available':access['mode']=='full_pc' or isolation['available']}}
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query, keep_blank_values=True)
            activas = (q.get("on", [None])[0])
            funciones = {"search": True, "visit": True, "files": True, "shell": True, "web":True, "browser":True, "console":True, "computer":False, "admin":False, "memory":False, "skills":False, "history":False, "ask_user":True, "plan":True, "subagent":False, "goal":False, "schedule":False}
            if activas is not None:
                elegidas = {x.strip() for x in activas.split(",") if x.strip()}
                funciones = {k: (k in elegidas) for k in funciones}
            try:
                # Cuanto cuesta el bloque de tools con lo que hay activado ahora mismo.
                herramientas = tools_for(funciones, q.get("agent_profile", ["balanced"])[0], probe=True)
                info["active_tools"] = len(herramientas)
                tpath = tokenizer_del_modelo((engine_health() or {}).get("model"))
                exact = exact_tool_tokens(herramientas, tpath)
                info["tool_tokens"] = exact if exact is not None else tool_cost.estimacion(herramientas)
                info["tool_tokens_approximate"] = exact is None
                try:
                    from mcp_options import OPTIONS as _MCP_OPTIONS
                    info["tool_defer"] = bool((_MCP_OPTIONS.get().get("tools") or {}).get("defer"))
                except Exception:
                    info["tool_defer"] = False
            except Exception as error:
                info["tool_tokens_error"] = str(error)[:160]
            self._json(200, info)
        elif self.path == "/api/access":
            from sandbox_exec import status as isolation_status
            access=ACCESS.snapshot();isolation=isolation_status()
            self._json(200, {**access,'isolation':isolation,'shell_available':access['mode']=='full_pc' or isolation['available']})
        elif self.path == "/api/models":
            try:
                self._json(200, installed_models())
            except Exception as e:
                self._json(500, {"error": str(e)})
        elif self.path == "/api/chat/status":
            self._json(200, {"busy": ENGINE_LOCK.locked()})
        elif self.path == '/api/context/usage':
            with ACTIVE_CONTEXT_LOCK:
                run = dict(ACTIVE_CONTEXT_RUN)
            if not run:
                self._json(200, {'run_id':None,'usage':None})
                return
            try:
                metrics=http_json(STRATA+'/metrics',timeout=2)
                usage=context_usage(metrics,True)
                with ACTIVE_CONTEXT_LOCK:
                    same = (run == ACTIVE_CONTEXT_RUN)
                self._json(200,{**run,'usage':usage} if same else {'run_id':None,'usage':None})
            except (OSError,ValueError):
                self._json(200,{**run,'usage':None})
        elif self.path == "/api/load/status":
            self._json(200, PREPARATION.snapshot())
        elif self.path == "/api/stats":
            self._json(200, stats())
        elif self.path == "/api/stats/stream":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            last_sent = None
            last_key = None
            last_write_at = 0.0
            last_ping_at = time.monotonic()
            with STATS_COND:
                seen = STATS_SEQ
            try:
                while not getattr(self.server, "_BaseServer__shutdown_request", False):
                    snap = stats()
                    live = snap.get("live") or {}
                    state = live.get("state") or ""
                    prep = snap.get("preparation") or {}
                    active = (bool(snap.get("loaded")) and (state in ("reading", "generating", "decoding") or ENGINE_LOCK.locked())) or bool(prep.get("active"))
                    key = (snap.get("engine_online"), snap.get("loaded"), snap.get("model"), state, snap.get("last"), prep.get("stage"))
                    now = time.monotonic()
                    transition = key != last_key
                    if last_sent is None or transition or (snap != last_sent and now - last_write_at >= 0.25):
                        self.wfile.write(("data: " + json.dumps(snap, ensure_ascii=False) + "\n\n").encode("utf-8"))
                        self.wfile.flush()
                        last_sent = snap
                        last_key = key
                        last_write_at = now
                        last_ping_at = now
                    elif now - last_ping_at >= 5.0:
                        self.wfile.write(b": \n\n")
                        self.wfile.flush()
                        last_ping_at = now
                    wait_s = 0.08 if active else 0.05
                    with STATS_COND:
                        if STATS_SEQ == seen and not getattr(self.server, "_BaseServer__shutdown_request", False):
                            STATS_COND.wait(timeout=wait_s)
                        seen = STATS_SEQ
            except (OSError, ValueError, BrokenPipeError):
                pass
            self.close_connection = True
        elif urllib.parse.urlsplit(self.path).path == "/api/template":
            # Que plantilla jinja tiene cada modelo, y si es la correccion de su repo.
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            if q.get('aplicar', ['0'])[0] == '1':
                self._json(405, {'error':'Use POST /api/template to apply a template.'})
                return
            try:
                if q.get("todas", ["0"])[0] == "1":
                    self._json(200, {"modelos": templates.comprobar_todo()})
                else:
                    nombre = (q.get("model", [None])[0]) or (engine_health() or {}).get("model")
                    if not nombre:
                        self._json(400, {"error": "no hay modelo cargado y no se indicó model="})
                        return
                    target = selected_model(nombre)
                    config = target.get("config") or ""
                    try:
                        mod = json.loads(Path(config).read_text(encoding="utf-8-sig")).get("model_name") or target["id"]
                    except (OSError, ValueError):
                        mod = target["id"]
                    result = templates.resumen_para_carga(mod, config)
                    try:
                        template_path, _, _ = templates.config_plantilla(config)
                        result["tools"] = tool_contract.check_template(template_path)
                    except Exception as error:
                        result["tools"] = {"ok": False, "error": str(error)[:200], "kind": "protocol_only"}
                    self._json(200, result)
            except Exception as e:
                self._json(500, {"error": str(e)[:300]})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        global HUB
        if self.path.startswith('/api/'):
            origin = self.headers.get('Origin')
            if origin is not None and not ui_origin_allowed(origin):
                self._json(403, {'error': 'Origen no autorizado.'})
                return
            if self.headers.get_content_type() != 'application/json':
                self._json(415, {'error': 'Se requiere JSON.'})
                return
        if self.path == '/api/attachments/extract':
            if not ui_origin_allowed(self.headers.get('Origin')):
                self._json(403, {'error': 'Usa los controles de la interfaz para adjuntar archivos.'})
                return
            try:
                size = int(self.headers.get('Content-Length') or 0)
                if size <= 0:
                    raise ValueError('Solicitud no válida.')
                body = json.loads(self.rfile.read(size))
                name = _safe_attachment_name(body.get('name'))
                import base64
                raw = base64.b64decode(str(body.get('data') or ''), validate=False)
                text, fmt, truncated = extract_attachment_bytes(name, str(body.get('type') or ''), raw)
                self._json(200, {'name': name, 'text': text, 'format': fmt, 'truncated': truncated})
            except Exception as error:
                self._json(400, {'error': str(error)})
            return
        if self.path in ('/api/projects/select','/api/projects/add','/api/projects/remove','/api/models/vision'):
            if not ui_origin_allowed(self.headers.get('Origin')):
                self._json(403,{'error':'Usa los controles de la interfaz para cambiar el proyecto o visión.'});return
            if not ENGINE_LOCK.acquire(blocking=False):
                self._json(409,{'error':'Detén la generación antes de cambiar esta configuración.'});return
            try:
                size=int(self.headers.get('Content-Length') or 0)
                if not 0<size<=16384:raise ValueError('Solicitud no válida.')
                body=json.loads(self.rfile.read(size))
                if self.path=='/api/projects/select':
                    self._json(200,PROJECTS.select(body['conversation_id'],body.get('project_id'),body.get('path')))
                elif self.path=='/api/projects/add':
                    self._json(200,PROJECTS.add(body.get('path')))
                elif self.path=='/api/projects/remove':
                    self._json(200,PROJECTS.remove(body['project_id']))
                else:
                    target=selected_model(body.get('model'))
                    self._json(200,{'vision':vision_settings.configure(target['config'],body),'pending':bool(engine_health())})
            except (ValueError,OSError,KeyError,TypeError) as error:self._json(400,{'error':str(error)})
            finally:ENGINE_LOCK.release()
            return
        if self.path == '/api/models/preferences':
            try:
                size = int(self.headers.get('Content-Length') or 0)
                if not 0 < size <= 16384:raise ValueError('Solicitud no válida.')
                body = json.loads(self.rfile.read(size))
                target = selected_model(body.get('model'))
                settings = body.get('settings')
                if isinstance(settings,dict) and (REMOTE_ENGINE() or target.get('remote')):
                    # A provider model has no local cache, load options, draft model or engine flags: settings
                    # left from a local engine are ignored, not a reason to refuse the whole save (that refusal
                    # made "Use model" do nothing, seen 2026-11-19).
                    settings = {k: v for k, v in settings.items() if k not in ('kv', 'load', 'draft', 'engine')}
                if isinstance(settings,dict) and 'kv' in settings:kv_settings.validate(target['config'],settings['kv'])
                saved = MODEL_PREFERENCES.save(target['id'],settings)
                self._json(200, {'model':target['id'],'settings':saved})
            except (ValueError, TypeError, KeyError) as error:
                self._json(400, {'error':str(error)})
            except OSError as error:
                self._json(500, {'error':'No se pudieron guardar los ajustes: '+str(error)})
            return
        if self.path == '/api/workspace/open':
            if not ui_origin_allowed(self.headers.get('Origin')):
                self._json(403, {'error':'Usa los controles de V-Agent para abrir la carpeta.'});return
            try:
                size=int(self.headers.get('Content-Length') or 0)
                if not 0<size<=1024:raise ValueError('Solicitud no válida.')
                body=json.loads(self.rfile.read(size));ident=conversation_id(body.get('conversation_id'))
                if not SESSIONS.get(ident):raise ValueError('Primero abre o guarda una conversación.')
                workspace=ACCESS.for_conversation(ident)
                if body.get('prepare_only') is not True:os.startfile(str(workspace.root))
                self._json(200,{'path':str(workspace.root)})
            except (ValueError, OSError, KeyError, TypeError, AccessDenied) as error:self._json(400,{'error':str(error)})
            return
        if self.path == '/api/v1/temporary/discard':
            # Leaving a temporary chat: its working folder goes with it (it was never in the history).
            if not ui_origin_allowed(self.headers.get('Origin')):
                self._json(403, {'error': 'Usa los controles de V-Agent.'});return
            try:
                size=int(self.headers.get('Content-Length') or 0)
                if not 0<size<=1024:raise ValueError('Solicitud no válida.')
                body=json.loads(self.rfile.read(size));ident=conversation_id(body.get('id'))
                if not ident.startswith('tmp-') or SESSIONS.get(ident):raise ValueError('No es un chat temporal.')
                planning_tools.remove_conversation(ident)
                _run_conversation_removal_hooks(ident, ACCESS.conversation_workspace_path(ident))
                self._json(200,{'removed':ACCESS.remove_conversation(ident)})
            except (ValueError, OSError, TypeError, AttributeError) as error:self._json(400,{'error':str(error)})
            return
        if self.path == '/api/v1/files/read':
            try:
                size=int(self.headers.get('Content-Length') or 0)
                if not 0<size<=16384:raise ValueError('Solicitud no válida.')
                body=json.loads(self.rfile.read(size));workspace=PROJECTS.workspace(ACCESS,body['conversation_id'])
                path=workspace.path(body['path'],ACCESS.mode=='full_pc')
                if not path.is_file():
                    # Old files may live in the conversation sandbox after a project was assigned.
                    path=ACCESS.for_conversation(body['conversation_id']).path(body['path'],ACCESS.mode=='full_pc')
                if not path.is_file():raise ValueError('El archivo ya no existe o no es un archivo de texto.')
                if path.stat().st_size>4*1024*1024:raise ValueError('El archivo supera 4 MB; ábrelo con la herramienta de archivos.')
                text=path.read_text(encoding='utf-8-sig',errors='replace')
                self._json(200,{'path':str(path),'text':text,'bytes':path.stat().st_size})
            except (ValueError,OSError,KeyError,TypeError) as error:self._json(400,{'error':str(error)})
            return
        if self.path == '/api/v1/files/history':
            try:
                size=int(self.headers.get('Content-Length') or 0)
                if not 0<size<=16384:raise ValueError('Solicitud no válida.')
                body=json.loads(self.rfile.read(size));workspace=PROJECTS.workspace(ACCESS,body['conversation_id'])
                path=workspace.path(body['path'],ACCESS.mode=='full_pc')
                from file_versions import VERSIONS
                result=VERSIONS.restore(path,workspace.root,body['revision']) if body.get('revision') else VERSIONS.history(path,workspace.root)
                self._json(200,{'result':result})
            except (ValueError,OSError,KeyError,TypeError) as error:self._json(400,{'error':str(error)})
            return
        if self.path in ('/api/v1/sessions/save','/api/v1/sessions/import','/api/v1/sessions/delete'):
            try:
                size=int(self.headers.get('Content-Length') or 0)
                if not 0<size<=64*1024*1024:raise ValueError('Sesión demasiado grande o vacía.')
                body=json.loads(self.rfile.read(size))
                if self.path.endswith('/save'):
                    self._json(200, {'session':SESSIONS.save(body['session'],body.get('revision'))})
                elif self.path.endswith('/delete'):
                    chat_id = body['id']
                    SESSIONS.delete(chat_id, body['revision'])
                    _run_conversation_removal_hooks(chat_id, ACCESS.conversation_workspace_path(chat_id))
                    workspace_removed = False
                    try:
                        workspace_removed = ACCESS.remove_conversation(chat_id)
                    except (ValueError, OSError):
                        pass
                    try:
                        ACCESS.forget_conversation(chat_id)
                        workspace_pending = ACCESS.conversation_workspace_exists(chat_id)
                        if workspace_pending:
                            ACCESS.mark_pending_removal(chat_id)
                        else:
                            ACCESS.clear_pending_removal(chat_id)
                    except (ValueError, OSError):
                        workspace_pending = False
                    try:
                        PROJECTS.unassign(chat_id)
                    except (ValueError, OSError):
                        pass
                    try:
                        planning_tools.remove_conversation(chat_id)
                    except (ValueError, OSError):
                        pass
                    self._json(200, {'deleted': True, 'workspace_removed': workspace_removed,
                                     'workspace_pending': workspace_pending})
                else:
                    errors=[]
                    from ui_preferences import atomic_json
                    atomic_json(SESSIONS.root/'imports'/(secrets.token_hex(16)+'.json'),body.get('sessions',[]))
                    for chat in body.get('sessions',[]):
                        try:SESSIONS.save(chat,importing=True)
                        except (ValueError,TypeError,KeyError) as error:errors.append(str(error))
                    self._json(200,{'sessions':SESSIONS.list(),'errors':errors})
            except Conflict as error:
                from ui_preferences import atomic_json
                atomic_json(SESSIONS.root/'conflicts'/(secrets.token_hex(16)+'.json'),body.get('session',body))
                self._json(409,{'error':str(error)+' La copia en conflicto quedó guardada en el disco local.'})
            except (ValueError,TypeError,KeyError,AttributeError) as error:self._json(400,{'error':str(error)})
            except OSError as error:self._json(500,{'error':str(error)})
            return
        if self.path in ('/api/draft', '/api/draft/resume'):
            try:
                size = int(self.headers.get("Content-Length") or 0)
                if not 0 < size <= 65536:
                    raise ValueError("Solicitud no válida.")
                body = json.loads(self.rfile.read(size) or b"{}")
                if not isinstance(body, dict) or not body.get("conversation_id"):
                    raise ValueError("Abre la conversación del borrador.")
                workspace = PROJECTS.workspace(ACCESS,body["conversation_id"])
                if self.path.endswith('/resume'):
                    from draft_recovery import resume_draft
                    self._json(200, resume_draft(workspace, body.get('draft_id')))
                else:
                    self._json(200, read_draft(workspace, body.get("draft_id")))
            except (AccessDenied, ValueError) as error:
                self._json(400, {"error": str(error)})
            except FileNotFoundError:
                self._json(404, {"error": "Este borrador no tiene copia en disco. Usa el texto conservado en la tarjeta."})
            except (OSError, TypeError) as error:
                self._json(500, {"error": str(error)})
            return
        if self.path in ('/api/save', '/api/verify'):
            # Guardar y verificar los las hace el harness: el modelo escribe codigo, pero la
            # comprobacion de que arranca no puede depender de que el modelo acierte.
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if not 0 < n <= 32 * 1024 * 1024:
                    raise ValueError('Solicitud vacía o demasiado grande.')
                body = json.loads(self.rfile.read(n) or b"{}")
            except Exception:
                self._json(400, {'error': 'JSON no valido'})
                return
            if not isinstance(body, dict):
                self._json(400, {"error": "Solicitud no válida."})
                return
            ruta = str(body.get("path") or "").strip()
            if not ruta:
                self._json(400, {'error': 'falta path'})
                return
            try:
                workspace = PROJECTS.workspace(ACCESS,body.get('conversation_id'))
                if self.path == '/api/save':
                    contenido = str(body.get("content") or "")
                    if not contenido.strip():
                        self._json(400, {'error': 'falta content'})
                        return
                    self._json(200, guardar_y_verificar(ruta, contenido, workspace, create_only=body.get("create_only") is True))
                else:
                    destino = workspace.path(ruta, full_access=(ACCESS.mode == "full_pc"))
                    if not destino.is_file():
                        raise FileNotFoundError(destino)
                    veredicto = verify.verificar_archivo(str(destino), full_access=(ACCESS.mode == "full_pc"), root=workspace.root)
                    if destino.suffix.lower() in (".html", ".htm"):
                        veredicto = con_ejecucion(veredicto, str(destino), ACCESS.mode == "full_pc", workspace.root)
                    self._json(200, {"status": "verified", "path": str(destino),
                                     "verificacion": veredicto})
            except AccessDenied as error:
                self._json(403, {'error': str(error)})
            except ValueError as error:
                self._json(400, {"error": str(error)})
            except FileExistsError:
                self._json(409, {'error': 'Ya existe un archivo con ese nombre. Puedes descargar el borrador.'})
            except FileNotFoundError as error:
                self._json(404, {'error': 'no existe: %s' % str(error)[:160]})
            except Exception as error:
                self._json(500, {'error': 'no se pudo completar: %s' % str(error)[:200]})
            return
        if self.path == "/api/template":
            # "Aplicar la plantilla del repo": reescribe el chat_template.jinja de ESE modelo con
            # el que publica su repo, y deja constancia en agent/template-provenance.json.
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if not 0 < n <= 16384:
                    raise ValueError('Invalid request size.')
                body = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError('Invalid request.')
            except Exception:
                self._json(400, {"error": "JSON no valido"})
                return
            if not ENGINE_LOCK.acquire(blocking=False):
                self._json(409, {'error':'Detén la respuesta o la carga antes de aplicar plantillas.'})
                return
            try:
                if (body.get("accion") or "") == "todas":
                    modelos = []
                    for cfg in sorted(ROOT.glob("strata-*.json")):
                        try:
                            mod = json.loads(cfg.read_text(encoding="utf-8-sig")).get("model_name") or cfg.stem
                            modelos.append(templates.aplicar(mod, cfg))
                        except Exception as one:
                            modelos.append({"modelo": cfg.stem, "estado": "error", "detalle": str(one)[:200]})
                    self._json(200, {"modelos": modelos})
                else:
                    nombre = body.get("model") or (engine_health() or {}).get("model")
                    if not nombre:
                        self._json(400, {"error": "falta model y no hay modelo cargado"})
                        return
                    target = selected_model(nombre)
                    self._json(200, plantilla_en_carga(target))
            except Exception as error:
                self._json(500, {"error": str(error)[:300]})
            finally:
                ENGINE_LOCK.release()
            return
        if self.path == '/api/access':
            # Only the explicit same-origin UI action grants full-PC access.
            if not ui_origin_allowed(self.headers.get('Origin')):
                self._json(403, {'error': 'Cambia el acceso desde los controles de MCPs.'})
                return
            if not ENGINE_LOCK.acquire(blocking=False):
                self._json(409, {'error': 'Detén la respuesta antes de cambiar el acceso.'})
                return
            try:
                length = int(self.headers.get('Content-Length') or 0)
                if not 0 < length <= 1024:
                    raise ValueError('Solicitud no válida.')
                body = json.loads(self.rfile.read(length))
                from sandbox_exec import status as isolation_status
                prev_mode = ACCESS.snapshot()['mode']
                access=ACCESS.set_mode(body.get('mode'))
                if prev_mode != access['mode']:
                    for _hook in list(ACCESS_CHANGE_HOOKS):
                        try:
                            _hook(access['mode'], prev_mode)
                        except Exception:
                            pass
                from extensions import reconcile
                reconcile(HUB, access['mode']=='full_pc')
                isolation=isolation_status()
                self._json(200, {**access,'isolation':isolation,'shell_available':access['mode']=='full_pc' or isolation['available']})
            except (ValueError, TypeError, AttributeError) as error:
                self._json(400, {'error': str(error)})
            finally:
                ENGINE_LOCK.release()
            return
        if self.engine_route():
            self.proxy_engine()
            return
        if self.path == "/api/load/cancel":
            # Deliberately independent of ENGINE_LOCK: the load owns that lock.
            try:
                size = int(self.headers.get('Content-Length') or 0)
                if not 0 < size <= 1024:
                    raise ValueError('Solicitud no válida.')
                body = json.loads(self.rfile.read(size))
                request_id = body.get('request_id') if isinstance(body, dict) else None
                if not isinstance(request_id, str) or not request_id:
                    raise ValueError('Falta el identificador de la carga.')
                self._json(202, PREPARATION.request_cancel(request_id))
            except (ValueError, TypeError) as error:
                self._json(409, {'error': str(error)})
            return
        if self.path == "/api/preview":
            origin = self.headers.get("Origin")
            if origin and not ui_origin_allowed(origin):
                self._json(403, {"error": "Origen no permitido."})
                return
            try:
                size = int(self.headers.get("Content-Length") or 0)
                if not 0 < size <= 2 * 1024 * 1024:
                    raise ValueError("Vista previa demasiado grande.")
                body = json.loads(self.rfile.read(size))
                html = body.get("html") if isinstance(body, dict) else None
                if not isinstance(html, str) or not html:
                    raise ValueError("Falta el contenido HTML.")
                raw = html.encode("utf-8")
                token = secrets.token_urlsafe(18)
                with _PREVIEW_LOCK:
                    _PREVIEW_CACHE[token] = raw
                    while len(_PREVIEW_CACHE) > 12:
                        _PREVIEW_CACHE.pop(next(iter(_PREVIEW_CACHE)))
                self._json(200, {"url": "/api/preview/" + token})
            except (ValueError, UnicodeError) as error:
                self._json(400, {"error": str(error)})
            return
        if self.path == "/api/ui/theme":
            origin = self.headers.get("Origin")
            if origin and not ui_origin_allowed(origin):
                self._json(403, {"error": "Origen no permitido."})
                return
            if self.headers.get_content_type() != "application/json":
                self._json(415, {"error": "Se esperaba JSON."})
                return
            try:
                size = int(self.headers.get("Content-Length") or 0)
                if not 0 < size <= 65536:raise ValueError("Solicitud no válida o demasiado grande.")
                self._json(200, APPEARANCE.save(json.loads(self.rfile.read(size))))
            except (ValueError, UnicodeError) as error:
                self._json(400, {"error": str(error)})
            except OSError:
                self._json(500, {"error": "No se pudo guardar el aspecto en el disco del agente."})
            return
        if self.path in ("/api/models/inspect", "/api/models/register", "/api/models/pick"):
            origin = self.headers.get("Origin")
            if origin and not ui_origin_allowed(origin):
                self._json(403, {"error": "Origen no permitido."})
                return
            if self.headers.get_content_type() != "application/json":
                self._json(415, {"error": "Se esperaba una solicitud JSON."})
                return
            try:
                size = int(self.headers.get("Content-Length") or 0)
                if not 0 < size <= 65536:
                    raise ValueError("Solicitud no válida o demasiado grande.")
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError("Solicitud no válida.")
                if self.path.endswith("/pick"):
                    result = pick_local_file(body.get("kind", "model"))
                elif self.path.endswith("/inspect"):
                    result = inspect_local_model(body.get("path"), body.get("template_path"))
                else:
                    result = register_local_model(body.get("path"), body.get("name"), body.get("template_path"))
                self._json(200, result)
            except (ValueError, OSError, UnicodeError) as error:
                self._json(400, {"error": str(error)})
            except Exception as error:
                self._json(500, {"error": "No se pudo añadir el modelo: " + str(error)})
            return
        if self.path in ("/api/models/load", "/api/models/unload"):
            self.path = "/api/load" if self.path.endswith("/load") else "/api/unload"
        if self.path in ("/api/unload", "/api/load", "/api/context", "/api/vram",
                         "/api/engine/start", "/api/engine/stop", "/api/mcp/reconnect", "/api/models/draft"):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
            except Exception:
                body = {}
            if not ENGINE_LOCK.acquire(blocking=False):
                self._json(409, {"error": "Otra operación del motor está en curso. Espera a que termine."})
                return
            try:
                if self.path == "/api/mcp/reconnect":
                    if HUB:
                        HUB.close()
                    HUB = create_agent_hub()
                    if HUB:
                        HUB.start(wait=True)
                    self._json(200, HUB.status() if HUB else {"servers": [], "tools": 0})
                elif self.path == "/api/engine/start":
                    self._json(200, start_engine((body or {}).get("model")))
                elif self.path == "/api/engine/stop":
                    self._json(200, stop_engine())
                elif self.path == "/api/unload":
                    self._json(200, unload_agent_model())
                elif self.path == "/api/load":
                    name = (body or {}).get("model")
                    if not name:
                        self._json(400, {"error": "falta model"})
                        return
                    # A draft sent with the load is the one this load runs with. Strata reads it from the
                    # config args (draft_settings.save writes them); llama/rust read preferences['draft'].
                    wanted_draft = (body or {}).get("draft")
                    if isinstance(wanted_draft, dict):
                        try:
                            target = _catalog_model(name)
                            kind = ENGINE_KIND()
                            if kind in ("llama", "rust"):
                                import draft_models
                                clean = {k: wanted_draft[k] for k in draft_models.DEFAULT if k in wanted_draft}
                                clean['enabled'] = bool(wanted_draft.get("enabled", True))
                                clean['path'] = str(wanted_draft.get("path") or "")
                                if 'max' not in clean or clean.get('max') is None:
                                    clean['max'] = int(draft_models.DEFAULT['max'])
                                elif type(clean['max']) is not int:
                                    clean['max'] = int(clean['max'])
                                MODEL_PREFERENCES.save(target['id'], {'draft': clean})
                            elif wanted_draft.get("enabled") is False:
                                if target and target.get("config"):
                                    draft_settings.save(target["config"], "", 0)
                            elif target and target.get("config"):
                                draft_settings.save(target["config"],
                                                    str(wanted_draft.get("path") or "") or "integrated",
                                                    int(wanted_draft.get("max") or 0))
                        except (ValueError, OSError, KeyError, TypeError) as error:
                            self._json(400, {"error": str(error)})
                            return
                    context = (body or {}).get("context")
                    if context is not None and REMOTE_ENGINE():
                        context = None  # a provider's model: its context is the API's, nothing is loaded here
                    if context is not None:
                        try:
                            context_limits.check(context, _catalog_model(name))
                        except ValueError as error:
                            self._json(400, {"error": str(error)})
                            return
                    self._json(200, load_agent_model(name, context) if context is not None else load_agent_model(name))
                elif self.path == "/api/models/draft":
                    self._json(200, configure_model_draft(body))
                elif self.path == "/api/context":
                    tokens = int((body or {}).get("tokens") or 0)
                    try:
                        context_limits.check(tokens, _catalog_model((body or {}).get("model")))
                    except ValueError as error:
                        self._json(400, {"error": str(error)})
                        return
                    self._json(200, change_context(tokens, (body or {}).get("model")))
                elif self.path == "/api/vram":
                    v = (body or {}).get("reserve_mib")
                    self._json(200, set_vram_reserve(None if v is None else int(v)))
                else:
                    self._json(404, {"error": "not found"})
            except ModelStateError as e:
                self._json(e.status, {"error": str(e)})
            except ValueError as e:
                self._json(400, {"error": str(e)})
            except Exception as e:
                self._json(500, {"error": str(e)})
            finally:
                ENGINE_LOCK.release()
                notify_stats()
            return
        if self.path == "/api/context/compact":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if not 0 < n <= 32 * 1024 * 1024:
                    raise ValueError("Solicitud vacía o demasiado grande.")
                body = json.loads(self.rfile.read(n) or b"{}")
            except Exception as error:
                self._json(400, {"error": str(error)})
                return
            if not ENGINE_LOCK.acquire(blocking=False):
                self._json(409, {"error": "Otra operación del motor está en curso. Espera a que termine."})
                return
            try:
                model_id = require_loaded_model((body or {}).get("model"))
                msgs = (body or {}).get("messages")
                if not isinstance(msgs, list) or not msgs:
                    raise ValueError("No hay mensajes suficientes para comprimir.")
                result = compact_local_context(model_id, msgs, (body or {}).get("instructions"))
                invalidate_prompt_cache((body or {}).get("conversation_id"))
                self._json(200, result)
            except ModelStateError as error:
                self._json(error.status, {"error": str(error)})
            except ValueError as error:
                self._json(400, {"error": str(error)})
            except Exception as error:
                self._json(500, {"error": str(error)})
            finally:
                ENGINE_LOCK.release()
                notify_stats()
            return
        if self.path not in ("/api/chat",'/api/v1/turn'):
            self._json(404, {"error": "not found"})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0<n<=64*1024*1024:raise ValueError('Solicitud vacía o demasiado grande.')
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception as e:
            self._json(400, {"error": str(e)})
            return
        try:
            if not isinstance(body, dict):
                raise ValueError("Solicitud no válida.")
            messages = body.get("messages")
            if messages is not None and not (isinstance(messages, list) and all(isinstance(m, dict) for m in messages)):
                raise ValueError("«messages» debe ser una lista de mensajes.")
            auto_conversation = "conversation_id" not in body
            if auto_conversation:
                # API clients that do not supply a conversation get a fresh scope.
                body["conversation_id"] = "api-" + secrets.token_hex(16)
                body["_stateless_cache_scope"] = True
            conversation_id(body["conversation_id"])
            if body.get("temporary") is not None and (body["temporary"] is not True
                                                      or not body["conversation_id"].startswith("tmp-")):
                raise ValueError("A temporary chat needs a tmp- identifier.")
        except ValueError as error:
            self._json(400, {"error": str(error)})
            return
        if not ENGINE_LOCK.acquire(blocking=False):
            # The engine answers one request at a time: usually another chat is still replying.
            self._json(409, {"error": "Ya hay una respuesta en curso (puede ser en otra conversación) o el motor "
                                      "está cargando. Espera a que termine o detenla.", "busy": True})
            return
        try:
            body["model"] = require_loaded_model(body.get("model"))
            persist_run = self.path == '/api/v1/turn' or (bool(body.get('persist_run')) and not body.get('temporary'))
            if self.path=='/api/v1/turn':
                from conversation_codec import model_history
                profiles=json.loads(PROFILE_PATH.read_text(encoding='utf-8-sig'))
                profile=profiles['models'].get(body['model'],{}).get('profiles',profiles['profiles'])['code']
                loaded_entry = next((m for m in installed_models().get('models', []) if m.get('id') == body['model']), {})
                preferences=MODEL_PREFERENCES.get(body['model'],{'sampling':profile['sampling'],'effort':profile['effort'],'rounds':profile['rounds']},
                    path=loaded_entry.get('path'), name=loaded_entry.get('display_name'))
                body['sampling']={**preferences['sampling'],**(body.get('sampling') or {})}
                body.setdefault('effort',preferences['effort']);body.setdefault('rounds',preferences['rounds'])
                body.setdefault('preserve_thinking',preferences.get('preserve_thinking',True))
                chat=SESSIONS.get(body['conversation_id']) or {'id':body['conversation_id'],'messages':[],'title':'Chat'}
                text=body.get('text')
                if not isinstance(text,str) or not text.strip():raise ValueError('Falta el mensaje.')
                chat['messages'].append({'role':'user','content':text});chat['title']=chat.get('title') or text[:48]
                chat['ts']=int(time.time()*1000)
                saved=SESSIONS.save(chat,chat.get('revision',0))
                body['messages']=model_history(saved['messages'])
            elif self.path=='/api/chat' and persist_run:
                user_prompt=next((m for m in reversed(body.get('messages') or []) if isinstance(m,dict) and m.get('role')=='user'),None)
                if user_prompt is not None:
                    now_ms=int(time.time()*1000)
                    chat=SESSIONS.get(body['conversation_id']) or {'id':body['conversation_id'],'messages':[],'title':str(body.get('title') or user_prompt.get('content') or 'Tarea')[:80]}
                    chat['messages'].append({'role':'user','content':user_prompt.get('content',''),'ts':now_ms})
                    if body.get('title') and not chat.get('title'):
                        chat['title']=str(body['title'])[:80]
                    chat['ts']=now_ms
                    SESSIONS.save(chat,chat.get('revision',0),api_fallback=True)
        except (ModelStateError, ValueError) as error:
            ENGINE_LOCK.release()
            self._json(error.status if isinstance(error, ModelStateError) else 400, {"error": str(error)})
            return
        except Exception as error:
            ENGINE_LOCK.release()
            self._json(503, {"error": "No se pudo comprobar el modelo cargado: " + str(error)})
            return
        control = GenerationControl()
        watch_done = threading.Event()

        def watch_client():
            while not watch_done.wait(0.25) and not control.cancelled.is_set():
                try:
                    readable, _, _ = select.select([self.connection], [], [], 0)
                    if readable and self.connection.recv(1, socket.MSG_PEEK) == b"":
                        control.cancel()
                        _hide_computer_overlay()
                        return
                except (OSError, ValueError):
                    control.cancel()
                    _hide_computer_overlay()
                    return

        threading.Thread(target=watch_client, daemon=True, name="agent-client-watch").start()
        stream = run_chat_stream(body, control)
        try:run_journal = RunJournal(body, SESSIONS)
        except Exception as error:
            watch_done.set();control.cancel();stream.close()
            ENGINE_LOCK.release();self._json(503,{'error':'No se pudo guardar la ejecución local: '+str(error)});return
        with ACTIVE_CONTEXT_LOCK:
            ACTIVE_CONTEXT_RUN.clear()
            ACTIVE_CONTEXT_RUN.update(run_id=run_journal.id,model=body['model'],conversation_id=body['conversation_id'])
        turn_timings = []
        try:
            with ACTIVE_CONTROL_LOCK:
                ACTIVE_CONTROL.clear()
                ACTIVE_CONTROL.update(control=control, conversation_id=body.get('conversation_id'))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("X-Strata-Conversation-Id", body["conversation_id"])
            self.send_header('X-Strata-Run-Id',run_journal.id)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            raw_stream = False
            notify_stats()
            last_stats_wake = time.monotonic()
            for ev in stream:
                wake_now = False
                if isinstance(ev, bytes):
                    raw_stream = True
                    if b'"timings"' in ev:
                        wake_now = True
                        for raw_line in ev.splitlines():
                            line = raw_line.strip()
                            if line.startswith(b"data: "):
                                try:
                                    obj = json.loads(line[6:])
                                    if isinstance(obj, dict) and isinstance(obj.get("timings"), dict):
                                        turn_timings.append(obj["timings"])
                                except ValueError:
                                    pass
                    run_journal.append(ev)
                    self.wfile.write(ev)
                else:
                    is_live = isinstance(ev, dict) and ev.get("type") == "live_telemetry"
                    if isinstance(ev, dict) and ev.get("type") in ("timings", "done", "error"):
                        wake_now = True
                    if isinstance(ev, dict) and ev.get("type") == "timings" and isinstance(ev.get("timings"), dict):
                        turn_timings.append(ev["timings"])
                    packet=("data: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode()
                    if not is_live:
                        run_journal.append(packet)
                    self.wfile.write(packet)
                self.wfile.flush()
                now_wake = time.monotonic()
                if wake_now or now_wake - last_stats_wake >= 0.2:
                    last_stats_wake = now_wake
                    notify_stats()
            if not raw_stream:
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
        except Exception as e:
            try:
                self.wfile.write(("data: " + json.dumps({"type": "error", "text": str(e)}) + "\n\n").encode())
                self.wfile.flush()
            except Exception:
                pass
        finally:
            if turn_timings:
                record_turn_timings(body.get("model"), turn_timings)
            with ACTIVE_CONTEXT_LOCK:
                ACTIVE_CONTEXT_RUN.clear()
            with ACTIVE_CONTROL_LOCK:
                if ACTIVE_CONTROL.get('control') is control:
                    ACTIVE_CONTROL.clear()
            watch_done.set()
            control.cancel()
            _hide_computer_overlay()
            stream.close()
            try:
                run_journal.close('closed')
                if persist_run:
                    SESSIONS.recover_runs(run_journal.id)
            finally:
                try:
                    from tool_approvals import clear_live_mode
                    clear_live_mode(body.get('conversation_id'))
                except Exception:
                    pass
                ENGINE_LOCK.release()
                notify_stats()
        self.close_connection = True



def main():
    global HUB
    if '--background' in sys.argv:
        # Sign-in startup serves the UI only; the engine remains a manual action.
        os.environ['STRATA_AGENT_NO_OPEN'] = '1'
        from runtime_paths import log_for_append
        log = open(log_for_append(LOG_ROOT/'agent-launch.log'),'a',encoding='utf-8',buffering=1)
        sys.stdout = sys.stderr = log
    for attempt in range(60):
        srv = None
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
            break
        except OSError:
            if srv:
                srv.server_close()
            if attempt == 59:
                raise
            time.sleep(.5)

    try:
        HUB = create_agent_hub()
        if HUB:
            # Not waited for here: the window answers at once and a reply waits for the tools it needs.
            HUB.start(wait=False)
    except Exception as e:
        print("MCP no disponible:", e)

    def probe_engine():
        try:
            http_json(STRATA + "/v1/models", timeout=10)
            print("Strata OK en", STRATA)
        except Exception:
            print("AVISO: Strata no responde en", STRATA, "- puedes encenderlo desde Ajustes → Modelo.")
    threading.Thread(target=probe_engine, daemon=True, name="engine-probe").start()

    def drop_temporary_folders():
        """Temporary chats of an earlier session (the window closed without leaving them) leave no folder."""
        try:
            for folder in ACCESS.workspaces.glob("tmp-*"):
                try:
                    if folder.is_dir() and not SESSIONS.get(folder.name):
                        _run_conversation_removal_hooks(folder.name, folder)
                        ACCESS.remove_conversation(folder.name)
                except (ValueError, OSError):
                    continue
        except OSError:
            pass
    threading.Thread(target=drop_temporary_folders, daemon=True, name="temporary-folders").start()

    def maintain_workspaces():
        try:
            prune_missing_workspace_sessions()
        except Exception:
            pass
    threading.Thread(target=maintain_workspaces, daemon=True, name="workspace-maintenance").start()
    print(f"V-Agent en http://127.0.0.1:{PORT}")
    if not os.environ.get("STRATA_AGENT_NO_OPEN"):
        threading.Timer(1.0, lambda: webbrowser.open(f"http://127.0.0.1:{PORT}")).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
