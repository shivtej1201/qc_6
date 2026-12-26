---
title: "Sitemap QC — QA and Test Report"
subtitle: "CrawlPulse QC V6 · automated tests, fixture scenarios, defects and results"
version: "1.0"
date: "26 December 2026"
---

# Sitemap QC — QA and Test Report

| | |
|---|---|
| Product | CrawlPulse QC V6, version 6.0.0 |
| Document | QA and test report, version 1.0, 26 December 2026 |
| Code state tested | commit `4210acb` (branch `sitemap-qc/accuracy-and-docs`, based on `main` `c34f7ea`) |
| Test environment | Linux, 4 CPUs, 15 GB RAM; Python 3.13; PostgreSQL 16; Chromium (Playwright) |

## 1. Summary

| Test level | Result |
|---|---|
| New sitemap tests (`tests/test_sitemap_audit.py`, 27 tests) | 27 passed |
| Sitemap, SEO-relations and extractor related tests | 273 passed, 0 failed (211.7 s) |
| Full repository suite on `4210acb` | 3,061 passed, 0 failed, 0 skipped, 24 warnings in 1,629.4 s (27:09) |
| Fixture scenarios through the real app (§4) | 24 scenarios; every observed result matched the expected result |
| Fix verification through the real app | 13 of 13 sitemap fixes verified by check #5 |
| Exports through the real app | 6 files downloaded; 4 workbooks with 0 structural problems; 2 PDFs (4 and 5 pages) |
| Microsoft Excel | **Not tested.** Structure and row counts only. |
| Live websites | **Not tested.** Outbound access is restricted in this environment. |

## 2. Defects found during verification and fixed

All six were found while preparing the fixture runs. They are fixed in commit `4210acb`.

| # | Defect | Effect before the fix | Fix | Test |
|---|---|---|---|---|
| D1 | HTTP 410 was not classified | A removed sitemap (410) got outcome `failed`: no finding, and its fixes were never judged | `SITEMAP_HTTP_410` → `not_found` → SITEMAP_UNAVAILABLE | `test_gone_timeout_empty_and_refused_child_are_told_apart` |
| D2 | XML the parser partly recovered was reported as valid | A broken sitemap raised no finding | Recovery marks the file `malformed`; `format_issues` reports it | `test_recovered_malformed_xml_is_reported_as_a_format_problem` |
| D3 | A child sitemap refused by the safety check left no record | The file was silently missing from the inventory and the counts | A `SITEMAP_REJECTED` record with its parent and reason (outcome `rejected`, no finding) | `test_gone_timeout_empty_and_refused_child_are_told_apart` |
| D4 | A download stopped at the size limit claimed "0 addresses, 0 bytes" | Misleading evidence | Evidence says "over 52,428,800 bytes: QC stopped downloading at the limit" | `test_a_download_stopped_at_the_size_limit_does_not_claim_zero_bytes` |
| D5 | Impossible dates (`2026-13-45`, `25:00`) were accepted as `<lastmod>` | Not reported | `lastmod_ok()` checks the real date and time | `test_lastmod_must_be_a_real_date_and_time` |
| D6 | A timeout gave a generic message, and an empty body had no message | Unclear evidence | "timeout: no answer within 15 s (ReadTimeout)"; "the sitemap answered HTTP 200 with an empty body" | `test_gone_timeout_empty_and_refused_child_are_told_apart` |

Before and after on the faulty fixture, running the reader directly:

- `main` produced 11 findings. It missed `gone.xml` (410) and `malformed.xml`.
- `4210acb` produces 13 findings.

No scoring weight, formula, severity, rule meaning, priority or fix identity was changed.

## 3. Automated tests

### 3.1 New tests

| Test | What it proves |
|---|---|
| `test_lastmod_must_be_a_real_date_and_time` | W3C forms are accepted; impossible dates and times are rejected |
| `test_recovered_malformed_xml_is_reported_as_a_format_problem` | Recovered broken XML gives a format issue, and the recovered addresses are still extracted |
| `test_gone_timeout_empty_and_refused_child_are_told_apart` | 410 → not_found; timeout → unreachable with a clear message; empty body → invalid; refused child → rejected record, no finding |
| `test_a_download_stopped_at_the_size_limit_does_not_claim_zero_bytes` | Exact evidence text for a download stopped at the size limit |

### 3.2 Related set

The set is the sitemap audit tests together with the repository's other sitemap, sitemap-extractor and SEO-relations test files: 273 passed, 9 warnings, 211.7 s.

The warnings are pre-existing deprecation warnings from third-party packages.

### 3.3 Full suite

Command (from the repository root):

```bash
QC6_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:5440/<empty database> python -m pytest -q -p no:cacheprovider -rs
```

Result on `4210acb`: 3,061 passed, 0 failed, 0 skipped, 24 warnings in 1,629.4 s (27:09)

