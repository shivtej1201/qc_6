"""GET /api/v2/health (readiness for monitors, no sign-in) and the log files on disk (qc6.logs)."""
import logging
import os

import pytest

from qc6 import logs


# ------------------------------------------------------------------ secrets never reach a log file
@pytest.mark.parametrize("text, secret", [
    ("connecting to postgresql://postgres:s3cr3t-pw@db.example.test:5432/qc6", "s3cr3t-pw"),
    ("smtp://mailer:Very$ecret1@mail.example.test:587", "Very$ecret1"),
    ("headers {'Authorization': 'Bearer abc.def.ghi123'}", "abc.def.ghi123"),
    ("Authorization: Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
    ("sent bearer tok_live_99887766", "tok_live_99887766"),
    ('payload {"password": "hunter22", "email": "a@b.test"}', "hunter22"),
    ("GET /cb?access_token=zzTOKENzz&x=1", "zzTOKENzz"),
    ("QC6_SECRET_KEY=kkkkeyyyy", "kkkkeyyyy"),
    ("api_key: AKIA1234567890", "AKIA1234567890"),
    ("Cookie: qc6_session=sess-abcdef", "sess-abcdef"),
])
def test_redact_masks_each_kind_of_secret(text, secret):
    out = logs.redact(text)
    assert secret not in out and "***" in out, out


@pytest.mark.parametrize("text", [
    "crawling https://www.example.test:8443/products?page=2",
    "run 42 finished: 10,000 pages, 3 tokens of work left",
    "worker w-1 took check 7",
])
def test_redact_leaves_ordinary_lines_alone(text):
    assert logs.redact(text) == text


# ------------------------------------------------------------------ the file
@pytest.fixture
def clean_logging(monkeypatch, tmp_path):
    """Root and uvicorn loggers exactly as they were after each test; files on, in a folder of the test's own."""
    root = logging.getLogger()
    saved = (list(root.handlers), root.level)
    extra = {n: list(logging.getLogger(n).handlers) for n in logs.EXTRA_LOGGERS}
    monkeypatch.setenv("QC6_LOG_FILES", "1")
    monkeypatch.setenv("QC6_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.delenv("QC6_LOG", raising=False)
    yield tmp_path / "logs"
    for h in root.handlers[:]:
        if h not in saved[0]:
            root.removeHandler(h)
            h.close()
    root.setLevel(saved[1])
    for n, hs in extra.items():
        lg = logging.getLogger(n)
        for h in lg.handlers[:]:
            if h not in hs:
                lg.removeHandler(h)


def _flush():
    for h in logging.getLogger().handlers:
        h.flush()


def test_the_file_gets_info_lines_with_request_id_and_masked_secrets(clean_logging):
    path = logs.setup_file_logging("api")
    assert path == str(clean_logging / "api.log")
    token = logs.REQUEST_ID.set("req-123")
    try:
        logging.getLogger("qc6.test").info("connected to postgresql://postgres:pw-in-dsn@h.example.test/qc6")
        try:
            raise RuntimeError("login failed for password=pw-in-trace")
        except RuntimeError:
            logging.getLogger("qc6.test").exception("request failed")
    finally:
        logs.REQUEST_ID.reset(token)
    _flush()
    text = open(path, encoding="utf-8").read()
    assert "INFO qc6.test [req-123] connected to postgresql://postgres:***@h.example.test/qc6" in text
    assert "Traceback" in text and "RuntimeError" in text            # the crash trace is kept ...
    assert "pw-in-dsn" not in text and "pw-in-trace" not in text      # ... without the secrets


def test_set_up_twice_adds_one_file_and_the_console_keeps_warnings(clean_logging, capsys):
    root = logging.getLogger()
    for h in root.handlers[:]:               # as under uvicorn: the root logger has no handlers of its own
        root.removeHandler(h)
    p1 = logs.setup_file_logging("api")
    p2 = logs.setup_file_logging("api")
    assert p1 == p2
    assert sum(getattr(h, "qc6_path", None) == p1 for h in root.handlers) == 1
    logging.getLogger("qc6.test").info("only in the file")
    logging.getLogger("qc6.test").warning("in the file and on the console")
    _flush()
    err = capsys.readouterr().err
    assert "in the file and on the console" in err and "only in the file" not in err
    text = open(p1, encoding="utf-8").read()
    assert "only in the file" in text and "in the file and on the console" in text


def test_the_file_rotates_and_keeps_a_bounded_number(clean_logging, monkeypatch):
    monkeypatch.setattr(logs, "MAX_BYTES", 2_000)
    monkeypatch.setattr(logs, "BACKUPS", 2)
    path = logs.setup_file_logging("worker-w-1")
    for i in range(300):
        logging.getLogger("qc6.test").info("line %d %s", i, "x" * 60)
    _flush()
    names = sorted(os.listdir(clean_logging))
    assert names == ["worker-w-1.log", "worker-w-1.log.1", "worker-w-1.log.2"], names
    assert os.path.getsize(path) <= 2_200


def test_component_names_cant_leave_the_folder(clean_logging):
    path = logs.setup_file_logging("worker-../../etc/x y")
    assert os.path.dirname(path) == str(clean_logging)
    assert os.path.basename(path) == "worker-.._.._etc_x_y.log"


def test_files_off_and_unwritable_folder(clean_logging, monkeypatch, tmp_path):
    monkeypatch.setenv("QC6_LOG_FILES", "0")
    assert logs.setup_file_logging("api") is None
    monkeypatch.setenv("QC6_LOG_FILES", "1")
    blocker = tmp_path / "a-file"
    blocker.write_text("not a folder")
    monkeypatch.setenv("QC6_LOG_DIR", str(blocker / "logs"))
    assert logs.setup_file_logging("api") is None                    # runs on, console only
    assert not any(getattr(h, "qc6_path", None) for h in logging.getLogger().handlers)


def test_qc6_log_sets_the_level(clean_logging, monkeypatch):
    logging.getLogger().setLevel(logging.DEBUG)      # another part let everything through: the file's level decides
    monkeypatch.setenv("QC6_LOG", "WARNING")
    path = logs.setup_file_logging("api")
    logging.getLogger("qc6.test").info("not written")
    logging.getLogger("qc6.test").warning("written")
    _flush()
    text = open(path, encoding="utf-8").read()
    assert "written" in text and "not written" not in text
    monkeypatch.setenv("QC6_LOG", "nonsense")
    assert logs.level() == logging.INFO


# ------------------------------------------------------------------ GET /api/v2/health
@pytest.fixture
def client(migrated, clean_logging):
    from fastapi.testclient import TestClient
    from qc6.api import app as A
    A._HEALTH.update(at=0.0, body=None)
    with TestClient(A.app) as c:
        yield c, A
    A._HEALTH.update(at=0.0, body=None)


def _fresh(A):
    A._HEALTH.update(at=0.0, body=None)


def test_healthy_server_answers_200_with_the_figures_for_trusted_callers(client):
    c, A = client
    r = c.get("/api/v2/health")
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["status"] in ("ok", "degraded") and b["details_shown"] is True
    assert b["checks"]["database"]["status"] == "ok"
    m = b["checks"]["migrations"]
    assert m["status"] == "ok" and m["applied"] == m["expected"] > 30 and m["missing"] == []
    assert b["checks"]["worker"]["status"] in ("ok", "none") and "total" in b["checks"]["worker"]
    assert b["checks"]["disk"]["free_bytes"] > 0
    assert r.headers["cache-control"] == "no-store"


def test_the_app_writes_its_log_file(client, clean_logging):
    _c, _A = client                                   # the app started: its lifespan set up <data>/logs/api.log
    logging.getLogger("qc6.api").warning("request r-1 failed: smtp://u:mail-pw@mail.example.test")
    _flush()
    text = open(clean_logging / "api.log", encoding="utf-8").read()
    assert "WARNING qc6.api [-] request r-1 failed: smtp://u:***@mail.example.test" in text and "mail-pw" not in text


def test_others_see_only_each_checks_status(client, monkeypatch):
    c, A = client
    monkeypatch.setenv("QC6_AUTH", "local")        # "testclient" is then not a caller QC trusts without sign-in
    _fresh(A)
    b = c.get("/api/v2/health").json()
    assert b["details_shown"] is False
    assert set(b) == {"status", "checks", "checked_at", "details_shown"}
    assert all(set(v) == {"status"} for v in b["checks"].values())


def test_no_address_path_or_credential_in_the_answer(client):
    c, A = client
    from qc6.settings import settings
    _fresh(A)
    text = c.get("/api/v2/health").text
    assert settings.database_url not in text and "postgresql://" not in text
    assert os.path.abspath(settings.data_dir) not in text


def test_database_away_answers_503(client, monkeypatch):
    c, A = client

    async def away():
        raise OSError("connection refused")
    monkeypatch.setattr(A, "get_pool", away)
    _fresh(A)
    r = c.get("/api/v2/health")
    assert r.status_code == 503
    b = r.json()
    assert b["status"] == "unavailable" and b["checks"]["database"]["status"] == "unavailable"
    assert b["checks"]["migrations"]["status"] == "unknown" and b["checks"]["worker"]["status"] == "unknown"


def test_a_migration_not_applied_answers_503(client, monkeypatch, tmp_path):
    c, A = client
    from qc6.db import migrate as M
    here = tmp_path / "migrations"
    here.mkdir()
    for f in os.listdir(M.HERE):
        if f.endswith(".sql"):
            (here / f).write_text("")
    (here / "999_not_applied_yet.sql").write_text("")
    monkeypatch.setattr(M, "HERE", str(here))
    _fresh(A)
    r = c.get("/api/v2/health")
    assert r.status_code == 503
    m = r.json()["checks"]["migrations"]
    assert m["status"] == "behind" and m["missing"] == ["999_not_applied_yet.sql"]


def test_low_disk_and_no_worker_are_degraded_not_down(client, monkeypatch):
    c, A = client
    monkeypatch.setattr(A, "LOW_DISK_BYTES", 1 << 62)

    async def none(pool):
        return {"total": 0, "busy": 0, "idle": 0}
    import qc6.workers.runner as RUN
    monkeypatch.setattr(RUN, "worker_counts", none)
    _fresh(A)
    r = c.get("/api/v2/health")
    assert r.status_code == 200
    b = r.json()
    assert b["status"] == "degraded"
    assert b["checks"]["disk"]["status"] == "low" and b["checks"]["worker"]["status"] == "none"


def test_probes_are_shared_for_two_seconds(client, monkeypatch):
    c, A = client
    calls = []
    real = A._health_probe

    async def counted():
        calls.append(1)
        return await real()
    monkeypatch.setattr(A, "_health_probe", counted)
    _fresh(A)
    for _ in range(5):
        assert c.get("/api/v2/health").status_code == 200
    assert len(calls) == 1
    A._HEALTH["at"] -= A.HEALTH_CACHE_S + 1
    c.get("/api/v2/health")
    assert len(calls) == 2
