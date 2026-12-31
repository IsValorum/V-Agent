#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
// Window resources follow the bundled VAL monogram collection.
use std::{collections::HashMap,io::{Read,Write},net::{TcpStream,SocketAddr},path::PathBuf,process::{Child,Command,Stdio},sync::{Arc,LazyLock,Mutex},sync::atomic::{AtomicU64,Ordering},time::Duration};
use std::os::windows::process::CommandExt;
use tauri::{AppHandle,LogicalPosition,LogicalSize,Manager,Url,Webview,WebviewUrl,WebviewWindowBuilder};
use tauri::webview::{DownloadEvent,PageLoadEvent,PermissionKind,PermissionResponse,WebviewBuilder};
mod browser_adblock;

// WebView2 otherwise blocks the whole page while a script dialog is open; an
// agent cannot click those native dialogs. Record them and answer the way a
// popup-blocking browser does: accept confirm, keep prompt's default value.
const BROWSER_DIALOG_SCRIPT:&str=r#"
(()=>{
  if(window.__valDialogGuard)return;
  window.__valDialogGuard=true;
  const log=window.__valBrowserDialogs=[];
  const record=(kind,message,result)=>{try{log.push({kind,message:String(message??'').slice(0,1000),result:String(result??'').slice(0,1000)});if(log.length>30)log.shift();}catch{}};
  window.alert=function(message){record('alert',message,'');};
  window.confirm=function(message){record('confirm',message,'accepted');return true;};
  window.prompt=function(message,value){const answer=value==null?'':String(value);record('prompt',message,answer);return answer;};
  try{Object.defineProperty(Navigator.prototype,'globalPrivacyControl',{configurable:true,enumerable:true,get:()=>true});}catch(e){}
})();
"#;

