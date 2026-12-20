# Phase 3.4 scope: per-check fix counts, measured vs projected, report reconciliation (C5 + C4)

> **Revision 3, approved: final review recorded (§13). This document does not authorize implementation.**
> No branch, code change, migration, commit or PR was made to produce it. It was written outside the repository, so
> the `main` working tree stays clean.

* **Baseline:** `main` at `9e7c1a9063bf9e231cf3db81e32969f9220e1463`, which includes Phases 1, 2, 3.1, 3.2 and 3.3.
* **Prepared:** 16 Dec 2026. Revision 2 the same day.
* **Branch, once implementation is approved:** `feature/qc6-phase3-4-fix-counts` (D7).
* **Labels:** **[V]** verified in code on `9e7c1a9` · **[D]** taken from a document · **[A]** assumption.

### Authorization state

| Item | State |
|---|---|
| Stage 3.4 = C5 + C4, ahead of the large-site baseline | Approved |
| Migration 032 (`fix_counts`) | Approved **as a design and scope decision**. Running it is not approved. |
| Decisions D1–D7 | Recorded in §11 |
| Scope revision 2 | **Approved** |
| Scope revision 3, including the migration-boundary rule and strict failure | **Approved** (§13) |
| Final review conditions 1–3; pre-3.4 rule (Option A) | Recorded in §12 and §5 |
| Implementation, branch, code, running the migration, tests, mutations, benchmarks, commits, PR | **Not yet authorized** |
| Merge, deployment | **Not authorized** |

---

## 1. The problem, verified in code

### 1.1 Projected counts are shown as measured (C5)

* **Where projection happens [V]:** `qc6/workers/analysis.py:186–190` (`apply`). It applies when all three of these
  hold:
  * `project_templates=True`;
  * the rule's scope is `template`;
  * the template's page count is known.

  In that case the fix's `pages_affected` becomes the template's full page count.
* **Callers that project [V]:**
  * **Real-browser visits** (`visit_stage.py:271–274`): a problem counts when seen on at least half of a template's
    successful visits (`findings_from`, lines 60–85), and is then projected to the template. Spot checks don't
    project.
  * **Integration checks** (`extras.py:334–336`): one page is checked per template, and the result is always
    projected.
* **Callers that don't project [V]:** crawl rules count every crawled page where the problem was seen.
* **Result:** "seen on 3 of 4 visited pages" is shown everywhere as "5,000 pages affected", with no label saying it
  is projected. The score uses this number by design (`score.py:17`), and **that stays unchanged**.

### 1.2 One check gives different counts in different outputs (C4)

| Output | What its "pages" number is today | Source [V] |
|---|---|---|
| Problems screen, API, current-check PDF, Insights score explanation | `fixes.pages_affected`: the number counted for the score (projected where sampled); the **latest** value, not the check's own | `report.py:104`, `repo/fixes.py:21`, `score.explain` |
| Past-check PDF (`?run=N`) | `count(DISTINCT findings.page_url)`: **example rows stored**, not a count | `report.py:89` |
| Excel export for a check: summary and Problems sheet | the same example-row count | `export.py:44–46, 91–95, 347` |

The example-row count is not a page count in three cases:
* **Projected fixes:** only the sampled pages are stored, e.g. 3.
* **Link-target fixes:** capped at `QC6_LINK_TARGET_SAMPLE` = 200 rows, while the true count is in `pages_total`
  (`tech_checks.py:86–108`).
* **Any fix above `QC6_MAX_PAGES_PER_FIX` = 20,000 pages:** the rows stop there (`analysis.py:34, 220`).

So the same check can show **5,000 in the PDF and 3 in the Excel file**, or 4,000 on screen and 200 in the Excel
file. No test catches this [V].

### 1.3 Counts are not kept per check

* `fixes.pages_affected` holds only the latest value.
* The `found` event stores the count once, when the fix is first found (`analysis.py:208`).
* The 3.2 score explanation (031) stores the counted value for the top fixes only.

