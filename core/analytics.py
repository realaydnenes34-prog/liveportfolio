from collections import deque
from datetime import date, datetime
import math
import numpy as np
import pandas as pd

from config.settings import RISK_FREE_RATE, RISK_FREE_RATE_TRY
from core.accounting import QTY_ZERO_EPS


def compute_xirr(
    portfolio_transactions: dict,
    active_portfolio_value_usd: float,
    as_of_date: date | None = None,
    fx_series: pd.Series | None = None,
) -> float | None:
    """Compute money-weighted annualized return (XIRR %) from external cash flows (USD, or TRY when fx_series given)."""
    fx_clean = None
    if fx_series is not None and not fx_series.empty:
        s_fx = pd.to_numeric(fx_series, errors="coerce").dropna()
        s_fx = s_fx[s_fx > 0]
        if not s_fx.empty:
            s_fx = s_fx.copy()
            s_fx.index = pd.to_datetime(s_fx.index).tz_localize(None).normalize()
            s_fx = s_fx[~s_fx.index.duplicated(keep="last")].sort_index()
            fx_clean = s_fx

    def _fx_at(d: date) -> float:
        if fx_clean is None or fx_clean.empty:
            return 1.0
        ts = pd.Timestamp(d).normalize()
        pos = int(fx_clean.index.searchsorted(ts, side="right")) - 1
        if pos < 0:
            pos = 0
        if pos >= len(fx_clean):
            pos = len(fx_clean) - 1
        return float(fx_clean.iloc[pos])

    by_day: dict[date, float] = {}
    max_tx_dt: date | None = None

    for ticker, txs in portfolio_transactions.items():
        if str(ticker).strip().upper() == "USD_NEMA":
            continue
        for tx in txs:
            dt = datetime.strptime(str(tx["Date"]).strip(), "%Y-%m-%d").date()
            if max_tx_dt is None or dt > max_tx_dt:
                max_tx_dt = dt
            action = str(tx.get("Action", "BUY")).strip().upper()

            if action == "BUY":
                cf = -float(tx.get("Total_Cost", 0.0) or 0.0)
            elif action == "SELL":
                if "Net_Proceeds" in tx and tx["Net_Proceeds"] is not None:
                    cf = float(tx["Net_Proceeds"])
                else:
                    cf = abs(float(tx.get("Total_Cost", 0.0) or 0.0)) + float(
                        tx.get("Realized_Profit", 0.0) or 0.0
                    )
            elif action == "DIVIDEND" and abs(float(tx.get("Quantity", 0.0) or 0.0)) < 1e-9:
                cf = float(tx.get("Dividend", 0.0) or 0.0)
            else:
                # DRIP and SPLIT stay internal and are reflected in terminal value
                cf = 0.0

            if math.isfinite(cf) and abs(cf) > 1e-9:
                by_day[dt] = by_day.get(dt, 0.0) + (cf * _fx_at(dt))

    if not by_day:
        return None

    terminal_dt = as_of_date or date.today()
    if max_tx_dt is not None and terminal_dt < max_tx_dt:
        terminal_dt = max_tx_dt

    if active_portfolio_value_usd > 1e-4:
        term_fx = _fx_at(terminal_dt)
        by_day[terminal_dt] = by_day.get(terminal_dt, 0.0) + (
            float(active_portfolio_value_usd) * term_fx
        )

    flows = sorted(
        ((dt, amt) for dt, amt in by_day.items() if abs(amt) > 1e-9 and math.isfinite(amt)),
        key=lambda x: x[0],
    )
    if not flows:
        return None

    has_pos = any(amt > 0 for _, amt in flows)
    has_neg = any(amt < 0 for _, amt in flows)
    if has_neg and not has_pos:
        if active_portfolio_value_usd <= 1e-4 and (terminal_dt - flows[0][0]).days >= 1:
            return -100.0
        return None
    if len(flows) < 2 or not (has_pos and has_neg):
        return None

    d0 = flows[0][0]
    if (flows[-1][0] - d0).days < 1:
        return None

    t_flows = [((dt - d0).days / 365.0, amt) for dt, amt in flows]
    t_max = max(t_yr for t_yr, _ in t_flows)
    scale = max(1.0, sum(abs(amt) for _, amt in t_flows))
    u_max = 500.0

    def _g(u: float) -> float:
        t_ref = 0.0 if u >= 0.0 else t_max
        try:
            return sum(amt * math.exp(-u * (t_yr - t_ref)) for t_yr, amt in t_flows)
        except (OverflowError, ZeroDivisionError, ValueError):
            return float("nan")

    def _dg(u: float) -> float:
        t_ref = 0.0 if u >= 0.0 else t_max
        try:
            return -sum(
                (t_yr - t_ref) * amt * math.exp(-u * (t_yr - t_ref))
                for t_yr, amt in t_flows
            )
        except (OverflowError, ZeroDivisionError, ValueError):
            return float("nan")

    def _u_to_pct(u: float) -> float | None:
        if not math.isfinite(u) or abs(u) > u_max:
            return None
        try:
            pct = math.expm1(u) * 100.0
        except OverflowError:
            return None
        return pct if math.isfinite(pct) else None

    # Newton-Raphson in overflow-free log-space u = ln(1 + r)
    u = 0.1
    for _ in range(60):
        f_val = _g(u)
        if not math.isfinite(f_val):
            break
        if abs(f_val) < 1e-9 * scale:
            res = _u_to_pct(u)
            if res is not None:
                return res
            break
        df_val = _dg(u)
        if not math.isfinite(df_val) or abs(df_val) < 1e-14 * scale:
            break
        try:
            step = f_val / df_val
        except ZeroDivisionError:
            break
        if not math.isfinite(step):
            break
        step = max(-10.0, min(10.0, step))
        next_u = u - step
        if not math.isfinite(next_u) or abs(next_u) > u_max:
            break
        if abs(next_u - u) < 1e-10 and abs(_g(next_u)) < 1e-7 * scale:
            res = _u_to_pct(next_u)
            if res is not None:
                return res
            break
        u = next_u

    # Symmetrical bracket scan around u = 0.0 followed by bisection in u-space
    pos_pts = [
        0.0, 0.05, 0.1, 0.2, 0.35, 0.5, 0.75, 1.0, 1.5, 2.0,
        3.0, 4.0, 5.0, 7.0, 10.0, 15.0, 25.0, 40.0, 65.0,
        100.0, 160.0, 250.0, 400.0, 500.0,
    ]
    lo = hi = f_lo = f_hi = None
    for i in range(len(pos_pts) - 1):
        a, b = pos_pts[i], pos_pts[i + 1]
        for cand_lo, cand_hi in ((a, b), (-b, -a)):
            fa, fb = _g(cand_lo), _g(cand_hi)
            if math.isfinite(fa) and math.isfinite(fb) and fa * fb <= 0:
                lo, hi, f_lo, f_hi = cand_lo, cand_hi, fa, fb
                break
        if lo is not None:
            break

    if lo is None:
        last_flow = sum(amt for t_yr, amt in t_flows if abs(t_yr - t_max) <= 1e-12)
        f0 = _g(0.0)
        f_neg = _g(-u_max)
        if last_flow > 0 and math.isfinite(f0) and f0 < 0 and (not math.isfinite(f_neg) or f_neg < 0):
            return -100.0
        return None

    for _ in range(100):
        mid = 0.5 * (lo + hi)
        f_mid = _g(mid)
        if not math.isfinite(f_mid):
            return None
        if abs(f_mid) < 1e-9 * scale or (hi - lo) < 1e-11:
            return _u_to_pct(mid)
        if f_lo * f_mid <= 0:
            hi = mid
        else:
            lo = mid
            f_lo = f_mid

    return _u_to_pct(0.5 * (lo + hi))


