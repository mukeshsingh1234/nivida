"""Login by email (a 6-digit code is sent) or with a Google account. Logging in also starts the person's alerts."""
import hashlib
import hmac
import json
import re
import secrets
import time
import urllib.parse
from contextlib import closing
from urllib.request import urlopen

from notifier import MAIL_ERRORS, google_client_id, load_settings, send_email
from processor import connect, now
from states import PLACES

LOGIN_PATHS = ("/api/login-code", "/api/login", "/api/google-login", "/api/login-options")
GOOGLE_CHECK = "https://oauth2.googleapis.com/tokeninfo?id_token="
CODE_MINUTES = 10
SESSION_DAYS = 30
CODES_PER_HOUR = 5  # for one email address
ALL_CODES_PER_HOUR = 60


def login_ready():
    """People can log in once email or Google login is set up on the backend page."""
    return load_settings() is not None or bool(google_client_id())


def digest(*parts):
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def clean_email(value):
    email = str(value or "").strip().lower()
    return email if len(email) < 200 and re.fullmatch(r"[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+", email) else None


def send_code(db, body):
    email = clean_email(body.get("email"))
    if not email:
        return 400, {"error": "Enter a valid email address"}
    if not load_settings():
        return 503, {"error": "Email login is not set up yet"}
    db.execute("DELETE FROM login_codes WHERE created < ?", (time.time() - 3600,))
    mine = db.execute("SELECT count(*), max(created) FROM login_codes WHERE email = ?", (email,)).fetchone()
    everyone = db.execute("SELECT count(*) FROM login_codes").fetchone()[0]
    if mine[0] >= CODES_PER_HOUR or everyone >= ALL_CODES_PER_HOUR or (mine[1] and time.time() - mine[1] < 60):
        db.commit()
        return 429, {"error": "A code was sent recently. Check your inbox and spam folder, or try again later."}
    code = f"{secrets.randbelow(10**6):06d}"
    row = db.execute("INSERT INTO login_codes (email, code_hash, created) VALUES (?,?,?)",
                     (email, digest(email, code), time.time()))
    db.commit()
    try:
        send_email(email, f"{code} is your login code", f"Your tender dashboard login code is {code}\n\n"
                   f"It works for {CODE_MINUTES} minutes. If you did not ask for it, ignore this email.\n")
    except MAIL_ERRORS as error:
        print(f"Login code not sent: {error}", flush=True)
        db.execute("DELETE FROM login_codes WHERE id = ?", (row.lastrowid,))
        db.commit()
        return 502, {"error": "The code could not be sent. Please try again later."}
    return 200, {"message": "Code sent"}


def log_in(db, body):
    """Returns (status, data, session token)."""
    email = clean_email(body.get("email")) or ""
    # Only the latest code counts, and every attempt is recorded before it is checked.
    row = db.execute("UPDATE login_codes SET tries = tries + 1 WHERE id = (SELECT max(id) FROM login_codes WHERE email = ?)"
                     " AND tries < 5 AND created > ? RETURNING code_hash",
                     (email, time.time() - CODE_MINUTES * 60)).fetchall()
    db.commit()
    if not row or not hmac.compare_digest(row[0]["code_hash"], digest(email, str(body.get("code", "")).strip())):
        return 401, {"error": "The code is wrong or too old. Check it, or ask for a new one."}, None
    db.execute("UPDATE login_codes SET tries = 5 WHERE email = ?", (email,))  # a code works once
    return start_session(db, email)


def check_google(credential, client_id):
    """Asks Google whether this sign-in is real and made for this dashboard. Returns the verified email, or None."""
    if not credential or len(credential) > 5000:
        return None
    try:
        with urlopen(GOOGLE_CHECK + urllib.parse.quote(credential), timeout=15) as reply:
            info = json.load(reply)
    except (OSError, ValueError):  # includes Google saying no
        return None
    if (info.get("aud") != client_id or info.get("iss") not in ("accounts.google.com", "https://accounts.google.com")
            or str(info.get("email_verified")).lower() != "true" or float(info.get("exp", 0)) < time.time()):
        return None
    return clean_email(info.get("email"))


def google_log_in(db, body):
    """Returns (status, data, session token)."""
    client_id = google_client_id()
    if not client_id:
        return 503, {"error": "Google login is not set up yet"}, None
    email = check_google(str(body.get("credential", "")), client_id)
    if not email:
        return 401, {"error": "Google could not confirm this account. Please try again."}, None
    return start_session(db, email)


def start_session(db, email):
    token = secrets.token_urlsafe(32)
    db.execute("INSERT OR IGNORE INTO users (email, last_alert, created_at)"
               " VALUES (?, (SELECT coalesce(max(rowid), 0) FROM alerts), ?)", (email, now()))
    db.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))
    db.execute("INSERT INTO sessions VALUES (?,?,?)", (digest(token), email, time.time() + SESSION_DAYS * 86400))
    db.commit()
    return 200, {"message": "Logged in"}, token


def user_for(db, token):
    return db.execute("SELECT u.* FROM users u JOIN sessions s USING (email) WHERE s.token_hash = ? AND s.expires > ?",
                      (digest(token or ""), time.time())).fetchone()


def logged_in(token):
    if not token:
        return False
    with closing(connect()) as db:
        return user_for(db, token) is not None


def profile(user):
    data = {"email_ready": load_settings() is not None, "login_ready": login_ready(), "email": None}
    if user:
        data.update(email=user["email"], state=user["state"], category=user["category"], alerts_on=bool(user["alerts_on"]))
    return data


def handle(method, path, body, token):
    """Returns (status, data, session token), or None if the request is not about accounts.

    A session token of None leaves the login as it is; an empty one logs out.
    """
    if path not in (*LOGIN_PATHS, "/api/logout", "/api/me"):
        return None
    with closing(connect()) as db:
        if (method, path) == ("POST", "/api/login-code"):
            return *send_code(db, body), None
        if (method, path) == ("POST", "/api/login"):
            return log_in(db, body)
        if (method, path) == ("POST", "/api/google-login"):
            return google_log_in(db, body)
        if (method, path) == ("GET", "/api/login-options"):
            return 200, {"email": load_settings() is not None, "google_client_id": google_client_id()}, None
        if (method, path) == ("POST", "/api/logout"):
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (digest(token or ""),))
            db.commit()
            return 200, {"message": "Logged out"}, ""
        if path != "/api/me":
            return None
        user = user_for(db, token)
        if method == "POST":
            if not user:
                return 401, {"error": "Log in first"}, None
            state, category = str(body.get("state", "")), str(body.get("category", ""))
            if (state and state not in PLACES) or len(category) > 50:
                return 400, {"error": "Choose a state and type of work from the list"}, None
            db.execute("UPDATE users SET state = ?, category = ?, alerts_on = ? WHERE email = ?",
                       (state, category, bool(body.get("alerts_on")), user["email"]))
            db.commit()
            user = user_for(db, token)
        return 200, profile(user), None
