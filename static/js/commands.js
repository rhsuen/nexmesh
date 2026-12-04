// Slash commands handled by NexMesh itself, and the "/" menu in the composer.
//
// The CLI runs in print mode (claude -p), where interactive built-ins such as
// /status or /usage do not work. NexMesh answers them from data the CLI already
// sends with every task: the init event (model, tools, MCP servers, skills),
// rate_limit_event (plan usage) and the result event (tokens and cost).
// Every other "/name" is sent to the CLI unchanged.
//
// Loaded after index.js: it uses its globals (sessions, messagesEl, promptEl, ...).
(function () {
  'use strict';

  const GLOBAL_KEY = 'nexus_cli_global_v1';

  // ── Data recorded from the event stream ───────────────────────────────────

  function loadGlobal() {
    try { return JSON.parse(localStorage.getItem(GLOBAL_KEY)) || {}; } catch (_) { return {}; }
  }
  function saveGlobal(g) {
    try { localStorage.setItem(GLOBAL_KEY, JSON.stringify(g)); } catch (_) {}
  }

  // The skills and commands depend on the folder (project skills), so keep one list per folder
  // and a last-seen list as the fallback.
  function storeCommands(dir, commands, terminalOnly) {
    if (!Array.isArray(commands) || !commands.length) return;
    const g = loadGlobal();
    const entry = { commands, terminalOnly: terminalOnly || [], at: Date.now() };
    g.byDir = g.byDir || {};
    if (dir) g.byDir[dir] = entry;
    g.commands = commands;
    g.terminalOnly = entry.terminalOnly;
    saveGlobal(g);
  }

  function commandsFor(dir) {
    const g = loadGlobal();
    return (g.byDir && g.byDir[dir]) || { commands: g.commands || [], terminalOnly: g.terminalOnly || [], at: 0 };
  }

  /** Called for every event of a running task. Cheap for events it does not use. */
  window.recordCliEvent = function (localId, ev) {
    if (!ev || !ev.type) return;
    const isInit = ev.type === 'system' && ev.subtype === 'init';
    if (!isInit && ev.type !== 'rate_limit_event' && ev.type !== 'result') return;
    const sess = sessions.find(s => s.id === localId);
    if (!sess) return;
    const cli = sess.cli = sess.cli || {};

    if (isInit) {
      cli.init = {
        model: ev.model,
        version: ev.claude_code_version,
        cwd: ev.cwd,
        permissionMode: ev.permissionMode,
        apiKeySource: ev.apiKeySource,
        outputStyle: ev.output_style,
        fastMode: ev.fast_mode_state,
        tools: (ev.tools || []).length,
        agents: (ev.agents || []).length,
        mcp: (ev.mcp_servers || []).map(m => ({ name: m.name, status: m.status })),
        plugins: (ev.plugins || []).map(p => (typeof p === 'string' ? p : p.name)),
        skills: (ev.skills || []).length,
        at: Date.now(),
      };
      storeCommands(ev.cwd, ev.slash_commands, ev.terminal_slash_commands);
    } else if (ev.type === 'rate_limit_event' && ev.rate_limit_info) {
      const g = loadGlobal();
      g.rate = g.rate || {};
      g.rate[sess.nodeId || 'local'] = { info: ev.rate_limit_info, at: Date.now() };
      saveGlobal(g);
    } else if (ev.type === 'result') {
      // A reconnect replays the whole stream, so count each result once.
      const id = ev.uuid || `${ev.session_id}:${ev.result_index}`;
      cli.seen = cli.seen || [];
      if (cli.seen.includes(id)) return;
      cli.seen.push(id);
      if (cli.seen.length > 200) cli.seen.shift();

      const u = ev.usage || {};
      const t = cli.totals = cli.totals || { cost: 0, turns: 0, input: 0, output: 0, cacheRead: 0, cacheWrite: 0 };
      t.cost += ev.total_cost_usd || 0;
      t.turns += 1;
      t.input += u.input_tokens || 0;
      t.output += u.output_tokens || 0;
      t.cacheRead += u.cache_read_input_tokens || 0;
      t.cacheWrite += u.cache_creation_input_tokens || 0;

      // The last API call of the turn tells how full the context is.
      const lastCall = (u.iterations || []).slice(-1)[0] || u;
      const model = Object.keys(ev.modelUsage || {})[0];
      cli.last = {
        model,
        promptTokens: (lastCall.input_tokens || 0) + (lastCall.cache_read_input_tokens || 0) + (lastCall.cache_creation_input_tokens || 0),
        contextWindow: model ? (ev.modelUsage[model] || {}).contextWindow : 0,
        durationMs: ev.duration_ms,
        at: Date.now(),
      };
    }
    saveSessions();
  };

  // ── Formatting ────────────────────────────────────────────────────────────

  const fmtNum = n => Number(n || 0).toLocaleString('en-US');
  const fmtUsd = n => '$' + Number(n || 0).toFixed(4);

  function fmtAgo(ts) {
    const s = Math.max(0, Math.round((Date.now() - ts) / 1000));
    if (s < 60) return `${s}s ago`;
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    if (s < 86400) return `${Math.round(s / 3600)} h ago`;
    return `${Math.round(s / 86400)}d ago`;
  }

  function fmtReset(unixSeconds) {
    const ms = unixSeconds * 1000 - Date.now();
    const at = new Date(unixSeconds * 1000).toLocaleString('en-GB', {
      month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
    });
    if (ms <= 0) return `${at} (reset)`;
    const mins = Math.round(ms / 60000);
    const left = mins >= 1440 ? `${Math.floor(mins / 1440)}d ${Math.floor((mins % 1440) / 60)}h`
      : mins >= 60 ? `${Math.floor(mins / 60)}h ${mins % 60}m` : `${mins}m`;
    return `${at} (in ${left})`;
  }

  const WINDOW_LABELS = { five_hour: '5-hour window', seven_day: '7-day window', seven_day_opus: '7-day (Opus)', seven_day_sonnet: '7-day (Sonnet)' };

  // ── Result cards ──────────────────────────────────────────────────────────

  function h(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }

  function addCard(title, fill) {
    const placeholder = messagesEl.querySelector('.empty-state');
    if (placeholder) placeholder.remove();
    const msg = h('div', 'msg assistant sys-card');
    const bubble = h('div', 'msg-bubble');
    bubble.appendChild(h('div', 'sys-title', title));
    const body = h('div', 'sys-rows');
    fill({
      row(key, value) {
        const r = h('div', 'sys-row');
        r.appendChild(h('span', 'sys-key', key));
        r.appendChild(h('span', 'sys-val', value));
        body.appendChild(r);
      },
      bar(key, fraction, note, warn) {
        const r = h('div', 'sys-row');
        r.appendChild(h('span', 'sys-key', key));
        const v = h('span', 'sys-val');
        const track = h('div', 'sys-bar');
        const meter = h('div', warn ? 'sys-bar-fill warn' : 'sys-bar-fill');
        meter.style.width = Math.max(0, Math.min(100, fraction * 100)) + '%';
        track.appendChild(meter);
        v.appendChild(track);
        v.appendChild(h('div', 'sys-note', note));
        r.appendChild(v);
        body.appendChild(r);
      },
      note(text) { body.appendChild(h('div', 'sys-hint', text)); },
      node(el) { body.appendChild(el); },
    });
    bubble.appendChild(body);
    msg.appendChild(bubble);
    messagesEl.appendChild(msg);
    scrollBottom();
  }

  function currentCli() {
    const sess = getCurrentSession();
    return { sess, cli: (sess && sess.cli) || {} };
  }

  const NO_DATA = 'No data yet. Claude CLI reports this after you send a message.';

  // ── Local commands ────────────────────────────────────────────────────────

  function cmdStatus() {
    const { sess, cli } = currentCli();
    if (sess && sess.claudeSessionId) {   // whether the tool still holds this chat, when it can tell
      agentAction('status').then(r => {
        const st = r && r.result && r.result.status;
        if (st) addCard('/status', c => c.row('Stored by the tool', st));
      }).catch(() => {});
    }
    addCard('/status', c => {
      c.row('Engine', sess ? (sess.providerLabel || providerLabel(sessionProvider(sess))) : '—');
      c.row('Node', !sess || (sess.nodeId || 'local') === 'local' ? NEXMESH_HOST_NAME : (sess.nodeName || sess.nodeId));
      c.row('Working dir', (sess && sess.workdir) || NEXMESH_HOME);
      c.row('Chat ID', sessionId ? sessionId : 'Not started');
      const i = cli.init;
      if (!i) { c.note(NO_DATA); return; }
      c.row('Model', i.model || '—');
      c.row('Claude Code', i.version || '—');
      c.row('Login', i.apiKeySource === 'none' ? 'Subscription' : (i.apiKeySource || '—'));
      c.row('Permission mode', (i.permissionMode || '—') + (i.permissionMode === 'bypassPermissions' ? ' (NexMesh skips all confirmations)' : ''));
      c.row('Tools', `${i.tools}`);
      c.row('MCP servers', i.mcp.length ? i.mcp.map(m => `${m.name}: ${m.status}`).join('\n') : 'None');
      c.row('Plugins', i.plugins.length ? i.plugins.join(', ') : 'None');
      c.row('Skills', `${i.skills}`);
      c.row('Data from', fmtAgo(i.at));
    });
  }

  function cmdUsage() {
    const { sess, cli } = currentCli();
    const rate = (loadGlobal().rate || {})[(sess && sess.nodeId) || 'local'];
    addCard('/usage', c => {
      if (!rate) {
        c.row('Plan usage', NO_DATA);
      } else {
        const info = rate.info;
        const windows = info.unifiedWindows || {};
        const keys = Object.keys(windows);
        if (!keys.length) {
          c.row('Plan usage', info.status || '—');
        }
        for (const k of keys) {
          const w = windows[k];
          const pct = Math.round((w.utilization || 0) * 100);
          const state = w.status && w.status !== 'allowed' ? ` ${w.status}` : '';
          c.bar(WINDOW_LABELS[k] || k, w.utilization || 0, `${pct}% used · resets: ${fmtReset(w.resetsAt)}${state}`, (w.utilization || 0) >= 0.8);
        }
        if (info.isUsingOverage) c.row('Overage', 'In use');
        c.row('Data from', `${fmtAgo(rate.at)} (updated after each task)`);
      }
      const t = cli.totals;
      if (t) {
        c.row('Chat cost', `${fmtUsd(t.cost)} (estimated at API prices; subscriptions are not charged)`);
        c.row('Chat turns', String(t.turns));
        c.row('Token', `In ${fmtNum(t.input)} · Out ${fmtNum(t.output)}\nCache read ${fmtNum(t.cacheRead)} · Cache write ${fmtNum(t.cacheWrite)}`);
      }
    });
  }

  function cmdCost() {
    const { cli } = currentCli();
    addCard('/cost', c => {
      const t = cli.totals;
      if (!t) { c.note(NO_DATA); return; }
      c.row('Cost', `${fmtUsd(t.cost)} (estimated at API prices; subscriptions are not charged)`);
      c.row('Turns', String(t.turns));
      c.row('Input tokens', fmtNum(t.input));
      c.row('Output tokens', fmtNum(t.output));
      c.row('Cache read', fmtNum(t.cacheRead));
      c.row('Cache write', fmtNum(t.cacheWrite));
    });
  }

  function cmdContext() {
    const { cli } = currentCli();
    addCard('/context', c => {
      const l = cli.last;
      if (!l || !l.contextWindow) { c.note(NO_DATA); return; }
      const frac = l.promptTokens / l.contextWindow;
      c.bar('Context', frac, `~${fmtNum(l.promptTokens)} / ${fmtNum(l.contextWindow)} tokens (${(frac * 100).toFixed(1)}%)`, frac >= 0.8);
      c.row('Model', l.model || '—');
      c.note('Estimated from the input tokens of the last API call in the latest turn.');
    });
  }

  async function cmdModel(arg) {
    const { cli } = currentCli();
    const text = (arg || '').trim();
    if (!text) {
      window.NexusModels.open();           // no name given: show the picker
      return;
    }
    const r = await window.NexusModels.setFromText(text);
    addCard('/model', c => {
      if (!r || r.error) { c.row('Not changed', r ? r.error : 'Unknown error'); return; }
      c.row('Model', r.label + (r.value ? '' : ' (default)'));
      c.note(r.known === false
        ? 'This name is not in the model list. It is sent as typed; if the CLI does not accept it, you will see the error on your next message.'
        : 'Used from your next message on.');
      const i = cli.init;
      if (i && i.model) c.row('Last reply used', i.model);
    });
  }

  // Settings the tool offers besides the model (permission mode, thinking effort, ...), for this chat.
  // `category` is the ACP category of the option, so this works for any tool.
  async function cmdOption(cmd, category, arg, aliases) {
    const data = await window.NexusModels.loadOptions();
    const opt = (data.options || []).find(o => o.category === category);
    if (!opt) {
      addCard('/' + cmd, c => c.row('Not available', 'This engine does not offer that setting here.'));
      return;
    }
    let v = (arg || '').trim();
    if (!v) { window.NexusModels.open(); return; }
    v = aliases[v.toLowerCase()] || v;
    const hit = opt.choices.find(o => o.id.toLowerCase() === v.toLowerCase() || o.name.toLowerCase() === v.toLowerCase());
    addCard('/' + cmd, c => {
      if (!hit) { c.row('Not changed', 'Choose one of: ' + opt.choices.map(o => o.id).join(', ')); return; }
      window.NexusModels.setField(opt.id, hit.id === opt.current ? '' : hit.id);
      c.row(opt.name, hit.name);
      c.note('Applies from your next message. Remote machines ignore it.');
    });
  }
  const cmdPermission = (arg) => cmdOption('permission', 'mode', arg,
    { ask: 'default', manual: 'default', auto: 'bypassPermissions', off: 'bypassPermissions', allow: 'bypassPermissions' });
  const cmdEffort = (arg) => cmdOption('effort', 'thought_level', arg, {});

  function cmdHelp() {
    const g = loadGlobal();
    addCard('/help', c => {
      for (const cmd of LOCAL) c.row('/' + cmd.name, cmd.desc);
      const n = (g.commands || []).filter(x => !LOCAL.some(l => l.name === x)).length;
      c.note(`Type / to open the command menu. Other commands${n ? ` (${n} available)` : ''} are passed to Claude CLI; interactive built-ins may not work here.`);
    });
  }

  // Starts a new conversation on the same node, engine and folder.
  function cmdClear() {
    const current = getCurrentSession();
    if (!current) return;
    const prevSS = getSS(currentLocalId);
    if (prevSS.abortCtrl) { prevSS.abortCtrl.abort(); prevSS.abortCtrl = null; }
    saveCurrentMessages();
    const provider = sessionProvider(current);
    const label = current.providerLabel || providerLabel(provider);
    const sess = createSessionObj({
      workdir: current.workdir || NEXMESH_HOME,
      nodeId: current.nodeId || 'local',
      nodeName: current.nodeName,
      sessionSource: provider,
      sessionSourceLabel: label,
      provider,
      providerLabel: label,
      model: current.model || '',
      opts: { ...(current.opts || {}) },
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
  }

  // Endpoints of the machine the chat runs on (the hub, or a remote agent through the hub).
  function sessionApi(sess, path) {
    const node = (sess && sess.nodeId) || 'local';
    return node === 'local' ? path : `/api/proxy/${encodeURIComponent(node)}${path}`;
  }
  async function postJson(url, body) {
    const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    if (!res.ok) throw new Error(res.status === 404 ? 'This machine does not support it yet (update its agent).' : `HTTP ${res.status}`);
    return res.json();
  }

  // Copies the conversation into a new chat that continues from here without changing the original.
  async function cmdFork() {
    const cur = getCurrentSession();
    if (!cur || !cur.claudeSessionId) {
      addCard('/fork', c => c.row('Not available', 'Send a message first, so there is something to fork.'));
      return;
    }
    if (running()) return;
    let r;
    try {
      r = await postJson(sessionApi(cur, '/api/session/fork'),
        { source: sessionProvider(cur), session_id: cur.claudeSessionId, cwd: cur.workdir || '' });
    } catch (e) { r = { error: String(e.message || e) }; }
    if (!r || !r.session_id) {
      addCard('/fork', c => c.row('Not forked', (r && r.error) || 'Unknown error'));
      return;
    }
    saveCurrentMessages();
    const provider = sessionProvider(cur);
    const label = cur.providerLabel || providerLabel(provider);
    const sess = createSessionObj({
      workdir: cur.workdir || NEXMESH_HOME, nodeId: cur.nodeId || 'local', nodeName: cur.nodeName,
      sessionSource: provider, sessionSourceLabel: label, provider, providerLabel: label,
      model: cur.model || '', opts: { ...(cur.opts || {}) },
    });
    sess.title = `${cur.title} (fork)`;
    sess.claudeSessionId = r.session_id;
    sess.messages = JSON.parse(JSON.stringify(cur.messages || []));
    sessions.unshift(sess);
    saveSessions(true);
    currentLocalId = sess.id;
    sessionId = resumableSessionId(sess);
    workdirEl.value = sess.workdir;
    renderMessages(sess.messages);
    renderSessionList();
    updateUIForSession(currentLocalId);
    updateContextUI();
  }

  // Removes this chat from NexMesh and, through the agent, the history the tool itself stored.
  async function cmdDelete() {
    const cur = getCurrentSession();
    if (!cur) return;
    if (running()) return;
    const label = cur.providerLabel || providerLabel(sessionProvider(cur));
    if (!await nexusConfirm(`Delete this chat?\nThis also deletes the history ${label} stored for it. This cannot be undone.`, { ok: 'Delete', danger: true })) return;
    if (cur.claudeSessionId) {
      let r;
      try {
        r = await postJson(sessionApi(cur, '/api/session/delete'),
          { source: sessionProvider(cur), session_id: cur.claudeSessionId });
      } catch (e) { r = { ok: false, error: String(e.message || e) }; }
      if (!r.ok) {
        addCard('/delete', c => c.row('Not deleted', r.error || 'Unknown error'));
        return;
      }
    }
    deleteSession(cur.id);
  }

  async function agentAction(action, extra) {
    const cur = getCurrentSession();
    return postJson(sessionApi(cur, '/api/acp/action'), {
      provider: sessionProvider(cur), action, sessionId: (cur && cur.claudeSessionId) || '', cwd: (cur && cur.workdir) || '', ...(extra || {}),
    });
  }
  function reportAction(cmd, r, okText) {
    addCard(cmd, c => c.row(r && r.error ? 'Not done' : 'Done', (r && r.error) || okText));
  }

  async function cmdLogin() {
    const cur = getCurrentSession();
    const provider = sessionProvider(cur);
    let info = null;
    try {
      const res = await fetch(sessionApi(cur, '/api/providers'));
      info = (await res.json()).find(p => p.id === provider);
    } catch (_) {}
    if (!info || !info.login) { addCard('/login', c => c.row('Not available', 'This tool has no sign-in command here.')); return; }
    addCard('/login', c => c.node(makeAuthBlock({ provider, label: info.name, command: info.login, webLogin: !!info.webLogin }, cur)));
  }
  async function cmdLogout() {
    if (!await nexusConfirm('Sign this tool out on the machine the chat runs on?', { ok: 'Sign out' })) return;
    let r; try { r = await agentAction('logout'); } catch (e) { r = { error: String(e.message || e) }; }
    reportAction('/logout', r, 'Signed out. Use /login to sign in again.');
  }
  async function cmdRename(arg) {
    const cur = getCurrentSession();
    const title = (arg || '').trim();
    if (!title) { addCard('/rename', c => c.row('Usage', '/rename New title')); return; }
    if (cur) { cur.title = title; cur.titleAuto = false; saveSessions(true); renderSessionList(); }
    if (cur && cur.claudeSessionId) {
      let r; try { r = await agentAction('title', { title }); } catch (e) { r = { error: String(e.message || e) }; }
      reportAction('/rename', r, 'Renamed here and in the tool.');
    } else addCard('/rename', c => c.row('Done', 'Renamed here.'));
  }
  async function cmdArchive() {
    const cur = getCurrentSession();
    if (!cur || !cur.claudeSessionId) { addCard('/archive', c => c.row('Not available', 'Send a message first.')); return; }
    let r; try { r = await agentAction('archive'); } catch (e) { r = { error: String(e.message || e) }; }
    reportAction('/archive', r, 'Archived in the tool.');
  }
  async function cmdUnarchive() {
    const cur = getCurrentSession();
    if (!cur || !cur.claudeSessionId) { addCard('/unarchive', c => c.row('Not available', 'Send a message first.')); return; }
    let r; try { r = await agentAction('unarchive'); } catch (e) { r = { error: String(e.message || e) }; }
    reportAction('/unarchive', r, 'Restored in the tool.');
  }
  async function cmdEndpoint(arg) {
    let r; try { r = await agentAction('providers'); } catch (e) { r = { error: String(e.message || e) }; }
    if (r.error) { addCard('/endpoint', c => c.row('Not available', r.error)); return; }
    const list = (r.result && r.result.providers) || [];
    const parts = (arg || '').trim().split(/\s+/).filter(Boolean);
    if (parts.length >= 3 && parts[0] === 'set') {
      const out = await agentAction('provider_set', { providerId: list[0] ? list[0].providerId : 'main', apiType: parts[1], baseUrl: parts[2] }).catch(e => ({ error: String(e.message || e) }));
      reportAction('/endpoint', out, `Endpoint set to ${parts[1]} ${parts[2]}.`);
      return;
    }
    if (parts[0] === 'reset') {
      const out = await agentAction('provider_disable', { providerId: list[0] ? list[0].providerId : 'main' }).catch(e => ({ error: String(e.message || e) }));
      reportAction('/endpoint', out, 'Back to the default endpoint.');
      return;
    }
    addCard('/endpoint', c => {
      for (const p of list) c.row(p.providerId, `${(p.current && p.current.apiType) || '-'}  ${(p.current && p.current.baseUrl) || ''}\nSupports: ${(p.supported || []).join(', ')}`);
      c.note('Change with: /endpoint set <api type> <base url>   Undo with: /endpoint reset');
    });
  }

  function cmdAddDir(arg) {
    const cur = getCurrentSession();
    const dir = (arg || '').trim();
    if (!cur) return;
    if (!dir) {
      addCard('/add-dir', c => {
        c.row('Folders', (cur.extraDirs || []).join('\n') || 'None');
        c.note('Add one with: /add-dir /absolute/path    Clear with: /add-dir clear');
      });
      return;
    }
    if (dir === 'clear') cur.extraDirs = [];
    else cur.extraDirs = [...new Set([...(cur.extraDirs || []), dir])];
    saveSessions(true);
    addCard('/add-dir', c => c.row('Folders', (cur.extraDirs || []).join('\n') || 'None (cleared)'));
    if (cur.claudeSessionId) addCard('/add-dir', c => c.note('Applies when a chat starts. Use /clear, then ask again, to start it with these folders.'));
  }
  function cmdSystem(arg) {
    const cur = getCurrentSession();
    if (!cur) return;
    const text = (arg || '').trim();
    if (!text) {
      addCard('/system', c => {
        c.row('Instructions', cur.systemPrompt || 'None');
        c.note('Set with: /system your instructions    Clear with: /system clear');
      });
      return;
    }
    cur.systemPrompt = text === 'clear' ? '' : text;
    saveSessions(true);
    addCard('/system', c => c.row('Instructions', cur.systemPrompt || 'None (cleared)'));
  }

  const LOCAL = [
    { name: 'help', desc: 'List commands', run: cmdHelp },
    { name: 'status', desc: 'Model, directory, MCP and connection', run: cmdStatus },
    { name: 'usage', desc: 'Plan usage and reset times', run: cmdUsage },
    { name: 'cost', desc: 'Tokens and cost of this chat', run: cmdCost },
    { name: 'context', desc: 'Context usage (estimate)', run: cmdContext },
    { name: 'model', desc: 'Show or change the model', run: cmdModel },
    { name: 'permission', desc: 'Choose when tools need your approval', run: cmdPermission },
    { name: 'fork', desc: 'Continue this chat in a copy', run: cmdFork },
    { name: 'delete', desc: 'Delete this chat and its stored history', run: cmdDelete },
    { name: 'add-dir', desc: 'Let the agent also work in another folder', run: cmdAddDir },
    { name: 'system', desc: 'Add your own instructions for the agent', run: cmdSystem },
    { name: 'login', desc: 'Sign this tool in on the chat\'s machine', run: cmdLogin },
    { name: 'logout', desc: 'Sign this tool out on the chat\'s machine', run: cmdLogout },
    { name: 'rename', desc: 'Rename this chat (also in the tool)', run: cmdRename },
    { name: 'archive', desc: 'Archive this chat in the tool', run: cmdArchive },
    { name: 'unarchive', desc: 'Restore this chat from the archive', run: cmdUnarchive },
    { name: 'endpoint', desc: 'Show or change the API endpoint the tool uses', run: cmdEndpoint },
    { name: 'effort', desc: 'Set how hard Claude thinks', run: cmdEffort },
    { name: 'clear', desc: 'Start a new chat on the same node', run: cmdClear, quiet: true },
  ];

  /** Runs the command if NexMesh handles it. Returns true when the message was consumed. */
  window.tryLocalCommand = function (msg) {
    const m = /^\/([^\s]+)\s*(.*)$/.exec(msg);
    if (!m) return false;
    const cmd = LOCAL.find(c => c.name === m[1].toLowerCase());
    if (!cmd) return false;
    if (!cmd.quiet) {
      const placeholder = messagesEl.querySelector('.empty-state');
      if (placeholder) placeholder.remove();
      addUserMsg(msg);
    }
    cmd.run(m[2]);
    return true;
  };

  // ── "/" menu ──────────────────────────────────────────────────────────────

  const menuEl = document.getElementById('cmd-menu');
  let items = [];
  let active = 0;

  function candidates() {
    const sess = getCurrentSession();
    const list = LOCAL.map(c => ({ name: c.name, desc: c.desc, cli: false }));
    if (!sess || sessionProvider(sess) === 'claude') {
      const known = commandsFor(workdirEl.value);
      const skip = new Set([...LOCAL.map(c => c.name), ...known.terminalOnly]);
      for (const name of known.commands) {
        if (skip.has(name) || name.startsWith('__')) continue;
        skip.add(name);
        list.push({ name, desc: '', cli: true });
      }
    }
    return list;
  }

  function hideMenu() {
    if (!menuEl) return;
    menuEl.hidden = true;
    items = [];
  }

  // Ask the hub for the folder's skills and commands, so the menu does not have to wait
  // for a first message. Only the local node can answer this.
  const FRESH_MS = 10 * 60 * 1000;
  const loading = new Set();
  function ensureCommands() {
    const sess = getCurrentSession();
    if (sess && (sessionProvider(sess) !== 'claude' || (sess.nodeId || 'local') !== 'local')) return;
    const dir = workdirEl.value;
    if (!dir || loading.has(dir) || Date.now() - commandsFor(dir).at < FRESH_MS) return;
    loading.add(dir);
    if (!menuEl.hidden) renderMenu();
    fetch(`/api/commands?workdir=${encodeURIComponent(dir)}&provider=claude`)
      .then(r => (r.ok ? r.json() : null))
      .then(d => { if (d) storeCommands(dir, d.commands, d.terminalOnly); })
      .catch(() => {})
      .finally(() => {
        loading.delete(dir);
        if (!menuEl.hidden) window.updateCommandMenu(true);
      });
  }
  window.prefetchCommands = ensureCommands;

  function renderMenu() {
    menuEl.textContent = '';
    items.forEach((it, i) => {
      const row = h('div', i === active ? 'cmd-item active' : 'cmd-item');
      row.dataset.i = String(i);
      row.appendChild(h('span', 'cmd-name', '/' + it.name));
      row.appendChild(h('span', 'cmd-desc', it.desc));
      if (it.cli) row.appendChild(h('span', 'cmd-tag', 'CLI'));
      menuEl.appendChild(row);
    });
    if (loading.has(workdirEl.value)) menuEl.appendChild(h('div', 'cmd-loading', 'Loading CLI commands and skills…'));
    const el = menuEl.querySelector('.cmd-item.active');
    if (el && el.scrollIntoView) el.scrollIntoView({ block: 'nearest' });
  }

  // keep: after the list finished loading, leave the highlight where it is
  window.updateCommandMenu = function (keep) {
    if (!menuEl) return;
    const m = /^\/([^\s]*)$/.exec(promptEl.value);
    if (!m || running()) { hideMenu(); return; }
    ensureCommands();
    const q = m[1].toLowerCase();
    const all = candidates();
    const starts = all.filter(c => c.name.toLowerCase().startsWith(q));
    const rest = all.filter(c => !c.name.toLowerCase().startsWith(q) && c.name.toLowerCase().includes(q));
    items = [...starts, ...rest].slice(0, 120);
    if (!items.length) { hideMenu(); return; }
    active = keep === true ? Math.min(active, items.length - 1) : 0;
    menuEl.hidden = false;
    renderMenu();
  };

  function pick(i) {
    const it = items[i];
    if (!it) return;
    promptEl.value = '/' + it.name + ' ';
    hideMenu();
    promptEl.focus();
    promptEl.dispatchEvent(new Event('input'));
  }

  /** Returns true when the key was used by the menu. */
  window.handleCommandMenuKey = function (e) {
    if (!menuEl || menuEl.hidden || !items.length || e.isComposing) return false;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      active = (active + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length;
      renderMenu();
      return true;
    }
    if (e.key === 'Escape') { e.preventDefault(); hideMenu(); return true; }
    if (e.key === 'Tab') { e.preventDefault(); pick(active); return true; }
    if (e.key === 'Enter' && !e.shiftKey) {
      // The full name is already typed: send it. Otherwise complete it first.
      if (promptEl.value.trim() === '/' + items[active].name) { hideMenu(); return false; }
      e.preventDefault();
      pick(active);
      return true;
    }
    return false;
  };

  if (menuEl) {
    // pointerdown + preventDefault keeps the focus in the text box (important on phones)
    menuEl.addEventListener('pointerdown', e => {
      const row = e.target.closest('.cmd-item');
      if (!row) return;
      e.preventDefault();
      pick(Number(row.dataset.i));
    });
    promptEl.addEventListener('blur', () => setTimeout(hideMenu, 120));
    // so the first "/" usually finds the list already there
    setTimeout(ensureCommands, 800);
  }
})();
