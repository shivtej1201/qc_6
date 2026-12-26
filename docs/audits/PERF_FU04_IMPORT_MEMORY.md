# PERF-FU-04 — Post-crawl import memory: measurements and where it goes

Base: `main` @ bb4a2b7. Machine: 4 vCPU, 15 GiB RAM. Every figure is measured on this machine unless marked
**estimate**; no 1M-URL figure is claimed.

## 1. Peak memory by phase (measured: PERF-1B / 1H runs, RSS sampled every second)

| Check | Pages | Peak RSS | When | Crawl max | Import max | Peak per page |
|---|---|---|---|---|---|---|
| typical (A1, main) | 10,000 | 754 MB | import | 414 MB | 692 MB | 77 KB |
| typical | 50,000 | 2,718 MB | import, 38 s in | 842 MB | 2,718 MB | 56 KB |
| typical | 100,000 | **4,914 MB** | import, 82 s in | 1,546 MB | 4,866 MB | 50 KB |
| mixed (mix_a) | 10,000 | 1,259 MB | import, 12 s in | 550 MB | 1,241 MB | 129 KB |
| mixed (H50k) | 50,000 | **4,966 MB** | import, 83 s in | 1,336 MB | 4,883 MB | 102 KB |

The peak is always in the post-crawl import (`qc6/workers/coverage.import_coverage`), about 3× the crawl's own peak.
Per page it is 50–56 KB on typical pages and ≈ 100–130 KB on the mixed dataset (more findings per page).

## 2. Where it goes (tracemalloc, the 10K mixed check, main)

Method: the same 10,000-URL mixed check (same findings and fixes digests as the PERF-1B run), with `tracemalloc` (8
frames) started when the import starts; a sampler kept the snapshot at the highest traced memory. `tracemalloc` slows
the import (1,804 s instead of ≈ 45 s) and adds its own memory, so its RSS (2.9 GB) is not comparable with the 1,259 MB
above; the **shares** are what matter.

Traced Python memory at the high: **715 MB** (peak 732 MB), 278 s into the traced import, inside the link-graph step.

| MB | Objects | Where | What it is |
|---|---|---|---|
| **300.8** | 4.48 M | `qc6/linkgraph.py:123` `load_edges` | every internal anchor row (source, address, final address) fetched as Python strings, only to be turned into integer page indexes |
| **173.9** | 3.01 M | `qc6/workers/coverage.py:1034` | every `on_page_issues` row (161,770 `sqlite3.Row`), kept until the end of the import only for `len(issues)` in the summary |
| 53 | 0.55 M | `coverage.py:252–265` `map_issue` | the findings (`Item` + evidence dicts) — needed |
| 21 | 85 | `coverage.py:1104` | sets of pages per rule (`rule_pages`) — needed |
| 51 | 10 | `linkgraph.py:135–136`, numpy `stack` / `unique` | the edge arrays while they are de-duplicated — needed |
| ≈ 115 | | everything else | pages, templates, scans, product facts |

Timeline (traced MB): it climbs to ≈ 350 MB while the V5 rows are read and mapped (0–165 s), stays there, jumps to
672 MB while the link rows are held (207–272 s), and falls back to ≈ 380 MB after the link graph.

## 3. Change made ([#126](https://github.com/shivtej1201/qc_6/pull/126), separate)

The two largest items hold data the import no longer needs in that form:

1. `linkgraph.load_edges` fetches the rows **a block at a time** (`EDGE_BLOCK` = 100,000) and keeps the indexes in
   `int64` arrays; `np.unique` sorts the pairs, so the result is the same whatever the block size.
2. The V5 rows go to `map_issues` **as a stream**; the summary's `issues_v5` counts them as they are read.

Measured on the 10K mixed crawl's own files, each step in its own process, without `tracemalloc`:

| Step | main peak RSS | FU-04 peak RSS | Same result |
|---|---|---|---|
| Link graph (1,073,363 edges) | 599–619 MB | **393–397 MB** | arrays sha256-equal |
| V5 rows → findings (161,770 → 152,480) | 333 MB | **199 MB** | same count |

End to end (the PERF-1B bench, rate cap 200, a fresh database and data folder per run):

