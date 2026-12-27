---
title: "Sitemap QC — Release and Maintenance"
subtitle: "CrawlPulse QC V6 · release contents, checks before release, maintenance"
version: "1.1"
date: "27 December 2026"
---

# Sitemap QC — Release and Maintenance

| | |
|---|---|
| Product | CrawlPulse QC V6, version 6.0.0 |
| Document | Release and maintenance, version 1.1, 27 December 2026 (functional completion: whole-site fix confirmation, Sitemap files screen, retries, `<lastmod>` forms) |
| Branch | `sitemap-qc/accuracy-and-docs`, based on `main` `c34f7ea` |
| Status | Ready for review. Not merged, not deployed. |

## 1. Release contents

| Commit | Change |
|---|---|
| `4210acb` | Sitemap QC accuracy: HTTP 410 reported as not found; timeouts named; malformed XML that was partly recovered reported as a format problem; refused child sitemaps recorded; exact evidence when a download stops at the size limit; `<lastmod>` must be a real date and time; four tests |
| docs commit | `docs/sitemap-qc/`: this documentation package (Markdown, PDFs, workbook, screenshots, diagrams, evidence, ZIP) |

Unchanged:

- scoring formula and weights;
- rule severities, meanings, priorities and fix identity;
- database schema (no migration);
- worker architecture, request rates and Excel writer defaults;
- SSRF protections, which still check every hop and child address.

## 2. Checks before merging

| Check | How | Status |
|---|---|---|
| Related tests | `python -m pytest tests/test_sitemap_audit.py tests/test_sitemap_identity.py tests/test_extraction.py tests/test_seo_relations.py tests/test_seo_extract.py -q` | 128 passed, 0 failed (134 s). A wider related set, with the sitemap audit and other sitemap, extractor and SEO-relations test files, gave 273 passed. |
| Full suite | `python -m pytest -q -p no:cacheprovider -rs` with `QC6_TEST_DATABASE_URL` set | 3,061 passed, 0 failed, 0 skipped (27:09) on `4210acb` |
| CI | Linux 3.11, 3.12 + web, 3.13; macOS; Windows (blocking once the release-hardening PR is merged); Wheels | runs on the pull request |
| Fixture run | §4 | done for this release |
| Prohibited-reference scan | repository brand scan over the changed files | 0 hits |

## 3. Deploying (when authorised)

This release needs no migration and no new setting.

1. Update the code.
2. Restart the server (`python -m qc6.launcher`) or the service.
3. Run one whole-site check on a known site.

Existing sitemap fixes keep their identity, because the rule and subject (the sitemap address) are unchanged.

One expected effect after upgrading: sites with a 410 sitemap or a partly broken XML sitemap will see **new** SITEMAP_UNAVAILABLE or SITEMAP_FORMAT_INVALID fixes on their next whole-site check. These are real problems the earlier code missed.

Rollback: redeploy the previous commit. The data written is compatible both ways: the same tables, and the same JSON fields plus `classification` values that the older code maps to `failed`.

## 4. Regression procedure for sitemap changes

Run it whenever `sitemap_extractor.py`, `sitemap_audit.py`, `coverage.py` or `runner.discover_urls` changes:

1. Run the related tests and the full suite.
2. Start the fixture server: `python docs/sitemap-qc/evidence/tools/fixture_server.py 8765`.
3. Map `good-site.test`, `faulty-site.test`, `nositemap-site.test` and `bench-site.test` to 127.0.0.1 in the hosts file:
   - Linux and macOS: `/etc/hosts`;
   - Windows: `C:\Windows\System32\drivers\etc\hosts`.
4. Start the app against a **test** database with `QC6_ALLOW_PRIVATE_TARGETS=true`. Never use a production database.
5. Add the three sites without a sitemap address, then run **Check the site now** on each. Expect:
   - Faulty site: 13 sitemap fixes (7 FORMAT_INVALID, 2 TOO_LARGE, 2 UNAVAILABLE, 2 DUPLICATE_URLS) and five files without a finding.
   - Good site: 0 sitemap fixes.
   - No-sitemap site: `NO_SEEDS` (or, with link following on, SITEMAP_UNAVAILABLE and ROBOTS_TXT_SITEMAP).
6. Write `fixed` into the fixture's `MODE` file and run the Faulty site again. Expect all 13 to be verified.
7. Run `stage_bench.py` on the 100K tier. Compare with the matrix in the performance document: a median of about 4.1 s and a peak RSS of about 171 MB on the reference machine.

## 5. Known limitations and backlog

These need an owner decision before any work starts:

1. ~~**Per-file sitemap inventory in the app.**~~ Done: the **Sitemap files** screen and `GET /api/v2/sites/{id}/sitemap-files` (technical specification §6.3). A workbook sheet is still open.
2. ~~**Retry for transient sitemap failures.**~~ Done as asked in the Sitemap QC functional-completion brief (§4): bounded retries of timeouts, failed connections, 429 and 502–504 only, one file at a time, `Retry-After` honoured up to 30 s, at most 30 s per check (technical specification §4). Request rates, worker counts and concurrency are unchanged.
3. **Concurrent sitemap fetches.** The reader is sequential, so a slow file delays the rest. This is a behaviour change and needs approval.
4. ~~**"Check this fix now" on sitemap fixes.**~~ Done: a whole-site fix offers **Check the whole site now**, which starts or joins a whole-site check, and the fix shows its verification state (see the technical specification, *Confirming a fix*).
5. **Future and missing `<lastmod>` in V6.** Counted per file as evidence (Sitemap files) without findings. Raising findings from them would be new rule behaviour: the rules exist with V5 texts but have no V6 producer, and need an owner decision.
6. ~~**`<lastmod>` short forms.**~~ Done: `YYYY` and `YYYY-MM` are accepted; impossible time-zone offsets are rejected.
7. **SITEMAP_FORMAT_INVALID scoring.** Medium severity, unscored by owner decision. Any change needs a new decision.

## 6. Maintenance

| Task | Frequency | How |
|---|---|---|
| Review sitemap fixes that stay open because of 403, 429 or 5xx | each reporting cycle | SOP §6 escalation |
| Re-run the fixture regression (§4) | each release that touches sitemap code | as above |
| Dependency audit (`npm audit`, `pip-audit`) | monthly, and before a release | see `docs/security/` |
| Check CI on Windows, macOS and Linux | each pull request | GitHub Actions |
| Keep this package in step with the code | each release that changes sitemap behaviour | update the Markdown, rebuild the PDFs and ZIP (§7) |

Contacts: product maintainers of the repository, through issues on the project's GitHub repository. Do not put credentials, tokens or internal host names in issues.

## 7. Rebuilding this package

From the repository root, with the Python dependencies and Node (Playwright) installed:

1. Mermaid diagrams to PNG and SVG: `node docs/sitemap-qc/evidence/tools/render_mermaid.js <path to mermaid.min.js> docs/sitemap-qc/diagrams`
2. Results workbook: `python docs/sitemap-qc/evidence/tools/build_results_workbook.py`
3. PDFs: `python docs/sitemap-qc/evidence/tools/build_pdfs.py`, which uses pandoc, then Chromium print-to-PDF through Playwright.
4. ZIP: `python docs/sitemap-qc/evidence/tools/build_zip.py`
