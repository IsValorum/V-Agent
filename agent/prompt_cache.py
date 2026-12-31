"""Cache-friendly prompt stability for local engines and provider prompt caches.

A local engine only reuses the prompt prefix it already read up to the first changed byte
(hybrid models cannot reuse anything after it), and provider prompt caches work the same way.
Two things used to rewrite that prefix in the middle of a chat: the live skills index and
the memory notes inside the system prompt, and a short fixed cache lifetime.

This module keeps V-Agent's prompt frame stable:

* the system prompt is built once per conversation and reused while its stable inputs stay
  equal; skills saved mid-chat reach the model as a short note on the next user message
  (behind the cached prefix), and memory updates apply to new conversations;
* provider cache tiers resolve per conversation: ``auto`` starts at 5 minutes and moves an
  interactive chat to 1 hour once its 5 minute entry has expired (a pause of 5 minutes or
  more) on routes known to keep that tier; scheduled and one-shot runs stay at 5 minutes;
* OpenAI's official endpoint gets a stable ``prompt_cache_key`` per conversation for the
  reasoning models that document it.

Pure standard library and thread-safe: the agent and the engine manager share the caches.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import time
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlsplit

# ------------------------------------------------------------------ skills index deltas
# The frozen system prompt carries the skill index it was built with. When skills change on
# disk later, the newest note on a user message states the FULL difference against that frozen
# index, so the prompt plus the latest note is always the complete record the model was given.
SKILL_NOTE_PREFIX = "System note: this chat's skill list changed after its system prompt was fixed."
_ADDED_HEAD = "Skills now available (load one with skills__skill, action 'view', when it fits the task):"
_UPDATED_HEAD = "Skills updated:"
_REMOVED_HEAD = "Skills no longer available:"
_ACCURATE_AGAIN = " The system prompt's skill list is current again; earlier skill notes are superseded."
_ROW = "  - "


def parse_skills_index(text) -> dict[str, str]:
    """``{name: row}`` of every ``- name: description`` line in a rendered skills index."""
    entries: dict[str, str] = {}
    for line in str(text or "").splitlines():
        stripped = line.strip()
        if not stripped.startswith("- ") or ": " not in stripped[2:]:
            continue
        name = stripped[2:].split(": ", 1)[0].strip()
        if name:
            entries.setdefault(name, stripped[2:].strip())
    return entries


def _message_text(message) -> str:
    content = message.get("content") if isinstance(message, dict) else message
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(part.get("text") or "") for part in content
                         if isinstance(part, dict) and part.get("type") == "text")
    return ""


def instructions_update_seen(messages, marker) -> bool:
    """Whether a client echoed the instruction-update note identified by ``marker``."""
    if not marker:
        return False
    for message in reversed(messages or []):
        if isinstance(message, dict) and message.get("role") == "user" and marker in _message_text(message):
            return True
    return False


def _announced_skills_state(messages):
    """Rows added/updated and names removed by the newest skills-change note."""
    for message in reversed(messages or []):
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        text = _message_text(message)
        at = text.rfind(SKILL_NOTE_PREFIX)
        if at < 0:
            continue
        tail = text[at + len(SKILL_NOTE_PREFIX):]
        if _ACCURATE_AGAIN.strip() in tail:
            return {}, set(), {}
        added: dict[str, str] = {}
        updated: dict[str, str] = {}
        removed: set[str] = set()
        section = None
        for line in tail.splitlines():
            clean = line.strip()
            if clean.endswith("]"):
                clean = clean[:-1].rstrip()
            if clean == _ADDED_HEAD:
                section = "added"
                continue
            if clean == _UPDATED_HEAD:
                section = "updated"
                continue
            if clean.startswith(_REMOVED_HEAD):
                removed = {name.strip() for name in clean[len(_REMOVED_HEAD):].split(",") if name.strip()}
                section = None
                continue
            if clean.startswith("- ") and section in ("added", "updated"):
                name = clean[2:].split(": ", 1)[0].strip()
                if name:
                    (added if section == "added" else updated)[name] = clean[2:].strip()
        return added, removed, updated
    return {}, set(), {}


def announced_skills_delta(messages) -> tuple[frozenset[str], frozenset[str]]:
    """Names added or updated, and names removed, by the newest skills-change note."""
    added, removed, updated = _announced_skills_state(messages)
    return frozenset(set(added) | set(updated)), frozenset(removed)


def _render_skills_note(added: dict[str, str], removed: set[str], updated: dict[str, str] | None = None) -> str:
    updated = updated or {}
    if not added and not removed and not updated:
        return f"{SKILL_NOTE_PREFIX}{_ACCURATE_AGAIN}"
    parts = [SKILL_NOTE_PREFIX]
    if added:
        parts.append(_ADDED_HEAD)
        parts.extend(_ROW + added[name] for name in sorted(added))
    if updated:
        parts.append(_UPDATED_HEAD)
        parts.extend(_ROW + updated[name] for name in sorted(updated))
    if removed:
        parts.append(f"{_REMOVED_HEAD} {', '.join(sorted(removed))}")
    return "\n".join(parts)


def skills_change_note(messages, baseline: dict[str, str], current: dict[str, str]):
    """One-shot note for skills that changed since ``baseline`` was frozen, or None.

    Nothing is returned when the model already knows the current set (the frozen index plus
    the newest note in ``messages``) or when there is no difference to announce."""
    stored = dict(baseline) if isinstance(baseline, dict) else {}
    now = dict(current) if isinstance(current, dict) else {}
    told_added, told_removed, told_updated = _announced_skills_state(messages)
    known = {**stored, **told_added, **told_updated}
    known = {name: row for name, row in known.items() if name not in told_removed}
    if known == now:
        return None
    if now == stored and not told_removed:
        return _render_skills_note({}, set())
    added = {name: row for name, row in now.items() if name not in known}
    removed = set(known) - set(now)
    updated = {name: row for name, row in now.items() if name in known and known[name] != row}
    return _render_skills_note(added, removed, updated)


# ------------------------------------------------------------------ frozen system prompts
def system_signature(parts) -> str:
    """Stable digest of the inputs that define a conversation's system prompt frame.

    Volatile content (skills index, memory notes) is deliberately NOT part of it: that is what
    lets the frozen prompt survive a skill or note saved mid-conversation."""
    payload = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class SystemPromptCache:
    """LRU of frozen system prompts, one per conversation id, optionally backed by a local file.

    A provider's prefix cache can outlive a core restart. Keeping the frozen text on disk means a
    restart re-sends the same bytes instead of rebuilding (and invalidating) the whole prefix."""

    def __init__(self, max_entries: int = 128, path=None):
        self.max_entries = int(max_entries)
        self._lock = threading.Lock()
        self._items: OrderedDict[str, dict] = OrderedDict()
        self._ephemeral_dates: OrderedDict[str, dict] = OrderedDict()
        self._file=Path(path) if path else None
        if self._file:
            self._load_locked()

    def bind_file(self,path):
        """Attach a local snapshot file and merge its entries (serialized under the cache lock)."""
        with self._lock:
            self._file=Path(path) if path else None
            self._load_locked()

    def _load_locked(self):
        if self._file is None:return
        try:
            data=json.loads(self._file.read_text(encoding='utf-8'))
        except (OSError,ValueError):return
        rows=data.get('items') if isinstance(data,dict) else None
        if not isinstance(rows,list):return
        for row in rows:
            if not isinstance(row,dict):continue
            key,signature,text=row.get('id'),row.get('signature'),row.get('text')
            if not isinstance(key,str) or not isinstance(signature,str) or not isinstance(text,str):continue
            if key in self._items:continue
            self._items[key]={'signature':signature,'text':text,
                              'skills':dict(row['skills']) if isinstance(row.get('skills'),dict) else {},
                              'prefix':str(row.get('prefix') or ''),
                              'at':row['at'] if isinstance(row.get('at'),(int,float)) else time.time(),
                              'meta':dict(row['meta']) if isinstance(row.get('meta'),dict) else {}}
            self._items.move_to_end(key)
        while len(self._items)>self.max_entries:self._items.popitem(last=False)

    def _save_locked(self):
        if self._file is None:return
        temporary=None
        try:
            self._file.parent.mkdir(parents=True,exist_ok=True)
            with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=self._file.parent,
                                              prefix='.'+self._file.name,suffix='.tmp',delete=False) as stream:
                temporary=Path(stream.name)
                json.dump({'version':1,'items':[{'id':key,**entry} for key,entry in self._items.items()]},
                          stream,ensure_ascii=False)
                stream.write('\n');stream.flush();os.fsync(stream.fileno())
            os.replace(temporary,self._file);temporary=None
        except (OSError,TypeError,ValueError):
            pass
        finally:
            if temporary is not None:
                try:temporary.unlink(missing_ok=True)
                except OSError:pass

    def get_or_build(self, conversation_id, signature: str, build, meta=None) -> dict:
        """The entry for ``conversation_id``; ``build()`` -> (system text, skills baseline[, static prefix])."""
        key = str(conversation_id)
        with self._lock:
            entry = self._items.get(key)
            if entry is not None and entry["signature"] == signature:
                self._items.move_to_end(key)
                if meta is not None:
                    merged = dict(meta)
                    if 'user_dates' not in merged and isinstance((entry.get('meta') or {}).get('user_dates'), dict):
                        merged['user_dates'] = dict(entry['meta']['user_dates'])
                    if entry.get('meta') != merged:
                        entry['meta'] = merged
                        self._save_locked()
                return entry
        built = build()
        if len(built) == 2:
            text, skills = built
            prefix = ""
        else:
            text, skills, prefix = built
        candidate = {"signature": signature, "text": text, "skills": dict(skills or {}),
                     "prefix": str(prefix or ""), "at": time.time(), "meta": dict(meta or {})}
        with self._lock:
            current = self._items.get(key)
            if current is not None and current["signature"] == signature:
                self._items.move_to_end(key)
                return current
            self._items[key] = candidate
            self._items.move_to_end(key)
            while len(self._items) > self.max_entries:
                self._items.popitem(last=False)
            self._save_locked()
        return candidate

    def get(self, conversation_id):
        with self._lock:
            return self._items.get(str(conversation_id))

    def invalidate(self, conversation_id=None) -> None:
        with self._lock:
            if conversation_id is None:
                self._items.clear()
            else:
                self._items.pop(str(conversation_id), None)
            self._save_locked()

    def refresh_signature(self,conversation_id,signature,meta=None) -> dict | None:
        """Mark a frozen snapshot as reconciled without replacing its original bytes."""
        with self._lock:
            entry=self._items.get(str(conversation_id))
            if entry is None:return None
            entry['signature']=signature
            if meta is not None:
                merged = dict(meta)
                if 'user_dates' not in merged and isinstance((entry.get('meta') or {}).get('user_dates'), dict):
                    merged['user_dates'] = dict(entry['meta']['user_dates'])
                entry['meta'] = merged
            self._items.move_to_end(str(conversation_id))
            self._save_locked()
            return entry

    def stable_user_date(self, conversation_id, turn_index: int, current_date_line: str) -> str:
        """Return the frozen date note for ``(conversation_id, turn_index)`` so earlier user turns
        keep byte-identical text across subsequent turns (both persistent and temporary chats)."""
        if not conversation_id:
            return current_date_line
        key = str(conversation_id)
        idx = str(int(turn_index))
        with self._lock:
            entry = self._items.get(key)
            if entry is not None:
                meta = entry.setdefault('meta', {})
                dates = meta.setdefault('user_dates', {})
                if not isinstance(dates, dict):
                    dates = {}
                    meta['user_dates'] = dates
                existing = dates.get(idx)
                if isinstance(existing, str) and existing:
                    return existing
                dates[idx] = current_date_line
                if len(dates) > 400:
                    for old_k in list(dates.keys())[:len(dates) - 400]:
                        dates.pop(old_k, None)
                self._save_locked()
                return current_date_line
            dates = self._ephemeral_dates.setdefault(key, {})
            self._ephemeral_dates.move_to_end(key)
            while len(self._ephemeral_dates) > 128:
                self._ephemeral_dates.popitem(last=False)
            existing = dates.get(idx)
            if isinstance(existing, str) and existing:
                return existing
            dates[idx] = current_date_line
            return current_date_line

    def get_user_date(self, conversation_id, turn_index: int):
        if not conversation_id:
            return None
        key = str(conversation_id)
        idx = str(int(turn_index))
        with self._lock:
            entry = self._items.get(key)
            if entry is not None:
                dates = (entry.get('meta') or {}).get('user_dates')
                if isinstance(dates, dict) and isinstance(dates.get(idx), str):
                    return dates[idx]
            dates = self._ephemeral_dates.get(key)
            if isinstance(dates, dict) and isinstance(dates.get(idx), str):
                return dates[idx]
            return None

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


SYSTEM_PROMPTS = SystemPromptCache()


def invalidate_system_prompts(conversation_id=None) -> None:
    SYSTEM_PROMPTS.invalidate(conversation_id)


# ------------------------------------------------------------------ provider cache TTL
CACHE_TTL_CHOICES = ("auto", "5m", "1h")
DEFAULT_CACHE_TTL = "auto"
AUTO_UPGRADE_AFTER_S = 300.0          # the 5m entry has expired: the next human turn moves to 1h
TTL_SECONDS = {"5m": 300, "1h": 3600}
MACHINE_PACED_SOURCES = frozenset({
    "scheduled", "cron", "task", "subagent", "oneshot", "webhook", "api", "batch", "machine", "curator"})
# Routes that publish the Anthropic 1h tier (official Anthropic and OpenRouter's Claude routes).
# Anything else stays on 5m under 'auto': an unknown gateway may reject ttl=1h; the explicit
# "1 hora" choice in the API form still asks for it.
_AUTO_1H_HOSTS = ("anthropic.com", "openrouter.ai")


def normalize_cache_ttl(value) -> str:
    choice = str(value or DEFAULT_CACHE_TTL).strip().lower()
    return choice if choice in CACHE_TTL_CHOICES else DEFAULT_CACHE_TTL


def _host(base_url) -> str:
    try:
        return (urlsplit(str(base_url or "")).hostname or "").lower()
    except ValueError:
        return ""


def clamps_to_5m(model="", base_url="", provider_preset="") -> bool:
    """Qwen/Alibaba routes reject the 1h tier: keep them on 5m even when 1h is asked for."""
    model_lower = str(model or "").lower()
    host = _host(base_url)
    return ("qwen" in model_lower or "alibaba" in host or "dashscope" in host or "qwen" in host)


def auto_1h_allowed(base_url="", provider_preset="") -> bool:
    host = _host(base_url)
    return any(host == known or host.endswith("." + known) for known in _AUTO_1H_HOSTS)


def clamp_cache_ttl(ttl, *, model="", base_url="", provider_preset="") -> str:
    tier = "1h" if str(ttl or "").strip().lower() == "1h" else "5m"
    if tier == "1h" and clamps_to_5m(model, base_url, provider_preset):
        return "5m"
    return tier


class PromptCacheSessionTracker:
    """Per-conversation cache tier state for the API engine (5m -> 1h adaptive upgrade)."""

    def __init__(self, max_entries: int = 500):
        self.max_entries = int(max_entries)
        self._lock = threading.Lock()
        self._sessions: OrderedDict[str, dict] = OrderedDict()

    @staticmethod
    def _key(conversation_id, base_url, model) -> str:
        return f"{conversation_id}|{str(base_url or '').rstrip('/')}|{model}"

    def ttl_for(self, conversation_id, *, configured="auto", source=None, provider_preset="",
                base_url="", model="", now=None) -> str:
        """The cache tier to ask this request's provider for: ``5m`` or ``1h``."""
        choice = normalize_cache_ttl(configured)
        now = time.time() if now is None else float(now)
        model_text = str(model or "")
        if choice == "1h":
            return clamp_cache_ttl("1h", model=model_text, base_url=base_url, provider_preset=provider_preset)
        if choice == "5m" or str(source or "").strip().lower() in MACHINE_PACED_SOURCES or not conversation_id:
            return "5m"
        if not auto_1h_allowed(base_url, provider_preset) or clamps_to_5m(model_text, base_url, provider_preset):
            return "5m"
        key = self._key(conversation_id, base_url, model_text)
        with self._lock:
            entry = self._sessions.get(key)
            if entry is None:
                self._sessions[key] = {"last": now, "upgraded": False}
                while len(self._sessions) > self.max_entries:
                    self._sessions.popitem(last=False)
                return "5m"
            upgraded = bool(entry.get("upgraded"))
            if not upgraded and now - float(entry.get("last") or 0.0) >= AUTO_UPGRADE_AFTER_S:
                upgraded = True
                entry["upgraded"] = True
            entry["last"] = now
            self._sessions.move_to_end(key)
            return "1h" if upgraded else "5m"

    def reset(self) -> None:
        with self._lock:
            self._sessions.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._sessions)


