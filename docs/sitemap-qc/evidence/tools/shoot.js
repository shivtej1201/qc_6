// node shoot.js OUT SITE spec.json  — spec: [{name, url, type?: [selector, text], click?: text, scroll?: text, full?: bool, wait?: ms}]
const { chromium } = require('playwright');
const fs = require('fs');
const B = process.env.QC_BASE || 'http://127.0.0.1:8710', [OUT, SITE, SPEC] = process.argv.slice(2);
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
  await ctx.addInitScript((s) => localStorage.setItem('qc6-site', s), SITE);
  const p = await ctx.newPage(); const errs = []; p.on('pageerror', (e) => errs.push(String(e)));
  for (const s of JSON.parse(fs.readFileSync(SPEC))) {
    await p.goto(`${B}/#/${s.url}`); await p.waitForLoadState('networkidle'); await p.waitForTimeout(s.wait || 1200);
    if (s.type) { await p.fill(s.type[0], s.type[1]); await p.waitForTimeout(1200); }
    if (s.click) { await p.getByText(s.click, { exact: false }).first().click(); await p.waitForTimeout(1500); }
    if (s.scroll) { const el = p.getByText(s.scroll, { exact: false }).first(); if (await el.count()) await el.scrollIntoViewIfNeeded(); await p.waitForTimeout(600); }
    await p.screenshot({ path: `${OUT}/${s.name}.png`, fullPage: !!s.full }); console.log('shot', s.name);
  }
  console.log('errors', JSON.stringify(errs)); await b.close();
})();
