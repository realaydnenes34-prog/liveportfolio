import copy
import csv
from datetime import datetime, timezone
import io
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import tempfile

from config.settings import ASSET_METADATA, DEFAULT_WATCHLIST
from core.accounting import sell_qty_tolerance, sort_raw_transactions

logger = logging.getLogger(__name__)

DEFAULT_STORE_PATH = Path(__file__).resolve().parent / "portfolio_data.json"

DEFAULT_TARGET_ALLOCATION = {
    "US ETF": 50.0,
    "BIST Equity": 20.0,
    "Commodity": 15.0,
    "TEFAS Fund": 10.0,
    "Cash": 5.0,
}

VALID_ACTIONS = {"BUY", "SELL", "DRIP", "DIVIDEND", "SPLIT"}
VALID_CASH_TYPES = {"DEPOSIT", "WITHDRAWAL", "INTEREST"}
VALID_CURRENCIES = {"USD", "TRY"}


def _default_store() -> dict:
    return {
        "schema_version": 2,
        "transactions": {},
        "cash_ledger": [],
        "target_allocation": dict(DEFAULT_TARGET_ALLOCATION),
        "watchlist": [dict(item) for item in DEFAULT_WATCHLIST],
        "manual_prices": {},
        "asset_overrides": {},
    }


def _normalize_watchlist(raw_wl) -> list[dict]:
    cleaned: list[dict] = []
    seen: set[str] = set()
    for item in raw_wl or []:
        if not isinstance(item, dict):
            continue
        tkr = str(item.get("ticker", "")).strip().upper()
        if not tkr or tkr in seen:
            continue
        seen.add(tkr)
        t_buy = item.get("target_buy")
        t_sell = item.get("target_sell")
        try:
            t_buy_f = _strict_float_no_bool(t_buy) if t_buy is not None else None
            t_buy_val = t_buy_f if (t_buy_f is not None and math.isfinite(t_buy_f) and t_buy_f > 0) else None
        except (TypeError, ValueError):
            t_buy_val = None
        try:
            t_sell_f = _strict_float_no_bool(t_sell) if t_sell is not None else None
            t_sell_val = t_sell_f if (t_sell_f is not None and math.isfinite(t_sell_f) and t_sell_f > 0) else None
        except (TypeError, ValueError):
            t_sell_val = None
        cleaned.append(
            {
                "ticker": tkr,
                "name": str(item.get("name") or tkr).strip(),
                "asset_class": str(item.get("asset_class") or "US Equity").strip(),
                "target_buy": t_buy_val,
                "target_sell": t_sell_val,
            }
        )
    return cleaned


def default_manual_price_currency(
    ticker: str, asset_overrides: dict | None = None
) -> str:
    """Return canonical default manual price currency aligned across store and UI."""
    tkr = str(ticker or "").strip().upper()
    meta = resolve_ticker_meta(tkr, asset_overrides) if tkr else {}
    native = str(meta.get("native_currency", "") or "").strip().upper()
    if native in VALID_CURRENCIES:
        return native
    if tkr.endswith(".IS") or meta.get("asset_class") == "TEFAS Fund":
        return "TRY"
    return "USD"


def _normalize_manual_prices(
    raw_mp, asset_overrides: dict | None = None
) -> dict[str, dict]:
    cleaned: dict[str, dict] = {}
    if not isinstance(raw_mp, dict):
        return cleaned
    for k, v in raw_mp.items():
        tkr = str(k or "").strip().upper()
        if not tkr or not isinstance(v, dict):
            continue
        raw_price = v.get("price", v.get("Price", 0.0))
        try:
            price = _strict_float_no_bool(raw_price)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(price) or price <= 0:
            continue
        def_ccy = default_manual_price_currency(tkr, asset_overrides)
        raw_ccy = v.get("currency", v.get("Currency"))
        ccy = str(raw_ccy or "").strip().upper()
        if ccy not in VALID_CURRENCIES:
            ccy = def_ccy
        raw_upd = v.get("updated_at", v.get("Updated", ""))
        cleaned[tkr] = {
            "price": round(price, 6),
            "currency": ccy,
            "updated_at": str(raw_upd or "").strip(),
        }
    return cleaned


def _normalize_asset_overrides(raw_ov) -> dict[str, dict]:
    cleaned: dict[str, dict] = {}
    if not isinstance(raw_ov, dict):
        return cleaned
    for k, v in raw_ov.items():
        tkr = str(k or "").strip().upper()
        if not tkr or not isinstance(v, dict):
            continue
        short = str(v.get("short") or tkr.split(".")[0]).strip()
        name = str(v.get("name") or f"{short} • {tkr}").strip()
        default_cls = "BIST Equity" if tkr.endswith(".IS") else ("Commodity" if tkr == "GC=F" else "US Equity")
        a_cls = str(v.get("asset_class") or default_cls).strip()
        default_ccy = "TRY" if (tkr.endswith(".IS") or a_cls == "TEFAS Fund") else "USD"
        ccy = str(v.get("native_currency") or default_ccy).strip().upper()
        if ccy not in VALID_CURRENCIES:
            ccy = default_ccy
        entry = {
            "name": name,
            "short": short,
            "asset_class": a_cls,
            "native_currency": ccy,
            "is_manual": bool(v.get("is_manual", a_cls == "TEFAS Fund")),
        }
        if v.get("_auto_from_manual_price"):
            entry["_auto_from_manual_price"] = True
        if "_prev_is_manual" in v:
            entry["_prev_is_manual"] = bool(v["_prev_is_manual"])
        cleaned[tkr] = entry
    return cleaned


def normalize_store_data(raw: dict | None, *, strict: bool = False) -> dict:
    """Normalize a loaded/imported store dict into Schema v2 (compatible with v1)."""
    if strict:
        validated, errs = validate_store_data(raw)
        if errs or validated is None:
            raise ValueError("; ".join(errs) or "Invalid store data.")
        return validated

    base = _default_store()
    if not isinstance(raw, dict):
        return base

    sv = raw.get("schema_version")
    if isinstance(sv, int) and not isinstance(sv, bool) and sv > 0:
        base["schema_version"] = sv

    txs = raw.get("transactions")
    if isinstance(txs, dict):
        cleaned_txs: dict[str, list] = {}
        for k, v in txs.items():
            tkr = str(k).strip().upper()
            if tkr and isinstance(v, list):
                if tkr in cleaned_txs:
                    cleaned_txs[tkr].extend(copy.deepcopy(v))
                else:
                    cleaned_txs[tkr] = copy.deepcopy(v)
        base["transactions"] = cleaned_txs

    cash = raw.get("cash_ledger")
    if isinstance(cash, list):
        base["cash_ledger"] = copy.deepcopy(cash)

    targets = raw.get("target_allocation")
    if isinstance(targets, dict) and targets:
        cleaned_targets = {}
        for k, v in targets.items():
            try:
                fv = _strict_float_no_bool(v)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(fv) or fv < 0:
                continue
            cleaned_targets[str(k)] = min(100.0, fv)
        if cleaned_targets:
            base["target_allocation"] = cleaned_targets

    if "watchlist" in raw and isinstance(raw.get("watchlist"), list):
        base["watchlist"] = _normalize_watchlist(raw["watchlist"])

    if isinstance(raw.get("asset_overrides"), dict):
        base["asset_overrides"] = _normalize_asset_overrides(raw["asset_overrides"])

    if isinstance(raw.get("manual_prices"), dict):
        base["manual_prices"] = _normalize_manual_prices(
            raw["manual_prices"], asset_overrides=base["asset_overrides"]
        )

    return base