# ------------------------------------------------------------------ OpenAI prompt cache key
_OPENAI_REASONING_MODEL = re.compile(r"(^|/)(gpt-[5-9]|o[1-9])")


def openai_cache_key(base_url, model, conversation_id, provider_preset="auto"):
    """Stable ``prompt_cache_key`` for OpenAI's own endpoint (GPT-5+/o-series), else None.

    OpenAI routes an automatic prefix cache better when requests of one conversation carry the
    same key; other gateways do not document the field, so they are left untouched.  Only a
    hash leaves the app: conversation ids never travel in the body."""
    if not isinstance(conversation_id, str) or not conversation_id.strip():
        return None
    host = _host(base_url)
    if host != "api.openai.com":
        return None
    bare = str(model or "").strip().lower().rsplit("/", 1)[-1]
    if not _OPENAI_REASONING_MODEL.search(bare):
        return None
    digest = hashlib.sha256(f"v-agent|{host}|{bare}|{conversation_id}".encode("utf-8")).hexdigest()[:32]
    return "va_" + digest


def stateless_cache_scope(messages):
    """Stable affinity scope for a plain API request with no conversation id.

    Only the first system and first user message take part: the prefix stays equal as the
    client appends later turns. It is not a conversation id and is never persisted or shown.
    """
    if not isinstance(messages, list) or not messages:
        return None
    first_system = ""
    first_user = None
    for message in messages:
        if not isinstance(message, dict):
            continue
        if message.get("role") == "system" and not first_system:
            first_system = message.get("content") or ""
        elif message.get("role") == "user":
            first_user = message.get("content")
            break
    if first_user is None:
        return None
    try:
        payload = json.dumps([first_system, first_user], ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return None
    return "stateless-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]
