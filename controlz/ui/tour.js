'use strict';
(() => {
  const key = 'controlz.onboarding.v1';
  const steps = [
    {view:'home', title:'A little orientation. A lot more confidence.', text:'ControlZ keeps local recovery copies of the folders you choose. Take a quick look around to learn where protection begins and how to find your way back.', note:'About a minute · Your files stay untouched during the tour', symbol:'undo'},
    {view:'coverage', target:'#protect', title:'Start with a folder that matters.', text:'Add a folder to begin saving versions. Protection starts after the initial copies finish, so changes made before setup won’t have a recovery copy.', note:'Choose a project or everyday folder to get started.', symbol:'folder'},
    {view:'coverage', target:'nav [data-view="coverage"]', title:'Know what’s actually protected.', text:'Protection shows monitored folders, capture progress, and files that need attention. Check here for access issues or missing recovery copies.', note:'Excluded files and cloud-only files are outside recovery.', symbol:'shield'},
    {view:'timeline', target:'.search', title:'Find the moment you need.', text:'Search by filename, folder, or a phrase like “deleted today”. Use the activity filters or a time range to narrow your history.', note:'Tip: ⌘ K opens search from anywhere in the app.', symbol:'search'},
    {view:'timeline', target:'.restore-filter', title:'Review first. Restore with confidence.', text:'Turn on “Available to restore” to find changes with saved copies. Open a change to review its restore plan before confirming recovery.', note:'Only a saved version can be restored. Every destination is checked again before recovery.', symbol:'history'},
    {view:'runs', target:'#protect', title:'Give project work a starting point.', text:'Before working in your terminal, start a protected run. It saves eligible project files so you can review the changes together and choose what to restore.', note:'External actions and excluded files are outside run protection.', symbol:'terminal'},
    {view:'settings', target:'#tour-settings', title:'Make ControlZ feel like yours.', text:'Choose your appearance and manage storage and retention in Settings. You can replay this guide here whenever you need a refresher.', note:'Ready to begin? Add a folder, then check Protection as the first copies finish.', symbol:'check'}
  ];
  const dialog = document.createElement('dialog');
  dialog.id = 'onboarding';
  dialog.setAttribute('aria-labelledby', 'tour-title');
  dialog.setAttribute('aria-describedby', 'tour-copy');
  dialog.innerHTML = `<div id="tour-spotlight" aria-hidden="true"></div><section id="tour-card"><div class="tour-top"><span class="eyebrow">WELCOME TO CONTROLZ</span><button id="tour-skip">Skip tour</button></div><div id="tour-symbol"></div><p id="tour-count" role="status"></p><h2 id="tour-title" tabindex="-1"></h2><p id="tour-copy"></p><p id="tour-note"></p><div id="tour-dots" aria-hidden="true"></div><div class="tour-actions"><button id="tour-back">Back</button><button id="tour-next" class="primary">Show me around</button></div><button id="tour-finish" hidden>Finish and explore</button></section>`;
  document.body.append(dialog);
  let index = 0, origin = 'home', focusBefore, started = false;
  function position() {
    if (!dialog.open) return;
    const card = $('#tour-card'), spot = $('#tour-spotlight');
    const target = steps[index].target && $(steps[index].target);
    const w = innerWidth, h = innerHeight, gap = 20;
    let left = (w - card.offsetWidth) / 2, top = (h - card.offsetHeight) / 2;
    spot.hidden = !target;
    dialog.classList.toggle('tour-centered', !target);
    if (target) {
      const r = target.getBoundingClientRect();
      Object.assign(spot.style, {left:`${r.left-6}px`, top:`${r.top-6}px`, width:`${r.width+12}px`, height:`${r.height+12}px`});
      if (r.right + gap + card.offsetWidth < w - 16) {
        left = r.right + gap; top = r.top;
      } else {
        left = r.right - card.offsetWidth;
        top = r.bottom + gap;
        if (top + card.offsetHeight > h - 16) top = r.top - gap - card.offsetHeight;
      }
    }
    card.style.left = `${Math.max(16, Math.min(left, w-card.offsetWidth-16))}px`;
    card.style.top = `${Math.max(16, Math.min(top, h-card.offsetHeight-16))}px`;
  }
  function show() {
    const step = steps[index];
    setView(step.view);
    $('#tour-symbol').innerHTML = icon(step.symbol);
    $('#tour-count').textContent = `${index + 1} of ${steps.length}`;
    $('#tour-title').textContent = step.title;
    $('#tour-copy').textContent = step.text;
    $('#tour-note').textContent = step.note;
    $('#tour-back').disabled = index === 0;
    $('#tour-next').textContent = index === 0 ? 'Show me around →' : index === steps.length-1 ? 'Add my first folder →' : 'Next →';
    if (index === steps.length-1 && state.roots.length) $('#tour-next').textContent = 'Go to Home →';
    $('#tour-finish').hidden = index !== steps.length-1;
    $('#tour-dots').innerHTML = steps.map((_, i) => `<i class="${i <= index ? 'visited' : ''}"></i>`).join('');
    position();
    $('#tour-title').focus({preventScroll:true});
  }
  function start() {
    if (dialog.open || document.querySelector('dialog[open]')) return;
    started = true; origin = view; focusBefore = document.activeElement; index = 0;
    dialog.showModal(); show();
  }
  function finish(destination = origin) {
    try { localStorage.setItem(key, 'seen'); } catch (_) { /* Tour remains usable without storage. */ }
    dialog.close(); setView(destination);
    const focus = destination === origin && focusBefore?.isConnected ? focusBefore : $(`nav [data-view="${destination}"]`);
    focus?.focus();
  }
  $('#tour-skip').onclick = () => finish();
  $('#tour-finish').onclick = () => finish('home');
  $('#tour-back').onclick = () => { if (index > 0) { index--; show(); } };
  $('#tour-next').onclick = () => {
    if (index < steps.length-1) { index++; show(); }
    else if (state.roots.length) finish('home');
    else { finish('coverage'); protectFolder(); }
  };
  dialog.addEventListener('cancel', event => { event.preventDefault(); finish(); });
  dialog.addEventListener('keydown', event => { event.stopPropagation(); });
  window.addEventListener('resize', position);
  new ResizeObserver(position).observe($('#tour-card'));
  $('#replay-tour').onclick = start;
  // Wait for a successful native state response; never introduce a tour over an error or another dialog.
  const ready = setInterval(() => {
    if (started) { clearInterval(ready); return; }
    if (!window.controlzReady || document.querySelector('dialog[open]')) return;
    clearInterval(ready);
    let seen = false;
    try { seen = Boolean(localStorage.getItem(key)); } catch (_) {}
    if (!seen) start();
  }, 300);
})();
