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

    def test_turn_timings_match_rendimiento_and_yield_to_newer_requests(self):
        import agent
        agent.record_turn_timings('m1', [
            {'prompt_n': 1000, 'prompt_ms': 5000, 'predicted_n': 300, 'predicted_ms': 10000,
             'predicted_per_second': 30.0, 'prompt_per_second': 200.0},
            {'prompt_n': 500, 'prompt_ms': 5000, 'predicted_n': 100, 'predicted_ms': 2000,
             'predicted_per_second': 50.0, 'prompt_per_second': 100.0},
        ])
        out = {'loaded': True, 'model': 'm1', 'live': {'state': 'idle'}, 'last': {'decode': 50.0, 'prefill': 100.0}}
        agent.apply_turn_last_metrics(out)
        self.assertEqual(out['last']['decode'], 33.3)
        self.assertEqual(out['last']['prefill'], 150.0)
        # If a newer request outside the chat runs (different last round rates), Rendimiento yields to it.
        other = {'loaded': True, 'model': 'm1', 'live': {'state': 'idle'}, 'last': {'decode': 88.0, 'prefill': 210.0}}
        agent.apply_turn_last_metrics(other)
        self.assertEqual(other['last']['decode'], 88.0)

    def test_maya_and_api_live_metrics_report_engine_rates(self):
        import time
        from unittest.mock import patch
        m = engine_manager.EngineManager.__new__(engine_manager.EngineManager)
        m.kind, m.loaded, m.process, m.llama_key, m.settings = 'maya', 'm-maya', object(), 'k', {}
        with patch.object(m, '_engine_json', return_value={'requests': [{'decode_tok_s': 41.2, 'prefill_tok_s': 185.0, 'prompt_tokens': 250, 'prompt_ms': 1350, 'output_tokens': 80, 'decode_ms': 1940}]}):
            pkt = m._with_maya_timings({'usage': {'prompt_tokens': 250, 'completion_tokens': 80}}, None, 0, 1.0)
        self.assertIn(b'"predicted_per_second": 41.2', pkt)
        self.assertEqual(m.last_timing['prompt_per_second'], 185.0)

        api = engine_manager.EngineManager.__new__(engine_manager.EngineManager)
        api.kind, api.loaded, api.online, api.live, api.live_reading = 'api', 'api--x', True, True, False
        api.settings, api.remote_models, api.last_usage, api.last_timing = {'api': {}}, [], {}, {}
        api._live_first = time.monotonic() - 1.0
        api.live_usage = {'prompt_tokens': 100, 'completion_tokens': 21}
        res = api.metrics()
        self.assertGreater(res['live']['tok_s'], 15.0)

    def test_hardware_stats_snapshot_nvml_updates_fast(self):
        from unittest.mock import patch
        import hardware_stats
        import nvml
        with patch.object(nvml, 'sample', return_value={'name': 'RTX', 'util': 77.0, 'vram_mib': 4000, 'vram_total_mib': 8192, 'temp': 60.0, 'power': 120.0}):
            with hardware_stats._lock:
                hardware_stats._nvml_supported = True
                hardware_stats._gpu_at = 0.0
            snap = hardware_stats.snapshot()
        self.assertEqual(snap['gpu']['util'], 77.0)

    def test_nvml_power_stays_populated_during_fast_sampling(self):
        import ctypes
        from unittest.mock import patch
        import nvml

        class FakeLib:
            def __init__(self):
                self.mj = 10000
            def nvmlDeviceGetTotalEnergyConsumption(self, handle, ref):
                ctypes.cast(ref, ctypes.POINTER(ctypes.c_ulonglong))[0] = self.mj
                return 0

        fake = FakeLib()
        handle = ctypes.c_void_p(42)
        nvml._energy.pop(42, None)
        nvml._power_cache.pop(42, None)
        with patch.object(nvml.time, 'monotonic', side_effect=[10.0, 10.45, 10.47, 10.49]):
            self.assertIsNone(nvml._power(fake, handle))
            fake.mj += 9000  # 9 J over 0.45 s = 20 W
            w1 = nvml._power(fake, handle)
            self.assertEqual(w1, 20.0)
            self.assertEqual(nvml._power(fake, handle), 20.0)
            self.assertEqual(nvml._power(fake, handle), 20.0)

    def test_strata_stale_hardware_does_not_overwrite_live_nvml(self):
        from unittest.mock import patch
        import agent
        fake_metrics = {
            'engine': {'model': 'm1', 'max_context': 8192},
            'live': {'state': 'generating', 'tok_s': 40.0},
            'requests': [], 'totals': {'requests': 0},
            'hardware': {'gpu_util': 5.0, 'gpu_mem_used': 1024 * 2**20, 'gpu_mem_total': 6141 * 2**20, 'gpu_temp': 40.0, 'gpu_power': 10.0},
        }
        live_nvml = {'ram': {'used_gib': 8.0, 'total_gib': 32.0}, 'disk': {'read_mbs': 0.0, 'write_mbs': 0.0},
                     'gpu': {'name': 'RTX', 'util': 88.0, 'vram_mib': 4800.0, 'vram_total_mib': 6141.0, 'temp': 67.0, 'power': 65.0}}
        with patch.object(agent, 'http_json', return_value=fake_metrics), \
             patch.object(agent.hardware_stats, 'snapshot', return_value=live_nvml):
            out = agent.stats()
        self.assertEqual(out['gpu']['util'], 88.0)
        self.assertEqual(out['gpu']['power'], 65.0)

    def test_rust_counter_rate_and_notify_stats(self):
        from unittest.mock import patch
        import agent
        m = engine_manager.EngineManager.__new__(engine_manager.EngineManager)
        m.kind, m.llama_key, m.settings = 'rust', 'k', {}
        m._live_first = 100.0
        with patch.object(engine_manager.time, 'monotonic', side_effect=[100.00, 100.05]):
            self.assertIsNone(m._counter_rate(1))
            rate = m._counter_rate(4)
        self.assertEqual(rate, 60.0)

        before = agent.STATS_SEQ
        agent.notify_stats()
        self.assertEqual(agent.STATS_SEQ, before + 1)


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
