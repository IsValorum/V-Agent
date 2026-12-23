"""The round notice appears only during the last tenth of the configured tool rounds."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))
import agent


class RoundReminderTests(unittest.TestCase):
    def test_notice_starts_in_the_last_tenth_and_scales_with_rounds(self):
        for rounds in (20, 37, 50, 100):
            with self.subTest(rounds=rounds):
                tail = max(1, rounds // 10)
                first = rounds - 1 - tail
                for rnd in range(rounds - 2):
                    note = agent.nota_presupuesto(rnd, rounds)
                    if rnd < first:
                        self.assertEqual(note, '', (rounds, rnd))
                    else:
                        self.assertIn('Round %d/%d' % (rnd + 1, rounds), note)
                        self.assertIn('Finish remaining work', note)
                # The penultimate round keeps the stronger, more specific notice.
                self.assertIn('Tool budget reached', agent.nota_presupuesto(rounds - 2, rounds))

    def test_default_rounds_do_not_warn_from_the_middle(self):
        self.assertEqual(agent.nota_presupuesto(26, 50), '')
        self.assertIn('Round 45/50', agent.nota_presupuesto(44, 50))

    def test_custom_rounds_move_the_notice_with_them(self):
        self.assertEqual(agent.nota_presupuesto(25, 100), '')
        self.assertIn('Round 90/100', agent.nota_presupuesto(89, 100))
        self.assertEqual(agent.nota_presupuesto(10, 20), '')
        self.assertIn('Round 18/20', agent.nota_presupuesto(17, 20))


if __name__ == '__main__':
    unittest.main()
