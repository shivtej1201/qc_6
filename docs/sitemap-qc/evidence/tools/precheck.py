import asyncio, sys, time
sys.path.insert(0, ".")
import qc6  # noqa: F401  (puts the engine on the path)
from qcv5.crawler.sitemap_extractor import SitemapExtractor
from qc6 import sitemap_audit

async def main(url):
    ex = SitemapExtractor(allow_local=True, max_urls=10000, use_browser_fallback=False)
    t = time.perf_counter()
    try:
        res = await ex.extract_all([url])
    finally:
        await ex.close()
    print(f"{time.perf_counter()-t:.1f}s total; urls {res['total_urls_extracted']} dup {res['duplicate_count']} rej {res['rejected_count']} completeness {res['extraction_completeness']}")
    for s in res["sitemap_sources"]:
        print(f"  {s['sitemap_url'].split(':8765')[-1][:40]:40} {s['status']:12} http={s['http_status']} cls={s['classification']:24} "
              f"urls={s['urls_found']} dup={s.get('duplicates')} ms={s.get('response_time_ms')} fmt={s.get('format_issues')} err={s['error_message'][:70]}")
    for e in res["errors"]: print("  ERR", e[:140])
    rec = sitemap_audit.file_records(res)
    print("FINDINGS:"); [print("  ", r, u.split(':8765')[-1], v[:110]) for r, u, v, ev in sitemap_audit.findings(rec)]
    print("JUDGED:", {k: len(v) for k, v in sitemap_audit.judged(rec).items()} or "{} (all)")
asyncio.run(main(sys.argv[1]))
