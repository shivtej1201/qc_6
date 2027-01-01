"""The Website Intelligence workbook of one check (WI-6): what the site's component definitions found, page by page,
with the evidence the other WI steps kept. Built by the Report Centre (kind "components").

Sheets:
    Summary      the WI score (separate from the SEO score), and per component: pages and pages per status
    Pages        one row per page and component (the combined status, each view, the reason, the evidence)
    Prices       price / EMI amounts per source, consistent or not (WI-4)
    Finance      auto-lead flag and plans per page (WI-4)
    Component values  the values read inside each component (WI-9): price, EMI, tenure, rate... per page and plan,
                 where each was read, and the checks on them (sources agree, EMI fits, price matches, tenure offered)
    Interactions the click results (WI-5)
    API calls    the page's own calls per component (WI-3): outcome, status, time, fields missing
    Analytics    dataLayer coverage and event / key names (WI-3)

Nothing is silently cut: a list longer than one Excel sheet continues on "Pages (2)", "Pages (3)" ...
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, List, Optional, Sequence

from qc6.wi import status as ST, weights as W

SHEET_ROWS = 1_000_000                                   # data rows per sheet, under Excel's 1,048,576
CHUNK = 20_000
PAGES_PER_CHUNK = 2_000
STATUS_COLOURS = {ST.LABEL[ST.PRESENT]: ("#E6F4EA", "#1E4620"), ST.LABEL[ST.BROKEN]: ("#FCE8E6", "#8C1D18"),
                  ST.LABEL[ST.NOT_PRESENT]: ("#FCE8E6", "#8C1D18"), ST.LABEL[ST.DATA_MISMATCH]: ("#FEF7E0", "#7A4F01"),
                  ST.LABEL[ST.NOT_VERIFIED]: ("#F1F3F4", "#3C4043")}

PAGES_HEAD = ["URL", "Component", "Status", "Server HTML", "Page before scripts", "Page after scripts", "Visible",
              "In browser sample", "Shown only after scripts", "Hidden", "Why not verified", "Text found",
              "Status on a phone", "Visible on a phone", "Screenshot", "Phone screenshot"]   # the last four: WI-8
PRICES_HEAD = ["URL", "Component", "Consistent", "Sources compared", "Server HTML", "Page after scripts",
               "Structured data (Offer)", "Page API"]
FINANCE_HEAD = ["URL", "Component", "Auto-lead", "Why unknown", "Plans returned", "Plan values"]
INTER_HEAD = ["URL", "Component", "Clicked", "Result", "What happened"]
VALUE_FIELDS = ("price", "emi_amount", "tenure_months", "interest_rate", "down_payment", "loan_amount", "processing_fee")
VALUES_HEAD = ["URL", "Component", "Plan", "Price", "EMI amount", "Tenure (months)", "Interest rate (% a year)",
               "Down payment", "Loan amount", "Processing fee", "Other values", "Read from", "Sources agree",
               "EMI check", "Expected EMI (calculated for the check)", "Price vs the page", "Tenure offered by the API",
               "Required but not shown", "Problems", "Read from the text by itself"]
CHECK_WORD = {"ok": "Passed", "mismatch": "Mismatch", "not_checked": "Not checked"}
API_HEAD = ["URL", "Component", "Method", "Endpoint", "Outcome", "HTTP status", "Time (ms)", "Fields missing"]


def _yn(v: Any) -> str:
    return "" if v is None else ("Yes" if v else "No")


def _views(rows: List[Dict[str, Any]]) -> Dict[tuple, Dict[str, Any]]:
    """(page, component) -> {status, value, evidence, views{...}} from the per-view observation rows."""
    out: Dict[tuple, Dict[str, Any]] = {}
    for r in rows:
        d = out.setdefault((r["page_url"], r["component_key"]), {"views": {}})
        if r.get("device") == "mobile":                  # WI-8: the same page read on a phone
            ph = d.setdefault("phone", {"views": {}})
            ph["views"][r["view"]] = r["found"]
            if r["view"] == "hydrated":
                ph.update(status=r["status"], evidence=r["evidence"] or {})
            continue
        d["views"][r["view"]] = r["found"]
        if r["view"] == "ssr":
            d.update(status=r["status"], value=r["value"] or {}, evidence=r["evidence"] or {})
    return out


class _Lists:
    """A list sheet that continues on a new sheet every SHEET_ROWS rows."""

    def __init__(self, wb, st, name: str, head: Sequence[str], widths: Sequence[int], status_col: int = -1):
        self.wb, self.st, self.name, self.head, self.widths, self.status_col = wb, st, name, head, widths, status_col
        self.part, self.r, self.ws, self.total = 0, 0, None, 0
        self.write = st.row_writer(head)
        self._new()                                      # every sheet exists, in a fixed order, even when empty

    def _new(self):
        self._close()
        self.part += 1
        self.ws = self.wb.add_worksheet(self.name if self.part == 1 else f"{self.name} ({self.part})")
        self.st.list_sheet(self.ws, self.head, self.widths)
        self.r = 0

    def _close(self):
        if self.ws is not None:
            self.st.autofilter(self.ws, 0, self.r, len(self.head))
            if self.status_col >= 0:
                self.st.rules(self.ws, 1, self.r, self.status_col, STATUS_COLOURS)

    def add(self, values: Sequence[Any]):
        if self.r >= SHEET_ROWS:
            self._new()
        self.r += 1
        self.total += 1
        self.write(self.ws, self.r, values)

    def finish(self, empty: str):
        if self.total == 0:
            self.st.empty_state(self.ws, 1, empty)
        self._close()
        self.ws = None


async def write(pool, site: Dict[str, Any], run_id: int, path: str) -> Dict[str, int]:
    from qc6 import sheet_safe
    from qc6 import xlsx_style as X
    comps = {c["key"]: c for c in ((site.get("settings") or {}).get("components") or []) if isinstance(c, dict)}
    wb = sheet_safe.xlsx_workbook(path, {"constant_memory": True, "strings_to_urls": False, "strings_to_formulas": False})
    counts: Dict[str, int] = {}
    try:
        st = X.XwStyle(wb)
        st.set_properties(X.properties("Component intelligence", site.get("name") or "", run_id, "Website Intelligence"))
        # -------- Summary (small: one row per component)
        per = await pool.fetch("""SELECT component_key, status, count(*) AS n FROM wi_observations
                                  WHERE run_id = $1 AND view = 'ssr' GROUP BY 1, 2""", run_id)
        by: Dict[str, Dict[str, int]] = {}
        for r in per:
            by.setdefault(r["component_key"], {})[r["status"]] = r["n"]
        score = W.score({"components": (s for c in by.values() for s, n in c.items() for _ in range(n))})   # as the status API
        ws = wb.add_worksheet("Summary")
        ws.set_column(0, 0, 34)
        ws.set_column(1, 1 + len(ST.STATUSES), 14)
        ws.write_string(0, 0, "Component intelligence", st.title)
        ws.write_string(1, 0, f"{site.get('name') or ''} · check {run_id} · WI score version {W.VERSION}", st.subtitle)
        ws.write_string(2, 0, "WI score (separate from the SEO score)", st.key)
        if score.get("score") is None:
            ws.write_string(2, 1, "Not scored: no component was decided", st.note)
        else:
            ws.write_number(2, 1, score["score"])
        head = ["Component", "Type", "Pages"] + [ST.LABEL[s] for s in ST.STATUSES]
        st.list_sheet(ws, head, [34, 16, 10] + [14] * len(ST.STATUSES), row=4, freeze=True)
        r = 4
        for key in sorted(by):
            r += 1
            c = by[key]
            ws.write_row(r, 0, [key, (comps.get(key) or {}).get("type", "(no longer defined)"), sum(c.values())]
                         + [c.get(s, 0) for s in ST.STATUSES])
        if r == 4:
            st.empty_state(ws, 5, "No component observations in this check. Define components in the site's settings.")
        counts["components"] = len(by)
        # -------- the per-page lists, streamed in id order
        pages = _Lists(wb, st, "Pages", PAGES_HEAD, [60, 24, 16, 12, 12, 12, 10, 10, 12, 10, 40, 50, 16, 12, 26, 26], status_col=2)
        prices = _Lists(wb, st, "Prices", PRICES_HEAD, [60, 24, 12, 10, 16, 16, 16, 16])
        finance = _Lists(wb, st, "Finance", FINANCE_HEAD, [60, 24, 12, 44, 10, 40])
        values = _Lists(wb, st, "Component values", VALUES_HEAD,
                        [60, 24, 6, 12, 12, 10, 12, 12, 12, 12, 30, 30, 12, 50, 20, 40, 40, 24, 60, 10])
        inter = _Lists(wb, st, "Interactions", INTER_HEAD, [60, 24, 10, 10, 50])
        last = ""
        while True:                                      # a page's rows together: by address, CHUNK addresses at a time
            urls = [r["page_url"] for r in await pool.fetch(
                """SELECT DISTINCT page_url FROM wi_observations WHERE run_id = $1 AND page_url > $2
                   ORDER BY page_url LIMIT $3""", run_id, last, PAGES_PER_CHUNK)]
            if not urls:
                break
            last = urls[-1]
            rows = await pool.fetch("""SELECT page_url, component_key, device, view, found, status, value, evidence
                                       FROM wi_observations WHERE run_id = $1 AND page_url = ANY($2::text[])
                                       ORDER BY page_url, component_key, id""", run_id, urls)
            await asyncio.to_thread(_write_chunk, _views([dict(r) for r in rows]), pages, prices, finance, inter, values)
        pages.finish("No pages were checked for components.")
        prices.finish("No price or EMI component was compared on any page.")
        finance.finish("No finance component was found on any page.")
        values.finish("No values were read inside a component (finance and EMI components are read by themselves; "
                      "other types need a data setting).")
        inter.finish("No interaction is defined, or none ran.")
        counts.update(pages=pages.total, prices=prices.total, finance=finance.total, interactions=inter.total,
                      values=values.total)
        # -------- API calls (WI-3)
        api = _Lists(wb, st, "API calls", API_HEAD, [60, 24, 8, 60, 12, 10, 10, 40])
        last = 0
        while True:
            rows = await pool.fetch("""SELECT id, page_url, component_key, method, endpoint, outcome, status, ms, fields
                                       FROM wi_api_calls WHERE run_id = $1 AND id > $2 ORDER BY id LIMIT $3""",
                                    run_id, last, CHUNK)
            if not rows:
                break
            last = rows[-1]["id"]
            for a in rows:
                miss = (a["fields"] or {}).get("_missing") or []
                api.add([a["page_url"], a["component_key"], a["method"], a["endpoint"], a["outcome"], a["status"],
                         a["ms"], ", ".join(miss)])
        api.finish("No API call was watched (no definition has an API setting), or none was made.")
        counts["api_calls"] = api.total
        # -------- Analytics (WI-3)
        ws = wb.add_worksheet("Analytics")
        st.list_sheet(ws, ["Kind", "Name", "Pages"], [12, 50, 10])
        r = 0
        for kind, col in (("Event", "events"), ("Key", "keys")):
            for x in await pool.fetch(f"""SELECT v AS name, count(*) AS n FROM pages p,
                                              jsonb_array_elements_text(p.facts->'wi_browser'->'datalayer'->'{col}') v
                                          WHERE p.run_id = $1 GROUP BY 1 ORDER BY 2 DESC, 1""", run_id):
                r += 1
                ws.write_row(r, 0, [kind, x["name"], x["n"]])
        if r == 0:
            st.empty_state(ws, 1, "No dataLayer was read (no browser sample, or the pages have none).")
        counts["analytics"] = r
        wb.close()
    except BaseException:
        X.discard(wb, path)
        raise
    return counts


def _shot(ev: Dict[str, Any]) -> str:
    return ev.get("screenshot") or ev.get("screenshot_skipped") or ""


def _phone_cells(ph: Optional[Dict[str, Any]], ev: Dict[str, Any]) -> List[str]:
    """Status on a phone, visible there, and both screenshots (file name, or why none was kept); blank when not read."""
    pe = (ph or {}).get("evidence") or {}
    st = (ph or {}).get("status")
    return [ST.LABEL.get(st, st) if st else "", _yn((ph or {}).get("views", {}).get("visible")), _shot(ev), _shot(pe)]


def _num(kind: str, v: Optional[str]) -> Any:
    if v is None:
        return ""
    try:
        return int(v) if kind == "months" else float(v)
    except ValueError:
        return v


def _value_rows(url: str, key: str, data: Dict[str, Any]) -> List[List[Any]]:
    from qc6.wi import fields as WFD
    out = []
    plans = data.get("plans") or [{"fields": {}, "checks": []}]
    probs = data.get("problems") or []
    tag = [f" (plan {i + 1})" for i in range(len(plans))] if len(plans) > 1 else [""]

    def mine(i):     # a plan's own problems on its row; problems of the whole component on the first row
        return [x for x in probs if (tag[i] and x.endswith(tag[i])) or (i == 0 and not any(x.endswith(t) for t in tag if t))]
    for i, p in enumerate(plans):
        f, checks = p.get("fields") or {}, {c["check"]: c for c in p.get("checks") or []}
        srcs = sorted({s for x in f.values() for s in (x.get("sources") or {})}, key=WFD.VIEWS.index)
        agree = [x.get("consistent") for x in f.values() if x.get("consistent") is not None]
        emi = checks.get("emi_arithmetic") or {}
        other = "; ".join(f"{k} {x['value']}" for k, x in f.items() if k not in VALUE_FIELDS)
        out.append([url, key, i + 1,
                    *[_num(WFD.KNOWN[n][0], (f.get(n) or {}).get("value")) for n in VALUE_FIELDS], other,
                    ", ".join(WFD.VIEW_LABEL[s] for s in srcs), "Not compared" if not agree else _yn(all(agree)),
                    (CHECK_WORD[emi["result"]] + ": " + emi["detail"]) if emi else "", emi.get("expected", ""),
                    *[(CHECK_WORD[c["result"]] + ": " + c["detail"]) if c else "" for c in
                      (checks.get("price_matches"), checks.get("tenure_offered"))],
                    ", ".join(WFD.label(n) for n in data.get("missing") or []) if i == 0 else "",
                    "; ".join(mine(i)), _yn(data.get("auto"))])
    return out


def _write_chunk(grouped, pages: _Lists, prices: _Lists, finance: _Lists, inter: _Lists,
                 values: Optional[_Lists] = None) -> None:
    for (url, key), d in grouped.items():
        if "status" not in d:
            continue
        ev, v = d.get("evidence") or {}, d["views"]
        pages.add([url, key, ST.LABEL.get(d["status"], d["status"]), _yn(v.get("ssr")), _yn(v.get("dom")),
                   _yn(v.get("hydrated")), _yn(v.get("visible")), _yn(ev.get("sampled")), _yn(ev.get("client_only")),
                   _yn(ev.get("hidden")), ev.get("reason") or "", (d.get("value") or {}).get("text") or "",
                   *_phone_cells(d.get("phone"), ev)])
        p = ev.get("prices")
        if p:
            a = p.get("amounts") or {}
            prices.add([url, key, "Not compared" if p.get("consistent") is None else _yn(p["consistent"]),
                        p.get("compared", 0), a.get("ssr", ""), a.get("hydrated", ""), a.get("jsonld", ""), a.get("api", "")])
        if "auto_lead" in ev:
            pl = ev.get("plans") or {}
            finance.add([url, key, ev["auto_lead"], ev.get("auto_lead_why") or "", pl.get("count", "") if pl else "",
                         json.dumps(pl.get("values"), ensure_ascii=False)[:500] if pl else ""])
        if values is not None and ev.get("data"):
            for row in _value_rows(url, key, ev["data"]):
                values.add(row)
        it = ev.get("interaction")
        if it:
            inter.add([url, key, _yn(it.get("ran")), "" if it.get("ok") is None else ("Passed" if it["ok"] else "Failed"),
                       it.get("why") or ""])
