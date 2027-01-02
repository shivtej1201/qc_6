"""Backup and restore (qc6.backup, `python -m qc6.admin backup | verify-backup | restore`).

Every test uses databases of its own, named after the test database and dropped at the end: the shared test database
is never backed up into or restored over. A source database gets rows in tables linked by foreign keys (one of them
to itself), JSON, arrays, dates and text with quotes, commas and new lines, and a deleted row that moved an id
sequence past the largest id. A restore must give every table back row for row and every sequence where it stood.
"""
import asyncio
import gzip
import json
import os
import subprocess
import sys
import urllib.parse
import zipfile

import pytest

from qc6 import backup as B
from qc6.db import migrate as M

HARD_TEXT = 'Line one, "quoted"\nline two; tab\tend \\ backslash — and Devanagari नमस्ते'


def _dsn(base: str, name: str) -> str:
    u = urllib.parse.urlsplit(base)
    return urllib.parse.urlunsplit((u.scheme, u.netloc, "/" + name, u.query, ""))


def _admin(base: str) -> str:
    return _dsn(base, "postgres")


def _run(coro):
    return asyncio.run(coro)


async def _drop(base: str, *names: str) -> None:
    import asyncpg
    c = await asyncpg.connect(_admin(base))
    try:
        for n in names:
            await c.execute(f'DROP DATABASE IF EXISTS "{n}" WITH (FORCE)')
    finally:
        await c.close()


async def _exists(base: str, name: str) -> bool:
    import asyncpg
    c = await asyncpg.connect(_admin(base))
    try:
        return bool(await c.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name))
    finally:
        await c.close()


async def _fingerprint(dsn: str) -> dict:
    """Every table's row count and a hash of all its rows (schema_migrations aside: its apply times differ), and
    every sequence's position."""
    import asyncpg
    c = await asyncpg.connect(dsn)
    try:
        out = {}
        for r in await c.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> "
                               "'schema_migrations' ORDER BY 1"):
            t = r["tablename"]
            out[t] = tuple(await c.fetchrow(
                f'SELECT count(*), md5(coalesce(string_agg(x::text, \'|\' ORDER BY x::text), \'\')) FROM "{t}" x'))
        seqs = {r["sequencename"]: r["last_value"] for r in await c.fetch(
            "SELECT sequencename, last_value FROM pg_sequences WHERE schemaname = 'public'")}
        versions = sorted(r["version"] for r in await c.fetch("SELECT version FROM schema_migrations"))
        return {"tables": out, "sequences": seqs, "migrations": versions}
    finally:
        await c.close()


async def _seed(dsn: str) -> None:
    """Rows across linked tables; ids pushed past the largest row by a deleted one."""
    import asyncpg
    from qc6 import services
    from qc6.db.pool import _init
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=2, init=_init)
    try:
        ws = await services.create_workspace(pool, "Backup Test Co", "owner@example.test", "Owner Person")
        sid = await services.create_site(pool, ws["workspace_id"], "Example shop", "https://shop.example.test",
                                         {"rate_rps": 3, "note": HARD_TEXT, "tags": ["a", "b,c"]})
        for i in range(3):
            await pool.execute("INSERT INTO runs (site_id, kind, status, options) VALUES ($1, 'full', 'completed', $2)",
                               sid, {"i": i, "text": HARD_TEXT})
        gone = await pool.fetchval("INSERT INTO runs (site_id, kind, status) VALUES ($1, 'full', 'completed') "
                                   "RETURNING id", sid)
        await pool.execute("DELETE FROM runs WHERE id = $1", gone)      # the sequence now stands past max(id)
    finally:
        await pool.close()


