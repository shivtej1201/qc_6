# Detailed SEO data workbook

`GET /api/v2/runs/{run_id}/seo/data-workbook.xlsx` — also in the Report Centre ("Detailed SEO data workbook (Excel)")
and in the SEO screen's Download menu. Code: `qc6/data_workbook.py`; ruleset IDs: `qc6/ruleset_refs.py`.

**Extract first, analyse second, recommend third.** Each page element gets its own row with the value the check found,
a status and the recommended fix. An absent value is shown as `MISSING`, an element with no text as `EMPTY`, and an
absent H1 as `NULL`. A value the check didn't keep is `NOT RECORDED`. None of these ever counts as a pass.

## One crawl, one extraction, several readers

Nothing is fetched or parsed again. The workbook reads three layers that the check already writes:

| Layer | Where | What |
|---|---|---|
| Raw | `coverage.db` (SQLite, one per check): `on_page_source_pages`, `on_page_link_relationships` + `on_page_validation_cache`, `on_page_image_relationships` + `on_page_image_validation_cache`; PostgreSQL `pages`, `visits` | HTTP status, redirects, response time, every link and image with its checked status; browser visits (Core Web Vitals) |
| Normalised | `coverage.db`: `qc_seo_elements` (qc6.seo_extract, **v5**), `on_page_seo_pages`, `qc_schema_checks` | each page's elements as parsed from the server HTML once, in the parse step |
| Findings | PostgreSQL `findings` and `fixes` | QC's rule results: one row per page and problem, grouped into fixes with status and texts |

Extraction v5 (`qc6/seo_extract.py`) adds the following to the same parse:
- JSON-LD scalar values with their property path (`offers.price`, `image[0]`), type and kind;
- the original JSON-LD text (20,000 characters per page);
- charset, content-language and a few named head meta tags (author, copyright, referrer, theme-color,
  application-name, generator, format-detection);
- icons, manifest and resource hints.

Every v4 field is unchanged. Values of other meta tags are still not kept, only their names and lengths, because they
can be private-looking tokens.

PostgreSQL is read once into a temporary SQLite file (findings, fixes, pages, visits), which is deleted afterwards.
The sheets are then streamed in xlsxwriter's constant-memory mode, so the build's memory does not grow with the
number of findings.

## Statuses come from QC's own rules

An element's status on a page is the worst finding, on that page, of the rules that are about that element
(`element_rules()`). So the workbook always agrees with the Problems list and the other reports, and it adds no second
set of thresholds.

| Status | Meaning |
|---|---|
| PASS | no finding of those rules on this page |
| FAIL | a critical or high finding |
| WARNING | a medium finding |
| REVIEW | a low finding, or something a person should look at (a generic anchor, alt text that is a file name, an image without width/height) |
| INFO | optional; no rule asks for it (favicon, charset); an image address used only in og:image or JSON-LD (it loads, nothing else is checked) |
| N/A | doesn't apply (alt text on an address that isn't an `<img>` tag), or the link wasn't checked |
| NOT RECORDED | the check didn't keep this value (a check made before extraction v5 has no JSON-LD values) |

Nothing here changes scoring. The per-page SEO, GEO and AEO scores use the scorecard's method restricted to one page.
Like the scorecard (decision D4), they are informational; QC's health score is unchanged.

## Sheets

