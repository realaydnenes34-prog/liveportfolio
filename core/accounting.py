from bisect import bisect_right
from collections import deque
from datetime import datetime
import math
from config.settings import DEFAULT_USD_TRY_FALLBACK, US_DEFAULT_FEE, US_STOCK_TICKERS

TX_ACTION_PRIORITY = {"SPLIT": 0, "BUY": 1, "DRIP": 2, "DIVIDEND": 3, "SELL": 4}


def tx_sort_key(tx: dict) -> tuple:
    """Return canonical chronological sort key honoring optional numeric Seq."""
    dt = datetime.strptime(tx["Date"], "%Y-%m-%d")
    seq_val = tx.get("Seq")
    if seq_val is not None and not isinstance(seq_val, bool):
        try:
            f_seq = float(seq_val)
            if math.isfinite(f_seq):
                return (dt, 0, f_seq)
        except (TypeError, ValueError):
            pass
    return (
        dt,
        1,
        float(TX_ACTION_PRIORITY.get(str(tx.get("Action", "BUY")).upper(), 5)),
    )


def sort_raw_transactions(raw_txs: list[dict] | None) -> list[dict]:
    """Return raw transactions sorted chronologically using tx_sort_key."""
    return sorted(raw_txs or [], key=tx_sort_key)


def clean_zero(val) -> float:
    return 0.0 if abs(float(val)) < 1e-4 else float(val)


def sell_qty_tolerance(available_qty: float) -> float:
    """Return strict relative SELL quantity tolerance (0.0 when holdings <= 1e-9)."""
    if not math.isfinite(available_qty) or available_qty <= 1e-9:
        return 0.0
    return min(1e-6, max(1e-9, available_qty * 1e-6))


