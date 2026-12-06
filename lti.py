"""Canvas LTI 1.3 Advantage & Canvas REST API helpers (Python stdlib only)."""

import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

LETTERS = "ABCDEFGH"

LTI_ROLES_CLAIM = "https://purl.imsglobal.org/spec/lti/claim/roles"
LTI_MSG_TYPE = "https://purl.imsglobal.org/spec/lti/claim/message_type"
LTI_CUSTOM = "https://purl.imsglobal.org/spec/lti/claim/custom"
LTI_CONTEXT = "https://purl.imsglobal.org/spec/lti/claim/context"
LTI_RESOURCE = "https://purl.imsglobal.org/spec/lti/claim/resource_link"
LTI_AGS = "https://purl.imsglobal.org/spec/lti-ags/claim/endpoint"
LTI_DL_SETTINGS = "https://purl.imsglobal.org/spec/lti-dl/claim/deep_linking_settings"
LTI_DL_ITEMS = "https://purl.imsglobal.org/spec/lti-dl/claim/content_items"
LTI_DEPLOYMENT = "https://purl.imsglobal.org/spec/lti/claim/deployment_id"


def _b64u(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(text):
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + pad).encode("ascii"))


def _clean_html(raw):
    if not raw:
        return ""
    t = html.unescape(str(raw))
    t = re.sub(r"<br\s*/?>", " ", t, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _slug(text):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (s or "canvas-quiz")[:48]


def _read_rsa_modulus_exponent(pub_pem):
    """Extract (n_bytes, e_bytes) from an openssl RSA public key via `openssl rsa -text`."""
    proc = subprocess.run(
        ["openssl", "rsa", "-pubin", "-in", pub_pem, "-text", "-noout"],
        capture_output=True, text=True, timeout=5
    )
    if proc.returncode != 0:
        return None
    out = proc.stdout
    mod_match = re.search(r"Modulus:\s*([\s0-9a-fA-F:]+)\s*Exponent:\s*(\d+)", out)
    if not mod_match:
        return None
    hex_str = re.sub(r"[^0-9a-fA-F]", "", mod_match.group(1))
    n_bytes = bytes.fromhex(hex_str).lstrip(b"\x00")
    exp = int(mod_match.group(2))
    e_bytes = exp.to_bytes((exp.bit_length() + 7) // 8, "big")
    return n_bytes, e_bytes


def ensure_keys(data_dir):
    """Return dict with kid, jwk, and private_pem path (if openssl available)."""
    key_dir = os.path.join(data_dir, "lti_keys")
    os.makedirs(key_dir, exist_ok=True)
    priv = os.path.join(key_dir, "private.pem")
    pub = os.path.join(key_dir, "public.pem")
    jwk_file = os.path.join(key_dir, "jwk.json")

    env_key = os.environ.get("COPYTRAP_LTI_PRIVATE_KEY", "").replace("\\n", "\n").strip()
    if env_key and not os.path.exists(priv):
        # Hosts without a persistent disk: keep the same signing key across restarts.
        with open(priv, "w", encoding="utf-8") as f:
            f.write(env_key + "\n")
        os.chmod(priv, 0o600)
        for stale in (pub, jwk_file):
            if os.path.exists(stale):
                os.remove(stale)

    if os.path.exists(jwk_file):
        try:
            with open(jwk_file, encoding="utf-8") as f:
                info = json.load(f)
            if info.get("jwk"):
                info["private_pem"] = priv if os.path.exists(priv) else None
                return info
        except Exception:
            pass

    try:
        if not os.path.exists(priv):
            subprocess.run(["openssl", "genrsa", "-out", priv, "2048"], check=True, capture_output=True, timeout=10)
        if not os.path.exists(pub):
            subprocess.run(["openssl", "rsa", "-in", priv, "-pubout", "-out", pub], check=True, capture_output=True, timeout=10)
        parsed = _read_rsa_modulus_exponent(pub)
        if parsed:
            n_bytes, e_bytes = parsed
            kid = hashlib.sha256(n_bytes).hexdigest()[:16]
            jwk = {
                "kty": "RSA",
                "alg": "RS256",
                "use": "sig",
                "kid": kid,
                "n": _b64u(n_bytes),
                "e": _b64u(e_bytes),
            }
            with open(jwk_file, "w", encoding="utf-8") as f:
                json.dump({"kid": kid, "jwk": jwk}, f, indent=2)
            return {"kid": kid, "jwk": jwk, "private_pem": priv}
    except Exception:
        pass

    return {"kid": "local-hs256", "jwk": None, "private_pem": None}


def sign_jwt_rs256(payload, key_info):
    if not key_info.get("private_pem"):
        raise ValueError("RSA signing is unavailable.")
    header = {"alg": "RS256", "typ": "JWT", "kid": key_info["kid"]}
    signing_input = f"{_b64u(json.dumps(header, separators=(',', ':')).encode())}.{_b64u(json.dumps(payload, separators=(',', ':')).encode())}"
    proc = subprocess.run(["openssl", "dgst", "-sha256", "-sign", key_info["private_pem"]],
                          input=signing_input.encode("ascii"), capture_output=True, check=True, timeout=5)
    return f"{signing_input}.{_b64u(proc.stdout)}"


def decode_jwt_unverified(token):
    parts = (token or "").split(".")
    if len(parts) != 3:
        raise ValueError("Invalid JWT structure.")
    header = json.loads(_b64u_decode(parts[0]))
    payload = json.loads(_b64u_decode(parts[1]))
    return header, payload


def _der_len(n):
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _der_tlv(tag, val):
    return bytes([tag]) + _der_len(len(val)) + val


def _der_int(val_bytes):
    b = val_bytes.lstrip(b"\x00") or b"\x00"
    if b[0] & 0x80:
        b = b"\x00" + b
    return _der_tlv(0x02, b)


def jwk_to_pem(jwk):
    """Convert an RSA JWK {n, e} into a PEM SubjectPublicKeyInfo string (pure stdlib)."""
    n_bytes = _b64u_decode(jwk["n"])
    e_bytes = _b64u_decode(jwk["e"])
    rsa_pub = _der_tlv(0x30, _der_int(n_bytes) + _der_int(e_bytes))
    alg_id = bytes.fromhex("300d06092a864886f70d0101010500")  # rsaEncryption + NULL
    bit_str = _der_tlv(0x03, b"\x00" + rsa_pub)
    spki = _der_tlv(0x30, alg_id + bit_str)
    b64 = base64.encodebytes(spki).decode("ascii").strip()
    return f"-----BEGIN PUBLIC KEY-----\n{b64}\n-----END PUBLIC KEY-----\n"


def verify_jwt_rs256_jwk(token, jwk):
    """Verify RS256 JWT signature against an RSA JWK using openssl."""
    parts = (token or "").split(".")
    if len(parts) != 3:
        raise ValueError("Invalid JWT.")
    signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
    sig = _b64u_decode(parts[2])
    pem = jwk_to_pem(jwk)
    with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as fp_pem, \
         tempfile.NamedTemporaryFile("wb", suffix=".sig", delete=False) as fp_sig:
        fp_pem.write(pem)
        fp_sig.write(sig)
        pem_path, sig_path = fp_pem.name, fp_sig.name
    try:
        proc = subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", pem_path, "-signature", sig_path],
            input=signing_input, capture_output=True, timeout=5
        )
        if proc.returncode != 0:
            raise ValueError("JWT signature verification failed.")
    finally:
        for p in (pem_path, sig_path):
            try:
                os.remove(p)
            except OSError:
                pass


def verify_id_token(token, platform, nonce):
    """Verify an LTI 1.3 id_token against a registered platform's JWKS endpoint."""
    header, claims = decode_jwt_unverified(token)
    jwks_url = (platform or {}).get("key_set_url")
    aud = claims.get("aud")
    client = platform["client_id"]
    audience_ok = aud == client or (isinstance(aud, list) and client in aud and
                                     (len(aud) == 1 or claims.get("azp") == client))
    now = int(time.time())
    if not (jwks_url and header.get("alg") == "RS256" and header.get("kid") and audience_ok
            and claims.get("azp", client) == client and claims.get("iss") == platform["issuer"]
            and claims.get("nonce") == nonce and claims.get(LTI_DEPLOYMENT) == platform["deployment_id"]
            and claims.get("sub") and claims.get("exp", 0) > now and 0 < claims.get("iat", 0) <= now + 60
            and claims.get("nbf", 0) <= now + 60
            and claims.get("https://purl.imsglobal.org/spec/lti/claim/version") == "1.3.0"
            and claims.get(LTI_MSG_TYPE) in ("LtiResourceLinkRequest", "LtiDeepLinkingRequest")):
        raise ValueError("Canvas launch claims do not match the registered platform and login.")
    req = urllib.request.Request(jwks_url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        jwks = json.load(r)
    keys = jwks.get("keys") or []
    kid = header.get("kid")
    match = next((k for k in keys if not kid or k.get("kid") == kid), None)
    if not match:
        raise ValueError("No matching public JWK found for kid.")
    verify_jwt_rs256_jwk(token, match)
    now = int(time.time())
    if claims.get("exp") and int(claims["exp"]) < now - 60:
        raise ValueError("LTI id_token has expired.")
    return claims


# ---------- LTI 1.3 Platform Registry ----------

def _platforms_path(data_dir):
    return os.path.join(data_dir, "lti_platforms.json")


def load_platforms(data_dir):
    try:
        with open(_platforms_path(data_dir), encoding="utf-8") as f:
            rows = json.load(f)
            rows = rows if isinstance(rows, list) else []
    except (FileNotFoundError, ValueError):
        rows = []
    # Platforms from COPYTRAP_LTI_PLATFORMS (JSON list) survive restarts on hosts without a disk.
    try:
        extra = json.loads(os.environ.get("COPYTRAP_LTI_PLATFORMS") or "[]")
    except ValueError:
        extra = []
    for r in extra if isinstance(extra, list) else []:
        if isinstance(r, dict) and r.get("issuer") and r.get("client_id"):
            r = dict(r, issuer=str(r["issuer"]).strip().rstrip("/"))
            if not any(x.get("issuer") == r["issuer"] and x.get("client_id") == r["client_id"] for x in rows):
                rows.append(r)
    return rows


def save_platform(data_dir, entry):
    os.makedirs(data_dir, exist_ok=True)
    rows = load_platforms(data_dir)
    pid = re.sub(r"[^a-zA-Z0-9_-]", "", str(entry.get("id") or "")) or secrets.token_hex(6)
    clean = {
        "id": pid,
        "name": str(entry.get("name") or "Canvas LMS")[:120],
        "issuer": str(entry.get("issuer") or "https://canvas.instructure.com").strip().rstrip("/"),
        "client_id": str(entry.get("client_id") or "").strip()[:120],
        "deployment_id": str(entry.get("deployment_id") or "1").strip()[:120],
        "auth_login_url": str(entry.get("auth_login_url") or "https://canvas.instructure.com/api/lti/authorize_redirect").strip(),
        "auth_token_url": str(entry.get("auth_token_url") or "https://canvas.instructure.com/login/oauth2/token").strip(),
        "key_set_url": str(entry.get("key_set_url") or "https://canvas.instructure.com/api/lti/security/jwks").strip(),
    }
    if not clean["client_id"]:
        raise ValueError("Client ID is required.")
    rows = [r for r in rows if r.get("id") != pid] + [clean]
    tmp = _platforms_path(data_dir) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rows, f, indent=2)
    os.replace(tmp, _platforms_path(data_dir))
    return clean


def delete_platform(data_dir, pid):
    rows = [r for r in load_platforms(data_dir) if r.get("id") != pid]
    os.makedirs(data_dir, exist_ok=True)
    tmp = _platforms_path(data_dir) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rows, f, indent=2)
    os.replace(tmp, _platforms_path(data_dir))


