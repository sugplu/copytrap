// Real-browser check of the quiz builder: build a quiz by hand, save it, then copy from it as a student.
//   PLAYWRIGHT=/path/to/node_modules/playwright node tests/builder_check.mjs [shots dir]
// Needs the server (python3 server.py). COPYTRAP_BASE picks another address, CHROMIUM_PATH another browser,
// COPYTRAP_QUIZZES the quiz folder if the server was started with one. The quiz it makes is removed at the end.
// The "Draft with AI" step runs only if the local AI answers; otherwise it checks the plain message instead.
import { createRequire } from "module";
import { fileURLToPath } from "url";
import fs from "fs";
import path from "path";
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT || "playwright");

const BASE = process.env.COPYTRAP_BASE || "http://127.0.0.1:7410";
const SHOTS = process.argv[2] || null;
const MOD = process.platform === "darwin" ? "Meta" : "Control";
const QUIZZES = process.env.COPYTRAP_QUIZZES || path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "quizzes");
const ID = "zz-builder-" + process.pid;
let fails = 0;
const check = (name, ok, extra) => { if (!ok) fails++; console.log((ok ? "PASS " : "FAIL ") + name + (ok || extra === undefined ? "" : "  -> " + JSON.stringify(extra))); };
const shot = async (page, name) => { if (SHOTS) await page.screenshot({ path: path.join(SHOTS, name), fullPage: true }); };

const browser = await chromium.launch({ args: ["--mute-audio"], executablePath: process.env.CHROMIUM_PATH || undefined });
const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, permissions: ["clipboard-read", "clipboard-write"] });
const page = await ctx.newPage();
const errors = [];
page.on("pageerror", e => errors.push(String(e)));
page.on("dialog", d => d.accept());
const msg = () => page.locator("#saveMsg").textContent();
const card = n => page.locator(".q-card").nth(n - 1);