@pytest.fixture()
def dbs(migrated, tmp_path):
    """A migrated, seeded source database and names for restore targets; all dropped afterwards."""
    tag = urllib.parse.urlsplit(migrated).path.lstrip("/")
    src = f"{tag}_bk_src"
    targets = [f"{tag}_bk_dst{i}" for i in range(3)]
    _run(_drop(migrated, src, *targets))
    _run(M.migrate(_dsn(migrated, src)))
    _run(_seed(_dsn(migrated, src)))
    data = tmp_path / "data"
    (data / "runs" / "1" / "package").mkdir(parents=True)
    (data / "runs" / "1" / "package" / "report.xlsx").write_bytes(os.urandom(5000))
    (data / "runs" / "1" / "content.db").write_bytes(b"sqlite bytes")
    (data / "logs").mkdir()
    (data / "logs" / "api.log").write_text("not part of a backup")
    (data / "backups" / "older").mkdir(parents=True)                  # an earlier backup kept in the data folder
    (data / "backups" / "older" / "manifest.json").write_text("{}")
    (data / "secret.key").write_bytes(b"k" * 44)
    yield {"base": migrated, "src": _dsn(migrated, src), "dst": [_dsn(migrated, t) for t in targets],
           "dst_names": targets, "data": str(data), "tmp": tmp_path}
    _run(_drop(migrated, src, *targets))


def _backup(d, dest=None, files=True):
    dest = dest or str(d["tmp"] / "bk")
    return dest, _run(B.backup(d["src"], d["data"] if files else None, dest, say=lambda *_: None))


def test_a_restore_gives_back_every_row_every_sequence_and_every_file(dbs):
    dest, manifest = _backup(dbs)
    assert manifest["tables"]["runs"]["rows"] == 3 and "secret.key" not in json.dumps(manifest["tables"])
    with zipfile.ZipFile(os.path.join(dest, "files.zip")) as z:
        names = set(z.namelist())
    assert names == {"runs/1/package/report.xlsx", "runs/1/content.db", "secret.key"}  # logs/, backups/ left out
    out_dir = str(dbs["tmp"] / "restored")
    res = _run(B.restore(dbs["dst"][0], out_dir, dest, say=lambda *_: None))
    assert res["upgraded"] == [] and res["files"] == 3
    a, b = _run(_fingerprint(dbs["src"])), _run(_fingerprint(dbs["dst"][0]))
    assert a["tables"] == b["tables"] and a["migrations"] == b["migrations"]
    assert a["sequences"] == b["sequences"]                           # past the deleted row, not at max(id)
    for rel in ("runs/1/package/report.xlsx", "runs/1/content.db", "secret.key"):
        with open(os.path.join(dbs["data"], rel), "rb") as x, open(os.path.join(out_dir, rel), "rb") as y:
            assert x.read() == y.read(), rel
    assert not os.path.exists(os.path.join(out_dir, "logs"))

    async def new_run_id():                           # a new row takes the next id, never one used before
        import asyncpg
        c = await asyncpg.connect(dbs["dst"][0])
        try:
            sid = await c.fetchval("SELECT id FROM sites")
            return await c.fetchval("INSERT INTO runs (site_id, kind) VALUES ($1, 'full') RETURNING id", sid), \
                await c.fetchval("SELECT last_value FROM pg_sequences WHERE sequencename = 'runs_id_seq'")
        finally:
            await c.close()
    new_id, _ = _run(new_run_id())
    assert new_id == a["sequences"]["runs_id_seq"] + 1


