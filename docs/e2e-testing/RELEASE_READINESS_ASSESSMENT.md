# Release readiness assessment

## Verdict

- **main as tested (9ba9f33): not ready.** It has three P1 defects:
  - **D-09:** with a proxy on this machine, the address guard let checks reach local services.
  - **D-05:** each closed Live page leaked a database connection, and after ten of them the app stopped answering.
  - **D-12:** the Docker image cannot be built, so the documented Docker install cannot start.

  It also has five P2 defects (D-03, D-04, D-06, D-08, D-11).
- **main with #156 (9b4d0a4): ready, on three conditions.**
  1. #156's CI is green on 9b4d0a4. Now: run 52129001169 on 9b4d0a4: cancelled 1, success 6. The macOS job never got a runner in three attempts,
     so it has to be re-run when GitHub has macOS capacity (main, #155 and #157 passed on macOS).
  2. #156 is reviewed and merged, which only the owner may do.
  3. If #155 is merged too, it is merged with the resolution in DEFECT_AND_REGRESSION_REGISTER.md. Otherwise #155
     brings D-05 back.

  On 9b4d0a4's code, every check that ran passed, except D-10 (P3, open).

## Evidence for the verdict

| Area | Result on the fixed code | Source |
|---|---|---|
| Frontend routes (210 route checks, 53 navigation, 56 invalid input) | all PASS except D-10 (2 route checks, P3) | FRONTEND_ROUTE_COVERAGE.md |
| Workflows A–I, security, API sweep, command line | all PASS (b8048fb, then 9b4d0a4 for what changed after it) | USER_WORKFLOW_TEST_REPORT.md |
| SSRF guard with a local proxy | 0 requests reach the local service (main: 2) | P-S1 |
| Worker killed mid-check | resumed, completed once, 30 of 30 pages, no duplicates | P-I1 |
| Ctrl+C, restart, data kept | 0.5 s to stop, 0.5–1.1 s to answer again, counts unchanged, old report downloads | P-I2, P-I3 (9b4d0a4, twice) |
| Docker | builds and runs end to end (twice) | C-12 |
| Backend suite | 3182 passed, 0 failed (b8048fb) | CROSS_PLATFORM_TEST_REPORT.md |
| API server errors | none in 6233 logged requests | API_INTEGRATION_TEST_REPORT.md |
| Secrets | the SMTP password is never returned by the API or stored in plain text (P-H1); the password and key appear 0 times in the Docker logs (C-12); no credentials in these reports | — |

## Risks and limits

1. **API success paths: 42.5% of operations were seen succeeding.** The
   rest answered correctly to unknown or invalid input (78 operations) or were not called
   (22). Most need data or services the fixtures don't provide (Search Console,
   issue trackers, AI, log files, feeds, journeys, extraction rules). QC's own sign-in flows (2FA, password change and
   reset, signup) were not run end to end. Recommendation: add fixtures for these before claiming them, starting with
   sign-in (it guards a networked install).
2. **macOS and Windows were not run by hand.** Their CI suites pass, but start.command, start.bat and the window
   behaviour are BLOCKED here.
3. **Microsoft Excel was not used.** The workbooks pass structural checks, `qc6.xlsx_check` and LibreOffice. No
   Microsoft Excel claim is made.
4. **D-10 (P3, open):** a tab opened before any site existed shows New check until reloaded.
5. **D-02 (P3, open):** web builds can depend on the committed `web/dist`.
6. **Scale:** these runs used fixture sites of up to 40 pages (500 sitemap URLs). Performance at scale is covered by
   the earlier benchmarks in `docs/release`, not re-measured here. No 1M benchmark was run.
7. **#155 and #156 conflict in three places.** Merging one after the other needs the resolution described.

## Not changed by this testing

Scoring weights, rule semantics, severities, fix identity, request rates, worker counts, Excel writer defaults
(compression still off), retry policies, host cooldowns and robots handling. Missing and future `<lastmod>` remain
informational and unscored.


---

Tested trees: main **9ba9f33** (pass 2), **b8048fb** (pass 3: #156 before D-11 and D-12), **9b4d0a4** (pass 4: #156 as it stands). Every figure here comes from `evidence/` (see README.md).
