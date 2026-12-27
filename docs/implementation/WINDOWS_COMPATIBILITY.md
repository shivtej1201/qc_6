# Windows compatibility and the Windows CI job

Status on 2026-12-26: **the full backend suite passes on Windows** (Python 3.12, `windows-latest`, PostgreSQL from the
runner image). The CI job is now **blocking**: a Windows failure fails the workflow. It was advisory (owner decision
D2) until it had been green.

## 1. Evidence
| Commit | Job | Result | Test time | Job time |
|---|---|---|---|---|
| `6bf7b57` (P7.2 job added) | Windows advisory | 2,086 passed, 4 skipped, **5 failed** | — | — |
| `0bc0a64` (#144 head, the five fixes) | Windows advisory | **2,211 passed, 5 skipped, 0 failed** | 57.3 min | 57.4 min |
| `c34f7ea` (`main`, everything merged) | Windows advisory | **3,052 passed, 5 skipped, 0 failed** | 57.4 min | 58.7 min |
| this branch | Windows blocking | the pull request's own run (see the PR) | | |

Linux (3.11, 3.12, 3.13) and macOS passed on `c34f7ea` too. Every Windows failure seen so far was a reproducible
defect, now fixed; no flaky test has been seen on Windows.

## 2. The defects that were fixed (#144)
| Area | Defect | Fix |
|---|---|---|
| URL / SSRF validation | `_try_parse_numeric_ip` missed the two- and three-part numeric forms (`127.1`, `0x7f.1`), so on Windows they reached DNS (which failed) instead of being refused as private, which made the behaviour differ by OS | WHATWG-style numeric host parsing (hex, octal, decimal; 1–4 parts; trailing dot); the address is refused on every OS without a DNS lookup |
| Database pool | one asyncpg pool was shared by two event loops (two SEO browser tests) | one pool per running event loop; closed loops are dropped |
| HTML extraction | libxml2 versions differ on binary content (Windows wheels carry a newer libxml2) | the lxml parse is skipped when the first 8 KB hold a NUL byte; the same result on every libxml2 |
| Tests | Windows cannot delete a workbook that openpyxl still has open | the test closes the workbook first |
| Tests (earlier) | missing time-zone data | `tzdata` in the requirements |

## 3. Paths, files, processes, environment
* **Paths**: the code builds paths with `os.path` / `pathlib`; test output on Windows shows `tests\…` paths and passes.
* **Files**: temporary workbooks and spill files are closed before they are removed (the Windows rule that an open
  file cannot be deleted).
* **Processes**: the worker is stopped with Ctrl+Break on Windows (`launcher.stop()`, `CREATE_NEW_PROCESS_GROUP`)
  and with SIGTERM elsewhere. Five tests that send POSIX signals are skipped on Windows, with the reason printed by
  `-rs`: `test_perf_1c_workers.py:260`, `test_recovery.py:79`, `test_worker_supervision.py:113`, `:125`, `:163`.
  The stop path itself is covered on Windows by the supervisor tests.
* **Environment variables**: read once at start-up (`qc6.settings`); tests set them before importing `qc6`, which
  is the same on every OS.
* **Database**: QC uses PostgreSQL on every platform. The per-check working files are SQLite (`coverage.db`); locking
  is the same on Windows, and the suite exercises them on Windows.
* **Browser automation**: Playwright's Chromium is installed by `python -m playwright install chromium`; the browser
  tests pass on Windows.

## 4. Speed and the time limit
Windows runs the same suite about 2.3× slower than Linux: 55.4 min against 24.3 min for 2,216 tests (`0bc0a64`).
It is slower everywhere (spider tests 4×, fix verification 7×), most of all where tests open many local
connections. The 60-minute limit left 76 seconds on `c34f7ea`, so a few more tests would have turned it into a
timeout that says nothing about Windows. It is now **90 minutes** (macOS: 60, from 40; it took 37.9 min).
The Windows job prints the 25 slowest tests (`--durations=25`) to keep an eye on this.

## 5. Making it a required check
The workflow now fails when the Windows job fails. To **block merging** on it, the repository owner adds the jobs as
required status checks in the branch protection for `main`. `main` has no branch protection today, and that is a
repository setting this work does not change. Suggested once this branch's own Windows run is green: require the
three Linux jobs, macOS, Windows and Wheels.
