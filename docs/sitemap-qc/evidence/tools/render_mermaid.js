const { chromium } = require('playwright'); const fs = require('fs'); const path = require('path');
const MM = process.argv[2], DIR = process.argv[3];
(async () => {
  const b = await chromium.launch(); const p = await b.newPage({ deviceScaleFactor: 2, viewport: { width: 1400, height: 1000 } });
  await p.setContent('<html><body style="margin:0;background:#fff"><div id="o"></div></body></html>');
  await p.addScriptTag({ path: MM });
  await p.evaluate(() => mermaid.initialize({ startOnLoad: false, theme: 'neutral', flowchart: { htmlLabels: true }, fontFamily: 'DejaVu Sans, Arial, sans-serif' }));
  for (const f of fs.readdirSync(DIR).filter((x) => x.endsWith('.mmd')).sort()) {
    const src = fs.readFileSync(path.join(DIR, f), 'utf8');
    const svg = await p.evaluate(async (s) => (await mermaid.render('g' + Math.random().toString(36).slice(2), s)).svg, src);
    fs.writeFileSync(path.join(DIR, f.replace('.mmd', '.svg')), svg);
    await p.evaluate((s) => { document.getElementById('o').innerHTML = s; }, svg);
    const el = await p.$('#o svg'); await el.screenshot({ path: path.join(DIR, f.replace('.mmd', '.png')) });
    console.log('rendered', f);
  }
  await b.close();
})().catch((e) => { console.error(e); process.exit(1); });
