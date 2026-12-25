import copy
import math
import pandas as pd

from config.settings import DEFAULT_USD_TRY_FALLBACK


def _finite_float(val) -> float | None:
    """Return finite float or None for None, bool, NaN, Inf, or unparseable values."""
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def compute_cash_balances(cash_ledger: list[dict], usd_try_rate: float) -> dict:
    """Compute USD, TRY, and consolidated USD/TRY cash balances from cash ledger entries."""
    fx_opt = _finite_float(usd_try_rate)
    fx = fx_opt if (fx_opt is not None and fx_opt > 0) else DEFAULT_USD_TRY_FALLBACK
    usd_cash = 0.0
    try_cash = 0.0
    total_deposits_usd = 0.0
    total_withdrawals_usd = 0.0
    total_interest_usd = 0.0
    unsupported_currencies: set[str] = set()

    for entry in cash_ledger or []:
        if not isinstance(entry, dict):
            continue
        c_type = str(entry.get("Type", "DEPOSIT")).strip().upper()
        currency = str(entry.get("Currency", "USD")).strip().upper()
        if currency not in ("USD", "TRY"):
            if currency:
                unsupported_currencies.add(currency)
            continue
        amt_opt = _finite_float(entry.get("Amount"))
        if amt_opt is None:
            continue
        amt = abs(amt_opt)

        usd_equiv = amt if currency == "USD" else (amt / fx)

        if c_type == "DEPOSIT":
            if currency == "USD":
                usd_cash += amt
            else:
                try_cash += amt
            total_deposits_usd += usd_equiv
        elif c_type == "INTEREST":
            if currency == "USD":
                usd_cash += amt
            else:
                try_cash += amt
            total_interest_usd += usd_equiv
        elif c_type == "WITHDRAWAL":
            if currency == "USD":
                usd_cash -= amt
            else:
                try_cash -= amt
            total_withdrawals_usd += usd_equiv

    total_cash_usd_exact = usd_cash + (try_cash / fx)
    total_cash_try_exact = (usd_cash * fx) + try_cash
    net_cash_flow_usd = total_deposits_usd + total_interest_usd - total_withdrawals_usd
    return {
        "usd_cash": round(usd_cash, 4),
        "try_cash": round(try_cash, 4),
        "total_cash_usd": round(total_cash_usd_exact, 6),
        "total_cash_try": round(total_cash_try_exact, 2),
        "total_deposits_usd": round(total_deposits_usd, 4),
        "total_withdrawals_usd": round(total_withdrawals_usd, 4),
        "total_interest_usd": round(total_interest_usd, 4),
        "net_cash_flow_usd": round(net_cash_flow_usd, 4),
        "unsupported_currencies": sorted(unsupported_currencies),
    }


def build_cash_entry_for_trade(
    ticker: str,
    tx_payload: dict,
    input_currency: str = "USD",
    gross_input: float = 0.0,
    fee_input: float = 0.0,
) -> dict | None:
    """Build a cash ledger entry corresponding to a BUY, SELL, or cash DIVIDEND trade."""
    tkr = str(ticker or "").strip().upper()
    action = str((tx_payload or {}).get("Action", "")).strip().upper()
    ccy = str(input_currency or "USD").strip().upper()
    if ccy not in ("USD", "TRY"):
        return None
    date_str = str((tx_payload or {}).get("Date", "")).strip()
    if not date_str:
        return None

    gross_opt = _finite_float(gross_input)
    fee_opt = _finite_float(fee_input)
    if gross_opt is None or fee_opt is None:
        return None
    gross = abs(gross_opt)
    fee = max(0.0, fee_opt)

    if action == "BUY":
        c_type = "WITHDRAWAL"
        amt = round(gross + fee, 4)
        note = f"Auto: BUY {tkr}"
        if amt <= 0.0:
            return None
    elif action == "SELL":
        net = gross - fee
        amt = round(abs(net), 4)
        if amt <= 0.0:
            return None
        if net > 0.0:
            c_type = "DEPOSIT"
            note = f"Auto: SELL {tkr}"
        else:
            c_type = "WITHDRAWAL"
            note = f"Auto: SELL {tkr} (Net Fee Outflow)"
    elif action == "DIVIDEND":
        net = gross - fee
        amt = round(abs(net), 4)
        if amt <= 0.0:
            return None
        if net > 0.0:
            c_type = "INTEREST"
            note = f"Auto: DIVIDEND {tkr}"
        else:
            c_type = "WITHDRAWAL"
            note = f"Auto: DIVIDEND {tkr} (Net Tax/Fee Outflow)"
    else:
        return None

    entry = {
        "Date": date_str,
        "Type": c_type,
        "Currency": ccy,
        "Amount": amt,
        "Note": note,
    }
    tx_id = (tx_payload or {}).get("tx_id")
    if tx_id:
        entry["linked_tx_id"] = str(tx_id)
    return entry


