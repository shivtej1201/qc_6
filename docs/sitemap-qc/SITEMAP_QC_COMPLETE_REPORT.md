---
title: "Sitemap QC — Complete Report"
subtitle: "CrawlPulse QC V6 · feature verification, QC execution, per-site Sitemap QC reports"
version: "1.1"
date: "27 December 2026"
---

# Sitemap QC — Complete Report

| | |
|---|---|
| Product | CrawlPulse QC V6 (package `qc6`, version 6.0.0) |
| Document | Sitemap QC Complete Report, version 1.1 (27 December 2026: notes in italics mark what the functional-completion changes altered; the findings of the documentation run are unchanged) |
| Date | 26 December 2026, times in UTC |
| Code state tested | commit `4210acb`, branch `sitemap-qc/accuracy-and-docs` (based on `main` at `c34f7ea`) |
| Test sites | `good-site.test`, `faulty-site.test`, `nositemap-site.test`, `bench-site.test`: local fixture sites on one machine. No live website was tested. |
| Status | Final for review. The branch is not merged. Nothing was deployed. |

How to read this report:

- **Measured** values come from the app's database, its log, the fixture server's request log, or a timing script. Each section names its source.
- **Estimated** values are labelled as estimates and are never guarantees.
- Evidence files are in [`evidence/`](evidence/), and screenshots in [`screenshots/`](screenshots/).

## 1. Executive summary

