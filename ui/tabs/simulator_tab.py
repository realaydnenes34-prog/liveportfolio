from datetime import datetime
import json
import pandas as pd
import streamlit as st

from config.settings import ASSET_NAMES, TZ_TR, US_STOCK_TICKERS
from core.accounting import compute_available_qty, run_accounting_engine
from core.formatters import PRIVACY_MASK, fmt_currency
from data.store import (
    load_portfolio_store,
    save_portfolio_store,
    validate_transaction_entry,
)
from services.market_data import clear_market_caches


def render_simulator_tab(
    portfolio_transactions: dict,
    store_data: dict,
    df: pd.DataFrame,
    fx_multiplier: float,
    cost_method: str = "WAC",
    privacy_mode: bool = False,
) -> None:
    """Render Tab 7: Trade Manager, Live Cost Simulator & Direct JSON Ledger Entry."""
    st.markdown("#### Trade Manager & Cost Basis Simulator")
    st.caption(
        "Preview the cost-basis and P/L impact of any trade on the left, then add it directly to your active portfolio store or copy the JSON entry."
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
            existing_raw: list[dict] = []
        else:
            active_ticker = selected_sim_ticker
            existing_raw = list(
                store_data.get("transactions", {}).get(active_ticker, [])
            )
            row_match = df[df["Ticker"] == active_ticker]
            if not row_match.empty:
                r_data = row_match.iloc[0]
                cur_qty = float(r_data["Quantity"])
                cur_cost_usd = (
                    float(r_data["Total Cost"]) / fx_multiplier
                    if fx_multiplier > 0
                    else 0.0
                )
                cur_avg_usd = (
                    float(r_data["Avg. Cost"]) / fx_multiplier
                    if fx_multiplier > 0
                    else 0.0
                )
                cur_price_usd = (
                    float(r_data["Current Price"]) / fx_multiplier
                    if fx_multiplier > 0
                    else 0.0
                )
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
        mask_preview_qty = False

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

            tx_payload = {
                "Date": str(sim_date),
                "Action": "BUY",
                "Quantity": round(float(sim_qty), 8),
                "Gross_Amount": round(float(sim_gross), 2),
                "Fee": round(float(sim_fee), 2),
                "Note": sim_note.strip() or "Buy Order",
            }
            if sim_fee > 0 and active_ticker in US_STOCK_TICKERS:
                tx_payload["Fee_Type"] = "US Brokerage Commission"

            sim_rows = run_accounting_engine(
                {active_ticker: existing_raw + [dict(tx_payload, __sim__=True)]},
                method=cost_method,
            )[active_ticker]
            sim_row = next(
                (r for r in reversed(sim_rows) if r.get("__sim__")), sim_rows[-1]
            )
            total_added = float(sim_row["Total_Cost"])
            new_qty = float(sim_row["Running_Qty"])
            new_avg = float(sim_row["Running_Avg_Cost"])

            if privacy_mode:
                st.info(
                    f"**Buy Simulation Summary ({active_ticker} • AUTO-{cost_method}):**\n"
                    f"- **Cost Added (Incl. Commission):** `+${total_added:,.2f}`\n"
                    f"- **Previous / New Quantity:** `{PRIVACY_MASK}`\n"
                    f"- **Previous / New Avg. Cost:** `{PRIVACY_MASK}`"
                )
            else:
                st.info(
                    f"**Buy Simulation Summary ({active_ticker} • AUTO-{cost_method}):**\n"
                    f"- **Cost Added (Incl. Commission):** `+${total_added:,.2f}`\n"
                    f"- **Previous Qty:** `{cur_qty:.4f}` -> **Post-Trade Qty:** `{new_qty:.4f}`\n"
                    f"- **Previous Avg. Cost:** `${cur_avg_usd:,.2f}` -> **Post-Trade Avg. Cost:** **`${new_avg:,.2f}`**"
                )

        elif "SELL" in sim_action:
            if cur_qty > 0:
                if privacy_mode:
                    st.caption(
                        "Privacy Mode active: position size & dollar proceeds defaults are masked."
                    )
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
                    if privacy_mode:
                        mask_preview_qty = True
                else:
                    if privacy_mode:
                        sim_qty = st.number_input(
                            "Shares to Sell",
                            min_value=0.000001,
                            value=1.0,
                            format="%.6f",
                        )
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
                    f"No open position (0 shares) currently held for {active_ticker}. Select a historical date when shares were held, or record a BUY first."
                )
                sim_qty = st.number_input(
                    "Shares Sold", min_value=0.000001, value=1.0, format="%.6f"
                )
                sell_pct = 100.0

            c1, c2 = st.columns(2)
            if privacy_mode:
                default_sell_gross = round(max(cur_price_usd, 100.0), 2)
            else:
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

            tx_payload = {
                "Date": str(sim_date),
                "Action": "SELL",
                "Quantity": round(float(sim_qty), 8),
                "Gross_Proceeds": round(float(sim_gross_proc), 2),
                "Fee": round(float(sim_fee), 2),
                "Note": sim_note.strip() or "Sell Order",
            }
            if sim_fee > 0 and active_ticker in US_STOCK_TICKERS:
                tx_payload["Fee_Type"] = "US Brokerage Commission"

            sim_rows = run_accounting_engine(
                {active_ticker: existing_raw + [dict(tx_payload, __sim__=True)]},
                method=cost_method,
            )[active_ticker]
            sim_row = next(
                (r for r in reversed(sim_rows) if r.get("__sim__")), sim_rows[-1]
            )
            net_proc = float(sim_row.get("Net_Proceeds", sim_gross_proc - sim_fee))
            cost_removed = abs(float(sim_row["Total_Cost"]))
            realized_pnl = float(sim_row["Realized_Profit"])
            rem_qty = float(sim_row["Running_Qty"])
            rem_cost = (
                rem_qty * float(sim_row["Running_Avg_Cost"]) if rem_qty > 0 else 0.0
            )
            eff_sell_pct = float(sim_row.get("Sell_Ratio_Pct", sell_pct))

            if privacy_mode:
                st.info(
                    f"**Sell Simulation Summary ({active_ticker} • AUTO-{cost_method} • {eff_sell_pct:.1f}% Sell):**\n"
                    f"- **Net Proceeds:** `{PRIVACY_MASK}`\n"
                    f"- **Cost Basis Removed / Realized P/L:** `{PRIVACY_MASK}`\n"
                    f"- **Remaining Position:** `{PRIVACY_MASK}`"
                )
            else:
                st.info(
                    f"**Sell Simulation Summary ({active_ticker} • AUTO-{cost_method} • {eff_sell_pct:.1f}% Sell):**\n"
                    f"- **Shares Sold:** `{sim_qty:.6f}` | **Net Proceeds:** `${net_proc:,.2f}`\n"
                    f"- **Cost Basis Removed ({cost_method}):** `-${cost_removed:,.2f}`\n"
                    f"- **Realized Net P/L:** **`{fmt_currency(realized_pnl, '$')}`**\n"
                    f"- **Remaining:** `{rem_qty:.4f} shares` (`${rem_cost:,.2f}` active cost)"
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

            tx_payload = {
                "Date": str(sim_date),
                "Action": "DRIP",
                "Quantity": round(float(sim_qty), 8),
                "Dividend": round(float(sim_div), 2),
                "Fee": 0.0,
                "Note": sim_note.strip() or "Dividend Reinvestment (DRIP - $0 Comm.)",
            }

            sim_rows = run_accounting_engine(
                {active_ticker: existing_raw + [dict(tx_payload, __sim__=True)]},
                method=cost_method,
            )[active_ticker]
            sim_row = next(
                (r for r in reversed(sim_rows) if r.get("__sim__")), sim_rows[-1]
            )
            new_qty = float(sim_row["Running_Qty"])
            new_avg = float(sim_row["Running_Avg_Cost"])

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

        else:
            c1, c2 = st.columns(2)
            sim_div = c1.number_input(
                "Gross Dividend / Yield ($)", min_value=0.01, value=1.00, step=0.25
            )
            sim_fee = c2.number_input(
                "Withholding Tax if Any ($)", min_value=0.0, value=0.0, step=0.10
            )
            tx_payload = {
                "Date": str(sim_date),
                "Action": "DIVIDEND",
                "Quantity": 0.0,
                "Dividend": round(float(sim_div), 2),
                "Fee": round(float(sim_fee), 2),
                "Note": sim_note.strip() or "Cash Dividend / Yield",
            }

        if st.button(
            "+ Add Trade Directly to Portfolio",
            type="primary",
            use_container_width=True,
        ):
            avail_qty = compute_available_qty(
                store_data.get("transactions", {}).get(active_ticker, []),
                as_of_date=str(sim_date),
            )
            errs = validate_transaction_entry(
                active_ticker, tx_payload, available_qty=avail_qty
            )
            if errs:
                st.error("Validation error: " + "; ".join(errs))
            else:
                store_data.setdefault("transactions", {}).setdefault(
                    active_ticker, []
                ).append(tx_payload)
                ok, msg = save_portfolio_store(store_data)
                clear_market_caches(scope="portfolio")
                if ok:
                    st.toast(f"Added {tx_payload['Action']} for {active_ticker} ({msg}).")
                else:
                    st.toast(f"Added {tx_payload['Action']} to session ({msg}).")
                st.rerun()

    with sim_col2:
        st.markdown("##### 2. Live Store Status & JSON Entry")
        disk_store = load_portfolio_store()
        disk_count = sum(len(v) for v in disk_store["transactions"].values())
        sess_count = sum(len(v) for v in store_data.get("transactions", {}).values())

        st.success(
            f"Active Ledger: **{sess_count} transactions** across **{len(store_data.get('transactions', {}))} instruments** (stored in `data/portfolio_data.json`)."
        )

        if sess_count != disk_count:
            st.warning(
                f"Session has {sess_count} transactions vs. {disk_count} on disk."
            )

        if st.button("Reset Session to Disk File", use_container_width=True):
            st.session_state["portfolio_store"] = load_portfolio_store()
            clear_market_caches(scope="portfolio")
            st.rerun()

        preview_payload = dict(tx_payload)
        if mask_preview_qty:
            preview_payload["Quantity"] = PRIVACY_MASK

        st.code(
            f"// Target: data/portfolio_data.json -> transactions['{active_ticker}']\n"
            + json.dumps(preview_payload, indent=2, ensure_ascii=False),
            language="json",
        )

        st.markdown("---")
        st.markdown("##### How It Works")
        st.markdown(
            "1. **Pre-Trade Impact:** Test a buy, sell, DRIP, or cash dividend on the left to inspect its effect on your cost basis and realized P/L.\n"
            "2. **One-Click Portfolio Commit:** Click **+ Add Trade Directly to Portfolio** to append the entry straight into `data/portfolio_data.json` and update all 8 tabs immediately.\n"
            "3. **Cloud Safe Backup:** In read-only cloud deployments, changes remain live in your session and can be exported from **Ledger & Reports**."
        )
