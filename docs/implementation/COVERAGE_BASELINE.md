# Test coverage baseline (Phase 1, 23 December 2026)

Measured on `ui/p1-foundations` at `7cf30ed` (main `47d42ba` plus Phase 1). This is a record, not a gate: no
threshold is set, and nothing fails when a number drops. A phase that lowers a number says so in its report
("Do not reduce test coverage to make a phase pass").

## Frontend (Vitest, `web/`)

Runs in CI on every push and pull request (`npm run test:coverage`, test job). 74 tests.

| Measure | Covered | Total | % |
|---|---|---|---|
| Lines / statements | 1,794 | 3,620 | 49.55 |
| Branches | 673 | 909 | 74.03 |
| Functions | 174 | 444 | 39.18 |

- The design-system components (`web/src/components/ui/`) are at 100% lines, except `SectionNav` (18.75%) and
  `IconButton` (50%).
- 0%: `main.tsx`, `motion.ts`, `palette.tsx`, `wakeLock.ts`, `lib/forms.ts`. The screens and the shell are
  checked end to end by the Python Playwright tests (`tests/test_e2e_*.py`), which this number does not count.

Run locally: `cd web && npm run test:coverage` (writes `web/coverage/`, ignored by git).

## Backend (pytest, `qc6/`)

Measured once, locally, not in CI. Tracing cost almost nothing here (24 min 17 s against 24 min 23 s without it, Python 3.13), so CI could run it, but that adds the `coverage` package to CI's Python dependencies: a separate decision.

| Measure | Covered | Total | % |
|---|---|---|---|
| Lines (`qc6/`, 130 files with code) | 18,184 | 20,061 | 91 |

- Same 1936 tests as CI, all passed, fresh Postgres database, 24 min 17 s.
- Counts code run inside the pytest process only. Servers the end-to-end tests start in a subprocess are not
  traced, so the true figure is at least this. `engine/` (the V5 engine) is not included.
- Lowest: `admin.py` 0% (70 lines), `db/find_server.py` 27%, `mcp_server.py` 47%, `launcher.py` 61%.
- Selected: `api/app.py` 88%, `domain/fixes.py` 100%, `remap.py` 94%, `report.py` 96%, `seo_report.py` 94%,
  `workers/analysis.py` 99%.

Run locally (needs the `coverage` package; Postgres as for the normal suite):

```
QC6_TEST_DATABASE_URL=postgresql://... PYTHONPATH=.:engine python -m coverage run --source=qc6 -m pytest -q tests/
python -m coverage report --skip-empty
```
