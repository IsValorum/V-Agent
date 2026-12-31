"""Compact "Navegación limpia" switch and attachments while the model is generating (real UI, isolated core).

    .venv\\Scripts\\python tests\\smoke\\clean_browsing_and_attachments.py

Uses a throw-away data folder and a mocked SSE stream; nothing touches the installed app or real data.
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
  window.__chatMock = { requests: [] };
  const enc = new TextEncoder();
  window.EventSource = class { constructor() { this.readyState = 0; } close() {} };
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
    if (path === '/api/chat' && String(init.method || 'GET').toUpperCase() === 'POST') {
      const stream = new ReadableStream({ start(controller) {
        window.__chatMock.requests.push({ push: s => controller.enqueue(enc.encode(s)), close: () => controller.close(),
                                          body: JSON.parse(init.body || '{}') });
      }});
      return Promise.resolve(new Response(stream, { status: 200,
        headers: { 'Content-Type': 'text/event-stream', 'X-Strata-Run-Id': 'mock-run' } }));
    }
    return origFetch(input, init);
  };
})();
"""


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print('OK', message)


async def run(core):
    async with Browser(1280, 900) as browser:
        await browser.call('Page.addScriptToEvaluateOnNewDocument', {'source': MOCK})
        await browser.open(core.base + '/')
        # The tools window with the "Navegación limpia" switch.
        switch = await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            for(let k=0;k<60&&!document.querySelector('#model')?.value;k++) await w(200);
            document.getElementById('mcpBtn').click(); await w(1200);
            const toggle=document.getElementById('browserCleanToggle');
            const browserSwitch=document.getElementById('f_browser');
            const style=e=>e?getComputedStyle(e):null;
            return {exists:!!toggle,text:toggle?.textContent,role:toggle?.getAttribute('role'),
                    checked:toggle?.getAttribute('aria-checked'),
                    height:toggle?style(toggle).height:null,radius:toggle?style(toggle).borderRadius:null,
                    transition:toggle?style(toggle).transitionDuration:null,
                    browserHeight:browserSwitch?style(browserSwitch).height:null,
                    browserWidth:browserSwitch?style(browserSwitch).width:null};
        """)
        check(switch['exists'] and switch['text'] == 'Navegación limpia', 'the browser control is named "Navegación limpia"')
        check(switch['role'] == 'switch' and switch['checked'] == 'true', 'it is a switch, on by default')
        check(switch['height'] == '18px' and switch['browserHeight'] == '20px',
              f"the switch is smaller than the browser tool switch ({switch['height']} vs {switch['browserHeight']})")
        check(switch['radius'] in ('999px', '999.9px') and switch['transition'] not in (None, '0s'),
              'it shares the pill shape and slide transition')

        toggled = await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            const toggle=document.getElementById('browserCleanToggle');
            toggle.click(); await w(1200);
            return {checked:toggle.getAttribute('aria-checked')};
        """)
        check(toggled['checked'] == 'false', 'turning it off updates the switch')
        options = core.get('/api/harness/mcp-options')
        check(options.get('pc', {}).get('browser_clean') is False, 'the switch persists pc.browser_clean=false in the core')
        await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            const toggle=document.getElementById('browserCleanToggle');
            toggle.click(); await w(1200);
        """)
        check(core.get('/api/harness/mcp-options').get('pc', {}).get('browser_clean') is True, 'turning it on persists true again')

        # Attach while the model is replying, and queue the draft with its file.
        result = await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            const ev=o=>'data: '+JSON.stringify(o)+'\\n\\n';
            document.getElementById('mcpBtn').click(); await w(400);
            const inp=document.getElementById('input');
            inp.value='Respuesta en curso'; inp.dispatchEvent(new Event('input',{bubbles:true})); await w(100);
            document.getElementById('send').click();
            for(let k=0;k<60&&!window.__chatMock.requests.length;k++) await w(100);
            if(!window.__chatMock.requests.length) throw new Error('first chat request was not sent');
            const first=window.__chatMock.requests[0];
            first.push(ev({type:'reasoning',text:'Pensando.'})); await w(80);
            first.push(ev({type:'content',text:'Estoy respondiendo.'})); await w(350);
            const attach=document.getElementById('attach'), file=document.getElementById('file');
            const during={attachDisabled:attach.disabled,fileDisabled:file.disabled,
                          sendLabel:document.getElementById('send').getAttribute('aria-label')};
            const dt=new DataTransfer();
            dt.items.add(new File(['hola mundo de prueba'], 'nota.txt', {type:'text/plain'}));
            file.files=dt.files; file.dispatchEvent(new Event('change',{bubbles:true}));
            for(let k=0;k<60&&!document.querySelector('#attachments .chip');k++) await w(150);
            const chip=document.querySelector('#attachments .chip')?.textContent||'';
            inp.value='y además esto'; inp.dispatchEvent(new Event('input',{bubbles:true})); await w(100);
            document.getElementById('send').click(); await w(600);
            const queuedBox=document.getElementById('queuedMessage');
            const queued={hidden:queuedBox.hidden,text:queuedBox.textContent,
                          chipsLeft:document.querySelectorAll('#attachments .chip').length};
            // Finish the reply: the queued draft (text + file) is sent on its own.
            first.push(ev({type:'done',content:'Estoy respondiendo.',reasoning_content:'Pensando.'}));
            first.push('data: [DONE]\\n\\n'); first.close();
            for(let k=0;k<80&&window.__chatMock.requests.length<2;k++) await w(150);
            const second=window.__chatMock.requests[1];
            const secondBody=second?JSON.stringify(second.body.messages):'';
            if(second){second.push(ev({type:'done',content:'Recibido.',reasoning_content:''}));
              second.push('data: [DONE]\\n\\n'); second.close();}
            await w(1200);
            return {during,chip,queued,secondSent:!!second,secondBody,
                    finalText:[...document.querySelectorAll('#chat .msg')].map(e=>e.textContent).join('|')};
        """)
        check(not result['during']['attachDisabled'] and not result['during']['fileDisabled'],
              'attach button and file input stay enabled while the model generates')
        check('nota.txt' in result['chip'], 'the file attaches during the reply')
        check(not result['queued']['hidden'] and '1 archivo adjunto' in result['queued']['text']
              and 'y además esto' in result['queued']['text'],
              'the queued message shows both the text and the attached file')
        check(result['queued']['chipsLeft'] == 0, 'the attachments move from the composer into the queue')
        check(result['secondSent'], 'the queued draft is sent automatically after the reply ends')
        check('[Adjuntos]' in result['secondBody'] and 'hola mundo de prueba' in result['secondBody']
              and 'y además esto' in result['secondBody'],
              'the sent follow-up carries the attached file content and the typed text')
        check('Recibido.' in result['finalText'], 'the final follow-up answer appears in the chat')
        check(not browser.errors, 'no browser errors in the clean-browsing / attachment test')


def main():
    with IsolatedCore(19407) as core:
        asyncio.run(run(core))
    print(json.dumps({'clean_browsing_and_attachments': True}))


if __name__ == '__main__':
    main()
