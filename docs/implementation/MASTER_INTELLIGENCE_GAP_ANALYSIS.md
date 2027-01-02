# Website data intelligence: what exists, what is missing, what this initiative builds

Audit of the "ultimate master execution prompt" against the real repository, before any change. Base: `main`
6194289 plus the open pull requests named below. Nothing here is assumed: each row names the code or test it was read
from.

## 1. Architecture as found (kept)

| Part | What it is | Evidence |
|---|---|---|
| Web app | React 18 + Vite, built into `web/dist`; TanStack Query, Zustand | `web/package.json`, `web/src/views/*.tsx` (43 screens) |
| API | FastAPI, one app | `qc6/api/app.py` |
| Storage | PostgreSQL for sites, runs, pages, findings, fixes, fix events, visits; **one SQLite file per check** (`<data>/runs/<run>/coverage.db`, WAL) for the crawl's raw and normalised layers | `qc6/db/`, `qc6/workers/coverage.py`, `qc6/data_explorer.py` ("the database is in WAL mode") |
| Workers | in-process registry and job runner; crawl, coverage, visits, reports | `qc6/workers/runner.py`, `qc6/jobs.py` |
| Health score | 5 dimensions, **35 / 25 / 20 / 10 / 10**, as the brief requires | `qc6/domain/score.py:11` `WEIGHTS` |
| Rules | 231 rules in one registry, each with severity, scope, dimension and texts | `qc6/domain/rules.py` |
| Fix lifecycle | findings grouped into fixes by root-cause key; open, in progress, fixed (waiting for the next check), verified, won't fix; `regressed` when it comes back | `qc6/domain/fixes.py` |

No Redis, Celery, second crawler or new database: none is needed for anything below.

## 2. Gap matrix

Priority: **P1** builds in this initiative now, **P2** next, **P3** proposal only (needs a decision or is large).

| Module | Existing state | Gap | Required change | Priority | Evidence |
|---|---|---|---|---|---|
| Page attributes (6.1–6.7) | Extraction v5: title, description, robots, X-Robots-Tag, canonical(s), viewport, lang, hreflang, every H1–H6 in order, Open Graph, Twitter, charset, JSON-LD values with property paths and the original JSON-LD text, icons, manifest, resource hints. Actual values, with `MISSING` / `EMPTY` / `NULL` / `NOT RECORDED` kept apart | None for the fields listed | none | — | `qc6/seo_extract.py`, `docs/implementation/SEO_DATA_WORKBOOK.md`, sheets 02–07 |
 fix/land-stranded-stacks
| Image placement (6.8) | placement, alt and its quality, width / height attributes, loading, HTTP status, type, bytes, format, pixel size, SHA-256; Image QC separately | `title` and `decoding` attributes are not kept per image | add both to extraction | P2 | `data_workbook.py` dictionary: "srcset, sizes, fetchpriority, decoding and title attributes aren't kept" |
| Link placement (6.9) | anchor, rel, type, location, status, final URL, redirects; Link Audit separate | link `title` and `target` are not kept | add both to extraction | P2 | dictionary: "The link's title and target attributes aren't kept." |

| Image placement (6.8) | placement, alt and its quality, width / height attributes, loading, HTTP status, type, bytes, format, pixel size, SHA-256; Image QC separately | `title` and `decoding` attributes are not kept per image | **Done in the link / image attributes PR:** title, decoding, fetchpriority and sizes kept and shown on sheet 05 | P2 | `data_workbook.py` dictionary: "srcset, sizes, fetchpriority, decoding and title attributes aren't kept" |
| Link placement (6.9) | anchor, rel, type, location, status, final URL, redirects; Link Audit separate | link `title` and `target` are not kept | **Done in the link / image attributes PR:** both kept and shown on sheet 06 and in the links CSV | P2 | dictionary: "The link's title and target attributes aren't kept." |
 main
