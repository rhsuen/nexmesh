// Changes panel: what changed in the current folder, the diff of each file, commit,
// discard, and branch switching. Works on this machine or any connected one.
(function () {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const panel = $('changes-panel');
  const unchecked = new Set();      // files the user ticked off
  let where = { node: 'local', path: '' };
  let data = null;
  let diffFile = null;
  let seq = 0;

  const current = () => {
    const s = getCurrentSession();
    return { node: (s && s.nodeId) || 'local', path: (s && s.workdir) || NEXMESH_HOME };
  };
  const base = (node) => (node === 'local' ? '' : `/api/proxy/${encodeURIComponent(node)}`);
  async function call(method, route, params, body) {
    const q = params ? '?' + new URLSearchParams(params) : '';
    try {
      const res = await fetch(`${base(where.node)}/api/git/${route}${q}`, {
        method, headers: body ? { 'Content-Type': 'application/json' } : undefined, body: body ? JSON.stringify(body) : undefined,
      });
      if (res.status === 404 || res.status === 405) return { error: 'This machine needs an update to use Changes.' };
      return await res.json();
    } catch (_) { return { error: 'Could not reach this machine.' }; }
  }
  const isOpen = () => panel.classList.contains('open');
  const basename = (p) => p.split('/').pop();
  const dirname = (p) => (p.includes('/') ? p.slice(0, p.lastIndexOf('/')) : '');

  // ── Badge: how many files differ, shown on the buttons even while the panel is shut ──
  function badge(n) {
    document.querySelectorAll('.dock-badge').forEach((b) => { b.hidden = !n; b.textContent = n || ''; });
  }
  let timer = null;
  window.changesRefresh = function () {
    clearTimeout(timer);
    timer = setTimeout(refresh, 250);
  };

  async function refresh() {
    const my = ++seq;
    where = current();
    const d = await call('GET', 'status', { path: where.path });
    if (my !== seq) return;
    data = d;
    badge(d && d.repo && d.files ? d.files.length : 0);
    if (isOpen()) { render(); if (diffFile) openDiff(diffFile, true); }
  }

  // ── List ──
  function render() {
    const list = $('changes-list');
    list.innerHTML = '';
    $('changes-note').textContent = ''; $('changes-note').classList.remove('err');
    const note = (t) => { const d = document.createElement('div'); d.className = 'chg-note'; d.textContent = t; list.appendChild(d); };
    $('changes-branch').hidden = !(data && data.repo && data.branch);
    $('changes-title').textContent = '';
    updateCommitBtn();
    if (!data) return note('Loading…');
    if (data.error) return note(data.error);
    if (!data.repo) return note('This folder is not a git repository, so there is nothing to compare.');
    if (data.clean) { $('changes-title').textContent = 'No changes'; return note('Nothing has changed since the last commit.'); }
    const add = data.files.reduce((a, f) => a + (f.add || 0), 0), del = data.files.reduce((a, f) => a + (f.del || 0), 0);
    $('changes-title').textContent = `${data.files.length} file${data.files.length === 1 ? '' : 's'} · +${add} −${del}` + (data.ahead ? ` · ${data.ahead} to push` : '');

    const all = document.createElement('label');
    all.className = 'chg-all';
    all.innerHTML = '<input type="checkbox"><span>Select all</span>';
    const allBox = all.querySelector('input');
    allBox.checked = data.files.every((f) => !unchecked.has(f.path));
    allBox.addEventListener('change', () => {
      data.files.forEach((f) => (allBox.checked ? unchecked.delete(f.path) : unchecked.add(f.path)));
      render();
    });
    list.appendChild(all);

    for (const f of data.files) {
      const row = document.createElement('div');
      row.className = 'chg-row';
      const st = f.status;
      const dir = dirname(f.path);
      row.innerHTML = `<input type="checkbox" aria-label="Include in commit"><span class="chg-st ${st === '?' ? 'q' : st}" title="${({ M: 'Modified', A: 'Added', D: 'Deleted', R: 'Renamed', '?': 'New', U: 'Conflict' })[st] || st}"></span>` +
        `<span class="chg-name"></span><span class="chg-count"></span><button class="chg-undo" type="button" title="Discard changes" aria-label="Discard changes">↶</button>`;
      row.querySelector('.chg-st').textContent = st === '?' ? 'N' : st;
      if (st === '?') row.querySelector('.chg-st').className = 'chg-st A';
      const name = row.querySelector('.chg-name');
      name.textContent = basename(f.path);
      if (dir) { const s = document.createElement('small'); s.textContent = dir; name.appendChild(s); }
      name.title = f.path + (f.old ? ` (was ${f.old})` : '');
      const cnt = row.querySelector('.chg-count');
      cnt.innerHTML = f.add === null ? '<b>binary</b>' : `<b class="a">+${f.add}</b> <b class="d">−${f.del ?? 0}</b>`;
      const box = row.querySelector('input');
      box.checked = !unchecked.has(f.path);
      box.addEventListener('click', (e) => e.stopPropagation());
      box.addEventListener('change', () => { box.checked ? unchecked.delete(f.path) : unchecked.add(f.path); render(); });
      row.querySelector('.chg-undo').addEventListener('click', (e) => { e.stopPropagation(); discard([f]); });
      row.addEventListener('click', () => openDiff(f.path));
      list.appendChild(row);
    }
  }
  const picked = () => (data && data.files ? data.files.filter((f) => !unchecked.has(f.path)) : []);
  function updateCommitBtn() {
    const n = picked().length;
    const btn = $('changes-commit-btn');
    btn.disabled = !n || !$('changes-msg').value.trim();
    btn.textContent = n ? `Commit ${n} file${n === 1 ? '' : 's'}` : 'Commit';
  }
  $('changes-msg').addEventListener('input', updateCommitBtn);
  $('changes-msg').addEventListener('keydown', (e) => { if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); commit(); } });
  $('changes-commit-btn').addEventListener('click', commit);

  // ── Diff ──
  async function openDiff(file, quiet) {
    diffFile = file;
    panel.classList.add('diffing');
    $('changes-back').hidden = false;
    $('changes-list').hidden = true;
    const box = $('changes-diff');
    box.hidden = false;
    if (!quiet) box.innerHTML = '<div class="chg-note">Loading…</div>';
    const my = ++seq;
    const d = await call('GET', 'diff', { path: where.path, file });
    if (my !== seq || diffFile !== file) return;
    box.innerHTML = '';
    const head = document.createElement('div');
    head.className = 'dl-file'; head.textContent = file;
    box.appendChild(head);
    if (d.error) { const n = document.createElement('div'); n.className = 'chg-note'; n.textContent = d.error; box.appendChild(n); return; }
    const rows = parseDiff(d.diff);
    if (!rows.length) { const n = document.createElement('div'); n.className = 'chg-note'; n.textContent = /Binary files|GIT binary/.test(d.diff) ? 'Binary file: no preview.' : 'No text changes (the file mode or name may have changed).'; box.appendChild(n); }
    for (const r of rows) box.appendChild(r);
    if (d.truncated) { const n = document.createElement('div'); n.className = 'chg-note'; n.textContent = 'This diff is large, so only the first part is shown.'; box.appendChild(n); }
  }
  function parseDiff(text) {
    const out = [];
    let o = 0, n = 0, inHunk = false;
    const row = (cls, ln, txt) => {
      const d = document.createElement('div');
      d.className = 'dl ' + cls;
      const a = document.createElement('span'); a.className = 'ln'; a.textContent = ln;
      const b = document.createElement('span'); b.className = 'lc'; b.textContent = txt;
      d.append(a, b);
      return d;
    };
    for (const line of text.split('\n')) {
      if (line.startsWith('@@')) {
        const m = /@@ -(\d+)(?:,\d+)? \+(\d+)/.exec(line);
        if (m) { o = +m[1]; n = +m[2]; inHunk = true; out.push(row('hunk', '', line.replace(/^@@[^@]*@@ ?/, '') || '···')); }
        continue;
      }
      if (!inHunk) continue;
      const c = line[0];
      if (c === '+') out.push(row('add', n++, line.slice(1)));
      else if (c === '-') out.push(row('del', o++, line.slice(1)));
      else if (c === ' ') { out.push(row('ctx', n, line.slice(1))); o++; n++; }
      else if (c === '\\') out.push(row('meta', '', line.slice(2)));
    }
    return out;
  }
  function backToList() {
    diffFile = null; ++seq;
    panel.classList.remove('diffing');
    $('changes-back').hidden = true;
    $('changes-diff').hidden = true;
    $('changes-list').hidden = false;
    render();
  }
  $('changes-back').addEventListener('click', backToList);

  // ── Actions ──
  async function commit() {
    const files = picked().map((f) => (f.old ? [f.path, f.old] : [f.path])).flat();
    const msg = $('changes-msg').value.trim();
    if (!files.length || !msg) return;
    const btn = $('changes-commit-btn');
    btn.disabled = true;
    const r = await call('POST', 'commit', null, { path: where.path, message: msg, files });
    const note = $('changes-note');
    if (r.ok) {
      $('changes-msg').value = '';
      note.classList.remove('err'); note.textContent = `Committed ${r.commit}`;
      await refresh();
      note.textContent = `Committed ${r.commit}`;
    } else {
      note.classList.add('err'); note.textContent = r.error || 'Commit failed';
      updateCommitBtn();
    }
  }
  async function discard(files) {
    const label = files.length === 1 ? files[0].path : `${files.length} files`;
    const fresh = files.some((f) => f.status === '?');
    if (!await nexusConfirm(`${fresh ? 'Delete or revert' : 'Discard all changes to'} ${label}?\nThis cannot be undone.`, { ok: fresh ? 'Delete' : 'Discard', danger: true })) return;
    const r = await call('POST', 'restore', null, { path: where.path, files: files.flatMap((f) => (f.old ? [f.path, f.old] : [f.path])) });
    if (r.error) { $('changes-note').classList.add('err'); $('changes-note').textContent = r.error; return; }
    if (diffFile && files.some((f) => f.path === diffFile)) backToList();
    refresh();
  }

  // ── Branch ──
  const NEW = '__new__';
  async function loadBranches() {
    const sel = $('changes-branch');
    const r = await call('GET', 'branches', { path: where.path });
    sel.innerHTML = '';
    for (const b of r.branches || (data && data.branch ? [data.branch] : [])) {
      const o = document.createElement('option'); o.value = b; o.textContent = b; sel.appendChild(o);
    }
    const nb = document.createElement('option'); nb.value = NEW; nb.textContent = '+ New branch…'; sel.appendChild(nb);
    if (data && data.branch) sel.value = data.branch;
  }
  $('changes-branch').addEventListener('change', async (e) => {
    const sel = e.target;
    let create = false, name = sel.value;
    if (name === NEW) {
      name = ((await nexusPrompt('Name of the new branch\nIt starts from the current one.', '', { ok: 'Create' })) || '').trim();
      if (!name) { sel.value = data.branch; return; }
      create = true;
    }
    if (data.files && data.files.length && !create && !await nexusConfirm('You have uncommitted changes. Switch branch anyway?\nGit will refuse if they would be overwritten.', { ok: 'Switch' })) { sel.value = data.branch; return; }
    const r = await call('POST', 'switch', null, { path: where.path, branch: name, create });
    if (r.error) { $('changes-note').classList.add('err'); $('changes-note').textContent = r.error; sel.value = data.branch; return; }
    await refresh();
    loadBranches();
  });

  // ── Open / close ──
  window.openChanges = function () {
    panel.classList.add('open');
    data = null; diffFile = null;
    panel.classList.remove('diffing'); $('changes-back').hidden = true; $('changes-diff').hidden = true; $('changes-list').hidden = false;
    render();
    refresh().then(loadBranches);
  };
  window.closeChanges = function () { panel.classList.remove('open'); };
  $('changes-btn').addEventListener('click', window.openChanges);
  $('changes-close').addEventListener('click', window.closeChanges);
  $('changes-refresh').addEventListener('click', () => { refresh().then(loadBranches); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && isOpen() && !$('copy-overlay').classList.contains('open')) { if (diffFile) backToList(); else window.closeChanges(); } });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) window.changesRefresh(); });
  setTimeout(() => window.changesRefresh(), 1200);
})();
