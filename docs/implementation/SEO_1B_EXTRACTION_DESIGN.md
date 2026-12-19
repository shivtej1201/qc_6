# SEO-1b: extraction and validation coverage — design and acceptance

Status: **design for approval**. No product code is changed by this document.
Base: `main` at `56375d2` (SEO-1a merged, PR #75).

## 0. Which "SEO-1b"

Two documents use the name SEO-1b for different work:

| Source | SEO-1b means |
|---|---|
| Master prompt "SEO-1a to SEO-1e", §5 | **Extraction and validation coverage**: 11 element groups (title … structured data), every value traceable to source evidence, no rule behavior change, new rules excluded from scoring by default |
| `SEO_1_AUDIT_AND_DESIGN.md`, §phases | **Score guard** `SCORE_EXCLUDED_RULES` (generalises today's `ENV_URL_*` exclusion) + a "not scored" label |

This design follows the **master prompt** (the more recent, phase-by-phase plan). SEO-1b as designed here adds
**no rules**, so it does not need the score guard yet. The guard becomes necessary the first time a new rule is
added (SEO-1c cross-page conflicts at the latest); it is listed in §8 as a decision for the owner.

## 1. What is already extracted (inspected on a real 10K check's `coverage.db`)

Every crawled page already goes through the V5 `OnPageAuditEngine` (→ `on_page_seo_pages`, `on_page_source_pages`,
`on_page_link_relationships`, `on_page_image_relationships`) and the V6 parse-step scanners in
`qc6/workers/coverage.py` (`page_checks`, `seo_checks`, `schema_check`, `site_checks` → `qc_page_checks`,
`qc_schema_checks`, `page_scans`). The table marks, per item of master prompt §5, what exists and what is missing.

| §5 item | Already extracted (where) | Gap |
|---|---|---|
| **5.1 Title** text, length, missing, empty, duplicate | `title`, `title_length`, `title_count` (seo_pages); TITLE_MISSING / TITLE_DUPLICATE rules; pixel width (seo_checks) | empty vs missing not separable from stored facts (`title=''` covers both); similarity not supported |
| **5.2 Description** text, length, missing, empty, duplicate | `meta_description`, `_length`, `_count`; DESCRIPTION_MISSING / _DUPLICATE | empty vs missing, same as title |
| **5.3 Meta robots / X-Robots-Tag** | `meta_robots`, `x_robots_tag` kept **separately**; `indexable`, `noindex`, `nofollow` | individual directives (noarchive, nosnippet, max-snippet, unavailable_after …) not parsed into a list; per-bot (`googlebot`) meta not separated |
| **5.4 Canonical** every declaration, final value, resolution, host, target status | first `canonical_href` only; CANONICAL_MULTIPLE counts them; target status via link graph (CANONICAL_TO_BROKEN / _NOINDEX / _REDIRECT) | **every HTML declaration (href, head or body) not stored** — the "don't silently discard multiple canonicals" requirement is not met today; resolved absolute URL and target host not stored. Canonicals sent in the HTTP `Link` header are **not visible to V6 at all**: the engine's fetch keeps only six security headers (`SECURITY_HEADERS`) |
| **5.5 URL structure** | `url_length`, `normalized_source_url`; URL_* rules | path segments, query parameters, trailing slash, encoding: not stored (derivable from the URL, no extraction needed) |
| **5.6 Headings** H1–H6, empty, multiple H1, hierarchy, order | `h1_count`, first `h1_text`, `h2_count`, `heading_skips`; H1_EMPTY / H1_MULTIPLE / HEADING_LEVEL_SKIPPED | **H3–H6 not stored; heading order not stored; empty H2–H6 not detected or stored** |
| **5.7 Internal links** source, destination, anchor, follow, count, destination status | `on_page_link_relationships` (anchor_text(s), rel, scope, occurrences, validation_detail); `internal_links`, `internal_nofollow_links` | none for extraction (UI/API exposure only) |
| **5.8 External links** host, anchor, rel, status | same table (scope external) + validation | host not a column (derivable) |
| **5.9 Image alt** URL, alt, missing, empty, filename-like | `on_page_image_relationships`: `alt_present`, `alt_text` — **missing vs `alt=""` is already distinguishable** (only when the image audit is on) | filename-like / duplicate alt not flagged; with images off nothing is stored |
| **5.10 lang / hreflang** | `html_lang`, `hreflang_json`, `hreflang_count`, `hreflang_x_default`; reciprocity via `site_checks` | `media` attribute not kept; HTTP-header and sitemap hreflang not extracted |
| **5.11 Structured data** JSON-LD, types, properties, @id, RDFa, microdata | JSON-LD blocks / types / invalid (seo_pages + schema_check, incl. `@graph`); microdata **for Product only** | **@id and property names not stored; general microdata (`itemscope`/`itemtype`) and RDFa (`vocab`/`typeof`/`property`) not extracted at all** |

So the real extraction gaps are: **every canonical declaration, H1–H6 with order and empties, robots directives
as a list, hreflang `media`, JSON-LD `@id`/properties, general microdata, RDFa, empty-vs-missing title and
description, filename-like alt**. Links, images (with the image audit on), URL parts and most title/description
facts exist and only need to be shown.

## 2. Design

### 2.1 One extractor, in the existing parse step
New module `qc6/seo_extract.py`, called in `coverage.py`'s parse step next to `page_checks.scan` /
`seo_checks.scan` on the HTML that step already holds (nothing is fetched again; no second crawler or engine).
It returns a compact, capped dict per page:

```
{"v": 1,
 "title":       {"present": bool, "count": int, "text": str≤300},            # present+empty ≠ missing
 "description": {"present": bool, "count": int, "text": str≤500},
 "robots":      {"meta": [{"name": "robots|googlebot|…", "directives": [...] }], "header": [...]},  # kept apart
 "canonicals":  [{"href": raw, "resolved": abs|None, "host": str, "where": "head|body"}]  # all HTML ones, ≤20
 "headings":    [{"level": 1-6, "text": str≤200, "empty": bool, "pos": n}]   # document order, ≤200
 "hreflang":    [{"lang": str, "href": raw, "resolved": abs, "media": str|None}]  # ≤200
 "structured":  {"jsonld": [{"types": [...], "id": str|None, "props": [...]}],  # ≤50 nodes, ≤40 props each
                 "microdata": [{"itemtype": str, "props": [...]}],             # general, not only Product
                 "rdfa": [{"typeof": str, "vocab": str|None, "props": [...]}]},
 "images_alt":  {"missing": n, "empty": n, "filename_like": n, "examples": [...≤5]},
 "truncated":   [element names whose cap was hit]}
```

*As implemented* (`qc6/seo_extract.py`, `VERSION = 1`): the shape above with these differences — microdata and RDFa
property names are listed once per page (`microdata_props`, `rdfa_props`), not per item, because the server HTML
gives no reliable item boundary without a full tree; items carry `itemtype` / `typeof`, `vocab` and `line`.
Canonicals carry `line`; headings carry `line` and `from_alt` (text taken from an image's alt inside the heading);
title and description carry `empty`. The X-Robots-Tag header is not stored here: it is parsed at read time from the
header the crawl already stores (`on_page_seo_pages.x_robots_tag`), so meta and header stay apart. Table:
`qc_seo_elements(job_id, page_url, data)` in the check's own `runs/<id>/coverage.db`, `data` NULL where extraction
raised on that page (shown as "failed"); no table = check made before SEO-1b ("not extracted").

Each value is the **source evidence**: the raw attribute/text as found plus where it was found (`where`, `pos`).
Caps are recorded in `truncated`, so a capped list is never presented as complete. URL structure (§5.5) is derived
from the stored URL at read time — no extraction, no storage.

### 2.2 Storage
New per-check SQLite table in the check's own `coverage.db`:
`qc_seo_elements(job_id TEXT, page_url TEXT, data TEXT /* JSON above */, PRIMARY KEY (job_id, page_url))`,
written with the other parse-step results (same checkpoint, so pause/resume behaves like `qc_page_checks`).
No PostgreSQL migration. The V5 source database is never written (same own-database guard as SEO-1a).
Checks without the table (all earlier checks, V5/crawl-file imports) show "not extracted" for these values —
never an empty list presented as "none found".

### 2.3 Exposure (read-only)
- `GET /api/v2/sites/{id}/page/seo` gains `elements` (the dict above + derived URL parts) and each card's
  `actual` gains the new values (all canonicals, heading outline, directives, structured-data summary).
- Page screen SEO cards: an **evidence list** per card (e.g. Canonical shows every declaration with where it was
  found; Headings shows the H1–H6 outline in order with empties marked; Structured data shows JSON-LD / microdata /
  RDFa separately and says "types and properties found — not a full validation").
- No change to the Problems list in SEO-1b.

### 2.4 What does NOT change
No new rules; no change to any rule's behavior, severity or the score (formula, weights); CANONICAL_CROSS_DOMAIN,
V5 OnPageAuditEngine, crawler semantics, SSRF protections, fix identity and verification untouched. Statuses from
SEO-1a are unchanged: extraction feeds the evidence, not the PASS/FAIL decision. (Using new facts for *new* checks —
e.g. empty H2–H6 as a finding, all-canonicals conflicts — would be new rules: SEO-1c, behind the score guard.)

## 3. Acceptance criteria
1. Every §5 element in §1's table is either extracted into `qc_seo_elements`, already present elsewhere, or derived
   at read time — and the API returns it with its source location.
2. Multiple canonical declarations in the HTML are all kept (head and body), in order, with where each was found.
3. Headings H1–H6 are kept in document order with empties marked; `alt` missing vs `alt=""` stays distinct.
4. HTML meta robots and the `X-Robots-Tag` header stay separate in storage, API and UI.
5. JSON-LD, microdata and RDFa are reported separately; the UI never claims full structured-data validation.
6. Caps are recorded; a capped list is labelled incomplete.
7. Earlier checks and imports: "not extracted", never "none".
8. Existing findings, fixes, statuses and scores on the same input are identical before and after (regression
   fixture: same site, main vs branch → identical findings table and score).
9. V5 source database unchanged (importer sha256 test); nothing written outside the check's own database.
10. Resume: a paused and resumed check stores the same `qc_seo_elements` as an uninterrupted one.
11. Performance at 10K (same bench, main vs branch): crawl duration within +5 %, parse-step extraction time per
    page reported (p50/p95), `qc_seo_elements` size reported, page SEO endpoint p95 ≤ 50 ms, Problems endpoint
    unchanged within noise.
12. Full suite, SEO tests, browser tests (320–1366 px, light/dark, axe), typecheck, build, mutation tests on the
    extractor's safeguards (empty vs missing, all canonicals, order, caps flagged, own-database guard).

## 4. Tests (master prompt scenarios covered in SEO-1b)
Fixture pages for: normal page (1); missing title (2) and empty title; missing / empty description (4);
multiple canonicals in head + body (5); empty H1 (9) and empty H2–H6 (10); missing alt (11) vs
decorative `alt=""` (12); hreflang with media; JSON-LD with `@graph`, `@id` (14); RDFa (15); general microdata
(16); checker exception in the extractor (19: record says "not extracted" for that page, the check goes on);
interruption / resume (20, 21); historical check without the table (22). Scenarios 3, 6, 7, 8, 13 are existing
rules (regression only); 17, 18, 23–25 belong to SEO-1a / 1c / 1d.

## 5. Limits stated up front
- Structured data: types, `@id` and property **names** are extracted; values are not validated beyond what
  `schema_check` already does. The UI says so.
- Microdata / RDFa are parsed from the server HTML (not after JavaScript), with the same regex-tolerant approach as
  the existing scanners; malformed markup is reported as found, not repaired.
- Image alt facts need the image audit on (today's behavior); the extractor adds per-page alt counts from the HTML
  even with it off, labelled as "from the page HTML, image files not checked".
- Canonicals and hreflang sent in HTTP `Link` headers are not extracted: the V5 engine's fetch doesn't keep that
  header, and changing the engine is outside SEO-1b without approval (decision 3). The UI says "from the page HTML".
- Title similarity across pages ("where supported") is not part of SEO-1b; it is a cross-page check (SEO-1c).

## 6. Estimate and size
One new module (~400 lines), parse-step hook (~15 lines), storage (~30), API/cards (~150 TS, ~60 Python), tests
(~600). One PR.

## 7. Process
Branch `feature/qc6-seo1b-extraction` from `56375d2`. Implement → tests → full validation on the exact tree →
10K main-vs-branch comparison → separate PR → stop for approval. No merge, no deploy, SEO-1c not started.

## 8. Decisions for the owner
1. Follow the master prompt's SEO-1b (this document) and move the score guard to the start of SEO-1c (where new
   rules first appear)? — **recommended**.
2. Store extraction for every page (proposed; ~1–3 KB per page, measured in acceptance 11) rather than only on
   demand.
3. HTTP `Link`-header canonicals / hreflang: leave out of SEO-1b (proposed), or approve a one-line change to the V5
   engine's fetch to also keep the `link` response header (an engine change, so it needs explicit approval)?
