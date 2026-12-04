// Runs the Machines dashboard's verdict against typical machines: node tests/dashboard_verdict.js
const fs = require('fs'), path = require('path'), vm = require('vm');
const win = {}; const ctx = { window: win, document: { addEventListener() {} }, Node: function () {} };
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '..', 'static', 'js', 'dashboard.js'), 'utf8'), ctx);
const GB = 1024 ** 3;
const S = (o = {}) => ({ cpu: { percent: 10 }, memory: { percent: 40 }, swap: { total: 0, percent: 0 },
  disk: { total: 500 * GB, used: 100 * GB, percent: 20 }, temp: null, gpus: [], ...o });
const v = (s, hist = []) => win.NexusDashboard.verdict(s, hist);
const cases = [
  ['idle machine',               v(S()),                                              'ok',   'Healthy'],
  ['CPU 99% right now',          v(S({ cpu: { percent: 99 } })),                      'ok',   'Healthy'],
  ['CPU 99% for a whole minute', v(S({ cpu: { percent: 99 } }), Array(12).fill(99)),  'warm', 'CPU busy'],
  ['CPU 99% for 5 samples',      v(S({ cpu: { percent: 99 } }), Array(5).fill(99)),   'ok',   'Healthy'],
  ['GPU training 96%',           v(S({ gpus: [{ percent: 96, memory_percent: 60, temp: 74 }] })), 'ok', 'Healthy'],
  ['GPU memory 97%',             v(S({ gpus: [{ percent: 50, memory_percent: 97, temp: 60 }] })), 'warm', 'GPU memory full'],
  ['GPU 88 degrees',             v(S({ gpus: [{ percent: 50, memory_percent: 10, temp: 88 }] })), 'hot', 'GPU 88°C'],
  ['RAM 82%',                    v(S({ memory: { percent: 82 } })),                   'warm', 'RAM 82%'],
  ['RAM 93%',                    v(S({ memory: { percent: 93 } })),                   'hot',  'RAM 93%'],
  ['disk 92%, 40 GB left',       v(S({ disk: { total: 500 * GB, used: 460 * GB, percent: 92 } })), 'hot', 'Disk 92%'],
  ['disk 60%, 3 GB left',        v(S({ disk: { total: 8 * GB, used: 5 * GB, percent: 60 } })),     'hot', 'Disk almost full'],
  ['disk 85%',                   v(S({ disk: { total: 500 * GB, used: 425 * GB, percent: 85 } })), 'warm', 'Disk 85%'],
  ['CPU 90 degrees',             v(S({ temp: 90 })),                                  'hot',  'CPU 90°C'],
  ['swap 70%',                   v(S({ swap: { total: 2 * GB, percent: 70 } })),      'warm', 'Swap in use'],
];
let bad = 0;
for (const [name, [level, text], want, wantText] of cases) {
  const ok = level === want && text === wantText;
  if (!ok) { bad++; console.log(`FAIL ${name}: got ${level} "${text}", wanted ${want} "${wantText}"`); }
}
if (bad) process.exit(1);
console.log(`${cases.length} cases ok`);
