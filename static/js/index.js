const NEXMESH_HOME = (window.NEXMESH_CONFIG && window.NEXMESH_CONFIG.defaultWorkdir) || '~';
const EMPTY_HTML = `
  <div class="empty-state">
    <div class="empty-title"><img class="empty-logo" src="/static/icons/icon-192.png" width="32" height="32" alt=""><span>Have a good day.</span></div>
  </div>
`;
// Shown while the chat on screen is still being read. It carries .empty-state too, so the code
// that clears the placeholder before a send clears this as well.
const LOADING_HTML = `
  <div class="empty-state loading-state" role="status" aria-live="polite">
    <div class="loading-label">Loading…</div>
  </div>
`;

// ── Syntax highlighting + marked setup ──
if (typeof hljs !== 'undefined' && typeof marked !== 'undefined') {
  hljs.registerLanguage && hljs.configure({ ignoreUnescapedHTML: true });
  marked.use({
    renderer: {
      // marked 9 passes (code, infostring); newer versions pass one token object.
      code(codeOrToken, infostring) {
        const isToken = codeOrToken !== null && typeof codeOrToken === 'object';
        const text = String(isToken ? codeOrToken.text : codeOrToken);
        const lang = ((isToken ? codeOrToken.lang : infostring) || '').match(/\S*/)[0];
        const language = lang && hljs.getLanguage(lang) ? lang : null;
        const highlighted = language
          ? hljs.highlight(text, { language, ignoreIllegals: true }).value
          : (typeof hljs.highlightAuto === 'function' ? hljs.highlightAuto(text).value : escHtmlRaw(text));
        const cls = language ? ` class="hljs language-${language}"` : ' class="hljs"';
        return `<pre><code${cls}>${highlighted}</code></pre>`;
      }
    }
  });
}
function escHtmlRaw(s) {
  return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
}
// ── Code wrapping ──
// Long lines either wrap (the default on a phone) or scroll sideways. One switch, remembered,
// shared by chat code blocks and the file viewer.
const CODE_WRAP_KEY = 'nexus_code_wrap';
function codeWrapMode() {
  try { const v = localStorage.getItem(CODE_WRAP_KEY); if (v === 'on' || v === 'off') return v; } catch (_) {}
  return window.matchMedia && window.matchMedia('(max-width: 700px)').matches ? 'on' : 'off';
}
function applyCodeWrap(mode) {
  document.documentElement.setAttribute('data-wrap', mode);
  document.querySelectorAll('.code-wrap-btn, #file-wrap-btn').forEach(b => {
    b.classList.toggle('on', mode === 'on');
    b.setAttribute('aria-pressed', mode === 'on' ? 'true' : 'false');
    b.title = mode === 'on' ? 'Long lines wrap. Tap to scroll sideways instead' : 'Long lines scroll sideways. Tap to wrap them';
  });
}
function toggleCodeWrap() {
  const next = document.documentElement.getAttribute('data-wrap') === 'on' ? 'off' : 'on';
  try { localStorage.setItem(CODE_WRAP_KEY, next); } catch (_) {}
  applyCodeWrap(next);
}
applyCodeWrap(codeWrapMode());

function addCodeCopyButton(pre) {
  // a tool's diff is a <pre> too, but it scrolls in its own box and its text carries the +/-
  // markers; the buttons there had no box to sit in and floated over the top bar
  if (pre.classList.contains('diff-body')) return;
  if (pre.querySelector('.code-copy-btn')) return;
  const btn = document.createElement('button');
  btn.className = 'code-copy-btn';
  btn.textContent = 'Copy';
  btn.addEventListener('click', e => {
    e.stopPropagation();
    const code = pre.querySelector('code');
    const text = code ? code.textContent : pre.textContent;
    const finish = () => {
      btn.textContent = 'Copied'; btn.classList.add('copied');
      setTimeout(() => { btn.textContent = 'Copy'; btn.classList.remove('copied'); }, 2000);
    };
    nexusCopy(text).then(finish);
  });
  pre.appendChild(btn);
  const wrapBtn = document.createElement('button');
  wrapBtn.className = 'code-wrap-btn';
  wrapBtn.textContent = 'Wrap';
  wrapBtn.addEventListener('click', e => { e.stopPropagation(); toggleCodeWrap(); });
  pre.appendChild(wrapBtn);
  applyCodeWrap(document.documentElement.getAttribute('data-wrap') || codeWrapMode());
}
function addCodeCopyButtons(container) {
  container.querySelectorAll('pre').forEach(addCodeCopyButton);
}
// Called for every markdown block that is final while a reply streams in.
function decorateStreamedBlock(el) {
  if (el.tagName === 'PRE') addCodeCopyButton(el);
  else if (el.querySelectorAll) el.querySelectorAll('pre').forEach(addCodeCopyButton);
}

const messagesEl    = document.getElementById("messages");
const promptEl      = document.getElementById("prompt");
const sendBtn       = document.getElementById("send-btn");
const statusEl      = document.getElementById("status");
const workdirEl     = document.getElementById("workdir");
const contextSummaryEl = document.getElementById("context-summary");
const NEXMESH_HOST_NAME = (window.NEXMESH_CONFIG && window.NEXMESH_CONFIG.hostname) || 'Local';

let sessions = [];
let currentLocalId = null;
let sessionId = "";
let pageHiding = false;
let appViewportRaf = 0;

function getViewportMetrics() {
  let top = 0;
  let height = Math.max(0, window.innerHeight);
  const vk = navigator.virtualKeyboard;
  const kbHeight = vk?.boundingRect?.height || 0;
  if (kbHeight > 0) {
    return {
      top: 0,
      height: Math.max(0, window.innerHeight - kbHeight),
    };
  }
  if (window.visualViewport) {
    const vv = window.visualViewport;
    top = Math.max(0, vv.offsetTop);
    height = Math.max(0, vv.height);
  }
  return { top, height };
}

function applyAppViewport() {
  const { height } = getViewportMetrics();
  document.documentElement.style.setProperty('--app-viewport-height', `${height}px`);
  if (document.activeElement === promptEl) {
    requestAnimationFrame(scrollBottom);
  }
}

function updateAppViewport() {
  if (appViewportRaf) cancelAnimationFrame(appViewportRaf);
  appViewportRaf = requestAnimationFrame(() => {
    appViewportRaf = 0;
    applyAppViewport();
  });
}

function bindAppViewport() {
  try {
    if (navigator.virtualKeyboard) {
      navigator.virtualKeyboard.overlaysContent = true;
    }
  } catch(_) {}
  updateAppViewport();
  if (window.visualViewport) {
    window.visualViewport.addEventListener('resize', updateAppViewport);
    window.visualViewport.addEventListener('scroll', updateAppViewport);
  }
  if (navigator.virtualKeyboard) {
    navigator.virtualKeyboard.addEventListener('geometrychange', updateAppViewport);
  }
  window.addEventListener('resize', updateAppViewport);
}

// ── Per-session runtime state (supports concurrent sessions) ──
const sessState = new Map();
// sessState[localId] = { running, abortCtrl, procId, streamId, userStopped }

function getSS(id) {
  if (!sessState.has(id)) {
    sessState.set(id, { running: false, abortCtrl: null, procId: null, streamId: 0, userStopped: false });
  }
  return sessState.get(id);
}

// Shortcuts for current session (read-only convenience)
function running()     { return getSS(currentLocalId).running; }
function abortCtrl()   { return getSS(currentLocalId).abortCtrl; }

// ── Storage ──
function loadSessions() {
  try { sessions = JSON.parse(localStorage.getItem('claude_sessions') || '[]').map(normalizeSession); }
  catch { sessions = []; }
  loadDeletedImportedKeys();
}
const MAX_STORED_SESSIONS = 50;
let _saveTimer = null;
function saveSessions(immediate = false) {
  const doSave = () => {
    // Keep current session + imported sessions + most recent up to limit
    const getTs = s => s.updatedAt || (s.createdAt ? new Date(s.createdAt).getTime() : 0);
    const toStore = [...sessions]
      .sort((a, b) => {
        if (a.id === currentLocalId) return -1;
        if (b.id === currentLocalId) return 1;
        if (a.imported && !b.imported) return -1;
        if (!a.imported && b.imported) return 1;
        return getTs(b) - getTs(a);
      })
      .slice(0, MAX_STORED_SESSIONS)
      .map(s => ({ ...s, messages: [] })); // server is source of truth; don't persist messages
    try {
      localStorage.setItem('claude_sessions', JSON.stringify(toStore));
    } catch {}
  };
  clearTimeout(_saveTimer);
  if (immediate) { doSave(); } else { _saveTimer = setTimeout(doSave, 800); }
}
function getCurrentSession() {
  return sessions.find(s => s.id === currentLocalId);
}
function sessionSource(sess) {
  return (sess && sess.sessionSource) || 'claude';
}
function sessionProvider(sess) {
  return (sess && sess.provider) || 'claude';
}
const PROVIDER_LABELS = { claude: 'Claude', codex: 'Codex', opencode: 'OpenCode', antigravity: 'Antigravity' };
function providerLabel(provider) {
  return PROVIDER_LABELS[provider] || 'Claude';
}
function sessionKey(source, sessionId, nodeId = 'local') {
  return `${nodeId || 'local'}:${source || 'claude'}:${sessionId || ''}`;
}
function importedSessionKey(sess) {
  return sessionKey(sessionSource(sess), sess && sess.claudeSessionId, (sess && sess.nodeId) || 'local');
}
function loadDeletedImportedKeys() {
  try { localStorage.removeItem('deleted_imported_session_keys'); } catch {}
}
function saveDeletedImportedKeys() {
  return;
}
function markImportedSessionRestored(sess) {
  return;
}
function normalizeSession(sess) {
  if (!sess || typeof sess !== 'object') return createSessionObj();
  return {
    ...createSessionObj(sess),
    ...sess,
    sessionSource: sess.sessionSource || 'claude',
    sessionSourceLabel: sess.sessionSourceLabel || providerLabel(sess.sessionSource || 'claude'),
    provider: sess.provider || sess.sessionSource || 'claude',
    providerLabel: sess.providerLabel || providerLabel(sess.provider || sess.sessionSource || 'claude'),
    workdir: sess.workdir || NEXMESH_HOME,
    nodeId: sess.nodeId || 'local',
    nodeName: sess.nodeName || (sess.nodeId && sess.nodeId !== 'local' ? sess.nodeId : 'Local'),
    messages: Array.isArray(sess.messages) ? sess.messages : [],
    imported: !!sess.imported,
  };
}
async function persistImportedSessions() {
  const imported = sessions
    .filter(s => s && s.claudeSessionId && s.imported)
    .map(s => ({
      id: s.id,
      claudeSessionId: s.claudeSessionId,
      sessionSource: sessionSource(s),
      sessionSourceLabel: s.sessionSourceLabel || providerLabel(sessionSource(s)),
      provider: sessionProvider(s),
      providerLabel: s.providerLabel || providerLabel(sessionProvider(s)),
      title: s.title || 'Imported',
      workdir: s.workdir || NEXMESH_HOME,
      nodeId: s.nodeId || 'local',
      nodeName: s.nodeName || ((s.nodeId && s.nodeId !== 'local') ? s.nodeId : 'Local'),
      createdAt: s.createdAt || new Date().toISOString(),
      updatedAt: s.updatedAt || Date.now(),
      imported: true,
    }));
  try {
    await fetch('/api/ui/imported-sessions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sessions: imported }),
    });
  } catch {}
}
async function loadPersistedImportedSessions() {
  try {
    const res = await fetch('/api/ui/imported-sessions');
    if (!res.ok) return false;
    const data = await res.json();
    const saved = Array.isArray(data.sessions) ? data.sessions : [];
    if (!saved.length) return false;
    const hadOnlyBlank =
      sessions.length === 1 &&
      !sessions[0].claudeSessionId &&
      (sessions[0].title === 'New chat' || sessions[0].title === '新對話') &&
      sessions[0].messages.length === 0;
    let changed = false;
    for (const raw of saved) {
      const incoming = normalizeSession({ ...raw, imported: true });
      const key = importedSessionKey(incoming);
      let existing = sessions.find(s => importedSessionKey(s) === key);
      if (!existing && incoming.id) existing = sessions.find(s => s.id === incoming.id);
      if (existing) {
        existing.imported = true;
        existing.claudeSessionId = incoming.claudeSessionId;
        existing.sessionSource = incoming.sessionSource;
        existing.sessionSourceLabel = incoming.sessionSourceLabel;
        existing.provider = incoming.provider;
        existing.providerLabel = incoming.providerLabel;
        existing.title = existing.title || incoming.title;
        existing.workdir = incoming.workdir || existing.workdir;
        existing.nodeId = existing.nodeId || incoming.nodeId;
        existing.nodeName = existing.nodeName || incoming.nodeName;
        existing.updatedAt = Math.max(existing.updatedAt || 0, incoming.updatedAt || 0);
      } else {
        sessions.unshift(incoming);
        changed = true;
      }
    }
    if (hadOnlyBlank && sessions.some(s => s.imported)) {
      sessions = sessions.filter(s => s.imported || s.claudeSessionId || s.messages.length > 0 || (s.title !== 'New chat' && s.title !== '新對話'));
      changed = true;
    }
    if (!changed) return false;
    const current = sessions.find(s => s.id === currentLocalId);
    const next = current || [...sessions].sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0))[0];
    if (next) {
      currentLocalId = next.id;
      sessionId = resumableSessionId(next);
      workdirEl.value = next.workdir || NEXMESH_HOME;
      // a chat known only by reference is read from the server next: say so, don't greet
      if (next.claudeSessionId && !next.activeTaskId && !(next.messages && next.messages.length)) messagesEl.innerHTML = LOADING_HTML;
      else renderMessages(next.messages);
    }
    saveSessions(true);
    renderSessionList();
    updateContextUI();
    return true;
  } catch {
    return false;
  }
}
function _historyToMessages(apiMsgs, nodeId) {
  const result = [];
  nodeId = nodeId || ((getCurrentSession() || {}).nodeId) || 'local';
  // pictures in tool results arrive as links on the machine that holds the chat
  const pics = list => (list || []).map(im => im && im.src && !/^https?:|^\/api\/proxy\//.test(im.src) && nodeId !== 'local' ? { ...im, src: `/api/proxy/${nodeId}${im.src}` } : im);
  for (const msg of apiMsgs) {
    if (msg.role === 'user') {
      result.push({ role: 'user', text: window.NexusVoice ? window.NexusVoice.strip(msg.text || '') : (msg.text || '') });
    } else if (msg.role === 'assistant') {
      result.push({ role: 'assistant', blocks: (msg.blocks || []).map(b => {
        if (b.type === 'text') return { type: 'text', text: b.text || '' };
        if (b.type === 'image') return { type: 'image', mime: b.mime, data: b.data };
        if (b.type === 'plan') return { type: 'plan', entries: b.entries, markdown: b.markdown };
        if (b.type === 'tool_use') return { type: 'tool_use', name: b.name, input: b.input, output: b.output, diffs: b.diffs, status: b.status, images: pics(b.images) };
        return b;
      })});
    }
  }
  return result;
}

function resumableSessionId(sess) {
  if (!sess || !sess.claudeSessionId) return '';
  return sessionSource(sess) === sessionProvider(sess) ? sess.claudeSessionId : '';
}
function historyUrlForSession(sess, nodeOverride) {
  if (!sess || !sess.claudeSessionId) return '';
  const source = encodeURIComponent(sessionSource(sess));
  const sid = encodeURIComponent(sess.claudeSessionId);
  const nodeId = nodeOverride || sess.nodeId;
  if (nodeId && nodeId !== 'local') {
    return `/api/proxy/${nodeId}/api/session/history?session_id=${sid}&source=${source}`;
  }
  return `/api/session/history?session_id=${sid}&source=${source}`;
}
// A chat is named after what it was started with. Reading history used to rename it after the
// latest prompt, so chats ended up called "繼續" or "好" and changed name on every reload.
const PLACEHOLDER_TITLES = new Set(['', 'New chat', '新對話', 'Imported']);
function clipTitle(text) {
  const t = String(text || '').trim().replace(/\s+/g, ' ');
  return t.length > 40 ? t.slice(0, 40) + '…' : t;
}
function titleFromHistory(sess, msgs) {
  if (!sess || sess.titleAuto === false) return false;   // the user named it
  const users = (msgs || []).filter(m => m.role === 'user' && String(m.text || '').trim());
  if (!users.length) return false;
  const first = clipTitle(users[0].text);
  const last = users[users.length - 1].text || '';
  // what the old code wrote: the latest prompt, cut at 40
  const oldStyle = last.slice(0, 40) + (last.length > 40 ? '…' : '');
  const cur = sess.title || '';
  if (!first || cur === first) return false;
  if (PLACEHOLDER_TITLES.has(cur) || (users.length > 1 && cur === oldStyle)) {
    sess.title = first;
    return true;
  }
  return false;
}
function shortTitle(text, fallback = 'New chat') {
  if (!text) return fallback;
  return text.length > 28 ? text.slice(0, 28) + '…' : text;
}
function pathLabel(path) {
  const short = (path || NEXMESH_HOME).replace(NEXMESH_HOME, '~');
  if (short === '') return '~';
  const parts = short.split('/').filter(Boolean);
  if (!parts.length) return '~';
  return parts.slice(-2).join('/');
}
function updateContextUI() {
  const sess = getCurrentSession();
  const title = sess ? shortTitle(sess.title) : 'New chat';
  const engineLabel = sess ? (sess.providerLabel || providerLabel(sessionProvider(sess))) : 'Claude';
  const workdir = sess ? (sess.workdir || NEXMESH_HOME) : NEXMESH_HOME;
  const nodeId = sess ? (sess.nodeId || 'local') : 'local';
  const nodeLabel = nodeId === 'local' ? NEXMESH_HOST_NAME : ((sess && sess.nodeName) || nodeId);
  const part = (cls, text) => {
    const el = document.createElement('span');
    el.className = cls;
    el.textContent = text;
    return el;
  };
  contextSummaryEl.textContent = '';
  contextSummaryEl.append(
    part('ctx-node', nodeLabel), part('ctx-sep', ''),
    part('ctx-path', pathLabel(workdir)), part('ctx-sep', ''),
    part('ctx-engine', engineLabel),
  );
  contextSummaryEl.title = `${title} · ${nodeLabel} · ${engineLabel} · ${workdir}`;
  updateHeaderTitle();
  if (window.NexusModels) window.NexusModels.sync();
}
// The top bar says which chat this is and where it runs (phones show the title only).
function updateHeaderTitle() {
  const sess = getCurrentSession();
  const workdir = sess ? (sess.workdir || NEXMESH_HOME) : NEXMESH_HOME;
  const nodeId = sess ? (sess.nodeId || 'local') : 'local';
  const nodeLabel = nodeId === 'local' ? NEXMESH_HOST_NAME : ((sess && sess.nodeName) || nodeId);
  const h1 = document.querySelector('#header-copy h1');
  const started = sess && ((sess.messages && sess.messages.length) || sess.claudeSessionId);
  if (h1) {
    const full = sess && !PLACEHOLDER_TITLES.has(sess.title || '') ? sess.title : '';
    h1.textContent = full || (started ? 'Untitled chat' : 'New chat');
    h1.title = full;
  }
  const where = document.getElementById('header-where');
  if (where) {
    where.textContent = (nodeId === 'local' ? '' : nodeLabel + ' · ') + projectName(workdir);
    where.title = `${nodeLabel}:${workdir}`;
  }
}
function saveSessionMessages(localId, touchTime) {
  const sess = sessions.find(s => s.id === localId);
  if (!sess) return;
  if (touchTime) sess.updatedAt = Date.now();
  saveSessions(!!touchTime);
}
function saveCurrentMessages() { saveSessionMessages(currentLocalId, false); }
// ── Sidebar: projects → sessions ──
// Level 1 lists the projects (folders) you have worked in; level 2 lists the sessions of
// one project and starts a new one there. Sessions come from this app's chats plus the
// stored Claude/Codex sessions on each node that have not been opened here yet.
function SB_PAGE_SIZE_DEFAULT() { return 5; }   // a project shows only its few latest sessions at first
const sb = { view: 'projects', project: null, stored: [], storedAt: 0, shown: 5, seq: 0 };
const projectKey = (nodeId, cwd) => `${nodeId || 'local'}|${cwd || ''}`;
const projectName = cwd => cwd ? (cwd.split('/').filter(Boolean).slice(-2).join('/') || '/') : 'No project';
const sessionTs = s => Math.max(s.openedAt || 0, s.updatedAt || (s.createdAt ? new Date(s.createdAt).getTime() : 0));

function fmtWhen(ms) {
  if (!ms) return '';
  const d = new Date(ms), now = new Date();
  const t = d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
  return d.toDateString() === now.toDateString() ? t : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }) + ' ' + t;
}