def compute_twr_and_risk(
    df_history: pd.DataFrame,
    portfolio_transactions: dict,
    risk_free_rate: float | None = None,
    currency_mode: str = "USD",
    portfolio_transactions_try: dict | None = None,
) -> dict:
    """Compute cash-flow-adjusted daily TWR series, drawdown, Sharpe, Sortino, and Benchmark Alpha/Beta."""
    c_mode = str(currency_mode or "USD").strip().upper()
    eff_rf = (
        float(risk_free_rate)
        if risk_free_rate is not None
        else (RISK_FREE_RATE_TRY if c_mode == "TRY" else RISK_FREE_RATE)
    )
    if not math.isfinite(eff_rf):
        eff_rf = RISK_FREE_RATE_TRY if c_mode == "TRY" else RISK_FREE_RATE

    empty_metrics = {
        "twr_total_pct": 0.0,
        "twr_ann_pct": 0.0,
        "ann_vol_pct": 0.0,
        "max_drawdown_pct": 0.0,
        "current_drawdown_pct": 0.0,
        "peak_date": None,
        "trough_date": None,
        "recovery_date": None,
        "recovery_days": None,
        "sharpe_ratio": 0.0,
        "sortino_ratio": 0.0,
        "calmar_ratio": 0.0,
        "beta": None,
        "alpha_ann_pct": None,
        "benchmark_total_pct": None,
        "benchmark_ann_pct": None,
        "relative_spread_pct": None,
        "active_days": 0,
        "risk_free_rate_pct": round(eff_rf * 100.0, 4),
    }
    if df_history is None or df_history.empty:
        return {"series": pd.DataFrame(), "metrics": empty_metrics}

    idx = pd.DatetimeIndex(df_history.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    idx = idx.normalize()
    df_hist = df_history.copy()
    df_hist.index = idx

    def _build_daily_flows(tx_map: dict) -> tuple[pd.Series, pd.Series, pd.Series]:
        d_buys = pd.Series(0.0, index=idx)
        d_net_cf = pd.Series(0.0, index=idx)
        d_nema = pd.Series(0.0, index=idx)
        for ticker, txs in (tx_map or {}).items():
            if str(ticker).strip().upper() == "USD_NEMA":
                for tx in txs:
                    tx_dt = pd.to_datetime(tx["Date"]).tz_localize(None).normalize()
                    pos = int(idx.searchsorted(tx_dt))
                    if pos < len(idx) and str(tx.get("Action", "")).strip().upper() == "DIVIDEND":
                        d_nema.iloc[pos] += float(tx.get("Dividend", 0.0) or 0.0)
                continue
            for tx in txs:
                action = str(tx.get("Action", "")).upper()
                tx_dt = pd.to_datetime(tx["Date"]).tz_localize(None).normalize()
                pos = int(idx.searchsorted(tx_dt))
                if pos >= len(idx):
                    continue

                if action == "BUY":
                    if "Total_Cost" in tx and tx.get("Total_Cost") is not None:
                        buy_amt = abs(float(tx.get("Total_Cost", 0.0) or 0.0))
                    else:
                        buy_amt = float(tx.get("Gross_Amount", 0.0) or 0.0) + float(
                            tx.get("Fee", 0.0) or 0.0
                        )
                    d_buys.iloc[pos] += buy_amt
                    d_net_cf.iloc[pos] += buy_amt
                elif action == "SELL":
                    if "Net_Proceeds" in tx and tx.get("Net_Proceeds") is not None:
                        sell_proc = float(tx["Net_Proceeds"])
                    elif "Gross_Proceeds" in tx and tx.get("Gross_Proceeds") is not None:
                        sell_proc = float(tx["Gross_Proceeds"]) - float(
                            tx.get("Fee", 0.0) or 0.0
                        )
                    else:
                        sell_proc = abs(float(tx.get("Total_Cost", 0.0) or 0.0)) + float(
                            tx.get("Realized_Profit", 0.0) or 0.0
                        )
                    d_net_cf.iloc[pos] -= sell_proc
                elif (
                    action == "DIVIDEND"
                    and abs(float(tx.get("Quantity", 0.0) or 0.0)) < 1e-9
                ):
                    d_net_cf.iloc[pos] -= float(tx.get("Dividend", 0.0) or 0.0)
                # DRIP and SPLIT remain internal portfolio movements (not external cash flows)
        return d_buys, d_net_cf, d_nema

    cap_base_eps = 1e-4
    use_try = c_mode == "TRY" and "USDTRY" in df_hist.columns
    fx_s = None
    if use_try:
        cand_fx = pd.to_numeric(df_hist["USDTRY"], errors="coerce")
        cand_fx = cand_fx.where(cand_fx > 0, np.nan).ffill().bfill()
        if not cand_fx.isna().any() and len(cand_fx) == len(idx):
            fx_s = cand_fx.astype(float)

    use_native_try = (
        use_try
        and portfolio_transactions_try is not None
        and {"Total_Net_Profit_TRY", "Active_Value_TRY", "Active_Cost_TRY"}.issubset(
            df_hist.columns
        )
    )

    if use_native_try:
        daily_buys_try, daily_net_cf_try, nema_daily_div_try = _build_daily_flows(
            portfolio_transactions_try
        )
        total_net_try = df_hist["Total_Net_Profit_TRY"].astype(float)
        delta_pnl_try = total_net_try.diff()
        delta_pnl_try.iloc[0] = total_net_try.iloc[0]
        delta_pnl_try = delta_pnl_try.fillna(0.0) - nema_daily_div_try

        prev_val = df_hist["Active_Value_TRY"].astype(float).shift(1).fillna(0.0)
        active_cost_try = df_hist["Active_Cost_TRY"].astype(float)
        net_inflow_try = np.maximum(daily_net_cf_try.to_numpy(), 0.0)
        flow_base_try = np.maximum(prev_val.to_numpy() + net_inflow_try, daily_buys_try.to_numpy())
        cap_base = np.where(
            flow_base_try >= cap_base_eps,
            flow_base_try,
            np.where(
                active_cost_try.to_numpy() >= cap_base_eps,
                active_cost_try.to_numpy(),
                daily_buys_try.to_numpy(),
            ),
        )
        raw_r = np.divide(
            delta_pnl_try.to_numpy(),
            cap_base,
            out=np.zeros(len(idx), dtype=float),
            where=cap_base >= cap_base_eps,
        )
        r = np.clip(np.where(np.isfinite(raw_r), raw_r, 0.0), -0.9999, 100.0)
        active_mask = cap_base >= cap_base_eps
    else:
        daily_buys, daily_net_cf, nema_daily_div = _build_daily_flows(
            portfolio_transactions
        )
        total_net = df_hist["Total_Net_Profit"].astype(float)
        delta_pnl = total_net.diff()
        delta_pnl.iloc[0] = total_net.iloc[0]
        delta_pnl = delta_pnl.fillna(0.0) - nema_daily_div

        prev_val = df_hist["Active_Value"].astype(float).shift(1).fillna(0.0)
        active_cost = df_hist["Active_Cost"].astype(float)
        net_inflow = np.maximum(daily_net_cf.to_numpy(), 0.0)
        flow_base = np.maximum(prev_val.to_numpy() + net_inflow, daily_buys.to_numpy())
        cap_base = np.where(
            flow_base >= cap_base_eps,
            flow_base,
            np.where(
                active_cost.to_numpy() >= cap_base_eps,
                active_cost.to_numpy(),
                daily_buys.to_numpy(),
            ),
        )

        raw_r = np.divide(
            delta_pnl.to_numpy(),
            cap_base,
            out=np.zeros(len(idx), dtype=float),
            where=cap_base >= cap_base_eps,
        )
        r = np.clip(np.where(np.isfinite(raw_r), raw_r, 0.0), -0.9999, 100.0)

        active_mask = cap_base >= cap_base_eps
        has_prev_exposure = prev_val.to_numpy() >= cap_base_eps
        if fx_s is not None:
            fx_cur = fx_s.to_numpy()
            fx_prev = fx_s.shift(1).bfill().to_numpy()
            prev_eff = np.where(has_prev_exposure, prev_val.to_numpy(), 0.0)
            delta_pnl_try_est = delta_pnl.to_numpy() * fx_cur + prev_eff * (
                fx_cur - fx_prev
            )
            flow_base_try_est = np.maximum(
                prev_eff * fx_prev + net_inflow * fx_cur,
                daily_buys.to_numpy() * fx_cur,
            )
            cap_base_try_est = np.where(
                flow_base_try_est >= cap_base_eps,
                flow_base_try_est,
                np.where(
                    active_cost.to_numpy() * fx_cur >= cap_base_eps,
                    active_cost.to_numpy() * fx_cur,
                    daily_buys.to_numpy() * fx_cur,
                ),
            )
            raw_r_try = np.divide(
                delta_pnl_try_est,
                cap_base_try_est,
                out=np.zeros(len(idx), dtype=float),
                where=active_mask & (cap_base_try_est >= cap_base_eps),
            )
            r = np.clip(np.where(np.isfinite(raw_r_try), raw_r_try, 0.0), -0.9999, 100.0)
    if c_mode == "TRY" and fx_s is None and risk_free_rate is None:
        eff_rf = RISK_FREE_RATE

    wealth = pd.Series(1.0 + r, index=idx).cumprod()
    twr_pct = (wealth - 1.0) * 100.0
    running_peak = np.maximum(wealth.cummax(), 1.0)
    drawdown_pct = ((wealth / running_peak) - 1.0) * 100.0

    return_mask = active_mask.copy()
    full_mask = np.ones(len(idx), dtype=bool)
    if len(idx) > 1 and prev_val.iloc[0] == 0.0 and abs(r[0]) < 1e-12:
        return_mask[0] = False
        full_mask[0] = False

    n_active = int(return_mask.sum())
    r_full = r[full_mask]
    n_full = int(len(r_full))
    total_span_days = int((idx[-1] - idx[0]).days) if len(idx) >= 2 else 0
    is_annualized = total_span_days >= 30
    years = (total_span_days / 365.25) if total_span_days > 0 else 0.0

    obs_per_year = 252.0
    if is_annualized and n_full >= 20 and years > 0:
        density = float(n_full) / years
        obs_per_year = min(365.25, max(252.0, density))

    max_dd_pct = float(drawdown_pct.min())
    current_dd_pct = float(drawdown_pct.iloc[-1])
    trough_date = drawdown_pct.idxmin()
    peak_slice = wealth.loc[:trough_date]
    peak_level = float(running_peak.loc[trough_date])
    peak_date = peak_slice.idxmax() if float(peak_slice.max()) >= peak_level - 1e-9 else idx[0]

    recovery_date = None
    recovery_days = None
    if max_dd_pct < -1e-6:
        post_trough = wealth.loc[trough_date:].iloc[1:]
        rec_hits = post_trough[post_trough >= peak_level - 1e-9]
        if not rec_hits.empty:
            recovery_date = rec_hits.index[0]
            recovery_days = int((recovery_date - peak_date).days)

    twr_total_pct = float(twr_pct.iloc[-1])
    final_wealth = float(wealth.iloc[-1])
    if is_annualized and years > 0:
        if final_wealth > 0:
            twr_ann_pct = ((final_wealth ** (1.0 / years)) - 1.0) * 100.0
        else:
            twr_ann_pct = -100.0
    else:
        twr_ann_pct = twr_total_pct

    ann_vol_pct = (
        float(np.std(r_full, ddof=1) * np.sqrt(obs_per_year) * 100.0)
        if n_full >= 2
        else 0.0
    )

    rf_daily = (
        ((1.0 + eff_rf) ** (1.0 / obs_per_year) - 1.0)
        if eff_rf > -1.0
        else (eff_rf / obs_per_year)
    )
    excess_daily = r_full - rf_daily
    if n_full >= 2:
        ex_std = float(np.std(excess_daily, ddof=1))
        sharpe = (
            float((np.mean(excess_daily) / ex_std) * np.sqrt(obs_per_year))
            if ex_std > 1e-12
            else 0.0
        )
        downside = np.minimum(excess_daily, 0.0)
        down_dev = float(np.sqrt(np.mean(downside**2)))
        sortino = (
            float((np.mean(excess_daily) / down_dev) * np.sqrt(obs_per_year))
            if down_dev > 1e-12
            else 0.0
        )
    else:
        sharpe = 0.0
        sortino = 0.0

    calmar = float(twr_ann_pct / abs(max_dd_pct)) if max_dd_pct < -1e-6 else 0.0

    series_df = pd.DataFrame(
        {
            "TWR_Pct": twr_pct,
            "Drawdown_Pct": drawdown_pct,
        },
        index=idx,
    )

    beta = None
    alpha_ann_pct = None
    benchmark_total_pct = None
    benchmark_ann_pct = None
    relative_spread_pct = None

    if "Benchmark (%)" in df_hist.columns and not df_hist["Benchmark (%)"].dropna().empty:
        bench_pct = df_hist["Benchmark (%)"].ffill().bfill().astype(float)
        if fx_s is not None and float(fx_s.iloc[0]) > 0:
            bench_wealth = (1.0 + (bench_pct / 100.0)) * (fx_s / float(fx_s.iloc[0]))
            bench_pct = (bench_wealth - 1.0) * 100.0
        else:
            bench_wealth = 1.0 + (bench_pct / 100.0)
        series_df["Benchmark_Pct"] = bench_pct
        b_r = bench_wealth.pct_change().fillna(0.0).to_numpy()

        final_b_wealth = float(bench_wealth.iloc[-1])
        if is_annualized and years > 0:
            if final_b_wealth > 0:
                bench_ann_pct = ((final_b_wealth ** (1.0 / years)) - 1.0) * 100.0
            else:
                bench_ann_pct = -100.0
        else:
            bench_ann_pct = float(bench_pct.iloc[-1])

        b_full = b_r[full_mask]
        if len(b_full) >= 2:
            var_b = float(np.var(b_full, ddof=1))
            beta = (
                float(np.cov(r_full, b_full, ddof=1)[0, 1] / var_b)
                if var_b > 1e-12
                else 0.0
            )
            if is_annualized:
                rf_for_alpha_pct = eff_rf * 100.0
            else:
                period_years = max(total_span_days, 1) / 365.25
                rf_for_alpha_pct = (
                    (((1.0 + eff_rf) ** period_years) - 1.0) * 100.0
                    if eff_rf > -1.0
                    else (eff_rf * period_years * 100.0)
                )
            alpha_ann_pct = twr_ann_pct - (
                rf_for_alpha_pct + beta * (bench_ann_pct - rf_for_alpha_pct)
            )
        else:
            beta = 0.0
            alpha_ann_pct = 0.0

        benchmark_total_pct = float(bench_pct.iloc[-1])
        benchmark_ann_pct = bench_ann_pct
        relative_spread_pct = twr_total_pct - benchmark_total_pct

    metrics = {
        "twr_total_pct": twr_total_pct,
        "twr_ann_pct": twr_ann_pct,
        "ann_vol_pct": ann_vol_pct,
        "max_drawdown_pct": max_dd_pct,
        "current_drawdown_pct": current_dd_pct,
        "peak_date": peak_date,
        "trough_date": trough_date,
        "recovery_date": recovery_date,
        "recovery_days": recovery_days,
        "sharpe_ratio": sharpe,
        "sortino_ratio": sortino,
        "calmar_ratio": calmar,
        "beta": beta,
        "alpha_ann_pct": alpha_ann_pct,
        "benchmark_total_pct": benchmark_total_pct,
        "benchmark_ann_pct": benchmark_ann_pct,
        "relative_spread_pct": relative_spread_pct,
        "active_days": n_active,
        "risk_free_rate_pct": round(eff_rf * 100.0, 4),
    }
    return {"series": series_df, "metrics": metrics}


def compute_trade_scorecard(
    portfolio_transactions: dict,
    asset_names: dict,
    currency: str = "USD",
) -> dict:
    """Compute realized win rate, profit factor, payoff ratio, holding period, and best/worst trades."""
    ccy_norm = str(currency or "USD").strip().upper()
    trades = []

    for ticker, txs in portfolio_transactions.items():
        first_buy_dt = None
        lots: deque[dict] = deque()
        for tx in txs:
            action = str(tx.get("Action", "")).upper()
            try:
                dt = datetime.strptime(str(tx["Date"]).strip(), "%Y-%m-%d").date()
            except ValueError:
                dt = pd.to_datetime(tx["Date"]).date()

            if action in ("BUY", "DRIP"):
                if first_buy_dt is None:
                    first_buy_dt = dt
                lot_qty = abs(float(tx.get("Quantity") or 0.0))
                if lot_qty > 0.0:
                    lots.append({"qty": lot_qty, "date": dt})
            elif action == "SPLIT":
                try:
                    ratio = float(tx.get("Ratio") or 1.0)
                except (TypeError, ValueError):
                    ratio = 1.0
                if ratio > 0.0:
                    for lot in lots:
                        lot["qty"] *= ratio
            elif action == "SELL":
                cost_removed = abs(float(tx.get("Total_Cost") or 0.0))
                pnl_usd = float(tx.get("Realized_Profit") or 0.0)
                roi_pct = (pnl_usd / cost_removed * 100.0) if cost_removed > 0 else 0.0
                is_fifo = str(tx.get("Cost_Method") or "").strip().upper() == "FIFO"
                sell_qty = abs(float(tx.get("Quantity") or 0.0))
                raw_sell_ratio_pct = tx.get("Sell_Ratio_Pct")
                if is_fifo and lots and sell_qty > 0.0:
                    rem = sell_qty
                    weighted_days = 0.0
                    consumed = 0.0
                    while rem > 1e-12 and lots:
                        head = lots[0]
                        age_days = max(0, (dt - head["date"]).days)
                        if head["qty"] <= rem + 1e-12:
                            take = head["qty"]
                            rem -= take
                            lots.popleft()
                        else:
                            take = rem
                            head["qty"] -= take
                            rem = 0.0
                        weighted_days += take * age_days
                        consumed += take
                    hold_days = (
                        int(round(weighted_days / consumed))
                        if consumed > 0.0
                        else ((dt - first_buy_dt).days if first_buy_dt is not None else 0)
                    )
                elif lots:
                    total_lot_qty = sum(lot["qty"] for lot in lots)
                    if total_lot_qty > 0.0:
                        weighted_days = sum(
                            lot["qty"] * max(0, (dt - lot["date"]).days)
                            for lot in lots
                        )
                        hold_days = int(round(weighted_days / total_lot_qty))
                        if raw_sell_ratio_pct is not None:
                            sr = max(0.0, min(1.0, float(raw_sell_ratio_pct) / 100.0))
                        elif sell_qty > 0.0:
                            sr = max(0.0, min(1.0, sell_qty / total_lot_qty))
                        else:
                            sr = 0.0
                        keep_frac = max(0.0, 1.0 - sr)
                        for lot in lots:
                            lot["qty"] *= keep_frac
                    else:
                        hold_days = (dt - first_buy_dt).days if first_buy_dt is not None else 0
                else:
                    hold_days = (dt - first_buy_dt).days if first_buy_dt is not None else 0
                trades.append(
                    {
                        "ticker": ticker,
                        "asset": asset_names.get(ticker, ticker),
                        "date": tx["Date"],
                        "pnl_usd": pnl_usd,
                        "cost_removed_usd": cost_removed,
                        "roi_pct": roi_pct,
                        "holding_days": max(0, hold_days),
                        "sell_ratio_pct": float(raw_sell_ratio_pct if raw_sell_ratio_pct is not None else 100.0),
                    }
                )
                if float(tx.get("Running_Qty") or 0.0) <= QTY_ZERO_EPS:
                    first_buy_dt = None
                    lots.clear()

    total_sells = len(trades)
    if total_sells == 0:
        return {
            "currency": ccy_norm,
            "total_sells": 0,
            "wins": 0,
            "losses": 0,
            "breakeven": 0,
            "win_rate_pct": 0.0,
            "gross_win_usd": 0.0,
            "gross_loss_usd": 0.0,
            "profit_factor": 0.0,
            "avg_win_usd": 0.0,
            "avg_loss_usd": 0.0,
            "avg_win_pct": 0.0,
            "avg_loss_pct": 0.0,
            "payoff_ratio": 0.0,
            "avg_holding_days": 0.0,
            "best_trade": None,
            "worst_trade": None,
            "trades": [],
        }

    wins = [t for t in trades if t["pnl_usd"] > 1e-4]
    losses = [t for t in trades if t["pnl_usd"] < -1e-4]
    breakeven = total_sells - len(wins) - len(losses)

    gross_win = sum(t["pnl_usd"] for t in wins)
    gross_loss = abs(sum(t["pnl_usd"] for t in losses))
    win_rate = (len(wins) / total_sells) * 100.0

    if gross_loss > 1e-9:
        profit_factor = gross_win / gross_loss
    elif gross_win > 0:
        profit_factor = float("inf")
    else:
        profit_factor = 0.0

    avg_win_usd = (gross_win / len(wins)) if wins else 0.0
    avg_loss_usd = (gross_loss / len(losses)) if losses else 0.0
    avg_win_pct = (sum(t["roi_pct"] for t in wins) / len(wins)) if wins else 0.0
    avg_loss_pct = (
        (sum(t["roi_pct"] for t in losses) / len(losses)) if losses else 0.0
    )
    if avg_loss_usd > 1e-9:
        payoff_ratio = avg_win_usd / avg_loss_usd
    elif avg_win_usd > 1e-9:
        payoff_ratio = float("inf")
    else:
        payoff_ratio = 0.0
    avg_holding_days = sum(t["holding_days"] for t in trades) / total_sells

    best_trade = max(trades, key=lambda t: t["pnl_usd"])
    worst_trade = min(trades, key=lambda t: t["pnl_usd"])

    trades_sorted = sorted(trades, key=lambda t: t["date"])
    return {
        "currency": ccy_norm,
        "total_sells": total_sells,
        "wins": len(wins),
        "losses": len(losses),
        "breakeven": breakeven,
        "win_rate_pct": win_rate,
        "gross_win_usd": gross_win,
        "gross_loss_usd": gross_loss,
        "profit_factor": profit_factor,
        "avg_win_usd": avg_win_usd,
        "avg_loss_usd": avg_loss_usd,
        "avg_win_pct": avg_win_pct,
        "avg_loss_pct": avg_loss_pct,
        "payoff_ratio": payoff_ratio,
        "avg_holding_days": avg_holding_days,
        "best_trade": best_trade,
        "worst_trade": worst_trade,
        "trades": trades_sorted,
    }


def classify_watchlist_alert(
    price: float | None,
    target_buy: float | None,
    target_sell: float | None,
) -> tuple[str, float | None]:
    """Return (alert_status, dist_to_buy_pct)."""
    if price is None or not math.isfinite(float(price)) or float(price) <= 0:
        return ("WATCHING", None)

    p = float(price)
    dist_to_buy_pct = None
    if target_buy is not None and float(target_buy) > 0:
        tb = float(target_buy)
        dist_to_buy_pct = ((p - tb) / tb) * 100.0
        if p <= tb:
            return ("BUY ZONE", dist_to_buy_pct)

    if target_sell is not None and float(target_sell) > 0:
        ts = float(target_sell)
        if p >= ts:
            return ("SELL ZONE", dist_to_buy_pct)

    if dist_to_buy_pct is not None and 0.0 < dist_to_buy_pct <= 5.0:
        return ("NEAR TARGET", dist_to_buy_pct)

    return ("WATCHING", dist_to_buy_pct)


def build_ta_trade_markers(
    tx_list: list[dict],
    ta_index: pd.DatetimeIndex,
    show_buy_sell: bool = True,
    show_drip: bool = True,
) -> list[dict]:
    """Build distinct TradingView markers for manual BUY, DRIP dividend reinvestment, and SELL."""
    if not tx_list or ta_index is None or len(ta_index) == 0:
        return []

    idx_norm = pd.DatetimeIndex(ta_index)
    if idx_norm.tz is not None:
        idx_norm = idx_norm.tz_localize(None)
    idx_norm = idx_norm.normalize().sort_values()

    min_dt = idx_norm[0]
    marker_buckets: dict[tuple[str, str], int] = {}

    for tx in tx_list:
        tx_dt = pd.to_datetime(tx["Date"]).tz_localize(None).normalize()
        if tx_dt < min_dt:
            continue

        action = str(tx.get("Action", "")).upper()
        if action == "DRIP":
            if not show_drip:
                continue
            side = "DRIP"
        elif action == "BUY":
            if not show_buy_sell:
                continue
            side = "BUY"
        elif action == "SELL":
            if not show_buy_sell:
                continue
            side = "SELL"
        elif action == "SPLIT":
            if not show_buy_sell:
                continue
            side = "SPLIT"
        else:
            continue

        pos = int(idx_norm.searchsorted(tx_dt, side="left"))
        if pos >= len(idx_norm):
            pos = len(idx_norm) - 1
        snap_str = idx_norm[pos].strftime("%Y-%m-%d")
        key = (snap_str, side)
        marker_buckets[key] = marker_buckets.get(key, 0) + 1

    side_priority = {"SPLIT": 0, "BUY": 1, "DRIP": 2, "SELL": 3}
    markers = []
    for (snap_str, side), count in sorted(
        marker_buckets.items(), key=lambda kv: (kv[0][0], side_priority.get(kv[0][1], 9))
    ):
        if side == "BUY":
            markers.append(
                {
                    "time": snap_str,
                    "position": "belowBar",
                    "color": "#00E676",
                    "shape": "arrowUp",
                    "text": f"{count}× BUY" if count > 1 else "BUY",
                }
            )
        elif side == "DRIP":
            markers.append(
                {
                    "time": snap_str,
                    "position": "belowBar",
                    "color": "#00B0FF",
                    "shape": "circle",
                    "text": f"{count}× DRIP" if count > 1 else "DRIP",
                }
            )
        elif side == "SPLIT":
            markers.append(
                {
                    "time": snap_str,
                    "position": "aboveBar",
                    "color": "#FFAB00",
                    "shape": "square",
                    "text": f"{count}× SPLIT" if count > 1 else "SPLIT",
                }
            )
        else:
            markers.append(
                {
                    "time": snap_str,
                    "position": "aboveBar",
                    "color": "#FF3B69",
                    "shape": "arrowDown",
                    "text": f"{count}× SELL" if count > 1 else "SELL",
                }
            )

    return markers
