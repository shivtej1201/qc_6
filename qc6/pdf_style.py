"""Phase 3.2: the one look of every PDF report (summary, SEO executive, technical SEO, one page's SEO report).

The reports stay HTML printed by local Chromium (qc6.report.to_pdf); this module is what they share:
- the app's own fonts (Instrument Sans, JetBrains Mono; OFL, qc6/assets/fonts), embedded as data: fonts, so a PDF looks
  the same whichever OS the server runs on, and nothing is fetched;
- type scale, colours (the app's tokens), tables and pagination rules: table headers repeat on every page, rows and
  small blocks don't split, headings stay with what follows, and long URLs or tokens wrap instead of widening the page
  (a too-wide page makes Chromium shrink the whole document and clip its right edge);
- one date format (``22 Dec 2026, 21:45 IST``, in the site's time zone; qc6.timezones) and one number format;
- the running header and footer (site, report, check, made, "Page N of M") printed by Chromium on every page.
"""
from __future__ import annotations

import base64
import html
import os
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Optional

from qc6 import timezones

FONT_DIR = os.path.join(os.path.dirname(__file__), "assets", "fonts")
LATIN = ("U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, "
         "U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD")
LATIN_EXT = ("U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, "
             "U+2020, U+20A0-20AB, U+20AD-20C0, U+2113, U+2C60-2C7F, U+A720-A7FF")
FONTS = (("Instrument Sans", "400", "instrument-sans-latin-400-normal.woff2", LATIN),
         ("Instrument Sans", "400", "instrument-sans-latin-ext-400-normal.woff2", LATIN_EXT),
         ("Instrument Sans", "600", "instrument-sans-latin-600-normal.woff2", LATIN),
         ("Instrument Sans", "600", "instrument-sans-latin-ext-600-normal.woff2", LATIN_EXT),
         ("JetBrains Mono", "400", "jetbrains-mono-latin-400-normal.woff2", LATIN),
         ("JetBrains Mono", "400", "jetbrains-mono-latin-ext-400-normal.woff2", LATIN_EXT))
SANS = '"Instrument Sans", "Segoe UI", system-ui, -apple-system, "Helvetica Neue", Arial, sans-serif'
MONO = '"JetBrains Mono", ui-monospace, Menlo, Consolas, monospace'

# colours: the app's tokens (web/src/styles/tokens.css); severity colours as the reports always used
INK, INK_2, INK_3, LINE, LINE_SOFT, BRAND = "#121C24", "#45545E", "#5C6B74", "#DCE2E6", "#EEF1F3", "#008C83"
SEV_COLOR = {"critical": "#B42318", "high": "#C4320A", "medium": "#B54708", "low": "#3E6A8A"}
SEV_ORDER = ["critical", "high", "medium", "low"]
MARGIN = {"top": "20mm", "bottom": "17mm", "left": "14mm", "right": "14mm"}
RUN_KIND = {"coverage": "whole-site check", "full": "full check", "visit": "browser visits", "visits": "browser visits",
            "journey": "journey run"}


@lru_cache(maxsize=1)
def font_faces() -> str:
    """@font-face rules with the fonts inline (about 75 KB of woff2; Chromium embeds only the glyphs used). Two static
    weights: 400 and 600 (bold text uses 600, see CSS), so nothing is synthesised."""
    out = []
    for family, weight, name, rng in FONTS:
        path = os.path.join(FONT_DIR, name)
        try:
            with open(path, "rb") as f:
                data = base64.b64encode(f.read()).decode("ascii")
        except OSError:                       # a trimmed install: fall back to the system fonts named after it
            continue
        out.append(f'@font-face {{ font-family: "{family}"; font-style: normal; font-weight: {weight}; '
                   f'src: url(data:font/woff2;base64,{data}) format("woff2"); unicode-range: {rng}; }}')
    return "\n".join(out)


@lru_cache(maxsize=1)
def _template_face() -> str:
    """The one face the running header and footer need (regular, Latin)."""
    try:
        with open(os.path.join(FONT_DIR, FONTS[0][2]), "rb") as f:
            data = base64.b64encode(f.read()).decode("ascii")
    except OSError:
        return ""
    return (f'@font-face {{ font-family: "Instrument Sans"; font-weight: 400; '
            f'src: url(data:font/woff2;base64,{data}) format("woff2"); }}')