def find_platform(data_dir, issuer="", client_id=""):
    iss_norm = (issuer or "").strip().rstrip("/")
    rows = load_platforms(data_dir)
    matches = [r for r in rows if (not client_id or r.get("client_id") == client_id)
               and (not iss_norm or r.get("issuer") == iss_norm)]
    return matches[0] if len(matches) == 1 and (iss_norm or client_id) else None


def ags_post_score(platform, key_info, lineitem_url, user_sub, score, max_score, comment=""):
    """Post an LTI 1.3 Advantage AGS score using OAuth2 private_key_jwt client assertion."""
    now = int(time.time())
    assertion = sign_jwt_rs256({
        "iss": platform["client_id"],
        "sub": platform["client_id"],
        "aud": platform["auth_token_url"],
        "iat": now,
        "exp": now + 300,
        "jti": secrets.token_hex(12),
    }, key_info)
    form_body = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
        "client_assertion": assertion,
        "scope": "https://purl.imsglobal.org/spec/lti-ags/scope/score",
    }).encode("utf-8")
    tok_req = urllib.request.Request(
        platform["auth_token_url"], data=form_body,
        headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    with urllib.request.urlopen(tok_req, timeout=12) as r:
        tok_data = json.load(r)
    access_token = tok_data["access_token"]
    score_url = lineitem_url.rstrip("/") + "/scores"
    payload = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "userId": str(user_sub),
        "scoreGiven": score,
        "scoreMaximum": max_score,
        "activityProgress": "Completed",
        "gradingProgress": "FullyGraded",
        "comment": str(comment)[:1000],
    }
    post_req = urllib.request.Request(
        score_url, data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/vnd.ims.lis.v1.score+json"},
    )
    with urllib.request.urlopen(post_req, timeout=12) as r:
        return json.loads(r.read().decode("utf-8") or "{}")


