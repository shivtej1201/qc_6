# Frontend route coverage

Every screen in the menu, the hidden account screen, every site tab and 14 deep links were opened in Chromium against
the real app. Each was opened in an empty workspace and in one with data (sites, checks, problems, reports), at three
widths: desktop 1366 px, tablet 820 px, phone 390 px.

What each route check does (`scripts/e2e/programme.py`, `phase_routes`): it opens the address directly, waits until
the screen settles (no fixed sleeps: network idle plus a stable heading), then refreshes. It fails on any of these:
- no visible heading, or a different heading after the refresh;
- an error box on a screen that should load;
- a console error, or a failed request (4xx/5xx other than one the screen is expected to get);
- sideways scrolling at that width.

Every screen also gets a screenshot. Navigation checks click every menu entry and compare the address and heading, and
browser back and forward are checked in each state. Invalid-input checks open unknown or malformed ids and tokens:
QC must show a heading and a plain message, not a blank screen or a crash.

## Summary

| | Pass 2, main 9ba9f33 | Pass 3, fixes b8048fb |
|---|---|---|
| Route checks (screen × state × width) | 210: FAIL 1, PASS 197, — 12 | 210: FAIL 2, PASS 208 |
| Navigation (menu clicks, back/forward) | 53: PASS 52, — 1 | 53: PASS 53 |
| Invalid input | 56: FAIL 10, PASS 46 | 56: PASS 56 |

Route coverage: all 44 addresses in the route list were opened in every state they apply to, at all three
widths: 100% of the menu, the tabs and the listed deep links. On main, the route failures are D-07 (Live on a phone)
and the WITHDRAWN journeys link. In pass 2, R-data-tablet-today and R-data-phone-today failed first (D-10) and passed
on a rerun in a fresh tab; the first records are kept as superseded. On b8048fb the only route failures are D-10. The
10 invalid-input failures on main are D-01 (no heading on `site?id=` and `live?run=` for unknown ids), fixed in #156.

Not covered by these checks: screens that only exist with QC's own sign-in (`#/reset`, `#/verify` were opened with
invalid tokens, but sign-in itself was exercised only in the Docker run); keyboard-only operation beyond what the
navigation checks do; screen readers.

## Route × state × width

Cells show the pass 3 (b8048fb) result, with the main result in brackets where it differs. "—" means the address
doesn't exist in that state (deep links need data).

