// The "tools on demand" switch: in the MCP options UI, translated and read by the agent side.
const fs=require('node:fs'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(ROOT,rel),'utf8');

const ui=read('agent/ui/standalone/mcp.js');
assert.match(ui,/tools:\[\['defer','Herramientas bajo demanda','checkbox'\]\]/,'the switch exists in the options UI');

const page=read('agent/ui/v-agent.html');
assert.match(page,/id="deferToolsBtn"/,'the tools window has the on-demand switch');
assert.match(page,/data-ui-aria="Bajo demanda"/,'the switch label is translatable for screen readers');
assert.match(page,/id="f_memory"/,'the tools window has the memory switch');
assert.match(page,/id="f_skills"/,'the tools window has the skills switch');
assert.match(page,/id="f_learning"/,'the tools window has the continuous learning switch');
assert.match(page,/id="f_history"/,'the tools window has the past-chat search switch');
const settingsJs=read('agent/ui/app/settings/settings.js');
assert.match(settingsJs,/syncDeferTools/,'the header switch reads and writes the option');
assert.match(settingsJs,/deferButton\.title=uiText/,'the switch explains itself on hover');
assert.match(settingsJs,/deferRevision/,'a stale settings read cannot overwrite a click');
assert.match(settingsJs,/deferButton\.disabled=true/,'the switch is disabled until its saved state is loaded');
assert.match(settingsJs,/syncDeferTools\(\);\s*\n\s*\$\('#toolsWindow'\)/,'the persisted switch state loads before the window opens');
assert.match(settingsJs,/se aplicará al siguiente mensaje/,'changing tools during a reply explains when it takes effect');
assert.match(settingsJs,/toolCostCache\.set\(costKey,lastToolCost\)/,'probe results are cached by mode');
assert.match(settingsJs,/toolCostCache\.get\(signature\)/,'the switch back to on-demand shows its previous real count immediately');
assert.match(settingsJs,/memory:1, history:2, skills:3/,'the tool counter knows the new switches');
assert.match(settingsJs,/learningBox\.checked = S\.learning === true/,'the tools window switch syncs continuous learning');
const startup=read('agent/ui/app/core/startup.js');
assert.match(startup,/toolCostCache=new Map\(\)/,'the tool-count cache is initialized with the other early UI globals');
assert.doesNotMatch(settingsJs,/const toolCostCache=new Map\(\)/,'the cache is not declared late inside settings.js');
assert.match(startup,/memory:false, skills:false, history:false/,'notes, skills and past-chat search default to off');
assert.match(startup,/S\.assistantFeaturesVersion=1/,'older saved preferences are migrated off once');
const events=read('agent/ui/app/core/events.js');
assert.match(events,/f_learning:\['Aprendizaje continuo'/,'continuous learning has a help card in the tools window');
assert.match(events,/f_history:\['Buscar en chats'/,'past-chat search has a help card in the tools window');
const modes=read('agent/ui/app/agent/agent-modes.js');
assert.match(startup,/light: \['search','visit','files','shell','console','memory','skills','ask_user','plan'\]/,'past-chat search/subagents are not offered in Light; asking and optional planning are');
assert.match(startup,/balanced: \['search','visit','files','shell','console','browser','web','memory','skills','history','ask_user','plan','subagent','goal','schedule'\]/,'Standard is the middle tier and allows past-chat search plus opt-in orchestration');
assert.match(startup,/advanced: \[[^\]]*'computer','admin'/,'desktop control and administrator belong to Complete');

const agentSrc=read('agent/agent.py');
assert.match(agentSrc,/'name': 'tools__search'/,'the agent ships the search bridge');
assert.match(agentSrc,/get\('defer'\)/,'the agent reads the switch');
assert.match(agentSrc,/def permitted_families/,'memory, skills and past-chat search can be switched off server-side');

const options=read('agent/mcp_options.py');
assert.match(options,/'tools': \{\s*\n\s*# Progressive disclosure/,'the option is validated server-side');

const locales=JSON.parse(read('agent/ui/locales.json'));
for(const key of ['Bajo demanda','Agente','Agente · herramientas','Herramientas bajo demanda',
                  'Envía solo unas pocas herramientas y carga las demás cuando se usan; ahorra tokens en cada mensaje.',
                  'Buscar en chats','Solo busca o lee tus conversaciones anteriores cuando se lo pidas. Desactivado por defecto; no está disponible en los modos Chat ni Agente ligero, y pide permiso antes de leer salvo en modo Automático.'])
  assert.equal(Object.keys(locales[key]||{}).length,13,'the label is written in the 13 languages: '+key);

console.log('The tools-on-demand switch is wired and described.');
