"""Semantic similarity and content clustering, free and local (no AI service, no download).

Each page's main text is reduced, during the crawl's own parse, to its 24 most frequent meaningful words. After the
crawl those become TF-IDF vectors (hashed into 512 dimensions), which are

* grouped into topics with spherical k-means (each topic is named by its three strongest words), stored on the page
  as facts.topic so Pages filters and the Topics tab list them, and
* compared within each topic: two pages with at least 50 words whose vectors point the same way (cosine >= 0.92) cover
  the same topic, which splits rankings between them. Pages that are near-duplicates by text fingerprint are
  already reported as such and are left out here.

Deterministic: the same pages give the same topics.
"""
from __future__ import annotations

import math
import zlib
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

DIM = 512
TERMS = 24
MIN_TERMS = 5
MIN_WORDS_SIMILAR = 50
SIMILAR_AT = 0.92
MAX_TOPICS = 30
SAMPLE = 40_000
BLOCK = 4_000

STOP = set("""a about above after again against all also am an and any are aren as at be because been before being below
between both but by can cannot could did do does doing don down during each else even ever every few for from further get
got had has have having he her here hers herself him himself his how however i if in into is isn it its itself just let
like ll may me might more most much must my myself no nor not now of off on once one only or other our ours ourselves out
over own per please re same she should so some such than that the their theirs them themselves then there these they this
those through to too under until up upon us use used using ve very via was we were what when where which while who whom
why will with within without would yet you your yours yourself yourselves www http https com html read more click here
home page menu search login sign cookie cookies accept privacy terms copyright reserved rights""".split())


def page_terms(words: List[str]) -> str:
    """The page's strongest words, most frequent first ("" when there are too few). A trailing ! marks a page long
    enough to judge similarity on."""
    c = Counter(w for w in words if len(w) >= 3 and w not in STOP and not w.isdigit() and not w[0].isdigit())
    if len(c) < MIN_TERMS:
        return ""
    top = [w for w, _ in sorted(c.items(), key=lambda x: (-x[1], x[0]))[:TERMS]]
    return " ".join(top) + (" !" if len(words) >= MIN_WORDS_SIMILAR else "")


def _slot(term: str) -> Tuple[int, float]:
    h = zlib.crc32(term.encode("utf-8"))
    return h % DIM, (1.0 if (h >> 16) & 1 else -1.0)


def _vectors(docs: List[List[str]], idf: Dict[str, float]) -> np.ndarray:
    X = np.zeros((len(docs), DIM), dtype=np.float32)
    for i, terms in enumerate(docs):
        for rank, t in enumerate(terms):
            w = idf.get(t)
            if w:
                j, sign = _slot(t)
                X[i, j] += sign * w / (1.0 + 0.15 * rank)
    n = np.linalg.norm(X, axis=1, keepdims=True)
    n[n == 0] = 1.0
    return X / n


def _kmeans(X: np.ndarray, k: int, it: int = 20) -> np.ndarray:
    rng = np.random.default_rng(7)
    c = [X[rng.integers(len(X))]]
    d = np.full(len(X), np.inf, dtype=np.float32)
    for _ in range(1, k):                                   # k-means++ on cosine distance
        d = np.minimum(d, 1.0 - X @ c[-1])
        d = np.clip(d, 0, None)
        p = d / d.sum() if d.sum() > 0 else None
        c.append(X[rng.choice(len(X), p=p)])
    C = np.stack(c)
    for _ in range(it):
        lab = np.argmax(X @ C.T, axis=1)
        newC = np.zeros_like(C)
        np.add.at(newC, lab, X)
        n = np.linalg.norm(newC, axis=1, keepdims=True)
        empty = (n[:, 0] == 0)
        newC[~empty] /= n[~empty]
        newC[empty] = C[empty]
        if np.allclose(newC, C, atol=1e-5):
            break
        C = newC
    return C


def analyse(terms: Dict[str, str], text_fps: Optional[Dict[str, int]] = None, near_bits: int = 3) -> Dict[str, Any]:
    urls = [u for u, t in terms.items() if t]
    docs = [terms[u].replace(" !", "").split() for u in urls]
    long_ = np.array([terms[u].endswith(" !") for u in urls], dtype=bool)
    n = len(urls)
    if n < 6:
        return {"pages": n, "topics": [], "page_topic": {}, "similar": {}}
    df = Counter(t for d in docs for t in set(d))
    idf = {t: math.log((1 + n) / (1 + c)) + 1.0 for t, c in df.items() if c >= 2 and c <= 0.6 * n}
    X = _vectors(docs, idf)
    k = max(2, min(MAX_TOPICS, int(round(math.sqrt(n / 4)))))
    sample = X[:: max(1, n // SAMPLE)] if n > SAMPLE else X
    C = _kmeans(sample, min(k, len(sample)))
    lab = np.concatenate([np.argmax(X[i:i + 20_000] @ C.T, axis=1) for i in range(0, n, 20_000)])

    # name each topic by its strongest words
    weight: Dict[int, Counter] = defaultdict(Counter)
    for i, d in enumerate(docs):
        for rank, t in enumerate(d):
            if t in idf:
                weight[int(lab[i])][t] += idf[t] / (1.0 + 0.15 * rank)
    members: Dict[int, List[int]] = defaultdict(list)
    for i, c in enumerate(lab):
        members[int(c)].append(i)
    topics, names = [], {}
    for cid, idx in sorted(members.items(), key=lambda x: -len(x[1])):
        name = ", ".join(t for t, _ in weight[cid].most_common(3)) or "(no clear topic)"
        base, j = name, 2
        while name in names.values():
            name, j = f"{base} ({j})", j + 1
        names[cid] = name
        topics.append({"topic": name, "pages": len(idx), "examples": [urls[i] for i in idx[:3]]})

    # semantically similar pairs, within a topic
    fps = text_fps or {}
    similar: Dict[str, Tuple[str, float]] = {}
    for cid, idx in members.items():
        idx = [i for i in idx if long_[i]]
        if len(idx) < 2 or len(idx) > BLOCK:
            continue
        M = X[idx]
        S = M @ M.T
        np.fill_diagonal(S, -1)
        best = np.argmax(S, axis=1)
        for a, b in enumerate(best):
            s = float(S[a, b])
            if s < SIMILAR_AT:
                continue
            ua, ub = urls[idx[a]], urls[idx[b]]
            fa, fb = fps.get(ua), fps.get(ub)
            if fa is not None and fb is not None and bin(int(fa) ^ int(fb)).count("1") <= near_bits:
                continue                                    # a near-duplicate, reported as such
            similar[ua] = (ub, round(s, 3))
    return {"pages": n, "topics": topics, "page_topic": {urls[i]: names[int(c)] for i, c in enumerate(lab)}, "similar": similar}