def run_accounting_engine(raw_tx_dict: dict, method: str = "WAC") -> dict:
    """Automatic ledger and realized P&L engine supporting Weighted Average Cost (WAC) and FIFO."""
    cost_method = str(method or "WAC").strip().upper()
    if cost_method not in ("WAC", "FIFO"):
        cost_method = "WAC"

    processed_dict = {}

    for ticker, raw_list in raw_tx_dict.items():
        sorted_txs = sort_raw_transactions(raw_list)

        running_qty = 0.0
        running_cost = 0.0
        lots: deque[dict] = deque()
        processed_list = []

        for tx in sorted_txs:
            action = str(tx.get("Action", "BUY")).upper()
            date_str = tx["Date"]
            qty = abs(float(tx.get("Quantity", 0.0) or 0.0))
            try_amt = tx.get("TRY_Amount", None)
            fee_try = tx.get("Fee_TRY", None)
            fee_type = tx.get("Fee_Type", None)
            note = tx.get("Note", "")
            is_sim = bool(tx.get("__sim__", False))
            tx_id = tx.get("tx_id")

            if "Fee" in tx and tx["Fee"] is not None:
                fee = float(tx["Fee"])
            else:
                if ticker in US_STOCK_TICKERS and action in ("BUY", "SELL"):
                    fee = US_DEFAULT_FEE
                else:
                    fee = 0.0

            fee_try_num: float | None = None
            if fee_try is not None and not isinstance(fee_try, bool):
                try:
                    ft_cand = float(fee_try)
                    if math.isfinite(ft_cand):
                        fee_try_num = ft_cand
                except (TypeError, ValueError):
                    fee_try_num = None

            if (fee > 0 or (fee_try_num is not None and fee_try_num > 0)) and not fee_type:
                fee_type = (
                    "US Brokerage Commission"
                    if ticker in US_STOCK_TICKERS
                    else "Commission / Tax"
                )

            if action == "BUY":
                gross_amt = float(tx.get("Gross_Amount", tx.get("Total_Cost", 0.0) - fee))
                total_cost_added = round(gross_amt + fee, 4)

                running_qty += qty
                running_cost += total_cost_added
                if cost_method == "FIFO":
                    lots.append({"qty": qty, "cost": total_cost_added})
                avg_cost_now = running_cost / running_qty if running_qty > 0 else 0.0

                entry = {
                    "Date": date_str,
                    "Action": "BUY",
                    "Quantity": qty,
                    "Total_Cost": total_cost_added,
                    "Realized_Profit": 0.0,
                    "Dividend": 0.0,
                    "Fee": fee,
                    "Fee_TRY": fee_try,
                    "Fee_Type": fee_type,
                    "Sell_Ratio_Pct": 0.0,
                    "Running_Qty": running_qty,
                    "Running_Cost": round(running_cost, 4),
                    "Running_Avg_Cost": avg_cost_now,
                    "TRY_Amount": try_amt,
                    "Note": note,
                    "Cost_Method": cost_method,
                }
                if is_sim:
                    entry["__sim__"] = True
                if tx_id:
                    entry["tx_id"] = tx_id
                processed_list.append(entry)

            elif action == "DRIP":
                gross_div = float(tx.get("Dividend", 0.0) or 0.0)
                net_div = round(max(0.0, gross_div - fee), 4)
                total_cost_added = net_div

                running_qty += qty
                running_cost += total_cost_added
                if cost_method == "FIFO":
                    lots.append({"qty": qty, "cost": total_cost_added})
                avg_cost_now = running_cost / running_qty if running_qty > 0 else 0.0

                entry = {
                    "Date": date_str,
                    "Action": "DRIP",
                    "Quantity": qty,
                    "Total_Cost": total_cost_added,
                    "Realized_Profit": 0.0,
                    "Dividend": net_div,
                    "Fee": fee,
                    "Fee_TRY": fee_try,
                    "Fee_Type": fee_type,
                    "Sell_Ratio_Pct": 0.0,
                    "Running_Qty": running_qty,
                    "Running_Cost": round(running_cost, 4),
                    "Running_Avg_Cost": avg_cost_now,
                    "TRY_Amount": try_amt,
                    "Note": note,
                    "Cost_Method": cost_method,
                }
                if is_sim:
                    entry["__sim__"] = True
                if tx_id:
                    entry["tx_id"] = tx_id
                processed_list.append(entry)

            elif action == "SPLIT":
                try:
                    ratio = float(tx.get("Ratio", 0.0) or 0.0)
                except (TypeError, ValueError):
                    ratio = 1.0
                if not math.isfinite(ratio) or ratio <= 0:
                    ratio = 1.0

                prev_qty = running_qty
                new_qty = prev_qty * ratio
                qty_delta = new_qty - prev_qty
                running_qty = new_qty
                if cost_method == "FIFO":
                    for lot in lots:
                        lot["qty"] = float(lot["qty"]) * ratio
                avg_cost_now = running_cost / running_qty if running_qty > 0 else 0.0

                entry = {
                    "Date": date_str,
                    "Action": "SPLIT",
                    "Ratio": ratio,
                    "Quantity": qty_delta,
                    "Total_Cost": 0.0,
                    "Realized_Profit": 0.0,
                    "Dividend": 0.0,
                    "Fee": 0.0,
                    "Fee_TRY": None,
                    "Fee_Type": None,
                    "Sell_Ratio_Pct": 0.0,
                    "Running_Qty": running_qty,
                    "Running_Cost": round(running_cost, 4),
                    "Running_Avg_Cost": avg_cost_now,
                    "TRY_Amount": try_amt,
                    "Note": note or f"Stock Split / Bedelsiz ({ratio:g}x)",
                    "Cost_Method": cost_method,
                }
                if is_sim:
                    entry["__sim__"] = True
                if tx_id:
                    entry["tx_id"] = tx_id
                processed_list.append(entry)

            elif action == "SELL":
                avg_cost_before_sale = (
                    running_cost / running_qty if running_qty > 0 else 0.0
                )
                prev_running_cost = running_cost
                gross_proceeds = float(tx.get("Gross_Proceeds", 0.0) or 0.0)
                tol = sell_qty_tolerance(running_qty)
                is_oversell = (running_qty <= 1e-9) or (qty > running_qty + tol)

                if is_oversell:
                    avail_before = max(0.0, running_qty)
                    oversell_qty = round(max(0.0, qty - avail_before), 8)
                    validation_err = (
                        f"SELL quantity ({qty:.6f}) exceeds available holdings ({avail_before:.6f})."
                    )
                    net_proceeds = round(gross_proceeds - fee, 4)
                    if avail_before <= 1e-9:
                        sell_ratio = 0.0
                        cost_removed = 0.0
                        realized_pnl = 0.0
                    else:
                        valid_frac = avail_before / qty if qty > 0 else 0.0
                        sell_ratio = 1.0
                        cost_removed = round(prev_running_cost, 4)
                        valid_net_proceeds = round(
                            (gross_proceeds - fee) * valid_frac, 4
                        )
                        realized_pnl = round(valid_net_proceeds - cost_removed, 4)
                    running_qty = 0.0
                    running_cost = 0.0
                    lots.clear()
                    avg_cost_after = avg_cost_before_sale
                else:
                    sell_ratio = min(qty / running_qty, 1.0)
                    is_full_close = abs(running_qty - qty) <= tol

                    if is_full_close:
                        lots.clear()
                        cost_removed = round(prev_running_cost, 4)
                        new_running_cost = 0.0
                    elif cost_method == "FIFO":
                        rem_to_sell = qty
                        while rem_to_sell > 1e-9 and lots:
                            head = lots[0]
                            if head["qty"] <= rem_to_sell + 1e-9:
                                rem_to_sell -= head["qty"]
                                lots.popleft()
                            else:
                                frac = rem_to_sell / head["qty"]
                                part_cost = head["cost"] * frac
                                head["qty"] -= rem_to_sell
                                head["cost"] -= part_cost
                                rem_to_sell = 0.0
                        new_running_cost = round(sum(lot["cost"] for lot in lots), 4)
                        cost_removed = round(prev_running_cost - new_running_cost, 4)
                    else:
                        cost_removed = round(prev_running_cost * sell_ratio, 4)
                        new_running_cost = round(prev_running_cost - cost_removed, 4)
                        if abs(new_running_cost) < 1e-9:
                            new_running_cost = 0.0

                    net_proceeds = round(gross_proceeds - fee, 4)
                    realized_pnl = round(net_proceeds - cost_removed, 4)

                    running_qty -= qty
                    running_cost = new_running_cost

                    if is_full_close or running_qty <= 1e-9:
                        running_qty = 0.0
                        running_cost = 0.0
                        lots.clear()

                    avg_cost_after = (
                        running_cost / running_qty
                        if running_qty > 0
                        else avg_cost_before_sale
                    )

                entry = {
                    "Date": date_str,
                    "Action": "SELL",
                    "Quantity": -qty,
                    "Total_Cost": -cost_removed,
                    "Realized_Profit": realized_pnl,
                    "Dividend": 0.0,
                    "Fee": fee,
                    "Fee_TRY": fee_try,
                    "Fee_Type": fee_type,
                    "Gross_Proceeds": gross_proceeds,
                    "Net_Proceeds": net_proceeds,
                    "Sell_Ratio_Pct": sell_ratio * 100.0,
                    "Running_Qty": running_qty,
                    "Running_Cost": round(running_cost, 4),
                    "Running_Avg_Cost": avg_cost_after,
                    "TRY_Amount": -abs(try_amt) if try_amt is not None else None,
                    "Note": note,
                    "Cost_Method": cost_method,
                }
                if is_oversell:
                    entry["Oversell_Warning"] = True
                    entry["Oversell_Qty"] = oversell_qty
                    entry["Validation_Error"] = validation_err
                if is_sim:
                    entry["__sim__"] = True
                if tx_id:
                    entry["tx_id"] = tx_id
                processed_list.append(entry)

            elif action == "DIVIDEND":
                div_amt = round(float(tx.get("Dividend", 0.0)) - fee, 4)
                avg_cost_now = running_cost / running_qty if running_qty > 0 else 0.0
                entry = {
                    "Date": date_str,
                    "Action": "DIVIDEND",
                    "Quantity": 0.0,
                    "Total_Cost": 0.0,
                    "Realized_Profit": 0.0,
                    "Dividend": div_amt,
                    "Fee": fee,
                    "Fee_TRY": fee_try,
                    "Fee_Type": fee_type,
                    "Sell_Ratio_Pct": 0.0,
                    "Running_Qty": running_qty,
                    "Running_Cost": round(running_cost, 4),
                    "Running_Avg_Cost": avg_cost_now,
                    "TRY_Amount": try_amt,
                    "Note": note,
                    "Cost_Method": cost_method,
                }
                if is_sim:
                    entry["__sim__"] = True
                if tx_id:
                    entry["tx_id"] = tx_id
                processed_list.append(entry)

        processed_dict[ticker] = processed_list

    return processed_dict


