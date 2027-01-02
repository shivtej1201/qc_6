import asyncio
import gzip
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Dict, List, Set, Any, Optional, Tuple
import httpx

from qcv5.core.config import settings
from qcv5.crawler.robots_rules import Robots
from qcv5.crawler.url_normalizer import URLNormalizer
from qcv5.crawler.diagnostics_403 import Diagnostics403
from qcv5.crawler.retry_policy import RETRY_AFTER_CAP_SEC, TRANSIENT_STATUSES, retry_after_seconds, retry_delay

SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
SITEMAP_MAX_URLS = 50_000                       # sitemaps.org per-file limits (the 50 MB one: max_response_size)
# W3C Datetime (https://www.w3.org/TR/NOTE-datetime), the format sitemaps.org names for <lastmod>: YYYY, YYYY-MM,
# YYYY-MM-DD, or a full date with hh:mm[:ss[.s]] and a time zone (Z or +hh:mm / -hh:mm)
_LASTMOD_RE = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2})(?:T(\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(Z|[+-](\d{2}):(\d{2})))?)?)?$")
LASTMOD_FUTURE_GRACE_S = 86400                  # a day ahead: time zones and clocks; later than that is "in the future"


def lastmod_ok(value: str) -> bool:
    """A W3C Datetime that is also a real date and time: 2026-13, 2026-02-30, 25:00 or +24:00 have the right shape but
    are no date. YYYY and YYYY-MM are valid (the W3C note's year and year-month forms)."""
    m = _LASTMOD_RE.match(value or "")
    if not m:
        return False
    import datetime
    y, mo, d, hh, mi, ss, _tz, th, tm = m.groups()
    try:
        datetime.date(int(y), int(mo or 1), int(d or 1))
    except ValueError:
        return False
    if hh is not None and (int(hh) > 23 or int(mi) > 59 or (ss is not None and int(ss) > 59)):
        return False
    if th is not None and (int(th) > 23 or int(tm) > 59):
        return False
    return True


def lastmod_when(value: str):
    """The earliest moment a valid <lastmod> can mean, as an aware UTC datetime (a date without a time zone: midnight
    UTC); None when the value isn't a valid W3C Datetime."""
    if not lastmod_ok(value):
        return None
    import datetime
    y, mo, d, hh, mi, ss, tz, th, tm = _LASTMOD_RE.match(value).groups()
    when = datetime.datetime(int(y), int(mo or 1), int(d or 1), int(hh or 0), int(mi or 0), int(ss or 0),
                             tzinfo=datetime.timezone.utc)
    if th is not None:
        off = datetime.timedelta(hours=int(th), minutes=int(tm))
        when = when - off if tz.startswith("+") else when + off
    return when


def lastmod_stats(fmt: Dict[str, Any]) -> Dict[str, int]:
    """Per-file <lastmod> evidence for the inventory: entries without one, not W3C dates, more than a day ahead."""
    return {"missing": int(fmt.get("lastmod_missing") or 0), "invalid": int(fmt.get("lastmod_invalid") or 0),
            "future": int(fmt.get("lastmod_future") or 0)}


def format_issues(fmt: Dict[str, Any], kind: str, entries: int) -> List[str]:
    """What breaks the sitemaps.org format in one parsed file (the counts _stream_parse records): plain sentences, empty
    when the file follows the protocol. Reported only: which URLs are extracted doesn't change."""
    out: List[str] = []
    if fmt.get("malformed"):
        out.append(f"the file is not well-formed XML ({str(fmt['malformed'])[:120]}); QC read the {entries:,} <loc> "
                   "addresses it could recover")
    ns = fmt.get("namespace")
    if ns == "":
        out.append(f"the <{kind}> root has no sitemap namespace (expected xmlns=\"{SITEMAP_NS}\")")
    elif ns and ns != SITEMAP_NS:
        out.append(f"the <{kind}> root uses namespace '{ns[:120]}', not {SITEMAP_NS}")
    if fmt.get("empty_loc"):
        out.append(f"{fmt['empty_loc']} entries without a <loc> address (skipped)")
    if fmt.get("relative_loc"):
        out.append(f"{fmt['relative_loc']} <loc> addresses are relative, not absolute URLs (read against the sitemap address)")
    if fmt.get("invalid_loc"):
        out.append(f"{fmt['invalid_loc']} <loc> addresses are not http(s) URLs (skipped)")
    if fmt.get("unexpected"):
        names = ", ".join(f"<{t}>" for t in sorted(fmt.get("unexpected_tags") or [])[:5])
        out.append(f"{fmt['unexpected']} elements a <{kind}> may not contain ({names}; ignored)")
    if fmt.get("lastmod_invalid"):
        out.append(f"{fmt['lastmod_invalid']} <lastmod> values are not W3C dates")
    if entries > SITEMAP_MAX_URLS:
        out.append(f"{entries:,} entries: more than the {SITEMAP_MAX_URLS:,} a sitemap file may list")
    return out


# sitemap extensions (Google's image, video and news sitemaps; hreflang alternates): checked per entry, reported apart
# from the sitemaps.org format (format_issues), in each file's "extensions" record
NS_IMAGE = "http://www.google.com/schemas/sitemap-image/1.1"
NS_VIDEO = "http://www.google.com/schemas/sitemap-video/1.1"
NS_NEWS = "http://www.google.com/schemas/sitemap-news/0.9"
EXT_KINDS = ("image", "video", "news", "hreflang")
EXT_EXAMPLES = 5
_HREFLANG = re.compile(r"^(?:x-default|[a-z]{2,3}(?:-[a-z]{4})?(?:-(?:[a-z]{2}|\d{3}))?)$", re.I)


def _ext_new() -> Dict[str, Any]:
    return {k: 0 for k in EXT_KINDS} | {f"{k}_bad": 0 for k in EXT_KINDS} | {"examples": {k: [] for k in EXT_KINDS}}


def _ext_note(ext: Dict[str, Any], kind: str, loc: str, why: str) -> None:
    ext[f"{kind}_bad"] += 1
    if len(ext["examples"][kind]) < EXT_EXAMPLES:
        ext["examples"][kind].append(f"{loc[:200]}: {why}")


_GOOGLE_NS = "{http://www.google.com/schemas/sitemap-"
_T_IMAGE, _T_VIDEO, _T_NEWS = f"{{{NS_IMAGE}}}image", f"{{{NS_VIDEO}}}video", f"{{{NS_NEWS}}}news"
_I_LOC = f"{{{NS_IMAGE}}}loc"
_V = {k: f"{{{NS_VIDEO}}}{k}" for k in ("thumbnail_loc", "title", "description", "content_loc", "player_loc")}
_N = {k: f"{{{NS_NEWS}}}{k}" for k in ("publication", "name", "language", "publication_date", "title")}
_CODE_OK: Dict[str, bool] = {}


