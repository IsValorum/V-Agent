"""Recover complete model tool envelopes and keep their transport markup out of chat."""
import hashlib
import json
import re

from serve.frontend import (
    declared_tool_name,
    function_end,
    json_tool_call,
    parse_glm_tool_call,
    parse_tool_call,
    tool_json_loads,
)

OPEN = "<" + "tool_call" + ">"
CLOSE = "</" + "tool_call" + ">"
LT, GT = "<", ">"

# Recognize complete Markdown fences and inline code before examining calls.
_PROTECTED = (
    r"^[ \t]*(?P<fence>`{3,}|~{3,})[^\n]*\n.*?(?:^[ \t]*(?P=fence)[ \t]*(?=\r?$)|\Z)"
    r"|(?P<inline>`+)[^`\n]*?(?P=inline)|^[ \t]*>[^\n]*"
    r'|(?P<quote>["“«])(?=' + re.escape(OPEN) + r')[^\n]*'
)
PATTERN = re.compile(
    r"(?ms)(?P<protected>" + _PROTECTED + r")|"
    + re.escape(OPEN) + r"\s*(?=[{<]|[A-Za-z_][A-Za-z0-9_]{0,79}\s*<arg_key>)"
)
_LING_OPEN = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,79}\s*<arg_key>')
_LING_TAIL = re.compile(re.escape(OPEN) + r'\s*[A-Za-z_][A-Za-z0-9_]*\s*$')
_JSON = json.JSONDecoder(strict=False)
_ATTRIBUTE_CALL = re.compile(r'^<\s*name\s*=\s*"([^"]+)"\s*,?\s*"?arguments"?\s*:\s*(\{.*\})$', re.S)
_THINK_CLOSE = "</" + "think" + ">"
# Models can glue the template's closing reasoning marker (or a call itself) to a code-fence
# closer. The fence then no longer ends its line, so _PROTECTED would swallow the call as an
# example. Give that line its own end before classifying the text; an ordinary fence closing on
# its own line, and every example inside a fence, stays untouched.
_FENCE_CALL = re.compile(
    r"(?m)^([ \t]*(?:`{3,}|~{3,})[ \t]*)(?:" + re.escape(_THINK_CLOSE) + r"[ \t]*)?"
    + r"(?=[ \t]*" + re.escape(OPEN) + r")"
)


def _partial_suffix(buf, word):
    for n in range(min(len(buf), len(word) - 1), 0, -1):
        if buf.endswith(word[:n]):
            return n
    return 0


def _one_call(body, schemas, aliases):
    """Decode complete envelopes without guessing keys, quotes or closing delimiters."""
    body = body.strip()
    if "<arg_key>" in body and "<arg_value>" in body and "<parameter=" not in body:
        # GLM / Ling / Spark-X key-value format: NAME<arg_key>k</arg_key><arg_value>v</arg_value>
        # or Spark-X wrapped <function=NAME><arg_key>k</arg_key><arg_value>v</arg_value></function>.
        inner = body
        if inner.startswith("<function=") and ">" in inner:
            gt = inner.index(">")
            raw_name = inner[len("<function="):gt].strip()
            rest = inner[gt + 1:]
            if rest.rstrip().endswith("</function>"):
                rest = rest.rstrip()[:-len("</function>")]
            inner = raw_name + rest
        raw_name = inner.partition("<arg_key>")[0].strip()
        name = declared_tool_name(raw_name, schemas) or aliases.get(raw_name)
        if name and name in schemas:
            parsed = parse_glm_tool_call(inner, {"parameters": schemas[name]})
            if parsed and isinstance(parsed.arguments, dict):
                return name, parsed.arguments
        return None

    if body.startswith("<function=") and function_end(body) == len(body):
        name = declared_tool_name(body[len("<function="):body.index(">")].strip(), schemas)
        if name:
            return name, parse_tool_call(body, {"parameters": schemas[name]}).arguments
        return None

    call = json_tool_call(body, schemas)
    if call and call.arguments:
        return call.name, call.arguments
    flat = complete_json_call(body, schemas, aliases, flat_only=True)
    if flat:
        return flat
    if call:
        return call.name, call.arguments
    if aliases:
        call = json_tool_call(body, aliases, aliases=False)
        if call:
            return aliases[call.name], call.arguments

    # Some models use literal newlines in strings or a name attribute before an
    # otherwise complete object. Decode those forms without changing any values.
    attribute = _ATTRIBUTE_CALL.fullmatch(body)
    try:
        if attribute:
            name = declared_tool_name(attribute[1], schemas)
            args = tool_json_loads(attribute[2], strict=False)
        else:
            obj = tool_json_loads(body, strict=False)
            if not isinstance(obj, dict):
                return None
            name = declared_tool_name(obj.get("name"), schemas)
            args = obj.get("arguments")
    except ValueError:
        return None
    return (name, args) if name and isinstance(args, dict) else None


