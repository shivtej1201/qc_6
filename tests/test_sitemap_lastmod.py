"""<lastmod> accuracy (P2): the W3C Datetime forms sitemaps.org names, including the short YYYY and YYYY-MM forms, are
valid; malformed or impossible values are not (SITEMAP_FORMAT_INVALID evidence, as before). Missing and future values
are counted per file as evidence only: <lastmod> is optional, and a future date is still a valid date, so neither
raises a finding and no rule, severity or score changes.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine"))
from qcv5.crawler.sitemap_extractor import (LASTMOD_FUTURE_GRACE_S, SitemapExtractor, format_issues,  # noqa: E402
                                            lastmod_ok, lastmod_stats, lastmod_when)
from qc6 import sitemap_audit  # noqa: E402

NS = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'


@pytest.mark.parametrize("v", ["2026", "2026-12", "2026-12-01", "2024-02-29", "2026-12-01T10:00Z", "2026-12-01T10:00:00Z",
                               "2026-12-01T10:00:00+05:30", "2026-12-01T10:00:00.123-08:00", "2026-12-01T23:59:59+14:00",
                               "1999-01"])
def test_w3c_forms_are_valid(v):
    assert lastmod_ok(v)


@pytest.mark.parametrize("v", ["", "yesterday", "01/12/2026", "26-12-01", "2026-1", "2026-13", "2026-00", "0000",
                               "2023-02-29", "2026-12-32", "2026-12-01T10:00", "2026-12-01T10:00:00",   # time needs a zone
                               "2026-12-01T24:00Z", "2026-12-01T10:60Z", "2026-12-01T10:00:61Z",
                               "2026-12-01T10:00+24:00", "2026-12-01T10:00+05:60", "2026-12-01 10:00Z", "2026-12-01Z",
                               " 2026-12-01", "2026-12-01T10Z"])
def test_malformed_or_impossible_values_are_not(v):
    assert not lastmod_ok(v)


def test_the_moment_a_value_means():
    assert lastmod_when("2026") == datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert lastmod_when("2026-07") == datetime(2026, 7, 1, tzinfo=timezone.utc)
    assert lastmod_when("2026-07-04T10:00:00+05:30") == datetime(2026, 7, 4, 4, 30, tzinfo=timezone.utc)
    assert lastmod_when("2026-07-04T10:00-02:00") == datetime(2026, 7, 4, 12, 0, tzinfo=timezone.utc)
    assert lastmod_when("nope") is None


def parse(entries):
    xml = (f'<urlset {NS}>' + "".join(f"<url><loc>https://s.example/{i}</loc>" + (f"<lastmod>{lm}</lastmod>" if lm else "")
                                      + "</url>" for i, lm in enumerate(entries)) + "</urlset>").encode()
    r = SitemapExtractor(allow_local=True, use_browser_fallback=False).parse_sitemap_xml(xml, "https://s.example/sm.xml")
    return r, format_issues(r["format"], "urlset", len(r["urls"])), lastmod_stats(r["format"])


def test_short_forms_no_longer_raise_format_notes():
    _, issues, stats = parse(["2026", "2026-11", "2026-11-30", "2026-11-30T08:00:00Z"])
    assert issues == [] and stats == {"missing": 0, "invalid": 0, "future": 0}


def test_missing_and_future_are_counted_but_raise_nothing():
    now = datetime.now(timezone.utc)
    soon = (now + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")              # within a day: clocks and zones
    later = (now + timedelta(seconds=LASTMOD_FUTURE_GRACE_S + 7200)).strftime("%Y-%m-%dT%H:%M:%SZ")
    _, issues, stats = parse(["", "", soon, later, "2099", "2026-01-01"])
    assert stats == {"missing": 2, "invalid": 0, "future": 2}
    assert issues == []                                                            # no format note: no finding
    rec = {"files": [{"url": "https://s.example/sm.xml", "outcome": "ok", "urls": 6, "size_bytes": 500, "duplicates": 0,
                      "format_issues": issues, "lastmod": stats}], "cut": False}
    assert sitemap_audit.findings(rec) == []


def test_malformed_values_still_raise_the_format_note_and_are_counted():
    _, issues, stats = parse(["2026-13", "yesterday", "2026-12-01T10:00", "2026-12"])
    assert issues == ["3 <lastmod> values are not W3C dates"] and stats["invalid"] == 3
    rec = {"files": [{"url": "https://s.example/sm.xml", "outcome": "ok", "urls": 4, "size_bytes": 300, "duplicates": 0,
                      "format_issues": issues}], "cut": False}
    assert [r for r, *_ in sitemap_audit.findings(rec)] == ["SITEMAP_FORMAT_INVALID"]


def test_the_file_record_keeps_the_counts_and_older_records_have_none():
    res = {"sitemap_sources": [{"sitemap_url": "https://s.example/sm.xml", "status": "PARSED", "classification": "VALID",
                                "urls_found": 3, "lastmod": {"missing": 1, "invalid": 0, "future": 2}},
                               {"sitemap_url": "https://s.example/old.xml", "status": "PARSED", "classification": "VALID",
                                "urls_found": 1}]}
    files = sitemap_audit.file_records(res)["files"]
    assert files[0]["lastmod"] == {"missing": 1, "invalid": 0, "future": 2} and files[1]["lastmod"] is None


def test_the_rules_without_a_v6_producer_stay_without_one():
    """SITEMAP_LASTMOD_* keep their catalogue entries (V5 imports) and no V6 code raises them."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    # catalogues that name every rule without raising any: rules.py, v5_map.py, and ruleset_refs.py (the owner's
    # ruleset IDs per rule, shown in the data workbook's rule reference)
    tables = ("rules.py", "v5_map.py", "rule_checkers.py", "analysis.py", "ruleset_refs.py")
    raised = [p for p in (root / "qc6").rglob("*.py") if p.name not in tables
              and "SITEMAP_LASTMOD_" in p.read_text(encoding="utf-8")]
    assert raised == []
