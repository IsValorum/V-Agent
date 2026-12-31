"""Thinking blocks and live update vs final-answer bubbles, in the real interface (isolated core, fake SSE).

    .venv\\Scripts\\python tests\\smoke\\thinking_and_update_bubbles.py

1. A saved reply whose first timeline segment is text (before the first tool call) must show its
   first-round *Pensamiento* only once above the timeline (it used to be painted twice).
2. A short final answer with no tools must stay in the normal reply bubble while streaming and
   after completion; it must never be classified as an intermediate update by its length/shape.
3. A long multi-paragraph intermediate update stays in the normal bubble while its destination is
   unknown, becomes an update capsule once the tool call actually starts, and never flips back;
   the final answer after the tool is a normal bubble.
"""
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from headless import Browser  # noqa: E402
from isolated_core import IsolatedCore  # noqa: E402

CHAT_ID = 'probe-thinking-duplicate'
LONG_UPDATE = ('Reviso primero la primera línea de la actualización larga.\n\n'
               'Y después continúo con un segundo párrafo de la misma actualización '
               'que sigue siendo intermedia.')

MOCK = r"""
(() => {
  const origFetch = window.fetch.bind(window);
  window.__chatMock = { push: null, close: null };
  const enc = new TextEncoder();
  window.EventSource = class { constructor() { this.readyState = 0; } close() {} };
  const json = body => new Response(JSON.stringify(body), { status: 200,
    headers: { 'Content-Type': 'application/json' } });
  const models = () => json({
    data: [{ id: 'fake--model', status: 'loaded', context: 32768, preferences: {},
             agent_profiles: { code: { effort: 'low', sampling: {}, rounds: 8 } } }],
    engine_online: true, loaded_model: 'fake--model', default_model: 'fake--model',
    profiles: { code: { effort: 'low', sampling: {}, rounds: 8 } }, preparation: { active: false }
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
        window.__chatMock.push = s => controller.enqueue(enc.encode(s));
        window.__chatMock.close = () => controller.close();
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


def seed_saved_reply(core):
    reasoning = 'Pensamiento primero. Después de la herramienta.'
    messages = [
        {'role': 'user', 'content': 'Prueba'},
        {'role': 'assistant', 'content': 'Voy a probar. Todo listo.', 'reasoning_content': reasoning,
         'tool_trace': [{'id': 'a', 'name': 'pc__terminal', 'args': {'command': 'echo hola'},
                         'status': 'completed', 'ok': True, 'result': 'hola',
                         'textAt': len('Voy a probar.'), 'thinkAt': len('Pensamiento primero.')}]},
    ]
    core.post('/api/v1/sessions/save', {'session': {
        'id': CHAT_ID, 'title': 'Prueba de pensamiento', 'ts': int(time.time() * 1000),
        'messages': messages}, 'revision': 0})


async def saved_reply(core):
    async with Browser(1280, 900) as browser:
        await browser.call('Page.addScriptToEvaluateOnNewDocument', {'source': MOCK})
        await browser.open(core.base + '/')
        result = await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            const item=document.querySelector('#convs .conv[data-id="probe-thinking-duplicate"]');
            if(!item) return {error:'conversation not listed'};
            item.click(); await w(900);
            const row=[...document.querySelectorAll('#chat .msg.assistant')].at(-1);
            // Nested Pensamiento rows inside the unified group render lazily when opened.
            for(const nested of row.querySelectorAll('details.think.browser-history-think')){
              nested.querySelector(':scope > summary').click();
            }
            await w(450);
            return {
              found:!!row,
              topThinks:row?.querySelectorAll(':scope > details.think').length,
              updates:[...(row?.querySelectorAll(':scope > .bubble.tool-update')||[])].map(e=>e.textContent.trim()),
              finalBubble:[...(row?.querySelectorAll(':scope > .bubble:not(.tool-update)')||[])].map(e=>e.textContent.trim()),
              allThinks:[...(row?.querySelectorAll('details.think')||[])].map(e=>e.textContent.replace(/^Pensamiento/,'').trim()),
            };
        """)
        check(not result.get('error') and result.get('found'), 'saved reply opens from the conversation list')
        check(result['topThinks'] == 1, 'saved reply paints the top Pensamiento once')
        check(result['updates'] == ['Voy a probar.'], 'saved text before the first tool stays an update capsule')
        check(result['finalBubble'] == ['Todo listo.'], 'saved final answer stays a normal bubble')
        check(result['allThinks'] == ['Pensamiento primero.', 'Después de la herramienta.'],
              'both thinking rounds remain, without duplication')
        check(not browser.errors, 'no browser errors in the saved reply')


