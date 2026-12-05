// Voice: speak a message instead of typing it, and hear a one-sentence summary of each answer.
// Both use what the browser already has (no server, no cost): SpeechRecognition for listening and
// SpeechSynthesis for talking. Chrome sends the recorded speech to Google to turn it into text.
// What is heard lands in the message box and is NOT sent: a misheard word would otherwise reach an
// agent that is allowed to act, so a tap on send stays the last step.
// In voice mode a message is sent by itself after a pause in speaking (a short countdown in which a tap
// on the microphone, the keyboard or send cancels it).
// For the summary, a note is added to the sent message asking the agent to end with a line that
// starts with the speaker mark; that line is what is read aloud.
(function () {
  'use strict';
  const MARK = '🔊';
  const HINT = '\n\n(Voice mode: end your reply with one last line that starts with ' + MARK +
    ' and sums up the result in one short spoken sentence, in my language, with no code, paths or file names.)';
  const OFF = '\n\n(Voice mode is off now: no ' + MARK + ' line at the end any more.)';
  const FLAG = 'nexmesh-speak';
  const ASKED = 'nexmesh-voice-asked';     // chats whose last message asked for the spoken line

  // The line to read aloud: the last one that starts with the mark; failing that, the last short
  // plain paragraph (never code or a list); '' when there is nothing fit to say.
  function spokenLine(text) {
    const lines = String(text || '').split('\n').map(l => l.trim()).filter(Boolean);
    for (let i = lines.length - 1; i >= 0; i--) {
      if (lines[i].startsWith(MARK)) return lines[i].slice(MARK.length).replace(/[*_`#>]/g, '').trim();
    }
    let inCode = false; const plain = [];
    for (const l of String(text || '').split('\n')) {
      if (l.trim().startsWith('```')) { inCode = !inCode; continue; }
      if (!inCode && l.trim() && !/^([-*+>|#]|\d+\.)\s?/.test(l.trim())) plain.push(l.trim());
    }
    const last = (plain[plain.length - 1] || '').replace(/[*_`]/g, '');
    return last.length > 0 && last.length <= 220 && !/[:：]$/.test(last) && !/[\/\\]\w+\.\w+/.test(last) ? last : '';
  }
  // the note is not part of what was said: leave it out when a conversation is read back
  const strip = t => String(t || '').replace(/\n*\(Voice mode(: end your reply| is off now)[^)]*\)\s*$/, '');
  // What to add to a message sent in this chat: the request while voice is on; once it is off, a single
  // "no longer" to that chat, since the agent still sees the earlier requests in the conversation.
  function hint(chat) {
    let asked = [];
    try { asked = JSON.parse(localStorage.getItem(ASKED) || '[]'); } catch (_) { /* start afresh */ }
    const on = localStorage.getItem(FLAG) === '1', had = asked.includes(chat);
    const keep = list => { try { localStorage.setItem(ASKED, JSON.stringify(list.slice(-200))); } catch (_) { /* full */ } };
    if (on) { if (!had) keep([...asked, chat]); return HINT; }
    if (had) { keep(asked.filter(x => x !== chat)); return OFF; }
    return '';
  }
  // ── Moving between conversations by voice (only in voice mode) ──
  // What was said, if it is a whole-sentence command: {kind: 'prev'|'new'|'list'|'pick'|'goto', arg}; else null.
  // Matching the whole sentence keeps ordinary talk with the agent from being taken for a command.
  const NUM = { '一': 1, '二': 2, '三': 3, '1': 1, '2': 2, '3': 3, first: 1, second: 2, third: 3 };
  function parseNav(text) {
    const t = String(text || '').trim().toLowerCase().replace(/[\s。！？!?.,，、]+$/g, '').replace(/^[\s,，]+/, '');
    if (!t) return null;
    let m;
    if (/^(?:(?:回到|切到|切換到|跳到|去|go (?:back )?to|switch to)\s*)?(?:the )?(?:上一個|上個|前一個|剛剛那個|剛剛的|previous|last)\s*(?:對話|聊天|話題|chat|conversation|session)?$/.test(t)) return { kind: 'prev' };
    if (/^(?:開|開啟|建立|開始)?\s*(?:一個)?新的?(?:對話|聊天)$|^(?:start a |open a )?new (?:chat|conversation)$/.test(t)) return { kind: 'new' };
    if (/^(?:列出|說出|唸出|有哪些)?\s*(?:最近的?(?:對話|聊天)|對話列表)$|^list (?:my )?(?:recent )?(?:chats|conversations)$/.test(t)) return { kind: 'list' };
    if ((m = /^第?\s*([一二三123])\s*個?$|^(first|second|third)(?: one)?$/.exec(t))) return { kind: 'pick', arg: NUM[m[1] || m[2]] };
    if ((m = /^(?:切換到|切到|回到|跳到|換到|打開|開啟)\s*(.+?)\s*(?:的)?(?:那個)?\s*(?:對話|聊天|話題)?$/.exec(t)) && m[1]) return { kind: 'goto', arg: m[1] };
    if ((m = /^(?:switch to|go to|open)\s+(?:the )?(.+?)(?:\s+(?:chat|conversation|session))?$/.exec(t)) && m[1]) return { kind: 'goto', arg: m[1] };
    return null;
  }
  const grams = t => { const a = t.replace(/\s+/g, ''); const out = new Set(); for (let i = 0; i < a.length - 1; i++) out.add(a.slice(i, i + 2)); return out; };
  function likeness(keyword, text) {
    const k = String(keyword).toLowerCase().trim(), h = String(text || '').toLowerCase();
    if (!k || !h) return 0;
    if (h.includes(k)) return 1;
    const a = grams(k), b = grams(h);
    if (!a.size || !b.size) return 0;
    let both = 0; a.forEach(g => { if (b.has(g)) both++; });
    return both / a.size;              // how much of what was said is found in it
  }
  // sessions sorted by how well they match the words: [{session, score}], best first, only fair matches
  function rank(list, keyword) {
    return list.map(s => {
      const first = ((s.messages || []).find(m => m.role === 'user') || {}).text || '';
      const dir = String(s.workdir || '').split('/').filter(Boolean).pop() || '';
      return { session: s, score: Math.max(likeness(keyword, s.title), likeness(keyword, strip(first)) * 0.9, likeness(keyword, dir) * 0.8) };
    }).filter(r => r.score >= 0.34).sort((x, y) => y.score - x.score);
  }
  const cjk = t => /[぀-ヿ㐀-鿿]/.test(t);
  window.NexusVoice = { spokenLine, strip, parseNav, rank, likeness, hint, MARK };

  const prompt = document.getElementById('prompt');
  const mic = document.getElementById('mic-btn');
  const speak = document.getElementById('speak-btn');
  if (!prompt || !mic || !speak) return;

  // ── Doing the command ──
  let choices = null, choicesAt = 0;       // several fit: the numbered ones just read out, for a few seconds
  const clip = t => String(t || 'New chat').slice(0, 40);
  function open(sess, said) {
    choices = null;
    switchSession(sess.id);
    afterSay((said || 'Switched to') + ' ' + clip(sess.title));
  }
  function afterSay(text) { say(text, () => listenAgain()); }
  // true when the sentence was a command and has been dealt with (the page then does not send it)
  function navigate(text) {
    if (localStorage.getItem(FLAG) !== '1') return false;
    const c = parseNav(text);
    if (!c) return false;
    const others = sessions.filter(x => x.id !== currentLocalId);
    const recent = [...others].sort((x, y) => sessionTs(y) - sessionTs(x));
    const zh = cjk(text);
    if (c.kind === 'pick') {
      if (!choices || Date.now() - choicesAt > 30000) return false;      // nothing was offered: it is ordinary talk
      const pick = choices[c.arg - 1];
      if (!pick) { afterSay(zh ? '沒有這個選項' : 'There is no such choice'); return true; }
      open(pick, zh ? '已切到' : 'Switched to'); return true;
    }
    if (c.kind === 'new') {
      if (window.tryLocalCommand) window.tryLocalCommand('/clear');
      afterSay(zh ? '已開新對話' : 'Started a new chat'); return true;
    }
    if (c.kind === 'prev') {
      if (!recent.length) { afterSay(zh ? '沒有其他對話' : 'There is no other chat'); return true; }
      open(recent[0], zh ? '已回到' : 'Back to'); return true;
    }
    if (c.kind === 'list') {
      choices = recent.slice(0, 3); choicesAt = Date.now();
      if (!choices.length) { afterSay(zh ? '沒有其他對話' : 'There is no other chat'); return true; }
      afterSay((zh ? '最近的對話：' : 'Recent chats: ') + choices.map((x, i) => (i + 1) + ', ' + clip(x.title)).join('; '));
      return true;
    }
    // goto
    const found = rank(others, c.arg);
    if (!found.length) { afterSay(zh ? '找不到「' + c.arg + '」' : 'Found nothing for ' + c.arg); return true; }
    if (found.length === 1 || found[0].score >= 1 && found[1].score < 1 || found[0].score > found[1].score * 1.5) {
      open(found[0].session, zh ? '已切到' : 'Switched to'); return true;
    }
    choices = found.slice(0, 3).map(r => r.session); choicesAt = Date.now();
    afterSay((zh ? '找到幾個，說第幾個：' : 'Found several, say which: ') + choices.map((x, i) => (i + 1) + ', ' + clip(x.title)).join('; '));
    return true;
  }
  window.NexusVoice.navigate = navigate;

  // ── Talking ──
  const synth = window.speechSynthesis;
  let listenAgain = () => {};               // set below, when the browser can listen
  function say(text, then) {
    if (!synth || !text) return;
    synth.cancel();
    const u = new SpeechSynthesisUtterance(text);
    if (then) { u.onend = then; u.onerror = then; }
    u.lang = cjk(text) ? (navigator.language && navigator.language.startsWith('zh') ? navigator.language : 'zh-TW') : (navigator.language || 'en-US');
    synth.speak(u);
  }
  const hush = () => { if (synth) synth.cancel(); };
  if (synth) {
    speak.hidden = false;
    const showSpeak = () => {
      const on = localStorage.getItem(FLAG) === '1';
      speak.classList.toggle('on', on); speak.setAttribute('aria-pressed', String(on));
    };
    showSpeak();
    speak.addEventListener('click', () => {
      const on = localStorage.getItem(FLAG) !== '1';
      localStorage.setItem(FLAG, on ? '1' : '0');
      showSpeak();
      if (on) say(' ');         // a first sound inside the tap lets later ones play on iPhones
      else hush();
    });
    // a finished answer: read its summary, and mark that line on the page
    window.addEventListener('nexmesh-turn-done', e => {
      const d = e.detail || {};
      if (localStorage.getItem(FLAG) !== '1' || !d.current) return;
      if (d.bubble) {
        d.bubble.querySelectorAll('.text-content p, .text-content li').forEach(el => {
          if (el.textContent.trim().startsWith(MARK)) el.classList.add('speak-line');
        });
      }
      // then the floor is yours again: start listening for the next thing, hands-free
      const line = spokenLine(d.text);
      if (line) say(line, () => listenAgain()); else listenAgain();
    });
    document.addEventListener('visibilitychange', () => { if (document.hidden) hush(); });
    document.getElementById('send-btn').addEventListener('click', hush);
  }

  // ── Listening ──
  const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Rec || !window.isSecureContext) return;           // not here: the button stays hidden
  mic.hidden = false;
  let rec = null, base = '', said = '', countdown = 0, typing = false;
  const IDLE = 90000;                      // in voice mode keep listening this long for the next thing to be said
  let idleUntil = 0, giveUp = false, blocked = false;
  const GRACE = 2000;                      // the pause between the end of speaking and the send
  const modeOn = () => localStorage.getItem(FLAG) === '1';
  function cancelSend() { clearTimeout(countdown); countdown = 0; mic.classList.remove('sending'); }
  prompt.addEventListener('input', () => { if (!typing) cancelSend(); });   // the user took over
  document.getElementById('send-btn').addEventListener('click', cancelSend);

  function stop() { if (rec) { try { rec.stop(); } catch (_) { /* already stopped */ } } }
  function fill(text) {
    prompt.value = base + text;
    typing = true;
    prompt.dispatchEvent(new Event('input', { bubbles: true }));   // the box grows and the send button wakes
    typing = false;
  }
  mic.addEventListener('click', () => {
    if (countdown) { cancelSend(); return; }           // changed my mind: keep the text, do not send
    if (rec) { giveUp = true; stop(); return; }          // a tap while listening is "enough"
    hush();                                                         // do not listen to our own voice
    giveUp = false; blocked = false; idleUntil = Date.now() + IDLE;
    listen(false);
  });
  // `auto`: started by the page after an answer was read, not by a tap. The browser may refuse that
  // (no tap to count); then it stays quiet and the microphone button is still there.
  function listen(auto) {
    rec = new Rec();
    rec.lang = navigator.language || 'en-US';
    rec.interimResults = true;
    rec.continuous = false;
    base = prompt.value && !/\s$/.test(prompt.value) ? prompt.value + ' ' : prompt.value;
    rec.onresult = ev => {
      said = '';
      for (let i = 0; i < ev.results.length; i++) said += ev.results[i][0].transcript;
      fill(said);
    };
    rec.onerror = ev => {
      if (ev.error === 'not-allowed' || ev.error === 'service-not-allowed') blocked = true;
      if (auto) return;
      if (ev.error === 'not-allowed' || ev.error === 'service-not-allowed') {
        nexusAlert('The microphone is blocked for this site.\nAllow it in the browser settings, then try again.');
      } else if (ev.error === 'no-speech') { /* nothing was said */ }
      else if (ev.error !== 'aborted') nexusAlert('Could not listen: ' + ev.error);
    };
    rec.onend = () => {
      rec = null; mic.classList.remove('live');
      const heard = said.trim(); said = '';
      if (modeOn() && !heard && !giveUp && !blocked && Date.now() < idleUntil && !document.hidden && !prompt.value.trim()) {
        setTimeout(() => { if (!rec && !countdown) listen(true); }, 250);   // the browser stops after a few quiet seconds: open it again
        return;
      }
      if (!modeOn() || !heard || !prompt.value.trim()) { prompt.focus(); return; }
      mic.classList.add('sending');
      countdown = setTimeout(() => {
        cancelSend();
        const go = document.getElementById('send-btn');
        if (!go.classList.contains('stop')) go.click();   // while a task runs this button stops it: never press it then
      }, GRACE);
    };
    try { rec.start(); mic.classList.add('live'); }
    catch (_) { rec = null; }
  }
  listenAgain = () => {
    const go = document.getElementById('send-btn');
    if (!modeOn() || document.hidden || rec || countdown || prompt.value.trim() || go.classList.contains('stop')) return;
    giveUp = false; blocked = false; idleUntil = Date.now() + IDLE;
    listen(true);
  };
})();
