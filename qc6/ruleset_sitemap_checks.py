"""SEO / GEO / AEO ruleset backlog: the sitemaps' extensions (Google's image, video and news sitemaps, hreflang
alternates), from the sitemap files a whole-site check read. Nothing is fetched again. New rules, so not scored (D4).

The sitemap reader checks each <url> entry's extensions (qcv5 sitemap_extractor.ext_entry) into the file's
"extensions" record: how many entries use each, how many break it, a few examples. Per file (subject and page: the
sitemap's address, like the sitemap file rules):

  SITEMAP_IMAGE_ENTRY_INVALID     <image:image> without an http(s) <image:loc> (DISC-015)
  SITEMAP_VIDEO_ENTRY_INVALID     <video:video> without its thumbnail, title, description, or content / player address
                                  (DISC-016, MEDIA-009)
  SITEMAP_NEWS_ENTRY_INVALID      <news:news> without its publication name and language, a W3C publication date or a
                                  title (DISC-017)
  SITEMAP_HREFLANG_INVALID        hreflang alternates with an invalid code, two addresses for one code, or without the
                                  entry's own address (INTL-015)
For the site (subject: the host):
  IMAGE_SITEMAP_MISSING           a site with many images (IMAGE_HEAVY distinct images on its pages) whose sitemaps
                                  list none (IMG-015): image sitemaps help images be found; optional, so "could add"
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

ENTRY_RULES = {"image": "SITEMAP_IMAGE_ENTRY_INVALID", "video": "SITEMAP_VIDEO_ENTRY_INVALID",
               "news": "SITEMAP_NEWS_ENTRY_INVALID", "hreflang": "SITEMAP_HREFLANG_INVALID"}
RULES = tuple(ENTRY_RULES.values()) + ("IMAGE_SITEMAP_MISSING",)
CONCLUSIVE = ("ok",)              # only a file that was read has entries to check
IMAGE_HEAVY = 200                 # IMAGE_SITEMAP_MISSING: distinct images on the site's pages
WHAT = {"image": "image entries", "video": "video entries", "news": "news entries", "hreflang": "hreflang alternates"}


def compact(ext: Any) -> Optional[Dict[str, Any]]:
    """The reader's extensions record, bounded, for the per-file list (sitemap_audit.file_records)."""
    if not isinstance(ext, dict):
        return None
    out: Dict[str, Any] = {}
    for k in ENTRY_RULES:
        out[k] = int(ext.get(k) or 0)
        out[f"{k}_bad"] = int(ext.get(f"{k}_bad") or 0)
    ex = ext.get("examples") if isinstance(ext.get("examples"), dict) else {}
    out["examples"] = {k: [str(x)[:300] for x in list(ex.get(k) or [])[:5]] for k in ENTRY_RULES}
    return out


def findings(rec: Optional[Dict[str, Any]]) -> List[Tuple[str, str, str, Dict[str, Any]]]:
    """(rule, sitemap address, value, evidence) for each file and extension with entries that break it."""
    out = []
    for f in (rec or {}).get("files") or []:
        ext, url = f.get("ext"), f.get("url")
        if not url or f.get("outcome") not in CONCLUSIVE or not isinstance(ext, dict):
            continue
        for kind, rule in ENTRY_RULES.items():
            bad = int(ext.get(f"{kind}_bad") or 0)
            if not bad:
                continue
            examples = list((ext.get("examples") or {}).get(kind) or [])
            value = f"{bad:,} of {int(ext.get(kind) or 0):,} {WHAT[kind]} are incomplete or invalid" + \
                (f": {examples[0]}" if examples else "")
            out.append((rule, url, value[:300], {"component": "Sitemap", "sitemap": url, "detail": value[:300],
                                                 "entries": int(ext.get(kind) or 0), "invalid": bad,
                                                 "examples": examples}))
    return out


def judged(rec: Optional[Dict[str, Any]]) -> Dict[str, set]:
    """rule -> sitemap addresses decided, as sitemap_audit.judged: every sitemap (the rule left out) when the reader saw
    the whole tree, every file answered and every file read has an extensions record; else the files read that have
    one. No record: nothing judged."""
    files = (rec or {}).get("files") or []
    if not files:
        return {r: set() for r in ENTRY_RULES.values()}
    done = {f["url"] for f in files if f.get("outcome") in CONCLUSIVE and isinstance(f.get("ext"), dict)}
    read = [f for f in files if f.get("outcome") in CONCLUSIVE]
    from qc6 import sitemap_audit
    if not rec.get("cut") and all(f["outcome"] in sitemap_audit.CONCLUSIVE for f in files) and \
            all(isinstance(f.get("ext"), dict) for f in read):
        return {}
    return {r: set(done) for r in ENTRY_RULES.values()}


def images_listed(rec: Optional[Dict[str, Any]]) -> Optional[int]:
    """Entries with an <image:image> across the sitemaps read, or None when some file read has no extensions record
    (or nothing was read)."""
    read = [f for f in (rec or {}).get("files") or [] if f.get("outcome") in CONCLUSIVE and int(f.get("urls") or 0)]
    if not read or not all(isinstance(f.get("ext"), dict) for f in read):
        return None
    return sum(int(f["ext"].get("image") or 0) for f in read)


def image_sitemap_missing(rec: Optional[Dict[str, Any]], images: Iterable[str]) -> Tuple[bool, Optional[str]]:
    """(judged, value or None) for IMAGE_SITEMAP_MISSING. images: the distinct images on the site's pages. Judged when
    the reader saw the whole tree and every file read has its extensions record."""
    from qc6 import sitemap_audit
    files = (rec or {}).get("files") or []
    listed = images_listed(rec)
    if listed is None or rec.get("cut") or not all(f["outcome"] in sitemap_audit.CONCLUSIVE for f in files):
        return False, None
    n = len(set(images))
    if n < IMAGE_HEAVY or listed:
        return True, None
    return True, f"{n:,} different images on the site's pages, and no sitemap lists any (<image:image>)"