#[derive(serde::Serialize)]
struct BrowserState{open:bool,url:String,blocked:u64,downloads:Vec<BrowserDownload>}
#[derive(serde::Serialize,serde::Deserialize)]
struct BrowserUploadFile{name:String,#[serde(default)]mime:String,data:String}
#[derive(Clone,serde::Serialize)]
struct BrowserDownload{id:u64,label:String,url:String,name:String,path:String,state:String}
static BROWSER_TAB_LOCK:Mutex<()> = Mutex::new(());
// Folder chosen for each browser tab's downloads (the active conversation's Sandbox by default).
static BROWSER_DOWNLOAD_DIRS:LazyLock<Mutex<HashMap<String,PathBuf>>> = LazyLock::new(||Mutex::new(HashMap::new()));
// Every download started in the visible browser, so the UI and the agent can report where it landed.
static BROWSER_DOWNLOADS:LazyLock<Mutex<Vec<BrowserDownload>>> = LazyLock::new(||Mutex::new(Vec::new()));
static NEXT_DOWNLOAD_ID:AtomicU64 = AtomicU64::new(1);

fn browser_download_dir(label:&str,dir:Option<String>)->Result<(),String>{
 if let Some(raw)=dir{
  let trimmed=raw.trim();
  if !trimmed.is_empty(){
   let path=PathBuf::from(trimmed);
   if !path.is_absolute(){return Err("La carpeta de descargas debe ser una ruta absoluta.".into());}
   std::fs::create_dir_all(&path).map_err(|error|format!("No se pudo crear la carpeta de descargas: {error}"))?;
   BROWSER_DOWNLOAD_DIRS.lock().unwrap_or_else(|error|error.into_inner()).insert(label.to_string(),path);
  }else{
   BROWSER_DOWNLOAD_DIRS.lock().unwrap_or_else(|error|error.into_inner()).remove(label);
  }
 }
 Ok(())
}
fn allocate_download_path(dir:&PathBuf,name:&str,reserved:&[BrowserDownload])->PathBuf{
 let parsed=PathBuf::from(name);
 let stem=parsed.file_stem().and_then(|value|value.to_str()).unwrap_or("download");
 let extension=parsed.extension().and_then(|value|value.to_str()).unwrap_or("");
 for index in 0..10000{
  let file=if index==0{name.to_string()}else if extension.is_empty(){format!("{stem} ({index})")}else{format!("{stem} ({index}).{extension}")};
  let path=dir.join(file);
  let text=path.to_string_lossy();
  let taken=path.exists()||reserved.iter().any(|item|item.state=="downloading"&&item.path.eq_ignore_ascii_case(&text));
  if !taken{return path;}
 }
 dir.join(format!("{stem}-{}.{}",NEXT_DOWNLOAD_ID.fetch_add(1,Ordering::Relaxed),if extension.is_empty(){"bin"}else{extension}))
}
fn browser_download_name(url:&str,current:&PathBuf)->String{
 let clean=|value:&str|{let name:String=value.chars().map(|c|if c=='/'||c=='\\'||c==':'||c=='<'||c=='>'||c=='"'||c=='|'||c=='?'||c=='*'||(c as u32)<32{'_'}else{c}).collect();let trimmed=name.trim_matches(|c:char|c=='.'||c==' ').to_string();if trimmed.is_empty(){"download.bin".to_string()}else{trimmed.chars().take(160).collect()}};
 if let Some(name)=current.file_name().and_then(|value|value.to_str()){if !name.trim().is_empty(){return clean(name);}}
 if let Ok(parsed)=Url::parse(url){
  if let Some(segment)=parsed.path_segments().and_then(|parts|parts.filter(|part|!part.is_empty()).last()){if !segment.is_empty(){return clean(segment);}}
 }
 "download.bin".to_string()
}
fn browser_download_records(label:&str)->Vec<BrowserDownload>{
 BROWSER_DOWNLOADS.lock().unwrap_or_else(|error|error.into_inner()).iter().filter(|item|item.label==label).cloned().collect()
}
struct CoreState{child:Option<Child>,exiting:bool,startup:Option<std::thread::JoinHandle<()>>}

#[link(name="dwmapi")]
extern "system" {
 fn DwmSetWindowAttribute(hwnd:*mut std::ffi::c_void,attribute:u32,value:*const std::ffi::c_void,size:u32)->i32;
}
#[link(name="user32")]
extern "system" {
 fn FindWindowW(class:*const u16,name:*const u16)->*mut std::ffi::c_void;
 fn GetWindowThreadProcessId(hwnd:*mut std::ffi::c_void,pid:*mut u32)->u32;
 fn AllowSetForegroundWindow(pid:u32)->i32;
}
fn apply_taskbar_identity(window:&tauri::Window)->Result<(),String>{
 let hwnd=window.hwnd().map_err(|e|e.to_string())?;
 unsafe{
  use windows::Win32::System::Com::{CoCreateInstance,CLSCTX_INPROC_SERVER};
  use windows::Win32::UI::Shell::{ITaskbarList3,TaskbarList};
  let taskbar:ITaskbarList3=CoCreateInstance(&TaskbarList,None,CLSCTX_INPROC_SERVER).map_err(|e|e.to_string())?;
  taskbar.HrInit().map_err(|e|e.to_string())?;
  taskbar.SetThumbnailTooltip(windows::Win32::Foundation::HWND(hwnd.0),windows::core::w!("V-Agent")).map_err(|e|e.to_string())?;
 }
 Ok(())
}
fn caption_color(value:&str)->Result<u32,String>{
 if value.len()!=7||!value.starts_with('#'){return Err("Color de ventana no válido.".into());}
 let rgb=u32::from_str_radix(&value[1..],16).map_err(|_|"Color de ventana no válido.".to_string())?;
 Ok(((rgb>>16)&255)|(rgb&0xff00)|((rgb&255)<<16))
}
fn apply_window_appearance(window:&tauri::Window,dark:bool,background:&str,radius:u32)->Result<(),String>{
 let color=caption_color(background)?;
 window.set_theme(Some(if dark{tauri::Theme::Dark}else{tauri::Theme::Light})).map_err(|e|e.to_string())?;
 let hwnd=window.hwnd().map_err(|e|e.to_string())?;
 let linear=|channel:u32|{let c=channel as f64/255.;if c<=0.04045{c/12.92}else{((c+0.055)/1.055).powf(2.4)}};
 let luminance=0.2126*linear(color&255)+0.7152*linear((color>>8)&255)+0.0722*linear((color>>16)&255);
 let foreground=if luminance>0.179{0u32}else{0x00ffffffu32};
 let corners=if radius<=8{3u32}else{2u32};
 // Optional Windows 11 attributes. Older Windows retains the native light/dark fallback.
 for (attribute,value) in [(35u32,color),(36,foreground),(34,color),(33,corners)]{
  unsafe{DwmSetWindowAttribute(hwnd.0,attribute,&value as *const u32 as *const std::ffi::c_void,4);}
 }
 Ok(())
}
#[tauri::command]
fn window_appearance(app:AppHandle,dark:bool,background:String,radius:u32)->Result<(),String>{
 if radius>40{return Err("Redondez fuera de rango.".into());}
 let window=app.get_window("main").ok_or("No se encontró la ventana principal.")?;
 apply_window_appearance(&window,dark,&background,radius)
}

fn brand_icon(logo:&str)->Result<tauri::image::Image<'static>,String>{
 let rgba:&'static [u8]=match logo {
  "gold"=>include_bytes!("../icons/gold.rgba"),
  "silver"=>include_bytes!("../icons/silver.rgba"),
  "jade"=>include_bytes!("../icons/jade.rgba"),
  "blue"=>include_bytes!("../icons/blue.rgba"),
  "rose"=>include_bytes!("../icons/rose.rgba"),
  "ruby"=>include_bytes!("../icons/ruby.rgba"),
  "violet"=>include_bytes!("../icons/violet.rgba"),
  "ivory"=>include_bytes!("../icons/ivory.rgba"),
  "gold-light"=>include_bytes!("../icons/gold-light.rgba"),
  "silver-light"=>include_bytes!("../icons/silver-light.rgba"),
  "jade-light"=>include_bytes!("../icons/jade-light.rgba"),
  "blue-light"=>include_bytes!("../icons/blue-light.rgba"),
  "rose-light"=>include_bytes!("../icons/rose-light.rgba"),
  "ruby-light"=>include_bytes!("../icons/ruby-light.rgba"),
  "violet-light"=>include_bytes!("../icons/violet-light.rgba"),
  _=>return Err("Unknown application icon.".into()),
 };
 Ok(tauri::image::Image::new(rgba,64,64))
}
const BRAND_APP_ID:&str="local.valharness.preview";
fn brand_ico(logo:&str)->Result<&'static [u8],String>{
 match logo {
  "gold"=>Ok(include_bytes!("../icons/gold.ico")),
  "silver"=>Ok(include_bytes!("../icons/silver.ico")),
  "jade"=>Ok(include_bytes!("../icons/jade.ico")),
  "blue"=>Ok(include_bytes!("../icons/blue.ico")),
  "rose"=>Ok(include_bytes!("../icons/rose.ico")),
  "ruby"=>Ok(include_bytes!("../icons/ruby.ico")),
  "violet"=>Ok(include_bytes!("../icons/violet.ico")),
  "ivory"=>Ok(include_bytes!("../icons/ivory.ico")),
  "gold-light"=>Ok(include_bytes!("../icons/gold-light.ico")),
  "silver-light"=>Ok(include_bytes!("../icons/silver-light.ico")),
  "jade-light"=>Ok(include_bytes!("../icons/jade-light.ico")),
  "blue-light"=>Ok(include_bytes!("../icons/blue-light.ico")),
  "rose-light"=>Ok(include_bytes!("../icons/rose-light.ico")),
  "ruby-light"=>Ok(include_bytes!("../icons/ruby-light.ico")),
  "violet-light"=>Ok(include_bytes!("../icons/violet-light.ico")),
  _=>Err("Unknown application icon.".into()),
 }
}
fn brand_property(store:&windows::Win32::UI::Shell::PropertiesSystem::IPropertyStore,pid:u32,value:&str)->windows::core::Result<()>{
 use std::mem::ManuallyDrop;
 use windows::{core::{GUID,PWSTR},Win32::{Foundation::{E_OUTOFMEMORY,PROPERTYKEY},System::{Com::{CoTaskMemAlloc,StructuredStorage::{PROPVARIANT,PROPVARIANT_0,PROPVARIANT_0_0,PROPVARIANT_0_0_0}},Variant::VT_LPWSTR}}};
 let text:Vec<u16>=value.encode_utf16().chain(Some(0)).collect();
 // The store copies the value, but PROPVARIANT owns VT_LPWSTR memory on drop: never point it at a Rust buffer.
 let memory=unsafe{CoTaskMemAlloc(text.len()*2)}.cast::<u16>();
 if memory.is_null(){return Err(E_OUTOFMEMORY.into());}
 unsafe{std::ptr::copy_nonoverlapping(text.as_ptr(),memory,text.len());}
 let variant=PROPVARIANT{Anonymous:PROPVARIANT_0{Anonymous:ManuallyDrop::new(PROPVARIANT_0_0{vt:VT_LPWSTR,wReserved1:0,wReserved2:0,wReserved3:0,Anonymous:PROPVARIANT_0_0_0{pwszVal:PWSTR(memory)}})}};
 unsafe{store.SetValue(&PROPERTYKEY{fmtid:GUID::from_u128(0x9f4c2855_9f79_4b39_a8d0_e1d42de1d5f3),pid},&variant)}
}
fn refresh_brand_shortcuts(icon:&std::path::Path)->Result<(),String>{
 use windows::{core::{Interface,PCWSTR},Win32::{System::Com::{CoCreateInstance,IPersistFile,CLSCTX_INPROC_SERVER,STGM_READWRITE},UI::Shell::{IShellLinkW,ShellLink,PropertiesSystem::IPropertyStore,SHChangeNotify,SHCNE_UPDATEITEM,SHCNF_PATHW}}};
 let exe=std::env::current_exe().map_err(|e|e.to_string())?;let wanted=exe.to_string_lossy().to_lowercase();
 let mut folders=Vec::new();if let Some(home)=std::env::var_os("USERPROFILE"){folders.push(PathBuf::from(home).join("Desktop"));}
 if let Some(roaming)=std::env::var_os("APPDATA"){let base=PathBuf::from(roaming);folders.push(base.join("Microsoft/Internet Explorer/Quick Launch/User Pinned/TaskBar"));folders.push(base.join("Microsoft/Windows/Start Menu/Programs"));folders.push(base.join("Microsoft/Windows/Start Menu/Programs/V-Agent"));}
 let icon_w:Vec<u16>=icon.to_string_lossy().encode_utf16().chain(Some(0)).collect();
 for folder in folders{let Ok(files)=std::fs::read_dir(&folder)else{continue};for file in files.flatten(){let path=file.path();if path.extension().and_then(|v|v.to_str())!=Some("lnk"){continue;}
  let name=path.file_stem().unwrap_or_default().to_string_lossy().to_lowercase();if !folder.ends_with("TaskBar")&&!name.contains("v-agent")&&!name.contains("val agent"){continue;}
  let path_w:Vec<u16>=path.to_string_lossy().encode_utf16().chain(Some(0)).collect();
  unsafe{
   let link:IShellLinkW=CoCreateInstance(&ShellLink,None,CLSCTX_INPROC_SERVER).map_err(|e|e.to_string())?;let file:IPersistFile=link.cast().map_err(|e|e.to_string())?;
   if file.Load(PCWSTR(path_w.as_ptr()),STGM_READWRITE).is_err(){continue;}
   let mut target=[0u16;32768];if link.GetPath(&mut target,std::ptr::null_mut(),4).is_err(){continue;}
   let end=target.iter().position(|v|*v==0).unwrap_or(target.len());if String::from_utf16_lossy(&target[..end]).to_lowercase()!=wanted{continue;}
   link.SetIconLocation(PCWSTR(icon_w.as_ptr()),0).map_err(|e|e.to_string())?;
   let store:IPropertyStore=link.cast().map_err(|e|e.to_string())?;brand_property(&store,5,BRAND_APP_ID).map_err(|e|e.to_string())?;brand_property(&store,3,&format!("{},0",icon.display())).map_err(|e|e.to_string())?;store.Commit().map_err(|e|e.to_string())?;
   file.Save(PCWSTR(path_w.as_ptr()),true).map_err(|e|e.to_string())?;SHChangeNotify(SHCNE_UPDATEITEM,SHCNF_PATHW,Some(path_w.as_ptr().cast()),None);
  }
 }}Ok(())
}
fn apply_brand(window:&tauri::Window,logo:&str)->Result<(),String>{
 use windows::Win32::{Foundation::HWND,UI::Shell::PropertiesSystem::{IPropertyStore,SHGetPropertyStoreForWindow}};
 let icon=brand_icon(logo)?;let ico=brand_ico(logo)?;let folder=user_data().join("branding");std::fs::create_dir_all(&folder).map_err(|e|e.to_string())?;
 let path=folder.join(format!("val-agent-{logo}-minimal-v3.ico"));if std::fs::read(&path).ok().as_deref()!=Some(ico){std::fs::write(&path,ico).map_err(|e|e.to_string())?;}
 window.set_icon(icon).map_err(|e|e.to_string())?;
 unsafe{let native=window.hwnd().map_err(|e|e.to_string())?;let store:IPropertyStore=SHGetPropertyStoreForWindow(HWND(native.0)).map_err(|e|e.to_string())?;
  brand_property(&store,5,BRAND_APP_ID).map_err(|e|e.to_string())?;brand_property(&store,2,&format!("\"{}\"",std::env::current_exe().unwrap().display())).map_err(|e|e.to_string())?;
  brand_property(&store,4,"V-Agent").map_err(|e|e.to_string())?;brand_property(&store,3,&format!("{},0",path.display())).map_err(|e|e.to_string())?;
 }
 refresh_brand_shortcuts(&path)
}
#[tauri::command]
fn window_brand_icon(app:AppHandle,logo:String)->Result<(),String>{
 let window=app.get_window("main").ok_or("No se encontró la ventana principal.")?;apply_brand(&window,&logo)
}
#[tauri::command]
fn restart_app(app:AppHandle)->Result<(),String>{
 let exe=std::env::current_exe().map_err(|e|e.to_string())?;
 let pid=std::process::id();
 let escaped=exe.to_string_lossy().replace('\'',"''");
 let script=format!("try{{Wait-Process -Id {pid} -Timeout 12 -ErrorAction SilentlyContinue}}catch{{}}; Start-Sleep -Milliseconds 250; Start-Process -FilePath '{escaped}'");
 Command::new("powershell.exe").args(["-NoProfile","-WindowStyle","Hidden","-Command",&script]).creation_flags(0x08000000).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn().map_err(|e|e.to_string())?;
 app.exit(0);
 Ok(())
}

