"""Phase 3.2: the PDF reports as files. Read back with pypdf (test-only dependency): a real PDF, page N of M and the
running header on every page, the report's own fonts embedded (no Type 3 glyphs), table headers repeated across pages,
long unbroken strings wrapped instead of shrinking the page, the numbers labelled for what they count (C1), and scores
of different formulas never compared (C2/C3). The SEO PDFs are checked through their HTTP routes."""
import asyncio
import io
import os
import re

os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"

from pypdf import PdfReader  # noqa: E402

from qc6 import pdf_style as ST  # noqa: E402
from qc6 import report  # noqa: E402
from qc6.domain import score as S  # noqa: E402
from test_fix_verification import _go  # noqa: E402,F401
from test_report_score import _report_world  # noqa: E402
from test_seo_report import H, world  # noqa: E402,F401
from conftest import migrated, pg_pool  # noqa: E402,F401

LONG = "https://example.test/" + "a" * 420                    # one unbroken 440-character string (V2)


def _pdf(doc: str, page=None) -> bytes:
    return asyncio.run(report.to_pdf(doc, page))


def _read(pdf: bytes):
    assert pdf[:5] == b"%PDF-"
    r = PdfReader(io.BytesIO(pdf))
    return r, [p.extract_text() or "" for p in r.pages]


def _fonts(r) -> list:
    out = []
    for p in r.pages:
        fonts = (p.get("/Resources") or {}).get("/Font") or {}
        for f in fonts.values():
            f = f.get_object()
            out.append((str(f.get("/Subtype")), str(f.get("/BaseFont"))))
    return out


COVERED = set(range(0x20, 0x250)) | {0x2013, 0x2014, 0x2018, 0x2019, 0x201A, 0x201C, 0x201D, 0x201E, 0x2022, 0x2026,
                                       0x2039, 0x203A, 0x20AC, 0x2122, 0x2191, 0x2193, 0x2212, 0x300, 0x301, 0x303, 0x304, 0x308}


def _uncovered(texts):
    """Characters of the PDF's text that the embedded report fonts (Latin and Latin Extended subsets) don't have."""
    return sorted({ch for t in texts for ch in t if ord(ch) not in COVERED and ch not in "\n\r\t"})


def _numbered(texts):
    n = len(texts)
    for i, t in enumerate(texts, 1):
        assert re.search(rf"Page\s*{i}\s*of\s*{n}", t), f"page {i} has no 'Page {i} of {n}'"


def _base(**kw):
    d = {"site": {"name": "Acme", "base_url": "https://acme.test"}, "compare": None, "opps": None, "fixes": [],
         "indexability": None, "run": {"id": 9, "kind": "coverage", "started_at": "2026-12-16T09:00:00+00:00",
                                       "finished_at": "2026-12-16T10:00:00+00:00", "summary": {}}, "explain": None,
         "snapshot": {"run_id": 9, "score": 71.0, "dimensions": {"technical": 80.0, "links": 60.0, "content": 70.0,
                                                                 "performance": 75.0, "security": 65.0}, "formula": S.FORMULA},
         "insights": {"score": {"points": []}, "headlines": [], "page_types": {"items": []}, "journeys": {"items": []},
                      "visits": {}, "time_to_verify": {"count": 0},
                      "backlog": {"by_severity": [{"severity": "high", "open": 3, "pages": 250}], "unowned": 0}}}
    d.update(kw)
    return d


def _fix(i, title="Title too long", how="Shorten the title.", pages=3):
    return {"id": i, "severity": "high", "title": title, "how": how, "pages_affected": pages, "owner": None, "status": "open",
            "counted": None}


# ------------------------------------------------------------------ shared foundation

