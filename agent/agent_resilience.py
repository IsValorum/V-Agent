"""Keeping a long agentic turn alive: engine/provider errors and the context window.

Two things used to end an autonomous run that was otherwise going well:
  * one transient failure of the engine or the provider (a 429/503, a dropped connection, a reply cut
    halfway) raised out of the loop at round 20 and the whole task was lost;
  * a turn of many tool rounds kept every tool result in the prompt until the model's window was full,
    and the engine then refused the request ("exceeds the available context size").
Here: which errors are worth retrying, how long to wait, and how to make the prompt fit again without
losing what was done (old tool batches are archived to the conversation folder and replaced by a
short record, as `context_policy.project_messages` does at the start of a turn).
"""
import copy
import json
import random
import re
import socket

# How the open-source harnesses do it (read in their sources, 2026-11-17), and what is taken here:
#   * OpenCode (packages/core/src/model-retry.ts, packages/ai/src/provider-error.ts): a provider's
#     throttle or server error is retried 10 times, exponential from 2 s with jitter; Retry-After is
#     honoured (capped at 15 min); a quota/balance error is never retried; with no network path at all it
#     keeps trying for an hour; a timed-out attempt is retried at most 3 times; context overflow is its own
#     class (compact, then retry).
#   * Goose (goose-provider-types/src/retry.rs): exponential from 1 s, gap capped at 30 s, jitter 0.8-1.2,
#     the provider's retry delay wins for rate limits; permanent 4xx are not retried.
#   * Roo Code: when the user lets it act alone it never gives up on a busy provider (5 s x 2^n up to
#     10 min per wait, with a visible countdown).  Aider (litellm): about 60 s in total.
# Here: OpenCode's classes and Retry-After, Goose's 30 s cap per gap: 10 attempts, about 3.5 minutes of
# waiting for a provider that keeps answering "overloaded" (DeepSeek 529 lasted longer than 23 s).

_OVERFLOW = re.compile(
    r'exceeds? the (?:available )?context|context(?:[ _-]?length| window| size)[^.]{0,40}(?:exceed|too|limit|maximum)|'
    r'maximum context|context_length_exceeded|exceed_context_size|model_context_window_exceeded|prompt is too long|'
    r'input is too long|request \(\d+ tokens\) exceeds|reduce the length of the (?:messages|prompt)|'
    r'greater than the context length|context window exceeded', re.I)
# A 429 that is an exhausted balance or plan, not a throttle: waiting does not help.
_QUOTA = re.compile(r'insufficient[-_\s]?(?:quota|balance)|(?<!token_)quota[-_\s]?exceeded|budget exceeded|usage limit|'
                    r'billing|credit limit|package has expired|no queda saldo', re.I)
_THROTTLE_OR_BUSY = re.compile(
    r'se cort[oó] antes de terminar|overloaded|saturado|rate[ _-]?limit|too many requests|temporarily unavailable|'
    r'service[-_\s]?unavailable|bad gateway|at capacity|server (?:is )?busy|try again|resource[-_\s]?exhausted|'
    r'connection (?:reset|aborted|refused)|remote ?(?:end )?closed|remotedisconnected|incompleteread|'
    r'winerror 1005[34]|el motor interrumpi[oó] la respuesta|upstream (?:connect|request)', re.I)
_UNREACHABLE = re.compile(r'getaddrinfo failed|name or service not known|nodename nor servname|no route to host|'
                          r'network is unreachable|winerror 1006[45]|winerror 10051|winerror 1100[12]', re.I)
_TIMEOUT = re.compile(r'timed? ?out|time-?out', re.I)
_STATUS = re.compile(r'\((\d{3})\)')

ATTEMPTS = {'transient': 10, 'timeout': 3, 'overflow': 2}
UNREACHABLE_SECONDS = 3600
RETRY_AFTER_MAX_SECONDS = 15 * 60
FIRST_DELAY, GAP_CAP = 2.0, 30.0


def _status(error):
    status = getattr(error, 'status', None)
    if isinstance(status, int):
        return status
    match = _STATUS.search(str(error or ''))
    return int(match.group(1)) if match else None


