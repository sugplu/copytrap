// Run against an isolated --classroom server with COPYTRAP_STUDENT_HOST=127.0.0.1.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT || "playwright");
const base = process.env.COPYTRAP_BASE || "http://127.0.0.1:7410";
const browser = await chromium.launch({ args: ["--mute-audio", "--disable-audio-output"] });
try {
  const page = await browser.newPage();
  await page.goto(base);
  await page.getByRole("button", { name: "Copy student link" }).first().click();
  const url = new URL(await page.locator("#share").inputValue());
  const name = "Classroom check " + Date.now();
  url.searchParams.set("student", name);
  for (const path of ["/teacher.html", "/builder.html", "/api/summary?quiz=demo", "/api/quiz-full/demo", "/api/results.csv?quiz=demo"]) {
    assert.equal((await page.request.get(url.origin + path)).status(), 403);
  }
  assert.equal((await page.request.post(url.origin + "/api/reset?quiz=demo")).status(), 403);
  await page.goto(url.toString());
  await page.locator("#submit").click();
  assert.match(await page.locator("#status").textContent(), /each question/);
  for (const q of await page.locator("[data-ct-q]").all()) await q.locator("input").first().check();
  await page.route("**/api/submit", async route => {
    assert.equal((await route.fetch()).status(), 200);
    await route.abort();
  }, { times: 1 });
  await page.locator("#submit").click();
  await page.getByText("Submission unconfirmed.", { exact: false }).waitFor();
  await page.locator("#submit").click();
  await page.locator("#done").waitFor();
  const query = "?quiz=" + encodeURIComponent(url.searchParams.get("quiz"));
  const summary = await (await page.request.get(base + "/api/summary" + query)).json();
  const student = summary.students.find(row => row.student === name);
  assert.equal(student.submitted, true);
  assert.equal(student.answered, student.total);
  assert.equal(student.events.filter(e => e.type === "submit").length, 1);
  const csv = await (await page.request.get(base + "/api/results.csv" + query)).text();
  assert.ok(csv.includes(name + ",True,"));
  console.log("PASS classroom link, teacher access restrictions, incomplete answers, lost confirmation, retry, tally and CSV");
} finally {
  await browser.close();
}