So a report for a past check can't reproduce its own counts.

---

## 2. Count model

### 2.1 The record: one row per fix per check

| Field | Meaning |
|---|---|
| `run_id` | The check the counts belong to. Constraint 2. |
| `fix_id` | The fix (identity) |
| `fix_key` | The fix's key **at the time of the check**, kept as evidence because a later remap can rename the key (`remap.plan_and_rename`). Constraint 2. |
| `pages_checked` | Distinct pages the rule was evaluated on in this check: the pages crawled (crawl rules); distinct pages with a successful visit in that template (visits); the pages judged in that template (integrations) |
| `pages_found` | Distinct pages where the problem was **actually observed** in this check. For link-target fixes, the true `pages_total`, not the 200-row sample. |
| `pages_counted` | The number the score uses. **Exactly** today's `pages_affected` computation (`n` in `apply`). Constraint 1. |
| `count_method` | `measured` or `projected` |
| `projection_template_id`, `projection_template_name`, `projection_template_pages` | The projection basis, kept as a snapshot when `count_method = 'projected'` (NULL otherwise). The name and size are copied so a later rename or resize of the template doesn't change a past report. Constraint 2. |
| `examples_stored` | Example rows kept in `findings` for this fix in this check (capped). It is never shown as a count. |
| `recorded_at` | When the row was written |

### 2.2 Rules

* **R-1, score preserved:** `pages_counted` is computed by today's code, and `fixes.pages_affected` keeps being
  written with the same value. `score.compute`, its weights and the snapshot input are untouched. **This stage
  corrects count evidence and presentation, not scoring.**
* **R-2:** `count_method = 'projected'` if and only if projection raised the count above `pages_found`. A template
  whose every page was visited is `measured`.
* **R-3:** pages checked and found are **distinct pages**: a page visited on desktop and mobile counts once. The
  "at least half of the visits" threshold itself stays unchanged.
* **R-4:** spot checks record their own counts (`measured`, on the chosen pages). As today, they don't change a fix's
  site-wide `pages_affected`.
* **R-5, reproducibility:** every in-scope output for check *N* reads the `fix_counts` rows **of check N**, never
  `fixes.pages_affected` (latest) and never the example-row count. Constraint 3.
* **R-6:** if one check calls `apply` again for the same fix (a resumed visit stage), it upserts the same row;
  nothing is duplicated.
* **R-7, pre-3.4 vs strict (Option A):** see §5. A pre-3.4 check keeps its legacy number, labelled "Count method not
  recorded". A check from 3.4 onwards with a missing record is a data-integrity error, never a fallback.

### 2.3 Wording (D3, approved)

| Case | Full text | Short form (tables) |
|---|---|---|
| Projected | **"Found on 3 of 4 pages checked · counted as 5,000 pages (all pages of the Product template)"** | "5,000 · projected from 3 of 4" |
| Measured | "Found on 1,240 of 1,240 pages checked" (crawl: "of 9,800 pages crawled") | "1,240 · measured" |
| Measured, examples capped | "Found on 4,000 pages · 200 example pages listed" | "4,000 · measured" |
| No record (checks before 3.4) | "1,240 pages · **Count method not recorded**" (D6) | "1,240 · not recorded" |

`measured` and `projected` are always shown in words, never by colour alone.

---

## 3. Storage: migration 032 (approved as design, D1)

