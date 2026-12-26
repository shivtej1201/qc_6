"""PERF-FU-02: the end-of-crawl second check of network failures.

* Schedule: each host gets at most the crawl's own minimum in-flight limit for it (the site: source_concurrency; another
  host: per_host_concurrency), and RECHECK_CONCURRENCY over all hosts. Before, it was 8 at a time over all hosts, so
  URLs that never answer queued behind each other (51 dead URLs: 1,076 s, the process idle). Every URL is still
  checked once, with the same long timeouts, and every request still goes through the engine's pace / host budget.
* Classification: a URL that fails again stays a network failure ("confirmed on a second check"), never a permanent
  one; one that answers gets its real status and keeps its first answer in the remark.
* Restart: the URLs that failed for a network reason before a restart, and had not had their second check, are listed
  again from the crawl file (before, the list was only in memory); a URL already checked twice is not checked again.
"""
import asyncio
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine"))
from qcv5.crawler import on_page_audit_engine as eng  # noqa: E402

_real_sleep = asyncio.sleep


async def _no_sleep(_s, *a, **k):
    await _real_sleep(0)


def _res(bucket, status, remark):
    return {"terminal_state": "done", "initial_http_status": status, "http_status": status, "final_url": "",
            "redirect_count": 0, "redirect_chain": [], "response_time_ms": 5, "content_type": "text/html",
            "status_bucket": bucket, "status_classification": bucket, "remark": remark,
            "error_type": "" if status else bucket, "error_message": "", "robots_status": "", "waf_status": ""}


def _engine(**kw):
    e = object.__new__(eng.OnPageAuditEngine)
    e.job_id, e.metrics, e._stop_requested = "j", {}, False
    e._rechecking, e._recheck_items, e._dest_state, e._img_state = False, [], {}, {}
    e.connect_timeout, e.read_timeout = 5.0, 15.0
    e.primary_domain, e.primary_hosts, e.host_budgets = "site.test", {"site.test"}, {}
    e.source_concurrency, e.per_host_concurrency = kw.get("site", 20), kw.get("other", 6)
    return e


def _run_recheck(e, monkeypatch, fetch):
    monkeypatch.setattr(eng.asyncio, "sleep", _no_sleep)
    e.fetch_url_manual_redirects = fetch

    async def go():
        e._write_q = asyncio.Queue()
        await e._recheck_transient(None)
        out = {}
        while not e._write_q.empty():
            kind, rec = e._write_q.get_nowait()
            out[(kind, rec["normalized_url"])] = rec
        return out
    return asyncio.run(go())


def test_schedule_respects_per_host_and_overall_limits_and_checks_each_url_once(monkeypatch):
    monkeypatch.setattr(eng, "RECHECK_CONCURRENCY", 32)
    monkeypatch.setattr(eng, "RECHECK_PER_HOST", 0)
    e = _engine(site=20, other=6)
    urls = [f"https://site.test/p/{i}" for i in range(60)]
    urls += [f"https://cdn{h}.test/x/{i}" for h in range(4) for i in range(15)]
    for u in urls:
        e._note_recheck("dest", u, e._dest_record(u, "internal", _res("Timeout", None, "Response timeout")))
    now, peak, calls = {}, {}, []

    async def fetch(client, url, need_body=False, kind="", timeout=None, **kw):
        host = url.split("/")[2]
        now[host] = now.get(host, 0) + 1
        now["*"] = now.get("*", 0) + 1
        peak[host] = max(peak.get(host, 0), now[host])
        peak["*"] = max(peak.get("*", 0), now["*"])
        calls.append((url, kind, timeout.read, timeout.connect))
        for _ in range(5):                            # hold the slot over several loop turns, as a timeout would
            await _real_sleep(0)
        now[host] -= 1
        now["*"] -= 1
        return _res("Timeout", None, "Response timeout")

    out = _run_recheck(e, monkeypatch, fetch)
    assert sorted(u for u, *_ in calls) == sorted(urls)                       # each URL once
    assert all(k == "recheck" and r >= 45 and c >= 15 for _, k, r, c in calls)  # the same calm, long timeouts
    assert peak["site.test"] <= 20                                             # the site: source_concurrency
    assert all(peak[f"cdn{h}.test"] <= 6 for h in range(4))                    # other hosts: per_host_concurrency
    assert peak["*"] == 32                                                     # overall cap (was 8)
    assert len(out) == len(urls) and e.metrics["recheck_confirmed"] == len(urls)
    assert e.metrics["recheck_hosts"] == 5 and e._rechecking is False and e._recheck_items == []


