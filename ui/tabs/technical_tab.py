import html
import math
import pandas as pd
import streamlit as st

from config.settings import (
    ASSET_METADATA,
    ASSET_NAMES,
    DEFAULT_USD_TRY_FALLBACK,
    NON_YF_TICKERS,
    TA_SUPPORTED_TICKERS,
)
from core.accounting import QTY_ZERO_EPS, clean_zero, run_try_accounting_engine
from core.analytics import build_ta_trade_markers
from core.formatters import PRIVACY_MASK, apply_table_styles, fmt_qty, style_pnl_cells, style_tx_type
from core.indicators import (
    classify_rsi_signal,
    compute_bollinger_bands,
    compute_ema,
    compute_macd,
    compute_rsi,
    compute_sma,
)
from services.market_data import fetch_instrument_fundamentals, fetch_ta_history
from services.tefas import is_tefas_ticker
from ui.charts import render_terminal_timeseries_chart


def _slice_period_df(df_full: pd.DataFrame, period_key: str) -> pd.DataFrame:
    if df_full.empty:
        return df_full
    end_dt = df_full.index.max()
    offset_map = {
        "1mo": pd.DateOffset(months=1),
        "3mo": pd.DateOffset(months=3),
        "6mo": pd.DateOffset(months=6),
        "1y": pd.DateOffset(years=1),
        "2y": pd.DateOffset(years=2),
    }
    off = offset_map.get(period_key)
    if off is None:
        return df_full
    cutoff = end_dt - off
    sliced = df_full[df_full.index >= cutoff]
    return sliced if len(sliced) >= 2 else df_full


