"use strict";

// This exercises a real unpacked extension and the actual server with disposable test data.
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const os = require("node:os");
const http = require("node:http");
const { spawn } = require("node:child_process");

const extension = path.resolve(process.env.COPYTRAP_EXTENSION || path.join(__dirname, ".."));
const project = path.resolve(process.env.COPYTRAP_PROJECT || path.join(extension, ".."));
const tenant = "https://copytrap-fixture.instructure.com";
const route = "/courses/8/quizzes/16/take";
const alias = "Lab-04";
const bankId = "fixture";
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

async function until(check, description) {
  const deadline = Date.now() + 9000;
  let last;
  while (Date.now() < deadline) {
    try { if (await check()) return; } catch (error) { last = error; }
    await pause(80);
  }
  throw new Error(description + (last ? " · " + last.message : ""));
}

async function listen(server) {
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  return server.address().port;
}

const escape = text => String(text).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;");

function questionBlock(q, n) {
  const options = [...q.options].reverse().map(option =>
    '<div class="answer"><label class="answer_row user_content"><span class="answer_input"><input type="radio" name="item' + n + '" value="' + escape(option.key) + '"></span><div class="answer_label">' + escape(option.text) + '</div></label></div>').join("");
  return '<article id="question_' + n + '" class="display_question question multiple_choice_question"><header>Question ' +
    (n - 100) + '</header><div class="original_question_text" hidden>HIDDEN TEMPLATE</div><div class="question_text user_content"><p>' +
    escape(q.stem) + '</p></div><div class="answers">' + options + '</div></article>';
}

function fixture(bank) {
  return '<!doctype html><html lang="en"><meta charset=utf-8><title>Canvas Classic Quiz · local fixture</title><style>' +
    '*{box-sizing:border-box}body{margin:0;background:#f0f3ee;color:#1a3026;font:16px/1.5 -apple-system,BlinkMacSystemFont,Arial,sans-serif}nav{padding:15px 5%;background:#153e32;color:white;font-size:15px}main{max-width:1120px;margin:24px auto;padding:0 20px}h1{font-size:30px;letter-spacing:-1px;margin:0 0 12px}h2{font-size:20px;margin:0 0 12px}.layout{display:grid;grid-template-columns:1.15fr 1fr;gap:22px}article,aside.proof{background:white;border:1px solid #cbd8cc;border-radius:10px;overflow:hidden;margin-bottom:15px}article header{padding:10px 16px;background:#e8efe8;font-size:14px;font-weight:650}.question_text{padding:0 16px;font-weight:650}.answer{margin:8px 16px}.answer_row{display:flex;gap:8px}.proof{padding:17px;position:sticky;top:14px;align-self:start}textarea{box-sizing:border-box;width:100%;font-family:inherit;font-size:16px;line-height:1.45;border:1px solid #9db6a3;border-radius:5px;padding:12px;min-height:248px}.numbers{display:flex;gap:38px}.numbers strong{font-size:30px;display:block}.muted{font-size:13px;color:#4f695b}#outside{margin:6px 0 12px}</style>' +
    '<nav>CopyTrap &nbsp; / &nbsp; Local Canvas fixture</nav><main tabindex="-1"><h1>Cell biology quiz</h1><div id="outside">Unit 3 practice</div><div class="layout"><form id="quiz_form"><div id="questions">' +
    bank.map((q,i) => questionBlock(q, 101+i)).join("") + '</div></form><aside class="proof"><h2>Pasted text</h2><textarea id="scratch" aria-label="Paste box" spellcheck="false"></textarea><h2 style="margin-top:18px">Teacher tally</h2><div class="numbers"><div><strong id="copies">0</strong>copy events</div><div><strong id="chars">0</strong>characters</div></div><p class="muted">Participant ' + alias +
    ' · CopyTrap local API</p></aside></div></main></html>';
}

