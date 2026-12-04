// Incremental markdown rendering for streamed text.
//
// Calling marked.parse() on the whole text for every update rebuilds every
// block and re-highlights every code block. Here the text is split into
// top-level blocks: finished blocks are rendered once and kept, and only the
// last block, which may still be growing, is rendered again.
// A fenced code block is shown as plain code until its closing fence arrives,
// then highlighted once.
(function (root) {
  const FENCE = /^ {0,3}(`{3,}|~{3,})/;

  function escapeHtml(s) {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  // Same normalisation marked applies before lexing, so token.raw lengths
  // match the text we keep track of.
  function normalize(text) {
    return String(text)
      .replace(/\r\n|\r/g, '\n')
      .replace(/^( *)(\t+)/gm, (_, lead, tabs) => lead + '    '.repeat(tabs.length));
  }

  function isOpenFence(token) {
    if (token.type !== 'code' || token.codeBlockStyle === 'indented') return false;
    const lines = token.raw.split('\n');
    const open = lines[0].match(FENCE);
    if (!open) return false;
    const marker = open[1][0];
    const closing = new RegExp('^ {0,3}' + marker + '{' + open[1].length + ',} *$');
    for (let i = lines.length - 1; i >= 1; i--) {
      if (lines[i].trim() === '') continue;
      return !closing.test(lines[i]);
    }
    return true;
  }

  function tokenToHtml(token, links) {
    if (isOpenFence(token)) {
      return '<pre><code class="hljs">' + escapeHtml(token.text) + '</code></pre>';
    }
    const list = [token];
    list.links = links;
    return marked.parser(list);
  }

  function htmlToNodes(html) {
    const tpl = document.createElement('template');
    tpl.innerHTML = html;
    return Array.from(tpl.content.childNodes);
  }

  // Serialise through the DOM and ignore whitespace between tags, so that
  // marked's output and the live container can be compared.
  function canonical(html) {
    const tpl = document.createElement('template');
    tpl.innerHTML = html;
    return tpl.innerHTML.replace(/>\s+</g, '><').trim();
  }

  /**
   * @param {HTMLElement} container element that receives the rendered blocks
   * @param {{decorate?: (el: Element) => void}} [options]
   *        decorate runs once for every block that is final (for example to
   *        add copy buttons); it never runs for the block still being written.
   */
  function createMarkdownStream(container, options) {
    const decorate = (options && options.decorate) || function () {};
    let stableText = '';  // text already rendered into final blocks
    let tailText = null;  // text of the block currently being written
    let tailNodes = [];
    let queued = null;
    let frame = 0;

    function clear() {
      container.textContent = '';
      stableText = '';
      tailText = null;
      tailNodes = [];
    }

    function render(rawText) {
      const text = normalize(rawText);
      if (!text.startsWith(stableText)) clear();

      const tail = text.slice(stableText.length);
      if (tail === tailText) return;

      const tokens = marked.lexer(tail);
      // The last block that is not just whitespace may still grow, so every
      // block before it is final.
      let last = tokens.length - 1;
      while (last >= 0 && tokens[last].type === 'space') last--;

      let finalCount = Math.max(last, 0);
      let finalRaw = tokens.slice(0, finalCount).map(t => t.raw).join('');
      if (!tail.startsWith(finalRaw)) {
        // Tokens do not line up with the text: keep everything as the open block.
        finalCount = 0;
        finalRaw = '';
      }

      for (const node of tailNodes) node.remove();
      tailNodes = [];

      for (const token of tokens.slice(0, finalCount)) {
        if (token.type === 'space') continue;
        for (const node of htmlToNodes(tokenToHtml(token, tokens.links))) {
          container.appendChild(node);
          if (node.nodeType === 1) decorate(node);
        }
      }
      stableText += finalRaw;

      const open = tokens.slice(finalCount).filter(t => t.type !== 'space');
      if (open.length) {
        tailNodes = htmlToNodes(open.map(t => tokenToHtml(t, tokens.links)).join(''));
        for (const node of tailNodes) container.appendChild(node);
      }
      tailText = tail;
    }

    return {
      /** Schedule a render of the text so far; several calls share one frame. */
      update(text) {
        queued = text;
        if (frame) return;
        frame = -1;
        const id = requestAnimationFrame(() => {
          frame = 0;
          const t = queued;
          queued = null;
          if (t !== null) render(t);
        });
        if (frame === -1) frame = id;
      },
      /** Render the final text now and make sure it matches a full parse. */
      finish(text) {
        if (frame) { cancelAnimationFrame(frame); frame = 0; }
        queued = null;
        render(text);
        const full = marked.parse(String(text));
        if (canonical(container.innerHTML) !== canonical(full)) {
          container.innerHTML = full;
          stableText = normalize(text);
          tailText = '';
          tailNodes = [];
        }
        for (const el of container.children) decorate(el);
      },
      /** Drop everything that was rendered. */
      reset: clear,
    };
  }

  root.createMarkdownStream = createMarkdownStream;
  if (typeof module !== 'undefined' && module.exports) module.exports = { createMarkdownStream };
})(typeof window !== 'undefined' ? window : globalThis);
