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
                    proc_usd = tx_sell_gross_proceeds(tx, fee_override=fee_usd)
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


# ---------------------------------------------------------------------------
# Canonical single-source-of-truth accounting primitives (Phase 15)
# ---------------------------------------------------------------------------


def tx_buy_cost(tx: dict) -> float:
    """Return canonical positive BUY total cost (Total_Cost if present, else Gross_Amount + Fee)."""
    if "Total_Cost" in tx:
        tc_opt = _safe_optional_float(tx.get("Total_Cost"))
        if tc_opt is not None:
            return abs(tc_opt)
    gross = max(0.0, _safe_finite_float(tx.get("Gross_Amount"), 0.0, allow_negative=False))
    fee = max(0.0, _safe_finite_float(tx.get("Fee"), 0.0, allow_negative=False))
    return gross + fee


def tx_sell_net_proceeds(tx: dict) -> float:
    """Return canonical SELL net proceeds (Net_Proceeds -> Gross_Proceeds - Fee -> |Total_Cost| + Realized_Profit)."""
    if "Net_Proceeds" in tx:
        np_opt = _safe_optional_float(tx.get("Net_Proceeds"))
        if np_opt is not None:
            return np_opt
    if "Gross_Proceeds" in tx:
        gp_opt = _safe_optional_float(tx.get("Gross_Proceeds"))
        if gp_opt is not None:
            fee = max(0.0, _safe_finite_float(tx.get("Fee"), 0.0, allow_negative=False))
            return gp_opt - fee
    return abs(_safe_finite_float(tx.get("Total_Cost"), 0.0)) + _safe_finite_float(
        tx.get("Realized_Profit"), 0.0
    )


def tx_sell_gross_proceeds(tx: dict, fee_override: float | None = None) -> float:
    """Return canonical non-negative SELL gross proceeds (Gross_Proceeds -> Net_Proceeds + Fee -> |Total_Cost| + Realized + Fee)."""
    fee = max(
        0.0,
        _safe_finite_float(
            fee_override if fee_override is not None else tx.get("Fee"),
            0.0,
            allow_negative=False,
        ),
    )
    if "Gross_Proceeds" in tx:
        gp_opt = _safe_optional_float(tx.get("Gross_Proceeds"))
        if gp_opt is not None:
            return max(0.0, gp_opt)
    if "Net_Proceeds" in tx:
        np_opt = _safe_optional_float(tx.get("Net_Proceeds"))
        if np_opt is not None:
            return max(0.0, np_opt + fee)
    return max(
        0.0,
        abs(_safe_finite_float(tx.get("Total_Cost"), 0.0))
        + _safe_finite_float(tx.get("Realized_Profit"), 0.0)
        + fee,
    )


def tx_cash_dividend(tx: dict) -> float:
    """Return net cash dividend for zero-quantity DIVIDEND rows; 0.0 for DRIP or other actions."""
    action = str(tx.get("Action", "")).strip().upper()
    if action == "DIVIDEND" and abs(_safe_finite_float(tx.get("Quantity"), 0.0)) < QTY_ZERO_EPS:
        return _safe_finite_float(tx.get("Dividend"), 0.0)
    return 0.0


def tx_external_cash_flow(tx: dict) -> float:
    """Return signed investor cash flow (-buy_cost, +sell_net_proceeds, +cash_dividend, else 0.0)."""
    action = str(tx.get("Action", "BUY")).strip().upper()
    if action == "BUY":
        return -tx_buy_cost(tx)
    if action == "SELL":
        return tx_sell_net_proceeds(tx)
    if action == "DIVIDEND":
        return tx_cash_dividend(tx)
    return 0.0


