"""The optimized XlsxWriter row writer writes exactly the sheet the previous one wrote.

`_reference_row_writer` is the row writer as merged in PR #105 (commit 4ec269c), copied unchanged. Each test writes the
same rows with both into real XlsxWriter workbooks (constant-memory mode, as every caller uses) and compares the
worksheet XML byte for byte: same cells, same values, same types, same formats, same hyperlinks."""
import random
import zipfile

import pytest
import xlsxwriter

from qc6 import xlsx_style as X


def _reference_row_writer(st, header, link_col=None):
    counts = [None if X.plain_int(h) else st.count for h in header]
    link_fmt, count_fmt = st.link, st.count
    n = len(header)
    special = [i for i in range(n) if counts[i] is not None or i == link_col]
    runs, start = [], 0
    for i in special:
        if i > start:
            runs.append((start, i))
        start = i + 1
    tail = start

    def write(ws, r, values):
        links = 0
        for a, b in runs:
            if a < len(values):
                ws.write_row(r, a, values[a:b])
        if tail < len(values):
            ws.write_row(r, tail, values[tail:])
        for i in special:
            if i >= len(values):
                break
            v = values[i]
            if i == link_col:
                target = X.link_target(v)
                if target is not None:
                    ws.write_url(r, i, target, link_fmt, v)
                    links += 1
                    continue
            if type(v) is int and counts[i] is not None:
                ws.write_number(r, i, v, count_fmt)
            else:
                ws.write(r, i, v)
        return links
    return write


def _book(path, header, rows, link_col, which):
    wb = xlsxwriter.Workbook(str(path), {"constant_memory": True, "strings_to_urls": False,
                                         "strings_to_formulas": False, "strings_to_numbers": False})
    st = X.XwStyle(wb)
    ws = wb.add_worksheet("Data")
    st.list_sheet(ws, header)
    write = st.row_writer(header, link_col) if which == "new" else _reference_row_writer(st, header, link_col)
    links = 0
    for r, row in enumerate(rows, start=1):
        links += write(ws, r, row)
    wb.close()
    with zipfile.ZipFile(path) as z:
        parts = {n: z.read(n) for n in z.namelist() if n.startswith("xl/worksheets/") or n == "xl/styles.xml"}
    return parts, links


def _same(tmp_path, header, rows, link_col):
    old, lo = _book(tmp_path / "old.xlsx", header, rows, link_col, "old")
    new, ln = _book(tmp_path / "new.xlsx", header, rows, link_col, "new")
    assert lo == ln
    assert old.keys() == new.keys()
    for name in old:
        assert old[name] == new[name], name
    return ln


# Headers of the real sheets (package, SEO, non-domain, URL list): count columns, plain-integer columns, a link column.
HEADERS = [
    ["URL", "Status", "Pages", "Links", "Type", "Found on", "Occurrences", "Check #"],
    ["Page", "HTTP status", "Schema types", "Errors", "Warnings", "Items", "Words", "Title"],
    ["#", "URL", "Status", "Final URL", "Redirects", "Size (KB)", "Load (ms)", "Severity"],
    ["Host", "Pages", "Using http://", "Ports", "Status code", "Example page"],
    ["Issue", "Severity", "Pages", "What to do"],
    ["URL"],
    ["Pages"],
]

POOL = [0, 1, 7, 404, 10_000, 123_456_789, -3, 2.5, 0.0, True, False, None, "", "text", "1,234", "=1+1",
        "https://example.com/a", "http://example.com/b?x=1", "https://example.com/has space", "ftp://example.com/",
        "https://example.com/" + "x" * 2100, "mailto:a@example.com", "404"]


@pytest.mark.parametrize("header", HEADERS, ids=lambda h: "|".join(map(str, h))[:40])
@pytest.mark.parametrize("linked", [True, False])
def test_optimized_row_writer_matches_previous_writer_byte_for_byte(tmp_path, header, linked):
    rng = random.Random(f"{header}{linked}")
    lc = X.link_column(header) if linked else None
    rows = []
    for k in range(400):
        width = len(header) + rng.choice((0, 0, 0, -1, -len(header), 1, 3))   # also short, empty and long rows
        rows.append([rng.choice(POOL) for _ in range(max(0, width))])
    rows.append([None] * len(header))
    rows.append([5] * len(header))
    rows.append(["a"] * len(header))
    _same(tmp_path, header, rows, lc)


