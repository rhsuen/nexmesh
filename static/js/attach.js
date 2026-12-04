// Image attachments for the next message: paste, drag and drop, or the attach button.
// The images go to the agent as ACP image blocks (base64); only tools that accept images use them.
(function () {
  'use strict';
  const IMAGES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp'];
  const AUDIO = ['audio/mpeg', 'audio/wav', 'audio/x-wav', 'audio/ogg', 'audio/mp4', 'audio/webm'];
  const TYPES = [...IMAGES, ...AUDIO];
  const MAX = 4;
  const MAX_BYTES = 5 * 1024 * 1024;
  const strip = document.getElementById('attach-strip');
  const input = document.getElementById('attach-input');
  const button = document.getElementById('attach-btn');
  const area = document.getElementById('input-area');
  const prompt = document.getElementById('prompt');
  let items = [];   // { mime, data, url }

  function render() {
    strip.replaceChildren();
    strip.hidden = items.length === 0;
    items.forEach((it, i) => {
      const box = document.createElement('div');
      box.className = 'attach-thumb';
      const isAudio = AUDIO.includes(it.mime);
      const img = document.createElement(isAudio ? 'div' : 'img');
      if (isAudio) { img.className = 'attach-audio'; img.textContent = '♪'; img.title = it.name || 'Audio'; }
      else { img.src = it.url; img.alt = 'Attached image'; }
      const x = document.createElement('button');
      x.type = 'button'; x.textContent = '×'; x.title = 'Remove'; x.setAttribute('aria-label', 'Remove image');
      x.addEventListener('click', () => { URL.revokeObjectURL(it.url); items.splice(i, 1); render(); });
      box.append(img, x);
      strip.appendChild(box);
    });
  }

  function toBase64(file) {
    return new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(String(r.result).split(',')[1] || '');
      r.onerror = reject;
      r.readAsDataURL(file);
    });
  }

  async function add(files) {
    for (const f of files) {
      if (items.length >= MAX) break;
      if (!TYPES.includes(f.type) || f.size > MAX_BYTES) continue;
      items.push({ mime: f.type, name: f.name, data: await toBase64(f), url: URL.createObjectURL(f) });
    }
    render();
  }

  button.addEventListener('click', () => input.click());
  input.addEventListener('change', () => { add([...input.files]); input.value = ''; });
  prompt.addEventListener('paste', (e) => {
    const files = [...(e.clipboardData ? e.clipboardData.files : [])].filter(f => TYPES.includes(f.type));
    if (files.length) { e.preventDefault(); add(files); }
  });
  area.addEventListener('dragover', (e) => {
    if ([...(e.dataTransfer ? e.dataTransfer.types : [])].includes('Files')) e.preventDefault();
  });
  area.addEventListener('drop', (e) => {
    const files = [...(e.dataTransfer ? e.dataTransfer.files : [])].filter(f => TYPES.includes(f.type));
    if (files.length) { e.preventDefault(); add(files); }
  });

  window.NexusAttach = {
    has: () => items.length > 0,
    // The images for the message being sent. They are cleared from the composer.
    take() {
      const taken = items.map(({ mime, data, url, name }) => ({ mime, data, url, name }));
      items = [];
      render();
      return taken;
    },
  };
})();