def classify(error):
    """'overflow', 'transient', 'timeout', 'unreachable' or None (stop: a retry would fail the same way)."""
    text = str(error or '')
    status = _status(error)
    if status != 429 and (_OVERFLOW.search(text) or status == 413):
        return 'overflow'
    if status == 402 or _QUOTA.search(text):
        return None
    if isinstance(error, socket.gaierror) or _UNREACHABLE.search(text):
        return 'unreachable'
    if status in (408, 409, 425, 429) or (status is not None and status >= 500):
        return 'transient'
    if status is not None and 400 <= status < 500:
        return None
    if isinstance(error, TimeoutError) or type(error).__name__ == 'timeout' or _TIMEOUT.search(text):
        return 'timeout'
    if isinstance(error, ConnectionError) or type(error).__name__ in ('RemoteDisconnected', 'IncompleteRead', 'BadStatusLine'):
        return 'transient'
    if _THROTTLE_OR_BUSY.search(text):
        return 'transient'
    return None


def allowed(kind, attempt, elapsed):
    """Whether retry number `attempt` (1-based) may run, `elapsed` seconds after this round's first failure."""
    if kind == 'unreachable':
        return elapsed < UNREACHABLE_SECONDS
    return attempt <= ATTEMPTS.get(kind, 0)


def delay(attempt, retry_after_ms=None, jitter=True):
    """Seconds before retry number `attempt`: 2, 4, 8, 16 s, then 30 s, with +-20 % jitter so many clients do
    not come back at the same instant; never shorter than the provider's Retry-After (capped at 15 min)."""
    seconds = min(FIRST_DELAY * 2 ** (max(attempt, 1) - 1), GAP_CAP)
    if jitter:
        seconds *= 0.8 + random.random() * 0.4
    if retry_after_ms:
        seconds = max(seconds, min(retry_after_ms / 1000.0, RETRY_AFTER_MAX_SECONDS))
    return round(seconds, 1)


def chars(messages, tools=None):
    return len(json.dumps(messages, ensure_ascii=False)) + (len(json.dumps(tools, ensure_ascii=False)) if tools else 0)


# Characters per token used to turn a window in tokens into a size the prompt may reach. Proactive
# trimming waits until the prompt nears the end of the context window (PROACTIVE_RATIO = 0.90), and
# prefers real token counting (`token_counter`) when available so tool history is preserved as long as
# there is free context.
CHARS_PER_TOKEN = 3.5
PROACTIVE_RATIO = 0.90


def needs_trim(messages, window_tokens, *, tools=None, token_counter=None, threshold=PROACTIVE_RATIO):
    """True when the prompt is actually near `threshold` of `window_tokens` (checking real tokens if possible)."""
    if not window_tokens or window_tokens <= 0:
        return False
    before = chars(messages, tools)
    budget = int(window_tokens * CHARS_PER_TOKEN)
    # Fast lower bound: never waste HTTP tokenize calls while well below the threshold.
    if before <= budget * min(0.72, threshold):
        return False
    if token_counter is not None:
        try:
            counted = token_counter(messages, tools)
            if isinstance(counted, int) and counted > 0:
                return counted >= int(window_tokens * threshold)
        except Exception:
            pass
    return before > budget * threshold


