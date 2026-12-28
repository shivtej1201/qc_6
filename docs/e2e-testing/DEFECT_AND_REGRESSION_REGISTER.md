# Defect and regression register

12 defects were found by the end-to-end runs: 0 P0, 3 P1, 5 P2,
4 P3. 10 are fixed in
[shivtej1201/qc_6#156](https://github.com/shivtej1201/qc_6/pull/156) (branch `fix/e2e-found-defects`, head 9b4d0a4), each with the
smallest change that removes it and a regression test that fails without the fix. 2 are open (P3), with a
recommended fix below. Nothing was merged.

Priority scale: P0 data loss, security breach or the product unusable for everyone; P1 a security gap, or a supported
way of using QC that stops working; P2 wrong behaviour with a workaround; P3 cosmetic, accessibility or a narrow case.

## Register

| # | Priority | Area | Defect | Found by | Status | Fix | Regression test | PR |
|---|---|---|---|---|---|---|---|---|
| D-09 | P1 | Security (SSRF) | With a proxy on this machine (HTTPS_PROXY=http://127.0.0.1:<p>), every connection to 127.0.0.1 on any port skipped the address check; a check of http://127.0.0.1:<other port>/ read that service's robots.txt | P-S1, second instance without QC6_ALLOW_PRIVATE_TARGETS (2 requests reached the local service) | Fixed in PR | engine/qcv5/crawler/safe_net.py: the proxy is exempted by (host, port), not host alone | tests/test_safe_net_proxy.py (4 tests, real sockets) | #156 |
| D-05 | P1 | Live updates / API | Each Live page left behind leaked one database connection (the release in the stream's finally was cancelled with the stream); after 10, every API call and shutdown hung | Hung launcher during pass 1; reproduced with 10 closed streams (API timed out after 15 s) | Fixed in PR | qc6/api/app.py: release in a shielded cancel scope with a timeout | tests/test_stream_release.py (12 streams, real uvicorn, pg_stat_activity) | #156 |
| D-06 | P2 | Launcher / worker | SIGTERM to the launcher stopped the server but left the worker process running | Orphaned workers after stopping launchers during pass 1 | Fixed in PR | qc6/launcher.py: on POSIX, SIGTERM becomes SystemExit(143) so the worker is stopped | tests/test_worker_supervision.py::test_launcher_stopped_with_sigterm_stops_its_worker_too | #156 |
| D-12 | P1 | Docker (docker compose up --build) | The Docker image could not be built, so the documented Docker install (README 'Docker') could not start: the base image (Playwright 1.49, Ubuntu 22.04) has Python 3.10 while requirements.txt needs 3.11+ (fastapi 0.164.0 'No matching distribution found'), and its browsers were 1.49's against a Playwright 1.63 pin | C-12 (pass 2): docker build failed at pip install on main's Dockerfile and requirements.txt | Fixed in PR | Dockerfile: FROM mcr.microsoft.com/playwright/python:v1.63.0-noble (the pinned Playwright version; Ubuntu 24.04, Python 3.12) | tests/test_dockerfile.py (2 tests: image version = playwright pin; the image's Python meets requires-python) + C-12 run end to end twice on 9b4d0a4 | #156 |
| D-11 | P2 | Launcher (restart) | Starting QC right after stopping it was refused for about a minute with "Something is already using port … (another QC window?)": the launcher's port check bound without SO_REUSEADDR, so the stopped server's TIME_WAIT connections counted as another program | P-I3 (pass 3): Ctrl+C then start again was refused for 120 s. A/B under the same conditions: b8048fb refused, 2afa564 answered in 0.5 s; pass 4 (9b4d0a4): P-I3 PASS twice | Fixed in PR | qc6/launcher.py: port_free() sets SO_REUSEADDR on POSIX, as uvicorn does; a real listener is still refused; Windows unchanged | tests/test_launcher_port.py (2 tests, real sockets; POSIX) | #156 |
| D-08 | P2 | Fix management | "Check this fix now" could never verify a fix after a narrower spot check had seen it: it rechecked the spot check's pages, not the pages the fix is judged on | W-E2 (pass 2): a 30-page fix got a 1-page recheck | Fixed in PR | qc6/fix_tools.py: fix_pages() reads the pages of last_seen_run | tests/test_fix_recheck_pages.py (real crawls) | #156 |
| D-03 | P2 | Site management (validation) | A site address with a space, a no-break space or a control character in the host was accepted | W-B2-1 (passes 1 and 2) | Fixed in PR | qc6 normalise_address refuses such hosts with a plain message | tests/test_sites_wp3.py::test_normalise_address_refuses_spaces_in_the_host (+1) | #156 |
| D-04 | P2 | Reports | Reports with ?run= naming another site's check quietly showed a different check as if it were the one asked for | Reports deep-link checks (pass 1) | Fixed in PR | web Reports: says the check isn't this site's and which one is shown | web/src/views/__tests__/reports-run-param.test.tsx (3) | #156 |
| D-07 | P3 | Frontend (phone) | On a phone (390 and 360 px) the Live screen's spot-check and import notices didn't wrap, so the page scrolled sideways | R-data-phone-live (pass 2) | Fixed in PR | web Live: the notices may wrap | tests/test_e2e_live_notice.py (real browser) | #156 |
| D-01 | P3 | Frontend (accessibility) | Site and Live screens showed no page heading (h1) for an unknown or invalid id or a failed load | RI-*-site?id=999999, site?id=abc, live?run=999999 (passes 1 and 2) | Fixed in PR | web Site and Live: page heading above the not-found message and the error box | web/src/views/__tests__/site-states.test.tsx (3), live-states.test.tsx (2) | #156 |
| D-10 | P3 | Frontend (shell) | A tab opened before any site existed keeps showing New check on every screen, under that screen's title (e.g. 'Command Center'), after a site is added elsewhere (another tab, the CLI, the API), until the page is reloaded. The shell loads the site list once (main.tsx:226) and reloads it only when a site is created from that tab's Start screen | R-data-tablet-today and R-data-phone-today (pass 2), R-data-tablet-today and R-data-phone-today (pass 3): screenshot shows the 'Command Center' bar over the New check form while a site with a finished check exists | Open (recommended fix below) | Recommended: while the shell knows no site, reload the site list on navigation (main.tsx, one effect), and title the screen 'New check' when that is what it shows. Not changed in this round: the shell has no component test yet to hold a regression test |  |  |
| D-02 | P3 | Build | Tailwind also scans the committed web/dist, so a build can depend on the previous build's output | Rebuilding web/dist for #156 | Open (needs its own change) | Not fixed: changing what Tailwind scans can change the committed CSS; it needs its own review |  |  |

## Open defects

**D-10 (P3), the shell keeps its first site list.** `web/src/main.tsx` loads the site list once
(`useLoad(() => api.sites(), [])`). It reloads only when New check adds a site, and with no site it renders New check
for every route, under that route's title. A tab opened before any site existed (or signed in before one was added,
as in the Docker run) keeps showing New check after a site is added somewhere else (another tab, the CLI, the API),
until the page is reloaded. Found by R-data-tablet-today and R-data-phone-today (passes 2 and 3, screenshot
`evidence/screenshots/D-10_tablet_today.png`) and seen again in the Docker run (`docker_live.png`). Recommended fix:
while the shell knows no site, reload the list on navigation (or on window focus). Add a component test for the
shell with it. There is none yet to hold a regression test, which is why this was not fixed in #156.

**D-02 (P3), Tailwind scans the committed `web/dist`.** A build can depend on the previous build's output. Changing
what Tailwind scans can change the committed CSS, so it needs its own change and review. It did not affect #156 (the
rebuilt CSS is byte-identical).

## Merging #156 together with #155

[shivtej1201/qc_6#155](https://github.com/shivtej1201/qc_6/pull/155) (connection-loss recovery) touches the same code in
three places. A trial merge of both onto main (scratch tree, not pushed) passed both PRs' tests with this resolution:
in `/api/v2/stream`, keep #155's `_listener_gone` check inside #156's shielded release (on its own, #155 still has
D-05); in `port_free`, both PRs make the same D-11 change; in `Live.tsx`, keep #155's outage condition and #156's
heading; rebuild `web/dist`. The details are in both PR descriptions.

## Test errors (withdrawn, not defects)

| Pass | Result id | Reason |
|---|---|---|
| 2 | R-data-desktop-journeys?run=1 | Test error: the route list sent a check id to journeys?run=, which takes a journey-run id. 'Journey run not found' is the right answer. The route list no longer does this. |
| 2 | R-data-tablet-journeys?run=1 | Test error: as R-data-desktop-journeys?run=1. |
| 2 | R-data-phone-journeys?run=1 | Test error: as R-data-desktop-journeys?run=1. |
| 2 | PHASE-restart | Test error: the harness read a killed worker's zombie entry and crashed before stopping anything. Fixed in the harness; the rerun's P-I2 and P-I3 records are the results. |

Other harness mistakes were fixed and their checks run again. The superseded records stay in the results files
(`superseded` in `evidence/summary.json`): P-H2's SMTP sink not offering AUTH, P-H5 comparing "36.0" with "36" as text,
P-API2 expecting the wrong CSRF answer for this sign-in mode, P-S1 first expecting a refusal when the site is created
(QC refuses at fetch time), a busy port making the first SSRF rerun BLOCKED, P-I1 killing the worker after the check
had already finished, and C-5 started against the wrong fixture site (records kept in `cli_wrong_site`, not counted).


---

Tested trees: main **9ba9f33** (pass 2), **b8048fb** (pass 3: #156 before D-11 and D-12), **9b4d0a4** (pass 4: #156 as it stands). Every figure here comes from `evidence/` (see README.md).
