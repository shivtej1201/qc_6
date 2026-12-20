"""Phase 3.3 over HTTP: every endpoint that could change a superseded fix answers 409 FIX_SUPERSEDED with the fix and
its successors, before any write, page fetch, model call, ticket service call or request to the site. Other fixes,
AI-draft rejection and ticket sync behave as before."""
import asyncio
import os

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from qc6 import services  # noqa: E402
from superseded_seed import seed, state  # noqa: E402


@pytest.fixture(scope="module")
def client(migrated):
    from qc6.api.app import app
    with TestClient(app) as c:
        yield c


@pytest.fixture
def db(pg_pool):
    """Run one coroutine on a short-lived pool (the app keeps its own)."""
    def run(fn):
        async def main():
            pool = await pg_pool()
            try:
                return await fn(pool)
            finally:
                await pool.close()
        return asyncio.run(main())
    return run


def _world(db, name):
    w = db(lambda pool: seed(pool, name))
    w["H"] = {"X-QC-User": w["email"]}
    return w


def _assert_409(r, fid, succ):
    assert r.status_code == 409, r.text
    b = r.json()
    assert (b["code"], b["fix_id"], b["successor_ids"], b["status"]) == ("FIX_SUPERSEDED", fid, succ, 409)
    assert b["title"] == "This fix was replaced" and b["detail"] == services.superseded_text(fid, succ)
    assert b.get("request_id")
    assert r.headers["content-type"].startswith("application/problem+json")


class Calls:
    """A stub that records calls; `result` is returned (or raised when it is an exception)."""
    def __init__(self, result=None):
        self.calls, self.result = [], result

    async def __call__(self, *a, **k):
        self.calls.append((a, k))
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


# ------------------------------------------------------------------ T1: PATCH /fixes/{id}
def test_patch_refuses_every_change(client, db):
    w = _world(db, "ApiPatch")
    sup = [w["s1"], w["s2"], w["s3"]]
    before = db(lambda pool: state(pool, sup))
    bodies = [{"status": "open"}, {"owner_id": w["dev"]}, {"unassign": True}, {"comment": "new"},
              {"ticket_url": "https://jira.test/browse/QC-9"},
              {"status": "in_progress", "owner_id": w["dev"], "comment": "all", "ticket_url": "https://jira.test/x"}]
    for fid in sup:
        for b in bodies:
            _assert_409(client.patch(f"/api/v2/fixes/{fid}", headers=w["H"], json=b), fid, w["succ"][fid])
    assert db(lambda pool: state(pool, sup)) == before


# ------------------------------------------------------------------ T2, T3: POST /fixes/{id}/ticket
def test_ticket_creation_refused_before_claim_and_service(client, db, monkeypatch):
    from qc6 import repo, tickets
    w = _world(db, "ApiTicket")
    create, claim = Calls(AssertionError("ticket service called")), Calls(None)
    monkeypatch.setattr(tickets, "create", create)
    monkeypatch.setattr(repo, "update_fixes_for_create_ticket", claim)
    sup = [w["s1"], w["s2"], w["s3"]]
    before = db(lambda pool: state(pool, sup))
    for fid in sup:
        _assert_409(client.post(f"/api/v2/fixes/{fid}/ticket", headers=w["H"]), fid, w["succ"][fid])
    assert create.calls == [] and claim.calls == []                    # refused before the claim and the service
    assert db(lambda pool: state(pool, sup)) == before


