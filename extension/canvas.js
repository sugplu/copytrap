"use strict";

(() => {
  const scope = copyTrapScope(location.href);
  if (!scope || window.top !== window) return;

  const questions = "#questions .question, #quiz_form .question, [data-automation='question']";
  const stemSel = ".question_text, [data-automation='question-stem'], [data-automation='rich-content-viewer']";
  const editor = "textarea,input:not([type=radio]):not([type=checkbox]),[contenteditable]:not([contenteditable=false]),[role=textbox]";
  let binding = null;
  let catalog = null;
  let status = "";
  let missed = 0;
  let revision = 0;
  let notice;
  let noticeStatus;

  async function worker(message) {
    const reply = await chrome.runtime.sendMessage(message);
    if (!reply?.ok) throw new Error(reply?.error || "The extension could not reach CopyTrap.");
    return reply;
  }

  function onQuiz() {
    return copyTrapScope(location.href)?.key === scope.key;
  }

  function showNotice() {
    if (!binding || !onQuiz()) {
      notice?.remove();
      return;
    }
    if (!notice) {
      notice = document.createElement("aside");
      notice.id = "copytrap-canvas-notice";
      notice.setAttribute("role", "note");
      const title = document.createElement("strong");
      title.textContent = "CopyTrap · Classroom copy policy";
      noticeStatus = document.createElement("span");
      noticeStatus.setAttribute("role", "status");
      notice.append(title, "Copied questions may paste with different wording. Your teacher can review which questions you copied, how many characters you selected and which answer you chose.", noticeStatus);
    }
    const message = missed ? missed + " quiz event(s) unconfirmed by the local server." : status;
    if (noticeStatus.textContent !== message) noticeStatus.textContent = message;
    if (!notice.isConnected) {
      const quiz = document.querySelector("#quiz_form, #submit_quiz_form, #questions");
      (quiz || document.querySelector("main, #content") || document.body).prepend(notice);
    }
  }

  function apply(bindingInfo, rows) {
    if (bindingInfo?.revision !== binding?.revision) missed = 0;
    binding = bindingInfo || null;
    catalog = null;
    status = binding ? "Connecting to the local quiz…" : "Protection is off for this quiz.";
    if (binding && rows) {
      // The digest for each catalog stem was computed before the copy gesture.
      // Both maps stay in the isolated content script, including after Canvas rerenders a question.
      const hashes = new Map();
      const records = new Map();
      for (const row of rows) {
        hashes.set(row.stem, row.hash);
        const existing = records.get(row.hash);
        if (!existing) records.set(row.hash, [row]);
        else existing.push(row);
      }
      catalog = { hashes, records };
      status = "Copy protection is on.";
    }
    showNotice();
  }

  async function reload() {
    const ticket = ++revision;
    const saved = (await chrome.storage.local.get(scope.key))[scope.key];
    if (ticket !== revision) return;
    apply(saved, null);
    if (!saved) return;
    try {
      const data = await worker({ op: "catalog" });
      if (ticket === revision) apply(data.binding, data.questions);
    } catch (error) {
      if (ticket === revision) { status = "Protection paused. " + error.message; showNotice(); }
    }
  }

  function state() {
    return { ok: true, course: scope.course, quizNumber: scope.quiz, binding, status };
  }

  chrome.runtime.onMessage.addListener((message, sender, reply) => {
    if (sender.id !== chrome.runtime.id || sender.url !== chrome.runtime.getURL("popup.html") || !onQuiz()) return;
    (async () => {
      if (message.op === "enable") {
        const data = await worker({ op: "pair", quiz: message.quiz, student: message.student });
        ++revision;
        apply(data.binding, data.questions);
      } else if (message.op === "disable") {
        await worker({ op: "unpair" });
        ++revision;
        apply(null, null);
      }
      return state();
    })().then(reply).catch(error => reply({ ok: false, error: error.message }));
    return true;
  });
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === "local" && scope.key in changes && changes[scope.key].newValue?.revision !== binding?.revision) reload();
  });

  function report(type, q, chars, detail, qs) {
    const current = binding.revision;
    worker({ op: "event", revision: current, event: { type, q, chars, detail, qs } }).catch(() => {
      if (binding?.revision === current) { ++missed; showNotice(); }
    });
  }

  function labelsFor(block) {
    const fields = block.querySelectorAll(".answer_label, .answer label:not(:has(.answer_label)), [data-automation='multiple-choice-answer-label']");
    return [...fields].filter(field => field.getClientRects().length);
  }

  function recordFor(stem, labels) {
    const hash = catalog.hashes.get(copyTrapStem(stem.innerText));
    const candidates = catalog.records.get(hash) || [];
    if (!candidates.length) return null;
    // A matching stem can belong to different questions. Match the actual choice text
    // regardless of shuffle order. An ambiguous exemption always keeps the original.
    const choices = labels.map(label => copyTrapStem(label.innerText)).sort();
    const matches = candidates.filter(row => row.options.length === choices.length &&
      row.options.map(o => o.text).sort().every((option, i) => option === choices[i]));
    if (matches.length === 1) return matches[0];
    if ((matches.length ? matches : candidates).some(row => !row.protect)) return { protect: false };
    return null;
  }

  function canvasId(block) {
    const id = /^question_(\d+)$/.exec(block.id);
    return id ? "canvas-" + id[1] : null;
  }

  function overlap(original, field) {
    if (!original.intersectsNode(field)) return null;
    const part = document.createRange();
    part.selectNodeContents(field);
    if (original.compareBoundaryPoints(Range.START_TO_START, part) > 0) part.setStart(original.startContainer, original.startOffset);
    if (original.compareBoundaryPoints(Range.END_TO_END, part) < 0) part.setEnd(original.endContainer, original.endOffset);
    return part.collapsed ? null : part;
  }

  function masked(text) {
    return text.replace(/\S/gu, "▧");
  }

  function buildCopy(selection) {
    const original = selection.getRangeAt(0).cloneRange();
    const touched = [];
    const swaps = [];
    let chars = 0;

    // Selection.toString() uses Chromium's rendered text. Range.toString() would
    // include hidden Canvas templates, including a second copy of the original stem.
    const anchor = [selection.anchorNode, selection.anchorOffset, selection.focusNode, selection.focusOffset];
    let moved = false;
    function rendered(range) {
      if (!range || range.collapsed) return "";
      selection.setBaseAndExtent(range.startContainer, range.startOffset, range.endContainer, range.endOffset);
      moved = true;
      return selection.toString();
    }
    try {
      for (const block of document.querySelectorAll(questions)) {
        if (!original.intersectsNode(block) || !block.getClientRects().length) continue;
        const stem = block.querySelector(stemSel);
        if (!stem || !stem.getClientRects().length) continue;
        const labels = labelsFor(block);
        const entry = recordFor(stem, labels);
        if (entry?.protect === false) continue;
        const stemRange = overlap(original, stem);
        const stemText = rendered(stemRange);
        let count = Array.from(stemText).length;
        for (const label of labels) count += Array.from(rendered(overlap(original, label))).length;
        if (!count) continue;
        chars += count;
        touched.push(entry?.id || canvasId(block));
        if (stemText.trim()) {
          swaps.push({ range: stemRange, text: entry?.decoy || masked(stemText), alternateId: entry?.decoy ? entry.id : null });
        }
      }
      if (!touched.length) return null;
      let text = null;
      if (swaps.length) {
        const tail = original.cloneRange();
        const parts = [];
        for (const swap of swaps) {
          const before = tail.cloneRange();
          before.setEnd(swap.range.startContainer, swap.range.startOffset);
          parts.push(rendered(before), swap.text);
          tail.setStart(swap.range.endContainer, swap.range.endOffset);
        }
        parts.push(rendered(tail));
        text = parts.join("");
      }
      // The server links a later answer to these IDs. Include only delivered alternates.
      const delivered = [...new Set(swaps.map(swap => swap.alternateId).filter(Boolean))];
      const kind = !swaps.length ? "choices only" : delivered.length ? "alternate" : "masked text";
      const ids = touched.filter(Boolean).join(", ");
      return { text, chars, q: delivered[0] || null, qs: delivered.length > 1 ? delivered.slice(0, 50) : undefined,
        detail: ("Canvas " + kind + (ids ? " · " + ids : "")).slice(0, 200) };
    } finally {
      if (moved) selection.setBaseAndExtent(...anchor);
    }
  }

  document.addEventListener("copy", event => {
    if (!catalog || !onQuiz() || !event.isTrusted || !event.cancelable || !event.clipboardData || event.defaultPrevented) return;
    if (event.target.closest?.(editor) || document.activeElement?.closest(editor)) return;
    const selection = getSelection();
    if (!selection || selection.rangeCount !== 1 || selection.isCollapsed || !selection.toString().trim()) return;
    showNotice();
    const copy = buildCopy(selection);
    if (!copy) return;
    if (copy.text !== null) {
      event.clipboardData.clearData();
      event.clipboardData.setData("text/plain", copy.text);
      event.preventDefault();
    }
    report("copy", copy.q, copy.chars, copy.detail, copy.qs);
  }, true);

  document.addEventListener("change", event => {
    if (!catalog || !onQuiz() || !event.isTrusted || !event.target.matches?.("input[type=radio]:checked")) return;
    const block = event.target.closest(questions);
    const stem = block?.querySelector(stemSel);
    if (!stem) return;
    const labels = labelsFor(block);
    const entry = recordFor(stem, labels);
    if (!entry?.protect) return;
    const label = labels.find(field => field.control === event.target || field.contains(event.target) ||
      field.closest(".answer")?.contains(event.target));
    if (!label) return;
    const matches = entry.options.filter(option => option.text === copyTrapStem(label.innerText));
    if (matches.length === 1) report("answer", entry.id, 0, matches[0].key);
  }, true);

  reload();
})();
