import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
import requests

BASE_API = "https://www.nseindia.com/api"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json,text/plain,*/*",
    "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-actions",
}


def _fmt_nse_date(dt: datetime) -> str:
    return dt.strftime("%d-%m-%Y")


def _nse_get_json(session: requests.Session, path: str, params: dict, retries: int = 3) -> list[dict]:
    url = f"{BASE_API}/{path.lstrip('/')}"
    for attempt in range(retries):
        resp = session.get(url, params=params, timeout=20)
        if resp.status_code in (401, 403):
            session.get("https://www.nseindia.com/companies-listing/corporate-filings-actions", timeout=20)
            time.sleep(1.5 * (attempt + 1))
            continue
        if resp.status_code == 429:
            time.sleep(3.0 * (attempt + 1))
            continue
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, list) else []
    return []


def _extract_ratio(text: str) -> str | None:
    m = re.search(r"\b(\d+\s*:\s*\d+)\b", text)
    return m.group(1).replace(" ", "") if m else None


def fetch_watchlist_nse_overlay(symbols: list[str], lookback_days: int = 14, lookahead_days: int = 30) -> dict[str, dict]:
    now = datetime.now(timezone.utc)
    start_str = _fmt_nse_date(now - timedelta(days=lookback_days))
    end_str = _fmt_nse_date(now + timedelta(days=lookahead_days))

    wanted = {s.upper().removesuffix(".NS").removesuffix(".BO") for s in symbols}
    overlay: dict[str, dict] = {sym: {} for sym in wanted}

    session = requests.Session()
    session.headers.update(HEADERS)
    try:
        session.get("https://www.nseindia.com/companies-listing/corporate-filings-actions", timeout=20)
    except requests.RequestException:
        pass

    actions = _nse_get_json(
        session,
        "corporates-corporateActions",
        {"index": "equities", "from_date": start_str, "to_date": end_str},
    )
    time.sleep(1.0)
    meetings = _nse_get_json(
        session,
        "corporate-board-meetings",
        {"index": "equities", "from_date": start_str, "to_date": end_str},
    )

    for row in actions:
        sym = str(row.get("symbol", "")).upper().strip()
        if sym not in wanted:
            continue
        subj = str(row.get("subject") or row.get("purpose") or "")
        ex_date = str(row.get("exDate") or row.get("recDate") or "")[:11]
        subj_l = subj.lower()
        if "bonus" in subj_l:
            ratio = _extract_ratio(subj)
            overlay[sym]["ca"] = f"B:{ratio}@{ex_date}" if ratio else f"B@{ex_date}"
        elif "split" in subj_l or "sub-division" in subj_l or "sub division" in subj_l:
            ratio = _extract_ratio(subj)
            overlay[sym]["ca"] = f"S:{ratio}@{ex_date}" if ratio else f"S@{ex_date}"

    for row in meetings:
        sym = str(row.get("symbol", "")).upper().strip()
        if sym not in wanted:
            continue
        purpose = str(row.get("purpose") or row.get("desc") or "").strip()
        m_date = str(row.get("bm_date") or row.get("meetingDate") or row.get("date") or "")[:11]
        tag = "results" if "result" in purpose.lower() or "financial" in purpose.lower() else "bm"
        if "ev" not in overlay[sym]:
            overlay[sym]["ev"] = f"F:{tag}@{m_date}" if m_date else f"F:{tag}"

    return overlay


def merge_overlay_into_digest(digest_path: Path, compact_nulls: bool = True) -> None:
    digest = json.loads(digest_path.read_text(encoding="utf-8"))
    items = digest.get("items", [])
    tickers = [it["ticker"] for it in items if "ticker" in it]

    overlay = fetch_watchlist_nse_overlay(tickers)
    digest["legend"] = {
        "E": "earnings_days",
        "F": "filing_or_board_meeting",
        "B": "bonus",
        "S": "split",
    }

    for it in items:
        sym = str(it.get("ticker", "")).upper().removesuffix(".NS").removesuffix(".BO")
        ext = overlay.get(sym, {})
        if ext.get("ev"):
            it["ev"] = ext["ev"]
        elif compact_nulls:
            it.pop("ev", None)
        else:
            it.setdefault("ev", None)

        if ext.get("ca"):
            it["ca"] = ext["ca"]
        elif compact_nulls:
            it.pop("ca", None)
        else:
            it.setdefault("ca", None)

    digest_path.write_text(json.dumps(digest, separators=(",", ":")), encoding="utf-8")
