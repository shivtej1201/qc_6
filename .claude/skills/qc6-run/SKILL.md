---
name: qc6-run
description: Start QC V6 (CrawlPulse) locally and drive it - the API, the web app and a check against a local test site. Use when asked to run, start, demo or screenshot the app, or to see a change working in the real app rather than only in tests.
---

# Run QC V6 and drive it

QC V6 is a FastAPI server (`qc6.api.app`) plus a worker, started together by `qc6/launcher.py`, serving the
committed web app from `web/dist` on `http://127.0.0.1:$PORT` (default 8003). It needs PostgreSQL 14+.

## 1. Start it

For users: `./start.sh` (Linux), `start.command` (macOS) or `start.bat` (Windows). These scripts set up
`.venv`, Chromium and the database tables, then run the launcher.

For development, in a shell with the requirements installed (`pip install -r requirements.txt`,
`python -m playwright install chromium`):

```bash
export QC6_DATABASE_URL=postgresql://postgres@127.0.0.1:5432/qc6_dev   # a database of its own, never production
export QC6_DATA_DIR=$PWD/var/dev QC6_ENV_FILE=none PORT=8003   # inside var/, which git ignores
export QC6_ALLOW_PRIVATE_TARGETS=true   # lets QC check 127.0.0.x (the test site below); local testing only
python -m qc6.launcher            # migrates the database, starts the worker and the web app; Ctrl+C stops both
```

- It is ready when `curl -s http://127.0.0.1:8003/api/v2/auth/mode` answers (`{"mode": "dev", ...}`).
- Sign-in: the default `QC6_AUTH=dev` has none. On first start it creates a workspace and its owner
  (`QC6_OWNER_EMAIL`, default `owner@localhost`), and every request acts as that owner. `dev` is refused with
  `QC6_ENV=production`. To test real sign-in, use `QC6_AUTH=local` (e-mail and password; cookie `HttpOnly`,
  `SameSite=Strict`).
- `QC6_SECRET_KEY` (or the generated `secret.key` in the data folder) encrypts saved connections. Never commit it.

## 2. Give it a site to check: never a real site

Use the bundled test site. It serves a main site, an image CDN and "other sites" on `127.0.0.1-3`:

```bash
python scripts/bench_site.py --pages 200 --port 8900 &
```

Without `QC6_ALLOW_PRIVATE_TARGETS=true` when the launcher starts, QC refuses `127.0.0.x` (SSRF protection). Never
set it on a shared or production install.

Then, in the web app: **Sites → Add site** with `http://127.0.0.1:8900`, then **New check**.

## 3. Drive it, then look

- API: `curl -s http://127.0.0.1:8003/api/v2/sites` (dev mode), or with `-b cookies.txt` after
  `POST /api/v2/auth/login` in local mode.
- Screens: Playwright/Chromium against `http://127.0.0.1:8003/`. Take a screenshot and look at it. A blank page
  usually means `web/dist` is broken: run `pytest tests/test_web_dist_consistent.py`.
- If you changed `web/src`, rebuild first: `cd web && npm ci && npm run build`.

## 4. Stop

Ctrl+C in the launcher's terminal stops both the worker and the web app. Stop the test site by its process id.
Stop only what you started.