def _text(el, tag: str) -> str:
    c = el.find(tag) if el is not None else None
    return (c.text or "").strip() if c is not None else ""


def _http(v: str) -> bool:
    return v[:8].lower().startswith(("http://", "https://"))


def _code_ok(code: str) -> bool:
    ok = _CODE_OK.get(code)
    if ok is None:
        ok = bool(_HREFLANG.match(code))
        if len(_CODE_OK) < 1000:
            _CODE_OK[code] = ok
    return ok


def ext_entry(ext: Dict[str, Any], loc: str, el, alternates: List[Dict[str, str]]) -> None:
    """Check one <url> entry's extensions into ext (_ext_new): the counts of entries that use each and of those that
    break it, with a few examples. Image: each <image:image> needs an http(s) <image:loc>. Video: <video:thumbnail_loc>,
    <video:title>, <video:description> and <video:content_loc> or <video:player_loc>. News: <news:publication> with
    <news:name> and <news:language>, a W3C <news:publication_date> and <news:title>. Hreflang: valid language codes,
    one address per code, and the entry's own address among them."""
    seen = set()
    for sub in el:
        tag = sub.tag
        if not isinstance(tag, str) or not tag.startswith(_GOOGLE_NS):
            continue
        if tag == _T_IMAGE:
            kind = "image"
            why = "" if _http(_text(sub, _I_LOC)) else "an <image:image> without an http(s) <image:loc>"
        elif tag == _T_VIDEO:
            kind = "video"
            lacks = [f"<video:{k}>" for k in ("thumbnail_loc", "title", "description") if not _text(sub, _V[k])]
            if not (_http(_text(sub, _V["content_loc"])) or _http(_text(sub, _V["player_loc"]))):
                lacks.append("<video:content_loc> or <video:player_loc>")
            why = f"a <video:video> without {', '.join(lacks)}" if lacks else ""
        elif tag == _T_NEWS:
            kind = "news"
            pub = sub.find(_N["publication"])
            lacks = [f"<news:{k}>" for k, v in (("name", _text(pub, _N["name"])),
                                                ("language", _text(pub, _N["language"])),
                                                ("title", _text(sub, _N["title"]))) if not v]
            date = _text(sub, _N["publication_date"])
            if not date:
                lacks.append("<news:publication_date>")
            elif not lastmod_ok(date):
                lacks.append("a W3C <news:publication_date>")
            why = f"a <news:news> without {', '.join(lacks)}" if lacks else ""
        else:
            continue
        if kind not in seen:
            seen.add(kind)
            ext[kind] += 1
        if why:
            _ext_note(ext, kind, loc, why)
    if alternates:
        ext["hreflang"] += 1
        codes: Dict[str, str] = {}
        why = ""
        own = False
        for a in alternates:
            code, href = a.get("hreflang") or "", a.get("href") or ""
            if not _code_ok(code):
                why = f"hreflang {code[:20]!r} isn't a language code"
                break
            key = code.lower()
            if codes.setdefault(key, href) != href:
                why = f"hreflang {code[:20]!r} given two addresses"
                break
            own = own or href == loc
        if not why and not own:
            why = "its own address isn't among its hreflang alternates"
        if why:
            _ext_note(ext, "hreflang", loc, why)


def _strip_tag_ns(tag: str) -> str:
    """Strip XML namespace prefix from tag name."""
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag

class RobotsManager:
    """Caches and evaluates robots.txt policies per domain with SSRF validation."""
    def __init__(self, http_client: httpx.AsyncClient, user_agent: str = "Mozilla/5.0",
                 allow_local: Optional[bool] = None):
        self.http_client = http_client
        self.allow_local = getattr(settings, "ALLOW_LOCAL_TESTING", False) if allow_local is None else allow_local
        self.user_agent = user_agent
        self.parsers: Dict[str, Optional[Robots]] = {}
        self.lock = asyncio.Lock()

    async def get_parser(self, url: str) -> Optional[Robots]:
        """RFC 9309 rules for the URL's origin; None only when the address isn't allowed at all."""
        parsed = urllib.parse.urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        async with self.lock:
            if origin in self.parsers:
                return self.parsers[origin]
            robots_url = f"{origin}/robots.txt"
            if not URLNormalizer.is_safe_url(robots_url, allow_local=self.allow_local):
                self.parsers[origin] = None
                return None
            try:
                headers = {"User-Agent": self.user_agent, "Accept": "text/plain,text/html,*/*"}
                resp = await self.http_client.get(robots_url, headers=headers, timeout=5.0, follow_redirects=True)
                # 200: its rules. 4xx (incl. 401/403 from a CDN): no rules (RFC 9309), so sitemaps aren't wrongly
                # reported as robots-blocked. 5xx / network error: no rules either (QC doesn't guess).
                rb = Robots(resp.text if resp.status_code == 200 else "")
            except Exception:
                rb = Robots("")
            self.parsers[origin] = rb
            return rb

    async def is_allowed(self, url: str) -> bool:
        """Check if URL is permitted by target domain's robots.txt."""
        if not getattr(settings, "RESPECT_ROBOTS", True):
            return True
        try:
            parser = await self.get_parser(url)
            if not parser:
                return False
            return parser.check(url, "QC-Audit")[0]
        except Exception:
            return True


