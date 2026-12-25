from concurrent.futures import ThreadPoolExecutor
import copy
import math
import threading
import _strptime  # noqa: F401
import zoneinfo  # noqa: F401
import numpy as np
import pandas as pd
import streamlit as st
import yfinance as yf
try:
    import yfinance.scrapers.quote  # noqa: F401
except Exception:
    pass
try:
    import pyarrow.pandas_compat  # noqa: F401
except Exception:
    pass

from datetime import date
from config.settings import (
    ASSET_CLASSES,
    ASSET_NAMES,
    DEFAULT_USD_TRY_FALLBACK,
    NON_YF_TICKERS,
    TROY_OUNCE_TO_GRAM,
)
from core.accounting import (
    MONEY_ZERO_EPS,
    QTY_ZERO_EPS,
    clean_zero,
    run_try_accounting_engine,
)
from core.indicators import compute_rsi
from core.market_hours import get_exchange_today, get_market_statuses, is_market_active_for_ticker
from data.store import resolve_ticker_meta
from services.tefas import (
    clear_tefas_caches,
    fetch_tefas_fund_info,
    fetch_tefas_history,
    fetch_tefas_snapshot,
    is_tefas_code_format,
    is_tefas_ticker,
    select_tefas_period_months,
)

# In-process resilience cache so transient Yahoo timeouts do not wipe active quotes
_CACHE_LOCK = threading.Lock()
MAX_LAST_GOOD_ENTRIES = 500
_LAST_GOOD_PULSE: dict[str, dict] = {}
_LAST_GOOD_SNAP: dict[str, dict] = {}
_LAST_GOOD_WATCHLIST: dict[str, dict] = {}


def _valid_positive_num(val) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if not isinstance(val, (int, float, np.number)):
        return None
    fval = float(val)
    return fval if (math.isfinite(fval) and fval > 0) else None


def _get_last_good(bucket: dict[str, dict], key: str) -> dict | None:
    with _CACHE_LOCK:
        val = bucket.get(key)
        return copy.deepcopy(val) if val is not None else None


def _set_last_good(bucket: dict[str, dict], key: str, value: dict) -> None:
    with _CACHE_LOCK:
        if key in bucket:
            bucket.pop(key, None)
        elif len(bucket) >= MAX_LAST_GOOD_ENTRIES:
            bucket.pop(next(iter(bucket)), None)
        bucket[key] = copy.deepcopy(value)


def _extract_symbol_df(
    batch_df: pd.DataFrame,
    symbol: str,
    requested_symbols: list[str] | tuple[str, ...] | set[str] | None = None,
) -> pd.DataFrame:
    """Safely extract a single ticker DataFrame from yf.download output."""
    if batch_df is None or batch_df.empty:
        return pd.DataFrame()
    if isinstance(batch_df.columns, pd.MultiIndex):
        lvl0 = batch_df.columns.get_level_values(0)
        if symbol in lvl0:
            return batch_df[symbol].copy()
        lvl_last = batch_df.columns.get_level_values(-1)
        if symbol in lvl_last:
            return batch_df.xs(symbol, axis=1, level=-1).copy()
        return pd.DataFrame()
    sym_norm = str(symbol or "").strip().upper()
    if requested_symbols is not None:
        req = list(dict.fromkeys(str(s).strip().upper() for s in requested_symbols if str(s).strip()))
        if len(req) == 1 and req[0] == sym_norm:
            return batch_df.copy()
        return pd.DataFrame()
    attr_sym = batch_df.attrs.get("symbol")
    if attr_sym is not None and str(attr_sym).strip().upper() != sym_norm:
        return pd.DataFrame()
    return batch_df.copy()


def _fetch_single_history_fallback(symbol: str, period: str = "1y") -> pd.DataFrame:
    """Sequential fallback if batch yf.download missed a symbol."""
    for p in (period, "1mo"):
        try:
            hist = yf.Ticker(symbol).history(period=p)
            if hist is not None and not hist.empty and "Close" in hist.columns:
                if not hist["Close"].dropna().empty:
                    return hist
        except Exception:
            continue
    return pd.DataFrame()


def _manual_price_value(manual_prices_map: dict, ticker: str) -> float:
    if not isinstance(manual_prices_map, dict):
        return 0.0
    entry = manual_prices_map.get(ticker)
    if not isinstance(entry, dict):
        return 0.0
    try:
        val = float(entry.get("price", entry.get("Price", 0.0)) or 0.0)
        return val if np.isfinite(val) and val > 0 else 0.0
    except (TypeError, ValueError):
        return 0.0


def _resolve_manual_price_currency(manual_entry, native_ccy: str) -> str:
    fallback = str(native_ccy or "USD").strip().upper() or "USD"
    if not isinstance(manual_entry, dict):
        return fallback
    raw = manual_entry.get("currency")
    if raw is None or not str(raw).strip():
        raw = manual_entry.get("Currency")
    resolved = str(raw or "").strip().upper()
    return resolved if resolved in ("USD", "TRY") else fallback


def _pulse_from_df(
    symbol: str, hist: pd.DataFrame, divisor: float = 1.0, fallback_price: float = 0.0
) -> dict:
    """Compute price, prev_close, and daily % change from an OHLCV DataFrame."""
    price = None
    prev_close = None
    if hist is not None and not hist.empty and "Close" in hist.columns:
        closes = hist["Close"].dropna()
        if not closes.empty:
            price = float(closes.iloc[-1])
            prev_close = float(closes.iloc[-2]) if len(closes) > 1 else price

    if price is None or pd.isna(price) or price <= 0:
        cached = _get_last_good(_LAST_GOOD_PULSE, symbol)
        if cached is not None:
            cached["is_fallback"] = False
            cached.setdefault("prev_close", cached.get("price", float(fallback_price)))
            return cached
        return {
            "price": float(fallback_price),
            "prev_close": float(fallback_price),
            "change_pct": 0.0,
            "is_fallback": True,
        }

    price = price / divisor
    if prev_close is not None and not pd.isna(prev_close) and prev_close > 0:
        prev_close = prev_close / divisor
        change_pct = ((price - prev_close) / prev_close) * 100.0
    else:
        prev_close = price
        change_pct = 0.0

    quote = {
        "price": float(price),
        "prev_close": float(prev_close),
        "change_pct": float(change_pct),
        "is_fallback": False,
    }
    _set_last_good(_LAST_GOOD_PULSE, symbol, quote)
    return quote


def _snap_from_df(
    ticker: str,
    hist: pd.DataFrame,
    fast_price: float | None = None,
    fetch_fast_info: bool = False,
    fast_prev_close: float | None = None,
    exchange_today: date | None = None,
) -> dict:
    """Build 1Y snapshot (price, prev_close, 52W range, 30D sparkline) for an open ticker."""
    price_data = None
    prev_close = None
    low_52w = None
    high_52w = None
    sparkline_30d: list[float] = []
    last_bar_date: date | None = None

    if hist is not None and not hist.empty and "Close" in hist.columns:
        clean_closes = hist["Close"].dropna()
        if not clean_closes.empty:
            price_data = float(clean_closes.iloc[-1])
            prev_close = (
                float(clean_closes.iloc[-2])
                if len(clean_closes) > 1
                else price_data
            )
            sparkline_30d = [float(v) for v in clean_closes.tail(30).tolist()]
            try:
                last_idx = clean_closes.index[-1]
                if hasattr(last_idx, "date"):
                    last_bar_date = pd.Timestamp(last_idx).date()
            except Exception:
                last_bar_date = None

            if "Low" in hist.columns and not hist["Low"].dropna().empty:
                low_52w = float(hist["Low"].dropna().min())
            else:
                low_52w = float(clean_closes.min())

            if "High" in hist.columns and not hist["High"].dropna().empty:
                high_52w = float(hist["High"].dropna().max())
            else:
                high_52w = float(clean_closes.max())

    # Optional fast_info refinement only when explicitly supplied or active-session requested
    if price_data is not None:
        if fast_price is None and fetch_fast_info:
            try:
                fi = yf.Ticker(ticker).fast_info
                fast_price = _valid_positive_num(getattr(fi, "last_price", None))
                if fast_prev_close is None:
                    fast_prev_close = _valid_positive_num(
                        getattr(fi, "previous_close", None)
                    )
                    if fast_prev_close is None:
                        fast_prev_close = _valid_positive_num(
                            getattr(fi, "regular_market_previous_close", None)
                        )
            except Exception:
                fast_price = None

        fp_val = _valid_positive_num(fast_price)
        fpc_val = _valid_positive_num(fast_prev_close)
        if fp_val is not None:
            eff_today = exchange_today or get_exchange_today(ticker)
            if last_bar_date is not None and last_bar_date < eff_today:
                prev_close = (
                    fpc_val if fpc_val is not None else float(clean_closes.iloc[-1])
                )
                sparkline_30d = (sparkline_30d + [fp_val])[-30:]
            else:
                if fpc_val is not None:
                    prev_close = fpc_val
                if sparkline_30d:
                    sparkline_30d[-1] = fp_val
            price_data = fp_val
            if low_52w is not None:
                low_52w = min(low_52w, price_data)
            if high_52w is not None:
                high_52w = max(high_52w, price_data)

    if price_data is None or pd.isna(price_data):
        cached = _get_last_good(_LAST_GOOD_SNAP, ticker)
        if cached is not None:
            return cached
        return {
            "last_price": None,
            "prev_close": None,
            "low_52w": None,
            "high_52w": None,
            "sparkline_30d": [],
        }

    if prev_close is None or pd.isna(prev_close):
        prev_close = price_data

    snap = {
        "last_price": price_data,
        "prev_close": prev_close,
        "low_52w": low_52w,
        "high_52w": high_52w,
        "sparkline_30d": sparkline_30d,
    }
    _set_last_good(_LAST_GOOD_SNAP, ticker, snap)
    return snap


