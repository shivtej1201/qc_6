# Human-like visual image QC: Phase 1 discovery and gap analysis

This document is read-only discovery on `main` at `1ae0053`. No code was changed.

## 1. What Image Audit does today

| Stage | Where | What it knows about each image |
|---|---|---|
| Discovery | V5 engine (`engine/qcv5/crawler/on_page_audit_engine.py`); placements in `on_page_image_relationships` | Every `<img>` / `srcset` / `data-src` placement per page: address as written, alt text present / empty / missing, width and height attributes |
| Fetch | Same engine, `fetch_url_manual_redirects` | A GET, never HEAD alone. Manual redirects with an SSRF check on every hop, robots.txt, per-host budgets and a calm second check of transient failures. **Only the first 64 KB of the body is read** (`IMAGE_SNIFF_BYTES`); the rest is never downloaded |
| Bytes | `engine/qcv5/audit/image_sniff.py` | Real format from the magic bytes (JPEG, PNG, GIF, WebP, AVIF/HEIF, BMP, ICO, TIFF, SVG, HTML page, empty, unknown). Width × height where the header gives them. No pixel decoding |
| Verdict | `_image_issue`, `qc6/domain/v5_map.py`, `qc6/workers/coverage.py` | `BROKEN_IMAGE` (4xx/5xx, HTML or invalid bytes, empty), redirects, `LINK_NOT_VERIFIED` for no answer. `evidence.image_status` and `evidence.bytes` (format and size) |
| Browser | `qc6/image_render.py` inside the existing visit stage (`qc6/workers/visit.py`: Chromium, SSRF route guard, host budget, scroll for lazy images) | Per `<img>` on a **sampled** page (up to 25 pages per template, up to 100 images per page): `src`, `data-src`, srcset / `<picture>`, `currentSrc`, whether it loaded, natural and rendered size, `loading`. An init script keeps the `src` the HTML gave when a script swaps it. On a crawler finding: `RENDERS_IN_BROWSER`, `BROKEN_IN_BROWSER`, **`TEMPLATE_MISMATCH`** (a fallback or placeholder replaced the address), or no verdict. Evidence only |
| Other rules | `qc6/domain/rules.py` | `IMAGE_ALT_MISSING`, `IMAGE_ALT_TOO_LONG`, `IMAGE_ALT_IS_FILENAME`, `IMAGE_DIMENSIONS_MISSING`, `IMAGE_NOT_RESPONSIVE`, `LCP_IMAGE_LAZY`, `OG_IMAGE_SHARED`, `PRODUCT_IMAGE_MISSING` |
| Facts | `qc6/facts.py`: per-run Parquet, queried with DuckDB | The Images screen (`#/links?d=images`): placements, alt, status; filters All / Broken / No description / Other sites; CSV export |
| Evidence files | `qc6/wi/evidence.py` | Screenshots with a 500 MB cap per data folder (WI-8), phone view |
| Pixels | `qc6/domain/visual.py` | Pillow is a pinned dependency. Used only to diff two page screenshots. numpy is pinned too |
| AI | `qc6/ai.py` | Optional model: Ollama locally by default, or OpenAI / Gemini / Anthropic with the user's key. Results are drafts a person approves |
| Lifecycle | `fixes` / `fix_events` | Fixes are per rule and page or template. Status `open`, `in_progress`, `fixed_pending_check`, `verified`, `wont_fix`, `superseded`; it survives later checks |
| Scoring | `qc6/domain/score_scope.py` | New rules have been kept **unscored** until their severity is approved (owner decision D4) |

## 2. Gap against the brief

| Brief section | Today | Gap |
|---|---|---|
| A. Loading and rendering | HTTP status, real content type from bytes, browser loaded or failed, lazy status, `src` vs `currentSrc`, natural and rendered size | No full **decode** (a truncated or corrupt file past 64 KB passes). No empty or transparent check. Natural and rendered sizes are collected but no rule reads them |
| B. Default image and placeholder | Only `TEMPLATE_MISMATCH` evidence (a script replaced the address) | No fingerprint (file hash or perceptual hash), no repeated-image clustering, no placeholder registry, no OCR, no filename / alt keyword signal |
| C. Dimensions and resolution | Header size (from the bytes) and browser natural / rendered size on sampled pages | No upscale, too-small, oversized-file, or tracking-pixel exclusion rules |
| D. Distortion and cropping | Rendered box size only | No `object-fit` / `object-position`, no aspect comparison, no per-image screenshot |
| E. Context relevance | Nothing | Only weak deterministic signals (filename / alt vs page title). Anything stronger needs the optional vision model |
| F. Quality | Nothing | No blur / pixelation estimate, no EXIF orientation check |
| 4. Registry | Nothing | New table and settings screen |
| 5. Issue codes | 9 image-related rules (above) | The 17 proposed codes, reconciled: `IMG_BROKEN` **is** the existing `BROKEN_IMAGE` and `IMG_OVERSIZED_FILE` **is** the existing `HEAVY_ASSET` (images over their size budget); neither gets a second code. The rest are new |
| 6. Evidence | Status, bytes, browser view | Fingerprint, placeholder match, confidence, preview / crop screenshot |
| 7. UI | A table with 4 filters | Cards, QC filters, detail panel, review workflow |
| 8. Reports | Image findings appear as ordinary problems | No Image QC summary section in the Excel or PDF reports |
| 9. Performance | Bounded: 64 KB per image in flight, image workers, per-host budgets | Full decode costs CPU and memory per distinct image: needs caching by content hash and a pixel limit |
| 10. Security | SSRF on every hop, content sniffing, size-bounded reads | A decoder sees untrusted pixels: needs a decompression-bomb limit and a per-image time limit |

## 3. The central design point: where the pixels come from

Every visual check needs the decoded image, and today the crawler reads at most 64 KB. There are two ways to get the
pixels without new requests to the site:

1. **Recommended: the crawler's existing GET reads the rest of the body, up to a cap.**
   - **Traffic:** no extra requests and the same rate limits. Only more bytes per distinct image: an image above the
     cap is not downloaded further and is reported as "not checked: too large to inspect".
   - **Memory:** one image at a time per image worker. Pillow decodes it with a pixel limit, and the bytes are dropped
     once the fingerprint and measurements are taken. No binaries are stored.
   - **Dedup:** a distinct image address is downloaded and decoded once per check. An image whose file hash was
     already seen reuses its measurements.
2. **Only the images on browser-visited pages** (Playwright already receives them). Fewer bytes, but only sampled
   pages (25 per template) get visual QC.

