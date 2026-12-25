from datetime import date, datetime
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from config.settings import ALLOCATION_COLORS, ASSET_METADATA, PLOTLY_CONFIG, TZ_TR
from core.formatters import PRIVACY_MASK, apply_table_styles, fmt_currency, fmt_money
from core.rebalance import (
    compute_cash_balances,
    compute_exposure_breakdown,
    compute_rebalance_plan,
)
from data.store import (
    DEFAULT_TARGET_ALLOCATION,
    delete_cash_entry,
    update_cash_entry,
    validate_cash_entry,
)
from services.workspace import persist_workspace_store
from ui.charts import (
    apply_dark_plotly_theme,
    render_chart_card_header,
    render_donut_chart,
)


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


def _parse_date_safe(date_str: str) -> date:
    try:
        return datetime.strptime(str(date_str), "%Y-%m-%d").date()
    except Exception:
        return datetime.now(TZ_TR).date()


def render_cash_rebalance_tab(
    df: pd.DataFrame,
    store_data: dict,
    fx_multiplier: float,
    usd_try_rate: float,
    curr_symbol: str,
    privacy_mode: bool,
    workspace_mode: str = "DEMO",
    store_rev: int = 0,
    asset_metadata: dict | None = None,
) -> None:
    """Render Tab 5: Cash Ledger, Asset Class & FX Exposure, and Rebalance Calculator."""
    st.markdown("#### Cash Account, FX Exposure & Portfolio Rebalance")

    key_ns = f"{workspace_mode}_{store_rev}"
    meta_map = asset_metadata or ASSET_METADATA
    cash_ledger = store_data.get("cash_ledger", [])
    cash_summary = compute_cash_balances(cash_ledger, usd_try_rate)

    invested_disp = float(df["Current Value"].sum()) if df is not None and not df.empty else 0.0
    idle_cash_disp = (
        float(
            cash_summary.get(
                "total_cash_try",
                float(cash_summary["total_cash_usd"]) * fx_multiplier,
            )
        )
        if curr_symbol == "₺"
        else float(cash_summary["total_cash_usd"]) * fx_multiplier
    )
    total_account_disp = invested_disp + idle_cash_disp
    cash_share_pct = (
        (idle_cash_disp / total_account_disp * 100.0)
        if total_account_disp > 0
        else 0.0
    )

    exp = compute_exposure_breakdown(
        df=df if df is not None else pd.DataFrame(),
        cash_summary=cash_summary,
        fx_multiplier=fx_multiplier,
        usd_try_rate=usd_try_rate,
        asset_metadata=meta_map,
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

    kpi_cash_sub = (
        "Negative Cash (Margin/Unfunded)"
        if idle_cash_disp < -1e-4
        else f"{cash_share_pct:.1f}% Cash Weight"
    )
    kpi_html = "".join(
        [
            '<div class="kpi-grid">',
            f'<div class="kpi-card"><div class="kpi-title">Total Account Value</div><div class="kpi-value">{tot_acct_str}</div><div class="kpi-sub pos-badge">Holdings + Idle Cash</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">Idle Cash Balance</div><div class="kpi-value">{idle_cash_str}</div><div class="kpi-sub {"neg-badge" if idle_cash_disp < -1e-4 else "neu-badge"}">{kpi_cash_sub}</div></div>',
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
                donut_cls_lbl = (
                    "GROSS HOLDINGS" if idle_cash_disp < -1e-4 else "ACCOUNT"
                )
                render_donut_chart(
                    df_pie=df_class,
                    values_col="Value",
                    names_col="Asset Class",
                    center_value=center_cls,
                    center_label=donut_cls_lbl,
                    hover_template=hover_cls,
                    colors=ALLOCATION_COLORS,
                    height=350,
                    margin=dict(t=10, b=35, l=10, r=10),
                    center_font_size=14,
                )
            else:
                st.info("No active holdings or cash balances yet.")

    with col_exp2:
        with st.container(key="chart_card_exp_ccy"):
            render_chart_card_header(
                "CURRENCY EXPOSURE (USD VS. TRY)",
                "Underlying currency risk across active investments & idle cash",
            )
            if not df_ccy.empty:
                hover_ccy = (
                    "<b>%{label}</b><br>Share: %{percent}<extra></extra>"
                    if privacy_mode
                    else f"<b>%{{label}}</b><br>Value: {curr_symbol}%{{value:,.2f}}<br>Share: %{{percent}}<extra></extra>"
                )
                render_donut_chart(
                    df_pie=df_ccy,
                    values_col="Value",
                    names_col="Currency",
                    center_value=f"{usd_fx_pct:.0f}% USD",
                    center_label=f"{try_fx_pct:.0f}% TRY",
                    hover_template=hover_ccy,
                    color_discrete_map={"USD": "#2962FF", "TRY": "#FFAB00"},
                    height=350,
                    margin=dict(t=10, b=35, l=10, r=10),
                    center_font_size=14,
                )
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
        default_w = min(100.0, max(0.0, float(saved_targets.get(cls_name, 0.0) or 0.0)))
        edited_targets[cls_name] = float(
            col.number_input(
                f"{cls_name} (%)",
                min_value=0.0,
                max_value=100.0,
                value=default_w,
                step=5.0,
                key=f"tgt_w_{key_ns}_{cls_name}",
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
            key=f"reb_cash_deploy_{key_ns}",
        )
    with ctrl2:
        st.markdown('<div style="height:28px;"></div>', unsafe_allow_html=True)
        buy_only_mode = st.toggle(
            "Buy-Only Rebalance (No Sells)",
            value=False,
            help="Allocates only new cash toward underweight classes without generating sell orders.",
            key=f"reb_buy_only_{key_ns}",
        )
    with ctrl3:
        st.markdown('<div style="height:28px;"></div>', unsafe_allow_html=True)
        if abs(weight_sum - 100.0) <= 0.1:
            st.success(f"Target Total: {weight_sum:.1f}%")
        else:
            st.warning(f"Target Total: {weight_sum:.1f}% (auto-normalized to 100%)")
    with ctrl4:
        st.markdown('<div style="height:28px;"></div>', unsafe_allow_html=True)
        if st.button(
            "Save Target Weights",
            use_container_width=True,
            key=f"reb_save_tgt_{key_ns}",
        ):
            store_data["target_allocation"] = edited_targets
            ok, msg = persist_workspace_store(
                store_data,
                workspace_mode,
                commit_message="Update target allocation",
            )
            if ok:
                st.toast(f"Target weights saved ({msg}).")
            else:
                st.warning(msg)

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
        min_trade_amount=max(0.50, 0.50 * fx_multiplier),
    )
    if reb.get("warning"):
        st.warning(reb["warning"])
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
        styled_reb = apply_table_styles(disp_reb, [(_style_rebalance_action, ["Action"])])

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
                    else f"{'₺' if str(r.get('Currency', 'USD')).strip().upper() == 'TRY' else '$'}{float(r['Amount']):,.2f}"
                    for _, r in df_cash.iterrows()
                ],
                "Note": [
                    PRIVACY_MASK if privacy_mode else r.get("Note", "")
                    for _, r in df_cash.iterrows()
                ],
            }
        )
        styled_cash = apply_table_styles(disp_cash, [(_style_cash_type, ["Type"])])
        st.dataframe(styled_cash, use_container_width=True, hide_index=True)
    else:
        st.info(
            "No cash deposits or withdrawals recorded yet. Record idle USD/TRY brokerage cash below to include it in total account weight and rebalance planning."
        )

    with st.expander("Record Cash Deposit / Withdrawal / Edit or Delete Cash Entries", expanded=False):
        c_col1, c_col2 = st.columns([1.15, 1.15])
        with c_col1:
            with st.form(f"cash_entry_form_{key_ns}"):
                st.markdown("##### Record Cash Entry")
                r1, r2, r3 = st.columns(3)
                c_date = r1.date_input(
                    "Date",
                    value=datetime.now(TZ_TR).date(),
                    key=f"cash_add_date_{key_ns}",
                )
                c_type = r2.selectbox(
                    "Type",
                    options=["DEPOSIT", "WITHDRAWAL", "INTEREST"],
                    key=f"cash_add_type_{key_ns}",
                )
                c_ccy = r3.selectbox(
                    "Currency",
                    options=["USD", "TRY"],
                    key=f"cash_add_ccy_{key_ns}",
                )
                r4, r5 = st.columns([1.0, 1.4])
                c_amt = r4.number_input(
                    "Amount",
                    min_value=0.01,
                    value=500.0,
                    step=50.0,
                    format="%.2f",
                    key=f"cash_add_amt_{key_ns}",
                )
                c_note = r5.text_input(
                    "Note (Optional)", value="", key=f"cash_add_note_{key_ns}"
                )
                if st.form_submit_button("Add Cash Entry", use_container_width=True):
                    c_type_norm = str(c_type).strip().upper()
                    c_ccy_norm = str(c_ccy).strip().upper()
                    new_entry = {
                        "Date": c_date.strftime("%Y-%m-%d"),
                        "Type": c_type_norm,
                        "Currency": c_ccy_norm,
                        "Amount": round(float(c_amt), 2),
                        "Note": c_note.strip() or f"{c_type_norm.title()} ({c_ccy_norm})",
                    }
                    c_errs = validate_cash_entry(new_entry)
                    if c_errs:
                        for er in c_errs:
                            st.error(er)
                    else:
                        store_data.setdefault("cash_ledger", []).append(new_entry)
                        ok, msg = persist_workspace_store(
                            store_data,
                            workspace_mode,
                            commit_message=f"Add {c_type_norm} {c_ccy_norm} cash entry",
                        )
                        st.session_state["store_rev"] = (
                            int(st.session_state.get("store_rev", store_rev)) + 1
                        )
                        if ok:
                            st.toast(f"Cash entry recorded ({msg}).")
                        else:
                            st.toast(f"Recorded locally; sync failed ({msg}).")
                        st.rerun()

        with c_col2:
            st.markdown("##### Edit or Delete Cash Entry")
            if cash_ledger:
                newest_indices = list(range(len(cash_ledger) - 1, -1, -1))
                type_opts = ["DEPOSIT", "WITHDRAWAL", "INTEREST"]
                ccy_opts = ["USD", "TRY"]

                def _fmt_cash_opt(idx: int) -> str:
                    e = cash_ledger[idx]
                    sym = "₺" if str(e.get("Currency", "USD")).strip().upper() == "TRY" else "$"
                    amt_txt = (
                        PRIVACY_MASK
                        if privacy_mode
                        else f"{sym}{float(e.get('Amount', 0.0)):,.2f}"
                    )
                    return f"#{idx + 1} · {e.get('Date', '')} · {e.get('Type', '')} · {amt_txt}"

                sel_idx = st.selectbox(
                    "Select Cash Entry",
                    options=newest_indices,
                    format_func=_fmt_cash_opt,
                    key=f"cash_sel_idx_{key_ns}",
                )
                cur_e = cash_ledger[sel_idx]
                edit_ns = f"{key_ns}_{sel_idx}"
                with st.form(f"cash_edit_form_{edit_ns}"):
                    e1, e2, e3 = st.columns(3)
                    cur_t = str(cur_e.get("Type", "DEPOSIT")).upper()
                    cur_c = str(cur_e.get("Currency", "USD")).upper()
                    ed_date = e1.date_input(
                        "Date",
                        value=_parse_date_safe(cur_e.get("Date", "")),
                        key=f"cash_ed_date_{edit_ns}",
                    )
                    ed_type = e2.selectbox(
                        "Type",
                        options=type_opts,
                        index=type_opts.index(cur_t) if cur_t in type_opts else 0,
                        key=f"cash_ed_type_{edit_ns}",
                    )
                    ed_ccy = e3.selectbox(
                        "Currency",
                        options=ccy_opts,
                        index=ccy_opts.index(cur_c) if cur_c in ccy_opts else 0,
                        key=f"cash_ed_ccy_{edit_ns}",
                    )
                    e4, e5 = st.columns([1.0, 1.4])
                    ed_amt = e4.number_input(
                        "Amount",
                        min_value=0.01,
                        value=max(0.01, float(cur_e.get("Amount", 1.0))),
                        step=50.0,
                        format="%.2f",
                        key=f"cash_ed_amt_{edit_ns}",
                    )
                    ed_note = e5.text_input(
                        "Note",
                        value=str(cur_e.get("Note", "")),
                        key=f"cash_ed_note_{edit_ns}",
                    )
                    if st.form_submit_button("Save Cash Edit", use_container_width=True):
                        updated_e = {
                            "Date": ed_date.strftime("%Y-%m-%d"),
                            "Type": ed_type,
                            "Currency": ed_ccy,
                            "Amount": round(float(ed_amt), 2),
                            "Note": ed_note.strip() or f"{ed_type.title()} ({ed_ccy})",
                        }
                        if cur_e.get("linked_tx_id"):
                            updated_e["linked_tx_id"] = cur_e["linked_tx_id"]
                        new_ledger, errs = update_cash_entry(
                            cash_ledger, sel_idx, updated_e
                        )
                        if errs:
                            for er in errs:
                                st.error(er)
                        else:
                            store_data["cash_ledger"] = new_ledger
                            ok, msg = persist_workspace_store(
                                store_data,
                                workspace_mode,
                                commit_message="Edit cash entry",
                            )
                            st.session_state["store_rev"] = (
                                int(st.session_state.get("store_rev", store_rev)) + 1
                            )
                            st.toast(
                                f"Cash entry updated ({msg})."
                                if ok
                                else f"Updated locally; sync failed ({msg})."
                            )
                            st.rerun()

                d_col1, d_col2 = st.columns(2)
                with d_col1:
                    if st.button(
                        "Delete Selected Entry",
                        use_container_width=True,
                        key=f"cash_del_sel_{key_ns}",
                    ):
                        new_ledger, errs = delete_cash_entry(cash_ledger, sel_idx)
                        if errs:
                            st.error("; ".join(errs))
                        else:
                            store_data["cash_ledger"] = new_ledger
                            ok, msg = persist_workspace_store(
                                store_data,
                                workspace_mode,
                                commit_message="Delete cash entry",
                            )
                            st.session_state["store_rev"] = (
                                int(st.session_state.get("store_rev", store_rev)) + 1
                            )
                            st.toast(
                                f"Cash entry deleted ({msg})."
                                if ok
                                else f"Deleted locally; sync failed ({msg})."
                            )
                            st.rerun()
                with d_col2:
                    confirm_clear = st.checkbox(
                        "Confirm clear all",
                        key=f"cash_clear_confirm_{key_ns}",
                    )
                    if st.button(
                        "Clear All Cash Entries",
                        disabled=not confirm_clear,
                        use_container_width=True,
                        key=f"cash_clear_all_{key_ns}",
                    ):
                        store_data["cash_ledger"] = []
                        ok, msg = persist_workspace_store(
                            store_data,
                            workspace_mode,
                            commit_message="Clear cash ledger",
                        )
                        st.session_state["store_rev"] = (
                            int(st.session_state.get("store_rev", store_rev)) + 1
                        )
                        st.toast(
                            f"Cash ledger cleared ({msg})."
                            if ok
                            else f"Cleared locally; sync failed ({msg})."
                        )
                        st.rerun()
            else:
                st.caption("Cash ledger is currently empty.")
