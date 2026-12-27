# Engineering quality, validation and release readiness

The Engineering Quality phase, started from `main` `496a5f2` (Sitemap QC P0–P2 merged). It adds a lint foundation for both code bases, security, reliability and Excel evidence, a `<lastmod>` rule proposal, and a release readiness assessment. It changes no scoring, rule severity, API or database schema.

| Document | What it covers |
|---|---|
| [ENGINEERING_QUALITY_BASELINE.md](ENGINEERING_QUALITY_BASELINE.md) | Starting commit, PR and CI state, tooling, lint and advisory counts before any change |
| [PYTHON_LINTING_GUIDE.md](PYTHON_LINTING_GUIDE.md) | Ruff: rules, local use, CI job, baseline, remediation plan |
| [FRONTEND_LINTING_GUIDE.md](FRONTEND_LINTING_GUIDE.md) | ESLint: rules, local use, CI step, warning cap, baseline, remediation plan |
| [LASTMOD_RULE_PROPOSAL.md](LASTMOD_RULE_PROPOSAL.md) | Missing, future, invalid, old, uniform and low-precision `<lastmod>` values; proposed unscored rules |
| [EXCEL_COMPATIBILITY_VALIDATION.md](EXCEL_COMPATIBILITY_VALIDATION.md) | What is verified without Excel, the small/medium/large pack, the Windows procedure in Microsoft Excel |
| [DEPENDENCY_SECURITY_AUDIT.md](DEPENDENCY_SECURITY_AUDIT.md) | Python and npm advisories with reachability, pinning, licences |
| [RELIABILITY_AUDIT.md](RELIABILITY_AUDIT.md) | Worker lifecycle, stuck and duplicate checks, health, connections, temp files, paths, errors, backup and restore; the defect fixed |
| [RELEASE_READINESS_REPORT.md](RELEASE_READINESS_REPORT.md) | Test results, CI per platform, risks, blockers, what is ready |
| [DEVELOPER_SETUP_AND_VALIDATION.md](DEVELOPER_SETUP_AND_VALIDATION.md) | Setup and the checks a change must pass, in CI order |

## Status labels

Every item in these documents carries one of four labels:

| Label | Meaning |
|---|---|
| **Tested and verified** | Exercised by a test or a recorded run on the stated commit, with the result given |
| **Implemented but not independently verified** | In the code, but no separate run confirmed it in this phase |
| **Blocked by environment** | Could not be checked here: the tool or platform is not available (for example Microsoft Excel) |
| **Proposed but not implemented** | A recommendation; nothing was changed |

## Pull requests of this phase (none merged)

| PR | Branch | Content |
|---|---|---|
| #152 | `eq/python-lint` | Ruff configuration, CI job, the 79 findings fixed, Python linting guide |
| #153 | `eq/frontend-lint` (on #152) | ESLint configuration, `npm run lint`, CI step, frontend linting guide |
| next | `eq/quality-docs` (on #153) | Temp-file cleanup fix with tests, Excel validation pack, this documentation set |
