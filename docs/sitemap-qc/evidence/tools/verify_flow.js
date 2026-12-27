// Real-app walk-through of confirming a sitemap fix (P0), with screenshots. Needs the app (QC_BASE) and the fixture
// server running; MODE_FILE is the fixture server's MODE file ("broken" / "fixed").
// usage: node verify_flow.js <out-dir> <site-id> <sitemap-fix-id> <page-fix-id> <mode-file>
const { chromium } = require('playwright');
const fs = require('fs');
const B = process.env.QC_BASE || 'http://127.0.0.1:8710';
const [OUT, SITE, FIX, PAGEFIX, MODE_FILE] = process.argv.slice(2);
const H = { 'X-QC-Requested-With': 'qc6' };
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
  await ctx.addInitScript((s) => localStorage.setItem('qc6-site', s), SITE);
  const p = await ctx.newPage();
  const errs = []; p.on('pageerror', (e) => errs.push(String(e)));
  const log = (...a) => console.log(new Date().toISOString(), ...a);
  const shot = async (name) => { await p.waitForTimeout(900); await p.screenshot({ path: `${OUT}/${name}.png` }); log('shot', name); };
  const api = async (path, opt = {}) => { const r = await ctx.request.fetch(`${B}${path}`, { headers: H, ...opt }); return { status: r.status(), body: await r.json() }; };
  const fix = async (id) => (await api(`/api/v2/fixes/${id}`)).body;
  const waitRun = async (rid) => {
    for (let i = 0; i < 300; i++) {
      const r = (await api(`/api/v2/runs/${rid}`)).body.run;
      if (['completed', 'failed', 'cancelled'].includes(r.status)) { log('run', rid, r.status); return r.status; }
      await p.waitForTimeout(2000);
    }
    throw new Error('run did not finish');
  };
  const drawer = async (id) => { await p.goto(`${B}/#/fixes?fix=${id}&view=all`); await p.reload(); await p.waitForLoadState('networkidle'); await p.waitForSelector('.fix-drawer .verify-box', { timeout: 15000 }); };
  const state = async (id) => { const v = (await fix(id)).verification; log('fix', id, 'status', (await fix(id)).fix.status, 'verification', JSON.stringify({ state: v.state, run: v.run && v.run.id, reason: v.reason })); return v; };

  // 1. broken tree: a whole-site check reopens the sitemap fixes
  fs.writeFileSync(MODE_FILE, 'broken');
  await p.goto(`${B}/#/today`); await p.waitForLoadState('networkidle');
  await p.getByRole('button', { name: 'Check the site now' }).click();
  await p.waitForURL(/live/, { timeout: 20000 });
  const first = Number(new URL(p.url().replace('#/', '')).searchParams.get('run'));
  log('baseline check', first); await waitRun(first);
  await state(FIX);

  // 2. an older screen/script asking a spot check: refused, nothing started
  const before = (await api(`/api/v2/sites/${SITE}/runs`)).body.runs.length;
  const spot = await api(`/api/v2/fixes/${FIX}/recheck`, { method: 'POST' });
  log('spot recheck of a sitemap fix ->', spot.status, JSON.stringify(spot.body).slice(0, 200));
  log('runs before/after', before, (await api(`/api/v2/sites/${SITE}/runs`)).body.runs.length);

  // 3. the drawer: not checked yet, why, and the whole-site button
  await drawer(FIX); await shot('p0-01-sitemap-fix-not-checked');
  await p.getByRole('button', { name: 'Check the whole site now' }).click();
  await p.waitForURL(/live/, { timeout: 20000 });
  const r1 = Number(new URL(p.url().replace('#/', '')).searchParams.get('run'));
  log('whole-site check from the fix', r1);
  await drawer(FIX); await shot('p0-02-check-under-way');
  const dup = await api(`/api/v2/fixes/${FIX}/recheck`, { method: 'POST', data: { whole_site: true } });
  log('second request while running ->', dup.status, JSON.stringify(dup.body));
  await waitRun(r1);
  await state(FIX);
  await p.waitForSelector('.verify-box[data-state="still_open"]', { timeout: 15000 });   // the open panel moved on by itself
  log('open drawer refreshed itself to still_open');
  await shot('p0-03-still-open-found-again');

  // 4. the team publishes the corrected sitemaps; ask again
  fs.writeFileSync(MODE_FILE, 'fixed');
  await drawer(FIX);
  await p.getByRole('button', { name: 'Check the whole site now' }).click();
  await p.waitForURL(/live/, { timeout: 20000 });
  const r2 = Number(new URL(p.url().replace('#/', '')).searchParams.get('run'));
  log('whole-site check after the repair', r2); await waitRun(r2);
  await state(FIX);
  await drawer(FIX); await shot('p0-04-verified');
  const hist = p.locator('.timeline'); await hist.scrollIntoViewIfNeeded(); await shot('p0-05-history');

  // 5. a page-level fix keeps "Check this fix now"
  if (PAGEFIX) { await drawer(PAGEFIX); await shot('p0-06-page-fix-keeps-spot-check'); await state(PAGEFIX); }
  log('page errors', JSON.stringify(errs));
  await b.close();
})().catch((e) => { console.error(e); process.exit(1); });
