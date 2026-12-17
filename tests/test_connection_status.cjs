// The top-bar agent indicator follows the real engine/model state, not merely a live stats stream.
const fs=require('node:fs'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(ROOT,rel),'utf8');
const source=read('agent/ui/app/models/model-controls.js');
const start=source.indexOf('function connectionView('),end=source.indexOf('function applyStatsSnapshot(',start);
assert.ok(start>=0&&end>start,'connectionView and applyStatsSnapshot exist');
const connectionView=new Function(source.slice(start,end)+'; return connectionView;')();
assert.deepEqual(connectionView({loaded:true,engine_online:true}),{online:true,text:'Agente conectado'},'a loaded local/API model is connected');
assert.deepEqual(connectionView({loaded:false,engine_online:true}),{online:false,text:'Sin modelo'},'an engine without a loaded model is not connected');
assert.deepEqual(connectionView({loaded:false,engine_online:false}),{online:false,text:'Sin conexión'},'an unreachable engine/API is not connected');
assert.deepEqual(connectionView(null),{online:false,text:'Sin conexión'},'no stats means no connection');
assert.deepEqual(connectionView({loaded:false,engine_online:true,preparation:{active:true}}),{online:false,text:'Cargando…'},'a loading model is not connected yet');
const snapshot=source.slice(source.indexOf('function applyStatsSnapshot('),source.indexOf('let statsScrollTimer'));
assert.match(snapshot,/renderConnection\(s\);/,'every stats snapshot renders the connection state');
assert.doesNotMatch(snapshot,/classList\.add\("online"\)[^\n]*textContent = "Agente conectado"/,'the indicator is no longer forced green');
assert.match(source,/function applyStatsOffline\(\)\{[\s\S]*?renderConnection\(null\)/,'persistent stats failure clears the indicator');
assert.match(read('agent/ui/app/core/startup.js'),/connection\.textContent='Sin conexión'/,'startup does not claim a local connection before the first snapshot');
console.log('Connection indicator: green only with a loaded model; no false Agent connected.');
