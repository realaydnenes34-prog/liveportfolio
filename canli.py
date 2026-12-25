from datetime import datetime
import os
from pathlib import Path
import sys
import threading
import types
import pandas as pd
import streamlit as st

_LOCAL_ROOT = Path(__file__).resolve().parent
_LOCAL_PKG_PREFIXES = ("config", "core", "data", "services", "ui")
_MTIME_SENTINEL_KEY = "_liveportfolio_module_mtimes"
_RELOAD_LOCK_HOLDER_KEY = "_liveportfolio_reload_lock_holder"


def _is_local_module(name: str, mod) -> bool:
    if mod is None:
        return False
    if not any(name == p or name.startswith(f"{p}.") for p in _LOCAL_PKG_PREFIXES):
        return False
    mod_file = getattr(mod, "__file__", None)
    if not mod_file:
        return True
    try:
        return Path(mod_file).resolve().is_relative_to(_LOCAL_ROOT)
    except (OSError, ValueError):
        return False


def _get_reload_lock() -> threading.RLock:
    holder = sys.modules.setdefault(
        _RELOAD_LOCK_HOLDER_KEY, types.SimpleNamespace(lock=threading.RLock())
    )
    lock = getattr(holder, "lock", None)
    if lock is None:
        lock = threading.RLock()
        holder.lock = lock
    return lock


def _get_mtime_registry() -> dict[str, float]:
    sentinel = sys.modules.setdefault(
        _MTIME_SENTINEL_KEY, types.SimpleNamespace(mtimes={})
    )
    mtimes = getattr(sentinel, "mtimes", None)
    if not isinstance(mtimes, dict):
        mtimes = {}
        sentinel.mtimes = mtimes
    return mtimes


def _evict_local_modules() -> None:
    with _get_reload_lock():
        for mod_name in [
            n for n, m in list(sys.modules.items()) if _is_local_module(n, m)
        ]:
            sys.modules.pop(mod_name, None)
        _get_mtime_registry().clear()


def _evict_if_local_modules_changed() -> bool:
    with _get_reload_lock():
        registry = _get_mtime_registry()
        if not registry:
            return False
        for mod_name, prev_mtime in list(registry.items()):
            mod = sys.modules.get(mod_name)
            mod_file = getattr(mod, "__file__", None) if mod is not None else None
            if mod is None or not mod_file:
                continue
            try:
                cur_mtime = os.path.getmtime(mod_file)
            except OSError:
                _evict_local_modules()
                return True
            if abs(cur_mtime - prev_mtime) > 1e-6:
                _evict_local_modules()
                return True
        return False


def _record_local_module_mtimes() -> None:
    with _get_reload_lock():
        registry = _get_mtime_registry()
        for mod_name, mod in list(sys.modules.items()):
            if not _is_local_module(mod_name, mod):
                continue
            mod_file = getattr(mod, "__file__", None)
            if not mod_file:
                continue
            try:
                registry[mod_name] = os.path.getmtime(mod_file)
            except OSError:
                continue


with _get_reload_lock():
    _evict_if_local_modules_changed()

    for _import_attempt in range(2):
        try:
            from config.settings import (
                ASSET_NAMES,
                BENCHMARK_OPTIONS,
                DEFAULT_WATCHLIST,
                NON_YF_TICKERS,
                RISK_FREE_RATE,
                RISK_FREE_RATE_TRY,
                TZ_TR,
            )
            from core.accounting import (
                clean_zero,
                run_accounting_engine,
                run_try_accounting_engine,
            )
            from core.analytics import compute_trade_scorecard, compute_twr_and_risk, compute_xirr
            from core.market_hours import get_market_statuses
            from core.rebalance import compute_cash_balances
            from data.demo_data import build_demo_portfolio_store
            from data.store import build_merged_asset_metadata, export_store_json_bytes
            from services.market_data import (
                fetch_historical_chart_data,
                fetch_portfolio_data,
                fetch_usdtry_history_map,
            )
            from services.workspace import (
                authenticate_passcode,
                get_passcode_lockout_remaining,
                is_passcode_configured,
                load_personal_workspace_store,
                persist_workspace_store,
            )
            from ui.header import render_kpi_strip, render_sidebar, render_ticker_bar
            from ui.styles import inject_global_styles
            from ui.tabs import (
                render_cash_rebalance_tab,
                render_ledger_tab,
                render_performance_tab,
                render_portfolio_tab,
                render_simulator_tab,
                render_tax_passive_tab,
                render_technical_tab,
                render_watchlist_tab,
            )
            break
        except (ImportError, KeyError, RuntimeError) as _imp_exc:
            if _import_attempt == 0 and (
                isinstance(_imp_exc, (ImportError, KeyError))
                or "deadlock" in str(_imp_exc).lower()
                or type(_imp_exc).__name__ == "_DeadlockError"
            ):
                _evict_local_modules()
                continue
            raise

    _record_local_module_mtimes()

NAV_SECTIONS = [
    "PORTFOLIO",
    "PERFORMANCE",
    "MARKETS & TA",
    "CASH & REBALANCE",
    "TAX & INCOME",
    "TRADES & REPORTS",
]

EMPTY_PORTFOLIO_COLUMNS = [
    "Ticker",
    "Asset",
    "Asset Class",
    "Status",
    "Weight (%)",
    "Quantity",
    "Avg. Cost",
    "Current Price",
    "Daily Change (%)",
    "Daily P/L",
    "Total Cost",
    "Current Value",
    "Unrealized P/L",
    "Unrealized P/L (%)",
    "Realized P/L",
    "Dividends",
    "Fees & Tax",
    "Total Net Return",
    "Total ROI (%)",
    "52W Low",
    "52W High",
    "52W Pos (%)",
    "Sparkline",
]


