'use strict';
/* Claimgate SPA: hash router, no build step. Claims are kept in localStorage. */

const STORE_KEY = 'claimgate.v1.claims';
const SEQ_KEY = 'claimgate.v1.seq';
const ROUTES = {
  FAST_TRACK: { label: 'Fast track', status: 'Auto-approved for payment', color: 'var(--ft)', rule: 'Complete, no injuries or fraud indicators, estimate under the limit.' },
  MANUAL_REVIEW: { label: 'Manual review', status: 'Waiting for an adjuster', color: 'var(--mr)', rule: 'Mandatory data missing, no estimate, or estimate at/above the limit.' },
  INVESTIGATION: { label: 'Investigation', status: 'Referred to SIU', color: 'var(--inv)', rule: 'Fraud indicator terms in the loss description.' },
  SPECIALIST: { label: 'Specialist', status: 'Assigned to injury desk', color: 'var(--sp)', rule: 'One or more people injured.' },
};
const ORDER = ['FAST_TRACK', 'MANUAL_REVIEW', 'INVESTIGATION', 'SPECIALIST'];
const FRAUD_HL = /\b(fraud|fraudulent|staged|suspicious|inconsistent|deliberate|deliberately|unclear|fabricated|exaggerated|intentionally|arson|contradict|contradicts|contradictory)\b/gi;

const $ = (s, el = document) => el.querySelector(s);
const view = $('#view');
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const money = n => n == null ? '—' : '$' + Number(n).toLocaleString('en-US', { minimumFractionDigits: 0, maximumFractionDigits: 2 });
const fmtSize = b => b < 1024 ? `${b} B` : b < 1048576 ? `${(b / 1024).toFixed(1)} KB` : `${(b / 1048576).toFixed(1)} MB`;
const when = iso => { const d = new Date(iso); return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' }) + ', ' + d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' }); };

let claims = load();
let health = null;
let lastResult = null;

function load() {
  try { const v = JSON.parse(localStorage.getItem(STORE_KEY) || '[]'); return Array.isArray(v) ? v : []; }
  catch { return []; }
}
function save() {
  try { localStorage.setItem(STORE_KEY, JSON.stringify(claims)); }
  catch (e) { console.error('Could not save claims', e); toast('Browser storage is full; this claim will not survive a reload.'); }
}
function nextId() {
  const n = (parseInt(localStorage.getItem(SEQ_KEY) || '0', 10) || 0) + 1;
  localStorage.setItem(SEQ_KEY, String(n));
  return `CG-${new Date().getFullYear()}-${String(n).padStart(4, '0')}`;
}
function toast(msg) {
  const t = document.createElement('div');
  t.className = 'note'; t.setAttribute('role', 'status');
  t.style.cssText = 'position:fixed;bottom:18px;left:50%;transform:translateX(-50%);z-index:50;box-shadow:0 6px 24px rgba(0,0,0,.15)';
  t.textContent = msg; document.body.append(t); setTimeout(() => t.remove(), 3500);
}

/* ---------- derived ---------- */
const holder = c => c.result.extraction.policy.holder || '—';
const lossType = c => c.result.extraction.incident.lossType || '—';
const routeOf = c => c.result.decision.route;
function routeBadge(r) { return `<span class="route r-${r}">${esc(ROUTES[r]?.label || r)}</span>`; }
function statusCell(r) { return `<span class="status"><span class="dot" style="background:${ROUTES[r]?.color}"></span>${esc(ROUTES[r]?.status || '')}</span>`; }

function counts() {
  const c = Object.fromEntries(ORDER.map(k => [k, 0]));
  claims.forEach(x => { c[routeOf(x)] = (c[routeOf(x)] || 0) + 1; });
  return c;
}
function renderNav(active) {
  const c = counts();
  $('#n-all').textContent = claims.length;
  ORDER.forEach(k => { $('#n-' + k).textContent = c[k]; });
  document.querySelectorAll('[data-nav]').forEach(a => a.classList.toggle('on', a.dataset.nav === active));
  const e = health?.extractor;
  $('#engine').innerHTML = !health ? '<span class="dot" style="background:#ef6f5e"></span>API unreachable' : e.active === 'llm'
    ? `<span class="dot" style="background:#4cc38a"></span>Extraction<b>${esc(e.provider)} · ${esc(e.model)}</b>`
    : `<span class="dot" style="background:var(--gold)"></span>Extraction<b>Offline form reader</b><span>Set ${esc(e.keyEnv)} to use the LLM</span>`;
}

