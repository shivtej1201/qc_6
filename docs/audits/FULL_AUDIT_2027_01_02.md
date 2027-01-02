# Full audit: code base, security, performance, automated tests, skills and automation (2 January 2027)

Audited tree: `main` at `0760388` (PRs #193–#210 merged), with the repair in PR #211 where noted. Every number
below comes from a run on this tree today unless it is marked *last measured*, with its source.

## 1. Verdict

| Area | State | Most important finding |
|---|---|---|
| Release process | **Red** | `main` was broken twice today by hand-resolved merge conflicts; 13 of the last 30 `main` CI runs were cancelled and 4 failed; `main` has no branch protection |
| Code base | Amber | Lint clean, no dead code of note; a few very large modules (`api/app.py` 5,052 lines, 199 routes) and 63 functions with cyclomatic complexity over 40 |
| Security | Green, one dependency fix | One published advisory (Pillow 13.0.0, not reachable in QC) fixed in PR #212; SSRF, auth, headers, sandboxed SQL and secrets handling hold up |
| Performance | Green | A same-machine 10K A/B (this morning's `main` against today's) shows no slowdown from today's merges: 231 s vs 272 s, +7% peak memory |
| Automated tests | Amber | 4,017 backend tests (all pass on #211) + 137 web tests; the guard tests that would have caught today's breakages did not exist (added in #211); 38 of 279 rules were named in no test (all covered by #216) |
| Skills and automation | Added | The repository had no project skills and no guard for stacked merges; this PR adds 4 skills, a fast repository-checks CI job, a stacked-merge guard and a CI concurrency fix |

## 2. Release process (what broke today and why)

| # | What happened | Effect | Fixed / guarded by |
|---|---|---|---|
| R-1 | Ten PRs (#197–#203, #206–#208) were merged into their stacked base branches *after* those branches had gone into `main` | Merged on GitHub, but not in `main` for several hours | #209 / #210 brought them in. **Stacked merge guard** workflow (this PR) comments on any PR whose changes end up stranded |
| R-2 | A conflict in `web/dist/index.html` was resolved by keeping both sides (`41300ac`) | `main`'s app page loads two entry scripts and a stylesheet that doesn't exist; 6 browser tests fail; macOS / Windows users and CI get a broken app (Linux CI rebuilds, so it stayed green) | PR #211 rebuilds `web/dist` and adds `tests/test_web_dist_consistent.py` |
| R-3 | Conflicts in three files were resolved by deleting the marker characters but keeping both sides and the branch names (`ce6a77d`) | `qc6/data_workbook.py` no longer compiles: **the SEO data workbook download fails** | PR #211 restores the files and adds `tests/test_sources_whole.py` |
| R-4 | #210 was merged while its CI was still running | R-3 reached `main` unseen | Needs a repository setting (§8, owner decision) |
| R-5 | GitHub keeps one running and one *pending* run per concurrency group and cancels the older pending run. `main`'s group was `ci-refs/heads/main` | 13 of the last 30 `main` runs were cancelled, so several merge commits were never tested; the last green `main` run is `6194289` (10:50 UTC) | This PR: `main` runs are grouped by commit SHA, so none is cancelled |
| R-7 | Every CI job warns "Node.js 20 is deprecated": `actions/checkout@v4` and `actions/setup-python@v5` are forced onto Node.js 24 | Works today; it will break when runners drop Node.js 20 | **PR #215** moves checkout, setup-python and setup-node to v7 (Node.js 24); this PR's own new job and workflow use v7 too |
| R-6 | `main` has no branch protection (GitHub API: "Branch not protected") | Nothing stops a merge with failing or unfinished checks | Owner decision (§8) |

CI history on `main` (last 30 runs, GitHub API): 11 success, 13 cancelled, 4 failure, 2 running. The four
failures:
- `f241572` (09:24 UTC): every job failed, including lint; it was fixed by `6194289`;
- `d5a7a9b`, `d41fb87`: Windows only;
- `19cc8c1`: Linux 3.11 / 3.12.

## 3. Code base

| Measure | Value | How |
|---|---|---|
| Python, `qc6/` | 51,144 lines in 185 files | `git ls-files` + `wc -l` |
| Python, `engine/` (V5 crawler and audit) | 12,649 lines in 41 files | same |
| Web app source (`web/src`, TS / TSX / CSS) | 15,264 lines | same |
| Lint | Ruff: **all checks passed**; ESLint runs in CI with a warning cap | `ruff check .` |
| Dead code | 2 findings at 100% confidence, both false positives: required parameters of a SQLite authorizer callback (`qc6/data_explorer.py:92`) | `vulture --min-confidence 90` |
| Complexity | 532 functions at rank C or worse: C 358, D 86, E 25, **F 63** (cyclomatic complexity > 40) | `radon cc -n C` |
| Largest modules | `qc6/api/app.py` 5,052 lines and 199 routes; `engine/qcv5/crawler/on_page_audit_engine.py` 4,721; `qc6/workers/coverage.py` 1,929; `qc6/data_workbook.py` 1,626; `qc6/domain/rules.py` 1,624 | `wc -l`, route decorators counted |

Most complex functions (radon):
- `workers/coverage.py` `import_coverage` (279);
- `inspector.py` `analyse` (272);
- `html_parser.py` `handle_starttag` (144);
- `seo_checks.py` `scan` (134);
- `on_page_csv_packager.py` `build_on_page_csv_package` (122);
- `workers/wi_stage.py` `run_wi_stage` (111).

**Findings**

- **C-1. `api/app.py` keeps growing** (4,015 lines at the last register, TD-03; 5,052 today). Every feature PR touches
  it, which is where today's conflicts happened. Recommendation: split it into `APIRouter` modules by area, one PR
  per area, with no path or response change. Start with the areas that change most (images, reports,
  data workbook).
- **C-2. The highest-complexity functions are on the crawl path.** Leave them until an approved change needs them
  (crawler semantics are frozen). When one is touched, extract the part that changes and give it tests.
- **C-3. The time zone is hard-coded as `Asia/Kolkata` in 10 places** (7 at the last register, TD-07). Recommendation:
  one setting that defaults to the machine's zone.
- Still open from the technical-debt register (`docs/audits/TECHNICAL_DEBT_REGISTER.md`):
  - TD-12: no file logs and no health endpoint;
  - TD-13: no backup / restore tooling;
  - TD-11: seed URLs stored in the run row.

  Rechecked today: no `FileHandler` in `qc6/`, no `/api/v2/health` route, no `pg_dump` in the repository.

## 4. Security

**Dependencies**

| Check | Result |
|---|---|
| `pip-audit -r requirements.txt` (48 packages) | 1 advisory: **Pillow 13.0.0, GHSA-rr9w-vmjp-9cg9** (CVE-2026-137940). `ImageMath` integer divide / modulo by −1 on `INT32_MIN` crashes the process, reachable with a crafted TIFF. **QC is not exposed:** it never calls `ImageMath` and decodes only JPEG, PNG, GIF, WEBP, AVIF, BMP and ICO. Fixed anyway in **PR #212** (13.1.0; PyPI lists no advisories for it; 405 image tests pass on it) |
| `npm audit` (`web/`) | 0 vulnerabilities |

**Static analysis (Bandit, `qc6` + `engine`): 220 results, triaged**

| Bandit test | Count | Verdict |
|---|---|---|
| B608 SQL built from strings | 148 | A sample of 16, plus every case that builds a column list, interpolates only constants, allowlisted column or sort names (`_SITE_ORDER`, `image_placeholders.clean()` rejects unknown keys), `$n` placeholders or `int()`-cast numbers. Values go through query parameters, including `LIKE` patterns (`args += [f"%{q}%"]`). **No injection found** |
| B301 pickle | 3 | `report_cache` pickles values it made itself, held in process memory only; `export.py` spills rows to a private temporary file it wrote. Nothing reads pickles from outside. Acceptable |
| B314 XML (`xml.etree`) | 7 | Sitemaps: a DTD entity declaration with `SYSTEM` / `PUBLIC` is refused before parsing, nesting depth is capped, and Python's expat does not fetch external entities. `xlsx_check.py` parses workbooks QC wrote itself. Acceptable |
| B324 SHA-1 | 1 | `domain/fixes.py` uses SHA-1 for a fix's identity, not for security. Changing it would change every fix id, which is frozen; at most mark it `usedforsecurity=False` |
| B104 bind all interfaces | 1 | False positive: `"0.0.0.0"` appears in a list of *local* addresses that the SSRF check refuses |
| HIGH severity | 1 | The SHA-1 above |

**Controls checked in the code**

| Control | Where | State |
|---|---|---|
| SSRF: private / loopback / encoded addresses refused | `engine/qcv5/crawler/url_normalizer.py`; `QC6_ALLOW_PRIVATE_TARGETS` defaults to `false` (`qc6/settings.py:51`, tests only) | Holds |
| The server listens on localhost only | `qc6/launcher.py:364` (`host="127.0.0.1"`) | Holds |
| Sign-in | `QC6_AUTH` = `dev` / `local` / `proxy` / `oidc`; `dev` is refused with `QC6_ENV=production` (`qc6/auth.py:36-42`); the local session cookie is `HttpOnly`, `SameSite=Strict` | Holds |
| Security headers | CSP, `nosniff`, `Referrer-Policy`, `X-Frame-Options: DENY` on every response (`api/app.py:113-116`); sandbox CSP on stored HTML | Holds |
| User SQL (Data explorer) | read-only file, an authorizer that allows only reads, dangerous functions denied, one statement, time limit (`qc6/data_explorer.py`) | Holds |
| Spreadsheet formula injection | crawled text never becomes a formula or array formula (`qc6/sheet_safe.py`, earlier SEC PR) | Holds |
| Secrets in git | `.env*` and `var/` ignored. **Gap:** `secret.key` was ignored only under `var/`, so a `QC6_DATA_DIR` elsewhere in the checkout would not be. This PR ignores `secret.key` anywhere. No `secret.key` is tracked | Fixed here |

## 5. Performance

*Last measured* (docs/audits/SPEED_50K.md), on a 50K-page test site:
- whole check 832.8 s at 81.8 pages/s;
- peak memory 2,130 MB;
- start-up to first API answer 0.62 s;
- 38 screens warm 14.4 s;
- all seven reports 301.2 s.

Fresh measurements today: §5.1. Request rates, worker counts and Excel defaults were not changed.

### 5.1 Today's 10K runs: before and after today's merges, same machine

Method: `scripts/bench_capacity.py` (the release-benchmark driver), one whole-site check of `scripts/bench_site.py`.
- 10,000 pages, site rate limit 200 requests a second, QC's own presets.
- A new empty database and data folder for each run.
- This container: 4 CPUs, 15 GB, PostgreSQL 16 with `fsync=off`, Python 3.13.
- The bench scripts are identical in both trees.
- One run each. Single runs on a shared container vary, so read differences under about 15% as noise.

| | `main` this morning `6194289` (before #193–#210) | today: #211 tree (`main` + repair) |
|---|---|---|
| Whole check | 271.6 s | **231.3 s** |
| Crawl and parse, until import | 243.0 s | 200.8 s |
| Import | 28.5 s | 30.3 s |
| Crawl pages a second | 45.4 | **55.7** |
| End-to-end pages a second | 36.8 | 43.2 |
| Peak / average memory (RSS) | 683 / 421 MB | 733 / 439 MB (+7% peak) |
| Post-crawl steps (link facts, page weight, report package, pages and problems, link intelligence, fixes, lifecycle) | 49.5 s | 50.1 s |
| Findings / fixes | 170,160 / 20,197 | 180,160 / 20,198 |
| Disk: run folder / PostgreSQL | 612 MB / 171 MB | 614 MB / 176 MB |

**Reading:**
- Today's merges made nothing measurably slower. The crawl was faster in today's run, which is within run-to-run
  noise. Memory is 50 MB higher at peak.
- The +10,000 findings are exactly one new rule, `NAV_LANDMARK_MISSING` (SEO backlog, unscored). It fires on every
  page because the test site's pages have no `<nav>`. Every other rule's count is identical, so the results are
  the same apart from the new rule.
- **Both runs are slower than the release benchmark's 10K (82.8 crawl pages a second, 187.7 s; a different machine
  and Python 3.12).** Because the same-machine A/B above shows no regression, the difference comes from the
  environment, not the code. A like-for-like comparison with the release numbers needs a run on that machine.
- Not measured today: 50K+ (not re-run; the last 50K and 125K results stand), screen timings, report generation at
  volume.

## 6. Automated tests

| Suite | Size | Result today |
|---|---|---|
| Backend (pytest) | 4,017 tests on the #211 tree (4,020 with `test_sources_whole.py`), 175+ files; 1,553 `def test_`, the rest parameterised cases | **#211 tree: 4,017 passed, 0 failed** (33 min 42 s) |
| Browser (Playwright, `tests/test_e2e_*.py`) | 45 tests | **45 passed** with the rebuilt `web/dist`; **6 failed** with `main`'s `web/dist` |
| Web app (Vitest) | 23 files, 137 tests | **137 passed**; coverage 42.1% statements, 45.4% lines |
| Repository checks (new in #211) | 5 tests, about 1.5 s | all pass on #211; on `main` `0760388` **4 fail** (compile, branch-name lines, both `web/dist` checks) and the literal-marker check passes, because the marker characters had been deleted |

**Findings**

- **T-1. Rule codes without a test that names them:** 38 of 279 (13.6%), down from 50 of 199 (25%, TD-01). Some
  are tested indirectly, but a regression in them would not point to the rule. **PR #216 covers all 38**, each with
  the smallest case that fires it and a clean counterpart. After #216, every rule is named in a test. The 38:
  - canonical: `CANONICAL_ELSEWHERE`, `CANONICAL_OUTSIDE_HEAD`;
  - description: `DESCRIPTION_MISSING`, `DESCRIPTION_MULTIPLE`, `DESCRIPTION_OUTSIDE_HEAD`, `DESCRIPTION_TOO_LONG`;
  - EMI: `EMI_INVALID`, `EMI_MISSING`;
  - environment: `ENV_URL_OTHER_SUBDOMAIN`;
  - headings: `HEADING_LEVEL_SKIPPED`;
  - hreflang: `HREFLANG_CONFLICT`, `HREFLANG_INVALID_CODE`, `HREFLANG_NO_SELF`;
  - links: `INTERNAL_NOFOLLOW`, `LINK_INSECURE_HTTP`, `LINK_REDIRECT_UNRESOLVED`, `LINK_TO_PRIVATE_ADDRESS`;
  - Open Graph: `OPEN_GRAPH_INCOMPLETE`;
  - pages: `PAGE_CLIENT_ERROR`, `PAGE_EMPTY`, `PAGE_NOFOLLOW`, `PAGE_NO_LINKS`, `PAGE_SERVER_ERROR`,
    `PAGE_TOO_LARGE_TO_AUDIT`, `PAGE_UNREACHABLE`;
  - product: `PRODUCT_CURRENCY_MISSING`, `PRODUCT_NAME_MISSING`;
  - sitemap: `SITEMAP_LASTMOD_FUTURE`, `SITEMAP_URL_BLOCKED_BY_ROBOTS`,
    `SITEMAP_URL_NOT_HTML`, `SITEMAP_URL_PARAMETERS`, `SITEMAP_URL_PRIVATE`, `SITEMAP_URL_REDIRECTS`;
  - other: `SLOW_RESPONSE_TO_TAP`, `TITLE_MULTIPLE`;
  - URL: `URL_DOUBLE_SLASH`, `URL_UNDERSCORES`, `URL_UPPERCASE`.

  (An earlier version of this list named `SITEMAP_FETCH_FAILED`, which is a V5 code, not a rule, in place of
  `DESCRIPTION_MISSING`.)
- **T-2. Known order-dependent test:** `test_page_weight_end_to_end` fails after `test_url_rules`,
  `test_component_cache` and `test_host_audit` in that order, on `main` too; it passes alone. It should be isolated.
- **T-3. Web coverage is 42%.** Screens are tested mostly by the browser tests, not by Vitest. This is acceptable
  while the browser tests run in CI on every platform.
- **T-4. The macOS and Windows jobs test the committed `web/dist`, and Linux rebuilds it.** That is why R-2 was
  green on Linux. The new repository-checks job covers this on every PR within a minute.

## 7. Skills and automation (added in this PR)

**Project skills** (`.claude/skills/`; the repository had none):

| Skill | Use |
|---|---|
| `qc6-run` | start QC locally against the bundled test site and drive it. Verified today: launcher up, dev mode, site added, a 50-page check `completed` |
| `qc6-test` | pick and run the right tests (seconds, minutes, browser, full suite, web); report honestly |
| `qc6-merge-check` | before and after every merge: CI finished, conflicts resolved cleanly, `web/dist` rebuilt, the rule map regenerated, stacked PRs actually in `main` |
| `qc6-docs` | keep the handbook in step and rebuild its Word / PDF copies |

**CI and repository automation**

| Change | Why |
|---|---|
| `ci.yml`: `main`'s concurrency group is the commit SHA | stops GitHub cancelling pending `main` runs (R-5) |
| `ci.yml`: new **Repository checks** job (standard library + pytest, no database, under a minute) | reports R-2 / R-3 type breakage on every PR first; until #211 is in `main` it warns and passes |
| `.github/workflows/stacked-merge-guard.yml` | when a PR is merged into a branch other than `main`, it comments whether its changes will reach `main`, and says **Stranded merge** when they won't (R-1). Comment only. Replayed against today's #199: "stranded" at `main` before #210, "already in main" after; open-base and no-PR cases checked too |
| `.gitignore`: `secret.key` anywhere | see §4, secrets |

## 8. Decisions for the owner (not changed here)

1. **Protect `main`** (Settings → Branches): require the pull-request checks "Linux · Python 3.12 · full suite + web
   app", "Lint · Python (Ruff)" and "Repository checks", and require branches to be up to date before merging.
   This would have stopped R-3 and R-4.
2. **Merge order for today's open PRs:**
   - #211 first (repairs `main`);
   - then #212 (Pillow) and this PR, each after a fresh CI run;
   - then the handbook PR.
3. Split `api/app.py` into routers (C-1), one area per PR.
4. Backups (TD-13) and a health endpoint plus file logs (TD-12): each is its own PR when approved.
