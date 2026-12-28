"""E2E D-08: "Check this fix now" checks every page the fix is on, not only the pages a later spot check happened to
look at. A spot check doesn't move a fix's last_seen_run (the pages it is judged on), but the recheck took its pages
from the newest check with a finding: after a 1-page spot check of a 3-page fix, every recheck checked that one page,
which can never verify a fix last seen on 3 pages, so the fix stayed open after the team had repaired every page.
Real crawls of a local site, real database."""
import asyncio
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import fix_tools, services  # noqa: E402

REPAIRED: set = set()


class _Site(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/robots.txt":
            body, ct = b"User-agent: *\nAllow: /\n", "text/plain"
        else:
            desc = "<meta name='description' content='A page with a proper description of what is on it.'>" \
                if self.path in REPAIRED else ""
            body = (f"<html><head><title>Page {self.path}</title>{desc}</head><body><h1>Page {self.path}</h1>"
                    + "<p>" + "words " * 150 + "</p></body></html>").encode()
            ct = "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def site(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("recheck"))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_recheck_covers_every_page_of_the_fix(site, migrated):
    import asyncpg
    from qc6.db.pool import _init
    from qc6.workers.runner import execute_run
    pages = [f"{site}/p/{i}" for i in range(3)]

    async def go():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        await pool.execute("TRUNCATE workspaces CASCADE")
        ws = await services.create_workspace(pool, "Recheck Co", "lead@recheck.test", "Lead")
        sid = await services.create_site(pool, ws["workspace_id"], "Recheck", site, {"rate_rps": 40})
        await execute_run(pool, await services.start_run(pool, sid, "coverage", {"urls": pages, "images": False}))
        fix = dict(await pool.fetchrow("SELECT * FROM fixes WHERE site_id = $1 AND title ILIKE '%description%' "
                                       "AND status = 'open'", sid))
        on = sorted(await fix_tools.fix_pages(pool, fix["id"]))
        # a spot check of one page, unrelated to the fix (pasted by hand): it sees the fix there too
        spot = await services.start_run(pool, sid, "coverage", {"urls": pages[:1], "images": False,
                                                               "spot": {"count": 1, "label": "1 page", "source": "paste"}})
        await execute_run(pool, spot)
        after_spot = sorted(await fix_tools.fix_pages(pool, fix["id"]))
        REPAIRED.add("/p/0")                                   # one page repaired: a check can't verify the fix
        r1 = await fix_tools.recheck(pool, fix, ws["member_id"])
        await execute_run(pool, r1["run_id"])
        s1 = await pool.fetchval("SELECT status FROM fixes WHERE id = $1", fix["id"])
        REPAIRED.update({"/p/1", "/p/2"})                      # every page repaired: the check verifies it
        r2 = await fix_tools.recheck(pool, fix, ws["member_id"])
        await execute_run(pool, r2["run_id"])
        s2 = await pool.fetchval("SELECT status FROM fixes WHERE id = $1", fix["id"])
        await pool.close()
        return on, after_spot, (r1["pages"], s1), (r2["pages"], s2)

    on, after_spot, one, every = asyncio.run(go())
    assert on == sorted(pages)
    assert after_spot == sorted(pages), "a spot check of one page narrowed the pages the fix is checked on"
    assert one == (3, "open"), "verified with two of its three pages still affected"
    assert every == (3, "verified"), "every page repaired, but the check didn't verify the fix"
    REPAIRED.clear()