```sql
-- (032) Phase 3.4: count evidence per fix per check. Additive: one new table; no existing column changes,
-- no data deleted, no retention or cleanup behaviour.
-- Rollback: DROP TABLE fix_counts;
--           DELETE FROM schema_migrations WHERE version = '032_fix_counts.sql';
CREATE TABLE IF NOT EXISTS fix_counts (
    run_id                     BIGINT NOT NULL REFERENCES runs(id)  ON DELETE CASCADE,
    fix_id                     BIGINT NOT NULL REFERENCES fixes(id) ON DELETE CASCADE,
    fix_key                    TEXT   NOT NULL,
    pages_checked              INT    NOT NULL CHECK (pages_checked >= 0),
    pages_found                INT    NOT NULL CHECK (pages_found >= 0),
    pages_counted              INT    NOT NULL CHECK (pages_counted >= pages_found),
    count_method               TEXT   NOT NULL CHECK (count_method IN ('measured', 'projected')),
    projection_template_id     BIGINT,
    projection_template_name   TEXT,
    projection_template_pages  INT,
    examples_stored            INT    NOT NULL CHECK (examples_stored >= 0),
    recorded_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, fix_id),
    CHECK ((count_method = 'projected') = (projection_template_pages IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS fix_counts_fix ON fix_counts (fix_id, run_id);
```

(Indicative. The final DDL is fixed during implementation and must keep these properties.)

* **Transactional:** `qc6/db/migrate.py:50` already applies each migration file inside one transaction [V]. 032 adds
  no `CONCURRENTLY` or other statements that can't run in a transaction.
* **Additive only:** a new table. No `ALTER` of an existing table, no backfill, no `DELETE`.
* **Cascades:** the foreign keys mirror `findings` (`001_init.sql:187–188`, also `ON DELETE CASCADE`) [V]. A count row
  disappears only when its check or fix is deleted by **existing** paths (deleting a check or a site). No new deletion
  or retention behaviour is introduced, which satisfies constraint 4.
* **`pages_checked` has no `pages_found ≤ pages_checked` CHECK.** Link-target fixes count linking pages against the
  pages crawled, which always holds, but crawl-file imports may not know the pages checked. The application
  guarantees the inequality where it's known, and T-series tests assert it.
* **Tested:** applied fresh, applied to a copy of a database at 031, rolled back with the header SQL, and re-applied,
  as done for 030 and 031.
* **Not part of G5:** if large-site retention (G5) is approved later, it may reuse this table, but 3.4 adds no
  retention.

---

## 4. Changes by area (for implementation after approval)

### 4.1 Write paths

| # | Path | Change |
|---|---|---|
| W1 | `analysis.apply` (crawl, visits, integrations, spot) | Compute `pages_found` and `pages_checked` before projection. Keep `n` exactly as today for `pages_counted` and `fixes.pages_affected`. Upsert `fix_counts` in the **same transaction**, with one `executemany` per call, not one round trip per fix. |
| W2 | `visit_stage` → `apply` | Pass distinct successful-visit pages per template (already grouped in `findings_from`) |
| W3 | `extras` → `apply` | Pass the pages the integration judged per template |
| W4 | `tech_checks.link_target_problems` | None. `pages_total` already carries the true count, and `apply` records it as `pages_found`. |
| W5 | `crawl_file` (opening a saved crawl file, `crawl_file.py:215`) | Record `measured` from the imported rows. `pages_checked` = pages in the file. |

**STOP condition:** the known writers of `pages_affected` and `findings` today are `analysis.apply` and `crawl_file`
[V]. If implementation finds another, stop and report it before extending scope. Remaps move findings between fixes;
the implementation must show that count rows follow, or are read through `superseded_by`, without rewriting history
(T9).

### 4.2 Output surfaces in scope (D2): six, all reading the same record

