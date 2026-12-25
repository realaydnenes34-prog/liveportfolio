from bisect import bisect_right
from collections import deque
from datetime import datetime
import logging
import math
from config.settings import DEFAULT_USD_TRY_FALLBACK, US_DEFAULT_FEE, US_STOCK_TICKERS

logger = logging.getLogger(__name__)

TX_ACTION_PRIORITY = {"SPLIT": 0, "BUY": 1, "DRIP": 2, "DIVIDEND": 3, "SELL": 4}
QTY_ZERO_EPS = 1e-9
MONEY_ZERO_EPS = 1e-6


def _safe_optional_float(val) -> float | None:
    """Parse val as a finite float; return None for None, bool, NaN, Inf, or invalid strings."""
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _safe_finite_float(
    val, default: float = 0.0, *, allow_negative: bool = True
) -> float:
    parsed = _safe_optional_float(val)
    if parsed is None:
        return default
    if not allow_negative and parsed < 0.0:
        return 0.0
    return parsed


def tx_sort_key(tx: dict) -> tuple:
    """Return 3-tier chronological sort key preventing Seq SELL from running before unsequenced BUY/SPLIT/DRIP."""
    dt = datetime.strptime(str(tx["Date"]).strip(), "%Y-%m-%d")
    action = str(tx.get("Action", "BUY")).strip().upper()
    prio = float(TX_ACTION_PRIORITY.get(action, 5))
    f_seq = _safe_optional_float(tx.get("Seq"))
    if f_seq is not None:
        return (dt, 1, f_seq, prio)
    if prio < 4.0:
        return (dt, 0, prio, 0.0)
    return (dt, 2, prio, 0.0)


def sort_raw_transactions(raw_txs: list[dict] | None) -> list[dict]:
    """Return raw transactions sorted chronologically using tx_sort_key."""
    return sorted(raw_txs or [], key=tx_sort_key)


def clean_zero(val, eps: float = MONEY_ZERO_EPS) -> float:
    f = _safe_optional_float(val)
    if f is None or abs(f) < eps:
        return 0.0
    return f


def sell_qty_tolerance(available_qty: float) -> float:
    """Return strict relative SELL quantity tolerance (0.0 when holdings <= QTY_ZERO_EPS)."""
    if not math.isfinite(available_qty) or available_qty <= QTY_ZERO_EPS:
        return 0.0
    return min(1e-6, max(QTY_ZERO_EPS, available_qty * 1e-6))


