from datetime import datetime
import json
import pandas as pd
import streamlit as st

from config.settings import ASSET_NAMES, DEFAULT_USD_TRY_FALLBACK, TZ_TR
from core.accounting import QTY_ZERO_EPS, clean_zero, run_try_accounting_engine
from core.analytics import compute_trade_scorecard, compute_xirr
from core.formatters import (
    PRIVACY_MASK,
    apply_table_styles,
    fmt_qty,
    style_pnl_cells,
    style_tx_type,
)
from core.reports import generate_excel_report, generate_pdf_statement
from data.store import (
    build_sample_csv_template,
    export_store_json_bytes,
    find_duplicate_transactions,
    merge_transactions,
    normalize_store_data,
    parse_csv_transactions,
    validate_merged_transactions,
    validate_store_data,
)
from services.workspace import persist_workspace_store


def _sort_ledger_rows_desc(
    rows: list[dict], drop_cols: tuple[str, ...] = ()
) -> pd.DataFrame:
    """Sort audit/export ledger rows newest-first while preserving same-day execution Seq order."""
    if not rows:
        return pd.DataFrame()
    df_out = pd.DataFrame(rows)
    sort_cols = ["Date"]
    asc = [False]
    if "_chron_idx" in df_out.columns:
        sort_cols.append("_chron_idx")
        asc.append(False)
    df_out = df_out.sort_values(sort_cols, ascending=asc, kind="mergesort")
    to_drop = [c for c in ("_chron_idx", *drop_cols) if c in df_out.columns]
    if to_drop:
        df_out = df_out.drop(columns=to_drop)
    return df_out


def _render_lazy_download_button(
    col,
    label: str,
    data_fn,
    file_name: str,
    mime: str,
    help_text: str | None = None,
) -> None:
    """Use Streamlit deferred callable data when supported, falling back safely."""
    try:
        col.download_button(
            label,
            data=data_fn,
            file_name=file_name,
            mime=mime,
            use_container_width=True,
            on_click="ignore",
            help=help_text,
        )
    except (TypeError, ValueError):
        col.download_button(
            label,
            data=data_fn(),
            file_name=file_name,
            mime=mime,
            use_container_width=True,
            help=help_text,
        )


