"""#25: a restored thinking block belongs to the conversation whose prefix produced its answer."""
import collections
import threading
import unittest

from serve.server import Service, _reasoning_scope


class ReasoningScopeTests(unittest.TestCase):
    def service(self):
        svc = Service.__new__(Service)
        svc.reasoning_memory = collections.OrderedDict()
        svc.reasoning_lock = threading.Lock()
        svc.embeddings = threading.local()
        return svc

    def test_only_the_matching_prefix_restores(self):
        svc = self.service()
        prefix = [{"role": "system", "content": "S"}, {"role": "user", "content": "Q"}]
        svc.embeddings.reasoning_scope = _reasoning_scope(prefix)
        svc.remember_reasoning("A", "R")

        same = prefix + [{"role": "assistant", "content": "A"}, {"role": "user", "content": "Q2"}]
        self.assertEqual(svc.restore_reasoning(same)[2]["reasoning_content"], "R")

        other = [{"role": "system", "content": "S"}, {"role": "user", "content": "Q other"},
                 {"role": "assistant", "content": "A"}]
        self.assertNotIn("reasoning_content", svc.restore_reasoning(other)[2])

    def test_reasoning_already_in_history_does_not_change_the_scope(self):
        plain = [{"role": "user", "content": "Q"}, {"role": "assistant", "content": "A"}]
        with_reasoning = [{**plain[0]}, {**plain[1], "reasoning_content": "old"}]
        self.assertEqual(_reasoning_scope(plain), _reasoning_scope(with_reasoning))

    def test_answer_without_a_prepared_scope_is_not_remembered(self):
        svc = self.service()
        svc.remember_reasoning("A", "R")
        self.assertEqual(len(svc.reasoning_memory), 0)


if __name__ == "__main__":
    unittest.main()
