/* CopyTrap in-browser demo: stands in for server.py so the demo page can run on a
 * plain static site. Nothing is sent anywhere; the tally lives in this browser's
 * localStorage. Only the built demo site (tools/build_site.py -> docs/) loads this. */
(function () {
  "use strict";
  var QUIZ = window.__CT_QUIZ__, KEY = "copytrap-demo-events";
  var real = window.fetch ? window.fetch.bind(window) : null;
  function events() { try { return JSON.parse(localStorage.getItem(KEY)) || []; } catch (e) { return []; } }
  function save(list) { try { localStorage.setItem(KEY, JSON.stringify(list.slice(-500))); } catch (e) {} }
  function json(obj, code) {
    return Promise.resolve(new Response(JSON.stringify(obj), { status: code || 200, headers: { "Content-Type": "application/json" } }));
  }
  function decoyOf(q) { return q.protect === false || !q.decoys || !q.decoys.length ? null : q.decoys[0]; }
  function norm(t) { return (t || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim(); }
  function byId(id) { return QUIZ.questions.filter(function (q) { return q.id === id; })[0]; }

  function summary() {
    var students = {};
    events().forEach(function (ev) {
      var s = students[ev.student] || (students[ev.student] = {
        student: ev.student, copies: 0, chars: 0, blurs: 0, pastes: 0, answers: {}, copied: {}, events: [], submitted: false, lastSeen: 0 });
      s.lastSeen = Math.max(s.lastSeen, ev.ts);
      var row = { ts: ev.ts, type: ev.type, q: ev.q, chars: ev.chars || 0, detail: ev.detail || "", trap: false };
      if (ev.type === "copy") {
        s.copies++; s.chars += ev.chars || 0;
        (Array.isArray(ev.qs) ? ev.qs : ev.q ? [ev.q] : []).forEach(function (k) { s.copied[k] = true; });
      } else if (ev.type === "blur") s.blurs++;
      else if (ev.type === "paste") s.pastes++;
      else if (ev.type === "submit") s.submitted = true;
      else if (ev.type === "answer" && byId(ev.q)) {
        var d = decoyOf(byId(ev.q));
        row.trap = !!(d && ev.detail === d.trap && s.copied[ev.q]);
        s.answers[ev.q] = { choice: ev.detail, trap: row.trap };
      }
      s.events.push(row);
    });
    var out = Object.keys(students).map(function (k) {
      var s = students[k], traps = 0;
      Object.keys(s.answers).forEach(function (q) { if (s.answers[q].trap) traps++; });
      s.trapHits = traps;
      s.risk = traps >= 1 || s.copies >= 5 ? "high" : s.copies >= 1 ? "watch" : "low";
      s.copied = Object.keys(s.copied);
      return s;
    });
    return { quiz: QUIZ.id, title: QUIZ.title, students: out };
  }

  function ask(text) {
    var n = norm(text), kind = "none", q = null, d = null;
    QUIZ.questions.forEach(function (x) {
      (x.decoys || []).forEach(function (y) { if (kind !== "decoy" && norm(y.text) && n.indexOf(norm(y.text)) >= 0) { kind = "decoy"; q = x; d = y; } });
      if (kind === "none" && n.indexOf(norm(x.stem)) >= 0) { kind = "real"; q = x; }
    });
    var answer = "I'm not sure. Paste the full question with its answer choices.";
    if (q) {
      var key = kind === "decoy" ? d.trap : q.answer;
      var o = q.options.filter(function (p) { return p.key === key; })[0];
      answer = o.key + ") " + o.text;
    }
    return { answer: answer, engine: "simulated (this page has no real AI; the download can use yours)", matched: kind };
  }

  window.fetch = function (input, init) {
    var url = new URL(typeof input === "string" ? input : input.url, location.href);
    var i = url.pathname.indexOf("/api/");
    if (i < 0) return real(input, init);
    var path = url.pathname.slice(i), body = {};
    try { body = init && init.body ? JSON.parse(init.body) : {}; } catch (e) {}
    if (path.indexOf("/api/quiz/") === 0) {
      return json({ id: QUIZ.id, title: QUIZ.title, notice: QUIZ.notice !== false, shuffleQuestions: false, shuffleOptions: false,
        showScore: true, timeLimitMinutes: 0,
        questions: QUIZ.questions.map(function (q) { var d = decoyOf(q);
          return { id: q.id, stem: q.stem, options: q.options, protect: q.protect !== false, decoy: d ? d.text : null }; }) });
    }
    if (path === "/api/events") {
      var list = events(); body.ts = Date.now() / 1000; list.push(body); save(list);
      return json({ ok: true });
    }
    if (path === "/api/summary") return json(summary());
    if (path === "/api/reset") { save([]); return json({ ok: true }); }
    if (path === "/api/ask") return json(ask(body.text || ""));
    if (path === "/api/submit") {
      var score = 0;
      QUIZ.questions.forEach(function (q) { if ((body.answers || {})[q.id] === q.answer) score++; });
      return json({ receipt: body.receipt, score: score, total: QUIZ.questions.length });
    }
    if (path.indexOf("/api/session-status/") === 0) return json({ status: "open", remainingSeconds: null });
    return json({}, 200);
  };
})();