def _queue_navigation(
    section: str, sub_nav: str | None = None, ticker: str | None = None
) -> None:
    """Queue a deferred cross-tab jump applied safely before navigation controls render."""
    st.session_state["_pending_nav"] = {
        "section": section,
        "sub_nav": sub_nav,
        "ticker": str(ticker).strip().upper() if ticker else None,
    }


def _render_nav_pills(
    options: list[str],
    key: str,
    format_func=None,
    label: str = "Navigation",
) -> str:
    """Render a persistent single-select segmented navigation bar with radio fallback."""
    backup_key = f"_nav_last_{key}"
    if (
        backup_key not in st.session_state
        or st.session_state[backup_key] not in options
    ):
        st.session_state[backup_key] = options[0]

    if hasattr(st, "segmented_control"):

        def _guard_non_empty() -> None:
            cur = st.session_state.get(key)
            if cur is None or cur not in options:
                st.session_state[key] = st.session_state[backup_key]
            else:
                st.session_state[backup_key] = cur

        if key not in st.session_state or st.session_state[key] not in options:
            st.session_state[key] = st.session_state[backup_key]

        picked = st.segmented_control(
            label,
            options=options,
            format_func=format_func or (lambda x: x),
            key=key,
            label_visibility="collapsed",
            on_change=_guard_non_empty,
        )
        return picked if picked in options else st.session_state[backup_key]

    return st.radio(
        label,
        options=options,
        horizontal=True,
        format_func=format_func or (lambda x: x),
        key=f"{key}_radio",
        label_visibility="collapsed",
    )


