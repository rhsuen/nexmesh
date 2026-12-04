// Phones and tablets: everything that is not the chat itself lives in the left drawer
// (like Claude, ChatGPT and Gemini). The elements are the same ones the desktop uses;
// this script only moves them into the drawer or the top bar and back.
(function () {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const MOBILE = window.matchMedia('not all and (min-width: 1000px) and (pointer: fine)');

  // where each moved element lives on the desktop, so it can go back
  const homes = {};
  function remember(id) {
    const el = $(id);
    homes[id] = { parent: el.parentNode, next: el.nextSibling };
  }
  ['theme-btn'].forEach(remember);

  function moveTo(id, parent, before) {
    const el = $(id);
    if (el.parentNode !== parent) parent.insertBefore(el, before || null);
  }
  function restore(id) {
    const h = homes[id];
    const el = $(id);
    if (h.next && h.next.parentNode === h.parent) h.parent.insertBefore(el, h.next);
    else h.parent.appendChild(el);
  }

  function layout() {
    if (MOBILE.matches) {
      moveTo('theme-btn', $('sidebar-foot'));
    } else {
      ['theme-btn'].forEach(restore);
      closeDrawer();
    }
  }

  function openDrawer() {
    if (!MOBILE.matches) return;
    $('sidebar').classList.add('open');
    $('sidebar-overlay').classList.add('open');
    $('menu-btn').setAttribute('aria-expanded', 'true');
    // the drawer opens on the project list, as the old "Chats" button did
    if (typeof openSidebar === 'function') openSidebar();
  }
  function closeDrawer() {
    $('menu-btn').setAttribute('aria-expanded', 'false');
    if (typeof closeSidebar === 'function') closeSidebar();
  }

  $('menu-btn').addEventListener('click', openDrawer);
  // a new chat in the same place: what /clear does
  function newChat() {
    if (!window.tryLocalCommand) return;
    window.tryLocalCommand('/clear');
    closeDrawer();
    const p = $('prompt');
    if (p) p.focus();
  }
  $('new-chat-btn').addEventListener('click', newChat);
  $('dock-new').addEventListener('click', newChat);
  // choosing a tool closes the drawer so the tool is what you see
  $('sidebar-dock').addEventListener('click', (e) => {
    if (MOBILE.matches && e.target.closest('.dock-btn')) setTimeout(closeDrawer, 0);
  });
  // swipe the drawer shut
  let x0 = null;
  $('sidebar').addEventListener('touchstart', (e) => { x0 = e.touches[0].clientX; }, { passive: true });
  $('sidebar').addEventListener('touchend', (e) => {
    if (x0 !== null && MOBILE.matches && x0 - e.changedTouches[0].clientX > 70) closeDrawer();
    x0 = null;
  }, { passive: true });

  // the top bar names the chat you are in
  function syncTitle() {
    if (typeof updateHeaderTitle === 'function') updateHeaderTitle();
  }
  for (const name of ['renderSessionList', 'updateUIForSession', 'renderMessages']) {
    const original = window[name];
    if (typeof original !== 'function') continue;
    window[name] = function () { const r = original.apply(this, arguments); syncTitle(); return r; };
  }

  MOBILE.addEventListener('change', layout);
  layout();
  syncTitle();
})();
