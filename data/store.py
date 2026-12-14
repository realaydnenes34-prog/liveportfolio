import copy
import csv
from datetime import datetime, timezone
import io
import json
import logging
import math
import os
from pathlib import Path
import shutil
import tempfile

from config.settings import ASSET_METADATA, DEFAULT_WATCHLIST
from core.accounting import sort_raw_transactions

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
            t_buy_val = float(t_buy) if t_buy is not None and float(t_buy) > 0 else None
        except (TypeError, ValueError):
            t_buy_val = None
        try:
            t_sell_val = float(t_sell) if t_sell is not None and float(t_sell) > 0 else None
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


def _normalize_manual_prices(raw_mp) -> dict[str, dict]:
    cleaned: dict[str, dict] = {}
    if not isinstance(raw_mp, dict):
        return cleaned
    for k, v in raw_mp.items():
        tkr = str(k or "").strip().upper()
        if not tkr or not isinstance(v, dict):
            continue
        raw_price = v.get("price", v.get("Price", 0.0))
        try:
            price = float(raw_price)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(price) or price <= 0:
            continue
        raw_ccy = v.get("currency", v.get("Currency", "USD"))
        ccy = str(raw_ccy or "USD").strip().upper()
        if ccy not in VALID_CURRENCIES:
            ccy = "TRY" if tkr.endswith(".IS") else "USD"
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
        default_ccy = "TRY" if tkr.endswith(".IS") else "USD"
        ccy = str(v.get("native_currency") or default_ccy).strip().upper()
        if ccy not in VALID_CURRENCIES:
            ccy = default_ccy
        default_cls = "BIST Equity" if tkr.endswith(".IS") else ("Commodity" if tkr == "GC=F" else "US Equity")
        a_cls = str(v.get("asset_class") or default_cls).strip()
        cleaned[tkr] = {
            "name": name,
            "short": short,
            "asset_class": a_cls,
            "native_currency": ccy,
            "is_manual": bool(v.get("is_manual", a_cls == "TEFAS Fund")),
        }
    return cleaned


def normalize_store_data(raw: dict | None) -> dict:
    """Normalize a loaded/imported store dict into Schema v2 (compatible with v1)."""
    base = _default_store()
    if not isinstance(raw, dict):
        return base

    if isinstance(raw.get("schema_version"), int):
        base["schema_version"] = raw["schema_version"]

    txs = raw.get("transactions")
    if isinstance(txs, dict):
        cleaned_txs = {}
        for k, v in txs.items():
            tkr = str(k).strip().upper()
            if tkr and isinstance(v, list):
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
                cleaned_targets[str(k)] = float(v)
            except (TypeError, ValueError):
                continue
        if cleaned_targets:
            base["target_allocation"] = cleaned_targets

    if "watchlist" in raw and isinstance(raw.get("watchlist"), list):
        base["watchlist"] = _normalize_watchlist(raw["watchlist"])

    if isinstance(raw.get("manual_prices"), dict):
        base["manual_prices"] = _normalize_manual_prices(raw["manual_prices"])

    if isinstance(raw.get("asset_overrides"), dict):
        base["asset_overrides"] = _normalize_asset_overrides(raw["asset_overrides"])

    return base


def resolve_ticker_meta(
    ticker: str, asset_overrides: dict | None = None
) -> dict:
    """Resolve display metadata for known, overridden, or dynamically added tickers."""
    tkr = str(ticker or "").strip().upper()
    base_meta = ASSET_METADATA.get(tkr)
    override = (asset_overrides or {}).get(tkr)

    if isinstance(override, dict):
        default_ccy = "TRY" if tkr.endswith(".IS") else "USD"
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


