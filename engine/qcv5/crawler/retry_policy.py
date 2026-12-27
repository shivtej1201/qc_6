"""The one retry policy for transient HTTP failures, shared by the page crawler (on_page_audit_engine) and the sitemap
reader (sitemap_extractor). Moved here unchanged from on_page_audit_engine, which still re-exports these names."""
import random
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Optional

TRANSIENT_STATUSES = frozenset({429, 502, 503, 504})   # what retry_delay() is for; other 4xx and 500 are final answers


RETRY_BASE_SEC = 0.5
RETRY_CAP_SEC = 8.0
RETRY_AFTER_CAP_SEC = 30.0


def retry_delay(attempt: int, retry_after: Optional[str] = None, rng: random.Random = random) -> float:
    """Bounded exponential backoff with jitter for TRANSIENT failures (timeouts, connection errors, 429, 502-504).
    attempt=1 -> ~0.5 s, 2 -> ~1 s, 3 -> ~2 s … capped at 8 s, +0-25% jitter so workers don't retry in lockstep.
    Retry-After (seconds, or an HTTP date) is honored up to 30 s. 4xx (except 429), robots and SSRF are never retried."""
    delay = min(RETRY_CAP_SEC, RETRY_BASE_SEC * (2 ** max(0, attempt - 1)))
    wait = retry_after_seconds(retry_after)
    if wait is not None:
        delay = max(delay, min(RETRY_AFTER_CAP_SEC, wait))
    return delay + rng.uniform(0, delay * 0.25)


def retry_after_seconds(value: Optional[str], now: Optional[datetime] = None) -> Optional[float]:
    """Seconds a Retry-After header asks for (RFC 9110: delay-seconds or an HTTP date); None when absent or unreadable.
    A date in the past means 0."""
    v = str(value or "").strip()
    if not v:
        return None
    try:
        return max(0.0, float(v))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(v)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - (now or datetime.now(timezone.utc))).total_seconds())