| # | Surface | Today | After 3.4 |
|---|---|---|---|
| O1 | **Problems screen**: list column, detail panel, "Pages (N)" heading (`web/src/views/Fixes.tsx:60, 127, 174, 336`) | latest `pages_affected`, unlabelled | Shows the latest check's record: the short form in the list, the full §2.3 text in the detail. No layout redesign. |
| O2 | **Insights**: score explanation "X of Y pages" (`Insights.tsx:167`, `insights.py`) and backlog page totals (`insights.py:94`) | counted value, unlabelled | Explanation: "X of Y pages" plus "(projected from a of b checked)" where it applies. Backlog totals are labelled "pages counted for the score (includes projected counts)". |
| O3 | **Current-check PDF** (`report.py:104, 135, 178`) | latest `pages_affected`, unlabelled | Reads the anchor check's `fix_counts`. Projected rows are labelled. |
| O4 | **Past-check PDF** (`?run=N`, `report.py:89–100`) | example-row count | Reads `fix_counts` of check N (R-5). Severity totals = sum of `pages_counted`, labelled. |
| O5 | **Excel export** for a check: Summary and Problems sheet (`export.py`) | example-row count | **`Pages` = pages counted for the score (D4)**, followed by new columns **`Pages Checked`**, **`Pages Found`** and **`Count Method`**. Old checks: see §5. |
| O6 | **API**: fix list and detail (`repo/fixes.py`), Insights and report data | `pages_affected` only | `pages_affected` unchanged (name, type, value). New additive object `counts: {run_id, pages_checked, pages_found, pages_counted, count_method, projection: {template_name, template_pages} \| null, examples_stored} \| null`, where `null` means "Count method not recorded". |

### 4.3 Other surfaces that show fix counts: documented out of scope (D5)

Each of these keeps showing `fixes.pages_affected`: the number counted for the score, the latest value, unlabelled.
None of them is changed in 3.4. This list records that explicitly, so nothing is silently inconsistent:

| Surface | Where [V] | What it shows |
|---|---|---|
| Looker Studio feed CSV | `feed.py:89–99` | `pages_affected` column (an external schema) |
| SMT management report | `smt_report.py:627` | used only for ordering |
| Internal tickets workbook | `internal_tickets.py:231, 287–296, 363–414` | sums and ordering by `pages_affected` |
| GitHub / Jira ticket body | `tickets.py:52` | "N page(s) affected" |
| Notifications and e-mails, schedule digests | `notify.py:69`, `schedules.py:356` | ordering, top fixes |
| Command line | `cli.py:142` | "(N pages)" |
| MCP and automation | `automation.py:116–120` | `pages_affected` |
| Dashboard and inventory | `repo/dashboard.py:18, 38`; `inventory.py:252–262` | ordering, change lists |
| Run CSV export | `export.py:142–196` | one row per example page, which is not a count. Unchanged. |
| ZIP package | `export.py:324` | contains the Excel above, so it inherits O5, with no change of its own |

The implementation record lists these as **known limitations**: these surfaces show the counted number without the
measured/projected distinction. Changing any of them needs separate approval.

### 4.4 Explicitly unchanged

* `score.compute`, weights, severity weights, `fixes.pages_affected` values, score snapshots and the 031 `explain`
  JSON.
* Ranking and ordering anywhere: they keep reading `pages_affected`.
* Crawl scope, sampling, the visit threshold, the projection rule.
* Fix identity, remaps, lifecycle and the 3.1 verification rules.
* No retention or cleanup, no report storage (C3), no technical PDF (C7), no history comparison (C8), no Reports
  panel (C9).

---

## 5. Pre-3.4 checks and strict behaviour from 3.4 onwards (D6, Option A: approved rule)

### 5.1 Which checks are "pre-3.4"

A check is **pre-3.4** if it started before migration 032 was applied:
`runs.started_at < schema_migrations.applied_at` for `'032_fix_counts.sql'`.
`schema_migrations.applied_at` already exists (`qc6/db/migrate.py:43–44`) [V], so this needs **no extra schema**.
* Every other check is **3.4 or later**. This includes a check queued before the upgrade but started after it.
* A check that started before the upgrade and was still running during it counts as pre-3.4. It was not fully
  recorded, so it is treated like the other old checks.
* The cut-off is computed in one helper (`is_legacy_check(run_id)`). All six surfaces use that helper, so they can't
  disagree.

### 5.2 Pre-3.4 checks: keep the existing number, labelled

On all six surfaces, a pre-3.4 check keeps **today's number**. It uses the historical source that each surface uses
today:

| Surface | Legacy display value (unchanged) | Count method shown | Count-evidence field (API) |
|---|---|---|---|
| O1 Problems screen | existing `fixes.pages_affected` | **"Count method not recorded"** | — |
| O2 Insights | existing `fixes.pages_affected` (and the stored 031 explanation numbers) | "Count method not recorded" | — |
| O3 Current-check PDF | existing `fixes.pages_affected` | "Count method not recorded" | — |
| O4 Past-check PDF | existing example-row count (`count(DISTINCT findings.page_url)`) | "Count method not recorded" | — |
| O5 Excel export | `Pages` = existing example-row count; `Pages Checked`, `Pages Found` and `Count Method` = "Count method not recorded" | "Count method not recorded" | — |
| O6 API | existing `pages_affected`, unchanged | — | **`counts: null`** |

* A legacy number is **never presented as verified or stored count evidence**. It is shown without "found",
  "checked", "measured" or "projected" wording, and always with "Count method not recorded".
* **No backfill and no recalculation** from incomplete evidence.

### 5.3 Checks from 3.4 onwards: strict, with no fallback

* All six surfaces read **only** the check-specific `fix_counts` record (R-5).
* **No fallback** to `fixes.pages_affected` or to the example-row count, under any condition.
* A missing record for a fix in a 3.4+ check is a **data-integrity error**. A record is required for every fix with
  findings in that check, or whose `last_seen_run` is that check.
  * The request fails with HTTP 500 and the problem type `FIX_COUNTS_MISSING`, giving the check ID and fix IDs, and
    the error is logged at error level.
  * **No partial or substituted output** is produced: no PDF, no Excel file, no list with a guessed number.
  * The API's `counts` field is **never** `null` for a 3.4+ check. `null` means pre-3.4 only, so a client can always
    tell the two apart.
* A 3.4+ check that legitimately has no fixes has no records. That is correct, not an error.

### 5.4 Other compatibility

| Case | Behaviour |
|---|---|
| Score history and 031 explanations | Unchanged |
| API clients | Only the additive `counts` field; `pages_affected` unchanged (name, type, value) |
| Rollback | Revert the code, then run the header SQL. No other table changes. |

**Excel `Pages` (D4, confirmed):**
* For 3.4+ checks, `Pages` = the number counted for the score. This intentionally corrects the column to the
  canonical count, so the value can differ from what today's code would write.
* For pre-3.4 checks, the existing values are preserved and the count method is "Count method not recorded".

## 6. Reconciliation tests (C4)

**One PostgreSQL integration module** (existing `migrated` / `pg_pool` fixtures) builds a check from fixed synthetic
input. It covers every case in constraint 6:

| Case | Input | Expected record |
|---|---|---|
| Sampled template (visits) | template of 5,000 pages, 4 distinct pages visited on desktop and mobile, problem on 3 | checked 4 · found 3 · counted 5,000 · projected (template name and size stored) |
| Fully visited template | every page of a 3-page template visited | checked 3 · found 3 · counted 3 · measured |
| Integration check | 1 page judged in a 300-page template | checked 1 · found 1 · counted 300 · projected |
| Link-target | 250 linking pages, `QC6_LINK_TARGET_SAMPLE` = 200 | found 250 · counted 250 · examples 200 · measured |
| Capped examples | fix above a lowered `QC6_MAX_PAGES_PER_FIX` | found = true count · examples = the cap |
| Crawl rule | known pages | checked = pages crawled · found = counted |
| Spot check | chosen pages | own record, measured; site-wide `pages_affected` unchanged |
| Historical check | check 1 recorded, then check 2 changes the template size and counts | check 1 outputs still show check 1's numbers (R-5) |
| Pre-3.4 check (compatibility) | a check started before 032 was applied, with no `fix_counts` rows | on each surface, the legacy value from §5.2, labelled "Count method not recorded"; API `counts: null`; numbers identical to today's code on the same data |
| 3.4+ check with a missing record (strict) | a check after 032 where one fix's record is deleted on purpose | each of the six surfaces returns `FIX_COUNTS_MISSING` (HTTP 500) naming the check and fix; no output; no fallback number |
| Boundary | a check that started before the upgrade and was still running during it; a 3.4+ check with no fixes | the first is treated as pre-3.4; the second gives normal empty output, with no error |