def validate_transaction_entry(
    ticker: str, tx: dict, available_qty: float | None = None
) -> list[str]:
    """Validate a single transaction dict; returns list of error strings."""
    errs = []
    tkr = str(ticker or "").strip().upper()
    if not tkr:
        errs.append("Ticker symbol is required.")

    date_str = str(tx.get("Date", "")).strip()
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        errs.append(f"Invalid Date '{date_str}' (expected YYYY-MM-DD).")

    action = str(tx.get("Action", "")).strip().upper()
    if action not in VALID_ACTIONS:
        errs.append(f"Invalid Action '{action}' (expected BUY, SELL, DRIP, DIVIDEND, or SPLIT).")

    try:
        qty = float(tx.get("Quantity", 0.0))
        if not math.isfinite(qty) or qty < 0:
            errs.append("Quantity must be a non-negative finite number.")
    except (TypeError, ValueError):
        errs.append("Quantity must be numeric.")
        qty = 0.0

    try:
        fee = float(tx.get("Fee", 0.0))
        if not math.isfinite(fee) or fee < 0:
            errs.append("Fee must be a non-negative finite number.")
    except (TypeError, ValueError):
        errs.append("Fee must be numeric.")

    if action == "BUY":
        if qty <= 0:
            errs.append("BUY requires Quantity > 0.")
        gross = tx.get("Gross_Amount", tx.get("Total_Cost"))
        try:
            g_val = float(gross)
            if not math.isfinite(g_val) or g_val <= 0:
                errs.append("BUY requires Gross_Amount > 0.")
        except (TypeError, ValueError):
            errs.append("BUY requires numeric Gross_Amount.")
    elif action == "SELL":
        if qty <= 0:
            errs.append("SELL requires Quantity > 0.")
        if available_qty is not None and math.isfinite(qty):
            if qty > float(available_qty) + 1e-6:
                errs.append(
                    f"SELL quantity ({qty:.6f}) exceeds available holdings ({float(available_qty):.6f})."
                )
        try:
            gp_val = float(tx.get("Gross_Proceeds", -1.0))
            if not math.isfinite(gp_val) or gp_val < 0:
                errs.append("SELL requires Gross_Proceeds >= 0.")
        except (TypeError, ValueError):
            errs.append("SELL requires numeric Gross_Proceeds.")
    elif action == "DRIP":
        if qty <= 0:
            errs.append("DRIP requires Quantity > 0.")
        try:
            dv = float(tx.get("Dividend", -1.0))
            if not math.isfinite(dv) or dv < 0:
                errs.append("DRIP requires Dividend >= 0.")
        except (TypeError, ValueError):
            errs.append("DRIP requires numeric Dividend.")
    elif action == "DIVIDEND":
        try:
            dv = float(tx.get("Dividend", -1.0))
            if not math.isfinite(dv) or dv < 0:
                errs.append("DIVIDEND requires Dividend >= 0.")
        except (TypeError, ValueError):
            errs.append("DIVIDEND requires numeric Dividend.")
    elif action == "SPLIT":
        raw_ratio = tx.get("Ratio")
        if isinstance(raw_ratio, bool):
            errs.append("SPLIT Ratio must be numeric.")
        else:
            try:
                r_val = float(raw_ratio)
                if not math.isfinite(r_val) or r_val <= 0:
                    errs.append("SPLIT requires Ratio > 0.")
            except (TypeError, ValueError):
                errs.append("SPLIT requires numeric Ratio.")

    if "TRY_Amount" in tx and tx["TRY_Amount"] is not None:
        raw_try = tx["TRY_Amount"]
        if isinstance(raw_try, bool):
            errs.append("TRY_Amount must be numeric.")
        else:
            try:
                t_val = float(raw_try)
                if not math.isfinite(t_val):
                    errs.append("TRY_Amount must be a finite number.")
            except (TypeError, ValueError):
                errs.append("TRY_Amount must be numeric.")

    if "Fee_TRY" in tx and tx["Fee_TRY"] is not None:
        raw_ft = tx["Fee_TRY"]
        if isinstance(raw_ft, bool):
            errs.append("Fee_TRY must be numeric.")
        else:
            try:
                ft_val = float(raw_ft)
                if not math.isfinite(ft_val) or ft_val < 0:
                    errs.append("Fee_TRY must be a non-negative finite number.")
            except (TypeError, ValueError):
                errs.append("Fee_TRY must be numeric.")

    if "Seq" in tx and tx["Seq"] is not None:
        raw_seq = tx["Seq"]
        if isinstance(raw_seq, bool):
            errs.append("Seq must be numeric.")
        else:
            try:
                s_val = float(raw_seq)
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
            if qty > running_qty + 1e-6:
                errs.append(
                    f"SELL {qty:.6f} on {tx['Date']} exceeds available holdings ({running_qty:.6f})."
                )
            running_qty -= qty
            if running_qty < 1e-6:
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
    qty = abs(float(tx.get("Quantity", 0.0) or 0.0))
    fee = abs(float(tx.get("Fee", 0.0) or 0.0))
    if action == "BUY":
        amt = abs(float(tx.get("Gross_Amount", tx.get("Total_Cost", 0.0)) or 0.0))
    elif action == "SELL":
        amt = abs(float(tx.get("Gross_Proceeds", 0.0) or 0.0))
    elif action == "SPLIT":
        amt = abs(float(tx.get("Ratio", 0.0) or 0.0))
    else:
        amt = abs(float(tx.get("Dividend", 0.0) or 0.0))
    return (
        str(ticker or "").strip().upper(),
        str(tx.get("Date", "")).strip(),
        action,
        round(qty, 6),
        round(amt, 4) if action == "SPLIT" else round(amt, 2),
        round(fee, 2),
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
                    f"{tkr} ({fp[1]} {fp[2]}, Qty {fp[3]:g}, Amt {fp[4]:,.2f}) matches an existing transaction."
                )
            elif fp in seen_incoming:
                warnings.append(
                    f"{tkr} ({fp[1]} {fp[2]}, Qty {fp[3]:g}, Amt {fp[4]:,.2f}) appears multiple times in import."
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
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        errs.append(f"Invalid Date '{date_str}' (expected YYYY-MM-DD).")

    c_type = str(entry.get("Type", "")).strip().upper()
    if c_type not in VALID_CASH_TYPES:
        errs.append(f"Invalid cash Type '{c_type}' (expected DEPOSIT, WITHDRAWAL, or INTEREST).")

    ccy = str(entry.get("Currency", "")).strip().upper()
    if ccy not in VALID_CURRENCIES:
        errs.append(f"Invalid Currency '{ccy}' (expected USD or TRY).")

    try:
        amt = float(entry.get("Amount", 0.0))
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
    candidate = copy.deepcopy(cash_ledger)
    clean_entry = copy.deepcopy(updated_entry)
    clean_entry["Type"] = str(clean_entry["Type"]).strip().upper()
    clean_entry["Currency"] = str(clean_entry["Currency"]).strip().upper()
    clean_entry["Amount"] = round(float(clean_entry["Amount"]), 2)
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


def _parse_date_flexible(raw_val: str) -> str | None:
    s = str(raw_val or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _parse_float_flexible(raw_val) -> float | None:
    if raw_val is None:
        return None
    s = str(raw_val).strip()
    if not s or s == "-":
        return None
    s = s.replace("$", "").replace("₺", "").replace("TRY", "").replace("USD", "").strip()
    s = s.replace(" ", "")
    # Handle comma-decimal only when no dot is present (e.g. "125,50")
    if "," in s and "." not in s:
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) <= 6:
            s = f"{parts[0]}.{parts[1]}"
        else:
            s = s.replace(",", "")
    else:
        s = s.replace(",", "")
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
    "gross_amount": "gross_amount",
    "amount": "gross_amount",
    "total_cost": "gross_amount",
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

    col_map: dict[str, str] = {}
    for raw_col in reader.fieldnames:
        norm = _norm_tr_text(raw_col).replace(" ", "_")
        if norm in _HEADER_ALIASES:
            col_map[raw_col] = _HEADER_ALIASES[norm]

    mapped_cols = set(col_map.values())
    if "date" not in mapped_cols or "ticker" not in mapped_cols:
        return {}, [
            f"CSV is missing required Date/Ticker columns. Detected headers: {', '.join(reader.fieldnames)}"
        ]

    parsed: dict[str, list[dict]] = {}
    warnings: list[str] = []

    for row_num, raw_row in enumerate(reader, start=2):
        if not any(str(v or "").strip() for v in raw_row.values()):
            continue

        norm_row: dict[str, str] = {}
        for orig_k, v in raw_row.items():
            canon_k = col_map.get(orig_k)
            if canon_k:
                norm_row[canon_k] = str(v or "").strip()

        ticker = str(norm_row.get("ticker", "")).strip().upper()
        date_str = _parse_date_flexible(norm_row.get("date", ""))
        raw_action = _norm_tr_text(norm_row.get("action", "")).upper()
        action = _ACTION_ALIASES.get(raw_action, raw_action)

        qty = _parse_float_flexible(norm_row.get("quantity")) or 0.0
        fee = _parse_float_flexible(norm_row.get("fee")) or 0.0
        gross_amt = _parse_float_flexible(norm_row.get("gross_amount"))
        gross_proc = _parse_float_flexible(norm_row.get("gross_proceeds"))
        dividend = _parse_float_flexible(norm_row.get("dividend"))
        ratio_val = _parse_float_flexible(norm_row.get("ratio"))
        try_amt = _parse_float_flexible(norm_row.get("try_amount"))
        raw_seq = norm_row.get("seq", "")
        raw_fee_try = norm_row.get("fee_try", "")
        seq_val = _parse_float_flexible(raw_seq) if raw_seq else None
        fee_try_val = _parse_float_flexible(raw_fee_try) if raw_fee_try else None
        fee_type = norm_row.get("fee_type") or None
        note = norm_row.get("note") or f"CSV Import ({action})"

        if not ticker or not date_str:
            warnings.append(f"Row {row_num}: Missing or invalid ticker/date — skipped.")
            continue

        tx: dict = {
            "Date": date_str,
            "Action": action,
            "Quantity": abs(qty),
            "Fee": abs(fee),
            "Note": note,
        }
        if fee_type:
            tx["Fee_Type"] = fee_type
        if try_amt is not None:
            tx["TRY_Amount"] = abs(try_amt)
        if raw_seq:
            if seq_val is not None and math.isfinite(seq_val):
                tx["Seq"] = int(seq_val) if float(seq_val).is_integer() else seq_val
            else:
                tx["Seq"] = raw_seq
        if raw_fee_try:
            if fee_try_val is not None and math.isfinite(fee_try_val) and fee_try_val >= 0:
                tx["Fee_TRY"] = abs(fee_try_val)
            else:
                tx["Fee_TRY"] = fee_try_val if fee_try_val is not None else raw_fee_try

        if action == "BUY":
            tx["Gross_Amount"] = (
                abs(gross_amt) if gross_amt is not None else 0.0
            )
        elif action == "SELL":
            proc = gross_proc if gross_proc is not None else gross_amt
            tx["Gross_Proceeds"] = abs(proc) if proc is not None else 0.0
        elif action in ("DRIP", "DIVIDEND"):
            div_val = dividend if dividend is not None else gross_amt
            tx["Dividend"] = abs(div_val) if div_val is not None else 0.0
            if action == "DIVIDEND":
                tx["Quantity"] = 0.0
        elif action == "SPLIT":
            eff_ratio = abs(ratio_val) if ratio_val is not None else (abs(qty) if qty > 0 else 0.0)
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
    """Build a downloadable CSV template illustrating BUY, SELL, DRIP, DIVIDEND, and SPLIT rows."""
    lines = [
        "Date,Ticker,Action,Quantity,Gross_Amount,Gross_Proceeds,Dividend,Fee,Fee_Type,TRY_Amount,Ratio,Note",
        "2026-11-10,GRID,BUY,1.5,230.00,,,1.50,US Brokerage Commission,,,Sample US ETF Buy",
        "2026-11-15,GRID,DRIP,0.0120,,,1.85,0.00,,,,Sample Dividend Reinvestment",
        "2026-11-20,GRID,DIVIDEND,0.0,,,0.45,0.00,,,,Sample Cash Dividend",
        "2026-12-01,GRID,SELL,0.5,,82.50,,1.50,US Brokerage Commission,,,Sample Partial Sell",
        "2026-12-05,GRID,SPLIT,0,,,,0.00,,,2.0,Sample 2:1 Stock Split",
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def export_store_json_bytes(store_data: dict) -> bytes:
    """Serialize normalized portfolio store to UTF-8 JSON bytes."""
    normalized = normalize_store_data(store_data)
    return (json.dumps(normalized, indent=2, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )
