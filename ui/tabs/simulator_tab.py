from datetime import date, datetime
import json
import uuid
import pandas as pd
import streamlit as st

from config.settings import (
    ASSET_METADATA,
    ASSET_NAMES,
    DEFAULT_USD_TRY_FALLBACK,
    TZ_TR,
    US_STOCK_TICKERS,
)
from core.accounting import QTY_ZERO_EPS, compute_available_qty, run_accounting_engine
from core.formatters import PRIVACY_MASK, fmt_currency, fmt_qty
from core.rebalance import (
    build_cash_entry_for_trade,
    remove_linked_cash_for_trade,
    sync_linked_cash_on_trade_update,
)
from data.demo_data import build_demo_portfolio_store
from data.store import (
    default_manual_price_currency,
    delete_transaction_entry,
    remove_manual_price_override,
    resolve_ticker_meta,
    set_manual_price_override,
    update_transaction_entry,
    validate_cash_entry,
    validate_ticker_ledger_sequence,
    validate_transaction_entry,
)
from services.tefas import is_tefas_ticker
from services.workspace import (
    load_personal_workspace_store,
    persist_workspace_store,
)


def _parse_date_safe(date_str: str) -> date:
    try:
        return datetime.strptime(str(date_str), "%Y-%m-%d").date()
    except Exception:
        return datetime.now(TZ_TR).date()


def _bump_store_rev(cur_rev: int) -> None:
    st.session_state["store_rev"] = int(st.session_state.get("store_rev", cur_rev)) + 1


def _convert_input_to_usd(amount_inp: float, fx_used: float, is_try_input: bool) -> float:
    """Convert TRY or USD form input to USD using 4-6 decimal places to prevent rounding drift."""
    amt = float(amount_inp or 0.0)
    if is_try_input:
        fx = float(fx_used or DEFAULT_USD_TRY_FALLBACK)
        return round(amt / fx, 6) if fx > 0 else round(amt, 4)
    return round(amt, 4)


def _resolve_edit_numeric_default(cur_tx: dict, key: str, default: float = 0.0) -> float:
    """Preserve explicit zero defaults when editing transactions."""
    raw = (cur_tx or {}).get(key)
    if raw is None:
        return float(default)
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return float(default)


def _resolve_existing_position_state(
    active_ticker: str,
    df: pd.DataFrame | None,
    portfolio_transactions: dict | None,
    fx_multiplier: float,
) -> tuple[float, float, float, float, bool]:
    """Return (qty, cost_usd, avg_usd, price_usd, exists_in_portfolio) for active_ticker."""
    tkr = str(active_ticker or "").strip().upper()
    row_match = (
        df[df["Ticker"] == tkr]
        if (df is not None and not df.empty and "Ticker" in df.columns)
        else pd.DataFrame()
    )
    tkr_txs = (portfolio_transactions or {}).get(tkr, [])
    exists = (not row_match.empty) or bool(tkr_txs)
    if not row_match.empty:
        r_data = row_match.iloc[0]
        cur_qty = float(r_data["Quantity"])
        if tkr_txs and "Running_Cost" in tkr_txs[-1]:
            cur_cost_usd = float(tkr_txs[-1]["Running_Cost"] or 0.0)
            cur_avg_usd = float(tkr_txs[-1].get("Running_Avg_Cost", 0.0) or 0.0)
        else:
            cur_cost_usd = (
                float(r_data["Total Cost"]) / fx_multiplier if fx_multiplier > 0 else 0.0
            )
            cur_avg_usd = (
                float(r_data["Avg. Cost"]) / fx_multiplier if fx_multiplier > 0 else 0.0
            )
        cur_price_usd = (
            float(r_data["Current Price"]) / fx_multiplier if fx_multiplier > 0 else 0.0
        )
        return cur_qty, cur_cost_usd, cur_avg_usd, cur_price_usd, exists
    if tkr_txs and "Running_Qty" in tkr_txs[-1]:
        cur_qty = float(tkr_txs[-1].get("Running_Qty", 0.0) or 0.0)
        cur_cost_usd = float(tkr_txs[-1].get("Running_Cost", 0.0) or 0.0)
        cur_avg_usd = float(tkr_txs[-1].get("Running_Avg_Cost", 0.0) or 0.0)
        return cur_qty, cur_cost_usd, cur_avg_usd, cur_avg_usd, True
    return 0.0, 0.0, 0.0, 0.0, exists


def _resolve_edit_usd_from_try(
    try_val: float,
    fx_rate: float,
    usd_fallback: float,
    sync_from_try: bool,
) -> float:
    """Recalculate USD amount from TRY using fx_rate when sync_from_try is enabled."""
    if sync_from_try and float(try_val or 0.0) > 0 and float(fx_rate or 0.0) > 0:
        return _convert_input_to_usd(float(try_val), float(fx_rate), True)
    return round(float(usd_fallback or 0.0), 4)


