// Whether the service worker shows a notification when a push arrives: node tests/sw_push.js <sw.js>
const fs = require('fs'), vm = require('vm');
let failures = 0;
const check = (cond, what) => { if (!cond) { failures++; console.log('FAIL', what); } };

async function shown(windows, payload) {
  const listeners = {}, notes = [];
  const self = { addEventListener: (t, f) => { listeners[t] = f; }, registration: { showNotification: async (title, o) => { notes.push([title, o]); } } };
  const clients = { matchAll: async () => windows, claim() {} };
  vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), { self, clients, fetch: async () => ({}), caches: {}, URL, atob, Uint8Array, console });
  let waiting;
  listeners['push']({ data: { json: () => payload }, waitUntil: p => { waiting = p; } });
  await waiting;
  return notes;
}
const done = { title: 'proj · host', body: 'finished', tag: 'task-1' };

(async () => {
  check((await shown([], done)).length === 1, 'no window open: notify');
  check((await shown([{ visibilityState: 'hidden', focused: false }], done)).length === 1, 'window in the background: notify');
  check((await shown([{ visibilityState: 'visible', focused: false }], done)).length === 1, 'visible but not focused: notify');
  check((await shown([{ visibilityState: 'visible', focused: true }], done)).length === 0, 'looking at it: stay quiet');
  check((await shown([{ visibilityState: 'visible', focused: true }], { title: 'NexMesh', body: 'on', tag: 'test' })).length === 1, 'the test notification is always shown');
  const n = await shown([], done);
  check(n[0][1].tag === 'task-1' && n[0][1].badge.endsWith('badge-96.png'), 'tag and badge kept');
  console.log(failures ? failures + ' failed' : 'ok');
  process.exit(failures ? 1 : 0);
})();