@st.cache_data(ttl=60, max_entries=128, show_spinner=False)
def fetch_portfolio_data(
    transactions_dict,
    manual_prices=None,
    asset_overrides=None,
    cache_nonce: int = 0,
):
    _ = cache_nonce
    results = []
    errors = []
    manual_prices_map = manual_prices or {}
    overrides_map = asset_overrides or {}

    tx_summaries = {}
    ticker_metas = {}
    open_yf_tickers = []
    open_tefas_tickers = []
    for ticker, txs in transactions_dict.items():
        meta = resolve_ticker_meta(ticker, overrides_map)
        ticker_metas[ticker] = meta
        if txs and "Running_Qty" in txs[-1] and "Running_Cost" in txs[-1]:
            total_quantity = float(txs[-1]["Running_Qty"])
            total_cost_all_tx = float(txs[-1]["Running_Cost"])
        else:
            total_quantity = sum(float(tx.get("Quantity", 0.0) or 0.0) for tx in txs)
            total_cost_all_tx = sum(float(tx.get("Total_Cost", 0.0) or 0.0) for tx in txs)
        total_invested_buy = sum(
            float(tx.get("Total_Cost", 0.0) or 0.0)
            for tx in txs
            if str(tx.get("Action", "")).upper() == "BUY"
            and float(tx.get("Total_Cost", 0.0) or 0.0) > 0
        )
        total_invested_ever = (
            total_invested_buy
            if total_invested_buy > 0
            else sum(
                float(tx.get("Total_Cost", 0.0) or 0.0)
                for tx in txs
                if float(tx.get("Total_Cost", 0.0) or 0.0) > 0
            )
        )
        realized_profit = sum(float(tx.get("Realized_Profit", 0.0) or 0.0) for tx in txs)
        dividends = sum(float(tx.get("Dividend", 0.0) or 0.0) for tx in txs)
        total_fees_paid = sum(float(tx.get("Fee", 0.0) or 0.0) for tx in txs)
        cash_dividends = sum(
            float(tx.get("Dividend", 0.0) or 0.0)
            for tx in txs
            if abs(float(tx.get("Quantity", 0.0) or 0.0)) < QTY_ZERO_EPS
        )
        is_closed = abs(total_quantity) <= QTY_ZERO_EPS
        if is_closed:
            total_quantity = 0.0
            total_cost_all_tx = 0.0

        # Track end-of-prior-day quantity & same-day cash flows for accurate intraday Daily P/L
        is_tefas_asset = is_tefas_ticker(ticker, meta)
        today_str = get_exchange_today(ticker, is_tefas=is_tefas_asset).strftime("%Y-%m-%d")
        prev_qty = 0.0
        prev_cost_usd = 0.0
        today_buys_usd = 0.0
        today_sells_usd = 0.0
        today_divs_usd = 0.0
        has_today_trade = False
        has_today_drip = False
        for tx in txs:
            tx_dt_str = str(tx.get("Date", "")).strip()[:10]
            tx_act = str(tx.get("Action", "")).strip().upper()
            tx_q = float(tx.get("Quantity", 0.0) or 0.0)
            if tx_dt_str < today_str:
                if "Running_Qty" in tx:
                    prev_qty = float(tx.get("Running_Qty", 0.0) or 0.0)
                    prev_cost_usd = float(tx.get("Running_Cost", 0.0) or 0.0)
                elif tx_act == "SPLIT":
                    sp_r = float(tx.get("Ratio", 1.0) or 1.0)
                    if sp_r > 0:
                        prev_qty *= sp_r
                else:
                    prev_qty += tx_q
                    if tx_act in ("BUY", "DRIP", "SELL"):
                        prev_cost_usd = max(0.0, prev_cost_usd + float(tx.get("Total_Cost", 0.0) or 0.0))
                if abs(prev_qty) <= QTY_ZERO_EPS:
                    prev_qty = 0.0
                    prev_cost_usd = 0.0
            else:
                if tx_act == "BUY":
                    today_buys_usd += abs(float(tx.get("Total_Cost", 0.0) or 0.0))
                    has_today_trade = True
                elif tx_act == "SELL":
                    if tx.get("Net_Proceeds") is not None:
                        today_sells_usd += float(tx["Net_Proceeds"])
                    else:
                        today_sells_usd += abs(float(tx.get("Total_Cost", 0.0) or 0.0)) + float(
                            tx.get("Realized_Profit", 0.0) or 0.0
                        )
                    has_today_trade = True
                elif tx_act == "DIVIDEND":
                    today_divs_usd += float(tx.get("Dividend", 0.0) or 0.0)
                    has_today_trade = True
                elif tx_act == "DRIP":
                    has_today_drip = True
                    has_today_trade = True
                elif tx_act == "SPLIT":
                    sp_r = float(tx.get("Ratio", 1.0) or 1.0)
                    if sp_r > 0:
                        prev_qty *= sp_r
        if abs(prev_qty) <= QTY_ZERO_EPS:
            prev_qty = 0.0
            prev_cost_usd = 0.0
        has_same_day_activity = (
            has_today_trade
            or has_today_drip
            or (today_buys_usd > 0)
            or (today_sells_usd != 0)
            or (today_divs_usd != 0)
        )

        tx_summaries[ticker] = {
            "total_quantity": total_quantity,
            "total_cost_all_tx": total_cost_all_tx,
            "total_invested_ever": total_invested_ever,
            "realized_profit": realized_profit,
            "dividends": dividends,
            "total_fees_paid": total_fees_paid,
            "cash_dividends": cash_dividends,
            "is_closed": is_closed,
            "prev_qty": prev_qty,
            "prev_cost_usd": prev_cost_usd,
            "today_buys_usd": today_buys_usd,
            "today_sells_usd": today_sells_usd,
            "today_divs_usd": today_divs_usd,
            "has_same_day_activity": has_same_day_activity,
            "today_str": today_str,
        }
        is_manual_asset = ticker in NON_YF_TICKERS or bool(meta.get("is_manual", False))
        has_manual_override = _manual_price_value(manual_prices_map, ticker) > 0
        needs_quote = (not is_closed) or (prev_qty > QTY_ZERO_EPS and has_same_day_activity)
        if needs_quote and not has_manual_override:
            if is_tefas_asset:
                open_tefas_tickers.append(ticker)
            elif not is_manual_asset:
                open_yf_tickers.append(ticker)

    pulse_symbols = ["USDTRY=X", "GC=F", "^GSPC", "XU100.IS"]
    batch_symbols = list(dict.fromkeys(pulse_symbols + open_yf_tickers))

    try:
        batch_df = yf.download(
            batch_symbols,
            period="1y",
            group_by="ticker",
            threads=False,
            progress=False,
        )
    except Exception:
        batch_df = pd.DataFrame()

    symbol_frames: dict[str, pd.DataFrame] = {}
    for sym in batch_symbols:
        sub = _extract_symbol_df(batch_df, sym, requested_symbols=batch_symbols)
        if sub.empty or "Close" not in sub.columns or sub["Close"].dropna().empty:
            sub = _fetch_single_history_fallback(sym, period="1y")
        symbol_frames[sym] = sub

    fx_1y_series = _clean_close_series(symbol_frames.get("USDTRY=X"))
    if fx_1y_series is not None:
        fx_1y_series = fx_1y_series.where(fx_1y_series > 0, np.nan).dropna().sort_index()
        if fx_1y_series.empty:
            fx_1y_series = None

    usd_quote = _pulse_from_df(
        "USDTRY=X", symbol_frames.get("USDTRY=X"), 1.0, DEFAULT_USD_TRY_FALLBACK
    )
    gold_quote = _pulse_from_df(
        "GC=F", symbol_frames.get("GC=F"), TROY_OUNCE_TO_GRAM, 0.0
    )
    sp_quote = _pulse_from_df("^GSPC", symbol_frames.get("^GSPC"), 1.0, 0.0)
    bist_quote = _pulse_from_df("XU100.IS", symbol_frames.get("XU100.IS"), 1.0, 0.0)

    usd_is_fallback = (
        bool(usd_quote.get("is_fallback", False)) or usd_quote["price"] <= 0
    )
    usd_try_rate = (
        usd_quote["price"] if usd_quote["price"] > 0 else DEFAULT_USD_TRY_FALLBACK
    )
    raw_prev_fx = usd_quote.get("prev_close")
    prev_usd_try_rate = (
        float(raw_prev_fx)
        if (raw_prev_fx is not None and float(raw_prev_fx) > 0)
        else usd_try_rate
    )
    market_pulse = {
        "USDTRY": {
            "price": usd_try_rate,
            "prev_close": prev_usd_try_rate,
            "change_pct": usd_quote["change_pct"],
            "is_fallback": usd_is_fallback,
        },
        "GOLD_GRAM_USD": gold_quote,
        "SP500": sp_quote,
        "BIST100": bist_quote,
    }

    market_statuses = get_market_statuses()
    active_fast_tickers = [
        t
        for t in open_yf_tickers
        if is_market_active_for_ticker(t, market_statuses)
        and symbol_frames.get(t) is not None
        and not symbol_frames[t].empty
        and "Close" in symbol_frames[t].columns
        and not symbol_frames[t]["Close"].dropna().empty
    ]
    fast_prices: dict[str, float | None] = {}
    fast_prev_closes: dict[str, float | None] = {}
    if active_fast_tickers:
        def _pull_fast_quote(sym: str):
            try:
                fi = yf.Ticker(sym).fast_info
                lp = _valid_positive_num(getattr(fi, "last_price", None))
                pc = _valid_positive_num(getattr(fi, "previous_close", None))
                if pc is None:
                    pc = _valid_positive_num(
                        getattr(fi, "regular_market_previous_close", None)
                    )
                return sym, lp, pc
            except Exception:
                return sym, None, None

        with ThreadPoolExecutor(max_workers=min(4, len(active_fast_tickers))) as pool:
            for sym, fp, fpc in pool.map(_pull_fast_quote, active_fast_tickers):
                fast_prices[sym] = fp
                fast_prev_closes[sym] = fpc

    tefas_snapshots: dict[str, dict | None] = {}
    for sym in open_tefas_tickers:
        try:
            tefas_snapshots[sym] = fetch_tefas_snapshot(sym, cache_nonce=cache_nonce)
        except Exception:
            tefas_snapshots[sym] = None

    open_snapshots = {
        t: _snap_from_df(
            t,
            symbol_frames.get(t),
            fast_price=fast_prices.get(t),
            fetch_fast_info=False,
            fast_prev_close=fast_prev_closes.get(t),
            exchange_today=get_exchange_today(t),
        )
        for t in open_yf_tickers
    }

    for ticker, _txs in transactions_dict.items():
        try:
            s = tx_summaries[ticker]
            meta = ticker_metas[ticker]
            total_quantity = s["total_quantity"]
            total_cost_all_tx = s["total_cost_all_tx"]
            total_invested_ever = s["total_invested_ever"]
            realized_profit = s["realized_profit"]
            dividends = s["dividends"]
            total_fees_paid = s["total_fees_paid"]
            is_closed = s["is_closed"]

            avg_cost = (
                total_cost_all_tx / total_quantity if total_quantity > 0 else 0.0
            )
            display_name = meta.get("name", ASSET_NAMES.get(ticker, ticker))
            asset_class = meta.get("asset_class", ASSET_CLASSES.get(ticker, "Other"))
            native_ccy = str(meta.get("native_currency", "USD") or "USD").upper()
            is_manual_asset = ticker in NON_YF_TICKERS or bool(meta.get("is_manual", False))

            prev_qty = float(s.get("prev_qty", 0.0) or 0.0)
            today_buys_usd = float(s.get("today_buys_usd", 0.0) or 0.0)
            today_sells_usd = float(s.get("today_sells_usd", 0.0) or 0.0)
            today_divs_usd = float(s.get("today_divs_usd", 0.0) or 0.0)
            has_same_day_activity = bool(s.get("has_same_day_activity", False))
            has_manual_override = _manual_price_value(manual_prices_map, ticker) > 0

            def _resolve_prev_price_usd() -> float:
                if has_manual_override:
                    m_ent = manual_prices_map.get(ticker) if isinstance(manual_prices_map, dict) else None
                    m_val = _manual_price_value(manual_prices_map, ticker)
                    m_ccy = _resolve_manual_price_currency(m_ent, native_ccy)
                    if m_ccy == "TRY" and prev_usd_try_rate > 0:
                        return m_val / prev_usd_try_rate
                    return m_val
                sn = open_snapshots.get(ticker, {})
                pc = None if is_manual_asset else sn.get("prev_close")
                if pc is None or pd.isna(pc):
                    pc = None if is_manual_asset else sn.get("last_price")
                if pc is not None and not pd.isna(pc):
                    if ticker == "GC=F":
                        return float(pc) / TROY_OUNCE_TO_GRAM
                    if ticker.endswith(".IS") or native_ccy == "TRY":
                        return float(pc) / (prev_usd_try_rate if prev_usd_try_rate > 0 else usd_try_rate)
                    return float(pc)
                ts = tefas_snapshots.get(ticker)
                if ts and (ts.get("prev_close") or ts.get("last_price")):
                    t_pc = float(ts.get("prev_close") or ts.get("last_price"))
                    return t_pc / (prev_usd_try_rate if prev_usd_try_rate > 0 else usd_try_rate)
                return 0.0

            if is_closed:
                # DRIP cost basis equals net reinvested dividend (Option 1): Net Return = Realized + Dividends
                total_net_ret = clean_zero(realized_profit + dividends)
                total_roi_pct = clean_zero(
                    (total_net_ret / total_invested_ever * 100.0)
                    if total_invested_ever > 0
                    else 0.0
                )
                status_label = (
                    "PASSIVE INCOME" if ticker == "USD_NEMA" else "CLOSED"
                )
                closed_daily_pnl = 0.0
                closed_daily_base = 0.0
                closed_prev_px = 0.0
                prev_cost_usd = float(s.get("prev_cost_usd", 0.0) or 0.0)
                if ticker != "USD_NEMA" and has_same_day_activity:
                    if prev_qty > QTY_ZERO_EPS:
                        closed_prev_px = _resolve_prev_price_usd()
                        if closed_prev_px <= 0.0 and prev_cost_usd > 0.0:
                            closed_prev_px = prev_cost_usd / prev_qty
                    if prev_qty > QTY_ZERO_EPS and closed_prev_px <= 0.0 and today_buys_usd <= 0.0:
                        closed_daily_pnl = 0.0
                        closed_daily_base = 0.0
                    else:
                        prev_eod_val = prev_qty * closed_prev_px
                        closed_daily_pnl = clean_zero(
                            (0.0 - prev_eod_val) - today_buys_usd + today_sells_usd + today_divs_usd
                        )
                        closed_daily_base = prev_eod_val + today_buys_usd
                results.append(
                    {
                        "Ticker": ticker,
                        "Asset": display_name,
                        "Asset Class": asset_class,
                        "Status": status_label,
                        "Weight (%)": 0.0,
                        "Quantity": 0.0,
                        "Avg. Cost": 0.0,
                        "Current Price": 0.0,
                        "Daily Change (%)": 0.0,
                        "Daily P/L": closed_daily_pnl,
                        "_prev_price_usd": float(closed_prev_px),
                        "_prev_qty": float(prev_qty),
                        "_today_buys_usd": float(today_buys_usd),
                        "_today_sells_usd": float(today_sells_usd),
                        "_today_divs_usd": float(today_divs_usd),
                        "_daily_base_usd": float(closed_daily_base),
                        "_has_same_day_activity": bool(has_same_day_activity),
                        "_exchange_today": str(s.get("today_str", "")),
                        "Total Cost": 0.0,
                        "Current Value": 0.0,
                        "Unrealized P/L": 0.0,
                        "Unrealized P/L (%)": 0.0,
                        "Realized P/L": clean_zero(realized_profit),
                        "Dividends": clean_zero(dividends),
                        "Fees & Tax": clean_zero(total_fees_paid),
                        "Total Net Return": total_net_ret,
                        "Total ROI (%)": total_roi_pct,
                        "52W Low": None,
                        "52W High": None,
                        "52W Pos (%)": None,
                        "Sparkline": None,
                    }
                )
                continue

            snap = open_snapshots.get(ticker, {})
            price_data = None if (is_manual_asset or has_manual_override) else snap.get("last_price")
            prev_close = None if (is_manual_asset or has_manual_override) else snap.get("prev_close")
            low_52w_raw = None if (is_manual_asset or has_manual_override) else snap.get("low_52w")
            high_52w_raw = None if (is_manual_asset or has_manual_override) else snap.get("high_52w")
            spark_raw = [] if (is_manual_asset or has_manual_override) else (snap.get("sparkline_30d") or [])
            is_avg_cost_fallback = False

            low_52w_try = None
            high_52w_try = None
            sparkline_try = None
            if price_data is None or pd.isna(price_data):
                manual_entry = (
                    manual_prices_map.get(ticker)
                    if isinstance(manual_prices_map, dict)
                    else None
                )
                manual_val = _manual_price_value(manual_prices_map, ticker)
                tefas_snap = tefas_snapshots.get(ticker)
                if manual_val > 0:
                    m_ccy = _resolve_manual_price_currency(manual_entry, native_ccy)
                    if m_ccy == "TRY" and usd_try_rate > 0:
                        current_price = manual_val / usd_try_rate
                        prev_price_usd = (
                            manual_val / prev_usd_try_rate
                            if prev_usd_try_rate > 0
                            else current_price
                        )
                    else:
                        current_price = manual_val
                        prev_price_usd = manual_val
                    low_52w_usd = None
                    high_52w_usd = None
                    sparkline_usd = None
                elif (
                    tefas_snap
                    and tefas_snap.get("last_price")
                    and float(tefas_snap["last_price"]) > 0
                ):
                    div_fx = (
                        usd_try_rate if usd_try_rate > 0 else DEFAULT_USD_TRY_FALLBACK
                    )
                    prev_div_fx = (
                        prev_usd_try_rate if prev_usd_try_rate > 0 else div_fx
                    )
                    t_last = float(tefas_snap["last_price"])
                    t_prev = float(tefas_snap.get("prev_close") or t_last)
                    current_price = t_last / div_fx
                    prev_price_usd = t_prev / prev_div_fx
                    low_52w_try = (
                        float(tefas_snap["low_52w"])
                        if tefas_snap.get("low_52w") is not None
                        else None
                    )
                    high_52w_try = (
                        float(tefas_snap["high_52w"])
                        if tefas_snap.get("high_52w") is not None
                        else None
                    )
                    t_spark = tefas_snap.get("sparkline_30d") or []
                    sparkline_try = (
                        [round(float(v), 4) for v in t_spark] if t_spark else None
                    )
                    low_52w_usd = (
                        (low_52w_try / div_fx) if low_52w_try is not None else None
                    )
                    high_52w_usd = (
                        (high_52w_try / div_fx) if high_52w_try is not None else None
                    )
                    sparkline_usd = (
                        [round(float(v) / div_fx, 4) for v in t_spark]
                        if t_spark
                        else None
                    )
                    if fx_1y_series is not None:
                        try:
                            t_hist_1y = fetch_tefas_history(
                                ticker, period_months="12", cache_nonce=cache_nonce
                            )
                        except Exception:
                            t_hist_1y = pd.Series(dtype=float)
                        if t_hist_1y is not None and not t_hist_1y.empty:
                            t_idx = pd.to_datetime(t_hist_1y.index).tz_localize(None).normalize()
                            t_s = pd.Series(t_hist_1y.to_numpy(dtype=float), index=t_idx)
                            t_s = t_s[~t_s.index.duplicated(keep="last")].sort_index()
                            fx_al = (
                                fx_1y_series.reindex(t_s.index.union(fx_1y_series.index))
                                .sort_index()
                                .ffill()
                                .bfill()
                                .reindex(t_s.index)
                            )
                            t_usd_s = (t_s / fx_al).replace([np.inf, -np.inf], np.nan).dropna()
                            if not t_usd_s.empty:
                                low_52w_usd = float(t_usd_s.min())
                                high_52w_usd = float(t_usd_s.max())
                                sparkline_usd = [round(float(v), 4) for v in t_usd_s.tail(30).tolist()]
                else:
                    is_avg_cost_fallback = True
                    current_price = avg_cost if avg_cost > 0 else 0.0
                    if is_tefas_ticker(ticker, meta):
                        errors.append(
                            f"{ticker}: TEFAS live NAV unavailable — temporarily valued at Avg Cost (${avg_cost:,.2f})."
                        )
                    elif not is_manual_asset:
                        errors.append(
                            f"{ticker}: Live quote unavailable — temporarily valued at Avg Cost (${avg_cost:,.2f})."
                        )
                    prev_cost_usd = float(s.get("prev_cost_usd", 0.0) or 0.0)
                    if has_same_day_activity and prev_qty > QTY_ZERO_EPS:
                        prev_price_usd = (
                            (prev_cost_usd / prev_qty) if prev_cost_usd > 0 else 0.0
                        )
                    else:
                        prev_price_usd = current_price
                    low_52w_usd = None
                    high_52w_usd = None
                    sparkline_usd = None
            else:
                if prev_close is None or pd.isna(prev_close):
                    prev_close = price_data

                is_try_quoted = ticker.endswith(".IS") or native_ccy == "TRY"
                if ticker == "GC=F":
                    divisor = TROY_OUNCE_TO_GRAM
                    prev_divisor = TROY_OUNCE_TO_GRAM
                elif is_try_quoted:
                    divisor = usd_try_rate
                    prev_divisor = (
                        prev_usd_try_rate if prev_usd_try_rate > 0 else usd_try_rate
                    )
                else:
                    divisor = 1.0
                    prev_divisor = 1.0

                current_price = price_data / divisor
                prev_price_usd = prev_close / prev_divisor
                low_52w_usd = (
                    (low_52w_raw / divisor) if low_52w_raw is not None else None
                )
                high_52w_usd = (
                    (high_52w_raw / divisor) if high_52w_raw is not None else None
                )
                sparkline_usd = (
                    [round(v / divisor, 4) for v in spark_raw] if spark_raw else None
                )
                if is_try_quoted:
                    low_52w_try = float(low_52w_raw) if low_52w_raw is not None else None
                    high_52w_try = float(high_52w_raw) if high_52w_raw is not None else None
                    sparkline_try = (
                        [round(float(v), 4) for v in spark_raw] if spark_raw else None
                    )
                    sub_tkr = symbol_frames.get(ticker)
                    if fx_1y_series is not None and sub_tkr is not None and not sub_tkr.empty:
                        c_s = _clean_close_series(sub_tkr)
                        if c_s is not None and not c_s.empty:
                            fx_al_c = (
                                fx_1y_series.reindex(c_s.index.union(fx_1y_series.index))
                                .sort_index()
                                .ffill()
                                .bfill()
                                .reindex(c_s.index)
                            )
                            c_usd = (c_s / fx_al_c).replace([np.inf, -np.inf], np.nan).dropna()
                            if not c_usd.empty:
                                sparkline_usd = [round(float(v), 4) for v in c_usd.tail(30).tolist()]
                            if "Low" in sub_tkr.columns and not sub_tkr["Low"].dropna().empty:
                                l_s = sub_tkr["Low"].dropna().copy()
                                l_s.index = pd.to_datetime(l_s.index).tz_localize(None).normalize()
                                l_s = l_s[~l_s.index.duplicated(keep="last")].sort_index()
                                fx_al_l = (
                                    fx_1y_series.reindex(l_s.index.union(fx_1y_series.index))
                                    .sort_index()
                                    .ffill()
                                    .bfill()
                                    .reindex(l_s.index)
                                )
                                l_usd = (l_s / fx_al_l).replace([np.inf, -np.inf], np.nan).dropna()
                                if not l_usd.empty:
                                    low_52w_usd = float(l_usd.min())
                            elif not c_usd.empty:
                                low_52w_usd = float(c_usd.min())
                            if "High" in sub_tkr.columns and not sub_tkr["High"].dropna().empty:
                                h_s = sub_tkr["High"].dropna().copy()
                                h_s.index = pd.to_datetime(h_s.index).tz_localize(None).normalize()
                                h_s = h_s[~h_s.index.duplicated(keep="last")].sort_index()
                                fx_al_h = (
                                    fx_1y_series.reindex(h_s.index.union(fx_1y_series.index))
                                    .sort_index()
                                    .ffill()
                                    .bfill()
                                    .reindex(h_s.index)
                                )
                                h_usd = (h_s / fx_al_h).replace([np.inf, -np.inf], np.nan).dropna()
                                if not h_usd.empty:
                                    high_52w_usd = float(h_usd.max())
                            elif not c_usd.empty:
                                high_52w_usd = float(c_usd.max())

            if (
                low_52w_usd is not None
                and high_52w_usd is not None
                and high_52w_usd > low_52w_usd
            ):
                pos_52w = max(
                    0.0,
                    min(
                        100.0,
                        ((current_price - low_52w_usd) / (high_52w_usd - low_52w_usd))
                        * 100.0,
                    ),
                )
            else:
                pos_52w = None

            current_value = clean_zero(total_quantity * current_price)
            pnl_amount = clean_zero(current_value - total_cost_all_tx)
            pnl_percentage = clean_zero(
                (pnl_amount / total_cost_all_tx) * 100.0
                if total_cost_all_tx > 0
                else 0.0
            )
            daily_return_pct = (
                0.0
                if is_avg_cost_fallback
                else clean_zero(
                    ((current_price - prev_price_usd) / prev_price_usd) * 100.0
                    if prev_price_usd > 0
                    else 0.0
                )
            )
            if has_same_day_activity:
                prev_eod_val_usd = prev_qty * prev_price_usd
                daily_pnl_usd = clean_zero(
                    (current_value - prev_eod_val_usd)
                    - today_buys_usd
                    + today_sells_usd
                    + today_divs_usd
                )
                daily_base_usd = prev_eod_val_usd + today_buys_usd
            else:
                daily_pnl_usd = clean_zero(
                    total_quantity * (current_price - prev_price_usd)
                )
                daily_base_usd = total_quantity * prev_price_usd
            total_net_ret = clean_zero(pnl_amount + realized_profit + dividends)
            total_roi_pct = clean_zero(
                (total_net_ret / total_invested_ever * 100.0)
                if total_invested_ever > 0
                else 0.0
            )

            results.append(
                {
                    "Ticker": ticker,
                    "Asset": display_name,
                    "Asset Class": asset_class,
                    "Status": "OPEN",
                    "Weight (%)": 0.0,
                    "Quantity": clean_zero(total_quantity, eps=QTY_ZERO_EPS),
                    "Avg. Cost": clean_zero(avg_cost),
                    "Current Price": clean_zero(current_price),
                    "Daily Change (%)": daily_return_pct,
                    "Daily P/L": daily_pnl_usd,
                    "_prev_price_usd": float(prev_price_usd),
                    "_prev_qty": float(prev_qty),
                    "_today_buys_usd": float(today_buys_usd),
                    "_today_sells_usd": float(today_sells_usd),
                    "_today_divs_usd": float(today_divs_usd),
                    "_daily_base_usd": float(daily_base_usd),
                    "_has_same_day_activity": bool(has_same_day_activity),
                    "_is_avg_cost_fallback": bool(is_avg_cost_fallback),
                    "_exchange_today": str(s.get("today_str", "")),
                    "_low_52w_try": low_52w_try,
                    "_high_52w_try": high_52w_try,
                    "_sparkline_try": sparkline_try,
                    "Total Cost": clean_zero(total_cost_all_tx),
                    "Current Value": current_value,
                    "Unrealized P/L": pnl_amount,
                    "Unrealized P/L (%)": pnl_percentage,
                    "Realized P/L": clean_zero(realized_profit),
                    "Dividends": clean_zero(dividends),
                    "Fees & Tax": clean_zero(total_fees_paid),
                    "Total Net Return": total_net_ret,
                    "Total ROI (%)": total_roi_pct,
                    "52W Low": clean_zero(low_52w_usd)
                    if low_52w_usd is not None
                    else None,
                    "52W High": clean_zero(high_52w_usd)
                    if high_52w_usd is not None
                    else None,
                    "52W Pos (%)": round(pos_52w, 2) if pos_52w is not None else None,
                    "Sparkline": sparkline_usd,
                }
            )
        except Exception as exc:
            errors.append(f"{ticker} error: {str(exc)}")
            continue

    total_active_value = sum(r["Current Value"] for r in results)
    for row in results:
        if total_active_value > 0 and row["Current Value"] > 0:
            row["Weight (%)"] = clean_zero(
                (row["Current Value"] / total_active_value) * 100.0
            )
        else:
            row["Weight (%)"] = 0.0

    return results, errors, usd_try_rate, market_pulse


