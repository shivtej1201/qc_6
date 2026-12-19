# SEO-1c — Cross-page SEO intelligence: design and acceptance criteria

Status: **design for owner review**. No code has been written for SEO-1c yet. Base: `main` @ `fa68b8f` (SEO-1b merged).
Scope source: master prompt §6 (6.1 canonical target validation, 6.2 mobile/desktop relationships, 6.3 duplicate
canonical analysis, 6.4 page relationship analysis). Planning source: `SEO_1_AUDIT_AND_DESIGN.md` §3, §4 and §7,
checked against the current code below.

## 0. Starting point: what already exists

| Master prompt item | Already implemented | Where |
|---|---|---|
| Canonical → 404 / 4xx / 5xx | `CANONICAL_TO_BROKEN` | `qc6/linkgraph.py` `canonical_problems` |
| Canonical → redirected URL | `CANONICAL_TO_REDIRECT` | same |
| Canonical → noindex page | `CANONICAL_TO_NOINDEX` | same |
| Canonical chains | `CANONICAL_CHAIN` (loops are folded in here today) | same |
| Duplicate canonical declarations on one page | `CANONICAL_MULTIPLE` + every href as evidence (SEO-1b) | V5 page audit, `qc_seo_elements` |
| Canonical to another host | `CANONICAL_CROSS_DOMAIN` (medium, scored) | `engine/qcv5/audit/seo_audit.py:303–306` |
| Canonical ≠ sitemap address | `CANONICAL_ELSEWHERE` | V5 |
| hreflang ↔ canonical / return links / targets | `HREFLANG_TO_NON_CANONICAL`, `HREFLANG_NO_RETURN_LINK`, `HREFLANG_TO_*` | cross-page / hreflang targets |
| Duplicate title / description / H1 / near-duplicate content | `TITLE_DUPLICATE`, `DESCRIPTION_DUPLICATE`, `H1_DUPLICATE`, `NEAR_DUPLICATE` | V5 cross-page, link graph (simhash) |
| "Judged" record for the five statuses | `rule_pages` → `qc_seo_judged_*` (SEO-1a) | `qc6/workers/coverage.py` |

**Gaps SEO-1c fills:**
- whether a working, indexable canonical target is actually **the same page** (content, product, page type);
- canonical **loops** reported as loops;
- **many unrelated pages → one canonical**;
- **mobile/desktop** pairs. This needs the `media` attribute of `rel=alternate` links *without* `hreflang`, which SEO-1b does not extract (it extracts hreflang alternates only);
- **mismatches between explicitly related pages**;
- a stored, per-page **relationship record** (source → target, kind, values on both sides, verdict) for the page screen now and SEO-1d's reports later;
- the **score guard**, which has to land before the first new rule (agreed when SEO-1b was redefined).

The score today:
- `snapshot_score` (`qc6/workers/analysis.py:437`) scores every open fix whose rule doesn't match `ENV_URL_%` (SQL `NOT LIKE`).
- Formula `qcv6-health-2.0` in `qc6/domain/score.py`.
- Any new rule would change the score silently.

## 1. Design