fn web_url(value:&str)->Result<Url,String>{
 let text=value.trim();
 if text.is_empty(){return Err("Escribe una dirección web.".into());}
 let text=if text.contains("://"){text.to_string()}else{format!("https://{text}")};
 let url=Url::parse(&text).map_err(|_|"Dirección web no válida.".to_string())?;
 if url.scheme()=="file"{
  let path=url.to_file_path().map_err(|_|"Ruta de archivo local no válida.".to_string())?;
  if !path.exists(){return Err("El archivo o carpeta local no existe.".into());}
  return Ok(url);
 }
 if !matches!(url.scheme(),"http"|"https"){return Err("Solo se permiten direcciones http, https o archivos locales.".into());}
 if app_origin(&url) {
  return Err("La propia interfaz de VAL no se abre dentro del navegador.".into());
 }
 Ok(url)
}
fn app_origin(url:&Url)->bool{
 url.port()==Some(19380)||matches!(url.host_str(),Some("tauri.localhost")|Some("asset.localhost"))
}
fn internal_navigation(url:&Url)->bool{!app_origin(url)}
fn valid_label(label:&str)->bool{
 label.len()>=7&&label.len()<=64&&label.starts_with("browser")&&label.chars().all(|value|value.is_ascii_alphanumeric()||value=='-'||value=='_')
}
fn tab(app:&AppHandle,label:&str)->Option<Webview>{if !valid_label(label){return None;}app.get_webview(label)}
fn tab_state(app:&AppHandle,label:&str)->BrowserState{
 if let Some(view)=tab(app,label){
  BrowserState{open:true,url:view.url().map(|url|url.to_string()).unwrap_or_default(),blocked:browser_adblock::blocked_count(),downloads:browser_download_records(label)}
 }else{BrowserState{open:false,url:String::new(),blocked:browser_adblock::blocked_count(),downloads:browser_download_records(label)}}
}
fn set_bounds(view:&Webview,x:f64,y:f64,w:f64,h:f64)->Result<(),String>{
 if ![x,y,w,h].iter().all(|value|value.is_finite()){return Err("Medidas de navegador no válidas.".into());}
 view.set_position(LogicalPosition::new(x.max(0.),y.max(0.))).map_err(|error|error.to_string())?;
 view.set_size(LogicalSize::new(w.clamp(200.,4000.),h.clamp(120.,4000.))).map_err(|error|error.to_string())?;
 Ok(())
}

