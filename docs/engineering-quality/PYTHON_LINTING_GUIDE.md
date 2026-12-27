# Python linting guide

| | |
|---|---|
| Tool | [Ruff](https://docs.astral.sh/ruff/) 0.17.8, pinned in `requirements-lint.txt` |
| Configuration | `pyproject.toml`, sections `[tool.ruff]`, `[tool.ruff.lint]`, `[tool.ruff.lint.per-file-ignores]` |
| Scope | every Python file in the repository except `web/` and `docs/`: `qc6/`, `engine/`, `tests/`, `scripts/` (319 files, about 78,000 lines) |
| CI | job **Lint · Python (Ruff)** in `.github/workflows/ci.yml`, on Python 3.11 (the oldest supported version and the rule target) |
| Status | **Tested and verified**: `ruff check .` reports no findings on the branch that introduces it |

## 1. Run it locally

```bash
pip install -r requirements-lint.txt
```

```bash
ruff check .
```

To see a rule's explanation:

```bash
ruff rule F841
```

Ruff can fix some findings itself (`ruff check --fix .`). Review the diff before committing: removing an import is safe only when nothing else reads it as a module attribute (for example a test that monkeypatches `module.name`).

`ruff format` is **not** adopted. The project keeps its compact style, and reformatting 78,000 lines would bury real changes in review.

## 2. Rules

| Selected | Why |
|---|---|
| `F` (pyflakes) | unused imports and variables, undefined names, redefinitions, f-strings without placeholders |
| `E4`, `E7`, `E9` | import placement, statement mistakes (bare `except`, comparisons to `None` with `==`), syntax errors |
| `B006` | mutable default arguments |
| `B009` | `getattr(x, "name")` with a constant name |
| `B023` | closures that capture a loop variable (a classic late-binding bug) |
| `B034` | `re.sub`/`re.split` with positional `count`/`flags` (easy to swap by mistake) |

| Ignored everywhere | Why |
|---|---|
| `E701`, `E702` | one-line `if x: return` and `a = 1; b = 2` are the project's compact style (84 places) |
| `E731` | small named lambdas, for example `p75 = lambda key: ...` (14 places) |
| `E741` | `l` as a name in short comprehensions (40 places) |

| Ignored for one file | Why |
|---|---|
| `B023` in `qc6/workers/visit_stage.py`, `scripts/bench_mapping.py`, `tests/test_e2e_routes.py` | reviewed: each closure is called within the same loop iteration that defines it, so the late binding B023 warns about cannot happen |

`# noqa: F811` on a test function marks a pytest fixture imported from another test module and used as a parameter; this convention already existed in the suite.

## 3. Baseline when it was introduced (`main` `496a5f2`)

| Measure | Findings |
|---|---:|
| Ruff 0.17.8 default rule set, no configuration | 5,451 (mostly style and modernisation rules) |
| The correctness core (`E4`, `E7`, `E9`, `F`) | 212 |
| of which the four style rules now ignored | 138 |
| Bugbear rules selected (`B006`, `B009`, `B023`, `B034`) | 19 (14 of them the reviewed B023 false positives) |
| **Findings under the adopted configuration** | **79** |

All 79 were fixed in the same change:

| Kind | Count | Fix |
|---|---:|---|
| Unused imports (`F401`) | 51 | removed; none was read as a module attribute elsewhere (checked with `grep`) |
| Fixture parameters reported as redefinitions (`F811`) | 8 | `# noqa: F811` (existing convention) on 7 test functions; 1 real duplicate import removed in `scripts/bench_capacity.py` |
| Unused local variables (`F841`) | 7 | assignment removed and the call kept where it has an effect (`site_for` still checks the workspace; `u.port` still rejects a malformed port) |
| f-strings without placeholders (`F541`) | 4 | plain strings |
| Positional `count` in `re.sub` (`B034`) | 4 | `count=1` |
| Several imports on one line, import not at top (`E401`, `E402`) | 3 | split, moved |
| Bare `except` (`E722`) | 1 | `except BaseException:`: exactly as broad, now explicit |
| Constant `getattr` (`B009`) | 1 | attribute access (the attribute's presence is checked first) |

No behaviour change was intended. The full backend suite was run on the result (see the engineering-quality baseline and the pull request).

## 4. Legacy findings outside the adopted rules: remediation plan

These are **not** errors under the adopted configuration. They are recorded so they can be adopted one rule at a time, each in its own small pull request with the full suite run.

| Rule | Findings | Assessment | Proposed step |
|---|---:|---|---|
| `B904` raise without `from` inside `except` | 146 | mostly `HTTPException` raised from a caught error; adding `from e` (or `from None`) improves tracebacks | adopt for `qc6/` first, then `engine/` |
| `B905` `zip()` without `strict=` | 45 | each needs a decision: equal lengths (`strict=True`) or deliberate truncation (`strict=False`) | review per call; adopt afterwards |
| `B008` call in a default argument | 162 | almost all are FastAPI's `Depends(...)`/`Query(...)`, which is the framework's documented pattern | adopt with `extend-immutable-calls` for the FastAPI helpers, so only real cases remain |
| `B007` unused loop variable | 10 | rename to `_` | adopt |
| `UP` (pyupgrade), `SIM`, `C4`, `RUF` | about 4,900 together | style and modernisation; large mechanical diffs | not planned; revisit only with a formatter decision |

## 5. When the lint job fails

1. Run `ruff check .` locally and read the rule with `ruff rule <code>`.
2. Fix the code. Do not add a global ignore to make the job pass.
3. If a finding is a reviewed false positive, add `# noqa: <code>` on that line with a short reason, or a per-file ignore with a comment in `pyproject.toml`, and mention it in the pull request.