async function loadStoredSessions(force) {
  if (!force && Date.now() - sb.storedAt < 15000) return;
  const out = [];
  const add = (list, node) => (list || []).forEach(x => out.push({ ...x, nodeId: node.id, nodeName: node.name }));
  const jobs = [fetch('/api/sessions').then(r => r.json()).then(d => add(d.sessions, { id: 'local', name: NEXMESH_HOST_NAME })).catch(() => {})];
  try {
    const res = await fetch('/api/nodes');
    if (res.ok) {
      const nodes = ((await res.json()).nodes || []).filter(n => n.id !== 'local' && n.status === 'online');
      for (const n of nodes) {
        jobs.push(fetch(`/api/proxy/${n.id}/api/sessions`).then(r => r.ok ? r.json() : { sessions: [] }).then(d => add(d.sessions, n)).catch(() => {}));
      }
    }
  } catch (_) {}
  await Promise.all(jobs);
  sb.stored = out;
  sb.storedAt = Date.now();
  // Chats imported earlier may carry a wrong folder (older versions could not resolve some
  // names); the stored session knows the real one.
  let fixed = false;
  for (const x of out) {
    if (!x.cwd) continue;
    const key = sessionKey(x.source || 'claude', x.session_id, x.nodeId);
    const mine = sessions.find(c => c.imported && importedSessionKey(c) === key);
    if (mine && mine.workdir !== x.cwd) { mine.workdir = x.cwd; fixed = true; }
  }
  if (fixed) { saveSessions(true); persistImportedSessions(); }
}

function collectProjects() {
  const have = new Set(sessions.map(x => importedSessionKey(x)).filter(k => !k.endsWith(':')));
  const map = new Map();
  const get = (nodeId, nodeName, cwd) => {
    const key = projectKey(nodeId, cwd);
    if (!map.has(key)) map.set(key, { key, nodeId: nodeId || 'local', nodeName: nodeName || (nodeId === 'local' || !nodeId ? NEXMESH_HOST_NAME : nodeId), cwd: cwd || '', chats: [], stored: [], latest: 0 });
    return map.get(key);
  };
  for (const x of sessions) {
    const p = get(x.nodeId, x.nodeName, x.workdir || NEXMESH_HOME);
    p.chats.push(x); p.latest = Math.max(p.latest, sessionTs(x));
  }
  for (const x of sb.stored) {
    if (have.has(sessionKey(x.source || 'claude', x.session_id, x.nodeId))) continue;
    const p = get(x.nodeId, x.nodeName, x.cwd || '');
    p.stored.push(x); p.latest = Math.max(p.latest, (x.modified || 0) * 1000);
  }
  return map;
}

function openSidebar() {
  sb.view = 'projects'; sb.project = null; sb.shown = SB_PAGE_SIZE_DEFAULT();
  document.getElementById('sidebar-search').value = '';
  document.getElementById('sidebar').classList.add('open');
  document.getElementById('sidebar-overlay').classList.add('open');
  renderSidebar(true);
}

// Opening a project brings in all of its stored sessions as chats. Only their details are
// added here; each chat's history is read from the server when you open it.
async function importProjectSessions(project) {
  const have = new Set(sessions.map(x => importedSessionKey(x)).filter(k => !k.endsWith(':')));
  let added = 0;
  for (const x of sb.stored) {
    if (x.nodeId !== project.nodeId || (x.cwd || '') !== (project.cwd || '')) continue;
    if (have.has(sessionKey(x.source || 'claude', x.session_id, x.nodeId))) continue;
    const sess = createSessionObj();
    const source = x.source || 'claude';
    sess.claudeSessionId = x.session_id;
    sess.sessionSource = source;
    sess.sessionSourceLabel = x.source_label || (source === 'codex' ? 'Codex' : 'Claude');
    sess.provider = source;
    sess.providerLabel = providerLabel(source);
    sess.title = (x.last_prompt || '').slice(0, 40) || 'Imported';
    sess.nodeId = x.nodeId;
    sess.nodeName = x.nodeName;
    sess.workdir = x.cwd || sess.workdir;
    sess.updatedAt = (x.modified || 0) * 1000;
    sess.imported = true;
    sessions.push(sess);
    added++;
  }
  if (added) { saveSessions(true); persistImportedSessions(); }
  return added;
}

async function enterProject(p) {
  sb.view = 'project';
  sb.project = { nodeId: p.nodeId, nodeName: p.nodeName, cwd: p.cwd };
  sb.shown = SB_PAGE_SIZE_DEFAULT();
  document.getElementById('sidebar-search').value = '';
  // Show what is already known at once; the refresh below only redraws if something changed.
  const stillHere = () => sb.view === 'project' && sb.project && sb.project.cwd === p.cwd && sb.project.nodeId === p.nodeId;
  const known = sb.storedAt > 0;
  if (known) {
    renderSidebar(false);
    document.getElementById('sidebar-body').scrollTop = 0;
  }
  const before = sb.stored.length;
  await loadStoredSessions(!known || Date.now() - sb.storedAt > 15000);
  if (!stillHere()) return;   // user went back meanwhile
  const added = await importProjectSessions(sb.project);
  if (!known || added || sb.stored.length !== before) {
    renderSidebar(false);
    if (!known) document.getElementById('sidebar-body').scrollTop = 0;
  }
}

function backToProjects() {
  sb.view = 'projects'; sb.project = null; sb.shown = SB_PAGE_SIZE_DEFAULT();
  document.getElementById('sidebar-search').value = '';
  renderSidebar(false);
}

// Remove a project's chats from this app (the Claude/Codex files on disk are not touched).
async function removeProjectChats(p) {
  const n = p.chats.length;
  if (!await nexusConfirm(`Hide "${projectName(p.cwd)}" from this list?\nIts ${n} chat${n === 1 ? '' : 's'} leave the NexMesh list only. No files and no chat history are deleted.`, { ok: 'Hide' })) return;
  const ids = new Set(p.chats.map(c => c.id));
  const hadImported = p.chats.some(c => c.imported);
  sessions = sessions.filter(c => !ids.has(c.id));
  if (!sessions.length) sessions.push(createSessionObj());
  saveSessions(true);
  if (hadImported) await persistImportedSessions();
  if (ids.has(currentLocalId)) {
    const next = sessions[0];
    currentLocalId = next.id;
    sessionId = resumableSessionId(next);
    workdirEl.value = next.workdir || NEXMESH_HOME;
    renderMessages(next.messages || []);
    updateUIForSession(currentLocalId);
    updateContextUI();
  }
  renderSidebar(false);
}

async function renderSidebar(refetch) {
  const my = ++sb.seq;
  const body = document.getElementById('sidebar-body');
  const search = document.getElementById('sidebar-search');
  const back = document.getElementById('sidebar-back');
  const title = document.getElementById('sidebar-title');
  const sub = document.getElementById('sidebar-sub');
  const newBtn = document.getElementById('sidebar-new-btn');
  const inProject = sb.view === 'project' && sb.project;

  back.hidden = !inProject;
  newBtn.textContent = inProject ? '+ New chat' : '+ Open project';
  search.placeholder = inProject ? 'Search chats' : 'Search projects';
  search.setAttribute('aria-label', search.placeholder);
  if (inProject) {
    title.textContent = projectName(sb.project.cwd).split('/').pop();
    title.title = sb.project.cwd || '';
    sub.textContent = sb.project.nodeId !== 'local' ? sb.project.nodeName : '';
    sub.title = sb.project.cwd || '';
  } else {
    title.textContent = 'Projects';
    sub.textContent = '';
  }

  if (refetch || !sb.storedAt) {
    if (!sb.storedAt) body.innerHTML = '<div class="sidebar-empty-note">Loading…</div>';
    await loadStoredSessions(refetch);
    if (my !== sb.seq) return;
  }
  const q = search.value.trim().toLowerCase();
  body.innerHTML = '';
  const projects = collectProjects();

  if (!inProject) {
    // A project that holds nothing but the empty starter chat is not worth listing.
    const hasContent = c => (c.messages && c.messages.length) || c.claudeSessionId;
    let rows = Array.from(projects.values()).filter(p => p.stored.length || p.chats.some(hasContent));
    if (q) rows = rows.filter(p => projectName(p.cwd).toLowerCase().includes(q) || p.cwd.toLowerCase().includes(q));
    rows.sort((a, b) => b.latest - a.latest);
    if (!rows.length) {
      body.innerHTML = `<div class="sidebar-empty-note">${q ? 'No matching projects.' : 'No projects yet. Tap “+ Open project” to choose a folder.'}</div>`;
      return;
    }
    const current = getCurrentSession();
    const curKey = current ? projectKey(current.nodeId, current.workdir || NEXMESH_HOME) : '';
    for (const p of rows.slice(0, sb.shown)) {
      const n = p.chats.filter(c => c.messages && c.messages.length || c.claudeSessionId).length + p.stored.length;
      const row = document.createElement('div');
      row.className = 'project-row' + (p.key === curKey ? ' active' : '');
      row.title = p.cwd || '';
      row.innerHTML = `
        <div class="project-row-main">
          <div class="project-row-name">${escHtml(projectName(p.cwd))}${p.nodeId !== 'local' ? ` <span class="node-badge remote">${escHtml(p.nodeName)}</span>` : ''}</div>
        </div>
        <div class="project-row-meta"><span>${n} ${n === 1 ? 'chat' : 'chats'}</span><span>${escHtml(fmtWhen(p.latest))}</span></div>
        <button class="project-remove" type="button" title="Hide from this list (no files are deleted)" aria-label="Hide project from list">${ICON_HIDE}</button>`;
      row.querySelector('.project-remove').addEventListener('click', e => { e.stopPropagation(); removeProjectChats(p); });
      row.addEventListener('click', () => enterProject(p));
      body.appendChild(row);
    }
    if (rows.length > sb.shown) body.appendChild(moreRow(rows.length - sb.shown));
    return;
  }

  // inside one project
  const p = projects.get(projectKey(sb.project.nodeId, sb.project.cwd)) || { chats: [], stored: [] };
  let items = [
    ...p.chats.map(x => ({ ts: sessionTs(x), text: x.title || '', chat: x })),
    ...p.stored.map(x => ({ ts: (x.modified || 0) * 1000, text: x.last_prompt || '', stored: x })),
  ];
  if (q) items = items.filter(it => it.text.toLowerCase().includes(q));
  items.sort((a, b) => b.ts - a.ts);
  if (!items.length) {
    body.innerHTML = `<div class="sidebar-empty-note">${q ? 'No matching chats.' : 'No chats in this project yet. Tap “+ New chat” to start one.'}</div>`;
    return;
  }
  const now = new Date();
  for (const it of items.slice(0, sb.shown)) {
    if (it.chat) body.appendChild(chatRow(it.chat));
    else {
      const x = it.stored, node = { id: x.nodeId, name: x.nodeName };
      body.appendChild(_makeImportItem(x, now, () => x.nodeId === 'local' ? importSession(x) : importRemoteSession(node, x)));
    }
  }
  if (items.length > sb.shown) body.appendChild(moreRow(items.length - sb.shown));
}

function moreRow(left) {
  const el = document.createElement('div');
  el.className = 'import-more';
  el.textContent = `Show more (${left})`;
  el.addEventListener('click', () => { sb.shown += 10; renderSidebar(false); });
  return el;
}

// The two row actions differ in weight, so they must not look alike: hiding a project only
// tidies the list, deleting a chat erases its history.
const ICON_HIDE = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17.94 17.94A10.1 10.1 0 0112 20c-7 0-11-8-11-8a18.5 18.5 0 015.06-5.94M9.9 4.24A9.1 9.1 0 0112 4c7 0 11 8 11 8a18.5 18.5 0 01-2.16 3.19M1 1l22 22"/></svg>';
const ICON_TRASH = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14M10 11v6M14 11v6"/></svg>';
function chatRow(sess) {
  const item = document.createElement('div');
  item.className = 'session-item' + (sess.id === currentLocalId ? ' active' : '');
  item.innerHTML = `
    <div class="session-item-dot"></div>
    <div class="session-item-info">
      <div class="session-item-title-row"><div class="session-item-title">${escHtml(sess.title)}</div></div>
      <div class="session-item-subtitle">${escHtml(sess.providerLabel || providerLabel(sessionProvider(sess)))}</div>
      <div class="session-item-date">${escHtml(fmtWhen(sessionTs(sess)))}</div>
    </div>
    <button class="session-delete" type="button" title="Delete this chat and its history for good" aria-label="Delete chat">${ICON_TRASH}</button>`;
  item.querySelector('.session-delete').addEventListener('click', e => { e.stopPropagation(); deleteSessionForReal(sess); });
  item.addEventListener('click', () => switchSession(sess.id));
  return item;
}

document.getElementById('sidebar-search').addEventListener('input', () => { sb.shown = SB_PAGE_SIZE_DEFAULT(); renderSidebar(false); });
document.getElementById('sidebar-back').addEventListener('click', backToProjects);
document.getElementById('sidebar-new-btn').addEventListener('click', () => {
  if (sb.view === 'project' && sb.project) newSessionIn(sb.project); else openProjectFlow();
});

async function importSession(s) {
  if (running()) return;
  saveCurrentMessages();
  const sess = createSessionObj();
  sess.claudeSessionId = s.session_id;
  sess.sessionSource = s.source || 'claude';
  sess.sessionSourceLabel = s.source_label || (sess.sessionSource === 'codex' ? 'Codex' : 'Claude');
  sess.provider = s.source || 'claude';
  sess.providerLabel = providerLabel(sess.provider);
  sess.title = s.last_prompt.slice(0, 40) || 'Imported';
  sess.workdir = s.cwd || sess.workdir;
  sess.updatedAt = (s.modified || 0) * 1000;
  sess.imported = true;
  sess.openedAt = Date.now();
  markImportedSessionRestored(sess);
  sessions.unshift(sess);
  saveSessions(true);
  persistImportedSessions();
  currentLocalId = sess.id;
  sessionId = resumableSessionId(sess);
  messagesEl.innerHTML = '<div style="text-align:center;color:var(--faint);font-size:12px;padding:30px 0">Loading chat history...</div>';
  renderSessionList();
  updateContextUI();
  closeSidebar();

  try {
    const res = await fetch(historyUrlForSession(sess));
    const data = await res.json();
    sess.messages = _historyToMessages(data.messages || []);
    renderMessages(sess.messages);
    saveSessions(true);
    persistImportedSessions();
    updateContextUI();
    scrollBottom();
  } catch(e) {
    renderMessages(sess.messages);
    updateContextUI();
  }
  refreshSidebarIfOpen();
}
function _makeImportItem(s, now, onClick, extraMeta, imported) {
  const d = new Date(s.modified * 1000);
  const isToday = d.toDateString() === now.toDateString();
  const dateStr = isToday
    ? d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
    : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }) + ' ' +
      d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
  const metaParts = [dateStr];
  if (s.source_label) metaParts.push(s.source_label);
  if (extraMeta) metaParts.push(extraMeta);
  if (imported) metaParts.push('Imported');
  const item = document.createElement('div');
  item.className = 'import-item' + (imported ? ' imported' : '');
  item.innerHTML = `
    <div class="import-item-title">${escHtml((s.last_prompt || '').slice(0, 60))}</div>
    <div class="import-item-meta">${metaParts.map((p,i) => i ? `<span class="dot">·</span>${escHtml(p)}` : escHtml(p)).join('')}</div>
  `;
  item.addEventListener('click', onClick);
  return item;
}

async function importRemoteSession(node, s) {
  if (running()) return;
  saveCurrentMessages();
  const sess = createSessionObj();
  sess.claudeSessionId = s.session_id;
  sess.sessionSource = s.source || 'claude';
  sess.sessionSourceLabel = s.source_label || (sess.sessionSource === 'codex' ? 'Codex' : 'Claude');
  sess.provider = s.source || 'claude';
  sess.providerLabel = providerLabel(sess.provider);
  sess.title = s.last_prompt.slice(0, 40) || 'Imported';
  sess.nodeId = node.id;
  sess.nodeName = node.name;
  sess.workdir = s.cwd || sess.workdir;
  sess.updatedAt = (s.modified || 0) * 1000;
  sess.imported = true;
  sess.openedAt = Date.now();
  markImportedSessionRestored(sess);
  sessions.unshift(sess);
  saveSessions(true);
  persistImportedSessions();
  currentLocalId = sess.id;
  sessionId = resumableSessionId(sess);
  workdirEl.value = sess.workdir;
  messagesEl.innerHTML = '<div style="text-align:center;color:var(--faint);font-size:12px;padding:30px 0">Loading chat history...</div>';
  renderSessionList();
  closeSidebar();
  updateUIForSession(currentLocalId);
  updateContextUI();

  try {
    const res = await fetch(historyUrlForSession(sess, node.id));
    const data = await res.json();
    sess.messages = _historyToMessages(data.messages || []);
    renderMessages(sess.messages);
    saveSessions(true);
    persistImportedSessions();
    updateContextUI();
    scrollBottom();
  } catch(e) {
    renderMessages(sess.messages);
    updateContextUI();
  }
  refreshSidebarIfOpen();
}

// Wide screen with a mouse: the project list is a permanent column, so it never closes.
const DESKTOP_MQ = window.matchMedia('(min-width: 1000px) and (pointer: fine)');
function closeSidebar() {
  if (DESKTOP_MQ.matches) return;
  document.getElementById('sidebar').classList.remove('open');
  document.getElementById('sidebar-overlay').classList.remove('open');
}

function renderSessionList() {
  if (document.getElementById('sidebar').classList.contains('open')) renderSidebar(false);
}

// ── Session ops ──
function createSessionObj(overrides = {}) {
  const id = crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36) + Math.random().toString(36);
  return {
    id,
    claudeSessionId: "",
    sessionSource: "claude",
    sessionSourceLabel: "Claude",
    provider: "claude",
    providerLabel: "Claude",
    title: "New chat",
    workdir: NEXMESH_HOME,
    nodeId: "local",
    nodeName: "Local",
    createdAt: new Date().toISOString(),
    updatedAt: Date.now(),
    messages: [],
    activeTaskId: null,
    imported: false,
    ...overrides,
  };
}
// Project picker: type a path (or part of a folder name) and pick from the suggestions.
// With nothing typed it lists the projects used before on this node. Resolves with a path.
function openProjectModal(node, currentDir) {
  return new Promise((resolve, reject) => {
    const overlay = document.getElementById('project-overlay');
    const input = document.getElementById('project-input');
    const list = document.getElementById('project-list');
    const isLocal = !node || node.id === 'local';
    const nodeId = node ? node.id : 'local';
    let items = [], active = 0, timer = null, seq = 0;

    const recents = () => {
      const seen = new Set(), out = [];
      const add = p => { if (p && !seen.has(p)) { seen.add(p); out.push(p); } };
      add(currentDir);
      sessions.filter(s => (s.nodeId || 'local') === nodeId)
        .sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0)).forEach(s => add(s.workdir));
      return out.slice(0, 12);
    };
    const finish = (path, ok) => {
      overlay.classList.remove('open');
      input.removeEventListener('input', onInput); input.removeEventListener('keydown', onKey);
      document.getElementById('project-close-btn').onclick = null; document.getElementById('project-cancel-btn').onclick = null;
      overlay.onclick = null;
      ok ? resolve(path) : reject(new Error('cancelled'));
    };
    const render = (head, rows, emptyText) => {
      list.innerHTML = '';
      items = rows; active = 0;
      if (head) { const h = document.createElement('div'); h.className = 'project-head'; h.textContent = head; list.appendChild(h); }
      if (!rows.length) { const e = document.createElement('div'); e.className = 'project-empty'; e.textContent = emptyText; list.appendChild(e); return; }
      rows.forEach((r, i) => {
        const el = document.createElement('div');
        el.className = 'project-item' + (i === 0 ? ' active' : '');
        el.innerHTML = `<div class="project-item-name">${escHtml(r.name)}</div><div class="project-item-path">${escHtml(r.path)}</div>`;
        el.addEventListener('click', () => finish(r.path, true));
        list.appendChild(el);
      });
    };
    const showRecents = () => {
      const rows = recents().map(p => ({ name: pathLabel(p), path: p }));
      render('Recent projects', rows, 'No projects yet. Type a path above.');
    };
    const search = async () => {
      const q = input.value.trim();
      if (!q) { showRecents(); return; }
      if (!isLocal) { render('', [{ name: q, path: q }], ''); return; }
      const my = ++seq;
      try {
        const res = await fetch('/api/dirs?q=' + encodeURIComponent(q));
        const data = await res.json();
        if (my !== seq) return;
        const rows = [];
        if (data.exact) rows.push({ name: 'Use this folder', path: data.exact });
        for (const d of data.dirs || []) if (d.path !== data.exact) rows.push(d);
        render('', rows, 'No matching folders.');
      } catch (_) { if (my === seq) render('', [], 'Could not search folders.'); }
    };
    const onInput = () => { clearTimeout(timer); timer = setTimeout(search, 120); };
    const onKey = e => {
      const els = list.querySelectorAll('.project-item');
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        if (!els.length) return;
        els[active].classList.remove('active');
        active = (active + (e.key === 'ArrowDown' ? 1 : els.length - 1)) % els.length;
        els[active].classList.add('active'); els[active].scrollIntoView({ block: 'nearest' });
      } else if (e.key === 'Tab' && items[active] && items[active].name !== 'Use this folder' && isLocal) {
        e.preventDefault(); input.value = items[active].path + '/'; onInput();
      } else if (e.key === 'Enter') {
        e.preventDefault();
        if (items[active]) finish(items[active].path, true);
      } else if (e.key === 'Escape') { finish(null, false); }
    };
    input.value = '';
    input.addEventListener('input', onInput); input.addEventListener('keydown', onKey);
    document.getElementById('project-close-btn').onclick = () => finish(null, false);
    document.getElementById('project-cancel-btn').onclick = () => finish(null, false);
    overlay.onclick = e => { if (e.target === overlay) finish(null, false); };
    overlay.classList.add('open');
    showRecents();
    setTimeout(() => input.focus(), 50);
  });
}
// "+ Open project": pick the node (if there are several), then the folder, then show its sessions.
async function openProjectFlow() {
  let nodes = [];
  try {
    const res = await fetch('/api/nodes');
    if (res.ok) nodes = (await res.json()).nodes || [];
  } catch (_) {}
  let node = { id: 'local', name: NEXMESH_HOST_NAME };
  // only this machine so far: the picker offers to add another
  document.getElementById('project-add-machine').hidden = nodes.some(n => n.id !== 'local');
  if (nodes.filter(n => n.id !== 'local').length) {
    try { node = await openNodeModal(nodes); } catch (_) { return; }
  }
  const current = getCurrentSession();
  const start = current && (current.nodeId || 'local') === node.id ? (current.workdir || NEXMESH_HOME) : NEXMESH_HOME;
  let dir;
  try { dir = await openProjectModal(node, start); } catch (_) { return; }
  if (!dir) return;
  enterProject({ nodeId: node.id, nodeName: node.name, cwd: dir });
}

