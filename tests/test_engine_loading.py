"""Strata Rust lists a model before loading it: "ready" must mean really loaded (WinError 10061 otherwise)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path[:0] = ['agent', '.', 'tools']
import engine_manager


class RustReadinessTests(unittest.TestCase):
    def manager(self, kind):
        m = engine_manager.EngineManager.__new__(engine_manager.EngineManager)
        m.kind, m.llama_key, m.settings = kind, 'k', {}
        return m

    def test_rust_is_ready_only_after_it_says_loaded(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / 'llama-server.log'
            log.write_text('old session\nloaded Something-Else\n', encoding='utf-8')
            start = log.stat().st_size
            m = self.manager('rust')
            with log.open('a', encoding='utf-8') as out:
                out.write('listening on http://127.0.0.1:19383/\nloading model.gguf\n')
            self.assertFalse(m._ready(log, start))  # an earlier session's "loaded" does not count
            with log.open('a', encoding='utf-8') as out:
                out.write('chat template: Xml\nloaded Qwen3.8\n')
            self.assertTrue(m._ready(log, start))

    def test_failures_say_which_engine_and_what_the_engine_wrote(self):
        text = engine_manager.load_failure('Strata Rust', "Error: unsupported architecture 'gemma4' (supported: qwen3, qwen35moe)")
        self.assertIn('Strata Rust no pudo cargar el modelo', text)
        self.assertIn("unsupported architecture 'gemma4'", text)
        self.assertTrue(engine_manager.load_failure('Strata Rust', 'boom').startswith('Strata Rust no pudo cargar'))

    def test_rust_gets_the_private_key(self):
        self.assertEqual(self.manager('rust').headers().get('Authorization'), 'Bearer k')
        source = Path('agent/engine_manager.py').read_text(encoding='utf-8')
        self.assertIn("'STRATA_API_KEY':self.llama_key", source)


class LiveNumbersTests(unittest.TestCase):
    def test_a_provider_gets_its_own_counts_and_the_received_output_speed_only(self):
        t = engine_manager.measured_timings({'prompt_tokens': 1200, 'completion_tokens': 101,
                                             'prompt_tokens_details': {'cached_tokens': 1000}}, 0, 0.5, 2.5)
        self.assertEqual((t['predicted_per_second'], t['cache_n'], t['prompt_n']), (50.0, 1000, 200))
        # The wait before the first token is network + queue + reading: not reported as a reading speed.
        self.assertNotIn('prompt_per_second', t)


class LoadFailureTests(unittest.TestCase):
    def test_the_engine_s_own_lines_are_shown(self):
        log = '\n'.join(['0.00.90 I srv init',
                         "0.01.06 E llama_model_load: error loading model: check_tensor_dims: tensor 'token_embd.weight' has wrong shape",
                         '0.01.07 E failed to load model', ''])
        text = engine_manager.load_failure('llama.cpp', log)
        self.assertIn("tensor 'token_embd.weight' has wrong shape", text)
        self.assertIn('llama.cpp no pudo cargar el modelo', text)
        # No diagnosis of V-Agent's: the engine's words, and only them.
        self.assertNotIn('Puede que el archivo esté incompleto', text)
        self.assertIn('out of memory', engine_manager.load_failure('llama.cpp', 'cudaMalloc failed: out of memory'))
        broke = engine_manager.load_failure('llama.cpp', '\n'.join(['0.1 I ok', '0.2 E llama: something broke', '']))
        self.assertIn('something broke', broke)

    def test_the_failure_quotes_this_start_and_not_the_previous_one(self):
        # Measured on 08-12: a --spec-type the build does not know died in 4 s and the message recited the
        # timings of the chat that ran minutes earlier, because the log is appended across starts.
        import runtime_paths
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / 'llama-server.log'
            log.write_text('0.1 I slot print_timing: total time = 56003 ms\n' * 60, encoding='utf-8')
            start = log.stat().st_size
            with log.open('a', encoding='utf-8') as out:
                out.write("0.2 E unknown argument: '--spec-type' value 'draft-que-no-existe'\n")
            tail = runtime_paths.log_tail(log, since=start)
            self.assertIn("draft-que-no-existe", tail)
            self.assertNotIn('print_timing', tail)
            self.assertEqual('', runtime_paths.log_tail(log, since=log.stat().st_size))  # nothing written yet
            source = Path('agent/engine_manager.py').read_text(encoding='utf-8')
            self.assertEqual(2, source.count('log_tail(log_path,since=start)'))  # llama/rust and Maya
            self.assertEqual(2, source.count('start=log_path.stat().st_size if log_path.exists() else 0'))


class PreferencesAcrossEnginesTests(unittest.TestCase):
    def test_the_same_file_keeps_its_settings_under_another_engine(self):
        import json, model_preferences
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'prefs.json'
            path.write_text(json.dumps({'llama--local-abc': {'effort': 'none', 'context': 8192, 'kv': 'q8_0',
                                                             'sampling': {'temperature': 0.3}}}), encoding='utf-8')
            prefs = model_preferences.ModelPreferences(path)
            base = {'sampling': {'temperature': 0.7}, 'effort': 'think', 'rounds': 10}
            inherited = prefs.get('rust--local-abc', base)
            self.assertEqual((inherited['effort'], inherited['context'], inherited['sampling']['temperature']), ('none', 8192, 0.3))
            self.assertNotIn('kv', inherited)  # engine-specific: not carried over
            self.assertEqual(prefs.get('rust--local-other', base)['effort'], 'think')


if __name__ == '__main__':
    unittest.main()
