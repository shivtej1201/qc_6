"""Phase 3.1: report correctness (docs/implementation/PHASE_3_REPORTING_AUDIT.md, section 6).

One site, two checks. Check 1 crawls three product pages; every report of it is built and kept. Check 2 crawls six (the
same problems, on more pages) and one fix is then marked won't fix. Every report of check 1 is built again.

* Run isolation: the rebuilt reports of check 1 equal the first copies, cell by cell (finding D1: ticket figures
  used to be the site's current ones). The build-time cell is masked: it is meant to change.
* Reconciliation: the same figure agrees across the reports that show it (pages, links, broken links, score and its
  parts, problems by severity, tickets).
* D2 to D5: the score's formula label, HTTP status as a number, dates as date cells in one format, the domain of an IP
  host.
"""
import asyncio
import csv
import io
import os
from datetime import datetime

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import openpyxl  # noqa: E402
import pytest  # noqa: E402

from fixture_site import FixtureSite  # noqa: E402
from qc6 import export as ex  # noqa: E402
from qc6 import host_audit, internal_tickets, report, report_package, services, sheet_dates, smt_report  # noqa: E402
from qc6 import seo_report as SR  # noqa: E402
from qc6 import seo_report_render as RR  # noqa: E402
from qc6.domain import score as SC  # noqa: E402
from qc6.workers.runner import execute_run  # noqa: E402

TICKET_FIELDS = ("ticket_id", "group_key", "issue", "title", "text", "priority", "severity", "type", "urls", "pages",
                 "affected", "fixes", "state", "regressed", "raised_ref")
BUILD_TIME = {"Snapshot Timestamp (UTC)", "Report made", "Report made (UTC)"}      # when the file was made: always new
COMPARED = ("tickets", "ticket_counts", "management", "workbook", "one_sheet", "csv", "non_domain", "seo", "summary")


def _masked(row):
    row = tuple(row)
    return row[:1] + ("<build time>",) * (len(row) - 1) if row and row[0] in BUILD_TIME else row


