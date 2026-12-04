// "Notifications": a switch in the sidebar that lets this device hear from NexMesh when a task finishes,
// even with the page closed. Turning it on asks the browser for permission, subscribes this device to
// the hub's push service, hands the subscription to the hub and sends a test, so it can be seen to work.
// Browsers only allow this on a secure (https) address, and an iPhone only for an app on the Home Screen;
// when that is the reason it is not working, the switch says so.
(function () {
  'use strict';
  const btn = document.getElementById('dock-notify');
  if (!btn) return;
  const label = btn.querySelector('span');
  const secure = window.isSecureContext;
  const can = secure && 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
  const ios = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  const standalone = window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
  let on = false;                       // known before a click: the browser wants the permission asked inside the tap
  const FLAG = 'nexmesh-notify';        // set once this device turned notifications on here
  let busy = false;                     // a second tap while the first is still working would subscribe and test twice

  function toBytes(b64) {
    const text = atob((b64 + '='.repeat((4 - b64.length % 4) % 4)).replace(/-/g, '+').replace(/_/g, '/'));
    return Uint8Array.from(text, c => c.charCodeAt(0));
  }
  function same(a, b) {
    if (!a || a.byteLength !== b.length) return false;
    return new Uint8Array(a).every((v, i) => v === b[i]);
  }

  async function subscription() {
    const reg = await navigator.serviceWorker.ready;
    return reg.pushManager.getSubscription();
  }

  async function show() {
    on = false;
    if (can && Notification.permission === 'granted') {
      try { on = !!(await subscription()); } catch (_) { /* leave it off */ }
    }
    btn.classList.toggle('on', on);
    btn.setAttribute('aria-pressed', String(on));
    label.textContent = on ? 'Notifications: on' : 'Notifications';
  }

  // why notifications cannot be had here, or '' when they can
  function problem() {
    if (!secure) return 'Notifications need a secure (https) address.\nOpen NexMesh through its https address, for example the one that "tailscale serve" gives it.';
    if (ios && !standalone) return 'On an iPhone or iPad, add NexMesh to the Home Screen first.\nTap Share, then Add to Home Screen, and open NexMesh from there. This needs iOS 16.4 or later.';
    if (!can) return 'This browser cannot receive notifications.';
    if (Notification.permission === 'denied') return 'Notifications are blocked for this site.\nAllow them in the browser settings, then try again.';
    return '';
  }

  // this device subscribed with the hub's current key, and the hub told about it
  async function subscribeHere(key) {
    const wanted = toBytes(key);
    const reg = await navigator.serviceWorker.ready;
    let sub = await reg.pushManager.getSubscription();
    if (sub && !same(sub.options && sub.options.applicationServerKey, wanted)) {
      await sub.unsubscribe();                                        // made with another key: it would be turned away
      sub = null;
    }
    sub = sub || await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: wanted });
    const saved = await fetch('/api/push/subscribe', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ subscription: sub.toJSON() }),
    });
    if (!saved.ok) throw new Error('the hub answered ' + saved.status);
    return sub;
  }

  async function hubKey() {
    return (await (await fetch('/api/push/vapid-public-key')).json()).key || '';
  }

  async function turnOn() {
    const answer = await Notification.requestPermission();          // first, while the tap still counts
    if (answer !== 'granted') {
      await nexusAlert('Notifications were not allowed.\nYou can allow them in the browser settings.');
      return;
    }
    const key = await hubKey();
    if (!key) { await nexusAlert('This NexMesh has no push key yet.\nRestart it, then try again.'); return; }
    await subscribeHere(key);
    localStorage.setItem(FLAG, '1');
    const test = await fetch('/api/push/test', { method: 'POST' }).then(r => r.json()).catch(() => null);
    // The test notification itself is the confirmation; a window is only for when it did not arrive
    if (!(test && test.ok)) {
      await nexusAlert('Notifications are on for this device,\nbut the test could not be delivered. The hub log (nexmesh.push) says why.');
    }
  }

  // Opened with notifications turned on earlier: if the browser dropped or replaced the subscription, or the
  // hub lost it, subscribe again quietly (the permission is already given, so nothing is asked).
  async function heal() {
    if (!can || Notification.permission !== 'granted' || localStorage.getItem(FLAG) !== '1') return;
    try {
      const key = await hubKey();
      if (key) await subscribeHere(key);
    } catch (_) { /* the next time the page is opened */ }
  }

  async function turnOff() {
    localStorage.removeItem(FLAG);
    const sub = await subscription();
    if (!sub) return;
    await fetch('/api/push/unsubscribe', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ subscription: sub.toJSON() }),
    }).catch(() => {});
    await sub.unsubscribe();
  }

  btn.addEventListener('click', async () => {
    if (busy) return;
    busy = true;
    try {
      if (!on) {
        const why = problem();
        if (why) { await nexusAlert(why); return; }
      }
      try { await (on ? turnOff() : turnOn()); }
      catch (e) { await nexusAlert('Could not change notifications.\n' + (e && e.message || e)); }
      await show();
    } finally {
      busy = false;
    }
  });

  heal().then(show);
})();
