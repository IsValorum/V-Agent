"""Static contracts for the desktop shell and installer (Part 10)."""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TAURI = ROOT / "desktop" / "src-tauri"


def test_commands_permissions_and_icons_match():
    main = (TAURI / "src" / "main.rs").read_text(encoding="utf-8")
    build = (TAURI / "build.rs").read_text(encoding="utf-8")
    cap = json.loads((TAURI / "capabilities" / "main.json").read_text(encoding="utf-8"))
    commands = re.findall(r"#\[tauri::command(?:\([^\]]*\))?\]\s*(?:async\s+)?fn\s+(\w+)", main)
    handler = re.search(r"tauri::generate_handler!\[([^\]]+)\]", main).group(1)
    handler_commands = [item.strip() for item in handler.split(",")]
    manifest = re.search(r"\.commands\(&\[(.*?)\]\)", build, re.S).group(1)
    manifest_commands = re.findall(r'"([a-z_]+)"', manifest)
    assert set(commands) == set(handler_commands) == set(manifest_commands)
    allow = {"allow-" + command.replace("_", "-") for command in commands}
    assert allow <= set(cap["permissions"])
    identifiers = set()
    for toml in (TAURI / "permissions").rglob("*.toml"):
        identifiers.update(re.findall(r'^identifier\s*=\s*"([^"]+)"', toml.read_text(encoding="utf-8"), re.M))
    assert allow <= identifiers
    icons = re.findall(r"fn brand_(?:icon|ico)\(logo:&str\).*?match logo \{(.*?)\};", main, re.S)
    assert len(icons) == 2
    named = [re.findall(r'"([a-z-]+)"\s*=>', block) for block in icons]
    assert named[0] == named[1] and len(named[0]) == 15
    for name in named[0]:
        assert (TAURI / "icons" / (name + ".rgba")).is_file()
        assert (TAURI / "icons" / (name + ".ico")).is_file()


def test_nsis_hooks_cover_silent_default_and_update():
    hooks = (TAURI / "windows" / "hooks.nsh").read_text(encoding="utf-8")
    preinstall = hooks.split("!macro NSIS_HOOK_PREINSTALL", 1)[1].split("!macroend", 1)[0]
    assert "Call VAgentDefaultFolder" in preinstall
    assert "SetOutPath $INSTDIR" in preinstall
    postuninstall = hooks.split("!macro NSIS_HOOK_POSTUNINSTALL", 1)[1].split("!macroend", 1)[0]
    assert 'DeleteRegValue HKCU "Software\\V-Agent\\V-Agent"' in postuninstall
    assert "${AndIf} $UpdateMode <> 1" in postuninstall
    assert hooks.count("!macro ") == hooks.count("!macroend")


def test_rust_guards_exist():
    main = (TAURI / "src" / "main.rs").read_text(encoding="utf-8")
    assert 'Some("tauri.localhost")' in main and 'Some("asset.localhost")' in main
    assert "if !valid_label(label){return None;}" in main
    assert 'replacen("__ARGS__",&args,1)' in main
    assert "const notPrevented = target.dispatchEvent(new KeyboardEvent('keydown', options));" in main
    assert "else if (action !== 'press')" in main
    assert "}else{let _=view.hide();}" in main
    assert "struct CoreState{" in main and "state.exiting=true;" in main and "startup.join()" in main
    assert "mod tests" in main


class Part10DesktopContractTests(unittest.TestCase):
    def test_commands_permissions_and_icons_match(self):
        test_commands_permissions_and_icons_match()

    def test_nsis_hooks_cover_silent_default_and_update(self):
        test_nsis_hooks_cover_silent_default_and_update()

    def test_rust_guards_exist(self):
        test_rust_guards_exist()


if __name__ == "__main__":
    test_commands_permissions_and_icons_match()
    test_nsis_hooks_cover_silent_default_and_update()
    test_rust_guards_exist()
    print("Part 10 desktop contracts OK")
