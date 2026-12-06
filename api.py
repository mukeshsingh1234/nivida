"""The API behind the dashboard. Open http://localhost:8765/api for the list of endpoints."""
import re
import threading
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta

import scheduler
from accounts import clean_email
from collectors import SOURCE_NAMES
from notifier import MAIL_ERRORS, google_client_id, load_settings, set_google, set_up
from processor import add_alert, connect, now

SORT_COLUMNS = ("closing_at", "published_at", "title", "organisation", "category", "state")
MIN_GAP_MINUTES = 5  # between manual checks, so the portals are not overloaded
NEW = "coalesce(published_at, first_seen_at) >= ?"
GUIDE = {
    "GET /api/tenders": {
        "q": "words in the title, tender ID, reference number or department",
        "state": "for example Bihar, or unknown",
        "category": "for example Railway",
        "organisation": "department name",
        "source": "for example World Bank",
        "closing_before": "date as YYYY-MM-DD",
        "closing_within": "number of days",
        "new": "true for tenders from the last 7 days",
        "closed": "true to include closed tenders",
        "sort": " | ".join(SORT_COLUMNS),
        "order": "asc | desc",
        "page": "starts at 1",
        "limit": "1 to 500, or all (default 50)",
    },
    "GET /api/tenders/{fingerprint}": "one tender",
    "GET /api/stats": "totals, and open tenders by category and state",
    "GET /api/sources": "state of each portal",
    "GET /api/alerts": {"after": "only alerts newer than this alert id"},
    "POST /api/refresh": "check all portals now",
}


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def days_from_now(days):
    return (datetime.now() + timedelta(days=days)).isoformat(timespec="seconds")


def whole_number(params, name, default, low, high):
    value = params.get(name, str(default))
    if not (value.isascii() and value.isdigit() and low <= int(value) <= high):
        raise ApiError(400, f"{name} must be a number from {low} to {high}")
    return int(value)


def choice(params, name, allowed, default):
    value = params.get(name, default)
    if value not in allowed:
        raise ApiError(400, f"{name} must be one of: {', '.join(allowed)}")
    return value


def public(row):
    return {**dict(row), "source": SOURCE_NAMES.get(row["source"], row["source"])}


def list_tenders(db, params):
    unknown = set(params) - set(GUIDE["GET /api/tenders"])
    if unknown:
        raise ApiError(400, f"Unknown filter: {', '.join(sorted(unknown))}")
    where, values = ["1"], []

    def add(condition, *args):
        where.append(condition)
        values.extend(args)

    if choice(params, "closed", ("true", "false"), "false") == "false":
        add("closing_at > ?", now())
    if choice(params, "new", ("true", "false"), "false") == "true":
        add(NEW, days_from_now(-7))
    if params.get("q"):
        add("instr(lower(title || ' ' || coalesce(tender_id, '') || ' ' || ref_no || ' ' || coalesce(organisation, '')),"
            " lower(?))", params["q"].strip())
    for column in ("category", "organisation"):
        if params.get(column):
            add(f"{column} = ? COLLATE NOCASE", params[column])
    if params.get("state", "").lower() == "unknown":
        add("state IS NULL")
    elif params.get("state"):  # a tender can cover several states: "Gujarat, Maharashtra"
        add("instr(lower(', ' || state || ', '), lower(', ' || ? || ', '))", params["state"])
    if params.get("source"):
        keys = [key for key, name in SOURCE_NAMES.items() if name.lower() == params["source"].lower()]
        add("source = ?", keys[0] if keys else "")
    if "closing_before" in params:
        try:
            add("closing_at < ?", date.fromisoformat(params["closing_before"]).isoformat())
        except ValueError:
            raise ApiError(400, "closing_before must be a date such as 2026-12-31") from None
    if "closing_within" in params:
        add("closing_at BETWEEN ? AND ?", now(), days_from_now(whole_number(params, "closing_within", 7, 1, 365)))

    sort = choice(params, "sort", SORT_COLUMNS, "closing_at")
    order = choice(params, "order", ("asc", "desc"), "asc")
    page = whole_number(params, "page", 1, 1, 100000)
    limit = -1 if params.get("limit") == "all" else whole_number(params, "limit", 50, 1, 500)
    conditions = " AND ".join(where)
    total = db.execute(f"SELECT count(*) FROM tenders WHERE {conditions}", values).fetchone()[0]
    rows = db.execute(f"SELECT * FROM tenders WHERE {conditions} ORDER BY {sort} {order}, fingerprint LIMIT ? OFFSET ?",
                      [*values, limit, 0 if limit < 0 else (page - 1) * limit])
    return {"total": total, "page": page, "tenders": [public(row) for row in rows]}


def get_tender(db, fingerprint):
    row = db.execute("SELECT * FROM tenders WHERE fingerprint = ?", (fingerprint,)).fetchone()
    if row is None:
        raise ApiError(404, "Tender not found")
    return public(row)


def stats(db):
    rows = db.execute(f"SELECT category, state, closing_at <= ? AS soon, {NEW} AS new FROM tenders WHERE closing_at > ?",
                      (days_from_now(7), days_from_now(-7), now())).fetchall()
    states = Counter(state for row in rows for state in (row["state"] or "Unknown").split(", "))
    return {"active": len(rows), "new_this_week": sum(row["new"] for row in rows),
            "closing_in_7_days": sum(row["soon"] for row in rows),
            "by_category": dict(Counter(row["category"] for row in rows).most_common()),
            "by_state": dict(states.most_common())}


