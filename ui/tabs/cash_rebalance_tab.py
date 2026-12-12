from datetime import datetime
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from config.settings import ALLOCATION_COLORS, ASSET_METADATA, PLOTLY_CONFIG, TZ_TR
from core.formatters import PRIVACY_MASK, fmt_currency, fmt_money
from core.rebalance import (
    compute_cash_balances,
    compute_exposure_breakdown,
    compute_rebalance_plan,
)
from data.store import DEFAULT_TARGET_ALLOCATION, save_portfolio_store
from ui.charts import apply_dark_plotly_theme, render_chart_card_header


def _style_rebalance_action(val) -> str:
    s = str(val or "")
    if s == "BUY":
        return "color: #00E676; font-weight: 700;"
    if s == "SELL":
        return "color: #FF3B69; font-weight: 700;"
    return "color: #9AA4B2; font-weight: 600;"


def _style_cash_type(val) -> str:
    s = str(val or "")
    if s in ("DEPOSIT", "INTEREST"):
        return "color: #00E676; font-weight: 700;"
    if s == "WITHDRAWAL":
        return "color: #FF3B69; font-weight: 700;"
    return ""


def render_cash_rebalance_tab(
    df: pd.DataFrame,
    store_data: dict,
    fx_multiplier: float,
    usd_try_rate: float,
    curr_symbol: str,
    privacy_mode: bool,
) -> None:
    """Render Tab 5: Cash Ledger, Asset Class & FX Exposure, and Rebalance Calculator."""
    st.markdown("#### Cash Account, FX Exposure & Portfolio Rebalance")

    cash_ledger = store_data.get("cash_ledger", [])
    cash_summary = compute_cash_balances(cash_ledger, usd_try_rate)

    invested_disp = float(df["Current Value"].sum()) if df is not None and not df.empty else 0.0
    idle_cash_disp = float(cash_summary["total_cash_usd"]) * fx_multiplier
    total_account_disp = invested_disp + idle_cash_disp
    cash_share_pct = (
        (idle_cash_disp / total_account_disp * 100.0)
        if total_account_disp > 0
        else 0.0
    )

    exp = compute_exposure_breakdown(
        df=df,
        cash_summary=cash_summary,
        fx_multiplier=fx_multiplier,
        usd_try_rate=usd_try_rate,
        asset_metadata=ASSET_METADATA,
    )
    df_class = exp["asset_class_df"]
    df_ccy = exp["currency_df"]

    usd_fx_pct = 0.0
    try_fx_pct = 0.0
    if not df_ccy.empty:
        for _, r in df_ccy.iterrows():
            if r["Currency"] == "USD":
                usd_fx_pct = float(r["Weight (%)"])
            elif r["Currency"] == "TRY":
                try_fx_pct = float(r["Weight (%)"])

    tot_acct_str = fmt_money(total_account_disp, curr_symbol, privacy_mode)
    idle_cash_str = fmt_money(idle_cash_disp, curr_symbol, privacy_mode)
    split_str = (
        PRIVACY_MASK
        if privacy_mode
        else f"${cash_summary['usd_cash']:,.2f} + ₺{cash_summary['try_cash']:,.0f}"
    )

    kpi_html = "".join(
        [
            '<div class="kpi-grid">',
            f'<div class="kpi-card"><div class="kpi-title">Total Account Value</div><div class="kpi-value">{tot_acct_str}</div><div class="kpi-sub pos-badge">Holdings + Idle Cash</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">Idle Cash Balance</div><div class="kpi-value">{idle_cash_str}</div><div class="kpi-sub neu-badge">{cash_share_pct:.1f}% Cash Weight</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">USD / TRY Cash Split</div><div class="kpi-value">{split_str}</div><div class="kpi-sub neu-badge">{len(cash_ledger)} cash ledger entries</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">Currency Exposure (FX)</div><div class="kpi-value">{usd_fx_pct:.1f}% / {try_fx_pct:.1f}%</div><div class="kpi-sub neu-badge">USD vs. TRY Underlying</div></div>',
            "</div>",
        ]
    )
    st.markdown(kpi_html, unsafe_allow_html=True)

    # 2. Asset Class & Currency Exposure Donuts
    col_exp1, col_exp2 = st.columns(2)

    with col_exp1:
        with st.container(key="chart_card_exp_class"):
            render_chart_card_header(
                "ASSET CLASS EXPOSURE",
                "Capital allocation across equity ETFs, BIST, commodities, funds & cash",
            )
            if not df_class.empty:
                fig_cls = px.pie(
                    df_class,
                    values="Value",
                    names="Asset Class",
                    hole=0.62,
                    color_discrete_sequence=ALLOCATION_COLORS,
                )
                hover_cls = (
                    "<b>%{label}</b><br>Weight: %{percent}<extra></extra>"
                    if privacy_mode
                    else f"<b>%{{label}}</b><br>Value: {curr_symbol}%{{value:,.2f}}<br>Weight: %{{percent}}<extra></extra>"
                )
                center_cls = (
                    PRIVACY_MASK
                    if privacy_mode
                    else f"{curr_symbol}{df_class['Value'].sum():,.2f}"
                )
                fig_cls.update_traces(
                    textposition="inside",
                    textinfo="percent",
                    insidetextorientation="horizontal",
                    marker=dict(line=dict(color="#141824", width=2.5)),
                    hovertemplate=hover_cls,
                )
                fig_cls.update_layout(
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
                            text=f"<b>{center_cls}</b><br><span style='font-size:10px;color:#9AA4B2'>ACCOUNT</span>",
                            x=0.5,
                            y=0.5,
                            font=dict(
                                size=14,
                                color="#FFFFFF",
                                family="SF Mono, Roboto Mono, monospace",
                            ),
                            showarrow=False,
                        )
                    ],
                )
                apply_dark_plotly_theme(
                    fig_cls,
                    height=350,
                    margin=dict(t=10, b=35, l=10, r=10),
                    lock_axes=False,
                )
                st.plotly_chart(fig_cls, use_container_width=True, config=PLOTLY_CONFIG)
            else:
                st.info("No active holdings or cash balances yet.")

    with col_exp2:
        with st.container(key="chart_card_exp_ccy"):
            render_chart_card_header(
                "CURRENCY EXPOSURE (USD VS. TRY)",
                "Underlying currency risk across active investments & idle cash",
            )
            if not df_ccy.empty:
                fig_ccy = px.pie(
                    df_ccy,
                    values="Value",
                    names="Currency",
                    hole=0.62,
                    color="Currency",
                    color_discrete_map={"USD": "#2962FF", "TRY": "#FFAB00"},
                )
                hover_ccy = (
                    "<b>%{label}</b><br>Share: %{percent}<extra></extra>"
                    if privacy_mode
                    else f"<b>%{{label}}</b><br>Value: {curr_symbol}%{{value:,.2f}}<br>Share: %{{percent}}<extra></extra>"
                )
                fig_ccy.update_traces(
                    textposition="inside",
                    textinfo="percent",
                    insidetextorientation="horizontal",
                    marker=dict(line=dict(color="#141824", width=2.5)),
                    hovertemplate=hover_ccy,
                )
                fig_ccy.update_layout(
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
                            text=f"<b>{usd_fx_pct:.0f}% USD</b><br><span style='font-size:10px;color:#9AA4B2'>{try_fx_pct:.0f}% TRY</span>",
                            x=0.5,
                            y=0.5,
                            font=dict(
                                size=14,
                                color="#FFFFFF",
                                family="SF Mono, Roboto Mono, monospace",
                            ),
                            showarrow=False,
                        )
                    ],
                )
                apply_dark_plotly_theme(
                    fig_ccy,
                    height=350,
                    margin=dict(t=10, b=35, l=10, r=10),
                    lock_axes=False,
                )
                st.plotly_chart(fig_ccy, use_container_width=True, config=PLOTLY_CONFIG)
            else:
                st.info("No active holdings or cash balances to analyze FX exposure.")

    st.markdown("---")

    # 3. Portfolio Rebalance Calculator
    st.markdown("#### Target Allocation & Rebalance Calculator")

    saved_targets = store_data.get("target_allocation") or dict(DEFAULT_TARGET_ALLOCATION)
    all_target_classes = list(
        dict.fromkeys(
            list(DEFAULT_TARGET_ALLOCATION.keys())
            + list(saved_targets.keys())
            + (df_class["Asset Class"].tolist() if not df_class.empty else [])
        )
    )

    t_cols = st.columns(len(all_target_classes))
    edited_targets: dict[str, float] = {}
    for col, cls_name in zip(t_cols, all_target_classes):
        default_w = float(saved_targets.get(cls_name, 0.0))
        edited_targets[cls_name] = float(
            col.number_input(
                f"{cls_name} (%)",
                min_value=0.0,
                max_value=100.0,
                value=default_w,
                step=5.0,
                key=f"tgt_w_{cls_name}",
            )
        )

    weight_sum = sum(edited_targets.values())
    ctrl1, ctrl2, ctrl3, ctrl4 = st.columns([1.1, 1.0, 1.0, 1.0])
    with ctrl1:
        new_cash_deploy = st.number_input(
            f"Deploy New Cash ({curr_symbol})",
            min_value=0.0,
            value=0.0,
            step=100.0,
            format="%.2f",
        )
    with ctrl2:
        st.markdown('<div style="height:28px;"></div>', unsafe_allow_html=True)
        buy_only_mode = st.toggle(
            "Buy-Only Rebalance (No Sells)",
            value=False,
            help="Allocates only new cash toward underweight classes without generating sell orders.",
        )
    with ctrl3:
        st.markdown('<div style="height:28px;"></div>', unsafe_allow_html=True)
        if abs(weight_sum - 100.0) <= 0.1:
            st.success(f"Target Total: {weight_sum:.1f}%")
        else:
            st.warning(f"Target Total: {weight_sum:.1f}% (100% ideal)")
    with ctrl4:
        st.markdown('<div style="height:28px;"></div>', unsafe_allow_html=True)
        if st.button("Save Target Weights", use_container_width=True):
            store_data["target_allocation"] = edited_targets
            ok, msg = save_portfolio_store(store_data)
            if ok:
                st.toast(f"Target weights saved ({msg}).")
            else:
                st.info(msg)

    class_val_map = (
        {
            str(row["Asset Class"]): float(row["Value"])
            for _, row in df_class.iterrows()
        }
        if not df_class.empty
        else {}
    )
    reb = compute_rebalance_plan(
        asset_class_values=class_val_map,
        target_weights_pct=edited_targets,
        new_cash_amount=new_cash_deploy,
        buy_only=buy_only_mode,
        drift_threshold_pct=1.0,
    )
    df_reb = pd.DataFrame(reb["rows"])

    r_col1, r_col2 = st.columns([1.0, 1.25])
    with r_col1:
        with st.container(key="chart_card_reb"):
            render_chart_card_header(
                "CURRENT VS. TARGET WEIGHTS (%)",
                "Allocation drift across asset classes",
            )
            fig_reb = go.Figure()
            fig_reb.add_trace(
                go.Bar(
                    name="Current %",
                    x=df_reb["Asset Class"],
                    y=df_reb["Current (%)"],
                    marker_color="#2962FF",
                )
            )
            fig_reb.add_trace(
                go.Bar(
                    name="Target %",
                    x=df_reb["Asset Class"],
                    y=df_reb["Target (%)"],
                    marker_color="#FFAB00",
                )
            )
            fig_reb.update_layout(
                barmode="group",
                xaxis_title="",
                yaxis_title="Allocation (%)",
                legend=dict(
                    orientation="h",
                    yanchor="top",
                    y=-0.18,
                    xanchor="center",
                    x=0.5,
                    font=dict(color="#CBD5E1", size=11),
                ),
            )
            apply_dark_plotly_theme(
                fig_reb,
                height=330,
                margin=dict(t=10, b=20, l=10, r=10),
                lock_axes=True,
            )
            st.plotly_chart(fig_reb, use_container_width=True, config=PLOTLY_CONFIG)

    with r_col2:
        disp_reb = pd.DataFrame(
            {
                "Asset Class": df_reb["Asset Class"],
                "Current (%)": df_reb["Current (%)"],
                "Target (%)": df_reb["Target (%)"],
                "Drift (%)": df_reb["Drift (%)"],
                "Action": df_reb["Action"],
                f"Current ({curr_symbol})": [
                    PRIVACY_MASK if privacy_mode else fmt_money(v, curr_symbol, False)
                    for v in df_reb["Current Value"]
                ],
                f"Target ({curr_symbol})": [
                    PRIVACY_MASK if privacy_mode else fmt_money(v, curr_symbol, False)
                    for v in df_reb["Target Value"]
                ],
                f"Suggested Trade ({curr_symbol})": [
                    PRIVACY_MASK if privacy_mode else fmt_currency(v, curr_symbol, False)
                    for v in df_reb["Trade Delta"]
                ],
            }
        )
        try:
            styled_reb = disp_reb.style.map(_style_rebalance_action, subset=["Action"])
        except AttributeError:
            styled_reb = disp_reb.style.applymap(_style_rebalance_action, subset=["Action"])

        st.dataframe(
            styled_reb,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Current (%)": st.column_config.NumberColumn("Current (%)", format="%.1f%%"),
                "Target (%)": st.column_config.NumberColumn("Target (%)", format="%.1f%%"),
                "Drift (%)": st.column_config.NumberColumn("Drift (%)", format="%+.1f%%"),
            },
        )

    st.markdown("---")

    # 4. Cash Ledger & Deposit/Withdrawal Manager
    st.markdown("#### Cash Ledger (Deposits, Withdrawals & Interest)")
    if cash_ledger:
        df_cash = pd.DataFrame(cash_ledger).sort_values("Date", ascending=False)
        disp_cash = pd.DataFrame(
            {
                "Date": df_cash["Date"],
                "Type": df_cash["Type"],
                "Currency": df_cash["Currency"],
                "Amount": [
                    PRIVACY_MASK
                    if privacy_mode
                    else f"{'₺' if r['Currency'] == 'TRY' else '$'}{float(r['Amount']):,.2f}"
                    for _, r in df_cash.iterrows()
                ],
                "Note": [
                    PRIVACY_MASK if privacy_mode else r.get("Note", "")
                    for _, r in df_cash.iterrows()
                ],
            }
        )
        try:
            styled_cash = disp_cash.style.map(_style_cash_type, subset=["Type"])
        except AttributeError:
            styled_cash = disp_cash.style.applymap(_style_cash_type, subset=["Type"])
        st.dataframe(styled_cash, use_container_width=True, hide_index=True)
    else:
        st.info(
            "No cash deposits or withdrawals recorded yet. Record idle USD/TRY brokerage cash below to include it in total account weight and rebalance planning."
        )

    with st.expander("Record Cash Deposit / Withdrawal / Manage Cash Entries", expanded=False):
        c_col1, c_col2 = st.columns([1.3, 1.0])
        with c_col1:
            with st.form("cash_entry_form"):
                st.markdown("##### Record Cash Entry")
                r1, r2, r3 = st.columns(3)
                c_date = r1.date_input("Date", value=datetime.now(TZ_TR).date())
                c_type = r2.selectbox(
                    "Type", options=["DEPOSIT", "WITHDRAWAL", "INTEREST"]
                )
                c_ccy = r3.selectbox("Currency", options=["USD", "TRY"])
                r4, r5 = st.columns([1.0, 1.4])
                c_amt = r4.number_input(
                    "Amount", min_value=0.01, value=500.0, step=50.0, format="%.2f"
                )
                c_note = r5.text_input("Note (Optional)", value="")
                if st.form_submit_button("Add Cash Entry", use_container_width=True):
                    new_entry = {
                        "Date": c_date.strftime("%Y-%m-%d"),
                        "Type": c_type,
                        "Currency": c_ccy,
                        "Amount": round(float(c_amt), 2),
                        "Note": c_note.strip() or f"{c_type.title()} ({c_ccy})",
                    }
                    store_data.setdefault("cash_ledger", []).append(new_entry)
                    ok, msg = save_portfolio_store(store_data)
                    if ok:
                        st.toast(f"Cash entry recorded ({msg}).")
                    else:
                        st.info(msg)
                    st.rerun()

        with c_col2:
            st.markdown("##### Manage Existing Entries")
            if cash_ledger:
                if st.button("Remove Last Cash Entry", use_container_width=True):
                    store_data["cash_ledger"].pop()
                    save_portfolio_store(store_data)
                    st.rerun()
                if st.button("Clear All Cash Entries", use_container_width=True):
                    store_data["cash_ledger"] = []
                    save_portfolio_store(store_data)
                    st.rerun()
            else:
                st.caption("Cash ledger is currently empty.")
