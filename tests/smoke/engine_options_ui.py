"""The engine's "Advanced settings" in the interface, for llama.cpp, Strata and Strata Rust.

    .venv\\Scripts\\python tests\\smoke\\engine_options_ui.py --model small.gguf

In the bundled headless browser: the engine card's "Advanced settings" button opens the engine options
under the card (as it does for Project Maya); every option of the installed engine is shown; a change
is saved in the core's model preferences and an invalid value is marked; the texts follow the
interface language; screenshots in the dark and light themes go to build/engine-options-ui/.
"""
import argparse
import asyncio
import base64
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from headless import ROOT, Browser  # noqa: E402
from isolated_core import IsolatedCore  # noqa: E402

OUT = ROOT / 'build' / 'engine-options-ui'
OPEN = """const w=ms=>new Promise(r=>setTimeout(r,ms));const $=id=>document.getElementById(id);
if(!window.VALWindows?.isOpen('model'))$('modelBtn').click();await w(1200);
const button=$('mayaQuickAdvanced');if(!button||button.hidden)return {error:'no Advanced settings button'};
// The options live in their own floating window beside the model window.
if(!window.VALWindows?.isOpen('engineOptions'))button.click();
await w(600);
const win=$('engineOptionsWindow');
const box=$('engineOptions');
for(let k=0;k<40&&!document.querySelector('#engineOptionsBody .engine-option');k++)await w(250);
const rect=box.getBoundingClientRect(),modelWin=$('controls-model').getBoundingClientRect();
return {visible:!!box.offsetParent&&rect.height>40,rows:document.querySelectorAll('#engineOptionsBody .engine-option').length,
  groups:[...document.querySelectorAll('#engineOptionsBody h5')].map(h=>h.textContent),title:$('engineOptionsTitle').textContent,
  first:document.querySelector('#engineOptionsBody .engine-option label')?.textContent,
  floating:!!win&&!win.hidden&&rect.height>40, beside_model:rect.left>=modelWin.right-1,
  expanded:button.getAttribute('aria-expanded'),button:button.textContent.trim()};"""


