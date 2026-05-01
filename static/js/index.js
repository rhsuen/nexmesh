const EMPTY_HTML = `
  <div class="empty-state">
    <div class="empty-card">
      <div class="empty-title">直接講你要完成什麼</div>
      <div class="empty-text">主畫面只保留聊天主流程。節點與目錄在上方，歷史、檔案、終端機在下方快捷列。</div>
    </div>
    <div class="starter-list">
      <button class="starter-btn" data-prompt="幫我看目前專案結構，整理出最重要的檔案與用途">先理解專案</button>
      <button class="starter-btn" data-prompt="幫我找出目前專案最需要優先修的可用性問題">找可用性問題</button>
      <button class="starter-btn" data-prompt="請先讀主要檔案，然後直接幫我修改目前最明顯的問題">直接開始修改</button>
    </div>
  </div>
`;

// ── Syntax highlighting + marked setup ──
if (typeof hljs !== 'undefined' && typeof marked !== 'undefined') {
  hljs.registerLanguage && hljs.configure({ ignoreUnescapedHTML: true });
  marked.use({
    renderer: {
      code({ text, lang }) {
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
function addCodeCopyButtons(container) {
  container.querySelectorAll('pre').forEach(pre => {
    if (pre.querySelector('.code-copy-btn')) return;
    const btn = document.createElement('button');
    btn.className = 'code-copy-btn';
    btn.textContent = '複製';
    btn.addEventListener('click', e => {
      e.stopPropagation();
      const code = pre.querySelector('code');
      const text = code ? code.textContent : pre.textContent;
      const finish = () => {
        btn.textContent = '已複製'; btn.classList.add('copied');
        setTimeout(() => { btn.textContent = '複製'; btn.classList.remove('copied'); }, 2000);
      };
      navigator.clipboard.writeText(text).then(finish).catch(() => {
        try {
          const ta = document.createElement('textarea');
          ta.value = text; ta.style.cssText = 'position:fixed;opacity:0';
          document.body.appendChild(ta); ta.select(); document.execCommand('copy');
          document.body.removeChild(ta);
        } catch(_) {}
        finish();
      });
    });
    pre.appendChild(btn);
  });
}

const messagesEl    = document.getElementById("messages");
const promptEl      = document.getElementById("prompt");
const sendBtn       = document.getElementById("send-btn");
const statusEl      = document.getElementById("status");
const workdirEl     = document.getElementById("workdir");
const sessionListEl = document.getElementById("session-list");
const contextSummaryEl = document.getElementById("context-summary");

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
function providerLabel(provider) {
  return provider === 'codex' ? 'Codex' : 'Claude';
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
    workdir: sess.workdir || '/home/youruser',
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
      workdir: s.workdir || '/home/youruser',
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
      sessions[0].title === '新對話' &&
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
      sessions = sessions.filter(s => s.imported || s.claudeSessionId || s.messages.length > 0 || s.title !== '新對話');
      changed = true;
    }
    if (!changed) return false;
    const current = sessions.find(s => s.id === currentLocalId);
    const next = current || [...sessions].sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0))[0];
    if (next) {
      currentLocalId = next.id;
      sessionId = resumableSessionId(next);
      workdirEl.value = next.workdir || '/home/youruser';
      renderMessages(next.messages);
    }
    saveSessions(true);
    renderSessionList();
    updateContextUI();
    return true;
  } catch {
    return false;
  }
}
function _historyToMessages(apiMsgs) {
  const result = [];
  for (const msg of apiMsgs) {
    if (msg.role === 'user') {
      result.push({ role: 'user', text: msg.text || '' });
    } else if (msg.role === 'assistant') {
      result.push({ role: 'assistant', blocks: (msg.blocks || []).map(b => {
        if (b.type === 'text') return { type: 'text', text: b.text || '' };
        if (b.type === 'tool_use') return { type: 'tool_use', name: b.name, input: b.input };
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
function shortTitle(text, fallback = '新對話') {
  if (!text) return fallback;
  return text.length > 28 ? text.slice(0, 28) + '…' : text;
}
function pathLabel(path) {
  const short = (path || '/home/youruser').replace('/home/youruser', '~');
  if (short === '') return '~';
  const parts = short.split('/').filter(Boolean);
  if (!parts.length) return '~';
  return parts.slice(-2).join('/');
}
function updateContextUI() {
  const sess = getCurrentSession();
  const title = sess ? shortTitle(sess.title) : '新對話';
  const engineLabel = sess ? (sess.providerLabel || providerLabel(sessionProvider(sess))) : 'Claude';
  const workdir = sess ? (sess.workdir || '/home/youruser') : '/home/youruser';
  contextSummaryEl.textContent = `${title} · ${engineLabel} · ${pathLabel(workdir)}`;
  contextSummaryEl.title = `${title} · ${engineLabel} · ${workdir}`;
}
function saveSessionMessages(localId, touchTime) {
  const sess = sessions.find(s => s.id === localId);
  if (!sess) return;
  if (touchTime) sess.updatedAt = Date.now();
  saveSessions(!!touchTime);
}
function saveCurrentMessages() { saveSessionMessages(currentLocalId, false); }
function refreshSidebarIfOpen() {
  if (document.getElementById('sidebar').classList.contains('open')) {
    refreshSidebarSummaries();
  }
}

// ── Sidebar ──
function openSidebar() {
  document.getElementById('sidebar').classList.add('open');
  document.getElementById('sidebar-overlay').classList.add('open');
  refreshSidebarSummaries();
}

async function refreshSidebarSummaries() {
  const importMeta = document.getElementById('import-meta');
  const remoteContainer = document.getElementById('remote-sessions-section');
  try {
    const res = await fetch('/api/sessions');
    const data = await res.json();
    const existing = new Set(sessions.map(s => importedSessionKey(s)).filter(k => !k.endsWith(':')));
    const importable = (data.sessions || []).filter(s => {
      const key = sessionKey(s.source || 'claude', s.session_id, 'local');
      return !existing.has(key);
    }).length;
    importMeta.textContent = importable > 0 ? `${importable} 可匯入` : '已同步';
  } catch (_) {
    importMeta.textContent = '讀取失敗';
  }

  try {
    const res = await fetch('/api/nodes');
    if (!res.ok) throw new Error('nodes');
    const data = await res.json();
    const remoteNodes = (data.nodes || []).filter(n => n.id !== 'local');
    if (remoteNodes.length === 0) {
      remoteContainer.innerHTML = '<div class="sidebar-empty-note">目前沒有可用的遠端節點。主流程會先使用本機節點。</div>';
      return;
    }
    remoteContainer.innerHTML = '';
    for (const node of remoteNodes) {
      const section = document.createElement('div');
      section.className = 'remote-node-section';
      const header = document.createElement('div');
      header.className = 'remote-node-header';
      header.innerHTML = `
        <span class="section-icon">💻</span>
        <span class="section-label">${escHtml(node.name)}</span>
        <span class="section-meta">${node.status === 'online' ? '可用' : '離線'}</span>
        <span class="chevron">▶</span>
      `;
      const list = document.createElement('div');
      list.className = 'remote-node-list';
      const inner = document.createElement('div');
      inner.className = 'remote-node-list-inner';
      list.appendChild(inner);
      header.addEventListener('click', () => {
        const opening = !header.classList.contains('open');
        header.classList.toggle('open');
        list.classList.toggle('open');
        if (opening && node.status === 'online') _fetchRemoteNodeSessions(node, inner);
      });
      if (node.status !== 'online') {
        inner.innerHTML = '<div class="sidebar-empty-note" style="margin:10px 0 0">節點目前離線，稍後再試。</div>';
      }
      section.appendChild(header);
      section.appendChild(list);
      remoteContainer.appendChild(section);
    }
  } catch (_) {
    remoteContainer.innerHTML = '<div class="sidebar-empty-note">目前無法讀取遠端節點資訊。</div>';
  }
}

document.getElementById('import-header').addEventListener('click', () => {
  const header = document.getElementById('import-header');
  const list = document.getElementById('import-list');
  const opening = !header.classList.contains('open');
  header.classList.toggle('open');
  list.classList.toggle('open');
  if (opening) loadImportSessions();
});

async function loadImportSessions() {
  const inner = document.getElementById('import-list-inner');
  const importMeta = document.getElementById('import-meta');
  inner.innerHTML = '<div style="padding:10px 2px;font-size:12px;color:var(--faint);text-align:center">載入中…</div>';
  try {
    const res = await fetch('/api/sessions');
    const data = await res.json();
    const existing = new Set(sessions.map(s => importedSessionKey(s)).filter(k => !k.endsWith(':')));
    const newOnes = (data.sessions || []).filter(s => {
      const key = sessionKey(s.source || 'claude', s.session_id, 'local');
      return !existing.has(key);
    }).sort((a, b) => (b.modified || 0) - (a.modified || 0));
    if (newOnes.length === 0) {
      importMeta.textContent = '已同步';
      inner.innerHTML = '<div style="padding:10px 2px;font-size:12px;color:var(--faint);text-align:center">無新 session</div>';
      return;
    }
    importMeta.textContent = `${newOnes.length} 可匯入`;
    inner.innerHTML = '';
    const now = new Date();
    for (const s of newOnes) {
      inner.appendChild(_makeImportItem(s, now, () => importSession(s)));
    }
  } catch(e) {
    importMeta.textContent = '讀取失敗';
    inner.innerHTML = '<div style="padding:10px 2px;font-size:12px;color:var(--red);text-align:center">載入失敗</div>';
  }
}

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
  markImportedSessionRestored(sess);
  sessions.unshift(sess);
  saveSessions(true);
  persistImportedSessions();
  currentLocalId = sess.id;
  sessionId = resumableSessionId(sess);
  messagesEl.innerHTML = '<div style="text-align:center;color:var(--faint);font-size:12px;padding:30px 0">載入對話歷史中...</div>';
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
    ? d.toLocaleTimeString('zh-TW', { hour: '2-digit', minute: '2-digit' })
    : d.toLocaleDateString('zh-TW', { month: 'numeric', day: 'numeric' }) + ' ' +
      d.toLocaleTimeString('zh-TW', { hour: '2-digit', minute: '2-digit' });
  const metaParts = [dateStr];
  if (s.source_label) metaParts.push(s.source_label);
  if (extraMeta) metaParts.push(extraMeta);
  if (imported) metaParts.push('已匯入');
  const item = document.createElement('div');
  item.className = 'import-item' + (imported ? ' imported' : '');
  item.innerHTML = `
    <div class="import-item-title">${escHtml((s.last_prompt || '').slice(0, 60))}</div>
    <div class="import-item-meta">${metaParts.map((p,i) => i ? `<span class="dot">·</span>${escHtml(p)}` : escHtml(p)).join('')}</div>
  `;
  item.addEventListener('click', onClick);
  return item;
}

async function loadRemoteSessions() {
  return refreshSidebarSummaries();
}

async function _fetchRemoteNodeSessions(node, innerEl) {
  innerEl.innerHTML = '<div style="padding:10px 2px;font-size:12px;color:var(--faint);text-align:center">載入中…</div>';
  try {
    const res = await fetch(`/api/proxy/${node.id}/api/sessions`);
    if (!res.ok) { innerEl.innerHTML = '<div style="padding:10px 2px;font-size:12px;color:var(--red);text-align:center">載入失敗</div>'; return; }
    const data = await res.json();
    const all = (data.sessions || []).sort((a, b) => (b.modified || 0) - (a.modified || 0));
    if (all.length === 0) {
      innerEl.innerHTML = '<div style="padding:10px 2px;font-size:12px;color:var(--faint);text-align:center">無 session</div>';
      return;
    }
    const existingMap = new Map(
      sessions
        .filter(s => s.claudeSessionId)
        .map(s => [importedSessionKey(s), s.id])
    );
    innerEl.innerHTML = '';
    const now = new Date();
    for (const s of all) {
      const key = sessionKey(s.source || 'claude', s.session_id, node.id);
      const localId = existingMap.get(key);
      const cwdMeta = s.cwd ? s.cwd.split('/').slice(-2).join('/') : null;
      if (localId) {
        innerEl.appendChild(_makeImportItem(s, now, () => { switchSession(localId); closeSidebar(); }, cwdMeta, true));
      } else {
        innerEl.appendChild(_makeImportItem(s, now, () => importRemoteSession(node, s), cwdMeta, false));
      }
    }
  } catch(e) {
    innerEl.innerHTML = '<div style="padding:10px 2px;font-size:12px;color:var(--red);text-align:center">載入失敗</div>';
  }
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
  markImportedSessionRestored(sess);
  sessions.unshift(sess);
  saveSessions(true);
  persistImportedSessions();
  currentLocalId = sess.id;
  sessionId = resumableSessionId(sess);
  workdirEl.value = sess.workdir;
  messagesEl.innerHTML = '<div style="text-align:center;color:var(--faint);font-size:12px;padding:30px 0">載入對話歷史中...</div>';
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

function closeSidebar() {
  document.getElementById('sidebar').classList.remove('open');
  document.getElementById('sidebar-overlay').classList.remove('open');
}

function renderSessionList() {
  sessionListEl.innerHTML = '';
  const now = new Date();
  const getTs = s => s.updatedAt || (s.createdAt ? new Date(s.createdAt).getTime() : 0);
  const sorted = [...sessions].sort((a, b) => getTs(b) - getTs(a));
  if (sorted.length === 0) {
    sessionListEl.innerHTML = '<div class="sidebar-empty-note">還沒有對話。先從主畫面輸入任務，或建立一個新對話。</div>';
    return;
  }
  for (const sess of sorted) {
    const item = document.createElement('div');
    item.className = 'session-item' + (sess.id === currentLocalId ? ' active' : '');
    const ts = sess.updatedAt || (sess.createdAt ? new Date(sess.createdAt).getTime() : 0);
    const d = new Date(ts);
    const isToday = d.toDateString() === now.toDateString();
    const dateStr = isToday
      ? d.toLocaleTimeString('zh-TW', { hour: '2-digit', minute: '2-digit' })
      : d.toLocaleDateString('zh-TW', { month: 'numeric', day: 'numeric' }) + ' ' +
        d.toLocaleTimeString('zh-TW', { hour: '2-digit', minute: '2-digit' });
  const isRemote = sess.nodeId && sess.nodeId !== "local";
    const badgeHtml = isRemote
      ? `<span class="node-badge remote">${escHtml(sess.nodeName || sess.nodeId)}</span>`
      : '';
    const subtitle = `${escHtml(sess.providerLabel || providerLabel(sessionProvider(sess)))} · ${sess.workdir ? escHtml(pathLabel(sess.workdir)) : '尚未設定目錄'}`;
    item.innerHTML = `
      <div class="session-item-dot"></div>
      <div class="session-item-info">
        <div class="session-item-title-row">
          <div class="session-item-title">${escHtml(sess.title)}</div>
          ${badgeHtml}
        </div>
        <div class="session-item-subtitle">${subtitle}</div>
        <div class="session-item-date">${dateStr}</div>
      </div>
      <button class="session-delete" title="刪除">✕</button>
    `;
    item.querySelector('.session-delete').addEventListener('click', e => {
      e.stopPropagation();
      deleteSession(sess.id);
    });
    item.addEventListener('click', () => switchSession(sess.id));
    sessionListEl.appendChild(item);
  }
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
    title: "新對話",
    workdir: "/home/youruser",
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
async function newSession() {
  const current = getCurrentSession();
  let nodes = [];
  try {
    const res = await fetch('/api/nodes');
    if (!res.ok) return;
    const data = await res.json();
    nodes = data.nodes || [];
  } catch(_) {
    return;
  }

  let selectedNode;
  try {
    selectedNode = await openNodeModal(nodes);
  } catch(_) {
    return;
  }

  const defaultProvider = current ? sessionProvider(current) : 'claude';
  let selected;
  try {
    selected = await openProviderModal(defaultProvider);
  } catch(_) {
    return;
  }

  closeSidebar();
  // Disconnect current stream (task keeps running on server)
  const prevSS = getSS(currentLocalId);
  if (prevSS.abortCtrl) { prevSS.abortCtrl.abort(); prevSS.abortCtrl = null; }
  saveCurrentMessages();
  const sess = createSessionObj({
    workdir: current ? (current.workdir || '/home/youruser') : '/home/youruser',
    nodeId: selectedNode.id,
    nodeName: selectedNode.name,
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
  renderSessionList();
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
  sessionId = resumableSessionId(sess);
  workdirEl.value = sess.workdir || '/home/youruser';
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
    messagesEl.innerHTML = '<div style="text-align:center;color:var(--faint);font-size:12px;padding:30px 0">載入中…</div>';
    try {
      const res = await fetch(historyUrlForSession(sess));
      if (res.ok) {
        const data = await res.json();
        sess.messages = _historyToMessages(data.messages || []);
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


function makeToolBlock(name, input) {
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
  if (extraCount > 0) hint.textContent = `… 還有 ${extraCount} 行`;
  body.appendChild(hint);

  t.appendChild(header);
  t.appendChild(body);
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

function renderMessages(msgs) {
  if (!Array.isArray(msgs) || msgs.length === 0) {
    messagesEl.innerHTML = EMPTY_HTML;
    return;
  }
  messagesEl.innerHTML = '';
  for (const msg of msgs) {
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
          b.appendChild(makeToolBlock(block.name, block.input));
        } else if (block.type === 'error') {
          const eb = document.createElement('div');
          eb.className = 'error-block';
          eb.textContent = `錯誤：${block.message}`;
          b.appendChild(eb);
        } else if (block.type === 'aborted') {
          const ab = document.createElement('div');
          ab.className = 'error-block';
          ab.textContent = '已中斷';
          b.appendChild(ab);
        } else if (block.type === 'result') {
          const rb = document.createElement('div');
          rb.className = 'result-block';
          rb.textContent = `✓ 完成  $${(block.cost || 0).toFixed(4)}`;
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
    b.innerHTML = '<div class="thinking-row"><div class="thinking-dots"><span></span><span></span><span></span></div><span class="thinking-label">思考中</span></div>';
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
  btn.textContent = "複製";
  btn.addEventListener("click", () => {
    const text = getText();
    if (!text) return;
    navigator.clipboard.writeText(text).then(() => {
      btn.textContent = "已複製"; btn.classList.add("copied");
      setTimeout(() => { btn.textContent = "複製"; btn.classList.remove("copied"); }, 2000);
    }).catch(() => {
      const ta = document.createElement("textarea");
      ta.value = text; ta.style.cssText = "position:fixed;opacity:0";
      document.body.appendChild(ta); ta.select(); document.execCommand("copy");
      document.body.removeChild(ta);
      btn.textContent = "已複製"; btn.classList.add("copied");
      setTimeout(() => { btn.textContent = "複製"; btn.classList.remove("copied"); }, 2000);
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
  statusEl.textContent = v ? "執行中" : "待機中";
  statusEl.className = v ? "running" : "";
}
function updateUIForSession(localId) {
  const v = getSS(localId).running;
  setSendBtnIcon(v);
  sendBtn.classList.toggle("stop", v);
  statusEl.textContent = v ? "執行中" : "待機中";
  statusEl.className = v ? "running" : "";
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
    bubble.innerHTML = '<div class="error-block">已中斷</div>';
  }
}

// ── Stream task (reusable for new tasks and reconnection) ──
async function streamTask(taskId, bubble, localId) {
  const ss = getSS(localId);
  let textEl = null;
  let rawText = "";
  let taskDone = false;
  let cursorEl = null;
  const myStreamId = ++ss.streamId;
  const currentAssistantMsg = { role: 'assistant', blocks: [] };
  let currentTextBlock = null;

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
    }
  }

  function twFlush() {
    if (twTimer) { clearTimeout(twTimer); twTimer = null; }
    twDisplayed = rawText.length;
    twEnsureEl();
    if (typeof marked !== "undefined") {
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
      textEl.textContent = rawText.slice(0, twDisplayed);
      textEl.classList.remove("md");
    }
    if (!twTimer && twDisplayed < rawText.length) {
      twStep();
    }
  }

  function twStep() {
    if (myStreamId !== ss.streamId) return;
    if (twDisplayed >= rawText.length) { twTimer = null; return; }
    twDisplayed++;
    textEl.textContent = rawText.slice(0, twDisplayed);
    textEl.classList.remove("md");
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
      bubble.innerHTML = '<div class="thinking-row"><div class="thinking-dots"><span></span><span></span><span></span></div><span class="thinking-label">思考中</span></div>';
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
        handleEvent(ev);
      }
    }
  } catch(e) {
    // 不顯示網路中斷錯誤，重連邏輯會處理
  }

  finalize();

  function finalize() {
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
    const s = sessions.find(x => x.id === localId);
    if (currentAssistantMsg.blocks.length > 0 && s) {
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
    if (ev.type === "done") { taskDone = true; return; }
    if (ev.type === "aborted") {
      clearThinkingDots(bubble);
      bubble.innerHTML = '<div class="error-block">已中斷</div>';
      currentAssistantMsg.blocks.push({ type: 'aborted' });
      const s = sessions.find(x => x.id === localId);
      if (s) { s.activeTaskId = null; saveSessions(true); }
      setRunning(localId, false);
      return;
    }

    if (ev.type === "error") {
      clearThinkingDots(bubble);
      bubble.innerHTML += `<div class="error-block">錯誤：${escHtml(ev.message)}</div>`;
      currentAssistantMsg.blocks.push({ type: 'error', message: ev.message });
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
          // Keep streaming cursor after textEl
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
        if (block.type === "tool_use") {
          clearThinkingDots(bubble);
          twFlush(); // render markdown before appending tool block
          currentTextBlock = null;
          currentAssistantMsg.blocks.push({ type: 'tool_use', name: block.name, input: block.input });
          bubble.appendChild(makeToolBlock(block.name, block.input));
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
      r.textContent = `✓ 完成  $${cost.toFixed(4)}`;
      bubble.appendChild(r);
    }
  }
}

// ── Send ──
async function send() {
  const msg = promptEl.value.trim();
  if (!msg) return;
  if (running()) return;

  promptEl.value = "";
  promptEl.style.height = "auto";

  const myLocalId = currentLocalId;
  const placeholder = messagesEl.querySelector('.empty-state');
  if (placeholder) placeholder.remove();

  collapseAllToolBlocks();
  addUserMsg(msg);
  const curSessForMsg = getCurrentSession();
  if (curSessForMsg) {
    curSessForMsg.messages = curSessForMsg.messages || [];
    curSessForMsg.messages.push({ role: 'user', text: msg });
  }
  updateContextUI();
  setRunning(myLocalId, true);

  const sess = getCurrentSession();
  if (sess && sess.title === "新對話") {
    sess.title = msg.slice(0, 40) + (msg.length > 40 ? "…" : "");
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
      keepalive: true,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: msg,
        workdir: workdirEl.value,
        session_id: sessionId,
        node_id: curSess ? (curSess.nodeId || "local") : "local",
        provider: curSess ? (curSess.provider || "claude") : "claude",
        client_task_id: taskId,
      }),
    });
    const data = await res.json();
    taskId = data.task_id || taskId;
  } catch(e) {
    if (sess) { sess.activeTaskId = null; saveSessions(true); }
    bubble.innerHTML = `<div class="error-block">連線錯誤：${escHtml(String(e))}</div>`;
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
  renderMessages([]);
} else {
  const getTs2 = s => s.updatedAt || (s.createdAt ? new Date(s.createdAt).getTime() : 0);
  const mostRecent = [...sessions].sort((a, b) => getTs2(b) - getTs2(a))[0];
  currentLocalId = mostRecent.id;
  sessionId = resumableSessionId(mostRecent);
  workdirEl.value = mostRecent.workdir || '/home/youruser';
  // Show loading state if we have server history to fetch; bootstrapSessions will render it.
  if (mostRecent.claudeSessionId && !mostRecent.activeTaskId) {
    messagesEl.innerHTML = '<div style="text-align:center;color:var(--faint);font-size:12px;padding:30px 0">載入中…</div>';
  } else {
    renderMessages(mostRecent.messages);
    setTimeout(() => scrollBottom(), 50);
  }
}
renderSessionList();
updateContextUI();

// ── Restore persisted imported-session refs, then refresh from disk history ──
(async function bootstrapSessions() {
  const restored = await loadPersistedImportedSessions();
  const hasImported = sessions.some(s => s.imported && s.claudeSessionId);
  if (hasImported) persistImportedSessions();

  // On page load: if current session has a pending activeTaskId, reconnect.
  setTimeout(reconnectIfNeeded, 300);

  const imported = sessions.filter(s => s.claudeSessionId);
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
      const lastUser = [...msgs].reverse().find(m => m.role === 'user');
      if (lastUser) sess.title = lastUser.text.slice(0, 40) + (lastUser.text.length > 40 ? '…' : '');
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
})();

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
let termNodeId = 'local';
let termNodeLabel = 'Local';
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
    overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.6);z-index:60;display:flex;align-items:flex-end;justify-content:center';
    const sheet = document.createElement('div');
    sheet.style.cssText = 'background:var(--surface);border-radius:16px 16px 0 0;width:100%;max-width:480px;padding:16px;display:flex;flex-direction:column;gap:8px';
    sheet.innerHTML = '<div style="font-size:13px;font-weight:700;color:var(--muted);padding:0 4px 6px">選擇終端機節點</div>';
    for (const n of nodes) {
      const offline = n.status === 'offline';
      const btn = document.createElement('button');
      btn.style.cssText = `background:${n.id===termNodeId?'rgba(88,166,255,.12)':'rgba(255,255,255,.04)'};border:1px solid ${n.id===termNodeId?'rgba(88,166,255,.3)':'rgba(255,255,255,.08)'};color:${offline?'var(--faint)':'var(--text)'};border-radius:10px;padding:12px 14px;text-align:left;cursor:${offline?'default':'pointer'};font-size:14px;font-weight:600;display:flex;align-items:center;gap:8px`;
      btn.innerHTML = `<span style="width:8px;height:8px;border-radius:50%;background:${offline?'var(--faint)':'#3fb950'};flex-shrink:0"></span>${escHtml(n.name)}${offline?' <span style="font-size:11px;color:var(--faint);font-weight:400">離線</span>':''}`;
      if (!offline) btn.addEventListener('click', () => { document.body.removeChild(overlay); resolve(n); });
      sheet.appendChild(btn);
    }
    overlay.addEventListener('click', e => { if (e.target === overlay) { document.body.removeChild(overlay); resolve(null); } });
    overlay.appendChild(sheet);
    document.body.appendChild(overlay);
  });
}

async function openTerminal() {
  const selected = await _pickTerminalNode();
  if (!selected) return;

  if (selected.id !== termNodeId) {
    if (termWs) { termWs.onclose = null; termWs.close(); termWs = null; }
    termNodeId = selected.id;
    termNodeLabel = selected.name;
    termSessionId = '';
    localStorage.removeItem('term_session_id');
    document.getElementById('terminal-node-label').textContent = termNodeLabel;
    if (term) term.clear();
  }

  document.getElementById('terminal-panel').classList.add('open');
  bindTerminalViewport();

  if (!term) {
    term = new Terminal({
      theme: {
        background: '#0d1117', foreground: '#e6edf3',
        cursor: '#58a6ff', selectionBackground: '#30363d',
        black: '#0d1117', brightBlack: '#484f58',
      },
      fontFamily: 'monospace', fontSize: 13,
      lineHeight: 1.2, cursorBlink: true,
    });
    fitAddon = new FitAddon.FitAddon();
    term.loadAddon(fitAddon);
    term.open(document.getElementById('terminal-container'));
    fitAddon.fit();
    connectTerminal();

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
  termSessionId = '';
  localStorage.removeItem('term_session_id');
  document.getElementById('terminal-node-label').textContent = termNodeLabel;
  if (term) term.clear();
  connectTerminal();
}

function sendResize() {
  if (termWs && termWs.readyState === WebSocket.OPEN && term) {
    termWs.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows }));
  }
}

function connectTerminal() {
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const params = new URLSearchParams();
  if (termSessionId) params.set('session_id', termSessionId);
  if (termNodeId && termNodeId !== 'local') params.set('node_id', termNodeId);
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
      const isHttp = node.url && node.url.startsWith('http://');
      item.innerHTML = `
        <div class="node-dot${offline ? ' offline' : ''}"></div>
        <div class="node-item-info">
          <div class="node-item-name">${escHtml(node.name)}${isHttp ? ' <span title="未加密連線，建議使用 HTTPS" style="color:#f0883e;font-size:11px">⚠ HTTP</span>' : ''}</div>
          ${node.url ? `<div class="node-item-url">${escHtml(node.url)}</div>` : '<div class="node-item-url">本機</div>'}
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

function openProviderModal(currentProvider) {
  return new Promise((resolve, reject) => {
    const overlay = document.getElementById('provider-overlay');
    const listEl = document.getElementById('provider-list');
    const options = [
      { id: 'claude', name: 'Claude', desc: '延續目前預設工作流，保持既有串流格式與續聊行為。' },
      { id: 'codex', name: 'Codex', desc: '使用 Codex CLI 建立與續跑 session，並可匯入 Codex 歷史。' },
    ];
    overlay.classList.add('open');
    listEl.innerHTML = '';
    for (const opt of options) {
      const item = document.createElement('div');
      item.className = 'node-item';
      item.innerHTML = `
        <div class="node-dot${opt.id === currentProvider ? '' : ' offline'}"></div>
        <div class="node-item-info">
          <div class="node-item-name">${opt.name}${opt.id === currentProvider ? ' <span style="color:#58a6ff;font-size:11px">預設選項</span>' : ''}</div>
          <div class="provider-item-copy">${opt.desc} 建立後會固定綁定這個引擎。</div>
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
let fbCurPath = '/home/youruser';
let fbNodeId = 'local';
let fbViewingFile = false;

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

async function fbLoadDir(path) {
  fbCurPath = path;
  fbViewingFile = false;
  const panel = document.getElementById('files-panel');
  panel.classList.remove('viewing');
  document.getElementById('files-path-text').textContent = path;
  document.getElementById('files-back-btn').disabled = (path === '/');
  const list = document.getElementById('files-list');
  list.innerHTML = '<div style="padding:20px;text-align:center;color:var(--faint);font-size:12px">載入中...</div>';
  try {
    const res = await fetch(fbFilesUrl(path));
    const data = await res.json();
    if (data.path && data.path !== path) {
      fbCurPath = data.path;
      document.getElementById('files-path-text').textContent = data.path;
    }
    list.innerHTML = '';
    const entries = data.entries || [];
    if (!entries.length) {
      list.innerHTML = '<div style="padding:20px;text-align:center;color:var(--faint);font-size:12px">此目錄為空</div>';
      return;
    }
    for (const e of entries) {
      const row = document.createElement('div');
      if (e.type === 'dir') {
        row.className = 'fb-entry fb-dir';
        row.innerHTML = `<span class="fb-icon">📁</span><span class="fb-name${e.hidden ? ' fb-hidden' : ''}">${escHtml(e.name)}</span><span class="fb-chevron">›</span>`;
        row.addEventListener('click', () => fbLoadDir(fbCurPath + '/' + e.name));
      } else {
        row.className = 'fb-entry fb-file';
        row.innerHTML = `<span class="fb-icon">${fbFileIcon(e.name)}</span><span class="fb-name${e.hidden ? ' fb-hidden' : ''}">${escHtml(e.name)}</span><span class="fb-meta">${fmtSize(e.size)}</span>`;
        row.addEventListener('click', () => fbOpenFile(fbCurPath + '/' + e.name, e.name));
      }
      list.appendChild(row);
    }
  } catch {
    list.innerHTML = '<div style="padding:20px;text-align:center;color:var(--red);font-size:12px">載入失敗</div>';
  }
}

async function fbOpenFile(path, name) {
  fbViewingFile = true;
  const panel = document.getElementById('files-panel');
  panel.classList.add('viewing');
  document.getElementById('files-back-btn').disabled = false;
  document.getElementById('files-path-text').textContent = path;
  document.getElementById('file-viewer-name').textContent = name;
  const content = document.getElementById('file-viewer-content');
  content.textContent = '載入中...';
  try {
    const res = await fetch(fbFileContentUrl(path));
    const data = await res.json();
    if (data.error) {
      content.textContent = data.error;
    } else {
      content.textContent = data.content ?? '';
    }
  } catch {
    content.textContent = '載入失敗';
  }
}

function openFileBrowser(nodeId, startPath) {
  fbNodeId = nodeId || 'local';
  fbViewingFile = false;
  document.getElementById('files-panel').classList.add('open');
  document.getElementById('files-panel').classList.remove('viewing');
  fbLoadDir(startPath || '/home/youruser');
}

function closeFilesBrowser() {
  document.getElementById('files-panel').classList.remove('open');
  document.getElementById('files-panel').classList.remove('viewing');
  fbViewingFile = false;
}

document.getElementById('files-back-btn').addEventListener('click', () => {
  if (fbViewingFile) {
    fbViewingFile = false;
    document.getElementById('files-panel').classList.remove('viewing');
    document.getElementById('files-path-text').textContent = fbCurPath;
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
document.getElementById("terminal-close").addEventListener("click", closeTerminal);
document.getElementById("terminal-node-btn").addEventListener("click", switchTerminalNode);
document.getElementById("sidebar-close").addEventListener("click", closeSidebar);
document.getElementById("sidebar-overlay").addEventListener("click", closeSidebar);
document.getElementById("sidebar-new-btn").addEventListener("click", newSession);
document.getElementById("new-btn").addEventListener("click", openSidebar);
document.getElementById("files-btn").addEventListener("click", () => {
  const sess = sessions.find(s => s.id === currentLocalId);
  const nodeId = sess ? (sess.nodeId || 'local') : 'local';
  const startPath = (sess && sess.workdir) ? sess.workdir : '/home/youruser';
  openFileBrowser(nodeId, startPath);
});
document.getElementById("terminal-btn").addEventListener("click", openTerminal);
sendBtn.addEventListener("click", () => { if (running()) stopTask(); else send(); });
promptEl.addEventListener("keydown", e => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
});
promptEl.addEventListener("focus", updateAppViewport);
promptEl.addEventListener("blur", updateAppViewport);
promptEl.addEventListener("input", () => {
  promptEl.style.height = "auto";
  promptEl.style.height = Math.min(promptEl.scrollHeight, 160) + "px";
  updateAppViewport();
});
messagesEl.addEventListener("click", e => {
  const btn = e.target.closest('.starter-btn');
  if (!btn) return;
  promptEl.value = btn.dataset.prompt || '';
  promptEl.dispatchEvent(new Event('input'));
  promptEl.focus();
});
