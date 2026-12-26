# Archive

`SITEMAP_QC_DOCUMENTATION_PACKAGE.zip` holds the whole package (every file of `docs/sitemap-qc/` except this folder) in one file.

The repository's `.gitignore` excludes `*.zip`, so the archive is not committed. It was delivered alongside the pull request. Rebuild it from the repository root with:

    python docs/sitemap-qc/evidence/tools/build_zip.py

The build is deterministic: entries are sorted and dated 26 December 2026.