#[tauri::command]
async fn browser_tab_open(app:AppHandle,label:String,url:String,x:f64,y:f64,w:f64,h:f64,visible:Option<bool>,incognito:Option<bool>)->Result<BrowserState,String>{
 let _open_guard=BROWSER_TAB_LOCK.lock().unwrap_or_else(|error|error.into_inner());
 if !valid_label(&label){return Err("Identificador de pestaña no válido.".into());}
 if ![x,y,w,h].iter().all(|value|value.is_finite()){return Err("Medidas de navegador no válidas.".into());}
 let target=web_url(&url)?;
 let show=visible.unwrap_or(true);
 if let Some(view)=tab(&app,&label){
  set_bounds(&view,x,y,w,h)?;
  view.navigate(target).map_err(|error|error.to_string())?;
  if show{let _=view.show();let _=view.set_focus();}else{let _=view.hide();}
 }else{
  let window=app.get_window("main").ok_or("No se encontró la ventana principal.")?;
  let app_handle=app.clone();
  let tab_label=label.clone();
  let view=window.add_child(
   WebviewBuilder::new(label.clone(),WebviewUrl::External(Url::parse("about:blank").map_err(|error|error.to_string())?))
     .incognito(incognito.unwrap_or(false))
     .on_navigation(|url|matches!(url.scheme(),"http"|"https"|"about"|"file")&&internal_navigation(url))
    .on_new_window(move|url,_features|{
     if matches!(url.scheme(),"http"|"https"|"file")&&internal_navigation(&url){
      if let Some(child)=tab(&app_handle,&tab_label){let _=child.navigate(url);}
     }
     tauri::webview::NewWindowResponse::Deny
    })
    // Downloads never interrupt the user with WebView2's multi-download prompt and land in the
    // folder chosen for this tab (the conversation's Sandbox by default) with unique names.
    .on_permission_request(|_,kind|match kind{
     PermissionKind::AutomaticDownloads=>PermissionResponse::Allow,
     _=>PermissionResponse::Default,
    })
    .on_download(|webview,event|{
     let label=webview.label().to_string();
     match event{
      DownloadEvent::Requested{url,destination}=>{
       let dir=BROWSER_DOWNLOAD_DIRS.lock().unwrap_or_else(|error|error.into_inner()).get(&label).cloned()
        .unwrap_or_else(||user_data().join("downloads"));
       let _=std::fs::create_dir_all(&dir);
       let name=browser_download_name(url.as_str(),destination);
       let mut items=BROWSER_DOWNLOADS.lock().unwrap_or_else(|error|error.into_inner());
       let path=allocate_download_path(&dir,&name,&items);
       let record=BrowserDownload{id:NEXT_DOWNLOAD_ID.fetch_add(1,Ordering::Relaxed),label:label.clone(),url:url.to_string(),name,path:path.to_string_lossy().into_owned(),state:"downloading".into()};
       items.push(record);
       *destination=path;
      }
      DownloadEvent::Finished{url,path,success}=>{
       let mut items=BROWSER_DOWNLOADS.lock().unwrap_or_else(|error|error.into_inner());
       if let Some(item)=items.iter_mut().rev().find(|item|item.label==label&&item.url==url.as_str()&&item.state=="downloading"){
        item.state=if success{"completed"}else{"failed"}.into();
        if success{if let Some(actual)=path{item.path=actual.to_string_lossy().into_owned();}}
       }
      }
      _=>{}
     }
     true
    })
    .initialization_script(BROWSER_DIALOG_SCRIPT)
    .initialization_script_for_all_frames(BROWSER_DIALOG_SCRIPT)
    .on_page_load(|webview,payload|{
     if matches!(payload.event(),PageLoadEvent::Finished){
      if let Some(script)=browser_adblock::page_script(payload.url().as_str()){let _=webview.eval(&script);}
     }
    }),
   LogicalPosition::new(x.max(0.),y.max(0.)),
   LogicalSize::new(w.clamp(200.,4000.),h.clamp(120.,4000.))
  ).map_err(|error|error.to_string())?;
  // Queue the Shields hook before the first real navigation. about:blank gives
  // the request handler time to attach, unlike starting directly at the target.
  view.with_webview(|webview|{
   if let Err(error)=browser_adblock::install(&webview){eprintln!("browser shields: {error}");}
  }).map_err(|error|error.to_string())?;
  view.navigate(target).map_err(|error|error.to_string())?;
  if show{let _=view.show();let _=view.set_focus();}else{let _=view.hide();}
 }
 Ok(tab_state(&app,&label))
}
#[tauri::command]
fn browser_tab_bounds(app:AppHandle,label:String,x:f64,y:f64,w:f64,h:f64)->Result<(),String>{
 let view=tab(&app,&label).ok_or("La pestaña del navegador no existe.")?;
 set_bounds(&view,x,y,w,h)
}
#[tauri::command]
fn browser_tab_show(app:AppHandle,label:String)->Result<BrowserState,String>{
 let view=tab(&app,&label).ok_or("La pestaña del navegador no existe.")?;
 view.show().map_err(|error|error.to_string())?;
 let _=view.set_focus();
 Ok(tab_state(&app,&label))
}
#[tauri::command]
fn browser_tab_hide(app:AppHandle,label:String)->Result<(),String>{
 if let Some(view)=tab(&app,&label){view.hide().map_err(|error|error.to_string())?;}
 Ok(())
}
#[tauri::command]
fn browser_tab_close(app:AppHandle,label:String)->Result<BrowserState,String>{
 let _close_guard=BROWSER_TAB_LOCK.lock().unwrap_or_else(|error|error.into_inner());
 if let Some(view)=tab(&app,&label){view.close().map_err(|error|error.to_string())?;}
 BROWSER_DOWNLOAD_DIRS.lock().unwrap_or_else(|error|error.into_inner()).remove(&label);
 Ok(BrowserState{open:false,url:String::new(),blocked:browser_adblock::blocked_count(),downloads:Vec::new()})
}
#[tauri::command]
fn browser_tab_state(app:AppHandle,label:String)->BrowserState{tab_state(&app,&label)}
#[tauri::command]
fn browser_tab_download_dir(label:String,dir:Option<String>)->Result<(),String>{
 if !valid_label(&label){return Err("Identificador de pestaña no válido.".into());}
 browser_download_dir(&label,dir)
}
#[tauri::command]
async fn browser_clear_history(app:AppHandle)->Result<(),String>{
 let view=app.get_webview("main").ok_or("No se encontró la ventana principal.")?;
 let (sender,receiver)=std::sync::mpsc::sync_channel(1);
 view.with_webview(move|webview|{
  let _=sender.send(browser_adblock::start_clear_browsing_history(&webview));
 }).map_err(|error|error.to_string())?;
 let completion=receiver.recv_timeout(Duration::from_secs(10)).map_err(|_|"No se pudo iniciar el borrado del historial.".to_string())??;
 match completion.recv_timeout(Duration::from_secs(25)){
  Ok(true)=>Ok(()),
  Ok(false)=>Err("WebView2 could not clear the browsing history.".into()),
  Err(_)=>Err("Clearing the browsing history timed out.".into()),
 }
}
#[tauri::command]
fn browser_tab_navigate(app:AppHandle,label:String,url:String,visible:Option<bool>)->Result<BrowserState,String>{
 let view=tab(&app,&label).ok_or("La pestaña del navegador no existe.")?;
 view.navigate(web_url(&url)?).map_err(|error|error.to_string())?;
 if visible.unwrap_or(true){let _=view.show();let _=view.set_focus();}else{let _=view.hide();}
 Ok(tab_state(&app,&label))
}
#[tauri::command]
fn browser_tab_back(app:AppHandle,label:String)->Result<BrowserState,String>{
 let view=tab(&app,&label).ok_or("La pestaña del navegador no existe.")?;
 view.eval("history.back()").map_err(|error|error.to_string())?;
 Ok(tab_state(&app,&label))
}
#[tauri::command]
fn browser_tab_forward(app:AppHandle,label:String)->Result<BrowserState,String>{
 let view=tab(&app,&label).ok_or("La pestaña del navegador no existe.")?;
 view.eval("history.forward()").map_err(|error|error.to_string())?;
 Ok(tab_state(&app,&label))
}
#[tauri::command]
fn browser_tab_reload(app:AppHandle,label:String)->Result<BrowserState,String>{
 let view=tab(&app,&label).ok_or("La pestaña del navegador no existe.")?;
 view.eval("location.reload()").map_err(|error|error.to_string())?;
 Ok(tab_state(&app,&label))
}
#[tauri::command(rename_all="snake_case")]
async fn browser_tab_dom(app:AppHandle,label:String,action:String,selector:Option<String>,text:Option<String>,key:Option<String>,script:Option<String>,max_chars:Option<usize>,files:Option<Vec<BrowserUploadFile>>)->Result<serde_json::Value,String>{
 const ACTIONS:[&str;8]=["snapshot","text","click","fill","press","eval","upload","scroll"];
 if !ACTIONS.contains(&action.as_str()){return Err("Unsupported browser action.".into());}
 let view=tab(&app,&label).ok_or("Browser tab does not exist.")?;
 if matches!(action.as_str(),"snapshot"|"text"){
  if let Ok(url)=view.url(){
   if let Some(script)=browser_adblock::page_script(url.as_str()){let _=view.eval(&script);}
  }
 }
 let args=serde_json::json!({"action":action,"selector":selector,"text":text,"key":key,"script":script,"maxChars":max_chars.unwrap_or(200_000).clamp(1000,300_000),"files":files.unwrap_or_default()}).to_string();
 let js=r#"(({action, selector, text, key, script, maxChars, files}) => {
  try {
    const clean = value => String(value == null ? '' : value).replace(/\s+/g, ' ').trim();
    const visible = (el, requireClick = false) => {
      if (!el || el.nodeType !== 1) return false;
      if (el.closest && el.closest('[hidden],[aria-hidden="true"],[inert],template,noscript,script,style')) return false;
      const win = el.ownerDocument.defaultView || window;
      const style = win.getComputedStyle(el);
      if (style.display === 'none' || style.visibility === 'hidden' || style.visibility === 'collapse') return false;
      if (parseFloat(style.opacity || '1') <= 0.01) return false;
      if (requireClick && style.pointerEvents === 'none') return false;
      const rect = el.getBoundingClientRect();
      if (rect.width < 2 || rect.height < 2) return false;
      const vw = win.innerWidth || document.documentElement.clientWidth || 1280;
      if (rect.right <= 0 || rect.left >= vw + 40) return false;
      return true;
    };
    const collectRoots = (root, out = []) => {
      if (!root) return out;
      out.push(root);
      for (const el of root.querySelectorAll('*')) {
        if (el.shadowRoot) collectRoots(el.shadowRoot, out);
        if (el.tagName === 'IFRAME' || el.tagName === 'FRAME') {
          try { if (el.contentDocument) collectRoots(el.contentDocument, out); } catch (e) {}
        }
      }
      return out;
    };
    const findEl = (sel, root = document) => {
      if (!root || !sel) return null;
      let hit = null;
      try { hit = root.querySelector(sel); } catch (e) { return null; }
      if (hit) return hit;
      for (const el of root.querySelectorAll('*')) {
        if (el.shadowRoot) { hit = findEl(sel, el.shadowRoot); if (hit) return hit; }
        if (el.tagName === 'IFRAME' || el.tagName === 'FRAME') {
          try { if (el.contentDocument) { hit = findEl(sel, el.contentDocument); if (hit) return hit; } } catch (e) {}
        }
      }
      return null;
    };
    if (action === 'scroll') {
      const dir = String(text || 'down').trim().toLowerCase();
      const step = Math.max(240, Math.round((window.innerHeight || 720) * 0.8));
      const maxY = Math.max(0, Math.round((document.documentElement.scrollHeight || 0) - (window.innerHeight || 0)));
      if (dir === 'top') window.scrollTo(0, 0);
      else if (dir === 'bottom') window.scrollTo(0, maxY);
      else if (dir === 'up') window.scrollBy(0, -step);
      else window.scrollBy(0, step);
      const y = Math.round(window.scrollY || 0);
      return {ok: true, scrolled: dir, scrollY: y, maxScrollY: maxY, atBottom: y >= Math.max(0, maxY - 12)};
    }
    if (action === 'snapshot' || action === 'text') {
      const roots = collectRoots(document);
      const hrefNow = String(location.href || '');
      const hostNow = String(location.hostname || '').toLowerCase();
      const isSearchHost = /(^|\.)(google\.|bing\.com|duckduckgo\.com)/.test(hostNow);
      const isImagesPage = isSearchHost && (/[?&](ia|iax)=images|[?&]udm=2\b|[?&]tbm=isch\b|\/images\/search/i.test(hrefNow));
      const mainSel = '#rso, #search, #b_results, .react-results--main, #links, #mw-content-text, main, [role="main"], article';
      const pickMain = () => {
        for (const s of ['#rso', '#search', '#b_results', '.react-results--main', '#mw-content-text', 'main', '[role="main"]', 'article']) {
          const el = document.querySelector(s);
          if (el && visible(el) && clean(el.innerText || '').length >= 160) return el;
        }
        return null;
      };
      const mainEl = pickMain();
      const findActiveModal = () => {
        const found = [];
        for (const r of roots) {
          for (const el of r.querySelectorAll('dialog[open],[aria-modal="true"],[role="dialog"],[role="alertdialog"]')) {
            if (!visible(el) || clean(el.innerText || '').length < 12) continue;
            const strictModal = el.tagName === 'DIALOG' || el.getAttribute('aria-modal') === 'true';
            const rect = el.getBoundingClientRect();
            if (!strictModal && (rect.width < 160 || rect.height < 48)) continue;
            found.push(el);
          }
        }
        return found.length ? found[found.length - 1] : null;
      };
      const activeModal = findActiveModal();
      const LINE_NOISE = /^(ir al contenido|skip to (main )?content|comentarios de accesibilidad|accessibility feedback|abrir menú|cerrar menú|open menu|close menu|me gusta|no me gusta|positive feedback|negative feedback|descartar promoción|traducir este resultado|translate this page|escanea el código qr.*|rewards|más tarde|ocultar contenidos|ocultar apariencia|alternar subsección .*|buscar con la voz|buscar con una imagen)$/i;
      const normalizeText = raw => {
        const lines = String(raw || '').split(/\r?\n/);
        const out = [];
        let prev = '';
        for (const line of lines) {
          const t = line.replace(/[\t\u00a0]+/g, ' ').replace(/ {2,}/g, ' ').trim();
          if (!t) {
            if (out.length && out[out.length - 1] !== '') out.push('');
            continue;
          }
          if (LINE_NOISE.test(t)) continue;
          if (t === prev && t.length < 80) continue;
          prev = t;
          out.push(t);
        }
        return out.join('\n').replace(/\n{3,}/g, '\n\n').trim();
      };
      const textParts = [], seenText = new Set();
      let modalText = '';
      const addChunk = raw => {
        let s = normalizeText(raw);
        if (modalText && s.includes(modalText)) s = s.replace(modalText, '').replace(/\n{3,}/g, '\n\n').trim();
        if (s && !seenText.has(s)) { seenText.add(s); textParts.push(s); }
      };
      if (activeModal) {
        modalText = normalizeText(activeModal.innerText).slice(0, 1200);
        if (modalText) {
          seenText.add(modalText);
          textParts.push('[Active dialog]\n' + modalText);
        }
      }
      const extractSerpText = root => {
        const SKIP = '#tads,#bottomads,[data-text-ad],[aria-label="Acerca de este resultado"],[aria-label="About this result"],li.b_ad,.b_ad,.b_rs,.b_pag,.b_tra,[data-tag="translate"],.b_prominentFocusLabel,[data-tag="ad"],[data-testid="ad"],.badge--ad,[data-testid="related-searches"],[data-testid="duck-ai"],[data-testid="feedback-prompt"],script,style,noscript,svg,template';
        const BLOCK = new Set(['DIV','P','LI','H1','H2','H3','H4','H5','H6','SECTION','ARTICLE','TR','DT','DD','BLOCKQUOTE','PRE','HEADER','FOOTER','UL','OL','TABLE']);
        const out = [];
        const walk = node => {
          if (!node) return;
          if (node.nodeType === 3) {
            const v = node.nodeValue;
            if (v) out.push(v.trim() ? v : ' ');
            return;
          }
          if (node.nodeType !== 1) return;
          if (node.matches && node.matches(SKIP)) return;
          if (!visible(node)) return;
          if (node.tagName === 'BR') { out.push('\n'); return; }
          const isBlock = BLOCK.has(node.tagName);
          if (isBlock) out.push('\n');
          for (const ch of node.childNodes) walk(ch);
          if (isBlock) out.push('\n');
        };
        walk(root);
        return out.join('');
      };
      if (mainEl) {
        addChunk(isSearchHost ? extractSerpText(mainEl) : mainEl.innerText);
      } else {
        addChunk(document.body ? document.body.innerText : '');
      }
      for (const r of roots.slice(1)) {
        if (r.host && r.host.shadowRoot === r) {
          if (!visible(r.host)) continue;
          for (const child of r.childNodes) {
            if (child.nodeType === 1 && !['SCRIPT','STYLE','TEMPLATE'].includes(child.tagName) && visible(child)) {
              addChunk(child.innerText || child.textContent);
            } else if (child.nodeType === 3) {
              addChunk(child.nodeValue);
            }
          }
        } else if (r.body) {
          addChunk(r.body.innerText);
        }
      }
      let pageText = textParts.join('\n\n').slice(0, maxChars);
      const items = [];
      const images = [];
      if (action === 'snapshot' && isImagesPage) {
        const seenImg = new Set();
        const scope = mainEl || document;
        const isFavicon = (im, src) => /\/ip3\/.*\.ico|favicon/i.test(src) || ((im.naturalWidth || 0) > 0 && (im.naturalWidth || 0) <= 64 && (im.naturalHeight || 0) <= 64);
        for (const a of scope.querySelectorAll('a[href]')) {
          if (images.length >= 16) break;
          if (!visible(a)) continue;
          const rawHref = String(a.href || '');
          if (!/^https?:/i.test(rawHref) || /\/(images\/search\?q=|search\?q=)/i.test(rawHref)) continue;
          const card = a.closest('figure,li,article') || a.parentElement?.parentElement || a.parentElement;
          const imgs = [...a.querySelectorAll('img'), ...(card ? card.querySelectorAll('img') : [])];
          let bestImg = null, bestSrc = '', bestArea = -1;
          for (const im of imgs) {
            let s = String(im.currentSrc || im.src || im.getAttribute('data-src') || '');
            if (!/^https?:/i.test(s) || isFavicon(im, s)) continue;
            const area = (im.naturalWidth || im.width || 1) * (im.naturalHeight || im.height || 1);
            if (area > bestArea) { bestArea = area; bestImg = im; bestSrc = s; }
          }
          if (!bestImg) continue;
          const alt = clean(bestImg.getAttribute('alt') || a.getAttribute('title') || a.innerText || '').slice(0, 110);
          if (!alt && !bestSrc) continue;
          const keyUrl = rawHref.split('#')[0];
          if (seenImg.has(keyUrl)) continue;
          seenImg.add(keyUrl);
          try {
            const u = new URL(bestSrc);
            if (u.hostname.endsWith('duckduckgo.com') && u.pathname.startsWith('/iu/') && u.searchParams.get('u')) {
              bestSrc = u.searchParams.get('u');
            }
          } catch (e) {}
          const entry = {title: alt || 'Image', url: rawHref.slice(0, 260)};
          if (bestSrc) entry.image = bestSrc.slice(0, 260);
          if (bestImg.naturalWidth > 64 && bestImg.naturalHeight > 64) entry.size = bestImg.naturalWidth + 'x' + bestImg.naturalHeight;
          images.push(entry);
        }
      }
      if (action === 'snapshot') {
        for (const r of roots) r.querySelectorAll('[data-val-ref]').forEach(el => el.removeAttribute('data-val-ref'));
        const token = 'v' + (Date.now() % 1679616).toString(36);
        const NOISE_LABEL = /^(|button|submit|men[uú]|more|m[aá]s|more options|m[aá]s opciones|abrir men[uú]|cerrar men[uú]|open menu|close menu|\.\.\.|•••|ir al contenido|skip to (main )?content|comentarios de accesibilidad|accessibility feedback|buscar con la voz|search by voice|b[uú]squeda por voz|voice search|buscar con una imagen|search by image|b[uú]squeda por im[aá]genes?|google lens|visual search|b[uú]squeda visual|acerca de este resultado|about this result|acceder|compartir|share|configuraci[oó]n|settings|borrar|clear|ir a google|enviar comentarios|send feedback|ver todos|ver todo|see all|traducir esta p[aá]gina|ver original.*|preguntas relacionadas|b[uú]squedas relacionadas|related searches|explorar m[aá]s|explore more|recompensas|buscar con copilot|asistente de b[uú]squeda|assist|cualquier momento|any time|all regions|safe ?search.*|guardar|save|copiar v[ií]nculo|agregar im[aá]genes y creaci[oó]n con ia|microsoft rewards|escanea el c[oó]digo qr.*|me gusta|no me gusta|positive feedback|negative feedback|descartar promoci[oó]n|duck\.ai|expand duck\.ai.*|.*search assist.*|modo de ia|ai mode|copilot|m[aá]s informaci[oó]n sobre el resumen de ia|copiar al portapapeles|copy to clipboard|acciones para este sitio|site actions|nunca|a la carta|a veces|a menudo|navegador (ios|android|mac|windows)|descargar navegador|extensiones de navegador|buscar dominio .*|buscar noticias de .*|search domain .*|ver resultados solo de .*|only show results from .*|iniciar sesi[oó]n|sign in|crear una cuenta|create account|donaciones|donate|privacidad|privacy|t[eé]rminos|terms|comentarios|feedback|traducir este resultado|translate this page|ocultar contenidos|ocultar apariencia|alternar subsecci[oó]n .*|configuraci[oó]n de b[uú]squeda|configuraciones y v[ií]nculos r[aá]pidos|privado|todas las regiones|b[uú]squeda segura.*|en cualquier momento|im[aá]genes de ia.*|todos los tama[nñ]os|todos los colores|todos los tipos|todos los dise[nñ]os|todas las licencias|moderada|mostrar u ocultar filtros|p[aá]gina de inicio|temas|ajustes|duckduckgo home|crear|colecciones)$/i;
        const TAB_LABEL = /^(todo|all|web|im[aá]genes|images|noticias|news|v[ií]deos|videos|mapas|maps|libros|books|shopping|compras)$/i;
        const PAGE_LABEL = /^(siguiente|next|anterior|previous|m[aá]s resultados|more results|[0-9]{1,2})$/i;
        const GENERIC_LINK = /^(m[aá]s informaci[oó]n|learn more|read more|ver m[aá]s|show more|https?:\/\/.+|[a-z0-9.-]+\.[a-z]{2,}\s*(›.*)?)$/i;
        const canonicalHref = raw => {
          const s = String(raw || '').trim();
          if (!s || /^(javascript|data|mailto|tel):/i.test(s)) return '';
          try {
            const u = new URL(s);
            u.hash = '';
            return u.toString();
          } catch (e) { return s; }
        };
        const nodes = [];
        for (const r of roots) {
          for (const el of r.querySelectorAll('a[href],button,input,select,textarea,[role=button],[role=link],[role=tab],[role=textbox],[contenteditable=true],[onclick]')) {
            nodes.push(el);
          }
        }
        const tier0 = [], tier1 = [], tier2 = [], tier3 = [];
        const byHref = new Map();
        const scoreLabel = txt => {
          if (!txt) return 0;
          if (GENERIC_LINK.test(txt)) return 10;
          return 30 + Math.min(txt.length, 80);
        };
        for (const el of nodes) {
          if (tier0.length + tier1.length + tier2.length + tier3.length >= 200) break;
          if (!visible(el, true)) continue;
          const tag = el.tagName.toLowerCase();
          const role = clean(el.getAttribute('role') || '').toLowerCase();
          const rawType = clean(el.getAttribute('type') || role || '');
          const typeLower = rawType.toLowerCase();
          if (tag === 'input' && typeLower === 'hidden') continue;
          const rawLabel = clean(el.getAttribute('aria-label') || el.getAttribute('title') || el.innerText || el.getAttribute('value') || el.getAttribute('placeholder') || '');
          const label = rawLabel.slice(0, 120);
          const name = clean(el.getAttribute('name') || '');
          const inModal = Boolean(activeModal && activeModal.contains(el));
          const isInput = tag === 'input' || tag === 'textarea' || tag === 'select' || el.isContentEditable || role === 'textbox' || role === 'combobox' || role === 'searchbox';
          if (inModal) {
            if (!isInput && /^(|button|submit|\.\.\.|•••)$/i.test(label)) continue;
          } else if (!isInput && NOISE_LABEL.test(label)) {
            continue;
          }
          if (tag === 'a' && !label && !name) continue;
          const rawHref = el.href ? String(el.href) : '';
          const isJsHref = /^javascript:/i.test(rawHref.trim());
          if (tag === 'a' && isJsHref && !label) continue;
          const isRedirectHref = /\/ck\/a|\/url\?|\/l\/\?uddg=/i.test(rawHref);
          const href = isJsHref ? '' : rawHref.slice(0, isRedirectHref ? 1000 : 300);
          if (!inModal && isSearchHost && tag === 'a' && /accounts\.google\.com|policies\.google\.com|support\.google\.com\/websearch|google\.com\/(preferences|intl\/)|about\.google|myactivity\.google\.com|translate\.google\.com\/translate|bing\.com\/(account|rewards|chat|copilotsearch)|go\.microsoft\.com\/fwlink|privacy\.microsoft\.com|bingapp\.microsoft\.com|apps\.apple\.com|play\.google\.com|insideduckduckgo\.substack|duckduckgo\.com\/(mac|windows|settings|duckduckgo-help|compare-privacy|email|newsletter|blog|collaborations|updates|pro|app|about|privacy|terms|spread|donations)|copilotsearch|ia=chat/i.test(href)) continue;
          const inNavChrome = Boolean(el.closest && el.closest('nav,aside,footer,[role="navigation"],[role="complementary"],[role="contentinfo"],.vector-appearance,.vector-toc'));
          const inMain = Boolean(mainEl && mainEl.contains(el)) || (!inNavChrome && Boolean(el.closest && el.closest(mainSel)));
          const isSearchInput = isInput && (typeLower === 'search' || typeLower === 'combobox' || name === 'q' || /search|buscar/i.test(label));
          const isSearchTab = (role === 'tab' || (isSearchHost && tag === 'a' && TAB_LABEL.test(label)));
          const isPagination = PAGE_LABEL.test(label) && (tag === 'a' || tag === 'button');
          const isImageFilterChip = !inModal && isImagesPage && (
            (tag === 'a' && /\/images\/search\?q=/i.test(href)) ||
            (tag === 'button' && !inMain) ||
            (tag === 'button' && label.length < 30 && !PAGE_LABEL.test(label))
          );
          if (href && !isSearchTab && !inModal) {
            const canon = canonicalHref(href);
            if (canon && byHref.has(canon)) {
              const prev = byHref.get(canon);
              if (scoreLabel(label) > scoreLabel(prev.label)) {
                prev.el = el; prev.label = label; prev.tag = tag; prev.type = rawType; prev.name = name; prev.href = href;
              }
              continue;
            }
          }
          const cand = {el, tag, type: rawType, label, name, href, disabled: !!el.disabled, checked: !!el.checked};
          if (href && !isSearchTab && !inModal) {
            const canon = canonicalHref(href);
            if (canon) byHref.set(canon, cand);
          }
          if (inModal) tier0.push(cand);
          else if (isSearchInput || isSearchTab || isPagination) tier1.push(cand);
          else if (isImageFilterChip) tier3.push(cand);
          else if (inMain || (isInput && !inNavChrome)) tier2.push(cand);
          else tier3.push(cand);
        }
        const picked = [...tier0.slice(0, 14), ...tier1.slice(0, 16), ...tier2.slice(0, 32), ...tier3.slice(0, 8)].slice(0, 48);
        let count = 0;
        for (const c of picked) {
          const ref = token + '-' + (count + 1);
          c.el.setAttribute('data-val-ref', ref);
          const item = {selector: '[data-val-ref="' + ref + '"]', tag: c.tag};
          if (c.type && c.type.toLowerCase() !== c.label.toLowerCase() && !(c.tag === 'button' && c.type.toLowerCase() === 'button')) item.type = c.type;
          if (c.label) item.text = c.label;
          if (c.name && c.name.toLowerCase() !== c.label.toLowerCase()) item.name = c.name;
          if (c.href) item.href = c.href;
          if (c.disabled) item.disabled = true;
          if (c.checked) item.checked = true;
          items.push(item);
          count += 1;
        }
      }
      if (action === 'snapshot') {
        try {
          const records = Array.isArray(window.__valBrowserDialogs) ? window.__valBrowserDialogs.splice(0, 30) : [];
          if (records.length) {
            pageText = 'Browser dialogs (auto-handled):\n' + records.map(d =>
              '- ' + d.kind + (d.result ? ' [' + d.result + ']' : '') + ': ' + clean(d.message).slice(0, 400)
            ).join('\n') + '\n\n' + pageText;
          }
        } catch (e) {}
      }
      let cleanHtml = '';
      if (!isSearchHost && document.body) {
        try {
          const clone = document.body.cloneNode(true);
          clone.querySelectorAll('script,style,noscript,svg,template,iframe,canvas,nav,footer,aside,[role="navigation"],[role="contentinfo"],[role="complementary"],[aria-hidden="true"],[hidden],.reflist,.references,.navbox,.mw-editsection,.authority-control,.catlinks,[class*="cookie"],[id*="cookie"],[class*="newsletter"],[class*="related"],[class*="comment"],[class*="share-"]').forEach(n => n.remove());
          cleanHtml = String(clone.innerHTML || '').slice(0, 450000);
        } catch (e) {}
      }
      const out = {ok: true, title: document.title, url: location.href, text: pageText, items};
      if (cleanHtml) out.html = cleanHtml;
      if (images.length) out.images = images;
      return out;
    }
    if (action === 'eval') {
      const raw = eval(script);
      let value = raw === undefined ? null : raw;
      try { JSON.stringify(value); } catch { value = String(raw); }
      return {ok: true, value};
    }
    let el = null;
    if (selector) {
      el = findEl(selector);
      if (!el) return {ok: false, error: 'Element not found: ' + selector};
      el.scrollIntoView({block: 'center', inline: 'center'});
    } else if (action !== 'press') {
      return {ok: false, error: 'Missing selector.'};
    }
    if (action === 'upload') {
      if (el.tagName !== 'INPUT' || (el.type || '').toLowerCase() !== 'file') {
        return {ok: false, error: 'Selector must point to an <input type="file"> element from snapshot.'};
      }
      if (el.disabled) return {ok: false, error: 'The file input is disabled.'};
      if (!Array.isArray(files) || !files.length) return {ok: false, error: 'No files were supplied for upload.'};
      if (files.length > 1 && !el.multiple) return {ok: false, error: 'This file input accepts only one file.'};
      const chosen = [];
      for (const item of files) {
        if (!item || typeof item.name !== 'string' || !item.name || typeof item.data !== 'string') {
          return {ok: false, error: 'Invalid upload file data.'};
        }
        let binary;
        try { binary = atob(item.data); } catch (error) { return {ok: false, error: 'Invalid base64 data for ' + item.name + '.'}; }
        const bytes = new Uint8Array(binary.length);
        for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
        chosen.push(new File([bytes], item.name, {type: item.mime || 'application/octet-stream'}));
      }
      const transfer = new DataTransfer();
      for (const file of chosen) transfer.items.add(file);
      el.files = transfer.files;
      el.dispatchEvent(new Event('input', {bubbles: true}));
      el.dispatchEvent(new Event('change', {bubbles: true}));
      return {ok: true, uploaded: true, multiple: !!el.multiple,
              files: chosen.map(file => ({name: file.name, size: file.size, type: file.type}))};
    }
    if (action === 'click') {
      el.focus({preventScroll: true});
      const link = el.closest ? el.closest('a[href]') : null;
      const hadTarget = link ? link.getAttribute('target') : null;
      if (link && hadTarget && hadTarget !== '_self') link.setAttribute('target', '_self');
      el.click();
      if (link && hadTarget) link.setAttribute('target', hadTarget);
      return {ok: true, clicked: true, tag: el.tagName.toLowerCase()};
    }
    if (action === 'fill') {
      if (el.tagName === 'INPUT' && (el.type || '').toLowerCase() === 'file') {
        return {ok: false, error: 'For a file input use action="upload" with this selector and paths.'};
      }
      const value = text == null ? '' : text;
      el.focus({preventScroll: true});
      if (el.isContentEditable) {
        el.textContent = value;
        el.dispatchEvent(new InputEvent('input', {bubbles: true, inputType: 'insertText', data: value}));
        el.dispatchEvent(new Event('change', {bubbles: true}));
        return {ok: true, filled: true, value: String(el.textContent).slice(0, 200)};
      }
      if (el.tagName === 'SELECT') {
        const wanted = String(value).trim();
        const norm = raw => clean(raw).toLowerCase();
        const options = Array.from(el.options || []);
        const titleOf = option => clean(option.label || option.textContent || option.value || '');
        const findOption = raw => options.find(option => option.value === raw)
          || options.find(option => norm(titleOf(option)) === norm(raw))
          || options.find(option => norm(option.value) === norm(raw));
        const asked = el.multiple ? String(value).split('|').map(part => part.trim()).filter(Boolean) : [value];
        const chosen = asked.map(findOption);
        if (!chosen.length || chosen.some(option => !option)) {
          return {ok: false, error: 'No option matches "' + wanted + '". Available: ' + options.map(option => titleOf(option) + '=' + option.value).join(' | ').slice(0, 700)};
        }
        if (el.multiple) {
          for (const option of options) option.selected = chosen.includes(option);
        } else {
          const setter = Object.getOwnPropertyDescriptor(el.ownerDocument.defaultView.HTMLSelectElement.prototype, 'value')?.set;
          if (setter) setter.call(el, chosen[0].value); else el.value = chosen[0].value;
        }
        el.dispatchEvent(new Event('input', {bubbles: true}));
        el.dispatchEvent(new Event('change', {bubbles: true}));
        return {ok: true, filled: true, value: String(el.value).slice(0, 200), text: chosen.map(titleOf).join(' | ').slice(0, 240)};
      }
      if (el.tagName === 'INPUT' && ['checkbox', 'radio'].includes((el.type || '').toLowerCase())) {
        const flag = String(value).trim().toLowerCase();
        const toggles = /^(true|1|yes|on|checked)$/.test(flag);
        if (!toggles && !/^(false|0|no|off|unchecked)$/.test(flag)) {
          return {ok: false, error: 'For checkboxes and radios use action="click", or action="fill" with text="true" or "false".'};
        }
        if (el.checked !== toggles) el.click(); else { el.checked = toggles; el.dispatchEvent(new Event('change', {bubbles: true})); }
        return {ok: true, filled: true, checked: !!el.checked};
      }
      const w = el.ownerDocument.defaultView || window;
      const proto = el instanceof w.HTMLTextAreaElement ? w.HTMLTextAreaElement.prototype : el instanceof w.HTMLSelectElement ? w.HTMLSelectElement.prototype : w.HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
      if (setter) setter.call(el, value); else el.value = value;
      el.dispatchEvent(new Event('input', {bubbles: true}));
      el.dispatchEvent(new Event('change', {bubbles: true}));
      return {ok: true, filled: true, value: String(el.value).slice(0, 200)};
    }
    if (action === 'press') {
      const pressed = key || 'Enter';
      /* selector is optional for press: without it the key goes to the focused control (or the page). */
      const target = el || (document.activeElement && document.activeElement !== document.documentElement
        ? document.activeElement : (document.body || document.documentElement));
      if (el) el.focus({preventScroll: true});
      else if (target && target !== document.body && typeof target.focus === 'function') target.focus({preventScroll: true});
      const keyCodes = {Enter: 13, Escape: 27, Tab: 9, Backspace: 8, ArrowUp: 38, ArrowDown: 40, ArrowLeft: 37, ArrowRight: 39};
      const code = pressed.length === 1 && /[a-z]/i.test(pressed) ? ('Key' + pressed.toUpperCase()) : pressed;
      const keyCode = keyCodes[pressed] ?? (pressed.length === 1 ? pressed.toUpperCase().charCodeAt(0) : 0);
      const options = {key: pressed, code, keyCode, which: keyCode, bubbles: true, cancelable: true};
      const notPrevented = target.dispatchEvent(new KeyboardEvent('keydown', options));
      target.dispatchEvent(new KeyboardEvent('keypress', options));
      target.dispatchEvent(new KeyboardEvent('keyup', options));
      let submitted = false;
      const textEntry = target.tagName === 'TEXTAREA' || target.isContentEditable === true;
      if (pressed === 'Enter' && notPrevented && !textEntry) {
        const form = target.form || (target.closest && target.closest('form'));
        if (form) {
          try { form.requestSubmit(); submitted = true; } catch (error) {}
        } else {
          const scope = (target.closest && target.closest('form')) || target.parentElement;
          const button = scope ? scope.querySelector('button[type=submit], button:not([type]), input[type=submit], [role=button]') : null;
          if (button) { button.click(); submitted = true; }
        }
      }
      return {ok: true, pressed: true, submitted};
    }
    return {ok: false, error: 'Unsupported browser action.'};
  } catch (error) {
    return {ok: false, error: String(error && error.stack || error)};
  }
})(__ARGS__)"#
 .replacen("__ARGS__",&args,1);
 let (sender,receiver)=std::sync::mpsc::channel::<String>();
 view.eval_with_callback(js,move|value|{let _=sender.send(value);}).map_err(|error|error.to_string())?;
 let value=tauri::async_runtime::spawn_blocking(move||receiver.recv_timeout(Duration::from_secs(15))).await
  .map_err(|_|"Browser did not respond.".to_string())?
  .map_err(|_|"Browser timed out.".to_string())?;
 serde_json::from_str(&value).map_err(|error|format!("Invalid browser response: {error}"))
}

