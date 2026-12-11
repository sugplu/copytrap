// Real-browser check of the static demo site (docs/), which has no server.
//   python3 tools/build_site.py && python3 -m http.server 7420 -d docs
//   PLAYWRIGHT=/path/to/node_modules/playwright node tests/site_check.mjs [screenshot.png]
import { createRequire } from "module";
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT || "playwright");
const BASE = process.env.COPYTRAP_SITE || "http://127.0.0.1:7420";
const MOD = process.platform === "darwin" ? "Meta" : "Control";
let fails = 0;
const check = (name, ok, extra) => { if (!ok) fails++; console.log((ok ? "PASS " : "FAIL ") + name + (ok || extra === undefined ? "" : "  -> " + JSON.stringify(extra))); };

const browser = await chromium.launch({ args: ["--mute-audio"] });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, permissions: ["clipboard-read", "clipboard-write"] });
const page = await ctx.newPage();
const errors = [];
page.on("pageerror", e => errors.push(String(e)));
await page.goto(BASE + "/");
const frame = page.frameLocator("iframe");
await frame.locator("[data-ct-q=q3]").waitFor();
const realStem = await frame.locator("[data-ct-q=q3] [data-ct-stem]").textContent();
const decoy = await frame.locator("[data-ct-q=q3]").getAttribute("data-ct-decoy");
await frame.locator("[data-ct-q=q3]").evaluate(el => {
  const r = document.createRange(); r.selectNodeContents(el);
  const s = getSelection(); s.removeAllRanges(); s.addRange(r);
});
await frame.locator("[data-ct-q=q3] [data-ct-stem]").focus().catch(() => {});
await page.frames()[1].evaluate(() => window.focus());
await page.keyboard.press(MOD + "+c");
const text = await page.evaluate(() => navigator.clipboard.readText());
check("copy pastes the look-alike, not the real question", text.includes(decoy) && !text.includes(realStem), text);

await page.locator("textarea").first().click();
await page.keyboard.press(MOD + "+v");
await page.waitForTimeout(600);
const body = await page.locator("body").innerText();
check("the Ask AI box says the decoy was matched", /Decoy Matched/i.test(body), body.slice(0, 200));
check("the AI answer is the trap answer (Anaphase), not Metaphase", /AI Answer:\s*B\) Anaphase/.test(body));

await frame.locator("[data-ct-q=q3] [data-ct-opt=B] input").check();
await page.waitForTimeout(2600);
const after = await page.locator("body").innerText();
check("the teacher panel shows the trap hit", /Trap Hit/i.test(after));
check("no script errors", errors.length === 0, errors);
if (process.argv[2]) await page.screenshot({ path: process.argv[2] });
await browser.close();
console.log(fails ? "\n" + fails + " FAILED" : "\nALL PASS");
process.exit(fails ? 1 : 0);