// "+ New chat" inside a project: choose the engine, then start an empty chat there.
async function newSessionIn(project) {
  const current = getCurrentSession();
  let selected;
  try { selected = await openProviderModal(current ? sessionProvider(current) : 'claude', project.nodeId); } catch (_) { return; }
  closeSidebar();
  const prevSS = getSS(currentLocalId);   // the running task (if any) keeps going on the server
  if (prevSS.abortCtrl) { prevSS.abortCtrl.abort(); prevSS.abortCtrl = null; }
  saveCurrentMessages();
  const sess = createSessionObj({
    workdir: project.cwd || NEXMESH_HOME,
    nodeId: project.nodeId,
    nodeName: project.nodeName,
    sessionSource: selected.id,
    sessionSourceLabel: selected.name,
    provider: selected.id,
    providerLabel: selected.name,
  });
  sessions.unshift(sess);
  saveSessions(true);
  currentLocalId = sess.id;
  sessionId = resumableSessionId(sess);
  workdirEl.value = sess.workdir;
  renderMessages([]);
  updateUIForSession(currentLocalId);
  updateContextUI();
  promptEl.focus();
}
async function switchSession(id) {
  if (id === currentLocalId) { closeSidebar(); return; }
  // Disconnect current session's stream (task keeps running on server)
  const prevSS = getSS(currentLocalId);
  if (prevSS.abortCtrl) { prevSS.abortCtrl.abort(); prevSS.abortCtrl = null; }
  saveCurrentMessages();
  const sess = sessions.find(s => s.id === id);
  if (!sess) return;
  currentLocalId = id;
  sess.openedAt = Date.now();
  saveSessions(true);
  sessionId = resumableSessionId(sess);
  workdirEl.value = sess.workdir || NEXMESH_HOME;
  renderSessionList();
  closeSidebar();
  updateUIForSession(currentLocalId);
  updateContextUI();

  // Reconnect if this session has a running task
  if (sess.activeTaskId) {
    reconnectIfNeeded();
    setTimeout(() => scrollBottom(), 50);
    return;
  }

  // Fetch history from server (server is source of truth)
  if (sess.claudeSessionId) {
    messagesEl.innerHTML = LOADING_HTML;
    try {
      const res = await fetch(historyUrlForSession(sess));
      if (res.ok) {
        const data = await res.json();
        sess.messages = _historyToMessages(data.messages || []);
        if (titleFromHistory(sess, data.messages)) { saveSessions(true); renderSessionList(); updateContextUI(); }
      }
    } catch {}
    if (currentLocalId === id) {
      renderMessages(sess.messages);
      setTimeout(() => scrollBottom(), 50);
    }
  } else {
    renderMessages(sess.messages);
    setTimeout(() => scrollBottom(), 50);
  }
}
// The ✕ in the sidebar: asks first, then deletes the history the tool itself stored, then drops the row.
async function deleteSessionForReal(sess) {
  if (getSS(sess.id).running) { nexusAlert('This chat is still running.\nStop it before deleting.'); return; }
  const source = sess.sessionSource || sessionProvider(sess);
  const label = providerLabel(source);
  const title = (sess.title || 'this chat').slice(0, 60);
  if (!await nexusConfirm(`Delete “${title}”?\nThis also deletes the history ${label} stored for it. This cannot be undone.`, { ok: 'Delete', danger: true })) return;
  if (sess.claudeSessionId) {
    const node = sess.nodeId || 'local';
    const url = node === 'local' ? '/api/session/delete' : `/api/proxy/${encodeURIComponent(node)}/api/session/delete`;
    let r;
    try {
      const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ source, session_id: sess.claudeSessionId }) });
      if (!res.ok) throw new Error(res.status === 404 ? 'This machine does not support it yet (update its agent).' : `HTTP ${res.status}`);
      r = await res.json();
    } catch (e) { r = { ok: false, error: String(e.message || e) }; }
    if (!r.ok) { nexusAlert(`Not deleted\n${r.error || 'Unknown error'}`); return; }
  }
  deleteSession(sess.id);
}
function deleteSession(id) {
  const idx = sessions.findIndex(s => s.id === id);
  if (idx === -1) return;
  const deletedSess = sessions[idx];
  const wasImported = !!deletedSess.imported;
  sessions.splice(idx, 1);
  saveSessions(true);
  if (wasImported) persistImportedSessions();
  if (id === currentLocalId) {
    if (sessions.length > 0) { switchSession(sessions[0].id); return; }
    const sess = createSessionObj();
    sessions.unshift(sess);
    saveSessions(true);
    currentLocalId = sess.id;
    sessionId = resumableSessionId(sess);
    renderMessages([]);
  }
  renderSessionList();
  updateContextUI();
}
// ── Helpers ──
const scrollBottom = () => messagesEl.scrollTop = messagesEl.scrollHeight;
function escHtml(s) {
  return s.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
}

// ── Tool block helpers ──
const TOOL_PREVIEW_LINES = 5;

function toolIcon(name) {
  const n = (name || '').toLowerCase();
  if (/bash|shell|exec|run/.test(n)) return '⌨';
  if (/write|create|edit|update|patch|insert/.test(n)) return '✏';
  if (/read|view|cat|open|glob/.test(n)) return '📄';
  if (/search|grep|find|list/.test(n)) return '🔍';
  if (/todo/.test(n)) return '📋';
  return '🔧';
}

function toolSummary(input) {
  if (!input || typeof input !== 'object') return '';
  const v = input.command || input.cmd || input.path || input.file_path ||
            input.file_name || input.pattern || input.query ||
            Object.values(input).find(x => typeof x === 'string');
  return v ? String(v).split('\n')[0].slice(0, 60) : '';
}


// Line diff of one file: removed lines in red, added lines in green. Falls back to
// "all removed, all added" for very large inputs.
function diffLines(oldText, newText) {
  const a = oldText == null ? [] : String(oldText).split('\n');
  const b = String(newText || '').split('\n');
  if (oldText != null && String(oldText) === String(newText)) return [];
  if (a.length * b.length > 1500 * 1500) {
    return [...a.map(t => ['-', t]), ...b.map(t => ['+', t])];
  }
  const n = a.length, m = b.length;
  const dp = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }
  const out = [];
  let i = 0, j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) { out.push([' ', a[i]]); i++; j++; }
    else if (dp[i + 1][j] >= dp[i][j + 1]) { out.push(['-', a[i++]]); }
    else { out.push(['+', b[j++]]); }
  }
  while (i < n) out.push(['-', a[i++]]);
  while (j < m) out.push(['+', b[j++]]);
  return out;
}
function makeDiffView(d) {
  const box = document.createElement('div');
  box.className = 'diff-view';
  const rows = diffLines(d.old, d.new);
  const added = rows.filter(r => r[0] === '+').length, removed = rows.filter(r => r[0] === '-').length;
  const head = document.createElement('div');
  head.className = 'diff-head';
  const base = (typeof workdirEl !== 'undefined' && workdirEl.value ? workdirEl.value.replace(/\/$/, '') + '/' : '');
  const shown = base && d.path.startsWith(base) ? d.path.slice(base.length) : d.path;   // relative to the project
  head.textContent = `${shown}   +${added} −${removed}` + (d.old == null ? '  (new file)' : '');
  const pre = document.createElement('pre');
  pre.className = 'diff-body';
  // Show changed lines with two lines of context; the rest is folded.
  const keep = new Set();
  rows.forEach((r, k) => { if (r[0] !== ' ') for (let x = Math.max(0, k - 2); x <= Math.min(rows.length - 1, k + 2); x++) keep.add(x); });
  let gap = false;
  rows.forEach((r, k) => {
    if (!keep.has(k)) { gap = true; return; }
    if (gap) { const g = document.createElement('div'); g.className = 'diff-gap'; g.textContent = '…'; pre.appendChild(g); gap = false; }
    const line = document.createElement('div');
    line.className = 'diff-line ' + (r[0] === '+' ? 'add' : r[0] === '-' ? 'del' : '');
    line.textContent = `${r[0] === ' ' ? ' ' : r[0]} ${r[1]}`;
    pre.appendChild(line);
  });
  if (!rows.some(r => r[0] !== ' ')) pre.textContent = 'No changes';
  box.append(head, pre);
  return box;
}
// What the agent expects you might send next: chips above the box that fill it in.
function showSuggestions(items) {
  let bar = document.getElementById('suggest-bar');
  if (!bar) {
    bar = document.createElement('div');
    bar.id = 'suggest-bar';
    const area = document.getElementById('input-area');
    area.insertBefore(bar, area.firstChild);
  }
  bar.replaceChildren();
  for (const text of items) {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'suggest-chip'; b.textContent = text; b.title = text;
    b.addEventListener('click', () => { const p = document.getElementById('prompt'); p.value = text; p.dispatchEvent(new Event('input', { bubbles: true })); p.focus(); bar.replaceChildren(); });
    bar.appendChild(b);
  }
  bar.hidden = !items.length;
}

// An image the agent produced (a screenshot, a chart, a generated picture).
function makeAgentImage(mime, data, src) {
  const img = document.createElement('img');
  img.className = 'agent-image';
  img.alt = 'Image from the agent';
  if (src) { img.loading = 'lazy'; img.src = src; img.addEventListener('click', () => window.open(src, '_blank')); return img; }
  img.src = `data:${mime || 'image/png'};base64,${data}`;
  img.addEventListener('click', () => { const w = window.open(); if (w) { w.document.write(`<img src="${img.src}" style="max-width:100%">`); w.document.close(); } });
  return img;
}
// Output and diffs of a finished tool call, added to its block.
function renderToolResult(t, res) {
  if (!t || !res) return;
  t.querySelectorAll('.tool-diffs, .tool-output, .tool-images').forEach(e => e.remove());
  const mark = t.querySelector('.tool-status');
  if (mark) { mark.textContent = res.status === 'failed' ? '✗' : '✓'; mark.className = 'tool-status ' + (res.status === 'failed' ? 'failed' : 'ok'); }
  if (res.diffs && res.diffs.length) {
    const wrap = document.createElement('div');
    wrap.className = 'tool-diffs';
    for (const d of res.diffs) wrap.appendChild(makeDiffView(d));
    t.appendChild(wrap);
  }
  if (res.images && res.images.length) {
    const wrap = document.createElement('div');
    wrap.className = 'tool-images';
    for (const im of res.images) wrap.appendChild(makeAgentImage(im.mime, im.data, im.src));
    t.appendChild(wrap);
  }
  if (res.output) {
    const out = document.createElement('pre');
    out.className = 'tool-output';
    out.textContent = res.output;
    const body = t.querySelector('.tool-body');
    if (body) body.appendChild(out);
  }
}

// The agent's thinking, as a collapsed block, and its to-do list, as a checklist.
function makeThinkingBlock(text) {
  const d = document.createElement('details');
  d.className = 'think-block';
  const sm = document.createElement('summary');
  sm.textContent = 'Thinking';
  const pre = document.createElement('div');
  pre.className = 'think-text';
  pre.textContent = text || '';
  d.append(sm, pre);
  return d;
}
function fillPlanBlock(el, entries, markdown) {
  el.replaceChildren();
  if (markdown) {
    const head = document.createElement('div');
    head.className = 'plan-title';
    head.textContent = 'Plan';
    const body = document.createElement('div');
    body.className = 'plan-markdown';
    body.textContent = markdown;
    el.append(head, body);
    return;
  }
  const head = document.createElement('div');
  head.className = 'plan-title';
  const done = entries.filter(e => e.status === 'completed').length;
  head.textContent = `Plan  ${done}/${entries.length}`;
  el.appendChild(head);
  for (const e of entries) {
    const row = document.createElement('div');
    row.className = 'plan-item ' + (e.status || 'pending');
    const mark = e.status === 'completed' ? '✓' : (e.status === 'in_progress' ? '▸' : '○');
    row.textContent = `${mark} ${e.content}`;
    el.appendChild(row);
  }
}
function makePlanBlock(entries, markdown) {
  const el = document.createElement('div');
  el.className = 'plan-block';
  fillPlanBlock(el, entries || [], markdown);
  return el;
}

// The tool is not signed in on the machine the chat runs on: show the sign-in command and a button
// that runs it in the web terminal of that machine (the sign-in itself happens in the CLI).
function makeAuthBlock(ev, sess) {
  const node = (sess && sess.nodeId) || 'local';
  const box = document.createElement('div');
  box.className = 'perm-block auth-block';
  const title = document.createElement('div');
  title.className = 'perm-title';
  title.textContent = `Sign in to ${ev.label}`;
  const note = document.createElement('div');
  note.className = 'perm-detail';
  note.textContent = ev.webLogin
    ? 'It is not signed in on this machine. Sign in here, then send your message again.'
    : 'It is not signed in on this machine. Run the command below in a terminal, then send your message again.';
  box.append(title, note);
  const status = document.createElement('span');
  status.className = 'auth-status';
  // A tool whose sign-in is just a link and a code is signed in right here; the terminal way
  // stays available, folded away, for when that does not work.
  let host = box, fold = null;
  if (ev.webLogin) {
    box.appendChild(makeWebLogin(ev, node, () => { if (fold) fold.open = true; }));
    fold = document.createElement('details');
    fold.className = 'auth-fold';
    const sum = document.createElement('summary');
    sum.textContent = 'Use the terminal instead';
    fold.appendChild(sum);
    box.appendChild(fold);
    host = fold;
  }
  if (ev.command) {
    const code = document.createElement('pre');
    code.className = 'auth-command';
    code.textContent = ev.command;
    host.appendChild(code);
  }
  const row = document.createElement('div');
  row.className = 'perm-actions';
  if (ev.command) {
    const open = document.createElement('button');
    open.type = 'button'; open.className = 'perm-btn'; open.textContent = 'Open terminal and sign in';
    open.addEventListener('click', async () => {
      await openTerminal({ id: node, name: (sess && sess.nodeName) || 'Local' });
      for (let i = 0; i < 30 && !(termWs && termWs.readyState === WebSocket.OPEN); i++) await new Promise(r => setTimeout(r, 200));
      _termSend(ev.command + '\r');
    });
    row.appendChild(open);
  }
  // Other ways the tool offers: a command for the terminal, or asking the tool itself to sign in.
  for (const m of (ev.methods || [])) {
    if (!m.id || m.type === 'key' || (m.command && m.command === ev.command)) continue;
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'perm-btn'; b.textContent = m.name; b.title = m.description || '';
    b.addEventListener('click', async () => {
      if (m.command) {
        await openTerminal({ id: node, name: (sess && sess.nodeName) || 'Local' });
        for (let i = 0; i < 30 && !(termWs && termWs.readyState === WebSocket.OPEN); i++) await new Promise(r => setTimeout(r, 200));
        _termSend(m.command + '\r');
        return;
      }
      status.textContent = 'Signing in…';
      try {
        const url = '/api/acp/action';
        const res = await fetch(node === 'local' ? url : `/api/proxy/${encodeURIComponent(node)}${url}`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ provider: ev.provider, action: 'authenticate', methodId: m.id }) });
        const d = res.ok ? await res.json() : { error: 'HTTP ' + res.status };
        status.textContent = d.error ? 'Could not sign in: ' + d.error : 'Signed in. Send your message again.';
      } catch (e) { status.textContent = 'Could not sign in: ' + e; }
    });
    row.appendChild(b);
  }
  const check = document.createElement('button');
  check.type = 'button'; check.className = 'perm-btn'; check.textContent = 'Check sign-in';
  check.addEventListener('click', async () => {
    status.textContent = 'Checking…';
    try {
      const url = `/api/acp/auth/status?provider=${encodeURIComponent(ev.provider)}`;
      const res = await fetch(node === 'local' ? url : `/api/proxy/${encodeURIComponent(node)}${url}`);
      const d = res.ok ? await res.json() : {};
      const who = (d.accounts && d.accounts[0] && (d.accounts[0].email || d.accounts[0].label)) || '';
      status.textContent = d.state === 'authenticated' ? `Signed in${who ? ' as ' + who : ''}. Send your message again.`
        : d.state === 'unauthenticated' ? 'Still not signed in.' : 'Could not tell. Try sending your message again.';
    } catch (e) { status.textContent = 'Could not check: ' + e; }
  });
  row.append(check, status);
  host.appendChild(row);
  return box;
}

