"""Command line (qc6.cli) and MCP server (qc6.mcp_server): start a check, run it here, status, problems, a page,
exports, a viewer who can't start checks, and the MCP protocol over a real stdio pipe."""
import asyncio
import json
import os
import subprocess
import sys

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from fixture_site import FixtureSite  # noqa: E402


@pytest.fixture(scope="module")
def env(migrated, tmp_path_factory):
    import asyncpg
    from qc6 import services
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("automation"))
    site = FixtureSite()

    async def setup():
        c = await asyncpg.connect(migrated)
        await c.execute("TRUNCATE workspaces CASCADE")
        await c.close()
        from qc6.db.pool import get_pool, close_pool
        pool = await get_pool(migrated)
        ws = (await services.create_workspace(pool, "Auto", "owner@example.com", "Owner"))["workspace_id"]
        await services.add_member(pool, ws, "viewer@example.com", "Viewer", "viewer")
        await close_pool()
    asyncio.run(setup())
    yield site, migrated
    site.srv.shutdown()


def cli(*argv):
    from qc6 import cli as C
    return asyncio.run(C.main(list(argv)))


def test_cli_end_to_end(env, capsys, tmp_path):
    site, dsn = env
    assert cli("sites") == 0 and "No sites yet." in capsys.readouterr().out
    assert cli("--as", "viewer@example.com", "check", "--url", site.base + "/product/1") == 2
    assert "can only view" in capsys.readouterr().err
    assert cli("--as", "nobody@example.com", "sites") == 2 and "No member" in capsys.readouterr().err

    async def fast():                  # a quick crawl of the fixture site
        from qc6.db.pool import get_pool, close_pool
        from qc6 import services
        pool = await get_pool(dsn)
        ws = await pool.fetchval("SELECT id FROM workspaces")
        await services.create_site(pool, ws, "Fixture", site.base, {"rate_rps": 40})
        await close_pool()
    asyncio.run(fast())

    code = cli("--json", "check", "--sitemap", site.base + "/sitemap.xml", "--run-here", "--speed", "site", "--fail-on", "critical")
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "completed" and out["pages"]["pages"] >= 80 and code in (0, 1)
    assert code == (1 if out["problems_found"]["critical"] else 0)
    rid = out["check"]
    assert sum(out["problems_found"].values()) > 0

    assert cli("status", str(rid)) == 0
    text = capsys.readouterr().out
    assert f"Check {rid} of 127.0.0.1: completed" in text and "pages:" in text

    assert cli("--json", "sites") == 0
    sites = json.loads(capsys.readouterr().out)
    assert sites[0]["primary_host"] == "127.0.0.1" and sites[0]["open_problems"] > 0 and sites[0]["last_check"]

    assert cli("--json", "problems", "127.0.0.1", "--limit", "3") == 0
    pr = json.loads(capsys.readouterr().out)
    assert pr["total"] >= len(pr["problems"]) and len(pr["problems"]) <= 3 and pr["problems"][0]["title"]
    sevs = ["critical", "high", "medium", "low"]
    assert [sevs.index(p["severity"]) for p in pr["problems"]] == sorted(sevs.index(p["severity"]) for p in pr["problems"])
    assert cli("problems", "no-such-site.example") == 2 and "No site" in capsys.readouterr().err

    assert cli("--json", "page", site.base + "/product/3") == 0
    pg = json.loads(capsys.readouterr().out)
    assert pg["status"] == 200 and "Cast iron pan 3" in pg["title"] and pg["check"] == rid and pg["problems"]
    assert cli("page", site.base + "/not-in-the-check") == 2

    for kind, ext in (("csv", "csv"), ("xlsx", "xlsx"), ("report", "zip")):
        assert cli("export", str(rid), "--as-file", kind, "--out", str(tmp_path)) == 0, kind
        path = capsys.readouterr().out.strip().removeprefix("Saved ")
        assert path.endswith("." + ext) and os.path.getsize(path) > 100
    named = tmp_path / "pages.csv"
    assert cli("export", str(rid), "--as-file", "csv", "--out", str(named)) == 0 and named.read_text(encoding="utf-8-sig").startswith("URL") or named.stat().st_size > 100
    capsys.readouterr()

    # addresses from a file, queued for a worker (not waited for)
    lst = tmp_path / "urls.txt"
    lst.write_text(f"# two pages\n{site.base}/article/1\n\n{site.base}/article/2\n")
    assert cli("--json", "check", "--urls-file", str(lst)) == 0
    q = json.loads(capsys.readouterr().out)
    assert q["pages"] == 2 and q["check"] > rid
    assert cli("--json", "status", str(q["check"])) == 0 and json.loads(capsys.readouterr().out)["status"] == "queued"
    assert cli("status", "999999") == 2


