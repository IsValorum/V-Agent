"""Regression guards for the follow-up security fixes."""
import sys
import threading
import time
import unittest
import math
import os
import tempfile
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for entry in (str(ROOT), str(ROOT / "agent"), str(ROOT / "web_mcp")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import serve.mcp as mcp
import http_tools_mcp
import buscador_mcp


class WebSessionTrustTests(unittest.TestCase):
    def test_web_sessions_ignore_environment_proxies_and_netrc(self):
        if hasattr(http_tools_mcp._HTTP_LOCAL, "sessions"):
            del http_tools_mcp._HTTP_LOCAL.sessions
        self.assertIs(http_tools_mcp._http_session(False).trust_env, False)
        self.assertIs(http_tools_mcp._http_session(True).trust_env, False)
        if hasattr(buscador_mcp._http_local, "session"):
            del buscador_mcp._http_local.session
        self.assertIs(buscador_mcp._http_session().trust_env, False)

    def test_web_ticket_is_required_for_private_access_and_explicit_paths(self):
        from access_policy import workspace_signature
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("STRATA_PC_ACCESS_KEY", None)
            with self.assertRaises(PermissionError):
                http_tools_mcp._web_access("", None, True)
            with self.assertRaises(ValueError):
                http_tools_mcp._workspace_file("C:/outside.bin", None, False, "path")
        signature = workspace_signature("test-key", "chat-1")
        with mock.patch.dict(os.environ, {"STRATA_PC_ACCESS_KEY": "test-key"}):
            with self.assertRaises(PermissionError):
                http_tools_mcp._web_access("test-key", {"id": "chat-1", "signature": "x"}, True)
            with mock.patch("access_policy.AccessPolicy") as policy_cls, \
                 mock.patch("projects.PROJECTS.workspace", return_value=policy_cls.return_value) as workspace:
                full, policy = http_tools_mcp._web_access(
                    "test-key", {"id": "chat-1", "signature": signature}, True)
                self.assertTrue(full)
                self.assertIs(policy, policy_cls.return_value)
                workspace.assert_called_once()


class McpLimitAndRefreshTests(unittest.TestCase):
    def setUp(self):
        self._old_limit = mcp.MAX_HTTP_RESPONSE
        mcp.MAX_HTTP_RESPONSE = 64

    def tearDown(self):
        mcp.MAX_HTTP_RESPONSE = self._old_limit


    def test_json_answer_is_capped(self):
        class Response:
            headers = {}
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, n=-1): return b"x" * (n if n and n > 0 else 1000)

        class Opener:
            def open(self, request, timeout=None): return Response()

        transport = mcp.HttpTransport("x", {"url": "http://example.invalid/mcp"})
        transport.opener = Opener()
        slot = mcp._Slot()
        transport._post({"jsonrpc": "2.0", "id": 1}, 1, 1, slot)
        self.assertIn("exceeds", str(slot.error))

    def test_event_stream_is_capped(self):
        transport = mcp.HttpTransport("x", {"url": "http://example.invalid/mcp"})
        with self.assertRaises(mcp.McpError):
            transport._from_events([b"data: " + b"x" * 100], 1)

    def test_list_changed_notification_reaches_the_listener(self):
        mcp.MAX_HTTP_RESPONSE = 1024
        calls = []
        transport = mcp.StdioTransport("x", {})
        transport.on_tools_changed = lambda: calls.append("stdio")
        transport._dispatch({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
        self.assertEqual(calls, ["stdio"])

        events = [
            b'data: {"jsonrpc":"2.0","method":"notifications/tools/list_changed"}\n',
            b"\n",
            b'data: {"jsonrpc":"2.0","id":7,"result":{"tools":[]}}\n',
            b"\n",
        ]
        http = mcp.HttpTransport("y", {"url": "http://example.invalid/mcp"})
        http.on_tools_changed = lambda: calls.append("http")
        self.assertEqual(http._from_events(events, 7),
                         {"jsonrpc": "2.0", "id": 7, "result": {"tools": []}})
        self.assertEqual(calls, ["stdio", "http"])

    def test_server_relists_tools_after_the_notification(self):
        class FakeTransport:
            on_tools_changed = None

            def __init__(self):
                self.calls = 0
                self.changed = threading.Event()

            def request(self, method, params, timeout):
                self.calls += 1
                self.changed.set()
                return {"tools": [{"name": "new"}]}

        server = mcp.McpServer("s", {"url": "http://example.invalid/mcp"}, mcp.DEFAULTS)
        transport = FakeTransport()
        server.transport, server.status, server.tools = transport, "ready", [{"name": "old"}]
        server._tools_changed(transport)
        self.assertTrue(transport.changed.wait(2), "the refresh did not reach tools/list")
        for _ in range(100):
            if server.tools == [{"name": "new"}]:
                break
            time.sleep(.01)
        self.assertEqual(server.tools, [{"name": "new"}])


class SamplingValidationTests(unittest.TestCase):
    def test_non_finite_numbers_are_rejected(self):
        from serve import server
        for key in ("temperature", "top_p", "min_p", "presence_penalty", "frequency_penalty", "repetition_penalty"):
            for value in (math.nan, math.inf, -math.inf):
                with self.assertRaises(ValueError, msg=f"{key}={value}"):
                    server.check_request_sampling({key: value})
        request = {"temperature": "0.7"}
        server.check_request_sampling(request)
        self.assertEqual(request["temperature"], 0.7)


class FsCopyRollbackTests(unittest.TestCase):
    def test_failed_source_cut_restores_the_destination(self):
        from access_policy import AccessPolicy
        import pc_mcp
        for destination_exists in (True, False):
            with self.subTest(destination_exists=destination_exists), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                policy = AccessPolicy(root)
                source, dest = root / "origen.txt", root / "destino.txt"
                source.write_text("L1\nL2\nL3\n", encoding="utf-8")
                if destination_exists:
                    dest.write_text("X\nY\n", encoding="utf-8")
                original = pc_mcp._corta_escribe

                def fail_source(path, text, prefix, workspace=None):
                    if os.path.abspath(str(path)) == os.path.abspath(str(source)):
                        raise OSError("injected source cut failure")
                    return original(path, text, prefix, workspace)

                with mock.patch.object(pc_mcp, "_corta_escribe", side_effect=fail_source):
                    with self.assertRaises(ValueError) as caught:
                        pc_mcp.fs_copy({"source": "origen.txt", "destination": "destino.txt", "mode": "new",
                                        "line": 2, "end_line": 2, "cut": True}, False, policy)
                self.assertIn("destination was restored", str(caught.exception))
                self.assertEqual(source.read_text(encoding="utf-8"), "L1\nL2\nL3\n")
                if destination_exists:
                    self.assertEqual(dest.read_text(encoding="utf-8"), "X\nY\n")
                else:
                    self.assertFalse(dest.exists())



class BrowserFileAccessTests(unittest.TestCase):
    def test_browser_file_input_requires_a_signed_workspace_and_a_policy_path(self):
        import browser_mcp
        from access_policy import AccessDenied, AccessPolicy, workspace_signature

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inside = root / "inside.txt"
            inside.write_text("x", encoding="utf-8")
            outside = root.parent / "outside-browser-fill.txt"
            outside.write_text("secret", encoding="utf-8")
            self.addCleanup(outside.unlink, missing_ok=True)
            policy = AccessPolicy(root)
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("STRATA_PC_ACCESS_KEY", None)
                with self.assertRaises(ValueError):
                    browser_mcp._fill_file_input(mock.Mock(), "#file", str(inside), None, False)
            with mock.patch.dict(os.environ, {"STRATA_PC_ACCESS_KEY": "test-key"}):
                with self.assertRaises(PermissionError):
                    browser_mcp._browser_access("test-key", {"id": "chat-1", "signature": "bad"})
                signature = workspace_signature("test-key", "chat-1")
                with mock.patch("projects.PROJECTS.workspace", return_value=policy) as workspace:
                    full, got = browser_mcp._browser_access(
                        "test-key", {"id": "chat-1", "signature": signature})
                self.assertTrue(full)
                self.assertIs(got, policy)
                workspace.assert_called_once()
            with self.assertRaises(AccessDenied):
                browser_mcp._fill_file_input(mock.Mock(), "#file", str(outside), policy, False)


if __name__ == "__main__":
    unittest.main()
