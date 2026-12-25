import base64
from datetime import date, datetime, timezone
import hashlib
import io
import json
import math
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch
import urllib.error
from openpyxl import load_workbook
import pandas as pd
from streamlit.testing.v1 import AppTest

from config.settings import (
    ASSET_NAMES,
    RISK_FREE_RATE,
    RISK_FREE_RATE_TRY,
    TROY_OUNCE_TO_GRAM,
    get_default_risk_free_rate,
)
from core.accounting import (
    TX_ACTION_PRIORITY,
    compute_available_qty,
    run_accounting_engine,
    run_try_accounting_engine,
    sell_qty_tolerance,
    sort_raw_transactions,
)
from core.analytics import (
    build_ta_trade_markers,
    classify_watchlist_alert,
    compute_trade_scorecard,
    compute_twr_and_risk,
    compute_xirr,
)
from core.formatters import (
    PRIVACY_MASK,
    apply_table_styles,
    fmt_currency,
    fmt_money,
    fmt_pct,
    fmt_qty,
    style_pnl_cells,
)
from core.indicators import (
    classify_rsi_signal,
    compute_bollinger_bands,
    compute_ema,
    compute_macd,
    compute_rsi,
    compute_sma,
)
from core.market_hours import (
    get_bist_market_holidays,
    get_exchange_today,
    get_market_statuses,
    get_us_market_holidays,
    is_market_active_for_ticker,
)
from core.rebalance import (
    build_cash_entry_for_trade,
    compute_cash_balances,
    compute_exposure_breakdown,
    compute_rebalance_plan,
    remove_linked_cash_for_trade,
    sync_linked_cash_on_trade_update,
)
from core.reports import _extract_fee_rows, generate_excel_report, generate_pdf_statement
from data.demo_data import build_demo_portfolio_store
from data.store import (
    _parse_date_flexible,
    _parse_float_flexible,
    backup_corrupt_file,
    build_merged_asset_names,
    build_sample_csv_template,
    delete_cash_entry,
    delete_transaction_entry,
    find_duplicate_transactions,
    load_portfolio_store,
    load_portfolio_store_safe,
    merge_transactions,
    normalize_store_data,
    parse_csv_transactions,
    remove_manual_price_override,
    resolve_ticker_meta,
    save_portfolio_store,
    set_manual_price_override,
    update_cash_entry,
    update_transaction_entry,
    validate_cash_entry,
    validate_merged_transactions,
    validate_store_data,
    validate_ticker_ledger_sequence,
    validate_transaction_entry,
)
import services.market_data as market_data_svc
import services.tefas as tefas_svc
import services.workspace as workspace_svc
from ui.charts import _load_ts_chart_template, build_sparkline_svg
import ui.tabs.cash_rebalance_tab as cash_tab_mod
import ui.tabs.ledger_tab as ledger_tab_mod
import ui.tabs.performance_tab as performance_tab_mod
import ui.tabs.simulator_tab as sim_tab_mod
import ui.tabs.tax_passive_tab as tax_tab_mod
import ui.tabs.technical_tab as technical_tab_mod
import ui.tabs.watchlist_tab as watchlist_tab_mod


SAMPLE_LEDGER_TRANSACTIONS = {
    "GRID": [
        {"Date": "2025-11-03", "Action": "BUY", "Quantity": 4.0, "Gross_Amount": 560.0, "Fee": 1.5},
        {"Date": "2026-02-10", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 360.0, "Fee": 1.5},
        {"Date": "2026-04-01", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 170.0, "Fee": 1.5},
        {"Date": "2026-07-01", "Action": "DRIP", "Quantity": 0.02, "Dividend": 3.0, "Fee": 0.0},
        {"Date": "2026-08-15", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 4.5, "Fee": 0.0},
        {"Date": "2026-09-30", "Action": "DRIP", "Quantity": 0.03, "Dividend": 5.0, "Fee": 0.0},
        {"Date": "2026-10-15", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 190.0, "Fee": 1.5},
    ],
    "GC=F": [
        {"Date": "2025-12-01", "Action": "BUY", "Quantity": 5.0, "Gross_Amount": 450.0, "Fee": 0.0},
        {"Date": "2026-06-15", "Action": "SELL", "Quantity": 5.0, "Gross_Proceeds": 600.0, "Fee": 0.0},
    ],
    "IOG": [
        {"Date": "2025-10-15", "Action": "BUY", "Quantity": 100.0, "Gross_Amount": 200.0, "Fee": 0.0},
        {"Date": "2026-03-20", "Action": "SELL", "Quantity": 100.0, "Gross_Proceeds": 160.0, "Fee": 2.0, "Fee_TRY": 80.0, "Fee_Type": "Withholding Tax"},
    ],
    "ASELS.IS": [
        {"Date": "2026-01-20", "Action": "BUY", "Quantity": 30.0, "Gross_Amount": 120.0, "Fee": 0.0, "TRY_Amount": 5400.0},
        {"Date": "2026-05-05", "Action": "SELL", "Quantity": 10.0, "Gross_Proceeds": 45.0, "Fee": 0.0, "TRY_Amount": -2025.0},
    ],
    "USD_NEMA": [
        {"Date": "2026-06-30", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 12.0, "Fee": 1.2, "Fee_Type": "Withholding Tax"},
    ],
}

SAMPLE_BASELINE_PER_TICKER = {
    "GRID": {"count": 7, "final_qty": 4.05, "final_avg_cost": 153.894395, "sum_total_cost": 623.2723, "sum_realized_profit": 49.2723, "sum_dividend": 12.5, "sum_fee": 6.0},
    "GC=F": {"count": 2, "final_qty": 0.0, "final_avg_cost": 90.0, "sum_total_cost": 0.0, "sum_realized_profit": 150.0, "sum_dividend": 0.0, "sum_fee": 0.0},
    "IOG": {"count": 2, "final_qty": 0.0, "final_avg_cost": 2.0, "sum_total_cost": 0.0, "sum_realized_profit": -42.0, "sum_dividend": 0.0, "sum_fee": 2.0},
    "ASELS.IS": {"count": 2, "final_qty": 20.0, "final_avg_cost": 4.0, "sum_total_cost": 80.0, "sum_realized_profit": 5.0, "sum_dividend": 0.0, "sum_fee": 0.0},
    "USD_NEMA": {"count": 1, "final_qty": 0.0, "final_avg_cost": 0.0, "sum_total_cost": 0.0, "sum_realized_profit": 0.0, "sum_dividend": 10.8, "sum_fee": 1.2},
}


class AccountingParityTest(unittest.TestCase):
    def test_exact_baseline_parity(self):
        processed = run_accounting_engine(SAMPLE_LEDGER_TRANSACTIONS)
        self.assertEqual(len(processed), 5)
        total_tx = sum(len(v) for v in processed.values())
        self.assertEqual(total_tx, 14)

        for ticker, expected in SAMPLE_BASELINE_PER_TICKER.items():
            rows = processed[ticker]
            self.assertEqual(len(rows), expected["count"], msg=ticker)
            self.assertAlmostEqual(rows[-1]["Running_Qty"], expected["final_qty"], places=8, msg=ticker)
            self.assertAlmostEqual(rows[-1]["Running_Avg_Cost"], expected["final_avg_cost"], places=5, msg=ticker)
            self.assertAlmostEqual(sum(r["Total_Cost"] for r in rows), expected["sum_total_cost"], places=4, msg=ticker)
            self.assertAlmostEqual(sum(r["Realized_Profit"] for r in rows), expected["sum_realized_profit"], places=4, msg=ticker)
            self.assertAlmostEqual(sum(r["Dividend"] for r in rows), expected["sum_dividend"], places=4, msg=ticker)
            self.assertAlmostEqual(sum(r["Fee"] for r in rows), expected["sum_fee"], places=4, msg=ticker)


class MarketHoursTest(unittest.TestCase):
    def test_us_and_bist_sessions(self):
        dt_pre_us_open_bist = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
        st_1 = get_market_statuses(dt_pre_us_open_bist)
        self.assertEqual(st_1["US"]["label"], "PRE-MKT")
        self.assertEqual(st_1["BIST"]["label"], "OPEN")

        dt_open_us_closed_bist = datetime(2026, 12, 9, 15, 30, tzinfo=timezone.utc)
        st_2 = get_market_statuses(dt_open_us_closed_bist)
        self.assertEqual(st_2["US"]["label"], "OPEN")
        self.assertEqual(st_2["BIST"]["label"], "CLOSED")

        dt_after_us = datetime(2026, 12, 9, 22, 0, tzinfo=timezone.utc)
        st_3 = get_market_statuses(dt_after_us)
        self.assertEqual(st_3["US"]["label"], "AFTER-HRS")

        dt_pre_bist = datetime(2026, 12, 9, 6, 50, tzinfo=timezone.utc)
        st_4 = get_market_statuses(dt_pre_bist)
        self.assertEqual(st_4["BIST"]["label"], "PRE-OPEN")

        dt_weekend = datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc)
        st_5 = get_market_statuses(dt_weekend)
        self.assertEqual(st_5["US"]["label"], "CLOSED")
        self.assertEqual(st_5["BIST"]["label"], "CLOSED")


class FormattersAndPrivacyTest(unittest.TestCase):
    def test_currency_and_privacy_masking(self):
        self.assertEqual(fmt_currency(125.4, "$", False), "+$125.40")
        self.assertEqual(fmt_currency(-42.5, "₺", False), "-₺42.50")
        self.assertEqual(fmt_currency(125.4, "$", True), PRIVACY_MASK)

        self.assertEqual(fmt_money(1234.5, "$", False), "$1,234.50")
        self.assertEqual(fmt_money(1234.5, "$", True), PRIVACY_MASK)

        self.assertEqual(fmt_pct(12.345), "+12.35%")
        self.assertEqual(fmt_qty(3.456789, False), "3.4568")
        self.assertEqual(fmt_qty(3.456789, True), PRIVACY_MASK)

    def test_style_pnl_cells_safety(self):
        self.assertIn("#00E676", style_pnl_cells(10.0))
        self.assertIn("#FF3B69", style_pnl_cells(-5.0))
        self.assertEqual(style_pnl_cells(PRIVACY_MASK), "")
        self.assertEqual(style_pnl_cells(None), "")


class SparklineAndKeepAliveTest(unittest.TestCase):
    def test_sparkline_svg_modes(self):
        up_svg = build_sparkline_svg([100.0, 102.0, 105.0])
        self.assertIn("#00E676", up_svg)
        self.assertIn("<polyline", up_svg)

        down_svg = build_sparkline_svg([105.0, 103.0, 99.0])
        self.assertIn("#FF3B69", down_svg)

        flat_svg = build_sparkline_svg([100.0, 100.0, 100.0])
        self.assertIn("#00E676", flat_svg)

        empty_svg = build_sparkline_svg([])
        self.assertIn("<line", empty_svg)

    def test_keep_alive_markers_present_in_ui_header(self):
        root = pathlib.Path(__file__).resolve().parent.parent
        keep_alive_src = (root / "scripts" / "keep_alive.py").read_text(encoding="utf-8")
        header_src = (root / "ui" / "header.py").read_text(encoding="utf-8")

        self.assertIn('PRIMARY_MARKER = "LIVE PORTFOLIO PRO"', keep_alive_src)
        self.assertIn('SECONDARY_MARKER = "TERMINAL SETTINGS"', keep_alive_src)
        self.assertIn("LIVE PORTFOLIO PRO", header_src)
        self.assertIn("TERMINAL SETTINGS", header_src)


class Phase2AnalyticsAndIndicatorsTest(unittest.TestCase):
    def test_xirr_synthetic_and_real_ledger(self):
        synth = {
            "TEST": [
                {"Date": "2025-01-01", "Action": "BUY", "Quantity": 1.0, "Total_Cost": 100.0, "Realized_Profit": 0.0, "Dividend": 0.0},
            ]
        }
        xirr_synth = compute_xirr(synth, active_portfolio_value_usd=120.0, as_of_date=date(2026, 1, 1))
        self.assertIsNotNone(xirr_synth)
        self.assertAlmostEqual(xirr_synth, 20.0, places=2)

        processed = run_accounting_engine(SAMPLE_LEDGER_TRANSACTIONS)
        xirr_sample = compute_xirr(processed, active_portfolio_value_usd=800.0, as_of_date=date(2026, 12, 12))
        self.assertIsNotNone(xirr_sample)
        self.assertTrue(math.isfinite(xirr_sample))

    def test_twr_drawdown_and_benchmark_metrics(self):
        idx = pd.date_range("2026-01-01", periods=6, freq="B")
        vals = [100.0, 110.0, 121.0, 108.9, 119.79, 131.769]
        df_hist = pd.DataFrame(
            {
                "Active_Cost": [100.0] * 6,
                "Active_Value": vals,
                "Total_Net_Profit": [v - 100.0 for v in vals],
                "Benchmark (%)": [(v - 100.0) for v in vals],
            },
            index=idx,
        )
        tx = {"TEST": [{"Date": "2026-01-01", "Action": "BUY", "Total_Cost": 100.0}]}
        res = compute_twr_and_risk(df_hist, tx, risk_free_rate=RISK_FREE_RATE)
        m = res["metrics"]
        self.assertAlmostEqual(m["twr_total_pct"], 31.769, places=2)
        self.assertAlmostEqual(m["max_drawdown_pct"], -10.0, places=2)
        self.assertIsNotNone(m["recovery_date"])
        self.assertAlmostEqual(m["beta"], 1.0, places=4)
        self.assertEqual(m["trough_date"], idx[3])

    def test_trade_scorecard_real_ledger(self):
        processed = run_accounting_engine(SAMPLE_LEDGER_TRANSACTIONS)
        sc = compute_trade_scorecard(processed, ASSET_NAMES)
        self.assertEqual(sc["total_sells"], 5)
        self.assertEqual(sc["wins"], 4)
        self.assertEqual(sc["losses"], 1)
        self.assertAlmostEqual(sc["win_rate_pct"], 80.0, places=2)
        self.assertEqual(sc["best_trade"]["ticker"], "GC=F")
        self.assertEqual(sc["worst_trade"]["ticker"], "IOG")
        self.assertGreater(sc["profit_factor"], 4.0)

    def test_technical_indicators(self):
        s_up = pd.Series([float(i) for i in range(100, 150)])
        s_dn = pd.Series([float(i) for i in range(150, 100, -1)])
        s_flat = pd.Series([100.0] * 40)

        sma20 = compute_sma(s_up, 20)
        ema50 = compute_ema(s_up, 50)
        self.assertEqual(len(sma20), 50)
        self.assertEqual(len(ema50), 50)

        upper, mid, lower = compute_bollinger_bands(s_up, 20, 2.0)
        valid_bb = upper.notna() & mid.notna() & lower.notna()
        self.assertTrue((upper[valid_bb] >= mid[valid_bb]).all())
        self.assertTrue((mid[valid_bb] >= lower[valid_bb]).all())

        rsi_up = compute_rsi(s_up, 14).dropna()
        rsi_dn = compute_rsi(s_dn, 14).dropna()
        rsi_fl = compute_rsi(s_flat, 14).dropna()
        self.assertTrue(((rsi_up >= 0.0) & (rsi_up <= 100.0)).all())
        self.assertGreater(float(rsi_up.iloc[-1]), 95.0)
        self.assertLess(float(rsi_dn.iloc[-1]), 5.0)
        self.assertAlmostEqual(float(rsi_fl.iloc[-1]), 50.0, places=4)

        macd_l, sig_l, hist_l = compute_macd(s_up)
        valid_m = macd_l.notna() & sig_l.notna() & hist_l.notna()
        diff = (macd_l[valid_m] - sig_l[valid_m] - hist_l[valid_m]).abs().max()
        self.assertLess(float(diff), 1e-9)

        self.assertEqual(classify_rsi_signal(25.0)[0], "OVERSOLD")
        self.assertEqual(classify_rsi_signal(75.0)[0], "OVERBOUGHT")
        self.assertEqual(classify_rsi_signal(50.0)[0], "NEUTRAL")

    def test_drip_and_buy_markers_distinct(self):
        processed = run_accounting_engine(SAMPLE_LEDGER_TRANSACTIONS)
        grid_txs = processed["GRID"]
        ta_idx = pd.date_range("2025-11-01", "2026-12-12", freq="B")

        markers_all = build_ta_trade_markers(grid_txs, ta_idx, show_buy_sell=True, show_drip=True)
        drip_markers = [m for m in markers_all if "DRIP" in m["text"]]
        buy_markers = [m for m in markers_all if "BUY" in m["text"]]
        sell_markers = [m for m in markers_all if "SELL" in m["text"]]

        self.assertEqual(len(drip_markers), 2)
        self.assertEqual(len(buy_markers), 2)
        self.assertEqual(len(sell_markers), 2)

        for dm in drip_markers:
            self.assertEqual(dm["shape"], "circle")
            self.assertEqual(dm["color"], "#00B0FF")
            self.assertEqual(dm["text"], "DRIP")
        self.assertEqual([dm["time"] for dm in drip_markers], ["2026-07-01", "2026-09-30"])

        for bm in buy_markers:
            self.assertEqual(bm["shape"], "arrowUp")
            self.assertEqual(bm["color"], "#00E676")

        for sm in sell_markers:
            self.assertEqual(sm["shape"], "arrowDown")
            self.assertEqual(sm["color"], "#FF3B69")

        markers_no_drip = build_ta_trade_markers(grid_txs, ta_idx, show_buy_sell=True, show_drip=False)
        self.assertFalse(any("DRIP" in m["text"] for m in markers_no_drip))
        self.assertEqual(len(markers_no_drip), 4)

    def test_watchlist_alert_classification(self):
        st_buy, dist_buy = classify_watchlist_alert(140.0, 145.0, 200.0)
        self.assertEqual(st_buy, "BUY ZONE")
        self.assertLess(dist_buy, 0.0)

        st_near, dist_near = classify_watchlist_alert(150.0, 145.0, 200.0)
        self.assertEqual(st_near, "NEAR TARGET")
        self.assertGreater(dist_near, 0.0)
        self.assertLessEqual(dist_near, 5.0)

        st_sell, _ = classify_watchlist_alert(205.0, 145.0, 200.0)
        self.assertEqual(st_sell, "SELL ZONE")

        st_watch, _ = classify_watchlist_alert(175.0, 145.0, 200.0)
        self.assertEqual(st_watch, "WATCHING")


class Phase3DataFifoRebalanceReportTest(unittest.TestCase):
    def test_json_store_roundtrip_and_parity(self):
        # Missing default personal JSON defaults cleanly to an empty store
        default_store = load_portfolio_store()
        self.assertEqual(default_store["transactions"], {})

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = pathlib.Path(tmpdir) / "test_store.json"
            custom = {
                "schema_version": 1,
                "transactions": SAMPLE_LEDGER_TRANSACTIONS,
                "cash_ledger": [{"Date": "2026-12-01", "Type": "DEPOSIT", "Currency": "USD", "Amount": 500.0, "Note": "Test"}],
                "target_allocation": {"US ETF": 60.0, "Cash": 40.0},
            }
            ok, _msg = save_portfolio_store(custom, path=tmp_path)
            self.assertTrue(ok)
            reloaded = load_portfolio_store(path=tmp_path)
            self.assertEqual(len(reloaded["cash_ledger"]), 1)
            self.assertEqual(reloaded["target_allocation"]["US ETF"], 60.0)
            self.assertEqual(len(reloaded["transactions"]), 5)
            self.assertEqual(sum(len(v) for v in reloaded["transactions"].values()), 14)

    def test_fifo_vs_wac_engine(self):
        synth = {
            "XYZ": [
                {"Date": "2026-01-01", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 200.0, "Fee": 0.0},
                {"Date": "2026-02-01", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 400.0, "Fee": 0.0},
                {"Date": "2026-03-01", "Action": "SELL", "Quantity": 2.0, "Gross_Proceeds": 500.0, "Fee": 0.0},
            ]
        }
        wac = run_accounting_engine(synth, method="WAC")["XYZ"]
        fifo = run_accounting_engine(synth, method="FIFO")["XYZ"]

        self.assertAlmostEqual(wac[2]["Total_Cost"], -300.0, places=2)
        self.assertAlmostEqual(wac[2]["Realized_Profit"], 200.0, places=2)
        self.assertAlmostEqual(fifo[2]["Total_Cost"], -200.0, places=2)
        self.assertAlmostEqual(fifo[2]["Realized_Profit"], 300.0, places=2)

        # Economic conservation at market price $250/sh: WAC (200 + (500-300)=400), FIFO (300 + (500-400)=400)
        wac_rem_cost = sum(r["Total_Cost"] for r in wac)
        fifo_rem_cost = sum(r["Total_Cost"] for r in fifo)
        self.assertAlmostEqual(wac[2]["Realized_Profit"] + (500.0 - wac_rem_cost), fifo[2]["Realized_Profit"] + (500.0 - fifo_rem_cost), places=2)

        # Sample ledger conservation check
        real_wac = run_accounting_engine(SAMPLE_LEDGER_TRANSACTIONS, method="WAC")
        real_fifo = run_accounting_engine(SAMPLE_LEDGER_TRANSACTIONS, method="FIFO")
        for tkr in real_wac:
            self.assertAlmostEqual(real_wac[tkr][-1]["Running_Qty"], real_fifo[tkr][-1]["Running_Qty"], places=8, msg=tkr)
        self.assertNotAlmostEqual(
            sum(r["Realized_Profit"] for r in real_wac["GRID"]),
            sum(r["Realized_Profit"] for r in real_fifo["GRID"]),
            places=2,
        )

    def test_csv_importer_and_validation(self):
        csv_text = (
            "Tarih;Sembol;İşlem;Adet;Tutar;Komisyon;Not\n"
            "2026-11-10;AAPL;ALIM;2;450.00;1.50;Test Buy\n"
            "15.11.2026;AAPL;DRIP;0.01;2.10;0;Test DRIP\n"
            "2026-11-20;AAPL;DIVIDEND;0;1.25;0;Test Div\n"
            "2026-12-01;AAPL;SELL;1;240.00;1.50;Test Sell\n"
            "bad-date;MSFT;BUY;1;100;0;Broken row\n"
        )
        parsed, warnings = parse_csv_transactions(csv_text)
        self.assertIn("AAPL", parsed)
        self.assertEqual(len(parsed["AAPL"]), 4)
        self.assertEqual(len(warnings), 1)

        merged, added = merge_transactions({"AAPL": [{"Date": "2026-01-01", "Action": "BUY", "Quantity": 1, "Gross_Amount": 100.0, "Fee": 0.0}]}, parsed)
        self.assertEqual(added, 4)
        self.assertEqual(len(merged["AAPL"]), 5)

    def test_cash_and_rebalance_engine(self):
        cash = compute_cash_balances(
            [
                {"Date": "2026-11-01", "Type": "DEPOSIT", "Currency": "USD", "Amount": 1000.0},
                {"Date": "2026-11-05", "Type": "WITHDRAWAL", "Currency": "USD", "Amount": 200.0},
                {"Date": "2026-11-10", "Type": "DEPOSIT", "Currency": "TRY", "Amount": 4685.0},
            ],
            usd_try_rate=46.85,
        )
        self.assertAlmostEqual(cash["usd_cash"], 800.0, places=2)
        self.assertAlmostEqual(cash["try_cash"], 4685.0, places=2)
        self.assertAlmostEqual(cash["total_cash_usd"], 900.0, places=2)

        reb_std = compute_rebalance_plan(
            {"US ETF": 800.0, "Cash": 200.0},
            {"US ETF": 50.0, "Cash": 50.0},
            new_cash_amount=0.0,
            buy_only=False,
        )
        by_cls = {r["Asset Class"]: r for r in reb_std["rows"]}
        self.assertEqual(by_cls["US ETF"]["Action"], "SELL")
        self.assertAlmostEqual(by_cls["US ETF"]["Trade Delta"], -300.0, places=2)
        self.assertEqual(by_cls["Cash"]["Action"], "BUY")
        self.assertAlmostEqual(by_cls["Cash"]["Trade Delta"], 300.0, places=2)

        reb_buy_only = compute_rebalance_plan(
            {"US ETF": 800.0, "BIST Equity": 0.0, "Cash": 200.0},
            {"US ETF": 50.0, "BIST Equity": 30.0, "Cash": 20.0},
            new_cash_amount=500.0,
            buy_only=True,
        )
        by_cls_bo = {r["Asset Class"]: r for r in reb_buy_only["rows"]}
        self.assertTrue(all(r["Trade Delta"] >= 0.0 for r in reb_buy_only["rows"]))
        self.assertAlmostEqual(sum(r["Trade Delta"] for r in reb_buy_only["rows"]), 500.0, places=2)
        self.assertGreater(by_cls_bo["BIST Equity"]["Trade Delta"], 300.0)

    def test_excel_and_pdf_report_generation(self):
        processed = run_accounting_engine(SAMPLE_LEDGER_TRANSACTIONS, method="WAC")
        df_mock = pd.DataFrame(
            [
                {
                    "Ticker": "GRID",
                    "Asset": ASSET_NAMES["GRID"],
                    "Asset Class": "US ETF",
                    "Status": "OPEN",
                    "Weight (%)": 100.0,
                    "Quantity": 4.05,
                    "Avg. Cost": 152.31,
                    "Current Price": 160.50,
                    "Daily Change (%)": 0.45,
                    "Total Cost": 616.86,
                    "Current Value": 650.03,
                    "Unrealized P/L": 33.17,
                    "Unrealized P/L (%)": 5.38,
                    "Realized P/L": 50.86,
                    "Dividends": 12.50,
                    "Fees & Tax": 6.00,
                    "Total Net Return": 88.53,
                    "Total ROI (%)": 9.62,
                }
            ]
        )
        cash_sum = compute_cash_balances([], 45.0)
        sc = compute_trade_scorecard(processed, ASSET_NAMES)
        risk_m = {"twr_total_pct": 22.4, "twr_ann_pct": 18.2, "max_drawdown_pct": -8.5, "sharpe_ratio": 1.15, "sortino_ratio": 1.48}

        for sym, priv in [("$", False), ("₺", True)]:
            xlsx_bytes = generate_excel_report(
                df=df_mock,
                portfolio_transactions=processed,
                cash_ledger=[],
                cash_summary=cash_sum,
                risk_metrics=risk_m,
                xirr_pct=19.8,
                scorecard=sc,
                curr_symbol=sym,
                fx_multiplier=1.0 if sym == "$" else 45.0,
                cost_method="WAC",
                usd_try_rate=45.0,
                privacy_mode=priv,
            )
            self.assertTrue(xlsx_bytes.startswith(b"PK\x03\x04"))
            wb = load_workbook(io.BytesIO(xlsx_bytes))
            self.assertEqual(
                wb.sheetnames,
                ["Executive Summary", "Holdings", "Tax & Fees", "Transaction Ledger", "Cash Ledger"],
            )

            pdf_bytes = generate_pdf_statement(
                df=df_mock,
                portfolio_transactions=processed,
                cash_summary=cash_sum,
                risk_metrics=risk_m,
                xirr_pct=19.8,
                scorecard=sc,
                curr_symbol=sym,
                fx_multiplier=1.0 if sym == "$" else 45.0,
                cost_method="FIFO",
                usd_try_rate=45.0,
                privacy_mode=priv,
            )
            self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
            self.assertGreater(len(pdf_bytes), 1500)


def _mock_yf_multi_df(symbol_series: dict[str, tuple[pd.DatetimeIndex, list[float]]]) -> pd.DataFrame:
    cols = []
    data = {}
    base_idx = next(iter(symbol_series.values()))[0]
    for sym, (idx, closes) in symbol_series.items():
        s = pd.Series(closes, index=idx, dtype=float)
        for field, mult in [
            ("Open", 1.0),
            ("High", 1.1),
            ("Low", 0.9),
            ("Close", 1.0),
            ("Volume", 1000.0),
        ]:
            cols.append((sym, field))
            data[(sym, field)] = (s * mult) if field != "Volume" else pd.Series(1000.0, index=idx)
    df = pd.DataFrame(data, index=base_idx)
    df.columns = pd.MultiIndex.from_tuples(cols)
    return df


class Phase4AccuracyAndIntegrityTest(unittest.TestCase):
    def setUp(self):
        market_data_svc._LAST_GOOD_PULSE.clear()
        market_data_svc._LAST_GOOD_SNAP.clear()
        market_data_svc._LAST_GOOD_WATCHLIST.clear()
        market_data_svc.fetch_portfolio_data.clear()
        market_data_svc.fetch_historical_chart_data.clear()
        market_data_svc.fetch_watchlist_data.clear()

    def test_closed_drip_does_not_double_count_return(self):
        raw = {
            "DRIPTEST": [
                {"Date": "2026-01-02", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0},
                {"Date": "2026-06-01", "Action": "DRIP", "Quantity": 0.10, "Dividend": 10.0, "Fee": 0.0},
                {"Date": "2026-09-01", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 2.0, "Fee": 0.0},
                {"Date": "2026-10-01", "Action": "SELL", "Quantity": 1.10, "Gross_Proceeds": 110.0, "Fee": 0.0},
            ]
        }
        processed = run_accounting_engine(raw, method="WAC")
        idx = pd.date_range("2026-12-01", periods=5, freq="B")
        mock_batch = _mock_yf_multi_df(
            {
                "USDTRY=X": (idx, [50.0] * 5),
                "GC=F": (idx, [3110.35] * 5),
                "^GSPC": (idx, [6000.0] * 5),
                "XU100.IS": (idx, [10000.0] * 5),
            }
        )
        with patch.object(market_data_svc.yf, "download", return_value=mock_batch):
            results, errors, _fx, _pulse = market_data_svc.fetch_portfolio_data(processed)

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 1)
        row = results[0]
        self.assertEqual(row["Status"], "CLOSED")
        # Option 1: DRIP $10 adds to cost basis ($100 + $10 = $110), so selling 1.10 at $110 yields $0 realized P/L
        self.assertAlmostEqual(row["Realized P/L"], 0.0, places=2)
        self.assertAlmostEqual(row["Dividends"], 12.0, places=2)
        # Must NOT double-count the $10 DRIP: Unrealized ($0) + Realized ($0) + Dividends ($12) == Total Net Return ($12)
        self.assertAlmostEqual(row["Total Net Return"], 12.0, places=2)
        self.assertAlmostEqual(
            row["Unrealized P/L"] + row["Realized P/L"] + row["Dividends"],
            row["Total Net Return"],
            places=2,
        )

    def test_xu100_benchmark_fx_adjusted_to_usd(self):
        raw = {
            "GRID": [
                {"Date": "2026-12-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0}
            ]
        }
        processed = run_accounting_engine(raw, method="WAC")
        idx = pd.date_range("2026-12-01", max(pd.Timestamp("2026-12-11"), pd.Timestamp.now().normalize()), freq="B")
        n = len(idx)
        usd_vals = [40.0 + (20.0 * i / max(n - 1, 1)) for i in range(n)]  # 40 -> 60 (+50%)
        xu_vals = [10000.0 + (5000.0 * i / max(n - 1, 1)) for i in range(n)]  # 10000 -> 15000 (+50%)
        grid_vals = [100.0 + (10.0 * i / max(n - 1, 1)) for i in range(n)]

        mock_batch = _mock_yf_multi_df(
            {
                "USDTRY=X": (idx, usd_vals),
                "GRID": (idx, grid_vals),
                "XU100.IS": (idx, xu_vals),
            }
        )
        with patch.object(market_data_svc.yf, "download", return_value=mock_batch):
            df_hist = market_data_svc.fetch_historical_chart_data(processed, benchmark_ticker="XU100.IS")

        self.assertIn("Benchmark (%)", df_hist.columns)
        self.assertAlmostEqual(float(df_hist["Benchmark (%)"].iloc[-1]), 0.0, places=4)

        # Verify +100% TRY index vs +25% USD/TRY => +60% USD benchmark return
        market_data_svc.fetch_historical_chart_data.clear()
        usd_vals_2 = [40.0 + (10.0 * i / max(n - 1, 1)) for i in range(n)]  # 40 -> 50 (+25%)
        xu_vals_2 = [10000.0 + (10000.0 * i / max(n - 1, 1)) for i in range(n)]  # 10000 -> 20000 (+100%)
        mock_batch_2 = _mock_yf_multi_df(
            {
                "USDTRY=X": (idx, usd_vals_2),
                "GRID": (idx, grid_vals),
                "XU100.IS": (idx, xu_vals_2),
            }
        )
        with patch.object(market_data_svc.yf, "download", return_value=mock_batch_2):
            df_hist_2 = market_data_svc.fetch_historical_chart_data(processed, benchmark_ticker="XU100.IS")
        self.assertAlmostEqual(float(df_hist_2["Benchmark (%)"].iloc[-1]), 60.0, places=4)

    def test_twr_underwater_capital_base_and_day0_anchor(self):
        idx = pd.date_range("2026-01-01", periods=4, freq="B")
        df_hist = pd.DataFrame(
            {
                "Active_Cost": [1000.0, 1000.0, 1000.0, 1000.0],
                "Active_Value": [1000.0, 800.0, 720.0, 800.0],
                "Total_Net_Profit": [0.0, -200.0, -280.0, -200.0],
            },
            index=idx,
        )
        tx = {"TEST": [{"Date": "2026-01-01", "Action": "BUY", "Total_Cost": 1000.0}]}
        res = compute_twr_and_risk(df_hist, tx, risk_free_rate=RISK_FREE_RATE)
        m = res["metrics"]
        self.assertAlmostEqual(m["twr_total_pct"], -20.0, places=4)
        self.assertAlmostEqual(m["max_drawdown_pct"], -28.0, places=4)
        self.assertEqual(m["active_days"], 3)

    def test_oversell_validation_same_day_seq_and_fifo_precision(self):
        oversell_tx = {"Date": "2026-05-01", "Action": "SELL", "Quantity": 2.5, "Gross_Proceeds": 250.0, "Fee": 0.0}
        errs = validate_transaction_entry("AAPL", oversell_tx, available_qty=2.0)
        self.assertTrue(any("exceeds available" in e for e in errs))
        self.assertEqual(
            validate_transaction_entry(
                "AAPL",
                {"Date": "2026-05-01", "Action": "SELL", "Quantity": 2.0, "Gross_Proceeds": 200.0, "Fee": 0.0},
                available_qty=2.0,
            ),
            [],
        )

        hist_txs = [
            {"Date": "2026-01-01", "Action": "BUY", "Quantity": 5.0, "Gross_Amount": 500.0, "Fee": 0.0},
            {"Date": "2026-01-10", "Action": "SELL", "Quantity": 2.0, "Gross_Proceeds": 220.0, "Fee": 0.0},
            {"Date": "2026-02-01", "Action": "BUY", "Quantity": 3.0, "Gross_Amount": 330.0, "Fee": 0.0},
        ]
        self.assertAlmostEqual(compute_available_qty(hist_txs, as_of_date="2026-01-15"), 3.0, places=6)
        self.assertAlmostEqual(compute_available_qty(hist_txs), 6.0, places=6)

        # Same-day Seq ordering: SELL (Seq=1) before BUY (Seq=2)
        seq_raw = {
            "SEQ": [
                {"Date": "2026-01-01", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 200.0, "Fee": 0.0, "Seq": 1},
                {"Date": "2026-01-05", "Action": "SELL", "Quantity": 2.0, "Gross_Proceeds": 240.0, "Fee": 0.0, "Seq": 1},
                {"Date": "2026-01-05", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 260.0, "Fee": 0.0, "Seq": 2},
            ]
        }
        seq_proc = run_accounting_engine(seq_raw, method="FIFO")["SEQ"]
        self.assertEqual(seq_proc[1]["Action"], "SELL")
        self.assertAlmostEqual(seq_proc[1]["Realized_Profit"], 40.0, places=4)
        self.assertEqual(seq_proc[2]["Action"], "BUY")
        self.assertAlmostEqual(seq_proc[2]["Running_Qty"], 2.0, places=4)
        self.assertAlmostEqual(seq_proc[2]["Running_Avg_Cost"], 130.0, places=4)

        # Multi-partial-sell FIFO precision preserves exact remaining lot cost
        fifo_raw = {
            "PREC": [
                {"Date": "2026-01-01", "Action": "BUY", "Quantity": 3.0, "Gross_Amount": 100.0, "Fee": 0.0},
                {"Date": "2026-01-02", "Action": "BUY", "Quantity": 3.0, "Gross_Amount": 200.0, "Fee": 0.0},
                {"Date": "2026-02-01", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 50.0, "Fee": 0.0},
                {"Date": "2026-02-02", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 50.0, "Fee": 0.0},
                {"Date": "2026-02-03", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 50.0, "Fee": 0.0},
            ]
        }
        fifo_proc = run_accounting_engine(fifo_raw, method="FIFO")["PREC"]
        rem_cost = sum(r["Total_Cost"] for r in fifo_proc)
        self.assertAlmostEqual(fifo_proc[-1]["Running_Qty"], 3.0, places=6)
        self.assertAlmostEqual(rem_cost, 200.0, places=4)
        self.assertAlmostEqual(fifo_proc[-1]["Running_Avg_Cost"], 200.0 / 3.0, places=4)

    def test_rebalance_drift_with_unnormalized_targets(self):
        reb = compute_rebalance_plan(
            {"US ETF": 500.0, "Cash": 500.0},
            {"US ETF": 60.0, "Cash": 60.0},
            new_cash_amount=0.0,
            buy_only=False,
        )
        for row in reb["rows"]:
            self.assertAlmostEqual(row["Target (%)"], 50.0, places=2)
            self.assertAlmostEqual(row["Drift (%)"], 0.0, places=2)
            self.assertAlmostEqual(row["Trade Delta"], 0.0, places=2)
            self.assertEqual(row["Action"], "ON TARGET")

    def test_watchlist_gcf_gram_conversion(self):
        idx = pd.date_range("2026-10-01", periods=30, freq="B")
        oz_price = 100.0 * TROY_OUNCE_TO_GRAM
        mock_batch = _mock_yf_multi_df({"GC=F": (idx, [oz_price] * 30)})
        with patch.object(market_data_svc.yf, "download", return_value=mock_batch):
            res = market_data_svc.fetch_watchlist_data(("GC=F",))

        self.assertIn("GC=F", res)
        self.assertAlmostEqual(res["GC=F"]["price"], 100.0, places=2)
        self.assertAlmostEqual(res["GC=F"]["low_6m"], 90.0, places=2)
        self.assertAlmostEqual(res["GC=F"]["high_6m"], 110.0, places=2)
        self.assertAlmostEqual(res["GC=F"]["sparkline_30d"][-1], 100.0, places=2)


class Phase5PerformanceAndRefactorTest(unittest.TestCase):
    def setUp(self):
        market_data_svc._LAST_GOOD_PULSE.clear()
        market_data_svc._LAST_GOOD_SNAP.clear()
        market_data_svc._LAST_GOOD_WATCHLIST.clear()
        market_data_svc.clear_market_caches(scope="all")

    def test_external_ts_chart_template_loads(self):
        root = pathlib.Path(__file__).resolve().parent.parent
        tpl_path = root / "ui" / "templates" / "timeseries_chart.html"
        self.assertTrue(tpl_path.exists())
        tpl = _load_ts_chart_template()
        self.assertIn("<!DOCTYPE html>", tpl)
        self.assertIn("__CHART_CONFIG_JSON__", tpl)
        self.assertIn("LightweightCharts", tpl)

    def test_apply_table_styles_helper(self):
        df = pd.DataFrame(
            {
                "Action": ["BUY", "SELL"],
                "P/L": [125.0, -40.0],
                "Masked": [PRIVACY_MASK, PRIVACY_MASK],
            }
        )
        styler = apply_table_styles(
            df,
            [
                (style_pnl_cells, ["P/L", "Masked"]),
            ],
        )
        html_out = styler.to_html()
        self.assertIn("#00E676", html_out)
        self.assertIn("#FF3B69", html_out)

    def test_targeted_cache_invalidation(self):
        with patch.object(market_data_svc.fetch_portfolio_data, "clear") as c_port, \
             patch.object(market_data_svc.fetch_historical_chart_data, "clear") as c_hist, \
             patch.object(market_data_svc.fetch_watchlist_data, "clear") as c_wl, \
             patch.object(market_data_svc.fetch_ta_history, "clear") as c_ta, \
             patch.object(market_data_svc.fetch_instrument_fundamentals, "clear") as c_fund:

            market_data_svc.clear_market_caches(scope="portfolio")
            self.assertEqual(c_port.call_count, 1)
            self.assertEqual(c_hist.call_count, 1)
            self.assertEqual(c_wl.call_count, 0)
            self.assertEqual(c_ta.call_count, 0)
            self.assertEqual(c_fund.call_count, 0)

            market_data_svc.clear_market_caches(scope="live")
            self.assertEqual(c_port.call_count, 2)
            self.assertEqual(c_hist.call_count, 2)
            self.assertEqual(c_wl.call_count, 1)
            self.assertEqual(c_ta.call_count, 1)
            self.assertEqual(c_fund.call_count, 0)

            market_data_svc.clear_market_caches(scope="all")
            self.assertEqual(c_fund.call_count, 1)

    def test_lazy_landing_screen_avoids_eager_heavy_work(self):
        idx = pd.date_range("2024-10-30", "2026-12-12", freq="B")
        n = len(idx)
        syms = {
            "USDTRY=X": (idx, [45.0] * n),
            "GC=F": (idx, [3110.35] * n),
            "^GSPC": (idx, [6000.0] * n),
            "XU100.IS": (idx, [10000.0] * n),
            "QQQ": (idx, [520.0 + (i % 5) for i in range(n)]),
            "MSFT": (idx, [450.0 + (i % 4) for i in range(n)]),
            "GRID": (idx, [150.0 + (i % 5) for i in range(n)]),
            "ASELS.IS": (idx, [160.0] * n),
        }
        mock_batch = _mock_yf_multi_df(syms)

        def _fake_ticker(_sym):
            m = MagicMock()
            m.fast_info.last_price = None
            m.history.return_value = pd.DataFrame()
            return m

        spy_hist = MagicMock(wraps=market_data_svc.fetch_historical_chart_data)
        spy_ta = MagicMock(wraps=market_data_svc.fetch_ta_history)
        spy_fund = MagicMock(wraps=market_data_svc.fetch_instrument_fundamentals)
        spy_wl = MagicMock(wraps=market_data_svc.fetch_watchlist_data)
        spy_pdf = MagicMock(wraps=generate_pdf_statement)
        spy_xlsx = MagicMock(wraps=generate_excel_report)

        with patch.object(market_data_svc.yf, "download", return_value=mock_batch), \
             patch.object(market_data_svc.yf, "Ticker", side_effect=_fake_ticker), \
             patch("streamlit_autorefresh.st_autorefresh", return_value=0), \
             patch.object(market_data_svc, "fetch_historical_chart_data", spy_hist), \
             patch.object(performance_tab_mod, "fetch_historical_chart_data", spy_hist), \
             patch.object(market_data_svc, "fetch_ta_history", spy_ta), \
             patch.object(technical_tab_mod, "fetch_ta_history", spy_ta), \
             patch.object(market_data_svc, "fetch_instrument_fundamentals", spy_fund), \
             patch.object(technical_tab_mod, "fetch_instrument_fundamentals", spy_fund), \
             patch.object(market_data_svc, "fetch_watchlist_data", spy_wl), \
             patch.object(watchlist_tab_mod, "fetch_watchlist_data", spy_wl), \
             patch.object(ledger_tab_mod, "generate_pdf_statement", spy_pdf), \
             patch.object(ledger_tab_mod, "generate_excel_report", spy_xlsx):

            at = AppTest.from_file("canli.py").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))

            # Keep-alive markers remain visible on default landing screen
            self.assertTrue(any("LIVE PORTFOLIO PRO" in m.value for m in at.markdown))
            self.assertTrue(any("TERMINAL SETTINGS" in m.value for m in at.sidebar.markdown))

            # Default PORTFOLIO landing must skip all heavy analytics, TA, Watchlist, and PDF/Excel work
            self.assertEqual(spy_hist.call_count, 0)
            self.assertEqual(spy_ta.call_count, 0)
            self.assertEqual(spy_fund.call_count, 0)
            self.assertEqual(spy_wl.call_count, 0)
            self.assertEqual(spy_pdf.call_count, 0)
            self.assertEqual(spy_xlsx.call_count, 0)

            # Switching to PERFORMANCE computes history exactly once (no double calculation)
            at.button_group("primary_nav").set_value("PERFORMANCE").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            self.assertEqual(spy_hist.call_count, 1)
            self.assertEqual(spy_pdf.call_count, 0)
            self.assertEqual(spy_xlsx.call_count, 0)

            # Switching to TRADES & REPORTS renders Ledger & Reports with deferred exports (still 0 PDF/Excel calls)
            at.button_group("primary_nav").set_value("TRADES & REPORTS").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            self.assertEqual(spy_pdf.call_count, 0)
            self.assertEqual(spy_xlsx.call_count, 0)


class Phase6CrudDynamicAndWorkspaceTest(unittest.TestCase):
    def setUp(self):
        market_data_svc._LAST_GOOD_PULSE.clear()
        market_data_svc._LAST_GOOD_SNAP.clear()
        market_data_svc._LAST_GOOD_WATCHLIST.clear()
        market_data_svc.fetch_portfolio_data.clear()
        market_data_svc.fetch_historical_chart_data.clear()
        market_data_svc.fetch_watchlist_data.clear()
        market_data_svc.fetch_ta_history.clear()
        market_data_svc.fetch_instrument_fundamentals.clear()

    def test_schema_v2_normalization_and_v1_compat(self):
        v1_payload = {
            "schema_version": 1,
            "transactions": {
                "qqq": [
                    {"Date": "2026-01-10", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 900.0, "Fee": 1.0}
                ]
            },
            "cash_ledger": [],
            "target_allocation": {"US ETF": 100.0},
        }
        norm_v1 = normalize_store_data(v1_payload)
        self.assertIn("QQQ", norm_v1["transactions"])
        self.assertIsInstance(norm_v1["watchlist"], list)
        self.assertEqual(norm_v1["manual_prices"], {})
        self.assertEqual(norm_v1["asset_overrides"], {})

        with tempfile.TemporaryDirectory() as tmpdir:
            p = pathlib.Path(tmpdir) / "store_v2.json"
            v2_raw = {
                "schema_version": 2,
                "transactions": norm_v1["transactions"],
                "cash_ledger": [{"Date": "2026-01-01", "Type": "DEPOSIT", "Currency": "USD", "Amount": 100.0}],
                "target_allocation": {"US ETF": 70.0, "TEFAS Fund": 30.0},
                "watchlist": [
                    {"ticker": "nvda", "name": "NVIDIA", "asset_class": "US Equity", "target_buy": 120.0}
                ],
                "manual_prices": {
                    "tly": {"Price": 52.4, "Currency": "try", "Updated": "2026-12-12"},
                    "priv": {"price": 15.25, "currency": "USD", "updated_at": "2026-12-11"},
                },
                "asset_overrides": {
                    "tly": {"name": "TLY • Tera Fund", "asset_class": "TEFAS Fund", "native_currency": "TRY"}
                },
            }
            ok, _msg = save_portfolio_store(v2_raw, path=p)
            self.assertTrue(ok)
            reloaded = load_portfolio_store(p)
            self.assertEqual(reloaded["watchlist"][0]["ticker"], "NVDA")
            self.assertEqual(reloaded["manual_prices"]["TLY"]["price"], 52.4)
            self.assertEqual(reloaded["manual_prices"]["TLY"]["currency"], "TRY")
            self.assertEqual(reloaded["manual_prices"]["TLY"]["updated_at"], "2026-12-12")
            self.assertEqual(reloaded["manual_prices"]["PRIV"]["price"], 15.25)
            self.assertTrue(reloaded["asset_overrides"]["TLY"]["is_manual"])

    def test_demo_store_valid_and_isolated_from_personal_disk(self):
        repo_root = pathlib.Path(__file__).resolve().parent.parent
        gitignore_txt = (repo_root / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("data/portfolio_data.json", gitignore_txt)
        self.assertIn(".streamlit/secrets.toml", gitignore_txt)
        self.assertFalse((repo_root / "data" / "portfolio_data.json").exists())

        demo = build_demo_portfolio_store()
        self.assertEqual(demo["schema_version"], 2)
        self.assertEqual(
            set(demo["transactions"].keys()),
            {"QQQ", "MSFT", "GRID", "ASELS.IS", "GC=F", "NVDA", "THYAO.IS", "IOG", "USD_NEMA"},
        )

        for tkr, txs in demo["transactions"].items():
            errs = validate_ticker_ledger_sequence(tkr, txs)
            self.assertEqual(errs, [], msg=f"Demo ticker {tkr}: {errs}")

        for method in ("WAC", "FIFO"):
            proc = run_accounting_engine(demo["transactions"], method=method)
            for tkr, rows in proc.items():
                self.assertGreaterEqual(rows[-1]["Running_Qty"], -1e-6, msg=f"{method}:{tkr}")

        with tempfile.TemporaryDirectory() as tmpdir:
            target = pathlib.Path(tmpdir) / "never_written.json"
            ok, msg = workspace_svc.persist_workspace_store(demo, "DEMO", local_path=target)
            self.assertTrue(ok)
            self.assertIn("Demo session only", msg)
            self.assertFalse(target.exists())

    def test_transaction_and_cash_crud_with_oversell_protection(self):
        txs = {
            "NVDA": [
                {"Date": "2026-01-05", "Action": "BUY", "Quantity": 5.0, "Gross_Amount": 500.0, "Fee": 1.0},
                {"Date": "2026-02-10", "Action": "SELL", "Quantity": 4.0, "Gross_Proceeds": 480.0, "Fee": 1.0},
            ]
        }
        # Shrinking historical BUY below downstream SELL(4) must fail cleanly without mutating original
        bad_buy = {"Date": "2026-01-05", "Action": "BUY", "Quantity": 3.0, "Gross_Amount": 300.0, "Fee": 1.0}
        unchanged, errs = update_transaction_entry(txs, "NVDA", 0, bad_buy)
        self.assertTrue(errs)
        self.assertEqual(unchanged["NVDA"][0]["Quantity"], 5.0)

        # Deleting historical BUY supporting downstream SELL must also be blocked
        unchanged_del, del_errs = delete_transaction_entry(txs, "NVDA", 0)
        self.assertTrue(del_errs)
        self.assertEqual(len(unchanged_del["NVDA"]), 2)

        # Valid edit: increase BUY to 6.0 succeeds
        good_buy = {"Date": "2026-01-05", "Action": "BUY", "Quantity": 6.0, "Gross_Amount": 600.0, "Fee": 1.0}
        updated, ok_errs = update_transaction_entry(txs, "NVDA", 0, good_buy)
        self.assertEqual(ok_errs, [])
        self.assertEqual(updated["NVDA"][0]["Quantity"], 6.0)

        # Delete SELL first, then delete BUY removes empty ticker cleanly
        step1, e1 = delete_transaction_entry(updated, "NVDA", 1)
        self.assertEqual(e1, [])
        step2, e2 = delete_transaction_entry(step1, "NVDA", 0)
        self.assertEqual(e2, [])
        self.assertNotIn("NVDA", step2)

        # Cash CRUD validation & edits
        ledger = [{"Date": "2026-01-02", "Type": "DEPOSIT", "Currency": "USD", "Amount": 250.0, "Note": "Init"}]
        _, c_bad = update_cash_entry(ledger, 0, {"Date": "2026-01-02", "Type": "DEPOSIT", "Currency": "USD", "Amount": -5.0})
        self.assertTrue(c_bad)
        ledger2, c_ok = update_cash_entry(ledger, 0, {"Date": "2026-01-03", "Type": "INTEREST", "Currency": "TRY", "Amount": 400.0, "Note": "Yield"})
        self.assertEqual(c_ok, [])
        self.assertEqual(ledger2[0]["Type"], "INTEREST")
        ledger3, d_ok = delete_cash_entry(ledger2, 0)
        self.assertEqual(d_ok, [])
        self.assertEqual(ledger3, [])

    def test_dynamic_asset_tefas_manual_pricing_and_avg_cost_fallback(self):
        raw = {
            "TLY": [
                {"Date": "2026-12-12", "Action": "BUY", "Quantity": 100.0, "Gross_Amount": 100.0, "Fee": 0.0}
            ],
            "MYFUND": [
                {"Date": "2026-12-12", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 200.0, "Fee": 0.0}
            ],
            "NOQUOTE": [
                {"Date": "2026-12-12", "Action": "BUY", "Quantity": 4.0, "Gross_Amount": 120.0, "Fee": 0.0}
            ],
        }
        overrides = {
            "TLY": {"name": "TLY • Tera Birinci Fund", "asset_class": "TEFAS Fund", "native_currency": "TRY", "is_manual": True},
            "MYFUND": {"name": "MYFUND • Custom Manual", "asset_class": "TEFAS Fund", "native_currency": "USD", "is_manual": True},
        }
        manual_prices = {
            "TLY": {"price": 67.5, "currency": "TRY", "updated_at": "2026-12-12"},
        }
        proc = run_accounting_engine(raw, method="WAC")
        idx = pd.date_range("2026-12-07", periods=5, freq="B")
        mock_batch = _mock_yf_multi_df(
            {
                "USDTRY=X": (idx, [45.0] * 5),
                "GC=F": (idx, [3110.35] * 5),
                "^GSPC": (idx, [6000.0] * 5),
                "XU100.IS": (idx, [10000.0] * 5),
            }
        )

        def _empty_ticker(_sym):
            m = MagicMock()
            m.fast_info.last_price = None
            m.history.return_value = pd.DataFrame()
            return m

        with patch.object(market_data_svc.yf, "download", return_value=mock_batch), \
             patch.object(market_data_svc.yf, "Ticker", side_effect=_empty_ticker):
            results, errors, fx_rate, _pulse = market_data_svc.fetch_portfolio_data(
                proc, manual_prices=manual_prices, asset_overrides=overrides
            )
            hist_df = market_data_svc.fetch_historical_chart_data(
                proc, manual_prices=manual_prices, asset_overrides=overrides
            )

        self.assertAlmostEqual(fx_rate, 45.0, places=2)
        by_tkr = {r["Ticker"]: r for r in results}
        # Open positions must not be dropped when Yahoo has no quote
        self.assertEqual(set(by_tkr.keys()), {"TLY", "MYFUND", "NOQUOTE"})
        # TLY valued via manual TRY NAV: 100 * (67.5 / 45.0) = $150.00
        self.assertAlmostEqual(by_tkr["TLY"]["Current Price"], 1.5, places=4)
        self.assertAlmostEqual(by_tkr["TLY"]["Current Value"], 150.0, places=2)
        # MYFUND (is_manual=True, no manual price) silently falls back to Avg Cost ($20/unit -> $200 value)
        self.assertAlmostEqual(by_tkr["MYFUND"]["Current Value"], 200.0, places=2)
        # NOQUOTE (is_manual=False, empty YF) falls back to Avg Cost AND reports non-fatal notice
        self.assertAlmostEqual(by_tkr["NOQUOTE"]["Current Value"], 120.0, places=2)
        self.assertEqual(len(errors), 1)
        self.assertIn("NOQUOTE", errors[0])
        self.assertIn("Avg Cost", errors[0])

        # Weekend single-day portfolio produces valid non-empty historical frame anchored to manual NAV
        self.assertFalse(hist_df.empty)
        self.assertAlmostEqual(float(hist_df["Active_Value"].iloc[-1]), 150.0 + 200.0 + 120.0, places=2)

        # Custom names flow cleanly into Excel & PDF reports
        merged_names = build_merged_asset_names({"transactions": raw, "asset_overrides": overrides})
        self.assertEqual(merged_names["TLY"], "TLY • Tera Birinci Fund")
        df_res = pd.DataFrame(results)
        cash_sum = compute_cash_balances([], fx_rate)
        risk_m = compute_twr_and_risk(hist_df, proc, RISK_FREE_RATE)["metrics"]
        sc = compute_trade_scorecard(proc, merged_names)
        xlsx_bytes = generate_excel_report(
            df_res, proc, [], cash_sum, risk_m, 0.0, sc, "$", 1.0, "WAC", fx_rate, False, asset_names=merged_names
        )
        wb = load_workbook(io.BytesIO(xlsx_bytes))
        self.assertIn("Holdings", wb.sheetnames)
        holdings_vals = [cell.value for row in wb["Holdings"].iter_rows() for cell in row]
        self.assertIn("TLY • Tera Birinci Fund", holdings_vals)
        pdf_bytes = generate_pdf_statement(
            df_res, proc, cash_sum, risk_m, 0.0, sc, "$", 1.0, "WAC", fx_rate, False, asset_names=merged_names
        )
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

    def test_passcode_fail_closed_and_workspace_persistence(self):
        with patch.object(workspace_svc, "st") as mock_st:
            mock_st.secrets = {}
            with patch.dict(os.environ, {}, clear=True):
                self.assertFalse(workspace_svc.is_passcode_configured())
                self.assertFalse(workspace_svc.verify_passcode("anything"))
                self.assertFalse(workspace_svc.verify_passcode(""))

            with patch.dict(os.environ, {"PERSONAL_PASSCODE": "vault-key-123"}, clear=True):
                self.assertTrue(workspace_svc.is_passcode_configured())
                self.assertFalse(workspace_svc.verify_passcode("wrong-key"))
                self.assertTrue(workspace_svc.verify_passcode("vault-key-123"))

            with tempfile.TemporaryDirectory() as tmpdir:
                p = pathlib.Path(tmpdir) / "personal_vault.json"
                demo = build_demo_portfolio_store()
                ok, _ = workspace_svc.persist_workspace_store(demo, "PERSONAL", local_path=p)
                self.assertTrue(ok)
                self.assertTrue(p.exists())
                loaded = load_portfolio_store(p)
                self.assertIn("QQQ", loaded["transactions"])

    def test_github_vault_sync_fetch_and_push(self):
        remote_store = normalize_store_data(
            {
                "schema_version": 2,
                "transactions": {
                    "VOO": [
                        {"Date": "2026-01-10", "Action": "BUY", "Quantity": 3.0, "Gross_Amount": 1500.0, "Fee": 1.0}
                    ]
                },
                "cash_ledger": [{"Date": "2026-01-05", "Type": "DEPOSIT", "Currency": "USD", "Amount": 300.0}],
                "target_allocation": {"US ETF": 80.0, "Cash": 20.0},
            }
        )
        remote_b64 = base64.b64encode(
            json.dumps(remote_store).encode("utf-8")
        ).decode("ascii")
        recorded_requests = []

        class _FakeResp:
            def __init__(self, body: dict):
                self._raw = json.dumps(body).encode("utf-8")

            def read(self):
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        def _fake_urlopen(req, timeout=10):
            recorded_requests.append(
                {
                    "url": req.full_url,
                    "method": req.get_method(),
                    "auth": req.headers.get("Authorization"),
                    "body": json.loads(req.data.decode("utf-8")) if req.data else None,
                }
            )
            if req.get_method() == "GET":
                return _FakeResp({"sha": "sha_prev_001", "content": remote_b64})
            return _FakeResp({"commit": {"sha": "commit_new_002"}})

        env_cfg = {
            "GITHUB_TOKEN": "ghp_mock_token",
            "GITHUB_REPO": "owner/vault",
            "GITHUB_BRANCH": "main",
            "GITHUB_DATA_PATH": "data/portfolio_data.json",
        }
        with patch.object(workspace_svc, "st") as mock_st, \
             patch.dict(os.environ, env_cfg, clear=True), \
             patch.object(workspace_svc.urllib.request, "urlopen", side_effect=_fake_urlopen):
            mock_st.secrets = {}
            loaded, src = workspace_svc.load_personal_workspace_store()
            self.assertEqual(src, "GitHub Sync (owner/vault)")
            self.assertIn("VOO", loaded["transactions"])

            loaded["transactions"]["AAPL"] = [
                {"Date": "2026-02-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 220.0, "Fee": 0.0}
            ]
            with tempfile.TemporaryDirectory() as tmpdir:
                ok, push_msg = workspace_svc.persist_workspace_store(
                    loaded, "PERSONAL", local_path=pathlib.Path(tmpdir) / "local_backup.json"
                )
            self.assertTrue(ok)
            self.assertIn("Synced to GitHub (owner/vault)", push_msg)

        put_reqs = [r for r in recorded_requests if r["method"] == "PUT"]
        self.assertEqual(len(put_reqs), 1)
        self.assertEqual(put_reqs[0]["auth"], "Bearer ghp_mock_token")
        self.assertEqual(put_reqs[0]["body"]["sha"], "sha_prev_001")
        self.assertEqual(put_reqs[0]["body"]["branch"], "main")
        pushed_json = json.loads(
            base64.b64decode(put_reqs[0]["body"]["content"]).decode("utf-8")
        )
        self.assertIn("AAPL", pushed_json["transactions"])

        # Fallback error message clarity when remote fetch fails
        with patch.object(workspace_svc, "st") as mock_st, \
             patch.dict(os.environ, env_cfg, clear=True), \
             patch.object(workspace_svc.urllib.request, "urlopen", side_effect=RuntimeError("timeout")), \
             tempfile.TemporaryDirectory() as tmpdir:
            mock_st.secrets = {}
            _s, fb_src = workspace_svc.load_personal_workspace_store(
                local_path=pathlib.Path(tmpdir) / "missing.json"
            )
            self.assertTrue(fb_src.startswith("Local Fallback (GitHub load error"))

    def test_full_apptest_sync_and_transition_matrix(self):
        idx = pd.date_range("2025-01-01", "2026-12-12", freq="B")
        n = len(idx)
        all_mock_syms = {
            "USDTRY=X": (idx, [45.0] * n),
            "GC=F": (idx, [3110.35 + (i % 7) for i in range(n)]),
            "^GSPC": (idx, [6000.0] * n),
            "XU100.IS": (idx, [10000.0] * n),
            "QQQ": (idx, [520.0 + (i % 5) for i in range(n)]),
            "MSFT": (idx, [450.0 + (i % 4) for i in range(n)]),
            "NVDA": (idx, [140.0 + (i % 3) for i in range(n)]),
            "GRID": (idx, [155.0 + (i % 5) for i in range(n)]),
            "ASELS.IS": (idx, [160.0 + (i % 4) for i in range(n)]),
            "THYAO.IS": (idx, [330.0] * n),
            "VOO": (idx, [540.0 + (i % 3) for i in range(n)]),
            "AAPL": (idx, [225.0] * n),
            "TUPRS.IS": (idx, [155.0] * n),
        }
        mock_batch = _mock_yf_multi_df(all_mock_syms)
        single_hist = pd.DataFrame(
            {
                "Open": [100.0 + (i % 3) for i in range(n)],
                "High": [105.0 + (i % 3) for i in range(n)],
                "Low": [96.0 + (i % 3) for i in range(n)],
                "Close": [102.0 + (i % 4) for i in range(n)],
                "Volume": [1500.0] * n,
            },
            index=idx,
        )

        synthetic_personal_store = normalize_store_data(
            {
                "schema_version": 2,
                "transactions": {
                    "VOO": [
                        {"Date": "2025-03-01", "Action": "BUY", "Quantity": 4.0, "Gross_Amount": 2000.0, "Fee": 1.5}
                    ],
                    "AAPL": [
                        {"Date": "2025-05-10", "Action": "BUY", "Quantity": 3.0, "Gross_Amount": 600.0, "Fee": 1.5},
                        {"Date": "2026-04-15", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 225.0, "Fee": 1.5},
                    ],
                },
                "cash_ledger": [
                    {"Date": "2025-02-01", "Type": "DEPOSIT", "Currency": "USD", "Amount": 750.0, "Note": "Personal Reserve"}
                ],
                "target_allocation": {"US ETF": 70.0, "US Equity": 20.0, "Cash": 10.0},
                "asset_overrides": {
                    "VOO": {"name": "VOO • Vanguard S&P 500 ETF", "short": "VOO", "asset_class": "US ETF", "native_currency": "USD", "is_manual": False},
                    "AAPL": {"name": "AAPL • Apple Inc.", "short": "AAPL", "asset_class": "US Equity", "native_currency": "USD", "is_manual": False},
                },
            }
        )

        def _healthy_ticker(_sym):
            m = MagicMock()
            m.fast_info.last_price = 102.0
            m.fast_info.year_high = 110.0
            m.fast_info.year_low = 90.0
            m.info = {"beta": 1.1, "trailingPE": 22.0, "dividendYield": 0.015}
            m.history.return_value = single_hist
            return m

        with patch.dict(os.environ, {"PERSONAL_PASSCODE": "phase6-secret"}, clear=False), \
             patch.object(market_data_svc.yf, "download", return_value=mock_batch), \
             patch.object(market_data_svc.yf, "Ticker", side_effect=_healthy_ticker), \
             patch("streamlit_autorefresh.st_autorefresh", return_value=0), \
             patch("services.workspace.load_personal_workspace_store", return_value=(synthetic_personal_store, "GitHub Sync (mock/vault)")), \
             patch("services.workspace.save_portfolio_store", return_value=(True, "Mock saved")):

            at = AppTest.from_file("canli.py").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            self.assertEqual(len(at.error), 0, msg=str(at.error))

            # Boots in DEMO SHOWCASE with synthetic showcase positions only
            self.assertEqual(at.session_state["workspace_mode"], "DEMO")
            all_md = " ".join(m.value for m in at.markdown)
            self.assertIn("LIVE PORTFOLIO PRO", all_md)
            self.assertIn("DEMO SHOWCASE", all_md)
            self.assertIn("Invesco NASDAQ 100 ETF", all_md)
            self.assertNotIn("Vanguard S&amp;P 500 ETF", all_md)
            self.assertNotIn("Apple Inc.", all_md)

            # Re-clicking active nav pill (sending None) keeps PORTFOLIO selected cleanly
            at.button_group("primary_nav").set_value(None).run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            self.assertEqual(at.button_group("primary_nav").value, "PORTFOLIO")

            # Walk all sections and sub-views in DEMO mode
            at.button_group("primary_nav").set_value("PERFORMANCE").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))

            at.button_group("primary_nav").set_value("MARKETS & TA").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            at.button_group("sub_nav_markets_ctrl").set_value("Watchlist").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))

            at.button_group("primary_nav").set_value("CASH & REBALANCE").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            self.assertTrue(
                any(ni.key and ni.key.startswith("tgt_w_DEMO_0_") for ni in at.number_input)
            )

            at.button_group("primary_nav").set_value("TAX & INCOME").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))

            at.button_group("primary_nav").set_value("TRADES & REPORTS").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            at.button_group("sub_nav_trades_ctrl").set_value("Trade Manager").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))

            for tm_mode in ("Edit / Delete Trade", "Manual / TEFAS Prices", "Add / Simulate Trade"):
                at.radio(key="tm_view_mode_DEMO").set_value(tm_mode).run()
                self.assertEqual(len(at.exception), 0, msg=f"DEMO {tm_mode}: {at.exception}")

            # Settings switches: Currency -> TRY, Cost -> FIFO, Privacy ON -> back
            at.button_group("primary_nav").set_value("PORTFOLIO").run()
            at.sidebar.radio(key="sb_base_currency").set_value("TRY (₺)").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            self.assertIn("₺", " ".join(m.value for m in at.markdown))

            at.sidebar.radio(key="sb_cost_method").set_value("FIFO").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            self.assertIn("AUTO-FIFO", " ".join(m.value for m in at.markdown))

            at.sidebar.toggle(key="sb_privacy_mode").set_value(True).run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            md_priv = " ".join(m.value for m in at.markdown)
            self.assertIn("PRIVACY ON", md_priv)
            self.assertIn(PRIVACY_MASK, md_priv)
            at.sidebar.toggle(key="sb_privacy_mode").set_value(False).run()
            at.sidebar.radio(key="sb_base_currency").set_value("USD ($)").run()
            at.sidebar.radio(key="sb_cost_method").set_value("WAC").run()

            # Wrong passcode keeps app in DEMO mode and shows sidebar error
            at.sidebar.text_input(key="personal_passcode_input").input("wrong-pass").run()
            next(b for b in at.sidebar.button if b.label == "Unlock Personal Vault").click().run()
            self.assertEqual(at.session_state["workspace_mode"], "DEMO")
            self.assertIsNone(at.session_state["personal_store"])
            self.assertTrue(any("Invalid passcode" in err.value for err in at.sidebar.error))

            # Correct passcode unlocks PERSONAL VAULT cleanly with bumped store_rev
            at.sidebar.text_input(key="personal_passcode_input").input("phase6-secret").run()
            next(b for b in at.sidebar.button if b.label == "Unlock Personal Vault").click().run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            self.assertEqual(len(at.error), 0, msg=str(at.error))
            self.assertEqual(at.session_state["workspace_mode"], "PERSONAL")
            personal_rev = int(at.session_state["store_rev"])
            self.assertGreaterEqual(personal_rev, 1)
            personal_md = " ".join(m.value for m in at.markdown)
            self.assertIn("PERSONAL VAULT", personal_md)
            self.assertNotIn("Invesco NASDAQ 100 ETF", personal_md)
            self.assertIn("Vanguard S&amp;P 500 ETF", personal_md)
            self.assertIn("Apple Inc.", personal_md)
            self.assertTrue(
                any("VOO • Vanguard S&P 500 ETF" in df_el.value.to_string() for df_el in at.dataframe)
            )
            self.assertEqual(
                sum(
                    len(v)
                    for v in at.session_state["portfolio_store"]["transactions"].values()
                ),
                3,
            )

            # Personal CASH & REBALANCE uses PERSONAL_{rev} scoped keys (no stale DEMO target bleed)
            at.button_group("primary_nav").set_value("CASH & REBALANCE").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            self.assertTrue(
                any(
                    ni.key and ni.key.startswith(f"tgt_w_PERSONAL_{personal_rev}_")
                    for ni in at.number_input
                )
            )

            # Personal Trade Manager cycles cleanly
            at.button_group("primary_nav").set_value("TRADES & REPORTS").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            at.button_group("sub_nav_trades_ctrl").set_value("Trade Manager").run()
            for tm_mode in ("Edit / Delete Trade", "Manual / TEFAS Prices"):
                at.radio(key="tm_view_mode_PERSONAL").set_value(tm_mode).run()
                self.assertEqual(len(at.exception), 0, msg=f"PERSONAL {tm_mode}: {at.exception}")

            # Lock & Return to Demo clears personal_store and restores DEMO SHOWCASE
            at.sidebar.button(key="sb_lock_personal_btn").click().run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            self.assertEqual(at.session_state["workspace_mode"], "DEMO")
            self.assertIsNone(at.session_state["personal_store"])
            self.assertIn("DEMO SHOWCASE", " ".join(m.value for m in at.markdown))
            at.button_group("primary_nav").set_value("PORTFOLIO").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            demo_back_md = " ".join(m.value for m in at.markdown)
            self.assertNotIn("Vanguard S&amp;P 500 ETF", demo_back_md)
            self.assertNotIn("Apple Inc.", demo_back_md)
            self.assertIn("Invesco NASDAQ 100 ETF", demo_back_md)


class Phase7SecurityAndIntegrityTest(unittest.TestCase):
    def setUp(self):
        workspace_svc.reset_passcode_rate_limiter()
        market_data_svc._LAST_GOOD_PULSE.clear()
        market_data_svc._LAST_GOOD_SNAP.clear()
        market_data_svc._LAST_GOOD_WATCHLIST.clear()
        market_data_svc.clear_market_caches(scope="all")

    def tearDown(self):
        workspace_svc.reset_passcode_rate_limiter()

    def test_github_vault_optimistic_locking_conflict_and_blob_fallback(self):
        remote_store = normalize_store_data(
            {
                "schema_version": 2,
                "transactions": {
                    "VOO": [
                        {"Date": "2026-01-10", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 1000.0, "Fee": 1.0}
                    ]
                },
            }
        )
        remote_b64 = base64.b64encode(
            json.dumps(remote_store).encode("utf-8")
        ).decode("ascii")

        class _FakeResp:
            def __init__(self, body: dict):
                self._raw = json.dumps(body).encode("utf-8")

            def read(self):
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        env_cfg = {
            "GITHUB_TOKEN": "ghp_mock_token",
            "GITHUB_REPO": "owner/vault",
            "GITHUB_BRANCH": "main",
            "GITHUB_DATA_PATH": "data/portfolio_data.json",
        }

        # 1. Load records remote SHA; save pushes directly with zero blind GETs and updates SHA
        recorded = []
        mode = {"put_status": 200}

        def _fake_urlopen(req, timeout=10):
            url = req.full_url
            method = req.get_method()
            body = json.loads(req.data.decode("utf-8")) if req.data else None
            recorded.append({"url": url, "method": method, "body": body})
            if method == "GET":
                if "/git/blobs/" in url:
                    return _FakeResp({"content": remote_b64, "encoding": "base64"})
                if mode.get("get_large"):
                    return _FakeResp({"sha": "blob_sha_999", "encoding": "none", "content": ""})
                return _FakeResp({"sha": "sha_1", "content": remote_b64})
            if mode["put_status"] == 409:
                raise urllib.error.HTTPError(
                    url, 409, "Conflict", {}, io.BytesIO(b'{"message":"sha mismatch"}')
                )
            return _FakeResp({"content": {"sha": "sha_2"}, "commit": {"sha": "c_2"}})

        with patch.object(workspace_svc, "st") as mock_st, \
             patch.dict(os.environ, env_cfg, clear=True), \
             patch.object(workspace_svc.urllib.request, "urlopen", side_effect=_fake_urlopen), \
             tempfile.TemporaryDirectory() as tmpdir:
            mock_st.secrets = {}
            mock_st.session_state = {}
            local_p = pathlib.Path(tmpdir) / "vault.json"

            loaded, src = workspace_svc.load_personal_workspace_store(local_path=local_p)
            self.assertEqual(src, "GitHub Sync (owner/vault)")
            self.assertEqual(mock_st.session_state["vault_remote_sha"], "sha_1")
            self.assertFalse(mock_st.session_state["vault_remote_degraded"])

            recorded.clear()
            loaded["transactions"]["AAPL"] = [
                {"Date": "2026-02-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 200.0, "Fee": 0.0}
            ]
            ok, msg = workspace_svc.persist_workspace_store(
                loaded,
                "PERSONAL",
                local_path=local_p,
                commit_message="Add BUY AAPL",
            )
            self.assertTrue(ok)
            self.assertIn("Synced to GitHub", msg)
            # Zero GETs before PUT because session already tracks vault_remote_sha
            self.assertEqual([r["method"] for r in recorded], ["PUT"])
            self.assertEqual(recorded[0]["body"]["sha"], "sha_1")
            self.assertEqual(recorded[0]["body"]["message"], "Add BUY AAPL")
            self.assertEqual(mock_st.session_state["vault_remote_sha"], "sha_2")

            # 2. HTTP 409 conflict must fail (False) even when local disk save succeeds
            mode["put_status"] = 409
            ok_conf, msg_conf = workspace_svc.persist_workspace_store(
                loaded, "PERSONAL", local_path=local_p
            )
            self.assertFalse(ok_conf)
            self.assertIn("conflict", msg_conf.lower())
            self.assertIn("conflict", mock_st.session_state["vault_sync_conflict"].lower())

            # 3. force_overwrite=True fetches latest remote SHA and recovers
            mode["put_status"] = 200
            recorded.clear()
            ok_force, _msg_f = workspace_svc.persist_workspace_store(
                loaded, "PERSONAL", local_path=local_p, force_overwrite=True
            )
            self.assertTrue(ok_force)
            self.assertEqual([r["method"] for r in recorded], ["GET", "PUT"])
            self.assertEqual(mock_st.session_state["vault_sync_conflict"], "")

            # 4. >1MB file fallback via Git Blobs API
            mode["get_large"] = True
            large_loaded, large_src = workspace_svc.load_personal_workspace_store(local_path=local_p)
            self.assertEqual(large_src, "GitHub Sync (owner/vault)")
            self.assertIn("VOO", large_loaded["transactions"])
            self.assertEqual(mock_st.session_state["vault_remote_sha"], "blob_sha_999")

        # 5. Degraded remote load blocks remote push until reloaded
        with patch.object(workspace_svc, "st") as mock_st, \
             patch.dict(os.environ, env_cfg, clear=True), \
             patch.object(workspace_svc.urllib.request, "urlopen", side_effect=RuntimeError("network down")), \
             tempfile.TemporaryDirectory() as tmpdir:
            mock_st.secrets = {}
            mock_st.session_state = {}
            local_p = pathlib.Path(tmpdir) / "vault.json"
            _fb, fb_src = workspace_svc.load_personal_workspace_store(local_path=local_p)
            self.assertTrue(fb_src.startswith("Local Fallback"))
            self.assertTrue(mock_st.session_state["vault_remote_degraded"])
            self.assertTrue(mock_st.session_state["vault_load_warning"])

            ok_deg, msg_deg = workspace_svc.persist_workspace_store(
                remote_store, "PERSONAL", local_path=local_p
            )
            self.assertFalse(ok_deg)
            self.assertIn("blocked", msg_deg.lower())

    def test_corrupted_json_backed_up_and_reported(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            p = pathlib.Path(tmpdir) / "portfolio_data.json"
            p.write_text("{broken json", encoding="utf-8")

            store1, err1, bkp1 = load_portfolio_store_safe(p)
            self.assertEqual(store1["transactions"], {})
            self.assertIsNotNone(err1)
            self.assertIsNotNone(bkp1)
            self.assertTrue(bkp1.exists())
            self.assertIn(".corrupt.", bkp1.name)
            self.assertEqual(bkp1.read_text(encoding="utf-8"), "{broken json")

            # Second corrupt load (non-dict JSON) creates a second backup without overwriting the first
            p.write_text("[1, 2, 3]", encoding="utf-8")
            store2, err2, bkp2 = load_portfolio_store_safe(p)
            self.assertEqual(store2["transactions"], {})
            self.assertIsNotNone(err2)
            self.assertIsNotNone(bkp2)
            self.assertTrue(bkp2.exists())
            self.assertNotEqual(bkp1, bkp2)
            self.assertEqual(bkp1.read_text(encoding="utf-8"), "{broken json")
            self.assertEqual(bkp2.read_text(encoding="utf-8"), "[1, 2, 3]")

            # load_personal_workspace_store reports recovery warning in session state
            with patch.object(workspace_svc, "st") as mock_st, \
                 patch.dict(os.environ, {}, clear=True):
                mock_st.secrets = {}
                mock_st.session_state = {}
                rec_store, rec_src = workspace_svc.load_personal_workspace_store(local_path=p)
                self.assertEqual(rec_store["transactions"], {})
                self.assertEqual(rec_src, "Local File (Recovered Backup)")
                self.assertIn("Corrupted portfolio file", mock_st.session_state["vault_load_warning"])

    def test_passcode_hash_and_bruteforce_rate_limiting(self):
        hashed = workspace_svc.hash_passcode("my-vault-secret", iterations=1000)
        self.assertTrue(hashed.startswith("pbkdf2_sha256$1000$"))
        sha256_spec = "sha256$" + hashlib.sha256(b"alt-secret").hexdigest()

        with patch.object(workspace_svc, "st") as mock_st:
            mock_st.secrets = {}

            with patch.dict(os.environ, {"PERSONAL_PASSCODE_HASH": hashed}, clear=True):
                self.assertTrue(workspace_svc.is_passcode_configured())
                self.assertTrue(workspace_svc.verify_passcode("my-vault-secret"))
                self.assertFalse(workspace_svc.verify_passcode("wrong"))

            with patch.dict(os.environ, {"PERSONAL_PASSCODE_HASH": sha256_spec}, clear=True):
                self.assertTrue(workspace_svc.verify_passcode("alt-secret"))
                self.assertFalse(workspace_svc.verify_passcode("wrong"))

            for bad_hash in ("pbkdf2_sha256$bad", "bcrypt$abc", "sha256$nothex"):
                with patch.dict(os.environ, {"PERSONAL_PASSCODE_HASH": bad_hash}, clear=True):
                    self.assertFalse(workspace_svc.verify_passcode("anything"))

            fake_clock = [100.0]
            limiter = workspace_svc._PasscodeRateLimiter(clock=lambda: fake_clock[0])
            with patch.object(workspace_svc, "_PASSCODE_LIMITER", limiter), \
                 patch.dict(os.environ, {"PERSONAL_PASSCODE_HASH": hashed}, clear=True):
                # First 4 failures warn without locking out
                for idx in range(4):
                    ok_a, msg_a = workspace_svc.authenticate_passcode("bad-guess")
                    self.assertFalse(ok_a)
                    self.assertIn("Invalid passcode", msg_a)
                    self.assertEqual(workspace_svc.get_passcode_lockout_remaining(), 0, msg=f"attempt {idx}")

                # 5th failure triggers 30s lockout
                ok_5, msg_5 = workspace_svc.authenticate_passcode("bad-guess")
                self.assertFalse(ok_5)
                self.assertIn("30s", msg_5)
                self.assertEqual(workspace_svc.get_passcode_lockout_remaining(), 30)

                # Even correct passcode is rejected during active lockout
                ok_locked, msg_locked = workspace_svc.authenticate_passcode("my-vault-secret")
                self.assertFalse(ok_locked)
                self.assertIn("Too many failed attempts", msg_locked)

                # Advancing clock past 30s unlocks and resets counter
                fake_clock[0] += 31.0
                self.assertEqual(workspace_svc.get_passcode_lockout_remaining(), 0)
                ok_final, msg_final = workspace_svc.authenticate_passcode("my-vault-secret")
                self.assertTrue(ok_final)
                self.assertEqual(msg_final, "")

    def test_market_cache_thread_safety_and_session_nonce_isolation(self):
        bucket: dict[str, dict] = {}
        errors: list[Exception] = []

        def _worker(tid: int):
            try:
                for step in range(80):
                    key = f"SYM_{(tid * 7 + step) % (market_data_svc.MAX_LAST_GOOD_ENTRIES + 40)}"
                    market_data_svc._set_last_good(bucket, key, {"price": float(step), "nested": [tid, step]})
                    got = market_data_svc._get_last_good(bucket, key)
                    if got is not None:
                        got["nested"].append(-1)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(i,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertLessEqual(len(bucket), market_data_svc.MAX_LAST_GOOD_ENTRIES)

        # Defensive copy check: mutating returned object does not alter bucket contents
        market_data_svc._set_last_good(bucket, "COPY_CHK", {"price": 123.0})
        snap = market_data_svc._get_last_good(bucket, "COPY_CHK")
        snap["price"] = 999.0
        self.assertEqual(market_data_svc._get_last_good(bucket, "COPY_CHK")["price"], 123.0)

        # Session cache_nonce isolates manual refresh without global .clear()
        idx = pd.date_range("2026-11-01", periods=10, freq="B")
        raw = {"QQQ": [{"Date": "2026-11-05", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0}]}
        proc = run_accounting_engine(raw, method="WAC")
        batch_a = _mock_yf_multi_df({
            "USDTRY=X": (idx, [45.0] * 10),
            "GC=F": (idx, [3110.35] * 10),
            "^GSPC": (idx, [6000.0] * 10),
            "XU100.IS": (idx, [10000.0] * 10),
            "QQQ": (idx, [500.0] * 10),
        })
        batch_b = _mock_yf_multi_df({
            "USDTRY=X": (idx, [45.0] * 10),
            "GC=F": (idx, [3110.35] * 10),
            "^GSPC": (idx, [6000.0] * 10),
            "XU100.IS": (idx, [10000.0] * 10),
            "QQQ": (idx, [525.0] * 10),
        })
        call_count = {"n": 0}

        def _mock_dl(*_args, **_kwargs):
            call_count["n"] += 1
            return batch_a if call_count["n"] == 1 else batch_b

        with patch.object(market_data_svc.yf, "download", side_effect=_mock_dl), \
             patch.object(market_data_svc.yf, "Ticker") as mock_tkr:
            mock_tkr.return_value.fast_info.last_price = None
            res0, _, _, _ = market_data_svc.fetch_portfolio_data(proc, cache_nonce=0)
            res0_cached, _, _, _ = market_data_svc.fetch_portfolio_data(proc, cache_nonce=0)
            res1, _, _, _ = market_data_svc.fetch_portfolio_data(proc, cache_nonce=1)
            res0_still, _, _, _ = market_data_svc.fetch_portfolio_data(proc, cache_nonce=0)

        self.assertEqual(call_count["n"], 2)
        self.assertAlmostEqual(res0[0]["Current Price"], 500.0, places=2)
        self.assertAlmostEqual(res0_cached[0]["Current Price"], 500.0, places=2)
        self.assertAlmostEqual(res1[0]["Current Price"], 525.0, places=2)
        self.assertAlmostEqual(res0_still[0]["Current Price"], 500.0, places=2)

        # Ensure UI modules do not trigger process-wide clear_market_caches
        repo_root = pathlib.Path(__file__).resolve().parent.parent
        for rel in ("canli.py", "ui/header.py", "ui/tabs/simulator_tab.py", "ui/tabs/ledger_tab.py"):
            src_txt = (repo_root / rel).read_text(encoding="utf-8")
            self.assertNotIn("clear_market_caches(", src_txt, msg=rel)

    def test_edit_preservation_and_csv_oversell_blocking(self):
        # 1. Canonical sort_raw_transactions respects Seq across engine & validator
        same_day = [
            {"Date": "2026-06-01", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 110.0, "Fee": 0.0, "Seq": 2},
            {"Date": "2026-06-01", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 200.0, "Fee": 0.0, "Seq": 1},
        ]
        sorted_tx = sort_raw_transactions(same_day)
        self.assertEqual(sorted_tx[0]["Action"], "BUY")
        self.assertEqual(validate_ticker_ledger_sequence("AAA", same_day), [])

        bad_seq = [
            {"Date": "2026-06-01", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 110.0, "Fee": 0.0, "Seq": 1},
            {"Date": "2026-06-01", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 200.0, "Fee": 0.0, "Seq": 2},
        ]
        self.assertTrue(validate_ticker_ledger_sequence("AAA", bad_seq))

        # 2. Validation rejects negative Fee_TRY, bool/non-numeric Seq, and non-finite TRY_Amount
        self.assertTrue(validate_transaction_entry("AAA", {"Date": "2026-06-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0, "Fee_TRY": -5.0}))
        self.assertTrue(validate_transaction_entry("AAA", {"Date": "2026-06-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0, "Seq": True}))
        self.assertTrue(validate_transaction_entry("AAA", {"Date": "2026-06-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0, "Seq": "abc"}))
        self.assertTrue(validate_transaction_entry("AAA", {"Date": "2026-06-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0, "TRY_Amount": float("nan")}))

        # 3. CSV parser: Seq, Fee_TRY, blank rows, missing headers, oversell blocking, duplicate detection
        missing_hdr_parsed, missing_hdr_warn = parse_csv_transactions("Foo,Bar\n1,2\n")
        self.assertEqual(missing_hdr_parsed, {})
        self.assertTrue(missing_hdr_warn and "missing required" in missing_hdr_warn[0].lower())

        csv_seq = (
            "Date,Ticker,Action,Quantity,Gross_Amount,Gross_Proceeds,Fee,Fee_TRY,Seq,Note\n"
            "2026-11-10,NVDA,BUY,2,200,,1,45,1,Morning buy\n"
            ",,,,,\n"
            "2026-11-10,NVDA,SELL,5,,600,1,45,2,Oversell attempt\n"
        )
        parsed_seq, warn_seq = parse_csv_transactions(csv_seq)
        self.assertEqual(warn_seq, [])
        self.assertEqual(len(parsed_seq["NVDA"]), 2)
        self.assertEqual(parsed_seq["NVDA"][0]["Seq"], 1)
        self.assertEqual(parsed_seq["NVDA"][0]["Fee_TRY"], 45.0)

        existing = {"NVDA": [{"Date": "2026-11-10", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 200.0, "Fee": 1.0}]}
        merge_errs = validate_merged_transactions(existing, parsed_seq)
        self.assertIn("NVDA", merge_errs)

        dups = find_duplicate_transactions(existing, parsed_seq)
        self.assertTrue(dups and "matches an existing transaction" in dups[0])

        # 4. simulator_tab.py no longer references nonexistent Cost_Basis
        repo_root = pathlib.Path(__file__).resolve().parent.parent
        sim_txt = (repo_root / "ui" / "tabs" / "simulator_tab.py").read_text(encoding="utf-8")
        self.assertNotIn("Cost_Basis", sim_txt)

        # 5. AppTest: Edit Trade clears Fee_TRY when set to 0 and preserves Seq
        idx = pd.date_range("2026-01-01", "2026-12-12", freq="B")
        n = len(idx)
        mock_batch = _mock_yf_multi_df({
            "USDTRY=X": (idx, [45.0] * n),
            "GC=F": (idx, [3110.35] * n),
            "^GSPC": (idx, [6000.0] * n),
            "XU100.IS": (idx, [10000.0] * n),
            "NVDA": (idx, [140.0] * n),
        })
        personal_with_seq = normalize_store_data({
            "schema_version": 2,
            "transactions": {
                "NVDA": [
                    {
                        "Date": "2026-06-01",
                        "Action": "BUY",
                        "Quantity": 2.0,
                        "Gross_Amount": 250.0,
                        "Fee": 1.5,
                        "Fee_TRY": 67.5,
                        "Seq": 2,
                        "Note": "Seq trade",
                    }
                ]
            },
        })

        def _fake_tkr(_sym):
            m = MagicMock()
            m.fast_info.last_price = 140.0
            m.history.return_value = pd.DataFrame()
            return m

        with patch.dict(os.environ, {"PERSONAL_PASSCODE": "phase7-key"}, clear=False), \
             patch.object(market_data_svc.yf, "download", return_value=mock_batch), \
             patch.object(market_data_svc.yf, "Ticker", side_effect=_fake_tkr), \
             patch("streamlit_autorefresh.st_autorefresh", return_value=0), \
             patch("services.workspace.load_personal_workspace_store", return_value=(personal_with_seq, "Local File")), \
             patch("services.workspace.save_portfolio_store", return_value=(True, "Saved")):

            at = AppTest.from_file("canli.py").run()
            at.sidebar.text_input(key="personal_passcode_input").input("phase7-key").run()
            next(b for b in at.sidebar.button if b.label == "Unlock Personal Vault").click().run()
            self.assertEqual(at.session_state["workspace_mode"], "PERSONAL")

            at.button_group("primary_nav").set_value("TRADES & REPORTS").run()
            at.button_group("sub_nav_trades_ctrl").set_value("Trade Manager").run()
            at.radio(key="tm_view_mode_PERSONAL").set_value("Edit / Delete Trade").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))

            rev_now = int(at.session_state["store_rev"])
            fee_try_key = f"tm_ed_feetry_PERSONAL_{rev_now}_NVDA_0_BUY"
            at.number_input(key=fee_try_key).set_value(0.0).run()
            next(b for b in at.button if b.label == "Save Transaction Edit").click().run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))

            edited_tx = at.session_state["personal_store"]["transactions"]["NVDA"][0]
            self.assertEqual(edited_tx["Seq"], 2)
            self.assertNotIn("Fee_TRY", edited_tx)

    def test_stale_submodule_hot_reload_recovery(self):
        repo_root = pathlib.Path(__file__).resolve().parent.parent
        probe = """
import pathlib, sys, types
root = pathlib.Path.cwd()

# Simulate warm Streamlit Cloud process holding stale submodules from an older commit
stale_svc_pkg = types.ModuleType("services")
stale_svc_pkg.__file__ = str(root / "services" / "__init__.py")
stale_svc_pkg.__path__ = [str(root / "services")]
sys.modules["services"] = stale_svc_pkg

stale_ws = types.ModuleType("services.workspace")
stale_ws.__file__ = str(root / "services" / "workspace.py")
sys.modules["services.workspace"] = stale_ws

stale_data_pkg = types.ModuleType("data")
stale_data_pkg.__file__ = str(root / "data" / "__init__.py")
stale_data_pkg.__path__ = [str(root / "data")]
sys.modules["data"] = stale_data_pkg

stale_store = types.ModuleType("data.store")
stale_store.__file__ = str(root / "data" / "store.py")
sys.modules["data.store"] = stale_store

preamble = (root / "canli.py").read_text(encoding="utf-8").split("\\nNAV_SECTIONS =", 1)[0]
ns = {"__file__": str(root / "canli.py"), "__name__": "canli_hotreload_probe"}
exec(compile(preamble, str(root / "canli.py"), "exec"), ns)

assert callable(ns["authenticate_passcode"])
assert callable(ns["export_store_json_bytes"])
assert "services.workspace" in sys.modules
assert hasattr(sys.modules["services.workspace"], "authenticate_passcode")
assert "_liveportfolio_module_mtimes" in sys.modules
assert "services.workspace" in sys.modules["_liveportfolio_module_mtimes"].mtimes

# Normal rerun without file changes must NOT evict local modules
assert ns["_evict_if_local_modules_changed"]() is False

# Simulated mtime drift (e.g. git pull) evicts all stale local modules cleanly
sys.modules["_liveportfolio_module_mtimes"].mtimes["services.workspace"] -= 10.0
assert ns["_evict_if_local_modules_changed"]() is True
assert "services.workspace" not in sys.modules
assert "data.store" not in sys.modules
print("HOT_RELOAD_OK")
"""
        proc = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            msg=f"stdout={proc.stdout}\nstderr={proc.stderr}",
        )
        self.assertIn("HOT_RELOAD_OK", proc.stdout)

    def test_concurrent_hot_reload_import_lock_prevents_deadlock(self):
        repo_root = pathlib.Path(__file__).resolve().parent.parent
        probe = """
import pathlib, sys, threading, time
root = pathlib.Path.cwd()
preamble = (root / "canli.py").read_text(encoding="utf-8").split("\\nNAV_SECTIONS =", 1)[0]
code = compile(preamble, str(root / "canli.py"), "exec")

exec(code, {"__file__": str(root / "canli.py"), "__name__": "canli_init"})

for _round in range(10):
    sys.modules["_liveportfolio_module_mtimes"].mtimes["services.workspace"] -= 10.0
    barrier = threading.Barrier(4)
    errs = []

    def _worker(idx: int):
        try:
            barrier.wait()
            if idx > 0:
                time.sleep(idx * 0.001)
            exec(code, {"__file__": str(root / "canli.py"), "__name__": f"canli_w{idx}"})
        except BaseException as exc:
            errs.append((type(exc).__module__, type(exc).__name__, str(exc)))

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errs, f"Concurrent hot-reload raised: {errs}"

assert "_liveportfolio_reload_lock_holder" in sys.modules
print("CONCURRENT_RELOAD_OK")
"""
        proc = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            msg=f"stdout={proc.stdout}\nstderr={proc.stderr}",
        )
        self.assertIn("CONCURRENT_RELOAD_OK", proc.stdout)


class Phase8AccuracyAndUxTest(unittest.TestCase):
    def setUp(self):
        market_data_svc._LAST_GOOD_PULSE.clear()
        market_data_svc._LAST_GOOD_SNAP.clear()
        market_data_svc._LAST_GOOD_WATCHLIST.clear()
        tefas_svc._LAST_GOOD_TEFAS_HIST.clear()
        tefas_svc._LAST_GOOD_TEFAS_INFO.clear()
        market_data_svc.clear_market_caches(scope="all")

    def test_twr_same_day_rotation_and_daily_cost_reopen_residue(self):
        # Day 0: BUY A $100 -> Day 1: A = $110 (+10%) -> Day 2: SELL A $110 + BUY B $110, B ends Day 2 at $121 (+10%)
        idx = pd.date_range("2026-11-02", periods=3, freq="B")
        d0, d1, d2 = [d.strftime("%Y-%m-%d") for d in idx]
        raw_rot = {
            "A": [
                {"Date": d0, "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0},
                {"Date": d2, "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 110.0, "Fee": 0.0, "Seq": 1},
            ],
            "B": [
                {"Date": d2, "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 110.0, "Fee": 0.0, "Seq": 2},
            ],
        }
        proc_rot = run_accounting_engine(raw_rot, method="WAC")
        df_hist = pd.DataFrame(
            {
                "Active_Cost": [100.0, 100.0, 110.0],
                "Active_Value": [100.0, 110.0, 121.0],
                "Total_Net_Profit": [0.0, 10.0, 21.0],
            },
            index=idx,
        )
        twr_out = compute_twr_and_risk(df_hist, proc_rot, risk_free_rate=RISK_FREE_RATE)
        # Same-day rotation must yield +21.00% (1.10 * 1.10 - 1), NOT ~+15.24% double-counted denominator
        self.assertAlmostEqual(twr_out["metrics"]["twr_total_pct"], 21.0, places=4)

        # Close/reopen cycle must have zero leftover WAC rounding residue in Active_Cost
        end_dt = max(pd.Timestamp("2026-12-14"), pd.Timestamp.now().normalize())
        h_idx = pd.date_range("2026-11-02", end_dt, freq="B")
        raw_reopen = {
            "QQQ": [
                {"Date": "2026-11-02", "Action": "BUY", "Quantity": 3.0, "Gross_Amount": 300.0, "Fee": 0.0},
                {"Date": "2026-11-04", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 100.0, "Fee": 0.0},
                {"Date": "2026-11-06", "Action": "SELL", "Quantity": 2.0, "Gross_Proceeds": 200.0, "Fee": 0.0},
                {"Date": "2026-11-12", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 100.0, "Fee": 0.0},
            ]
        }
        proc_reopen = run_accounting_engine(raw_reopen, method="WAC")
        mock_batch = _mock_yf_multi_df(
            {
                "USDTRY=X": (h_idx, [45.0] * len(h_idx)),
                "QQQ": (h_idx, [100.0] * len(h_idx)),
            }
        )
        with patch.object(market_data_svc.yf, "download", return_value=mock_batch):
            df_h = market_data_svc.fetch_historical_chart_data(proc_reopen)
        self.assertIn("USDTRY", df_h.columns)
        # While closed (2026-11-09..2026-11-11), Active_Cost == 0.0; after reopen (2026-11-12+), exact 100.0
        self.assertAlmostEqual(float(df_h.loc["2026-11-10", "Active_Cost"]), 0.0, places=6)
        self.assertAlmostEqual(float(df_h.loc["2026-11-12", "Active_Cost"]), 100.0, places=6)

    def test_try_historical_fx_conversion_twr_and_xirr(self):
        # Exact 1-year test: asset flat at $100 USD while USD/TRY climbs 40 -> 50 (+25%), BIST100 climbs 10000 -> 15000 (+50% TRY)
        end_dt = max(pd.Timestamp("2026-11-03"), pd.Timestamp.now().normalize())
        h_idx = pd.date_range("2025-11-03", end_dt, freq="B")
        n = len(h_idx)
        usd_series = [40.0 + (10.0 * i / max(n - 1, 1)) for i in range(n)]
        xu_series = [10000.0 + (5000.0 * i / max(n - 1, 1)) for i in range(n)]
        raw = {
            "GRID": [
                {"Date": "2025-11-03", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0}
            ]
        }
        proc = run_accounting_engine(raw, method="WAC")
        mock_batch = _mock_yf_multi_df(
            {
                "USDTRY=X": (h_idx, usd_series),
                "GRID": (h_idx, [100.0] * n),
                "XU100.IS": (h_idx, xu_series),
            }
        )
        with patch.object(market_data_svc.yf, "download", return_value=mock_batch):
            df_h = market_data_svc.fetch_historical_chart_data(proc, benchmark_ticker="XU100.IS")

        self.assertIn("USDTRY", df_h.columns)
        usd_res = compute_twr_and_risk(df_h, proc, currency_mode="USD")
        try_res = compute_twr_and_risk(df_h, proc, currency_mode="TRY")
        self.assertAlmostEqual(usd_res["metrics"]["twr_total_pct"], 0.0, places=4)
        self.assertAlmostEqual(try_res["metrics"]["twr_total_pct"], 25.0, places=2)
        # In TRY mode, XU100.IS benchmark reflects true native TRY +50% return
        self.assertAlmostEqual(try_res["metrics"]["benchmark_total_pct"], 50.0, places=2)

        # Synthetic exact 1-year TRY XIRR check: $100 at 40.0 -> $100 at 50.0 = +25.00%
        synth_idx = pd.DatetimeIndex([pd.Timestamp("2025-01-01"), pd.Timestamp("2026-01-01")])
        fx_synth = pd.Series([40.0, 50.0], index=synth_idx)
        synth_proc = run_accounting_engine(
            {"GRID": [{"Date": "2025-01-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0}]}
        )
        xirr_usd = compute_xirr(synth_proc, 100.0, as_of_date=date(2026, 1, 1))
        xirr_try = compute_xirr(synth_proc, 100.0, as_of_date=date(2026, 1, 1), fx_series=fx_synth)
        self.assertAlmostEqual(xirr_usd, 0.0, places=2)
        self.assertAlmostEqual(xirr_try, 25.0, places=2)

    def test_stock_split_accounting_validation_csv_and_history(self):
        raw_split = {
            "NVDA": [
                {"Date": "2026-11-02", "Action": "BUY", "Quantity": 4.0, "Gross_Amount": 400.0, "Fee": 0.0},
                {"Date": "2026-11-04", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 300.0, "Fee": 0.0},
                {"Date": "2026-11-09", "Action": "SPLIT", "Quantity": 0.0, "Ratio": 2.0, "Fee": 0.0, "Note": "2:1 Split"},
                {"Date": "2026-11-12", "Action": "SELL", "Quantity": 8.0, "Gross_Proceeds": 600.0, "Fee": 0.0},
            ]
        }
        wac = run_accounting_engine(raw_split, method="WAC")["NVDA"]
        fifo = run_accounting_engine(raw_split, method="FIFO")["NVDA"]

        # Pre-split: 6 shares, $700 cost. At 2:1 split -> 12 shares, $700 cost unchanged
        self.assertAlmostEqual(wac[2]["Running_Qty"], 12.0, places=6)
        self.assertAlmostEqual(wac[2]["Running_Cost"], 700.0, places=4)
        self.assertAlmostEqual(wac[2]["Total_Cost"], 0.0, places=4)
        self.assertAlmostEqual(wac[2]["Running_Avg_Cost"], 700.0 / 12.0, places=4)

        # Post-split SELL of 8 shares: FIFO matches first lot (4*2=8 shares @ $400 cost) -> $200 realized gain
        self.assertAlmostEqual(fifo[3]["Realized_Profit"], 200.0, places=2)
        self.assertAlmostEqual(fifo[3]["Running_Qty"], 4.0, places=6)
        self.assertAlmostEqual(fifo[3]["Running_Cost"], 300.0, places=2)

        # Reverse split 1:2 halves share count and preserves cost
        rev_split = run_accounting_engine(
            {
                "REV": [
                    {"Date": "2026-11-02", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 100.0, "Fee": 0.0},
                    {"Date": "2026-11-05", "Action": "SPLIT", "Quantity": 0.0, "Ratio": 0.5, "Fee": 0.0},
                ]
            }
        )["REV"]
        self.assertAlmostEqual(rev_split[-1]["Running_Qty"], 5.0, places=6)
        self.assertAlmostEqual(rev_split[-1]["Running_Avg_Cost"], 20.0, places=4)

        # Validation guards: reject SPLIT with 0 holdings, invalid Ratio, and deleting required SPLIT
        self.assertTrue(
            validate_ticker_ledger_sequence(
                "EMPTY",
                [{"Date": "2026-11-02", "Action": "SPLIT", "Quantity": 0.0, "Ratio": 2.0, "Fee": 0.0}],
            )
        )
        self.assertTrue(
            validate_transaction_entry(
                "NVDA",
                {"Date": "2026-11-02", "Action": "SPLIT", "Quantity": 0.0, "Ratio": 0.0, "Fee": 0.0},
            )
        )
        _unchanged, del_errs = delete_transaction_entry(raw_split, "NVDA", 2)
        self.assertTrue(del_errs)

        # CSV parser handles SPLIT & Turkish BEDELSIZ + sample CSV template parses cleanly
        csv_text = (
            "Tarih;Sembol;Islem_Tipi;Adet;Oran;Tutar;Not\n"
            "2026-11-01;ASELS.IS;ALIS;10;;1000;Ilk alim\n"
            "2026-11-10;ASELS.IS;BEDELSIZ;0;2,5;;%150 Bedelsiz\n"
        )
        parsed_csv, csv_warns = parse_csv_transactions(csv_text)
        self.assertEqual(csv_warns, [])
        self.assertEqual(parsed_csv["ASELS.IS"][1]["Action"], "SPLIT")
        self.assertAlmostEqual(parsed_csv["ASELS.IS"][1]["Ratio"], 2.5, places=4)

        tpl_parsed, tpl_warns = parse_csv_transactions(build_sample_csv_template())
        self.assertEqual(tpl_warns, [])
        self.assertIn("GRID", tpl_parsed)
        self.assertEqual(tpl_parsed["GRID"][-1]["Action"], "SPLIT")

        # Historical chart un-adjusts Yahoo split-adjusted closes so Active_Value stays continuous
        end_dt = max(pd.Timestamp("2026-11-12"), pd.Timestamp.now().normalize())
        h_idx = pd.date_range("2026-11-02", end_dt, freq="B")
        proc_hist = run_accounting_engine(
            {
                "NVDA": [
                    {"Date": "2026-11-02", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 200.0, "Fee": 0.0},
                    {"Date": "2026-11-06", "Action": "SPLIT", "Quantity": 0.0, "Ratio": 2.0, "Fee": 0.0},
                ]
            }
        )
        mock_batch = _mock_yf_multi_df(
            {
                "USDTRY=X": (h_idx, [45.0] * len(h_idx)),
                "NVDA": (h_idx, [50.0] * len(h_idx)),  # Yahoo split-adjusted to $50 across full range
            }
        )
        with patch.object(market_data_svc.yf, "download", return_value=mock_batch):
            df_sp_hist = market_data_svc.fetch_historical_chart_data(proc_hist)
        self.assertAlmostEqual(float(df_sp_hist.loc["2026-11-05", "Active_Value"]), 200.0, places=2)
        self.assertAlmostEqual(float(df_sp_hist.loc["2026-11-06", "Active_Value"]), 200.0, places=2)

        # TA trade markers emit SPLIT marker
        markers = build_ta_trade_markers(proc_hist["NVDA"], h_idx)
        self.assertTrue(any(m["text"] == "SPLIT" for m in markers))

    def test_tefas_auto_nav_client_precedence_and_fallback(self):
        self.assertTrue(tefas_svc.is_tefas_ticker("IOG", {"asset_class": "TEFAS Fund"}))
        self.assertFalse(tefas_svc.is_tefas_ticker("QQQ", {"asset_class": "US ETF"}))
        self.assertFalse(tefas_svc.is_tefas_ticker("MYFUND", {"asset_class": "TEFAS Fund"}))
        self.assertFalse(tefas_svc.is_tefas_ticker("USD_NEMA", None))

        call_state = {"iog_hits": 0}

        class _FakeResp:
            def __init__(self, body_str: str, content_type: str = "application/json"):
                self._raw = body_str.encode("utf-8")
                self.headers = {"Content-Type": content_type}

            def read(self):
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        def _mock_urlopen(req, timeout=8.0):
            payload = json.loads(req.data.decode("utf-8"))
            code = payload.get("fonKodu")
            if code == "IOG":
                call_state["iog_hits"] += 1
                if call_state["iog_hits"] == 1:
                    raise urllib.error.HTTPError(req.full_url, 429, "Rate Limit", {}, io.BytesIO(b""))
                return _FakeResp(
                    json.dumps(
                        {
                            "errorCode": None,
                            "errorMessage": None,
                            "resultList": [
                                {"fonKodu": "IOG", "tarih": "2026-11-10", "fiyat": 9.0},
                                {"fonKodu": "IOG", "tarih": "2026-11-12", "fiyat": 10.0},
                                {"fonKodu": "IOG", "tarih": "2026-11-13", "fiyat": 11.25},
                            ],
                        }
                    )
                )
            if code == "EMPTY":
                return _FakeResp(
                    json.dumps({"errorCode": "ERR-001", "errorMessage": "Index 0 out of bounds for length 0", "resultList": []})
                )
            if code == "WAF":
                return _FakeResp("<html><body>Blocked</body></html>", content_type="text/html")
            return _FakeResp(json.dumps({"errorCode": None, "resultList": []}))

        with patch.object(tefas_svc.urllib.request, "urlopen", side_effect=_mock_urlopen), \
             patch.object(tefas_svc.time, "sleep", return_value=None):
            s_iog = tefas_svc.fetch_tefas_history("IOG", period_months="1")
            self.assertEqual(len(s_iog), 3)
            self.assertAlmostEqual(float(s_iog.iloc[-1]), 11.25, places=4)
            self.assertTrue(tefas_svc.fetch_tefas_history("EMPTY", period_months="1").empty)
            self.assertTrue(tefas_svc.fetch_tefas_history("WAF", period_months="1").empty)

            # Precedence test: IOG (no manual price) uses Auto TEFAS NAV; TLY (explicit manual override) keeps manual price
            raw = {
                "IOG": [{"Date": "2026-11-10", "Action": "BUY", "Quantity": 100.0, "Gross_Amount": 20.0, "Fee": 0.0}],
                "TLY": [{"Date": "2026-11-10", "Action": "BUY", "Quantity": 100.0, "Gross_Amount": 100.0, "Fee": 0.0}],
            }
            overrides = {
                "IOG": {"name": "IOG • Silver Fund", "asset_class": "TEFAS Fund", "native_currency": "TRY", "is_manual": True},
                "TLY": {"name": "TLY • Tera Fund", "asset_class": "TEFAS Fund", "native_currency": "TRY", "is_manual": True},
            }
            manual_prices = {
                "TLY": {"price": 67.5, "currency": "TRY", "updated_at": "2026-12-12"},
            }
            proc = run_accounting_engine(raw, method="WAC")
            idx = pd.date_range("2026-11-09", max(pd.Timestamp("2026-11-16"), pd.Timestamp.now().normalize()), freq="B")
            mock_batch = _mock_yf_multi_df(
                {
                    "USDTRY=X": (idx, [45.0] * len(idx)),
                    "GC=F": (idx, [3110.35] * len(idx)),
                    "^GSPC": (idx, [6000.0] * len(idx)),
                    "XU100.IS": (idx, [10000.0] * len(idx)),
                }
            )
            with patch.object(market_data_svc.yf, "download", return_value=mock_batch):
                res, errs, fx_r, _pulse = market_data_svc.fetch_portfolio_data(
                    proc, manual_prices=manual_prices, asset_overrides=overrides
                )
                df_h = market_data_svc.fetch_historical_chart_data(
                    proc, manual_prices=manual_prices, asset_overrides=overrides
                )

            self.assertEqual(errs, [])
            by_tkr = {r["Ticker"]: r for r in res}
            # IOG valued at 11.25 TRY / 45.0 = $0.25 -> 100 * 0.25 = $25.00 with real 12.5% 1D change
            self.assertAlmostEqual(by_tkr["IOG"]["Current Price"], 0.25, places=4)
            self.assertAlmostEqual(by_tkr["IOG"]["Current Value"], 25.0, places=2)
            self.assertAlmostEqual(by_tkr["IOG"]["Daily Change (%)"], 12.5, places=2)
            self.assertIsNotNone(by_tkr["IOG"]["Sparkline"])
            # TLY explicit manual override takes priority over TEFAS: 67.5 / 45.0 = $1.50
            self.assertAlmostEqual(by_tkr["TLY"]["Current Price"], 1.50, places=4)
            self.assertFalse(df_h.empty)
            self.assertAlmostEqual(float(df_h["Active_Value"].iloc[-1]), 25.0 + 150.0, places=2)

    def test_market_holidays_and_conditional_parallel_fast_info_and_fx_warning(self):
        # US holidays: Observed July 4 2026 (July 3), Thanksgiving Nov 26, Christmas Dec 25, Good Friday Apr 3
        us_2026 = get_us_market_holidays(2026)
        self.assertIn(date(2026, 4, 3), us_2026)
        self.assertIn(date(2026, 7, 3), us_2026)
        self.assertIn(date(2026, 11, 26), us_2026)
        self.assertIn(date(2026, 12, 25), us_2026)
        st_thanksgiving = get_market_statuses(datetime(2026, 11, 26, 16, 0, tzinfo=timezone.utc))
        self.assertEqual(st_thanksgiving["US"]["label"], "HOLIDAY")
        self.assertEqual(st_thanksgiving["US"]["state"], "closed")

        # BIST holidays: Apr 23, Oct 29, Kurban Bayrami May 27 2026
        bist_2026 = get_bist_market_holidays(2026)
        self.assertIn(date(2026, 4, 23), bist_2026)
        self.assertIn(date(2026, 10, 29), bist_2026)
        self.assertIn(date(2026, 5, 27), bist_2026)
        st_cumhuriyet = get_market_statuses(datetime(2026, 10, 29, 10, 0, tzinfo=timezone.utc))
        self.assertEqual(st_cumhuriyet["BIST"]["label"], "HOLIDAY")
        self.assertFalse(is_market_active_for_ticker("ASELS.IS", st_cumhuriyet))
        self.assertFalse(is_market_active_for_ticker("QQQ", st_thanksgiving))
        self.assertTrue(is_market_active_for_ticker("GC=F", st_thanksgiving))

        # Conditional fast_info: 0 calls when markets closed; concurrent calls when US open
        idx = pd.date_range("2026-12-01", periods=5, freq="B")
        raw = {
            "QQQ": [{"Date": "2026-12-02", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 500.0, "Fee": 0.0}],
            "MSFT": [{"Date": "2026-12-02", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 400.0, "Fee": 0.0}],
        }
        proc = run_accounting_engine(raw)
        mock_batch = _mock_yf_multi_df(
            {
                "USDTRY=X": (idx, [45.0] * 5),
                "GC=F": (idx, [3110.35] * 5),
                "^GSPC": (idx, [6000.0] * 5),
                "XU100.IS": (idx, [10000.0] * 5),
                "QQQ": (idx, [500.0] * 5),
                "MSFT": (idx, [400.0] * 5),
            }
        )
        fast_calls = []

        def _spy_ticker(sym):
            m = MagicMock()
            type(m.fast_info).last_price = property(
                lambda _self, s=sym: (fast_calls.append(s) or (505.0 if s == "QQQ" else 408.0))
            )
            m.history.return_value = pd.DataFrame()
            return m

        with patch.object(market_data_svc.yf, "download", return_value=mock_batch), \
             patch.object(market_data_svc.yf, "Ticker", side_effect=_spy_ticker), \
             patch.object(
                 market_data_svc,
                 "get_market_statuses",
                 return_value={"US": {"label": "CLOSED", "state": "closed"}, "BIST": {"label": "CLOSED", "state": "closed"}},
             ):
            market_data_svc.fetch_portfolio_data(proc, cache_nonce=101)
            self.assertEqual(fast_calls, [])

        with patch.object(market_data_svc.yf, "download", return_value=mock_batch), \
             patch.object(market_data_svc.yf, "Ticker", side_effect=_spy_ticker), \
             patch.object(
                 market_data_svc,
                 "get_market_statuses",
                 return_value={"US": {"label": "OPEN", "state": "open"}, "BIST": {"label": "CLOSED", "state": "closed"}},
             ):
            res_open, _, _, _ = market_data_svc.fetch_portfolio_data(proc, cache_nonce=102)
            self.assertEqual(set(fast_calls), {"QQQ", "MSFT"})
            by_t = {r["Ticker"]: r for r in res_open}
            self.assertAlmostEqual(by_t["QQQ"]["Current Price"], 505.0, places=2)
            self.assertAlmostEqual(by_t["MSFT"]["Current Price"], 408.0, places=2)

        # Fallback FX warning when USDTRY=X fails completely
        no_fx_batch = _mock_yf_multi_df(
            {
                "GC=F": (idx, [3110.35] * 5),
                "^GSPC": (idx, [6000.0] * 5),
                "XU100.IS": (idx, [10000.0] * 5),
                "QQQ": (idx, [500.0] * 5),
                "MSFT": (idx, [400.0] * 5),
            }
        )
        market_data_svc._LAST_GOOD_PULSE.clear()
        with patch.object(market_data_svc.yf, "download", return_value=no_fx_batch), \
             patch.object(market_data_svc.yf, "Ticker") as mk_t:
            mk_t.return_value.fast_info.last_price = None
            mk_t.return_value.history.return_value = pd.DataFrame()
            _res, _errs, _fx, pulse_fb = market_data_svc.fetch_portfolio_data(proc, cache_nonce=103)
            self.assertTrue(pulse_fb["USDTRY"]["is_fallback"])

            at_fx = AppTest.from_file("canli.py").run()
            self.assertEqual(len(at_fx.exception), 0, msg=str(at_fx.exception))
            self.assertTrue(
                any("fallback" in w.value.lower() for w in at_fx.warning),
                msg=f"Warnings={[w.value for w in at_fx.warning]}",
            )

    def test_trade_cash_auto_sync_helper(self):
        c_buy = build_cash_entry_for_trade(
            "GRID",
            {"Date": "2026-12-01", "Action": "BUY"},
            input_currency="USD",
            gross_input=100.0,
            fee_input=1.5,
        )
        self.assertIsNotNone(c_buy)
        self.assertEqual(c_buy["Type"], "WITHDRAWAL")
        self.assertEqual(c_buy["Currency"], "USD")
        self.assertAlmostEqual(c_buy["Amount"], 101.5, places=2)
        self.assertEqual(validate_cash_entry(c_buy), [])

        c_sell = build_cash_entry_for_trade(
            "ASELS.IS",
            {"Date": "2026-12-02", "Action": "SELL"},
            input_currency="TRY",
            gross_input=5000.0,
            fee_input=25.0,
        )
        self.assertEqual(c_sell["Type"], "DEPOSIT")
        self.assertEqual(c_sell["Currency"], "TRY")
        self.assertAlmostEqual(c_sell["Amount"], 4975.0, places=2)
        self.assertEqual(validate_cash_entry(c_sell), [])

        c_div = build_cash_entry_for_trade(
            "QQQ",
            {"Date": "2026-12-03", "Action": "DIVIDEND"},
            input_currency="USD",
            gross_input=12.0,
            fee_input=1.2,
        )
        self.assertEqual(c_div["Type"], "INTEREST")
        self.assertAlmostEqual(c_div["Amount"], 10.8, places=2)
        self.assertEqual(validate_cash_entry(c_div), [])

        self.assertIsNone(
            build_cash_entry_for_trade("QQQ", {"Date": "2026-12-03", "Action": "DRIP"}, gross_input=10.0)
        )
        self.assertIsNone(
            build_cash_entry_for_trade("NVDA", {"Date": "2026-12-03", "Action": "SPLIT"}, gross_input=0.0)
        )

    def test_fragment_refresh_cross_tab_navigation_and_custom_ta_symbol_apptest(self):
        idx = pd.date_range("2025-01-01", max(pd.Timestamp("2026-12-14"), pd.Timestamp.now().normalize()), freq="B")
        n = len(idx)
        all_mock_syms = {
            "USDTRY=X": (idx, [45.0] * n),
            "GC=F": (idx, [3110.35 + (i % 7) for i in range(n)]),
            "^GSPC": (idx, [6000.0] * n),
            "XU100.IS": (idx, [10000.0] * n),
            "QQQ": (idx, [520.0 + (i % 5) for i in range(n)]),
            "MSFT": (idx, [450.0 + (i % 4) for i in range(n)]),
            "NVDA": (idx, [140.0 + (i % 3) for i in range(n)]),
            "GRID": (idx, [155.0 + (i % 5) for i in range(n)]),
            "ASELS.IS": (idx, [160.0 + (i % 4) for i in range(n)]),
            "THYAO.IS": (idx, [330.0] * n),
            "SPY": (idx, [580.0] * n),
            "AAPL": (idx, [225.0] * n),
        }
        mock_batch = _mock_yf_multi_df(all_mock_syms)
        single_hist = pd.DataFrame(
            {
                "Open": [100.0 + (i % 3) for i in range(n)],
                "High": [105.0 + (i % 3) for i in range(n)],
                "Low": [96.0 + (i % 3) for i in range(n)],
                "Close": [102.0 + (i % 4) for i in range(n)],
                "Volume": [1500.0] * n,
            },
            index=idx,
        )

        def _healthy_ticker(_sym):
            m = MagicMock()
            m.fast_info.last_price = 102.0
            m.info = {"beta": 1.1, "trailingPE": 22.0, "dividendYield": 0.015, "currency": "USD"}
            m.history.return_value = single_hist
            return m

        with patch.object(market_data_svc.yf, "download", return_value=mock_batch), \
             patch.object(market_data_svc.yf, "Ticker", side_effect=_healthy_ticker):
            at = AppTest.from_file("canli.py").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))

            # @st.fragment live refresh toggle OFF and ON
            at.sidebar.toggle(key="sb_auto_refresh").set_value(False).run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            at.sidebar.toggle(key="sb_auto_refresh").set_value(True).run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))

            # PORTFOLIO Quick Action jump -> MARKETS & TA -> Technical Analysis (MSFT)
            at.selectbox(key="port_quick_nav_sym").set_value("MSFT").run()
            next(b for b in at.button if b.label == "Open Technical Analysis").click().run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            self.assertEqual(at.button_group("primary_nav").value, "MARKETS & TA")
            self.assertEqual(at.button_group("sub_nav_markets_ctrl").value, "Technical Analysis")
            self.assertEqual(at.selectbox(key="ta_inst_DEMO").value, "MSFT")

            # Custom free-form symbol search in Technical Analysis (BTC-USD)
            at.text_input(key="ta_custom_sym_DEMO").input("BTC-USD").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            self.assertTrue(
                any("BTC-USD" in c.value for c in at.caption),
                msg=f"Captions={[c.value for c in at.caption]}",
            )

            # Watchlist Quick Action jump -> Trade Manager pre-filled for unheld symbol (AAPL)
            at.button_group("sub_nav_markets_ctrl").set_value("Watchlist").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            at.selectbox(key="wl_quick_nav_sym_DEMO").set_value("AAPL").run()
            next(b for b in at.button if b.label == "Simulate / Add Trade").click().run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            self.assertEqual(at.button_group("primary_nav").value, "TRADES & REPORTS")
            self.assertEqual(at.button_group("sub_nav_trades_ctrl").value, "Trade Manager")
            rev_now = int(at.session_state["store_rev"])
            self.assertEqual(at.selectbox(key=f"tm_add_sel_tkr_DEMO_{rev_now}").value, "+ ADD NEW ASSET")
            self.assertEqual(at.text_input(key=f"tm_new_sym_DEMO_{rev_now}").value, "AAPL")

            # Switch to SPLIT order & back to BUY with Cash Ledger auto-sync
            at.radio(key=f"tm_action_DEMO_{rev_now}").set_value("Stock Split / Bedelsiz (SPLIT)").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))

            before_cash_len = len(at.session_state["demo_store"]["cash_ledger"])
            at.radio(key=f"tm_action_DEMO_{rev_now}").set_value("Buy (BUY)").run()
            at.checkbox(key=f"tm_sync_cash_DEMO_{rev_now}").check().run()
            next(b for b in at.button if b.label == "+ Add Trade Directly to Portfolio").click().run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            after_cash = at.session_state["demo_store"]["cash_ledger"]
            self.assertEqual(len(after_cash), before_cash_len + 1)
            self.assertEqual(after_cash[-1]["Type"], "WITHDRAWAL")
            self.assertEqual(after_cash[-1]["Note"], "Auto: BUY AAPL")

            # TRY historical mode in PERFORMANCE renders cleanly
            at.sidebar.radio(key="sb_base_currency").set_value("TRY (₺)").run()
            at.button_group("primary_nav").set_value("PERFORMANCE").run()
            self.assertEqual(len(at.exception), 0, msg=str(at.exception))
            self.assertTrue(
                any("daily historical USD/TRY" in c.value for c in at.caption),
                msg=f"Captions={[c.value for c in at.caption]}",
            )


class Phase8CriticalAuditFixesTest(unittest.TestCase):
    def setUp(self):
        market_data_svc.clear_market_caches(scope="all")

    def test_bug1_try_historical_accounting_and_charts(self):
        demo = build_demo_portfolio_store()
        asels_raw = {"ASELS.IS": demo["transactions"]["ASELS.IS"]}
        try_proc = run_try_accounting_engine(asels_raw, method="WAC", fallback_fx=50.0)["ASELS.IS"]
        # True TRY cost: 4620 + 3510 = 8130.0 (NOT $188 * 50 = 9400)
        self.assertAlmostEqual(try_proc[-1]["Running_Cost"], 8130.0, places=2)
        self.assertAlmostEqual(try_proc[-1]["Running_Avg_Cost"], 8130.0 / 65.0, places=4)

        # Closed TRY asset with TRY_Amount + Fee_TRY keeps exact TRY realized profit independent of spot FX
        hsl_raw = {
            "HSL": [
                {"Date": "2025-04-18", "Action": "BUY", "Quantity": 73.0, "Gross_Amount": 466.33, "Fee": 0.0, "TRY_Amount": 18004.38},
                {"Date": "2025-09-17", "Action": "SELL", "Quantity": 73.0, "Gross_Proceeds": 543.45, "Fee": 11.59, "Fee_TRY": 478.55, "TRY_Amount": 21188.02},
            ]
        }
        hsl_try_a = run_try_accounting_engine(hsl_raw, method="WAC", fallback_fx=46.85)["HSL"]
        hsl_try_b = run_try_accounting_engine(hsl_raw, method="WAC", fallback_fx=60.00)["HSL"]
        self.assertAlmostEqual(hsl_try_a[-1]["Realized_Profit"], 2705.09, places=2)
        self.assertAlmostEqual(hsl_try_b[-1]["Realized_Profit"], 2705.09, places=2)

        # USD asset flat at $1,000 while USD/TRY climbs 35 -> 45 yields +10,000 TRY profit in TRY history
        idx = pd.date_range("2025-11-03", max(pd.Timestamp("2026-11-03"), pd.Timestamp.now().normalize()), freq="B")
        n = len(idx)
        usd_vals = [35.0 + (10.0 * i / max(n - 1, 1)) for i in range(n)]
        raw_usd = {
            "QQQ": [
                {"Date": "2025-11-03", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 1000.0, "Fee": 0.0},
            ]
        }
        proc_usd = run_accounting_engine(raw_usd, method="WAC")
        mock_batch = _mock_yf_multi_df(
            {
                "USDTRY=X": (idx, usd_vals),
                "QQQ": (idx, [100.0] * n),
            }
        )
        with patch.object(market_data_svc.yf, "download", return_value=mock_batch):
            df_h = market_data_svc.fetch_historical_chart_data(proc_usd)

        # USD mode untouched
        self.assertAlmostEqual(float(df_h["Active_Cost"].iloc[-1]), 1000.0, places=2)
        self.assertAlmostEqual(float(df_h["Total_Net_Profit"].iloc[-1]), 0.0, places=2)
        # TRY historical columns reflect true FX profit and match monthly heatmap sum
        self.assertAlmostEqual(float(df_h["Active_Cost_TRY"].iloc[-1]), 35000.0, places=2)
        self.assertAlmostEqual(float(df_h["Active_Value_TRY"].iloc[-1]), 45000.0, places=2)
        self.assertAlmostEqual(float(df_h["Total_Net_Profit_TRY"].iloc[-1]), 10000.0, places=2)
        monthly_cum = df_h["Total_Net_Profit_TRY"].resample("ME").last().dropna()
        monthly_delta = monthly_cum.diff()
        monthly_delta.iloc[0] = monthly_cum.iloc[0]
        self.assertAlmostEqual(float(monthly_delta.sum()), float(df_h["Total_Net_Profit_TRY"].iloc[-1]), places=2)

    def test_bug2_standardized_float_date_and_csv_parser(self):
        self.assertEqual(_parse_float_flexible("1.234,56"), 1234.56)
        self.assertEqual(_parse_float_flexible("1.234.567"), 1234567.0)
        self.assertEqual(_parse_float_flexible("1.234,56 TL"), 1234.56)
        self.assertEqual(_parse_float_flexible("1,234.56"), 1234.56)
        self.assertEqual(_parse_float_flexible("1,234"), 1234.0)
        self.assertEqual(_parse_float_flexible("0,125"), 0.125)
        self.assertEqual(_parse_float_flexible("2,5"), 2.5)
        self.assertIsNone(_parse_float_flexible("1.23,45"))
        self.assertIsNone(_parse_float_flexible("N/A"))
        self.assertIsNone(_parse_float_flexible(True))
        self.assertEqual(_parse_date_flexible("2026-11-10T14:30:00Z"), "2026-11-10")

        # Currency=TRY + FX_Rate conversion, duplicate Komisyon+Stopaj summing, dd/mm/yyyy order
        csv_tr = (
            "Tarih;Sembol;Islem;Adet;Para_Birimi;Kur;Tutar;Komisyon;Stopaj\n"
            "05/11/2026;ASELS.IS;ALIS;10;TRY;45,00;1.350,00;10,00;5,00\n"
            "15/11/2026;ASELS.IS;SATIS;5;TRY;45,00;720,00;2,00;0\n"
        )
        parsed_tr, warns_tr = parse_csv_transactions(csv_tr)
        self.assertEqual(warns_tr, [])
        self.assertEqual(parsed_tr["ASELS.IS"][0]["Date"], "2026-11-05")
        self.assertEqual(parsed_tr["ASELS.IS"][1]["Date"], "2026-11-15")
        self.assertAlmostEqual(parsed_tr["ASELS.IS"][0]["Gross_Amount"], 30.0, places=4)
        self.assertAlmostEqual(parsed_tr["ASELS.IS"][0]["TRY_Amount"], 1350.0, places=2)
        self.assertAlmostEqual(parsed_tr["ASELS.IS"][0]["Fee"], round(15.0 / 45.0, 4), places=4)
        self.assertAlmostEqual(parsed_tr["ASELS.IS"][0]["Fee_TRY"], 15.0, places=2)

        # Missing FX_Rate on TRY row, invalid fee string, and negative BUY inputs must warn & skip
        csv_bad = (
            "Date,Ticker,Action,Quantity,Currency,FX_Rate,Gross_Amount,Fee\n"
            "2026-11-10,ASELS.IS,BUY,10,TRY,,1350.00,1.50\n"
            "2026-11-10,ASELS.IS,BUY,10,,,1350.00 TL,0\n"
            "2026-11-10,AAPL,BUY,2,USD,,400.00,N/A\n"
            "2026-11-10,AAPL,BUY,-2,USD,,400.00,0\n"
            "2026-11-10,AAPL,BUY,2,USD,,-400.00,0\n"
            "2026-11-10,AAPL,BUY,2,USD,,400.00,-1.50\n"
        )
        parsed_bad, warns_bad = parse_csv_transactions(csv_bad)
        self.assertEqual(parsed_bad, {})
        self.assertEqual(len(warns_bad), 6)

        tpl_parsed, tpl_warns = parse_csv_transactions(build_sample_csv_template())
        self.assertEqual(tpl_warns, [])
        self.assertIn("ASELS.IS", tpl_parsed)
        self.assertAlmostEqual(tpl_parsed["ASELS.IS"][0]["Gross_Amount"], 30.0, places=4)

    def test_bug3_try_risk_free_rate_default_and_override(self):
        self.assertAlmostEqual(get_default_risk_free_rate("USD"), 0.04, places=4)
        self.assertAlmostEqual(get_default_risk_free_rate("TRY"), RISK_FREE_RATE_TRY, places=4)
        self.assertAlmostEqual(RISK_FREE_RATE_TRY, 0.36, places=4)

        idx = pd.date_range("2025-11-03", periods=253, freq="B")
        daily_rf_try = (1.36) ** (1.0 / 252.0) - 1.0
        # Flat USD value with USD/TRY rising exactly 36%/yr simulates a risk-free TRY asset
        fx_vals = [40.0 * ((1.0 + daily_rf_try) ** i) for i in range(len(idx))]
        df_h = pd.DataFrame(
            {
                "USDTRY": fx_vals,
                "Active_Cost": [100.0] * len(idx),
                "Active_Value": [100.0] * len(idx),
                "Total_Net_Profit": [0.0] * len(idx),
            },
            index=idx,
        )
        tx = {"TEST": [{"Date": "2025-11-03", "Action": "BUY", "Total_Cost": 100.0}]}
        res_usd = compute_twr_and_risk(df_h, tx, currency_mode="USD")
        res_try = compute_twr_and_risk(df_h, tx, currency_mode="TRY")
        res_custom = compute_twr_and_risk(df_h, tx, risk_free_rate=0.25, currency_mode="TRY")

        self.assertAlmostEqual(res_usd["metrics"]["risk_free_rate_pct"], 4.0, places=2)
        self.assertAlmostEqual(res_try["metrics"]["risk_free_rate_pct"], 36.0, places=2)
        self.assertAlmostEqual(res_custom["metrics"]["risk_free_rate_pct"], 25.0, places=2)
        self.assertLess(abs(res_try["metrics"]["sharpe_ratio"]), 0.05)

    def test_bug4_full_timeline_annualization_portfolio_and_benchmark(self):
        # 1-year timeline where portfolio is active ~42 trading days (+4.04%) and cash otherwise, while S&P rises +15%
        idx = pd.date_range("2025-11-03", "2026-11-03", freq="B")
        n = len(idx)
        active_cost = [0.0] * n
        active_val = [0.0] * n
        total_net = [0.0] * n
        txs = {"TEST": []}

        # First active window: days 0..20 (+2.0%)
        active_cost[0] = 100.0
        active_val[0] = 100.0
        txs["TEST"].append({"Date": idx[0].strftime("%Y-%m-%d"), "Action": "BUY", "Total_Cost": 100.0})
        for i in range(1, 21):
            active_cost[i] = 100.0
            active_val[i] = 100.0 + (2.0 * i / 20.0)
            total_net[i] = active_val[i] - 100.0
        # Exit on day 20 at $102, stay in cash until day n-22
        txs["TEST"].append({"Date": idx[20].strftime("%Y-%m-%d"), "Action": "SELL", "Net_Proceeds": 102.0})
        for i in range(21, n - 21):
            active_cost[i] = 0.0
            active_val[i] = 0.0
            total_net[i] = 2.0

        # Second active window: last 21 days (+2.0% -> total wealth 1.0404)
        re_idx = n - 21
        active_cost[re_idx] = 100.0
        active_val[re_idx] = 100.0
        total_net[re_idx] = 2.0
        txs["TEST"].append({"Date": idx[re_idx].strftime("%Y-%m-%d"), "Action": "BUY", "Total_Cost": 100.0})
        for i in range(re_idx + 1, n):
            frac = (i - re_idx) / max(n - 1 - re_idx, 1)
            active_cost[i] = 100.0
            active_val[i] = 100.0 + (2.0 * frac)
            total_net[i] = 2.0 + (2.0 * frac)

        bench_pct = [15.0 * i / max(n - 1, 1) for i in range(n)]
        df_h = pd.DataFrame(
            {
                "Active_Cost": active_cost,
                "Active_Value": active_val,
                "Total_Net_Profit": total_net,
                "Benchmark (%)": bench_pct,
            },
            index=idx,
        )
        res = compute_twr_and_risk(df_h, txs, risk_free_rate=0.04, currency_mode="USD")
        m = res["metrics"]
        self.assertAlmostEqual(m["twr_total_pct"], 4.04, places=1)
        # Full-year annualization (~1.00 yr): portfolio ~+4.04% and benchmark ~+15.00% (NOT +26.8% vs +131.3%!)
        self.assertAlmostEqual(m["twr_ann_pct"], 4.04, delta=0.25)
        self.assertAlmostEqual(m["benchmark_ann_pct"], 15.00, delta=0.25)
        self.assertGreater(m["alpha_ann_pct"], -20.0)

        # Short horizon (<30 days): no annualization and period-matched Rf in Alpha
        idx_s = pd.date_range("2026-11-02", periods=6, freq="B")
        df_s = pd.DataFrame(
            {
                "Active_Cost": [100.0] * 6,
                "Active_Value": [100.0, 101.0, 102.0, 103.0, 104.0, 105.0],
                "Total_Net_Profit": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0],
                "Benchmark (%)": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0],
            },
            index=idx_s,
        )
        tx_s = {"TEST": [{"Date": "2026-11-02", "Action": "BUY", "Total_Cost": 100.0}]}
        res_s = compute_twr_and_risk(df_s, tx_s, risk_free_rate=0.36, currency_mode="USD")
        ms = res_s["metrics"]
        self.assertAlmostEqual(ms["twr_ann_pct"], 5.0, places=4)
        self.assertAlmostEqual(ms["benchmark_ann_pct"], 5.0, places=4)
        self.assertAlmostEqual(ms["alpha_ann_pct"], 0.0, places=4)


class Phase9HighSeverityAuditFixesTest(unittest.TestCase):
    def test_high01_wac_sell_four_decimals_and_zero_reset(self):
        raw = {
            "DEC": [
                {"Date": "2026-01-02", "Action": "BUY", "Quantity": 3.0, "Gross_Amount": 10.0, "Fee": 0.0, "TRY_Amount": 100.0},
                {"Date": "2026-01-05", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 5.0, "Fee": 0.0, "TRY_Amount": -50.0},
                {"Date": "2026-01-10", "Action": "SELL", "Quantity": 2.0, "Gross_Proceeds": 10.0, "Fee": 0.0, "TRY_Amount": -100.0},
            ]
        }
        usd_rows = run_accounting_engine(raw, method="WAC")["DEC"]
        self.assertAlmostEqual(usd_rows[1]["Total_Cost"], -3.3333, places=4)
        self.assertAlmostEqual(usd_rows[1]["Running_Cost"], 6.6667, places=4)
        self.assertAlmostEqual(usd_rows[1]["Realized_Profit"], 1.6667, places=4)
        self.assertAlmostEqual(usd_rows[2]["Total_Cost"], -6.6667, places=4)
        self.assertAlmostEqual(usd_rows[2]["Running_Cost"], 0.0, places=6)
        self.assertAlmostEqual(usd_rows[2]["Realized_Profit"], 3.3333, places=4)

        try_rows = run_try_accounting_engine(
            {"DEC": usd_rows},
            method="WAC",
            fx_rates={"2026-01-02": 10.0, "2026-01-05": 10.0, "2026-01-10": 10.0},
        )["DEC"]
        self.assertAlmostEqual(try_rows[1]["Total_Cost"], -33.3333, places=4)
        self.assertAlmostEqual(try_rows[1]["Running_Cost"], 66.6667, places=4)
        self.assertAlmostEqual(try_rows[1]["Realized_Profit"], 16.6667, places=4)
        self.assertAlmostEqual(try_rows[2]["Total_Cost"], -66.6667, places=4)
        self.assertAlmostEqual(try_rows[2]["Running_Cost"], 0.0, places=6)
        self.assertAlmostEqual(try_rows[2]["Realized_Profit"], 33.3333, places=4)

    def test_high02_oversell_and_zero_balance_protection(self):
        self.assertEqual(sell_qty_tolerance(0.0), 0.0)
        self.assertEqual(sell_qty_tolerance(1e-10), 0.0)
        self.assertEqual(sell_qty_tolerance(1e-4), 1e-9)
        self.assertEqual(sell_qty_tolerance(100.0), 1e-6)

        err_zero = validate_transaction_entry(
            "OVS",
            {"Date": "2026-01-05", "Action": "SELL", "Quantity": 1e-7, "Gross_Proceeds": 1.0, "Fee": 0.0},
            available_qty=0.0,
        )
        self.assertTrue(len(err_zero) > 0)
        err_tiny = validate_transaction_entry(
            "OVS",
            {"Date": "2026-01-05", "Action": "SELL", "Quantity": 1e-4 + 1e-7, "Gross_Proceeds": 1.0, "Fee": 0.0},
            available_qty=1e-4,
        )
        self.assertTrue(len(err_tiny) > 0)

        bad_seq_errs = validate_ticker_ledger_sequence(
            "OVS",
            [{"Date": "2026-01-05", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 50.0, "Fee": 0.0}],
        )
        self.assertTrue(len(bad_seq_errs) > 0)

        # Case A: SELL on zero balance yields zero phantom profit in USD and TRY
        raw_zero = {
            "ZERO": [
                {"Date": "2026-01-05", "Action": "SELL", "Quantity": 5.0, "Gross_Proceeds": 50.0, "Fee": 0.0, "TRY_Amount": -2000.0}
            ]
        }
        usd_zero = run_accounting_engine(raw_zero, method="WAC")["ZERO"][0]
        self.assertTrue(usd_zero["Oversell_Warning"])
        self.assertAlmostEqual(usd_zero["Oversell_Qty"], 5.0, places=6)
        self.assertAlmostEqual(usd_zero["Realized_Profit"], 0.0, places=6)
        self.assertAlmostEqual(usd_zero["Total_Cost"], 0.0, places=6)
        self.assertTrue(bool(usd_zero["Validation_Error"]))

        try_zero = run_try_accounting_engine({"ZERO": [usd_zero]}, method="WAC", fx_rates={"2026-01-05": 40.0})["ZERO"][0]
        self.assertTrue(try_zero["Oversell_Warning"])
        self.assertAlmostEqual(try_zero["Realized_Profit"], 0.0, places=6)

        # Case B: Excess SELL prorates only held quantity (2/3 of 180 = 120; profit = 120 - 100 = 20 USD / 800 TRY)
        raw_excess = {
            "EXC": [
                {"Date": "2026-01-02", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 100.0, "Fee": 0.0, "TRY_Amount": 4000.0},
                {"Date": "2026-01-05", "Action": "SELL", "Quantity": 3.0, "Gross_Proceeds": 180.0, "Fee": 0.0, "TRY_Amount": -7200.0},
            ]
        }
        usd_exc = run_accounting_engine(raw_excess, method="WAC")["EXC"]
        self.assertTrue(usd_exc[1]["Oversell_Warning"])
        self.assertAlmostEqual(usd_exc[1]["Oversell_Qty"], 1.0, places=4)
        self.assertAlmostEqual(usd_exc[1]["Realized_Profit"], 20.0, places=4)

        try_exc = run_try_accounting_engine({"EXC": usd_exc}, method="WAC", fx_rates={"2026-01-02": 40.0, "2026-01-05": 40.0})["EXC"]
        self.assertTrue(try_exc[1]["Oversell_Warning"])
        self.assertAlmostEqual(try_exc[1]["Realized_Profit"], 800.0, places=4)

    def test_high03_drip_option1_cost_basis_identity_and_fee(self):
        raw = {
            "DRIP1": [
                {"Date": "2026-01-02", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 200.0, "Fee": 2.0, "TRY_Amount": 8000.0, "Fee_TRY": 80.0},
                {"Date": "2026-04-01", "Action": "DRIP", "Quantity": 0.5, "Dividend": 50.0, "Fee": 1.5, "Fee_TRY": 75.0, "Fee_Type": "Commission"},
                {"Date": "2026-05-01", "Action": "DRIP", "Quantity": 0.0, "Dividend": 0.0},
                {"Date": "2026-06-01", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 10.0, "Fee": 0.0},
                {"Date": "2026-09-01", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 130.0, "Fee": 0.0, "TRY_Amount": -6500.0},
            ]
        }
        wac_rows = run_accounting_engine(raw, method="WAC")["DRIP1"]
        fifo_rows = run_accounting_engine(raw, method="FIFO")["DRIP1"]

        # DRIP fee preserved; default fee remains 0.0 when omitted
        self.assertAlmostEqual(wac_rows[1]["Fee"], 1.5, places=4)
        self.assertAlmostEqual(wac_rows[1]["Fee_TRY"], 75.0, places=4)
        self.assertEqual(wac_rows[1]["Fee_Type"], "Commission")
        self.assertAlmostEqual(wac_rows[2]["Fee"], 0.0, places=4)

        # Net DRIP = 50 - 1.5 = 48.5 added to cost basis -> 202 + 48.5 = 250.5 for 2.5 shares ($100.20/sh)
        self.assertAlmostEqual(wac_rows[1]["Total_Cost"], 48.5, places=4)
        self.assertAlmostEqual(wac_rows[1]["Running_Cost"], 250.5, places=4)
        self.assertAlmostEqual(wac_rows[-1]["Realized_Profit"], 29.8, places=4)
        self.assertAlmostEqual(wac_rows[-1]["Running_Cost"], 150.3, places=4)
        # FIFO consumes 1.0 from first lot ($101/sh) -> 130 - 101 = 29.0, leaving 1.0 ($101) + 0.5 DRIP ($48.5) = $149.5
        self.assertAlmostEqual(fifo_rows[-1]["Realized_Profit"], 29.0, places=4)
        self.assertAlmostEqual(fifo_rows[-1]["Running_Cost"], 149.5, places=4)

        idx = pd.date_range("2026-01-02", "2026-12-01", freq="B")
        mock_batch = _mock_yf_multi_df(
            {
                "DRIP1": (idx, [110.0] * len(idx)),
                "USDTRY=X": (idx, [50.0] * len(idx)),
                "GC=F": (idx, [3110.35] * len(idx)),
                "^GSPC": (idx, [6000.0] * len(idx)),
                "XU100.IS": (idx, [10000.0] * len(idx)),
            }
        )
        with patch.object(market_data_svc.yf, "download", return_value=mock_batch), patch.object(
            market_data_svc.yf, "Ticker", side_effect=RuntimeError("offline test")
        ):
            results, errs, _fx, _pulse = market_data_svc.fetch_portfolio_data({"DRIP1": wac_rows}, cache_nonce=803)
            df_hist = market_data_svc.fetch_historical_chart_data({"DRIP1": wac_rows}, cache_nonce=803)
        self.assertEqual(errs, [])
        row = results[0]
        # Exact Option 1 identity: Unrealized (14.7) + Realized (29.8) + Net Dividends (58.5) == Total Net Return (103.0)
        self.assertAlmostEqual(row["Unrealized P/L"], 14.7, places=2)
        self.assertAlmostEqual(row["Realized P/L"], 29.8, places=2)
        self.assertAlmostEqual(row["Dividends"], 58.5, places=2)
        self.assertAlmostEqual(
            row["Unrealized P/L"] + row["Realized P/L"] + row["Dividends"],
            row["Total Net Return"],
            places=4,
        )
        # Historical chart dividends include DRIP net dividend (58.5 > 10.0)
        self.assertAlmostEqual(float(df_hist["Cum_Cash_Dividends"].iloc[-1]), 58.5, places=2)
        self.assertGreater(float(df_hist["Cum_Cash_Dividends_TRY"].iloc[-1]), 2500.0)

        # TRY engine adds net DRIP TRY into cost basis & preserves TRY DRIP fee
        try_rows = run_try_accounting_engine({"DRIP1": wac_rows}, method="WAC", fallback_fx=50.0)["DRIP1"]
        self.assertAlmostEqual(try_rows[1]["Fee"], 75.0, places=4)
        self.assertAlmostEqual(try_rows[1]["Fee_TRY"], 75.0, places=4)
        self.assertAlmostEqual(try_rows[1]["Total_Cost"], 2425.0, places=2)
        self.assertAlmostEqual(try_rows[1]["Running_Cost"], 8080.0 + 2425.0, places=2)
        self.assertAlmostEqual(try_rows[-1]["Running_Cost"], 6303.0, places=2)
        self.assertAlmostEqual(try_rows[-1]["Realized_Profit"], 2298.0, places=2)

        # Scorecard recognizes DRIP-only start date & computes true DRIP sale ROI
        drip_only = run_accounting_engine(
            {
                "DRIPSALE": [
                    {"Date": "2026-02-01", "Action": "DRIP", "Quantity": 1.0, "Dividend": 100.0, "Fee": 0.0},
                    {"Date": "2026-03-01", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 120.0, "Fee": 0.0},
                ]
            },
            method="WAC",
        )
        sc = compute_trade_scorecard(drip_only, {"DRIPSALE": "Drip Sale"}, currency="USD")
        self.assertEqual(sc["total_sells"], 1)
        self.assertAlmostEqual(sc["win_rate_pct"], 100.0, places=2)
        self.assertAlmostEqual(sc["gross_win_usd"], 20.0, places=4)

        # TWR treats DRIP as internal growth (+10%), not an external cash inflow
        idx_twr = pd.date_range("2026-01-02", periods=3, freq="B")
        df_twr = pd.DataFrame(
            {
                "Active_Cost": [100.0, 110.0, 110.0],
                "Active_Value": [100.0, 110.0, 110.0],
                "Total_Net_Profit": [0.0, 10.0, 10.0],
                "Benchmark (%)": [0.0, 0.0, 0.0],
            },
            index=idx_twr,
        )
        tx_twr = {
            "D": [
                {"Date": idx_twr[0].strftime("%Y-%m-%d"), "Action": "BUY", "Total_Cost": 100.0},
                {"Date": idx_twr[1].strftime("%Y-%m-%d"), "Action": "DRIP", "Total_Cost": 10.0, "Net_Dividend": 10.0},
            ]
        }
        twr_res = compute_twr_and_risk(df_twr, tx_twr, risk_free_rate=0.04, currency_mode="USD")
        self.assertAlmostEqual(twr_res["metrics"]["twr_total_pct"], 10.0, places=2)

    def test_high04_same_day_buy_sell_cap_base(self):
        idx = pd.date_range("2026-03-02", periods=3, freq="B")
        # Day 0 BUY $100; Day 1 gain +$50 & SELL $150 + BUY $100 same day (net_inflow = -$50; cap_base must be max(50, 100) = 100 -> +50% return, not +100%!)
        df_h = pd.DataFrame(
            {
                "Active_Cost": [100.0, 100.0, 100.0],
                "Active_Value": [100.0, 100.0, 100.0],
                "Total_Net_Profit": [0.0, 50.0, 50.0],
                "Benchmark (%)": [0.0, 0.0, 0.0],
            },
            index=idx,
        )
        txs = {
            "T": [
                {"Date": idx[0].strftime("%Y-%m-%d"), "Action": "BUY", "Total_Cost": 100.0},
                {"Date": idx[1].strftime("%Y-%m-%d"), "Action": "SELL", "Net_Proceeds": 150.0},
                {"Date": idx[1].strftime("%Y-%m-%d"), "Action": "BUY", "Total_Cost": 100.0},
            ]
        }
        res = compute_twr_and_risk(df_h, txs, risk_free_rate=0.04, currency_mode="USD")
        self.assertAlmostEqual(res["metrics"]["twr_total_pct"], 50.0, places=2)

    def test_high05_try_reentry_day_no_fx_distortion_and_wide_clip(self):
        idx = pd.date_range("2026-03-02", periods=5, freq="B")
        # Exit to cash on Day 1, wait on Day 2, FX jumps +20% on Day 3 re-entry while USD asset gain is 0%
        df_re = pd.DataFrame(
            {
                "Active_Cost": [100.0, 0.0, 0.0, 100.0, 100.0],
                "Active_Value": [100.0, 0.0, 0.0, 100.0, 100.0],
                "Total_Net_Profit": [0.0, 0.0, 0.0, 0.0, 0.0],
                "USDTRY": [40.0, 40.0, 40.0, 48.0, 48.0],
                "Benchmark (%)": [0.0] * 5,
            },
            index=idx,
        )
        tx_re = {
            "T": [
                {"Date": idx[0].strftime("%Y-%m-%d"), "Action": "BUY", "Total_Cost": 100.0, "Total_Cost_TRY": 4000.0},
                {"Date": idx[1].strftime("%Y-%m-%d"), "Action": "SELL", "Net_Proceeds": 100.0, "Net_Proceeds_TRY": 4000.0},
                {"Date": idx[3].strftime("%Y-%m-%d"), "Action": "BUY", "Total_Cost": 100.0, "Total_Cost_TRY": 4800.0},
            ]
        }
        res_re = compute_twr_and_risk(df_re, tx_re, risk_free_rate=0.38, currency_mode="TRY")
        self.assertAlmostEqual(res_re["metrics"]["twr_total_pct"], 0.0, places=2)

        # Wide return clip: genuine +80% single-day move is NOT clamped at +50% or +60%
        idx_jump = pd.date_range("2026-03-02", periods=2, freq="B")
        df_jump = pd.DataFrame(
            {
                "Active_Cost": [100.0, 100.0],
                "Active_Value": [100.0, 180.0],
                "Total_Net_Profit": [0.0, 80.0],
                "USDTRY": [40.0, 40.0],
                "Benchmark (%)": [0.0, 0.0],
            },
            index=idx_jump,
        )
        tx_jump = {"J": [{"Date": idx_jump[0].strftime("%Y-%m-%d"), "Action": "BUY", "Total_Cost": 100.0, "Total_Cost_TRY": 4000.0}]}
        res_usd_jump = compute_twr_and_risk(df_jump, tx_jump, risk_free_rate=0.04, currency_mode="USD")
        res_try_jump = compute_twr_and_risk(df_jump, tx_jump, risk_free_rate=0.38, currency_mode="TRY")
        self.assertAlmostEqual(res_usd_jump["metrics"]["twr_total_pct"], 80.0, places=2)
        self.assertAlmostEqual(res_try_jump["metrics"]["twr_total_pct"], 80.0, places=2)

    def test_high06_short_term_xirr_log_space(self):
        # +10% gain in 3 days implies annualized return >> 1000% (well beyond legacy 10.0 bound)
        tx_fast = {
            "FAST": [
                {"Date": "2026-01-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0, "Total_Cost": 100.0},
                {"Date": "2026-01-04", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 110.0, "Fee": 0.0, "Net_Proceeds": 110.0},
            ]
        }
        xirr_fast = compute_xirr(tx_fast, active_portfolio_value_usd=0.0, as_of_date=date(2026, 1, 5))
        self.assertIsNotNone(xirr_fast)
        self.assertGreater(xirr_fast, 1000.0)
        self.assertAlmostEqual((1.0 + xirr_fast / 100.0) ** (3.0 / 365.0) - 1.0, 0.10, places=4)

        # Severe short-term loss (-70% in 90 days -> annualized ~ -99.24% < -99.0% lower bound of legacy solver)
        tx_wipe = {
            "WIPE": [
                {"Date": "2026-01-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0, "Total_Cost": 100.0},
                {"Date": "2026-04-01", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 30.0, "Fee": 0.0, "Net_Proceeds": 30.0},
            ]
        }
        xirr_wipe = compute_xirr(tx_wipe, active_portfolio_value_usd=0.0, as_of_date=date(2026, 4, 2))
        self.assertIsNotNone(xirr_wipe)
        self.assertLess(xirr_wipe, -99.0)
        self.assertGreater(xirr_wipe, -100.0)
        self.assertAlmostEqual((1.0 + xirr_wipe / 100.0) ** (90.0 / 365.0), 0.30, places=3)

    def test_high07_rebalance_new_cash_post_cash_action(self):
        plan_cash = compute_rebalance_plan(
            {"US Equity": 500.0, "Commodities": 500.0},
            {"US Equity": 50.0, "Commodities": 50.0},
            new_cash_amount=1000.0,
        )
        for row in plan_cash["rows"]:
            self.assertEqual(row["Action"], "BUY")
            self.assertAlmostEqual(row["Trade Delta"], 500.0, places=4)

        plan_no_cash = compute_rebalance_plan(
            {"US Equity": 500.0, "Commodities": 500.0},
            {"US Equity": 50.0, "Commodities": 50.0},
            new_cash_amount=0.0,
        )
        for row in plan_no_cash["rows"]:
            self.assertEqual(row["Action"], "ON TARGET")

    def test_high08_exposure_breakdown_opposite_signed_cash(self):
        df_assets = pd.DataFrame([{"Ticker": "AAPL", "Current Value": 1000.0, "Status": "OPEN"}])
        meta = {"AAPL": {"asset_class": "US Equity", "native_currency": "USD"}}

        # Case 1: +20,000 TRY (+$400) vs -300 USD -> net cash +$100
        cs_pos = compute_cash_balances(
            [
                {"Date": "2026-01-02", "Type": "DEPOSIT", "Currency": "TRY", "Amount": 20000.0},
                {"Date": "2026-01-03", "Type": "WITHDRAWAL", "Currency": "USD", "Amount": 300.0},
            ],
            usd_try_rate=50.0,
        )
        exp_usd = compute_exposure_breakdown(df_assets, cs_pos, fx_multiplier=1.0, usd_try_rate=50.0, asset_metadata=meta)
        self.assertAlmostEqual(
            float(exp_usd["asset_class_df"]["Value"].sum()),
            float(exp_usd["currency_df"]["Value"].sum()),
            places=2,
        )
        self.assertAlmostEqual(float(exp_usd["currency_df"]["Value"].sum()), 1100.0, places=2)

        exp_try = compute_exposure_breakdown(
            pd.DataFrame([{"Ticker": "AAPL", "Current Value": 50000.0, "Status": "OPEN"}]),
            cs_pos,
            fx_multiplier=50.0,
            usd_try_rate=50.0,
            asset_metadata=meta,
        )
        self.assertAlmostEqual(
            float(exp_try["asset_class_df"]["Value"].sum()),
            float(exp_try["currency_df"]["Value"].sum()),
            places=2,
        )
        self.assertAlmostEqual(float(exp_try["currency_df"]["Value"].sum()), 55000.0, places=2)

        # Case 2: net negative cash (-500 USD, +5000 TRY = +100 USD -> net -$400 USD); no negative Cash slice & offset capped at -$100 USD so totals stay symmetrical
        cs_neg = {"usd_cash": -500.0, "try_cash": 5000.0, "total_cash_usd": -400.0}
        exp_neg = compute_exposure_breakdown(df_assets, cs_neg, fx_multiplier=1.0, usd_try_rate=50.0, asset_metadata=meta)
        self.assertAlmostEqual(
            float(exp_neg["asset_class_df"]["Value"].sum()),
            float(exp_neg["currency_df"]["Value"].sum()),
            places=2,
        )
        self.assertAlmostEqual(float(exp_neg["asset_class_df"]["Value"].sum()), 1000.0, places=2)
        cur_map = dict(zip(exp_neg["currency_df"]["Currency"], exp_neg["currency_df"]["Value"]))
        self.assertAlmostEqual(float(cur_map["TRY"]), 100.0, places=2)
        self.assertAlmostEqual(float(cur_map["USD"]), 900.0, places=2)

    def test_high09_daily_pnl_overnight_fx(self):
        # USD mode: TRY asset flat in TRY (100 -> 100), FX drops 50 -> 40 (+25% USD appreciation)
        raw_try = {
            "ASELS.IS": [
                {"Date": "2026-01-02", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 20.0, "Fee": 0.0, "TRY_Amount": 1000.0},
            ]
        }
        proc_try = run_accounting_engine(raw_try, method="WAC")
        idx = pd.date_range("2026-12-16", periods=2, freq="B")
        mock_batch = _mock_yf_multi_df(
            {
                "ASELS.IS": (idx, [100.0, 100.0]),
                "USDTRY=X": (idx, [50.0, 40.0]),
                "GC=F": (idx, [3110.35, 3110.35]),
                "^GSPC": (idx, [6000.0, 6000.0]),
                "XU100.IS": (idx, [10000.0, 10000.0]),
            }
        )
        with patch.object(market_data_svc.yf, "download", return_value=mock_batch), patch.object(
            market_data_svc.yf, "Ticker", side_effect=RuntimeError("offline test")
        ):
            results, errs, usd_try_rate, pulse = market_data_svc.fetch_portfolio_data(proc_try, cache_nonce=809)
        self.assertEqual(errs, [])
        self.assertAlmostEqual(usd_try_rate, 40.0, places=4)
        self.assertAlmostEqual(pulse["USDTRY"]["prev_close"], 50.0, places=4)
        row = results[0]
        # Yesterday USD = 100/50 = $2.00; today USD = 100/40 = $2.50 (+25%, Daily P/L = +$5.00 for 10 shares)
        self.assertAlmostEqual(row["Daily Change (%)"], 25.0, places=2)
        self.assertAlmostEqual(row["Daily P/L"], 5.0, places=2)

        # TRY mode: USD asset flat in USD ($100 -> $100), FX rises 40 -> 50 (+25% TRY value gain)
        import ast
        from core.accounting import clean_zero

        src = pathlib.Path("canli.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        fn_node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_build_display_df")
        ns = {"pd": pd, "EMPTY_PORTFOLIO_COLUMNS": [], "clean_zero": clean_zero}
        exec(compile(ast.Module(body=[fn_node], type_ignores=[]), "canli.py", "exec"), ns)
        build_display_df = ns["_build_display_df"]

        results_usd_flat = [
            {
                "Ticker": "AAPL",
                "Asset": "Apple Inc.",
                "Asset Class": "US Equity",
                "Status": "OPEN",
                "Weight (%)": 100.0,
                "Quantity": 10.0,
                "Avg. Cost": 90.0,
                "Current Price": 100.0,
                "_prev_price_usd": 100.0,
                "Total Cost": 900.0,
                "Current Value": 1000.0,
                "Unrealized P/L": 100.0,
                "Unrealized P/L (%)": 11.11,
                "Realized P/L": 0.0,
                "Dividends": 0.0,
                "Fees & Tax": 0.0,
                "Total Net Return": 100.0,
                "Total ROI (%)": 11.11,
                "Daily Change (%)": 0.0,
                "Daily P/L": 0.0,
                "52W Low": 80.0,
                "52W High": 110.0,
                "52W Pos (%)": 66.67,
                "Sparkline": [95.0, 100.0],
            }
        ]
        disp_try = build_display_df(results_usd_flat, fx_mult=50.0, portfolio_transactions_try=None, prev_fx_mult=40.0)
        self.assertNotIn("_prev_price_usd", disp_try.columns)
        # Yesterday TRY = 10 * 100 * 40 = 40,000; today TRY = 10 * 100 * 50 = 50,000 -> +10,000 TRY (+25%)
        self.assertAlmostEqual(float(disp_try.loc[0, "Daily Change (%)"]), 25.0, places=2)
        self.assertAlmostEqual(float(disp_try.loc[0, "Daily P/L"]), 10000.0, places=2)

    def test_high10_premarket_stale_bar_prev_close(self):
        self.assertEqual(
            get_exchange_today("AAPL", now_utc=datetime(2026, 12, 17, 13, 0, tzinfo=timezone.utc)),
            date(2026, 12, 17),
        )
        idx = pd.date_range("2026-12-15", "2026-12-16", freq="D")
        hist = pd.DataFrame({"Close": [100.0, 105.0]}, index=idx)
        # During US premarket on Dec 17, last completed daily bar is Dec 16 (105.0); live price 107.1 -> +2.0% (NOT 2-day +7.1%)
        snap = market_data_svc._snap_from_df(
            "AAPL",
            hist,
            fast_price=107.1,
            fetch_fast_info=False,
            exchange_today=date(2026, 12, 17),
        )
        self.assertAlmostEqual(snap["prev_close"], 105.0, places=4)
        self.assertAlmostEqual(snap["last_price"], 107.1, places=4)
        self.assertAlmostEqual(((snap["last_price"] - snap["prev_close"]) / snap["prev_close"]) * 100.0, 2.0, places=4)

        # Explicit numeric fast_prev_close overrides; MagicMock is safely ignored
        snap_override = market_data_svc._snap_from_df(
            "AAPL",
            hist,
            fast_price=106.0,
            fetch_fast_info=False,
            fast_prev_close=100.0,
            exchange_today=date(2026, 12, 17),
        )
        self.assertAlmostEqual(snap_override["prev_close"], 100.0, places=4)
        snap_mock = market_data_svc._snap_from_df(
            "AAPL",
            hist,
            fast_price=107.1,
            fetch_fast_info=False,
            fast_prev_close=MagicMock(),
            exchange_today=date(2026, 12, 17),
        )
        self.assertAlmostEqual(snap_mock["prev_close"], 105.0, places=4)

    def test_high11_bist_tefas_holiday_ffill_before_fx(self):
        raw = {
            "ASELS.IS": [
                {"Date": "2026-10-27", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 25.0, "Fee": 0.0, "TRY_Amount": 1000.0},
            ]
        }
        proc = run_accounting_engine(raw, method="WAC")
        full_idx = pd.to_datetime(["2026-10-27", "2026-10-28", "2026-10-29"])
        mock_batch = _mock_yf_multi_df(
            {
                "ASELS.IS": (full_idx, [100.0, 100.0, float("nan")]),  # Missing Oct 29 Republic Day BIST holiday
                "XU100.IS": (full_idx, [10000.0, 10000.0, float("nan")]),
                "USDTRY=X": (full_idx, [40.0, 40.0, 50.0]),
                "^GSPC": (full_idx, [6000.0, 6010.0, 6020.0]),
                "GC=F": (full_idx, [3000.0, 3000.0, 3000.0]),
            }
        )
        with patch.object(market_data_svc.yf, "download", return_value=mock_batch), patch.object(
            market_data_svc.yf, "Ticker", side_effect=RuntimeError("offline test")
        ):
            df_hist = market_data_svc.fetch_historical_chart_data(proc, cache_nonce=811)
        self.assertFalse(df_hist.empty)
        # On 2026-10-29 BIST holiday: ffill TRY price (100 TRY) first, then divide by Oct 29 FX (50.0) -> 10 * 100 / 50 = $20.0 (not stale $25.0!)
        oct29_val = float(df_hist.loc[pd.Timestamp("2026-10-29"), "Active_Value"])
        self.assertAlmostEqual(oct29_val, 20.0, places=4)

    def test_high12_tefas_date_and_istanbul_tz(self):
        dt_wcf = tefas_svc._parse_tefas_date("/Date(1767225600000)/")
        self.assertIsNotNone(dt_wcf)
        self.assertIsNone(dt_wcf.tzinfo)
        self.assertEqual(dt_wcf.date(), date(2026, 1, 1))

        dt_tr = tefas_svc._parse_tefas_date("15.05.2026")
        self.assertIsNotNone(dt_tr)
        self.assertEqual(dt_tr, pd.Timestamp("2026-05-15"))

        # 22:00 UTC on May 14 is 01:00 May 15 in Europe/Istanbul (+03:00), tz-naive
        dt_tz = tefas_svc._parse_tefas_date("2026-05-14T22:00:00Z")
        self.assertIsNotNone(dt_tz)
        self.assertIsNone(dt_tz.tzinfo)
        self.assertEqual(dt_tz.date(), date(2026, 5, 15))

        payload = {
            "resultList": [
                {"tarih": "15.05.2026", "fiyat": 2.5},
                {"tarih": "/Date(1778630400000)/", "fiyat": 2.4},  # 2026-05-13 UTC+3 Istanbul
            ]
        }
        mock_resp = MagicMock()
        mock_resp.headers = {"Content-Type": "application/json"}
        mock_resp.read.return_value = json.dumps(payload).encode("utf-8")
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = False
        tefas_svc.fetch_tefas_history.clear()
        with patch.object(tefas_svc.urllib.request, "urlopen", return_value=mock_resp):
            s = tefas_svc.fetch_tefas_history("ZJB", period_months="1", cache_nonce=999)
        self.assertEqual(len(s), 2)
        self.assertTrue(s.index.is_monotonic_increasing)
        self.assertIsNone(s.index.tz)
        self.assertAlmostEqual(float(s.iloc[-1]), 2.5, places=4)

    def test_high13_small_try_fees_and_none_fee_type(self):
        tx_map = {
            "CGCAM.IS": [
                {
                    "Date": "2026-06-15",
                    "Action": "BUY",
                    "Quantity": 10.0,
                    "Gross_Amount": 10.0,
                    "Fee": 0.0,
                    "Fee_TRY": 0.03,
                    "Fee_Type": None,
                    "Total_Cost": 10.0,
                }
            ]
        }
        rows_try = _extract_fee_rows(
            tx_map, fx_multiplier=50.0, privacy_mode=False, asset_names={}, curr_symbol="₺", usd_try_rate=50.0
        )
        self.assertEqual(len(rows_try), 1)
        self.assertEqual(rows_try[0]["Category"], "Commission / Tax")
        self.assertAlmostEqual(rows_try[0]["Amount_Exact"], 0.03, places=4)

        rows_usd = _extract_fee_rows(
            tx_map, fx_multiplier=1.0, privacy_mode=False, asset_names={}, curr_symbol="$", usd_try_rate=50.0
        )
        self.assertEqual(len(rows_usd), 1)
        self.assertAlmostEqual(rows_usd[0]["Amount_Exact"], 0.0006, places=6)

        recs_try = tax_tab_mod.build_fee_records(tx_map, None, True, 50.0, 50.0, {})
        recs_usd = tax_tab_mod.build_fee_records(tx_map, None, False, 1.0, 50.0, {})
        self.assertEqual(len(recs_try), 1)
        self.assertEqual(recs_try[0]["Category"], "Commission / Tax")
        self.assertAlmostEqual(recs_try[0]["Amount_Display"], 0.03, places=4)
        self.assertAlmostEqual(recs_usd[0]["Amount_USD"], 0.0006, places=6)

        pdf_bytes = generate_pdf_statement(
            df=pd.DataFrame(),
            portfolio_transactions=tx_map,
            cash_summary={"usd_cash": 0.0, "try_cash": 0.0, "total_cash_usd": 0.0},
            risk_metrics={},
            xirr_pct=None,
            scorecard={},
            curr_symbol="₺",
            fx_multiplier=50.0,
            cost_method="WAC",
            usd_try_rate=50.0,
            privacy_mode=False,
        )
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

    def test_high14_date_column_consistency_and_iso_timestamps(self):
        self.assertEqual(_parse_date_flexible("25/04/2026"), "2026-04-25")
        self.assertIsNone(_parse_date_flexible("25/04/2026", slash_dayfirst=False))
        self.assertEqual(_parse_date_flexible("2026-04-25T14:30:00Z"), "2026-04-25")
        self.assertIsNone(_parse_date_flexible("2026-04-25T99:00:00"))

        csv_dayfirst = "\n".join(
            [
                "Date,Ticker,Action,Quantity,Gross_Amount,Fee,TRY_Amount,Dividend,Fee_Type",
                "01/02/2026,AAPL,BUY,1,100,0,,,Commission",
                "25/02/2026,AAPL,BUY,1,110,0,,,Commission",
            ]
        )
        parsed, errs = parse_csv_transactions(csv_dayfirst)
        self.assertEqual(errs, [])
        self.assertEqual(parsed["AAPL"][0]["Date"], "2026-02-01")
        self.assertEqual(parsed["AAPL"][1]["Date"], "2026-02-25")

        csv_mixed = "\n".join(
            [
                "Date,Ticker,Action,Quantity,Gross_Amount,Fee,TRY_Amount,Dividend,Fee_Type",
                "25/02/2026,AAPL,BUY,1,100,0,,,Commission",
                "02/25/2026,AAPL,BUY,1,110,0,,,Commission",
            ]
        )
        _parsed_bad, errs_bad = parse_csv_transactions(csv_mixed)
        self.assertTrue(len(errs_bad) > 0)

    def test_high15_trade_cash_ledger_linking(self):
        tx = {"tx_id": "tx-100", "Date": "2026-05-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 2.0}
        linked = build_cash_entry_for_trade("AAPL", tx, input_currency="USD", gross_input=100.0, fee_input=2.0)
        self.assertIsNotNone(linked)
        self.assertEqual(linked["linked_tx_id"], "tx-100")
        self.assertAlmostEqual(linked["Amount"], 102.0, places=4)

        manual_cash = {"Date": "2026-05-01", "Type": "DEPOSIT", "Currency": "USD", "Amount": 500.0}
        ledger = [manual_cash, linked]

        updated_tx = dict(tx, Date="2026-05-03", Gross_Amount=120.0, Fee=1.0)
        ledger_after_edit = sync_linked_cash_on_trade_update(ledger, "AAPL", tx, updated_tx)
        self.assertEqual(len(ledger_after_edit), 2)
        self.assertAlmostEqual(ledger_after_edit[0]["Amount"], 500.0, places=4)
        self.assertEqual(ledger_after_edit[1]["Date"], "2026-05-03")
        self.assertAlmostEqual(ledger_after_edit[1]["Amount"], 121.0, places=4)

        ledger_after_delete = remove_linked_cash_for_trade(ledger_after_edit, updated_tx)
        self.assertEqual(len(ledger_after_delete), 1)
        self.assertEqual(ledger_after_delete[0]["Type"], "DEPOSIT")

    def test_high16_manual_price_and_asset_overrides_separation(self):
        store = normalize_store_data(
            {
                "transactions": {"AAPL": [{"Date": "2026-01-02", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0}]},
                "asset_overrides": {"AAPL": {"asset_class": "US Equity", "native_currency": "USD", "is_manual": False}},
            }
        )
        set_manual_price_override(store, "AAPL", 5000.0, price_currency="TRY", mark_manual=True, updated_at="2026-12-17")
        self.assertEqual(store["manual_prices"]["AAPL"]["currency"], "TRY")
        self.assertEqual(store["asset_overrides"]["AAPL"]["native_currency"], "USD")
        self.assertTrue(store["asset_overrides"]["AAPL"]["is_manual"])

        remove_manual_price_override(store, "AAPL")
        self.assertNotIn("AAPL", store["manual_prices"])
        self.assertFalse(store["asset_overrides"]["AAPL"].get("is_manual", False))
        self.assertEqual(store["asset_overrides"]["AAPL"]["native_currency"], "USD")

        # Auto-created override for ticker not previously in asset_overrides is cleanly removed
        set_manual_price_override(store, "MSFT", 400.0, price_currency="USD", mark_manual=True, updated_at="2026-12-17")
        self.assertTrue(store["asset_overrides"]["MSFT"]["_auto_from_manual_price"])
        remove_manual_price_override(store, "MSFT")
        self.assertNotIn("MSFT", store["manual_prices"])
        self.assertNotIn("MSFT", store["asset_overrides"])

    def test_high17_simulator_precision_and_zero_dividend(self):
        self.assertAlmostEqual(sim_tab_mod._convert_input_to_usd(0.03, 50.0, True), 0.0006, places=6)
        self.assertEqual(
            sim_tab_mod._resolve_edit_numeric_default({"Dividend": 0.0, "Gross_Amount": 100.0}, "Dividend", default=1.0),
            0.0,
        )
        self.assertEqual(
            sim_tab_mod._resolve_edit_numeric_default({"Dividend": None}, "Dividend", default=1.0),
            1.0,
        )

    def test_high18_json_backup_validation(self):
        valid_raw = {
            "transactions": {
                "AAPL": [{"Date": "2026-01-02", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0}]
            },
            "cash_ledger": [{"Date": "2026-01-01", "Type": "DEPOSIT", "Currency": "USD", "Amount": 500.0}],
        }
        validated, errs = validate_store_data(valid_raw)
        self.assertIsNotNone(validated)
        self.assertEqual(errs, [])

        bad_oversell = {
            "transactions": {
                "AAPL": [{"Date": "2026-01-05", "Action": "SELL", "Quantity": 2.0, "Gross_Proceeds": 200.0, "Fee": 0.0}]
            }
        }
        out_bad, errs_bad = validate_store_data(bad_oversell)
        self.assertIsNone(out_bad)
        self.assertTrue(len(errs_bad) > 0)

        bad_cash = {
            "transactions": valid_raw["transactions"],
            "cash_ledger": [{"Date": "2026-01-01", "Type": "DEPOSIT", "Currency": "USD", "Amount": -50.0}],
        }
        out_cash_bad, errs_cash_bad = validate_store_data(bad_cash)
        self.assertIsNone(out_cash_bad)
        self.assertTrue(len(errs_cash_bad) > 0)

        with self.assertRaises(ValueError):
            normalize_store_data(bad_oversell, strict=True)


class Phase10MediumSeverityAuditFixesTest(unittest.TestCase):
    def test_med01_mixed_seq_and_unsequenced_same_day_order(self):
        # Unsequenced BUY on same day must run BEFORE Seq=1 SELL so no phantom oversell occurs
        mixed = {
            "MIX": [
                {"Date": "2026-01-10", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 120.0, "Fee": 0.0, "Seq": 1},
                {"Date": "2026-01-10", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0},
            ]
        }
        proc = run_accounting_engine(mixed, method="WAC")["MIX"]
        self.assertEqual([r["Action"] for r in proc], ["BUY", "SELL"])
        self.assertFalse(proc[1].get("Oversell_Warning", False))
        self.assertAlmostEqual(proc[1]["Realized_Profit"], 20.0, places=4)

        # All-sequenced same-day orders still honor explicit Seq (SELL Seq=1 before BUY Seq=2)
        all_seq = {
            "SEQ": [
                {"Date": "2026-01-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 80.0, "Fee": 0.0, "Seq": 1},
                {"Date": "2026-01-10", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 100.0, "Fee": 0.0, "Seq": 1},
                {"Date": "2026-01-10", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 90.0, "Fee": 0.0, "Seq": 2},
            ]
        }
        proc_seq = run_accounting_engine(all_seq, method="FIFO")["SEQ"]
        self.assertEqual([r["Action"] for r in proc_seq], ["BUY", "SELL", "BUY"])
        self.assertAlmostEqual(proc_seq[1]["Realized_Profit"], 20.0, places=4)

    def test_med02_unsupported_actions_and_lifo_rejected(self):
        with self.assertRaises(ValueError):
            run_accounting_engine({"A": []}, method="LIFO")
        with self.assertRaises(ValueError):
            run_try_accounting_engine({"A": []}, method="LIFO")

        raw = {
            "UNK": [
                {"Date": "2026-01-02", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0},
                {"Date": "2026-01-03", "Action": "FEE", "Quantity": 0.0, "Fee": 5.0},
                {"Date": "2026-01-04", "Action": "BONUS", "Quantity": 1.0},
            ]
        }
        with self.assertLogs("core.accounting", level="WARNING"):
            rows = run_accounting_engine(raw, method="WAC")["UNK"]
        self.assertEqual(len(rows), 3)
        self.assertTrue(rows[1].get("Unsupported_Action"))
        self.assertIn("Unsupported action 'FEE'", rows[1]["Validation_Error"])
        self.assertTrue(rows[2].get("Unsupported_Action"))
        self.assertAlmostEqual(rows[-1]["Running_Qty"], 1.0, places=6)

    def test_med03_nan_inf_none_string_and_negative_fee_hardening(self):
        raw = {
            "HRD": [
                {
                    "Date": "2026-01-02",
                    "Action": "BUY",
                    "Quantity": 1.0,
                    "Gross_Amount": None,
                    "Total_Cost": 100.0,
                    "Fee": -5.0,
                    "TRY_Amount": "4500.5",
                },
                {
                    "Date": "2026-01-05",
                    "Action": "SELL",
                    "Quantity": 1.0,
                    "Gross_Proceeds": float("nan"),
                    "Fee": None,
                    "TRY_Amount": "4600.0",
                },
            ]
        }
        usd_rows = run_accounting_engine(raw, method="WAC")["HRD"]
        self.assertAlmostEqual(usd_rows[0]["Fee"], 0.0, places=6)
        self.assertAlmostEqual(usd_rows[0]["TRY_Amount"], 4500.5, places=4)
        self.assertAlmostEqual(usd_rows[1]["Fee"], 0.0, places=6)
        self.assertAlmostEqual(usd_rows[1]["TRY_Amount"], -4600.0, places=4)
        self.assertTrue(math.isfinite(usd_rows[1]["Realized_Profit"]))

        try_rows = run_try_accounting_engine(raw, method="WAC", fallback_fx=45.0)["HRD"]
        self.assertTrue(math.isfinite(try_rows[1]["Realized_Profit"]))

        # Rebalance cash engine skips NaN/Inf/bool entries and refuses NaN trade-cash entry
        cs = compute_cash_balances(
            [
                {"Date": "2026-01-01", "Type": "DEPOSIT", "Currency": "USD", "Amount": 100.0},
                {"Date": "2026-01-02", "Type": "DEPOSIT", "Currency": "USD", "Amount": float("nan")},
                {"Date": "2026-01-03", "Type": "DEPOSIT", "Currency": "TRY", "Amount": float("inf")},
                {"Date": "2026-01-04", "Type": "DEPOSIT", "Currency": "USD", "Amount": True},
            ],
            usd_try_rate=50.0,
        )
        self.assertAlmostEqual(cs["usd_cash"], 100.0, places=4)
        self.assertTrue(math.isfinite(cs["total_cash_usd"]))
        self.assertIsNone(
            build_cash_entry_for_trade("AAPL", {"Date": "2026-01-02", "Action": "BUY"}, "USD", float("nan"), 1.0)
        )

    def test_med04_cash_currency_isolation_precision_and_fee_gt_gross(self):
        cs = compute_cash_balances(
            [
                {"Date": "2026-01-01", "Type": "DEPOSIT", "Currency": "USD", "Amount": 100.0},
                {"Date": "2026-01-02", "Type": "DEPOSIT", "Currency": "EUR", "Amount": 500.0},
            ],
            usd_try_rate=50.0,
        )
        self.assertAlmostEqual(cs["usd_cash"], 100.0, places=4)
        self.assertAlmostEqual(cs["try_cash"], 0.0, places=4)
        self.assertAlmostEqual(cs["total_cash_usd"], 100.0, places=6)
        self.assertEqual(cs["unsupported_currencies"], ["EUR"])

        # Unsupported currency returns None
        self.assertIsNone(
            build_cash_entry_for_trade("AAPL", {"Date": "2026-01-02", "Action": "BUY"}, "EUR", 100.0, 0.0)
        )
        # 4-decimal precision preserved
        buy_e = build_cash_entry_for_trade("AAPL", {"Date": "2026-01-02", "Action": "BUY"}, "USD", 1.2345, 0.0012)
        self.assertAlmostEqual(buy_e["Amount"], 1.2357, places=4)
        # Fee > Gross SELL produces WITHDRAWAL net outflow instead of dropping entry
        sell_loss_fee = build_cash_entry_for_trade("AAPL", {"Date": "2026-01-03", "Action": "SELL"}, "USD", 1.0, 2.5)
        self.assertEqual(sell_loss_fee["Type"], "WITHDRAWAL")
        self.assertAlmostEqual(sell_loss_fee["Amount"], 1.5, places=4)
        # Fee > Gross DIVIDEND produces WITHDRAWAL net tax outflow
        div_loss_fee = build_cash_entry_for_trade("AAPL", {"Date": "2026-01-04", "Action": "DIVIDEND"}, "TRY", 0.5, 1.25)
        self.assertEqual(div_loss_fee["Type"], "WITHDRAWAL")
        self.assertAlmostEqual(div_loss_fee["Amount"], 0.75, places=4)

    def test_med05_micro_btc_holding_preserved(self):
        from core.accounting import QTY_ZERO_EPS, clean_zero

        self.assertEqual(QTY_ZERO_EPS, 1e-9)
        self.assertAlmostEqual(clean_zero(4e-7, eps=QTY_ZERO_EPS), 4e-7, places=10)
        raw = {
            "BTC-USD": [
                {"Date": "2026-01-02", "Action": "BUY", "Quantity": 5e-7, "Gross_Amount": 0.05, "Fee": 0.0},
                {"Date": "2026-01-05", "Action": "SELL", "Quantity": 1e-7, "Gross_Proceeds": 0.012, "Fee": 0.0},
            ]
        }
        fifo_rows = run_accounting_engine(raw, method="FIFO")["BTC-USD"]
        wac_rows = run_accounting_engine(raw, method="WAC")["BTC-USD"]
        self.assertAlmostEqual(fifo_rows[-1]["Running_Qty"], 4e-7, places=10)
        self.assertAlmostEqual(wac_rows[-1]["Running_Qty"], 4e-7, places=10)
        self.assertGreater(fifo_rows[-1]["Running_Cost"], 0.0)
        self.assertGreater(wac_rows[-1]["Running_Cost"], 0.0)

    def test_med06_rebalance_buy_only_drift_try_scale_negative_cash_and_zero_target(self):
        # buy_only honors drift_threshold_pct
        plan_bo = compute_rebalance_plan(
            {"US ETF": 495.0, "Cash": 505.0},
            {"US ETF": 50.0, "Cash": 50.0},
            new_cash_amount=10.0,
            buy_only=True,
            drift_threshold_pct=2.0,
        )
        self.assertTrue(all(r["Action"] == "ON TARGET" and r["Trade Delta"] == 0.0 for r in plan_bo["rows"]))

        # target_sum_pct == 0 must NOT recommend selling everything
        plan_zero = compute_rebalance_plan(
            {"US ETF": 800.0, "Cash": 200.0},
            {"US ETF": 0.0, "Cash": 0.0},
            new_cash_amount=0.0,
        )
        self.assertIn("warning", plan_zero)
        self.assertTrue(all(r["Action"] == "ON TARGET" and r["Trade Delta"] == 0.0 for r in plan_zero["rows"]))

        # Negative cash withdrawal in standard mode reduces target_total; in buy_only warns
        plan_wd = compute_rebalance_plan(
            {"US ETF": 600.0, "Cash": 400.0},
            {"US ETF": 50.0, "Cash": 50.0},
            new_cash_amount=-200.0,
            buy_only=False,
        )
        self.assertAlmostEqual(plan_wd["target_total"], 800.0, places=2)
        plan_wd_bo = compute_rebalance_plan(
            {"US ETF": 600.0, "Cash": 400.0},
            {"US ETF": 50.0, "Cash": 50.0},
            new_cash_amount=-200.0,
            buy_only=True,
        )
        self.assertIn("warning", plan_wd_bo)

        # Scaled min_trade_amount suppresses dust TRY trades (e.g. 5 TRY when min_trade_amount=50)
        plan_try = compute_rebalance_plan(
            {"US ETF": 4990.0, "Cash": 5010.0},
            {"US ETF": 50.0, "Cash": 50.0},
            drift_threshold_pct=0.05,
            min_trade_amount=50.0,
        )
        self.assertTrue(all(r["Action"] == "ON TARGET" for r in plan_try["rows"]))

    def test_med07_same_day_buy_sell_daily_pnl(self):
        today_us = get_exchange_today("AAPL").strftime("%Y-%m-%d")
        yesterday_us = "2026-01-02"
        raw = {
            # Bought today at $100, current $105, prev close was $90 -> true intraday P/L = +$5 (NOT +$15!)
            "NEWDAY": [
                {"Date": today_us, "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0},
            ],
            # Held 1 share (prev close $100), sold ALL today at $112 -> true intraday P/L = +$12 (NOT $0!)
            "SOLDALL": [
                {"Date": yesterday_us, "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 90.0, "Fee": 0.0},
                {"Date": today_us, "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 112.0, "Fee": 0.0},
            ],
        }
        proc = run_accounting_engine(raw, method="WAC")
        idx = pd.date_range("2026-12-22", periods=2, freq="B")
        mock_batch = _mock_yf_multi_df(
            {
                "NEWDAY": (idx, [90.0, 105.0]),
                "SOLDALL": (idx, [100.0, 110.0]),
                "USDTRY=X": (idx, [45.0, 45.0]),
                "GC=F": (idx, [3110.35, 3110.35]),
                "^GSPC": (idx, [6000.0, 6000.0]),
                "XU100.IS": (idx, [10000.0, 10000.0]),
            }
        )
        with patch.object(market_data_svc.yf, "download", return_value=mock_batch), patch.object(
            market_data_svc.yf, "Ticker", side_effect=RuntimeError("offline")
        ):
            results, errs, _fx, _pulse = market_data_svc.fetch_portfolio_data(proc, cache_nonce=1007)
        self.assertEqual(errs, [])
        by_tkr = {r["Ticker"]: r for r in results}
        self.assertAlmostEqual(by_tkr["NEWDAY"]["Daily P/L"], 5.0, places=2)
        self.assertAlmostEqual(by_tkr["SOLDALL"]["Daily P/L"], 12.0, places=2)
        self.assertAlmostEqual(by_tkr["NEWDAY"]["_daily_base_usd"], 100.0, places=2)
        self.assertAlmostEqual(by_tkr["SOLDALL"]["_daily_base_usd"], 100.0, places=2)

    def test_med08_three_letter_us_tickers_not_tefas(self):
        for sym in ("AMD", "ARM", "AES", "MAC"):
            self.assertFalse(tefas_svc.is_tefas_ticker(sym, meta=None), sym)
        self.assertTrue(tefas_svc.is_tefas_ticker("IOG", meta=None))
        self.assertTrue(tefas_svc.is_tefas_ticker("TLY", meta={"asset_class": "TEFAS Fund"}))
        self.assertTrue(tefas_svc.is_tefas_code_format("AMD"))

        # fetch_ta_history tries Yahoo FIRST for AMD instead of forcing TEFAS
        amd_idx = pd.date_range("2026-12-01", periods=5, freq="B")
        amd_df = pd.DataFrame(
            {"Open": [150.0] * 5, "High": [155.0] * 5, "Low": [149.0] * 5, "Close": [154.0] * 5, "Volume": [1e6] * 5},
            index=amd_idx,
        )
        fake_tkr = MagicMock()
        fake_tkr.history.return_value = amd_df
        with patch.object(market_data_svc.yf, "Ticker", return_value=fake_tkr), patch.object(
            market_data_svc, "fetch_tefas_history"
        ) as spy_tefas:
            hist = market_data_svc.fetch_ta_history("AMD", "1mo", cache_nonce=1008, is_tefas=False)
        self.assertEqual(len(hist), 5)
        spy_tefas.assert_not_called()

    def test_med09_tefas_num_thousands_units_cache_guard_and_tz_tr(self):
        self.assertAlmostEqual(tefas_svc._parse_tefas_num("1.234"), 1234.0, places=4)
        self.assertAlmostEqual(tefas_svc._parse_tefas_num("1.234.567"), 1234567.0, places=4)
        self.assertAlmostEqual(tefas_svc._parse_tefas_num("₺12,34"), 12.34, places=4)
        self.assertAlmostEqual(tefas_svc._parse_tefas_num("TRY 1.234,56"), 1234.56, places=4)
        self.assertAlmostEqual(tefas_svc._parse_tefas_num("0.123"), 0.123, places=6)

        # Zero/None response must NOT overwrite valid cached fund info
        tefas_svc.fetch_tefas_fund_info.clear()
        with patch.object(
            tefas_svc,
            "_post_tefas_json",
            return_value=[{"fonKodu": "ZCT", "fonUnvan": "Test Fund", "sonFiyat": "2,50"}],
        ):
            good = tefas_svc.fetch_tefas_fund_info("ZCT", cache_nonce=1009)
        self.assertAlmostEqual(good["last_price"], 2.5, places=4)

        with patch.object(
            tefas_svc,
            "_post_tefas_json",
            return_value=[{"fonKodu": "ZCT", "fonUnvan": "Test Fund", "sonFiyat": 0}],
        ):
            fallback = tefas_svc.fetch_tefas_fund_info("ZCT", cache_nonce=1010)
        self.assertAlmostEqual(fallback["last_price"], 2.5, places=4)

        # select_tefas_period_months runs cleanly using TZ_TR
        p_enum = tefas_svc.select_tefas_period_months("2026-12-20")
        self.assertIn(p_enum, ("1", "3", "6", "12", "36", "60"))

    def test_med10_non_yahoo_history_split_fee_gt_gross_and_step_carry(self):
        raw = {
            "PRIV": [
                {"Date": "2026-01-05", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0},
                {"Date": "2026-01-12", "Action": "SPLIT", "Ratio": 2.0},
                {"Date": "2026-01-19", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 50.0, "Fee": 60.0},
            ]
        }
        proc = run_accounting_engine(raw, method="WAC")
        overrides = {"PRIV": {"name": "Private Asset", "asset_class": "Other", "native_currency": "USD", "is_manual": True}}
        idx = pd.date_range("2026-01-05", "2026-01-23", freq="B")
        mock_batch = _mock_yf_multi_df({"USDTRY=X": (idx, [45.0] * len(idx))})
        with patch.object(market_data_svc.yf, "download", return_value=mock_batch), patch.object(
            market_data_svc.yf, "Ticker", side_effect=RuntimeError("offline")
        ):
            df_h = market_data_svc.fetch_historical_chart_data(
                proc, asset_overrides=overrides, cache_nonce=1010
            )
        # Split date keeps $100 value (NOT $200 artificial 2x jump!)
        self.assertAlmostEqual(float(df_h.loc[pd.Timestamp("2026-01-12"), "Active_Value"]), 100.0, places=2)
        # Fee > Gross SELL never creates negative Active_Value
        self.assertGreaterEqual(float(df_h["Active_Value"].min()), 0.0)
        # Step carry keeps $100 flat between Jan 5 and Jan 11 (no linear interpolation slump)
        self.assertAlmostEqual(float(df_h.loc[pd.Timestamp("2026-01-08"), "Active_Value"]), 100.0, places=2)

    def test_med11_ipo_pre_listing_no_bfill_and_weekend_tx_kept(self):
        # IPO bought at 20 TRY on Dec 12, market starts trading Dec 19 at 50 TRY -> Dec 12-18 must stay at 20 TRY cost, NOT 50 TRY bfill!
        # Also test Saturday tx date 2026-12-12 (Wait: Dec 12 2026 is Saturday!)
        raw = {
            "NEWIPO.IS": [
                {"Date": "2026-12-12", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 5.0, "Fee": 0.0, "TRY_Amount": 200.0},
            ]
        }
        proc = run_accounting_engine(raw, method="WAC")
        mkt_idx = pd.to_datetime(["2026-12-18", "2026-12-21"])
        fx_idx = pd.date_range("2026-12-11", "2026-12-22", freq="B")
        mock_batch = _mock_yf_multi_df(
            {
                "NEWIPO.IS": (mkt_idx, [50.0, 52.0]),
                "USDTRY=X": (fx_idx, [40.0] * len(fx_idx)),
            }
        )
        with patch.object(market_data_svc.yf, "download", return_value=mock_batch), patch.object(
            market_data_svc.yf, "Ticker", side_effect=RuntimeError("offline")
        ):
            df_h = market_data_svc.fetch_historical_chart_data(proc, cache_nonce=1011)
        # Weekend tx date 2026-12-12 (Saturday) is preserved in index
        self.assertIn(pd.Timestamp("2026-12-12"), df_h.index)
        # Before first market quote (Dec 12..Dec 17), value stays at $5.00 cost (NOT $12.50 backfilled Dec 18 price!)
        self.assertAlmostEqual(float(df_h.loc[pd.Timestamp("2026-12-12"), "Active_Value"]), 5.0, places=2)
        self.assertAlmostEqual(float(df_h.loc[pd.Timestamp("2026-12-16"), "Active_Value"]), 5.0, places=2)
        # On Dec 18 (first listing day), switches to real market value: 10 * 50 / 40 = $12.50
        self.assertAlmostEqual(float(df_h.loc[pd.Timestamp("2026-12-18"), "Active_Value"]), 12.5, places=2)

    def test_med12_manual_price_overrides_yahoo_and_tefas_fallback_warns(self):
        raw = {
            "AAPL": [{"Date": "2026-12-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0}],
            "ZZZ": [{"Date": "2026-12-01", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 40.0, "Fee": 0.0}],
        }
        proc = run_accounting_engine(raw, method="WAC")
        overrides = {
            "ZZZ": {"name": "ZZZ • Missing TEFAS", "asset_class": "TEFAS Fund", "native_currency": "TRY", "is_manual": True}
        }
        manual_prices = {"AAPL": {"price": 250.0, "currency": "USD", "updated_at": "2026-12-20"}}
        idx = pd.date_range("2026-12-18", periods=2, freq="B")
        mock_batch = _mock_yf_multi_df(
            {
                "AAPL": (idx, [200.0, 200.0]),
                "USDTRY=X": (idx, [45.0, 45.0]),
                "GC=F": (idx, [3110.35, 3110.35]),
                "^GSPC": (idx, [6000.0, 6000.0]),
                "XU100.IS": (idx, [10000.0, 10000.0]),
            }
        )
        with patch.object(market_data_svc.yf, "download", return_value=mock_batch), patch.object(
            market_data_svc, "fetch_tefas_snapshot", return_value=None
        ):
            results, errs, _fx, _pulse = market_data_svc.fetch_portfolio_data(
                proc, manual_prices=manual_prices, asset_overrides=overrides, cache_nonce=1012
            )
        by_tkr = {r["Ticker"]: r for r in results}
        # Manual override takes precedence over Yahoo quote even when is_manual=False
        self.assertAlmostEqual(by_tkr["AAPL"]["Current Price"], 250.0, places=2)
        # Unavailable TEFAS fund emits warning with $ symbol
        self.assertTrue(any("ZZZ" in e and "$20.00" in e for e in errs))

    def test_med13_xirr_asof_fx_and_total_loss(self):
        # Weekend transaction (Saturday 2026-01-03) must use Friday FX (40.0), NOT Monday FX (60.0)
        fx_idx = pd.to_datetime(["2026-01-02", "2026-01-05", "2026-02-02", "2026-06-01"])
        fx_s = pd.Series([40.0, 60.0, 50.0, 99.0], index=fx_idx)
        txs = {
            "X": [
                {"Date": "2026-01-03", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0, "Total_Cost": 100.0},
            ]
        }
        # As of 2026-02-02: outflow = 100 * 40 = 4000 TRY, terminal = 80 * 50 = 4000 TRY -> XIRR = 0% (NOT using 60 or 99 FX!)
        x_try = compute_xirr(txs, active_portfolio_value_usd=80.0, as_of_date=date(2026, 2, 2), fx_series=fx_s)
        self.assertIsNotNone(x_try)
        self.assertAlmostEqual(x_try, 0.0, places=2)

        # Total loss ($0 remaining) returns -100.0%
        x_zero = compute_xirr(txs, active_portfolio_value_usd=0.0, as_of_date=date(2026, 6, 1))
        self.assertEqual(x_zero, -100.0)

    def test_med14_twr_micro_holding_and_usd_nema_excluded(self):
        idx = pd.date_range("2026-03-02", periods=3, freq="B")
        # Micro holding $0.50 -> $0.60 (+20%), plus USD_NEMA +$100 interest that must NOT distort equity TWR
        df_h = pd.DataFrame(
            {
                "Active_Cost": [0.50, 0.50, 0.50],
                "Active_Value": [0.50, 0.55, 0.60],
                "Total_Net_Profit": [0.0, 100.05, 100.10],
                "Benchmark (%)": [0.0, 0.0, 0.0],
            },
            index=idx,
        )
        txs = {
            "MICRO": [{"Date": idx[0].strftime("%Y-%m-%d"), "Action": "BUY", "Total_Cost": 0.50}],
            "USD_NEMA": [{"Date": idx[1].strftime("%Y-%m-%d"), "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 100.0}],
        }
        res = compute_twr_and_risk(df_h, txs, risk_free_rate=0.04, currency_mode="USD")
        self.assertAlmostEqual(res["metrics"]["twr_total_pct"], 20.0, places=2)

    def test_med15_excel_sub_dollar_unit_price_precision(self):
        df_mock = pd.DataFrame(
            [
                {
                    "Ticker": "HMG",
                    "Asset": "HMG Fund",
                    "Asset Class": "TEFAS Fund",
                    "Status": "OPEN",
                    "Weight (%)": 100.0,
                    "Quantity": 10000.0,
                    "Avg. Cost": 0.00127,
                    "Current Price": 0.00135,
                    "Daily Change (%)": 0.5,
                    "Total Cost": 12.70,
                    "Current Value": 13.50,
                    "Unrealized P/L": 0.80,
                    "Unrealized P/L (%)": 6.30,
                    "Realized P/L": 0.0,
                    "Dividends": 0.0,
                    "Fees & Tax": 0.0,
                    "Total Net Return": 0.80,
                    "Total ROI (%)": 6.30,
                }
            ]
        )
        xlsx_bytes = generate_excel_report(
            df_mock, {}, [], compute_cash_balances([], 46.85), {}, 0.0, {}, "$", 1.0, "WAC", 46.85, False
        )
        wb = load_workbook(io.BytesIO(xlsx_bytes))
        row2 = [c.value for c in wb["Holdings"][2]]
        self.assertAlmostEqual(float(row2[6]), 0.00127, places=5)
        self.assertAlmostEqual(float(row2[7]), 0.00135, places=5)

    def test_med16_wilder_rsi_initial_sma(self):
        # Classic 15-bar sequence: 14 changes -> 10 up (+1.0), 4 down (-0.441176...) giving exact RSI = 85.00 on bar 14
        # Simpler exact check: 14 changes of 11 gains of +1.0 and 3 losses of -1.0 -> avg_gain=11/14, avg_loss=3/14 -> RS=11/3 -> RSI = 100 - 100/(1+11/3) = 78.5714...
        # And 17 gains of +1.0, 3 losses of -1.0 in 20 bars, or 14 changes with 85/15 ratio:
        gains = [8.5] * 10 + [0.0] * 4
        losses = [0.0] * 10 + [3.75] * 4
        prices = [100.0]
        for g, l in zip(gains, losses):
            prices.append(prices[-1] + g - l)
        # Verify bar 14 SMA: sum(gains)=85.0, sum(losses)=15.0 -> avg_gain=85/14, avg_loss=15/14 -> RSI == 85.00 EXACT
        rsi_s = compute_rsi(pd.Series(prices), period=14).dropna()
        self.assertEqual(len(rsi_s), 1)
        self.assertAlmostEqual(float(rsi_s.iloc[0]), 85.0, places=4)

    def test_med17_try_cash_exact_no_rounding_drift(self):
        cs = compute_cash_balances(
            [{"Date": "2026-01-01", "Type": "DEPOSIT", "Currency": "TRY", "Amount": 10000.0}],
            usd_try_rate=46.85,
        )
        self.assertAlmostEqual(cs["total_cash_try"], 10000.0, places=2)
        self.assertAlmostEqual(cs["total_cash_try"], 10000.00, places=4)

    def test_med18_simulator_existing_asset_and_edit_try_sync(self):
        df_ex = pd.DataFrame(
            [
                {
                    "Ticker": "AAPL",
                    "Quantity": 5.0,
                    "Total Cost": 500.0,
                    "Avg. Cost": 100.0,
                    "Current Price": 120.0,
                }
            ]
        )
        qty, cost, avg, px, exists = sim_tab_mod._resolve_existing_position_state("AAPL", df_ex, {}, 1.0)
        self.assertTrue(exists)
        self.assertAlmostEqual(qty, 5.0, places=4)
        self.assertAlmostEqual(cost, 500.0, places=4)
        self.assertAlmostEqual(avg, 100.0, places=4)
        self.assertAlmostEqual(px, 120.0, places=4)

        self.assertAlmostEqual(sim_tab_mod._resolve_edit_usd_from_try(4500.0, 45.0, 90.0, True), 100.0, places=4)
        self.assertAlmostEqual(sim_tab_mod._resolve_edit_usd_from_try(4500.0, 45.0, 90.0, False), 90.0, places=4)

    def test_med19_validation_bool_unpadded_date_and_fingerprint(self):
        # Unpadded date rejected
        errs_d = validate_transaction_entry(
            "AAPL", {"Date": "2026-1-5", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0}
        )
        self.assertTrue(len(errs_d) > 0)
        # Bool rejected on Quantity, Fee, Gross_Amount, Amount
        errs_b = validate_transaction_entry(
            "AAPL", {"Date": "2026-01-05", "Action": "BUY", "Quantity": True, "Gross_Amount": False, "Fee": True}
        )
        self.assertGreaterEqual(len(errs_b), 3)
        errs_cb = validate_cash_entry({"Date": "2026-01-05", "Type": "DEPOSIT", "Currency": "USD", "Amount": True})
        self.assertTrue(len(errs_cb) > 0)

        # Distinct micro USD_NEMA dividends on same day must NOT collide
        d1 = {"Date": "2026-08-01", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 0.002, "Fee": 0.0}
        d2 = {"Date": "2026-08-01", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 0.004, "Fee": 0.0}
        self.assertEqual(find_duplicate_transactions({"USD_NEMA": [d1]}, {"USD_NEMA": [d2]}), [])

        # Legacy Total_Cost BUY matches Gross_Amount + Fee BUY
        b_legacy = {"Date": "2026-01-05", "Action": "BUY", "Quantity": 1.0, "Total_Cost": 101.5, "Fee": 1.5}
        b_modern = {"Date": "2026-01-05", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 1.5}
        self.assertEqual(len(find_duplicate_transactions({"AAPL": [b_legacy]}, {"AAPL": [b_modern]})), 1)

        # compute_available_qty handles unpadded date comparison accurately
        avail = compute_available_qty(
            [{"Date": "2026-1-5", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 100.0, "Fee": 0.0}],
            as_of_date="2026-01-10",
        )
        self.assertAlmostEqual(avail, 2.0, places=4)

    def test_med20_watchlist_tefas_fetch(self):
        t_idx = pd.date_range("2026-10-01", periods=25, freq="B")
        tefas_s = pd.Series([1.0 + i * 0.01 for i in range(25)], index=t_idx)
        with patch.object(market_data_svc, "fetch_tefas_history", return_value=tefas_s), patch.object(
            market_data_svc.yf, "download"
        ) as spy_yf:
            wl = market_data_svc.fetch_watchlist_data(("TLY",), cache_nonce=1020, tefas_symbols=("TLY",))
        spy_yf.assert_not_called()
        self.assertIn("TLY", wl)
        self.assertEqual(wl["TLY"]["currency"], "₺")
        self.assertAlmostEqual(wl["TLY"]["price"], 1.24, places=4)

    def test_med21_vault_usd_nema_and_altin_gross_consistency(self):
        vault_p = pathlib.Path("/home/antigravity/realaydnenes34-prog/liveportfolio-vault/data/portfolio_data.json")
        if not vault_p.exists():
            self.skipTest("Vault file not present")
        raw = json.loads(vault_p.read_text(encoding="utf-8"))
        validated, errs = validate_store_data(raw)
        self.assertIsNotNone(validated)
        self.assertEqual(errs, [])

        wac_u = run_accounting_engine(validated["transactions"], method="WAC")
        wac_t = run_try_accounting_engine(wac_u, method="WAC", fallback_fx=46.85)
        nema_u = next(r for r in wac_u["USD_NEMA"] if r["Date"] == "2026-08-27")
        nema_t = next(r for r in wac_t["USD_NEMA"] if r["Date"] == "2026-08-27")
        # Gross 0.03 - 0.005 = 0.025 net USD; Gross 1.36 - 0.24 = 1.12 net TRY (no double taxation!)
        self.assertAlmostEqual(nema_u["Dividend"], 0.025, places=4)
        self.assertAlmostEqual(nema_t["Dividend"], 1.12, places=4)

        altin_t = next(r for r in wac_t["ALTIN.IS"] if r["Date"] == "2025-09-18")
        # Gross 1448.25 - 18.25 = 1430.00 net TRY proceeds (no double fee deduction!)
        self.assertAlmostEqual(altin_t["Net_Proceeds"], 1430.0, places=2)


class Phase11LowSeverityAuditFixesTest(unittest.TestCase):
    def test_low01_compute_available_qty_datetime_and_future_short_protection(self):
        # Unpadded, slash, and ISO timestamp dates compare chronologically as datetime objects
        txs_fmt = [
            {"Date": "2026-1-5", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 100.0, "Fee": 0.0},
            {"Date": "2026/01/12", "Action": "SELL", "Quantity": 3.0, "Gross_Proceeds": 36.0, "Fee": 0.0},
            {"Date": "2026-01-20T15:30:00Z", "Action": "SELL", "Quantity": 5.0, "Gross_Proceeds": 60.0, "Fee": 0.0},
        ]
        # As of Jan 10: holding is 10, but future SELLs (3 on Jan 12 + 5 on Jan 20) leave only 2 headroom
        self.assertAlmostEqual(
            compute_available_qty(txs_fmt, as_of_date="2026-01-10"), 2.0, places=6
        )
        # Raw snapshot ignoring future commitments returns 10
        self.assertAlmostEqual(
            compute_available_qty(txs_fmt, as_of_date="2026-01-10", include_future_commitments=False),
            10.0,
            places=6,
        )
        # Future SPLIT + SELL headroom scales back to pre-split share units
        txs_split = [
            {"Date": "2026-01-01", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 1000.0, "Fee": 0.0},
            {"Date": "2026-01-15", "Action": "SPLIT", "Ratio": 2.0},
            {"Date": "2026-01-20", "Action": "SELL", "Quantity": 16.0, "Gross_Proceeds": 960.0, "Fee": 0.0},
        ]
        self.assertAlmostEqual(
            compute_available_qty(txs_split, as_of_date="2026-01-10"), 2.0, places=6
        )
        # As of invalid date returns 0.0 safely
        self.assertEqual(compute_available_qty(txs_split, as_of_date="not-a-date"), 0.0)

    def test_low02_metadata_coverage_and_exposure_none_class_guard(self):
        from config.settings import ASSET_METADATA, US_STOCK_TICKERS

        self.assertGreater(len(US_STOCK_TICKERS), 20)
        for sym in ("SPY", "VOO", "AAPL", "AMZN", "AMD", "NVDA"):
            self.assertIn(sym, US_STOCK_TICKERS)
        for sym in ("SPY", "VOO", "AAPL"):
            self.assertIn(sym, ASSET_METADATA)
            self.assertEqual(ASSET_METADATA[sym]["native_currency"], "USD")
        self.assertEqual(ASSET_METADATA["USD_NEMA"]["native_currency"], "MULTI")
        self.assertIn("TRY", ASSET_METADATA["USD_NEMA"]["supported_currencies"])
        self.assertIn("USD", ASSET_METADATA["USD_NEMA"]["supported_currencies"])

        # None / NaN / empty Asset Class never produces "None" or "nan" bucket
        df_bad = pd.DataFrame(
            [
                {"Ticker": "AAPL", "Asset Class": None, "Current Value": 100.0},
                {"Ticker": "MYSTERY", "Asset Class": float("nan"), "Current Value": 50.0},
                {"Ticker": "NONE_STR", "Asset Class": "  ", "Current Value": 25.0},
            ]
        )
        exp = compute_exposure_breakdown(
            df_bad,
            {"usd_cash": 0.0, "try_cash": 0.0},
            fx_multiplier=1.0,
            usd_try_rate=50.0,
            asset_metadata={"AAPL": {"asset_class": "US Equity", "native_currency": "USD"}},
        )
        classes = set(exp["asset_class_df"]["Asset Class"].tolist())
        self.assertNotIn("None", classes)
        self.assertNotIn("nan", classes)
        self.assertIn("US Equity", classes)
        self.assertIn("Other", classes)

    def test_low03_weekend_cme_fx_inactive_and_fragment_sync_helper(self):
        # Saturday 15:00 UTC: CME / FX closed, crypto 24/7 active
        dt_sat = datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc)
        st_sat = get_market_statuses(dt_sat)
        self.assertEqual(st_sat["CME"]["state"], "closed")
        self.assertFalse(is_market_active_for_ticker("GC=F", st_sat))
        self.assertFalse(is_market_active_for_ticker("USDTRY=X", st_sat))
        self.assertTrue(is_market_active_for_ticker("BTC-USD", st_sat))

        # Friday 17:30 ET (22:30 UTC in EST) and Sunday 17:00 ET (22:00 UTC in EST) -> closed
        st_fri_closed = get_market_statuses(datetime(2026, 12, 11, 22, 30, tzinfo=timezone.utc))
        st_sun_closed = get_market_statuses(datetime(2026, 12, 13, 22, 0, tzinfo=timezone.utc))
        self.assertFalse(is_market_active_for_ticker("GC=F", st_fri_closed))
        self.assertFalse(is_market_active_for_ticker("USDTRY=X", st_sun_closed))

        # Sunday 18:30 ET (23:30 UTC in EST) -> CME reopened
        st_sun_open = get_market_statuses(datetime(2026, 12, 13, 23, 30, tzinfo=timezone.utc))
        self.assertTrue(is_market_active_for_ticker("GC=F", st_sun_open))
        self.assertTrue(is_market_active_for_ticker("USDTRY=X", st_sun_open))

        # Verify fragment sync helper triggers app rerun only on background signature drift
        import canli as canli_mod

        # Initial full-run pass must never rerun
        self.assertFalse(
            canli_mod._should_sync_full_app_from_fragment(
                (45.0, 1000.0, 10.0), (45.5, 1010.0, 20.0), is_full_run_pass=True
            )
        )
        # Background refresh with unchanged signature must not rerun
        self.assertFalse(
            canli_mod._should_sync_full_app_from_fragment(
                (45.0, 1000.0, 10.0), (45.0, 1000.0, 10.0), is_full_run_pass=False
            )
        )
        # Background refresh with new FX/value triggers full app sync rerun
        self.assertTrue(
            canli_mod._should_sync_full_app_from_fragment(
                (45.0, 1000.0, 10.0), (45.25, 1005.0, 15.0), is_full_run_pass=False
            )
        )

    def test_low04_market_data_chart_and_header_label_fixes(self):
        # _extract_symbol_df must NOT copy a flat single-symbol frame to multiple requested symbols
        idx = pd.date_range("2026-12-01", periods=3, freq="B")
        flat_df = pd.DataFrame({"Close": [100.0, 101.0, 102.0]}, index=idx)
        self.assertTrue(
            market_data_svc._extract_symbol_df(
                flat_df, "AAPL", requested_symbols=["AAPL", "MSFT"]
            ).empty
        )
        self.assertFalse(
            market_data_svc._extract_symbol_df(
                flat_df, "AAPL", requested_symbols=["AAPL"]
            ).empty
        )

        # .IS benchmark FX <= 0 guard produces finite Benchmark (%) series
        raw_tx = {
            "QQQ": [{"Date": "2026-12-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0}]
        }
        proc = run_accounting_engine(raw_tx)
        multi = _mock_yf_multi_df(
            {
                "USDTRY=X": (idx, [0.0, -5.0, 45.0]),
                "QQQ": (idx, [100.0, 102.0, 104.0]),
                "XU100.IS": (idx, [9000.0, 9450.0, 9900.0]),
            }
        )
        with patch.object(market_data_svc.yf, "download", return_value=multi):
            hist = market_data_svc.fetch_historical_chart_data(
                proc, benchmark_ticker="XU100.IS", cache_nonce=20261224
            )
        self.assertIn("Benchmark (%)", hist.columns)
        self.assertTrue(hist["Benchmark (%)"].notna().all())
        self.assertTrue(all(math.isfinite(float(x)) for x in hist["Benchmark (%)"]))

        # fetch_instrument_fundamentals keeps dividendYield=0.20 as 0.20%, not 20%
        market_data_svc.fetch_instrument_fundamentals.clear()
        fake_t = MagicMock()
        fake_t.info = {"dividendYield": 0.20, "regularMarketPrice": 100.0}
        with patch.object(market_data_svc.yf, "Ticker", return_value=fake_t):
            f_out = market_data_svc.fetch_instrument_fundamentals("LOWDIV_TEST")
        self.assertAlmostEqual(f_out["dividend_yield_pct"], 0.20, places=4)

        # Cross-check with dividendRate when yfinance sends decimal form (0.002 vs 0.20%)
        market_data_svc.fetch_instrument_fundamentals.clear()
        fake_t2 = MagicMock()
        fake_t2.info = {"dividendYield": 0.002, "dividendRate": 0.20, "currentPrice": 100.0}
        with patch.object(market_data_svc.yf, "Ticker", return_value=fake_t2):
            f_out2 = market_data_svc.fetch_instrument_fundamentals("LOWDIV_TEST2")
        self.assertAlmostEqual(f_out2["dividend_yield_pct"], 0.20, places=4)

        # timeseries_chart.html disables % ratio on signed P/L charts
        tpl = _load_ts_chart_template()
        self.assertIn("!CONFIG.signedValue && startVal > 1.0", tpl)
        self.assertIn("!CONFIG.signedValue && baseVal > 1.0", tpl)

        # render_kpi_strip shows Last Session when closed, Today when open, and never "$0 Fee"
        import ui.header as header_mod

        df_kpi = pd.DataFrame(
            [
                {
                    "Total Cost": 100.0,
                    "Current Value": 110.0,
                    "Unrealized P/L": 10.0,
                    "Daily P/L": 2.0,
                    "Realized P/L": 5.0,
                    "Dividends": 1.0,
                    "Total Net Return": 16.0,
                }
            ]
        )
        captured_html = []
        with patch.object(header_mod.st, "markdown", side_effect=lambda h, **_: captured_html.append(h)):
            header_mod.render_kpi_strip(
                df_kpi,
                "$",
                market_statuses={"US": {"state": "closed"}, "BIST": {"state": "closed"}, "CME": {"state": "closed"}},
            )
            header_mod.render_kpi_strip(
                df_kpi,
                "$",
                market_statuses={"US": {"state": "open"}, "BIST": {"state": "closed"}, "CME": {"state": "open"}},
            )
        self.assertIn("Last Session", captured_html[0])
        self.assertNotIn("Today", captured_html[0])
        self.assertNotIn("$0 Fee", captured_html[0])
        self.assertIn("Today", captured_html[1])

    def test_low05_scorecard_markers_reports_ledger_and_manual_ccy_defaults(self):
        # Scorecard: zero losses -> profit_factor == inf AND payoff_ratio == inf; breakeven counted
        sc_raw = {
            "W": [
                {"Date": "2026-01-01", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 200.0, "Fee": 0.0},
                {"Date": "2026-01-05", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 120.0, "Fee": 0.0},
                {"Date": "2026-01-06", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 100.0, "Fee": 0.0},
            ]
        }
        sc_proc = run_accounting_engine(sc_raw)
        sc = compute_trade_scorecard(sc_proc, {"W": "Winner"})
        self.assertEqual(sc["total_sells"], 2)
        self.assertEqual(sc["wins"], 1)
        self.assertEqual(sc["losses"], 0)
        self.assertEqual(sc["breakeven"], 1)
        self.assertTrue(math.isinf(sc["profit_factor"]))
        self.assertTrue(math.isinf(sc["payoff_ratio"]))

        # build_ta_trade_markers snaps Saturday trade forward to Monday (matching TWR)
        ta_idx = pd.to_datetime(["2026-12-11", "2026-12-14", "2026-12-15"])  # Fri, Mon, Tue
        markers = build_ta_trade_markers(
            [{"Date": "2026-12-12", "Action": "BUY"}], ta_idx
        )
        self.assertEqual(len(markers), 1)
        self.assertEqual(markers[0]["time"], "2026-12-14")

        # Reports survive df=None, Ratio=None, Fee=None and preserve reverse Seq order
        edge_txs = {
            "BTC-USD": [
                {"Date": "2026-03-01", "Action": "BUY", "Quantity": 5e-7, "Total_Cost": 0.05, "Running_Avg_Cost": 100000.0, "Fee": None, "Realized_Profit": 0.0, "Dividend": 0.0, "Seq": 1, "Note": "first"},
                {"Date": "2026-03-01", "Action": "SPLIT", "Quantity": 0.0, "Ratio": None, "Total_Cost": 0.0, "Running_Avg_Cost": 100000.0, "Fee": None, "Realized_Profit": 0.0, "Dividend": 0.0, "Seq": 2, "Note": "second"},
            ]
        }
        xls_bytes = generate_excel_report(
            df=None,
            portfolio_transactions=edge_txs,
            cash_ledger=[],
            cash_summary={},
            risk_metrics={},
            xirr_pct=None,
            scorecard=sc,
            curr_symbol="$",
            fx_multiplier=1.0,
            cost_method="WAC",
            usd_try_rate=46.85,
        )
        wb = load_workbook(io.BytesIO(xls_bytes))
        ws_tx = wb["Transaction Ledger"]
        # Newest-first must keep Seq=2 ("second") before Seq=1 ("first")
        self.assertEqual(ws_tx.cell(row=2, column=12).value, "second")
        self.assertEqual(ws_tx.cell(row=3, column=12).value, "first")
        self.assertAlmostEqual(float(ws_tx.cell(row=3, column=5).value), 5e-7, places=10)
        self.assertIn("1BE", str(wb["Executive Summary"].cell(row=17, column=3).value))

        pdf_bytes = generate_pdf_statement(
            df=None,
            portfolio_transactions=edge_txs,
            cash_summary={},
            risk_metrics={},
            xirr_pct=None,
            scorecard=sc,
            curr_symbol="$",
            fx_multiplier=1.0,
            cost_method="WAC",
            usd_try_rate=46.85,
        )
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

        # fmt_qty preserves micro quantities (< 1e-4)
        self.assertEqual(fmt_qty(5e-7), "0.0000005")
        self.assertEqual(fmt_qty(0.00005), "0.00005")

        # ledger_tab _sort_ledger_rows_desc preserves same-day Seq order
        sorted_df = ledger_tab_mod._sort_ledger_rows_desc(
            [
                {"Date": "2026-03-01", "_chron_idx": 0, "Note": "buy-first"},
                {"Date": "2026-03-01", "_chron_idx": 1, "Note": "sell-second"},
            ]
        )
        self.assertEqual(sorted_df["Note"].tolist(), ["sell-second", "buy-first"])

        # Manual price currency defaults match across normalize_store_data and set_manual_price_override
        from data.store import default_manual_price_currency

        self.assertEqual(default_manual_price_currency("AAPL", {}), "USD")
        self.assertEqual(default_manual_price_currency("ASELS.IS", {}), "TRY")
        norm = normalize_store_data(
            {
                "manual_prices": {
                    "AAPL": {"price": 225.0},
                    "ASELS.IS": {"price": 80.0},
                    "TLY": {"price": 1.25},
                },
                "asset_overrides": {
                    "TLY": {"asset_class": "TEFAS Fund", "native_currency": "TRY", "is_manual": True}
                },
            }
        )
        self.assertEqual(norm["manual_prices"]["AAPL"]["currency"], "USD")
        self.assertEqual(norm["manual_prices"]["ASELS.IS"]["currency"], "TRY")
        self.assertEqual(norm["manual_prices"]["TLY"]["currency"], "TRY")

        tmp_store = {"transactions": {}, "manual_prices": {}, "asset_overrides": {}}
        set_manual_price_override(tmp_store, "MSFT", 410.0)
        set_manual_price_override(tmp_store, "THYAO.IS", 300.0)
        self.assertEqual(tmp_store["manual_prices"]["MSFT"]["currency"], "USD")
        self.assertEqual(tmp_store["manual_prices"]["THYAO.IS"]["currency"], "TRY")


class Phase12FinalAuditFixesTest(unittest.TestCase):
    def test_seq_preserved_for_try_engine_from_processed_txs(self):
        # Same-day BUY (Seq=1) + SPLIT 2x (Seq=2)
        raw_split = {
            "S": [
                {"Date": "2026-01-10", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 1000.0, "Fee": 0.0, "Seq": 1},
                {"Date": "2026-01-10", "Action": "SPLIT", "Ratio": 2.0, "Seq": 2},
            ]
        }
        proc_u = run_accounting_engine(raw_split, method="WAC")
        self.assertEqual(proc_u["S"][0]["Seq"], 1)
        self.assertEqual(proc_u["S"][1]["Seq"], 2)
        try_from_proc = run_try_accounting_engine(proc_u, method="WAC", fallback_fx=40.0)
        self.assertAlmostEqual(try_from_proc["S"][-1]["Running_Qty"], 20.0, places=6)

        # Same-day BUY (1) -> SELL (2) -> BUY (3)
        raw_seq = {
            "B": [
                {"Date": "2026-01-10", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 1000.0, "Fee": 0.0, "Seq": 1},
                {"Date": "2026-01-10", "Action": "SELL", "Quantity": 10.0, "Gross_Proceeds": 1200.0, "Fee": 0.0, "Seq": 2},
                {"Date": "2026-01-10", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 1100.0, "Fee": 0.0, "Seq": 3},
            ]
        }
        proc_b = run_accounting_engine(raw_seq, method="WAC")
        try_raw = run_try_accounting_engine(raw_seq, method="WAC", fallback_fx=40.0)["B"]
        try_proc = run_try_accounting_engine(proc_b, method="WAC", fallback_fx=40.0)["B"]
        self.assertAlmostEqual(try_proc[1]["Realized_Profit"], try_raw[1]["Realized_Profit"], places=2)
        self.assertAlmostEqual(try_proc[-1]["Running_Cost"], try_raw[-1]["Running_Cost"], places=2)

    def test_fifo_lot_overconsumption_and_try_fee_nan_hardening(self):
        # Partial FIFO sells must never pop head lot within 1e-6 tolerance leaving $0-cost dust
        raw_fifo = {
            "F": [
                {"Date": "2026-01-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0},
                {"Date": "2026-01-02", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 200.0, "Fee": 0.0},
                {"Date": "2026-01-03", "Action": "SELL", "Quantity": 0.9999991, "Gross_Proceeds": 150.0, "Fee": 0.0},
                {"Date": "2026-01-04", "Action": "SELL", "Quantity": 0.9999991, "Gross_Proceeds": 150.0, "Fee": 0.0},
            ]
        }
        res_f = run_accounting_engine(raw_fifo, method="FIFO")["F"][-1]
        self.assertAlmostEqual(res_f["Running_Qty"], 1.8e-6, places=9)
        self.assertGreater(res_f["Running_Cost"], 0.0)

        # Negative Fee_TRY clamped to 0.0 (not abs()); NaN Gross_Amount falls back to Total_Cost
        raw_try = {
            "T": [
                {"Date": "2026-01-01", "Action": "BUY", "Quantity": 1.0, "TRY_Amount": 4000.0, "Fee": -5.0, "Fee_TRY": -50.0},
                {"Date": "2026-01-02", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": float("nan"), "Total_Cost": 100.0, "Fee": 0.0},
            ]
        }
        res_t = run_try_accounting_engine(raw_try, method="WAC", fallback_fx=40.0)["T"]
        self.assertEqual(res_t[0]["Fee"], 0.0)
        self.assertAlmostEqual(res_t[0]["Total_Cost"], 4000.0, places=2)
        self.assertAlmostEqual(res_t[1]["Total_Cost"], 4000.0, places=2)

    def test_rebalance_cash_sync_liquidation_and_exposure_hardening(self):
        # Rounding to zero must return None instead of Amount: 0.0
        self.assertIsNone(
            build_cash_entry_for_trade(
                "AAPL",
                {"Date": "2026-01-01", "Action": "SELL", "tx_id": "z1"},
                input_currency="USD",
                gross_input=1.50004,
                fee_input=1.50,
            )
        )
        # update_cash_entry rejects rounding to zero and preserves 4 decimals
        ok_list, bad_errs = update_cash_entry(
            [{"Date": "2026-01-01", "Type": "DEPOSIT", "Currency": "USD", "Amount": 10.0}],
            0,
            {"Date": "2026-01-01", "Type": "DEPOSIT", "Currency": "USD", "Amount": 0.00004},
        )
        self.assertTrue(bad_errs)
        upd_list, upd_errs = update_cash_entry(
            ok_list,
            0,
            {"Date": "2026-01-01", "Type": "DEPOSIT", "Currency": "USD", "Amount": 1.2345},
        )
        self.assertEqual(upd_errs, [])
        self.assertAlmostEqual(upd_list[0]["Amount"], 1.2345, places=4)

        # sync_linked_cash_on_trade_update hardening
        cash_u = [{"Date": "2026-01-01", "Type": "WITHDRAWAL", "Currency": "USD", "Amount": 101.5, "linked_tx_id": "t1"}]
        for bad_fee in (-10.0, True, float("nan")):
            synced = sync_linked_cash_on_trade_update(
                cash_u, "AAPL", {"tx_id": "t1"}, {"Date": "2026-01-01", "Action": "BUY", "Gross_Amount": 100.0, "Fee": bad_fee, "tx_id": "t1"}
            )
            self.assertEqual(len(synced), 1)
            self.assertAlmostEqual(synced[0]["Amount"], 100.0, places=4)
        # Legacy BUY with Total_Cost must NOT double-count Fee
        synced_leg = sync_linked_cash_on_trade_update(
            cash_u, "AAPL", {"tx_id": "t1"}, {"Date": "2026-01-01", "Action": "BUY", "Total_Cost": 101.5, "Fee": 1.5, "tx_id": "t1"}
        )
        self.assertAlmostEqual(synced_leg[0]["Amount"], 101.5, places=4)
        # TRY-linked SELL edited to TRY_Amount=0.0, Fee_TRY=100.0 stays TRY
        cash_t = [{"Date": "2026-01-01", "Type": "DEPOSIT", "Currency": "TRY", "Amount": 500.0, "linked_tx_id": "t2"}]
        synced_try = sync_linked_cash_on_trade_update(
            cash_t, "ASELS.IS", {"tx_id": "t2"}, {"Date": "2026-01-01", "Action": "SELL", "TRY_Amount": 0.0, "Fee_TRY": 100.0, "Fee": 2.5, "tx_id": "t2"}
        )
        self.assertEqual(synced_try[0]["Currency"], "TRY")
        self.assertEqual(synced_try[0]["Type"], "WITHDRAWAL")
        self.assertAlmostEqual(synced_try[0]["Amount"], 100.0, places=4)

        # Full/over-withdrawal liquidation emits SELL (not ON TARGET)
        reb = compute_rebalance_plan(
            {"US ETF": 5000.0, "BIST Equity": 5000.0},
            {"US ETF": 50.0, "BIST Equity": 50.0},
            new_cash_amount=-10000.0,
            buy_only=False,
            drift_threshold_pct=1.0,
        )
        self.assertTrue(all(r["Action"] == "SELL" for r in reb["rows"]))

        # Exposure breakdown guards inf/bool usd_try_rate and fx_multiplier
        exp = compute_exposure_breakdown(
            pd.DataFrame(),
            {"usd_cash": 0.0, "try_cash": 4685.0},
            fx_multiplier=True,
            usd_try_rate=float("inf"),
            asset_metadata={},
        )
        self.assertAlmostEqual(float(exp["currency_df"]["Value"].iloc[0]), 100.0, places=2)

    def test_store_validation_tefas_default_ccy_and_fingerprint_inf(self):
        from data.store import _tx_fingerprint, default_manual_price_currency

        # validate_store_data rejects bool/NaN/Inf/negative metadata fields
        res, errs = validate_store_data(
            {
                "schema_version": True,
                "target_allocation": {"US ETF": float("nan"), "Cash": float("inf"), "BIST": -50.0, "Gold": True},
                "watchlist": [{"ticker": "SPY", "target_buy": float("inf"), "target_sell": True}],
                "manual_prices": {"SPY": {"price": True}},
            }
        )
        self.assertIsNone(res)
        self.assertGreaterEqual(len(errs), 8)

        # TEFAS override without native_currency defaults to TRY
        self.assertEqual(
            default_manual_price_currency("MYTEFAS", {"MYTEFAS": {"asset_class": "TEFAS Fund"}}),
            "TRY",
        )
        # _tx_fingerprint rejects NaN/Inf
        with self.assertRaises(ValueError):
            _tx_fingerprint("T", {"Date": "2026-01-01", "Action": "BUY", "Quantity": float("nan"), "Gross_Amount": 100.0})
        with self.assertRaises(ValueError):
            _tx_fingerprint("T", {"Date": "2026-01-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": float("inf")})

    def test_market_hours_tefas_daily_pnl_drip_and_fundamentals(self):
        # NYSE Rule 7.2: Friday Dec 31, 2027 is NOT a market holiday
        self.assertNotIn(date(2027, 12, 31), get_us_market_holidays(2027))
        # get_exchange_today routes TEFAS funds to Europe/Istanbul
        dt_utc = datetime(2026, 5, 2, 0, 0, tzinfo=timezone.utc)  # 03:00 Istanbul, 20:00 Fri NY
        self.assertEqual(get_exchange_today("IOG", now_utc=dt_utc, is_tefas=True), date(2026, 5, 2))

        # Same-day DRIP and future-dated TEFAS BUY in fetch_portfolio_data
        idx = pd.date_range("2026-05-01", periods=2, freq="B")
        raw_drip = {
            "AAPL": [
                {"Date": "2026-05-01", "Action": "BUY", "Quantity": 100.0, "Gross_Amount": 10000.0, "Fee": 0.0},
                {"Date": "2026-05-02", "Action": "DRIP", "Quantity": 5.0, "Dividend": 500.0, "Fee": 0.0},
            ],
            "PRIV": [
                {"Date": "2026-05-01", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 1000.0, "Fee": 0.0},
                {"Date": "2026-05-02", "Action": "SELL", "Quantity": 10.0, "Gross_Proceeds": 1050.0, "Fee": 0.0},
            ],
            "FEEGT": [
                {"Date": "2026-05-01", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 1.0, "Fee": 0.0},
                {"Date": "2026-05-02", "Action": "SELL", "Quantity": 10.0, "Gross_Proceeds": 1.0, "Fee": 1.5},
            ],
        }
        proc_d = run_accounting_engine(raw_drip)
        batch = _mock_yf_multi_df(
            {
                "USDTRY=X": (idx, [40.0, 40.0]),
                "GC=F": (idx, [3110.35, 3110.35]),
                "^GSPC": (idx, [6000.0, 6000.0]),
                "XU100.IS": (idx, [10000.0, 10000.0]),
                "AAPL": (idx, [100.0, 100.0]),
                "FEEGT": (idx, [0.10, 0.10]),
            }
        )
        with patch.object(market_data_svc.yf, "download", return_value=batch), \
             patch.object(market_data_svc, "get_exchange_today", return_value=date(2026, 5, 2)), \
             patch.object(market_data_svc, "get_market_statuses", return_value={"US": {"state": "closed"}, "BIST": {"state": "closed"}, "CME": {"state": "closed"}}):
            rows, _, _, _ = market_data_svc.fetch_portfolio_data(
                proc_d,
                asset_overrides={"PRIV": {"asset_class": "Other", "native_currency": "USD", "is_manual": True}},
                cache_nonce=991201,
            )
        by_tkr = {r["Ticker"]: r for r in rows}
        self.assertAlmostEqual(by_tkr["AAPL"]["Daily P/L"], 500.0, places=2)
        self.assertAlmostEqual(by_tkr["PRIV"]["Daily P/L"], 50.0, places=2)  # NOT +1050!
        self.assertAlmostEqual(by_tkr["FEEGT"]["Daily P/L"], -1.5, places=2)

        # fetch_historical_chart_data routes is_manual=False TEFAS fund to TEFAS API (not Yahoo)
        raw_tefas = {
            "MAC": [{"Date": "2026-05-01", "Action": "BUY", "Quantity": 100.0, "Gross_Amount": 100.0, "TRY_Amount": 4000.0, "Fee": 0.0}]
        }
        proc_t = run_accounting_engine(raw_tefas)
        t_hist = pd.Series([44.0, 44.0], index=idx)
        batch_t = _mock_yf_multi_df({"USDTRY=X": (idx, [40.0, 40.0]), "MAC": (idx, [20.0, 20.0])})
        with patch.object(market_data_svc.yf, "download", return_value=batch_t), \
             patch.object(market_data_svc, "fetch_tefas_history", return_value=t_hist) as spy_tefas:
            hist = market_data_svc.fetch_historical_chart_data(
                proc_t,
                asset_overrides={"MAC": {"asset_class": "TEFAS Fund", "native_currency": "TRY", "is_manual": False}},
                cache_nonce=991202,
            )
        spy_tefas.assert_called()
        self.assertAlmostEqual(float(hist["Active_Value"].iloc[0]), 110.0, places=2)

        # fetch_instrument_fundamentals short-circuits Yahoo when is_tefas=True and fixes netExpenseRatio
        market_data_svc.fetch_instrument_fundamentals.clear()
        with patch.object(market_data_svc.yf, "Ticker") as spy_yf, \
             patch.object(market_data_svc, "fetch_tefas_fund_info", return_value={"last_price": 44.0, "category": "Equity Fund", "total_value": 1e9}):
            f_tefas = market_data_svc.fetch_instrument_fundamentals("MAC", is_tefas=True)
        spy_yf.assert_not_called()
        self.assertEqual(f_tefas["currency"], "TRY")

        market_data_svc.fetch_instrument_fundamentals.clear()
        fake_stub = MagicMock()
        fake_stub.info = {"trailingPegRatio": None}
        with patch.object(market_data_svc.yf, "Ticker", return_value=fake_stub), \
             patch.object(market_data_svc, "fetch_tefas_fund_info", return_value={"last_price": 1.2, "category": "Silver Fund", "total_value": 5e8}):
            f_stub = market_data_svc.fetch_instrument_fundamentals("IOG")
        self.assertEqual(f_stub["currency"], "TRY")

        market_data_svc.fetch_instrument_fundamentals.clear()
        fake_voo = MagicMock()
        fake_voo.info = {"netExpenseRatio": 0.03, "regularMarketPrice": 500.0}
        with patch.object(market_data_svc.yf, "Ticker", return_value=fake_voo):
            f_voo = market_data_svc.fetch_instrument_fundamentals("VOO")
        self.assertAlmostEqual(f_voo["expense_ratio_pct"], 0.03, places=4)

        # Non-Yahoo manual price fx_latest uses aligned_usd_fx.iloc[-1] (not raw 0.0)
        raw_iog = {"IOG": [{"Date": "2026-05-01", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 100.0, "TRY_Amount": 4000.0, "Fee": 0.0}]}
        proc_i = run_accounting_engine(raw_iog)
        batch_fx0 = _mock_yf_multi_df({"USDTRY=X": (idx, [40.0, 0.0])})
        with patch.object(market_data_svc.yf, "download", return_value=batch_fx0), \
             patch.object(market_data_svc, "fetch_tefas_history", return_value=pd.Series(dtype=float)):
            hist_i = market_data_svc.fetch_historical_chart_data(
                proc_i,
                manual_prices={"IOG": {"price": 400.0, "currency": "TRY"}},
                cache_nonce=991203,
            )
        self.assertAlmostEqual(float(hist_i["Active_Value"].iloc[-1]), 100.0, places=2)

    def test_analytics_reports_and_formatters_final_edge_cases(self):
        # Day-0 losing drawdown anchored at 1.0
        idx = pd.date_range("2026-01-01", periods=3, freq="B")
        df_dd = pd.DataFrame(
            {
                "Active_Value": [900.0, 810.0, 900.0],
                "Active_Cost": [1000.0, 1000.0, 1000.0],
                "Total_Net_Profit": [-100.0, -190.0, -100.0],
            },
            index=idx,
        )
        raw_dd = {"A": [{"Date": "2026-01-01", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 1000.0, "Fee": 0.0}]}
        twr_dd = compute_twr_and_risk(df_dd, run_accounting_engine(raw_dd))["metrics"]
        self.assertAlmostEqual(twr_dd["max_drawdown_pct"], -19.0, places=2)
        self.assertAlmostEqual(twr_dd["current_drawdown_pct"], -10.0, places=2)
        self.assertIsNone(twr_dd["recovery_date"])

        # tz-aware index and missing USDTRY fallback Rf in TRY mode
        df_tz = df_dd.copy()
        df_tz.index = df_tz.index.tz_localize("UTC")
        twr_tz = compute_twr_and_risk(df_tz, run_accounting_engine(raw_dd), currency_mode="TRY")["metrics"]
        self.assertAlmostEqual(twr_tz["risk_free_rate_pct"], RISK_FREE_RATE * 100.0, places=2)

        # TRY re-entry with dust prev_val=5e-5 (< cap_base_eps=1e-4) must NOT apply fx_r
        df_re = pd.DataFrame(
            {
                "Active_Value": [5e-5, 10000.00005],
                "Active_Cost": [5e-5, 10000.00005],
                "Total_Net_Profit": [0.0, 0.0],
                "USDTRY": [40.0, 50.0],
            },
            index=pd.date_range("2026-01-01", periods=2, freq="B"),
        )
        raw_re = {
            "A": [
                {"Date": "2026-01-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 5e-5, "Fee": 0.0},
                {"Date": "2026-01-02", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 10000.0, "Fee": 0.0},
            ]
        }
        twr_re = compute_twr_and_risk(df_re, run_accounting_engine(raw_re), currency_mode="TRY")["metrics"]
        self.assertAlmostEqual(twr_re["twr_total_pct"], 0.0, places=4)

        # XIRR excludes USD_NEMA and returns -100% for severe short-term losses (u < -500)
        raw_x = {
            "AAPL": [{"Date": "2025-01-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 1000.0, "Fee": 0.0}],
            "USD_NEMA": [{"Date": "2025-06-01", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 50.0, "Fee": 0.0}],
        }
        xirr_val = compute_xirr(run_accounting_engine(raw_x), 1100.0, as_of_date=date(2026, 1, 1))
        self.assertAlmostEqual(xirr_val, 10.0, places=1)

        raw_severe = {
            "BAD": [
                {"Date": "2026-01-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 1000.0, "Fee": 0.0},
                {"Date": "2026-01-02", "Action": "SELL", "Quantity": 1.0, "Gross_Proceeds": 250.0, "Fee": 0.0},
            ]
        }
        self.assertEqual(compute_xirr(run_accounting_engine(raw_severe), 0.0, as_of_date=date(2026, 1, 2)), -100.0)

        # Scorecard micro partial sell preserves holding_days & survives None fields
        sc_micro = {
            "BTC": [
                {"Date": "2026-01-01", "Action": "BUY", "Quantity": 1e-6, "Total_Cost": 0.1, "Running_Qty": 1e-6},
                {"Date": "2026-02-01", "Action": "SELL", "Quantity": 5e-7, "Total_Cost": None, "Realized_Profit": None, "Sell_Ratio_Pct": None, "Running_Qty": 5e-7},
                {"Date": "2026-06-01", "Action": "SELL", "Quantity": 5e-7, "Total_Cost": 0.05, "Realized_Profit": 0.01, "Sell_Ratio_Pct": 100.0, "Running_Qty": 0.0},
            ]
        }
        sc_res = compute_trade_scorecard(sc_micro, {"BTC": "Bitcoin"})
        self.assertEqual(sc_res["trades"][-1]["holding_days"], 151)

        # Reports: PDF privacy mask is ***** (no -----), total_cash_try=None safe, Excel Transaction Ledger has Fee_TRY
        from core.reports import _pdf_safe
        self.assertEqual(_pdf_safe(PRIVACY_MASK), "*****")

        fee_txs = {
            "CGCAM.IS": [
                {"Date": "2024-12-12", "Action": "BUY", "Quantity": 1.0, "Total_Cost": 1.0, "Running_Avg_Cost": 1.0, "Fee": 0.0, "Fee_TRY": 0.03, "Realized_Profit": 0.0, "Dividend": 0.0},
            ]
        }
        df_micro = pd.DataFrame(
            [{"Ticker": "BTC", "Asset": "Bitcoin", "Asset Class": "Crypto", "Status": "OPEN", "Weight (%)": 100.0, "Quantity": 5e-7, "Avg. Cost": 100000.0, "Current Price": 100000.0, "Daily Change (%)": 0.0, "Total Cost": 0.05, "Current Value": 0.05, "Unrealized P/L": 0.0, "Unrealized P/L (%)": 0.0, "Realized P/L": 0.0, "Dividends": 0.0, "Fees & Tax": 0.0, "Total Net Return": 0.0, "Total ROI (%)": 0.0}]
        )
        xls = generate_excel_report(df_micro, fee_txs, [], {"total_cash_try": None, "total_cash_usd": 100.0}, {}, None, {}, "₺", 40.0, "WAC", 46.85)
        wb = load_workbook(io.BytesIO(xls))
        self.assertAlmostEqual(float(wb["Transaction Ledger"].cell(row=2, column=8).value), 0.03, places=4)
        xls_usd = generate_excel_report(df_micro, fee_txs, [], {"total_cash_usd": 0.0}, {}, None, {}, "$", 1.0, "WAC", 46.85)
        wb_u = load_workbook(io.BytesIO(xls_usd))
        self.assertAlmostEqual(float(wb_u["Transaction Ledger"].cell(row=2, column=8).value), 0.0006, places=4)

        pdf = generate_pdf_statement(df_micro, fee_txs, {"total_cash_try": None, "total_cash_usd": 100.0}, {}, None, {}, "₺", 40.0, "WAC", 46.85, privacy_mode=True)
        self.assertTrue(pdf.startswith(b"%PDF"))

        # fmt_qty edge cases
        self.assertEqual(fmt_qty(-1e-9), "0.0000")
        self.assertEqual(fmt_qty(1e-10, decimals=0), "0")

    def test_canli_display_df_try_daily_pct_and_usd_nema_excluded(self):
        import canli as canli_mod

        raw = [
            {
                "Ticker": "THYAO.IS",
                "Asset": "THYAO",
                "Asset Class": "BIST Equity",
                "Status": "OPEN",
                "Weight (%)": 100.0,
                "Quantity": 11.0,
                "Avg. Cost": 7.0,
                "Current Price": 300.0 / 44.0,
                "Daily Change (%)": ((300.0 / 44.0) - (300.0 / 40.0)) / (300.0 / 40.0) * 100.0,
                "Daily P/L": 0.0,
                "_prev_price_usd": 300.0 / 40.0,
                "_prev_qty": 10.0,
                "_today_buys_usd": 300.0 / 44.0,
                "_today_sells_usd": 0.0,
                "_today_divs_usd": 0.0,
                "_daily_base_usd": 0.0,
                "_has_same_day_activity": True,
                "Total Cost": 77.0,
                "Current Value": 3300.0 / 44.0,
                "Unrealized P/L": 0.0,
                "Unrealized P/L (%)": 0.0,
                "Realized P/L": 0.0,
                "Dividends": 0.0,
                "Fees & Tax": 0.0,
                "Total Net Return": 0.0,
                "Total ROI (%)": 0.0,
                "52W Low": None,
                "52W High": None,
                "52W Pos (%)": None,
                "Sparkline": None,
            },
            {
                "Ticker": "USD_NEMA",
                "Asset": "YIELD",
                "Asset Class": "Cash Yield",
                "Status": "PASSIVE INCOME",
                "Weight (%)": 0.0,
                "Quantity": 0.0,
                "Avg. Cost": 0.0,
                "Current Price": 0.0,
                "Daily Change (%)": 0.0,
                "Daily P/L": 0.0,
                "_prev_price_usd": 0.0,
                "_prev_qty": 0.0,
                "_today_buys_usd": 0.0,
                "_today_sells_usd": 0.0,
                "_today_divs_usd": 5.0,
                "_daily_base_usd": 0.0,
                "_has_same_day_activity": True,
                "Total Cost": 0.0,
                "Current Value": 0.0,
                "Unrealized P/L": 0.0,
                "Unrealized P/L (%)": 0.0,
                "Realized P/L": 0.0,
                "Dividends": 5.0,
                "Fees & Tax": 0.0,
                "Total Net Return": 5.0,
                "Total ROI (%)": 0.0,
                "52W Low": None,
                "52W High": None,
                "52W Pos (%)": None,
                "Sparkline": None,
            },
        ]
        df_try = canli_mod._build_display_df(raw, fx_mult=44.0, prev_fx_mult=40.0)
        thyao = df_try[df_try["Ticker"] == "THYAO.IS"].iloc[0]
        nema = df_try[df_try["Ticker"] == "USD_NEMA"].iloc[0]
        self.assertAlmostEqual(float(thyao["Daily P/L"]), 0.0, places=2)
        self.assertAlmostEqual(float(thyao["Daily Change (%)"]), 0.0, places=2)
        self.assertAlmostEqual(float(nema["Daily P/L"]), 0.0, places=2)

    def test_simulator_ui_wiring_apptest(self):
        # 1. Edit Trade TRY->USD FX sync checkbox is actually rendered and updates saved USD fields
        def _run_edit_app():
            import ui.tabs.simulator_tab as sim
            from core.accounting import run_accounting_engine
            import pandas as pd
            import streamlit as st

            if "store" not in st.session_state:
                st.session_state["store"] = {
                    "transactions": {
                        "ASELS.IS": [
                            {"Date": "2026-01-10", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 100.0, "Fee": 1.0, "TRY_Amount": 4000.0, "Fee_TRY": 40.0}
                        ]
                    },
                    "cash_ledger": [],
                    "manual_prices": {},
                    "asset_overrides": {},
                }
            proc = run_accounting_engine(st.session_state["store"]["transactions"])
            sim._render_edit_delete_trade_view(
                st.session_state["store"], False, "DEMO", 0, {"ASELS.IS": "ASELS"}, usd_try_rate=40.0
            )

        with patch.object(sim_tab_mod, "persist_workspace_store", return_value=(True, "ok")):
            at = AppTest.from_function(_run_edit_app).run(timeout=10)
            self.assertFalse(at.exception, msg=str(at.exception))
            # Checkbox & FX input must exist in rendered UI
            self.assertEqual(len(at.checkbox), 1)
            fx_inputs = [n for n in at.number_input if "Edit FX Rate" in n.label]
            self.assertEqual(len(fx_inputs), 1)
            try_amt_input = next(n for n in at.number_input if "Original TRY Amount" in n.label)
            try_amt_input.set_value(5000.0)
            fx_inputs[0].set_value(50.0)
            at.checkbox[0].check()
            save_btn = next(b for b in at.button if "Save Transaction Edit" in b.label)
            save_btn.click().run(timeout=10)
            self.assertFalse(at.exception, msg=str(at.exception))
            saved = at.session_state["store"]["transactions"]["ASELS.IS"][0]
            self.assertAlmostEqual(saved["TRY_Amount"], 5000.0, places=2)
            self.assertAlmostEqual(saved["Gross_Amount"], 100.0, places=4)
            self.assertAlmostEqual(saved["Fee"], 0.8, places=4)

        # 2. Micro holding 5e-7 does NOT crash SELL "By Exact Shares" and preserves qty on Edit Trade
        def _run_micro_sell_and_edit():
            import ui.tabs.simulator_tab as sim
            from core.accounting import run_accounting_engine
            import pandas as pd
            import streamlit as st

            store = {
                "transactions": {
                    "BTC-USD": [
                        {"Date": "2026-01-01", "Action": "BUY", "Quantity": 5e-7, "Gross_Amount": 0.05, "Fee": 0.0}
                    ]
                },
                "cash_ledger": [],
                "manual_prices": {},
                "asset_overrides": {},
            }
            proc = run_accounting_engine(store["transactions"])
            df = pd.DataFrame([{"Ticker": "BTC-USD", "Quantity": 5e-7, "Total Cost": 0.05, "Avg. Cost": 100000.0, "Current Price": 100000.0}])
            sim._render_add_trade_view(proc, store, df, 1.0, "WAC", False, "DEMO", 0, 40.0, {}, {"BTC-USD": "Bitcoin"})
            sim._render_edit_delete_trade_view(store, False, "DEMO", 0, {"BTC-USD": "Bitcoin"}, usd_try_rate=40.0)

        at_m = AppTest.from_function(_run_micro_sell_and_edit).run(timeout=10)
        self.assertFalse(at_m.exception, msg=str(at_m.exception))
        act_radio = next(r for r in at_m.radio if "Order Type" in r.label)
        act_radio.set_value("Partial / Full Sell (SELL)").run(timeout=10)
        mode_radio = next(r for r in at_m.radio if "Sell Quantity Mode" in r.label)
        mode_radio.set_value("By Exact Shares").run(timeout=10)
        self.assertFalse(at_m.exception, msg=str(at_m.exception))
        ed_qty = next(n for n in at_m.number_input if "Quantity / Units" in n.label)
        self.assertAlmostEqual(float(ed_qty.value), 5e-7, places=10)

        # 3. + ADD NEW ASSET on existing QQQ shows real position state & DIVIDEND sets Fee_Type="Withholding Tax"
        def _run_add_existing_and_div():
            import ui.tabs.simulator_tab as sim
            from core.accounting import run_accounting_engine
            import pandas as pd
            import streamlit as st

            if "store_d" not in st.session_state:
                st.session_state["store_d"] = {
                    "transactions": {
                        "QQQ": [{"Date": "2026-01-01", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 5000.0, "Fee": 0.0}]
                    },
                    "cash_ledger": [],
                    "manual_prices": {},
                    "asset_overrides": {},
                }
            store = st.session_state["store_d"]
            proc = run_accounting_engine(store["transactions"])
            df = pd.DataFrame([{"Ticker": "QQQ", "Quantity": 10.0, "Total Cost": 5000.0, "Avg. Cost": 500.0, "Current Price": 550.0}])
            sim._render_add_trade_view(proc, store, df, 1.0, "WAC", False, "DEMO", 0, 40.0, {}, {"QQQ": "QQQ"})

        with patch.object(sim_tab_mod, "persist_workspace_store", return_value=(True, "ok")):
            at_a = AppTest.from_function(_run_add_existing_and_div).run(timeout=10)
            at_a.selectbox[0].set_value("+ ADD NEW ASSET").run(timeout=10)
            sym_inp = next(t for t in at_a.text_input if "Symbol" in t.label)
            sym_inp.set_value("QQQ").run(timeout=10)
            info_txt = " ".join(i.value for i in at_a.info)
            self.assertIn("10.0000", info_txt)
            self.assertIn("$500.00", info_txt)

            # Switch to DIVIDEND and add withholding tax -> Fee_Type must be "Withholding Tax"
            act_r = next(r for r in at_a.radio if "Order Type" in r.label)
            act_r.set_value("Cash Dividend / Yield (DIVIDEND)").run(timeout=10)
            fee_inp = next(n for n in at_a.number_input if "Withholding Tax" in n.label)
            fee_inp.set_value(1.50)
            add_btn = next(b for b in at_a.button if "Add Trade Directly" in b.label)
            add_btn.click().run(timeout=10)
            self.assertFalse(at_a.exception, msg=str(at_a.exception))
            div_tx = at_a.session_state["store_d"]["transactions"]["QQQ"][-1]
            self.assertEqual(div_tx["Action"], "DIVIDEND")
            self.assertEqual(div_tx.get("Fee_Type"), "Withholding Tax")


class Phase13FinalZeroBugAuditTest(unittest.TestCase):
    """Regression suite covering all 24 verified findings from the post-3fd8763 v3 audit."""

    def test_accounting_rebalance_analytics_formatters_and_chart_js(self):
        # #29-1: FIFO micro-lot cost basis preserved when running_qty <= QTY_ZERO_EPS
        micro_txs = [
            {"Date": "2026-01-01", "Action": "BUY", "Quantity": 9e-9 + 5e-13, "Gross_Amount": 900.0, "Fee": 0.0, "Seq": 1},
            {"Date": "2026-01-01", "Action": "BUY", "Quantity": 1e-9 - 5e-13, "Gross_Amount": 100.0, "Fee": 0.0, "Seq": 2},
            {"Date": "2026-01-02", "Action": "SELL", "Quantity": 9e-9 - 1e-13, "Gross_Proceeds": 950.0, "Fee": 0.0},
        ]
        self.assertEqual(validate_ticker_ledger_sequence("M", micro_txs), [])
        fifo_last = run_accounting_engine({"M": micro_txs}, method="FIFO")["M"][-1]
        self.assertEqual(fifo_last["Running_Qty"], 0.0)
        self.assertEqual(fifo_last["Running_Cost"], 0.0)
        self.assertAlmostEqual(fifo_last["Total_Cost"], -1000.0, places=4)
        self.assertAlmostEqual(fifo_last["Realized_Profit"], -50.0, places=4)

        # #29-2: buy_only=True must NOT overshoot targets when cash_in > sum_under
        p_reb = compute_rebalance_plan(
            {"US ETF": 5000, "BIST Equity": 2000, "Commodity": 1500, "TEFAS Fund": 1000, "Cash": 500},
            {"US ETF": 50, "BIST Equity": 20, "Commodity": 15, "TEFAS Fund": 10, "Cash": 5},
            new_cash_amount=500.0,
            buy_only=True,
            drift_threshold_pct=1.0,
        )
        by_cls = {r["Asset Class"]: r for r in p_reb["rows"]}
        self.assertAlmostEqual(by_cls["US ETF"]["Trade Delta"], 250.0, places=2)
        self.assertLessEqual(by_cls["US ETF"]["Trade Delta"], by_cls["US ETF"]["Target Value"] - by_cls["US ETF"]["Current Value"] + 1e-6)

        # #27-1: compute_twr_and_risk Benchmark (%) works on tz-aware & non-midnight indices in USD and TRY
        tx_bm = run_accounting_engine(
            {"AAPL": [{"Date": "2025-01-02", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0}]}
        )
        for idx_bm in (
            pd.date_range("2025-01-02", periods=5, freq="B", tz="UTC"),
            pd.date_range("2025-01-02 16:00:00", periods=5, freq="B"),
        ):
            df_bm = pd.DataFrame(
                {
                    "Active_Value": [100.0, 102.0, 104.0, 103.0, 106.0],
                    "Active_Cost": [100.0] * 5,
                    "Total_Net_Profit": [0.0, 2.0, 4.0, 3.0, 6.0],
                    "USDTRY": [35.0, 35.1, 35.2, 35.3, 35.4],
                    "Benchmark (%)": [0.0, 1.0, 2.0, 1.5, 3.0],
                },
                index=idx_bm,
            )
            usd_bm = compute_twr_and_risk(df_bm, tx_bm, currency_mode="USD")
            self.assertEqual([round(v, 2) for v in usd_bm["series"]["Benchmark_Pct"].tolist()], [0.0, 1.0, 2.0, 1.5, 3.0])
            try_bm = compute_twr_and_risk(df_bm, tx_bm, currency_mode="TRY")
            self.assertFalse(try_bm["series"]["Benchmark_Pct"].isna().any())

        # #27-2: compute_xirr returns None when no real root exists (flows[-1][1] < 0)
        proc_no_irr = run_accounting_engine(
            {
                "AAPL": [
                    {"Date": "2025-01-01", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 1000.0, "Fee": 0.0},
                    {"Date": "2025-07-02", "Action": "SELL", "Quantity": 10.0, "Gross_Proceeds": 500.0, "Fee": 0.0},
                ],
                "MSFT": [
                    {"Date": "2026-01-01", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 1000.0, "Fee": 0.0},
                ],
            }
        )
        self.assertIsNone(
            compute_xirr(proc_no_irr, active_portfolio_value_usd=900.0, as_of_date=date(2026, 1, 1))
        )

        # #27-3: formatters handle -0.00 and NaN/Inf cleanly
        self.assertEqual(fmt_currency(-0.001, "$"), "$0.00")
        self.assertEqual(fmt_currency(float("nan"), "$"), "$0.00")
        self.assertEqual(fmt_money(-0.001, "$"), "$0.00")
        self.assertEqual(fmt_money(float("inf"), "$"), "$0.00")
        self.assertEqual(fmt_pct(-1e-9), "+0.00%")
        self.assertEqual(fmt_pct(-0.001, signed=False), "0.00%")
        self.assertEqual(fmt_pct(float("nan")), "+0.00%")
        from core.formatters import badge_class
        self.assertEqual(badge_class(float("nan")), "neu-badge")

        # #27-4: timeseries_chart.html formatValue and updateOscReadout guards
        html_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "ui", "templates", "timeseries_chart.html")
        with open(html_path, "r", encoding="utf-8") as fh:
            chart_html = fh.read()
        self.assertIn("if (Math.abs(val) < 0.005) return '0.00%';", chart_html)
        self.assertIn("if (!tKey && val === undefined && oscCfg.data.length)", chart_html)

    def test_store_validation_csv_and_manual_overrides(self):
        # #28-1: target_allocation > 100 rejected by validate_store_data and clamped by normalize_store_data
        _, errs_tgt = validate_store_data({"schema_version": 2, "target_allocation": {"US ETF": 120.0}})
        self.assertTrue(any("between 0 and 100" in e for e in errs_tgt))
        norm_tgt = normalize_store_data({"schema_version": 2, "target_allocation": {"US ETF": 120.0}})
        self.assertEqual(norm_tgt["target_allocation"]["US ETF"], 100.0)

        # #29-6: case-colliding and empty/whitespace ticker keys rejected (and merged in normalize)
        _, errs_dup = validate_store_data(
            {
                "schema_version": 2,
                "transactions": {
                    "aapl": [{"Date": "2026-01-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0}],
                    "AAPL": [{"Date": "2026-01-02", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 200.0, "Fee": 0.0}],
                    "   ": [{"Date": "BAD", "Action": "INVALID", "Quantity": -1.0}],
                },
            }
        )
        self.assertTrue(any("duplicate ticker keys" in e for e in errs_dup))
        self.assertTrue(any("empty/whitespace" in e for e in errs_dup))
        merged_norm = normalize_store_data(
            {
                "schema_version": 2,
                "transactions": {
                    "aapl": [{"Date": "2026-01-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0}],
                    "AAPL": [{"Date": "2026-01-02", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 200.0, "Fee": 0.0}],
                },
            }
        )
        self.assertEqual(len(merged_norm["transactions"]["AAPL"]), 2)

        # #29-3: CSV Total_Cost does NOT double-count Fee and does NOT overwrite Gross_Amount
        p1, w1 = parse_csv_transactions("Date,Ticker,Action,Quantity,Total_Cost,Fee\n2026-01-10,GRID,BUY,1,101.50,1.50\n")
        p2, w2 = parse_csv_transactions("Date,Ticker,Action,Quantity,Gross_Amount,Total_Cost,Fee\n2026-01-10,GRID,BUY,1,100.00,101.50,1.50\n")
        p3, w3 = parse_csv_transactions("Date,Ticker,Action,Quantity,Total_Cost,Fee,Currency,FX_Rate\n2026-01-10,ASELS.IS,BUY,1,1010.00,10.00,TRY,40.0\n")
        self.assertEqual(w1, [])
        self.assertEqual(w2, [])
        self.assertEqual(w3, [])
        self.assertAlmostEqual(run_accounting_engine(p1)["GRID"][0]["Total_Cost"], 101.5, places=4)
        self.assertAlmostEqual(run_accounting_engine(p2)["GRID"][0]["Total_Cost"], 101.5, places=4)
        self.assertAlmostEqual(p3["ASELS.IS"][0]["TRY_Amount"], 1000.0, places=2)

        # #29-4: mixed $ and TRY markers skipped with warning
        p_mix, w_mix = parse_csv_transactions(
            "Date,Ticker,Action,Quantity,Gross_Amount,Fee\n2026-01-10,GRID,BUY,1,$100,50 TRY\n",
            default_fx_rate=40.0,
        )
        self.assertEqual(p_mix, {})
        self.assertTrue(any("Mixed USD and TRY" in w for w in w_mix))

        # #29-7: TRY-inferred SELL accepts negative TRY_Amount; update_cash_entry strips Date
        p_sell, w_sell = parse_csv_transactions(
            "Date,Ticker,Action,Quantity,TRY_Amount,FX_Rate\n2026-01-10,ASELS.IS,SELL,5,-1500.00,45.0\n"
        )
        self.assertEqual(w_sell, [])
        self.assertAlmostEqual(p_sell["ASELS.IS"][0]["TRY_Amount"], 1500.0, places=2)
        cl_upd, ce_upd = update_cash_entry(
            [{"Date": "2026-01-01", "Type": "DEPOSIT", "Currency": "USD", "Amount": 100.0}],
            0,
            {"Date": " 2026-01-02 ", "Type": "DEPOSIT", "Currency": "USD", "Amount": 150.0},
        )
        self.assertEqual(ce_upd, [])
        self.assertEqual(cl_upd[0]["Date"], "2026-01-02")

        # #29-5: manual price override preserves custom/USD_NEMA/TEFAS overrides and rejects non-positive price
        st_ov = {
            "asset_overrides": {
                "GRID": {"name": "Custom GRID", "short": "GRID", "asset_class": "US ETF", "native_currency": "USD", "is_manual": False},
                "IOG": {"name": "IOG Fund", "short": "IOG", "asset_class": "TEFAS Fund", "native_currency": "TRY", "is_manual": True},
                "USD_NEMA": {"name": "Cash Yield", "short": "USD_NEMA", "asset_class": "Cash Yield", "native_currency": "MULTI"},
            },
            "manual_prices": {},
        }
        set_manual_price_override(st_ov, "GRID", 0.0, "USD", mark_manual=True)
        self.assertNotIn("GRID", st_ov["manual_prices"])
        set_manual_price_override(st_ov, "GRID", 150.0, "USD", mark_manual=False)
        remove_manual_price_override(st_ov, "GRID")
        self.assertEqual(st_ov["asset_overrides"]["GRID"]["name"], "Custom GRID")
        set_manual_price_override(st_ov, "IOG", 12.5, "TRY", mark_manual=False)
        self.assertTrue(st_ov["asset_overrides"]["IOG"]["is_manual"])
        remove_manual_price_override(st_ov, "IOG")
        self.assertTrue(st_ov["asset_overrides"]["IOG"]["is_manual"])
        set_manual_price_override(st_ov, "USD_NEMA", 1.0, "USD", mark_manual=False)
        remove_manual_price_override(st_ov, "USD_NEMA")
        self.assertIn("USD_NEMA", st_ov["asset_overrides"])

    def test_market_data_and_canli_try_daily_pnl_fixes(self):
        import canli as canli_mod
        from core.market_hours import get_exchange_today
        import services.market_data as md

        today_priv = get_exchange_today("PRIV").strftime("%Y-%m-%d")
        today_tr = get_exchange_today("ASELS.IS").strftime("%Y-%m-%d")
        idx = pd.date_range("2026-12-18", periods=5, freq="B")
        fx_flat = pd.DataFrame({"Close": [40.0] * 5}, index=idx)
        fx_move = pd.DataFrame({"Close": [40.0, 40.0, 40.0, 40.0, 44.0]}, index=idx)
        asels = pd.DataFrame({"Close": [100.0, 100.0, 100.0, 100.0, 105.0]}, index=idx)
        batch_flat = pd.concat({"USDTRY=X": fx_flat, "GC=F": fx_flat, "^GSPC": fx_flat, "XU100.IS": fx_flat}, axis=1)
        batch_move = pd.concat({"USDTRY=X": fx_move, "GC=F": fx_move, "^GSPC": fx_move, "XU100.IS": fx_move, "ASELS.IS": asels}, axis=1)

        ov = {"PRIV": {"asset_class": "Other", "native_currency": "USD", "is_manual": True}}
        # #30-1: Open avg-cost fallback uses prev_cost_usd / prev_qty on same-day BUY & FIFO partial SELL
        p_buy = run_accounting_engine({"PRIV": [{"Date": "2026-01-10", "Action": "BUY", "Quantity": 10, "Gross_Amount": 1000, "Fee": 0}, {"Date": today_priv, "Action": "BUY", "Quantity": 10, "Gross_Amount": 1200, "Fee": 0}]}, method="WAC")
        p_fifo = run_accounting_engine({"PRIV": [{"Date": "2026-01-10", "Action": "BUY", "Quantity": 5, "Gross_Amount": 500, "Fee": 0}, {"Date": "2026-02-10", "Action": "BUY", "Quantity": 5, "Gross_Amount": 750, "Fee": 0}, {"Date": today_priv, "Action": "SELL", "Quantity": 5, "Gross_Proceeds": 600, "Fee": 0}]}, method="FIFO")
        # #30-2: Closed zero-cost unquoted guard applies in TRY mode
        p_grant = run_accounting_engine({"GRANT": [{"Date": "2026-01-10", "Action": "BUY", "Quantity": 10, "Gross_Amount": 0.0, "Fee": 0}, {"Date": today_priv, "Action": "SELL", "Quantity": 10, "Gross_Proceeds": 100.0, "Fee": 0}]})
        md.fetch_portfolio_data.clear()
        with patch.object(md.yf, "download", return_value=batch_flat):
            r_buy, _, _, _ = md.fetch_portfolio_data(p_buy, asset_overrides=ov, cache_nonce=1301)
            r_fifo, _, _, _ = md.fetch_portfolio_data(p_fifo, asset_overrides=ov, cache_nonce=1302)
            r_grant, _, _, _ = md.fetch_portfolio_data(p_grant, asset_overrides={"GRANT": {"asset_class": "Other", "native_currency": "USD", "is_manual": True}}, cache_nonce=1303)
        self.assertAlmostEqual(r_buy[0]["Daily P/L"], 0.0, places=4)
        self.assertEqual(r_buy[0]["Daily Change (%)"], 0.0)
        self.assertAlmostEqual(r_fifo[0]["Daily P/L"], 100.0, places=4)
        self.assertEqual(r_fifo[0]["Daily Change (%)"], 0.0)
        df_grant_try = canli_mod._build_display_df(r_grant, fx_mult=40.0, prev_fx_mult=40.0)
        self.assertAlmostEqual(float(df_grant_try.loc[0, "Daily P/L"]), 0.0, places=4)

        # #30-3: TRY-mode Daily P/L uses exact recorded TRY_Amount from portfolio_transactions_try
        raw_tr = {"ASELS.IS": [{"Date": today_tr, "Action": "BUY", "Quantity": 10, "Gross_Amount": 25.0, "Fee": 0, "TRY_Amount": 1000.0}]}
        proc_tr = run_accounting_engine(raw_tr)
        proc_tr_try = run_try_accounting_engine(raw_tr, fx_rates={today_tr: 40.0}, fallback_fx=44.0)
        md.fetch_portfolio_data.clear()
        with patch.object(md.yf, "download", return_value=batch_move), patch.object(md, "is_market_active_for_ticker", return_value=False):
            r_tr, _, _, _ = md.fetch_portfolio_data(proc_tr, cache_nonce=1304)
        df_tr = canli_mod._build_display_df(r_tr, fx_mult=44.0, portfolio_transactions_try=proc_tr_try, prev_fx_mult=40.0)
        self.assertAlmostEqual(float(df_tr.loc[0, "Unrealized P/L"]), 50.0, places=2)
        self.assertAlmostEqual(float(df_tr.loc[0, "Daily P/L"]), 50.0, places=2)

        # #30-4: Empty/None currency in unnormalized manual_prices falls back to native_ccy
        idx2 = pd.to_datetime(["2026-12-21", "2026-12-22"])
        fx2 = pd.DataFrame({"Close": [40.0, 40.0]}, index=idx2)
        asels2 = pd.DataFrame({"Close": [200.0, 200.0]}, index=idx2)
        batch2 = pd.concat({"USDTRY=X": fx2, "GC=F": fx2, "^GSPC": fx2, "XU100.IS": fx2, "ASELS.IS": asels2}, axis=1)
        p_c = run_accounting_engine({"ASELS.IS": [{"Date": "2026-12-21", "Action": "BUY", "Quantity": 10, "Gross_Amount": 50, "Fee": 0}, {"Date": today_tr, "Action": "SELL", "Quantity": 10, "Gross_Proceeds": 55, "Fee": 0}]})
        p_o = run_accounting_engine({"ASELS.IS": [{"Date": "2026-12-21", "Action": "BUY", "Quantity": 10, "Gross_Amount": 50, "Fee": 0}]})
        md.fetch_portfolio_data.clear()
        md.fetch_historical_chart_data.clear()
        with patch.object(md.yf, "download", return_value=batch2):
            rc, _, _, _ = md.fetch_portfolio_data(p_c, manual_prices={"ASELS.IS": {"price": 200.0, "currency": ""}}, cache_nonce=1305)
            df_h = md.fetch_historical_chart_data(p_o, manual_prices={"ASELS.IS": {"price": 200.0, "currency": None}}, cache_nonce=1306)
        self.assertAlmostEqual(rc[0]["_prev_price_usd"], 5.0, places=4)
        self.assertAlmostEqual(float(df_h["Active_Value"].iloc[-1]), 50.0, places=4)

    def test_ui_apptest_all_phase13_fixes(self):
        import pyarrow as pa
        import pyarrow.ipc as pa_ipc
        from streamlit.testing.v1 import AppTest
        import ui.tabs.simulator_tab as sim_tab_mod
        import ui.tabs.technical_tab as ta_tab_mod

        def _decode_styler_display_values(df_elem):
            raw = df_elem.proto.arrow_data.styler.display_values
            reader = pa_ipc.open_stream(pa.py_buffer(raw))
            tbl = reader.read_all()
            return tbl.to_pandas()

        # #28-1: cash_rebalance_tab handles target_allocation > 100.0 defensively without crashing
        def _run_cash_reb():
            import pandas as pd
            from ui.tabs.cash_rebalance_tab import render_cash_rebalance_tab
            store = {"cash_ledger": [], "target_allocation": {"US ETF": 120.0, "Cash": 10.0}}
            df_p = pd.DataFrame([{"Ticker": "QQQ", "Asset": "QQQ", "Asset Class": "US ETF", "Status": "OPEN", "Current Value": 1000.0}])
            render_cash_rebalance_tab(df_p, store, 1.0, 40.0, "$", False, "DEMO", 0)

        at_reb = AppTest.from_function(_run_cash_reb).run(timeout=15)
        self.assertFalse(at_reb.exception, msg=str(at_reb.exception))
        us_etf_w = next(n for n in at_reb.number_input if "US ETF (%)" in n.label)
        self.assertEqual(float(us_etf_w.value), 100.0)

        # #28-2: technical_tab routes watchlist-only TEFAS funds (e.g. MAC) with is_tefas=True
        calls_ta = []

        def _fake_ta_hist(tkr, period, cache_nonce=0, is_tefas=False):
            calls_ta.append(("hist", tkr, is_tefas))
            idx = pd.date_range("2026-01-01", periods=30, freq="B")
            return pd.DataFrame({"Open": 10.0, "High": 11.0, "Low": 9.5, "Close": 10.5, "Volume": 100.0}, index=idx)

        def _fake_fund(tkr, cache_nonce=0, is_tefas=False):
            calls_ta.append(("fund", tkr, is_tefas))
            return {"currency": "TRY" if is_tefas else "USD", "sector": "Fund" if is_tefas else "Real Estate"}

        def _run_ta_wl():
            import pandas as pd
            import ui.tabs.technical_tab as ta
            txs = {}
            wl = [{"ticker": "MAC", "name": "Marmara Capital Fund", "asset_class": "TEFAS Fund"}]
            ta.render_technical_tab(txs, pd.DataFrame(), 1.0, 40.0, "$", False, watchlist_items=wl, asset_metadata={})

        with patch.object(ta_tab_mod, "fetch_ta_history", side_effect=_fake_ta_hist), patch.object(ta_tab_mod, "fetch_instrument_fundamentals", side_effect=_fake_fund):
            at_ta = AppTest.from_function(_run_ta_wl).run(timeout=15)
        self.assertFalse(at_ta.exception, msg=str(at_ta.exception))
        self.assertIn(("hist", "MAC", True), calls_ta)
        self.assertIn(("fund", "MAC", True), calls_ta)

        # #28-6: ledger_tab and technical_tab display 5e-7 micro-quantity as "0.0000005"
        def _run_micro_tables():
            import pandas as pd
            import ui.tabs.ledger_tab as lt
            import ui.tabs.technical_tab as ta
            txs = {"BTC-USD": [{"Date": "2026-01-01", "Action": "BUY", "Quantity": 5e-7, "Total_Cost": 0.05, "Running_Avg_Cost": 100000.0, "Realized_Profit": 0.0, "Dividend": 0.0, "Fee": 0.0, "Note": "micro"}]}
            store = {"transactions": txs, "cash_ledger": []}
            lt.render_ledger_tab(txs, store, pd.DataFrame(), {"total_cash_usd": 0.0, "total_cash_try": 0.0}, fx_multiplier=1.0, usd_try_rate=40.0, curr_symbol="$", cost_method="WAC", privacy_mode=False)
            df_btc = pd.DataFrame(
                [
                    {
                        "Ticker": "BTC-USD",
                        "Status": "OPEN",
                        "Quantity": 5e-7,
                        "Avg. Cost": 100000.0,
                        "Current Price": 100000.0,
                        "Total Cost": 0.05,
                        "Current Value": 0.05,
                        "Unrealized P/L": 0.0,
                        "Unrealized P/L (%)": 0.0,
                    }
                ]
            )
            ta.render_technical_tab(txs, df_btc, 1.0, 40.0, "$", False, asset_metadata={"BTC-USD": {"name": "Bitcoin", "asset_class": "Crypto", "native_currency": "USD", "is_manual": False}})

        with patch.object(ta_tab_mod, "fetch_ta_history", side_effect=_fake_ta_hist), patch.object(ta_tab_mod, "fetch_instrument_fundamentals", side_effect=_fake_fund):
            at_micro = AppTest.from_function(_run_micro_tables).run(timeout=15)
        self.assertFalse(at_micro.exception, msg=str(at_micro.exception))
        self.assertEqual(len(at_micro.error), 0, msg=str([e.value for e in at_micro.error]))
        decoded_dfs = [_decode_styler_display_values(d) for d in at_micro.dataframe if d.proto.arrow_data.styler.display_values]
        self.assertTrue(len(decoded_dfs) >= 2, msg=f"Expected >=2 styled tables, got {len(decoded_dfs)}")
        for df_d in decoded_dfs:
            self.assertIn("0.0000005", str(df_d.values), msg=str(df_d.to_dict()))

        # #28-5: tax_passive_tab aggregates & chronologically sorts monthly passive income flow
        def _run_tax_passive():
            from ui.tabs.tax_passive_tab import render_tax_passive_tab
            txs = {
                "QQQ": [
                    {"Date": "2026-03-10", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 5.0, "Fee": 0.0},
                    {"Date": "2026-04-10", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 10.0, "Fee": 0.0},
                ],
                "USD_NEMA": [
                    {"Date": "2026-01-10", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 20.0, "Fee": 0.0},
                    {"Date": "2026-03-20", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 15.0, "Fee": 0.0},
                ],
            }
            render_tax_passive_tab(txs, txs, "WAC", 50.0, 1.0, "$", False)

        captured_bar = []
        import plotly.express as _px
        orig_bar = _px.bar

        def _spy_bar(df_in, *args, **kwargs):
            captured_bar.append((df_in.copy(), dict(kwargs)))
            return orig_bar(df_in, *args, **kwargs)

        with patch.object(_px, "bar", side_effect=_spy_bar):
            at_pas = AppTest.from_function(_run_tax_passive).run(timeout=15)
        self.assertFalse(at_pas.exception, msg=str(at_pas.exception))
        bar_df, bar_kw = captured_bar[0]
        self.assertEqual(bar_df["Month"].tolist(), ["2026-01", "2026-03", "2026-04"])
        self.assertEqual(bar_df["Display_Amount"].tolist(), [20.0, 20.0, 10.0])
        self.assertEqual(bar_kw.get("category_orders"), {"Month": ["2026-01", "2026-03", "2026-04"]})

        # #28-3, #28-4, #28-7, #28-8: simulator_tab AppTest checks
        def _run_sim_add_nema_and_oversell():
            import pandas as pd
            import streamlit as st
            import ui.tabs.simulator_tab as sim
            from core.accounting import run_accounting_engine
            if "store_s13" not in st.session_state:
                st.session_state["store_s13"] = {
                    "transactions": {
                        "USD_NEMA": [{"Date": "2026-01-01", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 1.0, "Fee": 0.0}],
                        "QQQ": [
                            {"Date": "2026-01-01", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 1000.0, "Fee": 0.0},
                            {"Date": "2026-06-01", "Action": "SELL", "Quantity": 10.0, "Gross_Proceeds": 1100.0, "Fee": 0.0},
                        ],
                    },
                    "cash_ledger": [],
                    "asset_overrides": {
                        "USD_NEMA": {"name": "YIELD • Cash Yield", "short": "NEMA", "asset_class": "Cash Yield", "native_currency": "MULTI", "is_manual": True},
                    },
                }
            store = st.session_state["store_s13"]
            proc = run_accounting_engine(store["transactions"])
            sim._render_add_trade_view(proc, store, pd.DataFrame(), 1.0, "WAC", False, "DEMO", 0, 40.0, {}, {"USD_NEMA": "Cash Yield", "QQQ": "QQQ"})

        with patch.object(sim_tab_mod, "persist_workspace_store", return_value=(True, "ok")):
            at_s13 = AppTest.from_function(_run_sim_add_nema_and_oversell).run(timeout=15)
            self.assertFalse(at_s13.exception, msg=str(at_s13.exception))
            # Check micro-qty floor 1e-8 on BUY
            buy_qty_inp = next(n for n in at_s13.number_input if "Shares / Units" in n.label)
            self.assertEqual(float(buy_qty_inp.min), 1e-8)
            # Check DRIP floor 1e-8
            act_r = next(r for r in at_s13.radio if "Order Type" in r.label)
            act_r.set_value("Dividend Reinvestment (DRIP)").run(timeout=15)
            drip_qty_inp = next(n for n in at_s13.number_input if "Reinvested Shares Added" in n.label)
            self.assertEqual(float(drip_qty_inp.min), 1e-8)
            # Check backdated SELL preview shows downstream Oversell_Warning
            at_s13.selectbox[0].set_value("QQQ").run(timeout=15)
            act_r = next(r for r in at_s13.radio if "Order Type" in r.label)
            act_r.set_value("Partial / Full Sell (SELL)").run(timeout=15)
            dt_inp = next(d for d in at_s13.date_input if "Date" in d.label)
            dt_inp.set_value(date(2026, 3, 1)).run(timeout=15)
            self.assertTrue(len(at_s13.error) >= 1)
            # Check + ADD NEW ASSET -> USD_NEMA preserves asset_overrides
            at_s13.selectbox[0].set_value("+ ADD NEW ASSET").run(timeout=15)
            sym_inp = next(t for t in at_s13.text_input if "Symbol" in t.label)
            sym_inp.set_value("USD_NEMA").run(timeout=15)
            act_r = next(r for r in at_s13.radio if "Order Type" in r.label)
            act_r.set_value("Cash Dividend / Yield (DIVIDEND)").run(timeout=15)
            add_btn = next(b for b in at_s13.button if "Add Trade Directly" in b.label)
            add_btn.click().run(timeout=15)
            nema_ov = at_s13.session_state["store_s13"]["asset_overrides"]["USD_NEMA"]
            self.assertEqual(nema_ov["asset_class"], "Cash Yield")
            self.assertEqual(nema_ov["native_currency"], "MULTI")
            self.assertEqual(nema_ov["short"], "NEMA")

        # #28-4: Editing a TRY trade to SPLIT does not leak stale TRY_Amount
        def _run_sim_edit_split():
            import streamlit as st
            import ui.tabs.simulator_tab as sim
            if "store_ed13" not in st.session_state:
                st.session_state["store_ed13"] = {
                    "transactions": {
                        "THYAO.IS": [
                            {"Date": "2026-01-01", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 50.0, "Fee": 0.0, "TRY_Amount": 2000.0},
                            {"Date": "2026-02-01", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 50.0, "Fee": 0.0, "TRY_Amount": 2000.0},
                        ],
                    },
                    "cash_ledger": [],
                }
            sim._render_edit_delete_trade_view(st.session_state["store_ed13"], False, "DEMO", 0, {"THYAO.IS": "THYAO"}, usd_try_rate=40.0)

        with patch.object(sim_tab_mod, "persist_workspace_store", return_value=(True, "ok")):
            at_ed13 = AppTest.from_function(_run_sim_edit_split).run(timeout=15)
            ed_qty_inp = next(n for n in at_ed13.number_input if "Quantity / Units" in n.label)
            self.assertEqual(float(ed_qty_inp.min), 1e-8)
            ed_act = next(s for s in at_ed13.selectbox if s.label == "Transaction Action")
            ed_act.set_value("SPLIT").run(timeout=15)
            save_btn = next(b for b in at_ed13.button if "Save Transaction Edit" in b.label)
            save_btn.click().run(timeout=15)
            self.assertFalse(at_ed13.exception, msg=str(at_ed13.exception))
            self.assertEqual(len(at_ed13.error), 0, msg=str([e.value for e in at_ed13.error]))
            saved_tx = at_ed13.session_state["store_ed13"]["transactions"]["THYAO.IS"][1]
            self.assertEqual(saved_tx["Action"], "SPLIT")
            self.assertNotIn("TRY_Amount", saved_tx)

        # #28-9: performance_tab safe on all-NaN profit_series and deduplicates same-day dual SELL labels
        def _run_perf_edge():
            import pandas as pd
            import numpy as np
            from ui.tabs.performance_tab import render_performance_tab
            from core.analytics import compute_trade_scorecard, compute_twr_and_risk
            idx = pd.date_range("2026-01-01", periods=5, freq="B")
            df_h = pd.DataFrame({"Active_Value": [100.0] * 5, "Active_Cost": [100.0] * 5, "Total_Net_Profit": [np.nan] * 5}, index=idx)
            txs = {
                "QQQ": [
                    {"Date": "2026-01-01", "Action": "BUY", "Quantity": 10.0, "Total_Cost": 1000.0, "Realized_Profit": 0.0, "Running_Qty": 10.0, "Seq": 1},
                    {"Date": "2026-02-01", "Action": "SELL", "Quantity": -5.0, "Total_Cost": -500.0, "Realized_Profit": 50.0, "Sell_Ratio_Pct": 50.0, "Running_Qty": 5.0, "Seq": 1},
                    {"Date": "2026-02-01", "Action": "SELL", "Quantity": -5.0, "Total_Cost": -500.0, "Realized_Profit": 75.0, "Sell_Ratio_Pct": 100.0, "Running_Qty": 0.0, "Seq": 2},
                ]
            }
            sc = compute_trade_scorecard(txs, {"QQQ": "QQQ"})
            twr = compute_twr_and_risk(df_h, txs, currency_mode="USD")
            bundle = {"df_history": df_h, "twr_res": twr, "xirr_pct": 0.0, "scorecard": sc}
            render_performance_tab(txs, pd.DataFrame(), "None", 1.0, "$", False, analytics_bundle=bundle, asset_metadata={"QQQ": {"short": "QQQ", "name": "QQQ"}})

        import plotly.graph_objects as _go
        captured_bars = []
        orig_go_bar = _go.Bar

        def _spy_go_bar(*args, **kwargs):
            captured_bars.append(dict(kwargs))
            return orig_go_bar(*args, **kwargs)

        with patch.object(_go, "Bar", side_effect=_spy_go_bar):
            at_pf = AppTest.from_function(_run_perf_edge).run(timeout=15)
        self.assertFalse(at_pf.exception, msg=str(at_pf.exception))
        sc_x = list(captured_bars[0]["x"])
        self.assertEqual(len(sc_x), 2)
        self.assertEqual(len(set(sc_x)), 2)


class Phase14MathAndAccountingAuditFixesTest(unittest.TestCase):
    def test_try_twr_flow_weighted_fallback_native_path_and_obs_per_year(self):
        # 1. Fallback FX-weighted TRY path preserves negative sign on large same-day inflow
        idx = pd.to_datetime(["2026-01-01", "2026-01-02"])
        txs = {
            "QQQ": [
                {"Date": "2026-01-01", "Action": "BUY", "Quantity": 1.0, "Total_Cost": 100.0, "Running_Qty": 1.0, "Running_Cost": 100.0},
                {"Date": "2026-01-02", "Action": "BUY", "Quantity": 105.2631579, "Total_Cost": 10000.0, "Running_Qty": 106.2631579, "Running_Cost": 10100.0},
            ]
        }
        df_hist = pd.DataFrame(
            {
                "Active_Value": [100.0, 10095.0],
                "Active_Cost": [100.0, 10100.0],
                "Total_Net_Profit": [0.0, -5.0],
                "USDTRY": [40.0, 42.0],
            },
            index=idx,
        )
        res_try_fb = compute_twr_and_risk(df_hist, txs, currency_mode="TRY")
        self.assertLess(res_try_fb["metrics"]["twr_total_pct"], 0.0)
        self.assertAlmostEqual(
            res_try_fb["metrics"]["twr_total_pct"], (-10.0 / 424000.0) * 100.0, places=4
        )

        # 2. Native TRY path uses portfolio_transactions_try + Total_Net_Profit_TRY directly
        df_hist_native = df_hist.copy()
        df_hist_native["Active_Value_TRY"] = [4000.0, 423990.0]
        df_hist_native["Active_Cost_TRY"] = [4000.0, 424000.0]
        df_hist_native["Total_Net_Profit_TRY"] = [0.0, -10.0]
        txs_try = run_try_accounting_engine(
            txs, method="WAC", fx_rates={"2026-01-01": 40.0, "2026-01-02": 42.0}
        )
        res_try_nat = compute_twr_and_risk(
            df_hist_native, txs, currency_mode="TRY", portfolio_transactions_try=txs_try
        )
        self.assertAlmostEqual(
            res_try_nat["metrics"]["twr_total_pct"], (-10.0 / 424000.0) * 100.0, places=4
        )

        # 3. 7-day calendar series allows obs_per_year > 261 (up to 365.25)
        idx_crypto = pd.date_range("2025-01-01", periods=366, freq="D")
        vals = [100.0 * (1.01 if i % 2 == 0 else 0.99) for i in range(len(idx_crypto))]
        df_c = pd.DataFrame(
            {
                "Active_Value": vals,
                "Active_Cost": [100.0] * len(idx_crypto),
                "Total_Net_Profit": [v - 100.0 for v in vals],
            },
            index=idx_crypto,
        )
        tx_c = run_accounting_engine(
            {"BTC-USD": [{"Date": "2025-01-01", "Action": "BUY", "Quantity": 1.0, "Gross_Amount": 100.0, "Fee": 0.0}]}
        )
        import numpy as np

        daily_r = np.diff(np.array(vals)) / np.array(vals)[:-1]
        r_full = np.concatenate([[0.0], daily_r])
        expected_vol_365 = float(np.std(r_full, ddof=1) * np.sqrt(365.25) * 100.0)
        expected_vol_261 = float(np.std(r_full, ddof=1) * np.sqrt(261.0) * 100.0)
        res_c = compute_twr_and_risk(df_c, tx_c, currency_mode="USD")
        self.assertGreater(res_c["metrics"]["ann_vol_pct"], expected_vol_261 * 1.1)
        self.assertAlmostEqual(res_c["metrics"]["ann_vol_pct"], expected_vol_365, delta=1.5)

    def test_try_avg_cost_fallback_zero_phantom_profit_and_daily_pnl(self):
        import canli as canli_mod

        raw_try = {
            "TLY": [
                {"Date": "2025-01-10", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 100.0, "Fee": 0.0, "TRY_Amount": 3500.0}
            ]
        }
        proc_try = run_try_accounting_engine(raw_try, fx_rates={"2025-01-10": 35.0}, fallback_fx=46.85)
        rows = [
            {
                "Ticker": "TLY",
                "Asset": "TLY Fund",
                "Asset Class": "TEFAS Fund",
                "Status": "OPEN",
                "Weight (%)": 100.0,
                "Quantity": 10.0,
                "Avg. Cost": 10.0,
                "Current Price": 10.0,
                "Daily Change (%)": 0.0,
                "Daily P/L": 0.0,
                "_prev_price_usd": 10.0,
                "_prev_qty": 10.0,
                "_today_buys_usd": 0.0,
                "_today_sells_usd": 0.0,
                "_today_divs_usd": 0.0,
                "_daily_base_usd": 100.0,
                "_has_same_day_activity": False,
                "_is_avg_cost_fallback": True,
                "_exchange_today": "2026-12-25",
                "Total Cost": 100.0,
                "Current Value": 100.0,
                "Unrealized P/L": 0.0,
                "Unrealized P/L (%)": 0.0,
                "Realized P/L": 0.0,
                "Dividends": 0.0,
                "Fees & Tax": 0.0,
                "Total Net Return": 0.0,
                "Total ROI (%)": 0.0,
                "52W Low": None,
                "52W High": None,
                "52W Pos (%)": None,
                "Sparkline": None,
            }
        ]
        df_disp = canli_mod._build_display_df(
            rows, fx_mult=46.85, portfolio_transactions_try=proc_try, prev_fx_mult=45.0
        )
        self.assertAlmostEqual(float(df_disp.loc[0, "Current Value"]), 3500.0, places=2)
        self.assertAlmostEqual(float(df_disp.loc[0, "Unrealized P/L"]), 0.0, places=4)
        self.assertAlmostEqual(float(df_disp.loc[0, "Unrealized P/L (%)"]), 0.0, places=4)
        self.assertAlmostEqual(float(df_disp.loc[0, "Daily P/L"]), 0.0, places=4)
        self.assertAlmostEqual(float(df_disp.loc[0, "Daily Change (%)"]), 0.0, places=4)
        self.assertAlmostEqual(float(df_disp.loc[0, "Weight (%)"]), 100.0, places=4)

    def test_csv_decimal_comma_tefas_num_and_fee_dedup(self):
        # 1. Turkish semicolon CSV with 3-decimal numbers does NOT blow up 1000x
        csv_tr = (
            "Tarih;Sembol;Islem;Adet;Para_Birimi;Kur;Tutar;Komisyon\n"
            "2026-01-10;ASELS.IS;ALIM;1,250;TRY;46,850;1000,00;1,500\n"
        )
        parsed_tr, warns_tr = parse_csv_transactions(csv_tr)
        self.assertEqual(warns_tr, [])
        tx_tr = parsed_tr["ASELS.IS"][0]
        self.assertAlmostEqual(tx_tr["Quantity"], 1.25, places=6)
        self.assertAlmostEqual(tx_tr["TRY_Amount"], 1000.0, places=2)
        self.assertAlmostEqual(tx_tr["Fee_TRY"], 1.5, places=4)
        self.assertAlmostEqual(tx_tr["Gross_Amount"], round(1000.0 / 46.85, 4), places=4)

        # 2. TEFAS unit NAV/return parser does NOT blow up 3-decimal prices
        self.assertAlmostEqual(tefas_svc._parse_tefas_num("5.412", allow_thousands_dot=False), 5.412, places=6)
        self.assertAlmostEqual(tefas_svc._parse_tefas_num("1.234", allow_thousands_dot=False), 1.234, places=6)
        self.assertAlmostEqual(tefas_svc._parse_tefas_num("1.234.567", allow_thousands_dot=False), 1234567.0, places=2)
        self.assertAlmostEqual(tefas_svc._parse_tefas_num("1.234", allow_thousands_dot=True), 1234.0, places=2)

        # 3. TRY CSV row with identical Fee & Fee_TRY or FX-equivalent USD Fee & Fee_TRY does NOT double-count
        csv_same = (
            "Date,Ticker,Action,Quantity,Currency,FX_Rate,Gross_Amount,Fee,Fee_TRY\n"
            "2026-01-10,ASELS.IS,BUY,10,TRY,45.00,1350.00,19.50,19.50\n"
        )
        p_same, w_same = parse_csv_transactions(csv_same)
        self.assertEqual(w_same, [])
        self.assertAlmostEqual(p_same["ASELS.IS"][0]["Fee_TRY"], 19.5, places=2)

        csv_fx_eq = (
            "Date,Ticker,Action,Quantity,Currency,FX_Rate,Gross_Amount,Fee,Fee_TRY\n"
            "2026-01-10,ASELS.IS,BUY,10,TRY,45.00,1350.00,0.4333,19.50\n"
        )
        p_fx, w_fx = parse_csv_transactions(csv_fx_eq)
        self.assertEqual(w_fx, [])
        self.assertAlmostEqual(p_fx["ASELS.IS"][0]["Fee_TRY"], 19.5, places=2)

    def test_excel_fee_consistency_and_oversell_net_proceeds(self):
        # 1. Excel Executive Summary total fees matches Tax & Fees sheet even when Fee == 0, Fee_TRY > 0
        raw = {
            "CGCAM.IS": [
                {"Date": "2024-12-12", "Action": "BUY", "Quantity": 4.0, "Gross_Amount": 2.29, "Fee": 0.0, "Fee_TRY": 0.03, "Fee_Type": "BIST Commission & Tax", "TRY_Amount": 80.04},
                {"Date": "2024-12-30", "Action": "SELL", "Quantity": 4.0, "Gross_Proceeds": 3.26, "Fee": 0.0, "Fee_TRY": 0.18, "Fee_Type": "Instant Cash & Commission", "TRY_Amount": 114.0},
            ]
        }
        proc = run_accounting_engine(raw, method="WAC")
        df_dummy = pd.DataFrame(
            [{"Ticker": "CGCAM.IS", "Asset": "CGCAM", "Asset Class": "BIST Equity", "Status": "CLOSED", "Weight (%)": 0.0, "Quantity": 0.0, "Avg. Cost": 0.0, "Current Price": 0.0, "Daily Change (%)": 0.0, "Total Cost": 0.0, "Current Value": 0.0, "Unrealized P/L": 0.0, "Unrealized P/L (%)": 0.0, "Realized P/L": 0.97, "Dividends": 0.0, "Fees & Tax": 0.0, "Total Net Return": 0.97, "Total ROI (%)": 42.36}]
        )
        xls = generate_excel_report(df_dummy, proc, [], {"total_cash_usd": 0.0}, {}, None, {}, "$", 1.0, "WAC", 42.0)
        wb = load_workbook(io.BytesIO(xls))
        ws_sum = wb["Executive Summary"]
        ws_tax = wb["Tax & Fees"]
        sum_fee_str = next(
            row[1].value for row in ws_sum.iter_rows(min_row=2) if row[0].value == "Total Tax & Fees Paid"
        )
        sum_fee_val = abs(float(str(sum_fee_str).replace("$", "").replace(",", "")))
        sheet_fee_sum = sum(float(row[4].value) for row in ws_tax.iter_rows(min_row=2))
        self.assertAlmostEqual(sum_fee_val, sheet_fee_sum, places=2)
        self.assertGreater(sum_fee_val, 0.0)

        # 2. Oversell Net_Proceeds is 0.0 on zero balance and prorated on partial oversell
        ovs_zero = run_accounting_engine(
            {"Z": [{"Date": "2026-01-05", "Action": "SELL", "Quantity": 5.0, "Gross_Proceeds": 50.0, "Fee": 0.0}]}
        )["Z"][0]
        self.assertEqual(ovs_zero["Net_Proceeds"], 0.0)
        ovs_part = run_accounting_engine(
            {
                "P": [
                    {"Date": "2026-01-02", "Action": "BUY", "Quantity": 2.0, "Gross_Amount": 100.0, "Fee": 0.0},
                    {"Date": "2026-01-05", "Action": "SELL", "Quantity": 3.0, "Gross_Proceeds": 180.0, "Fee": 0.0},
                ]
            }
        )["P"][1]
        self.assertAlmostEqual(ovs_part["Net_Proceeds"], 120.0, places=4)
        self.assertAlmostEqual(ovs_part["Realized_Profit"], 20.0, places=4)

    def test_rebalance_on_target_zero_delta_undeployed_cash_and_fifo_holding_days(self):
        # 1. Full rebalance ON TARGET rows always have Trade Delta == 0.0
        reb = compute_rebalance_plan(
            {"US ETF": 50000.0, "BIST Equity": 50000.0},
            {"US ETF": 50.0, "BIST Equity": 50.0},
            new_cash_amount=1000.0,
            buy_only=False,
            drift_threshold_pct=1.0,
        )
        for r in reb["rows"]:
            if r["Action"] == "ON TARGET":
                self.assertEqual(r["Trade Delta"], 0.0)

        # 2. Buy-only undeployed cash reported with warning
        reb_bo = compute_rebalance_plan(
            {"US ETF": 5000.0, "BIST Equity": 2100.0, "Commodity": 2900.0},
            {"US ETF": 50.0, "BIST Equity": 20.0, "Commodity": 30.0},
            new_cash_amount=1000.0,
            buy_only=True,
            drift_threshold_pct=1.0,
        )
        self.assertGreater(reb_bo["undeployed_cash"], 0.0)
        self.assertIn("warning", reb_bo)

        # 3. FIFO scorecard tracks per-lot holding_days accurately
        fifo_txs = run_accounting_engine(
            {
                "AAPL": [
                    {"Date": "2025-01-01", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 1000.0, "Fee": 0.0},
                    {"Date": "2026-01-01", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 1500.0, "Fee": 0.0},
                    {"Date": "2026-01-02", "Action": "SELL", "Quantity": 10.0, "Gross_Proceeds": 1600.0, "Fee": 0.0},
                    {"Date": "2026-01-03", "Action": "SELL", "Quantity": 10.0, "Gross_Proceeds": 1650.0, "Fee": 0.0},
                ]
            },
            method="FIFO",
        )
        sc = compute_trade_scorecard(fifo_txs, {"AAPL": "AAPL"})
        self.assertEqual(sc["trades"][0]["holding_days"], 366)
        self.assertEqual(sc["trades"][1]["holding_days"], 2)

    def test_manual_try_history_no_phantom_fx_gain_and_sma_seeded_ema_macd(self):
        # 1. Unquoted TRY manual asset has flat Active_Value_TRY when USD/TRY rises
        idx = pd.date_range("2026-01-01", periods=5, freq="B")
        fx_rise = pd.DataFrame({"Close": [40.0, 42.0, 44.0, 46.0, 48.0]}, index=idx)
        batch_fx = pd.concat({"USDTRY=X": fx_rise}, axis=1)
        raw_m = {
            "MANTRY": [
                {"Date": "2026-01-01", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 25.0, "Fee": 0.0, "TRY_Amount": 1000.0}
            ]
        }
        proc_m = run_accounting_engine(raw_m)
        ov = {"MANTRY": {"asset_class": "Other", "native_currency": "TRY", "is_manual": True}}
        market_data_svc.fetch_historical_chart_data.clear()
        with patch.object(market_data_svc.yf, "download", return_value=batch_fx), patch.object(
            market_data_svc.yf, "Ticker", side_effect=RuntimeError("offline")
        ):
            df_h = market_data_svc.fetch_historical_chart_data(
                proc_m, asset_overrides=ov, cache_nonce=1401
            )
        sub_h = df_h.loc[idx]
        self.assertAlmostEqual(float(sub_h["Active_Value_TRY"].iloc[0]), 1000.0, places=2)
        self.assertAlmostEqual(float(sub_h["Active_Value_TRY"].iloc[-1]), 1000.0, places=2)
        self.assertAlmostEqual(float(sub_h["Total_Net_Profit_TRY"].iloc[-1]), 0.0, places=2)

        # 2. SMA-seeded EMA matches SMA exactly at bar window - 1; MACD identity holds
        s = pd.Series([float(i * i) for i in range(1, 60)])
        ema10 = compute_ema(s, 10)
        sma10 = compute_sma(s, 10)
        self.assertTrue(ema10.iloc[:9].isna().all())
        self.assertAlmostEqual(float(ema10.iloc[9]), float(sma10.iloc[9]), places=9)
        macd_l, sig_l, hist_l = compute_macd(s)
        valid = macd_l.notna() & sig_l.notna() & hist_l.notna()
        self.assertTrue(valid.any())
        self.assertLess(float((macd_l[valid] - sig_l[valid] - hist_l[valid]).abs().max()), 1e-9)

        # 3. RSI thresholds in timeseries_chart.html strictly use > / <
        html_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "ui", "templates", "timeseries_chart.html")
        with open(html_path, "r", encoding="utf-8") as fh:
            chart_html = fh.read()
        self.assertIn("if (val > (oscCfg.overbought || 70))", chart_html)
        self.assertIn("else if (val < (oscCfg.oversold || 30))", chart_html)


class Phase15AccountingMechanicsInvariantTest(unittest.TestCase):
    """Property-based, conservation, and cross-module parity tests for Phase 15 canonical accounting."""

    def test_randomized_multi_ticker_wac_fifo_usd_try_invariants(self):
        import random
        from datetime import date, timedelta
        from core.accounting import (
            QTY_ZERO_EPS,
            run_accounting_engine,
            run_try_accounting_engine,
            tx_buy_cost,
            tx_cash_dividend,
            tx_sell_net_proceeds,
            verify_ledger_invariants,
        )

        rng = random.Random(20261225)
        base_date = date(2023, 1, 2)
        fx_dates = [(base_date + timedelta(days=d)).strftime("%Y-%m-%d") for d in range(0, 750, 15)]
        fx_map = {ds: round(18.5 + i * 0.65 + rng.uniform(-0.3, 0.3), 4) for i, ds in enumerate(fx_dates)}

        for scenario in range(40):
            raw: dict[str, list[dict]] = {}
            for t_idx in range(3):
                tkr = f"SIM_{scenario}_{t_idx}"
                txs: list[dict] = []
                held = 0.0
                day_offset = rng.randint(0, 20)
                seq_counter = 0

                n_events = rng.randint(8, 18)
                for ev in range(n_events):
                    # Occasionally generate same-day Seq trades
                    if ev > 0 and rng.random() < 0.25:
                        seq_counter += 1
                    else:
                        day_offset += rng.randint(1, 28)
                        seq_counter = 1
                    ds = (base_date + timedelta(days=day_offset)).strftime("%Y-%m-%d")
                    fx_now = max(10.0, 18.5 + (day_offset / 15.0) * 0.65)
                    use_try_fields = rng.random() < 0.45

                    if held <= QTY_ZERO_EPS:
                        act = "BUY"
                    else:
                        act = rng.choices(
                            ["BUY", "SELL_PART", "SELL_FULL", "DRIP", "DIVIDEND", "SPLIT"],
                            weights=[30, 22, 12, 12, 14, 10],
                            k=1,
                        )[0]

                    if act == "BUY":
                        qty = round(rng.uniform(0.25, 25.0), 4)
                        px = round(rng.uniform(5.0, 320.0), 4)
                        gross = round(qty * px, 4)
                        fee = round(rng.choice([0.0, 0.5, 1.5, 2.25]), 4)
                        tx = {
                            "Date": ds,
                            "Action": "BUY",
                            "Quantity": qty,
                            "Gross_Amount": gross,
                            "Fee": fee,
                            "Seq": seq_counter,
                        }
                        if use_try_fields:
                            tx["TRY_Amount"] = round(gross * fx_now, 2)
                            tx["Fee_TRY"] = round(fee * fx_now, 2)
                        txs.append(tx)
                        held += qty

                    elif act == "SELL_PART":
                        frac = rng.uniform(0.15, 0.85)
                        qty = round(held * frac, 4)
                        if qty <= 1e-4:
                            continue
                        px = round(rng.uniform(4.0, 360.0), 4)
                        gross = round(qty * px, 4)
                        fee = round(min(gross * 0.05, rng.choice([0.0, 0.75, 1.5])), 4)
                        tx = {
                            "Date": ds,
                            "Action": "SELL",
                            "Quantity": qty,
                            "Gross_Proceeds": gross,
                            "Fee": fee,
                            "Seq": seq_counter,
                        }
                        if use_try_fields:
                            tx["TRY_Amount"] = round(gross * fx_now, 2)
                            tx["Fee_TRY"] = round(fee * fx_now, 2)
                        txs.append(tx)
                        held -= qty

                    elif act == "SELL_FULL":
                        qty = held
                        px = round(rng.uniform(4.0, 360.0), 4)
                        gross = round(qty * px, 4)
                        fee = round(min(gross * 0.05, rng.choice([0.0, 0.5, 1.5])), 4)
                        tx = {
                            "Date": ds,
                            "Action": "SELL",
                            "Quantity": qty,
                            "Gross_Proceeds": gross,
                            "Fee": fee,
                            "Seq": seq_counter,
                        }
                        if use_try_fields:
                            tx["TRY_Amount"] = round(gross * fx_now, 2)
                            tx["Fee_TRY"] = round(fee * fx_now, 2)
                        txs.append(tx)
                        held = 0.0

                    elif act == "DRIP":
                        qty = round(rng.uniform(0.05, 3.0), 4)
                        div = round(rng.uniform(5.0, 180.0), 4)
                        fee = round(min(div * 0.15, rng.choice([0.0, 0.4, 1.2])), 4)
                        tx = {
                            "Date": ds,
                            "Action": "DRIP",
                            "Quantity": qty,
                            "Dividend": div,
                            "Fee": fee,
                            "Seq": seq_counter,
                        }
                        if use_try_fields:
                            tx["TRY_Amount"] = round(div * fx_now, 2)
                            tx["Fee_TRY"] = round(fee * fx_now, 2)
                        txs.append(tx)
                        held += qty

                    elif act == "DIVIDEND":
                        div = round(rng.uniform(2.0, 150.0), 4)
                        fee = round(min(div * 0.25, rng.choice([0.0, div * 0.15])), 4)
                        tx = {
                            "Date": ds,
                            "Action": "DIVIDEND",
                            "Quantity": 0.0,
                            "Dividend": div,
                            "Fee": fee,
                            "Seq": seq_counter,
                        }
                        if use_try_fields:
                            tx["TRY_Amount"] = round(div * fx_now, 2)
                            tx["Fee_TRY"] = round(fee * fx_now, 2)
                        txs.append(tx)

                    elif act == "SPLIT":
                        ratio = rng.choice([0.25, 0.5, 1.5, 2.0, 3.0])
                        txs.append(
                            {
                                "Date": ds,
                                "Action": "SPLIT",
                                "Ratio": ratio,
                                "Seq": seq_counter,
                            }
                        )
                        held *= ratio

                raw[tkr] = txs

            wac_usd = run_accounting_engine(raw, method="WAC")
            fifo_usd = run_accounting_engine(raw, method="FIFO")
            wac_try = run_try_accounting_engine(raw, method="WAC", fx_rates=fx_map)
            fifo_try = run_try_accounting_engine(raw, method="FIFO", fx_rates=fx_map)

            for tag, proc in (
                ("WAC_USD", wac_usd),
                ("FIFO_USD", fifo_usd),
                ("WAC_TRY", wac_try),
                ("FIFO_TRY", fifo_try),
            ):
                violations = verify_ledger_invariants(proc)
                self.assertEqual(violations, [], f"Scenario {scenario} {tag}: {violations}")

            for tkr in raw:
                for ccy_tag, p_wac, p_fifo in (
                    ("USD", wac_usd[tkr], fifo_usd[tkr]),
                    ("TRY", wac_try[tkr], fifo_try[tkr]),
                ):
                    if p_wac[-1]["Running_Qty"] <= QTY_ZERO_EPS:
                        w_real = sum(r["Realized_Profit"] for r in p_wac)
                        f_real = sum(r["Realized_Profit"] for r in p_fifo)
                        tol = max(0.02, 0.002 * len(p_wac))
                        self.assertLessEqual(
                            abs(w_real - f_real),
                            tol,
                            f"{tkr} {ccy_tag} WAC({w_real}) != FIFO({f_real})",
                        )
                        sum_buy = sum(tx_buy_cost(r) for r in p_wac if r["Action"] == "BUY")
                        sum_sell_net = sum(tx_sell_net_proceeds(r) for r in p_wac if r["Action"] == "SELL")
                        sum_cash_div = sum(tx_cash_dividend(r) for r in p_wac if r["Action"] == "DIVIDEND")
                        sum_div_all = sum(r["Dividend"] for r in p_wac)
                        self.assertLessEqual(
                            abs((w_real + sum_div_all) - (sum_sell_net + sum_cash_div - sum_buy)),
                            tol,
                            f"{tkr} {ccy_tag} economic profit conservation mismatch",
                        )

    def test_demo_and_vault_ledgers_pass_all_invariants(self):
        import json
        from core.accounting import (
            run_accounting_engine,
            run_try_accounting_engine,
            verify_ledger_invariants,
        )
        from data.demo_data import build_demo_portfolio_store

        demo_raw = build_demo_portfolio_store()["transactions"]
        for method in ("WAC", "FIFO"):
            self.assertEqual(
                verify_ledger_invariants(run_accounting_engine(demo_raw, method=method)),
                [],
            )
            self.assertEqual(
                verify_ledger_invariants(
                    run_try_accounting_engine(demo_raw, method=method, fallback_fx=42.5)
                ),
                [],
            )

        vault_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
            "liveportfolio-vault",
            "data",
            "portfolio_data.json",
        )
        if os.path.exists(vault_path):
            with open(vault_path, "r", encoding="utf-8") as fh:
                vault_store = json.load(fh)
            vault_raw = vault_store.get("transactions") or {}
            self.assertTrue(vault_raw, "vault transactions should be non-empty")
            for method in ("WAC", "FIFO"):
                self.assertEqual(
                    verify_ledger_invariants(run_accounting_engine(vault_raw, method=method)),
                    [],
                )
                self.assertEqual(
                    verify_ledger_invariants(
                        run_try_accounting_engine(vault_raw, method=method, fallback_fx=42.5)
                    ),
                    [],
                )

    def test_fee_and_pre_fee_cross_module_parity_usd_and_try(self):
        import io
        from openpyxl import load_workbook
        from core.accounting import (
            compute_pre_fee_metrics,
            run_accounting_engine,
            run_try_accounting_engine,
        )
        from core.reports import _extract_fee_rows, generate_excel_report, generate_pdf_statement
        from ui.tabs.tax_passive_tab import build_fee_records

        raw = {
            "NVDA": [
                {"Date": "2025-01-10", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 1000.0, "Fee": 1.5, "Fee_Type": "US Brokerage Commission"},
                {"Date": "2025-02-10", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 10.0, "Fee": 2.0, "Fee_Type": "US Dividend Withholding Tax"},
            ],
            "ALTIN.IS": [
                {"Date": "2025-01-15", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 100.0, "Fee": 0.0, "Fee_TRY": 0.03, "Fee_Type": "BIST Fee", "TRY_Amount": 5000.0},
                {"Date": "2025-02-15", "Action": "BUY", "Quantity": 5.0, "Gross_Amount": 60.0, "Fee": 0.5, "Fee_TRY": 20.0, "Fee_Type": "Stopaj", "TRY_Amount": 3000.0},
            ],
        }
        fx_rate = 50.0
        proc_usd = run_accounting_engine(raw, method="WAC")
        proc_try = run_try_accounting_engine(raw, method="WAC", fallback_fx=fx_rate)
        df_dummy = pd.DataFrame(
            [
                {
                    "Ticker": "NVDA", "Asset": "Nvidia", "Asset Class": "US Stock", "Status": "OPEN",
                    "Weight (%)": 60.0, "Quantity": 10.0, "Avg. Cost": 100.15, "Current Price": 120.0,
                    "Daily Change (%)": 0.0, "Total Cost": 1001.5, "Current Value": 1200.0,
                    "Unrealized P/L": 198.5, "Unrealized P/L (%)": 19.82, "Realized P/L": 0.0,
                    "Dividends": 8.0, "Fees & Tax": 3.5, "Total Net Return": 206.5, "Total ROI (%)": 20.62,
                },
                {
                    "Ticker": "ALTIN.IS", "Asset": "Gold Cert", "Asset Class": "Gold", "Status": "OPEN",
                    "Weight (%)": 40.0, "Quantity": 15.0, "Avg. Cost": 10.7, "Current Price": 12.0,
                    "Daily Change (%)": 0.0, "Total Cost": 160.5, "Current Value": 180.0,
                    "Unrealized P/L": 19.5, "Unrealized P/L (%)": 12.15, "Realized P/L": 0.0,
                    "Dividends": 0.0, "Fees & Tax": 0.5, "Total Net Return": 19.5, "Total ROI (%)": 12.15,
                },
            ]
        )

        for is_try, sym, mult, disp_txs in (
            (False, "$", 1.0, proc_usd),
            (True, "₺", fx_rate, proc_try),
        ):
            tax_recs = build_fee_records(
                proc_usd, disp_txs, is_try_mode=is_try, fx_multiplier=mult, fallback_fx=fx_rate
            )
            rep_rows = _extract_fee_rows(
                proc_usd, mult, False, portfolio_transactions_try=proc_try if is_try else None,
                curr_symbol=sym, usd_try_rate=fx_rate,
            )
            sum_tax_tab = sum(r["Amount_Display"] for r in tax_recs)
            sum_reports = sum(r["Amount_Exact"] for r in rep_rows)
            self.assertAlmostEqual(sum_tax_tab, sum_reports, places=9)

            xlsx_bytes = generate_excel_report(
                df_dummy, proc_usd, [], {}, {}, None, {},
                sym, mult, "WAC", fx_rate, privacy_mode=False,
                portfolio_transactions_try=proc_try if is_try else None,
            )
            wb = load_workbook(io.BytesIO(xlsx_bytes), data_only=True)
            ws_sum = wb["Executive Summary"]
            fee_str = next(row[1] for row in ws_sum.iter_rows(values_only=True) if row[0] == "Total Tax & Fees Paid")
            ws_tax = wb["Tax & Fees"]
            sheet3_sum = sum(
                float(row[4]) for row in list(ws_tax.iter_rows(values_only=True))[1:] if row[4] is not None
            )
            expected_num = float(fee_str.replace(sym, "").replace("-", "").replace(",", ""))
            self.assertAlmostEqual(expected_num, sum_reports, places=2)
            self.assertAlmostEqual(sheet3_sum, sum_reports, places=2)

            deducted, gross_pre, drag_pct = compute_pre_fee_metrics(
                proc_usd, 226.0, is_try_mode=is_try, total_fees_display=sum_reports, fx_multiplier=mult
            )
            self.assertAlmostEqual(gross_pre - deducted, 226.0, places=9)
            self.assertGreaterEqual(drag_pct, 0.0)

            pdf_bytes = generate_pdf_statement(
                df_dummy, proc_usd, {}, {}, None, {},
                sym, mult, "WAC", fx_rate, privacy_mode=False,
                portfolio_transactions_try=proc_try if is_try else None,
            )
            self.assertTrue(pdf_bytes.startswith(b"%PDF"))

    def test_canonical_position_summary_and_display_df_parity(self):
        import canli
        from core.accounting import (
            clean_zero,
            compute_position_valuation,
            run_accounting_engine,
            run_try_accounting_engine,
            summarize_ticker_ledger,
        )

        raw = {
            "OPEN1": [
                {"Date": "2025-01-05", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 100.0, "Fee": 1.0, "TRY_Amount": 4000.0, "Fee_TRY": 40.0},
                {"Date": "2025-02-05", "Action": "DRIP", "Quantity": 1.0, "Dividend": 12.0, "Fee": 2.0, "TRY_Amount": 480.0, "Fee_TRY": 80.0},
            ],
            "CLOSED1": [
                {"Date": "2025-01-05", "Action": "BUY", "Quantity": 5.0, "Gross_Amount": 50.0, "Fee": 0.5, "TRY_Amount": 2000.0, "Fee_TRY": 20.0},
                {"Date": "2025-02-05", "Action": "SELL", "Quantity": 5.0, "Gross_Proceeds": 80.0, "Fee": 0.5, "TRY_Amount": 3200.0, "Fee_TRY": 20.0},
            ],
            "FALLBACK1": [
                {"Date": "2025-01-10", "Action": "BUY", "Quantity": 4.0, "Gross_Amount": 40.0, "Fee": 0.0, "TRY_Amount": 1600.0, "Fee_TRY": 0.0},
            ],
        }
        proc_try = run_try_accounting_engine(raw, method="WAC", fallback_fx=45.0)
        results_base = [
            {
                "Ticker": "OPEN1", "Asset": "Open Asset", "Asset Class": "US Stock", "Status": "OPEN",
                "Weight (%)": 70.0, "Quantity": 11.0, "Avg. Cost": 10.09, "Current Price": 15.0,
                "Daily Change (%)": 1.0, "Daily P/L": 1.5, "Total Cost": 111.0, "Current Value": 165.0,
                "Unrealized P/L": 54.0, "Unrealized P/L (%)": 48.65, "Realized P/L": 0.0,
                "Dividends": 10.0, "Fees & Tax": 3.0, "Total Net Return": 64.0, "Total ROI (%)": 63.37,
                "52W Low": 8.0, "52W High": 18.0, "52W Pos (%)": 70.0, "Sparkline": [14.0, 15.0],
                "_is_avg_cost_fallback": False,
            },
            {
                "Ticker": "CLOSED1", "Asset": "Closed Asset", "Asset Class": "US Stock", "Status": "CLOSED",
                "Weight (%)": 0.0, "Quantity": 0.0, "Avg. Cost": 0.0, "Current Price": 0.0,
                "Daily Change (%)": 0.0, "Daily P/L": 0.0, "Total Cost": 0.0, "Current Value": 0.0,
                "Unrealized P/L": 0.0, "Unrealized P/L (%)": 0.0, "Realized P/L": 29.0,
                "Dividends": 0.0, "Fees & Tax": 1.0, "Total Net Return": 29.0, "Total ROI (%)": 57.43,
                "52W Low": None, "52W High": None, "52W Pos (%)": None, "Sparkline": None,
                "_is_avg_cost_fallback": False,
            },
            {
                "Ticker": "FALLBACK1", "Asset": "Fallback Asset", "Asset Class": "Other", "Status": "OPEN",
                "Weight (%)": 30.0, "Quantity": 4.0, "Avg. Cost": 10.0, "Current Price": 10.0,
                "Daily Change (%)": 0.0, "Daily P/L": 0.0, "Total Cost": 40.0, "Current Value": 40.0,
                "Unrealized P/L": 0.0, "Unrealized P/L (%)": 0.0, "Realized P/L": 0.0,
                "Dividends": 0.0, "Fees & Tax": 0.0, "Total Net Return": 0.0, "Total ROI (%)": 0.0,
                "52W Low": None, "52W High": None, "52W Pos (%)": None, "Sparkline": None,
                "_is_avg_cost_fallback": True,
            },
        ]

        df_try = canli._build_display_df(results_base, fx_mult=45.0, portfolio_transactions_try=proc_try)
        for _, row in df_try.iterrows():
            tkr = str(row["Ticker"])
            summ = summarize_ticker_ledger(proc_try[tkr])
            is_open = str(row["Status"]) == "OPEN" and abs(summ["quantity"]) > 1e-9
            expected_cv = (
                summ["cost_basis"]
                if tkr == "FALLBACK1"
                else (float(row["Current Value"]) if is_open else 0.0)
            )
            val = compute_position_valuation(summ, expected_cv, is_open=is_open)
            self.assertAlmostEqual(float(row["Avg. Cost"]), clean_zero(summ["avg_cost"] if is_open else 0.0), places=6)
            self.assertAlmostEqual(float(row["Total Cost"]), clean_zero(summ["cost_basis"] if is_open else 0.0), places=6)
            self.assertAlmostEqual(float(row["Unrealized P/L"]), val["unrealized_pnl"], places=6)
            self.assertAlmostEqual(float(row["Realized P/L"]), clean_zero(summ["realized_profit"]), places=6)
            self.assertAlmostEqual(float(row["Dividends"]), clean_zero(summ["dividends"]), places=6)
            self.assertAlmostEqual(float(row["Fees & Tax"]), clean_zero(summ["fees"]), places=6)
            self.assertAlmostEqual(float(row["Total Net Return"]), val["total_net_return"], places=6)
            self.assertAlmostEqual(float(row["Total ROI (%)"]), val["total_roi_pct"], places=6)
            if tkr == "FALLBACK1":
                self.assertEqual(float(row["Unrealized P/L"]), 0.0)
                self.assertEqual(float(row["Daily P/L"]), 0.0)

    def test_historical_chart_profit_identity_usd_and_try(self):
        from core.accounting import run_accounting_engine
        from services import market_data as market_data_svc

        idx = pd.date_range("2025-01-01", "2025-01-10", freq="D")
        px_aapl = pd.Series([100.0, 102.0, 104.0, 103.0, 52.5, 53.0, 54.0, 55.0, 56.0, 57.0], index=idx)
        px_fx = pd.Series([35.0, 35.1, 35.2, 35.3, 35.4, 35.5, 35.6, 35.7, 35.8, 35.9], index=idx)
        cols = pd.MultiIndex.from_product([["AAPL", "USDTRY=X"], ["Close"]])
        batch = pd.DataFrame(index=idx, columns=cols, dtype=float)
        batch[("AAPL", "Close")] = px_aapl
        batch[("USDTRY=X", "Close")] = px_fx

        raw = {
            "AAPL": [
                {"Date": "2025-01-01", "Action": "BUY", "Quantity": 10.0, "Gross_Amount": 1000.0, "Fee": 1.0},
                {"Date": "2025-01-03", "Action": "DIVIDEND", "Quantity": 0.0, "Dividend": 15.0, "Fee": 2.25},
                {"Date": "2025-01-04", "Action": "DRIP", "Quantity": 0.2, "Dividend": 20.6, "Fee": 0.6},
                {"Date": "2025-01-05", "Action": "SPLIT", "Ratio": 2.0},
                {"Date": "2025-01-07", "Action": "SELL", "Quantity": 10.4, "Gross_Proceeds": 561.6, "Fee": 1.0},
                {"Date": "2025-01-09", "Action": "SELL", "Quantity": 10.0, "Gross_Proceeds": 560.0, "Fee": 1.0},
            ]
        }
        proc = run_accounting_engine(raw, method="WAC")
        market_data_svc.fetch_historical_chart_data.clear()
        with patch.object(market_data_svc.yf, "download", return_value=batch):
            df_h = market_data_svc.fetch_historical_chart_data(proc, cache_nonce=1501)

        sub = df_h.loc[idx]
        req_usd = {
            "Active_Value",
            "Active_Cost",
            "Unrealized_PnL",
            "Cum_Realized_PnL",
            "Cum_Cash_Dividends",
            "Total_Net_Profit",
        }
        self.assertTrue(req_usd.issubset(sub.columns), f"Missing USD columns: {req_usd - set(sub.columns)}")
        diff_unreal_usd = (sub["Active_Value"] - sub["Active_Cost"] - sub["Unrealized_PnL"]).abs().max()
        diff_usd = (
            sub["Unrealized_PnL"] + sub["Cum_Realized_PnL"] + sub["Cum_Cash_Dividends"] - sub["Total_Net_Profit"]
        ).abs().max()
        self.assertLessEqual(float(diff_unreal_usd), 1e-4)
        self.assertLessEqual(float(diff_usd), 1e-4)

        req_try = {
            "Active_Value_TRY",
            "Active_Cost_TRY",
            "Unrealized_PnL_TRY",
            "Cum_Realized_PnL_TRY",
            "Cum_Cash_Dividends_TRY",
            "Total_Net_Profit_TRY",
        }
        self.assertTrue(req_try.issubset(sub.columns), f"Missing TRY columns: {req_try - set(sub.columns)}")
        diff_unreal_try = (
            sub["Active_Value_TRY"] - sub["Active_Cost_TRY"] - sub["Unrealized_PnL_TRY"]
        ).abs().max()
        diff_try = (
            sub["Unrealized_PnL_TRY"]
            + sub["Cum_Realized_PnL_TRY"]
            + sub["Cum_Cash_Dividends_TRY"]
            - sub["Total_Net_Profit_TRY"]
        ).abs().max()
        self.assertLessEqual(float(diff_unreal_try), 1e-2)
        self.assertLessEqual(float(diff_try), 1e-2)


if __name__ == "__main__":
    unittest.main()



