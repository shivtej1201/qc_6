"""The analyst sheets 20-24 of the detailed SEO data workbook (qc6.workbook_analysis).

Units on a small controlled dataset: Pareto order and the 80 % cut, findings kept apart from pages, a shared-value
fix is Confirmed and a template / folder / whole-check concentration is Inferred (and only at 80 % and 5 pages),
every page in exactly one coverage state (a checker error, a spot check, a removed page, a page without an answer
are never passes), and the reconciliation reports a difference. The sheets of a real check are tested in
test_data_workbook (sheets 20-24, with its check on the neutral fixture shop)."""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(__file__))
os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

import pytest  # noqa: E402

from qc6 import workbook_analysis as WA  # noqa: E402
from qc6.domain.rules import RULES  # noqa: E402

BASE = "https://shop.example.test"


class FakeData:
    """The parts of qc6.data_workbook._Data the analyst sheets read: the spilled findings (f) and pages (pg)."""

    def __init__(self, pages, findings, fixes=None):
        self.sp = sqlite3.connect(":memory:")
        self.sp.executescript("""CREATE TABLE f (page_url TEXT, rule TEXT, subject TEXT, severity TEXT, fix_id INTEGER, value TEXT);
                                 CREATE TABLE pg (url TEXT PRIMARY KEY, http_status INTEGER, final_url TEXT, title TEXT, template TEXT);""")
        self.sp.executemany("INSERT INTO pg VALUES (?, ?, '', '', ?)", pages)
        self.sp.executemany("INSERT INTO f VALUES (?, ?, ?, ?, ?, '')", findings)
        self.fixes = fixes or {}
        self.rules = RULES
        self.fix_of_rule = {}
        self.universe = len(pages)
        self.cov = None
        self.job = "RUN1"

    def cov_has(self, _table):
        return False

    def recommendation(self, rule, fix_id=None):
        return f"fix {rule}"


def pages(n, tpl="Product", folder="p", status=200):
    return [(f"{BASE}/{folder}/{i}", status, tpl) for i in range(n)]


# ------------------------------------------------------------------ units
def test_share_is_blank_when_nothing_to_divide_by():
    assert WA.pct(0, 0) is None and WA.pct(1, 3) == 33.3 and WA.pct(3, 3) == 100.0


@pytest.mark.parametrize("url,want", [(f"{BASE}/", "/"), (f"{BASE}/about", "/"), (f"{BASE}/blog/", "/blog/"),
                                      (f"{BASE}/blog/a/b?x=1", "/blog/"), (BASE, "/")])
def test_folder_is_the_first_path_segment(url, want):
    assert WA.folder(url) == want


def test_pareto_orders_by_findings_and_marks_the_first_80_percent():
    ps = pages(4)
    f = ([(ps[0][0], "SCHEMA_RECOMMENDED_MISSING", f"p{i}", "low", 1) for i in range(6)]       # 6 findings, 1 page
         + [(p[0], "TITLE_TOO_SHORT", "", "low", 2) for p in ps[:2]]                              # 2 findings, 2 pages
         + [(ps[0][0], "H1_EMPTY", "", "medium", 3), (f"{BASE}/robots.txt", "ROBOTS_TXT_SITEMAP", "", "low", 4)])
    d = FakeData(ps, f)
    got = WA.pareto(d)
    assert [r["rule"] for r in got] == ["SCHEMA_RECOMMENDED_MISSING", "TITLE_TOO_SHORT", "H1_EMPTY", "ROBOTS_TXT_SITEMAP"]
    top = got[0]
    assert (top["findings"], top["pages"], top["share"], top["cum"]) == (6, 1, 60.0, 60.0)
    assert got[1]["cum"] == 80.0 and got[-1]["cum"] == 100.0
    assert [r["vital"] for r in got] == [True, True, False, False]      # 60 % before the 2nd: needed to reach 80 %
    row = list(WA.pareto_rows(d, got))[-1]
    assert row[WA.PARETO_HEADER.index("Addresses affected")] == 1
    assert row[WA.PARETO_HEADER.index("Share of pages in the check (%)")] == 0.0   # robots.txt isn't a page
    tie = WA.pareto(FakeData(ps, [(ps[0][0], "TITLE_TOO_SHORT", "", "low", 1), (ps[0][0], "H1_EMPTY", "", "low", 2)]))
    assert [r["rule"] for r in tie] == ["H1_EMPTY", "TITLE_TOO_SHORT"]   # a tie: by rule ID, the same every time


