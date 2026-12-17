"""Frontend message-role normalization and tool-call parsing without a schema object."""
import unittest

from serve.frontend import _late_system_to_user, json_tool_call


class MessageRoleTests(unittest.TestCase):
    def test_leading_system_messages_keep_their_role(self):
        messages = [
            {"role": "system", "content": "first"},
            {"role": "system", "content": "second"},
            {"role": "user", "content": "question"},
            {"role": "system", "content": "late hook"},
            {"role": "assistant", "content": "answer"},
        ]
        roles = [message["role"] for message in _late_system_to_user(messages)]
        self.assertEqual(roles, ["system", "system", "user", "user", "assistant"])

    def test_json_call_with_null_parameters_does_not_raise(self):
        schemas = {"tool": {"name": "tool", "description": "test", "parameters": None}}
        self.assertIsNone(json_tool_call('{"name":"tool","x":1}', schemas))
        call = json_tool_call('{"name":"tool","arguments":{"x":1}}', schemas)
        self.assertIsNotNone(call)
        self.assertEqual(call.arguments, {"x": 1})


if __name__ == "__main__":
    unittest.main()