def _cells(path):
    """Every sheet's values, by sheet name, in order (the build-time cell masked)."""
    wb = openpyxl.load_workbook(path, read_only=True)
    try:
        return {ws.title: [_masked(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}
    finally:
        wb.close()


async def _reports_of(pool, sid, rid, tmp):
    """Every per-check report of check rid, as plain values (cells of workbooks, rows of CSV, figures of the summary);
    "paths" keeps the files for the format checks (not compared)."""
    site = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
    run = dict(await pool.fetchrow("SELECT * FROM runs WHERE id = $1", rid))
    out, paths = {}, {}
    t = await internal_tickets.list_for_site(pool, site, "all", "", "", run_id=rid)
    out["tickets"] = [{k: x[k] for k in TICKET_FIELDS} for x in t["tickets"]]
    out["ticket_counts"] = t["counts"]
    paths["management"] = await smt_report.report_file(pool, site, rid)
    paths["workbook"] = await ex.workbook_file(pool, site, rid)
    paths["one_sheet"] = await ex.xlsx_file(pool, site, rid)
    out["csv"] = [_masked(r) for r in csv.reader(io.StringIO(
        b"".join([c async for c in ex.csv_stream(pool, site, rid)]).decode("utf-8-sig")))]
    paths["non_domain"] = os.path.join(tmp, f"nd-{rid}-{len(os.listdir(tmp))}.xlsx")
    templates = {r["url"]: r["name"] for r in await pool.fetch(
        "SELECT p.url, t.name FROM pages p LEFT JOIN templates t ON t.id = p.template_id WHERE p.run_id = $1", rid)}
    await asyncio.to_thread(host_audit.write_report, rid, site, templates, paths["non_domain"])
    paths["seo"] = os.path.join(tmp, f"seo-{rid}-{len(os.listdir(tmp))}.xlsx")
    summ = await SR.summary(pool, run, detail=True)
    await asyncio.to_thread(RR.write_xlsx, paths["seo"], site, summ, SR.db_path(rid))
    for k, p in paths.items():
        out[k] = _cells(p)
    g = await report.gather(pool, site, rid)
    out["summary"] = {"snapshot": {k: v for k, v in (g["snapshot"] or {}).items() if k != "created_at"},
                      "backlog": g["insights"].get("backlog"),
                      "fixes": [(f["id"], f["severity"], f["title"], f["status"], f.get("counts")) for f in g["fixes"]]}
    out["paths"] = paths
    return out


@pytest.fixture(scope="module")
def checks(migrated, tmp_path_factory):
    from qc6.settings import settings
    settings.data_dir = str(tmp_path_factory.mktemp("iso"))
    tmp = str(tmp_path_factory.mktemp("iso-out"))
    site = FixtureSite()
    import asyncpg
    from qc6.db.pool import _init

    async def go():
        pool = await asyncpg.create_pool(migrated, min_size=1, max_size=4, init=_init)
        ws = await services.create_workspace(pool, "Iso Co", "i@iso.test", "Isha")
        sid = await services.create_site(pool, ws["workspace_id"], "Iso", site.base, {"rate_rps": 40})

        async def check(n):
            rid = await services.start_run(pool, sid, "coverage", {"urls": [f"{site.base}/product/{i}" for i in range(n)],
                                                                   "images": False})
            await execute_run(pool, rid)
            return rid
        r1 = await check(3)
        before = await _reports_of(pool, sid, r1, tmp)
        r2 = await check(6)
        fid = await pool.fetchval("SELECT f.id FROM fixes f JOIN findings fd ON fd.fix_id = f.id AND fd.run_id = $1 "
                                  "WHERE f.site_id = $2 ORDER BY f.id LIMIT 1", r1, sid)
        await pool.execute("UPDATE fixes SET status = 'wont_fix' WHERE id = $1", fid)
        # a later check rewrites each fix's texts, and a text can name an example the later check found ("e.g.
        # .../img/0.png" where check 1 found img/1.png): check 1's reports must keep its own (fix_counts.texts, 035).
        # Made explicit here, since which example a check finds first can differ between machines.
        await pool.execute("""UPDATE fixes SET texts = texts || jsonb_build_object('why', 'rewritten by a later check',
                                                                             'fix', 'rewritten fix', 'verify', 'rewritten')
                              WHERE site_id = $1""", sid)
        after = await _reports_of(pool, sid, r1, tmp)
        s = dict(await pool.fetchrow("SELECT * FROM sites WHERE id = $1", sid))
        latest = await internal_tickets.list_for_site(pool, s, "all", "", "", run_id=r2)
        snap = dict(await pool.fetchrow("SELECT score, dimensions, formula FROM score_snapshots WHERE run_id = $1", r1))
        titles = {r["fix_id"]: (r["title"], r["pages_counted"]) for r in await pool.fetch(
            "SELECT fix_id, title, pages_counted FROM fix_counts WHERE run_id = $1", r1)}
        pkg = await report_package.build_for_run(pool, r1, s)
        # a check recorded before migration 033 has no stored wording: its reports show the fix's title, as before
        await pool.execute("UPDATE fix_counts SET title = NULL WHERE run_id = $1", r1)
        legacy = (await ex.problem_rows(pool, r1))
        current = {r["id"]: r["title"] for r in await pool.fetch("SELECT id, title FROM fixes WHERE site_id = $1", sid)}
        await pool.close()
        return {"before": before, "after": after, "latest": latest, "r1": r1, "r2": r2, "snap": snap, "titles": titles,
                "pkg": pkg, "legacy": legacy, "current": current}
    try:
        yield asyncio.run(go())
    finally:
        site.close()


def _diff(a, b, at=""):
    """Where two report values differ (first 20), as readable paths: sheet, row, column."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = [f"{at}/{k}: only in one" for k in sorted(set(a) ^ set(b), key=str)]
        for k in a:
            if k in b:
                out += _diff(a[k], b[k], f"{at}/{k}")
        return out[:20]
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        out = [f"{at}: {len(a)} vs {len(b)} rows"] if len(a) != len(b) else []
        for i, (x, y) in enumerate(zip(a, b)):
            out += _diff(x, y, f"{at}[{i}]")
        return out[:20]
    return [] if a == b else [f"{at}: {a!r} -> {b!r}"]


def _kv(rows, label, col=1):
    """The value next to a label in a two-column block (the first row whose first cell is the label)."""
    for r in rows:
        if r and r[0] == label:
            return r[col]
    raise AssertionError(f"no row labelled {label!r}")


# ------------------------------------------------------------------ run isolation (D1)
def test_second_check_changes_the_site_figures(checks):
    """The scenario is real: check 2 counts more pages than check 1, so a report reading current figures would differ."""
    p1 = {t["ticket_id"]: t["pages"] for t in checks["before"]["tickets"]}
    p2 = {t["ticket_id"]: t["pages"] for t in checks["latest"]["tickets"]}
    assert p1 and any(p2.get(k, 0) > v for k, v in p1.items())


def _without_status_now(rows):
    """The problem rows with the Status now column blanked: it is the fix's status today by design (owner decision,
    Phase 3.1), labelled so, and the only column of a past check's report that is meant to change."""
    out, col = [], None
    for r in rows:
        r = tuple(r)
        if "Status now" in r:
            col = r.index("Status now")
        elif col is not None and not any(v not in (None, "") for v in r):
            col = None                                            # a blank row ends the table
        elif col is not None and len(r) > col:
            r = r[:col] + ("<live>",) + r[col + 1:]
        out.append(r)
    return out


def _comparable(name, v):
    if name == "csv":
        return _without_status_now(v)
    if name in ("workbook", "one_sheet", "management"):        # management: its Problem History sheet (problem history)
        return {k: _without_status_now(rows) for k, rows in v.items()}
    return v


@pytest.mark.parametrize("name", COMPARED)
def test_past_check_report_unchanged(checks, name):
    d = _diff(_comparable(name, checks["before"][name]), _comparable(name, checks["after"][name]))
    assert not d, "\n".join(d)


def test_status_now_is_live(checks):
    """The one intended change: the fix marked won't fix after check 2 reads so in check 1's report, under Status now."""
    rows = checks["after"]["workbook"]["QC Problems"]
    col = rows[0].index("Status now")
    assert "wont fix" in [r[col] for r in rows[1:]]
    assert "wont fix" not in [r[col] for r in checks["before"]["workbook"]["QC Problems"][1:]]


def test_past_check_tickets_are_that_checks(checks):
    """Every ticket of a check was found in it, so none is closed, even after a fix of it is marked won't fix."""
    b, a = checks["before"], checks["after"]
    assert all(x["state"] != "closed" for x in b["tickets"] + a["tickets"])
    assert a["ticket_counts"]["closed"] == 0 and a["ticket_counts"]["all"] == len(a["tickets"])


# ------------------------------------------------------------------ reconciliation
def test_totals_agree_across_reports(checks):
    b = checks["before"]
    dash = b["management"]["Dashboard"]
    i = next(i for i, r in enumerate(dash) if "PAGES CHECKED" in r)
    kpi = dict(zip(dash[i], dash[i + 1]))                     # the KPI tiles: labels in one row, numbers below
    wsum, exe = b["workbook"]["Summary"], b["workbook"]["Executive Summary"]
    one, seo = b["one_sheet"]["QC report"], b["seo"]["Summary"]
    pages = kpi["PAGES CHECKED"]
    assert pages == 3
    assert pages == _kv(wsum, "Pages checked") == _kv(exe, "Source pages processed") == _kv(one, "Pages checked") \
        == _kv(seo, "Pages")
    assert kpi["UNIQUE LINKS"] == _kv(wsum, "Unique links checked") == _kv(exe, "Unique HTTP destinations validated")
    assert kpi["BROKEN LINKS"] == _kv(wsum, "Broken links (4xx, 5xx, no answer)  -> sheet Broken Links")
    assert _kv(one, "Links found") == _kv(exe, "URL occurrences discovered") == _kv(exe, "URL relationships persisted (source -> destination)")


def test_score_agrees_and_recomputes(checks):
    """The score is the same in every report and equals the approved weights times its parts (formula unchanged)."""
    b, snap = checks["before"], checks["snap"]
    assert SC.WEIGHTS == {"technical": 0.35, "links": 0.25, "content": 0.20, "performance": 0.10, "security": 0.10}
    one = b["one_sheet"]["QC report"]
    s = snap["score"]
    assert round(s, 1) == _kv(one, f"Health score ({snap['formula']})") == _kv(b["workbook"]["Executive Summary"], "Health score (0-100)") \
        == _kv(b["seo"]["Summary"], "Health score of the check")
    parts = {k: _kv(one, k.title()) for k in SC.WEIGHTS}     # the score's parts, listed under it
    assert parts == {k: v for k, v in snap["dimensions"].items()}
    assert round(sum(parts[k] * w for k, w in SC.WEIGHTS.items()), 1) == round(s, 1)


def test_problems_agree_across_reports(checks):
    b = checks["before"]
    one, exe = b["one_sheet"]["QC report"], b["workbook"]["Executive Summary"]
    probs = b["workbook"]["QC Problems"][1:]
    total = 0
    for sev in ("Critical", "High", "Medium", "Low"):
        n, what = _kv(one, f"{sev} problems"), _kv(one, f"{sev} problems", 2)
        rows = [r for r in probs if r[1] == sev]
        assert n == len(rows)
        pages = sum(r[3] for r in rows)
        assert what in (f"{pages:,} pages counted for the score", "on 0 pages")
        assert _kv(exe, f"{sev} problems (pages affected)").startswith(f"{n} (")
        total += n
    assert total == _kv(one, "New problems in this check") == len(probs)


def test_tickets_agree_across_reports(checks):
    b = checks["before"]
    ids = [t["ticket_id"] for t in b["tickets"]]
    assert ids == [r[0] for r in b["management"]["Tickets"][1:]] == [r[0] for r in b["workbook"]["Tickets"][1:]]
    assert [t["affected"] for t in b["tickets"]] == [r[3] for r in b["workbook"]["Tickets"][1:]]


# ------------------------------------------------------------------ D2 to D5
def test_d2_formula_label_is_the_checks(checks):
    labels = [r[0] for r in checks["before"]["one_sheet"]["QC report"] if r]
    assert f"Health score ({checks['snap']['formula']})" in labels and checks["snap"]["formula"] == SC.FORMULA
    assert not any(isinstance(x, str) and "qcv6-health-1.0" in x for x in labels)


def test_d3_http_status_is_a_number(checks):
    rows = checks["before"]["workbook"]["QC Problem Pages"]
    col = rows[0].index("HTTP status") if "HTTP status" in rows[0] else 1
    vals = [r[col] for r in rows[1:]]
    assert vals and all(isinstance(v, int) or v == "no answer" for v in vals)
    one = checks["before"]["one_sheet"]["QC report"]          # the same column in the one-sheet export: numbers too
    h = next(i for i, r in enumerate(one) if tuple(r[:len(ex.DETAIL_HEADER)]) == tuple(ex.DETAIL_HEADER))
    assert [r[1] for r in one[h + 1:] if r and r[0]] == vals


def _date_cells(path):
    """(sheet, value, number format) of every date cell, and the count of text cells that look like a date."""
    wb = openpyxl.load_workbook(path)
    dates, texts = [], 0
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, datetime):
                    dates.append((ws.title, c.value, c.number_format))
                elif isinstance(c.value, str) and sheet_dates.to_excel(c.value) is not None:
                    texts += 1
    return dates, texts


