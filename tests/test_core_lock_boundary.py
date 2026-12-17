"""The locked source boundary includes every runtime file, not only the MCP entry modules."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
import core_lock


class CoreLockBoundaryTests(unittest.TestCase):
    def test_every_runtime_file_is_covered(self):
        missing = []
        for top in core_lock.CORE_ROOTS:
            for path in (ROOT / top).rglob("*"):
                if path.is_file() and "__pycache__" not in path.parts:
                    rel = path.relative_to(ROOT).as_posix()
                    if rel not in core_lock.CORE_FILES:
                        missing.append(rel)
        self.assertEqual(missing, [])
        for name in ("backend.py", "agent/agent.py", "agent/verify.py", "agent/runtime_paths.py",
                     "agent/ui/app/core/startup.js", "agent/ui/dist/v-agent.html",
                     "agent/ui/locales.json", "serve/server.py"):
            self.assertIn(name, core_lock.CORE_FILES)

    def test_former_helpers_are_read_only_for_tools_but_still_readable(self):
        target = ROOT / "agent" / "agent.py"
        core_lock.check_read(target)
        with patch.object(core_lock, "unlocked", return_value=False):
            with self.assertRaises(PermissionError):
                core_lock.check_write(target)
        with patch.object(core_lock, "unlocked", return_value=True):
            core_lock.check_write(target)

    def test_protected_places_lists_the_whole_runtime_tree(self):
        names = {path.relative_to(ROOT).as_posix() for path, folder in core_lock.protected_places()
                 if not folder and str(path).lower().startswith(str(ROOT).lower())}
        self.assertTrue(set(core_lock.CORE_FILES) <= names)


if __name__ == "__main__":
    unittest.main()