def _clean_close_series(sub_df: pd.DataFrame) -> pd.Series | None:
    if sub_df is None or sub_df.empty or "Close" not in sub_df.columns:
        return None
    closes = sub_df["Close"].dropna()
    if closes.empty:
        return None
    s = closes.copy()
    s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
    s = s[~s.index.duplicated(keep="last")]
    return s


@st.cache_data(ttl=3600, max_entries=32, show_spinner=False)
def fetch_usdtry_history_map(
    start_date_str: str,
    cache_nonce: int = 0,
) -> dict[str, float]:
    """Fetch cached YYYY-MM-DD -> USD/TRY rate dictionary from start_date_str onward."""
    _ = cache_nonce
    start_clean = str(start_date_str or "").strip()[:10]
    if not start_clean:
        return {}
    s_fx = None
    try:
        dl = yf.download(
            "USDTRY=X",
            start=start_clean,
            group_by="ticker",
            threads=False,
            progress=False,
        )
        s_fx = _clean_close_series(_extract_symbol_df(dl, "USDTRY=X", requested_symbols=["USDTRY=X"]))
    except Exception:
        s_fx = None
    if s_fx is None or s_fx.empty:
        try:
            s_fx = _clean_close_series(yf.Ticker("USDTRY=X").history(start=start_clean))
        except Exception:
            s_fx = None
    if s_fx is None or s_fx.empty:
        return {}
    out: dict[str, float] = {}
    for dt, val in s_fx.items():
        if pd.notna(val):
            fv = float(val)
            if math.isfinite(fv) and fv > 0:
                out[pd.Timestamp(dt).strftime("%Y-%m-%d")] = fv
    return out


