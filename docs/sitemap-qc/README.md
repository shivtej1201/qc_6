# Sitemap QC documentation package

CrawlPulse QC V6, version 6.0.0. Package version 1.0, 26 December 2026 (UTC). Code state: commit `4210acb` on branch `sitemap-qc/accuracy-and-docs`.

This folder documents Sitemap QC as it is implemented. It was verified by running the real app on local fixture sites. No live website was tested.

- Every number in it is measured unless it is labelled as an estimate.
- Every screenshot comes from the running app.

## Documents

| Document | For | Markdown | PDF |
|---|---|---|---|
| Complete report: feature classification, QC execution, per-site Sitemap QC reports, scoring, timing summary, limitations | everyone | [SITEMAP_QC_COMPLETE_REPORT.md](SITEMAP_QC_COMPLETE_REPORT.md) | [pdf/SITEMAP_QC_COMPLETE_REPORT.pdf](pdf/SITEMAP_QC_COMPLETE_REPORT.pdf) |
| Technical specification, with Mermaid diagrams | developers | [SITEMAP_QC_TECHNICAL_SPECIFICATION.md](SITEMAP_QC_TECHNICAL_SPECIFICATION.md) | [pdf/SITEMAP_QC_TECHNICAL_SPECIFICATION.pdf](pdf/SITEMAP_QC_TECHNICAL_SPECIFICATION.pdf) |
| Functional documentation | analysts, product | [SITEMAP_QC_FUNCTIONAL_DOCUMENTATION.md](SITEMAP_QC_FUNCTIONAL_DOCUMENTATION.md) | — |
| Standard operating procedure | QC analysts and leads | [SITEMAP_QC_SOP.md](SITEMAP_QC_SOP.md) | [pdf/SITEMAP_QC_SOP.pdf](pdf/SITEMAP_QC_SOP.pdf) |
| User guide, with screenshots and FAQ | users | [SITEMAP_QC_USER_GUIDE.md](SITEMAP_QC_USER_GUIDE.md) | [pdf/SITEMAP_QC_USER_GUIDE.pdf](pdf/SITEMAP_QC_USER_GUIDE.pdf) |
| QA and test report | QA, reviewers | [SITEMAP_QC_QA_AND_TEST_REPORT.md](SITEMAP_QC_QA_AND_TEST_REPORT.md) | [pdf/SITEMAP_QC_QA_AND_TEST_REPORT.pdf](pdf/SITEMAP_QC_QA_AND_TEST_REPORT.pdf) |
| Performance and turnaround time | leads, operations | [SITEMAP_QC_PERFORMANCE_AND_TAT.md](SITEMAP_QC_PERFORMANCE_AND_TAT.md) | [pdf/SITEMAP_QC_PERFORMANCE_AND_TAT.pdf](pdf/SITEMAP_QC_PERFORMANCE_AND_TAT.pdf) |
| Troubleshooting: 20 scenarios | users, support | [SITEMAP_QC_TROUBLESHOOTING.md](SITEMAP_QC_TROUBLESHOOTING.md) | [pdf/SITEMAP_QC_TROUBLESHOOTING.pdf](pdf/SITEMAP_QC_TROUBLESHOOTING.pdf) |
| Release and maintenance | maintainers | [SITEMAP_QC_RELEASE_AND_MAINTENANCE.md](SITEMAP_QC_RELEASE_AND_MAINTENANCE.md) | — |

## Folders

| Folder | Contents |
|---|---|
| [`screenshots/`](screenshots/) | Screenshots of the real app at 2×: 01–18 from the first documentation run (1440 × 900); 19–23 confirming a fix (P0); 24–26 the Sitemap files screen (1440 × 1000) |
| [`diagrams/`](diagrams/) | 6 Mermaid diagrams: discovery, nested processing, validation pipeline, finding generation, fix verification, report generation. Each comes as `.mmd` source with `.svg` and `.png` renders. |
| [`evidence/`](evidence/) | Check records (`runs.json`); per-file sitemap records of each check (`run*-sitemap_files.json.gz`); sitemap fixes and fix events; score snapshots; fixture request logs; stage-timing matrices (`stage-timing-matrix.jsonl`, and `stage-timing-matrix-p2.jsonl` after the functional-completion changes); the functional-completion baseline (`NEXT_PHASE_BASELINE.md`) and the real-app walk-through logs (`p0-verify-flow.log`, `p1-inventory-flow.log`) |
| [`evidence/tools/`](evidence/tools/) | Fixture server, benchmark sitemap generator, stage-timing harness, matrix runner, screenshot scripts, diagram renderer, and the builders of the workbook, PDFs and ZIP |
| [`pdf/`](pdf/) | The 7 PDFs |
| [`excel/`](excel/) | `SITEMAP_QC_RESULTS.xlsx`, built from the evidence; the app's own exports for checks #1, #2 and #5 (full workbook, management workbook, summary PDF) |
| [`archive/`](archive/) | `SITEMAP_QC_DOCUMENTATION_PACKAGE.zip`: the whole package in one file. It is built by `evidence/tools/build_zip.py` and not committed, because the repository ignores `*.zip` (see `archive/README.md`). |

## Results at a glance

| | Faulty site, check #1 | Faulty site, check #5 (after the corrections) | Good site, check #2 | No-sitemap site, checks #3 / #4 |
|---|---|---|---|---|
| Sitemap files | 20 | 15 | 6 | 1 (404) |
| Addresses listed / pages checked | 50,038 / 33 | 50 / 50 | 30 / 30 | 0 / 0 and 4 |
| Sitemap findings | 13 | 0 | 0 | #3 failed with NO_SEEDS; #4: 2 |
| Fixes verified | — | 13 of 13 | — | — |
| Result | Fail | Pass | Pass | Fail |

## Validation of this package

- **PDFs:** every page was rendered to an image and checked for clipping. Page counts are in the QA report.
- **Excel:** `qc6.xlsx_check` found 0 problems in all six workbooks. The row counts of `SITEMAP_QC_RESULTS.xlsx` match the evidence files. Microsoft Excel was not used.
- **Prohibited-reference scan:** 0 hits in this folder.
