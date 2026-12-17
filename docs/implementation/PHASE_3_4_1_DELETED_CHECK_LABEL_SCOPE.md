# Phase 3.4.1: count label for fixes whose check was deleted (approved scope)

| | |
|---|---|
| **Decision** | Owner approved departure 2, option (d), on 17 Dec 2026 (`PHASE_3_4_POST_MERGE_REVIEW.md`) |
| **Base** | `main` at `659e94a` (Phase 3.4 merged) |
| **Status** | Approved by the owner on 17 Dec 2026, including the label in section 2; implementation authorized up to opening the PR (no merge, no deployment) |

## 1. Problem
Deleting a check (`deletion.delete_check`) does three things:
* it cascades the check's findings and `fix_counts` rows;
* it sets `fixes.last_seen_run` to NULL (FK `ON DELETE SET NULL`, `001_init.sql:174`);
* it leaves the fix open, with its `pages_affected`.

`fix_counts.lookup` treats a NULL check id like a pre-3.4 check. So every output shows "Count method not recorded",
and the API returns `counts: null`. That label says the check predates 3.4, which is wrong.

Both fix inserts (`analysis.apply` and `crawl_file.open_file`) always set `last_seen_run`. So a NULL value means
exactly one thing: the last check that counted the fix was deleted.

## 2. One correction to the approved wording (needs confirmation)
After deletion, the system can no longer tell whether the deleted check was pre-3.4 (it never had evidence) or 3.4+
(its evidence was deleted). The `runs` row and its `started_at` are gone. The recommended label, "Count evidence
deleted with check", would be wrong for a fix whose deleted check was pre-3.4.

**Proposed label:** **"Count method unavailable (check deleted)"**. It is accurate in both cases.

## 3. Change
* **Read rule (`qc6/fix_counts.py`):**
  * new constant `CHECK_DELETED = "Count method unavailable (check deleted)"`;
  * `lookup` returns a distinct sentinel for a NULL check id, instead of `LEGACY`;
  * `text`, `short` and `method` render the new label for it: "1,240 pages · Count method unavailable (check
    deleted)" and "1,240 · Count method unavailable (check deleted)".
  * The number shown stays `fixes.pages_affected`, as today. There is no other number: the score input for that fix
    is unchanged.
* **API (O6: fixes list, fix detail):**
  * `counts` stays `null` for both cases, so existing clients are unaffected;
  * new field `counts_status`: `"recorded"` (counts present), `"not_recorded"` (pre-3.4) or `"check_deleted"`.
  * Frontend type: `counts_status?: "recorded" | "not_recorded" | "check_deleted"`.
* **Problems screen (O1):** the list cell, detail and board card use the new label when
  `counts_status === "check_deleted"`, in words (never colour alone).
* **Insights (O2):**
  * the backlog total is unchanged;
  * new per-severity field `pages_check_deleted`; these pages move out of `pages_not_recorded`;
  * the tooltip names both;
  * the score explanation uses the new label for a named fix in this state.
* **Current-check PDF (O3):** the method line and the "Pages =" note use the new label where it applies.
* **Not affected:**
  * the past-check PDF and the Excel / CSV / ZIP export (O4, O5): they need an existing check, and a deleted check
    can't be requested;
  * the ten §4.3 surfaces, which stay out of scope.

## 4. Unchanged (STOP conditions)
* `score.compute`, weights and `pages_affected`;
* the strict 3.4+ rule: an existing 3.4+ check that is missing a record still raises 500 `FIX_COUNTS_MISSING`;
* the pre-3.4 rule and its label;
* deletion behaviour and the FKs;
* fix identity, remaps and lifecycle;
* no migration and no schema change.

## 5. Tests
Added to `tests/test_fix_counts.py` and the e2e test:
* a 3.4+ check is deleted: the fix shows the new label on O1 (list, detail, board), O2 (backlog split, explanation),
  O3 and the API (`counts: null`, `counts_status: "check_deleted"`). The number is `pages_affected`, and the score is
  unchanged;
* a pre-3.4 check is deleted: same label;
* a pre-3.4 check that still exists keeps "Count method not recorded" and `counts_status: "not_recorded"`;
* a 3.4+ check with a record gives `counts_status: "recorded"`;
* a 3.4+ check missing a record still returns 500 `FIX_COUNTS_MISSING`, so the new branch can't swallow it;
* the existing test `a deleted check reads as not recorded` is updated to the approved new behaviour. It is the only
  expectation that changes.
* **Mutations** (all must be caught):
  * NULL check id mapped back to `LEGACY`;
  * `counts_status` hard-coded to `not_recorded`;
  * the Insights split dropped, so pages are counted twice or lost;
  * the new branch applied to an existing 3.4+ check missing a record;
  * the UI ignoring `counts_status`.
* Full backend suite, frontend build and tests, and the e2e and axe checks, all on the exact tree before the PR.

## 6. Steps once authorized
1. Branch from `main`.
2. Commit this scope.
3. Implement.
4. Run the tests and mutations.
5. Open a PR to `main` and stop. No merge or deployment.
