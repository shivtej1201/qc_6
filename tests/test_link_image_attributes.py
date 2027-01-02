"""Link title / target and image title / decoding / fetchpriority / sizes: parsed from the tag, kept per page and
address (the first non-empty value, as rel), written to the crawl file, and old crawl files gain the columns."""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "engine"))

from qcv5.audit.on_page_schema import ensure_on_page_image_schema  # noqa: E402
from qcv5.crawler.on_page_audit_engine import extract_on_page_images, extract_on_page_urls  # noqa: E402

URL = "https://shop.example.test/p/1"
PAGE = """<html><head><title>T</title><meta property="og:image" content="/img/share.png"></head><body>
<a href="/a">First, no attributes</a>
<a href="/a" title="  Go   to A " target="_blank">Second, with both</a>
<a href="/a" title="Third" target="_self">Third</a>
<a href="/b">No attributes anywhere</a>
<img src="/img/x.png" alt="X" width="4" height="4">
<img src="/img/x.png" alt="X" width="4" height="4" title="The X" decoding="async" fetchpriority="high"
     sizes="(max-width: 600px) 100vw, 50vw">
</body></html>"""


def _links():
    _, rels, parser = extract_on_page_urls(URL, URL, PAGE)
    return {r["normalized_found_url"].rsplit("/", 1)[-1]: r for r in rels}, parser


def test_link_title_and_target_first_non_empty_value_on_the_page():
    links, _ = _links()
    assert links["a"]["occurrence_count"] == 3
    assert (links["a"]["link_title"], links["a"]["link_target"]) == ("Go to A", "_blank")  # whitespace folded
    assert (links["b"]["link_title"], links["b"]["link_target"]) == ("", "")


def test_image_attributes_first_non_empty_value_and_none_for_a_meta_image():
    _, parser = _links()
    _, imgs = extract_on_page_images(parser, "shop.example.test")
    x = next(i for i in imgs if i["normalized_image_url"].endswith("/img/x.png"))
    assert x["occurrence_count"] == 2
    assert (x["title_attr"], x["decoding"], x["fetchpriority"], x["sizes"]) == (
        "The X", "async", "high", "(max-width: 600px) 100vw, 50vw")
    share = next(i for i in imgs if i["normalized_image_url"].endswith("/img/share.png"))
    assert (share["title_attr"], share["decoding"], share["fetchpriority"], share["sizes"]) == ("", "", "", "")


def test_an_old_crawl_file_gains_the_columns_with_empty_defaults(tmp_path):
    db = tmp_path / "coverage.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE on_page_link_relationships (id INTEGER PRIMARY KEY, job_id TEXT, found_url TEXT)")
    ensure_on_page_image_schema(c)                                    # the real image schema ...
    for col in ("title_attr", "decoding", "fetchpriority", "sizes"):  # ... as a file made before these columns
        c.execute(f"ALTER TABLE on_page_image_relationships DROP COLUMN {col}")
    for col in ("link_title", "link_target"):
        c.execute(f"ALTER TABLE on_page_link_relationships DROP COLUMN {col}")
    c.execute("INSERT INTO on_page_link_relationships (job_id, found_url) VALUES ('J', '/a')")
    need = [r[1] for r in c.execute("PRAGMA table_info(on_page_image_relationships)") if r[3] and r[4] is None and not r[5]]
    c.execute(f"INSERT INTO on_page_image_relationships ({', '.join(need)}) VALUES ({', '.join('?' * len(need))})",
              ["J"] * len(need))
    ensure_on_page_image_schema(c)
    ensure_on_page_image_schema(c)                                    # idempotent
    assert c.execute("SELECT link_title, link_target FROM on_page_link_relationships").fetchone() == ("", "")
    assert c.execute("SELECT title_attr, decoding, fetchpriority, sizes FROM on_page_image_relationships"
                     ).fetchone() == ("", "", "", "")
