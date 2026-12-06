"""Run with: python -m unittest. Uses a temporary database, never tenders.db."""
import base64
import json
import re
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import accounts
import api
import notifier
import processor
import server


def tender(title, days, **extra):
    closing_at = (datetime.now() + timedelta(days=days)).isoformat(timespec="minutes")
    return {"title": title, "ref_no": title, "organisation": "PWD", "closing_at": closing_at,
            "published_at": "2020-01-01T00:00", "url": "https://example.com", **extra}


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        patch = mock.patch.object(processor, "DB_PATH", Path(folder.name) / "test.db")
        patch.start()
        cls.addClassCleanup(patch.stop)
        settings = mock.patch.object(notifier, "SETTINGS", Path(folder.name) / "settings.json")  # never the real one
        settings.start()
        cls.addClassCleanup(settings.stop)
        db = processor.connect()
        processor.process(db, "worldbank", [
            tender("Road in Patna", 3), tender("Mumbai-Ahmedabad rail 100%", 20), tender("Office chairs", 40),
            tender("Old bridge in Patna", -5)])
        db.close()
        cls.server = server.Server(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def call(self, path, method="GET", port=None, body=None, **headers):
        request = urllib.request.Request(f"http://127.0.0.1:{port or self.server.server_port}{path}", method=method, headers=headers,
                                         data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(request) as response:
                self.cookie = response.headers.get("Set-Cookie")
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read() or "null")

    def titles(self, query):
        status, data = self.call("/api/tenders?" + query)
        self.assertEqual(status, 200, data)
        return [t["title"] for t in data["tenders"]]

    def test_filters(self):
        road, rail, chairs, old = "Road in Patna", "Mumbai-Ahmedabad rail 100%", "Office chairs", "Old bridge in Patna"
        for query, expected in {
            "": [road, rail, chairs], "closed=true": [old, road, rail, chairs], "q=PATNA": [road], "q=100%25": [rail],
            "state=bihar": [road], "state=Gujarat": [rail], "state=Maharashtra": [rail], "state=unknown": [chairs],
            "category=railway": [rail], "closing_within=7": [road], "closing_before=2000-01-01": [], "new=true": [],
            "source=world+bank": [road, rail, chairs], "source=CPPP": [], "sort=title&order=desc": [road, chairs, rail],
            "limit=2": [road, rail], "limit=2&page=2": [chairs], "limit=all": [road, rail, chairs],
        }.items():
            with self.subTest(query):
                self.assertEqual(self.titles(query), expected)

    def test_total_ignores_paging(self):
        self.assertEqual(self.call("/api/tenders?limit=1")[1]["total"], 3)

    def test_bad_requests(self):
        for query in ("limit=0", "limit=abc", "page=-1", "sort=fingerprint;drop", "order=up", "closing_before=soon", "stat=Bihar"):
            with self.subTest(query):
                status, data = self.call("/api/tenders?" + query)
                self.assertEqual(status, 400)
                self.assertIn("error", data)

    def test_one_tender(self):
        first = self.call("/api/tenders")[1]["tenders"][0]
        self.assertEqual(self.call("/api/tenders/" + first["fingerprint"]), (200, first))
        self.assertEqual(self.call("/api/tenders/missing")[0], 404)

    def test_stats_and_sources(self):
        data = self.call("/api/stats")[1]
        self.assertEqual((data["active"], data["closing_in_7_days"], data["new_this_week"]), (3, 1, 0))
        self.assertEqual(data["by_state"], {"Bihar": 1, "Gujarat": 1, "Maharashtra": 1, "Unknown": 1})
        self.assertIn({"World Bank": "ok"}, [{s["name"]: s["status"]} for s in self.call("/api/sources")[1]["sources"]])

    def test_alerts(self):
        self.assertEqual(self.call("/api/alerts")[1]["count"], 0)  # the first check never alerts
        db = processor.connect()
        self.addCleanup(db.close)
        self.addCleanup(lambda: (db.execute("DELETE FROM tenders WHERE title = 'New solar plant'"), db.execute("DELETE FROM alerts"), db.commit()))
        processor.process(db, "worldbank", [tender("New solar plant", 9), tender("New solar plant", 5), tender("Old bridge in Patna", -3)],
                          ["dashboard"])
        data = self.call("/api/alerts")[1]
        self.assertEqual([(a["event"], a["title"]) for a in data["alerts"]], [("new", "New solar plant")])
        self.assertEqual(self.call(f"/api/alerts?after={data['latest']}")[1]["count"], 0)
        self.assertEqual(self.call("/api/test-alert", "POST")[0], 200)
        self.assertEqual(self.call(f"/api/alerts?after={data['latest']}")[1]["count"], 1)
        self.assertEqual(api.handle("GET", "/api/alerts", {}, local=False)[1]["count"], 1)  # clients never see tests
        self.assertEqual(api.handle("POST", "/api/test-alert", {}, local=False)[0], 404)
        self.assertEqual(api.handle("GET", "/api/backend", {}, local=False)[0], 404)
        self.assertEqual(self.call("/api/backend")[1]["alerts"], 1)

    def test_refresh(self):
        with mock.patch.object(api.scheduler, "run_all") as run_all:
            self.assertEqual(self.call("/api/refresh", "POST")[0], 429)
            with mock.patch.object(api, "MIN_GAP_MINUTES", 0):
                self.assertEqual(self.call("/api/refresh", "POST")[0], 202)
            with api.scheduler.lock:
                self.assertEqual(self.call("/api/refresh", "POST")[0], 409)
            self.assertEqual(self.call("/api/refresh", "POST", Origin="https://other.example")[0], 403)
            self.assertEqual(run_all.call_count, 1)

    def test_other_hosts_and_paths(self):
        self.assertEqual(self.call("/api/tenders", Host="other.example")[0], 403)
        self.assertEqual(self.call("/api/nothing")[0], 404)
        self.assertEqual(self.call("/api")[0], 200)


    def test_client_login(self):
        client = server.Server(("127.0.0.1", 0), server.ClientHandler)
        threading.Thread(target=client.serve_forever, daemon=True).start()
        self.addCleanup(client.server_close)
        self.addCleanup(client.shutdown)

        def status(login, host="demo.example"):
            token = base64.b64encode(login.encode()).decode()
            return self.call("/api/stats", port=client.server_port, Host=host, Authorization="Basic " + token)[0]

        self.assertEqual(status("client:"), 401)  # no password set: nobody gets in
        with mock.patch.object(server.ClientHandler, "password", "secret"):
            self.assertEqual(status("client:secret"), 200)
            self.assertEqual(status("client:wrong"), 401)
            self.assertEqual(self.call("/", port=client.server_port)[0], 401)
            self.assertEqual(self.call("/api/stats", port=client.server_port, Host="localhost")[0], 401)

    def test_email_login_and_alerts(self):
        client = server.Server(("127.0.0.1", 0), server.ClientHandler)
        threading.Thread(target=client.serve_forever, daemon=True).start()
        self.addCleanup(client.server_close)
        self.addCleanup(client.shutdown)
        sent = []
        notifier.SETTINGS.write_text('{"email": "owner@example.com", "app_password": "x"}')
        self.addCleanup(notifier.SETTINGS.unlink)

        def mail(to, subject, body, settings=None):
            sent.append((to, subject, body))

        def get(path, **headers):
            return self.call(path, port=client.server_port, **headers)[0]

        def post(path, body, **headers):
            return self.call(path, "POST", port=client.server_port, body=body, **headers)[0]

        with mock.patch.object(accounts, "send_email", mail), mock.patch.object(notifier, "send_email", mail):
            self.assertEqual(get("/api/tenders"), 401)
            for bad in ("", "nobody", "a@b", "a@example.com\nBcc: c@example.com"):
                self.assertEqual(post("/api/login-code", {"email": bad}), 400, bad)
            ravi = "ravi@example.com"
            self.assertEqual(post("/api/login-code", {"email": " Ravi@Example.com "}), 200)
            self.assertEqual(post("/api/login-code", {"email": ravi}), 429)
            self.assertEqual(sent[0][0], ravi)
            code = re.search(r"\d{6}", sent[0][1]).group()
            self.assertEqual(post("/api/login", {"email": ravi, "code": "000000" if code != "000000" else "111111"}), 401)
            self.assertEqual(post("/api/login", {"email": "other@example.com", "code": code}), 401)
            self.assertEqual(post("/api/login", {"email": ravi, "code": code}), 200)
            self.assertIn("HttpOnly; SameSite=Lax; Secure", self.cookie)
            cookie = self.cookie.split(";")[0]
            self.assertEqual(post("/api/login", {"email": ravi, "code": code}), 401)  # a code works once
            self.assertEqual(get("/api/tenders", Cookie=cookie), 200)
            self.assertEqual(get("/api/backend", Cookie=cookie), 404)
            self.assertEqual(post("/api/email-setup", {"email": ravi, "app_password": "x"}, Cookie=cookie), 404)
            self.assertEqual(post("/api/me", {"state": "Atlantis", "alerts_on": True}, Cookie=cookie), 400)
            self.assertEqual(post("/api/me", {"state": "Bihar", "category": "", "alerts_on": True}, Cookie=cookie), 200)

            db = processor.connect()
            self.addCleanup(db.close)
            self.addCleanup(lambda: (db.execute("DELETE FROM tenders WHERE ref_no LIKE 'mail%'"),
                                     db.execute("DELETE FROM alerts"), db.commit()))
            processor.process(db, "worldbank", [tender("School in Patna", 9, ref_no="mail1"),
                                                tender("School in Pune", 9, ref_no="mail2")], ["dashboard"])
            del sent[:]
            with mock.patch.object(notifier, "send_email", side_effect=OSError("offline")):
                self.assertEqual(notifier.send_alerts(db), 0)
            self.assertEqual(notifier.send_alerts(db), 1)  # tried again
            self.assertEqual(notifier.send_alerts(db), 0)  # and never sent twice
            self.assertEqual([m[0] for m in sent], [ravi])
            self.assertIn("School in Patna", sent[0][2])
            self.assertNotIn("Pune", sent[0][2])

            self.assertEqual(post("/api/logout", {}, Cookie=cookie), 200)
            self.assertEqual(get("/api/tenders", Cookie=cookie), 401)

    def test_google_login(self):
        client = server.Server(("127.0.0.1", 0), server.ClientHandler)
        threading.Thread(target=client.serve_forever, daemon=True).start()
        self.addCleanup(client.server_close)
        self.addCleanup(client.shutdown)
        client_id = "123-abc.apps.googleusercontent.com"
        good = {"aud": client_id, "iss": "https://accounts.google.com", "email": "Sita@Gmail.com",
                "email_verified": "true", "exp": str(int(accounts.time.time()) + 600)}

        def post(path, body, **headers):
            return self.call(path, "POST", port=client.server_port, body=body, **headers)[0]

        def google_says(info):
            reply = mock.MagicMock()
            reply.__enter__.return_value.read.return_value = json.dumps(info).encode()
            return mock.patch.object(accounts, "urlopen", return_value=reply)

        self.assertEqual(post("/api/google-login", {"credential": "x"}), 401)  # not set up: needs the client password
        self.assertEqual(api.handle("POST", "/api/google-setup", {"client_id": "nonsense"})[0], 400)
        self.assertEqual(api.handle("POST", "/api/google-setup", {"client_id": client_id}, local=False)[0], 404)
        self.assertEqual(api.handle("POST", "/api/google-setup", {"client_id": client_id})[0], 200)
        self.addCleanup(notifier.SETTINGS.unlink)
        self.assertEqual(self.call("/api/login-options", port=client.server_port)[1]["google_client_id"], client_id)
        self.assertEqual(self.call("/api/tenders", port=client.server_port)[0], 401)
        for bad in ({**good, "aud": "other.apps.googleusercontent.com"}, {**good, "email_verified": "false"},
                    {**good, "iss": "evil.example"}, {**good, "exp": "1"}):
            with google_says(bad):
                self.assertEqual(post("/api/google-login", {"credential": "token"}), 401, bad)
        with mock.patch.object(accounts, "urlopen", side_effect=OSError("offline")):
            self.assertEqual(post("/api/google-login", {"credential": "token"}), 401)
        with google_says(good):
            self.assertEqual(post("/api/google-login", {"credential": "token"}), 200)
        cookie = self.cookie.split(";")[0]
        self.assertEqual(self.call("/api/tenders", port=client.server_port, Cookie=cookie)[0], 200)
        self.assertEqual(self.call("/api/me", port=client.server_port, Cookie=cookie)[1]["email"], "sita@gmail.com")

        # New tenders are emailed to the Gmail she logged in with, once email sending is set up.
        notifier.SETTINGS.write_text(json.dumps({**notifier.read_settings(), "email": "owner@example.com", "app_password": "x"}))
        sent = []
        db = processor.connect()
        self.addCleanup(db.close)
        self.addCleanup(lambda: (db.execute("DELETE FROM tenders WHERE ref_no = 'gmail1'"), db.execute("DELETE FROM alerts"),
                                 db.execute("DELETE FROM users"), db.commit()))
        db.execute("DELETE FROM users WHERE email != 'sita@gmail.com'")
        processor.process(db, "worldbank", [tender("Hospital in Patna", 9, ref_no="gmail1")], ["dashboard"])
        with mock.patch.object(notifier, "send_email", lambda to, subject, body: sent.append((to, body))):
            self.assertEqual(notifier.send_alerts(db), 1)
        self.assertEqual(sent[0][0], "sita@gmail.com")
        self.assertIn("Hospital in Patna", sent[0][1])

    def test_code_guessing_is_limited(self):
        db = processor.connect()
        self.addCleanup(db.close)
        db.execute("INSERT INTO login_codes (email, code_hash, created) VALUES (?,?,?)",
                   ("guess@example.com", accounts.digest("guess@example.com", "123456"), accounts.time.time()))
        db.commit()
        for _ in range(5):
            self.assertEqual(accounts.log_in(db, {"email": "guess@example.com", "code": "999999"})[0], 401)
        self.assertEqual(accounts.log_in(db, {"email": "guess@example.com", "code": "123456"})[0], 401)


if __name__ == "__main__":
    unittest.main()