Option 1 gives every distinct image a fingerprint, size, decode, transparency, blur and orientation check. The browser
visit adds rendered size, `object-fit` and, for suspected issues only, a crop screenshot.

## 4. Proposed delivery (focused PRs, each with tests and no merge without approval)

| PR | Content |
|---|---|
| 1. Pixels and fingerprints | Full body up to the cap on the existing GET. Safe decode (pixel limit, the formats already sniffed; SVG is not rasterised). Per distinct image: SHA-256, dHash, size, alpha / transparency share, sharpness estimate, EXIF orientation, file size. Rules: `IMG_DECODE_FAILED`, `IMG_BLANK`, `IMG_ORIENTATION_INVALID`, `IMG_DIMENSION_TOO_SMALL` (social preview images; content images need the rendered size, PR 3). Built: see section 7 |
| 2. Placeholders | Registry table and settings (address, dHash, SHA-256, size, category, threshold, on/off; matched by content, not address). `IMG_DEFAULT_PLACEHOLDER` when it matches the registry (confirmed) or `TEMPLATE_MISMATCH` plus a placeholder filename / alt signal. `IMG_REPEATED_PLACEHOLDER` **always as Needs manual review**: the same dHash on many pages of *different products in one template*, not in the header / footer / logo position, and not the og:image. Logos, icons and shared banners are excluded by position and by repetition across templates |
| 3. Rendered checks | From the browser visit's natural vs rendered size, `object-fit` and the container box: `IMG_UPSCALE_BLUR`, `IMG_ASPECT_RATIO_MISMATCH`, `IMG_DISTORTED` (fill / stretch only: `cover` and `contain` are intentional), `IMG_EXCESSIVE_CROP` (Needs manual review), `IMG_HIDDEN`. A crop screenshot only for suspected issues, inside the 500 MB evidence cap. Built: see section 9 (`IMG_HIDDEN` and the crop screenshot were not built, for the reasons given there) |
| 4. Review, UI and reports | Review decisions per image **content** (hash) and page, kept across checks: confirm, false positive, intentional, needs review, resolved. Cards, filters and detail panel on the Images screen. An Image QC summary in the full audit and management Excel and in both PDFs, with **confirmed** and **needs manual review** always counted separately. Totals reconciled with the findings by test |
| 5. Optional text and vision | OCR for "no image / coming soon" only if Tesseract is installed (otherwise "not checked"; it's a system program, not pip-installable on every platform). `IMG_CONTEXT_MISMATCH` / `IMG_WRONG_VARIANT` only through the optional `qc6/ai.py` model, off by default, with a cap on images per check, and always Needs manual review |
| 6. Benchmarks and final validation | 10K and 50K here (100K if disk allows). Images per second, total time, peak memory, cache hit ratio, screenshot overhead. Security tests (decompression bomb, truncated files, SVG with script, redirects to private addresses). Full suite and CI on macOS and Windows |

## 5. Rule principles carried over

- New rules are shown but **unscored** until their severity is approved (D4). No change to weights or the formula.
- No new issue code duplicates an existing one: `BROKEN_IMAGE` stays `BROKEN_IMAGE`.
- Uncertain means **Needs manual review**, never a confirmed defect. Reports never add the two together.
- A browser view stays evidence and does not rewrite a crawler finding (as today).
- There is no "correct" verdict from HTTP 200 alone: an image without a decode is "not visually checked".

## 6. Decisions needed from the owner

1. **Pixels source:** read the rest of each image on the existing GET, up to a cap (recommended), or only images on
   browser-visited pages.
2. **Cap per image:** recommended **5 MB** and **40 megapixels**. Larger images are reported as not checked and are
   not downloaded further.
3. **OCR:** optional when Tesseract is installed (recommended), or left out.
4. **Vision model for context mismatch:** optional, off by default, through the existing AI provider setting
   (recommended), or left out entirely.
5. **Order:** PR 1 → 2 → 3 → 4 → 5 → 6 as above (recommended), each reviewed and merged separately.

## 7. PR 1 as built

**What it does**

- **Reading.** The image audit's own GET reads the rest of each image body, up to `QC6_IMAGE_INSPECT_MAX_BYTES`
  (5 MB). When Content-Length already says the body is over the cap, nothing past the first 64 KB is read.
  - At most `QC6_IMAGE_INSPECT_READS` (16) bodies are read past 64 KB at once.
  - No new request is made, and robots.txt, SSRF checks on every hop, host budgets and retries are unchanged.
- **Decoding.** `engine/qcv5/audit/image_inspect.py` decodes in a worker thread, at most `QC6_IMAGE_DECODE_CONCURRENCY`
  (2) at once.
  - The pixel count is checked from the header before any decode (40 megapixels), and Pillow's own
    decompression-bomb error is caught.
  - JPEGs are decoded at reduced scale, and the analysis runs on an image of at most 256 px.
  - PNG chunk checksums are verified, because Pillow alone decodes some corrupt PNGs into wrong pixels without an
    error.
  - SVG is fingerprinted, never rasterised.
  - Only web formats are decoded: JPEG, PNG, GIF, WebP, AVIF, BMP and ICO. Others, such as TIFF, are reported as
    not visually checked.
  - Images over 10 megapixels decode one at a time. Worst-case decode memory is about 160 MB for one large image
    plus about 40 MB for one other.
- **Storage.** Only the facts are stored, as JSON in `on_page_image_validation_cache.image_facts` (a new column added
  to the crawl's SQLite file; there is no PostgreSQL migration). The bytes are dropped after decoding.
- **Findings.** `qc6/image_qc.py` turns the facts into findings, one per page and image. Each finding carries
  `qc_verdict` (`confirmed` or `needs_review`), a confidence, the reason and the facts it rests on.
  - The four rules are shown, not scored (D4).
  - The run summary has `image_qc`: images by state, and findings per rule as confirmed and needs review, kept
    separate.
- **Fixes.** A fix is verified only when its image was decoded again and the problem is gone, or when no page uses
  the image any more. An image that is still on the page but wasn't decoded (over a cap, a format this build can't
  decode, not fetched) keeps its fix open.
- **Kill switch.** `QC6_IMAGE_INSPECT=0` restores the old 64 KB read.

**Measured**

Engine only, a local server in its own process, 4 CPUs. 10,000 pages, each with one distinct 1200×800 JPEG
(110 KB) and one shared logo, so 10,001 images. Runs interleaved off / on / off / on:

| Visual QC | Wall time | Images / s | Peak RSS |
|---|---|---|---|
| off | 50.2 s, 50.2 s | 199 | 128 MB, 127 MB |
| on | 69.0 s, 68.7 s | 145 | 182 MB, 182 MB |

On localhost the network costs nothing, so this is the worst case for the decode overhead: +37 % wall time and
+55 MB peak memory. A real site adds network time and per-host rate limits, which were not measured here. 50K and
100K were not run for PR 1.

**Real check**

Two checks of a local demo shop through `execute_run`.
- **Check 1** found all four planted defects: a blank image (confirmed), a truncated JPEG (confirmed), an og:image
  under 200×200 (confirmed) and an EXIF-rotated JPEG (needs review).
- **Check 2** had the blank and truncated images fixed, and a banner grown over the test cap. It verified the two
  fixed images as fixed, reported the banner as `TOO_LARGE` (not visually checked, no verdict), and kept the other
  two fixes open.

**Limits of PR 1**

- No placeholder detection (PR 2, section 8), rendered-size checks, crop, blur or context rules yet (PRs 3 and 5).
  - `sharpness` and `dhash` are stored for them but raise nothing.
  - The sharpness value depends on the picture's content, so it is not a blur verdict on its own.
- A flat single-colour image is recorded (`flat`) but not reported. Colour swatches are legitimate.
- Animated images are analysed on their first frame.
- No UI or report changes in this part. Part 4 added them (section 10).

## 8. PR 2 as built: placeholders

Builds only on PR 1's stored facts (`sha256`, `dhash`, size, `flat`, state) and on the page area the parser already
records for each image (`representative_location`). It makes no new request, decodes nothing again, and uses no
browser (browser-rendered checks are PR 3).

**Registry** (migration `036_image_placeholders.sql`, table `image_placeholders`, one list per site)

- Each entry has: label, category (`placeholder`, `no_image`, `coming_soon`, `fallback`, `other`), status, on / off,
  image address, `sha256`, `dhash`, dHash threshold (0–10 bits, default 4), size, and for suggestions the pages
  seen, an example address and the first / last check that saw it.
- **Status**:
  - `confirmed` means a person said it is a placeholder.
  - `suggested` means QC saw it repeated. QC never confirms a suggestion by itself.
  - `not_placeholder` means a person said the picture is intended. It is never reported again.
- **Matching.** Exact bytes (`sha256`) first, then near-identical pixels (`dhash` within the entry's threshold; the
  nearest entry wins).
  - The address decides only for an entry with no fingerprint. An address can later serve the real photo, and the
    fingerprint says what is shown now. The demo found this: without it, a product's new photo was still flagged.
  - **Plain pictures** match only by exact bytes. These are near-flat images, whose dHash has fewer than 8 or more
    than 56 set bits. Their dHash is almost the same for every plain image, so a confirmed grey box would otherwise
    match every white spacer.
- **API.** All four endpoints are checked for the site's workspace. Writes need owner or editor and are recorded in
  the activity log.
  - `GET /api/v2/sites/{id}/image-placeholders` lists the entries.
  - `POST /api/v2/sites/{id}/image-placeholders` adds an entry by address, `sha256` or `dhash`. Given only an
    address, the fingerprint is copied from the site's latest completed check that read that image. Nothing is
    downloaded, so the API adds no new fetch path.
  - `PATCH /api/v2/sites/{id}/image-placeholders/{entry}` confirms a suggestion, marks it not a placeholder, turns
    it off, or edits the label, category or threshold.
  - `DELETE /api/v2/sites/{id}/image-placeholders/{entry}` removes an entry.

**Rules** (shown, not scored: D4; both medium, dimension content, one fix per image address)

| Rule | Confirmed | Needs review |
|---|---|---|
| `IMG_DEFAULT_PLACEHOLDER` | The image matches a confirmed, enabled entry. Confidence 1.0 for exact bytes or address; 0.95 falling 0.03 per differing dHash bit, at least 0.8 | No confirmed entry, but the image itself suggests a placeholder: a placeholder word in its file name or alt text ("no-image", "placeholder", "coming soon", "image not available", "default-image", "dummy"…), or one flat colour as a content image of at least 64 px outside the header, footer and navigation. Confidence 0.6 for one signal, 0.75 for two or more |
| `IMG_REPEATED_PLACEHOLDER` | Never | The same picture is the main-content image of at least 5 different pages of one template. Confidence 0.7 when those pages' alt texts name 3 or more different things, else 0.55 |

**Which repeated images are not reported** (the brief: "Do not mark every duplicate image as an error")

- Images in the header, footer, navigation, sidebar, a modal or reviews.
- Images whose file name or alt text says logo, icon, sprite, badge, avatar, flag, payment, social, brand or
  favicon.
- Images under 64 px on the short side, SVGs, and any image that wasn't decoded.
- A picture on pages of 3 or more templates (a site-wide asset).
- A picture on 90 % or more of a template of 10 or more pages (template decoration).
- A picture matching a confirmed entry (reported once, as a confirmed default placeholder) or a `not_placeholder`
  entry.

**How a repeated picture is found**

- **Grouping.** Pictures are grouped by dHash. The most used hash becomes a group centre and takes every hash within
  3 bits of itself.
  - Grouping is not transitive: two different pictures are never joined through a run of small differences.
  - Plain pictures are grouped by exact bytes.
- **Neighbour search.** Neighbours are found exactly: two hashes at most 3 bits apart agree on at least one of any
  4 disjoint chunks of their bits. A large bucket is split again the same way, so many similar hashes never make one
  quadratic bucket.
- **Suggestions.** Each reported picture is saved, or refreshed, as a `suggested` entry with its pages and an example
  address. The example is never used for matching. A picture a person already decided on keeps its status.
- **Verification.** `IMG_REPEATED_PLACEHOLDER` is in `SITE_DEPENDENT_RULES`: only a whole-site, uncut check in
  which every page answered can verify it, and a spot check neither reports nor verifies it.
  - `IMG_DEFAULT_PLACEHOLDER` follows PR 1's rule: it is verified only when its image was decoded again, or when no
    page uses it any more.

**Measured** (the classification step alone, synthetic rows, 4 CPUs, two runs each, identical)

- n images on n pages of 20 templates.
- 5 % of the pages show one of 50 repeated pictures.
- As a worst case, 20 % are near-flat pictures whose dHashes differ only in their low 12 bits.

| Images | Time | Peak RSS (whole process, synthetic rows included) |
|---|---|---|
| 10,000 | 0.15 s | 31 MB |
| 50,000 | 0.90 s | 100 MB |
| 100,000 | 2.09 s | 180 MB |

- The first version took 42 s at 100K. Single-link grouping chained thousands of near-flat hashes into one group,
  and choosing the group's address was quadratic. The table is after both fixes.
- The crawl and decode costs are PR 1's and unchanged.
- A real 100K-page check was not run.

**Real check**

Three checks of a local demo shop through `execute_run`:
- 12 product pages of one template. Products 1–7 show one "no photo" picture, each at its own address, two of them
  re-encoded so their bytes differ; products 8–12 have their own photos.
- 4 articles. Article 1 also shows `/img/no-image-available.png`.
- A header logo on every page.

| Check | Result |
|---|---|
| 1 | `IMG_REPEATED_PLACEHOLDER` on the 7 product pages (needs review, confidence 0.7, one fix) and one suggestion saved, with no address used for matching. `IMG_DEFAULT_PLACEHOLDER` on the article image (needs review: file name and one flat colour). The header logo: nothing |
| (the suggestion is confirmed through `PATCH /api/v2/sites/{id}/image-placeholders/{entry}`: 200) | |
| 2 | `IMG_DEFAULT_PLACEHOLDER` confirmed on all 7 product pages: 5 by exact bytes, the 2 re-encoded copies by dHash (0 bits apart). The repeated fix is verified, because the picture is now reported as a confirmed placeholder |
| 3 | Products 1–3 got real photos: their 3 fixes are verified; products 4–7 stay open |

**Limits of PR 2**

- No OCR in this part. Part 5 reads the text inside plain pictures when Tesseract is installed (section 11).
- The browser's `TEMPLATE_MISMATCH` evidence is not combined with these rules yet. PR 3 did not add it either (section 9); it is left for a later PR. (Built after PR 6 as its own rule, section 15.)
- The placeholder list had an API but no screen in this part. Part 4 added the screen (section 10).
- The keyword lists and thresholds (5 pages, 3 templates, 90 %, 64 px) are constants in `qc6/image_placeholders.py`.
  They are not per-site settings.

## 9. PR 3 as built: rendered size, cropping and distortion

Builds only on the browser visit the check already makes (`qc6/workers/visit.py`: the same Chromium, SSRF route guard,
host budget, scroll for lazy images, pages sampled per template). It makes no new request and takes no new screenshot.
The rules are in `qc6/image_rendered.py`.

**What the visit now records per `<img>`** (`IMAGES_JS` in `qc6/image_render.py`, record version `v: 2`; the fields
the browser cross-check already read are unchanged)

- The picture's natural size. The browser gives it in CSS pixels, so a `srcset` or `2x` candidate counts at its
  intended density.
- The layout box without transforms, less border and padding (`offsetWidth` / `offsetHeight`).
- `object-fit` and `object-position`.
- Whether it is visible (`checkVisibility`: not `display:none`, `visibility:hidden` or opacity 0, and a box larger
  than zero).
- The `width` / `height` attributes, whether it is inside `<picture>`, and the screen's pixel density.
- Its position on the page and its page area (header, navigation, footer, sidebar, dialog), as evidence.

**When an image is judged.** All of these must hold; otherwise it is "not measured" and decides nothing:

- The browser drew it, and it is visible.
- It is not an SVG. Vector pictures scale cleanly and keep their own shape.
- The picture is at least 16 px on its shorter side. This leaves out tracking pixels, divider lines and tiny icons.
- The box is at least 48 px on both sides.

**Rules** (source `visit`, one fix per image address, one finding per page and device; all shown, not scored, D4)

| Rule | When | Verdict |
|---|---|---|
| `IMG_DISTORTED` (medium) | `object-fit: fill` (the default) and the box's shape differs from the picture's by 8 % or more: the browser stretches it. `cover`, `contain`, `scale-down` and `none` never distort | confirmed from 15 %, needs review from 8 % |
| `IMG_EXCESSIVE_CROP` (low) | `object-fit: cover` or `none` and less than 60 % of the picture is inside the box | always needs review: cropping is usually intended |
| `IMG_UPSCALE_BLUR` (medium) | drawn at 1.5× its natural size or more, on a box of at least 100 px. Scale by `object-fit`: fill the larger axis, contain the smaller, cover the larger, scale-down at most 1, none 1. The scale on the screen's own pixels is evidence only | confirmed from 2×, needs review from 1.5× |
| `IMG_ASPECT_RATIO_MISMATCH` (low) | the `width` / `height` attributes give a shape 5 % or more away from the picture's. Left out when the same element is already `IMG_DISTORTED` (one cause, one fix) | confirmed; needs review inside `<picture>` (art direction can change the shape per screen) |

- None of these duplicates an existing rule. `IMAGE_DIMENSIONS_MISSING` covers missing attributes, not wrong ones.
  `IMAGE_NOT_RESPONSIVE` covers files too big for phones, not too small. PR 1's `IMG_DIMENSION_TOO_SMALL` covers
  social preview images only.
- Each finding carries: `qc_verdict`, confidence, device, natural size, box, `object-fit` / `object-position`,
  density, the address the browser drew, the position on the page, alt text, page area, the measured value
  (stretch, visible share, scale, attribute size), and the visit's screenshot. The image is at the stated position in
  that screenshot when it lies within its height.
- The check summary has `images_rendered`: images seen, images measured, reasons for the rest, and findings per rule,
  with confirmed and needs review counted separately.

**Verification** (`close_visits`, its own `close_run` call, like custom JavaScript flags)

- A fix is judged only on the pages and devices it was last found on.
- **Verified:** the page was visited on that device and the image was measured without the problem, or the page's
  image list is complete and no longer has the image.
- **Held** (`unverified`, `image_not_measured`): visited, but the image was not measured (not drawn, hidden, too
  small now), or the page's list was cut at 100 images or is an older record.
- **Unchanged:** not visited on that device. The visit sample is random, so a fix waits for its own page and device.
- The template-threshold logic of the other visit rules (`still_seen`) does not apply to these rules. They are
  measured per element.

**Tests** (`tests/test_image_rendered.py`, 37)

- 15 measurement cases and 9 "not measured" cases.
- Geometry per `object-fit`, addresses, findings and evidence.
- The worst copy of an image on a page is the one kept. Phone and desktop give separate findings.
- Cut and older lists are never treated as complete; holds.
- Registration: unscored, in the visit rules.
- The old browser fields are still returned.
- 3 lifecycle tests on PostgreSQL:
  - a fix is verified only when both pages are visited again;
  - hidden / not-drawn images hold the fix, another device leaves it unchanged, and an image gone from the list
    verifies it;
  - the image rules and `LCP_IMAGE_LAZY` on the same page keep separate lifecycles.
- One real run: crawl and real Chromium visits of a local three-page shop, done twice.
  - Check 1 finds the stretched photo (box 480×240, picture 480×480, confirmed, 3 pages) and the 3× enlarged thumbnail.
    The hidden copy on each page is not measured.
  - The CSS is then fixed. Check 2 verifies the photo's fix; the thumbnail's stays open.

**Measured in real Chromium** (a test page with 14 cases, on a 1280 px desktop and a 390 px phone at 3× density)

- Every case gave the expected result.
- The `2x` srcset picture is not flagged on either device.
- Padding, border and a CSS `transform: scale()` do not change the measured box.
- Hidden, SVG, tracking-pixel and never-loaded lazy images are "not measured".

**Cost.** Judging runs once per check, over the stored visit records. Synthetic visits, 40 images per page, two runs
each (the same both times):

| Images | Time | Peak RSS (includes building the test data) |
|---|---|---|
| 10,000 | 0.31 s | 43 MB |
| 50,000 | 1.55 s | 124 MB |
| 100,000 | 3.22 s | 226 MB |

- The time grows in step with the number of images.
- Visits are capped at 100 images per page and sampled per template (25 pages by default). A typical check judges
  thousands of images, not hundreds of thousands.

**Not built, and why**

- **`IMG_HIDDEN`.** Hidden images are usually intended: carousel slides, tabs, menus, the other variant of a
  responsive pair. Nothing the browser reports tells an intended hidden image from a mistake. So a hidden image is
  recorded as "not measured" and raises nothing.
- **A separate crop screenshot per image.** It would add files outside the visit's screenshot, which deletion and the
  500 MB evidence cap do not track yet. The finding points to the image's position in the visit's existing
  screenshot instead. A cropped preview belongs with the review screen (PR 4).
- **Combining with PR 1's sharpness value.** The browser may draw a different file (`currentSrc`) from the one the
  crawler decoded. So `IMG_UPSCALE_BLUR` rests on the measured enlargement only.

**Limits of PR 3**

- Only sampled pages are judged (the visit stage's sample). Images beyond the first 100 on a page are not judged.
- CSS `background-image` pictures are not judged; only `<img>` elements are.
- The thresholds (8 % / 15 %, 60 %, 1.5× / 2×, 5 %, 16 px, 48 px, 100 px) are constants in `qc6/image_rendered.py`,
  not per-site settings.
- No UI or report changes in this part. Part 4 added them (section 10).

## 10. PR 4 as built: one summary, a person's review, reports and the screen

`qc6/image_review.py` holds one summary of a check's image problems. The Images screen, the two Excel workbooks and
both SEO PDFs show the same figures from it.

**How it counts**

- An image problem is one fix of an Image QC rule (parts 1 to 3) with at least one finding in the check.
- It is *confirmed by QC* when any of its findings in the check has `qc_verdict = confirmed`. Otherwise it *needs
  manual review*.
- Findings are counted too, in the same two columns. Together they equal the check's findings for the image rules
  (a test reconciles this).
- A person's decision is counted beside QC's verdict. It never moves a needs-review problem into QC's confirmed count.

**A person's review** (table `image_reviews`, migration 037, additive)

- One decision per site, rule and picture. The picture is identified by its content (`sha256:` from the decoded
  image) where QC knows it, otherwise by its address. A decision on one address of a picture therefore covers every
  address that serves the same file.
- Decisions and what they do to the fix. The fix moves through the existing lifecycle (`services.update_fix_in`),
  with a fix event and the audit log. A move the lifecycle doesn't allow is skipped, never forced.

| Decision | Fix |
|---|---|
| Confirmed (by a person) | a won't-fix fix reopens; otherwise unchanged |
| False positive / Intentional | open, in progress or fixed-pending-check → won't fix |
| Resolved | open or in progress → fixed, pending check (only a later check can verify it) |
| Needs review | a won't-fix fix reopens |

- After each check (`runner`, before the score), `sync` puts a problem that is found again back to won't fix when a
  person dismissed that picture, with a fix event naming the decision. It is idempotent. If it fails, the check is
  not failed: the fixes stay as found and the run summary records `image_reviews_error`.

**API**

- `GET /api/v2/sites/{id}/image-qc` returns the latest completed check or `?run=`, with filters `rule`, `verdict`
  (`confirmed` / `needs_review`) and `decision` (`none` = not reviewed). It shows at most 500 problems; the workbooks
  have every one.
- `POST /api/v2/sites/{id}/image-qc/{fix_id}/review` takes `{decision, note}`. It needs editor or owner; the site
  must belong to the caller's workspace.

**Reports**

- Full audit workbook: sheets *Image QC* (per rule with a total row) and *Image QC problems* (every problem). The
  summary is part of the workbook's cache key.
- Management workbook: sheets *Image QC* and *Image QC Problems*, only when the check has image problems.
- SEO PDFs: an *Image QC* section after the recommendations. Both reports show the figures; the technical report also
  lists the first 25 problems and says how many more are in the workbooks.

**Screen**

The Images view has an *Image QC* panel: four figures, filters (rule, QC verdict, review), the problem table and a
detail drawer. The drawer shows the evidence, the page screenshot when the visit has one, and the review buttons (for
editors), with an optional note. A *Placeholder images* drawer lists, adds (by address), confirms, rejects and removes
placeholder entries through the part 2 API.

**Tests**

`tests/test_image_review.py` (17 tests):

- picture key and filters;
- each decision against the lifecycle's allowed moves;
- reconciliation of totals with findings;
- decisions never changing QC verdicts;
- one decision moving every address of the same picture;
- sync across checks;
- a real crawl's full audit workbook, management workbook and PDF section showing the same figures;
- no management sheet for a check without image problems;
- the API, including viewer and other-workspace access.

**Not in this part**

- A cropped preview of the single image: the drawer shows the page screenshot.
- Bulk review of many problems at once.

## 11. PR 5 as built: text inside pictures and an optional vision model

Both steps are optional. Neither one ever confirms a problem: what they add is *Needs manual review*.

**Text inside plain pictures** (`engine/qcv5/audit/image_ocr.py`, owner decision 3)

- Runs inside `image_inspect.inspect`, on the pixels the image audit already decoded. It makes no extra request.
- Only *plain* pictures are read: at least 64 px on each side, and at least 55 % of a 64 x 64 copy is one colour
  (8 levels per channel). Photos are not read. The test costs about 0.7 ms per photo (below).
- Tesseract reads a grey PNG of at most 1,024 px, made by QC, through stdin (`--psm 11 -l eng`, 10 s timeout). Small
  pictures are enlarged to 300 px on the short side first.
- The result is stored in the image's facts as `ocr`:

| State | Meaning |
|---|---|
| `READ` | text found; `phrase` is set when it says an image is missing ("no image", "image coming soon", "photo not available" and similar, whole words) |
| `NO_TEXT` | Tesseract ran and found no text |
| `NOT_INSTALLED` | a plain picture, but Tesseract isn't on the server: not read, never "no text" |
| `CAP` | over `QC6_IMAGE_OCR_MAX` readings in this check (default 2,000; per check since part 6, section 12) |
| `FAILED` | Tesseract failed or timed out |

- Settings: `QC6_IMAGE_OCR=off` turns it off; `QC6_TESSERACT` names the program when it isn't on the PATH.
- A phrase becomes one more signal of `IMG_DEFAULT_PLACEHOLDER` (part 2) for a main-content picture: `text in the
  picture: "image coming soon"`, with `ocr_text` and `ocr_phrase` in the evidence. It stays *needs review*, with the
  part 2 confidence for its number of signals (at most 0.75). A header or footer picture, or a logo, is not flagged.
- The check's `image_qc` summary counts distinct pictures by state (`PHRASE` for a read phrase).

**Vision model** (`qc6/image_vision.py`, owner decision 4)

- Off by default. `QC6_IMAGE_VISION=on` turns it on for the server. A site can still turn it off with
  `settings.image_qc.vision = false`.
- It uses the existing AI provider setting (`qc6/ai.py`). `chat_json` now takes an optional picture, sent as each
  provider expects:
  - Ollama: `images`;
  - OpenAI-compatible: an `image_url` content part with a `data:` URL;
  - Gemini: `inlineData`;
  - Anthropic: an `image` block before the text.

  With a cloud provider the picture, title, heading and alt text go to that provider on your key. With Ollama
  nothing leaves the machine. The model must be a vision model.
- Which pictures:
  - the first content `<img>` of a page (not the header, footer, a logo or an icon), decoded `OK`, not SVG,
    at least 150 px on each side;
  - the page answered 2xx and has a title or H1;
  - one page per picture (by SHA-256), spread round-robin over the templates;
  - at most `QC6_IMAGE_VISION_MAX` per check (default 20), within `QC6_IMAGE_VISION_TIME` seconds (default 180).
- Fetching:
  - only pictures on the site's own hosts (`is_site_url`), after `URLNormalizer.is_safe_url`, through the same
    guarded client as other site requests (`extras._client(site_fetch=True)` with the site hook);
  - 200 and an `image/` type only, and no more than the audit's per-image byte cap (5 MB);
  - decoded with the audit's formats, bomb warning and pixel cap, then sent as a JPEG of at most 768 px.
- The prompt asks for JSON with `matches`, `variant_mismatch` (`yes` / `no` / `unsure`), `seen` and `reason`. The
  title, heading and alt are passed as a JSON data object, and the model is told never to follow instructions in
  them. Its words are kept as plain text, shortened to 120 and 200 characters.
- Rules (unscored until their severity is approved, D4):
  - `IMG_CONTEXT_MISMATCH` when `matches` is `no`;
  - `IMG_WRONG_VARIANT` when `variant_mismatch` is `yes`.

  Both are always *needs review*, confidence 0.5. The evidence has the model, the provider, what it saw and why.
- Fix verification: a page counts as judged for a rule only when the model gave a clear yes or no for it. An
  unsure answer, an error, the cap, the time budget or a picture that wasn't fetched leave open fixes as they are.
  Provider unavailable stops the step; one answer that isn't JSON skips that picture only.
- The check's summary has `image_qc.vision`: asked, answered, unsure, not checked (with reasons), errors, the stop
  reason and findings per rule. When the step is off, it records only that it is off and why.

**Screen and API**

`GET /api/v2/sites/{id}/image-qc` returns `notes.ocr` and `notes.vision`, one sentence each
(`image_review.check_notes`). The Image QC panel shows them under its title, for example "Text inside 3 plain
pictures was not read: Tesseract isn't installed on the server. Vision model: not used (off (QC6_IMAGE_VISION is not
on))." The two new rules appear in the panel, the workbooks and the PDFs like the other image rules.

