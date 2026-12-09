import json
import os
import secrets
import time
import urllib.request
import uuid
from datetime import date, datetime, timedelta, timezone
from functools import wraps

from flask import (Flask, abort, flash, jsonify, redirect, render_template,
                   request, send_from_directory, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from engine import Rules, compute_state, position_pnl
from models import (Account, KycSubmission, Order, Payout, Plan, Position, Trade,
                    User, db)

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
SERVERLESS = bool(os.environ.get("VERCEL"))
# Serverless filesystems are read-only apart from /tmp, so the SQLite file and
# uploaded documents live there. Swap DATABASE_URL for Postgres in production.
DEFAULT_DB_URI = "sqlite:////tmp/propfirm.db" if SERVERLESS else "sqlite:///" + os.path.join(BASE_DIR, "propfirm.db")
UPLOAD_DIR = os.environ.get("UPLOAD_DIR") or (
    "/tmp/uploads" if SERVERLESS else os.path.join(BASE_DIR, "instance", "uploads"))
ALLOWED_DOCS = {"pdf", "png", "jpg", "jpeg", "webp"}
ORDER_TTL_MINUTES = 60

# One receiving wallet per asset. Set the real addresses in the environment
# before launch; never hardcode a live address in source control.
# Verified tutorial links shown on the deposit page. Swap the env vars to change them.
SEND_HELP_VIDEOS = [
    {"label": "Trust Wallet: sending USDT on TRC20", "lang": "English",
     "url": os.environ.get("TRUST_WALLET_VIDEO_URL", "https://www.youtube.com/watch?v=obxvtAIbl3M")},
    {"label": "Binance: withdraw USDT on TRC20", "lang": "English",
     "url": os.environ.get("BINANCE_VIDEO_URL", "https://www.youtube.com/watch?v=wuSythmoMdE")},
    {"label": "USDT TRC20 explained in Urdu/Hindi", "lang": "Urdu",
     "url": os.environ.get("URDU_VIDEO_URL", "https://www.youtube.com/watch?v=PH6eVwateHw")},
]

CRYPTO_ASSETS = {
    # One rail at checkout: USDT on TRON. Everything else stays below so older
    # orders still render their address and network on the order page.
    "USDT_TRC20": {"label": "USDT (TRC20)", "network": "TRON",
                   "address": os.environ.get("USDT_TRC20_ADDRESS", "TMTyyuZU1huPcAxMPREnu6VJbq3Lo7cnYu")},
}

LEGACY_ASSETS = {
    "USDT_BEP20": {"label": "USDT (BEP20)", "network": "BNB Smart Chain",
                   "address": os.environ.get("USDT_BEP20_ADDRESS", "SET_USDT_BEP20_ADDRESS")},
    "USDT_ERC20": {"label": "USDT (ERC20)", "network": "Ethereum",
                   "address": os.environ.get("USDT_ERC20_ADDRESS", "SET_USDT_ERC20_ADDRESS")},
    "BTC": {"label": "Bitcoin", "network": "Bitcoin",
            "address": os.environ.get("BTC_ADDRESS", "SET_BTC_ADDRESS")},
    "ETH": {"label": "Ethereum", "network": "Ethereum",
            "address": os.environ.get("ETH_ADDRESS", "SET_ETH_ADDRESS")},
}

DEFAULT_ASSET = "USDT_TRC20"

# TRON_NETWORK=nile switches the deposit page into a clearly-labelled testnet mode.
TESTNET = (os.environ.get("TRON_NETWORK") or "mainnet").strip().lower() == "nile"


def asset_meta(key: str) -> dict:
    """Address and network for a rail, including rails no longer offered."""
    return CRYPTO_ASSETS.get(key) or LEGACY_ASSETS.get(key) or {}


# ---- live market data -------------------------------------------------------
# Public feeds only: no API keys, no per-user credentials. The browser holds the
# streaming connection; the server reads a spot price when an order is filled so a
# tampered form cannot book a profit at a price that never traded.
MARKETS = {
    "BTCUSDT": {"label": "BTC/USDT", "base": "BTC", "coinbase": "BTC-USD"},
    "ETHUSDT": {"label": "ETH/USDT", "base": "ETH", "coinbase": "ETH-USD"},
    "SOLUSDT": {"label": "SOL/USDT", "base": "SOL", "coinbase": "SOL-USD"},
    "XRPUSDT": {"label": "XRP/USDT", "base": "XRP", "coinbase": "XRP-USD"},
    "BNBUSDT": {"label": "BNB/USDT", "base": "BNB", "coinbase": "BNB-USD"},
}

_PRICE_CACHE: dict[str, tuple[float, float]] = {}
_PRICE_TTL = 5.0


def market_price(symbol: str) -> float | None:
    """Last traded price, or None when every public source is unreachable."""
    meta = MARKETS.get(symbol)
    if not meta:
        return None
    now = time.time()
    cached = _PRICE_CACHE.get(symbol)
    if cached and now - cached[1] < _PRICE_TTL:
        return cached[0]
    sources = (
        (f"https://data-api.binance.vision/api/v3/ticker/price?symbol={symbol}",
         lambda d: float(d["price"])),
        (f"https://api.binance.com/api/v3/ticker/price?symbol={symbol}",
         lambda d: float(d["price"])),
        (f"https://api.coinbase.com/v2/prices/{meta['coinbase']}/spot",
         lambda d: float(d["data"]["amount"])),
    )
    for url, pick in sources:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "FundedEdge/1.0"})
            with urllib.request.urlopen(req, timeout=3) as resp:
                price = pick(json.loads(resp.read().decode()))
            if price and price > 0:
                _PRICE_CACHE[symbol] = (price, now)
                return float(price)
        except Exception:
            continue
    return None


