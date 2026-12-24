import pandas as pd
import streamlit as st

from config.settings import BENCHMARK_OPTIONS, RISK_FREE_RATE, RISK_FREE_RATE_TRY
from core.formatters import PRIVACY_MASK, badge_class, fmt_currency, fmt_money
from core.market_hours import get_market_statuses


def render_sidebar(
    workspace_mode: str = "DEMO",
    sync_source: str = "Session Only",
    passcode_configured: bool = False,
    on_unlock=None,
    on_lock=None,
    on_reset_demo=None,
    vault_error: str = "",
    lockout_remaining: int = 0,
) -> dict:
    """Render sidebar terminal settings + workspace controls and return active control state."""
    mode_norm = str(workspace_mode or "DEMO").upper()

    with st.sidebar:
        st.markdown("### TERMINAL SETTINGS")
        if mode_norm == "PERSONAL":
            st.success(f"PERSONAL VAULT · {sync_source}")
        else:
            st.info("DEMO SHOWCASE · Public Safe Data")

        base_currency = st.radio(
            "Base Currency",
            options=["USD ($)", "TRY (₺)"],
            index=0,
            horizontal=True,
            key="sb_base_currency",
        )
        curr_symbol = "$" if "USD" in base_currency else "₺"

        cost_method = st.radio(
            "Cost Basis Method",
            options=["WAC", "FIFO"],
            index=0,
            horizontal=True,
            help="WAC: Weighted Average Cost across all lots. FIFO: First-In, First-Out tax-lot accounting.",
            key="sb_cost_method",
        )

        privacy_mode = st.toggle(
            "Privacy Mode (Mask Amounts)",
            value=False,
            help="Hides personal balances, cost basis, and monetary P/L while keeping percentages and market prices visible.",
            key="sb_privacy_mode",
        )

        benchmark_choice = st.selectbox(
            "Benchmark Reference",
            options=list(BENCHMARK_OPTIONS.keys()),
            key="sb_benchmark_choice",
        )

        if curr_symbol == "₺":
            rf_try_pct = st.number_input(
                "TRY Risk-Free Rate (%/yr)",
                min_value=0.0,
                max_value=200.0,
                value=float(RISK_FREE_RATE_TRY * 100.0),
                step=0.5,
                format="%.1f",
                help="Annual TRY risk-free rate (default: 36.0% TCMB 2026 policy rate) used for Sharpe, Sortino, and Alpha in TRY mode.",
                key="sb_rf_try_pct",
            )
            risk_free_rate = float(rf_try_pct) / 100.0
        else:
            risk_free_rate = RISK_FREE_RATE

        st.markdown("---")
        auto_refresh = st.toggle("Live Market Feed (60s)", value=True, key="sb_auto_refresh")
        if st.button("Sync Data Now", use_container_width=True, key="sb_sync_btn"):
            st.session_state["market_cache_nonce"] = (
                int(st.session_state.get("market_cache_nonce", 0)) + 1
            )
            st.rerun()

        st.markdown("---")
        st.markdown("### WORKSPACE VAULT")
        if mode_norm == "PERSONAL":
            st.caption(
                f"Active persistence: **{sync_source}**. Edits auto-save to your personal vault."
            )
            st.button(
                "Lock & Return to Demo",
                use_container_width=True,
                key="sb_lock_personal_btn",
                on_click=on_lock,
            )
        else:
            st.caption(
                "Showcase mode uses synthetic portfolio data. Any trades you test stay in your browser session only."
            )
            st.button(
                "Reset Demo Data",
                use_container_width=True,
                key="sb_reset_demo_btn",
                on_click=on_reset_demo,
            )

            if passcode_configured:
                if lockout_remaining > 0:
                    st.warning(
                        f"Unlock temporarily locked ({lockout_remaining}s remaining)."
                    )
                with st.form("personal_unlock_form", clear_on_submit=True):
                    st.text_input(
                        "Personal Vault Passcode",
                        type="password",
                        placeholder="Enter passcode...",
                        key="personal_passcode_input",
                    )
                    st.form_submit_button(
                        "Unlock Personal Vault",
                        use_container_width=True,
                        on_click=on_unlock,
                    )
                if vault_error:
                    st.error(vault_error)
            else:
                st.caption(
                    "Personal mode is locked (`PERSONAL_PASSCODE` is not configured in Secrets)."
                )

    return {
        "base_currency": base_currency,
        "curr_symbol": curr_symbol,
        "cost_method": cost_method,
        "privacy_mode": privacy_mode,
        "benchmark_choice": benchmark_choice,
        "risk_free_rate": risk_free_rate,
        "auto_refresh": auto_refresh,
    }


