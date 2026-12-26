# Sitemap audit: file format checks and the per-check sitemap summary

## What already existed (unchanged here)
| Area | Where |
|---|---|
| Discovery: configured sitemap, else robots.txt `Sitemap:` lines, else `/sitemap.xml`; index recursion (depth 5), loop protection (visited set), gzip | `qc6/workers/runner.discover_urls`, `SitemapExtractor.extract_all` |
| 50 MB per-file cap (streamed, also after gunzip), streaming pull parser, XXE / nesting guards, SSRF checks on every child address | `SitemapExtractor` |
| Fetch failures classified (403 / WAF, 404, 429, 5xx, timeout, DNS, TLS, connection, empty, invalid XML); a CDN refusal is reported and never worked around | `extract_all`, `discover_urls` |
| Page-level sitemap rules on crawled pages: `SITEMAP_URL_REDIRECTS`, `SITEMAP_URL_NOT_HTML`, `SITEMAP_URL_BLOCKED_BY_ROBOTS`, `SITEMAP_URL_PARAMETERS`, `SITEMAP_URL_PRIVATE`, `SITEMAP_SLASH_DUPLICATE`, `NOINDEX_IN_SITEMAP`, `CANONICAL_ELSEWHERE`, `NOT_IN_SITEMAP`, `PAGE_NOT_FOUND` | V5 cross-page audit → `qc6.domain.v5_map` |
| Per-file rules `SITEMAP_UNAVAILABLE`, `SITEMAP_TOO_LARGE`, `SITEMAP_DUPLICATE_URLS`, `SITEMAP_LASTMOD_*` | V5 per-sitemap tables only: **no V6 producer** (`rule_checkers.v5_sitemap_files`, kept unchanged by checks) |

Sitemap validation stays separate from the crawler: the sitemap only supplies seed pages; a blocked, slow or failed
page request is `LINK_NOT_VERIFIED` / held, never "broken".

## Added
1. **Format checks per sitemap file** (`SitemapExtractor._stream_parse` → `format_issues()`): root namespace missing or
   not `http://www.sitemaps.org/schemas/sitemap/0.9`; entries without `<loc>`; relative `<loc>`; non-http(s) `<loc>`;
   elements the root may not contain (e.g. `<sitemap>` inside `<urlset>`); `<lastmod>` that isn't a W3C date; more than
   50,000 entries. Counted during the same streaming pass (no tree, no second read). Recorded on each file's
   `sitemap_sources` record as `format_issues` (plain sentences). **Which URLs are extracted is unchanged** (relative
   addresses are still read against the sitemap address, as before).
2. **Over-50 MB files** are classified `SITEMAP_TOO_LARGE` instead of falling into `SITEMAP_CONNECTION_ERROR`, so a
   site's oversized file is no longer counted as a network failure.
3. **Per-check summary** (`qc6/sitemap_audit.summarise`, stored as `runs.options["_sitemap_audit"]`): files read,
   indexes, outcome counts (`ok`, `not_found`, `invalid`, `too_large`, `server_error`, `blocked`, `unreachable`,
   `failed`), URLs listed / extracted, duplicates, rejected, files with format issues, completeness, and details of up
   to 20 problem files (bounded: about 5 KB for 20 failing files with ordinary addresses, at most about 50 KB with very
   long addresses and messages). Saved with the check's seed list when discovery finds pages, and on its own when
   discovery fails (CDN refusal, no pages, NoSeeds) so the evidence of the refusal is kept. The API's run payload
   (`_client_run`) sends the counts only, not the per-file details. Checks started from a URL list and resumed checks
   don't read the sitemap again: no summary.

The summary itself is evidence only. No extra request: the counts come from bytes already read.

## Native findings (branch `feature/sitemap-native-findings`, stacked on this PR)
Whole-site checks that read the sitemap turn the per-file records into findings in the existing finding / fix
lifecycle (`qc6.sitemap_audit.findings`, added in `qc6/workers/coverage.py`). Subject and page = the sitemap's
address; evidence = outcome, parent sitemap, HTTP status, entries, size, the format problems.

| Rule | When | Score |
|---|---|---|
| `SITEMAP_UNAVAILABLE` | 404 / 410 | as before (high) |
| `SITEMAP_TOO_LARGE` | over 50,000 entries or 50 MB | as before (high) |
| `SITEMAP_DUPLICATE_URLS` | addresses listed again, here or in an earlier sitemap (V5's definition) | as before (low) |
| `SITEMAP_FORMAT_INVALID` (new) | unreadable XML / empty / wrong root; missing or wrong namespace; missing, relative or non-http `<loc>`; foreign elements; non-W3C `<lastmod>` | not scored (severity medium, approved; kept unscored by owner decision) |

* **Never a finding:** 403 / 429 / CDN refusal, 5xx, timeout, DNS / TLS / connection error, another HTTP status. Their
  sitemap's fixes are held (not verified).
* **Verification** (`qc6.sitemap_audit.judged`, checker `sitemap_files` in `RULE_CHECKER_MAP.md`): a fix is judged on
  the sitemaps that gave the site's own answer. When the reader saw the whole tree (no limit hit) and every file
  answered, every sitemap is judged, so a sitemap no longer listed anywhere is verified as gone. A limit hit: unread
  files and `SITEMAP_DUPLICATE_URLS` are not judged. Cross-page rules: a page that failed holds them (existing rule).
* **Not judged, unchanged:** spot checks, URL-list checks, resumed checks without the saved list, imported V5 history
  (`LEGACY_SITEMAP_FILE_SUBJECTS`). The three `SITEMAP_LASTMOD_*` rules stay V5-only (invalid dates of a V6 check are
  in `SITEMAP_FORMAT_INVALID`).
* **Storage:** the per-file list goes to `runs/<id>/sitemap_files.json.gz` (like the hreflang alternates), not into the
  check's row. No migration.
* **Score effect:** sites whose sitemaps return 404, exceed the limits or repeat addresses now get those (already
  score-included) fixes from V6 checks, as V5 checks did. **Owner decisions (2026-12-26):** the three existing rules
  stay scored; `SITEMAP_FORMAT_INVALID` has severity medium (approved) and stays unscored (`SCORE_EXCLUDED_RULES`).
  No change to the score formula or weights.

## Not done
* Showing the summary in the UI / reports (findings already appear everywhere fixes do).
* Reading robots.txt `Sitemap:` lines *in addition to* a configured sitemap (today: only when none is configured).
* A 5xx sitemap is never a finding (treated as transient); a persistent 5xx stays visible only in the summary.

## Tests
`tests/test_sitemap_audit.py` (12): each format check, the 50,000 boundary, malformed XML / wrong root still failing,
an index with a nested index, a self-loop and a loop back, duplicates within and across files, gzip, 404, invalid XML,
403 (reported as `blocked`), a redirect to another sitemap, an oversized file (`too_large`), a timeout (`unreachable`,
never `not_found`), the bounded summary, `discover_urls` returning it in the check's options, a real check
(`execute_run` on PostgreSQL) saving it on success and when the CDN refuses, and the run payload without details.

Native findings (`tests/test_sitemap_audit.py`): a valid sitemap raises nothing; each site fault has its own rule and
evidence; refusals / 5xx / timeouts / other statuses raise nothing and hold; a reader stopped at a limit judges only
what it read; no record judges nothing; the over-limit sentence isn't reported twice; a real nested index with a gzip
child, a 404 child and a child without namespace and with a bad date; and three real checks on PostgreSQL: found ->
held while the CDN refuses the sitemap -> verified once repaired (including the 404 sitemap no longer listed).