def run_accounting_engine(raw_tx_dict: dict, method: str = "WAC") -> dict:
    """Automatic ledger and realized P&L engine supporting Weighted Average Cost (WAC) and FIFO."""
    cost_method = str(method or "WAC").strip().upper()
    if cost_method not in ("WAC", "FIFO"):
        raise ValueError(
            f"Unsupported cost method '{method}'. Expected 'WAC' or 'FIFO'."
        )

    processed_dict = {}

    for ticker, raw_list in raw_tx_dict.items():
        sorted_txs = sort_raw_transactions(raw_list)

        running_qty = 0.0
        running_cost = 0.0
        lots: deque[dict] = deque()
        processed_list = []

        for tx in sorted_txs:
            action = str(tx.get("Action", "BUY")).strip().upper()
            date_str = str(tx["Date"]).strip()
            qty = abs(_safe_finite_float(tx.get("Quantity"), 0.0))
            try_amt = _safe_optional_float(tx.get("TRY_Amount"))
            raw_fee_try = tx.get("Fee_TRY", None)
            fee_try_num = _safe_optional_float(raw_fee_try)
            if fee_try_num is not None and fee_try_num < 0.0:
                fee_try_num = 0.0
            fee_try = fee_try_num if fee_try_num is not None else None
            fee_type = tx.get("Fee_Type", None)
            note = tx.get("Note", "")
            is_sim = bool(tx.get("__sim__", False))
            tx_id = tx.get("tx_id")

            if "Fee" in tx and tx["Fee"] is not None:
                fee = max(0.0, _safe_finite_float(tx["Fee"], 0.0, allow_negative=False))
            else:
                if ticker in US_STOCK_TICKERS and action in ("BUY", "SELL"):
                    fee = US_DEFAULT_FEE
                else:
                    fee = 0.0

            if (fee > 0 or (fee_try_num is not None and fee_try_num > 0)) and not fee_type:
                fee_type = (
                    "US Brokerage Commission"
                    if ticker in US_STOCK_TICKERS
                    else "Commission / Tax"
                )

            if action == "BUY":
                gross_opt = _safe_optional_float(tx.get("Gross_Amount"))
                if gross_opt is not None:
                    gross_amt = max(0.0, gross_opt)
                else:
                    tc_val = _safe_finite_float(tx.get("Total_Cost"), 0.0)
                    gross_amt = max(0.0, tc_val - fee)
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
                if "Seq" in tx and tx["Seq"] is not None:
                    entry["Seq"] = tx["Seq"]
                if tx_id:
                    entry["tx_id"] = tx_id
                processed_list.append(entry)

            elif action == "DRIP":
                gross_div = _safe_finite_float(tx.get("Dividend"), 0.0, allow_negative=False)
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
                if "Seq" in tx and tx["Seq"] is not None:
                    entry["Seq"] = tx["Seq"]
                if tx_id:
                    entry["tx_id"] = tx_id
                processed_list.append(entry)

            elif action == "SPLIT":
                ratio = _safe_finite_float(tx.get("Ratio"), 1.0)
                if ratio <= 0:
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
                if "Seq" in tx and tx["Seq"] is not None:
                    entry["Seq"] = tx["Seq"]
                if tx_id:
                    entry["tx_id"] = tx_id
                processed_list.append(entry)

            elif action == "SELL":
                avg_cost_before_sale = (
                    running_cost / running_qty if running_qty > 0 else 0.0
                )
                prev_running_cost = running_cost
                gross_proceeds = _safe_finite_float(
                    tx.get("Gross_Proceeds"), 0.0, allow_negative=False
                )
                tol = sell_qty_tolerance(running_qty)
                is_oversell = (running_qty <= QTY_ZERO_EPS) or (qty > running_qty + tol)

                if is_oversell:
                    avail_before = max(0.0, running_qty)
                    oversell_qty = round(max(0.0, qty - avail_before), 8)
                    validation_err = (
                        f"SELL quantity ({qty:.6f}) exceeds available holdings ({avail_before:.6f})."
                    )
                    if avail_before <= QTY_ZERO_EPS:
                        sell_ratio = 0.0
                        cost_removed = 0.0
                        net_proceeds = 0.0
                        realized_pnl = 0.0
                    else:
                        valid_frac = avail_before / qty if qty > 0 else 0.0
                        sell_ratio = 1.0
                        cost_removed = round(prev_running_cost, 4)
                        valid_net_proceeds = round(
                            (gross_proceeds - fee) * valid_frac, 4
                        )
                        net_proceeds = valid_net_proceeds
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
                        while rem_to_sell > 1e-12 and lots:
                            head = lots[0]
                            if head["qty"] <= rem_to_sell + 1e-12:
                                rem_to_sell -= head["qty"]
                                lots.popleft()
                            else:
                                frac = rem_to_sell / head["qty"]
                                part_cost = head["cost"] * frac
                                head["qty"] -= rem_to_sell
                                head["cost"] -= part_cost
                                rem_to_sell = 0.0
                        running_qty = sum(lot["qty"] for lot in lots)
                        if running_qty <= QTY_ZERO_EPS:
                            lots.clear()
                            running_qty = 0.0
                            cost_removed = round(prev_running_cost, 4)
                            new_running_cost = 0.0
                        else:
                            new_running_cost = round(sum(lot["cost"] for lot in lots), 4)
                            cost_removed = round(prev_running_cost - new_running_cost, 4)
                    else:
                        running_qty -= qty
                        if running_qty <= QTY_ZERO_EPS:
                            lots.clear()
                            running_qty = 0.0
                            cost_removed = round(prev_running_cost, 4)
                            new_running_cost = 0.0
                        else:
                            cost_removed = round(prev_running_cost * sell_ratio, 4)
                            new_running_cost = round(prev_running_cost - cost_removed, 4)
                            if abs(new_running_cost) < QTY_ZERO_EPS:
                                new_running_cost = 0.0

                    net_proceeds = round(gross_proceeds - fee, 4)
                    realized_pnl = round(net_proceeds - cost_removed, 4)

                    running_cost = new_running_cost

                    if is_full_close or running_qty <= QTY_ZERO_EPS:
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
                if "Seq" in tx and tx["Seq"] is not None:
                    entry["Seq"] = tx["Seq"]
                if tx_id:
                    entry["tx_id"] = tx_id
                processed_list.append(entry)

            elif action == "DIVIDEND":
                div_amt = round(
                    _safe_finite_float(tx.get("Dividend"), 0.0, allow_negative=False)
                    - fee,
                    4,
                )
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
                if "Seq" in tx and tx["Seq"] is not None:
                    entry["Seq"] = tx["Seq"]
                if tx_id:
                    entry["tx_id"] = tx_id
                processed_list.append(entry)

            else:
                val_err = (
                    f"Unsupported action '{action}' (expected BUY, SELL, DRIP, DIVIDEND, or SPLIT)."
                )
                logger.warning("%s on %s: %s", ticker, date_str, val_err)
                avg_cost_now = running_cost / running_qty if running_qty > 0 else 0.0
                entry = {
                    "Date": date_str,
                    "Action": action,
                    "Quantity": 0.0,
                    "Total_Cost": 0.0,
                    "Realized_Profit": 0.0,
                    "Dividend": 0.0,
                    "Fee": 0.0,
                    "Fee_TRY": fee_try,
                    "Fee_Type": fee_type,
                    "Sell_Ratio_Pct": 0.0,
                    "Running_Qty": running_qty,
                    "Running_Cost": round(running_cost, 4),
                    "Running_Avg_Cost": avg_cost_now,
                    "TRY_Amount": try_amt,
                    "Note": note,
                    "Cost_Method": cost_method,
                    "Unsupported_Action": True,
                    "Validation_Error": val_err,
                }
                if is_sim:
                    entry["__sim__"] = True
                if "Seq" in tx and tx["Seq"] is not None:
                    entry["Seq"] = tx["Seq"]
                if tx_id:
                    entry["tx_id"] = tx_id
                processed_list.append(entry)

        processed_dict[ticker] = processed_list

    return processed_dict