def _shorten_old(messages, keep_last, calls_everywhere=False, tools=None):
    """Cut long tool outputs and long file contents in calls, except in the last `keep_last` messages.

    The system message and every user message stay whole; so does the shape of each call/result pair
    (only text inside is shortened), so the transcript stays valid for every engine.
    `calls_everywhere` also shortens the file contents sent in the latest calls: they already ran (the
    file is on disk), so the model does not need its own long arguments back.
    """
    out = copy.deepcopy(messages)
    limit = max(0, len(out) - keep_last)
    removed = 0
    enabled = {((t.get('function') or {}).get('name') or '') for t in (tools or [])}
    has_fs_tools = bool(enabled & {'pc__fs_read', 'pc__fs_search', 'fs_read', 'fs_search'})
    fs_hint = ' (pc__fs_read with line and end_line, or pc__fs_search for the text you need)' if has_fs_tools else ''
    for i in range(len(out)):
        message = out[i]
        role = message.get('role')
        if i >= limit and not (calls_everywhere and role == 'assistant'):
            continue
        if role == 'tool' and isinstance(message.get('content'), str) and len(message['content']) > 1200:
            text = message['content']
            # Start and end both stay (results, totals and errors are often at the end). "Run the tool again"
            # sent Ling Tiny back to the same full read, which was shortened again (2026-12-07): ask for a part.
            message['content'] = (text[:500] + '\n[... older tool output shortened: %d characters removed from the middle '
                                  'to keep the conversation within the model\'s context. Repeating the same call brings back the same long '
                                  'output; to see the missing part, ask for just that part%s.]\n' % (len(text) - 700, fs_hint) + text[-200:])
            removed += len(text) - 700
        elif role == 'tool' and isinstance(message.get('content'), list):
            parts = message['content']
            raw_len = len(json.dumps(parts, ensure_ascii=False))
            has_images = any(isinstance(p, dict) and p.get('type') in ('image_url', 'input_image', 'image') for p in parts)
            if has_images or raw_len > 1200:
                shortened_parts = []
                for part in parts:
                    if isinstance(part, dict) and part.get('type') in ('image_url', 'input_image', 'image'):
                        shortened_parts.append({
                            'type': 'text',
                            'text': '[older image removed from context to stay within the model\'s window; call screen_capture or ocr_image again if you need to see it]',
                        })
                    elif isinstance(part, dict) and part.get('type') in ('text', 'input_text', 'output_text') and isinstance(part.get('text'), str) and len(part['text']) > 1200:
                        text = part['text']
                        shortened_parts.append({
                            **part,
                            'text': (text[:500] + '\n[... older tool output shortened: %d characters removed from the middle '
                                     'to keep the conversation within the model\'s context.]\n' % (len(text) - 700) + text[-200:]),
                        })
                    else:
                        shortened_parts.append(part)
                new_content = '\n'.join(p['text'] for p in shortened_parts if isinstance(p, dict) and isinstance(p.get('text'), str)) if has_images else shortened_parts
                new_len = len(json.dumps(new_content, ensure_ascii=False))
                if new_len < raw_len:
                    message['content'] = new_content
                    removed += raw_len - new_len
        elif role == 'assistant':
            for call in message.get('tool_calls') or []:
                function = call.get('function') or {}
                raw = function.get('arguments')
                if not isinstance(raw, str) or len(raw) <= 1500:
                    continue
                try:
                    args = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(args, dict):
                    continue
                for key in ('content', 'new_text', 'text', 'code'):
                    value = args.get(key)
                    if isinstance(value, str) and len(value) > 600:
                        args[key] = ('[%d characters, sent in this earlier call; read the file if you need them]'
                                     % len(value))
                        removed += len(value)
                function['arguments'] = json.dumps(args, ensure_ascii=False)
            if isinstance(message.get('reasoning_content'), str) and len(message['reasoning_content']) > 2000:
                removed += len(message['reasoning_content']) - 400
                message['reasoning_content'] = message['reasoning_content'][:400] + ' [...]'
    return out, removed


def fit(messages, window_tokens, *, tools=None, archive=None, force=False, token_counter=None):
    """Make the prompt fit the window. Returns (messages, report or None).

    `archive(messages, keep_batches)` moves old tool batches out of the prompt (to the conversation
    folder) and returns (messages, info); it is None when there is no folder to write to.
    Nothing changes until the prompt nears the end of the context window (>= 90%, measured with
    `token_counter` when available so full history stays intact); `force` (the engine just refused
    the prompt as too long) always makes it smaller.
    """
    budget = int(window_tokens * CHARS_PER_TOKEN) if window_tokens else 0
    before = chars(messages, tools)
    if not force and not needs_trim(messages, window_tokens, tools=tools, token_counter=token_counter):
        return messages, None
    current, archived = messages, 0
    if archive is not None:
        try:
            current, info = archive(messages, 2 if force else 4)
            archived = int((info or {}).get('offloaded_batches') or 0)
        except Exception:
            current = messages
    removed = 0
    # Refused by the engine: the declared window was not the real limit, so aim at half of what was sent.
    # Otherwise aim at ~85% of the window (and always reduce by >=15% if dense tokens triggered needs_trim).
    target = min(budget * 0.80, before * 0.5) if force and budget else before * 0.5 if force else min(budget * 0.85, before * 0.85)
    if force or not budget or chars(current, tools) > target:
        # Shorten everything but the latest steps; if that is not enough, keep only the last call/result.
        shortened = current
        for keep, everywhere in (((4, False), (2, False), (2, True)) if force else ((6, False), (2, False), (1, True))):
            if everywhere and not force and budget and shortened is not current and chars(shortened, tools) <= budget:
                # Already inside the window: the latest call stays whole (the model copies from it for fs_edit).
                # The last pass is for a latest step that alone does not fit, not for reaching the safety margin.
                break
            shortened, removed = _shorten_old(current, keep, everywhere, tools=tools)
            if target and chars(shortened, tools) <= target:
                break
        current = shortened
    after = chars(current, tools)
    if after >= before:
        return messages, None
    return current, {'before_chars': before, 'after_chars': after, 'archived_batches': archived,
                     'shortened_chars': removed, 'window_tokens': window_tokens or None}