def test_a_backup_while_rows_change_is_one_consistent_snapshot(dbs, monkeypatch):
    """Tables are read in one REPEATABLE READ transaction: a row added while the backup runs is in no table of it."""
    import asyncpg
    real = asyncpg.connection.Connection.copy_from_query
    state = {"n": 0}

    async def copy_and_meanwhile(self, query, *a, **k):
        state["n"] += 1
        if state["n"] == 3:                          # half-way: another client adds a run and a site
            c = await asyncpg.connect(dbs["src"])
            try:
                sid = await c.fetchval("SELECT id FROM sites")
                await c.execute("INSERT INTO runs (site_id, kind) VALUES ($1, 'full')", sid)
                await c.execute("INSERT INTO sites (workspace_id, name, base_url, primary_host, access_token) "
                                "SELECT workspace_id, 'Later', 'https://later.example.test', 'later.example.test', "
                                "md5(random()::text) FROM sites LIMIT 1")
            finally:
                await c.close()
        return await real(self, query, *a, **k)
    monkeypatch.setattr(asyncpg.connection.Connection, "copy_from_query", copy_and_meanwhile)
    _, manifest = _backup(dbs, files=False)
    assert manifest["tables"]["runs"]["rows"] == 3 and manifest["tables"]["sites"]["rows"] == 1


def test_restore_never_replaces_data(dbs):
    dest, _ = _backup(dbs)
    before = _run(_fingerprint(dbs["src"]))
    with pytest.raises(B.BackupError, match="already has tables"):
        _run(B.restore(dbs["src"], None, dest, say=lambda *_: None))
    assert _run(_fingerprint(dbs["src"])) == before
    # a data folder with a different secret.key: the restored saved passwords couldn't be read
    other = dbs["tmp"] / "other"
    other.mkdir()
    (other / "secret.key").write_bytes(b"x" * 44)
    with pytest.raises(B.BackupError, match="different secret.key"):
        _run(B.restore(dbs["dst"][0], str(other), dest, say=lambda *_: None))
    assert not _run(_exists(dbs["base"], dbs["dst_names"][0]))             # refused before anything was made
    # a file the backup would overwrite
    (other / "secret.key").write_bytes(b"k" * 44)
    (other / "runs" / "1").mkdir(parents=True)
    (other / "runs" / "1" / "content.db").write_bytes(b"newer")
    with pytest.raises(B.BackupError, match="already has runs/1/content.db"):
        _run(B.restore(dbs["dst"][0], str(other), dest, say=lambda *_: None))
    assert (other / "runs" / "1" / "content.db").read_bytes() == b"newer"
    assert not _run(_exists(dbs["base"], dbs["dst_names"][0]))


def test_a_damaged_or_changed_backup_is_refused_before_anything_is_written(dbs):
    dest, _ = _backup(dbs)
    assert B.verify(dest)["format"] == B.FORMAT
    f = os.path.join(dest, "db", "runs.csv.gz")
    raw = bytearray(open(f, "rb").read())
    raw[-5] ^= 0xFF
    open(f, "wb").write(bytes(raw))
    with pytest.raises(B.BackupError, match="db/runs.csv.gz doesn't match its checksum"):
        _run(B.restore(dbs["dst"][0], None, dest, say=lambda *_: None))
    assert not _run(_exists(dbs["base"], dbs["dst_names"][0]))
    os.unlink(f)
    with pytest.raises(B.BackupError, match="missing db/runs.csv.gz"):
        B.verify(dest)
    with pytest.raises(B.BackupError, match="not a QC backup"):
        B.verify(str(dbs["tmp"]))


def test_a_zip_entry_outside_the_data_folder_is_refused(dbs):
    dest, _ = _backup(dbs)
    zpath = os.path.join(dest, "files.zip")
    with zipfile.ZipFile(zpath, "a") as z:
        z.writestr("../outside.txt", "escaped")
    m = json.load(open(os.path.join(dest, "manifest.json")))
    m["files"]["files.zip"] = B._sha256(zpath)                       # a consistent manifest: the entry is the problem
    json.dump(m, open(os.path.join(dest, "manifest.json"), "w"))
    target = dbs["tmp"] / "restored"
    with pytest.raises(B.BackupError, match="outside the data folder"):
        _run(B.restore(dbs["dst"][0], str(target), dest, say=lambda *_: None))
    assert not (dbs["tmp"] / "outside.txt").exists() and not target.exists()
    assert not _run(_exists(dbs["base"], dbs["dst_names"][0]))


