# Developer setup and validation

The checks a change must pass before review, in the order CI runs them. Running QC itself is in `README.md` ("Start it"); the test suites in more depth are in `docs/TESTING.md`.

## 1. Setup

| Need | Version |
|---|---|
| Python | 3.11, 3.12 or 3.13 (3.11 is the minimum and the lint target) |
| PostgreSQL | 14 or later; an **empty** database for the tests, never one with data and never production |
| Node.js | 22 (CI); ESLint 10 needs ^20.19, ^22.13 or >= 24 |
| Chromium | through Playwright, for the browser tests |

```bash
pip install -r requirements.txt
```

```bash
pip install -r requirements-lint.txt
```

```bash
python -m playwright install chromium
```

```bash
cd web
```

```bash
npm ci
```

Secrets stay out of the repository: `.env` is git-ignored, and `var/secret.key` lives in the data folder. Never commit either, nor a local database file.

## 2. The checks, in CI order

| # | Check | Command | CI job |
|---|---|---|---|
| 1 | Python lint | `ruff check .` | Lint · Python (Ruff) |
| 2 | Dependencies install without compiling on every platform | `python scripts/check_wheels.py requirements.txt` | Wheels |
| 3 | Web type check + build | `cd web && npm run build` (runs `tsc --noEmit` first) | Linux · Python 3.12 |
| 4 | Web lint | `cd web && npm run lint` | Linux · Python 3.12 |
| 5 | Web unit tests | `cd web && npm run test:coverage` (or `npx vitest run`) | Linux · Python 3.12 |
| 6 | Backend suite | `QC6_TEST_DATABASE_URL=postgresql://USER:PASSWORD@127.0.0.1:5432/qc6_test python -m pytest -q` | Linux 3.11 / 3.12 / 3.13, macOS 3.12, Windows 3.12 |

On Windows, use PowerShell's `$env:QC6_TEST_DATABASE_URL = "..."` and add `-rs` to see the five skipped tests (POSIX signals).

A change that touches the web app also rebuilds `web/dist` (tracked in git) and commits it separately:

```bash
cd web && npm run build
```

## 3. Before opening a pull request

1. `ruff check .` and `npm run lint` pass. Do not add a global ignore; a reviewed false positive gets a line-level `# noqa: <code>` or `eslint-disable-next-line <rule>` with a reason.
2. The relevant tests pass locally. Run the full backend suite when shared code changed (about 30 minutes; the browser tests are the slowest).
3. A behaviour change comes with a test that fails without it.
4. Report results as they are: the commit tested, the counts, anything skipped and why. A platform counts as passed only when its CI job ran and passed.
5. Brand-neutral fixtures only: `example.test`, `example.com`, `example-shop.test` and other reserved names.

## 4. Optional validations

| Validation | Command | When |
|---|---|---|
| Excel validation pack | `python scripts/excel_validation_pack.py make out/pack` then `verify out/pack --libreoffice` | after changing a workbook writer; the Windows/Excel steps are in `EXCEL_COMPATIBILITY_VALIDATION.md` |
| Structural check of any workbook | `python -m qc6.xlsx_check file.xlsx` | when a report looks wrong in a spreadsheet application |
| Dependency advisories | `pip-audit -r requirements.txt`; `cd web && npm audit` | before a release |
| Backup / restore | `RELIABILITY_AUDIT.md` §3 | before upgrading PostgreSQL or moving a server |

## 5. Known test-suite caveat

Some test modules set `QC6_*` variables at import. Importing a module that reads `qc6.settings` at the top of a new test file can change their behaviour when files run in a different order (`RELIABILITY_AUDIT.md` §4). Import application modules inside the tests when in doubt.
