# Website Intelligence — WI-7: component problems with fix tracking (not scored)

Component results now become problems in **Problems**. Each has the usual lifecycle: open → fixed (pending check)
→ verified, and it can be assigned, ticketed and planned with `PUT /api/v2/fixes/{id}/plan`.

They are **not scored**. The `WI_` prefix is excluded from the health score (owner decision D4,
`qc6.domain.score_scope`). The Components screen and the workbook show the separate WI score instead. A test
recomputes the check's health score without the `WI_` fixes and gets the same value.

| Rule | Severity | Raised when | Confirmed fixed only when |
|---|---|---|---|
| `WI_COMPONENT_MISSING` | medium | a required component is **Missing** on a page where it is expected | the component is decided on every page the fix was last found on: found, or not expected there |
| `WI_COMPONENT_BROKEN` | high | the component's interaction failed, or a forbidden component is on the page | the same interaction **ran** on those pages and worked (or the forbidden component is gone) |
| `WI_DATA_MISMATCH` | high | a price / EMI amount differs between its sources, or a value inside the component doesn't hold together (WI-9: EMI vs price, tenure and rate; the component's price vs the page's; a tenure the API doesn't offer) | two or more sources were compared, or a value check ran, on those pages and every one agrees |
| `WI_DATA_MISSING` | medium | a value the definition marks required is not shown in the component (WI-9) | the component was found on those pages and every required value was read |

* **One fix per rule and component.** The subject is the component key, and the pages are the pages where the
  problem was found.
* **Severity is fixed per rule**, and a missing component is medium, not critical. The component's own
  priority and owner team are carried in each finding's evidence.

## Never confirmed fixed without evidence

A fix that this check didn't see is confirmed fixed only from evidence about **that component on those pages**.
Otherwise it is **held**: it gets an `unverified` event with the reason `component_not_verified`, and it stays open.
For example:

* **Browser views off or unavailable.** A component absent from the server HTML is Not verified, not Missing, so a
  missing-component fix is held. A broken-interaction fix is held too, because the click did not run.
* **One price source only.** The comparison wasn't made, so a mismatch fix is held.
* **Component no longer defined.** The fix is left unchanged.

The real-check test runs the same fixture shop three times:

1. The first check finds the three problems.
2. With browser views off, the missing-component and broken-interaction fixes are held; the price mismatch is still
   found from the server HTML and its structured data.
3. Once the site is repaired, all three fixes are verified.

## Registration

* `qc6/domain/rules.py`: the three rules.
* `qc6/domain/rule_checkers.py`: the `wi_components` checker, with the evidence it needs. `RULE_CHECKER_MAP.md` is
  regenerated.
* `qc6/components.py`: shown under "Website components".
* The producer is `qc6/wi/findings.py` (`decided()`, `value()`), with `wi_stage.record_fixes`. It uses the same
  `apply()` and `close_run()` as the JavaScript stage, restricted to the three rules.
