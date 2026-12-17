"""A request to load the already-current model still respects the model gate while another switch runs."""
import unittest
from unittest import mock

from serve import server as server_module
from serve.model_gate import ModelGate


class CurrentModelSwitchTests(unittest.TestCase):
    def service(self, current):
        svc = server_module.Service.__new__(server_module.Service)
        self.loaded = []
        target = {"id": "A", "current": True, "config": "a.json", "status": "loaded", "problem": None}
        svc.models = lambda: [target]
        svc.gate = ModelGate(lambda: current)
        svc.switch_wait_s = 0.05
        svc.load = lambda: self.loaded.append(svc.gate.users)
        svc._switch_to = lambda target: self.fail("the current model must not be switched again")
        return svc, target

    def test_current_model_load_takes_a_gate_lease(self):
        svc, target = self.service("A")
        with mock.patch.object(server_module.registry, "find", return_value=target), \
                mock.patch.object(server_module, "config_key", return_value="A"):
            result = svc.switch_model("A")
        self.assertEqual(self.loaded, [1])
        self.assertTrue(result["current"])

    def test_current_model_waits_for_another_switch(self):
        svc, target = self.service("A")
        svc.gate.switching = "B"
        with mock.patch.object(server_module.registry, "find", return_value=target), \
                mock.patch.object(server_module, "config_key", return_value="A"):
            with self.assertRaises(server_module.ModelBusy):
                svc.switch_model("A")
        self.assertEqual(self.loaded, [])


if __name__ == "__main__":
    unittest.main()