def _render_add_trade_view(
    portfolio_transactions: dict,
    store_data: dict,
    df: pd.DataFrame,
    fx_multiplier: float,
    cost_method: str,
    privacy_mode: bool,
    workspace_mode: str,
    store_rev: int,
    usd_try_rate: float,
    meta_map: dict,
    names_map: dict,
) -> None:
    key_ns = f"{workspace_mode}_{store_rev}"
    sim_col1, sim_col2 = st.columns([1.15, 1.25])

    with sim_col1:
        st.markdown("##### 1. Configure & Preview Trade")

        existing_tickers = list(portfolio_transactions.keys())
        asset_options = existing_tickers + ["+ ADD NEW ASSET"]
        default_idx = 0
        if "GRID" in existing_tickers:
            default_idx = asset_options.index("GRID")
        elif "QQQ" in existing_tickers:
            default_idx = asset_options.index("QQQ")

        sel_tkr_key = f"tm_add_sel_tkr_{key_ns}"
        new_sym_key = f"tm_new_sym_{key_ns}"
        st.session_state.setdefault(new_sym_key, "NVDA")

        pending_trade = st.session_state.pop("_pending_trade_ticker", None)
        if pending_trade:
            clean_pt = str(pending_trade).strip().upper()
            if clean_pt in existing_tickers:
                st.session_state[sel_tkr_key] = clean_pt
            elif clean_pt:
                st.session_state[sel_tkr_key] = "+ ADD NEW ASSET"
                st.session_state[new_sym_key] = clean_pt

        if sel_tkr_key not in st.session_state or st.session_state[sel_tkr_key] not in asset_options:
            st.session_state[sel_tkr_key] = asset_options[default_idx]

        selected_sim_ticker = st.selectbox(
            "Select Instrument",
            options=asset_options,
            format_func=lambda x: names_map.get(x, x)
            if x != "+ ADD NEW ASSET"
            else "+ Enter New Stock / ETF / TEFAS Symbol",
            key=sel_tkr_key,
        )

        custom_name = ""
        custom_class = "US Equity"
        custom_ccy = "USD"
        custom_is_manual = False
        custom_init_nav = 0.0

        if selected_sim_ticker == "+ ADD NEW ASSET":
            with st.container():
                custom_ticker = (
                    st.text_input(
                        "New Symbol Code (e.g. AAPL, THYAO.IS, TLY)",
                        key=new_sym_key,
                    )
                    .upper()
                    .strip()
                )
                active_ticker = custom_ticker if custom_ticker else "NEW"
                inferred = resolve_ticker_meta(
                    active_ticker, store_data.get("asset_overrides")
                )
                mc1, mc2 = st.columns([1.2, 1.0])
                custom_name = mc1.text_input(
                    "Asset Display Name",
                    value="" if inferred.get("name") == active_ticker else str(inferred.get("name", "")),
                    placeholder="e.g. NVIDIA Corp. or TEFAS TLY Fund",
                    key=f"tm_new_name_{key_ns}_{active_ticker}",
                ).strip()
                cls_opts = [
                    "US Equity",
                    "US ETF",
                    "International ETF",
                    "BIST Equity",
                    "TEFAS Fund",
                    "Commodity",
                    "Fixed Income",
                    "Other",
                ]
                inf_cls = inferred.get("asset_class", "US Equity")
                if inf_cls and inf_cls not in cls_opts:
                    cls_opts.append(inf_cls)
                custom_class = mc2.selectbox(
                    "Asset Class",
                    options=cls_opts,
                    index=cls_opts.index(inf_cls) if inf_cls in cls_opts else 0,
                    key=f"tm_new_cls_{key_ns}_{active_ticker}",
                )
                mc3, mc4 = st.columns([0.9, 1.3])
                inf_ccy = (
                    "TRY"
                    if custom_class == "TEFAS Fund"
                    else inferred.get("native_currency", "USD")
                )
                ccy_opts = ["USD", "TRY"]
                if inf_ccy == "MULTI":
                    ccy_opts.append("MULTI")
                custom_ccy = mc3.radio(
                    "Native Currency",
                    options=ccy_opts,
                    index=ccy_opts.index(inf_ccy) if inf_ccy in ccy_opts else 0,
                    horizontal=True,
                    key=f"tm_new_ccy_{key_ns}_{active_ticker}_{custom_class}",
                )
                default_manual = (
                    True
                    if custom_class == "TEFAS Fund"
                    else bool(inferred.get("is_manual", False))
                )
                custom_is_manual = mc4.toggle(
                    "Manual / TEFAS Pricing (No Yahoo Quote)",
                    value=default_manual,
                    key=f"tm_new_manual_{key_ns}_{active_ticker}_{custom_class}",
                )
                if custom_is_manual:
                    custom_init_nav = float(
                        st.number_input(
                            f"Optional Current NAV ({custom_ccy}, 0 = Auto TEFAS / Avg Cost)",
                            min_value=0.0,
                            value=0.0,
                            step=1.0,
                            format="%.4f",
                            key=f"tm_new_nav_{key_ns}_{active_ticker}",
                        )
                    )
                cur_qty, cur_cost_usd, cur_avg_usd, cur_price_usd, exists_in_port = (
                    _resolve_existing_position_state(
                        active_ticker, df, portfolio_transactions, fx_multiplier
                    )
                )
                if not exists_in_port and cur_price_usd <= 0.0:
                    cur_price_usd = 100.0
                elif exists_in_port:
                    st.caption(
                        f"Existing portfolio ticker detected: **{active_ticker}** (current qty: `{fmt_qty(cur_qty)}`)."
                    )
                existing_raw: list[dict] = list(
                    store_data.get("transactions", {}).get(active_ticker, [])
                )
        else:
            st.empty()
            active_ticker = selected_sim_ticker
            existing_raw = list(
                store_data.get("transactions", {}).get(active_ticker, [])
            )
            cur_qty, cur_cost_usd, cur_avg_usd, cur_price_usd, _ = (
                _resolve_existing_position_state(
                    active_ticker, df, portfolio_transactions, fx_multiplier
                )
            )

        sim_date = st.date_input(
            "Trade Date", value=datetime.now(TZ_TR).date(), key=f"tm_date_{key_ns}"
        )
        sim_action = st.radio(
            "Order Type",
            options=[
                "Buy (BUY)",
                "Partial / Full Sell (SELL)",
                "Dividend Reinvestment (DRIP)",
                "Cash Dividend / Yield (DIVIDEND)",
                "Stock Split / Bedelsiz (SPLIT)",
            ],
            horizontal=True,
            key=f"tm_action_{key_ns}",
        )
        is_split_action = "SPLIT" in sim_action

        active_meta = meta_map.get(active_ticker) or resolve_ticker_meta(
            active_ticker, store_data.get("asset_overrides")
        )
        default_try_entry = (
            custom_ccy == "TRY"
            if selected_sim_ticker == "+ ADD NEW ASSET"
            else (
                active_meta.get("native_currency") == "TRY"
                or active_ticker.endswith(".IS")
            )
        )
        spot_fx = float(usd_try_rate or DEFAULT_USD_TRY_FALLBACK)
        if spot_fx <= 0:
            spot_fx = DEFAULT_USD_TRY_FALLBACK

        if not is_split_action:
            ec1, ec2 = st.columns([1.2, 1.0])
            entry_ccy_choice = ec1.radio(
                "Input Currency",
                options=["USD ($)", "TRY (₺)"],
                index=1 if default_try_entry else 0,
                horizontal=True,
                key=f"tm_entry_ccy_{key_ns}_{active_ticker}_{custom_ccy}",
            )
            is_try_input = "TRY" in entry_ccy_choice
            if is_try_input:
                fx_used = float(
                    ec2.number_input(
                        "FX Rate (USD/TRY)",
                        min_value=1.0,
                        value=round(spot_fx, 4),
                        step=0.1,
                        format="%.4f",
                        key=f"tm_fx_{key_ns}",
                    )
                )
            else:
                fx_used = 1.0
                ec2.caption(f"Spot USD/TRY reference: ₺{spot_fx:,.2f}")
        else:
            entry_ccy_choice = "USD ($)"
            is_try_input = False
            fx_used = 1.0

        default_fee_usd = (
            1.50
            if (
                active_ticker in US_STOCK_TICKERS
                and ("BUY" in sim_action or "SELL" in sim_action)
            )
            else 0.0
        )
        sim_note = st.text_input(
            "Trade Note (Optional)", value="", key=f"tm_note_{key_ns}"
        )
        mask_preview_qty = False
        cash_gross_inp = 0.0
        cash_fee_inp = 0.0

        if "BUY" in sim_action:
            c1, c2, c3 = st.columns(3)
            sim_qty = c1.number_input(
                "Shares / Units",
                min_value=1e-8,
                value=1.0,
                step=0.1,
                format="%.8f",
                key=f"tm_buy_qty_{key_ns}",
            )
            default_gross_disp = round(
                max(cur_price_usd, 10.0) * (fx_used if is_try_input else 1.0), 2
            )
            ccy_lbl = "₺" if is_try_input else "$"
            sim_gross_inp = c2.number_input(
                f"Gross Amount ({ccy_lbl})",
                min_value=0.01,
                value=default_gross_disp,
                step=10.0,
                format="%.4f" if not is_try_input else "%.2f",
                key=f"tm_buy_gross_{key_ns}_{active_ticker}_{entry_ccy_choice}",
            )
            sim_fee_inp = c3.number_input(
                f"Commission ({ccy_lbl})",
                min_value=0.0,
                value=round(
                    default_fee_usd * (fx_used if is_try_input else 1.0), 2
                ),
                step=0.50,
                format="%.4f" if not is_try_input else "%.2f",
                key=f"tm_buy_fee_{key_ns}_{active_ticker}_{entry_ccy_choice}",
            )
            cash_gross_inp = float(sim_gross_inp)
            cash_fee_inp = float(sim_fee_inp)
            sim_gross_usd = _convert_input_to_usd(sim_gross_inp, fx_used, is_try_input)
            sim_fee_usd = _convert_input_to_usd(sim_fee_inp, fx_used, is_try_input)

            tx_payload = {
                "Date": str(sim_date),
                "Action": "BUY",
                "Quantity": round(float(sim_qty), 8),
                "Gross_Amount": max(sim_gross_usd, 0.0001),
                "Fee": max(sim_fee_usd, 0.0),
                "Note": sim_note.strip() or "Buy Order",
            }
            if is_try_input:
                tx_payload["TRY_Amount"] = round(float(sim_gross_inp), 2)
                if sim_fee_inp > 0:
                    tx_payload["Fee_TRY"] = round(float(sim_fee_inp), 2)
            if sim_fee_usd > 0 and active_ticker in US_STOCK_TICKERS:
                tx_payload["Fee_Type"] = "US Brokerage Commission"

            sim_rows = run_accounting_engine(
                {active_ticker: existing_raw + [dict(tx_payload, __sim__=True)]},
                method=cost_method,
            )[active_ticker]
            sim_idx = next(
                (i for i in range(len(sim_rows) - 1, -1, -1) if sim_rows[i].get("__sim__")),
                len(sim_rows) - 1,
            )
            sim_row = sim_rows[sim_idx]
            prev_qty_sim = (
                float(sim_rows[sim_idx - 1]["Running_Qty"]) if sim_idx > 0 else 0.0
            )
            prev_avg_sim = (
                float(sim_rows[sim_idx - 1]["Running_Avg_Cost"]) if sim_idx > 0 else 0.0
            )
            total_added = float(sim_row["Total_Cost"])
            new_qty = float(sim_row["Running_Qty"])
            new_avg = float(sim_row["Running_Avg_Cost"])

            if privacy_mode:
                st.info(
                    f"**Buy Simulation Summary ({active_ticker} • AUTO-{cost_method}):**\n"
                    f"- **Cost Added (Incl. Commission):** `{PRIVACY_MASK}`\n"
                    f"- **Previous / New Quantity:** `{PRIVACY_MASK}`\n"
                    f"- **Previous / New Avg. Cost:** `{PRIVACY_MASK}`"
                )
            else:
                st.info(
                    f"**Buy Simulation Summary ({active_ticker} • AUTO-{cost_method}):**\n"
                    f"- **Cost Added (USD Eq.):** `+${total_added:,.2f}`\n"
                    f"- **Previous Qty:** `{fmt_qty(prev_qty_sim)}` -> **Post-Trade Qty:** `{fmt_qty(new_qty)}`\n"
                    f"- **Previous Avg. Cost:** `${prev_avg_sim:,.2f}` -> **Post-Trade Avg. Cost:** **`${new_avg:,.2f}`**"
                )

        elif "SELL" in sim_action:
            avail_as_of = compute_available_qty(existing_raw, as_of_date=str(sim_date))
            if avail_as_of > QTY_ZERO_EPS:
                if privacy_mode:
                    st.caption(
                        "Privacy Mode active: position size & proceeds defaults are masked."
                    )
                sell_mode = st.radio(
                    "Sell Quantity Mode",
                    ["By Percentage (%)", "By Exact Shares"],
                    horizontal=True,
                    key=f"tm_sell_mode_{key_ns}",
                )
                if sell_mode == "By Percentage (%)":
                    sell_pct = st.slider(
                        "Position Percentage to Sell (%)",
                        min_value=1,
                        max_value=100,
                        value=25,
                        key=f"tm_sell_pct_{key_ns}",
                    )
                    sim_qty = round(avail_as_of * (sell_pct / 100.0), 8)
                    if privacy_mode:
                        mask_preview_qty = True
                else:
                    if privacy_mode:
                        sim_qty = st.number_input(
                            "Shares to Sell",
                            min_value=1e-8,
                            value=1.0,
                            format="%.8f",
                            key=f"tm_sell_qty_priv_{key_ns}",
                        )
                    else:
                        sell_min = 1e-8
                        sell_fmt = "%.8f"
                        sim_qty = st.number_input(
                            "Shares to Sell",
                            min_value=sell_min,
                            max_value=max(sell_min, float(avail_as_of)),
                            value=max(sell_min, float(avail_as_of)),
                            format=sell_fmt,
                            key=f"tm_sell_qty_{key_ns}",
                        )
                    sell_pct = (sim_qty / avail_as_of) * 100.0
            else:
                st.warning(
                    f"No open position (0 shares held as of {sim_date}) for {active_ticker}. Select a date with holdings, or record a BUY first."
                )
                sim_qty = st.number_input(
                    "Shares Sold",
                    min_value=1e-8,
                    value=1.0,
                    format="%.8f",
                    key=f"tm_sell_qty_empty_{key_ns}",
                )
                sell_pct = 100.0

            c1, c2 = st.columns(2)
            if privacy_mode:
                default_sell_gross_usd = round(max(cur_price_usd, 100.0), 2)
            else:
                default_sell_gross_usd = (
                    round(sim_qty * cur_price_usd, 2) if cur_price_usd > 0 else 100.0
                )
            ccy_lbl = "₺" if is_try_input else "$"
            default_sell_disp = round(
                max(default_sell_gross_usd, 0.01) * (fx_used if is_try_input else 1.0),
                2,
            )
            sim_gross_inp = c1.number_input(
                f"Gross Proceeds ({ccy_lbl})",
                min_value=0.0,
                value=max(default_sell_disp, 0.0),
                step=10.0,
                format="%.4f" if not is_try_input else "%.2f",
                key=f"tm_sell_gross_{key_ns}_{active_ticker}_{entry_ccy_choice}",
            )
            sim_fee_inp = c2.number_input(
                f"Commission / Tax ({ccy_lbl})",
                min_value=0.0,
                value=round(default_fee_usd * (fx_used if is_try_input else 1.0), 2),
                step=0.50,
                format="%.4f" if not is_try_input else "%.2f",
                key=f"tm_sell_fee_{key_ns}_{active_ticker}_{entry_ccy_choice}",
            )
            cash_gross_inp = float(sim_gross_inp)
            cash_fee_inp = float(sim_fee_inp)
            sim_gross_proc = _convert_input_to_usd(sim_gross_inp, fx_used, is_try_input)
            sim_fee = _convert_input_to_usd(sim_fee_inp, fx_used, is_try_input)

            tx_payload = {
                "Date": str(sim_date),
                "Action": "SELL",
                "Quantity": round(float(sim_qty), 8),
                "Gross_Proceeds": max(sim_gross_proc, 0.0),
                "Fee": max(sim_fee, 0.0),
                "Note": sim_note.strip() or "Sell Order",
            }
            if is_try_input:
                tx_payload["TRY_Amount"] = -round(float(sim_gross_inp), 2)
                if sim_fee_inp > 0:
                    tx_payload["Fee_TRY"] = round(float(sim_fee_inp), 2)
            if sim_fee > 0 and active_ticker in US_STOCK_TICKERS:
                tx_payload["Fee_Type"] = "US Brokerage Commission"

            sim_rows = run_accounting_engine(
                {active_ticker: existing_raw + [dict(tx_payload, __sim__=True)]},
                method=cost_method,
            )[active_ticker]
            sim_row = next(
                (r for r in reversed(sim_rows) if r.get("__sim__")), sim_rows[-1]
            )
            oversell_row = next(
                (r for r in sim_rows if r.get("Oversell_Warning")), None
            )
            net_proc = float(sim_row.get("Net_Proceeds", sim_gross_proc - sim_fee))
            cost_removed = abs(float(sim_row["Total_Cost"]))
            realized_pnl = float(sim_row["Realized_Profit"])
            rem_qty = float(sim_row["Running_Qty"])
            rem_cost = (
                rem_qty * float(sim_row["Running_Avg_Cost"]) if rem_qty > 0 else 0.0
            )
            eff_sell_pct = float(sim_row.get("Sell_Ratio_Pct", sell_pct))

            if oversell_row is not None:
                st.error(
                    oversell_row.get(
                        "Validation_Error",
                        f"SELL quantity exceeds available holdings for {active_ticker}.",
                    )
                )
            elif privacy_mode:
                st.info(
                    f"**Sell Simulation Summary ({active_ticker} • AUTO-{cost_method} • {eff_sell_pct:.1f}% Sell):**\n"
                    f"- **Net Proceeds:** `{PRIVACY_MASK}`\n"
                    f"- **Removed Cost / Realized P/L:** `{PRIVACY_MASK}`\n"
                    f"- **Remaining Position:** `{PRIVACY_MASK}`"
                )
            else:
                st.info(
                    f"**Sell Simulation Summary ({active_ticker} • AUTO-{cost_method} • {eff_sell_pct:.1f}% Sell):**\n"
                    f"- **Shares Sold:** `{fmt_qty(sim_qty)}` | **Net Proceeds:** `${net_proc:,.2f}`\n"
                    f"- **Removed Cost ({cost_method}):** `-${cost_removed:,.2f}`\n"
                    f"- **Realized Net P/L:** **`{fmt_currency(realized_pnl, '$')}`**\n"
                    f"- **Remaining:** `{fmt_qty(rem_qty)} shares` (`${rem_cost:,.2f}` active cost)"
                )

        elif "DRIP" in sim_action:
            c1, c2, c3 = st.columns(3)
            sim_qty = c1.number_input(
                "Reinvested Shares Added",
                min_value=1e-8,
                value=0.015000,
                format="%.8f",
                key=f"tm_drip_qty_{key_ns}",
            )
            ccy_lbl = "₺" if is_try_input else "$"
            sim_div_inp = c2.number_input(
                f"Dividend Reinvested ({ccy_lbl})",
                min_value=0.0,
                value=round(2.50 * (fx_used if is_try_input else 1.0), 2),
                step=0.50,
                format="%.4f" if not is_try_input else "%.2f",
                key=f"tm_drip_div_{key_ns}_{entry_ccy_choice}",
            )
            sim_fee_inp = c3.number_input(
                f"Commission / Tax ({ccy_lbl})",
                min_value=0.0,
                value=0.0,
                step=0.10,
                format="%.4f" if not is_try_input else "%.2f",
                key=f"tm_drip_fee_{key_ns}_{entry_ccy_choice}",
            )
            sim_div_usd = _convert_input_to_usd(sim_div_inp, fx_used, is_try_input)
            sim_fee_usd = _convert_input_to_usd(sim_fee_inp, fx_used, is_try_input)

            has_any_fee = sim_fee_usd > 0 or (is_try_input and sim_fee_inp > 0)
            tx_payload = {
                "Date": str(sim_date),
                "Action": "DRIP",
                "Quantity": round(float(sim_qty), 8),
                "Dividend": max(sim_div_usd, 0.0),
                "Fee": max(sim_fee_usd, 0.0),
                "Note": sim_note.strip()
                or (
                    "Dividend Reinvestment (DRIP)"
                    if has_any_fee
                    else "Dividend Reinvestment (DRIP - $0 Comm.)"
                ),
            }
            if is_try_input:
                tx_payload["TRY_Amount"] = round(float(sim_div_inp), 2)
                if sim_fee_inp > 0:
                    tx_payload["Fee_TRY"] = round(float(sim_fee_inp), 2)
            if has_any_fee:
                tx_payload["Fee_Type"] = (
                    "US Brokerage Commission"
                    if active_ticker in US_STOCK_TICKERS
                    else "Commission / Tax"
                )

            sim_rows = run_accounting_engine(
                {active_ticker: existing_raw + [dict(tx_payload, __sim__=True)]},
                method=cost_method,
            )[active_ticker]
            sim_idx = next(
                (i for i in range(len(sim_rows) - 1, -1, -1) if sim_rows[i].get("__sim__")),
                len(sim_rows) - 1,
            )
            sim_row = sim_rows[sim_idx]
            prev_qty_sim = (
                float(sim_rows[sim_idx - 1]["Running_Qty"]) if sim_idx > 0 else 0.0
            )
            prev_avg_sim = (
                float(sim_rows[sim_idx - 1]["Running_Avg_Cost"]) if sim_idx > 0 else 0.0
            )
            new_qty = float(sim_row["Running_Qty"])
            new_avg = float(sim_row["Running_Avg_Cost"])
            if is_try_input and sim_fee_inp > 0:
                fee_lbl = f"₺{sim_fee_inp:,.2f} Fee/Tax"
            elif sim_fee_usd > 0:
                fee_lbl = f"${sim_fee_usd:,.2f} Fee/Tax"
            else:
                fee_lbl = "$0 Fee"

            if privacy_mode:
                st.info(
                    f"**DRIP Simulation Summary ({active_ticker} • {fee_lbl}):**\n"
                    f"- **Shares Added:** `+{fmt_qty(sim_qty)}`\n"
                    f"- **Total Shares / New Avg. Cost:** `{PRIVACY_MASK}`"
                )
            else:
                st.info(
                    f"**DRIP Simulation Summary ({active_ticker} • {fee_lbl}):**\n"
                    f"- **Total Shares:** `{fmt_qty(prev_qty_sim)}` -> `{fmt_qty(new_qty)}`\n"
                    f"- **Previous Avg. Cost:** `${prev_avg_sim:,.2f}` -> **Post-DRIP Avg. Cost:** **`${new_avg:,.2f}`**"
                )

        elif is_split_action:
            sp_c1, sp_c2 = st.columns([1.0, 1.4])
            split_ratio = float(
                sp_c1.number_input(
                    "Split / Bedelsiz Ratio (Multiplier)",
                    min_value=0.0001,
                    value=2.0,
                    step=0.5,
                    format="%.4f",
                    key=f"tm_split_ratio_{key_ns}_{active_ticker}",
                    help="2.0 = 2:1 (+100% Bedelsiz), 1.5 = +50% Bedelsiz, 0.5 = 1:2 Reverse Split.",
                )
            )
            sp_c2.caption(
                "Examples: `2.0` = 2:1 / %100 Bedelsiz · `1.5` = %50 Bedelsiz · `0.5` = 1:2 Reverse Split"
            )
            tx_payload = {
                "Date": str(sim_date),
                "Action": "SPLIT",
                "Quantity": 0.0,
                "Ratio": round(split_ratio, 6),
                "Fee": 0.0,
                "Note": sim_note.strip()
                or f"Stock Split / Bedelsiz ({split_ratio:g}x)",
            }
            sim_rows = run_accounting_engine(
                {active_ticker: existing_raw + [dict(tx_payload, __sim__=True)]},
                method=cost_method,
            )[active_ticker]
            sim_idx = next(
                (i for i in range(len(sim_rows) - 1, -1, -1) if sim_rows[i].get("__sim__")),
                len(sim_rows) - 1,
            )
            sim_row = sim_rows[sim_idx]
            prev_qty_sim = (
                float(sim_rows[sim_idx - 1]["Running_Qty"]) if sim_idx > 0 else 0.0
            )
            prev_avg_sim = (
                float(sim_rows[sim_idx - 1]["Running_Avg_Cost"]) if sim_idx > 0 else 0.0
            )
            new_qty = float(sim_row["Running_Qty"])
            new_avg = float(sim_row["Running_Avg_Cost"])
            if privacy_mode:
                st.info(
                    f"**Split Simulation Summary ({active_ticker} • {split_ratio:g}x):**\n"
                    f"- **Previous / Post-Split Qty:** `{PRIVACY_MASK}`\n"
                    f"- **Adjusted Avg. Cost:** `{PRIVACY_MASK}` (Total cost unchanged)"
                )
            else:
                st.info(
                    f"**Split Simulation Summary ({active_ticker} • {split_ratio:g}x):**\n"
                    f"- **Shares:** `{prev_qty_sim:.4f}` -> **`{new_qty:.4f}`**\n"
                    f"- **Adjusted Avg. Cost:** `${prev_avg_sim:,.2f}` -> **`${new_avg:,.2f}`** (Total cost unchanged)"
                )

        else:
            c1, c2 = st.columns(2)
            ccy_lbl = "₺" if is_try_input else "$"
            sim_div_inp = c1.number_input(
                f"Gross Dividend / Yield ({ccy_lbl})",
                min_value=0.0,
                value=round(1.00 * (fx_used if is_try_input else 1.0), 2),
                step=0.25,
                format="%.4f" if not is_try_input else "%.2f",
                key=f"tm_div_amt_{key_ns}_{entry_ccy_choice}",
            )
            sim_fee_inp = c2.number_input(
                f"Withholding Tax if Any ({ccy_lbl})",
                min_value=0.0,
                value=0.0,
                step=0.10,
                format="%.4f" if not is_try_input else "%.2f",
                key=f"tm_div_fee_{key_ns}_{entry_ccy_choice}",
            )
            cash_gross_inp = float(sim_div_inp)
            cash_fee_inp = float(sim_fee_inp)
            sim_div_usd = _convert_input_to_usd(sim_div_inp, fx_used, is_try_input)
            sim_fee_usd = _convert_input_to_usd(sim_fee_inp, fx_used, is_try_input)
            tx_payload = {
                "Date": str(sim_date),
                "Action": "DIVIDEND",
                "Quantity": 0.0,
                "Dividend": max(sim_div_usd, 0.0),
                "Fee": max(sim_fee_usd, 0.0),
                "Note": sim_note.strip() or "Cash Dividend / Yield",
            }
            if is_try_input:
                tx_payload["TRY_Amount"] = round(float(sim_div_inp), 2)
                if sim_fee_inp > 0:
                    tx_payload["Fee_TRY"] = round(float(sim_fee_inp), 2)
            if sim_fee_usd > 0 or (is_try_input and sim_fee_inp > 0):
                tx_payload["Fee_Type"] = "Withholding Tax"

        cand_cash_entry = None
        if tx_payload["Action"] in ("BUY", "SELL", "DIVIDEND"):
            sync_cash_flag = st.checkbox(
                "Auto-update Cash Ledger (deduct BUY / credit SELL & DIVIDEND)",
                value=False,
                key=f"tm_sync_cash_{key_ns}",
            )
            if sync_cash_flag:
                cand_cash_entry = build_cash_entry_for_trade(
                    active_ticker,
                    tx_payload,
                    input_currency="TRY" if is_try_input else "USD",
                    gross_input=cash_gross_inp,
                    fee_input=cash_fee_inp,
                )
                if cand_cash_entry is not None:
                    cs_sym = "₺" if cand_cash_entry["Currency"] == "TRY" else "$"
                    cs_amt = (
                        PRIVACY_MASK
                        if privacy_mode
                        else f"{cs_sym}{cand_cash_entry['Amount']:,.2f}"
                    )
                    st.caption(
                        f"Cash Ledger sync: `{cand_cash_entry['Type']}` {cs_amt} ({cand_cash_entry['Currency']})"
                    )

        if st.button(
            "+ Add Trade Directly to Portfolio",
            type="primary",
            use_container_width=True,
            key=f"tm_add_commit_btn_{key_ns}",
        ):
            if active_ticker in ("", "NEW"):
                st.error("Please enter a valid ticker symbol before adding.")
            else:
                avail_qty = compute_available_qty(
                    store_data.get("transactions", {}).get(active_ticker, []),
                    as_of_date=str(sim_date),
                )
                errs = validate_transaction_entry(
                    active_ticker, tx_payload, available_qty=avail_qty
                )
                if not errs:
                    errs = validate_ticker_ledger_sequence(
                        active_ticker, existing_raw + [tx_payload]
                    )
                if not errs and cand_cash_entry is not None:
                    errs = validate_cash_entry(cand_cash_entry)
                if errs:
                    st.error("Validation error: " + "; ".join(errs))
                else:
                    commit_tx = dict(tx_payload)
                    new_tx_id = f"tx_{uuid.uuid4().hex[:12]}"
                    commit_tx["tx_id"] = new_tx_id
                    store_data.setdefault("transactions", {}).setdefault(
                        active_ticker, []
                    ).append(commit_tx)
                    if cand_cash_entry is not None:
                        commit_cash = dict(cand_cash_entry)
                        commit_cash["linked_tx_id"] = new_tx_id
                        store_data.setdefault("cash_ledger", []).append(commit_cash)
                    if selected_sim_ticker == "+ ADD NEW ASSET":
                        overrides = store_data.setdefault("asset_overrides", {})
                        is_existing_meta = (
                            (active_ticker in overrides)
                            or (active_ticker in ASSET_METADATA)
                            or exists_in_port
                        )
                        if not is_existing_meta:
                            overrides[active_ticker] = {
                                "name": custom_name or active_ticker,
                                "short": active_ticker.split(".")[0][:8] or active_ticker[:8],
                                "asset_class": custom_class,
                                "native_currency": custom_ccy,
                                "is_manual": bool(custom_is_manual),
                            }
                            if custom_is_manual and custom_init_nav > 0:
                                store_data.setdefault("manual_prices", {})[active_ticker] = {
                                    "price": round(custom_init_nav, 6),
                                    "currency": custom_ccy,
                                    "updated_at": str(sim_date),
                                }
                        elif custom_is_manual and custom_init_nav > 0:
                            set_manual_price_override(
                                store_data,
                                active_ticker,
                                custom_init_nav,
                                price_currency=custom_ccy,
                                mark_manual=False,
                                updated_at=str(sim_date),
                            )
                    ok, msg = persist_workspace_store(
                        store_data,
                        workspace_mode,
                        commit_message=f"Add {commit_tx['Action']} {active_ticker} ({commit_tx['Date']})",
                    )
                    _bump_store_rev(store_rev)
                    if ok:
                        st.toast(f"Added {commit_tx['Action']} for {active_ticker} ({msg}).")
                    else:
                        st.toast(f"Added {commit_tx['Action']} locally; sync failed ({msg}).")
                    st.rerun()

    with sim_col2:
        st.markdown("##### 2. Active Workspace Status & JSON Preview")
        sess_count = sum(len(v) for v in store_data.get("transactions", {}).values())
        n_inst = len(store_data.get("transactions", {}))

        if str(workspace_mode).upper() == "PERSONAL":
            st.success(
                f"Personal Vault: **{sess_count} transactions** across **{n_inst} instruments**."
            )
            if st.button(
                "Reload Personal Vault from Storage",
                use_container_width=True,
                key=f"tm_reload_personal_{key_ns}",
            ):
                reloaded, src_lbl = load_personal_workspace_store()
                st.session_state["personal_store"] = reloaded
                st.session_state["portfolio_store"] = reloaded
                st.session_state["personal_source"] = src_lbl
                _bump_store_rev(store_rev)
                st.session_state["market_cache_nonce"] = (
                    int(st.session_state.get("market_cache_nonce", 0)) + 1
                )
                st.rerun()
        else:
            st.info(
                f"Demo Showcase: **{sess_count} transactions** across **{n_inst} instruments** (changes stay in your browser session)."
            )
            if st.button(
                "Reset Demo Data to Default",
                use_container_width=True,
                key=f"tm_reset_demo_{key_ns}",
            ):
                fresh_demo = build_demo_portfolio_store()
                st.session_state["demo_store"] = fresh_demo
                st.session_state["portfolio_store"] = fresh_demo
                _bump_store_rev(store_rev)
                st.rerun()

        preview_payload = dict(tx_payload)
        if mask_preview_qty:
            preview_payload["Quantity"] = PRIVACY_MASK

        target_lbl = (
            "Personal Vault"
            if str(workspace_mode).upper() == "PERSONAL"
            else "Session Demo Store"
        )
        st.code(
            f"// Target: {target_lbl} -> transactions['{active_ticker}']\n"
            + json.dumps(preview_payload, indent=2, ensure_ascii=False),
            language="json",
        )

        st.markdown("---")
        st.markdown("##### How It Works")
        st.markdown(
            "1. **Pre-Trade Impact:** Test a buy, sell, DRIP, dividend, or stock split / bedelsiz (SPLIT) on the left to inspect its impact on cost basis and realized P/L.\n"
            "2. **Optional Cash Sync:** Enable **Auto-update Cash Ledger** when adding BUY, SELL, or cash DIVIDEND entries to automatically deduct/credit cash.\n"
            "3. **TEFAS & Overrides:** 3-letter TEFAS funds automatically pull live NAV via TEFAS JSON API unless you set a manual override under **Manual / TEFAS Prices**."
        )


