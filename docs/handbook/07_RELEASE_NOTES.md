# Release Notes: PRs #193–#213 (2 January 2027)

Test numbers are from real local runs (Linux, Python 3.13, test PostgreSQL) on the exact commit named, unless marked
otherwise. CI results are on each PR's checks tab; they are not restated here.

## Status at a glance

| PR | What | GitHub | In `main`? |
|---|---|---|---|
| #193 | connection-outage test made reliable | merged | yes |
| #194 | repeated-placeholder rule leaves out shared banners | merged | yes |
| #195 | data workbook: past one sheet of links, list the problems; all links as CSV | merged | yes |
| #196 | SEO / GEO / AEO backlog: the 8 High rules | merged | yes |
| #197–#203 | SEO / GEO / AEO backlog: 39 more rules | merged into base branches | yes, with #210 |
| #204 | Image QC: bulk review | merged | yes |
| #205 | Image QC: cropped preview in the drawer | merged | yes |
| #206 | Image QC: image replaced by a placeholder | merged into base branch | yes, with #210 |
| #207 | Data workbook: analyst sheets 20–24 | merged into base branch | yes, with #209 |
| #208 | Data workbook: Basis column | merged into base branch | yes, with #209 |
| #209 | link / image attributes in the workbook | merged | yes |
| #210 | lands #197–#203 and #206 in `main` | merged | yes |
| #211 | **repairs `main`**: data workbook download and the web app's built files | **open** | no |
| #212 | Pillow 13.0.0 → 13.1.0 (security advisory GHSA-rr9w-vmjp-9cg9; not reachable in QC) | **open** | no |
| #213 | full audit report, project skills, CI guards (repository checks, stacked-merge guard, `main` runs no longer cancelled) | **open** | no |

**Why "merged but not in `main`":** each of those PRs was stacked on the one before. They were merged into their base
branches seconds after those base branches had gone into `main`, so the later merges stayed on side branches. #207
and #208 reached `main` inside #209; #210 merged the exact, already-approved commits of the rest. Checked with
`git merge-base --is-ancestor`.

**The SEO data workbook in `main` (PR #211):** the merge of `main` into #210's branch left conflict leftovers in
three files. One of them is `qc6/data_workbook.py`, which no longer compiles, so downloading the SEO data workbook
fails (the rest of the app works). PR #211 restores the intended files and adds a test that fails on any file that
doesn't compile or keeps conflict leftovers.

**The web app in `main` (PR #211):** when `main` was merged into #204's branch, the conflict in the built file
`web/dist/index.html` was resolved by keeping both sides. `main`'s app page loads two JavaScript bundles and a
stylesheet that doesn't exist, so the app doesn't start correctly from the committed files (what `start.bat` and
`start.command` serve, and what the macOS and Windows CI jobs test). Linux CI rebuilds the app first, so it didn't
show. PR #211 rebuilds `web/dist` from the unchanged source.

## For users

### Data workbook
- **Very large checks (#195).** When a check has more links than one sheet holds, 06 Link Details lists the links
  with a problem and **All links (CSV)** has every link, with the same columns.
- **Analyst sheets 20–24 (#207):** Pareto Analysis, Root Cause Analysis (confirmed vs inferred), Pivot
  Summary (pre-aggregated, labelled so), Rule Coverage (every page in exactly one state; not checked is never a pass),
  Reconciliation (the workbook against the database).
- **Basis column (#208):** Measured / Rule-based / Heuristic on the issue, rule and Pareto sheets. A label only.
- **Link and image attributes (#209):** link title and target; image title, decoding, fetch priority and sizes.
  Older checks show `NOT RECORDED`.

### Image QC
- **Bulk review (#204):** one decision and note for up to 200 image problems, all or nothing, in the audit log.
  QC's own verdict never changes.
- **Cropped preview (#205):** the drawer cuts the image out of the visit's screenshot and outlines it; no new file is
  stored, so the 500 MB evidence cap is untouched.
- **Image replaced by a placeholder (#206):** `IMG_REPLACED_BY_PLACEHOLDER`, when a page script swaps a
  picture for a placeholder after load. Always *needs manual review*; not scored.
- **Shared banners (#194):** the repeated-placeholder rule no longer reports a site-wide banner as the same main
  picture on every page.

### New rules (all **not scored**)
- #196 (in `main`): unknown schema types and properties, invalid schema image addresses, LocalBusiness without an
  address, incomplete VideoObject, **a credential in the page's HTML** (kind and line only, never the value), forms
  asking for personal details with no privacy-policy link.
- #197–#203: commerce, local business, video and audio schema; trust, accessibility, security and content;
  the organisation compared across pages; cookie flags and image cache lifetime; the sitemaps' image, video, news and
  hreflang entries; **llms.txt** (one request per whole-site check, owner-approved); and what the browser visit sees
  of the page's loading (eager images below the fold, mobile overflow, mobile structured data, many third-party
  scripts, files requested twice, unused preloads).

QC has **279 rules**. Scores and the SEO weights (35 / 25 / 20 / 10 / 10) are unchanged.

## Tests

| Tree | What ran | Result |
|---|---|---|
| #206 head `519a961` (with #204, #205) | full suite | **3721 passed**, 0 failed (32 min) |
| top of the SEO stack (#196–#203) | full suite | 3948 passed (posted on those PRs) |
| #207 `58a88bb` | workbook, analysis, report centre and correctness tests | 90 passed |
| #208 `d0fa9e3` | basis, workbook, analysis; report centre, correctness, relations | 65 passed; 105 passed |
| #209 `7b7e07c` | 22 related test files | 360 passed |
| `main` `0760388` (after #210) | browser tests (4 files); repository checks | **6 failed** (broken `web/dist`); 4 of 5 repository checks fail |
| PR #211 `e0c2d0b` (the repair) | full suite | **4,017 passed**, 0 failed (33 min 42 s), including all 45 browser tests |
| PR #212 (Pillow 13.1.0) | 14 image test files | 405 passed |
| #193 | the connection-outage test under CPU load | 6 of 6 passed |

Known test-order issue (not new): `test_page_weight.py::test_page_weight_end_to_end` fails when run right after
`test_url_rules`, `test_component_cache` and `test_host_audit` in that order, on `main` as well. It passes alone and
in the normal full-suite order.

### Measured
- **Whole 10K check, same machine, before and after today's merges** (`scripts/bench_capacity.py`, rate 200/s; one run
  each): this morning's `main` 271.6 s, today's 231.3 s. Peak memory 683 → 733 MB. No slowdown. The only
  difference in findings is the new `NAV_LANDMARK_MISSING` rule (+10,000 on the test site, one per page). Details:
  `docs/audits/FULL_AUDIT_2027_01_02.md` §5 (PR #213).
- Workbook analysis sheets (functions only, synthetic data, shared CPU): 10,000 pages / 150,000 findings in about
  4.7 s in total at 46 MB peak; 100,000 / 1.5 million in about 37.5 s at 286 MB. No real 10,000-page check was timed
  for these sheets.
- Link / image attribute parsing (#209): +0.1 to +1.5 ms per heavy page (400 links, 80 images), +34 KB peak.

## Not done (needs a decision or more work)
- Fix states *Blocked* and *Accepted risk*: a change to the fix lifecycle; the owner's decision.
- A 500,000-page benchmark: not run.
- An analyst screen in the web app for sheets 20–24.
- An attribute-change sheet between two checks.
- Basis label *Heuristic* for `IMG_REPLACED_BY_PLACEHOLDER` (it is labelled Rule-based).
- Microsoft Excel validation of the workbooks.
