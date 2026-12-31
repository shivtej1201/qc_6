# WI-8: phone view and screenshots

Two opt-in site settings. Both are off by default, and both apply only to the browser sample (D2). Pages outside the
sample are not opened in the browser.

| Setting | What it does |
|---|---|
| `wi_phone` | After the computer-screen pass, the sample is opened again on a phone screen (412 × 915, 2.625×, touch). The views read there are the page before scripts, the page after scripts, and visible. |
| `wi_screenshots` | One screenshot per sample page and screen: what the screen shows once the page has loaded, before any click. It is not the whole page. JPEG, quality 60. |

Both can be set with `PATCH /api/v2/sites/{id}` or with the two boxes on the Components screen.

## Phone view: evidence only

* Every sample page read on a phone gets `device = 'mobile'` observation rows. The `hydrated` row is always kept.
  The page's phone status comes from the same rule as on the computer screen (`qc6.wi.observe.page_status`, with
  the page's server HTML).
* The page API calls, the analytics data layer and the clicks are read once, on the computer screen only. The
  phone pass doesn't repeat them.
* Problems (WI-7), the WI score and the per-status counts still come from the computer screen alone. A component
  missing only on a phone is shown on the Components screen (column "On a phone") and in the workbook. It does not
  open a problem. Making phone-only problems into fixes would need a decision on fix identity, because the subject
  is the same component.
* Where to see it:
  * `GET …/wi/status` has `phone`: the sample pages per status on a phone.
  * `GET …/wi/observations` has `phone` on each page: views, status, evidence and text.
  * The workbook's Pages sheet has the columns "Status on a phone" and "Visible on a phone".

## Screenshots and the 500 MB limit (D5)

* **Storage.** Files are kept in the objects folder as `wi-<check>-<page>-<1 computer | 2 phone>.jpg`. They are
  served by `/api/v2/objects/{name}` (signed-in members, exact name pattern only), like the visit screenshots.
* **Where they are linked.** The observation evidence has `screenshot`, and the workbook's Pages sheet has the
  columns "Screenshot" and "Phone screenshot".
* **The limit.** A check keeps at most 500 MB (`qc6.wi.evidence.MAX_BYTES`):
  * The size of each screenshot is checked before its file is written, so a check never goes past the limit.
  * After a pause or restart, the files already kept are counted again.
  * A page whose screenshot would go past the limit keeps none. Its evidence says `screenshot_skipped: "Evidence
    limit for this check reached (500 MB): no screenshot kept"`.
  * A screenshot that fails is recorded the same way, with its reason.
* **Totals.** The check's stage result gives `wi_screenshots`, `wi_screenshots_skipped`, `wi_screenshots_failed`
  and `wi_evidence_bytes`. Nothing is dropped silently.
* **Deletion.** Screenshots are removed when their check, their site, or the workspace data is deleted.
* **Privacy.** A screenshot shows what a visitor sees on a public page. QC doesn't sign in for component checks,
  and it never types into the page.

## Tests

`tests/test_wi_evidence.py` runs a real check on a local fixture page. On that page, a script adds a component only
on a wide screen, and CSS hides another component on a narrow one. The tests cover:

* the phone status of both components, and that the phone view creates no problems;
* the screenshot files, their sizes (1280 px on the computer, about 1082 px on the phone), and how they are served;
* names the objects endpoint refuses;
* a second check whose limit only had room for about half of the screenshots;
* the workbook columns;
* the settings;
* deleting a check;
* the budget arithmetic: replacing a page's file, and counting again after a restart.