def _render_edit_delete_trade_view(
    store_data: dict,
    privacy_mode: bool,
    workspace_mode: str,
    store_rev: int,
    names_map: dict,
    usd_try_rate: float = DEFAULT_USD_TRY_FALLBACK,
) -> None:
    key_ns = f"{workspace_mode}_{store_rev}"
    tx_map = store_data.get("transactions", {})
    tickers_with_txs = [t for t, lst in tx_map.items() if lst]

    if not tickers_with_txs:
        st.info("No transactions recorded in the active workspace yet.")
        return

    st.markdown("##### Edit or Delete Historical Transaction")
    st.caption(
        "Edits and deletions automatically verify chronological share balances so later SELL orders cannot oversell."
    )

    c_pick1, c_pick2 = st.columns([1.0, 1.4])
    ed_ticker = c_pick1.selectbox(
        "Instrument",
        options=tickers_with_txs,
        format_func=lambda x: names_map.get(x, x),
        key=f"tm_ed_tkr_{key_ns}",
    )
    raw_list = tx_map.get(ed_ticker, [])
    newest_first_indices = sorted(
        range(len(raw_list)),
        key=lambda idx: (str(raw_list[idx].get("Date", "")), idx),
        reverse=True,
    )

    def _fmt_tx_entry(idx: int) -> str:
        t = raw_list[idx]
        act = str(t.get("Action", "BUY")).upper()
        dt = t.get("Date", "")
        if privacy_mode:
            return f"#{idx + 1} · {dt} · {act} · ({PRIVACY_MASK})"
        note = str(t.get("Note", ""))[:28]
        if act == "SPLIT":
            ratio_v = float(t.get("Ratio", 1.0) or 1.0)
            return f"#{idx + 1} · {dt} · SPLIT ({ratio_v:g}x) · {note}"
        qty = float(t.get("Quantity", 0.0))
        return f"#{idx + 1} · {dt} · {act} · Qty {fmt_qty(qty)} · {note}"

    sel_idx = c_pick2.selectbox(
        "Transaction Entry",
        options=newest_first_indices,
        format_func=_fmt_tx_entry,
        key=f"tm_ed_idx_{key_ns}_{ed_ticker}",
    )
    cur_tx = raw_list[sel_idx]
    entry_ns = f"{key_ns}_{ed_ticker}_{sel_idx}"
    if "Seq" in cur_tx and cur_tx["Seq"] is not None:
        st.caption(f"Same-day sequence order preserved (`Seq={cur_tx['Seq']}`).")

    action_opts = ["BUY", "SELL", "DRIP", "DIVIDEND", "SPLIT"]
    cur_action = str(cur_tx.get("Action", "BUY")).upper()
    ed_action = st.selectbox(
        "Transaction Action",
        options=action_opts,
        index=action_opts.index(cur_action) if cur_action in action_opts else 0,
        key=f"tm_ed_action_{entry_ns}",
    )
    form_ns = f"{entry_ns}_{ed_action}"
    safe_spot_fx = (
        float(usd_try_rate)
        if usd_try_rate and float(usd_try_rate) > 0
        else DEFAULT_USD_TRY_FALLBACK
    )

    with st.form(f"tm_ed_form_{form_ns}"):
        r1, r2, r3 = st.columns(3)
        ed_date = r1.date_input(
            "Date",
            value=_parse_date_safe(cur_tx.get("Date", "")),
            key=f"tm_ed_date_{form_ns}",
        )
        ed_fee = r2.number_input(
            "Fee / Tax ($)",
            min_value=0.0,
            value=_resolve_edit_numeric_default(cur_tx, "Fee", 0.0),
            step=0.1,
            format="%.4f",
            key=f"tm_ed_fee_{form_ns}",
        )
        raw_try_val = cur_tx.get("TRY_Amount")
        ed_try_amt = r3.number_input(
            "Original TRY Amount (0 = None)",
            min_value=0.0,
            value=abs(float(raw_try_val)) if raw_try_val is not None else 0.0,
            step=50.0,
            format="%.2f",
            key=f"tm_ed_try_{form_ns}",
        )

        r4, r5 = st.columns(2)
        if ed_action in ("DIVIDEND", "SPLIT"):
            ed_qty = 0.0
            r4.number_input(
                "Quantity (Fixed 0)",
                min_value=0.0,
                max_value=0.0,
                value=0.0,
                disabled=True,
                key=f"tm_ed_qty_zero_{form_ns}",
            )
        else:
            raw_ed_qty = abs(float(cur_tx.get("Quantity", 1.0) or 1.0))
            ed_min_q = 1e-8
            ed_fmt_q = "%.8f"
            ed_qty = r4.number_input(
                "Quantity / Units",
                min_value=ed_min_q,
                value=max(ed_min_q, raw_ed_qty),
                step=0.1,
                format=ed_fmt_q,
                key=f"tm_ed_qty_{form_ns}",
            )

        ed_ratio = 1.0
        if ed_action == "BUY":
            if cur_tx.get("Gross_Amount") is not None:
                def_gross = float(cur_tx["Gross_Amount"])
            elif cur_tx.get("Total_Cost") is not None:
                def_gross = float(cur_tx["Total_Cost"]) - float(
                    cur_tx.get("Fee", 0.0) or 0.0
                )
            else:
                def_gross = 10.0
            ed_gross = r5.number_input(
                "Gross Amount ($)",
                min_value=0.0001,
                value=max(0.0001, def_gross),
                step=10.0,
                format="%.4f",
                key=f"tm_ed_gross_{form_ns}",
            )
            ed_div = 0.0
        elif ed_action == "SELL":
            if cur_tx.get("Gross_Proceeds") is not None:
                def_proc = float(cur_tx["Gross_Proceeds"])
            elif cur_tx.get("Net_Proceeds") is not None:
                def_proc = float(cur_tx["Net_Proceeds"]) + float(
                    cur_tx.get("Fee", 0.0) or 0.0
                )
            else:
                def_proc = 0.0
            ed_gross = r5.number_input(
                "Gross Proceeds ($)",
                min_value=0.0,
                value=max(0.0, def_proc),
                step=10.0,
                format="%.4f",
                key=f"tm_ed_proc_{form_ns}",
            )
            ed_div = 0.0
        elif ed_action == "SPLIT":
            ed_gross = 0.0
            ed_div = 0.0
            ed_ratio = r5.number_input(
                "Split / Bedelsiz Ratio (Multiplier)",
                min_value=0.0001,
                value=max(0.0001, float(cur_tx.get("Ratio", 2.0) or 2.0)),
                step=0.5,
                format="%.4f",
                key=f"tm_ed_ratio_{form_ns}",
            )
        else:
            ed_gross = 0.0
            ed_div = r5.number_input(
                "Dividend ($)",
                min_value=0.0,
                value=_resolve_edit_numeric_default(cur_tx, "Dividend", 0.0),
                step=0.5,
                format="%.4f",
                key=f"tm_ed_div_{form_ns}",
            )

        raw_fee_try_val = cur_tx.get("Fee_TRY")
        r7, r8, r9 = st.columns([0.9, 1.0, 1.4])
        ed_fee_try = r7.number_input(
            "Original TRY Fee / Tax (0 = None)",
            min_value=0.0,
            value=abs(float(raw_fee_try_val)) if raw_fee_try_val is not None else 0.0,
            step=5.0,
            format="%.2f",
            key=f"tm_ed_feetry_{form_ns}",
        )
        ed_fee_type = r8.text_input(
            "Fee Category (Optional)",
            value=str(cur_tx.get("Fee_Type", "") or ""),
            key=f"tm_ed_feetype_{form_ns}",
        ).strip()
        ed_note = r9.text_input(
            "Note",
            value=str(cur_tx.get("Note", "") or ""),
            key=f"tm_ed_note_{form_ns}",
        ).strip()

        ed_fx_rate = safe_spot_fx
        ed_sync_try = False
        if ed_action != "SPLIT":
            base_usd_ref = ed_gross if ed_action in ("BUY", "SELL") else ed_div
            implied_fx = (
                abs(float(raw_try_val)) / float(base_usd_ref)
                if (raw_try_val is not None and abs(float(raw_try_val)) > 0 and float(base_usd_ref) > 0)
                else safe_spot_fx
            )
            fx_col, sync_col = st.columns([1.0, 1.4])
            ed_fx_rate = float(
                fx_col.number_input(
                    "Edit FX Rate (USD/TRY)",
                    min_value=0.0001,
                    value=round(max(0.0001, implied_fx), 4),
                    step=0.1,
                    format="%.4f",
                    key=f"tm_ed_fx_{form_ns}",
                )
            )
            ed_sync_try = bool(
                sync_col.checkbox(
                    "Recalculate USD amount & fee from TRY using FX Rate",
                    value=False,
                    key=f"tm_ed_sync_try_{form_ns}",
                )
            )

        if st.form_submit_button("Save Transaction Edit", type="primary", use_container_width=True):
            resolved_fee = (
                0.0
                if ed_action == "SPLIT"
                else (
                    (
                        _resolve_edit_usd_from_try(ed_fee_try, ed_fx_rate, 0.0, True)
                        if float(ed_fee_try or 0.0) > 0
                        else 0.0
                    )
                    if ed_sync_try
                    else round(float(ed_fee), 4)
                )
            )
            updated_tx = {
                "Date": ed_date.strftime("%Y-%m-%d"),
                "Action": ed_action,
                "Quantity": 0.0 if ed_action == "SPLIT" else round(float(ed_qty), 8),
                "Fee": resolved_fee,
                "Note": ed_note or f"{ed_action.title()} Order",
            }
            if ed_action == "BUY":
                updated_tx["Gross_Amount"] = _resolve_edit_usd_from_try(
                    ed_try_amt, ed_fx_rate, ed_gross, ed_sync_try
                )
            elif ed_action == "SELL":
                updated_tx["Gross_Proceeds"] = _resolve_edit_usd_from_try(
                    ed_try_amt, ed_fx_rate, ed_gross, ed_sync_try
                )
            elif ed_action == "SPLIT":
                updated_tx["Ratio"] = round(float(ed_ratio), 6)
                updated_tx["Note"] = ed_note or f"Stock Split / Bedelsiz ({float(ed_ratio):g}x)"
            else:
                updated_tx["Dividend"] = _resolve_edit_usd_from_try(
                    ed_try_amt, ed_fx_rate, ed_div, ed_sync_try
                )

            if ed_fee_type and ed_action != "SPLIT":
                updated_tx["Fee_Type"] = ed_fee_type
            if ed_try_amt > 0 and ed_action != "SPLIT":
                updated_tx["TRY_Amount"] = (
                    -round(float(ed_try_amt), 2)
                    if ed_action == "SELL"
                    else round(float(ed_try_amt), 2)
                )
            if ed_fee_try > 0 and ed_action != "SPLIT":
                updated_tx["Fee_TRY"] = round(float(ed_fee_try), 2)
            if "Seq" in cur_tx and cur_tx["Seq"] is not None:
                updated_tx["Seq"] = cur_tx["Seq"]
            if cur_tx.get("tx_id"):
                updated_tx["tx_id"] = cur_tx["tx_id"]

            new_tx_map, errs = update_transaction_entry(
                tx_map, ed_ticker, sel_idx, updated_tx
            )
            if errs:
                for er in errs:
                    st.error(er)
            else:
                store_data["transactions"] = new_tx_map
                store_data["cash_ledger"] = sync_linked_cash_on_trade_update(
                    store_data.get("cash_ledger", []),
                    ed_ticker,
                    cur_tx,
                    updated_tx,
                )
                ok, msg = persist_workspace_store(
                    store_data,
                    workspace_mode,
                    commit_message=f"Edit {ed_action} {ed_ticker} ({updated_tx['Date']})",
                )
                _bump_store_rev(store_rev)
                st.toast(
                    f"Transaction updated ({msg})."
                    if ok
                    else f"Updated locally; sync failed ({msg})."
                )
                st.rerun()

    if st.button(
        "Delete Selected Transaction",
        use_container_width=True,
        key=f"tm_del_tx_{entry_ns}",
    ):
        new_tx_map, errs = delete_transaction_entry(tx_map, ed_ticker, sel_idx)
        if errs:
            for er in errs:
                st.error(er)
        else:
            store_data["transactions"] = new_tx_map
            store_data["cash_ledger"] = remove_linked_cash_for_trade(
                store_data.get("cash_ledger", []),
                cur_tx,
            )
            ok, msg = persist_workspace_store(
                store_data,
                workspace_mode,
                commit_message=f"Delete transaction #{sel_idx + 1} for {ed_ticker}",
            )
            _bump_store_rev(store_rev)
            st.toast(
                f"Transaction deleted ({msg})."
                if ok
                else f"Deleted locally; sync failed ({msg})."
            )
            st.rerun()


