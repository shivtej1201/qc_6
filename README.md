# QC V6

Site quality checks that work the way a careful person would:

* **Every page** in the sitemap, every link, image and SEO signal on it (crawl engine proven at 300,000 pages in
  3 h 22 min).
* **Real visitors**: a sample covering every page type, opened in real Chromium by visitors who wait for the page,
  answer the cookie banner, read, scroll, then measure what a person experienced (speed, layout shift, accessibility,
  content that only appears after JavaScript, browser errors) and take a screenshot.
* **Journeys**: paths customers take, walked at a person's pace; never presses Submit or Pay.
* **Fixes**, not rows: one fix per root cause, in plain language (what's wrong, why it matters, how to fix, how we'll
  know), owned by a person, verified by the next check. Alerts to Slack/Teams, tickets in GitHub/Jira.
* **Insights**: health over time, fixes new / confirmed / back again per check, time to confirm a fix, page types
  ranked by open fixes, speed and stability per page type, visit outcomes, owners, journeys. Every number says what
  it's based on; every chart has a table view.
* **All pages**: every page of a check, filterable (answer, page type, indexable, canonical, open fixes), with what's
  new, gone or changed since the check before, CSV export, and any two checks side by side.
* **Link intelligence**: clicks from the home page, internal link strength (PageRank), pages too deep or unreachable
  from home, canonicals that point at broken, redirecting, noindex or chained pages, and near-duplicate main text.
* **Growth**: pages ranked by an opportunity score with an action (fix, grow, improve CTR, refresh content, add links,
  consolidate) and the reasons in words; Search Console queries close to page one and pages competing for one query.
  **Growth > All URLs** is the Search Console detail for every URL: each page of the latest check and each page
  Search Console knows, with HTTP status, clicks, impressions, CTR, average position, number of queries and the top
  query. Filter by "In search", "Crawled, no search data", "Not in the check" or "In search, not 200", find by address or
  title, sort any column, open a row for its queries and clicks day by day, and download the list as CSV
  (`GET /api/v2/sites/{id}/growth/urls`, `/growth/urls.csv`, `/growth/url?url=`).
  **Ask Google** (same tab) runs Search Console's URL Inspection on the next 100 URLs, pages with impressions first,
  then the check's indexable pages: indexed or not and why, Google's canonical against yours, last crawl. Google
  allows about 2,000 a day per property; QC stays under `QC6_GSC_INSPECT_PER_DAY` (default 2000) and asks again after
  `QC6_GSC_INSPECT_AGAIN_DAYS` (default 7) (`POST /api/v2/sites/{id}/growth/inspect`). The worker also asks on its
  own once a day per site, up to `QC6_GSC_INSPECT_AUTO` (default 1000; 0 turns it off; site setting
  `auto_inspect: false` skips a site), leaving the rest of the day's allowance for the button.
  Addresses that differ only by a trailing slash, host case or `#fragment` count as one URL (`qc_url_key()`).
  **Growth > Overview** is Search Console in detail for the synced window (site setting `gsc_days`, 7 to 480, default
  28) against the same number of days just before: clicks, impressions, CTR and average position with their change, a
  day-by-day chart of either (this period and the one before), devices, countries, search type (web, image, video,
  news), queries by position band, branded against other queries (site setting `brand_terms`), queries and pages
  gaining and losing clicks, new and gone queries, and the sitemaps Google has with their errors and warnings
  (`GET /api/v2/sites/{id}/growth/overview`). **Growth > All queries** lists every query with its change, the pages
  shown for it (a hint when more than one ranks in the top 20), filters (top 3, page 1, positions 4 to 15, page 2,
  gaining, losing, new, gone, branded, non-branded), search, sort and CSV (`/growth/queries`, `/growth/queries.csv`,
  `/growth/query?query=`). All URLs gains a Change column. If the detail calls fail, the main sync still counts and
  the reason is shown.
* **Settings** (More tools > Settings): every site option on one screen (name, sitemap, speed preset and requests a
  second, page limits, timeouts, retries, visitors, cookie banner, Search Console property, GA4, days per sync, brand
  terms, daily URL Inspection on/off and its limit, striking-distance and cannibalisation thresholds), plus server
  options the owner of the first workspace can change without a restart: Search Console sync age and inspection
  allowances, link reuse, embeddings, PageSpeed Insights, Nu/LanguageTool addresses, AI provider and model, backlink
  service, kept HTML and data, sign-up domains and role. A value saved here wins over the `QC6_` environment variable
  within a minute; Reset brings the environment value back. Keys, passwords and sign-in settings stay in the
  environment (`GET`/`PUT /api/v2/server-settings`, audited as `server.settings`).
* **Technical SEO cross-checks** (each a fix like any other):
  `LINK_TO_NON_CANONICAL` (internal links to a page whose canonical is another address), `LINK_TO_NOINDEX`,
  `PARAMETER_URL_INDEXABLE` (addresses with parameters that are indexable and canonical to themselves; pagination
  parameters are left alone), `LCP_IMAGE_LAZY` (the real-visitor check finds the main, LCP, image lazy-loaded),
  and Search Console against the crawl: `SEARCH_PAGE_NOT_OK` (a page with impressions is broken, redirected, noindex
  or canonical elsewhere), `SITEMAP_PAGE_NO_IMPRESSIONS` (indexable sitemap pages with no impressions in 14+ synced
  days), `GOOGLE_NOT_INDEXED` and `GOOGLE_OTHER_CANONICAL` (from URL Inspection). Each check syncs Search Console first
  when the last sync is older than `QC6_GSC_SYNC_MAX_AGE_HOURS` (default 20), so its findings use current numbers;
  data over 45 days old is not used. Link-target findings keep a sample of `QC6_LINK_TARGET_SAMPLE` (default 200)
  linking pages per target; the fix still counts them all.
* **Easy to get around**: the menu in four groups (Overview, Work, Explore, Setup), quick jump to any screen, fix or
  page with Ctrl+K (or /), and on phones a top bar, a slide-in menu and bottom tabs. Today opens as a dashboard.
* **Works on every screen size**: every screen, drop-down, panel and dialog is tested at 320, 360, 390, 768, 1024 and
  1440 px wide: no sideways scrolling, nothing cut off at the edge, no text spilling out of its box, and on phones
  everything you tap is at least 28 px. Wide tables and the fix board scroll inside their own box.
* **Executive report**: a one-page PDF summary, printed by the local Chromium.
* **Built to keep running**: a check whose worker dies is picked up again and resumes; crawl scope (include /
  exclude patterns) and logins for pre-production sites, sent only to the site's own hosts.
* **Carries V5 over**: V5's speed presets (with V5's measured time estimate), page limit, timeout and retries per
  site, the site's own `data-pageType` names for page types, and an importer that turns V5 audits into V6 checks.

QC identifies itself honestly on every request (`QC-Audit/6.0` in the user agent and an `X-QC-Audit` token). It never
disguises itself or gets around bot protection: if a CDN challenges it, it stops and gives you the allow rule.

## Start it

### Windows

1. Install **Python 3.11+** from https://www.python.org/downloads/ and tick **"Add python.exe to PATH"**.
2. Install **PostgreSQL 16** from https://www.postgresql.org/download/windows/ and remember the password you set for
   the `postgres` user (keep the default port 5432).
3. Double-click **start.bat** (or run `.\start.bat` in PowerShell). It installs everything on the first start (a few
   minutes), finds PostgreSQL, asks for that password when PostgreSQL wants one (not saved), creates the `qc6`
   database and opens http://127.0.0.1:8003. Ctrl+C or closing the window stops QC; a running check goes back to the
   queue first.

To skip the password question, set it first (any characters work, including `@`). PowerShell: `$env:QC6_DB_PASSWORD = "your password"`.
Or set the full address. PowerShell: `$env:QC6_DATABASE_URL = "postgresql://postgres:PASSWORD@127.0.0.1:5432/qc6"`
· Command Prompt: `set QC6_DATABASE_URL=postgresql://postgres:PASSWORD@127.0.0.1:5432/qc6`

**Windows and macOS run the same code.** `start.bat` and `start.sh` / `start.command` only find Python 3.11+, make
the `.venv` and install the packages (every package has a ready-made build for Windows, macOS Apple Silicon and Intel,
and Linux on Python 3.11 to 3.13: `python scripts/check_wheels.py requirements.txt`). Everything after that is
`qc6/launcher.py`, shared by both: find PostgreSQL (and ask for its password if needed), the data folder
(`QC6_DATA_DIR`, default `var`), the encryption key, the database tables, the worker (started again by itself if it stops unexpectedly; a check it
was running goes back to the queue and carries on) and the web app, opening the browser, and a clean stop. Another port on either: `PORT=8004 ./start.sh` / `set PORT=8004` then `start.bat`.

**Encryption key:** saved passwords (SMTP, staging logins) are encrypted with `QC6_SECRET_KEY`. If you don't set one,
the first start makes one and keeps it in `var/secret.key`. Back it up with the `var` folder; with another key the
saved passwords have to be entered again.

### macOS (Apple Silicon or Intel)

