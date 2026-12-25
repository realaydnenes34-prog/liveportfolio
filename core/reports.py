from datetime import datetime
import io
import math
from fpdf import FPDF
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
import pandas as pd

from config.settings import ASSET_NAMES, DEFAULT_USD_TRY_FALLBACK, TZ_TR
from core.accounting import QTY_ZERO_EPS, clean_zero
from core.formatters import PRIVACY_MASK, fmt_currency, fmt_money, fmt_qty


def _safe_num(val, default: float = 0.0) -> float:
    if val is None or isinstance(val, bool):
        return default
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


_PDF_REPLACEMENTS = {
    "•••••": "*****",
    "₺": "TRY ",
    "•": "-",
    "—": "-",
    "–": "-",
    "→": "->",
    "×": "x",
    "∞": "INF",
    "ğ": "g",
    "Ğ": "G",
    "ş": "s",
    "Ş": "S",
    "ı": "i",
    "İ": "I",
    "ö": "o",
    "Ö": "O",
    "ü": "u",
    "Ü": "U",
    "ç": "c",
    "Ç": "C",
    "â": "a",
    "Â": "A",
}


def _pdf_safe(text) -> str:
    s = str(text or "")
    for src, dst in _PDF_REPLACEMENTS.items():
        s = s.replace(src, dst)
    return s.encode("latin-1", "replace").decode("latin-1")


def _extract_fee_rows(
    portfolio_transactions: dict | None,
    fx_multiplier: float,
    privacy_mode: bool,
    asset_names: dict | None = None,
    portfolio_transactions_try: dict | None = None,
    curr_symbol: str = "$",
    usd_try_rate: float = DEFAULT_USD_TRY_FALLBACK,
) -> list[dict]:
    names_map = asset_names or ASSET_NAMES
    txs_map = portfolio_transactions or {}
    use_try_txs = curr_symbol == "₺" and portfolio_transactions_try is not None
    eff_fx = _safe_num(usd_try_rate, DEFAULT_USD_TRY_FALLBACK)
    if eff_fx <= 0:
        eff_fx = DEFAULT_USD_TRY_FALLBACK
    eff_mult = _safe_num(fx_multiplier, 1.0)
    rows = []
    for ticker, txs in txs_map.items():
        asset = names_map.get(ticker, ticker)
        try_list = (
            portfolio_transactions_try.get(ticker, [])
            if use_try_txs and portfolio_transactions_try is not None
            else []
        )
        for idx_tx, tx in enumerate(txs):
            src_tx = try_list[idx_tx] if idx_tx < len(try_list) else None
            f_usd = _safe_num(tx.get("Fee"), 0.0)
            f_try_val = _safe_num(tx.get("Fee_TRY"), 0.0)
            if curr_symbol == "₺":
                if src_tx is not None:
                    f_disp = _safe_num(src_tx.get("Fee"), 0.0)
                elif f_try_val > 0:
                    f_disp = f_try_val
                else:
                    f_disp = f_usd * eff_mult
            else:
                if f_usd > 0:
                    f_disp = f_usd
                elif f_try_val > 0:
                    f_disp = f_try_val / eff_fx
                else:
                    f_disp = 0.0

            if f_usd > 0 or f_try_val > 0 or f_disp > 0:
                cat = (
                    tx.get("Fee_Type")
                    or (src_tx.get("Fee_Type") if src_tx is not None else None)
                    or "Commission / Tax"
                )
                amt_rounded = round(f_disp, 4) if 0 < f_disp < 0.01 else round(f_disp, 2)
                rows.append(
                    {
                        "Date": str(tx.get("Date", "")),
                        "Ticker": ticker,
                        "Asset": asset,
                        "Category": cat,
                        "Amount": PRIVACY_MASK if privacy_mode else amt_rounded,
                        "Amount_Exact": 0.0 if privacy_mode else f_disp,
                        "Original_TRY": PRIVACY_MASK
                        if privacy_mode
                        else (round(f_try_val, 2) if f_try_val > 0 else 0.0),
                        "Details": PRIVACY_MASK
                        if privacy_mode
                        else tx.get("Note", ""),
                        "_chron_idx": idx_tx,
                    }
                )
    rows.sort(key=lambda r: (r["Date"], r["_chron_idx"]), reverse=True)
    for r in rows:
        r.pop("_chron_idx", None)
    return rows


