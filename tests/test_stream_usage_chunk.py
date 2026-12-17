"""OpenAI streaming: stream_options.include_usage puts usage in a choice-less final chunk (#2870/#5448)."""
import http.client
import json
import tempfile
import threading
import unittest
from http.server import HTTPServer
from pathlib import Path

from serve import frontend, server


class StreamUsageChunkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        tpl_path = Path(cls.tmp.name) / "usage_tpl.jinja"
        tpl_path.write_text("{% for m in messages %}{{ m.content }}{% endfor %}", encoding="utf-8")
        tok = server.ByteTokenizer()
        cls.svc = server.Service(server.MockEngine(tok, "hi"), tok, frontend.ChatTemplate(tpl_path))
        cls.handler_cls = server.make_handler(cls.svc)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def stream(self, **extra):
        srv = HTTPServer(("127.0.0.1", 0), self.handler_cls)
        srv.timeout = 3.0
        worker = threading.Thread(target=srv.handle_request, daemon=True)
        worker.start()
        conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=3.0)
        try:
            payload = {"messages": [{"role": "user", "content": "hi"}], "max_tokens": 64, "stream": True, **extra}
            conn.request("POST", "/v1/chat/completions", json.dumps(payload),
                         {"Content-Type": "application/json", "Connection": "close"})
            response = conn.getresponse()
            raw = response.read().decode("utf-8", "replace")
            self.assertEqual(response.status, 200)
        finally:
            conn.close()
            srv.server_close()
            worker.join(timeout=3)
        data = [line[6:] for line in raw.split("\n\n") if line.startswith("data: ")]
        self.assertEqual(data[-1], "[DONE]")
        return [json.loads(item) for item in data[:-1]]

    def test_usage_rides_in_its_own_chunk(self):
        chunks = self.stream(stream_options={"include_usage": True})
        last, finish = chunks[-1], chunks[-2]
        self.assertEqual(last["choices"], [])
        self.assertTrue(last["usage"]["prompt_tokens"] > 0)
        self.assertTrue(last["usage"]["completion_tokens"] > 0)
        self.assertEqual(last["usage"]["total_tokens"],
                         last["usage"]["prompt_tokens"] + last["usage"]["completion_tokens"])
        self.assertEqual(last["id"], finish["id"])
        self.assertEqual(finish["choices"][0]["finish_reason"], "stop")
        self.assertNotIn("usage", finish)
        self.assertEqual(sum("usage" in chunk for chunk in chunks), 1)

    def test_without_the_option_usage_stays_on_the_finish_chunk(self):
        for extra in ({}, {"stream_options": {"include_usage": False}}, {"stream_options": None}):
            with self.subTest(extra=extra):
                chunks = self.stream(**extra)
                self.assertEqual(chunks[-1]["choices"][0]["finish_reason"], "stop")
                self.assertIn("usage", chunks[-1])
                self.assertTrue(all(chunk["choices"] for chunk in chunks))

    def test_a_non_object_stream_options_is_ignored(self):
        for extra in ({"stream_options": "yes"}, {"stream_options": True}, {"stream_options": [1]}):
            with self.subTest(extra=extra):
                chunks = self.stream(**extra)
                self.assertTrue(all(chunk["choices"] for chunk in chunks))
                self.assertIn("usage", chunks[-1])


if __name__ == "__main__":
    unittest.main()
