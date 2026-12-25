import math

PRIVACY_MASK = "•••••"


def fmt_currency(val: float, sym: str, privacy_mode: bool = False) -> str:
    if privacy_mode:
        return PRIVACY_MASK
    fval = float(val)
    if not math.isfinite(fval) or abs(fval) < 0.005:
        return f"{sym}0.00"
    sign = "-" if fval < 0 else "+"
    return f"{sign}{sym}{abs(fval):,.2f}"


def fmt_money(val: float, sym: str, privacy_mode: bool = False) -> str:
    if privacy_mode:
        return PRIVACY_MASK
    fval = float(val)
    if not math.isfinite(fval) or abs(fval) < 0.005:
        return f"{sym}0.00"
    sign = "-" if fval < 0 else ""
    return f"{sign}{sym}{abs(fval):,.2f}"


def fmt_pct(val: float, signed: bool = True) -> str:
    fval = float(val)
    if not math.isfinite(fval) or abs(fval) < 0.005:
        fval = 0.0
    if signed:
        return f"{fval:+.2f}%"
    return f"{fval:.2f}%"


def fmt_qty(val: float, privacy_mode: bool = False, decimals: int = 4) -> str:
    if privacy_mode:
        return PRIVACY_MASK
    fval = float(val)
    if not math.isfinite(fval) or abs(fval) < 5e-9:
        fval = 0.0
    if decimals <= 0:
        if 0.0 < abs(fval) < 1.0:
            return f"{fval:,.8f}".rstrip("0").rstrip(".")
        return f"{fval:,.0f}"
    if 0.0 < abs(fval) < (10.0 ** (-decimals)):
        s = f"{fval:,.8f}".rstrip("0")
        int_part, _, frac_part = s.partition(".")
        if len(frac_part) < decimals:
            frac_part = frac_part.ljust(decimals, "0")
        return f"{int_part}.{frac_part}"
    return f"{fval:,.{decimals}f}"


def badge_class(val: float) -> str:
    fval = float(val)
    if not math.isfinite(fval):
        return "neu-badge"
    if fval > 1e-4:
        return "pos-badge"
    if fval < -1e-4:
        return "neg-badge"
    return "neu-badge"


def style_pnl_cells(val) -> str:
    if val is None or isinstance(val, (str, bool, list, dict)):
        return ""
    try:
        num = float(val)
    except (TypeError, ValueError):
        return ""
    if math.isnan(num) or not math.isfinite(num):
        return ""
    if num > 1e-4:
        return "color: #00E676; font-weight: 600;"
    if num < -1e-4:
        return "color: #FF3B69; font-weight: 600;"
    return "color: #848E9C;"


def style_status_cells(val) -> str:
    if val == "OPEN":
        return "color: #2962FF; font-weight: 700;"
    if val == "PASSIVE INCOME":
        return "color: #00E676; font-weight: 600;"
    return "color: #848E9C;"


def style_tx_type(val) -> str:
    s = str(val or "")
    if "BUY" in s:
        return "color: #00E676; font-weight: 600;"
    if "SELL" in s:
        return "color: #FF3B69; font-weight: 600;"
    if "SPLIT" in s:
        return "color: #FFAB00; font-weight: 600;"
    if "DRIP" in s or "DIVIDEND" in s or "YIELD" in s:
        return "color: #2962FF; font-weight: 600;"
    return ""


def apply_table_styles(df, rules: list[tuple]):
    """Apply (styler_fn, subset_cols) rules compatibly across pandas versions."""
    styler = df.style
    for fn, subset in rules:
        if not subset:
            continue
        if hasattr(styler, "map"):
            styler = styler.map(fn, subset=subset)
        else:
            styler = styler.applymap(fn, subset=subset)
    return styler
