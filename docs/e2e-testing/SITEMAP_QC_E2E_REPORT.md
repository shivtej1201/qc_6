# Sitemap QC end-to-end report

Sitemap QC was run on the real app against `faulty-site.test`, a local fixture. Its sitemap index lists 21 files that
cover every outcome QC distinguishes:
- good files, nested indexes and gzip;
- a file blocked by robots.txt;
- invalid XML and a rejected file;
- not found, too large, unreachable and a server error;
- HTTP 429 with a long Retry-After, and a timeout;
- duplicate URLs;
- missing, invalid and future `<lastmod>` values.

The fixture logs every request it gets, so retries and politeness can be counted.

| Check | Entry point | main | b8048fb |
|---|---|---|---|
| W-F1 | #/today > Check the site now | PASS | PASS |
| W-F2 | GET /sites/{id}/sitemap-files | PASS | PASS |
| W-F3 | sitemap retry policy | PASS | PASS |
| W-F4 | #/sitemaps > file drawer (lastmod) | PASS | PASS |
| W-F5 | #/sitemaps (filter, search, refresh) | PASS | PASS |
| W-F6 | sitemap findings -> fixes | PASS | PASS |

## Rules this testing had to respect, and what was seen

- **Missing and future `<lastmod>` stay informational and unscored.** W-F4: the file drawer shows them as "noted, not a
  problem" and "(allowed)", and `lastmod_fix_rows` is empty: no fix and no finding for them. An invalid `<lastmod>` (not
  a W3C date) gives `SITEMAP_FORMAT_INVALID`, the approved medium-severity finding. No scoring weight, rule or severity
  was changed by this testing.
- **Retry policy unchanged.** W-F3: a 429 asking for 120 s is not retried, because QC waits at most 30 s. A timeout is
  retried once (2 attempts at most). A 500 is final.
- **Findings become fixes** (W-F6): 14 sitemap fixes across 4 rules (SITEMAP_DUPLICATE_URLS 2, SITEMAP_FORMAT_INVALID 8,
  SITEMAP_TOO_LARGE 2, SITEMAP_UNAVAILABLE 2), the same in the API and the database.
- **Inventory screen** (W-F5): filter, search and refresh agree with the API counts (all 21, problems 18, ok 11,
  unread 5).

## Details

**W-F1, #/today > Check the site now** (PASS on main, PASS on b8048fb). pick the faulty fixture site, Check the site now, wait

Expected: a whole-site check runs and completes despite 20 faulty sitemap files

Seen: `{"run_id": 4, "status": "completed", "secs": 75, "error": null}`

**W-F2, GET /sites/{id}/sitemap-files** (PASS on main, PASS on b8048fb). read the inventory of the check

Expected: 21 files; each file's outcome and sitemap rules match the fixture's design (index, gzip, nested, 404/410, 403/429 blocked, 500, timeout, DNS refusal, oversize, >50,000 entries, malformed, empty, HTML, namespace, bad loc, duplicates, lastmod)

Seen: `{"files": 21, "summary": {"complete": "PARTIAL", "files": 21, "indexes": 1, "outcomes": {"ok": 11, "blocked": 2, "invalid": 2, "rejected": 1, "not_found": 2, "too_large": 1, "unreachable": 1, "server_error": 1}, "urls_listed": 50044, "urls_extracted": 39, "duplicates": 50004, "rejected": 2, "format_issue_files": 7, "cut": false}, "mismatches": {}, "unexpected_files": []}`

**W-F3, sitemap retry policy** (PASS on main, PASS on b8048fb). inspect the attempt log of the 429 (Retry-After 120), timeout, 500 and 404 files

Expected: 429 asking for more than the 30 s cap is not waited for and says so; a timeout is retried once (2 attempts); 500 and 404 are final answers (1 attempt)

Seen: `{"429": [["final", "HTTP 429; the site asked QC to wait 120 s, more than the 30 s QC waits", 0.0]], "timeout": [["retried", "timeout", 0.59], ["final", "timeout; no retry left (2 attempts at most)", 0.0]], "500": [["final", "", 0.0]], "404": [["final", "", 0.0]]}`

**W-F4, #/sitemaps > file drawer (lastmod)** (PASS on main, PASS on b8048fb). open the file with valid, future, missing and invalid lastmod values

Expected: counts 2 missing / 1 future / 1 invalid; only the invalid value raises a (format) finding; missing and future stay informational, unscored, no fix of their own

Seen: `{"lastmod": {"missing": 2, "invalid": 1, "future": 1}, "findings": [["SITEMAP_FORMAT_INVALID", "1 <lastmod> values are not W3C dates"]], "lastmod_fix_rows": [], "drawer_says": ["noted, not a problem", "(allowed)"]}`

**W-F5, #/sitemaps (filter, search, refresh)** (PASS on main, PASS on b8048fb). open Sitemap files; All; With problems; search 'lastmod'; refresh

Expected: 21 rows; the problem filter matches the API count; search finds the 2 lastmod files; refresh shows the whole list

Seen: `{"rows_all": 21, "rows_problems": 18, "api_counts": {"all": 21, "problems": 18, "ok": 11, "unread": 5}, "rows_search_lastmod": 2, "rows_after_refresh": 21}`

**W-F6, sitemap findings -> fixes** (PASS on main, PASS on b8048fb). read the site's fixes (DB and API)

Expected: one fix per faulty file and rule: 8 format, 2 duplicate, 2 too large, 2 unavailable (14)

Seen: `{"db": [["SITEMAP_DUPLICATE_URLS", "2"], ["SITEMAP_FORMAT_INVALID", "8"], ["SITEMAP_TOO_LARGE", "2"], ["SITEMAP_UNAVAILABLE", "2"]], "api_sitemap_fixes": 14}`

The Sitemap files screen was also opened at three widths in both states, and with `?run=` and `?show=all`
(FRONTEND_ROUTE_COVERAGE.md). An unknown `?run=` shows a heading and a plain message.

Timing: the sitemap check of the faulty fixture took 75 s on b8048fb (W-F1). Most of that is the fixture's deliberate
timeout and slow files.


---

Tested trees: main **9ba9f33** (pass 2), **b8048fb** (pass 3: #156 before D-11 and D-12), **9b4d0a4** (pass 4: #156 as it stands). Every figure here comes from `evidence/` (see README.md).
