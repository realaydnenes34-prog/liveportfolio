from datetime import datetime, timezone
import pathlib
import unittest

from core.accounting import run_accounting_engine
from core.formatters import (
    PRIVACY_MASK,
    fmt_currency,
    fmt_money,
    fmt_pct,
    fmt_qty,
    style_pnl_cells,
)
from core.market_hours import get_market_statuses
from data.transactions import RAW_PORTFOLIO_TRANSACTIONS
from ui.charts import build_sparkline_svg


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
        # Wednesday Dec 9, 2026: 12:00 UTC -> US 07:00 EST (PRE-MKT), TR 15:00 TRT (BIST OPEN)
        dt_pre_us_open_bist = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
        st_1 = get_market_statuses(dt_pre_us_open_bist)
        self.assertEqual(st_1["US"]["label"], "PRE-MKT")
        self.assertEqual(st_1["BIST"]["label"], "OPEN")

        # Wednesday Dec 9, 2026: 15:30 UTC -> US 10:30 EST (OPEN), TR 18:30 TRT (BIST CLOSED)
        dt_open_us_closed_bist = datetime(2026, 12, 9, 15, 30, tzinfo=timezone.utc)
        st_2 = get_market_statuses(dt_open_us_closed_bist)
        self.assertEqual(st_2["US"]["label"], "OPEN")
        self.assertEqual(st_2["BIST"]["label"], "CLOSED")

        # Wednesday Dec 9, 2026: 22:00 UTC -> US 17:00 EST (AFTER-HRS)
        dt_after_us = datetime(2026, 12, 9, 22, 0, tzinfo=timezone.utc)
        st_3 = get_market_statuses(dt_after_us)
        self.assertEqual(st_3["US"]["label"], "AFTER-HRS")

        # Wednesday Dec 9, 2026: 06:50 UTC -> TR 09:50 TRT (PRE-OPEN)
        dt_pre_bist = datetime(2026, 12, 9, 6, 50, tzinfo=timezone.utc)
        st_4 = get_market_statuses(dt_pre_bist)
        self.assertEqual(st_4["BIST"]["label"], "PRE-OPEN")

        # Saturday Dec 12, 2026: both closed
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


if __name__ == "__main__":
    unittest.main()
