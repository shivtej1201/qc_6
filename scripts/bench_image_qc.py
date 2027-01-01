"""Image QC benchmark (part 6): the V5 engine with visual image QC off, on, and on with OCR, then the post-crawl Image QC
steps on the check's database. A local shop in its own process; nothing leaves the machine.

    python scripts/bench_image_qc.py N [modes] [workdir]
    python scripts/bench_image_qc.py 10000 off,on,ocr /tmp/imgbench

Each of the N pages (template /p/<i>) has:
  - its own product photo (JPEG 1200x800, about 110 KB; distinct bytes per address),
  - the shop logo (one address, every page: served from the check's image cache after the first fetch),
  - one of 40 category banners (shared addresses: cache hits),
  - on every 20th page the product photo is a plain "Image coming soon" picture at the page's own address (the
    placeholder rules and OCR have something to find).

Reported per run (each in a fresh child process): wall time, images fetched and decoded, images per second,
references served from the image cache (reuse_count), peak RSS, the decode states and OCR states, and the post-crawl
steps (image_qc.load / findings / summary, image_placeholders.findings, image_vision.candidates) with their peak RSS.
QC6_BENCH_KEEP_DB=1 keeps each check database and prints its path. OCR needs Tesseract on the PATH; without it the "ocr" run records NOT_INSTALLED for the plain pictures.
"""
import io
import json
import multiprocessing as mp
import os
import sqlite3
import sys
import time

BANNERS = 40
PLAIN_EVERY = 20


def _rss_mb() -> int:
    try:
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(r / (1024 * 1024) if sys.platform == "darwin" else r / 1024)
    except ImportError:                                  # Windows
        return -1


def serve(port_q):
    import http.server
    import socketserver
    from PIL import Image, ImageDraw, ImageFont
    im = Image.linear_gradient("L").resize((1200, 800)).convert("RGB")
    d = ImageDraw.Draw(im)
    for i in range(40):
        d.ellipse([i * 29 % 1100, i * 17 % 700, i * 29 % 1100 + 90, i * 17 % 700 + 90], fill=(i * 6, 255 - i * 6, 90))
    im = Image.blend(im, Image.effect_noise((1200, 800), 30).convert("RGB"), 0.1)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=85)
    photo = b.getvalue()
    b = io.BytesIO()
    Image.new("RGB", (200, 60), (20, 60, 200)).save(b, "PNG")
    logo = b.getvalue()
    banners = []
    for k in range(BANNERS):
        bi = Image.effect_noise((800, 200), 40 + k).convert("RGB")
        ImageDraw.Draw(bi).rectangle([k * 15, 20, k * 15 + 200, 180], fill=(k * 6, 90, 255 - k * 6))
        b = io.BytesIO()
        bi.save(b, "JPEG", quality=80)
        banners.append(b.getvalue())
    pi = Image.new("RGB", (600, 400), (235, 235, 235))
    font = None
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf",
              "C:\\Windows\\Fonts\\arial.ttf"):
        if os.path.exists(p):
            font = ImageFont.truetype(p, 46)
            break
    ImageDraw.Draw(pi).text((70, 175), "Image coming soon", fill=(80, 80, 80), font=font or ImageFont.load_default())
    b = io.BytesIO()
    pi.save(b, "JPEG", quality=92)
    plain = b.getvalue()

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_GET(self):
            p = self.path
            if p == "/robots.txt":
                return self.send(200, "text/plain", b"User-agent: *\nAllow: /\n")
            if p.startswith("/p/"):
                i = int(p[3:])
                html = (f'<html lang="en"><head><title>Product {i}</title></head><body><header><img src="/logo.png" '
                        f'alt="Shop"></header><main><h1>Product {i}</h1><img src="/img/{i}.jpg" alt="Product {i}" '
                        f'width="1200" height="800"><img src="/banner/{i % BANNERS}.jpg" alt="Category" width="800" '
                        f'height="200"></main></body></html>')
                return self.send(200, "text/html", html.encode())
            if p == "/logo.png":
                return self.send(200, "image/png", logo)
            if p.startswith("/banner/"):
                return self.send(200, "image/jpeg", banners[int(p[8:-4])])
            if p.startswith("/img/"):
                i = int(p[5:-4])
                body = plain if i % PLAIN_EVERY == 0 else photo + p.encode()     # distinct bytes after the JPEG end
                return self.send(200, "image/jpeg", body)
            return self.send(404, "text/html", b"nf")

        def send(self, code, ct, body):
            self.send_response(code)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
        request_queue_size = 512
    srv = S(("127.0.0.1", 0), H)
    port_q.put((srv.server_port, len(photo)))
    srv.serve_forever()


