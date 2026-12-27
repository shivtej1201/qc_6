---
title: "Sitemap QC — Technical Specification"
subtitle: "CrawlPulse QC V6 · how sitemap files are found, read, validated, judged and reported"
version: "1.1"
date: "27 December 2026"
---

# Sitemap QC — Technical Specification

| | |
|---|---|
| Product | CrawlPulse QC V6, version 6.0.0 |
| Document | Technical specification, version 1.1, 27 December 2026 (functional completion: whole-site fix confirmation, Sitemap files screen, retries, `<lastmod>` forms) |
| Code state | commit `4210acb` (branch `sitemap-qc/accuracy-and-docs`) |
| Audience | Developers and maintainers |

This document describes the code as it is. Every module, setting and endpoint named here exists in the repository at the commit above.

## 1. Scope

Sitemap QC is the part of a **whole-site check** that:

- finds the site's sitemaps;
- reads every sitemap file;
- validates it against the sitemaps.org protocol and its limits;
- saves one record per file;
- turns the problems the site itself is responsible for into findings in the existing finding and fix lifecycle.

The page addresses it extracts become the pages that the check crawls.

Out of scope:

- page-level sitemap rules produced by the page analysis, such as NOT_IN_SITEMAP and SITEMAP_URL_REDIRECTS;
- URL-list checks;
- spot checks.

## 2. Components

| Component | File | Role |
|---|---|---|
| Discovery | `qc6/workers/runner.py` → `discover_urls()` | Chooses the start addresses: check option, site setting, robots.txt, or `/sitemap.xml`. Runs the reader and keeps its summary and file records in the check options. |
| Reader | `engine/qcv5/crawler/sitemap_extractor.py` → `SitemapExtractor` | Fetches files safely, decompresses gzip, stream-parses XML, follows sitemap indexes, validates, deduplicates and classifies each file. |
| robots.txt | same file → `RobotsManager` | Fetches and caches robots.txt per host and tests every extracted page address. 4xx or 5xx means no rules. |
| Safe network | `engine/qcv5/crawler/safe_net.py` → `safe_transport`; `URLNormalizer.is_safe_url` | Refuses private, loopback and link-local addresses, shorthand IP forms, other schemes, and names that do not resolve. Allowed only when `QC6_ALLOW_PRIVATE_TARGETS=true`. |
| File audit | `qc6/sitemap_audit.py` | `summarise()` builds the summary kept with the check; `file_records()` the per-file list; `findings()` the native findings; `judged()` which sitemaps the check decided. |
| Lifecycle | `qc6/workers/coverage.py` (`_sitemap_file_items`, `_sitemap_reach`), `qc6/workers/analysis.py`, `qc6/domain/fixes.py` → `after_run()` | Applies findings to fixes, and verifies or holds fixes. |
| Rules | `qc6/domain/rules.py` | Severity, dimension and texts of each rule. |
| Score | `qc6/domain/score.py`, `qc6/domain/score_scope.py` | Formula `qcv6-health-2.0`. `SCORE_EXCLUDED_RULES` holds SITEMAP_FORMAT_INVALID. |
| Reports | `export.workbook.xlsx`, `export.report.xlsx`, `report.pdf` endpoints in `qc6/api/` | Sitemap fixes in *QC Problems*, *QC Problem Pages* and *Tickets*; pages per sitemap in *Sitemap Progress*. |

## 3. Discovery

![Discovery](diagrams/01-discovery.png)

```mermaid
flowchart TD
  A[Whole-site check starts] --> B{URL list given?}
  B -- yes --> L[Use the list; no sitemap is read]
  B -- no --> C{Sitemap address in check options or Settings?}
  C -- yes --> E[Start from that address]
  C -- no --> D[GET base_url/robots.txt, timeout 15 s]
  D --> D1{HTTP 200 with Sitemap: lines?}
  D1 -- yes --> E2[Start from every Sitemap: line]
  D1 -- no --> E3[Start from base_url/sitemap.xml]
  E --> X[SitemapExtractor.extract_all]
  E2 --> X
  E3 --> X
  X --> S[_sitemap_audit summary and sitemap_files.json.gz]
  S --> P[Page list: dedupe, site scope, max_pages]
```

Rules, in order:

1. If the check has a URL list (`opts["urls"]`), no sitemap is read.
2. The start addresses come from the check option `sitemap`, then the site setting `sitemap` (Settings → Site → **Sitemap address**).
3. With neither, QC fetches `<base_url>/robots.txt`. This uses the site's identity headers, the safe transport and a 15 s timeout. Every line that starts with `sitemap:` (any case) is used.
4. With no `Sitemap:` line, or if robots.txt is not HTTP 200, QC uses `<base_url>/sitemap.xml`.
5. The reader is created with:
   - `max_urls` = the check's page limit (`qc6.presets.max_pages`: default 300,000);
   - `allow_local` = `QC6_ALLOW_PRIVATE_TARGETS`;
   - `use_browser_fallback=False`, so there is no attempt to get past a CDN refusal.
6. After extraction:
   - the summary goes to `runs.options._sitemap_audit`;
   - the file records go to `opts["_sitemap_files"]`, saved to `runs/<id>/sitemap_files.json.gz`.
7. The pages are then deduplicated (`qc6.url_lists.dedupe`), filtered by the site scope (`apply_scope`) and cut to the page limit.
8. If no page was found:
   - **without** following links, the check fails with `NO_SEEDS`;
   - **with** *Follow internal links* on, the check crawls from the home page.

## 4. Reading files

![Nested processing](diagrams/02-nested-processing.png)

