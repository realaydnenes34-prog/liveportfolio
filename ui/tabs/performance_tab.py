import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from config.settings import BENCHMARK_OPTIONS, PLOTLY_CONFIG
from core.formatters import PRIVACY_MASK, fmt_currency
from services.market_data import fetch_historical_chart_data
from ui.charts import (
    apply_dark_plotly_theme,
    render_chart_card_header,
    render_terminal_timeseries_chart,
)


def render_performance_tab(
    portfolio_transactions: dict,
    benchmark_choice: str,
    fx_multiplier: float,
    curr_symbol: str,
    privacy_mode: bool,
) -> None:
    """Render Tab 2: Cumulative net profit, portfolio vs cost, benchmark ref, and heatmap."""
    selected_b_ticker = BENCHMARK_OPTIONS.get(benchmark_choice)
    df_history = fetch_historical_chart_data(portfolio_transactions, selected_b_ticker)

    if df_history.empty:
        st.info("No historical performance data available.")
        return

    # 1. Cumulative Net Profit
    profit_series = (df_history["Total_Net_Profit"] * fx_multiplier).dropna()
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
        height=445,
    )

    # 2. Active Portfolio Value vs Invested Cost Basis
    val_series = (df_history["Active_Value"] * fx_multiplier).dropna()
    cost_series = (df_history["Active_Cost"] * fx_multiplier).dropna()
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
        height=460,
    )

    # 3. Benchmark Reference Performance (when selected in sidebar)
    if selected_b_ticker:
        if "Benchmark (%)" in df_history.columns and not df_history["Benchmark (%)"].dropna().empty:
            bench_series = df_history["Benchmark (%)"].dropna()
            bench_points = [
                {"time": dt.strftime("%Y-%m-%d"), "value": float(val)}
                for dt, val in bench_series.items()
            ]
            render_terminal_timeseries_chart(
                title=f"BENCHMARK REFERENCE • {benchmark_choice.upper()}",
                subtitle="Cumulative benchmark return (%) over portfolio timeline • TWR/XIRR alpha overlay coming in Phase 2",
                series_data=bench_points,
                chart_type="area",
                currency_symbol="",
                signed_value=True,
                primary_name=benchmark_choice,
                primary_color="#00B0FF",
                show_timeframes=True,
                show_zero_line=True,
                privacy_mode=False,
                value_suffix="%",
                height=400,
            )
        else:
            st.warning(f"Benchmark data for {benchmark_choice} is temporarily unavailable.")

    # 4. Monthly Net Return Heatmap
    monthly_cum = (df_history["Total_Net_Profit"] * fx_multiplier).resample("ME").last()
    monthly_delta = monthly_cum.diff()
    monthly_delta.iloc[0] = monthly_cum.iloc[0]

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
    for m in range(1, 13):
        if m not in pivot_hm.columns:
            pivot_hm[m] = np.nan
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

    max_abs = max(abs(np.nanmin(z_vals)), abs(np.nanmax(z_vals)), 1.0)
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
