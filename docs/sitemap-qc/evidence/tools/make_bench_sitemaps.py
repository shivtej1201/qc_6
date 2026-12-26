"""Generate the benchmark sitemaps served by fixture_server.py for bench-site.test (written to benchfiles/ next to
this script): 1K, 10K, 50K, and 100K (an index + two 50K files), plus a gzip variant of the 100K tier."""
import gzip
import os

HERE = os.path.dirname(os.path.abspath(__file__))
B = "http://bench-site.test:8765"
NS = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
D = os.path.join(HERE, "benchfiles")


def urlset(prefix, a, b):
    rows = "".join(f"<url><loc>{B}/{prefix}/page-{i:06d}</loc><lastmod>2026-12-01</lastmod></url>\n" for i in range(a, b))
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset {NS}>\n{rows}</urlset>\n'.encode()


def index(kids):
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<sitemapindex {NS}>'
            + "".join(f"<sitemap><loc>{B}/{k}</loc></sitemap>" for k in kids) + "</sitemapindex>\n").encode()


def main():
    os.makedirs(D, exist_ok=True)
    files = {"s1k.xml": urlset("s1k", 0, 1000), "s10k.xml": urlset("s10k", 0, 10000), "s50k.xml": urlset("s50k", 0, 50000),
             "s100k-index.xml": index(["s100k-a.xml", "s100k-b.xml"]),
             "s100k-a.xml": urlset("s100k", 0, 50000), "s100k-b.xml": urlset("s100k", 50000, 100000),
             "s100kgz-index.xml": index(["s100kgz-a.xml.gz", "s100kgz-b.xml.gz"]),
             "s100kgz-a.xml.gz": gzip.compress(urlset("s100kgz", 0, 50000)),
             "s100kgz-b.xml.gz": gzip.compress(urlset("s100kgz", 50000, 100000))}
    for name, data in files.items():
        with open(os.path.join(D, name), "wb") as f:
            f.write(data)
        print(name, len(data))


if __name__ == "__main__":
    main()
