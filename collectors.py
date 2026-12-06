"""Reads tenders from each portal. Every collector returns a list of tender records."""
import html
import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime

# GePNIC portals (central and state). They all run the same NIC software.
NIC_PORTALS = {
    "cppp": ("CPPP", "https://eprocure.gov.in/eprocure/app"),
    "etenders": ("eTenders", "https://etenders.gov.in/eprocure/app"),
    "assam": ("Assam", "https://assamtenders.gov.in/nicgep/app"),
    "coalindia": ("Coal India", "https://coalindiatenders.nic.in/nicgep/app"),
    "defence": ("Defence", "https://defproc.gov.in/nicgep/app"),
    "delhi": ("Delhi", "https://govtprocurement.delhi.gov.in/nicgep/app"),
    "haryana": ("Haryana", "https://etenders.hry.nic.in/nicgep/app"),
    "himachal": ("Himachal Pradesh", "https://hptenders.gov.in/nicgep/app"),
    "jk": ("Jammu & Kashmir", "https://jktenders.gov.in/nicgep/app"),
    "jharkhand": ("Jharkhand", "https://jharkhandtenders.gov.in/nicgep/app"),
    "kerala": ("Kerala", "https://etenders.kerala.gov.in/nicgep/app"),
    "mp": ("Madhya Pradesh", "https://mptenders.gov.in/nicgep/app"),
    "maharashtra": ("Maharashtra", "https://mahatenders.gov.in/nicgep/app"),
    "odisha": ("Odisha", "https://tendersodisha.gov.in/nicgep/app"),
    "punjab": ("Punjab", "https://eproc.punjab.gov.in/nicgep/app"),
    "rajasthan": ("Rajasthan", "https://eproc.rajasthan.gov.in/nicgep/app"),
    "tamilnadu": ("Tamil Nadu", "https://tntenders.gov.in/nicgep/app"),
    "up": ("Uttar Pradesh", "https://etender.up.nic.in/nicgep/app"),
    "uttarakhand": ("Uttarakhand", "https://uktenders.gov.in/nicgep/app"),
    "westbengal": ("West Bengal", "https://wbtenders.gov.in/nicgep/app"),
}
CENTRAL_PORTALS = {"cppp", "etenders", "coalindia", "defence"}
SOURCE_NAMES = {"gem_cppp": "GeM CPPP list", "worldbank": "World Bank",
                **{key: name for key, (name, _) in NIC_PORTALS.items()}}


class SourceProblem(Exception):
    """status is 'down', 'blocked' or 'error'."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def fetch(url, timeout=30):
    request = urllib.request.Request(url, headers={"User-Agent": "TenderAlert/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            page, final_url = response.read().decode("utf-8", "ignore"), response.url
    except (OSError, urllib.error.URLError) as error:
        raise SourceProblem("down", f"Could not open the portal: {error}") from error
    if "Announcement.html" in final_url:
        raise SourceProblem("down", "Portal is showing a notice page")
    if "/TSPD/" in page:
        raise SourceProblem("blocked", "Portal is asking for a CAPTCHA")
    return page


def clean(fragment):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", fragment))).strip()


def to_iso(text, fmt):
    return datetime.strptime(text, fmt).isoformat(timespec="minutes")


def good_rows(rows, read):
    """Reads each row, leaving out any with a missing or unreadable part."""
    for row in rows:
        try:
            record = read(row)
        except (ValueError, IndexError, KeyError):
            continue
        if record:
            yield record


def read_gem_row(row):
    cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
    link = re.search(r"<a href='([^']+)'[^>]*>(.*?)</a>/?(.*)", cells[3], re.S)
    if not link:
        return None
    url, title, rest = link.groups()
    ref_no, _, tender_id = clean(rest).rpartition("/")
    offices = clean(cells[4]).split("||")
    return {
        "tender_id": tender_id, "ref_no": ref_no or tender_id, "title": clean(title),
        "organisation": offices[0], "offices": offices[::-1],
        "published_at": to_iso(clean(cells[2]), "%d-%B-%Y %I:%M:%S %p"),
        "closing_at": to_iso(clean(cells[0]), "%d-%B-%Y %I:%M:%S %p"),
        "url": html.unescape(url),
    }


def parse_gem(page):
    body = page.split("<tbody>", 1)[-1].split("</tbody>", 1)[0]
    return good_rows(re.findall(r"<tr>(.*?)</tr>", body, re.S), read_gem_row)


def collect_gem(full):
    """Newest first. A full read covers every page; a quick one covers the first 3."""
    records, page_no, last_page = [], 1, 1
    while page_no <= last_page:
        path = "" if page_no == 1 else f"/{page_no}"
        page = fetch(f"https://gem.gov.in/cppp{path}?order_by=pdate&type=desc")
        found = list(parse_gem(page))
        if not found:
            raise SourceProblem("error", f"No tenders found on page {page_no}; the layout may have changed")
        records += found
        total = re.search(r"Showing.*?of\s*<span>\s*(\d+)", page, re.S)
        pages = -(-int(total.group(1)) // 10) if total else 1
        last_page = pages if full else min(pages, 3)
        page_no += 1
        time.sleep(1.5)
    return records


def read_nic_row(row):
    cells = [clean(cell) for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
    return {"title": re.sub(r"^\d+\.\s*", "", cells[0]), "ref_no": cells[1],
            "closing_at": to_iso(cells[2], "%d-%b-%Y %I:%M %p")}


def parse_nic(page):
    table = page[page.index('id="activeTenders"'):].split("</table>", 1)[0]
    return good_rows(re.findall(r"<tr[^>]*>(.*?)</tr>", table, re.S), read_nic_row)


def collect_nic(source):
    name, url = NIC_PORTALS[source]
    page = fetch(url)
    if 'id="activeTenders"' not in page:
        raise SourceProblem("error", "Latest tender list not found; the layout may have changed")
    # Tender links on these pages expire with the session, so link to the portal itself.
    state = None if source in CENTRAL_PORTALS else name
    records = [{**record, "organisation": f"{name} portal", "url": url, "state": state} for record in parse_nic(page)]
    if not records:
        raise SourceProblem("error", "No tenders found in the list; the layout may have changed")
    return records


def parse_worldbank(data):
    for notice in data["procnotices"]:
        deadline = notice.get("submission_deadline_date")
        if notice["notice_type"] == "Contract Award" or not deadline:
            continue
        hour = notice.get("submission_deadline_time") or ""
        yield {
            "tender_id": notice["id"], "ref_no": notice.get("bid_reference_no") or notice["id"],
            "title": clean(notice.get("bid_description") or notice["project_name"]),
            "organisation": clean(notice.get("contact_organization") or "") or "World Bank project",
            "project": notice["project_name"],
            "offices": [notice.get("contact_organization"), notice.get("contact_address")],
            "published_at": to_iso(notice["noticedate"], "%d-%b-%Y"),
            "closing_at": deadline[:10] + "T" + (hour if re.fullmatch(r"\d\d:\d\d", hour) else "23:59"),
            "url": "https://projects.worldbank.org/en/projects-operations/procurement-detail/" + notice["id"],
        }


def collect_worldbank(full):
    return list(parse_worldbank(json.loads(fetch(
        "https://search.worldbank.org/api/v2/procnotices?format=json"
        f"&rows={500 if full else 100}&project_ctry_name=India&srt=noticedate&order=desc", timeout=60))))


def collect(source, full=False):
    if source == "gem_cppp":
        return collect_gem(full)
    if source == "worldbank":
        return collect_worldbank(full)
    return collect_nic(source)