async function run() {
  const tmp = await fs.mkdtemp(path.join(os.tmpdir(), "copytrap-check-"));
  const demo = JSON.parse(await fs.readFile(path.join(project, "quizzes/demo.json"), "utf8"));
  const bank = [demo.questions[0], demo.questions[1], { ...demo.questions[0], id: "exempt", stem: "Read this reference aloud.", protect: false }];
  const unknown = { stem: "🧪 A new question", options: [] };
  await fs.mkdir(path.join(tmp, "quizzes"));
  await fs.copyFile(path.join(project, "server.py"), path.join(tmp, "server.py"));
  await fs.writeFile(path.join(tmp, "quizzes", bankId + ".json"), JSON.stringify({ ...demo, id: bankId, questions: bank }));
  const slot = http.createServer();
  const servicePort = await listen(slot);
  await new Promise(resolve => slot.close(resolve));
  const service = spawn(process.env.PYTHON || "python3", [path.join(tmp, "server.py")], {
    cwd: tmp, env: { ...process.env, COPYTRAP_HOST: "127.0.0.1", COPYTRAP_PORT: String(servicePort), COPYTRAP_DATA: path.join(tmp, "events") }, stdio: "ignore"
  });
  const local = "http://127.0.0.1:" + servicePort;
  let context, proxy;
  let failEvents = false;
  const sent = [];
  try {
    await until(async () => (await fetch(local + "/api/quizzes")).ok, "Isolated server startup");
    const studentBank = await (await fetch(local + "/api/quiz/" + bankId + "?student=" + alias)).json();
    // Route the extension's fixed loopback origin into the isolated server. Reject every outside destination.
    proxy = http.createServer(async (req, res) => {
      try {
        const u = new URL(req.url);
        if (u.origin !== "http://127.0.0.1:7410") { res.writeHead(403).end(); return; }
        const chunks = [];
        for await (const chunk of req) chunks.push(chunk);
        const body = Buffer.concat(chunks);
        if (u.pathname === "/api/events") {
          sent.push(JSON.parse(body));
          if (failEvents) { res.writeHead(503).end(); return; }
        }
        const forward = await fetch(local + u.pathname + u.search, { method: req.method,
          headers: { "content-type": "application/json" }, body: body.length ? body : undefined });
        res.writeHead(forward.status, { "content-type": "application/json" }).end(await forward.text());
      } catch { res.writeHead(502).end(); }
    });
    proxy.on("connect", (_request, socket) => socket.destroy());
    const proxyPort = await listen(proxy);
    context = await chromium.launchPersistentContext(path.join(tmp, "profile"), {
      channel: "chromium", executablePath: process.env.CHROMIUM_PATH || undefined, headless: true,
      viewport: { width: 1280, height: 800 }, args: ["--load-extension=" + extension, "--disable-extensions-except=" + extension,
        "--proxy-server=http://127.0.0.1:" + proxyPort, "--proxy-bypass-list=<-loopback>", "--mute-audio", "--disable-audio-output", "--disable-background-networking"]
    });
    await context.addInitScript(() => {
      Object.defineProperty(window, "speechSynthesis", { configurable: true, value: { speak() {}, cancel() {} } });
      window.AudioContext = window.webkitAudioContext = class {};
      HTMLMediaElement.prototype.play = () => Promise.resolve();
    });
    const html = fixture([...bank, unknown]);
    await context.route(/^https:\/\/(copytrap-fixture\.instructure\.com|outside\.invalid)\//, route =>
      route.fulfill({ contentType: "text/html; charset=utf-8", body: html }));
    const serviceWorker = context.serviceWorkers()[0] || await context.waitForEvent("serviceworker");
    const popupURL = serviceWorker.url().replace(/[^/]+$/, "popup.html");
    const page = context.pages()[0];
    page.on("pageerror", error => console.error("page error", error.message));
    await page.goto(tenant + route);
    const copies = async () => {
      const result = await (await fetch(local + "/api/summary?quiz=" + bankId)).json();
      return result.students.find(s => s.student === alias) || { copies: 0, chars: 0 };
    };
    async function select(first, last = first, start = 0, end = null) {
      return page.evaluate(({ first, last, start, end }) => {
        document.querySelector("main").focus();
        const a = document.querySelector(first).firstChild, b = document.querySelector(last).firstChild;
        const r = new Range(); r.setStart(a, start); r.setEnd(b, end ?? b.length);
        const s = getSelection(); s.removeAllRanges(); s.addRange(r); return s.toString();
      }, { first, last, start, end });
    }
    const mod = process.platform === "darwin" ? "Meta" : "Control";
    async function paste() {
      await page.keyboard.press(mod + "+c");
      const editor = page.locator("#scratch");
      await editor.fill(""); await editor.focus(); await page.keyboard.press(mod + "+v");
      return editor.inputValue();
    }
    async function popup() {
      const panel = await context.newPage();
      await page.bringToFront(); await panel.goto(popupURL);
      await panel.locator("#setup").waitFor({ state: "visible", timeout: 4000 });
      return panel;
    }
    const first = "#question_101 .question_text p", second = "#question_102 .question_text p";
    const lastOption = "#question_101 .answer:last-child .answer_label";
    await select(first); assert.equal(await paste(), bank[0].stem); assert.equal((await copies()).copies, 0);
    let panel = await popup();
    await panel.locator("#quiz").fill(bankId); await panel.locator("#student").fill(alias);
    await panel.locator("#connect").click();
    await until(async () => (await panel.locator("#status").innerText()).includes("is on"), "Enable through popup");
    await panel.close(); await page.bringToFront();
    await select(first, lastOption);
    const full = await paste();
    assert(full.includes(studentBank.questions[0].decoy), "Assigned alternate pasted");
    assert(!full.includes(bank[0].stem) && !full.includes("HIDDEN TEMPLATE"), "No original or hidden template pasted");
    const visibleChoices = [...bank[0].options].reverse().map(o => o.text);
    let previous = -1;
    for (const choice of visibleChoices) { const position = full.indexOf(choice); assert(position > previous, "Shuffled choices retain their order"); previous = position; }
    const totalChars = [bank[0].stem, ...visibleChoices].reduce((sum, text) => sum + Array.from(text).length, 0);
    await until(async () => (await copies()).copies === 1, "First real copy reached the API");
    assert.equal((await copies()).chars, totalChars);
    const trap = bank[0].decoys.find(d => d.text === studentBank.questions[0].decoy).trap;
    await page.locator('#question_101 input[value="' + trap + '"]').check();
    await until(async () => (await copies()).trapHits === 1, "Answer mapped through shuffled choices");
    const stats = await copies();
    await page.evaluate(s => { document.querySelector("#copies").textContent=s.copies; document.querySelector("#chars").textContent=s.chars; }, stats);
    if (process.env.COPYTRAP_SCREENSHOT) {
      await page.evaluate(() => { document.querySelector("#scratch").scrollTop = 0; window.scrollTo(0, 0); });
      await page.screenshot({ path: process.env.COPYTRAP_SCREENSHOT });
    }
    await select(first, first, 0, 5); assert.equal(await paste(), studentBank.questions[0].decoy);
    await until(async () => (await copies()).chars === totalChars + 5, "Partial copy counts five characters");
    const secondOption = "#question_102 .answer:last-child .answer_label";
    const saved = await select(secondOption, secondOption, 0, 3); assert.equal(await paste(), saved);
    const secondTrap = bank[1].decoys.find(d => d.text === studentBank.questions[1].decoy).trap;
    await page.locator('#question_102 input[value="' + secondTrap + '"]').check();
    await until(async () => (await copies()).answered === 2, "Second answer reached the API");
    assert.equal((await copies()).trapHits, 1, "Selecting an option fragment never marks an alternate as delivered");
    await select("#question_103 .question_text p"); assert.equal(await paste(), bank[2].stem);
    await select("#question_104 .question_text p", "#question_104 .question_text p", 0, 2);
    assert.equal(await paste(), "▧", "One emoji masked once");
    await select("#outside", second); const multi = await paste();
    assert(multi.includes("Unit 3 practice") && multi.includes(studentBank.questions[0].decoy) && multi.includes(studentBank.questions[1].decoy));
    assert(!multi.includes("HIDDEN TEMPLATE") && !multi.includes(bank[0].stem) && !multi.includes(bank[1].stem));
    await until(async () => (await copies()).copies === 5, "One copy per eligible gesture, including two-question copy");
    const afterMulti = await copies();
    assert.equal(afterMulti.events.filter(e => e.type === "copy")[3].chars, 1);
    assert.deepEqual(sent.filter(e => e.type === "copy").at(-1).qs, [bank[0].id, bank[1].id]);
    const input = page.locator("#scratch"); await input.fill("my own words"); await input.focus();
    await page.keyboard.press(mod + "+a"); await page.keyboard.press(mod + "+c"); await input.fill(""); await page.keyboard.press(mod + "+v");
    assert.equal(await input.inputValue(), "my own words");
    await select("#outside"); assert.equal(await paste(), "Unit 3 practice");
    await page.reload(); await page.locator("#copytrap-canvas-notice").getByText("Copy protection is on.").waitFor();
    await page.evaluate(() => { const n = document.querySelector("#question_101"); n.replaceWith(n.cloneNode(true)); });
    await select(first); assert.equal(await paste(), studentBank.questions[0].decoy);
    await until(async () => (await copies()).copies === 6, "Reload and replaced Canvas question");
    failEvents = true; await select(first); await paste();
    await until(async () => (await page.locator("#copytrap-canvas-notice").innerText()).includes("unconfirmed"), "Visible failed-delivery notice");
    failEvents = false;
    for (const url of [tenant + "/courses/8/quizzes/17/take", tenant + "/courses/8/quizzes/16/edit", "https://outside.invalid" + route]) {
      await page.goto(url); await select(first); assert.equal(await paste(), bank[0].stem);
      assert.equal(await page.locator("#copytrap-canvas-notice").count(), 0);
    }
    await page.goto(tenant + route); await page.locator("#copytrap-canvas-notice").getByText("Copy protection is on.").waitFor();
    panel = await popup(); await panel.locator("#off").click();
    await until(async () => (await panel.locator("#status").innerText()).includes("is off"), "Disable from popup");
    await panel.close(); await page.bringToFront(); await select(first); assert.equal(await paste(), bank[0].stem);
    assert.equal((await copies()).copies, 6);
    for (const event of sent) {
      const keys = ["chars", "detail", "q", "quiz", "student", "type"];
      if (event.qs) keys.push("qs");
      assert.deepEqual(Object.keys(event).sort(), keys.sort());
      assert(!JSON.stringify(event).includes(bank[0].stem));
    }
    console.log("PASS · native keyboard clipboard, paired quiz and wrong-option match, partial and mixed selections, exemption, emoji mask, answer editor, per-gesture counts, reload, unconfirmed delivery, off switch and domain/route isolation");
    console.log("First copy: " + stats.copies + " event, " + stats.chars + " selected characters. Only synthetic participant data used.");
  } finally {
    if (context) await context.close();
    if (proxy) { proxy.closeAllConnections(); await new Promise(resolve => proxy.close(resolve)); }
    service.kill();
  }
}
run().catch(error => { console.error(error); process.exitCode = 1; });
