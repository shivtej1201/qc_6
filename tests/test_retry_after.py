"""Retry-After: delay-seconds and the HTTP-date form (RFC 9110), both capped at 30 s; backoff otherwise."""
import random
import sys
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))

from qcv5.crawler.on_page_audit_engine import (RETRY_AFTER_CAP_SEC, RETRY_CAP_SEC, retry_after_seconds,  # noqa: E402
                                               retry_delay)

NOW = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)


def test_seconds_form():
    assert retry_after_seconds("5") == 5.0
    assert retry_after_seconds(" 12 ") == 12.0
    assert retry_after_seconds("-3") == 0.0


def test_http_date_form():
    assert retry_after_seconds(format_datetime(NOW + timedelta(seconds=20), usegmt=True), now=NOW) == 20.0
    assert retry_after_seconds("Sat, 26 Dec 2026 12:00:07 GMT", now=NOW) == 7.0
    assert retry_after_seconds(format_datetime(NOW - timedelta(minutes=5), usegmt=True), now=NOW) == 0.0   # past: now


def test_absent_or_unreadable_is_none():
    for v in (None, "", "   ", "soon", "Sat, 99 Foo 2026"):
        assert retry_after_seconds(v) is None


def test_delay_honours_both_forms_within_the_cap():
    rng = random.Random(0)
    lo = lambda d: d                        # noqa: E731  jitter adds 0-25 %
    hi = lambda d: d * 1.25 + 1e-9          # noqa: E731
    d = retry_delay(1, "10", rng)
    assert lo(10) <= d <= hi(10)
    soon = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=15), usegmt=True)
    d = retry_delay(1, soon, rng)
    assert lo(13) <= d <= hi(15)            # the date form is no longer ignored (it was ~0.5 s)
    far = format_datetime(datetime.now(timezone.utc) + timedelta(hours=2), usegmt=True)
    assert lo(RETRY_AFTER_CAP_SEC) <= retry_delay(1, far, rng) <= hi(RETRY_AFTER_CAP_SEC)
    assert lo(RETRY_AFTER_CAP_SEC) <= retry_delay(1, "3600", rng) <= hi(RETRY_AFTER_CAP_SEC)


def test_backoff_unchanged_without_or_with_a_shorter_header():
    rng = random.Random(0)
    for attempt, base in ((1, 0.5), (2, 1.0), (3, 2.0), (6, RETRY_CAP_SEC)):
        d = retry_delay(attempt, None, rng)
        assert base <= d <= base * 1.25 + 1e-9
    assert 2.0 <= retry_delay(3, "0", rng) <= 2.5                # never shorter than the backoff
    assert 2.0 <= retry_delay(3, "garbage", rng) <= 2.5
