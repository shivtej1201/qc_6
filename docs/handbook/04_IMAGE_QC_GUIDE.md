# Image QC Guide: Reviewing Image Problems

Where: **Images** (menu Intelligence). Technical reference: `docs/implementation/IMAGE_VISUAL_QC_GAP_ANALYSIS.md`.

Image QC is separate from the link and image **audit** (broken, redirecting, missing alt text), which stays on
**Links** and **Images** as before. Image QC looks at what the picture itself is and how the browser shows it.

## 1. What QC looks for

All Image QC rules are **not scored**: they are reported, and never change a score (decision D4).

| Rule | What it reports | How QC knows |
|---|---|---|
| `IMG_BLANK` | the image shows nothing | decodes the file |
| `IMG_DECODE_FAILED` | the file can't be decoded as an image | decodes the file |
| `IMG_ORIENTATION_INVALID` | the image relies on its EXIF orientation | reads the file |
| `IMG_DIMENSION_TOO_SMALL` | a social preview image is too small | reads the file |
| `IMG_DEFAULT_PLACEHOLDER` | a placeholder picture in the HTML (e.g. "no-image", "coming soon") | the file name in the HTML |
| `IMG_REPEATED_PLACEHOLDER` | the same picture is the main image of many different pages; shared banners are left out | compares pictures across pages |
| `IMG_DISTORTED`, `IMG_EXCESSIVE_CROP`, `IMG_UPSCALE_BLUR`, `IMG_ASPECT_RATIO_MISMATCH` | shown stretched, mostly cut off, shown larger than its real size, or width / height attributes that don't match its shape | the real-browser visit measures how it was drawn |
| `IMG_REPLACED_BY_PLACEHOLDER` | a page script swaps the image for a placeholder after the page loads (typically an `onerror` fallback); the crawler can't see this | the real-browser visit |
| `IMG_CONTEXT_MISMATCH`, `IMG_WRONG_VARIANT` | the main picture may not match the page, or may show another variant | an optional vision model; off unless an AI provider is set |

The browser checks run on a **sample**: up to 25 pages per template, a random device, up to 100 images a page. A page
not in the sample isn't judged, and a fix there stays as it is.

## 2. QC's verdict and your decision are separate

Every image problem has **QC's verdict**, which never changes:

- **Confirmed by QC**: the evidence is definite (for example, the file can't be decoded).
- **Needs manual review**: QC isn't sure; a person decides. It is **never** counted as a confirmed defect, even after a
  person confirms it in bulk.

A person adds a **decision**:

| Decision | Use when | What happens |
|---|---|---|
| Confirmed by a person | you looked, and it is a real problem | the fix stays open for its owner |
| False positive | QC is wrong here | dismissed; kept for later checks |
| Intentional | it is meant to be so (a deliberate placeholder) | dismissed; kept for later checks |
| Needs review | you can't tell yet | stays for someone else |
| Resolved (waiting for a check) | the image was fixed | the next check confirms it |

Always add a **note** that says why, especially for False positive and Intentional.

## 3. Review one image

1. **Images** → filter by rule or verdict.
2. Open a problem. The drawer shows the evidence. For browser findings it shows **the image cut out of the visit's
   screenshot**, outlined, with 24 px of the page around it.
   - The outline is a drawing over the screenshot, not evidence. The caption says so and links the whole screenshot.
   - If the image is further down than the screenshot reaches, or the check didn't record where it is, the drawer
     says why and shows the whole screenshot instead.
3. Pick a decision, add a note, save.

## 4. Review many at once (bulk review)

Editors and owners see a checkbox on each problem.

1. Filter to problems that are **truly the same** (same rule, same cause).
2. Tick them, or **Select all shown** (the first 200 when more are shown). **Clear** empties the pick; a new filter
   clears it too.
3. Choose the decision, add one note, apply.

It is **all or nothing**: every picked picture gets the decision, or none does. One picture known by two addresses
is decided once. Problems that aren't image problems of this site are refused and listed; the rest go ahead. Every
bulk decision is in the audit log, like a single one. Viewers see no checkboxes.

## 5. How a fix closes

Only a check closes an image fix: an image fix is **verified** when a later visit drew the image without the problem
on every page and device it was found on, or the page no longer has the image. If the image wasn't measured (not
drawn, hidden, too small, the image list cut at 100), the fix is **held**, not closed. A page or device not visited
leaves it unchanged.

## 6. Limits

- Screenshots are kept under a 500 MB evidence cap (decision D5).
- The vision rules need an AI provider; without one they don't run and nothing is reported.
- Visual checks run on the browser sample, not on every page.
