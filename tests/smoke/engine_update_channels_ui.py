"""llama.cpp update channel switch, stable/experimental badges and shared pill styling in the real UI.

    .venv\\Scripts\\python tests\\smoke\\engine_update_channels_ui.py

Uses an isolated core with mocked GitHub release data (no real settings, models or installs).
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
  const enc = new TextEncoder();
  const json = body => new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });
  window.EventSource = class { constructor() { this.readyState = 0; } close() {} };
  const stable = { tag: 'v1.2.0', build_tag: 'b13368', channel: 'stable', development: false,
    current: 'b13300', available: true, url: 'https://github.com/ggml-org/llama.cpp/releases/tag/v1.2.0',
    asset: { name: 'llama-b13368-bin-win-cuda-12.4-x64.zip', size: 1, browser_download_url: 'https://github.com/ggml-org/llama.cpp/releases/download/b13368/x.zip' },
    dependencies: [], repository: 'ggml-org/llama.cpp', summary: 'Stable notes' };
  const experimental = { tag: 'b13844', build_tag: 'b13844', channel: 'experimental', development: true,
    current: 'b13842', available: true, url: 'https://github.com/ggml-org/llama.cpp/releases/tag/b13844',
    asset: { name: 'llama-b13844-bin-win-cuda-12.4-x64.zip', size: 1, browser_download_url: 'https://github.com/ggml-org/llama.cpp/releases/download/b13844/x.zip' },
    dependencies: [], repository: 'ggml-org/llama.cpp', summary: 'Experimental notes' };
  const state = () => {
    const on = localStorage.getItem('mockExperimental') === '1';
    const chosen = on ? experimental : stable;
    const forKey = key => ({ ...chosen,
      asset: { ...chosen.asset, name: chosen.asset.name.replace('win-cuda-12.4', key === 'llama-cpu' ? 'win-cpu' : key === 'llama-vulkan' ? 'win-vulkan' : 'win-cuda-12.4') },
      repository: 'ggml-org/llama.cpp' });
    return { busy: false, installing: false, checked_at: 1,
      releases: { 'llama-cuda': forKey('llama-cuda'), 'llama-vulkan': forKey('llama-vulkan'), 'llama-cpu': forKey('llama-cpu') },
      installed: { 'llama-cuda': { tag: 'b13842' }, 'llama-vulkan': { tag: 'b13842' }, 'llama-cpu': { tag: 'b13842' } },
      hardware: { cpu: { name: 'CPU' }, gpus: [], ram: { total_gib: 16 }, disk: { free_gib: 100 }, os: { product: 'Windows', display: '11' } },
      recommendations: [{ key: 'llama-cuda', name: 'llama.cpp · CUDA 12.4', recommended: true, reason: 'GPU', tag: chosen.tag, current: chosen.current,
        status: chosen.available ? 'available' : 'installed', available: chosen.available, asset: chosen.asset.name, dependencies: [], url: chosen.url, channel: chosen.channel }],
      hardware_summary: 'CPU · llama.cpp CUDA recomendado' };
  };
  window.fetch = (input, init = {}) => {
    const raw = typeof input === 'string' ? input : (input && input.url) || '';
    let path = raw; try { path = new URL(raw, location.href).pathname; } catch {}
    if (path === '/api/models' && (!init.method || init.method === 'GET')) return Promise.resolve(json({ data: [{ id: 'fake--model', status: 'loaded', context: 32768, preferences: {}, agent_profiles: {} }], engine_online: true, loaded_model: 'fake--model', default_model: 'fake--model', profiles: {}, preparation: { active: false } }));
    if (path === '/api/stats' && (!init.method || init.method === 'GET')) return Promise.resolve(json({ engine_online: true, loaded: true, model: 'fake--model', context: 32768, context_usage: { limit: 32768 }, preparation: { active: false } }));
    if (path === '/api/harness/updates' && (!init.method || init.method === 'GET')) return Promise.resolve(json(state()));
    if (path === '/api/harness/preferences' && init.method === 'POST') {
      const body = JSON.parse(init.body || '{}');
      if (typeof body.llama_experimental === 'boolean') localStorage.setItem('mockExperimental', body.llama_experimental ? '1' : '0');
      return Promise.resolve(json({ language: 'es', llama_experimental: localStorage.getItem('mockExperimental') === '1' }));
    }
    return origFetch(input, init);
  };
})();
"""


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print('OK', message)


async def probe(core):
    async with Browser(1280, 900) as browser:
        await browser.call('Page.addScriptToEvaluateOnNewDocument', {'source': MOCK})
        # Keep the engine update notification open so the channel badge can be inspected.
        await browser.open(core.base + '/', close_notices=False)
        result = await browser.run("""
            const w=ms=>new Promise(r=>setTimeout(r,ms));
            for(let k=0;k<60&&!document.querySelector('#model')?.value;k++) await w(200);
            const variant=document.getElementById('llamaVariant'); if(variant) variant.value='cuda';
            document.getElementById('gear').click(); await w(500);
            document.querySelector('#nav-system').click(); await w(600);
            const toggle=document.getElementById('llamaExperimentalToggle');
            const first={exists:!!toggle,checked:toggle?.getAttribute('aria-checked'),cls:toggle?.className,
              radius:toggle?getComputedStyle(toggle).borderRadius:null,transition:toggle?getComputedStyle(toggle).transitionDuration:null,
              badge:[...document.querySelectorAll('#updateStack .update-channel-badge')].map(e=>e.textContent),
              recBadge:[...document.querySelectorAll('#engineRecommendations .update-channel-badge')].map(e=>e.textContent)};
            toggle.click(); await w(900);
            const second={checked:toggle.getAttribute('aria-checked'),
              badge:[...document.querySelectorAll('#updateStack .update-channel-badge')].map(e=>e.textContent),
              recBadge:[...document.querySelectorAll('#engineRecommendations .update-channel-badge')].map(e=>e.textContent)};
            // The new buttons are pills sharing the same animation timing as the existing switches.
            const browserClean=document.getElementById('browserCleanToggle');
            const select=document.getElementById('convSelectToggle');
            const styles=e=>e?{radius:getComputedStyle(e).borderRadius,transition:getComputedStyle(e).transitionDuration}:null;
            return {first,second,clean:styles(browserClean),select:styles(select),defer:styles(document.getElementById('deferToolsBtn'))};
        """)
        check(result['first']['exists'] and result['first']['checked'] == 'false', 'settings shows the experimental channel switch off by default')
        check('pill-switch' in result['first']['cls'] and result['first']['radius'] == '999px', 'the channel switch is a pill')
        check(result['first']['transition'] not in (None, '0s'), 'the channel switch follows the shared pill transition')
        check(result['first']['badge'] == ['Estable'] and result['first']['recBadge'] == ['Estable'], 'stable channel shows Estable badges')
        check(result['second']['checked'] == 'true' and result['second']['badge'] == ['Experimental'] and result['second']['recBadge'] == ['Experimental'],
              'turning the switch on immediately shows Experimental updates')
        check(result['clean'] and result['clean']['radius'] == '999px' and result['clean']['transition'] not in (None, '0s'), 'the browser-clean button is a pill with the shared transition')
        check(result['select'] and result['select']['radius'] == '999px', 'the conversation selection button is a pill')
        check(not browser.errors, 'no browser errors in the channel and pill UI')


def main():
    with IsolatedCore(19406) as core:
        asyncio.run(probe(core))
    print(json.dumps({'engine_update_channels_ui': True}))


if __name__ == '__main__':
    main()