// Sign in from the chat: the machine runs the tool's login command and passes on what it says.
// Either it shows a link and waits for the code that page gives you (claude, agy), or it shows a
// link and a code to type on that page and finishes by itself (codex).
function makeWebLogin(ev, node, showTerminal) {
  const api = path => node === 'local' ? path : `/api/proxy/${encodeURIComponent(node)}${path}`;
  const post = (path, body) => fetch(api(path), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    .then(r => r.ok ? r.json() : { error: 'HTTP ' + r.status }).catch(e => ({ error: String(e.message || e) }));
  const wrap = document.createElement('div');
  wrap.className = 'web-login';
  const row = document.createElement('div');
  row.className = 'perm-actions';
  const start = document.createElement('button');
  start.type = 'button'; start.className = 'perm-btn primary'; start.textContent = 'Sign in';
  const status = document.createElement('div');
  status.className = 'auth-status web-login-status';
  row.appendChild(start);
  const steps = document.createElement('div');
  steps.className = 'web-login-steps';
  wrap.append(row, steps, status);
  let loginId = '', polling = 0;

  // the command's last words say why it failed ("Malformed auth code."); the rest is the link
  const lastLine = tail => (tail || '').split('\n').map(l => l.trim()).filter(l => l && !/^https?:\/\//.test(l)).pop() || '';
  function finish(v) {
    clearInterval(polling); polling = 0;
    steps.innerHTML = '';
    start.disabled = false;
    if (v.ok) {
      start.hidden = true;
      status.textContent = `Signed in to ${ev.label}. Send your message again.`;
      status.className = 'auth-status web-login-status ok';
    } else {
      start.hidden = false;
      start.textContent = 'Try again';
      status.className = 'auth-status web-login-status err';
      const why = lastLine(v.tail);
      status.textContent = 'Sign-in did not finish' + (why ? `: ${why}` : '. Try again, or use the terminal.');
      showTerminal();
    }
  }
  function show(v) {
    steps.innerHTML = '';
    if (v.error) { status.textContent = v.error; status.className = 'auth-status web-login-status err'; start.hidden = false; start.disabled = false; showTerminal(); return; }
    if (v.done) { finish(v); return; }
    if (!v.url) {
      status.textContent = 'The sign-in command did not give a link' + (lastLine(v.tail) ? `: ${lastLine(v.tail)}` : '. Use the terminal instead.');
      status.className = 'auth-status web-login-status err';
      start.hidden = false; start.disabled = false; showTerminal();
      return;
    }
    start.hidden = true;   // the steps below take over; "Try again" comes back if it fails
    const n = (t) => { const d = document.createElement('div'); d.className = 'web-login-step'; d.textContent = t; return d; };
    steps.appendChild(n('1. Open the sign-in page and log in.'));
    const link = document.createElement('a');
    link.className = 'perm-btn primary web-login-link'; link.href = v.url; link.target = '_blank'; link.rel = 'noopener noreferrer';
    link.textContent = 'Open sign-in page ↗';
    steps.appendChild(link);
    if (v.code) {
      steps.appendChild(n('2. When it asks for a code, enter this one:'));
      const code = document.createElement('div');
      code.className = 'web-login-code';
      const val = document.createElement('code'); val.textContent = v.code;
      const copy = document.createElement('button');
      copy.type = 'button'; copy.className = 'perm-btn'; copy.textContent = 'Copy';
      copy.addEventListener('click', () => nexusCopy(v.code).then(ok => { copy.textContent = ok ? 'Copied' : 'Copy failed'; }));
      code.append(val, copy);
      steps.appendChild(code);
      status.textContent = 'Waiting for you to finish on that page…';
      status.className = 'auth-status web-login-status';
      // it finishes by itself: ask now and then
      if (!polling) polling = setInterval(async () => {
        const s = await fetch(api('/api/acp/login/status?id=' + encodeURIComponent(loginId))).then(r => r.json()).catch(() => null);
        if (s && (s.done || s.error)) { s.error ? show(s) : finish(s); }
      }, 2500);
    } else if (v.wantsInput) {
      steps.appendChild(n('2. Copy the code that page shows you (or the address you land on) and paste it here:'));
      const form = document.createElement('form');
      form.className = 'web-login-form';
      const input = document.createElement('input');
      input.type = 'text'; input.className = 'web-login-input'; input.placeholder = 'Paste the code';
      input.autocomplete = 'off'; input.spellcheck = false; input.setAttribute('autocapitalize', 'off');
      const go = document.createElement('button');
      go.type = 'submit'; go.className = 'perm-btn primary'; go.textContent = 'Finish sign-in';
      form.append(input, go);
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const text = input.value.trim();
        if (!text) { input.focus(); return; }
        go.disabled = true; input.disabled = true;
        status.textContent = 'Signing in…'; status.className = 'auth-status web-login-status';
        const r = await post('/api/acp/login/input', { id: loginId, text });
        if (r.error || r.done) show(r);
        else { go.disabled = false; input.disabled = false; status.textContent = 'Still waiting. Check the code and try again.'; }
      });
      steps.appendChild(form);
      status.textContent = '';
    } else {
      status.textContent = 'Waiting for you to finish on that page…';
      if (!polling) polling = setInterval(async () => {
        const s = await fetch(api('/api/acp/login/status?id=' + encodeURIComponent(loginId))).then(r => r.json()).catch(() => null);
        if (s && (s.done || s.error)) { s.error ? show(s) : finish(s); }
      }, 2500);
    }
  }
  start.addEventListener('click', async () => {
    clearInterval(polling); polling = 0;
    start.disabled = true; start.textContent = 'Sign in';
    steps.innerHTML = '';
    status.className = 'auth-status web-login-status';
    status.textContent = 'Starting…';
    const v = await post('/api/acp/login/start', { provider: ev.provider });
    loginId = v.id || '';
    show(v);
  });
  return wrap;
}

// Question from the agent: allow this tool call or not. The turn waits for the answer.
function makePermissionBlock(ev, taskId) {
  const box = document.createElement('div');
  box.className = 'perm-block';
  const title = document.createElement('div');
  title.className = 'perm-title';
  title.textContent = `Allow ${ev.tool}?`;
  box.appendChild(title);
  const detail = toolSummary(ev.input) || ev.title || '';
  if (detail) {
    const d = document.createElement('div');
    d.className = 'perm-detail';
    d.textContent = detail;
    box.appendChild(d);
  }
  if (ev.diffs && ev.diffs.length) for (const d of ev.diffs) box.appendChild(makeDiffView(d));
  const row = document.createElement('div');
  row.className = 'perm-actions';
  const answer = async (opt) => {
    row.querySelectorAll('button').forEach(b => { b.disabled = true; });
    try {
      await fetch('/api/permission', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ task_id: taskId, request_id: ev.request_id, option_id: opt ? opt.id : '' }),
      });
      row.textContent = opt ? `${opt.name}` : 'Cancelled';
    } catch (e) {
      row.textContent = 'Could not send the answer: ' + e;
    }
  };
  for (const opt of ev.options || []) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'perm-btn' + (String(opt.kind).startsWith('reject') ? ' deny' : '');
    b.textContent = opt.name;
    b.addEventListener('click', () => answer(opt));
    row.appendChild(b);
  }
  box.appendChild(row);
  return box;
}

// A form the agent wants filled in: choices, several choices, text, yes/no.
function makeFormBlock(ev, taskId, node) {
  const box = document.createElement('div');
  box.className = 'perm-block form-block';
  if (ev.elicitation_id) box.dataset.eid = ev.elicitation_id;
  if (ev.message) {
    const t = document.createElement('div');
    t.className = 'perm-title';
    t.textContent = ev.message;
    box.appendChild(t);
  }
  if (ev.url) {
    const open = document.createElement('a');
    open.href = ev.url; open.target = '_blank'; open.rel = 'noopener noreferrer';
    open.className = 'perm-btn'; open.textContent = 'Open the page';
    open.style.display = 'inline-block'; open.style.marginTop = '8px';
    const host = (() => { try { return new URL(ev.url).host; } catch (_) { return ev.url; } })();
    const note = document.createElement('div');
    note.className = 'perm-detail'; note.textContent = 'Opens ' + host + ' in a new tab. Press Done when you have finished there.';
    box.append(note, open);
  }
  const readers = [];   // each returns [key, value] or null when left empty
  for (const f of ev.fields || []) {
    const wrap = document.createElement('div');
    wrap.className = 'form-field';
    const label = f.title || f.desc;
    if (label) {
      const l = document.createElement('div');
      l.className = 'form-label';
      l.textContent = label + (f.required ? ' *' : '');
      wrap.appendChild(l);
    }
    if (f.title && f.desc) {
      const d = document.createElement('div');
      d.className = 'perm-detail';
      d.textContent = f.desc;
      wrap.appendChild(d);
    }
    if (f.kind === 'choice' || f.kind === 'multi') {
      const name = 'f' + Math.random().toString(36).slice(2);
      const inputs = [];
      for (const c of f.choices || []) {
        const row = document.createElement('label');
        row.className = 'form-choice';
        const i = document.createElement('input');
        i.type = f.kind === 'multi' ? 'checkbox' : 'radio';
        i.name = name; i.value = c.value;
        const text = document.createElement('span');
        text.textContent = c.label;
        row.append(i, text);
        if (c.desc) { const d = document.createElement('small'); d.textContent = c.desc; row.appendChild(d); }
        wrap.appendChild(row);
        inputs.push(i);
      }
      readers.push(() => {
        const on = inputs.filter(i => i.checked).map(i => i.value);
        if (f.kind === 'multi') return on.length ? [f.key, on] : null;
        return on.length ? [f.key, on[0]] : null;
      });
    } else if (f.kind === 'bool') {
      const row = document.createElement('label');
      row.className = 'form-choice';
      const i = document.createElement('input');
      i.type = 'checkbox'; i.checked = !!f.default;
      row.appendChild(i);
      wrap.appendChild(row);
      readers.push(() => [f.key, i.checked]);
    } else {
      const i = document.createElement('input');
      i.type = (f.kind === 'number' || f.kind === 'integer') ? 'number' : 'text';
      i.className = 'form-input';
      if (f.default != null) i.value = f.default;
      wrap.appendChild(i);
      readers.push(() => {
        if (i.value === '') return null;
        return [f.key, i.type === 'number' ? Number(i.value) : i.value];
      });
    }
    box.appendChild(wrap);
  }
  const row = document.createElement('div');
  row.className = 'perm-actions';
  const send = async (action) => {
    row.querySelectorAll('button').forEach(b => { b.disabled = true; });
    const content = {};
    if (action === 'accept') for (const r of readers) { const kv = r(); if (kv) content[kv[0]] = kv[1]; }
    try {
      const url = '/api/elicitation';
      await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ task_id: taskId, request_id: ev.request_id, action, content }) });
      box.querySelectorAll('input').forEach(i => { i.disabled = true; });
      row.textContent = action === 'accept' ? 'Answered' : action === 'decline' ? 'Declined' : 'Skipped';
    } catch (e) { row.textContent = 'Could not send the answer: ' + e; }
  };
  for (const [label, action, cls] of [[ev.url ? 'Done' : 'Submit', 'accept', ''], ['Skip', 'cancel', ' deny']]) {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'perm-btn' + cls; b.textContent = label;
    b.addEventListener('click', () => send(action));
    row.appendChild(b);
  }
  box.appendChild(row);
  return box;
}

function makeToolBlock(name, input, extra) {
  const fullText = JSON.stringify(input || {}, null, 2);
  const lines = fullText.split('\n');
  const extraCount = Math.max(0, lines.length - TOOL_PREVIEW_LINES);

  const t = document.createElement('div');
  t.className = 'tool-block';
  t.dataset.state = 'collapsed';
  t.dataset.full = fullText;

  const summary = toolSummary(input);
  const header = document.createElement('div');
  header.className = 'tool-header';
  header.innerHTML =
    `<span class="tool-icon">${toolIcon(name)}</span>` +
    `<span class="tool-name">${escHtml(name)}</span>` +
    `<span class="tool-status"></span>` +
    (summary ? `<span class="tool-summary">${escHtml(summary)}</span>` : '') +
    `<span class="chevron">›</span>`;

  const body = document.createElement('div');
  body.className = 'tool-body';
  const pre = document.createElement('pre');
  pre.className = 'tool-body-pre';
  pre.textContent = lines.slice(0, TOOL_PREVIEW_LINES).join('\n');
  body.appendChild(pre);

  const hint = document.createElement('div');
  hint.className = 'tool-more-hint';
  hint.hidden = true;
  if (extraCount > 0) hint.textContent = `… ${extraCount} more lines`;
  body.appendChild(hint);

  t.appendChild(header);
  t.appendChild(body);
  if (extra && extra.id) t.dataset.toolId = extra.id;
  if (extra && (extra.output || (extra.diffs && extra.diffs.length) || (extra.images && extra.images.length) || extra.status)) renderToolResult(t, extra);
  return t;
}

// ── Event delegation for tool block clicks ──
messagesEl.addEventListener('click', e => {
  const header = e.target.closest('.tool-header');
  if (!header) return;
  const t = header.closest('.tool-block');
  if (!t) return;
  if (t.dataset.state) {
    const state = t.dataset.state;
    const pre = t.querySelector('.tool-body-pre');
    const hint = t.querySelector('.tool-more-hint');
    const fullText = t.dataset.full || '';
    const lines = fullText.split('\n');
    if (state === 'collapsed') {
      t.dataset.state = 'preview';
      if (pre) pre.textContent = lines.slice(0, TOOL_PREVIEW_LINES).join('\n');
      if (hint) hint.hidden = false;
    } else if (state === 'preview') {
      t.dataset.state = 'expanded';
      if (pre) pre.textContent = fullText;
      if (hint) hint.hidden = true;
    } else {
      t.dataset.state = 'collapsed';
    }
  } else {
    t.classList.toggle('open');
  }
});

// A long chat is drawn from its end: the last RENDER_TAIL messages first, earlier ones on request.
// Drawing hundreds of messages with their tool output at once kept a phone busy for many seconds.
const RENDER_TAIL = 40;
// body.chat-empty while the chat shows only the greeting: the desktop layout then centres the
// composer. Watched rather than set by hand, because many places add or clear messages.
function syncChatEmpty() {
  const empty = !!messagesEl.querySelector('.empty-state:not(.loading-state)') && !messagesEl.querySelector('.msg');
  document.body.classList.toggle('chat-empty', empty);
}
new MutationObserver(syncChatEmpty).observe(messagesEl, { childList: true });
function renderMessages(msgs, from) {
  if (!Array.isArray(msgs) || msgs.length === 0) {
    messagesEl.innerHTML = EMPTY_HTML;
    return;
  }
  messagesEl.innerHTML = '';
  from = from === undefined ? Math.max(0, msgs.length - RENDER_TAIL) : from;
  if (from > 0) {
    const more = document.createElement('button');
    more.type = 'button'; more.className = 'earlier-btn';
    more.textContent = `Show earlier messages (${from})`;
    more.addEventListener('click', () => {
      const before = messagesEl.scrollHeight;
      renderMessages(msgs, Math.max(0, from - 30));
      messagesEl.scrollTop += messagesEl.scrollHeight - before;
    });
    messagesEl.appendChild(more);
  }
  for (const msg of msgs.slice(from)) {
    if (msg.role === 'user') {
      const d = document.createElement('div');
      d.className = 'msg user';
      d.innerHTML = `<div class="msg-bubble">${escHtml(msg.text)}</div>`;
      messagesEl.appendChild(d);
    } else if (msg.role === 'assistant') {
      const d = document.createElement('div');
      d.className = 'msg assistant';
      const b = document.createElement('div');
      b.className = 'msg-bubble';
      let rawText = '';
      for (const block of msg.blocks || []) {
        if (block.type === 'text') {
          rawText = block.text || '';
          const te = document.createElement('div');
          te.className = 'text-content';
          if (typeof marked !== 'undefined') { te.innerHTML = marked.parse(rawText); te.classList.add('md'); }
          else { te.textContent = rawText; }
          b.appendChild(te);
        } else if (block.type === 'tool_use') {
          b.appendChild(makeToolBlock(block.name, block.input, block));
        } else if (block.type === 'image') {
          b.appendChild(makeAgentImage(block.mime, block.data));
        } else if (block.type === 'thinking') {
          b.appendChild(makeThinkingBlock(block.text));
        } else if (block.type === 'plan') {
          b.appendChild(makePlanBlock(block.entries, block.markdown));
        } else if (block.type === 'error') {
          const eb = document.createElement('div');
          eb.className = 'error-block';
          eb.textContent = `Error: ${block.message}`;
          b.appendChild(eb);
        } else if (block.type === 'aborted') {
          const ab = document.createElement('div');
          ab.className = 'error-block';
          ab.textContent = 'Interrupted';
          b.appendChild(ab);
        } else if (block.type === 'result') {
          const rb = document.createElement('div');
          rb.className = 'result-block';
          rb.textContent = `✓ Done  $${(block.cost || 0).toFixed(4)}`;
          b.appendChild(rb);
        }
      }
      d.appendChild(b);
      messagesEl.appendChild(d);
      if (rawText) addCopyButton(b, () => rawText);
    }
  }
  addCodeCopyButtons(messagesEl);
}

function collapseAllToolBlocks() {
  messagesEl.querySelectorAll('.tool-block[data-state]').forEach(t => {
    if (t.dataset.state === 'collapsed') return;
    t.dataset.state = 'collapsed';
    const pre = t.querySelector('.tool-body-pre');
    const hint = t.querySelector('.tool-more-hint');
    const lines = (t.dataset.full || '').split('\n');
    if (pre) pre.textContent = lines.slice(0, TOOL_PREVIEW_LINES).join('\n');
    if (hint) hint.hidden = true;
  });
}

function addUserMsg(text) {
  const d = document.createElement("div");
  d.className = "msg user";
  d.innerHTML = `<div class="msg-bubble">${escHtml(text)}</div>`;
  messagesEl.appendChild(d);
  scrollBottom();
}
function createAssistantBubble(showThinking = true) {
  const d = document.createElement("div");
  d.className = "msg assistant";
  const b = document.createElement("div");
  b.className = "msg-bubble";
  if (showThinking) {
    b.innerHTML = '<div class="thinking-row"><div class="thinking-dots"><span></span><span></span><span></span></div><span class="thinking-label">Thinking</span></div>';
  }
  d.appendChild(b);
  messagesEl.appendChild(d);
  scrollBottom();
  return b;
}
function clearThinkingDots(bubble) {
  const row = bubble.querySelector('.thinking-row');
  if (row) row.remove();
  const dots = bubble.querySelector('.thinking-dots');
  if (dots) dots.remove();
}
function addCopyButton(bubble, getText) {
  if (bubble.parentElement.querySelector('.msg-actions')) return;
  const actions = document.createElement("div");
  actions.className = "msg-actions";
  const btn = document.createElement("button");
  btn.className = "copy-btn";
  btn.textContent = "Copy";
  btn.addEventListener("click", () => {
    const text = getText();
    if (!text) return;
    nexusCopy(text).then(() => {
      btn.textContent = "Copied"; btn.classList.add("copied");
      setTimeout(() => { btn.textContent = "Copy"; btn.classList.remove("copied"); }, 2000);
    });
  });
  actions.appendChild(btn);
  bubble.parentElement.appendChild(actions);
}
function setSendBtnIcon(stop) {
  const si = document.getElementById('send-icon');
  const xi = document.getElementById('stop-icon');
  if (si) si.style.display = stop ? 'none' : '';
  if (xi) xi.style.display = stop ? '' : 'none';
}
function setRunning(localId, v) {
  getSS(localId).running = v;
  if (localId !== currentLocalId) return;
  setSendBtnIcon(v);
  sendBtn.classList.toggle("stop", v);
  statusEl.textContent = v ? "Running" : "Idle";
  statusEl.className = v ? "running" : "";
  if (!v && window.changesRefresh) window.changesRefresh();   // the run may have edited files
}
function updateUIForSession(localId) {
  const v = getSS(localId).running;
  setSendBtnIcon(v);
  sendBtn.classList.toggle("stop", v);
  statusEl.textContent = v ? "Running" : "Idle";
  statusEl.className = v ? "running" : "";
  if (window.changesRefresh) window.changesRefresh();
}
async function stopTask() {
  const ss = getSS(currentLocalId);
  ss.userStopped = true;
  ss.streamId++;
  const taskId = ss.procId;
  const sess = getCurrentSession();
  if (sess) {
    sess.activeTaskId = null;
    sess.updatedAt = Date.now();
    saveSessions(true);
  }
  setRunning(currentLocalId, false);
  if (ss.abortCtrl) { ss.abortCtrl.abort(); ss.abortCtrl = null; }
  if ('serviceWorker' in navigator && taskId) {
    navigator.serviceWorker.ready.then(reg => {
      if (reg.active) reg.active.postMessage({type: 'cancelWatchTask', taskId});
    }).catch(() => {});
  }
  if (taskId) {
    ss.procId = null;
    await fetch("/api/abort", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ proc_id: taskId }),
    }).catch(() => {});
  }
  const last = [...messagesEl.querySelectorAll('.msg.assistant')].pop();
  const bubble = last && last.querySelector('.msg-bubble');
  if (bubble && (bubble.querySelector('.thinking-row') || bubble.querySelector('.thinking-dots'))) {
    bubble.innerHTML = '<div class="error-block">Interrupted</div>';
  }
}