| Check | Run | Peak RSS | Import max (sampled) | Crawl max | Import | Same output |
|---|---|---|---|---|---|---|
| 10K mixed | main / **FU-04** (same time) | 1,277 / **871 MB (−32 %)** | 1,132 / 841 MB | 766 / 762 MB | 42.2 / 42.6 s | all digests equal: findings `4a84f3df`, fixes `a3b8dccb`, score `e8d5bb38` |
| 50K typical | main / **FU-04** (same time) | 2,637 / **2,054 MB (−22 %)** | 2,562 / 1,983 MB | 1,096 / 1,054 MB | 181.8 / 182.9 s | fixes `98a993c8`, score `92e0744d` |
| 50K typical, again | main / **FU-04** (same time) | 2,616 / **2,048 MB (−22 %)** | 2,564 / 1,991 MB | 1,086 / 1,111 MB | 187.4 / 181.9 s | fixes, score, per-fix counts `4b26156d`, uncapped findings `dca611b4` — equal to each other and to PERF-1B main |
| 100K typical | main / **FU-04** (one after the other) | 4,888 / **3,716 MB (−24 %)** | 4,829 / 3,598 MB | 1,742 / 1,688 MB | 541.0 / 456.4 s | fixes `460154f0`, score `0db586ae`, per-fix counts `ac5d61ff` |
| 100K typical, again | **FU-04** | **3,701 MB** | 3,631 MB | 1,689 MB | 470.8 s | fixes, score, per-fix counts `ac5d61ff`, uncapped findings `d1fe05df` — equal to both main runs |

PERF-1B's main runs (same bench, same machine, December 24): 10K mixed 1,259 MB, 50K 2,718 MB, 100K 4,914 MB.

**About the findings digest.** The full findings digest differs between any two runs of the 50K / 100K typical checks
— on `main` as well (PERF-1B main vs today's main: `92c0ea1a` vs `d973d988` at 50K). This is known issue B8 (PERF-1A
audit): a fix with more than `MAX_PAGES_PER_FIX` (20,000) rows stores a crawl-order-dependent subset of its pages, and
the cap is applied before the page de-duplication (`ENV_URL_DEV` keeps 6,667 of 100,000 pages). The comparison that
order cannot change — every fix's stored count, plus every finding of every fix except the 12 capped ones (201,289 of 427,956 rows at 50K; 401,958 of 628,625 at 100K) — is equal
for main and FU-04, and stable across main's own runs (50K: `dca611b4` in all three runs; 100K: `d1fe05df` for both
main runs).

Per page at 100K: 49 KB on main → **37 KB** with FU-04. The remaining peak is the findings list, the pages and the
crawl's own state (≈ 1.7 GB of the 3.7 GB at 100K is the crawl's maximum).

## 4. Options not implemented (each needs its own measured PR)

| Option | Expected effect | Why not now |
|---|---|---|
| Write findings to PostgreSQL per block of pages instead of building one `items` list | removes the findings list (53 MB for 152,480 findings at 10K mixed; ≈ 0.2 GB for 628,625 at 100K typical, **estimate**) | the fix grouping, lifecycle and score read the whole list; a per-block apply changes the order of fix creation and needs equality proof on fix identity |
| Keep `pages` rows as tuples instead of dicts | ≈ 30–40 % of the page rows' memory | touches every reader of `pages` in the import |
| Run the link graph in a child process | its memory returns to the system when it ends | adds process start and pickling; Windows uses spawn |
| Release the engine's in-memory page scans before the import | the crawl's own state (≈ 0.4–1.5 GB in RSS at import start) | the import reads them (`page_scans`); they would have to be re-read from the crawl file |

## 5. Estimates (not results)

- Linear from the 50K / 100K runs on main: 250K typical ≈ 11–12 GB, which does not fit beside PostgreSQL on 15 GiB;
  1M ≈ 50 GB typical, ≈ 100 GB mixed. With FU-04: ≈ 37 KB a page, so 250K ≈ 9 GB and 1M ≈ 37 GB typical — still too
  much for this machine. A 1M check needs the import to stream the findings (the first option in §4) before it can run on a
  machine like this one.
