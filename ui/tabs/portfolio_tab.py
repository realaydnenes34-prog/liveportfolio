import html
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from config.settings import ALLOCATION_COLORS, ASSET_METADATA, PLOTLY_CONFIG
from core.formatters import (
    PRIVACY_MASK,
    fmt_currency,
    fmt_money,
    fmt_qty,
    style_pnl_cells,
    style_status_cells,
)
from ui.charts import (
    apply_dark_plotly_theme,
    build_sparkline_svg,
    render_chart_card_header,
)


def _render_active_position_cards(
    df_open: pd.DataFrame, curr_symbol: str, privacy_mode: bool
) -> None:
    if df_open.empty:
        return

    st.markdown(
        f'<div class="section-kicker">Active Positions ({len(df_open)})</div>',
        unsafe_allow_html=True,
    )

    grid_cls = "pos-grid single-pos" if len(df_open) == 1 else "pos-grid"
    cards_html = [f'<div class="{grid_cls}">']

    for _, row in df_open.iterrows():
        ticker = str(row["Ticker"])
        meta = ASSET_METADATA.get(ticker, {})
        short_sym = html.escape(meta.get("short", ticker))
        full_name = html.escape(str(row["Asset"]))
        asset_class = html.escape(str(row.get("Asset Class", "Other")))

        live_price = float(row["Current Price"])
        daily_pct = float(row["Daily Change (%)"])
        daily_badge_cls = (
            "pos-badge"
            if daily_pct > 1e-4
            else ("neg-badge" if daily_pct < -1e-4 else "neu-badge")
        )
        spark_svg = build_sparkline_svg(row.get("Sparkline"), width=124, height=34)

        qty_str = fmt_qty(float(row["Quantity"]), privacy_mode=privacy_mode)
        avg_str = fmt_money(float(row["Avg. Cost"]), curr_symbol, privacy_mode)
        val_str = fmt_money(float(row["Current Value"]), curr_symbol, privacy_mode)
        unreal_amt = float(row["Unrealized P/L"])
        unreal_pct = float(row["Unrealized P/L (%)"])
        unreal_str = (
            f"{fmt_currency(unreal_amt, curr_symbol, privacy_mode)} "
            f"({unreal_pct:+.2f}%)"
        )
        unreal_cls = "pos" if unreal_amt > 1e-4 else ("neg" if unreal_amt < -1e-4 else "")
        weight_pct = float(row.get("Weight (%)", 0.0))

        low_52 = row.get("52W Low")
        high_52 = row.get("52W High")
        pos_52 = row.get("52W Pos (%)")

        if (
            low_52 is not None
            and high_52 is not None
            and pos_52 is not None
            and pd.notna(low_52)
            and pd.notna(high_52)
            and high_52 > low_52
        ):
            avg_tick_html = ""
            if not privacy_mode:
                avg_val = float(row["Avg. Cost"])
                avg_pos = max(
                    0.0,
                    min(100.0, ((avg_val - low_52) / (high_52 - low_52)) * 100.0),
                )
                avg_tick_html = (
                    f'<div class="pos-avg-tick" style="left:{avg_pos:.1f}%;" '
                    f'title="Avg Cost: {html.escape(avg_str)}"></div>'
                )
            range_block = (
                '<div class="pos-range-wrap">'
                '<div class="pos-range-head">'
                "<span>52-Week Range</span>"
                f"<span>Avg Cost: {html.escape(avg_str)}</span>"
                "</div>"
                '<div class="pos-range-track">'
                f'<div class="pos-range-fill" style="width:{float(pos_52):.1f}%;"></div>'
                f"{avg_tick_html}"
                f'<div class="pos-range-dot" style="left:{float(pos_52):.1f}%;"></div>'
                "</div>"
                '<div class="pos-range-labels">'
                f"<span>L: {curr_symbol}{float(low_52):,.2f}</span>"
                f"<span>H: {curr_symbol}{float(high_52):,.2f}</span>"
                "</div>"
                "</div>"
            )
        else:
            range_block = ""

        card_html = (
            '<div class="pos-card">'
            '<div class="pos-identity">'
            '<div class="pos-top-line">'
            '<div class="pos-ticker-wrap">'
            f'<span class="pos-symbol">{short_sym}</span>'
            f'<span class="pos-class-pill">{asset_class}</span>'
            "</div>"
            f'<span class="kpi-sub {daily_badge_cls}">{daily_pct:+.2f}% 1D</span>'
            "</div>"
            f'<div class="pos-name">{full_name}</div>'
            '<div class="pos-price-row">'
            '<div class="pos-price-block">'
            f'<span class="pos-live-price">{curr_symbol}{live_price:,.2f}</span>'
            "</div>"
            '<div class="pos-sparkline">'
            f"{spark_svg}"
            '<span class="pos-spark-label">30D Trend</span>'
            "</div>"
            "</div>"
            "</div>"
            '<div class="pos-metrics-grid">'
            '<div class="pos-metric-item">'
            '<span class="pos-metric-lbl">Quantity</span>'
            f'<span class="pos-metric-val">{qty_str}</span>'
            "</div>"
            '<div class="pos-metric-item">'
            '<span class="pos-metric-lbl">Avg. Cost</span>'
            f'<span class="pos-metric-val">{avg_str}</span>'
            "</div>"
            '<div class="pos-metric-item">'
            '<span class="pos-metric-lbl">Market Value</span>'
            f'<span class="pos-metric-val">{val_str}</span>'
            "</div>"
            '<div class="pos-metric-item">'
            '<span class="pos-metric-lbl">Open P/L</span>'
            f'<span class="pos-metric-val {unreal_cls}">{unreal_str}</span>'
            "</div>"
            "</div>"
            '<div class="pos-ranges-col">'
            '<div class="pos-range-wrap">'
            '<div class="pos-range-head">'
            "<span>Portfolio Weight</span>"
            f"<span>{weight_pct:.1f}%</span>"
            "</div>"
            '<div class="pos-weight-bar">'
            f'<div class="pos-weight-fill" style="width:{min(weight_pct, 100.0):.1f}%;"></div>'
            "</div>"
            "</div>"
            f"{range_block}"
            "</div>"
            "</div>"
        )
        cards_html.append(card_html)

    cards_html.append("</div>")
    st.markdown("".join(cards_html), unsafe_allow_html=True)