// ── Stream task (reusable for new tasks and reconnection) ──
async function streamTask(taskId, bubble, localId) {
  const ss = getSS(localId);
  let textEl = null;
  let mdStream = null;   // incremental markdown renderer for textEl
  let rawText = "";
  let taskDone = false;
  let cursorEl = null;
  const myStreamId = ++ss.streamId;
  const currentAssistantMsg = { role: 'assistant', blocks: [] };
  let currentTextBlock = null;
  let thinkBuf = "", thinkBlock = null, thinkEl = null;
  const plans = new Map();

  // ── Typewriter state ──
  let twDisplayed = 0;   // chars currently shown
  let twTimer = null;
  const TW_TAIL = 22;    // animate last N chars of each chunk
  const TW_MS   = 18;    // ms per char

  function twEnsureEl() {
    if (!textEl) {
      textEl = document.createElement("div");
      textEl.className = "text-content";
      bubble.appendChild(textEl);
      if (typeof marked !== "undefined" && typeof createMarkdownStream === "function") {
        textEl.classList.add("md");
        mdStream = createMarkdownStream(textEl, { decorate: decorateStreamedBlock });
      }
    }
  }

  function keepCursorAtEnd() {
    if (cursorEl && cursorEl.parentNode === bubble) {
      bubble.appendChild(cursorEl);
    }
    if (!cursorEl) {
      cursorEl = document.createElement("span");
      cursorEl.className = "streaming-cursor";
      cursorEl.textContent = "▍";
      bubble.appendChild(cursorEl);
    }
  }

  // Show the first twDisplayed characters, formatted as markdown while typing.
  function twRender() {
    if (mdStream) {
      mdStream.update(rawText.slice(0, twDisplayed));
    } else {
      textEl.textContent = rawText.slice(0, twDisplayed);
      textEl.classList.remove("md");
    }
  }

  function twFlush() {
    if (twTimer) { clearTimeout(twTimer); twTimer = null; }
    twDisplayed = rawText.length;
    twEnsureEl();
    if (mdStream) {
      mdStream.finish(rawText);
      addCodeCopyButtons(textEl);
    } else if (typeof marked !== "undefined") {
      textEl.innerHTML = marked.parse(rawText);
      textEl.classList.add("md");
      addCodeCopyButtons(textEl);
    } else {
      textEl.textContent = rawText;
    }
  }

  function twUpdate(newText) {
    rawText = newText;
    twEnsureEl();
    // Jump instantly to TW_TAIL chars before end, then animate the tail
    const jumpTo = Math.max(twDisplayed, rawText.length - TW_TAIL);
    if (jumpTo > twDisplayed) {
      twDisplayed = jumpTo;
      twRender();
    }
    if (!twTimer && twDisplayed < rawText.length) {
      twStep();
    }
  }

  function twStep() {
    if (myStreamId !== ss.streamId) return;
    if (twDisplayed >= rawText.length) { twTimer = null; return; }
    twDisplayed++;
    twRender();
    if (localId === currentLocalId) scrollBottom();
    twTimer = setTimeout(twStep, TW_MS);
  }

  ss.abortCtrl = new AbortController();
  ss.procId = taskId;

  try {
    const res = await fetch(`/api/stream/${taskId}`, { signal: ss.abortCtrl.signal });

    if (!res.ok) {
      // Task expired (server restart) — try three fallbacks in order
      ss.abortCtrl = null; ss.procId = null;
      setRunning(localId, false);
      const sess = sessions.find(s => s.id === localId);
      if (sess) { sess.activeTaskId = null; saveSessions(true); }

      // 1. SW Cache API (collected while SW watched the task)
      let restored = false;
      try {
        const cache = await caches.open('task-results-v1');
        const cached = await cache.match('/task-result/' + taskId);
        if (cached) {
          const data = await cached.json();
          if (data.text) {
            bubble.innerHTML = '';
            const te = document.createElement('div');
            te.className = 'text-content';
            if (typeof marked !== 'undefined') { te.innerHTML = marked.parse(data.text); te.classList.add('md'); }
            else { te.textContent = data.text; }
            bubble.appendChild(te);
            addCopyButton(bubble, () => data.text);
            if (sess) {
              sess.messages = sess.messages || [];
              sess.messages.push({ role: 'assistant', blocks: [{ type: 'text', text: data.text }] });
              saveSessionMessages(localId);
            }
            await cache.delete('/task-result/' + taskId);
            restored = true;
          }
        }
      } catch(ce) {}

      // 2. Session history API (reads from disk, survives server restart)
      if (!restored && sess && sess.claudeSessionId) {
        try {
          const historyUrl = historyUrlForSession(sess);
          const hr = await fetch(historyUrl);
          if (hr.ok) {
            const hdata = await hr.json();
            const msgs = hdata.messages || [];
            const lastAsst = [...msgs].reverse().find(m => m.role === 'assistant');
            if (lastAsst && lastAsst.blocks && lastAsst.blocks.length > 0) {
              bubble.innerHTML = '';
              for (const block of lastAsst.blocks) {
                if (block.type === 'text' && block.text) {
                  const te = document.createElement('div');
                  te.className = 'text-content';
                  if (typeof marked !== 'undefined') { te.innerHTML = marked.parse(block.text); te.classList.add('md'); }
                  else { te.textContent = block.text; }
                  bubble.appendChild(te);
                  addCopyButton(bubble, () => block.text);
                  restored = true;
                }
              }
              if (restored) {
                sess.messages = sess.messages || [];
                sess.messages.push({ role: 'assistant', blocks: _historyToMessages([lastAsst])[0]?.blocks || [] });
                saveSessionMessages(localId);
              }
            }
          }
        } catch(he) {}
      }

      // 3. Fallback: keep whatever localStorage had (may be partial or empty)
      return;
    }

    // Keep thinking animation if already present (fresh bubble), or add for reconnection
    if (!bubble.querySelector('.thinking-row') && !bubble.querySelector('.thinking-dots')) {
      bubble.innerHTML = '<div class="thinking-row"><div class="thinking-dots"><span></span><span></span><span></span></div><span class="thinking-label">Thinking</span></div>';
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (myStreamId !== ss.streamId || ss.userStopped) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop();
      for (const line of lines) {
        if (myStreamId !== ss.streamId || ss.userStopped) break;
        if (!line.startsWith("data: ")) continue;
        let ev;
        try { ev = JSON.parse(line.slice(6)); } catch { continue; }
        resumeTries = 0;
        handleEvent(ev);
      }
    }
  } catch(e) {
    // A dropped connection is not shown; it is retried below
  }

  // The stream ended but the task did not: the connection dropped (the phone slept, the network
  // was not back yet). Try again with growing pauses; the hub replays everything from the start.
  const willResume = !taskDone && !ss.userStopped && myStreamId === ss.streamId && !pageHiding
    && !!(sessions.find(x => x.id === localId) || {}).activeTaskId;
  finalize(willResume);
  if (willResume) scheduleResume(localId, taskId);

  function finalize(resuming) {
    if (myStreamId !== ss.streamId) return; // stale stream, ignore
    twFlush(); // render final markdown
    // Sync final rawText into the tracked text block
    if (currentTextBlock && rawText) currentTextBlock.text = rawText;
    if (cursorEl) { cursorEl.remove(); cursorEl = null; }
    ss.abortCtrl = null; ss.procId = null;
    if (localId === currentLocalId) scrollBottom();
    if (rawText) addCopyButton(bubble, () => rawText);
    const shouldClear = taskDone || ss.userStopped;
    ss.userStopped = false;
    setRunning(localId, false);
    if (taskDone) window.dispatchEvent(new CustomEvent('nexmesh-turn-done', { detail: { bubble, text: rawText, current: localId === currentLocalId } }));
    const s = sessions.find(x => x.id === localId);
    if (currentAssistantMsg.blocks.length > 0 && s && !resuming) {
      s.messages = s.messages || [];
      s.messages.push(currentAssistantMsg);
    }
    if (shouldClear) {
      if (s) { s.activeTaskId = null; saveSessions(true); }
    }
    // If task done but bubble still shows thinking dots (events already expired on agent),
    // clear dots and restore: SW cache first, then session history.
    if (taskDone && (bubble.querySelector('.thinking-row') || bubble.querySelector('.thinking-dots'))) {
      clearThinkingDots(bubble);
      const s = sessions.find(x => x.id === localId);
      (async () => {
        let restored = false;
        try {
          const cache = await caches.open('task-results-v1');
          const cached = await cache.match('/task-result/' + taskId);
          if (cached) {
            const data = await cached.json();
            if (data && data.text) {
              bubble.innerHTML = '';
              const te = document.createElement('div');
              te.className = 'text-content';
              if (typeof marked !== 'undefined') { te.innerHTML = marked.parse(data.text); te.classList.add('md'); }
              else { te.textContent = data.text; }
              bubble.appendChild(te);
              addCopyButton(bubble, () => data.text);
              if (s) {
                s.messages = s.messages || [];
                s.messages.push({ role: 'assistant', blocks: [{ type: 'text', text: data.text }] });
              }
              await cache.delete('/task-result/' + taskId);
              restored = true;
            }
          }
        } catch(_) {}
        if (!restored && s && s.claudeSessionId) {
          const histUrl = historyUrlForSession(s);
          try {
            const hr = await fetch(histUrl);
            if (!hr.ok) return;
            const hdata = await hr.json();
            const lastAsst = [...(hdata.messages || [])].reverse().find(m => m.role === 'assistant');
            if (!lastAsst) return;
            bubble.innerHTML = '';
            for (const block of lastAsst.blocks || []) {
              if (block.type === 'text' && block.text) {
                const te = document.createElement('div');
                te.className = 'text-content';
                if (typeof marked !== 'undefined') { te.innerHTML = marked.parse(block.text); te.classList.add('md'); }
                else { te.textContent = block.text; }
                bubble.appendChild(te);
                addCopyButton(bubble, () => block.text);
                restored = true;
              }
            }
            if (restored && s) {
              s.messages = s.messages || [];
              s.messages.push({ role: 'assistant', blocks: _historyToMessages([lastAsst])[0]?.blocks || [] });
            }
          } catch(_) {}
        }
        if (restored) {
          saveSessionMessages(localId, false);
          if (localId === currentLocalId) scrollBottom();
        }
      })();
    }
    saveSessionMessages(localId, taskDone); // only touch time on natural completion
  }

  function handleEvent(ev) {
    if (myStreamId !== ss.streamId || ss.userStopped) return;
    if (typeof recordCliEvent === "function") recordCliEvent(localId, ev);
    if (ev.type === "done") { taskDone = true; return; }
    if (ev.type === "aborted") {
      clearThinkingDots(bubble);
      bubble.innerHTML = '<div class="error-block">Interrupted</div>';
      currentAssistantMsg.blocks.push({ type: 'aborted' });
      const s = sessions.find(x => x.id === localId);
      if (s) { s.activeTaskId = null; saveSessions(true); }
      setRunning(localId, false);
      return;
    }

    if (ev.type === "error") {
      clearThinkingDots(bubble);
      bubble.insertAdjacentHTML('beforeend', `<div class="error-block">Error: ${escHtml(ev.message)}</div>`);   // not innerHTML +=: it would drop the listeners of cards above
      currentAssistantMsg.blocks.push({ type: 'error', message: ev.message });
      return;
    }

    if (ev.type === "agent_image" && ev.data) {
      clearThinkingDots(bubble);
      if (textEl) twFlush();
      textEl = null; mdStream = null; rawText = ""; twDisplayed = 0; currentTextBlock = null;
      bubble.appendChild(makeAgentImage(ev.mime, ev.data));
      // Big pictures are shown but not kept in the saved chat.
      if (ev.data.length <= 1000000) currentAssistantMsg.blocks.push({ type: 'image', mime: ev.mime, data: ev.data });
      if (localId === currentLocalId) scrollBottom();
      return;
    }
    if (ev.type === "auth_required") {
      clearThinkingDots(bubble);
      bubble.appendChild(makeAuthBlock(ev, sessions.find(x => x.id === localId)));
      if (localId === currentLocalId) scrollBottom();
      return;
    }
    if (ev.type === "tool_result" && ev.id) {
      const blk = currentAssistantMsg.blocks.find(b => b.type === 'tool_use' && b.id === ev.id);
      if (blk) { blk.output = ev.output; blk.diffs = ev.diffs; blk.status = ev.status; blk.images = ev.images; }
      renderToolResult(bubble.querySelector(`.tool-block[data-tool-id="${CSS.escape(ev.id)}"]`), ev);
      if (localId === currentLocalId) scrollBottom();
      return;
    }
    if (ev.type === "config_update" && ev.changes) {
      // The agent changed one of its own settings (for example it left plan mode): follow it.
      const s = sessions.find(x => x.id === localId);
      if (s) {
        s.opts = { ...(s.opts || {}) };
        for (const [k, v] of Object.entries(ev.changes)) { if (k === 'model') s.model = v; else s.opts[k] = v; }
        saveSessions(true);
        if (window.NexusModels) window.NexusModels.sync();
      }
      return;
    }
    if (ev.type === "session_title" && ev.title) {
      const s = sessions.find(x => x.id === localId);
      if (s && s.titleAuto) {          // never overwrite a title the user chose
        s.title = ev.title.slice(0, 60);
        saveSessions(true); renderSessionList();
      }
      return;
    }
    if (ev.type === "thinking_delta" && ev.text) {
      if (!thinkBlock) {
        thinkBuf += ev.text;
        if (!thinkBuf.trim()) return;   // agents sometimes send only blank thoughts
        ev = { ...ev, text: thinkBuf }; thinkBuf = "";
      }
      clearThinkingDots(bubble);
      if (!thinkBlock) {
        if (textEl) twFlush();
        textEl = null; mdStream = null; rawText = ""; twDisplayed = 0; currentTextBlock = null;
        thinkBlock = { type: 'thinking', text: '' };
        currentAssistantMsg.blocks.push(thinkBlock);
        thinkEl = makeThinkingBlock('');
        bubble.appendChild(thinkEl);
      }
      thinkBlock.text += ev.text;
      thinkEl.querySelector('.think-text').textContent = thinkBlock.text;
      if (localId === currentLocalId) scrollBottom();
      return;
    }
    if (ev.type === "plan_removed") {
      const hit = plans.get(ev.plan_id || '');
      if (hit) {
        hit.el.remove();
        currentAssistantMsg.blocks = currentAssistantMsg.blocks.filter(b => b !== hit.block);
        plans.delete(ev.plan_id || '');
      }
      return;
    }
    if (ev.type === "plan" && (Array.isArray(ev.entries) || ev.markdown)) {
      clearThinkingDots(bubble);
      const key = ev.plan_id || '';
      let hit = plans.get(key);
      if (!hit) {
        if (textEl) twFlush();
        textEl = null; mdStream = null; rawText = ""; twDisplayed = 0; currentTextBlock = null;
        const block = { type: 'plan', entries: [] };
        currentAssistantMsg.blocks.push(block);
        hit = { block, el: makePlanBlock([]) };
        bubble.appendChild(hit.el);
        plans.set(key, hit);
      }
      hit.block.entries = ev.entries || [];      // each update replaces the whole plan
      hit.block.markdown = ev.markdown || '';
      fillPlanBlock(hit.el, hit.block.entries, hit.block.markdown);
      if (localId === currentLocalId) scrollBottom();
      return;
    }
    if (ev.type === "subagent") {
      clearThinkingDots(bubble);
      let card = bubble.querySelector(`[data-subagent="${CSS.escape(ev.id)}"]`);
      if (!card) {
        card = document.createElement('div');
        card.className = 'subagent';
        card.dataset.subagent = ev.id;
        card.innerHTML = '<div class="subagent-head"></div><div class="subagent-activity"></div>';
        bubble.appendChild(card);
      }
      card.querySelector('.subagent-head').textContent = `Subagent${ev.title ? ': ' + ev.title : ''}  (${ev.state})`;
      card.querySelector('.subagent-activity').textContent = ev.activity || '';
      card.classList.toggle('idle', ev.state !== 'running');
      return;
    }
    if (ev.type === "suggestions") {
      showSuggestions(ev.items || []);
      return;
    }

    if (ev.type === "auth_status") {
      const st = bubble.querySelector('.auth-status');
      if (st) st.textContent = ev.state === 'authenticated' ? 'Signed in.' : (ev.state === 'unauthenticated' ? 'Not signed in.' : '');
      return;
    }
    if (ev.type === "elicitation_complete") {
      const f = bubble.querySelector(`.form-block[data-eid="${CSS.escape(ev.elicitation_id)}"]`);
      if (f) { f.classList.add('done'); const r = f.querySelector('.perm-actions'); if (r) r.textContent = 'Completed'; }
      return;
    }
    if (ev.type === "terminal_start") {
      clearThinkingDots(bubble);
      twFlush();
      currentTextBlock = null;
      const box = document.createElement('div');
      box.className = 'live-term';
      box.dataset.terminal = ev.terminal_id;
      const head = document.createElement('div');
      head.className = 'live-term-head';
      head.textContent = '$ ' + ev.command;
      const out = document.createElement('pre');
      box.append(head, out);
      bubble.appendChild(box);
      if (localId === currentLocalId) scrollBottom();
      return;
    }
    if (ev.type === "terminal_output" || ev.type === "terminal_end") {
      const box = bubble.querySelector(`[data-terminal="${ev.terminal_id}"]`);
      if (!box) return;
      const out = box.querySelector('pre');
      if (ev.type === "terminal_output") {
        out.textContent = (out.textContent + ev.text).slice(-20000);
        out.scrollTop = out.scrollHeight;
      } else {
        box.classList.add('done');
        box.querySelector('.live-term-head').textContent += ev.code === 0 ? '' : `  (exit ${ev.code})`;
      }
      return;
    }
    if (ev.type === "notice") {
      twFlush();
      currentTextBlock = null;
      const n = document.createElement('div');
      n.className = 'notice notice-' + ev.severity;
      const t = document.createElement('strong');
      t.textContent = ev.title;
      n.appendChild(t);
      if (ev.description) n.append(' ' + ev.description);
      bubble.appendChild(n);
      return;
    }
    if (ev.type === "elicitation") {
      clearThinkingDots(bubble);
      twFlush();
      currentTextBlock = null;
      bubble.appendChild(makeFormBlock(ev, taskId));
      if (localId === currentLocalId) scrollBottom();
      return;
    }
    if (ev.type === "permission") {
      clearThinkingDots(bubble);
      twFlush();
      currentTextBlock = null;
      bubble.appendChild(makePermissionBlock(ev, taskId));
      if (localId === currentLocalId) scrollBottom();
      return;
    }

    if (ev.type === "system" && ev.session_id) {
      const s = sessions.find(x => x.id === localId);
      if (s) {
        s.claudeSessionId = ev.session_id;
        s.sessionSource = s.provider || 'claude';
        s.sessionSourceLabel = s.providerLabel || providerLabel(s.provider || 'claude');
        saveSessions(true);
      }
      if (localId === currentLocalId) sessionId = ev.session_id;
    }

    // Text arriving piece by piece (claude --include-partial-messages).
    if (ev.type === "text_start") {
      thinkBlock = null; thinkEl = null; thinkBuf = "";
      // A new text block begins: close the previous one and start a fresh element.
      if (textEl) twFlush();
      textEl = null; mdStream = null;
      rawText = ""; twDisplayed = 0;
      currentTextBlock = null;
      return;
    }
    if (ev.type === "text_delta" && ev.text) {
      clearThinkingDots(bubble);
      twEnsureEl();
      if (twTimer) { clearTimeout(twTimer); twTimer = null; }
      rawText += ev.text;
      twDisplayed = rawText.length;   // already paced by the model, no typewriter
      twRender();
      if (!currentTextBlock) {
        currentTextBlock = { type: 'text', text: rawText };
        currentAssistantMsg.blocks.push(currentTextBlock);
      } else {
        currentTextBlock.text = rawText;
      }
      keepCursorAtEnd();
      if (localId === currentLocalId) scrollBottom();
      return;
    }

    if (ev.type === "assistant" && ev.message) {
      clearThinkingDots(bubble);
      for (const block of ev.message.content || []) {
        if (block.type === "text" && block.text) {
          twUpdate(block.text);
          if (!currentTextBlock) {
            currentTextBlock = { type: 'text', text: block.text };
            currentAssistantMsg.blocks.push(currentTextBlock);
          } else {
            currentTextBlock.text = block.text;
          }
          keepCursorAtEnd();
        }
        if (block.type === "tool_use") {
          clearThinkingDots(bubble);
          twFlush(); // render markdown before appending tool block
          currentTextBlock = null;
          currentAssistantMsg.blocks.push({ type: 'tool_use', id: block.id, name: block.name, input: block.input });
          bubble.appendChild(makeToolBlock(block.name, block.input, block));
          if (localId === currentLocalId) scrollBottom();
        }
      }
    }

    if (ev.type === "result") {
      if (ev.session_id) {
        const s = sessions.find(x => x.id === localId);
        if (s) {
          s.claudeSessionId = ev.session_id;
          s.sessionSource = s.provider || 'claude';
          s.sessionSourceLabel = s.providerLabel || providerLabel(s.provider || 'claude');
          saveSessions(true);
        }
        if (localId === currentLocalId) sessionId = ev.session_id;
      }
      const cost = ev.total_cost_usd || ev.cost_usd || 0;
      const existingResult = currentAssistantMsg.blocks.find(b => b.type === 'result');
      if (existingResult) { existingResult.cost = cost; }
      else { currentAssistantMsg.blocks.push({ type: 'result', cost }); }
      const existing = bubble.querySelector('.result-block');
      if (existing) existing.remove();
      const r = document.createElement("div");
      r.className = "result-block";
      r.textContent = `✓ Done  $${cost.toFixed(4)}`;
      bubble.appendChild(r);
    }
  }
}