def _delta_span(pct: float) -> str:
    cls = "tk-pos" if pct > 1e-4 else ("tk-neg" if pct < -1e-4 else "tk-neu")
    arrow = "▲" if pct > 1e-4 else ("▼" if pct < -1e-4 else "•")
    return f'<span class="tk-delta {cls}">{arrow} {pct:+.2f}%</span>'


def render_ticker_bar(
    usd_try_rate: float,
    market_pulse: dict,
    market_statuses: dict,
    sync_time_str: str,
    privacy_mode: bool = False,
    cost_method: str = "WAC",
    workspace_mode: str = "DEMO",
) -> None:
    """Render top live market ticker bar with exchange status and daily % changes."""
    us_st = market_statuses.get("US", {"label": "CLOSED", "state": "closed"})
    bist_st = market_statuses.get("BIST", {"label": "CLOSED", "state": "closed"})

    usd_q = market_pulse.get("USDTRY", {"price": usd_try_rate, "change_pct": 0.0})
    gold_q = market_pulse.get("GOLD_GRAM_USD", {"price": 0.0, "change_pct": 0.0})
    sp_q = market_pulse.get("SP500", {"price": 0.0, "change_pct": 0.0})
    bist_q = market_pulse.get("BIST100", {"price": 0.0, "change_pct": 0.0})

    gold_usd = gold_q["price"]
    gold_try = gold_usd * usd_try_rate

    mode_norm = str(workspace_mode or "DEMO").upper()
    mode_cls = "personal" if mode_norm == "PERSONAL" else "demo"
    mode_lbl = "PERSONAL VAULT" if mode_norm == "PERSONAL" else "DEMO SHOWCASE"
    mode_html = f'<span class="workspace-pill {mode_cls}">{mode_lbl}</span>'

    privacy_html = (
        '<span class="privacy-pill">PRIVACY ON</span>' if privacy_mode else ""
    )

    html_str = "".join(
        [
            '<div class="ticker-bar">',
            '<div class="ticker-item"><span class="ticker-label">TERMINAL</span><span class="ticker-val" style="color:#5282FF;">LIVE PORTFOLIO PRO</span></div>',
            f'<div class="ticker-item"><span class="ticker-label">ENGINE</span><span class="ticker-val" style="color:#00E676;">AUTO-{cost_method}</span></div>',
            '<div class="mkt-group">',
            f'<span class="mkt-pill"><span class="mkt-dot {us_st["state"]}"></span>US {us_st["label"]}</span>',
            f'<span class="mkt-pill"><span class="mkt-dot {bist_st["state"]}"></span>BIST {bist_st["label"]}</span>',
            mode_html,
            privacy_html,
            "</div>",
            f'<div class="ticker-item"><span class="ticker-label">USD/TRY</span><span class="ticker-val">₺{usd_q["price"]:,.2f}</span>{_delta_span(usd_q["change_pct"])}</div>',
            f'<div class="ticker-item"><span class="ticker-label">GOLD/g</span><span class="ticker-val">${gold_usd:,.2f} (₺{gold_try:,.0f})</span>{_delta_span(gold_q["change_pct"])}</div>',
            f'<div class="ticker-item"><span class="ticker-label">S&amp;P 500</span><span class="ticker-val">{sp_q["price"]:,.2f}</span>{_delta_span(sp_q["change_pct"])}</div>',
            f'<div class="ticker-item"><span class="ticker-label">BIST 100</span><span class="ticker-val">{bist_q["price"]:,.2f}</span>{_delta_span(bist_q["change_pct"])}</div>',
            f'<div class="ticker-item ticker-sync"><span class="ticker-label">SYNC</span><span class="ticker-val">{sync_time_str} UTC+3</span></div>',
            "</div>",
        ]
    )
    st.markdown(html_str, unsafe_allow_html=True)