def summarize_ticker_ledger(txs: list[dict] | None) -> dict:
    """Aggregate canonical per-ticker position and lifetime P/L totals from ledger rows."""
    tx_list = list(txs or [])
    if not tx_list:
        return {
            "quantity": 0.0,
            "cost_basis": 0.0,
            "avg_cost": 0.0,
            "total_invested_ever": 0.0,
            "realized_profit": 0.0,
            "dividends": 0.0,
            "cash_dividends": 0.0,
            "fees": 0.0,
            "is_closed": True,
        }

    if "Running_Qty" in tx_list[-1] and "Running_Cost" in tx_list[-1]:
        quantity = _safe_finite_float(tx_list[-1].get("Running_Qty"), 0.0)
        cost_basis = _safe_finite_float(tx_list[-1].get("Running_Cost"), 0.0)
    else:
        quantity = sum(_safe_finite_float(tx.get("Quantity"), 0.0) for tx in tx_list)
        cost_basis = sum(_safe_finite_float(tx.get("Total_Cost"), 0.0) for tx in tx_list)

    total_invested_buy = sum(
        _safe_finite_float(tx.get("Total_Cost"), 0.0)
        for tx in tx_list
        if str(tx.get("Action", "")).strip().upper() == "BUY"
        and _safe_finite_float(tx.get("Total_Cost"), 0.0) > 0
    )
    total_invested_ever = (
        total_invested_buy
        if total_invested_buy > 0
        else sum(
            _safe_finite_float(tx.get("Total_Cost"), 0.0)
            for tx in tx_list
            if _safe_finite_float(tx.get("Total_Cost"), 0.0) > 0
        )
    )
    realized_profit = sum(_safe_finite_float(tx.get("Realized_Profit"), 0.0) for tx in tx_list)
    dividends = sum(_safe_finite_float(tx.get("Dividend"), 0.0) for tx in tx_list)
    cash_dividends = sum(
        _safe_finite_float(tx.get("Dividend"), 0.0)
        for tx in tx_list
        if abs(_safe_finite_float(tx.get("Quantity"), 0.0)) < QTY_ZERO_EPS
    )
    fees = sum(_safe_finite_float(tx.get("Fee"), 0.0) for tx in tx_list)

    is_closed = abs(quantity) <= QTY_ZERO_EPS
    if is_closed:
        quantity = 0.0
        cost_basis = 0.0
        avg_cost = 0.0
    else:
        avg_cost = cost_basis / quantity if quantity > 0 else 0.0

    return {
        "quantity": quantity,
        "cost_basis": cost_basis,
        "avg_cost": avg_cost,
        "total_invested_ever": total_invested_ever,
        "realized_profit": realized_profit,
        "dividends": dividends,
        "cash_dividends": cash_dividends,
        "fees": fees,
        "is_closed": is_closed,
    }


def compute_position_valuation(
    summary: dict,
    current_value: float,
    *,
    is_open: bool | None = None,
) -> dict:
    """Compute canonical unrealized P/L, total net return, and ROI % from a ledger summary."""
    open_flag = (not bool(summary.get("is_closed", False))) if is_open is None else bool(is_open)
    cost_basis = float(summary.get("cost_basis", 0.0) or 0.0)
    realized = float(summary.get("realized_profit", 0.0) or 0.0)
    dividends = float(summary.get("dividends", 0.0) or 0.0)
    invested_ever = float(summary.get("total_invested_ever", 0.0) or 0.0)

    if not open_flag:
        unrealized_pnl = 0.0
        unrealized_pct = 0.0
        total_net_return = clean_zero(realized + dividends)
    else:
        cur_val = _safe_finite_float(current_value, 0.0)
        unrealized_pnl = clean_zero(cur_val - cost_basis)
        unrealized_pct = clean_zero(
            (unrealized_pnl / cost_basis) * 100.0 if cost_basis > 0 else 0.0
        )
        total_net_return = clean_zero(unrealized_pnl + realized + dividends)

    total_roi_pct = clean_zero(
        (total_net_return / invested_ever) * 100.0 if invested_ever > 0 else 0.0
    )
    return {
        "unrealized_pnl": unrealized_pnl,
        "unrealized_pct": unrealized_pct,
        "total_net_return": total_net_return,
        "total_roi_pct": total_roi_pct,
    }


def resolve_tx_display_fee(
    tx: dict,
    try_tx: dict | None = None,
    *,
    is_try_mode: bool = False,
    fx_multiplier: float = 1.0,
    usd_try_rate: float = DEFAULT_USD_TRY_FALLBACK,
) -> dict:
    """Resolve canonical fee amounts and category for USD/TRY reports, tax tab, and ledger UI."""
    eff_fx = _safe_optional_float(usd_try_rate)
    if eff_fx is None or eff_fx <= 0:
        eff_fx = DEFAULT_USD_TRY_FALLBACK
    eff_mult = _safe_finite_float(fx_multiplier, 1.0)

    fee_usd = max(0.0, _safe_finite_float(tx.get("Fee"), 0.0, allow_negative=False))
    fee_try_orig = max(0.0, _safe_finite_float(tx.get("Fee_TRY"), 0.0, allow_negative=False))
    fee_usd_eff = (
        fee_usd
        if fee_usd > 0
        else (fee_try_orig / eff_fx if fee_try_orig > 0 else 0.0)
    )

    if is_try_mode:
        if try_tx is not None:
            fee_disp = max(0.0, _safe_finite_float(try_tx.get("Fee"), 0.0, allow_negative=False))
        elif fee_try_orig > 0:
            fee_disp = fee_try_orig
        else:
            fee_disp = fee_usd * eff_mult
    else:
        fee_disp = fee_usd_eff * eff_mult

    fee_disp_rounded = round(fee_disp, 4) if 0 < fee_disp < 0.01 else round(fee_disp, 2)
    fee_disp_ledger = round(fee_disp, 4) if 0 < fee_disp < 0.01 else clean_zero(fee_disp)
    fee_type = (
        tx.get("Fee_Type")
        or (try_tx.get("Fee_Type") if try_tx is not None else None)
        or "Commission / Tax"
    )
    has_fee = (fee_usd > 0) or (fee_try_orig > 0) or (fee_disp > 0)

    return {
        "fee_usd": fee_usd,
        "fee_try_original": fee_try_orig,
        "fee_usd_effective": fee_usd_eff,
        "fee_display": fee_disp,
        "fee_display_rounded": fee_disp_rounded,
        "fee_display_ledger": fee_disp_ledger,
        "fee_type": fee_type,
        "has_fee": has_fee,
    }


