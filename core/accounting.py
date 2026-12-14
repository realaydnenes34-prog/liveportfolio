from collections import deque
from datetime import datetime
import math
from config.settings import US_DEFAULT_FEE, US_STOCK_TICKERS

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
            action = tx.get("Action", "BUY").upper()
            date_str = tx["Date"]
            qty = abs(float(tx.get("Quantity", 0.0)))
            try_amt = tx.get("TRY_Amount", None)
            fee_try = tx.get("Fee_TRY", None)
            fee_type = tx.get("Fee_Type", None)
            note = tx.get("Note", "")
            is_sim = bool(tx.get("__sim__", False))

            if "Fee" in tx:
                fee = float(tx["Fee"])
            else:
                if ticker in US_STOCK_TICKERS and action in ("BUY", "SELL"):
                    fee = US_DEFAULT_FEE
                else:
                    fee = 0.0

            if fee > 0 and not fee_type:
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
                processed_list.append(entry)

            elif action == "DRIP":
                div_amt = float(tx.get("Dividend", 0.0))
                running_qty += qty
                if cost_method == "FIFO":
                    lots.append({"qty": qty, "cost": 0.0})
                avg_cost_now = running_cost / running_qty if running_qty > 0 else 0.0

                entry = {
                    "Date": date_str,
                    "Action": "DRIP",
                    "Quantity": qty,
                    "Total_Cost": 0.0,
                    "Realized_Profit": 0.0,
                    "Dividend": div_amt,
                    "Fee": 0.0,
                    "Fee_TRY": None,
                    "Fee_Type": None,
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
                processed_list.append(entry)

            elif action == "SELL":
                avg_cost_before_sale = (
                    running_cost / running_qty if running_qty > 0 else 0.0
                )
                sell_ratio = (qty / running_qty) if running_qty > 0 else 1.0
                sell_ratio = min(sell_ratio, 1.0)
                prev_running_cost = running_cost

                if abs(running_qty - qty) < 1e-6:
                    lots.clear()
                    if cost_method == "FIFO":
                        new_running_cost = 0.0
                        cost_removed = round(prev_running_cost, 4)
                    else:
                        cost_removed = round(prev_running_cost, 2)
                        new_running_cost = round(prev_running_cost - cost_removed, 2)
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
                    cost_removed = round(prev_running_cost * sell_ratio, 2)
                    new_running_cost = round(prev_running_cost - cost_removed, 2)

                gross_proceeds = float(tx.get("Gross_Proceeds", 0.0))
                if cost_method == "FIFO":
                    net_proceeds = round(gross_proceeds - fee, 4)
                    realized_pnl = round(net_proceeds - cost_removed, 4)
                else:
                    net_proceeds = round(gross_proceeds - fee, 2)
                    realized_pnl = round(net_proceeds - cost_removed, 2)

                running_qty -= qty
                running_cost = new_running_cost

                if running_qty < 1e-6:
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
                if is_sim:
                    entry["__sim__"] = True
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
