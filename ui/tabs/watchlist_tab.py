import pandas as pd
import streamlit as st

from core.analytics import classify_watchlist_alert
from core.formatters import apply_table_styles, style_pnl_cells
from core.indicators import classify_rsi_signal
from services.market_data import fetch_watchlist_data
from services.workspace import persist_workspace_store


def _style_alert_cells(val) -> str:
    s = str(val or "")
    if s == "BUY ZONE":
        return "color: #00E676; font-weight: 700;"
    if s == "NEAR TARGET":
        return "color: #FFAB00; font-weight: 700;"
    if s == "SELL ZONE":
        return "color: #FF3B69; font-weight: 700;"
    return "color: #9AA4B2; font-weight: 600;"


def _style_rsi_signal(val) -> str:
    s = str(val or "")
    if s == "OVERSOLD":
        return "color: #00E676; font-weight: 700;"
    if s == "OVERBOUGHT":
        return "color: #FF3B69; font-weight: 700;"
    return "color: #9AA4B2;"


def render_watchlist_tab(
    store_data: dict | list[dict],
    open_tickers: set[str],
    default_watchlist: list[dict],
    workspace_mode: str = "DEMO",
    store_rev: int = 0,
    cache_nonce: int = 0,
    on_navigate=None,
) -> None:
    """Render Tab 4: Live Watchlist & Target Price Monitor."""
    st.markdown("#### Live Watchlist & Target Price Monitor")

    if isinstance(store_data, list):
        store_obj = {"watchlist": store_data}
    else:
        store_obj = store_data
        if not isinstance(store_obj.get("watchlist"), list):
            store_obj["watchlist"] = [dict(item) for item in default_watchlist]
    watchlist_items = store_obj["watchlist"]

    symbols = tuple(item["ticker"] for item in watchlist_items if item.get("ticker"))
    tefas_syms = tuple(
        item["ticker"]
        for item in watchlist_items
        if item.get("ticker") and str(item.get("asset_class", "")) == "TEFAS Fund"
    )
    quotes = fetch_watchlist_data(
        symbols, cache_nonce=cache_nonce, tefas_symbols=tefas_syms
    )

    def _fmt_wl_price(val: float, sym: str) -> str:
        return f"{sym}{val:,.4f}" if 0 < abs(val) < 1.0 else f"{sym}{val:,.2f}"

    rows = []
    buy_zone_cnt = 0
    oversold_cnt = 0
    overbought_cnt = 0

    for item in watchlist_items:
        tkr = item["ticker"]
        q = quotes.get(tkr)
        t_buy = item.get("target_buy")
        t_sell = item.get("target_sell")
        is_held = tkr in open_tickers
        is_tefas_item = str(item.get("asset_class", "")) == "TEFAS Fund"

        if q:
            price = float(q["price"])
            c_1d = float(q["change_1d_pct"])
            c_1m = float(q["change_1m_pct"])
            rsi_val = q.get("rsi_14")
            rsi_lbl, _ = classify_rsi_signal(rsi_val)
            alert_lbl, dist_buy = classify_watchlist_alert(price, t_buy, t_sell)
            spark = q.get("sparkline_30d") or []
            curr = q.get("currency", "₺" if (is_tefas_item or tkr.endswith(".IS")) else "$")

            if alert_lbl == "BUY ZONE":
                buy_zone_cnt += 1
            if rsi_lbl == "OVERSOLD":
                oversold_cnt += 1
            elif rsi_lbl == "OVERBOUGHT":
                overbought_cnt += 1
        else:
            price = None
            c_1d = None
            c_1m = None
            rsi_val = None
            rsi_lbl = "-"
            alert_lbl = "WATCHING"
            dist_buy = None
            spark = []
            curr = "₺" if (is_tefas_item or tkr.endswith(".IS")) else "$"

        rows.append(
            {
                "Symbol": tkr,
                "Asset": item.get("name", tkr),
                "Class": item.get("asset_class", "Equity"),
                "Position": "HELD" if is_held else "WATCHING",
                "Price": _fmt_wl_price(price, curr) if price is not None else "N/A",
                "1D (%)": round(c_1d, 2) if c_1d is not None else None,
                "1M (%)": round(c_1m, 2) if c_1m is not None else None,
                "RSI (14)": round(rsi_val, 1) if rsi_val is not None else None,
                "RSI Signal": rsi_lbl,
                "Target Buy": _fmt_wl_price(float(t_buy), curr) if t_buy else "-",
                "Target Sell": _fmt_wl_price(float(t_sell), curr) if t_sell else "-",
                "Buy Dist (%)": round(dist_buy, 2) if dist_buy is not None else None,
                "Alert": alert_lbl,
                "30D Trend": spark if len(spark) >= 2 else [],
            }
        )

    wl_kpi_html = "".join(
        [
            '<div class="kpi-grid">',
            f'<div class="kpi-card"><div class="kpi-title">Tracked Symbols</div><div class="kpi-value">{len(watchlist_items)}</div><div class="kpi-sub neu-badge">US, BIST &amp; TEFAS Instruments</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">In Buy Zone</div><div class="kpi-value">{buy_zone_cnt}</div><div class="kpi-sub {"pos-badge" if buy_zone_cnt > 0 else "neu-badge"}">At or Below Target Buy</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">RSI Oversold (&lt;30)</div><div class="kpi-value">{oversold_cnt}</div><div class="kpi-sub {"pos-badge" if oversold_cnt > 0 else "neu-badge"}">Potential Value Entries</div></div>',
            f'<div class="kpi-card"><div class="kpi-title">RSI Overbought (&gt;70)</div><div class="kpi-value">{overbought_cnt}</div><div class="kpi-sub {"neg-badge" if overbought_cnt > 0 else "neu-badge"}">Extended Momentum</div></div>',
            "</div>",
        ]
    )
    st.markdown(wl_kpi_html, unsafe_allow_html=True)

    if rows:
        df_wl = pd.DataFrame(rows)
        styled_wl = apply_table_styles(
            df_wl,
            [
                (style_pnl_cells, ["1D (%)", "1M (%)"]),
                (_style_alert_cells, ["Alert"]),
                (_style_rsi_signal, ["RSI Signal"]),
            ],
        )

        st.dataframe(
            styled_wl,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Symbol": st.column_config.TextColumn("Symbol"),
                "Asset": st.column_config.TextColumn("Asset"),
                "Class": st.column_config.TextColumn("Class"),
                "Position": st.column_config.TextColumn("Position"),
                "Price": st.column_config.TextColumn("Market Price"),
                "1D (%)": st.column_config.NumberColumn("1D (%)", format="%.2f%%"),
                "1M (%)": st.column_config.NumberColumn("1M (%)", format="%.2f%%"),
                "RSI (14)": st.column_config.NumberColumn("RSI (14)", format="%.1f"),
                "RSI Signal": st.column_config.TextColumn("RSI Signal"),
                "Target Buy": st.column_config.TextColumn("Target Buy"),
                "Target Sell": st.column_config.TextColumn("Target Sell"),
                "Buy Dist (%)": st.column_config.NumberColumn(
                    "Dist to Buy (%)", format="%.2f%%"
                ),
                "Alert": st.column_config.TextColumn("Alert Status"),
                "30D Trend": st.column_config.LineChartColumn("30D Trend"),
            },
        )
    else:
        st.info("Your watchlist is currently empty.")

    if watchlist_items and on_navigate is not None:
        wl_syms = [item["ticker"] for item in watchlist_items if item.get("ticker")]
        wl_names_map = {
            item["ticker"]: f"{item['ticker']} • {item.get('name', item['ticker'])}"
            for item in watchlist_items
            if item.get("ticker")
        }
        wqa1, wqa2, wqa3 = st.columns([1.8, 1.0, 1.0])
        wqa_sym = wqa1.selectbox(
            "Watchlist Quick Action",
            options=wl_syms,
            format_func=lambda t: wl_names_map.get(t, t),
            key=f"wl_quick_nav_sym_{workspace_mode}",
            label_visibility="collapsed",
        )
        if wqa2.button(
            "Open Technical Analysis",
            use_container_width=True,
            key=f"wl_quick_ta_btn_{workspace_mode}",
        ):
            on_navigate("MARKETS & TA", "Technical Analysis", wqa_sym)
            st.rerun()
        if wqa3.button(
            "Simulate / Add Trade",
            use_container_width=True,
            key=f"wl_quick_tm_btn_{workspace_mode}",
        ):
            on_navigate("TRADES & REPORTS", "Trade Manager", wqa_sym)
            st.rerun()

    with st.expander("Add / Update / Remove Watchlist Symbols", expanded=False):
        m_col1, m_col2 = st.columns([1.3, 1.0])
        key_ns = f"{workspace_mode}_{store_rev}"

        with m_col1:
            with st.form(f"watchlist_add_form_{key_ns}", clear_on_submit=False):
                st.markdown("##### Add or Update Watchlist Symbol")
                st.caption(
                    "Target prices use the instrument's native quote currency ($ for US/Commodities, ₺ for BIST `.IS` & TEFAS funds)."
                )
                c1, c2 = st.columns(2)
                new_tkr = (
                    c1.text_input(
                        "Symbol (e.g. MSFT, TUPRS.IS, TLY)",
                        value="MSFT",
                        key=f"wl_sym_{key_ns}",
                    )
                    .upper()
                    .strip()
                )
                new_class = c2.selectbox(
                    "Asset Class",
                    options=["US Equity", "US ETF", "BIST Equity", "TEFAS Fund", "Commodity"],
                    key=f"wl_cls_{key_ns}",
                )
                new_name = st.text_input(
                    "Display Name (Optional)",
                    value="",
                    key=f"wl_name_{key_ns}",
                ).strip()
                c3, c4 = st.columns(2)
                new_buy = c3.number_input(
                    "Target Buy Price (Native Ccy, 0 = None)",
                    min_value=0.0,
                    value=0.0,
                    step=0.01,
                    format="%.4f",
                    key=f"wl_buy_{key_ns}",
                )
                new_sell = c4.number_input(
                    "Target Sell Price (Native Ccy, 0 = None)",
                    min_value=0.0,
                    value=0.0,
                    step=0.01,
                    format="%.4f",
                    key=f"wl_sell_{key_ns}",
                )
                submitted = st.form_submit_button(
                    "Save Symbol to Watchlist", use_container_width=True
                )
                if submitted and new_tkr:
                    t_buy_val = float(new_buy) if new_buy > 0 else None
                    t_sell_val = float(new_sell) if new_sell > 0 else None
                    if t_buy_val and t_sell_val and t_sell_val <= t_buy_val:
                        st.error(
                            "Target Sell price must be greater than Target Buy price."
                        )
                    else:
                        updated = False
                        for item in watchlist_items:
                            if item["ticker"] == new_tkr:
                                if new_name:
                                    item["name"] = new_name
                                item["asset_class"] = new_class
                                item["target_buy"] = t_buy_val
                                item["target_sell"] = t_sell_val
                                updated = True
                                break
                        if not updated:
                            watchlist_items.append(
                                {
                                    "ticker": new_tkr,
                                    "name": new_name or new_tkr,
                                    "asset_class": new_class,
                                    "target_buy": t_buy_val,
                                    "target_sell": t_sell_val,
                                }
                            )
                        ok, msg = persist_workspace_store(
                            store_obj,
                            workspace_mode,
                            commit_message=f"Update watchlist ({new_tkr})",
                        )
                        st.session_state["store_rev"] = (
                            int(st.session_state.get("store_rev", store_rev)) + 1
                        )
                        if ok:
                            st.toast(f"Watchlist saved ({msg}).")
                        else:
                            st.toast(f"Saved in session; sync failed ({msg}).")
                        st.rerun()

        with m_col2:
            st.markdown("##### Remove or Reset")
            if watchlist_items:
                rem_tkr = st.selectbox(
                    "Select Symbol to Remove",
                    options=[x["ticker"] for x in watchlist_items],
                    key=f"wl_rem_sym_{key_ns}",
                )
                if st.button(
                    "Remove Selected Symbol",
                    use_container_width=True,
                    key=f"wl_rem_btn_{key_ns}",
                ):
                    store_obj["watchlist"] = [
                        x for x in watchlist_items if x["ticker"] != rem_tkr
                    ]
                    ok, msg = persist_workspace_store(
                        store_obj,
                        workspace_mode,
                        commit_message=f"Remove {rem_tkr} from watchlist",
                    )
                    st.session_state["store_rev"] = (
                        int(st.session_state.get("store_rev", store_rev)) + 1
                    )
                    st.toast(
                        f"Removed {rem_tkr} ({msg})."
                        if ok
                        else f"Removed in session; sync failed ({msg})."
                    )
                    st.rerun()
            if st.button(
                "Reset Watchlist to Defaults",
                use_container_width=True,
                key=f"wl_reset_btn_{key_ns}",
            ):
                store_obj["watchlist"] = [dict(item) for item in default_watchlist]
                ok, msg = persist_workspace_store(
                    store_obj,
                    workspace_mode,
                    commit_message="Reset watchlist to defaults",
                )
                st.session_state["store_rev"] = (
                    int(st.session_state.get("store_rev", store_rev)) + 1
                )
                st.toast(
                    f"Watchlist reset ({msg})."
                    if ok
                    else f"Reset in session; sync failed ({msg})."
                )
                st.rerun()