### 1.1 Score guard (first commit; no formula or weight change)
- New `qc6/domain/score_scope.py`:
  - `SCORE_EXCLUDED_PREFIXES = ("ENV_URL_",)` (today's behaviour);
  - `SCORE_EXCLUDED_RULES = frozenset({...every SEO-1c rule...})`;
  - `scored(rule) -> bool`.
- `snapshot_score` keeps its SQL and also drops fixes where `not scored(rule)`. Both `compute` and `explain` get the identical filtered list; `score.py` is untouched.
- Excluded fixes still appear everywhere (Problems, page cards, reports) with a **"Not scored"** chip and tooltip ("New rule: shown, but not counted in the health score until approved").
- A rule leaves the list only when the owner approves it. That is a one-line change with its own PR.

### 1.2 Extraction addition (`qc6/seo_extract.py`, `VERSION = 2`)
- Add `alternates`: `rel=alternate` links **without** `hreflang`, as `[{href, resolved, host, media, type, where, line}]`, capped at 20 and recorded in `truncated`. This captures desktop → mobile annotations (`media="only screen and (max-width: 640px)"`) as well as feeds and AMP-style alternates.
- Version-1 rows (checks from SEO-1b) have no `alternates`, so the mobile checks on them are **NOT_TESTED** (`not_extracted`), never PASS.
- The memory note from issue #77 applies. This adds at most a few hundred bytes per page that has alternates.

### 1.3 Cross-page analysis (new `qc6/seo_relations.py`)
- Runs inside the existing post-crawl `_link_intelligence` step, after `linkgraph.analyse`, on stored data only:
  - the page rows already loaded;
  - `on_page_seo_pages` (title, H1, `html_lang`, `noindex`, `schema_types`, `hreflang_json`);
  - the product record (name, identifier from `qc6/product.py`);
  - text simhash (`text_fps`), the page template, and `qc_seo_elements` (canonicals, alternates).
- No new HTTP requests, no second crawler. One lookup dict, built once.
- Its output has two parts:
  - findings, as `Item`s, into the existing fixes system;
  - the relationship record `qc_seo_relations(job_id, source_url, target_url, kind, verdict, data JSON)`, written to the check's own `coverage.db` with the same own-DB guard as SEO-1a/1b, so V5 source databases are never written.

**Related pages are only explicit relationships.** The master prompt says "Do not infer that two pages are related based only on similar URL strings". The relationship kinds are:
`canonical` (source → its canonical target), `hreflang` (page → alternate),
`mobile` (desktop ↔ mobile alternate), `canonical_group` (pages sharing one canonical).
URL similarity is used only to *explain* a legitimate variant (parameters, slash, case, `m.` host), never to *create* a relationship.

### 1.4 Rules (all new rules excluded from the score; severities proposed for approval)

| Rule (new) | Master § | Fires when | Not when | Proposed severity, scope |
|---|---|---|---|---|
| `CANONICAL_TARGET_MISMATCH` | 6.1 unrelated / different product / unexpected category | Canonical target fetched with HTML, 2xx, indexable, and: both pages have product data with **different identifiers**; **or** title (token Jaccard), H1 and content (simhash distance) all below thresholds; **or** a different page template with low similarity. Mixed signals give a medium "review" finding | Self canonical; target not fetched or not HTML (**NOT_TESTED**); target 4xx/5xx/redirect/noindex (left to `CANONICAL_TO_*`, no duplicate finding); legitimate variant with high similarity (parameters → clean URL, slash/case variant, confirmed mobile pair) | high (clear) / medium (review), page |
| `CANONICAL_LOOP` | 6.3 | A → B → … → A among fetched pages | Chains ending on a self-canonical page (`CANONICAL_CHAIN`, unchanged) | medium, page |
| `CANONICAL_SHARED` | 6.3 many / unrelated pages → one canonical | ≥ N pages (default 10) canonicalise to one target, and at least some of them are not legitimate variants of it (low similarity, different template or product) | Groups made only of parameter / sort / filter / slash / case variants or confirmed mobile pairs | low (informational), subject = the target |
| `MOBILE_ALTERNATE_NOT_RECIPROCAL` | 6.2 | Desktop page has `rel=alternate media=…` → mobile URL, but the mobile page doesn't canonicalise back; or the mobile page canonicalises to desktop and the desktop has no alternate back | Responsive or dynamic serving (same URL); no pair evidence (**NOT_APPLICABLE**); mobile page not fetched (**NOT_TESTED**) | medium, page |
| `MOBILE_PAIR_MISMATCH` | 6.2 / 6.4 | A confirmed pair whose title, H1, product identifier or structured-data types differ | Matching pair | low, page |
| `HREFLANG_LANG_MISMATCH` | 6.4 language | hreflang alternate `de` points to a fetched page whose `<html lang>` is another language (primary subtag compared) | Target without `lang` (NOT_TESTED), `x-default`, target not fetched | low, page |

- **No change to existing rules.** In particular `CANONICAL_CHAIN` keeps reporting loops as today, so a loop page gets both `CANONICAL_CHAIN` and `CANONICAL_LOOP` (decision D3).
- Indexability and canonical mismatches between hreflang pages are already covered (`HREFLANG_TO_NOINDEX`, `HREFLANG_TO_NON_CANONICAL`), so there are no duplicate rules for them.

### 1.5 `CANONICAL_CROSS_DOMAIN` and valid mobile pairs (6.2): evidence and proposal only
- Not changed in SEO-1c.
- The relationship record marks each `CANONICAL_CROSS_DOMAIN` page that is part of a **confirmed** mobile pair (reciprocal alternate + canonical).
- The PR reports how many such findings exist on the fixtures and on the 10K dataset. It includes a written rule-change proposal: "don't raise `CANONICAL_CROSS_DOMAIN` / `CANONICAL_ELSEWHERE` for confirmed pairs". The proposal shows its effect on fixes and score before and after, for a separate decision.

### 1.6 Judging and the five statuses (SEO-1a rules apply)
- New checker `seo_relations` in `rule_checkers.CHECKERS`. It is conclusive for a rule on a page only when the target(s) involved were fetched with HTML, in a whole, uncut, non-spot check.
- `CANONICAL_SHARED` is site-wide, so a spot or cut check gives NOT_TESTED.
- If the checker raises, its rules are NOT_TESTED (`checker_error`) and the check completes.
- The new rules join the SEO element cards (`seo_status.CATEGORIES`):
  - canonical: `CANONICAL_TARGET_MISMATCH`, `CANONICAL_LOOP`, `CANONICAL_SHARED`, `MOBILE_*`;
  - language: `HREFLANG_LANG_MISMATCH`.
  - The catalogue test's count changes from 134 to 140, deliberately and noted in the test.

### 1.7 Evidence (master §9; acceptance: "every cross-page finding must include source page, target page, actual values and explanation")
Every finding's evidence contains:
- `source`, `target` and `kind`;
- `actual`: the values on both sides (title, H1, status, indexability, template, product id, lang, similarity scores);
- `expected`, `explanation` and `method` (`stored crawl data; no extra requests`).

The page screen gets a **Related pages** section. It lists every relationship of the page: canonical target, hreflang alternates, mobile pair, canonical group size. It shows the values on both sides and the verdict, and keeps the evidence apart from recommendations, as in SEO-1b.

### 1.8 API and UI
- `GET /sites/{id}/page/seo` gains `relations` (additive; existing fields unchanged).
- Problems and page cards show the "Not scored" chip for excluded rules.
- Old checks show "relationships not analysed in this check".

## 2. Acceptance criteria
1. **Score guard:** formula and weights are byte-identical. A check whose only extra findings are SEO-1c rules gives an **identical score and explain** to the same check without them. `ENV_URL_*` behaviour is identical.
2. Each new rule has positive and negative fixtures, including every legitimate pattern in §1.4 ("Not when"), which must not fire. In particular a **valid mobile → desktop canonical is never reported by a new rule**.
3. Missing evidence is never PASS: target not fetched, not HTML, spot/cut check, v1 extraction or checker exception all give NOT_TESTED (or NOT_APPLICABLE when there is nothing to pair).
4. Every new finding's evidence has source, target, both sides' values and an explanation; the API and UI show the same values.
5. Existing findings and fixes are unchanged for all existing rules (the 10K findings hash for existing rules equals main's). Only new-rule findings are added.
6. `CANONICAL_CROSS_DOMAIN` and every other existing rule behave exactly as on main; the proposal is delivered as a document.
7. No new HTTP requests (the request count at 10K equals main's). No writes to V5 source databases (sha unchanged).
8. Pause/resume and killed-worker recovery give an identical `qc_seo_relations` and identical findings.
9. 10K, four alternating rounds against main:
   - check duration within +5 %;
   - SEO-1c analysis ≤ 5 s;
   - memory reported (peak within +5 % beyond SEO-1b's, or explained);
   - page SEO API p95 ≤ 50 ms;
   - Problems unchanged.
10. Full suite, SEO tests, resume, importer, e2e (axe, 320–1366 px, light and dark), typecheck and build pass on the exact final tree. Mutation tests cover the score guard, the NOT_TESTED paths, the legitimate-variant exclusions and the own-DB guard.

## 3. Tests (mapped to master §8 scenarios)
- 6 (canonical → 404) and 7 (→ noindex) are existing rules: regression tests show no duplicate new finding.
- 8 (valid mobile → desktop canonical): no new finding; the pair is PASS; `CANONICAL_CROSS_DOMAIN` is unchanged and marked "confirmed pair" in the relationship record.
- 13 (missing hreflang reciprocal): existing rule, unchanged.
- 23 (unrelated canonical): `CANONICAL_TARGET_MISMATCH` fires with full evidence; the different-product and different-template variants also fire.
- 24 (duplicate canonical groups): `CANONICAL_SHARED` fires for unrelated members and not for a parameter-only group.
- 18–21 (checker skipped / exception / interruption / resume) and 22 (historical check without the data): NOT_TESTED paths and identical resume.
- Score: an identical score and explain with and without SEO-1c findings.

## 4. Delivery (decision D1)

**Proposed: two PRs, each with full validation and a 10K comparison.**

| PR | Content |
|---|---|
| **SEO-1c.1** | score guard; extraction v2 (`alternates`); `qc_seo_relations`; `CANONICAL_TARGET_MISMATCH`; `CANONICAL_LOOP`; `CANONICAL_SHARED`; Related pages UI; "Not scored" chip |
| **SEO-1c.2** | `MOBILE_ALTERNATE_NOT_RECIPROCAL`; `MOBILE_PAIR_MISMATCH`; `HREFLANG_LANG_MISMATCH`; the `CANONICAL_CROSS_DOMAIN` evidence and proposal |

The alternative is a single PR. It is larger: about 6 rules, an extraction change, a score guard and new UI.

## 5. Limits
- Server HTML only.
- Product comparison needs product data on both pages; otherwise that signal is absent and not counted.
- Similarity thresholds are tuned on fixtures, are configurable, and are documented in the PR.
- `HREFLANG_LANG_MISMATCH` compares declared codes only. It doesn't detect the text's language; `LANG_CONTENT_MISMATCH` stays SEO-4.
- HTTP `Link`-header canonicals and alternates are still not read (SEO-1b decision 3).

## 6. Decisions for the owner
- **D1:** two PRs (1c.1 then 1c.2; recommended) or one.
- **D2:** proposed severities in §1.4, with **all six rules excluded from the score** until approved one by one.
- **D3:** keep `CANONICAL_CHAIN` unchanged, so loops get both `CANONICAL_CHAIN` and `CANONICAL_LOOP` (recommended: no existing-rule change). The alternative, moving loops out of `CHAIN`, changes an existing rule and needs explicit approval.
- **D4:** the `CANONICAL_SHARED` threshold: 10 pages by default (configurable per site).
- **D5:** `CANONICAL_CROSS_DOMAIN` gets evidence and a written proposal only in SEO-1c (required by the master prompt); any change is a separate approval.

## 7. As implemented in SEO-1c.1 (differences from the design above)

The owner approved D1–D5 as recommended. SEO-1c.1 delivers §1.1, §1.2, the canonical part of §1.3, the three
canonical rules of §1.4, §1.6–§1.8 for those rules. The mobile rules, `HREFLANG_LANG_MISMATCH` and the
`CANONICAL_CROSS_DOMAIN` evidence and proposal (§1.5) are SEO-1c.2. Where the implementation differs:

- **One severity per rule (§1.4 `CANONICAL_TARGET_MISMATCH`).** A fix's severity comes from its rule (`Item` has no
  per-finding severity), so "high (clear) / medium (review)" isn't possible without a seventh rule. Implemented: the
  rule (high) fires only on a clear mismatch. Mixed signals get verdict `review` in `qc_seo_relations`, with their
  evidence, shown under Related pages, and leave the rule NOT_TESTED on that page (never PASS).
- **Product identifier (§1.3).** `qc6/product.py` keeps only whether an identifier exists, not its value. Extraction
  v2 therefore also stores a JSON-LD Product node's own `product_id` (sku / gtin* / mpn value, ≤ 100 characters).
  Microdata identifiers are not compared.
- **Data sources (§1.3).** Title and H1 come from the SEO-1b extraction (`qc_seo_elements`, in memory during the
  check), not `on_page_seo_pages`. Pages without extraction (V5 imports, checks before SEO-1b) decide nothing.
- **Thresholds.** Title token Jaccard: same ≥ 0.5, different ≤ 0.2. H1: same ≥ 0.6 (or equal), different ≤ 0.2.
  Main-text simhash distance (64 bits): same ≤ 8 (`linkgraph.NEAR_DUP_BITS`), different ≥ 20. Verdict: different
  product ids → mismatch; URL variant or mobile pair with no "different" signal → variant; ≥ 2 different and none
  alike → mismatch; 1 different, none alike, other template → mismatch; ≥ 1 alike and none different, or ≥ 2 alike
  and 1 different → same; otherwise review.
- **Self canonical / no canonical.** `CANONICAL_TARGET_MISMATCH`, `CANONICAL_LOOP` and `CANONICAL_SHARED` read
  NOT_APPLICABLE on such a page, like the existing `CANONICAL_TO_*` rules.
- **Old checks.** The judged record gains `relations: true`; a record without it (a check made before SEO-1c) shows
  the three rules as NOT_TESTED (`rule_newer`), not PASS.
- **Catalogue count.** 134 → 137 in SEO-1c.1 (the remaining three rules come with SEO-1c.2).
- **Related pages (§1.7).** SEO-1c.1 shows the canonical relationship and the pages that name this page as their
  canonical (up to 50, mismatches first, with the total). hreflang and mobile relationships come with SEO-1c.2.

## 8. As implemented in SEO-1c.2 (differences from the design above)

SEO-1c.2 delivers the rest of §1.3 and §1.4 (`MOBILE_ALTERNATE_NOT_RECIPROCAL` medium, `MOBILE_PAIR_MISMATCH` low,
`HREFLANG_LANG_MISMATCH` low; all excluded from the score) and §1.5 as evidence plus a proposal
(`CANONICAL_CROSS_DOMAIN_PROPOSAL.md`, not applied). Where the implementation differs:

- **Extraction v3.** `qc6/seo_extract.py` adds `html_lang` (the first `<html lang>`). v2 already kept `media` on
  `rel=alternate` links. A target extracted before v3 has no `html_lang` key, so `HREFLANG_LANG_MISMATCH` reads
  NOT_TESTED for that link (never PASS).
- **Pair confirmation needs both sides.** The desktop page's `rel=alternate media` must name the mobile page, and that
  page's canonical must name the desktop page. Host names (`m.`) are never used. The reverse case (a mobile canonical
  pointing at a desktop page that names no alternate) can't be confirmed and isn't reported. That is a limitation.
- **One finding per difference (change to SEO-1c.1 behaviour, unmerged branch).** On a confirmed pair, a difference
  that 1c.1 would have reported as `CANONICAL_TARGET_MISMATCH` on the mobile page now gets verdict `mobile_pair` and is
  reported once, as `MOBILE_PAIR_MISMATCH` on the desktop page. The pair counts as different when the product ids
  differ, when title *and* H1 are both clearly different, or when the JSON-LD types are disjoint.
- **Judged record versions.** `relations` becomes a version number (1 = SEO-1c.1, 2 = SEO-1c.2). Each rule has a
  version it starts at, so a 1c.1 check shows the three new rules as NOT_TESTED (`rule_newer`) and keeps its canonical
  results.
- **N/A.** On a page that names no mobile version, the mobile rules read NOT_APPLICABLE (`no_mobile_alternate`). That
  needs a v2+ extraction; without one they read NOT_TESTED.
- **Hreflang reciprocity** stays with the existing `HREFLANG_NO_RETURN_LINK`. Nothing is duplicated.
- **`HREFLANG_LANG_MISMATCH` is page scoped (§1.4).** One finding per source page, subject empty. The evidence lists
  up to 20 mismatched targets (`targets`) and counts all of them. The page stores one `hreflang` row: totals, the
  page's own lang and its items. Kept items are every one that doesn't match or wasn't checked (up to 50), then up
  to 10 matching ones. A per-annotation design was measured first and rejected. At 10K pages in clusters of 50
  languages it produced 303,800 rows, 113 MB and 28 ms page reads, and a site whose every page says `lang="en"`
  would have produced one finding per annotation (about 490K).
- **Storage.** `qc_seo_relations` gets the primary key `(job_id, source_url, kind, target_url)` so that one page can
  hold several mobile rows, and an index on `(source_url, kind)` for page reads. The table is recreated when relations
  are stored, and it holds only the current check's derived data.
- **Catalogue count.** 137 → 140.
- **Related pages.** Adds "Mobile version" (both sides, the verdict, the media query, "on another host") and the
  language versions (verdict, declared lang, the page's own lang; non-matching first, with the total).
