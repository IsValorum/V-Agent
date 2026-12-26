  const coreReady=await waitForCore();
  if(coreReady)loadUiPatch();
  if(!coreReady){
    const connection=document.getElementById('connectionText');if(connection)connection.textContent='Sin conexión';
    const mode=document.getElementById('modeNote');if(mode)mode.textContent='El servicio local no respondió. Revisa data/logs/agent.log.';
    document.body.classList.add('app-ready');
    const cover=document.getElementById('bootCover');if(cover)cover.hidden=true;
    return;
  }
const $ = (s) => document.querySelector(s);
const LS = { set: "strataSettings", theme: "strataTheme2", convs: "strataConvs" };

const DEF_SAMPLING = { temperature: 0.6, top_p: 0.95, top_k: 20, min_p: 0, repetition_penalty: 1.0, max_tokens: 0, seed: 0, presence_penalty: 0, frequency_penalty: 0 };
// Fresh installs start in Standard (the default mode): Light essentials plus commands, console, visible
// browser and HTTP. Standard and Light defaults are all the tools those modes allow;
// Complete adds desktop control and the elevated administrator. Optional extras stay off by default.
const DEF_FUNCS = { search: true, visit: true, files: true, shell: true, date: true, browser: true, console: true, web:true, computer:false, admin:false, memory:false, skills:false, history:false, ask_user:true, plan:true, subagent:false, goal:false, schedule:false };
const NEW_CAPABILITY_KEYS = ['ask_user','plan','subagent','goal','schedule'];
const BASE_FUNCS = ['search','visit','files','shell','browser','console','web','computer','admin'];
const MODE_ALLOWED_FUNCS = {
  text: ['search','visit'],
  light: ['search','visit','files','shell','console','memory','skills','ask_user','plan'],
  balanced: ['search','visit','files','shell','console','browser','web','memory','skills','history','ask_user','plan','subagent','goal','schedule'],
  advanced: ['search','visit','files','shell','console','browser','web','computer','admin','memory','skills','history','ask_user','plan','subagent','goal','schedule']
};
// Allowed is not the same as on. A capability can be offered at a level yet start off,
// so it stays opt-in there and on-by-default only where its risk/utility justifies it.
const MODE_DEFAULT_FUNCS = {
  text: ['search','visit'],
  light: ['search','visit','files','shell','console','ask_user'],
  balanced: ['search','visit','files','shell','console','browser','web','ask_user','plan'],
  advanced: ['search','visit','files','shell','console','browser','web','computer','admin','ask_user','plan','subagent','goal','schedule']
};
// The UI explains each locked row from this minimum; backend filtering mirrors the same offering.
const CAPABILITY_MIN_MODE = {
  search:'text', visit:'text', files:'light', shell:'light', console:'light',
  memory:'light', skills:'light', plan:'light', ask_user:'light', learning:'light',
  browser:'balanced', web:'balanced', history:'balanced', subagent:'balanced', goal:'balanced', schedule:'balanced',
  computer:'advanced', admin:'advanced'
};
let activeEngine='strata',engineSnapshot=null;
let selectedProject=null,selectedProjectChat=null,projectAssignments={},projectNames={};
let pcAccess={mode:'sandbox',root:''},accessChanging=false;
function currentAgentMode(){return S&&S.agentProfile&&MODE_ALLOWED_FUNCS[S.agentProfile]?S.agentProfile:'balanced';}
function modeAllowsFunc(key, mode){
  mode = mode || currentAgentMode();
  if (key === 'date') return true;
  if (key === 'learning') return mode !== 'text';
  return (MODE_ALLOWED_FUNCS[mode] || MODE_ALLOWED_FUNCS.balanced).includes(key);
}
function extrasAccessReady(){
  return activeEngine === 'api' || typeof localToolsUsable !== 'function' || localToolsUsable();
}
function funcAccessReady(key){
  if ((key === 'memory' || key === 'skills' || key === 'history') && !extrasAccessReady()) return false;
  if (key === 'console' || key === 'computer' || key === 'admin') return pcAccess.mode === 'full_pc';
  if (key === 'shell') return pcAccess.mode === 'full_pc' || !!pcAccess.isolation?.available;
  return true;
}
function effectiveFunc(key, mode){
  mode = mode || currentAgentMode();
  if (key === 'learning') return S.learning === true && modeAllowsFunc(key, mode) && extrasAccessReady();
  return !!S.functions[key] && modeAllowsFunc(key, mode) && funcAccessReady(key);
}
function modeDefaultFunctions(mode){
  const allowed = MODE_ALLOWED_FUNCS[mode] || MODE_ALLOWED_FUNCS.balanced;
  const defaults = new Set(MODE_DEFAULT_FUNCS[mode] || MODE_DEFAULT_FUNCS.balanced);
  return Object.fromEntries(allowed.map(key => [key, defaults.has(key)]));
}
function modeSelectableKeys(mode){
  return Object.keys(DEF_FUNCS).filter(key => key !== 'date' && modeAllowsFunc(key, mode));
}
function snapshotModeTools(mode){
  const saved = {};
  for (const key of modeSelectableKeys(mode)) saved[key] = !!S.functions[key];
  saved.learning = S.learning === true && modeAllowsFunc('learning', mode);
  return saved;
}
function applyModeToolSelection(mode){
  const stored = S.modeToolSelections && typeof S.modeToolSelections === 'object' ? S.modeToolSelections[mode] : null;
  const defaults = modeDefaultFunctions(mode);
  for (const key of Object.keys(DEF_FUNCS)) {
    if (key === 'date') continue;
    if (!modeAllowsFunc(key, mode)) { S.functions[key] = false; continue; }
    const fallback = Object.prototype.hasOwnProperty.call(defaults, key) ? defaults[key] : false;
    S.functions[key] = stored && Object.prototype.hasOwnProperty.call(stored, key) ? !!stored[key] : fallback;
  }
  S.learning = stored && Object.prototype.hasOwnProperty.call(stored, 'learning') ? !!stored.learning : false;
}
function switchModeTools(fromMode, toMode){
  if (!S.modeToolSelections || typeof S.modeToolSelections !== 'object') S.modeToolSelections = {};
  if (fromMode && fromMode !== toMode && MODE_ALLOWED_FUNCS[fromMode]) S.modeToolSelections[fromMode] = snapshotModeTools(fromMode);
  applyModeToolSelection(toMode);
}
function initModeTools(mode, {preserveExtras = false} = {}){
  if (!S.modeToolSelections || typeof S.modeToolSelections !== 'object') S.modeToolSelections = {};
  const defaults = modeDefaultFunctions(mode);
  for (const key of Object.keys(DEF_FUNCS)) {
    if (key === 'date') continue;
    if (!modeAllowsFunc(key, mode)) { S.functions[key] = false; continue; }
    if (Object.prototype.hasOwnProperty.call(defaults, key)) {
      if (!preserveExtras || defaults[key]) S.functions[key] = !!defaults[key];
    }
    else if (!preserveExtras) S.functions[key] = false;
  }
  if (!modeAllowsFunc('learning', mode)) S.learning = false;
}
function resetModeTools(mode){
  mode = mode || currentAgentMode();
  if (S.modeToolSelections && typeof S.modeToolSelections === 'object') delete S.modeToolSelections[mode];
  const defaults = modeDefaultFunctions(mode);
  for (const key of Object.keys(DEF_FUNCS)) {
    if (key === 'date') { S.functions[key] = true; continue; }
    if (!modeAllowsFunc(key, mode)) { S.functions[key] = false; continue; }
    S.functions[key] = Object.prototype.hasOwnProperty.call(defaults, key) ? !!defaults[key] : false;
  }
  S.learning = false;
  saveSettings();
  if (typeof syncFunctionControls === 'function') syncFunctionControls();
  if (typeof syncServerSwitches === 'function') syncServerSwitches();
  if (typeof syncAgentControls === 'function') syncAgentControls();
  if (typeof syncAccessControls === 'function') syncAccessControls();
  toolCostRequestKey = '';
  if (typeof consultarToolCost === 'function') consultarToolCost();
}
function applyNewCapabilityDefaults(){
  const defaults = modeDefaultFunctions(currentAgentMode());
  for (const key of NEW_CAPABILITY_KEYS) {
    S.functions[key] = Object.prototype.hasOwnProperty.call(defaults, key) ? !!defaults[key] : false;
  }
}
// Última medición del coste del bloque de tools. Declarado aquí arriba porque en la carga se llega
// desde syncServerSwitches() -> updateToolCount() -> consultarToolCost().
// Con el let cerca de esas funciones la variable estaba en zona muerta y el panel de MCP reventaba
// con "Cannot access 'toolCostRequestKey' before initialization"; lo pillo abriendo la UI en el
// navegador sin cabeza el 2026-11-04, el analizador estatico no lo ve.
let toolCostTimer=null,toolCostRequestKey='',lastToolCost=null,toolCostCache=new Map();

