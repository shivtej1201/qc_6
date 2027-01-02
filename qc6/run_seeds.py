"""A check's seed list (the pages it crawls) lives in its run folder, not in runs.options.

runs/<id>/seed_urls.json.gz holds the list; runs.options keeps only its length ("_seeds"). A resume reads the same
pages back from the file. Checks made before this change kept the list in runs.options["_urls"]: load() still reads
it there, so those checks resume as before.
"""
from __future__ import annotations

import gzip
import json
import os
from typing import Any, Dict, List, Optional

from qc6.settings import settings

NAME = "seed_urls.json.gz"


def path(run_id: int) -> str:
    return os.path.join(settings.data_dir, "runs", str(int(run_id)), NAME)


def save(run_id: int, urls: List[str], opts: Dict[str, Any]) -> None:
    """Write the list (atomically: a crash leaves the old file or none) and note its length in opts."""
    p = path(run_id)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump(list(urls), f)
    os.replace(tmp, p)
    opts.pop("_urls", None)
    opts["_seeds"] = len(urls)


def load(run_id: int, opts: Dict[str, Any]) -> Optional[List[str]]:
    """The saved seed list, or None when none was saved yet."""
    if opts.get("_urls"):                                   # a check from before the list moved to the run folder
        return list(opts["_urls"])
    if not opts.get("_seeds"):
        return None
    try:
        with gzip.open(path(run_id), "rt", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):                           # the file is gone or damaged: work the list out again
        return None
