# Phase 3.3 — Superseded fix hygiene: scope

| | |
|---|---|
| **Status** | **Approved by the owner on 16 Dec 2026**, with Q1–Q4 answered (section 12). Implementation authorized up to a reviewable PR; no merge or deployment without explicit approval. |
| **Baseline** | `main` at `47aad902a1f3bd350ce903c61257f4cea94a0fc6` (Phases 1, 2, 3.1 and 3.2 merged) |
| **Gap** | G4 of the Phase 3 proposal; Phase 2 validation report, limitation lines 97–98 |
| **Decisions** | Owner decisions D1–D10, 16 Dec 2026 (section 2) |
| **Branch** | `feature/qc6-phase3-3-superseded-fix-hygiene` (from `47aad90`) |

**Provenance.** This scope was built from `PHASE_3_3_SCOPE_RECONSTRUCTION_DRAFT.md` and the owner's decisions on it.
The reconstruction draft is not an approved proposal. It will **not** be committed or presented as one (D9).

---

## 1. Problem

Phase 2 added the `superseded` status. A superseded fix is a legacy fix that has been replaced by one or more
specific fixes. It is history only, and its status can never move (`qc6/domain/fixes.py:49`).

The status is protected, but the other write paths are not. On `main` a superseded fix can still:
* get a new **owner**, or be unassigned;
* get a **ticket link**;
* get a **comment**;
* get a GitHub or Jira **ticket** created for it;
* receive an **AI-draft approval**, which adds a comment.

These paths are reached through the API, the command line and the MCP server. The UI hides the actions, so this only
happens through those other clients.

---

## 2. Owner decisions (16 Dec 2026)

| # | Decision |
|---|---|
| D1 | Phase 3.3 is superseded-fix hygiene only (Option A). |
| D2 | Block new comments. Existing comments stay as read-only history. Block AI-draft approval. |
| D3 | Refuse with HTTP 409 Conflict. Name the superseded fix and its successor fix or fixes, using the existing error conventions. If no successor can be found, still return 409 with a clear explanation. No partial writes before the refusal. No GitHub or Jira call for a refused ticket request. |
| D4 | The same guards apply to the API, the service operations behind the UI, the automation layer, the command line and the MCP server. |
| D5 | Keep existing owners, ticket links, ticket keys, comments and supersession history exactly as they are. |
| D6 | Retention is deferred to the later large-site data stage. |
| D7 | Rule effort classes don't apply here; deferred to C6. |
| D8 | No commitment to, or order for, the remaining backlog. Each later stage needs its own approval. |
| D9 | Commit this scope under `docs/implementation/`. Update the out-of-date phase table: Phases 1, 2, 3.1 and 3.2 merged; Phase 3.3 "in progress" only once implementation actually begins. |
| D10 | Gates: full suite, CI on the exact head, frontend type check and build, and targeted mutation testing. |

---

## 3. Every write path to a fix, on `main`

I traced every statement that changes a fix's owner, ticket fields or status, or adds a comment event. Each path is
either **guarded** in Phase 3.3 or **exempt**, with the reason.

### 3.1 User-facing paths: guarded

| # | Entry point | Change it makes | Protection today | Phase 3.3 |
|---|---|---|---|---|
| W1 | `PATCH /api/v2/fixes/{id}` (`qc6/api/app.py:648`) → `services.update_fix` (`qc6/services.py:83`) | status | refused (`can_move`) | keep, plus the new 409 (B4) |
| W2 | same | owner / unassign | none | **block** (B2) |
| W3 | same | comment | none | **block** (B5) |
| W4 | same | `ticket_url` | none | **block** (B3) |
| W5 | `POST /api/v2/fixes/{id}/ticket` (`app.py:664`) | claims `ticket_key`, calls GitHub or Jira, sets `ticket_key` and `ticket_url` | only "already has a ticket" | **block before the claim and before any external call** (B1) |
| W6 | `PATCH /api/v2/ai/{sid}` with `status = approved` (`app.py:1858–1878`) | updates the `ai_suggestions` row, then adds a comment through `update_fix` | none | **block before the `ai_suggestions` update**, so nothing is half-written (B5) |
| W7 | `automation.update_problem` (`qc6/automation.py:127–158`), used by the command line (`qc6/cli.py:150`) and MCP tool `update_problem` (`qc6/mcp_server.py:47, 81`) | status / owner / comment / `ticket_url` through `update_fix` | status only | **block**, with the same information as the 409 (B6) |
| W8 | `POST /api/v2/fixes/{id}/ai` (`app.py:1701`): generate an AI draft | fetches the page, calls the AI model, stores an `ai_suggestions` draft | none | **block before the page fetch and the model call** (Q1, B12) |
| W9 | `POST /api/v2/fixes/{id}/recheck` (`app.py:3011`): "check this fix now" | starts a spot check that sends requests to the site | none | **block before any request to the site** (Q2, B13) |