def _build_display_df(
    results_list: list[dict],
    fx_mult: float,
    portfolio_transactions_try: dict | None = None,
    prev_fx_mult: float | None = None,
) -> pd.DataFrame:
    if not results_list:
        return pd.DataFrame(columns=EMPTY_PORTFOLIO_COLUMNS)

    df_out = pd.DataFrame(results_list)
    has_prev_px_col = "_prev_price_usd" in df_out.columns
    has_daily_meta = "_daily_base_usd" in df_out.columns and "_prev_qty" in df_out.columns
    internal_cols = [c for c in df_out.columns if str(c).startswith("_")]

    prev_vals_usd: dict = {}
    prev_pxs_usd: dict = {}
    prev_qtys: dict = {}
    daily_bases_usd: dict = {}
    today_flows_usd: dict = {}
    has_activity_flags: dict = {}
    avg_cost_fallback_flags: dict = {}
    exchange_todays: dict = {}
    low_52w_try_map: dict = {}
    high_52w_try_map: dict = {}
    spark_try_map: dict = {}
    for r_idx, r_data in df_out.iterrows():
        st_lbl = str(r_data.get("Status", ""))
        avg_cost_fallback_flags[r_idx] = bool(r_data.get("_is_avg_cost_fallback", False))
        exchange_todays[r_idx] = str(r_data.get("_exchange_today", "") or "").strip()
        if "_low_52w_try" in df_out.columns and pd.notna(r_data.get("_low_52w_try")):
            low_52w_try_map[r_idx] = float(r_data.get("_low_52w_try"))
        if "_high_52w_try" in df_out.columns and pd.notna(r_data.get("_high_52w_try")):
            high_52w_try_map[r_idx] = float(r_data.get("_high_52w_try"))
        if "_sparkline_try" in df_out.columns and isinstance(r_data.get("_sparkline_try"), list):
            spark_try_map[r_idx] = list(r_data.get("_sparkline_try"))
        if has_daily_meta:
            p_qty = float(r_data.get("_prev_qty", 0.0) or 0.0)
            p_px = float(r_data.get("_prev_price_usd", 0.0) or 0.0)
            t_buys = float(r_data.get("_today_buys_usd", 0.0) or 0.0)
            t_sells = float(r_data.get("_today_sells_usd", 0.0) or 0.0)
            t_divs = float(r_data.get("_today_divs_usd", 0.0) or 0.0)
            prev_vals_usd[r_idx] = p_qty * p_px
            prev_pxs_usd[r_idx] = p_px
            prev_qtys[r_idx] = p_qty
            daily_bases_usd[r_idx] = float(r_data.get("_daily_base_usd", 0.0) or 0.0)
            today_flows_usd[r_idx] = (t_buys, t_sells, t_divs)
            has_activity_flags[r_idx] = bool(r_data.get("_has_same_day_activity", False))
        elif st_lbl == "OPEN":
            if has_prev_px_col and pd.notna(r_data.get("_prev_price_usd")):
                p_px_raw = float(r_data.get("_prev_price_usd") or 0.0)
                p_val = float(r_data.get("Quantity", 0.0) or 0.0) * p_px_raw
                prev_pxs_usd[r_idx] = p_px_raw
            else:
                p_val = float(r_data.get("Current Value", 0.0) or 0.0) - float(
                    r_data.get("Daily P/L", 0.0) or 0.0
                )
            prev_vals_usd[r_idx] = p_val
            prev_qtys[r_idx] = float(r_data.get("Quantity", 0.0) or 0.0)
            daily_bases_usd[r_idx] = p_val
            today_flows_usd[r_idx] = (0.0, 0.0, 0.0)
            has_activity_flags[r_idx] = False

    money_cols = [
        "Avg. Cost",
        "Current Price",
        "Daily P/L",
        "Total Cost",
        "Current Value",
        "Unrealized P/L",
        "Realized P/L",
        "Dividends",
        "Fees & Tax",
        "Total Net Return",
    ]
    for col in money_cols:
        df_out[col] = (df_out[col] * fx_mult).apply(clean_zero)

    total_daily_base_disp = 0.0
    if prev_vals_usd and prev_fx_mult is not None and prev_fx_mult > 0 and fx_mult != 1.0:
        p_fx = float(prev_fx_mult)
        for r_idx, p_usd in prev_vals_usd.items():
            row_status = str(df_out.at[r_idx, "Status"])
            row_tkr = str(df_out.at[r_idx, "Ticker"]).strip().upper()
            if row_status == "PASSIVE INCOME" or row_tkr == "USD_NEMA":
                df_out.at[r_idx, "Daily P/L"] = 0.0
                df_out.at[r_idx, "Daily Change (%)"] = 0.0
                continue
            cur_val_try = float(df_out.at[r_idx, "Current Value"])
            prev_val_try = p_usd * p_fx
            t_buys, t_sells, t_divs = today_flows_usd.get(r_idx, (0.0, 0.0, 0.0))
            has_flow = (
                has_activity_flags.get(r_idx, False)
                or (t_buys > 0.0)
                or (t_sells != 0.0)
                or (t_divs != 0.0)
            )
            if has_flow:
                if (
                    row_status == "CLOSED"
                    and prev_qtys.get(r_idx, 0.0) > 1e-9
                    and prev_pxs_usd.get(r_idx, 0.0) <= 0.0
                    and t_buys <= 0.0
                ):
                    df_out.at[r_idx, "Daily P/L"] = 0.0
                    continue
                buys_try = t_buys * fx_mult
                sells_try = t_sells * fx_mult
                divs_try = t_divs * fx_mult
                if (
                    portfolio_transactions_try is not None
                    and row_tkr in portfolio_transactions_try
                ):
                    today_s = exchange_todays.get(r_idx)
                    if not today_s:
                        from core.market_hours import get_exchange_today
                        today_s = get_exchange_today(row_tkr).strftime("%Y-%m-%d")
                    b_ex = s_ex = d_ex = 0.0
                    matched_try_today = False
                    for tx_tr in portfolio_transactions_try.get(row_tkr, []):
                        if str(tx_tr.get("Date", "")).strip()[:10] < today_s:
                            continue
                        act_tr = str(tx_tr.get("Action", "")).strip().upper()
                        if act_tr == "BUY":
                            b_ex += abs(float(tx_tr.get("Total_Cost", 0.0) or 0.0))
                            matched_try_today = True
                        elif act_tr == "SELL":
                            if tx_tr.get("Net_Proceeds") is not None:
                                s_ex += float(tx_tr["Net_Proceeds"])
                            else:
                                s_ex += abs(float(tx_tr.get("Total_Cost", 0.0) or 0.0)) + float(
                                    tx_tr.get("Realized_Profit", 0.0) or 0.0
                                )
                            matched_try_today = True
                        elif act_tr == "DIVIDEND":
                            d_ex += float(tx_tr.get("Dividend", 0.0) or 0.0)
                            matched_try_today = True
                        elif act_tr == "DRIP":
                            matched_try_today = True
                    if matched_try_today:
                        buys_try, sells_try, divs_try = b_ex, s_ex, d_ex
                daily_pnl_try = clean_zero(
                    (cur_val_try - prev_val_try) - buys_try + sells_try + divs_try
                )
                total_daily_base_disp += prev_val_try + buys_try
                df_out.at[r_idx, "Daily P/L"] = daily_pnl_try
                if (
                    row_status == "OPEN"
                    and prev_pxs_usd.get(r_idx, 0.0) > 0.0
                    and not avg_cost_fallback_flags.get(r_idx, False)
                ):
                    prev_px_try = prev_pxs_usd[r_idx] * p_fx
                    cur_px_try = float(df_out.at[r_idx, "Current Price"])
                    df_out.at[r_idx, "Daily Change (%)"] = (
                        clean_zero(((cur_px_try - prev_px_try) / prev_px_try) * 100.0)
                        if prev_px_try > 0
                        else 0.0
                    )
            elif row_status == "OPEN":
                if avg_cost_fallback_flags.get(r_idx, False):
                    df_out.at[r_idx, "Daily P/L"] = 0.0
                    df_out.at[r_idx, "Daily Change (%)"] = 0.0
                    continue
                daily_pnl_try = clean_zero(cur_val_try - prev_val_try)
                daily_chg_try = (
                    clean_zero(((cur_val_try - prev_val_try) / prev_val_try) * 100.0)
                    if prev_val_try > 0
                    else 0.0
                )
                total_daily_base_disp += prev_val_try
                df_out.at[r_idx, "Daily P/L"] = daily_pnl_try
                df_out.at[r_idx, "Daily Change (%)"] = daily_chg_try
    else:
        total_daily_base_disp = sum(
            v * fx_mult for v in daily_bases_usd.values() if v > 0
        )

    if internal_cols:
        df_out = df_out.drop(columns=internal_cols)

    for col in ["52W Low", "52W High"]:
        df_out[col] = df_out[col].apply(
            lambda v: clean_zero(v * fx_mult)
            if v is not None and pd.notna(v)
            else None
        )

    if fx_mult != 1.0:
        df_out["Sparkline"] = df_out["Sparkline"].apply(
            lambda arr: [round(x * fx_mult, 4) for x in arr]
            if isinstance(arr, list)
            else None
        )
        for r_idx in df_out.index:
            has_try_range = False
            if r_idx in low_52w_try_map:
                df_out.at[r_idx, "52W Low"] = clean_zero(low_52w_try_map[r_idx])
                has_try_range = True
            if r_idx in high_52w_try_map:
                df_out.at[r_idx, "52W High"] = clean_zero(high_52w_try_map[r_idx])
                has_try_range = True
            if r_idx in spark_try_map:
                df_out.at[r_idx, "Sparkline"] = spark_try_map[r_idx]
            if has_try_range:
                lo_t = df_out.at[r_idx, "52W Low"]
                hi_t = df_out.at[r_idx, "52W High"]
                px_t = float(df_out.at[r_idx, "Current Price"] or 0.0)
                if (
                    lo_t is not None
                    and hi_t is not None
                    and pd.notna(lo_t)
                    and pd.notna(hi_t)
                    and float(hi_t) > float(lo_t)
                ):
                    df_out.at[r_idx, "52W Pos (%)"] = round(
                        max(
                            0.0,
                            min(
                                100.0,
                                ((px_t - float(lo_t)) / (float(hi_t) - float(lo_t)))
                                * 100.0,
                            ),
                        ),
                        2,
                    )

    if portfolio_transactions_try is not None:
        adjusted_current_val = False
        for row_idx, row in df_out.iterrows():
            tkr = str(row["Ticker"])
            try_txs = portfolio_transactions_try.get(tkr)
            if not try_txs:
                continue
            if "Running_Qty" in try_txs[-1] and "Running_Cost" in try_txs[-1]:
                total_qty = float(try_txs[-1]["Running_Qty"])
                total_cost_try = float(try_txs[-1]["Running_Cost"])
            else:
                total_qty = sum(float(tx.get("Quantity", 0.0) or 0.0) for tx in try_txs)
                total_cost_try = sum(float(tx.get("Total_Cost", 0.0) or 0.0) for tx in try_txs)

            total_invested_buy_try = sum(
                float(tx.get("Total_Cost", 0.0) or 0.0)
                for tx in try_txs
                if str(tx.get("Action", "")).upper() == "BUY"
                and float(tx.get("Total_Cost", 0.0) or 0.0) > 0
            )
            total_invested_try = (
                total_invested_buy_try
                if total_invested_buy_try > 0
                else sum(
                    float(tx.get("Total_Cost", 0.0) or 0.0)
                    for tx in try_txs
                    if float(tx.get("Total_Cost", 0.0) or 0.0) > 0
                )
            )
            realized_try = sum(
                float(tx.get("Realized_Profit", 0.0) or 0.0) for tx in try_txs
            )
            dividends_try = sum(
                float(tx.get("Dividend", 0.0) or 0.0) for tx in try_txs
            )
            fees_try = sum(float(tx.get("Fee", 0.0) or 0.0) for tx in try_txs)

            is_open = str(row.get("Status", "")) == "OPEN" and abs(total_qty) > 1e-9
            if not is_open:
                total_cost_try = 0.0
                avg_cost_try = 0.0
                unreal_try = 0.0
                unreal_pct_try = 0.0
                net_ret_try = clean_zero(realized_try + dividends_try)
            else:
                avg_cost_try = total_cost_try / total_qty if total_qty > 0 else 0.0
                if avg_cost_fallback_flags.get(row_idx, False):
                    df_out.at[row_idx, "Current Price"] = clean_zero(avg_cost_try)
                    df_out.at[row_idx, "Current Value"] = clean_zero(total_cost_try)
                    df_out.at[row_idx, "Daily P/L"] = 0.0
                    df_out.at[row_idx, "Daily Change (%)"] = 0.0
                    unreal_try = 0.0
                    unreal_pct_try = 0.0
                    net_ret_try = clean_zero(realized_try + dividends_try)
                    adjusted_current_val = True
                else:
                    cur_val_try = float(df_out.at[row_idx, "Current Value"])
                    unreal_try = clean_zero(cur_val_try - total_cost_try)
                    unreal_pct_try = clean_zero(
                        (unreal_try / total_cost_try) * 100.0
                        if total_cost_try > 0
                        else 0.0
                    )
                    net_ret_try = clean_zero(unreal_try + realized_try + dividends_try)

            roi_pct_try = clean_zero(
                (net_ret_try / total_invested_try) * 100.0
                if total_invested_try > 0
                else 0.0
            )

            df_out.at[row_idx, "Avg. Cost"] = clean_zero(avg_cost_try)
            df_out.at[row_idx, "Total Cost"] = clean_zero(total_cost_try)
            df_out.at[row_idx, "Unrealized P/L"] = unreal_try
            df_out.at[row_idx, "Unrealized P/L (%)"] = unreal_pct_try
            df_out.at[row_idx, "Realized P/L"] = clean_zero(realized_try)
            df_out.at[row_idx, "Dividends"] = clean_zero(dividends_try)
            df_out.at[row_idx, "Fees & Tax"] = clean_zero(fees_try)
            df_out.at[row_idx, "Total Net Return"] = net_ret_try
            df_out.at[row_idx, "Total ROI (%)"] = roi_pct_try

        if adjusted_current_val and "Weight (%)" in df_out.columns:
            total_cv = float(df_out.loc[df_out["Current Value"] > 0, "Current Value"].sum())
            for row_idx in df_out.index:
                cv = float(df_out.at[row_idx, "Current Value"] or 0.0)
                df_out.at[row_idx, "Weight (%)"] = (
                    clean_zero((cv / total_cv) * 100.0)
                    if (total_cv > 0 and cv > 0)
                    else 0.0
                )

    df_out.attrs["daily_base_value"] = float(total_daily_base_disp)
    return df_out


