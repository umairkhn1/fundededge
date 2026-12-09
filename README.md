# FundedEdge — prop firm platform

A working evaluation platform in the FTMO model: traders buy an evaluation, the rule
engine tracks their progress against the profit target and drawdown limits, admins
verify identity and release payouts.

## Interface

The product UI is a dark, single-accent system (`public/static/css/style.css`):

- **Brand blue** `#0781FE` for every primary action, `#025EE4` pressed, `#3DAAFE` for
  highlight text. Green `#00C951` and red `#FB2C36` appear only on profit and loss.
- **Type:** Poppins, 300–700, self-hosted through Google Fonts.
- **Surfaces:** `#09090B` page, `#101014` cards, hairline borders at 8–24% white.
- **Buttons:** 44px tall, 8px radius, inset top highlight, 200ms colour transition.
- **Layout:** marketing pages run on a 1280px grid with a 44px announcement bar and a
  68px sticky nav; the client area runs on a 262px sidebar plus a sticky top bar.

The client area (`/dashboard`) is the FTMO Client Area model: account switcher, four
KPI tiles, equity curve, three objective meters, a playbook row of picture cards, the
trade form, payout state and the closed-position table. The playbook row uses images
from `public/static/img/` rather than video embeds, so it renders instantly and stays
portable.

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python seed.py          # creates the DB with the plan set, first users and trades
python app.py           # http://127.0.0.1:5000
```

Seeded logins:

| Role | Email | Password |
| --- | --- | --- |
| Admin / ops | admin@fundededge.com | admin1234 |
| Trader | trader@fundededge.com | trader1234 |

Tests: `python -m pytest -q`

## Deploy on Vercel

Vercel detects the Flask app at `app.py` natively, so every path is routed to it
with no rewrite rules. Assets live in `public/static/`, which Vercel serves from the
CDN and Flask serves locally from the same folder.

1. vercel.com, Add New, Project, import `umairkhn1/fundededge`.
2. Framework preset: **Flask** (or leave it on auto-detect).
3. Environment variable: `SECRET_KEY` = any long random string.
4. Deploy.

Do not add a catch-all rewrite to `api/index`: it replaces the request path, so Flask
receives `/api/index` and answers 404 on every page.

### Attach a database before the site is shown to anyone

Vercel's filesystem is read-only apart from `/tmp`, so the SQLite file lives there.
`/tmp` is wiped whenever the function goes cold, which is exactly what happens
overnight: accounts, orders and deposits created in the evening are gone in the
morning and the trader sees "invalid email or password" on a login that worked.

Two minutes to fix, free tier is enough. Either route works:

**From the Vercel dashboard.** Project, Storage, Create Database, Postgres (Neon),
region close to the users, Connect to Project, then Redeploy. Vercel writes
`DATABASE_URL` into the project itself, so there is nothing to copy.

**From a provider.** neon.com or supabase.com, create a project, copy the connection
string, then Project, Settings, Environment Variables, add `DATABASE_URL`
(`postgresql://user:pass@host/db?sslmode=require`), Redeploy.

Check it took: `GET /healthz` returns `{"storage": "postgresql", "persistent": true,
"users": n}`. While it still says `sqlite`, every cold start wipes the data.

`psycopg2-binary` is in `requirements.txt` and `normalize_db_uri()` rewrites
`postgres://` and `postgresql://` to `postgresql+psycopg2://`, because SQLAlchemy 2.1
otherwise reaches for the psycopg 3 driver, which is not installed. Tables and the
starting data are created on first boot. Uploaded KYC documents still land in `/tmp`:
move them to S3 or R2 before real volume.

## What is built

- Marketing site: hero (three.js wireframe), trust strip, numbers band, three steps,
  four rule guarantees, client-area preview with a live screenshot, pricing pulled from
  the DB, objectives table, "after you pay" flow, FAQ, closing call to action
- Header: 44px announcement bar scrolls away, 68px nav pins to the top on every page;
  on mobile the bar is a single 58px row
- Signup, login, session auth (hashed passwords), split auth layout
- Checkout + account provisioning
- Trader client area: account switcher, balance, P&L, equity curve, target / daily loss
  / max loss meters, trading-day counter, breach banner, live terminal, playbook cards,
  trade log, payout request