def compute_pre_fee_metrics(
    portfolio_transactions: dict | None,
    all_time_net_profit: float,
    *,
    is_try_mode: bool,
    total_fees_display: float,
    fx_multiplier: float = 1.0,
) -> tuple[float, float, float]:
    """Return (deducted_fees, gross_profit_before_fees, fee_drag_pct) matching P/L deductions."""
    eff_mult = _safe_finite_float(fx_multiplier, 1.0)
    if is_try_mode:
        deducted_fees = max(0.0, _safe_finite_float(total_fees_display, 0.0, allow_negative=False))
    else:
        deducted_fees = (
            sum(
                max(0.0, _safe_finite_float(tx.get("Fee"), 0.0, allow_negative=False))
                for txs in (portfolio_transactions or {}).values()
                for tx in txs
            )
            * eff_mult
        )
    net_p = _safe_finite_float(all_time_net_profit, 0.0)
    gross_before_fees = net_p + deducted_fees
    fee_drag_pct = (
        (deducted_fees / gross_before_fees * 100.0) if gross_before_fees > 0 else 0.0
    )
    return deducted_fees, gross_before_fees, fee_drag_pct


def verify_ledger_invariants(processed_txs: dict | None) -> list[str]:
    """Verify mathematical and accounting conservation laws across processed ticker ledgers."""
    violations: list[str] = []

    for ticker, txs in (processed_txs or {}).items():
        if not txs:
            continue

        prev_qty = 0.0
        prev_cost = 0.0
        sum_cost_in = 0.0
        sum_cost_removed = 0.0
        sum_buy_cost = 0.0
        sum_sell_net = 0.0
        sum_cash_div = 0.0
        sum_drip_div = 0.0
        sum_realized = 0.0
        has_oversell = False
        has_unsupported = False

        for idx, row in enumerate(txs):
            action = str(row.get("Action", "")).strip().upper()
            rq = _safe_optional_float(row.get("Running_Qty"))
            rc = _safe_optional_float(row.get("Running_Cost"))
            ravg = _safe_optional_float(row.get("Running_Avg_Cost"))
            tc = _safe_finite_float(row.get("Total_Cost"), 0.0)
            qty = _safe_finite_float(row.get("Quantity"), 0.0)
            div = _safe_finite_float(row.get("Dividend"), 0.0)
            fee = _safe_finite_float(row.get("Fee"), 0.0)
            rp = _safe_finite_float(row.get("Realized_Profit"), 0.0)
            label = f"{ticker}[{idx}:{row.get('Date', '?')}:{action}]"

            if rq is None or rc is None or ravg is None:
                violations.append(f"{label}: non-finite running state (qty={rq}, cost={rc}, avg={ravg})")
                continue

            if rq < -QTY_ZERO_EPS:
                violations.append(f"{label}: negative Running_Qty={rq}")
            if rc < -MONEY_ZERO_EPS:
                violations.append(f"{label}: negative Running_Cost={rc}")

            if rq <= QTY_ZERO_EPS:
                if rq != 0.0:
                    violations.append(f"{label}: Running_Qty={rq} not cleaned to 0.0")
                if abs(rc) > MONEY_ZERO_EPS:
                    violations.append(f"{label}: non-zero Running_Cost={rc} when Running_Qty==0")
            else:
                expected_avg = rc / rq
                if abs(ravg - expected_avg) > max(1e-4, 1e-6 * abs(expected_avg)):
                    violations.append(
                        f"{label}: Running_Avg_Cost={ravg} != Running_Cost/Running_Qty={expected_avg}"
                    )

            if row.get("Unsupported_Action"):
                has_unsupported = True

            if action == "BUY":
                if tc < -MONEY_ZERO_EPS:
                    violations.append(f"{label}: negative BUY Total_Cost={tc}")
                if abs((prev_cost + tc) - rc) > 1e-3:
                    violations.append(f"{label}: cost mismatch prev({prev_cost})+tc({tc}) != rc({rc})")
                qty_tol = max(1e-6, 1e-6 * max(1.0, rq))
                if abs((prev_qty + qty) - rq) > qty_tol:
                    violations.append(f"{label}: qty mismatch prev({prev_qty})+q({qty}) != rq({rq})")
                sum_cost_in += tc
                sum_buy_cost += tc

            elif action == "DRIP":
                if abs(tc - div) > 1e-4:
                    violations.append(f"{label}: DRIP Total_Cost({tc}) != Dividend({div})")
                if abs((prev_cost + tc) - rc) > 1e-3:
                    violations.append(f"{label}: cost mismatch prev({prev_cost})+tc({tc}) != rc({rc})")
                qty_tol = max(1e-6, 1e-6 * max(1.0, rq))
                if abs((prev_qty + qty) - rq) > qty_tol:
                    violations.append(f"{label}: qty mismatch prev({prev_qty})+q({qty}) != rq({rq})")
                sum_cost_in += tc
                sum_drip_div += div

            elif action == "SPLIT":
                ratio = _safe_finite_float(row.get("Ratio"), 0.0)
                if ratio <= 0:
                    violations.append(f"{label}: non-positive SPLIT Ratio={ratio}")
                if abs(rc - prev_cost) > 1e-3:
                    violations.append(f"{label}: SPLIT changed Running_Cost {prev_cost} -> {rc}")
                qty_tol = max(1e-6, 1e-6 * max(1.0, rq))
                if abs(rq - prev_qty * ratio) > qty_tol:
                    violations.append(
                        f"{label}: SPLIT qty mismatch prev({prev_qty})*ratio({ratio}) != rq({rq})"
                    )

            elif action == "DIVIDEND":
                if abs(rq - prev_qty) > QTY_ZERO_EPS:
                    violations.append(f"{label}: DIVIDEND changed Running_Qty {prev_qty} -> {rq}")
                if abs(rc - prev_cost) > 1e-3:
                    violations.append(f"{label}: DIVIDEND changed Running_Cost {prev_cost} -> {rc}")
                sum_cash_div += div

            elif action == "SELL":
                cost_removed = -tc
                gp = _safe_finite_float(row.get("Gross_Proceeds"), 0.0)
                np_val = _safe_finite_float(row.get("Net_Proceeds"), 0.0)
                if cost_removed < -MONEY_ZERO_EPS:
                    violations.append(f"{label}: negative SELL cost_removed={cost_removed}")
                if abs((prev_cost - cost_removed) - rc) > 1e-3:
                    violations.append(
                        f"{label}: cost mismatch prev({prev_cost})-removed({cost_removed}) != rc({rc})"
                    )
                if abs(rp - (np_val - cost_removed)) > 1e-3:
                    violations.append(
                        f"{label}: Realized_Profit({rp}) != Net_Proceeds({np_val})-cost_removed({cost_removed})"
                    )
                if row.get("Oversell_Warning"):
                    has_oversell = True
                    if prev_qty <= QTY_ZERO_EPS:
                        if np_val != 0.0 or rp != 0.0 or cost_removed != 0.0:
                            violations.append(
                                f"{label}: zero-holding oversell must have 0 Net_Proceeds/Realized_Profit/cost_removed"
                            )
                else:
                    if abs(np_val - (gp - fee)) > 1e-3:
                        violations.append(
                            f"{label}: Net_Proceeds({np_val}) != Gross_Proceeds({gp})-Fee({fee})"
                        )
                    qty_tol = max(1e-6, 1e-6 * max(1.0, prev_qty))
                    if abs((prev_qty - abs(qty)) - rq) > qty_tol:
                        violations.append(
                            f"{label}: qty mismatch prev({prev_qty})-abs(q)({abs(qty)}) != rq({rq})"
                        )
                sum_cost_removed += cost_removed
                sum_sell_net += np_val
                sum_realized += rp

            prev_qty = rq
            prev_cost = rc

        end_tol = max(1e-2, 1e-3 * len(txs))
        if abs((sum_cost_in - sum_cost_removed) - prev_cost) > end_tol:
            violations.append(
                f"{ticker}: cost-basis conservation failed: "
                f"in({sum_cost_in})-removed({sum_cost_removed})={sum_cost_in - sum_cost_removed} != final({prev_cost})"
            )

        if prev_qty <= QTY_ZERO_EPS and not has_oversell and not has_unsupported:
            economic_profit = sum_sell_net + sum_cash_div - sum_buy_cost
            accounting_profit = sum_realized + sum_cash_div + sum_drip_div
            if abs(economic_profit - accounting_profit) > end_tol:
                violations.append(
                    f"{ticker}: closed profit conservation failed: "
                    f"economic({economic_profit}) != accounting({accounting_profit})"
                )

    return violations