def _build_analytics_bundle(
    portfolio_transactions: dict,
    df: pd.DataFrame,
    benchmark_choice: str,
    fx_multiplier: float,
    manual_prices: dict | None = None,
    asset_overrides: dict | None = None,
    asset_names: dict | None = None,
    cache_nonce: int = 0,
    curr_symbol: str = "$",
    risk_free_rate: float | None = None,
    portfolio_transactions_try: dict | None = None,
) -> dict:
    """Compute historical series, TWR/risk metrics, XIRR, and scorecard on demand."""
    selected_b_ticker = BENCHMARK_OPTIONS.get(benchmark_choice)
    df_history = fetch_historical_chart_data(
        portfolio_transactions,
        selected_b_ticker,
        manual_prices=manual_prices,
        asset_overrides=asset_overrides,
        cache_nonce=cache_nonce,
    )
    c_mode = "TRY" if curr_symbol == "₺" else "USD"
    eff_rf = (
        float(risk_free_rate)
        if risk_free_rate is not None
        else (RISK_FREE_RATE_TRY if c_mode == "TRY" else RISK_FREE_RATE)
    )
    try_txs_eff = None
    if c_mode == "TRY":
        if portfolio_transactions_try is not None:
            try_txs_eff = portfolio_transactions_try
        else:
            fx_map = {}
            if df_history is not None and not df_history.empty and "USDTRY" in df_history.columns:
                fx_map = {
                    dt.strftime("%Y-%m-%d"): float(v)
                    for dt, v in df_history["USDTRY"].items()
                    if pd.notna(v) and float(v) > 0
                }
            hist_method = "WAC"
            for _tx_lst in portfolio_transactions.values():
                if _tx_lst and _tx_lst[0].get("Cost_Method"):
                    hist_method = str(_tx_lst[0]["Cost_Method"])
                    break
            try_txs_eff = run_try_accounting_engine(
                portfolio_transactions,
                method=hist_method,
                fx_rates=fx_map,
                fallback_fx=fx_multiplier,
            )
    twr_res = compute_twr_and_risk(
        df_history,
        portfolio_transactions,
        risk_free_rate=eff_rf,
        currency_mode=c_mode,
        portfolio_transactions_try=try_txs_eff if c_mode == "TRY" else None,
    )
    if c_mode == "TRY":
        active_value_try = (
            float(df["Current Value"].sum()) if (df is not None and not df.empty) else 0.0
        )
        xirr_pct = compute_xirr(try_txs_eff, active_value_try, fx_series=None)
        scorecard = compute_trade_scorecard(
            try_txs_eff, asset_names or ASSET_NAMES, currency="TRY"
        )
    else:
        active_value_usd = (
            float(df["Current Value"].sum()) / fx_multiplier
            if (df is not None and not df.empty and fx_multiplier > 0)
            else 0.0
        )
        xirr_pct = compute_xirr(
            portfolio_transactions, active_value_usd, fx_series=None
        )
        scorecard = compute_trade_scorecard(
            portfolio_transactions, asset_names or ASSET_NAMES, currency="USD"
        )
    return {
        "df_history": df_history,
        "twr_res": twr_res,
        "risk_metrics": twr_res["metrics"],
        "xirr_pct": xirr_pct,
        "scorecard": scorecard,
    }