const THEME_COLORS = ['accent','bg','panel','text','g1','g2','g3','codeBg','userBg'];
const THEME_RANGES = {messageRadius:[0,36],composerRadius:[0,40],lineHeight:[130,210],blur:[0,48],alpha:[0,100],composerAlpha:[0,100],drawerAlpha:[0,100],radius:[0,28],strength:[0,100],angle:[0,360],backgroundBlur:[0,100],outsideOpacity:[0,100],textShadow:[0,100],responseOpacity:[0,100],responseBlur:[0,32],responseRadius:[0,36],grain:[0,30],border:[0,35],sidebarWidth:[200,340],chatWidth:[560,1800],composerWidth:[560,1800],fontSize:[11,24],uiScale:[75,130]};
const THEME_ENUMS = {gradient:['none','linear','radial','mesh'],font:['system','rounded','mono'],density:['compact','normal','airy']};
const VISUAL_DEFAULTS = {messageRadius:14,composerRadius:22,lineHeight:165,codeBg:"#141a1e",userBg:"#263a34",blur:7,alpha:27,composerAlpha:60,drawerAlpha:12,radius:28,gradient:'none',strength:0,angle:135,backgroundBlur:56,outsideOpacity:12,textShadow:0,responseOpacity:82,responseBlur:8,responseRadius:16,grain:0,border:18,sidebarWidth:246,chatWidth:960,composerWidth:960,fontSize:14,uiScale:100,font:'system',density:'normal',showMark:true};
const COMPOSER_IDS=['attach','modelBtn','responseBtn','ctxBtn','searchToggle','mcpBtn','scopeBtn','send'];
const COMPOSER_LABELS={attach:'Añadir',modelBtn:'Modelo',responseBtn:'Pensamiento',ctxBtn:'Contexto',searchToggle:'Búsqueda web',mcpBtn:'Herramientas',scopeBtn:'Acceso',send:'Enviar'};
const DEFAULT_COMPOSER={left:COMPOSER_IDS.slice(0,-1),right:['send'],emptyRaised:true};
const TOPBAR_IDS=['openCommandPalette','openPromptLibrary','openConsole','openBrowser','openPlan','openGoal','themeBtn'];
const DEFAULT_TOPBAR=TOPBAR_IDS.slice();
let draggingControl=null;
function normalizeComposer(value){
  if(!value||!Array.isArray(value.left)||!Array.isArray(value.right))return structuredClone(DEFAULT_COMPOSER);
  const seen=new Set(),result={left:[],right:[],emptyRaised:typeof value.emptyRaised==='boolean'?value.emptyRaised:true};
  for(const side of ['left','right'])for(const id of value[side])if(COMPOSER_IDS.includes(id)&&!seen.has(id)){result[side].push(id);seen.add(id);}
  for(const id of COMPOSER_IDS)if(!seen.has(id))result[id==='send'?'right':'left'].push(id);
  return result;
}
function normalizeTopbar(value){
  if(!Array.isArray(value))return structuredClone(DEFAULT_TOPBAR);
  const seen=new Set(),result=[];
  for(const id of value)if(TOPBAR_IDS.includes(id)&&!seen.has(id)){result.push(id);seen.add(id);}
  for(const id of TOPBAR_IDS)if(!seen.has(id))result.push(id);
  return result;
}
const DEF_THEME = {mode:'night',name:'V-Agent',visualVersion:3,composerLayout:structuredClone(DEFAULT_COMPOSER),topbarLayout:structuredClone(DEFAULT_TOPBAR),
  night:{...VISUAL_DEFAULTS,codeBg:'#101716',userBg:'#29291f',accent:'#d2ad78',bg:'#101313',panel:'#191e1d',text:'#efe8dc',g1:'#453b2c',g2:'#263b36',g3:'#41322c'},
  day:{...VISUAL_DEFAULTS,codeBg:'#f3eee5',userBg:'#ebe0cd',accent:'#886333',bg:'#f4efe5',panel:'#fffcf5',text:'#30291f',g1:'#a9d4c5',g2:'#b6cce0',g3:'#d2e5d7'}
};
function normalizeTheme(input) {
  const obj=input&&typeof input==='object'?input:{};
  const result={mode:obj.mode==='day'?'day':'night',name:typeof obj.name==='string'?obj.name.trim().slice(0,32)||'V-Agent':'V-Agent',visualVersion:3};
  if(['VAL'+' Harness','VAL'+' Agent'].includes(result.name))result.name='V-Agent'; // names used by older builds
  result.composerLayout=normalizeComposer(obj.composerLayout);
  result.topbarLayout=normalizeTopbar(obj.topbarLayout);
  for(const mode of ['night','day']) {
    const source=obj[mode]&&typeof obj[mode]==='object'?obj[mode]:{};
    result[mode]={...DEF_THEME[mode]};
    for(const key of THEME_COLORS) if(typeof source[key]==='string'&&/^#[0-9a-f]{6}$/i.test(source[key]))result[mode][key]=source[key];
    for(const [key,[min,max]] of Object.entries(THEME_RANGES)) {const value=source[key];if(value!==undefined&&value!==null&&value!==''&&Number.isFinite(Number(value)))result[mode][key]=Math.round(Math.min(max,Math.max(min,Number(value))));}
    if((obj.visualVersion||0)<3&&result[mode].chatWidth===800)result[mode].chatWidth=VISUAL_DEFAULTS.chatWidth;
    for(const [key,values] of Object.entries(THEME_ENUMS)) if(values.includes(source[key]))result[mode][key]=source[key];
    if(typeof source.showMark==='boolean')result[mode].showMark=source.showMark;
  }
  return result;
}

function readStorage(key, fallback) {
  try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; }
}
function writeStorage(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); }
  catch { if(key!==LS.theme)note("No se pudieron guardar los cambios. Revisa el espacio disponible del navegador."); }
}
let savedSettings = readStorage(LS.set, {});
if (!savedSettings || typeof savedSettings !== "object") savedSettings = {};
let S = { effort: "high", profile:"code", rounds:50, model: null, permissionMode:'ask', learning: false, preserve_thinking: true, keep_current_thinking: false, allow_local_subagent_cache_reset: false, keep_tools_on_wrap_up: true, ...savedSettings,
  sampling: { ...DEF_SAMPLING, ...savedSettings.sampling }, functions: { ...DEF_FUNCS, ...savedSettings.functions } };