def compute_available_qty(
    raw_txs: list[dict] | None, as_of_date: str | None = None
) -> float:
    """Return available holding quantity from raw transactions up to as_of_date inclusive."""
    if not raw_txs:
        return 0.0

    filtered = list(raw_txs)
    if as_of_date is not None:
        cutoff = str(as_of_date).strip()
        filtered = [
            tx for tx in filtered if str(tx.get("Date", "")).strip() <= cutoff
        ]
    if not filtered:
        return 0.0

    processed = run_accounting_engine({"_T": filtered}, method="WAC").get("_T", [])
    if not processed:
        return 0.0
    return float(processed[-1].get("Running_Qty", 0.0))


def _lookup_fx_asof(
    date_str: str,
    sorted_fx_dates: list[str],
    fx_rates: dict[str, float],
    fallback_fx: float,
) -> float:
    if not sorted_fx_dates:
        return fallback_fx
    pos = bisect_right(sorted_fx_dates, date_str) - 1
    if pos < 0:
        pos = 0
    rate = fx_rates.get(sorted_fx_dates[pos])
    if rate is not None and math.isfinite(rate) and rate > 0:
        return float(rate)
    return fallback_fx


def run_try_accounting_engine(
    tx_dict: dict,
    method: str = "WAC",
    fx_rates: dict[str, float] | None = None,
    fallback_fx: float = DEFAULT_USD_TRY_FALLBACK,
) -> dict:
    """Run accounting in historical TRY using recorded TRY_Amount/Fee_TRY or as-of historical USD/TRY."""
    try:
        eff_fallback = float(fallback_fx)
        if not math.isfinite(eff_fallback) or eff_fallback <= 0:
            eff_fallback = DEFAULT_USD_TRY_FALLBACK
    except (TypeError, ValueError):
        eff_fallback = DEFAULT_USD_TRY_FALLBACK

    clean_fx: dict[str, float] = {}
    for k, v in (fx_rates or {}).items():
        if v is None or isinstance(v, bool):
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if math.isfinite(fv) and fv > 0:
            clean_fx[str(k).strip()[:10]] = fv
    sorted_fx_dates = sorted(clean_fx.keys())

    try_raw_dict: dict[str, list[dict]] = {}
    for ticker, raw_list in (tx_dict or {}).items():
        sorted_txs = sort_raw_transactions(raw_list)
        try_list: list[dict] = []

        for tx in sorted_txs:
            action = str(tx.get("Action", "BUY")).upper()
            date_str = str(tx["Date"])
            qty = abs(float(tx.get("Quantity", 0.0) or 0.0))
            is_processed = "Running_Qty" in tx and "Cost_Method" in tx
            fx_dt = _lookup_fx_asof(date_str, sorted_fx_dates, clean_fx, eff_fallback)

            if "Fee" in tx and tx["Fee"] is not None:
                fee_usd = float(tx["Fee"])
            elif ticker in US_STOCK_TICKERS and action in ("BUY", "SELL"):
                fee_usd = US_DEFAULT_FEE
            else:
                fee_usd = 0.0

            raw_fee_try = tx.get("Fee_TRY")
            fee_try_parsed: float | None = None
            if raw_fee_try is not None and not isinstance(raw_fee_try, bool):
                try:
                    ft_val = float(raw_fee_try)
                    if math.isfinite(ft_val):
                        fee_try_parsed = abs(ft_val)
                except (TypeError, ValueError):
                    fee_try_parsed = None

            fee_try_val = (
                fee_try_parsed if fee_try_parsed is not None else round(fee_usd * fx_dt, 4)
            )

            raw_try_amt = tx.get("TRY_Amount")
            abs_try: float | None = None
            if raw_try_amt is not None and not isinstance(raw_try_amt, bool):
                try:
                    ta_val = float(raw_try_amt)
                    if math.isfinite(ta_val):
                        abs_try = abs(ta_val)
                except (TypeError, ValueError):
                    abs_try = None

            fee_type = tx.get("Fee_Type", None)
            if not fee_type and fee_try_val > 0:
                fee_type = (
                    "US Brokerage Commission"
                    if ticker in US_STOCK_TICKERS
                    else "Commission / Tax"
                )

            try_tx: dict = {
                "Date": date_str,
                "Action": action,
                "Quantity": qty,
                "Fee": fee_try_val,
                "Fee_TRY": fee_try_val if fee_try_val > 0 else raw_fee_try,
                "Fee_Type": fee_type,
                "Note": tx.get("Note", ""),
            }
            if "Seq" in tx and tx["Seq"] is not None:
                try_tx["Seq"] = tx["Seq"]
            if tx.get("__sim__"):
                try_tx["__sim__"] = True
            if tx.get("tx_id"):
                try_tx["tx_id"] = tx["tx_id"]

            if action == "BUY":
                if abs_try is not None:
                    gross_try = abs_try
                else:
                    if is_processed:
                        gross_usd = max(0.0, float(tx.get("Total_Cost", 0.0) or 0.0) - fee_usd)
                    elif "Gross_Amount" in tx and tx["Gross_Amount"] is not None:
                        gross_usd = float(tx["Gross_Amount"])
                    else:
                        gross_usd = max(0.0, float(tx.get("Total_Cost", 0.0) or 0.0) - fee_usd)
                    gross_try = round(gross_usd * fx_dt, 4)
                try_tx["Gross_Amount"] = gross_try
                try_tx["TRY_Amount"] = gross_try
            elif action == "SELL":
                if abs_try is not None:
                    proc_try = abs_try
                else:
                    if "Gross_Proceeds" in tx and tx["Gross_Proceeds"] is not None:
                        proc_usd = float(tx["Gross_Proceeds"])
                    elif "Net_Proceeds" in tx and tx["Net_Proceeds"] is not None:
                        proc_usd = float(tx["Net_Proceeds"]) + fee_usd
                    else:
                        proc_usd = (
                            abs(float(tx.get("Total_Cost", 0.0) or 0.0))
                            + float(tx.get("Realized_Profit", 0.0) or 0.0)
                            + fee_usd
                        )
                    proc_try = round(proc_usd * fx_dt, 4)
                try_tx["Gross_Proceeds"] = proc_try
                try_tx["TRY_Amount"] = proc_try
            elif action == "DIVIDEND":
                if abs_try is not None:
                    div_try = abs_try
                else:
                    if is_processed:
                        div_usd = float(tx.get("Dividend", 0.0) or 0.0) + fee_usd
                    else:
                        div_usd = float(tx.get("Dividend", 0.0) or 0.0)
                    div_try = round(div_usd * fx_dt, 4)
                try_tx["Dividend"] = div_try
                try_tx["TRY_Amount"] = div_try
            elif action == "DRIP":
                if abs_try is not None:
                    div_try = abs_try
                else:
                    if is_processed:
                        div_usd = float(tx.get("Dividend", 0.0) or 0.0) + fee_usd
                    else:
                        div_usd = float(tx.get("Dividend", 0.0) or 0.0)
                    div_try = round(div_usd * fx_dt, 4)
                try_tx["Dividend"] = div_try
                try_tx["TRY_Amount"] = div_try
            elif action == "SPLIT":
                try_tx["Ratio"] = tx.get("Ratio", 1.0)
                try_tx["Fee"] = 0.0

            try_list.append(try_tx)

        try_raw_dict[ticker] = try_list

    return run_accounting_engine(try_raw_dict, method=method)