def crawl(root, port, n, mode, tmp, q):
    os.environ["QC6_IMAGE_INSPECT"] = "0" if mode == "off" else "1"
    os.environ["QC6_IMAGE_OCR"] = "auto" if mode == "ocr" else "off"
    os.environ["QC6_ALLOW_PRIVATE_TARGETS"] = "true"
    sys.path[:0] = [root, os.path.join(root, "engine")]
    import asyncio
    from qcv5.crawler.on_page_audit_engine import OnPageAuditEngine
    base = f"http://127.0.0.1:{port}"
    db = os.path.join(tmp, f"{mode}_{n}_{time.time_ns()}.db")
    eng = OnPageAuditEngine(db_path=db, job_id="B", allow_local=True, primary_domain="127.0.0.1", target_rps=400,
                            min_rps=100, max_rps=800, audit_images=True, probe_url=None, read_timeout=20.0,
                            connect_timeout=5.0)
    eng.initialize_inventory([{"url": f"{base}/p/{i}", "normalized_url": f"{base}/p/{i}", "crawl_depth": 0,
                               "discovery_source": "list"} for i in range(n)])
    t = time.perf_counter()
    asyncio.run(eng.run())
    wall = time.perf_counter() - t
    eng.close()
    crawl_rss = _rss_mb()
    c = sqlite3.connect(db)
    states = dict(c.execute("SELECT COALESCE(json_extract(NULLIF(image_facts,''),'$.state'),'-'), COUNT(*) FROM "
                            "on_page_image_validation_cache WHERE job_id = 'B' GROUP BY 1").fetchall())
    ocr = dict(c.execute("SELECT COALESCE(json_extract(NULLIF(image_facts,''),'$.ocr.state'),'-'), COUNT(*) FROM "
                         "on_page_image_validation_cache WHERE job_id = 'B' GROUP BY 1").fetchall())
    fetched, reuse = c.execute("SELECT COUNT(*), COALESCE(SUM(reuse_count), 0) FROM on_page_image_validation_cache "
                               "WHERE job_id = 'B' AND http_status = 200").fetchone()
    refs = c.execute("SELECT COUNT(*) FROM on_page_image_relationships WHERE job_id = 'B'").fetchone()[0]
    c.close()
    out = {"mode": mode, "pages": n, "wall_s": round(wall, 1), "images_fetched": fetched,
           "images_per_s": round(fetched / wall, 1), "references": refs, "cache_reuse": reuse,
           "crawl_peak_rss_mb": crawl_rss, "states": states, "ocr": ocr, "db_mb": round(os.path.getsize(db) / 2 ** 20, 1)}
    if mode != "off":
        from qc6 import image_placeholders, image_qc, image_vision
        t = time.perf_counter()
        rows = image_qc.load(db, "B")
        t_load = time.perf_counter() - t
        t = time.perf_counter()
        found = image_qc.findings(rows)
        summ = image_qc.summary(rows, found)
        t_qc = time.perf_counter() - t
        t = time.perf_counter()
        ph, sugg = image_placeholders.findings(rows, [], {f"{base}/p/{i}": 1 for i in range(n)})
        t_ph = time.perf_counter() - t
        t = time.perf_counter()
        pages = image_vision.load_pages(db, "B")
        cands = image_vision.candidates(rows, pages, {f"{base}/p/{i}" for i in range(n)}, {}, 20)
        t_vis = time.perf_counter() - t
        by_rule = {}
        for f in ph:
            k = f"{f[1]}:{f[4]['qc_verdict']}"
            by_rule[k] = by_rule.get(k, 0) + 1
        out["post_crawl"] = {"rows": len(rows), "load_s": round(t_load, 2), "image_qc_s": round(t_qc, 2),
                             "placeholders_s": round(t_ph, 2), "vision_pick_s": round(t_vis, 2),
                             "vision_candidates": len(cands), "image_qc_findings": len(found),
                             "placeholder_findings": by_rule, "placeholder_suggestions": len(sugg),
                             "ocr_summary": summ.get("ocr"), "peak_rss_mb": _rss_mb()}
    if os.environ.get("QC6_BENCH_KEEP_DB"):
        out["db"] = db
    else:
        os.unlink(db)
    q.put(out)


if __name__ == "__main__":
    n = int(sys.argv[1])
    modes = (sys.argv[2] if len(sys.argv) > 2 else "off,on,ocr").split(",")
    tmp = sys.argv[3] if len(sys.argv) > 3 else os.path.join(os.getcwd(), "var", "bench_image_qc")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.makedirs(tmp, exist_ok=True)
    pq = mp.Queue()
    srv = mp.Process(target=serve, args=(pq,), daemon=True)
    srv.start()
    port, size = pq.get()
    print(json.dumps({"photo_bytes": size, "cpus": os.cpu_count(), "pages": n}), flush=True)
    for m in modes:
        q = mp.Queue()
        p = mp.Process(target=crawl, args=(root, port, n, m, tmp, q))
        p.start()
        print(json.dumps(q.get()), flush=True)
        p.join()
    srv.terminate()
