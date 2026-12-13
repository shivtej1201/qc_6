"""Reverse Phase 2 issue remaps (fix_remaps), newest first.

Dry run by default: prints what would be reversed and what would be refused, changes nothing.

    python scripts/phase2_identity_rollback.py                 # every site, dry run
    python scripts/phase2_identity_rollback.py --site 12       # one site, dry run
    python scripts/phase2_identity_rollback.py --site 12 --apply
    python scripts/phase2_identity_rollback.py --apply --skip-incompatible

A record is refused (and, without --skip-incompatible, nothing at all is changed) when reversing it would be wrong:
the fix changed identity again, another fix now holds the old key, a superseded fix is no longer superseded, or a
group ticket moved by QC was changed since. Activity after the remap (findings, status changes, comments) is kept.
Exit code: 0 done / nothing to do, 2 something was refused, 1 error.
Stop the workers first: the advisory lock serialises with apply(), but a worker running old code would remap again.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


async def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--site", type=int, help="only this site id")
    ap.add_argument("--apply", action="store_true", help="make the changes (default: dry run)")
    ap.add_argument("--skip-incompatible", action="store_true",
                    help="with --apply: reverse what can be reversed, report the rest")
    a = ap.parse_args(argv)
    import asyncpg
    from qc6 import remap
    from qc6.db.pool import _init
    from qc6.settings import clean_dsn, settings
    pool = await asyncpg.create_pool(clean_dsn(settings.database_url), min_size=1, max_size=2, init=_init)
    try:
        rep = await remap.rollback(pool, site_id=a.site, apply=a.apply, skip_incompatible=a.skip_incompatible)
    finally:
        await pool.close()
    print(json.dumps(rep, indent=2, default=str))
    print(f"{'Applied' if rep['applied'] else 'Dry run (nothing changed)'}: "
          f"{len(rep['reversed'])} reversible, {len(rep['refused'])} refused.", file=sys.stderr)
    return 2 if rep["refused"] else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