def _envelope_end(text, start):
    """Locate the closing tag after the value, ignoring tags inside valid JSON."""
    value_end = -1
    if text[start] == "{":
        try:
            _, value_end = _JSON.raw_decode(text, start)
        except ValueError:
            pass
    elif text.startswith("<function=", start):
        relative_end = function_end(text[start:])
        if relative_end >= 0:
            value_end = start + relative_end
    if value_end >= 0:
        closing = value_end
        while closing < len(text) and text[closing].isspace():
            closing += 1
        if text.startswith(CLOSE, closing):
            return value_end, closing + len(CLOSE), True
    closing = text.find(CLOSE, start)
    if closing >= 0:
        return closing, closing + len(CLOSE), True
    return len(text), len(text), False


def complete_json_call(body, schemas, aliases, *, flat_only=False, partial_close=False):
    """Decode a complete object, including declared arguments next to name."""
    body = body.lstrip()

    def unique_object(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate key")
        return obj

    def reject_constant(value):
        raise ValueError(value)

    try:
        decoder = json.JSONDecoder(strict=False, object_pairs_hook=unique_object, parse_constant=reject_constant)
        obj, end = decoder.raw_decode(body)
        tail = body[end:].strip()
        if tail and not (partial_close and CLOSE.startswith(tail)):
            return None
    except ValueError:
        return None
    if not isinstance(obj, dict) or not isinstance(obj.get("name"), str):
        return None
    spelling = obj["name"]
    name = declared_tool_name(spelling, schemas) or aliases.get(spelling)
    if not name:
        return None
    if "arguments" in obj:
        if not flat_only and set(obj) == {"name", "arguments"} and isinstance(obj["arguments"], dict):
            return name, obj["arguments"]
        return None

    args = {key: value for key, value in obj.items() if key != "name"}
    schema = schemas[name]
    properties = schema.get("properties")
    if args and isinstance(properties, dict) and args.keys() <= properties.keys() and set(schema.get("required") or ()) <= args.keys():
        return name, args
    return None


def _complete_json_draft(body, schemas, drafts, aliases):
    """Accept a missing outer tag only for the exact draft seen by the engine."""
    fingerprint = hashlib.sha256(body.encode("utf-8")).digest()
    if fingerprint not in drafts:
        return None
    decoded = complete_json_call(body, schemas, aliases, partial_close=True)
    return decoded if decoded and decoded[0] == drafts[fingerprint] else None


def complete_draft_call(body, schemas, aliases=None):
    """Recover a complete captured envelope; never add arguments or closing braces."""
    body = body.strip()
    if body.startswith('<function='):
        tail = body[len('<function='):]
        if re.match(r'^"(?:[^"\\]|\\.)+"\s*,\s*"arguments"\s*:', tail):
            # A mixed XML opener followed by an otherwise complete JSON object.
            # Duplicate keys, incomplete strings and trailing prose stay rejected.
            return complete_json_call('{"name":' + tail, schemas, aliases or {})
    return complete_json_call(body, schemas, aliases or {})


def recover_text_calls(content, allowed, *, terminal=False, eof_drafts=None, aliases=None):
    """Return only enabled, complete calls, plus clean display text and an attempt flag."""
    schemas = allowed if isinstance(allowed, dict) else {name: {} for name in allowed or ()}
    aliases = aliases or {}
    content = content or ""
    content = _FENCE_CALL.sub(r"\1\n", content)
    calls, chunks = [], []
    pos = scan = 0
    attempted = False
    while match := PATTERN.search(content, scan):
        scan = match.end()
        if match.group("protected"):
            continue
        attempted = True
        body_end, scan, closed = _envelope_end(content, scan)
        chunks.append(content[pos:match.start()])
        pos = scan
        # An actual call can follow a complete sentence on the same line.
        prefix = content[content.rfind("\n", 0, match.start()) + 1:match.start()].rstrip()
        if prefix and not prefix.endswith((".", "!", "?", CLOSE)):
            continue
        body = content[match.end():body_end]
        if closed:
            decoded = _one_call(body, schemas, aliases)
        elif eof_drafts:
            decoded = _complete_json_draft(body, schemas, eof_drafts, aliases)
        else:
            decoded = None
        if decoded:
            name, args = decoded
            args.pop("_pc_access_key", None)
            calls.append({"id": "", "name": name, "arguments": json.dumps(args, ensure_ascii=False),
                          "args_valid": True, "parsed_args": args})
    chunks.append(content[pos:])
    if terminal and content[pos:].strip():
        calls.clear()
    clean = "".join(chunks)
    if not calls and not attempted:
        # Not the <tool_call> envelope: recover other model families' wire dialects (Gemma 4, DeepSeek DSML,
        # LFM2, Inkling 2, Kimi, MiniMax, GPT-OSS Harmony, Mistral, Llama 3, Nemotron, Muse Glimmer ATEM).
        # In reasoning (`terminal`) such markup is only cleaned from view, never executed.
        found, rest, tried = _dialect_calls(clean, schemas, aliases)
        if tried:
            attempted, clean = True, rest
            if not terminal:
                calls.extend(found)
    return calls, clean, attempted


# Where each template's call starts.  Only text outside code blocks, inline code and quotes counts.
DIALECT_MARKERS = (("gemma", "<|tool_call>"), ("dsml", "<｜DSML｜invoke name=\""),
                   ("lfm2", "<|tool_call_start|>"), ("inkling2", "<|content_invoke_tool_json|>"),
                   ("kimi", "<|tool_call_begin|>"), ("minimax", "<minimax:tool_call>"),
                   ("harmony", "<|channel|>commentary to="), ("mistral", "[TOOL_CALLS]"),
                   ("llama3", "<|python_tag|>"))
_PROTECTED_ONLY = re.compile(r"(?ms)" + _PROTECTED)
_NEMOTRON_CALL = re.compile(r"(?s)<toolcall>\s*(\{.*?\})\s*</toolcall>")
_ATEM_CALL = re.compile(r"(?m)^[ \t]*to=(?:functions\.|[\w-]+\.)?([A-Za-z_][A-Za-z0-9_.\-]{0,79})[ \t]*\r?\n[ \t]*(?=\{)")
_ATEM_HEADER = re.compile(r"(?m)^[ \t]*to=(?:self|user)[ \t]*\r?\n")


def _recover_nemotron(masked, schemas, aliases):
    calls, chunks, pos = [], [], 0
    tried = False
    for match in _NEMOTRON_CALL.finditer(masked):
        tried = True
        chunks.append(masked[pos:match.start()])
        pos = match.end()
        decoded = _one_call(match.group(1), schemas, aliases)
        if decoded:
            name, args = decoded
            args = {k: v for k, v in args.items() if k != "_pc_access_key"}
            calls.append({"id": "", "name": name, "arguments": json.dumps(args, ensure_ascii=False),
                          "args_valid": True, "parsed_args": args})
    if not tried:
        return [], masked, False
    chunks.append(masked[pos:])
    return calls, "".join(chunks), True


def _recover_atem(masked, schemas, aliases):
    """Recover Muse Glimmer ATEM calls (`to=tool_name\\n{...}`) only for exact declared tool names."""
    all_names = dict(schemas)
    all_names.update({alias: schemas.get(target, {}) for alias, target in (aliases or {}).items() if alias not in all_names})
    calls, spans = [], []
    scan = 0
    while match := _ATEM_CALL.search(masked, scan):
        scan = match.end()
        raw_name = match.group(1)
        if raw_name in ("self", "user"):
            continue
        resolved = declared_tool_name(raw_name, all_names)
        name = resolved if resolved in schemas else (aliases or {}).get(resolved or raw_name)
        if not name or name not in schemas:
            continue
        try:
            obj, end = _JSON.raw_decode(masked, match.end())
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        args = {k: v for k, v in obj.items() if k != "_pc_access_key"}
        calls.append({"id": "", "name": name, "arguments": json.dumps(args, ensure_ascii=False),
                      "args_valid": True, "parsed_args": args})
        spans.append((match.start(), end))
        scan = end
    if not spans:
        return [], masked, False
    chunks, pos = [], 0
    for start, end in spans:
        chunks.append(masked[pos:start])
        pos = end
    chunks.append(masked[pos:])
    cleaned = _ATEM_HEADER.sub("", "".join(chunks))
    return calls, cleaned, True


def _dialect_calls(text, schemas, aliases):
    """(calls, text without their markup, whether a call was written) for the first dialect found in `text`."""
    if not text or ("<|" not in text and "[TOOL_CALLS]" not in text and "<minimax:" not in text
                    and "｜DSML｜" not in text and "<toolcall>" not in text and "to=" not in text):
        return [], text, False
    kept = []                                   # code and quotes are examples: hidden from the parser, put back after

    def hide(match):
        kept.append(match.group(0))
        return "\x00%d\x00" % (len(kept) - 1)

    masked = _PROTECTED_ONLY.sub(hide, text)
    if "<toolcall>" in masked:
        calls, rest, tried = _recover_nemotron(masked, schemas, aliases)
        if tried:
            return calls, re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], rest), True
    fmt = next((name for name, marker in DIALECT_MARKERS if marker in masked), None)
    if fmt is None:
        if "to=" in masked:
            calls, rest, tried = _recover_atem(masked, schemas, aliases)
            if tried:
                return calls, re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], rest), True
        return [], text, False
    from serve.frontend import OutputParser
    names = dict(schemas)
    names.update({alias: schemas.get(target, {}) for alias, target in (aliases or {}).items() if alias not in names})
    tools = [{"name": name, "description": "", "parameters": schema if isinstance(schema, dict) and schema else
              {"type": "object", "properties": {}}} for name, schema in names.items()]
    try:
        if fmt == "harmony" and "<|channel|>analysis" in masked:
            # GPT-OSS's analysis channel is its reasoning: dropped from the answer like any other reasoning
            masked = re.sub(r"(?s)<\|channel\|>analysis<\|message\|>.*?(?:<\|end\|>|(?=<\|start\|>|<\|channel\|>)|\Z)", "", masked)
        elif fmt == "gemma" and "<|channel>thought" in masked:
            # Gemma 4's thought channel is its reasoning: dropped from the answer when leaked with a call
            masked = re.sub(r"(?s)<\|channel>thought\s*.*?<channel\|>", "", masked)
        parser = OutputParser(thinking=False, tools=tools, call_format=fmt)
        events = parser.feed(masked) + parser.finish()
    except Exception:                           # an unexpected form: leave the text as it was
        return [], text, True
    calls, shown = [], []
    for event in events:
        if event.kind == "content":
            shown.append(event.text)
        elif event.kind == "tool_call" and event.call:
            name = event.call.name if event.call.name in schemas else (aliases or {}).get(event.call.name)
            args = event.call.arguments if isinstance(event.call.arguments, dict) else None
            if name in schemas and args is not None:
                args = {k: v for k, v in args.items() if k != "_pc_access_key"}
                calls.append({"id": "", "name": name, "arguments": json.dumps(args, ensure_ascii=False),
                              "args_valid": True, "parsed_args": args})
    rest = re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], "".join(shown))
    return calls, rest, True


