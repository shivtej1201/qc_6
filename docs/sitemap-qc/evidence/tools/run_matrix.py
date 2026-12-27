"""Run the sitemap-stage benchmark matrix (3 timed runs + 1 memory run per tier) and print one JSON line per run.
usage, from the repository root, with the app's environment variables set (QC6_DATABASE_URL etc.):
    python docs/sitemap-qc/evidence/tools/run_matrix.py BENCH_SITE_ID > matrix.jsonl"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
B = "http://bench-site.test:8765"
TIERS = [("small", f"{B}/s1k.xml"), ("medium", f"{B}/s10k.xml"), ("large", f"{B}/s50k.xml"),
         ("stress", f"{B}/s100k-index.xml"), ("stress-gzip", f"{B}/s100kgz-index.xml")]


def run(site, url, mem=False):
    cmd = [sys.executable, os.path.join(HERE, "stage_bench.py"), site, url] + (["--mem"] if mem else [])
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=900).stdout.strip().splitlines()
    return json.loads(out[-1]) if out else None


if __name__ == "__main__":
    site = sys.argv[1]
    for name, url in TIERS:
        for rep in (1, 2, 3):
            print(json.dumps({"test": name, "rep": rep, "r": run(site, url)}), flush=True)
        print(json.dumps({"test": name, "rep": "mem", "r": run(site, url, mem=True)}), flush=True)
