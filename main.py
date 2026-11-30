import os, sqlite3, math
from datetime import datetime, timezone
from typing import Optional
import yfinance as yf
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.getenv("DB_PATH", os.path.join(APP_DIR, "trading.db"))
INITIAL_CASH = float(os.getenv("INITIAL_CASH_MYR", "100"))
MAX_RISK = float(os.getenv("MAX_RISK_FRACTION", "0.01"))
MAX_DAILY_LOSS = float(os.getenv("MAX_DAILY_LOSS_MYR", "3"))
MAX_POSITIONS = int(os.getenv("MAX_OPEN_POSITIONS", "2"))

app = FastAPI(title="Classic Trading Gain AI", version="1.0.0")
app.mount("/static", StaticFiles(directory=os.path.join(APP_DIR, "static")), name="static")

ASSETS = [
    {"symbol":"AAPL","name":"Apple","type":"US Stock","ticker":"AAPL","currency":"USD"},
    {"symbol":"NVDA","name":"NVIDIA","type":"US Stock","ticker":"NVDA","currency":"USD"},
    {"symbol":"TSLA","name":"Tesla","type":"US Stock","ticker":"TSLA","currency":"USD"},
    {"symbol":"BTC-USD","name":"Bitcoin","type":"Crypto","ticker":"BTC-USD","currency":"USD"},
    {"symbol":"ETH-USD","name":"Ethereum","type":"Crypto","ticker":"ETH-USD","currency":"USD"},
    {"symbol":"EURUSD=X","name":"EUR / USD","type":"Forex","ticker":"EURUSD=X","currency":"USD"},
    {"symbol":"MYR=X","name":"USD / MYR","type":"Forex","ticker":"MYR=X","currency":"MYR"},
]
PRICE_CACHE = {}

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS account (
            id INTEGER PRIMARY KEY CHECK(id=1), cash REAL NOT NULL, initial_cash REAL NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, name TEXT NOT NULL,
            side TEXT NOT NULL, quantity REAL NOT NULL, entry_price REAL NOT NULL,
            exit_price REAL, stop_loss REAL, take_profit REAL, status TEXT NOT NULL,
            opened_at TEXT NOT NULL, closed_at TEXT, pnl_myr REAL DEFAULT 0
        )""")
        row = c.execute("SELECT id FROM account WHERE id=1").fetchone()
        if not row:
            c.execute("INSERT INTO account(id,cash,initial_cash) VALUES(1,?,?)", (INITIAL_CASH, INITIAL_CASH))

init_db()

def fetch_history(ticker):
    try:
        hist = yf.Ticker(ticker).history(period="3mo", interval="1d", auto_adjust=True)
        if hist is None or hist.empty:
            return None
        return hist.dropna(subset=["Close"])
    except Exception:
        return None

def usd_myr():
    h = fetch_history("MYR=X")
    if h is not None and len(h):
        return float(h["Close"].iloc[-1])
    return None

def quote(asset):
    h = fetch_history(asset["ticker"])
    if h is None or len(h) < 2:
        return {"symbol":asset["symbol"],"name":asset["name"],"type":asset["type"],
                "price":None,"currency":asset["currency"],"change_pct":None,
                "source":"Unavailable","status":"No quote"}
    close = h["Close"].astype(float)
    price = float(close.iloc[-1])
    change = (price / float(close.iloc[-2]) - 1) * 100
    return {"symbol":asset["symbol"],"name":asset["name"],"type":asset["type"],
            "price":price,"currency":asset["currency"],"change_pct":change,
            "source":"Yahoo Finance via yfinance","status":"Market data"}

def quote_myr(asset, q, fx):
    if q["price"] is None: return None
    if asset["currency"] == "MYR": return q["price"]
    if fx is None: return None
    return q["price"] * fx

def indicators(ticker):
    h = fetch_history(ticker)
    if h is None or len(h) < 30: return None
    c = h["Close"].astype(float)
    ema12 = c.ewm(span=12, adjust=False).mean()
    ema26 = c.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    signal = macd.ewm(span=9, adjust=False).mean()
    delta = c.diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = -delta.clip(upper=0).rolling(14).mean()
    rs = gain / loss.replace(0, float("nan"))
    rsi = 100 - (100 / (1 + rs))
    last_rsi = float(rsi.iloc[-1]) if not math.isnan(float(rsi.iloc[-1])) else 50.0
    trend = "Bullish" if float(ema12.iloc[-1]) > float(ema26.iloc[-1]) else "Bearish"
    m = "Bullish" if float(macd.iloc[-1]) > float(signal.iloc[-1]) else "Bearish"
    if last_rsi < 30 and trend == "Bullish" and m == "Bullish":
        signal_text, confidence = "BUY", 72
    elif last_rsi > 70 and trend == "Bearish" and m == "Bearish":
        signal_text, confidence = "SELL", 72
    else:
        signal_text, confidence = "HOLD", 55
    return {"rsi":round(last_rsi,1),"ema_trend":trend,"macd":m,
            "signal":signal_text,"confidence":confidence,
            "note":"Rule-based indicator snapshot, not a prediction."}

def account_state():
    with db() as c:
        acct = c.execute("SELECT * FROM account WHERE id=1").fetchone()
        open_rows = c.execute("SELECT * FROM trades WHERE status='OPEN'").fetchall()
        closed = c.execute("SELECT * FROM trades WHERE status='CLOSED'").fetchall()
    realized = sum(float(r["pnl_myr"] or 0) for r in closed)
    return acct, open_rows, closed, realized

@app.get("/", response_class=HTMLResponse)
def home():
    with open(os.path.join(APP_DIR,"static","index.html"), encoding="utf-8") as f:
        return f.read()

@app.get("/api/health")
def health():
    return {"ok":True,"app":"Classic Trading Gain AI","mode":"PAPER_TRADING","database":"SQLite"}

@app.get("/api/markets")
def markets():
    fx = usd_myr()
    result = []
    for a in ASSETS:
        q = quote(a)
        q["price_myr"] = quote_myr(a,q,fx)
        q["analysis"] = indicators(a["ticker"])
        result.append(q)
    return {"items":result,"usd_myr":fx,"updated_at":datetime.now(timezone.utc).isoformat()}

@app.get("/api/account")
def account():
    acct, opens, closed, realized = account_state()
    unrealized = 0.0
    fx = usd_myr()
    for r in opens:
        a = next((x for x in ASSETS if x["symbol"]==r["symbol"]),None)
        if not a: continue
        q = quote(a)
        px = quote_myr(a,q,fx)
        if px is not None:
            entry = float(r["entry_price"])
            qty = float(r["quantity"])
            unrealized += (px-entry)*qty if r["side"]=="BUY" else (entry-px)*qty
    return {"initial_cash_myr":acct["initial_cash"],"cash_myr":acct["cash"],
            "realized_pnl_myr":realized,"unrealized_pnl_myr":unrealized,
            "equity_myr":float(acct["cash"])+unrealized,
            "open_positions":len(opens),"closed_trades":len(closed),
            "max_risk_per_trade_myr":float(acct["initial_cash"])*MAX_RISK,
            "daily_loss_limit_myr":MAX_DAILY_LOSS}

class OpenTrade(BaseModel):
    symbol: str
    side: str = Field(pattern="^(BUY|SELL)$")
    risk_myr: float = Field(default=1.0, gt=0, le=1.0)
    stop_loss_pct: float = Field(default=2.0, gt=0, le=20)
    take_profit_pct: float = Field(default=4.0, gt=0, le=50)

@app.post("/api/trades")
def open_trade(req: OpenTrade):
    asset = next((a for a in ASSETS if a["symbol"]==req.symbol),None)
    if not asset: raise HTTPException(404,"Unsupported symbol")
    q = quote(asset); fx = usd_myr(); price = quote_myr(asset,q,fx)
    if price is None or price <= 0: raise HTTPException(503,"Market quote unavailable; no simulated trade opened.")
    acct, opens, closed, realized = account_state()
    if len(opens) >= MAX_POSITIONS: raise HTTPException(400,"Maximum open positions reached.")
    if req.risk_myr > float(acct["initial_cash"])*MAX_RISK + 1e-9:
        raise HTTPException(400,"Risk per trade exceeds 1% of initial paper capital.")
    today = datetime.now(timezone.utc).date().isoformat()
    daily_loss = 0.0
    for r in closed:
        if r["closed_at"] and r["closed_at"].startswith(today):
            daily_loss += min(0,float(r["pnl_myr"] or 0))
    if abs(daily_loss) >= MAX_DAILY_LOSS: raise HTTPException(400,"Daily loss limit reached.")
    stop_distance = price * req.stop_loss_pct/100
    qty = req.risk_myr / stop_distance
    notional = qty*price
    if notional > float(acct["cash"]): raise HTTPException(400,"Insufficient paper cash for position size.")
    if req.side=="BUY":
        sl = price*(1-req.stop_loss_pct/100); tp=price*(1+req.take_profit_pct/100)
    else:
        sl = price*(1+req.stop_loss_pct/100); tp=price*(1-req.take_profit_pct/100)
    with db() as c:
        c.execute("UPDATE account SET cash=cash-? WHERE id=1",(notional,))
        cur = c.execute("""INSERT INTO trades(symbol,name,side,quantity,entry_price,stop_loss,take_profit,status,opened_at)
            VALUES(?,?,?,?,?,?,?,?,?)""",(req.symbol,asset["name"],req.side,qty,price,sl,tp,"OPEN",datetime.now(timezone.utc).isoformat()))
        trade_id = cur.lastrowid
    return {"id":trade_id,"symbol":req.symbol,"side":req.side,"quantity":qty,
            "entry_price_myr":price,"notional_myr":notional,"stop_loss_myr":sl,
            "take_profit_myr":tp,"status":"OPEN","mode":"PAPER"}

@app.get("/api/trades")
def trades():
    with db() as c:
        rows = c.execute("SELECT * FROM trades ORDER BY id DESC LIMIT 100").fetchall()
    return {"items":[dict(r) for r in rows]}

@app.post("/api/trades/{trade_id}/close")
def close_trade(trade_id:int):
    with db() as c:
        r = c.execute("SELECT * FROM trades WHERE id=? AND status='OPEN'",(trade_id,)).fetchone()
        if not r: raise HTTPException(404,"Open trade not found")
        asset = next((a for a in ASSETS if a["symbol"]==r["symbol"]),None)
        q=quote(asset); fx=usd_myr(); px=quote_myr(asset,q,fx)
        if px is None: raise HTTPException(503,"Market quote unavailable; trade remains open.")
        qty=float(r["quantity"]); entry=float(r["entry_price"])
        pnl=(px-entry)*qty if r["side"]=="BUY" else (entry-px)*qty
        proceeds=qty*px
        c.execute("UPDATE account SET cash=cash+? WHERE id=1",(proceeds,))
        c.execute("UPDATE trades SET exit_price=?,status='CLOSED',closed_at=?,pnl_myr=? WHERE id=?",
                  (px,datetime.now(timezone.utc).isoformat(),pnl,trade_id))
    return {"id":trade_id,"exit_price_myr":px,"pnl_myr":pnl,"status":"CLOSED"}

@app.post("/api/account/reset")
def reset_account():
    with db() as c:
        c.execute("DELETE FROM trades")
        c.execute("UPDATE account SET cash=initial_cash WHERE id=1")
    return {"ok":True,"message":"Paper account reset."}
