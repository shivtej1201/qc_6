const { chromium } = require('playwright');
const B = process.env.QC_BASE || 'http://127.0.0.1:8710', OUT = process.argv[2], SITE = process.argv[3], TAG = process.argv[4];
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
  await ctx.addInitScript((s) => localStorage.setItem('qc6-site', s), SITE);
  const p = await ctx.newPage();
  const errs = []; p.on('pageerror', (e) => errs.push(String(e)));
  const shot = async (name) => { await p.waitForTimeout(900); await p.screenshot({ path: `${OUT}/${name}.png` }); console.log('shot', name); };
  await p.goto(`${B}/#/settings`); await p.waitForLoadState('networkidle');
  const f = p.getByText('Sitemap address', { exact: false }).first();
  if (await f.count()) await f.scrollIntoViewIfNeeded();
  await shot(`${TAG}-01-sitemap-configuration`);
  await p.goto(`${B}/#/today`); await p.waitForLoadState('networkidle');
  await shot(`${TAG}-02-entry-point-command-center`);
  const t0 = Date.now();
  await p.getByRole('button', { name: 'Check the site now' }).click();
  await p.waitForURL(/live/, { timeout: 20000 });
  console.log('started', new Date().toISOString(), p.url());
  await p.waitForTimeout(2500); await shot(`${TAG}-03-qc-running`);
  for (let i = 0; i < 240; i++) {
    const r = await (await ctx.request.get(`${B}/api/v2/sites/${SITE}/runs`)).json();
    const last = r.runs[0];
    if (i % 10 === 0) console.log('status', last.id, last.status);
    if (['completed', 'failed', 'cancelled'].includes(last.status)) { console.log('done', last.id, last.status, (Date.now() - t0) / 1000); break; }
    if (i === 8) await shot(`${TAG}-04-qc-running-later`);
    await p.waitForTimeout(2000);
  }
  await p.reload(); await p.waitForLoadState('networkidle'); await shot(`${TAG}-05-completed-result`);
  console.log('errors', JSON.stringify(errs));
  await b.close();
})();
