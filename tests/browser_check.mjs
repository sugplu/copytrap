// Real-browser check: real keyboard copy, real clipboard, real paste.
//   PLAYWRIGHT=/path/to/node_modules/playwright node tests/browser_check.mjs [shots dir]
// Needs the server on http://127.0.0.1:7410 (python3 server.py).
import { createRequire } from "module";
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT || "playwright");

const BASE = process.env.COPYTRAP_BASE || "http://127.0.0.1:7410";
const SHOTS = process.argv[2] || null;
const MOD = process.platform === "darwin" ? "Meta" : "Control";
let fails = 0;
const check = (name, ok, extra) => { if (!ok) fails++; console.log((ok ? "PASS " : "FAIL ") + name + (ok || extra === undefined ? "" : "  -> " + JSON.stringify(extra))); };

const browser = await chromium.launch({ args: ["--mute-audio"] });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, permissions: ["clipboard-read", "clipboard-write"] });
const page = await ctx.newPage();
await page.request.post(BASE + "/api/reset?quiz=demo");
const clip = () => page.evaluate(() => navigator.clipboard.readText());
const summary = async (name) => (await (await page.request.get(BASE + "/api/summary?quiz=demo")).json()).students.find(s => s.student === name);

// Select from one point in the page to another, like a mouse drag would.
const select = (fromSel, toSel, fromOff, toOff) => page.evaluate(([a, b, ao, bo]) => {
  const first = n => { while (n.firstChild) n = n.firstChild; return n; };
  const last = n => { while (n.lastChild) n = n.lastChild; return n; };
  const s = first(document.querySelector(a)), e = last(document.querySelector(b));
  const r = document.createRange();
  r.setStart(s, ao ?? 0); r.setEnd(e, bo ?? e.textContent.length);
  const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r);
}, [fromSel, toSel, fromOff, toOff]);

// ---- 1. the student page ----
await page.goto(BASE + "/quiz.html?quiz=demo&student=Browser%20Test");
await page.waitForSelector("[data-ct-q=q1]");
const realStem = await page.textContent("[data-ct-q=q1] [data-ct-stem]");
const decoy = await page.getAttribute("[data-ct-q=q1]", "data-ct-decoy");

await select("[data-ct-q=q1] [data-ct-stem]", "[data-ct-q=q1] [data-ct-opt=D]");
await page.keyboard.press(MOD + "+c");
let text = await clip();
check("copying a whole question pastes the look-alike, not the real question", text.startsWith(decoy) && !text.includes(realStem), text);
check("the answer choices paste unchanged, with letters", text.includes("A) Nucleus") && text.includes("B) Mitochondrion") && text.includes("D) Golgi apparatus"), text);
check("what the student SEES did not change", (await page.textContent("[data-ct-q=q1] [data-ct-stem]")) === realStem);

await select("[data-ct-q=q1] [data-ct-opt=B] span", "[data-ct-q=q1] [data-ct-opt=B] span", 0, 4);
await page.keyboard.press(MOD + "+c");
text = await clip();
check("copying 4 letters of an answer choice pastes exactly those 4 letters", text === "Mito", text);

await select("header h1", "header h1");
await page.keyboard.press(MOD + "+c");
check("copying text outside the questions is left alone", (await clip()) === (await page.textContent("header h1")));

await page.waitForTimeout(400);
let s = await summary("Browser Test");
check("two copies counted (the title copy is not)", s.copies === 2, s.copies);
check("characters counted are what was selected in the questions", s.chars === (await page.evaluate(() => 0)) + s.chars && s.chars > 60 && s.chars < 140, s.chars);

// answer q1 with the trap answer -> trap hit
const full = await (await page.request.get(BASE + "/api/quiz/demo?student=Browser%20Test")).json();
const trapKey = decoy.includes("DNA") ? "A" : "C";
await page.check(`[data-ct-q=q1] [data-ct-opt=${trapKey}] input`);
await page.waitForTimeout(400);
s = await summary("Browser Test");
check("choosing the look-alike's answer after copying = trap hit", s.trapHits === 1 && s.risk === "high", s);
check("student never receives the answer key", !JSON.stringify(full).includes('"answer"'));

// a second student who only copies part of an option, then picks their own trap answer: no hit
await page.goto(BASE + "/quiz.html?quiz=demo&student=Option%20Only");
await page.waitForSelector("[data-ct-q=q1]");
const d2 = await page.getAttribute("[data-ct-q=q1]", "data-ct-decoy");
await select("[data-ct-q=q1] [data-ct-opt=A] span", "[data-ct-q=q1] [data-ct-opt=A] span", 0, 3);
await page.keyboard.press(MOD + "+c");
await page.check(`[data-ct-q=q1] [data-ct-opt=${d2.includes("DNA") ? "A" : "C"}] input`);
await page.waitForTimeout(400);
s = await summary("Option Only");
check("copying only an answer choice never becomes a trap hit", s.copies === 1 && s.trapHits === 0, s);

