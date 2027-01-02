"""Cost of content analysis per page, beside the crawl's shared HTML parse.

  PYTHONPATH=engine:. python scripts/bench_content_quality.py

Two kinds of page, each built from neutral text: "repeated" pages repeat the same paragraphs (template text: menus,
footers, notices), "different" pages have a new paragraph every time (the worst case: nothing is reused). Each figure
is the median of 30 pages on one thread; the block cache is emptied before each different page.
"""
import random
import statistics
import sys
import time

sys.path[:0] = ["engine", "."]
from qc6 import content_quality as C  # noqa: E402
from qcv5.crawler.html_tee import TeeParser  # noqa: E402

WORDS = ("the a of and to in we our you your team office client service plan report tax payroll audit review "
         "record file month year week day time help clear simple fast local small business every new each page "
         "call write visit open close offer price fee cost free first next last early late good best full short "
         "long city road house shop store order deliver return check answer question guide support people").split()
FIXED = ("Our team helps small businesses with tax, payroll and audits. We answer every question within a day, "
         "and our fees are clear before the work begins. Call us or visit the office on weekdays.")


def sentence(rng: random.Random) -> str:
    w = [rng.choice(WORDS) for _ in range(rng.randint(8, 22))]
    return " ".join(w).capitalize() + "."


def page(n: int, rng: random.Random, repeated: bool) -> str:
    def para() -> str:
        return FIXED if repeated else " ".join(sentence(rng) for _ in range(3))
    body = "".join(f"<section><h2>{'Our services' if repeated else sentence(rng)[:40]}</h2><p>{para()}</p>"
                   f"<p>{para()}</p><ul><li>{'Clear fees' if repeated else sentence(rng)[:40]}</li></ul></section>"
                   for _ in range(n))
    return (f"<html lang='en'><head><title>Services</title></head><body><header><nav><a href='/'>Home</a></nav></header>"
            f"<main><h1>Services</h1>{body}</main><footer><p>Open on weekdays.</p></footer></body></html>")


def measure(n: int, repeated: bool) -> None:
    rng = random.Random(n)
    base, withcq, words = [], [], 0
    for i in range(30):
        html = page(n, rng, repeated)
        if not repeated:
            getattr(C, "_BLOCK_CACHE", {}).clear()       # (a version without the cache has nothing to empty)
        t = time.perf_counter()
        TeeParser([]).run(html, [])
        base.append(time.perf_counter() - t)
        t = time.perf_counter()
        p = C.BlockParser()
        TeeParser([p]).run(html, [p])
        rec = C.analyse(html, f"https://shop.example/{i}", fed=p)
        withcq.append(time.perf_counter() - t)
        words = rec["stats"]["words"]
    b, w = statistics.median(base) * 1000, statistics.median(withcq) * 1000
    print(f"{'repeated' if repeated else 'different':9s} {len(html) / 1024:6.1f} KB {words:6d} words  "
          f"parse {b:6.2f} ms  content analysis adds {w - b:7.2f} ms")


if __name__ == "__main__":
    for repeated in (True, False):
        for n in (5, 30, 120):
            measure(n, repeated)
