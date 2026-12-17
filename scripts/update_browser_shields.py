"""Refresh the filter lists embedded in the integrated browser's Brave Shields.

The Tauri process embeds the generated bundle with `include_str!`, so a normal
V-Agent build/update carries the lists without changing Rust code. Run this
before packaging a release (the filter sources are official, public lists).
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESOURCES = ROOT / "desktop" / "src-tauri" / "resources"
OUTPUT = RESOURCES / "browser-adblock-filters.txt"
METADATA = RESOURCES / "browser-adblock-filters.json"

# Brave's default shield sources are EasyList/EasyPrivacy plus the uBlock
# filters mirror and its own first-party, CNAME, cookie-notice and unpack lists.
SOURCES = (
    ("EasyList", "https://easylist.to/easylist/easylist.txt", "GPL-3.0-or-later OR CC-BY-SA-3.0"),
    ("EasyPrivacy", "https://easylist.to/easylist/easyprivacy.txt", "GPL-3.0-or-later OR CC-BY-SA-3.0"),
    ("uBlock filters (Brave mirror)", "https://raw.githubusercontent.com/brave/adblock-lists/master/brave-lists/filters-mirror.txt", "GPL-3.0"),
    ("Brave Specific", "https://raw.githubusercontent.com/brave/adblock-lists/master/brave-lists/brave-specific.txt", "MPL-2.0"),
    ("Brave First Party", "https://raw.githubusercontent.com/brave/adblock-lists/master/brave-lists/brave-firstparty.txt", "MPL-2.0"),
    ("Brave First Party CNAME", "https://raw.githubusercontent.com/brave/adblock-lists/master/brave-lists/brave-firstparty-cname.txt", "MPL-2.0"),
    ("Brave First Party Regional", "https://raw.githubusercontent.com/brave/adblock-lists/master/brave-lists/brave-firstparty-regional.txt", "MPL-2.0"),
    ("Brave Unbreak", "https://raw.githubusercontent.com/brave/adblock-lists/master/brave-lists/brave-unbreak.txt", "MPL-2.0"),
    ("Brave Cookie Specific", "https://raw.githubusercontent.com/brave/adblock-lists/master/brave-lists/brave-cookie-specific.txt", "MPL-2.0"),
    ("Brave Cookie Notice Block Exceptions", "https://raw.githubusercontent.com/brave/adblock-lists/master/brave-lists/brave-cookie-notice-blocker-exceptions.txt", "MPL-2.0"),
    ("Brave Social", "https://raw.githubusercontent.com/brave/adblock-lists/master/brave-lists/brave-social.txt", "MPL-2.0"),
)

QUERY_FILTER_URL = "https://raw.githubusercontent.com/brave/adblock-lists/master/brave-lists/query-filter.json"
CLEAN_URLS_URL = "https://raw.githubusercontent.com/brave/adblock-lists/master/brave-lists/clean-urls.json"
DEBOUNCE_URL = "https://raw.githubusercontent.com/brave/adblock-lists/master/brave-lists/debounce.json"


def fetch(url: str, timeout: int = 90) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "V-Agent-Shields-Updater"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def header_value(text: str, field: str) -> str:
    match = re.search(r"^!\s*" + re.escape(field) + r"\s*:\s*(.+)$", text[:8192], re.MULTILINE)
    return match.group(1).strip() if match else ""


def main() -> int:
    RESOURCES.mkdir(parents=True, exist_ok=True)
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    chunks = [
        "! V-Agent integrated browser — Brave Shields filter bundle\n",
        f"! Generated {now} by scripts/update_browser_shields.py\n",
        "! Sources and licenses: THIRD-PARTY-NOTICES.md; generated metadata: browser-adblock-filters.json\n",
        "! This is a concatenation of unchanged upstream filter lists.\n",
    ]
    entries = []
    for label, url, license_name in SOURCES:
        body = fetch(url)
        try:
            text = body.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise SystemExit(f"{label}: not UTF-8 ({error})") from error
        if len(text) < 8 or "<html" in text[:200].lower():
            raise SystemExit(f"{label}: the server returned an HTML page instead of a filter list")
        chunks.append(f"\n! ---- {label} | {url} | {license_name} ----\n")
        chunks.append(text)
        if not text.endswith("\n"):
            chunks.append("\n")
        entries.append({
            "name": label,
            "url": url,
            "license": license_name,
            "bytes": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
            "title": header_value(text, "Title"),
            "version": header_value(text, "Version"),
            "last_modified": header_value(text, "Last modified"),
        })
        print(f"{label}: {len(body):,} bytes")
    OUTPUT.write_text("".join(chunks), encoding="utf-8", newline="\n")
    metadata = {
        "generated_at": now,
        "generator": "scripts/update_browser_shields.py",
        "engine": "brave/adblock-rust (crate `adblock`)",
        "sources": entries,
        "bytes": OUTPUT.stat().st_size,
        "sha256": hashlib.sha256(OUTPUT.read_bytes()).hexdigest(),
    }
    # These two Brave datasets share one shape: [{include, exclude, params}].
    query_rules = []
    for name, url in (("query-filter", QUERY_FILTER_URL), ("clean-urls", CLEAN_URLS_URL)):
        body = fetch(url)
        parsed = json.loads(body.decode("utf-8-sig"))
        if not isinstance(parsed, list) or any(not isinstance(entry, dict) for entry in parsed):
            raise SystemExit(f"{name}: unexpected rule data")
        query_rules.extend(parsed)
        print(f"{name}: {len(parsed):,} rule groups")
    query_path = RESOURCES / "browser-shields-query-rules.json"
    query_path.write_text(json.dumps(query_rules, ensure_ascii=False) + "\n", encoding="utf-8")
    metadata["query_rules"] = {"bytes": query_path.stat().st_size, "groups": len(query_rules)}

    debounce_body = fetch(DEBOUNCE_URL)
    debounce = json.loads(debounce_body.decode("utf-8-sig"))
    if not isinstance(debounce, list):
        raise SystemExit("debounce: unexpected rule data")
    debounce_path = RESOURCES / "browser-shields-debounce.json"
    debounce_path.write_text(json.dumps(debounce, ensure_ascii=False) + "\n", encoding="utf-8")
    metadata["debounce_rules"] = {"bytes": debounce_path.stat().st_size, "groups": len(debounce)}

    METADATA.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(ROOT)} ({metadata['bytes']:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
