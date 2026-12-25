import pandas as pd
import plotly.express as px
import streamlit as st

from config.settings import (
    ASSET_NAMES,
    DEFAULT_USD_TRY_FALLBACK,
    PLOTLY_CONFIG,
    TAX_COLORS,
)
from core.accounting import run_accounting_engine, run_try_accounting_engine
from core.formatters import PRIVACY_MASK, fmt_currency, fmt_money
from ui.charts import (
    apply_dark_plotly_theme,
    render_chart_card_header,
    render_donut_chart,
)


def build_fee_records(
    portfolio_transactions: dict,
    disp_txs: dict | None,
    is_try_mode: bool,
    fx_multiplier: float,
    fallback_fx: float = DEFAULT_USD_TRY_FALLBACK,
    asset_names: dict | None = None,
) -> list[dict]:
    """Collect fee/tax records including small TRY-only fees (Fee==0, Fee_TRY>0) and default Fee_Type."""
    names_map = asset_names or ASSET_NAMES
    eff_fx = (
        float(fallback_fx)
        if (fallback_fx and float(fallback_fx) > 0)
        else DEFAULT_USD_TRY_FALLBACK
    )
    disp_map = disp_txs or {}
    records: list[dict] = []

    for ticker, txs in portfolio_transactions.items():
        asset_label = names_map.get(ticker, ticker)
        disp_list = disp_map.get(ticker, [])
        for idx_tx, tx in enumerate(txs):
            f_usd = float(tx.get("Fee", 0.0) or 0.0)
            f_try = tx.get("Fee_TRY", None)
            f_try_val = float(f_try) if f_try is not None else 0.0
            d_tx = disp_list[idx_tx] if idx_tx < len(disp_list) else None
            f_type = (
                tx.get("Fee_Type")
                or (d_tx.get("Fee_Type") if d_tx is not None else None)
                or "Commission / Tax"
            )

            if is_try_mode:
                if d_tx is not None:
                    f_disp = float(d_tx.get("Fee", 0.0) or 0.0)
                elif f_try_val > 0:
                    f_disp = f_try_val
                else:
                    f_disp = f_usd * fx_multiplier
            else:
                f_usd_eff = (
                    f_usd
                    if f_usd > 0
                    else (f_try_val / eff_fx if f_try_val > 0 else 0.0)
                )
                f_disp = f_usd_eff * fx_multiplier

            if f_usd > 0 or f_try_val > 0 or f_disp > 0:
                amt_usd_eff = (
                    f_usd
                    if f_usd > 0
                    else (f_try_val / eff_fx if f_try_val > 0 else 0.0)
                )
                records.append(
                    {
                        "Date": tx["Date"],
                        "Asset": asset_label,
                        "Category": f_type,
                        "Amount_USD": amt_usd_eff,
                        "Amount_Display": f_disp,
                        "Original_TRY": f_try_val,
                        "Details": tx.get("Note", ""),
                    }
                )
    return records