fn status(port:u16)->Option<serde_json::Value>{
 let addr:SocketAddr=format!("127.0.0.1:{port}").parse().ok()?;
 let mut socket=TcpStream::connect_timeout(&addr,Duration::from_millis(200)).ok()?;
 socket.set_read_timeout(Some(Duration::from_millis(800))).ok()?;
 socket.write_all(b"GET /api/harness/state HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n").ok()?;
 // The state lists every API connection with its models: 32 KB cut it short for a provider with hundreds of
 // models, the JSON did not parse, and a running core was taken for none (a second one was started for nothing).
 let mut bytes=Vec::new();socket.take(4<<20).read_to_end(&mut bytes).ok()?;
 let text=String::from_utf8(bytes).ok()?;let body=text.split_once("\r\n\r\n")?.1;
 let value:serde_json::Value=serde_json::from_str(body).ok()?;
 if value["product"]=="VALAgent" || value["product"]=="VALHarness" || value["product"]=="V-Agent"{Some(value)}else{None}
}

fn core_path()->Option<PathBuf>{
 let exe=std::env::current_exe().ok()?;let folder=exe.parent()?;
 for path in [folder.join("core/v-agent-core.exe"),folder.join("core/strata-core.exe"),folder.join("backend/strata-core.exe")]{if path.is_file(){return Some(path)}}
 None
}

fn user_data()->PathBuf{
 let exe=std::env::current_exe().unwrap();let folder=exe.parent().unwrap();
 let config=folder.join("val-portable.json");
 if let Ok(text)=std::fs::read_to_string(config){if let Ok(value)=serde_json::from_str::<serde_json::Value>(&text){if let Some(path)=value["data_dir"].as_str(){let p=folder.join(path);let _=std::fs::create_dir_all(&p);return p}}}
 let p=PathBuf::from(std::env::var_os("LOCALAPPDATA").unwrap_or_default()).join("V-Agent-Data");let _=std::fs::create_dir_all(&p);p
}

// Open only a previously validated conversation workspace, never an arbitrary path.
#[link(name="shell32")]
extern "system" {
 fn ShellExecuteW(hwnd:*mut std::ffi::c_void,operation:*const u16,file:*const u16,parameters:*const u16,directory:*const u16,show:i32)->isize;
}
#[tauri::command]
fn open_sandbox_folder(app:AppHandle,conversation_id:String)->Result<(),String>{
 if conversation_id.is_empty()||conversation_id.len()>80||!conversation_id.bytes().all(|b|b.is_ascii_lowercase()||b.is_ascii_digit()||b==b'_'||b==b'-')||!conversation_id.as_bytes()[0].is_ascii_alphanumeric(){return Err("Identificador de conversación no válido.".into());}
 let base=user_data().join("workspaces/conversations");
 let root=std::fs::canonicalize(&base).map_err(|_|"No existe la carpeta del Sandbox.".to_string())?;
 let dir=std::fs::canonicalize(base.join(&conversation_id)).map_err(|_|"No existe la carpeta de esta conversación.".to_string())?;
 if dir.parent()!=Some(root.as_path())||!dir.is_dir(){return Err("La carpeta del Sandbox no es válida.".into());}
 show_folder(&app,&base.join(&conversation_id))
}

#[tauri::command]
fn open_engine_folder(app:AppHandle,folder:String)->Result<(),String>{
 let dir=match folder.as_str(){
  "bundled"=>std::env::current_exe().map_err(|e|e.to_string())?.parent().ok_or("No se encontró la carpeta del ejecutable.")?.join("core/lib/runtime"),
  "updates"=>user_data().join("engine-updates"),
  // The agent's skills folder: SKILL.md documents it loads on demand. Created when missing.
  "skills"=>{
   let dir=user_data().join("skills");
   if !dir.exists(){let _=std::fs::create_dir_all(&dir);}
   dir
  },
  // The models folder: the one chosen in the Models window (hub.json), else the default. Created when missing,
  // and opened only if it is a folder (never a file named there).
  "models"=>{
   let data=user_data();
   let chosen=std::fs::read_to_string(data.join("hub.json")).ok().and_then(|text|serde_json::from_str::<serde_json::Value>(&text).ok())
    .and_then(|value|value["folder"].as_str().map(PathBuf::from)).filter(|path|path.is_absolute());
   let dir=chosen.unwrap_or_else(||data.join("models"));
   if !dir.exists(){let _=std::fs::create_dir_all(&dir);}
   dir
  },
  _=>return Err("Carpeta desconocida.".into()),
 };
 if !dir.is_dir(){return Err(if folder=="models"{"La carpeta de modelos no está disponible."}else{"La carpeta de motores no está disponible."}.into());}
 show_folder(&app,&dir)
}

fn show_folder(app:&AppHandle,dir:&std::path::Path)->Result<(),String>{
 let file:Vec<u16>=dir.as_os_str().to_string_lossy().encode_utf16().chain(Some(0)).collect();
 let class:Vec<u16>="Shell_TrayWnd".encode_utf16().chain(Some(0)).collect();
 let owner=app.get_window("main").ok_or("No se encontró la ventana principal.")?.hwnd().map_err(|e|e.to_string())?;
 unsafe{
  // Explorer often reuses its existing process. Permit that process to take focus.
  let tray=FindWindowW(class.as_ptr(),std::ptr::null());let mut pid=0u32;
  if !tray.is_null(){GetWindowThreadProcessId(tray,&mut pid);if pid!=0{AllowSetForegroundWindow(pid);}}
  let result=ShellExecuteW(owner.0,std::ptr::null(),file.as_ptr(),std::ptr::null(),std::ptr::null(),1);
  if result<=32{return Err(format!("No se pudo abrir la carpeta (Windows {result})."));}
 }
 Ok(())
}

#[tauri::command]
async fn save_export_file(app:AppHandle,filename:String,content:String)->Result<Option<String>,String>{
 let owner=app.get_window("main").ok_or("No se encontró la ventana principal.")?.hwnd().map_err(|e|e.to_string())?.0 as isize;
 let chosen=tauri::async_runtime::spawn_blocking(move ||->Result<Option<PathBuf>,String>{
  use windows::{core::{PCWSTR,PWSTR},Win32::{Foundation::HWND,UI::Controls::Dialogs::{CommDlgExtendedError,GetSaveFileNameW,OFN_EXPLORER,OFN_NOCHANGEDIR,OFN_OVERWRITEPROMPT,OFN_PATHMUSTEXIST,OPENFILENAMEW}}};
  let raw_name=std::path::Path::new(&filename).file_name().and_then(|v|v.to_str()).unwrap_or("export.json");
  let clean_name:String=raw_name.chars().map(|c|if matches!(c,'<'|'>'|':'|'"'|'/'|'\\'|'|'|'?'|'*')||c.is_control(){'-'}else{c}).collect();
  let final_name=if clean_name.trim_matches('.').is_empty(){"export.json"}else{clean_name.as_str()};
  let ext=std::path::Path::new(final_name).extension().and_then(|v|v.to_str()).unwrap_or("json");
  let mut buf=[0u16;4096];
  let name_u16:Vec<u16>=final_name.encode_utf16().collect();
  let copy_len=name_u16.len().min(buf.len()-1);
  buf[..copy_len].copy_from_slice(&name_u16[..copy_len]);
  let filter_str=if ext.eq_ignore_ascii_case("json"){"JSON (*.json)\0*.json\0All files (*.*)\0*.*\0\0"}else{"Text (*.txt)\0*.txt\0All files (*.*)\0*.*\0\0"};
  let filter_u16:Vec<u16>=filter_str.encode_utf16().collect();
  let def_ext_u16:Vec<u16>=ext.encode_utf16().chain(Some(0)).collect();
  let init_dir=std::env::var_os("USERPROFILE").map(|h|PathBuf::from(h).join("Downloads")).filter(|p|p.is_dir());
  let init_u16:Option<Vec<u16>>=init_dir.map(|p|p.as_os_str().to_string_lossy().encode_utf16().chain(Some(0)).collect());
  let mut ofn=OPENFILENAMEW::default();
  ofn.lStructSize=std::mem::size_of::<OPENFILENAMEW>() as u32;
  ofn.hwndOwner=HWND(owner as *mut std::ffi::c_void);
  ofn.lpstrFilter=PCWSTR(filter_u16.as_ptr());
  ofn.nFilterIndex=1;
  ofn.lpstrFile=PWSTR(buf.as_mut_ptr());
  ofn.nMaxFile=buf.len() as u32;
  ofn.lpstrInitialDir=init_u16.as_ref().map(|v|PCWSTR(v.as_ptr())).unwrap_or(PCWSTR::null());
  ofn.Flags=OFN_EXPLORER|OFN_NOCHANGEDIR|OFN_OVERWRITEPROMPT|OFN_PATHMUSTEXIST;
  ofn.lpstrDefExt=PCWSTR(def_ext_u16.as_ptr());
  let ok=unsafe{GetSaveFileNameW(&mut ofn)}.as_bool();
  if !ok{
   let err=unsafe{CommDlgExtendedError()}.0;
   if err==0{return Ok(None);}
   return Err("No se pudo abrir el diálogo para guardar el archivo.".into());
  }
  let end=buf.iter().position(|v|*v==0).unwrap_or(buf.len());
  let path=PathBuf::from(String::from_utf16_lossy(&buf[..end]));
  std::fs::write(&path,content.as_bytes()).map_err(|_|"No se pudo guardar el archivo.".to_string())?;
  Ok(Some(path))
 }).await.map_err(|e|e.to_string())??;
 Ok(chosen.map(|p|p.to_string_lossy().into_owned()))
}

