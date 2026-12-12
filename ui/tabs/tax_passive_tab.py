import pandas as pd
import plotly.express as px
import streamlit as st

from config.settings import ASSET_NAMES, PLOTLY_CONFIG, TAX_COLORS
from core.accounting import run_accounting_engine
from core.formatters import PRIVACY_MASK, fmt_currency, fmt_money
from ui.charts import apply_dark_plotly_theme, render_chart_card_header


def render_tax_passive_tab(
    portfolio_transactions: dict,
    raw_transactions: dict,
    cost_method: str,
    all_time_net_profit: float,
    fx_multiplier: float,
    curr_symbol: str,
    privacy_mode: bool,
) -> None:
    """Render Tab 6: Withholding tax, commissions, WAC vs FIFO comparison & passive income."""
    st.markdown("#### Tax (Withholding), Commissions & Passive Income Analytics")

    fee_records = []
    passive_records = []

    for ticker, txs in portfolio_transactions.items():
        asset_label = ASSET_NAMES.get(ticker, ticker)
        for tx in txs:
            f_usd = tx.get("Fee", 0.0)
            f_try = tx.get("Fee_TRY", None)
            f_type = tx.get("Fee_Type", "Commission / Tax")
            div_usd = tx.get("Dividend", 0.0)

            if f_usd > 0 or (f_try is not None and f_try > 0):
                fee_records.append(
                    {
                        "Date": tx["Date"],
                        "Asset": asset_label,
                        "Category": f_type,
                        "Amount_USD": f_usd,
                        "Original_TRY": f_try if f_try is not None else 0.0,
                        "Details": tx.get("Note", ""),
                    }
                )

            if div_usd > 0:
                passive_records.append(
                    {
                        "Date": pd.to_datetime(tx["Date"]),
                        "Month": pd.to_datetime(tx["Date"]).strftime("%Y-%m"),
                        "Asset": asset_label,
                        "Income Type": "DRIP (Reinvested Shares)"
                        if tx.get("Action") == "DRIP"
                        else "Cash Dividends / Yield",
                        "Amount_USD": div_usd,
                        "Note": tx.get("Note", ""),
                    }
                )

    df_fees = pd.DataFrame(fee_records)
    df_passive = pd.DataFrame(passive_records)

    total_fees_val = (
        (df_fees["Amount_USD"].sum() * fx_multiplier) if not df_fees.empty else 0.0
    )
    total_stopaj_try = (
        df_fees[df_fees["Category"] == "Withholding Tax"]["Original_TRY"].sum()
        if not df_fees.empty
        else 0.0
    )
    total_us_comm_usd = (
        df_fees[df_fees["Category"] == "US Brokerage Commission"]["Amount_USD"].sum()
        if not df_fees.empty
        else 0.0
    )
    total_aninda_try = (
        df_fees[df_fees["Category"] == "Instant Cash & Commission"]["Original_TRY"].sum()
        if not df_fees.empty
        else 0.0
    )

    gross_profit_before_fees = all_time_net_profit + total_fees_val
    fee_drag_pct = (
        (total_fees_val / gross_profit_before_fees * 100.0)
        if gross_profit_before_fees > 0
        else 0.0
    )

    gross_str = fmt_money(gross_profit_before_fees, curr_symbol, privacy_mode)
    fees_str = (
        PRIVACY_MASK if privacy_mode else f"-{curr_symbol}{total_fees_val:,.2f}"
    )
    withhold_str = (
        PRIVACY_MASK if privacy_mode else f"₺{total_stopaj_try:,.2f}"
    )
    comm_str = (
        PRIVACY_MASK
        if privacy_mode
        else f"${total_us_comm_usd:,.2f} + ₺{total_aninda_try:,.2f}"
    )

    kpi_html = "".join(
        [
            '<div class="kpi-grid">',
            f'<div class="kpi-card"><div class="kpi-title">Gross Profit (Pre-Fee)</div><div class="kpi-value">{gross_str}</div><div class="kpi-sub pos-badge">All-Time Gross Generation</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">Total Tax &amp; Commissions</div><div class="kpi-value">{fees_str}</div><div class="kpi-sub neg-badge">{fee_drag_pct:.2f}% Fee Drag on Gross Profit</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">Fund &amp; Yield Withholding Tax</div><div class="kpi-value">{withhold_str}</div><div class="kpi-sub neu-badge">Official Statutory Tax Deducted</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">US Brokerage &amp; Instant Cash Fees</div><div class="kpi-value">{comm_str}</div><div class="kpi-sub neu-badge">Execution &amp; Settlement Charges</div></div>',
            "</div>",
        ]
    )
    st.markdown(kpi_html, unsafe_allow_html=True)

    # Cost Basis Tax Comparison Strip (WAC vs FIFO)
    wac_txs = run_accounting_engine(raw_transactions, method="WAC")
    fifo_txs = run_accounting_engine(raw_transactions, method="FIFO")
    wac_realized = (
        sum(
            float(tx.get("Realized_Profit", 0.0))
            for lst in wac_txs.values()
            for tx in lst
        )
        * fx_multiplier
    )
    fifo_realized = (
        sum(
            float(tx.get("Realized_Profit", 0.0))
            for lst in fifo_txs.values()
            for tx in lst
        )
        * fx_multiplier
    )
    tax_delta = fifo_realized - wac_realized
    delta_cls = "pos" if tax_delta > 1e-4 else ("neg" if tax_delta < -1e-4 else "")
    delta_note = (
        "FIFO realizes higher taxable gain"
        if tax_delta > 1e-4
        else ("FIFO realizes lower taxable gain" if tax_delta < -1e-4 else "Identical realized basis")
    )

    basis_strip_html = "".join(
        [
            '<div class="benchmark-strip">',
            f'<div class="bench-item"><span class="bench-lbl">Active Tax Basis Engine</span><span class="bench-val">AUTO-{cost_method}</span><span class="bench-sub">Switchable in sidebar</span></div>',
            f'<div class="bench-item"><span class="bench-lbl">WAC Realized P/L</span><span class="bench-val">{fmt_currency(wac_realized, curr_symbol, privacy_mode)}</span><span class="bench-sub">Weighted Average Cost</span></div>',
            f'<div class="bench-item"><span class="bench-lbl">FIFO Realized P/L</span><span class="bench-val">{fmt_currency(fifo_realized, curr_symbol, privacy_mode)}</span><span class="bench-sub">First-In, First-Out Lots</span></div>',
            f'<div class="bench-item"><span class="bench-lbl">Tax Basis Delta (FIFO - WAC)</span><span class="bench-val {delta_cls}">{fmt_currency(tax_delta, curr_symbol, privacy_mode)}</span><span class="bench-sub">{delta_note}</span></div>',
            "</div>",
        ]
    )
    st.markdown(basis_strip_html, unsafe_allow_html=True)

    col_tax1, col_tax2 = st.columns([1, 1.2])

    with col_tax1:
        with st.container(key="chart_card_tax"):
            render_chart_card_header(
                "TAX & FEE BREAKDOWN",
                "Distribution of withholding taxes and trading commissions",
            )
            if not df_fees.empty:
                df_fee_grp = df_fees.groupby("Category", as_index=False)[
                    "Amount_USD"
                ].sum()
                df_fee_grp["Display_Amount"] = (
                    df_fee_grp["Amount_USD"] * fx_multiplier
                )
                fig_tax = px.pie(
                    df_fee_grp,
                    values="Display_Amount",
                    names="Category",
                    hole=0.62,
                    color_discrete_sequence=TAX_COLORS,
                )
                hover_tax = (
                    "<b>%{label}</b><br>Share: %{percent}<extra></extra>"
                    if privacy_mode
                    else f"<b>%{{label}}</b><br>Amount: {curr_symbol}%{{value:,.2f}}<br>Share: %{{percent}}<extra></extra>"
                )
                center_tax = (
                    PRIVACY_MASK
                    if privacy_mode
                    else f"-{curr_symbol}{total_fees_val:,.2f}"
                )
                fig_tax.update_traces(
                    textposition="inside",
                    textinfo="percent",
                    insidetextorientation="horizontal",
                    marker=dict(line=dict(color="#141824", width=2.5)),
                    hovertemplate=hover_tax,
                )
                fig_tax.update_layout(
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
                            text=f"<b>{center_tax}</b><br><span style='font-size:10px;color:#9AA4B2'>TOTAL FEES</span>",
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
                    fig_tax,
                    height=360,
                    margin=dict(t=10, b=35, l=10, r=10),
                    lock_axes=False,
                )
                st.plotly_chart(fig_tax, use_container_width=True, config=PLOTLY_CONFIG)
            else:
                st.info("No fee or tax records found.")

    with col_tax2:
        with st.container(key="chart_card_passive"):
            render_chart_card_header(
                "MONTHLY PASSIVE INCOME FLOW",
                "Dividends, DRIP & Cash Yield distributions",
            )
            if not df_passive.empty:
                df_passive_plot = df_passive.copy()
                df_passive_plot["Display_Amount"] = (
                    df_passive_plot["Amount_USD"] * fx_multiplier
                )
                fig_pas = px.bar(
                    df_passive_plot,
                    x="Month",
                    y="Display_Amount",
                    color="Income Type",
                    barmode="stack",
                    text_auto=False if privacy_mode else ".2f",
                    color_discrete_map={
                        "DRIP (Reinvested Shares)": "#00E676",
                        "Cash Dividends / Yield": "#2962FF",
                    },
                )
                fig_pas.update_traces(
                    textfont=dict(
                        color="#F8FAFC",
                        size=11,
                        family="SF Mono, Roboto Mono, monospace",
                    ),
                    marker_line_width=0,
                )
                if privacy_mode:
                    fig_pas.update_traces(
                        hovertemplate="<b>%{x}</b><br>Amount: •••••<extra></extra>"
                    )
                    fig_pas.update_yaxes(showticklabels=False)
                else:
                    fig_pas.update_traces(
                        hovertemplate=f"<b>%{{x}}</b><br>Income: {curr_symbol}%{{y:,.2f}}<extra></extra>"
                    )
                fig_pas.update_layout(
                    xaxis_title="Period",
                    yaxis_title="Passive Income (Masked)"
                    if privacy_mode
                    else f"Passive Income ({curr_symbol})",
                    legend=dict(
                        orientation="h",
                        yanchor="top",
                        y=-0.25,
                        xanchor="center",
                        x=0.5,
                        title_text="",
                        font=dict(color="#CBD5E1", size=11),
                    ),
                )
                apply_dark_plotly_theme(
                    fig_pas,
                    height=360,
                    margin=dict(t=15, b=10, l=10, r=10),
                    lock_axes=True,
                )
                st.plotly_chart(fig_pas, use_container_width=True, config=PLOTLY_CONFIG)
            else:
                st.info("No passive income records found.")

    st.markdown("---")
    st.markdown("#### Detailed Tax & Commission Ledger")
    if not df_fees.empty:
        df_fees_disp = df_fees.sort_values("Date", ascending=False).copy()
        amt_col_name = f"Amount ({curr_symbol})"
        if privacy_mode:
            df_fees_disp[amt_col_name] = PRIVACY_MASK
            df_fees_disp["Original TRY (₺)"] = PRIVACY_MASK
            df_fees_disp["Details"] = PRIVACY_MASK
        else:
            df_fees_disp[amt_col_name] = (
                df_fees_disp["Amount_USD"] * fx_multiplier
            ).map(lambda x: f"{curr_symbol}{x:,.2f}")
            df_fees_disp["Original TRY (₺)"] = df_fees_disp["Original_TRY"].apply(
                lambda x: f"₺{x:,.2f}" if x > 0 else "-"
            )
        st.dataframe(
            df_fees_disp[
                [
                    "Date",
                    "Asset",
                    "Category",
                    amt_col_name,
                    "Original TRY (₺)",
                    "Details",
                ]
            ],
            use_container_width=True,
            hide_index=True,
        )