// ── Send ──
async function send() {
  const hasImages = window.NexusAttach && window.NexusAttach.has();
  const msg = promptEl.value.trim() || (hasImages ? "See the attached image." : "");
  if (!msg) return;
  if (running()) return;

  if (window.NexusVoice && !hasImages && window.NexusVoice.navigate(msg)) {   // voice mode: "go to the previous chat"
    promptEl.value = "";
    promptEl.style.height = "auto";
    return;
  }
  if (typeof tryLocalCommand === "function" && tryLocalCommand(msg)) {
    promptEl.value = "";
    promptEl.style.height = "auto";
    if (typeof updateCommandMenu === "function") updateCommandMenu();
    return;
  }

  promptEl.value = "";
  promptEl.style.height = "auto";

  const myLocalId = currentLocalId;
  const placeholder = messagesEl.querySelector('.empty-state');
  if (placeholder) placeholder.remove();

  collapseAllToolBlocks();
  addUserMsg(msg);
  const pictures = hasImages ? window.NexusAttach.take() : [];
  if (pictures.length) {
    const bubbles = messagesEl.querySelectorAll('.msg.user .msg-bubble');
    const last = bubbles[bubbles.length - 1];
    if (last) for (const p of pictures) {
      if (p.mime.startsWith('audio/')) {
        const tag = document.createElement('div');
        tag.className = 'msg-audio'; tag.textContent = '♪ ' + (p.name || 'audio');
        last.appendChild(tag);
        continue;
      }
      const img = document.createElement('img');
      img.src = p.url; img.className = 'msg-image'; img.alt = 'Attached image';
      last.appendChild(img);
    }
  }
  const curSessForMsg = getCurrentSession();
  if (curSessForMsg) {
    curSessForMsg.messages = curSessForMsg.messages || [];
    curSessForMsg.messages.push({ role: 'user', text: msg });
  }
  updateContextUI();
  setRunning(myLocalId, true);

  const sess = getCurrentSession();
  if (sess && (sess.title === "New chat" || sess.title === "新對話")) {
    sess.title = msg.slice(0, 40) + (msg.length > 40 ? "…" : "");
    sess.titleAuto = true;   // the agent may replace it with a better title
    saveSessions(true); renderSessionList(); updateContextUI();
  }

  const bubble = createAssistantBubble();

  let taskId = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  if (sess) {
    sess.activeTaskId = taskId;
    sess.updatedAt = Date.now();
    saveSessions(true);
  }
  saveCurrentMessages();
  try {
    const curSess = getCurrentSession();
    const res = await fetch("/api/chat", {
      method: "POST",
      // keepalive requests may not exceed 64 KB; a picture is far larger and would fail to send
      keepalive: !pictures.length,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: msg + (window.NexusVoice ? window.NexusVoice.hint(myLocalId) : ''),   // voice mode asks for a spoken summary
        workdir: workdirEl.value,
        session_id: sessionId,
        node_id: curSess ? (curSess.nodeId || "local") : "local",
        provider: curSess ? (curSess.provider || "claude") : "claude",
        client_task_id: taskId,
        model: curSess ? (curSess.model || "") : "",
        options: curSess ? (curSess.opts || {}) : {},
        images: pictures.map(p => ({ mime: p.mime, data: p.data })),
        context: curSess ? { dirs: curSess.extraDirs || [], system: curSess.systemPrompt || '' } : {},
      }),
    });
    const data = await res.json();
    taskId = data.task_id || taskId;
  } catch(e) {
    if (sess) { sess.activeTaskId = null; saveSessions(true); }
    bubble.innerHTML = `<div class="error-block">Connection error: ${escHtml(String(e))}</div>`;
    setRunning(myLocalId, false); saveCurrentMessages(); return;
  }

  if (sess && sess.activeTaskId !== taskId) { sess.activeTaskId = taskId; saveSessions(true); }
  saveCurrentMessages();
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.ready.then(reg => {
      if (reg.active) reg.active.postMessage({type: 'watchTask', taskId});
    }).catch(() => {});
  }
  await streamTask(taskId, bubble, myLocalId);
}


// ── Init ──
loadSessions();
if (sessions.length === 0) {
  const sess = createSessionObj();
  sessions.push(sess); saveSessions(true);
  currentLocalId = sess.id;
  // Nothing on this device yet: the server may still hold chats, so wait for it instead of
  // greeting first and then jumping to an old chat.
  messagesEl.innerHTML = LOADING_HTML;
} else {
  const getTs2 = s => s.updatedAt || (s.createdAt ? new Date(s.createdAt).getTime() : 0);
  const mostRecent = [...sessions].sort((a, b) => getTs2(b) - getTs2(a))[0];
  currentLocalId = mostRecent.id;
  sessionId = resumableSessionId(mostRecent);
  workdirEl.value = mostRecent.workdir || NEXMESH_HOME;
  // Show loading state if we have server history to fetch; bootstrapSessions will render it.
  if (mostRecent.claudeSessionId && !mostRecent.activeTaskId) {
    messagesEl.innerHTML = LOADING_HTML;
  } else {
    renderMessages(mostRecent.messages);
    setTimeout(() => scrollBottom(), 50);
  }
}
renderSessionList();
updateContextUI();

// ── Restore persisted imported-session refs, then refresh from disk history ──
(async function bootstrapSessions() {
  try { await bootstrapSessionsInner(); } finally {
    // Whatever happened (nothing on the server, a failed read), never leave "Loading" up.
    if (messagesEl.querySelector('.loading-state')) {
      const cur = getCurrentSession();
      renderMessages((cur && cur.messages) || []);
    }
  }
})();
async function bootstrapSessionsInner() {
  const restored = await loadPersistedImportedSessions();
  const hasImported = sessions.some(s => s.imported && s.claudeSessionId);
  if (hasImported) persistImportedSessions();

  // On page load: if current session has a pending activeTaskId, reconnect.
  setTimeout(reconnectIfNeeded, 300);

  // Only the chat on screen is read from the server now. Each read starts an agent on the
  // server, so reading all (up to 50) saved chats at once froze the page and the machine; the
  // others are read when you open them.
  const imported = sessions.filter(s => s.claudeSessionId && s.id === currentLocalId && !s.activeTaskId);
  if (!imported.length) {
    if (restored) {
      updateUIForSession(currentLocalId);
      setTimeout(() => scrollBottom(), 50);
    }
    return;
  }
  let changed = false;
  await Promise.all(imported.map(async sess => {
    try {
      const res = await fetch(historyUrlForSession(sess));
      if (!res.ok) return;
      const data = await res.json();
      const msgs = data.messages || [];
      if (!msgs.length) return;
      sess.messages = _historyToMessages(msgs);
      titleFromHistory(sess, msgs);
      changed = true;
      if (sess.id === currentLocalId) {
        renderMessages(sess.messages);
        setTimeout(() => scrollBottom(), 50);
      }
    } catch {}
  }));
  if (changed) { saveSessions(true); renderSessionList(); }
  if (restored) {
    updateUIForSession(currentLocalId);
    setTimeout(() => scrollBottom(), 50);
  }
}

// ── Restore empty bubbles from session history (runs after reconnect attempt) ──
async function restoreEmptyBubbles() {
  const sess = getCurrentSession();
  if (!sess || !sess.claudeSessionId || running()) return;
  const allAssistant = [...messagesEl.querySelectorAll('.msg.assistant')];
  const last = allAssistant[allAssistant.length - 1];
  if (!last) return;
  const bubble = last.querySelector('.msg-bubble');
  if (!bubble || bubble.textContent.trim() !== '') return; // already has content
  try {
    const hr = await fetch(historyUrlForSession(sess));
    if (!hr.ok) return;
    const hdata = await hr.json();
    const msgs = hdata.messages || [];
    const lastAsst = [...msgs].reverse().find(m => m.role === 'assistant');
    if (!lastAsst || !lastAsst.blocks) return;
    bubble.innerHTML = '';
    let restoredText = '';
    for (const block of lastAsst.blocks) {
      if (block.type === 'text' && block.text) {
        restoredText = block.text;
        const te = document.createElement('div');
        te.className = 'text-content';
        if (typeof marked !== 'undefined') { te.innerHTML = marked.parse(block.text); te.classList.add('md'); }
        else { te.textContent = block.text; }
        bubble.appendChild(te);
        addCopyButton(bubble, () => block.text);
      }
    }
    if (restoredText && sess) {
      sess.messages = sess.messages || [];
      sess.messages.push({ role: 'assistant', blocks: _historyToMessages([lastAsst])[0]?.blocks || [] });
      saveCurrentMessages();
    }
  } catch(e) {}
}
setTimeout(restoreEmptyBubbles, 500);

// Listen for SW messages
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.addEventListener('message', e => {
    if (e.data && e.data.type === 'notificationClicked') {
      // Force-abort any stale stream before reconnecting — the abort may not
      // have completed yet when visibilitychange fires on fast resume.
      const ss = getSS(currentLocalId);
      if (ss.abortCtrl) { ss.abortCtrl.abort(); ss.abortCtrl = null; }
      setRunning(currentLocalId, false);
      setTimeout(reconnectIfNeeded, 50);
    }
  });
}

// ── Resume after a dropped connection ──
let resumeTries = 0, resumeTimer = null;
function scheduleResume(localId, taskId) {
  clearTimeout(resumeTimer);
  if (resumeTries >= 12) return;                       // about three minutes, then a reload still works
  const wait = Math.min(1000 * 2 ** resumeTries, 15000);
  resumeTries++;
  resumeTimer = setTimeout(() => {
    const sess = getCurrentSession();
    if (document.hidden || !sess || sess.id !== localId || sess.activeTaskId !== taskId) return;
    reconnectIfNeeded();
  }, wait);
}
window.addEventListener('online', () => { resumeTries = 0; if (!document.hidden) reconnectIfNeeded(); });

// ── Reconnect helper ──
function reconnectIfNeeded() {
  const sess = getCurrentSession();
  if (!sess || !sess.activeTaskId) return;

  // Abort any stale stream first
  const ss = getSS(currentLocalId);
  if (ss.abortCtrl) { ss.abortCtrl.abort(); ss.abortCtrl = null; }
  setRunning(currentLocalId, false);

  const myLocalId = currentLocalId;
  const taskId = sess.activeTaskId;
  const placeholder = messagesEl.querySelector('.empty-state');
  if (placeholder) placeholder.remove();
  const allAssistant = [...messagesEl.querySelectorAll('.msg.assistant')];
  const last = allAssistant[allAssistant.length - 1];
  let bubble = last ? last.querySelector('.msg-bubble') : null;
  if (!bubble) bubble = createAssistantBubble();

  // Check SW cache first — task may have completed while app was in background
  (async () => {
    if ('caches' in window) {
      try {
        const cache = await caches.open('task-results-v1');
        const cached = await cache.match('/task-result/' + taskId);
        if (cached) {
          const data = await cached.json();
          if (data && data.text) {
            clearThinkingDots(bubble);
            bubble.innerHTML = '';
            const te = document.createElement('div');
            te.className = 'text-content';
            if (typeof marked !== 'undefined') { te.innerHTML = marked.parse(data.text); te.classList.add('md'); }
            else { te.textContent = data.text; }
            bubble.appendChild(te);
            addCopyButton(bubble, () => data.text);
            await cache.delete('/task-result/' + taskId);
            const s = sessions.find(x => x.id === myLocalId);
            if (s) {
              s.activeTaskId = null;
              s.messages = s.messages || [];
              s.messages.push({ role: 'assistant', blocks: [{ type: 'text', text: data.text }] });
              saveSessions(true);
            }
            saveSessionMessages(myLocalId, false);
            scrollBottom();
            return; // restored from cache, no need to reconnect stream
          }
        }
      } catch(_) {}
    }
    // No cache hit — reconnect stream
    setRunning(myLocalId, true);
    streamTask(taskId, bubble, myLocalId);
    // Safety net: if still loading after 8s, restore from session history
    setTimeout(async () => {
      if (!running() || currentLocalId !== myLocalId) return;
      if (!bubble.querySelector('.thinking-row') && !bubble.querySelector('.thinking-dots')) return;
      const ss2 = getSS(myLocalId);
      if (ss2.abortCtrl) { ss2.abortCtrl.abort(); ss2.abortCtrl = null; }
      setRunning(myLocalId, false);
      const s = sessions.find(x => x.id === myLocalId);
      if (s) { s.activeTaskId = null; saveSessions(true); }
      clearThinkingDots(bubble);
      if (!s || !s.claudeSessionId) return;
      const histUrl = historyUrlForSession(s);
      try {
        const hr = await fetch(histUrl);
        if (!hr.ok) return;
        const hdata = await hr.json();
        const lastAsst = [...(hdata.messages || [])].reverse().find(m => m.role === 'assistant');
        if (!lastAsst) return;
        bubble.innerHTML = '';
        for (const block of lastAsst.blocks || []) {
          if (block.type === 'text' && block.text) {
            const te = document.createElement('div');
            te.className = 'text-content';
            if (typeof marked !== 'undefined') { te.innerHTML = marked.parse(block.text); te.classList.add('md'); }
            else { te.textContent = block.text; }
            bubble.appendChild(te);
            addCopyButton(bubble, () => block.text);
          }
        }
        if (s) {
          s.messages = s.messages || [];
          s.messages.push({ role: 'assistant', blocks: _historyToMessages([lastAsst])[0]?.blocks || [] });
        }
        saveSessionMessages(myLocalId, false);
        scrollBottom();
      } catch(_) {}
    }, 8000);
  })();
}

// ── Page visibility / reconnect ──
document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    pageHiding = true;
    const ss = getSS(currentLocalId);
    if (ss.abortCtrl) { ss.abortCtrl.abort(); ss.abortCtrl = null; }
  } else {
    pageHiding = false;
    resumeTries = 0;
    reconnectIfNeeded();
    setTimeout(restoreEmptyBubbles, 300);
  }
});
window.addEventListener('pagehide', () => {
  pageHiding = true;
  const ss = getSS(currentLocalId);
  if (ss.abortCtrl) { ss.abortCtrl.abort(); ss.abortCtrl = null; }
});
window.addEventListener('pageshow', (e) => {
  if (e.persisted) {
    pageHiding = false;
    reconnectIfNeeded();
    setTimeout(restoreEmptyBubbles, 300);
  }
});

// ── Terminal ──
let term = null;
let termWs = null;
let fitAddon = null;
let termSessionId = localStorage.getItem('term_session_id') || '';
// The shell's id only means something on the machine that runs it, so the machine is kept with
// it; without it a reload took every shell for a local one and a remote shell was lost.
const _savedTermNode = (() => { try { return JSON.parse(localStorage.getItem('term_node') || 'null'); } catch (_) { return null; } })();
let termNodeId = (_savedTermNode && _savedTermNode.id) || 'local';
let termNodeLabel = (_savedTermNode && _savedTermNode.name) || 'Local';
function saveTerminalNode() {
  try { localStorage.setItem('term_node', JSON.stringify({ id: termNodeId, name: termNodeLabel })); } catch (_) {}
}
document.getElementById('terminal-node-label').textContent = termNodeLabel;
let termViewportBound = false;
let termViewportRaf = 0;

function applyTerminalViewport() {
  const panel = document.getElementById('terminal-panel');
  if (!panel) return;
  const { top, height } = getViewportMetrics();
  panel.style.setProperty('--terminal-viewport-top', `${top}px`);
  panel.style.setProperty('--terminal-viewport-height', `${height}px`);
  if (fitAddon && term && panel.classList.contains('open')) {
    requestAnimationFrame(() => {
      try { fitAddon.fit(); } catch(_) {}
      sendResize();
    });
  }
}

function updateTerminalViewport() {
  if (termViewportRaf) cancelAnimationFrame(termViewportRaf);
  termViewportRaf = requestAnimationFrame(() => {
    termViewportRaf = 0;
    applyTerminalViewport();
  });
}

function bindTerminalViewport() {
  if (termViewportBound) return;
  termViewportBound = true;
  updateTerminalViewport();
  if (window.visualViewport) {
    window.visualViewport.addEventListener('resize', updateTerminalViewport);
    window.visualViewport.addEventListener('scroll', updateTerminalViewport);
  }
  if (navigator.virtualKeyboard) {
    navigator.virtualKeyboard.addEventListener('geometrychange', updateTerminalViewport);
  }
  window.addEventListener('resize', updateTerminalViewport);
}

function unbindTerminalViewport() {
  if (!termViewportBound) return;
  termViewportBound = false;
  if (termViewportRaf) {
    cancelAnimationFrame(termViewportRaf);
    termViewportRaf = 0;
  }
  if (window.visualViewport) {
    window.visualViewport.removeEventListener('resize', updateTerminalViewport);
    window.visualViewport.removeEventListener('scroll', updateTerminalViewport);
  }
  if (navigator.virtualKeyboard) {
    navigator.virtualKeyboard.removeEventListener('geometrychange', updateTerminalViewport);
  }
  window.removeEventListener('resize', updateTerminalViewport);
  const panel = document.getElementById('terminal-panel');
  if (panel) {
    panel.style.setProperty('--terminal-viewport-top', '0px');
    panel.style.setProperty('--terminal-viewport-height', '100dvh');
  }
}

function closeTerminal() {
  document.getElementById('terminal-panel').classList.remove('open');
  unbindTerminalViewport();
}

async function _pickTerminalNode() {
  let nodes = [];
  try {
    const res = await fetch('/api/nodes');
    nodes = (await res.json()).nodes || [];
  } catch(_) { return null; }
  if (nodes.length <= 1) return nodes[0] || { id: 'local', name: 'Local' };

  return new Promise(resolve => {
    const overlay = document.createElement('div');
    overlay.style.cssText = 'position:fixed;inset:0;background:rgba(4,12,24,.66);z-index:60;display:flex;align-items:flex-end;justify-content:center';
    const sheet = document.createElement('div');
    sheet.style.cssText = 'background:var(--surface);border-top:1px solid var(--border2);width:100%;max-width:480px;padding:16px;display:flex;flex-direction:column;gap:0';
    sheet.innerHTML = '<div style="font-size:13px;font-weight:700;color:var(--muted);padding:0 4px 6px">Choose a terminal node</div>';
    for (const n of nodes) {
      const offline = n.status === 'offline';
      const btn = document.createElement('button');
      btn.style.cssText = `background:${n.id===termNodeId?'var(--accent-sub)':'none'};border:none;border-top:1px solid var(--border);color:${offline?'var(--faint)':'var(--text)'};padding:14px 4px;text-align:left;cursor:${offline?'default':'pointer'};font-size:14px;font-weight:600;display:flex;align-items:center;gap:10px`;
      btn.innerHTML = `<span style="width:8px;height:8px;border-radius:50%;background:${offline?'var(--faint)':'var(--green)'};flex-shrink:0"></span>${escHtml(n.name)}${offline?' <span style="font-size:11px;color:var(--faint);font-weight:400">Offline</span>':''}`;
      if (!offline) btn.addEventListener('click', () => { document.body.removeChild(overlay); resolve(n); });
      sheet.appendChild(btn);
    }
    overlay.addEventListener('click', e => { if (e.target === overlay) { document.body.removeChild(overlay); resolve(null); } });
    overlay.appendChild(sheet);
    document.body.appendChild(overlay);
  });
}

// Terminal colours follow the day / night switch. Programs write their colours for a dark screen
// (bright yellow, white text), so the day palette is a set of darker, more saturated colours, and
// xterm's minimum contrast setting lifts any pair that would still be hard to read.
const TERM_DAY = {
  cursor: '#9e4b29', cursorAccent: '#f8f5ee', selectionBackground: '#cdd6e6', selectionInactiveBackground: '#dde3ee',
  black: '#2a2f3a', red: '#b3261e', green: '#2b6f51', yellow: '#8a5a00', blue: '#1d4ed8', magenta: '#8e24aa', cyan: '#00707a', white: '#5c6370',
  brightBlack: '#6b7280', brightRed: '#d32f2f', brightGreen: '#2e7d32', brightYellow: '#a16207', brightBlue: '#2563eb', brightMagenta: '#9333ea', brightCyan: '#0e7490', brightWhite: '#1f2937',
};
const TERM_NIGHT = { cursor: '#e3b891', selectionBackground: '#3a404b', brightBlack: '#989690' };
function terminalIsDay() { return document.documentElement.getAttribute('data-theme') !== 'dark'; }
function terminalTheme() {
  const css = getComputedStyle(document.documentElement);
  const v = name => css.getPropertyValue(name).trim();
  const base = { background: v('--term-bg'), foreground: v('--term-fg') };
  return terminalIsDay() ? { ...base, ...TERM_DAY } : { ...base, ...TERM_NIGHT, black: base.background };
}
const terminalContrast = () => (terminalIsDay() ? 4.5 : 1);
window.addEventListener('nexmesh-theme', () => {
  if (typeof term === 'undefined' || !term) return;
  term.options.theme = terminalTheme();
  term.options.minimumContrastRatio = terminalContrast();
});

// The terminal follows the chat: it opens on the chat's machine, in the chat's folder.
function currentChatPlace() {
  const sess = getCurrentSession();
  const id = (sess && sess.nodeId) || 'local';
  return { node: { id, name: (sess && sess.nodeName) || (id === 'local' ? 'Local' : id) }, cwd: (sess && sess.workdir) || NEXMESH_HOME };
}
// The shell lives on between visits, so it is moved only when the chat's folder differs from the
// one it was last sent to: a cd you typed yourself in the same project is left alone. The server
// moves it only while the shell sits at its prompt.
let termPendingCwd = '';
function noteTerminalPlace(cwd) {
  if (!cwd) return;
  const key = `${termNodeId}|${cwd}`;
  if (localStorage.getItem('term_place') === key) return;
  localStorage.setItem('term_place', key);
  if (termWs && termWs.readyState === WebSocket.OPEN) termWs.send(JSON.stringify({ type: 'cd', cwd }));
  else termPendingCwd = cwd;
}

