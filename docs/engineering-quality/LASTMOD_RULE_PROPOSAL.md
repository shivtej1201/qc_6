# Sitemap `<lastmod>` rule proposal

| | |
|---|---|
| Status | **Proposed but not implemented.** Nothing here changes scoring, rule severity or findings |
| Based on | `main` at `496a5f2` (Sitemap QC P2, PR #151) |
| Decision needed from | the product owner: which proposed rules to build, all of them unscored |

## 1. What QC does today (tested and verified)

| Behaviour | Where | Tests |
|---|---|---|
| A value is valid when it is a W3C datetime: `YYYY`, `YYYY-MM`, `YYYY-MM-DD`, or a date with time (`hh:mm`, optional seconds and fraction) and a zone (`Z` or `±hh:mm`). Calendar dates, times and offsets (at most ±14:00) are checked | `lastmod_ok` in `engine/qcv5/crawler/sitemap_extractor.py` | `tests/test_sitemap_lastmod.py` (37 tests) |
| Per sitemap file, QC counts URLs with a missing, an invalid and a future value: `lastmod: {missing, invalid, future}` | `lastmod_stats` | same |
| *Future* means more than one day after the check (`LASTMOD_FUTURE_GRACE_S = 86400`), comparing the earliest moment the value can mean (a date without a time is midnight UTC) | `lastmod_when` | same |
| The counts are shown in the **Sitemap files** detail | `web/src/views/Sitemaps.tsx` (`lastmodText`) | `web/src/views/__tests__/sitemap-inventory.test.tsx` |
| An invalid value is a finding: **SITEMAP_FORMAT_INVALID**, per file (medium, **not scored** by owner decision 2026-12-26) | `qc6/workers/coverage.py` | `tests/test_sitemap_audit.py`, `tests/test_sitemap_lastmod.py` |
| Missing and future values raise **no finding** | | `tests/test_sitemap_lastmod.py` |

The catalogue still holds **SITEMAP_LASTMOD_INVALID**, **SITEMAP_LASTMOD_FUTURE** and **SITEMAP_LASTMOD_MISSING** (low, scored), but no V6 check produces them. They exist for imported V5 history (`NO_V6_PRODUCER`, checker `v5_sitemap_files`). **Giving them a V6 producer would change health scores**, because they are scored. Excluding them from the score instead would change the score of imported history. Either way it is a scoring change, so this proposal uses **new, unscored rule IDs**.

## 2. Assessment by kind of problem

| Kind | Is it a defect? | Actionable for the site owner? | False-positive risk | Recommendation |
|---|---|---|---|---|
| **Invalid** (not a W3C datetime, impossible date, offset beyond ±14:00) | Yes: the protocol requires W3C datetime, and search engines ignore an unreadable value | Yes: fix the generator | Low: the parser follows the W3C profile exactly | **Keep as is** (SITEMAP_FORMAT_INVALID, unscored) |
| **Missing** in every URL of a file | No: `<lastmod>` is optional | Sometimes: dates help search engines recrawl changed pages, if they are accurate | Medium: a deliberately date-less sitemap is valid | **Informational** finding at file level (LM-1) |
| **Missing** in some URLs | No | Rarely | Medium: often legitimate (pages without a known change date) | **Statistic only** (already shown) |
| **Future** (more than one day ahead) | Yes: no page changed in the future | Yes: usually a time zone or generator bug | Low with the one-day grace; higher for sites that publish scheduled content with future dates | **Informational** finding (LM-2) |
| **Excessively old** (for example over 5 years) | Not by itself | Rarely: genuinely static pages are fine | High: legal pages, archives and evergreen content are old by nature | **Statistic only** (LM-4), never a finding |
| **Uniform** (every URL in a file has the same value) | Usually yes: the value is the generation time, not each page's change | Yes: search engines stop trusting dates that are always "now" | Medium: a site rebuilt in one deploy can be legitimately uniform | **Informational** finding (LM-3), only on files with enough URLs |
| **Precision** (`YYYY` or `YYYY-MM` only) | No: valid W3C datetime | Low | High as a problem; useful as context | **Statistic only** (LM-5) |

## 3. Proposed rules

All proposed findings are **informational**:
- added to `SCORE_EXCLUDED_RULES` (`qc6/domain/score_scope.py`) when introduced, as the policy there requires;
- shown in Problems and reports, marked "Not scored";
- `low` severity, `technical` category.

No existing rule, weight, severity, priority or fix identity changes.

### LM-1 SITEMAP_LASTMOD_ABSENT (informational finding, per file)
- **Definition.** A sitemap file with at least `N_MIN = 20` URLs, none of which has `<lastmod>`.
- **Detection.** `lastmod.missing == urls` in the file record (already computed by `lastmod_stats`).
- **False positives.** A site that chooses not to publish dates. Mitigated by the wording ("optional; add only if accurate") and by keeping it unscored.
- **Example.** `https://www.example.test/sitemap-pages.xml`: 120 URLs, 0 with `<lastmod>`.
- **Fix text.** "Add a `<lastmod>` for each page, from the page's real last change, or leave dates out. Inaccurate dates are worse than none."
- **Tests.** File at `N_MIN` (raised) and at `N_MIN − 1` (not raised); one URL with a date (not raised); index files (not raised: an index lists sitemaps, not pages).

### LM-2 SITEMAP_LASTMOD_IN_FUTURE (informational finding, per file)
- **Definition.** At least one URL in the file has a value more than `LASTMOD_FUTURE_GRACE_S` (one day) after the check.
- **Detection.** `lastmod.future > 0`; the evidence lists up to 5 URLs with their values.
- **False positives.** Scheduled publishing with future dates; a server clock far ahead. The one-day grace absorbs time zones.
- **Example.** `2027-03-01` in a check run on `2026-12-27`.
- **Fix text.** "Set dates from each page's real last change; check the generator's time zone."
- **Tests.** Exactly at the grace (not raised); one second past it (raised); `+14:00` and `-12:00` zones; date-only values at midnight UTC.

### LM-3 SITEMAP_LASTMOD_UNIFORM (informational finding, per file)
- **Definition.** A file with at least `N_MIN` URLs with a valid date, all with the identical value.
- **Detection.** The extractor keeps the first value and a "differs" flag per file: one comparison per URL, no extra memory.
- **False positives.** A single full deploy. Mitigated by `N_MIN` and the wording.
- **Example.** 5,000 URLs, all `2026-12-27T00:00:00+00:00`.
- **Fix text.** "Use each page's own last change date, not the time the sitemap was generated."
- **Tests.** All equal (raised); one differs (not raised); below `N_MIN` (not raised); invalid values ignored.

### LM-4 Oldest and newest value (statistic, no finding)
- Per file, the earliest and latest valid value, shown in the Sitemap files detail next to the existing counts.
- No threshold, so no false positive.

### LM-5 Precision mix (statistic, no finding)
- Per file, counts of year-only, month-only, date-only and date-time values, shown in the same detail.

## 4. Scoring implications

| Option | Score effect | Recommended |
|---|---|---|
| New unscored IDs LM-1 to LM-3, statistics LM-4/LM-5 (this proposal) | **None**: excluded from the score on introduction | Yes |
| Give the existing SITEMAP_LASTMOD_* rules a V6 producer | Scores fall for every site with missing or future dates | No: needs an owner decision on scoring |
| Exclude the existing SITEMAP_LASTMOD_* rules from the score and produce them | Scores of imported V5 history change | No |

Making any LM rule scored later needs its own explicit approval, as for SITEMAP_FORMAT_INVALID.

## 5. Reporting and UI implications

- **Sitemap files** detail: add oldest/newest (LM-4) and the precision mix (LM-5) beside the existing `missing / invalid / future` text.
- **Problems** and reports: LM-1 to LM-3 appear like other file-level sitemap findings, with the "Not scored" marker; the evidence names the file and up to 5 example URLs.
- **Fix verification**: each LM finding is judged by the sitemap read of the next whole-site check, like the existing sitemap file rules. The read must have seen the whole file; a check that stopped at a limit leaves the finding unchanged.
- **Excel / PDF**: the findings flow through the existing sitemap sections; no new sheet.
- **Performance**: LM-1, LM-2 and LM-4 use figures already computed; LM-3 and LM-5 add a constant amount of work per URL. A benchmark of the sitemap stage at 100K URLs should confirm no measurable change (P2 baseline: median 4.075 s).

## 6. Implementation outline (when approved)

1. Extend `lastmod_stats` with `oldest`, `newest`, `uniform` and the precision counts (extractor, with tests).
2. Add the three rules to `qc6/domain/rules.py` and `SCORE_EXCLUDED_RULES`, with a producer in `qc6/workers/coverage.py` and a checker entry in `qc6/domain/rule_checkers.py`.
3. UI: extend `lastmodText` in `web/src/views/Sitemaps.tsx`, then rebuild `web/dist`.
4. Docs: `docs/sitemap-qc/*` (rules table, technical specification), with a version bump.
5. Regression: the full suite, a 10K sitemap-stage benchmark, and an unchanged-score check on the existing fixtures.
