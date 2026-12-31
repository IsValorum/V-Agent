"""Full-agent warning: two opt-out checkboxes and remembering them (real UI, isolated core).

    .venv\\Scripts\\python tests\\smoke\\agent_mode_warning.py

Uses a throw-away data folder and mocked model endpoints; nothing touches the installed app or real data.
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from headless import Browser  # noqa: E402
from isolated_core import IsolatedCore  # noqa: E402

MOCK = r"""
(() => {
  const origFetch = window.fetch.bind(window);
  const json = body => new Response(JSON.stringify(body), { status: 200,
    headers: { 'Content-Type': 'application/json' } });
  const models = () => json({
    data: [{ id: 'fake--model', status: 'loaded', context: 32768, preferences: {},
             agent_profiles: { light: { effort: 'low', sampling: {}, rounds: 8 } } }],
    engine_online: true, loaded_model: 'fake--model', default_model: 'fake--model',
    profiles: { light: { effort: 'low', sampling: {}, rounds: 8 } }, preparation: { active: false }
  });
  const stats = () => json({ engine_online: true, loaded: true, model: 'fake--model',
    context: 32768, context_usage: { limit: 32768 }, preparation: { active: false } });
  window.fetch = (input, init = {}) => {
    const raw = typeof input === 'string' ? input : (input && input.url) || '';
    let path = raw;
    try { path = new URL(raw, location.href).pathname; } catch {}
    if (path === '/api/models' && (!init.method || init.method === 'GET')) return Promise.resolve(models());
    if (path === '/api/stats' && (!init.method || init.method === 'GET')) return Promise.resolve(stats());
    return origFetch(input, init);
  };
})();
"""

WAIT_SEGMENTS = """
for(let k=0;k<100&&!document.querySelector('#agentModeSegments button[data-agent-mode="advanced"]');k++) await new Promise(r=>setTimeout(r,100));
"""


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print('OK', message)


async def run(core):
    async with Browser(1280, 900) as browser:
        await browser.call('Page.addScriptToEvaluateOnNewDocument', {'source': MOCK})
        await browser.open(core.base + '/')
        first = await browser.run(WAIT_SEGMENTS + """
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            const segs=[...document.querySelectorAll('#agentModeSegments button[data-agent-mode]')].map(b=>b.dataset.agentMode);
            const current=document.querySelector('#agentModeSegments button[aria-pressed="true"]')?.dataset.agentMode;
            document.querySelector('#agentModeSegments button[data-agent-mode="advanced"]').click();
            await w(200);
            const dialog=document.getElementById('agentModeWarning');
            if(!dialog) return {segs,current,open:false};
            const boxes=[...dialog.querySelectorAll('input[type=checkbox]')];
            return {segs,current,open:dialog.open,title:dialog.querySelector('h3')?.textContent,
                    labels:[...dialog.querySelectorAll('.agent-mode-choice')].map(l=>l.textContent.trim()),
                    types:boxes.map(b=>b.type),checked:boxes.map(b=>b.checked),
                    styles:boxes.map(b=>{const r=b.getBoundingClientRect(),s=getComputedStyle(b);
                        return {w:r.width,h:r.height,radius:s.borderRadius,afterContent:getComputedStyle(b,'::after').content};})};
        """)
        check(first['segs'] == ['text', 'light', 'balanced', 'advanced'], 'the mode selector has the four modes')
        check(first['current'] == 'balanced', 'the isolated core starts in the Standard mode')
        check(first['open'] and first['title'] == 'Activar Agente completo', 'choosing Complete opens the warning')
        check(first['labels'] == ['No mostrar más en esta sesión', 'No volver a mostrar'],
              'the warning offers "this session" and "never again" checkboxes')
        check(first['types'] == ['checkbox', 'checkbox'] and first['checked'] == [False, False],
              'both are native checkboxes and start unchecked')
        check(len(first['styles']) == 2 and all(s['w'] == 16 and s['h'] == 16 for s in first['styles']),
              'the options are 16x16 boxes, not the app 34x20 sliding switches')
        check(all(s['radius'] == '4px' for s in first['styles']),
              'the options are rounded squares, not pill switches')

        cancelled = await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            const dialog=document.getElementById('agentModeWarning');
            for(const b of dialog.querySelectorAll('input[type=checkbox]')) b.click();
            const before=[...dialog.querySelectorAll('input[type=checkbox]')].map(b=>b.checked);
            dialog.querySelector('[data-cancel]').click();
            await w(700);
            return {before,gone:!document.getElementById('agentModeWarning'),
                    session:sessionStorage.getItem('valAgentModeWarningSession'),
                    forever:localStorage.getItem('valAgentModeWarningHidden'),
                    mode:document.querySelector('#agentModeSegments button[aria-pressed="true"]')?.dataset.agentMode};
        """)
        check(cancelled['before'] == [True, True], 'both boxes can be ticked')
        check(cancelled['gone'] and cancelled['mode'] == 'balanced', 'Cancelar closes the warning and keeps the previous mode')
        check(cancelled['session'] is None and cancelled['forever'] is None,
              'canceling never stores an opt-out, even with both boxes ticked')

        retry = await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            document.querySelector('#agentModeSegments button[data-agent-mode="advanced"]').click();
            await w(150);
            const dialog=document.getElementById('agentModeWarning');
            const fresh=dialog?[...dialog.querySelectorAll('input[type=checkbox]')].map(b=>b.checked):null;
            dialog?.querySelector('[data-no-session]').click();
            dialog?.querySelector('[data-confirm]').click();
            for(let k=0;k<80&&document.querySelector('#agentModeSegments button[aria-pressed="true"]')?.dataset.agentMode!=='advanced';k++) await w(100);
            await w(300);
            return {reopened:!!dialog,fresh,
                    session:sessionStorage.getItem('valAgentModeWarningSession'),
                    forever:localStorage.getItem('valAgentModeWarningHidden'),
                    mode:document.querySelector('#agentModeSegments button[aria-pressed="true"]')?.dataset.agentMode};
        """)
        check(retry['reopened'] and retry['fresh'] == [False, False],
              'after Cancelar the warning appears again with both boxes unchecked')
        check(retry['session'] == '1' and retry['forever'] is None,
              'confirming with "this session" stores a session-only opt-out')
        check(retry['mode'] == 'advanced', 'Activar de todos modos still switches to Complete')
        check(core.get('/api/harness/preferences').get('agent_profile') == 'advanced',
              'the Complete mode is saved in the isolated core')

        suppressed = await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            document.querySelector('#agentModeSegments button[data-agent-mode="balanced"]').click();
            for(let k=0;k<80&&document.querySelector('#agentModeSegments button[aria-pressed="true"]')?.dataset.agentMode!=='balanced';k++) await w(100);
            const dialogOnBalanced=!!document.getElementById('agentModeWarning');
            document.querySelector('#agentModeSegments button[data-agent-mode="advanced"]').click();
            const dialogImmediately=!!document.getElementById('agentModeWarning');
            for(let k=0;k<80&&document.querySelector('#agentModeSegments button[aria-pressed="true"]')?.dataset.agentMode!=='advanced';k++) await w(100);
            await w(300);
            return {dialogOnBalanced,dialogImmediately,
                    mode:document.querySelector('#agentModeSegments button[aria-pressed="true"]')?.dataset.agentMode};
        """)
        check(not suppressed['dialogOnBalanced'] and suppressed['mode'] == 'advanced',
              'within the same session, switching to Complete no longer shows the warning')
        check(not suppressed['dialogImmediately'], 'the session opt-out skips the warning straight away')

        settings = await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            document.getElementById('gear').click(); await w(700);
            document.querySelector('#nav-general')?.click(); await w(400);
            const box=document.getElementById('showAgentFullWarning');
            const before=box?box.checked:null;
            box?.click(); await w(300);
            return {exists:!!box,before,after:box?.checked,
                    session:sessionStorage.getItem('valAgentModeWarningSession'),
                    forever:localStorage.getItem('valAgentModeWarningHidden'),
                    label:box?.closest('label')?.textContent.trim()};
        """)
        check(settings['exists'] and settings['label'] == 'Mostrar el aviso al activar Agente completo',
              'Settings -> General has a switch to re-enable the warning')
        check(settings['before'] is False, 'it shows as off while the warning is silenced')
        check(settings['after'] is True and settings['session'] is None and settings['forever'] is None,
              'turning it on clears the session and permanent opt-outs')

        restored = await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            document.getElementById('closeDrawer')?.click(); await w(300);
            document.querySelector('#agentModeSegments button[data-agent-mode="balanced"]').click();
            for(let k=0;k<80&&document.querySelector('#agentModeSegments button[aria-pressed="true"]')?.dataset.agentMode!=='balanced';k++) await w(100);
            document.querySelector('#agentModeSegments button[data-agent-mode="advanced"]').click();
            await w(200);
            const dialog=document.getElementById('agentModeWarning');
            if(!dialog) return {open:false};
            const boxes=[...dialog.querySelectorAll('input[type=checkbox]')];
            dialog.querySelector('[data-no-forever]').click();
            dialog.querySelector('[data-confirm]').click();
            for(let k=0;k<80&&document.querySelector('#agentModeSegments button[aria-pressed="true"]')?.dataset.agentMode!=='advanced';k++) await w(100);
            await w(300);
            return {open:true,title:dialog.querySelector('h3')?.textContent,checked:boxes.map(b=>b.checked),
                    session:sessionStorage.getItem('valAgentModeWarningSession'),
                    forever:localStorage.getItem('valAgentModeWarningHidden')};
        """)
        check(restored['open'] and restored['title'] == 'Activar Agente completo',
              'after re-enabling, the warning appears when Complete is chosen again')
        check(restored['checked'][0] is False, 'a fresh warning starts with "this session" unchecked')
        check(restored['forever'] == '1' and restored['session'] is None,
              'confirming with "never again" stores only the permanent opt-out')

        # Simulate closing and reopening the app: reload with a fresh tab session. sessionStorage is
        # cleared explicitly so only the permanent opt-out can keep the warning hidden.
        await browser.run("sessionStorage.clear();return 1")
        await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            document.querySelector('#agentModeSegments button[data-agent-mode="balanced"]').click();
            for(let k=0;k<80&&document.querySelector('#agentModeSegments button[aria-pressed="true"]')?.dataset.agentMode!=='balanced';k++) await w(100);
            return 1;
        """)
        await browser.open(core.base + '/')
        reloaded = await browser.run(WAIT_SEGMENTS + """
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            const stored={session:sessionStorage.getItem('valAgentModeWarningSession'),
                          forever:localStorage.getItem('valAgentModeWarningHidden'),
                          mode:document.querySelector('#agentModeSegments button[aria-pressed="true"]')?.dataset.agentMode};
            document.querySelector('#agentModeSegments button[data-agent-mode="advanced"]').click();
            const dialogNow=!!document.getElementById('agentModeWarning');
            for(let k=0;k<80&&document.querySelector('#agentModeSegments button[aria-pressed="true"]')?.dataset.agentMode!=='advanced';k++) await w(100);
            await w(300);
            return {stored,dialogNow,
                    mode:document.querySelector('#agentModeSegments button[aria-pressed="true"]')?.dataset.agentMode};
        """)
        check(reloaded['stored']['mode'] == 'balanced', 'after reopening, the core restores Standard mode')
        check(reloaded['stored']['forever'] == '1' and reloaded['stored']['session'] is None,
              'the permanent opt-out survives reopening; the session one was cleared')
        check(not reloaded['dialogNow'] and reloaded['mode'] == 'advanced',
              'after reopening, Complete switches without showing the warning again')

        recovered = await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            document.getElementById('gear').click(); await w(700);
            document.querySelector('#nav-general')?.click(); await w(400);
            const box=document.getElementById('showAgentFullWarning');
            const off=box?.checked;
            box?.click(); await w(300);
            return {off,on:box?.checked,forever:localStorage.getItem('valAgentModeWarningHidden')};
        """)
        check(recovered['off'] is False and recovered['on'] is True and recovered['forever'] is None,
              'the Settings switch shows the permanent opt-out and turns the warning back on')

        final = await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            document.getElementById('closeDrawer')?.click(); await w(300);
            document.querySelector('#agentModeSegments button[data-agent-mode="balanced"]').click();
            for(let k=0;k<80&&document.querySelector('#agentModeSegments button[aria-pressed="true"]')?.dataset.agentMode!=='balanced';k++) await w(100);
            document.querySelector('#agentModeSegments button[data-agent-mode="advanced"]').click();
            await w(200);
            const dialog=document.getElementById('agentModeWarning');
            const shown=!!dialog&&dialog.open;
            dialog?.querySelector('[data-cancel]')?.click(); await w(300);
            return {shown,mode:document.querySelector('#agentModeSegments button[aria-pressed="true"]')?.dataset.agentMode};
        """)
        check(final['shown'] and final['mode'] == 'balanced',
              'once re-enabled, the warning is shown again and Cancel keeps the previous mode')
        check(not browser.errors, 'no browser errors during the agent-mode warning test')


def main():
    with IsolatedCore(19408) as core:
        asyncio.run(run(core))
    print(json.dumps({'agent_mode_warning': True}))


if __name__ == '__main__':
    main()
