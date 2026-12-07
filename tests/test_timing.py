from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app import human_wait, order_timing

NOW = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)


def order(**kw):
    base = dict(status="pending", created_at=NOW - timedelta(minutes=90),
                submitted_at=None, detected_at=None, confirmed_at=None)
    base.update(kw)
    return SimpleNamespace(**base)


def test_wait_labels():
    assert human_wait(30) == "just now"
    assert human_wait(15 * 60) == "15m"
    assert human_wait(2 * 3600 + 5 * 60) == "2h 05m"
    assert human_wait(26 * 3600) == "1d 2h"


def test_unmarked_order_counts_from_creation():
    t = order_timing(order(), now=NOW)
    assert t["sent"] == ""
    assert t["waiting"] == "1h 30m"
    assert t["label"] == "since order"


def test_sent_order_counts_from_submission_and_flags_late():
    t = order_timing(order(submitted_at=NOW - timedelta(hours=3)), now=NOW)
    assert t["state"] == "late"
    assert t["waiting"] == "3h"


def test_chain_detection_counts_as_sent():
    t = order_timing(order(status="detected", detected_at=NOW - timedelta(minutes=20)), now=NOW)
    assert t["state"] == "waiting"
    assert t["waiting"] == "20m"


def test_confirmed_order_reports_settlement_time():
    t = order_timing(order(status="confirmed", submitted_at=NOW - timedelta(hours=2),
                           confirmed_at=NOW - timedelta(minutes=40)), now=NOW)
    assert t["state"] == "done"
    assert t["waiting"] == "1h 20m"


def test_badge_text_reads_naturally():
    assert order_timing(order(), now=NOW)["text"] == "1h 30m since order"
    assert order_timing(order(submitted_at=NOW - timedelta(seconds=20)), now=NOW)["text"] == "just now"
    assert order_timing(order(submitted_at=NOW - timedelta(hours=1)), now=NOW)["text"] == "1h waiting"