1. Install Python 3.11+ and PostgreSQL 16 once. With [Homebrew](https://brew.sh):
   ```bash
   brew install python@3.12 postgresql@16
   ```
   ```bash
   brew services start postgresql@16
   ```
   Or use [Postgres.app](https://postgresapp.com) (open it, press Initialize) and the python.org installer.
   The `python3` that comes with macOS is too old.
2. Unzip QC and **double-click `start.command`** (or run `./start.sh` in Terminal). The first start sets everything up
   (a few minutes), finds your PostgreSQL by itself, creates the `qc6` database and opens QC in your browser.
   Ctrl+C in that Terminal window stops QC.

If macOS says the file can't be opened because it was downloaded, right-click `start.command` → Open once, or run:
```bash
xattr -dr com.apple.quarantine path/to/qc_6
```

### Linux

```bash
./start.sh
```
It finds a local PostgreSQL (asking for the `postgres` password if it needs one) and creates the `qc6` database. To use
another server: `export QC6_DATABASE_URL=postgresql://USER@HOST:5432/qc6` (password in `QC6_DB_PASSWORD`).

### Docker (any system)

A container is reached over the network, so it uses QC's own sign-in (`QC6_AUTH=local`). First run:

```bash
export QC6_SECRET_KEY='any long random text'
docker compose up -d --build
docker compose run --rm api python -m qc6.admin create-workspace "My workspace" you@example.com "Your Name"
docker compose run --rm api python -m qc6.admin set-password you@example.com
```

Then open http://localhost:8003 and sign in. The port is published on this machine only. To reach QC from other
machines use the https profile below (`QC6_DOMAIN` is then also the name QC answers to). Opening QC over plain http
from another address? Also set `QC6_COOKIE_SECURE=false`.

In the app: **New check**, paste the sitemap address (or one page, or a file), then **Start crawling**. There are no setup screens.

Try it on a built-in demo site (local testing only; never set this for a real site):

```bash
export QC6_ALLOW_PRIVATE_TARGETS=true
.venv/bin/python scripts/demo.py --port 8892      # seeds a demo workspace + site, then serves the site
```

## Layout

```
qc6/            the application
  api/app.py      REST API /api/v2 + live events (SSE) + serves the web app
  repo/           every SQL query the API runs, one module per area (the endpoints hold no SQL)
  workers/        run orchestration, coverage, real visitors, journeys, extra checks
  domain/         page types (SimHash), plain-language rules, fixes, score, visual change
  crawl/          human pacing, shared per-site speed limit, bot-challenge detection
  auth.py, scheduler.py, notify.py, tickets.py, recorder.py, ga4.py, facts.py
  db/             Postgres pool + migrations
  insights.py     Insights dashboard numbers;  presets.py  V5 speed presets + settings;  import_v5.py  V5 importer
  metrics.py      Prometheus metrics;  inventory.py  All pages + compare;  compare.py  two checks side by side;  linkgraph.py  depth, PageRank, canonicals,
                  near-duplicates;  opportunity.py  opportunity score;  search_console.py  GSC/GA4 sync;
                  site_access.py  crawl scope, staging login, site-only headers;  report.py  executive PDF
engine/qcv5/    the crawl engine used by the coverage check (only the modules V6 uses)
web/            React + TypeScript + GSAP web app (source in src/, built app in dist/)
tests/          81 tests (real Chromium, real Postgres), including an end-to-end UI walk with axe on every screen,
                quick jump and the phone menu, and every screen at six widths from 320 to 1440 px
docs/           architecture blueprint, design spec, clickable prototype, screenshots
scripts/demo.py local demo site + seed data
```

## Rebuild the web app (only if you change it)

```bash
cd web && npm ci && npm run build
```

## Tests

```bash
export QC6_TEST_DATABASE_URL=postgresql://postgres:YOUR_PASSWORD@127.0.0.1:5432/qc6_test     # an empty database
python -m pytest -q
```

Component tests for the web app's design-system pieces (fast, no browser; Node only, as for a rebuild):

```bash
cd web && npm ci && npm test
```

Windows (PowerShell) commands, the test variables, what CI runs and the known platform differences: `docs/TESTING.md`.

## Design system and navigation (revamp R1)

Every screen is built from one set of design tokens (`web/src/styles/tokens.css`) and components (`web/src/components/ui`):
- buttons;
- status badges, which always carry a word and a shape, never colour alone;
- stat tiles, where a missing value shows a dash, never 0;
- tables, with sortable headers and a card layout on phones;
- drawers, tabs, form fields, and loading, empty and partial states.

`docs/revamp/DESIGN_SYSTEM.md` lists what each one guarantees. **#/design** (quick jump → "Design system") shows them all working.

**Side menu.** It is grouped by what you're doing: Overview, Crawl, Analyze, Act & share, Tools, Settings. Every screen and every saved `#/…` link is where it was.

**App bar.** Above 900 px it shows where you are (site / area / screen) and opens Search (Ctrl K).

**Theme.** The bottom of the side menu offers **System / Light / Dark**. The choice is remembered on this computer.

## Configuration (environment)

`.env.example` lists the ones you need on your own machine, with their defaults (database: `postgresql://postgres@127.0.0.1:5432/qc6`). Copy it to `.env` (git-ignored) and fill in what you need: `start.sh` / `start.bat`, the web app, the worker and scripts read it by themselves. Only `QC6_*` names (and `PORT`) are taken, a variable already set in your shell wins, and empty values are skipped. `QC6_ENV_FILE` points at another file, or `none` to read none (the tests do this).

| Variable | Purpose |
|---|---|
| `QC6_DATABASE_URL` | Postgres connection |
| `QC6_DATA_DIR` | screenshots, facts (Parquet), V5 report ZIPs |
| `QC6_TIMEZONE` | the time zone new sites and schedules start with, and the one used when theirs is missing or unknown (default `Asia/Kolkata`; e.g. `Europe/London`, `UTC`). An unknown name is logged and the default is used. Reports (PDF, Excel, e-mail) show times in the site's time zone, named beside them; CSV files keep UTC text |
| `QC6_AUTH` | `proxy` (behind oauth2-proxy + Keycloak/Google; `QC6_TRUSTED_PROXIES`, `QC6_AUTH_HEADER`), `oidc` (Bearer JWT: `QC6_OIDC_JWKS_URL`, `QC6_OIDC_ISSUER`, `QC6_OIDC_AUDIENCE`) `local` (QC's own sign-in: e-mail + password, optional two-factor; needs `QC6_SECRET_KEY`) or `dev` (no sign-in: answers only callers on this machine, plus addresses in `QC6_DEV_CLIENTS`; refused when `QC6_ENV=production`) |
| `QC6_ALLOWED_HOSTS` | names this server answers to besides `localhost` and IP addresses, comma-separated (e.g. your reverse proxy's domain). Requests for any other name are refused (DNS rebinding); so are changes sent from another website (`Origin`) |
| `QC6_COOKIE_SECURE` | `local` sign-in only: set `false` when you open QC over plain `http://` (e.g. `http://localhost:8000`); keep the default (`true`) behind HTTPS |
| `QC6_AI_PROVIDER`, `QC6_AI_MODEL` | AI drafts: `ollama` (default, free, local), `openai`, `gemini` or `anthropic`, and the model to use (Ollama defaults to `qwen2.5:3b`; for the others set the model you have access to) |
| `QC6_OLLAMA_URL`, `QC6_OPENAI_BASE_URL` | Ollama's address (default `http://127.0.0.1:11434`); an OpenAI-compatible address (e.g. Azure, LM Studio) |
| `QC6_OPENAI_API_KEY`, `QC6_GEMINI_API_KEY`, `QC6_ANTHROPIC_API_KEY` | the key for the chosen AI service (`OPENAI_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY` work too) |
| `QC6_PSI_API_KEY` or `QC6_PSI=1` | PageSpeed Insights for the extra checks (lab scores + real-visitor Core Web Vitals); used when Lighthouse isn't installed |
| `QC6_AS` | the member the command line and MCP server act as, when there's more than one workspace |
| `QC6_MAX_PAGES_PER_FIX` | most affected pages kept per fix (default 20000) |
| `QC6_TLS_VERIFY` | `false` only for a site with a self-made certificate; by default certificates are checked and bad ones reported as `SSL_ERROR` |
| `QC6_RENDER_MAX` | how many JavaScript-built pages a full check opens in a real browser first (default 50) |
| `QC6_KEEP_METRICS_DAYS` | per-minute figures and timelines of finished checks are kept this many days (default 90) |
| `QC6_KEEP_HTML` | `true` keeps every page's HTML, gzipped, under `runs/<id>/html/` (large; off by default) |
| `QC6_SMTP_HOST`, `QC6_SMTP_PORT`, `QC6_SMTP_USER`, `QC6_SMTP_PASSWORD`, `QC6_MAIL_FROM`, `QC6_PUBLIC_URL` | "Forgot your password?" e-mails for `QC6_AUTH=local` (QC's address goes in `QC6_PUBLIC_URL`) |
| `QC6_SIGNUP_DOMAINS`, `QC6_SIGNUP_ROLE`, `QC6_SIGNUP_WORKSPACE` | self sign-up for `QC6_AUTH=local`: allowed e-mail domains (empty = off), `viewer` (default) or `editor`, and which workspace new accounts join (default: the first) |
| `QC6_DOMAIN` | with `docker compose --profile https up`: Caddy serves QC on this name with an automatic certificate |
| `QC6_VISITORS_PER_HOST`, `QC6_VISIT_SHARE` | real-visitor concurrency and their share of a site's speed limit |
| `QC6_NU_URL`, `QC6_LANGUAGETOOL_URL`, `QC6_LIGHTHOUSE_CMD`, `QC6_CHROME_PATH` | optional extra checks (self-hosted Nu HTML checker, LanguageTool, local Lighthouse) |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | GA4-led sampling (site setting `ga4_property_id`) and the V5 Search Console integration |
| `QC6_GITHUB_TOKEN`, `QC6_JIRA_TOKEN` | ticket creation (repository / Jira project set per site with `PATCH /api/v2/sites/{id}`; the Create ticket button appears once set) |
| `QC6_METRICS_TOKEN` | lets a remote Prometheus scrape `/metrics` with `Authorization: Bearer …` (without it, only this machine can) |
| `QC6_SECRET_KEY` | any long random text; encrypts staging logins (set with `PATCH /api/v2/sites/{id}`). Keep it: changing it makes saved logins unreadable |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | Search Console + GA4 for Growth (property entered on the Growth screen). Free; see Growth, Search queries for the steps |
| `QC6_DB_PASSWORD` | database password on its own, so symbols like `@` need no escaping in `QC6_DATABASE_URL` |
| `QC6_EMBED_MODEL`, `QC6_EMBED_PROVIDER` | optional embeddings for topics, similar and off-topic pages (`ollama`, `openai` or `gemini`; see Structure) |
| `QC6_JS_TABS` | browser tabs for custom JavaScript on every page (default 4) |
| `QC6_MOZ_ACCESS_ID` + `QC6_MOZ_SECRET_KEY`, `QC6_MAJESTIC_API_KEY`, `QC6_AHREFS_API_KEY` | backlink numbers per page (Connections › Backlink numbers); paid services, credits are used per page |
| `QC6_BACKLINKS` | `moz`, `majestic` or `ahrefs`: which backlink service to use when more than one key is set |

Every site runs on standard settings (12 requests a second, 6 visitors, up to 300,000 pages), so there is nothing to set up. To change them, open **Settings**, or use `PATCH /api/v2/sites/{id}`: speed preset (Careful 8 / Standard 12 / Fast 14 /
Large site 16→18 requests a second, from V5), speed limit, most pages per check, page timeout, retries, visitors, cookie answer, sitemap,
`check_schedule` ("daily 06:30", "weekdays 07:15", "every 6 hours"), Slack/Teams webhooks and which events alert,
GitHub/Jira. Journeys can carry their own `schedule:`.

## New check (the simple way, no setup)

QC opens on **New check**:

1. Choose **Sitemap** and paste its address (a sitemap index is followed to every sitemap it lists), or **One page**,
   or **Upload a sheet** (CSV, TSV, TXT or Excel .xlsx, addresses in any column).
2. QC lists the page addresses, live as it reads them. **Download URLs** as Excel or CSV.
3. Pick a **Speed** (each says how long this list will take) and **Start crawling.** Standard (12 requests a second)
   is picked for lists under 50,000 pages: 10,000 pages in about 16 minutes. Large site (16, rising to 18 while the
   site keeps up) is picked from 50,000: 3 lakh pages in about 5–6 hours instead of 7½. A limit set for the site
   stays its limit. QC slows down by itself when the site answers slowly or says "too many requests".
   Every page is checked; the screen shows pages done, speed and time left, every second.
   **Pause**, **Resume** and **Cancel** work at any point (pause and cancel take effect within seconds; nothing already
   checked is lost).
4. When it finishes: four numbers (pages not OK, broken links, broken images, redirecting links, each with how many
   pages have one), the top problems with what to do, and an **Ops ticket** tab: a ticket for the Ops team, filled in
   from the check (title, suggested priority, summary, every broken link / image / redirect with the pages it is on,
   steps to reproduce, expected and actual), with **Copy title** and **Copy the whole ticket**. Then **Download report** (Excel one sheet, CSV, ZIP, PDF summary).

The site is created from the address the first time; there is nothing to configure and no site to pick: the
screens show the site of the check you opened last. **Your checks** lists every
check with its status. If another check of the same site is still going, the screen says which and offers to
pause or cancel it. If the worker isn't running (for example its window was closed), the screen says so, and a
check left "pausing" by a closed worker becomes "paused" by itself instead of blocking new checks.

## Checking a few pages, reports, history, deleting

* **Check pages** (Today and All pages): paste one or more URLs, or upload a sheet (CSV, TSV, TXT or
  Excel .xlsx; the URLs can be in any column), or check the whole site. A spot check only judges the pages it looked at: it never closes a
  fix for pages it didn't see, and site-wide rules (orphan pages, duplicates across pages) wait for a full check.
* **Seen before**: every issue URL says when it was first found and on which earlier checks ("Also found on 20 Nov,
  21 Nov (first seen 20 Nov, 3 earlier checks)"). In the fix drawer, on the page screen and in the report.
* **Clear all data** (bottom of the menu, owners only; type DELETE to confirm): erases every site, check, URL list,
  report, problem and ticket from the database, their files on disk (crawl data, Excel reports, screenshots, sitemap
  files) and QC's saved data in the browser, then reloads. Sign-in accounts and the audit log (which records the
  clear) stay. Refused while a check is running: pause or cancel it first. It can't be undone.
* **Keep screen awake** (switch at the bottom of the menu): stops the screen from turning off or locking while
  QC is open, until you switch it off. Remembered on this computer. The browser lets go while QC's tab is hidden or
  minimised and QC takes it again when you come back. It works on https or when QC runs on the same computer
  (127.0.0.1 / localhost); on a plain http network address the switch says it can't.
* **Tickets** (menu): **one ticket per issue type**, not per URL: all links that redirect (3xx) are one ticket, all
  broken links another, each kind of page problem (soft 404, structured data missing...) another. Each is numbered
  QC-0001, QC-0002... (the number stays with that issue on that site), written from the site's **ticket template**
  (issue, priority P1-P4, "100 URLs on 10,000 pages", the first 20 addresses with their status, steps to reproduce,
  expected, actual, how to fix), and has a **Download attachment (Excel)** with every affected address, its status,
  where it redirects, on how many pages, example pages, and every page / address pair. Copy the ticket into the Ops
  team's tool, attach the sheet, then type the number it got and **Mark raised**. Views: To raise, Raised, Closed (QC
  closes a ticket when a check finds none of its addresses failing), All. **Download as sheet** lists every ticket
  with its text; the Excel report has a **Tickets** sheet.
* **What is checked:** the pages in the list, and every link and every image on them. CSS, JavaScript, fonts,
  preloads and source maps are not checked (not recorded, not requested), so the requests go to what matters.
* **Management report** (Download report → Management report, first in the list): the file to present. A
  **Dashboard** (KPI tiles with the change since the previous check, key findings in plain words, four native Excel
  charts, next steps), a **Pivot Summary** (status reconciliation, status codes, page type, business, language, page
  type x status matrix, top 20 failed links, colour legend), **Non-200 Responses** (every link that is not a plain 200,
  with its impact, sample page, redirect target and reason), **Tickets**, and **Problem Links** (page -> link pairs for
  the failing links, up to 50,000; all pairs are in the ticket attachments and the CSV ZIP). Healthy links are counted,
  not listed, and each URL is stored once, so it stays small: 1.3 MB for a 10,000-page check where the full workbook is
  5.5 MB.
* **Full audit workbook** (Download report → Full audit workbook) opens with sheets anyone can read in a minute:
  **Summary**, **Ops Ticket** (the same ticket, ready to copy), **Broken Links**, **Broken Images**, **Redirects** and
  **Pages Not OK**, each listing every address, its status in words ("404 Not Found", "301 Moved Permanently -> 200
  OK"), on how many pages it is, an example page and what to do. After them, the detailed QC V5 layout, one sheet each for Executive
  Summary, Sitemap Progress, Business / Language / Page Type, Destination Status, **Status Codes**, Source Page Issues,
  Destination Issues, Broken / Redirect / External URLs, **All URLs (Unique)**, **Images (Unique)**, **Image Issues**,
  Validation Cache Reuse, Sitemap Hreflang, QC Problems and QC Problem Pages. A sheet longer than Excel's 1,048,576 rows
  goes on over numbered sheets with the same header ("QC Problem Pages_2" ...); Contents gives each part's rows.
  * *Status Codes*: every exact code seen (200, 301, 302, 304, 404, 410, 500, 503, timeouts...) for the pages
    checked, the links found on them and the images, with how many unique addresses answered it, how many times
    they're used, and an example. A redirect shows both ends: "301 Moved Permanently -> 200 OK".
  * *All URLs (Unique)* / *Images (Unique)*: each unique address found on the pages is checked once and listed once,
    whatever it answered: first and final status, meaning, final URL, redirect hops and chain, on how many pages it
    is found, the first page and three example pages (images also: pages missing alt text). Problems come first.
  * *Image Issues*: every page -> image pair where the image is broken or redirects.
  "All data as CSVs (ZIP)" has every link-level file.
* **Download report** (Insights, All pages, New check): one file, one sheet: the summary at the top, then one row per problem and
  page with severity, what to do, owner, status and the seen-before remark. CSV, Excel (`.xlsx`) or ZIP (the CSV,
  compressed, about a fortieth of the size; best for big sites). Excel stops at its 1,048,576-row limit and says so.
* **Delete**: a past check (Live, Past checks), a journey (Journeys), or a whole site (New check, open one of its
  checks, Delete … and all its checks; type the site's name). Fixes that have comments or a ticket are kept. Cannot be undone.
* **Product pages**: name, price, currency, availability, identifier (SKU/GTIN/MPN) and image in the page's
  Product data (JSON-LD or microdata), and product pages with no Product data at all.

## Polite crawling, fixes and content (from the CrawlPulse 3 comparison)

* **Crawl-delay**: when a site's robots.txt asks for N seconds between requests (for `QC-Audit` or `*`), QC waits at
  least that long between page fetches, link checks on its own hosts and real-browser visits. The check's timeline says so.
* **More page rules**: missing charset, JSON-LD without `@context` / `@type`, empty pages, pages without `<html>` /
  `<body>`, contradicting index signals, canonicals to another domain.
* **Check this fix now** (in a fix): re-checks just that fix's pages; it's confirmed when every one is clean.
* **Impact** (in a verified fix): Search Console clicks, impressions and rank for the fix's pages 14, 28 and 60 days
  before and after it was confirmed. Needs Search Console; read it as a signal, not proof.
* **Fixes → Board**: drag fixes between Open, In progress, Fixed and Won't fix (or use each card's Move-to menu).
* **Growth**: accept, dismiss or mark done each opportunity (kept as a history); click a score to see how it's made.
* **Content brief** (on a page): intent, audience, target queries, outline, title and description, questions,
  structured data and pages that should link here, written by the local AI. Edit any part or write one part again.
* **Links → Anchor text**: generic anchors ("click here", "read more"), links with no text, the most used anchors.
* **HTML QC received** (on a page): view, search and download the page's HTML when `QC6_KEEP_HTML=true`.

## Where the time goes after the crawl (tickets, report)

Every check now records how long each step after the crawl took: `summary.timings` and lines `[QC6] step …` in the
worker log. Measured on 20,000 pages (860,000 links): report package 56 s (was 64 s; the formula-injection guard now
skips the ~99.9% of rows that have no risky cell — same bytes), link facts 14 s, link intelligence 9 s, problem
grouping 6 s. The Tickets screen lists in 0.1 s; an attachment with 40,000 rows is ready in about 1 s.

* **Ops ticket sync** reads linked tickets 8 at a time over one connection pool (was one by one with a new connection
  each), reads each ticket once, retries a 5xx / 429 / network blip once, and one failure no longer stops the sync
  (the answer says how many couldn't be read).
* **No duplicate Ops tickets**: creating a ticket first claims the fix in one atomic update, so a double click or two
  people at once get "already being created" instead of a second ticket.
## One intake and one queue for every URL source

Manual entry (one page or several), a sitemap (index -> child -> sub-sitemaps), an uploaded sheet (CSV / TSV / TXT /
XLSX) or sitemap files, and URLs added to a list later all go through the same steps (`qc6/intake.py`):

    read in chunks -> clean -> normalize (dedup key) -> global dedup across every source of the list
      -> the list = the crawl queue -> the one crawl engine (pages -> links / images -> each unique URL validated
         once -> results stored) -> report -> tickets -> e-mail

* **Global dedup, sources kept.** The same page from the sitemap, a sheet and typed by hand is one queue entry. It
  keeps every source that listed it, and where it was first seen (sheet row and that row's cells, sitemap, line). The
  URL download (CSV / Excel) has *Source(s)* and *First seen at* columns, and the report's Sitemap Progress shows every
  source (sheet and manual URLs appear there as "Sheet: file.xlsx" / "Manual entry").
* **Add more URLs** to a list before its crawl starts: another sitemap, typed pages or a file. Each is deduplicated
  against everything already in the list. A list with a sitemap in it is a whole-site check.
* **Sheets of any size** (up to `QC6_MAX_UPLOAD_MB`, default 100 MB) are saved to disk in 1 MB pieces and read in
  5,000-row chunks in the background, with live progress. Measured: 1.25 lakh rows read, normalized and deduplicated
  in about 4 s, saved in about 2 s. Rows that can't be used (not an address, another site, outside the crawl scope) are
  counted per source and downloadable with the reason (*Download the unusable rows*).
* **One progress model** for every source: read, valid, duplicates removed, unusable, queued, crawled, failed,
  remaining, plus a by-source table.
* **Existing-results check across checks.** A link that answered 200 with no redirect in the site's previous check
  within `QC6_REUSE_HOURS` (default 24) isn't fetched again. Anything that failed, redirected or timed out is always
  checked again, a page of the new check always gets its own fresh answer, and images aren't reused. Untick *Reuse
  links…* on Start crawling (or set `QC6_REUSE_HOURS=0`) to check every link again. The check's timeline, the summary
  e-mail and `summary.links_reused_from_previous` say how many were reused; `url_status.seeded_by = 'PREVIOUS_CHECK'` in
  the Data explorer shows which.
* Only one check per site runs at a time (a second start names the check in the way), so the same URL is never crawled
  by two checks at once.

## What goes in the URL report, and why the rest doesn't

Every URL and image found on a page goes through one classification step (`engine/qcv5/crawler/url_rules.py`)
before anything is recorded. It is either **reported** (validated, in the URL / image report) or **excluded with a
reason**: JS, CSS, Font, Preload / resource hint, Google Tag Manager, Analytics, Ads tracking, CleverTap, Tracking
pixel, Monitoring, Integration resource, Invalid URL, Empty URL.

* Excluded URLs are kept with the page and the reason: `18_excluded_urls.csv` in the report package, and the
  `excluded` view in the Data explorer.
* Each page records how many URLs and images it had. The report's trust gate checks, for every page,
  **found = reported + excluded** (`every_found_url_is_reported_or_excluded_with_a_reason`), so nothing disappears.
* HTTP and HTTPS URLs are both kept, from links, canonical, hreflang, Open Graph, JSON-LD, iframes, `<img src/srcset>`
  and `<picture><source>`. `http://` links are reported as such, so they show up as HTTP URL issues.
* Rules are data: defaults in the file above, plus a JSON file (`QC6_URL_RULES`) or the site's `settings.url_rules`:
  `exclude_hosts` (host or any subdomain -> reason), `exclude_url_contains`, `include_hosts` (never excluded by host),
  `exclude_extensions` / `keep_extensions`, `include_technical_resources: true` for a technical-resource audit.
* **Components:** each URL also records where on the page it was found: Head, Breadcrumb, Navigation, Header, Footer,
  Pagination, Product listing, Related / recommendations, FAQ, Reviews, Banner / carousel, Sidebar, Modal / popup,
  Main content.

**robots.txt** is matched as RFC 9309 and Google do (`robots_rules.py`). The longest rule wins and Allow wins a tie;
`*` and `$` wildcards work; QC's own `QC-Audit` group is used before `*`. A robots.txt that can't be read (4xx,
including a CDN's 403, 5xx or no answer) blocks nothing. Python's built-in parser, used before, took the first
matching rule in file order and had no wildcards, so `Disallow: /` then `Allow: /images/` wrongly reported images as
ROBOTS_BLOCKED. A real block now names the rule and the file, e.g. `'Disallow: /private/' in https://cdn.example.com/robots.txt`.

**Circuit breaker:** when another host fails 8 times in a row (DNS / connection / timeout), its links fail fast for
60 s instead of each waiting through timeouts and retries. They're all checked again calmly at the end of the crawl,
so no result is lost. The site's own host is never cut off; it slows down instead.

## Complete report as one ZIP, stored locally

When a check finishes, the worker builds its complete report (`qc6/report_package.py`), stores it on this computer
under `var/runs/<check>/package/`, and records it in the `reports` table: file, size, number of files, rows per file,
time taken, status, downloads. The file itself is never stored in the database. On the finished check, **Download
complete report (ZIP)** gets it any time later without crawling again; **Rebuild** makes it again. The summary e-mail
attaches the ZIP when it is under the size limit (`QC6_MAIL_MAX_ATTACH_MB`, default 20), else the summary workbook.

    QC-report-<host>-check<id>.zip
      Crawl_Summary.xlsx      dashboard, key findings, charts
      Issue_Summary.xlsx      Template x Component x Issue: affected pages, occurrences, example pages and URLs
      URL_Audit.xlsx          every unique URL with its status; problem links grouped by URL x template x component
      Image_Audit.xlsx        every unique image; problem images grouped the same way
      Schema_Audit.xlsx       per page: title, description, H1, canonical, indexability, structured data
      data/*.csv              every page, every page -> URL / image placement, every excluded URL with its reason
      seed/                   what the check was given: Input_URLs.csv (sources, sheet row), sitemaps, uploaded files
      README.txt

**Why it's small:** a multi-GB workbook came from writing one row per placement. A redirecting header link on
1.25 lakh pages became 1.25 lakh rows. The Excel sheets are now grouped: one row per URL x page component, with
the page count and examples. Measured on 20,000 pages (8.6 lakh link placements): 60,000 problem placement rows
became 150 grouped rows. The ZIP is 19.8 MB (187 MB of files inside) and takes 40 s to build. Every page-by-page row
is still there, in CSV, which compresses about 10x in the ZIP. All files are written in streaming mode (XlsxWriter
constant memory, CSV), so memory stays flat at any size, and sheets split at Excel's row limit.

**Seeds kept:** uploaded sheets and sitemap files are kept in `var/lists/<list>/seed/` (they used to be deleted
after reading), as is typed text. The list keeps every URL with its sources. All of it goes into the ZIP's `seed/`.

**Reports** (the Reports menu group, `#/reports`): every report of every check in one place. The check history (newest
first, the last 50, ten to a page) says for each check whether its complete report ZIP is stored, building or failed. For
the chosen check: the summary for people (Preview opens `report.html` in a new tab; Download PDF), the stored complete
report (download, rebuild, what's inside) and the Excel and data files. Files the server makes on request show
"Preparing… N s" and can't be asked for twice at once; a failure is shown in words. Only the reports a check can give are
offered (spot checks have no summary; running checks have no files yet). It reads `GET /api/v2/sites/{id}/reports`
(read-only, nothing is built). Every **Download report** menu links to it, and so does the Reports column of the site's
History tab.

**Crawl queue** (URL QC menu): every page of a check with its state (queued, completed, failed / blocked / timed
out), attempts, HTTP status, time taken, when it finished, its source and the error, live while the check runs.
**Retry the failed pages** puts them in a new list through the common intake. Pause, resume and cancel stop at once,
including while QC is waiting for an unreachable site.

## Structured data, EMI, and Template x Component tickets

Every crawled page goes through `qc6/schema_check.py`, in the parse step that already has its HTML:
* **Schema**, from JSON-LD (including `@graph`) and Product microdata:
  * Product: name, image, description, sku / gtin / mpn, offers.
  * Offer: price is a plain number above 0, priceCurrency is 3 letters, availability is a schema.org value.
  * AggregateRating: ratingValue within worst..best, ratingCount or reviewCount above 0.
  * BreadcrumbList: ListItems with positions 1..n in order, a name, and an item URL (the last may leave it out).
  * Organization: name, url, logo. WebPage: name or url. FAQPage: each Question has a name and acceptedAnswer.text.
  * WebSite: name and url; a SearchAction needs a target with `{search_term_string}` and
    `query-input: "required name=search_term_string"`.
  * Recommended (not required) properties are reported separately, as low-severity `SCHEMA_RECOMMENDED_MISSING`:
    Product brand and aggregateRating / review; Offer url, itemCondition, priceValidUntil (an ISO date when given);
    Organization sameAs and contactPoint; WebSite SearchAction. They don't count as schema errors.
  * Unreadable JSON-LD is reported, not ignored.
  * Problems become `SCHEMA_FIELD_MISSING` / `SCHEMA_VALUE_INVALID` with the exact field (e.g. `Offer.price`),
    next to the existing `PRODUCT_*` checks.
* **EMI** is looked for in structured data, embedded page state (`__NEXT_DATA__`, `window.__INITIAL_STATE__`...),
  microdata and visible text ("EMI starts at ₹3,125", "₹2,083/month"), so EMI shown on the page is never reported
  missing. Each page gets one of:
  * **present**, with where it was found and the amount;
  * **invalid**: EMI is mentioned but has no amount, or the amount is ≤ 0 or above the price;
  * **missing**: the page has a price, or matches the site's EMI pages, and shows no EMI anywhere;
  * **not applicable**.
  Configure per site with `settings.emi`: `{"required_paths": ["/products/*"], "min_price": 3000, "check": true}`.
* Per-page results are in the check's database (`qc_schema_checks`, the `schema` view in the Data explorer) and in
  `Schema_Audit.xlsx` → *Schema & EMI*.

**Template x Component x Issue.** Every problem now records its page component and template. The component is
where the link was on the page (Breadcrumb, Header, Navigation, Footer, Product listing...) or what the rule is about
(Product schema, Offer schema, Canonical, Title, EMI...). The template is the template of its pages, or *Site-wide*
for a header, footer or navigation link found on pages of several templates. `Issue_Summary.xlsx` lists them with
affected pages, occurrences and examples. **Tickets** group the same way: one ticket per Template + Component +
Issue (e.g. *Broken link · Navigation · Site-wide*, *Invalid Offer.price · Offer schema · PDP*), so the same
logical issue never gets two tickets and every affected URL stays in the attachment. A site that already raised
tickets under the older one-per-issue grouping keeps it until it's switched on the Tickets screen, so no raised
number disappears.

## Images, pagination and robots.txt

`qc6/page_checks.py` reads each page's HTML once in the parse step (scripts and templates skipped).
`qc6/robots_check.py` reads the robots.txt the crawl already fetched, so nothing is downloaded twice.

| Check | Rule | Severity |
|---|---|---|
| `<img>` without width + height (and no CSS aspect-ratio): the page jumps while it loads | `IMAGE_DIMENSIONS_MISSING` | medium |
| Large image (≥ 300 px declared, or > 100 KB as fetched) with no srcset and no `<picture>` | `IMAGE_NOT_RESPONSIVE` | low |
| Page 2+ of a series (`?page=2`, `?p=2`, `/page/2/`, or a rel=prev) with its canonical on page 1 | `PAGINATION_CANONICAL_TO_FIRST` | high |
| Page 2+ is noindex | `PAGINATION_NOINDEX` | medium |
| A's rel=next is B but B's rel=prev isn't A (only pages that were crawled are compared) | `PAGINATION_REL_NOT_RECIPROCAL` | low |
| rel=next / prev points at the page itself or isn't a URL | `PAGINATION_REL_INVALID` | low |
| robots.txt answers 5xx or not at all (a 404 is fine) | `ROBOTS_TXT_UNAVAILABLE` | critical |
| `Disallow: /` for `User-agent: *` | `ROBOTS_TXT_BLOCKS_SITE` | critical |
| CSS / JavaScript the pages load is disallowed | `ROBOTS_TXT_BLOCKS_ASSETS` | high |
| Over 500 KiB (Google stops reading there) | `ROBOTS_TXT_TOO_BIG` | high |
| Unknown directive, a line without ':', a rule before any User-agent, a non-numeric Crawl-delay | `ROBOTS_TXT_SYNTAX` | medium |
| No Sitemap line, or one that isn't a full URL | `ROBOTS_TXT_SITEMAP` | low |

Tracking pixels, SVG, icons under 48 px and `data:` images are left out of the image checks. Per-page results are in
the check's database (`qc_page_checks`, the `page_checks` view in the Data explorer).

**Health score `qcv6-health-2.0`.** The weights are Technical 35, Links 25, Content 20, Performance 10 and Security 10.
There is no separate Experience area: layout shifts, slow taps, console errors and content shown only after
JavaScript count under Performance. Scores already saved keep their formula (`qcv6-health-1.0`). Trends and
comparisons don't show a change between two checks scored with different formulas.

## Page weight

After the crawl, `qc6/page_weight.py` adds up what each page makes a visitor download:
- **HTML:** measured in the parse step.
- **Images:** sizes from the crawl's own image checks.
- **CSS, JavaScript and fonts:** these are kept out of the URL report, so they're measured here. Each distinct
  file is measured once, starting with the ones used on most pages, up to 3,000 files. QC sends a HEAD request, and a
  GET only when the size isn't given or to confirm a file really is sent uncompressed. It uses QC's usual
  User-Agent, respects robots.txt and the site's Crawl-delay, and refuses private addresses.

Sizes are transfer sizes (compressed when the server compresses).

| Rule | When | Severity |
|---|---|---|
| `PAGE_WEIGHT_HEAVY` | a page's total is over 3,000 KB | medium |
| `PAGE_JS_HEAVY` | its JavaScript is over 1,000 KB | medium |
| `HEAVY_ASSET` | one file over its budget: JS 500 KB, CSS 200 KB, font 200 KB, image 1 MB | low |
| `ASSET_NOT_COMPRESSED` | a CSS / JS file over 10 KB sent without gzip / Brotli / zstd | medium |

Change the budgets per site with `settings.page_weight`: `{"max_kb": 3000, "js_max_kb": 1000, "check": true,
"measure_assets": true}`. Set `measure_assets: false` to count only HTML and images, with no extra requests.

Where to see it:
- `Page_Weight_Audit.xlsx` in the report ZIP: *By template* (median, 90th percentile, heaviest, average per type),
  *Pages* (every page with its five heaviest files) and *Files*.
- The `page_weight` and `assets` views in the Data explorer.
- The inspector's Overview tab, as a bar split by type.

## SEO spider checks (what a desktop SEO crawler reports, built in and free)

QC covers the checks a desktop SEO spider such as Screaming Frog reports, from the pages it already crawls (no extra
requests). They show up in **Problems**, grouped by page type, with why it matters and how to fix it.

| Area | What QC checks |
|---|---|
| Response codes | 3xx / 4xx / 5xx pages, links and images; **redirect chains (with the hop count and final address) and loops as their own problems**; soft 404; blocked by robots.txt or a firewall; DNS / timeout / SSL failures |
| Page titles | missing, duplicate, several, too short / long (characters), **wider than 561 px** (cut off in results), **same as the H1**, **outside `<head>`** |
| Meta description | missing, duplicate, several, too short / long, **wider than 985 px**, **outside `<head>`** |
| Headings | H1 missing / empty / several / duplicate, **H1 over 70 characters**, skipped levels, **no H2**, **H2 over 70 characters** |
| Content | thin, exact and near duplicates, **"lorem ipsum" placeholder**, **very hard to read (Flesch under 30, English)**, spelling and grammar (LanguageTool) |
| Images | broken, redirected, missing alt, **alt over 100 characters**, over 100 KB, no width / height, no srcset |
| Canonicals | missing, several, outside `<head>`, cross-domain, to a redirect / broken / noindex page, chains, **relative**, **with a #part**, **not a web address** |
| Directives | noindex / nofollow, conflicts, noindex in the sitemap, **meta robots outside `<head>`**, **nosnippet / max-snippet:0** |
| Pagination, hreflang | rel next / prev, page 2+ canonical or noindex; hreflang codes, return links, x-default, self-reference |
| Links | broken, redirected, nofollow internal, orphan pages, depth, **no anchor text**, **"click here" / "read more"**, **#bookmark to nothing**, **over 500 internal / 100 external links**, **links to localhost** |
| Security | **page not on HTTPS, http:// not redirected to https://, missing HSTS (or under 180 days), no Content-Security-Policy, no X-Content-Type-Options: nosniff, no clickjacking protection (X-Frame-Options or CSP frame-ancestors), no or unsafe Referrer-Policy**, mixed content, HTTP links, **target=_blank without rel=noopener**, **//-addresses**, **forms posting to http://**, TLS certificate |
| URL | too long, uppercase, underscores, double slashes, parameters in the sitemap, **non-ASCII**, **spaces**, **a repeated folder** |
| Structured data | JSON-LD errors, schema fields, Product / Offer, EMI |
| Sitemaps, robots.txt | sitemap errors, lastmod, redirects, non-canonical URLs; robots.txt syntax, blocked assets |
| Speed, mobile, accessibility | response time, page weight, heavy JS / images, lab scores (Lighthouse), viewport |
| Search Console / GA4 | clicks, striking-distance queries, cannibalisation |
| Compare, schedules | two checks side by side; scheduled checks with alerts |

| Sustainability | **CO₂ per page view** from the measured page weight (Sustainable Web Design model v4, global grid average, every view a first view), rated A+ to F; E and F pages are listed as a problem |

(**Bold**: added in this release.) Checks the V5 engine used to report as a generic "page check" now arrive as named
problems with their own why and how-to-fix: several H1s, title or description too short, images without alt, uppercase /
underscores / overlong URLs, and duplicate descriptions and H1s (grouped by the shared text). After upgrading, the old
generic entries are verified as gone on the next complete check and the named ones open in their place.

The page inspector's **Head** tab shows how the title and description may look in
Google, with their pixel widths.

**Custom search** (URL QC menu): up to 20 of your own checks per site, "contains", "does not contain", "matches regex"
or "doesn't match regex", on the page's visible text or its HTML: an old phone number, a missing analytics tag,
"out of stock". Matching pages show up in Problems as `Custom search '<name>'` on the next check.

**Custom extraction** (Custom search, Extract tab): up to 20 rules per site that pull values out of every crawled page:
prices, authors, publish dates, SKUs, breadcrumbs, tag IDs. Each rule uses a **CSS selector** (`.price`,
`meta[property='og:title']`), an **XPath** (`//meta[@name='author']/@content`, `count(//a)`) or a **regular expression**
(`GTM-[A-Z0-9]+`; a `(group)` is kept on its own), and reads the element's text, its HTML, one attribute, or how many
matched. Up to 10 values per rule and page (500 characters each). **Try** runs the rules on one live page before you save.
After the next check the tab lists the values per page (searchable by URL or value) with a **Download CSV**
(`GET /api/v2/sites/{id}/extract.csv`). It runs on the HTML the crawl already fetches, so it adds no requests.

**hreflang targets and mobile viewport** (qc6.site_checks). The V5 engine already reports invalid hreflang codes,
a missing self-reference or x-default, conflicts, missing return links, a missing viewport and exact duplicate
content. On top of that, every check now flags hreflang links that point at a broken page, a redirect, a noindex page
or a page whose canonical is elsewhere, relative hreflang addresses, a fixed-width viewport and a viewport that blocks
zoom.

**Segments** (All pages, Segments tab): name your own groups of pages (path starts with, address contains, or a
regex; the first match wins, up to 30). Every check stores each page's segment; the Pages list filters by it (and
its CSV has a segment column), and the Segments tab totals pages, errors, redirects, noindex pages and pages with
problems per segment (`GET /api/v2/sites/{id}/segments`).

**XML sitemap from a check** (All pages, "XML sitemap"): the pages that answered 200 without a redirect, are
indexable and canonical to themselves, with the check date as lastmod; `?images=true` adds the images found on each
page (image sitemap). Over 50,000 addresses it downloads a ZIP of sitemap files with a `sitemap_index.xml`
(`GET /api/v2/sites/{id}/sitemap.xml`).

## SEO checks per page and the Problems SEO filters (SEO-1a)

The **Page** screen has an **SEO checks** panel: one card per SEO element (response, indexing and robots, title, meta
description, canonical, address and sitemap, headings, links, images, language and hreflang, structured data,
content). Each card shows the element's status, what QC expects, what the page has, how many problems were found and
the worst severity, what to do (the existing rule texts of those problems; nothing new is invented) and, under
*Evidence*, every check behind it with what happened to it.

| Status | When |
|---|---|
| **Fail** | a critical or high problem of this element was found on the page |
| **Warning** | a medium or low problem was found |
| **Not tested** | a checker could not judge the page: it didn't answer, the checker didn't run, raised an error, or couldn't verify (link targets not fetched, too many pages to list, part of the site unanswered, a spot check for site-wide comparisons) |
| **Pass** | the checker ran on this page in this check and found nothing |
| **Not applicable** | nothing to judge (no images, no hreflang, no pagination, a removed page, not HTML) |

A **Pass** is never inferred from a missing finding: it needs the check's record of what each checker actually
judged. The coverage worker writes that record into the check's own `runs/<id>/coverage.db` (tables
`qc_seo_judged_*`), from the same sets fix verification uses, plus any checker that raised. It is written after the
crawl, so a paused check has none until it resumes and finishes. Checks made before this record existed, and V5 or
crawl-file imports (whose database is never written to), show their problems and **Not tested** otherwise. The page
view picks any earlier check of the page; old checks keep their own answer.

On **Problems**, *SEO element* and *SEO status* filters work alone or together with the views, search and paging.
A problem's SEO status is its status in the latest finished whole-site check (spot checks don't count). The counts
on the view buttons follow both filters. Nothing here changes rules, scores, fix verification or the crawl.

### What was found on the page (SEO-1b)

Each card also shows, under **Found on the page**, the element as QC read it from the page's server HTML in that
check: the title and description text (an empty tag is told apart from a missing one), every robots meta tag and,
separately, the X-Robots-Tag header, **every** canonical link in order with where it was found (head or body, line),
the address's parts, the H1–H6 outline in page order with empty headings marked, image alt counts (no alt attribute
vs. decorative `alt=""` vs. file-name-like alt), hreflang links with `media`, and JSON-LD / microdata / RDFa types
and property names, each kind reported separately (this lists what's there; it is not a full structured-data
validation). Long lists are capped and say so. Extraction runs in the coverage worker's parse step on the HTML it
already holds (nothing is fetched again) and is stored in the check's own `coverage.db` (`qc_seo_elements`); it
decides nothing, so findings, fixes, verification and the score are unchanged, and a page where it fails still gets
all its checks. Checks made before this, and V5 imports, say "not extracted". Canonicals or hreflang sent only in an
HTTP `Link` header are not read (the crawl doesn't keep that header).

### Related pages: canonical targets compared (SEO-1c)

After the crawl, QC compares each page with the canonical it names, using only what the check already holds (each
page's status, final address, noindex, title, H1, main-text fingerprint, page type and JSON-LD product identifier; no
extra requests). Three rules come from it, all in the **Canonical** card:

| Rule | Severity | When |
|---|---|---|
| `CANONICAL_TARGET_MISMATCH` | high | the target is a working, indexable page with clearly other content: different product identifiers, or at least two of title / H1 / main text clearly different with nothing alike, or another page type with one clear difference |
| `CANONICAL_LOOP` | medium | the canonicals go round in a circle (each page in it is reported; `CANONICAL_CHAIN` still reports them too) |
| `CANONICAL_SHARED` | low | at least 10 pages (site setting `canonical_shared_min`) name one canonical and some of them clearly have other content |

Parameter, trailing-slash and letter-case variants of the target, and a mobile page whose desktop target names it as
its mobile alternate, are never flagged; similar-looking addresses alone never make two pages related. A broken,
redirected or noindex target is left to the existing `CANONICAL_TO_*` rules. Mixed signals ("review"), a target the
check didn't fetch with HTML, a spot check (for the shared rule) and pages without extracted elements decide nothing:
the rule reads **Not tested**, never Pass. Checks made before SEO-1c show these rules as not tested.

Every finding carries the source page, the target, both pages' values (status, indexable, title, H1, canonical,
product id), the signals, what was expected and why it was flagged. The page screen's **Related pages** section shows
this page's canonical relationship and the pages that name it as their canonical (up to 50, clearly different ones
first). The record is stored in the check's own `coverage.db` (`qc_seo_relations`), never in a V5 source database.

These rules are **not scored**: they are shown with a "Not scored" chip and excluded from the health score
(`qc6/domain/score_scope.py`), whose formula and weights are unchanged.

**Mobile and language versions (SEO-1c.2).** Three more relationship rules use the same stored data:

| Rule | Card | Severity | When |
|---|---|---|---|
| `MOBILE_ALTERNATE_NOT_RECIPROCAL` | Canonical | medium | a page names a mobile version (`rel=alternate` with `media`), the check fetched it, and its canonical does not point back |
| `MOBILE_PAIR_MISMATCH` | Canonical | low | a confirmed desktop/mobile pair shows different products, different title *and* H1, or unrelated JSON-LD types |
| `HREFLANG_LANG_MISMATCH` | Language | low | the page's hreflang annotations name pages whose own `<html lang>` is another language (primary subtag compared; `x-default` skipped). One finding per page, listing up to 20 such targets and counting all |

A pair is confirmed only by both sides: the desktop page names the mobile page, and the mobile page's canonical names
the desktop page. It is never inferred from an `m.` host name. On a confirmed pair, differences are reported once, as
`MOBILE_PAIR_MISMATCH`, and never also as `CANONICAL_TARGET_MISMATCH`. A mobile or language page the check didn't fetch,
or one extracted before this version (no `lang` recorded), reads **Not tested**. A page that names no mobile version
reads **Not applicable**. Return links between hreflang pages stay with the existing `HREFLANG_NO_RETURN_LINK`.
**Related pages** shows both sides of each mobile pair and the language versions with their verdicts (every one that
doesn't match or wasn't checked, up to 50, plus 10 matching ones; the total is always shown). These rules are not
scored either.

`CANONICAL_CROSS_DOMAIN` is unchanged: on a mobile page on another host it still fires even when the pair is confirmed.
A proposed change, with evidence, is in `docs/implementation/CANONICAL_CROSS_DOMAIN_PROPOSAL.md`; it is not applied.

### SEO report (SEO-1d)

**More tools › SEO report** shows, for a finished check, how many pages are in each of the five states (Fail, Warning,
Not tested, Pass, Not applicable) for each of the 12 SEO elements. It also shows the top SEO problems with their own
advice, the check's history, and a comparison with another check. The figures are the page screen's per-page states,
counted over every page of the check. Nothing is estimated, and a rule without evidence counts as Not tested, never
Pass. Downloads (also in a check's **Download report** menu):

| File | Endpoint | Contents |
|---|---|---|
| SEO report (PDF / HTML) | `GET /api/v2/runs/{id}/seo/report.pdf` (`.html`) | coverage, elements by state, top problems, what to do first |
| Technical SEO report | `…/seo/report.pdf?audience=technical` | also every rule's states with the main Not tested reasons; canonical, mobile and hreflang patterns; example pages with their stored evidence |
| SEO workbook | `…/seo/report.xlsx` | Summary, Elements, Rules, SEO problems, Pages (12 element states per page), Canonical, Mobile, Hreflang |
| Page SEO report | `…/seo/page-report.pdf?url=` (`.html`) | one page's elements, the rules that didn't pass with evidence and advice, and its related pages |

JSON: `GET /api/v2/runs/{id}/seo/summary`, `GET /api/v2/sites/{id}/seo/history`, `GET /api/v2/sites/{id}/seo/compare?a=&b=`.
The summary leaves out the per-page states and the full list of SEO problems unless asked for (`?pages=true`,
`?issues=true`); `top_issues` and `issue_count` are always there. At 10K pages those two lists are about 6 MB.

- **Unfinished checks:** a queued or running check has no report (409).
- **Failed, cancelled, partial or older checks:** the report is made and says which kind of check it is. A check from
  before SEO status has no record, so its rules read Not tested. Comparing with an older check shows rules it didn't
  judge yet as Not tested.
- **Dates:** each file names its check, the check's times and when the file was made.
- **Formulas:** spreadsheet cells that could run as a formula start with an apostrophe.
- **Off the event loop:** files are built in a worker thread, and PDFs share the existing limit of two at a time.
  - The workbook goes through the existing report cache: one build per check, concurrent requests wait for it, and
    at most one SEO workbook is built at a time.
  - XlsxWriter is pure Python and holds the interpreter lock while it writes. Several builds at once delayed other
    requests by up to about a second at 10K pages.
- **Caching:** a finished check's summary is computed once and kept next to its crawl file. `seo_summary.json` holds
  the core and `seo_summary_detail.json` the per-page states and problems, so the screen and the PDFs don't read the
  detail.
  - The key holds the crawl file's identity, so reprocessing the check recomputes it.
  - The key also holds a digest of the site's fix rows: a later check rewrites a fix's texts and severity, and the
    report follows.

## Pages behind a login form, log files, backlinks

* **Login form** (Connections › Pages behind a login form). Give the login page (an address on the site), a test
  account's user name and password, and, if QC can't find the form by itself, CSS selectors for the boxes and button
  and a text that appears only when signed in. Before each check QC signs in with a headless browser and keeps the
  session cookies the site sets; every request to the site's own hosts then carries them (never to other sites), so
  the crawl, the browser visits and custom JavaScript see what a signed-in member sees. Addresses that look like
  signing out (logout, sign-out, log-off…) are requested without the session, so following "Sign out" can't end it.
  The password is stored encrypted with `QC6_SECRET_KEY` and never shown again. **Test sign-in** tries it now
  (`POST /api/v2/sites/{id}/login-test`). Use a read-only account: a crawl requests every link it finds.
* **Log files** (More tools). Upload access logs: Apache / Nginx combined format or IIS W3C, plain, `.gz` or a `.zip`
  of them. QC keeps only requests from known bots (Googlebot smartphone / desktop, Bingbot, other search engines, AI
  crawlers such as GPTBot and ClaudeBot), and can check each bot's address by reverse and forward DNS to drop fake
  Googlebots. It shows requests per bot and per day, the status codes bots got, and compares with the latest check:
  addresses bots asked for that the check never found, good pages Googlebot never asked for, and addresses answered
  with errors or redirects, each as a list with a CSV (`/api/v2/sites/{id}/logs…`). Visitors' requests and IP
  addresses are not stored.
* **Backlink numbers** (Connections). With a Moz, Majestic or Ahrefs key set, **Get backlink numbers** asks the
  service about the strongest pages of the latest check (by internal link strength; 100 by default, up to 5,000) and
  adds linking domains, backlinks and the service's page / domain score to All pages (sortable "Linking domains"
  column, and the CSV). These connectors follow the services' published API formats but have not been run against the
  live services here; check the first result against the service's own site.

## Structure, topics, custom JavaScript and crawl files

* **All pages › Structure** draws the site from the latest check: a folder tree three levels deep (each folder's pages,
  the share that answered fine / redirected / failed, and how many have open problems; **Pages** lists a folder's pages,
  **Open** shows one page), pages per number of clicks from the home page, and the **topics** in the text.
* **Crawl diagrams** (same tab): the 150 strongest pages of the check (the home page first) as a **Links** map (a
  force-directed layout, where pages that link to each other pull together) and as a **Crawl tree** (the home page in
  the middle, each page under a page that links to it, one ring per click). Dot size is link strength, colour is the
  answer (fine, redirect, error), a dotted ring marks open problems, and every dot opens its page. The data is
  `GET /api/v2/sites/{id}/crawl-graph?nodes=150` (10 to 400).
  **3D map** draws up to 400 of those pages in 3D with three.js (drag to turn, scroll or pinch to zoom, point at a ball
  for the page, click to open it; a red wire shell marks open problems). three.js loads only when the map is opened,
  the map stops turning by itself when the system asks for reduced motion, and the same pages are listed as links under
  it. Without WebGL the screen says so and the 2D diagrams still work.
* **Topics and similar pages.** While reading each page, QC keeps the 24 words its main text uses most. After the crawl
  those become TF-IDF vectors, grouped with k-means into up to 30 topics named by their strongest words (free and local:
  no AI service). Each page's topic is a filter and a column in All pages. Pages with at least 50 words whose text
  points the same way as another page in the same topic (cosine 0.92 or more) are reported as *cover the same topic as
  another page*; near-duplicates by text fingerprint stay under their own rule.
* **Low relevance.** On a site of 30 or more text pages, a page whose text is far from the site's overall subject
  (similarity to the site's average more than 2.5 standard deviations below the mean) is reported as *Far from the
  site's main subject*: often an off-topic post, a placeholder or a page of another site's text.
* **Embeddings (optional).** Set `QC6_EMBED_MODEL` (and `QC6_EMBED_PROVIDER` = `ollama`, the default, `openai` or
  `gemini`) to group topics and find similar or off-topic pages by meaning instead of by words. QC sends the first 800
  characters of each page's main text (up to `QC6_EMBED_MAX` pages, default 20,000) to that service; with Ollama it
  stays on this machine. The OpenAI and Gemini keys are the ones in the AI section, and `QC6_OPENAI_BASE_URL` points at
  any OpenAI-compatible service. Pages count as similar at `QC6_EMBED_SIMILAR_AT` (default 0.95). If the service
  fails, the check carries on with words, and Structure says so.
* **Custom JavaScript** (Custom search › JavaScript): up to 10 snippets that run in the real browser on every page a full
  check opens, after it has loaded and been scrolled. With **Run on › Every page of every check**
  (`custom_js_scope: "all"`), after the crawl every page that answered 2xx with HTML (up to `js_max_pages`, default
  10,000) is opened in a headless browser instead. This runs at the site's crawl speed and follows robots.txt
  Crawl-delay; images, media and fonts aren't downloaded; it uses `QC6_JS_TABS` tabs (default 4), so allow about an
  hour per 10,000 pages. A paused check carries on where it stopped. A snippet is the body of an async function and returns its answer
  (`return document.querySelectorAll('.price').length`). *Keep the value* stores it per page (listed there and as CSV);
  *Flag as a problem* reports the page when the answer is true or a non-empty list. *Act on the page first* runs before
  the others and needs no answer: click a tab, press "Load more", close a banner. Each snippet gets 5 seconds; an error
  is kept as that page's answer and never stops the check.
* **Save & open crawls.** Download report › *Crawl file (.qccrawl)* saves a check: every page with its facts, every
  problem on every page, and the summary, in one ZIP of JSON lines. **Structure › Open a saved crawl** (or
  `python -m qc6.cli open file.qccrawl`) adds it to the site with that address (made if new) as its own result; the
  health score doesn't change, problems QC already tracks are linked, and ones it doesn't are added as open. Use it to
  keep a check after retention prunes it, or to move one to another QC machine.

## Compare two checks

**All pages → Compare checks**: pick any two finished checks of the site (the older one is always "before").

- **Side by side**: 21 site-wide measures for each check, with the change in green (better) or red (worse):
  status codes, noindex, canonicals elsewhere, missing title / description / H1, thin pages, median words,
  click depth, orphans, median response time, pages slower than 1 s, median page weight and JavaScript, and
  issues (different issues, pages with issues, issue rows).
- **What changed on pages**: for pages in both checks, how many changed their status code, title, description,
  H1, canonical, noindex, page type, words (±20%), click depth, links in (lost half), page weight (±20%), speed
  (twice as slow and +500 ms), and how many got new issues or had issues fixed; plus new pages and pages gone.
  Click one to see the pages with the value before and after; search them; download them as CSV.
- **Issues by type**: pages with each issue in each check, biggest change first.

Description text, H1 text, response time and page weight are stored with each page from this version on. With an
older check, those changes aren't counted (no claim without both values) and the measures show "—".
The numbers are worked out in Postgres, the queries side by side (about 2.5 s for two 300K-page checks), and kept in
memory, since finished checks don't change. A page list takes 0.3-2 s.

API: `GET /api/v2/sites/{id}/compare?a=&b=` (all of the above), `GET /api/v2/sites/{id}/compare/pages?a=&b=&change=&q=&offset=`
and `.../compare/pages.csv?a=&b=&change=`.

## HTML inspector (one page, 11 tabs)

Page → **HTML inspector** shows what QC reads from one page's HTML (`qc6/inspector.py`):

| Tab | What it shows |
|---|---|
| Overview | status, final URL, redirects, answer time, size, key response headers, and every problem found, worst first |
| Head & meta | title and description with lengths, charset, viewport, lang, base, every `<meta>`; head tags placed in `<body>` |
| Indexing | indexable or not and why: robots meta / X-Robots-Tag, canonical (self or elsewhere, duplicates), hreflang (codes, x-default, self link), prev / next, robots.txt verdict |
| Headings | the h1–h6 outline, with skipped levels |
| Links | every link: resolved URL, text (or image alt), internal / external / javascript / fragment, rel, new tab without noopener, and its status from the last check |
| Images | alt, width × height, srcset / `<picture>`, loading, file size and status from the last check |
| Scripts | external and inline, async / defer / module, third-party hosts, render-blocking in `<head>` |
| Styles | stylesheets (render-blocking or not), inline `<style>`, resource hints (preload, preconnect...) |
| Structured data | every JSON-LD block, pretty-printed or with its JSON error; microdata types; schema and EMI problems |
| Social | Open Graph and Twitter / X tags, the ones a share preview needs, and a preview |
| Raw HTML | response headers and the HTML as text, with find (nothing in it runs in QC's window) |

It reads the HTML a check saved (`QC6_KEEP_HTML=true`). Without one, **Fetch the page now** makes one GET (plus its
robots.txt): only to the site's own hosts, with QC's usual User-Agent, private addresses refused and every redirect
re-checked, at most 4 at a time.

## Non-Domain / environment URL audit (additional report)

An extra report, built from what the crawl already recorded (`qc6/host_audit.py`). Crawling, extraction,
deduplication, validation, exclusions and the existing reports are unchanged, and so is the health score.

Every reportable URL and image found on the pages (links, canonical, hreflang, Open Graph, JSON-LD, iframes,
images) whose host isn't the primary domain is classified by the site's host policy:
* **QA / UAT / Dev / staging:** a subdomain of the primary domain whose labels match the patterns (bmqa, qa-www,
  bmuat, uat2, dev, staging, preprod, sit...), or localhost / an IP address.
* **Allowed subdomain:** listed in `allowed_subdomains`.
* **Other subdomain:** any other subdomain, listed for review.
* **External** (or **External (allowed)**).

JS, CSS, tag managers and tracking URLs stay excluded. Each row has: source page, template, component, found and
normalized URL, host, primary domain, classification, HTTP/HTTPS, status, where it redirects, first seen on,
occurrences and remarks.

`Non_Domain_URL_Audit.xlsx` (in the report ZIP, and on its own from *Download report → Non-domain URL audit*):
* **Summary** (the policy and counts);
* **Issues:** QA / UAT / Dev URLs aggregated by Classification x Host x Template x Component, with the affected pages
  and examples (one row = one ticket);
* **Hosts**;
* **All non-domain URLs.**

QA / UAT / Dev hosts also become problems (`ENV_URL_QA` / `_UAT` / `_DEV`, one per host), grouped into tickets by
Template + Component like every other issue.

Policy per site, `settings.host_policy` (all optional):
`{"primary_domain": "example.com", "allowed_subdomains": ["api", "cdn*"], "qa_patterns": [...],
"uat_patterns": [...], "dev_patterns": [...], "flag": ["QA", "UAT", "Dev / staging"], "external_allowed": ["youtube.com"]}`.
The primary domain defaults to the registrable domain of the crawled host (www.example.com → example.com).
Patterns are globs on each subdomain label. A site's own patterns replace the defaults.

## Post-crawl work, background reports, disk retention

Measured on the 20,000-page benchmark check (8.6 lakh link placements), same data before and after:

| | Before | After |
|---|---|---|
| CSV package inside the check | 45.8 s | 32.6 s (made once, no separate ZIP; quick integrity check; trust gate PASS) |
| Complete report ZIP | 86.6 s, blocking the worker | 25.6 s, built in the background while the next check crawls |
| Disk per check | 1.3 GB | 690 MB; 46 MB once older than the newest 5 checks of the site |

* **Made once:** the crawl's 18-file CSV package (every link, unique URL, image, SEO fact, issue, reconciliation,
  excluded URL) is no longer zipped on its own. The complete report ZIP takes those files as its `data/` (hard
  links, no copy) instead of writing its own CSVs again. The unzipped copies of both are deleted as soon as the ZIP
  is verified. *Download report → Complete report (ZIP)* is the one download (the old `package.zip` link serves it).
* **Non-domain audit at scale:** Excel lists every QA / UAT / dev / subdomain row and groups external URLs by URL x
  component (a social link in every footer is one row); every row is in `data/Non_Domain_URLs.csv`. Host parsing is a
  plain string split (12 s less on 10 lakh URLs).
* **Background reports:** a finished check queues its report (`reports.status = queued`). The worker's report loop
  builds the ZIP, then sends the summary e-mail, while the next check already crawls. A job interrupted by a worker
  stop goes back in the queue on the next start. *Rebuild* queues one too.
* **Retention** (`QC6_KEEP_FULL_DATA`, default 5): for finished checks older than the newest 5 of each site, the
  working files are removed: crawl database, Parquet link data, fingerprints, raw-HTML archive, unzipped folders.
  The complete report ZIP is kept, and so is everything in Postgres (pages, problems, tickets, scores, history). It
  never touches a check whose report is queued or building, or one without a ready ZIP. Those older checks' Data
  explorer, Links explorer and queue then say so; their ZIP downloads as before. `QC6_KEEP_FULL_DATA=0` turns it off.

## Data explorer (SQL on the crawl data)

**Data explorer** (URL QC menu) runs your own SELECT queries on a check's crawl database (`runs/<check>/coverage.db`):
results table, row count, time taken, pages of 50-500 rows, CSV export (up to 10 lakh rows), example queries and every
table and column one click away. Ready-made views: `pages`, `links` (each link with its target's status), `url_status`
(each unique address, checked once, with `reuse_count`), `images`, `issues`; the raw engine tables (`url_results`,
`on_page_validation_cache`, ...) work too, e.g. `SELECT * FROM url_results WHERE final_status_code = 404`.

Safe and light: the file is opened read-only and SQLite itself refuses anything but reading (no INSERT/UPDATE/DELETE,
ATTACH, PRAGMA, extensions); one statement at a time; 30 s time limit; at most 3 queries at once. The database is in
WAL mode, so a query never blocks a running check. Every query is written to the audit log.
## Speed on slow sites and honest network remarks

* **Where a check's time goes.** At the agreed rate the crawl itself is the floor: a site with N pages needs about
  N plus its internal links, redirects and images in requests, at 12 a second by default (5,000 pages: about 8 min).
  QC uses about 93% of that rate. To go faster, raise *Requests a second* in **Settings** (up to 200) for a site you
  run, after agreeing it with whoever runs its servers and CDN; QC still slows down by itself on 429 / 5xx answers.
* **A Full check now crawls at the whole agreed rate.** It used to hold back the real-browser visitors' share (20%)
  during the crawl, though the visits only start after it, so a Full check crawled at 9.6 of 12 requests a second.
  About 20% less crawl time on every Full check, with the same rate limit towards the site.
* **Anchor text opens at once.** The report is worked out once per check and kept next to its link data (0.15 s on
  5,000 pages the first time, about 0.1 ms after that; on 300,000 pages the first time takes seconds, then it is
  instant), and the same check always gives the same answer.
* **Requests in flight follow the site's answer time.** Each host's limit is sized as agreed rate x answer time
  (Little's law), so a site that takes 3-6 s per page still gets its full agreed rate instead of about 5 pages a second.
  The rate itself (req/s, Crawl-delay, slow-down on 429/5xx) is unchanged: a slow site is not hit harder.
* **Network failures are retried, then checked a second time.** Connection, DNS and timeout errors are retried at least
  twice with back-off. At the end of the crawl every link or image that still failed for a network reason (or a 502-504)
  is checked again with longer timeouts: each host at most as many at a time as the crawl's own minimum for it (the
  site: its page concurrency; any other host: its per-host limit), 32 at most in all, and every request still waits for
  the site's rate / the host's budget and their cool-downs. The remark then says *worked on a second check* (with the
  first error) or *confirmed on a second check*. A busy moment no longer shows a working URL as "DNS / network issue".
  A check that is resumed after a restart lists again the URLs that failed before it and were not checked twice yet.
  `QC6_RECHECK_CONCURRENCY=8` with `QC6_RECHECK_PER_HOST=8` is the earlier schedule (8 at a time over all hosts).
* **Precise remarks**: DNS temporary failure vs host name not found, connection timeout vs response timeout, connection
  refused, connection reset, SSL certificate vs handshake. When QC's own connection pool is full, the request waits and
  is not counted against the website.

## Email summary after every check (SMTP)

**Email summary** (URL QC menu, owners only) holds the workspace's SMTP settings: host, port, security (STARTTLS,
SSL/TLS or none for a local relay), username, password, sender, recipients (up to 20), on/off, and whether to attach
the Management report. **Send test e-mail** tries the settings before you save them.

When a check completes (not single-URL / spot checks), QC e-mails a summary:
* **Check:** crawl job ID, sitemap / source, start, finish, total time, and an overall status (completed successfully /
  with problems / failed, with what needs attention).
* **Pages:** URLs submitted, duplicates removed from the input, crawled, processed, failed, 200 / 3xx / 4xx / 5xx, no answer.
* **Links:** extracted page-to-URL pairs, unique URLs, duplicate URLs skipped (result reused), 200 / 3xx / 4xx / 5xx,
  DNS / network, timeout and SSL failures, blocked, and links that worked on a second check.
* **Images, report generation status and ticket processing status.**

The Management report is built, then **verified** (file exists, not empty, a complete .xlsx with no damaged parts)
before it is attached. If it is over `QC6_MAIL_MAX_ATTACH_MB` (default 20 MB) the e-mail says so and goes without it.
A temporary SMTP error is retried once. The outcome goes on the check's timeline, and the screen shows the last one.
**Send the summary of check N now** re-sends any check.

Security: the password is encrypted with `QC6_SECRET_KEY` (AES-256-GCM) and never sent to the browser (the screen
only shows that one is saved). Line breaks are refused in every field (no header injection). Only owners can change
or test the settings. Changes are written to the audit log.

## Scheduled checks with e-mail alerts

**Schedules** (URL QC menu; owners and editors change them, everyone can look) repeats a check on a timetable:

- **What:** a sitemap (read again before every check, so new pages come in and removed ones drop out) or one of your
  earlier lists (a sheet or typed pages: the same pages every time; a list read from a sitemap can also be kept fixed).
- **When:** every day, Monday to Friday, Saturday and Sunday, once a week, or every N hours (at most once an hour), at a
  time in your time zone. Turning a schedule back on, or changing it, counts from then: missed runs aren't fired at once.
- **Speed:** the usual one for the number of pages, or a preset.
- **Only one check per site at a time:** when another check of the site is running, the schedule waits and starts as soon
  as the site is free.

The worker fires schedules (it looks once a minute), so a worker must be running. **Run now** starts one at once.

After the check, once its report is built, the schedule compares it with its own previous check (for a sitemap
schedule's first check: the site's previous full check) and e-mails according to its setting:

| E-mail setting | Sends |
|---|---|
| Only when something got worse (default) | an alert, with the full summary and report below it |
| Summary after every check | the usual summary e-mail; alerts at the top when something got worse |
| No e-mail | nothing (the checks still run and show in QC) |

Alert rules (each can be turned off): the health score fell by N points (5); new critical / high problems, or fixed
problems that came back; broken pages or broken links up by N (10); the check failed or the sitemap couldn't be read.
An alert's subject reads `[QC alert] host - Health score fell from 82 to 74 (-8 points) (+1 more)`.

It uses the SMTP settings from **Email summary** (the "send after every check" switch there doesn't need to be on), and
the schedule's own recipients, or else the ones in the e-mail settings. Each card shows the next run, the last check, what
got worse (or "Nothing got worse") and the last five e-mails, including ones that weren't sent and why.

## AI drafts (local by default; OpenAI, Gemini or Anthropic if you choose)

QC drafts fixes with a free local model by default. To use a cloud service instead, set `QC6_AI_PROVIDER` to `openai`, `gemini`
or `anthropic`, `QC6_AI_MODEL` to a model your account can use, and that service's key. **Connections** shows which one is in use;
with a cloud service, the fix's evidence and the page's text are sent to it (the Problems screen says so next to the button).
`QC6_OPENAI_BASE_URL` points the OpenAI option at any compatible server (Azure OpenAI, LM Studio, vLLM).

With Ollama (free, nothing leaves your machine):


1. Install Ollama from https://ollama.com and start it.
2. `ollama pull qwen2.5:3b` (about 2 GB; any model works, set `QC6_AI_MODEL`).
3. Open a fix; under **Draft with local AI** choose **Write a draft**. You get specific steps, and for title / description problems a proposed
   title and description with their lengths checked. Approve, edit or reject; nothing changes on your site.

The model sees only QC's evidence for that fix and the page's own text, and is told not to follow instructions in it.
With Ollama nothing leaves your machine.

## Connections: PageSpeed Insights, a Looker Studio feed, the command line and MCP

**More tools › Connections** shows the AI service, which extra page checks are on, and the two ways to use QC from outside.

* **PageSpeed Insights.** Set `QC6_PSI_API_KEY` (a free Google API key) or `QC6_PSI=1`. The extra checks then add Google's lab scores
  and the Chrome UX Report's real-visitor LCP, INP and CLS (page-level when Google has it, else the whole origin). A page whose
  real visitors get a slow or average experience is reported as *Real visitors get a slow experience*. Lighthouse on this machine
  (`QC6_LIGHTHOUSE_CMD`) is used instead when set.
* **Looker Studio / Google Sheets / Excel feed.** **Make a feed link** gives three CSV links for the site: `checks.csv` (one row per
  check: pages, OK / redirect / error pages, health score, problems found by severity), `problems.csv` (open problems) and
  `segments.csv`. In Google Sheets put `=IMPORTDATA("<checks link>")` in A1 and add the sheet to Looker Studio as a data source.
  The link is the key (no sign-in), so it is shown once; QC keeps only its SHA-256. Replace it or turn it off any time.
* **Looker Studio connector.** `looker/` holds a Looker Studio Community Connector (Apps Script). Deploy it once and
  paste a feed link into it; Looker Studio then gets the feed as typed fields (dates, numbers, links, sums and
  averages), with no sheet in between. The steps are in [looker/README.md](looker/README.md).
* **Command line** (for cron, CI and scripts; on the QC machine, from the project folder):

  ```bash
  python -m qc6.cli check --sitemap https://www.example.com/sitemap.xml --wait --fail-on critical
  ```

  `check` takes `--sitemap`, `--url` (repeatable) or `--urls-file` (`-` for stdin), `--browser`, `--speed`, and either `--wait`
  (for the worker) or `--run-here` (runs it in this process, no worker needed). Also `sites`, `status <check> [--wait]`,
  `problems <site> [--severity high]`, `page <url>`,
  `problem <id> [--status in_progress|fixed_pending_check|wont_fix|open] [--owner email|nobody] [--comment …] [--ticket https://…]`,
  `export <check> --as-file report|csv|xlsx|workbook|crawl --out <folder>` and `open <file.qccrawl>`.
  `--json` prints data; the exit code is 0 when done, 1 when the check failed or found problems at the `--fail-on` level, 2 for
  bad input. `--as you@example.com` (or `QC6_AS`) picks who it acts as; viewers can read but not start checks.
* **MCP server** for Claude Desktop, Claude Code, Cursor and other assistants: a stdio server started with
  `python -m qc6.mcp_server` (working folder: this project; `QC6_DATABASE_URL`, and `QC6_AS` with several workspaces). Its tools:
  `list_sites`, `start_check`, `check_status`, `list_problems`, `page_info`, and `update_problem`: set a problem's status,
  assign it, comment on it or link a ticket. Only an editor or owner can do that, and only a check can mark a problem
  verified. Nothing it offers deletes anything. What it does goes in the problem's history and in the audit log under
  that member.

Both use the database directly, like the worker, so they run only where QC runs; there is no API key to leak.

## QC's own sign-in (no identity provider)

```bash
export QC6_AUTH=local QC6_SECRET_KEY='any long random text'
python -m qc6.admin set-password lead@example.com        # asks for the password (10+ characters)
```

Members sign in with e-mail and password; under **Your account** they change their password, turn on two-factor
(any authenticator app; 10 single-use recovery codes) and sign out. 5 wrong passwords lock an account for 15
minutes. Lost phone: `python -m qc6.admin reset-2fa lead@example.com`. Opening QC over plain http? Also set
`QC6_COOKIE_SECURE=false`.

**Self sign-up (off by default).** To let colleagues make their own accounts, list your e-mail domains and set up mail:

```bash
export QC6_SIGNUP_DOMAINS='example.com, example.in'     # only these addresses can sign up
export QC6_SMTP_HOST=smtp.example.com QC6_PUBLIC_URL=https://qc.example.com   # the e-mail link proves the address
```

The sign-in screen then shows **Create an account**. The person types their work e-mail and a password; QC e-mails a
link valid for 24 hours, and opening it makes the account. Until then nothing exists (the chosen password waits
already hashed). New accounts are viewers in the first workspace; `QC6_SIGNUP_ROLE=editor` and
`QC6_SIGNUP_WORKSPACE=<id>` change that, and a sign-up never makes an owner. The answer is the same whether or not
the address already has an account (that address gets an e-mail saying so instead of a link), so the form can't be
used to find out who has one. Each sign-up is in the audit log (`auth.signup`).

## Moving from QC V5

```bash
python -m qc6.admin list-sites
python -m qc6.import_v5 list   path/to/qc_v5/audit_cache.db                     # what's in the V5 database
python -m qc6.import_v5 import path/to/qc_v5/audit_cache.db --site 1 --v5-data path/to/qc_v5/data/onpage
python -m qc6.admin import-v5-config 1 path/to/qc_v5/.env                       # page limit, timeout, retries, rate
```

Each completed V5 audit becomes a V6 check (oldest first), its issues become fixes through the same grouping and
wording a V6 check uses, links and images go into the explorer, and the V5 trust gate is carried over when
`--v5-data` is given. Importing again skips audits already imported; the V5 database is only read. V5 kept no page
HTML, so imported page types come from URL patterns (or the site's `data-pageType`), and imported checks had no
real-browser visits. The check page says so.

## Operations

* `GET /metrics`: Prometheus text: waiting/running checks, oldest waiting check, check ETA, visits and their failure
  share, hosts that paused QC, open fixes, journey outcomes, free disk. Suggested alerts are in `qc6/metrics.py`.
* Every change a person makes is in the `audit_log` table (who, what, when).
* API reads carry an `ETag`; send `If-None-Match` to get `304 Not Modified`. Responses are `no-store`.

## Upgrading to the Phase 2 rules (migration 030)

`python -m qc6.db.migrate` applies `030_fix_remaps.sql` after `029`. The migration is additive and quick. It adds one
fix status (`superseded`), one nullable column and the `fix_remaps` ledger. It does not touch existing fixes.

**First check of each site after the upgrade.** Fixes are moved in that check, not in the migration:

* A V5 problem that sat under the generic "Page check" / "Link check" moves to its specific rule. It keeps its
  status, findings, comments, owner and ticket link (`fixes_renamed` in the check summary).
* A generic fix is marked `superseded` when it is split into one fix per address, or when it collides with a
  specific fix that already exists for the same problem. It stays readable as history, is never counted as open or
  fixed, and points to the fixes that replaced it (`fixes_superseded`).
* Group tickets follow the renamed issue types.
* That one check costs about 2.2–2.3x a normal fix update. In the validation benchmark (local database, synthetic data,
  8 problems per page) this was 16.9 s instead of 7.3 s at 5K pages, and 32.9 s instead of 15.2 s at 10K pages.
  Later checks are back to normal (6.4 s and 12.0 s). The crawl itself is not affected. Real sites with more
  problems per page will take longer.
* Every fix update takes a per-site lock, not only the first remap. Checks of the **same site** wait for each other
  while their fixes are updated; other sites are not blocked.

**Rolling back.** Stop the workers. Run `python scripts/phase2_identity_rollback.py` (dry run), then add `--apply`.
After that, run the SQL in the header of `030_fix_remaps.sql`. Successor fixes created after the upgrade stay. Details
are in `docs/implementation/PHASE_2_RULE_COVERAGE_AUDIT.md` (8.6, 8.9) and `PHASE_2_VALIDATION_REPORT.md`.

## From the CrawlPulse documents

The CrawlPulse 3.0 feature catalog was compared with V6. Already covered by the V5 engine inside V6: redirect chains
and loops, orphan pages, exact duplicate titles / descriptions / content, missing and multiple canonicals, sitemap
lastmod checks, hreflang, thin content, soft 404, structured data. Added: worker heartbeat and recovery (FEAT-19-02),
crawl scope and staging access (FEAT-02-02/03), URL inventory and lifecycle (FEAT-03-02/03), check comparison
(FEAT-17-02), internal PageRank and depth (FEAT-09-02), canonical target validation (FEAT-11-01), near-duplicate
clustering (FEAT-10-02), Search Console / GA4 sync, striking distance and cannibalisation (FEAT-12/13/14), opportunity
score and buckets (FEAT-15, FEAT-01-04), executive PDF (FEAT-18-02). Also added:
AI recommendations with a free local model (FEAT-16), password sign-in with TOTP (FEAT-20-03) and product-page data
checks (FEAT-08-02).

## Measured

| Run (simulated site, 30 req/s) | Result |
|---|---|
| Coverage, 2,000 pages | 78 s end to end in V6 (crawl, page types, V5 report package, Parquet facts, fixes): 73,503 links, 50,061 images, trust gate PASS |
| Full, 2,000 pages | 224 s: coverage, then 25 real-browser visits at human pace (6 visitors), then journeys |
| **10,000 pages at the default speed (Standard, 12 req/s)**, `scripts/bench_site.py` | **15 min 53 s** end to end (sitemap to report): 429,970 links, 60,000 images, 10,651 unique URLs and 2,000 unique images each checked once (100 x 301 -> 200, 50 x 404 found and placed on their pages); full workbook 11 s |
| Large site speed (16 -> 18 req/s), same stand-in site | held 16.0 req/s steady, no slow-downs; 3 lakh pages at that rate is about 5¾ h (Standard: about 7½ h) |
| **Slow site (every page 3-6 s), 1,000 pages, Standard 12 req/s**, `scripts/bench_site.py --slow 3,6` | before: 5 min 12 s (3.2 pages/s, 7.3 of 12 req/s used); now: **2 min 55 s** (11.7 of 12 req/s), identical results (42,970 links, 6,000 images, 7,196 findings) |
| **Full check, 5,000 pages, Standard 12 req/s** (coverage, analysis, real-browser visits, report ZIP) | **10 min 18 s**: crawl 8 min 52 s for about 5,950 requests to the site (93% of the agreed 12 a second; at least 8 min 16 s is needed at that rate), page weight 14 s, report package 8 s, problems and fixes 10 s, visits 1 min 26 s, report ZIP 12 s. Every screen's data answers in under 0.3 s on this check |
| V5 engine alone, 300,000 pages | 3 h 22 min end to end (V5 benchmark) |

## Status against the delivery plan (blueprint §16)

| Phase | State |
|---|---|
| 0 Foundations | Done: schema + migrations, API, web app, compose file, CI workflow (GitHub Actions), sign-in (trusted proxy or OIDC bearer). Keycloak itself is deployed by you (any OIDC provider works) |
| 1 Coverage on new storage | Done: V5 engine inside V6, state in Postgres, link/image facts in Parquet + DuckDB (explorer, CSV export), live progress over SSE, pause/resume |
| 2 Fixes and inbox | Done |
| 3 Real-visitor review | Done, including visual change between checks |
| 4 Journeys | Done: YAML, runner, filmstrip, irreversible-action guard, schedules, recorder (Playwright codegen → steps), Slack/Teams alerts |
| 5 Integrations | Done: GA4-led sampling, Nu HTML checker, LanguageTool, local Lighthouse, GitHub/Jira tickets with status sync, V5 free integrations |
| 6 Hardening | Partly: security headers, SSRF guard on every browser request, webhook/ticket hosts allow-listed, every CSV and Excel export keeps crawled, uploaded and Search Console text as text (never a spreadsheet formula), auth tests, dependency audit in CI, Prometheus metrics, audit log of every change, ETag, end-to-end UI test with axe (0 serious/critical on every screen, light and dark). Not done: an external security review, a 300K-page run inside V6, behaviour against a real Akamai/Cloudflare edge |
| Migration (§15) | Done: V5 importer (audits → checks and fixes), V5 presets and settings, V5 `.env` import. V5 retirement is your call after two V6 checks per site match V5 within the trust gate |

Known limits: in a full check the real-visitor stage starts after the coverage stage (the blueprint runs them in
parallel); visits need the page types the coverage stage produces. Live progress for a check started elsewhere
arrives over SSE only while the page is open.

## Web UI: Tailwind, shadcn layout and the Corbel look

The web app (`web/`) is React + TypeScript + Vite, with Tailwind CSS v4 (utilities only, no preflight, so QC's own
stylesheets keep control of the base styles) and the shadcn project layout:

| Path | What lives there |
|---|---|
| `web/components.json` | shadcn config: aliases `@/components`, `@/components/ui`, `@/lib/utils` |
| `web/src/components/ui/` | Drop-in UI components (shadcn CLI target). `npx shadcn add <name>` writes here. |
| `web/src/lib/utils.ts` | `cn()` = `clsx` + `tailwind-merge` |
| `web/src/styles/tailwind.css` | Tailwind theme + utilities layers |
| `web/src/styles/corbel-theme.css` | QC's look, after the Corbel dashboard: cool mesh, white glass, ink pills, pastel tiles |

`@/` maps to `web/src`, so components copied from shadcn or 21st.dev, which import `@/components/ui/...` and
`@/lib/utils`, work without edits. Keeping them all in `components/ui` keeps generated primitives apart from QC's
own screens (`src/views`).

How the app is wired:

| Library | Where | What it does |
|---|---|---|
| TanStack Query | `web/src/query.ts`, `useLoad` in `web/src/ui.tsx` | Every screen loads through `useLoad`. Requests for the same thing are shared, a screen you come back to shows what it had while it refreshes, and failed loads are not retried behind your back (the screen shows the error and **Try again**). |
| React Router | `web/src/main.tsx` | Hash router: addresses stay `#/view?params`, so saved links keep working. `go(view, params)` navigates from code. |
| Zustand | `web/src/store.ts` | The site being shown, light / dark theme (saved in the browser), the Ctrl+K quick jump and the phone menu. |
| React Hook Form + Zod | `web/src/lib/forms.ts` | Sign-in, two-factor, password change and reset, and the Email summary settings. Mistakes are listed before anything is sent; the server checks the same rules again. |

`components/ui/corbel-sales-dashboard.tsx` is the Corbel reference component (needs `motion` and `lucide-react`). It
shows a demo shop, so it is not a QC screen: run `npm run dev` and open `/#corbel-demo` to see it. Production builds
leave it out. QC's Content-Security-Policy blocks inline `<style>` tags, so a component's embedded stylesheet has to
move to a `.css` file next to it (as `corbel-sales-dashboard.css` does).