| Rule coverage (9) | each check stores which pages each page rule judged (`qc_seo_judged_rules`), the judged universe, checker errors; per-page NOT_TESTED / NOT_APPLICABLE | not shown anywhere as a per-rule table of eligible / checked / passed / failed / not checked / error | **coverage and data-quality sheet** | **P1** | `qc6/seo_status.py` `record_judged` |
| Pareto (10.2) | none | findings and affected pages per rule with share and cumulative share | **Pareto sheet** | **P1** | no `pareto` in `qc6/` or `web/src/` |
| Root cause (10.3) | fixes already group findings with one shared subject (one broken address linked from many pages is one fix); fixes carry a template | no view that says "this rule is on most pages of one template / one folder" and no confirmed-versus-inferred label | **root-cause sheet**: confirmed (one shared subject, or a site-wide rule) versus inferred (template, folder) | **P1** | `qc6/domain/fixes.py` docstring, `fx.template` in `data_workbook.inputs` |
| Pivot summaries (13) | the executive summary has a category × severity table (COUNTIFS) | pages by title / description / H1 / canonical / indexability status, issues by template, folder, language, spelling by word, link and image distributions | **pivot-summary sheet** of pre-aggregated tables, labelled as not Excel PivotTables, each naming its source sheet and column | **P1** | `_write_summary` |
| Reconciliation (16) | cross-report tests: totals, problems, tickets, score agree across reports | the workbook doesn't show its own totals against the database | **reconciliation sheet**: database count beside the workbook's rows, with match / differs and why | **P1** | `tests/test_report_correctness.py::test_totals_agree_across_reports` |
| Historical comparison (15) | Compare screen and API: ~20 site-wide measures, pages whose title / description / H1 / canonical / noindex / type / words / depth / links / weight / speed changed, new / fixed issues; Excel problem history (new, still open, came back, fixed) | the data workbook has no before / after of attribute values | attribute-change sheet from `qc6/compare.py`, with a scope warning | P2 | `qc6/compare.py`, `qc6/problem_history.py` |
| Remediation (11) | fix lifecycle, assignment, priority P0–P4 with the reason, owner and effort as labelled estimates, revalidation on the next check; Excel Status dropdown | "Blocked" and "Accepted risk" aren't states; "won't fix" is the nearest to accepted risk | mapping in the docs now; a new state changes the lifecycle, so it waits for the owner | P3 | `qc6/domain/fixes.py` transitions |
| Spelling (8) | content analysis with context sentence, element, suggestion, confidence, review band; allow list; review of findings | none found for the listed fields | none | — | `qc6/content_quality.py`, sheet 08 |
| GEO / AEO labelling (7) | rules and scorecard informational, not scored (D4), each rule's ruleset reference | the measured / rule-based / heuristic label isn't a column | add a "Basis" column to the issue sheets | P2 — built: `qc6/rule_basis.py`, a Basis column on 10–12, 17 and 20 | sheets 10–12 |
| PDFs (14) | executive and technical SEO PDFs, retrievable from the Report Centre | — | none | — | `qc6/seo_report_render.py`, `/seo/report.pdf?audience=technical` |
| Analyst UI (12) | Problems, Pages, Page SEO, Compare, Data Explorer (read-only SQL), Reports, Fixes screens | the Pareto / coverage / pivot tables only in Excel | an API and a screen reading the same functions | P2 | `web/src/views/` |
| Metric dictionary (5) | per-workbook data dictionary; scattered definitions | one place naming each metric's grain and denominator | section 4 below | **P1** | — |
| Performance (17) | measured before at 10K, 50K, 100K (crawl, reports, Excel) | 500K not measured | no new run in this initiative; the new sheets are measured on the 10K fixture | P3 | `docs/implementation/phase-5/`, earlier PERF-1 docs |

## 3. What is built now (P1), all in the detailed SEO data workbook

Sheets 20–24, added after the existing 19; nothing existing changes:

- **20 Pareto Analysis**: one row per rule.
- **21 Root Cause Analysis**: one row per group.
- **22 Pivot Summary**: pre-aggregated tables.
- **23 Coverage & Data Quality**: one row per rule judged, then the extraction facts.
- **24 Reconciliation**: database beside workbook.

Rules for all five:

- Findings and affected pages are always separate columns: one page with two findings of a rule is 2 findings and
  1 page.
- An inferred cause is labelled **Inferred**, never **Confirmed**.
- A page a rule didn't judge is **Not checked**, never **Passed**.
- A pre-aggregated table says so: none of them is an Excel PivotTable.

### Status

Built in `qc6/workbook_analysis.py` and tested in `tests/test_workbook_analysis.py` (units on a controlled dataset)
and `tests/test_data_workbook.py` (a real check on the neutral fixture shop). On that check, every compared
reconciliation row matches PostgreSQL. 7 deliberate mutants of the logic were each caught by a test. Sheet
descriptions: `docs/implementation/SEO_DATA_WORKBOOK.md`.

## 4. Metric dictionary (the definitions the new sheets use)

| Metric | Grain | Definition | Denominator / rules |
|---|---|---|---|
| Pages in the check | page of the check | rows of `pages` for the run | every fetched address, any status |
| Finding | page × rule × subject | a row of `findings` for the run | — |
| Affected pages (rule) | page | distinct `page_url` of the rule's findings in the run | a page counts once per rule |
| Fix | root cause | a row of `fixes` with at least one finding in the run | fix key = rule + subject (+ template) |
| Share of findings (Pareto) | rule | the rule's findings / all findings of the check | cumulative share sorted by findings, ties by rule |
| Eligible pages (rule) | page | the pages the coverage step analysed (the check's judged universe, `qc_seo_judged_meta.pages`) | from the check's own record |
| Checked pages (rule) | page | eligible pages the rule's checker ran on | `qc_seo_judged_rules` all / only / except / none |
| Failed pages (rule) | page | checked pages with a finding of the rule | — |
| Passed pages (rule) | page | checked − failed | never includes not checked |
| Not checked (rule) | page | eligible − checked | pages whose own checks failed or were incomplete are listed by reason (`qc_seo_judged_pages`) |
| Coverage % | rule | checked / eligible | blank when nothing was eligible, never 100 % |
| Template share (root cause) | template | pages of the template with the rule / pages of the template in the check | inferred when ≥ 80 % and ≥ 5 pages |
| Folder | URL | the first path segment (`/blog/x` → `/blog/`; the home page `/`) | — |

## 5. Not done, and why

- 500K-URL benchmark: not run. Earlier benchmarks stop at 100K on this machine (4 cores, 15 GB).
- New fix states (Blocked, Accepted risk): a change to the lifecycle; needs the owner's decision.
fix/land-stranded-stacks
- Extraction of link / image `title`, `target`, `decoding`: changes the crawl's stored record (extraction v6), and
  so gets its own PR with its own benchmark.

main
- Native Excel PivotTables: xlsxwriter, the workbook's writer, can't write them. The pivot tables are
  pre-aggregated and labelled so.
