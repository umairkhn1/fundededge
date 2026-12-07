"""Schema creation and first-run seeding, shared by the CLI and serverless cold starts."""
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import text
from werkzeug.security import generate_password_hash

from models import Account, Order, Plan, Trade, User, db

PLANS = [
    dict(name="Starter", size=10_000, price_usd=99, profit_split_pct=80),
    dict(name="Standard", size=25_000, price_usd=199, profit_split_pct=85),
    dict(name="Advanced", size=50_000, price_usd=329, profit_split_pct=90),
    dict(name="Pro", size=100_000, price_usd=549, profit_split_pct=90),
]

SAMPLE_TRADES = [
    ("EURUSD", "buy", 0.50, 320.00, 6),
    ("XAUUSD", "sell", 0.20, -140.00, 5),
    ("GBPUSD", "buy", 0.40, 480.00, 4),
    ("USDJPY", "sell", 0.30, -90.00, 3),
    ("XAUUSD", "buy", 0.25, 610.00, 2),
    ("EURUSD", "sell", 0.35, 140.00, 1),
    ("US30", "buy", 0.15, 700.00, 7),
    ("XAUUSD", "buy", 0.30, 520.00, 0),
]

DEFAULT_USERS = [
    ("admin@fundededge.com", "admin1234", "Operations", True),
    ("trader@fundededge.com", "trader1234", "Hamza Iqbal", False),
]


def _ensure_columns():
    """create_all never alters an existing table, so add late columns by hand."""
    for sql in ("ALTER TABLE orders ADD COLUMN submitted_at TIMESTAMP",):
        try:
            db.session.execute(text(sql))
            db.session.commit()
        except Exception:
            db.session.rollback()


def seed_data(reset: bool = False) -> bool:
    """Create tables and, when empty, the plan set plus the first trader profile."""
    if reset:
        db.drop_all()
    db.create_all()
    _ensure_columns()
    if Plan.query.count():
        return False

    for plan in PLANS:
        db.session.add(Plan(**plan))
    db.session.commit()

    users = {}
    for email, password, name, is_admin in DEFAULT_USERS:
        user = User(email=email, full_name=name, is_admin=is_admin,
                    country="" if is_admin else "Pakistan",
                    password_hash=generate_password_hash(password))
        db.session.add(user)
        users[email] = user
    db.session.commit()

    trader = users["trader@fundededge.com"]
    plan = Plan.query.filter_by(size=25_000).first()
    account = Account(user_id=trader.id, plan_id=plan.id, size=plan.size,
                      login="FE100001", kyc_status="verified")
    db.session.add(account)
    db.session.commit()

    today = date.today()
    for symbol, side, lots, pnl, days_ago in SAMPLE_TRADES:
        db.session.add(Trade(account_id=account.id, symbol=symbol, side=side, lots=lots,
                             pnl=pnl, day=today - timedelta(days=days_ago)))

    db.session.add(Order(user_id=trader.id, plan_id=plan.id, amount_usd=plan.price_usd,
                         asset="USDT_TRC20", address="SET_USDT_TRC20_ADDRESS",
                         reference="FE-100241",
                         expires_at=datetime.now(timezone.utc) + timedelta(minutes=60)))
    db.session.commit()
    return True


def ensure_seeded() -> None:
    """Safe to call on every boot, including serverless cold starts."""
    try:
        seed_data()
    except Exception as exc:  # never block the app on a seeding race
        db.session.rollback()
        print(f"seed skipped: {exc}")
