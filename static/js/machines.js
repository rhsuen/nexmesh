// "Add a machine": the line to run on another computer, and a wait until it shows up.
//
// The hub serves its own installer and code (backend/bundle.py), so the line works without the
// repository; the new machine gets in because it is signed in to Tailscale as an allowed user,
// installs the agent, and registers itself. Opened from the machine chooser and the project
// picker; once the machine is listed, it offers to open a project on it.
(function () {
  'use strict';
  let polling = 0;

  function installLine() {
    const hub = location.origin;
    return `curl -fsSL ${hub}/install.sh | bash -s -- --agent --hub ${hub}`;
  }

  async function nodeList() {
    try {
      const res = await fetch('/api/nodes');
      return res.ok ? ((await res.json()).nodes || []) : null;
    } catch (_) { return null; }
  }

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text) e.textContent = text;
    return e;
  }

  async function openAddMachine() {
    const before = new Set(((await nodeList()) || []).map(n => n.id));

    const overlay = el('div', 'nx-dialog-back add-machine-back');
    const box = el('div', 'nx-dialog add-machine');
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-modal', 'true');
    box.setAttribute('aria-labelledby', 'add-machine-title');
    const title = el('div', 'nx-dialog-title', 'Add a machine');
    title.id = 'add-machine-title';
    box.appendChild(title);

    box.appendChild(el('p', 'add-machine-text',
      'On the other computer, run this as the user NexMesh should work as there. ' +
      'It installs what it needs and joins this NexMesh.'));

    const cmdRow = el('div', 'add-machine-cmd');
    const cmd = el('code', '', installLine());
    const copy = el('button', 'perm-btn primary', 'Copy');
    copy.type = 'button';
    copy.addEventListener('click', () => nexusCopy(installLine()).then(ok => {
      copy.textContent = ok ? 'Copied' : 'Select and copy it';
      setTimeout(() => { copy.textContent = 'Copy'; }, 2500);
    }));
    cmdRow.append(cmd, copy);
    box.appendChild(cmdRow);

    const needs = el('ul', 'add-machine-needs');
    for (const t of [
      'Linux with systemd (Ubuntu, Debian, …)',
      'Tailscale on that computer, signed in with the same account as this one',
      'The coding tools you want to use there (claude, codex, …), or install them later',
    ]) needs.appendChild(el('li', '', t));
    box.appendChild(needs);

    const status = el('div', 'add-machine-status');
    status.setAttribute('role', 'status');
    status.innerHTML = '<span class="add-machine-spin" aria-hidden="true"></span><span>Waiting for a new machine to join…</span>';
    box.appendChild(status);

    const actions = el('div', 'nx-dialog-actions');
    const close = el('button', 'nx-dialog-btn', 'Close');
    close.type = 'button';
    actions.appendChild(close);
    box.appendChild(actions);
    overlay.appendChild(box);
    document.body.appendChild(overlay);
    copy.focus();

    function finish() {
      clearInterval(polling); polling = 0;
      document.removeEventListener('keydown', onKey, true);
      overlay.remove();
    }
    function onKey(e) { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); finish(); } }
    close.addEventListener('click', finish);
    overlay.addEventListener('click', e => { if (e.target === overlay) finish(); });
    document.addEventListener('keydown', onKey, true);

    clearInterval(polling);
    polling = setInterval(async () => {
      const nodes = await nodeList();
      if (!nodes) return;
      const fresh = nodes.find(n => n.id !== 'local' && !before.has(n.id) && n.status === 'online');
      if (!fresh) return;
      clearInterval(polling); polling = 0;
      status.className = 'add-machine-status joined';
      status.textContent = `✓ ${fresh.name} joined this NexMesh.`;
      const open = el('button', 'nx-dialog-btn primary', `Open a project on ${fresh.name}`);
      open.type = 'button';
      open.addEventListener('click', async () => {
        finish();
        let dir;
        try { dir = await openProjectModal(fresh, ''); } catch (_) { return; }
        if (dir) enterProject({ nodeId: fresh.id, nodeName: fresh.name, cwd: dir });
      });
      actions.appendChild(open);
      open.focus();
    }, 3000);
  }

  window.openAddMachine = openAddMachine;

  // the buttons that open it: in the machine chooser, and in the project picker while this
  // NexMesh has only its own machine
  document.addEventListener('click', e => {
    const from = e.target.closest('#node-add-btn, #project-add-machine');
    if (!from) return;
    e.preventDefault();
    const cancel = document.getElementById(from.id === 'node-add-btn' ? 'node-cancel-btn' : 'project-cancel-btn');
    if (cancel) cancel.click();
    openAddMachine();
  });
})();
