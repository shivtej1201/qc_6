"""Phase 4.3 / roadmap L1: one database default everywhere, .env.example kept honest, and the .env loader.

The app default was 127.0.0.1:5433 while the launcher, README, CI and docker compose all use 5432: running the API,
the worker or a script directly (not through start.sh / start.bat) quietly pointed at the wrong port."""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_database_default_is_5432_without_any_setting():
    env = {k: v for k, v in os.environ.items() if not k.startswith("QC6_")}
    env["QC6_ENV_FILE"] = "none"                       # a developer's own .env must not change this answer
    out = subprocess.run([sys.executable, "-c", "from qc6.settings import settings; print(settings.database_url)"],
                         cwd=ROOT, env={**env, "PYTHONPATH": os.pathsep.join([ROOT, os.path.join(ROOT, "engine")])},
                         capture_output=True, text=True, check=True).stdout.strip()
    assert out == "postgresql://postgres@127.0.0.1:5432/qc6"


def test_launcher_discovery_uses_the_same_port():
    from qc6.db import find_server
    assert find_server.PORT == 5432 or os.environ.get("QC6_DB_PORT")


def _example():
    pairs = {}
    for line in open(os.path.join(ROOT, ".env.example"), encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#"):
            k, _, v = line.partition("=")
            pairs[k] = v
    return pairs


def _code():
    text = []
    for d in ("qc6", "tests"):
        for root, _, files in os.walk(os.path.join(ROOT, d)):
            for f in files:
                if f.endswith(".py") and f != "test_local_config.py":
                    text.append(open(os.path.join(root, f), encoding="utf-8").read())
    return "\n".join(text)


def test_env_example_names_only_variables_the_code_reads():
    code = _code()
    for k in _example():
        short = k[len("QC6_"):]
        assert re.search(rf'["\']({re.escape(k)}|{re.escape(short)})["\']', code), f"{k} is not read anywhere"


def test_env_example_carries_no_secrets_and_matches_the_defaults():
    ex = _example()
    for k, v in ex.items():
        if any(w in k for w in ("PASSWORD", "SECRET", "KEY", "TOKEN")):
            assert v == "", f"{k} must be empty in the example"
    assert ex["QC6_DATABASE_URL"] == "postgresql://postgres@127.0.0.1:5432/qc6"
    assert ex["QC6_PORT"] == "8003" and ex["QC6_AUTH"] == "dev"


def test_filled_in_copies_are_git_ignored():
    lines = open(os.path.join(ROOT, ".gitignore"), encoding="utf-8").read().split()
    assert ".env" in lines and ".env.*" in lines and "!.env.example" in lines


# ------------------------------------------------------------------ the .env loader (qc6/envfile.py)
def _run(tmp_path, env_text, code, extra_env=None):
    f = tmp_path / ".env"
    f.write_bytes(env_text.encode("utf-8"))
    env = {k: v for k, v in os.environ.items() if not k.startswith("QC6_") and k != "PORT"}
    env.update({"QC6_ENV_FILE": str(f), "PYTHONPATH": os.pathsep.join([ROOT, os.path.join(ROOT, "engine")])})
    env.update(extra_env or {})
    return subprocess.run([sys.executable, "-c", code], cwd=str(tmp_path), env=env, capture_output=True, text=True)


def test_env_file_fills_settings_for_every_entry_point(tmp_path):
    r = _run(tmp_path, "QC6_DATABASE_URL=postgresql://dev@127.0.0.1:5432/mine\nQC6_DATA_DIR=" + str(tmp_path / "d") + "\n",
             "from qc6.settings import settings; print(settings.database_url); print(settings.data_dir)")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["postgresql://dev@127.0.0.1:5432/mine", str(tmp_path / "d")]


def test_shell_wins_and_blanks_change_nothing(tmp_path):
    text = "QC6_DATABASE_URL=postgresql://file@127.0.0.1:5432/f\nQC6_DATA_DIR=\nQC6_SECRET_KEY=\nQC6_PORT=9100\n"
    r = _run(tmp_path, text, "import os, qc6; from qc6.settings import settings; print(settings.database_url); "
                             "print('QC6_DATA_DIR' in os.environ, 'QC6_SECRET_KEY' in os.environ, os.environ['QC6_PORT'])",
             {"QC6_DATABASE_URL": "postgresql://shell@127.0.0.1:5432/s"})
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["postgresql://shell@127.0.0.1:5432/s", "False", "False", "9100"]


def test_only_qc6_names_are_taken_and_the_format_is_forgiving():
    from qc6 import envfile
    text = ("\ufeff# comment\r\nexport QC6_AUTH=local\r\nPATH=/evil\r\nLD_PRELOAD=x.so\r\nQC6_DB_PASSWORD='p@ss#word'\r\n"
            "QC6_SMTP_FROM=\"QC <qc@example.org>\"\r\nPORT=8010\r\nnot a line\r\nqc6_lower=1\r\n")
    assert envfile.parse(text) == {"QC6_AUTH": "local", "QC6_DB_PASSWORD": "p@ss#word",
                                   "QC6_SMTP_FROM": "QC <qc@example.org>", "PORT": "8010"}


def test_tests_and_none_read_no_file(tmp_path):
    assert os.environ.get("QC6_ENV_FILE") == "none"                       # set by conftest for every test run
    r = _run(tmp_path, "QC6_AUTH=local\n", "import os, qc6; print(os.environ.get('QC6_AUTH'))", {"QC6_ENV_FILE": "none"})
    assert r.stdout.strip() == "None"


def test_a_dotenv_with_qc6_names_does_not_break_the_crawl_engine(tmp_path):
    """The engine's settings also read ./.env; before L1 an unknown QC6_* line there stopped every crawl from starting."""
    (tmp_path / ".env").write_text("QC6_AUTH=dev\nQC6_PORT=8003\nHTTP_CONCURRENCY=7\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("QC6_")}
    r = subprocess.run([sys.executable, "-c", "from qcv5.core.config import settings; print(settings.HTTP_CONCURRENCY)"],
                       cwd=str(tmp_path), env={**env, "PYTHONPATH": os.path.join(ROOT, "engine")}, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "7"                                       # the engine's own settings still come from it
