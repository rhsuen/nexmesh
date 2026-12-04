// What the Machines dashboard needs to show a machine's load: where to ask for it, and how to write
// sizes and durations. The figures come from /api/machine/stats of the machine itself (through the hub
// for a remote one); an older agent has no such address and answers 404.
(function () {
  'use strict';

  function url(node) {
    return !node.id || node.id === 'local'
      ? '/api/machine/stats'
      : `/api/proxy/${encodeURIComponent(node.id)}/api/machine/stats`;
  }

  function bytes(n) {
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0;
    while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
    return `${n >= 100 || i === 0 ? Math.round(n) : n.toFixed(1)} ${units[i]}`;
  }

  // "13.1 of 32 GB": both in the unit of the whole
  function of(used, total) {
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0, t = total;
    while (t >= 1024 && i < units.length - 1) { t /= 1024; i++; }
    const fmt = n => { n /= 1024 ** i; return n >= 100 || i === 0 ? String(Math.round(n)) : n.toFixed(1).replace(/\.0$/, ''); };
    return `${fmt(used)} of ${fmt(total)} ${units[i]}`;
  }

  function duration(seconds) {
    const d = Math.floor(seconds / 86400), h = Math.floor(seconds % 86400 / 3600), m = Math.floor(seconds % 3600 / 60);
    return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
  }

  async function fetchStats(node, signal) {
    const res = await fetch(url(node), { signal });
    return res.ok ? res.json() : null;
  }

  window.NexusStats = { fetchStats, bytes, of, duration };
})();
