"""Backup and restore of QC's database and data folder, without pg_dump (`python -m qc6.admin backup | restore`).

A backup is one folder:
  manifest.json       format, when, QC version, the migrations applied, each table's columns and row count, and the
                      SHA-256 of every file below
  db/<table>.csv.gz   each table, read with COPY in one REPEATABLE READ snapshot: a backup taken while QC runs is
                      consistent across tables
  files.zip           the data folder (crawl files, reports, screenshots, secret.key), without logs/ and without the
                      backup itself; skipped with --no-files

Restore goes only into a database with no tables (it is created if it doesn't exist): it never replaces data. It
rebuilds the backup's schema (the migrations the backup lists), loads every table in one transaction, in foreign-key
order, sets each id sequence past the largest id, then applies the migrations this QC has that the backup didn't, so
an older backup can be restored by a newer QC. A backup from a newer QC, a file whose checksum doesn't match, a zip
entry that would land outside the data folder, and a secret.key that differs from the one already in the data folder
are refused before anything is written.

The backup holds everything QC stores, secret.key included: keep it like the data itself, never send it by e-mail or
chat.
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
import os
import shutil
import zipfile
from typing import Any, Dict, Iterable, List, Optional

import asyncpg

FORMAT = "qc6-backup"
FORMAT_VERSION = 1
SKIP_TABLES = ("schema_migrations",)            # rebuilt by the migrations themselves
SKIP_DIRS = ("logs", "backups")                  # each process's own log files; backups kept in the data folder
STORED = (".gz", ".zip", ".xlsx", ".docx", ".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif", ".parquet")
CHUNK = 1 << 20


class BackupError(Exception):
    """Something the person has to fix; the message says what. Nothing was written when a restore raises it."""


# ------------------------------------------------------------------ helpers
def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def _qi(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


async def _tables(conn) -> List[str]:
    rows = await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename")
    return [r["tablename"] for r in rows if r["tablename"] not in SKIP_TABLES]


async def _columns(conn, table: str) -> List[str]:
    rows = await conn.fetch("SELECT attname FROM pg_attribute WHERE attrelid = $1::regclass AND attnum > 0 "
                            "AND NOT attisdropped ORDER BY attnum", f"public.{_qi(table)}")
    return [r["attname"] for r in rows]


async def load_order(conn, tables: Iterable[str]) -> List[str]:
    """The tables with every referenced table before the tables that reference it (a table referencing itself is
    loaded in one COPY, whose foreign keys are checked at its end). A cycle between tables is refused."""
    wanted = set(tables)
    deps: Dict[str, set] = {t: set() for t in wanted}
    for r in await conn.fetch("SELECT c.conrelid::regclass::text AS child, c.confrelid::regclass::text AS parent "
                              "FROM pg_constraint c WHERE c.contype = 'f'"):
        child, parent = r["child"].strip('"'), r["parent"].strip('"')
        if child in wanted and parent in wanted and child != parent:
            deps[child].add(parent)
    order: List[str] = []
    done: set = set()
    while len(order) < len(wanted):
        ready = sorted(t for t in wanted if t not in done and deps[t] <= done)
        if not ready:
            raise BackupError("The tables reference each other in a cycle: " + ", ".join(sorted(wanted - done)))
        order.extend(ready)
        done.update(ready)
    return order


def _qc_version() -> str:
    try:
        from qc6.api.app import app
        return str(app.version)
    except Exception:                          # noqa: BLE001 - the version is information only
        return "unknown"


def _is_inside(path: str, folder: str) -> bool:
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


# ------------------------------------------------------------------ backup
async def backup(dsn: str, data_dir: Optional[str], dest: str, say=print) -> Dict[str, Any]:
    """Write a backup folder at dest (which must not exist yet or be empty). Returns the manifest."""
    if os.path.exists(dest) and os.listdir(dest):
        raise BackupError(f"{dest} already has files in it. Give a new folder for the backup.")
    os.makedirs(os.path.join(dest, "db"), exist_ok=True)
    manifest: Dict[str, Any] = {"format": FORMAT, "format_version": FORMAT_VERSION, "qc_version": _qc_version(),
                                "created_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                                "tables": {}, "files": {}}
    conn = await asyncpg.connect(dsn)
    try:
        async with conn.transaction(isolation="repeatable_read", readonly=True):
            try:
                manifest["migrations"] = sorted(r["version"] for r in await conn.fetch("SELECT version FROM schema_migrations"))
            except asyncpg.UndefinedTableError:
                raise BackupError("This database has no QC tables yet: there is nothing to back up.") from None
            manifest["server_version"] = await conn.fetchval("SHOW server_version")
            # where each id sequence stands (past the largest id when rows were deleted): ids are never given twice
            manifest["sequences"] = {r["sequencename"]: int(r["last_value"]) for r in await conn.fetch(
                "SELECT sequencename, last_value FROM pg_sequences WHERE schemaname = 'public'") if r["last_value"]}
            for table in await _tables(conn):
                cols = await _columns(conn, table)
                rel = f"db/{table}.csv.gz"
                path = os.path.join(dest, rel)
                with gzip.open(path, "wb", compresslevel=6) as gz:
                    await conn.copy_from_query(f"SELECT {', '.join(_qi(c) for c in cols)} FROM {_qi(table)}",
                                               output=gz, format="csv", header=True)
                rows = await conn.fetchval(f"SELECT count(*) FROM {_qi(table)}")
                manifest["tables"][table] = {"columns": cols, "rows": int(rows), "file": rel}
                manifest["files"][rel] = _sha256(path)
            running = await conn.fetchval("SELECT count(*) FROM runs WHERE status IN ('running', 'pausing', 'cancelling')") \
                if "runs" in manifest["tables"] else 0
    finally:
        await conn.close()
    manifest["checks_running"] = int(running)
    n_files = 0
    if data_dir:
        if not os.path.isdir(data_dir):
            raise BackupError(f"The data folder {data_dir} doesn't exist. Use --no-files to back up the database only.")
        zpath = os.path.join(dest, "files.zip")
        with zipfile.ZipFile(zpath, "w", allowZip64=True) as z:
            for root, dirs, files in os.walk(data_dir):
                top = os.path.relpath(root, data_dir) == "."
                dirs[:] = [d for d in sorted(dirs)
                           if not (top and d in SKIP_DIRS)                      # logs/, backups/
                           and not _is_inside(os.path.join(root, d), dest)      # the backup itself, if inside
                           and not os.path.islink(os.path.join(root, d))]
                for name in sorted(files):
                    full = os.path.join(root, name)
                    if _is_inside(full, dest) or os.path.islink(full):
                        continue
                    arc = os.path.relpath(full, data_dir).replace(os.sep, "/")
                    kind = zipfile.ZIP_STORED if name.lower().endswith(STORED) else zipfile.ZIP_DEFLATED
                    try:
                        z.write(full, arc, compress_type=kind)
                        n_files += 1
                    except (FileNotFoundError, PermissionError):  # a working file removed while we read the folder
                        continue
        manifest["files"]["files.zip"] = _sha256(zpath)
        manifest["data_files"] = n_files
    with open(os.path.join(dest, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=1, sort_keys=True)
    rows = sum(t["rows"] for t in manifest["tables"].values())
    say(f"Backed up {len(manifest['tables'])} tables ({rows:,} rows)" + (f" and {n_files:,} files" if data_dir else "")
        + f" to {dest}")
    if running:
        say(f"Note: {running} check(s) were running. The backup holds them as they stood at that moment; for a "
            "backup to restore from, make it when no check is running.")
    return manifest


# ------------------------------------------------------------------ verify
def read_manifest(src: str) -> Dict[str, Any]:
    path = os.path.join(src, "manifest.json")
    if not os.path.isfile(path):
        raise BackupError(f"{src} is not a QC backup (no manifest.json).")
    with open(path, encoding="utf-8") as f:
        m = json.load(f)
    if m.get("format") != FORMAT:
        raise BackupError(f"{src} is not a QC backup.")
    if int(m.get("format_version", 0)) > FORMAT_VERSION:
        raise BackupError("This backup was made by a newer QC. Update QC, then restore.")
    return m


def verify(src: str) -> Dict[str, Any]:
    """Every file the manifest lists is there with its checksum, and files.zip is a readable zip whose entries
    stay inside the data folder. Returns the manifest."""
    m = read_manifest(src)
    for rel, digest in m["files"].items():
        path = os.path.join(src, *rel.split("/"))
        if not _is_inside(path, src) or not os.path.isfile(path):
            raise BackupError(f"The backup is missing {rel}.")
        if _sha256(path) != digest:
            raise BackupError(f"{rel} doesn't match its checksum: the backup is damaged or was changed.")
    for t in m["tables"].values():
        if t["file"] not in m["files"]:
            raise BackupError(f"The manifest has no checksum for {t['file']}.")
    if "files.zip" in m["files"]:
        with zipfile.ZipFile(os.path.join(src, "files.zip")) as z:
            for name in z.namelist():
                _safe_member(name)
    return m


def _safe_member(name: str) -> str:
    parts = name.replace("\\", "/").split("/")
    if name.startswith(("/", "\\")) or (len(name) > 1 and name[1] == ":") or ".." in parts:
        raise BackupError(f"files.zip has an entry that would land outside the data folder: {name!r}")
    return name


# ------------------------------------------------------------------ restore
async def _database_is_empty(dsn: str) -> bool:
    conn = await asyncpg.connect(dsn)
    try:
        return not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM pg_tables WHERE schemaname = 'public')")
    finally:
        await conn.close()


async def restore(dsn: str, data_dir: Optional[str], src: str, say=print) -> Dict[str, Any]:
    """Restore the backup at src into the (empty) database dsn and, unless data_dir is None, the data folder."""
    from qc6.db import migrate as M
    m = verify(src)
    known = {f for f in os.listdir(M.HERE) if f.endswith(".sql")}
    newer = sorted(set(m["migrations"]) - known)
    if newer:
        raise BackupError("This backup was made by a newer QC (it has migrations this QC doesn't: "
                          + ", ".join(newer[:5]) + "). Update QC, then restore.")
    if data_dir and "files.zip" in m["files"]:
        _check_files_target(src, data_dir)
    created = await M.ensure_database(dsn)
    if not created and not await _database_is_empty(dsn):
        raise BackupError("The database already has tables. Restore goes only into an empty database, so nothing is "
                          "replaced: point QC6_DATABASE_URL at a new database name (it is created), or remove this one "
                          "first.")
    try:
        await M.migrate(dsn, only=set(m["migrations"]))      # the backup's schema
        conn = await asyncpg.connect(dsn)
        try:
            have_tables = set(await _tables(conn))
            unknown = sorted(set(m["tables"]) - have_tables)
            if unknown:
                raise BackupError(f"The backup has a table this QC doesn't know: {unknown[0]}.")
            order = await load_order(conn, m["tables"].keys())
            async with conn.transaction():
                for table in order:
                    t = m["tables"][table]
                    have = set(await _columns(conn, table))
                    missing = [c for c in t["columns"] if c not in have]
                    if missing:
                        raise BackupError(f"Table {table} has no column {missing[0]} in this schema.")
                    raw = gzip.open(os.path.join(src, *t["file"].split("/")), "rb")
                    try:
                        await conn.copy_to_table(table, source=raw, columns=t["columns"], format="csv", header=True)
                    finally:
                        raw.close()
                    got = await conn.fetchval(f"SELECT count(*) FROM {_qi(table)}")
                    if int(got) != int(t["rows"]):
                        raise BackupError(f"Table {table}: {got} rows loaded, the backup has {t['rows']}.")
                await _reset_sequences(conn, m.get("sequences") or {})
        finally:
            await conn.close()
    except BaseException:
        await _undo(dsn, created)                             # nothing half-restored is left behind
        raise
    upgraded = await M.migrate(dsn)                           # what this QC has on top
    files = _restore_files(src, data_dir) if data_dir and "files.zip" in m["files"] else 0
    rows = sum(t["rows"] for t in m["tables"].values())
    say(f"Restored {len(m['tables'])} tables ({rows:,} rows)" + (f" and {files:,} files" if files else "")
        + f" from the backup of {m['created_at']}"
        + (f"; then applied {len(upgraded)} newer migration(s)" if upgraded else "") + ".")
    return {"manifest": m, "upgraded": upgraded, "files": files}


async def _undo(dsn: str, created: bool) -> None:
    """After a failed restore: drop the database restore created, or (it was empty) the tables, sequences and function
    the migrations made in it, so the same restore can be tried again."""
    import urllib.parse
    try:
        if created:
            u = urllib.parse.urlsplit(dsn)
            name = u.path.lstrip("/")
            admin = await asyncpg.connect(urllib.parse.urlunsplit((u.scheme, u.netloc, "/postgres", u.query, "")))
            try:
                await admin.execute(f"DROP DATABASE IF EXISTS {_qi(name)}")
            finally:
                await admin.close()
            return
        conn = await asyncpg.connect(dsn)
        try:
            async with conn.transaction():
                for r in await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"):
                    await conn.execute(f"DROP TABLE IF EXISTS {_qi(r['tablename'])} CASCADE")
                for r in await conn.fetch("SELECT p.oid::regprocedure::text AS f FROM pg_proc p JOIN pg_namespace n "
                                          "ON n.oid = p.pronamespace WHERE n.nspname = 'public' AND p.prokind = 'f' "
                                          "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid "
                                          "AND d.deptype = 'e')"):
                    await conn.execute(f"DROP FUNCTION IF EXISTS {r['f']} CASCADE")
        finally:
            await conn.close()
    except Exception:                                  # noqa: BLE001 - the restore's own error is the one to show
        pass


async def _reset_sequences(conn, recorded: Dict[str, int]) -> None:
    """Each id sequence continues where it stood at the backup, and in any case after the largest id restored: an id
    used before (by a row since deleted, say a fix someone was sent) is never given to a new row."""
    rows = await conn.fetch(
        "SELECT c.relname AS tbl, a.attname AS col, pg_get_serial_sequence(quote_ident(c.relname), a.attname) AS seq "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public' "
        "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped WHERE c.relkind = 'r'")
    for r in rows:
        if not r["seq"]:
            continue
        top = await conn.fetchval(f"SELECT max({_qi(r['col'])}) FROM {_qi(r['tbl'])}")
        at = max(int(top or 0), int(recorded.get(r["seq"].split(".", 1)[-1], 0)))
        if at <= 0:
            await conn.execute("SELECT setval($1, 1, false)", r["seq"])
        else:
            await conn.execute("SELECT setval($1, $2, true)", r["seq"], at)


def _check_files_target(src: str, data_dir: str) -> None:
    """Nothing in the data folder is overwritten, and its key is the backup's (or there is none yet)."""
    with zipfile.ZipFile(os.path.join(src, "files.zip")) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        for name in names:
            _safe_member(name)
        if "secret.key" in names and os.path.isfile(os.path.join(data_dir, "secret.key")):
            with open(os.path.join(data_dir, "secret.key"), "rb") as f:
                if f.read() != z.read("secret.key"):
                    raise BackupError("The data folder has a different secret.key from the backup's. With it, the "
                                      "restored saved passwords couldn't be read. Restore into an empty data folder.")
        clash = [n for n in names if n != "secret.key" and os.path.exists(os.path.join(data_dir, *n.split("/")))]
        if clash:
            raise BackupError(f"The data folder already has {clash[0]} (and {len(clash) - 1} more). Restore into an "
                              "empty data folder so nothing is overwritten.")


def _restore_files(src: str, data_dir: str) -> int:
    n = 0
    with zipfile.ZipFile(os.path.join(src, "files.zip")) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            name = _safe_member(info.filename)
            out = os.path.join(data_dir, *name.split("/"))
            if not _is_inside(out, data_dir):
                raise BackupError(f"files.zip has an entry outside the data folder: {name!r}")
            if os.path.exists(out):                     # secret.key, checked to be the same
                continue
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with z.open(info) as a, open(out, "wb") as b:
                shutil.copyfileobj(a, b, CHUNK)
            n += 1
    return n


def default_folder(base: str) -> str:
    return os.path.join(base, "qc6-backup-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S"))


__all__ = ["BackupError", "backup", "restore", "verify", "load_order", "default_folder"]
