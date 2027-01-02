# QC V6 Quick Reference

## Keys
**Ctrl+K** or **/**: jump to any screen, fix or page.

## Fix statuses
| Status | Set by | Next |
|---|---|---|
| Open | QC | give it an owner |
| In progress | person | make the change |
| Fixed, waiting for a check | person | the next check confirms |
| Verified | **QC only** | done; comes back as *Back again* if found again |
| Won't fix | person (with a reason) | can be reopened |
| Back again | QC | treat as P1 at least |
| Superseded | QC | history only: replaced by more specific fixes |

## Priority (kept apart from severity)
| P0 | critical; or high and about indexing |
|---|---|
| P1 | high; or medium on ≥ 10 pages and ≥ 10 % of the check |
| P2 | medium |
| P3 | low |
| P4 | observation, never scored |

## Workbook statuses
PASS · FAIL (critical / high) · WARNING (medium) · REVIEW (low, or look at it) · INFO (optional) ·
N/A · MISSING · EMPTY · NULL (no H1) · NOT RECORDED. **Only PASS is a pass.**

## Basis (workbook)
**Measured**: a measurement against a threshold · **Rule-based**: a definite check of the content ·
**Heuristic**: a likely sign; a person confirms.

## Image QC
QC's verdict: **Confirmed by QC** / **Needs manual review** (never a confirmed defect).
Your decision: Confirmed by a person · False positive · Intentional · Needs review · Resolved (waiting for a check).
Bulk: up to 200, all or nothing, with one note.

## Analyse a workbook in this order
24 Reconciliation (all *Matches*?) → 23 Rule Coverage → 20 Pareto → 21 Root causes (confirmed first) → 16 Fix
Priority → 22 Pivot for the report.

## Never
- report *Needs manual review*, *Heuristic*, N/A or *Not checked* as a confirmed defect or a pass;
- set a fix to Verified by hand (you can't), or close a ticket by hand;
- put a password, key or token in a ticket, note or report;
- set `QC6_ALLOW_PRIVATE_TARGETS=true` on a real server;
- merge a stacked PR into anything but `main` without checking it reached `main`.

## Defaults worth knowing
12 requests a second (Standard) · 6 visitors · up to 300,000 pages · browser sample up to 25 pages per template ·
evidence cap 500 MB · metrics kept 90 days · app at http://127.0.0.1:8003.
