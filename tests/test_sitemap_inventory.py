"""Sitemap inventory (GET /api/v2/sites/{id}/sitemap-files, qc6.sitemap_inventory): one row per sitemap file a
whole-site check read, from the record the check saved. Real checks of a local test site, on PostgreSQL.

Covers: no check yet, a check under way, a check that didn't read the sitemaps, a missing record, a record from an
older version, and a full tree (nested index, a good file with repeats, 404, invalid XML, a redirect, a server that
keeps failing) with filters, search, paging, findings linked to their fixes, and no internal paths in the answer.
"""
import asyncio
import gzip
import json
import os

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from test_sitemap_audit import _index, _urlset  # noqa: E402
from test_sitemap_fix_verification import H, _execute, _go  # noqa: E402

NOT_HERE = (404, {"Content-Type": "text/html"}, "Not here")


@pytest.fixture()
def world(pg_pool, tmp_path, monkeypatch):
    from spider_site import SpiderSite
    from qc6.settings import settings
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    with SpiderSite(sitemap=True) as s:
        yield s, tmp_path

    async def tidy(pool):
        await pool.execute("UPDATE runs SET status = 'cancelled', finished_at = now() "
                           "WHERE status IN ('queued', 'running', 'pausing', 'paused', 'cancelling')")
    _go(pg_pool, tidy)


async def _site(pool, s, name):
    from qc6 import services
    ws = await services.create_workspace(pool, name, f"{name.lower()}@example.test", name)
    sid = await services.create_site(pool, ws["workspace_id"], name, s.base, {"rate_rps": 50})
    return ws, sid


def _tree(s):
    b = s.base
    s.pages.update({
        "/sitemap.xml": _index(b, ["/sm-pages.xml", "/sm-nested.xml", "/sm-gone.xml", "/sm-broken.xml", "/sm-old.xml",
                                   "/sm-busy.xml"]),
        "/sm-pages.xml": _urlset(b, dup=True),
        "/sm-nested.xml": _index(b, ["/sm-deep.xml"]),
        "/sm-deep.xml": _urlset(b),
        "/sm-gone.xml": NOT_HERE,
        "/sm-broken.xml": (200, {"Content-Type": "application/xml"}, "<urlset><url><loc>oops</url>"),
        "/sm-old.xml": (301, {"Location": f"{b}/sm-new.xml"}, ""),
        "/sm-new.xml": _urlset(b),
        "/sm-busy.xml": (503, {"Content-Type": "text/plain"}, "busy"),
    })