// Reset earlier automatic profile permissions once; later checkbox choices persist.
if(S.roundsVersion!==2){S.rounds=50;S.roundsVersion=2;}
const legacyFullAccess=!!S.functionsVersion&&S.functionsVersion<3&&(S.functions.console||S.functions.admin||S.functions.computer);
if(S.functionsVersion!==3){
  const kept={date:S.functions.date!==false,memory:!!S.functions.memory,skills:!!S.functions.skills,history:!!S.functions.history};
  S.functions={...DEF_FUNCS,...kept};
  S.functionsVersion=3;
}
// Una sola vez: el limite de salida que venia de fabrica (8192) no era una eleccion del
// usuario, y cortaba las respuestas largas (el HTML de una isla, por ejemplo). 0 = sin
// limite, el hueco que quede en el contexto. Un valor elegido a mano se respeta.
if(S.samplingVersion!==1){if((S.sampling.max_tokens|0)===8192)S.sampling.max_tokens=0;S.samplingVersion=1;}
S.functions=Object.fromEntries(Object.keys(DEF_FUNCS).map(key=>[key,!!S.functions[key]]));
S.learning=S.learning===true;
// One-time migration: these assistant extras default to off so nothing is injected or used unless enabled.
if(S.assistantFeaturesVersion!==1){S.learning=false;S.functions.memory=false;S.functions.skills=false;S.functions.history=false;S.assistantFeaturesVersion=1;}
if (!S.pcAccessMode && legacyFullAccess) S.pcAccessMode = "full_pc";
if (S.pcAccessMode === "full_pc" || S.pcAccessMode === "sandbox") pcAccess.mode = S.pcAccessMode;
// Any level name a model's template uses; syncAgentControls fits it to the selected model.
if (typeof S.effort !== "string" || !/^[A-Za-z][\w.-]{0,31}$/.test(S.effort)) S.effort = "high";
if (typeof S.preserve_thinking !== "boolean") S.preserve_thinking = true;
if (typeof S.keep_current_thinking !== "boolean") S.keep_current_thinking = false;
if (typeof S.allow_local_subagent_cache_reset !== "boolean") S.allow_local_subagent_cache_reset = false;
if (typeof S.keep_tools_on_wrap_up !== "boolean") S.keep_tools_on_wrap_up = true;
let modelProfiles={},baseProfiles={},profilesReady=false;
const modelPreferences={},pendingPreferences=new Map();let preferencesTimer=null,preferencesSaving=null;
let modelContexts={},modelKV={};
let modelDrafts={},draftSaving=false;
const pendingModelContexts=new Map();
if (!S.profileVersion) {S.profile="code";S.profileVersion=1;}
const savedTheme = readStorage(LS.theme, {});
let TH = normalizeTheme(savedTheme);
if (!savedTheme?.visualVersion) for(const mode of ['night','day']) {
  const previous=savedTheme?.[mode],defaults=DEF_THEME[mode];
  if(previous&&previous.blur===0&&previous.alpha===100&&['accent','bg','panel','text'].every(key=>previous[key]===defaults[key])) {
    TH[mode].blur=defaults.blur;TH[mode].alpha=defaults.alpha;
  }
}
let convs = readStorage(LS.convs, []);
if (!Array.isArray(convs)) convs = [];
convs = convs.filter(c => c && typeof c.id === "string" && Array.isArray(c.messages));
let currentId = null, messages = [], attachments = [], busy = false, engineBusy = false, engineOnline = null;
let preparationState=null,loadingModelId=null,preparationTimer=null,preparationPending=false;
let toastTimer;
function saveSettings() {
  writeStorage(LS.set, S); updateToolCount();
  // Every place that changes a setting saves it: keep the composer's own switches in step here
  // (turning web search off in the Tools window left the composer's search button lit).
  document.getElementById('searchToggle')?.setAttribute('aria-pressed', String(!!effectiveFunc('search')&&!!effectiveFunc('visit')));
  if (typeof syncComposerMenu === 'function') syncComposerMenu();
}
function saveConvsLS() { if(!sessionsReady){writeStorage(LS.convs, convs);writeStorage('strataSessionsPendingV1',true);} queueSessionSaves(); }
/* Bake ambient effects on theme/viewport changes. Hover only repaints controls,
   never live SVG filters, backdrop filters or a transformed full-screen blur. */
