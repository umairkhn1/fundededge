# FundedEdge — prop firm platform (prototype)

A working evaluation platform in the FTMO model: traders buy an evaluation, the rule
engine tracks their progress against profit target and drawdown limits, admins verify
KYC and release payouts.

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python seed.py          # creates the DB with demo plans, users and trades
python app.py           # http://127.0.0.1:5000
```

Demo logins (seeded):

| Role | Email | Password |
| --- | --- | --- |
| Admin / ops | admin@fundededge.test | admin1234 |
| Trader | trader@fundededge.test | trader1234 |

Tests: `python -m pytest -q`

## Deploy on Vercel (test deployment)

Vercel detects the Flask app at `app.py` natively, so every path is routed to it
with no rewrite rules. Assets live in `public/static/`, which Vercel serves from the
CDN and Flask serves locally from the same folder.

1. vercel.com, Add New, Project, import `umairkhn1/fundededge`.
2. Framework preset: **Flask** (or leave it on auto-detect).
3. Environment variable: `SECRET_KEY` = any long random string.
4. Deploy.

Do not add a catch-all rewrite to `api/index`: it replaces the request path, so Flask
receives `/api/index` and answers 404 on every page.

What to expect on Vercel: the SQLite file and uploads live in `/tmp`, so the demo
data reseeds on every cold start and uploaded documents disappear. That is fine for
demos and QA. For anything real, set `DATABASE_URL` to a Postgres instance and move
uploads to object storage (S3 or R2).

## What is built

- Marketing site: 3D hero (three.js), rules, pricing pulled from the DB, FAQ
- Signup, login, session auth (hashed passwords)
- Checkout + account provisioning (payment step is simulated)
- Trader dashboard: balance, P&L, equity curve, target / daily loss / max loss bars,
  trading-day counter, violation banner, trade log, payout request
- Admin panel: account list with live state, KYC toggle, reset, payout approve/reject
- Rule engine in `engine.py`: pure functions, 7 unit tests, no Flask dependency
- JSON endpoint `/api/accounts/<id>/state` for a future platform feed

## Rule engine

Defaults in `engine.Rules`, overridable per plan in the `plans` table:

| Rule | Default |
| --- | --- |
| Profit target | 10% of account size |
| Max daily loss | 5% |
| Max overall loss | 10% |
| Min trading days | 4 |
| Consistency | no single day > 40% of total profit |

Statuses: `in_progress`, `passed`, `failed`. A breach fails the account immediately;
target reached before the minimum trading days does not pass.

## Payments: crypto wallet + manual verification

The client's model is supported out of the box:

1. Trader picks a plan and an asset (USDT TRC20/ERC20, BTC, ETH).
2. `/checkout/<plan>/order` creates an `Order` with the plan price, a unique reference
   (`FE-XXXXXX`), the receiving address and a 60 minute expiry.
3. Trader sends the crypto, optionally pastes the tx hash on the order page.
4. Ops opens `/admin`, matches the deposit against the reference and amount, and clicks
   **Confirm**. Only then is the account provisioned. `Cancel` voids the order.

Set the wallets in the environment, never in code:

```bash
export USDT_BEP20_ADDRESS=...   # Trust Wallet "Receive" defaults to BNB Smart Chain
export USDT_TRC20_ADDRESS=...
export USDT_ERC20_ADDRESS=...
export BTC_ADDRESS=...
export ETH_ADDRESS=...
```

A Trust Wallet BEP20 address is the same EVM address as its Ethereum one, so a
wrong-network send between BEP20 and ERC20 is still visible and recoverable in the
wallet. TRC20 is a different chain entirely: USDT sent there by mistake is gone.

### Seeing that someone paid

The app watches the chain, it does not guess from the trader's word.

- **Admin, Deposit orders, "Scan chain now"** checks every pending order against the
  wallet and moves a paid one from `pending` to `detected`, showing the txid and the
  amount received. `Confirm` then provisions the account.
- **Vercel Cron** calls `GET /api/cron/check-deposits` hourly (see `vercel.json`), so
  detection happens without anyone clicking. Hobby plans only allow daily crons.
- **Locally** run `python watcher.py` to poll every 60 seconds.
- **Telegram alert** on every detection: set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.
- `ETHERSCAN_API_KEY` (free) is required for USDT BEP20 and ERC20 detection; one key
  covers both chains. BNB Chain USDT uses 18 decimals, Ethereum USDT uses 6, which the
  parser handles.
- `TRONGRID_API_KEY` is optional but avoids TronGrid rate limits. `CRON_SECRET` locks
  the cron route so only Vercel can call it.

Matching rules: USDT is matched by amount within 3% of the order value, BTC and ETH
flag any incoming transfer after the order was created, and a txid is only ever
credited to one order. Nothing auto-confirms: a human still clicks Confirm.

Ops rules that matter more than the code:

- Credit only after the deposit confirms on chain (USDT TRC20: 20+ confirmations).
- One order, one reference. Never credit a payment that has no matching reference or
  exact amount without checking it by hand.
- Keep the hot wallet near empty. Sweep to cold storage daily and keep the sweep log.
- Underpayment: ask for the difference or cancel and reissue. Overpayment: credit the
  plan and refund the excess to the sending address on record.
- Keep the sending address for every order. Refunds go back to the same address only.

## KYC: manual review

`/kyc` collects legal name, country, DOB, document type and number, address, a document
photo and a selfie. Files land in `instance/uploads` and are only reachable by admins.
`/admin` has the review queue with approve and reject.

- One account per person: document numbers are normalised and cross-checked against
  every other submission. A match is auto-flagged as `duplicate` instead of `pending`.
- Payouts are blocked until the submission is `verified`.
- Before launch: run every submission against a sanctions list (OFAC, EU, UK, UN) and
  keep the result. Manual review without screening is the weak point in an AML file.
- Retention: keep ID images only as long as the client's policy requires, then delete.

## What is deliberately simulated (client must wire these)

1. **Trade feed.** The dashboard form stands in for real trades. Replace it with the
   broker/platform API (TradeLocker, DXtrade, Match-Trader) or a webhook that posts
   closed trades into `Trade`. Keep the engine unchanged.
2. **Payments.** Now crypto with manual confirmation. To automate, point a provider
   (NOWPayments, BTCPay Server, Coinbase Commerce) at per-order addresses and let its
   webhook call the confirm action instead of ops clicking it.
3. **KYC.** Manual by design. Sumsub or Veriff can replace it later if volume grows.
4. **Payouts.** Approval is a manual click. Add a queue, payout ledger and reserve
   accounting before going live.

## Before launch (production hardening)

- Postgres instead of SQLite, Alembic migrations
- CSRF protection (Flask-WTF), rate limiting, 2FA for admin, audit log
- Terms of service, risk disclosure, simulated-account wording — client's legal work
- Email verification and password reset
- Backups and a read-only reporting replica for ops
