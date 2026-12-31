# Website Intelligence — WI-1: foundation

The parts every later phase uses (`WI_0_ARCHITECTURE_AUDIT.md`, the WI-1 plan). Nothing in this step crawls,
opens a browser or produces findings: those start in WI-2. The health score, its weights, rule semantics and fix
identity are not touched.

## What is added

| Part | Where | What it does |
|---|---|---|
| Status model | `qc6/wi/status.py` | The nine statuses and how one is derived for a component on a page |
| Component definitions | `qc6/wi/components.py`, site settings key `components` | Validation, the 20 built-in types, page matching, the auto-lead flag, YAML / JSON import and export |
| Redaction | `qc6/wi/redact.py` | What may be kept from an observed API payload or page value |
| WI weights and score | `qc6/wi/weights.py` | The Website Intelligence score, kept apart from the health score |
| Plan fields | `qc6/wi/plans.py`, table `wi_plans` | Priority, owner team, sprint, effort and verification gate for a fix |
| Storage | migration `034_website_intelligence.sql` | `wi_observations`, `wi_api_calls`, `wi_plans` (additive; rollback in the file) |
| API | `qc6/api/app.py` | See below |

## Statuses

The statuses are `PRESENT`, `NOT_PRESENT`, `BROKEN`, `DATA_MISMATCH`, `NOT_VERIFIED`, `UNKNOWN`, `NOT_APPLICABLE`,
`FIXED_PENDING_RETEST` and `VERIFIED_FIXED`.

A component is looked for in four views:

* `ssr`: the server HTML;
* `dom`: the DOM after load;
* `hydrated`: the DOM after the page's scripts settle;
* `visible`: on screen.

How a status is decided:

* **Missing evidence is never a pass.** A component that is absent from the views that were observed, while a view
  that decides it was not observed (no browser, page not sampled, timed out), is `NOT_VERIFIED`. It is not
  `NOT_PRESENT`, and it is not `PRESENT`.
* `NOT_PRESENT` needs all four views observed. Only a `required` component gives it; an `optional` component that is
  absent is `NOT_APPLICABLE`.
* A `forbidden` component that is found is `BROKEN`.
* A fix's state shows through:
  * fixed, waiting for a check → `FIXED_PENDING_RETEST`;
  * verified → `VERIFIED_FIXED`.

## Component definitions

Definitions are stored per site, in the site's settings, like custom extraction and JavaScript snippets. There is no
separate table to migrate. Each definition has:

* a `key` and a `label`;
* one of the built-in `type`s (`GET /api/v2/wi/model` lists them, with the checks later phases run);
* one to five CSS `selectors` (validated like custom extraction's);
* `expected_on`, with page types and/or address patterns;
* an `expectation`: `required`, `optional` or `forbidden`;
* a `priority` and an `owner_team`.

A finance component can also have an auto-lead signal, and any component can name an API call to watch together with
an allowlist of fields.

Rules from the brief that are enforced here:

* **A missing component is not P0 by default.** The default priority is P2. P0 is only what the site's definition
  says.
* **The auto-lead flag is YES or NO only from its configured signal**: an attribute, an API field or a dataLayer key,
  each with yes and no values. With no signal, no value, or a value the definition doesn't name, it is `UNKNOWN`.
  Nothing infers it, EMI visibility included (owner decision D6).
* **API fields are an allowlist.** A path that names a credential or a personal field (password, token, cookie,
  e-mail, phone, card, account or identity number…) is refused when it is saved.
* Import uses YAML's safe loader only; JSON is accepted too. A file over 256 kB is refused. An error keeps what was
  saved before.

## Redaction (`qc6.wi.redact`)

Two steps, always both:

1. `pick()` keeps only the allowlisted paths.
2. `redact()` removes, even inside the allowlist:
   * keys named like credentials or personal data;
   * values that look like an e-mail address, a phone number, a card number (Luhn check), a JWT, a bearer token, a
     long secret, or an identity or tax number.

Removed values become `[redacted]`. Long strings are cut to 500 characters and end with "…". Lists keep 200 items and
say how many more were not kept. Nothing is cut silently.

Request headers are never stored, only their names. QC never replays authenticated calls (owner decision D3:
observe only).

## WI score (`qc6.wi.weights`)

The WI score is kept apart from the health score and shown only in Website Intelligence views (WI-6). The health score
module does not import it, and a test checks that.

| Area | Weight |
|---|---|
| Components | 0.25 |
| Pricing and finance | 0.20 |
| Business data | 0.15 |
| Integrations (API) | 0.15 |
| Interactions | 0.15 |
| Analytics | 0.10 |

How the score is worked out:

* **Good:** `PRESENT` and `VERIFIED_FIXED`.
* **Bad:** `NOT_PRESENT`, `BROKEN` and `DATA_MISMATCH`.
* **Not counted:** `NOT_VERIFIED`, `UNKNOWN`, `NOT_APPLICABLE` and `FIXED_PENDING_RETEST`.
* An area with nothing decided has no score; it is not 100.
* The total is re-weighted over the areas that have evidence, and it lists the areas without evidence.

## Plan fields

The plan fields are priority (P0–P3 or hygiene), owner team, sprint, effort (easy / medium / hard) and verification
gate.

* They are set by people and stored in `wi_plans`, one row per fix.
* The fix's status, severity, identity and score impact are not touched.
* Only the fields sent change; an empty value clears one.
* Each change is written to the audit log.

## API

| Method | Path | Who | What |
|---|---|---|---|
| GET | `/api/v2/wi/model` | any member | Types, statuses (label and meaning), expectations, views, priorities, WI weights |
| GET | `/api/v2/sites/{id}/wi/components` | any member | The site's definitions; `?format=yaml` or `?format=json` downloads them |
| PUT | `/api/v2/sites/{id}/wi/components` | owner, editor | Replace the definitions from `components` (a list) or `text` (YAML / JSON); audit-logged |
| GET | `/api/v2/fixes/{id}/plan` | any member | The fix's plan fields |
| PUT | `/api/v2/fixes/{id}/plan` | owner, editor | Change the plan fields; audit-logged |

Another workspace's site or fix is not found (404); a viewer who tries to change something gets 403.

## Storage (migration 034)

Additive: three new tables, and no existing table or column changes. Rows go when their check, site or fix is
deleted (ON DELETE CASCADE), so deleting a check, a site or all data needs no new code.

* `wi_observations`: one row per check, component, page, device and view, with the status and the redacted value
  and evidence. Written from WI-2.
* `wi_api_calls`: the page's own calls that a definition watches. Each row has the method, the endpoint (no query
  values), the status, the time taken, the outcome, the allowlisted redacted fields and the header names only.
  Written from WI-3.
* `wi_plans`: as above.

## Not in this step

* The settings screen for components, and the WI views and reports: WI-6.
* `WI_` rules: a rule needs a producer, so each is registered (unscored) in the phase that produces it. That keeps
  every rule covered by a checker, as the rule-checker map test requires.