def sources(db):
    latest = {row["source"]: row for row in db.execute(
        "SELECT * FROM runs WHERE id IN (SELECT MAX(id) FROM runs GROUP BY source)")}
    result = []
    for key, name in SOURCE_NAMES.items():
        run = latest.get(key)
        result.append({"name": name, "status": run["status"] if run else "waiting",
                       "checked_at": run["started_at"] if run else None, "error": run["error"] if run else None})
    result.append({"name": "GeM bids", "status": "blocked", "checked_at": None,
                   "error": "Needs a CAPTCHA, so it is not read automatically"})
    return {"checking": scheduler.lock.locked(), "next_check": scheduler.next_check, "sources": result}


def alerts(db, params, local):
    after = whole_number(params, "after", 0, 0, 10**12)
    tests = "" if local else " AND a.event NOT LIKE 'test%'"
    rows = db.execute("SELECT a.rowid AS id, a.event, a.created_at, t.* FROM alerts a JOIN tenders t USING (fingerprint)"
                      f" WHERE a.channel = 'dashboard' AND a.rowid > ?{tests} ORDER BY a.rowid DESC", (after,)).fetchall()
    return {"latest": rows[0]["id"] if rows else after, "count": len(rows), "alerts": [public(row) for row in rows[:30]]}


def test_alert(db):
    """Shows what a live alert looks like, using the newest open tender."""
    row = db.execute("SELECT fingerprint FROM tenders WHERE closing_at > ?"
                     " ORDER BY coalesce(published_at, first_seen_at) DESC", (now(),)).fetchone()
    if row is None:
        raise ApiError(404, "There is no open tender to test with yet")
    add_alert(db, row["fingerprint"], "dashboard", "test:" + datetime.now().isoformat())
    db.commit()
    return {"message": "Test alert sent to the dashboard"}


def backend(db):
    count = lambda sql, *args: db.execute("SELECT count(*) FROM " + sql, args).fetchone()[0]
    runs = db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 66").fetchall()
    return {"saved": count("tenders"), "open": count("tenders WHERE closing_at > ?", now()),
            "alerts": count("alerts WHERE channel = 'dashboard' AND event NOT LIKE 'test%'"),
            "users": [dict(user) for user in db.execute(
                "SELECT email, state, category, alerts_on, created_at FROM users ORDER BY created_at DESC")],
            "sender": (load_settings() or {}).get("email"), "google_client_id": google_client_id(), "interval": scheduler.INTERVAL_MINUTES,
            "runs": [public(run) for run in runs]}


def email_setup(params):
    email, password = clean_email(params.get("email")), str(params.get("app_password", "")).strip()
    if not email or not password:
        raise ApiError(400, "Enter your Gmail address and its App Password")
    try:
        set_up(email, password)
    except MAIL_ERRORS as error:
        print(f"Email setup failed: {error}", flush=True)
        raise ApiError(400, "Gmail did not accept this. Check your internet, and use a 16-letter App Password,"
                            " not your normal password.") from None
    return {"message": f"Email is on. A test email was sent to {email}."}


def google_setup(params):
    client_id = str(params.get("client_id", "")).strip()
    if client_id and not re.fullmatch(r"[0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com", client_id):
        raise ApiError(400, "This is not a Client ID. It ends with .apps.googleusercontent.com")
    set_google(client_id)
    return {"message": "Google login is on." if client_id else "Google login is off."}


def refresh():
    if scheduler.lock.locked():
        return 409, {"error": "A check is already running"}
    with closing(connect()) as db:
        last = db.execute("SELECT max(started_at) FROM runs").fetchone()[0]
    if last and datetime.now() - datetime.fromisoformat(last) < timedelta(minutes=MIN_GAP_MINUTES):
        return 429, {"error": f"Portals were checked less than {MIN_GAP_MINUTES} minutes ago"}
    threading.Thread(target=scheduler.run_all, daemon=True).start()
    return 202, {"message": "Portal check started"}


def handle(method, path, params, local=True):
    """Returns (HTTP status, data). Clients are not local and cannot use the backend page's requests."""
    try:
        if (method, path) == ("POST", "/api/refresh"):
            return refresh()
        if local and (method, path) == ("POST", "/api/test-alert"):
            with closing(connect()) as db:
                return 200, test_alert(db)
        if local and (method, path) == ("POST", "/api/email-setup"):
            return 200, email_setup(params)
        if local and (method, path) == ("POST", "/api/google-setup"):
            return 200, google_setup(params)
        if method == "GET":
            if path == "/api":
                return 200, GUIDE
            with closing(connect()) as db:
                if path == "/api/tenders":
                    return 200, list_tenders(db, params)
                if path.startswith("/api/tenders/"):
                    return 200, get_tender(db, path.removeprefix("/api/tenders/"))
                if path == "/api/stats":
                    return 200, stats(db)
                if path == "/api/alerts":
                    return 200, alerts(db, params, local)
                if local and path == "/api/backend":
                    return 200, backend(db)
                if path == "/api/sources":
                    return 200, sources(db)
        raise ApiError(404, "No such endpoint. See /api for the list.")
    except ApiError as error:
        return error.status, {"error": str(error)}