/* ---------- router ---------- */
function route() {
  const h = location.hash || '#/';
  $('#side').classList.remove('open');
  const m = h.match(/^#\/claim\/([\w-]+)/);
  if (m) {
    if (!view.dataset.page) { view.dataset.page = '#/'; renderOverview(); }
    openClaim(m[1]);
    return;
  }
  closeDrawer(false);
  view.dataset.page = h;
  if (h.startsWith('#/intake')) return renderIntake();
  const q = h.match(/^#\/queue\/(\w+)/);
  if (q && ROUTES[q[1]]) return renderQueue(q[1]);
  renderOverview();
}
addEventListener('hashchange', route);
$('#menuBtn').addEventListener('click', () => $('#side').classList.toggle('open'));

/* ---------- overview ---------- */
function renderOverview() {
  $('#title').textContent = 'Overview';
  renderNav('overview');
  const n = claims.length, c = counts();
  const avg = n ? claims.reduce((s, x) => s + x.seconds, 0) / n : 0;
  const pending = claims.filter(x => x.result.decision.missingFields.length).length;
  const auto = c.FAST_TRACK;
  const exposure = claims.reduce((s, x) => s + (x.result.decision.estimate || 0), 0);
  view.innerHTML = `
    <div class="stack">
      <div class="stats">
        <div class="card stat"><div class="k">Claims processed</div><div class="v">${n}</div><div class="s">${n ? money(exposure) + ' total estimated loss' : 'Nothing processed yet'}</div></div>
        <div class="card stat"><div class="k">Avg. processing time</div><div class="v">${n ? avg.toFixed(1) + 's' : '—'}</div><div class="s">upload to routing decision</div></div>
        <div class="card stat"><div class="k">Waiting on data</div><div class="v" style="color:${pending ? 'var(--mr)' : ''}">${pending}</div><div class="s">${pending ? 'missing mandatory fields' : 'all claims complete'}</div></div>
        <div class="card stat"><div class="k">Straight-through</div><div class="v">${n ? Math.round(auto / n * 100) + '%' : '—'}</div><div class="s">${auto} of ${n} fast-tracked with no human touch</div></div>
      </div>
      <div class="card pad">
        <div class="row" style="margin-bottom:12px"><h2 class="grow">Queue mix</h2><span class="muted small hide-m">first matching rule wins: missing data → fraud terms → injuries → estimate</span></div>
        <div class="mix" role="img" aria-label="Claims per queue">${n ? ORDER.map(k => c[k] ? `<span style="width:${c[k] / n * 100}%;background:${ROUTES[k].color}" title="${ROUTES[k].label}: ${c[k]}"></span>` : '').join('') : ''}</div>
        <div class="mix-legend">${ORDER.map(k => `<a href="#/queue/${k}"><i class="q q-${k}"></i><span>${ROUTES[k].label}</span><b>${c[k]}</b></a>`).join('')}</div>
      </div>
      ${claimsTable(claims, 'All claims')}
    </div>`;
  wireTable();
}

function renderQueue(r) {
  const meta = ROUTES[r];
  $('#title').textContent = meta.label;
  renderNav(r);
  const list = claims.filter(c => routeOf(c) === r);
  view.innerHTML = `<div class="stack">
    <div class="card pad row wrap"><span class="route r-${r}">${esc(meta.label)}</span><span class="grow">${esc(meta.rule)}</span><span class="muted small">${list.length} claim${list.length === 1 ? '' : 's'}</span></div>
    ${claimsTable(list, meta.label + ' queue')}</div>`;
  wireTable();
}

function claimsTable(list, title) {
  const rows = [...list].sort((a, b) => b.receivedAt.localeCompare(a.receivedAt));
  return `<div class="card">
    <div class="tbl-h"><h2 class="grow">${esc(title)}</h2><input type="search" id="q" placeholder="Search ID, name, policy, file" aria-label="Search claims" />
      ${claims.length ? '<button class="btn sm danger" id="clearAll">Clear all</button>' : ''}</div>
    ${rows.length ? `<div style="overflow-x:auto"><table>
      <thead><tr><th>Claim</th><th>Policyholder</th><th class="hide-m">Type</th><th class="hide-m" style="text-align:right">Est. damage</th><th class="hide-m">Status</th><th>Route</th><th class="hide-m">Received</th></tr></thead>
      <tbody id="rows">${rows.map(c => {
        const d = c.result.decision, x = c.result.extraction;
        const hay = [c.id, holder(c), x.policy.number, c.fileName, lossType(c)].join(' ').toLowerCase();
        return `<tr class="click" data-id="${esc(c.id)}" data-hay="${esc(hay)}" tabindex="0">
          <td><span class="cid">${esc(c.id)}</span><div class="muted small">${esc(c.fileName)}</div></td>
          <td>${esc(holder(c))}${d.missingFields.length ? `<div><span class="tag warn">${d.missingFields.length} missing</span></div>` : ''}</td>
          <td class="hide-m">${esc(lossType(c))}</td>
          <td class="num hide-m">${money(d.estimate)}</td>
          <td class="hide-m">${statusCell(d.route)}</td>
          <td>${routeBadge(d.route)}</td>
          <td class="muted small hide-m" style="white-space:nowrap">${when(c.receivedAt)}</td></tr>`;
      }).join('')}</tbody></table></div><div class="empty" id="noMatch" hidden>No claims match that search.</div>`
      : `<div class="empty">No claims here yet. <a class="link" href="#/intake">Process an FNOL document</a></div>`}
  </div>`;
}
function wireTable() {
  view.querySelectorAll('tr[data-id]').forEach(tr => {
    const open = () => { location.hash = '#/claim/' + tr.dataset.id; };
    tr.addEventListener('click', open);
    tr.addEventListener('keydown', e => { if (e.key === 'Enter') open(); });
  });
  const q = $('#q');
  q?.addEventListener('input', () => {
    const t = q.value.trim().toLowerCase();
    let shown = 0;
    view.querySelectorAll('tr[data-id]').forEach(tr => { const ok = !t || tr.dataset.hay.includes(t); tr.hidden = !ok; shown += ok; });
    const nm = $('#noMatch'); if (nm) nm.hidden = shown > 0;
  });
  $('#clearAll')?.addEventListener('click', () => {
    if (!confirmInline($('#clearAll'), 'Delete all claims?')) return;
    claims = []; save(); localStorage.removeItem(SEQ_KEY); route();
  });
}
/* two-click confirm instead of a blocking dialog */
function confirmInline(btn, text) {
  if (btn.dataset.armed) return true;
  const old = btn.textContent;
  btn.dataset.armed = '1'; btn.textContent = text + ' Click again';
  setTimeout(() => { delete btn.dataset.armed; btn.textContent = old; }, 3000);
  return false;
}

/* ---------- intake ---------- */
const STEPS = [['Received', 'file accepted'], ['Read', 'text from PDF/TXT'], ['Extract', 'claim fields'], ['Validate', 'schema + mandatory'], ['Route', 'priority rules']];
let selected = null;

function renderIntake() {
  $('#title').textContent = 'New claim';
  renderNav('intake');
  const e = health?.extractor;
  view.innerHTML = `
    <div class="intake">
      <div class="stack">
        <div class="card pad stack">
          <div class="drop" id="drop">
            <h2>Drop an FNOL document</h2>
            <p class="muted small" style="margin:0 0 14px">PDF or TXT, up to ${health ? health.maxMb : 10} MB. The fields are extracted, then fixed rules pick the queue.</p>
            <button class="btn primary" id="pick">Choose file</button>
            <input type="file" id="file" accept=".pdf,.txt" hidden aria-label="FNOL document" />
          </div>
          <div id="fileBox" hidden></div>
          <div class="pipe" id="pipe" hidden>${STEPS.map(([a, b], i) => `<div class="step" data-i="${i}"><b>${a}</b>${b}</div>`).join('')}</div>
          <div class="err" id="err" role="alert" hidden></div>
          ${e && e.active === 'form' ? `<div class="note">No LLM key is set, so the offline form reader is extracting fields. It handles labelled FNOL forms (“POLICY NUMBER: …”). For free-text letters, set <code>${esc(e.keyEnv)}</code>.</div>` : ''}
        </div>
        <div id="resultBox"></div>
      </div>
      <aside class="stack">
        <div class="card pad">
          <h3>Sample documents</h3>
          <div id="samples" class="muted small">Loading…</div>
        </div>
        <div class="card pad">
          <h3>Routing rules</h3>
          <ol class="rules-legend">
            <li><b>Missing mandatory data</b> → Manual review</li>
            <li><b>Fraud terms</b> in the narrative → Investigation</li>
            <li><b>Anyone injured</b> → Specialist</li>
            <li><b>Estimate under ${money(health?.fastTrackLimit ?? 25000)}</b> → Fast track</li>
            <li>Otherwise → Manual review</li>
          </ol>
        </div>
      </aside>
    </div>`;
  const input = $('#file'), drop = $('#drop');
  $('#pick').addEventListener('click', () => input.click());
  input.addEventListener('change', () => { if (input.files[0]) choose(input.files[0]); input.value = ''; });
  drop.addEventListener('dragover', ev => { ev.preventDefault(); drop.classList.add('over'); });
  drop.addEventListener('dragleave', () => drop.classList.remove('over'));
  drop.addEventListener('drop', ev => { ev.preventDefault(); drop.classList.remove('over'); if (ev.dataTransfer.files[0]) choose(ev.dataTransfer.files[0]); });
  if (lastResult) showResult(lastResult);
  fetch('/api/samples').then(r => r.json()).then(list => {
    $('#samples').innerHTML = list.map(s => `<button class="sample" data-name="${esc(s.name)}" title="${esc(s.name)}"><span class="mono grow">${esc(s.name)}</span><span class="muted small">${fmtSize(s.bytes)}</span></button>`).join('') || 'None bundled.';
    view.querySelectorAll('.sample').forEach(b => b.addEventListener('click', async () => {
      const r = await fetch('/api/samples/' + encodeURIComponent(b.dataset.name));
      const blob = await r.blob();
      choose(new File([blob], b.dataset.name, { type: b.dataset.name.endsWith('.pdf') ? 'application/pdf' : 'text/plain' }));
    }));
  }).catch(() => { $('#samples').textContent = 'Could not load samples.'; });
}

function choose(file) {
  hideErr();
  const ext = (file.name.split('.').pop() || '').toLowerCase();
  if (!['pdf', 'txt'].includes(ext)) return showErr(`“${file.name}” is not a PDF or TXT file.`);
  if (health && file.size > health.maxMb * 1048576) return showErr(`${file.name} is ${fmtSize(file.size)}; the limit is ${health.maxMb} MB.`);
  if (!file.size) return showErr('That file is empty.');
  selected = file;
  const box = $('#fileBox');
  box.hidden = false;
  box.innerHTML = `<div class="file"><span class="ext">${esc(ext.toUpperCase())}</span><div class="grow"><b>${esc(file.name)}</b><div class="muted small">${fmtSize(file.size)}</div></div>
    <button class="btn sm" id="remove">Remove</button><button class="btn primary" id="go">Process claim</button></div>`;
  $('#remove').addEventListener('click', () => { selected = null; box.hidden = true; $('#pipe').hidden = true; });
  $('#go').addEventListener('click', processSelected);
}

function setStep(i, state) {
  view.querySelectorAll('.step').forEach(s => {
    const k = +s.dataset.i;
    s.className = 'step' + (k < i ? ' done' : k === i ? ' ' + state : '');
  });
}
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function processSelected() {
  if (!selected) return;
  const file = selected, go = $('#go');
  hideErr(); $('#resultBox').innerHTML = '';
  go.disabled = true; go.textContent = 'Processing…'; $('#remove').disabled = true;
  $('#pipe').hidden = false;
  const t0 = performance.now();
  setStep(0, 'run'); await sleep(150);
  setStep(1, 'run');
  const fd = new FormData(); fd.append('file', file);
  const req = fetch('/api/process', { method: 'POST', body: fd });
  const ticker = setTimeout(() => setStep(2, 'run'), 350);
  try {
    const r = await req;
    clearTimeout(ticker);
    if (!r.ok) {
      let msg = `Processing failed (HTTP ${r.status})`;
      try { const j = await r.json(); if (j.detail) msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail); } catch { /* not json */ }
      const failAt = r.status === 502 ? 2 : r.status === 429 ? 0 : 1;
      setStep(failAt, 'fail');
      throw new Error(msg);
    }
    const data = await r.json();
    setStep(3, 'run'); await sleep(180);
    setStep(4, 'run'); await sleep(180);
    setStep(5, 'done');
    const claim = { id: nextId(), fileName: file.name, receivedAt: new Date().toISOString(), seconds: +((performance.now() - t0) / 1000).toFixed(2), result: data };
    claims.push(claim); save();
    lastResult = claim;
    renderNav('intake');
    showResult(claim);
    selected = null; $('#fileBox').hidden = true;
  } catch (e) {
    showErr(e.message === 'Failed to fetch' ? 'Could not reach the server.' : e.message);
    go.disabled = false; go.textContent = 'Process claim'; $('#remove').disabled = false;
  }
}

function showResult(c) {
  const d = c.result.decision;
  $('#resultBox').innerHTML = `<div class="result ${d.route}">
    <div class="row wrap"><span class="cid">${esc(c.id)}</span>${routeBadge(d.route)}<span class="grow"></span><span class="muted small">${c.seconds}s · ${esc(c.result.extractor.kind === 'llm' ? c.result.extractor.model : 'offline form reader')}</span></div>
    <p style="margin:10px 0 12px;font-size:15px">${esc(d.reason)}</p>
    <div class="row wrap"><a class="btn primary" href="#/claim/${esc(c.id)}">Open claim</a><a class="btn" href="#/queue/${d.route}">Go to ${esc(ROUTES[d.route].label)} queue</a></div>
  </div>`;
}
function showErr(m) { const e = $('#err'); if (e) { e.textContent = m; e.hidden = false; } }
function hideErr() { const e = $('#err'); if (e) e.hidden = true; }

/* ---------- claim drawer ---------- */
function openClaim(id) {
  const c = claims.find(x => x.id === id);
  const ov = $('#overlay');
  ov.hidden = false;
  document.body.style.overflow = 'hidden';
  if (!c) {
    $('#dTitle').textContent = id; $('#dSub').textContent = '';
    $('#dBody').innerHTML = `<div class="empty">This claim isn't stored in this browser. Claims live in local storage, so they don't follow you across browsers. <a class="link" href="#/">Back</a></div>`;
    return;
  }
  const { extraction: x, decision: d, extractor, document: doc } = c.result;
  $('#dTitle').textContent = c.id;
  $('#dSub').textContent = `${c.fileName} · received ${when(c.receivedAt)}`;
  const decisive = d.route === 'FAST_TRACK' ? 3 : d.ruleTrace.findIndex((t, i) => t.matched && i < 3);
  const kv = (rows) => `<dl class="kv">${rows.map(([k, v, mandatory]) => `<dt>${esc(k)}</dt><dd class="${v ? '' : mandatory ? 'missing' : 'muted'}">${v ? esc(v) : mandatory ? 'missing' : '—'}</dd>`).join('')}</dl>`;
  const narrative = x.incident.description ? esc(x.incident.description).replace(FRAUD_HL, '<mark>$1</mark>') : '<span class="muted">No description.</span>';
  $('#dBody').innerHTML = `<div class="stack">
    <div class="decision ${d.route}">
      <div class="row wrap">${routeBadge(d.route)}${statusCell(d.route)}<span class="grow"></span><b>${money(d.estimate)}</b></div>
      <p>${esc(d.reason)}</p>
      ${d.flags.length ? `<div style="margin-top:8px">${d.flags.map(f => `<span class="tag">${esc(f)}</span>`).join('')}</div>` : ''}
    </div>
    <div class="card"><div class="tbl-h"><h2 class="grow">Rule trace</h2><span class="muted small">evaluated in order; first match decides</span></div>
      <table class="trace"><tbody>${d.ruleTrace.map((t, i) => `<tr class="${i === decisive ? 'decisive' : ''}">${traceMark(i, t.matched)}<td><b>${i + 1}. ${esc(t.rule)}</b>${i === decisive ? ' <span class="tag">decided</span>' : ''}<div class="muted small">${esc(t.detail)}</div></td></tr>`).join('')}
      ${decisive === -1 ? `<tr class="decisive"><td class="m">→</td><td><b>5. Default</b> <span class="tag">decided</span><div class="muted small">No rule above routed the claim.</div></td></tr>` : ''}</tbody></table></div>
    ${d.missingFields.length ? `<div class="note"><b>Missing:</b> ${d.missingFields.map(esc).join(', ')}</div>` : ''}
    <div class="card pad"><h3>Policy</h3>${kv([['Policy number', x.policy.number, 1], ['Policyholder', x.policy.holder, 1], ['Carrier', x.policy.carrier], ['Effective', [x.policy.effectiveFrom, x.policy.effectiveTo].filter(Boolean).join(' to ')]])}</div>
    <div class="card pad"><h3>Incident</h3>${kv([['Line', x.incident.lossType], ['Date of loss', x.incident.date, 1], ['Time', x.incident.time], ['Location', x.incident.location, 1], ['Authority', x.incident.authority], ['Report no.', x.incident.reportNumber]])}
      <div style="margin-top:12px" class="narr">${narrative}</div></div>
    <div class="card"><div class="tbl-h"><h2>Involved parties</h2></div>${x.parties.length ? `<div style="overflow-x:auto"><table><thead><tr><th>Name</th><th>Role</th><th>Injury</th></tr></thead><tbody>${x.parties.map(p => `<tr><td>${esc(p.name)}${p.contact ? `<div class="muted small">${esc(p.contact)}</div>` : ''}</td><td>${esc(p.role)}</td><td>${p.injuries ? `<span style="color:var(--sp);font-weight:600">${esc(p.injuries)}</span>` : '<span class="muted">None</span>'}</td></tr>`).join('')}</tbody></table></div>` : '<div class="empty">No parties found.</div>'}</div>
    <div class="card"><div class="tbl-h"><h2>Assets</h2></div>${x.assets.length ? `<div style="overflow-x:auto"><table><thead><tr><th>Asset</th><th>ID (VIN / plate)</th><th>Damage</th><th style="text-align:right">Estimate</th></tr></thead><tbody>${x.assets.map(a => `<tr><td>${esc(a.kind)}<div class="muted small">${esc([a.year, a.make, a.model].filter(Boolean).join(' '))}</div></td><td class="mono">${esc(a.identifier || '—')}</td><td>${esc(a.damage || '—')}</td><td class="num">${money(a.estimatedDamage)}</td></tr>`).join('')}</tbody></table></div>` : '<div class="empty">No assets found.</div>'}</div>
    <div class="card pad"><h3>Processing</h3>${kv([['Extractor', extractor.kind === 'llm' ? `${extractor.provider} · ${extractor.model} (${extractor.attempts} attempt${extractor.attempts > 1 ? 's' : ''})` : 'Offline form reader'], ['Document', `${doc.type.toUpperCase()} · ${doc.pages} page${doc.pages > 1 ? 's' : ''} · ${fmtSize(doc.bytes)} · ${doc.chars.toLocaleString()} characters`], ['Timings', `extract ${c.result.timings.extractMs} ms · route ${c.result.timings.routeMs} ms · end to end ${c.seconds}s`]])}</div>
    <details class="card pad"><summary>Document text</summary><pre class="json" style="margin-top:12px">${esc(doc.preview)}</pre></details>
    <details class="card pad"><summary>Raw JSON</summary><pre class="json" style="margin-top:12px">${esc(JSON.stringify(c.result, null, 2))}</pre></details>
    <div class="row wrap"><button class="btn" id="dl">Download JSON</button><span class="grow"></span><button class="btn danger" id="del">Delete claim</button></div>
  </div>`;
  $('#dl').addEventListener('click', () => {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([JSON.stringify({ id: c.id, fileName: c.fileName, receivedAt: c.receivedAt, ...c.result }, null, 2)], { type: 'application/json' }));
    a.download = `${c.id}.json`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });
  $('#del').addEventListener('click', () => {
    if (!confirmInline($('#del'), 'Delete this claim?')) return;
    claims = claims.filter(x => x.id !== c.id); save();
    if (lastResult?.id === c.id) lastResult = null;
    closeDrawer(true);
  });
  $('#dClose').focus();
}
/* rules 1-3 are red flags when they match; rule 4 (cheap enough to fast-track) is good when it matches */
function traceMark(i, matched) {
  const good = i === 3 ? matched : !matched;
  return `<td class="m" style="color:${good ? 'var(--ft)' : i === 3 ? 'var(--mr)' : 'var(--inv)'}" aria-label="${matched ? 'rule matched' : 'rule not matched'}">${good ? '✓' : i === 3 ? '✗' : '!'}</td>`;
}
function closeDrawer(nav) {
  $('#overlay').hidden = true;
  document.body.style.overflow = '';
  if (nav) location.hash = view.dataset.page || '#/';
}
$('#dClose').addEventListener('click', () => closeDrawer(true));
$('#overlay').addEventListener('click', e => { if (e.target.id === 'overlay') closeDrawer(true); });
addEventListener('keydown', e => { if (e.key === 'Escape' && !$('#overlay').hidden) closeDrawer(true); });

/* ---------- boot ---------- */
fetch('/api/health').then(r => r.json()).then(h => { health = h; }).catch(() => { health = null; }).finally(() => route());
