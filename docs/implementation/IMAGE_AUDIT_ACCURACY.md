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
| TEMPLATE_MISMATCH | not implemented: needs page-level browser checks (below) |

No rule, severity, weight, score formula, fix key, migration or API changes. `LINK_NOT_VERIFIED` is an existing rule.

## Compatibility
* A `BROKEN_IMAGE` fix raised earlier because of a timeout stays open until a check gets a real answer for that image
  (then it is verified fixed, as before); a still-unreachable image is reported as `LINK_NOT_VERIFIED` from now on.
* The V5 CSV package (`on_page_csv_packager`, "broken images" counts) is unchanged.
* Memory: at most 64 KB per image request in flight (bounded by the image workers), released when the record is built.

## Not implemented (needs a separate decision)
Page-level checks in a real browser (`complete && naturalWidth > 0`, lazy loading, `currentSrc` vs the audited URL,
TEMPLATE_MISMATCH). Proposal: an optional, bounded confirmation pass for `BROKEN_IMAGE` candidates only (at most N
pages per image, reusing the visit stage's Chromium), so a direct HTTP verdict is cross-checked before "restore" is
recommended. It adds browser time to checks with broken images and needs its own approval.

## Tests
`tests/test_image_audit_accuracy.py` (36): sniffing, the verdict matrix, the mapping (links unchanged), and end to end
(engine → packager → QC6 findings) on a local site with valid JPEG / PNG / WebP, an octet-stream JPEG, a lazy
`data-src` image, an HTML 200, garbage bytes, 404, 500, a redirect to a valid image, a robots-blocked image and an
unreachable host.