**Cost, measured here** (4 CPUs; `image_inspect.inspect` on 600 x 400 JPEGs, median)

| Picture | OCR off | OCR on (Tesseract 5.3.4) |
|---|---|---|
| Photo (not a candidate) | 5.2 ms | 5.9 ms |
| Plain picture with text | 3.8 ms | 104 ms |

The vision step costs the model's answer time per picture. It was not measured against a real model here: no vision
model was available in this environment. The tests use a stand-in model.

**Tests** (`tests/test_image_text_vision.py`, 22 tests)

- OCR:
  - phrases (whole words);
  - the plain-picture test;
  - not installed, off, cap, failure, timeout and no text;
  - the PNG passed on stdin;
  - a real Tesseract read of an "Image coming soon" picture (skipped when Tesseract isn't installed).
- The placeholder signal, including header pictures and non-phrases, and the summary counts.
- `chat_json`:
  - the picture in each provider's request (Ollama, OpenAI, Gemini through a mock transport; Anthropic with a
    stand-in client);
  - requests without a picture unchanged.
- Vision:
  - off by default, and site off;
  - picture selection;
  - verdicts always needs review, with unsure judging nothing;
  - stop on provider unavailable, and skip of a bad answer;
  - fetch refusing other hosts, over-cap bodies and non-images, and shrinking to 768 px;
  - the rules unscored and in the review set;
  - the status sentences.
