'use strict';
const $ = s => document.querySelector(s);
function icon(kind) {
  const paths = {
    home:'<path d="m3 10 9-7 9 7v10H3Zm6 10v-7h6v7"/>',
    settings:'<path d="M4 7h16M4 17h16"/><circle cx="9" cy="7" r="3"/><circle cx="15" cy="17" r="3"/>',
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
let filter = 'all', view = 'home', expanded = new Set(), loading = false, stateSignature = '';
let theme = localStorage.getItem('theme') || 'system';
let restoreSelection = null, restoreSession = null, planning = false;
let investigation = null, investigationQuery = null;
let restoring = false;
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
  return (investigation?.actions || state.actions || []).filter(a => (!$('#recoverable-only').checked || a.recoverable) &&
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
    const badge = a.done ? 'Restored' : a.fully_recoverable ? 'Ready to restore' : a.recoverable ? 'Some files available' : 'History only';
    html += `<div class="event-row" data-activity="${esc(a.id)}"><div class="event-time">${esc(d.toLocaleTimeString(undefined,{hour:'numeric',minute:'2-digit'}))}</div><article class="event-card"><div class="event-top"><div class="event-icon ${esc(a.kind)}">${icon}</div><div class="event-copy"><h3 title="${esc(a.title)}">${esc(a.title)}</h3><p>${esc(a.source === 'files' ? name(a.root) : ({app:'Applications',package:'Homebrew',config:'Configuration'})[a.source] || a.source)} / ${a.count} ${a.count === 1 ? 'item' : 'items'} · ${esc(single ? (a.events[0].after || a.events[0].before).path : a.root)}</p></div><div class="event-actions"><span class="badge ${a.recoverable ? '' : 'neutral'}">${badge}</span>${a.fully_recoverable ? `<button class="restore" data-action="${a.id}">↶ ${single ? 'Restore' : 'Restore files'}</button>` : a.recoverable ? `<button class="restore" data-expand="${a.id}">Choose files</button>` : ''}<button class="details-toggle" aria-label="${open ? 'Hide' : 'Show'} change details" aria-expanded="${open}" data-expand="${a.id}">${open ? '⌃' : '⌄'}</button></div></div>${open ? `<div class="details">${a.events.map(eventDetail).join('')}<div class="technical">${esc(a.evidence)}<br>Originating process: ${esc(a.actor)} · ${esc(d.toLocaleString())}${!a.fully_recoverable && a.recoverable ? '<br>Some items have no recovery copy. Restore available items individually.' : ''}</div></div>` : ''}</article></div>`;
  }
  return html;
}
const renderedHTML = new WeakMap();
function updateHTML(selector, html) {
  const node = $(selector);
  if (renderedHTML.get(node) === html) return;
  const openDetails = [...node.querySelectorAll('details')].map(d => d.open);
  node.innerHTML = html;
  node.querySelectorAll('details').forEach((d, i) => { if (openDetails[i]) d.open = true; });
  renderedHTML.set(node, html);
}
function protectionState() {
  const indexing = state.enrollment?.status === 'indexing' || Object.keys(state.progress || {}).length > 0;
  const issue = (state.coverage || []).some(r => ['partial','inaccessible','unavailable'].includes(r.status)) || Boolean(state.warning);
  if (state.paused) return {kind:'paused', title:'Folder protection is paused', detail:'Resume monitoring to capture new changes. Your saved versions are still available.', action:'Resume protection'};
  if (indexing) return {kind:'indexing', title:'Saving your starting point', detail:'Recovery becomes available as each folder finishes its first capture.', action:'View progress'};
  if (!state.roots.length) return {kind:'empty', title:'Choose what to protect', detail:'Add a folder to start saving versions. You can restore future changes from your Timeline.', action:'Add a folder'};
  if (issue) return {kind:'attention', title:'Some files need attention', detail:'Folder monitoring is on, but some files have no recovery copy. Review coverage to see which ones.', action:'Review coverage'};
  return {kind:'protected', title:'Your folders are being protected', detail:'Changes in your selected folders are saved locally. Review a change before restoring it.', action:'View protection'};
}
function renderHome() {
  const health = protectionState();
  const recent = (state.actions || []).slice(0, 3);
  updateHTML('#home-panel', `<section class="protection-summary" data-health="${health.kind}"><div class="health-symbol">${icon('shield')}</div><div><span class="eyebrow">FOLDER PROTECTION</span><h2>${health.title}</h2><p>${health.detail}</p><button class="quiet-action" ${health.kind === 'paused' ? 'data-resume-protection' : health.kind === 'empty' ? 'data-add-folder' : 'data-view="coverage"'}>${health.action} <span aria-hidden="true">→</span></button></div></section><div class="section-heading"><h2>Recent changes</h2><button class="text-button" data-open-timeline>View timeline →</button></div>${recent.length ? cards(recent) : `<div class="calm-empty">${icon('history')}<h3>No changes recorded yet</h3><p>${state.roots.length ? 'Your next file changes will appear here, with restore actions when a saved version is available.' : 'Protection starts after you add a folder. Files changed before then won’t have a saved version.'}</p></div>`}<div class="run-entry">${icon('terminal')}<div><h3>About to work on a project?</h3><p>A protected run saves a starting point so you can review and restore changes together.</p></div><button data-view="runs">Protected Runs →</button></div>`);
}
function coverageRow(r, removable = false) {
  const label = ({protected:'Saved',partial:'Some files unavailable',inaccessible:'Access needed',indexing:'Saving',watching:'History only',unavailable:'Unavailable'})[r.status] || r.status;
  const title = r.path.startsWith('app:') ? 'Applications history' : r.path.startsWith('package:') ? 'Homebrew history' : r.path.startsWith('config:') ? 'Shell & Git configuration' : name(r.path);
  return `<div class="coverage-row">${icon(removable ? 'folder' : 'shield')}<div><b>${esc(title)}</b><small>${removable ? esc(r.path) + '<br>' : ''}${esc(r.detail)}</small></div><span class="status-pill ${esc(r.status)}">${esc(label)}</span>${removable ? `<button data-remove="${esc(r.path)}" aria-label="Stop monitoring ${esc(title)}">Stop monitoring</button>` : ''}</div>`;
}
function renderCoverage() {
  const rows = state.coverage || [];
  const additional = rows.filter(r => !state.roots.includes(r.path));
  updateHTML('#coverage-panel', `<section class="settings-block"><div class="section-heading"><h2>Monitored folders</h2><button class="text-button" data-discover>Find suggested folders</button></div><p>Only eligible files with a saved copy can be restored.</p>${state.roots.map(path => coverageRow(rows.find(r => r.path === path) || {path,status:'indexing',detail:'Waiting for the first capture'}, true)).join('') || '<p class="coverage-note">No folders added yet. Add a folder to start saving versions.</p>'}${state.gaps?.length ? `<details class="coverage-gaps"><summary>Files without a recovery copy (${state.gaps.length}${state.gaps.length === 100 ? '+' : ''})</summary>${state.gaps.map(g => `<div class="gap"><code>${esc(g.path)}</code><span>${esc(g.reason)}</span></div>`).join('')}</details>` : ''}<div class="coverage-actions"><button data-refresh>Recheck folders</button><button class="text-button" data-permissions>macOS access settings ↗</button></div></section>${additional.length ? `<details class="settings-block"><summary>Additional history</summary>${additional.map(r => coverageRow(r)).join('')}</details>` : ''}<p class="coverage-note">Excluded files, cloud-only files and failed captures are outside recovery. Full Disk Access allows reading more locations; it does not protect every file.</p>`);
}
function render() {
  const health = protectionState();
  const statusText = restoring ? 'Restoring files…' : ({paused:'Paused',indexing:'Saving versions',empty:'Not set up',attention:'Needs attention',protected:'Protection on'})[health.kind];
  const changedHealth = $('#status').dataset.health && $('#status').dataset.health !== health.kind;
  $('#status').dataset.health = restoring ? 'indexing' : health.kind;
  updateHTML('#status', '<i></i> ' + statusText);
  if (changedHealth) animateState($('#status'));
  $('#pause').hidden = !state.roots.length;
  $('#pause').textContent = state.paused ? '▷' : 'Ⅱ';
  $('#pause').title = state.paused ? 'Resume folder monitoring' : 'Pause folder monitoring';
  $('#pause').setAttribute('aria-label', $('#pause').title);
  $('#warning').hidden = !state.warning || view !== 'coverage';
  $('#warning').textContent = state.warning || '';
  $('#progress-banner').hidden = health.kind !== 'indexing' || view !== 'coverage';
  updateHTML('#progress-banner', `<b>Saving recovery copies…</b><p>${esc(state.enrollment?.current || Object.keys(state.progress || {})[0] || '')}${state.enrollment?.total ? ` · ${state.enrollment.completed} of ${state.enrollment.total} folders finished` : ''}</p>`);
  const jobs = state.sessions || [];
  $('#recovery-jobs').hidden = !jobs.length;
  updateHTML('#recovery-jobs', '<b>Finish an interrupted restore</b>' + jobs.map(j => `<div class="job"><div>${j.steps.filter(s => s.status === 'complete').length} of ${j.steps.length} items restored<small>${esc(j.error || 'Your progress was saved. Resume from where you left off.')}${j.steps.filter(s => s.preserved).map(s => '<br>Current contents preserved at: ' + esc(s.plan.backup)).join('')}</small></div><button data-resume="${j.id}">Resume restore</button><button data-cancel-job="${j.id}">Dismiss</button></div>`).join(''));
  for (const [panel, key] of Object.entries({'home-panel':'home','runs-panel':'runs','coverage-panel':'coverage','settings-panel':'settings','timeline-section':'timeline'})) $('#' + panel).hidden = view !== key;
  $('#protect').hidden = ['timeline','settings'].includes(view) || (view === 'home' && health.kind === 'empty');
  $('#protect').textContent = view === 'runs' ? '+ Start protected run' : view === 'coverage' ? '+ Add folder' : 'Find a file to restore';
  $('#storage-usage').textContent = bytes(state.storage) + ' used of ' + bytes(state.limit);
  if (view === 'home') renderHome();
  if (view === 'runs') renderRuns();
  if (view === 'coverage') renderCoverage();
  if (view === 'timeline') {
    const actions = filtered();
    $('#result-count').textContent = actions.length + (actions.length === 1 ? ' change' : ' changes');
    updateHTML('#timeline', cards(actions) || `<div class="calm-empty">${icon('search')}<h3>No matching changes</h3><p>${$('#recoverable-only').checked ? 'No saved versions match these filters. Try all changes or a different time range.' : 'Try a filename, a folder, or a different time range.'}</p></div>`);
  }
}
const pageInfo = {
  home:['Home','Your protection and latest changes, at a glance.'],
  timeline:['Timeline','Find a change. Preview it. Restore with confidence.'],
  runs:['Protected Runs','Save a project’s starting point before working in your terminal.'],
  coverage:['Protection','Choose which folders to monitor and check what can be restored.'],
  settings:['Settings','Manage appearance and local recovery storage.']
};
function animateState(node) {
  if (!matchMedia('(prefers-reduced-motion: reduce)').matches) node.animate([{opacity:.92},{opacity:1}], {duration:220,easing:'ease-out'});
}
function setView(next) {
  if (!pageInfo[next]) return;
  const changed = view !== next;
  view = next;
  document.querySelectorAll('nav button').forEach(b => {
    b.classList.toggle('active', b.dataset.view === view);
    if (b.dataset.view === view) b.setAttribute('aria-current','page'); else b.removeAttribute('aria-current');
  });
  $('#page-name').textContent = $('#title').textContent = pageInfo[view][0];
  $('#subtitle').textContent = pageInfo[view][1];
  if (view === 'settings' && changed) {
    const options = state.settings || {budget:2*1024**3,max_file:32*1024**2,retention_days:30};
    $('#storage-budget').value = options.budget / 1024**3;
    $('#file-limit').value = options.max_file / 1024**2;
    $('#retention').value = options.retention_days;
  }
  render();
  if (changed) { $('main').scrollTop = 0; animateState($('.content')); }
}
function openTimeline(onlyRecoverable = false) {
  if (onlyRecoverable) {
    rangeRequest++; investigation = null; investigationQuery = null;
    $('#investigate-summary').hidden = true; $('#apply-range').disabled = false;
    $('#search').value = ''; filter = 'all';
    document.querySelectorAll('[data-filter]').forEach(b => b.classList.toggle('selected', b.dataset.filter === 'all'));
  }
  $('#recoverable-only').checked = onlyRecoverable;
  setView('timeline');
  $('#search').focus();
}
async function refresh() {
  if (loading) return;
  loading = true;
  try {
    const next = await api('state'), signature = JSON.stringify(next);
    window.controlzReady = true;
    if (signature !== stateSignature) {
      const previous = new Map((state.actions || []).map(a => [String(a.id), Boolean(a.done)]));
      const hadState = Boolean(stateSignature);
      state = next; stateSignature = signature; render();
      if (hadState) document.querySelectorAll('[data-activity]').forEach(node => {
        const a = state.actions.find(a => String(a.id) === node.dataset.activity);
        if (a && (!previous.has(String(a.id)) || previous.get(String(a.id)) !== Boolean(a.done))) animateState(node);
      });
    }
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
  if (restoring) return;
  restoring = true; render();
  toast('Restoring files. Your progress is being saved…');
  try {
    const result = await api(run ? 'run_recover' : 'execute_session', {session, run});
    if (restoreSession?.id === session) restoreSession = result;
    toast(result.status === 'complete' ? `Restored ${result.steps.length} items successfully.` : `Recovery paused safely: ${result.error}`);
    await refresh();
    if (investigationQuery) await searchRange(investigationQuery);
  } catch (e) { toast(e.message); }
  finally { restoring = false; render(); }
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
  if (b.hasAttribute('data-open-timeline')) openTimeline();
  if (b.hasAttribute('data-add-folder')) protectFolder();
  if (b.hasAttribute('data-resume-protection')) { try { await api('pause'); await refresh(); } catch (e) { toast(e.message); } }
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
document.addEventListener('keydown', e => { if (e.metaKey && e.key === 'k') { e.preventDefault(); openTimeline(); } });
$('#protect').onclick = () => view === 'runs' ? startRun() : view === 'coverage' ? protectFolder() : openTimeline(true);
$('#recoverable-only').onchange = render;
$('#confirm-protect').onclick = enroll;
$('#cancel-protect').onclick = () => $('#protect-dialog').close();
$('#permissions').onclick = () => api('permissions').catch(e => toast(e.message));
$('#pause').onclick = async () => { try { await api('pause'); await refresh(); } catch (e) { toast(e.message); } };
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
let rangeRequest = 0;
$('#clear-range').onclick = () => {
  rangeRequest++;
  investigation = null; investigationQuery = null;
  $('#investigate-summary').hidden = true;
  $('#apply-range').disabled = false;
  render();
};
$('#investigate-form').onsubmit = async e => {
  e.preventDefault();
  const start = new Date($('#investigate-from').value).getTime()/1000;
  const end = new Date($('#investigate-to').value).getTime()/1000+59.999;
  if (!Number.isFinite(start) || !Number.isFinite(end) || start > end) { toast('Choose an end time after the start time.'); return; }
  await searchRange({start, end, path:$('#investigate-path').value});
};
async function searchRange(query) {
  const request = ++rangeRequest;
  $('#apply-range').disabled = true;
  try {
    const result = await api('investigate', query);
    if (request !== rangeRequest) return;
    investigation = result; investigationQuery = query;
    $('#investigate-summary').hidden = false;
    $('#investigate-summary').textContent = 'Showing ' + new Date(query.start*1000).toLocaleString() + ' – ' + new Date(query.end*1000).toLocaleString() + (result.truncated ? ' · Newest 20,000 changes' : '');
    render();
  } catch (e) { toast(e.message); }
  finally { if (request === rangeRequest) $('#apply-range').disabled = false; }
}
function setTheme() {
  if (theme === 'system') delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
  $('#theme').textContent = ({system:'System',dark:'Dark',light:'Light'})[theme];
  $('#theme').setAttribute('aria-label', 'Appearance: ' + theme + '. Click to change.');
  localStorage.setItem('theme', theme);
}
$('#theme').onclick = () => { theme = ({system:'dark', dark:'light', light:'system'})[theme]; setTheme(); };
$('#filters').insertAdjacentHTML('beforeend', '<button data-filter="system">Apps & environment</button>');
$('.brand-icon').innerHTML = icon('undo');
$('.computer').innerHTML = icon('computer');
$('.local > span').innerHTML = icon('shield');
for (const [viewName, symbol] of Object.entries({home:'home',timeline:'history',runs:'terminal',coverage:'shield',settings:'settings'})) {
  document.querySelector(`nav [data-view="${viewName}"] > span`).innerHTML = icon(symbol);
}
setTheme(); setView('home'); refresh(); setInterval(refresh, 2500);


function renderRuns() {
  const runs = state.runs || [];
  updateHTML('#runs-panel', `<div class="run-guide"><span>${icon('shield')} Save starting point</span><span>${icon('terminal')} Work in Terminal</span><span>${icon('undo')} Review & restore</span></div><div class="section-heading"><h2>Your runs</h2></div>${runs.length ? runs.map(r => `<article class="run-card"><div class="event-icon">${icon('terminal')}</div><div class="run-copy"><h3>${esc(name(r.root))}</h3><p>${esc(r.agent)} <span class="separator">·</span> ${esc(new Date(r.created*1000).toLocaleString())}</p><small class="run-location" title="${esc(r.root)}">${esc(r.root)}</small>${r.error ? `<small class="run-warning">${esc(r.error)}</small>` : ''}<small>${r.status === 'review' ? `${r.count} net changes · ${bytes(r.storage || 0)} saved` : r.busy ? 'Active in Terminal. Exit the agent to finish.' : r.status === 'ready' ? 'Baseline ready to launch.' : 'Open for details and next steps.'}</small></div><span class="status-pill">${esc(r.status === 'review' ? 'Ready to review' : r.status)}</span><button data-run="${r.id}">${r.status === 'review' ? 'Review changes' : 'Open run'} <span aria-hidden="true">→</span></button></article>`).join('') : `<div class="runs-empty"><div class="empty-mark">${icon('history')}</div><div><h3>Your next run starts here.</h3><p>Choose a project with <strong>Start protected run</strong> above.</p></div></div>`}<details class="run-policy"><summary>Protection scope & storage</summary><p>Eligible local project files only. External actions and excluded files are outside protection. Copies remain until you discard the run. Run storage has a separate budget equal to your configured limit, with up to 512 MB per run.</p></details>`);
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
    $('#run-primary').textContent = review ? 'Preview restore' : 'Open protected run';
    $('#run-primary').disabled = review ? !r.events.some(e => e.recovery_status === 'ready') : r.status !== 'ready';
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
  finally { $('#run-primary').disabled = selectedRun?.status === 'review' && !document.querySelector('.run-events input:checked'); }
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

$('#run-content').addEventListener('change', () => { if (selectedRun?.status === 'review') $('#run-primary').disabled = !document.querySelector('.run-events input:checked'); });
