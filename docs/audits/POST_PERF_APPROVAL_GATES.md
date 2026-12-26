# Post-PERF approval gates: proposals, not implemented

Baseline: main `bb4a2b7`. Evidence: the integration branch `integration/perf-fu-validation` (`2b1f664`, PRs #116–#127
combined, not a PR) and the runs in [POST_PERF_INTEGRATION_VALIDATION.md](POST_PERF_INTEGRATION_VALIDATION.md).
Nothing below is implemented. Each item needs the owner's explicit approval, then its own branch and PR.

| # | Gate | Recommendation | Risk if left as is |
|---|---|---|---|
| 1 | B8: the 20,000-row cap per fix | **Approve option A** (de-duplicate, then a deterministic choice, counting pages) | P1 correctness: which example pages are stored depends on crawl order; duplicates use up the cap |
| 2 | FU-06: request rate to other hosts | Approve the design in `PERF_FU06_RATE_POLICY_PROPOSAL.md` ([#127](https://github.com/shivtej1201/qc_6/pull/127)), defaults unchanged for the site itself | P1 politeness: no requests-per-second limit for other hosts |
| 3 | Replace openpyxl with XlsxWriter in the audit workbook | **Not yet**: only after Microsoft Excel testing (gate H2) | none for correctness; ≈ 2.1× writer speed left on the table |
| 4 | Crawl-file index for the found-on query | **Do not approve**: measured, no gain (below) | none |
| 5 | Same-site parallel crawling / worker-count defaults | **Do not approve now** (`PERF_FU05_SAME_SITE_SCALING.md`, [#127](https://github.com/shivtej1201/qc_6/pull/127)) | none: one site is limited by its request rate, not by CPU |
| 6 | Streaming findings import | Approve a **measured prototype** on its own branch (stage 1 below) | P1 for 250K+ pages: memory grows ≈ 37 KB a page |
| 7 | Scoring or rule semantics | No change proposed | — |

---

## 1. B8 — the 20,000-row cap stores a crawl-order-dependent subset

**Problem.** `qc6/workers/analysis.py` `apply()`: for each fix, `g["rows"][:MAX_PAGES_PER_FIX]` (20,000, env
`QC6_MAX_PAGES_PER_FIX`) is cut from the rows **in the order the pages finished crawling**, and **before** duplicates
are removed by `ON CONFLICT (run_id, fix_id, page_url, subject) DO NOTHING`.

**Evidence** (100K typical, `perf1_L100k`, main):

| Fix | Pages found | Rows stored | Distinct pages stored |
|---|---|---|---|
| 10 site-wide rules (IMAGE_NOT_RESPONSIVE, H2_MISSING, PAGE_NOT_HTTPS, SECURITY_*, OPEN_GRAPH_INCOMPLETE, SCHEMA_MISSING, LINK_TO_LOCALHOST) | 100,000 each | 20,000 | 20,000 |
| NEAR_DUPLICATE | 97,764 | 20,000 | 20,000 |
| **ENV_URL_DEV** | 100,000 | **6,667** | **6,667** (each page gave 3 identical rows: 13,333 of the 20,000 slots went to duplicates) |

- The full findings digest differs between two runs of the same 50K or 100K dataset **on main** (B8 in the PERF docs);
  every fix's count, and every finding of the fixes that are not capped, are equal across runs (corrected digest:
  50K `dca611b4`, 100K `d1fe05df` in every run on main and FU-04; the integration branch is in the validation report).
- Not affected: `fixes.pages_affected`, `fix_counts.pages_found/pages_counted` (computed from every page before the cut),
  the score (`qc6/domain/score.py` reads `pages_affected`), fix status (a capped fix still has findings).
- Affected: which pages are listed in the workbook's page rows, the CSV/ZIP, ticket example lists and per-ticket
  "pages" counts that count stored findings (`internal_tickets._details`), and verification that looks at the pages a
  fix was last found on (only stored ones are known). The UI and reports already say when a fix is capped
  (`fix_counts.examples_stored < pages_found`).

**Options.**

| | Change | Order-independent | Rows at 100K (today 628,625) | Behaviour change |
|---|---|---|---|---|
| **A (recommended)** | per fix: de-duplicate rows on `(page_url, subject)`, sort by `(page_url, subject)`, keep the first 20,000 **distinct pages' rows** | yes | ≈ 641,958 (ENV_URL_DEV 6,667 → 20,000) | different example pages are listed for capped fixes; ENV_URL_DEV lists 3× more; nothing else |
| B | store every row (no cap) | yes | ≈ 1.77 M (+1.15 M; findings ≈ 289 MB → ≈ 0.8 GB) | reports list every page; workbook / export larger; import memory higher (conflicts with gate 6) |
| C | keep a seeded hash sample (`ORDER BY hash(page_url)`) | yes | as A | examples spread over the site instead of alphabetical |
| D | database-side: COPY everything into a staging table, keep top-N per fix with a window function | yes | as A | as A; more database work per check |

A keeps the bound, the schema and the score; it only makes the choice deterministic and stops duplicates using the cap.
Ordering by `page_url` makes the examples alphabetical; C avoids that bias if preferred.

**Compatibility.** No migration. Old checks keep their stored rows. A check after the change may list different example
pages for capped fixes than the check before it: comparisons of "pages listed" between an old and a new check can show
churn once, which history views must not read as new/removed pages (they compare fixes and counts, not listed examples —
to be confirmed in the PR with a test).

**Rollback.** One constant/env switch (`QC6_FINDINGS_CAP_MODE=legacy`) restoring today's slice for one release.

**Tests needed.** A group of > 20,000 rows with duplicates, fed in 3 different orders → identical stored rows; counts
(`pages_found`, `pages_counted`, `examples_stored`) unchanged; a 50K run repeated twice (and once with a shuffled crawl
order) gives the **full** findings digest equal; score digest unchanged against main.

## 2. FU-06 — requests per second to other hosts

The full design is `PERF_FU06_RATE_POLICY_PROPOSAL.md` ([#127](https://github.com/shivtej1201/qc_6/pull/127)): per-host token bucket
for every host (the site's own budget unchanged), a global cap, robots `Crawl-delay` where the engine already reads it,
429/503 with `Retry-After` honoured (capped), cooldowns kept, user override within bounds, deterministic tests with a
fake clock. Measured today (this validation, scenario d): 429 + `Retry-After: 2` and 503 + `Retry-After: 2` behave the
same on main, FU-02 and the integration branch (both end as Working after 4 requests; nothing classed as broken).
**Default request rate and retry counts are not changed by any open PR.**

## 3. XlsxWriter for the audit workbook

openpyxl takes ≈ 58 % of the full workbook's CPU (PERF-FU-07); a measurement showed XlsxWriter ≈ 2.1× faster. The
single-sheet export and the SEO workbook already use XlsxWriter (`constant_memory`, `strings_to_formulas=False`).
Before a PR: cell-by-cell equivalence (values, types, styles, widths, filters, freeze panes, hyperlinks), continuation
sheets, Microsoft Excel on Windows and macOS (not done: no Excel here), memory and time at 50K mixed. Rollback: keep the
openpyxl writer behind a setting for one release. **Wait for H2 (Excel) first.** Compression stays off by default.

## 4. Crawl-file index for the found-on query — measured, not recommended

Copy of the 10K mixed crawl file (1,146,182 link rows, 709 MB), the `_found_on` aggregation exactly as
`qc6/workbook.py` runs it:

| | Query | Index build | File |
|---|---|---|---|
| Today | 4.7 s / 6.2 s (cold / warm) | — | 709 MB |
| + `(job_id, normalized_found_url, id)` on links and images | 4.9 s / 5.1 s | 1.4 s | 763 MB (+7.6 %) |

Results identical. The plan already uses the engine's `idx_oplr_dest (job_id, normalized_found_url)` (SQLite indexes
carry the rowid); the time is the GROUP BY / COUNT(DISTINCT) temp B-trees, which an index does not remove. No gain, a
schema change to the engine's crawl file and 7.6 % more disk: **close this gate without a change.**

## 5. Same-site parallel crawling / worker counts

#121 runs checks of **different** sites at the same time; one site never gets two checks (`CLAIM_SQL` + per-site
advisory lock). Re-measured on the integration branch (4 sites × 2,500 pages): 1 / 2 / 4 workers → 248.4 / 122.4 / 61.1 s,
while **each check took ≈ 57–65 s with any number of workers** — more processes do not make one site faster. A single site is bound by its request rate
(12 req/s default floor) — at 10K mixed the crawl ran at 18.8 pages/s with the benchmark's 200 req/s cap and one core.
A second process for one site would need a shared rate limiter and shared crawl-file writes; it cannot be faster than
the rate limit. **No change; defaults stay 1 worker process.**

## 6. Streaming findings import

Where the import's memory goes after FU-04 (10K mixed, tracemalloc shares; 100K RSS): the findings list (`Item` +
evidence dicts, ≈ 0.2 GB at 100K typical, **estimate**), the `pages` dicts, and the crawl's own state held through the
import (≈ 1.7 GB of the 3.7 GB peak at 100K is the crawl's maximum). Per page ≈ 37 KB at 100K (measured).

Proposal in two stages, each its own PR with 10K/50K/100K measurements and full digest equality:

1. **Findings written per block** (no schema change): `apply()` keeps the per-fix groups but holds only
   `(fix_key, page_url, subject, evidence, source)` tuples, sorted per fix, and COPYs them in 50,000-row batches (the
   PERF-1E path) while `pages_affected` comes from per-fix page counters. Order of fix creation stays the order of
   first appearance; the transaction stays one (all-or-nothing, restart-safe). Expected: −0.15 to −0.25 GB at 100K
   (estimate). Requires gate 1 (A) first, so the stored subset no longer depends on order.
2. **Release the crawl's in-memory page scans before the import** and re-read them from the crawl file in blocks.
   Expected: the largest remaining share (estimate 0.4–1.5 GB at 100K); touches the engine hand-off, so it needs its
   own equality proof.

Rollback: each stage behind a setting (`QC6_IMPORT_STREAM=0`). Acceptance: same full digests (after gate 1),
same fix counts and scores, peak RSS lower at 10K/50K/100K, import time within +10 %.