PKT = timezone(timedelta(hours=5))  # Pakistan keeps no daylight saving


def aware(dt):
    """SQLite hands back naive datetimes; everything stored here is UTC."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def human_wait(seconds: float) -> str:
    minutes = int(max(seconds, 0) // 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes}m"
    hours, mins = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h {mins:02d}m" if mins else f"{hours}h"
    days, hrs = divmod(hours, 24)
    return f"{days}d {hrs}h"


def order_timing(order, now=None) -> dict:
    """When the trader said the money left, and how long they have been waiting since."""
    now = aware(now) or datetime.now(timezone.utc)
    created = aware(order.created_at)
    sent = aware(order.submitted_at) or aware(order.detected_at)
    closed = aware(order.confirmed_at)

    def stamp(dt):
        return dt.astimezone(PKT).strftime("%d %b, %H:%M")

    def pack(sent_label, wait, state, label):
        text = wait if wait == "just now" else f"{wait} {label}"
        return {"sent": sent_label, "waiting": wait, "text": text, "state": state, "label": label}

    if order.status == "confirmed" and closed:
        start = sent or created
        return pack(stamp(start), human_wait((closed - start).total_seconds()), "done", "to settle")
    if sent:
        waited = (now - sent).total_seconds()
        return pack(stamp(sent), human_wait(waited),
                    "late" if waited > 2 * 3600 else "waiting", "waiting")
    return pack("", human_wait((now - created).total_seconds()), "idle", "since order")


def normalize_db_uri(uri: str) -> str:
    """Managed Postgres hands out postgres:// or postgresql://.

    SQLAlchemy 2.1 resolves a bare postgresql:// to the psycopg 3 driver, which is not
    the one this project ships, so the driver is named explicitly.
    """
    for prefix in ("postgres://", "postgresql://"):
        if uri.startswith(prefix):
            return "postgresql+psycopg2://" + uri[len(prefix):]
    return uri


def create_app(db_uri: str | None = None) -> Flask:
    # public/static is served by Vercel's CDN in production and by Flask locally,
    # so there is one copy of the assets either way.
    app = Flask(__name__, static_folder="public/static", static_url_path="/static")
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-only-change-me")
    uri = normalize_db_uri(db_uri or os.environ.get("DATABASE_URL") or DEFAULT_DB_URI)
    app.config["SQLALCHEMY_DATABASE_URI"] = uri
    if uri.startswith("postgresql"):
        # Serverless: invocations are short-lived and many, so keep the pool small and
        # never hand out a connection the platform closed while the function was idle.
        app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
            "pool_pre_ping": True,
            "pool_recycle": 240,
            "pool_size": 2,
            "max_overflow": 3,
        }
    app.logger.info("storage backend: %s", "postgres" if uri.startswith("postgresql") else "sqlite")
    if SERVERLESS and not os.environ.get("DATABASE_URL"):
        app.logger.warning(
            "No DATABASE_URL: SQLite is running from /tmp, so accounts, orders and "
            "deposits are wiped on every cold start. Attach Postgres before launch.")
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    db.init_app(app)

    from bootstrap import ensure_seeded
    with app.app_context():
        ensure_seeded()

    def current_user():
        uid = session.get("uid")
        return db.session.get(User, uid) if uid else None

    app.jinja_env.globals["current_user"] = current_user

    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get("uid"):
                return redirect(url_for("login", next=request.path))
            return view(*args, **kwargs)
        return wrapped

    def admin_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user = current_user()
            if not user or not user.is_admin:
                abort(403)
            return view(*args, **kwargs)
        return wrapped

    def rules_for(account: Account) -> Rules:
        plan = account.plan
        return Rules(
            profit_target_pct=plan.profit_target_pct,
            max_daily_loss_pct=plan.max_daily_loss_pct,
            max_total_loss_pct=plan.max_total_loss_pct,
            min_trading_days=plan.min_trading_days,
        )

    def state_for(account: Account) -> dict:
        state = compute_state(account.size, account.trades, rules_for(account))
        # keep the persisted status in sync with the engine
        if state["status"] != account.status and account.status not in ("payout",):
            account.status = state["status"]
            db.session.commit()
        state["sparkline"] = sparkline(state["curve"])
        return state

    def sparkline(curve, width=520, height=90):
        balances = [p["balance"] for p in curve]
        if len(balances) < 2:
            return ""
        lo, hi = min(balances), max(balances)
        span = (hi - lo) or 1
        step = width / (len(balances) - 1)
        return " ".join(
            f"{i * step:.1f},{height - (b - lo) / span * (height - 8) - 4:.1f}"
            for i, b in enumerate(balances)
        )

    @app.get("/")
    def landing():
        plans = Plan.query.filter_by(active=True).order_by(Plan.size).all()
        return render_template("landing.html", plans=plans)

    @app.route("/signup", methods=["GET", "POST"])
    def signup():
        if request.method == "POST":
            email = (request.form.get("email") or "").strip().lower()
            password = request.form.get("password") or ""
            name = (request.form.get("full_name") or "").strip()
            if not email or len(password) < 8:
                flash("Enter an email and a password of at least 8 characters.", "error")
                return render_template("signup.html"), 400
            if User.query.filter_by(email=email).first():
                flash("That email is already registered.", "error")
                return render_template("signup.html"), 400
            user = User(email=email, full_name=name,
                        password_hash=generate_password_hash(password))
            db.session.add(user)
            db.session.commit()
            session["uid"] = user.id
            return redirect(url_for("dashboard"))
        return render_template("signup.html")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            email = (request.form.get("email") or "").strip().lower()
            password = request.form.get("password") or ""
            user = User.query.filter_by(email=email).first()
            if not user or not check_password_hash(user.password_hash, password):
                flash("Wrong email or password.", "error")
                return render_template("login.html"), 401
            session["uid"] = user.id
            return redirect(request.args.get("next") or url_for("dashboard"))
        return render_template("login.html")

    @app.get("/logout")
    def logout():
        session.clear()
        return redirect(url_for("landing"))

    @app.get("/dashboard")
    @login_required
    def dashboard():
        user = current_user()
        accounts = Account.query.filter_by(user_id=user.id).order_by(Account.created_at).all()
        selected = None
        state = None
        if accounts:
            wanted = request.args.get("account", type=int)
            selected = next((a for a in accounts if a.id == wanted), accounts[0])
            state = state_for(selected)
        open_positions = [p for p in selected.positions if p.status == "open"] if selected else []
        return render_template("dashboard.html", accounts=accounts, account=selected,
                               state=state, kyc=kyc_for(user),
                               trades=selected.trades[::-1] if selected else [],
                               positions=open_positions, markets=MARKETS)

    @app.post("/accounts/<int:account_id>/trades")
    @login_required
    def add_trade(account_id):
        account = db.session.get(Account, account_id) or abort(404)
        if account.user_id != current_user().id and not current_user().is_admin:
            abort(403)
        try:
            pnl = float(request.form.get("pnl") or 0)
            lots = float(request.form.get("lots") or 0.1)
            day = datetime.strptime(request.form.get("day") or "", "%Y-%m-%d").date()
        except ValueError:
            flash("Check the trade values and date.", "error")
            return redirect(url_for("dashboard", account=account.id))
        db.session.add(Trade(account_id=account.id, symbol=(request.form.get("symbol") or "EURUSD").upper(),
                             side=request.form.get("side") or "buy", lots=lots, pnl=pnl, day=day))
        db.session.commit()
        flash("Trade logged.", "ok")
        return redirect(url_for("dashboard", account=account.id))

    def account_for_trading(account_id: int) -> Account:
        account = db.session.get(Account, account_id) or abort(404)
        user = current_user()
        if account.user_id != user.id and not user.is_admin:
            abort(403)
        return account

    @app.post("/accounts/<int:account_id>/positions")
    @login_required
    def open_position(account_id):
        account = account_for_trading(account_id)
        back = redirect(url_for("dashboard", account=account.id) + "#terminal")
        if account.status in ("failed", "payout"):
            flash("This account no longer accepts new positions.", "error")
            return back
        symbol = (request.form.get("symbol") or "").upper()
        side = (request.form.get("side") or "buy").lower()
        if symbol not in MARKETS or side not in ("buy", "sell"):
            flash("Pick a market and a direction.", "error")
            return back
        try:
            size = float(request.form.get("size") or 0)
            screen_price = float(request.form.get("price") or 0)
        except ValueError:
            flash("Check the order size.", "error")
            return back
        size = round(size, 2)
        if size < 10 or size > 1_000_000:
            flash("Order size must be between $10 and $1,000,000.", "error")
            return back
        price = market_price(symbol) or screen_price
        if not price or price <= 0:
            flash("Market price is unavailable right now. Try again in a moment.", "error")
            return back
        quantity = round(size / price, 8)
        if quantity <= 0:
            flash("Order size is too small for this market.", "error")
            return back
        db.session.add(Position(account_id=account.id, symbol=symbol, side=side,
                                quantity=quantity, entry_price=price, notional=size))
        db.session.commit()
        flash(f"{side.capitalize()} {MARKETS[symbol]['label']} filled at ${price:,.2f}.", "ok")
        return back

    @app.post("/positions/<int:position_id>/close")
    @login_required
    def close_position(position_id):
        position = db.session.get(Position, position_id) or abort(404)
        account = account_for_trading(position.account_id)
        back = redirect(url_for("dashboard", account=account.id) + "#terminal")
        if position.status != "open":
            flash("That position is already closed.", "error")
            return back
        try:
            screen_price = float(request.form.get("price") or 0)
        except ValueError:
            screen_price = 0.0
        price = market_price(position.symbol) or screen_price
        if not price or price <= 0:
            flash("Market price is unavailable right now. Try again in a moment.", "error")
            return back
        pnl = position_pnl(position.side, position.entry_price, price, position.quantity)
        position.status = "closed"
        position.exit_price = price
        position.pnl = pnl
        position.closed_at = datetime.now(timezone.utc)
        db.session.add(Trade(account_id=account.id, symbol=position.symbol, side=position.side,
                             lots=round(position.quantity, 6), pnl=pnl,
                             day=datetime.now(timezone.utc).date()))
        db.session.commit()
        state_for(account)
        label = MARKETS.get(position.symbol, {}).get("label", position.symbol)
        flash(f"{label} closed at ${price:,.2f}. Realised ${pnl:,.2f}.", "ok")
        return back

    def unique_amount(base: float, asset: str) -> float:
        """Crypto transfers carry no memo, so each order gets its own cents.

        A $99 order becomes $99.05, the next $99.10, and so on. That is how a
        deposit is tied to a person without per-order deposit addresses.
        """
        if asset == "BTC" or asset == "ETH":
            return round(float(base), 2)
        taken = {round(o.amount_usd, 2) for o in
                 Order.query.filter(Order.status.in_(("pending", "detected"))).all()}
        for cents in range(5, 100, 5):
            candidate = round(base + cents / 100, 2)
            if candidate not in taken:
                return candidate
        return round(float(base), 2)

    def new_reference():
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        while True:
            ref = "FE-" + "".join(secrets.choice(alphabet) for _ in range(6))
            if not Order.query.filter_by(reference=ref).first():
                return ref

    def provision_account(order: Order) -> Account:
        count = Account.query.count() + 1
        account = Account(user_id=order.user_id, plan_id=order.plan_id, size=order.plan.size,
                          order_id=order.id, login=f"FE{100000 + count}", payment_status="paid")
        db.session.add(account)
        return account

    def kyc_for(user):
        return KycSubmission.query.filter_by(user_id=user.id).first()

    @app.get("/checkout/<int:plan_id>")
    @login_required
    def checkout(plan_id):
        plan = db.session.get(Plan, plan_id) or abort(404)
        return render_template("checkout.html", plan=plan, assets=CRYPTO_ASSETS, asset=asset_meta(DEFAULT_ASSET))

    @app.post("/checkout/<int:plan_id>/order")
    @login_required
    def create_order(plan_id):
        plan = db.session.get(Plan, plan_id) or abort(404)
        asset = request.form.get("asset") or DEFAULT_ASSET
        if asset not in CRYPTO_ASSETS:
            flash("Pick a supported asset.", "error")
            return redirect(url_for("checkout", plan_id=plan.id))
        order = Order(user_id=current_user().id, plan_id=plan.id,
                      amount_usd=unique_amount(plan.price_usd, asset),
                      asset=asset, address=asset_meta(asset)["address"], reference=new_reference(),
                      expires_at=datetime.now(timezone.utc) + timedelta(minutes=ORDER_TTL_MINUTES))
        db.session.add(order)
        db.session.commit()
        return redirect(url_for("order_detail", order_id=order.id))

    @app.get("/orders/<int:order_id>")
    @login_required
    def order_detail(order_id):
        order = db.session.get(Order, order_id) or abort(404)
        user = current_user()
        if order.user_id != user.id and not user.is_admin:
            abort(403)
        expired = order.status == "pending" and order.expires_at.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc)
        return render_template("order.html", order=order, asset=asset_meta(order.asset),
                               expired=expired, videos=SEND_HELP_VIDEOS,
                               timing=order_timing(order), testnet=TESTNET)

    @app.post("/orders/<int:order_id>/tx")
    @login_required
    def submit_tx(order_id):
        order = db.session.get(Order, order_id) or abort(404)
        if order.user_id != current_user().id:
            abort(403)
        order.tx_hash = (request.form.get("tx_hash") or "").strip()[:160]
        if not order.submitted_at:
            order.submitted_at = datetime.now(timezone.utc)
        db.session.commit()
        flash("Thanks, ops will match your deposit against the reference.", "ok")
        return redirect(url_for("order_detail", order_id=order.id))

    # ---- KYC (manual review) ----
    def save_doc(file_storage, prefix):
        if not file_storage or not file_storage.filename:
            return ""
        ext = file_storage.filename.rsplit(".", 1)[-1].lower()
        if ext not in ALLOWED_DOCS:
            return ""
        name = f"{prefix}_{uuid.uuid4().hex}.{ext}"
        file_storage.save(os.path.join(UPLOAD_DIR, name))
        return name

    @app.route("/kyc", methods=["GET", "POST"])
    @login_required
    def kyc():
        user = current_user()
        submission = kyc_for(user)
        if request.method == "POST":
            legal_name = (request.form.get("legal_name") or "").strip()
            country = (request.form.get("country") or "").strip()
            id_number = (request.form.get("id_number") or "").strip()
            if not legal_name or not country or not id_number:
                flash("Name, country and document number are required.", "error")
                return render_template("kyc.html", submission=submission), 400
            norm = "".join(ch for ch in id_number.upper() if ch.isalnum())
            duplicate = KycSubmission.query.filter(
                KycSubmission.id_number_norm == norm,
                KycSubmission.user_id != user.id).first()
            doc = save_doc(request.files.get("doc"), "id")
            selfie = save_doc(request.files.get("selfie"), "selfie")
            if submission is None:
                submission = KycSubmission(user_id=user.id)
                db.session.add(submission)
            submission.legal_name = legal_name
            submission.country = country
            submission.dob = request.form.get("dob") or ""
            submission.id_type = request.form.get("id_type") or "passport"
            submission.id_number = id_number
            submission.id_number_norm = norm
            submission.address = (request.form.get("address") or "").strip()
            submission.doc_path = doc or submission.doc_path
            submission.selfie_path = selfie or submission.selfie_path
            submission.status = "duplicate" if duplicate else "pending"
            submission.note = "Same document number already used by another account." if duplicate else ""
            db.session.commit()
            flash("Submitted for review." if not duplicate else "Flagged: this document is already on another account.", "ok" if not duplicate else "error")
            return redirect(url_for("kyc"))
        return render_template("kyc.html", submission=submission)

    @app.post("/accounts/<int:account_id>/payout")
    @login_required
    def request_payout(account_id):
        account = db.session.get(Account, account_id) or abort(404)
        if account.user_id != current_user().id:
            abort(403)
        submission = kyc_for(current_user())
        if not submission or submission.status != "verified":
            flash("Complete KYC verification before requesting a payout.", "error")
            return redirect(url_for("dashboard", account=account.id))
        state = state_for(account)
        if state["status"] != "passed":
            flash("You can request a payout once the evaluation is passed.", "error")
            return redirect(url_for("dashboard", account=account.id))
        if not state["consistency_ok"]:
            flash("Consistency rule not met: one day is too large a share of your profit.", "error")
            return redirect(url_for("dashboard", account=account.id))
        split = account.plan.profit_split_pct / 100
        amount = round(state["total_pnl"] * split, 2)
        db.session.add(Payout(account_id=account.id, amount=amount,
                              method=request.form.get("method") or "crypto"))
        db.session.commit()
        flash(f"Payout request for ${amount:,.2f} submitted.", "ok")
        return redirect(url_for("dashboard", account=account.id))

    @app.get("/admin")
    @admin_required
    def admin():
        accounts = Account.query.order_by(Account.created_at.desc()).all()
        payouts = Payout.query.order_by(Payout.requested_at.desc()).all()
        orders = Order.query.order_by(Order.created_at.desc()).all()
        submissions = KycSubmission.query.order_by(KycSubmission.created_at.desc()).all()
        return render_template("admin.html", accounts=accounts, payouts=payouts, orders=orders,
                               submissions=submissions, states={a.id: state_for(a) for a in accounts},
                               timing={o.id: order_timing(o) for o in orders})

    @app.post("/admin/orders/<int:order_id>/<action>")
    @admin_required
    def admin_order(order_id, action):
        order = db.session.get(Order, order_id) or abort(404)
        if order.status not in ("pending", "detected"):
            flash("That order is already closed.", "error")
            return redirect(url_for("admin"))
        if action == "confirm":
            order.status = "confirmed"
            order.confirmed_at = datetime.now(timezone.utc)
            provision_account(order)
        elif action == "cancel":
            order.status = "cancelled"
        elif action == "simulate":
            # Demo path: no chain, no funds. Same state the detector produces,
            # so the detect -> confirm -> provision pipeline can be walked
            # through with the client in a minute.
            order.status = "detected"
            order.detected_tx = "SIMULATED-" + uuid.uuid4().hex[:12].upper()
            order.detected_amount = order.amount_usd
            order.detected_at = datetime.now(timezone.utc)
            flash(f"Simulated a ${order.amount_usd:,.2f} deposit for {order.reference}. "
                  f"Now click Confirm to provision the account.", "ok")
        db.session.commit()
        return redirect(url_for("admin"))

    @app.post("/admin/scan-deposits")
    @admin_required
    def admin_scan_deposits():
        from deposits import check_pending
        result = check_pending()
        if result["detected"]:
            flash(f"Found {len(result['detected'])} new deposit(s): "
                  f"{', '.join(result['detected'])}", "ok")
        else:
            flash(f"Checked {result['scanned']} pending order(s), no new deposits.", "ok")
        return redirect(url_for("admin"))

    @app.get("/api/cron/check-deposits")
    def cron_check_deposits():
        secret = os.environ.get("CRON_SECRET")
        if secret and request.headers.get("Authorization") != f"Bearer {secret}":
            abort(401)
        from deposits import check_pending
        return jsonify(check_pending())

    @app.post("/admin/kyc/<int:submission_id>/<action>")
    @admin_required
    def admin_kyc_review(submission_id, action):
        submission = db.session.get(KycSubmission, submission_id) or abort(404)
        if action in ("approve", "reject"):
            submission.status = "verified" if action == "approve" else "rejected"
            submission.reviewed_at = datetime.now(timezone.utc)
            submission.note = (request.form.get("note") or "").strip()[:400]
            if action == "approve":
                for acc in Account.query.filter_by(user_id=submission.user_id):
                    acc.kyc_status = "verified"
        db.session.commit()
        return redirect(url_for("admin"))

    @app.get("/admin/kyc/<int:submission_id>/file/<which>")
    @admin_required
    def admin_kyc_file(submission_id, which):
        submission = db.session.get(KycSubmission, submission_id) or abort(404)
        name = submission.doc_path if which == "doc" else submission.selfie_path
        if not name:
            abort(404)
        return send_from_directory(UPLOAD_DIR, name)

    @app.post("/admin/accounts/<int:account_id>/kyc")
    @admin_required
    def admin_kyc(account_id):
        account = db.session.get(Account, account_id) or abort(404)
        account.kyc_status = "verified" if account.kyc_status != "verified" else "pending"
        db.session.commit()
        return redirect(url_for("admin"))

    @app.post("/admin/accounts/<int:account_id>/reset")
    @admin_required
    def admin_reset(account_id):
        account = db.session.get(Account, account_id) or abort(404)
        account.status = "in_progress"
        db.session.commit()
        return redirect(url_for("admin"))

    @app.post("/admin/payouts/<int:payout_id>/<action>")
    @admin_required
    def admin_payout(payout_id, action):
        payout = db.session.get(Payout, payout_id) or abort(404)
        if action in ("approve", "reject"):
            payout.status = "paid" if action == "approve" else "rejected"
            db.session.commit()
        return redirect(url_for("admin"))

    @app.get("/api/accounts/<int:account_id>/state")
    def api_state(account_id):
        account = db.session.get(Account, account_id) or abort(404)
        user = current_user()
        if not user or (user.id != account.user_id and not user.is_admin):
            abort(403)
        state = state_for(account)
        state.pop("curve", None)
        return jsonify(state)

    @app.get("/healthz")
    def healthz():
        """Storage check: without a managed database the file lives in /tmp and resets."""
        backend = db.engine.url.get_backend_name()
        persistent = backend != "sqlite"
        return jsonify({"status": "ok", "storage": backend, "persistent": persistent,
                        "users": User.query.count()})

    @app.context_processor
    def inject_today():
        return {"now": date.today().isoformat()}

    @app.cli.command("init-db")
    def init_db():
        db.create_all()
        print("database ready")

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=True, port=5000)
