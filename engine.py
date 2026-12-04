"""Evaluation rule engine.

Pure functions over a list of trade-like objects (anything with `.day` and
`.pnl`), so the same logic powers the dashboard, the API and the unit tests.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Iterable, Protocol

EPS = 1e-9


class TradeLike(Protocol):
    day: date
    pnl: float


@dataclass(frozen=True)
class Rules:
    """Default rule set. Tune these, then persist per plan in the DB."""

    profit_target_pct: float = 0.10
    max_daily_loss_pct: float = 0.05
    max_total_loss_pct: float = 0.10
    min_trading_days: int = 4
    consistency_pct: float = 0.40


def position_pnl(side: str, entry: float, exit_price: float, quantity: float) -> float:
    """Realised P&L on a closed position, in account currency, to the cent."""
    direction = 1 if side == "buy" else -1
    return round((float(exit_price) - float(entry)) * float(quantity) * direction, 2)


def daily_pnl(trades: Iterable[TradeLike]) -> dict[date, float]:
    days: dict[date, float] = defaultdict(float)
    for t in trades:
        days[t.day] += float(t.pnl)
    return dict(sorted(days.items()))


def compute_state(initial_balance: float, trades: Iterable[TradeLike],
                  rules: Rules = Rules()) -> dict:
    """Return the full evaluation state for one account."""
    days = daily_pnl(trades)

    target = round(initial_balance * rules.profit_target_pct, 2)
    daily_limit = round(initial_balance * rules.max_daily_loss_pct, 2)
    max_limit = round(initial_balance * rules.max_total_loss_pct, 2)

    balance = float(initial_balance)
    worst_daily_loss = 0.0
    violations: list[str] = []
    curve = [{"day": None, "balance": round(balance, 2)}]

    for day, pnl in days.items():
        balance = round(balance + pnl, 2)
        loss_today = max(0.0, -pnl)
        worst_daily_loss = max(worst_daily_loss, loss_today)

        if loss_today > daily_limit + EPS:
            violations.append(
                f"Daily loss of ${loss_today:,.2f} on {day.isoformat()} "
                f"breached the ${daily_limit:,.2f} daily limit."
            )
        if initial_balance - balance > max_limit + EPS:
            violations.append(
                f"Cumulative loss of ${initial_balance - balance:,.2f} "
                f"breached the ${max_limit:,.2f} maximum loss."
            )
        curve.append({"day": day.isoformat(), "balance": balance})

    total_pnl = round(balance - initial_balance, 2)
    trading_days = len(days)
    best_day = max(days.values()) if days else 0.0
    best_day_share = round(best_day / total_pnl, 4) if total_pnl > 0 else 0.0
    consistency_ok = best_day_share <= rules.consistency_pct + EPS

    if violations:
        status = "failed"
    elif total_pnl >= target - EPS and trading_days >= rules.min_trading_days:
        status = "passed"
    else:
        status = "in_progress"

    return {
        "status": status,
        "initial_balance": round(initial_balance, 2),
        "balance": balance,
        "equity": balance,
        "total_pnl": total_pnl,
        "target": target,
        "target_progress": round(min(1.0, max(0.0, total_pnl / target)), 4) if target else 0.0,
        "target_remaining": round(max(0.0, target - total_pnl), 2),
        "daily_limit": daily_limit,
        "daily_used": round(worst_daily_loss, 2),
        "daily_progress": round(min(1.0, worst_daily_loss / daily_limit), 4) if daily_limit else 0.0,
        "max_limit": max_limit,
        "max_used": round(max(0.0, initial_balance - balance), 2),
        "max_progress": round(min(1.0, max(0.0, initial_balance - balance) / max_limit), 4) if max_limit else 0.0,
        "trading_days": trading_days,
        "min_trading_days": rules.min_trading_days,
        "best_day": round(best_day, 2),
        "best_day_share": best_day_share,
        "consistency_ok": consistency_ok,
        "violations": violations,
        "curve": curve,
    }