- A real check through `execute_run` on a local shop with a stand-in model:
  - the mismatch finding on the one page;
  - every page asked once;
  - the summary;
  - the OCR placeholder finding, or `NOT_INSTALLED` when Tesseract is absent.

**Limits**

- OCR reads English only (`-l eng`). Text inside photos is not read, by design.
- Tesseract is a system program. It isn't installed by `pip`, and the CI runners don't install it, so the real-read
  test runs only where it is present (it ran here).
- The vision verdict is one model's impression and depends on the model. It was tested with a stand-in, not a real
  vision model.
- The vision step runs in the check's post-crawl stage, one picture at a time. With the defaults it adds at most 180 s
  to a check.


## 12. PR 6 as built: benchmarks, security tests and what they found

**Benchmark** (`scripts/bench_image_qc.py`)

- Setup: the V5 engine on a local shop, which runs in its own process. The machine has 4 CPUs; each run is a fresh
  child process.
- Each page has three images:
  - its own product photo: a 1200 × 800 JPEG of 110 KB, with distinct bytes per address;
  - the shop logo, in the header;
  - one of 40 category banners, in page content.
- On every 20th page the product photo is a plain "Image coming soon" picture instead.
- Three modes: visual QC off, on, and on with OCR (Tesseract 5.3.4).
- Network time is zero on localhost, so this is the worst case for the decode and OCR share.

