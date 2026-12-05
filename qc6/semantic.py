"""Semantic similarity and content clustering, free and local (no AI service, no download).

Each page's main text is reduced, during the crawl's own parse, to its 24 most frequent meaningful words. After the
crawl those become TF-IDF vectors (hashed into 512 dimensions), which are

* grouped into topics with spherical k-means (each topic is named by its three strongest words), stored on the page
  as facts.topic so Pages filters and the Topics tab list them, and
* compared within each topic: two pages with at least 50 words whose vectors point the same way (cosine >= 0.92) cover
  the same topic, which splits rankings between them. Pages that are near-duplicates by text fingerprint are
  already reported as such and are left out here.

* pages whose text is far from everything else on the site (the bottom tail of similarity to the site's centre,
  with at least 30 pages analysed) are reported as low relevance: off-topic, thin or misplaced.

Optional AI embeddings (QC6_EMBED_MODEL, with QC6_EMBED_PROVIDER = ollama (default, local), openai or gemini): the
first QC6_EMBED_MAX pages' main text (default 20,000 pages, 800 characters each) is embedded instead of the word
vectors; the similar threshold becomes QC6_EMBED_SIMILAR_AT (default 0.95). With a cloud provider that text is sent
to it. If the service fails, QC falls back to the word vectors and says so in the check's summary.

Deterministic: the same pages give the same topics.
"""
from __future__ import annotations

import math
import os
import zlib
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

DIM = 512
TERMS = 24
MIN_TERMS = 5
MIN_WORDS_SIMILAR = 50
SIMILAR_AT = 0.92
MAX_TOPICS = 30
SAMPLE = 40_000
LOW_MIN_PAGES = 30
LOW_Z = 2.5
EMBED_TEXT = 800


def embed_config() -> Optional[Dict[str, str]]:
    model = os.environ.get("QC6_EMBED_MODEL", "").strip()
    if not model:
        return None
    prov = os.environ.get("QC6_EMBED_PROVIDER", "ollama").strip().lower()
    if prov not in ("ollama", "openai", "gemini"):
        prov = "ollama"
    return {"provider": prov, "model": model, "max": os.environ.get("QC6_EMBED_MAX", "20000")}


def embed_max() -> int:
    c = embed_config()
    try:
        return int(c["max"]) if c else 0
    except ValueError:
        return 20_000


async def embed(texts: Sequence[str], batch: int = 64) -> np.ndarray:
    """Vectors (normalised) for texts from the configured embedding service. Raises on any failure."""
    from qc6 import ai
    c = embed_config()
    if not c:
        raise RuntimeError("no embedding model configured")
    out: List[List[float]] = []
    async with ai._client(120) as cl:
        for i in range(0, len(texts), batch):
            part = [t[:EMBED_TEXT * 2] for t in texts[i:i + batch]]
            if c["provider"] == "ollama":
                base = os.environ.get("QC6_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
                r = await cl.post(f"{base}/api/embed", json={"model": c["model"], "input": part})
                r.raise_for_status()
                out.extend(r.json()["embeddings"])
            elif c["provider"] == "openai":
                base = os.environ.get("QC6_OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
                r = await cl.post(f"{base}/embeddings", json={"model": c["model"], "input": part},
                                  headers={"Authorization": f"Bearer {ai._key('openai')}"})
                r.raise_for_status()
                out.extend(d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"]))
            else:
                m = c["model"] if c["model"].startswith("models/") else "models/" + c["model"]
                r = await cl.post(f"https://generativelanguage.googleapis.com/v1beta/{m}:batchEmbedContents",
                                  json={"requests": [{"model": m, "content": {"parts": [{"text": t}]}} for t in part]},
                                  headers={"x-goog-api-key": ai._key("gemini")})
                r.raise_for_status()
                out.extend(e["values"] for e in r.json()["embeddings"])
    X = np.asarray(out, dtype=np.float32)
    if X.ndim != 2 or len(X) != len(texts):
        raise RuntimeError("the embedding service answered with the wrong number of vectors")
    n = np.linalg.norm(X, axis=1, keepdims=True)
    n[n == 0] = 1.0
    return X / n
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


def analyse(terms: Dict[str, str], text_fps: Optional[Dict[str, int]] = None, near_bits: int = 3,
            vectors: Optional[Dict[str, np.ndarray]] = None, similar_at: float = SIMILAR_AT) -> Dict[str, Any]:
    """vectors: AI embeddings per page; when given, only pages that have one are analysed."""
    urls = [u for u, t in terms.items() if t and (vectors is None or u in vectors)]
    docs = [terms[u].replace(" !", "").split() for u in urls]
    long_ = np.array([terms[u].endswith(" !") for u in urls], dtype=bool)
    n = len(urls)
    if n < 6:
        return {"pages": n, "topics": [], "page_topic": {}, "similar": {}, "low_relevance": {}}
    df = Counter(t for d in docs for t in set(d))
    idf = {t: math.log((1 + n) / (1 + c)) + 1.0 for t, c in df.items() if c >= 2 and c <= 0.6 * n}
    X = np.stack([vectors[u] for u in urls]).astype(np.float32) if vectors is not None else _vectors(docs, idf)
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
            if s < similar_at:
                continue
            ua, ub = urls[idx[a]], urls[idx[b]]
            fa, fb = fps.get(ua), fps.get(ub)
            if fa is not None and fb is not None and bin(int(fa) ^ int(fb)).count("1") <= near_bits:
                continue                                    # a near-duplicate, reported as such
            similar[ua] = (ub, round(s, 3))
    # low relevance: far below the site's usual similarity to its own centre
    low: Dict[str, float] = {}
    if n >= LOW_MIN_PAGES:
        centre = X.mean(axis=0)
        nc = float(np.linalg.norm(centre))
        if nc > 0:
            sims = X @ (centre / nc)
            mu, sd = float(sims.mean()), float(sims.std())
            if sd > 0:
                for i in np.where((sims < mu - LOW_Z * sd) & long_)[0]:
                    low[urls[int(i)]] = round(float(sims[int(i)]), 3)
    return {"pages": n, "topics": topics, "page_topic": {urls[i]: names[int(c)] for i, c in enumerate(lab)}, "similar": similar,
            "low_relevance": low}
