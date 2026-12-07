from datetime import date, timedelta
from types import SimpleNamespace

from engine import Rules, compute_state

D0 = date(2026, 11, 1)


def t(day_offset, pnl):
    return SimpleNamespace(day=D0 + timedelta(days=day_offset), pnl=pnl)


def test_passes_at_target_with_enough_days():
    trades = [t(0, 900), t(1, 600), t(2, 400), t(3, 700)]
    s = compute_state(10_000, trades)
    assert s["total_pnl"] == 2600
    assert s["status"] == "passed"
    assert s["target"] == 1000


def test_not_passed_without_min_trading_days():
    trades = [t(0, 1200)]
    s = compute_state(10_000, trades)
    assert s["status"] == "in_progress"
    assert s["trading_days"] == 1


def test_daily_loss_breach_fails():
    trades = [t(0, 400), t(1, -520)]
    s = compute_state(10_000, trades)
    assert s["status"] == "failed"
    assert any("Daily loss" in v for v in s["violations"])


def test_daily_loss_at_limit_is_allowed():
    trades = [t(0, -500), t(1, 200)]
    s = compute_state(10_000, trades)
    assert s["status"] != "failed"


def test_total_loss_breach_fails():
    trades = [t(0, -480), t(1, -480), t(2, -100)]
    s = compute_state(10_000, trades)
    assert s["status"] == "failed"
    assert s["max_used"] >= 1000


def test_consistency_rule_flags_single_day_profit():
    trades = [t(0, 950), t(1, 30), t(2, 30), t(3, 30)]
    s = compute_state(10_000, trades, Rules(min_trading_days=4))
    assert s["status"] == "passed"
    assert s["consistency_ok"] is False


def test_progress_is_capped_at_one():
    trades = [t(0, 4000), t(1, 100), t(2, 100), t(3, 100)]
    s = compute_state(10_000, trades)
    assert s["target_progress"] == 1.0


def test_position_pnl_long_and_short():
    from engine import position_pnl
    assert position_pnl("buy", 100.0, 110.0, 2) == 20.0
    assert position_pnl("sell", 100.0, 110.0, 2) == -20.0
    assert position_pnl("sell", 100.0, 90.0, 0.5) == 5.0
    assert position_pnl("buy", 51533.83, 51600.00, 0.0194) == 1.28


def test_unknown_market_has_no_price():
    import app
    assert app.market_price("DOGEUSD") is None


def test_managed_postgres_urls_are_driver_qualified():
    from app import normalize_db_uri
    assert normalize_db_uri("postgres://u:p@h/db?sslmode=require") == \
        "postgresql+psycopg2://u:p@h/db?sslmode=require"
    assert normalize_db_uri("postgresql://u:p@h/db") == "postgresql+psycopg2://u:p@h/db"
    assert normalize_db_uri("postgresql+psycopg2://u:p@h/db") == "postgresql+psycopg2://u:p@h/db"
    assert normalize_db_uri("sqlite:////tmp/propfirm.db") == "sqlite:////tmp/propfirm.db"
