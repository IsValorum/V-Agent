"""Third-party review of the uncommitted work: the three backend defects found in it.

Each test fails without its fix.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'agent'))


class TurnTimingsBindingTests(unittest.TestCase):
    """A client that disconnects while the SSE headers are being written used to leave ENGINE_LOCK held forever."""

    def test_turn_timings_is_bound_before_the_try(self):
        src = (ROOT / 'agent' / 'agent.py').read_text(encoding='utf-8')
        # This handler is the one that streams a reply: it is the only place that records the turn timings.
        marker = src.index('record_turn_timings(body.get("model"), turn_timings)')
        headers = src.rindex('self.send_response(200)', 0, marker)
        try_line = src.rindex('        try:\n', 0, headers)
        bound = src.rindex('turn_timings = []', 0, try_line)
        self.assertLess(bound, try_line, 'turn_timings must be bound before the try, not after the headers')
        self.assertNotIn('turn_timings = []', src[headers:src.index('notify_stats()', headers)],
                         'it must not be bound only after the headers were written')


class StartModelPolyTests(unittest.TestCase):
    """start_model used a name that only exists in engine_args: a vision section with elastic + gpu raised NameError."""

    def test_poly_is_defined_before_it_is_used(self):
        srv = (ROOT / 'serve' / 'server.py').read_text(encoding='utf-8')
        body = srv[srv.index('def start_model('):]
        use = body.index('not poly')
        self.assertGreater(body.rindex('poly = poly_engine(cfg)', 0, use), 0,
                           'poly must be defined in start_model before the vision check uses it')


class PartPathTests(unittest.TestCase):
    """A part's path may keep subfolders, but nothing may leave the download folder."""

    def test_traversal_and_absolute_paths_are_refused(self):
        import model_hub
        for bad in ({'name': '../../x.gguf'}, {'name': 'a/../../x.gguf'}, {'name': '/etc/passwd'},
                    {'name': 'C:/x.gguf'}, {'name': 'a//b.gguf'}, {'name': '..\\x.gguf'},
                    {'name': ''}, {'save_as': '../x.gguf', 'name': 'y.gguf'}):
            with self.assertRaises(ValueError, msg=f'{bad!r} must be refused'):
                model_hub._part_relpath(bad)

    def test_subfolders_are_kept(self):
        import model_hub
        self.assertEqual(model_hub._part_relpath({'name': 'carpeta/modelo-00001-of-00002.gguf'}),
                         Path('carpeta/modelo-00001-of-00002.gguf'))

    def test_both_download_sites_use_the_guard(self):
        src = (ROOT / 'agent' / 'model_hub.py').read_text(encoding='utf-8')
        self.assertNotIn("target_dir / Path(str(part.get('save_as') or part['name'])", src,
                         'the download sites must go through _part_relpath')
        self.assertEqual(src.count('final = target_dir / _part_relpath(part)'), 2)


class SecondReviewFixesTests(unittest.TestCase):
    """Defects caught in the second manual pass: each test fails without its fix."""

    def test_engine_manager_stop_clears_cached_slot_ctx(self):
        import engine_manager
        mgr = object.__new__(engine_manager.EngineManager)
        mgr.process = None
        mgr.loaded = 'llama--local-a'
        mgr.loaded_context = 16384
        mgr._slot_ctx = 32768
        mgr.live = True
        mgr.online = True
        mgr.last_usage = {'prompt_tokens': 10}
        mgr.stop()
        self.assertIsNone(mgr._slot_ctx)
        self.assertIsNone(mgr.loaded_context)

    def test_single_shard_download_populates_missing_when_sibling_absent(self):
        import tempfile
        import model_hub
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dl = model_hub.Downloads(register=lambda path, job: 'registered-id')
            dl.folder = lambda: root
            target = dl._target_dir('org/repo')
            target.mkdir(parents=True, exist_ok=True)
            part1 = target / 'm-00001-of-00002.gguf'
            part1.write_bytes(b'1234')
            job = {
                'id': 'j1', 'repo': 'org/repo', 'name': 'm-00001-of-00002.gguf',
                'parts': [{'name': 'm-00001-of-00002.gguf', 'size': 4, 'save_as': 'm-00001-of-00002.gguf'}],
                'sibling_parts': ['m-00001-of-00002.gguf', 'm-00002-of-00002.gguf'],
                'sibling_sizes': [4, 4],
                'state': 'queued', 'missing': [], 'files': [], 'path': '', 'model': None,
                'mmproj': False, 'auxiliary': False,
            }
            dl.jobs['j1'] = job
            dl.queue.append('j1')
            dl._download = lambda j: [part1]
            dl._run()
            self.assertEqual(job['state'], 'done')
            self.assertIsNone(job['model'])
            self.assertEqual(job['missing'], [2])

    def test_mark_local_ignores_traversal_paths(self):
        import tempfile
        import model_hub
        with tempfile.TemporaryDirectory() as tmp:
            info = {
                'files': [{'parts': [{'name': '../../escape.gguf', 'size': 10}]}],
                'tree': [{'path': '../escape.gguf', 'size': 10}],
            }
            model_hub.mark_local(info, tmp)
            self.assertFalse(info['files'][0]['parts'][0]['present'])
            self.assertFalse(info['tree'][0]['present'])

    def test_hardware_stats_disk_counter_reset_clears_prev(self):
        import types
        import hardware_stats
        old_disk, old_prev = hardware_stats._disk, hardware_stats._disk_prev
        old_io = hardware_stats.psutil.disk_io_counters
        old_nvml = hardware_stats._nvml_supported
        old_gpu_at = hardware_stats._gpu_at
        try:
            hardware_stats._nvml_supported = False
            hardware_stats._gpu_at = hardware_stats.time.monotonic()
            hardware_stats._disk = (1.0, 1000, 1000)
            hardware_stats._disk_prev = (0.5, 500, 500)
            hardware_stats.psutil.disk_io_counters = lambda: types.SimpleNamespace(read_bytes=100, write_bytes=100)
            hardware_stats.snapshot()
            self.assertIsNone(hardware_stats._disk_prev)
            self.assertEqual(hardware_stats._disk[1:], (100, 100))
        finally:
            hardware_stats._disk, hardware_stats._disk_prev = old_disk, old_prev
            hardware_stats.psutil.disk_io_counters = old_io
            hardware_stats._nvml_supported = old_nvml
            hardware_stats._gpu_at = old_gpu_at

    def test_strata_compaction_forwards_context_limit_and_kept_messages(self):
        src = (ROOT / 'agent' / 'desktop_runtime.py').read_text(encoding='utf-8')
        self.assertIn(
            'a.compact_local_context(model_id,msgs,instructions,context_limit=ctx_limit,kept_messages=kept_messages)',
            src,
        )


if __name__ == '__main__':
    unittest.main()
