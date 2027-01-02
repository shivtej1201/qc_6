---
name: qc6-test
description: Run QC V6's automated tests - the right subset for a change, the browser tests, the full backend suite against a throwaway PostgreSQL, and the web app's Vitest tests - and report the results honestly. Use before opening or updating a pull request, after a merge, or when asked to test.
---

# Test QC V6

Full reference: `docs/TESTING.md`. Here is the working procedure.

## 0. A database that may be wiped

The suite drops and recreates the `public` schema of `QC6_TEST_DATABASE_URL`. Point it only at an empty database
made for the run. **Never** point it at a database with data in it, and never at production.

```bash
createdb -h 127.0.0.1 -U postgres qc6_test_$$          # or: psql -c 'CREATE DATABASE ...'
export QC6_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:5432/qc6_test_$$
export PYTHONPATH=engine:.
```

## 1. Seconds: always

```bash
ruff check .                                             # lint (ruff format is not adopted; don't reformat)
python -m pytest -q tests/test_sources_whole.py tests/test_web_dist_consistent.py
python -m qc6.domain.rule_checkers | diff - docs/implementation/RULE_CHECKER_MAP.md   # after adding or changing rules
```

- `test_sources_whole.py`: every Python file compiles, and no merge-conflict leftovers.
- `test_web_dist_consistent.py`: the committed web app build is whole.

## 2. Minutes: the files for what you changed

Use `grep -l <module> tests/*.py`, then run those files. Some common pairs:

| Changed | Run at least |
|---|---|
| `qc6/data_workbook.py`, `qc6/workbook_analysis.py`, `qc6/rule_basis.py` | `test_data_workbook.py test_workbook_analysis.py test_rule_basis.py` |
| a rule / checker | `test_fix_verification.py` plus the rule's own test file |
| Image QC (`qc6/image_*`, `engine/qcv5/audit/image_*`) | every `tests/test_image_*.py` |
| crawler (`engine/qcv5/crawler/*`) | `test_url_scope.py test_link_image_attributes.py` plus the crawler tests that import it |
| `web/src/**` | rebuild (`cd web && npm ci && npm run build`), then `cd web && npm test`, then `tests/test_e2e_*.py` |

## 3. The browser tests

`tests/test_e2e_*.py`: 45 tests, about 13 minutes. They use the committed `web/dist`. If they fail across
unrelated screens, check `web/dist` before anything else (step 1).

## 4. The full suite: before asking for a merge

```bash
python -m pytest -q -p no:cacheprovider tests > full.log 2>&1; echo "exit $?" >> full.log
```

- About 4,000 tests, 30–40 minutes on 4 cores. Run it in the background and do something else meanwhile.
- Known order-dependent test: `test_page_weight_end_to_end` can fail after `test_url_rules`, `test_component_cache`
  and `test_host_audit`. It also fails on `main` in that order and passes alone.

## 5. Web app

```bash
cd web && npm ci && npm run lint && npm test && npm run build
```

## Reporting

- Report the exact numbers from the run ("3,721 passed, 0 failed"), the commit tested, and anything skipped.
- Separate failures that also happen on `main` from new ones. Check this by running the same tests on `main`.
- Never say a test passed unless it ran on the exact tree being merged.
- Never say CI passed without reading the checks on the PR.
- Drop the test database when done.