| Address | How it is reached | empty · desktop | empty · tablet | empty · phone | data · desktop | data · tablet | data · phone |
|---|---|---|---|---|---|---|---|
| #/today | menu: Command Center | PASS | PASS | PASS | PASS | FAIL (main: PASS, after an earlier FAIL) | FAIL (main: PASS, after an earlier FAIL) |
| #/sites | menu: Sites | PASS | PASS | PASS | PASS | PASS | PASS |
| #/start | menu: New check | PASS | PASS | PASS | PASS | PASS | PASS |
| #/live | menu: Live crawl | PASS | PASS | PASS | PASS | PASS | PASS (main: FAIL) |
| #/queue | menu: Crawl queue | PASS | PASS | PASS | PASS | PASS | PASS |
| #/schedules | menu: Schedules | PASS | PASS | PASS | PASS | PASS | PASS |
| #/insights | menu: Health & trends | PASS | PASS | PASS | PASS | PASS | PASS |
| #/performance | menu: Performance | PASS | PASS | PASS | PASS | PASS | PASS |
| #/seo | menu: SEO report | PASS | PASS | PASS | PASS | PASS | PASS |
| #/pages | menu: All pages | PASS | PASS | PASS | PASS | PASS | PASS |
| #/sitemaps | menu: Sitemap files | PASS | PASS | PASS | PASS | PASS | PASS |
| #/links | menu: Links | PASS | PASS | PASS | PASS | PASS | PASS |
| #/links?d=images | menu: Images | PASS | PASS | PASS | PASS | PASS | PASS |
| #/fixes | menu: Problems | PASS | PASS | PASS | PASS | PASS | PASS |
| #/tickets | menu: Tickets | PASS | PASS | PASS | PASS | PASS | PASS |
| #/reports | menu: Reports | PASS | PASS | PASS | PASS | PASS | PASS |
| #/email | menu: Email summary | PASS | PASS | PASS | PASS | PASS | PASS |
| #/growth | menu: Search growth | PASS | PASS | PASS | PASS | PASS | PASS |
| #/logs | menu: Log files | PASS | PASS | PASS | PASS | PASS | PASS |
| #/journeys | menu: Journeys | PASS | PASS | PASS | PASS | PASS | PASS |
| #/data | menu: Data explorer | PASS | PASS | PASS | PASS | PASS | PASS |
| #/custom | menu: Custom search | PASS | PASS | PASS | PASS | PASS | PASS |
| #/settings | menu: Settings | PASS | PASS | PASS | PASS | PASS | PASS |
| #/connections | menu: Connections | PASS | PASS | PASS | PASS | PASS | PASS |
| #/design | menu: Design system | PASS | PASS | PASS | PASS | PASS | PASS |
| #/account | hidden: account (local sign-in only) | PASS | PASS | PASS | PASS | PASS | PASS |
| #/site?id=3&tab=history | menu: History | — | — | — | PASS (main: —) | PASS (main: —) | PASS (main: —) |
| #/site?id=3&tab=overview | site tab overview | — | — | — | PASS (main: —) | PASS (main: —) | PASS (main: —) |
| #/site?id=3&tab=settings | site tab settings | — | — | — | PASS (main: —) | PASS (main: —) | PASS (main: —) |
| #/site?id=3&tab=danger | site tab danger | — | — | — | PASS (main: —) | PASS (main: —) | PASS (main: —) |
| #/page?url=http%3A%2F%2Fgood-site.test%3A8765%2Farchive%2Fpage-01 | deep link: page detail | — | — | — | PASS | PASS | PASS |
| #/live?run=1 | deep link: live for a check | — | — | — | PASS | PASS | PASS |
| #/reports?run=1 | deep link: reports for a check | — | — | — | PASS | PASS | PASS |
| #/seo?run=1 | deep link: seo for a check | — | — | — | PASS | PASS | PASS |
| #/sitemaps?run=1 | deep link: sitemaps for a check | — | — | — | PASS | PASS | PASS |
| #/queue?run=1 | deep link: queue for a check | — | — | — | PASS | PASS | PASS |
| #/fixes?view=done | deep link: fixes view=done | — | — | — | PASS | PASS | PASS |
| #/fixes?layout=list | deep link: fixes layout=list | — | — | — | PASS | PASS | PASS |
| #/pages?tab=compare | deep link: pages tab=compare | — | — | — | PASS | PASS | PASS |
| #/links?d=links&f=broken | deep link: links d=links&f=broken | — | — | — | PASS | PASS | PASS |
| #/tickets?view=internal | deep link: tickets view=internal | — | — | — | PASS | PASS | PASS |
| #/growth?tab=queries | deep link: growth tab=queries | — | — | — | PASS | PASS | PASS |
| #/custom?tab=extract | deep link: custom tab=extract | — | — | — | PASS | PASS | PASS |
| #/sitemaps?show=all | deep link: sitemaps show=all | — | — | — | PASS | PASS | PASS |

## Navigation

