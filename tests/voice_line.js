// Which line of an answer is read aloud: node tests/voice_line.js
const fs = require('fs'), vm = require('vm');
const store = { 'nexmesh-speak': '1' };
const ctx = { window: {}, document: { getElementById: () => null }, navigator: {},
  localStorage: { getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); } } };
vm.runInNewContext(fs.readFileSync(__dirname + '/../static/js/voice.js', 'utf8'), ctx);
const say = ctx.window.NexusVoice.spokenLine;
let failures = 0;
const is = (got, want, what) => { if (got !== want) { failures++; console.log('FAIL', what, JSON.stringify(got), '!=', JSON.stringify(want)); } };

is(say('Done.\n\n🔊 I fixed the login bug and the tests pass.'), 'I fixed the login bug and the tests pass.', 'the marked line');
is(say('🔊 first\nmore text\n🔊 **second**'), 'second', 'the last marked line, without markdown');
is(say('已完成。\n\n🔊 登入的問題修好了，測試都通過'), '登入的問題修好了，測試都通過', 'Chinese');
is(say('I changed it.\n\n```js\nconst a = 1;\n```'), 'I changed it.', 'no mark: the last plain paragraph, not code');
is(say('Changes:\n- a\n- b'), '', 'no mark: a list is not read');
is(say('Edited src/app/main.py'), '', 'no mark: a file path is not read');
is(say('x'.repeat(300)), '', 'no mark: too long to read');
is(say(''), '', 'empty');
const H = ctx.window.NexusVoice.hint;
const hint = H('a');
is(hint.includes('end your reply'), true, 'hint asks for the mark when voice is on');
is(H('a'), hint, 'and again on the next message');
store['nexmesh-speak'] = '0';
const off = H('a');
is(off.includes('off now'), true, 'turned off: the chat that was asked is told once');
is(H('a'), '', 'then nothing');
is(H('b'), '', 'a chat never asked is told nothing');
store['nexmesh-speak'] = '1'; H('a'); store['nexmesh-speak'] = '0';
is(H('a'), off, 'on and off again: told again');
is(ctx.window.NexusVoice.strip('fix the login' + hint), 'fix the login', 'the voice note is left out of a message read back');
is(ctx.window.NexusVoice.strip('fix the login' + off), 'fix the login', 'so is the note that it is off');
is(ctx.window.NexusVoice.strip('plain message'), 'plain message', 'a plain message is untouched');

// ── commands that move between conversations ──
const nav = ctx.window.NexusVoice.parseNav;
const kind = (t, k, a) => { const r = nav(t); is(r && r.kind, k, 'nav kind of ' + t); if (a !== undefined) is(r && r.arg, a, 'nav arg of ' + t); };
kind('上一個對話', 'prev'); kind('回到剛剛那個', 'prev'); kind('切換到上一個對話。', 'prev'); kind('go back to the previous chat', 'prev');
kind('新對話', 'new'); kind('開一個新的對話', 'new'); kind('new chat', 'new');
kind('列出最近的對話', 'list'); kind('最近的對話', 'list');
kind('第二個', 'pick', 2); kind('第 1 個', 'pick', 1); kind('second one', 'pick', 2);
kind('切換到登入修正', 'goto', '登入修正'); kind('回到登入那個對話', 'goto', '登入'); kind('switch to the billing chat', 'goto', 'billing');
// ordinary talk with the agent is not a command
for (const t of ['幫我把登入修好', '上一個版本哪裡改壞了', 'please open the file', '新對話框的樣式要改成圓角', '我想回到上一個 commit', '']) is(nav(t), null, 'not a command: ' + t);

const rank = ctx.window.NexusVoice.rank;
const sess = [
  { id: 'a', title: '登入修正', workdir: '/home/u/app', messages: [{ role: 'user', text: '登入頁面壞掉了' }] },
  { id: 'b', title: 'New chat', workdir: '/home/u/billing-api', messages: [{ role: 'user', text: '幫我看帳單 API 為什麼回傳錯誤' }] },
  { id: 'c', title: '部署流程', workdir: '/home/u/infra', messages: [] },
];
is(rank(sess, '登入')[0].session.id, 'a', 'rank: by title');
is(rank(sess, '帳單')[0].session.id, 'b', 'rank: by the first message');
is(rank(sess, 'billing')[0].session.id, 'b', 'rank: by the folder name');
is(rank(sess, '完全無關的東西').length, 0, 'rank: nothing fits');
console.log(failures ? failures + ' failed' : 'ok');
process.exit(failures ? 1 : 0);