def test_a_shared_value_is_confirmed_a_concentration_is_inferred():
    ps = pages(10, "Product", "p") + pages(5, "Article", "blog") + pages(5, "Article", "news")
    product = [p[0] for p in ps[:10]]
    f = ([(u, "BROKEN_LINK", f"{BASE}/gone", "high", 7) for u in product[:3]]                   # one broken address
         + [(u, "TITLE_TOO_SHORT", "", "low", 8) for u in product[:8]]                             # 8 of 10 products
         + [(u, "H1_EMPTY", "", "low", 9) for u in product[:7]])                                   # 7 of 10: under 80 %
    fixes = {7: {"rule": "BROKEN_LINK", "scope": "subject", "subject": f"{BASE}/gone", "title": "", "example_url": None},
             8: {"rule": "TITLE_TOO_SHORT", "scope": "template", "subject": "Product", "title": ""},   # grouped by
             # template, not by a shared value: a likely cause at most
             9: {"rule": "H1_EMPTY", "scope": "template", "subject": "", "title": ""}}
    out = [dict(zip(WA.ROOT_HEADER, r)) for r in WA.root_rows(FakeData(ps, f, fixes))]
    assert out[0]["Basis"] == WA.CONFIRMED and out[0]["Rule ID"] == "BROKEN_LINK"
    assert out[0]["Cause"] == f"{BASE}/gone" and out[0]["Pages affected"] == 3 and out[0]["Findings"] == 3
    assert [r["Rule ID"] for r in out if r["Basis"] == WA.CONFIRMED] == ["BROKEN_LINK"]
    inferred = [(r["Rule ID"], r["Cause kind"], r["Cause"]) for r in out if r["Basis"] == WA.INFERRED]
    assert ("TITLE_TOO_SHORT", "Template", "Product") in inferred and ("TITLE_TOO_SHORT", "Folder", "/p/") in inferred
    assert not any(r[0] == "H1_EMPTY" for r in inferred)                 # 70 %: no cause is claimed
    assert all(r["Basis"] in (WA.CONFIRMED, WA.INFERRED) for r in out)
    assert all("not proven" in r["Evidence"] for r in out if r["Basis"] == WA.INFERRED)


def test_a_small_group_or_a_one_page_value_claims_no_cause():
    ps = pages(4, "Product") + pages(20, "Article", "blog")
    f = [(p[0], "TITLE_TOO_SHORT", "", "low", 1) for p in ps[:4]] + [(ps[0][0], "BROKEN_LINK", f"{BASE}/x", "high", 2)]
    fixes = {2: {"rule": "BROKEN_LINK", "scope": "subject", "subject": f"{BASE}/x", "title": ""}}
    assert list(WA.root_rows(FakeData(ps, f, fixes))) == []              # 4 of 4 pages: under 5; one page: no sharing


def test_on_nearly_every_page_it_is_the_whole_check_once():
    ps = pages(6, "Product", "p") + pages(6, "Article", "blog")
    f = [(p[0], "TITLE_TOO_SHORT", "", "low", 1) for p in ps]
    out = [dict(zip(WA.ROOT_HEADER, r)) for r in WA.root_rows(FakeData(ps, f))]
    assert [(r["Cause kind"], r["Basis"], r["Pages affected"]) for r in out] == [("Whole check", WA.INFERRED, 12)]


def _record(modes=None, listed=None, outcomes=None, **meta):
    base = {"whole": True, "spot": False, "pages_without_answer": 0, "images": True, "checker_errors": {},
            "relations": 99, "rules": 99, "pages": 0}
    return {"meta": {**base, **meta}, "modes": modes or {}, "listed": listed or {}, "outcomes": outcomes or {}}


def _cov(d, rec, rule):
    row = next(r for r in WA.coverage(d, rec) if r["rule"] == rule)
    if row["how"] == "page by page":
        states = ("passed", "failed", "not_checked", "no_answer", "na", "error")
        assert sum(row[k] for k in states) == row["eligible"], row          # every page in exactly one state
        assert row["checked"] == row["passed"] + row["failed"]
    return row


