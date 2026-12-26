# PERF-FU-05 — Scaling one large site: assessment and design (no code)

Base: `main` @ bb4a2b7. Machine: 4 vCPU, 15 GiB RAM. Every figure is from a run on this machine (PERF-1B / 1H and
this follow-up), unless it is marked **estimate**. No production code is changed by this document.

## 1. The question

PERF-1B showed 3.10–3.79× more pages per second with four worker processes, but only across **four different sites**
(one check per site at a time). Can one large site go faster than one process allows, and is it safe to build that now?

## 2. What limits one check of one site (measured)

| Limit | Measured | Where |
|---|---|---|
| The agreed request rate | 12 req/s (Standard) ≈ 11.2 pages/s at 1.075 requests per page (typical pages); 1.097 on the mixed dataset | PERF-1B §2, `presets.py` |
| One core per check | process CPU 100–106 % at every rate cap ≥ 100 req/s; 67–85 pages/s typical, 15.6–20 pages/s mixed | PERF-1B §4, §6 |
| SQLite writer | write queue full (2,000) in every single-process run at ≥ 50 req/s; 2.9–3.6 s per 250-page flush | PERF-1B §6 |
| Post-crawl, single thread | import 497 s at 100K, peak RSS 4.9 GB; lifecycle 279 s at 100K on main (linear in PERF-1F) | PERF-1B §3, FU-04 |
| End-of-crawl second check | 980 s for 51 URLs that never answer (main); 427 s with PERF-FU-02 | [#125](https://github.com/shivtej1201/qc_6/pull/125) |

**At the default rate the rate is the limit, not the machine.** At 12 req/s (≈ 11 pages/s) a single process needs about 15 % of
one core for typical pages (11 ÷ 73 pages/s) and about 70 % for heavy mixed pages (11 ÷ 15.6 pages/s). A second process for the same
site would have to share the same 12 req/s — the per-site rate is a promise to the site owner, not a machine limit —
so it would wait on the same budget and add nothing.

**Above the default rate** (a site owner who agrees to, say, 50–100 req/s) one process is CPU-bound at 67–85 pages/s
(typical) and 15.6–20 pages/s (mixed). Only then would more cores help one site.

## 3. Options

| | Design | Gain (estimate) | Risk | Verdict |
|---|---|---|---|---|
| A | Several worker processes crawl disjoint slices of one site's URL list, each with its own `coverage.db`, sharing one rate budget | up to ×cores when the agreed rate is above one core's speed; none at ≤ 12–15 req/s | a shared budget across processes needs a cross-process pace (a PostgreSQL advisory-lock clock or a token table); link checks must be de-duplicated across slices (each unique destination once); every post-crawl step reads one `coverage.db` today, so the slices must be merged first; the spider (link discovery) cannot be sliced statically | **not now** — a large change to the crawl and import, across the engine and QC6 |
| B | One crawl process, page parsing in a process pool (PERF-1D design) | parse threads had 2,223 of 3,328 crawl samples (≈ two-thirds) at 9K pages; ≈ 1.5–2× pages/s above the default rate | the whole page pass (V5 `OnPageAuditEngine` parse + SEO extract + templates) must run in the child and its results come back pickled; memory per child | **best next step** when a rate above ≈ 30 req/s is agreed; design in PERF_1A_WORKER_ARCHITECTURE.md |
| C | Keep one process per site; scale sites across processes (PERF-1C, `QC6_WORKER_PROCESSES`) | measured 3.10–3.79× across sites | memory: N × the import peak (4.9 GB at 100K) must fit | **in place** (PR #121) |
| D | Speed up what follows the crawl for one site (import memory, second check, reports) | measured: FU-02 ([#125](https://github.com/shivtej1201/qc_6/pull/125)) −553 s at 51 dead URLs; FU-03 ([#124](https://github.com/shivtej1201/qc_6/pull/124)) −41 s per full workbook at 50K; PERF-1F −279 s at 100K | low; each change is measured and has a switch | **done / in review** |

## 4. Why no proof of concept is built here

- At the default and preset rates (8–18 req/s) a second process for the same site would wait on the same rate budget:
  the measured crawl ceiling (67–85 pages/s typical) is 6–7× the Standard rate. There is nothing to win until a site
  owner agrees to a much higher rate.
- A safe same-site split needs a cross-process rate budget. A mistake there sends the site more than the agreed rate —
  exactly what the rate limit exists to prevent. That is a production rate-policy change, which needs separate
  approval (see PERF-FU-06).
- The memory budget does not allow it yet: two slices of a 100K site would each still peak at import (3.7 GB with
  FU-04 at 100K).

## 5. Recommended order

1. Land the post-crawl fixes (PERF-1F, FU-02 [#125](https://github.com/shivtej1201/qc_6/pull/125), FU-03 [#124](https://github.com/shivtej1201/qc_6/pull/124)) and the import-memory change of
   FU-04 ([#126](https://github.com/shivtej1201/qc_6/pull/126), −22–32 % peak RSS): they shorten every large check at
   any rate.
2. If a site owner agrees to a rate above ≈ 30 req/s: build option B (parse pool) behind a switch, measured at 10K /
   50K on the mixed dataset, with output equality against one process (findings, fixes and score digests).
3. Option A only with an agreed cross-process rate design (FU-06) and a merge step for the crawl files, as its own
   project with its own approval.

## 6. Limits of this assessment

- All throughput figures are from a local fixture site on loopback; a real CDN adds latency, which needs more requests
  in flight for the same rate (the in-flight limit already follows the host's answer time).
- No 1M-URL run was made (not permitted on this machine). Any 1M figure here would be an estimate; none is claimed.
