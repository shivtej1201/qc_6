# E2E testing: CrawlPulse QC V6

End-to-end testing of every entry point of QC V6 against the real app, a real PostgreSQL and local fixture sites.
Start with **E2E_MASTER_TEST_REPORT.md**.

| Document | What it covers |
|---|---|
| [E2E_MASTER_TEST_REPORT.md](E2E_MASTER_TEST_REPORT.md) | Executive summary, counts, coverage, defects, performance, risks, exact commits |
| [APPLICATION_ENTRY_POINT_INVENTORY.md](APPLICATION_ENTRY_POINT_INVENTORY.md) | Every way into QC and its status |
| [FRONTEND_ROUTE_COVERAGE.md](FRONTEND_ROUTE_COVERAGE.md) | Every screen, tab and deep link × state × width; navigation; invalid input |
| [USER_WORKFLOW_TEST_REPORT.md](USER_WORKFLOW_TEST_REPORT.md) | Workflows A–I, security, API sweep, command line |
| [API_INTEGRATION_TEST_REPORT.md](API_INTEGRATION_TEST_REPORT.md) | The API sweep, operation coverage, the UI and API matrix |
| [SITEMAP_QC_E2E_REPORT.md](SITEMAP_QC_E2E_REPORT.md) | Sitemap QC on a fixture with every outcome |
| [REPORT_EXPORT_VALIDATION.md](REPORT_EXPORT_VALIDATION.md) | Every report and export, opened and reconciled |
| [CROSS_PLATFORM_TEST_REPORT.md](CROSS_PLATFORM_TEST_REPORT.md) | What ran where; CI results |
| [DEFECT_AND_REGRESSION_REGISTER.md](DEFECT_AND_REGRESSION_REGISTER.md) | 12 defects, fixes, regression tests, open items |
| [RELEASE_READINESS_ASSESSMENT.md](RELEASE_READINESS_ASSESSMENT.md) | Verdict, evidence, risks |
| `E2E_MASTER_TEST_REPORT.pdf` | The master report as a PDF |
| `E2E_RESULTS.xlsx` | Summary, every result, API operations, defects (structural and LibreOffice checks only; Microsoft Excel not used) |
| `evidence/` | Result records of every pass, aggregates, API sweeps, defects data, selected screenshots |

The harness is in `scripts/e2e/`.

## Test data

Everything is local and brand-neutral. No public website is contacted, and no real customer data is used.

- **`.test` host names.** Add one line to the hosts file (Linux and macOS `/etc/hosts`; Windows
  `C:\Windows\System32\drivers\etc\hosts`), then remove it afterwards:

  ```
  127.0.0.1 good-site.test faulty-site.test nositemap-site.test bench-site.test
  ```

- **Fixture sites.** `scripts/e2e/fixture_sites.py PORT LOGDIR` serves `good-site.test` (a clean sitemap tree),
  `faulty-site.test` (21 sitemap files, one per outcome) and `nositemap-site.test` on one port, and logs every
  request. The content site (30 pages, with titles, links, images and one formula-like title) is the test suite's
  `FixtureSite` (`tests/fixture_site.py`).
- **Mail.** `platform_checks.py` starts an SMTP sink on 127.0.0.1 itself. Its password is random for each run and is
  never printed.
- **Each pass gets its own empty PostgreSQL database and data folder.** Never use a shared or production database.
  `QC6_ALLOW_PRIVATE_TARGETS=true` is set only for the instance under test, because the fixtures are on this machine.
  The SSRF phase starts a second instance without it.

## Reproducing the runs

PostgreSQL 16 on 127.0.0.1, Python 3.11+ with `requirements.txt`, and Playwright's Chromium. Run from a checkout of
the commit to test (`git rev-parse HEAD`). One pass, step by step:

1. Create the database:

   ```bash
   psql -h 127.0.0.1 -U postgres -c "CREATE DATABASE qc6_e2e"
   ```

2. Start the fixture sites in one terminal:

   ```bash
   python scripts/e2e/fixture_sites.py 8765 out/fixlog
   ```

3. Start the content site in another terminal; it prints its address:

   ```bash
   (cd tests && python -c "import time; from fixture_site import FixtureSite; s = FixtureSite(); print(s.base, flush=True); time.sleep(10**6)")
   ```

4. Start QC in a third terminal, the documented way, with its own data folder:

   ```bash
   QC6_ALLOW_PRIVATE_TARGETS=true QC6_NO_BROWSER=1 PORT=8097 QC6_DATA_DIR=out/data QC6_DATABASE_URL=postgresql://postgres@127.0.0.1:5432/qc6_e2e python -m qc6.launcher 2>&1 | tee out/launcher.log
   ```

5. Run the routes and workflows, giving the content site's address from step 3. `E2E_DATA_DIR` is QC's data folder
   from step 4: the reports phase looks there for leftover temporary files (without it, only `/tmp` is looked at):

   ```bash
   E2E_DATA_DIR=out/data python scripts/e2e/programme.py --app http://127.0.0.1:8097 --out out --pass-no 1 --db postgresql://postgres@127.0.0.1:5432/qc6_e2e --content http://127.0.0.1:PORT --phase routes-empty --phase sites --phase crawl --phase crawl-control --phase sitemaps --phase fixes --phase reports --phase routes-data
   ```

6. Run the settings, API, security, worker and restart phases:

   ```bash
   python scripts/e2e/platform_checks.py --app http://127.0.0.1:8097 --out out --pass-no 1 --db postgresql://postgres@127.0.0.1:5432/qc6_e2e --phase mail --phase server-settings --phase api-sweep --phase ssrf --phase worker-kill --phase restart
   ```

7. Run the command-line checks, on a fresh database of their own:

   ```bash
   python scripts/e2e/cli_checks.py --tree . --out out/cli --pass-no 1 --db-base postgresql://postgres@127.0.0.1:5432 --site http://good-site.test:8765 --workbook out/downloads/run1-centre-full_audit.xlsx
   ```

8. Build the inventory and aggregate everything (summary, API coverage, workbook):

   ```bash
   python scripts/e2e/inventory.py out/inventory.json
   ```

   ```bash
   python scripts/e2e/report.py --inventory out/inventory.json --defects docs/e2e-testing/evidence/defects.json --withdrawn docs/e2e-testing/evidence/withdrawn.json --out out/agg --pass "1|$(git rev-parse --short HEAD)|this tree|out/results.jsonl|out/launcher.log,out/restart_launcher.log,out/ssrf_launcher.log"
   ```

The worker and restart phases signal the launcher listening on `--app`'s port. Run them only against an instance you
started. Docker followed README "Docker". On this test machine only, three lines that trust its TLS proxy were added
for pip, plus a compose override with a fixture site in the compose network (`QC6_ALLOW_PRIVATE_TARGETS` for it).

## Statuses

- **PASS:** behaved as expected on the real app.
- **FAIL:** a defect.
- **BLOCKED:** cannot be tested here, with the reason.
- **NOT APPLICABLE:** the check doesn't apply.
- **NOT EXERCISED:** testable, but not tested in these runs. This is a gap, and it is never PASS.

A result withdrawn as a test error is listed with its reason (`evidence/withdrawn.json`). When a check ran more than
once, the latest record is its result, and the earlier ones are kept as superseded.