def canvas_developer_key_config(base_url):
    """Return Canvas Admin LTI 1.3 Developer Key JSON config."""
    base = base_url.rstrip("/")
    return {
        "title": "CopyTrap Integrity Quizzes",
        "description": "Zero-spyware classroom & Canvas quizzes with per-student look-alike clipboard telemetry and constructive integrity insights.",
        "oidc_initiation_url": f"{base}/lti/login",
        "target_link_uri": f"{base}/lti/launch",
        "scopes": [
            "https://purl.imsglobal.org/spec/lti-ags/scope/lineitem",
            "https://purl.imsglobal.org/spec/lti-ags/scope/score",
            "https://purl.imsglobal.org/spec/lti-ags/scope/result.readonly",
            "https://purl.imsglobal.org/spec/lti-nrps/scope/contextmembership.readonly",
        ],
        "extensions": [
            {
                "domain": urllib.parse.urlparse(base).netloc or "localhost",
                "tool_id": "copytrap_teachaid",
                "platform": "canvas.instructure.com",
                "privacy_level": "public",
                "settings": {
                    "text": "CopyTrap Quiz",
                    "placements": [
                        {
                            "text": "CopyTrap Quiz",
                            "enabled": True,
                            "placement": "assignment_selection",
                            "message_type": "LtiDeepLinkingRequest",
                            "target_link_uri": f"{base}/lti/launch",
                        },
                        {
                            "text": "CopyTrap Quiz",
                            "enabled": True,
                            "placement": "link_selection",
                            "message_type": "LtiDeepLinkingRequest",
                            "target_link_uri": f"{base}/lti/launch",
                        },
                        {
                            "text": "CopyTrap Integrity Hub",
                            "enabled": True,
                            "placement": "course_navigation",
                            "message_type": "LtiResourceLinkRequest",
                            "target_link_uri": f"{base}/lti/launch",
                            "visibility": "admins",
                        },
                    ],
                },
            }
        ],
        "public_jwk_url": f"{base}/.well-known/jwks.json",
        "custom_fields": {
            "canvas_course_id": "$Canvas.course.id",
            "canvas_assignment_id": "$Canvas.assignment.id",
            "canvas_user_id": "$Canvas.user.id",
            "canvas_user_login": "$Canvas.user.loginId",
        },
    }