**Each output is checked against an independent query on the source data** (the synthetic input, `pages`, `visits`),
not against another output:

| Surface | Asserted |
|---|---|
| `fix_counts` | every field above; `pages_counted` = the `fixes.pages_affected` written in the same `apply` |
| O1 Problems screen | Playwright: the short form and full text on a projected and a measured fix; axe clean |
| O2 Insights | explanation counts = `pages_counted` of the check; area scores recomputed with `score.compute` |
| O3 / O4 PDF | `report.gather` data and the rendered HTML numbers and labels, current and `?run=N`; severity totals = sum of `pages_counted`; pages crawled = `count(pages)`; status totals = `GROUP BY http_status`; indexable count = an independent `pages` query |
| O5 Excel | read back with `openpyxl`: `Pages`, `Pages Checked`, `Pages Found` and `Count Method` per fix; summary totals |
| O6 API | the complete `counts` object (checked, found, counted, method, projection basis) for a 3.4+ check; `null` only for a pre-3.4 check; `pages_affected` identical to before |

**Cross-surface test:** for the same check, all six surfaces report the same checked, found, counted and method for
every fix.

---

## 7. Acceptance criteria

1. Every fix in a check made after 3.4 has exactly one `fix_counts` row for that check, with `pages_found ≤
   pages_counted`, and `pages_found ≤ pages_checked` where pages checked is known.
2. **Score unchanged:** `pages_counted` = `pages_affected` for every fix and check. The `score.compute` golden test
   passes unchanged, and scores on the Phase 2 and 3.2 synthetic fixtures are identical, value for value, before and
   after.
3. Projected fixes are labelled with found, checked and counted, using the approved wording, on all six surfaces.
   Measured fixes carry no projection label.
4. **Reproducibility:** past-check PDF and Excel read the record of their own check. No in-scope surface uses the
   example-row count as a page count for a check that has records.
5. **Pre-3.4 checks:** every surface shows its legacy number from §5.2, unchanged, labelled "Count method not
   recorded" and never as stored evidence. The API's `counts` field is `null`.
5a. **3.4+ checks (strict):** no surface ever falls back to `pages_affected` or the example-row count. A missing record
   gives `FIX_COUNTS_MISSING` and no output.
6. The §6 tests pass. Existing suites keep passing, including `test_report_score.py`, `test_remap_identity.py` and
   `test_v5_map.py`.
7. **Performance (constraint 5):** steady fix update at 5K and 10K synthetic pages (`scripts/bench_remap.py`) is no
   more than **10% slower** than the baseline. Method:
   * the baseline is measured on `main` (`9e7c1a9`) and the branch **on the same machine**, with the same
     PostgreSQL settings, the same seed and parameters, and a fresh database each run;
   * 3 runs each, comparing medians and reporting the spread;
   * the old 6.43 s / 12.03 s figures are context only, not the baseline.
8. Migration 032 is tested fresh, at 031, with rollback and re-apply. It is transactional and has no statement
   outside a transaction.
9. The usual gate: full backend suite on the exact tree, frontend type check and build, Playwright and axe on the
   changed screens, CI green on the exact head, no deployment.

## 8. Regression tests and mutations (constraint 7)

**Tests:**
* T1–T9 are the §6 cases, plus:
  * **T9a, pre-3.4 compatibility:** for each of the six surfaces, the legacy number equals today's code output on
    the same data, with the label and `counts: null`.
  * **T9b, strict 3.4+ behaviour:** for each of the six surfaces, a missing record gives `FIX_COUNTS_MISSING` and
    never a fallback number.
  * **T9c, boundary:** a check running during the upgrade is pre-3.4; a 3.4+ check with no fixes is not an error.
