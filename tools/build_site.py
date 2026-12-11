#!/usr/bin/env python3
"""Build docs/: the demo as a plain static site (no server), for GitHub Pages.

    python3 tools/build_site.py [custom.domain]
"""
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB, OUT = os.path.join(HERE, "web"), os.path.join(HERE, "docs")
REPO = "https://github.com/sugplu/copytrap"

shutil.rmtree(OUT, ignore_errors=True)
os.makedirs(OUT)
for name in ("copytrap.js", "teacher.css", "demo-api.js"):
    shutil.copy(os.path.join(WEB, name), OUT)
shutil.copy(os.path.join(HERE, "shots", "10-live-demo.png"), os.path.join(OUT, "preview.png"))

quiz = json.load(open(os.path.join(HERE, "quizzes", "demo.json")))
shim = "<script>window.__CT_QUIZ__ = %s;</script>\n<script src=\"demo-api.js\"></script>\n" % json.dumps(quiz).replace("</", "<\\/")
banner = ('<div style="background:#111827;color:#fff;padding:10px 16px;font:14px/1.4 system-ui,sans-serif;display:flex;gap:12px;'
          'flex-wrap:wrap;align-items:center;justify-content:center">'
          '<span><b>CopyTrap</b> live demo, running only in your browser. Copy a question on the left, paste it on the right.</span>'
          '<a href="%s" style="color:#fff;background:#2563eb;padding:6px 12px;border-radius:999px;text-decoration:none;font-weight:600">'
          'Free download + code</a>'
          '<a href="https://dominares.org/" style="color:#cbd5e1">Made by Dominares</a></div>\n' % REPO)
meta = ('<meta property="og:title" content="CopyTrap: the copied quiz question is not the question">\n'
        '<meta property="og:description" content="When a student copies a quiz question to paste into an AI, the paste is a '
        'look-alike with a different right answer. Free and open source.">\n'
        '<meta property="og:image" content="https://copytrap.dominares.org/preview.png">\n<meta name="twitter:card" content="summary_large_image">\n')


def page(src, dst, is_demo):
    s = open(os.path.join(WEB, src)).read()
    assert "<head>" in s
    s = s.replace("<head>", "<head>\n" + (meta if is_demo else "") + shim, 1)
    if is_demo:
        assert '<script src="app.js"></script>' in s and 'href="teacher.html?quiz=demo"' in s
        s = s.replace('<script src="app.js"></script>', "")
        s = s.replace('href="teacher.html?quiz=demo"', 'href="%s#try-it-in-one-minute"' % REPO)
        s = s.replace("Open the Results page", "Get the full app")
        i = s.index("<body")
        j = s.index(">", i) + 1
        s = s[:j] + "\n" + banner + s[j:]
    open(os.path.join(OUT, dst), "w").write(s)


page("demo.html", "index.html", True)
page("quiz.html", "quiz.html", False)
open(os.path.join(OUT, ".nojekyll"), "w").close()
if len(sys.argv) > 1:
    open(os.path.join(OUT, "CNAME"), "w").write(sys.argv[1] + "\n")
print("built", OUT, sorted(os.listdir(OUT)))
