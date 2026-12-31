"""PERF-FU-03: the internal-tickets list.

* The same answer, faster: each group's pages are counted in one grouped pass (it was a subquery per group over every
  group's findings: 14.7 s of 15.3 s for 1,553 tickets of a 50,000-page check). The details are compared here with
  main's queries (kept below, unchanged, as the reference) on a real check, including closed and raised groups and a
  second check, so a past check's figures differ from the current ones.
* Pages: limit / offset return the same tickets, in the same order, as the whole list (total says how many); a page
  without a search works out only its own tickets' details; tid returns that one ticket. Without them the answer is the
  whole list, as before, so the screen and every report are unchanged.
"""
import asyncio
import json
import os
from typing import Any, Dict, List

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from fixture_site import FixtureSite  # noqa: E402
from qc6 import internal_tickets as it  # noqa: E402
from qc6.workers.runner import execute_run  # noqa: E402


def _pool(dsn):
    import asyncpg
    from qc6.db.pool import _init
    return asyncpg.create_pool(dsn, min_size=1, max_size=3, init=_init)


# ------------------------------------------------------------------ main's queries, unchanged: the reference
async def _old_details_of_run(pool, site_id: int, run_id: int, keys: List[str], mode: str) -> Dict[str, Dict[str, Any]]:
    """_details() for one check: addresses, pages, listed addresses and example page from that check's findings."""
    out: Dict[str, Dict[str, Any]] = {k: {"urls": 0, "pages": 0, "list": [], "example": "", "fix": "", "why": "", "text": ""} for k in keys}
    gk = it.group_key_sql('f', mode)
    rows = await pool.fetch(f"""
        WITH fx AS (SELECT f.*, {gk} AS gkey FROM fixes f
                     WHERE f.site_id = $1 AND {gk} = ANY($2::text[])
                       AND EXISTS (SELECT 1 FROM findings fd WHERE fd.fix_id = f.id AND fd.run_id = $3))
        SELECT x.gkey, COUNT(DISTINCT CASE WHEN x.subject ~ '{it._ADDR}' THEN x.subject END) AS urls,
               (SELECT COUNT(DISTINCT fd.page_url) FROM findings fd JOIN fx x2 ON x2.id = fd.fix_id
                 WHERE fd.run_id = $3 AND x2.gkey = x.gkey) AS pages,
               (SELECT MIN(fd.page_url) FROM findings fd JOIN fx x2 ON x2.id = fd.fix_id
                 WHERE fd.run_id = $3 AND x2.gkey = x.gkey) AS example,
               -- that check's own texts where it recorded them (fix_counts.texts, migration 035), as _details_of_run
               (ARRAY_AGG(COALESCE(fc.texts, x.texts) ORDER BY x.pages_affected DESC, x.id))[1] AS texts
          FROM fx x LEFT JOIN fix_counts fc ON fc.fix_id = x.id AND fc.run_id = $3 GROUP BY x.gkey""", site_id, keys, int(run_id))
    for r in rows:
        out[r["gkey"]].update(urls=int(r["urls"] or 0), pages=int(r["pages"] or 0), example=r["example"] or "",
                              texts=r["texts"] or {})
    lst = await pool.fetch(f"""
        SELECT gkey, subject, detail, pages, example FROM (
          SELECT {gk} AS gkey, f.subject, COALESCE(fc.pages_counted, f.pages_affected) AS pages,
                 (SELECT MIN(fd.page_url) FROM findings fd WHERE fd.fix_id = f.id AND fd.run_id = $3) AS example,
                 (SELECT fd.evidence->>'detail' FROM findings fd WHERE fd.fix_id = f.id AND fd.run_id = $3 {it.FIRST_FINDING}) AS detail,
                 ROW_NUMBER() OVER (PARTITION BY {gk} ORDER BY COALESCE(fc.pages_counted, f.pages_affected) DESC, f.subject, f.id) AS rn
            FROM fixes f LEFT JOIN fix_counts fc ON fc.fix_id = f.id AND fc.run_id = $3
           WHERE f.site_id = $1 AND {gk} = ANY($2::text[]) AND f.subject ~ '{it._ADDR}'
             AND EXISTS (SELECT 1 FROM findings fd WHERE fd.fix_id = f.id AND fd.run_id = $3)) x
         WHERE rn <= {it.LISTED} ORDER BY gkey, rn""", site_id, keys, int(run_id))
    for r in lst:
        out[r["gkey"]]["list"].append({"url": r["subject"], "detail": r["detail"] or "", "pages": r["pages"], "example": r["example"] or ""})
    return out