def e(v: Any) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def n(v: Any) -> str:
    """1,234 / 12.5 / — for nothing. Never a number written as text in a sentence without separators."""
    if v is None or v == "":
        return "—"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return e(v)
    return f"{int(f):,}" if f.is_integer() else f"{f:,.1f}"


def when(v: Any) -> str:
    """One date style in every report: '22 Dec 2026, 21:45 IST', in the report's time zone (qc6.timezones: the
    site's; UTC where none was set). Accepts a datetime or ISO text; '—' for nothing."""
    if v in (None, ""):
        return "—"
    if isinstance(v, str):
        try:
            v = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return e(v)
    if isinstance(v, datetime):
        return timezones.stamp(v, "%d %b %Y, %H:%M")
    return e(v)


def now() -> str:
    return when(datetime.now(timezone.utc))


def code(rule: Any, wrap: bool = True) -> str:
    """A rule code that may wrap only after an underscore (CANONICAL_<wbr>MISSING), never inside a word. wrap=False
    keeps it on one line, for tables whose column grows to fit it."""
    return "<span class='code'>" + (e(rule).replace("_", "_<wbr>") if wrap else e(rule)) + "</span>"


def at_least(value: Any, capped: bool) -> str:
    """A count that is a lower bound when a problem lists only examples of its pages: "at least" above the number."""
    return (f"<span class='lb'>at least</span>{n(value)}" if capped else n(value))


def kind_word(kind: Optional[str], spot: bool = False) -> str:
    return "spot check" if spot else RUN_KIND.get(kind or "", kind or "check")


def bar(value: Optional[float], top: float = 100.0, color: str = BRAND) -> str:
    """A horizontal bar on a scale that starts at 0 (decorative: the number is always printed next to it)."""
    if value is None or top <= 0:
        return ""
    w = max(0.0, min(100.0, float(value) * 100.0 / top))
    return (f"<span class='hbar' aria-hidden='true'><i style='width:{w:.1f}%;background:{color}'></i></span>")


