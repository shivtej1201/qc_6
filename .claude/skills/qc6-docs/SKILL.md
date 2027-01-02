---
name: qc6-docs
description: Update QC V6's user-facing documents - the handbook (user guide, SOP, workbook guide, Image QC guide, admin setup, FAQ, release notes, quick reference) - and rebuild their Word and PDF copies. Use when a screen, workflow, rule, workbook sheet or procedure changes, or when asked for updated docs.
---

# Update the handbook

The handbook is `docs/handbook/` (Markdown is the source; `word/` and `pdf/` are built from it):

| File | Update when |
|---|---|
| `01_USER_GUIDE.md` | a screen, button, menu or workflow changes |
| `02_SOP.md` | a procedure, role or release rule changes |
| `03_DATA_WORKBOOK_GUIDE.md` | a sheet, column or label in the SEO data workbook changes |
| `04_IMAGE_QC_GUIDE.md` | an Image QC rule, verdict or review decision changes |
| `05_ADMIN_SETUP_GUIDE.md` | install, configuration, environment variables or backups change |
| `06_TROUBLESHOOTING_FAQ.md` | a support question comes up twice |
| `07_RELEASE_NOTES.md` | every release: what shipped, with PR numbers and real test results |
| `08_QUICK_REFERENCE.md` | a shortcut, status or label changes |

## Rules

- Describe only what is in `main`. Mark anything else with its PR number, for example "(PR #123)".
- Check every claim against the code: screen names in `web/src/main.tsx` (`NAV_GROUPS`), sheet names in
  `qc6/data_workbook.py`, rule ids in `docs/implementation/RULE_CHECKER_MAP.md`.
- Use neutral example domains (`example.com`, `127.0.0.1`), never a real client or brand.
- Test results in the release notes come from real runs. Say what was not run.

## Rebuild the Word and PDF copies

```bash
docs/handbook/build.sh        # needs pandoc and Node with Playwright/Chromium
```

This writes `docs/handbook/word/*.docx` and `docs/handbook/pdf/*.pdf`, including the combined
`QC_V6_Handbook.pdf`. Open the combined PDF and look at a few pages (tables, table of contents, page numbers)
before committing.
