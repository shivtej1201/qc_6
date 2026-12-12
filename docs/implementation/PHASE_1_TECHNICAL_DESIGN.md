# Phase 1 technical design: native spider, crawl depth, unified indexability

Status: design (written before any application code changed). Branch: `feature/qc6-native-spider-phase1`.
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
memory and with `UPDATE ... WHERE crawl_depth > ?` in the next transaction). A page already fetched keeps the depth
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
  With spider off and nothing found, the run falls back to spider mode from the home page (bounded by the site's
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
| 2 | disallowed by robots.txt (no request sent) | non_indexable | `ROBOTS_BLOCKED` |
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
| Memory on big sites | key set + depth map bounded by `max_pages` (~100 bytes/URL: ~30 MB at 300K); heap holds only pending discovered items |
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