def _render_manual_prices_view(
    store_data: dict,
    workspace_mode: str,
    store_rev: int,
    meta_map: dict,
    names_map: dict,
) -> None:
    key_ns = f"{workspace_mode}_{store_rev}"
    tx_map = store_data.get("transactions", {})
    manual_prices = store_data.setdefault("manual_prices", {})
    overrides = store_data.setdefault("asset_overrides", {})

    st.markdown("##### Manual / TEFAS NAV Pricing & Asset Overrides")
    st.caption(
        "3-letter TEFAS funds automatically pull official daily & historical NAVs from TEFAS JSON API. Any manual price entered here acts as an explicit override until removed."
    )

    tefas_candidates = [
        t
        for t in dict.fromkeys(list(tx_map.keys()) + list(manual_prices.keys()))
        if is_tefas_ticker(t, meta_map.get(t) or resolve_ticker_meta(t, overrides))
    ]
    if tefas_candidates:
        t_status_rows = [
            {
                "Fund": t,
                "Asset": names_map.get(t, t),
                "Pricing Source": "Manual Override" if t in manual_prices else "Auto TEFAS NAV",
            }
            for t in tefas_candidates
        ]
        st.dataframe(pd.DataFrame(t_status_rows), use_container_width=True, hide_index=True)

    if manual_prices:
        m_rows = []
        for tkr, info in manual_prices.items():
            m_val = float(info.get("price", info.get("Price", 0.0)) or 0.0)
            m_ccy = str(
                info.get("currency", info.get("Currency"))
                or default_manual_price_currency(tkr, overrides)
            ).strip().upper()
            m_upd = str(info.get("updated_at", info.get("Updated", "-")) or "-")
            m_rows.append(
                {
                    "Ticker": tkr,
                    "Asset": names_map.get(tkr, tkr),
                    "Price": m_val,
                    "Currency": m_ccy,
                    "Updated": m_upd,
                    "Manual Only": bool(
                        resolve_ticker_meta(tkr, overrides).get("is_manual", False)
                    ),
                }
            )
        st.dataframe(pd.DataFrame(m_rows), use_container_width=True, hide_index=True)
    else:
        st.info(
            "No custom manual price overrides set. TEFAS funds use Auto TEFAS NAV automatically, and other unquoted assets fall back to Average Cost unless you enter a price below."
        )

    c_m1, c_m2 = st.columns([1.3, 1.0])
    with c_m1:
        known_candidates = [
            t
            for t in dict.fromkeys(list(tx_map.keys()) + list(manual_prices.keys()))
            if t != "USD_NEMA"
        ]
        pick_opts = known_candidates + ["+ CUSTOM SYMBOL"]
        sel_m = st.selectbox(
            "Select Ticker",
            options=pick_opts,
            format_func=lambda x: names_map.get(x, x)
            if x != "+ CUSTOM SYMBOL"
            else "+ Enter Another Ticker",
            key=f"tm_man_pick_{key_ns}",
        )
        if sel_m == "+ CUSTOM SYMBOL":
            m_ticker = (
                st.text_input("Symbol Code", value="TLY", key=f"tm_man_custom_{key_ns}")
                .upper()
                .strip()
            )
        else:
            m_ticker = sel_m

        cur_meta = resolve_ticker_meta(m_ticker, overrides) if m_ticker else {}
        existing_entry = manual_prices.get(m_ticker, {}) if m_ticker else {}
        def_price = float(
            existing_entry.get("price", existing_entry.get("Price", 0.0)) or 1.0
        )
        def_ccy_fallback = default_manual_price_currency(m_ticker, overrides)
        def_ccy = str(
            existing_entry.get("currency", existing_entry.get("Currency"))
            or def_ccy_fallback
        ).strip().upper()
        def_manual_only = bool(cur_meta.get("is_manual", False))

        with st.form(f"tm_man_form_{key_ns}_{m_ticker}"):
            p1, p2 = st.columns(2)
            new_nav = p1.number_input(
                "Current Price / Fund NAV",
                min_value=0.0001,
                value=max(0.0001, def_price),
                step=1.0,
                format="%.4f",
                key=f"tm_man_val_{key_ns}_{m_ticker}",
            )
            ccy_list = ["USD", "TRY"]
            new_ccy = p2.selectbox(
                "Price Currency",
                options=ccy_list,
                index=ccy_list.index(def_ccy) if def_ccy in ccy_list else (1 if def_ccy_fallback == "TRY" else 0),
                key=f"tm_man_ccy_{key_ns}_{m_ticker}",
            )
            mark_manual = st.checkbox(
                "Mark as Manual / TEFAS Asset (Skip Yahoo Finance fetch)",
                value=def_manual_only,
                key=f"tm_man_flag_{key_ns}_{m_ticker}",
            )
            if st.form_submit_button("Save Manual Price", type="primary", use_container_width=True):
                if not m_ticker:
                    st.error("Enter a valid symbol code.")
                else:
                    set_manual_price_override(
                        store_data,
                        m_ticker,
                        float(new_nav),
                        price_currency=new_ccy,
                        mark_manual=bool(mark_manual),
                        updated_at=datetime.now(TZ_TR).strftime("%Y-%m-%d"),
                    )
                    ok, msg = persist_workspace_store(
                        store_data,
                        workspace_mode,
                        commit_message=f"Update manual price {m_ticker}",
                    )
                    _bump_store_rev(store_rev)
                    st.toast(
                        f"Saved manual price for {m_ticker} ({msg})."
                        if ok
                        else f"Saved locally; sync failed ({msg})."
                    )
                    st.rerun()

    with c_m2:
        st.markdown("##### Remove Manual Override")
        if manual_prices:
            rem_m = st.selectbox(
                "Select Manual Price to Remove",
                options=list(manual_prices.keys()),
                format_func=lambda x: (
                    f"{x} ("
                    f"{manual_prices[x].get('price', manual_prices[x].get('Price', 0.0))} "
                    f"{manual_prices[x].get('currency', manual_prices[x].get('Currency')) or default_manual_price_currency(x, overrides)})"
                ),
                key=f"tm_man_rem_{key_ns}",
            )
            if st.button(
                "Remove Selected Manual Price",
                use_container_width=True,
                key=f"tm_man_del_btn_{key_ns}",
            ):
                remove_manual_price_override(store_data, rem_m)
                ok, msg = persist_workspace_store(
                    store_data,
                    workspace_mode,
                    commit_message=f"Remove manual price {rem_m}",
                )
                _bump_store_rev(store_rev)
                st.toast(
                    f"Removed manual price for {rem_m} ({msg})."
                    if ok
                    else f"Removed locally; sync failed ({msg})."
                )
                st.rerun()
        else:
            st.caption("No saved manual prices to remove.")


