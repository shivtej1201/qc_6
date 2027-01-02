# QC V6 Handbook

Everything a person running QC needs in hand, in one place. Each document is short and written for one reader; the
deeper technical documents it points to stay where they are (`README.md`, `docs/implementation/`).

| # | Document | For | What it answers |
|---|---|---|---|
| 1 | [User Guide](01_USER_GUIDE.md) | everyone who uses QC | how to run a check, read the result, work on fixes, download reports |
| 2 | [SOP: Standard Operating Procedure](02_SOP.md) | QC operators and their leads | who does what, in which order, how often, and what "done" means |
| 3 | [Data Workbook Guide](03_DATA_WORKBOOK_GUIDE.md) | SEO analysts | the detailed SEO data workbook: sheets 01–24, statuses, Basis labels, how to analyse |
| 4 | [Image QC Guide](04_IMAGE_QC_GUIDE.md) | content and QA reviewers | image problems, QC's verdict versus a person's decision, bulk review, the cropped preview |
| 5 | [Admin and Setup Guide](05_ADMIN_SETUP_GUIDE.md) | whoever installs and keeps QC running | install, settings, sign-in, backups, updates, security |
| 6 | [Troubleshooting and FAQ](06_TROUBLESHOOTING_FAQ.md) | everyone | what to do when something looks wrong |
| 7 | [Release Notes](07_RELEASE_NOTES.md) | leads, reviewers | what changed in PRs #193–#213, tested how, and what is in `main` |
| 8 | [Quick Reference](08_QUICK_REFERENCE.md) | everyone | one page: statuses, labels, fix states, priorities, shortcuts |

Word (`word/`) and PDF (`pdf/`) copies of every document are built from these Markdown files by `build.sh`, plus one
combined **QC_V6_Handbook** (`pdf/QC_V6_Handbook.pdf` is the one to print or share). The Markdown is the source:
change it, then run `./build.sh` again (it needs pandoc and the pre-installed Playwright Chromium). In the combined
Word file, Word fills the contents list when you open it and agree to update fields.

## What is in `main` and what is waiting

Features are marked in these documents when they are **not yet in `main`**:

Everything described here is in `main` as of `0760388` (PRs #193–#210). **PR #211 is needed** before using `main`:
it repairs the SEO data workbook download and the web app's built files, both broken by hand-resolved merge
conflicts (see the Release Notes).

## Related: audit, skills and automation

- **Full audit (2 January 2027):** `docs/audits/FULL_AUDIT_2027_01_02.md` covers the release process, code base,
  security, performance, automated tests, skills and automation, and lists the owner's decisions. It comes with
  PR #213.
- **Project skills for Claude Code** (`.claude/skills/`, PR #213):
  - `qc6-run`: start and drive QC locally;
  - `qc6-test`: which tests to run and how to report them;
  - `qc6-merge-check`: before and after every merge;
  - `qc6-docs`: keep this handbook up to date.
- **CI guards:**
  - a fast *Repository checks* job (sources compile, no conflict leftovers, `web/dist` whole);
  - the *Stacked merge guard*, which comments when a merged PR's changes won't reach `main`.

## The older Word SOP and User Guide

`docs/sop/` holds the Word SOP, the slide deck and the Word User Guide of 2026-11-23. They are still correct for what
they cover (running a check, the Tickets tab, Keep screen awake, Clear all data), but they predate the features since
then. This handbook covers those and replaces them for anything newer.

## Facts used in examples

Examples use the neutral test site `shop.example.test` (from `scripts/bench_site.py`). No screenshot in this handbook
was made up: where a picture helps, the document links a real one from `docs/screens/`.
