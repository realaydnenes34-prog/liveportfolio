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

    all_time_net_profit = float(df["Total Net Return"].sum())
    open_tickers = set(df.loc[df["Status"] == "OPEN", "Ticker"].astype(str).tolist())
    cash_summary = compute_cash_balances(store_data.get("cash_ledger", []), usd_try_rate)

    selected_b_ticker = BENCHMARK_OPTIONS.get(settings["benchmark_choice"])
    df_history = fetch_historical_chart_data(portfolio_transactions, selected_b_ticker)
    twr_res = compute_twr_and_risk(
        df_history, portfolio_transactions, risk_free_rate=RISK_FREE_RATE
    )
    risk_metrics = twr_res["metrics"]
    active_value_usd = (
        float(df["Current Value"].sum()) / fx_multiplier if fx_multiplier > 0 else 0.0
    )
    xirr_pct = compute_xirr(portfolio_transactions, active_value_usd)
    scorecard = compute_trade_scorecard(portfolio_transactions, ASSET_NAMES)

    tab1, tab2, tab3, tab4, tab5, tab6, tab7, tab8 = st.tabs(
        [
            "PORTFOLIO & HOLDINGS",
            "PERFORMANCE & RISK",
            "TECHNICAL ANALYSIS",
            "WATCHLIST",
            "CASH & REBALANCE",
            "TAX, FEES & PASSIVE INCOME",
            "TRADE MANAGER",
            f"LEDGER & REPORTS ({total_tx_count})",
        ]
    )

    with tab1:
        render_portfolio_tab(
            df=df,
            curr_symbol=curr_symbol,
            hide_closed=settings["hide_closed"],
            privacy_mode=privacy_mode,
        )

    with tab2:
        render_performance_tab(
            portfolio_transactions=portfolio_transactions,
            df=df,
            benchmark_choice=settings["benchmark_choice"],
            fx_multiplier=fx_multiplier,
            curr_symbol=curr_symbol,
            privacy_mode=privacy_mode,
        )

    with tab3:
        render_technical_tab(
            portfolio_transactions=portfolio_transactions,
            df=df,
            fx_multiplier=fx_multiplier,
            usd_try_rate=usd_try_rate,
            privacy_mode=privacy_mode,
            watchlist_items=st.session_state["watchlist"],
        )

    with tab4:
        render_watchlist_tab(
            watchlist_items=st.session_state["watchlist"],
            open_tickers=open_tickers,
            default_watchlist=DEFAULT_WATCHLIST,
        )

    with tab5:
        render_cash_rebalance_tab(
            df=df,
            store_data=store_data,
            fx_multiplier=fx_multiplier,
            usd_try_rate=usd_try_rate,
            curr_symbol=curr_symbol,
            privacy_mode=privacy_mode,
        )

    with tab6:
        render_tax_passive_tab(
            portfolio_transactions=portfolio_transactions,
            raw_transactions=raw_transactions,
            cost_method=cost_method,
            all_time_net_profit=all_time_net_profit,
            fx_multiplier=fx_multiplier,
            curr_symbol=curr_symbol,
            privacy_mode=privacy_mode,
        )

    with tab7:
        render_simulator_tab(
            portfolio_transactions=portfolio_transactions,
            store_data=store_data,
            df=df,
            fx_multiplier=fx_multiplier,
            privacy_mode=privacy_mode,
        )

    with tab8:
        render_ledger_tab(
            portfolio_transactions=portfolio_transactions,
            store_data=store_data,
            df=df,
            cash_summary=cash_summary,
            risk_metrics=risk_metrics,
            xirr_pct=xirr_pct,
            scorecard=scorecard,
            fx_multiplier=fx_multiplier,
            usd_try_rate=usd_try_rate,
            curr_symbol=curr_symbol,
            cost_method=cost_method,
            privacy_mode=privacy_mode,
        )
else:
    st.warning("No valid portfolio data available to display.")
