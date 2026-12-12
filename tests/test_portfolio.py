from datetime import date, datetime, timezone
import io
import math
import pathlib
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from openpyxl import load_workbook
import pandas as pd
from streamlit.testing.v1 import AppTest

from config.settings import ASSET_NAMES, RISK_FREE_RATE, TROY_OUNCE_TO_GRAM
from core.accounting import compute_available_qty, run_accounting_engine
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
from core.market_hours import get_market_statuses
from core.rebalance import compute_cash_balances, compute_rebalance_plan
from core.reports import generate_excel_report, generate_pdf_statement
from data.store import (
    load_portfolio_store,
    merge_transactions,
    parse_csv_transactions,
    save_portfolio_store,
    validate_transaction_entry,
)
from data.transactions import RAW_PORTFOLIO_TRANSACTIONS
import services.market_data as market_data_svc
from ui.charts import _load_ts_chart_template, build_sparkline_svg
import ui.tabs.ledger_tab as ledger_tab_mod
import ui.tabs.performance_tab as performance_tab_mod
import ui.tabs.technical_tab as technical_tab_mod
import ui.tabs.watchlist_tab as watchlist_tab_mod


BASELINE_PER_TICKER = {
    "IOG": {"count": 16, "final_qty": 0.0, "final_avg_cost": 0.206966, "sum_total_cost": 0.0, "sum_realized_profit": 93.26, "sum_dividend": 0.0, "sum_fee": 19.18},
    "YKT": {"count": 5, "final_qty": 0.0, "final_avg_cost": 0.013143, "sum_total_cost": 0.0, "sum_realized_profit": 0.66, "sum_dividend": 0.0, "sum_fee": 0.07},
    "IVY": {"count": 3, "final_qty": 0.0, "final_avg_cost": 0.087692, "sum_total_cost": 0.0, "sum_realized_profit": 0.14, "sum_dividend": 0.0, "sum_fee": 0.02},
    "YAS": {"count": 3, "final_qty": 0.0, "final_avg_cost": 0.33375, "sum_total_cost": 0.0, "sum_realized_profit": 0.1, "sum_dividend": 0.0, "sum_fee": 0.0},
    "TMG": {"count": 3, "final_qty": 0.0, "final_avg_cost": 0.023291, "sum_total_cost": 0.0, "sum_realized_profit": -0.04, "sum_dividend": 0.0, "sum_fee": 0.0},
    "CGCAM.IS": {"count": 4, "final_qty": 0.0, "final_avg_cost": 0.57, "sum_total_cost": 0.0, "sum_realized_profit": 0.96, "sum_dividend": 0.0, "sum_fee": 0.01},
    "AFA": {"count": 15, "final_qty": 0.0, "final_avg_cost": 0.020009, "sum_total_cost": 0.0, "sum_realized_profit": 6.88, "sum_dividend": 0.0, "sum_fee": 1.21},
    "HMG": {"count": 7, "final_qty": 0.0, "final_avg_cost": 0.001274, "sum_total_cost": 0.0, "sum_realized_profit": 2.68, "sum_dividend": 0.0, "sum_fee": 0.0},
    "HSL": {"count": 9, "final_qty": 0.0, "final_avg_cost": 6.388082, "sum_total_cost": 0.0, "sum_realized_profit": 65.53, "sum_dividend": 0.0, "sum_fee": 11.59},
    "ALTIN.IS": {"count": 12, "final_qty": 0.0, "final_avg_cost": 1.1724, "sum_total_cost": 0.0, "sum_realized_profit": 6.56, "sum_dividend": 0.0, "sum_fee": 0.44},
    "CCOLA.IS": {"count": 5, "final_qty": 0.0, "final_avg_cost": 1.254359, "sum_total_cost": 0.0, "sum_realized_profit": 13.65, "sum_dividend": 0.0, "sum_fee": 0.0},
    "GC=F": {"count": 2, "final_qty": 0.0, "final_avg_cost": 102.965779, "sum_total_cost": 0.0, "sum_realized_profit": 566.0, "sum_dividend": 0.0, "sum_fee": 0.0},
    "GRID": {"count": 11, "final_qty": 5.357459316, "final_avg_cost": 168.591108, "sum_total_cost": 903.22, "sum_realized_profit": 44.14, "sum_dividend": 5.21, "sum_fee": 12.0},
    "ASELS.IS": {"count": 3, "final_qty": 0.0, "final_avg_cost": 7.963333, "sum_total_cost": 0.0, "sum_realized_profit": 0.42, "sum_dividend": 0.0, "sum_fee": 0.0},
    "PPS": {"count": 2, "final_qty": 0.0, "final_avg_cost": 0.086932, "sum_total_cost": 0.0, "sum_realized_profit": -9.65, "sum_dividend": 0.0, "sum_fee": 0.0},
    "USD_NEMA": {"count": 4, "final_qty": 0.0, "final_avg_cost": 0.0, "sum_total_cost": 0.0, "sum_realized_profit": 0.0, "sum_dividend": 0.45, "sum_fee": 0.005},
}


