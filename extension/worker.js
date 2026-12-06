"use strict";

importScripts("scope.js");

const DEFAULT_API = "http://127.0.0.1:7410";
const eventQueues = new Map();

async function getApiBase() {
  const stored = (await chrome.storage.local.get("copytrap:serverUrl"))["copytrap:serverUrl"];
  if (typeof stored === "string" && /^https?:\/\/[A-Za-z0-9.\-:]+$/.test(stored.trim())) {
    return stored.trim().replace(/\/+$/, "");
  }
  return DEFAULT_API;
}

async function request(path, options = {}) {
  const api = await getApiBase();
  const response = await fetch(api + path, {
    ...options, cache: "no-store", credentials: "omit", redirect: "error",
    signal: AbortSignal.timeout(5000)
  });
  if (response.status === 404) throw new Error("Quiz ID not found on the CopyTrap server.");
  if (!response.ok) throw new Error("The CopyTrap server returned HTTP " + response.status + ".");
  return response.json();
}

async function catalog(quiz, student) {
  const path = "/api/quiz/" + encodeURIComponent(quiz) + "?student=" + encodeURIComponent(student);
  const data = await request(path);
  if (data.id !== quiz || !Array.isArray(data.questions)) throw new Error("The server returned an invalid quiz.");
  // Fetch the student's catalog once and resolve Canvas questions by normalized stem hash.
  return Promise.all(data.questions.map(async question => ({
    id: String(question.id),
    stem: copyTrapStem(question.stem),
    hash: await copyTrapHash(question.stem),
    // Older servers omit 'protect' and use null both for an exemption and for a missing variant.
    protect: question.protect === undefined ? question.decoy != null : question.protect !== false,
    decoy: typeof question.decoy === "string" ? question.decoy.trim() : "",
    options: (question.options || []).map(option => ({ key: String(option.key), text: copyTrapStem(option.text) }))
  })));
}

function enqueueEvent(key, task) {
  const work = (eventQueues.get(key) || Promise.resolve()).then(task);
  const tail = work.catch(() => {});
  eventQueues.set(key, tail);
  tail.then(() => { if (eventQueues.get(key) === tail) eventQueues.delete(key); });
  return work;
}

async function handle(message, scope) {
  if (message.op === "pair") {
    const quiz = String(message.quiz || "").trim();
    const student = String(message.student || "").trim();
    if (!/^[A-Za-z0-9_-]{1,64}$/.test(quiz) || !student || student.length > 80) {
      throw new Error("Enter a quiz ID and a participant alias of 1–80 characters.");
    }
    // A typo or unavailable server must not overwrite an existing, working pairing.
    const questions = await catalog(quiz, student);
    const binding = { quiz, student, revision: crypto.randomUUID() };
    await chrome.storage.local.set({ [scope.key]: binding });
    return { binding, questions };
  }

  if (message.op === "unpair") {
    await chrome.storage.local.remove(scope.key);
    return {};
  }
  const binding = (await chrome.storage.local.get(scope.key))[scope.key];
  if (message.op === "catalog") {
    if (!binding) return { binding: null };
    return { binding, questions: await catalog(binding.quiz, binding.student) };
  }
  if (message.op !== "event" || !binding || message.revision !== binding.revision) {
    throw new Error("This quiz pairing has changed.");
  }
  const event = message.event;
  if (!event || !["copy", "answer"].includes(event.type) || !Number.isSafeInteger(event.chars) || event.chars < 0 ||
      (event.q !== null && (typeof event.q !== "string" || event.q.length > 64)) ||
      typeof event.detail !== "string" || event.detail.length > 200) throw new Error("Invalid quiz event.");

  const payload = { quiz: binding.quiz, student: binding.student, type: event.type,
    q: event.q, chars: event.chars, detail: event.detail };
  if (event.type === "copy" && Array.isArray(event.qs) && event.qs.length) {
    if (event.qs.length > 50 || !event.qs.every(id => typeof id === "string" && id.length <= 64)) throw new Error("Invalid question IDs.");
    payload.qs = event.qs;
  }
  const ack = await request("/api/events", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload)
  });
  if (ack.ok !== true) throw new Error("The server did not confirm this event.");
  return {};
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (message?.op === "quizzes" && sender.id === chrome.runtime.id) {
    request("/api/quizzes").then(data => reply({ ok: true, quizzes: data.quizzes || [] })).catch(() => reply({ ok: false, quizzes: [] }));
    return true;
  }
  if (!sender.tab || sender.frameId !== 0 || sender.id !== chrome.runtime.id) return;
  const scope = copyTrapScope(sender.url);
  if (!scope || !message || !["pair", "unpair", "catalog", "event"].includes(message.op)) return;
  const task = () => handle(message, scope);
  const work = message.op === "event" ? enqueueEvent(scope.key, task) : task();
  work.then(data => reply({ ok: true, ...data })).catch(error => {
    const unavailable = ["TypeError", "TimeoutError", "AbortError"].includes(error.name);
    reply({ ok: false, error: unavailable ? "CopyTrap could not reach the local server on port 7410." : error.message });
  });
  return true;
});