| Pages | Mode | Wall time | Images fetched | Images / s | Peak RSS (crawl) |
|---|---|---|---|---|---|
| 10,000 | off | 57.1 s, 67.9 s | 10,041 | 176, 148 | 143 MB |
| 10,000 | on | 102.7 s, 113.3 s | 10,041 | 98, 89 | 189 MB |
| 10,000 | on + OCR | 153.5 s, 149.2 s | 10,041 | 65, 67 | 190 MB |
| 50,000 | off | 260.8 s | 50,041 | 192 | 299 MB |
| 50,000 | on | 372.3 s | 50,041 | 134 | 345 MB |
| 50,000 | on + OCR | 513.5 s | 50,041 | 97 | 345 MB |

- **Runs:** 10K was run twice per mode, interleaved (off / on / OCR / off / on / OCR). 50K was run once per mode.
  A later 50K "on" run, made to keep its database for the memory comparison, took 456.9 s (110 images/s) against
  372.3 s: runs on this machine vary by up to about 20 %, so read single figures with that margin.
- **Cache hits:** the check's image cache served 19,959 of 30,000 references at 10K (66.5 %) and 99,959 of 150,000 at 50K
  (66.6 %). Each distinct image is fetched and decoded once.
- **Visual QC:**
  - at 10K it adds 45–46 s and 46 MB peak memory;
  - at 50K it adds 112 s (+43 %) and 46 MB.

  It decodes every distinct image, two at a time (`QC6_IMAGE_DECODE_CONCURRENCY`).