def render_portfolio_tab(
    df: pd.DataFrame,
    curr_symbol: str,
    hide_closed: bool,
    privacy_mode: bool,
) -> None:
    """Render Tab 1: Active position cards, holdings table, and allocation/return charts."""
    df_open = df[df["Status"] == "OPEN"].sort_values("Current Value", ascending=False)
    _render_active_position_cards(df_open, curr_symbol, privacy_mode)

    head_col, filter_col = st.columns([1.4, 1.0])
    with head_col:
        st.markdown("#### Holdings & Historical Positions")
    with filter_col:
        if hide_closed:
            status_filter = "Open Only"
            st.caption("Showing open positions (sidebar filter active)")
        else:
            status_filter = st.radio(
                "Status Filter",
                options=["All", "Open Only", "Closed & Yield"],
                horizontal=True,
                label_visibility="collapsed",
            )

    st.markdown('<div style="height:8px;"></div>', unsafe_allow_html=True)

    if status_filter == "Open Only":
        df_display = df[df["Status"] == "OPEN"].copy()
    elif status_filter == "Closed & Yield":
        df_display = df[df["Status"] != "OPEN"].copy()
    else:
        df_display = df.copy()

    status_rank = {"OPEN": 0, "PASSIVE INCOME": 1, "CLOSED": 2}
    df_display["_sort_rank"] = df_display["Status"].map(status_rank).fillna(3)
    df_display = df_display.sort_values(
        by=["_sort_rank", "Total Net Return"], ascending=[True, False]
    ).drop(columns=["_sort_rank"])

    if df_display.empty:
        st.info("No holdings match the active filter.")
    else:
        masked_cols = [
            "Quantity",
            "Avg. Cost",
            "Daily P/L",
            "Total Cost",
            "Current Value",
            "Unrealized P/L",
            "Realized P/L",
            "Dividends",
            "Total Net Return",
        ]

        df_table = df_display.copy()
        df_table["Sparkline"] = df_table["Sparkline"].apply(
            lambda s: s if isinstance(s, list) and len(s) >= 2 else []
        )

        if privacy_mode:
            for col in masked_cols:
                df_table[col] = PRIVACY_MASK
            pnl_cols = ["Daily Change (%)", "Unrealized P/L (%)", "Total ROI (%)"]
            col_cfg = {
                "Asset": st.column_config.TextColumn("Asset"),
                "Asset Class": st.column_config.TextColumn("Class"),
                "Status": st.column_config.TextColumn("Status"),
                "Weight (%)": st.column_config.ProgressColumn(
                    "Weight", format="%.1f%%", min_value=0.0, max_value=100.0
                ),
                "Sparkline": st.column_config.LineChartColumn("30D Trend"),
                "Quantity": st.column_config.TextColumn("Quantity"),
                "Avg. Cost": st.column_config.TextColumn(f"Avg. Cost ({curr_symbol})"),
                "Current Price": st.column_config.NumberColumn(
                    f"Market Price ({curr_symbol})", format=f"{curr_symbol}%.2f"
                ),
                "Daily Change (%)": st.column_config.NumberColumn(
                    "Daily (%)", format="%.2f%%"
                ),
                "Daily P/L": st.column_config.TextColumn(f"Daily P/L ({curr_symbol})"),
                "Total Cost": st.column_config.TextColumn(f"Cost Basis ({curr_symbol})"),
                "Current Value": st.column_config.TextColumn(
                    f"Market Value ({curr_symbol})"
                ),
                "Unrealized P/L": st.column_config.TextColumn(
                    f"Open P/L ({curr_symbol})"
                ),
                "Unrealized P/L (%)": st.column_config.NumberColumn(
                    "Open P/L (%)", format="%.2f%%"
                ),
                "Realized P/L": st.column_config.TextColumn(
                    f"Realized P/L ({curr_symbol})"
                ),
                "Dividends": st.column_config.TextColumn(
                    f"Div & Yield ({curr_symbol})"
                ),
                "Total Net Return": st.column_config.TextColumn(
                    f"Net Return ({curr_symbol})"
                ),
                "Total ROI (%)": st.column_config.NumberColumn(
                    "Total ROI (%)", format="%.2f%%"
                ),
            }
        else:
            pnl_cols = [
                "Daily Change (%)",
                "Daily P/L",
                "Unrealized P/L",
                "Unrealized P/L (%)",
                "Realized P/L",
                "Total Net Return",
                "Total ROI (%)",
            ]
            col_cfg = {
                "Asset": st.column_config.TextColumn("Asset"),
                "Asset Class": st.column_config.TextColumn("Class"),
                "Status": st.column_config.TextColumn("Status"),
                "Weight (%)": st.column_config.ProgressColumn(
                    "Weight", format="%.1f%%", min_value=0.0, max_value=100.0
                ),
                "Sparkline": st.column_config.LineChartColumn("30D Trend"),
                "Quantity": st.column_config.NumberColumn("Quantity", format="%.4f"),
                "Avg. Cost": st.column_config.NumberColumn(
                    f"Avg. Cost ({curr_symbol})", format=f"{curr_symbol}%.2f"
                ),
                "Current Price": st.column_config.NumberColumn(
                    f"Market Price ({curr_symbol})", format=f"{curr_symbol}%.2f"
                ),
                "Daily Change (%)": st.column_config.NumberColumn(
                    "Daily (%)", format="%.2f%%"
                ),
                "Daily P/L": st.column_config.NumberColumn(
                    f"Daily P/L ({curr_symbol})", format=f"{curr_symbol}%.2f"
                ),
                "Total Cost": st.column_config.NumberColumn(
                    f"Cost Basis ({curr_symbol})", format=f"{curr_symbol}%.2f"
                ),
                "Current Value": st.column_config.NumberColumn(
                    f"Market Value ({curr_symbol})", format=f"{curr_symbol}%.2f"
                ),
                "Unrealized P/L": st.column_config.NumberColumn(
                    f"Open P/L ({curr_symbol})", format=f"{curr_symbol}%.2f"
                ),
                "Unrealized P/L (%)": st.column_config.NumberColumn(
                    "Open P/L (%)", format="%.2f%%"
                ),
                "Realized P/L": st.column_config.NumberColumn(
                    f"Realized P/L ({curr_symbol})", format=f"{curr_symbol}%.2f"
                ),
                "Dividends": st.column_config.NumberColumn(
                    f"Div & Yield ({curr_symbol})", format=f"{curr_symbol}%.2f"
                ),
                "Total Net Return": st.column_config.NumberColumn(
                    f"Net Return ({curr_symbol})", format=f"{curr_symbol}%.2f"
                ),
                "Total ROI (%)": st.column_config.NumberColumn(
                    "Total ROI (%)", format="%.2f%%"
                ),
            }

        try:
            styled_table = (
                df_table.style.map(style_pnl_cells, subset=pnl_cols).map(
                    style_status_cells, subset=["Status"]
                )
            )
        except AttributeError:
            styled_table = (
                df_table.style.applymap(style_pnl_cells, subset=pnl_cols).applymap(
                    style_status_cells, subset=["Status"]
                )
            )

        st.dataframe(
            styled_table,
            use_container_width=True,
            hide_index=True,
            column_order=[
                "Asset",
                "Asset Class",
                "Status",
                "Weight (%)",
                "Sparkline",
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
                "Total Net Return",
                "Total ROI (%)",
            ],
            column_config=col_cfg,
        )

    st.markdown("---")
    col_pie, col_bar = st.columns([1, 1.45])

    with col_pie:
        df_pie = df[df["Current Value"] > 0]
        with st.container(key="chart_card_pie"):
            render_chart_card_header(
                "ACTIVE ASSET ALLOCATION",
                f"{len(df_pie)} open position(s) • Current market weight"
                if not df_pie.empty
                else "Current market weight",
            )
            if not df_pie.empty:
                total_pie_val = float(df_pie["Current Value"].sum())
                fig_pie = px.pie(
                    df_pie,
                    values="Current Value",
                    names="Asset",
                    hole=0.62,
                    color_discrete_sequence=ALLOCATION_COLORS,
                )
                hover_tpl = (
                    "<b>%{label}</b><br>Share: %{percent}<extra></extra>"
                    if privacy_mode
                    else f"<b>%{{label}}</b><br>Value: {curr_symbol}%{{value:,.2f}}<br>Share: %{{percent}}<extra></extra>"
                )
                center_val = (
                    PRIVACY_MASK if privacy_mode else f"{curr_symbol}{total_pie_val:,.2f}"
                )
                fig_pie.update_traces(
                    textposition="inside",
                    textinfo="percent",
                    insidetextorientation="horizontal",
                    marker=dict(line=dict(color="#141824", width=2.5)),
                    hovertemplate=hover_tpl,
                )
                fig_pie.update_layout(
                    showlegend=True,
                    uniformtext=dict(minsize=10, mode="hide"),
                    legend=dict(
                        orientation="h",
                        yanchor="top",
                        y=-0.02,
                        xanchor="center",
                        x=0.5,
                        font=dict(color="#CBD5E1", size=11),
                    ),
                    annotations=[
                        dict(
                            text=f"<b>{center_val}</b><br><span style='font-size:10px;color:#9AA4B2'>TOTAL VALUE</span>",
                            x=0.5,
                            y=0.5,
                            font=dict(
                                size=15,
                                color="#FFFFFF",
                                family="SF Mono, Roboto Mono, monospace",
                            ),
                            showarrow=False,
                        )
                    ],
                )
                apply_dark_plotly_theme(
                    fig_pie,
                    height=450,
                    margin=dict(t=15, b=40, l=10, r=10),
                    lock_axes=False,
                )
                st.plotly_chart(fig_pie, use_container_width=True, config=PLOTLY_CONFIG)
            else:
                st.info("No active positions currently open.")

    with col_bar:
        with st.container(key="chart_card_bar"):
            sub_txt = (
                "All-time ROI (%) by asset (amounts masked in Privacy Mode)"
                if privacy_mode
                else f"All-time cumulative net return ({curr_symbol})"
            )
            render_chart_card_header(
                "NET RETURN CONTRIBUTION BY ASSET",
                sub_txt,
            )

            sort_col = "Total ROI (%)" if privacy_mode else "Total Net Return"
            df_bar = df.sort_values(sort_col, ascending=True).copy()
            df_bar["Short"] = df_bar["Asset"].astype(str).str.split(" • ").str[0]

            if privacy_mode:
                metric_vals = df_bar["Total ROI (%)"]
                bar_colors = [
                    "#00E676" if v >= 0 else "#FF3B69" for v in metric_vals
                ]
                max_v = max(float(metric_vals.max()), 10.0)
                min_v = min(float(metric_vals.min()), -10.0)
                bar_texts = [f"  {r:+.1f}%" for r in metric_vals]
                hover_bar = "<b>%{customdata}</b><br>Total ROI: %{x:+.2f}%<extra></extra>"
                xaxis_lbl = "Total ROI (%)"
                x_range = [min_v * 1.45, max_v * 1.32]
            else:
                metric_vals = df_bar["Total Net Return"]
                bar_colors = [
                    "#00E676" if v >= 0 else "#FF3B69" for v in metric_vals
                ]
                max_v = max(float(metric_vals.max()), 10.0)
                min_v = min(float(metric_vals.min()), -10.0)
                bar_texts = [
                    f"  {fmt_currency(v, curr_symbol)} ({r:+.1f}%)"
                    if abs(r) > 0.01
                    else f"  {fmt_currency(v, curr_symbol)}"
                    for v, r in zip(df_bar["Total Net Return"], df_bar["Total ROI (%)"])
                ]
                hover_bar = f"<b>%{{customdata}}</b><br>Net Return: {curr_symbol}%{{x:,.2f}}<extra></extra>"
                xaxis_lbl = f"Total Net Return ({curr_symbol})"
                x_range = [min_v * 3.5, max_v * 1.32]

            fig_bar = go.Figure(
                go.Bar(
                    x=metric_vals,
                    y=df_bar["Short"],
                    orientation="h",
                    marker_color=bar_colors,
                    customdata=df_bar["Asset"],
                    hovertemplate=hover_bar,
                )
            )
            fig_bar.add_trace(
                go.Scatter(
                    x=[max(float(v), 0.0) for v in metric_vals],
                    y=df_bar["Short"],
                    mode="text",
                    text=bar_texts,
                    textposition="middle right",
                    textfont=dict(
                        size=11,
                        family="SF Mono, Roboto Mono, monospace",
                        color=[
                            "#00E676"
                            if v > 1e-4
                            else ("#FF3B69" if v < -1e-4 else "#CBD5E1")
                            for v in metric_vals
                        ],
                    ),
                    hoverinfo="skip",
                    cliponaxis=False,
                )
            )
            fig_bar.update_layout(
                showlegend=False,
                bargap=0.26,
                xaxis_title=xaxis_lbl,
                yaxis_title="",
                xaxis=dict(
                    range=x_range,
                    zeroline=True,
                    zerolinecolor="rgba(148, 163, 184, 0.35)",
                    zerolinewidth=1.5,
                ),
                yaxis=dict(automargin=True),
            )
            apply_dark_plotly_theme(
                fig_bar,
                height=450,
                margin=dict(t=10, b=20, l=10, r=90),
                lock_axes=True,
            )
            st.plotly_chart(fig_bar, use_container_width=True, config=PLOTLY_CONFIG)