let ambientPaintFrame=0,ambientPaintKey='',ambientPaintRevision=0;
function paintAmbientTheme(p){
  const settings={...p},width=innerWidth,height=innerHeight;
  const key=JSON.stringify([width,height,...['bg','g1','g2','g3','gradient','angle','strength','backgroundBlur','grain','blur'].map(name=>settings[name])]);
  cancelAnimationFrame(ambientPaintFrame);
  if(key===ambientPaintKey)return;
  ambientPaintFrame=requestAnimationFrame(()=>{
    const scale=Math.min(1,1280/Math.max(width,height));
    const w=Math.max(1,Math.round(width*scale)),h=Math.max(1,Math.round(height*scale));
    const create=()=>{const canvas=document.createElement('canvas');canvas.width=w;canvas.height=h;return canvas;};
    const canvas=create(),ctx=canvas.getContext('2d',{willReadFrequently:true}),source=create(),draw=source.getContext('2d');
    if(!ctx||!draw)return;
    ctx.fillStyle=settings.bg;ctx.fillRect(0,0,w,h);
    if(settings.gradient!=='none'&&settings.strength>0){
      if(settings.gradient==='linear'){
        const angle=settings.angle*Math.PI/180,r=Math.hypot(w,h)/2;
        const gradient=draw.createLinearGradient(w/2-Math.sin(angle)*r,h/2+Math.cos(angle)*r,w/2+Math.sin(angle)*r,h/2-Math.cos(angle)*r);
        gradient.addColorStop(0,settings.g1);gradient.addColorStop(.55,settings.g2);gradient.addColorStop(1,settings.g3);draw.fillStyle=gradient;draw.fillRect(0,0,w,h);
      }else{
        draw.save();draw.scale(w,h);
        if(settings.gradient==='mesh'){
          draw.translate(.5,.5);draw.rotate((settings.angle-135)*Math.PI/180);draw.scale(1.35,1.35);draw.translate(-.5,-.5);
          for(const [x,y,color,end] of [[.16,.15,settings.g1,.62],[.86,.58,settings.g2,.64],[.45,1,settings.g3,.6]].reverse()){
            const gradient=draw.createRadialGradient(x,y,0,x,y,end);gradient.addColorStop(0,color);gradient.addColorStop(1,color+'00');draw.fillStyle=gradient;draw.fillRect(-1,-1,3,3);
          }
        }else{
          const gradient=draw.createRadialGradient(.45,.35,0,.45,.35,.8);gradient.addColorStop(0,settings.g1);gradient.addColorStop(.48,settings.g2);gradient.addColorStop(1,settings.g3);draw.fillStyle=gradient;draw.fillRect(0,0,1,1);
        }
        draw.restore();
      }
      ctx.globalAlpha=settings.strength/100;ctx.filter=`blur(${settings.backgroundBlur*scale}px)`;ctx.drawImage(source,0,0);ctx.filter='none';ctx.globalAlpha=1;
    }
    if(settings.grain>0){
      const pixels=ctx.getImageData(0,0,w,h),data=pixels.data;let seed=7341;
      for(let i=0;i<data.length;i+=4){seed=(Math.imul(seed,1664525)+1013904223)>>>0;const noise=((seed>>>24)/255-.5)*settings.grain*.6;for(let channel=0;channel<3;channel++)data[i+channel]+=noise;}
      ctx.putImageData(pixels,0,0);
    }
    const ambient=canvas.toDataURL('image/png');
    let glass=ambient;
    if(settings.blur>0){
      const frost=create(),frostCtx=frost.getContext('2d');
      if(frostCtx){frostCtx.fillStyle=settings.bg;frostCtx.fillRect(0,0,w,h);frostCtx.filter=`blur(${settings.blur*scale}px)`;frostCtx.drawImage(canvas,0,0);glass=frost.toDataURL('image/png');}
    }
    const root=document.documentElement.style;
    root.setProperty('--ambient-image',`url("${ambient}")`);root.setProperty('--glass-image',`url("${glass}")`);
    ambientPaintKey=key;ambientPaintRevision++;$('#ambient').dataset.paintRevision=ambientPaintRevision;
  });
}
let ambientResizeTimer;
addEventListener('resize',()=>{clearTimeout(ambientResizeTimer);ambientResizeTimer=setTimeout(()=>paintAmbientTheme(TH[TH.mode]),120);});