def render_technical_tab(
    portfolio_transactions: dict,
    df: pd.DataFrame,
    fx_multiplier: float,
    usd_try_rate: float,
    curr_symbol: str = "$",
    privacy_mode: bool = False,
    watchlist_items: list[dict] | None = None,
    asset_metadata: dict | None = None,
    manual_tickers: set[str] | None = None,
    workspace_mode: str = "DEMO",
    cache_nonce: int = 0,
    portfolio_transactions_try: dict | None = None,
) -> None:
    """Render Tab 3: Pro Technical Analysis Terminal with Distinct BUY / DRIP / SELL Markers."""
    st.markdown("#### Live Market & Technical Analysis Terminal")

    meta_map = asset_metadata or ASSET_METADATA
    watchlist_meta_map: dict[str, dict] = {}
    for item in (watchlist_items or []):
        wtkr = str(item.get("ticker", "") or "").strip().upper()
        if not wtkr:
            continue
        w_cls = str(item.get("asset_class", "") or "").strip()
        w_is_tefas = w_cls == "TEFAS Fund"
        watchlist_meta_map[wtkr] = {
            "name": item.get("name", wtkr),
            "asset_class": w_cls,
            "native_currency": "TRY" if (w_is_tefas or wtkr.endswith(".IS")) else "USD",
            "is_manual": w_is_tefas,
        }
    effective_meta_map = {**watchlist_meta_map, **meta_map}

    excluded_manual = set(NON_YF_TICKERS) | set(manual_tickers or set())
    for k, v in effective_meta_map.items():
        if v.get("is_manual") and not is_tefas_ticker(k, v):
            excluded_manual.add(k)
    excluded_manual.add("USD_NEMA")

    def _is_ta_excluded(tkr: str) -> bool:
        if tkr == "USD_NEMA":
            return True
        if is_tefas_ticker(tkr, effective_meta_map.get(tkr)):
            return False
        return tkr in excluded_manual

    watchlist_names = {
        item["ticker"]: f"{item['ticker']} • {item['name']}"
        for item in (watchlist_items or [])
        if item.get("ticker")
    }
    ta_names = {
        **ASSET_NAMES,
        **watchlist_names,
        **{k: v.get("name", k) for k, v in meta_map.items()},
    }

    open_non_manual = []
    closed_non_manual = []
    if df is not None and not df.empty and "Ticker" in df.columns:
        for _, row in df.iterrows():
            t = str(row["Ticker"])
            if _is_ta_excluded(t):
                continue
            if row.get("Status") == "OPEN":
                open_non_manual.append(t)
            else:
                closed_non_manual.append(t)
    else:
        for t in portfolio_transactions.keys():
            if not _is_ta_excluded(t):
                open_non_manual.append(t)

    wl_non_manual = [
        item["ticker"]
        for item in (watchlist_items or [])
        if item.get("ticker") and not _is_ta_excluded(item["ticker"])
    ]
    instrument_options = list(
        dict.fromkeys(
            open_non_manual + wl_non_manual + closed_non_manual + TA_SUPPORTED_TICKERS
        )
    )

    inst_key = f"ta_inst_{workspace_mode}"
    custom_key = f"ta_custom_sym_{workspace_mode}"
    pending_ta = st.session_state.pop("_pending_ta_ticker", None)
    if pending_ta:
        clean_pend = str(pending_ta).strip().upper()
        if clean_pend:
            if clean_pend in instrument_options:
                st.session_state[inst_key] = clean_pend
                st.session_state[custom_key] = ""
            else:
                st.session_state[custom_key] = clean_pend

    c_sel1, c_cust, c_sel2, c_sel3, c_sel4 = st.columns([1.6, 1.0, 0.7, 1.15, 1.05])

    with c_sel1:
        picked_ta_ticker = st.selectbox(
            "Instrument",
            options=instrument_options,
            format_func=lambda x: ta_names.get(x, x),
            key=inst_key,
        )
    with c_cust:
        custom_symbol = (
            st.text_input(
                "Custom Symbol Search",
                placeholder="BTC-USD, AAPL, IOG",
                key=custom_key,
            )
            .strip()
            .upper()
        )
    selected_ta_ticker = custom_symbol if custom_symbol else picked_ta_ticker

    with c_sel2:
        period_labels = {
            "1mo": "1M",
            "3mo": "3M",
            "6mo": "6M",
            "1y": "1Y",
            "2y": "2Y",
        }
        ta_period = st.selectbox(
            "Timeframe",
            options=list(period_labels.keys()),
            index=3,
            format_func=lambda p: period_labels.get(p, p.upper()),
        )
    with c_sel3:
        ta_chart_type = st.radio(
            "Chart Style",
            options=["Candlestick", "Area Curve"],
            horizontal=True,
        )
    with c_sel4:
        osc_choice = st.selectbox(
            "Oscillator",
            options=["RSI (14)", "MACD (12, 26, 9)", "None"],
            index=0,
        )

    if custom_symbol:
        st.caption(f"Showing custom symbol `{selected_ta_ticker}` (clear the search box to return to dropdown).")

    show_layers = st.multiselect(
        "Overlays & Trade Markers",
        options=[
            "SMA 20",
            "EMA 50",
            "EMA 200",
            "Bollinger (20,2)",
            "Volume",
            "Avg. Cost Line",
            "My Trades (BUY/SELL)",
            "DRIP Reinvestments",
        ],
        default=[
            "SMA 20",
            "Volume",
            "Avg. Cost Line",
            "My Trades (BUY/SELL)",
            "DRIP Reinvestments",
        ],
    )

    # Fetch sufficient warm-up history so SMA/EMA/RSI/MACD start cleanly on short timeframes
    fetch_period = (
        "2y"
        if ("EMA 200" in show_layers or ta_period == "2y")
        else ("1y" if ta_period in ("1mo", "3mo", "6mo", "1y") else ta_period)
    )
    is_tefas_ta = is_tefas_ticker(
        selected_ta_ticker, effective_meta_map.get(selected_ta_ticker)
    )

    try:
        try:
            ta_full = fetch_ta_history(
                selected_ta_ticker,
                fetch_period,
                cache_nonce=cache_nonce,
                is_tefas=is_tefas_ta,
            )
        except ValueError:
            ta_full = pd.DataFrame()

        if ta_full.empty:
            st.warning(
                f"No historical chart data found for '{selected_ta_ticker}'."
            )
            return

        ta_full = ta_full.copy()
        ta_full.index = pd.to_datetime(ta_full.index).tz_localize(None).normalize()
        ta_full = ta_full[~ta_full.index.duplicated(keep="last")].sort_index()

        # Fundamentals & Snapshot Strip
        used_tefas = is_tefas_ta or (ta_full.attrs.get("source") == "TEFAS")
        fundamentals = fetch_instrument_fundamentals(selected_ta_ticker, is_tefas=used_tefas)
        fund_ccy = str(fundamentals.get("currency") or "").upper()
        safe_fx_mult = float(fx_multiplier) if (fx_multiplier and math.isfinite(float(fx_multiplier)) and float(fx_multiplier) > 0) else 1.0
        safe_usd_try = (
            float(usd_try_rate)
            if (usd_try_rate and math.isfinite(float(usd_try_rate)) and float(usd_try_rate) > 0)
            else DEFAULT_USD_TRY_FALLBACK
        )
        if selected_ta_ticker == "GC=F":
            for col in ["Open", "High", "Low", "Close"]:
                ta_full[col] = ta_full[col] / 31.1035
            unit_label = "USD / Gram"
            ta_curr_symbol = "$"
        elif (
            selected_ta_ticker.endswith(".IS")
            or used_tefas
            or effective_meta_map.get(selected_ta_ticker, {}).get("native_currency") == "TRY"
            or fund_ccy == "TRY"
        ):
            unit_label = "TRY (₺)"
            ta_curr_symbol = "₺"
        else:
            ccy_sym_map = {"USD": "$", "EUR": "€", "GBP": "£", "TRY": "₺"}
            ta_curr_symbol = ccy_sym_map.get(fund_ccy, "$")
            unit_label = f"{fund_ccy or 'USD'} ({ta_curr_symbol})"

        # Compute indicators on full warm-up series
        ta_full["SMA20"] = compute_sma(ta_full["Close"], 20)
        ta_full["EMA50"] = compute_ema(ta_full["Close"], 50)
        ta_full["EMA200"] = compute_ema(ta_full["Close"], 200)
        bb_up, _bb_mid, bb_lo = compute_bollinger_bands(ta_full["Close"], 20, 2.0)
        ta_full["BB_Upper"] = bb_up
        ta_full["BB_Lower"] = bb_lo
        ta_full["RSI14"] = compute_rsi(ta_full["Close"], 14)
        macd_l, macd_s, macd_h = compute_macd(ta_full["Close"], 12, 26, 9)
        ta_full["MACD"] = macd_l
        ta_full["MACD_Sig"] = macd_s
        ta_full["MACD_Hist"] = macd_h

        # Slice to user-selected timeframe
        ta_df = _slice_period_df(ta_full, ta_period)

        closes_clean = ta_full["Close"].dropna()
        last_close = float(closes_clean.iloc[-1])
        prev_close = float(closes_clean.iloc[-2]) if len(closes_clean) > 1 else last_close
        day_pct = ((last_close - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
        day_cls = "pos" if day_pct > 1e-4 else ("neg" if day_pct < -1e-4 else "")

        tail_252 = ta_full.tail(252)
        hi_52 = fundamentals.get("fifty_two_week_high")
        lo_52 = fundamentals.get("fifty_two_week_low")
        if hi_52 is None and "High" in tail_252.columns and not tail_252["High"].dropna().empty:
            hi_52 = float(tail_252["High"].dropna().max())
        if lo_52 is None and "Low" in tail_252.columns and not tail_252["Low"].dropna().empty:
            lo_52 = float(tail_252["Low"].dropna().min())
        if hi_52 and lo_52:
            dist_hi = ((last_close - hi_52) / hi_52) * 100.0
            range_str = f"{ta_curr_symbol}{lo_52:,.2f} – {ta_curr_symbol}{hi_52:,.2f}"
            range_sub = f"{dist_hi:+.1f}% from 52W High"
        else:
            range_str = "—"
            range_sub = "52W Range"

        rsi_clean = ta_df["RSI14"].dropna()
        latest_rsi = float(rsi_clean.iloc[-1]) if not rsi_clean.empty else None
        rsi_lbl, rsi_state = classify_rsi_signal(latest_rsi)
        rsi_val_str = f"{latest_rsi:.1f}" if latest_rsi is not None else "—"
        rsi_cls = "pos" if rsi_state == "pos" else ("neg" if rsi_state == "neg" else "")

        beta_val = fundamentals.get("beta")
        div_val = fundamentals.get("dividend_yield_pct")
        pe_val = fundamentals.get("trailing_pe")
        beta_str = f"{beta_val:.2f}" if beta_val is not None else "—"
        div_str = f"{div_val:.2f}%" if div_val is not None else "—"
        pe_str = f"P/E {pe_val:.1f}" if pe_val is not None else (fundamentals.get("sector") or "Market Data")

        # Open position lookup in chart's native currency (do NOT mislabel USD cost as EUR/GBP)
        open_match = (
            df[(df["Ticker"] == selected_ta_ticker) & (df["Status"] == "OPEN")]
            if df is not None and not df.empty
            else pd.DataFrame()
        )
        ta_avg_cost = None
        ta_avg_cost_line_compatible = ta_curr_symbol in ("$", "₺")
        if not open_match.empty:
            pos_row = open_match.iloc[0]
            tkr_txs = portfolio_transactions.get(selected_ta_ticker, [])
            if ta_curr_symbol == "₺":
                if (
                    portfolio_transactions_try is not None
                    and portfolio_transactions_try.get(selected_ta_ticker)
                ):
                    ta_avg_cost = float(
                        portfolio_transactions_try[selected_ta_ticker][-1].get(
                            "Running_Avg_Cost", 0.0
                        )
                        or 0.0
                    )
                elif tkr_txs:
                    from services.market_data import fetch_usdtry_history_map

                    ta_method = str(tkr_txs[0].get("Cost_Method", "WAC"))
                    earliest_dt = min(
                        (
                            str(tx.get("Date", "")).strip()
                            for tx in tkr_txs
                            if tx.get("Date")
                        ),
                        default="",
                    )
                    fx_hist_ta = (
                        fetch_usdtry_history_map(earliest_dt, cache_nonce=cache_nonce)
                        if earliest_dt
                        else {}
                    )
                    ta_try_fb = run_try_accounting_engine(
                        {selected_ta_ticker: tkr_txs},
                        method=ta_method,
                        fx_rates=fx_hist_ta,
                        fallback_fx=safe_usd_try,
                    ).get(selected_ta_ticker, [])
                    ta_avg_cost = (
                        float(ta_try_fb[-1].get("Running_Avg_Cost", 0.0) or 0.0)
                        if ta_try_fb
                        else 0.0
                    )
                else:
                    avg_usd = float(pos_row["Avg. Cost"]) / safe_fx_mult
                    ta_avg_cost = avg_usd * safe_usd_try
            else:
                if tkr_txs and "Running_Avg_Cost" in tkr_txs[-1]:
                    ta_avg_cost = float(tkr_txs[-1].get("Running_Avg_Cost", 0.0) or 0.0)
                else:
                    ta_avg_cost = float(pos_row["Avg. Cost"]) / safe_fx_mult
            if (
                ta_avg_cost_line_compatible
                and ta_avg_cost is not None
                and ta_avg_cost > 0
                and last_close > 0
            ):
                unreal_pct = ((last_close - ta_avg_cost) / ta_avg_cost) * 100.0
            else:
                unreal_pct = float(pos_row["Unrealized P/L (%)"])
            pos_cls = "pos" if unreal_pct > 1e-4 else ("neg" if unreal_pct < -1e-4 else "")
            if privacy_mode:
                pos_val_str = f"OPEN • {unreal_pct:+.2f}%"
                pos_sub_str = "Avg Cost: •••••"
            elif ta_avg_cost_line_compatible:
                pos_val_str = f"OPEN • {unreal_pct:+.2f}%"
                pos_sub_str = f"Avg Cost: {ta_curr_symbol}{ta_avg_cost:,.2f}"
            else:
                pos_val_str = f"OPEN • {unreal_pct:+.2f}%"
                pos_sub_str = f"Avg Cost: ${ta_avg_cost:,.2f} (USD)"
        elif selected_ta_ticker in portfolio_transactions:
            pos_cls = ""
            pos_val_str = "CLOSED"
            pos_sub_str = f"{len(portfolio_transactions[selected_ta_ticker])} historical entries"
        else:
            pos_cls = ""
            pos_val_str = "MARKET"
            pos_sub_str = "Not held in portfolio"

        fund_strip_html = "".join(
            [
                '<div class="fund-strip">',
                f'<div class="fund-item"><span class="fund-lbl">Last Price</span><span class="fund-val {day_cls}">{ta_curr_symbol}{last_close:,.2f}</span><span class="fund-sub">{day_pct:+.2f}% (1D)</span></div>',
                f'<div class="fund-item"><span class="fund-lbl">52W Range</span><span class="fund-val">{range_str}</span><span class="fund-sub">{range_sub}</span></div>',
                f'<div class="fund-item"><span class="fund-lbl">RSI (14)</span><span class="fund-val {rsi_cls}">{rsi_val_str}</span><span class="fund-sub">{rsi_lbl}</span></div>',
                f'<div class="fund-item"><span class="fund-lbl">Beta / Div Yield</span><span class="fund-val">{beta_str} / {div_str}</span><span class="fund-sub">{html.escape(str(pe_str))}</span></div>',
                f'<div class="fund-item"><span class="fund-lbl">Portfolio Status</span><span class="fund-val {pos_cls}">{pos_val_str}</span><span class="fund-sub">{html.escape(pos_sub_str)}</span></div>',
                "</div>",
            ]
        )
        st.markdown(fund_strip_html, unsafe_allow_html=True)

        # Build main series (use clean Area Curve for TEFAS daily single-NAV points)
        is_candle = (ta_chart_type == "Candlestick") and not (
            used_tefas
            and {"High", "Low"}.issubset(ta_df.columns)
            and bool((ta_df["High"] == ta_df["Low"]).all())
        )
        if is_candle:
            ohlc_clean = ta_df.dropna(subset=["Open", "High", "Low", "Close"])
            ta_series_data = [
                {
                    "time": dt.strftime("%Y-%m-%d"),
                    "open": float(row["Open"]),
                    "high": float(row["High"]),
                    "low": float(row["Low"]),
                    "close": float(row["Close"]),
                }
                for dt, row in ohlc_clean.iterrows()
            ]
        else:
            close_clean = ta_df["Close"].dropna()
            ta_series_data = [
                {"time": dt.strftime("%Y-%m-%d"), "value": float(val)}
                for dt, val in close_clean.items()
            ]

        # Build technical overlays
        ta_overlays = []
        if "SMA 20" in show_layers:
            s = ta_df["SMA20"].dropna()
            if not s.empty:
                ta_overlays.append(
                    {
                        "name": "SMA 20",
                        "data": [{"time": dt.strftime("%Y-%m-%d"), "value": float(v)} for dt, v in s.items()],
                        "color": "#FFAB00",
                        "line_style": "solid",
                        "line_type": "curved",
                        "line_width": 1.6,
                        "role": "overlay",
                    }
                )
        if "EMA 50" in show_layers:
            s = ta_df["EMA50"].dropna()
            if not s.empty:
                ta_overlays.append(
                    {
                        "name": "EMA 50",
                        "data": [{"time": dt.strftime("%Y-%m-%d"), "value": float(v)} for dt, v in s.items()],
                        "color": "#00B0FF",
                        "line_style": "solid",
                        "line_type": "curved",
                        "line_width": 1.6,
                        "role": "overlay",
                    }
                )
        if "EMA 200" in show_layers:
            s = ta_df["EMA200"].dropna()
            if not s.empty:
                ta_overlays.append(
                    {
                        "name": "EMA 200",
                        "data": [{"time": dt.strftime("%Y-%m-%d"), "value": float(v)} for dt, v in s.items()],
                        "color": "#F97316",
                        "line_style": "solid",
                        "line_type": "curved",
                        "line_width": 1.8,
                        "role": "overlay",
                    }
                )
        if "Bollinger (20,2)" in show_layers:
            s_up = ta_df["BB_Upper"].dropna()
            s_lo = ta_df["BB_Lower"].dropna()
            if not s_up.empty and not s_lo.empty:
                ta_overlays.append(
                    {
                        "name": "BB Upper",
                        "data": [{"time": dt.strftime("%Y-%m-%d"), "value": float(v)} for dt, v in s_up.items()],
                        "color": "#64748B",
                        "line_style": "dotted",
                        "line_type": "curved",
                        "line_width": 1.2,
                        "role": "overlay",
                    }
                )
                ta_overlays.append(
                    {
                        "name": "BB Lower",
                        "data": [{"time": dt.strftime("%Y-%m-%d"), "value": float(v)} for dt, v in s_lo.items()],
                        "color": "#64748B",
                        "line_style": "dotted",
                        "line_type": "curved",
                        "line_width": 1.2,
                        "role": "overlay",
                    }
                )

        # Volume Histogram
        volume_data = []
        if "Volume" in show_layers and "Volume" in ta_df.columns:
            vol_df = ta_df.dropna(subset=["Volume", "Open", "Close"])
            for dt, row in vol_df.iterrows():
                vol_val = float(row["Volume"])
                if vol_val <= 0:
                    continue
                col = (
                    "rgba(0, 230, 118, 0.38)"
                    if float(row["Close"]) >= float(row["Open"])
                    else "rgba(255, 59, 105, 0.38)"
                )
                volume_data.append(
                    {
                        "time": dt.strftime("%Y-%m-%d"),
                        "value": vol_val,
                        "color": col,
                    }
                )

        # Horizontal Avg. Cost Price Line (hidden in Privacy Mode)
        price_lines = []
        if (
            "Avg. Cost Line" in show_layers
            and ta_avg_cost is not None
            and ta_avg_cost > 0
            and ta_avg_cost_line_compatible
            and not privacy_mode
        ):
            price_lines.append(
                {
                    "price": round(ta_avg_cost, 4),
                    "color": "#FFAB00",
                    "title": "AVG COST",
                    "line_style": "dashed",
                    "line_width": 1.5,
                }
            )

        # Distinct BUY / DRIP / SELL markers
        ta_markers = []
        if selected_ta_ticker in portfolio_transactions and not ta_df.empty:
            ta_markers = build_ta_trade_markers(
                portfolio_transactions[selected_ta_ticker],
                ta_df.index,
                show_buy_sell=("My Trades (BUY/SELL)" in show_layers),
                show_drip=("DRIP Reinvestments" in show_layers),
            )

        # Synchronized bottom oscillator
        osc_payload = None
        if osc_choice == "RSI (14)":
            rsi_pts = [
                {"time": dt.strftime("%Y-%m-%d"), "value": float(v)}
                for dt, v in ta_df["RSI14"].dropna().items()
            ]
            if len(rsi_pts) >= 2:
                osc_payload = {
                    "type": "rsi",
                    "title": "RSI (14)",
                    "data": rsi_pts,
                    "overbought": 70.0,
                    "oversold": 30.0,
                }
        elif osc_choice == "MACD (12, 26, 9)":
            macd_pts = [
                {"time": dt.strftime("%Y-%m-%d"), "value": float(v)}
                for dt, v in ta_df["MACD"].dropna().items()
            ]
            sig_pts = [
                {"time": dt.strftime("%Y-%m-%d"), "value": float(v)}
                for dt, v in ta_df["MACD_Sig"].dropna().items()
            ]
            hist_pts = [
                {
                    "time": dt.strftime("%Y-%m-%d"),
                    "value": float(v),
                    "color": "rgba(0, 230, 118, 0.65)"
                    if float(v) >= 0
                    else "rgba(255, 59, 105, 0.65)",
                }
                for dt, v in ta_df["MACD_Hist"].dropna().items()
            ]
            if len(macd_pts) >= 2:
                osc_payload = {
                    "type": "macd",
                    "title": "MACD (12, 26, 9)",
                    "macd": macd_pts,
                    "signal": sig_pts,
                    "histogram": hist_pts,
                }

        render_terminal_timeseries_chart(
            title=ta_names.get(selected_ta_ticker, selected_ta_ticker),
            subtitle=f"{unit_label} • Period: {period_labels.get(ta_period, ta_period.upper())}",
            series_data=ta_series_data,
            chart_type="candlestick" if is_candle else "area",
            currency_symbol=ta_curr_symbol,
            signed_value=False,
            primary_name=selected_ta_ticker,
            secondary_series=ta_overlays,
            markers=ta_markers,
            volume_data=volume_data,
            price_lines=price_lines,
            oscillator=osc_payload,
            show_timeframes=False,
            privacy_mode=False,
            height=660 if osc_payload else 520,
        )

        # Collapsible per-instrument Execution & DRIP Log
        if selected_ta_ticker in portfolio_transactions:
            txs = portfolio_transactions[selected_ta_ticker]
            use_try_log = (
                curr_symbol == "₺"
                and portfolio_transactions_try is not None
                and selected_ta_ticker in portfolio_transactions_try
            )
            log_txs = (
                portfolio_transactions_try[selected_ta_ticker]
                if use_try_log and portfolio_transactions_try is not None
                else txs
            )
            log_mult = 1.0 if use_try_log else fx_multiplier
            with st.expander(
                f"Instrument Execution & DRIP History ({len(txs)} entries)",
                expanded=False,
            ):
                avg_col = f"Post-Trade Avg. Cost ({curr_symbol})"
                pnl_col = f"Realized P/L ({curr_symbol})"
                div_col = f"Dividend / DRIP ({curr_symbol})"
                log_rows = []
                for tx in reversed(log_txs):
                    act = str(tx.get("Action", "BUY")).upper()
                    if act == "DRIP":
                        act_lbl = "DRIP (DIV REINVEST)"
                    elif act == "DIVIDEND":
                        act_lbl = "DIVIDEND (CASH)"
                    elif act == "SPLIT":
                        ratio_v = float(tx.get("Ratio", 1.0) or 1.0)
                        act_lbl = f"SPLIT ({ratio_v:g}x)"
                    else:
                        act_lbl = act

                    qty_v = clean_zero(float(tx.get("Quantity", 0.0)), eps=QTY_ZERO_EPS)
                    avg_v = clean_zero(
                        float(tx.get("Running_Avg_Cost", 0.0)) * log_mult
                    )
                    pnl_v = clean_zero(
                        float(tx.get("Realized_Profit", 0.0)) * log_mult
                    )
                    div_v = clean_zero(float(tx.get("Dividend", 0.0)) * log_mult)

                    log_rows.append(
                        {
                            "Date": tx["Date"],
                            "Action": act_lbl,
                            "Quantity": PRIVACY_MASK if privacy_mode else qty_v,
                            avg_col: PRIVACY_MASK if privacy_mode else avg_v,
                            pnl_col: PRIVACY_MASK if privacy_mode else pnl_v,
                            div_col: PRIVACY_MASK if privacy_mode else div_v,
                            "Note": PRIVACY_MASK if privacy_mode else tx.get("Note", ""),
                        }
                    )
                df_inst_log = pd.DataFrame(log_rows)
                style_rules = [(style_tx_type, ["Action"])]
                if not privacy_mode:
                    style_rules.append((style_pnl_cells, [pnl_col]))
                styled_inst = apply_table_styles(df_inst_log, style_rules)
                if not privacy_mode and "Quantity" in df_inst_log.columns:
                    styled_inst = styled_inst.format(
                        {
                            "Quantity": lambda v: fmt_qty(v)
                            if isinstance(v, (int, float)) and not isinstance(v, bool)
                            else v
                        }
                    )
                st.dataframe(styled_inst, use_container_width=True, hide_index=True)

    except Exception as exc:
        st.error(f"Error loading technical analysis chart: {str(exc)}")