async def _old_details(pool, site_id: int, keys: List[str], mode: str = "issue_type") -> Dict[str, Dict[str, Any]]:
    """Per group: affected addresses / pages counted, the first it.LISTED addresses with status, and an example page.
    Open fixes only when the group still has some (a closed group shows what it had)."""
    out: Dict[str, Dict[str, Any]] = {k: {"urls": 0, "pages": 0, "list": [], "example": "", "fix": "", "why": "", "text": ""} for k in keys}
    rows = await pool.fetch(f"""
        WITH fx AS (SELECT f.*, {it.group_key_sql('f', mode)} AS gkey,
                           BOOL_OR({it.OPEN}) OVER (PARTITION BY {it.group_key_sql('f', mode)}) AS group_open
                      FROM fixes f WHERE f.site_id = $1),
        live AS (SELECT * FROM fx WHERE gkey = ANY($2::text[]) AND ({it.OPEN.replace('f.', 'fx.')} OR NOT group_open))
        SELECT l.gkey, COUNT(DISTINCT l.id) AS fixes,
               COUNT(DISTINCT CASE WHEN l.subject ~ '{it._ADDR}' THEN l.subject END) AS urls,
               (SELECT COUNT(DISTINCT fd.page_url) FROM findings fd JOIN live l2 ON l2.id = fd.fix_id AND fd.run_id = l2.last_seen_run
                 WHERE l2.gkey = l.gkey) AS pages,
               MIN(l.example_url) AS example, (ARRAY_AGG(l.texts ORDER BY l.pages_affected DESC, l.id))[1] AS texts
          FROM live l GROUP BY l.gkey""", site_id, keys)
    for r in rows:
        d = out[r["gkey"]]
        d.update(urls=int(r["urls"] or 0), pages=int(r["pages"] or 0), example=r["example"] or "", texts=r["texts"] or {})
    lst = await pool.fetch(f"""
        SELECT gkey, subject, detail, pages, example FROM (
          SELECT {it.group_key_sql('f', mode)} AS gkey, f.subject, f.pages_affected AS pages, f.example_url AS example,
                 (SELECT fd.evidence->>'detail' FROM findings fd WHERE fd.fix_id = f.id AND fd.run_id = f.last_seen_run {it.FIRST_FINDING}) AS detail,
                 ROW_NUMBER() OVER (PARTITION BY {it.group_key_sql('f', mode)} ORDER BY f.pages_affected DESC, f.subject, f.id) AS rn
            FROM fixes f WHERE f.site_id = $1 AND {it.group_key_sql('f', mode)} = ANY($2::text[]) AND {it.OPEN} AND f.subject ~ '{it._ADDR}') x
         WHERE rn <= {it.LISTED} ORDER BY gkey, rn""", site_id, keys)
    for r in lst:
        out[r["gkey"]]["list"].append({"url": r["subject"], "detail": r["detail"] or "", "pages": r["pages"], "example": r["example"] or ""})
    return out


