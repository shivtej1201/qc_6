"""qc6.report_cache (roadmap R1): a cached report part is reused only for the same file identity and arguments, never
for a changed, missing or half-written file; concurrent identical requests compute once; errors are not cached."""
import asyncio
import os
import threading
import time

import pytest

from qc6 import report_cache as rc


@pytest.fixture(autouse=True)
def _clean():
    rc.clear()
    yield
    rc.clear()


def _db(tmp_path, name="coverage.db", data=b"x" * 100):
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


def _counter(value):
    calls = []

    def compute():
        calls.append(1)
        return value() if callable(value) else value
    return compute, calls


def test_same_file_and_args_compute_once_and_hits_are_independent_copies(tmp_path):
    db = _db(tmp_path)
    compute, calls = _counter(lambda: {"rows": [1, 2, 3]})
    a = asyncio.run(rc.cached("k", [db], [1, {"/a": "T"}], compute))
    b = asyncio.run(rc.cached("k", [db], [1, {"/a": "T"}], compute))
    assert a == b == {"rows": [1, 2, 3]} and len(calls) == 1
    b["rows"].append(99)                                         # a caller changing its copy can't change the cache
    assert asyncio.run(rc.cached("k", [db], [1, {"/a": "T"}], compute)) == {"rows": [1, 2, 3]}
    assert rc.stats["hits"] == 2 and rc.stats["misses"] == 1


def test_changed_args_or_kind_recompute(tmp_path):
    db = _db(tmp_path)
    compute, calls = _counter(1)
    asyncio.run(rc.cached("k", [db], [1, {"/a": "T"}], compute))
    asyncio.run(rc.cached("k", [db], [1, {"/a": "Renamed"}], compute))     # a template renamed
    asyncio.run(rc.cached("k", [db], [2, {"/a": "T"}], compute))
    asyncio.run(rc.cached("other", [db], [1, {"/a": "T"}], compute))
    assert len(calls) == 4


def test_a_write_to_the_file_or_its_wal_recomputes(tmp_path):
    db = _db(tmp_path)
    compute, calls = _counter(1)
    asyncio.run(rc.cached("k", [db], [], compute))
    with open(db, "ab") as f:                                     # same mtime resolution is no excuse: the size moves
        f.write(b"y")
    asyncio.run(rc.cached("k", [db], [], compute))
    st = os.stat(db)
    os.utime(db, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))  # same size, newer mtime
    asyncio.run(rc.cached("k", [db], [], compute))
    with open(db + "-wal", "wb") as f:                            # an uncheckpointed write lives in the -wal
        f.write(b"wal")
    asyncio.run(rc.cached("k", [db], [], compute))
    assert len(calls) == 4
    st = os.stat(db + "-wal")                                     # a reader touching the -wal's mtime only (SQLite does)
    os.utime(db + "-wal", ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    asyncio.run(rc.cached("k", [db], [], compute))
    assert len(calls) == 4                                        # nothing changed: a hit


def test_missing_file_is_never_cached(tmp_path):
    compute, calls = _counter(None)
    missing = str(tmp_path / "gone.db")
    for _ in range(3):
        assert asyncio.run(rc.cached("k", [missing], [], compute)) is None
    assert len(calls) == 3 and rc.stats["uncached"] == 3 and not rc._store


def test_concurrent_identical_requests_compute_once(tmp_path):
    db = _db(tmp_path)
    started = threading.Event()
    calls = []

    def slow():
        calls.append(1)
        started.set()
        time.sleep(0.3)
        return [1, 2]

    async def many():
        return await asyncio.gather(*(rc.cached("k", [db], [7], slow) for _ in range(6)))
    out = asyncio.run(many())
    assert out == [[1, 2]] * 6 and len(calls) == 1
    assert rc.stats["misses"] == 1 and rc.stats["joined"] == 5


def test_an_error_reaches_every_waiter_and_is_not_cached(tmp_path):
    db = _db(tmp_path)
    n = []

    def boom():
        n.append(1)
        time.sleep(0.1)
        raise RuntimeError("disk")

    async def two():
        return await asyncio.gather(rc.cached("k", [db], [], boom), rc.cached("k", [db], [], boom), return_exceptions=True)
    res = asyncio.run(two())
    assert all(isinstance(r, RuntimeError) for r in res) and len(n) == 1
    assert not rc._store and not rc._inflight
    with pytest.raises(RuntimeError):
        asyncio.run(rc.cached("k", [db], [], boom))
    assert len(n) == 2


def test_file_changed_while_computing_is_not_kept(tmp_path):
    db = _db(tmp_path)

    def compute():
        with open(db, "ab") as f:                                 # e.g. a late checkpoint during the read
            f.write(b"more")
        return 1
    assert asyncio.run(rc.cached("k", [db], [], compute)) == 1
    assert not rc._store


def test_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(rc, "MAX_ENTRIES", 2)
    db = _db(tmp_path)
    for i in range(4):
        asyncio.run(rc.cached("k", [db], [i], lambda i=i: i))
    assert len(rc._store) == 2
    monkeypatch.setattr(rc, "MAX_BYTES", 10)
    asyncio.run(rc.cached("k", [db], ["big"], lambda: b"z" * 1000))
    assert len(rc._store) == 1                                    # the newest stays even when it alone is over the cap


def test_a_reader_creating_an_empty_wal_is_not_a_change(tmp_path):
    db = _db(tmp_path)
    compute, calls = _counter(1)

    def opens_like_sqlite():                                      # a read-only open of a WAL file creates an empty -wal
        open(db + "-wal", "wb").close()
        return compute()
    asyncio.run(rc.cached("k", [db], [], opens_like_sqlite))
    asyncio.run(rc.cached("k", [db], [], opens_like_sqlite))
    assert len(calls) == 1 and len(rc._store) == 1


def test_discard_runs_only_when_this_callers_compute_is_not_used(tmp_path):
    f = tmp_path / "c.db"
    f.write_bytes(b"x")
    freed = []
    gate = threading.Event()

    def slow():
        gate.wait(5)
        return 1

    async def go():
        first = asyncio.ensure_future(rc.cached("k", [str(f)], [1], slow, discard=lambda: freed.append("miss")))
        await asyncio.sleep(0.05)
        second = asyncio.ensure_future(rc.cached("k", [str(f)], [1], slow, discard=lambda: freed.append("join")))
        await asyncio.sleep(0.05)
        assert freed == ["join"]                                   # the joiner frees its own inputs before waiting
        gate.set()
        assert await first == 1 and await second == 1
        assert await rc.cached("k", [str(f)], [1], slow, discard=lambda: freed.append("hit")) == 1
        assert await rc.cached("other", [str(tmp_path / "none.db")], [1], lambda: 2, discard=lambda: freed.append("uncached")) == 2
    asyncio.run(go())
    assert freed == ["join", "hit"]                                 # never for the compute that runs
