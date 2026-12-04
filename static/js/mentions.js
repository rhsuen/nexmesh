// "@" in the message box: pick a file of the project. The file is sent to the agent as ACP content
// (its text, or a link to it), and the @path stays in the text so the chat reads naturally.
(function () {
  'use strict';
  const prompt = document.getElementById('prompt');
  const area = document.getElementById('input-area');
  const menu = document.createElement('div');
  menu.id = 'mention-menu';
  menu.hidden = true;
  menu.setAttribute('role', 'listbox');
  area.insertBefore(menu, area.firstChild);

  let items = [], active = 0, token = null, timer = null, seq = 0;

  function currentToken() {
    const pos = prompt.selectionStart;
    const m = /(^|\s)@([^\s@]*)$/.exec(prompt.value.slice(0, pos));
    return m ? { start: pos - m[2].length - 1, end: pos, query: m[2] } : null;
  }
  function hide() { menu.hidden = true; items = []; token = null; }

  function render() {
    menu.replaceChildren();
    if (!items.length) { hide(); return; }
    items.forEach((rel, i) => {
      const row = document.createElement('div');
      row.className = 'cmd-item' + (i === active ? ' active' : '');
      row.setAttribute('role', 'option');
      const slash = rel.lastIndexOf('/');
      const name = document.createElement('span');
      name.className = 'cmd-name';
      name.textContent = slash >= 0 ? rel.slice(slash + 1) : rel;
      const dir = document.createElement('span');
      dir.className = 'cmd-desc';
      dir.textContent = slash >= 0 ? rel.slice(0, slash) : '';
      row.append(name, dir);
      row.addEventListener('mousedown', (e) => { e.preventDefault(); accept(i); });   // keep focus in the text box
      menu.appendChild(row);
    });
    menu.hidden = false;
    const cur = menu.querySelector('.active');
    if (cur) cur.scrollIntoView({ block: 'nearest' });
  }

  function accept(i) {
    if (!token || !items[i]) return;
    const text = prompt.value;
    const insert = '@' + items[i] + ' ';
    prompt.value = text.slice(0, token.start) + insert + text.slice(token.end);
    const pos = token.start + insert.length;
    prompt.setSelectionRange(pos, pos);
    hide();
    prompt.dispatchEvent(new Event('input', { bubbles: true }));   // let the box resize
    prompt.focus();
  }

  async function search() {
    token = currentToken();
    if (!token) { hide(); return; }
    const mine = ++seq;
    const s = getCurrentSession();
    const node = (s && s.nodeId) || 'local';
    const root = workdirEl.value;
    if (!root) { hide(); return; }
    const url = `/api/files/search?root=${encodeURIComponent(root)}&q=${encodeURIComponent(token.query)}`;
    try {
      const res = await fetch(node === 'local' ? url : `/api/proxy/${encodeURIComponent(node)}${url}`);
      if (mine !== seq) return;                       // a newer keystroke is already searching
      const data = res.ok ? await res.json() : { files: [] };
      items = data.files || [];
      active = 0;
      render();
    } catch (_) { if (mine === seq) hide(); }
  }

  prompt.addEventListener('input', () => {
    clearTimeout(timer);
    if (!currentToken()) { hide(); return; }
    timer = setTimeout(search, 120);
  });
  prompt.addEventListener('blur', () => setTimeout(hide, 150));
  // Capture phase: while the menu is open its keys must not reach the send handler.
  prompt.addEventListener('keydown', (e) => {
    if (menu.hidden || !items.length) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      active = (active + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length;
      render();
    } else if (e.key === 'Enter' || e.key === 'Tab') {
      e.preventDefault(); e.stopImmediatePropagation();
      accept(active);
    } else if (e.key === 'Escape') {
      e.preventDefault(); e.stopImmediatePropagation();
      hide();
    }
  }, true);
})();