async function openTerminal(preselect, cwd) {
  const selected = preselect || await _pickTerminalNode();
  if (!selected) return;

  if (selected.id !== termNodeId) {
    if (termWs) { termWs.onclose = null; termWs.close(); termWs = null; }
    termNodeId = selected.id;
    termNodeLabel = selected.name;
    saveTerminalNode();
    termSessionId = '';
    localStorage.removeItem('term_session_id');
    localStorage.removeItem('term_place');
    document.getElementById('terminal-node-label').textContent = termNodeLabel;
    if (term) term.clear();
  }
  noteTerminalPlace(cwd);

  document.getElementById('terminal-panel').classList.add('open');
  bindTerminalViewport();

  if (!term) {
    // The cell width is measured when the terminal is created. If the font arrives later the
    // text is wider than measured and runs past the frame, so wait for it (briefly).
    try {
      await Promise.race([
        document.fonts.load("13px 'Spline Sans Mono'"),
        new Promise(resolve => setTimeout(resolve, 1500)),
      ]);
    } catch (_) {}
    term = new Terminal({
      theme: terminalTheme(), minimumContrastRatio: terminalContrast(),
      fontFamily: getComputedStyle(document.documentElement).getPropertyValue('--font-mono').trim() || 'monospace', fontSize: 13,
      lineHeight: 1.2, cursorBlink: true, allowProposedApi: true,
    });
    fitAddon = new FitAddon.FitAddon();
    term.loadAddon(fitAddon);
    term.open(document.getElementById('terminal-container'));
    // Wide characters (CJK, emoji) take two cells like the shell expects, and the canvas
    // renderer draws every glyph inside its own cell, so nothing can spill past the edge.
    try { term.loadAddon(new Unicode11Addon.Unicode11Addon()); term.unicode.activeVersion = '11'; } catch (_) {}
    try { term.loadAddon(new CanvasAddon.CanvasAddon()); } catch (_) {}
    fitAddon.fit();
    // The canvas can come up sized for a 1x screen; changing an option makes it redraw at the real pixel ratio.
    setTimeout(remeasureTerminal, 0);
    connectTerminal();
    if (document.fonts && document.fonts.addEventListener) {
      document.fonts.addEventListener('loadingdone', remeasureTerminal);
    }

    new ResizeObserver(() => {
      if (fitAddon) {
        try { fitAddon.fit(); } catch(e) {}
        sendResize();
      }
    }).observe(document.getElementById('terminal-container'));
  } else {
    try { fitAddon.fit(); } catch(e) {}
    updateTerminalViewport();
    if (!termWs || termWs.readyState !== WebSocket.OPEN) connectTerminal();
  }
}

async function switchTerminalNode() {
  const selected = await _pickTerminalNode();
  if (!selected || selected.id === termNodeId) return;

  if (termWs) { termWs.onclose = null; termWs.close(); termWs = null; }
  termNodeId = selected.id;
  termNodeLabel = selected.name;
  saveTerminalNode();
  termSessionId = '';
  localStorage.removeItem('term_session_id');
  localStorage.removeItem('term_place');
  document.getElementById('terminal-node-label').textContent = termNodeLabel;
  if (term) term.clear();
  // another machine: start in the chat's folder only if the chat lives there
  const place = currentChatPlace();
  if (place.node.id === termNodeId) noteTerminalPlace(place.cwd);
  connectTerminal();
}

// Changing the option makes xterm measure the cell size again; then fit to the new column count.
function remeasureTerminal() {
  if (!term || !fitAddon) return;
  const family = term.options.fontFamily || '';
  term.options.fontFamily = family.endsWith(' ') ? family.trim() : family + ' ';
  try { fitAddon.fit(); } catch (_) {}
  sendResize();
}
function sendResize() {
  if (termWs && termWs.readyState === WebSocket.OPEN && term) {
    termWs.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows }));
  }
}

function showTerminalNote(text) {
  const el = document.getElementById('terminal-note');
  if (!el) return;
  el.textContent = text;
  el.hidden = false;
  clearTimeout(showTerminalNote.timer);
  showTerminalNote.timer = setTimeout(() => { el.hidden = true; }, 6000);
}
function connectTerminal() {
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const params = new URLSearchParams();
  if (termSessionId) params.set('session_id', termSessionId);
  if (termNodeId && termNodeId !== 'local') params.set('node_id', termNodeId);
  if (termPendingCwd) { params.set('cwd', termPendingCwd); termPendingCwd = ''; }
  const qs = params.toString();
  const url = `${proto}//${location.host}/ws/terminal${qs ? '?' + qs : ''}`;
  termWs = new WebSocket(url);
  termWs.binaryType = 'arraybuffer';

  termWs.onopen = () => { try { fitAddon.fit(); } catch(e) {} sendResize(); };
  termWs.onmessage = e => {
    if (typeof e.data === 'string') {
      try {
        const ev = JSON.parse(e.data);
        if (ev.type === 'session_id') {
          termSessionId = ev.session_id;
          localStorage.setItem('term_session_id', termSessionId);
          return;
        }
        if (ev.type === 'cd_skipped') {
          // a program was running, so the shell was left where it is; forget the folder so the
          // next time the terminal opens it tries again, and say why it did not move
          localStorage.removeItem('term_place');
          showTerminalNote(`Busy, so not moved to ${(ev.cwd || '').split('/').filter(Boolean).pop() || '/'}`);
          document.getElementById('terminal-note').title = `A program was running, so the shell stayed where it is. It moves to ${ev.cwd} the next time the terminal opens while idle.`;
          return;
        }
      } catch(_) {}
    }
    if (term) term.write(e.data instanceof ArrayBuffer ? new Uint8Array(e.data) : e.data);
  };
  termWs.onclose = () => {
    // Auto-reconnect after 3s if terminal panel is open
    setTimeout(() => {
      if (document.getElementById('terminal-panel').classList.contains('open') && term) {
        connectTerminal();
      }
    }, 3000);
  };
  if (!term._dataHandlerSet) {
    term._dataHandlerSet = true;
    term.onData(data => {
      let out = data;
      if (termCtrl && out.length === 1) {
        const c = out.toLowerCase().charCodeAt(0);
        if (c >= 97 && c <= 122) out = String.fromCharCode(c - 96);
        termCtrl = false; _termModUI();
      } else if (termAlt && out.length === 1) {
        out = '\x1b' + out;
        termAlt = false; _termModUI();
      }
      if (termWs && termWs.readyState === WebSocket.OPEN)
        termWs.send(new TextEncoder().encode(out));
    });
  }
}

// ── Termux extra keys ──
let termCtrl = false, termAlt = false;
const TKEY_SEQ = {
  ESC:'\x1b', TAB:'\t',
  UP:'\x1b[A', DOWN:'\x1b[B', RIGHT:'\x1b[C', LEFT:'\x1b[D',
  HOME:'\x1b[H', END:'\x1b[F', DEL:'\x1b[3~', PGUP:'\x1b[5~', PGDN:'\x1b[6~',
};

function _termModUI() {
  document.getElementById('tkey-ctrl').classList.toggle('active', termCtrl);
  document.getElementById('tkey-alt').classList.toggle('active', termAlt);
}

function _termSend(seq) {
  if (termWs && termWs.readyState === WebSocket.OPEN)
    termWs.send(new TextEncoder().encode(seq));
  if (term) term.focus();
}

function _termKey(name) {
  let seq = TKEY_SEQ[name] ?? name;
  if (termAlt)  { seq = '\x1b' + seq; termAlt = false; _termModUI(); }
  if (termCtrl && seq.length === 1) {
    const c = seq.toLowerCase().charCodeAt(0);
    if (c >= 97 && c <= 122) seq = String.fromCharCode(c - 96);
    termCtrl = false; _termModUI();
  }
  _termSend(seq);
}

document.getElementById('tkey-ctrl').addEventListener('click', () => {
  termCtrl = !termCtrl; if (termCtrl) termAlt = false; _termModUI();
  if (term) term.focus();
});
document.getElementById('tkey-alt').addEventListener('click', () => {
  termAlt = !termAlt; if (termAlt) termCtrl = false; _termModUI();
  if (term) term.focus();
});
document.querySelectorAll('.tkey[data-tkey]').forEach(btn =>
  btn.addEventListener('click', () => _termKey(btn.dataset.tkey))
);

// ── Node selection modal ──
function isTailnetUrl(url) {
  let host;
  try { host = new URL(url).hostname; } catch (_) { return false; }
  if (host.endsWith('.ts.net') || host.startsWith('[fd7a:115c:a1e0:')) return true;
  const m = host.match(/^100\.(\d+)\.\d+\.\d+$/);          // 100.64.0.0/10
  return !!m && +m[1] >= 64 && +m[1] <= 127;
}
function openNodeModal(nodes) {
  return new Promise((resolve, reject) => {
    const overlay = document.getElementById('node-overlay');
    const listEl = document.getElementById('node-list');
    overlay.classList.add('open');
    listEl.innerHTML = '';
    for (const node of nodes) {
      const offline = node.status === 'offline';
      const item = document.createElement('div');
      item.className = 'node-item' + (offline ? ' node-offline' : '');
      // plain http matters only off Tailscale: inside it the traffic is encrypted anyway
      const isHttp = node.url && node.url.startsWith('http://') && !isTailnetUrl(node.url);
      item.innerHTML = `
        <div class="node-dot${offline ? ' offline' : ''}"></div>
        <div class="node-item-info">
          <div class="node-item-name">${escHtml(node.name)}${isHttp ? ' <span title="Unencrypted connection; HTTPS is recommended" style="color:#f0883e;font-size:11px">⚠ HTTP</span>' : ''}</div>
          ${node.url ? `<div class="node-item-url">${escHtml(node.url)}</div>` : '<div class="node-item-url">This machine</div>'}
        </div>
      `;
      if (!offline) {
        item.addEventListener('click', () => { cleanup(); resolve(node); });
      }
      listEl.appendChild(item);
    }

    const onCancel = () => { cleanup(); reject(); };
    const onClose = () => { cleanup(); reject(); };
    const onOverlay = (e) => { if (e.target === overlay) onCancel(); };
    const onKey = (e) => { if (e.key === 'Escape') onCancel(); };

    function cleanup() {
      overlay.classList.remove('open');
      document.getElementById('node-cancel-btn').removeEventListener('click', onCancel);
      document.getElementById('node-close-btn').removeEventListener('click', onClose);
      overlay.removeEventListener('click', onOverlay);
      document.removeEventListener('keydown', onKey);
    }

    document.getElementById('node-cancel-btn').addEventListener('click', onCancel);
    document.getElementById('node-close-btn').addEventListener('click', onClose);
    overlay.addEventListener('click', onOverlay);
    document.addEventListener('keydown', onKey);
  });
}

function openProviderModal(currentProvider, nodeId) {
  return new Promise(async (resolve, reject) => {
    const overlay = document.getElementById('provider-overlay');
    const listEl = document.getElementById('provider-list');
    let options = [
      { id: 'claude', name: 'Claude' },
      { id: 'codex', name: 'Codex' },
    ];
    // The machine lists the tools it can run (through ACP); an older agent keeps the two built-in choices.
    {
      try {
        const r = await fetch(!nodeId || nodeId === 'local' ? '/api/providers' : `/api/proxy/${encodeURIComponent(nodeId)}/api/providers`);
        const list = r.ok ? await r.json() : null;
        if (Array.isArray(list) && list.length) options = list.map(p => ({ id: p.id, name: p.name }));
      } catch (_) { /* keep the two built-in choices */ }
    }
    overlay.classList.add('open');
    listEl.innerHTML = '';
    for (const opt of options) {
      const item = document.createElement('div');
      item.className = 'node-item';
      item.innerHTML = `
        <div class="node-dot${opt.id === currentProvider ? '' : ' offline'}"></div>
        <div class="node-item-info">
          <div class="node-item-name">${opt.name}${opt.id === currentProvider ? ' <span style="color:#58a6ff;font-size:11px">Default</span>' : ''}</div>
        </div>
      `;
      item.addEventListener('click', () => { cleanup(); resolve(opt); });
      listEl.appendChild(item);
    }
    const onCancel = () => { cleanup(); reject(); };
    const onOverlay = (e) => { if (e.target === overlay) onCancel(); };
    const onKey = (e) => { if (e.key === 'Escape') onCancel(); };
    function cleanup() {
      overlay.classList.remove('open');
      document.getElementById('provider-cancel-btn').removeEventListener('click', onCancel);
      document.getElementById('provider-close-btn').removeEventListener('click', onCancel);
      overlay.removeEventListener('click', onOverlay);
      document.removeEventListener('keydown', onKey);
    }
    document.getElementById('provider-cancel-btn').addEventListener('click', onCancel);
    document.getElementById('provider-close-btn').addEventListener('click', onCancel);
    overlay.addEventListener('click', onOverlay);
    document.addEventListener('keydown', onKey);
  });
}

// ── File browser panel ──
let fbCurPath = NEXMESH_HOME;
let fbNodeId = 'local';
let fbViewingFile = false;

// A long path is cut at its start, so the folder you are in stays readable:
// "…me/projects/website", not "/home/me/proj…". The element's text
// stays the plain path (other code reads it); the <bdi> keeps it in left-to-right order
// inside the right-to-left box that moves the ellipsis to the front.
function setPathText(el, path) {
  if (!el) return;
  el.textContent = '';
  const b = document.createElement('bdi');
  b.textContent = path || '';
  el.appendChild(b);
  el.title = path || '';
  el.classList.add('path-tail');
}
function fbFilesUrl(path) {
  if (fbNodeId && fbNodeId !== 'local') {
    return `/api/proxy/${encodeURIComponent(fbNodeId)}/api/files?path=${encodeURIComponent(path)}`;
  }
  return '/api/files?path=' + encodeURIComponent(path);
}

function fbFileContentUrl(path) {
  if (fbNodeId && fbNodeId !== 'local') {
    return `/api/proxy/${encodeURIComponent(fbNodeId)}/api/file/content?path=${encodeURIComponent(path)}`;
  }
  return '/api/file/content?path=' + encodeURIComponent(path);
}

function fmtSize(bytes) {
  if (bytes == null) return '';
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
  return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
}

function fbFileIcon(name) {
  const ext = name.split('.').pop().toLowerCase();
  const map = {
    js: '🟨', ts: '🔷', py: '🐍', go: '🔵', rs: '🦀',
    html: '🌐', css: '🎨', json: '📋', md: '📝', txt: '📄',
    sh: '⚙', yaml: '📋', yml: '📋', toml: '📋', env: '🔑',
    png: '🖼', jpg: '🖼', jpeg: '🖼', gif: '🖼', svg: '🖼', ico: '🖼',
    pdf: '📕', zip: '📦', gz: '📦', tar: '📦',
    db: '🗄', sqlite: '🗄', sql: '🗄',
  };
  return map[ext] || '📄';
}

// Dragging rows is for a mouse. On a phone or tablet the browser starts a drag from a long press, and
// letting go dropped the item into some folder: there the long-press menu is the only way.
// Files whose name starts with a dot are left out of the list unless this is on (remembered).
let fbShowHidden = localStorage.getItem('nexus_show_hidden') === '1';
const FB_CAN_DRAG = window.matchMedia('(hover: hover) and (pointer: fine)').matches;

function fbSyncHiddenBtn() {
  const b = document.getElementById('files-hidden-btn');
  b.classList.toggle('on', fbShowHidden);
  b.setAttribute('aria-pressed', String(fbShowHidden));
  const label = fbShowHidden ? 'Hide hidden files' : 'Show hidden files';
  b.title = label; b.setAttribute('aria-label', label);
}
document.getElementById('files-hidden-btn').addEventListener('click', () => {
  fbShowHidden = !fbShowHidden;
  localStorage.setItem('nexus_show_hidden', fbShowHidden ? '1' : '0');
  fbSyncHiddenBtn();
  if (!fbViewingFile) fbLoadDir(fbCurPath);
});
fbSyncHiddenBtn();

async function fbLoadDir(path) {
  fbCurPath = path;
  fbViewingFile = false;
  if (window.fbBeforeLoad) window.fbBeforeLoad();
  const panel = document.getElementById('files-panel');
  panel.classList.remove('viewing');
  setPathText(document.getElementById('files-path-text'), path);
  document.getElementById('files-back-btn').disabled = (path === '/');
  const list = document.getElementById('files-list');
  list.innerHTML = '<div style="padding:20px;text-align:center;color:var(--faint);font-size:12px">Loading...</div>';
  try {
    const res = await fetch(fbFilesUrl(path));
    const data = await res.json();
    if (data.path && data.path !== path) {
      fbCurPath = data.path;
      setPathText(document.getElementById('files-path-text'), data.path);
    }
    list.innerHTML = '';
    const all = data.entries || [];
    const entries = fbShowHidden ? all : all.filter(e => !e.hidden);
    const hiddenCount = all.length - entries.length;
    if (!entries.length) {
      list.innerHTML = `<div style="padding:20px;text-align:center;color:var(--faint);font-size:12px">${all.length ? `Nothing to show here (${hiddenCount} hidden)` : 'This folder is empty'}</div>`;
      return;
    }
    for (const e of entries) {
      const row = document.createElement('div');
      if (e.type === 'dir') {
        row.className = 'fb-entry fb-dir'; row.dataset.dir = e.name; row.dataset.name = e.name; row.dataset.type = 'dir'; row.draggable = FB_CAN_DRAG;
        row.innerHTML = `<span class="fb-icon">📁</span><span class="fb-name${e.hidden ? ' fb-hidden' : ''}">${escHtml(e.name)}</span><span class="fb-chevron">›</span><button class="fb-more" type="button" title="More actions" aria-label="More actions">⋯</button>`;
        row.addEventListener('click', () => fbLoadDir(fbCurPath + '/' + e.name));
      } else {
        row.className = 'fb-entry fb-file';
        row.dataset.name = e.name; row.dataset.type = 'file'; row.dataset.size = e.size ?? 0; row.draggable = FB_CAN_DRAG;
        row.innerHTML = `<span class="fb-icon">${fbFileIcon(e.name)}</span><span class="fb-name${e.hidden ? ' fb-hidden' : ''}">${escHtml(e.name)}</span><span class="fb-meta">${fmtSize(e.size)}</span><button class="fb-more" type="button" title="More actions" aria-label="More actions">⋯</button>`;
        row.addEventListener('click', () => fbOpenFile(fbCurPath + '/' + e.name, e.name));
      }
      list.appendChild(row);
    }
    if (hiddenCount) {
      const note = document.createElement('div');
      note.className = 'fb-hidden-note';
      note.textContent = `${hiddenCount} hidden ${hiddenCount === 1 ? 'item' : 'items'}`;
      list.appendChild(note);
    }
    // Touch screens have no Select button: selecting starts from the long-press menu. Say so
    // until the first long press (transfer.js sets the flag).
    if (entries.length && window.matchMedia('(hover: none), (pointer: coarse)').matches && !localStorage.getItem('nexus_fb_pressed')) {
      const tip = document.createElement('div');
      tip.className = 'fb-hidden-note fb-tip';
      tip.textContent = 'Tip: press and hold an item to select, copy, move or rename it.';
      list.appendChild(tip);
    }
  } catch {
    list.innerHTML = '<div style="padding:20px;text-align:center;color:var(--red);font-size:12px">Failed to load</div>';
  }
}

// File viewer syntax colours: the language comes from the file name; unknown types stay plain.
const FILE_LANG_BY_EXT = {
  py: 'python', pyw: 'python', js: 'javascript', mjs: 'javascript', cjs: 'javascript', jsx: 'javascript',
  ts: 'typescript', tsx: 'typescript', json: 'json', jsonc: 'json', html: 'xml', htm: 'xml', xml: 'xml', svg: 'xml',
  css: 'css', scss: 'scss', less: 'less', sh: 'bash', bash: 'bash', zsh: 'bash', md: 'markdown', markdown: 'markdown',
  yml: 'yaml', yaml: 'yaml', toml: 'ini', ini: 'ini', cfg: 'ini', conf: 'ini', sql: 'sql', go: 'go', rs: 'rust',
  java: 'java', kt: 'kotlin', c: 'c', h: 'c', cc: 'cpp', cpp: 'cpp', hpp: 'cpp', cs: 'csharp', rb: 'ruby', php: 'php',
  lua: 'lua', pl: 'perl', r: 'r', swift: 'swift', diff: 'diff', patch: 'diff',
};
const FILE_LANG_BY_NAME = { dockerfile: 'dockerfile', makefile: 'makefile', '.bashrc': 'bash', '.zshrc': 'bash', '.profile': 'bash', '.gitconfig': 'ini' };
function fileLanguage(name) {
  const lower = (name || '').toLowerCase();
  const lang = FILE_LANG_BY_NAME[lower] || FILE_LANG_BY_EXT[lower.includes('.') ? lower.split('.').pop() : ''];
  return lang && typeof hljs !== 'undefined' && hljs.getLanguage(lang) ? lang : '';
}
// Split highlighted HTML into one HTML string per line, closing and reopening the
// highlight spans that run across a line break.
function splitHtmlLines(html) {
  const lines = [], open = [];
  let cur = '', m;
  const re = /<span[^>]*>|<\/span>|\n|[^<\n]+|</g;
  while ((m = re.exec(html))) {
    const t = m[0];
    if (t === '\n') { cur += '</span>'.repeat(open.length); lines.push(cur); cur = open.join(''); }
    else if (t.startsWith('<span')) { open.push(t); cur += t; }
    else if (t === '</span>') { open.pop(); cur += t; }
    else cur += t;
  }
  lines.push(cur);
  return lines;
}
function showFileContent(el, text, name) {
  const lang = text.length <= 200000 ? fileLanguage(name) : '';
  let htmlLines;
  try {
    htmlLines = lang
      ? splitHtmlLines(hljs.highlight(text, { language: lang, ignoreIllegals: true }).value)
      : text.split('\n').map(escHtmlRaw);
  } catch (_) { htmlLines = text.split('\n').map(escHtmlRaw); }
  const textLines = text.split('\n');
  if (textLines.length > 1 && textLines[textLines.length - 1] === '') { htmlLines.pop(); textLines.pop(); }  // file ends with a newline
  const frag = document.createDocumentFragment();
  htmlLines.forEach((h, i) => {
    const row = document.createElement('span');
    row.className = 'line';
    row.dataset.n = i + 1;
    // wrapped pieces line up two columns past the line's own indentation
    const indent = (textLines[i] || '').match(/^[ \t]*/)[0].replace(/\t/g, '  ').length;
    row.style.setProperty('--hang', indent + 2);
    row.innerHTML = h;
    frag.appendChild(row);
  });
  const code = document.createElement('code');
  code.className = 'hljs' + (lang ? ' language-' + lang : '');
  code.appendChild(frag);
  el.style.setProperty('--lnw', (String(htmlLines.length).length + 2) + 'ch');
  el.textContent = '';
  el.appendChild(code);
}

