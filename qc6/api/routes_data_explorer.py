"""Data explorer: read-only SQL on a check's crawl data.

Moved out of qc6/api/app.py (B6) with no change to the code. qc6/api/app.py imports this module at the
place the code used to be, so every route is registered in the same order, and re-exports its names.
"""
from __future__ import annotations

from fastapi import Depends
from fastapi.responses import FileResponse
from pydantic import BaseModel
from pydantic import Field
from qc6 import repo
from qc6 import services
from qc6.db.pool import get_pool
import asyncio
import os

from qc6.api.app import (  # noqa: E402  (app.py imports this module part-way, once these exist)
    app,
    current_member,
    problem,
)


# ------------------------------------------------------------------ data explorer (read-only SQL on a check's crawl data)
class ExploreIn(BaseModel):
    sql: str = Field(min_length=1, max_length=20_000)
    offset: int = Field(0, ge=0)
    limit: int = Field(100, ge=1, le=500)


async def _explore_run(run_id: int, me) -> None:
    pool = await get_pool()
    ok = await repo.value_runs_for_explore_run(pool, run_id, me["workspace_id"])
    if not ok:
        raise problem(404, "Check not found")


@app.get("/api/v2/runs/{run_id}/explore/schema")
async def explore_schema(run_id: int, me=Depends(current_member)):
    await _explore_run(run_id, me)
    from qc6 import data_explorer
    try:
        return await asyncio.to_thread(data_explorer.schema, run_id)
    except FileNotFoundError:
        raise problem(404, "No crawl data for this check", "The crawl data is kept for the latest checks of a site (QC6_KEEP_FULL_DATA); older checks keep their complete report ZIP.")


@app.post("/api/v2/runs/{run_id}/explore")
async def explore(run_id: int, body: ExploreIn, me=Depends(current_member)):
    await _explore_run(run_id, me)
    from qc6 import data_explorer
    try:
        out = await asyncio.to_thread(data_explorer.run, run_id, body.sql, body.offset, body.limit)
    except FileNotFoundError:
        raise problem(404, "No crawl data for this check", "The crawl data is kept for the latest checks of a site (QC6_KEEP_FULL_DATA); older checks keep their complete report ZIP.")
    except data_explorer.QueryError as e:
        raise problem(400, "The query couldn't run", str(e))
    if body.offset == 0:
        await services.log(await get_pool(), me["workspace_id"], me["id"], "explore.query", f"run:{run_id}",
                           {"sql": body.sql[:2000], "ms": out["elapsed_ms"]})
    return out


@app.post("/api/v2/runs/{run_id}/explore.csv")
async def explore_csv(run_id: int, body: ExploreIn, me=Depends(current_member)):
    await _explore_run(run_id, me)
    from qc6 import data_explorer
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    try:
        n = await asyncio.to_thread(data_explorer.export_csv, run_id, body.sql, tmp)
    except FileNotFoundError:
        os.unlink(tmp)
        raise problem(404, "No crawl data for this check")
    except data_explorer.QueryError as e:
        os.unlink(tmp)
        raise problem(400, "The query couldn't run", str(e))
    await services.log(await get_pool(), me["workspace_id"], me["id"], "explore.export", f"run:{run_id}",
                       {"sql": body.sql[:2000], "rows": n})
    from starlette.background import BackgroundTask
    return FileResponse(tmp, media_type="text/csv", filename=f"qc-run{run_id}-query.csv",
                        headers={"X-Row-Count": str(n)}, background=BackgroundTask(os.unlink, tmp))

__all__ = [
    "ExploreIn",
    "_explore_run",
    "explore",
    "explore_csv",
    "explore_schema",
]
