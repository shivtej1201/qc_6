# Website Intelligence — WI-A: first rules from the server HTML

The small, browser-free items from `WI_0B_REFERENCE_ANALYSIS.md` section 4A. They read the HTML the crawl already
holds; nothing is fetched again and no browser is used.

## New rules (not scored)

All three are listed in `qc6/domain/score_scope.SCORE_EXCLUDED_RULES`: they are shown everywhere (Problems, the page
screen, reports, the SEO workbook) marked "Not scored", and the health score does not change. Their severity can be
approved later, as was done for the SEO-1c rules.

| Rule | Severity | Scope | What it finds | Checker |
|---|---|---|---|---|
| `HEAD_VALUE_UNFILLED` | high | template | A template value left empty in the title, meta description, og:title / og:description or twitter:title / twitter:description: template code (`{{price}}`, `${emi}`, `[object Object]`), `undefined` / `NaN`, a currency sign with no amount (`₹ /month`, `Rs. only`, `EMI from ₹`), empty brackets, or a linking word followed by nothing (`at .`) | `seo_scan` |
| `IMAGE_ALT_IS_FILENAME` | low | page | Alt text that reads like a file name or camera code (`IMG_1234`, `front-view-2.jpg`), or that is the image's own file name without spaces | `seo_scan` |
| `OG_IMAGE_SHARED` | low | subject (one fix per image) | One og:image on the pages of 10 or more different products (2xx pages with product data). Products are told apart by their JSON-LD identifier, else their title, so variant addresses of one product sharing a photo are not counted twice | `og_shared` (new) |

Notes on each:

* `HEAD_VALUE_UNFILLED` patterns were chosen to avoid ordinary text: "Null and void", "Prices in $ and €",
  "Rs. 2,999 only", "Mrs. Smith" and "Undefined behaviour in C" are not reported (see the tests).
* `IMAGE_ALT_IS_FILENAME` reuses `qc6.seo_extract.filename_like`, which the SEO elements already used as evidence.
  A descriptive alt that matches a descriptive file name with spaces ("Kettle front view" on kettle-front-view.webp)
  is fine.
* `OG_IMAGE_SHARED` compares every product page, so it follows the other whole-site rules:
  * a spot or cut check never confirms it fixed;
  * a failed page holds it (`site_incomplete`), and so do robots-blocked pages;
  * it is judged only when every HTML page has a scan record without an SEO scan error.
  * The threshold (10) is the same as `CANONICAL_SHARED`.

Checks recorded before these rules existed show them **Not tested** ("This check ran before this rule existed"),
never Pass: the judged record now carries a `rules` number (`qc6.seo_status.RULES_SINCE`).

## SEO elements version 4 and the "SEO tags" sheet

`qc6.seo_extract` now also keeps, per page:

* meta keywords and viewport;
* the Open Graph tags (title, description, image, url, type, locale, site_name) and Twitter card tags;
* the page's other named meta tags, by **name, whether empty and length only**: their values are not stored;
* tag manager container IDs found on the page;
* the number of scripts, and how many are loaded from a file.

The SEO workbook has a new **SEO tags** sheet with one row per HTML page:

* the columns: title, description, keywords, canonical, robots, viewport, the seven og: tags, twitter:card, other
  and empty meta tags, tag manager IDs, schema types, H1 / H2 / hreflang counts and script counts;
* pages read before version 4 say "not recorded" in those columns instead of looking empty;
* like every list in the workbook, long lists go on over `SEO tags_2`, `_3` … and are never cut.

The workbook's cache key includes `seo_report_render.XLSX_VERSION` (now 2), so workbooks built before this change are
rebuilt with the new sheet.

## Not in this step

From WI_0B section 4A:

* the optional site settings for expected hreflang languages and required custom meta tags: they need a settings
  screen and come with WI-1's site configuration;
* a script-count target and per-page-type benchmarks: WI-6, the report layer.