CSS = """
@page { size: A4; }
html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
* { box-sizing: border-box; }
body { font: 9.5pt/1.45 __SANS__; color: __INK__; margin: 0; background: #fff; font-synthesis: none; }
b, strong, th { font-weight: 600; }
h1 { font-size: 20pt; line-height: 1.15; margin: 0; font-weight: 600; letter-spacing: -0.01em; }
h2 { font-size: 12.5pt; margin: 0 0 6pt; font-weight: 600; break-after: avoid; page-break-after: avoid; }
h3 { font-size: 10pt; margin: 8pt 0 3pt; font-weight: 600; break-after: avoid; page-break-after: avoid; }
p { margin: 0 0 4pt; }
h1, h2, h3, p, li, td, th, dd, dt, .sub { overflow-wrap: break-word; }
.mono, .ex li, td.mono { overflow-wrap: anywhere; }
.kicker { text-transform: uppercase; letter-spacing: .08em; font-size: 7.5pt; color: __INK_3__; margin: 0 0 3pt; font-weight: 600; }
.sub, .muted { color: __INK_2__; font-size: 8.5pt; }
.note { color: __INK_2__; font-size: 8pt; margin-top: 4pt; }
section { margin: 0 0 14pt; }
.keep { break-inside: avoid; page-break-inside: avoid; }
.cover { display: flex; justify-content: space-between; align-items: flex-start; gap: 16pt;
         border-bottom: 2pt solid __BRAND__; padding-bottom: 8pt; margin-bottom: 12pt; break-inside: avoid; }
.cover .who { flex: 1 1 auto; min-width: 0; }
.score { text-align: right; flex: 0 0 auto; }
.score b { display: block; font-size: 32pt; line-height: 1; color: __BRAND__; font-weight: 600; }
.score span { font-size: 8pt; color: __INK_2__; }
.score small { display: block; font-size: 7.5pt; color: __INK_3__; margin-top: 2pt; }
dl.meta { display: grid; grid-template-columns: max-content 1fr; gap: 1pt 10pt; margin: 6pt 0 0; font-size: 8.5pt; }
dl.meta dt { color: __INK_3__; } dl.meta dd { margin: 0; min-width: 0; }
.banner { border: 1px solid #B54708; background: #FFFAEB; padding: 6pt 8pt; border-radius: 4pt; margin: 0 0 8pt;
          font-size: 9pt; break-inside: avoid; }
table { border-collapse: collapse; width: 100%; }
thead { display: table-header-group; }
tr { break-inside: avoid; page-break-inside: avoid; }
.grid th { text-align: left; font-size: 7.5pt; text-transform: uppercase; letter-spacing: .05em; color: __INK_3__;
           border-bottom: 1px solid __LINE__; padding: 3pt 5pt; font-weight: 600; vertical-align: bottom; }
.grid td { border-bottom: 1px solid __LINE_SOFT__; padding: 3.5pt 5pt; vertical-align: top; }
.grid.fixed { table-layout: fixed; }
.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.grid th.num { text-align: right; white-space: normal; }
.grid th { overflow-wrap: normal; word-break: keep-all; }
.lb { display: block; font-size: 7pt; color: __INK_3__; }
.mono { font-family: __MONO__; font-size: 7.8pt; overflow-wrap: anywhere; }
.code { font-family: __MONO__; font-size: 7.3pt; color: __INK_2__; overflow-wrap: normal; word-break: normal; }
.sev { font-weight: 600; white-space: nowrap; }
.tag { font-size: 7pt; border: 1px solid #C9D2D0; border-radius: 8pt; padding: 0 5pt; color: __INK_2__; white-space: nowrap; }
.facts { display: grid; grid-template-columns: repeat(4, 1fr); gap: 6pt; break-inside: avoid; }
.facts.six { grid-template-columns: repeat(6, 1fr); }
.facts div { border: 1px solid __LINE__; border-radius: 4pt; padding: 6pt; min-width: 0; }
.facts b { display: block; font-size: 13pt; font-weight: 600; font-variant-numeric: tabular-nums; }
.facts span { font-size: 7.8pt; color: __INK_2__; }
.hbar { display: inline-block; width: 100%; height: 7pt; background: __LINE_SOFT__; border-radius: 2pt; vertical-align: middle; }
.hbar i { display: block; height: 7pt; border-radius: 2pt; }
.ex { margin: 2pt 0 0; padding: 0; list-style: none; }
.ex li { margin: 0 0 1pt; }
ol.recs { margin: 0; padding-left: 14pt; } ol.recs li { margin: 0 0 4pt; break-inside: avoid; }
.end { border-top: 1px solid __LINE__; padding-top: 6pt; color: __INK_3__; font-size: 7.8pt; break-inside: avoid; }
"""


def css() -> str:
    out = CSS
    for k, v in (("__SANS__", SANS), ("__MONO__", MONO), ("__INK__", INK), ("__INK_2__", INK_2), ("__INK_3__", INK_3),
                 ("__LINE_SOFT__", LINE_SOFT), ("__LINE__", LINE), ("__BRAND__", BRAND)):
        out = out.replace(k, v)
    return font_faces() + "\n" + out


def document(title: str, body: str, extra_css: str = "") -> str:
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>{e(title)}</title>"
            f"<style>{css()}{extra_css}</style></head><body>{body}</body></html>")


def page_templates(left: str, right: str, foot: str) -> tuple:
    """Chromium's running header and footer (plain text, escaped here). The templates don't see the page's styles, so they
    carry their own: the regular Latin face of the report font, inline."""
    box = ("font-family: 'Instrument Sans', 'Segoe UI', system-ui, -apple-system, 'Helvetica Neue', Arial, sans-serif; font-size: 7pt; "
           f"color: {INK_3}; width: 100%; padding: 0 14mm; display: flex; justify-content: space-between; gap: 12pt;")
    clip = "overflow: hidden; white-space: nowrap; text-overflow: ellipsis;"
    face = f"<style>{_template_face()}</style>"
    head = (f"{face}<div style=\"{box}\"><span style=\"{clip}\">{e(left)}</span>"
            f"<span style=\"flex: 0 0 auto;\">{e(right)}</span></div>")
    foot_t = (f"{face}<div style=\"{box}\"><span style=\"{clip}\">{e(foot)}</span>"
              "<span style=\"flex: 0 0 auto;\">Page <span class=\"pageNumber\"></span> of <span class=\"totalPages\"></span></span></div>")
    return head, foot_t
