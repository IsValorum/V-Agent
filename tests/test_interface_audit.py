"""Interface faults found in the 2026-11-12 visual audit: each one stays fixed."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ui_sources import ui_source  # noqa: E402

if 'STRATA_AGENT_DATA' not in os.environ:
    import atexit
    os.environ['STRATA_AGENT_DATA'] = tempfile.mkdtemp(prefix='va-test-')
    atexit.register(shutil.rmtree, os.environ['STRATA_AGENT_DATA'], True)
sys.path[:0] = ['agent', '.', 'tools']
UI = Path('agent/ui')

def _joined_css(folder):
    """A stylesheet kept as numbered parts, joined in the order the build publishes them."""
    return '\n'.join(part.read_text(encoding='utf-8').rstrip('\n') for part in sorted(folder.glob('*.css'))) + '\n'



def node(script):
    # Through stdin: the translation catalogue is too long for a Windows command line.
    return subprocess.run(['node', '-'], input=script, capture_output=True, text=True, encoding='utf-8', timeout=30).stdout.strip()


class DateNoteTests(unittest.TestCase):
    def test_the_date_note_never_ends_up_in_a_written_file(self):
        import agent, pc_mcp
        self.assertIn('not part of the user', agent.date_line())
        for text in ('hola\n\n' + agent.date_line(), 'hola\n\n[Fecha y hora actual: 2026-11-11 20:00 (miércoles)]'):
            self.assertEqual(pc_mcp.DATE_NOTE.sub('', text), 'hola')
        quoted = 'un texto que cita [Fecha y hora actual: 2026-11-11 20:00 (lunes)] en medio\n'
        self.assertEqual(pc_mcp.DATE_NOTE.sub('', quoted), quoted)


class DefaultToolsTests(unittest.TestCase):
    def test_a_fresh_install_starts_in_standard_with_its_tools(self):
        source = ui_source('startup.js')
        defaults = re.search(r'const DEF_FUNCS = (\{[^}]+\})', source)[1]
        values = dict(re.findall(r'(\w+):\s*(true|false)', defaults))
        for key in ('files', 'search', 'visit', 'shell', 'console', 'browser', 'web'):
            self.assertEqual(values[key], 'true', key)
        for key in ('admin', 'computer', 'memory', 'skills', 'history'):
            self.assertEqual(values[key], 'false', key)


class WindowsNameTests(unittest.TestCase):
    def test_windows_11_is_not_shown_as_windows_10(self):
        source = Path('agent/hardware_stats.py').read_text(encoding='utf-8')
        self.assertIn("int(build) >= 22000", source)


@unittest.skipUnless(shutil.which('node'), 'Node.js required')
class FormattingTests(unittest.TestCase):
    def test_parameter_counts_use_billions(self):
        source = ui_source('models.js')
        count = re.search(r'const count=(n=>\{.*?\};)', source)[1]
        out = node('const count=' + count + 'console.log([9197e6,35.6e9,5.7e6,664].map(count).join("|"))')
        self.assertEqual(out, '9.2 B|36 B|5.7 M|664')

    def test_core_texts_are_translated_part_by_part(self):
        source = ui_source('shell.js')
        parts = re.search(r'(function uiParts\(text\)\{.*?\n\})', source, re.S)[1]
        catalog = json.loads((UI / 'locales.json').read_text(encoding='utf-8'))
        script = ('const C=' + json.dumps(catalog, ensure_ascii=False) + ';const uiText=t=>(C[t]||{}).en||t;' + parts +
                  'console.log(uiParts("RTX 4050 · driver 621.01 · necesita el controlador NVIDIA 581.42 o posterior · llama.cpp CUDA recomendado"))')
        self.assertEqual(node(script), 'RTX 4050 · driver 621.01 · needs NVIDIA driver 581.42 or newer · llama.cpp CUDA recommended')

    def test_every_engine_recommendation_phrase_is_translated(self):
        import engine_recommendations
        catalog = json.loads((UI / 'locales.json').read_text(encoding='utf-8'))
        result = engine_recommendations.recommend({}, {})
        texts = [row['reason'] for row in result['engines']] + [result['summary']]
        for text in texts:
            for part in text.split(' · '):
                key = re.sub(r'\d+(?:[.,]\d+)?', '{n}', part)
                self.assertTrue(part in catalog or key in catalog, part)


class LayoutTests(unittest.TestCase):
    def test_browser_never_squeezes_the_chat_below_a_usable_width(self):
        tools = ui_source('tools.js')
        css = _joined_css(UI / 'styles/panels')
        self.assertIn('const CHAT_MIN=520', tools)
        self.assertIn("classList.toggle('browser-overlay'", tools)
        self.assertIn('body.browser-open.browser-overlay #chatwrap{margin-inline-end:0;}', css)

    def test_controls_without_a_size_follow_the_panel_scale(self):
        css = _joined_css(UI / 'styles/base')
        self.assertIn(':where(.settings-page,section.fw,dialog,#updateStack) :is(button:not(.icon-btn),select,input,textarea) { font-size:11px; }', css)


class ModelPanelTests(unittest.TestCase):
    def test_the_panel_has_one_card_and_the_old_footer_is_hidden(self):
        panel = ui_source('model-panel.js')
        marked = panel.index("base.classList.add('model-footer-static')")
        self.assertGreater(panel.index('simplifyModelPanel();', marked), marked)  # after the footer exists
        self.assertIn("setModelSection()", ui_source('controls.js'))  # one panel, no tabs to choose

    def test_switching_engine_keeps_the_same_model_file(self):
        controls = ui_source('model-controls.js')
        self.assertIn("models.find(m=>path&&String(m.path||'').toLowerCase()===path)", controls)

    def test_apply_appears_only_for_a_changed_loaded_model(self):
        # One reload action for the whole window: the per-section button is hidden and the banner
        # under the title decides when there is something to apply.
        composer = ui_source('composer.js')
        self.assertIn("$('#ctxApply').hidden=true;", composer)
        controls = ui_source('model-controls.js')
        self.assertIn('function modelHasPendingReload', controls)
        self.assertIn("modelReloadBanner", controls)
        self.assertIn("engineOptionsReloadBanner", controls)

    def test_reading_from_cache_is_said_not_hidden(self):
        chat = ui_source('chat.js')
        self.assertIn('prefillCached', chat)
        self.assertIn("uiText('desde caché')", chat)


class StateConsistencyTests(unittest.TestCase):
    def test_settings_changes_keep_the_composer_switches_in_step(self):
        startup = ui_source('startup.js')
        self.assertIn("document.getElementById('searchToggle')?.setAttribute('aria-pressed', String(!!effectiveFunc('search')&&!!effectiveFunc('visit')));", startup)

    def test_a_stopped_reply_keeps_its_last_measure(self):
        self.assertIn('const finalUsage=lastUsage||', ui_source('composer.js'))

    def test_api_mode_hides_the_local_context_block(self):
        self.assertIn("$('#contextBlock').hidden=remote", ui_source('engine-controls.js'))
        # The draft and vision sections sit under the context in the same panel, so they hide with it.
        self.assertIn('#contextBlock,#draftSection,#visionSettings){display:none!important;}', _joined_css(UI / 'styles/panels'))

    def test_a_refused_engine_change_resets_the_selector(self):
        engine = ui_source('engine-controls.js')
        self.assertIn("$('#engineKind').value=activeEngine", engine)
        self.assertIn('Expulsa el modelo actual antes de cambiar de motor.', engine)

    def test_no_memory_exceeds_warning_is_rendered(self):
        source = ui_source('load-settings.js')
        self.assertNotIn('memoryWarning', source)
        self.assertNotIn('contextMemoryWarning', source)
        self.assertNotIn('Supera la memoria combinada', source)
        self.assertNotIn('Supera la memoria libre', ui_source('model-controls.js'))

    def test_kv_selector_stays_visible_with_context_controls(self):
        model_panel = ui_source('model-panel.js')
        self.assertIn("load.append(context,$('#draftSettings'));", model_panel)
        # One panel: the draft (every engine's) and the vision right under the context; the engine's load
        # settings and the template in the engine's window (arrangeLoadPane).
        self.assertIn("for(const id of ['modelDraftSettings','draftSettings','mayaDraftSettings'])", model_panel)
        self.assertIn("if(context){if(context.nextElementSibling!==draft)context.after(draft);if(vision&&draft.nextElementSibling!==vision)draft.after(vision);}", model_panel)
        self.assertIn("engineWindow.insertBefore(loadSettings,status)", model_panel)

    def test_context_compaction_works_in_local_and_api_modes(self):
        model_panel = ui_source('model-panel.js')
        engine = ui_source('engine-controls.js')
        composer = ui_source('composer.js')
        runtime = Path('agent/desktop_runtime.py').read_text(encoding='utf-8')
        self.assertIn("contextCompactBox", model_panel)
        self.assertNotIn("compactBox.hidden=true;", model_panel)
        self.assertIn("$('#contextCompactBox').hidden=false;", engine)
        self.assertIn("if(compactBox)compactBox.hidden=false;", composer)
        self.assertIn("a.compact_local_context(model_id,msgs,instructions", runtime)

    def test_api_connection_errors_are_plain_words(self):
        self.assertIn("'No se pudo conectar con '", Path('agent/desktop_runtime.py').read_text(encoding='utf-8'))

    def test_context_usage_meter_is_not_hidden(self):
        panels = _joined_css(UI / 'styles/panels')
        engine = ui_source('engine-controls.js')
        self.assertNotIn('.context-block #contextUsage', panels)
        self.assertIn("$('#remoteModelInfo .remote-context-stats')?.after(usage);", engine)

    def test_model_facing_prompts_and_tool_errors_stay_in_english(self):
        agent_src = Path('agent/agent.py').read_text(encoding='utf-8')
        chat_src = ui_source('chat.js')
        composer_src = ui_source('composer.js')
        codec_src = Path('agent/conversation_codec.py').read_text(encoding='utf-8')
        pc_mcp = Path('agent/pc_mcp.py').read_text(encoding='utf-8')
        web_mcp = Path('web_mcp/buscador_mcp.py').read_text(encoding='utf-8')
        self.assertIn('Conversation history to compress:', agent_src)
        self.assertIn('Continue from the recovered draft.', chat_src)
        self.assertIn('Compressed prior context', composer_src)
        self.assertIn('Compressed prior context', codec_src)
        self.assertIn('NOT APPLIED (%s): old_text was not found', pc_mcp)
        self.assertIn('Only public internet pages are allowed.', web_mcp)

    def test_memory_breakdown_lives_collapsed_inside_context_block(self):
        load_js = ui_source('load-settings.js')
        panel_js = ui_source('model-panel.js')
        locales = (UI / 'locales.json').read_text(encoding='utf-8')
        self.assertNotIn('memoryWarning', load_js)
        self.assertIn("document.getElementById('contextBlock')", load_js)
        self.assertIn('memory.open=false', load_js)
        self.assertIn('Desglose de memoria', load_js)
        self.assertIn('Desglose de memoria', locales)
        self.assertIn("if(block&&!block.contains(estimate))", panel_js)

    def test_browser_fullscreen_deco_label_and_search_tooltip(self):
        html = (UI / 'v-agent.html').read_text(encoding='utf-8')
        tools_js = ui_source('tools.js')
        panels = _joined_css(UI / 'styles/panels')
        palette = ui_source('palette.js')
        shell = ui_source('shell.js')
        locales = (UI / 'locales.json').read_text(encoding='utf-8')
        self.assertIn('id="browserDockFullscreen"', html)
        self.assertIn("document.body.classList.toggle('browser-fullscreen',fullscreen);", tools_js)
        self.assertIn('body.browser-open.browser-fullscreen #browserDock', panels)
        self.assertIn('Pantalla completa', locales)
        self.assertIn('<option value="deco">Art Déco</option>', palette)
        self.assertNotIn('líneas dobles', palette)
        self.assertNotIn('double lines', locales)
        self.assertIn("'Búsqueda web activada':'Búsqueda web desactivada'),{compact:true,center:true}", shell)
        self.assertIn('#agentModeTooltip[data-compact=true]', panels)

    def test_every_help_card_entry_has_all_translations(self):
        events = ui_source('events.js')
        locales = json.loads((UI / 'locales.json').read_text(encoding='utf-8'))
        import re
        block = re.search(r'const HELP=\{([\s\S]*?)\};', events).group(1)
        pairs = re.findall(r":\['((?:\\.|[^'])*)','((?:\\.|[^'])*)'\]", block)
        self.assertGreater(len(pairs), 60)
        for raw_title, raw_body in pairs:
            for item in (raw_title, raw_body):
                text = item.replace("\\'", "'")
                self.assertIn(text, locales, f'Missing locale entry for HELP string: {text!r}')
                for lang in ('en', 'pt', 'fr', 'de'):
                    self.assertTrue(locales[text].get(lang), f'Missing {lang} translation for HELP string: {text!r}')
        self.assertIn("$('#helpTitle').textContent=uiText(title);$('#helpText').textContent=uiText(text);", events)


if __name__ == '__main__':
    unittest.main()
