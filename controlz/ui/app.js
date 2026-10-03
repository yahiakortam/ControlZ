'use strict';
const $ = s => document.querySelector(s);
function icon(kind) {
  const paths = {
    undo:'<path d="M9 5 4 10l5 5M4 10h9a6 6 0 0 1 0 12" transform="translate(0 -3)"/>',
    shield:'<path d="m12 3 8 3v5c0 5-4 8-8 10-4-2-8-5-8-10V6l8-3Z"/><path d="m8 12 3 3 5-6"/>',
    terminal:'<rect x="3" y="4" width="18" height="16" rx="3"/><path d="m7 9 3 3-3 3m6 0h4"/>',
    history:'<path d="M3 10a9 9 0 1 1 2 8M3 4v6h6m3-4v6l4 2"/>',
    grid:'<rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/>',
    search:'<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',
    check:'<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
    computer:'<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8m-4-4v4"/>',
    folder:'<path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v10H3Z"/>'
  };
  return `<svg class="line-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[kind] || paths.shield}</svg>`;
}
const pending = new Map();
let serial = 0;
function api(command, args = {}) {
  return new Promise((resolve, reject) => {
    const id = ++serial;
    pending.set(id, {resolve, reject});
    if (!window.webkit?.messageHandlers?.controlz) {
      pending.delete(id);
      reject(new Error('Open ControlZ.app to connect to your local history.'));
      return;
    }
    window.webkit.messageHandlers.controlz.postMessage(JSON.stringify({id, command, ...args}));
  });
}
window.receive = ({id, result, error}) => {
  const p = pending.get(id);
  if (!p) return;
  pending.delete(id);
  error ? p.reject(new Error(error)) : p.resolve(result);
};
let state = {events: [], roots: [], actions: [], coverage: [], sessions: [], gaps: [], metrics: {}, storage: 0, limit: 2 * 1024**3};
let filter = 'all', view = 'runs', expanded = new Set(), loading = false, stateSignature = '';
let theme = localStorage.getItem('theme') || 'system';
let restoreSelection = null, restoreSession = null, planning = false;
let investigation = null;
let selectedRun = null, restoreRun = null;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const name = p => (p || '').split('/').pop();
const bytes = n => n >= 1024**3 ? (n / 1024**3).toFixed(1) + ' GB' : n >= 1024**2 ? (n / 1024**2).toFixed(1) + ' MB' : n >= 1024 ? (n / 1024).toFixed(1) + ' KB' : n + ' B';
const startOfDay = d => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()/1000;
const recoverable = e => Boolean(e.recoverable);
let toastTimer;
function toast(text) {
  $('#toast').textContent = text;
  $('#toast').classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $('#toast').classList.remove('show'), 6500);
}
async function protectFolder() {
  try {
    toast('Choose a folder. Initial recovery copies may take a moment.');
    const result = await api('choose');
    if (result) toast('Baseline captured. Check Protection for coverage and any gaps.');
    await refresh();
  } catch (e) { toast(e.message); }
}
async function discoverMac() {
  $('#discovered-folders').innerHTML = '<p>Finding your everyday folders and projects…</p>';
  $('#protect-dialog').showModal();
  $('#confirm-protect').disabled = true;
  try {
    const candidates = await api('discover');
    $('#discovered-folders').innerHTML = candidates.map(c => `<label class="discover-row"><input type="checkbox" value="${esc(c.path)}" ${c.available ? 'checked' : 'disabled'}><div><b>${esc(c.name)}</b><small>${esc(c.path)}</small></div><span class="status-pill ${c.available ? '' : 'unavailable'}">${c.available ? esc(c.category) : 'Not present'}</span></label>`).join('');
    $('#confirm-protect').disabled = false;
  } catch (e) { toast(e.message); }
}
async function enroll() {
  const paths = [...document.querySelectorAll('#discovered-folders input:checked')].map(e => e.value);
  $('#protect-dialog').close();
  toast('Protection is starting. The coverage screen will show progress.');
  setView('coverage');
  try {
    const results = await api('protect_mac', {paths});
    const failures = results.filter(r => !r.ok);
    toast(failures.length ? `${failures.length} locations need attention. See Protection for details.` : 'Initial protection is ready. App and package history is now watching for changes.');
    await refresh();
  } catch (e) { toast(e.message); }
}
function matches(action) {
  let q = $('#search').value.trim().toLowerCase();
  const today = startOfDay(new Date());
  if (/\btoday\b/.test(q) && action.time < today) return false;
  if (/\byesterday\b/.test(q)) {
    const d = new Date(); d.setDate(d.getDate()-1);
    if (action.time >= today || action.time < startOfDay(d)) return false;
  }
  const hour = q.match(/(?:around|at)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?/);
  if (hour) {
    let h = Number(hour[1]);
    if (hour[3] === 'pm' && h < 12) h += 12;
    if (hour[3] === 'am' && h === 12) h = 0;
    if (new Date(action.time * 1000).getHours() !== h) return false;
    q = q.replace(hour[0], '');
  }
  const kinds = {deleted:'deleted', deletions:'deleted', disappear:'deleted', modified:'modified', edited:'modified', created:'created', renamed:'renamed', moved:'moved', install:'installed', installed:'installed', updated:'updated', removed:'removed'};
  for (const [word, kind] of Object.entries(kinds)) {
    const re = new RegExp('\\b' + word + '\\b', 'g');
    if (re.test(q)) {
      if (!action.kind.includes(kind)) return false;
      q = q.replace(re, '');
    }
  }
  q = q.replace(/\b(show|everything|all|files|file|today|yesterday|what|changed|when|did|this|was|happened|around|at|my|the|i)\b/g, '').replace(/[?“”"?]/g, '').trim();
  const haystack = JSON.stringify([action.title, action.root, action.source, action.events.map(e => [e.before?.path, e.after?.path, e.before?.version, e.after?.version])]).toLowerCase();
  return !q || q.split(/\s+/).every(t => haystack.includes(t));
}
function filtered() {
  return (state.actions || []).filter(a => (view !== 'recovery' || a.recoverable) &&
    (filter === 'all' || a.kind === filter || (filter === 'moved' && a.kind === 'renamed') || (filter === 'system' && ['app','package','config'].includes(a.source))) && matches(a));
}
function eventDetail(e) {
  let note = e.done ? 'Recovered to ' + e.result : e.expired ? 'Recovery version expired under your retention policy' :
    e.before?.reason || (e.kind === 'created' ? 'History only · new files are not automatically deleted' :
    ['app','package'].includes(e.source) ? 'Inventory evidence only · automatic reversal is unsupported' :
    e.kind === 'modified' ? 'Previous version is available beside the current file' : 'Destinations are rechecked before recovery');
  const compareButton = (['app','package'].includes(e.source) || (!e.before?.dir && !e.after?.dir)) && !e.expired;
  return `<div class="detail-item"><div><code>${esc((e.before || e.after).path)}</code>${e.before && e.after ? `<small>→ ${esc(e.after.path)}${e.before.version ? ` · ${esc(e.before.version)} → ${esc(e.after.version)}` : ''}</small>` : ''}<small>${esc(note)}</small></div><div class="item-actions">${compareButton ? `<button data-compare="${e.id}">Compare</button>` : ''}${recoverable(e) ? `<button class="restore" data-restore="${e.id}">Restore</button>` : ''}</div></div>`;
}
function cards(actions) {
  let day = '', html = '';
  const today = startOfDay(new Date());
  for (const a of actions) {
    const d = new Date(a.time * 1000);
    const dayLabel = a.time >= today ? 'TODAY' : d.toLocaleDateString(undefined, {month:'long', day:'numeric', year:'numeric'}).toUpperCase();
    if (dayLabel !== day) { html += `<div class="day">${esc(dayLabel)}</div>`; day = dayLabel; }
    const open = expanded.has(a.id), single = a.events.length === 1;
    const icon = ({deleted:'⌫', modified:'≋', created:'＋', moved:'↗', renamed:'↔'})[a.kind] || (a.source === 'app' ? '▣' : '◇');
    const badge = a.done ? 'Recovered' : a.fully_recoverable ? 'Recovery available' : a.recoverable ? 'Partial recovery' : 'History only';
    html += `<div class="event-row"><div class="event-time">${esc(d.toLocaleTimeString(undefined,{hour:'numeric',minute:'2-digit'}))}</div><article class="event-card"><div class="event-top"><div class="event-icon ${esc(a.kind)}">${icon}</div><div class="event-copy"><h3 title="${esc(a.title)}">${esc(a.title)}</h3><p>${esc(a.source === 'files' ? name(a.root) : ({app:'Applications',package:'Homebrew',config:'Configuration'})[a.source] || a.source)} / ${a.count} ${a.count === 1 ? 'item' : 'items'} · ${esc(single ? (a.events[0].after || a.events[0].before).path : a.root)}</p></div><div class="event-actions"><span class="badge ${a.recoverable ? '' : 'neutral'}">${badge}</span>${a.fully_recoverable ? `<button class="restore" data-action="${a.id}">↶ ${single ? 'Restore' : 'Restore action'}</button>` : ''}<button class="details-toggle" aria-label="Expand technical details" aria-expanded="${open}" data-expand="${a.id}">${open ? '⌃' : '⌄'}</button></div></div>${open ? `<div class="details">${a.events.map(eventDetail).join('')}<div class="technical">${esc(a.evidence)}<br>Originating process: ${esc(a.actor)} · ${esc(d.toLocaleString())}${!a.fully_recoverable && a.recoverable ? '<br>Some items have no recovery copy. Restore available items individually.' : ''}</div></div>` : ''}</article></div>`;
  }
  return html;
}
function renderCoverage() {
  const rows = state.coverage || [];
  const protectedFiles = rows.filter(r => r.status === 'protected' && !r.path.startsWith('app:') && !r.path.startsWith('package:'));
  $('#coverage-panel').innerHTML = `<div class="panel-heading"><div><h2>Know exactly what’s protected.</h2><p>Protection starts with a durable copy, not a promise.</p></div><button class="primary" data-discover>◇ Protect this Mac</button></div>${rows.length ? rows.map(r => `<div class="coverage-row"><span>◇</span><div><b>${esc(r.path.startsWith('app:') ? 'Applications inventory' : r.path.startsWith('package:') ? 'Homebrew inventory' : r.path.startsWith('config:') ? 'Shell & Git configuration' : name(r.path))}</b><small>${esc(r.path)}<br>${esc(r.detail)}</small></div><span class="status-pill ${esc(r.status)}">${esc(r.status)}</span></div>`).join('') : '<p class="coverage-note">Start protection to capture your everyday folders and discover projects automatically.</p>'}<div class="coverage-health"><div><b>${protectedFiles.length}</b><span>Locations with complete eligible baselines</span></div><div><b>${state.metrics?.scans || 0}</b><span>Reconciliations this session</span></div><div><b>${state.metrics?.last_scan_seconds || 0}s</b><span>Last reconciliation</span></div></div><p class="coverage-note">${bytes(state.storage)} used of ${bytes(state.limit)}. Full disk access does not mean every file is protected. Exclusions, cloud-only files and failed captures remain outside recovery.</p>${state.gaps?.length ? `<h2 class="gaps-heading">Recovery gaps (up to 100)</h2>${state.gaps.map(g => `<div class="gap"><code>${esc(g.path)}</code><span>${esc(g.reason)}</span></div>`).join('')}` : ''}<p class="coverage-note">${state.last_audit ? `Last integrity check: ${new Date(state.last_audit.time * 1000).toLocaleString()} · ${state.last_audit.checked} verified · ${state.last_audit.failures.length} failures` : 'Run an integrity check from Settings to verify stored recovery contents.'}</p><button class="subtle" data-permissions>Open macOS Full Disk Access settings ↗</button><button class="subtle" data-refresh>Recheck monitored locations</button>`;
}
function render() {
  const today = startOfDay(new Date()), todays = state.events.filter(e => e.time >= today), r = state.events.filter(recoverable);
  $('#stat-recovery').textContent = (state.actions || []).filter(a => a.recoverable).length;
  $('#stat-changes').textContent = todays.length;
  $('#stat-deleted').textContent = todays.filter(e => e.kind === 'deleted').length;
  $('#nav-count').textContent = state.actions?.length || 0;
  $('#event-total').textContent = state.actions?.length || 0;
  $('#storage').textContent = bytes(state.storage) + ' of ' + bytes(state.limit) + ' recovery storage';
  const indexing = state.enrollment?.status === 'indexing' || Object.keys(state.progress || {}).length;
  const issue = (state.coverage || []).some(r => ['partial','inaccessible'].includes(r.status));
  $('#status').innerHTML = '<i></i> ' + (state.paused ? 'Paused' : indexing ? 'Capturing baseline' : issue ? 'Coverage needs attention' : state.roots.length ? 'Monitoring' : 'Ready to protect');
  $('#pause').textContent = state.paused ? '▷' : 'Ⅱ';
  $('#pause').title = state.paused ? 'Resume monitoring' : 'Pause monitoring';
  $('#warning').hidden = !state.warning;
  $('#warning').textContent = state.warning ? 'Folder history: ' + state.warning : '';
  $('#progress-banner').hidden = !indexing;
  $('#progress-banner').innerHTML = `<b>Capturing your first recovery versions…</b><p>${esc(state.enrollment?.current || Object.keys(state.progress || {})[0] || '')}${state.enrollment?.total ? ` · ${state.enrollment.completed} of ${state.enrollment.total} folders finished` : ''}</p><p>You can keep using the app. A location is protected only after its baseline finishes.</p>`;
  const jobs = state.sessions || [];
  $('#recovery-jobs').hidden = !jobs.length;
  $('#recovery-jobs').innerHTML = '<b>Recovery needs attention</b>' + jobs.map(j => `<div class="job"><div>${j.steps.filter(s => s.status === 'complete').length} of ${j.steps.length} items restored<small>${esc(j.error || 'Interrupted before completion. Resume safely from the saved journal.')}${j.steps.filter(s => s.preserved).map(s => '<br>Current contents preserved at: ' + esc(s.plan.backup)).join('')}</small></div><button data-resume="${j.id}">Resume</button><button data-cancel-job="${j.id}">Dismiss</button></div>`).join('');
  $('#folders').innerHTML = state.roots.length ? state.roots.map(p => `<div class="folder" title="${esc(p)}"><span>▱</span><b>${esc(name(p))}</b><button data-remove="${esc(p)}" title="Stop watching this folder">×</button></div>`).join('') : '<p class="empty-folder">A little protection goes a long way.<br>Start with Protect this Mac.</p>';
  $('#runs-panel').hidden = view !== 'runs';
  $('.stats').hidden = view === 'runs';
  if (view === 'runs') renderRuns();
  $('#overview').hidden = view !== 'overview';
  $('#coverage-panel').hidden = view !== 'coverage';
  $('#investigate-panel').hidden = view !== 'investigate';
  $('#timeline-section').hidden = ['runs','coverage','investigate'].includes(view);
  $('#overview').innerHTML = `<h2>Room to experiment.</h2><p>${state.roots.length} monitored folders · ${r.length} captured actions with recovery information.</p><p>${bytes(state.storage)} of local, shared recovery storage.</p><div class="overview-grid"><div><label>Successfully recovered items</label><strong>${state.events.filter(e => e.done).length}</strong></div><div><label>App & package changes today</label><strong>${todays.filter(e => ['app','package'].includes(e.source)).length}</strong></div></div><p class="note">${state.total_events || 0} changes recorded. The timeline displays the latest 5,000 items; Investigate searches the selected historical window. All recovery plans are checked before execution.</p>`;
  if (view === 'coverage') renderCoverage();
  if (view === 'investigate' && investigation) $('#investigate-results').innerHTML = cards(investigation.actions);
  const actions = filtered();
  $('#result-count').textContent = actions.length + ' actions';
  let html = cards(actions);
  if (!actions.length) html = `<div class="empty"><div class="empty-icon">${state.events.length ? '⌕' : '↶'}</div><h2>${state.events.length ? 'No matching changes.' : state.roots.length ? 'Ready for what comes next.' : 'Good ideas deserve a way back.'}</h2><p>${state.events.length ? 'Try a filename, “deleted today”, “installed yesterday”, or “around 3 PM”.' : state.roots.length ? 'Changes will appear here as you work. See Protection for the exact coverage of your files.' : 'Protect your everyday files, discover projects, and keep a local history of important changes.'}</p>${!state.roots.length ? '<button class="primary" data-discover>Protect this Mac</button><div class="steps"><span><b>01</b> Capture a baseline</span><span><b>02</b> Make something</span><span><b>03</b> Find your way back</span></div>' : ''}</div>`;
  $('#timeline').innerHTML = html;
}
function setView(next) {
  view = next;
  document.querySelectorAll('nav button').forEach(b => b.classList.toggle('active', b.dataset.view === view));
  const names = {runs:'Protected runs', timeline:'Timeline', overview:'Overview', recovery:'Recoverable', coverage:'Protection', investigate:'Investigate'};
  $('#page-name').textContent = names[view];
  $('#title').textContent = ({runs:'Protected runs',timeline:'Your Mac, with a way back.',overview:'A calmer view of your Mac.',recovery:'A way back, when you need it.',coverage:'Confidence starts with coverage.',investigate:'Find the change that matters.'})[view];
  $('#subtitle').textContent = view === 'runs' ? 'A clear starting point for whatever comes next.' : 'See what changed. Review the details. Find your way back.';
  render();
}
async function refresh() {
  if (loading) return;
  loading = true;
  try {
    const next = await api('state'), signature = JSON.stringify(next);
    window.controlzReady = true;
    if (signature !== stateSignature) { state = next; stateSignature = signature; render(); }
  }
  catch (e) { toast(e.message); }
  finally { loading = false; }
}
async function preview(selection, reset = true) {
  if (planning) return;
  planning = true;
  $('#restore-error').hidden = true;
  $('#confirm-restore').disabled = true;
  try {
    if (restoreSession?.status === 'preview') await api(restoreRun ? 'run_cancel' : 'cancel_session', {session:restoreSession.id, run:restoreRun});
    restoreRun = selection.run || null;
    restoreSession = null;
    restoreSelection = selection;
    if (reset) $('#replace-original').checked = false;
    $('#replace-original').closest('label').hidden = Boolean(restoreRun);
    const replace = $('#replace-original').checked;
    const plan = restoreRun ? await api('run_preview', {run:restoreRun, events:selection.events}) : selection.action ? await api('preview_action', {action:selection.action, replace}) : await api('preview_events', {events:selection.events, replace});
    restoreSession = plan;
    $('#restore-explanation').textContent = `${plan.steps.length} ${plan.steps.length === 1 ? 'item' : 'items'} · ${bytes(plan.bytes)} of captured file contents. Review every destination before continuing.`;
    $('#restore-steps').innerHTML = plan.steps.map(s => `<div class="plan-item"><label>${s.plan.operation === 'move' ? 'MOVE BACK TO' : s.plan.operation === 'mkdir' ? 'RECREATE FOLDER' : 'RESTORE TO'}</label><code>${esc(s.plan.target)}</code>${s.plan.backup ? `<p>Preserve current file at:</p><code>${esc(s.plan.backup)}</code>` : ''}</div>`).join('');
    $('#restore-note').textContent = 'Only captured items are included. Excluded files and uncaptured versions cannot be restored. Contents and basic permissions are recovered; extended metadata is not. Recovery progress is saved so interrupted actions can resume.';
    if (!$('#restore-dialog').open) $('#restore-dialog').showModal();
    $('#confirm-restore').disabled = false;
  } catch (e) {
    $('#restore-error').textContent = e.message;
    $('#restore-error').hidden = false;
    toast(e.message);
  }
  finally { planning = false; }
}
async function cancelPreview() {
  $('#restore-dialog').close();
  if (restoreSession?.status === 'preview') {
    const id = restoreSession.id; restoreSession = null;
    try { await api(restoreRun ? 'run_cancel' : 'cancel_session', {session:id, run:restoreRun}); } catch (e) { toast(e.message); }
  }
}
async function execute(session, run = null) {
  try {
    const result = await api(run ? 'run_recover' : 'execute_session', {session, run});
    if (restoreSession?.id === session) restoreSession = result;
    toast(result.status === 'complete' ? `Recovered ${result.steps.length} items successfully.` : `Recovery paused safely: ${result.error}`);
    await refresh();
  } catch (e) { toast(e.message); }
}
async function showComparison(id) {
  try {
    const result = await api('compare', {event:id});
    $('#diff-content').textContent = result.text + (result.truncated ? '\n… comparison truncated' : '');
    $('#diff-dialog').showModal();
  } catch (e) { toast(e.message); }
}
document.addEventListener('click', async event => {
  const b = event.target.closest('button');
  if (!b) return;
  if (b.dataset.view) setView(b.dataset.view);
  if (b.dataset.filter) {
    filter = b.dataset.filter;
    document.querySelectorAll('[data-filter]').forEach(x => x.classList.toggle('selected', x === b));
    render();
  }
  if (b.dataset.expand) { expanded.has(b.dataset.expand) ? expanded.delete(b.dataset.expand) : expanded.add(b.dataset.expand); render(); }
  if (b.dataset.restore) preview({events:[b.dataset.restore]});
  if (b.dataset.action) preview({action:b.dataset.action});
  if (b.dataset.compare) showComparison(b.dataset.compare);
  if (b.hasAttribute('data-discover')) discoverMac();
  if (b.hasAttribute('data-permissions')) api('permissions').catch(e => toast(e.message));
  if (b.hasAttribute('data-refresh')) { await api('refresh'); toast('Reconciliation queued. Coverage will update as checks finish.'); }
  if (b.dataset.resume) { b.disabled = true; await execute(b.dataset.resume); }
  if (b.dataset.cancelJob) { await api('cancel_session', {session:b.dataset.cancelJob}); await refresh(); }
  if (b.dataset.remove) {
    try { await api('remove', {path:b.dataset.remove}); toast('Monitoring stopped. Retained recovery history is still available.'); await refresh(); }
    catch (e) { toast(e.message); }
  }
});
$('#search').addEventListener('input', render);
document.addEventListener('keydown', e => { if (e.metaKey && e.key === 'k') { e.preventDefault(); $('#search').focus(); } });
$('#protect').onclick = startRun;
['#add-folder','#add-small'].forEach(s => $(s).onclick = protectFolder);
$('#confirm-protect').onclick = enroll;
$('#cancel-protect').onclick = () => $('#protect-dialog').close();
$('#permissions').onclick = () => api('permissions').catch(e => toast(e.message));
$('#pause').onclick = async () => { try { await api('pause'); await refresh(); } catch (e) { toast(e.message); } };
$('#settings').onclick = () => {
  const options = state.settings || {budget:2*1024**3, max_file:32*1024**2, retention_days:30};
  $('#storage-budget').value = options.budget / 1024**3;
  $('#file-limit').value = options.max_file / 1024**2;
  $('#retention').value = options.retention_days;
  $('#settings-dialog').showModal();
};
$('#storage-form').onsubmit = async e => {
  e.preventDefault();
  try {
    await api('configure', {values:{budget:Math.round(Number($('#storage-budget').value)*1024**3), max_file:Math.round(Number($('#file-limit').value)*1024**2), retention_days:Number($('#retention').value)}});
    $('#policy-result').textContent = 'Storage policy saved. Historical versions expire during scheduled maintenance.';
    await refresh();
  } catch (e) { toast(e.message); }
};
$('#audit').onclick = async () => {
  $('#audit').disabled = true;
  $('#audit-result').textContent = 'Verifying stored recovery contents…';
  try { const r = await api('audit'); $('#audit-result').textContent = `${r.checked} versions verified; ${r.failures.length} integrity failures.`; await refresh(); }
  catch (e) { $('#audit-result').textContent = e.message; }
  finally { $('#audit').disabled = false; }
};
$('#close-settings').onclick = () => $('#settings-dialog').close();
$('#cancel-restore').onclick = cancelPreview;
$('#restore-dialog').addEventListener('cancel', e => { e.preventDefault(); cancelPreview(); });
$('#replace-original').onchange = () => preview(restoreSelection, false);
$('#confirm-restore').onclick = async () => {
  if (!restoreSession) return;
  $('#confirm-restore').disabled = true;
  $('#restore-dialog').close();
  await execute(restoreSession.id, restoreRun);
  if (restoreRun) await showRun(restoreRun);
};
$('#close-diff').onclick = () => $('#diff-dialog').close();
const localDateTime = d => new Date(d.getTime() - d.getTimezoneOffset()*60000).toISOString().slice(0,16);
$('#investigate-to').value = localDateTime(new Date());
$('#investigate-from').value = localDateTime(new Date(Date.now()-86400000));
$('#investigate-form').onsubmit = async e => {
  e.preventDefault();
  try {
    investigation = await api('investigate', {start:new Date($('#investigate-from').value).getTime()/1000, end:new Date($('#investigate-to').value).getTime()/1000+59.999, path:$('#investigate-path').value});
    $('#investigate-summary').textContent = investigation.summary + ' ' + investigation.note + (investigation.truncated ? ' Showing the newest 20,000 changes in this window.' : '');
    $('#investigate-results').innerHTML = cards(investigation.actions) || '<p class="coverage-note">No recorded changes in this window.</p>';
  } catch (e) { toast(e.message); }
};
function setTheme() {
  if (theme === 'system') delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
  $('#theme').innerHTML = '<span>◐</span> Appearance: ' + theme;
  localStorage.setItem('theme', theme);
}
$('#theme').onclick = () => { theme = ({system:'dark', dark:'light', light:'system'})[theme]; setTheme(); };
$('#filters').insertAdjacentHTML('beforeend', '<button data-filter="system">Apps & environment</button>');
$('.brand-icon').innerHTML = icon('undo');
$('.computer').innerHTML = icon('computer');
$('.local > span').innerHTML = icon('shield');
for (const [viewName, symbol] of Object.entries({runs:'terminal',timeline:'history',overview:'grid',recovery:'undo',coverage:'shield',investigate:'search'})) {
  document.querySelector(`nav [data-view="${viewName}"] > span`).innerHTML = icon(symbol);
}
setTheme(); setView('runs'); refresh(); setInterval(refresh, 2500);


function renderRuns() {
  const runs = state.runs || [];
  $('#runs-panel').innerHTML = `<section class="run-intro"><div class="hero-copy"><div class="eyebrow">CONFIDENCE TO CREATE</div><h2>A little freedom.<br>A way back.</h2><p>A saved starting point for your next project task.<br>Work freely, then review what changed.</p><div class="hero-label">${icon('shield')} Local files. Thoughtful recovery.</div></div><div class="run-art" aria-hidden="true"><div class="art-orbit"></div><div class="art-sheet back"></div><div class="art-sheet front"><span></span><span></span><span></span><div class="art-return">${icon('undo')}</div></div></div><div class="run-steps"><div><b>01</b><span>Capture<small>Save your starting point</small></span></div><div><b>02</b><span>Create<small>Work in your terminal</small></span></div><div><b>03</b><span>Recover<small>Review before restoring</small></span></div></section><div class="timeline-title run-list-heading"><h2>Recent runs <span>${runs.length}</span></h2><span class="section-caption">Your work, with history</span></div>${runs.length ? runs.map(r => `<article class="run-card"><div class="event-icon">${icon('terminal')}</div><div class="run-copy"><h3>${esc(name(r.root))}</h3><p>${esc(r.agent)} <span class="separator">·</span> ${esc(new Date(r.created*1000).toLocaleString())}</p><small class="run-location" title="${esc(r.root)}">${esc(r.root)}</small>${r.error ? `<small class="run-warning">${esc(r.error)}</small>` : ''}<small>${r.status === 'review' ? `${r.count} net changes · ${bytes(r.storage || 0)} saved` : r.busy ? 'Active in Terminal. Exit the agent to finish.' : r.status === 'ready' ? 'Baseline ready to launch.' : 'Open for details and next steps.'}</small></div><span class="status-pill">${esc(r.status === 'review' ? 'Ready to review' : r.status)}</span><button data-run="${r.id}">${r.status === 'review' ? 'Review changes' : 'Open run'} <span aria-hidden="true">→</span></button></article>`).join('') : `<div class="runs-empty"><div class="empty-mark">${icon('history')}</div><div><h3>Your next run starts here.</h3><p>Choose a project with <strong>Start protected run</strong> above.</p></div></div>`}<div class="run-assurances"><div>${icon('shield')}<span><b>Private by design</b><small>Recovery copies stay on this Mac.</small></span></div><div>${icon('check')}<span><b>You stay in control</b><small>Preview restores. Review conflicting edits.</small></span></div></div><details class="run-policy"><summary>Protection scope & storage</summary><p>Eligible local project files only. External actions and excluded files are outside protection. Copies remain until you discard the run. Run storage has a separate budget equal to your configured limit, with up to 512 MB per run.</p></details>`;
}
async function startRun() {
  $('#protect').disabled = true;
  try {
    toast('Choose a project. ControlZ will verify its eligible files before launch.');
    const r = await api('run_prepare');
    if (r) { await refresh(); await showRun(r.id); }
  } catch (e) { toast(e.message); await refresh(); }
  finally { $('#protect').disabled = false; }
}
async function showRun(id) {
  try {
    const r = await api('run_detail', {run:id});
    selectedRun = r;
    $('#run-title').textContent = name(r.root);
    $('#run-error').hidden = true;
    const review = r.status === 'review';
    $('#run-content').innerHTML = `<p class="run-path">${esc(r.root)}</p><p class="note">Local project files · New files are kept · Later edits need review</p><details><summary>Coverage & limits</summary><p class="note">${esc(r.limitations)} Folder monitoring’s pause button does not pause this run.</p></details>${r.error ? `<p class="run-warning">${esc(r.error)}</p>` : ''}${review ? `<h3>Changes during this run</h3><p class="note">Select files to recover. Later edits are blocked for review. Renamed paths appear as deleted + created; the new path is kept.</p>${r.truncated ? '<p class="run-warning">Showing the newest 20,000 items. Narrow recovery to the visible selection.</p>' : ''}${r.sessions.map(s => `<div class="job"><div>Interrupted recovery<small>${esc(s.error)}</small></div><button data-run-resume="${s.id}" data-run-id="${id}">Resume</button></div>`).join('')}<div class="run-events">${r.events.map(e => `<div class="run-event"><input aria-label="Select ${esc((e.before || e.after).path)}" type="checkbox" value="${e.id}" ${e.recovery_status === 'ready' ? 'checked' : 'disabled'}><div><b>${esc((e.before || e.after).path.slice(r.root.length+1))}</b><small>${esc(e.kind)} · ${esc(e.recovery_status)}</small><small>${esc(e.recovery_note)}</small>${e.result ? `<small>Restored: ${esc(e.result)}</small>` : ''}</div>${!(e.before || e.after).dir ? `<button data-run-compare="${e.id}" data-run-id="${id}">Compare</button>` : ''}</div>`).join('') || '<p class="note">No net changes to eligible files were captured.</p>'}</div>` : `<h3>${r.files || 0} eligible files captured</h3>${r.status === 'ready' ? `<label class="run-agent-label">Run with<select id="run-agent"><option value="claude" ${r.claude_available ? '' : 'disabled'}>Claude Code${r.claude_available ? '' : ' — not installed'}</option><option value="terminal" ${r.claude_available ? '' : 'selected'}>Protected Terminal</option></select></label><p class="note">Protected Terminal opens a shell in this project. Run your agent or commands there, then type exit to finish. Claude Code requires its own installation and sign-in.</p>` : ''}<p>${r.excluded_count || 0} excluded paths · ${bytes(r.storage || 0)} stored</p><details><summary>Review excluded paths</summary>${(r.exclusions || []).map(x => `<p class="note">${esc(x.path)}<br>${esc(x.reason)}</p>`).join('') || '<p class="note">No excluded paths found in the initial scan.</p>'}</details><p class="note">The baseline is refreshed immediately before launch. Leave the agent’s normal permission checks enabled. Exit the agent or protected shell to finish the run; stop any background commands it starts before reviewing recovery.</p>`}<div class="run-secondary">${!r.busy && ['running','capturing','finalizing','capture_failed'].includes(r.status) ? '<button data-finish-run>Finalize interrupted run</button>' : ''}${!r.busy && ['ready','review','failed'].includes(r.status) ? '<button data-discard-run>Discard run and recovery copies…</button>' : ''}</div>`;
    $('#run-primary').textContent = review ? 'Preview selected recovery' : 'Open protected run';
    $('#run-primary').disabled = !review && r.status !== 'ready';
    $('#run-primary').hidden = !review && r.status !== 'ready';
    if (!$('#run-dialog').open) $('#run-dialog').showModal();
  } catch (e) { toast(e.message); }
}
$('#close-run').onclick = () => $('#run-dialog').close();
$('#run-primary').onclick = async () => {
  const r = selectedRun;
  $('#run-primary').disabled = true;
  try {
    if (r.status === 'ready') {
      await api('run_launch', {run:r.id, agent:$('#run-agent').value});
      $('#run-dialog').close();
      toast('Terminal is opening. Exit the agent or protected shell when finished, then review this run.');
    } else {
      const ids = [...document.querySelectorAll('.run-events input:checked')].map(x => x.value);
      if (!ids.length) throw new Error('Select at least one recoverable item.');
      await preview({run:r.id, events:ids});
    }
    await refresh();
  } catch (e) { $('#run-error').textContent = e.message; $('#run-error').hidden = false; }
  finally { $('#run-primary').disabled = false; }
};
let runConfirmation = null;
$('#run-confirm-cancel').onclick = () => $('#run-confirm').close();
$('#run-confirm-go').onclick = async () => {
  $('#run-confirm-go').disabled = true;
  try {
    await api(runConfirmation.command, {run:runConfirmation.id});
    $('#run-confirm').close(); $('#run-dialog').close();
    await refresh();
    if (runConfirmation.command === 'run_finish') await showRun(runConfirmation.id);
  } catch (e) { toast(e.message); }
  finally { $('#run-confirm-go').disabled = false; }
};
document.addEventListener('click', async event => {
  const b = event.target.closest('button');
  if (!b) return;
  try {
    if (b.hasAttribute('data-start-run')) await startRun();
    if (b.dataset.run) await showRun(b.dataset.run);
    if (b.dataset.runCompare) {
      const result = await api('run_compare', {run:b.dataset.runId, event:b.dataset.runCompare});
      $('#diff-content').textContent = result.text;
      $('#diff-dialog').showModal();
    }
    if (b.dataset.runResume) {
      await execute(b.dataset.runResume, b.dataset.runId);
      await showRun(b.dataset.runId);
    }
    if (b.hasAttribute('data-discard-run') || b.hasAttribute('data-finish-run')) {
      const discard = b.hasAttribute('data-discard-run');
      runConfirmation = {id:selectedRun.id, command:discard ? 'run_discard' : 'run_finish'};
      $('#run-confirm-title').textContent = discard ? 'Discard this recovery history?' : 'Have all run processes stopped?';
      $('#run-confirm-note').textContent = discard ? 'This permanently deletes this run’s saved versions and recovery journal. Your project files stay in place.' : 'Close the agent and stop its background commands first. ControlZ cannot prove detached processes have stopped. Finalizing compares the project now against the saved baseline, including any intervening human edits.';
      $('#run-confirm-go').textContent = discard ? 'Discard recovery history' : 'Processes stopped — finalize';
      $('#run-confirm').showModal();
    }
  } catch (e) { toast(e.message); }
});
