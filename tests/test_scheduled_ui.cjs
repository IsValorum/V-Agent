// Scheduled tasks: settings page, endpoints, scheduler start and translations.
const fs=require('node:fs'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(ROOT,rel),'utf8');

const hub=read('agent/ui/app/settings/settings-hub.js');
assert.match(hub,/id='settings-scheduled'|id="settings-scheduled"|settings-scheduled/,'the tasks page exists');
assert.match(hub,/'\/api\/harness\/scheduled'/,'it talks to the scheduled endpoint');
assert.match(hub,/action:'run',id:task\.id/,'a task can run now');
assert.match(hub,/action:'enable',id:task\.id/,'a task can be paused');
assert.match(hub,/action:'delete',id:task\.id/,'a task can be removed');
assert.match(hub,/armDelete\(remove/,'removing a task asks for a second click');
assert.match(hub,/Pon un nombre y las instrucciones de la tarea\./,'the form validates before sending');
assert.match(hub,/pollScheduledNotices/,'finished tasks are announced');
assert.match(hub,/Tarea programada en ejecución: \{\}/,'queued background tasks announce when they start');
assert.match(hub,/scheduled:tasksPage/,'the page is in the settings navigation');

const runtime=read('agent/desktop_runtime.py');
assert.match(runtime,/scheduled\.SCHEDULED\.start\(a\.PORT\)/,'the scheduler starts with the app');
assert.match(runtime,/scheduled\.SCHEDULED\.snapshot\(\)/,'the endpoint serves the tasks');
const css=read('agent/ui/styles/panels/12-windows-and-inspectors.css');
assert.match(css,/#drawer #taskFormBox\{display:grid;/,'the task form stacks its fields inside the settings drawer');

const locales=JSON.parse(read('agent/ui/locales.json'));
for(const key of ['Tareas programadas','Qué debe hacer','Cada 15 minutos','Cada día a las…','Guardar tarea',
                  'Sin tareas todavía.','Nunca ejecutada','Última ejecución','Ejecutar ahora','Tareas','Borrado.','Cada {} min',
                  'Pon un nombre y las instrucciones de la tarea.','Tarea completada: {}','Tarea con error: {}',
                  'Tarea programada en ejecución: {}'])
  assert.equal(Object.keys(locales[key]||{}).length,13,'the label is written in the 13 languages: '+key);

console.log('Scheduled tasks are wired and translated.');
