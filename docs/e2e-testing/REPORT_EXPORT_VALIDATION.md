# Report and export validation

Every report and export QC offers was downloaded from the Reports screen of a real 30-page check, or built in the
background through the Report Centre. Each file was opened and checked against the database:
- **Workbooks:** sheet names and row counts, formula cells (QC writes none), and that every crawled page address
  appears with none extra.
- **CSV:** rows, plus the same address reconciliation.
- **ZIP:** members and CRC.
- **PDF:** pages, and that it names the host.
- **Background builds:** the `Content-Disposition` filename.

| Check | Report | main | b8048fb | What was seen (b8048fb) |
|---|---|---|---|---|
| W-G1-0 | #/reports > Download Management report (Excel) | PASS | PASS | {"file": "run1-qc-management-report-good-site.test-check-1.xlsx", "kind": "xlsx", "bytes": 21492, "secs": 0.2, "sheets": {"Dashboard": 60, "Pivot Summary": 48, "Non-200 Responses": 2, "Tickets": 14, "Problem Links": 2}, "formula_cells": 0, "distinct_page_urls": 0} |
| W-G1-1 | #/reports > Download Full audit workbook (Excel) | PASS | PASS | {"file": "run1-qc-audit-workbook-good-site.test-check-1.xlsx", "kind": "xlsx", "bytes": 60649, "secs": 0.3, "sheets": {"Contents": 29, "Summary": 22, "Ops Ticket": 25, "Broken Links": 2, "Broken Images": 2, "Redirects": 2, "Pages Not OK": 2, "Tickets": 14, "Executive Summary": 35, "Sitemap Progress… |
| W-G1-2 | #/reports > Download Excel, one sheet | PASS | PASS | {"file": "run1-qc-report-good-site.test-check-1.xlsx", "kind": "xlsx", "bytes": 26944, "secs": 0.1, "sheets": {"QC report": 425}, "formula_cells": 0, "distinct_page_urls": 31, "missing_pages": [], "extra_addresses": []} |
| W-G1-3 | #/reports > Download Non-domain URL audit (Excel) | PASS | PASS | {"file": "run1-qc-non-domain-urls-good-site.test-check1.xlsx", "kind": "xlsx", "bytes": 10247, "secs": 0.1, "sheets": {"Summary": 22, "Issues": 2, "Hosts": 2, "QA-UAT-Dev-subdomain URLs": 2, "External URLs": 2}, "formula_cells": 0, "distinct_page_urls": 0} |
| W-G1-4 | #/reports > Download Excel, one sheet as CSV (ZIP) | PASS | PASS | {"file": "run1-qc-report-good-site.test-check-1.zip", "kind": "zip", "bytes": 3971, "secs": 0.1, "members": ["qc-report-good-site.test-check-1.csv"], "crc_ok": true} |
| W-G1-5 | #/reports > Download CSV | PASS | PASS | {"file": "run1-qc-report-good-site.test-check-1.csv", "kind": "csv", "bytes": 50352, "secs": 0.1, "rows": 425, "distinct_page_urls": 31, "missing_pages": [], "extra_addresses": []} |
| W-G1-6 | #/reports > Download Crawl file (.qccrawl) | PASS | PASS | {"file": "run1-good-site.test-check1.qccrawl", "bytes": 9366, "secs": 0.1} |
| W-G2-0 | #/reports > Build Management report (Excel) in the background | PASS | PASS | {"report_id": 7, "secs": 1.1, "kind": "xlsx", "bytes": 21493, "content_disposition": "attachment; filename=\"qc-management-report-good-site.test-check-1.xlsx\"", "sheets": {"Dashboard": 60, "Pivot Summary": 48, "Non-200 Responses": 2, "Tickets": 14, "Problem Links": 2}, "formula_cells": 0} |
| W-G2-1 | #/reports > Build Full audit workbook (Excel) in the background | PASS | PASS | {"report_id": 8, "secs": 2.1, "kind": "xlsx", "bytes": 60647, "content_disposition": "attachment; filename=\"qc-audit-workbook-good-site.test-check-1.xlsx\"", "sheets": {"Contents": 29, "Summary": 22, "Ops Ticket": 25, "Broken Links": 2, "Broken Images": 2, "Redirects": 2, "Pages Not OK": 2, "Ticke… |
| W-G2-2 | #/reports > Build Excel, one sheet in the background | PASS | PASS | {"report_id": 9, "secs": 2.1, "kind": "xlsx", "bytes": 26944, "content_disposition": "attachment; filename=\"qc-report-good-site.test-check-1.xlsx\"", "sheets": {"QC report": 425}, "formula_cells": 0} |
| W-G2-3 | #/reports > Build Non-domain URL audit (Excel) in the background | PASS | PASS | {"report_id": 10, "secs": 2.0, "kind": "xlsx", "bytes": 10247, "content_disposition": "attachment; filename=\"qc-non-domain-urls-good-site.test-check1.xlsx\"", "sheets": {"Summary": 22, "Issues": 2, "Hosts": 2, "QA-UAT-Dev-subdomain URLs": 2, "External URLs": 2}, "formula_cells": 0} |
| W-G2-4 | #/reports > Build SEO workbook (Excel) in the background | PASS | PASS | {"report_id": 11, "secs": 2.1, "kind": "xlsx", "bytes": 24414, "content_disposition": "attachment; filename=\"qc-seo-workbook-good-site.test-check-1.xlsx\"", "sheets": {"Summary": 22, "Elements": 13, "Rules": 141, "SEO problems": 8, "Pages": 31, "Canonical": 2, "Mobile": 2, "Hreflang": 2}, "formula… |
| W-G2-5 | #/reports > Build Summary for people (PDF) in the background | PASS | PASS | {"report_id": 12, "secs": 3.2, "kind": "pdf", "bytes": 121072, "content_disposition": "attachment; filename=\"qc-report-good-site.test-check-1.pdf\"", "pdf_pages": 4, "mentions_host": true} |
| W-G3 | exports: formula injection | PASS | PASS | {"spot_run": 8, "failed": [], "pages-inventory-csv": {"status": 200, "formula_cells": 0, "texts_found": ["'=HYPERLINK(\"http://attacker.test/\",\"open\")"], "csv_cells_left_runnable": []}, "one-sheet-xlsx": {"status": 200, "formula_cells": 0, "texts_found": [], "csv_cells_left_runnable": []}, "full… |
| W-G4 | exports: bad requests | PASS | PASS | {"/api/v2/sites/3/export.xlsx?run=999999": 404, "/api/v2/sites/3/export.nope": 404, "/api/v2/runs/999999/report.zip": 404, "/api/v2/reports/999999/download": 404, "/api/v2/runs/1/seo/report.nope": 404, "POST kind=nope": 400} |
| W-G5 | LibreOffice open test | PASS | PASS | {"run1-qc-report-good-site.test-check-1.xlsx": "opened", "run1-qc-audit-workbook-good-site.test-check-1.xlsx": "opened", "run1-qc-management-report-good-site.test-check-1.xlsx": "opened", "run1-qc-non-domain-urls-good-site.test-check1.xlsx": "opened", "run1-centre-full_audit.xlsx": "opened", "run1-… |
| W-G6 | temp-file cleanup | PASS | PASS | {"new_temp_files": [], "data_dir_checked": true} |

## Workbook validation, and what is not claimed

- **Structural** (openpyxl, every workbook above): it opens, has the expected sheets and rows, contains no formula
  cells, and its addresses reconcile with the database.
- **`python -m qc6.xlsx_check`** (C-7): `e2eh2/out/downloads/run1-qc-audit-workbook-good-site.test-check-1.xlsx: ok`. A file that isn't a workbook exits 1.
- **LibreOffice** (W-G5, LibreOffice 24.2.7.2 headless): every downloaded workbook opened.
- **Formula injection** (W-G3): a page whose title starts with `=HYPERLINK(...)` comes out as text in every export
  (CSV cells prefixed with `'`). No workbook holds a formula cell.
- **Microsoft Excel: not validated.** No Microsoft Excel run was possible here, so no claim of Microsoft Excel
  compatibility is made. The LibreOffice and structural results above are reported separately and stand on their own.

## Other export paths

- Bad requests (W-G4): an unknown check, an unknown format and an unknown report all give 404. An unknown kind on
  POST gives 400.
- Temporary files (W-G6): none were left behind in the data folder.
- Command line (C-4): `qc6.cli export` wrote the export.
- Docker (C-12, 9b4d0a4): the summary PDF of a check built and downloaded:
  `{"status": 200, "bytes": 102885, "pdf": true}`.
- After a restart (P-I3): a PDF built before the restart downloaded afterwards (200, 121,072 bytes).

## Timing

On b8048fb, a check of 30 pages:
- direct downloads took 0.1–0.3 s each;
- background builds took 1.1–3.2 s (the PDF is slowest at 3.2 s);
- the reports phase as a whole took 35 s, including opening every file.


---

Tested trees: main **9ba9f33** (pass 2), **b8048fb** (pass 3: #156 before D-11 and D-12), **9b4d0a4** (pass 4: #156 as it stands). Every figure here comes from `evidence/` (see README.md).
