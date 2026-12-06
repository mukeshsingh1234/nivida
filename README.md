# Nivida: government tender alerts

*Nivida* (निविदा) is Hindi for "tender". Nivida checks Indian government tender portals every 10 minutes, saves every new tender, and shows it on a live dashboard. People who log in with their Google account or email get an email when a tender they care about appears.

**Demo:** https://mukeshsingh1234.github.io/nivida/
The demo is a copy of real tender data. It does not update automatically, and it has no login or alerts.

![Nivida dashboard](docs/screenshot.png)

---

## How to run it

You need **Python 3.10 or newer** on Windows. No other packages are needed: Nivida uses only Python's built-in libraries.

### 1. On your own computer only
Double-click **`start.bat`**.

- Dashboard: http://localhost:8765
- Backend: http://localhost:8765/backend

### 2. Give clients a live link
Double-click **`live_link.bat`**. A link like `https://something.trycloudflare.com` appears in the window. Send it to your clients.

- The link changes every time you run it again.
- It needs `tools/cloudflared.exe` ([download Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/)). It is not stored in this repository.

In both cases, **keep the black window open**. If it closes, portal checks, alerts and the live link all stop.

### 3. Turn on login and email alerts (once)
Open the backend page and follow its steps.

- **Email alerts and email login:** Turn on 2-Step Verification in a Gmail account, create an [App Password](https://myaccount.google.com/apppasswords), and enter the Gmail address and the 16-letter App Password.
- **Google login:** Create an OAuth Client ID ("Web application") in [Google Cloud](https://console.cloud.google.com/auth/clients), add your site's address under *Authorized JavaScript origins*, and paste the Client ID.

Until one of these is set up, the live link asks for the user name `client` and the `client_password` from `settings.json`.

### 4. If something looks wrong
Open the backend page. It shows which portals are working and which are down.

### Files you must never share
| File | Why |
|---|---|
| `settings.json` | Contains passwords |
| `tenders.db` | Contains the email addresses of people who logged in |

Both are listed in `.gitignore`, so they are never uploaded to GitHub.

---

## How the website works

```
 Government portals ──► collectors.py ──► processor.py ──► tenders.db (SQLite)
   (every 10 minutes,                                          │
    scheduler.py)                                              ▼
                                       notifier.py ◄──── api.py / accounts.py
                                     (email alerts)            │
                                                               ▼
                                                server.py (HTTP, ports 8765 / 8766)
                                                               │
                                        dashboard.html · login.html · backend.html
```

Everything runs in one Python process: the web server, the 10-minute portal checks and the email alerts.

### Frontend

The frontend is three plain HTML pages with their own CSS and JavaScript. There is no framework and no build step.

| Page | Address | What it does |
|---|---|---|
| `dashboard.html` | `/` | The main dashboard |
| `login.html` | `/login` | "Continue with Google" button and email-code login |
| `backend.html` | `/backend` | Owner's control panel (this computer only) |

**Dashboard features**
- **Summary cards:** open tenders, closing in 7 days, new this week, and saved.
- **Tenders closing each day:** a bar chart of the next 14 days. Click a day to see only its tenders.
- **Type of work:** 12 categories, for example Road & Construction, Railway, Medical, and IT & Software. Click one to filter.
- **Search and state filter:** searches the title, tender ID, reference number and department.
- **Tender list:** newest first or closing soonest. Each tender shows the days left, opens to show its details, and has *Open tender*, *Save* and *Share on WhatsApp* buttons.
- **Live alerts:** new tenders pop up on screen with a sound, and optionally as desktop notifications. The page checks for alerts every 10 seconds and reloads the list every 5 minutes.
- **Alerts panel:** logged-in users choose a state and type of work for their email alerts, or turn them off.
- **Where the tenders come from:** which portals are working, when they were last checked, and a *Check websites now* button.
- Saved tenders are kept in the browser (`localStorage`).

**Design:** dark theme with a gold accent, the Plus Jakarta Sans font, and the Nivida logo (`logo.svg`). The layout adapts to phones and respects the "reduce motion" setting.

### Backend

The backend is written in Python using only the standard library (`http.server`, `sqlite3`, `smtplib`, `urllib`).

| File | Role |
|---|---|
| `server.py` | Web server. Serves the pages and the API, and handles login cookies. |
| `api.py` | The JSON API: tenders, statistics, sources, alerts and backend actions |
| `accounts.py` | Login by email code or Google, sessions, and each user's alert choices |
| `scheduler.py` | Checks every portal every 10 minutes (8 at a time), then sends email alerts |
| `collectors.py` | Reads tenders from each portal |
| `processor.py` | Database, duplicate detection, categories and alerts |
| `states.py` | Works out a tender's state from place names in it |
| `notifier.py` | Settings, Gmail setup, and alert emails |
| `live.py` | Starts a Cloudflare tunnel for the client link |
| `make_demo.py` | Writes a static copy of the dashboard to `demo/` |
| `test_api.py` | Tests (`python -m unittest`) |

**Two ports**
- **8765:** for this computer only. No login, and it includes the backend page.
- **8766:** for clients and the internet. It always needs a login. Only this port is connected to the live link.

**Tender sources**
| Source | How it is read |
|---|---|
| GeM CPPP list (gem.gov.in/cppp) | HTML pages, newest first |
| World Bank procurement notices (India) | Official JSON API |
| CPPP, eTenders, Coal India, Defence and 16 state GePNIC portals | The "latest tenders" table on each portal's home page |
| GeM BidPlus | Not read automatically, because it needs a CAPTCHA |

Each portal is checked separately, so one broken portal does not stop the others. A portal that is down, shows a maintenance notice, or asks for a CAPTCHA is recorded as such and tried again at the next check. Several GePNIC portals recently moved to a new design, and their collector needs updating.

**How a tender is processed**
1. **Duplicates:** each tender gets a fingerprint from its title and reference number, so a tender listed on several portals is saved once.
2. **Category:** keyword rules sort it into one of 12 types of work.
3. **State:** found from the portal or from place names in the title and department. Places that exist in two states are ignored.
4. **Alert:** a new tender, or a change to its last date, creates an alert. The first check of a new portal never sends alerts.

**Database (SQLite, `tenders.db`)**
| Table | Contents |
|---|---|
| `tenders` | Every tender: title, reference, department, category, state, dates and link |
| `alerts` | New tenders and changed last dates |
| `runs` | Every portal check and its result |
| `users` | People who logged in, with their state, type of work and alert choices |
| `login_codes` | Email login codes (stored hashed) |
| `sessions` | Login sessions (stored hashed, valid for 30 days) |

**API** (open `/api` on a running server for the full list)
| Request | Returns |
|---|---|
| `GET /api/tenders` | Tenders, with filters: `q`, `state`, `category`, `organisation`, `source`, `closing_before`, `closing_within`, `new`, `closed`, `sort`, `order`, `page`, `limit` |
| `GET /api/tenders/{fingerprint}` | One tender |
| `GET /api/stats` | Totals, and open tenders by category and state |
| `GET /api/sources` | The state of each portal and the next check time |
| `GET /api/alerts?after=` | Alerts newer than a given alert |
| `POST /api/refresh` | Checks all portals now (at most once every 5 minutes) |
| `POST /api/login-code`, `POST /api/login` | Email-code login |
| `POST /api/google-login`, `GET /api/login-options` | Google login |
| `GET /api/me`, `POST /api/me`, `POST /api/logout` | The logged-in user's alert choices, and logging out |

These work on port 8765 only: `GET /api/backend`, `POST /api/email-setup`, `POST /api/google-setup` and `POST /api/test-alert`.

**Login and security**
- **Email login:** a 6-digit code is valid for 10 minutes and works once. Each code allows 5 tries. An address can get at most 5 codes an hour, and the server sends at most 60 codes an hour in total.
- **Google login:** Google's sign-in token is checked with Google. The token must be made for this site's Client ID and have a verified email.
- **Sessions:** login cookies are `HttpOnly`, `SameSite=Lax`, and `Secure` on the client port. Only a hash of each session is stored.
- **Other protections:** requests from other websites are refused, and pages cannot be shown inside another site's frame.

**Email alerts:** after every check, each user with alerts on gets one email listing the new tenders that match their state and type of work, up to 50. A failed email is tried again at the next check, and a tender is never emailed twice.

### Demo on GitHub Pages
`python make_demo.py` writes a static copy of the dashboard and its data to `demo/`. Pushing changes to `demo/` runs `.github/workflows/pages.yml`, which publishes it to GitHub Pages.

### Tests
```
python -m unittest
```
The tests use a temporary database and settings file, never the real ones.
