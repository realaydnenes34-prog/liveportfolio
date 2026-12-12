from datetime import datetime
import json
import pandas as pd
import streamlit as st

from config.settings import ASSET_NAMES, TZ_TR
from core.accounting import clean_zero
from core.formatters import PRIVACY_MASK, style_pnl_cells, style_tx_type
from core.reports import generate_excel_report, generate_pdf_statement
from data.store import (
    build_sample_csv_template,
    export_store_json_bytes,
    merge_transactions,
    normalize_store_data,
    parse_csv_transactions,
    save_portfolio_store,
)


def render_ledger_tab(
    portfolio_transactions: dict,
    store_data: dict,
    df: pd.DataFrame,
    cash_summary: dict,
    risk_metrics: dict,
    xirr_pct: float | None,
    scorecard: dict,
    fx_multiplier: float,
    usd_try_rate: float,
    curr_symbol: str,
    cost_method: str,
    privacy_mode: bool,
) -> None:
    """Render Tab 8: Executive Export Hub (PDF/Excel/CSV/JSON), Data Import & Audit Ledger."""
    st.markdown("#### Executive Export Hub & Data Management")

    today_tag = datetime.now(TZ_TR).strftime("%Y%m%d")

    excel_bytes = generate_excel_report(
        df=df,
        portfolio_transactions=portfolio_transactions,
        cash_ledger=store_data.get("cash_ledger", []),
        cash_summary=cash_summary,
        risk_metrics=risk_metrics,
        xirr_pct=xirr_pct,
        scorecard=scorecard,
        curr_symbol=curr_symbol,
        fx_multiplier=fx_multiplier,
        cost_method=cost_method,
        usd_try_rate=usd_try_rate,
        privacy_mode=privacy_mode,
    )
    pdf_bytes = generate_pdf_statement(
        df=df,
        portfolio_transactions=portfolio_transactions,
        cash_summary=cash_summary,
        risk_metrics=risk_metrics,
        xirr_pct=xirr_pct,
        scorecard=scorecard,
        curr_symbol=curr_symbol,
        fx_multiplier=fx_multiplier,
        cost_method=cost_method,
        usd_try_rate=usd_try_rate,
        privacy_mode=privacy_mode,
    )

    # Full CSV export rows
    all_tx_rows = []
    for ticker, txs in portfolio_transactions.items():
        asset_label = ASSET_NAMES.get(ticker, ticker)
        for tx in txs:
            action = tx.get("Action", "BUY")
            q = clean_zero(tx.get("Quantity", 0.0))
            c = clean_zero(tx.get("Total_Cost", 0.0) * fx_multiplier)
            r = clean_zero(tx.get("Realized_Profit", 0.0) * fx_multiplier)
            d = clean_zero(tx.get("Dividend", 0.0) * fx_multiplier)
            fee = clean_zero(tx.get("Fee", 0.0) * fx_multiplier)
            sell_ratio = tx.get("Sell_Ratio_Pct", 0.0)
            running_avg = clean_zero(tx.get("Running_Avg_Cost", 0.0) * fx_multiplier)
            try_amt = tx.get("TRY_Amount", None)
            note = tx.get("Note", "")

            if action == "DIVIDEND":
                tx_type = "DIVIDEND / YIELD"
            elif action == "DRIP":
                tx_type = "DRIP (REINVESTMENT)"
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
                    else (f"₺{abs(try_amt):,.2f}" if try_amt is not None else "-"),
                    "Note": PRIVACY_MASK if privacy_mode else note,
                }
            )

    df_export = (
        pd.DataFrame(all_tx_rows)
        .drop(columns=["Action_Raw"])
        .sort_values("Date", ascending=False)
        if all_tx_rows
        else pd.DataFrame()
    )
    csv_bytes = df_export.to_csv(index=False).encode("utf-8-sig")
    json_bytes = export_store_json_bytes(store_data)

    d1, d2, d3, d4 = st.columns(4)
    d1.download_button(
        "Download PDF Statement",
        data=pdf_bytes,
        file_name=f"liveportfolio_statement_{cost_method}_{today_tag}.pdf",
        mime="application/pdf",
        use_container_width=True,
    )
    d2.download_button(
        "Download Excel Workbook",
        data=excel_bytes,
        file_name=f"liveportfolio_report_{cost_method}_{today_tag}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )
    d3.download_button(
        "Download CSV Ledger",
        data=csv_bytes,
        file_name=f"liveportfolio_ledger_{cost_method}_{today_tag}.csv",
        mime="text/csv",
        use_container_width=True,
    )
    d4.download_button(
        "Download JSON Backup",
        data=json_bytes,
        file_name=f"portfolio_data_backup_{today_tag}.json",
        mime="application/json",
        use_container_width=True,
    )

    with st.expander("Import Brokerage CSV / Restore JSON Backup", expanded=False):
        imp1, imp2 = st.columns([1.0, 1.8])
        with imp1:
            st.markdown("##### 1. CSV Template")
            st.caption(
                "Supports comma or semicolon CSV files with English or Turkish brokerage headers (e.g., Date, Ticker, Action, Quantity, Gross_Amount, Fee)."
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
                            use_container_width=True,
                        ):
                            merged, added = merge_transactions(
                                store_data.get("transactions", {}), parsed_dict
                            )
                            store_data["transactions"] = merged
                            ok, msg = save_portfolio_store(store_data)
                            st.cache_data.clear()
                            st.toast(f"Merged {added} trades ({msg}).")
                            st.rerun()
                    else:
                        st.error("No valid transactions could be parsed from this CSV.")

                elif fname.endswith(".json"):
                    try:
                        parsed_json = json.loads(raw_bytes.decode("utf-8-sig"))
                        restored = normalize_store_data(parsed_json)
                        n_tx = sum(len(v) for v in restored["transactions"].values())
                        st.success(
                            f"Valid JSON backup detected ({len(restored['transactions'])} tickers, {n_tx} transactions)."
                        )
                        if st.button(
                            "Restore Portfolio from JSON",
                            type="primary",
                            use_container_width=True,
                        ):
                            st.session_state["portfolio_store"] = restored
                            ok, msg = save_portfolio_store(restored)
                            st.cache_data.clear()
                            st.toast(f"Portfolio restored ({msg}).")
                            st.rerun()
                    except Exception as exc:
                        st.error(f"Invalid JSON backup file: {exc}")

    st.markdown("---")
    st.markdown(
        f"#### Accounting Engine Transaction Ledger (Auto-{cost_method} Audit Log)"
    )

    f_col1, f_col2 = st.columns([1.4, 1.0])
    with f_col1:
        filter_asset = st.selectbox(
            "Filter by Asset",
            options=["All"]
            + [ASSET_NAMES.get(k, k) for k in portfolio_transactions.keys()],
        )
    with f_col2:
        filter_action = st.selectbox(
            "Filter by Action",
            options=["All", "BUY", "SELL", "DRIP", "DIVIDEND"],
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

    df_tx_log = pd.DataFrame(filtered_rows).sort_values("Date", ascending=False)

    if privacy_mode:
        try:
            styled_log = df_tx_log.style.map(style_tx_type, subset=["Action"])
        except AttributeError:
            styled_log = df_tx_log.style.applymap(style_tx_type, subset=["Action"])
    else:
        realized_col = f"Realized P/L ({curr_symbol})"
        try:
            styled_log = (
                df_tx_log.style.map(style_tx_type, subset=["Action"]).map(
                    style_pnl_cells, subset=[realized_col]
                )
            )
        except AttributeError:
            styled_log = (
                df_tx_log.style.applymap(style_tx_type, subset=["Action"]).applymap(
                    style_pnl_cells, subset=[realized_col]
                )
            )

    st.dataframe(styled_log, use_container_width=True, hide_index=True)