def resolve_ticker_meta(
    ticker: str, asset_overrides: dict | None = None
) -> dict:
    """Resolve display metadata for known, overridden, or dynamically added tickers."""
    tkr = str(ticker or "").strip().upper()
    base_meta = ASSET_METADATA.get(tkr)
    override = (asset_overrides or {}).get(tkr)

    if isinstance(override, dict):
        default_cls = (
            "BIST Equity"
            if tkr.endswith(".IS")
            else ("Commodity" if tkr == "GC=F" else "US Equity")
        )
        short = str(
            override.get("short")
            or (base_meta["short"] if base_meta else tkr.split(".")[0])
        ).strip()
        name = str(
            override.get("name")
            or (base_meta["name"] if base_meta else f"{short} • {tkr}")
        ).strip()
        a_cls = str(
            override.get("asset_class")
            or (base_meta["asset_class"] if base_meta else default_cls)
        ).strip()
        default_ccy = "TRY" if (tkr.endswith(".IS") or a_cls == "TEFAS Fund") else "USD"
        ccy = str(
            override.get("native_currency")
            or (base_meta["native_currency"] if base_meta else default_ccy)
        ).strip().upper()
        if ccy not in VALID_CURRENCIES:
            ccy = default_ccy
        return {
            "name": name,
            "short": short,
            "asset_class": a_cls,
            "native_currency": ccy,
            "is_manual": bool(override.get("is_manual", a_cls == "TEFAS Fund")),
        }

    if base_meta:
        out = dict(base_meta)
        out.setdefault("is_manual", out.get("asset_class") in ("TEFAS Fund", "Cash Yield"))
        return out

    if tkr.endswith(".IS"):
        short = tkr[:-3] or tkr
        return {
            "name": f"{short} • {tkr}",
            "short": short,
            "asset_class": "BIST Equity",
            "native_currency": "TRY",
            "is_manual": False,
        }

    return {
        "name": tkr,
        "short": tkr,
        "asset_class": "US Equity",
        "native_currency": "USD",
        "is_manual": False,
    }


def build_merged_asset_metadata(store_data: dict | None = None) -> dict[str, dict]:
    """Merge static ASSET_METADATA with overrides and dynamic tickers from store_data."""
    merged = {k: resolve_ticker_meta(k) for k in ASSET_METADATA}
    if not isinstance(store_data, dict):
        return merged

    overrides = store_data.get("asset_overrides") or {}
    candidate_tickers = set(overrides.keys())
    candidate_tickers.update((store_data.get("transactions") or {}).keys())
    candidate_tickers.update((store_data.get("manual_prices") or {}).keys())

    for tkr in candidate_tickers:
        clean_tkr = str(tkr or "").strip().upper()
        if clean_tkr:
            merged[clean_tkr] = resolve_ticker_meta(clean_tkr, overrides)
    return merged


def build_merged_asset_names(store_data: dict | None = None) -> dict[str, str]:
    """Return mapping of ticker -> display name across static and store-defined assets."""
    return {
        k: v["name"] for k, v in build_merged_asset_metadata(store_data).items()
    }


def backup_corrupt_file(path: Path | str) -> Path | None:
    """Copy a corrupted store file to a timestamped .corrupt.<ts> backup without overwriting."""
    p = Path(path)
    if not p.exists():
        return None
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    suffix = p.suffix or ".json"
    candidate = p.with_name(f"{p.stem}.corrupt.{ts}{suffix}")
    counter = 1
    while candidate.exists():
        candidate = p.with_name(f"{p.stem}.corrupt.{ts}_{counter}{suffix}")
        counter += 1
    try:
        shutil.copy2(p, candidate)
        return candidate
    except OSError as exc:
        logger.warning("Failed to back up corrupted file %s: %s", p, exc)
        return None


def load_portfolio_store_safe(
    path: Path | str = DEFAULT_STORE_PATH,
) -> tuple[dict, str | None, Path | None]:
    """Load portfolio store JSON safely; back up corrupt files and return (store, error_msg, backup_path)."""
    p = Path(path)
    if not p.exists():
        return _default_store(), None, None
    try:
        with p.open("r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict):
            raise ValueError("Top-level portfolio JSON must be an object.")
        return normalize_store_data(raw), None, None
    except (json.JSONDecodeError, UnicodeDecodeError, OSError, ValueError) as exc:
        backup_path = backup_corrupt_file(p)
        logger.error("Failed to load portfolio store %s: %s", p, exc)
        if backup_path is not None:
            msg = (
                f"Corrupted portfolio file '{p.name}' ({exc}). "
                f"Original backed up to '{backup_path.name}'."
            )
        else:
            msg = f"Corrupted portfolio file '{p.name}' ({exc})."
        return _default_store(), msg, backup_path


def load_portfolio_store(path: Path | str = DEFAULT_STORE_PATH) -> dict:
    """Load portfolio store JSON from disk with safe schema normalization."""
    store, _err, _bkp = load_portfolio_store_safe(path)
    return store


def save_portfolio_store(
    store_data: dict, path: Path | str = DEFAULT_STORE_PATH
) -> tuple[bool, str]:
    """Atomically write portfolio store JSON to disk; return (ok, message)."""
    p = Path(path)
    normalized = normalize_store_data(store_data)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(p.parent), prefix=".tmp_store_", suffix=".json"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(normalized, fh, indent=2, ensure_ascii=False)
                fh.write("\n")
            os.replace(tmp_name, p)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        return True, f"Saved to {p.name}"
    except (OSError, PermissionError, TypeError, ValueError) as exc:
        return False, f"Disk save unavailable ({exc}); active in session memory."


def _strict_float_no_bool(val) -> float:
    """Parse val as float, raising TypeError for booleans or None."""
    if val is None or isinstance(val, bool):
        raise TypeError("Boolean or None is not a valid number.")
    return float(val)


def _is_strict_iso_date(date_str: str) -> bool:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str):
        return False
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def validate_transaction_entry(
    ticker: str, tx: dict, available_qty: float | None = None
) -> list[str]:
    """Validate a single transaction dict; returns list of error strings."""
    errs = []
    tkr = str(ticker or "").strip().upper()
    if not tkr:
        errs.append("Ticker symbol is required.")

    date_str = str(tx.get("Date", "")).strip()
    if not _is_strict_iso_date(date_str):
        errs.append(f"Invalid Date '{date_str}' (expected YYYY-MM-DD).")

    action = str(tx.get("Action", "")).strip().upper()
    if action not in VALID_ACTIONS:
        errs.append(f"Invalid Action '{action}' (expected BUY, SELL, DRIP, DIVIDEND, or SPLIT).")

    try:
        qty = _strict_float_no_bool(tx.get("Quantity", 0.0))
        if not math.isfinite(qty) or qty < 0:
            errs.append("Quantity must be a non-negative finite number.")
    except (TypeError, ValueError):
        errs.append("Quantity must be numeric.")
        qty = 0.0

    try:
        raw_fee = tx.get("Fee", 0.0)
        fee = 0.0 if raw_fee is None else _strict_float_no_bool(raw_fee)
        if not math.isfinite(fee) or fee < 0:
            errs.append("Fee must be a non-negative finite number.")
    except (TypeError, ValueError):
        errs.append("Fee must be numeric.")

    if action == "BUY":
        if qty <= 0:
            errs.append("BUY requires Quantity > 0.")
        gross = tx.get("Gross_Amount", tx.get("Total_Cost"))
        try:
            g_val = _strict_float_no_bool(gross)
            if not math.isfinite(g_val) or g_val <= 0:
                errs.append("BUY requires Gross_Amount > 0.")
        except (TypeError, ValueError):
            errs.append("BUY requires numeric Gross_Amount.")
    elif action == "SELL":
        if qty <= 0:
            errs.append("SELL requires Quantity > 0.")
        if available_qty is not None and math.isfinite(qty):
            avail_f = float(available_qty)
            tol = sell_qty_tolerance(avail_f)
            if avail_f <= 1e-9 or qty > avail_f + tol:
                errs.append(
                    f"SELL quantity ({qty:.6f}) exceeds available holdings ({avail_f:.6f})."
                )
        try:
            gp_val = _strict_float_no_bool(tx.get("Gross_Proceeds", -1.0))
            if not math.isfinite(gp_val) or gp_val < 0:
                errs.append("SELL requires Gross_Proceeds >= 0.")
        except (TypeError, ValueError):
            errs.append("SELL requires numeric Gross_Proceeds.")
    elif action == "DRIP":
        if qty <= 0:
            errs.append("DRIP requires Quantity > 0.")
        try:
            dv = _strict_float_no_bool(tx.get("Dividend", -1.0))
            if not math.isfinite(dv) or dv < 0:
                errs.append("DRIP requires Dividend >= 0.")
        except (TypeError, ValueError):
            errs.append("DRIP requires numeric Dividend.")
    elif action == "DIVIDEND":
        try:
            dv = _strict_float_no_bool(tx.get("Dividend", -1.0))
            if not math.isfinite(dv) or dv < 0:
                errs.append("DIVIDEND requires Dividend >= 0.")
        except (TypeError, ValueError):
            errs.append("DIVIDEND requires numeric Dividend.")
    elif action == "SPLIT":
        raw_ratio = tx.get("Ratio")
        try:
            r_val = _strict_float_no_bool(raw_ratio)
            if not math.isfinite(r_val) or r_val <= 0:
                errs.append("SPLIT requires Ratio > 0.")
        except (TypeError, ValueError):
            errs.append("SPLIT requires numeric Ratio.")

    if "TRY_Amount" in tx and tx["TRY_Amount"] is not None:
        try:
            t_val = _strict_float_no_bool(tx["TRY_Amount"])
            if not math.isfinite(t_val):
                errs.append("TRY_Amount must be a finite number.")
        except (TypeError, ValueError):
            errs.append("TRY_Amount must be numeric.")

    if "Fee_TRY" in tx and tx["Fee_TRY"] is not None:
        try:
            ft_val = _strict_float_no_bool(tx["Fee_TRY"])
            if not math.isfinite(ft_val) or ft_val < 0:
                errs.append("Fee_TRY must be a non-negative finite number.")
        except (TypeError, ValueError):
            errs.append("Fee_TRY must be numeric.")

    if "Seq" in tx and tx["Seq"] is not None:
        try:
            s_val = _strict_float_no_bool(tx["Seq"])
            if not math.isfinite(s_val):
                errs.append("Seq must be a finite number.")
        except (TypeError, ValueError):
            errs.append("Seq must be numeric.")

    return errs