@pytest.mark.parametrize("header", HEADERS, ids=lambda h: "|".join(map(str, h))[:40])
def test_typed_columns_like_the_real_writers_match(tmp_path, header):
    # Each column holds one kind of value, as real report rows do: addresses, counts, codes, words.
    rng = random.Random(str(header))
    lc = X.link_column(header)

    def value(h):
        if X.is_url_header(h):
            return f"https://example.com/p/{rng.randint(1, 10**6)}"
        if X.plain_int(h):
            return rng.choice((200, 301, 404, 500, 12))
        if X.kind(h) == "short":
            return rng.choice((0, 3, 25, 1_000, 98_765, ""))
        return rng.choice(("Article", "Product", "", "Missing title"))
    rows = [[value(h) for h in header] for _ in range(1_000)]
    assert _same(tmp_path, header, rows, lc) == (1_000 if lc is not None else 0)


class _Spy:
    """Counts the XlsxWriter calls a writer makes (the calls behind the Phase 3.3 slowdown)."""

    def __init__(self):
        self.calls = {"write_row": 0, "write": 0, "write_number": 0, "write_url": 0}

    def __getattr__(self, name):
        def call(*a, **k):
            self.calls[name] += 1
            return 0
        return call


def test_optimized_row_writer_makes_far_fewer_calls():
    wb = xlsxwriter.Workbook("unused.xlsx", {"in_memory": True})
    st = X.XwStyle(wb)
    header = ["URL", "Status", "Pages", "Type", "Title", "Words", "Items", "Errors"]
    row = ["https://example.com/", 200, 12, "Article", "A title", "", "Product", 0]
    old, new = _Spy(), _Spy()
    w_old, w_new = _reference_row_writer(st, header, None), st.row_writer(header, None)
    for r in range(1, 101):
        w_old(old, r, row)
        w_new(new, r, row)
    # Before: one call per cell in a possible count column. Now: the two integer counts on their own, the rest in runs.
    assert sum(old.calls.values()) == 100 * 8
    assert new.calls == {"write_row": 200, "write": 0, "write_number": 200, "write_url": 0}   # runs A:B and D:G
    plain = ["Severity", "Issue", "Description"]
    spy = _Spy()
    w = st.row_writer(plain + ["Status"], None)
    for r in range(1, 11):
        w(spy, r, ["High", "x", "y", 404])
    assert spy.calls == {"write_row": 10, "write": 0, "write_number": 0, "write_url": 0}   # one call per row


def test_a_cell_xlsxwriter_reports_does_not_drop_the_rest_of_the_row(tmp_path):
    # A string over Excel's 32,767 characters makes write_row stop; the writer then writes the run cell by cell.
    header = ["URL", "Type", "Title", "Note"]
    path = tmp_path / "long.xlsx"
    wb = xlsxwriter.Workbook(str(path), {"constant_memory": True, "strings_to_urls": False})
    st = X.XwStyle(wb)
    ws = wb.add_worksheet("Data")
    st.row_writer(header, None)(ws, 1, ["https://example.com/", "x" * 40_000, "after", "last"])
    wb.close()
    import openpyxl
    got = [c.value for c in next(openpyxl.load_workbook(path, read_only=True)["Data"].iter_rows(min_row=2, max_row=2))]
    assert got[0] == "https://example.com/" and len(got[1]) == 32_767 and got[2:] == ["after", "last"]


def test_key_value_writer_unchanged(tmp_path):
    wb = xlsxwriter.Workbook(str(tmp_path / "kv.xlsx"), {"constant_memory": True})
    st = X.XwStyle(wb)
    spy = _Spy()
    st.row_writer(["Item", "Value"], kv=True)(spy, 1, ["Pages", 10_000])
    st.row_writer(["Item", "Value"], kv=True)(spy, 2, ["Check", 1234])
    assert spy.calls == {"write_row": 0, "write": 3, "write_number": 1, "write_url": 0}   # Check 1234 is a plain number
    wb.close()