def render_kpi_strip(
    df: pd.DataFrame,
    curr_symbol: str,
    privacy_mode: bool = False,
    market_statuses: dict | None = None,
) -> None:
    """Render the 6-card institutional KPI summary strip."""
    has_rows = df is not None and not df.empty
    total_invested = float(df["Total Cost"].sum()) if has_rows else 0.0
    total_current = float(df["Current Value"].sum()) if has_rows else 0.0
    total_unrealized_pnl = float(df["Unrealized P/L"].sum()) if has_rows else 0.0
    total_unrealized_pct = (
        (total_unrealized_pnl / total_invested * 100.0) if total_invested > 0 else 0.0
    )

    total_daily_pnl = float(df["Daily P/L"].sum()) if has_rows else 0.0
    attr_daily_base = df.attrs.get("daily_base_value") if has_rows else None
    if attr_daily_base is not None and float(attr_daily_base) > 0:
        total_daily_pct = (total_daily_pnl / float(attr_daily_base)) * 100.0
    else:
        prev_total_val = total_current - total_daily_pnl
        total_daily_pct = (
            (total_daily_pnl / prev_total_val * 100.0) if prev_total_val > 0 else 0.0
        )

    statuses = market_statuses if market_statuses is not None else get_market_statuses()
    any_active = any(
        isinstance(v, dict) and v.get("state") in ("open", "extended")
        for v in statuses.values()
    )
    daily_period_lbl = "Today" if any_active else "Last Session"

    realized_pnl = float(df["Realized P/L"].sum()) if has_rows else 0.0
    total_dividends = float(df["Dividends"].sum()) if has_rows else 0.0
    all_time_net_profit = float(df["Total Net Return"].sum()) if has_rows else 0.0

    daily_cls = badge_class(total_daily_pnl)
    unreal_cls = badge_class(total_unrealized_pnl)
    real_cls = badge_class(realized_pnl)
    alltime_cls = badge_class(all_time_net_profit)

    val_str = fmt_money(total_current, curr_symbol, privacy_mode)
    cost_str = fmt_money(total_invested, curr_symbol, privacy_mode)
    unreal_str = fmt_currency(total_unrealized_pnl, curr_symbol, privacy_mode)
    real_str = fmt_currency(realized_pnl, curr_symbol, privacy_mode)
    div_str = fmt_money(total_dividends, curr_symbol, privacy_mode)
    alltime_str = fmt_currency(all_time_net_profit, curr_symbol, privacy_mode)

    daily_sub_prefix = (
        PRIVACY_MASK if privacy_mode else fmt_currency(total_daily_pnl, curr_symbol)
    )

    kpi_html = "".join(
        [
            '<div class="kpi-grid">',
            f'<div class="kpi-card"><div class="kpi-title">Active Portfolio Value</div><div class="kpi-value">{val_str}</div><div class="kpi-sub {daily_cls}">{daily_sub_prefix} ({total_daily_pct:+.2f}% {daily_period_lbl})</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">Active Cost Basis</div><div class="kpi-value">{cost_str}</div><div class="kpi-sub neu-badge">Auto Cost Accounting</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">Open P/L</div><div class="kpi-value">{unreal_str}</div><div class="kpi-sub {unreal_cls}">{total_unrealized_pct:+.2f}% Active Return</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">Realized P/L</div><div class="kpi-value">{real_str}</div><div class="kpi-sub {real_cls}">Net After Tax &amp; Fees</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">Dividends &amp; Yield</div><div class="kpi-value">{div_str}</div><div class="kpi-sub pos-badge">Passive Cash &amp; DRIP (Net)</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">All-Time Net Profit</div><div class="kpi-value">{alltime_str}</div><div class="kpi-sub {alltime_cls}">Cumulative Net Return</div></div>',
            "</div>",
        ]
    )
    st.markdown(kpi_html, unsafe_allow_html=True)