@pytest.mark.parametrize("name", ["workbook", "one_sheet", "seo"])
def test_d4_dates_are_date_cells_in_one_format(checks, name):
    dates, texts = _date_cells(checks["before"]["paths"][name])
    assert dates, "the report shows when the check ran"
    assert texts == 0, "no date written as text"
    assert {f for _, _, f in dates} == {sheet_dates.DATE_FORMAT}
    assert all(d.tzinfo is None and d.year >= 2020 for _, d, _ in dates)


def test_d4_csv_dates_stay_text(checks):
    one = checks["before"]["csv"]
    started = _kv(one, "Started")
    assert isinstance(started, str) and datetime.strptime(started, "%d %b %Y %H:%M")


@pytest.mark.parametrize("host,domain", [("127.0.0.1", "127.0.0.1"), ("127.0.0.1:8000", "127.0.0.1"), ("[::1]:8000", "::1"),
                                         ("www.example.com", "example.com"), ("shop.example.co.uk", "example.co.uk"),
                                         ("Example.COM:8080", "example.com"), ("localhost", "localhost")])
def test_d5_registrable_domain(host, domain):
    assert host_audit.registrable(host) == domain


def test_d5_ip_site_primary_domain_in_report(checks):
    rows = checks["before"]["non_domain"]["Summary"]
    vals = [v for r in rows for v in r if v is not None]
    assert "0.1" not in vals and "127.0.0.1" in vals
    p = host_audit.Policy("127.0.0.1:8000")
    assert (p.domain, p.classify("127.0.0.1"), p.classify("10.0.0.1"), p.classify("[::1]:9")) == \
        ("127.0.0.1", "Primary", "Dev / staging", "Dev / staging")


