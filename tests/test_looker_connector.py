"""The Looker Studio connector (looker/Code.gs) describes the same columns, in the same order, as the feed writes."""
import json
import pathlib
import re

from qc6 import feed

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _tables():
    src = (ROOT / "looker" / "Code.gs").read_text()
    out = {}
    for name in feed.FILES:
        m = re.search(name + r": \[(.*?)\n  \]", src, re.S)
        assert m, name
        out[name] = re.findall(r"\['([a-z_]+)',", m.group(1))
    return out


def _feed_headers():
    """The header row each feed file writes, read from qc6/feed.py."""
    src = (ROOT / "qc6" / "feed.py").read_text()
    heads = re.findall(r'yield _csv\(\[\[("[a-z_]+"(?:, *\n? *"[a-z_]+")*)\]\]\)', src)
    return [re.findall(r'"([a-z_]+)"', h) for h in heads]


def test_connector_columns_match_feed():
    t = _tables()
    heads = _feed_headers()
    assert [t[n] for n in feed.FILES] == heads


def test_manifest_and_link_pattern():
    m = json.loads((ROOT / "looker" / "appsscript.json").read_text())
    assert m["dataStudio"]["authType"] == ["NONE"]
    assert m["oauthScopes"] == ["https://www.googleapis.com/auth/script.external_request"]
    src = (ROOT / "looker" / "Code.gs").read_text()
    pat = re.search(r"var FEED_RE = /(.*)/;", src).group(1).replace(r"\/", "/")
    ok = re.compile(pat)
    assert ok.match("https://qc.example.com/api/v2/feed/qcf_AbCdEf0123456789_-xyzAbCdEf0123456/checks.csv")
    assert ok.match("https://qc.example.com/sub/api/v2/feed/qcf_abcdefgh12/segments.csv")
    assert not ok.match("https://qc.example.com/api/v2/feed/qcf_abc/checks.csv")
    assert not ok.match("https://qc.example.com/api/v2/feed/qcf_abcdefgh12/other.csv")
    assert not ok.match("javascript:alert(1)//api/v2/feed/qcf_abcdefgh12/checks.csv")