### 3.2 Paths added by the owner's answers

W8 and W9 were listed here as A1 and A2 in the draft of this scope. The owner chose to block both (Q1, Q2), so they
are now guarded paths in 3.1. AI-draft **rejection** stays allowed (Q3): it writes only the `ai_suggestions` row and
never changes the fix.

### 3.3 System paths: exempt, left unchanged

| Path | Why it stays as it is |
|---|---|
| Ticket sync (`app.py:810–825`; `qc6/repo/tickets.py:27–30`) | It only selects fixes in `open` or `in_progress`, so it never touches a superseded fix. A test pins this (T9). |
| Remap apply and rollback (`qc6/remap.py`) | This is the supersession mechanism itself. Rollback restores the earlier status by design (`remap.py:306–312`). Changing it would change supersession history (excluded). |
| `close_run` and the analysis workers | They already skip superseded fixes (`analysis.py:313`). |
| `pages_affected` refresh (`qc6/crawl_file.py:215`) | A computed column, not a user mutation. |
| Activity deletion (`qc6/deletion.py:73, 95`) | It only *reads* comments and ticket links, to decide whether something can be deleted. |

If implementation finds a write path that isn't in 3.1, 3.2 or 3.3, that is a **STOP condition** (section 10).

---

## 4. Required behaviour

| # | Requirement |
|---|---|
| B1 | **Ticket creation refused.** No change to `ticket_key` (no `'creating'` claim) and no call to GitHub or Jira. No `fix_events` or `audit_log` row. |
| B2 | **Owner assignment and unassignment refused.** |
| B3 | **Ticket link changes refused.** |
| B4 | **Status changes refused, as today.** The refusal now uses the 409 contract in section 5, not the generic "can't move" message. |
| B5 | **New comments and AI-draft approval refused.** On approval, the `ai_suggestions` row stays as it was (status, `final`, decided by). |
| B6 | **Automation, command line and MCP refused the same way.** `AutomationError` carries the same fix ID, successor IDs and explanation. The command line and MCP server already show `AutomationError` messages (`cli.py:162`, `mcp_server.py:112–113`); that handling is unchanged. |
| B7 | **No partial writes.** In `update_fix` the check runs after the existing `SELECT … FOR UPDATE` and before any `UPDATE`, `fix_events` or `audit_log` write. A request that changes several fields, for example status and comment together, is refused as a whole. |
| B8 | **Concurrency.** The ticket claim (`repo.update_fixes_for_create_ticket`) also requires `status <> 'superseded'`, so a fix superseded between the first check and the claim is still refused. The AI-approval check and the `ai_suggestions` update follow the same rule: if the fix is superseded at the moment of the write, nothing is written. |
| B9 | **History kept.** Existing owner, `ticket_url`, `ticket_key`, comments, `superseded_by`, `fix_remaps` and `fix_events` are never changed. `GET /api/v2/fixes/{id}` and the history views return exactly what they return today. |
| B10 | **Other fixes unaffected.** Every status other than `superseded` behaves exactly as today, for every field and entry point. |
| B11 | **UI unchanged.** `web/src/views/Fixes.tsx` already hides actions on superseded fixes (lines 134–135). |
| B12 | **AI-draft generation refused** before the page is fetched or the model is called; no `ai_suggestions` row is written. |
| B13 | **"Check this fix now" refused** before any check is created or any request is sent to the site. |
| B14 | **AI-draft rejection allowed** for a superseded fix: only the `ai_suggestions` row changes; the fix, `fix_events` and `audit_log` are unchanged. |

---

## 5. Error contract (D3)

