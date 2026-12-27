# Cross-platform test report

## Where each kind of testing ran

| Platform | Real app, end to end | Automated test suites |
|---|---|---|
| Linux (this machine: Ubuntu 24.04, Python 3.13.18, PostgreSQL 16.15, Node 22.23.5, Chromium from Playwright 1.63) | **Yes**: passes 2–4, every check in these reports | Full backend suite on b8048fb: **3182 passed, 0 failed** (27 min 40 s); Vitest 18 files / 105 tests on #156 |
| Linux in Docker (Ubuntu 24.04 image, Python 3.12, docker-compose) | **Yes**, on 9b4d0a4: build, migrate, api, worker, sign-in, check, report (C-12, twice) | — |
| Linux, Python 3.11 / 3.12 / 3.13 | — | GitHub Actions (below) |
| macOS (Python 3.12, Homebrew PostgreSQL 16) | **BLOCKED**: no macOS machine | GitHub Actions: full suite, plus start.sh finds the Mac's PostgreSQL and the start scripts are executable |
| Windows (Python 3.12, the runner's PostgreSQL) | **BLOCKED**: no Windows machine | GitHub Actions: full suite |

The application code that the end-to-end runs exercised is the same on every platform. What only a person on macOS
or Windows can check: start.command and start.bat themselves, the browser opening by itself, and Ctrl+C or closing the
window. These stay BLOCKED here, never PASS.

## Continuous integration

| Tree | Commit | Run | Job | Result |
|---|---|---|---|---|
| main | 9ba9f33 | 52081208123 | Windows · Python 3.12 · full suite | success |
| main | 9ba9f33 | 52081208123 | Linux · Python 3.11 · full suite | success |
| main | 9ba9f33 | 52081208123 | Linux · Python 3.12 · full suite + web app | success |
| main | 9ba9f33 | 52081208123 | macOS · Python 3.12 · full suite | success |
| main | 9ba9f33 | 52081208123 | Linux · Python 3.13 · full suite | success |
| main | 9ba9f33 | 52081208123 | Lint · Python (Ruff) | success |
| main | 9ba9f33 | 52081208123 | Wheels · every package installs without compiling (macOS, Windows, Linux; Python 3.11-3.13) | success |
| #155 | cd59055 | 52120455485 | macOS · Python 3.12 · full suite | success |
| #155 | cd59055 | 52120455485 | Linux · Python 3.12 · full suite + web app | success |
| #155 | cd59055 | 52120455485 | Windows · Python 3.12 · full suite | success |
| #155 | cd59055 | 52120455485 | Lint · Python (Ruff) | success |
| #155 | cd59055 | 52120455485 | Linux · Python 3.11 · full suite | success |
| #155 | cd59055 | 52120455485 | Wheels · every package installs without compiling (macOS, Windows, Linux; Python 3.11-3.13) | success |
| #155 | cd59055 | 52120455485 | Linux · Python 3.13 · full suite | success |
| #156 final | 9b4d0a4 | 52129001169 | macOS · Python 3.12 · full suite | cancelled |
| #156 final | 9b4d0a4 | 52129001169 | Windows · Python 3.12 · full suite | success |
| #156 final | 9b4d0a4 | 52129001169 | Linux · Python 3.13 · full suite | success |
| #156 final | 9b4d0a4 | 52129001169 | Linux · Python 3.11 · full suite | success |
| #156 final | 9b4d0a4 | 52129001169 | Lint · Python (Ruff) | success |
| #156 final | 9b4d0a4 | 52129001169 | Linux · Python 3.12 · full suite + web app | success |
| #156 final | 9b4d0a4 | 52129001169 | Wheels · every package installs without compiling (macOS, Windows, Linux; Python 3.11-3.13) | success |
| #157 (these docs) | 2d99b7b | 52130931440 | Linux · Python 3.11 · full suite | success |
| #157 (these docs) | 2d99b7b | 52130931440 | Linux · Python 3.12 · full suite + web app | success |
| #157 (these docs) | 2d99b7b | 52130931440 | Wheels · every package installs without compiling (macOS, Windows, Linux; Python 3.11-3.13) | success |
| #157 (these docs) | 2d99b7b | 52130931440 | Linux · Python 3.13 · full suite | success |
| #157 (these docs) | 2d99b7b | 52130931440 | macOS · Python 3.12 · full suite | success |
| #157 (these docs) | 2d99b7b | 52130931440 | Windows · Python 3.12 · full suite | success |
| #157 (these docs) | 2d99b7b | 52130931440 | Lint · Python (Ruff) | success |

Each row is the latest attempt of the job. **#156's macOS job has not run.** On run 52129001169 (#156 at 9b4d0a4) it
was attempted three times (15:18, 16:23 and 16:39 UTC on 2026-12-27), and each time it was cancelled before it started
because no GitHub-hosted macOS runner picked it up ("not acquired by Runner … capacity constraints"). It has no result,
and it is not counted as a pass. The runs on #156's older heads (8720f77, b8048fb, 2afa564) hit the same, or were cancelled when a newer push superseded them, and are not listed.

## Platform-specific behaviour checked here

- **POSIX signals:** SIGINT and SIGTERM to the launcher stop the server and the worker. D-06 (SIGTERM left the worker
  running) is fixed in #156, with a test that is skipped on Windows, where there is no SIGTERM to send.
- **TIME_WAIT after a stop:** D-11. The fix is POSIX-only on purpose: on Windows `SO_REUSEADDR` would let two
  programs share a port, and TIME_WAIT doesn't block a plain bind there. Its test is skipped on Windows.
- **Docker:** D-12. The image's Python must meet `requires-python`, and its Playwright must be the pinned version.
  `tests/test_dockerfile.py` checks both.


---

Tested trees: main **9ba9f33** (pass 2), **b8048fb** (pass 3: #156 before D-11 and D-12), **9b4d0a4** (pass 4: #156 as it stands). Every figure here comes from `evidence/` (see README.md).
