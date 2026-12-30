import html
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import yfinance as yf

WATCHLIST = [
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "INFY.NS", "ICICIBANK.NS",
    "LT.NS", "ITC.NS", "SBIN.NS", "BHARTIARTL.NS", "SUNPHARMA.NS",
]  # Add up to 30–100 NSE (.NS) or BSE (.BO) tickers


def compute_risk(ticker: str) -> dict:
    t = yf.Ticker(ticker)
    hist = t.history(period="1y", interval="1d", auto_adjust=True)
    if hist is None or hist.empty or len(hist) < 30:
        return {"ticker": ticker, "status": "no_data", "risk_score": None, "reasons": ["Missing price history"]}

    close = hist["Close"].dropna()
    high = hist["High"].reindex(close.index).ffill()
    low = hist["Low"].reindex(close.index).ffill()
    vol = hist["Volume"].reindex(close.index).fillna(0)

    last_close = float(close.iloc[-1])
    high_52w = float(close.max())
    drawdown_pct = ((high_52w - last_close) / high_52w) * 100.0 if high_52w > 0 else 0.0

    sma_200 = float(close.rolling(min(len(close), 200)).mean().iloc[-1])
    below_sma200_pct = ((sma_200 - last_close) / sma_200) * 100.0 if sma_200 > 0 else 0.0

    prev_close = close.shift(1)
    tr = pd.concat(
        [(high - low), (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    atr_pct = (float(tr.rolling(14).mean().iloc[-1]) / last_close) * 100.0 if last_close > 0 else 0.0

    avg_turnover_20d = float((close.tail(20) * vol.tail(20)).mean())

    days_to_earnings = None
    try:
        cal = t.calendar
        if isinstance(cal, dict) and "Earnings Date" in cal and cal["Earnings Date"]:
            dt = pd.to_datetime(cal["Earnings Date"][0]).tz_localize(None)
            days_to_earnings = (dt - pd.Timestamp.utcnow().tz_localize(None)).days
    except Exception:
        days_to_earnings = None

    score = 0.0
    reasons = []

    dd_pts = min(30.0, max(0.0, (drawdown_pct / 35.0) * 30.0))
    score += dd_pts
    if drawdown_pct >= 15.0:
        reasons.append(f"-{drawdown_pct:.1f}% from 52w high")

    if last_close < sma_200:
        sma_pts = min(25.0, max(5.0, (below_sma200_pct / 15.0) * 25.0))
        score += sma_pts
        reasons.append(f"{below_sma200_pct:.1f}% below 200d SMA")

    vol_pts = min(20.0, max(0.0, ((atr_pct - 1.5) / 3.5) * 20.0))
    score += vol_pts
    if atr_pct >= 3.0:
        reasons.append(f"elevated ATR {atr_pct:.1f}%")

    if avg_turnover_20d < 50_000_000:
        score += 15.0
        reasons.append("thin 20d turnover")

    if days_to_earnings is not None and 0 <= days_to_earnings <= 14:
        score += 10.0
        reasons.append(f"earnings in {days_to_earnings}d")

    risk_score = int(round(min(100.0, max(0.0, score))))
    label = "HIGH" if risk_score >= 65 else ("MED" if risk_score >= 35 else "LOW")

    return {
        "ticker": ticker,
        "status": "ok",
        "close": round(last_close, 2),
        "drawdown_52w_pct": round(drawdown_pct, 1),
        "atr_pct": round(atr_pct, 2),
        "days_to_earnings": days_to_earnings,
        "risk_score": risk_score,
        "risk_label": label,
        "reasons": reasons[:3] if reasons else ["no major flags"],
    }


def build_digest(tickers: list[str], out_dir: Path = Path("out")) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = [compute_risk(sym) for sym in tickers]
    rows.sort(key=lambda r: (-1 if r["risk_score"] is None else -r["risk_score"]))

    payload = {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "count": len(rows),
        "items": rows,
    }

    (out_dir / "digest.json").write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")

    trs = []
    for r in rows:
        score_txt = "N/A" if r["risk_score"] is None else f"{r['risk_score']} ({r['risk_label']})"
        reasons_txt = ", ".join(r["reasons"])
        trs.append(
            f"<tr><td>{html.escape(r['ticker'])}</td>"
            f"<td>{r.get('close', '-')}</td>"
            f"<td>{r.get('drawdown_52w_pct', '-')}</td>"
            f"<td>{score_txt}</td>"
            f"<td>{html.escape(reasons_txt)}</td></tr>"
        )

    html_doc = f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Weekly Risk Digest</title>
<style>
body{{font-family:system-ui,sans-serif;margin:16px;background:#111;color:#eee}}
table{{width:100%;border-collapse:collapse;font-size:14px}}
th,td{{padding:8px;border-bottom:1px solid #333;text-align:left}}
</style></head><body>
<h2>Weekly Negative-Impact Digest</h2>
<p>Updated: {html.escape(payload['generated_utc'])} | Tickers: {len(rows)}</p>
<table><thead><tr><th>Ticker</th><th>Close</th><th>52w DD%</th><th>Risk</th><th>Flags</th></tr></thead>
<tbody>{''.join(trs)}</tbody></table></body></html>"""

    (out_dir / "digest.html").write_text(html_doc, encoding="utf-8")


if __name__ == "__main__":
    build_digest(WATCHLIST)
