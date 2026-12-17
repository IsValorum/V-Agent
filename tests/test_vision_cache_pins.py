"""A .sve handed to a request must not be evicted by another request's encoder cache."""
import tempfile
import threading
import unittest
from pathlib import Path

from serve.server import Vision


class VisionCachePinTests(unittest.TestCase):
    def test_pinned_path_survives_eviction(self):
        v = Vision.__new__(Vision)
        v.lock = threading.Lock()
        v._pins = {}
        v.cache = {}
        with tempfile.TemporaryDirectory() as folder:
            files = []
            for i in range(65):
                path = Path(folder) / f"{i}.sve"
                path.write_bytes(b"x")
                files.append(path)
                v.cache[str(i)] = (path, 1)
            v._pin([files[0]])
            v._evict()
            self.assertTrue(files[0].exists(), "the pinned path must survive")
            self.assertFalse(files[1].exists(), "an unpinned oldest path is still evicted")
            self.assertEqual(len(v.cache), 64)
            v._unpin([files[0]])
            self.assertEqual(v._pins, {})

    def test_encode_all_pins_until_released(self):
        v = Vision.__new__(Vision)
        v.lock = threading.Lock()
        v._pins = {}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "image.sve"
            path.write_bytes(b"x")
            v.encode = lambda source, keep=(): (path, 1)
            encoded = v.encode_all(["image"])
            self.assertIn(str(path), v._pins)
            encoded.release()
            encoded.release()
            self.assertEqual(v._pins, {})


if __name__ == "__main__":
    unittest.main()