def sync_linked_cash_on_trade_update(
    cash_ledger: list[dict] | None,
    ticker: str,
    old_tx: dict | None,
    updated_tx: dict | None,
) -> list[dict]:
    """Update or remove cash ledger entries linked via linked_tx_id when a trade is edited."""
    out = copy.deepcopy(cash_ledger or [])
    tx_id = str(
        (old_tx or {}).get("tx_id") or (updated_tx or {}).get("tx_id") or ""
    ).strip()
    if not tx_id:
        return out

    upd = dict(updated_tx or {})
    upd["tx_id"] = tx_id
    act = str(upd.get("Action", "")).strip().upper()
    new_list: list[dict] = []

    for entry in out:
        if not isinstance(entry, dict) or str(entry.get("linked_tx_id") or "").strip() != tx_id:
            new_list.append(entry)
            continue

        existing_ccy = str(entry.get("Currency", "USD") or "USD").strip().upper()
        try_amt_val = _finite_float(upd.get("TRY_Amount"))
        try_amt_abs = abs(try_amt_val) if try_amt_val is not None else 0.0
        fee_try_parsed = _finite_float(upd.get("Fee_TRY"))
        fee_try_clean = max(0.0, fee_try_parsed) if fee_try_parsed is not None else 0.0

        use_try = existing_ccy == "TRY" and (
            try_amt_abs > 0.0
            or (fee_try_clean > 0.0 and ("TRY_Amount" in upd or "Fee_TRY" in upd))
        )

        if use_try:
            ccy = "TRY"
            gross_inp = try_amt_abs
            fee_inp = fee_try_clean
        else:
            ccy = "USD"
            fee_parsed = _finite_float(upd.get("Fee"))
            fee_inp = max(0.0, fee_parsed) if fee_parsed is not None else 0.0
            if act == "BUY":
                raw_ga = _finite_float(upd.get("Gross_Amount"))
                if raw_ga is not None:
                    gross_inp = max(0.0, abs(raw_ga))
                else:
                    raw_tc = _finite_float(upd.get("Total_Cost"))
                    gross_inp = max(0.0, abs(raw_tc) - fee_inp) if raw_tc is not None else 0.0
            elif act == "SELL":
                raw_gp = _finite_float(upd.get("Gross_Proceeds"))
                gross_inp = max(0.0, abs(raw_gp)) if raw_gp is not None else 0.0
            elif act == "DIVIDEND":
                raw_div = _finite_float(upd.get("Dividend"))
                gross_inp = max(0.0, abs(raw_div)) if raw_div is not None else 0.0
            else:
                gross_inp = 0.0

        rebuilt = build_cash_entry_for_trade(
            ticker,
            upd,
            input_currency=ccy,
            gross_input=gross_inp,
            fee_input=fee_inp,
        )
        if rebuilt is not None:
            new_list.append(rebuilt)

    return new_list


def remove_linked_cash_for_trade(
    cash_ledger: list[dict] | None,
    deleted_tx: dict | None,
) -> list[dict]:
    """Remove cash ledger entries linked via linked_tx_id when a trade is deleted."""
    out = copy.deepcopy(cash_ledger or [])
    tx_id = str((deleted_tx or {}).get("tx_id") or "").strip()
    if not tx_id:
        return out
    return [
        entry
        for entry in out
        if not isinstance(entry, dict)
        or str(entry.get("linked_tx_id") or "").strip() != tx_id
    ]