# ------------------------------------------------------------------ a site with two checks, closed and raised groups
@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    from qc6 import services
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("fu03"))
    site = FixtureSite()

    async def seed():
        p = await _pool(migrated)
        await p.execute("TRUNCATE workspaces CASCADE")
        ws = await services.create_workspace(p, "Ticket Co", "lead@tickets.test", "Tia")
        sid = await services.create_site(p, ws["workspace_id"], "Fixture", site.base, {"rate_rps": 40, "visitors": 0})
        r1 = await services.start_run(p, sid, "coverage", {"urls": site.urls(40)})
        await execute_run(p, r1)
        r2 = await services.start_run(p, sid, "coverage", {"urls": site.urls(20)})
        await execute_run(p, r2)
        s = dict(await p.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        await it.list_for_site(p, s, "all")                       # ticket numbers
        mode = await it.grouping(p, s)
        gk = it.group_key_sql("f", mode)
        groups = await p.fetch(f"""SELECT {gk} AS k, COUNT(*) AS n, BOOL_OR(f.subject ~ '{it._ADDR}') AS addr
                                     FROM fixes f WHERE f.site_id = $1 GROUP BY 1 ORDER BY 1""", sid)
        keys = [g["k"] for g in groups]
        plain = [g["k"] for g in groups if not g["addr"]]
        multi = [g["k"] for g in groups if g["n"] > 1 and g["k"] not in plain[:2]]
        assert len(keys) >= 4 and any(g["addr"] for g in groups) and len(plain) >= 2 and multi, groups
        # a group closed outright, a group partly closed (it shows its open fixes only), a group raised; the address
        # groups stay open, so their listed addresses are compared too
        await p.execute(f"UPDATE fixes f SET status = 'verified' WHERE f.site_id = $1 AND {gk} = $2", sid, plain[0])
        await p.execute(f"""UPDATE fixes SET status = 'wont_fix' WHERE id = (SELECT f.id FROM fixes f
                            WHERE f.site_id = $1 AND {gk} = $2 ORDER BY f.id LIMIT 1)""", sid, multi[0])
        await p.execute("UPDATE issue_tickets SET raised_ref = 'OPS-7', raised_at = now() WHERE site_id = $1 AND group_key = $2",
                        sid, plain[1])
        await p.close()
        return s, r1, r2, mode, keys
    s, r1, r2, mode, keys = asyncio.run(seed())
    yield migrated, s, r1, r2, mode, keys
    site.srv.shutdown()


def _j(x):
    return json.dumps(x, sort_keys=True, default=str)


def test_details_equal_mains_queries(env):
    dsn, site, r1, r2, mode, keys = env

    async def go():
        p = await _pool(dsn)
        try:
            assert _j(await it._details(p, site["id"], keys, mode)) == _j(await _old_details(p, site["id"], keys, mode))
            for rid in (r1, r2):
                new = await it._details_of_run(p, site["id"], rid, keys, mode)
                assert _j(new) == _j(await _old_details_of_run(p, site["id"], rid, keys, mode))
                assert any(d["pages"] for d in new.values())
            return await it._details(p, site["id"], keys, mode)
        finally:
            await p.close()
    d = asyncio.run(go())
    assert any(v["pages"] > 1 for v in d.values()) and any(v["list"] for v in d.values())


@pytest.mark.parametrize("view", ["all", "to_raise", "raised", "closed"])
def test_pages_of_the_list_are_the_list(env, view):
    dsn, site, r1, r2, mode, keys = env

    async def go():
        p = await _pool(dsn)
        try:
            full = await it.list_for_site(p, site, view, "", "http://x/")
            assert "total" not in full                               # the whole list: the answer as before
            n = len(full["tickets"])
            for size in (1, 2, 3, n + 5):
                got, off = [], 0
                while True:
                    page = await it.list_for_site(p, site, view, "", "http://x/", limit=size, offset=off)
                    assert page["total"] == n and page["limit"] == size and page["offset"] == off
                    assert page["counts"] == full["counts"] and len(page["tickets"]) <= size
                    got += page["tickets"]
                    off += size
                    if off >= n:
                        break
                assert _j(got) == _j(full["tickets"])                 # same tickets, same order, same text
            past = await it.list_for_site(p, site, view, "", "", run_id=r1)
            if past["tickets"]:
                page = await it.list_for_site(p, site, view, "", "", run_id=r1, limit=1, offset=len(past["tickets"]) - 1)
                assert _j(page["tickets"]) == _j(past["tickets"][-1:])
            return n
        finally:
            await p.close()
    n = asyncio.run(go())
    assert n >= (1 if view in ("all", "to_raise", "raised", "closed") else 0)


def test_page_works_out_only_its_own_details_and_one_ticket_is_that_ticket(env, monkeypatch):
    dsn, site, r1, r2, mode, keys = env
    asked = []
    real = it._details

    async def spy(pool, site_id, ks, mode="issue_type"):
        asked.append(len(ks))
        return await real(pool, site_id, ks, mode)

    async def go():
        p = await _pool(dsn)
        try:
            full = await it.list_for_site(p, site, "all", "", "http://x/")
            monkeypatch.setattr(it, "_details", spy)
            await it.list_for_site(p, site, "all", "", "http://x/", limit=2, offset=1)
            one = full["tickets"][-1]
            only = await it.list_for_site(p, site, "all", "", "http://x/", tid=one["id"])
            none = await it.list_for_site(p, site, "all", "", "http://x/", tid=-1)
            word = full["tickets"][0]["issue"].split()[0]
            searched_all = await it.list_for_site(p, site, "all", word, "http://x/")
            searched = await it.list_for_site(p, site, "all", word, "http://x/", limit=1, offset=0)
            return full, one, only, none, searched_all, searched
        finally:
            await p.close()
    full, one, only, none, searched_all, searched = asyncio.run(go())
    assert asked[0] == 2 and asked[1] == 1                     # the page's 2 tickets, then the one ticket
    assert asked[3] == asked[2] == len(full["tickets"])        # a search reads every ticket's text
    assert _j(only["tickets"]) == _j([one]) and none["tickets"] == []
    assert searched["total"] == len(searched_all["tickets"]) >= 1
    assert _j(searched["tickets"]) == _j(searched_all["tickets"][:1])


def test_api_pages_and_bounds(env):
    from fastapi.testclient import TestClient
    from qc6.api.app import app
    dsn, site, r1, r2, mode, keys = env
    sid = site["id"]
    with TestClient(app) as c:
        whole = c.get(f"/api/v2/sites/{sid}/internal-tickets?view=all")
        assert whole.status_code == 200 and "total" not in whole.json()
        n = len(whole.json()["tickets"])
        page = c.get(f"/api/v2/sites/{sid}/internal-tickets?view=all&limit=2&offset=1").json()
        assert page["total"] == n and [t["id"] for t in page["tickets"]] == [t["id"] for t in whole.json()["tickets"][1:3]]
        assert len(json.dumps(page)) < len(whole.content)
        for bad in ("limit=0", "limit=501", "offset=-1", "limit=x"):
            assert c.get(f"/api/v2/sites/{sid}/internal-tickets?view=all&{bad}").status_code == 422, bad
        t = whole.json()["tickets"][-1]
        att = c.get(f"/api/v2/sites/{sid}/internal-tickets/{t['id']}/attachment.xlsx")   # one ticket's own path
        assert att.status_code == 200 and t["attachment"] in att.headers.get("content-disposition", "")
