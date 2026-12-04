// "Machines": every machine of this NexMesh at a glance, with its processor, memory, disk and graphics
// card as bars, a short trend of the processor and a verdict (healthy, busy, needs attention). The
// figures are asked for every few seconds while it is open and not at all otherwise; the trend is
// kept only in the page, so it starts over when the page is reloaded.
(function () {
  'use strict';
  const EVERY = 5000;
  const KEEP = 60;                       // samples of trend: five minutes
  const WARM = 80, HOT = 90;             // memory and disk: running out is what makes programs fail
  const FEW_GB = 5 * 1024 ** 3;          // a disk with less than this left is in trouble whatever its percentage
  const TOO_HOT = 85;                    // degrees, processor or graphics card
  const BUSY_FOR = 12;                   // samples (a minute) the processor must stay above HOT to count as busy
  let open = null;                       // the dialog's close function while it is showing

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  // the address without what is the same everywhere: the scheme and the usual port
  function where(address) {
    try { const u = new URL(address); return u.hostname + (u.port && u.port !== '8089' ? ':' + u.port : ''); }
    catch (_) { return address; }
  }

  const level = pct => (pct >= HOT ? ' hot' : pct >= WARM ? ' warm' : '');

  // [level, what]: why a machine is not simply healthy. Heavy use of the processor or the graphics card
  // is what they are for, so only memory, disk, heat and a processor busy for a whole minute count.
  function verdict(s, cpuRecent) {
    const hot = [], warm = [];
    const pct = (label, value, extra) => (value >= HOT ? hot : warm).push(`${label} ${Math.round(value)}%${extra || ''}`);
    if (s.memory.percent >= WARM) pct('RAM', s.memory.percent);
    if (s.disk.total - s.disk.used < FEW_GB) hot.push('Disk almost full');
    else if (s.disk.percent >= WARM) pct('Disk', s.disk.percent);
    if (s.temp != null && s.temp >= TOO_HOT) hot.push(`CPU ${s.temp}°C`);
    for (const g of s.gpus || []) {
      if (g.temp >= TOO_HOT) hot.push(`GPU ${g.temp}°C`);
      else if (g.memory_percent >= 95) warm.push('GPU memory full');
    }
    if (s.swap && s.swap.total && s.swap.percent >= 50) warm.push('Swap in use');
    const recent = cpuRecent.slice(-BUSY_FOR);
    if (recent.length >= BUSY_FOR && recent.every(v => v >= HOT)) warm.push('CPU busy');
    if (hot.length) return ['hot', hot[0], hot.concat(warm)];
    if (warm.length) return ['warm', warm[0], warm];
    return ['ok', 'Healthy', []];
  }

  function row(label, pct, detail, alarm = true) {
    const r = el('div', 'dash-row');
    r.appendChild(el('span', 'dash-label', label));
    const bar = el('span', 'dash-bar');
    const fill = el('span', 'dash-fill' + (alarm ? level(pct) : ''));
    fill.style.width = Math.max(0, Math.min(100, pct)) + '%';
    bar.appendChild(fill);
    r.appendChild(bar);
    r.appendChild(el('span', 'dash-pct', Math.round(pct) + '%'));
    if (detail instanceof Node) r.appendChild(detail); else if (detail) r.appendChild(el('span', 'dash-detail', detail));
    return r;
  }

  function trend(points) {
    const NS = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('viewBox', '0 0 100 22');
    svg.setAttribute('preserveAspectRatio', 'none');
    svg.setAttribute('class', 'dash-trend');
    svg.setAttribute('aria-label', 'Processor use over the last minutes');
    const base = document.createElementNS(NS, 'line');          // a faint floor, so the space reads as a chart before it has data
    base.setAttribute('x1', '0'); base.setAttribute('x2', '100'); base.setAttribute('y1', '21'); base.setAttribute('y2', '21');
    base.setAttribute('class', 'dash-base');
    svg.appendChild(base);
    if (points.length > 1) {
      const step = 100 / (points.length - 1);          // all the samples so far, across the whole width
      const line = document.createElementNS(NS, 'polyline');
      line.setAttribute('points', points.map((v, i) => `${(i * step).toFixed(1)},${(21 - Math.min(100, v) / 100 * 20).toFixed(1)}`).join(' '));
      svg.appendChild(line);
    }
    return svg;
  }

  function card(node, stats, points) {
    const S = window.NexusStats;
    const offline = node.status === 'offline';
    const box = el('div', 'dash-card' + (offline ? ' off' : ''));
    const head = el('div', 'dash-head');
    head.appendChild(el('span', 'node-dot' + (offline ? ' offline' : '')));
    const names = el('div', 'dash-names');
    names.appendChild(el('div', 'dash-name', node.name));
    names.appendChild(el('div', 'dash-where', node.url ? where(node.url) : 'This machine'));
    head.appendChild(names);
    if (offline) head.appendChild(el('span', 'dash-badge off', 'Offline'));
    else if (stats) {
      const [cls, text, all] = verdict(stats, points);
      const badge = el('span', 'dash-badge ' + cls, text);
      if (all.length) badge.title = all.join(' · ');
      head.appendChild(badge);
    }
    box.appendChild(head);
    if (offline) return box;
    if (!stats) { box.appendChild(el('div', 'dash-none', 'No figures from this machine. Update it to see them.')); return box; }

    box.appendChild(row('CPU', stats.cpu.percent, trend(points), false));
    box.appendChild(row('RAM', stats.memory.percent, S.of(stats.memory.used, stats.memory.total)));
    box.appendChild(row('Disk', stats.disk.percent, S.of(stats.disk.used, stats.disk.total)));
    (stats.gpus || []).forEach(g => box.appendChild(row('GPU', g.percent,
      `${g.name.replace(/^NVIDIA (GeForce )?/, '')} · ${S.of(g.memory_used, g.memory_total)} · ${g.temp}°C`, false)));
    const bits = [`${stats.cpu.cores} cores`];
    if (stats.cpu.load && stats.cpu.load.length) bits.push(`load ${stats.cpu.load.join(' ')}`);
    bits.push(`up ${S.duration(stats.uptime)}`);
    if (stats.temp != null) bits.push(`${stats.temp}°C`);
    box.appendChild(el('div', 'dash-foot', bits.join(' · ')));
    return box;
  }

  function show() {
    if (open) return;
    const history = new Map();           // machine id -> recent processor percentages
    const stop = new AbortController();
    let timer = 0;

    const back = el('div', 'nx-dialog-back dash-back');
    const box = el('div', 'nx-dialog dash');
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-modal', 'true');
    box.setAttribute('aria-labelledby', 'dash-title');
    const head = el('div', 'dash-top');
    const title = el('div', 'nx-dialog-title', 'Machines');
    title.id = 'dash-title';
    const summary = el('span', 'dash-summary');
    const close = el('button', 'dash-close', '✕');
    close.type = 'button';
    close.setAttribute('aria-label', 'Close');
    head.append(title, summary, close);
    const grid = el('div', 'dash-grid');
    grid.setAttribute('aria-live', 'off');
    box.append(head, grid);
    back.appendChild(box);
    document.body.appendChild(back);
    close.focus();

    function finish() {
      stop.abort(); clearTimeout(timer);
      document.removeEventListener('keydown', onKey, true);
      back.remove();
      open = null;
    }
    function onKey(e) { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); finish(); } }
    close.addEventListener('click', finish);
    back.addEventListener('click', e => { if (e.target === back) finish(); });
    document.addEventListener('keydown', onKey, true);
    open = finish;

    async function refresh() {
      let nodes = null;
      try {
        const res = await fetch('/api/nodes', { signal: stop.signal });
        if (res.ok) nodes = (await res.json()).nodes || [];
      } catch (_) { /* keep what is shown */ }
      if (stop.signal.aborted) return;
      if (nodes) {
        const got = await Promise.all(nodes.map(async n => {
          if (n.status === 'offline') return null;
          try { return await window.NexusStats.fetchStats(n, stop.signal); } catch (_) { return null; }
        }));
        if (stop.signal.aborted) return;
        const cards = nodes.map((n, i) => {
          const list = history.get(n.id) || [];
          if (got[i]) { list.push(got[i].cpu.percent); if (list.length > KEEP) list.shift(); history.set(n.id, list); }
          return card(n, got[i], list);
        });
        grid.replaceChildren(...cards);
        const online = nodes.filter(n => n.status !== 'offline').length;
        const attention = got.filter((s, i) => s && verdict(s, history.get(nodes[i].id) || [])[0] === 'hot').length;
        summary.textContent = `${online} of ${nodes.length} online` + (attention ? ` · ${attention} need${attention === 1 ? 's' : ''} attention` : '');
        summary.className = 'dash-summary' + (attention ? ' hot' : '');
      }
      timer = setTimeout(refresh, EVERY);
    }
    refresh();
  }

  window.openDashboard = show;
  window.NexusDashboard = { verdict };
  document.addEventListener('click', e => {
    if (!e.target.closest('#dock-machines')) return;
    e.preventDefault();
    const side = document.getElementById('sidebar');
    if (side && side.classList.contains('open')) document.getElementById('sidebar-overlay')?.click();   // a phone's menu closes first
    show();
  });
})();
