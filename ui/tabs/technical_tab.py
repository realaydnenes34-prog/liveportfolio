import pandas as pd
import streamlit as st

from config.settings import ASSET_NAMES, TA_SUPPORTED_TICKERS
from services.market_data import fetch_ta_history
from ui.charts import render_terminal_timeseries_chart


def render_technical_tab(portfolio_transactions: dict) -> None:
    """Render Tab 4: Live Market & Technical Analysis Terminal."""
    st.markdown("#### Live Market & Technical Analysis Terminal")

    c_sel1, c_sel2, c_sel3, c_sel4 = st.columns([2, 1.1, 1.2, 1.7])

    with c_sel1:
        selected_ta_ticker = st.selectbox(
            "Instrument",
            options=TA_SUPPORTED_TICKERS,
            format_func=lambda x: ASSET_NAMES.get(x, x),
        )
    with c_sel2:
        period_labels = {
            "1mo": "1M",
            "3mo": "3M",
            "6mo": "6M",
            "1y": "1Y",
            "2y": "2Y",
        }
        ta_period = st.selectbox(
            "Timeframe",
            options=list(period_labels.keys()),
            index=3,
            format_func=lambda p: period_labels.get(p, p.upper()),
        )
    with c_sel3:
        ta_chart_type = st.radio(
            "Chart Style",
            options=["Area Curve", "Candlestick"],
            horizontal=True,
        )
    with c_sel4:
        show_layers = st.multiselect(
            "Technical Overlays",
            options=["SMA 20", "SMA 50", "My Trade Markers"],
            default=["SMA 20", "My Trade Markers"],
        )

    try:
        try:
            ta_df = fetch_ta_history(selected_ta_ticker, ta_period)
        except ValueError:
            ta_df = pd.DataFrame()

        if not ta_df.empty:
            ta_df = ta_df.copy()
            ta_df.index = pd.to_datetime(ta_df.index).tz_localize(None).normalize()
            ta_df = ta_df[~ta_df.index.duplicated(keep="last")].sort_index()

            if selected_ta_ticker == "GC=F":
                for col in ["Open", "High", "Low", "Close"]:
                    ta_df[col] = ta_df[col] / 31.1035
                unit_label = "USD / Gram"
                ta_curr_symbol = "$"
            elif selected_ta_ticker.endswith(".IS"):
                unit_label = "TRY (₺)"
                ta_curr_symbol = "₺"
            else:
                unit_label = "USD ($)"
                ta_curr_symbol = "$"

            ta_df["SMA20"] = ta_df["Close"].rolling(window=20).mean()
            ta_df["SMA50"] = ta_df["Close"].rolling(window=50).mean()

            is_candle = ta_chart_type == "Candlestick"
            if is_candle:
                ohlc_clean = ta_df.dropna(subset=["Open", "High", "Low", "Close"])
                ta_series_data = [
                    {
                        "time": dt.strftime("%Y-%m-%d"),
                        "open": float(row["Open"]),
                        "high": float(row["High"]),
                        "low": float(row["Low"]),
                        "close": float(row["Close"]),
                    }
                    for dt, row in ohlc_clean.iterrows()
                ]
            else:
                close_clean = ta_df["Close"].dropna()
                ta_series_data = [
                    {"time": dt.strftime("%Y-%m-%d"), "value": float(val)}
                    for dt, val in close_clean.items()
                ]

            ta_overlays = []
            if "SMA 20" in show_layers:
                sma20_clean = ta_df["SMA20"].dropna()
                if not sma20_clean.empty:
                    ta_overlays.append(
                        {
                            "name": "SMA 20",
                            "data": [
                                {"time": dt.strftime("%Y-%m-%d"), "value": float(val)}
                                for dt, val in sma20_clean.items()
                            ],
                            "color": "#FFAB00",
                            "line_style": "solid",
                            "line_type": "curved",
                            "line_width": 1.6,
                            "role": "overlay",
                        }
                    )
            if "SMA 50" in show_layers:
                sma50_clean = ta_df["SMA50"].dropna()
                if not sma50_clean.empty:
                    ta_overlays.append(
                        {
                            "name": "SMA 50",
                            "data": [
                                {"time": dt.strftime("%Y-%m-%d"), "value": float(val)}
                                for dt, val in sma50_clean.items()
                            ],
                            "color": "#00B0FF",
                            "line_style": "solid",
                            "line_type": "curved",
                            "line_width": 1.6,
                            "role": "overlay",
                        }
                    )

            ta_markers = []
            if (
                "My Trade Markers" in show_layers
                and selected_ta_ticker in portfolio_transactions
                and not ta_df.empty
            ):
                marker_buckets = {}
                for tx in portfolio_transactions[selected_ta_ticker]:
                    tx_dt = pd.to_datetime(tx["Date"]).tz_localize(None).normalize()
                    if tx_dt >= ta_df.index.min():
                        closest_idx = ta_df.index.get_indexer(
                            [tx_dt], method="nearest"
                        )[0]
                        snap_str = ta_df.index[closest_idx].strftime("%Y-%m-%d")
                        qty_val = tx.get("Quantity", 0)
                        if qty_val > 0:
                            key = (snap_str, "BUY")
                            marker_buckets[key] = marker_buckets.get(key, 0) + 1
                        elif qty_val < 0:
                            key = (snap_str, "SELL")
                            marker_buckets[key] = marker_buckets.get(key, 0) + 1

                for (snap_str, side), count in sorted(marker_buckets.items()):
                    if side == "BUY":
                        ta_markers.append(
                            {
                                "time": snap_str,
                                "position": "belowBar",
                                "color": "#00E676",
                                "shape": "arrowUp",
                                "text": f"{count}× BUY" if count > 1 else "BUY",
                            }
                        )
                    else:
                        ta_markers.append(
                            {
                                "time": snap_str,
                                "position": "aboveBar",
                                "color": "#FF3B69",
                                "shape": "arrowDown",
                                "text": f"{count}× SELL" if count > 1 else "SELL",
                            }
                        )

            render_terminal_timeseries_chart(
                title=ASSET_NAMES.get(selected_ta_ticker, selected_ta_ticker),
                subtitle=f"{unit_label} • Period: {period_labels.get(ta_period, ta_period.upper())}",
                series_data=ta_series_data,
                chart_type="candlestick" if is_candle else "area",
                currency_symbol=ta_curr_symbol,
                signed_value=False,
                primary_name=selected_ta_ticker,
                secondary_series=ta_overlays,
                markers=ta_markers,
                show_timeframes=False,
                privacy_mode=False,
                height=510,
            )
        else:
            st.warning("No historical chart data found for the selected instrument.")
    except Exception as exc:
        st.error(f"Error loading technical analysis chart: {str(exc)}")