class SitemapExtractor:
    """
    Robust, safe XML sitemap parser supporting:
    - Normal <urlset> sitemaps
    - <sitemapindex> recursive child sitemap discovery
    - Gzip-compressed sitemaps (.xml.gz)
    - Full SSRF protection across all requests and redirects
    - Robots.txt checking
    - URL deduplication and normalization
    - Configurable size, depth, URL count, and timeout limits
    - Root cause 403 and access diagnostics
    """

    def __init__(
        self,
        max_depth: int = 5,
        max_response_size: int = 50 * 1024 * 1024, # 50 MB: the sitemaps.org per-file limit (uncompressed)
        max_urls: int = 300000, # total across an index: enough for a 300K-page audit
        timeout: float = 15.0,
        concurrency: int = 5,
        allow_local: bool = False,
        browser_pool: Optional[Any] = None,
        use_browser_fallback: bool = True,
        max_attempts: int = 3,
        retry_budget_s: float = 30.0,
    ):
        self.max_depth = max_depth
        # Retries of TRANSIENT failures only (retry_policy: timeouts, connection errors, 429, 502-504), one file at a
        # time like every other sitemap request: at most max_attempts requests per file (a timeout: 2, each costs up to
        # `timeout`), and at most retry_budget_s seconds of waiting and retried requests per extraction in all.
        self.max_attempts = max(1, int(max_attempts))
        self.retry_budget_s = max(0.0, float(retry_budget_s))
        self._retry_spent = 0.0
        self.max_response_size = max_response_size
        self.max_urls = max_urls
        self.timeout = timeout
        self.concurrency = concurrency
        self.allow_local = allow_local
        self.browser_pool = browser_pool
        self.use_browser_fallback = use_browser_fallback
        self._owned_browser_pool = False
        
        from qcv5.crawler.safe_net import safe_transport
        self.client = httpx.AsyncClient(
            transport=safe_transport(allow_local=bool(allow_local)),   # pinned to checked addresses; certificates checked
            timeout=httpx.Timeout(connect=5.0, read=self.timeout, write=5.0, pool=5.0),
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) LinkAuditorBot/2.0"},
            follow_redirects=False # Manual redirect tracking for SSRF check
        )
        self.robots_manager = RobotsManager(self.client, user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) LinkAuditorBot/2.0",
                                            allow_local=allow_local or None)
        self.semaphore = asyncio.Semaphore(self.concurrency)

    async def close(self):
        await self.client.aclose()
        if self._owned_browser_pool and self.browser_pool:
            try:
                await self.browser_pool.stop()
            except Exception:
                pass
            self.browser_pool = None

    @staticmethod
    def _safe_parse_xml(content_bytes: bytes, max_nesting_depth: int = 50) -> ET.Element:
        """
        Safely parse XML bytes, preventing entity expansion, XXE vulnerabilities,
        and excessive element nesting.
        """
        if not content_bytes or not content_bytes.strip():
            raise ValueError("Empty XML content")

        header_check = content_bytes[:2048].lower()
        if b"<!doctype" in header_check and b"<!entity" in header_check:
            if b"system" in header_check or b"public" in header_check:
                raise ValueError("External entity declarations in XML DTD are disallowed for security.")
                
        # Parse XML root
        try:
            parser = ET.XMLParser()
            root = ET.fromstring(content_bytes, parser=parser)
        except ET.ParseError as e:
            raise ValueError(f"Malformed XML: {e}")

        # Enforce maximum nesting depth to prevent stack overflow/DOS
        def _check_nesting(element: ET.Element, current_depth: int):
            if current_depth > max_nesting_depth:
                raise ValueError(f"Excessive XML nesting depth exceeded limit of {max_nesting_depth} levels.")
            for child in element:
                _check_nesting(child, current_depth + 1)

        _check_nesting(root, 1)
        return root

    @classmethod
    def _decompress_if_gzip(cls, data: bytes, url_or_filename: str = "", max_size: int = 10 * 1024 * 1024) -> bytes:
        """
        Safely decompress gzip content with strict streaming size checks against
        compression bombs, truncated streams, and malformed headers.
        """
        is_magic = len(data) >= 2 and data[0] == 0x1F and data[1] == 0x8B
        is_ext = url_or_filename.lower().endswith(".gz")
        
        if not is_magic and not is_ext:
            return data

        if len(data) < 10:
            raise ValueError("Corrupted or truncated gzip stream (header too short).")

        import zlib
        try:
            # 16 + zlib.MAX_WBITS specifies gzip format with standard header and CRC32
            decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
            decompressed_chunks = []
            total_decompressed = 0
            chunk_size = 64 * 1024

            for i in range(0, len(data), chunk_size):
                input_chunk = data[i:i + chunk_size]
                out = decompressor.decompress(input_chunk, max_size - total_decompressed + 1)
                total_decompressed += len(out)
                if total_decompressed > max_size:
                    raise ValueError(f"Decompressed XML size exceeded maximum limit of {max_size} bytes (compression bomb detected).")
                decompressed_chunks.append(out)

            tail = decompressor.flush(max_size - total_decompressed + 1)
            total_decompressed += len(tail)
            if total_decompressed > max_size:
                raise ValueError(f"Decompressed XML size exceeded maximum limit of {max_size} bytes (compression bomb detected).")
            decompressed_chunks.append(tail)

            if not decompressor.eof:
                # Incomplete gzip stream or trailing garbage
                raise ValueError("Corrupted or truncated gzip stream (unexpected end of compressed data).")

            return b"".join(decompressed_chunks)

        except ValueError:
            raise
        except Exception as e:
            # Also try standard gzip.decompress as fallback if zlib header variant was used,
            # but still strictly enforce output length
            try:
                out = gzip.decompress(data)
                if len(out) > max_size:
                    raise ValueError(f"Decompressed XML size exceeded maximum limit of {max_size} bytes (compression bomb detected).")
                return out
            except ValueError:
                raise
            except Exception:
                raise ValueError(f"Corrupted or truncated gzip stream: {e}")

    async def _fetch_with_browser(self, url: str) -> Tuple[bytes, int, Dict[str, str], List[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """
        Human-like browser fallback using Playwright Chromium when HTTP client
        is blocked by edge WAF (e.g. Akamai bot protection).
        Preserves SSRF protection, redirect tracking, and max size limits.
        """
        if not URLNormalizer.is_safe_url(url, allow_local=self.allow_local):
            diag = Diagnostics403.classify(
                status_code=403,
                headers={},
                stage="sitemap_browser_download",
                robots_allowed=True,
                error_type="SSRF_PROHIBITED"
            )
            return b"", 403, {}, [], diag

        redirect_chain = []
        page = None
        try:
            if not self.browser_pool or not getattr(self.browser_pool, "context", None):
                from qcv5.crawler.browser import BrowserPool
                self.browser_pool = BrowserPool()
                await self.browser_pool.start()
                self._owned_browser_pool = True

            page = await self.browser_pool.get_page()
            if not page:
                diag = Diagnostics403.classify(
                    status_code=503,
                    headers={},
                    stage="sitemap_browser_download",
                    error_type="Browser page unavailable"
                )
                return b"", 503, {}, [], diag

            def handle_response(response):
                if response.request.resource_type == "document" and response.status in [301, 302, 303, 307, 308]:
                    redirect_chain.append({"url": response.url, "status": response.status})

            page.on("response", handle_response)

            try:
                timeout_ms = int(max(self.timeout, 30.0) * 1000)
                response = await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                if not response:
                    diag = Diagnostics403.classify(
                        status_code=0,
                        headers={},
                        stage="sitemap_browser_download",
                        error_type="No response from browser"
                    )
                    return b"", 0, {}, redirect_chain, diag

                status_code = response.status
                headers = dict(response.headers)
                body = await response.body()

                # SSRF validation on destination URL after browser redirects
                if response.url and response.url != url:
                    if not URLNormalizer.is_safe_url(response.url, allow_local=self.allow_local):
                        diag = Diagnostics403.classify(
                            status_code=403,
                            headers=headers,
                            stage="sitemap_browser_download",
                            error_type="SSRF_PROHIBITED"
                        )
                        return b"", 403, {}, redirect_chain, diag

                # Check max response size
                if len(body) > self.max_response_size:
                    raise ValueError(f"Response size exceeded limit of {self.max_response_size} bytes")

                # If status is 200, check if it's an interactive challenge or clean sitemap
                if status_code == 200:
                    body_snippet = body[:4096].decode("utf-8", errors="ignore")
                    body_indicators = Diagnostics403.inspect_html_body(body_snippet)
                    if body_indicators.get("challenge_detected"):
                        diag = Diagnostics403.classify(
                            status_code=403,
                            headers=headers,
                            body_snippet=body_snippet,
                            stage="sitemap_browser_download",
                            robots_allowed=True
                        )
                        return body, 403, headers, redirect_chain, diag

                    return body, 200, headers, redirect_chain, None

                # Non-200 from browser
                diag = Diagnostics403.classify(
                    status_code=status_code,
                    headers=headers,
                    body_snippet=body[:2048].decode("utf-8", errors="ignore"),
                    stage="sitemap_browser_download",
                    robots_allowed=True,
                    redirect_chain=redirect_chain
                )
                return body, status_code, headers, redirect_chain, diag

            finally:
                page.remove_listener("response", handle_response)

        except Exception as e:
            err_str = str(e)
            diag = Diagnostics403.classify(
                status_code=0,
                headers={},
                stage="sitemap_browser_download",
                robots_allowed=True,
                redirect_chain=redirect_chain,
                error_type="Timeout" if "timeout" in err_str.lower() else "Playwright Error"
            )
            diag["what_happened"] = f"Browser fetch failed: {err_str}"
            return b"", 0, {}, redirect_chain, diag
        finally:
            if page and self.browser_pool:
                self.browser_pool.release_page(page)

    @staticmethod
    def transient(status: int, diag: Optional[Dict[str, Any]]) -> Optional[str]:
        """Why this answer is worth asking again ('timeout', 'connection', 'HTTP 503' ...), or None for a final answer:
        the site's own 4xx (except 429) and 500, an oversized file, a DNS or certificate failure, a safety refusal."""
        if status in TRANSIENT_STATUSES:
            return f"HTTP {status}"
        if status != 0 or not diag:
            return None
        what = str(diag.get("what_happened") or "").lower()
        if "size exceeded limit" in what or "ssl" in what or "cert" in what:
            return None
        if "name or service not known" in what or "nodename nor servname" in what or "getaddrinfo" in what \
                or "dns" in what or "no address associated" in what:
            return None
        return "timeout" if "timeout" in what else "connection"

    async def _fetch_retrying(self, url: str):
        """_safe_fetch() with bounded retries of transient failures. Returns its 5 values and the attempt log
        [{attempt, http_status, ms, result: ok|retried|final, reason, wait_s}]."""
        log: List[Dict[str, Any]] = []
        attempt = 0
        while True:
            attempt += 1
            t0 = time.perf_counter()
            async with self.semaphore:
                body, status, headers, redirects, diag = await self._safe_fetch(url)
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            if attempt > 1:
                self._retry_spent += ms / 1000.0
            why = self.transient(status, diag) if (status != 200 or not body) else None
            entry = {"attempt": attempt, "http_status": status, "ms": ms, "result": "ok" if why is None else "final",
                     "reason": why or "", "wait_s": 0.0}
            log.append(entry)
            if why is None:
                if status != 200 or not body:
                    entry["result"] = "final"
                return body, status, headers, redirects, diag, log
            limit = 2 if why == "timeout" else self.max_attempts
            if attempt >= limit:
                entry["reason"] += f"; no retry left ({limit} attempts at most)"
                return body, status, headers, redirects, diag, log
            ra_raw = (headers or {}).get("retry-after") or (headers or {}).get("Retry-After")
            asked = retry_after_seconds(ra_raw)
            if asked is not None and asked > RETRY_AFTER_CAP_SEC:
                entry["reason"] += f"; the site asked QC to wait {asked:.0f} s, more than the {RETRY_AFTER_CAP_SEC:.0f} s QC waits"
                return body, status, headers, redirects, diag, log
            wait = retry_delay(attempt, ra_raw)
            if self._retry_spent + wait > self.retry_budget_s:
                entry["reason"] += f"; this check's retry time ({self.retry_budget_s:.0f} s) is used up"
                return body, status, headers, redirects, diag, log
            entry["result"], entry["wait_s"] = "retried", round(wait, 2)
            self._retry_spent += wait
            await asyncio.sleep(wait)

    async def _safe_fetch(self, url: str) -> Tuple[bytes, int, Dict[str, str], List[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """
        Fetch remote URL following redirects with SSRF check on every hop.
        Returns: (body_bytes, status_code, headers, redirect_chain, diagnostic_record)
        """
        current_url = url
        redirect_chain = []
        max_hops = 10
        hops = 0

        while hops < max_hops:
            hops += 1
            # SSRF validation on every hop
            if not URLNormalizer.is_safe_url(current_url, allow_local=self.allow_local):
                diag = Diagnostics403.classify(
                    status_code=403,
                    headers={},
                    stage="sitemap_download",
                    robots_allowed=True,
                    redirect_chain=redirect_chain,
                    error_type="SSRF_PROHIBITED"
                )
                diag["classification"] = "REDIRECT_REJECTED" if redirect_chain else "SSRF_PROHIBITED"
                diag["what_happened"] = f"Destination URL '{current_url}' targets a private, loopback, or prohibited address."
                return b"", 403, {}, redirect_chain, diag

            try:
                # Stream to enforce max response size limit
                async with self.client.stream("GET", current_url) as resp:
                    status = resp.status_code
                    headers = dict(resp.headers)

                    if status in [301, 302, 303, 307, 308]:
                        loc = resp.headers.get("Location")
                        if not loc:
                            break
                        next_url = urllib.parse.urljoin(current_url, loc)
                        redirect_chain.append({"url": current_url, "status": status, "to": next_url})
                        current_url = next_url
                        continue

                    # Read up to max_response_size
                    body_chunks = []
                    total_bytes = 0
                    async for chunk in resp.aiter_bytes():
                        total_bytes += len(chunk)
                        if total_bytes > self.max_response_size:
                            raise ValueError(f"Response size exceeded limit of {self.max_response_size} bytes")
                        body_chunks.append(chunk)

                    body = b"".join(body_chunks)
                    
                    if status == 403:
                        diag = Diagnostics403.classify(
                            status_code=403,
                            headers=headers,
                            body_snippet=body[:2048].decode("utf-8", errors="ignore"),
                            stage="sitemap_download",
                            robots_allowed=True,
                            redirect_chain=redirect_chain
                        )
                        # Playwright browser fallback when blocked by edge WAF / bot policy
                        if self.use_browser_fallback and diag.get("classification") in ["CDN_WAF_BLOCKED_OR_CHALLENGED", "HTTP_403_UNCLASSIFIED"]:
                            b_body, b_status, b_headers, b_chain, b_diag = await self._fetch_with_browser(current_url)
                            if b_status == 200 and b_body:
                                return b_body, 200, b_headers, redirect_chain + b_chain, None
                            elif b_diag and b_status == 403:
                                return b_body, b_status, b_headers, redirect_chain + b_chain, b_diag

                        return body, status, headers, redirect_chain, diag
                    elif status >= 400:
                        diag = Diagnostics403.classify(
                            status_code=status,
                            headers=headers,
                            body_snippet=body[:2048].decode("utf-8", errors="ignore"),
                            stage="sitemap_download",
                            robots_allowed=True,
                            redirect_chain=redirect_chain
                        )
                        if self.use_browser_fallback and status in [503] and diag.get("classification") in ["CDN_WAF_BLOCKED_OR_CHALLENGED", "HTTP_403_UNCLASSIFIED"]:
                            b_body, b_status, b_headers, b_chain, b_diag = await self._fetch_with_browser(current_url)
                            if b_status == 200 and b_body:
                                return b_body, 200, b_headers, redirect_chain + b_chain, None
                            elif b_diag:
                                return b_body, b_status, b_headers, redirect_chain + b_chain, b_diag

                        return body, status, headers, redirect_chain, diag

                    return body, status, headers, redirect_chain, None

            except Exception as e:
                err_str = str(e)
                if isinstance(e, httpx.TimeoutException):
                    err_str = f"timeout: no answer within {self.timeout:g} s ({type(e).__name__})"
                diag = Diagnostics403.classify(
                    status_code=0,
                    headers={},
                    stage="sitemap_download",
                    robots_allowed=True,
                    redirect_chain=redirect_chain,
                    error_type="Timeout" if "timeout" in err_str.lower() else "Network Error"
                )
                diag["what_happened"] = f"Failed to download sitemap: {err_str}"
                return b"", 0, {}, redirect_chain, diag

        return b"", 0, {}, redirect_chain, {
            "classification": "REDIRECT_REJECTED",
            "what_happened": "Too many redirects encountered (exceeded 10 hops).",
            "where_it_happened": "During sitemap download redirect resolution.",
            "what_verified": "Redirect loop or chain exceeded maximum allowed hops.",
            "recommended_action": "Verify sitemap URL redirect configuration.",
            "retry_appropriate": False,
            "safe_headers": {},
            "body_indicators": {}
        }

    def parse_sitemap_xml(self, xml_bytes: bytes, sitemap_url_or_name: str = "") -> Dict[str, Any]:
        """
        Parse XML content bytes into child sitemaps and page URLs.
        Returns:
        {
            "is_index": bool,
            "child_sitemaps": List[Dict[str, str]], # [{"loc": ..., "lastmod": ...}]
            "urls": List[Dict[str, Any]],           # [{"loc": ..., "lastmod": ..., "changefreq": ..., "priority": ...}]
        }
        """
        decompressed = self._decompress_if_gzip(xml_bytes, sitemap_url_or_name, max_size=self.max_response_size)
        try:
            return self._stream_parse(decompressed, sitemap_url_or_name)
        except ValueError as e:
            if "Unrecognized XML sitemap root" in str(e) or "disallowed for security" in str(e) or "nesting depth" in str(e):
                raise
            # Recover <loc> values from malformed / truncated XML rather than dropping the whole sitemap
            text_snippet = decompressed.decode("utf-8", errors="ignore")
            locs = re.findall(r"<loc>\s*([^<>\s]+)\s*</loc>", text_snippet, flags=re.IGNORECASE)
            if not locs:
                raise
            join = (lambda l: urllib.parse.urljoin(sitemap_url_or_name, l)) if sitemap_url_or_name else (lambda l: l)
            fmt = {"malformed": str(e).replace("Malformed XML: ", "")[:200]}      # reported: SITEMAP_FORMAT_INVALID
            if "<sitemapindex" in text_snippet.lower() or "<sitemap>" in text_snippet.lower():
                return {"is_index": True, "child_sitemaps": [{"loc": join(l), "lastmod": ""} for l in locs], "urls": [],
                        "recovered_from_malformed_xml": True, "format": fmt}
            return {"is_index": False, "child_sitemaps": [], "recovered_from_malformed_xml": True, "format": fmt,
                    "urls": [{"loc": join(l), "lastmod": "", "changefreq": "", "priority": 0.5} for l in locs]}

    def _stream_parse(self, data: bytes, base: str, chunk: int = 64 * 1024, max_depth: int = 50) -> Dict[str, Any]:
        """Streaming parse (CrawlPulse crawling engine §4.1): the XML is fed in 64 KB chunks to a pull parser and each
        <url> / <sitemap> element is dropped as soon as it is read, so no document tree is ever built; memory stays at
        the (size-capped) file plus one entry. Also reads <xhtml:link rel="alternate" hreflang> per URL."""
        if not data or not data.strip():
            raise ValueError("Empty XML content")
        head = data[:2048].lower()
        if b"<!doctype" in head and b"<!entity" in head and (b"system" in head or b"public" in head):
            raise ValueError("External entity declarations in XML DTD are disallowed for security.")
        parser = ET.XMLPullParser(events=("start", "end"))
        root_tag = ""
        depth = 0
        child_sitemaps: List[Dict[str, str]] = []
        urls: List[Dict[str, Any]] = []
        root = None
        # format checks (reported, never acted on): namespace, entries without / with a bad <loc>, foreign elements
        fmt: Dict[str, Any] = {"namespace": None, "empty_loc": 0, "relative_loc": 0, "invalid_loc": 0, "unexpected": 0,
                               "unexpected_tags": set(), "lastmod_invalid": 0, "ext": _ext_new(),
                               # evidence only (no finding): <lastmod> is optional, and a future one is still a valid date
                               "lastmod_missing": 0, "lastmod_future": 0}
        import datetime as _dt
        future_after = _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(seconds=LASTMOD_FUTURE_GRACE_S)

        def absolute(loc: str) -> str:
            return urllib.parse.urljoin(base, loc) if base and not loc.startswith(("http://", "https://")) else loc

        def take(events) -> None:
            nonlocal root_tag, depth, root
            for ev, el in events:
                if ev == "start":
                    depth += 1
                    if depth > max_depth:
                        raise ValueError(f"Excessive XML nesting depth exceeded limit of {max_depth} levels.")
                    if depth == 1:
                        root, root_tag = el, _strip_tag_ns(el.tag).lower()
                        fmt["namespace"] = el.tag[1:].split("}", 1)[0] if el.tag.startswith("{") else ""
                        if root_tag not in ("sitemapindex", "urlset"):
                            raise ValueError(f"Unrecognized XML sitemap root element '<{el.tag}>'. Expected <urlset> or <sitemapindex>.")
                    continue
                depth -= 1
                if depth != 1:
                    continue
                tag = _strip_tag_ns(el.tag).lower()
                if tag != {"urlset": "url", "sitemapindex": "sitemap"}[root_tag]:
                    fmt["unexpected"] += 1
                    if len(fmt["unexpected_tags"]) < 20:
                        fmt["unexpected_tags"].add(tag[:40])
                fields: Dict[str, str] = {}
                alternates: List[Dict[str, str]] = []
                for sub in el:
                    st = _strip_tag_ns(sub.tag).lower()
                    if st == "link" and (sub.get("rel") or "").lower() == "alternate" and sub.get("href"):
                        alternates.append({"hreflang": (sub.get("hreflang") or "").strip(), "href": absolute(sub.get("href").strip())})
                    elif sub.text:
                        fields.setdefault(st, sub.text.strip())
                loc = fields.get("loc", "")
                if tag in ("url", "sitemap") and tag == {"urlset": "url", "sitemapindex": "sitemap"}[root_tag]:
                    scheme = urllib.parse.urlsplit(loc).scheme.lower() if loc else ""
                    if not loc:
                        fmt["empty_loc"] += 1
                    elif not scheme:
                        fmt["relative_loc"] += 1
                    elif scheme not in ("http", "https"):
                        fmt["invalid_loc"] += 1
                    lm = fields.get("lastmod")
                    if not lm:
                        fmt["lastmod_missing"] += 1
                    elif not lastmod_ok(lm):
                        fmt["lastmod_invalid"] += 1
                    elif lastmod_when(lm) > future_after:
                        fmt["lastmod_future"] += 1
                if loc:
                    if tag == "sitemap" and root_tag == "sitemapindex":
                        child_sitemaps.append({"loc": absolute(loc), "lastmod": fields.get("lastmod", "")})
                    elif tag == "url" and root_tag == "urlset":
                        try:
                            priority = float(fields.get("priority", "0.5"))
                        except ValueError:
                            priority = 0.5
                        entry: Dict[str, Any] = {"loc": absolute(loc), "lastmod": fields.get("lastmod", ""),
                                                 "changefreq": fields.get("changefreq", ""), "priority": priority}
                        if alternates:
                            entry["alternates"] = alternates
                        urls.append(entry)
                        try:
                            ext_entry(fmt["ext"], absolute(loc), el, alternates)
                        except Exception:                  # noqa: BLE001  evidence only: never stops the reading
                            pass
                el.clear()
                if root is not None:
                    root.remove(el)                    # nothing accumulates under the root
        try:
            for i in range(0, len(data), chunk):
                parser.feed(data[i:i + chunk])
                take(parser.read_events())
            parser.close()
            take(parser.read_events())
        except ET.ParseError as e:
            raise ValueError(f"Malformed XML: {e}")
        if not root_tag:
            raise ValueError("Malformed XML: no root element")
        fmt["unexpected_tags"] = sorted(fmt["unexpected_tags"])
        if root_tag == "sitemapindex":
            return {"is_index": True, "child_sitemaps": child_sitemaps, "urls": [], "format": fmt}
        return {"is_index": False, "child_sitemaps": [], "urls": urls, "format": fmt}

    async def extract_all(
        self,
        entry_sitemap_urls: List[str],
        progress_callback: Optional[Any] = None
    ) -> Dict[str, Any]:
        """
        Recursively extract all URLs from entry sitemap URLs up to max_depth.
        Detects cycles, enforces limits, checks robots.txt, normalizes and deduplicates URLs.
        """
        visited_sitemaps: Set[str] = set()
        self._retry_spent = 0.0                  # the retry time budget is per extraction
        queue: List[Tuple[str, str, int]] = [] # (sitemap_url, parent_url, depth)
        
        for u in entry_sitemap_urls:
            cleaned = u.strip()
            if cleaned:
                queue.append((cleaned, "", 0))
                
        extracted_urls_map: Dict[str, Dict[str, Any]] = {} # normalized_url -> details
        duplicate_count = 0
        rejected_count = 0
        sitemap_sources: List[Dict[str, Any]] = []
        diagnostics: List[Dict[str, Any]] = []
        errors: List[str] = []

        while queue:
            # Check maximum URL limit
            if len(extracted_urls_map) >= self.max_urls:
                errors.append(f"Reached configured limit of {self.max_urls} extracted URLs. Extraction truncated.")
                break

            current_sitemap, parent_sitemap, depth = queue.pop(0)
            normalized_sitemap = URLNormalizer.normalize(current_sitemap)
            
            if normalized_sitemap in visited_sitemaps:
                continue
            visited_sitemaps.add(normalized_sitemap)

            if depth > self.max_depth:
                errors.append(f"Exceeded maximum sitemap nesting depth of {self.max_depth} for '{current_sitemap}'.")
                continue

            # Fetch sitemap (transient failures retried within the limits; every attempt recorded)
            body, status_code, headers, redirects, diag, attempt_log = await self._fetch_retrying(current_sitemap)
            fetch_meta = {"content_type": str((headers or {}).get("content-type") or (headers or {}).get("Content-Type") or "")[:120],
                          "response_time_ms": attempt_log[-1]["ms"] if attempt_log else 0.0,
                          "size_bytes": len(body or b""), "redirects": len(redirects or []),
                          "final_url": str((redirects or [{}])[-1].get("to") or "")[:2000] if redirects else "",
                          "attempts": len(attempt_log), "attempt_log": attempt_log}

            if diag:
                diagnostics.append({
                    "url": current_sitemap,
                    "diagnostic": diag,
                    "stage": "sitemap_download"
                })

            if status_code != 200 or not body:
                error_msg = diag.get("what_happened", f"HTTP {status_code}") if diag else f"HTTP {status_code}"
                
                # Granular failure classification
                if diag and diag.get("classification") in ["CDN_WAF_BLOCKED_OR_CHALLENGED", "ROBOTS_BLOCKED"]:
                    classification = "BLOCKED_BY_TARGET_OR_WAF"
                elif status_code == 403:
                    classification = "BLOCKED_BY_TARGET_OR_WAF" if (diag and diag.get("classification") == "CDN_WAF_BLOCKED_OR_CHALLENGED") else "SITEMAP_HTTP_403"
                elif status_code == 404:
                    classification = "SITEMAP_HTTP_404"
                elif status_code == 410:                 # Gone: the site's own answer that the file is not there
                    classification = "SITEMAP_HTTP_410"
                elif status_code == 429:
                    classification = "SITEMAP_HTTP_429"
                elif status_code >= 500:
                    classification = "SITEMAP_HTTP_5XX"
                elif not body and status_code == 200:
                    classification = "SITEMAP_EMPTY"
                    error_msg = "the sitemap answered HTTP 200 with an empty body"
                elif status_code >= 400 or 100 <= status_code < 200 or 200 < status_code < 300:
                    classification = f"SITEMAP_HTTP_{status_code}"   # another answer from the site (401, 405 ...): an
                    #                                                  HTTP error, not a connection failure ("failed")
                else:
                    err_lower = error_msg.lower()
                    if "size exceeded limit" in err_lower:      # over the 50 MB per-file limit: the site's file, not the network
                        classification = "SITEMAP_TOO_LARGE"
                    elif "timeout" in err_lower:
                        classification = "SITEMAP_TIMEOUT"
                    elif "dns" in err_lower or "name or service not known" in err_lower:
                        classification = "SITEMAP_DNS_ERROR"
                    elif "ssl" in err_lower or "cert" in err_lower:
                        classification = "SITEMAP_SSL_ERROR"
                    else:
                        classification = "SITEMAP_CONNECTION_ERROR"

                sitemap_sources.append({
                    "sitemap_url": current_sitemap,
                    "parent_sitemap_url": parent_sitemap,
                    "depth": depth,
                    "status": "FAILED",
                    "http_status": status_code,
                    "urls_found": 0,
                    "error_message": error_msg,
                    "classification": classification,
                    **fetch_meta,
                })
                errors.append(f"Failed to fetch sitemap '{current_sitemap}': {error_msg}")
                if progress_callback:
                    await progress_callback(len(sitemap_sources), len(extracted_urls_map), duplicate_count, rejected_count, len(errors))
                continue

            # Parse XML
            try:
                parsed = self.parse_sitemap_xml(body, current_sitemap)
            except Exception as e:
                err_msg = str(e)
                diag_xml = Diagnostics403.classify(
                    status_code=status_code,
                    headers=headers,
                    stage="sitemap_download",
                    robots_allowed=True,
                    error_type="SITEMAP_XML_INVALID"
                )
                diag_xml["what_happened"] = f"Failed to parse XML: {err_msg}"
                diagnostics.append({
                    "url": current_sitemap,
                    "diagnostic": diag_xml,
                    "stage": "sitemap_parse"
                })
                sitemap_sources.append({
                    "sitemap_url": current_sitemap,
                    "parent_sitemap_url": parent_sitemap,
                    "depth": depth,
                    "status": "FAILED",
                    "http_status": status_code,
                    "urls_found": 0,
                    "error_message": err_msg,
                    "classification": "SITEMAP_XML_INVALID",
                    **fetch_meta,
                })
                errors.append(f"Invalid XML in sitemap '{current_sitemap}': {err_msg}")
                if progress_callback:
                    await progress_callback(len(sitemap_sources), len(extracted_urls_map), duplicate_count, rejected_count, len(errors))
                continue

            # Process sitemap index child sitemaps
            if parsed["is_index"]:
                urls_found = len(parsed["child_sitemaps"])
                sitemap_sources.append({
                    "sitemap_url": current_sitemap,
                    "parent_sitemap_url": parent_sitemap,
                    "depth": depth,
                    "status": "INDEX_PARSED",
                    "http_status": status_code,
                    "urls_found": urls_found,
                    "error_message": "",
                    "classification": "VALID",
                    "kind": "INDEX", "duplicates": 0, "rejected": 0, "child_sitemap_count": urls_found,
                    "format_issues": format_issues(parsed.get("format") or {}, "sitemapindex", urls_found),
                    "lastmod": lastmod_stats(parsed.get("format") or {}),
                    **fetch_meta,
                })
                for child in parsed["child_sitemaps"]:
                    c_loc = child["loc"]
                    if URLNormalizer.is_safe_url(c_loc, allow_local=self.allow_local):
                        queue.append((c_loc, current_sitemap, depth + 1))
                    else:
                        rejected_count += 1
                        errors.append(f"Rejected child sitemap URL '{c_loc}' failing SSRF or protocol checks.")
                        sitemap_sources.append({
                            "sitemap_url": c_loc, "parent_sitemap_url": current_sitemap, "depth": depth + 1,
                            "status": "FAILED", "http_status": 0, "urls_found": 0,
                            "error_message": "not fetched: the address failed the safety check (a private or "
                                             "disallowed address, a scheme other than http(s), or a host name that "
                                             "does not resolve)",
                            "classification": "SITEMAP_REJECTED", "content_type": "", "response_time_ms": 0.0,
                            "size_bytes": 0, "redirects": 0, "final_url": "", "attempts": 0, "attempt_log": []})
            else:
                # Process URLs in urlset
                urls_found = len(parsed["urls"])
                src_rec = {
                    "sitemap_url": current_sitemap,
                    "parent_sitemap_url": parent_sitemap,
                    "depth": depth,
                    "status": "PARSED",
                    "http_status": status_code,
                    "urls_found": urls_found,
                    "error_message": "",
                    "classification": "VALID",
                    # additive per-sitemap hygiene stats (used by the on-page sitemap audit)
                    "kind": "URLSET", "duplicates": 0, "rejected": 0, "child_sitemap_count": 0,
                    "format_issues": format_issues(parsed.get("format") or {}, "urlset", urls_found),
                    "lastmod": lastmod_stats(parsed.get("format") or {}),
                    "extensions": (parsed.get("format") or {}).get("ext"),
                    **fetch_meta,
                }
                sitemap_sources.append(src_rec)

                for item in parsed["urls"]:
                    raw_url = item["loc"]
                    # 1. Validate Scheme
                    parsed_item = urllib.parse.urlparse(raw_url)
                    if parsed_item.scheme.lower() not in ["http", "https"]:
                        rejected_count += 1
                        src_rec["rejected"] += 1
                        continue

                    # 2. SSRF Check
                    if not URLNormalizer.is_safe_url(raw_url, allow_local=self.allow_local):
                        rejected_count += 1
                        src_rec["rejected"] += 1
                        continue

                    # 3. Normalize & Deduplicate
                    norm_url = URLNormalizer.normalize(raw_url)
                    if norm_url in extracted_urls_map:
                        duplicate_count += 1
                        src_rec["duplicates"] += 1
                        continue

                    # 4. Check Robots.txt policy
                    robots_ok = await self.robots_manager.is_allowed(norm_url)
                    status_str = "VALID" if robots_ok else "ROBOTS_DISALLOWED"

                    extracted_urls_map[norm_url] = {
                        "raw_url": raw_url,
                        "normalized_url": norm_url,
                        "source_sitemap_url": current_sitemap,
                        "lastmod": item.get("lastmod", ""),
                        "changefreq": item.get("changefreq", ""),
                        "priority": item.get("priority", 0.5),
                        "robots_allowed": robots_ok,
                        "status": status_str,
                        "selected_for_crawl": robots_ok, # Default select only robots-allowed URLs
                        "rejection_reason": "" if robots_ok else "Blocked by robots.txt policy",
                        "alternates": item.get("alternates") or [],
                    }

                    if len(extracted_urls_map) >= self.max_urls:
                        break

            if progress_callback:
                await progress_callback(len(sitemap_sources), len(extracted_urls_map), duplicate_count, rejected_count, len(errors))

        success_sources = sum(1 for s in sitemap_sources if s.get("status") in ["PARSED", "INDEX_PARSED"])
        blocked_sources = sum(1 for s in sitemap_sources if s.get("classification") in ["BLOCKED_BY_TARGET_OR_WAF", "SITEMAP_HTTP_403"])
        not_found_sources = sum(1 for s in sitemap_sources if s.get("classification") == "SITEMAP_HTTP_404")
        rate_limited_sources = sum(1 for s in sitemap_sources if s.get("classification") == "SITEMAP_HTTP_429")
        server_error_sources = sum(1 for s in sitemap_sources if s.get("classification") == "SITEMAP_HTTP_5XX")
        timeout_sources = sum(1 for s in sitemap_sources if s.get("classification") == "SITEMAP_TIMEOUT")
        invalid_xml_sources = sum(1 for s in sitemap_sources if s.get("classification") in ("SITEMAP_XML_INVALID", "SITEMAP_INVALID_XML"))

        extraction_completeness = (
            "COMPLETE" if (len(errors) == 0 and len(sitemap_sources) > 0)
            else ("PARTIAL" if len(extracted_urls_map) > 0
            else ("BLOCKED_BY_TARGET_OR_WAF" if blocked_sources > 0
            else "FAILED"))
        )

        return {
            "total_sitemaps_discovered": len(sitemap_sources),
            "total_urls_extracted": len(extracted_urls_map),
            "unique_urls": list(extracted_urls_map.values()),
            "duplicate_count": duplicate_count,
            "rejected_count": rejected_count,
            "sitemap_sources": sitemap_sources,
            "diagnostics": diagnostics,
            "errors": errors,
            "complete": len(errors) == 0,
            "extraction_completeness": extraction_completeness,
            "hierarchy_summary": {
                "total_sitemaps": len(sitemap_sources),
                "successful": success_sources,
                "blocked_by_waf_or_403": blocked_sources,
                "not_found_404": not_found_sources,
                "rate_limited_429": rate_limited_sources,
                "server_error_5xx": server_error_sources,
                "timeouts": timeout_sources,
                "invalid_xml": invalid_xml_sources
            }
        }

    async def extract_from_uploaded_bytes(
        self,
        file_bytes: bytes,
        filename: str = "uploaded_sitemap.xml"
    ) -> Dict[str, Any]:
        """
        Extract URLs from uploaded XML or XML.GZ file directly.
        Bypasses remote network fetching for the initial file, allowing users to proceed
        even when remote sitemap download is blocked by edge WAF/firewall.
        """
        try:
            parsed = self.parse_sitemap_xml(file_bytes, filename)
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "total_urls_extracted": 0,
                "unique_urls": [],
                "duplicate_count": 0,
                "rejected_count": 0,
                "sitemap_sources": [{
                    "sitemap_url": f"upload://{filename}",
                    "parent_sitemap_url": "",
                    "depth": 0,
                    "status": "FAILED",
                    "http_status": 200,
                    "urls_found": 0,
                    "error_message": str(e),
                    "classification": "SITEMAP_XML_INVALID"
                }],
                "diagnostics": [{
                    "url": f"upload://{filename}",
                    "diagnostic": {
                        "classification": "SITEMAP_XML_INVALID",
                        "what_happened": f"Uploaded file is not valid XML: {e}",
                        "where_it_happened": "During local file parsing.",
                        "what_verified": "XML syntax error.",
                        "recommended_action": "Check XML formatting or ensure gzip file is uncorrupted.",
                        "retry_appropriate": False,
                        "safe_headers": {},
                        "body_indicators": {}
                    }
                }],
                "errors": [str(e)]
            }

        extracted_urls_map = {}
        duplicate_count = 0
        rejected_count = 0

        if parsed["is_index"]:
            # If the uploaded file is an index, fetch child sitemaps using extract_all
            child_locs = [c["loc"] for c in parsed["child_sitemaps"]]
            res = await self.extract_all(child_locs)
            res["sitemap_sources"].insert(0, {
                "sitemap_url": f"upload://{filename}",
                "parent_sitemap_url": "",
                "depth": 0,
                "status": "INDEX_PARSED",
                "http_status": 200,
                "urls_found": len(child_locs),
                "error_message": "",
                "classification": "VALID",
                "format_issues": format_issues(parsed.get("format") or {}, "sitemapindex", len(child_locs)),
                "lastmod": lastmod_stats(parsed.get("format") or {}),
            })
            return res
        else:
            for item in parsed["urls"]:
                raw_url = item["loc"]
                parsed_item = urllib.parse.urlparse(raw_url)
                if parsed_item.scheme.lower() not in ["http", "https"]:
                    rejected_count += 1
                    continue
                if not URLNormalizer.is_safe_url(raw_url, allow_local=self.allow_local):
                    rejected_count += 1
                    continue

                norm_url = URLNormalizer.normalize(raw_url)
                if norm_url in extracted_urls_map:
                    duplicate_count += 1
                    continue

                robots_ok = await self.robots_manager.is_allowed(norm_url)
                status_str = "VALID" if robots_ok else "ROBOTS_DISALLOWED"

                extracted_urls_map[norm_url] = {
                    "raw_url": raw_url,
                    "normalized_url": norm_url,
                    "source_sitemap_url": f"upload://{filename}",
                    "lastmod": item.get("lastmod", ""),
                    "changefreq": item.get("changefreq", ""),
                    "priority": item.get("priority", 0.5),
                    "robots_allowed": robots_ok,
                    "status": status_str,
                    "selected_for_crawl": robots_ok,
                    "rejection_reason": "" if robots_ok else "Blocked by robots.txt policy",
                    "alternates": item.get("alternates") or [],
                }

            return {
                "success": True,
                "total_sitemaps_discovered": 1,
                "total_urls_extracted": len(extracted_urls_map),
                "unique_urls": list(extracted_urls_map.values()),
                "duplicate_count": duplicate_count,
                "rejected_count": rejected_count,
                "sitemap_sources": [{
                    "sitemap_url": f"upload://{filename}",
                    "parent_sitemap_url": "",
                    "depth": 0,
                    "status": "PARSED",
                    "http_status": 200,
                    "urls_found": len(parsed["urls"]),
                    "error_message": "",
                    "classification": "VALID",
                    "format_issues": format_issues(parsed.get("format") or {}, "urlset", len(parsed["urls"])),
                    "lastmod": lastmod_stats(parsed.get("format") or {}),
                    "extensions": (parsed.get("format") or {}).get("ext"),
                }],
                "diagnostics": [],
                "errors": [],
                "complete": True
            }
