// Appearance: day or night, switched by the header button. The choice is remembered;
// the first visit starts from the system setting. Loaded in <head> so the right
// colours are set before the first paint.
(function () {
  'use strict';
  var KEY = 'nexus_theme';
  var root = document.documentElement;
  // The button is a switch named "Dark mode": its state is on or off, so it can't be read as
  // either "this is day" or "go to day". On the desktop only the icon shows: a moon in the day,
  // a sun at night, i.e. what a click brings.
  var MOON = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.8A9 9 0 1111.2 3a7 7 0 009.8 9.8z"/></svg>';
  var SUN = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>';
  var CHROME = { light: '#f2eee6', dark: '#1e2127' };  // browser bar colour

  function initial() {
    try {
      var v = localStorage.getItem(KEY);
      if (v === 'light' || v === 'dark') return v;
    } catch (e) {}
    return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  var mode = initial();

  function apply() {
    root.setAttribute('data-theme', mode);
    root.setAttribute('data-theme-mode', mode);
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', CHROME[mode]);
    try { window.dispatchEvent(new CustomEvent('nexmesh-theme', { detail: mode })); } catch (e) {}   // lets the terminal change its colours
    var btn = document.getElementById('theme-btn');
    if (btn) {
      btn.setAttribute('aria-checked', mode === 'dark' ? 'true' : 'false');
      btn.title = mode === 'dark' ? 'Switch to day colours' : 'Switch to night colours';
      var icon = btn.querySelector('.theme-icon');
      if (icon) icon.innerHTML = mode === 'dark' ? SUN : MOON;
    }
  }

  function toggle() {
    mode = mode === 'dark' ? 'light' : 'dark';
    try { localStorage.setItem(KEY, mode); } catch (e) {}
    apply();
  }

  apply();
  document.addEventListener('DOMContentLoaded', function () {
    var btn = document.getElementById('theme-btn');
    if (btn) btn.addEventListener('click', toggle);
    apply();
  });
  window.NexusTheme = { toggle: toggle, mode: function () { return mode; } };
})();