def render_tax_passive_tab(
    portfolio_transactions: dict,
    raw_transactions: dict,
    cost_method: str,
    all_time_net_profit: float,
    fx_multiplier: float,
    curr_symbol: str,
    privacy_mode: bool,
    asset_names: dict | None = None,
    portfolio_transactions_try: dict | None = None,
    fx_rates: dict[str, float] | None = None,
    fallback_fx: float = DEFAULT_USD_TRY_FALLBACK,
) -> None:
    """Render Tab 6: Withholding tax, commissions, WAC vs FIFO comparison & passive income."""
    st.markdown("#### Tax (Withholding), Commissions & Passive Income Analytics")

    names_map = asset_names or ASSET_NAMES
    is_try_mode = curr_symbol == "₺"
    disp_txs = (
        (
            portfolio_transactions_try
            if portfolio_transactions_try is not None
            else run_try_accounting_engine(
                raw_transactions or portfolio_transactions,
                method=cost_method,
                fx_rates=fx_rates,
                fallback_fx=fallback_fx,
            )
        )
        if is_try_mode
        else portfolio_transactions
    )

    fee_records = build_fee_records(
        portfolio_transactions=portfolio_transactions,
        disp_txs=disp_txs,
        is_try_mode=is_try_mode,
        fx_multiplier=fx_multiplier,
        fallback_fx=fallback_fx,
        asset_names=names_map,
    )
    passive_records = []

    for ticker, txs in portfolio_transactions.items():
        asset_label = names_map.get(ticker, ticker)
        disp_list = disp_txs.get(ticker, [])
        for idx_tx, tx in enumerate(txs):
            div_usd = float(tx.get("Dividend", 0.0) or 0.0)
            d_tx = disp_list[idx_tx] if idx_tx < len(disp_list) else None

            if is_try_mode:
                div_disp = (
                    float(d_tx.get("Dividend", 0.0) or 0.0)
                    if d_tx is not None
                    else div_usd * fx_multiplier
                )
            else:
                div_disp = div_usd * fx_multiplier

            if div_usd > 0 or div_disp > 0:
                passive_records.append(
                    {
                        "Date": pd.to_datetime(tx["Date"]),
                        "Month": pd.to_datetime(tx["Date"]).strftime("%Y-%m"),
                        "Asset": asset_label,
                        "Income Type": "DRIP (Reinvested Shares)"
                        if tx.get("Action") == "DRIP"
                        else "Cash Dividends / Yield",
                        "Amount_USD": div_usd,
                        "Amount_Display": div_disp,
                        "Note": tx.get("Note", ""),
                    }
                )

    df_fees = pd.DataFrame(fee_records)
    df_passive = pd.DataFrame(passive_records)

    total_fees_val = (
        float(df_fees["Amount_Display"].sum()) if not df_fees.empty else 0.0
    )
    if not df_fees.empty:
        cat_lower = df_fees["Category"].astype(str).str.lower()
        is_withholding = cat_lower.str.contains("withholding|stopaj", regex=True)

        df_wh = df_fees[is_withholding]
        df_other = df_fees[~is_withholding]

        wh_try = float(df_wh["Original_TRY"].sum())
        wh_usd_only = float(
            df_wh.loc[df_wh["Original_TRY"] <= 0, "Amount_USD"].sum()
        )
        other_try = float(df_other["Original_TRY"].sum())
        other_usd_only = float(
            df_other.loc[df_other["Original_TRY"] <= 0, "Amount_USD"].sum()
        )
    else:
        wh_try, wh_usd_only, other_try, other_usd_only = 0.0, 0.0, 0.0, 0.0

    if is_try_mode:
        deducted_fees_val = total_fees_val
    else:
        deducted_fees_val = (
            sum(
                float(tx.get("Fee", 0.0) or 0.0)
                for txs in portfolio_transactions.values()
                for tx in txs
            )
            * fx_multiplier
        )

    gross_profit_before_fees = all_time_net_profit + deducted_fees_val
    fee_drag_pct = (
        (deducted_fees_val / gross_profit_before_fees * 100.0)
        if gross_profit_before_fees > 0
        else 0.0
    )

    gross_str = fmt_money(gross_profit_before_fees, curr_symbol, privacy_mode)
    fees_str = (
        PRIVACY_MASK if privacy_mode else f"-{curr_symbol}{total_fees_val:,.2f}"
    )

    if privacy_mode:
        withhold_str = PRIVACY_MASK
        comm_str = PRIVACY_MASK
    else:
        if wh_try > 0 and wh_usd_only > 0:
            withhold_str = f"₺{wh_try:,.2f} + ${wh_usd_only:,.2f}"
        elif wh_usd_only > 0:
            withhold_str = f"${wh_usd_only:,.2f}"
        else:
            withhold_str = f"₺{wh_try:,.2f}"

        if other_usd_only > 0 and other_try > 0:
            comm_str = f"${other_usd_only:,.2f} + ₺{other_try:,.2f}"
        elif other_try > 0:
            comm_str = f"₺{other_try:,.2f}"
        else:
            comm_str = f"${other_usd_only:,.2f}"

    kpi_html = "".join(
        [
            '<div class="kpi-grid">',
            f'<div class="kpi-card"><div class="kpi-title">Gross Profit (Pre-Fee)</div><div class="kpi-value">{gross_str}</div><div class="kpi-sub pos-badge">All-Time Gross Generation</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">Total Tax &amp; Commissions</div><div class="kpi-value">{fees_str}</div><div class="kpi-sub neg-badge">{fee_drag_pct:.2f}% Fee Drag on Gross Profit</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">Fund &amp; Yield Withholding Tax</div><div class="kpi-value">{withhold_str}</div><div class="kpi-sub neu-badge">Official Statutory Tax Deducted</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">Brokerage &amp; Settlement Fees</div><div class="kpi-value">{comm_str}</div><div class="kpi-sub neu-badge">Execution, BIST &amp; Instant Cash Charges</div></div>',
            "</div>",
        ]
    )
    st.markdown(kpi_html, unsafe_allow_html=True)
    if is_try_mode:
        st.caption(
            "TRY mode uses historical TRY amounts (TRY_Amount / Fee_TRY) and trade-date historical USD/TRY rates across realized P/L, tax, and passive income."
        )

    # Cost Basis Tax Comparison Strip (WAC vs FIFO)
    if is_try_mode:
        wac_txs = run_try_accounting_engine(
            raw_transactions,
            method="WAC",
            fx_rates=fx_rates,
            fallback_fx=fallback_fx,
        )
        fifo_txs = run_try_accounting_engine(
            raw_transactions,
            method="FIFO",
            fx_rates=fx_rates,
            fallback_fx=fallback_fx,
        )
        wac_realized = sum(
            float(tx.get("Realized_Profit", 0.0) or 0.0)
            for lst in wac_txs.values()
            for tx in lst
        )
        fifo_realized = sum(
            float(tx.get("Realized_Profit", 0.0) or 0.0)
            for lst in fifo_txs.values()
            for tx in lst
        )
    else:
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
                    "Amount_Display"
                ].sum()
                df_fee_grp["Display_Amount"] = df_fee_grp["Amount_Display"]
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
                render_donut_chart(
                    df_pie=df_fee_grp,
                    values_col="Display_Amount",
                    names_col="Category",
                    center_value=center_tax,
                    center_label="TOTAL FEES",
                    hover_template=hover_tax,
                    colors=TAX_COLORS,
                    height=360,
                    margin=dict(t=10, b=35, l=10, r=10),
                    center_font_size=15,
                )
            else:
                st.info("No fee or tax records found.")

    with col_tax2:
        with st.container(key="chart_card_passive"):
            render_chart_card_header(
                "MONTHLY PASSIVE INCOME FLOW",
                "Dividends, DRIP & Cash Yield distributions",
            )
            if not df_passive.empty:
                df_passive_plot = (
                    df_passive.groupby(["Month", "Income Type"], as_index=False)["Amount_Display"]
                    .sum()
                    .sort_values(["Month", "Income Type"], kind="mergesort")
                    .reset_index(drop=True)
                )
                df_passive_plot["Display_Amount"] = df_passive_plot["Amount_Display"]
                month_order = sorted(df_passive_plot["Month"].dropna().unique().tolist())
                fig_pas = px.bar(
                    df_passive_plot,
                    x="Month",
                    y="Display_Amount",
                    color="Income Type",
                    barmode="stack",
                    category_orders={"Month": month_order},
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
            df_fees_disp[amt_col_name] = df_fees_disp["Amount_Display"].map(
                lambda x: f"{curr_symbol}{x:,.4f}"
                if 0 < abs(x) < 0.01
                else f"{curr_symbol}{x:,.2f}"
            )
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
