import copy
from datetime import date, datetime
import json
import math
import re
import threading
import time
import urllib.error
import urllib.request

import pandas as pd
import streamlit as st

from config.settings import ASSET_METADATA, TZ_TR

TEFAS_PERIOD_HISTORY_URL = "https://www.tefas.gov.tr/api/funds/fonFiyatBilgiGetir"
TEFAS_FUND_INFO_URL = "https://www.tefas.gov.tr/api/funds/fonBilgiGetir"

_TEFAS_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "Origin": "https://www.tefas.gov.tr",
    "Referer": "https://www.tefas.gov.tr/tr/fon-karsilastirma",
    "User-Agent": "Mozilla/5.0",
}

_TEFAS_LOCK = threading.Lock()
MAX_TEFAS_CACHE_ENTRIES = 200
_LAST_GOOD_TEFAS_HIST: dict[str, pd.Series] = {}
_LAST_GOOD_TEFAS_INFO: dict[str, dict] = {}


def _get_last_good_hist(key: str) -> pd.Series | None:
    with _TEFAS_LOCK:
        val = _LAST_GOOD_TEFAS_HIST.get(key)
        return val.copy() if val is not None else None


def _set_last_good_hist(key: str, series: pd.Series) -> None:
    with _TEFAS_LOCK:
        if key in _LAST_GOOD_TEFAS_HIST:
            _LAST_GOOD_TEFAS_HIST.pop(key, None)
        elif len(_LAST_GOOD_TEFAS_HIST) >= MAX_TEFAS_CACHE_ENTRIES:
            _LAST_GOOD_TEFAS_HIST.pop(next(iter(_LAST_GOOD_TEFAS_HIST)), None)
        _LAST_GOOD_TEFAS_HIST[key] = series.copy()


def _get_last_good_info(key: str) -> dict | None:
    with _TEFAS_LOCK:
        val = _LAST_GOOD_TEFAS_INFO.get(key)
        return copy.deepcopy(val) if val is not None else None


def _set_last_good_info(key: str, info: dict) -> None:
    with _TEFAS_LOCK:
        if key in _LAST_GOOD_TEFAS_INFO:
            _LAST_GOOD_TEFAS_INFO.pop(key, None)
        elif len(_LAST_GOOD_TEFAS_INFO) >= MAX_TEFAS_CACHE_ENTRIES:
            _LAST_GOOD_TEFAS_INFO.pop(next(iter(_LAST_GOOD_TEFAS_INFO)), None)
        _LAST_GOOD_TEFAS_INFO[key] = copy.deepcopy(info)


def _parse_tefas_num(val, *, allow_thousands_dot: bool = True) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return f if math.isfinite(f) else None
    s = str(val).strip()
    if not s or s == "-":
        return None
    # Strip currency symbols, unit tokens, and whitespace/NBSP
    s = re.sub(r"[\s\u00a0]+", "", s)
    s = re.sub(r"(?:TRY|TL|[₺$%€£])", "", s, flags=re.IGNORECASE)
    if not s or s == "-":
        return None
    if "," in s and "." not in s:
        s = s.replace(",", ".")
    elif "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "." in s and "," not in s:
        # Handle Turkish thousands grouping like "1.234" or "1.234.567"
        thousands_pat = (
            r"[+-]?[1-9]\d{0,2}(?:\.\d{3})+"
            if allow_thousands_dot
            else r"[+-]?[1-9]\d{0,2}(?:\.\d{3}){2,}"
        )
        if re.fullmatch(thousands_pat, s):
            s = s.replace(".", "")
    try:
        f = float(s)
        return f if math.isfinite(f) else None
    except ValueError:
        return None


def is_tefas_code_format(ticker: str) -> bool:
    """Return True if ticker matches the 3-character ASCII TEFAS fund code syntax."""
    tkr = str(ticker or "").strip().upper()
    if not tkr or tkr == "USD_NEMA":
        return False
    if any(ch in tkr for ch in (".", "=", "^", "-", "/")):
        return False
    return len(tkr) == 3 and tkr.isalnum() and tkr.isascii()


def is_tefas_ticker(ticker: str, meta: dict | None = None) -> bool:
    """Return True only when ticker has 3-char TEFAS syntax AND is explicitly classified as a TEFAS Fund."""
    tkr = str(ticker or "").strip().upper()
    if not is_tefas_code_format(tkr):
        return False
    if meta is not None:
        return str(meta.get("asset_class", "")) == "TEFAS Fund"
    base_meta = ASSET_METADATA.get(tkr)
    if base_meta is not None:
        return str(base_meta.get("asset_class", "")) == "TEFAS Fund"
    return False


