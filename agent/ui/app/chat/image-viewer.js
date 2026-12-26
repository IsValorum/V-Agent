/* ---------- visor de imágenes adjuntas ---------- */
const ivState = {items: [], index: 0, zoom: 1, fitZoom: 1, rotation: 0, x: 0, y: 0,
  autoFit: true, dragging: false, pointerId: null, lastX: 0, lastY: 0};

function ivFitZoom() {
  const image = $('#ivImage'), stage = $('#ivStage');
  if (!image.naturalWidth || !image.naturalHeight) return 1;
  const rotated = Math.abs(ivState.rotation) % 180 === 90;
  const w = rotated ? image.naturalHeight : image.naturalWidth;
  const h = rotated ? image.naturalWidth : image.naturalHeight;
  return Math.max(0.01, Math.min((stage.clientWidth - 24) / w, (stage.clientHeight - 24) / h));
}

function ivClamp() {
  const image = $('#ivImage'), stage = $('#ivStage');
  if (!image.naturalWidth) return;
  const rotated = Math.abs(ivState.rotation) % 180 === 90;
  const w = (rotated ? image.naturalHeight : image.naturalWidth) * ivState.zoom;
  const h = (rotated ? image.naturalWidth : image.naturalHeight) * ivState.zoom;
  const maxX = Math.max(0, (w - stage.clientWidth) / 2), maxY = Math.max(0, (h - stage.clientHeight) / 2);
  ivState.x = Math.max(-maxX, Math.min(maxX, ivState.x));
  ivState.y = Math.max(-maxY, Math.min(maxY, ivState.y));
}

function ivApply() {
  ivClamp();
  const image = $('#ivImage');
  image.style.transform = 'translate(' + ivState.x + 'px,' + ivState.y + 'px) scale(' + ivState.zoom + ') rotate(' + ivState.rotation + 'deg)';
  $('#ivZoomLabel').textContent = Math.round(ivState.zoom * 100) + '%';
  $('#ivStage').classList.toggle('zoomed', ivState.zoom > ivState.fitZoom * 1.001);
}

function ivFit() {
  ivState.fitZoom = ivFitZoom();
  ivState.zoom = ivState.fitZoom;
  ivState.x = 0; ivState.y = 0; ivState.autoFit = true;
  ivApply();
}

function ivSetZoom(zoom, center) {
  const old = ivState.zoom;
  zoom = Math.max(0.02, Math.min(16, zoom));
  if (center && old > 0) {
    const r = $('#ivStage').getBoundingClientRect();
    const dx = center.x - (r.left + r.width / 2) - ivState.x;
    const dy = center.y - (r.top + r.height / 2) - ivState.y;
    ivState.x -= dx * (zoom / old - 1);
    ivState.y -= dy * (zoom / old - 1);
  }
  ivState.zoom = zoom;
  ivState.autoFit = false;
  ivApply();
}

function ivShowIndex(index) {
  const count = ivState.items.length;
  if (!count) return;
  ivState.index = (index + count) % count;
  ivState.rotation = 0; ivState.x = 0; ivState.y = 0; ivState.zoom = 1; ivState.fitZoom = 1; ivState.autoFit = true;
  const item = ivState.items[ivState.index], image = $('#ivImage');
  $('#ivMessage').hidden = true;
  image.alt = item.name || '';
  $('#ivTitle').textContent = item.name || '';
  $('#ivCount').textContent = (ivState.index + 1) + ' / ' + count;
  $('#ivPrev').disabled = ivState.index <= 0;
  $('#ivNext').disabled = ivState.index >= count - 1;
  image.src = item.src;
  if (image.complete && image.naturalWidth) ivFit();
}

function openImageViewer(items, index = 0) {
  const requested = (items || [])[index];
  const clean = (items || []).filter(item => item && item.src);
  if (!clean.length) return;
  ivState.items = clean;
  const kept = clean.indexOf(requested);
  ivState.index = kept >= 0 ? kept : Math.max(0, Math.min(index, clean.length - 1));
  if (!$('#imageViewer').open) $('#imageViewer').showModal();
  ivShowIndex(ivState.index);
  $('#ivStage').focus({preventScroll: true});
}

function ivRotate() {
  ivState.rotation = (ivState.rotation + 90) % 360;
  if (ivState.autoFit) ivFit();
  else { ivState.fitZoom = ivFitZoom(); ivApply(); }
}

