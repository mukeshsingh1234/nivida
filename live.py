"""Gives clients a live, password-protected link to the dashboard for as long as this runs."""
import re
import subprocess
import threading
from pathlib import Path

import server

dashboard = server.start()
if dashboard:
    threading.Thread(target=dashboard.serve_forever, daemon=True).start()

tunnel = subprocess.Popen(
    [Path(__file__).with_name("tools") / "cloudflared.exe", "tunnel", "--no-autoupdate",
     "--url", f"http://127.0.0.1:{server.CLIENT_PORT}"],
    stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
try:
    for line in tunnel.stderr:
        link = re.search(r"https://[a-z0-9]+(?:-[a-z0-9]+)+\.trycloudflare\.com", line)
        if link:
            Path(__file__).with_name("live_link.txt").write_text(link.group() + "\n", encoding="utf-8")
            print(f"\nLive link: {link.group()}\n\nPeople log in with Google or their own email. Until login is set up on the backend page,\n"
                  f"they need the user name {server.CLIENT_USER} and the client_password from settings.json.\n\n"
                  "Keep this window open. Closing it stops the link.", flush=True)
        elif " ERR " in line:
            print(line.strip(), flush=True)
finally:
    tunnel.terminate()