- **OCR:**
  - at 10K it adds 36–51 s for 500 plain pictures, about 0.1 s of wall time each;
  - at 50K it adds 141 s for 2,000 readings.

  At 50K the 2,500 plain pictures went over the cap (2,000 per check). The other 500 are recorded as `CAP` (not
  read), never as "no text". On a real site the network and the per-host rate limits hide much of this, but that was
  not measured here.
- **Post-crawl Image QC steps** on the check database: `image_qc.load`, `findings` and `summary`, placeholders, and
  the vision picks.

| Pages | Rows (placements) | load | image_qc | placeholders | vision picks |
|---|---|---|---|---|---|
| 10,000 | 30,000 | 0.26–0.40 s | 0.03–0.06 s | 0.31–0.42 s | 0.09–0.29 s |
| 50,000 | 150,000 | 1.35 s (0.87 s after fix 3) | 0.16 s | 1.76 s | 0.73 s |

- **Screenshots:** Image QC takes none. Part 3 reads the visit's existing records and screenshot; its cost is in
  section 9 (0.31 s for 10,000 measured images). Part 4's drawer shows the visit's screenshot.

**Found and fixed in this part**

1. **Tesseract oversubscribed the CPU beside a crawl.** Tesseract starts one OpenMP thread per core. Each of the two
   decode workers ran one, next to the crawl, and single readings took up to 9.5 s instead of 0.1 s: a 200-page
   run took 8–13 s instead of 2.5 s. Tesseract now runs with `OMP_THREAD_LIMIT=1` (`image_ocr._run`, tested), and
   readings are back to 0.09–0.16 s under load.