try {
  await page.goto(BASE + "/builder.html");
  await page.waitForSelector(".q-card");
  check("opens on a blank new quiz", (await page.locator(".q-card").count()) === 1 && (await page.inputValue("#quizId")) === "");

  await page.fill("#title", "Solar System: Check " + process.pid);
  check("quiz ID is suggested from the title", (await page.inputValue("#quizId")) === "solar-system-check-" + process.pid);
  await page.fill("#quizId", ID);

  // Nothing filled in yet: Save must explain what is missing, not save.
  await page.click("#saveBtn");
  check("an empty question is refused with a plain reason", /Question 1: the question text is empty/.test(await msg()), await msg());

  // Paste two questions from a "document". One marks its answer with a line, one with a star.
  await page.click("#pasteToggle");
  await page.fill("#pasteBox", [
    "1. Which planet is closest to the sun?", "A) Venus", "B) Mercury", "C) Mars", "Answer: B", "",
    "2) Which planet has the most",
    "known moons?", "a. Earth", "*b. Saturn", "c. Mercury", "d. Mars",
  ].join("\n"));
  await page.click("#pasteAdd");
  check("pasted questions replace the empty starter", (await page.locator(".q-card").count()) === 2);
  check("pasted question text and choices are read", (await card(1).locator('[data-f="stem"]').inputValue()) === "Which planet is closest to the sun?"
    && (await card(1).locator('[data-f="opt"]').count()) === 3);
  check("a question split over two lines is joined", (await card(2).locator('[data-f="stem"]').inputValue()) === "Which planet has the most known moons?");
  check("'Answer: B' and a starred choice both mark the correct answer",
    (await card(1).locator('[data-f="answer"]:checked').inputValue()) === "B" && (await card(2).locator('[data-f="answer"]:checked').inputValue()) === "B");

  // Write a look-alike by hand for question 1.
  await card(1).locator('[data-a="adddecoy"]').click();
  await card(1).locator('[data-f="decoy"]').fill("Which planet is known as the red planet?");
  const traps = await card(1).locator('[data-f="trap"] option').evaluateAll(os => os.map(o => o.value));
  check("a look-alike can only lead to a WRONG choice", JSON.stringify(traps) === JSON.stringify(["A", "C"]), traps);
  await card(1).locator('[data-f="trap"]').selectOption("C");

  // Changing the correct answer to the look-alike's choice must not leave it pointing at the right answer.
  await card(1).locator('[data-f="answer"][value="C"]').check();
  await page.click("#saveBtn");
  check("a look-alike left pointing at the correct answer blocks saving", /pick the wrong choice/.test(await msg()), await msg());
  await card(1).locator('[data-f="answer"][value="B"]').check();
  await card(1).locator('[data-f="trap"]').selectOption("C");

  // Removing a choice re-letters the rest and carries the answer along.
  await card(2).locator('[data-a="delopt"][data-o="0"]').click();
  check("removing a choice re-letters the rest and keeps the answer",
    (await card(2).locator('[data-f="answer"]:checked').inputValue()) === "A" && (await card(2).locator('[data-f="opt"]').first().inputValue()) === "Saturn");

  // Draft with the local AI (question 2).
  await card(2).locator('[data-a="draft"]').click();
  await page.waitForFunction(() => document.querySelector(".draft") ||
    /not running|nothing usable|failed/i.test(document.querySelectorAll('[data-r="draftmsg"]')[1]?.textContent || ""), null, { timeout: 120000 });
  if (await page.locator(".draft").count()) {
    const drafts = await card(2).locator(".draft textarea").evaluateAll(ts => ts.map(t => t.value));
    console.log("     AI drafts: " + JSON.stringify(drafts));
    check("AI drafts arrive marked as drafts", drafts.length >= 1 && drafts.every(t => t.length > 10));
    await shot(page, "7-builder-ai-draft.png");
    await page.click("#saveBtn");
    check("an unread AI draft blocks saving", /read the AI draft/.test(await msg()), await msg());
    for (let n = await card(2).locator('[data-a="approve"]').count(); n > 0; n--) await card(2).locator('[data-a="approve"]').first().click();
    check("approving clears the draft mark", (await page.locator(".draft").count()) === 0);
  } else {
    check("with no local AI the builder says so plainly", /not running|nothing usable/i.test(await card(2).locator('[data-r="draftmsg"]').textContent()));
  }

  await page.click("#saveBtn");
  await page.waitForFunction(() => /Saved|ID|not|could/i.test(document.getElementById("saveMsg").textContent));
  check("the quiz saves", /^Saved\. 2 questions/.test(await msg()), await msg());
  check("after saving, the student and dashboard links appear", await page.locator("#studentLink").isVisible()
    && new URL(await page.locator("#studentLink").evaluate(a => a.href)).pathname === "/quiz.html"
    && new URL(await page.locator("#studentLink").evaluate(a => a.href)).searchParams.get("quiz") === ID
    && await page.locator("#teacherLink").isVisible());
  const file = JSON.parse(fs.readFileSync(path.join(QUIZZES, ID + ".json"), "utf8"));
  check("the quiz file holds what was built", file.questions.length === 2 && file.questions[0].answer === "B"
    && file.questions[0].decoys[0].trap === "C" && file.questions[1].options[0].text === "Saturn", file.questions[0]);
  await shot(page, "8-builder-saved.png");

  // Reload: the builder shows the saved quiz again.
  await page.goto(BASE + "/builder.html?quiz=" + ID);
  await page.waitForSelector(".q-card");
  check("the saved quiz reopens in the builder", (await page.inputValue("#title")).startsWith("Solar System")
    && (await card(1).locator('[data-f="decoy"]').inputValue()) === "Which planet is known as the red planet?");

  // A student copies question 1 of the new quiz with the keyboard: the look-alike is what lands on the clipboard.
  const quiz = await ctx.newPage();
  await quiz.goto(BASE + "/quiz.html?quiz=" + ID + "&student=Builder%20Check");
  await quiz.waitForSelector("[data-ct-stem]");
  await quiz.evaluate(() => {
    const r = document.createRange(); r.selectNodeContents(document.querySelector("[data-ct-stem]"));
    const s = getSelection(); s.removeAllRanges(); s.addRange(r);
  });
  await quiz.keyboard.press(MOD + "+c");
  const pasted = await quiz.evaluate(() => navigator.clipboard.readText());
  check("a student copying the new quiz pastes the look-alike", pasted === "Which planet is known as the red planet?", pasted);
  await quiz.locator('[data-ct-q="q1"] [data-ct-opt="C"] input').check();
  await quiz.waitForTimeout(400);
  const sum = await (await page.request.get(BASE + "/api/summary?quiz=" + ID)).json();
  const me = sum.students.find(s => s.student === "Builder Check");
  check("…and choosing its answer shows as a trap hit for the teacher", me && me.copies === 1 && me.trapHits === 1, me);
  await quiz.close();

  // With activity recorded, the builder warns before look-alikes are changed.
  await page.goto(BASE + "/builder.html?quiz=" + ID);
  await page.waitForSelector(".q-card");
  check("the builder warns when a quiz already has recorded activity", /already been recorded/.test(await page.locator("#noteBanner").textContent()));

  // The demo quiz is read-only, and can be copied.
  await page.goto(BASE + "/builder.html?quiz=demo");
  await page.waitForSelector("#dupBtn");
  check("the demo quiz opens with all 5 questions", (await page.locator(".q-card").count()) === 5);
  await shot(page, "9-builder-demo.png");
  await page.click("#saveBtn");
  check("the demo quiz is read-only in the builder", /read-only/.test(await msg()), await msg());
  await page.click("#dupBtn");
  check("an editable copy gets its own title and ID", /\(copy\)$/.test(await page.inputValue("#title"))
    && (await page.inputValue("#quizId")) !== "demo" && !(await page.locator("#quizId").isDisabled()));

  // The dashboard links back to the builder for the quiz it shows.
  await page.goto(BASE + "/teacher.html?quiz=" + ID);
  check("the dashboard's Edit Quiz link opens this quiz in the builder",
    (await page.locator("#editQuizLink").getAttribute("href")) === "builder.html?quiz=" + ID);
  check("no script errors on any page", errors.length === 0, errors);
} finally {
  await page.request.post(BASE + "/api/reset?quiz=" + ID).catch(() => {});
  fs.rmSync(path.join(QUIZZES, ID + ".json"), { force: true });
  await browser.close();
}
console.log("\n" + (fails ? fails + " FAILED" : "ALL PASS"));
process.exit(fails ? 1 : 0);
