"""Build the Sitemap QC PDFs: pandoc (Markdown -> HTML with a table of contents), then Chromium print-to-PDF through
Playwright (cover page, page numbers, version and date in the footer). usage: python build_pdfs.py
Needs: pandoc on PATH, Node with the playwright package, Chromium for Playwright."""
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(os.path.dirname(HERE))
PDF_DIR = os.path.join(PKG, "pdf")
DOCS = [("SITEMAP_QC_COMPLETE_REPORT", "landscape"), ("SITEMAP_QC_TECHNICAL_SPECIFICATION", "portrait"),
        ("SITEMAP_QC_SOP", "portrait"), ("SITEMAP_QC_USER_GUIDE", "portrait"),
        ("SITEMAP_QC_QA_AND_TEST_REPORT", "landscape"), ("SITEMAP_QC_PERFORMANCE_AND_TAT", "landscape"),
        ("SITEMAP_QC_TROUBLESHOOTING", "portrait")]
PRODUCT = "CrawlPulse QC V6 6.0.0"

TEMPLATE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>$title$</title>
<base href="$base$"><style>$css$</style></head><body>
<section class="cover"><div class="brand">$product$</div><h1 class="t">$title$</h1><p class="sub">$subtitle$</p>
<table class="meta"><tr><th>Document version</th><td>$version$</td></tr><tr><th>Date</th><td>$date$</td></tr>
<tr><th>Product</th><td>$product$</td></tr><tr><th>Code state</th><td>commit 4210acb (branch sitemap-qc/accuracy-and-docs)</td></tr>
<tr><th>Test data</th><td>local fixture sites only; no live website</td></tr></table></section>
<nav class="toc"><h2>Contents</h2>$table-of-contents$</nav>
<main>$body$</main></body></html>"""

CSS = """
@page { margin: 16mm 14mm 18mm 14mm; }
body { font-family: "DejaVu Sans", Arial, sans-serif; font-size: 9.5pt; line-height: 1.45; color: #1b1b1b; }
.cover { height: 170mm; display: flex; flex-direction: column; justify-content: center; page-break-after: always; }
.cover .brand { color: #1f5f5b; font-weight: bold; letter-spacing: .08em; text-transform: uppercase; font-size: 10pt; }
.cover h1.t { font-size: 26pt; margin: 6mm 0 2mm; border: 0; }
.cover .sub { font-size: 12pt; color: #444; margin: 0 0 10mm; }
.cover table.meta { width: auto; font-size: 10pt; } .cover table.meta th { background: none; color: #555; text-align: left; padding-right: 8mm; }
nav.toc { page-break-after: always; } nav.toc ul { list-style: none; padding-left: 0; } nav.toc ul ul { padding-left: 6mm; }
nav.toc li { margin: 1mm 0; } nav.toc a { color: #1b1b1b; text-decoration: none; }
h1 { font-size: 17pt; color: #1f5f5b; border-bottom: 1px solid #cfd8d7; padding-bottom: 1mm; page-break-after: avoid; }
h2 { font-size: 13.5pt; color: #1f5f5b; margin-top: 7mm; page-break-after: avoid; }
h3 { font-size: 11pt; margin-top: 5mm; page-break-after: avoid; }
table { border-collapse: collapse; width: 100%; margin: 3mm 0; font-size: 8pt; page-break-inside: auto; }
tr { page-break-inside: avoid; } thead { display: table-header-group; }
th, td { border: 1px solid #cfd8d7; padding: 1.2mm 1.6mm; vertical-align: top; text-align: left; overflow-wrap: break-word; word-break: normal; hyphens: manual; }
td code, th code { overflow-wrap: anywhere; }
th { background: #e8f0ef; }
code { font-family: "DejaVu Sans Mono", monospace; font-size: 8pt; background: #f3f5f5; padding: 0 .6mm; overflow-wrap: anywhere; }
pre { background: #f3f5f5; padding: 2.5mm; font-size: 7.8pt; white-space: pre-wrap; overflow-wrap: anywhere; page-break-inside: avoid; }
pre code { background: none; padding: 0; }
pre.mermaid { display: none; }   /* the rendered PNG of each diagram is shown right above its source */
img { max-width: 100%; max-height: 170mm; display: block; margin: 2mm auto; border: 1px solid #dde3e2; page-break-inside: avoid; }
figure { margin: 3mm 0; page-break-inside: avoid; } figcaption { font-size: 8pt; color: #555; text-align: center; }
a { color: #1f5f5b; } blockquote { border-left: 3px solid #cfd8d7; margin-left: 0; padding-left: 4mm; color: #444; }
ul.task-list { list-style: none; padding-left: 2mm; }
"""

PRINT_JS = r"""
const { chromium } = require('playwright');
const [html, out, landscape, footer] = process.argv.slice(2);
(async () => {
  const b = await chromium.launch(); const p = await b.newPage();
  await p.goto('file://' + html, { waitUntil: 'load' });
  await p.evaluate(() => { const h = document.querySelector('main h1'); if (h) h.remove(); document.querySelectorAll('colgroup').forEach((c) => c.remove());
    document.querySelectorAll('a[href]').forEach((a) => { if (a.href.startsWith('file:')) a.removeAttribute('href'); }); });
  await p.waitForTimeout(300);
  await p.pdf({ path: out, format: 'A4', landscape: landscape === 'landscape', printBackground: true,
    displayHeaderFooter: true, headerTemplate: '<span></span>',
    footerTemplate: `<div style="font-size:7.5pt;width:100%;padding:0 14mm;color:#666;display:flex;justify-content:space-between;font-family:DejaVu Sans,Arial">
      <span>${footer}</span><span>Page <span class="pageNumber"></span> of <span class="totalPages"></span></span></div>`,
    margin: { top: '16mm', bottom: '18mm', left: '14mm', right: '14mm' } });
  await b.close();
})().catch((e) => { console.error(e); process.exit(1); });
"""


def meta(md: str) -> dict:
    m = re.match(r"---\n(.*?)\n---\n", md, re.S)
    out = {}
    for line in (m.group(1).splitlines() if m else []):
        k, _, v = line.partition(":")
        out[k.strip()] = v.strip().strip('"')
    return out


def main():
    os.makedirs(PDF_DIR, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="smqc-pdf-")
    tpl = os.path.join(tmp, "t.html")
    with open(tpl, "w", encoding="utf-8") as f:
        f.write(TEMPLATE.replace("$css$", CSS))
    js = os.path.join(tmp, "print.js")
    with open(js, "w", encoding="utf-8") as f:
        f.write(PRINT_JS)
    results = {}
    for name, orient in DOCS:
        src = os.path.join(PKG, name + ".md")
        md = open(src, encoding="utf-8").read()
        m = meta(md)
        html = os.path.join(tmp, name + ".html")
        subprocess.run(["pandoc", src, "-f", "markdown+pipe_tables+task_lists+yaml_metadata_block-implicit_figures",
                        "-t", "html5", "-s", "--toc", "--toc-depth=2", "--template", tpl,
                        "-M", f"base=file://{PKG}/", "-M", f"product={PRODUCT}", "-o", html], check=True)
        out = os.path.join(PDF_DIR, name + ".pdf")
        footer = f"{m.get('title', name)} · version {m.get('version', '1.0')} · {m.get('date', '')}"
        subprocess.run(["node", js, html, out, orient, footer.replace("`", "")], check=True,
                       env={**os.environ, "NODE_PATH": os.environ.get("NODE_PATH", "")})
        info = subprocess.run(["pdfinfo", out], capture_output=True, text=True).stdout
        pages = int(re.search(r"Pages:\s+(\d+)", info).group(1)) if "Pages:" in info else None
        results[name] = {"pages": pages, "bytes": os.path.getsize(out), "orientation": orient}
        print(name, results[name], flush=True)
    with open(os.path.join(PDF_DIR, "pdf-build.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, indent=1)


if __name__ == "__main__":
    sys.exit(main())
