# Admin and Setup Guide

For whoever installs QC, keeps it running, backs it up and updates it. Full reference: `README.md` (Start it,
Configuration) and `.env.example`.

## 1. What QC needs

| | |
|---|---|
| Python | 3.11 to 3.13 (the `python3` that ships with macOS is too old) |
| Database | PostgreSQL 16 |
| Browser | Chromium, for real-visitor checks and the PDF (installed with the packages) |
| Disk | the data folder (`var` by default) holds crawl files, screenshots and reports |
| Platforms checked | Windows and macOS (the same code); Linux and Docker also work |

## 2. Install and start

### Windows
1. Install Python 3.11+ from python.org and tick **Add python.exe to PATH**.
2. Install PostgreSQL 16; note the password of the `postgres` user; keep port 5432.
3. Double-click **start.bat**. The first start installs everything (a few minutes), asks for the PostgreSQL password
   when needed (not saved), creates the `qc6` database and opens http://127.0.0.1:8003.

To skip the question, set it first in PowerShell: `$env:QC6_DB_PASSWORD = "your password"`.

### macOS
1. `brew install python@3.12 postgresql@16`, then `brew services start postgresql@16`
   (or Postgres.app and the python.org installer).
2. Double-click **start.command** (or `./start.sh`). If macOS blocks it, right-click → Open once.

### Docker
```bash
export QC6_SECRET_KEY='any long random text'
docker compose up -d --build
docker compose run --rm api python -m qc6.admin create-workspace "My workspace" you@example.com "Your Name"
docker compose run --rm api python -m qc6.admin set-password you@example.com
```
Then open http://localhost:8003 and sign in.

**Stop:** Ctrl+C, or close the window. A running check goes back to the queue first and carries on at the next start.
**Another port:** `PORT=8004 ./start.sh` (macOS / Linux) or `set PORT=8004` then `start.bat`.

## 3. Configuration

Copy `.env.example` to `.env` (never commit it) and fill in what you need. Only `QC6_*` names and `PORT` are read; a
variable already set in the shell wins. The most used:

| Variable | What for |
|---|---|
| `QC6_DATABASE_URL` / `QC6_DB_PASSWORD` | the database; the password on its own needs no escaping |
| `QC6_DATA_DIR` | the data folder (default `var`) |
| `QC6_TIMEZONE` | the time zone new sites and schedules start with, and the one used when theirs is missing or unknown: when a scheduled check runs, the browser's clock during a check, times on Ops tickets. Default `Asia/Kolkata`; a name like `Europe/London` or `UTC`. Reports (PDF, Excel, e-mail) show times in the site's time zone and name it (`21:45 IST`; Excel titles and cells say `Asia/Kolkata`); CSV files keep UTC text |
| `QC6_SECRET_KEY` | encrypts saved passwords (SMTP, staging logins). Made on first start in `var/secret.key` if not set |
| `QC6_AUTH` | sign-in: `local` (QC's own e-mail + password, optional two-factor), `proxy`, `oidc`, or `dev` (this machine only) |
| `QC6_ALLOWED_HOSTS` | names the server answers to besides localhost (e.g. your reverse proxy's domain) |
| `QC6_COOKIE_SECURE` | `false` only when QC is opened over plain http with `local` sign-in |
| `QC6_SMTP_*`, `QC6_MAIL_FROM`, `QC6_PUBLIC_URL` | e-mail: summaries and password reset |
| `QC6_GITHUB_TOKEN`, `QC6_JIRA_TOKEN` | Create ticket in GitHub / Jira |
| `QC6_AI_PROVIDER`, `QC6_AI_MODEL` + key | AI drafts and the optional vision checks (`ollama` local by default; `openai`, `gemini`, `anthropic`) |
| `QC6_PSI_API_KEY` | PageSpeed Insights, when Lighthouse isn't installed |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | Search Console and GA4 for Search growth |
| `QC6_KEEP_METRICS_DAYS` | days to keep per-minute figures of finished checks (default 90) |
| `QC6_KEEP_HTML` | `true` keeps every page's HTML (large; off by default) |

Many server options can also be changed without a restart in **Settings** (the owner of the first workspace): a
value saved there wins over the environment within a minute. **Keys, passwords and sign-in settings stay in the
environment only.**

## 4. Accounts and roles (`QC6_AUTH=local`)

- Create the first workspace and owner with `python -m qc6.admin create-workspace …` and `set-password …`.
- Roles: **owner** (everything, including Clear all data and server settings), **editor** (run checks, change
  fixes, decide images), **viewer** (read only).
- Self sign-up is off unless `QC6_SIGNUP_DOMAINS` lists allowed e-mail domains; new accounts get `QC6_SIGNUP_ROLE`
  (default `viewer`).
- Users manage their password and two-factor sign-in under **Account**.

## 5. Backups

QC has its own backup command, so you don't need PostgreSQL's tools (`pg_dump`) on the computer. It saves the
database and the data folder (`var`, including **`var/secret.key`**) together, as they must be.

### Make a backup

From the QC folder, with the same settings QC runs with (`.env`):

```
python -m qc6.admin backup
```

This writes a new folder under `backups/` beside the data folder, named with the date and time. To choose the
folder, give it: `python -m qc6.admin backup D:\QC-backups\2027-01-02`. The folder must be new or empty.

- It can run while QC is running: the database is read as one consistent moment. A check that is running is saved
  as it stood at that moment (the command says so); for a backup you mean to restore from, make it when no check is
  running.
- `--no-files` saves the database only. Back up the data folder some other way then, or saved passwords can't be
  read after a restore.
- Log files (`var/logs`) and earlier backups kept in the data folder (`var/backups`) are not included.
- With Docker, run it in the `api` container and give a folder on a mounted volume, for example
  `docker compose exec api python -m qc6.admin backup /data/backups/today`, then copy it off the machine with
  `docker compose cp api:/data/backups/today ./today`. A folder outside `/data` is lost with the container.

What is in the folder: `manifest.json` (when, which QC version, each table's row count, and a checksum of every
file), `db/` (each table, compressed) and `files.zip` (the data folder).

**Keep it like the data itself.** It holds `secret.key` and every saved setting. Never send a backup, `secret.key`
or `.env` by e-mail or chat, and never commit them.

### Check a backup

```
python -m qc6.admin verify-backup <folder>
```

Every file is compared with its checksum; a damaged or changed backup is reported, with the file.

### Restore

1. Stop QC (the server and its workers).
2. Point QC at a **new, empty** database and an **empty** data folder: in `.env`, give `QC6_DATABASE_URL` a new
   database name (QC creates it) and `QC6_DATA_DIR` a new folder.
3. Run `python -m qc6.admin restore <folder>`.
4. Start QC.

Restore never replaces anything:

- It refuses a database that already has tables, and a data folder that already has any of the backup's files or a
  different `secret.key`.
- The backup is checked first (every checksum, and that no file in it would land outside the data folder). Nothing
  is written if a check fails.
- If the restore fails part-way, what it made is removed (the database, if restore created it), so the same restore
  can simply be run again.

A backup made by an older QC can be restored by a newer one: the database is rebuilt as it was, then brought up to
date. A backup made by a newer QC is refused; update QC first.

### Without QC's command

PostgreSQL's own `pg_dump` / `pg_restore` work too. Back up the data folder at the same time, and keep
`secret.key`: without the same key (or `QC6_SECRET_KEY`), saved passwords can't be read and must be entered again.

## 6. Updates

1. Stop QC (Ctrl+C). Running checks go back to the queue.
2. Update the code (`git pull` on `main`, or unpack the new release) and back up first (§5).
3. Start QC again. It installs new packages and upgrades the database tables by itself. Older crawl files open as
   they are: new columns are added with empty values, and their workbooks show `NOT RECORDED` where a value wasn't kept.
4. Confirm the **Command Center** opens and a short spot check runs.

For changes to QC itself, follow SOP §12 (pull requests, approval, stacked PRs into `main`).

## 7. Security rules that stay on

- QC refuses to crawl private and internal addresses (SSRF protection), checking every address and redirect.
  `QC6_ALLOW_PRIVATE_TARGETS=true` exists **for local testing only**; never set it on a real server.
- QC follows robots.txt, paces its requests per host, cools down on errors and identifies itself
  (`QC-Audit/6.0`, `X-QC-Audit`). It never disguises itself or works around bot protection.
- Crawled text can never become an Excel formula (cells are written safely).
- `SECRET_IN_PAGE` reports the kind and line of a credential found in a page, never its value.
- The server answers only the names in `QC6_ALLOWED_HOSTS` and refuses changes sent from other websites.
- `/metrics` is for this machine only unless `QC6_METRICS_TOKEN` is set.

## 8. Health checks

| Look at | Healthy |
|---|---|
| The start window / service log | no repeating errors; "worker running" |
| **Crawl queue** | checks move from queued to running to completed |
| **Command Center** | opens quickly; the last check's date is what you expect |
| Disk | the data folder has room for the next check's crawl file and screenshots (evidence cap 500 MB) |

### The health address

`GET /api/v2/health` answers without sign-in, for an uptime monitor, a load balancer or a container health check:

| Answer | Meaning |
|---|---|
| **200**, `"status": "ok"` | the database answers, every migration is applied, a worker reported in the last 45 s, over 1 GB free |
| **200**, `"status": "degraded"` | QC serves, but no worker is running (checks wait in the queue) or the data folder has under 1 GB free |
| **503**, `"status": "unavailable"` | the database doesn't answer, or an update's migration hasn't run yet |

Opened on the server itself (`curl http://127.0.0.1:8003/api/v2/health`), it also shows the figures: database answer
time, migrations applied, workers busy and idle, free disk. From anywhere else it shows only each check's status.

### Log files

Each part of QC writes its own file in the data folder's `logs` folder: `api.log` for the web app and
`worker-<id>.log` for each worker. A file rotates at 10 MB and the 5 previous ones are kept (at most 60 MB each).
Passwords, tokens and keys are masked before anything is written. Send a log file when reporting a problem; read it
first if you want to be sure what it contains.

| Setting | Default | Effect |
|---|---|---|
| `QC6_LOG_FILES` | `1` | `0` turns the files off (the window or service log still shows warnings and errors) |
| `QC6_LOG_DIR` | `<data>/logs` | another folder for the files |
| `QC6_LOG` | `INFO` | the level written: `DEBUG`, `INFO`, `WARNING` or `ERROR` |