def render_simulator_tab(
    portfolio_transactions: dict,
    store_data: dict,
    df: pd.DataFrame,
    fx_multiplier: float,
    cost_method: str = "WAC",
    privacy_mode: bool = False,
    workspace_mode: str = "DEMO",
    store_rev: int = 0,
    usd_try_rate: float = DEFAULT_USD_TRY_FALLBACK,
    asset_metadata: dict | None = None,
) -> None:
    """Render Tab 7: Trade Manager, Live Cost Simulator, Historical CRUD & Manual/TEFAS Pricing."""
    st.markdown("#### Trade Manager, Ledger Editor & Cost Simulator")
    st.caption(
        "Simulate & commit BUY / SELL / DRIP / DIVIDEND / SPLIT entries in USD or TRY, edit/delete history safely, or manage TEFAS/manual pricing."
    )

    meta_map = asset_metadata or {}
    names_map = {**ASSET_NAMES, **{k: v.get("name", k) for k, v in meta_map.items()}}

    view_mode = st.radio(
        "Trade Manager Mode",
        options=[
            "Add / Simulate Trade",
            "Edit / Delete Trade",
            "Manual / TEFAS Prices",
        ],
        horizontal=True,
        key=f"tm_view_mode_{workspace_mode}",
    )

    if view_mode == "Edit / Delete Trade":
        _render_edit_delete_trade_view(
            store_data=store_data,
            privacy_mode=privacy_mode,
            workspace_mode=workspace_mode,
            store_rev=store_rev,
            names_map=names_map,
            usd_try_rate=usd_try_rate,
        )
    elif view_mode == "Manual / TEFAS Prices":
        _render_manual_prices_view(
            store_data=store_data,
            workspace_mode=workspace_mode,
            store_rev=store_rev,
            meta_map=meta_map,
            names_map=names_map,
        )
    else:
        _render_add_trade_view(
            portfolio_transactions=portfolio_transactions,
            store_data=store_data,
            df=df,
            fx_multiplier=fx_multiplier,
            cost_method=cost_method,
            privacy_mode=privacy_mode,
            workspace_mode=workspace_mode,
            store_rev=store_rev,
            usd_try_rate=usd_try_rate,
            meta_map=meta_map,
            names_map=names_map,
        )
