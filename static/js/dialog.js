// NexMesh's own confirm / alert / prompt. The browser's boxes look foreign next to the rest of the
// page (and on a phone they name the server's address in their title), so every question the page
// asks goes through here. Each returns a promise:
//   nexusConfirm(text, { ok, cancel, danger }) -> true / false
//   nexusAlert(text)                          -> undefined, once closed
//   nexusPrompt(text, value, { ok })           -> the typed text, or null if cancelled
// Escape or a click outside cancels. For a dangerous action the focus starts on Cancel, so a
// stray Enter does not delete anything.
(function () {
  'use strict';
  let open = null;   // one box at a time: a second request waits for the first

  function show(kind, text, opts) {
    opts = opts || {};
    const run = () => new Promise((resolve) => {
      const back = document.createElement('div');
      back.className = 'nx-dialog-back';
      const box = document.createElement('div');
      box.className = 'nx-dialog';
      box.setAttribute('role', kind === 'alert' ? 'alertdialog' : 'dialog');
      box.setAttribute('aria-modal', 'true');

      // the first line is the question, the rest is detail
      const lines = String(text || '').split('\n');
      const title = document.createElement('div');
      title.className = 'nx-dialog-title';
      title.id = 'nx-dialog-title-' + Date.now();
      title.textContent = lines.shift();
      box.setAttribute('aria-labelledby', title.id);
      box.appendChild(title);
      const rest = lines.join('\n').trim();
      if (rest) {
        const body = document.createElement('div');
        body.className = 'nx-dialog-body';
        body.textContent = rest;
        box.appendChild(body);
      }

      let input = null;
      if (kind === 'prompt') {
        input = document.createElement('input');
        input.type = 'text';
        input.className = 'nx-dialog-input';
        input.value = opts.value || '';
        input.spellcheck = false;
        input.autocomplete = 'off';
        input.setAttribute('autocapitalize', 'off');
        input.setAttribute('aria-labelledby', title.id);
        box.appendChild(input);
      }

      const row = document.createElement('div');
      row.className = 'nx-dialog-actions';
      let cancelBtn = null;
      if (kind !== 'alert') {
        cancelBtn = document.createElement('button');
        cancelBtn.type = 'button';
        cancelBtn.className = 'nx-dialog-btn';
        cancelBtn.textContent = opts.cancel || 'Cancel';
        row.appendChild(cancelBtn);
      }
      const okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = 'nx-dialog-btn primary' + (opts.danger ? ' danger' : '');
      okBtn.textContent = opts.ok || 'OK';
      row.appendChild(okBtn);
      box.appendChild(row);
      back.appendChild(box);

      const before = document.activeElement;
      function finish(value) {
        document.removeEventListener('keydown', onKey, true);
        back.remove();
        if (before && before.focus && document.contains(before)) { try { before.focus({ preventScroll: true }); } catch (_) {} }
        resolve(value);
      }
      const cancelValue = kind === 'confirm' ? false : (kind === 'prompt' ? null : undefined);
      const okValue = () => (kind === 'confirm' ? true : (kind === 'prompt' ? input.value : undefined));
      function onKey(e) {
        if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); finish(cancelValue); }
        else if (e.key === 'Enter' && e.target === input) { e.preventDefault(); finish(okValue()); }
        else if (e.key === 'Tab') {
          // keep the focus inside the box
          const items = [...box.querySelectorAll('input, button')];
          const i = items.indexOf(document.activeElement);
          const next = e.shiftKey ? (i <= 0 ? items.length - 1 : i - 1) : (i === items.length - 1 ? 0 : i + 1);
          e.preventDefault();
          items[next].focus();
        }
      }
      okBtn.addEventListener('click', () => finish(okValue()));
      if (cancelBtn) cancelBtn.addEventListener('click', () => finish(cancelValue));
      back.addEventListener('click', (e) => { if (e.target === back) finish(cancelValue); });
      document.addEventListener('keydown', onKey, true);

      document.body.appendChild(back);
      if (input) { input.focus(); input.select(); }
      else (opts.danger && cancelBtn ? cancelBtn : okBtn).focus();
    });
    const next = (open || Promise.resolve()).then(run);
    open = next;
    return next;
  }

  // Copy text. Over plain http (a Tailscale address) the page is not a "secure context" and the
  // browser leaves out navigator.clipboard entirely, so fall back to the old way. Resolves with
  // whether it worked.
  window.nexusCopy = function (text) {
    const fallback = () => {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0';
      document.body.appendChild(ta);
      ta.select();
      let ok = false;
      try { ok = document.execCommand('copy'); } catch (_) {}
      ta.remove();
      return ok;
    };
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).then(() => true, () => fallback());
    }
    return Promise.resolve(fallback());
  };

  window.nexusConfirm = (text, opts) => show('confirm', text, opts);
  window.nexusAlert = (text, opts) => show('alert', text, opts);
  window.nexusPrompt = (text, value, opts) => show('prompt', text, Object.assign({}, opts, { value }));
})();