async def live_bubbles(core):
    async with Browser(1280, 900) as browser:
        await browser.call('Page.addScriptToEvaluateOnNewDocument', {'source': MOCK})
        await browser.open(core.base + '/')
        state = await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            for(let k=0;k<40&&!document.querySelector('#model')?.value;k++) await w(250);
            return {model:document.querySelector('#model')?.value};
        """)
        check(state.get('model') == 'fake--model', 'mocked model reaches the composer')

        result = await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            const ev=o=>'data: '+JSON.stringify(o)+'\\n\\n';
            const snap=()=>{
              const row=[...document.querySelectorAll('#chat .msg.assistant')].at(-1);
              return {topThinks:row.querySelectorAll(':scope > details.think').length,
                      updates:[...row.querySelectorAll(':scope > .bubble.tool-update')].map(e=>e.textContent.trim()),
                      normal:[...row.querySelectorAll(':scope > .bubble:not(.tool-update)')].map(e=>e.textContent.trim())};
            };
            const start=async text=>{
              const inp=document.getElementById('input');
              inp.value=text; inp.dispatchEvent(new Event('input',{bubbles:true})); await w(100);
              document.getElementById('send').click();
              for(let k=0;k<60&&!window.__chatMock.push;k++) await w(100);
              if(!window.__chatMock.push) throw new Error('chat request was not sent');
            };
            const push=s=>window.__chatMock.push(s);
            const finish=()=>{push(ev({type:'done',content:'',reasoning_content:''}));push('data: [DONE]\\n\\n');window.__chatMock.close();};

            // A. Short final answer, no tools.
            await start('Respuesta final de prueba');
            push(ev({type:'reasoning',text:'Pensamiento final.'})); await w(80);
            push(ev({type:'content',text:'Respuesta final corta.'})); await w(350);
            const aMid=snap();
            push(ev({type:'done',content:'Respuesta final corta.',reasoning_content:'Pensamiento final.',
                     final:{content:'Respuesta final corta.',reasoning_content:'Pensamiento final.'}}));
            push('data: [DONE]\\n\\n'); window.__chatMock.close(); await w(900);
            const aEnd=snap();
            window.__chatMock.push=null; window.__chatMock.close=null;

            // B. Long multi-paragraph update followed by a tool, then the final answer.
            await start('Actualizacion larga');
            const long='Reviso primero la primera línea de la actualización larga.\\n\\nY después continúo con un segundo párrafo de la misma actualización que sigue siendo intermedia.';
            push(ev({type:'reasoning',text:'Pensamiento largo.'})); await w(80);
            push(ev({type:'content',text:long})); await w(350);
            const bMid=snap();
            push(ev({type:'tool',id:'t1',name:'pc__terminal',args:{command:'echo ok',timeout:120},status:'running'})); await w(350);
            const bTool=snap();
            push(ev({type:'tool_result',id:'t1',name:'pc__terminal',ok:true,executed:true,status:'completed',result:'ok'})); await w(150);
            const bResult=snap();
            push(ev({type:'content',text:'Listo.'})); await w(300);
            const bFinal=snap();
            push(ev({type:'done',content:long+'Listo.',reasoning_content:'Pensamiento largo.',
                     final:{content:'Listo.',reasoning_content:'Pensamiento largo.'}}));
            push('data: [DONE]\\n\\n'); window.__chatMock.close(); await w(1000);
            const bEnd=snap();
            return {aMid,aEnd,bMid,bTool,bResult,bFinal,bEnd,long};
        """)

        long = result['long']
        compact = lambda text: ''.join(str(text).split())
        mid, end = result['aMid'], result['aEnd']
        check(mid['updates'] == [] and end['updates'] == [], 'short final answer is never an update capsule')
        check(mid['normal'] == ['Respuesta final corta.'] and end['normal'] == ['Respuesta final corta.'],
              'short final answer stays in the normal bubble while streaming and after completion')

        for name in ('bMid', 'bTool', 'bResult', 'bFinal', 'bEnd'):
            check(result[name]['topThinks'] == 1, f'{name}: top Pensamiento appears exactly once')
        check(result['bMid']['updates'] == [] and result['bMid']['normal'] and result['bMid']['normal'][0].startswith(long[:30]),
              'long multi-paragraph update is normal streaming text before any tool exists')
        check([compact(x) for x in result['bTool']['updates']] == [compact(long)]
              and all(compact(x) != compact(long) for x in result['bTool']['normal']),
              'once the tool starts the long update becomes one capsule and leaves the normal bubble')
        check([compact(x) for x in result['bResult']['updates']] == [compact(long)],
              'long update capsule stays after the tool result')
        check([compact(x) for x in result['bFinal']['updates']] == [compact(long)]
              and 'Listo.' in result['bFinal']['normal'],
              'the following response streams as a normal final bubble')
        check([compact(x) for x in result['bEnd']['updates']] == [compact(long)]
              and 'Listo.' in result['bEnd']['normal'],
              'after completion the update stays a capsule and the final answer stays normal')
        check(not browser.errors, 'no browser errors during live streaming')


def main():
    with IsolatedCore(19403) as core:
        seed_saved_reply(core)
        asyncio.run(saved_reply(core))
        asyncio.run(live_bubbles(core))
    print(json.dumps({'thinking_and_update_bubbles': True}))


if __name__ == '__main__':
    main()