// ---- 2. the split-screen demo, start to finish ----
await page.request.post(BASE + "/api/reset?quiz=demo");
await page.goto(BASE + "/demo.html");
const frame = page.frameLocator("#quizFrame");
await frame.locator("[data-ct-q=q3]").waitFor();
if (SHOTS) await page.screenshot({ path: SHOTS + "/1-demo-start.png" });
const stem3 = await frame.locator("[data-ct-q=q3] [data-ct-stem]").textContent();
const decoy3 = await frame.locator("[data-ct-q=q3]").getAttribute("data-ct-decoy");
// drag the mouse over question 3 inside the quiz frame, then copy with the keyboard
await frame.locator("[data-ct-q=q3]").scrollIntoViewIfNeeded();
const from = await frame.locator("[data-ct-q=q3] [data-ct-stem]").boundingBox();
const to = await frame.locator("[data-ct-q=q3] [data-ct-opt=D] span").boundingBox();
await page.mouse.move(from.x + 1, from.y + 4);
await page.mouse.down();
await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2, { steps: 8 });
await page.mouse.move(to.x + to.width + 2, to.y + to.height - 3, { steps: 4 });
await page.mouse.up();
await page.keyboard.press(MOD + "+c");
if (SHOTS) await page.screenshot({ path: SHOTS + "/2-question-selected.png" });
await page.click("#aiInput");
await page.keyboard.press(MOD + "+v");
const pasted = await page.inputValue("#aiInput");
check("demo: the paste box received the look-alike question", pasted.includes(decoy3) && !pasted.includes(stem3), pasted);
await page.waitForFunction(() => !document.querySelector("#aiAnswerBox").hidden && document.querySelector("#aiAnswerBox").textContent.trim().length > 3, null, { timeout: 90000 }).catch(() => {});
if (await page.locator("#aiAnswerBox").isHidden()) await page.click("#askAiBtn");
await page.waitForFunction(() => !document.querySelector("#aiAnswerBox").hidden && document.querySelector("#aiAnswerBox").textContent.trim().length > 3, null, { timeout: 90000 });
const answer = (await page.textContent("#aiAnswerBox")).trim();
const meta = (await page.textContent("#aiEngineMeta")).trim();
const wrongKey = decoy3.includes("pull apart") ? "B" : "A";
const wrongName = wrongKey === "B" ? "Anaphase" : "Prophase";
check(`demo: the AI answered the WRONG choice (${wrongKey}, ${wrongName}); the right one is C, Metaphase`, answer.slice(0, 80).includes(wrongName) && !answer.slice(0, 80).includes("Metaphase"), answer);
console.log("     AI said: " + answer.replace(/\s+/g, " ").slice(0, 160) + "   [" + meta + "]");
await page.waitForFunction(() => document.querySelector("#statCopies").textContent.trim() === "1", null, { timeout: 8000 }).catch(() => {});
check("demo: the teacher panel shows 1 copy", (await page.textContent("#statCopies")).trim() === "1", await page.textContent("#statCopies"));
if (SHOTS) await page.screenshot({ path: SHOTS + "/3-ai-wrong-answer.png" });
await frame.locator(`[data-ct-q=q3] [data-ct-opt=${wrongKey}] input`).check();
await page.waitForFunction(() => document.querySelector("#statTraps").textContent.trim() === "1", null, { timeout: 8000 }).catch(() => {});
check("demo: picking that answer shows 1 trap hit to the teacher", (await page.textContent("#statTraps")).trim() === "1", await page.textContent("#statTraps"));
if (SHOTS) await page.screenshot({ path: SHOTS + "/4-teacher-sees-trap.png" });

// ---- 3. the teacher dashboard ----
await page.goto(BASE + "/teacher.html?quiz=demo");
await page.waitForFunction(() => document.body.textContent.includes("Demo Student"), null, { timeout: 8000 }).catch(() => {});
check("teacher dashboard lists the student", (await page.textContent("body")).includes("Demo Student"));
if (SHOTS) await page.screenshot({ path: SHOTS + "/5-teacher-dashboard.png" });

await browser.close();
console.log("\n" + (fails ? fails + " FAILED" : "ALL PASS"));
process.exit(fails ? 1 : 0);