| Check | Entry | main | b8048fb |
|---|---|---|---|
| RB-data | browser back / forward | PASS | PASS |
| RB-empty | browser back / forward | PASS | PASS |
| RN-data-#/connections | #/connections | PASS | PASS |
| RN-data-#/custom | #/custom | PASS | PASS |
| RN-data-#/data | #/data | PASS | PASS |
| RN-data-#/design | #/design | PASS | PASS |
| RN-data-#/email | #/email | PASS | PASS |
| RN-data-#/fixes | #/fixes | PASS | PASS |
| RN-data-#/growth | #/growth | PASS | PASS |
| RN-data-#/insights | #/insights | PASS | PASS |
| RN-data-#/journeys | #/journeys | PASS | PASS |
| RN-data-#/links | #/links | PASS | PASS |
| RN-data-#/links?d=images | #/links?d=images | PASS | PASS |
| RN-data-#/live | #/live | PASS | PASS |
| RN-data-#/logs | #/logs | PASS | PASS |
| RN-data-#/pages | #/pages | PASS | PASS |
| RN-data-#/performance | #/performance | PASS | PASS |
| RN-data-#/queue | #/queue | PASS | PASS |
| RN-data-#/reports | #/reports | PASS | PASS |
| RN-data-#/schedules | #/schedules | PASS | PASS |
| RN-data-#/seo | #/seo | PASS | PASS |
| RN-data-#/settings | #/settings | PASS | PASS |
| RN-data-#/site?id=3&tab=history | #/site?id=3&tab=history | — | PASS |
| RN-data-#/sitemaps | #/sitemaps | PASS | PASS |
| RN-data-#/sites | #/sites | PASS | PASS |
| RN-data-#/start | #/start | PASS | PASS |
| RN-data-#/tickets | #/tickets | PASS | PASS |
| RN-data-#/today | #/today | PASS | PASS |
| RN-empty-#/connections | #/connections | PASS | PASS |
| RN-empty-#/custom | #/custom | PASS | PASS |
| RN-empty-#/data | #/data | PASS | PASS |
| RN-empty-#/design | #/design | PASS | PASS |
| RN-empty-#/email | #/email | PASS | PASS |
| RN-empty-#/fixes | #/fixes | PASS | PASS |
| RN-empty-#/growth | #/growth | PASS | PASS |
| RN-empty-#/insights | #/insights | PASS | PASS |
| RN-empty-#/journeys | #/journeys | PASS | PASS |
| RN-empty-#/links | #/links | PASS | PASS |
| RN-empty-#/links?d=images | #/links?d=images | PASS | PASS |
| RN-empty-#/live | #/live | PASS | PASS |
| RN-empty-#/logs | #/logs | PASS | PASS |
| RN-empty-#/pages | #/pages | PASS | PASS |
| RN-empty-#/performance | #/performance | PASS | PASS |
| RN-empty-#/queue | #/queue | PASS | PASS |
| RN-empty-#/reports | #/reports | PASS | PASS |
| RN-empty-#/schedules | #/schedules | PASS | PASS |
| RN-empty-#/seo | #/seo | PASS | PASS |
| RN-empty-#/settings | #/settings | PASS | PASS |
| RN-empty-#/sitemaps | #/sitemaps | PASS | PASS |
| RN-empty-#/sites | #/sites | PASS | PASS |
| RN-empty-#/start | #/start | PASS | PASS |
| RN-empty-#/tickets | #/tickets | PASS | PASS |
| RN-empty-#/today | #/today | PASS | PASS |

## Invalid input

