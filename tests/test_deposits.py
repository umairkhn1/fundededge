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
    assert match_order(order(), [transfer(amount=99 + TOLERANCE)], set()) is not None


def test_few_cents_off_does_not_match():
    assert match_order(order(), [transfer(amount=99.10)], set()) is None


def test_wrong_amount_does_not_match():
    assert match_order(order(), [transfer(amount=250)], set()) is None


def test_already_used_txid_is_skipped():
    assert match_order(order(), [transfer()], {"abc"}) is None


def test_btc_any_incoming_is_flagged():
    assert match_order(order(asset="BTC"), [transfer(amount=0.001, asset="BTC")], set()) is not None


def test_no_transfers_means_no_match():
    assert match_order(order(), [], set()) is None


def test_bep20_amount_parsed_with_18_decimals():
    from deposits import EVM_USDT
    assert EVM_USDT["USDT_BEP20"]["decimals"] == 18
    assert EVM_USDT["USDT_ERC20"]["decimals"] == 6


def test_bep20_is_matched_as_stablecoin():
    o = order(amount=99, asset="USDT_BEP20")
    assert match_order(o, [transfer(amount=99.0)], set()) is not None
    assert match_order(o, [transfer(amount=200.0)], set()) is None