# --- PAGE CONFIGURATION ---
st.set_page_config(
    page_title="Live Portfolio Pro • Terminal",
    layout="wide",
    initial_sidebar_state="auto",
)

inject_global_styles()

# --- WORKSPACE MODE & SESSION STATE ---
if "workspace_mode" not in st.session_state:
    st.session_state["workspace_mode"] = "DEMO"
if "store_rev" not in st.session_state:
    st.session_state["store_rev"] = 0
if "demo_store" not in st.session_state:
    st.session_state["demo_store"] = build_demo_portfolio_store()
if "personal_store" not in st.session_state:
    st.session_state["personal_store"] = None
if "personal_source" not in st.session_state:
    st.session_state["personal_source"] = "Local File"
st.session_state.setdefault("vault_error", "")
st.session_state.setdefault("market_cache_nonce", 0)
st.session_state.setdefault("vault_sync_conflict", "")
st.session_state.setdefault("vault_load_warning", "")
st.session_state.setdefault("vault_remote_degraded", False)

if (
    st.session_state["workspace_mode"] == "PERSONAL"
    and st.session_state.get("personal_store") is None
):
    st.session_state["workspace_mode"] = "DEMO"


def _on_reset_demo() -> None:
    fresh_demo = build_demo_portfolio_store()
    st.session_state["demo_store"] = fresh_demo
    st.session_state["portfolio_store"] = fresh_demo
    st.session_state["vault_error"] = ""
    st.session_state["store_rev"] = int(st.session_state.get("store_rev", 0)) + 1


def _on_lock_personal() -> None:
    st.session_state["workspace_mode"] = "DEMO"
    st.session_state["personal_store"] = None
    st.session_state["portfolio_store"] = st.session_state["demo_store"]
    st.session_state["vault_error"] = ""
    st.session_state["vault_sync_conflict"] = ""
    st.session_state["vault_load_warning"] = ""
    st.session_state["vault_remote_degraded"] = False
    st.session_state.pop("vault_remote_sha", None)
    st.session_state["store_rev"] = int(st.session_state.get("store_rev", 0)) + 1