- Live terminal: candles for BTC, ETH, SOL, XRP and BNB, market orders, open positions
  with running P&L, one-click close (see Terminal below)
- Admin operations: account list with live state, identity toggle, reset, payout
  approve/reject, deposit matching
- Rule engine in `engine.py`: pure functions, unit tests, no Flask dependency
- JSON endpoint `/api/accounts/<id>/state` for a future platform feed

## Terminal

`/dashboard#terminal` is a live trading surface. Candles come from Binance's public
market endpoints (no key, no account) and render through TradingView Lightweight
Charts, vendored at `public/static/vendor/lightweight-charts.js` so nothing depends on
a CDN at runtime.

- **Prices.** The browser opens a WebSocket to `stream.binance.com`, falls back to
  `data-stream.binance.vision`, then to an 8s REST poll. The header shows the live
  price and the change across the loaded window.
- **Fills.** Order size is notional USD. On submit the server calls `market_price()`
  (Binance, then Coinbase as a fallback for regions where Binance answers 451) and
  books the fill at that price, so a tampered form cannot invent an entry.
- **Close.** Closing writes a `Trade` row and flips the `Position` to closed, so the
  rule engine, equity curve and trade history keep reading one table. P&L is
  `position_pnl()` in `engine.py`, unit tested.
- **Open positions** re-price in the browser on every tick, with a close button each.
- A failed account keeps the chart but loses the order form.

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

1. Trader picks a plan. Checkout offers one rail: **USDT (TRC20)**. The other rails
   (BEP20, ERC20, BTC, ETH) are kept in `LEGACY_ASSETS` so older orders still render
   their address and network, but they are not offered to new buyers.
2. `/checkout/<plan>/order` creates an `Order` with the plan price, a unique reference
   (`FE-XXXXXX`), the receiving address and a 60 minute expiry.
3. Trader sends the crypto, optionally pastes the tx hash on the order page.
4. Ops opens `/admin`, matches the deposit against the reference and amount, and clicks
   **Confirm**. Only then is the account provisioned. `Cancel` voids the order.

Set the receiving wallet in the environment, never in code:

```bash
export USDT_TRC20_ADDRESS=...   # the only rail offered at checkout
```

Legacy rails still read `USDT_BEP20_ADDRESS`, `USDT_ERC20_ADDRESS`, `BTC_ADDRESS` and
`ETH_ADDRESS` if an old order needs its address rendered.

A Trust Wallet BEP20 address is the same EVM address as its Ethereum one, so a
wrong-network send between BEP20 and ERC20 is still visible and recoverable in the
wallet. TRC20 is a different chain entirely: USDT sent there by mistake is gone.

### Demo the deposit flow without crypto

In `/admin`, a pending order has a **Simulate** button. It marks the order as
`detected` with a fake txid, exactly as the chain detector would, so you can walk
the client from "customer pays" to "account provisioned" in a minute. Confirm then
provisions the account. Admin only; traders get a 403.

### Testing on the TRON testnet (optional)

Set `TRON_NETWORK=nile` and deposit detection moves to the testnet:
`nile.trongrid.io` instead of `api.trongrid.io`, and the test USDT contract
`TXYZopYRdj2D9XRtbG411XZZ3kM5VkAeBf` (verified TetherToken, 6 decimals). Order pages
show a TESTNET badge so nobody confuses it with real money.

To use it you need a wallet that can switch networks (TronLink, not Trust Wallet),
set to Nile, funded from the Nile faucet. Put that address in `USDT_TRC20_ADDRESS`.
Test tokens have no value and can never reach a mainnet address.

### Sending help on the deposit page

The order page carries a four-step guide plus links to verified tutorials (Trust
Wallet, Binance, and an Urdu/Hindi walkthrough). Swap them without a code change:

```bash
export TRUST_WALLET_VIDEO_URL=...
export BINANCE_VIDEO_URL=...
export URDU_VIDEO_URL=...
```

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
2. **Payments.** Crypto with manual confirmation. To automate, point a provider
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