def render_ledger_tab(
    portfolio_transactions: dict,
    store_data: dict,
    df: pd.DataFrame,
    cash_summary: dict,
    risk_metrics: dict | None = None,
    xirr_pct: float | None = None,
    scorecard: dict | None = None,
    fx_multiplier: float = 1.0,
    usd_try_rate: float = DEFAULT_USD_TRY_FALLBACK,
    curr_symbol: str = "$",
    cost_method: str = "WAC",
    privacy_mode: bool = False,
    analytics_loader=None,
    workspace_mode: str = "DEMO",
    store_rev: int = 0,
    asset_names: dict | None = None,
    portfolio_transactions_try: dict | None = None,
) -> None:
    """Render Executive Export Hub (on-demand PDF/Excel/CSV/JSON), Data Import & Audit Ledger."""
    st.markdown("#### Executive Export Hub & Data Management")

    key_ns = f"{workspace_mode}_{store_rev}"
    names_map = asset_names or ASSET_NAMES
    today_tag = datetime.now(TZ_TR).strftime("%Y%m%d")
    use_try_txs = curr_symbol == "₺" and portfolio_transactions_try is not None

    # Full transaction rows (fast in-memory transform used by audit log table and on-demand CSV)
    all_tx_rows = []
    for ticker, txs in portfolio_transactions.items():
        asset_label = names_map.get(ticker, ticker)
        try_list = (
            portfolio_transactions_try.get(ticker, [])
            if use_try_txs and portfolio_transactions_try is not None
            else []
        )
        for idx_tx, tx in enumerate(txs):
            src_tx = try_list[idx_tx] if idx_tx < len(try_list) else None
            src = src_tx if src_tx is not None else tx
            disp_mult = 1.0 if src_tx is not None else fx_multiplier

            action = tx.get("Action", "BUY")
            q = clean_zero(tx.get("Quantity", 0.0), eps=QTY_ZERO_EPS)
            c = clean_zero(float(src.get("Total_Cost", 0.0) or 0.0) * disp_mult)
            r = clean_zero(float(src.get("Realized_Profit", 0.0) or 0.0) * disp_mult)
            d = clean_zero(float(src.get("Dividend", 0.0) or 0.0) * disp_mult)
            if curr_symbol != "₺" and not use_try_txs:
                f_usd = float(tx.get("Fee", 0.0) or 0.0)
                f_try_raw = tx.get("Fee_TRY", None)
                try:
                    f_try_val = (
                        float(f_try_raw)
                        if f_try_raw is not None and not isinstance(f_try_raw, bool)
                        else 0.0
                    )
                except (TypeError, ValueError):
                    f_try_val = 0.0
                if f_usd > 0:
                    fee = clean_zero(f_usd * disp_mult)
                elif f_try_val > 0 and usd_try_rate and float(usd_try_rate) > 0:
                    fee_est = (f_try_val / float(usd_try_rate)) * disp_mult
                    fee = round(fee_est, 4) if 0 < fee_est < 0.01 else clean_zero(fee_est)
                else:
                    fee = 0.0
            else:
                fee = clean_zero(float(src.get("Fee", 0.0) or 0.0) * disp_mult)
            sell_ratio = tx.get("Sell_Ratio_Pct", 0.0)
            running_avg = clean_zero(
                float(src.get("Running_Avg_Cost", 0.0) or 0.0) * disp_mult
            )
            try_amt_raw = tx.get("TRY_Amount", None)
            try:
                try_amt_f = float(try_amt_raw) if try_amt_raw is not None and not isinstance(try_amt_raw, bool) else None
            except (TypeError, ValueError):
                try_amt_f = None
            note = tx.get("Note", "")

            if action == "DIVIDEND":
                tx_type = "DIVIDEND / YIELD"
            elif action == "DRIP":
                tx_type = "DRIP (REINVESTMENT)"
            elif action == "SPLIT":
                ratio_v = float(tx.get("Ratio", 1.0) or 1.0)
                tx_type = f"SPLIT ({ratio_v:g}x)"
            elif action == "BUY":
                tx_type = "BUY"
            else:
                tx_type = f"SELL ({sell_ratio:.1f}%)"

            all_tx_rows.append(
                {
                    "Date": tx["Date"],
                    "Ticker": ticker,
                    "Asset": asset_label,
                    "Action_Raw": action,
                    "_chron_idx": idx_tx,
                    "Action": tx_type,
                    "Quantity / Units": PRIVACY_MASK if privacy_mode else q,
                    f"Cost Change ({curr_symbol})": PRIVACY_MASK if privacy_mode else c,
                    f"Post-Trade Avg. Cost ({curr_symbol})": PRIVACY_MASK
                    if privacy_mode
                    else running_avg,
                    f"Fee / Tax ({curr_symbol})": PRIVACY_MASK if privacy_mode else fee,
                    f"Realized P/L ({curr_symbol})": PRIVACY_MASK if privacy_mode else r,
                    f"Dividend / Yield ({curr_symbol})": PRIVACY_MASK
                    if privacy_mode
                    else d,
                    "Original TRY (₺)": PRIVACY_MASK
                    if privacy_mode
                    else (f"₺{abs(try_amt_f):,.2f}" if try_amt_f is not None else "-"),
                    "Note": PRIVACY_MASK if privacy_mode else note,
                }
            )

    analytics_cache: dict = {}

    def _resolve_report_analytics():
        if "resolved" in analytics_cache:
            return analytics_cache["resolved"]

        if risk_metrics is not None and scorecard is not None:
            resolved = (risk_metrics, xirr_pct, scorecard)
        elif analytics_loader is not None:
            loaded = analytics_loader()
            resolved = (
                loaded.get("risk_metrics") or {},
                loaded.get("xirr_pct"),
                loaded.get("scorecard")
                or compute_trade_scorecard(
                    portfolio_transactions_try if use_try_txs else portfolio_transactions,
                    names_map,
                    currency="TRY" if use_try_txs else "USD",
                ),
            )
        elif curr_symbol == "₺":
            try_txs_eff = (
                portfolio_transactions_try
                if portfolio_transactions_try is not None
                else run_try_accounting_engine(
                    portfolio_transactions,
                    method=cost_method,
                    fallback_fx=usd_try_rate,
                )
            )
            active_val_try = (
                float(df["Current Value"].sum()) if (df is not None and not df.empty) else 0.0
            )
            resolved = (
                risk_metrics or {},
                xirr_pct
                if xirr_pct is not None
                else compute_xirr(try_txs_eff, active_val_try),
                scorecard or compute_trade_scorecard(try_txs_eff, names_map, currency="TRY"),
            )
        else:
            active_val_usd = (
                float(df["Current Value"].sum()) / fx_multiplier
                if (df is not None and not df.empty and fx_multiplier > 0)
                else 0.0
            )
            resolved = (
                risk_metrics or {},
                xirr_pct
                if xirr_pct is not None
                else compute_xirr(portfolio_transactions, active_val_usd),
                scorecard or compute_trade_scorecard(portfolio_transactions, names_map),
            )
        analytics_cache["resolved"] = resolved
        return resolved

    def _build_pdf() -> bytes:
        r_metrics, x_pct, sc = _resolve_report_analytics()
        return generate_pdf_statement(
            df=df,
            portfolio_transactions=portfolio_transactions,
            cash_summary=cash_summary,
            risk_metrics=r_metrics,
            xirr_pct=x_pct,
            scorecard=sc,
            curr_symbol=curr_symbol,
            fx_multiplier=fx_multiplier,
            cost_method=cost_method,
            usd_try_rate=usd_try_rate,
            privacy_mode=privacy_mode,
            asset_names=names_map,
            portfolio_transactions_try=portfolio_transactions_try,
        )

    def _build_excel() -> bytes:
        r_metrics, x_pct, sc = _resolve_report_analytics()
        return generate_excel_report(
            df=df,
            portfolio_transactions=portfolio_transactions,
            cash_ledger=store_data.get("cash_ledger", []),
            cash_summary=cash_summary,
            risk_metrics=r_metrics,
            xirr_pct=x_pct,
            scorecard=sc,
            curr_symbol=curr_symbol,
            fx_multiplier=fx_multiplier,
            cost_method=cost_method,
            usd_try_rate=usd_try_rate,
            privacy_mode=privacy_mode,
            asset_names=names_map,
            portfolio_transactions_try=portfolio_transactions_try,
        )

    def _build_csv() -> bytes:
        df_export = _sort_ledger_rows_desc(all_tx_rows, drop_cols=("Action_Raw",))
        return df_export.to_csv(index=False).encode("utf-8-sig")

    def _build_json() -> bytes:
        return export_store_json_bytes(store_data)

    d1, d2, d3, d4 = st.columns(4)
    _render_lazy_download_button(
        d1,
        "Download PDF Statement",
        _build_pdf,
        f"liveportfolio_statement_{cost_method}_{today_tag}.pdf",
        "application/pdf",
    )
    _render_lazy_download_button(
        d2,
        "Download Excel Workbook",
        _build_excel,
        f"liveportfolio_report_{cost_method}_{today_tag}.xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    _render_lazy_download_button(
        d3,
        "Download CSV Ledger",
        _build_csv,
        f"liveportfolio_ledger_{cost_method}_{today_tag}.csv",
        "text/csv",
    )
    _render_lazy_download_button(
        d4,
        "Download JSON Backup",
        _build_json,
        f"portfolio_data_backup_{today_tag}.json",
        "application/json",
        help_text="Downloads full unmasked portfolio JSON for backup/restore (not masked in Privacy Mode).",
    )

    with st.expander("Import Brokerage CSV / Restore JSON Backup", expanded=False):
        imp1, imp2 = st.columns([1.0, 1.8])
        with imp1:
            st.markdown("##### 1. CSV Template")
            st.caption(
                "Standard CSV columns: Date, Ticker, Action, Quantity, Currency (USD/TRY), FX_Rate (Kur — required for TRY rows), Gross_Amount, Fee. Supports TR (1.234,56) and US (1,234.56) numbers; invalid or negative entries are rejected."
            )
            st.download_button(
                "Download Sample CSV Template",
                data=build_sample_csv_template(),
                file_name="liveportfolio_import_template.csv",
                mime="text/csv",
                use_container_width=True,
            )

        with imp2:
            st.markdown("##### 2. Upload CSV or JSON File")
            uploaded = st.file_uploader(
                "Select a `.csv` trade file or `.json` portfolio backup",
                type=["csv", "json"],
                label_visibility="collapsed",
                key=f"ledger_uploader_{key_ns}",
            )
            if uploaded is not None:
                fname = uploaded.name.lower()
                raw_bytes = uploaded.getvalue()
                if fname.endswith(".csv"):
                    parsed_dict, warnings = parse_csv_transactions(raw_bytes)
                    if warnings:
                        for w in warnings[:5]:
                            st.warning(w)
                    preview_rows = [
                        {"Ticker": tkr, **tx}
                        for tkr, lst in parsed_dict.items()
                        for tx in lst
                    ]
                    if preview_rows:
                        existing_map = store_data.get("transactions", {})
                        merge_errors_by_tkr = validate_merged_transactions(
                            existing_map, parsed_dict
                        )
                        flat_merge_errors = [
                            f"{tkr}: {err}"
                            for tkr, errs in merge_errors_by_tkr.items()
                            for err in errs
                        ]
                        for err in flat_merge_errors[:8]:
                            st.error(f"Ledger validation error — {err}")

                        dup_warnings = find_duplicate_transactions(
                            existing_map, parsed_dict
                        )
                        for dw in dup_warnings[:5]:
                            st.warning(f"Potential duplicate — {dw}")

                        st.success(
                            f"Parsed {len(preview_rows)} valid trade(s) across {len(parsed_dict)} ticker(s)."
                        )
                        st.dataframe(
                            pd.DataFrame(preview_rows),
                            use_container_width=True,
                            hide_index=True,
                        )
                        if st.button(
                            "Merge Imported Trades into Portfolio",
                            type="primary",
                            disabled=bool(flat_merge_errors),
                            use_container_width=True,
                            key=f"ledger_merge_btn_{key_ns}",
                        ):
                            recheck_errs = validate_merged_transactions(
                                existing_map, parsed_dict
                            )
                            if recheck_errs:
                                st.error(
                                    "Import blocked due to chronological oversell or validation errors."
                                )
                            else:
                                merged, added = merge_transactions(
                                    store_data.get("transactions", {}), parsed_dict
                                )
                                store_data["transactions"] = merged
                                ok, msg = persist_workspace_store(
                                    store_data,
                                    workspace_mode,
                                    commit_message=f"Import {added} CSV trades",
                                )
                                st.session_state["store_rev"] = (
                                    int(st.session_state.get("store_rev", store_rev))
                                    + 1
                                )
                                st.toast(
                                    f"Merged {added} trades ({msg})."
                                    if ok
                                    else f"Merged locally; sync failed ({msg})."
                                )
                                st.rerun()
                    else:
                        st.error("No valid transactions could be parsed from this CSV.")

                elif fname.endswith(".json"):
                    parsed_json = None
                    try:
                        parsed_json = json.loads(raw_bytes.decode("utf-8-sig"))
                    except Exception as exc:
                        st.error(f"Invalid JSON backup file: {exc}")

                    if parsed_json is not None:
                        restored, backup_errs = validate_store_data(parsed_json)
                        if backup_errs or restored is None:
                            st.error(
                                "Invalid JSON backup — restore blocked due to validation errors:"
                            )
                            for be in backup_errs[:8]:
                                st.error(be)
                        else:
                            n_tx = sum(len(v) for v in restored["transactions"].values())
                            st.success(
                                f"Valid JSON backup detected ({len(restored['transactions'])} tickers, {n_tx} transactions)."
                            )
                            if st.button(
                                "Restore Portfolio from JSON",
                                type="primary",
                                use_container_width=True,
                                key=f"ledger_restore_btn_{key_ns}",
                            ):
                                recheck_restored, recheck_errs = validate_store_data(
                                    parsed_json
                                )
                                if recheck_errs or recheck_restored is None:
                                    st.error(
                                        "Restore blocked due to backup validation errors."
                                    )
                                else:
                                    st.session_state["portfolio_store"] = recheck_restored
                                    if str(workspace_mode).upper() == "PERSONAL":
                                        st.session_state["personal_store"] = recheck_restored
                                    else:
                                        st.session_state["demo_store"] = recheck_restored
                                    ok, msg = persist_workspace_store(
                                        recheck_restored,
                                        workspace_mode,
                                        commit_message="Restore portfolio store from JSON backup",
                                    )
                                    st.session_state["store_rev"] = (
                                        int(st.session_state.get("store_rev", store_rev)) + 1
                                    )
                                    st.toast(
                                        f"Portfolio restored ({msg})."
                                        if ok
                                        else f"Restored locally; sync failed ({msg})."
                                    )
                                    st.rerun()

    st.markdown("---")
    st.markdown(
        f"#### Accounting Engine Transaction Ledger (Auto-{cost_method} Audit Log)"
    )

    f_col1, f_col2 = st.columns([1.4, 1.0])
    with f_col1:
        filter_asset = st.selectbox(
            "Filter by Asset",
            options=["All"]
            + [names_map.get(k, k) for k in portfolio_transactions.keys()],
            key=f"ledger_filter_asset_{key_ns}",
        )
    with f_col2:
        filter_action = st.selectbox(
            "Filter by Action",
            options=["All", "BUY", "SELL", "DRIP", "DIVIDEND", "SPLIT"],
            key=f"ledger_filter_action_{key_ns}",
        )

    filtered_rows = [
        {k: v for k, v in r.items() if k not in ("Ticker", "Action_Raw")}
        for r in all_tx_rows
        if (filter_asset == "All" or r["Asset"] == filter_asset)
        and (filter_action == "All" or r["Action_Raw"] == filter_action)
    ]

    if not filtered_rows:
        st.info("No transactions match the selected filters.")
        return

    df_tx_log = _sort_ledger_rows_desc(filtered_rows)

    log_rules = [(style_tx_type, ["Action"])]
    if not privacy_mode:
        realized_col = f"Realized P/L ({curr_symbol})"
        log_rules.append((style_pnl_cells, [realized_col]))
    styled_log = apply_table_styles(df_tx_log, log_rules)
    if not privacy_mode and "Quantity / Units" in df_tx_log.columns:
        styled_log = styled_log.format(
            {
                "Quantity / Units": lambda v: fmt_qty(v)
                if isinstance(v, (int, float)) and not isinstance(v, bool)
                else v
            }
        )

    st.dataframe(styled_log, use_container_width=True, hide_index=True)