def _parse_date_cmp(raw_date) -> datetime | None:
    if isinstance(raw_date, datetime):
        return datetime(raw_date.year, raw_date.month, raw_date.day)
    s = str(raw_date or "").strip()
    if not s:
        return None
    if "T" in s:
        s = s.split("T", 1)[0].strip()
    elif " " in s:
        s = s.split(" ", 1)[0].strip()
    if s.endswith("Z"):
        s = s[:-1].strip()
    for sep in ("-", "/"):
        if sep in s:
            parts = s.split(sep)
            if len(parts) == 3 and all(p.isdigit() for p in parts):
                y_s, m_s, d_s = parts
                if len(y_s) == 4:
                    try:
                        return datetime(int(y_s), int(m_s), int(d_s))
                    except ValueError:
                        return None
    return None


def compute_available_qty(
    raw_txs: list[dict] | None,
    as_of_date: str | None = None,
    include_future_commitments: bool = True,
) -> float:
    """Return available holding quantity up to as_of_date inclusive, guarding against future-dated SELL shorting."""
    if not raw_txs:
        return 0.0

    valid_txs = []
    for tx in raw_txs:
        if not isinstance(tx, dict):
            continue
        dt_obj = _parse_date_cmp(tx.get("Date"))
        if dt_obj is None:
            continue
        norm_tx = dict(tx)
        norm_tx["Date"] = dt_obj.strftime("%Y-%m-%d")
        valid_txs.append(norm_tx)
    if not valid_txs:
        return 0.0

    processed = run_accounting_engine({"_T": valid_txs}, method="WAC").get("_T", [])
    if not processed:
        return 0.0

    if as_of_date is None:
        return float(processed[-1].get("Running_Qty", 0.0) or 0.0)

    cutoff_dt = _parse_date_cmp(as_of_date)
    if cutoff_dt is None:
        return 0.0

    qty_at_as_of = 0.0
    after_rows = []
    for row in processed:
        row_dt = _parse_date_cmp(row.get("Date"))
        if row_dt is None:
            continue
        if row_dt <= cutoff_dt:
            qty_at_as_of = float(row.get("Running_Qty", 0.0) or 0.0)
        else:
            after_rows.append(row)

    if not include_future_commitments or qty_at_as_of <= QTY_ZERO_EPS:
        return max(0.0, qty_at_as_of)

    cum_split = 1.0
    min_avail = qty_at_as_of
    for row in after_rows:
        act = str(row.get("Action", "")).upper()
        if act == "SPLIT":
            ratio = _safe_optional_float(row.get("Ratio"))
            if ratio is not None and ratio > 0:
                cum_split *= ratio
        future_rq = max(0.0, float(row.get("Running_Qty", 0.0) or 0.0))
        future_headroom = future_rq / cum_split
        if future_headroom < min_avail:
            min_avail = future_headroom

    return max(0.0, min_avail)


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
    cost_method = str(method or "WAC").strip().upper()
    if cost_method not in ("WAC", "FIFO"):
        raise ValueError(
            f"Unsupported cost method '{method}'. Expected 'WAC' or 'FIFO'."
        )

    eff_fallback = _safe_optional_float(fallback_fx)
    if eff_fallback is None or eff_fallback <= 0:
        eff_fallback = DEFAULT_USD_TRY_FALLBACK

    clean_fx: dict[str, float] = {}
    for k, v in (fx_rates or {}).items():
        fv = _safe_optional_float(v)
        if fv is not None and fv > 0:
            clean_fx[str(k).strip()[:10]] = fv
    sorted_fx_dates = sorted(clean_fx.keys())

    try_raw_dict: dict[str, list[dict]] = {}
    for ticker, raw_list in (tx_dict or {}).items():
        sorted_txs = sort_raw_transactions(raw_list)
        try_list: list[dict] = []

        for tx in sorted_txs:
            action = str(tx.get("Action", "BUY")).strip().upper()
            date_str = str(tx["Date"]).strip()
            qty = abs(_safe_finite_float(tx.get("Quantity"), 0.0))
            is_processed = "Running_Qty" in tx and "Cost_Method" in tx
            fx_dt = _lookup_fx_asof(date_str, sorted_fx_dates, clean_fx, eff_fallback)

            if "Fee" in tx and tx["Fee"] is not None:
                fee_usd = max(0.0, _safe_finite_float(tx["Fee"], 0.0, allow_negative=False))
            elif ticker in US_STOCK_TICKERS and action in ("BUY", "SELL"):
                fee_usd = US_DEFAULT_FEE
            else:
                fee_usd = 0.0

            raw_fee_try = tx.get("Fee_TRY")
            fee_try_parsed = _safe_optional_float(raw_fee_try)
            if fee_try_parsed is not None:
                fee_try_parsed = max(0.0, fee_try_parsed)

            fee_try_val = (
                fee_try_parsed if fee_try_parsed is not None else round(fee_usd * fx_dt, 4)
            )

            raw_try_amt = tx.get("TRY_Amount")
            abs_try_opt = _safe_optional_float(raw_try_amt)
            abs_try = abs(abs_try_opt) if abs_try_opt is not None else None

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
                "Fee_TRY": fee_try_val if fee_try_val > 0 else (fee_try_parsed if fee_try_parsed is not None else None),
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
                    gross_opt = _safe_optional_float(tx.get("Gross_Amount"))
                    if is_processed:
                        gross_usd = max(0.0, _safe_finite_float(tx.get("Total_Cost"), 0.0) - fee_usd)
                    elif gross_opt is not None:
                        gross_usd = max(0.0, gross_opt)
                    else:
                        gross_usd = max(0.0, _safe_finite_float(tx.get("Total_Cost"), 0.0) - fee_usd)
                    gross_try = round(gross_usd * fx_dt, 4)
                try_tx["Gross_Amount"] = gross_try
                try_tx["TRY_Amount"] = gross_try
            elif action == "SELL":
                if abs_try is not None:
                    proc_try = abs_try
                else:
                    if "Gross_Proceeds" in tx and tx["Gross_Proceeds"] is not None:
                        proc_usd = max(0.0, _safe_finite_float(tx.get("Gross_Proceeds"), 0.0))
                    elif "Net_Proceeds" in tx and tx["Net_Proceeds"] is not None:
                        proc_usd = max(0.0, _safe_finite_float(tx.get("Net_Proceeds"), 0.0) + fee_usd)
                    else:
                        proc_usd = max(
                            0.0,
                            abs(_safe_finite_float(tx.get("Total_Cost"), 0.0))
                            + _safe_finite_float(tx.get("Realized_Profit"), 0.0)
                            + fee_usd,
                        )
                    proc_try = round(proc_usd * fx_dt, 4)
                try_tx["Gross_Proceeds"] = proc_try
                try_tx["TRY_Amount"] = proc_try
            elif action == "DIVIDEND":
                if abs_try is not None:
                    div_try = abs_try
                else:
                    if is_processed:
                        div_usd = max(0.0, _safe_finite_float(tx.get("Dividend"), 0.0) + fee_usd)
                    else:
                        div_usd = max(0.0, _safe_finite_float(tx.get("Dividend"), 0.0))
                    div_try = round(div_usd * fx_dt, 4)
                try_tx["Dividend"] = div_try
                try_tx["TRY_Amount"] = div_try
            elif action == "DRIP":
                if abs_try is not None:
                    div_try = abs_try
                else:
                    if is_processed:
                        div_usd = max(0.0, _safe_finite_float(tx.get("Dividend"), 0.0) + fee_usd)
                    else:
                        div_usd = max(0.0, _safe_finite_float(tx.get("Dividend"), 0.0))
                    div_try = round(div_usd * fx_dt, 4)
                try_tx["Dividend"] = div_try
                try_tx["TRY_Amount"] = div_try
            elif action == "SPLIT":
                try_tx["Ratio"] = _safe_finite_float(tx.get("Ratio"), 1.0)
                try_tx["Fee"] = 0.0

            try_list.append(try_tx)

        try_raw_dict[ticker] = try_list

    return run_accounting_engine(try_raw_dict, method=cost_method)
