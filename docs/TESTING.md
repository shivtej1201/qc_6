# Running the tests (Linux, macOS, Windows)

The backend suite (`tests/`, pytest) needs an empty PostgreSQL database; each test module creates what it needs.
The web app has its own component tests (`web/`, Vitest). CI (`.github/workflows/ci.yml`) runs both; the commands
below are the same ones.

## 1. Backend suite

Python 3.11, 3.12 or 3.13, PostgreSQL 14 or later, and Chromium for the browser tests:

```bash
pip install -r requirements.txt
python -m playwright install chromium
```

Point the suite at an **empty** database (it drops and recreates the `public` schema):

* Linux / macOS:
  ```bash
  export QC6_TEST_DATABASE_URL=postgresql://postgres:PASSWORD@127.0.0.1:5432/qc6_test
  python -m pytest -q
  ```
* Windows (PowerShell):
  ```powershell
  $env:QC6_TEST_DATABASE_URL = "postgresql://postgres:PASSWORD@127.0.0.1:5432/qc6_test"
  python -m pytest -q -rs
  ```

`-rs` lists skipped tests with their reasons (Windows skips five, see §4).

Never point `QC6_TEST_DATABASE_URL` at a database with data in it, and never at production.

### Useful variables
| Variable | Effect |
|---|---|
| `QC6_TEST_DATABASE_URL` | the empty test database (default `postgresql://postgres@127.0.0.1:5432/qc6_test`) |
| `QC6_TEST_XLSX_CHECK=0` | turns off the Excel structural check that runs on every workbook a test writes (on by default) |
| `QC6_TEST_XLSX_KEEP=<folder>` | copies every workbook the tests write into the folder, for a manual pass in Excel (`docs/implementation/EXCEL_VALIDATION.md`) |
| `QC6_TEST_LIGHTHOUSE=<path>` | the Lighthouse binary for the optional Lighthouse tests (skipped when unset) |

### Run part of the suite
```bash
python -m pytest -q tests/test_export.py               # one file
python -m pytest -q -k "sitemap and not e2e"           # by name
python -m pytest -q --durations=20                     # the 20 slowest tests at the end
```

The browser tests (`tests/test_e2e_*.py`) use the built web app in `web/dist`, which is committed, so they need no
Node. They are skipped if `web/dist` is missing.

## 2. Web app

Node 22, as in CI (the test toolchain in #146, jsdom 31, needs Node 22.22.2 or later):

```bash
cd web
npm ci
npm run build          # type-check + production build into web/dist
npm test               # Vitest component tests
npm run test:coverage  # the same, with a coverage summary (report only, no threshold)
npm audit              # dependency advisories
```

After changing anything under `web/src`, rebuild and commit `web/dist`: the backend serves it and the browser tests
use it.

## 3. What CI runs

| Job | Platform | Runs |
|---|---|---|
| Linux · Python 3.11 / 3.12 / 3.13 | ubuntu-latest, PostgreSQL 16 service | full backend suite; on 3.12 also the web build, Vitest and Lighthouse |
| macOS · Python 3.12 | macos-latest, Homebrew PostgreSQL 16 | full backend suite |
| Windows · Python 3.12 | windows-latest, the runner's PostgreSQL | full backend suite (`-rs`) |
| Wheels | ubuntu-latest | every pinned package has a wheel for macOS, Windows and Linux on 3.11–3.13 |

CI runs on every pull request and on every push to `main`; a newer push to a pull request cancels its older run.

## 4. Known platform differences
* **Windows skips five tests**, each because it sends POSIX signals (SIGTERM / SIGKILL) that Windows does not have.
  On Windows the worker is stopped with Ctrl+Break by `launcher.stop()`, which other tests cover:
  `test_perf_1c_workers.py:260`, `test_recovery.py:79`, `test_worker_supervision.py:113`, `:125`, `:163`.
* **Windows is slower**: the same suite takes about 2.3× as long as on Linux (55 min against 24 min for 2,216 tests),
  most of all in tests that open many local connections (spider, fix verification, link checks).
* **macOS** has only `127.0.0.1` as loopback; CI adds `127.0.0.2`–`127.0.0.9` (`sudo ifconfig lo0 alias …`), which the
  stand-in sites use. Do the same to run the full suite on a Mac.
