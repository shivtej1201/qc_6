"""Every committed source file is whole: each Python file compiles, and no file keeps what a merge conflict leaves.

A conflict resolved in a hurry once left, in main, both sides of a conflict plus the branch names from the marker
lines (" fix/..." and " main"). One of those files was qc6/data_workbook.py, and the SEO data workbook download then
failed with an IndentationError while the app still started (the module is imported when the workbook is asked
for). These checks read files only, so they take about a second on every platform.
"""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXT = (".py", ".md", ".ts", ".tsx", ".css", ".yml", ".yaml", ".toml", ".json", ".html", ".sh", ".bat", ".command")
MARKER = re.compile(r"^(<{7}|>{7})( |$)|^={7}$")


def _tracked():
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [ROOT / p for p in out.splitlines() if p.endswith(TEXT) and not p.startswith("web/dist/")]


def test_every_python_file_compiles():
    bad = []
    for p in _tracked():
        if p.suffix == ".py" and p.is_file():
            try:
                compile(p.read_text(encoding="utf-8"), str(p), "exec")
            except SyntaxError as e:
                bad.append(f"{p.relative_to(ROOT)}:{e.lineno}: {e.msg}")
    assert not bad, "Python files that do not compile:\n" + "\n".join(bad)


def test_no_file_keeps_merge_conflict_markers():
    bad = []
    for p in _tracked():
        if not p.is_file():
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if MARKER.match(line):
                bad.append(f"{p.relative_to(ROOT)}:{n}: {line[:40]}")
    assert not bad, "merge conflict markers left in:\n" + "\n".join(bad)


def test_no_file_keeps_a_conflicts_branch_name_lines():
    """What is left when the marker characters are deleted but the branch names they carried are not: a line that is
    only a branch name of this repository, such as " main" or " fix/land-stranded-stacks"."""
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    names = re.compile(r"^\s*(main|(feature|fix|docs|chore|perf|test)/[\w.-]+)\s*$")
    bad = []
    for rel in out.splitlines():
        if rel.endswith((".py", ".md", ".ts", ".tsx")) and not rel.startswith("web/dist/"):
            p = ROOT / rel
            if not p.is_file():
                continue
            for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if names.match(line):
                    bad.append(f"{rel}:{n}: {line.strip()}")
    assert not bad, "lines that are only a branch name (left from a merge conflict):\n" + "\n".join(bad)
