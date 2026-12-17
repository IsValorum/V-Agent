"""Memory writes from Settings and the MCP worker must not lose each other's notes."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
import memory_store


class MemoryStoreLockingTests(unittest.TestCase):
    def test_transient_read_error_does_not_quarantine_the_store(self):
        with tempfile.TemporaryDirectory() as folder:
            memory_store.add("memory", "nota sana", data_dir=folder)
            with mock.patch.object(Path, "read_text", side_effect=OSError("sharing violation")):
                with self.assertRaises(OSError):
                    memory_store.snapshot(data_dir=folder)
            self.assertEqual(list((Path(folder) / "memory").glob("memory.json.corrupt-*")), [])
            self.assertEqual(memory_store.snapshot(data_dir=folder)["items"][0]["text"], "nota sana")

    def test_concurrent_processes_do_not_lose_additions(self):
        script = ("import sys; sys.path.insert(0, r'%s'); import memory_store; "
                  "memory_store.add('memory', sys.argv[2], data_dir=sys.argv[1])" % str(ROOT / "agent"))
        with tempfile.TemporaryDirectory() as folder:
            for round_ in range(3):
                procs = [subprocess.Popen([sys.executable, "-c", script, folder, f"nota {round_}-{i}"])
                         for i in range(6)]
                self.assertEqual([p.wait(timeout=30) for p in procs], [0] * 6)
            texts = [item["text"] for item in memory_store.list_items(data_dir=folder)]
            self.assertEqual(len(texts), 18)
            self.assertEqual(len(set(texts)), 18)


if __name__ == "__main__":
    unittest.main()
