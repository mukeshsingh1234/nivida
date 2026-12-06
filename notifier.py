"""Sends email: login codes, and new tenders to everyone who has logged in."""
import json
import smtplib
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

from processor import now

SETTINGS = Path(__file__).with_name("settings.json")
MAIL_ERRORS = (OSError, smtplib.SMTPException)
MOST_PER_EMAIL = 50


def read_settings():
    return json.loads(SETTINGS.read_text(encoding="utf-8-sig")) if SETTINGS.exists() else {}


def load_settings():
    """Returns None until the sender's email is set up on the backend page."""
    settings = read_settings()
    return settings if settings.get("email") and settings.get("app_password") else None


def google_client_id():
    """The OAuth Client ID for "Sign in with Google", or "" until it is set up on the backend page."""
    return str(read_settings().get("google_client_id", "")).strip()


def set_google(client_id):
    SETTINGS.write_text(json.dumps({**read_settings(), "google_client_id": client_id}, indent=2, ensure_ascii=False),
                        encoding="utf-8")


def send_email(to, subject, body, settings=None):
    settings = settings or load_settings()
    message = EmailMessage()
    message["Subject"], message["From"], message["To"] = subject, f"Tender Alerts <{settings['email']}>", to
    message.set_content(body)
    host, password = settings.get("smtp_host", "smtp.gmail.com"), settings["app_password"].replace(" ", "")
    try:
        with smtplib.SMTP_SSL(host, settings.get("smtp_port", 465), timeout=30) as smtp:
            smtp.login(settings["email"], password)
            smtp.send_message(message)
    except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, TimeoutError, ConnectionError):
        # Some networks and antivirus programs break port 465; port 587 often still works.
        with smtplib.SMTP(host, 587, timeout=30) as smtp:
            smtp.starttls()
            smtp.login(settings["email"], password)
            smtp.send_message(message)


def set_up(email, app_password):
    """Saves the sender's email, but only after a test email has been sent with it."""
    settings = {**read_settings(), "email": email, "app_password": app_password}
    send_email(email, "Tender alerts are ready", "Your tender dashboard can now send login codes and alerts.", settings)
    SETTINGS.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")


def describe(t):
    heading = "NEW TENDER" if t["event"] == "new" else "LAST DATE CHANGED"
    closes = datetime.fromisoformat(t["closing_at"]).strftime("%d %b %Y, %I:%M %p")
    return (f"{heading}: {t['category']}\n{t['title']}\nDepartment: {t['organisation']}\nState: {t['state'] or 'Not given'}\n"
            f"Last date: {closes}\nReference: {t['ref_no']}\n{t['url']}\n")


def wanted(user, t):
    return ((not user["state"] or user["state"] in (t["state"] or "").split(", "))
            and (not user["category"] or user["category"] == t["category"]))


def send_alerts(db):
    """One email per person with the alerts since their last one. A failed email is tried again at the next check."""
    if not load_settings():
        return 0
    sent = 0
    for user in db.execute("SELECT * FROM users").fetchall():
        fresh = db.execute("SELECT a.rowid AS id, a.event, t.* FROM alerts a JOIN tenders t USING (fingerprint)"
                           " WHERE a.channel = 'dashboard' AND a.rowid > ? AND a.event NOT LIKE 'test%'"
                           " AND t.closing_at > ? ORDER BY a.rowid", (user["last_alert"], now())).fetchall()
        matches = [t for t in fresh if user["alerts_on"] and wanted(user, t)]
        if matches:
            subject = f"New tender: {matches[0]['category']}" if len(matches) == 1 else f"{len(matches)} tender alerts"
            body = "\n".join(describe(t) for t in matches[:MOST_PER_EMAIL])
            if len(matches) > MOST_PER_EMAIL:
                body += f"\nAnd {len(matches) - MOST_PER_EMAIL} more on the dashboard.\n"
            try:
                send_email(user["email"], subject,
                           body + "\nTo change or stop these emails, log in to the dashboard and open Alerts.\n")
            except MAIL_ERRORS as error:
                print(f"Alert email not sent, will retry: {error}", flush=True)
                continue
            sent += 1
        if fresh:
            db.execute("UPDATE users SET last_alert = ? WHERE email = ?", (fresh[-1]["id"], user["email"]))
            db.commit()
    return sent