def is_teacher_roles(roles):
    joined = " ".join(roles or []).lower()
    return any(r in joined for r in ("instructor", "administrator", "teachingassistant", "contentdeveloper"))


def build_deep_linking_response_html(return_url, deployment_id, client_id, quiz_id, quiz_title, base_url, key_info, issuer=None, link_data=None):
    now = int(time.time())
    payload = {
        "iss": client_id or "copytrap-lti-tool",
        "aud": issuer or "https://canvas.instructure.com",
        "iat": now,
        "exp": now + 300,
        "nonce": secrets.token_hex(12),
        LTI_MSG_TYPE: "LtiDeepLinkingResponse",
        "https://purl.imsglobal.org/spec/lti/claim/version": "1.3.0",
        LTI_DEPLOYMENT: deployment_id or "1",
        LTI_DL_ITEMS: [
            {
                "type": "ltiResourceLink",
                "title": f"CopyTrap: {quiz_title}",
                "url": f"{base_url.rstrip('/')}/lti/launch?quiz={urllib.parse.quote(quiz_id)}",
                "custom": {"copytrap_quiz": quiz_id},
            }
        ],
    }
    if link_data is not None:
        payload["https://purl.imsglobal.org/spec/lti-dl/claim/data"] = link_data
    jwt_token = sign_jwt_rs256(payload, key_info)
    return (
        '<!doctype html><html><body onload="document.forms[0].submit()">'
        f'<form method="POST" action="{html.escape(return_url)}">'
        f'<input type="hidden" name="JWT" value="{html.escape(jwt_token)}">'
        '<noscript><button type="submit">Return to Canvas</button></noscript>'
        "</form></body></html>"
    )