| Check | What | Address | main | b8048fb |
|---|---|---|---|---|
| RI-data-desktop-fixes?fix=999999 | unknown problem id | #/fixes?fix=999999 | PASS | PASS |
| RI-data-desktop-journeys?run=999999 | unknown check id | #/journeys?run=999999 | PASS | PASS |
| RI-data-desktop-live?run=999999 | unknown check id | #/live?run=999999 | FAIL | PASS |
| RI-data-desktop-no-such-screen | unknown screen | #/no-such-screen | PASS | PASS |
| RI-data-desktop-page?url=http%3A%2F%2Fnot-crawled.test%2Fx | a page that was never checked | #/page?url=http%3A%2F%2Fnot-crawled.test%2Fx | PASS | PASS |
| RI-data-desktop-queue?run=999999 | unknown check id | #/queue?run=999999 | PASS | PASS |
| RI-data-desktop-reports?run=999999 | unknown check id | #/reports?run=999999 | PASS | PASS |
| RI-data-desktop-reset?token=x | reset link outside local sign-in | #/reset?token=x | PASS | PASS |
| RI-data-desktop-seo?run=999999 | unknown check id | #/seo?run=999999 | PASS | PASS |
| RI-data-desktop-site?id=999999 | unknown site id | #/site?id=999999 | FAIL | PASS |
| RI-data-desktop-site?id=abc | non-numeric site id | #/site?id=abc | FAIL | PASS |
| RI-data-desktop-sitemaps?run=999999 | unknown check id | #/sitemaps?run=999999 | PASS | PASS |
| RI-data-desktop-start?job=999999 | unknown list id | #/start?job=999999 | PASS | PASS |
| RI-data-desktop-verify?token=x | sign-up link outside local sign-in | #/verify?token=x | PASS | PASS |
| RI-data-phone-fixes?fix=999999 | unknown problem id | #/fixes?fix=999999 | PASS | PASS |
| RI-data-phone-journeys?run=999999 | unknown check id | #/journeys?run=999999 | PASS | PASS |
| RI-data-phone-live?run=999999 | unknown check id | #/live?run=999999 | FAIL | PASS |
| RI-data-phone-no-such-screen | unknown screen | #/no-such-screen | PASS | PASS |
| RI-data-phone-page?url=http%3A%2F%2Fnot-crawled.test%2Fx | a page that was never checked | #/page?url=http%3A%2F%2Fnot-crawled.test%2Fx | PASS | PASS |
| RI-data-phone-queue?run=999999 | unknown check id | #/queue?run=999999 | PASS | PASS |
| RI-data-phone-reports?run=999999 | unknown check id | #/reports?run=999999 | PASS | PASS |
| RI-data-phone-reset?token=x | reset link outside local sign-in | #/reset?token=x | PASS | PASS |
| RI-data-phone-seo?run=999999 | unknown check id | #/seo?run=999999 | PASS | PASS |
| RI-data-phone-site?id=999999 | unknown site id | #/site?id=999999 | FAIL | PASS |
| RI-data-phone-site?id=abc | non-numeric site id | #/site?id=abc | FAIL | PASS |
| RI-data-phone-sitemaps?run=999999 | unknown check id | #/sitemaps?run=999999 | PASS | PASS |
| RI-data-phone-start?job=999999 | unknown list id | #/start?job=999999 | PASS | PASS |
| RI-data-phone-verify?token=x | sign-up link outside local sign-in | #/verify?token=x | PASS | PASS |
| RI-empty-desktop-fixes?fix=999999 | unknown problem id | #/fixes?fix=999999 | PASS | PASS |
| RI-empty-desktop-journeys?run=999999 | unknown check id | #/journeys?run=999999 | PASS | PASS |
| RI-empty-desktop-live?run=999999 | unknown check id | #/live?run=999999 | PASS | PASS |
| RI-empty-desktop-no-such-screen | unknown screen | #/no-such-screen | PASS | PASS |
| RI-empty-desktop-page?url=http%3A%2F%2Fnot-crawled.test%2Fx | a page that was never checked | #/page?url=http%3A%2F%2Fnot-crawled.test%2Fx | PASS | PASS |
| RI-empty-desktop-queue?run=999999 | unknown check id | #/queue?run=999999 | PASS | PASS |
| RI-empty-desktop-reports?run=999999 | unknown check id | #/reports?run=999999 | PASS | PASS |
| RI-empty-desktop-reset?token=x | reset link outside local sign-in | #/reset?token=x | PASS | PASS |
| RI-empty-desktop-seo?run=999999 | unknown check id | #/seo?run=999999 | PASS | PASS |
| RI-empty-desktop-site?id=999999 | unknown site id | #/site?id=999999 | FAIL | PASS |
| RI-empty-desktop-site?id=abc | non-numeric site id | #/site?id=abc | FAIL | PASS |
| RI-empty-desktop-sitemaps?run=999999 | unknown check id | #/sitemaps?run=999999 | PASS | PASS |
| RI-empty-desktop-start?job=999999 | unknown list id | #/start?job=999999 | PASS | PASS |
| RI-empty-desktop-verify?token=x | sign-up link outside local sign-in | #/verify?token=x | PASS | PASS |
| RI-empty-phone-fixes?fix=999999 | unknown problem id | #/fixes?fix=999999 | PASS | PASS |
| RI-empty-phone-journeys?run=999999 | unknown check id | #/journeys?run=999999 | PASS | PASS |
| RI-empty-phone-live?run=999999 | unknown check id | #/live?run=999999 | PASS | PASS |
| RI-empty-phone-no-such-screen | unknown screen | #/no-such-screen | PASS | PASS |
| RI-empty-phone-page?url=http%3A%2F%2Fnot-crawled.test%2Fx | a page that was never checked | #/page?url=http%3A%2F%2Fnot-crawled.test%2Fx | PASS | PASS |
| RI-empty-phone-queue?run=999999 | unknown check id | #/queue?run=999999 | PASS | PASS |
| RI-empty-phone-reports?run=999999 | unknown check id | #/reports?run=999999 | PASS | PASS |
| RI-empty-phone-reset?token=x | reset link outside local sign-in | #/reset?token=x | PASS | PASS |
| RI-empty-phone-seo?run=999999 | unknown check id | #/seo?run=999999 | PASS | PASS |
| RI-empty-phone-site?id=999999 | unknown site id | #/site?id=999999 | FAIL | PASS |
| RI-empty-phone-site?id=abc | non-numeric site id | #/site?id=abc | FAIL | PASS |
| RI-empty-phone-sitemaps?run=999999 | unknown check id | #/sitemaps?run=999999 | PASS | PASS |
| RI-empty-phone-start?job=999999 | unknown list id | #/start?job=999999 | PASS | PASS |
| RI-empty-phone-verify?token=x | sign-up link outside local sign-in | #/verify?token=x | PASS | PASS |

Screenshots: `evidence/screenshots/` holds a selection. All 277 pass 3
screenshots and the pass 2 set are in the ZIP evidence package.


---

Tested trees: main **9ba9f33** (pass 2), **b8048fb** (pass 3: #156 before D-11 and D-12), **9b4d0a4** (pass 4: #156 as it stands). Every figure here comes from `evidence/` (see README.md).
