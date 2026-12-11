# CopyTrap

**When a student copies a quiz question to paste into an AI, the paste is a different question.**

The question on screen stays the same. What lands on the clipboard is a look-alike the teacher approved: same answer choices, different right answer. The AI answers the look-alike, confidently, and that answer is wrong for the real quiz. The teacher sees who copied, and who then picked the look-alike's answer.

**[Try the live demo in your browser](https://copytrap.dominares.org)** (nothing to install, nothing sent anywhere)

[![A copied question pasted into an AI: the AI answers the look-alike, and the teacher sees the trap hit](shots/10-live-demo.png)](https://copytrap.dominares.org)

On screen: *"During which phase of mitosis do the chromosomes **line up along the middle** of the cell?"* (Metaphase)
Pasted: *"During which phase of mitosis do the sister chromatids **pull apart**...?"* (Anaphase)

No AI detector. No spyware. No lockdown browser. No guessing from writing style. Just a count of what happened on the quiz page.

## Try it in one minute

Download the zip from [Releases](../../releases), unzip, then:

    python3 server.py

Open <http://127.0.0.1:7410/demo.html>. Copy a question on the left, paste it into the "Ask AI" box on the right, and watch the teacher's screen. On a Mac you can double-click `Start CopyTrap.command` instead.

Nothing to install: Python 3 standard library only. No packages, no account, nothing sent anywhere.

![The teacher's dashboard](shots/5-teacher-dashboard.png)

## What it cannot do

Read this before you rely on it:

- **Screenshots and phone photos are not seen at all.** A student who photographs the screen gets the real question.
- A student who retypes the question, or reads the paste carefully, gets past it.
- **A copy or a trap hit is a reason to talk to the student, not proof.** Do not grade or punish from this alone.
- It is for multiple-choice questions. Essays are a different problem.
- Canvas: on 2026-12-11 the extension's page matching was checked against a live Classic Quiz in a real Canvas course (it found every question and answer choice). The extension itself has **not yet been run inside a real course**, and LTI 1.3 has only passed its own checks. Reports welcome.

## For Classroom Teachers

1. Open **CopyTrap Classroom.app** (native Mac menu bar app, no Terminal window) or **Start Classroom.command**, or run `python3 server.py --classroom`.
2. In the **Quiz library** (`http://127.0.0.1:7410/`), create a quiz, clone a starter template, or **Import Canvas QTI (.zip / .xml) / CSV**.
3. Click **Project join screen** (`projector.html`) to display the 6-character **Join Code**, **Join URL** (`/join`), and scannable **QR code** (generated locally offline).
4. Use **Room Controls** (`Open`, `Pause`, `Lock`, `15m Timer`, `+5m`) from the projector or **Teacher Dashboard** (`teacher.html`) during class.
5. Inspect **Student Activity**, **Question Item Analysis**, print a **Conversation Sheet**, or export **Download CSV** / **Canvas Gradebook CSV**.

If the school network cannot resolve the Mac's `.local` name, set `COPYTRAP_STUDENT_HOST` to
the Mac's LAN address before starting. The teacher workspace runs on loopback port 7410, and the
student-only listener uses port 7411.

To build a standalone `.dmg` installer for Mac teachers: `./macos/build_dmg.sh` -> `dist/CopyTrap-Classroom.dmg`.

## For Canvas LMS (LTI 1.3, QTI, Chrome Web Store & Cloud)

Open **Canvas & LTI Hub** (`/canvas.html`) for:

- **LTI 1.3 Advantage Sandbox & Endpoints**:
  - `GET /api/lti/config.json` — Ready-to-paste Canvas Developer Key LTI 1.3 JSON (Deep Linking + Assignment & Grade Services scopes)
  - `GET /.well-known/jwks.json` — RSA-2048 public JWK
  - `GET/POST /lti/login` and `POST /lti/launch` — OIDC initiation, registered platform RS256 verification, Deep Linking quiz picker, and embedded quiz launch
  - `POST /api/lti/ags-passback` — Score + SpeedGrader integrity summary passback demo
- **Canvas QTI 1.2 / 2.1 Import & Export**: Upload Canvas QTI `.zip`/`.xml` exports (`POST /api/import/qti`) or export any CopyTrap quiz as Canvas QTI 1.2 (`GET /api/export/qti?quiz=<id>`).
- **Direct Canvas REST API Sync**: Connect with your Canvas URL and access token to pull quizzes from courses directly into CopyTrap.
- **Canvas Gradebook CSV**: `GET /api/results.csv?quiz=<id>&format=canvas` exports Canvas Gradebook import format.
- **CopyTrap for Canvas Chrome Extension (`extension/`)**: Supports Canvas Classic & New Quizzes with a saved-quiz dropdown and configurable server URL. Package for Chrome Web Store with `./extension/package_extension.sh` (see `extension/STORE_LISTING.md`).

## Run Cloud SaaS Mode or Docker

    COPYTRAP_TEACHER_PASSWORD=your-secret python3 server.py --cloud
    # Or deploy with render.yaml / fly.toml / Dockerfile:
    docker build -t copytrap . && docker run -p 7410:7410 -e COPYTRAP_TEACHER_PASSWORD=secret copytrap

In `--cloud` mode, teacher pages and APIs are protected by a signed `HttpOnly` login cookie (`/login.html`), while student quiz/join routes, `/healthz`, and LTI 1.3 endpoints remain accessible over HTTPS.

- `/demo.html` quiz, an "Ask AI" box and the teacher's screen side by side
- `/join.html` student join-code entry
- `/projector.html?quiz=demo` smartboard join code + QR display
- `/quiz.html?quiz=demo` what a student sees (with progress bar, auto-save, shuffle & timer support)
- `/teacher.html?quiz=demo` teacher dashboard, item analysis, and conversation sheet
- `/builder.html` quiz builder (manual, paste, QTI import, AI or template decoy drafts)
- `/canvas.html` Canvas LTI 1.3, QTI & REST API hub

No installs. Python 3 standard library only. The tally is kept in
`~/Library/Application Support/CopyTrap` on a Mac and `~/.copytrap` elsewhere (set `COPYTRAP_DATA` to move it).

## Rules it follows

- It only acts on its own quiz page. It never reads the clipboard, other tabs or other apps.
- Only the question text is swapped. Answer choices and exempt questions paste as selected.
- A trap hit needs BOTH: the look-alike reached the clipboard for that question, AND the
  student's final answer is the look-alike's answer. The same wrong answer without a copy is not a hit.
- Each student gets one of several look-alikes per question, always the same one, so two
  students' trap answers can differ.
- The answer key and trap answers never leave the server.
- Students are told up front that copying is recorded (`"notice": true` in the quiz file).
  The notice does not say what a paste contains.
- A copy is a reason to talk to the student, not proof. Screenshots and phone photos are not
  seen at all. Mark a question `"protect": false` (or do not use CopyTrap) for a student who
  needs to copy text into a reader or translator.

## Quiz file (`quizzes/<id>.json`)

    { "id": "demo", "title": "...", "notice": true,
      "questions": [ { "id": "q1", "stem": "...", "answer": "B",
          "options": [ {"key": "A", "text": "..."}, ... ],
          "decoys":  [ {"text": "look-alike question", "trap": "A"}, ... ] } ] }

The quiz builder writes this file for you (`POST /api/quizzes`; it checks every look-alike leads
to a wrong choice, and refuses calls from other websites). The built-in `demo` quiz is read-only:
open it in the builder and select "Make an editable copy". The server locks quiz content once activity is recorded.

`POST /api/decoys/generate {stem, options, answer}` drafts look-alikes with any OpenAI-style AI server on your own computer.
The default is Ollama (`http://127.0.0.1:11434/v1/chat/completions`, model `llama3.2`); change it with
`COPYTRAP_AI`, `COPYTRAP_AI_MODEL` and `COPYTRAP_AI_KEY`. Without one, the builder offers template drafts and
the demo's "Ask AI" box gives a simulated answer and says so. They are drafts: the builder will not save one until the teacher has marked it as read.

## Checks

    python3 tests/check_api.py               # server and tally (add --ai to also try your local AI)
    python3 tests/check_classroom_canvas.py  # join codes, QR, QTI, LTI
    python3 tests/check_cloud.py             # needs: COPYTRAP_TEACHER_PASSWORD=cloud-test-secret PORT=7434 python3 server.py --cloud
    PLAYWRIGHT=<path to node_modules/playwright> node tests/browser_check.mjs shots
                                             # real keyboard copy, real clipboard, real paste
    PLAYWRIGHT=<...> node tests/site_check.mjs      # the static live demo (see the top of the file)
    PLAYWRIGHT=<...> node tests/builder_check.mjs shots
                                             # builds a quiz in the builder, then copies from it as a student

## Free cloud deploy (Render)

1. render.com → **New → Blueprint** → pick this GitHub repo. `render.yaml` uses the **free** plan.
2. Teacher password: Render → service → **Environment** → `COPYTRAP_TEACHER_PASSWORD`.
3. Canvas: paste `https://<your-app>.onrender.com/api/lti/config.json` into Canvas **Admin → Developer Keys → + LTI Key → Paste JSON**, turn the key **On**, then add the app to a course with the Client ID.
4. So Canvas keeps working after the free service sleeps/restarts, set in Render **Environment**:
   - `COPYTRAP_LTI_PRIVATE_KEY`: output of `openssl genrsa 2048` (newlines may be written as `\n`).
   - `COPYTRAP_LTI_PLATFORMS`: `[{"issuer":"https://canvas.instructure.com","client_id":"<Client ID>","deployment_id":"<Deployment ID>","key_set_url":"https://sso.canvaslms.com/api/lti/security/jwks","auth_login_url":"https://sso.canvaslms.com/api/lti/authorize_redirect"}]`

Free-plan limit: quizzes created in the app are lost on restart (bundled quizzes and templates stay). Use `plan: starter` plus a disk for permanent storage.

## License

MIT. Made by [Dominares](https://dominares.org).
