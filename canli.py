from datetime import datetime
import pandas as pd
import streamlit as st
from streamlit_autorefresh import st_autorefresh

from config.settings import (
    ASSET_NAMES,
    BENCHMARK_OPTIONS,
    DEFAULT_WATCHLIST,
    RISK_FREE_RATE,
    TZ_TR,
)
from core.accounting import clean_zero, run_accounting_engine
from core.analytics import compute_trade_scorecard, compute_twr_and_risk, compute_xirr
from core.market_hours import get_market_statuses
from core.rebalance import compute_cash_balances
from data.store import load_portfolio_store
from services.market_data import fetch_historical_chart_data, fetch_portfolio_data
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

NAV_SECTIONS = [
    "PORTFOLIO",
    "PERFORMANCE",
    "MARKETS & TA",
    "CASH & REBALANCE",
    "TAX & INCOME",
    "TRADES & REPORTS",
]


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

        picked = st.segmented_control(
            label,
            options=options,
            default=st.session_state[backup_key],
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


def _build_analytics_bundle(
    portfolio_transactions: dict,
    df: pd.DataFrame,
    benchmark_choice: str,
    fx_multiplier: float,
) -> dict:
    """Compute historical series, TWR/risk metrics, XIRR, and scorecard on demand."""
    selected_b_ticker = BENCHMARK_OPTIONS.get(benchmark_choice)
    df_history = fetch_historical_chart_data(portfolio_transactions, selected_b_ticker)
    twr_res = compute_twr_and_risk(
        df_history, portfolio_transactions, risk_free_rate=RISK_FREE_RATE
    )
    active_value_usd = (
        float(df["Current Value"].sum()) / fx_multiplier
        if (df is not None and not df.empty and fx_multiplier > 0)
        else 0.0
    )
    xirr_pct = compute_xirr(portfolio_transactions, active_value_usd)
    scorecard = compute_trade_scorecard(portfolio_transactions, ASSET_NAMES)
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

if "portfolio_store" not in st.session_state:
    st.session_state["portfolio_store"] = load_portfolio_store()

if "watchlist" not in st.session_state:
    st.session_state["watchlist"] = [dict(item) for item in DEFAULT_WATCHLIST]

# --- ACCOUNTING ENGINE & SETTINGS ---
store_data = st.session_state["portfolio_store"]
raw_transactions = store_data["transactions"]
settings = render_sidebar()

if settings["auto_refresh"]:
    st_autorefresh(interval=60000, key="portfolio_update")

curr_symbol = settings["curr_symbol"]
cost_method = settings["cost_method"]
privacy_mode = settings["privacy_mode"]

portfolio_transactions = run_accounting_engine(raw_transactions, method=cost_method)

# --- LIVE MARKET DATA & PORTFOLIO SNAPSHOT ---
results, errors, usd_try_rate, market_pulse = fetch_portfolio_data(
    portfolio_transactions
)
market_statuses = get_market_statuses()
fx_multiplier = 1.0 if "USD" in settings["base_currency"] else usd_try_rate
sync_time_str = datetime.now(TZ_TR).strftime("%H:%M:%S")
total_tx_count = sum(len(v) for v in portfolio_transactions.values())

render_ticker_bar(
    usd_try_rate=usd_try_rate,
    market_pulse=market_pulse,
    market_statuses=market_statuses,
    sync_time_str=sync_time_str,
    privacy_mode=privacy_mode,
    cost_method=cost_method,
)

if errors:
    for err in errors:
        st.error(err)

if results:
    df = pd.DataFrame(results)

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
        df[col] = (df[col] * fx_multiplier).apply(clean_zero)

    for col in ["52W Low", "52W High"]:
        df[col] = df[col].apply(
            lambda v: clean_zero(v * fx_multiplier)
            if v is not None and pd.notna(v)
            else None
        )

    if fx_multiplier != 1.0:
        df["Sparkline"] = df["Sparkline"].apply(
            lambda arr: [round(x * fx_multiplier, 4) for x in arr]
            if isinstance(arr, list)
            else None
        )

    render_kpi_strip(df, curr_symbol, privacy_mode=privacy_mode)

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
        )

    elif active_section == "PERFORMANCE":
        analytics_bundle = _build_analytics_bundle(
            portfolio_transactions=portfolio_transactions,
            df=df,
            benchmark_choice=settings["benchmark_choice"],
            fx_multiplier=fx_multiplier,
        )
        render_performance_tab(
            portfolio_transactions=portfolio_transactions,
            df=df,
            benchmark_choice=settings["benchmark_choice"],
            fx_multiplier=fx_multiplier,
            curr_symbol=curr_symbol,
            privacy_mode=privacy_mode,
            analytics_bundle=analytics_bundle,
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
                watchlist_items=st.session_state["watchlist"],
            )
        else:
            open_tickers = set(
                df.loc[df["Status"] == "OPEN", "Ticker"].astype(str).tolist()
            )
            render_watchlist_tab(
                watchlist_items=st.session_state["watchlist"],
                open_tickers=open_tickers,
                default_watchlist=DEFAULT_WATCHLIST,
            )

    elif active_section == "CASH & REBALANCE":
        render_cash_rebalance_tab(
            df=df,
            store_data=store_data,
            fx_multiplier=fx_multiplier,
            usd_try_rate=usd_try_rate,
            curr_symbol=curr_symbol,
            privacy_mode=privacy_mode,
        )

    elif active_section == "TAX & INCOME":
        all_time_net_profit = float(df["Total Net Return"].sum())
        render_tax_passive_tab(
            portfolio_transactions=portfolio_transactions,
            raw_transactions=raw_transactions,
            cost_method=cost_method,
            all_time_net_profit=all_time_net_profit,
            fx_multiplier=fx_multiplier,
            curr_symbol=curr_symbol,
            privacy_mode=privacy_mode,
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
                ),
            )
        else:
            render_simulator_tab(
                portfolio_transactions=portfolio_transactions,
                store_data=store_data,
                df=df,
                fx_multiplier=fx_multiplier,
                cost_method=cost_method,
                privacy_mode=privacy_mode,
            )
else:
    st.warning("No valid portfolio data available to display.")
