/* CopyTrap: the copy swap + tally for one quiz page.
 *
 * It only acts on the page it is loaded in. It never reads the clipboard and
 * never sees what the student does in other tabs or apps.
 *
 * Markup it expects:
 *   <section data-ct-q="q1" data-ct-decoy="look-alike question text">   (add data-ct-exempt to leave a question alone)
 *     <p data-ct-stem>the real question</p>
 *     <label data-ct-opt="A"><input type="radio"> <span>option text</span></label> ...
 *   </section>
 *
 * CopyTrap.start({ quiz, student, api })  ->  starts the tally.
 */
(function () {
  "use strict";

  var cfg = null;
  var queue = [];

  /* Post one event. A failed post (no network, or the server said no) goes
   * back on the queue and is tried again later; it is never counted as sent. */
  function post(body, keepalive) {
    function retryLater() { if (queue.length < 500) queue.push(body); }
    try {
      fetch(cfg.api + "/api/events", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: body, keepalive: !!keepalive
      }).then(function (r) {
        // 4xx = the server will never take this event, so do not retry it for ever
        if (!r.ok && r.status >= 500) retryLater();
      }).catch(retryLater);
    } catch (e) { retryLater(); }
  }

  function send(type, q, chars, detail, qs) {
    var event = {
      quiz: cfg.quiz, student: cfg.student, type: type,
      q: q || null, chars: chars || 0, detail: detail || ""
    };
    if (qs) event.qs = qs;   // questions whose look-alike reached the clipboard
    // keepalive lets the event finish even if the student leaves the page right away
    post(JSON.stringify(event), true);
    if (typeof cfg.onEvent === "function") cfg.onEvent({ type: type, q: q, chars: chars, detail: detail });
  }

  function flush() {
    var pending = queue; queue = [];
    pending.forEach(function (body) { post(body, false); });
  }

  function questionOf(node) {
    while (node && node.nodeType !== 1) node = node.parentNode;
    return node && node.closest ? node.closest("[data-ct-q]") : null;
  }

  /* Gibberish fallback for protected text with no decoy: letters swapped for
   * look-alike letters from other alphabets, and the word order shuffled. */
  var LOOK = { a: "а", e: "е", o: "о", p: "р", c: "с", x: "х", y: "у", i: "і", s: "ѕ", j: "ј", h: "һ" };
  function scramble(text) {
    var words = text.split(/\s+/).filter(Boolean).map(function (w) {
      return w.replace(/[aeopcxyisjh]/g, function (ch) { return LOOK[ch] || ch; });
    });
    for (var i = words.length - 1; i > 0; i--) {
      var j = (i * 7 + 3) % (i + 1);
      var t = words[i]; words[i] = words[j]; words[j] = t;
    }
    return words.join(" ");
  }

  /* The part of the selection that lies inside one element, as plain text. */
  function partIn(range, node) {
    var r = document.createRange();
    r.selectNodeContents(node);
    if (range.compareBoundaryPoints(Range.START_TO_START, r) > 0) r.setStart(range.startContainer, range.startOffset);
    if (range.compareBoundaryPoints(Range.END_TO_END, r) < 0) r.setEnd(range.endContainer, range.endOffset);
    return r.toString();
  }

  /* Build what goes on the clipboard for the current selection.
   *
   * Only the question text (the stem) is ever swapped. Answer choices and
   * exempt questions paste exactly as selected. `delivered` lists the
   * questions whose look-alike really reached the clipboard: only those can
   * count as a trap answer later. */
  function buildPaste(sel) {
    var range = sel.rangeCount ? sel.getRangeAt(0) : null;
    if (!range) return null;
    var root = document.querySelector("[data-ct-root]") || document.body;
    var blocks = Array.prototype.slice.call(root.querySelectorAll("[data-ct-q]"))
      .filter(function (b) { return range.intersectsNode(b); });

    var parts = [], touched = [], delivered = [], chars = 0;
    blocks.forEach(function (b) {
      if (b.hasAttribute("data-ct-exempt")) {           // teacher exempted it: untouched, uncounted
        var plain = partIn(range, b).trim();
        if (plain) parts.push(plain);
        return;
      }
      var id = b.getAttribute("data-ct-q");
      var lines = [];
      var stem = b.querySelector("[data-ct-stem]");
      var stemPart = stem && range.intersectsNode(stem) ? partIn(range, stem) : "";
      if (stemPart.trim()) {
        chars += stemPart.length;
        var decoy = b.getAttribute("data-ct-decoy");
        if (decoy) { lines.push(decoy); delivered.push(id); }
        else lines.push(scramble(stemPart.trim()));
      }
      Array.prototype.forEach.call(b.querySelectorAll("[data-ct-opt]"), function (o) {
        if (!range.intersectsNode(o)) return;
        var optPart = partIn(range, o);
        if (!optPart.trim()) return;
        chars += optPart.length;
        var whole = optPart.trim() === o.textContent.trim();
        lines.push(whole ? o.getAttribute("data-ct-opt") + ") " + optPart.trim() : optPart.trim());
      });
      if (lines.length) { parts.push(lines.join("\n")); touched.push(id); }
    });
    if (!touched.length) return null;   // nothing protected in the selection: normal copy, not counted
    return { text: parts.join("\n\n"), ids: touched, delivered: delivered, chars: chars };
  }

  function onCopy(e) {
    var sel = window.getSelection();
    if (!sel || !String(sel).trim()) return;
    var paste = buildPaste(sel);
    if (!paste) return;
    // The swap has to happen right here, inside the copy event. That is why the
    // decoys are made ahead of time instead of asking an AI at copy time.
    e.clipboardData.setData("text/plain", paste.text);
    e.preventDefault();
    // One copy gesture = one event, however many questions the selection covers.
    var note = paste.ids.length > 1 ? paste.ids.length + " questions in one copy" : "";
    if (!paste.delivered.length) note = (note ? note + "; " : "") + "answer choices only";
    send("copy", paste.ids[0], paste.chars, note, paste.delivered);
  }

  function onPaste(e) {
    var data = e.clipboardData && e.clipboardData.getData("text/plain");
    send("paste", (questionOf(e.target) || { getAttribute: function () { return null; } }).getAttribute("data-ct-q"),
      data ? data.length : 0, "pasted into the quiz page");
  }

  function onChange(e) {
    var t = e.target;
    if (!t || t.type !== "radio") return;
    var block = questionOf(t);
    var opt = t.closest("[data-ct-opt]");
    if (block && opt) send("answer", block.getAttribute("data-ct-q"), 0, opt.getAttribute("data-ct-opt"));
  }

  var hiddenAt = 0;
  function onVisibility() {
    if (document.hidden) { hiddenAt = Date.now(); send("blur", null, 0, "left the quiz tab"); }
    else {
      var secs = hiddenAt ? Math.round((Date.now() - hiddenAt) / 1000) : 0;
      send("focus", null, 0, "back after " + secs + " s");
      flush();
    }
  }

  window.CopyTrap = {
    start: function (options) {
      cfg = {
        quiz: options.quiz, student: options.student || "Anonymous",
        api: (options.api || "").replace(/\/$/, ""), onEvent: options.onEvent
      };
      document.addEventListener("copy", onCopy, true);
      document.addEventListener("cut", onCopy, true);
      document.addEventListener("paste", onPaste, true);
      document.addEventListener("change", onChange, true);
      document.addEventListener("visibilitychange", onVisibility);
      window.addEventListener("online", flush);
      send("open", null, 0, "");
    },
    submit: function () { if (cfg) send("submit", null, 0, ""); },
    _scramble: scramble
  };
})();