def validate_ticker_ledger_sequence(ticker: str, raw_txs: list[dict]) -> list[str]:
    """Validate all transactions for a ticker and verify chronological non-oversell consistency."""
    tkr = str(ticker or "").strip().upper()
    if not raw_txs:
        return []

    errs: list[str] = []
    for idx, tx in enumerate(raw_txs):
        row_errs = validate_transaction_entry(tkr, tx)
        for err in row_errs:
            errs.append(f"Entry #{idx + 1}: {err}")
    if errs:
        return errs

    running_qty = 0.0
    for tx in sort_raw_transactions(raw_txs):
        action = str(tx.get("Action", "BUY")).strip().upper()
        qty = abs(float(tx.get("Quantity", 0.0)))
        if action in ("BUY", "DRIP"):
            running_qty += qty
        elif action == "SPLIT":
            if running_qty <= 1e-9:
                errs.append(
                    f"SPLIT on {tx['Date']} requires existing holdings > 0."
                )
            else:
                running_qty *= float(tx.get("Ratio", 1.0))
        elif action == "SELL":
            tol = sell_qty_tolerance(running_qty)
            if running_qty <= 1e-9 or qty > running_qty + tol:
                errs.append(
                    f"SELL {qty:.6f} on {tx['Date']} exceeds available holdings ({running_qty:.6f})."
                )
            running_qty -= qty
            if running_qty <= 1e-9 or abs(running_qty) <= tol:
                running_qty = 0.0

    return errs


def validate_merged_transactions(existing: dict, incoming: dict) -> dict[str, list[str]]:
    """Validate incoming transactions combined with existing ledger per ticker."""
    errors_by_ticker: dict[str, list[str]] = {}
    for ticker, new_txs in (incoming or {}).items():
        tkr = str(ticker or "").strip().upper()
        if not tkr or not isinstance(new_txs, list) or not new_txs:
            continue
        combined = list((existing or {}).get(tkr, [])) + list(new_txs)
        errs = validate_ticker_ledger_sequence(tkr, combined)
        if errs:
            errors_by_ticker[tkr] = errs
    return errors_by_ticker


def _tx_fingerprint(ticker: str, tx: dict) -> tuple:
    action = str(tx.get("Action", "BUY")).strip().upper()
    raw_q = tx.get("Quantity", 0.0)
    raw_f = tx.get("Fee", 0.0)
    qty = abs(0.0 if raw_q is None else _strict_float_no_bool(raw_q))
    fee = abs(0.0 if raw_f is None else _strict_float_no_bool(raw_f))
    if action == "BUY":
        if "Gross_Amount" in tx and tx["Gross_Amount"] is not None:
            amt = abs(_strict_float_no_bool(tx["Gross_Amount"]))
        else:
            raw_tc = tx.get("Total_Cost", 0.0)
            tc = abs(0.0 if raw_tc is None else _strict_float_no_bool(raw_tc))
            amt = max(0.0, tc - fee)
    elif action == "SELL":
        raw_gp = tx.get("Gross_Proceeds", 0.0)
        amt = abs(0.0 if raw_gp is None else _strict_float_no_bool(raw_gp))
    elif action == "SPLIT":
        raw_r = tx.get("Ratio", 0.0)
        amt = abs(0.0 if raw_r is None else _strict_float_no_bool(raw_r))
    else:
        raw_d = tx.get("Dividend", 0.0)
        amt = abs(0.0 if raw_d is None else _strict_float_no_bool(raw_d))
    if not (math.isfinite(qty) and math.isfinite(amt) and math.isfinite(fee)):
        raise ValueError("Non-finite numeric value in transaction.")
    return (
        str(ticker or "").strip().upper(),
        str(tx.get("Date", "")).strip(),
        action,
        round(qty, 6),
        round(amt, 4),
        round(fee, 4),
    )


def find_duplicate_transactions(existing: dict, incoming: dict) -> list[str]:
    """Return human-readable warnings for incoming entries matching existing transactions."""
    existing_fps: set[tuple] = set()
    for ticker, txs in (existing or {}).items():
        tkr = str(ticker or "").strip().upper()
        if not tkr or not isinstance(txs, list):
            continue
        for tx in txs:
            try:
                existing_fps.add(_tx_fingerprint(tkr, tx))
            except (TypeError, ValueError):
                continue

    warnings: list[str] = []
    seen_incoming: set[tuple] = set()
    for ticker, txs in (incoming or {}).items():
        tkr = str(ticker or "").strip().upper()
        if not tkr or not isinstance(txs, list):
            continue
        for tx in txs:
            try:
                fp = _tx_fingerprint(tkr, tx)
            except (TypeError, ValueError):
                continue
            if fp in existing_fps:
                warnings.append(
                    f"{tkr} ({fp[1]} {fp[2]}, Qty {fp[3]:g}, Amt {fp[4]:,.4f}) matches an existing transaction."
                )
            elif fp in seen_incoming:
                warnings.append(
                    f"{tkr} ({fp[1]} {fp[2]}, Qty {fp[3]:g}, Amt {fp[4]:,.4f}) appears multiple times in import."
                )
            seen_incoming.add(fp)
    return warnings


