"""Seed demo data: plans, an admin, a trader with a live evaluation."""
from datetime import date, datetime, timedelta, timezone

from app import create_app
from models import Account, Order, Plan, Trade, User, db
from werkzeug.security import generate_password_hash

PLANS = [
    dict(name="Starter", size=10_000, price_usd=99, profit_split_pct=80),
    dict(name="Standard", size=25_000, price_usd=199, profit_split_pct=85),
    dict(name="Advanced", size=50_000, price_usd=329, profit_split_pct=90),
    dict(name="Pro", size=100_000, price_usd=549, profit_split_pct=90),
]

DEMO_TRADES = [
    ("EURUSD", "buy", 0.50, 320.00, 6),
    ("XAUUSD", "sell", 0.20, -140.00, 5),
    ("GBPUSD", "buy", 0.40, 480.00, 4),
    ("USDJPY", "sell", 0.30, -90.00, 3),
    ("XAUUSD", "buy", 0.25, 610.00, 2),
    ("EURUSD", "sell", 0.35, 140.00, 1),
    ("US30", "buy", 0.15, 700.00, 7),
    ("XAUUSD", "buy", 0.30, 520.00, 0),
]


def main():
    app = create_app()
    with app.app_context():
        db.drop_all()
        db.create_all()

        for p in PLANS:
            db.session.add(Plan(**p))

        admin = User(email="admin@fundededge.test", full_name="Operations",
                     password_hash=generate_password_hash("admin1234"), is_admin=True)
        trader = User(email="trader@fundededge.test", full_name="Demo Trader",
                      password_hash=generate_password_hash("trader1234"), country="Pakistan")
        db.session.add_all([admin, trader])
        db.session.commit()

        plan = Plan.query.filter_by(size=25_000).first()
        account = Account(user_id=trader.id, plan_id=plan.id, size=plan.size,
                          login="FE100001", kyc_status="verified")
        db.session.add(account)
        db.session.commit()

        today = date.today()
        for symbol, side, lots, pnl, days_ago in DEMO_TRADES:
            db.session.add(Trade(account_id=account.id, symbol=symbol, side=side, lots=lots,
                                 pnl=pnl, day=today - timedelta(days=days_ago)))
        # one pending crypto order so the confirm flow can be demoed
        db.session.add(Order(user_id=trader.id, plan_id=plan.id, amount_usd=plan.price_usd,
                             asset="USDT_TRC20", address="SET_USDT_TRC20_ADDRESS",
                             reference="FE-DEMO1",
                             expires_at=datetime.now(timezone.utc) + timedelta(minutes=60)))
        db.session.commit()
        print("seeded: admin@fundededge.test / admin1234, trader@fundededge.test / trader1234")


if __name__ == "__main__":
    main()
