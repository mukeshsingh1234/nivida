"""Writes a shareable copy of the dashboard, with the current data, to the demo folder."""
import json
from pathlib import Path

from api import list_tenders, sources
from processor import connect
from server import PAGE

out = Path(__file__).with_name("demo")
out.mkdir(exist_ok=True)
page = PAGE.read_text(encoding="utf-8")
for old, new in [
    ('"/api/tenders?closed=true&limit=all"', '"tenders.json"'), ('"/api/sources"', '"sources.json"'),
    ("const LIVE = true;", "const LIVE = false;"),
    ("`Last checked ${day(last, true)}`", "`Demo with real tender data from ${day(last, true)}. It does not update automatically.`"),
    ("Dashboard server is not running. Open start.bat to start it.", "The demo data could not be loaded. Please reload the page."),
    ("</style>", ":root[data-theme=light] { color-scheme: light } :root[data-theme=dark] { color-scheme: dark }\n</style>"),
]:
    assert page.count(old) == 1, old
    page = page.replace(old, new)
page = page.replace('"/logo.svg"', '"logo.svg"')  # works in any folder
(out / "index.html").write_text(page, encoding="utf-8")
(out / "logo.svg").write_bytes(Path(__file__).with_name("logo.svg").read_bytes())
db = connect()
tenders = list_tenders(db, {"closed": "true", "limit": "all"})["tenders"]
(out / "tenders.json").write_text("{\"tenders\": [\n" + ",\n".join(json.dumps(t) for t in tenders) + "\n]}\n", encoding="utf-8")
(out / "sources.json").write_text(json.dumps({**sources(db), "checking": False}), encoding="utf-8")
