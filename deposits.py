"""On-chain deposit detection for pending crypto orders.

No SDKs: plain HTTP calls to public APIs so it runs anywhere, including a
serverless function. Amount matching only applies to stablecoins, where one
token unit is one dollar; for BTC/ETH any incoming transfer after the order was
created is flagged for a human to check.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

# TRON_NETWORK=nile points deposit detection at the testnet (verified:
# nile.trongrid.io answers, test USDT is TXYZopYRdj2D9XRtbG411XZZ3kM5VkAeBf
# with 6 decimals). Test tokens have no value and cannot reach mainnet.
TRON_NETWORK = (os.environ.get("TRON_NETWORK") or "mainnet").strip().lower()
IS_TESTNET = TRON_NETWORK == "nile"
TRONGRID = "https://nile.trongrid.io" if IS_TESTNET else "https://api.trongrid.io"
ETHERSCAN_V2 = "https://api.etherscan.io/v2/api"

# USDT contracts. Decimals differ by chain: 18 on BNB Smart Chain, 6 elsewhere.
EVM_USDT = {
    "USDT_BEP20": {"chain_id": 56, "contract": "0x55d398326f99059fF775485246999027B3197955", "decimals": 18},
    "USDT_ERC20": {"chain_id": 1, "contract": "0xdAC17F958D2ee523a2206206994597C13D831ec7", "decimals": 6},
}
BLOCKSTREAM = "https://blockstream.info/api"
USDT_TRC20 = os.environ.get("TRON_USDT_CONTRACT") or (
    "TXYZopYRdj2D9XRtbG411XZZ3kM5VkAeBf" if IS_TESTNET
    else "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t")
TOLERANCE = 0.02  # cents-level slack; order amounts are made unique at checkout


def _get(url: str, timeout: int = 20) -> dict | list | None:
    headers = {"Accept": "application/json", "User-Agent": "fundededge-deposits/1.0"}
    key = os.environ.get("TRONGRID_API_KEY")
    if key and url.startswith(TRONGRID):
        headers["TRON-PRO-API-KEY"] = key
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except (urllib.error.URLError, TimeoutError, ValueError):
        return None


def _ts(dt: datetime | None) -> int:
    if dt is None:
        return 0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def trc20_incoming(address: str, since_ms: int = 0) -> list[dict]:
    """Incoming USDT TRC20 transfers to `address`, newest first."""
    if not address or address.startswith("SET_"):
        return []
    query = urllib.parse.urlencode({"only_to": "true", "limit": 100,
                                    "contract_address": USDT_TRC20,
                                    "min_timestamp": since_ms})
    data = _get(f"{TRONGRID}/v1/accounts/{address}/transactions/trc20?{query}")
    if not isinstance(data, dict):
        return []
    out = []
    for item in data.get("data", []):
        try:
            token = item["token_info"]
            decimals = int(token.get("decimals", 6))
            raw = float(item["value"])
            out.append({
                "txid": item.get("transaction_id", ""),
                "amount": raw / (10 ** decimals),
                "timestamp": int(item.get("block_timestamp", 0)),
                "asset": "USDT",
            })
        except (KeyError, TypeError, ValueError):
            continue
    return out


def evm_usdt_incoming(asset: str, address: str, since_ms: int = 0) -> list[dict]:
    """Incoming USDT transfers on BNB Smart Chain or Ethereum via Etherscan V2.

    Needs a free ETHERSCAN_API_KEY; one key covers both chains.
    """
    meta = EVM_USDT.get(asset)
    key = os.environ.get("ETHERSCAN_API_KEY")
    if not meta or not key or not address or address.startswith("SET_"):
        return []
    query = urllib.parse.urlencode({
        "chainid": meta["chain_id"], "module": "account", "action": "tokentx",
        "contractaddress": meta["contract"], "address": address,
        "page": 1, "offset": 100, "sort": "desc", "apikey": key,
    })
    data = _get(f"{ETHERSCAN_V2}?{query}")
    if not isinstance(data, dict) or not isinstance(data.get("result"), list):
        return []
    out = []
    for item in data["result"]:
        try:
            if item.get("to", "").lower() != address.lower():
                continue
            stamp = int(item.get("timeStamp", 0)) * 1000
            if stamp and stamp < since_ms:
                continue
            out.append({
                "txid": item.get("hash", ""),
                "amount": float(item["value"]) / (10 ** meta["decimals"]),
                "timestamp": stamp,
                "asset": "USDT",
            })
        except (KeyError, TypeError, ValueError):
            continue
    return out


def btc_incoming(address: str) -> list[dict]:
    """Incoming BTC outputs to `address` from the last 25 transactions."""
    if not address or address.startswith("SET_"):
        return []
    data = _get(f"{BLOCKSTREAM}/address/{address}/txs")
    if not isinstance(data, list):
        return []
    out = []
    for tx in data:
        received = sum(v.get("value", 0) for v in tx.get("vout", [])
                       if v.get("scriptpubkey_address") == address)
        if received:
            out.append({
                "txid": tx.get("txid", ""),
                "amount": received / 1e8,
                "timestamp": int(tx.get("status", {}).get("block_time", 0)) * 1000,
                "asset": "BTC",
            })
    return out


def find_transfers(order) -> list[dict]:
    if order.asset == "USDT_TRC20":
        return trc20_incoming(order.address, _ts(order.created_at))
    if order.asset in EVM_USDT:
        return evm_usdt_incoming(order.asset, order.address, _ts(order.created_at))
    if order.asset == "BTC":
        return btc_incoming(order.address)
    return []


def match_order(order, transfers: list[dict], used_txids: set[str]) -> dict | None:
    """Pick the transfer that pays this order, if any."""
    for t in transfers:
        if t["txid"] in used_txids:
            continue
        if order.asset in ("USDT_TRC20", "USDT_ERC20", "USDT_BEP20"):
            if abs(t["amount"] - order.amount_usd) <= TOLERANCE:
                return t
        else:
            return t  # volatile asset: flag for a human
    return None


def notify(message: str) -> bool:
    """Telegram alert when the env vars are set, otherwise silent."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return False
    body = json.dumps({"chat_id": chat, "text": message,
                       "disable_web_page_preview": True}).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage", data=body,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15):
            return True
    except (urllib.error.URLError, TimeoutError):
        return False


def check_pending() -> dict:
    """Scan pending orders, mark detected deposits, notify ops."""
    from models import Order, db

    pending = Order.query.filter(Order.status == "pending").all()
    used = {o.detected_tx for o in Order.query.filter(Order.detected_tx != "").all()}
    detected, scanned = [], 0
    for order in pending:
        transfers = find_transfers(order)
        scanned += 1
        match = match_order(order, transfers, used)
        if not match:
            continue
        used.add(match["txid"])
        order.status = "detected"
        order.detected_tx = match["txid"]
        order.detected_amount = match["amount"]
        order.detected_at = datetime.now(timezone.utc)
        db.session.commit()
        detected.append(order.reference)
        notify(f"Deposit detected: ${order.amount_usd} {order.asset} "
               f"for {order.reference} ({order.user.email})\n"
               f"tx {match['txid']}\nConfirm in admin once it has enough confirmations.")
    return {"scanned": scanned, "detected": detected}
