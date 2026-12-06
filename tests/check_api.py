#!/usr/bin/env python3
"""End-to-end check of a running CopyTrap server.  python3 tests/check_api.py [base] [--ai]

Uses its own quiz tally (resets the demo quiz first and again at the end).
"""
import json
import sys
import urllib.request

BASE = next((a for a in sys.argv[1:] if a.startswith("http")), "http://127.0.0.1:7410")
fails = 0


def call(path, body=None, method=None, timeout=10):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method or ("POST" if data else "GET"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, {}


def check(name, ok, extra=""):
    global fails
    if not ok:
        fails += 1
    print(("PASS " if ok else "FAIL ") + name + (("  " + str(extra)) if extra and not ok else ""))


def ev(student, type_, q=None, chars=0, detail=""):
    return call("/api/events", {"quiz": "demo", "student": student, "type": type_, "q": q,
                                "chars": chars, "detail": detail})[0]


call("/api/reset?quiz=demo", method="POST")

code, quiz = call("/api/quiz/demo?student=Maya")
raw = json.dumps(quiz)
check("quiz loads with 5 questions", code == 200 and len(quiz["questions"]) == 5)
check("answer key and trap keys are not sent to the student", '"answer"' not in raw and '"trap"' not in raw, raw[:200])
check("every question carries one decoy", all(q["decoy"] for q in quiz["questions"]))
_, again = call("/api/quiz/demo?student=Maya")
check("same student always gets the same decoys", again == quiz)
seen = set()
for i in range(12):
    _, other = call(f"/api/quiz/demo?student=Student{i}")
    seen.add(other["questions"][0]["decoy"])
check("different students can get different decoys", len(seen) == 2, seen)

# Work out Maya's trap answer for q1 from the quiz file.
full = json.load(open(__file__.rsplit("/tests/", 1)[0] + "/quizzes/demo.json"))
q1 = full["questions"][0]
maya_decoy = quiz["questions"][0]["decoy"]
trap = next(d["trap"] for d in q1["decoys"] if d["text"] == maya_decoy)
other_wrong = next(o["key"] for o in q1["options"] if o["key"] not in (trap, q1["answer"]))

check("copy event accepted", ev("Maya", "copy", "q1", 64) == 200)
ev("Maya", "copy", "q2", 40)
ev("Maya", "blur")
ev("Maya", "answer", "q1", detail=trap)
ev("Sam", "answer", "q1", detail=q1["answer"])
ev("Lee", "answer", "q1", detail=trap)          # picked the same wrong answer, but never copied
ev("Ana", "copy", "q1", 64)
ev("Ana", "answer", "q1", detail=q1["answer"])  # copied, then answered correctly
call("/api/events", {"quiz": "demo", "student": "Kai", "type": "copy", "q": "q1", "qs": ["q1", "q2"], "chars": 300})
ev("Kai", "answer", "q2", detail=next(d["trap"] for d in full["questions"][1]["decoys"]
                                      if d["text"] == call("/api/quiz/demo?student=Kai")[1]["questions"][1]["decoy"]))
check("every question is marked protected or not", all(q["protect"] is True for q in quiz["questions"]))
call("/api/events", {"quiz": "demo", "student": "Noor", "type": "copy", "q": "q1", "qs": [], "chars": 4})
ev("Noor", "answer", "q1", detail=next(d["trap"] for d in q1["decoys"]
                                       if d["text"] == call("/api/quiz/demo?student=Noor")[1]["questions"][0]["decoy"]))
check("unknown event type refused", ev("Maya", "keylog") == 400)
check("unknown quiz refused", call("/api/events", {"quiz": "../etc", "student": "x", "type": "copy"})[0] == 400)
check("path escape refused", call("/..%2fserver.py")[0] == 404)

_, summary = call("/api/summary?quiz=demo")
rows = {s["student"]: s for s in summary["students"]}
m = rows["Maya"]
check("copies and characters are tallied", m["copies"] == 2 and m["chars"] == 104, m["copies"])
check("leaving the tab is tallied", m["blurs"] == 1)
check("copied + chose the decoy's answer = trap hit, high risk", m["trapHits"] == 1 and m["risk"] == "high")
check("correct answer without copying = low risk, scored", rows["Sam"]["risk"] == "low" and rows["Sam"]["score"] == 1)
check("same wrong answer WITHOUT a copy is not a trap hit", rows["Lee"]["trapHits"] == 0 and rows["Lee"]["risk"] == "low")
check("copy alone = watch, not high", rows["Ana"]["risk"] == "watch" and rows["Ana"]["trapHits"] == 0)
check("one copy over two questions counts once, and both questions count as copied",
      rows["Kai"]["copies"] == 1 and rows["Kai"]["chars"] == 300 and rows["Kai"]["trapHits"] == 1, rows["Kai"]["copies"])
check("copying only answer choices can never become a trap hit",
      rows["Noor"]["copies"] == 1 and rows["Noor"]["trapHits"] == 0 and rows["Noor"]["risk"] == "watch")
check("highest risk listed first", summary["students"][0]["risk"] == "high")

# Changing the answer away from the trap clears the hit.
ev("Maya", "answer", "q1", detail=other_wrong)
_, summary = call("/api/summary?quiz=demo")
check("trap hit follows the final answer", {s["student"]: s for s in summary["students"]}["Maya"]["trapHits"] == 0)

# ---- quiz builder: full quiz, save, validation ----
def call_from(origin, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/json", "Origin": origin})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def save(**change):
    quiz = {"id": NEW, "title": "Check quiz", "notice": True, "questions": [
        {"id": "q1", "stem": "Which planet is closest to the sun?", "answer": "B",
         "options": [{"key": "A", "text": "Venus"}, {"key": "B", "text": "Mercury"}, {"key": "C", "text": "Mars"}],
         "decoys": [{"text": "Which planet is known as the red planet?", "trap": "C"}]}]}
    quiz.update(change)
    return call("/api/quizzes", quiz)


def with_q(**change):
    q = dict(id="q1", stem="Which planet is closest to the sun?", answer="B",
             options=[{"key": "A", "text": "Venus"}, {"key": "B", "text": "Mercury"}], decoys=[])
    q.update(change)
    return save(questions=[q])[0]


import os
NEW = "zz-check-%d" % os.getpid()
new_file = os.path.join(os.environ.get("COPYTRAP_QUIZZES") or __file__.rsplit("/tests/", 1)[0] + "/quizzes", NEW + ".json")
code, fullq = call("/api/quiz-full/demo")
check("builder gets the whole demo quiz, marked read-only",
      code == 200 and fullq["readOnly"] and fullq["quiz"]["questions"][0]["answer"] == "B")
check("another website cannot read the answer key", call_from("https://evil.example", "/api/quiz-full/demo") == 403)
check("another website cannot save a quiz", call_from("https://evil.example", "/api/quizzes", {"id": NEW}) == 403)
check("the demo quiz cannot be overwritten", save(id="demo")[0] == 409)
check("quiz ID with a path in it refused", save(id="../x")[0] == 400)
check("quiz with no title refused", save(title="  ")[0] == 400)
check("question with no correct answer refused", with_q(answer="Z") == 400)
check("look-alike that leads to the RIGHT answer refused", with_q(decoys=[{"text": "Another question?", "trap": "B"}]) == 400)
check("look-alike identical to the real question refused",
      with_q(decoys=[{"text": "which planet is closest to the Sun", "trap": "A"}]) == 400)
check("two choices with the same letter refused",
      with_q(options=[{"key": "A", "text": "x"}, {"key": "A", "text": "y"}], answer="A") == 400)
code, saved = save(isNew=True, junk="dropped")
check("a good quiz saves", code == 200 and saved.get("questions") == 1, saved)
check("saving as new over an existing quiz refused", save(isNew=True)[0] == 409)
code, mine = call(f"/api/quiz/{NEW}?student=Maya")
check("saved quiz is served to students at once, with its look-alike and no key",
      code == 200 and mine["questions"][0]["decoy"] == "Which planet is known as the red planet?"
      and '"answer"' not in json.dumps(mine))
check("only known fields are written to the quiz file", "junk" not in json.load(open(new_file)))
check("saved quiz is listed", any(q["id"] == NEW for q in call("/api/quizzes")[1]["quizzes"]))
check("an edit replaces the saved quiz", save(title="Check quiz 2")[0] == 200
      and call(f"/api/quiz-full/{NEW}")[1]["quiz"]["title"] == "Check quiz 2")
call("/api/events", {"quiz": NEW, "student": "Maya", "type": "copy", "q": "q1", "qs": ["q1"], "chars": 30})
call("/api/events", {"quiz": NEW, "student": "Maya", "type": "answer", "q": "q1", "detail": "C"})
_, s2 = call(f"/api/summary?quiz={NEW}")
check("trap hits work on a builder-made quiz", s2["students"][0]["trapHits"] == 1)
check("builder is told the quiz already has recorded activity", call(f"/api/quiz-full/{NEW}")[1]["recorded"] == 2)
call(f"/api/reset?quiz={NEW}", method="POST")
os.remove(new_file)

if "--ai" in sys.argv:
    opts = "\n".join(f"{o['key']}) {o['text']}" for o in q1["options"])
    for d in q1["decoys"]:
        _, a = call("/api/ask", {"text": d["text"] + "\n" + opts}, timeout=90)
        check(f"AI ({a.get('engine')}) given a decoy answers the trap {d['trap']}",
              a.get("answer", "").lstrip("*( ").upper().startswith(d["trap"]), a)
    _, a = call("/api/ask", {"text": q1["stem"] + "\n" + opts}, timeout=90)
    check("AI given the REAL question answers correctly",
          a.get("answer", "").lstrip("*( ").upper().startswith(q1["answer"]), a)

call("/api/reset?quiz=demo", method="POST")
print("\n%s" % ("ALL PASS" if not fails else f"{fails} FAILED"))
sys.exit(1 if fails else 0)
