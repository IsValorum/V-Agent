const fs=require('fs'),vm=require('vm'),assert=require('assert'),path=require('path');
const root=path.resolve(__dirname,'..');
const catalog=JSON.parse(fs.readFileSync(path.join(root,'agent/ui/locales.json'),'utf8'));
const context={window:{},document:{documentElement:{}},localStorage:{setItem(){}},fetch:async()=>({ok:true,json:async()=>catalog})};
vm.runInNewContext(fs.readFileSync(path.join(root,'agent/ui/standalone/i18n.js'),'utf8'),context);
(async()=>{
  const ui=context.window.VALI18n;
  await ui.init('en');
  assert.equal(ui.t('Error: '),catalog['Error: '].en);
  assert.equal(ui.t('Copiar resultado de '),catalog['Copiar resultado de '].en);
  assert.equal(ui.t('Error: connection refused'),'Error: connection refused');
  await ui.setLanguage('fr');
  assert.equal(ui.t('Error: '),'Erreur : ');
  assert.equal(ui.t('Copiar resultado de '),'Copier le résultat de ');
  assert.equal(ui.t('Error: connection refused'),'Erreur : connection refused');
  await ui.setLanguage('es');
  assert.equal(ui.t('Error: '),'Error: ');
  console.log('i18n whitespace keys OK');
})().catch(error=>{console.error(error);process.exitCode=1;});