@st.cache_data(ttl=3600, max_entries=64, show_spinner=False)
def fetch_historical_chart_data(
    transactions_dict,
    benchmark_ticker=None,
    manual_prices=None,
    asset_overrides=None,
    cache_nonce: int = 0,
):
    _ = cache_nonce
    manual_prices_map = manual_prices or {}
    overrides_map = asset_overrides or {}

    all_tx = []
    for ticker, txs in transactions_dict.items():
        for tx in txs:
            all_tx.append(
                {
                    "Ticker": ticker,
                    "Action": str(tx.get("Action", "BUY")).upper(),
                    "Date": pd.to_datetime(tx["Date"]).tz_localize(None).normalize(),
                    "Quantity": float(tx.get("Quantity", 0.0) or 0.0),
                    "Total_Cost": float(tx.get("Total_Cost", 0.0) or 0.0),
                    "Realized_Profit": float(tx.get("Realized_Profit", 0.0) or 0.0),
                    "Dividend": float(tx.get("Dividend", 0.0) or 0.0),
                    "Ratio": tx.get("Ratio"),
                }
            )

    if not all_tx:
        return pd.DataFrame()
    df_tx = pd.DataFrame(all_tx).sort_values("Date", kind="mergesort")
    if df_tx.empty:
        return pd.DataFrame()

    start_date = df_tx["Date"].min()
    end_date = max(df_tx["Date"].max(), pd.Timestamp.now().normalize())
    bday_index = pd.date_range(start=start_date, end=end_date, freq="B")
    tx_dates = pd.DatetimeIndex(df_tx["Date"].dropna().unique())
    full_date_index = bday_index.union(tx_dates).sort_values()
    if full_date_index.empty:
        full_date_index = pd.DatetimeIndex([start_date])
    start_date_str = start_date.strftime("%Y-%m-%d")

    ticker_metas = {
        t: resolve_ticker_meta(t, overrides_map) for t in transactions_dict.keys()
    }
    yf_tickers = [
        t
        for t in transactions_dict.keys()
        if t != "USD_NEMA"
        and t not in NON_YF_TICKERS
        and not bool(ticker_metas[t].get("is_manual", False))
        and not is_tefas_ticker(t, ticker_metas[t])
    ]
    batch_syms = ["USDTRY=X"] + yf_tickers
    if benchmark_ticker:
        batch_syms.append(benchmark_ticker)
    batch_syms = list(dict.fromkeys(batch_syms))

    try:
        batch_hist = yf.download(
            batch_syms,
            start=start_date_str,
            group_by="ticker",
            threads=False,
            progress=False,
        )
    except Exception:
        batch_hist = pd.DataFrame()

    usd_hist = _clean_close_series(_extract_symbol_df(batch_hist, "USDTRY=X", requested_symbols=batch_syms))
    if usd_hist is None:
        try:
            usd_hist = _clean_close_series(
                yf.Ticker("USDTRY=X").history(start=start_date_str)
            )
        except Exception:
            usd_hist = None

    if usd_hist is not None and not usd_hist.empty:
        cand_usd = usd_hist.reindex(full_date_index.union(usd_hist.index)).sort_index()
        cand_usd = cand_usd.where(cand_usd > 0, np.nan).ffill().bfill().reindex(full_date_index)
        aligned_usd_fx = cand_usd.fillna(DEFAULT_USD_TRY_FALLBACK).astype(float)
    else:
        aligned_usd_fx = pd.Series(
            DEFAULT_USD_TRY_FALLBACK, index=full_date_index, dtype=float
        )

    yf_histories = {}
    for t in yf_tickers:
        s = _clean_close_series(_extract_symbol_df(batch_hist, t, requested_symbols=batch_syms))
        if s is None:
            try:
                s = _clean_close_series(yf.Ticker(t).history(start=start_date_str))
            except Exception:
                s = None
        yf_histories[t] = s

    b_hist = None
    if benchmark_ticker:
        b_hist = _clean_close_series(_extract_symbol_df(batch_hist, benchmark_ticker, requested_symbols=batch_syms))
        if b_hist is None:
            try:
                b_hist = _clean_close_series(
                    yf.Ticker(benchmark_ticker).history(start=start_date_str)
                )
            except Exception:
                b_hist = None

    def _build_pre_listing_usd_series(tx_list: list[dict], target_index: pd.DatetimeIndex) -> pd.Series:
        pre_pts: dict[pd.Timestamp, float] = {}
        last_px_usd: float | None = None
        for tx in tx_list:
            act = str(tx.get("Action", "BUY")).upper()
            d_ts = pd.to_datetime(tx["Date"]).tz_localize(None).normalize()
            if act == "SPLIT":
                try:
                    sp_r = float(tx.get("Ratio", 1.0) or 1.0)
                except (TypeError, ValueError):
                    sp_r = 1.0
                if sp_r > 0 and last_px_usd is not None and last_px_usd > 0:
                    last_px_usd = last_px_usd / sp_r
                    pre_pts[d_ts] = last_px_usd
                continue
            q = float(tx.get("Quantity", 0.0) or 0.0)
            c = float(tx.get("Total_Cost", 0.0) or 0.0)
            r = float(tx.get("Realized_Profit", 0.0) or 0.0)
            if q > 0 and c > 0:
                px = c / q
                pre_pts[d_ts] = px
                last_px_usd = px
            elif q < 0:
                gp = tx.get("Gross_Proceeds")
                if gp is not None:
                    try:
                        gp_f = float(gp)
                    except (TypeError, ValueError):
                        gp_f = -1.0
                else:
                    gp_f = -1.0
                if gp_f >= 0:
                    px = gp_f / abs(q)
                else:
                    px = max(0.0, (abs(c) + r + float(tx.get("Fee", 0.0) or 0.0)) / abs(q))
                if px > 0:
                    pre_pts[d_ts] = px
                    last_px_usd = px
        if not pre_pts:
            return pd.Series(np.nan, index=target_index, dtype=float)
        sp = pd.Series(pre_pts, dtype=float).sort_index()
        sp = sp[~sp.index.duplicated(keep="last")]
        return sp.reindex(target_index.union(sp.index)).sort_index().ffill().reindex(target_index)

    def _align_with_pre_listing(
        mkt_usd_series: pd.Series, tx_list: list[dict], first_mkt_dt: pd.Timestamp
    ) -> pd.Series:
        aligned = mkt_usd_series.copy()
        pre_mask = full_date_index < first_mkt_dt
        if bool(pre_mask.any()):
            pre_usd = _build_pre_listing_usd_series(tx_list, full_date_index)
            aligned.loc[pre_mask] = pre_usd.loc[pre_mask]
        return aligned.fillna(0.0)

    all_prices = {}
    tefas_period_str = select_tefas_period_months(start_date)
    for ticker, txs in transactions_dict.items():
        if ticker == "USD_NEMA":
            continue

        t_meta = ticker_metas[ticker]
        native_ccy = str(t_meta.get("native_currency", "USD") or "USD").upper()
        is_manual_asset = ticker in NON_YF_TICKERS or bool(t_meta.get("is_manual", False))
        manual_entry = (
            manual_prices_map.get(ticker)
            if isinstance(manual_prices_map, dict)
            else None
        )
        manual_val = _manual_price_value(manual_prices_map, ticker)
        has_manual_override = manual_val > 0

        fetched_yf = False
        closes = None if (is_manual_asset or is_tefas_ticker(ticker, t_meta)) else yf_histories.get(ticker)
        if closes is not None and not closes.empty:
            s = closes.copy()
            # Un-adjust split-adjusted historical closes before each SPLIT date to match raw share counts
            for tx in txs:
                if str(tx.get("Action", "")).upper() == "SPLIT":
                    try:
                        sp_ratio = float(tx.get("Ratio", 0.0) or 0.0)
                    except (TypeError, ValueError):
                        sp_ratio = 0.0
                    if sp_ratio > 0:
                        sp_dt = pd.to_datetime(tx["Date"]).tz_localize(None).normalize()
                        s.loc[s.index < sp_dt] = s.loc[s.index < sp_dt] * sp_ratio

            first_mkt_dt = s.index.min()
            if ticker == "GC=F":
                mkt_s = (
                    (s / TROY_OUNCE_TO_GRAM)
                    .reindex(full_date_index.union(s.index))
                    .sort_index()
                    .ffill()
                    .reindex(full_date_index)
                )
            elif ticker.endswith(".IS") or native_ccy == "TRY":
                s_try = (
                    s.reindex(full_date_index.union(s.index))
                    .sort_index()
                    .ffill()
                    .reindex(full_date_index)
                )
                mkt_s = s_try / aligned_usd_fx
            else:
                mkt_s = (
                    s.reindex(full_date_index.union(s.index))
                    .sort_index()
                    .ffill()
                    .reindex(full_date_index)
                )
            aligned_mkt = _align_with_pre_listing(mkt_s, txs, first_mkt_dt)
            if has_manual_override and len(aligned_mkt) > 0:
                m_ccy = _resolve_manual_price_currency(manual_entry, native_ccy)
                fx_latest = (
                    float(aligned_usd_fx.iloc[-1])
                    if len(aligned_usd_fx) > 0 and float(aligned_usd_fx.iloc[-1]) > 0
                    else DEFAULT_USD_TRY_FALLBACK
                )
                m_usd = (manual_val / fx_latest) if m_ccy == "TRY" else manual_val
                aligned_mkt.iloc[-1] = m_usd
            all_prices[ticker] = aligned_mkt
            fetched_yf = True

        if not fetched_yf and is_tefas_ticker(ticker, t_meta) and not has_manual_override:
            try:
                tefas_s = fetch_tefas_history(
                    ticker, period_months=tefas_period_str, cache_nonce=cache_nonce
                )
            except Exception:
                tefas_s = pd.Series(dtype=float)
            if tefas_s is not None and not tefas_s.empty:
                first_t_dt = tefas_s.index.min()
                tefas_try = (
                    tefas_s.reindex(full_date_index.union(tefas_s.index))
                    .sort_index()
                    .ffill()
                    .reindex(full_date_index)
                )
                all_prices[ticker] = _align_with_pre_listing(
                    tefas_try / aligned_usd_fx, txs, first_t_dt
                )
                fetched_yf = True

        if not fetched_yf:
            is_try_native_fb = (
                native_ccy == "TRY"
                or ticker.endswith(".IS")
                or is_tefas_ticker(ticker, t_meta)
            )
            pts: dict[pd.Timestamp, float] = {}
            net_qty = 0.0
            last_px: float | None = None
            for tx in txs:
                tx_act = str(tx.get("Action", "BUY")).upper()
                d = pd.to_datetime(tx["Date"]).tz_localize(None).normalize()
                if tx_act == "SPLIT":
                    try:
                        sp_r = float(tx.get("Ratio", 1.0) or 1.0)
                    except (TypeError, ValueError):
                        sp_r = 1.0
                    if sp_r > 0:
                        net_qty *= sp_r
                        if last_px is not None and last_px > 0:
                            last_px = last_px / sp_r
                            pts[d] = last_px
                    continue
                q = float(tx.get("Quantity", 0.0) or 0.0)
                c = float(tx.get("Total_Cost", 0.0) or 0.0)
                r = float(tx.get("Realized_Profit", 0.0) or 0.0)
                net_qty += q
                fx_at_d = (
                    float(aligned_usd_fx.asof(d))
                    if len(aligned_usd_fx) > 0 and pd.notna(aligned_usd_fx.asof(d))
                    else DEFAULT_USD_TRY_FALLBACK
                )
                if fx_at_d <= 0:
                    fx_at_d = DEFAULT_USD_TRY_FALLBACK
                raw_try_amt = tx.get("TRY_Amount")
                try:
                    try_amt_f = (
                        abs(float(raw_try_amt))
                        if raw_try_amt is not None and not isinstance(raw_try_amt, bool)
                        else None
                    )
                except (TypeError, ValueError):
                    try_amt_f = None
                if is_try_native_fb and try_amt_f is not None and try_amt_f > 0 and abs(q) > 0:
                    px = try_amt_f / abs(q)
                    pts[d] = px
                    last_px = px
                elif q > 0 and c > 0:
                    px_usd = c / q
                    px = (px_usd * fx_at_d) if is_try_native_fb else px_usd
                    pts[d] = px
                    last_px = px
                elif q < 0:
                    gp = tx.get("Gross_Proceeds")
                    gp_f = -1.0
                    if gp is not None:
                        try:
                            gp_f = float(gp)
                        except (TypeError, ValueError):
                            gp_f = -1.0
                    if gp_f >= 0:
                        px_usd = gp_f / abs(q)
                    else:
                        px_usd = max(
                            0.0,
                            (abs(c) + r + float(tx.get("Fee", 0.0) or 0.0)) / abs(q),
                        )
                    if px_usd > 0:
                        px = (px_usd * fx_at_d) if is_try_native_fb else px_usd
                        pts[d] = px
                        last_px = px
            if abs(net_qty) > QTY_ZERO_EPS and manual_val > 0:
                m_ccy = _resolve_manual_price_currency(manual_entry, native_ccy)
                fx_latest = (
                    float(aligned_usd_fx.iloc[-1])
                    if len(aligned_usd_fx) > 0 and float(aligned_usd_fx.iloc[-1]) > 0
                    else DEFAULT_USD_TRY_FALLBACK
                )
                if is_try_native_fb:
                    m_px = manual_val if m_ccy == "TRY" else (manual_val * fx_latest)
                else:
                    m_px = (manual_val / fx_latest) if m_ccy == "TRY" else manual_val
                anchor_date = (
                    full_date_index[-1]
                    if len(full_date_index) > 0
                    else pd.Timestamp.now().normalize()
                )
                pts[anchor_date] = m_px
            if pts:
                s = pd.Series(pts, dtype=float).sort_index()
                s = s[~s.index.duplicated(keep="last")]
                # Step-wise carry forward avoids artificial linear volatility dampening
                s_reindexed = s.reindex(full_date_index.union(s.index)).sort_index()
                s_step = s_reindexed.ffill().reindex(full_date_index).fillna(0.0)
                all_prices[ticker] = (
                    (s_step / aligned_usd_fx) if is_try_native_fb else s_step
                )

    if not all_prices:
        return pd.DataFrame()

    df_prices = pd.DataFrame(all_prices, index=full_date_index).ffill().fillna(0.0)

    df_history = pd.DataFrame(index=df_prices.index)
    df_history["USDTRY"] = aligned_usd_fx
    df_history["Active_Cost"] = 0.0
    df_history["Active_Value"] = 0.0
    df_history["Cum_Realized_PnL"] = 0.0
    df_history["Cum_Cash_Dividends"] = 0.0

    for ticker in transactions_dict.keys():
        if ticker not in df_prices.columns:
            continue

        txs = transactions_dict[ticker]
        has_running_state = bool(txs) and all(
            ("Running_Qty" in tx and "Running_Avg_Cost" in tx) for tx in txs
        )
        if has_running_state:
            eod_qty: dict[pd.Timestamp, float] = {}
            eod_cost: dict[pd.Timestamp, float] = {}
            for tx in txs:
                tx_dt = pd.to_datetime(tx["Date"]).tz_localize(None).normalize()
                rq = float(tx.get("Running_Qty", 0.0) or 0.0)
                if abs(rq) <= QTY_ZERO_EPS:
                    rq = 0.0
                    rc = 0.0
                else:
                    rc = float(
                        tx.get(
                            "Running_Cost",
                            rq * float(tx.get("Running_Avg_Cost", 0.0) or 0.0),
                        )
                    )
                    if abs(rc) <= MONEY_ZERO_EPS:
                        rc = 0.0
                eod_qty[tx_dt] = rq
                eod_cost[tx_dt] = rc
            s_qty = pd.Series(eod_qty, dtype=float).sort_index()
            s_cost = pd.Series(eod_cost, dtype=float).sort_index()
            union_idx = df_prices.index.union(s_qty.index).sort_values()
            daily_qty = s_qty.reindex(union_idx).ffill().fillna(0.0).reindex(df_prices.index)
            daily_cost = s_cost.reindex(union_idx).ffill().fillna(0.0).reindex(df_prices.index)
        else:
            ticker_tx = df_tx[df_tx["Ticker"] == ticker]
            daily_qty = pd.Series(0.0, index=df_prices.index)
            daily_cost = pd.Series(0.0, index=df_prices.index)

            for _, row in ticker_tx.iterrows():
                mask = df_prices.index >= row["Date"]
                if row["Action"] == "SPLIT":
                    sp_r = float(row.get("Ratio") or 1.0)
                    if sp_r > 0:
                        daily_qty[mask] = daily_qty[mask] * sp_r
                else:
                    daily_qty[mask] += row["Quantity"]
                    daily_cost[mask] += row["Total_Cost"]

            daily_qty = daily_qty.apply(lambda x: 0.0 if abs(x) <= QTY_ZERO_EPS else x)
            daily_cost = daily_cost.where(daily_qty > 0, 0.0)

        df_history["Active_Value"] += daily_qty * df_prices[ticker]
        df_history["Active_Cost"] += daily_cost

    for _, row in df_tx.iterrows():
        mask = df_history.index >= row["Date"]
        df_history.loc[mask, "Cum_Realized_PnL"] += row["Realized_Profit"]
        if row["Action"] in ("DIVIDEND", "DRIP"):
            df_history.loc[mask, "Cum_Cash_Dividends"] += row["Dividend"]

    df_history["Unrealized_PnL"] = (
        df_history["Active_Value"] - df_history["Active_Cost"]
    )
    df_history["Total_Net_Profit"] = (
        df_history["Unrealized_PnL"]
        + df_history["Cum_Realized_PnL"]
        + df_history["Cum_Cash_Dividends"]
    )

    df_history["Active_P/L (%)"] = np.where(
        df_history["Active_Cost"] > 0,
        (df_history["Unrealized_PnL"] / df_history["Active_Cost"]) * 100.0,
        0.0,
    )

    fx_map_hist: dict[str, float] = {
        dt.strftime("%Y-%m-%d"): float(val)
        for dt, val in aligned_usd_fx.items()
        if pd.notna(val) and float(val) > 0
    }
    if usd_hist is not None and not usd_hist.empty:
        for dt, val in usd_hist.items():
            if pd.notna(val) and float(val) > 0:
                fx_map_hist[pd.Timestamp(dt).strftime("%Y-%m-%d")] = float(val)

    hist_method = "WAC"
    for _tx_lst in transactions_dict.values():
        if _tx_lst and _tx_lst[0].get("Cost_Method"):
            hist_method = str(_tx_lst[0]["Cost_Method"])
            break

    txs_try_hist = run_try_accounting_engine(
        transactions_dict,
        method=hist_method,
        fx_rates=fx_map_hist,
        fallback_fx=float(aligned_usd_fx.iloc[-1])
        if not aligned_usd_fx.empty
        else DEFAULT_USD_TRY_FALLBACK,
    )

    df_history["Active_Value_TRY"] = df_history["Active_Value"] * df_history["USDTRY"]
    df_history["Active_Cost_TRY"] = 0.0
    df_history["Cum_Realized_PnL_TRY"] = 0.0
    df_history["Cum_Cash_Dividends_TRY"] = 0.0

    for ticker in transactions_dict.keys():
        if ticker not in df_prices.columns:
            continue
        t_try_txs = txs_try_hist.get(ticker, [])
        if not t_try_txs:
            continue
        eod_cost_try: dict[pd.Timestamp, float] = {}
        for tx in t_try_txs:
            tx_dt = pd.to_datetime(tx["Date"]).tz_localize(None).normalize()
            rq = float(tx.get("Running_Qty", 0.0) or 0.0)
            rc = 0.0 if abs(rq) <= QTY_ZERO_EPS else float(tx.get("Running_Cost", 0.0) or 0.0)
            if abs(rc) <= MONEY_ZERO_EPS:
                rc = 0.0
            eod_cost_try[tx_dt] = rc
        s_cost_try = pd.Series(eod_cost_try, dtype=float).sort_index()
        union_idx_try = df_prices.index.union(s_cost_try.index).sort_values()
        daily_cost_try = (
            s_cost_try.reindex(union_idx_try)
            .ffill()
            .fillna(0.0)
            .reindex(df_prices.index)
        )
        df_history["Active_Cost_TRY"] += daily_cost_try

    for _tkr, t_try_txs in txs_try_hist.items():
        for tx in t_try_txs:
            tx_dt = pd.to_datetime(tx["Date"]).tz_localize(None).normalize()
            mask = df_history.index >= tx_dt
            rp_try = float(tx.get("Realized_Profit", 0.0) or 0.0)
            if rp_try != 0.0:
                df_history.loc[mask, "Cum_Realized_PnL_TRY"] += rp_try
            if str(tx.get("Action", "")).upper() in ("DIVIDEND", "DRIP"):
                div_try = float(tx.get("Dividend", 0.0) or 0.0)
                if div_try != 0.0:
                    df_history.loc[mask, "Cum_Cash_Dividends_TRY"] += div_try

    df_history["Unrealized_PnL_TRY"] = (
        df_history["Active_Value_TRY"] - df_history["Active_Cost_TRY"]
    )
    df_history["Total_Net_Profit_TRY"] = (
        df_history["Unrealized_PnL_TRY"]
        + df_history["Cum_Realized_PnL_TRY"]
        + df_history["Cum_Cash_Dividends_TRY"]
    )

    if benchmark_ticker and b_hist is not None and not b_hist.empty:
        aligned_b = (
            b_hist.reindex(full_date_index.union(b_hist.index))
            .sort_index()
            .ffill()
            .bfill()
            .reindex(df_history.index)
        )
        if str(benchmark_ticker).upper().endswith(".IS"):
            safe_b_fx = (
                pd.to_numeric(aligned_usd_fx, errors="coerce")
                .where(lambda s: s > 0, np.nan)
                .ffill()
                .bfill()
                .fillna(DEFAULT_USD_TRY_FALLBACK)
            )
            aligned_b = aligned_b / safe_b_fx
        first_val = aligned_b.iloc[0] if not aligned_b.empty else np.nan
        if pd.notna(first_val) and np.isfinite(float(first_val)) and float(first_val) > 0:
            df_history["Benchmark (%)"] = ((aligned_b - float(first_val)) / float(first_val)) * 100.0

    return df_history