def test_formats_and_templates():
    assert ST.n(10197) == "10,197" and ST.n(12.5) == "12.5" and ST.n(None) == "—"
    assert ST.when("2026-12-16T09:05:00+00:00") == "16 Dec 2026, 09:05 UTC" and ST.when(None) == "—"
    assert ST.code("CANONICAL_MISSING") == "<span class='code'>CANONICAL_<wbr>MISSING</span>"       # wraps at _ only (V6)
    assert ST.at_least(6667, True) == "<span class='lb'>at least</span>6,667" and ST.at_least(5, False) == "5"
    head, foot = ST.page_templates("<b>A & B</b>", "right", "foot")
    assert "&lt;b&gt;A &amp; B&lt;/b&gt;" in head and "<b>A" not in head                          # escaped
    assert 'class="pageNumber"' in foot and 'class="totalPages"' in foot
    faces = ST.font_faces()
    assert faces.count("@font-face") == len(ST.FONTS) == 6 and "Instrument Sans" in faces and "JetBrains Mono" in faces
    for _, _, name, _ in ST.FONTS:                                                    # shipped with the package
        assert os.path.getsize(os.path.join(ST.FONT_DIR, name)) > 1000
    assert os.path.exists(os.path.join(ST.FONT_DIR, "OFL-InstrumentSans.txt"))
    assert os.path.exists(os.path.join(ST.FONT_DIR, "OFL-JetBrainsMono.txt"))


# ------------------------------------------------------------------ executive summary (sites/{id}/report.pdf)

def test_summary_pdf_structure_header_footer_and_fonts(pg_pool):  # noqa: F811 (pytest fixture imported from another module)
    async def body(pool):
        sid, site, r1, r2, s1, s2 = await _report_world(pool)
        return r1, r2, s2, await report.gather(pool, site)
    r1, r2, s2, d = _go(pg_pool, body)
    doc = report.render_html(d)
    r, texts = _read(_pdf(doc, report.running(d)))
    _numbered(texts)
    for t in texts:
        assert f"Report32 · Site quality report · check #{r2}" in t                       # running header, every page
    allt = "\n".join(texts)
    assert str(round(s2["score"])) in allt and S.FORMULA in allt and "health out of 100" in allt
    for section in ("In short", "Health score by area", "Open fixes", "What the score is made of", "Recommendations"):
        assert section in allt
    fonts = _fonts(r)
    assert not _uncovered(texts), _uncovered(texts)                                    # report text only uses covered glyphs
    assert fonts and not [f for f in fonts if f[0] == "/Type3"], fonts                 # embedded TrueType, no Type 3
    assert any("InstrumentSans" in f[1] for f in fonts)
    # C1: three numbers, three labels; distinct pages come from the check's own findings
    assert "Distinct URLs" in doc and "Pages counted for the score" in doc
    pr = d["problems"]
    assert pr["pages_any_crawled"] == 2 and d["pages_total"] == 3                        # B and C of A, B, C
    assert f"2 of 3</b> pages of check #{r2}" in doc
    assert d["history"]["comparable"] and d["history"]["prev"] == r1


def test_long_unbroken_strings_wrap_instead_of_shrinking_the_page():
    """V2: one 440-character string made Chromium shrink every page. Now it wraps: the body is no wider than the
    printable width (A4 minus the margins), and the PDF's text is not scaled down."""
    from playwright.sync_api import sync_playwright
    fixes = [_fix(i, title=LONG, how=LONG) for i in range(3)]
    doc = report.render_html(_base(fixes=fixes))
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": 688, "height": 1000})        # 182 mm = 210 mm - 2 x 14 mm, at 96 dpi
            pg.emulate_media(media="print")
            pg.set_content(doc)
            assert pg.evaluate("document.documentElement.scrollWidth") <= 688
        finally:
            b.close()
    r, texts = _read(_pdf(doc, ST.page_templates("Acme", "r", "f")))
    _numbered(texts)
    assert "aaaaaaaaaa" in "".join(texts)                                             # the string is there, wrapped


def test_table_headers_repeat_on_every_page():
    fixes = [_fix(i, title=f"Problem number {i}", how="Do the thing that fixes it. " * 4) for i in range(90)]
    r, texts = _read(_pdf(report.render_html(_base(fixes=fixes)), ST.page_templates("Acme", "r", "f")))
    with_rows = [t for t in texts if re.search(r"Problem number \d+", t)]
    assert len(with_rows) >= 3
    # thead repeated (V3). Compared without spaces and with any apostrophe: how text extraction spaces letter-spaced
    # capitals (and which apostrophe it reports) depends on the pypdf version and the fonts installed (pypdf 7 on the
    # CI runner differs from a local run), not on the PDF.
    def flat(t):
        return re.sub(r"\s+", "", re.sub("[’ʼ′`´]", "'", t)).upper()
    missing = [t[:300] for t in with_rows if "WHAT'SWRONG" not in flat(t)]
    assert not missing, missing


