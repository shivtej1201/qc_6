// node tools/print.js in.html out.pdf: prints an HTML file to PDF with the pre-installed Chromium (page numbers in the footer)
const { chromium } = require("playwright");
(async () => {
  const [, , input, output] = process.argv;
  const browser = await chromium.launch();
  const page = await browser.newPage();
  await page.goto("file://" + require("path").resolve(input), { waitUntil: "load" });
  await page.pdf({ path: output, format: "A4", printBackground: true, displayHeaderFooter: true,
    headerTemplate: "<span></span>",
    footerTemplate: '<div style="font-size:8px;width:100%;text-align:center;color:#5A4B42">QC V6 Handbook · <span class="pageNumber"></span> / <span class="totalPages"></span></div>',
    margin: { top: "18mm", bottom: "18mm", left: "16mm", right: "16mm" } });
  await browser.close();
})();