def test_site_alone_uses_its_crawl_floor(monkeypatch):
    """51 URLs of the site that never answer (the 50K benchmark's case): 20 at a time (source_concurrency), not 8."""
    monkeypatch.setattr(eng, "RECHECK_CONCURRENCY", 32)
    monkeypatch.setattr(eng, "RECHECK_PER_HOST", 0)
    e = _engine(site=20)
    for i in range(51):
        u = f"https://site.test/p/{i}"
        e._note_recheck("dest", u, e._dest_record(u, "internal", _res("Timeout", None, "Response timeout")))
    now, peak, n = [0], [0], [0]

    async def fetch(client, url, need_body=False, kind="", timeout=None, **kw):
        now[0] += 1
        n[0] += 1
        peak[0] = max(peak[0], now[0])
        for _ in range(5):
            await _real_sleep(0)
        now[0] -= 1
        return _res("Timeout", None, "Response timeout")
    _run_recheck(e, monkeypatch, fetch)
    assert peak[0] == 20 and n[0] == 51


def test_old_schedule_is_one_setting_away(monkeypatch):
    monkeypatch.setattr(eng, "RECHECK_CONCURRENCY", 8)               # QC6_RECHECK_CONCURRENCY=8
    monkeypatch.setattr(eng, "RECHECK_PER_HOST", 8)                  # QC6_RECHECK_PER_HOST=8
    e = _engine(site=20)
    for i in range(30):
        u = f"https://site.test/p/{i}"
        e._note_recheck("dest", u, e._dest_record(u, "internal", _res("Timeout", None, "Response timeout")))
    now, peak = [0], [0]

    async def fetch(client, url, need_body=False, kind="", timeout=None, **kw):
        now[0] += 1
        peak[0] = max(peak[0], now[0])
        for _ in range(5):
            await _real_sleep(0)
        now[0] -= 1
        return _res("Timeout", None, "Response timeout")
    _run_recheck(e, monkeypatch, fetch)
    assert peak[0] == 8


def test_hosts_take_turns(monkeypatch):
    """One host with many dead URLs does not keep the others waiting: the order alternates hosts."""
    monkeypatch.setattr(eng, "RECHECK_CONCURRENCY", 1)
    monkeypatch.setattr(eng, "RECHECK_PER_HOST", 0)
    e = _engine()
    for i in range(5):
        u = f"https://site.test/p/{i}"
        e._note_recheck("dest", u, e._dest_record(u, "internal", _res("Timeout", None, "t")))
    u = "https://other.test/x"
    e._note_recheck("dest", u, e._dest_record(u, "external", _res("Timeout", None, "t")))
    seen = []

    async def fetch(client, url, need_body=False, kind="", timeout=None, **kw):
        seen.append(url.split("/")[2])
        return _res("Timeout", None, "t")
    _run_recheck(e, monkeypatch, fetch)
    assert seen[:2] == ["site.test", "other.test"]


def test_still_failing_stays_temporary_and_recovered_keeps_its_first_answer(monkeypatch):
    e = _engine()
    first = {"https://site.test/slow": _res("Timeout", None, "Response timeout (15 s)"),
             "https://site.test/busy": _res("5xx", 503, "503 Service Unavailable"),
             "https://cdn.test/img.png": _res("SSL", None, "SSL handshake failed")}
    for u, r in first.items():
        if u.endswith(".png"):
            e._note_recheck("image", u, e._image_record(u, "HTTPS_IMAGE", "EXTERNAL_IMAGE", r))
        else:
            e._note_recheck("dest", u, e._dest_record(u, "internal", r))
    again = {"https://site.test/slow": _res("Timeout", None, "Response timeout (45 s)"),
             "https://site.test/busy": _res("2xx", 200, "OK"),
             "https://cdn.test/img.png": _res("SSL", None, "SSL handshake failed")}

    async def fetch(client, url, need_body=False, kind="", timeout=None, **kw):
        return again[url]
    out = _run_recheck(e, monkeypatch, fetch)
    slow, busy, img = out[("dest", "https://site.test/slow")], out[("dest", "https://site.test/busy")], \
        out[("image", "https://cdn.test/img.png")]
    assert slow["status_bucket"] == "Timeout" and "confirmed on a second check" in slow["remark"]
    assert img["status_bucket"] == "SSL" and "confirmed on a second check" in img["remark"]
    assert img["image_type"] == "HTTPS_IMAGE" and img["internal_external"] == "EXTERNAL_IMAGE"
    assert busy["http_status"] == 200 and "worked on a second check; first try: 503 Service Unavailable" in busy["remark"]
    assert e.metrics["recheck_confirmed"] == 2 and e.metrics["recheck_recovered"] == 1


