# CopyTrap for Canvas

This unpacked Chrome extension pairs one Canvas Classic Quiz with one quiz in CopyTrap. The student sees the copy policy on the attempt page. The teacher dashboard uses the participant alias entered in the popup.

## Try it on this Mac

1. Start CopyTrap with `python3 server.py` from the project directory. [Open the split-screen demo](http://127.0.0.1:7410/demo.html) to try the standalone app without a Canvas account.
2. In Chrome, open `chrome://extensions`, enable **Developer mode**, select **Load unpacked** and choose this **extension** folder.
3. Open a Classic Quiz **Take the Quiz** page on an `*.instructure.com` school site. Open CopyTrap from the extension menu. Enter the matching CopyTrap quiz ID and a participant alias, then select **Enable for this quiz**. The demo bank is named `demo`.

Select part or all of a question and copy normally. Paste into your own text box. The [teacher dashboard](http://127.0.0.1:7410/teacher.html?quiz=demo) shows the copy count and the number of selected question and choice characters. Change the quiz query for a different bank. **Turn off for this quiz** restores normal copying.

## How the pairing works

- The extension activates on top-level HTTPS attempt pages matching `/courses/<number>/quizzes/<number>/take`. The pairing is specific to the school, course and quiz. It also survives reloading the page. Canvas New Quizzes, custom school domains, and native mobile apps are outside this version.
- The local service supplies the participant’s question variants. The extension indexes normalized stems by SHA-256 and verifies the displayed choices regardless of shuffle order. Copying a matched stem substitutes its assigned alternate. Selected answer choices retain their visible text and order. Unmatched or ambiguous stems in an enabled quiz paste as blocks. Explicitly exempt questions keep their original text and are excluded from the tally.
- One native copy produces one event. Its character count covers selected visible stems and choices, measured in Unicode code points. It excludes surrounding Canvas controls. A mixed selection preserves surrounding visible text. Copies from an answer editor or elsewhere on the page use ordinary browser behavior.
- The local service receives the quiz ID, participant alias, question or question IDs, count, and a matched answer key when the participant chooses a recognized multiple-choice answer. An options-only or scrambled copy carries its question context in the event detail. It does not mark the question as having delivered an alternate. Copied text and clipboard contents are never included in event payloads. A count is a prompt for a conversation about what happened.
- A failed connection during setup leaves the ordinary clipboard available. An active page shows the number of unconfirmed events if reporting later fails. The extension sends each event once because the current API has no idempotency key. Reconnect from the popup after a server restart.

The local service is fixed at `127.0.0.1:7410` on the browser’s own computer. A shared classroom dashboard across different devices would require an authenticated school service. Each browser’s pairing is editable in this prototype. No school credentials are needed for the local demo.

## Browser verification

With Node, Python 3, Playwright and its full Chromium browser available, run `node tests/browser.cjs` from this folder. Use `PLAYWRIGHT_MODULE` or `CHROMIUM_PATH` to point to existing local installations. The check loads the unpacked extension, drives keyboard copy and paste, and sends sample events only to its own temporary CopyTrap server. Set `COPYTRAP_SCREENSHOT` to save the resulting browser view. [View the verified Canvas fixture](canvas-preview.png).