$('#ivImage').addEventListener('load', () => { if ($('#imageViewer').open && ivState.autoFit) ivFit(); });
$('#ivImage').addEventListener('error', () => { $('#ivMessage').hidden = false; });
$('#ivPrev').onclick = () => ivShowIndex(ivState.index - 1);
$('#ivNext').onclick = () => ivShowIndex(ivState.index + 1);
$('#ivZoomOut').onclick = () => ivSetZoom(ivState.zoom / 1.25, null);
$('#ivZoomIn').onclick = () => ivSetZoom(ivState.zoom * 1.25, null);
$('#ivFit').onclick = ivFit;
$('#ivActual').onclick = () => ivSetZoom(1, null);
$('#ivRotate').onclick = ivRotate;
$('#ivClose').onclick = () => $('#imageViewer').close();
$('#imageViewer').addEventListener('click', event => { if (event.target === event.currentTarget) event.currentTarget.close(); });
$('#imageViewer').addEventListener('close', () => {
  ivState.items = []; ivState.index = 0;
  ivState.dragging = false; ivState.pointerId = null;
  $('#ivStage').classList.remove('dragging');
  $('#ivImage').removeAttribute('src');
  $('#ivTitle').textContent = ''; $('#ivCount').textContent = ''; $('#ivZoomLabel').textContent = '100%';
});
$('#imageViewer').addEventListener('keydown', event => {
  if (event.key === 'ArrowLeft') { event.preventDefault(); if (ivState.index > 0) ivShowIndex(ivState.index - 1); }
  else if (event.key === 'ArrowRight') { event.preventDefault(); if (ivState.index < ivState.items.length - 1) ivShowIndex(ivState.index + 1); }
  else if (event.key === '+' || event.key === '=') { event.preventDefault(); ivSetZoom(ivState.zoom * 1.25, null); }
  else if (event.key === '-') { event.preventDefault(); ivSetZoom(ivState.zoom / 1.25, null); }
  else if (event.key === '0') { event.preventDefault(); ivFit(); }
  else if (event.key === '1') { event.preventDefault(); ivSetZoom(1, null); }
  else if (event.key === 'r' || event.key === 'R') { event.preventDefault(); ivRotate(); }
});
$('#ivStage').addEventListener('wheel', event => {
  if (!$('#imageViewer').open) return;
  event.preventDefault();
  const delta = event.deltaMode === 1 ? event.deltaY * 32 : event.deltaY;
  ivSetZoom(ivState.zoom * Math.exp(-delta * 0.0015), {x: event.clientX, y: event.clientY});
}, {passive: false});
$('#ivStage').addEventListener('dblclick', event => {
  if (event.target.closest('button')) return;
  if (ivState.zoom <= ivState.fitZoom * 1.001) ivSetZoom(Math.max(1, ivState.fitZoom * 2), {x: event.clientX, y: event.clientY});
  else ivFit();
});
$('#ivStage').addEventListener('pointerdown', event => {
  if (event.button !== 0 || ivState.zoom <= ivState.fitZoom * 1.001) return;
  ivState.dragging = true; ivState.pointerId = event.pointerId;
  ivState.lastX = event.clientX; ivState.lastY = event.clientY;
  $('#ivStage').setPointerCapture?.(event.pointerId);
  $('#ivStage').classList.add('dragging');
  event.preventDefault();
});
$('#ivStage').addEventListener('pointermove', event => {
  if (!ivState.dragging || event.pointerId !== ivState.pointerId) return;
  ivState.x += event.clientX - ivState.lastX; ivState.y += event.clientY - ivState.lastY;
  ivState.lastX = event.clientX; ivState.lastY = event.clientY;
  ivApply();
});
function ivEndDrag(event) {
  if (!ivState.dragging || event.pointerId !== ivState.pointerId) return;
  ivState.dragging = false; ivState.pointerId = null;
  $('#ivStage').classList.remove('dragging');
}
$('#ivStage').addEventListener('pointerup', ivEndDrag);
$('#ivStage').addEventListener('pointercancel', ivEndDrag);
$('#ivStage').addEventListener('lostpointercapture', ivEndDrag);
window.addEventListener('resize', () => {
  if (!$('#imageViewer').open) return;
  if (ivState.autoFit) ivFit();
  else { ivState.fitZoom = ivFitZoom(); ivApply(); }
});

document.addEventListener('click', event => {
  const thumb = event.target.closest?.('#chat .user-img-thumb, #chat .md-image, #attachments .chip-thumb');
  if (!thumb) return;
  let box, list;
  if (thumb.matches('.user-img-thumb')) {
    box = thumb.closest('.user-images');
    list = box ? [...box.querySelectorAll('.user-img-thumb')] : [thumb];
  } else if (thumb.matches('.md-image')) {
    box = thumb.closest('.md-gallery') || thumb.closest('.markdown-prose') || thumb.closest('.bubble') || thumb.parentElement;
    list = box ? [...box.querySelectorAll('.md-image')] : [thumb];
  } else {
    box = $('#attachments');
    list = box ? [...box.querySelectorAll('.chip-thumb')] : [thumb];
  }
  event.preventDefault();
  event.stopPropagation();
  const items = list.map(node => ({src: node.currentSrc || node.src, name: node.alt || node.title || ''}));
  openImageViewer(items, Math.max(0, list.indexOf(thumb)));
});
document.addEventListener('keydown', event => {
  if (event.key !== 'Enter' && event.key !== ' ') return;
  const image = event.target.closest?.('#chat .md-image');
  if (!image) return;
  event.preventDefault();
  image.click();
});
