"""Read local settings from a .env file next to the code (roadmap L1), so a developer sets them once instead of in
every shell. Loaded when the qc6 package is first imported: the launcher, the API, the worker and scripts all see it.

Rules, chosen so the file can never surprise a running system:
- Only QC6_* names (plus PORT) are taken; anything else in the file is ignored here.
- A variable already set in the environment always wins: the file only fills gaps.
- Empty values are skipped, so a copy of .env.example with blanks changes nothing.
- One KEY=VALUE per line; "export " in front, a UTF-8 BOM and Windows line ends are fine; '#' starts a comment only at
  the beginning of a line (passwords may contain '#'); matching single or double quotes around a value are removed.
- QC6_ENV_FILE picks another file, or "none" to read no file (the test suite does this).
The values are never logged or printed.
"""
from __future__ import annotations

import os
import re
from typing import Dict, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_NAME = re.compile(r"^(QC6_[A-Z0-9_]+|PORT)$")
loaded: Dict[str, str] = {}          # name -> the file it came from (no values), for diagnostics


def parse(text: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for line in text.lstrip("\ufeff").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not _NAME.match(key):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if value:
            out[key] = value
    return out


def path() -> Optional[str]:
    choice = os.environ.get("QC6_ENV_FILE")
    if choice is not None and choice.strip().lower() in ("", "none", "0", "false"):
        return None
    return os.path.abspath(choice) if choice else os.path.join(ROOT, ".env")


def load() -> Dict[str, str]:
    """Fill unset QC6_* variables from the file; returns the names it set. Safe to call more than once."""
    p = path()
    if not p or not os.path.isfile(p):
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            pairs = parse(f.read())
    except (OSError, UnicodeDecodeError):
        return {}
    added = {}
    for k, v in pairs.items():
        if k not in os.environ:
            os.environ[k] = v
            added[k] = p
    loaded.update(added)
    return added
