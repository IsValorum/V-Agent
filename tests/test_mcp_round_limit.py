"""The MCP tool-round limit ends with a final model reply without tools (#3741)."""
import threading
import types
import unittest

from serve.frontend import Event, ToolCall
from serve.server import run_with_mcp


class FakeHub:
    def __init__(self, max_rounds):
        self.settings = {"max_rounds": max_rounds}
        self.calls = 0

    def routes(self):
        return {"fake__echo": (types.SimpleNamespace(name="fake"), "echo")}

    def call(self, name, arguments, cancel):
        self.calls += 1
        return {"ok": True, "text": f"result {self.calls}", "chars": 8, "truncated": False, "ms": 1}


class FakeService:
    def __init__(self, script):
        self.script = list(script)
        self.prepared = []
        self.runs = []

    def run(self, ids, thinking, tools, max_new, sampling, cancel):
        self.runs.append(tools)
        for kind, value in self.script.pop(0):
            yield kind, value

    def prepare(self, messages, tools, kw, max_req, cancel=None):
        self.prepared.append((list(messages), tools))
        return [1, 2], True, 128


class McpRoundLimitTests(unittest.TestCase):
    def tool_round(self, name="fake__echo"):
        call = ToolCall(name=name, arguments={})
        return [("event", Event("tool_call", call=call)),
                ("done", {"finish": "stop", "completion_tokens": 3})]

    def final_round(self, text="Final answer"):
        return [("event", Event("content", text=text)),
                ("done", {"finish": "stop", "completion_tokens": 5})]

    def run_loop(self, max_rounds, script, tools=None):
        service = FakeService(script)
        hub = FakeHub(max_rounds)
        messages = [{"role": "system", "content": "base"}, {"role": "developer", "content": "dev"},
                    {"role": "user", "content": "question"}]
        query_tools = tools if tools is not None else [{"name": "fake__echo"}]
        events = list(run_with_mcp(service, hub, messages, query_tools, {}, [7], True, 128, 128, {}, 
                                   threading.Event(), {"fake__echo"}))
        return events, service, hub

    def test_limit_gets_a_final_reply_without_tools(self):
        events, service, hub = self.run_loop(1, [self.tool_round(), self.final_round()])
        self.assertEqual(hub.calls, 1)
        self.assertIn(("mcp", {"event": "limit", "max_rounds": 1}), events)
        self.assertEqual(service.runs, [[{"name": "fake__echo"}], None])
        final_messages, final_tools = service.prepared[-1]
        self.assertIsNone(final_tools)
        self.assertEqual([m["role"] for m in final_messages[:3]], ["system", "developer", "system"])
        self.assertIn("tool-use limit of 1 rounds", final_messages[2]["content"])
        self.assertIn("Final answer", [x.text for k, x in events if k == "event" and x.kind == "content"])

if __name__ == "__main__":
    unittest.main()
