# E2E master test report: CrawlPulse QC V6

## Executive summary

**Testing.** Every entry point of QC V6 was tested end to end against the real app, a real PostgreSQL 16 and local,
brand-neutral fixture sites:
- the web app: every screen, at three widths, in two data states;
- the REST API and its event stream;
- the launcher, the start scripts and Docker;
- the worker and the command-line modules;
- e-mail and settings.

No public site was contacted and no response was mocked.

**Defects.** The runs found **12 defects: 3 P1, 5 P2, 4 P3** (no P0).
10 are fixed in
[shivtej1201/qc_6#156](https://github.com/shivtej1201/qc_6/pull/156), each with a regression test that fails without its
fix. Two P3s are open. On the fixed code, every check that ran passed except the open P3 D-10. main as tested is not
ready for release (three P1s). With #156 it is ready, subject to its review and its CI. Six of seven jobs passed; the macOS job has not run, because no GitHub macOS runner was available in three attempts (RELEASE_READINESS_ASSESSMENT.md).

| | |
|---|---|
| main tested | **9ba9f333d2411db01a21642b98a0add0e8eca1bb** (CI run 52081208123: 7 of 7 jobs passed) |
| Fixes tested | **b8048fb3201ba5104679058ebdd9de96bced32ea** (pass 3) and **9b4d0a4cc03934aac30331f51424327b9df8644f** (pass 4, #156's head) |
| Results, pass 2 (main) | 388 results: PASS 368, FAIL 16, WITHDRAWN (test error) 4 |
| Results, pass 3 (b8048fb) | 380 results: PASS 377, FAIL 3 |
| Results, pass 4 (9b4d0a4) | 8 results: PASS 6, BLOCKED 2 |
| Frontend route coverage | 100% of the 44 addresses in the route list (menu, tabs, deep links), 3 widths, both states: 210 route checks |
| Workflow coverage | 9 of 9 workflows (A–I), plus security, API and command line |
| Entry points | launcher, start.sh, Docker, worker and all command-line modules PASS on the fixed code; start.command, start.bat (no macOS or Windows machine) and the Docker https profile (needs a public domain) BLOCKED |
| API operations exercised | 87.4% of 174; a success seen for 42.5% |
| Defects | 12 found, 10 fixed in #156, 2 open (P3) |
| Backend suite | 3182 passed, 0 failed (b8048fb) |

## Environment and baseline

- **Machine:** Linux (Ubuntu 24.04).
- **Software:** Python 3.13.18; PostgreSQL 16.15; Node 22.23.5; Chromium from Playwright 1.63.0; LibreOffice 24.2.7.2.
- **Key packages:** fastapi 0.164.0, uvicorn 0.54.0, starlette 1.11.2, asyncpg 0.32.0, httpx 0.28.1, openpyxl 3.1.5.
- **Migrations:** 33 (001–033). A second run applies none (C-1).
- **Start-up:** QC is started with `python -m qc6.launcher` (what the start scripts run). `./start.sh` from a fresh
  checkout answered in 11.8 s; started again it answered in 1.1 s. Docker answered 7 s after `compose up`.
- **Fixture sites:** each served on this machine under a `.test` name; see README.md.
  - a content site of 30 pages;
  - `good-site.test`, sitemap-driven;
  - `faulty-site.test`, with 21 sitemap files covering every outcome;
  - a counting server for the SSRF checks;
  - a local SMTP sink;
  - a fixture site inside the compose network for Docker.
- **Data:** each pass used its own database and data folder.

## Passes

| Pass | Tree | What ran | Results |
|---|---|---|---|
| 1 | 869d0a4 (an older main) | the programme, while it was being written | supporting evidence only, not counted |
| 2 | main 9ba9f33 | everything: routes, workflows, platform phases, CLI ×2, Docker build | PASS 368, FAIL 16, WITHDRAWN (test error) 4 |
| 3 | b8048fb (#156 before D-11/D-12) | everything again; CLI ×2; the D-11 A/B | PASS 377, FAIL 3 |
| 4 | 9b4d0a4 (#156 head) | what changed after b8048fb (restart ×2, API sweep ×2), start.sh ×2, Docker ×2, start.command and start.bat | PASS 6, BLOCKED 2 |

b8048fb and 9b4d0a4 differ only in `port_free` in `qc6/launcher.py` (D-11), the Dockerfile and two test files (D-12).
Everything they share was tested on b8048fb. What changed was tested again on 9b4d0a4.

## Defects

| # | Priority | Defect | Status |
|---|---|---|---|
| D-09 | P1 | With a proxy on this machine (HTTPS_PROXY=http://127.0.0.1:<p>), every connection to 127.0.0.1 on any port skipped the address check; a check of http://127.0.0.1:<other port>/ read that service's robots.txt | Fixed in PR (#156) |
| D-05 | P1 | Each Live page left behind leaked one database connection (the release in the stream's finally was cancelled with the stream); after 10, every API call and shutdown hung | Fixed in PR (#156) |
| D-06 | P2 | SIGTERM to the launcher stopped the server but left the worker process running | Fixed in PR (#156) |
| D-12 | P1 | The Docker image could not be built, so the documented Docker install (README 'Docker') could not start: the base image (Playwright 1.49, Ubuntu 22.04) has Python 3.10 while requirements.txt needs 3.11+ (fastapi 0.164.0 'No matching distribution found'), and its browsers were 1.49's against a Playwright 1.63 pin | Fixed in PR (#156) |
| D-11 | P2 | Starting QC right after stopping it was refused for about a minute with "Something is already using port … (another QC window?)": the launcher's port check bound without SO_REUSEADDR, so the stopped server's TIME_WAIT connections counted as another program | Fixed in PR (#156) |
| D-08 | P2 | "Check this fix now" could never verify a fix after a narrower spot check had seen it: it rechecked the spot check's pages, not the pages the fix is judged on | Fixed in PR (#156) |
| D-03 | P2 | A site address with a space, a no-break space or a control character in the host was accepted | Fixed in PR (#156) |
| D-04 | P2 | Reports with ?run= naming another site's check quietly showed a different check as if it were the one asked for | Fixed in PR (#156) |
| D-07 | P3 | On a phone (390 and 360 px) the Live screen's spot-check and import notices didn't wrap, so the page scrolled sideways | Fixed in PR (#156) |
| D-01 | P3 | Site and Live screens showed no page heading (h1) for an unknown or invalid id or a failed load | Fixed in PR (#156) |
| D-10 | P3 | A tab opened before any site existed keeps showing New check on every screen, under that screen's title (e.g. 'Command Center'), after a site is added elsewhere (another tab, the CLI, the API), until the page is reloaded. The shell loads the site list once (main.tsx:226) and reloads it only when a site is created from that tab's Start screen | Open (recommended fix below) |
| D-02 | P3 | Tailwind also scans the committed web/dist, so a build can depend on the previous build's output | Open (needs its own change) |

Details, fixes and regression tests are in DEFECT_AND_REGRESSION_REGISTER.md.

## Performance observations

Measured on this machine during the runs. These are observations, not benchmarks.

**Crawl and Sitemap QC**
- A 30-page check completed in 5 s (W-C2).
- The faulty sitemap check took 75 s, mostly the fixture's deliberate timeout and slow files (W-F1).
- A 3-page CLI check took 1.6 s (C-3).
- In Docker, a 4-page check took 4 s.

**Reports**
- Direct downloads took 0.1–0.3 s each.
- Background builds took 1.1–3.2 s (the PDF is slowest at 3.2 s).

**Stop, restart and recovery**
- On main, after Live pages had been open, Ctrl+C did not stop QC within 60 s (D-05). On the fixed code it stopped
  in 0.5–2.5 s.
- After a stop, QC answered again in 0.5–1.1 s (b8048fb refused the restart for 120 s: D-11).
- After a worker was killed mid-check, the check resumed and completed (P-I1, about 60 s including the supervisor's
  restart).

**Programme phases (b8048fb)**

| Phase | Time |
|---|---|
| Empty-state routes | 102 s |
| Data-state routes | 167 s |
| Sitemap phase | 125 s |
| Reports phase | 35 s |

The API sweep of 147 calls took 1 s.

**Docker**
- The image built in 98 s uncached.

## Risks and limitations

See RELEASE_READINESS_ASSESSMENT.md. In short:
- the successful paths of 100 API operations were not run;
- macOS and Windows were run by CI only;
- no Microsoft Excel run;
- two P3s are open;
- #155 and #156 need the documented resolution when both are merged.

## Evidence

The `evidence/` folder holds:
- every result record (`results/pass2.jsonl`, `pass3.jsonl`, `pass4.jsonl`);
- the aggregate (`summary.json`, `api_operations.json`) and the API sweeps;
- the defect register data and the withdrawn results;
- selected screenshots.

`E2E_RESULTS.xlsx` has the same data as sheets. `E2E_MASTER_TEST_REPORT.pdf` is this report as a PDF. The ZIP evidence
package (built after every file was verified) adds every screenshot of passes 2 and 3, the downloaded reports, and the
logs.


---

Tested trees: main **9ba9f33** (pass 2), **b8048fb** (pass 3: #156 before D-11 and D-12), **9b4d0a4** (pass 4: #156 as it stands). Every figure here comes from `evidence/` (see README.md).
