from datetime import datetime
from config.settings import US_DEFAULT_FEE, US_STOCK_TICKERS


def clean_zero(val) -> float:
    return 0.0 if abs(float(val)) < 1e-4 else float(val)


def run_accounting_engine(raw_tx_dict: dict) -> dict:
    """Weighted Average Cost (WAC) automatic ledger and realized P&L engine."""
    processed_dict = {}

    for ticker, raw_list in raw_tx_dict.items():
        action_priority = {"BUY": 1, "DRIP": 2, "DIVIDEND": 3, "SELL": 4}
        sorted_txs = sorted(
            raw_list,
            key=lambda x: (
                datetime.strptime(x["Date"], "%Y-%m-%d"),
                action_priority.get(x.get("Action", "BUY"), 5),
            ),
        )

        running_qty = 0.0
        running_cost = 0.0
        processed_list = []

        for tx in sorted_txs:
            action = tx.get("Action", "BUY").upper()
            date_str = tx["Date"]
            qty = abs(float(tx.get("Quantity", 0.0)))
            try_amt = tx.get("TRY_Amount", None)
            fee_try = tx.get("Fee_TRY", None)
            fee_type = tx.get("Fee_Type", None)
            note = tx.get("Note", "")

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
                avg_cost_now = running_cost / running_qty if running_qty > 0 else 0.0

                processed_list.append(
                    {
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
                        "Running_Avg_Cost": avg_cost_now,
                        "TRY_Amount": try_amt,
                        "Note": note,
                    }
                )

            elif action == "DRIP":
                div_amt = float(tx.get("Dividend", 0.0))
                running_qty += qty
                avg_cost_now = running_cost / running_qty if running_qty > 0 else 0.0

                processed_list.append(
                    {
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
                        "Running_Avg_Cost": avg_cost_now,
                        "TRY_Amount": try_amt,
                        "Note": note,
                    }
                )

            elif action == "SELL":
                avg_cost_before_sale = (
                    running_cost / running_qty if running_qty > 0 else 0.0
                )
                sell_ratio = (qty / running_qty) if running_qty > 0 else 1.0
                sell_ratio = min(sell_ratio, 1.0)

                if abs(running_qty - qty) < 1e-6:
                    cost_removed = round(running_cost, 2)
                else:
                    cost_removed = round(running_cost * sell_ratio, 2)

                gross_proceeds = float(tx.get("Gross_Proceeds", 0.0))
                net_proceeds = round(gross_proceeds - fee, 2)
                realized_pnl = round(net_proceeds - cost_removed, 2)

                running_qty -= qty
                running_cost = round(running_cost - cost_removed, 2)
                if running_qty < 1e-6:
                    running_qty = 0.0
                    running_cost = 0.0

                avg_cost_after = (
                    running_cost / running_qty
                    if running_qty > 0
                    else avg_cost_before_sale
                )

                processed_list.append(
                    {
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
                        "Running_Avg_Cost": avg_cost_after,
                        "TRY_Amount": -abs(try_amt) if try_amt is not None else None,
                        "Note": note,
                    }
                )

            elif action == "DIVIDEND":
                div_amt = round(float(tx.get("Dividend", 0.0)) - fee, 4)
                avg_cost_now = running_cost / running_qty if running_qty > 0 else 0.0
                processed_list.append(
                    {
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
                        "Running_Avg_Cost": avg_cost_now,
                        "TRY_Amount": try_amt,
                        "Note": note,
                    }
                )

        processed_dict[ticker] = processed_list

    return processed_dict