def test_ticket_claim_race_is_refused(client, db, monkeypatch):
    """The fix is superseded after the endpoint read it as open: the claim itself refuses, nothing is sent."""
    from qc6 import repo, tickets
    w = _world(db, "ApiRace")
    create = Calls(AssertionError("ticket service called"))
    monkeypatch.setattr(tickets, "create", create)
    real = repo.get_fixes_for_create_ticket
    seen = []

    async def stale_then_real(pool, fix_id, ws):
        row = await real(pool, fix_id, ws)
        seen.append(1)
        return {**dict(row), "status": "open"} if len(seen) == 1 else row      # first read: before the remap
    monkeypatch.setattr(repo, "get_fixes_for_create_ticket", stale_then_real)
    before = db(lambda pool: state(pool, [w["s2"]]))
    _assert_409(client.post(f"/api/v2/fixes/{w['s2']}/ticket", headers=w["H"]), w["s2"], [w["k1"], w["k2"]])
    assert create.calls == [] and len(seen) == 2
    assert db(lambda pool: state(pool, [w["s2"]])) == before


def test_ticket_creation_still_works_for_other_fixes(client, db, monkeypatch):
    from qc6 import tickets
    w = _world(db, "ApiTicketOk")
    monkeypatch.setattr(tickets, "create", Calls({"key": "QC-7", "url": "https://jira.test/browse/QC-7"}))
    fid = w["controls"]["open"]
    r = client.post(f"/api/v2/fixes/{fid}/ticket", headers=w["H"])
    assert r.status_code == 200 and r.json()["key"] == "QC-7"
    f = db(lambda pool: pool.fetchrow("SELECT ticket_key, ticket_url FROM fixes WHERE id = $1", fid))
    assert (f["ticket_key"], f["ticket_url"]) == ("QC-7", "https://jira.test/browse/QC-7")


# ------------------------------------------------------------------ T4, T14: PATCH /ai/{sid} (approve / reject)
def test_ai_approval_refused_before_either_write(client, db, monkeypatch):
    from qc6 import repo
    w = _world(db, "ApiApprove")
    real = repo.update_ai_suggestions_for_ai_decide
    tried = []

    async def spy(*a, **k):
        tried.append(a[1])
        return await real(*a, **k)
    monkeypatch.setattr(repo, "update_ai_suggestions_for_ai_decide", spy)
    before = db(lambda pool: state(pool, [w["s1"]]))
    r = client.patch(f"/api/v2/ai/{w['draft_s1']}", headers=w["H"], json={"status": "approved"})
    _assert_409(r, w["s1"], [w["k1"]])
    assert tried == []                                                 # the draft row wasn't even attempted
    assert db(lambda pool: state(pool, [w["s1"]])) == before          # draft row, fix and its history untouched


def test_ai_rejection_allowed_for_superseded(client, db):
    w = _world(db, "ApiReject")
    before = db(lambda pool: state(pool, [w["s1"]]))
    r = client.patch(f"/api/v2/ai/{w['draft_s1b']}", headers=w["H"], json={"status": "rejected"})
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    after = db(lambda pool: state(pool, [w["s1"]]))
    assert after["fixes"] == before["fixes"] and after["events"] == before["events"]
    changed = [a for a, b in zip(after["ai"], before["ai"]) if a != b]
    assert [a["id"] for a in changed] == [w["draft_s1b"]] and changed[0]["status"] == "rejected"


def test_ai_approval_still_adds_the_note_for_other_fixes(client, db):
    w = _world(db, "ApiApproveOk")
    fid = w["controls"]["open"]
    r = client.patch(f"/api/v2/ai/{w['draft_open']}", headers=w["H"], json={"status": "approved"})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    ev = db(lambda pool: pool.fetch("SELECT kind, detail FROM fix_events WHERE fix_id = $1", fid))
    assert [e["kind"] for e in ev] == ["comment"] and ev[0]["detail"]["text"].startswith("Approved an AI draft: ")


# ------------------------------------------------------------------ T12: POST /fixes/{id}/ai (generate a draft)
def test_ai_draft_refused_before_fetch_and_model(client, db, monkeypatch):
    from qc6 import ai
    from qc6.workers import extras
    w = _world(db, "ApiDraft")
    fetch, gen = Calls(AssertionError("page fetched")), Calls(AssertionError("model called"))
    monkeypatch.setattr(extras, "fetch_html", fetch)
    monkeypatch.setattr(ai, "generate", gen)
    sup = [w["s1"], w["s2"], w["s3"]]
    before = db(lambda pool: state(pool, sup))
    for fid in sup:
        r = client.post(f"/api/v2/fixes/{fid}/ai", headers=w["H"], json={"page_url": "https://shop.example/a"})
        _assert_409(r, fid, w["succ"][fid])
    assert fetch.calls == [] and gen.calls == []
    assert db(lambda pool: state(pool, sup)) == before


