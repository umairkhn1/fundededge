from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from deposits import TOLERANCE, match_order


def order(amount=99, asset="USDT_TRC20"):
    return SimpleNamespace(amount_usd=amount, asset=asset,
                           created_at=datetime.now(timezone.utc) - timedelta(minutes=10))


def transfer(txid="abc", amount=99.0, asset="USDT"):
    return {"txid": txid, "amount": amount, "timestamp": 0, "asset": asset}


def test_exact_stablecoin_amount_matches():
    assert match_order(order(), [transfer()], set())["txid"] == "abc"


def test_amount_within_tolerance_matches():
    near = 99 * (1 + TOLERANCE) - 0.01
    assert match_order(order(), [transfer(amount=near)], set()) is not None


def test_wrong_amount_does_not_match():
    assert match_order(order(), [transfer(amount=250)], set()) is None


def test_already_used_txid_is_skipped():
    assert match_order(order(), [transfer()], {"abc"}) is None


def test_btc_any_incoming_is_flagged():
    assert match_order(order(asset="BTC"), [transfer(amount=0.001, asset="BTC")], set()) is not None


def test_no_transfers_means_no_match():
    assert match_order(order(), [], set()) is None