def test_a_backup_from_a_newer_qc_is_refused(dbs):
    dest, _ = _backup(dbs, files=False)
    m = json.load(open(os.path.join(dest, "manifest.json")))
    m["migrations"].append("999_from_the_future.sql")
    json.dump(m, open(os.path.join(dest, "manifest.json"), "w"))
    with pytest.raises(B.BackupError, match="newer QC"):
        _run(B.restore(dbs["dst"][0], None, dest, say=lambda *_: None))
    m["format_version"] = B.FORMAT_VERSION + 1
    json.dump(m, open(os.path.join(dest, "manifest.json"), "w"))
    with pytest.raises(B.BackupError, match="newer QC"):
        B.verify(dest)
    assert not _run(_exists(dbs["base"], dbs["dst_names"][0]))


def test_a_backup_from_an_older_qc_is_restored_then_brought_up_to_date(dbs):
    """A database one migration behind: restore rebuilds that schema, loads the rows, then applies the rest."""
    import asyncpg
    tag = urllib.parse.urlsplit(dbs["base"]).path.lstrip("/")
    old = f"{tag}_bk_old"
    _run(_drop(dbs["base"], old))
    names = sorted(f for f in os.listdir(M.HERE) if f.endswith(".sql"))
    try:
        _run(M.migrate(_dsn(dbs["base"], old), only=set(names[:-1])))
        _run(_seed(_dsn(dbs["base"], old)))
        dest = str(dbs["tmp"] / "bk_old")
        m = _run(B.backup(_dsn(dbs["base"], old), None, dest, say=lambda *_: None))
        assert names[-1] not in m["migrations"]
        res = _run(B.restore(dbs["dst"][1], None, dest, say=lambda *_: None))
        assert res["upgraded"] == [names[-1]]
        got = _run(_fingerprint(dbs["dst"][1]))
        assert got["migrations"] == names
        assert got["tables"]["runs"][0] == 3 and got["tables"]["sites"][0] == 1

        async def same_rows():
            a, b = await asyncpg.connect(_dsn(dbs["base"], old)), await asyncpg.connect(dbs["dst"][1])
            try:
                q = "SELECT id, site_id, kind, status, options FROM runs ORDER BY id"
                return [tuple(r) for r in await a.fetch(q)] == [tuple(r) for r in await b.fetch(q)]
            finally:
                await a.close()
                await b.close()
        assert _run(same_rows())
    finally:
        _run(_drop(dbs["base"], old))


def test_a_restore_that_fails_half_way_leaves_nothing_and_can_be_tried_again(dbs, monkeypatch):
    import asyncpg
    dest, _ = _backup(dbs, files=False)
    real = asyncpg.connection.Connection.copy_to_table
    state = {"n": 0}

    async def fail_on_the_fifth(self, table, *a, **k):
        state["n"] += 1
        if state["n"] == 5:
            raise OSError("disk went away")
        return await real(self, table, *a, **k)
    monkeypatch.setattr(asyncpg.connection.Connection, "copy_to_table", fail_on_the_fifth)
    with pytest.raises(OSError, match="disk went away"):
        _run(B.restore(dbs["dst"][2], None, dest, say=lambda *_: None))
    assert not _run(_exists(dbs["base"], dbs["dst_names"][2]))            # the database it created is gone
    monkeypatch.setattr(asyncpg.connection.Connection, "copy_to_table", real)
    _run(B.restore(dbs["dst"][2], None, dest, say=lambda *_: None))
    assert _run(_fingerprint(dbs["dst"][2]))["tables"] == _run(_fingerprint(dbs["src"]))["tables"]

    # into a database that existed and was empty: its tables go, the database stays
    _run(_drop(dbs["base"], dbs["dst_names"][2]))

    async def create_empty():
        c = await asyncpg.connect(_admin(dbs["base"]))
        try:
            await c.execute(f'CREATE DATABASE "{dbs["dst_names"][2]}"')
        finally:
            await c.close()
    _run(create_empty())
    state["n"] = 0
    monkeypatch.setattr(asyncpg.connection.Connection, "copy_to_table", fail_on_the_fifth)
    with pytest.raises(OSError):
        _run(B.restore(dbs["dst"][2], None, dest, say=lambda *_: None))
    assert _run(_exists(dbs["base"], dbs["dst_names"][2]))
    assert _run(B._database_is_empty(dbs["dst"][2]))


