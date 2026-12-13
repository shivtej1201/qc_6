# Phase 1 technical design: native spider, crawl depth, unified indexability

Status: design, **revised after the design review of 12 Dec 2026**. Section 9 (*Design Review Decisions and Corrected
Behaviour*) is binding and supersedes sections 2–8 wherever they differ; superseded statements are marked below.
Branch: `feature/qc6-native-spider-phase1`.
Inputs: `FEATURE_GAP_MATRIX.md`, `SEO_SPIDER_ROADMAP.md` (Phase 1), Phase 0 baseline (260 tests, 10 min 25 s; 5,000-page run).

## 1. Current architecture (verified in the code)

### 1.1 Discovery

`qc6/workers/runner.py::discover_urls` builds the full page list **before** the crawl:

* `opts["urls"]` (pasted list / uploaded file) → `apply_scope` → first `max_pages`.
* otherwise sitemaps: the site's `sitemap` setting, else robots.txt `Sitemap:` lines, else `/sitemap.xml`,
  read by V5 `SitemapExtractor` → `qc6.url_lists.dedupe` → `apply_scope` → first `max_pages`.
* nothing found → `execute_run` raises `No pages found: the sitemap is empty or could not be read.`

The list is stored in `runs.options._urls` so a resume crawls the same pages.

### 1.2 Crawl

`qc6/workers/coverage.py::run_coverage` creates `FingerprintEngine` (subclass of V5
`engine/qcv5/crawler/on_page_audit_engine.py::OnPageAuditEngine`) on the per-run SQLite WAL file
`data/runs/<id>/coverage.db`, calls `initialize_inventory(entries)` (idempotent `INSERT OR IGNORE` into
`on_page_source_pages`, PK `(job_id, source_page_url)`), then `run()`.

`run()` is a bounded producer/consumer pipeline:

```
source_producer -> fetch_q -> fetch_worker (GET, manual redirects, robots check, SSRF-safe transport, shared primary rate budget)
                -> parse_q -> parse_worker (one Parser pass in a thread pool: links, images, SEO row)
                -> write_q -> single SQLite writer (batched transactions, writer-owned counter mirror)
                -> dest_q  -> dest_worker (status check of each unique link, need_body=False)
```

* The producer feeds the `PENDING` rows selected at start; a pass ends when `src_outstanding == 0`;
  WAF-requeued pages form the next pass.
* Every link found is classified by `classify_and_normalize_discovered_url` (`INTERNAL` = same registrable
  domain) and becomes a row in `on_page_link_relationships` plus a **status check** in
  `on_page_validation_cache`. A link is never turned into a source page. This is the Phase 0 gap: in the 5K
  benchmark, the 200 `/c/` pages reachable only through links were status-checked (`seeded_by=DEST_CHECK`) and never parsed.
* Robots: `fetch_url_manual_redirects` calls `RobotsCache.check` before any request; a disallowed URL gets
  `crawl_state=BLOCKED`, `robots_status=DISALLOWED`, `error_type=ROBOTS_BLOCKED` and no request is sent.
* SSRF / DNS rebinding: `PerHostPoolTransport(allow_local=...)` + `safe_net` connect to the checked IP.
* Pause: `request_stop()` → queued pages stay `PENDING`. Crash: rows not yet flushed stay `PENDING`; on restart,
  `initialize_inventory` is a no-op and `run()` selects `PENDING` again.

### 1.3 Import into PostgreSQL

`import_coverage` reads `on_page_source_pages` LEFT JOIN `on_page_seo_pages` and inserts one row per page into
`pages (run_id, url, path, template_id, http_status, final_url, title, facts JSONB)`.

### 1.4 Indexability today: four different formulas

| Where | Formula |
|---|---|
| V5 `seo_audit.page_facts` | `indexable = not noindex` (meta + header), 2xx HTML pages only |
| `qc6/inventory.py` filter / column | `facts.noindex` only (a 404 or a redirect counts as "may be indexed") |
| `qc6/compare.py` | `facts.noindex` only |
| `qc6/inspector.py` (single URL) | `not noindex and 2xx and robots allowed` |

No status or reason is stored; failed pages look "indexable".

**Found while designing:** `import_coverage` selects `meta_description`, `h1_text` and `canonical_url` only
when `on_page_seo_pages.canonical_url` exists. That column never exists (the V5 column is `canonical_href`), so
`facts.meta_description` and `facts.h1_text` are always empty in PostgreSQL (5K run: 0 of 5,000 filled, against
5,000 in SQLite). Compare's "description / H1 changed" therefore never fires. The same query has to change for
indexability, so Phase 1 fixes the gate (select by `canonical_href`). This is a data fix, not a Phase 2 rule mapping.

### 1.5 Depth today

`facts.depth` = **click depth from the home page**, computed after the crawl by `qc6/linkgraph.py` over the
links in Parquet (the explorer column "Clicks from home"). There is no crawl/discovery depth and no depth limit.

## 2. Proposed changes

### 2.1 Spider mode (extends `OnPageAuditEngine`; no second crawler)

New engine attributes (all off by default, so V5 callers and existing tests behave exactly as before):