def update_transaction_entry(
    transactions: dict,
    ticker: str,
    tx_index: int,
    updated_tx: dict,
) -> tuple[dict, list[str]]:
    """Return updated deep-copied transactions dict after sequence validation."""
    tkr = str(ticker or "").strip().upper()
    if tkr not in transactions or not isinstance(transactions[tkr], list):
        return transactions, [f"Ticker '{tkr}' not found in transactions."]
    if tx_index < 0 or tx_index >= len(transactions[tkr]):
        return transactions, ["Selected transaction index is out of range."]

    candidate = copy.deepcopy(transactions)
    candidate[tkr][tx_index] = copy.deepcopy(updated_tx)
    errs = validate_ticker_ledger_sequence(tkr, candidate[tkr])
    if errs:
        return transactions, errs
    return candidate, []


def delete_transaction_entry(
    transactions: dict,
    ticker: str,
    tx_index: int,
) -> tuple[dict, list[str]]:
    """Return transactions dict with one entry removed if chronological ledger stays valid."""
    tkr = str(ticker or "").strip().upper()
    if tkr not in transactions or not isinstance(transactions[tkr], list):
        return transactions, [f"Ticker '{tkr}' not found in transactions."]
    if tx_index < 0 or tx_index >= len(transactions[tkr]):
        return transactions, ["Selected transaction index is out of range."]

    candidate = copy.deepcopy(transactions)
    candidate[tkr].pop(tx_index)
    if candidate[tkr]:
        errs = validate_ticker_ledger_sequence(tkr, candidate[tkr])
        if errs:
            return transactions, errs
    else:
        del candidate[tkr]
    return candidate, []


def validate_cash_entry(entry: dict) -> list[str]:
    """Validate a single cash ledger entry."""
    errs = []
    if not isinstance(entry, dict):
        return ["Cash entry must be a dict."]

    date_str = str(entry.get("Date", "")).strip()
    if not _is_strict_iso_date(date_str):
        errs.append(f"Invalid Date '{date_str}' (expected YYYY-MM-DD).")

    c_type = str(entry.get("Type", "")).strip().upper()
    if c_type not in VALID_CASH_TYPES:
        errs.append(f"Invalid cash Type '{c_type}' (expected DEPOSIT, WITHDRAWAL, or INTEREST).")

    ccy = str(entry.get("Currency", "")).strip().upper()
    if ccy not in VALID_CURRENCIES:
        errs.append(f"Invalid Currency '{ccy}' (expected USD or TRY).")

    try:
        amt = _strict_float_no_bool(entry.get("Amount", 0.0))
        if not math.isfinite(amt) or amt <= 0:
            errs.append("Amount must be > 0.")
    except (TypeError, ValueError):
        errs.append("Amount must be numeric.")

    return errs


def update_cash_entry(
    cash_ledger: list[dict],
    entry_index: int,
    updated_entry: dict,
) -> tuple[list[dict], list[str]]:
    """Return updated deep-copied cash_ledger after validating entry."""
    if entry_index < 0 or entry_index >= len(cash_ledger):
        return cash_ledger, ["Selected cash entry index is out of range."]
    errs = validate_cash_entry(updated_entry)
    if errs:
        return cash_ledger, errs
    rounded_amt = round(float(updated_entry["Amount"]), 4)
    if not math.isfinite(rounded_amt) or rounded_amt <= 0:
        return cash_ledger, ["Amount must be > 0 after rounding."]
    candidate = copy.deepcopy(cash_ledger)
    clean_entry = copy.deepcopy(updated_entry)
    clean_entry["Date"] = str(clean_entry["Date"]).strip()
    clean_entry["Type"] = str(clean_entry["Type"]).strip().upper()
    clean_entry["Currency"] = str(clean_entry["Currency"]).strip().upper()
    clean_entry["Amount"] = rounded_amt
    candidate[entry_index] = clean_entry
    return candidate, []


def delete_cash_entry(
    cash_ledger: list[dict],
    entry_index: int,
) -> tuple[list[dict], list[str]]:
    """Return deep-copied cash_ledger with entry at entry_index removed."""
    if entry_index < 0 or entry_index >= len(cash_ledger):
        return cash_ledger, ["Selected cash entry index is out of range."]
    candidate = copy.deepcopy(cash_ledger)
    candidate.pop(entry_index)
    return candidate, []


def validate_store_data(raw: dict | None) -> tuple[dict | None, list[str]]:
    """Validate portfolio backup JSON structure, transaction ledgers, and cash ledger entries."""
    if not isinstance(raw, dict):
        return None, ["Backup JSON must be a top-level object."]

    struct_errs: list[str] = []
    if "schema_version" in raw:
        sv = raw.get("schema_version")
        if not isinstance(sv, int) or isinstance(sv, bool) or sv <= 0:
            struct_errs.append("'schema_version' must be a positive integer.")

    raw_txs = raw.get("transactions")
    if "transactions" in raw:
        if not isinstance(raw_txs, dict):
            struct_errs.append("'transactions' must be an object keyed by ticker.")
        else:
            seen_norm_tkrs: dict[str, str] = {}
            for tkr, t_list in raw_txs.items():
                norm_tkr = str(tkr).strip().upper()
                if not norm_tkr:
                    struct_errs.append("transactions contains an empty/whitespace ticker key.")
                elif norm_tkr in seen_norm_tkrs:
                    struct_errs.append(
                        f"transactions contains duplicate ticker keys '{seen_norm_tkrs[norm_tkr]}' and '{tkr}' normalizing to '{norm_tkr}'."
                    )
                else:
                    seen_norm_tkrs[norm_tkr] = str(tkr)
                if not isinstance(t_list, list):
                    struct_errs.append(f"'{tkr}' transactions must be a list.")
                elif any(not isinstance(item, dict) for item in t_list):
                    struct_errs.append(f"'{tkr}' contains non-object transaction entries.")

    if "cash_ledger" in raw:
        raw_cash = raw.get("cash_ledger")
        if not isinstance(raw_cash, list):
            struct_errs.append("'cash_ledger' must be a list.")
        elif any(not isinstance(item, dict) for item in raw_cash):
            struct_errs.append("'cash_ledger' contains non-object entries.")

    for dict_key in ("target_allocation", "manual_prices", "asset_overrides"):
        if dict_key in raw and not isinstance(raw.get(dict_key), dict):
            struct_errs.append(f"'{dict_key}' must be an object.")

    if isinstance(raw.get("target_allocation"), dict):
        for tk, tv in raw["target_allocation"].items():
            try:
                tf = _strict_float_no_bool(tv)
                if not math.isfinite(tf) or tf < 0 or tf > 100.0:
                    struct_errs.append(f"target_allocation['{tk}'] must be a finite number between 0 and 100.")
            except (TypeError, ValueError):
                struct_errs.append(f"target_allocation['{tk}'] must be numeric.")

    if "watchlist" in raw:
        raw_wl = raw.get("watchlist")
        if not isinstance(raw_wl, list):
            struct_errs.append("'watchlist' must be a list.")
        else:
            for wi, w_item in enumerate(raw_wl, start=1):
                if not isinstance(w_item, dict):
                    struct_errs.append(f"watchlist #{wi} must be an object.")
                    continue
                for tgt_key in ("target_buy", "target_sell"):
                    tgt_val = w_item.get(tgt_key)
                    if tgt_val is None:
                        continue
                    try:
                        tf = _strict_float_no_bool(tgt_val)
                        if not math.isfinite(tf) or tf <= 0:
                            struct_errs.append(f"watchlist #{wi} '{tgt_key}' must be a finite number > 0.")
                    except (TypeError, ValueError):
                        struct_errs.append(f"watchlist #{wi} '{tgt_key}' must be numeric.")

    if isinstance(raw.get("manual_prices"), dict):
        for mk, mv in raw["manual_prices"].items():
            if not isinstance(mv, dict):
                struct_errs.append(f"manual_prices['{mk}'] must be an object.")
                continue
            raw_mp = mv.get("price", mv.get("Price"))
            try:
                pf = _strict_float_no_bool(raw_mp)
                if not math.isfinite(pf) or pf <= 0:
                    struct_errs.append(f"manual_prices['{mk}'] price must be a finite number > 0.")
            except (TypeError, ValueError):
                struct_errs.append(f"manual_prices['{mk}'] price must be numeric.")

    if struct_errs:
        return None, struct_errs

    restored = normalize_store_data(raw)
    errs: list[str] = []
    for tkr, txs in restored.get("transactions", {}).items():
        for t_err in validate_ticker_ledger_sequence(tkr, txs):
            errs.append(f"{tkr}: {t_err}")
    for idx, entry in enumerate(restored.get("cash_ledger", []), start=1):
        for c_err in validate_cash_entry(entry):
            errs.append(f"Cash #{idx}: {c_err}")

    if errs:
        return None, errs
    return restored, []


