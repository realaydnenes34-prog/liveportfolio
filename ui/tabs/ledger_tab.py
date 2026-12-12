import pandas as pd
import streamlit as st

from config.settings import ASSET_NAMES
from core.accounting import clean_zero
from core.formatters import PRIVACY_MASK, style_pnl_cells, style_tx_type


def render_ledger_tab(
    portfolio_transactions: dict,
    fx_multiplier: float,
    curr_symbol: str,
    privacy_mode: bool,
) -> None:
    """Render Tab 6: Full Accounting Engine Transaction Ledger."""
    st.markdown("#### Accounting Engine Transaction Ledger (Auto-WAC Audit Log)")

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

    tx_rows = []
    for ticker, txs in portfolio_transactions.items():
        asset_label = ASSET_NAMES.get(ticker, ticker)
        if filter_asset != "All" and asset_label != filter_asset:
            continue

        for tx in txs:
            action = tx.get("Action", "BUY")
            if filter_action != "All" and action != filter_action:
                continue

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

            tx_rows.append(
                {
                    "Date": tx["Date"],
                    "Asset": asset_label,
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

    if not tx_rows:
        st.info("No transactions match the selected filters.")
        return

    df_tx_log = pd.DataFrame(tx_rows).sort_values("Date", ascending=False)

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