def _style_sheet(ws, header_fill, header_font, body_font) -> None:
    ws.freeze_panes = "A2"
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 24

    for col_idx in range(1, ws.max_column + 1):
        col_letter = get_column_letter(col_idx)
        max_len = 10
        for row_idx in range(1, ws.max_row + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            if row_idx > 1:
                cell.font = body_font
            val_len = len(str(cell.value or ""))
            if val_len > max_len:
                max_len = val_len
        ws.column_dimensions[col_letter].width = min(max_len + 4, 48)


def generate_excel_report(
    df: pd.DataFrame,
    portfolio_transactions: dict,
    cash_ledger: list[dict],
    cash_summary: dict,
    risk_metrics: dict,
    xirr_pct: float | None,
    scorecard: dict,
    curr_symbol: str,
    fx_multiplier: float,
    cost_method: str,
    usd_try_rate: float,
    privacy_mode: bool = False,
    asset_names: dict | None = None,
    portfolio_transactions_try: dict | None = None,
) -> bytes:
    """Generate a formatted 5-sheet Excel (.xlsx) portfolio & tax workbook."""
    wb = Workbook()
    header_fill = PatternFill("solid", fgColor="161B28")
    header_font = Font(name="Calibri", size=11, bold=True, color="F8FAFC")
    body_font = Font(name="Calibri", size=10, color="1E293B")

    has_df = df is not None and not df.empty
    cash_summary = cash_summary or {}
    risk_metrics = risk_metrics or {}
    scorecard = scorecard or {}
    portfolio_transactions = portfolio_transactions or {}
    total_invested = float(df["Total Cost"].sum()) if has_df else 0.0
    total_current = float(df["Current Value"].sum()) if has_df else 0.0
    total_unreal = float(df["Unrealized P/L"].sum()) if has_df else 0.0
    total_realized = float(df["Realized P/L"].sum()) if has_df else 0.0
    total_div = float(df["Dividends"].sum()) if has_df else 0.0
    total_net = float(df["Total Net Return"].sum()) if has_df else 0.0
    fee_rows_unmasked = _extract_fee_rows(
        portfolio_transactions,
        fx_multiplier,
        False,
        asset_names=asset_names,
        portfolio_transactions_try=portfolio_transactions_try,
        curr_symbol=curr_symbol,
        usd_try_rate=usd_try_rate,
    )
    total_fees_extracted = sum(
        float(fr.get("Amount_Exact", 0.0) or 0.0) for fr in fee_rows_unmasked
    )
    total_fees = (
        total_fees_extracted
        if portfolio_transactions
        else (float(df["Fees & Tax"].sum()) if has_df else 0.0)
    )
    if curr_symbol == "₺":
        raw_try_cash = cash_summary.get("total_cash_try")
        if (
            raw_try_cash is not None
            and not isinstance(raw_try_cash, bool)
            and math.isfinite(_safe_num(raw_try_cash, float("nan")))
        ):
            idle_cash_disp = _safe_num(raw_try_cash, 0.0)
        else:
            idle_cash_disp = _safe_num(cash_summary.get("total_cash_usd"), 0.0) * _safe_num(fx_multiplier, 1.0)
    else:
        idle_cash_disp = _safe_num(cash_summary.get("total_cash_usd"), 0.0) * _safe_num(fx_multiplier, 1.0)

    # 1. Executive Summary
    ws_sum = wb.active
    ws_sum.title = "Executive Summary"
    ws_sum.append(["Metric", "Value", "Details"])
    gen_ts = datetime.now(TZ_TR).strftime("%Y-%m-%d %H:%M UTC+3")
    be_cnt = int(_safe_num(scorecard.get("breakeven"), 0))
    wl_sum = (
        f"{scorecard.get('wins', 0)}W / {scorecard.get('losses', 0)}L / {be_cnt}BE"
        if be_cnt > 0
        else f"{scorecard.get('wins', 0)}W / {scorecard.get('losses', 0)}L"
    )
    pf_num = _safe_num(scorecard.get("profit_factor"), 0.0)
    pf_disp = "INF" if math.isinf(float(scorecard.get("profit_factor", 0.0) or 0.0)) else round(pf_num, 2)
    summary_rows = [
        ("Report Generated", gen_ts, "Live Portfolio Pro Terminal"),
        ("Reporting Currency", curr_symbol, f"USD/TRY Spot: {usd_try_rate:,.2f}"),
        ("Cost Basis Method", cost_method, "WAC or FIFO accounting engine"),
        ("Privacy Mode", "ENABLED" if privacy_mode else "OFF", "Masks personal balances when enabled"),
        ("Active Portfolio Value", fmt_money(total_current, curr_symbol, privacy_mode), "Live market value of open holdings"),
        ("Active Cost Basis", fmt_money(total_invested, curr_symbol, privacy_mode), f"{cost_method} remaining basis"),
        ("Open P/L", fmt_currency(total_unreal, curr_symbol, privacy_mode), f"{(total_unreal / total_invested * 100.0) if total_invested > 0 else 0.0:+.2f}%"),
        ("Realized P/L (Net)", fmt_currency(total_realized, curr_symbol, privacy_mode), "After withholding tax & commissions"),
        ("Dividends & Yield", fmt_money(total_div, curr_symbol, privacy_mode), "Cash dividends, yield & DRIP"),
        ("Total Tax & Fees Paid", PRIVACY_MASK if privacy_mode else (f"-{curr_symbol}{total_fees:,.4f}" if 0 < total_fees < 0.01 else f"-{curr_symbol}{total_fees:,.2f}"), "Withholding tax + brokerage commissions"),
        ("All-Time Net Profit", fmt_currency(total_net, curr_symbol, privacy_mode), "Cumulative net profit"),
        ("Idle Cash Balance", fmt_money(idle_cash_disp, curr_symbol, privacy_mode), f"USD ${cash_summary.get('usd_cash', 0.0):,.2f} / TRY {cash_summary.get('try_cash', 0.0):,.2f}" if not privacy_mode else PRIVACY_MASK),
        ("Time-Weighted Return (TWR)", f"{risk_metrics.get('twr_total_pct', 0.0):+.2f}%", f"Annualized: {risk_metrics.get('twr_ann_pct', 0.0):+.2f}%"),
        ("Money-Weighted Return (XIRR)", f"{xirr_pct:+.2f}%" if xirr_pct is not None else "N/A", "Annualized internal rate of return"),
        ("Max Drawdown", f"{risk_metrics.get('max_drawdown_pct', 0.0):.2f}%", f"Sharpe: {risk_metrics.get('sharpe_ratio', 0.0):.2f} | Sortino: {risk_metrics.get('sortino_ratio', 0.0):.2f}"),
        ("Realized Win Rate", f"{scorecard.get('win_rate_pct', 0.0):.1f}%", f"{wl_sum} | Profit Factor: {pf_disp}"),
    ]
    for r in summary_rows:
        ws_sum.append(list(r))
    _style_sheet(ws_sum, header_fill, header_font, body_font)

    # 2. Holdings
    ws_hold = wb.create_sheet("Holdings")
    ws_hold.append(
        [
            "Ticker",
            "Asset",
            "Class",
            "Status",
            "Weight (%)",
            "Quantity",
            f"Avg Cost ({curr_symbol})",
            f"Market Price ({curr_symbol})",
            "Daily (%)",
            f"Cost Basis ({curr_symbol})",
            f"Market Value ({curr_symbol})",
            f"Open P/L ({curr_symbol})",
            "Open P/L (%)",
            f"Realized P/L ({curr_symbol})",
            f"Dividends ({curr_symbol})",
            f"Net Return ({curr_symbol})",
            "Total ROI (%)",
        ]
    )
    if has_df:
        for _, row in df.iterrows():
            ws_hold.append(
                [
                    row["Ticker"],
                    row["Asset"],
                    row.get("Asset Class", ""),
                    row["Status"],
                    round(float(row.get("Weight (%)", 0.0)), 2),
                    PRIVACY_MASK if privacy_mode else round(float(row["Quantity"]), 8),
                    PRIVACY_MASK if privacy_mode else (
                        round(float(row["Avg. Cost"]), 6)
                        if 0 < abs(float(row["Avg. Cost"])) < 1.0
                        else round(float(row["Avg. Cost"]), 4)
                    ),
                    (
                        round(float(row["Current Price"]), 6)
                        if 0 < abs(float(row["Current Price"])) < 1.0
                        else round(float(row["Current Price"]), 4)
                    ),
                    round(float(row["Daily Change (%)"]), 2),
                    PRIVACY_MASK if privacy_mode else round(float(row["Total Cost"]), 2),
                    PRIVACY_MASK if privacy_mode else round(float(row["Current Value"]), 2),
                    PRIVACY_MASK if privacy_mode else round(float(row["Unrealized P/L"]), 2),
                    round(float(row["Unrealized P/L (%)"]), 2),
                    PRIVACY_MASK if privacy_mode else round(float(row["Realized P/L"]), 2),
                    PRIVACY_MASK if privacy_mode else round(float(row["Dividends"]), 2),
                    PRIVACY_MASK if privacy_mode else round(float(row["Total Net Return"]), 2),
                    round(float(row["Total ROI (%)"]), 2),
                ]
            )
    _style_sheet(ws_hold, header_fill, header_font, body_font)

    # 3. Tax & Fees
    ws_tax = wb.create_sheet("Tax & Fees")
    ws_tax.append(["Date", "Ticker", "Asset", "Category", f"Amount ({curr_symbol})", "Original TRY", "Details"])
    for fr in _extract_fee_rows(
        portfolio_transactions,
        fx_multiplier,
        privacy_mode,
        asset_names=asset_names,
        portfolio_transactions_try=portfolio_transactions_try,
        curr_symbol=curr_symbol,
        usd_try_rate=usd_try_rate,
    ):
        ws_tax.append(
            [
                fr["Date"],
                fr["Ticker"],
                fr["Asset"],
                fr["Category"],
                fr["Amount"],
                fr["Original_TRY"],
                fr["Details"],
            ]
        )
    _style_sheet(ws_tax, header_fill, header_font, body_font)

    # 4. Transaction Ledger
    ws_tx = wb.create_sheet("Transaction Ledger")
    ws_tx.append(
        [
            "Date",
            "Ticker",
            "Asset",
            "Action",
            "Quantity",
            f"Cost Change ({curr_symbol})",
            f"Post-Trade Avg Cost ({curr_symbol})",
            f"Fee / Tax ({curr_symbol})",
            f"Realized P/L ({curr_symbol})",
            f"Dividend ({curr_symbol})",
            "Original TRY",
            "Note",
        ]
    )
    tx_items = []
    names_map = asset_names or ASSET_NAMES
    use_try_txs = curr_symbol == "₺" and portfolio_transactions_try is not None
    for tkr, txs in portfolio_transactions.items():
        asset = names_map.get(tkr, tkr)
        try_list = (
            portfolio_transactions_try.get(tkr, [])
            if use_try_txs and portfolio_transactions_try is not None
            else []
        )
        for idx_tx, tx in enumerate(txs):
            src_tx = try_list[idx_tx] if idx_tx < len(try_list) else None
            tx_items.append((tkr, asset, tx, src_tx, idx_tx))
    tx_items.sort(key=lambda x: (str(x[2].get("Date", "")), x[4]), reverse=True)
    for tkr, asset, tx, src_tx, _idx_tx in tx_items:
        src = src_tx if src_tx is not None else tx
        disp_mult = 1.0 if src_tx is not None else _safe_num(fx_multiplier, 1.0)
        try_amt_raw = tx.get("TRY_Amount")
        try_amt_val = _safe_num(try_amt_raw, 0.0) if try_amt_raw is not None else None
        raw_act = str(tx.get("Action", "")).upper()
        act_disp = (
            f"SPLIT ({_safe_num(tx.get('Ratio'), 1.0):g}x)"
            if raw_act == "SPLIT"
            else tx.get("Action", "")
        )
        f_usd = _safe_num(tx.get("Fee"), 0.0)
        f_try_val = _safe_num(tx.get("Fee_TRY"), 0.0)
        eff_fx_row = _safe_num(usd_try_rate, DEFAULT_USD_TRY_FALLBACK)
        if eff_fx_row <= 0:
            eff_fx_row = DEFAULT_USD_TRY_FALLBACK
        if curr_symbol == "₺":
            if src_tx is not None:
                fee_disp = _safe_num(src_tx.get("Fee"), 0.0)
            elif f_try_val > 0:
                fee_disp = f_try_val
            else:
                fee_disp = f_usd * disp_mult
        else:
            if f_usd > 0:
                fee_disp = f_usd
            elif f_try_val > 0:
                fee_disp = f_try_val / eff_fx_row
            else:
                fee_disp = 0.0
        fee_out = round(fee_disp, 4) if 0 < fee_disp < 0.01 else clean_zero(fee_disp)
        ws_tx.append(
            [
                str(tx.get("Date", "")),
                tkr,
                asset,
                act_disp,
                PRIVACY_MASK if privacy_mode else clean_zero(tx.get("Quantity", 0.0), eps=QTY_ZERO_EPS),
                PRIVACY_MASK if privacy_mode else clean_zero(_safe_num(src.get("Total_Cost"), 0.0) * disp_mult),
                PRIVACY_MASK if privacy_mode else clean_zero(_safe_num(src.get("Running_Avg_Cost"), 0.0) * disp_mult),
                PRIVACY_MASK if privacy_mode else fee_out,
                PRIVACY_MASK if privacy_mode else clean_zero(_safe_num(src.get("Realized_Profit"), 0.0) * disp_mult),
                PRIVACY_MASK if privacy_mode else clean_zero(_safe_num(src.get("Dividend"), 0.0) * disp_mult),
                PRIVACY_MASK if privacy_mode else (abs(try_amt_val) if try_amt_val is not None else "-"),
                PRIVACY_MASK if privacy_mode else tx.get("Note", ""),
            ]
        )
    _style_sheet(ws_tx, header_fill, header_font, body_font)

    # 5. Cash Ledger
    ws_cash = wb.create_sheet("Cash Ledger")
    ws_cash.append(["Date", "Type", "Currency", "Amount", "Note"])
    for ce in sorted(
        enumerate(cash_ledger or []),
        key=lambda p: (str(p[1].get("Date", "")), p[0]),
        reverse=True,
    ):
        ce_row = ce[1]
        ws_cash.append(
            [
                ce_row.get("Date", ""),
                ce_row.get("Type", ""),
                ce_row.get("Currency", "USD"),
                PRIVACY_MASK if privacy_mode else _safe_num(ce_row.get("Amount"), 0.0),
                PRIVACY_MASK if privacy_mode else ce_row.get("Note", ""),
            ]
        )
    _style_sheet(ws_cash, header_fill, header_font, body_font)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def generate_pdf_statement(
    df: pd.DataFrame | None,
    portfolio_transactions: dict | None,
    cash_summary: dict | None,
    risk_metrics: dict | None,
    xirr_pct: float | None,
    scorecard: dict | None,
    curr_symbol: str,
    fx_multiplier: float,
    cost_method: str,
    usd_try_rate: float,
    privacy_mode: bool = False,
    asset_names: dict | None = None,
    portfolio_transactions_try: dict | None = None,
) -> bytes:
    """Generate an executive A4 PDF Portfolio & Tax Statement."""
    has_df = df is not None and not df.empty
    cash_summary = cash_summary or {}
    risk_metrics = risk_metrics or {}
    scorecard = scorecard or {}
    portfolio_transactions = portfolio_transactions or {}

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()

    # Header banner
    pdf.set_fill_color(22, 27, 40)
    pdf.rect(0, 0, 210, 28, "F")
    pdf.set_xy(14, 7)
    pdf.set_font("Helvetica", "B", 15)
    pdf.set_text_color(248, 250, 252)
    pdf.cell(0, 7, "LIVE PORTFOLIO PRO - EXECUTIVE STATEMENT", new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(180, 194, 212)
    gen_ts = datetime.now(TZ_TR).strftime("%Y-%m-%d %H:%M UTC+3")
    ccy_lbl = "USD ($)" if curr_symbol == "$" else "TRY"
    pdf.cell(
        0,
        5,
        _pdf_safe(
            f"Generated: {gen_ts}  |  Currency: {ccy_lbl}  |  Cost Engine: AUTO-{cost_method}  |  USD/TRY: {usd_try_rate:,.2f}"
        ),
        new_x="LMARGIN",
        new_y="NEXT",
    )

    pdf.ln(8)
    pdf.set_text_color(15, 23, 42)

    def _section_title(title: str) -> None:
        pdf.set_font("Helvetica", "B", 11)
        pdf.set_text_color(41, 98, 255)
        pdf.cell(0, 7, _pdf_safe(title), new_x="LMARGIN", new_y="NEXT")
        pdf.set_draw_color(203, 213, 225)
        pdf.line(14, pdf.get_y(), 196, pdf.get_y())
        pdf.ln(2)
        pdf.set_text_color(15, 23, 42)

    total_invested = float(df["Total Cost"].sum()) if has_df else 0.0
    total_current = float(df["Current Value"].sum()) if has_df else 0.0
    total_unreal = float(df["Unrealized P/L"].sum()) if has_df else 0.0
    total_realized = float(df["Realized P/L"].sum()) if has_df else 0.0
    total_div = float(df["Dividends"].sum()) if has_df else 0.0
    total_net = float(df["Total Net Return"].sum()) if has_df else 0.0
    if curr_symbol == "₺":
        raw_try_cash = cash_summary.get("total_cash_try")
        if (
            raw_try_cash is not None
            and not isinstance(raw_try_cash, bool)
            and math.isfinite(_safe_num(raw_try_cash, float("nan")))
        ):
            idle_cash_disp = _safe_num(raw_try_cash, 0.0)
        else:
            idle_cash_disp = _safe_num(cash_summary.get("total_cash_usd"), 0.0) * _safe_num(fx_multiplier, 1.0)
    else:
        idle_cash_disp = _safe_num(cash_summary.get("total_cash_usd"), 0.0) * _safe_num(fx_multiplier, 1.0)

    _section_title("1. ACCOUNT & RISK SUMMARY")
    pf_val = float(scorecard.get("profit_factor", 0.0) or 0.0)
    pf_str = "INF" if math.isinf(pf_val) else f"{pf_val:.2f}"
    kv_pairs = [
        ("Active Portfolio Value", _pdf_safe(fmt_money(total_current, curr_symbol, privacy_mode))),
        ("Active Cost Basis", _pdf_safe(fmt_money(total_invested, curr_symbol, privacy_mode))),
        ("Open P/L", _pdf_safe(f"{fmt_currency(total_unreal, curr_symbol, privacy_mode)} ({(total_unreal / total_invested * 100.0) if total_invested > 0 else 0.0:+.2f}%)")),
        ("Realized P/L (Net)", _pdf_safe(fmt_currency(total_realized, curr_symbol, privacy_mode))),
        ("Dividends & Yield", _pdf_safe(fmt_money(total_div, curr_symbol, privacy_mode))),
        ("All-Time Net Profit", _pdf_safe(fmt_currency(total_net, curr_symbol, privacy_mode))),
        ("Idle Cash Balance", _pdf_safe(fmt_money(idle_cash_disp, curr_symbol, privacy_mode))),
        ("TWR / XIRR", _pdf_safe(f"{risk_metrics.get('twr_total_pct', 0.0):+.2f}% / {f'{xirr_pct:+.2f}%' if xirr_pct is not None else 'N/A'}")),
        ("Max Drawdown", _pdf_safe(f"{risk_metrics.get('max_drawdown_pct', 0.0):.2f}%")),
        ("Sharpe / Sortino", _pdf_safe(f"{risk_metrics.get('sharpe_ratio', 0.0):.2f} / {risk_metrics.get('sortino_ratio', 0.0):.2f}")),
        ("Win Rate / Profit Factor", _pdf_safe(f"{scorecard.get('win_rate_pct', 0.0):.1f}% / {pf_str}")),
        ("Avg Hold Duration", _pdf_safe(f"{scorecard.get('avg_holding_days', 0.0):.0f} days")),
    ]

    pdf.set_font("Helvetica", "", 9)
    col_w = 91
    for i in range(0, len(kv_pairs), 2):
        left_k, left_v = kv_pairs[i]
        right_k, right_v = kv_pairs[i + 1] if i + 1 < len(kv_pairs) else ("", "")
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.cell(44, 6, left_k + ":", border="B")
        pdf.set_font("Helvetica", "", 8.5)
        pdf.cell(47, 6, left_v, border="B")
        if right_k:
            pdf.set_font("Helvetica", "B", 8.5)
            pdf.cell(44, 6, right_k + ":", border="B")
            pdf.set_font("Helvetica", "", 8.5)
            pdf.cell(47, 6, right_v, border="B", new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.ln(6)

    pdf.ln(5)
    _section_title("2. HOLDINGS & HISTORICAL ASSETS")
    headers = ["Asset", "Status", "Qty", "Value", "Net Return", "ROI %"]
    widths = [64, 24, 22, 26, 28, 18]

    pdf.set_fill_color(241, 245, 249)
    pdf.set_font("Helvetica", "B", 8)
    for h, w in zip(headers, widths):
        pdf.cell(w, 6.5, h, border=1, fill=True)
    pdf.ln()

    pdf.set_font("Helvetica", "", 7.8)
    if has_df:
        for _, row in df.iterrows():
            asset_short = _pdf_safe(str(row["Asset"]))[:34]
            status_txt = _pdf_safe(row["Status"])
            qty_txt = fmt_qty(float(row["Quantity"]), privacy_mode=privacy_mode)
            val_txt = _pdf_safe(fmt_money(float(row["Current Value"]), curr_symbol, privacy_mode))
            net_txt = _pdf_safe(fmt_currency(float(row["Total Net Return"]), curr_symbol, privacy_mode))
            roi_txt = f"{float(row['Total ROI (%)']):+.1f}%"
            for txt, w in zip([asset_short, status_txt, qty_txt, val_txt, net_txt, roi_txt], widths):
                pdf.cell(w, 5.5, _pdf_safe(txt), border=1)
            pdf.ln()

    pdf.ln(5)
    _section_title("3. TAX & COMMISSION SUMMARY")
    fee_rows = _extract_fee_rows(
        portfolio_transactions,
        fx_multiplier,
        privacy_mode,
        asset_names=asset_names,
        portfolio_transactions_try=portfolio_transactions_try,
        curr_symbol=curr_symbol,
        usd_try_rate=usd_try_rate,
    )
    fee_rows_unmasked = (
        fee_rows
        if not privacy_mode
        else _extract_fee_rows(
            portfolio_transactions,
            fx_multiplier,
            False,
            asset_names=asset_names,
            portfolio_transactions_try=portfolio_transactions_try,
            curr_symbol=curr_symbol,
            usd_try_rate=usd_try_rate,
        )
    )
    by_cat: dict[str, float] = {}
    for fr in fee_rows_unmasked:
        f_disp = float(fr.get("Amount_Exact", 0.0) or 0.0)
        if f_disp > 0:
            cat = str(fr.get("Category") or "Commission / Tax")
            by_cat[cat] = by_cat.get(cat, 0.0) + f_disp

    total_fees_disp = sum(by_cat.values())
    if curr_symbol == "₺":
        deducted_fees_disp = total_fees_disp
    else:
        deducted_fees_disp = (
            sum(
                _safe_num(tx.get("Fee"), 0.0)
                for txs in portfolio_transactions.values()
                for tx in txs
            )
            * _safe_num(fx_multiplier, 1.0)
        )
    gross_before_fees = total_net + deducted_fees_disp
    fee_drag = (
        (deducted_fees_disp / gross_before_fees * 100.0)
        if gross_before_fees > 0
        else 0.0
    )

    pdf.set_font("Helvetica", "", 8.5)
    for cat, amt in sorted(by_cat.items(), key=lambda kv: -kv[1]):
        amt_str = "*****" if privacy_mode else _pdf_safe(fmt_money(amt, curr_symbol, False))
        share = (amt / total_fees_disp * 100.0) if total_fees_disp > 0 else 0.0
        pdf.cell(95, 5.5, _pdf_safe(cat), border="B")
        pdf.cell(45, 5.5, amt_str, border="B")
        pdf.cell(42, 5.5, f"{share:.1f}% of fees", border="B", new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("Helvetica", "B", 8.5)
    tot_fee_str = "*****" if privacy_mode else _pdf_safe(fmt_money(total_fees_disp, curr_symbol, False))
    pdf.cell(95, 6, "Total Tax & Commissions", border="B")
    pdf.cell(45, 6, tot_fee_str, border="B")
    pdf.cell(42, 6, f"{fee_drag:.2f}% fee drag ({len(fee_rows)} items)", border="B", new_x="LMARGIN", new_y="NEXT")

    pdf.ln(6)
    pdf.set_font("Helvetica", "I", 7.5)
    pdf.set_text_color(100, 116, 139)
    pdf.cell(
        0,
        5,
        _pdf_safe("Generated by Live Portfolio Pro Terminal. Market prices via Yahoo Finance; informational statement only."),
        new_x="LMARGIN",
        new_y="NEXT",
    )

    return bytes(pdf.output())