def _on_unlock_personal() -> None:
    attempt = st.session_state.get("personal_passcode_input", "")
    ok_auth, auth_msg = authenticate_passcode(attempt)
    if ok_auth:
        p_store, p_src = load_personal_workspace_store()
        st.session_state["personal_store"] = p_store
        st.session_state["personal_source"] = p_src
        st.session_state["portfolio_store"] = p_store
        st.session_state["workspace_mode"] = "PERSONAL"
        st.session_state["vault_error"] = ""
        st.session_state["store_rev"] = int(st.session_state.get("store_rev", 0)) + 1
    else:
        st.session_state["vault_error"] = auth_msg


workspace_mode = st.session_state["workspace_mode"]
store_rev = int(st.session_state["store_rev"])
market_cache_nonce = int(st.session_state.get("market_cache_nonce", 0))
passcode_configured = is_passcode_configured()
sync_source = (
    st.session_state["personal_source"]
    if workspace_mode == "PERSONAL"
    else "Session Only"
)

settings = render_sidebar(
    workspace_mode=workspace_mode,
    sync_source=sync_source,
    passcode_configured=passcode_configured,
    on_unlock=_on_unlock_personal,
    on_lock=_on_lock_personal,
    on_reset_demo=_on_reset_demo,
    vault_error=st.session_state.get("vault_error", ""),
    lockout_remaining=get_passcode_lockout_remaining(),
)

store_data = (
    st.session_state["personal_store"]
    if workspace_mode == "PERSONAL"
    else st.session_state["demo_store"]
)
st.session_state["portfolio_store"] = store_data

# --- ACCOUNTING ENGINE & DYNAMIC METADATA ---
curr_symbol = settings["curr_symbol"]
cost_method = settings["cost_method"]
privacy_mode = settings["privacy_mode"]

raw_transactions = store_data.get("transactions", {})
manual_prices = store_data.get("manual_prices", {})
asset_overrides = store_data.get("asset_overrides", {})
merged_asset_metadata = build_merged_asset_metadata(store_data)
merged_asset_names = {
    k: v.get("name", k) for k, v in merged_asset_metadata.items()
}
manual_tickers = set(NON_YF_TICKERS) | {
    k for k, v in merged_asset_metadata.items() if v.get("is_manual")
}

portfolio_transactions = run_accounting_engine(raw_transactions, method=cost_method)

# --- LIVE MARKET DATA & PORTFOLIO SNAPSHOT ---
results, errors, usd_try_rate, market_pulse = fetch_portfolio_data(
    portfolio_transactions,
    manual_prices=manual_prices,
    asset_overrides=asset_overrides,
    cache_nonce=market_cache_nonce,
)
fx_multiplier = 1.0 if "USD" in settings["base_currency"] else usd_try_rate
is_try_mode = curr_symbol == "₺"
if is_try_mode:
    earliest_tx_date = min(
        (
            str(tx.get("Date", "")).strip()
            for txs in raw_transactions.values()
            for tx in txs
            if tx.get("Date")
        ),
        default="",
    )
    fx_hist_map = (
        fetch_usdtry_history_map(earliest_tx_date, cache_nonce=market_cache_nonce)
        if earliest_tx_date
        else {}
    )
    portfolio_transactions_try = run_try_accounting_engine(
        raw_transactions,
        method=cost_method,
        fx_rates=fx_hist_map,
        fallback_fx=usd_try_rate,
    )
else:
    fx_hist_map = None
    portfolio_transactions_try = None

prev_usd_try_rate = float(
    market_pulse.get("USDTRY", {}).get("prev_close") or usd_try_rate
)
total_tx_count = sum(len(v) for v in portfolio_transactions.values())
df = _build_display_df(
    results,
    fx_multiplier,
    portfolio_transactions_try=portfolio_transactions_try,
    prev_fx_mult=prev_usd_try_rate if is_try_mode else 1.0,
)

if workspace_mode == "PERSONAL" and st.session_state.get("vault_load_warning"):
    st.warning(st.session_state["vault_load_warning"])

if workspace_mode == "PERSONAL" and st.session_state.get("vault_sync_conflict"):
    st.error(st.session_state["vault_sync_conflict"])
    c_rec1, c_rec2, c_rec3 = st.columns([1.0, 1.0, 1.2])
    with c_rec1:
        if st.button(
            "Reload Remote Vault",
            use_container_width=True,
            key="vault_conflict_reload_btn",
        ):
            p_store, p_src = load_personal_workspace_store()
            st.session_state["personal_store"] = p_store
            st.session_state["personal_source"] = p_src
            st.session_state["portfolio_store"] = p_store
            st.session_state["store_rev"] = (
                int(st.session_state.get("store_rev", 0)) + 1
            )
            st.session_state["market_cache_nonce"] = (
                int(st.session_state.get("market_cache_nonce", 0)) + 1
            )
            st.rerun()
    with c_rec2:
        st.download_button(
            "Download Local JSON Backup",
            data=export_store_json_bytes(store_data),
            file_name="portfolio_conflict_backup.json",
            mime="application/json",
            use_container_width=True,
            key="vault_conflict_backup_btn",
        )
    with c_rec3:
        confirm_force = st.checkbox(
            "Confirm overwrite remote",
            key="vault_conflict_force_chk",
        )
        if st.button(
            "Force Push Local State",
            disabled=not confirm_force,
            use_container_width=True,
            key="vault_conflict_force_btn",
        ):
            ok_f, msg_f = persist_workspace_store(
                store_data,
                workspace_mode,
                commit_message="Force sync portfolio store from Live Portfolio Pro",
                force_overwrite=True,
            )
            if ok_f:
                st.toast(f"Remote vault updated ({msg_f}).")
                st.rerun()
            else:
                st.error(msg_f)