2. **The OCR cap counted per worker process, not per check.** The engine runs inside the worker. After 2,000
   readings in total across checks, every later check would have recorded `CAP` until a restart. Each check now
   starts its own count (`image_ocr.new_budget()` in `run_coverage`). The count is held in a context variable, which
   the check's tasks and decode threads inherit, so checks of different sites running at once never share or reset
   each other's count. A test runs two checks at once, then a third.
3. **Post-crawl memory.** `image_qc.load` parsed an image's stored facts once for every placement. It now parses them
   once per image and shares the dict; nothing downstream changes it. The output was checked identical (one hash
   over rows, findings, summary, placeholder findings, suggestions and vision picks) on the 10,000-page database.
   Peak memory of the steps went from 106 MB to 76 MB and `load` from 0.22 s to 0.15 s there. On a 50,000-page
   database (150,000 placements, the same hash check) the steps' peak went from 438 MB to 293 MB, and `load` from
   1.33 s to 0.87 s. In the benchmark process, which still holds the crawl's memory, the post-crawl peak went from
   618 MB to 495 MB.

**Security tests** (`tests/test_image_security.py`, 24 tests)

- **Decompression bombs** are refused from the header, never decoded, in under 5 s each: a PNG header claiming
  30,000², a GIF claiming 65,535², a JPEG frame rewritten to 60,000², and a real 49 MP PNG. A 36 MP JPEG just under
  the cap still decodes, at reduced scale.
- **Truncated files** (JPEG, PNG, WebP and GIF, cut at 50 % and at 10 %) and a PNG with a broken checksum never pass
  as OK.
- **Bounded cost:**
  - a PNG whose text chunk inflates to 64 MB is refused or ignored in under 5 s;
  - a 600-frame animation is counted in under 10 s;
  - OCR of a 6000 × 4000 plain picture gets a copy of at most 1,024 px.
- **Hostile content:** an SVG with script, an external `<image>` and the words "Image coming soon" is never
  rasterised and never read. HTML served as an image is not an image.
- **Redirects to private addresses:**
  - The engine's image fetch never requests a redirect to 169.254.169.254, 10.0.0.7, 127.0.0.1 or [::1], nor a
    private start address. All are "Blocked (SSRF)"; only robots.txt and the public addresses were requested.
  - The vision fetch refuses private addresses and never follows a redirect.
  - Without a test transport the site client is built on `safe_net.safe_transport`.
- **Page text and answers:**
  - Page text goes to the model as data, never into the system prompt.
  - Model answers that are lists, objects, HTML or over-long are kept as shortened plain text, or judge nothing.
