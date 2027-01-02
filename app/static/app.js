'use strict';
// Defaults for the form. Tare = empty Elegoo cardboard spool in grams, change them to match your brand.
const LOW = 150, VENDOR = 'Elegoo', TARE = {PETG: 119}, TARE_DEFAULT = 153;
const FORMATS = ['Code128', 'Code39', 'EAN13', 'EAN8', 'UPCA', 'UPCE'];
let kinds = [], printer = {ok: true, active: null};
let prints = [], picked = null;
let stream = null, scanId = 0, timer;

const $ = s => document.querySelector(s), dlg = $('#dlg');
const esc = s => String(s).replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
const fmt = n => Math.round(n).toLocaleString(LANG);
const total = k => k.rolls.reduce((s, r) => s + r.g, 0);
const count = n => n === 1 ? t('oneRoll') : t('rolls', {n});
const kindOf = id => kinds.find(k => k.rolls.some(r => r.id === id));
const rollOf = id => kinds.flatMap(k => k.rolls).find(r => r.id === id);

async function api(path, body) {
  let res, data;
  try {
    res = await fetch('/api/' + path, body && {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    data = await res.json();
  } catch { throw new Error(t('offline')); }
  if (!res.ok) throw Object.assign(new Error(t('e_' + data.error, data.args)), {code: data.error});
  return data;
}

// Winding: the area of the ring is proportional to the remaining weight
function spool(g, full, hex, size) {
  const inner = 17, outer = 45, f = Math.min(1, Math.max(0, g / full));
  const r = Math.sqrt(inner * inner + f * (outer * outer - inner * inner));
  const turns = [.3, .6, .85].map(x => `<circle cx="50" cy="50" r="${inner + x * (r - inner)}" fill="none" stroke="#808a92" stroke-opacity=".45" stroke-width=".7"/>`).join('');
  return `<svg class="spool" width="${size}" height="${size}" viewBox="0 0 100 100" aria-hidden="true">
    <circle cx="50" cy="50" r="49" fill="var(--flange)"/><circle cx="50" cy="50" r="${r}" fill="${esc(hex)}"/>${turns}
    <circle cx="50" cy="50" r="${inner}" fill="var(--flange)"/><circle cx="50" cy="50" r="9" fill="var(--hub)"/></svg>`;
}

function render() {
  const k = kindOf(printer.active), r = k && rollOf(printer.active);
  const doing = printer.printing ? t('printing') : printer.last_g ? t('lastPrint', {g: fmt(printer.last_g)}) : t('ready');
  $('#loaded').innerHTML = !printer.ok ? `<h2>${t('printerOff')}</h2><p class="note">${esc(t('e_' + printer.error))}</p>`
    : !r ? `<h2>${t('nothingLoaded')}</h2><p class="note">${t('tapLoaded')}</p>`
    : `${spool(r.g, k.weight, k.hex, 190)}<div class="grams">${fmt(r.g)}<small>g</small></div>
      <h2>${esc(k.title)}</h2><p class="${r.g < LOW ? 'warn' : 'note'}">${t('roll', {id: r.id})}, ${r.g < LOW ? t('low') : doing}</p>
      <button class="mini" data-act="unload" data-id="${r.id}">${t('unload')}</button>`;
  const rolls = kinds.flatMap(x => x.rolls);
  $('#sum').textContent = `${count(rolls.length)}, ${fmt(rolls.reduce((s, x) => s + x.g, 0))} g`;
  $('#list').innerHTML = kinds.map(x => {
    const low = total(x) < LOW;
    return `<li><button class="row" data-act="kind" data-id="${x.id}">${spool(total(x) / x.rolls.length, x.weight, x.hex, 52)}
      <span class="what"><strong>${esc(x.title)}</strong><span class="${low ? 'warn' : 'note'}">${x.rolls.length === 1 ? t('roll', {id: x.rolls[0].id}) : count(x.rolls.length)}${low ? ', ' + t('low') : ''}</span></span>
      <span class="g">${fmt(total(x))} g</span></button></li>`;
  }).join('') || `<li class="note">${t('emptyShelf')}</li>`;
}

async function refresh() {
  try {
    ({kinds, printer} = await api('state'));
    $('#banner').textContent = '';
    render();
  } catch (e) {
    $('#banner').textContent = e.message + (kinds.length ? ' ' + t('stale') : '');
  }
}

function sheet(title, body) {
  stopCamera();
  dlg.innerHTML = `<div class="top"><h2 id="dt">${esc(title)}</h2><button class="close" data-act="close">${t('close')}</button></div>${body}<p class="err" role="alert"></p>`;
  if (!dlg.open) dlg.showModal();
  dlg.scrollTop = 0;
}
function toast(msg) {
  $('#toast').textContent = msg;
  $('#toast').classList.add('on');
  clearTimeout(timer);
  timer = setTimeout(() => $('#toast').classList.remove('on'), 2600);
}
async function done(msg) { dlg.close(); await refresh(); toast(msg); }

// Camera and barcode
ZXingWASM.prepareZXingModule({overrides: {locateFile: f => '/' + f}});
function stopCamera() {
  scanId++;
  stream?.getTracks().forEach(x => x.stop());
  stream = null;
}
async function decode(source, w, h) {
  const scale = Math.min(1, 2000 / Math.max(w, h));
  const c = Object.assign(document.createElement('canvas'), {width: Math.round(w * scale), height: Math.round(h * scale)});
  const ctx = c.getContext('2d', {willReadFrequently: true});
  ctx.drawImage(source, 0, 0, c.width, c.height);
  const found = await ZXingWASM.readBarcodes(ctx.getImageData(0, 0, c.width, c.height), {formats: FORMATS, tryHarder: true, maxNumberOfSymbols: 1});
  return found.find(x => x.isValid)?.text || null;
}
async function startCamera() {
  const mine = scanId, video = $('#video');
  try {
    const s = await navigator.mediaDevices.getUserMedia({video: {facingMode: 'environment', width: {ideal: 1920}}});
    if (mine !== scanId) return s.getTracks().forEach(x => x.stop());
    stream = s;
    video.srcObject = s;
    await video.play();
  } catch {
    if (mine === scanId) { $('#cam').hidden = true; $('#hint').textContent = t('noCamera'); }
    return;
  }
  while (mine === scanId) {
    const code = video.videoWidth ? await decode(video, video.videoWidth, video.videoHeight) : null;
    if (mine !== scanId) return;
    if (code) return found(code).catch(showError);
    await new Promise(r => setTimeout(r, 150));
  }
}
async function readPhoto(photo) {
  const file = photo.files[0];
  photo.value = '';
  if (!file) return;
  const hint = $('#hint'), mine = scanId;
  if (hint) hint.textContent = t('reading');
  try {
    const img = await createImageBitmap(file);
    const code = await decode(img, img.width, img.height);
    if (mine !== scanId) return;
    if (code) await found(code);
    else if (hint) hint.textContent = t('noCode');
  } catch (e) { showError(e); }
}
function showError(e) { const p = dlg.querySelector('.err'); if (p) p.textContent = e.message; }

async function found(code) {
  const {kind: k} = await api('lookup', {code});
  if (!k) return form(code);
  const have = kinds.find(x => x.id === k.id)?.rolls || [];
  sheet(t('found', {title: k.title}), `
    <div class="roll">${spool(1, 1, k.hex, 72)}<div class="what">${esc(k.vendor)}, ${fmt(k.weight)} g<br><span class="note">${t('onShelf', {n: have.length ? count(have.length) : t('noRoll')})}</span></div></div>
    <div class="stack"><button class="btn main" data-act="add" data-id="${k.id}">${t('addRoll')}</button>
    ${have.length ? `<button class="btn" data-act="kind" data-id="${k.id}">${t('showRolls')}</button>` : ''}</div>`);
}
function form(code) {
  sheet(code ? t('newCode') : t('noBarcode'), `
    <p class="note">${code ? esc(t('codeHint', {code})) : t('manualHint')}</p>
    <form id="new" data-code="${esc(code || '')}">
    <label>${t('material')}<select name="material"><option>PLA</option><option>PETG</option><option>TPU</option><option>ASA</option><option>ABS</option></select></label>
    <label>${t('colorName')}<input name="color" required maxlength="40" autocomplete="off" placeholder="${t('colorExample')}"></label>
    <label>${t('shade')}<input type="color" name="hex" value="#1c1f22"></label>
    <label>${t('vendor')}<input name="vendor" required maxlength="40" value="${esc(VENDOR)}"></label>
    <label>${t('fullWeight')}<input name="weight" type="number" inputmode="numeric" min="50" max="10000" value="1000" required></label>
    <label>${t('tare')}<input name="tare" type="number" inputmode="numeric" min="0" max="2000" value="${TARE_DEFAULT}" required></label>
    <label>${t('grossIfUsed')}<input name="gross" type="number" inputmode="numeric" min="1" max="12000" placeholder="${t('leaveEmpty')}"></label>
    <div class="stack"><button class="btn main">${t('addToShelf')}</button></div></form>`);
}
async function added(roll) {
  await refresh();
  sheet(t('added', {title: roll.title}), `
    <p class="center">${t('writeNumber')}</p><div class="number">${roll.id}</div>
    <div class="stack"><button class="btn main" data-act="close">${t('done')}</button>
    <button class="btn" data-act="load" data-id="${roll.id}">${t('loadNow')}</button></div>`);
}

const acts = {
  close() { dlg.close(); },
  scan() {
    const live = window.isSecureContext && navigator.mediaDevices?.getUserMedia;
    sheet(t('scan'), `
      ${live ? '<div class="cam" id="cam"><video id="video" playsinline muted></video><div class="beam"></div></div>' : ''}
      <p class="note gap" id="hint">${live ? t('holdCode') : t('takePhotoHint')}</p>
      <div class="stack"><button class="btn ${live ? '' : 'main'}" data-act="photo">${t('takePhoto')}</button>
      <button class="btn" data-act="manual">${t('noBarcode')}</button></div>
      <input type="file" id="photo" accept="image/*" capture="environment" hidden>`);
    if (live) startCamera();
  },
  async prints() {
    ({prints} = await api('prints'));
    sheet(t('prints'), `<p class="note">${t('printsHint')}</p>` + (prints.map((p, i) => `
      <button class="row print" data-act="print" data-id="${i}">${spool(1, 1, p.hex || '#808a92', 40)}
      <span class="what"><strong>${esc(p.name)}</strong><span class="note">${printNote(p)}</span></span><span class="g">${fmt(p.g)} g</span></button>`).join('') || `<p>${t('noPrints')}</p>`));
  },
  print(i) {
    const p = picked = prints[i], free = kinds.flatMap(k => k.rolls.filter(r => r.id !== p.rolls[0]?.id).map(r => ({...r, k})));
    const fixed = p.status === 'in_progress' ? t('moveLater') : p.rolls.length > 1 ? t('e_several_rolls') : '';
    sheet(t('print'), `<p><strong>${esc(p.name)}</strong></p><p class="note">${printNote(p)}, ${fmt(p.g)} g</p>` + (fixed ? `<p class="gap">${fixed}</p>` : `
      <p class="gap">${t('moveBody')}</p>${free.map(r => `
      <div class="roll">${spool(r.g, r.k.weight, r.k.hex, 52)}<div class="what"><strong>${esc(r.k.title)}</strong><br><span class="note">${t('roll', {id: r.id})}, ${fmt(r.g)} g</span></div>
      <button class="mini" data-act="move" data-id="${r.id}">${t('move')}</button></div>`).join('')}`) + `<div class="stack"><button class="btn" data-act="prints">${t('back')}</button></div>`);
  },
  async move(id) { await done(t('movedTo', await api('move', {job: picked.job, id}))); },
  photo() { $('#photo').click(); },
  manual() { form(null); },
  async add(id) { await added(await api('rolls', {kind: id})); },
  kind(id) {
    const k = kinds.find(x => x.id === id);
    sheet(k.title, k.rolls.map(r => `
      <div class="roll">${spool(r.g, k.weight, k.hex, 72)}<div class="what"><div class="g">${fmt(r.g)} g</div><span class="note">${t('roll', {id: r.id})}${r.id === printer.active ? ', ' + t('inPrinter') : ''}</span></div>
      <div class="acts"><button class="mini" data-act="${r.id === printer.active ? 'unload' : 'load'}" data-id="${r.id}">${t(r.id === printer.active ? 'unload' : 'load')}</button><button class="mini" data-act="weigh" data-id="${r.id}">${t('weigh')}</button></div></div>`).join(''));
  },
  async load(id, sure, from_start) {
    try { const r = await api('load', {id, sure, from_start}); await done(t('loaded', r)); }
    catch (e) {
      if (e.code === 'printing_uncounted') return sheet(t('sinceWhen', {id}), `<p>${t('sinceBody')}</p><div class="stack"><button class="btn main" data-act="loadStart" data-id="${id}">${t('sinceStart')}</button><button class="btn" data-act="loadSure" data-id="${id}">${t('sinceNow')}</button><button class="btn" data-act="close">${t('cancel')}</button></div>`);
      if (e.code !== 'printing') throw e;
      ask(t('changeAnyway'), t('changeBody', {id}), t('change'), 'loadSure', id);
    }
  },
  async unload(id, sure) {
    try { await api('unload', {id, sure}); await done(t('unloaded', {id})); }
    catch (e) { if (e.code !== 'printing') throw e; ask(t('unloadAnyway'), t('unloadPrinting'), t('unload'), 'unloadSure', id); }
  },
  unloadSure(id) { return acts.unload(id, true); },
  loadSure(id) { return acts.load(id, true); },
  loadStart(id) { return acts.load(id, true, true); },
  weigh(id) {
    const r = rollOf(id), k = kindOf(id);
    sheet(t('weighTitle', {id}), `<p>${t('scale')}</p>
      <form id="weigh" data-id="${id}"><label>${t('gross')}<input name="gross" type="number" inputmode="numeric" min="1" max="12000" required placeholder="${t('about', {g: Math.round(r.g + k.tare)})}"></label>
      <p class="note gap">${t('tareNote', {g: fmt(k.tare)})}</p>
      <div class="stack"><button class="btn main">${t('saveWeight')}</button><button type="button" class="btn" data-act="askEmpty" data-id="${id}">${t('isEmpty')}</button></div></form>`);
  },
  askEmpty(id) { ask(t('removeTitle', {id}), t('removeBody', {g: fmt(rollOf(id).g)}), t('remove'), 'empty', id); },
  async empty(id, sure) {
    try { await api('empty', {id, sure}); await done(t('removed', {id})); }
    catch (e) { if (e.code !== 'printing') throw e; ask(t('removeAnyway'), t('removePrinting'), t('remove'), 'emptySure', id); }
  },
  emptySure(id) { return acts.empty(id, true); },
};
function printNote(p) {
  const when = new Date(p.time * 1000).toLocaleString(LANG, {day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'});
  const how = t({completed: 'p_completed', cancelled: 'p_cancelled', in_progress: 'p_in_progress'}[p.status] || 'p_failed');
  return esc([when, how, p.rolls.map(r => `${t('roll', {id: r.id})} ${r.title}`.trim()).join(' + ') || t('noRoll')].join(', '));
}
function ask(title, body, button, act, id) {
  sheet(title, `<p>${esc(body)}</p><div class="stack"><button class="btn main" data-act="${act}" data-id="${id}">${button}</button><button class="btn" data-act="close">${t('cancel')}</button></div>`);
}

const forms = {
  async weigh(d, f) { const r = await api('weigh', {id: +f.dataset.id, gross: +d.gross}); await done(t('weighed', {id: r.id, g: fmt(r.g)})); },
  async new(d, f) {
    const weight = +d.weight, tare = +d.tare, grams = d.gross ? +d.gross - tare : weight;
    if (grams < 1) throw new Error(t('notHeavier'));
    if (grams > weight) throw new Error(t('tooHeavy'));
    await added(await api('kinds', {material: d.material, color: d.color, hex: d.hex, vendor: d.vendor, weight, tare, grams, code: f.dataset.code || null}));
  },
};
async function guarded(button, fn) { // a double tap must not add two rolls
  if (button) button.disabled = true;
  try { await fn(); } catch (e) { dlg.open ? showError(e) : toast(e.message); } finally { if (button) button.disabled = false; }
}
document.addEventListener('click', e => {
  const b = e.target.closest('[data-act]');
  if (b) guarded(b, () => acts[b.dataset.act](+b.dataset.id));
  else if (e.target === dlg) dlg.close();
});
document.addEventListener('submit', e => {
  e.preventDefault();
  guarded(e.submitter, () => forms[e.target.id](Object.fromEntries(new FormData(e.target)), e.target));
});
document.addEventListener('change', e => {
  if (e.target.id === 'photo') readPhoto(e.target);
  if (e.target.name === 'material') e.target.form.tare.value = TARE[e.target.value] ?? TARE_DEFAULT;
});
dlg.addEventListener('close', stopCamera);
document.addEventListener('visibilitychange', () => { if (!document.hidden && !dlg.open) refresh(); });
setInterval(() => { if (!document.hidden && !dlg.open) refresh(); }, 10000);
document.documentElement.lang = LANG;
document.title = t('appName');
document.querySelectorAll('[data-t]').forEach(x => { x.textContent = t(x.dataset.t); });
refresh();
