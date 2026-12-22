# QUANTUM AI

QUANTUM AI is a mobile-first trading workspace with Forex and crypto market charts, technical analysis, signal history, customer accounts, subscriptions, Telegram access, and supported broker tools.

## Current product scope

- **IC Markets through cTrader:** secure account authorization, account discovery and sync, market data, demo manual order controls, risk settings, and the cTrader auto-strategy controls already present in the app. Live actions remain behind their existing server-side and customer-consent gates.
- **Pocket Option:** Forex CALL / PUT / WAIT signal interface. Pocket Option account authorization and order execution are not connected. Signal candles are sourced from a connected IC Markets cTrader demo account and are spot-FX references, not Pocket Option OTC prices.
- **Forex:** IC Markets cTrader demo candles for connected customers, ten chart symbols, eight selected binary-analysis pairs, and signal/backtest endpoints. No Yahoo Finance chart API or OTCharts API key is used. If cTrader is not connected, Forex candles and signals are unavailable rather than silently substituting another market.
- **Crypto:** a separate market-analysis panel with a selectable ten-coin watchlist, independent candlestick chart, timeframes, signals and backtesting. Public market data is read-only and comes from CoinGecko; QUANTUM AI does not require a crypto exchange account or send crypto orders.
- **Customer accounts, membership, payment validation, referral tracking, Telegram Mini App access, and responsive advertising placement.**

The approved app appearance and bottom navigation are preserved. The supported platform directory contains only IC Markets/cTrader and Pocket Option.

## Market data API

- `GET /health` — service health and supported execution state.
- `GET /api/market-universe` — Forex, binary-analysis and crypto watchlists.
- `GET /api/market-data/forex/markets` — Forex watchlist; prices require a connected cTrader demo account.
- `GET /api/market-data/forex/candles/{symbol}?granularity=900&count=100` — authenticated IC Markets cTrader demo OHLC candles.
- `GET /api/markets` — public crypto market overview.
- `GET /api/candles/{symbol}?interval=1h&limit=100` — crypto OHLC candles; supported intervals are 1h, 4h and 1d.
- `GET /api/signals/forex/{symbol}?timeframe=15m` — Forex signal analysis.
- `GET /api/signals/crypto/{symbol}?timeframe=1h` — crypto signal analysis.
- `GET /api/backtest/crypto/{symbol}?timeframe=1h` — historical crypto signal-direction test.
- `GET /api/brokers` — supported integration capability list.

Crypto symbols include BTCUSDT, ETHUSDT, BNBUSDT, XRPUSDT, SOLUSDT, TRXUSDT, DOGEUSDT, ADAUSDT, BCHUSDT and LINKUSDT. USDT is a display quote unit, not an exchange connection.

## QUANTUM CORE assistant

The dedicated AI assistant explains the app's verified features and service configuration. It supports Groq, Gemini, or OpenAI through a server-side API key. See [AI assistant setup](docs/AI_ASSISTANT_SETUP.md). Chat requires a signed-in customer session; the assistant does not place trades or access private broker records.

For ownership transfer and commercial release requirements, see [Buyer handover](docs/BUYER_HANDOVER.md).\n\n## Telegram commands

- `/start` — open the QUANTUM AI workspace.
- `/help` — list available commands.
- `/status` — app status.
- `/forex` — Forex watchlist.
- `/markets` — public crypto market overview.
- `/price BTCUSDT` — crypto quote.
- `/signal EURUSD 15m forex` or `/signal BTCUSDT 1h crypto` — signal analysis.
- `/backtest EURUSD 15m forex` or `/backtest BTCUSDT 1h crypto` — historical directional test.

Telegram is informational and does not place orders.

## Run locally

Python 3.10+ is recommended.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000`.

## Render deployment

A Render Blueprint and production Dockerfile are included. Configure secrets only in Render's private environment settings. Keep customer registration closed until persistence, backups, authentication, monitoring, and payment callbacks have been verified.

Required environment values depend on enabled features. Never commit bot tokens, database credentials, cTrader credentials, or customer data.

## Safety

Market analysis is informational and does not guarantee profitable results. Public market prices are not necessarily executable broker prices. The app keeps its existing cTrader safety checks and authorization gates; do not enable live execution until account-specific demo testing and operational review are complete. Pocket Option is signals-only. Crypto market charts and signals are read-only and do not place crypto orders.
