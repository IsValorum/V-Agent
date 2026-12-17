"""Regression guards for the engine/API follow-up fixes."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for entry in (str(ROOT), str(ROOT / "agent")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from serve.frontend import forced_call
from serve import images as image_generation


class ForcedCallDialectTests(unittest.TestCase):
    def test_only_the_function_dialect_gets_a_forced_opening(self):
        tools = [{"name": "fs_list", "inputSchema": {"type": "object", "properties": {}}}]
        for fmt in ("gemma", "dsml", "glm", "lfm2", "mistral", "llama3", "kimi", "minimax", "harmony", "inkling2"):
            with self.subTest(fmt=fmt):
                self.assertIsNone(forced_call("required", tools, fmt))
                self.assertIsNone(forced_call({"type": "function", "function": {"name": "fs_list"}}, tools, fmt))
        opening = forced_call("required", tools)
        self.assertIsNotNone(opening)
        self.assertIn("fs_list", opening)


class ImageGenFollowupTests(unittest.TestCase):
    CONFIG = {"exe": "x", "diffusion_model": "x", "vae": "x", "llm": "x", "keep_files": 1}

    def test_keep_files_never_prunes_a_url_from_the_same_response(self):
        gen = image_generation.ImageGen(self.CONFIG)
        try:
            job = {"prompt": "p", "seed": 1, "response_format": "url", "width": 8, "height": 8}
            out = gen.response([b"a", b"b"], job, {}, "http://127.0.0.1")
            names = [item["url"].rsplit("/", 1)[-1] for item in out["data"]]
            self.assertEqual(len(names), 2)
            self.assertTrue(all(gen.file(name) for name in names))
        finally:
            gen.close()

    def test_close_removes_only_its_own_temporary_folder(self):
        gen = image_generation.ImageGen(self.CONFIG)
        own = gen.dir
        gen.close()
        self.assertFalse(own.exists())
        with tempfile.TemporaryDirectory() as folder:
            configured = image_generation.ImageGen({**self.CONFIG, "out_dir": folder})
            configured.close()
            self.assertTrue(Path(folder).exists())


if __name__ == "__main__":
    unittest.main()