Reference: the same suite on `main` `c34f7ea` gave 3,057 passed, 0 failed in 27:03 on this machine. CI on `c34f7ea`:

- Linux 3.11, 3.12 and 3.13, macOS, Windows and Wheels all succeeded.
- Windows: 3,052 passed, 5 skipped.

## 4. Fixture scenarios through the real app

The detailed per-scenario table, with HTTP status, response time, URLs, findings, fix ids, score impact and verification, is in the Complete Report §3.2. Pass means the observed result equals the expected result.

| ID | Scenario | Expected | Observed | Result |
|---|---|---|---|---|
| SQ-01 | Valid sitemap index via robots.txt | read, no finding | ok, no finding | Pass |
| SQ-02 | Nested index | child index followed | `archive-index` → `archive-2025` (6) | Pass |
| SQ-03 | gzip sitemap | decompressed and read | 8 and 5 addresses | Pass |
| SQ-04 | Redirected sitemap (301) | followed, safety-checked | 4 addresses | Pass |
| SQ-24 | Valid child sitemap | read | 10 addresses | Pass |
| SQ-05 | Malformed XML | FORMAT_INVALID, recovered addresses kept | fix 10, 3 addresses | Pass |
| SQ-06 | HTML instead of XML | FORMAT_INVALID | fix 11 | Pass |
| SQ-07 | Empty body | FORMAT_INVALID | fix 12 | Pass |
| SQ-08 | Wrong namespace | FORMAT_INVALID | fix 13 | Pass |
| SQ-09 | Empty, relative and non-http(s) `<loc>` | FORMAT_INVALID with 3 counts | fix 14 | Pass |
| SQ-10 | Duplicate addresses | DUPLICATE_URLS | fix 15 (3 repeats) | Pass |
| SQ-11 | Invalid `<lastmod>` | FORMAT_INVALID | fix 16 (3 values) | Pass |
| SQ-12 | Unexpected elements | FORMAT_INVALID | fix 17 | Pass |
| SQ-13 | Over 50,000 addresses | TOO_LARGE (+ repeats) | fixes 18, 19 | Pass |
| SQ-14 | Over 50 MB | TOO_LARGE, download stopped | fix 20 | Pass |
| SQ-15 | 404 | UNAVAILABLE | fix 21 | Pass |
| SQ-16 | 410 | UNAVAILABLE | fix 22 | Pass |
| SQ-17 | 403 | blocked, no finding | no finding | Pass |
| SQ-18 | 429 | blocked, no finding | no finding | Pass |
| SQ-19 | 500 (transient) | server_error, no finding | no finding | Pass |
| SQ-20 | No answer for 20 s | unreachable after 15 s, no finding | no finding, 15 s | Pass |
| SQ-21 | Host that does not resolve | rejected, not fetched | rejected record | Pass |
| SQ-22 | No sitemap at all | /sitemap.xml tried; NO_SEEDS without link following; UNAVAILABLE with it | check #3 NO_SEEDS; check #4 fix 51 | Pass |
| SQ-23 | Corrections published | all 13 fixes verified | 13 verified, events at 18:47:03 UTC | Pass |

Extra observation: **Check this fix now** on sitemap fix 51 ran a 1-page spot check (check #6). The fix stayed open, which is expected because sitemap rules are cross-page. The toast says "It's confirmed when every one is clean", which may mislead for sitemap fixes. See Release document §5, item 4.

## 5. Report validation

| File | Validation | Result |
|---|---|---|
| `excel/faulty-check-1-workbook.xlsx` | `qc6.xlsx_check`; openpyxl sheet and row count | 0 problems; 26 sheets; QC Problems 29 rows (14 sitemap), Sitemap Progress 9 |
| `excel/faulty-check-5-workbook.xlsx` | same | 0 problems; QC Problems 16 rows (1 sitemap: NOT_IN_SITEMAP), Sitemap Progress 15 |
| `excel/faulty-check-1-management.xlsx` and `-5-` | same | 0 problems; 5 sheets |
| `excel/good-check-2-workbook.xlsx` | same | 0 problems; Sitemap Progress 5 rows |
| `excel/faulty-check-1-summary.pdf`, `-5-` | `pdfinfo` | 4 and 5 pages |
| `excel/SITEMAP_QC_RESULTS.xlsx` (built for this package) | `qc6.xlsx_check`; row counts against the evidence JSON | see the README of this package |

## 6. Not tested, and why

| Item | Reason |
|---|---|
| Microsoft Excel | Not available here. Only structural checks were run. |
| Live websites | Outbound access is limited to an allow-list in this environment. |
| Sitemaps over 100,000 addresses | Not needed for the brief (largest tier 100K). The page limit applies to larger trees. |
| 1,000,000 addresses | Explicitly out of scope. |
| Windows and macOS for the new tests | The full CI matrix runs when the pull request is opened (see the release document). |
