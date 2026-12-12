import copy
import csv
from datetime import datetime
import io
import json
import math
import os
from pathlib import Path
import tempfile

DEFAULT_STORE_PATH = Path(__file__).resolve().parent / "portfolio_data.json"

DEFAULT_TARGET_ALLOCATION = {
    "US ETF": 50.0,
    "BIST Equity": 20.0,
    "Commodity": 15.0,
    "TEFAS Fund": 10.0,
    "Cash": 5.0,
}

VALID_ACTIONS = {"BUY", "SELL", "DRIP", "DIVIDEND"}


def _default_store() -> dict:
    return {
        "schema_version": 1,
        "transactions": {},
        "cash_ledger": [],
        "target_allocation": dict(DEFAULT_TARGET_ALLOCATION),
    }


def normalize_store_data(raw: dict | None) -> dict:
    """Normalize a loaded/imported store dict into expected schema."""
    base = _default_store()
    if not isinstance(raw, dict):
        return base

    if isinstance(raw.get("schema_version"), int):
        base["schema_version"] = raw["schema_version"]

    txs = raw.get("transactions")
    if isinstance(txs, dict):
        cleaned_txs = {}
        for k, v in txs.items():
            if isinstance(v, list):
                cleaned_txs[str(k).strip().upper()] = copy.deepcopy(v)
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

    return base


def load_portfolio_store(path: Path | str = DEFAULT_STORE_PATH) -> dict:
    """Load portfolio store JSON from disk with safe schema normalization."""
    p = Path(path)
    if not p.exists():
        return _default_store()
    try:
        with p.open("r", encoding="utf-8") as fh:
            raw = json.load(fh)
        return normalize_store_data(raw)
    except Exception:
        return _default_store()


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
        errs.append(f"Invalid Action '{action}' (expected BUY, SELL, DRIP, or DIVIDEND).")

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

    return errs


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
    "fee_type": "fee_type",
    "kesinti_turu": "fee_type",
    "try_amount": "try_amount",
    "tl_tutar": "try_amount",
    "try": "try_amount",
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

    parsed: dict[str, list[dict]] = {}
    warnings: list[str] = []

    for row_num, raw_row in enumerate(reader, start=2):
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
        try_amt = _parse_float_flexible(norm_row.get("try_amount"))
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
    """Build a downloadable CSV template illustrating BUY, SELL, DRIP, and DIVIDEND rows."""
    lines = [
        "Date,Ticker,Action,Quantity,Gross_Amount,Gross_Proceeds,Dividend,Fee,Fee_Type,TRY_Amount,Note",
        "2026-11-10,GRID,BUY,1.5,230.00,,,1.50,US Brokerage Commission,,Sample US ETF Buy",
        "2026-11-15,GRID,DRIP,0.0120,,,1.85,0.00,,,Sample Dividend Reinvestment",
        "2026-11-20,GRID,DIVIDEND,0.0,,,0.45,0.00,,,Sample Cash Dividend",
        "2026-12-01,GRID,SELL,0.5,,82.50,,1.50,US Brokerage Commission,,Sample Partial Sell",
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def export_store_json_bytes(store_data: dict) -> bytes:
    """Serialize normalized portfolio store to UTF-8 JSON bytes."""
    normalized = normalize_store_data(store_data)
    return (json.dumps(normalized, indent=2, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )
