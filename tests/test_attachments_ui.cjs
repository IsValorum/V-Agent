// Any file can be attached in any mode; the engine/model decides, and extraction errors surface verbatim.
const fs=require('node:fs'),assert=require('node:assert/strict'),path=require('node:path');
const ROOT=path.join(__dirname,'..');
const read=rel=>fs.readFileSync(path.join(ROOT,rel),'utf8');
const composer=read('agent/ui/app/chat/composer.js');
assert.match(composer,/\/api\/attachments\/extract/,'the composer sends files to the local extractor');
assert.match(composer,/async function extractAttachmentOnServer\(f\)/,'extraction is awaited before attaching');
assert.doesNotMatch(composer,/25\*1024\*1024|f\.size>|Máximo 4 imágenes|2 MB/,'no client-side size/count/type gates on attachments');
assert.doesNotMatch(composer,/vision\.vision|activa imágenes|Activa imágenes|OCR/i,'images are not pre-screened or replaced by OCR: the model/engine decides');
assert.match(composer,/\/\^image\\\//,'any image MIME type is attached as an image');
assert.match(composer,/IMAGE_ATTACHMENT_NAME/,'image extensions are also recognized by name');
assert.match(composer,/attachments\.push\(\{name:f\.name,image:data\}\)/,'images are attached directly for the engine/model');
assert.match(composer,/a\.extracted\?a\.name\+'\.txt':a\.name/,'extracted documents travel as readable .txt working copies');
assert.match(composer,/uiText\(error\?\.message/,'the actual extraction/engine error text is shown');
const agentSource=read('agent/agent.py');
assert.match(agentSource,/\/api\/attachments\/extract/,'the core exposes the attachment extractor endpoint');
assert.match(agentSource,/def extract_attachment_bytes\(/,'the extractor handles documents and arbitrary files');
assert.match(agentSource,/from doc_extractor import infer_extension, SUPPORTED_EXTENSIONS, extract_bytes/,'documents use the document extractor');
assert.doesNotMatch(agentSource,/ATTACHMENT_MAX_BYTES|ATTACHMENT_MAX_TEXT|Formato no compatible|No se pudo extraer texto del archivo\.|No se pudo adjuntar la imagen/,'the backend adds no artificial attachment rejections');
assert.match(agentSource,/raw\.decode\('utf-8-sig', errors='replace'\)/,'unknown binary formats are decoded as text instead of refused');
const engine=read('agent/engine_manager.py');
assert.doesNotMatch(engine,/Activa imágenes en esta conexión API antes de enviarlas al proveedor/,'the API engine no longer pre-blocks images; the provider decides');
const locales=JSON.parse(read('agent/ui/locales.json'));
for(const key of ['Restaurar herramientas predeterminadas','Herramientas restablecidas para este modo.',
  'Vuelve a las herramientas activadas por defecto de este modo; los extras opcionales quedan apagados.',
  'Herramientas esenciales, comandos y consola. El acceso y las aprobaciones se eligen por separado.'])
  assert.equal(Object.keys(locales[key]||{}).length,13,'UI text is translated: '+key);
console.log('Any file can be attached; the engine/model decides and its error is surfaced.');