The existing error handler (`app.py:~137–143`) is reused unchanged. It returns `application/problem+json` with
`title`, `detail`, `status`, `code` and `request_id`, and passes extra fields through, as the existing 409 for a busy
check does (`_start_problem`, `app.py:121–127`, with `busy_run` and `busy_status`).

```json
{
  "title": "This fix was replaced",
  "detail": "Fix #123 was superseded by more specific fixes and is kept as history only. Make changes on fix #456 or #457.",
  "status": 409,
  "code": "FIX_SUPERSEDED",
  "request_id": "…",
  "fix_id": 123,
  "successor_ids": [456, 457]
}
```

**How successors are found** (read-only):
1. Use `fixes.superseded_by` when it is set (exactly one successor).
2. Otherwise, use `successor_ids` from the fix's latest `fix_remaps` row with `kind = 'superseded'` and
   `rolled_back_at IS NULL`.
3. If neither gives a successor, return `successor_ids: []`, with a detail saying no successor was recorded and the
   fix is kept as history only. It is still a 409.

The `code` is set explicitly to `FIX_SUPERSEDED`, so it doesn't depend on the wording of the title.

---

## 6. Existing data: read-only count (D5)

**Where.** The local throwaway PostgreSQL 16 server in this development container: 127.0.0.1:5440, data directory
`/tmp/pgtest/data`. It holds **54 databases, all made by test suites and benchmarks during development** (Phase 1 to
3.2 test runs, merge checks, mutation runs and benchmarks). Three of them predate migration 030 and have no
supersession data.

**Not production.** No production or staging database is reachable from this container, so **the counts below don't
describe real user data.**

**How.** Each query ran inside `BEGIN READ ONLY … ROLLBACK`. Nothing was written.

| Measure | Range across the 51 databases with migration 030 | Notes |
|---|---|---|
| Superseded fixes | 0–87 per database (0 in 22 databases) | All come from Phase 2 remap fixtures: reasons `collision`, `merge`, `split` |
| …with an owner | 0–6 | non-zero in 5 databases (`qc6_p2`, `v5map`, `g9`, `g12`, `g16`) |
| …with a ticket link or ticket key | 0–6 | the same 5 databases |
| …with comments | **0 in every database** | |
| …with several successors (latest remap row has more than one `successor_ids`) | 0–7 | splits |
| …with no recorded successor (`superseded_by` NULL and no successor IDs) | 0–1 | non-zero in 8 databases |

Example, the Phase 2 development database `qc6_p2`:
* 102 fixes, 25 superseded (62 remap rows, all dated 13 Dec 2026);
* 6 with an owner, 6 with a ticket, 0 with comments;
* 19 with `superseded_by`, 6 with several successors, 0 with none.

**What this tells us.** Every case the contract must handle occurs in the test data:
* superseded fixes that already have an owner or ticket (kept unchanged, B9);
* several successors;
* no successor (an empty `successor_ids` list).

**Before any production rollout:** the same read-only queries should be run on a production copy chosen by the
owner. They are in section 13.

---

## 7. Out of scope

* Retention or removal of superseded fixes (D6).
* Any migration, schema change or data change, including clearing existing owners or tickets (D5).
* Any change to the crawler, engine, sampling, crawl depth or discovery.
* Any change to `score.compute`, weights, severity weights or `qcv6-health-2.0`.
* Any change to SSRF, robots.txt, redirect or rate-limit protections.
* Fix identity, `fix_key`, the remap or rollback mechanism, or supersession history.
* UI changes (B11).
* Backlog items C2–C12 from the reconstruction draft (D8).

---

## 8. Tests (D7 of the owner's list: every write endpoint and automation action)

New file: `tests/test_superseded_hygiene.py`, PostgreSQL integration tests plus API tests in the style of
`tests/test_api.py`.

**Setup:**
* A superseded fix with one successor (`superseded_by` set).
* A superseded fix with two successors (split; `superseded_by` NULL).
* A superseded fix with no recorded successor.
* Each one already carries an owner, a ticket link, a ticket key and one comment.
* Control fixes in `open`, `in_progress`, `fixed_pending_check`, `verified` and `wont_fix`.