def _tefas_ohlcv_df(ticker: str, period_months: str, cache_nonce: int = 0) -> pd.DataFrame:
    s = fetch_tefas_history(ticker, period_months=period_months, cache_nonce=cache_nonce)
    if s is None or s.empty:
        return pd.DataFrame()
    return pd.DataFrame(
        {
            "Open": s.values,
            "High": s.values,
            "Low": s.values,
            "Close": s.values,
            "Volume": np.zeros(len(s), dtype=float),
        },
        index=s.index,
    )


@st.cache_data(ttl=300, max_entries=128, show_spinner=False)
def fetch_ta_history(
    ticker: str,
    period: str,
    cache_nonce: int = 0,
    is_tefas: bool = False,
) -> pd.DataFrame:
    _ = cache_nonce
    period_map = {"1mo": "1", "3mo": "3", "6mo": "6", "1y": "12", "2y": "36"}
    tefas_p = period_map.get(str(period or "1y").lower(), "12")
    if is_tefas:
        hist = _tefas_ohlcv_df(ticker, tefas_p, cache_nonce=cache_nonce)
        if hist.empty:
            raise ValueError(f"Empty TEFAS history for {ticker} ({period})")
        hist.attrs["source"] = "TEFAS"
        return hist

    try:
        hist = yf.Ticker(ticker).history(period=period)
    except Exception:
        hist = pd.DataFrame()
    if (hist is None or hist.empty) and is_tefas_code_format(ticker):
        tefas_hist = _tefas_ohlcv_df(ticker, tefas_p, cache_nonce=cache_nonce)
        if not tefas_hist.empty:
            tefas_hist.attrs["source"] = "TEFAS"
            return tefas_hist
    if hist is None or hist.empty:
        raise ValueError(f"Empty history for {ticker} ({period})")
    return hist