def select_tefas_period_months(start_date) -> str:
    """Choose the smallest valid TEFAS period lookback enum covering start_date."""
    try:
        start_ts = pd.Timestamp(start_date).tz_localize(None).normalize()
        today_ts = pd.Timestamp(datetime.now(TZ_TR).date())
        days = max(1, (today_ts - start_ts).days + 7)
    except Exception:
        return "12"

    if days <= 30:
        return "1"
    if days <= 90:
        return "3"
    if days <= 180:
        return "6"
    if days <= 365:
        return "12"
    if days <= 1095:
        return "36"
    return "60"


def _post_tefas_json(
    url: str,
    payload: dict,
    timeout: float = 8.0,
    max_retries: int = 2,
) -> list[dict]:
    """Send pure-HTTP JSON POST to TEFAS API with rate-limit retry and safe error normalization."""
    body = json.dumps(payload).encode("utf-8")
    backoffs = (1.0, 2.0)

    for attempt in range(max_retries + 1):
        req = urllib.request.Request(
            url, data=body, headers=dict(_TEFAS_HEADERS), method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                ctype = str(resp.headers.get("Content-Type", "") or "").lower()
                raw_txt = resp.read().decode("utf-8", errors="replace").strip()

            if not raw_txt or raw_txt.startswith("<") or "text/html" in ctype:
                return []

            data = json.loads(raw_txt)
            if not isinstance(data, dict):
                return []

            err_code = str(data.get("errorCode") or "").strip().upper()
            err_msg = str(data.get("errorMessage") or "").strip()

            if err_code == "ERR-224":
                if attempt < max_retries:
                    time.sleep(backoffs[min(attempt, len(backoffs) - 1)])
                    continue
                return []

            if "index 0 out of bounds" in err_msg.lower():
                return []

            if err_code or err_msg:
                return []

            rows = data.get("resultList")
            return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []

        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < max_retries:
                time.sleep(backoffs[min(attempt, len(backoffs) - 1)])
                continue
            return []
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError):
            if attempt < max_retries:
                time.sleep(0.5)
                continue
            return []

    return []


def _parse_tefas_date(raw_dt) -> pd.Timestamp | None:
    """Parse TEFAS API dates (/Date(ms)/, numeric epochs, DD.MM.YYYY, DD/MM/YYYY, ISO) in Europe/Istanbul."""
    if raw_dt is None or isinstance(raw_dt, bool):
        return None
    ts = None
    if isinstance(raw_dt, (int, float)):
        if not math.isfinite(float(raw_dt)):
            return None
        unit = "ms" if abs(float(raw_dt)) >= 1e11 else "s"
        ts = pd.to_datetime(float(raw_dt), unit=unit, utc=True, errors="coerce")
    else:
        s = str(raw_dt).strip()
        if not s:
            return None
        m_ms = re.match(r"^/Date\((-?\d+)(?:[+-]\d{4})?\)/$", s)
        if m_ms:
            ts = pd.to_datetime(int(m_ms.group(1)), unit="ms", utc=True, errors="coerce")
        elif re.match(r"^-?\d+$", s):
            num_v = int(s)
            unit = "ms" if abs(num_v) >= 1e11 else "s"
            ts = pd.to_datetime(num_v, unit=unit, utc=True, errors="coerce")
        elif re.match(r"^\d{4}-\d{2}-\d{2}", s):
            ts = pd.to_datetime(s, errors="coerce")
        else:
            ts = pd.to_datetime(s, dayfirst=True, errors="coerce")
    if ts is None or pd.isna(ts):
        return None
    ts = pd.Timestamp(ts)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("Europe/Istanbul").tz_localize(None)
    return ts.normalize()


