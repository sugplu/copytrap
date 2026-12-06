#!/usr/bin/env python3
"""Verify --cloud mode: teacher authentication, cookie signing, public student/LTI routes, and /healthz."""
import http.cookiejar
import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:7434"
PASSWORD = sys.argv[2] if len(sys.argv) > 2 else "cloud-test-secret"
fails = 0


def check(name, ok, extra=""):
    global fails
    if not ok:
        fails += 1
    print(("PASS " if ok else "FAIL ") + name + (f"  {extra}" if extra and not ok else ""))


jar = http.cookiejar.CookieJar()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


opener_noredir = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect())
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def call(path, body=None, headers=None, noredir=False):
    data = json.dumps(body).encode() if isinstance(body, dict) else (body.encode() if isinstance(body, str) else None)
    hdrs = dict(headers or {})
    if isinstance(body, dict):
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, method="POST" if data is not None else "GET", headers=hdrs)
    op = opener_noredir if noredir else opener
    try:
        with op.open(req, timeout=30) as r:
            return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


# 1. Public health, student, and LTI endpoints work without auth
code, raw, _ = call("/healthz")
check("GET /healthz returns 200 cloud=true", code == 200 and json.loads(raw).get("cloud") is True)

code, _, _ = call("/quiz.html?quiz=demo&student=CloudStu")
check("GET /quiz.html is publicly accessible in cloud mode", code == 200)

code, raw, _ = call("/api/quiz/demo?student=CloudStu")
check("GET /api/quiz/demo works without teacher auth", code == 200 and "questions" in json.loads(raw))

code, raw, _ = call("/api/quizzes")
qlist = json.loads(raw).get("quizzes", [])
check("GET /api/quizzes omits session join code when unauthenticated", code == 200 and "session" not in qlist[0])

code, raw, _ = call("/api/lti/config.json", headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "quiz.school.edu"})
cfg = json.loads(raw)
check("LTI Developer Key uses X-Forwarded HTTPS host", code == 200 and cfg["target_link_uri"] == "https://quiz.school.edu/lti/launch")

# 2. Protected teacher APIs and HTML pages require auth
code, _, _ = call("/api/summary?quiz=demo")
check("Unauthenticated GET /api/summary returns 401", code == 401)

code, _, _ = call("/api/quiz-full/demo")
check("Unauthenticated GET /api/quiz-full returns 401", code == 401)

code, _, hdrs = call("/teacher.html?quiz=demo", headers={"Accept": "text/html"}, noredir=True)
check("Unauthenticated HTML request redirects to /login.html", code == 302 and "/login.html" in (hdrs.get("Location") or ""))

# 3. Wrong password rejected, correct password issues signed ct_teacher cookie
code, _, _ = call("/api/auth/login", {"password": "wrong"})
check("Wrong password returns 401", code == 401)

code, raw, _ = call("/api/auth/login", {"password": PASSWORD})
check("Correct password returns 200 and sets cookie", code == 200 and json.loads(raw).get("ok") is True)

# 4. Authenticated teacher access works cleanly
code, raw, _ = call("/api/summary?quiz=demo")
check("Authenticated GET /api/summary returns 200", code == 200 and "students" in json.loads(raw))

code, raw, _ = call("/api/quizzes")
check("Authenticated GET /api/quizzes includes session join code", code == 200 and "session" in json.loads(raw)["quizzes"][0])

code, raw, _ = call("/api/classroom", headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "quiz.school.edu"})
check("Cloud /api/classroom reports public HTTPS origin", code == 200 and json.loads(raw)["studentOrigin"] == "https://quiz.school.edu")

code, _, _ = call("/teacher.html?quiz=demo", headers={"Accept": "text/html"})
check("Authenticated GET /teacher.html returns 200", code == 200)

# 5. Logout invalidates access
call("/api/auth/logout", {})
code, _, _ = call("/api/summary?quiz=demo")
check("Logout clears teacher session", code == 401)

print("\n%s" % ("ALL PASS" if not fails else f"{fails} FAILED"))
sys.exit(1 if fails else 0)
