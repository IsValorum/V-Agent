"""What an engine offers shows up by itself: the discovery must not hide options by accident."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))

import engine_options  # noqa: E402

HELP = """\
  --ple-direct           opt-in: read a qwen4exp PLE n-gram table's rows straight from disk
  --loop-passes N        Qwen4: override loop pass count T
  --pin-dir DIR          --serve: directory for named <name>.bin prefix pins
  --stage-ring 0|1       a batch's staged experts go through the staging buffer's two halves
  --draft-head-q4        opt-in 4-bit (Q4_0) draft LM head copy for qwen4exp
  --mtmd-batch-max-tokens N   maximum number of image tokens per batch
  --api-key KEY          API key to use for authentication
  --agent, --no-agent    whether to enable CORS proxy and all built-in tools - do not enable in
                         untrusted environments (default: disabled)
  --alpha, --beta N      two flags on one line
  --keep 8               how many tokens to keep
"""


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.found = {opt['flag']: opt for opt in engine_options.discover_extra_options('strata', HELP)}

    def test_an_option_hidden_by_a_reserved_word_inside_another_is_offered(self):
        # "direct" holds "dir" and "passes" holds "sse": a word that is not a whole word must not hide a flag
        self.assertIn('--ple-direct', self.found)
        self.assertIn('--loop-passes', self.found)

    def test_a_directory_flag_and_a_secret_are_still_refused(self):
        self.assertNotIn('--pin-dir', self.found, 'a whole "dir" word is a path')
        self.assertNotIn('--api-key', self.found)

    def test_a_flag_whose_own_help_says_not_to_enable_it_is_refused(self):
        self.assertNotIn('--agent', self.found)
        self.assertNotIn('--no-agent', self.found)

    def test_a_value_written_bare_is_a_list(self):
        self.assertEqual(self.found['--stage-ring']['choices'], ['0', '1'])

    def test_a_count_of_tokens_is_not_a_secret(self):
        self.assertIn('--mtmd-batch-max-tokens', self.found)
        self.assertEqual(self.found['--mtmd-batch-max-tokens']['kind'], 'int')

    def test_every_flag_of_a_line_with_several_is_considered(self):
        self.assertIn('--alpha', self.found)
        self.assertIn('--beta', self.found)

    def test_a_number_written_bare_is_a_number(self):
        self.assertEqual(self.found['--keep']['kind'], 'int')


if __name__ == '__main__':
    unittest.main()