// ── File viewer: text, images, PDF, Office documents, audio and video ──
const FILE_KIND_BY_EXT = {};
[['image', 'png jpg jpeg gif webp bmp ico avif svg'], ['pdf', 'pdf'], ['audio', 'mp3 wav ogg m4a flac aac opus'],
 ['video', 'mp4 webm mov m4v ogv'], ['office', 'ppt pptx odp doc docx odt xls xlsx ods rtf']]
  .forEach(([kind, exts]) => exts.split(' ').forEach(e => { FILE_KIND_BY_EXT[e] = kind; }));
function fileKind(name) {
  const lower = (name || '').toLowerCase();
  return lower.includes('.') ? (FILE_KIND_BY_EXT[lower.split('.').pop()] || 'text') : 'text';
}
function fileRawUrl(path, download) {
  const q = 'path=' + encodeURIComponent(path) + (download ? '&download=1' : '');
  return (fbNodeId && fbNodeId !== 'local')
    ? `/api/node-file/${encodeURIComponent(fbNodeId)}?${q}`
    : '/api/file/raw?' + q;
}
const fileView = { token: 0, zoom: 1, pdf: null, observer: null, kind: '' };

function loadPdfJs() {
  if (window.pdfjsLib) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const el = document.createElement('script');
    el.src = '/static/vendor/pdf.min.js?v=3.11.174';
    el.onload = () => {
      pdfjsLib.GlobalWorkerOptions.workerSrc = '/static/vendor/pdf.worker.min.js?v=3.11.174';
      resolve();
    };
    el.onerror = () => reject(new Error('Could not load the PDF viewer'));
    document.head.appendChild(el);
  });
}
function resetFileViewer() {
  fileView.token++;
  if (fileView.observer) { fileView.observer.disconnect(); fileView.observer = null; }
  if (fileView.pdf) { try { fileView.pdf.destroy(); } catch (_) {} fileView.pdf = null; }
  fileView.zoom = 1; fileView.kind = '';
  const media = document.getElementById('file-media');
  media.querySelectorAll('video, audio').forEach(m => { try { m.pause(); } catch (_) {} });
  media.textContent = '';
  document.getElementById('files-panel').classList.remove('viewing-media');
  document.getElementById('file-meta').textContent = '';
  ['file-zoom-in', 'file-zoom-out', 'file-download'].forEach(id => { document.getElementById(id).hidden = true; });
  document.getElementById('file-wrap-btn').hidden = false;
}
function showMediaNote(text) {
  const media = document.getElementById('file-media');
  media.textContent = '';
  const note = document.createElement('div');
  note.className = 'media-note';
  note.textContent = text;
  media.appendChild(note);
}
function pdfPageWidth(media) { return Math.max(120, (media.clientWidth - 20) * fileView.zoom); }
function layoutPdfPages(media) {
  const w = pdfPageWidth(media), ratio = fileView.pageRatio || 1.414;
  media.querySelectorAll('.pdf-page').forEach(pg => {
    const r = Number(pg.dataset.ratio) || ratio;
    pg.style.width = w + 'px'; pg.style.height = (w * r) + 'px';
    pg.dataset.rendered = ''; pg.querySelectorAll('canvas').forEach(c => c.remove());
    if (fileView.observer) { fileView.observer.unobserve(pg); fileView.observer.observe(pg); }   // re-check visibility after a resize
  });
}
async function renderPdfPage(pg, token) {
  const pdf = fileView.pdf;
  if (!pdf || token !== fileView.token || pg.dataset.rendered === '1') return;
  pg.dataset.rendered = '1';
  try {
    const page = await pdf.getPage(Number(pg.dataset.page));
    if (token !== fileView.token) return;
    const base = page.getViewport({ scale: 1 });
    const cssW = parseFloat(pg.style.width);
    const scale = cssW / base.width;
    const ratio = base.height / base.width;
    pg.dataset.ratio = ratio;
    pg.style.height = (cssW * ratio) + 'px';
    const dpr = Math.min(window.devicePixelRatio || 1, 2.5);
    const viewport = page.getViewport({ scale: scale * dpr });
    const canvas = document.createElement('canvas');
    canvas.width = Math.floor(viewport.width); canvas.height = Math.floor(viewport.height);
    pg.appendChild(canvas);
    await page.render({ canvasContext: canvas.getContext('2d'), viewport }).promise;
  } catch (_) { pg.dataset.rendered = ''; }
}
async function showPdf(source) {
  const token = fileView.token;
  const media = document.getElementById('file-media');
  const panel = document.getElementById('files-panel');
  panel.classList.add('viewing-media');
  showMediaNote('Loading…');
  try {
    await loadPdfJs();
    const pdf = await pdfjsLib.getDocument(typeof source === 'string' ? { url: source } : { data: source }).promise;
    if (token !== fileView.token) { pdf.destroy(); return; }
    fileView.pdf = pdf;
    const first = await pdf.getPage(1);
    const vp = first.getViewport({ scale: 1 });
    fileView.pageRatio = vp.height / vp.width;
    media.textContent = '';
    for (let i = 1; i <= pdf.numPages; i++) {
      const pg = document.createElement('div');
      pg.className = 'pdf-page'; pg.dataset.page = i;
      media.appendChild(pg);
    }
    document.getElementById('file-meta').textContent = pdf.numPages + (pdf.numPages === 1 ? ' page' : ' pages');
    fileView.observer = new IntersectionObserver(entries => {
      entries.forEach(en => { if (en.isIntersecting) renderPdfPage(en.target, token); });
    }, { root: media, rootMargin: '700px 0px' });
    layoutPdfPages(media);
  } catch (e) {
    if (token === fileView.token) showMediaNote('Could not open this PDF. ' + (e && e.message ? e.message : ''));
  }
}
function setFileZoom(delta) {
  const media = document.getElementById('file-media');
  const next = Math.min(4, Math.max(0.5, Math.round((fileView.zoom + delta) * 100) / 100));
  if (next === fileView.zoom) return;
  fileView.zoom = next;
  if (fileView.kind === 'image') {
    const img = media.querySelector('img');
    if (img) img.style.width = (media.clientWidth - 24) * next + 'px';
  } else if (fileView.pdf) layoutPdfPages(media);
}
document.getElementById('file-zoom-in').addEventListener('click', () => setFileZoom(0.25));
document.getElementById('file-zoom-out').addEventListener('click', () => setFileZoom(-0.25));

let fileCaps = null;
async function officeAvailable() {
  if (!fileCaps) {
    try { fileCaps = await (await fetch('/api/file/capabilities')).json(); } catch (_) { fileCaps = { office: false }; }
  }
  return !!fileCaps.office;
}
function fmtBytes(n) {
  if (!n && n !== 0) return '';
  return n < 1024 ? n + ' B' : n < 1048576 ? (n / 1024).toFixed(1) + ' KB' : (n / 1048576).toFixed(1) + ' MB';
}

async function fbOpenFile(path, name) {
  fbViewingFile = true;
  const panel = document.getElementById('files-panel');
  panel.classList.add('viewing');
  document.getElementById('files-back-btn').disabled = false;
  setPathText(document.getElementById('files-path-text'), path);
  document.getElementById('file-viewer-name').textContent = name;
  resetFileViewer();
  const token = fileView.token;
  const content = document.getElementById('file-viewer-content');
  content.textContent = 'Loading...';
  const isLocal = !fbNodeId || fbNodeId === 'local';
  const kind = fileKind(name);
  fileView.kind = kind;
  const media = document.getElementById('file-media');

  const dl = document.getElementById('file-download');
  dl.href = fileRawUrl(path, true); dl.setAttribute('download', name); dl.hidden = false;
  if (kind !== 'text') {
    panel.classList.add('viewing-media');
    document.getElementById('file-wrap-btn').hidden = true;
    if (!isLocal && kind === 'office') { showMediaNote('Documents like this can only be previewed on this machine. You can save the file or copy it here first.'); return; }
    if (kind === 'image') {
      const img = document.createElement('img');
      img.alt = name; img.src = fileRawUrl(path);
      img.style.width = (media.clientWidth - 24) + 'px';
      img.onerror = () => showMediaNote('Could not load this image.');
      media.textContent = ''; media.appendChild(img);
      document.getElementById('file-zoom-in').hidden = false; document.getElementById('file-zoom-out').hidden = false;
    } else if (kind === 'audio' || kind === 'video') {
      const el = document.createElement(kind);
      el.controls = true; el.preload = 'metadata'; el.src = fileRawUrl(path);
      if (kind === 'video') el.playsInline = true;
      media.textContent = ''; media.appendChild(el);
    } else if (kind === 'pdf') {
      document.getElementById('file-zoom-in').hidden = false; document.getElementById('file-zoom-out').hidden = false;
      await showPdf(fileRawUrl(path));
    } else if (kind === 'office') {
      if (!(await officeAvailable())) {
        showMediaNote('Previewing this kind of document needs LibreOffice on this machine. You can still save the file.');
        return;
      }
      showMediaNote('Converting to PDF…');
      try {
        const res = await fetch('/api/file/preview?path=' + encodeURIComponent(path));
        if (token !== fileView.token) return;
        if (!res.ok) {
          let msg = 'Could not preview this document.';
          try { msg = (await res.json()).error || msg; } catch (_) {}
          showMediaNote(msg); return;
        }
        const data = await res.arrayBuffer();
        if (token !== fileView.token) return;
        document.getElementById('file-zoom-in').hidden = false; document.getElementById('file-zoom-out').hidden = false;
        await showPdf(data);
      } catch (_) { if (token === fileView.token) showMediaNote('Could not preview this document.'); }
    }
    return;
  }

  try {
    let data;
    if (isLocal) {
      data = await (await fetch(fbFileContentUrl(path))).json();
    } else {
      const res = await fetch(fileRawUrl(path), { headers: { Range: 'bytes=0-1048575' } });
      if (!res.ok) { data = { error: 'Could not read this file. The machine may need an update.' }; }
      else {
        const buf = new Uint8Array(await res.arrayBuffer());
        data = buf.subarray(0, 8192).includes(0)
          ? { binary: true, size: Number((res.headers.get('content-range') || '').split('/')[1]) || buf.length }
          : { content: new TextDecoder().decode(buf) };
      }
    }
    if (token !== fileView.token) return;
    if (data.binary) {
      panel.classList.add('viewing-media');
      document.getElementById('file-wrap-btn').hidden = true;
      showMediaNote(`This is a binary file${data.size ? ' (' + fmtBytes(data.size) + ')' : ''}, so it can't be shown as text. You can save it instead.`);
    } else if (data.error) {
      content.textContent = data.error;
    } else {
      showFileContent(content, data.content ?? '', name);
    }
  } catch {
    content.textContent = 'Failed to load';
  }
}

function openFileBrowser(nodeId, startPath) {
  fbNodeId = nodeId || 'local';
  fbViewingFile = false;
  document.getElementById('files-panel').classList.add('open');
  document.getElementById('files-panel').classList.remove('viewing');
  fbLoadDir(startPath || NEXMESH_HOME);
}

// ── Paths in a chat open in Files ──
// A path the agent writes in `code` (an answer, a table) becomes a link: a folder opens in Files, a file
// opens in its viewer, on the machine of the chat. Relative paths are read from the chat's folder.
const CHAT_PATH_EXT = /\.(py|js|mjs|cjs|ts|tsx|jsx|vue|svelte|md|txt|json|ya?ml|toml|ini|cfg|conf|env|html?|css|scss|sh|bash|zsh|go|rs|java|kt|swift|c|h|cc|cpp|hpp|cs|rb|php|sql|ipynb|csv|tsv|log|lock|xml|svg|png|jpe?g|gif|webp|pdf|mp4|webm|mp3|wav|pt|pth|ckpt|safetensors|onnx|gguf|bin|zip|tar|gz|dockerfile)$/i;
function chatPathOf(text) {
  const t = String(text || '').trim().replace(/:\d+(:\d+)?$/, '');            // file.py:12 → file.py
  if (!t || t.length > 400 || /\s|:\/\/|[`*<>|"'$(){};,]/.test(t) || !/[a-z~]/i.test(t)) return '';
  if (/^(node|next|vue|react|nuxt|express|three|d3|chart|alpine|ember|backbone)\.js$/i.test(t)) return '';   // names, not files
  if (/^~(\/|$)/.test(t)) return t;
  if (t.startsWith('/')) return /^\/(home|root|tmp|srv|opt|mnt|data|workspace|Users)\//.test(t) ? t : '';
  if (t.includes('/')) return /^(\.{1,2}\/)?[\w.@+-]+(\/[\w.@+-]*)+$/.test(t) ? t : '';
  return /^[\w@+-][\w.@+-]*$/.test(t) && CHAT_PATH_EXT.test(t) ? t : '';
}
const chatPathSeen = new WeakSet();
function markChatPaths(root) {
  for (const c of root.querySelectorAll('.text-content code')) {
    if (chatPathSeen.has(c)) continue;
    chatPathSeen.add(c);
    if (c.closest('pre')) continue;
    const p = chatPathOf(c.textContent);
    if (!p) continue;
    c.classList.add('chat-path');
    c.dataset.path = p;
    c.title = 'Open in Files';
    c.setAttribute('role', 'link');
    c.tabIndex = 0;
  }
}
async function openChatPath(given) {
  const sess = getCurrentSession();
  const node = sess ? (sess.nodeId || 'local') : 'local';
  const base = ((sess && sess.workdir) || NEXMESH_HOME).replace(/\/+$/, '');
  const full = /^(\/|~)/.test(given) ? given : base + '/' + given.replace(/^\.\//, '');
  const prev = fbNodeId;
  fbNodeId = node;
  let data = null;
  try { const res = await fetch(fbFilesUrl(full)); if (res.ok) data = await res.json(); } catch (_) { /* told below */ }
  fbNodeId = prev;
  if (data && data.outside) { nexusAlert('Only what is inside the home folder can be opened.'); return; }
  if (data && data.missing) { nexusAlert('Not found: ' + given); return; }
  if (data && !data.file && !data.error) { openFileBrowser(node, data.path || full); return; }
  // a file (or a machine whose NexMesh cannot tell yet): its folder, with the file open
  const path = (data && data.path) || full;
  const cut = path.lastIndexOf('/');
  openFileBrowser(node, cut > 0 ? path.slice(0, cut) : '/');
  fbOpenFile(path, path.slice(cut + 1));
}
{
  const box = document.getElementById('messages');
  let later = 0;     // a streaming answer changes many times a second: look at most every 300 ms
  new MutationObserver(() => { if (!later) later = setTimeout(() => { later = 0; markChatPaths(box); }, 300); })
    .observe(box, { childList: true, subtree: true });
  markChatPaths(box);
  const go = e => {
    const c = e.target.closest && e.target.closest('code.chat-path');
    if (!c || (e.type === 'keydown' && e.key !== 'Enter')) return;
    e.preventDefault();
    openChatPath(c.dataset.path);
  };
  box.addEventListener('click', go);
  box.addEventListener('keydown', go);
}

function closeFilesBrowser() {
  resetFileViewer();
  document.getElementById('files-panel').classList.remove('open');
  document.getElementById('files-panel').classList.remove('viewing');
  fbViewingFile = false;
}

document.getElementById('file-wrap-btn').addEventListener('click', toggleCodeWrap);
document.getElementById('files-back-btn').addEventListener('click', () => {
  if (fbViewingFile) {
    fbViewingFile = false;
    resetFileViewer();
    document.getElementById('files-panel').classList.remove('viewing');
    setPathText(document.getElementById('files-path-text'), fbCurPath);
    document.getElementById('files-back-btn').disabled = (fbCurPath === '/');
  } else {
    const parent = fbCurPath.split('/').slice(0, -1).join('/') || '/';
    fbLoadDir(parent);
  }
});
document.getElementById('files-close').addEventListener('click', closeFilesBrowser);
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && document.getElementById('files-panel').classList.contains('open')) {
    closeFilesBrowser();
  }
});

// ── Event listeners ──
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js');
}
bindAppViewport();
function setSideCollapsed(on) {
  document.body.classList.toggle('side-collapsed', on);
  const brand = document.getElementById('sidebar-brand');
  brand.title = on ? 'Expand side bar (Ctrl+B)' : '';
  brand.setAttribute('aria-label', on ? 'Expand side bar' : 'NexMesh');
  document.getElementById('side-toggle').setAttribute('aria-pressed', String(!on));
  try { localStorage.setItem('nexus_side_collapsed', on ? '1' : ''); } catch (_) {}
}
function toggleSide() { setSideCollapsed(!document.body.classList.contains('side-collapsed')); }
setSideCollapsed((() => { try { return !!localStorage.getItem('nexus_side_collapsed'); } catch (_) { return false; } })());
document.getElementById('side-toggle').addEventListener('click', toggleSide);
document.getElementById('sidebar-brand').addEventListener('click', () => { if (document.body.classList.contains('side-collapsed')) toggleSide(); });

document.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'b' && DESKTOP_MQ.matches) { e.preventDefault(); toggleSide(); }
});
// On a wide screen the side bar opens straight into the project you are working in,
// listing just its sessions; the back arrow leads to the other projects.
function openSidebarDesktop() {
  const cur = getCurrentSession();
  const started = cur && ((cur.messages && cur.messages.length) || cur.claudeSessionId);
  if (!started) { openSidebar(); return; }
  const nodeId = cur.nodeId || 'local';
  document.getElementById('sidebar').classList.add('open');
  enterProject({ nodeId, nodeName: cur.nodeName || (nodeId === 'local' ? NEXMESH_HOST_NAME : nodeId), cwd: cur.workdir || NEXMESH_HOME });
}
if (DESKTOP_MQ.matches) openSidebarDesktop();
DESKTOP_MQ.addEventListener('change', (e) => { if (e.matches) openSidebarDesktop(); else closeSidebar(); });
document.getElementById("terminal-close").addEventListener("click", closeTerminal);
document.getElementById("terminal-node-btn").addEventListener("click", switchTerminalNode);
document.getElementById("sidebar-close").addEventListener("click", closeSidebar);
document.getElementById("sidebar-overlay").addEventListener("click", closeSidebar);
document.getElementById("new-btn").addEventListener("click", openSidebar);
document.getElementById("files-btn").addEventListener("click", () => {
  const sess = sessions.find(s => s.id === currentLocalId);
  const nodeId = sess ? (sess.nodeId || 'local') : 'local';
  const startPath = (sess && sess.workdir) ? sess.workdir : NEXMESH_HOME;
  openFileBrowser(nodeId, startPath);
});
document.getElementById("terminal-btn").addEventListener("click", () => {
  const place = currentChatPlace();
  openTerminal(place.node, place.cwd);
});
sendBtn.addEventListener("click", () => { if (running()) stopTask(); else send(); });
promptEl.addEventListener("keydown", e => {
  if (typeof handleCommandMenuKey === "function" && handleCommandMenuKey(e)) return;
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
});
promptEl.addEventListener("focus", updateAppViewport);
promptEl.addEventListener("blur", updateAppViewport);
promptEl.addEventListener("input", () => {
  promptEl.style.height = "auto";
  promptEl.style.height = Math.min(promptEl.scrollHeight, 160) + "px";
  updateAppViewport();
  if (typeof updateCommandMenu === "function") updateCommandMenu();
});
messagesEl.addEventListener("click", e => {
  const btn = e.target.closest('.starter-btn');
  if (!btn) return;
  promptEl.value = btn.dataset.prompt || '';
  promptEl.dispatchEvent(new Event('input'));
  promptEl.focus();
});
