// Sitemap files screen, real app: the list of a whole-site check, the problem filter and one file's details.
// Usage: node inventory_flow.js <out-dir> <site-id> <check-id>
// Writes 24-sitemap-files.png, 25-sitemap-files-problems.png, 26-sitemap-file-detail.png and prints what it saw.
const { chromium } = require('playwright');
const [OUT, SITE, RUN] = process.argv.slice(2);
const B = process.env.QC_APP || 'http://127.0.0.1:8710';
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2 });
  await ctx.addInitScript((s) => localStorage.setItem('qc6-site', s), SITE);
  const p = await ctx.newPage();
  const errors = [];
  p.on('pageerror', (e) => errors.push(String(e)));
  p.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });

  await p.goto(`${B}/#/sitemaps?run=${RUN}`);
  await p.waitForSelector('table[aria-label="Sitemap files"], caption:has-text("Sitemap files")');
  await p.waitForLoadState('networkidle'); await p.waitForTimeout(700);
  const rows = await p.locator('tbody tr').count();
  console.log(`list: ${rows} rows; summary: ${(await p.locator('.pipe-grid').innerText()).replace(/\s+/g, ' ')}`);
  await p.screenshot({ path: `${OUT}/24-sitemap-files.png` });

  await p.getByRole('button', { name: /With problems/ }).click();
  await p.waitForLoadState('networkidle'); await p.waitForTimeout(500);
  console.log(`problems filter: ${await p.locator('tbody tr').count()} rows`);
  await p.screenshot({ path: `${OUT}/25-sitemap-files-problems.png` });

  await p.getByText('/sitemaps/slow.xml').first().click();
  const dlg = p.getByRole('dialog');
  await dlg.waitFor(); await p.waitForTimeout(700);
  console.log(`detail: ${(await dlg.innerText()).replace(/\s+/g, ' ').slice(0, 600)}`);
  await p.screenshot({ path: `${OUT}/26-sitemap-file-detail.png` });
  console.log(`page errors: ${errors.length ? errors.join(' | ') : 'none'}`);
  await b.close();
})();
