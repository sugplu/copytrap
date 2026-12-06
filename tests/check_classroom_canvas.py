#!/usr/bin/env python3
"""Comprehensive check for QR, QTI 1.2/2.1, LTI 1.3, classroom sessions, and Canvas APIs.

Run standalone for unit checks, or with `--http <base>` (and optional `--student <student_base>`)
against a running `server.py --classroom` instance.
"""
import base64
import json
import os
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import lti
import qr
import qti
import server

fails = 0


def check(name, ok, extra=""):
    global fails
    if not ok:
        fails += 1
    print(("PASS " if ok else "FAIL ") + name + ((f"  {extra}") if extra and not ok else ""))


# ---- 1. Pure-stdlib module unit tests (works offline & sandboxed) ----

svg = qr.to_svg("http://192.168.1.10:7411/join.html?code=A7K9P2")
check("QR SVG generated", svg.startswith("<svg") and "<path" in svg and svg.endswith("</svg>"))

demo = json.load(open(os.path.join(HERE, "quizzes", "demo.json"), encoding="utf-8"))
zip_bytes = qti.export_qti_zip(demo)
check("QTI 1.2 zip exported", zip_bytes[:2] == b"PK" and len(zip_bytes) > 500)
roundtrip = qti.parse_quiz_upload("demo-qti.zip", zip_bytes)
check(
    "QTI 1.2 round-trip preserves questions, answers, and decoys",
    len(roundtrip["questions"]) == 5
    and roundtrip["questions"][0]["answer"] == demo["questions"][0]["answer"]
    and len(roundtrip["questions"][0]["decoys"]) == len(demo["questions"][0]["decoys"]),
)

qti21_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<assessmentItem xmlns="http://www.imsglobal.org/xsd/imsqti_v2p1" title="QTI 2.1 Sample">
  <responseDeclaration identifier="RESPONSE" cardinality="single" baseType="identifier">
    <correctResponse><value>ChoiceB</value></correctResponse>
  </responseDeclaration>
  <itemBody>
    <choiceInteraction responseIdentifier="RESPONSE" maxChoices="1">
      <prompt>What is H2O?</prompt>
      <simpleChoice identifier="ChoiceA">Oxygen</simpleChoice>
      <simpleChoice identifier="ChoiceB">Water</simpleChoice>
      <simpleChoice identifier="ChoiceC">Helium</simpleChoice>
    </choiceInteraction>
  </itemBody>
</assessmentItem>"""
parsed21 = qti.parse_quiz_upload("sample21.xml", qti21_xml)
check("QTI 2.1 XML parses stem, options, and correct answer",
      len(parsed21["questions"]) == 1 and parsed21["questions"][0]["answer"] == "B"
      and parsed21["questions"][0]["options"][1]["text"] == "Water")

csv_sample = b"question,A,B,C,answer\nCapital of France?,Berlin,Paris,Rome,B\n"
parsed_csv = qti.parse_quiz_upload("geo.csv", csv_sample)
check("CSV quiz import parses stem, options, and answer",
      len(parsed_csv["questions"]) == 1 and parsed_csv["questions"][0]["answer"] == "B")

with tempfile.TemporaryDirectory() as tmpdir:
    keys = lti.ensure_keys(tmpdir)
    cfg = lti.canvas_developer_key_config("http://127.0.0.1:7410")
    check("LTI Developer Key JSON includes OIDC, target_link_uri, and Deep Linking",
          cfg["oidc_initiation_url"].endswith("/lti/login")
          and cfg["target_link_uri"].endswith("/lti/launch")
          and len(cfg["extensions"][0]["settings"]["placements"]) == 3)
    dl_html = lti.build_deep_linking_response_html(
        "https://canvas.example/deep_link", "dep1", "client1", "demo", "Demo Quiz", "http://127.0.0.1:7410", keys
    )
    check("LTI Deep Linking response form contains signed JWT", 'name="JWT"' in dl_html and "eyJ" in dl_html)
    if keys.get("jwk"):
        signed = lti.sign_jwt_rs256({"sub": "u1", "iss": "https://canvas.example"}, keys)
        lti.verify_jwt_rs256_jwk(signed, keys["jwk"])
        check("RS256 JWT signs and verifies via JWK->PEM", True)
    saved_plat = lti.save_platform(tmpdir, {"name": "Test Canvas", "issuer": "https://c.example", "client_id": "cid-1"})
    check("LTI platform registry saves and looks up by client_id",
          lti.find_platform(tmpdir, client_id="cid-1")["name"] == "Test Canvas")
    lti.delete_platform(tmpdir, saved_plat["id"])
    check("LTI platform registry deletes cleanly", lti.find_platform(tmpdir, client_id="cid-1") is None)

drafts = server.draft_offline_templates(
    demo["questions"][0]["stem"], demo["questions"][0]["options"], demo["questions"][0]["answer"], 2
)
check("Offline template drafts target wrong choices only",
      len(drafts) == 2 and all(d["trap"] != demo["questions"][0]["answer"] for d in drafts))


# ---- 2. Optional live HTTP checks against running server ----

if "--http" in sys.argv:
    base = sys.argv[sys.argv.index("--http") + 1]
    student_base = sys.argv[sys.argv.index("--student") + 1] if "--student" in sys.argv else None

    def req(url, body=None, method=None, expect_redirect=False):
        data = json.dumps(body).encode() if isinstance(body, dict) else (body.encode() if isinstance(body, str) else None)
        headers = {"Content-Type": "application/json"} if isinstance(body, dict) else {}
        r = urllib.request.Request(url, data=data, method=method or ("POST" if data is not None else "GET"), headers=headers)
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None
        opener = urllib.request.build_opener(NoRedirect()) if expect_redirect else urllib.request.build_opener()
        try:
            with opener.open(r, timeout=90) as resp:
                return resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    # Reset demo first
    req(base + "/api/reset?quiz=demo", method="POST")

    # Session & Join Code & QR & Timer
    code, raw, _ = req(base + "/api/session/demo")
    sess = json.loads(raw)
    check("GET /api/session/demo returns 6-char join code", code == 200 and len(sess["code"]) == 6)
    code, raw, _ = req(base + "/api/session/demo", {"addMinutes": 10})
    check("POST /api/session/demo addMinutes starts live timer", code == 200 and json.loads(raw)["timerMinutes"] == 10)
    code, raw, _ = req(base + "/api/session/demo", {"clearTimer": True})
    check("POST /api/session/demo clearTimer clears timer", code == 200 and json.loads(raw)["timerMinutes"] == 0)

    # Starter Curriculum Templates
    code, raw, _ = req(base + "/api/templates")
    tpls = json.loads(raw).get("templates", [])
    check("GET /api/templates lists starter curriculum quizzes", code == 200 and len(tpls) >= 4)
    code, raw, _ = req(base + "/api/templates/clone", {"id": tpls[0]["id"], "targetId": "zz-tpl-check"})
    check("POST /api/templates/clone clones template to quiz library", code == 200 and json.loads(raw)["id"] == "zz-tpl-check")

    # LTI platform registry HTTP API
    code, raw, _ = req(base + "/api/lti/platforms", {"name": "District Canvas", "issuer": "https://d.instructure.com", "client_id": "999"})
    plat_id = json.loads(raw).get("platform", {}).get("id")
    check("POST /api/lti/platforms registers platform", code == 200 and bool(plat_id))
    code, raw, _ = req(base + "/api/lti/platforms")
    check("GET /api/lti/platforms lists registered platform", code == 200 and any(p["id"] == plat_id for p in json.loads(raw)["platforms"]))
    req(base + "/api/lti/platforms", {"action": "delete", "id": plat_id})

    code, raw, _ = req(base + "/api/join?code=" + sess["code"])
    jinfo = json.loads(raw)
    check("GET /api/join resolves join code to quiz", code == 200 and jinfo["quiz"] == "demo" and jinfo["questionCount"] == 5)

    code, svg_raw, hdrs = req(base + "/api/qr.svg?text=" + urllib.parse.quote(base + "/join.html?code=" + sess["code"]))
    check("GET /api/qr.svg returns SVG", code == 200 and "image/svg+xml" in hdrs.get("Content-Type", "") and b"<svg" in svg_raw)

    # Pause / Close enforcement on /api/submit
    req(base + "/api/session/demo", {"status": "paused"})
    code, raw, _ = req(base + "/api/submit", {"quiz": "demo", "student": "PauseCheck", "receipt": "r1",
                                             "answers": {"q1": "B", "q2": "A", "q3": "C", "q4": "D", "q5": "B"}})
    check("Paused quiz blocks new submissions (409)", code == 409)
    req(base + "/api/session/demo", {"status": "open"})

    # QTI Import / Export endpoints
    b64 = base64.b64encode(zip_bytes).decode()
    code, raw, _ = req(base + "/api/import/qti", {"filename": "demo-qti.zip", "contentBase64": b64})
    imp = json.loads(raw) if code == 200 else {}
    check("POST /api/import/qti parses QTI zip", code == 200 and len(imp.get("quiz", {}).get("questions", [])) == 5)

    code, qti_dl, hdrs = req(base + "/api/export/qti?quiz=demo")
    check("GET /api/export/qti downloads zip", code == 200 and qti_dl[:2] == b"PK")

    # Canvas Gradebook CSV
    code, ccsv, _ = req(base + "/api/results.csv?quiz=demo&format=canvas")
    check("Canvas Gradebook CSV includes Canvas headers and Points Possible",
          code == 200 and b"Student,ID,SIS User ID" in ccsv and b"Points Possible" in ccsv)

    # LTI 1.3 endpoints + AGS passback
    code, raw, _ = req(base + "/api/lti/config.json")
    check("GET /api/lti/config.json returns LTI config", code == 200 and "oidc_initiation_url" in json.loads(raw))

    code, raw, _ = req(base + "/.well-known/jwks.json")
    check("GET /.well-known/jwks.json returns keys array", code == 200 and "keys" in json.loads(raw))

    code, _, hdrs = req(base + "/lti/launch?quiz=demo&as_student=1", "name=Canvas%20Alice&message_type=LtiResourceLinkRequest", expect_redirect=True)
    check("POST /lti/launch redirects Canvas student straight to quiz",
          code == 302 and "quiz.html?quiz=demo&student=Canvas%20Alice&lti=1" in (hdrs.get("Location") or ""))

    code, raw, _ = req(base + "/lti/launch", "message_type=LtiDeepLinkingRequest&return_url=/canvas.html")
    check("POST /lti/launch DeepLinking renders quiz picker", code == 200 and b"Attach Quiz to Canvas Assignment" in raw)

    # Submit once and test AGS passback + item analysis
    code, raw, _ = req(base + "/api/submit", {"quiz": "demo", "student": "Canvas Alice", "receipt": "rcanvas1",
                                             "answers": {"q1": "B", "q2": "A", "q3": "C", "q4": "D", "q5": "B"}})
    check("Student submission succeeds with score feedback", code == 200 and json.loads(raw).get("score") == 5)

    code, raw, _ = req(base + "/api/summary?quiz=demo")
    sum_data = json.loads(raw)
    check("Summary includes question item analysis", len(sum_data.get("questions", [])) == 5 and sum_data["questions"][0]["correctCount"] == 1)

    code, raw, _ = req(base + "/api/lti/ags-passback", {"quiz": "demo"})
    check("POST /api/lti/ags-passback logs Canvas score and integrity comment",
          code == 200 and json.loads(raw).get("count") == 1)

    # Static pages served cleanly
    for page_path in ("/canvas.html", "/projector.html", "/join.html", "/builder.html", "/teacher.html", "/quiz.html"):
        code, _, _ = req(base + page_path)
        check(f"Page {page_path} returns 200", code == 200)

    # Student-only listener isolation check
    if student_base:
        for blocked in ("/canvas.html", "/projector.html", "/api/lti/config.json", "/api/export/qti?quiz=demo", "/api/session/demo"):
            code, _, _ = req(student_base + blocked)
            check(f"Student listener blocks {blocked} (403)", code == 403)
        code, _, _ = req(student_base + "/join.html")
        check("Student listener allows /join.html (200)", code == 200)
        code, _, _ = req(student_base + "/api/join?code=" + sess["code"])
        check("Student listener allows /api/join (200)", code == 200)

    req(base + "/api/reset?quiz=demo", method="POST")

print("\n%s" % ("ALL PASS" if not fails else f"{fails} FAILED"))
sys.exit(1 if fails else 0)
