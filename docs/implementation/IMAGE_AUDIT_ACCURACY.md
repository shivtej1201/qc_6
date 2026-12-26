# Image audit accuracy (false-positive prevention)

## Problem
`BROKEN_IMAGE` ("Restore the image at … or replace it in the … template") was raised for images that work:

1. **No answer counted as broken.** `IMAGE_TIMEOUT`, `IMAGE_DNS_FAILURE`, `IMAGE_CONNECTION_FAILED` and `IMAGE_SSL_ERROR`
   mapped to `BROKEN_IMAGE`, even after the calm second check. A slow CDN, a dropped connection or a network
   restriction on the machine running QC produced "restore the image". The same statuses for a blocked or rate-limited
   image already gave `LINK_NOT_VERIFIED`.
2. **The header decided, the bytes were never read.** The image GET drained up to 64 KB and threw it away, then judged
   the `Content-Type` only: a valid JPEG served as `application/octet-stream` was `IMAGE_CONTENT_TYPE_MISMATCH` →
   `BROKEN_IMAGE`; an HTML error page or garbage served as `image/jpeg` with HTTP 200 raised nothing.

Image validation was already a GET (never HEAD alone) with manual redirects, SSRF checks on every hop, robots.txt, the
per-host budgets and the second check of transient failures; none of that changes.

## Change
* `engine/qcv5/audit/image_sniff.py`: what the first bytes are - JPEG, PNG, GIF, WebP, AVIF/HEIF, BMP, ICO, TIFF, SVG
  (with width × height where the header gives them), an HTML page, empty, or unknown.
* `fetch_url_manual_redirects`: for 2xx image responses (and the second check of images) the first 64 KB are kept
  instead of drained - the same bytes as before, decoded, never more; the rest is still not downloaded.
* `_image_issue`: valid image bytes → no issue whatever the `Content-Type`; HTML → `NOT_AN_IMAGE` ("returned an HTML page
  instead of an image"); bytes that are not the declared JPEG / PNG / … → `NOT_AN_IMAGE`; empty → `EMPTY`; an image type
  QC can't read (e.g. JPEG XL) → no verdict. Records without bytes keep the old rules. The record's remark gets
  `image bytes: JPEG 900x506` as evidence.
* `qc6/domain/v5_map.py`, `qc6/workers/coverage.py`: images with no answer → `LINK_NOT_VERIFIED`; links unchanged.
  Every image finding carries `evidence.image_status`:

| Status | Rules |
|---|---|
| VALID | no finding |
| BROKEN | `BROKEN_IMAGE` (confirmed 4xx/5xx, HTML or invalid bytes, empty, broken redirect / loop) |
| REDIRECTED | `REDIRECTED_LINK`, `REDIRECT_CHAIN` (original and final address kept) |
| BLOCKED_OR_UNVERIFIED | `LINK_NOT_VERIFIED`, `LINK_ACCESS_DENIED`, `LINK_BLOCKED_BY_ROBOTS`, `LINK_TO_PRIVATE_ADDRESS`, `LINK_REDIRECT_UNRESOLVED` |
| TEMPLATE_MISMATCH | evidence `browser.verdict` on the existing finding, full checks only (see Browser check below) |

No rule, severity, weight, score formula, fix key, migration or API changes. `LINK_NOT_VERIFIED` is an existing rule.

## Compatibility
* A `BROKEN_IMAGE` fix raised earlier because of a timeout stays open until a check gets a real answer for that image
  (then it is verified fixed, as before); a still-unreachable image is reported as `LINK_NOT_VERIFIED` from now on.
* The V5 CSV package (`on_page_csv_packager`, "broken images" counts) is unchanged.
* Memory: at most 64 KB per image request in flight (bounded by the image workers), released when the record is built.

## Evidence on image findings (branch `feature/image-evidence-browser`, stacked on this PR)
`qc6.workers.coverage.image_evidence`, on every image finding (columns V5 already stores; evidence only, the fix key is
unchanged): `initial_status` (when it differs), `final_url`, `hops`, `reference` (element / attribute), `as_written`
(the address in the HTML, when it differs), `bytes` (sniffed format and size), `content_check` (`NOT_AN_IMAGE_CONTENT_TYPE`
/ `CONTENT_TYPE_MISMATCH` / `EMPTY_IMAGE`), `second_check` (`confirmed`: failed twice; `recovered`: worked the second time).

## Browser check (same branch)
`qc6/image_render.py`, run inside the existing visit stage (`qc6/workers/visit.py`: Chromium, SSRF route guard, host
budget, scroll so lazy images load). No new browser, service, dependency or request.
* After the scroll each `<img>` is recorded in the visit (`render_diff.images_render`, up to 100 per visit; a short wait,
  at most 2.5 s, for images still loading): `src`, `data-src`, srcset / `<picture>`, `currentSrc`, `complete`, natural and
  rendered size, `loading`. An init script keeps the `src` the HTML gave when a page script replaces it (an `onerror`
  fallback).
* In a **full check** (crawl and visits share the run) the crawler's image findings on visited pages get
  `evidence.browser`: `RENDERS_IN_BROWSER` (the browser decoded the address: crawler verdict contradicted),
  `BROKEN_IN_BROWSER` (load or decode error in the browser too), `TEMPLATE_MISMATCH` (the single element referencing the
  address shows a different address, decoded: fallback / placeholder / responsive source), or no verdict (`pending`:
  lazy, never loaded; `not_on_page`; `ambiguous`: several elements, mixed results).
* **Evidence only, never a reclassification.** The view is stored as `evidence.browser` with `overrides_finding: false`;
  the rule, severity, fix, status and score stay as the crawler classified them. A browser can show an image the crawler
  couldn't fetch (or the reverse) for reasons neither side can prove (cookies, user agent, CDN rules), so a browser
  verdict is not sufficient proof to change a finding. A visit-only check has no crawler findings of its own; an earlier
  check's findings are never rewritten.
* Limits: only pages the visit plan samples (up to 25 per template); background / CSS images are not `<img>` elements.

## Not done
* Adding `BROKEN_IMAGE` candidate pages to the visit plan (more browser time; separate decision).
* Changing a finding because of the browser's view: deliberately not done (above). It would need stronger proof than one
  browser visit and an owner decision on the rule / lifecycle.

## Tests
`tests/test_image_audit_accuracy.py` (36): sniffing, the verdict matrix, the mapping (links unchanged), and end to end
(engine → packager → QC6 findings) on a local site with valid JPEG / PNG / WebP, an octet-stream JPEG, a lazy
`data-src` image, an HTML 200, garbage bytes, 404, 500, a redirect to a valid image, a robots-blocked image and an
unreachable host.

`tests/test_image_render.py` (10): every browser status, the evidence fields, the script in real Chromium (valid, 404,
decode error, lazy never scrolled to, `onerror` placeholder -> TEMPLATE_MISMATCH), and a real full check on PostgreSQL
in which the visits add `evidence.browser` to the crawler's findings, and a contradicting browser view (renders what the
crawler called broken) that only adds evidence.
