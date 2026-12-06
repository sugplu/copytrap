"use strict";

const el = id => document.getElementById(id);
let tabId;

async function talk(message) {
  const reply = await chrome.tabs.sendMessage(tabId, message);
  if (!reply || !reply.ok) throw new Error(reply?.error || "Open a Canvas Classic Quiz attempt.");
  return reply;
}

function render(state) {
  el("location").textContent = "Canvas course " + state.course + " · Quiz " + state.quizNumber;
  el("setup").hidden = false;
  el("off").hidden = !state.binding;
  el("connect").textContent = state.binding ? "Reconnect quiz" : "Enable for this quiz";
  if (state.binding) {
    el("quiz").value = state.binding.quiz;
    el("student").value = state.binding.student;
  }
  el("status").textContent = state.status;
}

async function update(op) {
  el("connect").disabled = el("off").disabled = true;
  try {
    const state = await talk({ op, quiz: el("quiz").value.trim(), student: el("student").value.trim() });
    render(state);
  } catch (error) { el("status").textContent = error.message; }
  finally { el("connect").disabled = el("off").disabled = false; }
}

async function loadQuizChoices() {
  try {
    const reply = await chrome.runtime.sendMessage({ op: "quizzes" });
    const list = reply?.quizzes || [];
    const picker = el("quizPicker");
    const dl = el("quizSuggestions");
    picker.innerHTML = '<option value="">Choose a quiz…</option>' + list.map(q =>
      '<option value="' + q.id.replace(/"/g, "&quot;") + '">' + (q.title || q.id).replace(/</g, "&lt;") + " (" + q.id + ")</option>"
    ).join("");
    dl.innerHTML = list.map(q => '<option value="' + q.id.replace(/"/g, "&quot;") + '">').join("");
    if (list.some(q => q.id === el("quiz").value)) picker.value = el("quiz").value;
  } catch {
    el("quizPicker").innerHTML = '<option value="">Enter quiz ID below</option>';
  }
}

el("quizPicker").addEventListener("change", () => {
  if (el("quizPicker").value) el("quiz").value = el("quizPicker").value;
});
el("saveServer").addEventListener("click", async () => {
  const url = el("serverUrl").value.trim().replace(/\/+$/, "");
  if (!/^https?:\/\/[A-Za-z0-9.\-:]+$/.test(url)) {
    el("status").textContent = "Enter a valid http:// or https:// server URL.";
    return;
  }
  if (!url.startsWith("http://127.0.0.1") && chrome.permissions?.request) {
    try { await chrome.permissions.request({ origins: [url + "/*"] }); } catch {}
  }
  await chrome.storage.local.set({ "copytrap:serverUrl": url });
  el("status").textContent = "Server URL saved. Refreshing quizzes…";
  loadQuizChoices();
});
el("setup").addEventListener("submit", event => { event.preventDefault(); update("enable"); });
el("off").addEventListener("click", () => update("disable"));

(async () => {
  el("student").value = "Learner-" + crypto.randomUUID().slice(0, 8);
  const stored = (await chrome.storage.local.get("copytrap:serverUrl"))["copytrap:serverUrl"];
  if (stored) el("serverUrl").value = stored;
  loadQuizChoices();
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    tabId = tab.id;
    render(await talk({ op: "status" }));
    if (el("quiz").value) el("quizPicker").value = el("quiz").value;
  } catch {
    el("location").textContent = "Open a Canvas Classic Quiz attempt on your school’s instructure.com site. If it is already open, reload the quiz page.";
  }
})();
