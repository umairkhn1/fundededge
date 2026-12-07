from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def utcnow():
    return datetime.now(timezone.utc)


class User(db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(190), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    full_name = db.Column(db.String(120), nullable=False, default="")
    country = db.Column(db.String(80), default="")
    is_admin = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    accounts = db.relationship("Account", back_populates="user", cascade="all, delete-orphan")


class Plan(db.Model):
    __tablename__ = "plans"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(60), nullable=False)
    size = db.Column(db.Integer, nullable=False)
    price_usd = db.Column(db.Integer, nullable=False)
    profit_target_pct = db.Column(db.Float, default=0.10, nullable=False)
    max_daily_loss_pct = db.Column(db.Float, default=0.05, nullable=False)
    max_total_loss_pct = db.Column(db.Float, default=0.10, nullable=False)
    min_trading_days = db.Column(db.Integer, default=4, nullable=False)
    profit_split_pct = db.Column(db.Integer, default=80, nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)


class Account(db.Model):
    __tablename__ = "accounts"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    plan_id = db.Column(db.Integer, db.ForeignKey("plans.id"), nullable=False)
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=True)
    login = db.Column(db.String(40), unique=True, nullable=False)
    size = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), default="in_progress", nullable=False)
    kyc_status = db.Column(db.String(20), default="pending", nullable=False)
    payment_status = db.Column(db.String(20), default="paid", nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    user = db.relationship("User", back_populates="accounts")
    plan = db.relationship("Plan")
    trades = db.relationship("Trade", back_populates="account", cascade="all, delete-orphan",
                             order_by="Trade.day")
    positions = db.relationship("Position", back_populates="account", cascade="all, delete-orphan",
                                order_by="Position.opened_at")
    payouts = db.relationship("Payout", back_populates="account", cascade="all, delete-orphan")


class Trade(db.Model):
    __tablename__ = "trades"
    id = db.Column(db.Integer, primary_key=True)
    account_id = db.Column(db.Integer, db.ForeignKey("accounts.id"), nullable=False, index=True)
    symbol = db.Column(db.String(20), nullable=False)
    side = db.Column(db.String(10), nullable=False, default="buy")
    lots = db.Column(db.Float, default=0.10)
    pnl = db.Column(db.Float, nullable=False)
    day = db.Column(db.Date, nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    account = db.relationship("Account", back_populates="trades")


class Position(db.Model):
    """A live position opened from the terminal.

    Price comes from the public market feed; a closed position becomes a Trade so
    the rule engine and the equity curve keep reading one table.
    """
    __tablename__ = "positions"
    id = db.Column(db.Integer, primary_key=True)
    account_id = db.Column(db.Integer, db.ForeignKey("accounts.id"), nullable=False, index=True)
    symbol = db.Column(db.String(20), nullable=False)
    side = db.Column(db.String(10), nullable=False, default="buy")
    quantity = db.Column(db.Float, nullable=False)
    entry_price = db.Column(db.Float, nullable=False)
    notional = db.Column(db.Float, nullable=False)
    status = db.Column(db.String(12), default="open", nullable=False, index=True)
    opened_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    closed_at = db.Column(db.DateTime)
    exit_price = db.Column(db.Float)
    pnl = db.Column(db.Float)

    account = db.relationship("Account", back_populates="positions")


class Order(db.Model):
    """Crypto checkout order. Account is provisioned only after ops confirms the deposit."""
    __tablename__ = "orders"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    plan_id = db.Column(db.Integer, db.ForeignKey("plans.id"), nullable=False)
    amount_usd = db.Column(db.Float, nullable=False)
    asset = db.Column(db.String(20), nullable=False, default="USDT_TRC20")
    address = db.Column(db.String(120), nullable=False)
    reference = db.Column(db.String(20), unique=True, nullable=False, index=True)
    status = db.Column(db.String(20), default="pending", nullable=False)
    tx_hash = db.Column(db.String(160), default="")
    submitted_at = db.Column(db.DateTime)   # trader pressed "I have sent the payment"
    detected_tx = db.Column(db.String(160), default="")
    detected_amount = db.Column(db.Float, default=0.0)
    detected_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    confirmed_at = db.Column(db.DateTime)

    user = db.relationship("User")
    plan = db.relationship("Plan")
    account = db.relationship("Account", backref="order", uselist=False)


class KycSubmission(db.Model):
    """Manual KYC: trader uploads documents, ops reviews against a checklist."""
    __tablename__ = "kyc_submissions"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, unique=True, index=True)
    legal_name = db.Column(db.String(140), nullable=False)
    country = db.Column(db.String(80), nullable=False)
    dob = db.Column(db.String(20), default="")
    id_type = db.Column(db.String(30), default="passport")
    id_number = db.Column(db.String(60), nullable=False)
    id_number_norm = db.Column(db.String(60), nullable=False, index=True)
    address = db.Column(db.String(240), default="")
    doc_path = db.Column(db.String(240), default="")
    selfie_path = db.Column(db.String(240), default="")
    status = db.Column(db.String(20), default="pending", nullable=False)
    note = db.Column(db.String(400), default="")
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    reviewed_at = db.Column(db.DateTime)

    user = db.relationship("User")


class Payout(db.Model):
    __tablename__ = "payouts"
    id = db.Column(db.Integer, primary_key=True)
    account_id = db.Column(db.Integer, db.ForeignKey("accounts.id"), nullable=False, index=True)
    amount = db.Column(db.Float, nullable=False)
    method = db.Column(db.String(40), default="crypto")
    status = db.Column(db.String(20), default="requested", nullable=False)
    requested_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    account = db.relationship("Account", back_populates="payouts")