def compute_exposure_breakdown(
    df: pd.DataFrame,
    cash_summary: dict,
    fx_multiplier: float,
    usd_try_rate: float,
    asset_metadata: dict,
) -> dict:
    """Compute Asset Class and Currency (USD vs TRY) exposure DataFrames in display currency."""
    raw_fx = _finite_float(usd_try_rate)
    fx = raw_fx if (raw_fx is not None and raw_fx > 0) else DEFAULT_USD_TRY_FALLBACK
    raw_mult = _finite_float(fx_multiplier)
    fx_mult = raw_mult if (raw_mult is not None and raw_mult > 0) else 1.0
    class_totals: dict[str, float] = {}
    curr_totals: dict[str, float] = {"USD": 0.0, "TRY": 0.0}

    asset_metadata = asset_metadata or {}
    if df is not None and not df.empty:
        open_df = df[df["Current Value"] > 0]
        for _, row in open_df.iterrows():
            tkr = str(row["Ticker"])
            val = float(row["Current Value"])
            meta_entry = asset_metadata.get(tkr) if isinstance(asset_metadata, dict) else None
            meta_entry = meta_entry if isinstance(meta_entry, dict) else {}
            raw_cls = row.get("Asset Class")
            if raw_cls is None or pd.isna(raw_cls) or not str(raw_cls).strip() or str(raw_cls).strip().lower() == "none":
                fallback_cls = meta_entry.get("asset_class")
                a_cls = (
                    str(fallback_cls).strip()
                    if fallback_cls is not None and not pd.isna(fallback_cls) and str(fallback_cls).strip()
                    else "Other"
                )
            else:
                a_cls = str(raw_cls).strip() or "Other"
            class_totals[a_cls] = class_totals.get(a_cls, 0.0) + val

            raw_ccy = meta_entry.get("native_currency")
            if raw_ccy is None or pd.isna(raw_ccy) or not str(raw_ccy).strip() or str(raw_ccy).strip().lower() in ("none", "multi"):
                native_ccy = "USD"
            else:
                native_ccy = str(raw_ccy).strip().upper()
            if native_ccy not in curr_totals:
                curr_totals[native_ccy] = 0.0
            curr_totals[native_ccy] += val

    usd_cash_disp = float(cash_summary.get("usd_cash", 0.0)) * fx_mult
    try_cash_disp = (float(cash_summary.get("try_cash", 0.0)) / fx) * fx_mult
    total_cash_disp = usd_cash_disp + try_cash_disp

    if total_cash_disp > 1e-4:
        class_totals["Cash"] = class_totals.get("Cash", 0.0) + total_cash_disp
        eff_usd_cash = usd_cash_disp
        eff_try_cash = try_cash_disp
    else:
        if usd_cash_disp < 0.0 and try_cash_disp > 0.0:
            eff_try_cash = try_cash_disp
            eff_usd_cash = -try_cash_disp
        elif try_cash_disp < 0.0 and usd_cash_disp > 0.0:
            eff_usd_cash = usd_cash_disp
            eff_try_cash = -usd_cash_disp
        else:
            eff_usd_cash = 0.0
            eff_try_cash = 0.0

    curr_totals["USD"] += eff_usd_cash
    curr_totals["TRY"] += eff_try_cash
    if curr_totals["USD"] < 0.0:
        curr_totals["TRY"] = max(0.0, curr_totals["TRY"] + curr_totals["USD"])
        curr_totals["USD"] = 0.0
    elif curr_totals["TRY"] < 0.0:
        curr_totals["USD"] = max(0.0, curr_totals["USD"] + curr_totals["TRY"])
        curr_totals["TRY"] = 0.0

    total_class_val = sum(v for v in class_totals.values() if v > 1e-4)
    class_rows = [
        {
            "Asset Class": k,
            "Value": round(v, 2),
            "Weight (%)": round((v / total_class_val) * 100.0, 2)
            if total_class_val > 0
            else 0.0,
        }
        for k, v in sorted(class_totals.items(), key=lambda kv: -kv[1])
        if v > 1e-4
    ]

    total_curr_val = sum(v for v in curr_totals.values() if v > 1e-4)
    curr_rows = [
        {
            "Currency": k,
            "Value": round(v, 2),
            "Weight (%)": round((v / total_curr_val) * 100.0, 2)
            if total_curr_val > 0
            else 0.0,
        }
        for k, v in curr_totals.items()
        if v > 1e-4
    ]

    return {
        "asset_class_df": pd.DataFrame(class_rows),
        "currency_df": pd.DataFrame(curr_rows),
    }


