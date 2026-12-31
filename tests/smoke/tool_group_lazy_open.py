"""Unified thinking/tools group opens fluidly: only headers build until a nested card/think opens.

    .venv\\Scripts\\python tests\\smoke\\tool_group_lazy_open.py

Checks, in the real interface with isolated data and no real model:
1. Saved reply: the unified group is collapsed with empty card and thinking bodies. Opening it
   paints its headers synchronously (so the height animation can measure the real list), while
   every nested body stays empty. Opening one tool card renders only that card's body; opening one
   Pensamiento renders only that thinking body. Other nested blocks remain lazy.
2. Live generation (mocked SSE): a long run with many completed calls and thoughts keeps the
   unified group's list deferred while collapsed; opening it during generation builds headers but
   no bodies. Opening one nested card then renders only that body.
"""
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from headless import Browser  # noqa: E402
from isolated_core import IsolatedCore  # noqa: E402

CHAT = 'probe-tool-group-lazy'

MOCK = r"""
(() => {
  const origFetch = window.fetch.bind(window);
  window.__chatMock = { push: null, close: null };
  const enc = new TextEncoder();
  window.EventSource = class { constructor() { this.readyState = 0; } close() {} };
  const json = body => new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });
  const models = () => json({ data: [{ id: 'fake--model', status: 'loaded', context: 32768, preferences: {},
    agent_profiles: { code: { effort: 'low', sampling: {}, rounds: 8 } } }], engine_online: true,
    loaded_model: 'fake--model', default_model: 'fake--model',
    profiles: { code: { effort: 'low', sampling: {}, rounds: 8 } }, preparation: { active: false } });
  const stats = () => json({ engine_online: true, loaded: true, model: 'fake--model', context: 32768,
    context_usage: { limit: 32768 }, preparation: { active: false } });
  window.fetch = (input, init = {}) => {
    const raw = typeof input === 'string' ? input : (input && input.url) || '';
    let path = raw; try { path = new URL(raw, location.href).pathname; } catch {}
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


def seed_saved(core):
    reasoning, content, trace = '', 'Voy a revisar el equipo paso a paso.\n\n', []
    for i in range(24):
        reasoning += f'Pensamiento {i + 1}. ' + ('Razono sobre el siguiente paso. ' * 40) + '\n\n'
        trace.append({'id': f'c{i + 1}', 'name': 'pc__terminal',
                      'args': {'command': f'Get-ChildItem C:\\trabajo\\paso{i + 1}', 'shell': 'pwsh'},
                      'status': 'completed', 'ok': True,
                      'result': f'salida {i + 1} ' + 'x' * 3000, 'elapsed_ms': 120,
                      'textAt': len(content), 'thinkAt': len(reasoning)})
    content += 'Respuesta final terminada.'
    core.post('/api/v1/sessions/save', {'session': {
        'id': CHAT, 'title': 'Prueba de apertura perezosa', 'ts': int(time.time() * 1000),
        'messages': [{'role': 'user', 'content': 'Haz una tarea larga'},
                     {'role': 'assistant', 'content': content, 'reasoning_content': reasoning,
                      'tool_trace': trace}]}, 'revision': 0})


async def saved(core):
    async with Browser(1280, 900) as browser:
        await browser.call('Page.addScriptToEvaluateOnNewDocument', {'source': MOCK})
        await browser.open(core.base + '/')
        result = await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            const item=document.querySelector('#convs .conv[data-id="probe-tool-group-lazy"]');
            if(!item) return {error:'not listed'};
            item.click();
            for(let k=0;k<120&&!document.querySelector('#chat .tool-trace-group details.tool');k++) await w(100);
            const group=document.querySelector('#chat .tool-trace-group');
            const cards=[...group.querySelectorAll('details.tool')];
            const thinks=[...group.querySelectorAll('details.think')];
            const filled=d=>(d.querySelector('.tool-body,.think-body')?.children.length||0)>0;
            const initial={open:group.open,cards:cards.length,thinks:thinks.length,
              filledCards:cards.filter(filled).length,filledThinks:thinks.filter(filled).length};
            const summary=group.querySelector(':scope > summary.tool-overview');
            summary.click();
            const immediate={open:group.open,cards:group.querySelectorAll('details.tool').length,
                             filledCards:[...group.querySelectorAll('details.tool')].filter(filled).length,
                             filledThinks:[...group.querySelectorAll('details.think')].filter(filled).length};
            await w(450);
            const outer={open:group.open,cards:cards.filter(filled).length,thinks:thinks.filter(filled).length};
            const card=cards[0];
            card.querySelector(':scope > summary').click();
            const cardImmediate={open:card.open,body:filled(card),bodyText:(card.querySelector('.tool-body')?.textContent||'').slice(0,80)};
            await w(450);
            const cardSettled={open:card.open,filledCards:cards.filter(filled).length,
                               second:filled(cards[1]),bodyText:(card.querySelector('.tool-body')?.textContent||'').slice(0,80)};
            const think=thinks[0];
            think.querySelector(':scope > summary').click();
            const thinkImmediate={open:think.open,body:filled(think),bodyText:(think.querySelector('.think-body')?.textContent||'').slice(0,80)};
            await w(450);
            const thinkSettled={open:think.open,filledThinks:thinks.filter(filled).length,
                                second:filled(thinks[1]),bodyText:(think.querySelector('.think-body')?.textContent||'').slice(0,80)};
            return {initial,immediate,outer,cardImmediate,cardSettled,thinkImmediate,thinkSettled};
        """)
        check(not result.get('error'), 'saved conversation opens from the list')
        check(result['initial']['open'] is False and result['initial']['cards'] == 24
              and result['initial']['thinks'] == 23, 'saved reply has one unified collapsed group with all headers')
        check(result['initial']['filledCards'] == 0 and result['initial']['filledThinks'] == 0,
              'closed saved group prebuilds no card/thinking bodies')
        check(result['immediate']['open'] is True and result['immediate']['cards'] == 24,
              'opening the group paints its headers synchronously before the height animation is measured')
        check(result['immediate']['filledCards'] == 0 and result['immediate']['filledThinks'] == 0,
              'opening the unified group still builds no nested bodies')
        check(result['outer']['open'] is True and result['outer']['cards'] == 0 and result['outer']['thinks'] == 0,
              'after the outer animation every nested body remains lazy')
        check(result['cardImmediate']['open'] is True and result['cardImmediate']['body'] is True
              and 'salida 1' in result['cardImmediate']['bodyText'],
              'opening one tool card renders its body synchronously for the animation measurement')
        check(result['cardSettled']['filledCards'] == 1 and result['cardSettled']['second'] is False,
              'only the opened tool card has a body; the other cards stay lazy')
        check(result['thinkImmediate']['open'] is True and result['thinkImmediate']['body'] is True
              and 'Pensamiento 2' in result['thinkImmediate']['bodyText'],
              'opening one Pensamiento renders its Markdown synchronously for the animation measurement')
        check(result['thinkSettled']['filledThinks'] == 1 and result['thinkSettled']['second'] is False,
              'only the opened Pensamiento has content; the other thinking blocks stay lazy')
        check(not browser.errors, 'no browser errors in the saved reply')