def set_manual_price_override(
    store_data: dict,
    ticker: str,
    price: float,
    price_currency: str | None = None,
    mark_manual: bool = False,
    updated_at: str = "",
) -> dict:
    """Save manual price in its own currency without overwriting asset_overrides native_currency."""
    tkr = str(ticker or "").strip().upper()
    if not tkr:
        return store_data
    try:
        pf = _strict_float_no_bool(price)
    except (TypeError, ValueError):
        return store_data
    if not math.isfinite(pf) or pf <= 0:
        return store_data
    def_ccy = default_manual_price_currency(tkr, store_data.get("asset_overrides"))
    ccy = str(price_currency or "").strip().upper()
    if ccy not in VALID_CURRENCIES:
        ccy = def_ccy

    manual_prices = store_data.setdefault("manual_prices", {})
    manual_prices[tkr] = {
        "price": round(pf, 6),
        "currency": ccy,
        "updated_at": str(updated_at or "").strip(),
    }

    overrides = store_data.setdefault("asset_overrides", {})
    existing_ov = overrides.get(tkr)
    if mark_manual:
        if isinstance(existing_ov, dict):
            ov_upd = copy.deepcopy(existing_ov)
            if "_prev_is_manual" not in ov_upd and not ov_upd.get("_auto_from_manual_price"):
                ov_upd["_prev_is_manual"] = bool(ov_upd.get("is_manual", False))
            ov_upd["is_manual"] = True
            overrides[tkr] = ov_upd
        else:
            base_meta = resolve_ticker_meta(tkr)
            overrides[tkr] = {
                "name": base_meta["name"],
                "short": base_meta["short"],
                "asset_class": base_meta["asset_class"],
                "native_currency": base_meta["native_currency"],
                "is_manual": True,
                "_auto_from_manual_price": True,
            }
    elif isinstance(existing_ov, dict):
        if existing_ov.get("_auto_from_manual_price"):
            overrides.pop(tkr, None)
        elif "_prev_is_manual" in existing_ov:
            ov_upd = copy.deepcopy(existing_ov)
            ov_upd["is_manual"] = bool(ov_upd.pop("_prev_is_manual"))
            overrides[tkr] = ov_upd
    return store_data


def remove_manual_price_override(store_data: dict, ticker: str) -> dict:
    """Remove a manual price entry and clean/restore any manual-only asset override."""
    tkr = str(ticker or "").strip().upper()
    if not tkr:
        return store_data
    manual_prices = store_data.get("manual_prices")
    if isinstance(manual_prices, dict):
        manual_prices.pop(tkr, None)
    overrides = store_data.get("asset_overrides")
    if isinstance(overrides, dict) and isinstance(overrides.get(tkr), dict):
        ov = copy.deepcopy(overrides[tkr])
        if ov.get("_auto_from_manual_price"):
            overrides.pop(tkr, None)
        elif "_prev_is_manual" in ov:
            ov["is_manual"] = bool(ov.pop("_prev_is_manual"))
            overrides[tkr] = ov
        elif (
            ov.get("is_manual")
            and ov.get("asset_class") != "TEFAS Fund"
            and tkr != "USD_NEMA"
            and not ASSET_METADATA.get(tkr, {}).get("is_manual", False)
        ):
            ov["is_manual"] = False
            overrides[tkr] = ov
    return store_data