_live_interval = 60 if settings["auto_refresh"] else None


def _should_sync_full_app_from_fragment(
    page_sig: tuple | None,
    frag_sig: tuple | None,
    is_full_run_pass: bool,
) -> bool:
    """Return True when an independent fragment refresh observes new FX/valuation vs rendered tabs."""
    if is_full_run_pass or page_sig is None or frag_sig is None:
        return False
    return page_sig != frag_sig


_page_market_sig = (
    round(float(usd_try_rate), 4),
    round(float(df["Current Value"].sum()) if not df.empty else 0.0, 2),
    round(float(df["Daily P/L"].sum()) if not df.empty else 0.0, 2),
)
st.session_state["_page_market_sig"] = _page_market_sig
st.session_state["_fragment_full_run_pass"] = True


@st.fragment(run_every=_live_interval)
def _render_live_header_fragment() -> None:
    is_full_run_pass = bool(st.session_state.pop("_fragment_full_run_pass", False))
    frag_nonce = int(st.session_state.get("market_cache_nonce", 0))
    f_results, f_errors, f_fx_rate, f_pulse = fetch_portfolio_data(
        portfolio_transactions,
        manual_prices=manual_prices,
        asset_overrides=asset_overrides,
        cache_nonce=frag_nonce,
    )
    f_statuses = get_market_statuses()
    f_fx_mult = 1.0 if "USD" in settings["base_currency"] else f_fx_rate
    f_prev_fx = float(f_pulse.get("USDTRY", {}).get("prev_close") or f_fx_rate)
    f_sync_str = datetime.now(TZ_TR).strftime("%H:%M:%S")
    f_txs_try = (
        run_try_accounting_engine(
            raw_transactions,
            method=cost_method,
            fx_rates=fx_hist_map,
            fallback_fx=f_fx_rate,
        )
        if is_try_mode
        else None
    )
    f_df = _build_display_df(
        f_results,
        f_fx_mult,
        portfolio_transactions_try=f_txs_try,
        prev_fx_mult=f_prev_fx if is_try_mode else 1.0,
    )

    _frag_market_sig = (
        round(float(f_fx_rate), 4),
        round(float(f_df["Current Value"].sum()) if not f_df.empty else 0.0, 2),
        round(float(f_df["Daily P/L"].sum()) if not f_df.empty else 0.0, 2),
    )
    if _should_sync_full_app_from_fragment(
        st.session_state.get("_page_market_sig"),
        _frag_market_sig,
        is_full_run_pass,
    ):
        st.session_state["_page_market_sig"] = _frag_market_sig
        try:
            st.rerun(scope="app")
        except TypeError:
            st.rerun()
        return

    render_ticker_bar(
        usd_try_rate=f_fx_rate,
        market_pulse=f_pulse,
        market_statuses=f_statuses,
        sync_time_str=f_sync_str,
        privacy_mode=privacy_mode,
        cost_method=cost_method,
        workspace_mode=workspace_mode,
    )

    if f_pulse.get("USDTRY", {}).get("is_fallback"):
        st.warning(
            f"Live USD/TRY exchange rate unavailable — temporarily using fallback rate (₺{f_fx_rate:,.2f}). TRY valuations and conversions are approximate."
        )

    if f_errors:
        for err in f_errors:
            if "temporarily valued at Avg Cost" in err:
                st.warning(err)
            else:
                st.error(err)

    if not f_results and raw_transactions:
        st.warning(
            "No valid portfolio valuation rows available for current transactions."
        )

    render_kpi_strip(
        f_df,
        curr_symbol,
        privacy_mode=privacy_mode,
        market_statuses=f_statuses,
    )


_render_live_header_fragment()

pending_nav = st.session_state.pop("_pending_nav", None)
if isinstance(pending_nav, dict):
    target_sec = pending_nav.get("section")
    target_sub = pending_nav.get("sub_nav")
    target_tkr = pending_nav.get("ticker")
    if target_sec in NAV_SECTIONS:
        st.session_state["primary_nav"] = target_sec
        st.session_state["_nav_last_primary_nav"] = target_sec
        if target_sec == "MARKETS & TA":
            if target_sub in ("Technical Analysis", "Watchlist"):
                st.session_state["sub_nav_markets_ctrl"] = target_sub
                st.session_state["_nav_last_sub_nav_markets_ctrl"] = target_sub
            if target_tkr:
                st.session_state["_pending_ta_ticker"] = target_tkr
        elif target_sec == "TRADES & REPORTS":
            if target_sub in ("Ledger & Reports", "Trade Manager"):
                st.session_state["sub_nav_trades_ctrl"] = target_sub
                st.session_state["_nav_last_sub_nav_trades_ctrl"] = target_sub
            if target_tkr:
                st.session_state[f"tm_view_mode_{workspace_mode}"] = "Add / Simulate Trade"
                st.session_state["_pending_trade_ticker"] = target_tkr

with st.container(key="primary_nav_wrap"):
    active_section = _render_nav_pills(
        NAV_SECTIONS,
        key="primary_nav",
        format_func=lambda s: f"TRADES & REPORTS ({total_tx_count})"
        if s == "TRADES & REPORTS"
        else s,
        label="Terminal Section",
    )

if active_section == "PORTFOLIO":
    render_portfolio_tab(
        df=df,
        curr_symbol=curr_symbol,
        privacy_mode=privacy_mode,
        asset_metadata=merged_asset_metadata,
        on_navigate=_queue_navigation,
    )

