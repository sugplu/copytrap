# Chrome Web Store Submission Guide — CopyTrap for Canvas

## Package Zip
Run `./extension/package_extension.sh` to produce `dist/copytrap-canvas-extension.zip` with only the runtime MV3 files and icons (`16`, `48`, `128`).

## Store Listing Copy
- **Title**: CopyTrap for Canvas
- **Short Summary (132 chars)**: Zero-spyware quiz integrity for Canvas LMS: replaces copied stems with teacher-approved look-alikes and logs copy totals.
- **Category**: Education

## Permission Justifications (for Chrome Web Store Review)
- **`storage`**: Stores the active quiz pairing (`quiz`, `student` alias, `revision`) and optional classroom server URL in `chrome.storage.local`.
- **Host permissions (`http://127.0.0.1/*` + optional server URL)**: Fetches the student's quiz decoy catalog and sends copy/answer count events only to the teacher's configured CopyTrap server.
- **Content script (`*.instructure.com`)**: Runs strictly on paired Canvas quiz attempt pages (`/courses/*/quizzes/*/take*` and New Quizzes `*.quiz-lti-*.instructure.com/*`). Never reads the clipboard, other tabs, webcams, or answer editors.

## Privacy Policy / Data Disclosure
- Collects **no** clipboard contents, **no** browsing history, **no** webcam/audio/keystroke data, and **no** off-quiz activity.
- Sends only: `{quiz, student alias, question ID, character count, chosen option key}` to the school/teacher's configured CopyTrap server.
