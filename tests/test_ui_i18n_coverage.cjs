// Every literal passed directly to uiText() must exist in locales.json with all 13 translations.
// Dynamic values (uiText(error.message), uiText(toolTitle(name))...) are translated by other tests.
const fs=require('fs'),path=require('path'),vm=require('vm'),assert=require('assert');
const root=path.join(__dirname,'..');
const catalog=JSON.parse(fs.readFileSync(path.join(root,'agent/ui/locales.json'),'utf8'));
const languages=['en','pt','fr','de','ja','zh','ko','hi','id','vi','th','tr','ar'];
function files(dir){return fs.readdirSync(dir,{withFileTypes:true}).flatMap(e=>e.isDirectory()?files(path.join(dir,e.name)):e.name.endsWith('.js')?[path.join(dir,e.name)]:[]);}
const missing=[];
for(const file of [...files(path.join(root,'agent/ui/app')),...files(path.join(root,'agent/ui/standalone'))]){
  const source=fs.readFileSync(file,'utf8');
  for(const match of source.matchAll(/uiText\(\s*(['"])((?:\\.|(?!\1).)*)\1/g)){
    let text;
    try{text=vm.runInNewContext(match[1]+match[2]+match[1]);}catch{text=match[2];}
    if(!text||Object.prototype.hasOwnProperty.call(catalog,text))continue;
    missing.push(path.relative(root,file)+': '+JSON.stringify(text));
  }
}
assert.deepStrictEqual([...new Set(missing)], [], 'uiText literals missing from locales.json:\n'+missing.join('\n'));
for(const [phrase,entry] of Object.entries(catalog))for(const lang of languages)assert(entry[lang]&&typeof entry[lang]==='string',phrase+':'+lang);
console.log(JSON.stringify({catalog:Object.keys(catalog).length,all_languages_valid:true,direct_uiText_literals:true}));