def test_a_backup_folder_that_has_files_is_refused(dbs):
    busy = dbs["tmp"] / "busy"
    busy.mkdir()
    (busy / "x").write_text("keep")
    with pytest.raises(B.BackupError, match="already has files"):
        _backup(dbs, dest=str(busy))
    assert (busy / "x").read_text() == "keep"


def test_load_order_puts_referenced_tables_first(dbs):
    import asyncpg

    async def go():
        c = await asyncpg.connect(dbs["src"])
        try:
            order = await B.load_order(c, await B._tables(c))
            fks = await c.fetch("SELECT conrelid::regclass::text AS child, confrelid::regclass::text AS parent "
                                "FROM pg_constraint WHERE contype = 'f' AND conrelid <> confrelid")
            return order, [(r["child"].strip('"'), r["parent"].strip('"')) for r in fks]
        finally:
            await c.close()
    order, fks = _run(go())
    pos = {t: i for i, t in enumerate(order)}
    assert fks and all(pos[p] < pos[c] for c, p in fks if c in pos and p in pos)


def test_the_admin_commands_as_a_person_runs_them(dbs):
    """The real command lines: backup, verify-backup, restore; exit codes, messages, and no database address (it can
    hold a password) in what they print."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = {**os.environ, "QC6_ENV_FILE": "none", "PYTHONPATH": os.pathsep.join([os.path.join(root, "engine"), root])}

    def admin(*args, db, data):
        p = subprocess.run([sys.executable, "-m", "qc6.admin", *args], cwd=root, capture_output=True, text=True,
                           timeout=300, env={**env, "QC6_DATABASE_URL": db, "QC6_DATA_DIR": data})
        assert "postgresql://" not in p.stdout + p.stderr
        return p
    dest = str(dbs["tmp"] / "cli_bk")
    p = admin("backup", dest, db=dbs["src"], data=dbs["data"])
    assert p.returncode == 0, p.stderr
    assert "Backed up" in p.stdout and "Never send it by e-mail or chat" in p.stdout
    p = admin("verify-backup", dest, db=dbs["src"], data=dbs["data"])
    assert p.returncode == 0 and p.stdout.startswith("OK:")
    p = admin("restore", dest, db=dbs["src"], data=str(dbs["tmp"] / "cli_out"))
    assert p.returncode == 2 and "already has tables" in p.stdout
    p = admin("restore", dest, db=dbs["dst"][1], data=str(dbs["tmp"] / "cli_out"))
    assert p.returncode == 0 and "Restored" in p.stdout, p.stdout + p.stderr
    assert (dbs["tmp"] / "cli_out" / "secret.key").read_bytes() == b"k" * 44
    p = admin("backup", str(dbs["tmp"] / "cli_db_only"), "--no-files", db=dbs["src"], data=dbs["data"])
    assert p.returncode == 0 and "isn't in it" in p.stdout
    assert not os.path.exists(dbs["tmp"] / "cli_db_only" / "files.zip")
    p = admin("restore", db=dbs["src"], data=dbs["data"])
    assert p.returncode == 2                                                # usage shown


def test_table_files_are_gzip_csv_with_a_header(dbs):
    dest, m = _backup(dbs, files=False)
    with gzip.open(os.path.join(dest, "db", "sites.csv.gz"), "rt", encoding="utf-8") as f:
        head = f.readline().strip().split(",")
    assert head == m["tables"]["sites"]["columns"]