| Sheet | One row per | Notes |
|---|---|---|
| 01 Executive Summary | — | Check facts, a category × severity table, the top 10 critical fixes and top 20 P0/P1 fixes (linked to 16), pages with the most issues, the most frequent problems, duplicate and schema summaries, immediate actions, and 5 charts. The counts are formulas over the detail sheets (`COUNTIFS`, `SUM`), with cached values so viewers that don't recalculate show them too. |
| 02 Page Inventory | page | status, redirects, type, language, title, description, H1, canonical, robots, indexability, words, images (`<img>` tags), links, schema types, issues, highest severity, top priority, SEO / GEO / AEO score |
| 03 Metadata Details | page × element | title, description, keywords, canonical(s), meta robots, X-Robots-Tag, viewport, lang, hreflang, Open Graph, Twitter, charset, content-language, named head meta, favicon / icons, manifest, resource hints; each with its count, character count, where it was found, duplicate group, status, issue and fix |
| 04 Heading Details | heading | H1–H6 in page order. Shows the text, level, count of the tag on the page, hierarchy ("skips from H2 to H4"), empty headings, text from image alt, duplicates on the page, and whether a question heading was answered. A page without an H1 gets a `NULL` H1 row. |
| 05 Image Details | page × image address | placement (`img.src`, `og:image`, `jsonld.image` …), alt text and its quality (missing / empty-decorative / file name / generic / too long / descriptive), width/height attributes, loading, HTTP status, type, bytes, format, pixel size and SHA-256 (Image QC), image issue |
| 06 Link Details | page × link | anchor, rel and follow / sponsored / ugc, type, location, HTTP status, final URL, redirects and chain; broken → FAIL, redirect → WARNING, empty or generic anchor → REVIEW, not checked → N/A |
| 07 Structured Data | JSON-LD property | block, format, schema type, property path, actual value, data type, status from the schema problems; invalid JSON-LD is one FAIL row with the parser error; the block's original JSON-LD is in the last column; microdata / RDFa are listed by type |
| 08 Spelling & Grammar | finding | spelling, grammar and punctuation findings of the content analysis (docs/implementation/CONTENT_QUALITY.md): page, element, original, suggestion, sentence, confidence, status (REVIEW for the review band) |
| 09 Content Details | text block | every text block with its tag, section, DOM path, language, word count and visibility |
| 10 / 11 / 12 SEO / GEO / AEO Issues | finding | each finding appears once, on the sheet of its category: page, rule, issue, category, severity, priority, evidence, expected, fix, why, whether it counts in a score, fix status |
| 13 Technical Details | page | HTTP, final URL, redirects, content type, response time, HTML size, depth, discovery, robots, JS-rendering signal, insecure resources, browser render difference |
| 14 Performance | browser visit | LCP, INP, CLS, TTFB and FCP, each rated good / needs improvement / poor by Google's thresholds; pages without a visit are not listed (no visit is not a pass) |
| 15 Duplicate Analysis | duplicate group | same title, description, H1, canonical target or content hash; same image bytes (INFO, not an error); the same address written differently. The first 50 URLs of each group are listed. |
| 16 Fix Priority | fix | see below |
| 17 Rule Reference | rule | all 225 rules with severity, scope, dimension, category, whether scored, why / fix / verify, and the ruleset IDs (C covered, P partly, N new) |
| 18 Data Dictionary, 19 Method | — | what every column and status means, and how the workbook is made |
| 20 Pareto Analysis | rule | findings, share and cumulative share of all findings, addresses affected, share of the check's pages, fixes; "in the first 80 %" for the rules needed to reach 80 % of findings |
| 21 Root Cause Analysis | cause | **Confirmed**: a fix whose findings share one value (the same broken address) on several pages. **Inferred**: a rule on at least 80 % and 5 of a template's, folder's or the whole check's pages, labelled a likely cause that is not proven |
| 22 Pivot Summary | table × group | pre-aggregated counts, not Excel PivotTables: findings and pages by category and severity, by template, by folder; pages by HTTP status class; rows of 03–06 by element and status. Each row names the sheet and column it counts |
| 23 Rule Coverage | rule | eligible, checked, passed, failed, not checked, no answer, not applicable, checker error, coverage %. The page view's order of states (`qc6.seo_status.rule_state`); a page the rule didn't judge is never a pass |
| 24 Reconciliation | measure | PostgreSQL's own counts (pages, findings, fixes, pages and addresses with a finding) beside the workbook's rows, with Matches / Differs and the reason for a difference |

Sheets 08 and 09 come from the check's content analysis. A check without it (made before content quality, or with it
turned off for the site) has a note on both sheets instead of rows.

A list longer than Excel's 1,048,576 rows continues on `<sheet>_2`, `<sheet>_3` and so on. Nothing is cut, and the
summary formulas count every part.

### Very large checks: the links sheet and the links CSV

A check of 500,000 pages can have around 21 million links, far more than Excel's 1,048,576 rows a sheet. By the
owner's decision:

- When the links fit in one sheet (up to 1,048,575 rows), **06 Link Details lists every link**, exactly as before.
- When they don't, **06 Link Details lists only the links with a problem** (FAIL, WARNING or REVIEW; a problem list
  longer than a sheet still goes on to `06 Link Details_2`). The Method sheet says how many links the check has and
  how many are listed.
- **Every link of any check** is in the links CSV, `GET /api/v2/runs/{id}/seo/data-links.csv` (*All links (CSV)* in
  the SEO report's Download menu), with the same columns as 06 Link Details. It is UTF-8 with a byte-order mark, and
  its cells are written with `qc6.sheet_safe`, so a crawled value never starts a formula.

## Fix priority (P0–P4), kept apart from severity

| Priority | Rule |
|---|---|
| P0 | critical, or high and about indexing (robots.txt, search engines blocked, noindex in the sitemap, broken / invalid / noindex canonical, server errors, unreachable pages, redirect loops, head tags outside the head, hreflang to noindex) |
| P1 | high, or medium on at least 10 pages and at least 10 % of the check |
| P2 | medium |
| P3 | low |
| P4 | an observation QC reports but never scores (AI crawler access: the site owner's choice) |

Owner, effort and business impact are labelled as estimates.
- The Status column has a dropdown: Open, In progress, Fixed - waiting for next check, Verified fixed, Won't fix,
  Rejected, False positive and Reopened. It starts from the fix's state in QC. Changing it in the file doesn't change
  QC.
- The revalidation column reads the fix's history: new in this check, still found in this check, came back after it
  was fixed, marked fixed (the next check will confirm), or fixed (a later check confirmed it).
- The cache key includes the fixes' last change, so changing a fix's status in QC rebuilds the workbook.

## Tests

`tests/test_data_workbook.py` has 24 tests.
- **Units:** priority, URL keys, alt-text quality, categories, the summary formula over a continued list, the row-limit
  split (7 rows with a 3-row limit become 3 sheets, with every row once and in order), and that element rules are real
  rules.
- **A real check:** it crawls a 6-page neutral fixture shop on 127.0.0.1 and reads the downloaded workbook with openpyxl.

Each real-check assertion compares an exact cell value with the check's own findings. The brief's 30 scenarios:

| # | Scenario | Here |
|---|---|---|
| 1 | correct / missing title | ✓ value, count, character count, status = the title rules' worst finding |
| 2 | duplicate titles | ✓ same group ID on both rows, group on 15 with count 2 |
| 3 | correct / incorrect H1 | ✓ correct H1 PASS; empty H1 shown `EMPTY` |
| 4 | multiple H1 | ✓ both rows, count 2, REVIEW from H1_MULTIPLE |
| 5 | missing description | ✓ empty description shown `EMPTY` (0 characters) with DESCRIPTION_MISSING |
| 6 | duplicate descriptions | ✓ |
| 7 | broken canonical | partly: the canonical's actual value is asserted; the rule itself is tested elsewhere |
| 8 | noindex | ✓ robots value, inventory "not indexable" |
| 9 | broken links | ✓ FAIL, 404, anchor |
| 10 | redirect chains | not in this test; the columns come from the link records tested elsewhere |
| 11 / 12 | missing / incorrect alt | ✓ missing FAIL, file name REVIEW, og:image N/A |
| 13 | invalid JSON-LD | ✓ one FAIL row with the error, status = the finding's severity |
| 14 | missing schema properties | partly: SCHEMA_RECOMMENDED_MISSING findings reach the issue sheet; the property rows aren't asserted |
| 15 | duplicate schema | not tested |
| 16 | incorrect prices | not in this workbook (component data checks, WI-9, have their own workbook) |
| 17–21 | spelling, grammar, Indian English, Marathi / Hindi, mixed language | content-quality part, not this one |
| 22 | JavaScript-rendered pages | partly: browser visits feed 13 and 14; not in this test |
| 23 | hidden content | not checked (server HTML) |
| 24 | duplicate content | partly: content-hash groups are built; not asserted |
| 25 / 26 | sitemap errors, robots.txt | covered by the sitemap and scorecard tests, not here |
| 27 | performance measurement failures | not asserted (no visit → no row, never a pass) |
| 28 | large pages | not tested here |
| 29 | multiple page types | not tested here |
| 30 | Excel export and re-import | ✓ read back with openpyxl. Sample: every summary formula recalculated by LibreOffice gives no error and equals the value stored beside it (a test checks the stored values against the detail rows). Not validated in Microsoft Excel. |

The brief also says every test should verify the issue classification, the summary aggregation and that no finding is
duplicated:
- **Classification:** each element's status is compared with the findings of its rules.
- **Aggregation:** every category × severity cell is a `COUNTIFS` whose value equals a count of the issue rows, and the
  total equals the number of findings.
- **No duplicates:** the three issue sheets together hold exactly the check's findings, each once.

## Basis: Measured, Rule-based, Heuristic

10–12 Issues, 17 Rule Reference and 20 Pareto Analysis have a "Basis" column (`qc6/rule_basis.py`). It says how
the rule reaches its verdict. It is a label only: no rule, threshold, score or priority changes.

- **Measured:** a quantity measured in this check (time, bytes, layout shift, rendered pixels, a lab or field score,
  a status Google reports), compared with a stated threshold.
- **Rule-based:** a deterministic check of what the page or file contains.
- **Heuristic:** an estimate or a similarity judgement (topic similarity, readability, spelling suggestions, image
  content, a carbon estimate). It is a signal to review, not a proof.

The label follows the rule's checker, with named exceptions. Of the 231 rules, 199 are Rule-based, 19 Measured and 13
Heuristic. "Not measurable" and "not checked" are per page, in 23 Rule Coverage.

## The analyst sheets (20–24)

`qc6/workbook_analysis.py`. They read the same rows as the other sheets and add no threshold, score or rule of their
own. The metric definitions (grain, denominator) are in `docs/implementation/MASTER_INTELLIGENCE_GAP_ANALYSIS.md`,
section 4.

- Findings and pages are separate numbers throughout: one page with two findings of a rule is 2 findings, 1 page.
- A share with nothing to divide by is blank, never 0 % or 100 %.
- Shares of pages count pages of the check only. Findings on robots.txt, sitemaps or link targets are counted in the
  findings tables, as "(not a page of the check)".
- Rule coverage with no page record (a check made before per-page states were kept, or an imported one) is an empty
  sheet that says so. It never shows a rule as passed.
- Passed includes pages where a rule had nothing to judge (a page without images for an image rule). The page view
  shows those pages as not applicable.
- Rules judged for the host (robots.txt, server headers) are listed with their findings only.

## Limits (what the workbook does not show)

- Heading visibility is not checked (server HTML).
- Link `title` / `target` (sheet 06) and image `title` / `decoding` / `fetchpriority` / `sizes` (sheet 05) are kept
  from checks made with this version on: the first non-empty value on the page's tags for that address, as Rel.
  A check made before shows `NOT RECORDED` in those columns; a picture that isn't an `<img>` (og:image, CSS) shows
  blank. `srcset` candidates are rows of their own (Placement `img.srcset`).
- Microdata and RDFa are listed by type; their property values are not kept.
- Values of meta tags other than the named ones are not kept (privacy), only their names and lengths.
- Pages rendered only with JavaScript: the sheets read the server HTML; browser visits exist for a sample of pages per
  template (decision D2).
- Performance figures exist only for pages QC's browser visited.
- Microsoft Excel has not been used to open the file; LibreOffice has.
- Scale: see the measured figures below. 500,000 pages has not been measured.

## Measured

Sheets 20–24, the functions alone on synthetic data (20 templates, 20 folders, 15 findings per page over 60 rules,
a page record with every rule), measured on a 4-core container while another test run was using it:

| Pages | Findings | Pareto | Root cause | Pivot | Coverage | Peak memory |
|---|---|---|---|---|---|---|
| 10,000 | 150,000 | 0.3 s | 1.1 s | 1.1 s | 2.2 s | 46 MB |
| 100,000 | 1,500,000 | 3.6 s | 12.0 s | 11.1 s | 10.8 s | 286 MB |

This is not a crawl benchmark.

For the whole workbook, see the PR descriptions for the figures measured on a 10,000-page local benchmark site with
the site's default request rates.
