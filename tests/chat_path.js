// Which `code` in an answer is a path that opens in Files: node tests/chat_path.js
const fs = require('fs'), vm = require('vm');
const src = fs.readFileSync(__dirname + '/../static/js/index.js', 'utf8');
const start = src.indexOf('const CHAT_PATH_EXT'), end = src.indexOf('const chatPathSeen');
const ctx = {};
vm.runInNewContext(src.slice(start, end) + '\nthis.chatPathOf = chatPathOf;', ctx);
let failures = 0;
const is = (got, want) => { if (got !== want) { failures++; console.log('FAIL', JSON.stringify(got), '!=', JSON.stringify(want)); } };
for (const [t, want] of [
  ['static/js/index.js', 'static/js/index.js'], ['static/js/index.js:2533', 'static/js/index.js'],
  ['/home/ubuntu/nexmesh-demo.mp4', '/home/ubuntu/nexmesh-demo.mp4'], ['~/projects', '~/projects'], ['~', '~'],
  ['./tests/', './tests/'], ['main.py', 'main.py'], ['README.zh-TW.md', 'README.zh-TW.md'], ['docs/images/', 'docs/images/'],
  ['/api/chat', ''], ['https://github.com/x/y', ''], ['git push origin HEAD:main', ''], ['node.js', ''],
  ['e.g.', ''], ['v1.2', ''], ['foo', ''], ['a/b', 'a/b'], ['$HOME/x', ''], ['localStorage.getItem', ''],
  ['tests/test_push.py::test_describe', ''], ['1/2', ''], ['Next.js', ''],
]) is(ctx.chatPathOf(t), want);
if (failures) { console.log(failures + ' failed'); process.exit(1); } else console.log('ok');