def strip_tool_markup(text):
    _, clean, attempted = recover_text_calls(text, {})
    return clean, attempted


class CallFilter:
    """Filtro de streaming: no emite nada de una llamada escrita como texto.

    Tracks Markdown across chunks so examples remain visible. Holds only a
    possible delimiter and discards tool wrappers as they arrive.
    """

    def __init__(self):
        self.buf = ""
        self.suppress = False
        self.empty_openers = 0
        self.json_call = False
        self.in_string = False
        self.escaped = False
        self.fence = ""
        self.inline = ""
        self.delimiter = ""
        self.line_start = True
        self.blockquote = False
        self.last_char = ""

    def _finish_delimiter(self):
        run, self.delimiter = self.delimiter, ""
        if not run:
            return
        if self.line_start and len(run) >= 3 and not self.inline:
            if not self.fence:
                self.fence = run
            elif self.fence[0] == run[0] and len(run) >= len(self.fence):
                self.fence = ""
        elif not self.fence and run[0] == "`":
            if not self.inline:
                self.inline = run
            elif run == self.inline:
                self.inline = ""
        self.line_start = False

    def _track_markdown(self, text):
        for char in text:
            if char in "`~":
                if self.delimiter and char != self.delimiter[-1]:
                    self._finish_delimiter()
                self.delimiter += char
            else:
                self._finish_delimiter()
                if char == "\n":
                    self.line_start = True
                    self.blockquote = False
                elif self.line_start and not char.isspace():
                    self.blockquote = char == ">"
                    self.line_start = False
            self.last_char = char

    def _track_json(self, text):
        if not self.json_call:
            return
        for char in text:
            if self.escaped:
                self.escaped = False
            elif self.in_string and char == "\\":
                self.escaped = True
            elif char == '"':
                self.in_string = not self.in_string

    def feed(self, text):
        """-> lo que se puede mostrar ya."""
        out = []
        self.buf += text or ""
        while self.buf:
            if self.suppress:
                at = self.buf.find(CLOSE)
                if at >= 0:
                    self._track_json(self.buf[:at])
                    self.buf = self.buf[at + len(CLOSE):]
                    if not self.in_string:
                        self.suppress = False
                    else:
                        self._track_json(CLOSE)
                    continue
                keep = _partial_suffix(self.buf, CLOSE)
                end = len(self.buf) - keep
                self._track_json(self.buf[:end])
                self.buf = self.buf[end:]
                return "".join(out)
            at = self.buf.find(OPEN)
            if at < 0:
                hold = _partial_suffix(self.buf, OPEN)
                emit = self.buf[:len(self.buf) - hold]
                self.buf = self.buf[len(self.buf) - hold:] if hold else ""
                if emit:
                    self._track_markdown(emit)
                    out.append(emit)
                return "".join(out)
            before, self.buf = self.buf[:at], self.buf[at:]
            if before:
                self._track_markdown(before)
                out.append(before)
            self._finish_delimiter()
            if self.fence or self.inline or self.blockquote or self.last_char in ('"', '“', '«'):
                out.append(OPEN)
                self._track_markdown(OPEN)
                self.buf = self.buf[len(OPEN):]
                continue
            after = self.buf[len(OPEN):].lstrip()
            if not after or (after != OPEN and OPEN.startswith(after)):
                return "".join(out)
            if after.startswith(OPEN):
                self.empty_openers += 1
                self.buf = after
                continue
            if after[0].isascii() and (after[0].isalpha() or after[0] == '_'):
                # Ling/Bailing dialect: <tool_call>tool_name<arg_key>... (name directly inside tag).
                if _LING_OPEN.match(after):
                    self.suppress = True
                    self.json_call = False
                    self.in_string = self.escaped = False
                    self.buf = self.buf[len(OPEN):]
                    continue
                name_m = re.match(r'[A-Za-z_][A-Za-z0-9_]*', after)
                if name_m and len(name_m.group(0)) < 80:
                    stripped_rest = after[name_m.end():].lstrip()
                    if (not stripped_rest or (stripped_rest.startswith('<') and '<arg_key>'.startswith(stripped_rest))) and len(after) < 110:
                        # Leading name or partial <arg_key still streaming: hold until complete or clearly prose.
                        return "".join(out)
            if after[0] in "{<":
                self.suppress = True
                self.json_call = after[0] == "{"
                self.in_string = self.escaped = False
                self.buf = self.buf[len(OPEN):]
                continue
            out.append(OPEN)
            self._track_markdown(OPEN)
            self.buf = self.buf[len(OPEN):]
        return "".join(out)

    def flush(self):
        tail, self.buf = self.buf, ""
        if self.suppress or (self.empty_openers and tail.lstrip().startswith(OPEN)) or _LING_TAIL.fullmatch(tail):
            self.suppress = False
            return ""
        return tail