def _safe_float(val) -> float | None:
    try:
        if val is None or pd.isna(val):
            return None
        f = float(val)
        return f if np.isfinite(f) else None
    except (TypeError, ValueError):
        return None


@st.cache_data(ttl=900, max_entries=128, show_spinner=False)
def fetch_instrument_fundamentals(ticker: str, is_tefas: bool = False) -> dict:
    """Safely fetch optional fundamental stats (Beta, Yield, P/E, 52W) for TA snapshot strip."""
    out = {
        "beta": None,
        "dividend_yield_pct": None,
        "trailing_pe": None,
        "expense_ratio_pct": None,
        "market_cap": None,
        "fifty_two_week_high": None,
        "fifty_two_week_low": None,
        "sector": None,
        "currency": None,
    }
    if is_tefas or is_tefas_ticker(ticker):
        t_info = fetch_tefas_fund_info(ticker)
        if isinstance(t_info, dict) and t_info.get("last_price"):
            out["sector"] = t_info.get("category") or "TEFAS Fund"
            out["currency"] = "TRY"
            out["market_cap"] = t_info.get("total_value")
        return out

    try:
        info = yf.Ticker(ticker).info or {}
    except Exception:
        info = {}

    has_yf_data = isinstance(info, dict) and any(
        info.get(k) is not None
        for k in (
            "regularMarketPrice",
            "currentPrice",
            "previousClose",
            "marketCap",
            "totalAssets",
            "fiftyTwoWeekHigh",
            "fiftyTwoWeekLow",
            "sector",
            "category",
            "quoteType",
            "currency",
            "beta",
            "trailingPE",
        )
    )
    if not has_yf_data and is_tefas_code_format(ticker):
        t_info = fetch_tefas_fund_info(ticker)
        if isinstance(t_info, dict) and t_info.get("last_price"):
            out["sector"] = t_info.get("category") or "TEFAS Fund"
            out["currency"] = "TRY"
            out["market_cap"] = t_info.get("total_value")
        return out

    out["beta"] = _safe_float(info.get("beta") or info.get("beta3Year"))
    out["trailing_pe"] = _safe_float(info.get("trailingPE"))
    out["market_cap"] = _safe_float(info.get("marketCap") or info.get("totalAssets"))
    out["sector"] = info.get("sector") or info.get("category") or info.get("quoteType")
    out["currency"] = info.get("currency")

    # Normalize dividend yield across equity & ETF info fields
    div_y = _safe_float(info.get("dividendYield"))
    trail_y = _safe_float(info.get("trailingAnnualDividendYield"))
    etf_y = _safe_float(info.get("yield"))
    div_rate = _safe_float(info.get("dividendRate"))
    ref_px = _safe_float(
        info.get("currentPrice")
        or info.get("regularMarketPrice")
        or info.get("previousClose")
    )
    calc_pct = (
        (div_rate / ref_px) * 100.0
        if (div_rate is not None and ref_px is not None and div_rate > 0 and ref_px > 0)
        else None
    )
    if trail_y is not None and 0 < trail_y < 0.50:
        out["dividend_yield_pct"] = trail_y * 100.0
    elif div_y is not None:
        if calc_pct is not None and calc_pct > 0:
            out["dividend_yield_pct"] = (
                div_y * 100.0
                if abs(div_y * 100.0 - calc_pct) < abs(div_y - calc_pct)
                else div_y
            )
        else:
            out["dividend_yield_pct"] = div_y
    elif etf_y is not None:
        out["dividend_yield_pct"] = etf_y * 100.0 if 0 < etf_y < 0.25 else etf_y
    elif calc_pct is not None:
        out["dividend_yield_pct"] = calc_pct

    net_exp = _safe_float(info.get("netExpenseRatio"))
    if net_exp is not None:
        out["expense_ratio_pct"] = net_exp
    else:
        ann_exp = _safe_float(info.get("annualReportExpenseRatio"))
        if ann_exp is not None:
            out["expense_ratio_pct"] = ann_exp * 100.0 if 0 < ann_exp < 0.05 else ann_exp

    hi_52 = _safe_float(info.get("fiftyTwoWeekHigh"))
    lo_52 = _safe_float(info.get("fiftyTwoWeekLow"))
    if ticker == "GC=F":
        if hi_52 is not None:
            hi_52 /= TROY_OUNCE_TO_GRAM
        if lo_52 is not None:
            lo_52 /= TROY_OUNCE_TO_GRAM
    out["fifty_two_week_high"] = hi_52
    out["fifty_two_week_low"] = lo_52

    return out


