// Model picker: a chip next to the send button and the /model command. The list comes
// from the machine the chat runs on (the Claude CLI keeps it current), so new models
// appear without any change here. Any other model name can be typed in.
(function () {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const cache = new Map();      // node id -> { at, data }
  const TTL = 5 * 60 * 1000;
  const NAME_OK = /^[A-Za-z0-9][A-Za-z0-9._:\[\]/-]{0,119}$/;

  const sess = () => getCurrentSession();
  const providerOf = (s) => (s ? sessionProvider(s) : 'claude');
  const nodeOf = (s) => (s && s.nodeId) || 'local';
  // A chip appears for tools the chat's machine reaches through ACP (the machine lists them itself).
  const available = new Map();   // node id -> Set of tool ids
  const hasModels = (s) => !!(available.get(nodeOf(s)) || new Set()).has(providerOf(s));
  const isClaude = hasModels;

  async function loadProviders(node) {
    if (available.has(node)) return;
    available.set(node, new Set());
    try {
      const res = await fetch(node === 'local' ? '/api/providers' : `/api/proxy/${encodeURIComponent(node)}/api/providers`);
      const list = res.ok ? await res.json() : [];
      if (Array.isArray(list)) available.set(node, new Set(list.filter(p => p.acp).map(p => p.id)));
    } catch (_) { /* offline: no chip */ }
    sync();
  }

  async function load(node, force, provider) {
    provider = provider || providerOf(sess());
    const key = `${node}|${provider}`;
    const hit = cache.get(key);
    if (hit && !force && Date.now() - hit.at < TTL) return hit.data;
    let data = null;
    try {
      const url = `/api/acp/options?provider=${encodeURIComponent(provider)}`;
      const res = await fetch(node === 'local' ? url : `/api/proxy/${encodeURIComponent(node)}${url}`);
      data = res.ok ? await res.json() : null;
    } catch (_) { data = null; }
    if (!data || !Array.isArray(data.models)) {
      data = { source: 'unavailable', current: '', aliases: {}, models: [] };   // offline or no ACP on that machine
    }
    cache.set(key, { at: Date.now(), data });
    return data;
  }

  // The catalog entry a value refers to: an id, or an alias such as "opus".
  function find(data, value) {
    if (!value) return null;
    const v = value.toLowerCase();
    const id = (data.aliases && data.aliases[v]) || value;
    return data.models.find((m) => m.id === id || m.id.toLowerCase() === v || (m.name || '').toLowerCase() === v) || null;
  }
  function labelFor(data, value) {
    if (!value) {
      const cur = find(data, data.current);
      return cur ? cur.name : (data.current || 'Default');
    }
    const m = find(data, value);
    return m ? m.name : value;
  }

  // ── Chip ──
  const chip = $('model-chip');
  async function sync() {
    const s = sess();
    if (s && !available.has(nodeOf(s))) loadProviders(nodeOf(s));
    chip.hidden = !isClaude(s);
    if (chip.hidden) return;
    const data = await load(nodeOf(s));
    $('model-chip-label').textContent = labelFor(data, s && s.model);
    chip.title = 'Model for this chat' + (s && s.model ? ` (${s.model})` : ' (default)');
  }
  window.NexusModels = { sync, open: () => openMenu(), setFromText, setField, loadOptions: () => load(nodeOf(sess())) };

  function choose(value) {
    const s = sess();
    if (!s) return;
    s.model = value || '';
    saveSessions(true);
    closeMenu(true);
    sync();
  }

  // Per-chat settings that come from the same list: thinking effort and permission mode.
  function setField(field, value) {
    const s = sess();
    if (!s) return;
    s.opts = { ...(s.opts || {}) };
    if (value) s.opts[field] = value; else delete s.opts[field];
    saveSessions(true);
    closeMenu(true);
  }

  // "/model opus" -> sets it and reports; anything the catalog does not know is still accepted.
  async function setFromText(text) {
    const s = sess();
    const t = (text || '').trim();
    if (!t) { openMenu(); return null; }
    if (['default', 'reset', 'none'].includes(t.toLowerCase())) { choose(''); return { value: '', label: 'Default' }; }
    if (!NAME_OK.test(t)) return { error: `"${t}" is not a valid model name.` };
    const data = await load(nodeOf(s));
    const m = find(data, t);
    const value = m ? (data.aliases[t.toLowerCase()] ? t.toLowerCase() : m.id) : t;
    choose(value);
    return { value, label: m ? m.name : t, known: !!m };
  }

  // ── Menu ──
  let menu = null;
  function closeMenu(done) {
    if (menu) { menu.remove(); menu = null; }
    chip.setAttribute('aria-expanded', 'false');
    // After a choice or Escape, go back to writing; the chip kept a focus ring otherwise.
    // On touch screens focusing the box would pop the keyboard up, so just let go of the chip.
    if (done) {
      if (window.matchMedia('(pointer: fine)').matches) $('prompt').focus();
      else if (document.activeElement === chip) chip.blur();
    }
  }
  async function openMenu() {
    if (menu) { closeMenu(); return; }
    const s = sess();
    if (!isClaude(s)) return;
    const data = await load(nodeOf(s));
    menu = document.createElement('div');
    menu.id = 'model-menu';
    menu.setAttribute('role', 'menu');
    const cur = s && s.model || '';
    const item = (value, name, desc, extra) => {
      const b = document.createElement('button');
      b.type = 'button'; b.className = 'mm-item' + ((cur === value || (cur && find(data, cur) && find(data, cur).id === value)) ? ' on' : '');
      b.setAttribute('role', 'menuitem');
      const n = document.createElement('span'); n.className = 'mm-name'; n.textContent = name;
      const d = document.createElement('span'); d.className = 'mm-desc'; d.textContent = desc || '';
      b.append(n, d);
      if (extra) { const e = document.createElement('span'); e.className = 'mm-tag'; e.textContent = extra; b.appendChild(e); }
      b.addEventListener('click', () => choose(value));
      return b;
    };
    const defM = find(data, data.current);
    const def = item('', 'Default', defM ? `${defM.name}, the tool's own default` : 'Whatever the tool picks');
    if (!cur) def.classList.add('on');
    menu.appendChild(def);
    const main = data.models.filter((m) => m.main), more = data.models.filter((m) => !m.main);
    for (const m of main) menu.appendChild(item(m.id, m.name, m.description));
    if (more.length) {
      const toggle = document.createElement('button');
      toggle.type = 'button'; toggle.className = 'mm-more'; toggle.textContent = main.length ? `Older models (${more.length})` : `All models (${more.length})`;
      const box = document.createElement('div'); box.className = 'mm-older'; box.hidden = true;
      if (more.length > 30) {
        // A long list (some tools offer hundreds of models): show matches only.
        const find = document.createElement('input');
        find.type = 'search'; find.className = 'mm-find'; find.placeholder = 'Filter models'; find.autocomplete = 'off';
        const results = document.createElement('div');
        const render = () => {
          const q = find.value.trim().toLowerCase();
          results.replaceChildren();
          const hits = more.filter(m => !q || m.id.toLowerCase().includes(q) || (m.name || '').toLowerCase().includes(q));
          for (const m of hits.slice(0, 40)) results.appendChild(item(m.id, m.name, m.id));
          if (hits.length > 40) { const n = document.createElement('div'); n.className = 'mm-note'; n.textContent = `${hits.length - 40} more, type to narrow down`; results.appendChild(n); }
        };
        find.addEventListener('input', render);
        box.append(find, results);
        toggle.addEventListener('click', () => { box.hidden = !box.hidden; if (!box.hidden) { render(); find.focus(); } });
      } else {
        for (const m of more) box.appendChild(item(m.id, m.name, m.id));
        toggle.addEventListener('click', () => { box.hidden = !box.hidden; });
      }
      menu.append(toggle, box);
    }
    if (data.source === 'unavailable') {
      const n = document.createElement('div'); n.className = 'mm-note';
      n.textContent = 'The model list is not available from this machine, but you can still type a model name.';
      menu.appendChild(n);
    }
    // Every other setting the tool offers (thinking effort, permission mode, ...), as the tool lists it.
    for (const opt of data.options || []) {
      if (!opt.choices || !opt.choices.length) continue;
      const head = document.createElement('div'); head.className = 'mm-head'; head.textContent = opt.name;
      const row = document.createElement('div'); row.className = 'mm-row';
      const now = (s && s.opts && s.opts[opt.id]) || opt.current;
      for (const c of opt.choices) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'mm-pill' + (c.id === now ? ' on' : '');
        b.textContent = c.name;
        b.title = c.description || '';
        b.addEventListener('click', () => setField(opt.id, c.id === opt.current ? '' : c.id));
        row.appendChild(b);
      }
      menu.append(head, row);
    }

    const form = document.createElement('form'); form.className = 'mm-custom';
    form.innerHTML = '<input type="text" placeholder="Other model name, e.g. opus or a full id" spellcheck="false" autocomplete="off" autocapitalize="off"><button type="submit">Use</button>';
    const input = form.querySelector('input');
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const r = await setFromText(input.value);
      if (r && r.error) { input.setCustomValidity(r.error); input.reportValidity(); input.setCustomValidity(''); }
    });
    menu.appendChild(form);
    $('input-area').appendChild(menu);
    chip.setAttribute('aria-expanded', 'true');
  }
  chip.addEventListener('click', (e) => { e.stopPropagation(); openMenu(); });
  document.addEventListener('click', (e) => { if (menu && !menu.contains(e.target)) closeMenu(); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && menu) closeMenu(true); });

  setTimeout(sync, 300);
})();