- **Formulas:** text that starts with `=` (an alt text, a page address, a model's answer) stays text in the *Image QC
  problems* sheet.

**Shared banners and the repeated-picture rule** (changed after this benchmark, by the owner's decision)

In this benchmark each of the 40 category banners sits in page content on 250 pages of the one product template,
2.5 % of the template's pages. Part 2's `IMG_REPEATED_PLACEHOLDER` therefore reported 10,000 needs-review findings and
40 suggestions for them, next to the 500 real placeholder pages. On a real shop with promotional banners that is review
noise. Of the two narrowings considered (count only the page's first content picture; or leave out a picture served
from one address), the owner chose the second:

- A repeated picture served from **a single address on every page that uses it, with one description** (the same alt
  text, or none) is a shared banner and is not reported or suggested.
- It is still reported when its alt texts name **3 or more different things** (`VARIED_ALTS`): the classic
  `/img/no-photo.jpg` on many product pages, each alt naming its own product.
- The same picture at each product's own address is reported as before, whatever the alt texts say.

Measured with `scripts/bench_image_qc.py 2000 on` (same machine, same run otherwise):

| | `main` | with the change |
|---|---|---|
| `IMG_REPEATED_PLACEHOLDER` findings (needs review) | 2,100 | 100 |
| registry suggestions | 41 | 1 |

The 100 left are exactly the benchmark's real placeholder pages (every 20th page, at its own address); the 2,000
banner findings and their 40 suggestions are gone.

**Limits**

- The benchmark serves from localhost, so real network latency and per-host rate limits are not in these figures.
- 100K was not run.
- The vision step was not benchmarked against a real model; none was available here.
- CI runners don't install Tesseract, so the real-OCR tests run only where it is installed (here).

## 13. After PR 6: bulk review

Section 10 left out bulk review. It is built now, on the same decision as one image at a time (`qc6/image_review.py`).

- `POST /api/v2/sites/{id}/image-qc/reviews` takes `{fix_ids, decision, note}`, 1 to 200 ids. Editor or owner only;
  the site must belong to the caller's workspace (viewer: 403, another workspace: 403 / 404), and it is written to the
  audit log like a single decision.
- One transaction: every picked picture gets the decision, or none does. Each picture (rule and image key) is decided
  once, whichever of its problems were picked, so two addresses of one picture known by its content are one decision.
  An id that isn't an image problem of this site is refused and listed (`refused`), and the rest go ahead.
- The fixes move exactly as for one decision (the lifecycle's allowed moves only, with a fix event), and the decision
  is kept for later checks in the same way. QC's verdict is never changed: a needs-review problem a person confirmed
  in bulk still counts as needs manual review.
- The Images screen: editors and owners get a checkbox per problem, "Select all shown" (the first 200 when more are
  shown), Clear, the five decisions and an optional note. A new filter clears the pick. Viewers see no checkboxes.

## 14. After PR 6: the cropped preview

The drawer of a problem with a screenshot now shows the image itself, cut from the visit's screenshot and outlined,
with 24 px of the page around it (`web/src/views/imageCrop.ts`, `ImagePreview` in `ImageQc.tsx`).

- It is drawn in the browser from the screenshot the visit already saved: no new file, so the 500 MB evidence cap is
  not touched, and nothing changes on the server.
- The place comes from the browser check's evidence: `position` (the image's place on the page, the same whatever
  the scroll) and `box` (its drawn size). The visit's screenshot is the top of the page, the device's screen width
  (desktop 1366, mobile 412 CSS px) and up to two screens tall, so the scale is the screenshot's width over the
  screen width (the device's pixel ratio).
- When the image is further down than the screenshot shows, or the check didn't record where it is or on which
  screen, the drawer says so and shows the whole screenshot as before. An image cut by the screenshot's edge is
  shown as far as it goes, and the caption says it goes on. A rule that records no place (the placeholder rules)
  shows the whole screenshot with no note.
- The outline is a drawing over the screenshot, not evidence: the caption says what it is and links the whole
  screenshot.

## 15. After PR 6: an image a script replaces with a placeholder

Section 4 planned to combine the browser's `TEMPLATE_MISMATCH` with a placeholder file name or alt text. It is built
as its own rule, **`IMG_REPLACED_BY_PLACEHOLDER`**, in `qc6/image_rendered.py` (source `visit`), not as a second way
to raise `IMG_DEFAULT_PLACEHOLDER`.

- Why a separate rule: `IMG_DEFAULT_PLACEHOLDER` is raised and closed by the crawler (source `coverage`), which only
  sees the picture the HTML gives. The picture a script swaps in is never in the HTML, so on the next check the
  crawler's lifecycle would verify a problem it can't see. The new rule is raised and judged by the browser visits,
  on the pages and devices it was found on, like the other rendered-image rules.
- What it reports: the HTML gave the element address X; a script on the page then set its src to Y (the init script
  `FIRST_SRC_JS` keeps X, which is what makes the browser check's `TEMPLATE_MISMATCH`); the browser drew Y, visible;
  and Y's file name says it is a placeholder (the same words as part 2: "no-image", "placeholder", "coming soon" ...).
  Typically an `onerror` fallback. One fix per address X, one finding per page and device.
- Always **needs manual review** (confidence 0.6), never confirmed by itself: a swap can be intended.
- Not reported: Y an inline `data:` picture or without a placeholder name (a lazy loader's or a responsive swap), X
  itself a placeholder name (the crawler's rule reports that one), the element not drawn or hidden, a visit record
  from before schema 2. The alt text is not a signal here: it comes from the HTML, where the crawler's rule already
  reads it.
- Verification: verified when an element with address X was drawn and visible on that page and device without the
  swap (any size: a thumbnail counts), or the page's complete image list no longer has X; held (`image_not_measured`)
  when it is on the page but wasn't drawn, or the list was cut; unchanged where that page and device weren't visited.
  The four rendered-image rules keep their own rule of when an image is measured.
- Registered like the other image rules: severity medium, dimension content (those of `IMG_DEFAULT_PLACEHOLDER`),
  **not scored** (D4), on the Images screen, in the Image QC sheets and in bulk review, with its own checker
  (`image_swap`) in `RULE_CHECKER_MAP.md`.
- Evidence: `first_src` (X), `current_src` (Y), `browser_verdict: TEMPLATE_MISMATCH`, `signals`, the device, the
  element's place and box, and the visit's screenshot.
