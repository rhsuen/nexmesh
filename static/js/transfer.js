// File transfer in the file manager: upload from this device, select files and copy
// them to another machine (or folder). Loaded after index.js, which owns the browser state.
(function () {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const nodeBase = (id) => (id && id !== 'local') ? `/api/proxy/${encodeURIComponent(id)}` : '';
  const join = (dir, name) => (dir === '/' ? '' : dir.replace(/\/$/, '')) + '/' + name;
  const parentOf = (p) => (p.replace(/\/+$/, '').replace(/\/[^/]*$/, '') || '/');
  const bytes = (n) => n < 1024 ? n + ' B' : n < 1048576 ? (n / 1024).toFixed(1) + ' KB' : n < 1073741824 ? (n / 1048576).toFixed(1) + ' MB' : (n / 1073741824).toFixed(2) + ' GB';

  // ── Selection ──
  let selecting = false;
  const selected = new Set();

  function renderSelection() {
    const panel = $('files-panel');
    panel.classList.toggle('selecting', selecting);
    $('files-selbar').hidden = !selecting;
    $('files-selcount').textContent = selected.size + ' selected';
    const dual = $('files-panel').classList.contains('split');
    $('files-copy-btn').querySelector('.btn-label').textContent = dual ? 'Copy →' : 'Copy…';
    $('files-move-btn').querySelector('.btn-label').textContent = dual ? 'Move →' : 'Move…';
    // with the words hidden (a narrow panel) the title and label are all that name the button
    for (const [id, word] of [['files-copy-btn', 'Copy'], ['files-move-btn', 'Move']]) {
      const text = dual ? `${word} to the folder shown in the lower pane` : `${word} to…`;
      $(id).title = text; $(id).setAttribute('aria-label', text);
    }
    $('files-del-btn').title = 'Delete'; $('files-del-btn').setAttribute('aria-label', 'Delete');
    $('files-copy-btn').disabled = selected.size === 0;
    $('files-move-btn').disabled = selected.size === 0;
    $('files-del-btn').disabled = selected.size === 0;
    document.querySelectorAll('#files-list .fb-entry').forEach((row) => {
      row.classList.toggle('picked', selected.has(row.dataset.name));
    });
  }
  function setSelecting(on) {
    selecting = on;
    if (!on) selected.clear();
    renderSelection();
  }
  window.fbBeforeLoad = function () { selected.clear(); setSelecting(false); };

  // In select mode a tap on a file or folder toggles it instead of opening it.
  $('files-list').addEventListener('click', (ev) => {
    if (!selecting) return;
    const row = ev.target.closest('.fb-entry');
    if (!row) return;
    ev.stopPropagation();
    const name = row.dataset.name;
    selected.has(name) ? selected.delete(name) : selected.add(name);
    renderSelection();
  }, true);
  $('files-select-btn').addEventListener('click', () => setSelecting(!selecting));
  $('files-seldone-btn').addEventListener('click', () => setSelecting(false));


  // The entry (file or folder) of the current list by name.
  function entryOf(name) {
    const row = [...document.querySelectorAll('#files-list .fb-entry')].find((r) => r.dataset.name === name);
    return { name, path: join(fbCurPath, name), dir: !!row && row.dataset.type === 'dir' };
  }
  const pickedItems = () => [...selected].map(entryOf);

  // ── Long press (or right click) on a row: Open, Copy to…, Rename, Delete … ──
  const menuEl = document.createElement('div');
  menuEl.id = 'fb-menu'; menuEl.hidden = true;
  const backdrop = document.createElement('div');
  backdrop.id = 'fb-menu-backdrop'; backdrop.hidden = true;
  document.body.append(backdrop, menuEl);
  let menuOpenedAt = 0;
  function closeMenu() { menuEl.hidden = true; backdrop.hidden = true; }
  // the finger lifting after a long press lands on the new backdrop: that is not a request to close
  backdrop.addEventListener('click', () => { if (Date.now() - menuOpenedAt > 450) closeMenu(); });
  backdrop.addEventListener('contextmenu', (e) => { e.preventDefault(); closeMenu(); });
  // Esc closes just the menu, not the file panel behind it
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !menuEl.hidden) { closeMenu(); e.stopImmediatePropagation(); } }, true);

  function openMenu(entry, x, y) {
    const dual = $('files-panel').classList.contains('split') && !!split.st.path;
    const dualName = dual ? (split.st.path.split('/').filter(Boolean).pop() || '/') : '';
    const actions = [
      { label: entry.dir ? 'Open folder' : 'Open', run: () => (entry.dir ? fbLoadDir(entry.path) : fbOpenFile(entry.path, entry.name)) },
      { label: dual ? `Copy to “${dualName}”` : 'Copy to…', run: () => openCopy([entry]) },
      { label: dual ? `Move to “${dualName}”` : 'Move to…', run: () => openCopy([entry], true) },
      { label: 'Rename', run: () => renameEntry(entry) },
      entry.dir ? null : { label: 'Download', run: () => { const a = document.createElement('a'); a.href = fileRawUrl(entry.path, true); a.download = entry.name; document.body.appendChild(a); a.click(); a.remove(); } },
      // on a phone the top bar has no Select button: this is the way into selecting several items
      FB_CAN_DRAG ? null : { label: 'Select', run: () => { setSelecting(true); selected.add(entry.name); renderSelection(); } },
      { label: 'Delete', danger: true, run: () => deleteEntries([entry]) },
    ].filter(Boolean);
    menuEl.innerHTML = '';
    const head = document.createElement('div');
    head.className = 'fb-menu-head';
    head.textContent = entry.name;
    menuEl.appendChild(head);
    for (const a of actions) {
      const b = document.createElement('button');
      b.type = 'button'; b.textContent = a.label;
      if (a.danger) b.className = 'danger';
      b.addEventListener('click', () => { closeMenu(); a.run(); });
      menuEl.appendChild(b);
    }
    menuEl.hidden = false; backdrop.hidden = false; menuOpenedAt = Date.now();
    // beside the pointer on a desktop; the CSS makes it a bottom sheet on a phone
    const w = menuEl.offsetWidth, h = menuEl.offsetHeight;
    menuEl.style.setProperty('--mx', Math.max(8, Math.min(x, window.innerWidth - w - 8)) + 'px');
    menuEl.style.setProperty('--my', Math.max(8, Math.min(y, window.innerHeight - h - 8)) + 'px');
  }

  let press = null, swallowClick = false;
  const list = $('files-list');
  list.addEventListener('pointerdown', (ev) => {
    const row = ev.target.closest('.fb-entry');
    if (!row || ev.button > 0 || ev.pointerType === 'mouse' || selecting) return;   // a mouse uses right click
    const start = { x: ev.clientX, y: ev.clientY };
    press = { row, start, timer: setTimeout(() => {
      press = null; swallowClick = true;
      if (navigator.vibrate) try { navigator.vibrate(12); } catch (_) {}
      try { localStorage.setItem('nexus_fb_pressed', '1'); } catch (_) {}
      document.querySelectorAll('#files-list .fb-tip').forEach(el => el.remove());
      openMenu(entryOf(row.dataset.name), start.x, start.y);
    }, 450) };
  });
  const cancelPress = () => { if (press) { clearTimeout(press.timer); press = null; } };
  list.addEventListener('pointermove', (ev) => { if (press && Math.hypot(ev.clientX - press.start.x, ev.clientY - press.start.y) > 10) cancelPress(); });
  list.addEventListener('pointerup', cancelPress);
  list.addEventListener('pointercancel', cancelPress);
  list.addEventListener('scroll', cancelPress, { passive: true });
  // the finger lifting after a long press must not also open the row
  list.addEventListener('click', (ev) => { if (swallowClick) { swallowClick = false; ev.stopPropagation(); ev.preventDefault(); } }, true);
  list.addEventListener('contextmenu', (ev) => {
    const row = ev.target.closest('.fb-entry');
    if (!row) return;
    ev.preventDefault();
    if (!menuEl.hidden) return;   // a long press already opened it
    openMenu(entryOf(row.dataset.name), ev.clientX, ev.clientY);
  });

  const fileAction = (action, body) => fileActionOn(fbNodeId, action, body);
  async function fileActionOn(node, action, body) {
    const res = await fetch(`${nodeBase(node)}/api/file/${action}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    if (res.status === 404 || res.status === 405) return { ok: false, error: 'This machine needs an update (agent too old)' };
    try { return await res.json(); } catch (_) { return { ok: false, error: 'Unexpected answer (HTTP ' + res.status + ')' }; }
  }
  async function renameEntry(entry) {
    const next = await nexusPrompt('Rename', entry.name, { ok: 'Rename' });
    if (next === null || !next.trim() || next.trim() === entry.name) return;
    const r = await fileAction('rename', { path: entry.path, name: next.trim() });
    if (!r.ok) nexusAlert(r.error || 'Could not rename');
    fbLoadDir(fbCurPath);
  }
  async function deleteEntries(list) {
    const one = list.length === 1 ? list[0] : null;
    const folders = list.filter((e) => e.dir).length;
    const what = one ? `“${one.name}”` : `${list.length} items`;
    const extra = folders ? `\n${folders === 1 && one ? 'The folder and everything in it' : 'The folders and everything in them'} will be deleted.` : '';
    if (!await nexusConfirm(`Delete ${what}?${extra}\nThis cannot be undone.`, { ok: 'Delete', danger: true })) return;
    const failed = [];
    for (const e of list) {
      const r = await fileAction('delete', { path: e.path });
      if (!r.ok) failed.push(`${e.name}: ${r.error || 'failed'}`);
    }
    setSelecting(false);
    if (failed.length) nexusAlert('Could not delete:\n' + failed.join('\n'));
    fbLoadDir(fbCurPath);
  }
  $('files-del-btn').addEventListener('click', () => { const l = pickedItems(); if (l.length) deleteEntries(l); });


  // ── New folder ──
  async function makeDir(node, parent, name) {
    const res = await fetch(`${nodeBase(node)}/api/mkdir`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path: parent, name }) });
    if (res.status === 404 || res.status === 405) return { ok: false, error: 'This machine needs an update (agent too old)' };
    try { return await res.json(); } catch (_) { return { ok: false, error: 'Not allowed here' }; }
  }
  $('files-newdir-btn').addEventListener('click', async () => {
    const name = ((await nexusPrompt('New folder name', '', { ok: 'Create' })) || '').trim();
    if (!name) return;
    if ([...document.querySelectorAll('#files-list .fb-entry')].some((r) => r.dataset.name === name)) { nexusAlert(`“${name}” already exists here`); return; }
    const r = await makeDir(fbNodeId, fbCurPath, name);
    if (!r.ok) nexusAlert(r.error || 'Could not create the folder');
    fbLoadDir(fbCurPath);
  });
  $('copy-newdir').addEventListener('click', async () => {
    const name = ((await nexusPrompt('New folder name', '', { ok: 'Create' })) || '').trim();
    if (!name) return;
    const r = await makeDir(dlg.st.node, dlg.st.path, name);
    if (!r.ok) { nexusAlert(r.error || 'Could not create the folder'); return; }
    dlg.load(r.path || join(dlg.st.path, name));   // open the new folder: it is the likely destination
  });

  // ── The "⋯" on a row (mouse): the same menu as right click ──
  $('files-list').addEventListener('click', (ev) => {
    const more = ev.target.closest('.fb-more');
    if (!more) return;
    ev.stopPropagation(); ev.preventDefault();
    const rect = more.getBoundingClientRect();
    openMenu(entryOf(more.closest('.fb-entry').dataset.name), rect.right - 200, rect.bottom + 4);
  }, true);

  // ── Progress tray ──
  const items = [];   // {id, name, done, size, state, error, cancel, jobId}
  let pollTimer = null;
  function renderTray() {
    const tray = $('xfer-tray');
    tray.hidden = items.length === 0;
    tray.innerHTML = '';
    for (const it of items) {
      const row = document.createElement('div');
      row.className = 'xfer-row ' + it.state;
      const pct = it.size ? Math.min(100, Math.round(it.done / it.size * 100)) : 0;
      const status = it.state === 'running' ? `${it.label} · ${bytes(it.done)} / ${bytes(it.size || 0)}`
        : it.state === 'done' ? (it.label ? `Done · ${it.label}` : 'Done')
        : it.state === 'cancelled' ? 'Cancelled'
        : (it.error || 'Failed');
      row.innerHTML = `<div class="xfer-text"><span class="xfer-name"></span><span class="xfer-status"></span></div>` +
        `<div class="xfer-bar"><i style="width:${it.state === 'done' ? 100 : pct}%"></i></div><button type="button" class="xfer-x" aria-label="${it.state === 'running' ? 'Cancel' : 'Dismiss'}">✕</button>`;
      row.querySelector('.xfer-name').textContent = it.name;
      row.querySelector('.xfer-status').textContent = status;
      row.querySelector('.xfer-x').addEventListener('click', () => {
        if (it.state === 'running') it.cancel && it.cancel();
        else { items.splice(items.indexOf(it), 1); renderTray(); }
      });
      tray.appendChild(row);
    }
  }
  function finished(it) {
    renderTray();
    if (it.state === 'done' && it.moveFrom) {   // the copy is complete: now the original goes
      const src = it.moveFrom; it.moveFrom = null;
      fileActionOn(src.node, 'delete', { path: src.path }).then((r) => {
        if (!r.ok) nexusAlert(`Copied, but the original could not be removed\n${r.error || 'failed'}`);
        if (src.node === fbNodeId && !fbViewingFile) fbLoadDir(fbCurPath);
        refreshIfHere(src.node, parentOf(src.path));
      });
    }
    if (it.state === 'done') refreshIfHere(it.dstNode, it.dstDir);
    setTimeout(() => { if (it.state === 'done') { const i = items.indexOf(it); if (i >= 0) { items.splice(i, 1); renderTray(); } } }, 6000);
  }
  // Show a change in a folder in whichever pane has it open: the file list or the lower pane.
  function refreshIfHere(node, dir) {
    if (node === fbNodeId && dir === fbCurPath && !fbViewingFile && $('files-panel').classList.contains('open')) fbLoadDir(fbCurPath);
    if ($('files-panel').classList.contains('split') && node === split.st.node && dir === split.st.path) split.load(dir);
  }

  async function pollJobs() {
    const live = items.filter((i) => i.jobId && i.state === 'running');
    if (!live.length) { pollTimer = null; return; }
    try {
      const data = await (await fetch('/api/transfers')).json();
      for (const job of data.jobs) {
        const it = items.find((i) => i.jobId === job.id);
        if (!it || it.state !== 'running') continue;
        it.done = job.done; it.size = job.size; it.name = job.name;
        if (job.state !== 'running') { it.state = job.state; it.error = job.error; it.label = ''; finished(it); }
      }
      renderTray();
    } catch (_) { /* try again */ }
    pollTimer = setTimeout(pollJobs, 800);
  }
  const kick = () => { if (!pollTimer) pollTimer = setTimeout(pollJobs, 400); };

  // ── Upload from this device ──
  $('files-upload-btn').addEventListener('click', () => $('files-upload-input').click());
  $('files-upload-input').addEventListener('change', (ev) => {
    for (const file of ev.target.files) upload(file);
    ev.target.value = '';
  });
  function upload(file, dstNode = fbNodeId, dstDir = fbCurPath) {
    const it = { name: file.name, done: 0, size: file.size, state: 'running', label: 'Uploading', dstNode, dstDir };
    const xhr = new XMLHttpRequest();
    xhr.open('PUT', `/api/node-upload/${encodeURIComponent(dstNode)}?dir=${encodeURIComponent(dstDir)}&name=${encodeURIComponent(file.name)}`);
    it.cancel = () => xhr.abort();
    xhr.upload.onprogress = (e) => { it.done = e.loaded; renderTray(); };
    xhr.onload = () => {
      let body = {}; try { body = JSON.parse(xhr.responseText); } catch (_) {}
      if (xhr.status === 200) { it.state = 'done'; it.done = it.size; it.label = body.name || ''; }
      else { it.state = 'error'; it.error = body.error || ('Upload failed (' + xhr.status + ')'); }
      finished(it);
    };
    xhr.onerror = () => { it.state = 'error'; it.error = 'Connection lost'; finished(it); };
    xhr.onabort = () => { it.state = 'cancelled'; finished(it); };
    items.push(it); renderTray();
    xhr.send(file);
  }

  // ── Folder picker: used by the Copy to… dialog and by the split pane ──
  // A folder browser for a destination. With files: true (the lower pane of the dual view) it also
  // lists the files, so what was just copied there can be seen; the "Copy to…" dialog only needs
  // the folders.
  function createPicker(els, opts = {}) {
    const st = { node: 'local', path: '' };
    async function load(path) {
      els.list.innerHTML = '<div class="copy-note">Loading…</div>';
      const q = path ? '?path=' + encodeURIComponent(path) : '';
      try {
        const res = await fetch(st.node === 'local' ? '/api/files' + (q || '?path=' + encodeURIComponent(NEXMESH_HOME)) : `${nodeBase(st.node)}/api/files${q}`);
        const data = await res.json();
        st.path = data.path || path;
        if (typeof setPathText === 'function') setPathText(els.path, st.path); else els.path.textContent = st.path;
        els.list.innerHTML = '';
        const shown = (data.entries || []).filter((e) => fbShowHidden || !e.hidden);
        const dirs = shown.filter((e) => e.type === 'dir');
        const files = opts.files ? shown.filter((e) => e.type !== 'dir') : [];
        if (!dirs.length && !files.length) {
          els.list.innerHTML = `<div class="copy-note">${opts.files ? 'This folder is empty' : 'No folders here'}</div>`;
        }
        for (const d of dirs) {
          const row = document.createElement('div');
          row.className = 'copy-dir';
          row.textContent = d.name;
          row.dataset.dir = d.name;
          row.addEventListener('click', () => load(join(st.path, d.name)));
          els.list.appendChild(row);
        }
        for (const f of files) {
          const row = document.createElement('div');
          row.className = 'copy-file';
          const name = document.createElement('span');
          name.className = 'copy-file-name'; name.textContent = f.name;
          const size = document.createElement('span');
          size.className = 'copy-file-size'; size.textContent = fmtSize(f.size);
          row.append(name, size);
          els.list.appendChild(row);
        }
      } catch (_) { els.list.innerHTML = '<div class="copy-note">Could not load folders</div>'; }
    }
    els.sel.addEventListener('change', (e) => { st.node = e.target.value; load(''); });
    els.up.addEventListener('click', () => load(parentOf(st.path)));
    async function fillNodes(selected) {
      let nodes = [{ id: 'local', name: 'Local', status: 'online' }];
      try { nodes = (await (await fetch('/api/nodes')).json()).nodes || nodes; } catch (_) {}
      els.sel.innerHTML = '';
      for (const n of nodes) {
        const o = document.createElement('option');
        o.value = n.id; o.textContent = n.name + (n.status && n.status !== 'online' ? ' (offline)' : '');
        o.disabled = n.status && n.status !== 'online';
        els.sel.appendChild(o);
      }
      els.sel.value = selected;
      st.node = els.sel.value || 'local';
    }
    return { st, load, fillNodes };
  }

  async function startCopy(list, from, to, dir, move = false) {
    for (const f of list) {
      if (move && from === to) {   // same machine: the folder or file is moved, nothing is copied
        const r = await fileActionOn(from, 'move', { path: f.path, dst_dir: dir });
        if (!r.ok) await nexusAlert(`Could not move “${f.name}”\n${r.error || 'failed'}`);
        continue;
      }
      const it = { name: f.name, done: 0, size: 0, state: 'running', label: move ? 'Moving' : (f.dir ? 'Copying folder' : 'Copying'), dstNode: to, dstDir: dir, moveFrom: move ? { node: from, path: f.path } : null };
      items.push(it); renderTray();
      try {
        const res = await fetch('/api/transfer', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ src_node: from, src_path: f.path, dst_node: to, dst_dir: dir, is_dir: !!f.dir }) });
        const job = await res.json();
        if (!res.ok) throw new Error(job.error || 'Could not start');
        it.jobId = job.id;
        it.cancel = () => fetch(`/api/transfer/${job.id}/cancel`, { method: 'POST' });
      } catch (e) { it.state = 'error'; it.error = e.message; finished(it); }
    }
    kick();
    if (move && from === to) { refreshIfHere(from, fbCurPath); if (from === fbNodeId && !fbViewingFile) fbLoadDir(fbCurPath); }
  }

  // ── Copy to… dialog ──
  let copyItems = [], copySrcNode = 'local', copyMove = false;
  const dlg = createPicker({ list: $('copy-list'), path: $('copy-path'), up: $('copy-up'), sel: $('copy-node') });
  async function openCopy(list, move = false) {
    if ($('files-panel').classList.contains('split') && split.st.path) {   // the lower pane is the destination: no dialog
      setSelecting(false);
      startCopy(list, fbNodeId, split.st.node, split.st.path, move);
      return;
    }
    copyItems = list; copySrcNode = fbNodeId; copyMove = move;
    const verb = move ? 'Move' : 'Copy';
    $('copy-title').textContent = list.length === 1 ? `${verb} “${list[0].name}” to` : `${verb} ${list.length} items to`;
    $('copy-go').textContent = move ? 'Move here' : 'Copy here';
    await dlg.fillNodes(fbNodeId);
    $('copy-overlay').classList.add('open');
    dlg.load(dlg.st.node === fbNodeId ? fbCurPath : '');
  }
  const closeCopy = () => $('copy-overlay').classList.remove('open');
  $('copy-close').addEventListener('click', closeCopy);
  $('copy-cancel').addEventListener('click', closeCopy);
  $('copy-overlay').addEventListener('click', (e) => { if (e.target.id === 'copy-overlay') closeCopy(); });
  $('copy-go').addEventListener('click', () => {
    const list = copyItems, from = copySrcNode, to = dlg.st.node, dir = dlg.st.path, move = copyMove;
    closeCopy(); setSelecting(false);
    startCopy(list, from, to, dir, move);
  });
  $('files-move-btn').addEventListener('click', () => {
    const list = pickedItems();
    if (list.length) openCopy(list, true);
  });
  $('files-copy-btn').addEventListener('click', () => {
    const list = pickedItems();
    if (list.length) openCopy(list);
  });
  $('file-copy-btn').addEventListener('click', () => {
    openCopy([{ name: $('file-viewer-name').textContent, path: $('files-path-text').textContent }]);
  });

  // ── Desktop: split pane, drag between folders, drop files to upload ──
  const split = createPicker({ list: $('split-list'), path: $('split-path'), up: $('split-up'), sel: $('split-node') }, { files: true });
  $('files-split-btn').addEventListener('click', async () => {
    const panel = $('files-panel');
    const on = !panel.classList.contains('split');
    panel.classList.toggle('split', on);
    $('files-split-btn').classList.toggle('on', on);
    renderSelection();
    if (on) { await split.fillNodes(fbNodeId); split.load(split.st.node === fbNodeId ? fbCurPath : ''); }
  });

  let dragging = null;   // files being dragged from the list
  $('files-list').addEventListener('dragstart', (ev) => {
    const row = ev.target.closest('.fb-entry');
    if (!row) return;
    const names = selecting && selected.has(row.dataset.name) ? [...selected] : [row.dataset.name];
    dragging = { node: fbNodeId, list: names.map((name) => entryOf(name)) };
    ev.dataTransfer.effectAllowed = 'copy';
    ev.dataTransfer.setData('text/plain', names.join('\n'));
  });
  document.addEventListener('dragend', () => { dragging = null; clearDrop(); });

  const isFiles = (ev) => [...(ev.dataTransfer?.types || [])].includes('Files');
  function clearDrop() {
    document.querySelectorAll('.drop-target').forEach((e) => e.classList.remove('drop-target'));
    $('files-panel').classList.remove('dropping');
  }
  // What a drop at this point means: {node, dir, el} or null
  function dropTarget(ev) {
    const inSplit = ev.target.closest('#files-split');
    if (inSplit) {
      const row = ev.target.closest('.copy-dir');
      return { node: split.st.node, dir: row ? join(split.st.path, row.dataset.dir) : split.st.path, el: row || $('files-split') };
    }
    if (ev.target.closest('#files-list')) {
      const row = ev.target.closest('.fb-dir');
      const name = row && row.dataset.dir;
      return { node: fbNodeId, dir: name ? join(fbCurPath, name) : fbCurPath, el: row || $('files-list') };
    }
    return null;
  }
  const panel = $('files-panel');
  panel.addEventListener('dragover', (ev) => {
    if (!dragging && !isFiles(ev)) return;
    const t = dropTarget(ev);
    if (!t || panel.classList.contains('viewing')) return;
    ev.preventDefault(); ev.dataTransfer.dropEffect = 'copy';
    if (isFiles(ev)) {
      panel.classList.add('dropping');
      $('files-drop-hint').textContent = `Drop to upload to “${t.dir.split('/').filter(Boolean).pop() || '/'}”`;
    }
    document.querySelectorAll('.drop-target').forEach((e) => { if (e !== t.el) e.classList.remove('drop-target'); });
    t.el.classList.add('drop-target');
  });
  panel.addEventListener('dragleave', (ev) => { if (!panel.contains(ev.relatedTarget)) clearDrop(); });
  panel.addEventListener('drop', (ev) => {
    const t = dropTarget(ev);
    if (!t) return;
    ev.preventDefault();
    const files = [...(ev.dataTransfer.files || [])];
    const drag = dragging;
    clearDrop();
    if (files.length) { files.forEach((f) => upload(f, t.node, t.dir)); return; }
    if (drag) {
      if (drag.node === t.node && t.dir === fbCurPath && !ev.target.closest('.fb-dir')) return;   // dropped on itself
      startCopy(drag.list, drag.node, t.node, t.dir);
    }
  });

  // ── Desktop: resizable panel and keyboard shortcuts ──
  const saved = Number(localStorage.getItem('nexus_files_w'));
  if (saved >= 320) document.documentElement.style.setProperty('--files-w', saved + 'px');
  for (const handle of [$('files-resize'), $('terminal-resize'), $('changes-resize')]) {
    handle.addEventListener('pointerdown', (ev) => {
      ev.preventDefault(); handle.setPointerCapture(ev.pointerId);
      const move = (e) => {
        const w = Math.max(320, Math.min(window.innerWidth - 560, window.innerWidth - e.clientX));
        document.documentElement.style.setProperty('--files-w', w + 'px');
        handle.dataset.w = w;
      };
      const up = () => {
        handle.removeEventListener('pointermove', move); handle.removeEventListener('pointerup', up);
        if (handle.dataset.w) localStorage.setItem('nexus_files_w', handle.dataset.w);
      };
      handle.addEventListener('pointermove', move); handle.addEventListener('pointerup', up);
    });
  }

  // Files, Terminal and Changes share the right-hand slot; opening one closes the others.
  const DOCK = {
    files:    { panel: 'files-panel',    btn: 'dock-files',    open: () => $('files-btn').click(),    close: () => closeFilesBrowser() },
    terminal: { panel: 'terminal-panel', btn: 'dock-terminal', open: () => $('terminal-btn').click(), close: () => closeTerminal() },
    changes:  { panel: 'changes-panel',  btn: 'dock-changes',  open: () => window.openChanges(),      close: () => window.closeChanges() },
  };
  const isOpen = (id) => $(id).classList.contains('open');
  function syncRail() {
    for (const d of Object.values(DOCK)) {
      $(d.btn).classList.toggle('on', isOpen(d.panel));
      $(d.btn).setAttribute('aria-pressed', String(isOpen(d.panel)));
    }
  }
  for (const [name, d] of Object.entries(DOCK)) {
    $(d.btn).addEventListener('click', () => {
      if (isOpen(d.panel)) { d.close(); return; }
      for (const [n2, o] of Object.entries(DOCK)) if (n2 !== name && isOpen(o.panel)) o.close();
      d.open();
    });
  }
  // keep the buttons in step however a panel is opened or closed (✕, Esc, shortcuts)
  const obs = new MutationObserver(syncRail);
  for (const d of Object.values(DOCK)) obs.observe($(d.panel), { attributes: true, attributeFilter: ['class'] });
  document.addEventListener('keydown', (ev) => {
    const mod = ev.ctrlKey || ev.metaKey;
    if (mod && ev.key.toLowerCase() === 'k') { ev.preventDefault(); if (document.body.classList.contains('side-collapsed')) $('side-toggle').click(); const q = $('sidebar-search'); if (q) { q.focus(); q.select(); } }
    else if (mod && ev.key.toLowerCase() === 'e') { ev.preventDefault(); $('dock-files').click(); }
    else if (mod && ev.shiftKey && ev.key.toLowerCase() === 'g') { ev.preventDefault(); $('dock-changes').click(); }
    else if (mod && ev.key === '`') { ev.preventDefault(); $('dock-terminal').click(); }
    else if (ev.key === 'Escape' && $('copy-overlay').classList.contains('open')) closeCopy();
  });
})();