elif active_section == "PERFORMANCE":
    analytics_bundle = _build_analytics_bundle(
        portfolio_transactions=portfolio_transactions,
        df=df,
        benchmark_choice=settings["benchmark_choice"],
        fx_multiplier=fx_multiplier,
        manual_prices=manual_prices,
        asset_overrides=asset_overrides,
        asset_names=merged_asset_names,
        cache_nonce=market_cache_nonce,
        curr_symbol=curr_symbol,
        risk_free_rate=settings["risk_free_rate"],
        portfolio_transactions_try=portfolio_transactions_try,
    )
    render_performance_tab(
        portfolio_transactions=portfolio_transactions,
        df=df,
        benchmark_choice=settings["benchmark_choice"],
        fx_multiplier=fx_multiplier,
        curr_symbol=curr_symbol,
        privacy_mode=privacy_mode,
        analytics_bundle=analytics_bundle,
        asset_metadata=merged_asset_metadata,
        asset_names=merged_asset_names,
        risk_free_rate=settings["risk_free_rate"],
    )

elif active_section == "MARKETS & TA":
    with st.container(key="sub_nav_markets"):
        sub_mkt = _render_nav_pills(
            ["Technical Analysis", "Watchlist"],
            key="sub_nav_markets_ctrl",
            label="Markets View",
        )
    if sub_mkt == "Technical Analysis":
        render_technical_tab(
            portfolio_transactions=portfolio_transactions,
            df=df,
            fx_multiplier=fx_multiplier,
            usd_try_rate=usd_try_rate,
            curr_symbol=curr_symbol,
            privacy_mode=privacy_mode,
            watchlist_items=store_data.get("watchlist", DEFAULT_WATCHLIST),
            asset_metadata=merged_asset_metadata,
            manual_tickers=manual_tickers,
            workspace_mode=workspace_mode,
            cache_nonce=market_cache_nonce,
            portfolio_transactions_try=portfolio_transactions_try,
        )
    else:
        open_tickers = (
            set(df.loc[df["Status"] == "OPEN", "Ticker"].astype(str).tolist())
            if not df.empty
            else set()
        )
        render_watchlist_tab(
            store_data=store_data,
            open_tickers=open_tickers,
            default_watchlist=DEFAULT_WATCHLIST,
            workspace_mode=workspace_mode,
            store_rev=store_rev,
            cache_nonce=market_cache_nonce,
            on_navigate=_queue_navigation,
        )

elif active_section == "CASH & REBALANCE":
    render_cash_rebalance_tab(
        df=df,
        store_data=store_data,
        fx_multiplier=fx_multiplier,
        usd_try_rate=usd_try_rate,
        curr_symbol=curr_symbol,
        privacy_mode=privacy_mode,
        workspace_mode=workspace_mode,
        store_rev=store_rev,
        asset_metadata=merged_asset_metadata,
    )

elif active_section == "TAX & INCOME":
    all_time_net_profit = (
        float(df["Total Net Return"].sum()) if not df.empty else 0.0
    )
    render_tax_passive_tab(
        portfolio_transactions=portfolio_transactions,
        raw_transactions=raw_transactions,
        cost_method=cost_method,
        all_time_net_profit=all_time_net_profit,
        fx_multiplier=fx_multiplier,
        curr_symbol=curr_symbol,
        privacy_mode=privacy_mode,
        asset_names=merged_asset_names,
        portfolio_transactions_try=portfolio_transactions_try,
        fx_rates=fx_hist_map,
        fallback_fx=usd_try_rate,
    )

elif active_section == "TRADES & REPORTS":
    with st.container(key="sub_nav_trades"):
        sub_tr = _render_nav_pills(
            ["Ledger & Reports", "Trade Manager"],
            key="sub_nav_trades_ctrl",
            label="Trades & Reports View",
        )
    if sub_tr == "Ledger & Reports":
        cash_summary = compute_cash_balances(
            store_data.get("cash_ledger", []), usd_try_rate
        )
        render_ledger_tab(
            portfolio_transactions=portfolio_transactions,
            store_data=store_data,
            df=df,
            cash_summary=cash_summary,
            fx_multiplier=fx_multiplier,
            usd_try_rate=usd_try_rate,
            curr_symbol=curr_symbol,
            cost_method=cost_method,
            privacy_mode=privacy_mode,
            analytics_loader=lambda: _build_analytics_bundle(
                portfolio_transactions=portfolio_transactions,
                df=df,
                benchmark_choice=settings["benchmark_choice"],
                fx_multiplier=fx_multiplier,
                manual_prices=manual_prices,
                asset_overrides=asset_overrides,
                asset_names=merged_asset_names,
                cache_nonce=market_cache_nonce,
                curr_symbol=curr_symbol,
                risk_free_rate=settings["risk_free_rate"],
                portfolio_transactions_try=portfolio_transactions_try,
            ),
            workspace_mode=workspace_mode,
            store_rev=store_rev,
            asset_names=merged_asset_names,
            portfolio_transactions_try=portfolio_transactions_try,
        )
    else:
        render_simulator_tab(
            portfolio_transactions=portfolio_transactions,
            store_data=store_data,
            df=df,
            fx_multiplier=fx_multiplier,
            cost_method=cost_method,
            privacy_mode=privacy_mode,
            workspace_mode=workspace_mode,
            store_rev=store_rev,
            usd_try_rate=usd_try_rate,
            asset_metadata=merged_asset_metadata,
        )