def test_ai_draft_still_works_for_other_fixes(client, db, monkeypatch):
    from qc6 import ai
    from qc6.workers import extras
    w = _world(db, "ApiDraftOk")
    fetch = Calls("<main><p>Hello</p></main>")
    gen = Calls({"model": "stub", "steps": ["Fix it"], "reason": "r"})
    monkeypatch.setattr(extras, "fetch_html", fetch)
    monkeypatch.setattr(ai, "generate", gen)
    r = client.post(f"/api/v2/fixes/{w['controls']['open']}/ai", headers=w["H"], json={"page_url": "https://shop.example/a"})
    assert r.status_code == 201 and len(fetch.calls) == 1 and len(gen.calls) == 1


# ------------------------------------------------------------------ T13: POST /fixes/{id}/recheck
def test_recheck_refused_before_any_request(client, db, monkeypatch):
    from qc6 import fix_tools
    w = _world(db, "ApiRecheck")
    rc = Calls(AssertionError("spot check started"))
    monkeypatch.setattr(fix_tools, "recheck", rc)
    sup = [w["s1"], w["s2"], w["s3"]]
    before = db(lambda pool: state(pool, sup))
    for fid in sup:
        _assert_409(client.post(f"/api/v2/fixes/{fid}/recheck", headers=w["H"]), fid, w["succ"][fid])
    assert rc.calls == []
    assert db(lambda pool: state(pool, sup)) == before                 # includes: no run created


def test_recheck_still_starts_for_other_fixes(client, db, monkeypatch):
    from qc6 import fix_tools
    w = _world(db, "ApiRecheckOk")
    rc = Calls({"run_id": 1})
    monkeypatch.setattr(fix_tools, "recheck", rc)
    r = client.post(f"/api/v2/fixes/{w['controls']['open']}/recheck", headers=w["H"])
    assert r.status_code == 201 and len(rc.calls) == 1


# ------------------------------------------------------------------ T9: ticket sync unchanged
def test_ticket_sync_skips_superseded(client, db, monkeypatch):
    from qc6 import tickets
    w = _world(db, "ApiSync")
    states = Calls({"QC-1": "done", "QC-2": "done"})
    monkeypatch.setattr(tickets, "states", states)
    before = db(lambda pool: state(pool, [w["s1"]]))
    r = client.post(f"/api/v2/sites/{w['site']}/tickets/sync", headers=w["H"])
    assert r.status_code == 200 and r.json()["moved_to_waiting"] == 1
    assert states.calls[0][0][1] == ["QC-2"]                            # S1's QC-1 never asked about
    assert db(lambda pool: state(pool, [w["s1"]]))["fixes"] == before["fixes"]
    st = db(lambda pool: pool.fetchval("SELECT status FROM fixes WHERE id = $1", w["ticketed"]))
    assert st == "fixed_pending_check"


# ------------------------------------------------------------------ T10: history stays readable
def test_superseded_fix_history_still_readable(client, db):
    w = _world(db, "ApiRead")
    client.patch(f"/api/v2/fixes/{w['s1']}", headers=w["H"], json={"comment": "refused"})
    d = client.get(f"/api/v2/fixes/{w['s1']}", headers=w["H"]).json()
    f = d["fix"]
    assert (f["status"], f["owner_id"], f["ticket_url"], f["superseded_by"]) == \
           ("superseded", w["dev"], "https://jira.test/browse/QC-1", w["k1"])
    notes = [e["detail"].get("text") for e in d["events"] if e["kind"] == "comment"]
    assert notes == ["an old note"]