def test_the_inventory_of_a_whole_site_check(pg_pool, world):
    from fastapi.testclient import TestClient
    from qc6 import services
    from qc6.api.app import app
    s, data_dir = world
    _tree(s)
    ws, sid = _go(pg_pool, lambda pool: _site(pool, s, "InvTree"))
    hh = {**H, "X-QC-User": "invtree@example.test"}
    with TestClient(app) as c:
        j = c.get(f"/api/v2/sites/{sid}/sitemap-files", headers=hh).json()
        assert j["state"] == "none" and j["checks"] == [] and j["files"] == [] and j["run"] is None

        rid = _go(pg_pool, lambda pool: services.start_run(pool, sid, "coverage", {}))
        j = c.get(f"/api/v2/sites/{sid}/sitemap-files?run={rid}", headers=hh).json()
        assert j["state"] == "reading" and j["run"]["status"] == "queued"
        assert _go(pg_pool, lambda pool: _execute(pool, rid, "w-inv")) == "completed"

        r = c.get(f"/api/v2/sites/{sid}/sitemap-files", headers=hh)
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["state"] == "ok" and j["run"]["id"] == rid and [x["id"] for x in j["checks"]] == [rid]
        assert str(data_dir) not in r.text and "sitemap_files.json.gz" not in r.text and "_sitemap" not in r.text
        by = {f["url"].replace(s.base, ""): f for f in j["files"]}
        assert set(by) == {"/sitemap.xml", "/sm-pages.xml", "/sm-nested.xml", "/sm-deep.xml", "/sm-gone.xml",
                           "/sm-broken.xml", "/sm-old.xml", "/sm-busy.xml"}
        assert j["total"] == 8 and j["summary"]["complete"] == "PARTIAL" and j["summary"]["cut"] is False

        idx = by["/sitemap.xml"]
        assert idx["kind"] == "index" and idx["outcome"] == "ok" and idx["validation"] == "valid" and idx["urls"] == 6
        assert idx["http_status"] == 200 and idx["depth"] == 0 and idx["attempts"] == 1 and idx["response_time_ms"] >= 0
        assert by["/sm-deep.xml"]["depth"] == 2 and by["/sm-deep.xml"]["parent"].endswith("/sm-nested.xml")
        assert by["/sm-nested.xml"]["kind"] == "index"

        pages = by["/sm-pages.xml"]
        assert pages["kind"] == "urlset" and pages["urls"] == 3 and pages["duplicates"] >= 1 and pages["size_bytes"] > 0
        assert [x["rule"] for x in pages["findings"]] == ["SITEMAP_DUPLICATE_URLS"]

        gone = by["/sm-gone.xml"]
        assert gone["outcome"] == "not_found" and gone["validation"] == "not_found" and gone["http_status"] == 404
        assert gone["attempts"] == 1                                         # a 404 is never asked again
        [f] = gone["findings"]
        assert f["rule"] == "SITEMAP_UNAVAILABLE" and f["fix_id"] and f["fix_status"] == "open"

        assert by["/sm-broken.xml"]["validation"] == "invalid"
        assert [x["rule"] for x in by["/sm-broken.xml"]["findings"]] == ["SITEMAP_FORMAT_INVALID"]

        old = by["/sm-old.xml"]
        assert old["outcome"] == "ok" and old["redirects"] == 1 and old["final_url"] == s.base + "/sm-new.xml"

        busy = by["/sm-busy.xml"]
        assert busy["outcome"] == "server_error" and busy["validation"] == "unread" and busy["findings"] == []
        assert busy["attempts"] == 3 and [a["result"] for a in busy["attempt_log"]] == ["retried", "retried", "final"]

        # /sm-deep.xml and the redirected /sm-old.xml list pages /sm-pages.xml already listed: repeats across files
        assert [x["rule"] for x in by["/sm-deep.xml"]["findings"]] == ["SITEMAP_DUPLICATE_URLS"]
        assert [x["rule"] for x in old["findings"]] == ["SITEMAP_DUPLICATE_URLS"]
        assert j["counts"] == {"all": 8, "problems": 6, "ok": 5, "unread": 1}
        assert {f["url"] for f in c.get(f"/api/v2/sites/{sid}/sitemap-files?show=problems", headers=hh).json()["files"]} \
            == {s.base + p for p in ("/sm-pages.xml", "/sm-deep.xml", "/sm-old.xml", "/sm-gone.xml", "/sm-broken.xml",
                                     "/sm-busy.xml")}
        j2 = c.get(f"/api/v2/sites/{sid}/sitemap-files?show=unread", headers=hh).json()
        assert [f["url"] for f in j2["files"]] == [s.base + "/sm-busy.xml"]
        j3 = c.get(f"/api/v2/sites/{sid}/sitemap-files?q=DEEP", headers=hh).json()
        assert [f["url"] for f in j3["files"]] == [s.base + "/sm-deep.xml"] and j3["total"] == 1
        p1 = c.get(f"/api/v2/sites/{sid}/sitemap-files?limit=3", headers=hh).json()
        p2 = c.get(f"/api/v2/sites/{sid}/sitemap-files?limit=3&offset=3", headers=hh).json()
        assert len(p1["files"]) == 3 and len(p2["files"]) == 3 and p1["total"] == p2["total"] == 8
        assert not {f["url"] for f in p1["files"]} & {f["url"] for f in p2["files"]}

        assert c.get(f"/api/v2/sites/{sid}/sitemap-files?show=everything", headers=hh).status_code == 400
        assert c.get(f"/api/v2/sites/{sid}/sitemap-files?run=999999", headers=hh).status_code == 404

        # a record written before this version (no kind, time, redirects, attempts): rows still come, those are empty
        path = os.path.join(str(data_dir), "runs", str(rid), "sitemap_files.json.gz")
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            rec = json.load(fh)
        keep = ("url", "parent", "outcome", "http_status", "classification", "urls", "size_bytes", "duplicates",
                "format_issues", "error")
        rec["files"] = [{k: f[k] for k in keep} for f in rec["files"]]
        with gzip.open(path, "wt", encoding="utf-8") as fh:
            json.dump(rec, fh)
        j = c.get(f"/api/v2/sites/{sid}/sitemap-files", headers=hh).json()
        g = {f["url"].replace(s.base, ""): f for f in j["files"]}["/sm-gone.xml"]
        assert j["state"] == "ok" and g["kind"] is None and g["response_time_ms"] is None and g["attempts"] is None
        assert g["findings"][0]["rule"] == "SITEMAP_UNAVAILABLE"

        os.remove(path)                                                      # the record is gone: the summary stays
        j = c.get(f"/api/v2/sites/{sid}/sitemap-files", headers=hh).json()
        assert j["state"] == "no_record" and j["files"] == [] and j["summary"]["files"] == 8


def test_checks_that_did_not_read_the_sitemaps_and_other_sites(pg_pool, world):
    from fastapi.testclient import TestClient
    from qc6 import services
    from qc6.api.app import app
    s, _ = world
    ws, sid = _go(pg_pool, lambda pool: _site(pool, s, "InvNone"))
    ws2, sid2 = _go(pg_pool, lambda pool: _site(pool, s, "InvOther"))

    async def cancelled(pool):
        rid = await services.start_run(pool, sid, "coverage", {})
        await pool.execute("UPDATE runs SET status = 'cancelled', finished_at = now() WHERE id = $1", rid)
        return rid
    rid = _go(pg_pool, cancelled)
    hh = {**H, "X-QC-User": "invnone@example.test"}
    with TestClient(app) as c:
        j = c.get(f"/api/v2/sites/{sid}/sitemap-files?run={rid}", headers=hh).json()
        assert j["state"] == "not_read" and j["files"] == [] and j["run"]["status"] == "cancelled"
        assert c.get(f"/api/v2/sites/{sid}/sitemap-files", headers=hh).json()["state"] == "none"
        # another workspace's site, or this site asked for another site's check: not found
        assert c.get(f"/api/v2/sites/{sid2}/sitemap-files", headers=hh).status_code == 404
        hh2 = {**H, "X-QC-User": "invother@example.test"}
        assert c.get(f"/api/v2/sites/{sid2}/sitemap-files?run={rid}", headers=hh2).status_code == 404


def test_validation_labels():
    from qc6.sitemap_inventory import validation
    assert validation({"outcome": "ok"}) == "valid"
    assert validation({"outcome": "ok", "format_issues": ["x"]}) == "issues"
    for o in ("invalid", "too_large", "not_found"):
        assert validation({"outcome": o}) == o
    for o in ("blocked", "server_error", "unreachable", "rejected", "failed"):
        assert validation({"outcome": o}) == "unread"