async def live(core):
    async with Browser(1280, 900) as browser:
        await browser.call('Page.addScriptToEvaluateOnNewDocument', {'source': MOCK})
        await browser.open(core.base + '/')
        result = await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            for(let k=0;k<40&&!document.querySelector('#model')?.value;k++) await w(250);
            const inp=document.getElementById('input');inp.value='Tarea en vivo con muchas herramientas';
            inp.dispatchEvent(new Event('input',{bubbles:true}));await w(100);
            document.getElementById('send').click();
            for(let k=0;k<60&&!window.__chatMock.push;k++) await w(100);
            if(!window.__chatMock.push) throw new Error('chat request not sent');
            const push=window.__chatMock.push,ev=o=>'data: '+JSON.stringify(o)+'\\n\\n';
            const CALLS=24;
            const thought=i=>('Pensamiento '+i+'. '+('Razono sobre el siguiente paso. '.repeat(35))).slice(0,1500);
            for(let i=1;i<=CALLS;i++){
              push(ev({type:'reasoning',text:thought(i)}));
              push(ev({type:'tool',id:'c'+i,name:'pc__terminal',args:{command:'Get-ChildItem paso'+i,shell:'pwsh'},status:'running'}));
              push(ev({type:'tool_result',id:'c'+i,name:'pc__terminal',ok:true,executed:true,status:'completed',result:('salida '+i+' ')+'x'.repeat(5000),elapsed_ms:120}));
              if(i%4===0) await w(20);
            }
            push(ev({type:'reasoning',text:thought(25)}));
            push(ev({type:'tool',id:'c25',name:'pc__terminal',args:{command:'Get-Date'},status:'running'}));
            await w(400);
            const group=document.querySelector('#chat .tool-trace-group');
            const before={open:group.open,list:group.querySelectorAll('details.tool').length,
                          filled:[...group.querySelectorAll('.tool-body,.think-body')].filter(b=>b.children.length>0||b.textContent.trim()).length};
            const summary=group.querySelector(':scope > summary.tool-overview');summary.click();
            const immediate={open:group.open,cards:group.querySelectorAll('details.tool').length,
                             thinks:group.querySelectorAll('details.think').length,
                             filled:[...group.querySelectorAll('.tool-body,.think-body')].filter(b=>b.children.length>0||b.textContent.trim()).length};
            await w(450);
            const after={open:group.open,filled:[...group.querySelectorAll('.tool-body,.think-body')].filter(b=>b.children.length>0||b.textContent.trim()).length};
            const card=group.querySelector('details.tool');
            card.querySelector(':scope > summary').click();
            const cardNow={open:card.open,body:Boolean(card.querySelector('.tool-body').children.length||card.querySelector('.tool-body').textContent.trim()),
                           text:(card.querySelector('.tool-body').textContent||'').slice(0,60)};
            await w(450);
            return {before,immediate,after,cardNow,filledAfterCard:[...group.querySelectorAll('.tool-body,.think-body')].filter(b=>b.children.length>0||b.textContent.trim()).length};
        """)
        check(result['before']['open'] is False and result['before']['list'] == 0 and result['before']['filled'] == 0,
              'while generating, the collapsed unified group keeps its list deferred')
        check(result['immediate']['open'] is True and result['immediate']['cards'] == 25
              and result['immediate']['thinks'] == 25 and result['immediate']['filled'] == 0,
              'opening during generation builds headers only, synchronously, without nested bodies')
        check(result['after']['open'] is True and result['after']['filled'] == 0,
              'after the outer animation all nested bodies are still lazy')
        check(result['cardNow']['open'] is True and result['cardNow']['body'] is True
              and 'salida 1' in result['cardNow']['text'] and result['filledAfterCard'] == 1,
              'opening one live tool card renders only that card body')
        check(not browser.errors, 'no browser errors during live generation')


def main():
    with IsolatedCore(19404) as core:
        seed_saved(core)
        asyncio.run(saved(core))
        asyncio.run(live(core))
    print(json.dumps({'tool_group_lazy_open': True}))


if __name__ == '__main__':
    main()