def test_sheet_dates_parsing():
    assert sheet_dates.to_excel("2026-12-22T15:59:28.007696Z") == datetime(2026, 12, 22, 15, 59, 28, 7696)
    assert sheet_dates.to_excel("2026-12-22T21:29:28+05:30") == datetime(2026, 12, 22, 15, 59, 28)
    assert sheet_dates.to_excel("2026-12-22 15:59") == datetime(2026, 12, 22, 15, 59)
    for v in ("200", "http://x/2026-12-22T15:59", "2026-12-22", "not a date", "2026-13-40T99:99", None, 5):
        assert sheet_dates.to_excel(v) is None


# ------------------------------------------------------------------ each check's own wording (migration 033), Status now
def test_each_check_stores_its_own_title(checks):
    t = checks["titles"]
    assert t and all(title for title, _ in t.values())
    assert any(title.startswith("3 ") for title, _ in t.values())                     # check 1's count, in its words
    for title, n in t.values():                       # a title that starts with a count states that check's count
        first = title.split(" ")[0].replace(",", "")
        if first.isdigit():
            assert int(first) == n, (title, n)
    assert any(checks["current"][f].startswith("6 ") for f in t)                       # the fix row now says check 2's


def test_past_check_problem_rows_use_that_checks_title(checks):
    rows = checks["after"]["workbook"]["QC Problems"]
    i = rows[0].index("What's wrong")
    assert all(not str(r[i]).startswith("6 ") for r in rows[1:])
    assert rows[0][rows[0].index("Status now")] == "Status now" and "Status" not in rows[0]


def test_check_without_stored_title_falls_back_to_fix_title(checks):
    """Checks recorded before migration 033 (title NULL) keep showing fixes.title, the behaviour before Phase 3.1."""
    H = ex.PROBLEM_HEADER
    for r in checks["legacy"]:
        assert r[H.index("What's wrong")] == checks["current"][r[0]]


# ------------------------------------------------------------------ never a silently empty file or sheet
def test_package_has_no_silently_empty_sheet(checks, tmp_path):
    import zipfile
    with zipfile.ZipFile(checks["pkg"]["path"]) as z:
        names = [n for n in z.namelist() if n.endswith(".xlsx")]
        assert any(n.endswith("Image_Audit.xlsx") for n in names)                     # kept (owner decision)
        for n in names:
            p = tmp_path / os.path.basename(n)
            p.write_bytes(z.read(n))
            for title, rows in _cells(str(p)).items():
                assert len(rows) >= 2, f"{n} / {title} has a header and nothing under it"
            if n.endswith("Image_Audit.xlsx"):
                assert _cells(str(p))["Unique images"][1][0] == "Images were not checked in this check."
