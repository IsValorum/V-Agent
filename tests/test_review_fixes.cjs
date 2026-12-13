// Third-party review of the uncommitted work: the two front-end defects found in it.
// Each assertion fails without its fix.
const fs=require('node:fs'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(ROOT,rel),'utf8');

// 1. A download that ends with parts missing still says so and keeps the button: the backend does not register
//    the model in that case (model_hub.py sets job['missing'] and refuses to register), so without this the user
//    sees a finished download and nothing happens.
{
  const src=read('agent/ui/app/models/models.js');
  const cell=src.slice(src.indexOf('function downloadCell('),src.indexOf('async function download('));
  assert.match(cell,/if\(job\.state==='done'&&job\.missing\?\.length\)/,'the cell must report the missing parts');
  assert.match(cell,/T\('Descargado · faltan partes: \{\}'\)/,'the cell must say which parts are missing');
  assert.match(cell,/data-download/,'the button to download what is missing must stay');
  const jobs=src.slice(src.indexOf('function applyJobs('),src.indexOf('async function refreshJobs('));
  assert.match(jobs,/note\(job\.missing\?\.length\?T\('Descargado · faltan partes: \{\}'\)/,'the note must report the missing parts');
  const backend=read('agent/model_hub.py');
  assert.match(backend,/job\['missing'\] = \[/, 'the backend still produces the field the interface must show');
}

// 2. The breadcrumb buttons live in a floating window (.fw), where the button presets paint every button that is
//    not in their exclusion list with !important: without .hub-crumb there the crumbs lose their flat look and the
//    current folder is never highlighted.
{
  const css=read('agent/ui/styles/panels/14-style-presets.css');
  const lists=css.match(/\.hub-item,[^\s)]*\.text-btn,\[data-mode\]/g)||[];
  assert.ok(lists.length>=6,'the button presets still have their exclusion lists');
  assert.ok(lists.every(list=>list.includes('.hub-crumb')),'every exclusion list must leave the breadcrumbs alone');
}

// 3. Second manual review: single vs group job matching, no duplicate folder click handler, dead CSS removed,
//    and unavailable models stay disabled in the selector while keeping their inline remove button.
{
  const models=read('agent/ui/app/models/models.js');
  assert.match(models,/function lastJob\(repo,name,single=null\)/,'lastJob must distinguish single vs group jobs');
  assert.match(models,/Boolean\(job\.single\)===single/,'lastJob must filter by job.single when provided');
  assert.doesNotMatch(models,/querySelectorAll\('tr\[data-open-folder\]'\)/,'tr[data-open-folder] must not overwrite the [data-open-folder] handler');

  const controls=read('agent/ui/app/models/model-controls.js');
  assert.match(controls,/option\.disabled=model\.status==='unavailable'/,'unavailable options must stay disabled');
  assert.match(controls,/row\.disabled=unavailable;/,'unavailable list rows must stay disabled');
  assert.match(controls,/forget\.className='model-remove'/,'unavailable rows keep their sibling remove button');

  const css=read('agent/ui/styles/panels/09-models-window.css');
  for(const dead of ['.hub-files-hint','.hub-swap','.hub-parts','.hub-part{']){
    assert.ok(!css.includes(dead),'dead CSS rule '+dead+' should be removed');
  }
}

console.log('Missing parts are reported again, breadcrumbs keep their style, and second-pass fixes hold.');
