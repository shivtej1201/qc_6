# Phase 3.4: post-merge review (performance and scope departures)

PR #63 (`feature/qc6-phase3-4-fix-counts`, head `dbbf4ef`) was merged into `main` on 16 Dec 2026 at 18:46 UTC as
merge commit `659e94a`. The merge adds no changes: `main`'s tree is `89ff6e8`, the tree the full suite passed on
(1508 passed, 0 failed, 0 skipped). The merge happened while this review was still running, so the review below was
done after the merge. No code was changed by it. This document records both parts of the review: the performance
review and the scope departures.

## Performance review: PR #63 at `dbbf4ef`
### 1. Pre-registered paired benchmark (protocol fixed before the runs; unmodified `bench_remap.py`; 6 ABBA blocks per size; fresh DB per run)
Metric: steady_apply_s. A = main 9e7c1a9, B = branch dbbf4ef.

| Size | A median (sd, CV) | B median (sd, CV) | Median block degradation | 90% bootstrap CI | Verdict |
|---|---|---|---|---|---|
| 5K  | 6.62 s (0.49, 7.4%) | 6.44 s (0.55, 8.4%) | -2.4% | [-9.5%, +5.1%] | PASS |
| 10K | 13.45 s (1.21, 9.2%) | 14.09 s (0.71, 5.0%) | +7.9% | [+2.7%, +11.5%] | INCONCLUSIVE |

5K block ratios: -12.7, +4.7, -4.8, -9.5, +15.0, +0.0 %. 10K block ratios: +6.4, +11.0, +9.3, -1.1, +6.5, +13.6 %.
Noise floor (same tree, same block): A vs A median 11.0% at 5K, 12.1% at 10K (max 22.4% / 27.8%).


### 2. Diagnostics (not used for acceptance)
#### 2a. Settled DB, 5 steady applies per run, 3 runs per tree per size, interleaved A B B A A B
| Size | Tree | Apply median | Range | Within-run CV | record_counts | Rest of apply | WAL per apply |
|---|---|---|---|---|---|---|---|
| 5K  | A | 6.30 s | 5.18-7.07 | 10.3% | - | 6.30 s | 50.5 MB |
| 5K  | B | 6.77 s | 5.94-7.85 | 10.1% | 0.328 s | 6.44 s | 55.5 MB |
| 10K | A | 13.46 s | 12.29-14.45 | 5.3% | - | 13.46 s | 103.4 MB |
| 10K | B | 13.49 s | 10.55-14.36 | 7.8% | 0.524 s | 12.98 s | 113.6 MB |

- record_counts = 5.2% of A at 5K, 3.9% at 10K. The rest of B's transaction is +2.3% / -3.5% against A: no difference outside noise.
- The benchmark itself is the main variance source: the same apply, repeated back to back on a settled database in one process, varies 5.2-7.1 s at 5K. A single-sample metric with a 5-10% CV cannot resolve a ~4% effect against a 10% threshold in 12 runs.
- Autovacuum (0-9 runs) and checkpoints (1-2 at 10K) differ per run. They add spread but do not explain all of it, because the settled-DB repeats are just as noisy.

#### 2b. Inside record_counts (branch tree)
| Size | Rows upserted | Read (examples_stored) | Write (unnest upsert) |
|---|---|---|---|
| 5K  | 15,050 | 0.03-0.04 s | 0.19-0.29 s |
| 10K | 30,050 | 0.06-0.09 s | 0.41-0.57 s |

The write is ~85% of the cost, at about 14-19 us per row: one row per fix, the PK index, two FK checks and WAL. It is already a single statement. Nothing is left that is wasted work. The remaining cost is the price of storing the approved evidence row. Lowering it further would mean dropping the FKs, the PK/upsert or the row-per-fix design, which are migration 032 / scope changes outside the STOP conditions.

### 3. Conclusion
- 5K: the earlier +14.9% is not reproduced. Under the pre-registered paired protocol, 5K passes (median -2.4%, upper bound +5.1%).
- 10K: INCONCLUSIVE under the rule. The added cost is about 4% (directly measured), linear in the number of fixes, with no inefficient part. The upper CI bound exceeds 10% because of benchmark variance, not because of a cost that could be removed.
- No optimisation was made, and the protocol was not rerun: there was no new head.
- **Owner decision (17 Dec 2026): the 10K result is accepted as a measured overhead of about 4%.** PR #63 had already been merged on 16 Dec 2026 (see the top of this document).

The protocol, runner and raw run data were kept outside the repository. This section reproduces the figures.

## Scope departures
None of these is accepted because the tests pass. Each item gives what PR #63 does (this is the behaviour now on
`main`), why, the options, and a recommendation. Items 2 and 5 still need the owner's explicit decision. Both were approved on 17 Dec 2026 (see the decision table).

### 1. `pages_checked` empty (NULL) for journeys
* **What:** `JOURNEY_FAILED` fixes come from `runner.py:273`, which calls `apply` without a page set, so the record
  has `pages_checked = NULL`. This is the only producer without one: coverage, saved crawl file, visits,
  integrations and JavaScript all pass one. Outputs show "Found on 1 page" (no "of N checked"), the Excel shows
  "not applicable", the API shows `null`. The scope's DDL had the column NOT NULL.
