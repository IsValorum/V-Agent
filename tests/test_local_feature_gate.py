"""Local engines inject skills/memory/history only when the model's tool protocol check passes."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'agent'))
sys.path.insert(0, str(ROOT))

import agent as agent_module


BASE = {'search': True, 'files': True, 'memory': True, 'skills': True, 'history': True}
BAD_TEMPLATE = "{% for m in messages %}{{ m.role }}: {{ m.content }}\n{% endfor %}"


class LocalFeatureGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='va-gate-')
        self.addCleanup(self.tmp.cleanup)
        self.bad = Path(self.tmp.name)
        (self.bad / 'chat_template.jinja').write_text(BAD_TEMPLATE, encoding='utf-8')

    def test_remote_engine_keeps_the_requested_extras(self):
        with mock.patch.object(agent_module, 'REMOTE_ENGINE', return_value=True):
            functions, learning, flags = agent_module.gate_local_features(BASE, True, 'advanced', self.bad)
        self.assertEqual(functions, BASE)
        self.assertTrue(learning)
        self.assertEqual(flags, {'skills': True, 'memory': True, 'history': True})

    def test_local_engine_without_tool_protocol_skips_extras(self):
        with mock.patch.object(agent_module, 'REMOTE_ENGINE', return_value=False):
            functions, learning, flags = agent_module.gate_local_features(BASE, True, 'advanced', self.bad)
        self.assertEqual(functions['memory'], False)
        self.assertEqual(functions['skills'], False)
        self.assertEqual(functions['history'], False)
        self.assertEqual(BASE['memory'], True)          # the request body's object is not mutated
        self.assertFalse(learning)
        self.assertEqual(flags, {'skills': False, 'memory': False, 'history': False})

    def test_local_engine_with_good_tool_template_keeps_extras(self):
        with mock.patch.object(agent_module, 'REMOTE_ENGINE', return_value=False):
            functions, learning, flags = agent_module.gate_local_features(
                BASE, True, 'advanced', ROOT / 'serve')
        self.assertEqual(functions, BASE)
        self.assertTrue(learning)
        self.assertEqual(flags, {'skills': True, 'memory': True, 'history': True})


if __name__ == "__main__":
    unittest.main()
