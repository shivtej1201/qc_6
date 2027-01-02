"""The content quality workbook of a check (Website_Content_Quality_Intelligence_Report.xlsx), prepared the same way
for the download button on the SEO report screen (GET /api/v2/runs/{id}/content-quality.xlsx) and for the Report
Centre, whose worker builds it in the background and keeps it with the check (qc6.report_centre, kind
"content_quality"): the check's content spill with page types and the previous check, the site's review decisions,
the workbook's header facts and the site's content settings.
"""
from __future__ import annotations

import asyncio
import json
import os
from typing import Any, Dict, Optional
from qc6 import timezones

NO_ANALYSIS = ("This check has no content analysis. Content quality is recorded by checks made since it was added "
               "(and not turned off in the site's settings); run a new check.")


def has_analysis(run_id: int) -> bool:
    from qc6 import content_quality as CQ, report_package as RP
    return os.path.exists(CQ.db_path(RP.run_dir(int(run_id))))


async def spill(pool, run: Dict[str, Any]) -> Optional[str]:
    """The check's content spill (qc6.content_report.cached_spill), with page types and the previous finished check
    that has a content analysis; None when the check has none."""
    from qc6 import content_quality as CQ, content_report as CR, report_package as RP
    rd = RP.run_dir(run["id"])
    if not os.path.exists(CQ.db_path(rd)):
        return None
    prev_db = None
    for r in await pool.fetch("""SELECT id FROM runs WHERE site_id = $1 AND id < $2 AND status = 'completed'
                                 ORDER BY id DESC LIMIT 10""", run["site_id"], run["id"]):
        cand = CQ.db_path(RP.run_dir(r["id"]))
        if os.path.exists(cand):
            prev_db = cand
            break
    templates = {r["url"]: r["name"] for r in await pool.fetch(
        """SELECT p.url, t.name FROM pages p JOIN templates t ON t.id = p.template_id WHERE p.run_id = $1""", run["id"])}
    return await asyncio.to_thread(CR.cached_spill, rd, templates, prev_db)


async def inputs(pool, run: Dict[str, Any], site: Dict[str, Any]) -> Dict[str, Any]:
    """What CR.write needs beside the spill: reviews, header facts, settings, and the key the download caches on."""
    from qc6 import content_quality as CQ, content_report as CR, content_review as CRV
    reviews = await CRV.for_site(pool, site["id"])
    total = await pool.fetchval("SELECT count(*) FROM pages WHERE run_id = $1", run["id"])
    meta = {"site": site.get("name") or site.get("primary_host") or "", "run_id": run["id"],
            "started_at": timezones.local(run["started_at"]).strftime("%Y-%m-%d %H:%M") if run.get("started_at") else "",
            "finished_at": timezones.local(run["finished_at"]).strftime("%Y-%m-%d %H:%M") if run.get("finished_at") else "",
            "total_urls": int(total or 0)}
    cfg = CQ.config(site.get("settings"))
    rev_sig = json.dumps(sorted((k, v.get("state"), v.get("decided_at"), v.get("revalidation")) for k, v in reviews.items()))
    key = [CR.VERSION, CQ.VERSION, run["id"], rev_sig, json.dumps(cfg, sort_keys=True), meta["site"], meta["total_urls"]]
    return {"reviews": reviews, "meta": meta, "cfg": cfg, "key": key}


async def write(pool, run: Dict[str, Any], site: Dict[str, Any], path: str) -> None:
    """Write the workbook to path (the Report Centre's builder). LookupError when the check has no content analysis."""
    from qc6 import content_report as CR
    sp = await spill(pool, run)
    if sp is None:
        raise LookupError(NO_ANALYSIS)
    inp = await inputs(pool, run, site)
    await asyncio.to_thread(CR.write, path, sp, inp["meta"], inp["reviews"], inp["cfg"])
