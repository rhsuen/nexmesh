// The service worker's answer when the browser replaces a push subscription: node tests/sw_change.js <sw.js>
const fs = require('fs'), vm = require('vm');
const KEY = 'BEl62iUYgUivxIkv69yViEuiBIa-Ib9-SkvMeAtA3LFgDzkrxZJjSgSnfckjBJuBkr3qBUYIHBQFLXYp5Nksh8U';   // 87 characters: a public key
let failures = 0;
const check = (cond, what) => { if (!cond) { failures++; console.log('FAIL', what); } };

async function scenario(name, { key = KEY, subscribeFails = false, oldSub = { endpoint: 'https://push.example/old', toJSON() { return { endpoint: this.endpoint }; } }, hubDown = false }, expect) {
  const calls = [], listeners = {};
  const newSub = { endpoint: 'https://push.example/new', toJSON() { return { endpoint: this.endpoint, keys: {} }; } };
  const self = {
    addEventListener: (type, fn) => { listeners[type] = fn; },
    registration: { pushManager: { subscribe: async o => { calls.push(['subscribe', o.applicationServerKey.length]); if (subscribeFails) throw new Error('no'); return newSub; } } },
  };
  const fetchStub = async (url, opts) => {
    if (hubDown) throw new Error('hub down');
    calls.push([(opts && opts.method) || 'GET', url, opts && JSON.parse(opts.body).subscription.endpoint]);
    return { json: async () => ({ key }) };
  };
  vm.runInNewContext(fs.readFileSync(process.argv[2], 'utf8'), { self, fetch: fetchStub, atob, Uint8Array, URL, caches: {}, clients: {}, console });
  let waiting;
  await listeners['pushsubscriptionchange']({ oldSubscription: oldSub, waitUntil: p => { waiting = p; } });
  await waiting;                                   // it must not throw whatever happens
  expect(calls, name);
}

(async () => {
  await scenario('replaced', {}, (c, n) => {
    check(c[0][0] === 'GET' && c[0][1] === '/api/push/vapid-public-key', n + ': asks for the hub\'s current key');
    check(c[1][0] === 'subscribe' && c[1][1] === 65, n + ': subscribes with that key (65 bytes)');
    check(c[2][0] === 'POST' && c[2][1] === '/api/push/subscribe' && c[2][2] === 'https://push.example/new', n + ': tells the hub the new one');
    check(c[3][0] === 'POST' && c[3][1] === '/api/push/unsubscribe' && c[3][2] === 'https://push.example/old', n + ': the hub forgets the old one');
    check(c.length === 4, n + ': nothing else');
  });
  await scenario('no old subscription', { oldSub: null }, (c, n) => {
    check(c.filter(x => x[1] === '/api/push/unsubscribe').length === 0, n + ': nothing to forget');
    check(c.some(x => x[1] === '/api/push/subscribe'), n + ': still subscribes');
  });
  await scenario('hub has no key yet', { key: '' }, (c, n) => check(!c.some(x => x[0] === 'subscribe'), n + ': does not subscribe'));
  await scenario('browser refuses', { subscribeFails: true }, (c, n) => check(!c.some(x => x[1] === '/api/push/subscribe'), n + ': tells the hub nothing'));
  await scenario('hub unreachable', { hubDown: true }, (c, n) => check(c.length === 0, n + ': gives up quietly'));
  if (failures) process.exit(1);
  console.log('5 scenarios ok');
})();
