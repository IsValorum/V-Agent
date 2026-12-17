import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_script(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Part11QualityTests(unittest.TestCase):
    def test_build_ui_checks_inputs_before_wiping_dist(self):
        source = (ROOT / "scripts" / "build-ui.py").read_text(encoding="utf-8")
        self.assertLess(source.index("Missing interface inputs"), source.index("shutil.rmtree(DIST)"))
        self.assertIn("standalone/motion-engine.js", source)

    def test_site_matches_current_version_and_mcp_list(self):
        page = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
        self.assertIn('<span id="version">Version 1.3.21</span>', page)
        self.assertIn("<h3>1.3.21</h3>", page)
        self.assertNotIn("autobrowser", page)
        self.assertNotIn("<strong>7</strong><span>built-in MCP servers", page)
        self.assertIn("<strong>8</strong><span>built-in MCP servers", page)

    def test_static_accessible_labels_have_catalog_entries(self):
        page = (ROOT / "agent" / "ui" / "v-agent.html").read_text(encoding="utf-8")
        catalog = json.loads((ROOT / "agent" / "ui" / "locales.json").read_text(encoding="utf-8"))
        labels = set(re.findall(r'aria-label="([^"]+)"', page))
        missing = sorted(label for label in labels if label != "V-Agent" and label not in catalog)
        self.assertEqual(missing, [])

    def test_clean_release_rejects_logs_and_missing_exes(self):
        cleaner = load_script("clean_release_build_part11", "scripts/clean_release_build.py")
        with tempfile.TemporaryDirectory() as temp:
            browser = Path(temp) / "chrome-headless-shell-win64"
            browser.mkdir()
            (browser / "debug.log").write_text("log", encoding="utf-8")
            (browser / "headless_shell.exe").write_bytes(b"x")
            self.assertTrue(cleaner._scan_browser_dir_clean(browser))
            self.assertEqual(cleaner._scan_browser_dir_clean(browser, include_logs=False), [])
            core = Path(temp) / "core"
            (core / "lib").mkdir(parents=True)
            with self.assertRaises(SystemExit) as caught:
                cleaner.verify_clean_release_output(core, [Path(temp) / "missing.exe"])
            self.assertIn("Missing built executable(s)", str(caught.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
