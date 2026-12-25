import html
import math
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from config.settings import (
    ASSET_METADATA,
    ASSET_NAMES,
    BENCHMARK_OPTIONS,
    PLOTLY_CONFIG,
    RISK_FREE_RATE,
    RISK_FREE_RATE_TRY,
)
from core.accounting import run_try_accounting_engine
from core.analytics import (
    compute_trade_scorecard,
    compute_twr_and_risk,
    compute_xirr,
)
from core.formatters import PRIVACY_MASK, badge_class, fmt_currency
from services.market_data import fetch_historical_chart_data
from ui.charts import (
    apply_dark_plotly_theme,
    render_chart_card_header,
    render_terminal_timeseries_chart,
)


def _fmt_date_short(dt) -> str:
    if dt is None:
        return "-"
    try:
        return pd.Timestamp(dt).strftime("%b %d, %Y")
    except Exception:
        return str(dt)


def render_performance_tab(
    portfolio_transactions: dict,
    df: pd.DataFrame,
    benchmark_choice: str,
    fx_multiplier: float,
    curr_symbol: str,
    privacy_mode: bool,
    analytics_bundle: dict | None = None,
    asset_metadata: dict | None = None,
    asset_names: dict | None = None,
    risk_free_rate: float | None = None,
) -> None:
    """Render Tab 2: Institutional TWR/XIRR, Risk/Drawdown, Benchmark Alpha/Beta, Scorecard & Heatmap."""
    meta_map = asset_metadata or ASSET_METADATA
    names_map = asset_names or ASSET_NAMES
    selected_b_ticker = BENCHMARK_OPTIONS.get(benchmark_choice)
    c_mode = "TRY" if curr_symbol == "₺" else "USD"
    eff_rf = (
        float(risk_free_rate)
        if risk_free_rate is not None
        else (RISK_FREE_RATE_TRY if c_mode == "TRY" else RISK_FREE_RATE)
    )

    if analytics_bundle is not None:
        df_history = analytics_bundle.get("df_history")
        twr_res = analytics_bundle.get("twr_res")
        xirr_pct = analytics_bundle.get("xirr_pct")
        scorecard = analytics_bundle.get("scorecard")
    else:
        df_history = fetch_historical_chart_data(portfolio_transactions, selected_b_ticker)
        twr_res = None
        xirr_pct = None
        scorecard = None

    if df_history is None or df_history.empty:
        st.info("No historical performance data available.")
        return

    try_txs_fb = None
    if c_mode == "TRY" and (twr_res is None or analytics_bundle is None):
        fx_map = (
            {
                dt.strftime("%Y-%m-%d"): float(v)
                for dt, v in df_history["USDTRY"].items()
                if pd.notna(v) and float(v) > 0
            }
            if "USDTRY" in df_history.columns
            else {}
        )
        hist_method = "WAC"
        for _tx_lst in portfolio_transactions.values():
            if _tx_lst and _tx_lst[0].get("Cost_Method"):
                hist_method = str(_tx_lst[0]["Cost_Method"])
                break
        try_txs_fb = run_try_accounting_engine(
            portfolio_transactions,
            method=hist_method,
            fx_rates=fx_map,
            fallback_fx=fx_multiplier,
        )

    if twr_res is None:
        twr_res = compute_twr_and_risk(
            df_history,
            portfolio_transactions,
            risk_free_rate=eff_rf,
            currency_mode=c_mode,
            portfolio_transactions_try=try_txs_fb if c_mode == "TRY" else None,
        )
    series_df = twr_res["series"]
    m = twr_res["metrics"]
    if analytics_bundle is None:
        if c_mode == "TRY":
            active_value_try = (
                float(df["Current Value"].sum()) if (df is not None and not df.empty) else 0.0
            )
            xirr_pct = compute_xirr(try_txs_fb, active_value_try, fx_series=None)
            if scorecard is None:
                scorecard = compute_trade_scorecard(
                    try_txs_fb, names_map, currency="TRY"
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
            if scorecard is None:
                scorecard = compute_trade_scorecard(
                    portfolio_transactions, names_map, currency="USD"
                )
    if scorecard is None:
        scorecard = compute_trade_scorecard(
            try_txs_fb if (c_mode == "TRY" and try_txs_fb is not None) else portfolio_transactions,
            names_map,
            currency=c_mode,
        )

    # 1. Institutional Performance & Risk KPI Strip
    twr_cls = badge_class(m["twr_total_pct"])
    xirr_val_str = f"{xirr_pct:+.2f}%" if xirr_pct is not None else "N/A"
    xirr_cls = badge_class(xirr_pct) if xirr_pct is not None else "neu-badge"
    dd_cls = "neg-badge" if m["max_drawdown_pct"] < -1e-4 else "neu-badge"
    sharpe_cls = (
        "pos-badge"
        if m["sharpe_ratio"] >= 1.0
        else ("neu-badge" if m["sharpe_ratio"] >= 0 else "neg-badge")
    )
    wr_cls = "pos-badge" if scorecard["win_rate_pct"] >= 50.0 else "neg-badge"

    pf = scorecard["profit_factor"]
    pf_str = "∞" if math.isinf(pf) else f"{pf:.2f}"
    pf_cls = "pos-badge" if pf >= 1.5 else ("neu-badge" if pf >= 1.0 else "neg-badge")
    payoff_val = float(scorecard.get("payoff_ratio", 0.0) or 0.0)
    payoff_str = "∞" if math.isinf(payoff_val) else f"{payoff_val:.2f}x"
    be_cnt = int(scorecard.get("breakeven", 0) or 0)
    wl_str = (
        f"{scorecard['wins']}W / {scorecard['losses']}L / {be_cnt}BE"
        if be_cnt > 0
        else f"{scorecard['wins']}W / {scorecard['losses']}L"
    )

    peak_lbl = _fmt_date_short(m["peak_date"])
    trough_lbl = _fmt_date_short(m["trough_date"])
    rec_txt = (
        f"Recovered {m['recovery_days']}d"
        if m["recovery_days"] is not None
        else f"Current DD: {m['current_drawdown_pct']:.2f}%"
    )
    rf_disp_pct = m.get("risk_free_rate_pct", eff_rf * 100.0)

    risk_kpi_html = "".join(
        [
            '<div class="kpi-grid">',
            f'<div class="kpi-card"><div class="kpi-title">Time-Weighted Return (TWR)</div><div class="kpi-value">{m["twr_total_pct"]:+.2f}%</div><div class="kpi-sub {twr_cls}">Annualized: {m["twr_ann_pct"]:+.2f}%</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">Money-Weighted (XIRR)</div><div class="kpi-value">{xirr_val_str}</div><div class="kpi-sub {xirr_cls}">Cash-Flow Adjusted IRR</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">Max Drawdown</div><div class="kpi-value">{m["max_drawdown_pct"]:.2f}%</div><div class="kpi-sub {dd_cls}">{peak_lbl} &rarr; {trough_lbl}</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">Sharpe / Sortino</div><div class="kpi-value">{m["sharpe_ratio"]:.2f} / {m["sortino_ratio"]:.2f}</div><div class="kpi-sub {sharpe_cls}">Ann. Vol: {m["ann_vol_pct"]:.1f}% &bull; Rf {rf_disp_pct:.1f}%</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">Realized Win Rate</div><div class="kpi-value">{scorecard["win_rate_pct"]:.1f}%</div><div class="kpi-sub {wr_cls}">{wl_str} &bull; Avg {scorecard["avg_holding_days"]:.0f}d</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">Profit Factor</div><div class="kpi-value">{pf_str}</div><div class="kpi-sub {pf_cls}">Payoff Ratio: {payoff_str}</div></div>',
            "</div>",
        ]
    )
    st.markdown(risk_kpi_html, unsafe_allow_html=True)

    has_hist_fx = curr_symbol == "₺" and "USDTRY" in df_history.columns
    notes = []
    if (
        selected_b_ticker
        and str(selected_b_ticker).upper().endswith(".IS")
        and curr_symbol != "₺"
    ):
        notes.append(
            f"{benchmark_choice} is FX-adjusted to USD for apples-to-apples comparison against USD-basis portfolio TWR."
        )
    if curr_symbol == "₺":
        if has_hist_fx:
            notes.append(
                "TRY mode uses recorded historical TRY amounts and daily historical USD/TRY rates across Cost Basis, Profit, TWR, XIRR, Benchmark, and Monthly Net Return Heatmap."
            )
        else:
            notes.append(
                "TWR, XIRR, Drawdown, and risk ratios are computed on a USD basis; monetary charts convert USD values at spot USD/TRY."
            )
    if notes:
        st.caption(" • ".join(notes))

    # 2. Portfolio TWR vs. Benchmark Overlay + Alpha/Beta Strip
    twr_points = [
        {"time": dt.strftime("%Y-%m-%d"), "value": float(val)}
        for dt, val in series_df["TWR_Pct"].dropna().items()
    ]

    if selected_b_ticker:
        if (
            "Benchmark_Pct" in series_df.columns
            and not series_df["Benchmark_Pct"].dropna().empty
        ):
            bench_points = [
                {"time": dt.strftime("%Y-%m-%d"), "value": float(val)}
                for dt, val in series_df["Benchmark_Pct"].dropna().items()
            ]
            spread = m["relative_spread_pct"] or 0.0
            bench_tot = m["benchmark_total_pct"] or 0.0
            bench_ann = m.get("benchmark_ann_pct")
            bench_sub_txt = (
                f"Ann: {bench_ann:+.2f}%" if bench_ann is not None else "Same Timeline"
            )
            beta_val = m["beta"] if m["beta"] is not None else 0.0
            alpha_val = m["alpha_ann_pct"] if m["alpha_ann_pct"] is not None else 0.0

            spread_cls = "pos" if spread > 1e-4 else ("neg" if spread < -1e-4 else "")
            alpha_cls = "pos" if alpha_val > 1e-4 else ("neg" if alpha_val < -1e-4 else "")

            bench_strip_html = "".join(
                [
                    '<div class="benchmark-strip">',
                    f'<div class="bench-item"><span class="bench-lbl">Portfolio TWR</span><span class="bench-val">{m["twr_total_pct"]:+.2f}%</span><span class="bench-sub">Ann: {m["twr_ann_pct"]:+.2f}%</span></div>',
                    f'<div class="bench-item"><span class="bench-lbl">{html.escape(benchmark_choice)}</span><span class="bench-val">{bench_tot:+.2f}%</span><span class="bench-sub">{bench_sub_txt}</span></div>',
                    f'<div class="bench-item"><span class="bench-lbl">Excess Return (Spread)</span><span class="bench-val {spread_cls}">{spread:+.2f}%</span><span class="bench-sub">{"Outperformance" if spread >= 0 else "Underperformance"}</span></div>',
                    f'<div class="bench-item"><span class="bench-lbl">Beta / Ann. Alpha</span><span class="bench-val {alpha_cls}">{beta_val:.2f} / {alpha_val:+.2f}%</span><span class="bench-sub">Calmar: {m["calmar_ratio"]:.2f}</span></div>',
                    "</div>",
                ]
            )
            st.markdown(bench_strip_html, unsafe_allow_html=True)

            render_terminal_timeseries_chart(
                title=f"PORTFOLIO TWR VS. {benchmark_choice.upper()}",
                subtitle="Time-Weighted Return (%) overlaid against selected market benchmark",
                series_data=twr_points,
                chart_type="area",
                currency_symbol="",
                signed_value=True,
                primary_name="Portfolio TWR",
                primary_color="#2962FF",
                secondary_series=[
                    {
                        "name": benchmark_choice,
                        "data": bench_points,
                        "color": "#FFAB00",
                        "line_style": "dashed",
                        "line_type": "curved",
                        "line_width": 2.0,
                        "role": "benchmark",
                    }
                ],
                show_timeframes=True,
                show_zero_line=True,
                privacy_mode=False,
                value_suffix="%",
                height=430,
            )
        else:
            st.warning(
                f"Benchmark data for {benchmark_choice} is temporarily unavailable."
            )
    else:
        render_terminal_timeseries_chart(
            title="PORTFOLIO TIME-WEIGHTED RETURN (TWR)",
            subtitle="Cash-flow adjusted cumulative return (%) • Select a benchmark in the sidebar for Alpha & Beta overlay",
            series_data=twr_points,
            chart_type="area",
            currency_symbol="",
            signed_value=True,
            primary_name="Portfolio TWR",
            primary_color="#2962FF",
            show_timeframes=True,
            show_zero_line=True,
            privacy_mode=False,
            value_suffix="%",
            height=410,
        )

    # 3. Underwater Drawdown Curve
    dd_points = [
        {"time": dt.strftime("%Y-%m-%d"), "value": float(val)}
        for dt, val in series_df["Drawdown_Pct"].dropna().items()
    ]
    render_terminal_timeseries_chart(
        title="DRAWDOWN (UNDERWATER CURVE)",
        subtitle=f"Max Drawdown: {m['max_drawdown_pct']:.2f}% ({peak_lbl} → {trough_lbl}) • {rec_txt} • Calmar: {m['calmar_ratio']:.2f}",
        series_data=dd_points,
        chart_type="area",
        currency_symbol="",
        signed_value=True,
        primary_name="Drawdown",
        primary_color="#FF3B69",
        show_timeframes=True,
        show_zero_line=True,
        privacy_mode=False,
        value_suffix="%",
        height=320,
    )

    # 4. Realized Trade Execution Scorecard
    if scorecard["total_sells"] > 0:
        sc_col1, sc_col2 = st.columns([1.0, 1.35])

        with sc_col1:
            best = scorecard["best_trade"]
            worst = scorecard["worst_trade"]

            def _short_name(tkr: str, fallback: str) -> str:
                return meta_map.get(tkr, {}).get(
                    "short", fallback.split(" • ")[0]
                )

            best_name = html.escape(_short_name(best["ticker"], best["asset"]))
            worst_name = html.escape(_short_name(worst["ticker"], worst["asset"]))

            sc_ccy = str(scorecard.get("currency", "USD")).upper()
            sc_mult = 1.0 if sc_ccy == c_mode else fx_multiplier

            best_val_str = (
                f"{fmt_currency(best['pnl_usd'] * sc_mult, curr_symbol, privacy_mode)} "
                f"({best['roi_pct']:+.1f}%)"
            )
            worst_val_str = (
                f"{fmt_currency(worst['pnl_usd'] * sc_mult, curr_symbol, privacy_mode)} "
                f"({worst['roi_pct']:+.1f}%)"
            )
            avg_win_str = (
                f"{fmt_currency(scorecard['avg_win_usd'] * sc_mult, curr_symbol, privacy_mode)} "
                f"({scorecard['avg_win_pct']:+.1f}%)"
            )
            avg_loss_amt = (
                PRIVACY_MASK
                if privacy_mode
                else f"-{curr_symbol}{scorecard['avg_loss_usd'] * sc_mult:,.2f}"
            )
            avg_loss_str = f"{avg_loss_amt} ({scorecard['avg_loss_pct']:+.1f}%)"

            scorecard_html = "".join(
                [
                    '<div class="scorecard-panel">',
                    '<div class="chart-card-titles">',
                    '<div class="chart-card-title">REALIZED TRADE EXECUTION SCORECARD</div>',
                    f'<div class="chart-card-sub">{scorecard["total_sells"]} sell executions ({scorecard["wins"]} wins, {scorecard["losses"]} losses{f", {be_cnt} breakeven" if be_cnt > 0 else ""})</div>',
                    "</div>",
                    '<div class="trade-hl-row">',
                    '<div class="trade-hl-left"><span class="trade-hl-kicker">Best Realized Trade</span>'
                    f'<span class="trade-hl-name">{best_name}</span>'
                    f'<span class="trade-hl-meta">{best["date"]} &bull; {best["holding_days"]}d hold</span></div>',
                    f'<div class="trade-hl-val pos">{best_val_str}</div>',
                    "</div>",
                    '<div class="trade-hl-row">',
                    '<div class="trade-hl-left"><span class="trade-hl-kicker">Worst Realized Trade</span>'
                    f'<span class="trade-hl-name">{worst_name}</span>'
                    f'<span class="trade-hl-meta">{worst["date"]} &bull; {worst["holding_days"]}d hold</span></div>',
                    f'<div class="trade-hl-val neg">{worst_val_str}</div>',
                    "</div>",
                    '<div class="trade-hl-row">',
                    '<div class="trade-hl-left"><span class="trade-hl-kicker">Avg Winning Trade</span>'
                    f'<span class="trade-hl-meta">{scorecard["wins"]} profitable exits</span></div>',
                    f'<div class="trade-hl-val pos">{avg_win_str}</div>',
                    "</div>",
                    '<div class="trade-hl-row">',
                    '<div class="trade-hl-left"><span class="trade-hl-kicker">Avg Losing Trade</span>'
                    f'<span class="trade-hl-meta">{scorecard["losses"]} losing exits</span></div>',
                    f'<div class="trade-hl-val neg">{avg_loss_str}</div>',
                    "</div>",
                    '<div class="trade-hl-row">',
                    '<div class="trade-hl-left"><span class="trade-hl-kicker">Holding &amp; Payoff Efficiency</span>'
                    f'<span class="trade-hl-meta">Avg Hold: {scorecard["avg_holding_days"]:.0f} days</span></div>',
                    f'<div class="trade-hl-val">{payoff_str} Payoff</div>',
                    "</div>",
                    "</div>",
                ]
            )
            st.markdown(scorecard_html, unsafe_allow_html=True)

        with sc_col2:
            with st.container(key="chart_card_scorecard"):
                render_chart_card_header(
                    "REALIZED TRADE ROI (%) BY EXECUTION",
                    "Percentage return per closed or partial sale execution",
                )
                trades_df = pd.DataFrame(scorecard["trades"])
                trades_df["Short"] = trades_df["ticker"].map(
                    lambda t: meta_map.get(t, {}).get("short", t)
                )
                base_labels = [
                    f"{row['Short']} ({row['date'][2:]})"
                    for _, row in trades_df.iterrows()
                ]
                lbl_totals: dict[str, int] = {}
                for bl in base_labels:
                    lbl_totals[bl] = lbl_totals.get(bl, 0) + 1
                lbl_seen: dict[str, int] = {}
                unique_labels: list[str] = []
                for bl in base_labels:
                    if lbl_totals[bl] > 1:
                        lbl_seen[bl] = lbl_seen.get(bl, 0) + 1
                        unique_labels.append(f"{bl} #{lbl_seen[bl]}")
                    else:
                        unique_labels.append(bl)
                trades_df["Label"] = unique_labels
                trades_df["PnL_Str"] = [
                    PRIVACY_MASK
                    if privacy_mode
                    else fmt_currency(p * sc_mult, curr_symbol)
                    for p in trades_df["pnl_usd"]
                ]
                bar_colors = [
                    "#00E676" if r >= 0 else "#FF3B69" for r in trades_df["roi_pct"]
                ]

                fig_sc = go.Figure(
                    go.Bar(
                        x=trades_df["Label"],
                        y=trades_df["roi_pct"],
                        marker_color=bar_colors,
                        customdata=np.stack(
                            [
                                trades_df["asset"],
                                trades_df["date"],
                                trades_df["holding_days"],
                                trades_df["PnL_Str"],
                            ],
                            axis=-1,
                        ),
                        hovertemplate=(
                            "<b>%{customdata[0]}</b><br>"
                            "Date: %{customdata[1]} (Hold: %{customdata[2]}d)<br>"
                            "Trade ROI: %{y:+.2f}%<br>"
                            "Net P/L: %{customdata[3]}<extra></extra>"
                        ),
                    )
                )
                fig_sc.update_layout(
                    showlegend=False,
                    xaxis_title="",
                    yaxis_title="Realized ROI (%)",
                    yaxis=dict(
                        zeroline=True,
                        zerolinecolor="rgba(148, 163, 184, 0.35)",
                        zerolinewidth=1.5,
                    ),
                    xaxis=dict(tickangle=-35, automargin=True),
                )
                apply_dark_plotly_theme(
                    fig_sc,
                    height=380,
                    margin=dict(t=10, b=30, l=10, r=10),
                    lock_axes=True,
                )
                st.plotly_chart(fig_sc, use_container_width=True, config=PLOTLY_CONFIG)

    # 5. Cumulative Net Profit
    has_try_cols = (
        curr_symbol == "₺"
        and "Total_Net_Profit_TRY" in df_history.columns
        and "Active_Value_TRY" in df_history.columns
        and "Active_Cost_TRY" in df_history.columns
    )
    if has_try_cols:
        profit_series = df_history["Total_Net_Profit_TRY"].astype(float).dropna()
        val_series = df_history["Active_Value_TRY"].astype(float).dropna()
        cost_series = df_history["Active_Cost_TRY"].astype(float).dropna()
    elif curr_symbol == "₺" and "USDTRY" in df_history.columns:
        hist_fx = (
            pd.to_numeric(df_history["USDTRY"], errors="coerce")
            .where(lambda s: s > 0, np.nan)
            .ffill()
            .bfill()
            .fillna(fx_multiplier)
            .astype(float)
        )
        profit_series = (df_history["Total_Net_Profit"] * hist_fx).dropna()
        val_series = (df_history["Active_Value"] * hist_fx).dropna()
        cost_series = (df_history["Active_Cost"] * hist_fx).dropna()
    else:
        profit_series = (df_history["Total_Net_Profit"] * fx_multiplier).dropna()
        val_series = (df_history["Active_Value"] * fx_multiplier).dropna()
        cost_series = (df_history["Active_Cost"] * fx_multiplier).dropna()

    profit_points = [
        {"time": dt.strftime("%Y-%m-%d"), "value": float(val)}
        for dt, val in profit_series.items()
    ]
    render_terminal_timeseries_chart(
        title="CUMULATIVE NET PROFIT",
        subtitle="Realized P/L + Open P/L + Dividends & Yield",
        series_data=profit_points,
        chart_type="area",
        currency_symbol=curr_symbol,
        signed_value=True,
        primary_name="Cumulative Net Profit",
        show_timeframes=True,
        show_zero_line=True,
        privacy_mode=privacy_mode,
        height=430,
    )

    # 6. Active Portfolio Value vs Invested Cost Basis
    val_points = [
        {"time": dt.strftime("%Y-%m-%d"), "value": float(val)}
        for dt, val in val_series.items()
    ]
    cost_points = [
        {"time": dt.strftime("%Y-%m-%d"), "value": float(val)}
        for dt, val in cost_series.items()
    ]
    render_terminal_timeseries_chart(
        title="ACTIVE PORTFOLIO VALUE VS. COST BASIS",
        subtitle="Live Market Value vs. Net Invested Capital",
        series_data=val_points,
        chart_type="area",
        currency_symbol=curr_symbol,
        signed_value=False,
        primary_name="Portfolio Value",
        primary_color="#2962FF",
        secondary_series=[
            {
                "name": "Cost Basis",
                "data": cost_points,
                "color": "#FFAB00",
                "line_style": "dashed",
                "line_type": "steps",
                "line_width": 2.0,
                "role": "cost",
            }
        ],
        show_timeframes=True,
        privacy_mode=privacy_mode,
        height=440,
    )

    # 7. Monthly Net Return Heatmap
    if not profit_series.empty:
        monthly_cum = profit_series.resample("ME").last().dropna()
        monthly_delta = monthly_cum.diff()
        if not monthly_delta.empty:
            monthly_delta.iloc[0] = monthly_cum.iloc[0]
    else:
        monthly_delta = pd.Series(dtype=float, index=pd.DatetimeIndex([]))

    if monthly_delta.empty:
        st.info("No monthly profit data available yet.")
        return

    df_hm = pd.DataFrame(
        {
            "Year": monthly_delta.index.year,
            "Month": monthly_delta.index.month,
            "Net_PnL": monthly_delta.values,
        }
    )

    month_names = [
        "Jan",
        "Feb",
        "Mar",
        "Apr",
        "May",
        "Jun",
        "Jul",
        "Aug",
        "Sep",
        "Oct",
        "Nov",
        "Dec",
    ]
    pivot_hm = df_hm.pivot(index="Year", columns="Month", values="Net_PnL")
    for mo in range(1, 13):
        if mo not in pivot_hm.columns:
            pivot_hm[mo] = np.nan
    pivot_hm = pivot_hm[range(1, 13)]
    pivot_hm.columns = month_names

    z_vals = pivot_hm.values
    if privacy_mode:

        def _masked_cell(v):
            if v > 0.05:
                return "+•••"
            if v < -0.05:
                return "-•••"
            return "•"

        cell_vals = np.where(
            np.isnan(z_vals),
            "",
            np.vectorize(_masked_cell)(np.nan_to_num(z_vals)),
        )
        text_vals = np.where(np.isnan(z_vals), "", PRIVACY_MASK)
    else:
        text_vals = np.where(
            np.isnan(z_vals),
            "",
            np.vectorize(lambda v: f"{fmt_currency(v, curr_symbol)}")(
                np.nan_to_num(z_vals)
            ),
        )

        def _short_cell(v):
            if abs(v) < 0.05:
                return f"{curr_symbol}0"
            sign = "-" if v < 0 else "+"
            return (
                f"{sign}{curr_symbol}{abs(v):,.0f}"
                if abs(v) >= 10
                else f"{sign}{curr_symbol}{abs(v):.1f}"
            )

        cell_vals = np.where(
            np.isnan(z_vals),
            "",
            np.vectorize(_short_cell)(np.nan_to_num(z_vals)),
        )

    finite_vals = z_vals[~np.isnan(z_vals)]
    max_abs = (
        max(abs(float(finite_vals.min())), abs(float(finite_vals.max())), 1.0)
        if finite_vals.size > 0
        else 1.0
    )
    fig_hm = go.Figure(
        data=go.Heatmap(
            z=z_vals,
            x=month_names,
            y=[str(y) for y in pivot_hm.index],
            text=cell_vals,
            customdata=text_vals,
            texttemplate="%{text}",
            textfont={
                "size": 11,
                "family": "SF Mono, Roboto Mono, monospace",
                "color": "#FFFFFF",
            },
            colorscale=[
                [0.0, "#D50000"],
                [0.45, "#5C1A24"],
                [0.5, "#1E2330"],
                [0.55, "#144A2E"],
                [1.0, "#00C853"],
            ],
            zmin=-max_abs,
            zmax=max_abs,
            showscale=False,
            xgap=4,
            ygap=4,
            hovertemplate="<b>Year: %{y} | Month: %{x}</b><br>Monthly Net Change: %{customdata}<extra></extra>",
        )
    )
    fig_hm.update_layout(
        xaxis=dict(side="top", showgrid=False, automargin=True, fixedrange=True),
        yaxis=dict(
            type="category",
            showgrid=False,
            autorange="reversed",
            automargin=True,
            fixedrange=True,
        ),
    )
    apply_dark_plotly_theme(
        fig_hm, height=250, margin=dict(l=10, r=10, t=10, b=10), lock_axes=True
    )
    with st.container(key="chart_card_heatmap"):
        render_chart_card_header(
            f"MONTHLY NET RETURN HEATMAP ({curr_symbol})",
            "Each cell shows the net portfolio profit or loss generated within that calendar month",
        )
        with st.container(key="heatmap_scroll"):
            st.plotly_chart(fig_hm, use_container_width=True, config=PLOTLY_CONFIG)
