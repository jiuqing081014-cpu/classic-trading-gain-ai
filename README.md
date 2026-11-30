# Classic Trading Gain AI

A multi-market **paper-trading only** dashboard for a RM100 simulated account.

## Features
- Market watchlist: US equities, crypto and forex pairs using Yahoo Finance data through `yfinance`.
- RSI(14), EMA(12/26), MACD(12/26/9) rule-based indicator snapshot.
- Simulated BUY/SELL orders priced from available quotes and converted to MYR.
- SQLite trade journal and account ledger.
- Guardrails: RM1 maximum risk per trade, RM3 daily realized-loss threshold, max 2 concurrent positions, no leverage.
- No brokerage integration and no real-money order execution.

## Run locally
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload
```
Open http://127.0.0.1:8000

## Deploy to Render
1. Create a GitHub repository and upload the contents of this folder to its root.
2. In Render choose **New + → Blueprint** and connect that repository.
3. Render reads `render.yaml`. Review the planned service, region and plan before applying.
4. The app starts in paper-only mode. Do not add brokerage credentials.

## Important operational notes
- Free Render web services may spin down when idle. Local SQLite files on ephemeral service filesystems can be lost on redeploy/restart. For durable trade history, attach a persistent disk or use a managed database (which may incur charges).
- Yahoo Finance data is unofficial, may be delayed, rate-limited, or unavailable. Missing quotes block order opening/closing; no fabricated prices are generated.
- The indicator output is educational and not investment advice or a promise of returns.