def _parse_date_flexible(
    raw_val: str, slash_dayfirst: bool | None = None
) -> str | None:
    s = str(raw_val or "").strip()
    if not s:
        return None
    m_iso_ts = re.match(
        r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?$",
        s,
    )
    if m_iso_ts:
        hh = int(m_iso_ts.group(2))
        mm = int(m_iso_ts.group(3))
        ss = int(m_iso_ts.group(4) or 0)
        if hh > 23 or mm > 59 or ss > 59:
            return None
        try:
            return datetime.strptime(m_iso_ts.group(1), "%Y-%m-%d").strftime("%Y-%m-%d")
        except ValueError:
            return None

    s_date = re.sub(r"\s+\d{2}:\d{2}(?::\d{2})?$", "", s)
    if slash_dayfirst is True:
        formats = ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%Y/%m/%d")
    elif slash_dayfirst is False:
        formats = ("%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y", "%Y/%m/%d")
    else:
        formats = ("%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d")
    for fmt in formats:
        try:
            return datetime.strptime(s_date, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _has_try_currency_marker(raw_val: str) -> bool:
    s = str(raw_val or "").strip()
    if not s:
        return False
    if "₺" in s:
        return True
    return bool(re.search(r"(?i)(?:^|[\d\s.,+-])(?:TRY|TL)(?:$|\s)", s))


def _has_usd_currency_marker(raw_val: str) -> bool:
    s = str(raw_val or "").strip()
    if not s:
        return False
    if "$" in s:
        return True
    return bool(re.search(r"(?i)(?:^|[\d\s.,+-])USD(?:$|\s)", s))


def _parse_float_flexible(raw_val, *, decimal_comma: bool | None = None) -> float | None:
    if raw_val is None or isinstance(raw_val, bool):
        return None
    if isinstance(raw_val, (int, float)):
        fval = float(raw_val)
        return fval if math.isfinite(fval) else None

    s = str(raw_val).strip()
    if not s or s == "-":
        return None
    s = s.replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    for sym in ("$", "₺", "€", "£", "%"):
        s = s.replace(sym, "")
    s = re.sub(r"(?i)^([+-]?)(?:TRY|USD|TL)+", r"\1", s)
    s = re.sub(r"(?i)(?<=[\d.,])(?:TRY|USD|TL)+$", "", s)
    if not s or s in ("+", "-", ".", ","):
        return None

    if re.match(r"^[+-]?\d+(?:\.\d+)?[eE][+-]?\d+$", s):
        try:
            val = float(s)
            return val if math.isfinite(val) else None
        except ValueError:
            return None

    if not re.match(r"^[+-]?[\d.,]+$", s) or not re.search(r"\d", s):
        return None

    has_dot = "." in s
    has_comma = "," in s

    if has_dot and has_comma:
        if s.rfind(",") > s.rfind("."):
            if not re.match(r"^[+-]?\d{1,3}(?:\.\d{3})+,\d+$", s):
                return None
            s = s.replace(".", "").replace(",", ".")
        else:
            if not re.match(r"^[+-]?\d{1,3}(?:,\d{3})+\.\d+$", s):
                return None
            s = s.replace(",", "")
    elif has_comma:
        if s.count(",") > 1:
            if not re.match(r"^[+-]?\d{1,3}(?:,\d{3})+$", s):
                return None
            s = s.replace(",", "")
        elif decimal_comma is True:
            if re.match(r"^[+-]?\d+,\d+$", s):
                s = s.replace(",", ".")
            else:
                return None
        elif re.match(r"^[+-]?[1-9]\d{0,2},\d{3}$", s):
            s = s.replace(",", "")
        elif re.match(r"^[+-]?\d+,\d+$", s):
            s = s.replace(",", ".")
        else:
            return None
    elif has_dot:
        if s.count(".") > 1:
            if not re.match(r"^[+-]?\d{1,3}(?:\.\d{3})+$", s):
                return None
            s = s.replace(".", "")
        elif not re.match(r"^[+-]?(?:\d+\.\d*|\.\d+)$", s):
            return None

    try:
        val = float(s)
        return val if math.isfinite(val) else None
    except ValueError:
        return None


_HEADER_ALIASES = {
    "date": "date",
    "tarih": "date",
    "trade_date": "date",
    "islem_tarihi": "date",
    "ticker": "ticker",
    "symbol": "ticker",
    "sembol": "ticker",
    "varlik": "ticker",
    "asset": "ticker",
    "action": "action",
    "type": "action",
    "side": "action",
    "islem": "action",
    "islem_tipi": "action",
    "quantity": "quantity",
    "qty": "quantity",
    "shares": "quantity",
    "adet": "quantity",
    "miktar": "quantity",
    "pay": "quantity",
    "currency": "currency",
    "para_birimi": "currency",
    "doviz": "currency",
    "ccy": "currency",
    "fx_rate": "fx_rate",
    "kur": "fx_rate",
    "usdtry": "fx_rate",
    "usd_try": "fx_rate",
    "doviz_kuru": "fx_rate",
    "exchange_rate": "fx_rate",
    "gross_amount": "gross_amount",
    "amount": "gross_amount",
    "total_cost": "total_cost",
    "tutar": "gross_amount",
    "alis_tutari": "gross_amount",
    "gross_proceeds": "gross_proceeds",
    "proceeds": "gross_proceeds",
    "satis_tutari": "gross_proceeds",
    "dividend": "dividend",
    "temettu": "dividend",
    "nema": "dividend",
    "fee": "fee",
    "commission": "fee",
    "komisyon": "fee",
    "tax": "fee",
    "stopaj": "fee",
    "fee_try": "fee_try",
    "komisyon_tl": "fee_try",
    "stopaj_tl": "fee_try",
    "fee_type": "fee_type",
    "kesinti_turu": "fee_type",
    "try_amount": "try_amount",
    "tl_tutar": "try_amount",
    "try": "try_amount",
    "seq": "seq",
    "sira": "seq",
    "order": "seq",
    "ratio": "ratio",
    "split_ratio": "ratio",
    "oran": "ratio",
    "bolunme_orani": "ratio",
    "note": "note",
    "not": "note",
    "aciklama": "note",
    "details": "note",
}

_ACTION_ALIASES = {
    "BUY": "BUY",
    "ALIM": "BUY",
    "ALIS": "BUY",
    "B": "BUY",
    "SELL": "SELL",
    "SATIM": "SELL",
    "SATIS": "SELL",
    "S": "SELL",
    "DRIP": "DRIP",
    "REINVEST": "DRIP",
    "DIVIDEND": "DIVIDEND",
    "DIV": "DIVIDEND",
    "TEMETTU": "DIVIDEND",
    "NEMA": "DIVIDEND",
    "YIELD": "DIVIDEND",
    "SPLIT": "SPLIT",
    "BEDELSIZ": "SPLIT",
    "BOLUNME": "SPLIT",
    "STOCK_SPLIT": "SPLIT",
}


def _norm_tr_text(val: str) -> str:
    s = str(val or "").strip()
    for src, dst in (
        ("İ", "i"),
        ("I", "i"),
        ("ı", "i"),
        ("Ş", "s"),
        ("ş", "s"),
        ("Ğ", "g"),
        ("ğ", "g"),
        ("Ü", "u"),
        ("ü", "u"),
        ("Ö", "o"),
        ("ö", "o"),
        ("Ç", "c"),
        ("ç", "c"),
    ):
        s = s.replace(src, dst)
    return s.replace("\u0307", "").lower()


def parse_csv_transactions(
    raw_csv: str | bytes,
    default_fx_rate: float | None = None,
) -> tuple[dict[str, list[dict]], list[str]]:
    """Parse brokerage CSV into per-ticker transaction dicts and row warnings."""
    if isinstance(raw_csv, bytes):
        try:
            text = raw_csv.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw_csv.decode("latin-1", errors="replace")
    else:
        text = str(raw_csv or "").lstrip("\ufeff")

    text = text.strip()
    if not text:
        return {}, ["CSV file is empty."]

    first_line = text.splitlines()[0]
    delimiter = ";" if first_line.count(";") > first_line.count(",") else ","

    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        return {}, ["CSV header row could not be parsed."]

    col_pairs: list[tuple[str, str]] = []
    norm_headers: set[str] = set()
    for raw_col in reader.fieldnames:
        norm = _norm_tr_text(raw_col).replace(" ", "_")
        norm_headers.add(norm)
        if norm in _HEADER_ALIASES:
            col_pairs.append((raw_col, _HEADER_ALIASES[norm]))

    mapped_cols = {canon for _, canon in col_pairs}
    if "date" not in mapped_cols or "ticker" not in mapped_cols:
        return {}, [
            f"CSV is missing required Date/Ticker columns. Detected headers: {', '.join(reader.fieldnames)}"
        ]

    raw_rows = list(reader)
    slash_dayfirst = False
    saw_first_gt_12 = False
    saw_second_gt_12 = False
    for raw_row in raw_rows:
        for orig_k, canon_k in col_pairs:
            if canon_k != "date":
                continue
            d_val = str(raw_row.get(orig_k) or "").strip()
            m_slash = re.match(
                r"^(\d{1,2})/(\d{1,2})/(\d{4})(?:\s+\d{2}:\d{2}(?::\d{2})?)?$",
                d_val,
            )
            if m_slash:
                p1, p2 = int(m_slash.group(1)), int(m_slash.group(2))
                if p1 > 12:
                    saw_first_gt_12 = True
                if p2 > 12:
                    saw_second_gt_12 = True

    parsed: dict[str, list[dict]] = {}
    warnings: list[str] = []

    if saw_first_gt_12 and saw_second_gt_12:
        slash_dayfirst = True
        warnings.append(
            "Mixed DD/MM/YYYY and MM/DD/YYYY slash dates detected in Date column; enforcing DD/MM/YYYY."
        )
    elif saw_first_gt_12:
        slash_dayfirst = True
    elif saw_second_gt_12:
        slash_dayfirst = False
    elif delimiter == ";" or (
        norm_headers & {"tarih", "islem_tarihi", "islem", "islem_tipi", "tutar", "tl_tutar"}
    ):
        slash_dayfirst = True

    tr_decimal_comma = (delimiter == ";") or bool(
        norm_headers
        & {
            "tarih",
            "islem_tarihi",
            "islem",
            "islem_tipi",
            "tutar",
            "tl_tutar",
            "kur",
            "komisyon",
            "stopaj",
        }
    )

    def _parse_opt_num(raw_s: str, label: str) -> tuple[float | None, str | None]:
        txt = str(raw_s or "").strip()
        if not txt or txt == "-":
            return None, None
        val = _parse_float_flexible(
            txt, decimal_comma=True if tr_decimal_comma else None
        )
        if val is None:
            return None, f"Invalid numeric value for {label}: '{txt}'"
        return val, None

    for row_num, raw_row in enumerate(raw_rows, start=2):
        if not any(str(v or "").strip() for v in raw_row.values()):
            continue

        norm_row: dict[str, str] = {}
        fee_raws: list[str] = []
        fee_col_names: list[str] = []
        fee_try_raws: list[str] = []
        fee_try_col_names: list[str] = []
        for orig_k, canon_k in col_pairs:
            cell_s = str(raw_row.get(orig_k) or "").strip()
            if canon_k == "fee":
                if cell_s and cell_s != "-":
                    fee_raws.append(cell_s)
                    fee_col_names.append(_norm_tr_text(orig_k).replace(" ", "_"))
            elif canon_k == "fee_try":
                if cell_s and cell_s != "-":
                    fee_try_raws.append(cell_s)
                    fee_try_col_names.append(_norm_tr_text(orig_k).replace(" ", "_"))
            elif cell_s or canon_k not in norm_row:
                norm_row[canon_k] = cell_s

        ticker = str(norm_row.get("ticker", "")).strip().upper()
        date_str = _parse_date_flexible(norm_row.get("date", ""), slash_dayfirst=slash_dayfirst)
        raw_action = _norm_tr_text(norm_row.get("action", "")).upper()
        action = _ACTION_ALIASES.get(raw_action, raw_action)

        if not ticker or not date_str:
            warnings.append(f"Row {row_num}: Missing or invalid ticker/date — skipped.")
            continue

        parse_errors: list[str] = []
        qty_val, err = _parse_opt_num(norm_row.get("quantity", ""), "Quantity")
        if err:
            parse_errors.append(err)
        gross_amt, err = _parse_opt_num(norm_row.get("gross_amount", ""), "Gross_Amount")
        if err:
            parse_errors.append(err)
        total_cost_val, err = _parse_opt_num(norm_row.get("total_cost", ""), "Total_Cost")
        if err:
            parse_errors.append(err)
        gross_proc, err = _parse_opt_num(norm_row.get("gross_proceeds", ""), "Gross_Proceeds")
        if err:
            parse_errors.append(err)
        dividend, err = _parse_opt_num(norm_row.get("dividend", ""), "Dividend")
        if err:
            parse_errors.append(err)
        ratio_val, err = _parse_opt_num(norm_row.get("ratio", ""), "Ratio")
        if err:
            parse_errors.append(err)
        try_amt, err = _parse_opt_num(norm_row.get("try_amount", ""), "TRY_Amount")
        if err:
            parse_errors.append(err)
        seq_val, err = _parse_opt_num(norm_row.get("seq", ""), "Seq")
        if err:
            parse_errors.append(err)
        fx_rate_col, err = _parse_opt_num(norm_row.get("fx_rate", ""), "FX_Rate")
        if err:
            parse_errors.append(err)

        fee_vals: list[float] = []
        for fs in fee_raws:
            fv, ferr = _parse_opt_num(fs, "Fee")
            if ferr:
                parse_errors.append(ferr)
            elif fv is not None:
                fee_vals.append(fv)

        fee_try_vals: list[float] = []
        for fts in fee_try_raws:
            ftv, fterr = _parse_opt_num(fts, "Fee_TRY")
            if fterr:
                parse_errors.append(fterr)
            elif ftv is not None:
                fee_try_vals.append(ftv)

        if parse_errors:
            warnings.append(f"Row {row_num} ({ticker}): {'; '.join(parse_errors)} — skipped.")
            continue

        raw_ccy = str(norm_row.get("currency", "")).strip().upper()
        if raw_ccy in ("TRY", "TL", "₺"):
            row_currency = "TRY"
            explicit_ccy = True
        elif raw_ccy in ("USD", "$"):
            row_currency = "USD"
            explicit_ccy = True
        elif raw_ccy:
            warnings.append(
                f"Row {row_num} ({ticker}): Unsupported Currency '{raw_ccy}' (expected USD or TRY) — skipped."
            )
            continue
        else:
            explicit_ccy = False
            row_currency = "USD"

        monetary_raws = [
            norm_row.get("gross_amount", ""),
            norm_row.get("total_cost", ""),
            norm_row.get("gross_proceeds", ""),
            norm_row.get("dividend", ""),
            *fee_raws,
        ]
        has_try_suffix = any(_has_try_currency_marker(cell) for cell in monetary_raws)
        has_usd_suffix = any(_has_usd_currency_marker(cell) for cell in monetary_raws)

        if explicit_ccy:
            if row_currency == "USD" and has_try_suffix:
                warnings.append(
                    f"Row {row_num} ({ticker}): TRY currency marker found inside a Currency=USD row — skipped."
                )
                continue
            if row_currency == "TRY" and has_usd_suffix:
                warnings.append(
                    f"Row {row_num} ({ticker}): USD currency marker found inside a Currency=TRY row — skipped."
                )
                continue
        else:
            if has_try_suffix and has_usd_suffix:
                warnings.append(
                    f"Row {row_num} ({ticker}): Mixed USD and TRY currency markers in the same row — skipped."
                )
                continue
            if has_try_suffix:
                row_currency = "TRY"
            elif (
                gross_amt is None
                and total_cost_val is None
                and gross_proc is None
                and dividend is None
                and try_amt is not None
                and not has_usd_suffix
                and action in ("BUY", "SELL", "DRIP", "DIVIDEND")
            ):
                row_currency = "TRY"

        eff_fx_rate = fx_rate_col if fx_rate_col is not None else default_fx_rate
        if norm_row.get("fx_rate", "") and (fx_rate_col is None or fx_rate_col <= 0):
            warnings.append(f"Row {row_num} ({ticker}): FX_Rate must be > 0 — skipped.")
            continue

        fee_type = norm_row.get("fee_type") or None
        note = norm_row.get("note") or f"CSV Import ({action})"
        qty = float(qty_val) if qty_val is not None else 0.0

        if any(fv < 0 for fv in fee_vals):
            fee_raw_sum = min(fv for fv in fee_vals if fv < 0)
        else:
            fee_raw_sum = sum(fee_vals) if fee_vals else 0.0

        if any(ftv < 0 for ftv in fee_try_vals):
            fee_try_raw_sum = min(ftv for ftv in fee_try_vals if ftv < 0)
        else:
            fee_try_raw_sum = sum(fee_try_vals) if fee_try_vals else None

        tx: dict = {
            "Date": date_str,
            "Action": action,
            "Quantity": qty,
            "Note": note,
        }
        if fee_type:
            tx["Fee_Type"] = fee_type
        if seq_val is not None:
            tx["Seq"] = int(seq_val) if float(seq_val).is_integer() else seq_val

        if row_currency == "TRY" and action in ("BUY", "SELL", "DRIP", "DIVIDEND"):
            if eff_fx_rate is None or eff_fx_rate <= 0 or not math.isfinite(float(eff_fx_rate)):
                warnings.append(
                    f"Row {row_num} ({ticker}): TRY row requires a positive FX_Rate (Kur) to convert to USD — skipped."
                )
                continue
            fx_u = float(eff_fx_rate)

            if fee_vals and fee_try_raw_sum is not None:
                if fee_raw_sum < 0 or fee_try_raw_sum < 0:
                    eff_fee_try = min(fee_raw_sum, fee_try_raw_sum)
                elif abs(fee_raw_sum - fee_try_raw_sum) <= 1e-4:
                    eff_fee_try = fee_try_raw_sum
                elif abs(fee_raw_sum * fx_u - fee_try_raw_sum) <= max(
                    0.05, 0.02 * fee_try_raw_sum
                ):
                    eff_fee_try = fee_try_raw_sum
                elif "fee" in fee_col_names and len(fee_col_names) == 1:
                    eff_fee_try = fee_try_raw_sum
                    warnings.append(
                        f"Row {row_num} ({ticker}): Both Fee ({fee_raw_sum:g}) and Fee_TRY ({fee_try_raw_sum:g}) supplied on TRY row; using Fee_TRY to avoid double counting."
                    )
                else:
                    eff_fee_try = fee_raw_sum + fee_try_raw_sum
            elif fee_vals:
                eff_fee_try = fee_raw_sum
            elif fee_try_raw_sum is not None:
                eff_fee_try = fee_try_raw_sum
            else:
                eff_fee_try = 0.0

            if action == "BUY":
                if gross_amt is not None:
                    prim_try = gross_amt
                elif total_cost_val is not None:
                    prim_try = (
                        total_cost_val
                        if total_cost_val < 0
                        else round(total_cost_val - max(0.0, eff_fee_try), 4)
                    )
                else:
                    prim_try = try_amt
                if prim_try is None:
                    tx["Gross_Amount"] = 0.0
                elif prim_try < 0:
                    tx["Gross_Amount"] = prim_try
                else:
                    tx["Gross_Amount"] = round(prim_try / fx_u, 4)
                    tx["TRY_Amount"] = round(prim_try, 2)
            elif action == "SELL":
                if gross_proc is not None:
                    prim_try = gross_proc
                elif gross_amt is not None:
                    prim_try = gross_amt
                elif try_amt is not None:
                    prim_try = abs(try_amt)
                else:
                    prim_try = None
                if prim_try is None:
                    tx["Gross_Proceeds"] = 0.0
                elif prim_try < 0:
                    tx["Gross_Proceeds"] = prim_try
                else:
                    tx["Gross_Proceeds"] = round(prim_try / fx_u, 4)
                    tx["TRY_Amount"] = round(prim_try, 2)
            else:
                prim_try = (
                    dividend
                    if dividend is not None
                    else (gross_amt if gross_amt is not None else try_amt)
                )
                if prim_try is None:
                    tx["Dividend"] = 0.0
                elif prim_try < 0:
                    tx["Dividend"] = prim_try
                else:
                    tx["Dividend"] = round(prim_try / fx_u, 4)
                    tx["TRY_Amount"] = round(prim_try, 2)
                if action == "DIVIDEND":
                    tx["Quantity"] = 0.0

            if eff_fee_try < 0:
                tx["Fee"] = eff_fee_try
                tx["Fee_TRY"] = eff_fee_try
            else:
                tx["Fee"] = round(eff_fee_try / fx_u, 4) if eff_fee_try > 0 else 0.0
                if eff_fee_try > 0:
                    tx["Fee_TRY"] = round(eff_fee_try, 2)
        else:
            tx["Fee"] = fee_raw_sum
            if fee_try_raw_sum is not None:
                tx["Fee_TRY"] = fee_try_raw_sum
            if try_amt is not None:
                if try_amt < 0 and action != "SELL":
                    warnings.append(
                        f"Row {row_num} ({ticker}): TRY_Amount must be non-negative — skipped."
                    )
                    continue
                tx["TRY_Amount"] = abs(try_amt) if action == "SELL" else try_amt

            if action == "BUY":
                if gross_amt is not None:
                    tx["Gross_Amount"] = gross_amt
                elif total_cost_val is not None:
                    tx["Gross_Amount"] = (
                        total_cost_val
                        if total_cost_val < 0
                        else round(total_cost_val - max(0.0, fee_raw_sum), 4)
                    )
                else:
                    tx["Gross_Amount"] = 0.0
            elif action == "SELL":
                proc = gross_proc if gross_proc is not None else gross_amt
                tx["Gross_Proceeds"] = proc if proc is not None else 0.0
            elif action in ("DRIP", "DIVIDEND"):
                div_val = dividend if dividend is not None else gross_amt
                tx["Dividend"] = div_val if div_val is not None else 0.0
                if action == "DIVIDEND":
                    tx["Quantity"] = 0.0
            elif action == "SPLIT":
                eff_ratio = ratio_val if ratio_val is not None else qty
                tx["Ratio"] = eff_ratio
                tx["Quantity"] = 0.0
                tx["Fee"] = 0.0

        row_errs = validate_transaction_entry(ticker, tx)
        if row_errs:
            warnings.append(f"Row {row_num} ({ticker}): {'; '.join(row_errs)}")
            continue

        parsed.setdefault(ticker, []).append(tx)

    return parsed, warnings


def merge_transactions(existing: dict, incoming: dict) -> tuple[dict, int]:
    """Return a deep-copied merged transaction dict and count of added entries."""
    merged = copy.deepcopy(existing)
    added = 0
    for ticker, txs in (incoming or {}).items():
        tkr = str(ticker).strip().upper()
        if not tkr or not isinstance(txs, list):
            continue
        merged.setdefault(tkr, [])
        for tx in txs:
            merged[tkr].append(copy.deepcopy(tx))
            added += 1
    return merged, added


def build_sample_csv_template() -> bytes:
    """Build a standardized CSV template illustrating USD/TRY Currency, FX_Rate, and all actions."""
    lines = [
        "Date,Ticker,Action,Quantity,Currency,FX_Rate,Gross_Amount,Gross_Proceeds,Dividend,Fee,Fee_Type,TRY_Amount,Fee_TRY,Ratio,Note",
        "2026-11-10,GRID,BUY,1.5,USD,,230.00,,,1.50,US Brokerage Commission,,,,Sample US ETF Buy",
        "2026-11-12,ASELS.IS,BUY,10,TRY,45.00,1350.00,,,1.50,BIST Commission & Tax,,,,Sample BIST TRY Buy",
        "2026-11-15,GRID,DRIP,0.0120,USD,,,,1.85,0.00,,,,,Sample Dividend Reinvestment",
        "2026-11-20,GRID,DIVIDEND,0.0,USD,,,,0.45,0.00,,,,,Sample Cash Dividend",
        "2026-12-01,GRID,SELL,0.5,USD,,,82.50,,1.50,US Brokerage Commission,,,,Sample Partial Sell",
        "2026-12-05,GRID,SPLIT,0,USD,,,,,0.00,,,,2.0,Sample 2:1 Stock Split",
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def export_store_json_bytes(store_data: dict) -> bytes:
    """Serialize normalized portfolio store to UTF-8 JSON bytes."""
    normalized = normalize_store_data(store_data)
    return (json.dumps(normalized, indent=2, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )
