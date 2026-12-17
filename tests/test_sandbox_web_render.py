"""pc__web_render keeps working in Sandbox by running the renderer inside MXC."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = ['agent', '.']
import pc_mcp
import render_check
import sandbox_exec
from access_policy import AccessPolicy


class SandboxWebRenderRouteTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name).resolve()
        self.page = self.root / 'index.html'
        self.page.write_text('<!doctype html><title>Old</title><script>document.title="ok"</script>', encoding='utf-8')
        self.policy = AccessPolicy(self.root)

    def test_sandbox_web_render_uses_the_isolated_renderer(self):
        report = {'ok': True, 'sandboxed': True, 'resumen': 'isolated runtime passed'}
        with patch.object(render_check, 'resumen_sandbox', return_value=report) as isolated, \
                patch.object(render_check, 'resumen') as host:
            output = pc_mcp.call('web_render', {'path': 'index.html', 'wait_ms': 800}, full_access=False,
                                 policy=self.policy)
        self.assertIn('isolated runtime passed', output)
        isolated.assert_called_once()
        self.assertEqual(Path(isolated.call_args.args[1]).resolve(), self.root)
        self.assertEqual(isolated.call_args.kwargs['espera_ms'], 800)
        host.assert_not_called()

    def test_fs_write_auto_check_also_uses_the_isolated_renderer(self):
        report = {'ok': True, 'sandboxed': True, 'resumen': 'isolated after write'}
        with patch.object(render_check, 'resumen_sandbox', return_value=report) as isolated, \
                patch.object(render_check, 'resumen') as host:
            output = pc_mcp.call('fs_write', {'path': 'page.html', 'content': '<!doctype html><h1>New</h1>'},
                                 full_access=False, policy=self.policy)
        self.assertIn('isolated after write', output)
        isolated.assert_called_once()
        self.assertEqual(Path(isolated.call_args.args[1]).resolve(), self.root)
        host.assert_not_called()


@unittest.skipUnless(sandbox_exec.status().get('available') and render_check.navegador(),
                     'MXC and a headless renderer are required')
class RealSandboxRenderTests(unittest.TestCase):
    def test_isolated_renderer_reports_a_runtime_error(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'broken.html'
            path.write_text('<!doctype html><title>Broken</title><script>document.title = missingValue.value</script>',
                            encoding='utf-8')
            report = render_check.resumen_sandbox(str(path), folder, espera_ms=800, diagnostics=True)
        self.assertTrue(report.get('sandboxed'))
        self.assertFalse(report.get('ok'))
        self.assertTrue(any('missingValue' in error for error in report.get('errores') or []), report)
        self.assertIn('sandbox: Windows process container', report.get('resumen', ''))

    def test_frozen_core_sources_and_python_are_resolved_for_the_worker(self):
        if not sandbox_exec._python_home():
            self.skipTest('No installed Python to run the isolated renderer worker')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'ok.html'
            path.write_text('<!doctype html><title>OK</title><script>document.title = "worked"</script>', encoding='utf-8')
            with patch.object(render_check, '__file__', r'C:\nonexistent\core\lib\render_check.py'), \
                    patch.object(sys, 'executable', r'C:\nonexistent\core\v-agent-core.exe'):
                report = render_check.resumen_sandbox(str(path), folder, espera_ms=600)
        self.assertTrue(report.get('sandboxed'), report)
        self.assertTrue(report.get('ok'), report)

    def test_core_spec_ships_the_worker_sources(self):
        spec = (Path(__file__).resolve().parents[1] / 'scripts' / 'core.spec').read_text(encoding='utf-8')
        for name in ('render_check.py', 'runtime_paths.py', 'verification_evidence.py'):
            self.assertIn(name, spec, name)


if __name__ == '__main__':
    unittest.main()
