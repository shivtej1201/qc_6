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

Evidence only: **no new rule, no finding, no score, no fix-lifecycle change, no migration, no API change** (an additive
key in a check's options; keys starting with `_` are internal). No extra request: the counts come from bytes already read.

## Not done (needs a separate decision)
* **A V6 producer for per-file findings** (`SITEMAP_UNAVAILABLE`, `SITEMAP_TOO_LARGE`, `SITEMAP_DUPLICATE_URLS`, a new
  `SITEMAP_FORMAT_INVALID`) from this summary. It turns on rules that V6 checks never raise today, changes their
  verification (today: "always unchanged") and, for score-included rules, site scores. Proposal: findings with subject =
  sitemap address, judged only by a whole-site check whose sitemap discovery completed; `SITEMAP_FORMAT_INVALID`
  score-excluded until its severity is approved; "blocked" / "unreachable" files raise nothing (only
  `not_found` / `invalid` / `too_large` / `server_error` after a retry).
* Showing the summary in the UI / reports.
* Reading robots.txt `Sitemap:` lines *in addition to* a configured sitemap (today: only when none is configured).

## Tests
`tests/test_sitemap_audit.py` (12): each format check, the 50,000 boundary, malformed XML / wrong root still failing,
an index with a nested index, a self-loop and a loop back, duplicates within and across files, gzip, 404, invalid XML,
403 (reported as `blocked`), a redirect to another sitemap, an oversized file (`too_large`), a timeout (`unreachable`,
never `not_found`), the bounded summary, `discover_urls` returning it in the check's options, a real check
(`execute_run` on PostgreSQL) saving it on success and when the CDN refuses, and the run payload without details.