| # | Test |
|---|---|
| T1 | `PATCH` owner, unassign, comment, `ticket_url` and status, one at a time and combined: each gives a 409 with `code = FIX_SUPERSEDED` and the right `fix_id` and `successor_ids`. The fix row, `fix_events` and `audit_log` are unchanged (row counts and contents compared before and after). |
| T2 | `POST …/ticket` gives a 409. The ticket client is stubbed and asserted **never called**. `ticket_key` and `ticket_url` are unchanged. |
| T3 | Ticket claim race: the fix is made superseded after the endpoint's first check but before the claim (by calling the claim directly). The claim returns nothing, and no external call happens. |
| T4 | AI-draft approval for a superseded fix gives a 409. The `ai_suggestions` row (status, `final`, decided by) and `fix_events` are unchanged. AI-draft rejection is T14. |
| T5 | `automation.update_problem` with each field raises `AutomationError` with the same IDs and explanation, and nothing is written. |
| T6 | MCP `update_problem` and the command line `problem` update show the refusal text; nothing is written. |
| T7 | Successor resolution: one successor, several, none (empty list plus explanation), and a rolled-back remap row is ignored. |
| T8 | Every control fix: the same requests succeed exactly as today (status moves allowed by `can_move`, owner, comment, ticket, AI approval). |
| T9 | Ticket sync with a superseded fix that has a ticket key: not selected, unchanged, no error. |
| T10 | Existing data kept: owner, ticket and comments on superseded fixes are unchanged after every refused request, and `GET /api/v2/fixes/{id}` returns them. |
| T12 | AI-draft generation for a superseded fix gives a 409; the page fetcher and the model are stubbed and asserted never called; no `ai_suggestions` row. |
| T13 | "Check this fix now" for a superseded fix gives a 409; the spot-check starter is stubbed and asserted never called; no run is created. |
| T14 | AI-draft rejection for a superseded fix succeeds and changes only the `ai_suggestions` row. |
| T11 | Remap rollback still restores a superseded fix (no regression in `qc6/remap.py`). The existing Phase 2 suites cover this and must pass unchanged. |

Existing suites must pass **without edits**: `test_remap_identity.py`, `test_v5_map.py`, `test_fix_verification.py`,
`test_report_score.py` and `test_api.py`. New cases may be added beside them.

---

## 9. Mutation testing (D10)

The same approach as Phase 3.1: a script applies one change at a time, runs the targeted tests, and requires each
mutation to be **caught**. Planned mutations:

| # | Mutation | Must be caught by |
|---|---|---|
| M1 | Remove the superseded check in `update_fix` | T1, T5, T6 |
| M2 | Move the check after the owner update | T1 (no partial write) |
| M3 | Move the check after the `audit_log` insert | T1 |
| M4 | Check only status changes (today's behaviour) | T1 owner, comment and ticket-link cases |
| M5 | Remove the endpoint check in `create_ticket` | T2 |
| M6 | Move the `create_ticket` check after the claim | T2 (`ticket_key` unchanged) |
| M7 | Call the ticket client before the check | T2 (stub never called) |
| M8 | Remove `status <> 'superseded'` from the claim | T3 |
| M9 | Remove the AI-approval check | T4 |
| M10 | Update `ai_suggestions` before the check | T4 (row unchanged) |
| M11 | Skip the guard in `automation.update_problem` by catching and ignoring the refusal | T5, T6 |
| M12 | Return 400 or 422 instead of 409 | T1, T2, T4 |
| M13 | Drop `successor_ids`, or always return `[]` | T7 |
| M14 | Ignore `rolled_back_at` in successor resolution | T7 |
| M15 | Apply the guard to every status (over-blocking) | T8 |
| M16 | Allow comments on superseded fixes | T1 comment case |
| M17 | Ticket sync starts selecting superseded fixes | T9 |
| M18 | Remove the AI-draft generation guard | T12 |
| M19 | Fetch the page before the AI-draft guard | T12 (fetcher never called) |
| M20 | Remove the "check this fix now" guard | T13 |
| M21 | Block AI-draft rejection too (over-blocking) | T14 |

Any mutation that survives is either fixed with a better test, or reported as redundant code with a reason, as in
Phase 3.1.

---

## 10. Acceptance criteria and STOP conditions

### Acceptance

1. B1–B14 hold, shown by T1–T14.
2. All mutations M1–M21 are caught, or a survivor is explained and accepted by the owner.
3. The full backend suite passes on a fresh database, run on the exact tree that is committed (`git add -A` then
   `git write-tree` before the run). No failures; any skip is explained.
4. Frontend type check and production build pass, with `web/dist` unchanged.
5. CI is green on the exact PR head.
6. The diff touches only:
   * the guard sites in `qc6/services.py`, `qc6/api/app.py`, `qc6/repo/fixes.py` and `qc6/automation.py`;
   * a small read-only helper for successor resolution;
   * tests;
   * documentation (section 11).

   No migration file, and no change under `engine/`, `qc6/workers/` or `qc6/domain/score.py`.

### STOP: report to the owner, don't work around

* Any migration, schema change or data change turns out to be needed.
* A write path to a fix is found that isn't listed in section 3.
* An existing test would need editing, beyond adding new cases.
* A non-superseded fix behaves differently in any test.
* Any change is needed to the crawler, engine, sampling, crawl depth or discovery, to `score.compute` or the
  weights, or to the SSRF, robots.txt, redirect or rate-limit code.
* Any change is needed to remap, rollback or fix identity.
* Anything from the backlog, or anything out of scope, becomes necessary.

### General rules

* Push only to the agreed branch.
* Never force-push.
* No merge or deployment without explicit owner approval.
* No later stage started.

---

## 11. Documentation changes (D9), made during implementation

1. **This file**, committed as `docs/implementation/PHASE_3_3_SUPERSEDED_FIX_HYGIENE_SCOPE.md`: the first commit on
   the branch, with this approval recorded at the top.
2. **The phase table** at the top of `IMPLEMENTATION_STATUS.md` (lines 3–13) is updated in the same first commit:

   | Phase | Status |
   |---|---|
   | 1 | merged (PR #58, `65c6355`) |
   | 2 | merged (PR #59, `0c6cc4c`) |
   | 3.1 | merged (PR #60, `2d176bd`) |
   | 3.2 | merged (PR #61, `47aad90`) |
   | 3.3 | in progress (from the first implementation commit) |
   | Later stages | not started; each needs separate approval |

3. **A Phase 3.3 section** at the end of `IMPLEMENTATION_STATUS.md`: what changed, tests, mutation results,
   limitations.
4. The historical Phase 2 validation report is **not edited**. Closing its limitation lines 97–98 is recorded in
   `IMPLEMENTATION_STATUS.md`.
5. The reconstruction draft stays outside the repository.

---

## 12. Owner answers (16 Dec 2026)

| Question | Answer |
|---|---|
| Q1. Generate an AI draft for a superseded fix? | **Block** before fetching the page or calling the model (W8, B12). |
| Q2. "Check this fix now" for a superseded fix? | **Block** with 409 before any request to the site (W9, B13). |
| Q3. Reject an existing AI draft? | **Allow**: it doesn't modify the superseded fix (B14). |
| Q4. Branch name | `feature/qc6-phase3-3-superseded-fix-hygiene` |

**Data counts.** The counts in section 6 come from throwaway development databases. They are useful for test coverage
only and must not be used to infer how many real users or fixes are affected.

## 13. Appendix: the read-only count queries

```sql
BEGIN READ ONLY;
SELECT count(*)                                                                   AS superseded,
       count(*) FILTER (WHERE owner_id IS NOT NULL)                               AS with_owner,
       count(*) FILTER (WHERE ticket_url IS NOT NULL OR ticket_key IS NOT NULL)   AS with_ticket,
       count(*) FILTER (WHERE EXISTS (SELECT 1 FROM fix_events e
                                      WHERE e.fix_id = f.id AND e.kind = 'comment')) AS with_comments,
       count(*) FILTER (WHERE superseded_by IS NOT NULL)                          AS one_successor,
       count(*) FILTER (WHERE (SELECT max(cardinality(r.successor_ids)) FROM fix_remaps r
                               WHERE r.fix_id = f.id AND r.rolled_back_at IS NULL) > 1) AS several_successors,
       count(*) FILTER (WHERE superseded_by IS NULL AND COALESCE(
                               (SELECT max(cardinality(r.successor_ids)) FROM fix_remaps r
                                WHERE r.fix_id = f.id AND r.rolled_back_at IS NULL), 0) = 0) AS no_successor
FROM fixes f
WHERE status = 'superseded';
ROLLBACK;
```