# ---------- Canvas REST API Client ----------

def _normalize_canvas_base(domain):
    d = (domain or "").strip().rstrip("/")
    if not d:
        raise ValueError("Enter your Canvas URL (for example, school.instructure.com).")
    if not d.startswith(("http://", "https://")):
        d = "https://" + d
    u = urllib.parse.urlparse(d)
    if u.scheme != "https" or not u.netloc:
        raise ValueError("Canvas URL must be an HTTPS domain.")
    return f"https://{u.netloc}"


def _canvas_request(domain, token, path, method="GET", body=None):
    base = _normalize_canvas_base(domain)
    tok = (token or "").strip()
    if not tok:
        raise ValueError("Enter a Canvas API access token.")
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Bearer {tok}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        msg = e.read().decode("utf-8", errors="replace")[:200]
        raise RuntimeError(f"Canvas API returned HTTP {e.code}: {msg}")


def canvas_list_courses(domain, token):
    rows = _canvas_request(domain, token, "/api/v1/courses?enrollment_type=teacher&per_page=50")
    return [
        {"id": c["id"], "name": c.get("name") or f"Course {c['id']}", "code": c.get("course_code") or ""}
        for c in (rows if isinstance(rows, list) else [])
    ]


def canvas_list_quizzes(domain, token, course_id):
    cid = int(course_id)
    rows = _canvas_request(domain, token, f"/api/v1/courses/{cid}/quizzes?per_page=50")
    return [
        {
            "id": q["id"],
            "title": q.get("title") or f"Quiz {q['id']}",
            "question_count": q.get("question_count") or 0,
            "assignment_id": q.get("assignment_id"),
            "points_possible": q.get("points_possible"),
        }
        for q in (rows if isinstance(rows, list) else [])
    ]


def canvas_import_quiz(domain, token, course_id, quiz_id):
    cid, qid = int(course_id), int(quiz_id)
    meta = _canvas_request(domain, token, f"/api/v1/courses/{cid}/quizzes/{qid}")
    raw_qs = _canvas_request(domain, token, f"/api/v1/courses/{cid}/quizzes/{qid}/questions?per_page=100")
    questions = []
    for item in (raw_qs if isinstance(raw_qs, list) else []):
        if item.get("question_type") not in ("multiple_choice_question", "true_false_question"):
            continue
        stem = _clean_html(item.get("question_text"))[:2000]
        answers = item.get("answers") or []
        opts = []
        correct_key = ""
        for ans in answers[:8]:
            txt = _clean_html(ans.get("text") or ans.get("html"))[:500]
            if not txt:
                continue
            key = LETTERS[len(opts)]
            opts.append({"key": key, "text": txt})
            if float(ans.get("weight") or 0) > 0 and not correct_key:
                correct_key = key
        if stem and len(opts) >= 2:
            questions.append({
                "id": f"q{len(questions) + 1}",
                "stem": stem,
                "options": opts,
                "answer": correct_key or opts[0]["key"],
                "decoys": [],
            })
    if not questions:
        raise ValueError("No multiple-choice or true/false questions were found in this Canvas quiz.")
    title = (meta.get("title") or f"Canvas Quiz {qid}")[:200]
    return {
        "id": _slug(title),
        "title": title,
        "notice": True,
        "canvasSource": {"courseId": cid, "quizId": qid, "assignmentId": meta.get("assignment_id")},
        "questions": questions,
    }


def canvas_post_grade(domain, token, course_id, assignment_id, user_id, score, comment=None):
    cid, aid, uid = int(course_id), int(assignment_id), int(user_id)
    payload = {"submission": {"posted_grade": str(score)}}
    if comment:
        payload["comment"] = {"text_comment": str(comment)[:1000]}
    return _canvas_request(
        domain, token,
        f"/api/v1/courses/{cid}/assignments/{aid}/submissions/{uid}",
        method="PUT", body=payload,
    )