async def run(core, model):
    rows = []

    def check(name, ok, detail=''):
        rows.append(ok)
        print(f"  {'OK  ' if ok else 'FAIL'} {name}" + (f' — {str(detail)[:220]}' if detail else ''), flush=True)

    OUT.mkdir(parents=True, exist_ok=True)
    async with Browser(1280, 900) as browser:
        async def shot(name):
            data = await browser.call('Page.captureScreenshot', {'format': 'png'})
            (OUT / f'{name}.png').write_bytes(base64.b64decode(data['data']))

        await browser.open(core.base + '/')
        await browser.run("""const w=ms=>new Promise(r=>setTimeout(r,ms));document.getElementById('modelBtn').click();await w(900);
            document.getElementById('modelChooser').click();await w(400);
            document.querySelector('#modelResults .model-option')?.click();await w(500);""")
        state = await browser.run(OPEN)
        check('the engine card has "Advanced settings" for llama.cpp and it opens the options window beside the model',
              state.get('rows', 0) > 20 and state.get('visible') and state.get('floating') and state.get('beside_model')
              and state.get('expanded') == 'true', state)
        await shot('es-dark')
        # A change is saved; an invalid value is marked and not saved.
        result = await browser.run("""const w=ms=>new Promise(r=>setTimeout(r,ms));const $=id=>document.getElementById(id);
            const fa=$('engopt_flash_attn');fa.value='on';fa.dispatchEvent(new Event('change',{bubbles:true}));
            const t=$('engopt_threads');t.value='6';t.dispatchEvent(new Event('change',{bubbles:true}));
            const bad=$('engopt_main_gpu');bad.value='abc';bad.dispatchEvent(new Event('change',{bubbles:true}));
            await w(1500);const still=$('engopt_main_gpu');
            return {invalid:still.getAttribute('aria-invalid'),same_element:still===bad,typed:still.value,status:$('engineOptionsStatus').textContent,count:$('engineOptionsCount').textContent};""")
        saved = (core.get('/api/models').get('models') or [{}])
        prefs = next((m.get('preferences') or {} for m in saved if m.get('id') == model), {})
        check('a change reaches the core and an invalid value is marked, not saved',
              (prefs.get('engine') or {}) == {'flash_attn': 'on', 'threads': 6} and result['invalid'] == 'true' and result['same_element']
              and result['typed'] == 'abc' and 'abc' not in json.dumps(prefs) and 'GPU' in result['status'], [prefs.get('engine'), result])
        # Reload: the saved values are shown again.
        await browser.call('Page.reload', {})
        await asyncio.sleep(4)
        state = await browser.run(OPEN + "")
        values = await browser.run("return {fa:document.getElementById('engopt_flash_attn').value,threads:document.getElementById('engopt_threads').value};")
        check('after reloading, the saved values are shown', values == {'fa': 'on', 'threads': '6'}, values)
        # The profile bar: one pill for Automatic / Custom (same look in every engine), saved
        # profiles as chips with their own menu, and "Save changes" only for a saved profile.
        # Back to Automatic first: the checks above already changed options, which moves the bar to Custom.
        await browser.run("document.querySelector('#engineProfileBar [data-profile-mode=\"auto\"]').click();")
        await asyncio.sleep(1)
        profile = await browser.run("""const $=id=>document.getElementById(id);
            const bar=$('engineProfileBar');
            return {bar:!!bar,mode:[...document.querySelectorAll('#engineProfileBar [data-profile-mode]')].map(b=>({text:b.textContent.trim(),pressed:b.getAttribute('aria-pressed')})),
              pill:!!bar?.querySelector(':scope>.engine-profile-mode .seg-pill'),hint:$('engineProfileHint')?.textContent||'',
              save:$('engineProfileSaveAs')?.textContent||'',saveDisabled:!!$('engineProfileSaveAs')?.disabled,
              update:!!$('engineProfileUpdate')&&!$('engineProfileUpdate').hidden,
              chips:document.querySelectorAll('.engine-profile-chip').length};""")
        check('the profile bar shows the Automatic / Custom pill with a hint and "Save as profile" (disabled while Automatic)',
              profile['bar'] and [item['text'] for item in profile['mode']] == ['Automático', 'Personalizado']
              and profile['mode'][0]['pressed'] == 'true' and profile['pill'] and profile['hint']
              and profile['save'] == 'Guardar como perfil' and profile['saveDisabled'] and not profile['update'], profile)
        # Dragging from the active option to the other one selects it (the pill follows the pointer).
        await browser.run("""window.__dragDone=null;(async()=>{const w=ms=>new Promise(r=>setTimeout(r,ms));
            const group=document.querySelector('.engine-profile-mode');
            const buttons=[...group.querySelectorAll(':scope>button')];
            const start=buttons[0],target=buttons[1];
            const a=start.getBoundingClientRect(),b=target.getBoundingClientRect();
            start.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,cancelable:true,pointerId:5,button:0,buttons:1,clientX:a.left+a.width/2,clientY:a.top+a.height/2}));
            await w(25);
            target.dispatchEvent(new PointerEvent('pointermove',{bubbles:true,cancelable:true,pointerId:5,button:0,buttons:1,clientX:b.left+b.width/2,clientY:b.top+b.height/2}));
            await w(25);
            const dragging=group.classList.contains('seg-dragging');
            target.dispatchEvent(new PointerEvent('pointerup',{bubbles:true,cancelable:true,pointerId:5,button:0,buttons:0,clientX:b.left+b.width/2,clientY:b.top+b.height/2}));
            await w(700);
            window.__dragDone={dragging,pressed:[...group.querySelectorAll(':scope>button')].map(x=>x.getAttribute('aria-pressed')),
              hint:document.getElementById('engineProfileHint')?.textContent||''};})();true;""")
        for _ in range(30):
            dragged = await browser.run('return window.__dragDone')
            if dragged:
                break
            await asyncio.sleep(0.2)
        check('dragging across the profile pill selects the option under the pointer',
              dragged['dragging'] and dragged['pressed'] == ['false', 'true'] and 'Auto' in dragged['hint'], dragged)
        # Applying an engine closes the engine window once it has been applied.
        await browser.run("""window.__applyDone=null;(async()=>{const w=ms=>new Promise(r=>setTimeout(r,ms));const $=id=>document.getElementById(id);
            if(!window.VALWindows?.isOpen('engineConfig'))$('engineQuickSettings')?.click();
            await w(900);
            const openBefore=!!($('engineConfigWindow')&&!$('engineConfigWindow').hidden);
            const variant=$('llamaVariant');variant.value=variant.value==='cpu'?'vulkan':'cpu';variant.onchange?.();
            await w(300);$('applyEngine')?.click();await w(4000);
            window.__applyDone={openBefore,openAfter:!!($('engineConfigWindow')&&!$('engineConfigWindow').hidden)};})();true;""")
        for _ in range(40):
            applied = await browser.run('return window.__applyDone')
            if applied:
                break
            await asyncio.sleep(0.25)
        check('applying an engine closes the engine window once it is applied',
              applied['openBefore'] and not applied['openAfter'], applied)
        # Languages.
        # The window title is "llama.cpp · <translated "Opciones de {}" with the engine name>".
        for lang, expect in (('en', 'llama.cpp options'), ('de', 'llama.cpp-Optionen'), ('fr', 'Options de llama.cpp')):
            await browser.run("""const w=ms=>new Promise(r=>setTimeout(r,ms));const l=document.getElementById('uiLanguage');
                l.value=%s;l.dispatchEvent(new Event('change',{bubbles:true}));await w(1200);""" % json.dumps(lang))
            state = await browser.run(OPEN)
            check(f'texts follow the language ({lang})', expect in (state.get('title') or '') and state.get('first') and
                  all(not g.startswith(('Rendimiento', 'Memoria')) for g in state.get('groups', [])), state)
            if lang == 'en':
                await shot('en-dark')
        # Light theme.
        before_theme = await browser.run("return {mode:document.body.dataset.themeMode,bg:getComputedStyle(document.body).backgroundColor}")
        await browser.run("""const w=ms=>new Promise(r=>setTimeout(r,ms));document.getElementById('themeBtn').click();await w(1200);""")
        await browser.run(OPEN)
        colors = await browser.run("""const row=document.querySelector('#engineOptionsBody .engine-option'),help=row.querySelector('.engine-option-help');
            return {mode:document.body.dataset.themeMode,bg:getComputedStyle(document.body).backgroundColor,text:getComputedStyle(row.querySelector('label')).color,help:getComputedStyle(help).color};""")
        await shot('fr-light')
        check('the light theme applies to the options',
              colors['mode'] == 'day' and colors['mode'] != before_theme['mode'] and colors['bg'] != before_theme['bg'] and colors['text'] != colors['bg'],
              (before_theme, colors))
        check('no page errors', not browser.errors, browser.errors[:2] or 'none')
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--model', required=True)
    args = parser.parse_args()
    with IsolatedCore(19372, r'%LOCALAPPDATA%\V-Agent-Data') as core:
        core.post('/api/harness/configure', {'engine': 'llama', 'variant': 'cuda'})
        model = core.post('/api/models/register', {'path': args.model})['model']['id']
        rows = asyncio.run(run(core, model))
    print(f'\n{len(rows)} checks, {rows.count(False)} failed. Screenshots: {OUT}')
    sys.exit(0 if all(rows) else 1)


if __name__ == '__main__':
    main()