@st.cache_data(ttl=120, max_entries=128, show_spinner=False)
def fetch_watchlist_data(
    symbols: tuple[str, ...],
    cache_nonce: int = 0,
    tefas_symbols: tuple[str, ...] = (),
) -> dict[str, dict]:
    """Fetch 6M history in a single batch for Watchlist price, 1D/1M %, RSI(14), and sparklines (supports TEFAS)."""
    _ = cache_nonce
    clean_syms = [s.strip().upper() for s in symbols if s and s.strip()]
    if not clean_syms:
        return {}

    tefas_set = {s.strip().upper() for s in (tefas_symbols or ()) if s and s.strip()}
    yf_syms = [s for s in clean_syms if s not in tefas_set]

    batch_df = pd.DataFrame()
    if yf_syms:
        try:
            batch_df = yf.download(
                yf_syms,
                period="6mo",
                group_by="ticker",
                threads=False,
                progress=False,
            )
        except Exception:
            batch_df = pd.DataFrame()

    results: dict[str, dict] = {}
    for sym in clean_syms:
        is_tefas_wl = sym in tefas_set
        sub = pd.DataFrame()
        if is_tefas_wl:
            sub = _tefas_ohlcv_df(sym, "6", cache_nonce=cache_nonce)
        else:
            sub = _extract_symbol_df(batch_df, sym, requested_symbols=yf_syms)
            if sub.empty or "Close" not in sub.columns or sub["Close"].dropna().empty:
                sub = _fetch_single_history_fallback(sym, period="6mo")
            if (sub is None or sub.empty or "Close" not in sub.columns or sub["Close"].dropna().empty) and is_tefas_code_format(sym):
                t_sub = _tefas_ohlcv_df(sym, "6", cache_nonce=cache_nonce)
                if not t_sub.empty:
                    sub = t_sub
                    is_tefas_wl = True

        if sub is None or sub.empty or "Close" not in sub.columns:
            cached = _get_last_good(_LAST_GOOD_WATCHLIST, sym)
            if cached is not None:
                results[sym] = cached
            continue

        closes = sub["Close"].dropna().astype(float)
        if closes.empty:
            cached = _get_last_good(_LAST_GOOD_WATCHLIST, sym)
            if cached is not None:
                results[sym] = cached
            continue

        divisor = TROY_OUNCE_TO_GRAM if sym == "GC=F" else 1.0
        closes = closes / divisor

        price = float(closes.iloc[-1])
        prev = float(closes.iloc[-2]) if len(closes) > 1 else price
        change_1d = ((price - prev) / prev) * 100.0 if prev > 0 else 0.0

        idx_1m = -22 if len(closes) > 21 else 0
        base_1m = float(closes.iloc[idx_1m])
        change_1m = ((price - base_1m) / base_1m) * 100.0 if base_1m > 0 else 0.0

        rsi_series = compute_rsi(closes, period=14).dropna()
        rsi_val = float(rsi_series.iloc[-1]) if not rsi_series.empty else None

        low_6m = (
            float(sub["Low"].dropna().min()) / divisor
            if "Low" in sub.columns and not sub["Low"].dropna().empty
            else float(closes.min())
        )
        high_6m = (
            float(sub["High"].dropna().max()) / divisor
            if "High" in sub.columns and not sub["High"].dropna().empty
            else float(closes.max())
        )

        entry = {
            "price": price,
            "change_1d_pct": change_1d,
            "change_1m_pct": change_1m,
            "rsi_14": rsi_val,
            "sparkline_30d": [round(float(v), 4) for v in closes.tail(30).tolist()],
            "low_6m": low_6m,
            "high_6m": high_6m,
            "currency": "₺" if (sym.endswith(".IS") or is_tefas_wl) else "$",
        }
        _set_last_good(_LAST_GOOD_WATCHLIST, sym, entry)
        results[sym] = entry

    return results


def clear_market_caches(scope: str = "portfolio") -> None:
    """Selectively clear cached market/portfolio queries by scope ('portfolio', 'live', or 'all')."""
    s = str(scope or "portfolio").strip().lower()
    if s == "portfolio":
        fetch_portfolio_data.clear()
        fetch_historical_chart_data.clear()
        fetch_usdtry_history_map.clear()
        clear_tefas_caches()
    elif s == "live":
        fetch_portfolio_data.clear()
        fetch_historical_chart_data.clear()
        fetch_usdtry_history_map.clear()
        fetch_watchlist_data.clear()
        fetch_ta_history.clear()
        clear_tefas_caches()
    elif s == "all":
        fetch_portfolio_data.clear()
        fetch_historical_chart_data.clear()
        fetch_usdtry_history_map.clear()
        fetch_watchlist_data.clear()
        fetch_ta_history.clear()
        fetch_instrument_fundamentals.clear()
        clear_tefas_caches()
    else:
        fetch_portfolio_data.clear()
        fetch_historical_chart_data.clear()
        fetch_usdtry_history_map.clear()
        clear_tefas_caches()
