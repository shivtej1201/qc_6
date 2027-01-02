# Detailed SEO Data Workbook: Guide for Analysts

Where to get it: **Reports → Detailed SEO data workbook (Excel)**, or **SEO report → Download**. One workbook per check.
Technical reference: `docs/implementation/SEO_DATA_WORKBOOK.md`.

The workbook follows one order: **extract first, analyse second, recommend third.** Every page element has its own
row with the value the check found, a status and the recommended fix. Nothing is fetched again to build it.

## 1. How to read any cell

| You see | It means | Is it a pass? |
|---|---|---|
| PASS | no finding of the rules about this element on this page | yes |
| FAIL | a critical or high finding | no |
| WARNING | a medium finding | no |
| REVIEW | a low finding, or something a person should look at | no |
| INFO | optional, no rule asks for it | neither |
| N/A | doesn't apply here, or the link wasn't checked | **no** |
| MISSING | the element is absent | **no** |
| EMPTY | the element is there with no text | **no** |
| NULL | the page has no H1 | **no** |
| NOT RECORDED | the check didn't keep this value (an older check) | **no** |

Statuses come from QC's own rules (the worst finding on that page of the rules about that element), so the
workbook always agrees with the Problems screen.

## 2. The sheets

| Sheet | One row per | Use it to |
|---|---|---|
| 01 Executive Summary | – | the headline: category × severity, top fixes, worst pages, charts |
| 02 Page Inventory | page | the whole list: status, indexability, words, issues, top priority |
| 03 Metadata Details | page × element | titles, descriptions, canonicals, robots, hreflang, Open Graph … |
| 04 Heading Details | heading | H1–H6 in order, skipped levels, empty and duplicate headings |
| 05 Image Details | page × image | placement, alt text and its quality, size, status, format, fingerprint; title, decoding, fetch priority, sizes |
| 06 Link Details | page × link | anchor, rel, status, redirects; title, target |
| 07 Structured Data | JSON-LD property | each value with its path and status; invalid JSON-LD as one FAIL row |
| 08 Spelling & Grammar | finding | spelling, grammar and punctuation suggestions |
| 09 Content Details | text block | every text block with its place and visibility |
| 10 / 11 / 12 SEO / GEO / AEO Issues | finding | each finding once, on its category's sheet |
| 13 Technical Details | page | HTTP, redirects, response time, size, depth, robots, JavaScript signal |
| 14 Performance | browser visit | LCP, INP, CLS, TTFB, FCP rated by Google's thresholds |
| 15 Duplicate Analysis | duplicate group | same title, description, H1, canonical, content or image bytes |
| 16 Fix Priority | fix | the work list, P0 first |
| 17 Rule Reference | rule | every rule: severity, scope, whether scored, why / fix / verify |
| 18 Data Dictionary, 19 Method | – | what every column means; how the workbook was made |
| 20 Pareto Analysis | rule | which few rules make most of the findings |
| 21 Root Cause Analysis | cause | confirmed and inferred causes |
| 22 Pivot Summary | table × group | the counts for your report |
| 23 Rule Coverage | rule | how much of the check each rule really judged |
| 24 Reconciliation | measure | the workbook's numbers against the database's |

### More links than one sheet holds

Excel holds 1,048,576 rows a sheet. When a check has more links than that, **06 Link Details lists only the links
with a problem**, and **every** link is in **All links (CSV)** (SEO report → Download), with the same columns.
The Method sheet says how many links the check has and how many are listed. Any other list longer than a sheet goes
on over `<sheet>_2`, `<sheet>_3` …; nothing is cut.

## 3. The analyst sheets, in the order to read them

### 24 Reconciliation: read first

Each row compares a count from QC's database (pages, findings, fixes, pages and addresses with a finding) with the
workbook's own rows: **Matches**, **Differs** (with the reason) or **Not compared**. If any row says *Differs*, don't
present the figures: report it with the check number.

### 23 Rule Coverage: how much was really judged

For each rule: eligible pages, checked, passed, failed, not checked, no answer, not applicable, checker error, and
**coverage % = checked ÷ (eligible − not applicable)**. Every page is in exactly one state. A page the rule didn't
judge is **never** a pass. Site-level rules (robots.txt, server headers) are listed separately with their findings.
A check made before per-page states were kept shows an empty sheet that says so.

### 20 Pareto Analysis: where to start

Rules sorted by findings, with each rule's share and the running share. The rules marked **in the first 80 %** are
the "vital few". Findings and pages are separate numbers: one page with two findings of a rule is 2 findings, 1 page.

### 21 Root Cause Analysis: fix once, not per page

| Kind | What it means | What to do |
|---|---|---|
| **Confirmed** | one fix whose findings share one value (the same broken address) on more than one page | fix that one thing |
| **Inferred** | a rule on at least 80 % and at least 5 of a template's, folder's or the whole check's pages | a likely shared cause, **not proven**: open one example page before acting |

A group too small (under 5 pages) claims no cause.

### 22 Pivot Summary: the report numbers

Pre-aggregated tables (they are **not** Excel PivotTables: the writer can't make those): findings and pages by
category × severity, by template, by folder; pages by HTTP status class; rows of sheets 03–06 by element and status.
Each table names the sheet and column it counts, so any number can be traced back.

## 4. Basis: how QC knows

Sheets 10–12, 17 and 20 have a **Basis** column. It is a label only; it changes no rule, score or priority.

| Basis | Means | How to treat it |
|---|---|---|
| Measured | a quantity measured in this check (time, bytes, layout shift, pixels, a lab or field score, a status Google reports) against a stated threshold | as fact, for this check |
| Rule-based | a definite check of what the page or file contains | as fact |
| Heuristic | an estimate or similarity judgement (topic similarity, readability, spelling suggestions, image content, carbon estimate) | a signal to review, not proof |

"Not measurable" and "not checked" are per page, on 23 Rule Coverage.

## 5. Priority, kept apart from severity

| Priority | Rule |
|---|---|
| P0 | critical; or high and about indexing (robots.txt, search engines blocked, noindex in the sitemap, broken / invalid / noindex canonical, server errors, unreachable pages, redirect loops, head tags outside the head, hreflang to noindex) |
| P1 | high; or medium on at least 10 pages and at least 10 % of the check |
| P2 | medium |
| P3 | low |
| P4 | an observation QC reports but never scores (AI crawler access) |

Owner, effort and business impact on 16 Fix Priority are estimates and labelled so. Its Status dropdown is for your
own tracking: **changing it in the file does not change QC**. Change the status on the Problems screen.

## 6. Good practice

- Always say which check the numbers come from, and whether it was a whole-site check.
- Quote findings and pages as separate numbers.
- Never turn N/A, NOT RECORDED or Not checked into a pass, or leave them out of a denominator silently.
- Heuristic and Needs-manual-review items need a person's decision before they are reported as defects.
- The workbook was read back with openpyxl and recalculated in LibreOffice in the tests; it has **not** been
  validated in Microsoft Excel itself.