@st.cache_data(ttl=1800, max_entries=128, show_spinner=False)
def fetch_tefas_history(
    fund_code: str, period_months: str = "12", cache_nonce: int = 0
) -> pd.Series:
    """Fetch historical daily TRY NAV series for a TEFAS fund via TEFAS JSON API."""
    _ = cache_nonce
    code = str(fund_code or "").strip().upper()
    if not code:
        return pd.Series(dtype=float)

    valid_periods = ("1", "3", "6", "12", "36", "60")
    p_str = str(period_months) if str(period_months) in valid_periods else "12"
    cache_key = f"{code}:{p_str}"

    rows = _post_tefas_json(
        TEFAS_PERIOD_HISTORY_URL,
        {"fonKodu": code, "dil": "TR", "periyod": p_str},
    )

    points: dict[pd.Timestamp, float] = {}
    for row in rows:
        raw_dt = row.get("tarih")
        raw_px = row.get("fiyat")
        px = _parse_tefas_num(raw_px, allow_thousands_dot=False)
        if not raw_dt or px is None or px <= 0:
            continue
        norm_ts = _parse_tefas_date(raw_dt)
        if norm_ts is None:
            continue
        points[norm_ts] = float(px)

    if points:
        s = pd.Series(points, dtype=float).sort_index()
        s = s[~s.index.duplicated(keep="last")]
        _set_last_good_hist(cache_key, s)
        return s

    cached = _get_last_good_hist(cache_key)
    if cached is not None:
        return cached
    return pd.Series(dtype=float)


@st.cache_data(ttl=3600, max_entries=128, show_spinner=False)
def fetch_tefas_fund_info(fund_code: str, cache_nonce: int = 0) -> dict | None:
    """Fetch summary metadata & latest NAV for a TEFAS fund via fonBilgiGetir."""
    _ = cache_nonce
    code = str(fund_code or "").strip().upper()
    if not code:
        return None

    rows = _post_tefas_json(
        TEFAS_FUND_INFO_URL,
        {"fonKodu": code, "dil": "TR"},
    )
    if rows:
        row = rows[0]
        last_price = _parse_tefas_num(row.get("sonFiyat"), allow_thousands_dot=False)
        daily_ret = _parse_tefas_num(row.get("gunlukGetiri"), allow_thousands_dot=False)
        info = {
            "code": str(row.get("fonKodu") or code).strip().upper(),
            "name": str(row.get("fonUnvan") or code).strip(),
            "last_price": last_price,
            "daily_return_pct": daily_ret,
            "category": row.get("fonKategori"),
            "total_value": _parse_tefas_num(row.get("portBuyukluk")),
            "investor_count": _parse_tefas_num(row.get("yatirimciSayi")),
            "market_share": _parse_tefas_num(row.get("pazarPayi"), allow_thousands_dot=False),
        }
        if last_price is not None and last_price > 0:
            _set_last_good_info(code, info)
            return info
        cached_info = _get_last_good_info(code)
        return cached_info if cached_info is not None else info

    return _get_last_good_info(code)


@st.cache_data(ttl=1800, max_entries=128, show_spinner=False)
def fetch_tefas_snapshot(fund_code: str, cache_nonce: int = 0) -> dict | None:
    """Return latest NAV, prev close, 52W low/high, and 30D sparkline for a TEFAS fund."""
    code = str(fund_code or "").strip().upper()
    if not code:
        return None

    hist = fetch_tefas_history(code, period_months="12", cache_nonce=cache_nonce)
    if hist is not None and not hist.empty:
        last_price = float(hist.iloc[-1])
        prev_close = float(hist.iloc[-2]) if len(hist) > 1 else last_price
        return {
            "last_price": last_price,
            "prev_close": prev_close,
            "low_52w": float(hist.min()),
            "high_52w": float(hist.max()),
            "sparkline_30d": [float(v) for v in hist.tail(30).tolist()],
            "as_of_date": hist.index[-1].strftime("%Y-%m-%d"),
            "source": "TEFAS_AUTO",
        }

    info = fetch_tefas_fund_info(code, cache_nonce=cache_nonce)
    if info and info.get("last_price") and float(info["last_price"]) > 0:
        last_price = float(info["last_price"])
        ret_pct = info.get("daily_return_pct")
        if ret_pct is not None and (1.0 + float(ret_pct) / 100.0) > 1e-6:
            prev_close = last_price / (1.0 + float(ret_pct) / 100.0)
        else:
            prev_close = last_price
        return {
            "last_price": last_price,
            "prev_close": float(prev_close),
            "low_52w": None,
            "high_52w": None,
            "sparkline_30d": [],
            "as_of_date": datetime.now(TZ_TR).strftime("%Y-%m-%d"),
            "source": "TEFAS_AUTO",
        }

    return None


def clear_tefas_caches() -> None:
    """Clear Streamlit caches for TEFAS endpoints."""
    fetch_tefas_history.clear()
    fetch_tefas_fund_info.clear()
    fetch_tefas_snapshot.clear()