| Attribute | Meaning |
|---|---|
| `spider: bool` | follow internal links |
| `spider_max_depth: Optional[int]` | deepest discovery depth that is fetched (None = no limit) |
| `spider_max_pages: int` | most rows in the inventory (seeds included) |
| `spider_hosts: Set[str]` | hosts that may become crawl targets (the site's primary host plus its `www.`/bare twin) |
| `spider_filter: Callable[[str], Optional[str]]` | V6 hook: returns a rejection reason (crawl scope include/exclude) or None |
| `spider_key: Callable[[str], str]` | V6 hook: duplicate key (`qc6.url_lists.dedup_key`: tracking parameters, parameter order) |

**Candidate selection** (in `parse_worker`, after the page's links are extracted, before anything is persisted):

1. Source page must be followable: final status 2xx, HTML content type, final host in `spider_hosts`, not
   `nofollow` (meta robots / X-Robots-Tag) and depth < `spider_max_depth`.
2. Link types followed: `ANCHOR`, `AREA` (navigation links). Not canonical, hreflang, iframe, scripts, images, forms.
   Links with `rel="nofollow"` are not followed (recorded and status-checked as today).
3. The link was already resolved against the page's `<base href>`/final URL and normalised by the existing
   `URLNormalizer` (fragment removed, scheme/host lower-cased, default port, trailing-slash policy). Fragment-only,
   `mailto:`, `tel:`, `javascript:`, `data:` and invalid URLs are already classified `FRAGMENT`/`NON_HTTP`/`INVALID`
   and are never candidates.
4. Host must be in `spider_hosts` (other subdomains and other sites are status-checked only, never crawled).
5. `UrlRules.classify` exclusions already applied at extraction; then `spider_filter` (crawl scope).
6. File extension must not be a binary/non-page resource (`.pdf .zip .jpg .png .gif .webp .svg .mp4 .mp3 .css .js
   .xml .json .doc(x) .xls(x) .ppt(x) .woff2` ...). Content type is confirmed after the fetch: links are only
   followed from HTML responses.
7. Duplicate check on `spider_key(url)` against an in-memory set of every inventory key (loaded on start/resume;
   bounded by `spider_max_pages`).
8. Depth = parent depth + 1; reject if `> spider_max_depth`.
9. Page limit: reject when the inventory already holds `spider_max_pages` rows.
10. robots.txt: `RobotsCache.check` (same cache, same RFC 9309 rules). A disallowed candidate is recorded as a
    `BLOCKED` row (`robots_status=DISALLOWED`, `error_type=ROBOTS_BLOCKED`) **without any request**, so it shows as
    "blocked by robots.txt" in the inventory and indexability. It counts towards the page limit.

Rejections are counted per reason (`external`, `nofollow`, `not_a_page`, `duplicate`, `scope`, `depth`, `limit`,
`robots`), returned in the run stats (`stats["spider"]`) and stored in the run summary (`summary.spider`).

**Persistence (crash-safe):** accepted candidates travel inside the parent's `source` packet (`src_update["_spider"]`)
and are inserted by the single writer in **the same SQLite transaction** that marks the parent `COMPLETED`
(`INSERT OR IGNORE`, `source_page_url = normalized URL`). Either the parent is still `PENDING` after a crash
(it is fetched again and rediscovers the same children; `INSERT OR IGNORE` + the key set prevent duplicates)
or the parent and all its children are on disk. The writer-owned counter mirror adds the inserted rows to
`total` and `PENDING`/`BLOCKED`, so reconciliation still passes.

**Feeding:** the producer no longer stops after its initial list. While a pass is running it drains a min-heap of
newly discovered items ordered by `(depth, sequence)`, so shallow pages are fetched before deeper ones (close to
breadth-first without a level barrier). The pass ends when nothing is in flight and the heap is empty. Bounded
queues are unchanged (the heap only holds URLs already persisted or about to be, bounded by the page limit).

**Minimum depth:** if a known, not-yet-fetched URL is found again at a smaller depth, its depth is lowered (in
memory and with `UPDATE ... WHERE crawl_depth > ?` in the next transaction). *[Superseded by 9.4: the minimum depth is
always kept, fetched pages included.]* A page already fetched keeps the depth
it was fetched at (documented limitation; the heap order makes this rare).

**Redirects:** a source page that redirects is fetched with manual redirects (unchanged). Its links are resolved
against the final URL and get `parent depth + 1`; hops do not add depth. A redirect target on another host is not
followed.

**Pause / resume / crash:** `PENDING` rows (seeds and discovered) are selected on resume with their stored depth
and source; the key set is rebuilt from all rows; finished pages are never fetched again. `runs.options._urls`
keeps only the seed list (not the discovered pages).

**Rate limits:** unchanged. Discovered pages are ordinary source fetches: the shared primary budget, robots
Crawl-delay pacing, per-host limits and WAF cooldown apply. No concurrency is raised.

### 2.2 Seeds and depth semantics

| Seed | `discovery_source` | `crawl_depth` |
|---|---|---|
| Home page (`site.base_url`), spider on | `homepage` | 0 |
| Sitemap URL | `sitemap` | 0 |
| Pasted / uploaded URL | `supplied` | 0 |
| Found through a link | `link` | parent + 1 |

* Depth is "link hops from the nearest seed". With spider off, every page is a depth-0 seed (sitemap-only
  behaviour preserved exactly: no link is followed).
* The home page is always seed 0 with spider on. If it is also in the sitemap it appears once (`homepage` wins).
* Click depth from the home page (`facts.depth`, link graph after the crawl) is unchanged and stays a separate
  column ("Clicks from home"); crawl depth is the new "Crawl depth" column.
* **No sitemap:** with spider on, discovery that finds nothing is not an error: the home page is the only seed.
  *[Superseded by 9.2: no automatic spider activation.]* With spider off and nothing found, the run falls back to spider mode from the home page (bounded by the site's
  depth and page limits) and records a run event saying so, instead of failing with "No pages found".

### 2.3 Site settings (existing JSONB `sites.settings`, no table change)

| Key | Type / range | Default | Effect |
|---|---|---|---|
| `spider` | bool | `false` | follow internal links (default keeps sitemap-only behaviour) |
| `max_depth` | int 0..100 | `10` | deepest crawl depth fetched when spider is on |
| `max_pages` | existing, 1..1,000,000 | 300,000 | inventory limit (seeds + discovered) |

Run options (`POST /api/v2/sites/{id}/runs`) accept `spider` and `max_depth` overrides like `max_pages` today.

### 2.4 Unified indexability: `qc6/indexability.py`

One pure function, `evaluate(PageSignals) -> Indexability(status, reason, details)`, used everywhere:

* `status`: `indexable` | `non_indexable` | `unknown`; API `indexable`: true | false | null (unknown).
* Reasons (stable codes): `INDEXABLE`, `NOINDEX_META`, `NOINDEX_HEADER`, `ROBOTS_BLOCKED`, `NON_200_STATUS`,
  `REDIRECT`, `CANONICALIZED`, `CANONICAL_INVALID`, `CRAWL_FAILED`, `UNKNOWN`.

**Precedence (first match wins):**

| # | Condition | Status | Reason |
|---|---|---|---|
| 1 | not fetched yet (`PENDING`) | unknown | `UNKNOWN` |
| 2 | disallowed by robots.txt (no request sent) | ~~non_indexable~~ **unknown** (9.1) | `ROBOTS_BLOCKED` |
| 3 | no HTTP answer (timeout, DNS, TLS, connection), or a WAF/challenge answer instead of the page | unknown | `CRAWL_FAILED` |
| 4 | the requested URL redirected (any 3xx hop) | non_indexable | `REDIRECT` (details: final URL, final status) |
| 5 | final status is not 200 (4xx, 5xx, 204 ...) | non_indexable | `NON_200_STATUS` (details: status) |
| 6 | 200 HTML but not parsed (no SEO row) | unknown | `UNKNOWN` |
| 7 | X-Robots-Tag `noindex`/`none` | non_indexable | `NOINDEX_HEADER` |
| 8 | meta robots `noindex`/`none` | non_indexable | `NOINDEX_META` |
| 9 | canonical present but unusable (several different canonicals, not http(s), unparseable) | indexable | `CANONICAL_INVALID` |
| 10 | valid canonical pointing to another URL | non_indexable | `CANONICALIZED` (details: canonical) |
| 11 | otherwise | indexable | `INDEXABLE` |

Notes: a failed fetch is never a confirmed answer (row 3 before 4/5). A robots-blocked page is never "inspected
indexable" (row 2). Redirect and non-200 are distinct (row 4 vs 5). Header and meta noindex are both read; when both
are present the reason is `NOINDEX_HEADER` and `details` lists both. An invalid canonical is ignored by search
engines, so the page stays indexable, with the reason saying why the canonical was not used. Non-HTML 200 responses
(PDF ...) only have header signals: rows 7 and 11 apply, `details.content_type` says so. `details` always carries the
evidence used (status, final URL, robots rule, meta robots, X-Robots-Tag, canonical).

**Where it runs:** once per page in `import_coverage`; the result is stored on the `pages` row. Inventory, the
explorer, compare, the executive/technical report data and the single-URL inspector read the stored result (the
inspector calls the same `evaluate`). No other module computes indexability.

## 3. Database changes

### 3.1 PostgreSQL: migration `029_spider_indexability.sql` (existing numbered-migration convention)

```sql
ALTER TABLE pages ADD COLUMN IF NOT EXISTS crawl_depth INT;
ALTER TABLE pages ADD COLUMN IF NOT EXISTS discovery_source TEXT;
ALTER TABLE pages ADD COLUMN IF NOT EXISTS indexability TEXT;          -- indexable | non_indexable | unknown
ALTER TABLE pages ADD COLUMN IF NOT EXISTS indexability_reason TEXT;
CREATE INDEX IF NOT EXISTS pages_run_indexability ON pages (run_id, indexability);
CREATE INDEX IF NOT EXISTS pages_run_depth ON pages (run_id, crawl_depth);
```

`indexability_details` goes in `facts.indexability` (evidence, not filtered). Additive and nullable: existing rows
keep NULL, which the API shows as "not recorded (check made before indexability was stored)", never as indexable.
Existing checks are not back-filled (their robots/header evidence was not imported, so a back-fill would guess).
Rollback: the columns and indexes can be dropped; no other table or code path depends on them for correctness.

### 3.2 SQLite (per-run working file; additive `ALTER TABLE ... ADD COLUMN`, existing convention)

`on_page_source_pages`: `crawl_depth INTEGER DEFAULT 0`, `discovery_source TEXT DEFAULT ''`,
`discovered_from TEXT DEFAULT ''`, plus index `(job_id, normalized_source_url)` for the depth update.
Old working files get the columns on open; their rows read as depth 0 / source ''.

## 4. API changes (all additive)

| Endpoint | Change |
|---|---|
| `PATCH /api/v2/sites/{id}` | accepts `spider` (bool) and `max_depth` (0..100) |
| `GET /api/v2/sites/{id}` | `settings.spider`, `settings.max_depth` returned (existing settings passthrough) |
| `POST /api/v2/sites/{id}/runs` | options `spider`, `max_depth` |
| run `progress` (SSE + `GET /runs/{id}`) | adds `urls_discovered`, `pages_fetched`, `pages_audited`, `pages_pending`, `pages_failed`, `current_depth`, `deepest_depth`, `spider`, `spider_fallback` |
| run `summary` | adds `spider: {enabled, max_depth, max_pages, links_seen, enqueued, rejected: {...}, pages_not_followed: {...}, inventory_rows, deepest_fetched, fallback}` |
| `GET /api/v2/sites/{id}/inventory` (+ `.csv`) | rows add `crawl_depth`, `discovery_source`, `indexable`, `indexability`, `indexability_reason`; filters `indexability=indexable|non_indexable|unknown`, `crawl_depth`, `discovery_source`. The old `indexable=yes|no` filter keeps working, now mapped to the unified field |
| compare (`/compare/pages`) | "indexability changed" uses the stored status |
| executive report data | indexable / non-indexable / unknown page counts by reason |

## 5. Frontend changes (existing screens only)

* **Settings → site crawl options**: "Follow internal links (spider)" toggle, "Deepest crawl depth", existing
  "Most pages in one check".
* **Live check screen**: URLs discovered, pages fetched, pages audited, pages pending, failed, current depth.
* **Pages explorer**: columns Crawl depth, Found via, Indexability (+ reason); filters Indexability
  (indexable / non-indexable / unknown), Crawl depth, Found via.

## 6. Files affected

| File | Change |
|---|---|
| `engine/qcv5/crawler/on_page_audit_engine.py` | spider selection, heap feeding, `_spider` rows in the writer transaction, depth/source columns, metrics |
| `qc6/workers/coverage.py` | configure spider on the engine, seed depth/source, progress fields, import depth/source/indexability, fix the `canonical_href` gate |
| `qc6/workers/runner.py` | home-page seed, no-sitemap fallback, spider options |
| `qc6/indexability.py` (new) | the shared evaluator |
| `qc6/db/migrations/029_spider_indexability.sql` (new) | columns + indexes |
| `qc6/api/app.py` | `SitePatch`, run options, inventory filters |
| `qc6/inventory.py`, `qc6/compare.py`, `qc6/report.py`, `qc6/inspector.py` | read / use the unified result |
| `web/src/views/Settings.tsx`, `Live.tsx`, `Pages.tsx`, `web/src/api.ts` | UI |
| `tests/test_spider.py`, `tests/test_indexability.py` (new) | tests |

## 7. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Crawl traps (calendars, faceted URLs) | depth limit, page limit, scope exclude patterns, dedup key; rejections counted and shown |
| Duplicate inventory rows on crash/resume | children written in the parent's transaction; `INSERT OR IGNORE`; key set rebuilt from all rows |
| Memory on big sites | key set + depth map bounded by `max_pages`; the earlier ~30 MB at 300K was an estimate and is **not** relied on: measured per 9.5 |
| Throughput loss | the producer drains the heap continuously (no level barrier); benchmark sitemap vs spider at 5K and 10K |
| Counter reconciliation drift | spider inserts counted in the same transaction as the writer mirror update |
| Changing sitemap-only results | spider off by default; with spider off the engine path is unchanged |
| Indexability differs from old "noindex only" numbers | intentional; documented; old checks show "not recorded" instead of a guess |

## 8. Test plan

Fixture sites served by a local aiohttp/http.server on 127.0.0.1 (no external network):

* Spider: home → 3 pages → further pages; link-only pages with no sitemap; sitemap + link to the same URL;
  `/a`, `/a?utm_source=x`, `/A#top` duplicates; external links not fetched; fragments; relative URLs; scope-excluded
  and robots-disallowed URLs never requested (asserted on the server's request log).
* Depth: home 0, direct 1, second level 2, beyond `max_depth` never fetched as a page (see 9.2), redirect does not add depth, resume keeps depth.
* Recovery: pause during discovery (`max_source_pages_this_run`/`request_stop`), resume, simulated crash (process
  stops before flush), no duplicate rows, finished pages not requested again (request log).
* Indexability: unit table for every precedence row and conflicting signals, plus an end-to-end crawl with each case.
* API/UI: settings round trip, inventory filters, e2e screen test extended.
* Regression: full suite (baseline 260). Benchmark: `scripts/bench_site.py` 5K and 10K, sitemap-only vs spider.

## 9. Design Review Decisions and Corrected Behaviour

Review of 12 Dec 2026: architecture approved; the five corrections and the additional requirements below are binding.

**Where the branch stands.** `feature/qc6-native-spider-phase1` already holds a first implementation of sections 2–8
(pushed, no PR, not merged; full suite 309 passed). It differs from this section on 9.1, 9.2, 9.3 (no database-level
uniqueness on the dedup key; URLs fed before their row is committed), 9.4 (fetched pages keep their first depth) and
9.5 (memory not measured per structure). No further application code changes until this revision is approved; the
corrections are then applied to that branch as separate commits, with the tests in 9.10.

### 9.1 Robots-blocked pages are not "non-indexable"; crawlability is separate

*Decision.* robots.txt stops crawling, not indexing (a disallowed URL can still be indexed from links). A
robots-blocked URL is **indexability `unknown`, reason `ROBOTS_BLOCKED`**. Crawlability becomes its own field.

*Implementation.*
* New stored field `crawlability` per page, one of:

  | `crawlability` | Meaning | Source (SQLite `on_page_source_pages`) |
  |---|---|---|
  | `crawled` | a request was sent and an HTTP answer was received | `crawl_state` COMPLETED, `initial_http_status` not null |
  | `robots_blocked` | disallowed by robots.txt; no request sent | `crawl_state` BLOCKED, `robots_status` DISALLOWED |
  | `fetch_failed` | request sent, no usable answer (timeout, DNS, TLS, connection, WAF challenge page, 429) | error_type set, or WAF state not in (NONE, ORIGIN_FORBIDDEN) |
  | `pending` | admitted, not fetched yet (pause, limit of this run) | `crawl_state` PENDING |

* `qc6/indexability.evaluate` returns `crawlability` alongside `status / reason / details`; precedence row 2 changes
  to `unknown / ROBOTS_BLOCKED` (`details.robots_rule` = the matching rule).
* Reports and the explorer show the two separately ("Blocked by robots.txt" under crawlability; indexability
  "Unknown: not inspected (robots.txt)").

*Test.* `test_indexability.py::test_robots_blocked_is_unknown_not_non_indexable` (unit: status `unknown`, reason
`ROBOTS_BLOCKED`, `indexable is None`, `crawlability == "robots_blocked"`); end-to-end: `/private/x` on the fixture site
has `indexability = unknown`, `crawlability = robots_blocked`, zero requests in the server log; inventory filter
`indexability=non_indexable` does not return it, `crawlability=robots_blocked` does.

### 9.2 No automatic spider activation

*Decision.* Spider mode runs only when configured (site setting `spider` or run option `spider: true`). With spider
off and no sitemap, the check does not crawl the home page.

*Implementation.*
* Remove `_spider_fallback` (`presets.spider_options`, `runner.check_seeds`, coverage progress, run event).
* Spider **off**, discovery finds no URL and none were supplied → the check fails before any page request with
  error code `NO_SEEDS` and the message "No pages found in the sitemap. Add the sitemap address, upload a URL list,
  or turn on *Follow internal links* (Settings → Discovery) to crawl from the home page." A run event `no_seeds`
  records the sitemap addresses tried.
* Spider **on**, no sitemap → the home page is seed 0 (explicit configuration; unchanged).
* The home page is added as a seed **only** when spider is on.

*Test.* `test_spider_config.py::test_spider_off_without_sitemap_fails_with_no_seeds` (fixture site without sitemap,
spider off: run `failed`, error code `NO_SEEDS`, **zero** page requests in the server log apart from robots.txt and
sitemap probes, `spider` absent from the summary); `::test_spider_on_without_sitemap_starts_from_home` (depth/source as
2.2). Existing `test_schedules.py` (unreadable sitemap fails and alerts) stays green.

### 9.3 Atomic URL admission

*Decision.* One authoritative admission step decides, for each candidate, "new row or not" and "within `max_pages` or
not"; the database enforces the same uniqueness; the counters come from the admission step and are reconciled with
SQLite.

*Implementation.*
* **Admission is a synchronous critical section.** All parse workers run on the engine's single asyncio event loop;
  `_admit(key, url, depth, parent, source) -> Optional[Admission]` contains **no `await`**, so no other worker can
  interleave inside it. In one step it: checks the key set, checks `admitted < max_pages`, reserves the key, increments
  `admitted`, assigns the next `source_page_id`. Everything that awaits (robots.txt lookup) happens **after**
  admission and only changes the row's state (PENDING vs BLOCKED), never the count. A robots-blocked URL therefore
  holds an inventory slot (it is a discovered URL and is reported).
* **Seeds count.** `admitted` starts from `SELECT COUNT(*) FROM on_page_source_pages WHERE job_id = ?` (authoritative,
  read on start and on every resume) — seeds plus everything admitted before a pause or crash.
* **Database uniqueness.** New SQLite column `dedup_key TEXT` (the `spider_key`: `qc6.url_lists.dedup_key` —
  tracking parameters dropped, parameters sorted, normalised) with `CREATE UNIQUE INDEX ... ON on_page_source_pages
  (job_id, dedup_key) WHERE dedup_key <> ''`. Seeds get their key at `initialize_inventory`. Inserts stay
  `INSERT OR IGNORE`; the writer reads `changes()` per row. An ignored insert (should never happen while the
  in-memory set is authoritative) releases the reservation, decrements `admitted`, increments metric
  `admission_conflicts`, and the URL is **not** fed.
* **Feed after commit.** Admitted rows travel in the parent's write packet (same transaction as the parent, as
  before). A discovered URL is put on the fetch heap **only after the writer has committed its row** (the writer loop
  hands the committed items back to the producer), so a fetch can never target a row that does not exist and a crash
  can never lose a URL that was already being fetched.
* **Counters.** The writer-owned mirror adds inserted rows to `total` and to PENDING / BLOCKED in the same transaction
  (existing reconciliation then checks mirror == `COUNT(*)`); `spider_summary()` reports `admitted`, `limit`
  rejections and `admission_conflicts`.

*Test.* `test_spider_admission.py`:
* `::test_concurrent_discovery_never_exceeds_max_pages` — fixture site of 60 pages each linking to 150 URLs drawn from
  a shared pool of 2,000 (heavy overlap, random 0–30 ms page delays), `source_concurrency=8`, parse concurrency > 1,
  `max_pages` = 137; repeated 5 times: inventory rows **exactly 137**, all `dedup_key` unique, `admitted` == rows ==
  reconciliation `total`, no URL requested as a page twice (server log), `admission_conflicts == 0`.
* `::test_unique_index_rejects_duplicate_dedup_key` — writer receives two packets with the same key (forced): one row,
  counter decremented, conflict counted, second URL not fed.
* `::test_variants_share_one_slot` — `/a`, `/a?utm_source=x`, `/a#top`, `/a?b=2&a=1` vs `/a?a=1&b=2`: one row each
  group.

### 9.4 Always keep the minimum known crawl depth

*Decision.* `crawl_depth` is the length of the shortest followable-link path from any seed, whatever the page's
crawl state. A shorter path found after the page was fetched lowers the stored depth without refetching.

*Implementation.*
* **Online.** When a known key is found at a smaller depth: memory and SQLite are lowered for **any** state
  (`UPDATE ... SET crawl_depth = ? WHERE job_id = ? AND dedup_key = ? AND crawl_depth > ?`, in the next writer
  transaction). Queued pages are re-ordered in the heap (as today).
* **Re-expansion without refetch.** If the lowered page was already fetched, its outgoing links are read from the
  persisted link records of that page (`on_page_link_relationships`: every link of every fetched page is already
  stored, followed or not) and offered to `_admit` at `new_depth + 1`. Children previously rejected for `depth` can
  now be admitted; children already known are lowered recursively (bounded by the key set). No page is requested again.
* **Final pass.** After the last page, one BFS over the persisted followable edges (anchor/area, internal, not
  nofollow, page not nofollow) from all seeds recomputes every depth; rows that differ are updated in one transaction
  and counted (`depth_corrections`). If this pass makes a not-yet-admitted URL eligible (rare), it is admitted and the
  producer runs once more until no change (fixpoint; bounded by `max_pages`).
* Crawl depth stays separate from click depth (`facts.depth`, "Clicks from home", computed from the link graph after
  the crawl, from the home page only).

*Test.* `test_spider.py::test_shorter_path_after_fetch_lowers_depth_without_refetch` — fixture where `/deep-first`
is reached at depth 3 through a fast chain, fetched, and then found at depth 1 through a slow page: stored depth 1,
server log shows `/deep-first` requested once; its child previously rejected at `max_depth=3` is admitted and fetched;
`::test_final_depth_pass_matches_bfs` — compares every stored depth with an independent BFS over the fixture's link
graph.

### 9.5 Measured memory, not estimated

*Decision.* No reliance on the 30 MB estimate. Benchmarks record peak RSS and the spider structures' own memory.

*Implementation.*
* `scripts/bench_spider.py` records: process peak RSS (`ru_maxrss`), engine `rss_peak_mb`, and — new —
  `spider_memory`: `tracemalloc` peak/current for the spider structures (key dict, heap, unfetched map, depth
  fixes), bytes per admitted URL.
* New `scripts/bench_admission.py` (no network): admits 50K / 100K / 300K synthetic URLs (realistic lengths, 40%
  duplicates, 3 tracking-parameter variants) through `_admit` + the writer path into a real SQLite file; records RSS
  before/after, `tracemalloc` peak of the structures, bytes/URL, SQLite file size, admission throughput (URLs/s) and
  writer latency.
* If measured bytes/URL × `max_pages` exceeds 256 MB, the key dict is replaced by a compact form (64-bit hash of the
  key → depth in an `array`, collisions confirmed against SQLite by `dedup_key` lookup); decided on the numbers, not
  in advance.

*Test.* Not a pass/fail unit test: results recorded in 9.11 and `IMPLEMENTATION_STATUS.md`; a guard test
`test_spider_admission.py::test_memory_per_url_bounded` admits 20K synthetic URLs and asserts the structures stay
under 1 KB/URL (catches accidental per-URL object bloat).

### 9.6 Indexability by response class

Precedence (first match wins; supersedes 2.4):

| # | Condition | `crawlability` | Indexability | Reason |
|---|---|---|---|---|
| 1 | not fetched yet | `pending` | unknown | `UNKNOWN` |
| 2 | disallowed by robots.txt | `robots_blocked` | **unknown** | `ROBOTS_BLOCKED` |
| 3 | no answer: timeout, DNS, TLS, connection reset, WAF/challenge page, **429** | `fetch_failed` | unknown | `CRAWL_FAILED` |
| 4 | **3xx**: the requested URL redirected (any hop, including loops and too many hops) | `crawled` | non_indexable | `REDIRECT` (details: chain, final URL, final status, loop) |
| 5 | **4xx** except 429 (incl. 401/403 from the origin, 404, 410) | `crawled` | non_indexable | `NON_200_STATUS` |
| 6 | **5xx** after the engine's retries | `crawled` | non_indexable | `NON_200_STATUS` (details: `transient: true` for 500/502/503/504) |
| 7 | **2xx other than 200** (204, 206 …) | `crawled` | non_indexable | `NON_200_STATUS` |
| 8 | 200 HTML not parsed | `crawled` | unknown | `UNKNOWN` |
| 9 | 200 + X-Robots-Tag noindex/none | `crawled` | non_indexable | `NOINDEX_HEADER` |
| 10 | 200 + meta robots noindex/none | `crawled` | non_indexable | `NOINDEX_META` |
| 11 | 200 + canonical unusable | `crawled` | indexable | `CANONICAL_INVALID` |
| 12 | 200 + valid canonical to another URL | `crawled` | non_indexable | `CANONICALIZED` |
| 13 | 200 otherwise (non-HTML: header signals only) | `crawled` | indexable | `INDEXABLE` |

A 3xx/4xx/5xx is a confirmed answer from the server and is reported as such; a missing answer (row 3) never is.

### 9.7 Requested URL, redirect chain, final URL, discovery source, parent

* SQLite already keeps per inventory row: `source_page_url` (requested), `redirect_chain` (JSON hops: URL + status),
  `redirect_count`, `initial_http_status`, `final_url`, `http_status` (final). Unchanged.
* PostgreSQL `pages`: `url` (requested), `final_url`, `http_status` (final) exist. **Added**: `facts.requested_status`
  (first answer), `facts.redirect_chain` (≤ 10 hops kept, `facts.redirect_hops` = full count), and a column
  `discovered_from` (parent URL; '' for seeds) next to `discovery_source`.
* Crawl depth (`crawl_depth`) and click depth (`facts.depth`) remain two fields and two explorer columns.

### 9.8 Consistent accounting

Every inventory row is in exactly one crawl state; the figures shown everywhere derive from the same SQL:

| Figure | Definition |
|---|---|
| `urls_discovered` | inventory rows (seeds + admitted links, robots-blocked included) |
| `pages_pending` | `crawlability = pending` |
| `pages_blocked` | `robots_blocked` |
| `pages_fetched` | requests sent = `crawled` + `fetch_failed` |
| `pages_failed` | `fetch_failed` (no usable answer) |
| `pages_http_error` | `crawled` with status ≥ 400 |
| `pages_audited` | 200 HTML pages parsed (SEO row exists) |

Invariant checked at every reconciliation and at the end of the run (`stats["accounting_ok"]`):
`urls_discovered = pages_pending + pages_blocked + pages_fetched`; and for spider runs
`admitted_links = urls_discovered − seeds`. The progress tiles, run summary, report and inventory counts use these
definitions (today's "failed" mixes no-answer and 4xx/5xx; it is split into Failed and HTTP errors).

### 9.9 Migration number

Verified on `origin/main` (3fea2c3, 12 Dec 2026): the latest migration is `028_app_config.sql`; the Phase 1 migration is
`029_spider_indexability.sql`. The branch's 029 has never been merged or applied outside throwaway test databases, so
it is revised in place (no 030). Re-verified against `origin/main` immediately before the PR is opened.

### 9.10 Test matrix

| Area | Test (file::name) | Asserts |
|---|---|---|
| Spider | `test_spider.py` existing 12 (link-only pages audited, relative URLs, redirect depth, duplicates/external/fragments/schemes/files, scope + robots never requested, depth 0, page limit, sitemap+link once, spider off unchanged, pause/resume, crash) | as today |
| 9.1 | `test_indexability.py::test_robots_blocked_is_unknown_not_non_indexable` + updated precedence table | unknown / ROBOTS_BLOCKED / robots_blocked; filters |
| 9.2 | `test_spider_config.py::test_spider_off_without_sitemap_fails_with_no_seeds`, `::test_spider_on_without_sitemap_starts_from_home`; `test_schedules.py` | no silent spider; NO_SEEDS; zero page requests |
| 9.3 | `test_spider_admission.py::test_concurrent_discovery_never_exceeds_max_pages` (×5), `::test_unique_index_rejects_duplicate_dedup_key`, `::test_variants_share_one_slot` | exact limit, unique keys, counters == COUNT(*) |
| 9.4 | `test_spider.py::test_shorter_path_after_fetch_lowers_depth_without_refetch`, `::test_final_depth_pass_matches_bfs` | min depth, one request, re-expansion |
| 9.5 | `test_spider_admission.py::test_memory_per_url_bounded`; benchmarks | < 1 KB/URL; recorded numbers |
| 9.6 | `test_indexability.py` precedence table: one case per row incl. 204, 401, 403, 410, 429, 500, 503, loop, too many hops, non-HTML | status / reason / crawlability |
| 9.7 | `test_indexability.py` end-to-end: `/moved` keeps requested URL, `facts.redirect_chain`, `final_url`; `discovered_from` = parent | stored fields |
| 9.8 | `test_spider.py::test_accounting_invariant` (with blocked, failed, 404, pending after a page-limited pause) | invariant; same numbers in progress, summary, inventory |
| Recovery (real SQLite) | `test_spider_recovery.py::test_sigkill_mid_crawl_then_resume` — engine in a **subprocess** on a real SQLite file, `SIGKILL` after N committed pages, then a **new engine instance** opens the same file and resumes | no duplicate rows (by dedup key), no finished page requested again, depths kept, admitted count read from COUNT(*), invariant holds |
| | `::test_pause_resume_from_persisted_inventory` — pause, close engine, reopen file in a new instance | PENDING rows resumed with depth + source + parent |
| | `::test_crash_between_admission_and_commit` — kill inside the writer before commit | parent PENDING, children absent, re-discovered once |
| API | `test_indexability.py::test_spider_config_api` (+ `crawlability` filter, `NO_SEEDS` error shape) | contract 9.12 |
| Migration | `test_migrations.py::test_029_on_populated_db` — apply on a DB with pages from before, rollback SQL, re-apply | NULLs read as not recorded; idempotent |
| Regression | full suite (baseline 260; 309 on the branch today) | all pass, no test weakened |

### 9.11 Performance measurement plan

Stand-in site `scripts/bench_site.py` (127.0.0.1; 5,000 / 10,000 sitemap pages + 200 link-only `/c/` pages, 100
`/old/` 301s, 50 `/gone/` 404s), site defaults (Standard 12 req/s, default concurrency; **nothing raised**), each mode in
its own process, same machine, nothing else running:

| Metric | Source |
|---|---|
| duration end to end; crawl seconds | wall clock; engine `elapsed_sec` |
| discovery throughput (URLs admitted / s), admission rejections by reason | `spider_summary` |
| achieved req/s vs target | engine `achieved_primary_rps` |
| discovered vs fetched vs audited | 9.8 figures |
| duplicate overhead | `duplicate / links_seen`; extra requests vs sitemap-only (`http_requests` delta) |
| peak memory | `ru_maxrss`, engine `rss_peak_mb`, `spider_memory` (tracemalloc) |
| SQLite write latency | `db_flush_avg_ms`, `db_flush_p95_ms`, rows written |
| PostgreSQL write latency | `pages_and_problems`, `fixes` step seconds; rows / s |
| queue latency | new: time from admission commit to fetch start (p50/p95), plus queue peaks |
| admission at scale | `bench_admission.py` 50K / 100K / 300K |

Runs: 5K sitemap-only, 5K spider, 10K sitemap-only, 10K spider, admission 50K/100K/300K. Results go into
`IMPLEMENTATION_STATUS.md` with the commit they were measured on.

*Baseline already measured on the pre-review branch (commit deaeea3), 5K sitemap-only:* 533.9 s end to end, crawl
496.3 s, 11.99 req/s achieved of 12, 7,752 requests, 5,000 discovered / fetched / audited, SQLite flush 25.8 ms avg /
48.9 ms p95 (270,923 rows), PostgreSQL pages import 2.67 s, engine RSS peak 286 MB, process peak RSS 559 MB.

*5K spider, same commit:* 535.1 s end to end, crawl 496.3 s, 11.99 req/s, **7,752 requests (same as sitemap-only)**,
5,351 pages audited (5,000 sitemap + home + 350 link-only: 200 `/c/` pages, 100 `/old/` 301s, 50 `/gone/` 404s),
depth 0: 5,001, depth 1: 350; links seen 214,200, duplicates 198,550 (92.7%, rejected in memory, no request);
SQLite flush 26.3 ms avg / 49.3 ms p95 (276,173 rows); PostgreSQL pages import 2.75 s; engine RSS peak 289 MB (+2.6 MB),
process peak RSS 571 MB (+11.5 MB). No extra requests because the link-only URLs were already status-checked in
sitemap-only mode; spider mode now audits them instead (the page fetch seeds the link check). Both runs are repeated
after the corrections, with the per-structure memory figures of 9.5.

### 9.12 API contract changes (revised; all additive except the removed fallback field)

| Endpoint | Change |
|---|---|
| `PATCH /api/v2/sites/{id}`, `GET /api/v2/sites/{id}` | `settings.spider` (bool, default false), `settings.max_depth` (0..100, default 10), existing `max_pages` |
| `POST /api/v2/sites/{id}/runs` | options `spider`, `max_depth` (400 on wrong type / range) |
| run failure | `error_code: "NO_SEEDS"` with the message in 9.2 (spider off, nothing found) |
| run `progress` | `urls_discovered`, `pages_pending`, `pages_blocked`, `pages_fetched`, `pages_failed`, `pages_http_error`, `pages_audited`, `current_depth`, `deepest_depth`, `spider`. **Removed:** `spider_fallback` |
| run `summary.spider` | `enabled, max_depth, max_pages, links_seen, admitted, rejected{external, nofollow, not_a_page, duplicate, scope, depth, limit}, robots_blocked, admission_conflicts, depth_corrections, deepest_fetched`. **Removed:** `fallback` |
| inventory rows (+ CSV) | `crawlability`, `discovered_from`, `redirect_hops` added to the existing `crawl_depth`, `discovery_source`, `indexable`, `indexability`, `indexability_reason` |
| inventory filters | `crawlability=crawled|robots_blocked|fetch_failed|pending` added; `indexability=non_indexable` no longer returns robots-blocked pages |
| compare | indexability change kind also reports crawlability changes |

### 9.13 Database migration plan (029, revised)

PostgreSQL `029_spider_indexability.sql` (additive, nullable, idempotent; rollback SQL in the header):
`pages.crawl_depth INT`, `discovery_source TEXT`, `discovered_from TEXT`, `indexability TEXT`,
`indexability_reason TEXT`, `crawlability TEXT`; indexes `(run_id, indexability)`, `(run_id, crawl_depth)`,
`(run_id, crawlability)`. Requested status and redirect chain go into `facts` (evidence, not filtered). Old rows stay
NULL → "not recorded"; no back-fill. Tested on a populated database (apply → rollback → re-apply twice).

SQLite working file (existing `ALTER TABLE ADD COLUMN` convention, applied on open): `crawl_depth`,
`discovery_source`, `discovered_from` (as on the branch) plus `dedup_key TEXT DEFAULT ''` and the partial unique index
`(job_id, dedup_key) WHERE dedup_key <> ''`. Old working files: `dedup_key` back-filled on open for their rows
before the index is created (one `UPDATE` per row through `dedup_key()`; duplicates found are logged and left with
'' so the index can be created).

### 9.14 Revised architecture summary

1. **Seeds**: sitemap / supplied URLs at depth 0; the home page at depth 0 **only when spider is on**. Spider off and
   nothing found → `NO_SEEDS` failure, no crawl.
2. **Discovery** (parse worker, existing engine): candidate filters as 2.1 → **`_admit`** (synchronous: dedup key,
   page limit, reservation, counters) → robots.txt check (state only) → row in the parent's write packet.
3. **Persistence**: single writer, one transaction per flush: parent update + `INSERT OR IGNORE` children (unique
   `dedup_key`) + depth lowering + counter mirror; committed children are handed back to the producer.
4. **Feeding**: min-heap by depth, fed only with committed rows; finished pages are never requested again.
5. **Depth**: minimum known depth always kept (online lowering, re-expansion from stored links, final BFS pass).
6. **Indexability**: `qc6/indexability.evaluate` → `crawlability` + `indexability` + reason + details, once per page
   at import; robots-blocked = unknown; every consumer reads the stored result.
7. **Accounting**: one SQL definition (9.8) for progress, summary, report and inventory, with an invariant check.

Unchanged: FastAPI, PostgreSQL, SQLite WAL per crawl, V5 engine, workers, async HTTP, URL normalisation, SSRF /
DNS-rebinding guard, robots.txt and Crawl-delay, per-host rate limits, pause / resume / crash recovery, React/Vite
frontend; no Redis / Celery; no scoring or issue-identity change; no Phase 2 rule mapping.

### 9.15 Exact files to modify (after approval)

| File | Change for the corrections |
|---|---|
| `engine/qcv5/crawler/on_page_audit_engine.py` | `_admit` critical section; `dedup_key` column + unique index + back-fill; writer `changes()` handling and hand-back of committed children; depth lowering for every state; re-expansion from `on_page_link_relationships`; final BFS pass; accounting invariant; spider memory metrics; queue-latency metric |
| `qc6/indexability.py` | `crawlability`; row 2 → unknown; 9.6 table (429, 2xx≠200, 5xx transient, loops) |
| `qc6/presets.py`, `qc6/workers/runner.py` | remove fallback; `NO_SEEDS` failure; home seed only with spider on |
| `qc6/workers/coverage.py` | pass `dedup_key` for seeds; 9.8 figures; import `crawlability`, `discovered_from`, `facts.redirect_chain`, `facts.requested_status` |
| `qc6/db/migrations/029_spider_indexability.sql` | add `crawlability`, `discovered_from` + index |
| `qc6/api/app.py`, `qc6/inventory.py`, `qc6/compare.py`, `qc6/report.py`, `qc6/inspector.py`, `qc6/crawl_file.py` | new fields / filter, `NO_SEEDS` shape, removed fallback fields |
| `web/src/api.ts`, `web/src/views/Live.tsx`, `web/src/views/Pages.tsx` (+ `web/dist`) | Blocked and HTTP-error tiles; Crawlability column + filter; robots-blocked shown as unknown; remove fallback note; `NO_SEEDS` message |
| `scripts/bench_spider.py`, `scripts/bench_admission.py` (new) | memory + queue latency + admission at scale |
| `tests/test_spider.py`, `tests/test_indexability.py`, `tests/spider_site.py` | updated / added cases (9.10) |
| `tests/test_spider_admission.py`, `tests/test_spider_recovery.py`, `tests/test_spider_config.py` (new) | 9.2, 9.3, 9.5, recovery |
| `docs/implementation/*.md` | results and status |

### 9.16 Remaining risks

| Risk | Mitigation |
|---|---|
| Final BFS pass cost on very large sites (edges ≫ pages) | streamed from SQLite with an index on the relationship source; measured in the 10K run and the admission benchmark; skipped when no depth was lowered and nothing was rejected for depth |
| Re-expansion admits pages late, after the heap drained | fixpoint loop bounded by `max_pages`; counted in `depth_corrections` |
| Back-filling `dedup_key` on old working files finds historic duplicates | logged, left without a key; never blocks resume |
| 5xx as non-indexable can flip between checks on a flaky server | `details.transient` and the compare view show it; Phase 3 decides fix verification on failed pages |
| robots-blocked pages now raise the "unknown" count in reports | intended; reports state the reason, crawlability shown separately |
| Memory above budget at 300K | decided on the measured numbers (9.5), compact key form ready |
| Single-loop admission assumption | asserted by a test that runs parse workers concurrently; any future move of parsing to threads must keep `_admit` on the loop (comment + test) |
| Benchmarks on a stand-in site, not production CDN latency | stated with every result; production timing unchanged in rate (same limits) |

### 9.17 As built: deviations from 9.1–9.16

The corrections were implemented as approved, with these differences (all deliberate, all tested):

| Section | Approved text | As built | Why |
|---|---|---|---|
| 9.4 | Online re-expansion: when a fetched page is lowered, read its stored links and offer them to `_admit` at the new depth, then a final BFS pass | Lowering is online (memory + SQLite, any state). Re-expansion runs **inside the final pass**: `_spider_final_pass` flushes the writer, runs one BFS over the persisted followable edges (`on_page_link_relationships`, same link rules as live admission via `_spider_link_target`), lowers every stored depth that differs and admits URLs that became reachable within `max_depth`; the producer crawls them and the pass repeats until it admits nothing. It runs only when a fetched page was lowered or the run resumed an earlier crawl | One BFS gives the exact minimum for every row at once and reads only committed links; a per-page online read would race the writer and repeat work. No page is requested again either way |
| 9.4 | `depth_corrections` = rows changed by the final pass | `depth_corrections` = every time a **fetched** page's stored depth was lowered (online or in the pass); `admitted_by_depth_pass` counts pages admitted by the pass | Counts the case the review asked about (shorter path found after fetch) directly |
| 9.4 test | the deeper child is "admitted and fetched" with one request | The child gets its usual link-status check while it is beyond `max_depth` (existing behaviour for links not followed) and one page fetch after the pass admits it: at most two requests, one audited row | Link status checks of unfollowed links are an existing feature, kept |
| 9.2 | error code `NO_SEEDS` | No `error_code` column exists on `runs`; the code is stored as `runs.summary.error_code = "NO_SEEDS"` and `runs.error` starts with `NO_SEEDS:` followed by the message; run event `no_seeds` lists the sitemap addresses tried | No schema change for one field; additive for API clients |
| 9.5 | `bench_admission.py` with 40% duplicates and tracking variants | The benchmark admits unique realistic URLs (duplicates are rejected before any allocation, so they do not add memory); duplicate handling is covered by `test_spider_admission.py` and measured in the 5K spider run (92.7% of links are duplicates) | Measures the worst case for memory |
| 9.5 | compact key form if bytes/URL × max_pages > 256 MB | Not built: measured 368–407 bytes/URL → 110 MB at 300K (below the threshold) | Decided on the numbers |
| 9.8 | accounting invariant | `crawl_figures()` classifies every inventory row once with `CRAWLABILITY_SQL` (pending / robots_blocked / fetch_failed / crawled); live progress, final progress and the engine stats read the same function. A redirect loop (error `Redirect Loop` after a 3xx) is `crawled` / `REDIRECT` | One definition everywhere |

Test names as built: `test_spider.py::test_shorter_path_found_after_fetch_lowers_depth_without_refetch`,
`::test_final_depths_match_independent_bfs`, `::test_accounting_blocked_failed_and_pending`;
`test_spider_admission.py` (5 repetitions of concurrent discovery with random delays at `max_pages=137`, unique index,
URL variants, memory guard); `test_spider_recovery.py` (SIGKILL of a worker process mid-crawl and resume on the same
SQLite file, with and without a page limit; repeated pauses keep the page limit); `test_spider_config.py` (`NO_SEEDS`
with zero page requests; spider on without sitemap starts from home).

### 9.18 Final validation results

Full suite on a fresh database: **347 passed, 0 failed, 0 skipped (11 min 54 s)** at commit `488c3e3`. Benchmarks
(5K and 10K, sitemap-only and spider) and admission memory (50K / 100K / 300K) are recorded with commands in
`IMPLEMENTATION_STATUS.md` (Phase 1). Summary:

| Measure | 5K sitemap | 5K spider | 10K sitemap | 10K spider |
|---|---|---|---|---|
| End to end (s) | 534.5 | 536.1 | 975.0 | 977.1 |
| Crawl (s) | 496.3 | 496.4 | 913.0 | 913.1 |
| Achieved req/s | 11.99 | 11.99 | 12.0 | 11.99 |
| HTTP requests | 7752 | 7752 | 12752 | 12752 |
| URLs discovered | 5000 | 5351 | 10000 | 10351 |
| Pages admitted by links | 0 | 350 | 0 | 350 |
| Pages fetched | 5000 | 5351 | 10000 | 10351 |
| Pages audited | 5000 | 5301 | 10000 | 10301 |
| Links seen / duplicates | n/a | 214,200 / 198,550 | n/a | 424,200 / 393,550 |
| Robots-blocked | 0 | 0 | 0 | 0 |
| HTTP errors | 0 | 50 | 0 | 50 |
| SQLite flush avg / p95 (ms) | 26.36 / 52.76 | 28.47 / 53.4 | 33.13 / 59.15 | 33.28 / 55.92 |
| PostgreSQL import (s) | 2.97 | 2.93 | 5.81 | 6.01 |
| Engine RSS peak (MB) | 284.4 | 289.0 | 312.3 | 317.5 |
| Process peak RSS (MB) | 547.5 | 516.9 | 711.2 | 710.8 |
| Spider structures (bytes / per URL) | n/a | 2,127,230 / 397.5 | n/a | 3,664,750 / 354.0 |
| Spider queue wait p50 / p95 (s) | n/a | 466 / 471 | n/a | 882 / 888 |
| Depth corrections | n/a | 0 | n/a | 0 |

Spider structures: 368–407 bytes per URL (110 MB at 300K URLs), below the 256 MB threshold of 9.5. Defects found in
validation and fixed: depth-fix UPDATE now uses `idx_opsp_dedup`; stale Settings help text; final progress
`spider` flag; benchmark temp-file cleanup.