def test_history_and_trend_never_compare_formulas():
    pts = [{"run_id": 7, "score": 52.0, "formula": "qcv6-health-1.0", "at": "2026-11-01T00:00:00+00:00"},
           {"run_id": 8, "score": 60.0, "formula": S.FORMULA, "at": "2026-12-01T00:00:00+00:00"},
           {"run_id": 9, "score": 71.0, "formula": S.FORMULA, "at": "2026-12-16T00:00:00+00:00"}]
    hist = {"prev": 8, "prev_score": 52.0, "prev_formula": "qcv6-health-1.0", "score": 71.0, "formula": S.FORMULA,
            "comparable": False, "diff": None, "problems_before": 4, "problems_now": 3}
    d = _base(history=hist)
    d["insights"]["score"]["points"] = pts
    doc = report.render_html(d)
    assert "different formulas, so they are not compared" in doc and "up 19" not in doc
    assert "formula changed" in doc and "Health score by check" in doc                 # trend broken + its table
    assert doc.count("<path d='M") == 1                                                # only 8 to 9 joined
    assert "<text x='26' y='" in doc and ">0</text>" in doc and ">100</text>" in doc    # fixed 0-100 axis (C3)
    d2 = _base(history={**hist, "prev_formula": S.FORMULA, "prev_score": 60.0, "comparable": True, "diff": 11.0})
    assert "(up 11 points), both with formula" in report.render_html(d2)


def test_empty_check_renders_without_empty_sections():
    d = _base(snapshot=None, indexability={"total": 4, "by_status": {"not_recorded": 4}, "reasons": [],
                                           "by_crawlability": {}})
    d["insights"]["backlog"] = {"by_severity": [], "unowned": 0}
    doc = report.render_html(d)
    assert "This check has no health score" in doc and "Indexability" not in doc and "Recommendations" not in doc
    r, texts = _read(_pdf(doc, ST.page_templates("Acme", "r", "f")))
    assert len(texts) == 1 and "Page 1 of 1" in texts[0].replace("\n", " ")


# ------------------------------------------------------------------ SEO PDFs through their routes

def test_seo_pdfs_through_the_routes(world):  # noqa: F811 (pytest fixture imported from another module)
    c, rid = world["c"], world["runs"][1]
    found = {}
    for aud, title in (("executive", "SEO report"), ("technical", "Technical SEO report")):
        res = c.get(f"/api/v2/runs/{rid}/seo/report.pdf?audience={aud}", headers=H)
        assert res.status_code == 200 and res.headers["content-type"] == "application/pdf"
        r, texts = _read(res.content)
        _numbered(texts)
        assert all(f"SEO Report · {title} · check #{rid}" in t for t in texts)
        fonts = _fonts(r)
        assert any("InstrumentSans" in f[1] for f in fonts)
        if [f for f in fonts if f[0] == "/Type3"]:            # only for stored text the report fonts don't cover
            assert _uncovered(texts), fonts
        found[aud] = "\n".join(texts)
    ex, te = found["executive"], found["technical"]
    assert "Top SEO problems" in ex and "What to do first" in ex and "Every SEO rule" not in ex
    for section in ("Crawl overview", "HTTP status of the pages", "Prioritised issue register", "Every SEO rule",
                    "Canonical, mobile and language patterns", "Other problems in this check"):
        assert section in te, section
    assert "Why it matters." in te and "Fix." in te and "Examples" in te
    html = c.get(f"/api/v2/runs/{rid}/seo/report.html?audience=technical", headers=H).text
    assert "All " in html and "problems are grouped here" in html                         # every problem, nothing cut
    page = c.get(f"/api/v2/runs/{rid}/seo/page-report.pdf", params={"url": world["base"] + "/formula"}, headers=H)
    assert page.status_code == 200
    _, texts = _read(page.content)
    _numbered(texts)
    assert "Page SEO report" in texts[0]


def test_summary_pdf_through_the_route(world):  # noqa: F811 (pytest fixture imported from another module)
    c, sid = world["c"], world["site"]
    res = c.get(f"/api/v2/sites/{sid}/report.pdf", headers=H)
    assert res.status_code == 200 and res.headers["content-type"] == "application/pdf"
    r, texts = _read(res.content)
    _numbered(texts)
    assert all("SEO Report · Site quality report · check #" in t for t in texts)
    assert "font-src data:" in c.get(f"/api/v2/sites/{sid}/report.html", headers=H).headers["content-security-policy"]
