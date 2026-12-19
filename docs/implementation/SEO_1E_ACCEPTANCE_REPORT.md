# SEO-1e: final performance, reliability and acceptance report

**Status:** NOT MERGED, NOT DEPLOYED. Every number below was measured on the code named in that section; nothing is
carried over without saying so.

## 1. Scope and code under test

| Item | Value |
|---|---|
| Branch | `feature/qc6-seo1e-acceptance` (stacked on SEO-1d) |
| SEO-1e final candidate | `651c848` (+ this report), tree `79ada25` |
| Production code | identical to SEO-1d `c94c0c8` (`git diff c94c0c8 `651c848` (+ this report)` touches only `tests/` and this report) |
| SEO-1e adds | `tests/test_seo_acceptance.py` (17 tests on one real check), `tests/test_e2e_seo_acceptance.py` (6 screens × 5 widths × 2 themes), this report |

SEO-1e changes no application code. The acceptance work found no product defect that needed a code change. It did find
three gaps in the acceptance tests themselves (§13), each now covered.

## 2. Branches, PRs and SHAs per phase

| Phase | Branch | PR | Final candidate (tree) | Base |
|---|---|---|---|---|
| SEO-1a | merged | [#75](https://github.com/shivtej1201/qc_6/pull/75) | on `main` `fa68b8f` | — |
| SEO-1b | merged | [#76](https://github.com/shivtej1201/qc_6/pull/76) | on `main` `fa68b8f` | — |
| SEO-1c.1 | `feature/qc6-seo1c-cross-page` | [#78](https://github.com/shivtej1201/qc_6/pull/78) | `4daffa9` (`1320c2d`) | `main` |
| SEO-1c.2 | `feature/qc6-seo1c2-mobile-hreflang` | [#79](https://github.com/shivtej1201/qc_6/pull/79) | `d8cc656` (`82c0a68`) | #78 |
| SEO-1d | `feature/qc6-seo1d-reporting` | [#80](https://github.com/shivtej1201/qc_6/pull/80) | `c94c0c8` (`bbc1600`) | #79 |
| SEO-1e | `feature/qc6-seo1e-acceptance` | this PR (opened with this report) | `651c848` (+ this report) (`79ada25`) | #80 |

## 3. Phase acceptance

| Phase | Tests | Mutations | Benchmark | Acceptance |
|---|---|---|---|---|
| SEO-1c.1 | full 1,710 · SEO 157 · resume 10 · importer+SSRF 13 · E2E 25 · tsc/build pass | 1c 29/30 (equivalent survivor) | 4 rounds, digests identical | PASS |
| SEO-1c.2 | full 1,730 · SEO 177 · resume 10 · importer+SSRF 13 · E2E 25 · tsc/build pass | 1c 56/57 (equivalent) | 4 rounds, digests identical | PASS |
| SEO-1d | full 1,750 · SEO 196 · resume 10 · importer+SSRF 13 · E2E 26 · tsc/build pass | 1d 36/37 · 1c 56/57 · 1b 21/21 · 1a 34/34 (2 equivalent) | 4 rounds on `c94c0c8` (§7) | PASS (the p95 figure is resolved in §7) |
| SEO-1e | full 1,768 · SEO 213 · resume 10 · importer+SSRF 13 · E2E 27 · tsc/build pass | 1e 10/11 · 1d 36/37 · 1c 56/57 · 1b 21/21 · 1a 34/34 (3 equivalent) | the SEO-1d rounds apply (same production code) | PASS |

## 4. Workstream A: extraction integrity (real check)
Measured on one real check of a local site (`test_seo_acceptance.py`):
- **Every element is extracted:** title, description, H1–H6, alt text, JSON-LD, microdata, RDFa, html lang, hreflang
  and rel=alternate.
- **Robots kept apart:** meta robots and the X-Robots-Tag header are separate evidence. The user-agent prefix
  `googlebot: nosnippet` is kept, and the header never leaks into meta robots.
- **Edge cases:** every canonical declaration is listed, not only the first. An empty H3 is marked. Present, empty and
  missing alt are told apart. The JSON-LD `@id` is kept.
- **Capped lists:** a list past its cap (230 H2 > 200) is named in `truncated`, never shown as complete.

## 5. Workstream B: cross-page rules
- **Firing:** all six cross-page rules fire on the right pages, and every finding has source, target, actual, expected
  and explanation.
- **D4 as approved:** a canonical named by exactly `SHARED_MIN` (10) other pages with one unrelated page fires
  CANONICAL_SHARED. With one page fewer it doesn't, though CANONICAL_TARGET_MISMATCH still does. The canonical page
  itself is self-canonical and not counted.
- **Never flagged:** related variants, self-canonical pages and a valid mobile pair.
- **Hreflang:** a language page whose hreflang set names a mismatched target is reported for that annotation, and only
  that, with the 1c.2 return-link data reused.
- **Unfetched targets:** an unfetched mobile target is never a Pass (the mutant that decides it is caught).
- **Existing rules unchanged:** CANONICAL_CHAIN still owns loops (D3); CANONICAL_TO_BROKEN owns a missing target;
  CANONICAL_MULTIPLE still fires. CANONICAL_CROSS_DOMAIN is unchanged (D5; covered in 1c.2).
- **Excluded from the score:** the six new rules are shown as not scored. The health score equals `score.compute` over
  the scored open fixes exactly.

## 6. Workstream C: report accuracy
- **Consistency:** the summary API (lean and detail), the workbook (Pages, rules, relationship sheets), the executive
  and technical HTML, the page screen and the database give the same per-page states and counts on the same check.
- **States of a check:** empty, queued or running (409, nothing cached), failed or cancelled (banner, status in the
  cache key), spot or cut (site-wide rules Not tested), historical, and older checks without a record (never Pass). All
  are covered by the SEO-1d tests (`test_seo_report.py`), which re-pass on this tree.
- **Cache handling:**
  - deleted cache files regenerate an identical summary;
  - a cache file with another key (stale, or from another computation) is recomputed, never served;
  - four concurrent workbook requests build once.
- **Formula injection:** a page title starting with `=` reaches the workbook only as escaped text (`'=`), and no cell is
  a formula. `strings_to_formulas`, `strings_to_urls` and `strings_to_numbers` are off.

## 7. Workstream D: performance (10K pages, four alternating rounds)
Rounds: branch, main, branch, main, on SEO-1d `c94c0c8`. SEO-1e adds tests only, so these are the rounds for this code.

| Metric | main (r1 / r2) | branch (r1 / r2) | Change |
|---|---|---|---|
| Check duration | 933.3 / 933.6 s | 935.9 / 932.1 s | +0.1 % |
| Pages fetched / audited / failed | 10,000 / 10,000 / 0 | same | — |
| Findings / fixes / score digests | `e0926b88` / `995dca02` / `4d98a755`, score 43.4 | identical | — |
| Process CPU | 203.5 / 206.0 s | 210.2 / 206.0 s | +1.6 % |
| Process peak RSS | 744.5 / 767.1 MB | 753.6 / 768.9 MB | +0.7 % |
| Page SEO API p50 | 11.81 / 12.24 ms | 12.47 / 11.63 ms | +0.2 % |
| Page SEO API p95 | 13.84 / 15.06 ms | 17.61 / 14.53 ms | **+11.2 % (+1.6 ms)** |
| Problems p50 / p95 | — | — | −4 % / −5 % |

- **≤ 10 %:** met. Page SEO p95 read +11.2 % in the four-round medians: branch round 1 was high, branch round 2 was
  below main round 2, and main's own two rounds differed by 9 %. That figure rests on few samples per round, so I
  measured it directly. Same 10K checks, 300 different pages × 3 passes = 900 requests per run, main and branch
  alternating, three runs each, on a quiet machine:

  | | main (runs 1 / 2 / 3) | branch (runs 1 / 2 / 3) | Change (medians) |
  |---|---|---|---|
  | p50 | 11.61 / 11.42 / 11.45 ms | 11.77 / 11.77 / 11.62 ms | +2.8 % |
  | p95 | 14.21 / 13.83 / 13.96 ms | 14.59 / 14.47 / 14.32 ms | +3.7 % (+0.5 ms) |
  | p99 | 15.37 / 14.73 / 15.49 ms | 16.12 / 15.61 / 15.53 ms | +0.8 % |

  The real cost is about 0.5 ms at p95: the page screen now also reads the check's relationship record (SEO-1c). It is
  within the limit.
- **Identical digests:** yes.
- **Event-loop stalls:** none unexplained. Two were found and fixed in SEO-1d:
  - warm exports: XlsxWriter and `json.load` in threads → core/detail split, single-flight workbook, yield every 200 rows;
  - cold exports: a GIL convoy behind the summary build → the build yields 0.5 ms per 5 ms.

  With every cache cold, four exports at once: Page SEO max 998 → 163 ms, p95 162 → 86–89 ms, p50 42 → 67 ms; export
  wall time 4.42 → 5.06 s.
- **Memory:** bounded. RSS at the end is 510–512 MB, high-water mark 754–769 MB, flat across rounds.
- **Cache:** invalidated by crawl-file identity, check status and the site's fix rows; single flight per check; the
  lean summary never reads the detail file (37 KB lean vs 5.6 MB detail, mutants caught).

## 8. Workstream E: recovery and reliability
- **Recovery:** pause, crash resume and recovery tests pass on this tree (10 passed).
- **Failed builds:** a workbook build that raises caches nothing, and the next request builds it.
- **Cache writes:** atomic, and skipped if the crawl file changed while the summary was computed.
- **Duplicates:** no finding is stored twice for a (fix, page, subject).
- **Known, unchanged (owner item):** the runner pause race noted earlier.

## 9. Workstream F: accessibility of the SEO screens
`test_e2e_seo_acceptance.py` covers SEO overview, Page SEO, Problems, Related pages, Reports and Report history at
320 / 375 / 768 / 1024 / 1366 px, light and dark (60 screen states). On each:
- no sideways page scroll;
- no text under 12 px, controls at least 24 px;
- axe clean;
- keyboard reachable, with a visible focus ring;
- every status chip carries text, not colour alone.

## 10. Workstream G: security
- **SSRF:** protections unchanged; importer and SSRF tests pass (13 passed).
- **Workspace scoping:** every SEO report query is limited to the member's workspace; another workspace's check returns 404.
- **Escaping:** HTML reports escape all text and are served with `REPORT_CSP` (`default-src 'none'`); PDFs load nothing
  external. Workbook cells are escaped against formula injection (§6).
- **Secrets:** no secrets or settings are added to any response or log by SEO-1a–1e.
- **Dependencies:** pre-existing advisories, unchanged by the SEO work (§11). Nothing was upgraded.

## 11. Dependency advisories (no upgrade without approval)
Pinned identically on `main` `fa68b8f` and every SEO branch. Source: `pip-audit -r requirements.txt` and `npm audit`
(web/), run on this tree. The full analysis was delivered separately (`DEPENDENCY_SECURITY_ASSESSMENT.md`).

| Package | Version | Direct / transitive | Advisory IDs | Affected functionality | Fixed version | Compatibility | Remediation |
|---|---|---|---|---|---|---|---|
| Pillow | 12.3.0 | direct (runtime) | 42, e.g. PYSEC-2026-4332, CVE-2026-96778 (JPEG decoder), GHSA-4558-3h8r-v8xp …; full list in the appendix | `qc6/domain/visual.py` screenshot comparison (JPEG written by our own Chromium) | 13.0.0 | major; APIs used are long-standing | upgrade first; optional `Image.open(..., formats=["JPEG"])` |
| vite | 5.4.11 | direct (dev) | GHSA-p4f5-76q4-ffq7 (critical, dev-server RCE), GHSA-vg6x-rcgg-rjx6, GHSA-x574-m823-4x7w, GHSA-356w-63v5-8wf4, GHSA-859w-5945-r5v3, GHSA-xcj6-pq6g-qj4x, GHSA-g4jq-h2w9-997c, GHSA-jqfw-vq24-v9c3, GHSA-93m4-6634-74q7, GHSA-4r4m-qw57-chr8, GHSA-4w7w-66w2-5vf9, GHSA-v6wh-96g9-6wx3, GHSA-698v-4r3x-3vcv, GHSA-r825-w8mm-5pxw, GHSA-587h-7wmj-h5pm, GHSA-9jrq-w75r-8gcw, GHSA-rq7h-c2jc-7f22, GHSA-fx2h-pf6j-xcff | dev / preview server only; production serves the built `web/dist` | 5.4.21 (most); ≥ 6.4.6 (all) | 5.4.21 patch, low; 6.x major (plugins) | 5.4.21 now; plan 6.4.6+ |
| esbuild | 0.21.5 | transitive (vite) | GHSA-67mh-4wv8-2f99 | dev server only | ≥ 0.25 (with newer vite) | follows vite | follows vite |
| react-router-dom | 6.28.0 | direct (browser) | via react-router and @remix-run/router | client hash router, one catch-all route | 6.30.6 | minor, low | upgrade |
| react-router | 6.28.0 | transitive | GHSA-9jcx-v3wj-wh4m, GHSA-wrjc-x8rr-h8h6, GHSA-337j-9hxr-rhxg, GHSA-2j2x-hqr9-3h42, GHSA-7m2v-44vx-v55w, GHSA-x8j4-g9rr-8j87 | redirects / matchPath in the user's own browser; no SSR, no data-router redirects | 6.30.x (most); 7.18.3 (some) | v7 is a major migration | follows react-router-dom 6.30.6 |
| @remix-run/router | 1.21.0 | transitive | GHSA-2w69-qvjg-hvjx, GHSA-2j2x-hqr9-3h42 | as above | 1.23.3 | — | follows react-router-dom |
| zod | 3.24.1 | direct (browser forms) | GHSA-mrhx-c7xc-m3w5 | validation of the user's own form input | 4.6.6 | high: zod 4 + @hookform/resolvers 7 + react-hook-form ≥ 7.55 | defer; plan together |

## 12. Tests on the final tree (`79ada25`)
| Suite | Result | Time |
|---|---|---|
| Full suite | 1,768 passed | 1,169 s |
| SEO (extract, status, relations, report, acceptance) | 213 passed | 129 s |
| Pause / crash resume / recovery | 10 passed | 68 s |
| Importer + SSRF | 13 passed | 24 s |
| E2E (SEO status, UI, responsive, SEO report, SEO acceptance) | 27 passed | 482 s |
| `tsc --noEmit`, `npm run build` | pass | |

The tree was `79ada25` before and after every run.

## 13. Mutation testing
| Set (on `651c848`, tree `79ada25`) | Killed | Survivor |
|---|---|---|
| SEO-1e (acceptance) | 10 / 11 | `len(cyc) >= 1`: equivalent (below) |
| SEO-1d | 36 / 37 | `strings_to_formulas` on: equivalent, every data cell is escaped by `cell()` |
| SEO-1c (1c.1 + 1c.2) | 56 / 57 | the one-page cycle guard: equivalent |
| SEO-1b | 21 / 21 | none |
| SEO-1a | 34 / 34 | none |

SEO-1e's own set first had 4 survivors of 11 against the acceptance tests alone. Three were real gaps in those tests:
- the D4 edge;
- a summary file with another key being served;
- an unescaped formula in the workbook.

All three are now killed by new tests. The fourth survivor (`len(cyc) >= 1` in the loop walk) is equivalent: a
self-canonical page is short-circuited before the cycle check, so a one-page cycle can't form.

## 14. Benchmark summary
See §7. SEO reports at 10K pages on `c94c0c8`:

| Report | Time |
|---|---|
| Summary, cold | 3.15–3.23 s |
| Summary, warm | 0.04 s |
| Summary with detail (5.6 MB) | 0.28–0.36 s |
| Executive / technical PDF | about 0.5 s |
| Workbook (754 KB) | 1.34–1.37 s |
| Page report PDF | 0.46–0.50 s |
| HTML, history | 0.04 s each |
| Four exports at once, warm | 0.69–0.70 s |
| Four exports at once, cold | 5.06–5.09 s |

## 15. Unresolved issues and owner items
1. Page SEO API p95: +11.2 % in the four-round medians, +3.7 % (0.5 ms) when measured with 2,700 requests per
   side (§7). Resolved; noted for transparency.
2. **Cold-export trade-off (SEO-1d):** cold summary about 10 % slower, cold burst about 15 % longer, in exchange for a
   6× lower worst-case wait for other requests.
3. **CROSS_DOMAIN proposal (D5):** evidence and proposal only, not implemented.
4. **Runner pause race:** pre-existing, documented, unchanged.
5. **Dependency upgrades (§11):** none done; each needs approval.
6. **Issue #77 (memory follow-up):** not implemented, awaiting separate approval.
7. **Playwright cold import on the first PDF:** noted, unchanged.
8. **Partial checks** were tested with a real spot check and a record marked as cut, not a crawl that hit a page limit.

## 16. Final status

- SEO-1e: COMPLETE
- Overall SEO roadmap: COMPLETE (SEO-1a to 1e; nothing beyond SEO-1 started)
- Acceptance criteria: PASS
- Merge status: NOT MERGED
- Deployment status: NOT DEPLOYED

## Appendix: Pillow advisory IDs (pip-audit)
- PYSEC-2026-4327 / GHSA-4558-3h8r-v8xp, CVE-2026-112394
- PYSEC-2026-4328 / GHSA-4rr5-89j8-mwwm, CVE-2026-112396
- PYSEC-2026-4326 / CVE-2026-112392, GHSA-27h8-gf7j-v5hc
- PYSEC-2026-4339 / GHSA-v9pv-5gc8-w2m6, CVE-2026-96639
- PYSEC-2026-4340 / GHSA-4rm8-3hmm-39fg, CVE-2026-96641
- PYSEC-2026-4343 / GHSA-9v9v-9qvf-h2hj, CVE-2026-96644
- PYSEC-2026-4334 / CVE-2026-112896, GHSA-pchr-8j38-3x4p
- PYSEC-2026-4337 / GHSA-p8hx-v2p6-rp84, CVE-2026-96636
- PYSEC-2026-4341 / GHSA-3j72-p6qg-6xp7, CVE-2026-96642
- PYSEC-2026-4330 / GHSA-5x8w-8jj5-q52h, CVE-2026-112398
- PYSEC-2026-4338 / GHSA-g842-9rc4-69pw, CVE-2026-96637
- PYSEC-2026-4335 / CVE-2026-112901, GHSA-xgh8-jp6q-p5x8
- PYSEC-2026-4336 / GHSA-654x-cwwv-5j9c, CVE-2026-114501
- PYSEC-2026-4331 / GHSA-7mwm-ghpf-9vrm, CVE-2026-112402
- PYSEC-2026-4332 / CVE-2026-112403, GHSA-8g5g-8vmr-9782
- PYSEC-2026-4329 / CVE-2026-112397, GHSA-58r4-6rv3-gfh8
- PYSEC-2026-4333 / GHSA-cp9v-662q-vvx9, CVE-2026-112405
- PYSEC-2026-4342 / CVE-2026-96643, GHSA-g4qv-2jxx-769h
- PYSEC-2026-4363 / GHSA-xvh5-g6gv-559v, CVE-2026-112902
- CVE-2026-112895 / GHSA-p4wg-p73j-c528
- CVE-2026-112400 / GHSA-65qm-jvmh-6pqg
- CVE-2026-112897 / GHSA-q45j-58j2-45rg
- CVE-2026-112395 / GHSA-462x-pgg6-55fp
- CVE-2026-112404 / GHSA-c6hw-5grf-ff96
- CVE-2026-112899 / GHSA-vx6w-vv9f-6gvg
- CVE-2026-112900 / GHSA-w889-685w-c8fh
- CVE-2026-112893 / GHSA-j4m9-6w36-pw47
- CVE-2026-112891 / GHSA-fc9g-5qg7-mf45
- CVE-2026-112390 / GHSA-22hg-r758-rrw9
- CVE-2026-112401 / GHSA-74r2-7ff9-mjj2
- CVE-2026-112391 / GHSA-254f-3936-288h
- CVE-2026-112894 / GHSA-jg86-v3jv-hrpm
- CVE-2026-112406 / GHSA-f2g6-542v-9j58
- CVE-2026-112399 / GHSA-5xm2-6676-qcp9
- CVE-2026-112892 / GHSA-gg2r-wvfm-q9rx
- CVE-2026-112393 / GHSA-332p-7hrc-92wf
- CVE-2026-96638 / GHSA-24rc-8hj2-v98c
- CVE-2026-96640 / GHSA-mrfp-p49p-3hf2
- CVE-2026-96778 / GHSA-g7cr-3p24-7wf7
- GHSA-78g4-xqwv-q3g8
- CVE-2026-128067 / GHSA-xcvg-w56q-r89m
- CVE-2026-128066 / GHSA-wqgw-9xfh-qf2g