// Desktop: the webview's own zoom (set_ui_zoom), so native child webviews (browser dock) and coordinates stay
// consistent; window.__valNativeZoom says how much, for the code that hands CSS pixels to Tauri.
// Browser, or a build without the command: CSS zoom on the root (window.__valCssZoom), tried once.
let appliedUiZoom=null,nativeZoomFailed=false;
function applyCssUiScale(scale){
  const root=document.documentElement.style;
  window.__valCssZoom=scale;
  root.zoom=scale===1?'':String(scale);
root.setProperty('--ui-css-zoom',String(scale));
root.setProperty('--ui-css-inv-zoom',String(1/scale));
}
function applyUiScale(percent) {
  const scale=Math.min(1.3,Math.max(0.75,(Number(percent)||100)/100));
  if(scale===appliedUiZoom)return;
  appliedUiZoom=scale;
  const after=()=>{if(typeof updateComposerMetrics==='function')updateComposerMetrics();dispatchEvent(new Event('resize'));};
  if(window.VALDesktop?.invoke&&!nativeZoomFailed){
    window.VALDesktop.invoke('set_ui_zoom',{scale}).then(()=>{
      if(appliedUiZoom!==scale)return;
      window.__valNativeZoom=scale;applyCssUiScale(1);after();
    }).catch(()=>{
      if(appliedUiZoom!==scale)return;   // an older failed request must not re-apply a newer (native) zoom
      nativeZoomFailed=true;window.__valNativeZoom=1;
      applyCssUiScale(appliedUiZoom);after();
    });
    return;
  }
  window.__valNativeZoom=1;
  applyCssUiScale(scale);
}
function applyTheme(persist=true) {
  applyComposerLayout();
  if(typeof applyTopbarLayout==='function')applyTopbarLayout();
  const p = TH[TH.mode], r = document.documentElement.style;
  applyUiScale(p.uiScale);
  for (const k of ["accent", "bg", "panel", "text","codeBg","userBg"]) r.setProperty("--" + k, p[k]);
  r.setProperty("--message-radius",Math.max(0,p.messageRadius)+"px");r.setProperty("--composer-radius",Math.max(0,p.composerRadius)+"px");r.setProperty("--message-line-height",p.lineHeight/100);r.setProperty("--blur", p.blur + "px"); r.setProperty("--alpha", p.alpha / 100); r.setProperty("--radius", Math.max(0,p.radius) + "px");r.setProperty("--outside-opacity",p.outsideOpacity/100);r.setProperty("--response-opacity",p.responseOpacity/100);r.setProperty("--response-blur",p.responseBlur+"px");r.setProperty("--response-radius",p.responseRadius+"px");r.setProperty("--readability-shadow",p.textShadow?`0 1px 4px rgb(0 0 0 / ${p.textShadow/100}),0 0 12px rgb(0 0 0 / ${p.textShadow/200})`:"none");
  for(const [key,value] of Object.entries({'--composer-alpha':p.composerAlpha/100,'--drawer-alpha':p.drawerAlpha/100,'--gradient-strength':p.gradient==='none'?0:p.strength/100,'--background-blur':p.backgroundBlur+'px','--grain-opacity':p.grain/100,'--border-strength':p.border+'%','--sidebar-width':p.sidebarWidth+'px','--chat-width':p.chatWidth+'px','--composer-width':(p.composerWidth||960)+'px','--chat-font':p.fontSize+'px','--font-scale':(p.fontSize/14).toFixed(4),'--message-gap':({compact:16,normal:28,airy:40})[p.density]+'px','--row-gap':({compact:10,normal:14,airy:18})[p.density]+'px'}))r.setProperty(key,value);
  r.setProperty('--ui-font',({system:"'Segoe UI',system-ui,sans-serif",rounded:"'Trebuchet MS','Segoe UI',sans-serif",mono:"Consolas,ui-monospace,monospace"})[p.font]);
  paintAmbientTheme(p);syncDesktopChrome(p,TH.mode);
  const showBubbles=localStorage.getItem('valSolidResponses')==='0';document.documentElement.dataset.solidResponses=String(!showBubbles);const solidBox=document.getElementById('t_solidResponses');if(solidBox)solidBox.checked=showBubbles;for(const key of ['responseOpacity','responseBlur','responseRadius']){const control=document.getElementById('t_'+key);if(control)control.disabled=!showBubbles;}
  document.body.dataset.mark=p.showMark?'on':'off';document.body.dataset.density=p.density;
  const personalName=document.getElementById('personalName');if(personalName)personalName.textContent=TH.name;
  // Select readable foreground for the send button, including custom accents.
  const rgb = p.accent.match(/[a-f0-9]{2}/gi).map(h => parseInt(h,16)/255).map(v => v <= .04045 ? v/12.92 : ((v+.055)/1.055)**2.4);
  const lum = .2126*rgb[0]+.7152*rgb[1]+.0722*rgb[2];
  r.setProperty("--accent-ink", lum > .179 ? "#101216" : "#ffffff");
  document.documentElement.style.colorScheme = TH.mode === "night" ? "dark" : "light";
  document.body.dataset.themeMode=TH.mode;window.VALPalette?.refreshTheme();window.VALChatWallpaper?.refresh?.();
  $("#themeBtn").innerHTML = TH.mode === "night" ? SUN_ICON : MOON_ICON;
  const label = TH.mode === "night" ? "Cambiar a tema claro" : "Cambiar a tema oscuro";
  $("#themeBtn").title = label; $("#themeBtn").setAttribute("aria-label", label);
  document.querySelectorAll("[data-mode]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.mode === TH.mode)));
  writeStorage(LS.theme, TH);
  if(persist)queueThemeSave();else themeRendered=structuredClone(TH);
}
const SUN_ICON = '<svg class="ico-sun" viewBox="0 0 24 24" aria-hidden="true"><circle class="ico-core ico-fill" cx="12" cy="12" r="4.3"/><circle class="ico-core" cx="12" cy="12" r="4.3"/><g class="ico-rays"><path d="M12 2.8v2.1M12 19.1v2.1M2.8 12h2.1M19.1 12h2.1M5.5 5.5l1.5 1.5M17 17l1.5 1.5M5.5 18.5 7 17M17 7l1.5-1.5"/></g></svg>';
const MOON_ICON = '<svg class="ico-moon" viewBox="0 0 24 24" aria-hidden="true"><g class="ico-crescent"><path class="ico-fill" d="M19.2 14.3A7.8 7.8 0 0 1 9.7 4.8a7.8 7.8 0 1 0 9.5 9.5Z"/><path d="M19.2 14.3A7.8 7.8 0 0 1 9.7 4.8a7.8 7.8 0 1 0 9.5 9.5Z"/></g><g class="ico-stars"><path d="M17.2 4.4c.16.9.7 1.44 1.6 1.6-.9.16-1.44.7-1.6 1.6-.16-.9-.7-1.44-1.6-1.6.9-.16 1.44-.7 1.6-1.6Z" fill="currentColor" stroke="none"/><circle cx="19.6" cy="9.6" r=".85" fill="currentColor" stroke="none"/></g></svg>';
const THEME_PENDING_KEY='strataThemePendingV1';
const themeClientId=crypto.randomUUID();
let themeSequence=0,themeSeenRevision=0,themePending=new Set(),themeInFlight=[],themeSeed=false,themeSaving=false,themeSavePromise=null,themeSaveTimer,themeRendered=null,themeSaveError=false,themeExternalPending=false;
const THEME_PATHS=['mode','name','composerLayout','topbarLayout',...['night','day'].flatMap(mode=>[...THEME_COLORS,...Object.keys(THEME_RANGES),...Object.keys(THEME_ENUMS),'showMark'].map(field=>mode+'.'+field))];
const themePathValue=(theme,path)=>path.includes('.')?theme[path.split('.')[0]][path.split('.')[1]]:theme[path];
function setThemePath(theme,path,value){if(path.includes('.')){const [mode,field]=path.split('.');theme[mode][field]=value;}else theme[path]=value;}
function setThemeSaveState(text,error=false){const status=$('#themeSaveState');status.textContent=text;$('#retryThemeSave').hidden=!error;}
function localThemeWrite(key,value){try{localStorage.setItem(key,JSON.stringify(value));return true;}catch{return false;}}
function updateThemePendingStorage(){
  if(!themePending.size&&!themeInFlight.length&&!themeSeed){try{localStorage.removeItem(THEME_PENDING_KEY);}catch{}return;}
  localThemeWrite(THEME_PENDING_KEY,{theme:TH,pending:[...themePending],in_flight:themeInFlight,seed:themeSeed,client_id:themeClientId,sequence:themeSequence});
}
function queueThemeSave(){
  if(themeRendered)for(const path of THEME_PATHS)if(JSON.stringify(themePathValue(TH,path))!==JSON.stringify(themePathValue(themeRendered,path)))themePending.add(path);
  themeRendered=structuredClone(TH);updateThemePendingStorage();
  if(themePending.size||themeSeed){setThemeSaveState('Guardando…');clearTimeout(themeSaveTimer);themeSaveTimer=setTimeout(flushThemeSave,220);}
}
function mergeServerTheme(data){
  if(!data?.theme||Number(data.revision)<themeSeenRevision)return;
  themeSeenRevision=Number(data.revision)||0;
  const latest=normalizeTheme(data.theme);
  for(const path of new Set([...themePending,...themeInFlight]))setThemePath(latest,path,themePathValue(TH,path));
  TH=latest;applyTheme(false);syncThemeControls();
}
async function reloadThemeAfterExternalChange(){
  try{
    const response=await fetch('/api/ui/theme',{cache:'no-store',signal:AbortSignal.timeout(2500)});
    const data=await response.json();if(response.ok&&!data.error)mergeServerTheme(data);
  }catch{}
}
async function flushThemeSave(){
  clearTimeout(themeSaveTimer);
  if(themeSavePromise){try{await themeSavePromise;}catch{}if(!themePending.size&&!themeSeed)return;}
  if(themeSaving||(!themePending.size&&!themeSeed))return;
  themeSaving=true;themeSaveError=false;const paths=[...themePending];themePending.clear();themeInFlight=paths;
  const seed=themeSeed&&!paths.length;themeSequence++;updateThemePendingStorage();
  const sequence=themeSequence;
  const run=(async()=>{
    try{
      const response=await fetch('/api/ui/theme',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({theme:TH,changed:paths,seed,client_id:themeClientId,sequence}),keepalive:true,signal:AbortSignal.timeout(5000)});
      const data=await response.json();if(!response.ok||data.error)throw new Error(data.error||'No se pudo guardar.');
      if(sequence!==themeSequence)return;             // a later save (or the pagehide beacon) owns the theme now
      themeSeed=false;themeInFlight=[];mergeServerTheme(data);setThemeSaveState(themePending.size?'Guardando…':'Guardado en este equipo');
    }catch{
      if(sequence!==themeSequence)return;
      for(const path of paths)themePending.add(path);themeInFlight=[];themeSaveError=true;setThemeSaveState('Pendiente de guardar',true);
    }finally{
      themeSaving=false;themeSavePromise=null;updateThemePendingStorage();
      if(sequence===themeSequence&&!themeSaveError&&(themePending.size||themeSeed))themeSaveTimer=setTimeout(flushThemeSave,40);
      if(themeExternalPending){themeExternalPending=false;reloadThemeAfterExternalChange();}
    }
  })();
  themeSavePromise=run;
  await run;
  if(!themeSaveError&&(themePending.size||themeSeed))await flushThemeSave();
}
window.flushThemeSave=flushThemeSave;
async function restorePersistentTheme(){
  const localPending=readStorage(THEME_PENDING_KEY,null);
  let data=window.strataSavedAppearance;
  try{
    const suffix=typeof localPending?.client_id==='string'?'?client_id='+encodeURIComponent(localPending.client_id):'';
    if(!data||localPending){const response=await fetch('/api/ui/theme'+suffix,{cache:'no-store',signal:AbortSignal.timeout(2500)});data=await response.json();if(!response.ok||data.error)throw new Error('No se pudo leer el tema.');}
    if(data.theme){TH=normalizeTheme(data.theme);themeSeenRevision=Number(data.revision)||0;setThemeSaveState(data.recovered?'Aspecto recuperado':'Guardado en este equipo');}
    else setThemeSaveState('Se guarda al personalizar');
  }catch{setThemeSaveState('Copia local · sin conexión',true);themeSaveError=true;}
  if(localPending?.theme){
    const pendingTheme=normalizeTheme(localPending.theme),paths=new Set((Array.isArray(localPending.pending)?localPending.pending:[]).filter(path=>THEME_PATHS.includes(path)));
    if(!data||Number(data.last_sequence||0)<Number(localPending.sequence||0))for(const path of Array.isArray(localPending.in_flight)?localPending.in_flight:[])if(THEME_PATHS.includes(path))paths.add(path);
    for(const path of paths){setThemePath(TH,path,themePathValue(pendingTheme,path));themePending.add(path);}
    if(!data?.theme&&localPending.seed){TH=pendingTheme;themeSeed=true;}
  }
  if(!data?.theme&&!themePending.size&&!themeSeed&&savedTheme&&typeof savedTheme==='object'&&savedTheme.night&&savedTheme.day&&JSON.stringify(normalizeTheme(savedTheme))!==JSON.stringify(normalizeTheme(DEF_THEME)))themeSeed=true;
  themeRendered=structuredClone(TH);updateThemePendingStorage();
  if((themePending.size||themeSeed)&&!themeSaveError)themeSaveTimer=setTimeout(flushThemeSave,0);
}
function flushThemeOnClose(){
  clearTimeout(themeSaveTimer);const paths=[...new Set([...themeInFlight,...themePending])];if(!paths.length&&!themeSeed)return;
  const sequence=themeSequence+1,body={theme:TH,changed:paths,seed:themeSeed&&!paths.length,client_id:themeClientId,sequence};
  if(navigator.sendBeacon('/api/ui/theme',new Blob([JSON.stringify(body)],{type:'application/json'}))){themeSequence=sequence;themePending.clear();themeInFlight=paths;}
  updateThemePendingStorage();
}
window.addEventListener('pagehide',flushThemeOnClose);
document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='hidden')flushThemeOnClose();else if(themePending.size||themeSeed)flushThemeSave();});
window.addEventListener('online',()=>flushThemeSave());
function applyExternalTheme(raw){
  try{const next=normalizeTheme(JSON.parse(raw));for(const path of new Set([...themePending,...themeInFlight]))setThemePath(next,path,themePathValue(TH,path));TH=next;applyTheme(false);syncThemeControls();}catch{}
}
window.addEventListener('storage',event=>{
  if(event.key!==LS.theme||!event.newValue)return;
  if(themeSaving){themeExternalPending=true;return;}
  applyExternalTheme(event.newValue);
});
$('#retryThemeSave').onclick=()=>{themeSaveError=false;if(!themePending.size&&!themeSeed)for(const path of THEME_PATHS)themePending.add(path);flushThemeSave();};

await restorePersistentTheme();
applyTheme(false);
async function requestJSON(url, options = {}) {
  const response = await fetch(url, options);
  let data; try { data = await response.json(); } catch { const raw="Respuesta no válida del servidor (" + response.status + ").";throw new Error(window.VALI18n?.t?.(raw)||raw); }
  if (!response.ok) {const raw=typeof data.error === "string" ? data.error : data.error?.message || "Error del servidor (" + response.status + ").";const error=new Error(window.VALI18n?.t?.(raw)||raw);error.status=response.status;throw error;}
  return data;
}
