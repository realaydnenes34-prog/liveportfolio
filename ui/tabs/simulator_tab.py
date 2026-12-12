from datetime import datetime
import pandas as pd
import streamlit as st

from config.settings import ASSET_NAMES, TZ_TR, US_STOCK_TICKERS
from core.formatters import PRIVACY_MASK, fmt_currency


def render_simulator_tab(
    portfolio_transactions: dict,
    df: pd.DataFrame,
    fx_multiplier: float,
    privacy_mode: bool,
) -> None:
    """Render Tab 5: Weighted Average Cost Simulator & Transaction Code Generator."""
    st.markdown("#### Cost Basis Simulator & Transaction Code Generator")
    st.caption(
        "Simulate a trade on any existing or new instrument on the left, then copy the generated transaction snippet into data/transactions.py."
    )

    sim_col1, sim_col2 = st.columns([1.15, 1.25])

    with sim_col1:
        st.markdown("##### 1. Configure & Preview Trade")

        asset_options = list(portfolio_transactions.keys()) + ["+ ADD NEW ASSET"]
        selected_sim_ticker = st.selectbox(
            "Select Instrument",
            options=asset_options,
            index=asset_options.index("GRID") if "GRID" in asset_options else 0,
            format_func=lambda x: ASSET_NAMES.get(x, x)
            if x != "+ ADD NEW ASSET"
            else "+ Enter New Stock / Fund Symbol",
        )

        if selected_sim_ticker == "+ ADD NEW ASSET":
            custom_ticker = (
                st.text_input(
                    "New Symbol Code (e.g. AAPL, THYAO.IS, TLY)", value="NVDA"
                )
                .upper()
                .strip()
            )
            active_ticker = custom_ticker if custom_ticker else "NEW"
            cur_qty, cur_cost_usd, cur_avg_usd, cur_price_usd = 0.0, 0.0, 0.0, 100.0
        else:
            active_ticker = selected_sim_ticker
            row_match = df[df["Ticker"] == active_ticker]
            if not row_match.empty:
                r_data = row_match.iloc[0]
                cur_qty = float(r_data["Quantity"])
                cur_cost_usd = float(r_data["Total Cost"]) / fx_multiplier
                cur_avg_usd = float(r_data["Avg. Cost"]) / fx_multiplier
                cur_price_usd = float(r_data["Current Price"]) / fx_multiplier
            else:
                cur_qty, cur_cost_usd, cur_avg_usd, cur_price_usd = 0.0, 0.0, 0.0, 0.0

        sim_date = st.date_input("Trade Date", value=datetime.now(TZ_TR).date())
        sim_action = st.radio(
            "Order Type",
            options=[
                "Buy (BUY)",
                "Partial / Full Sell (SELL)",
                "Dividend Reinvestment (DRIP)",
                "Cash Dividend / Yield (DIVIDEND)",
            ],
            horizontal=True,
        )

        default_fee = (
            1.50
            if (
                active_ticker in US_STOCK_TICKERS
                and ("BUY" in sim_action or "SELL" in sim_action)
            )
            else 0.0
        )
        sim_note = st.text_input("Trade Note (Optional)", value="")

        if "BUY" in sim_action:
            c1, c2, c3 = st.columns(3)
            sim_qty = c1.number_input(
                "Shares / Units",
                min_value=0.000001,
                value=1.0,
                step=0.1,
                format="%.6f",
            )
            sim_gross = c2.number_input(
                "Gross Amount ($)",
                min_value=0.01,
                value=round(max(cur_price_usd, 10.0), 2),
                step=10.0,
            )
            sim_fee = c3.number_input(
                "Commission ($)", min_value=0.0, value=default_fee, step=0.50
            )

            total_added = sim_gross + sim_fee
            new_qty = cur_qty + sim_qty
            new_cost = cur_cost_usd + total_added
            new_avg = new_cost / new_qty if new_qty > 0 else 0.0

            if privacy_mode:
                st.info(
                    f"**Buy Simulation Summary ({active_ticker}):**\n"
                    f"- **Cost Added (Incl. Commission):** `+${total_added:,.2f}`\n"
                    f"- **Previous / New Quantity:** `{PRIVACY_MASK}`\n"
                    f"- **Previous / New Avg. Cost:** `{PRIVACY_MASK}`"
                )
            else:
                st.info(
                    f"**Buy Simulation Summary ({active_ticker}):**\n"
                    f"- **Cost Added (Incl. Commission):** `+${total_added:,.2f}`\n"
                    f"- **Previous Qty:** `{cur_qty:.4f}` -> **New Total Qty:** `{new_qty:.4f}`\n"
                    f"- **Previous Avg. Cost:** `${cur_avg_usd:,.2f}` -> **New Avg. Cost:** **`${new_avg:,.2f}`**"
                )
            note_escaped = (sim_note or "Buy Order").replace("'", "\\'")
            generated_line = (
                f'{{"Date": "{sim_date}", "Action": "BUY", "Quantity": {sim_qty}, '
                f'"Gross_Amount": {sim_gross:.2f}, "Fee": {sim_fee:.2f}, "Note": "{note_escaped}"}},'
            )

        elif "SELL" in sim_action:
            if cur_qty > 0:
                sell_mode = st.radio(
                    "Sell Quantity Mode",
                    ["By Percentage (%)", "By Exact Shares"],
                    horizontal=True,
                )
                if sell_mode == "By Percentage (%)":
                    sell_pct = st.slider(
                        "Position Percentage to Sell (%)",
                        min_value=1,
                        max_value=100,
                        value=25,
                    )
                    sim_qty = round(cur_qty * (sell_pct / 100.0), 8)
                else:
                    sim_qty = st.number_input(
                        "Shares to Sell",
                        min_value=0.000001,
                        max_value=float(cur_qty),
                        value=float(cur_qty),
                        format="%.6f",
                    )
                    sell_pct = (sim_qty / cur_qty) * 100.0
            else:
                st.warning(
                    f"No open position (0 shares) currently held for {active_ticker}. You can still generate a historical sell entry."
                )
                sim_qty = st.number_input(
                    "Shares Sold", min_value=0.000001, value=1.0, format="%.6f"
                )
                sell_pct = 100.0

            c1, c2 = st.columns(2)
            default_sell_gross = (
                round(sim_qty * cur_price_usd, 2) if cur_price_usd > 0 else 100.0
            )
            sim_gross_proc = c1.number_input(
                "Gross Proceeds ($)",
                min_value=0.01,
                value=max(default_sell_gross, 0.01),
                step=10.0,
            )
            sim_fee = c2.number_input(
                "Commission / Tax ($)", min_value=0.0, value=default_fee, step=0.50
            )

            net_proc = sim_gross_proc - sim_fee
            cost_removed = cur_cost_usd * (sell_pct / 100.0) if cur_qty > 0 else 0.0
            realized_pnl = net_proc - cost_removed
            rem_qty = max(0.0, cur_qty - sim_qty)
            rem_cost = max(0.0, cur_cost_usd - cost_removed)

            if privacy_mode:
                st.info(
                    f"**Sell Simulation Summary ({active_ticker} - {sell_pct:.1f}% Sell):**\n"
                    f"- **Net Proceeds:** `{PRIVACY_MASK}`\n"
                    f"- **Cost Basis Removed / Realized P/L:** `{PRIVACY_MASK}`\n"
                    f"- **Remaining Position:** `{PRIVACY_MASK}`"
                )
            else:
                st.info(
                    f"**Sell Simulation Summary ({active_ticker} - {sell_pct:.1f}% Sell):**\n"
                    f"- **Shares Sold:** `{sim_qty:.6f}` | **Net Proceeds:** `${net_proc:,.2f}`\n"
                    f"- **Cost Basis Removed:** `-${cost_removed:,.2f}` (at `${cur_avg_usd:,.2f}` avg. cost)\n"
                    f"- **Realized Net P/L:** **`{fmt_currency(realized_pnl, '$')}`**\n"
                    f"- **Remaining:** `{rem_qty:.4f} shares` (`${rem_cost:,.2f}` active cost)"
                )
            note_escaped = (sim_note or "Sell Order").replace("'", "\\'")
            generated_line = (
                f'{{"Date": "{sim_date}", "Action": "SELL", "Quantity": {sim_qty}, '
                f'"Gross_Proceeds": {sim_gross_proc:.2f}, "Fee": {sim_fee:.2f}, "Note": "{note_escaped}"}},'
            )

        elif "DRIP" in sim_action:
            c1, c2 = st.columns(2)
            sim_qty = c1.number_input(
                "Reinvested Shares Added",
                min_value=0.000001,
                value=0.015000,
                format="%.8f",
            )
            sim_div = c2.number_input(
                "Dividend Reinvested ($)", min_value=0.01, value=2.50, step=0.50
            )

            new_qty = cur_qty + sim_qty
            new_avg = cur_cost_usd / new_qty if new_qty > 0 else 0.0

            if privacy_mode:
                st.info(
                    f"**DRIP Simulation Summary ({active_ticker} - $0 Comm.):**\n"
                    f"- **Shares Added:** `+{sim_qty:.6f}`\n"
                    f"- **Total Shares / New Avg. Cost:** `{PRIVACY_MASK}`"
                )
            else:
                st.info(
                    f"**DRIP Simulation Summary ({active_ticker} - $0 Comm.):**\n"
                    f"- **Total Shares:** `{cur_qty:.4f}` -> `{new_qty:.6f}`\n"
                    f"- **Previous Avg. Cost:** `${cur_avg_usd:,.2f}` -> **Diluted Avg. Cost:** **`${new_avg:,.2f}`**"
                )
            note_escaped = (
                sim_note or "Dividend Reinvestment (DRIP - $0 Comm.)"
            ).replace("'", "\\'")
            generated_line = (
                f'{{"Date": "{sim_date}", "Action": "DRIP", "Quantity": {sim_qty}, '
                f'"Dividend": {sim_div:.2f}, "Fee": 0.0, "Note": "{note_escaped}"}},'
            )

        else:
            c1, c2 = st.columns(2)
            sim_div = c1.number_input(
                "Gross Dividend / Yield ($)", min_value=0.01, value=1.00, step=0.25
            )
            sim_fee = c2.number_input(
                "Withholding Tax if Any ($)", min_value=0.0, value=0.0, step=0.10
            )
            note_escaped = (sim_note or "Cash Dividend / Yield").replace("'", "\\'")
            generated_line = (
                f'{{"Date": "{sim_date}", "Action": "DIVIDEND", "Quantity": 0.0, '
                f'"Dividend": {sim_div:.2f}, "Fee": {sim_fee:.2f}, "Note": "{note_escaped}"}},'
            )

    with sim_col2:
        st.markdown("##### 2. Generated Entry Snippet (Copy & Paste)")
        st.success(
            f"Copy the entry below and append it to `RAW_PORTFOLIO_TRANSACTIONS['{active_ticker}']` in `data/transactions.py`:"
        )

        st.code(
            f"# Append to '{active_ticker}' list in data/transactions.py:\n{generated_line}",
            language="python",
        )

        st.markdown("---")
        st.markdown("##### How It Works")
        st.markdown(
            "1. **Pre-Trade Impact:** Test a buy, sell, or DRIP order on the left to inspect its impact on your Weighted Average Cost and realized P/L.\n"
            "2. **Record Executed Trade:** Enter the exact filled share count, gross amount, and commission.\n"
            "3. **One-Click Copy:** Click the copy icon in the code block and paste it into `data/transactions.py`. The accounting engine updates every metric automatically."
        )