def test_every_page_is_in_one_coverage_state_and_not_checked_is_never_passed():
    ps = pages(6)
    u = [p[0] for p in ps]
    d = FakeData(ps, [(u[0], "TITLE_TOO_SHORT", "", "low", 1)])
    rec = _record(modes={"TITLE_TOO_SHORT": "except", "H1_EMPTY": "only", "DEEP_PAGE": "none"},
                  listed={"TITLE_TOO_SHORT": {u[5]}, "H1_EMPTY": {u[1], u[2]}},
                  outcomes={u[3]: "removed", u[4]: "checks_incomplete"})
    t = _cov(d, rec, "TITLE_TOO_SHORT")
    assert (t["failed"], t["na"], t["no_answer"], t["not_checked"], t["passed"]) == (1, 1, 1, 1, 2)
    assert t["coverage"] == 60.0                                          # 3 checked of 5 applicable
    h = _cov(d, rec, "H1_EMPTY")
    assert (h["passed"], h["not_checked"]) == (2, 2)                     # pages 0 and 5 weren't in its list
    deep = _cov(d, rec, "DEEP_PAGE")
    assert deep["passed"] == 0 and deep["not_checked"] == 4 and "judged no page" in deep["note"]
    assert _cov(d, rec, "CANONICAL_MISSING")["passed"] == 4               # no entry: judged on every page


def test_a_checker_error_a_spot_check_and_an_old_check_pass_nothing():
    from qc6.domain.rule_checkers import RULE_CHECKER
    ps = pages(5)
    d = FakeData(ps, [])
    err = _cov(d, _record(checker_errors={RULE_CHECKER["TITLE_TOO_SHORT"]: "exception"}), "TITLE_TOO_SHORT")
    assert (err["passed"], err["error"]) == (0, 5) and "failed in this check" in err["note"]
    spot = _cov(d, _record(spot=True), "TITLE_DUPLICATE")                  # compares the whole site
    assert (spot["passed"], spot["not_checked"]) == (0, 5) and "spot check" in spot["note"]
    cut = _cov(d, _record(whole=False), "TITLE_DUPLICATE")
    assert cut["passed"] == 0 and "limits cut" in cut["note"]
    from qc6 import seo_status as SS
    newer = next(iter(SS.RULES_SINCE))
    assert _cov(d, _record(rules=0), newer)["passed"] == 0
    imgs = next(r for r in sorted(__import__("qc6.domain.rule_checkers", fromlist=["x"]).IMAGE_AUDIT_RULES)
                if r in RULE_CHECKER)
    assert _cov(d, _record(images=False), imgs)["passed"] == 0


def test_host_rules_are_listed_with_findings_only():
    ps = pages(3)
    d = FakeData(ps, [(f"{BASE}/robots.txt", "ROBOTS_TXT_SITEMAP", "", "low", 1)])
    r = _cov(d, _record(), "ROBOTS_TXT_SITEMAP")
    assert r["how"] == "for the site" and r["findings"] == 1
    row = next(x for x in WA.coverage_rows(d, WA.coverage(d, _record())) if x[0] == "ROBOTS_TXT_SITEMAP")
    assert row[WA.COVER_HEADER.index("Passed")] is None                   # blank, never a number of passes


def test_no_record_no_coverage():
    assert WA.coverage(FakeData(pages(2), []), None) == []


def test_reconciliation_reports_a_difference():
    ps = pages(3)
    d = FakeData(ps, [(ps[0][0], "TITLE_TOO_SHORT", "", "low", 1)])
    db = {"pages": 4, "findings": 1, "fixes": 1, "finding_addresses": 1, "pages_with_findings": 1}
    got = {r[0]: r for r in WA.recon_rows(d, db, {"pages": 3, "seo": 1, "fixes": 1}, 1, WA.pareto(d), None)}
    assert got["Pages in the check"][3] == "Differs" and "changed while" in got["Pages in the check"][5]
    assert got["Findings"][3] == "Matches" and got["Page record"][3] == "Not compared"