- **Sitemap QC works end to end through the real app.** A whole-site check reads robots.txt, follows the sitemap index and nested indexes, decompresses gzip sitemaps, validates each file, and saves a record for every file. It then turns each problem into a finding with evidence. These findings enter the normal fix lifecycle and the health score.
- **The broken fixture site produced 13 sitemap findings (check #1):**

  | Rule | Findings |
  |---|---:|
  | SITEMAP_FORMAT_INVALID | 7 |
  | SITEMAP_TOO_LARGE | 2 |
  | SITEMAP_UNAVAILABLE | 2 |
  | SITEMAP_DUPLICATE_URLS | 2 |

  Five more files (403, 429, 500, timeout, unresolvable host) correctly raised no finding. Those are refusals or transient failures, not the site's own answer about the file.
- **All 13 findings were verified as fixed** after the fixture switched to corrected sitemaps (check #5, 40.9 s). Each verification is recorded as a fix event of kind `verified`.
- **Scoring matches the approved decision:**
  - SITEMAP_UNAVAILABLE, SITEMAP_TOO_LARGE and SITEMAP_DUPLICATE_URLS are scored.
  - SITEMAP_FORMAT_INVALID is shown with a **Not scored** badge. Its severity is medium, and the owner decided to keep it unscored.
  - No weight or formula was changed.
- **Speed:** reading and validating sitemaps is fast compared with crawling pages. 100,000 sitemap addresses were discovered, parsed, validated and deduplicated in a median of 4.1 s, with peak resident memory of 171 MB (loopback fixture server, 3 repeats). A sitemap that never answers costs 15 s, the read timeout, because files are read one after another.
- **Six accuracy defects were found and fixed before this documentation:**
  - HTTP 410 was not reported.
  - Malformed XML that the parser partly recovered was reported as valid.
  - A child sitemap refused by the safety check left no record.
  - A download stopped at the size limit claimed "0 addresses, 0 bytes".
  - Impossible `<lastmod>` dates were accepted.
  - A timeout produced an unclear message.

  The fixes are in commit `4210acb`, with four new automated tests.
- **Gaps that remain** (see §10):
  - No screen or report sheet lists the sitemap files one by one. The per-file inventory exists only in the saved check data and in this package. *(Later: the Sitemap files screen was added; see the user guide §4.)*
  - Sitemap fetches are not retried. *(Later: bounded retries of transient failures were added; see the technical specification §4. The figures in this report were measured before.)*
  - Future `<lastmod>` dates are not detected by V6. *(Later: they are counted per file as evidence, without a finding; `YYYY` and `YYYY-MM` are now accepted.)*
  - Results were not opened in Microsoft Excel.

## 2. Feature verification and classification

The categories are those of the brief. "Tested" means an automated test in the repository exercises the behaviour, and the fixture runs in §3 confirmed it through the real app.

| Area | Feature | Classification | Evidence |
|---|---|---|---|
| Discovery | Sitemap address from Settings or check options | Implemented and tested | `qc6/workers/runner.py` `discover_urls`; screenshot 01 |
| Discovery | robots.txt `Sitemap:` lines (case-insensitive) | Implemented and tested | runs #1, #2, #5 discovered via robots.txt |
| Discovery | Fallback to `/sitemap.xml` when robots.txt lists none | Implemented and tested | runs #3/#4 requested `/sitemap.xml` (404) |
| Discovery | Sitemap index discovery | Implemented and tested | runs #1, #2, #5 |
| Discovery | Nested sitemap indexes (depth limit 5) | Implemented and tested | run #2: `archive-index.xml` → `archive-2025.xml` |
| Parsing | Streaming XML parsing | Implemented and tested | `_stream_parse`, `tests/test_sitemap_audit.py` |
| Parsing | Namespace check | Implemented and tested | SQ-08 |
| Parsing | gzip sitemaps (magic bytes or `.gz` name, bomb limit) | Implemented and tested | SQ-03, stress-gzip benchmark |
| Parsing | URL extraction with lastmod and hreflang | Implemented and tested | 30 / 50 pages checked in runs #2 / #5 |
| Validation | Empty `<loc>`, relative `<loc>`, non-http(s) `<loc>` | Implemented and tested | SQ-09 |
| Validation | Duplicate addresses (within and across files) | Implemented and tested | SQ-10, SQ-13 |
| Validation | Invalid `<lastmod>` format and impossible dates | Implemented and tested (fixed in this release) | SQ-11; `test_lastmod_must_be_a_real_date_and_time` |
| Validation | Future `<lastmod>` | **Not implemented** in V6. The rule SITEMAP_LASTMOD_FUTURE exists only for imported V5 history. | `NO_V6_PRODUCER` in `qc6/workers/coverage.py` |
| Validation | Missing `<lastmod>` | **Not implemented** in V6 (same as above) | same |
| Validation | Unexpected elements | Implemented and tested | SQ-12 |
| Validation | 50,000 address limit per file | Implemented and tested | SQ-13 |
| Validation | 50 MB size limit per file | Implemented and tested (evidence fixed in this release) | SQ-14 |
| Fetching | HTTP status handling (200, 404, 410, 403, 429, 5xx) | Implemented and tested (410 fixed in this release) | SQ-15 to SQ-19 |
| Fetching | Redirects (manual, at most 10 hops, safety check each hop) | Implemented and tested | SQ-04 (301) |
| Fetching | Timeouts (15 s read timeout) | Implemented and tested (message fixed in this release) | SQ-20 |
| Fetching | DNS and connection failures, refused child addresses | Implemented and tested (record fixed in this release) | SQ-21 |
| Fetching | Retry of a failed sitemap fetch | **Not implemented.** One attempt per file. | `SitemapExtractor._safe_fetch` |
| Persistence | Summary saved with the check (`runs.options._sitemap_audit`) | Implemented and tested | `evidence/runs.json` |
| Persistence | Per-file records saved (`runs/<id>/sitemap_files.json.gz`) | Implemented and tested | `evidence/run*-sitemap_files.json.gz` |
| Findings | Native sitemap findings (4 rules) | Implemented and tested | 13 findings in check #1 |
| Findings | Evidence (sitemap, parent, outcome, HTTP status, URLs, bytes, detail) | Implemented and tested | `evidence/sitemap_fixes.json`, screenshot 08 |
| Findings | Deduplication: one finding per rule and file | Implemented and tested | `sitemap_audit.findings` |
| Fixes | Lifecycle (open → verified, regressed → open) | Implemented and tested | `evidence/sitemap_fix_events.json` |
| Fixes | Verification only when the whole tree was read conclusively | Implemented and tested | `sitemap_audit.judged`; run #5 |
| Score | Scored rules counted in the Technical dimension | Implemented and tested | `evidence/score_snapshots.json` |
| Score | SITEMAP_FORMAT_INVALID unscored | Implemented and tested | "Not scored" badge, screenshot 09 |
| Reports | Excel: sitemap fixes in *QC Problems*, *QC Problem Pages*, *Tickets*; pages per sitemap in *Sitemap Progress* | Implemented and tested | `excel/` exports, §8 |
| Reports | Excel or screen with **one row per sitemap file** | **Partially implemented.** The data is saved per check, but no sheet or screen shows it. This package provides one (`excel/SITEMAP_QC_RESULTS.xlsx`). | — |
| Reports | PDF summary report (sitemap fixes among the problems) | Implemented, but not independently validated for sitemap content | `excel/faulty-check-1-summary.pdf` |
| Reports | Historical comparison (History, Compare two checks, fix history) | Implemented and tested | screenshots 15, 17 |
| Spot checks | Sitemap rules in a spot check | Not applicable by design: sitemap rules are cross-page and never judged by a spot check | `CROSS_PAGE_RULES` |
| URL-list checks | New check → Sitemap (list mode) raises sitemap-file findings | **Not implemented by design.** Only a whole-site check reads the file records. | `qc6/jobs.py` |
| Infrastructure | Live third-party websites | **Blocked by external infrastructure** in this environment: outbound access is limited to an allow-list. All runs used local fixtures. | — |

## 3. QC execution on neutral fixtures

### 3.1 Set-up

- **Fixture server:** `evidence/tools/fixture_server.py`, an HTTP server on port 8765.
  - It answers by host name: `good-site.test`, `faulty-site.test`, `nositemap-site.test` and `bench-site.test` all point to 127.0.0.1.
  - It logs every request with server-side time.
  - A `MODE` file switches `faulty-site.test` between *broken* and *fixed* sitemaps.
- **App:** the real launcher (`python -m qc6.launcher`) running from commit `4210acb`.
  - PostgreSQL 16 database; local sign-in mode (`QC6_AUTH=dev`).
  - `QC6_ALLOW_PRIVATE_TARGETS=true`, because the fixture sites resolve to 127.0.0.1.
  - Workspace "Sitemap QC documentation" with three sites: 1 Good site, 2 Faulty site, 3 No-sitemap site.
  - No sitemap address was set, so discovery went through robots.txt.
- **Checks run:**

  | Check | Site | Started by | Mode | Result |
  |---|---|---|---|---|
  | #1 | Faulty site | UI: Command Center → **Check the site now** | broken | completed in 56.4 s |
  | #2 | Good site | API, `kind: full` | — | completed in 39.1 s |
  | #3 | No-sitemap site | API, `kind: full` | — | failed in 0.4 s: `NO_SEEDS` |
  | #4 | No-sitemap site | API, `kind: full`, follow internal links on | — | completed in 11.9 s |
  | #5 | Faulty site | UI: **Check the site now** | fixed | completed in 40.9 s |
  | #6 | No-sitemap site | API behind **Check this fix now**, on fix 51 (`POST /api/v2/fixes/51/recheck`) | — | completed: a 1-page spot check; fix 51 stayed open (expected for a cross-page rule). *Later: a sitemap fix no longer offers a spot check; **Check the whole site now** starts or joins a whole-site check.* |

- **Test type:** every result below is a **fixture test**. No live website was tested.

### 3.2 Scenario results

Notes on the columns:

- *Time* is the fixture server's own time to answer (`evidence/run1-fixture-requests.tsv`). On the app side the interval between consecutive sitemap requests was about 44 ms (app log).
- *Fix* is the fix id in the database.
- *Score* is the cost in Technical dimension points in check #1 (33 pages). Overall score points are 0.35 times that.

| ID | Fixture (path on `faulty-site.test` unless noted) | Condition | HTTP | Time (ms) | Type | URLs | Validation result | Finding | Fix | Score | Verification (check #5) |
|---|---|---|---|---:|---|---:|---|---|---|---:|---|
| SQ-01 | `good-site.test/sitemap_index.xml` (via robots.txt) | valid index | 200 | 0.1 | index | 4 children | ok | none | — | 0 | n/a (no finding) |
| SQ-02 | `good-site.test/sitemaps/archive-index.xml` → `archive-2025.xml` | nested index | 200 | 0.2 | index → urlset | 1 → 6 | ok | none | — | 0 | n/a |
| SQ-03 | `good-site.test/sitemaps/posts.xml.gz`, `valid.xml.gz` | gzip | 200 | 0.2 | urlset (gzip) | 8; 5 | ok | none | — | 0 | n/a |
| SQ-04 | `good-site.test/sitemaps/moved.xml` | 301 → `moved-here.xml` | 301 → 200 | 0.2 | urlset | 4 | ok | none | — | 0 | n/a |
| SQ-24 | `/sitemaps/valid.xml` | valid child | 200 | 0.2 | urlset | 10 | ok | none | — | 0 | n/a |
| SQ-05 | `/sitemaps/malformed.xml` | broken XML after 3 entries | 200 | 0.2 | urlset | 3 (recovered) | not well-formed (line 2, col 158) | SITEMAP_FORMAT_INVALID | 10 | 0 (unscored) | verified |
| SQ-06 | `/sitemaps/not-a-sitemap.xml` | HTML page | 200 | 0.2 | — | 0 | invalid: syntax error line 1 | SITEMAP_FORMAT_INVALID | 11 | 0 (unscored) | verified |
| SQ-07 | `/sitemaps/empty.xml` | empty body | 200 | 0.1 | — | 0 | invalid: empty body | SITEMAP_FORMAT_INVALID | 12 | 0 (unscored) | verified |
| SQ-08 | `/sitemaps/wrong-namespace.xml` | namespace `…/sitemap/0.8` | 200 | 0.2 | urlset | 2 | wrong namespace | SITEMAP_FORMAT_INVALID | 13 | 0 (unscored) | verified |
| SQ-09 | `/sitemaps/bad-locs.xml` | empty, relative, `ftp:` loc | 200 | 0.2 | urlset | 5 | 1 empty, 1 relative, 1 non-http(s) | SITEMAP_FORMAT_INVALID | 14 | 0 (unscored) | verified |
| SQ-10 | `/sitemaps/duplicates.xml` | repeated addresses | 200 | 0.2 | urlset | 7 | 3 repeats | SITEMAP_DUPLICATE_URLS | 15 | 0.45 | verified |
| SQ-11 | `/sitemaps/bad-lastmod.xml` | `yesterday`, `01/12/2026`, `2026-12-01T10:00` (no zone) | 200 | 0.2 | urlset | 3 | 3 invalid lastmod | SITEMAP_FORMAT_INVALID | 16 | 0 (unscored) | verified |
| SQ-12 | `/sitemaps/unexpected.xml` | `<extra>`, `<note>` | 200 | 0.2 | urlset | 2 | 2 unexpected elements | SITEMAP_FORMAT_INVALID | 17 | 0 (unscored) | verified |
| SQ-13 | `/sitemaps/too-many.xml` | 50,001 entries, 3,157,672 bytes | 200 | 21.4 | urlset | 50,001 | over 50,000 addresses; 50,001 repeats | SITEMAP_TOO_LARGE + SITEMAP_DUPLICATE_URLS | 18, 19 | 2.12 + 0.45 | verified |
| SQ-14 | `/sitemaps/oversize.xml` | > 50 MB | 200, download stopped | 177.0 | — | 0 | too large: stopped at 52,428,800 bytes | SITEMAP_TOO_LARGE | 20 | 2.12 | verified |
| SQ-15 | `/sitemaps/missing.xml` | missing | 404 | 0.3 | — | 0 | not found | SITEMAP_UNAVAILABLE | 21 | 2.12 | verified |
| SQ-16 | `/sitemaps/gone.xml` | removed | 410 | 0.1 | — | 0 | not found | SITEMAP_UNAVAILABLE | 22 | 2.12 | verified |
| SQ-17 | `/sitemaps/forbidden.xml` | refused | 403 | 0.1 | — | 0 | blocked: no finding, fixes held | none | — | 0 | n/a |
| SQ-18 | `/sitemaps/rate-limited.xml` | rate limited, Retry-After 120 | 429 | 0.2 | — | 0 | blocked: no finding | none | — | 0 | n/a |
| SQ-19 | `/sitemaps/server-error.xml` | transient error (200 once fixed) | 500 | 0.2 | — | 0 | server_error: no finding | none | — | 0 | file read fine in check #5 |
| SQ-20 | `/sitemaps/slow.xml` | no answer for 20 s | none (timeout) | 20,000 (server) | — | 0 | unreachable: "no answer within 15 s (ReadTimeout)" | none | — | 0 | n/a |
| SQ-21 | `http://unresolvable-host.invalid/sitemap.xml` | host does not resolve | not fetched | — | — | 0 | rejected by the safety check | none | — | 0 | n/a |
| SQ-22 | `nositemap-site.test` | no `Sitemap:` line, `/sitemap.xml` is 404 | 404 | 0.3 | — | 0 | not found | check #3 failed with `NO_SEEDS`, no fix; check #4 (follow links): SITEMAP_UNAVAILABLE + ROBOTS_TXT_SITEMAP | 51, 57 | 17.5 + 3.75 (4 pages) | open |
| SQ-23 | `faulty-site.test` in *fixed* mode | 15 corrected files | 200 | 0.1–0.2 | 1 index + 14 urlsets | 50 | all ok, tree COMPLETE | none | — | — | 13 of 13 verified |

The "missing sitemap" brief scenario is covered twice. A sitemap listed in an index that answers 404 is SQ-15. A site with no sitemap at all is SQ-22.

The "transient error" brief scenario is SQ-19 (500), SQ-18 (429) and SQ-20 (timeout). None of them raises a finding, and each one holds the related fixes unchanged.

### 3.3 What check #1 saved (Faulty site, broken)

`runs.options._sitemap_audit` for check #1 (from `evidence/runs.json`):

| Field | Value |
|---|---|
| files | 20 |
| indexes | 1 |
| complete | PARTIAL |
| urls_listed | 50,038 |
| urls_extracted | 33 |
| duplicates | 50,004 |
| rejected | 2 |
| format_issue_files | 6 |
| outcomes | ok 10, not_found 2, invalid 2, too_large 1, blocked 2, server_error 1, unreachable 1, rejected 1 |

Two notes on these figures:

- `urls_extracted` is the number of unique pages handed to the crawl (33). `urls_listed` counts every `<loc>` in the files that parsed, repeats included.
- `rejected` is the reader's count of addresses it refused (2 here). One of them is the child sitemap on the unresolvable host.

## 4. Sitemap QC Report — Faulty site (`faulty-site.test`)

### 4.1 Cover

| | |
|---|---|
| Product | CrawlPulse QC V6 6.0.0 |
| Report | Sitemap QC Report |
| Website | Faulty site, `http://faulty-site.test:8765` (local fixture) |
| Sitemap index | `http://faulty-site.test:8765/sitemap_index.xml`, discovered from robots.txt |
| Check (run) ID | #1 (initial), #5 (re-check after the fixes) |
| Date and time | #1: 26 Dec 2026 18:43:17 to 18:44:14 UTC; #5: 18:46:57 to 18:47:38 UTC |
| Time zone | UTC |
| Status | #1 completed, sitemap tree PARTIAL, 13 sitemap findings. #5 completed, tree COMPLETE, 13 of 13 verified. |

### 4.2 Executive summary

The site's sitemap index lists 19 child sitemaps. In check #1:

- 9 children were parsed. 2 more were fetched but are not readable sitemaps (an HTML page and an empty body).
- 7 files break the sitemap format: those 2 unreadable files and 5 of the parsed ones.
- 2 are over the limits (one by address count, one by size).
- 2 do not exist (404, 410).
- 5 could not be judged: 403, 429, 500, a timeout, and a host that does not resolve.

QC raised 13 findings, one per rule and file. Their cost to the health score is 9.39 Technical points, or 3.29 overall points; the 7 format findings are not scored. After the corrected sitemaps were published, check #5 read all 15 files, judged the whole tree, and verified every finding.

### 4.3 Sitemap inventory (check #1)

Sources: `evidence/run1-sitemap_files.json.gz` and `evidence/run1-fixture-requests.tsv`.

Column notes:

- *Valid* is the addresses kept after validation.
- *Invalid* is the entries skipped or flagged.
- *Lastmod*: "ok" means no invalid value was found.
- *Time* is the fixture server's own time to answer, in ms.

| # | Sitemap | Type | Parent | HTTP | Processing status | URLs | Valid | Invalid | Duplicates | Lastmod | Time | Findings |
|---:|---|---|---|---:|---|---:|---:|---:|---:|---|---:|---|
| 1 | `/sitemap_index.xml` | index | — | 200 | ok | 19 | 19 | 0 | 0 | — | 0.1 | 0 |
| 2 | `unresolvable-host.invalid/sitemap.xml` | — | index | — | rejected (not fetched) | 0 | 0 | — | 0 | — | — | 0 |
| 3 | `/sitemaps/valid.xml` | urlset | index | 200 | ok | 10 | 10 | 0 | 0 | ok | 0.2 | 0 |
| 4 | `/sitemaps/valid.xml.gz` | urlset (gzip) | index | 200 | ok | 5 | 5 | 0 | 0 | ok | 0.2 | 0 |
| 5 | `/sitemaps/malformed.xml` | urlset | index | 200 | ok, format issue | 3 | 3 | not well-formed | 0 | ok | 0.2 | 1 |
| 6 | `/sitemaps/not-a-sitemap.xml` | — | index | 200 | invalid | 0 | 0 | whole file | 0 | — | 0.2 | 1 |
| 7 | `/sitemaps/empty.xml` | — | index | 200 | invalid | 0 | 0 | whole file | 0 | — | 0.1 | 1 |
| 8 | `/sitemaps/wrong-namespace.xml` | urlset | index | 200 | ok, format issue | 2 | 2 | namespace | 0 | ok | 0.2 | 1 |
| 9 | `/sitemaps/bad-locs.xml` | urlset | index | 200 | ok, format issue | 5 | 5 | 3 | 0 | ok | 0.2 | 1 |
| 10 | `/sitemaps/duplicates.xml` | urlset | index | 200 | ok | 7 | 7 | 0 | 3 | ok | 0.2 | 1 |
| 11 | `/sitemaps/bad-lastmod.xml` | urlset | index | 200 | ok, format issue | 3 | 3 | 0 | 0 | 3 invalid | 0.2 | 1 |
| 12 | `/sitemaps/unexpected.xml` | urlset | index | 200 | ok, format issue | 2 | 2 | 2 elements | 0 | ok | 0.2 | 1 |
| 13 | `/sitemaps/too-many.xml` | urlset | index | 200 | ok, over limit | 50,001 | 50,001 | over limit | 50,001 | ok | 21.4 | 2 |
| 14 | `/sitemaps/oversize.xml` | — | index | 200 (stopped) | too_large | 0 | 0 | — | 0 | — | 177.0 | 1 |
| 15 | `/sitemaps/missing.xml` | — | index | 404 | not_found | 0 | 0 | — | 0 | — | 0.3 | 1 |
| 16 | `/sitemaps/gone.xml` | — | index | 410 | not_found | 0 | 0 | — | 0 | — | 0.1 | 1 |
| 17 | `/sitemaps/forbidden.xml` | — | index | 403 | blocked | 0 | 0 | — | 0 | — | 0.1 | 0 |
| 18 | `/sitemaps/rate-limited.xml` | — | index | 429 | blocked | 0 | 0 | — | 0 | — | 0.2 | 0 |
| 19 | `/sitemaps/server-error.xml` | — | index | 500 | server_error | 0 | 0 | — | 0 | — | 0.2 | 0 |
| 20 | `/sitemaps/slow.xml` | — | index | — | unreachable (timeout 15 s) | 0 | 0 | — | 0 | — | 15,000 (client) | 0 |

### 4.4 Validation results per rule

| Code | Name | Description | Logic | Expected | Actual (check #1) | Files affected | Severity | Score impact | Evidence | Remediation |
|---|---|---|---|---|---|---|---|---|---|---|
| SITEMAP_UNAVAILABLE | A sitemap could not be fetched | A listed sitemap address answers 404 or 410 | outcome `not_found` | HTTP 200 | 2 files | `missing.xml` (404), `gone.xml` (410) | high | scored: 2.12 Technical points each | fixes 21, 22 | Publish the file, or remove the address from the index |
| SITEMAP_TOO_LARGE | A sitemap is over the size limit | More than 50,000 addresses or more than 50 MB in one file | outcome `too_large`, or URLs > 50,000, or bytes > 52,428,800 | within limits | 2 files | `too-many.xml` (50,001), `oversize.xml` (> 52,428,800 bytes) | high | scored: 2.12 each | fixes 18, 20 | Split into several files listed in an index |
| SITEMAP_DUPLICATE_URLS | A sitemap lists the same address more than once | Address already listed in this file or an earlier sitemap of the site | outcome `ok` and duplicates > 0 | 0 repeats | 2 files | `duplicates.xml` (3), `too-many.xml` (50,001) | low | scored: 0.45 each | fixes 15, 19 | List each address once |
| SITEMAP_FORMAT_INVALID | A sitemap doesn't follow the sitemap format | Unreadable file, broken XML, wrong namespace, bad `<loc>`, bad `<lastmod>`, unexpected elements | outcome `invalid`, or outcome `ok` with format issues (the 50,000 note excluded, since TOO_LARGE reports it) | protocol followed | 7 files | `malformed`, `not-a-sitemap`, `empty`, `wrong-namespace`, `bad-locs`, `bad-lastmod`, `unexpected` | medium | **not scored** (owner decision) | fixes 10–14, 16, 17 | See §4.6 |

### 4.5 Finding details

Common to every finding below:

- First and last detected: check #1.
- Status after check #1: open. Status after check #5: **verified**.
- Example URL: the sitemap address itself.
- Priority is the rule severity. No separate priority is assigned to sitemap findings.

| Fix ID | Rule | Sitemap file | Evidence (value saved with the finding) | Severity | Impact | Fix | Verification |
|---:|---|---|---|---|---|---|---|
| 10 | SITEMAP_FORMAT_INVALID | `malformed.xml` | the file is not well-formed XML (not well-formed (invalid token): line 2, column 158); QC read the 3 `<loc>` addresses it could recover | medium | not scored | Repair the XML | verified in #5 |
| 11 | SITEMAP_FORMAT_INVALID | `not-a-sitemap.xml` | not a readable sitemap: Malformed XML: syntax error: line 1, column 0 | medium | not scored | Serve a sitemap, not an HTML page | verified in #5 |
| 12 | SITEMAP_FORMAT_INVALID | `empty.xml` | not a readable sitemap: the sitemap answered HTTP 200 with an empty body | medium | not scored | Generate the file content | verified in #5 |
| 13 | SITEMAP_FORMAT_INVALID | `wrong-namespace.xml` | the `<urlset>` root uses namespace 'http://www.example.com/schemas/sitemap/0.8', not http://www.sitemaps.org/schemas/sitemap/0.9 | medium | not scored | Use the sitemaps.org namespace | verified in #5 |
| 14 | SITEMAP_FORMAT_INVALID | `bad-locs.xml` | 1 entries without a `<loc>` address (skipped); 1 `<loc>` addresses are relative, not absolute URLs; 1 `<loc>` addresses are not http(s) URLs (skipped) | medium | not scored | Absolute http(s) address in every entry | verified in #5 |
| 15 | SITEMAP_DUPLICATE_URLS | `duplicates.xml` | 3 addresses listed again (here or in an earlier sitemap of this site) | low | 0.45 Technical | List each address once | verified in #5 |
| 16 | SITEMAP_FORMAT_INVALID | `bad-lastmod.xml` | 3 `<lastmod>` values are not W3C dates | medium | not scored | W3C dates | verified in #5 |
| 17 | SITEMAP_FORMAT_INVALID | `unexpected.xml` | 2 elements a `<urlset>` may not contain (`<extra>`, `<note>`; ignored) | medium | not scored | Remove unknown elements, or declare an extension namespace | verified in #5 |
| 18 | SITEMAP_TOO_LARGE | `too-many.xml` | 50,001 addresses, 3,157,672 bytes (limits: 50,000 addresses, 50 MB) | high | 2.12 Technical | Split the file | verified in #5 |
| 19 | SITEMAP_DUPLICATE_URLS | `too-many.xml` | 50,001 addresses listed again (here or in an earlier sitemap of this site) | low | 0.45 Technical | List each address once | verified in #5 |
| 20 | SITEMAP_TOO_LARGE | `oversize.xml` | over 52,428,800 bytes: QC stopped downloading at the limit (limits: 50,000 addresses, 50 MB) | high | 2.12 Technical | Split the file | verified in #5 |
| 21 | SITEMAP_UNAVAILABLE | `missing.xml` | HTTP 404: the sitemap address doesn't exist | high | 2.12 Technical | Publish the file, or remove it from the index | verified in #5 |
| 22 | SITEMAP_UNAVAILABLE | `gone.xml` | HTTP 410: the sitemap address doesn't exist | high | 2.12 Technical | Publish the file, or remove it from the index | verified in #5 |

Fix-event trail (`evidence/sitemap_fix_events.json`):

- 13 events of kind `found` in check #1, the first at 18:43:38 UTC.
- 13 events of kind `verified` in check #5, the first at 18:47:03 UTC.

### 4.6 Remediation guide

Each subsection answers the seven questions:

1. What is wrong?
2. Why does it matter?
3. How to fix it.
4. An example of a corrected entry.
5. How to validate it.
6. How to rerun QC.
7. How to confirm it is resolved.

The steps for rerunning QC and confirming the result are the same for every rule:

- **Rerun:** Command Center → **Check the site now**. This starts a whole-site check. A spot check or a URL-list check does not judge sitemap findings.
- **Confirm:** the fix moves to **Verified** under Problems → *Verified*, and its history says "The check confirmed it's fixed". The re-check must read **every** sitemap file with a conclusive answer: no 403, 429, 5xx or timeout anywhere in the tree. Otherwise QC holds the fixes rather than guessing.

**SITEMAP_UNAVAILABLE**

1. A sitemap listed in the index or robots.txt answers 404 or 410.
2. Search engines cannot read it either, so the pages it lists are found more slowly.
3. Publish the file at that address, or remove the address from the sitemap index and robots.txt.
4. Example index entry after the fix: `<sitemap><loc>https://www.example.com/sitemaps/products.xml</loc></sitemap>`, pointing to a file that exists.
5. Open the address in a browser or run `curl -I <address>`. Expect `200` and an XML content type.
6. and 7. See above.

**SITEMAP_TOO_LARGE**

1. One file lists more than 50,000 addresses or is larger than 50 MB.
2. Search engines stop at the limit, so the rest are ignored.
3. Split the file into several sitemaps and list them in a sitemap index.
4. Example: `<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><sitemap><loc>https://www.example.com/sitemaps/products-1.xml</loc></sitemap><sitemap><loc>https://www.example.com/sitemaps/products-2.xml</loc></sitemap></sitemapindex>`
5. Count the entries (`grep -c "<loc>" file.xml`) and check the size (under 52,428,800 bytes uncompressed).
6. and 7. See above.

**SITEMAP_DUPLICATE_URLS**

1. An address appears more than once in the file, or already appeared in an earlier sitemap of the same site.
2. Repeats use up the limit and suggest the generator is wrong.
3. Deduplicate when generating, and make sure each page belongs to exactly one sitemap.
4. Example: a single `<url><loc>https://www.example.com/page-01</loc></url>` instead of two.
5. Compare the unique count of `<loc>` values with the total count.
6. and 7. See above.

**SITEMAP_FORMAT_INVALID** (not scored)

1. The file is unreadable or breaks the sitemaps.org protocol. Possible causes:
   - broken XML, an HTML page or an empty body;
   - a missing or wrong namespace;
   - an empty, relative or non-http(s) `<loc>`;
   - a `<lastmod>` that is not a W3C date;
   - elements the protocol does not allow.
2. Search engines may skip entries, or the whole file.
3. Fix the generator so that:
   - the root carries `xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"`;
   - every entry has an absolute http(s) `<loc>`;
   - `<lastmod>` uses `YYYY-MM-DD` or `YYYY-MM-DDThh:mm:ss+00:00`;
   - only protocol elements, or declared extensions, appear.
4. Example: `<url><loc>https://www.example.com/page-01</loc><lastmod>2026-12-01</lastmod></url>`
5. Validate the XML with an XML validator against the sitemaps.org schema, and open it in a browser to see that it is well-formed.
6. and 7. See above. The finding has no effect on the score, before or after the fix.

### 4.7 Final assessment (Faulty site)

| Item | Check #1 | Check #5 |
|---|---|---|
| Sitemap files | 20 (19 children + index) | 15 |
| Addresses listed / unique pages checked | 50,038 / 33 | 50 / 50 |
| Valid files (ok, no format issue) | 4 | 15 |
| Files with a finding | 12 (13 findings) | 0 |
| Files not judged (refused or transient) | 5 | 0 |
| Fixes verified | — | 13 of 13 |
| Health score | 43.8 | 47.7 |
| Result | **Fail**: sitemap problems found | **Pass**: no sitemap problem; whole tree judged |

The score difference between the checks is not only the sitemap fixes: check #5 also covered 50 pages instead of 33, which changes every page-based share.

## 5. Sitemap QC Report — Good site (`good-site.test`)

| | |
|---|---|
| Website / index | `http://good-site.test:8765`, `sitemap_index.xml` from robots.txt |
| Check | #2, 26 Dec 2026 18:44:56 to 18:45:35 UTC (39.1 s), status completed |
| Executive summary | 6 files (2 indexes), all ok, tree COMPLETE. 30 addresses listed and checked. 0 duplicates, 0 format issues, 0 sitemap findings. |

| Sitemap | Type | Parent | HTTP | Status | URLs | Duplicates | Findings |
|---|---|---|---:|---|---:|---:|---:|
| `/sitemap_index.xml` | index | — | 200 | ok | 4 | 0 | 0 |
| `/sitemaps/pages.xml` | urlset | index | 200 | ok | 12 | 0 | 0 |
| `/sitemaps/posts.xml.gz` | urlset (gzip) | index | 200 | ok | 8 | 0 | 0 |
| `/sitemaps/archive-index.xml` | index | index | 200 | ok | 1 | 0 | 0 |
| `/sitemaps/moved.xml` (301 → `moved-here.xml`) | urlset | index | 200 | ok | 4 | 0 | 0 |
| `/sitemaps/archive-2025.xml` | urlset | archive-index | 200 | ok | 6 | 0 | 0 |

Validation results: every rule passed (expected 0, actual 0). Score impact from sitemap rules: 0. Health score 48.2. That score is driven by page problems on the fixture pages, such as relative canonicals; it is not affected by the sitemaps.

Final assessment: **Pass.**

## 6. Sitemap QC Report — No-sitemap site (`nositemap-site.test`)

| | |
|---|---|
| Website | `http://nositemap-site.test:8765`; robots.txt has no `Sitemap:` line; `/sitemap.xml` answers 404 |
| Checks | #3, 18:45:35 UTC: failed after 0.4 s. #4, 18:45:57 to 18:46:09 UTC (11.9 s), follow internal links on: completed. |

What happened:

- **Check #3** failed with the message *"NO_SEEDS: No pages found in the sitemap. Add the sitemap address, upload a URL list, or turn on Follow internal links (Settings → Discovery) to crawl from the home page."*
  - The sitemap summary was still saved: 1 file, not_found, HTTP 404.
  - No fix is created by a failed check.
- **Check #4** crawled 4 pages by following links and raised two findings:

| Fix ID | Rule | Subject | Severity | Score impact (4 pages) | Status |
|---:|---|---|---|---:|---|
| 51 | SITEMAP_UNAVAILABLE | `http://nositemap-site.test:8765/sitemap.xml` (HTTP 404) | high | 17.5 Technical points | open |
| 57 | ROBOTS_TXT_SITEMAP | robots.txt names no sitemap | low | 3.75 Technical points | open |

On a 4-page site one site-wide finding weighs heavily, because the formula divides by the number of pages checked. This is expected behaviour, not a defect.

Remediation:

- Publish a sitemap and add `Sitemap: https://www.example.com/sitemap.xml` to robots.txt, or set the address under Settings → Site → **Sitemap address**.
- Then run **Check the site now**.

Final assessment: **Fail.** The site has no sitemap.

## 7. Scoring decision (unchanged)

The approved decision, applied as written:

- The V5-equivalent sitemap fixes remain scored.
- The V6 sitemap fixes remain scored: SITEMAP_UNAVAILABLE (high), SITEMAP_TOO_LARGE (high), SITEMAP_DUPLICATE_URLS (low).
- SITEMAP_FORMAT_INVALID keeps the medium severity approved on 26 December 2026. It stays unscored by owner decision (`SCORE_EXCLUDED_RULES` in `qc6/domain/score_scope.py`).
- No scoring weight or formula was changed. The formula is `qcv6-health-2.0`:
  - dimension weights: technical 0.35, links 0.25, content 0.20, performance 0.10, security 0.10;
  - severity weights: critical 1.0, high 0.7, medium 0.4, low 0.15.

How a single high-severity sitemap finding on a 33-page check costs 2.12 Technical points: 100 × 0.7 × 1 ÷ 33 = 2.12. Times the 0.35 Technical weight, that is 0.74 points of the overall score.

No severity or priority in this report was invented. Every value comes from `qc6/domain/rules.py`.

## 8. Reports produced by the app

Every export below was downloaded through the app's own API for the Faulty site:

| Export | Check #1 | Check #5 | Generation time (#1 / #5) | Structural check (`qc6.xlsx_check`) |
|---|---|---|---|---|
| Full workbook `export.workbook.xlsx` | 71,302 bytes, 26 sheets | 78,502 bytes, 26 sheets | 0.29 s / 0.19 s | 0 problems |
| Management workbook `export.report.xlsx` | 22,546 bytes, 5 sheets | 21,874 bytes, 5 sheets | 0.06 s / 0.04 s | 0 problems |
| Summary PDF `report.pdf` | 125,997 bytes, 4 pages | 138,585 bytes, 5 pages | 0.67 s / 0.62 s | — |

Rows in the full workbook from check #1 (including the header row):

| Sheet | Rows | Rows that mention sitemaps |
|---|---:|---:|
| QC Problems | 29 | 14 |
| QC Problem Pages | 468 | 16 |
| Tickets | 20 | 5 |
| Sitemap Progress | 9 | 9 (pages per sitemap) |

In check #5 the QC Problems sheet has 16 rows, of which 1 mentions sitemaps: NOT_IN_SITEMAP.

The files are in [`excel/`](excel/). They were checked structurally and by row counts. They were **not opened in Microsoft Excel**.

## 9. Timing summary

The full method and tables are in [SITEMAP_QC_PERFORMANCE_AND_TAT.md](SITEMAP_QC_PERFORMANCE_AND_TAT.md).

- **Check #1** (Faulty site, broken): 56.4 s in total.
  - Sitemap discovery took 17.4 s, from claim 18:43:17.62 to the first page request 18:43:35.00. Of that, 15 s was the timeout on `slow.xml`.
  - Fetching 19 sitemap files took 1.3 s.
  - Crawling 33 pages took about 3 s, followed by 25 real-browser visits.
  - The post-crawl steps took 0.38 s.
- **Check #5** (fixed): 40.9 s in total; discovery 1.4 s.
- **Check #2** (Good site): 39.1 s in total; discovery 1.0 s.
- **Sitemap stage only**, generated sitemaps, median of 3 runs:

  | Addresses | Discovery time | Peak RSS |
  |---:|---:|---:|
  | 1,000 | 0.16 s | 66 MB |
  | 10,000 | 0.49 s | 77 MB |
  | 50,000 | 2.01 s | 122 MB |
  | 100,000 | 4.11 s | 171 MB |
  | 100,000 (gzip) | 3.96 s | 165 MB |

## 10. Limitations

These are genuine limitations, not test gaps:

1. **No per-file inventory screen or sheet.** The per-file records are saved with each check but not shown. Problem files appear only through their findings. Section 4.3 and `excel/SITEMAP_QC_RESULTS.xlsx` were built from the saved records.
2. **No retry for sitemap fetches.** A transient 5xx or timeout holds the fixes until a later check reads the file. *(Later: transient failures are now retried within limits; a 500 is still final.)*
3. **Sequential fetching.** One file that never answers adds 15 s, and each such file adds another 15 s.
4. **Future and missing `<lastmod>` are not detected by V6.** The rules exist only for imported V5 history.
5. **`<lastmod>` check is stricter than W3C for short forms.** Year-only (`2026`) and year-month (`2026-12`) values are reported as invalid, although the W3C Datetime note allows them. *(Later: both forms are accepted, impossible time-zone offsets are rejected, and missing and future dates are counted per file without findings; see the technical specification §5.)*
6. **Only a whole-site check produces sitemap findings.** A URL-list check started from New check → Sitemap does not.
7. **No live-site test.** All results come from local fixtures. Network latency on real sites will make each file fetch slower than the loopback times above.
8. **Excel compatibility** was checked by structure and row counts only, not in Microsoft Excel.