def compute_rebalance_plan(
    asset_class_values: dict[str, float],
    target_weights_pct: dict[str, float],
    new_cash_amount: float = 0.0,
    buy_only: bool = False,
    drift_threshold_pct: float = 1.0,
    min_trade_amount: float | None = None,
) -> dict:
    """Compute target allocation drift and buy/sell or buy-only cash deployment trades."""
    all_classes = list(
        dict.fromkeys(list(asset_class_values.keys()) + list(target_weights_pct.keys()))
    )
    current_vals = {
        c: max(0.0, _finite_float(asset_class_values.get(c, 0.0)) or 0.0)
        for c in all_classes
    }
    target_pcts = {
        c: max(0.0, _finite_float(target_weights_pct.get(c, 0.0)) or 0.0)
        for c in all_classes
    }

    current_total = sum(current_vals.values())
    raw_cash = _finite_float(new_cash_amount)
    if raw_cash is None:
        raw_cash = 0.0
    eff_drift_thr = max(0.0, _finite_float(drift_threshold_pct) or 0.0)

    warning: str | None = None
    target_sum_pct = sum(target_pcts.values())
    norm_factor = (100.0 / target_sum_pct) if target_sum_pct > 1e-9 else 0.0

    if buy_only and raw_cash < -1e-4:
        cash_in = 0.0
        target_total = current_total
        warning = "Negative cash withdrawal is not supported in Buy-Only mode."
    elif raw_cash < -1e-4:
        cash_in = raw_cash
        if current_total + raw_cash < 0.0:
            target_total = 0.0
            warning = "Withdrawal exceeds current portfolio value."
        else:
            target_total = current_total + raw_cash
    else:
        cash_in = raw_cash
        target_total = current_total + cash_in

    min_opt = _finite_float(min_trade_amount)
    eff_min_trade = (
        min_opt
        if (min_opt is not None and min_opt > 0)
        else max(0.50, target_total * 0.0005)
    )

    if target_sum_pct <= 1e-9:
        warning = "Target weights sum to 0%; no rebalance trades generated."
        target_vals = dict(current_vals)
        deltas = {c: 0.0 for c in all_classes}
    else:
        target_vals = {
            c: target_total * ((target_pcts[c] * norm_factor) / 100.0)
            for c in all_classes
        }
        if buy_only:
            if cash_in <= 1e-4:
                deltas = {c: 0.0 for c in all_classes}
            else:
                def _post_drift(cls_name: str) -> float:
                    eff_p = (target_pcts[cls_name] * norm_factor)
                    return (
                        ((current_vals[cls_name] / target_total) * 100.0) - eff_p
                        if target_total > 0
                        else 0.0
                    )

                underweight = {
                    c: max(0.0, target_vals[c] - current_vals[c])
                    for c in all_classes
                    if abs(_post_drift(c)) >= eff_drift_thr
                }
                sum_under = sum(underweight.values())
                if sum_under > 1e-6:
                    alloc_scale = min(1.0, cash_in / sum_under)
                    deltas = {
                        c: (underweight[c] * alloc_scale)
                        if c in underweight
                        else 0.0
                        for c in all_classes
                    }
                else:
                    deltas = {c: 0.0 for c in all_classes}
        else:
            deltas = {c: target_vals[c] - current_vals[c] for c in all_classes}

    rows = []
    for c in all_classes:
        cur_v = current_vals[c]
        cur_pct = (cur_v / current_total * 100.0) if current_total > 0 else 0.0
        eff_tgt_pct = (target_pcts[c] * norm_factor) if target_sum_pct > 1e-9 else 0.0
        tgt_v = target_vals[c]
        drift_pct = cur_pct - eff_tgt_pct
        action_drift_pct = (
            ((cur_v / target_total * 100.0) - eff_tgt_pct)
            if (abs(cash_in) > 1e-4 and target_total > 0 and target_sum_pct > 1e-9)
            else drift_pct
        )
        delta = deltas[c]

        if target_sum_pct <= 1e-9:
            action = "ON TARGET"
        elif not buy_only and cash_in < -1e-4 and target_total <= 1e-6:
            action = "SELL" if delta < -eff_min_trade else "ON TARGET"
        elif buy_only:
            action = (
                "BUY"
                if (delta > eff_min_trade and abs(action_drift_pct) >= eff_drift_thr)
                else "ON TARGET"
            )
        else:
            if delta > eff_min_trade and abs(action_drift_pct) >= eff_drift_thr:
                action = "BUY"
            elif delta < -eff_min_trade and abs(action_drift_pct) >= eff_drift_thr:
                action = "SELL"
            else:
                action = "ON TARGET"

        delta_out = 0.0 if action == "ON TARGET" else round(delta, 2)
        rows.append(
            {
                "Asset Class": c,
                "Current Value": round(cur_v, 2),
                "Current (%)": round(cur_pct, 2),
                "Target (%)": round(eff_tgt_pct, 2),
                "Target Value": round(tgt_v, 2),
                "Drift (%)": round(drift_pct, 2),
                "Trade Delta": delta_out,
                "Action": action,
            }
        )

    rows.sort(key=lambda r: (-r["Target (%)"], -r["Current Value"]))
    undeployed_cash = 0.0
    if buy_only and cash_in > 1e-4:
        deployed_cash = sum(r["Trade Delta"] for r in rows if r["Action"] == "BUY")
        undeployed_cash = round(max(0.0, cash_in - deployed_cash), 2)
        if undeployed_cash > eff_min_trade and not warning:
            warning = (
                f"Buy-Only mode left {undeployed_cash:,.2f} undeployed because remaining classes "
                f"are within drift threshold or overweight."
            )
    result = {
        "rows": rows,
        "current_total": round(current_total, 2),
        "target_total": round(target_total, 2),
        "target_sum_pct": round(target_sum_pct, 2),
        "undeployed_cash": undeployed_cash,
    }
    if warning:
        result["warning"] = warning
    return result
