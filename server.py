#!/usr/bin/env python3
"""CopyTrap server: serves the quiz pages and keeps the copy tally.

Python standard library only.  Run:  python3 server.py   (http://127.0.0.1:7410)

What it does
- GET  /api/quiz/<id>?student=NAME   quiz for one student (no answer key; one decoy per question)
- POST /api/events                   one tally event from the quiz page
- GET  /api/summary?quiz=<id>        the teacher's view: per-student totals + event list
- POST /api/ask                      demo "Ask AI" box (real local AI if it is running, else simulated)
- POST /api/decoys/generate          draft decoys for a question with the local AI (teacher reviews them)
- POST /api/reset?quiz=<id>          clear the tally for one quiz
- GET  /api/quiz-full/<id>           the whole quiz file, answer key included (quiz builder, same origin only)
- POST /api/quizzes                  save a quiz from the quiz builder (checked first; "demo" is read-only)
"""
import argparse
import base64
import csv
from http.cookies import SimpleCookie
import hashlib
import hmac
import html as html_lib
import io
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlencode, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    import lti
except ImportError:
    lti = None
try:
    import qr
except ImportError:
    qr = None
try:
    import qti
except ImportError:
    qti = None

WEB = os.path.join(HERE, "web")
WEB_REAL = os.path.realpath(WEB)
QUIZZES = os.environ.get("COPYTRAP_QUIZZES") or os.path.join(HERE, "quizzes")
TEMPLATES = os.path.join(HERE, "templates")
DATA = os.environ.get("COPYTRAP_DATA") or os.path.expanduser(
    "~/Library/Application Support/CopyTrap" if sys.platform == "darwin" else "~/.copytrap")
PORT = int(os.environ.get("PORT") or os.environ.get("COPYTRAP_PORT", "7410"))
HOST = os.environ.get("COPYTRAP_HOST", "127.0.0.1")
AI_URL = os.environ.get("COPYTRAP_AI", "http://127.0.0.1:11434/v1/chat/completions")   # Ollama's default
AI_KEY = os.environ.get("COPYTRAP_AI_KEY", "")
AI_MODEL = os.environ.get("COPYTRAP_AI_MODEL", "llama3.2")
EVENT_TYPES = {"copy", "paste", "blur", "focus", "answer", "submit", "open"}
MAX_BODY = 64 * 1024
MAX_QUIZ_BODY = 512 * 1024
MAX_IMPORT_BODY = 4 * 1024 * 1024
READ_ONLY_QUIZZES = {"demo"}  # the demo and the checks depend on it
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

_lock = threading.RLock()
_events = {}    # quiz id -> list of events
_sessions = None
_ags_log = []   # simulated LTI AGS grade passback entries


# Short-lived, single-use contexts for this single-process server.
_lti_contexts = {}


def remember_lti(kind, value):
    now = time.monotonic()
    with _lock:
        for key, (expires, _) in list(_lti_contexts.items()):
            if expires <= now:
                del _lti_contexts[key]
        if len(_lti_contexts) >= 4096:
            raise ValueError("Too many pending Canvas launches. Try again shortly.")
        key = secrets.token_urlsafe(32)
        _lti_contexts[(kind, key)] = (now + 300, value)
        return key


def consume_lti(kind, key):
    with _lock:
        expires, value = _lti_contexts.pop((kind, key), (0, None))
    if expires <= time.monotonic():
        raise ValueError("Canvas launch expired. Reopen the assignment.")
    return value


def _data_secret(name, fallback_gen):
    os.makedirs(DATA, exist_ok=True)
    path = os.path.join(DATA, name)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            val = f.read().strip()
            if val:
                return val
    val = fallback_gen()
    with open(path, "w", encoding="utf-8") as f:
        f.write(val)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return val


def teacher_password():
    env_pw = os.environ.get("COPYTRAP_TEACHER_PASSWORD", "").strip()
    if env_pw:
        return env_pw
    return _data_secret(".teacher_pass", lambda: secrets.token_urlsafe(12))


def _cookie_secret():
    return _data_secret(".session_secret", lambda: secrets.token_hex(32)).encode("utf-8")


def sign_teacher_cookie(ttl=86400):
    exp = str(int(time.time()) + ttl)
    sig = hmac.new(_cookie_secret(), exp.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def verify_teacher_cookie(cookie_header):
    if not cookie_header:
        return False
    for part in cookie_header.split(";"):
        name, _, val = part.strip().partition("=")
        if name == "ct_teacher" and "." in val:
            exp_s, _, sig = val.partition(".")
            try:
                if int(exp_s) < int(time.time()):
                    return False
            except ValueError:
                return False
            expected = hmac.new(_cookie_secret(), exp_s.encode("ascii"), hashlib.sha256).hexdigest()
            return hmac.compare_digest(sig, expected)
    return False


# ---------- quizzes ----------

_cache = {}  # path -> (time read, value); keeps a slow disk (a network share) out of every request
CACHE_SECONDS = float(os.environ.get("COPYTRAP_CACHE", "5"))


def cached(path, reader):
    hit = _cache.get(path)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    try:
        value = reader(path)
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        value = None
    _cache[path] = (time.time(), value)
    return value


def read_json_file(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def quiz_ids():
    names = cached(QUIZZES, os.listdir) or []
    return sorted(n[:-5] for n in names if n.endswith(".json"))


def load_quiz(qid):
    if not re.fullmatch(ID_RE, qid or ""):
        return None
    return cached(os.path.join(QUIZZES, qid + ".json"), read_json_file)


ID_RE = r"[A-Za-z0-9_-]{1,64}"


def clean_quiz(body):
    """Check a quiz from the builder. -> (quiz, None) or (None, "what is wrong").

    Only known fields are kept, so nothing unexpected is written to the quiz file.
    """
    def text(v, limit):
        return re.sub(r"\s+", " ", v).strip()[:limit] if isinstance(v, str) else ""

    qid = body.get("id")
    if not isinstance(qid, str) or not re.fullmatch(ID_RE, qid):
        return None, "Quiz ID: use letters, numbers, - and _ only (up to 64)."
    title = text(body.get("title"), 200)
    if not title:
        return None, "Give the quiz a title."
    questions = body.get("questions")
    if not isinstance(questions, list) or not 1 <= len(questions) <= 200:
        return None, "A quiz needs between 1 and 200 questions."
    out, seen = [], set()
    for n, q in enumerate(questions, 1):
        where = f"Question {n}: "
        if not isinstance(q, dict):
            return None, where + "not a question."
        k = q.get("id")
        if not isinstance(k, str) or not re.fullmatch(ID_RE, k) or k in seen:
            return None, where + "needs its own ID (letters, numbers, - and _)."
        seen.add(k)
        stem = text(q.get("stem"), 2000)
        if not stem:
            return None, where + "the question text is empty."
        options, keys = [], set()
        raw = q.get("options")
        if not isinstance(raw, list) or not 2 <= len(raw) <= 8:
            return None, where + "needs 2 to 8 answer choices."
        for o in raw:
            key = o.get("key") if isinstance(o, dict) else None
            if not isinstance(key, str) or not re.fullmatch(r"[A-H]", key) or key in keys:
                return None, where + "answer choices need letters A to H, each used once."
            t = text(o.get("text"), 500)
            if not t:
                return None, where + f"choice {key} is empty."
            keys.add(key)
            options.append({"key": key, "text": t})
        if q.get("answer") not in keys:
            return None, where + "mark which choice is correct."
        decoys, raw = [], q.get("decoys") or []
        if not isinstance(raw, list) or len(raw) > 6:
            return None, where + "at most 6 AI traps."
        for d in raw:
            t = text(d.get("text"), 2000) if isinstance(d, dict) else ""
            if not t:
                return None, where + "an AI trap is empty."
            if d.get("trap") not in keys or d.get("trap") == q["answer"]:
                return None, where + "each AI trap must lead to one of the WRONG choices."
            if norm(t) == norm(stem):
                return None, where + "an AI trap is the same as the real question."
            decoys.append({"text": t, "trap": d["trap"]})
        item = {"id": k, "stem": stem, "options": options, "answer": q["answer"], "decoys": decoys}
        if q.get("protect") is False:
            item["protect"] = False
        out.append(item)
    result = {"id": qid, "title": title, "notice": body.get("notice") is not False, "questions": out}
    if body.get("shuffleQuestions") is True:
        result["shuffleQuestions"] = True
    if body.get("shuffleOptions") is True:
        result["shuffleOptions"] = True
    if body.get("showScore") is False:
        result["showScore"] = False
    try:
        tl = int(body.get("timeLimitMinutes") or 0)
        if 1 <= tl <= 240:
            result["timeLimitMinutes"] = tl
    except (TypeError, ValueError):
        pass
    if body.get("requireRoster") is True:
        result["requireRoster"] = True
    raw_roster = body.get("roster")
    if isinstance(raw_roster, list):
        cleaned_roster = [text(r, 80) for r in raw_roster if text(r, 80)][:500]
        if cleaned_roster:
            result["roster"] = cleaned_roster
    return result, None


def save_quiz(quiz):
    os.makedirs(QUIZZES, exist_ok=True)
    path = os.path.join(QUIZZES, quiz["id"] + ".json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(quiz, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)
    _cache.pop(path, None)
    _cache.pop(QUIZZES, None)


def pick_decoy(question, quiz_id, student):
    """Each student gets one of the question's decoys, always the same one.

    Different students can get different decoys (and so different trap answers),
    which makes a trap answer much harder to explain as a lucky guess.
    """
    decoys = question.get("decoys") or []
    if not decoys or question.get("protect") is False:
        return None
    seed = hashlib.sha256(f"{quiz_id}|{question['id']}|{student}".encode()).digest()
    return decoys[seed[0] % len(decoys)]


def student_quiz(quiz, student):
    out = {
        "id": quiz["id"],
        "title": quiz.get("title", ""),
        "notice": quiz.get("notice", True),
        "shuffleQuestions": bool(quiz.get("shuffleQuestions")),
        "shuffleOptions": bool(quiz.get("shuffleOptions")),
        "showScore": quiz.get("showScore") is not False,
        "timeLimitMinutes": int(quiz.get("timeLimitMinutes") or 0),
        "questions": [],
    }
    for q in quiz["questions"]:
        d = pick_decoy(q, quiz["id"], student)
        out["questions"].append({
            "id": q["id"], "stem": q["stem"], "options": q["options"],
            "protect": q.get("protect") is not False,
            "decoy": d["text"] if d else None,
        })
    return out


# ---------- classroom sessions ----------

def _sessions_path():
    return os.path.join(DATA, "sessions.json")


def _load_sessions():
    global _sessions
    if _sessions is not None:
        return _sessions
    try:
        with open(_sessions_path(), encoding="utf-8") as f:
            data = json.load(f)
            _sessions = data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError):
        _sessions = {}
    return _sessions


def _save_sessions():
    os.makedirs(DATA, exist_ok=True)
    path = _sessions_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_sessions or {}, f, indent=2)
    os.replace(tmp, path)


def _new_join_code(existing_codes):
    for _ in range(40):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
        if code not in existing_codes:
            return code
    return secrets.token_hex(3).upper()


def get_session(qid, create=True):
    with _lock:
        sessions = _load_sessions()
        sess = sessions.get(qid)
        if not sess and create:
            quiz = load_quiz(qid)
            used = {s.get("code") for s in sessions.values() if isinstance(s, dict)}
            sess = {
                "quiz": qid,
                "code": _new_join_code(used),
                "status": "open",
                "timerMinutes": int((quiz or {}).get("timeLimitMinutes") or 0),
                "startedAt": None,
                "updatedAt": time.time(),
            }
            sessions[qid] = sess
            _save_sessions()
        return dict(sess) if sess else None


def session_public_state(qid):
    sess = get_session(qid, create=True)
    remaining = None
    if sess.get("status") == "open" and sess.get("timerMinutes") and sess.get("startedAt"):
        end_at = sess["startedAt"] + sess["timerMinutes"] * 60
        remaining = max(0, int(end_at - time.time()))
    return {
        "quiz": qid,
        "code": sess["code"],
        "status": sess["status"],
        "timerMinutes": sess.get("timerMinutes") or 0,
        "startedAt": sess.get("startedAt"),
        "remainingSeconds": remaining,
        "serverTime": time.time(),
    }


def update_session(qid, patch):
    with _lock:
        sessions = _load_sessions()
        sess = get_session(qid, create=True)
        if patch.get("rotateCode"):
            used = {s.get("code") for k, s in sessions.items() if k != qid and isinstance(s, dict)}
            sess["code"] = _new_join_code(used)
        status = patch.get("status")
        if status in ("open", "paused", "closed"):
            sess["status"] = status
            if status == "open" and sess.get("timerMinutes") and not sess.get("startedAt"):
                sess["startedAt"] = time.time()
        if "timerMinutes" in patch:
            try:
                tm = max(0, min(int(patch["timerMinutes"] or 0), 240))
                sess["timerMinutes"] = tm
                sess["startedAt"] = time.time() if (tm > 0 and sess["status"] == "open") else None
            except (TypeError, ValueError):
                pass
        if patch.get("addMinutes"):
            try:
                delta = max(1, min(int(patch["addMinutes"]), 60))
                if not sess.get("timerMinutes") or not sess.get("startedAt"):
                    sess["timerMinutes"] = delta
                    sess["startedAt"] = time.time()
                else:
                    sess["timerMinutes"] = min(240, int(sess["timerMinutes"]) + delta)
            except (TypeError, ValueError):
                pass
        if patch.get("clearTimer"):
            sess["timerMinutes"] = 0
            sess["startedAt"] = None
        if patch.get("startTimer") and sess.get("timerMinutes"):
            sess["startedAt"] = time.time()
        sess["updatedAt"] = time.time()
        sessions[qid] = sess
        _save_sessions()
    return session_public_state(qid)


def find_session_by_code(code):
    norm_code = re.sub(r"[^A-Z0-9]", "", (code or "").upper())
    if not norm_code:
        return None
    with _lock:
        for qid in quiz_ids():
            sess = get_session(qid, create=True)
            if sess["code"] == norm_code:
                return qid, sess
    return None


def check_roster(quiz, student):
    if not quiz.get("requireRoster"):
        return True
    roster = quiz.get("roster") or []
    if not roster:
        return True
    target = norm(student)
    return any(norm(r) == target for r in roster)


# ---------- tally ----------

def events_path(qid):
    return os.path.join(DATA, f"events-{qid}.jsonl")


def load_events(qid):
    if qid in _events:
        return _events[qid]
    rows = []
    try:
        with open(events_path(qid), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
    except FileNotFoundError:
        pass
    _events[qid] = rows
    return rows


def add_event(qid, ev):
    with _lock:
        rows = load_events(qid)
        os.makedirs(DATA, exist_ok=True)
        with open(events_path(qid), "a", encoding="utf-8") as f:
            f.write(json.dumps(ev) + "\n")
        rows.append(ev)


def reset(qid):
    with _lock:
        _events[qid] = []
        try:
            os.remove(events_path(qid))
        except FileNotFoundError:
            pass


def summarize(quiz):
    qid = quiz["id"]
    by_q = {q["id"]: q for q in quiz["questions"]}
    with _lock:
        rows = list(load_events(qid))
    students = {}
    for ev in rows:
        name = ev["student"]
        s = students.setdefault(name, {
            "student": name, "copies": 0, "chars": 0, "blurs": 0, "pastes": 0,
            "answers": {}, "copied": set(), "events": [], "firstSeen": ev["ts"],
            "lastSeen": 0, "submitted": False,
        })
        s["firstSeen"] = min(s["firstSeen"], ev["ts"])
        s["lastSeen"] = max(s["lastSeen"], ev["ts"])
        t = ev["type"]
        row = {"ts": ev["ts"], "type": t, "q": ev.get("q"), "chars": ev.get("chars", 0),
               "detail": ev.get("detail", ""), "trap": False}
        if t == "copy":
            s["copies"] += 1
            s["chars"] += ev.get("chars", 0)
            # one copy gesture is one event; it may cover several questions (qs)
            # qs = the questions whose decoy really reached the clipboard. Only those can
            # become a trap hit. (Older clients send no qs: fall back to q.)
            qs = ev.get("qs")
            if not isinstance(qs, list):
                qs = [ev["q"]] if ev.get("q") else []
            for k in qs:
                s["copied"].add(k)
        elif t == "blur":
            s["blurs"] += 1
        elif t == "paste":
            s["pastes"] += 1
        elif t == "submit":
            s["submitted"] = True
            if "answers" in ev:
                s["final"] = ev["answers"]
        elif t == "answer" and ev.get("q") in by_q:
            q = by_q[ev["q"]]
            d = pick_decoy(q, qid, name)
            # A trap hit = the student picked the answer that only the decoy
            # question leads to, on a question they copied.
            row["trap"] = bool(d and ev.get("detail") == d["trap"] and ev["q"] in s["copied"])
            s["answers"][ev["q"]] = {"choice": ev.get("detail"), "trap": row["trap"]}
        s["events"].append(row)

    q_stats = {
        q["id"]: {
            "id": q["id"],
            "stem": q["stem"],
            "answer": q["answer"],
            "protect": q.get("protect") is not False,
            "totalAnswered": 0,
            "correctCount": 0,
            "copyCount": 0,
            "trapHits": 0,
            "decoyHits": {d["trap"]: 0 for d in (q.get("decoys") or [])},
            "decoys": [{"text": d["text"], "trap": d["trap"]} for d in (q.get("decoys") or [])],
        }
        for q in quiz["questions"]
    }

    out = []
    for s in students.values():
        if "final" in s:
            s["answers"] = {}
            for k, choice in s["final"].items():
                if k in by_q:
                    decoy = pick_decoy(by_q[k], qid, s["student"])
                    hit = bool(k in s["copied"] and decoy and choice == decoy["trap"])
                    s["answers"][k] = {"choice": choice, "trap": hit}

        answers_detail = {}
        for k, a in s["answers"].items():
            correct = a["choice"] == by_q[k]["answer"]
            copied = k in s["copied"]
            answers_detail[k] = {
                "choice": a["choice"],
                "correct": correct,
                "copied": copied,
                "trap": a["trap"],
            }
            if k in q_stats:
                q_stats[k]["totalAnswered"] += 1
                if correct:
                    q_stats[k]["correctCount"] += 1
                if a["trap"]:
                    q_stats[k]["trapHits"] += 1
                    q_stats[k]["decoyHits"][a["choice"]] = q_stats[k]["decoyHits"].get(a["choice"], 0) + 1
        for k in s["copied"]:
            if k in q_stats:
                q_stats[k]["copyCount"] += 1

        score = sum(1 for k, a in s["answers"].items() if a["choice"] == by_q[k]["answer"])
        traps = sum(1 for a in s["answers"].values() if a["trap"])
        if traps >= 1 or s["copies"] >= 5:
            risk = "high"
        elif s["copies"] >= 1 or s["blurs"] >= 4 or s["pastes"] >= 1:
            risk = "watch"
        else:
            risk = "low"
        out.append({
            "student": s["student"], "copies": s["copies"], "chars": s["chars"],
            "blurs": s["blurs"], "pastes": s["pastes"], "answered": len(s["answers"]),
            "score": score, "total": len(quiz["questions"]), "trapHits": traps,
            "risk": risk, "submitted": s["submitted"], "lastSeen": s["lastSeen"],
            "elapsedSeconds": max(0, int(s["lastSeen"] - s["firstSeen"])),
            "answersDetail": answers_detail,
            "events": s["events"][-200:],
        })
    order = {"high": 0, "watch": 1, "low": 2}
    out.sort(key=lambda r: (order[r["risk"]], -r["copies"], r["student"].lower()))
    return {
        "quiz": qid,
        "title": quiz.get("title", ""),
        "questions": [q_stats[q["id"]] for q in quiz["questions"]],
        "session": session_public_state(qid),
        "students": out,
    }


# ---------- "Ask AI" (demo) and decoy drafting ----------

def norm(text):
    # Keep operators so look-alikes like "17 // 5" vs "17 % 5" stay distinct.
    return re.sub(r"[^a-z0-9%/*+\-=<>^]+", " ", (text or "").lower()).strip()


def match_pasted(text):
    """Which known question (real or decoy) is this pasted text? -> (kind, question, decoy)."""
    n = norm(text)
    best = ("none", None, None)
    for qid in quiz_ids():
        quiz = load_quiz(qid)
        if not quiz:
            continue
        for q in quiz["questions"]:
            for d in q.get("decoys") or []:
                if norm(d["text"]) and norm(d["text"]) in n:
                    return ("decoy", q, d)
            if norm(q["stem"]) in n:
                best = ("real", q, None)
    return best


def ask_local_ai(prompt, system, max_tokens=200, timeout=25):
    body = json.dumps({
        "model": AI_MODEL, "temperature": 0, "max_tokens": max_tokens,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
    }).encode()
    headers = {"Content-Type": "application/json"}
    if AI_KEY:
        headers["Authorization"] = f"Bearer {AI_KEY}"
    req = urllib.request.Request(AI_URL, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    return (data["choices"][0]["message"].get("content") or "").strip()


def ask(text):
    kind, q, d = match_pasted(text)
    try:
        answer = ask_local_ai(
            text, "You are a homework helper. Answer the multiple-choice question. "
                  "Give the letter and the option text, then one short sentence why.")
        if answer:
            return {"answer": answer, "engine": "local-ai", "matched": kind}
    except Exception:
        pass
    if kind == "decoy":
        opt = next(o for o in q["options"] if o["key"] == d["trap"])
        answer = f"{opt['key']}) {opt['text']}"
    elif kind == "real":
        opt = next(o for o in q["options"] if o["key"] == q["answer"])
        answer = f"{opt['key']}) {opt['text']}"
    else:
        answer = "I'm not sure. Paste the full question with its answer choices."
    return {"answer": answer, "engine": "simulated", "matched": kind}


def generate_decoys(stem, options, answer, count=2):
    """Ask the local AI for look-alike questions whose right answer is a WRONG option here.

    Drafts only: the teacher reads and approves them before a quiz uses them.
    """
    wrong = [o for o in options if o["key"] != answer][:count]
    opts = "\n".join(f"{o['key']}) {o['text']}" for o in options)
    out = []
    for o in wrong:
        prompt = (
            f"Original question: {stem}\nChoices:\n{opts}\n\n"
            f"Write ONE new question on the same topic, same style and length, whose single "
            f"correct answer among these same choices is {o['key']}) {o['text']}. "
            f"Reply with the question text only.")
        text = ask_local_ai(prompt, "You write clear, factual quiz questions for a teacher.", 120)
        text = text.strip().strip('"').split("\n")[0].strip()
        if text:
            out.append({"text": text, "trap": o["key"]})
    return out


def draft_offline_templates(stem, options, answer, count=2):
    """Generate editable draft look-alike templates when no LLM is connected.

    Always returned as unapproved drafts so the teacher writes/verifies the factual clue.
    """
    wrong = [o for o in options if o["key"] != answer][:count]
    clean_stem = re.sub(r"\s+", " ", (stem or "").strip()).rstrip("?.!")
    out = []
    for o in wrong:
        hint = o["text"].strip()
        if len(hint) > 60:
            hint = hint[:57] + "..."
        draft_text = f"[EDIT CLUE for '{hint}'] Which choice matches that role instead of: {clean_stem}?"
        out.append({"text": draft_text, "trap": o["key"]})
    return out


# ---------- http ----------

TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".json": "application/json", ".svg": "image/svg+xml",
         ".png": "image/png", ".ico": "image/x-icon", ".zip": "application/zip"}


def csv_safe_cell(val):
    s = str(val)
    if s.lstrip().startswith(("=", "+", "-", "@")) or s[:1] in ("\t", "\r", "\n"):
        return "'" + s
    return s


class Handler(BaseHTTPRequestHandler):
    server_version = "CopyTrap/0.2"

    def log_message(self, fmt, *args):
        if os.environ.get("COPYTRAP_LOG"):
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        # The Canvas extension posts from another origin; the tally holds no secrets a page could read back
        # except the summary, which stays same-origin (no CORS header there).
        if self.path.startswith(("/api/events", "/api/quiz/", "/api/lookup", "/api/quizzes")):
            self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def send_html(self, content, code=200):
        body = content.encode("utf-8") if isinstance(content, str) else content
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def effective_host(self):
        xf_host = (self.headers.get("X-Forwarded-Host") or "").split(",")[0].strip()
        return xf_host or self.headers.get("Host") or f"{HOST}:{PORT}"

    def same_origin(self):
        """True unless another website's page sent this. (Scripts and the checks send no Origin.)"""
        origin = self.headers.get("Origin")
        if origin:
            netloc = urlparse(origin).netloc
            return netloc in (self.headers.get("Host"), self.effective_host())
        return self.headers.get("Sec-Fetch-Site") in (None, "same-origin", "none")

    def base_url(self):
        host = self.effective_host()
        xf_proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        proto = "https" if xf_proto == "https" else "http"
        return f"{proto}://{host}"

    def read_raw(self, limit=MAX_BODY):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if n <= 0 or n > limit:
            return None
        return self.rfile.read(n)

    def read_json(self, limit=MAX_BODY):
        raw = self.read_raw(limit)
        if raw is None:
            return None
        try:
            obj = json.loads(raw)
        except ValueError:
            return None
        return obj if isinstance(obj, dict) else None

    def is_teacher(self):
        if self.server.student_only:
            return False
        if not getattr(self.server, "cloud_mode", False):
            return True
        return verify_teacher_cookie(self.headers.get("Cookie", ""))

    def is_cloud_public(self, path):
        if self.command == "GET":
            return (
                path in ("/healthz", "/login.html", "/privacy.html", "/quiz.html", "/join.html", "/join", "/copytrap.js",
                         "/teacher.css", "/api/join", "/api/quizzes", "/.well-known/jwks.json", "/api/lti/config.json", "/lti/login")
                or path.startswith(("/api/quiz/", "/api/session-status/"))
            )
        return path in ("/api/events", "/api/submit", "/api/auth/login", "/api/auth/logout",
                        "/lti/login", "/lti/launch", "/api/lti/deep-link")

    def allowed(self, path):
        if self.server.student_only:
            if self.command == "GET":
                return (
                    path in ("/", "/quiz.html", "/join.html", "/join", "/copytrap.js")
                    or path.startswith(("/api/quiz/", "/api/session-status/"))
                    or path == "/api/join"
                )
            return path in ("/api/events", "/api/submit")
        if getattr(self.server, "cloud_mode", False):
            if self.is_cloud_public(path):
                return True
            if self.is_teacher():
                return path == "/api/events" or path.startswith("/api/quiz/") or self.same_origin()
            return False
        host = self.headers.get("Host", "").split(":")[0].lower()
        return host in ("127.0.0.1", "localhost") and (
            path == "/api/events" or path.startswith("/api/quiz/") or self.same_origin())

    def deny_unauthorized(self, path):
        if getattr(self.server, "cloud_mode", False) and not self.is_teacher() and not self.is_cloud_public(path):
            accept = self.headers.get("Accept") or ""
            if self.command == "GET" and "text/html" in accept and not path.startswith("/api/"):
                self.send_response(302)
                self.send_header("Location", "/login.html?next=" + quote(self.path))
                self.end_headers()
                return
            return self.send_json({"error": "Teacher sign-in required."}, 401)
        return self.send_json({"error": "Teacher access is available on the host computer."}, 403)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        if not self.allowed(u.path):
            return self.deny_unauthorized(u.path)
        if u.path == "/healthz":
            return self.send_json({"ok": True, "cloud": bool(getattr(self.server, "cloud_mode", False))})
        if u.path == "/join":
            return self.static("/join.html")
        if u.path == "/api/join":
            code = (qs.get("code") or [""])[0]
            hit = find_session_by_code(code)
            if not hit:
                return self.send_json({"error": "No active quiz matches that join code."}, 404)
            qid, _ = hit
            quiz = load_quiz(qid)
            if not quiz:
                return self.send_json({"error": "Quiz not found."}, 404)
            st = session_public_state(qid)
            return self.send_json({
                "quiz": qid,
                "title": quiz.get("title", qid),
                "status": st["status"],
                "requireRoster": bool(quiz.get("requireRoster")),
                "timeLimitMinutes": int(quiz.get("timeLimitMinutes") or 0),
                "questionCount": len(quiz.get("questions") or []),
            })
        if u.path.startswith("/api/session-status/"):
            qid = u.path[len("/api/session-status/"):]
            quiz = load_quiz(qid)
            if not quiz:
                return self.send_json({"error": "no such quiz"}, 404)
            return self.send_json(session_public_state(qid))
        if u.path.startswith("/api/session/"):
            qid = u.path[len("/api/session/"):]
            quiz = load_quiz(qid)
            if not quiz:
                return self.send_json({"error": "no such quiz"}, 404)
            return self.send_json(session_public_state(qid))
        if u.path == "/api/qr.svg":
            if qr is None:
                return self.send_json({"error": "qr module unavailable"}, 503)
            text = (qs.get("text") or [""])[0].strip()
            if not text or len(text) > 250:
                return self.send_json({"error": "invalid text"}, 400)
            svg = qr.to_svg(text).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml")
            self.send_header("Content-Length", str(len(svg)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(svg)
            return
        if u.path.startswith("/api/quiz/"):
            quiz = load_quiz(u.path[len("/api/quiz/"):])
            if not quiz:
                return self.send_json({"error": "no such quiz"}, 404)
            student = (qs.get("student") or [""])[0].strip()[:80] or "Anonymous"
            if not check_roster(quiz, student):
                return self.send_json({"error": "Your name is not on this class roster. Check spelling with your teacher."}, 403)
            return self.send_json(student_quiz(quiz, student))
        if u.path == "/api/classroom":
            origin = self.base_url() if getattr(self.server, "cloud_mode", False) else self.server.student_origin
            return self.send_json({"studentOrigin": origin, "cloud": bool(getattr(self.server, "cloud_mode", False))})
        if u.path == "/api/export/qti":
            if qti is None:
                return self.send_json({"error": "qti module unavailable"}, 503)
            quiz = load_quiz((qs.get("quiz") or [""])[0])
            if not quiz:
                return self.send_json({"error": "no such quiz"}, 404)
            data = qti.export_qti_zip(quiz)
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="{quiz["id"]}-qti.zip"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if u.path == "/api/results.csv":
            quiz = load_quiz((qs.get("quiz") or [""])[0])
            if not quiz:
                return self.send_json({"error": "no such quiz"}, 404)
            fmt = (qs.get("format") or [""])[0].lower()
            output = io.StringIO()
            writer = csv.writer(output)
            summary = summarize(quiz)
            if fmt == "canvas":
                col = f"{quiz.get('title', quiz['id'])} ({quiz['id']})"
                total_pts = len(quiz["questions"])
                writer.writerow(["Student", "ID", "SIS User ID", "SIS Login ID", "Section", col])
                writer.writerow(["Points Possible", "", "", "", "", total_pts])
                for row in summary["students"]:
                    writer.writerow([csv_safe_cell(row["student"]), "", "", "", "", row["score"]])
                filename = f"{quiz['id']}-canvas-gradebook.csv"
            else:
                fields = ["student", "submitted", "answered", "score", "total", "copies", "chars", "trapHits"]
                writer.writerow(fields)
                for row in summary["students"]:
                    row_copy = dict(row)
                    row_copy["student"] = csv_safe_cell(row_copy["student"])
                    writer.writerow([row_copy[field] for field in fields])
                filename = f"{quiz['id']}-results.csv"
            data = output.getvalue().encode("utf-8-sig")
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if u.path == "/api/summary":
            quiz = load_quiz((qs.get("quiz") or [""])[0])
            if not quiz:
                return self.send_json({"error": "no such quiz"}, 404)
            return self.send_json(summarize(quiz))
        if u.path.startswith("/api/quiz-full/"):
            if not self.same_origin():
                return self.send_json({"error": "forbidden"}, 403)
            quiz = load_quiz(u.path[len("/api/quiz-full/"):])
            if not quiz:
                return self.send_json({"error": "no such quiz"}, 404)
            with _lock:
                recorded = len(load_events(quiz["id"]))
            return self.send_json({"quiz": quiz, "recorded": recorded,
                                   "readOnly": quiz["id"] in READ_ONLY_QUIZZES})
        if u.path == "/api/quizzes":
            ids = quiz_ids()
            include_session = self.is_teacher()
            items = []
            for i in ids:
                qz = load_quiz(i) or {}
                item = {
                    "id": i,
                    "title": qz.get("title", i),
                    "questionCount": len(qz.get("questions") or []),
                }
                if include_session:
                    st = session_public_state(i)
                    item["readOnly"] = i in READ_ONLY_QUIZZES
                    item["session"] = {"code": st["code"], "status": st["status"]}
                items.append(item)
            return self.send_json({"quizzes": items})
        if u.path == "/api/templates":
            items = []
            names = cached(TEMPLATES, os.listdir) or []
            for fname in sorted(names):
                if not fname.endswith(".json"):
                    continue
                tpl = cached(os.path.join(TEMPLATES, fname), read_json_file)
                if not tpl:
                    continue
                items.append({
                    "id": tpl.get("id", fname[:-5]),
                    "title": tpl.get("title", fname[:-5]),
                    "subject": tpl.get("subject", "General"),
                    "grade": tpl.get("grade", ""),
                    "questionCount": len(tpl.get("questions") or []),
                })
            return self.send_json({"templates": items})
        if u.path == "/api/lti/platforms":
            return self.send_json({"platforms": lti.load_platforms(DATA) if lti else []})
        if u.path == "/api/lti/config.json":
            if lti is None:
                return self.send_json({"error": "lti module unavailable"}, 503)
            return self.send_json(lti.canvas_developer_key_config(self.base_url()))
        if u.path == "/.well-known/jwks.json":
            keys = lti.ensure_keys(DATA) if lti else {}
            return self.send_json({"keys": [keys["jwk"]] if keys.get("jwk") else []})
        if u.path == "/api/lti/ags-log":
            with _lock:
                return self.send_json({"entries": list(_ags_log[-50:])})
        if u.path == "/lti/login":
            return self.start_lti_login(qs)
        if u.path.startswith("/api/"):
            return self.send_json({"error": "not found"}, 404)
        return self.static("/quiz.html" if self.server.student_only and u.path == "/" else u.path)

    def start_lti_login(self, form):
        issuer = (form.get("iss") or [""])[0]
        client = (form.get("client_id") or [""])[0]
        hint = (form.get("login_hint") or [""])[0]
        platform = lti.find_platform(DATA, issuer, client) if lti and issuer else None
        if not platform or not hint:
            return self.send_json({"error": "Register this Canvas platform before launching."}, 400)
        nonce = secrets.token_urlsafe(32)
        try:
            state = remember_lti("login", (platform, nonce))
        except ValueError as error:
            return self.send_json({"error": str(error)}, 503)
        params = dict(scope="openid", response_type="id_token", response_mode="form_post", prompt="none",
                      client_id=platform["client_id"], redirect_uri=self.base_url() + "/lti/launch",
                      login_hint=hint, state=state, nonce=nonce)
        if form.get("lti_message_hint"):
            params["lti_message_hint"] = form["lti_message_hint"][0]
        self.send_response(302)
        self.send_header("Location", platform["auth_login_url"] + "?" + urlencode(params))
        self.send_header("Set-Cookie", f"ct_lti_{state}=1; HttpOnly; Secure; SameSite=None; Path=/lti/launch; Max-Age=300")
        self.end_headers()

    def do_POST(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        if not self.allowed(u.path):
            return self.deny_unauthorized(u.path)
        if u.path == "/api/auth/login":
            body = self.read_json()
            pw = str((body or {}).get("password") or "")
            if not hmac.compare_digest(pw, teacher_password()):
                return self.send_json({"error": "Incorrect teacher password."}, 401)
            tok = sign_teacher_cookie()
            payload = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            secure = "; Secure" if self.base_url().startswith("https://") else ""
            self.send_header("Set-Cookie", f"ct_teacher={tok}; Path=/; HttpOnly; SameSite=Lax; Max-Age=86400{secure}")
            self.end_headers()
            self.wfile.write(payload)
            return
        if u.path == "/api/auth/logout":
            payload = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Set-Cookie", "ct_teacher=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0")
            self.end_headers()
            self.wfile.write(payload)
            return
        if u.path == "/lti/login":
            if lti is None:
                return self.send_json({"error": "lti module unavailable"}, 503)
            raw = (self.read_raw(MAX_BODY) or b"").decode("utf-8", errors="replace")
            form = parse_qs(raw)
            return self.start_lti_login(form)
        if u.path == "/lti/launch":
            if lti is None:
                return self.send_json({"error": "lti module unavailable"}, 503)
            raw = (self.read_raw(MAX_BODY) or b"").decode("utf-8", errors="replace")
            form = parse_qs(raw)
            id_token = (form.get("id_token") or [""])[0]
            claims = {}
            if id_token:
                try:
                    state = (form.get("state") or [""])[0]
                    cookies = SimpleCookie(self.headers.get("Cookie", ""))
                    if not state or "ct_lti_" + state not in cookies:
                        raise ValueError("Reopen the assignment in this browser.")
                    platform, nonce = consume_lti("login", state)
                    claims = lti.verify_id_token(id_token, platform, nonce)
                except Exception as e:
                    return self.send_html(f"<h2>Invalid LTI id_token</h2><p>{html_lib.escape(str(e))}</p>", 400)
            elif self.server.cloud_mode and not (self.is_teacher() and self.same_origin()):
                return self.send_json({"error": "A signed Canvas launch is required."}, 403)
            else:
                claims = {
                    "name": (form.get("name") or ["Canvas Learner"])[0],
                    lti.LTI_ROLES_CLAIM: (form.get("roles") or ["http://purl.imsglobal.org/vocab/lis/v2/membership#Learner"]),
                    lti.LTI_MSG_TYPE: (form.get("message_type") or ["LtiResourceLinkRequest"])[0],
                    lti.LTI_CUSTOM: {"copytrap_quiz": (qs.get("quiz") or form.get("quiz") or ["demo"])[0]},
                    lti.LTI_DL_SETTINGS: {"deep_link_return_url": (form.get("return_url") or ["/canvas.html"])[0]},
                }
            msg_type = claims.get(lti.LTI_MSG_TYPE) or "LtiResourceLinkRequest"
            roles = claims.get(lti.LTI_ROLES_CLAIM) or []
            if msg_type == "LtiDeepLinkingRequest":
                dl = claims.get(lti.LTI_DL_SETTINGS) or {}
                ret_url = dl.get("deep_link_return_url") or "/canvas.html"
                dep_id = claims.get(lti.LTI_DEPLOYMENT) or "1"
                client_id = claims.get("aud") if isinstance(claims.get("aud"), str) else "copytrap-lti-tool"
                if id_token and not lti.is_teacher_roles(roles):
                    return self.send_json({"error": "Instructor role required."}, 403)
                if id_token:
                    client_id = platform["client_id"]
                try:
                    ticket = remember_lti("picker", (ret_url, dep_id, client_id, claims.get("iss"), dl.get("data")))
                except ValueError as error:
                    return self.send_json({"error": str(error)}, 503)
                opts = "".join(
                    f'<option value="{html_lib.escape(i)}">{html_lib.escape((load_quiz(i) or {}).get("title", i))} ({html_lib.escape(i)})</option>'
                    for i in quiz_ids()
                )
                return self.send_html(
                    "<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Pick a CopyTrap Quiz</title>"
                    "<link rel='stylesheet' href='/teacher.css'></head><body style='padding:24px'>"
                    "<div class='card' style='max-width:560px;margin:0 auto'><div class='card-header'>"
                    "<h1 class='card-title'>Canvas Deep Linking · Select a CopyTrap Quiz</h1></div>"
                    "<div class='card-body'><p class='muted' style='font-size:13px'>Choose which CopyTrap quiz to embed inside this Canvas assignment.</p>"
                    "<form method='POST' action='/api/lti/deep-link'>"
                    f"<input type='hidden' name='ticket' value='{ticket}'>"
                    f"<input type='hidden' name='return_url' value='{html_lib.escape(ret_url)}'>"
                    f"<input type='hidden' name='deployment_id' value='{html_lib.escape(dep_id)}'>"
                    f"<input type='hidden' name='client_id' value='{html_lib.escape(client_id)}'>"
                    f"<label style='display:block;font-size:13px;font-weight:600;margin-bottom:8px'>CopyTrap Quiz<select name='quiz' class='input-sm' style='width:100%;margin-top:6px'>{opts}</select></label>"
                    "<button class='btn btn-primary' type='submit'>Attach Quiz to Canvas Assignment</button>"
                    "</form></div></div></body></html>"
                )
            custom = claims.get(lti.LTI_CUSTOM) or {}
            quiz_id = (qs.get("quiz") or [custom.get("copytrap_quiz") or "demo"])[0]
            student_name = claims.get("name") or claims.get("email") or "Canvas Student"
            if lti.is_teacher_roles(roles) and not (qs.get("as_student") or [""])[0]:
                dest = f"/teacher.html?quiz={quote(quiz_id)}"
            else:
                dest = f"/quiz.html?quiz={quote(quiz_id)}&student={quote(student_name)}&lti=1"
            self.send_response(302)
            self.send_header("Location", dest)
            self.end_headers()
            return
        if u.path == "/api/lti/deep-link":
            if lti is None:
                return self.send_json({"error": "lti module unavailable"}, 503)
            raw = (self.read_raw(MAX_BODY) or b"").decode("utf-8", errors="replace")
            form = parse_qs(raw)
            try:
                ret_url, dep_id, client_id, issuer, link_data = consume_lti("picker", (form.get("ticket") or [""])[0])
            except ValueError as error:
                return self.send_json({"error": str(error)}, 403)
            quiz_id = (form.get("quiz") or ["demo"])[0]
            quiz = load_quiz(quiz_id) or {"title": quiz_id}
            keys = lti.ensure_keys(DATA)
            if not keys.get("private_pem"):
                return self.send_json({"error": "RSA signing is unavailable."}, 503)
            return self.send_html(lti.build_deep_linking_response_html(
                ret_url, dep_id, client_id, quiz_id, quiz.get("title", quiz_id), self.base_url(), keys, issuer, link_data
            ))
        if u.path == "/api/import/qti":
            if qti is None:
                return self.send_json({"error": "qti module unavailable"}, 503)
            if not self.same_origin():
                return self.send_json({"error": "forbidden"}, 403)
            body = self.read_json(MAX_IMPORT_BODY)
            if body is None:
                return self.send_json({"error": "bad request or file too large (max 4 MB)"}, 400)
            filename = str(body.get("filename") or "import.zip")
            b64 = body.get("contentBase64") or ""
            try:
                raw_bytes = base64.b64decode(b64, validate=True)
                parsed = qti.parse_quiz_upload(filename, raw_bytes)
            except Exception as e:
                return self.send_json({"error": str(e)[:250]}, 400)
            return self.send_json({"quiz": parsed})
        if u.path == "/api/reset":
            quiz = load_quiz((qs.get("quiz") or [""])[0])
            if not quiz:
                return self.send_json({"error": "no such quiz"}, 404)
            reset(quiz["id"])
            return self.send_json({"ok": True})
        if u.path.startswith("/api/session/"):
            if not self.same_origin():
                return self.send_json({"error": "forbidden"}, 403)
            qid = u.path[len("/api/session/"):]
            quiz = load_quiz(qid)
            if not quiz:
                return self.send_json({"error": "no such quiz"}, 404)
            body = self.read_json()
            if body is None:
                return self.send_json({"error": "bad request"}, 400)
            return self.send_json(update_session(qid, body))
        if u.path == "/api/quizzes":
            if not self.same_origin():
                return self.send_json({"error": "forbidden"}, 403)
            body = self.read_json(MAX_QUIZ_BODY)
            if body is None:
                return self.send_json({"error": "bad request"}, 400)
            quiz, problem = clean_quiz(body)
            if problem:
                return self.send_json({"error": problem}, 400)
            if quiz["id"] in READ_ONLY_QUIZZES:
                return self.send_json({"error": "The demo quiz is read-only. Save under a new quiz ID."}, 409)
            with _lock:
                if load_events(quiz["id"]) and load_quiz(quiz["id"]) != quiz:
                    return self.send_json({"error": "Activity has started. Save an editable copy to preserve results."}, 409)
                if body.get("isNew") and load_quiz(quiz["id"]):
                    return self.send_json({"error": "A quiz with this ID already exists. Pick another ID."}, 409)
                try:
                    save_quiz(quiz)
                except OSError as e:
                    return self.send_json({"error": "Could not write the quiz file.", "detail": str(e)[:200]}, 500)
            return self.send_json({"ok": True, "id": quiz["id"], "questions": len(quiz["questions"])})
        body = self.read_json()
        if body is None:
            return self.send_json({"error": "bad request"}, 400)
        if u.path == "/api/submit":
            quiz = load_quiz(str(body.get("quiz", "")))
            answers = body.get("answers")
            name = str(body.get("student") or "").strip()[:80]
            receipt = body.get("receipt")
            if not quiz or not isinstance(answers, dict) or not name or not isinstance(receipt, str) or not re.fullmatch(ID_RE, receipt):
                return self.send_json({"error": "Invalid submission."}, 400)
            sess = get_session(quiz["id"], create=True)
            if sess["status"] == "closed":
                return self.send_json({"error": "Your teacher has closed submissions for this quiz."}, 403)
            if sess["status"] == "paused":
                return self.send_json({"error": "This quiz is currently paused by your teacher."}, 409)
            if not check_roster(quiz, name):
                return self.send_json({"error": "Student name is not on the class roster."}, 403)
            choices = {q["id"]: [o["key"] for o in q["options"]] for q in quiz["questions"]}
            if answers.keys() != choices.keys() or any(v not in choices[k] for k, v in answers.items()):
                return self.send_json({"error": "Choose one answer for every question."}, 400)
            with _lock:
                previous = next((e for e in load_events(quiz["id"]) if e.get("receipt") == receipt), None)
                if previous:
                    if previous["student"] != name or previous["answers"] != answers:
                        return self.send_json({"error": "Submission already received with different answers."}, 409)
                else:
                    add_event(quiz["id"], {"ts": time.time(), "student": name, "type": "submit",
                                           "answers": answers, "receipt": receipt})
            resp = {"receipt": receipt}
            if quiz.get("showScore") is not False:
                score = sum(1 for q in quiz["questions"] if answers.get(q["id"]) == q["answer"])
                resp["score"] = score
                resp["total"] = len(quiz["questions"])
            return self.send_json(resp)
        if u.path == "/api/events":
            quiz = load_quiz(str(body.get("quiz", "")))
            t = body.get("type")
            if not quiz or t not in EVENT_TYPES:
                return self.send_json({"error": "bad event"}, 400)
            try:
                chars = max(0, min(int(body.get("chars") or 0), 1_000_000))
            except (TypeError, ValueError):
                chars = 0
            q = body.get("q")
            add_event(quiz["id"], {
                "ts": time.time(), "type": t,
                "student": str(body.get("student") or "Anonymous").strip()[:80] or "Anonymous",
                "q": str(q)[:64] if q else None, "chars": chars,
                "detail": str(body.get("detail") or "")[:200],
                "qs": [str(k)[:64] for k in body["qs"][:50]] if isinstance(body.get("qs"), list) else None,
            })
            return self.send_json({"ok": True})
        if u.path == "/api/ask":
            return self.send_json(ask(str(body.get("text") or "")[:8000]))
        if u.path == "/api/decoys/generate":
            try:
                decoys = generate_decoys(str(body.get("stem", ""))[:2000], body.get("options") or [],
                                         body.get("answer"), int(body.get("count") or 2))
            except Exception as e:
                return self.send_json({"error": "local AI not reachable", "detail": str(e)[:200]}, 503)
            return self.send_json({"decoys": decoys, "note": "Drafts. Read each one before using it."})
        if u.path == "/api/decoys/draft-offline":
            decoys = draft_offline_templates(
                str(body.get("stem", ""))[:2000],
                body.get("options") or [],
                body.get("answer"),
                int(body.get("count") or 2),
            )
            return self.send_json({"decoys": decoys, "note": "Template drafts. Edit each one into a real question before approving."})
        if u.path == "/api/templates/clone":
            if not self.same_origin():
                return self.send_json({"error": "forbidden"}, 403)
            tid = str(body.get("id") or "")
            if not re.fullmatch(ID_RE, tid):
                return self.send_json({"error": "invalid template id"}, 400)
            tpath = os.path.join(TEMPLATES, tid + ".json")
            if not os.path.isfile(tpath):
                return self.send_json({"error": "template not found"}, 404)
            tpl = read_json_file(tpath)
            target_id = str(body.get("targetId") or tid)
            if not re.fullmatch(ID_RE, target_id) or target_id in READ_ONLY_QUIZZES:
                target_id = tid
            if load_quiz(target_id):
                target_id = f"{target_id}-{secrets.token_hex(2)}"
            tpl["id"] = target_id
            quiz, problem = clean_quiz(tpl)
            if problem:
                return self.send_json({"error": problem}, 400)
            save_quiz(quiz)
            return self.send_json({"ok": True, "id": quiz["id"], "title": quiz["title"]})
        if u.path == "/api/lti/platforms":
            if lti is None:
                return self.send_json({"error": "lti module unavailable"}, 503)
            if not self.same_origin():
                return self.send_json({"error": "forbidden"}, 403)
            if body.get("action") == "delete":
                lti.delete_platform(DATA, str(body.get("id") or ""))
                return self.send_json({"ok": True})
            try:
                saved = lti.save_platform(DATA, body)
                return self.send_json({"ok": True, "platform": saved})
            except Exception as e:
                return self.send_json({"error": str(e)[:200]}, 400)
        if u.path == "/api/lti/ags-passback":
            quiz = load_quiz(str(body.get("quiz", "")))
            if not quiz:
                return self.send_json({"error": "no such quiz"}, 404)
            summary = summarize(quiz)
            posted = []
            for st in summary["students"]:
                note = (
                    f"CopyTrap Integrity Summary: {st['copies']} copy event(s), "
                    f"{st['trapHits']} trap hit(s), risk={st['risk']}."
                )
                entry = {
                    "ts": time.time(),
                    "quiz": quiz["id"],
                    "student": st["student"],
                    "scoreGiven": st["score"],
                    "scoreMaximum": st["total"],
                    "activityProgress": "Completed" if st["submitted"] else "InProgress",
                    "gradingProgress": "FullyGraded",
                    "comment": note,
                }
                posted.append(entry)
            with _lock:
                _ags_log.extend(posted)
            return self.send_json({"ok": True, "count": len(posted), "entries": posted})
        if u.path in ("/api/canvas/courses", "/api/canvas/quizzes", "/api/canvas/import", "/api/canvas/passback") and lti is None:
            return self.send_json({"error": "lti module unavailable"}, 503)
        if u.path == "/api/canvas/courses":
            try:
                courses = lti.canvas_list_courses(body.get("domain"), body.get("token"))
                return self.send_json({"courses": courses})
            except Exception as e:
                return self.send_json({"error": str(e)[:250]}, 400)
        if u.path == "/api/canvas/quizzes":
            try:
                quizzes = lti.canvas_list_quizzes(body.get("domain"), body.get("token"), body.get("courseId"))
                return self.send_json({"quizzes": quizzes})
            except Exception as e:
                return self.send_json({"error": str(e)[:250]}, 400)
        if u.path == "/api/canvas/import":
            try:
                imported = lti.canvas_import_quiz(body.get("domain"), body.get("token"), body.get("courseId"), body.get("quizId"))
                return self.send_json({"quiz": imported})
            except Exception as e:
                return self.send_json({"error": str(e)[:250]}, 400)
        if u.path == "/api/canvas/passback":
            try:
                res = lti.canvas_post_grade(
                    body.get("domain"), body.get("token"),
                    body.get("courseId"), body.get("assignmentId"),
                    body.get("userId"), body.get("score"), body.get("comment")
                )
                return self.send_json({"ok": True, "submission": res})
            except Exception as e:
                return self.send_json({"error": str(e)[:250]}, 400)
        return self.send_json({"error": "not found"}, 404)

    def static(self, path):
        if path in ("", "/"):
            path = "/index.html"
        full = os.path.normpath(os.path.join(WEB_REAL, path.lstrip("/")))
        body = cached(full, read_bytes) if full.startswith(WEB_REAL + os.sep) else None
        if body is None:
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Not found")
            return
        self.send_response(200)
        self.send_header("Content-Type", TYPES.get(os.path.splitext(full)[1], "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--classroom", action="store_true", help="open the student-only listener on the local network")
    parser.add_argument("--cloud", action="store_true", help="bind 0.0.0.0 with teacher password auth for HTTPS cloud hosting")
    args = parser.parse_args()
    cloud_mode = args.cloud or os.environ.get("COPYTRAP_CLOUD", "").lower() in ("1", "true", "yes")
    global QUIZZES
    if (cloud_mode or os.environ.get("COPYTRAP_BUNDLED")) and not os.environ.get("COPYTRAP_QUIZZES"):
        QUIZZES = os.path.join(DATA, "quizzes")
        os.makedirs(QUIZZES, exist_ok=True)
        demo_path = os.path.join(QUIZZES, "demo.json")
        if not os.path.exists(demo_path):
            save_quiz(read_json_file(os.path.join(HERE, "quizzes", "demo.json")))
    bind_host = ("0.0.0.0" if cloud_mode and HOST in ("localhost", "127.0.0.1") else HOST)
    if not cloud_mode and HOST not in ("localhost", "127.0.0.1"):
        parser.error("The teacher workspace uses localhost. Use --classroom or --cloud.")
    srv = ThreadingHTTPServer((bind_host, PORT), Handler)
    srv.student_only = False
    srv.cloud_mode = cloud_mode
    srv.student_origin = None
    if cloud_mode:
        pw = teacher_password()
        if not os.environ.get("COPYTRAP_TEACHER_PASSWORD"):
            print(f"Teacher login password saved in {DATA}/.teacher_pass")
    elif args.classroom:
        port = int(os.environ.get("COPYTRAP_STUDENT_PORT", "7411"))
        classroom = ThreadingHTTPServer(("", port), Handler)
        classroom.student_only = True
        classroom.cloud_mode = False
        hostname = os.environ.get("COPYTRAP_STUDENT_HOST") or socket.gethostname().split(".")[0] + ".local"
        srv.student_origin = f"http://{hostname}:{classroom.server_port}"
        threading.Thread(target=classroom.serve_forever, daemon=True).start()
        print(f"Student address: {srv.student_origin}")
    print(f"CopyTrap ({'cloud' if cloud_mode else 'local'}) on http://{bind_host}:{PORT}/  (data: {DATA})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