* **Options:** (a) keep NULL = not applicable; (b) store the number of journeys run (a count of journeys, not pages,
  which mixes units); (c) store 1 (the site address the finding is filed on, which says nothing about coverage).
* **Recommendation:** (a). It is the only option that doesn't record a number with the wrong meaning.

### 2. Fix whose check was deleted: shown as "Count method not recorded"
* **What:** deleting a check (`deletion.py:68`) cascades its findings and `fix_counts` rows and sets
  `fixes.last_seen_run` to NULL (`001_init.sql:174`, ON DELETE SET NULL). The fix stays open with its
  `pages_affected`. PR #63 shows that number with the pre-3.4 label instead of failing.
* **Concern:** for a fix last counted from 3.4 onwards, this displays `pages_affected` without a record. That is a
  narrow exception to "no fallback", and the label wrongly suggests the check predates 3.4.
* **Options:**
  * (a) keep as is;
  * (b) raise `FIX_COUNTS_MISSING`. One deleted check would then break the Problems screen, Insights and the
    current report for the site until the next check;
  * (c) show the latest remaining record of another check. Its number can differ from the score input, which breaks
    reconciliation;
  * (d) keep the behaviour but use a distinct, accurate label, e.g. "Count evidence deleted with check", with the
    API's `counts` null plus a reason field.
* **Recommendation:** (d). This is a wording and API addition (no schema change) and would need your approval as a
  scope change.

### 3. V5 imports classified as pre-3.4
* **What:** `import_v5.py:96` sets `runs.started_at` (and `created_at`) to the V5 job's original time. A V5 check
  imported after the upgrade therefore has `started_at < applied_at` and is pre-3.4 by the approved rule. Records
  *are* written for it (the import goes through `coverage.apply`), but they are ignored, and the outputs say
  "Count method not recorded".
* **Options:**
  * (a) keep. The rule stays one simple comparison and imports are labelled conservatively;
  * (b) set `started_at` to the import time. This changes check chronology (previous-check comparisons, trends),
    which is out of scope;
  * (c) treat a check as 3.4+ when records exist. This weakens the strict rule: a 3.4+ check with all its records
    missing would look like a legacy one (the M13 failure mode);
  * (d) mark imported checks with an import timestamp. That needs a schema change other than 032, which is a STOP
    condition.
* **Recommendation:** (a), documented. Import is a one-time migration path; (b)–(d) each break an approved
  constraint.

### 4. Ten output surfaces not reconciled
* **What:** these keep showing `pages_affected` without the measured/projected label: Looker feed, SMT report,
  internal tickets workbook, GitHub/Jira ticket body, notifications/e-mails/digests, CLI listings, MCP/automation
  listings, dashboard/inventory, the run CSV detail rows and the ZIP (scope §4.3). This was approved as D5. For 3.4+
  checks the *number* agrees with `pages_counted` (they are the same value); only the label is missing.
* **Risk:** the surfaces that leave the product carry a projected number as if measured, e.g. "5,000 pages
  affected": the ticket body, e-mails and the Looker feed.
* **Recommendation:** keep out of 3.4 as approved. Propose a follow-up stage, prioritising the ticket body,
  notifications and e-mails, and the Looker feed (which has an external schema, so it needs its own decision).

### 5. Ordering of the past-check PDF and the Excel problem table
* **What:** before 3.4 both were ordered by severity, then the example-row count, which was also the number shown.
  PR #63 orders 3.4+ checks by severity, then the number now shown (`pages_counted`, equal to that check's
  `pages_affected`), then id. Pre-3.4 checks keep the old order. Scope §4.4 says ordering keeps reading
  `pages_affected`. These two outputs never read it before, so this is a visible change that wasn't explicitly
  approved.
* **Example:** a projected 5,000-page fix with 3 example rows used to sit below a 250-page link fix; now it sits
  above it, matching the numbers in the table.
* **Options:** (a) keep: order follows the displayed number; (b) revert to the example-row order. The table would
  then look unsorted (5,000 listed below 250).
* **Recommendation:** (a). It needs your explicit approval.

### Also recorded in the implementation record (lower risk)
* The measured wording says "pages checked" for crawl rules, not "pages crawled".
* The CSV, ZIP, workbook and CLI/MCP file exports share the Excel rows and the strict error.
* `PATCH /fixes/{id}` returns no `counts`.

### Decision status

| # | Departure | Behaviour on `main` | Recommendation | Owner decision |
|---|---|---|---|---|
| 1 | `pages_checked` NULL for journeys | NULL, shown as "not applicable" | keep | pending |
| 2 | Fix whose check was deleted | `pages_affected` with "Count method not recorded" | (d) distinct label + API reason field (scope change) | **approved (17 Dec 2026): option (d)**; implementation needs its own scope and authorization |
| 3 | V5 imports classified pre-3.4 | pre-3.4 by the approved rule | keep, documented | pending |
| 4 | Ten surfaces not reconciled | unchanged, `pages_affected` without the label | keep out of 3.4; follow-up stage | pending |
| 5 | Past-check PDF / Excel ordering | by the number shown (`pages_counted`) | keep | **approved (17 Dec 2026): keep**; no change |