| Limit or behaviour | Value | Source |
|---|---|---|
| Connect / read / write timeout | 5 s / 15 s / 5 s | `httpx.Timeout` in `SitemapExtractor.__init__` |
| Retries | transient failures only (timeout, failed connection, 429, 502, 503, 504): at most 3 attempts per file, 2 for a timeout; waits 0.5 s, 1 s … (cap 8 s, +0–25 % jitter) or what `Retry-After` asks (seconds or an HTTP date) up to 30 s; a longer `Retry-After` is not waited for; at most 30 s of waiting and retried requests per check. Never retried: 404, 410, 403, other 4xx, 500, invalid XML, an oversized file, DNS or certificate failures, safety refusals | `_fetch_retrying`, `qcv5/crawler/retry_policy.py` (shared with the page crawler) |
| Order | breadth-first queue, one file at a time (`queue.pop(0)`, awaited); a retry waits in place, so requests never overlap | `extract_all` |
| Redirects | followed manually, at most 10 hops, safety check on every hop | `_safe_fetch` |
| Maximum file size | 52,428,800 bytes (50 MB) uncompressed; the download stops at the limit | `max_response_size` |
| gzip | detected by magic bytes or a `.gz` name; decompressed in 64 KB chunks; stops at the size limit | `_decompress_if_gzip` |
| Index depth | 5 levels | `max_depth` |
| Addresses in total | `max_urls` (the check's page limit); reaching it cuts the tree | `extract_all` |
| Child address safety | each `<loc>` of an index is checked before it is queued; a refused one is recorded with classification `SITEMAP_REJECTED` | `extract_all` |

### 4.1 Classification and outcome

The reader gives each file a classification. `qc6/sitemap_audit.py` maps it to an outcome:

| Classification | Outcome | Conclusive? | Raises a finding? |
|---|---|---|---|
| parsed or index parsed | `ok` | yes | only for repeats or format issues |
| `SITEMAP_HTTP_404`, `SITEMAP_HTTP_410` | `not_found` | yes | SITEMAP_UNAVAILABLE |
| `SITEMAP_XML_INVALID`, `SITEMAP_INVALID_XML`, `SITEMAP_EMPTY` | `invalid` | yes | SITEMAP_FORMAT_INVALID |
| `SITEMAP_TOO_LARGE` | `too_large` | yes | SITEMAP_TOO_LARGE |
| `SITEMAP_HTTP_5XX` | `server_error` | no | no; fixes held |
| `SITEMAP_HTTP_403`, `SITEMAP_HTTP_429`, `BLOCKED_BY_TARGET_OR_WAF` | `blocked` | no | no; fixes held |
| `SITEMAP_TIMEOUT`, `SITEMAP_DNS_ERROR`, `SITEMAP_SSL_ERROR`, `SITEMAP_CONNECTION_ERROR` | `unreachable` | no | no; fixes held |
| `SITEMAP_REJECTED` | `rejected` | no | no; fixes held |
| `SITEMAP_HTTP_<code>` for another HTTP answer (401, 405 …); before this version such answers were labelled `SITEMAP_CONNECTION_ERROR` | `failed` | no | no; fixes held |
| anything else | `failed` | no | no; fixes held |

## 5. Validation

![Validation pipeline](diagrams/03-validation-pipeline.png)

`_stream_parse` records counts while parsing. `format_issues()` turns them into sentences. The checks:

| Check | Rule applied | Message (start) |
|---|---|---|
| Well-formed XML | If parsing fails after some entries, the recovered `<loc>` values are kept, and the file is marked malformed. | "the file is not well-formed XML (…)" |
| Namespace | The root must carry `http://www.sitemaps.org/schemas/sitemap/0.9`. | "the `<urlset>` root has no sitemap namespace" / "uses namespace '…'" |
| Empty `<loc>` | An entry without an address is skipped. | "N entries without a `<loc>` address (skipped)" |
| Relative `<loc>` | Read against the sitemap address and reported. | "N `<loc>` addresses are relative …" |
| Non-http(s) `<loc>` | Skipped. | "N `<loc>` addresses are not http(s) URLs (skipped)" |
| Unexpected elements | Elements the protocol does not allow in that root. | "N elements a `<urlset>` may not contain (…; ignored)" |
| `<lastmod>` | Must be a W3C Datetime: `YYYY`, `YYYY-MM`, `YYYY-MM-DD` or `YYYY-MM-DDThh:mm[:ss[.f]](Z\|±hh:mm)`, **and** a real date and time with a real time-zone offset (`lastmod_ok`). | "N `<lastmod>` values are not W3C dates" |
| Address count | More than 50,000 entries in one file. | "N entries: more than the 50,000 a sitemap file may list" |
| Repeats | An address already seen in this file or in an earlier sitemap of the same extraction. | counted in `duplicates` |

Validation never changes which addresses are extracted, with two exceptions: skipped empty and non-http(s) entries.

Missing and future `<lastmod>` values are counted per file and kept in the file record as `lastmod: {missing, invalid, future}` (`lastmod_stats`), shown in the Sitemap files detail. They raise **no finding**: `<lastmod>` is optional in the protocol, and a future date is still a valid date. *Future* means more than one day after the check (`LASTMOD_FUTURE_GRACE_S`, for time zones and clocks), comparing the earliest moment the value can mean (`lastmod_when`: a date without a time is midnight UTC). The rules SITEMAP_LASTMOD_FUTURE and SITEMAP_LASTMOD_MISSING keep their catalogue entries for imported V5 history and still have no V6 producer; producing them would be a new finding and needs an owner decision. Before this version, `YYYY` and `YYYY-MM` were reported as invalid and offsets such as `+24:00` were accepted.

## 6. Data saved with a check

### 6.1 Summary (`runs.options._sitemap_audit`)

| Field | Meaning |
|---|---|
| `files` | sitemap files seen, refused children included |
| `indexes` | files that were sitemap indexes |
| `outcomes` | count per outcome |
| `urls_listed` | `<loc>` entries in parsed urlsets, repeats included |
| `urls_extracted` | unique page addresses extracted |
| `duplicates` | repeated addresses |
| `rejected` | addresses the reader refused |
| `format_issue_files` | files with at least one format issue |
| `complete` | `COMPLETE`, `PARTIAL` or `FAILED` |
| `details` | up to 20 problem files with URL, parent, depth, outcome, HTTP status, URLs, bytes, format issues and error |
| `details_omitted` | problem files beyond 20 |

The API's check view (`_client_run`) removes `details` and keeps the counts.

### 6.2 File records (`runs/<id>/sitemap_files.json.gz`)

The file holds `{"files": [...], "cut": bool}`. Each file record has:

- `url`, `parent`
- `outcome`, `http_status`, `classification`
- `urls`, `size_bytes`, `duplicates`
- `format_issues` (each up to 300 characters)
- `error` (up to 300 characters)
- added in this version (older records lack them; the inventory shows them as not recorded): `kind` (`index` / `urlset`, read files only), `depth`, `response_time_ms` (last attempt), `content_type`, `redirects`, `final_url` (where the redirects ended), `attempts` and `attempt_log` (up to 5 entries: attempt, HTTP status, ms, result `ok` / `retried` / `final`, reason, wait in seconds)

`cut` is true when the reader stopped early, at the page limit or the index-depth limit.

Measured size: 216–326 bytes for 1 to 6 files, and 1,355 bytes for the 20-file faulty tree.

### 6.3 Sitemap inventory (`GET /api/v2/sites/{id}/sitemap-files`)

`qc6/sitemap_inventory.py` reads the record of §6.2 and the summary of §6.1; nothing is fetched again and no table is added. Parameters: `run` (default: the latest check of the site whose options hold `_sitemap_audit`), `show` (`all`, `problems`, `ok`, `unread`), `q` (part of the address), `offset`, `limit` (at most 1,000). The answer has `checks` (up to 30 checks that read sitemaps), `run`, `state`, `summary`, `counts` per filter, `files`, `total`.

| `state` | Meaning |
|---|---|
| `none` | no check of the site read the sitemaps |
| `not_read` | the chosen check didn't (spot check, URL list, stopped before discovery) |
| `reading` | the check is under way and the record isn't saved yet |
| `no_record` | summary only: the record file is missing |
| `ok` | one row per file |

Each row adds `validation` (`valid`, `issues`, `invalid`, `too_large`, `not_found`, `unread`) and `findings`: the native findings of the file, computed by `sitemap_audit.findings` on the same record, each with the id and status of its fix when one exists. "Last checked" is the check's time: the record has no time per file. The answer holds no data-directory path. A site outside the member's workspace, or a check of another site, answers 404.

## 7. Findings and verification

![Finding generation](diagrams/04-finding-generation.png)

`sitemap_audit.findings(rec)` returns `(rule, sitemap address, value, evidence)` for each conclusive file:

- `not_found` → SITEMAP_UNAVAILABLE, with the value "HTTP 404 / 410: the sitemap address doesn't exist".
- `invalid` → SITEMAP_FORMAT_INVALID, with "not a readable sitemap: <error>".
- `too_large` with no size known (download stopped) → SITEMAP_TOO_LARGE, with "over 52,428,800 bytes: QC stopped downloading at the limit …". Also any file over 50,000 addresses or 50 MB → SITEMAP_TOO_LARGE, with "N addresses, B bytes (limits …)".
- `ok` with repeats → SITEMAP_DUPLICATE_URLS.
- `ok` with format issues → SITEMAP_FORMAT_INVALID. The 50,000-entry sentence is left out because SITEMAP_TOO_LARGE reports it.
- One finding per rule and file. The subject is the sitemap address.
- The evidence holds the component, sitemap, parent, outcome, HTTP status, URLs, bytes and detail; format findings also hold the list of issues.

`sitemap_audit.judged(rec)` decides which fixes this check may verify:

- **No record** (URL list, spot or resumed check): nothing is judged, and every sitemap fix keeps its state.
- **Whole tree read and every file conclusive** (`cut` false): `{}`, meaning every sitemap is judged. A sitemap that is no longer listed counts as gone, and its fixes are verified.
- **Otherwise:** only conclusive files are judged. After a cut, repeats are not judged at all, because they are counted against the addresses read so far.

![Fix verification](diagrams/05-fix-verification.png)

```mermaid
stateDiagram-v2
  [*] --> open: found
  open --> in_progress: Start working
  open --> fixed_pending_check: I've fixed it
  in_progress --> fixed_pending_check: I've fixed it
  open --> verified: judged and not found
  in_progress --> verified: judged and not found
  fixed_pending_check --> verified: judged and not found
  fixed_pending_check --> open: found again
  verified --> open: found again (regressed)
  open --> wont_fix: Won't fix
```

`qc6/domain/fixes.after_run(status, seen)` implements the transitions. A verification writes a fix event of kind `verified`; a regression writes one of kind `regressed`.

## 8. Rules, severity and score

| Rule | Severity | Dimension | Scored | Producer |
|---|---|---|---|---|
| SITEMAP_UNAVAILABLE | high | technical | yes | `sitemap_audit.findings` |
| SITEMAP_TOO_LARGE | high | technical | yes | same |
| SITEMAP_DUPLICATE_URLS | low | technical | yes | same |
| SITEMAP_FORMAT_INVALID | medium | technical | **no** (`SCORE_EXCLUDED_RULES`) | same |
| SITEMAP_LASTMOD_INVALID / FUTURE / MISSING | low | technical | yes | none in V6 (imported V5 history only, `NO_V6_PRODUCER`) |

Score (`qcv6-health-2.0`):

- Each dimension = 100 × (1 − Σ severity weight × pages affected ÷ pages checked), floored at 0.
- Overall score = Σ dimension weight × dimension score.
- A sitemap finding counts as one affected page. On a check of *P* pages, a high finding costs 70 ÷ *P* Technical points.

All sitemap rules are in `CROSS_PAGE_RULES`, so a spot check never verifies them.

### Confirming a fix (`qc6/fix_tools.py`)

- **Scope.** `scope(fix)`: `journey` for journey problems; `site` when `analysis.judged_site_wide(rule, subject)` is true (every sitemap rule, the other cross-page rules and the site-dependent rules); otherwise `pages`.
- **`POST /api/v2/fixes/{id}/recheck`**, body `{"whole_site": true}` optional:
  - `pages` scope: unchanged. A spot check of the fix's pages (`coverage`, or `full` for browser-found problems).
  - `site` scope without `whole_site`: **HTTP 409** `{"needs": "site_check"}`. Nothing is started or recorded.
  - `site` scope with `whole_site`: joins the whole-site check of the site already under way when it can judge the fix (`full` covers `coverage`). Otherwise it starts one (`coverage`, or `full` for browser-found problems) with `services.start_run`. A spot check or a check of another kind under way: HTTP 409 (*another check isn't finished*).
  - Response: `run_id`, `kind`, `scope`, `joined`, `pages`. A `recheck` fix event records `{scope, joined, kind}` and the check.
- **One check per site.** `services.start_run` looks for a check under way and inserts the new one under a per-site advisory lock (`pg_advisory_xact_lock`), so two requests at the same moment cannot both start a check. A whole-site request that loses this race joins the check the other started.
- **Verification state.** `GET /api/v2/fixes/{id}` returns `verification` = `{scope, why, state, reason, run}`:
  - `verified`: the fix is verified; `run` is the check named by its `verified` event.
  - otherwise from the latest `recheck` event (for `site` scope only events naming a whole-site check), and for `site` scope from any later whole-site check of the site:
    - `running` when that check is queued, running, pausing, paused or cancelling (a check whose worker stopped goes back to the queue);
    - `failed` when it failed or was cancelled;
    - `still_open` when it completed: *found again* if it is the fix's `last_seen_run`, otherwise *could not judge* (for sitemap rules: the sitemap tree was cut or a file had no conclusive outcome);
    - `not_started` when there is no such request.
- **Verification itself is unchanged.** Only the lifecycle (`close_run`) verifies a fix, and only from a whole-site check that read every sitemap file with a conclusive answer. The state above only reads the events and checks.

## 9. Reports

![Report generation](diagrams/06-report-generation.png)

| Output | Endpoint | Sitemap content |
|---|---|---|
| Full workbook | `GET /api/v2/sites/{id}/export.workbook.xlsx?run=N` | *QC Problems* and *QC Problem Pages* (sitemap fixes with the sitemap address); *Tickets*; *Sitemap Progress* (pages per sitemap); *Sitemap Hreflang* when there are alternates |
| Management workbook | `GET /api/v2/sites/{id}/export.report.xlsx?run=N` | *Dashboard*, *Tickets* |
| Summary PDF | `GET /api/v2/sites/{id}/report.pdf?run=N` | sitemap fixes among the problems |
| Fixes list | `GET /api/v2/sites/{id}/fixes?view=needs\|verify\|verified\|all&q=…` | every sitemap fix with status |
| Start a whole-site check | `POST /api/v2/sites/{id}/runs` with `{"kind": "full"}` | — |

No endpoint returns the per-file records. They are read from `runs/<id>/sitemap_files.json.gz`.

## 10. Security

- Every sitemap request, every redirect hop and every child address goes through the safety check. Private, loopback, link-local and shorthand IP forms, and other schemes, are refused unless `QC6_ALLOW_PRIVATE_TARGETS` is on.
- Requests carry the site's honest identity headers. Login or token headers are added only for the site's own hosts (`httpx_hook`).
- There is no browser fallback and no attempt to get past a 403 from a CDN. The check reports the refusal.
- The gzip bomb limit and the 50 MB cap bound memory and disk use for each file.
- Saved records hold addresses, statuses and short messages only: no response bodies and no credentials.

## 11. Configuration that affects Sitemap QC

| Setting | Where | Effect |
|---|---|---|
| Sitemap address | Settings → Site → **Sitemap address** (site setting `sitemap`) | Start address. Empty means robots.txt, then `/sitemap.xml`. |
| Most pages in one check | Settings → Discovery (site setting `max_pages`, default 300,000) | Also the reader's `max_urls`. Reaching it cuts the tree. |
| Follow internal links | Settings → Discovery | Lets a check without sitemap pages crawl from the home page instead of failing with `NO_SEEDS`. |
| Scope | Site setting `scope` | Filters extracted pages. Does not change which sitemaps are read. |
| `QC6_ALLOW_PRIVATE_TARGETS` | Server environment | Allows private or loopback targets. Test environments only. |

No setting changes the timeouts, the retry limits (3 attempts, 2 for a timeout, 30 s per check), the 50,000 or 50 MB limits, or the index depth. They are code constants.