def _crawl_file(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "coverage.db"))
    eng.OnPageAuditEngine._ensure_schema(None, conn)
    rows = [  # url, scope, state, bucket, status, remark
        ("https://site.test/blip", "internal", "BROKEN", "DNS/Network", None, "DNS temporary failure"),
        ("https://site.test/slow", "internal", "BROKEN", "Timeout", None, "Response timeout"),
        ("https://site.test/busy", "internal", "BROKEN", "5xx", 503, "503 Service Unavailable"),
        ("https://site.test/done1", "internal", "BROKEN", "Timeout", None, "Response timeout (confirmed on a second check)"),
        ("https://site.test/done2", "internal", "OK", "2xx", 200, "OK (worked on a second check; first try: timeout)"),
        ("https://site.test/ok", "internal", "OK", "2xx", 200, "OK"),
        ("https://site.test/gone", "internal", "BROKEN", "4xx", 404, "404 Not Found"),
        ("https://site.test/pending", "internal", "PENDING", "PENDING", None, "Pending Validation"),
        ("https://other.test/x", "external", "BROKEN", "SSL", None, "SSL handshake failed"),
    ]
    conn.executemany("INSERT INTO on_page_validation_cache (job_id, normalized_url, url_scope, validation_state, "
                     "status_bucket, http_status, remark) VALUES ('j', ?, ?, ?, ?, ?, ?)", rows)
    conn.execute("INSERT INTO on_page_validation_cache (job_id, normalized_url, url_scope, validation_state, status_bucket, "
                 "remark) VALUES ('other-job', 'https://site.test/blip2', 'internal', 'BROKEN', 'Timeout', 'x')")
    conn.executemany("INSERT INTO on_page_image_validation_cache (job_id, normalized_url, image_type, internal_external, "
                     "validation_state, status_bucket, http_status, remark) VALUES ('j', ?, ?, ?, ?, ?, ?, ?)", [
                         ("https://cdn.test/a.png", "HTTPS_IMAGE", "EXTERNAL_IMAGE", "BROKEN", "Timeout", None, "Response timeout"),
                         ("https://cdn.test/b.png", "HTTPS_IMAGE", "EXTERNAL_IMAGE", "OK", "2xx", 200, "OK")])
    conn.commit()
    return conn


def test_restart_lists_unchecked_network_failures_again(tmp_path, monkeypatch):
    e = _engine()
    e.conn = _crawl_file(tmp_path)
    e._reload_recheck_items()
    got = {(k, u): r for k, u, r in e._recheck_items}
    assert sorted(got) == [("dest", "https://other.test/x"), ("dest", "https://site.test/blip"),
                           ("dest", "https://site.test/busy"), ("dest", "https://site.test/slow"),
                           ("image", "https://cdn.test/a.png")]
    assert got[("dest", "https://other.test/x")]["url_scope"] == "external"
    assert got[("image", "https://cdn.test/a.png")]["image_type"] == "HTTPS_IMAGE"

    async def fetch(client, url, need_body=False, kind="", timeout=None, **kw):        # the second check, after the restart
        return _res("2xx", 200, "OK") if "blip" in url else _res("Timeout", None, "Response timeout")
    out = _run_recheck(e, monkeypatch, fetch)
    assert len(out) == 5
    assert "worked on a second check; first try: DNS temporary failure" in out[("dest", "https://site.test/blip")]["remark"]
    assert out[("dest", "https://other.test/x")]["url_scope"] == "external"
    # what the second check wrote is marked, so a further restart does not check these again
    for (kind, u), rec in out.items():
        table = "on_page_validation_cache" if kind == "dest" else "on_page_image_validation_cache"
        e.conn.execute(f"UPDATE {table} SET remark = ?, status_bucket = ? WHERE job_id = 'j' AND normalized_url = ?",
                       (rec["remark"], rec["status_bucket"], u))
    e._reload_recheck_items()
    assert e._recheck_items == []


def test_fresh_run_and_old_crawl_file_list_nothing(tmp_path):
    e = _engine()
    e.conn = sqlite3.connect(str(tmp_path / "empty.db"))       # no tables at all: an old or foreign crawl file
    e._reload_recheck_items()
    assert e._recheck_items == []
    eng.OnPageAuditEngine._ensure_schema(None, e.conn)
    e._reload_recheck_items()
    assert e._recheck_items == []
