"""Saves new tenders once, with a category, and queues alerts for them."""
import hashlib
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from states import find_state

DB_PATH = Path(__file__).with_name("tenders.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tenders (
  fingerprint   TEXT PRIMARY KEY,
  source        TEXT NOT NULL,
  tender_id     TEXT,
  ref_no        TEXT NOT NULL,
  title         TEXT NOT NULL,
  organisation  TEXT,
  category      TEXT NOT NULL,
  published_at  TEXT,
  closing_at    TEXT,
  url           TEXT,
  first_seen_at TEXT NOT NULL,
  state         TEXT,
  state_basis   TEXT
);
CREATE TABLE IF NOT EXISTS alerts (
  fingerprint TEXT NOT NULL REFERENCES tenders,
  channel     TEXT NOT NULL,
  event       TEXT NOT NULL,
  status      TEXT NOT NULL DEFAULT 'pending',
  attempts    INTEGER NOT NULL DEFAULT 0,
  sent_at     TEXT,
  created_at  TEXT,
  PRIMARY KEY (fingerprint, channel, event)
);
CREATE TABLE IF NOT EXISTS runs (
  id         INTEGER PRIMARY KEY,
  source     TEXT NOT NULL,
  started_at TEXT NOT NULL,
  status     TEXT NOT NULL,
  new_count  INTEGER NOT NULL DEFAULT 0,
  error      TEXT
);
CREATE TABLE IF NOT EXISTS users (
  email      TEXT PRIMARY KEY,
  state      TEXT NOT NULL DEFAULT '',
  category   TEXT NOT NULL DEFAULT '',
  alerts_on  INTEGER NOT NULL DEFAULT 1,
  last_alert INTEGER NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS login_codes (
  id        INTEGER PRIMARY KEY,
  email     TEXT NOT NULL,
  code_hash TEXT NOT NULL,
  created   REAL NOT NULL,
  tries     INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  email      TEXT NOT NULL,
  expires    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_source ON runs (source, id);
"""

# Checked in order; the first match wins.
RULES = [
    ("Defence", r"aircraft|air force|defence|army|navy|naval|aeronautics"),
    ("Railway", r"railways?|rail|locos?|metro"),
    ("Water", r"sewer|dam|irrigation|water (?:supply|treatment|resources)"),
    ("Road & Construction", r"road|highway|nh-?\d+\w*|bridge|construction|civil works?|renovation|building"),
    ("Medical", r"hospital|medical|medicine|surgical|health"),
    ("IT & Software", r"software|computers?|servers?|network|website|data cent(?:re|er)|information system|e-mobility portal"),
    ("Power & Electrical", r"electrical|transformer|cable|solar|substation|electricity|ntpc|boiler"),
    ("Oil & Gas", r"petroleum|oil|gas|refinery|indianoil|mopng"),
    ("Manpower & Security", r"manpower|security guards?|housekeeping"),
    ("Consultancy", r"consultancy|consultant|supervision"),
]


def now():
    return datetime.now().isoformat(timespec="seconds")


def connect():
    db = sqlite3.connect(DB_PATH, timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    if "state" not in [column["name"] for column in db.execute("PRAGMA table_info(tenders)")]:
        db.executescript("ALTER TABLE tenders ADD COLUMN state TEXT; ALTER TABLE tenders ADD COLUMN state_basis TEXT;")
    if "created_at" not in [column["name"] for column in db.execute("PRAGMA table_info(alerts)")]:
        db.execute("ALTER TABLE alerts ADD COLUMN created_at TEXT")
    return db


def fingerprint(t):
    text = re.sub(r"\W+", "", t["title"] + t["ref_no"]).lower()
    return hashlib.sha256(text.encode()).hexdigest()


def classify(title, organisation=""):
    for text in (title, organisation):
        for name, words in RULES:
            if re.search(rf"\b(?:{words})\b", text, re.I):
                return name
    return "Other"


def categorise(t):
    # Railways buys everything from bolts to medicines; its portal address shows which tenders are purchases.
    if "ireps.gov.in/ireps/supply/" in (t.get("url") or ""):
        return "Railway Supplies"
    if t.get("organisation") == "Ministry of Railways":
        return "Railway"
    return classify(t["title"], t.get("organisation") or "")


def process(db, source, records, channels=()):
    first_run = not db.execute("SELECT 1 FROM runs WHERE source=? AND status='ok'", (source,)).fetchone()
    new_count, done = 0, set()
    for t in records:
        fp = fingerprint(t)
        if fp in done:
            continue  # listed twice; the first entry is the newest
        done.add(fp)
        old = db.execute("SELECT source, closing_at FROM tenders WHERE fingerprint=?", (fp,)).fetchone()
        if old is None:
            db.execute(
                "INSERT INTO tenders (fingerprint, source, tender_id, ref_no, title, organisation, category,"
                " published_at, closing_at, url, first_seen_at, state, state_basis) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (fp, source, t.get("tender_id"), t["ref_no"], t["title"], t.get("organisation"),
                 categorise(t), t.get("published_at"), t["closing_at"],
                 t.get("url"), now(), *find_state(t)))
            new_count += 1
            event = "new"
        elif old["closing_at"] != t["closing_at"] and (source != "gem_cppp" or old["source"] == "gem_cppp"):
            # GeM's copy can be out of date, so it never overrides the official portal.
            db.execute("UPDATE tenders SET closing_at=?, source=? WHERE fingerprint=?", (t["closing_at"], source, fp))
            event = "date:" + t["closing_at"]
        else:
            continue
        if not first_run and t["closing_at"] > now():  # no alerts for tenders that have closed
            for channel in channels:
                add_alert(db, fp, channel, event)
    record_run(db, source, "ok", new_count)
    return new_count


def add_alert(db, fp, channel, event):
    # The dashboard shows its alerts straight away; emails wait until they are sent.
    db.execute("INSERT OR IGNORE INTO alerts (fingerprint, channel, event, status, created_at) VALUES (?,?,?,?,?)",
               (fp, channel, event, "sent" if channel == "dashboard" else "pending", now()))


def record_run(db, source, status, new_count=0, error=None):
    db.execute("INSERT INTO runs (source, started_at, status, new_count, error) VALUES (?,?,?,?,?)",
               (source, now(), status, new_count, error))
    db.commit()
