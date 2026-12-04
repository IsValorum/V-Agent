"""Starting Strata with a model added from a list finishes that model's preparation first.

A model downloaded or added from a list is only registered: its tokenizer (vocab.json) is extracted
before its first load. "Encender motor" started the server with that model's config directly, and the
server refused to start: "the model's tokenizer is missing ... run setup again".
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))

import agent as agent_mod  # noqa: E402
import model_import  # noqa: E402


class EngineStartPreparesModel(unittest.TestCase):
    def test_start_server_prepares_the_model_before_launching(self):
        order = []
        with mock.patch.object(model_import, 'prepare_local_model', side_effect=lambda cfg: order.append(('prepare', cfg))), \
                mock.patch.object(agent_mod.subprocess, 'Popen', side_effect=lambda *a, **k: order.append(('popen', a[0])) or mock.Mock()), \
                mock.patch('runtime_paths.log_for_append', return_value=mock.MagicMock()):
            agent_mod.start_server('C:/data/strata/strata-qwen4.json', lazy=True)
        self.assertEqual(order[0], ('prepare', 'C:/data/strata/strata-qwen4.json'))
        self.assertEqual(order[1][0], 'popen')

    def test_a_failed_preparation_does_not_start_the_server(self):
        with mock.patch.object(model_import, 'prepare_local_model', side_effect=ValueError('No se pudo preparar el tokenizador: x')), \
                mock.patch.object(agent_mod.subprocess, 'Popen') as popen:
            with self.assertRaises(ValueError):
                agent_mod.start_server('C:/data/strata/strata-qwen4.json', lazy=True)
        popen.assert_not_called()


if __name__ == '__main__':
    unittest.main()