#[tauri::command]
fn open_guide()->Result<(),String>{
 let url="http://127.0.0.1:19380/guide.html";
 Command::new("rundll32").args(["url.dll,FileProtocolHandler",url]).creation_flags(0x08000000).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn().map(|_|()).map_err(|error|format!("No se pudo abrir la guía: {error}"))
}
#[tauri::command]
fn set_ui_zoom(window:tauri::WebviewWindow,scale:f64)->Result<(),String>{
 window.set_zoom(scale.clamp(0.75,1.30)).map_err(|e|e.to_string())
}
#[tauri::command]
fn open_uninstaller()->Result<(),String>{
 let executable=std::env::current_exe().map_err(|e|e.to_string())?;
 let uninstaller=executable.parent().ok_or("No se encontró la carpeta de V-Agent.")?.join("uninstall.exe");
 if !uninstaller.is_file(){return Err("No se encontró el desinstalador. Esta instalación puede ser portátil.".into());}
 Command::new(&uninstaller).current_dir(executable.parent().unwrap()).spawn().map(|_|()).map_err(|e|format!("No se pudo abrir el desinstalador: {e}"))
}
fn main(){
 unsafe{let _=windows::Win32::UI::Shell::SetCurrentProcessExplicitAppUserModelID(windows::core::w!("local.valharness.preview"));}
 let owned:Arc<Mutex<CoreState>>=Arc::new(Mutex::new(CoreState{child:None,exiting:false,startup:None}));
 let setup_child=owned.clone();
 let app=tauri::Builder::default()
 .plugin(tauri_plugin_single_instance::init(|app,_,_|{if let Some(window)=app.get_window("main"){let _=window.show();let _=window.unminimize();let _=window.set_focus();}}))
 .invoke_handler(tauri::generate_handler![open_sandbox_folder,open_engine_folder,open_guide,open_uninstaller,save_export_file,window_appearance,window_brand_icon,restart_app,set_ui_zoom,browser_tab_open,browser_tab_bounds,browser_tab_show,browser_tab_hide,browser_tab_close,browser_tab_state,browser_tab_download_dir,browser_clear_history,browser_tab_navigate,browser_tab_back,browser_tab_forward,browser_tab_reload,browser_tab_dom])
 .setup(move|app|{
  let (width,height)=app.primary_monitor()?.map(|monitor|{
   let area=monitor.work_area();let scale=monitor.scale_factor();
   ((area.size.width as f64/scale-40.).min(1280.).max(320.),(area.size.height as f64/scale-72.).min(820.).max(240.))
  }).unwrap_or((1100.,700.));
  let migration=std::fs::read_to_string(user_data().join("ui-storage-migration.json")).ok()
   .and_then(|text|serde_json::from_str::<serde_json::Value>(&text).ok())
   .and_then(|value|serde_json::to_string(&value).ok())
   .map(|json|format!("try{{const d={json};for(const k in d){{if(localStorage.getItem(k)===null)localStorage.setItem(k,String(d[k]));}}}}catch{{}}"));
  let ui_preferences=std::fs::read_to_string(user_data().join("settings/ui-preferences.json")).ok().and_then(|v|serde_json::from_str::<serde_json::Value>(&v).ok()).unwrap_or_default();
  let theme=&ui_preferences["theme"];let theme_mode=theme["mode"].as_str().unwrap_or("night");
  let background=theme[theme_mode]["bg"].as_str().unwrap_or("#11171c");
  let rgb=u32::from_str_radix(background.trim_start_matches('#'),16).unwrap_or(0x11171c);
  let background_color=tauri::window::Color(((rgb>>16)&255) as u8,((rgb>>8)&255) as u8,(rgb&255) as u8,255);
  let mut builder=WebviewWindowBuilder::new(app,"main",WebviewUrl::App("v-agent.html".into())).title("V-Agent").inner_size(width,height).min_inner_size(width.min(760.),height.min(480.)).center().maximized(true).visible(false).decorations(false).disable_drag_drop_handler().background_color(background_color);
  // Explicit live-window icon also updates the taskbar, independent of Explorer's executable cache.
  let preferences=std::fs::read_to_string(user_data().join("settings/app-preferences.json")).ok().and_then(|v|serde_json::from_str::<serde_json::Value>(&v).ok()).unwrap_or_default();
  let decoration=&preferences["decoration"];
  let icon_choice=decoration["appIcon"].as_str().filter(|v|*v!="follow").or_else(||decoration["logo"].as_str()).unwrap_or("gold");
  builder=builder.icon(brand_icon(icon_choice).or_else(|_|brand_icon("gold"))?)?;
  if let Some(script)=migration{builder=builder.initialization_script(script);}
  builder=builder.on_page_load(|window,payload|{if matches!(payload.event(),PageLoadEvent::Finished){let _=window.show();let _=window.maximize();}});
  let _window=builder.build()?;
  let main_window=app.get_window("main").ok_or("No se encontró la ventana principal.")?;
  if let Err(error)=apply_taskbar_identity(&main_window){eprintln!("Windows taskbar: {error}");}
  if let Err(error)=apply_brand(&main_window,icon_choice){eprintln!("Windows icon: {error}");}
  if let Ok(text)=std::fs::read_to_string(user_data().join("settings/ui-preferences.json")){
   if let Ok(record)=serde_json::from_str::<serde_json::Value>(&text){
    let theme=&record["theme"];let mode=theme["mode"].as_str().unwrap_or("night");
    if let Some(background)=theme[mode]["panel"].as_str(){let _=apply_window_appearance(&main_window,mode!="day",background,theme[mode]["radius"].as_u64().unwrap_or(12).min(40) as u32);}
    if let Some(ui_scale)=theme[mode]["uiScale"].as_f64(){if let Some(wv)=app.get_webview_window("main"){let _=wv.set_zoom((ui_scale/100.0).clamp(0.75,1.30));}}
   }
  }
  let child=setup_child.clone();
  let startup=std::thread::spawn(move||{
   let port=19380u16;
   if status(port).is_none(){
    let result=if let Some(core)=core_path(){
     Command::new(core).args(["--port",&port.to_string()]).arg("--data-dir").arg(user_data()).env("V_AGENT_DESKTOP_PID",std::process::id().to_string()).env("V_AGENT_DESKTOP_EXE",std::env::current_exe().unwrap_or_default()).creation_flags(0x08000000).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn()
    }else if cfg!(debug_assertions){
     let root=PathBuf::from(env!("CARGO_MANIFEST_DIR")).parent().unwrap().parent().unwrap().to_path_buf();
     Command::new(root.join(".venv/Scripts/python.exe")).arg(root.join("backend.py")).args(["--port",&port.to_string()]).current_dir(&root).creation_flags(0x08000000).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn()
    }else{Err(std::io::Error::new(std::io::ErrorKind::NotFound,"No se encontró core/v-agent-core.exe junto a la aplicación."))};
    match result{Ok(mut process)=>{
     let mut state=child.lock().unwrap_or_else(|error|error.into_inner());
     if state.exiting{drop(state);let _=process.kill();let _=process.wait();}
     else{state.child=Some(process);}
    },Err(error)=>{let logs=user_data().join("logs");let _=std::fs::create_dir_all(&logs);let _=std::fs::write(logs.join("desktop-error.log"),format!("No se pudo iniciar el servicio local: {error}\n"));}}
   }
  });
  setup_child.lock().unwrap_or_else(|error|error.into_inner()).startup=Some(startup);Ok(())
 }).build(tauri::generate_context!()).expect("No se pudo iniciar V-Agent");
 app.run(move|_,event|{if matches!(event,tauri::RunEvent::Exit){
  let (mut process,startup)={
   let mut state=owned.lock().unwrap_or_else(|error|error.into_inner());
   state.exiting=true;
   (state.child.take(),state.startup.take())
  };
  if let Some(startup)=startup{let _=startup.join();}
  if process.is_none(){process=owned.lock().unwrap_or_else(|error|error.into_inner()).child.take();}
  if let Some(mut process)=process{
   // Allow disconnected streams to save their final draft before closing our tree.
   std::thread::sleep(Duration::from_millis(700));
   if matches!(process.try_wait(),Ok(None)){let killed=Command::new("taskkill").args(["/F","/T","/PID",&process.id().to_string()]).creation_flags(0x08000000).stdout(Stdio::null()).stderr(Stdio::null()).status().map(|s|s.success()).unwrap_or(false);if !killed{let _=process.kill();}let _=process.wait();}
  }
 }});
}

#[cfg(test)]
mod tests {
 use super::*;
 #[test]
 fn own_origins_are_not_navigable(){
  for target in ["http://127.0.0.1:19380/","http://localhost:19380/","http://tauri.localhost/","https://tauri.localhost/","http://asset.localhost/","http://example.com:19380/"]{
   let url=Url::parse(target).unwrap();
   assert!(app_origin(&url),"{target} should be blocked");
   assert!(!internal_navigation(&url),"{target} should not navigate");
   assert!(web_url(target).is_err(),"{target} should not be accepted as a browser URL");
  }
  assert!(internal_navigation(&Url::parse("https://example.com/").unwrap()));
 }
 #[test]
 fn browser_labels_are_restricted(){
  assert!(valid_label("browser12"));assert!(valid_label("browser-tab_2"));
  for label in ["main","browser/../main","browser 1","x".repeat(65).as_str()] {assert!(!valid_label(label),"{label} should be rejected");}
 }
 #[test]
 fn local_files_are_navigable_but_missing_ones_are_rejected(){
  let file=std::env::temp_dir().join(format!("v-agent-browser-test-{}.html",std::process::id()));
  std::fs::write(&file,"<h1>local</h1>").unwrap();
  let url=Url::from_file_path(&file).unwrap();
  assert!(web_url(url.as_str()).is_ok());
  assert!(internal_navigation(&url));
  let missing=file.with_extension("missing");
  assert!(web_url(Url::from_file_path(&missing).unwrap().as_str()).is_err());
  let _=std::fs::remove_file(&file);
 }
}