class AccountingParityTest(unittest.TestCase):
    def test_exact_baseline_parity(self):
        processed = run_accounting_engine(RAW_PORTFOLIO_TRANSACTIONS)
        self.assertEqual(len(processed), 16)
        total_tx = sum(len(v) for v in processed.values())
        self.assertEqual(total_tx, 104)

        for ticker, expected in BASELINE_PER_TICKER.items():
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
        self.assertEqual(fmt_qty(5.357459, False), "5.3575")
        self.assertEqual(fmt_qty(5.357459, True), PRIVACY_MASK)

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

        processed = run_accounting_engine(RAW_PORTFOLIO_TRANSACTIONS)
        xirr_real = compute_xirr(processed, active_portfolio_value_usd=815.89, as_of_date=date(2026, 12, 12))
        self.assertIsNotNone(xirr_real)
        self.assertTrue(math.isfinite(xirr_real))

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
        processed = run_accounting_engine(RAW_PORTFOLIO_TRANSACTIONS)
        sc = compute_trade_scorecard(processed, ASSET_NAMES)
        self.assertEqual(sc["total_sells"], 20)
        self.assertEqual(sc["wins"], 18)
        self.assertEqual(sc["losses"], 2)
        self.assertAlmostEqual(sc["win_rate_pct"], 90.0, places=2)
        self.assertEqual(sc["best_trade"]["ticker"], "GC=F")
        self.assertEqual(sc["worst_trade"]["ticker"], "PPS")
        self.assertGreater(sc["profit_factor"], 10.0)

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
        processed = run_accounting_engine(RAW_PORTFOLIO_TRANSACTIONS)
        grid_txs = processed["GRID"]
        ta_idx = pd.date_range("2026-01-01", "2026-12-12", freq="B")

        markers_all = build_ta_trade_markers(grid_txs, ta_idx, show_buy_sell=True, show_drip=True)
        drip_markers = [m for m in markers_all if "DRIP" in m["text"]]
        buy_markers = [m for m in markers_all if "BUY" in m["text"]]
        sell_markers = [m for m in markers_all if "SELL" in m["text"]]

        self.assertEqual(len(drip_markers), 2)
        self.assertEqual(len(buy_markers), 6)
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
        self.assertEqual(len(markers_no_drip), 8)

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
        store = load_portfolio_store()
        self.assertEqual(len(store["transactions"]), 16)
        self.assertEqual(sum(len(v) for v in store["transactions"].values()), 104)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = pathlib.Path(tmpdir) / "test_store.json"
            custom = {
                "schema_version": 1,
                "transactions": store["transactions"],
                "cash_ledger": [{"Date": "2026-12-01", "Type": "DEPOSIT", "Currency": "USD", "Amount": 500.0, "Note": "Test"}],
                "target_allocation": {"US ETF": 60.0, "Cash": 40.0},
            }
            ok, _msg = save_portfolio_store(custom, path=tmp_path)
            self.assertTrue(ok)
            reloaded = load_portfolio_store(path=tmp_path)
            self.assertEqual(len(reloaded["cash_ledger"]), 1)
            self.assertEqual(reloaded["target_allocation"]["US ETF"], 60.0)
            self.assertEqual(sum(len(v) for v in reloaded["transactions"].values()), 104)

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

        # Real ledger conservation check
        real_wac = run_accounting_engine(RAW_PORTFOLIO_TRANSACTIONS, method="WAC")
        real_fifo = run_accounting_engine(RAW_PORTFOLIO_TRANSACTIONS, method="FIFO")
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
        processed = run_accounting_engine(RAW_PORTFOLIO_TRANSACTIONS, method="WAC")
        df_mock = pd.DataFrame(
            [
                {
                    "Ticker": "GRID",
                    "Asset": ASSET_NAMES["GRID"],
                    "Asset Class": "US ETF",
                    "Status": "OPEN",
                    "Weight (%)": 100.0,
                    "Quantity": 5.3575,
                    "Avg. Cost": 168.59,
                    "Current Price": 152.29,
                    "Daily Change (%)": 0.23,
                    "Total Cost": 903.22,
                    "Current Value": 815.89,
                    "Unrealized P/L": -87.33,
                    "Unrealized P/L (%)": -9.67,
                    "Realized P/L": 44.14,
                    "Dividends": 5.21,
                    "Fees & Tax": 12.0,
                    "Total Net Return": -42.82,
                    "Total ROI (%)": -2.35,
                }
            ]
        )
        cash_sum = compute_cash_balances([], 51.18)
        sc = compute_trade_scorecard(processed, ASSET_NAMES)
        risk_m = {"twr_total_pct": 48.16, "twr_ann_pct": 19.66, "max_drawdown_pct": -26.9, "sharpe_ratio": 0.73, "sortino_ratio": 1.01}

        for sym, priv in [("$", False), ("₺", True)]:
            xlsx_bytes = generate_excel_report(
                df=df_mock,
                portfolio_transactions=processed,
                cash_ledger=[],
                cash_summary=cash_sum,
                risk_metrics=risk_m,
                xirr_pct=34.44,
                scorecard=sc,
                curr_symbol=sym,
                fx_multiplier=1.0 if sym == "$" else 51.18,
                cost_method="WAC",
                usd_try_rate=51.18,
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
                xirr_pct=34.44,
                scorecard=sc,
                curr_symbol=sym,
                fx_multiplier=1.0 if sym == "$" else 51.18,
                cost_method="FIFO",
                usd_try_rate=51.18,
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
        self.assertAlmostEqual(row["Realized P/L"], 10.0, places=2)
        self.assertAlmostEqual(row["Dividends"], 12.0, places=2)
        # Must NOT double-count the $10 DRIP (realized $10 + cash div $2 = $12, not $22)
        self.assertAlmostEqual(row["Total Net Return"], 12.0, places=2)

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
            "GRID": (idx, [150.0 + (i % 5) for i in range(n)]),
            "ASELS.IS": (idx, [380.0] * n),
            "CCOLA.IS": (idx, [60.0] * n),
            "CGCAM.IS": (idx, [25.0] * n),
            "ALTIN.IS": (idx, [48.0] * n),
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


if __name__ == "__main__":
    unittest.main()