* **T10, cross-surface consistency:** all six surfaces agree for the same check.
* **T11, resumed visit stage:** same row upserted, never duplicated (R-6).
* **T12, remap or supersede after a check:** check N's record and `fix_key` stay as recorded, and history is
  readable through `superseded_by`.
* **T13, unchanged score golden test.**
* **T14, migration:** fresh, at 031, rollback, re-apply.

**The 12 planned mutations, each to be shown caught:**

| # | Mutation |
|---|---|
| M1 | Record `pages_found = n` after projection |
| M2 | `count_method` always `measured` |
| M3 | `projected` even when every template page was visited |
| M4 | Count pages checked per visit instead of per distinct page |
| M5 | Past-check PDF falls back to the example-row count |
| M6 | Excel `Pages` reads the example-row count, or `Pages Found` instead of `pages_counted` |
| M7 | Link-target `pages_found` uses the 200-row sample |
| M8 | A spot check overwrites site-wide `pages_affected` |
| M9 | The score reads `pages_found` instead of `pages_counted` |
| M10 | `fix_counts` written outside the `apply` transaction |
| M11 | Old checks crash, or show `null` instead of "Count method not recorded" |
| M12 | Duplicate count row on a resumed visit stage |

**Added for the pre-3.4 / strict rule** (on top of the 12):

| # | Mutation |
|---|---|
| M13 | A 3.4+ check with a missing record falls back to `pages_affected` |
| M14 | A 3.4+ check with a missing record falls back to the example-row count (past-check PDF or Excel) |
| M15 | `is_legacy_check` compares against the wrong time, treating new checks as legacy |
| M16 | The legacy number is labelled as measured, or the API returns a `counts` object for a pre-3.4 check |

Each mutation is reported caught or survived, with the test that caught it.

## 9. Risks

| Risk | Mitigation |
|---|---|
| The score or ranking changes by accident | R-1; T13; M9; ranking reads `pages_affected` only |
| Excel users notice `Pages` changing for new checks | §5 note; Summary sheet explains the columns; owner confirmation |
| An extra write in the hot path | One `executemany` per `apply` call; criterion 7 |
| Devices double-count visited pages | R-3; M4 |
| A hidden writer is missed | §4.1 STOP condition; code search repeated at implementation |
| Templates change size between checks | The projection basis is a snapshot per check |
| A migration problem | Additive, transactional; rollback tested (T14) |

## 10. STOP conditions (binding during implementation, once approved)

* No change to `score.compute`, weights, severity weights or the `pages_affected` computation.
* No change to crawl scope, sampling, the visit threshold or the projection rule.
* No change to fix identity, remaps or lifecycle.
* No retention, cleanup, deletion or backfill.
* No change to the §4.3 surfaces.
* No schema change other than migration 032 as described in §3. Anything else: STOP and ask.
* If another write path for counts or findings is found: STOP and report it before extending scope.
* No force-push, merge or deployment without explicit approval.

---

## 11. Owner decisions (recorded)

| # | Decision | Answer |
|---|---|---|
| D1 | Storage | **Migration 032 approved as design:** additive `fix_counts`, no existing column changes, no deletion, tested rollback |
| D2 | Outputs in scope | Problems screen, Insights, current-check PDF, past-check PDF, Excel export, API: all reading the same stored record |
| D3 | Wording | "Found on 3 of 4 pages checked · counted as 5,000 pages (all pages of the Product template)"; measured and projected clearly distinguished |
| D4 | Excel | `Pages` = number counted for the score. Added: `Pages Checked`, `Pages Found`, `Count Method`. See the §5 note. |
| D5 | Other outputs | No scope expansion. Every other surface showing these counts is listed in §4.3 as out of scope. |
| D6 | Old checks | No backfill. "Count method not recorded". Existing numbers kept. API changes additive. **Clarified as Option A**: see §5. |
| D7 | Branch | `feature/qc6-phase3-4-fix-counts` |

