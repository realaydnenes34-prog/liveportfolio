import copy
import pandas as pd

from config.settings import DEFAULT_USD_TRY_FALLBACK


def compute_cash_balances(cash_ledger: list[dict], usd_try_rate: float) -> dict:
    """Compute USD, TRY, and consolidated USD cash balances from cash ledger entries."""
    fx = (
        float(usd_try_rate)
        if usd_try_rate and usd_try_rate > 0
        else DEFAULT_USD_TRY_FALLBACK
    )
    usd_cash = 0.0
    try_cash = 0.0
    total_deposits_usd = 0.0
    total_withdrawals_usd = 0.0
    total_interest_usd = 0.0

    for entry in cash_ledger or []:
        if not isinstance(entry, dict):
            continue
        c_type = str(entry.get("Type", "DEPOSIT")).strip().upper()
        currency = str(entry.get("Currency", "USD")).strip().upper()
        try:
            amt = abs(float(entry.get("Amount", 0.0)))
        except (TypeError, ValueError):
            continue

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

    total_cash_usd = usd_cash + (try_cash / fx)
    net_cash_flow_usd = total_deposits_usd + total_interest_usd - total_withdrawals_usd
    return {
        "usd_cash": round(usd_cash, 2),
        "try_cash": round(try_cash, 2),
        "total_cash_usd": round(total_cash_usd, 2),
        "total_deposits_usd": round(total_deposits_usd, 2),
        "total_withdrawals_usd": round(total_withdrawals_usd, 2),
        "total_interest_usd": round(total_interest_usd, 2),
        "net_cash_flow_usd": round(net_cash_flow_usd, 2),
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
    ccy = "TRY" if str(input_currency or "USD").strip().upper() == "TRY" else "USD"
    date_str = str((tx_payload or {}).get("Date", "")).strip()

    try:
        gross = abs(float(gross_input or 0.0))
    except (TypeError, ValueError):
        gross = 0.0
    try:
        fee = max(0.0, float(fee_input or 0.0))
    except (TypeError, ValueError):
        fee = 0.0

    if action == "BUY":
        c_type = "WITHDRAWAL"
        amt = round(gross + fee, 2)
        note = f"Auto: BUY {tkr}"
    elif action == "SELL":
        c_type = "DEPOSIT"
        amt = round(max(0.0, gross - fee), 2)
        note = f"Auto: SELL {tkr}"
    elif action == "DIVIDEND":
        c_type = "INTEREST"
        amt = round(max(0.0, gross - fee), 2)
        note = f"Auto: DIVIDEND {tkr}"
    else:
        return None

    if amt <= 0 or not date_str:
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
        try_amt_raw = upd.get("TRY_Amount")
        has_try_amt = False
        try_amt_val = 0.0
        if try_amt_raw is not None:
            try:
                try_amt_val = abs(float(try_amt_raw))
                has_try_amt = try_amt_val > 0
            except (TypeError, ValueError):
                has_try_amt = False

        if existing_ccy == "TRY" and has_try_amt:
            ccy = "TRY"
            gross_inp = try_amt_val
            try:
                fee_inp = abs(float(upd.get("Fee_TRY", 0.0) or 0.0))
            except (TypeError, ValueError):
                fee_inp = 0.0
        else:
            ccy = "USD"
            try:
                fee_inp = abs(float(upd.get("Fee", 0.0) or 0.0))
            except (TypeError, ValueError):
                fee_inp = 0.0
            if act == "BUY":
                raw_g = upd.get("Gross_Amount", upd.get("Total_Cost", 0.0))
            elif act == "SELL":
                raw_g = upd.get("Gross_Proceeds", 0.0)
            elif act == "DIVIDEND":
                raw_g = upd.get("Dividend", 0.0)
            else:
                raw_g = 0.0
            try:
                gross_inp = abs(float(raw_g or 0.0))
            except (TypeError, ValueError):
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
    fx = (
        float(usd_try_rate)
        if usd_try_rate and usd_try_rate > 0
        else DEFAULT_USD_TRY_FALLBACK
    )
    class_totals: dict[str, float] = {}
    curr_totals: dict[str, float] = {"USD": 0.0, "TRY": 0.0}

    if df is not None and not df.empty:
        open_df = df[df["Current Value"] > 0]
        for _, row in open_df.iterrows():
            tkr = str(row["Ticker"])
            val = float(row["Current Value"])
            a_cls = str(
                row.get(
                    "Asset Class",
                    asset_metadata.get(tkr, {}).get("asset_class", "Other"),
                )
            )
            class_totals[a_cls] = class_totals.get(a_cls, 0.0) + val

            native_ccy = str(
                asset_metadata.get(tkr, {}).get("native_currency", "USD") or "USD"
            ).upper()
            if native_ccy not in curr_totals:
                curr_totals[native_ccy] = 0.0
            curr_totals[native_ccy] += val

    usd_cash_disp = float(cash_summary.get("usd_cash", 0.0)) * fx_multiplier
    try_cash_disp = (float(cash_summary.get("try_cash", 0.0)) / fx) * fx_multiplier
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
) -> dict:
    """Compute target allocation drift and buy/sell or buy-only cash deployment trades."""
    all_classes = list(
        dict.fromkeys(list(asset_class_values.keys()) + list(target_weights_pct.keys()))
    )
    current_vals = {c: max(0.0, float(asset_class_values.get(c, 0.0))) for c in all_classes}
    target_pcts = {c: max(0.0, float(target_weights_pct.get(c, 0.0))) for c in all_classes}

    current_total = sum(current_vals.values())
    cash_in = max(0.0, float(new_cash_amount or 0.0))
    target_total = current_total + cash_in
    target_sum_pct = sum(target_pcts.values())

    norm_factor = (100.0 / target_sum_pct) if target_sum_pct > 0 else 0.0

    target_vals = {
        c: target_total * ((target_pcts[c] * norm_factor) / 100.0) for c in all_classes
    }

    if buy_only:
        if cash_in <= 1e-4:
            deltas = {c: 0.0 for c in all_classes}
        else:
            underweight = {
                c: max(0.0, target_vals[c] - current_vals[c]) for c in all_classes
            }
            sum_under = sum(underweight.values())
            if sum_under > 1e-6:
                deltas = {
                    c: cash_in * (underweight[c] / sum_under) for c in all_classes
                }
            elif target_sum_pct > 0:
                deltas = {
                    c: cash_in * ((target_pcts[c] * norm_factor) / 100.0)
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
        eff_tgt_pct = (target_pcts[c] * norm_factor) if target_sum_pct > 0 else 0.0
        tgt_v = target_vals[c]
        drift_pct = cur_pct - eff_tgt_pct
        action_drift_pct = (
            ((cur_v / target_total * 100.0) - eff_tgt_pct)
            if (cash_in > 1e-4 and target_total > 0)
            else drift_pct
        )
        delta = deltas[c]

        if buy_only:
            action = "BUY" if delta > 0.50 else "ON TARGET"
        else:
            if delta > 0.50 and abs(action_drift_pct) >= drift_threshold_pct:
                action = "BUY"
            elif delta < -0.50 and abs(action_drift_pct) >= drift_threshold_pct:
                action = "SELL"
            else:
                action = "ON TARGET"

        rows.append(
            {
                "Asset Class": c,
                "Current Value": round(cur_v, 2),
                "Current (%)": round(cur_pct, 2),
                "Target (%)": round(eff_tgt_pct, 2),
                "Target Value": round(tgt_v, 2),
                "Drift (%)": round(drift_pct, 2),
                "Trade Delta": round(delta, 2),
                "Action": action,
            }
        )

    rows.sort(key=lambda r: (-r["Target (%)"], -r["Current Value"]))
    return {
        "rows": rows,
        "current_total": round(current_total, 2),
        "target_total": round(target_total, 2),
        "target_sum_pct": round(target_sum_pct, 2),
    }
