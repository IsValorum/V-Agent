// Static guards for the llama.cpp stable/experimental channel and the shared pill controls.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),read=file=>fs.readFileSync(path.join(root,file),'utf8');

const updates=read('agent/ui/app/models/engines-and-updates.js');
assert(updates.includes("id=\"llamaExperimentalToggle\""),'Settings exposes the llama.cpp experimental channel switch');
assert(updates.includes("role=\"switch\" aria-checked=\"false\" class=\"pill-switch"),'the channel switch is a pill switch with switch semantics');
assert(updates.includes("llama_experimental:next"),'the switch saves the experimental preference');
assert(updates.includes("/api/harness/preferences"),'the switch uses the app preferences endpoint');
assert(updates.includes("paintUpdates(state)"),'changing the channel repaints the update state');
assert(updates.includes("update-channel-badge"),'update cards render a stable/experimental badge');
assert(updates.includes("releaseChannel==='experimental'?'Experimental':'Estable'"),'the badge uses the current channel labels');
assert(updates.includes("release.channel==='experimental'?'Experimental':'Estable'"),'notification cards label their channel');

const prefs=read('agent/app_preferences.py');
assert(prefs.includes("'llama_experimental':data.get('llama_experimental') is True"),'the preference defaults to stable');
assert(prefs.includes("'llama_experimental' in body and type(body['llama_experimental']) is not bool"),'the preference is validated as a boolean');
const runtime=read('agent/desktop_runtime.py');
assert(runtime.includes("include_experimental=lambda:preferences.get().get('llama_experimental') is True"),'the updater reads the preference');
assert(runtime.includes("updates.refresh_channel(saved.get('llama_experimental') is True)"),'saving the preference switches the cached channel');

const backend=read('agent/engine_updates.py');
assert(backend.includes("LLAMA_FEEDS=('llama-cpu','llama-cuda','llama-vulkan')"),'llama.cpp feeds are the channel-aware feeds');
assert(backend.includes("channel='stable'"),'stable candidates are labelled');
assert(backend.includes("channel='experimental'"),'experimental candidates are labelled');
assert(backend.includes("def refresh_channel(self,include_experimental=None):"),'cached channels can switch without a network check');
assert(backend.includes("nightly-tag.txt"),'the stable release pointer is resolved to its build');

const pill=read('agent/ui/styles/panels/17-shared-pill-controls.css');
assert(pill.includes('.pill-btn,.pill-switch{')&&pill.includes('border-radius:999px!important'),'shared pill buttons are round');
assert(pill.includes('--pill-motion:min(calc(var(--motion-duration,620ms) * .35),260ms)'),'shared pills follow the animation-speed preference');
assert(pill.includes('transition:background-color var(--pill-motion)')&&pill.includes('.pill-switch::after{'),'the pill hover/state and thumb motion share one timing');
assert(pill.includes('.pill-switch[aria-checked=true]::after{inset-inline-end:8px'),'the shared switch thumb slides on toggle');
assert(pill.includes('.update-channel-badge')&&pill.includes('.update-channel-badge[data-channel=experimental]'),'stable and experimental badges have distinct pill styles');

const page=read('agent/ui/v-agent.html');
assert(/id="deferToolsBtn"[^>]*class="pill-switch"/.test(page),'"Bajo demanda" uses the shared pill switch class');
const events=read('agent/ui/app/core/events.js');
assert(events.includes("button.className='browser-clean-toggle pill-switch pill-switch--small'"),'the browser cleaning control uses the shared compact pill-switch');
const conversations=read('agent/ui/app/chat/conversations.js');
assert(conversations.includes("toggle.className='conv-select-toggle pill-btn'"),'the selection button uses the shared pill class');
assert(conversations.includes("id=\"convDeleteSelected\" type=\"button\" class=\"soft-btn danger pill-btn\""),'batch delete uses the shared pill class');
assert(conversations.includes("no.className='soft-btn pill-btn'")&&conversations.includes("yes.className='soft-btn danger pill-btn'"),'the batch dialog buttons use the shared pill class');
const modelControls=read('agent/ui/app/models/model-controls.js');
assert(modelControls.includes("class=\"model-reload-btn pill-btn\""),'the reload banner action uses the shared pill class');

console.log('Engine update channels and shared pill controls UI guards OK');