**Owner constraints 1–7** are reflected in: R-1 and acceptance criterion 2 (1); §2.1 and §3 (2); R-5 and criterion 4
(3); §3 (4); criterion 7 (5); §6 (6); §8 (7).

## 12. Final review conditions (recorded; to be repeated in the implementation record)

1. **API field.** The one new optional field, `counts`, carries the complete count evidence:
   * pages checked;
   * pages found;
   * pages counted;
   * count method;
   * the projection basis where it applies (template name and page count at that check);
   * plus the check ID and examples listed.

   `pages_affected` is unchanged.
2. **Historical reproducibility.** Reports use the original check's stored count record. For a 3.4+ check, a missing
   record never falls back to the latest count or to example-row totals: it is a data-integrity error (§5.3). The
   only legacy display is for pre-3.4 checks, under the Option A rule (§5.2). There it is labelled "Count method not
   recorded" and is never presented as stored evidence.
3. **Known limitations.** The ten excluded consumers in §4.3 stay explicitly documented. They may keep showing legacy
   counts. The implementation record and the PR must **not** say or imply that all QC outputs are reconciled: only
   the six surfaces in §4.2 are.

Migration, score preservation, rollback, performance, regression tests and mutation tests remain as agreed.

## 13. Final review (recorded)

**Migration boundary (approved, precise rule):**
* A check is **pre-3.4** if its `runs.started_at` is earlier than the `applied_at` recorded in `schema_migrations` for
  migration 032.
* A check is **3.4 onwards** if its `runs.started_at` is equal to or later than that timestamp.
* A check already running when 032 is applied is pre-3.4.
* **Facts checked on `9e7c1a9` [V], read-only:**
  * `runs.started_at` is `TIMESTAMPTZ`, written once, when a worker claims the check, before any processing
    (`UPDATE runs SET status = 'running', started_at = COALESCE(started_at, now())`, `qc6/workers/runner.py:23, 333`;
    `qc6/automation.py:225`).
  * `schema_migrations.applied_at` is `TIMESTAMPTZ DEFAULT now()` (`qc6/db/migrate.py:43–44`).
  * Both values come from the database server's `now()`, so they share one clock, one timezone (`timestamptz`) and
    microsecond precision. The comparison is done in SQL, never in Python, with no rounding.
* **The implementation must:**
  * keep `started_at` set at claim, before processing;
  * test the boundary exactly: `started_at` one microsecond before `applied_at`, equal to it, and one microsecond
    after;
  * treat a check with no `started_at` (never started) as having no fixes and therefore no records. That is not an
    error.

**Strict failure (approved):**
* HTTP 500, code `FIX_COUNTS_MISSING`, with the check ID and fix IDs.
* No partial report or list response.
* No fallback to legacy values for checks from 3.4 onwards.
* A new check with no fixes is valid and doesn't fail.

**Checklist (all approved):**
* historical numbers preserved, labelled "Count method not recorded", with API `counts: null`;
* new checks use only their own count records;
* a missing new-check record fails strictly;
* the migration timestamp decides compatibility;
* compatibility and strict tests on all six outputs;
* mutations M1–M16;
* the ten excluded outputs stay documented.

**Authorization:**
* Scope revision 3 is approved.
* **Implementation is not authorized.** That covers the branch, code, creating or running migration 032, tests,
  mutations, benchmarks, commits, PR, merge and deployment.
* The next step needs a separate, explicit approval.

**Next step, once implementation is separately approved** (as for 3.3):
1. Create the branch from `main` and commit this scope.
2. Implement and add tests.
3. Run the 16 mutations (the 12 planned plus M13–M16), the benchmark comparison and the full validation.
4. Open a PR and stop for review, without merging.
