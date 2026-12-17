"""Disk retention for finished checks: the full crawl data of the last QC6_KEEP_FULL_DATA checks per site
(default 5) stays; for older ones only the report ZIP (and everything in Postgres) is kept.

A 1.25 lakh-page check keeps several GB of working data (the crawl database the Data explorer, Links explorer, queue
and exports read, Parquet link facts, fingerprints, the raw-HTML archive). Once a check is old, its complete report
ZIP holds the same results (every link, URL, image, issue and the seed), so the working files go. Never touched: the
newest N finished checks of each site, a check whose report is still queued / building, a check without a ready ZIP,
and anything in Postgres (pages, problems, tickets, scores, report metadata). QC6_KEEP_FULL_DATA=0 turns it off.
"""
from __future__ import annotations

import logging
import os
import shutil
from typing import Any, Dict

from qc6.settings import settings

log = logging.getLogger("qc6.retention")
WORKING = ("coverage.db", "coverage.db-wal", "coverage.db-shm", "fingerprints.json",
           "page_analysis.db", "page_analysis.db-wal", "page_analysis.db-shm")
WORKING_DIRS = ("facts", "reports", "html")


def keep_n() -> int:
    try:
        return max(0, int(os.environ.get("QC6_KEEP_FULL_DATA", "5")))
    except ValueError:
        return 5


def _size(path: str) -> int:
    if os.path.isfile(path):
        return os.path.getsize(path)
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def free_run(run_id: int) -> int:
    """Remove a check's working files (keeps package/*.zip). Returns bytes freed."""
    d = os.path.join(settings.data_dir, "runs", str(int(run_id)))
    freed = 0
    for name in WORKING:
        p = os.path.join(d, name)
        if os.path.exists(p):
            freed += _size(p)
            os.unlink(p)
    for name in WORKING_DIRS:
        p = os.path.join(d, name)
        if os.path.isdir(p):
            freed += _size(p)
            shutil.rmtree(p, ignore_errors=True)
    pkg = os.path.join(d, "package")
    if os.path.isdir(pkg):                       # unzipped leftovers of an older build; the ZIP itself stays
        for name in os.listdir(pkg):
            p = os.path.join(pkg, name)
            if os.path.isdir(p):
                freed += _size(p)
                shutil.rmtree(p, ignore_errors=True)
    return freed


async def apply(pool, n: int = -1) -> Dict[str, Any]:
    n = keep_n() if n < 0 else n
    if n <= 0:
        return {"checks": 0, "bytes": 0}
    rows = await pool.fetch("""
        SELECT r.id FROM (
          SELECT id, site_id, ROW_NUMBER() OVER (PARTITION BY site_id ORDER BY id DESC) AS rn
            FROM runs WHERE status IN ('completed', 'failed', 'cancelled')) r
        JOIN runs x ON x.id = r.id
       WHERE r.rn > $1 AND NOT COALESCE((x.summary->>'data_pruned')::boolean, false)
         AND EXISTS (SELECT 1 FROM reports rp WHERE rp.run_id = r.id AND rp.kind = 'package' AND rp.status = 'ready')
         AND NOT EXISTS (SELECT 1 FROM reports rp WHERE rp.run_id = r.id AND rp.status IN ('queued', 'building'))""", n)
    freed = 0
    for r in rows:
        try:
            b = free_run(r["id"])
        except OSError:
            log.warning("could not free the working data of check %s", r["id"], exc_info=True)
            continue
        freed += b
        await pool.execute("""UPDATE runs SET summary = summary || jsonb_build_object('data_pruned', true,
                              'data_pruned_bytes', $2::bigint, 'data_pruned_at', now()) WHERE id = $1""", r["id"], b)
    if rows:
        log.info("retention: working data of %d older checks removed (%.1f GB); their report ZIPs are kept",
                 len(rows), freed / 1e9)
    return {"checks": len(rows), "bytes": freed}