def test_mcp_server_over_stdio(env):
    site, dsn = env
    env_vars = {**os.environ, "QC6_DATABASE_URL": dsn, "QC6_AS": "owner@example.com"}
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_sites", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "list_problems",
                                                                         "arguments": {"site": "127.0.0.1", "limit": 2}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "page_info", "arguments": {"url": site.base + "/product/3"}}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "check_status", "arguments": {"check": 999999}}},
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "delete_everything", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 8, "method": "resources/list"},
            {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "start_check", "arguments": {"urls": [site.base + "/article/5"]}}},
            {"jsonrpc": "2.0", "id": 10, "method": "ping"}]
    stdin = "\n".join(json.dumps(m) for m in msgs) + "\nnot json\n"
    p = subprocess.run([sys.executable, "-m", "qc6.mcp_server"], input=stdin, capture_output=True, text=True, timeout=60,
                       env=env_vars, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    assert p.returncode == 0, p.stderr
    got = [json.loads(ln) for ln in p.stdout.splitlines()]
    by = {r["id"]: r for r in got}
    assert len(got) == 11 and by[None]["error"]["code"] == -32700          # 10 answers (no answer to the notification) + parse error
    assert by[1]["result"]["protocolVersion"] == "2025-06-18" and "tools" in by[1]["result"]["capabilities"]
    names = {t["name"] for t in by[2]["result"]["tools"]}
    assert names == {"list_sites", "start_check", "check_status", "list_problems", "page_info", "update_problem"}
    assert by[3]["result"]["isError"] is False and by[3]["result"]["structuredContent"]["items"][0]["primary_host"] == "127.0.0.1"
    assert len(by[4]["result"]["structuredContent"]["problems"]) == 2
    assert by[5]["result"]["structuredContent"]["status"] == 200
    assert by[6]["result"]["isError"] is True and "No check" in by[6]["result"]["content"][0]["text"]
    assert by[7]["error"]["code"] == -32602 and by[8]["error"]["code"] == -32601
    # the command-line test left a queued check for this site: one check per site at a time, said plainly
    assert by[9]["result"]["isError"] is True and "at a time" in by[9]["result"]["content"][0]["text"], by[9]
    assert not by[9]["result"]["content"][0]["text"].startswith("Check the arguments")
    assert by[10]["result"] == {}


def test_update_problem(env, capsys):
    """Move a problem along from the command line or MCP: status, owner, comment, ticket; never verified, never by a viewer."""
    from qc6 import automation as A
    from qc6.mcp_server import Server
    site, dsn = env

    async def go():
        from qc6.db.pool import close_pool, get_pool
        pool = await get_pool(dsn)
        try:
            owner = await A.member(pool, "owner@example.com")
            viewer = await A.member(pool, "viewer@example.com")
            fid = await pool.fetchval("SELECT id FROM fixes WHERE status = 'open' ORDER BY id LIMIT 1")
            srv = Server(pool, owner)
            ok = await srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "update_problem", "arguments": {
                "problem": fid, "status": "in_progress", "owner": "viewer@example.com", "comment": "Looking at it",
                "ticket_url": "https://tracker.example.com/T-1"}}})
            res = ok["result"]
            assert res["isError"] is False, res
            assert res["structuredContent"]["status"] == "in_progress" and res["structuredContent"]["owner"] == "viewer@example.com"
            kinds = [r["kind"] for r in await pool.fetch("SELECT kind FROM fix_events WHERE fix_id = $1 ORDER BY id", fid)]
            assert {"status", "assigned", "comment", "ticket"} <= set(kinds)
            assert await pool.fetchval("SELECT count(*) FROM audit_log WHERE action = 'fix.update' AND target = $1", f"fix:{fid}") == 1
            errs = []
            for who, args in ((owner, {"problem": fid, "status": "verified"}), (owner, {"problem": fid}),
                              (owner, {"problem": fid, "owner": "nobody@else.com"}), (owner, {"problem": 99999999, "status": "open"}),
                              (owner, {"problem": fid, "ticket_url": "javascript:alert(1)"}), (viewer, {"problem": fid, "status": "open"})):
                r = (await Server(pool, who).handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                                     "params": {"name": "update_problem", "arguments": args}}))["result"]
                assert r["isError"] is True, args
                errs.append(r["content"][0]["text"])
            assert "Only a check" in errs[0] and "Say what to change" in errs[1] and "No member" in errs[2]
            assert "No problem" in errs[3] and "https://" in errs[4] and "can only view" in errs[5]
            return fid
        finally:
            await close_pool()
    fid = asyncio.run(go())
    capsys.readouterr()
    assert cli("--as", "owner@example.com", "--json", "problem", str(fid), "--status", "wont_fix", "--owner", "nobody") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "wont_fix" and out["owner"] is None
    assert cli("--as", "viewer@example.com", "problem", str(fid), "--status", "open") == 2
