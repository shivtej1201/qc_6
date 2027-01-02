---
name: qc6-merge-check
description: Check a QC V6 pull request before it is merged and check main after - CI finished, conflicts resolved cleanly, built files rebuilt, stacked PRs actually reaching main. Use when preparing a PR for merge, resolving a merge conflict, merging main into a branch, or after any merge to main.
---

# Merge check (before and after merging)

On 2 January 2027, `main` broke three ways in one afternoon:
- stacked PRs were merged into side branches and never reached `main`;
- a hand-merged `web/dist/index.html` loaded a stylesheet that doesn't exist;
- conflict leftovers made `qc6/data_workbook.py` fail to compile.

Each check below would have caught one of them.

## Before merging a PR

1. **CI has finished and is green** on the PR's latest commit: `gh pr checks <n>`, or the checks tab. Don't merge
   while checks are still running.
2. **Base is `main`**, unless the stack's merge order is planned (see "Stacks").
3. **If you resolved a conflict** (including "merge main into branch"):
   - delete each marker line *whole*: `<<<<<<< branch`, `=======`, `>>>>>>> branch`, including the branch name;
   - keep one side or write the combination, never both sides;
   - `python -m pytest -q tests/test_sources_whole.py`: it must pass;
   - `web/dist/*`: never merge by hand. Take either side, then `cd web && npm ci && npm run build` and commit;
     `pytest tests/test_web_dist_consistent.py` must pass;
   - `docs/implementation/RULE_CHECKER_MAP.md`: regenerate it with
     `python -m qc6.domain.rule_checkers > docs/implementation/RULE_CHECKER_MAP.md`;
   - run the tests of every file that conflicted (`qc6-test`, step 2).
4. **Test results in the PR** are from a real run on that exact commit.

## Stacks (PR B based on PR A's branch)

- Merge from the bottom: A into `main` first. Then change B's base to `main` (GitHub offers this when A's branch is
  deleted) and merge B into `main`.
- Never merge B into A's branch after A has gone into `main`: B's changes then stay on a side branch.
  The "Stacked merge guard" workflow comments on the PR when this happens.

## After merging

```bash
git fetch origin
git merge-base --is-ancestor <PR head sha> origin/main && echo "in main"    # for every PR just merged
gh run list --branch main --limit 3                                          # main's CI for the merge commit
```

If a PR is not in `main`, or `main`'s CI fails, fix `main` first with a PR, before merging anything else.
