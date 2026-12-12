import streamlit as st


def inject_global_styles() -> None:
    """Inject unified institutional dark brokerage CSS styling."""
    st.markdown(
        """
<style>
    /* Global Layout & Dark Surface Consistency */
    .stApp {
        background-color: #0B0E14;
        color: #F8FAFC;
    }
    .block-container {
        padding-top: 1.35rem;
        padding-bottom: 2.2rem;
    }

    /* Hide non-essential Streamlit chrome while preserving sidebar toggle button */
    #MainMenu,
    footer,
    [data-testid="stDeployButton"],
    [data-testid="stToolbarActions"] {
        display: none !important;
    }
    header[data-testid="stHeader"] {
        background: transparent !important;
    }

    /* Full-width Plotly charts & remove Plotly/Streamlit fullscreen toolbars */
    .js-plotly-plot, .plot-container, .svg-container {
        width: 100% !important;
    }
    [data-testid="stPlotlyChart"] .modebar,
    [data-testid="stPlotlyChart"] .modebar-container,
    [data-testid="stElementContainer"]:has([data-testid="stPlotlyChart"]) [data-testid="stElementToolbar"],
    [data-testid="stElementContainer"]:has([data-testid="stPlotlyChart"]) [data-testid="StyledFullScreenButton"],
    [class*="st-key-chart_card_"] [data-testid="stElementToolbar"],
    [class*="st-key-chart_card_"] [data-testid="StyledFullScreenButton"] {
        display: none !important;
    }

    /* Institutional Dark Terminal Chart Cards */
    [class*="st-key-chart_card_"] {
        background: linear-gradient(180deg, #161B28 0%, #131722 100%);
        border: 1px solid rgba(255, 255, 255, 0.08);
        border-radius: 12px;
        padding: 18px 20px 12px 20px;
        box-shadow: 0 8px 24px rgba(0, 0, 0, 0.22);
        margin-bottom: 14px;
    }
    .chart-card-header {
        display: flex;
        align-items: flex-start;
        justify-content: space-between;
        gap: 12px;
        margin-bottom: 8px;
    }
    .chart-card-titles {
        display: flex;
        flex-direction: column;
        gap: 3px;
        min-width: 0;
    }
    .chart-card-title {
        color: #9AA4B2;
        font-size: 0.74rem;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.08em;
        line-height: 1.25;
    }
    .chart-card-sub {
        color: #7A8699;
        font-size: 0.76rem;
        font-weight: 500;
        line-height: 1.3;
    }
    iframe[title="streamlit_components_v1.html"],
    [data-testid="stCustomComponentV1"] iframe,
    [data-testid="stHtml"] iframe {
        border: none !important;
        display: block;
    }

    /* Top Live Market Ticker Bar */
    .ticker-bar {
        display: flex;
        flex-wrap: wrap;
        gap: 14px 20px;
        background: linear-gradient(180deg, #161B28 0%, #131722 100%);
        border: 1px solid rgba(255, 255, 255, 0.09);
        border-radius: 10px;
        padding: 10px 16px;
        margin-bottom: 18px;
        font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
        font-size: 0.80rem;
        align-items: center;
        box-shadow: 0 4px 16px rgba(0, 0, 0, 0.18);
    }
    .ticker-item {
        display: inline-flex;
        align-items: center;
        gap: 7px;
        min-width: 0;
    }
    .ticker-label {
        color: #8A96A8;
        font-weight: 600;
        font-size: 0.73rem;
        letter-spacing: 0.04em;
    }
    .ticker-val {
        color: #F8FAFC;
        font-weight: 700;
        overflow-wrap: anywhere;
    }
    .tk-delta {
        font-size: 0.71rem;
        font-weight: 600;
        padding: 1px 6px;
        border-radius: 4px;
        font-variant-numeric: tabular-nums;
    }
    .tk-pos {
        color: #00E676;
        background: rgba(0, 230, 118, 0.12);
    }
    .tk-neg {
        color: #FF3B69;
        background: rgba(255, 59, 105, 0.12);
    }
    .tk-neu {
        color: #9AA4B2;
        background: rgba(148, 163, 184, 0.12);
    }

    /* Market Status Pills */
    .mkt-group {
        display: inline-flex;
        align-items: center;
        gap: 6px;
    }
    .mkt-pill {
        display: inline-flex;
        align-items: center;
        gap: 5px;
        padding: 2px 8px;
        border-radius: 999px;
        background: rgba(255, 255, 255, 0.04);
        border: 1px solid rgba(255, 255, 255, 0.08);
        font-size: 0.69rem;
        font-weight: 700;
        color: #CBD5E1;
        letter-spacing: 0.04em;
    }
    .mkt-dot {
        width: 7px;
        height: 7px;
        border-radius: 50%;
        display: inline-block;
        flex-shrink: 0;
    }
    .mkt-dot.open {
        background-color: #00E676;
        box-shadow: 0 0 6px rgba(0, 230, 118, 0.6);
    }
    .mkt-dot.extended {
        background-color: #FFAB00;
        box-shadow: 0 0 6px rgba(255, 171, 0, 0.5);
    }
    .mkt-dot.closed {
        background-color: #64748B;
    }
    .privacy-pill {
        display: inline-flex;
        align-items: center;
        gap: 5px;
        padding: 2px 9px;
        border-radius: 999px;
        background: rgba(41, 98, 255, 0.16);
        border: 1px solid rgba(41, 98, 255, 0.36);
        color: #93C5FD;
        font-size: 0.69rem;
        font-weight: 700;
        letter-spacing: 0.04em;
    }
    .workspace-pill {
        display: inline-flex;
        align-items: center;
        gap: 5px;
        padding: 2px 9px;
        border-radius: 999px;
        font-size: 0.69rem;
        font-weight: 700;
        letter-spacing: 0.04em;
        white-space: nowrap;
    }
    .workspace-pill.demo {
        background: rgba(255, 171, 0, 0.14);
        border: 1px solid rgba(255, 171, 0, 0.38);
        color: #FCD34D;
    }
    .workspace-pill.personal {
        background: rgba(0, 230, 118, 0.14);
        border: 1px solid rgba(0, 230, 118, 0.38);
        color: #6EE7B7;
    }
    .ticker-sync {
        margin-left: auto;
    }

    /* KPI Strip Cards */
    .kpi-grid {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(195px, 1fr));
        gap: 14px;
        margin-bottom: 22px;
    }
    .kpi-card {
        background: linear-gradient(180deg, #161B28 0%, #131722 100%);
        border: 1px solid rgba(255, 255, 255, 0.09);
        border-radius: 10px;
        padding: 16px 18px;
        box-shadow: 0 4px 14px rgba(0, 0, 0, 0.14);
        transition: border-color 0.18s ease, transform 0.18s ease;
        min-width: 0;
    }
    .kpi-card:hover {
        border-color: rgba(255, 255, 255, 0.18);
    }
    .kpi-title {
        color: #8E9BAE;
        font-size: 0.72rem;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.07em;
        margin-bottom: 8px;
        overflow-wrap: anywhere;
    }
    .kpi-value {
        color: #FFFFFF;
        font-size: 1.40rem;
        font-weight: 700;
        font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
        font-variant-numeric: tabular-nums;
        line-height: 1.2;
        margin-bottom: 8px;
        overflow-wrap: anywhere;
    }
    .kpi-sub {
        display: inline-block;
        font-size: 0.74rem;
        font-weight: 600;
        font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
        padding: 3px 8px;
        border-radius: 5px;
        max-width: 100%;
        white-space: normal;
        overflow-wrap: anywhere;
    }
    .pos-badge {
        color: #00E676;
        background: rgba(0, 230, 118, 0.14);
    }
    .neg-badge {
        color: #FF3B69;
        background: rgba(255, 59, 105, 0.14);
    }
    .neu-badge {
        color: #B0B8C4;
        background: rgba(176, 184, 196, 0.13);
    }

    /* Active Position Brokerage Cards */
    .section-kicker {
        color: #8E9BAE;
        font-size: 0.74rem;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.08em;
        margin: 4px 0 10px 0;
    }
    .pos-grid {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
        gap: 14px;
        margin-bottom: 20px;
    }
    .pos-card {
        background: linear-gradient(180deg, #171D2B 0%, #131722 100%);
        border: 1px solid rgba(255, 255, 255, 0.09);
        border-radius: 12px;
        padding: 18px 20px;
        box-shadow: 0 6px 20px rgba(0, 0, 0, 0.18);
        display: flex;
        flex-direction: column;
        gap: 14px;
        min-width: 0;
    }
    .pos-grid.single-pos .pos-card {
        display: grid;
        grid-template-columns: minmax(250px, 1.3fr) minmax(280px, 1.5fr) minmax(240px, 1.15fr);
        align-items: center;
        gap: 22px;
    }
    .pos-identity {
        display: flex;
        flex-direction: column;
        gap: 8px;
        min-width: 0;
    }
    .pos-top-line {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 10px;
        flex-wrap: wrap;
    }
    .pos-ticker-wrap {
        display: flex;
        align-items: center;
        gap: 8px;
        flex-wrap: wrap;
    }
    .pos-symbol {
        font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
        font-size: 1.08rem;
        font-weight: 800;
        color: #FFFFFF;
        letter-spacing: 0.03em;
    }
    .pos-class-pill {
        font-size: 0.67rem;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.05em;
        padding: 2px 8px;
        border-radius: 999px;
        background: rgba(41, 98, 255, 0.15);
        color: #93C5FD;
        border: 1px solid rgba(41, 98, 255, 0.3);
    }
    .pos-name {
        color: #9AA4B2;
        font-size: 0.79rem;
        font-weight: 500;
        line-height: 1.3;
    }
    .pos-price-row {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 12px;
        flex-wrap: wrap;
    }
    .pos-price-block {
        display: flex;
        align-items: baseline;
        gap: 8px;
        flex-wrap: wrap;
    }
    .pos-live-price {
        font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
        font-size: 1.28rem;
        font-weight: 700;
        color: #FFFFFF;
        font-variant-numeric: tabular-nums;
    }
    .pos-sparkline {
        display: flex;
        flex-direction: column;
        align-items: flex-end;
        gap: 2px;
    }
    .pos-spark-label {
        font-size: 0.64rem;
        color: #7A8699;
        text-transform: uppercase;
        letter-spacing: 0.06em;
        font-weight: 600;
    }
    .pos-metrics-grid {
        display: grid;
        grid-template-columns: repeat(2, minmax(0, 1fr));
        gap: 10px 14px;
        background: rgba(11, 14, 20, 0.45);
        border: 1px solid rgba(255, 255, 255, 0.05);
        border-radius: 9px;
        padding: 12px 14px;
    }
    .pos-metric-item {
        display: flex;
        flex-direction: column;
        gap: 2px;
        min-width: 0;
    }
    .pos-metric-lbl {
        color: #7A8699;
        font-size: 0.68rem;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.05em;
    }
    .pos-metric-val {
        color: #F8FAFC;
        font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
        font-size: 0.88rem;
        font-weight: 700;
        font-variant-numeric: tabular-nums;
        overflow-wrap: anywhere;
    }
    .pos-metric-val.pos { color: #00E676; }
    .pos-metric-val.neg { color: #FF3B69; }
    .pos-ranges-col {
        display: flex;
        flex-direction: column;
        gap: 12px;
        min-width: 0;
    }
    .pos-range-wrap {
        display: flex;
        flex-direction: column;
        gap: 6px;
    }
    .pos-range-head {
        display: flex;
        justify-content: space-between;
        align-items: center;
        font-size: 0.69rem;
        color: #8E9BAE;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.05em;
    }
    .pos-range-track {
        position: relative;
        height: 6px;
        border-radius: 999px;
        background: rgba(148, 163, 184, 0.18);
        margin: 2px 0;
    }
    .pos-range-fill {
        position: absolute;
        left: 0;
        top: 0;
        bottom: 0;
        border-radius: 999px;
        background: linear-gradient(90deg, #2962FF, #00E676);
    }
    .pos-range-dot {
        position: absolute;
        top: 50%;
        width: 10px;
        height: 10px;
        border-radius: 50%;
        background: #FFFFFF;
        border: 2px solid #2962FF;
        transform: translate(-50%, -50%);
        box-shadow: 0 0 8px rgba(41, 98, 255, 0.7);
    }
    .pos-avg-tick {
        position: absolute;
        top: -3px;
        width: 2px;
        height: 12px;
        background: #FFAB00;
        transform: translateX(-50%);
        border-radius: 1px;
    }
    .pos-range-labels {
        display: flex;
        justify-content: space-between;
        font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
        font-size: 0.71rem;
        color: #CBD5E1;
    }
    .pos-weight-bar {
        height: 5px;
        border-radius: 999px;
        background: rgba(148, 163, 184, 0.16);
        overflow: hidden;
    }
    .pos-weight-fill {
        height: 100%;
        border-radius: 999px;
        background: #2962FF;
    }

    /* Primary & Sub Navigation Bars (Lazy Section Switchers) */
    .st-key-primary_nav_wrap {
        background: linear-gradient(180deg, #161B28 0%, #131722 100%);
        border: 1px solid rgba(255, 255, 255, 0.08);
        border-radius: 10px;
        padding: 8px 10px;
        margin-bottom: 18px;
        box-shadow: 0 4px 16px rgba(0, 0, 0, 0.16);
    }
    .st-key-primary_nav_wrap [data-testid="stButtonGroup"] > div,
    [class*="st-key-sub_nav_"] [data-testid="stButtonGroup"] > div {
        flex-wrap: wrap;
        gap: 6px;
    }
    .st-key-primary_nav_wrap button,
    [class*="st-key-sub_nav_"] button {
        font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace !important;
        font-size: 0.76rem !important;
        font-weight: 700 !important;
        letter-spacing: 0.04em !important;
    }
    [class*="st-key-sub_nav_"] {
        margin-bottom: 12px;
    }

    /* Tabs */
    .stTabs [data-baseweb="tab-list"] {
        gap: 18px;
        border-bottom: 1px solid rgba(132, 142, 156, 0.22);
    }
    .stTabs [data-baseweb="tab"] {
        height: 44px;
        font-weight: 600;
        font-size: 0.81rem;
        letter-spacing: 0.04em;
    }

    /* Phase 2: Benchmark Alpha/Beta Strip, Trade Scorecard, TA Fundamentals Strip & Watchlist Pills */
    .benchmark-strip,
    .fund-strip {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
        gap: 10px;
        background: linear-gradient(180deg, #161B28 0%, #131722 100%);
        border: 1px solid rgba(255, 255, 255, 0.08);
        border-radius: 10px;
        padding: 12px 16px;
        margin-bottom: 12px;
        box-shadow: 0 4px 14px rgba(0, 0, 0, 0.14);
    }
    .bench-item,
    .fund-item {
        display: flex;
        flex-direction: column;
        gap: 3px;
        min-width: 0;
    }
    .bench-lbl,
    .fund-lbl {
        color: #8A96A8;
        font-size: 0.68rem;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.06em;
    }
    .bench-val,
    .fund-val {
        color: #F8FAFC;
        font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
        font-size: 0.94rem;
        font-weight: 700;
        font-variant-numeric: tabular-nums;
        overflow-wrap: anywhere;
    }
    .bench-val.pos, .fund-val.pos { color: #00E676; }
    .bench-val.neg, .fund-val.neg { color: #FF3B69; }
    .bench-sub,
    .fund-sub {
        color: #7A8699;
        font-size: 0.71rem;
        font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
    }
    .scorecard-panel {
        background: linear-gradient(180deg, #161B28 0%, #131722 100%);
        border: 1px solid rgba(255, 255, 255, 0.08);
        border-radius: 12px;
        padding: 18px 20px;
        box-shadow: 0 8px 24px rgba(0, 0, 0, 0.22);
        display: flex;
        flex-direction: column;
        gap: 12px;
        height: 100%;
    }
    .trade-hl-row {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 10px;
        padding: 10px 12px;
        border-radius: 8px;
        background: rgba(11, 14, 20, 0.5);
        border: 1px solid rgba(255, 255, 255, 0.06);
    }
    .trade-hl-left {
        display: flex;
        flex-direction: column;
        gap: 2px;
        min-width: 0;
    }
    .trade-hl-kicker {
        font-size: 0.66rem;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.06em;
        color: #8A96A8;
    }
    .trade-hl-name {
        font-size: 0.83rem;
        font-weight: 600;
        color: #F8FAFC;
        overflow-wrap: anywhere;
    }
    .trade-hl-meta {
        font-size: 0.70rem;
        color: #7A8699;
        font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
    }
    .trade-hl-val {
        font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
        font-size: 0.90rem;
        font-weight: 700;
        text-align: right;
        white-space: nowrap;
        font-variant-numeric: tabular-nums;
    }
    .trade-hl-val.pos { color: #00E676; }
    .trade-hl-val.neg { color: #FF3B69; }
    .alert-pill {
        display: inline-block;
        padding: 2px 8px;
        border-radius: 999px;
        font-size: 0.69rem;
        font-weight: 700;
        letter-spacing: 0.04em;
    }
    .alert-pill.buy { color: #00E676; background: rgba(0, 230, 118, 0.14); }
    .alert-pill.near { color: #FFAB00; background: rgba(255, 171, 0, 0.14); }
    .alert-pill.sell { color: #FF3B69; background: rgba(255, 59, 105, 0.14); }
    .alert-pill.watch { color: #9AA4B2; background: rgba(148, 163, 184, 0.12); }

    /* ================= RESPONSIVE / MOBILE ================= */
    @media (max-width: 960px) {
        .pos-grid.single-pos .pos-card {
            grid-template-columns: 1fr;
            gap: 14px;
        }
    }

    @media (max-width: 768px) {
        .block-container {
            padding-top: 3.1rem;
            padding-left: 0.8rem !important;
            padding-right: 0.8rem !important;
        }

        [class*="st-key-chart_card_"] {
            padding: 14px 12px 10px 12px;
        }

        [data-testid="stHorizontalBlock"] {
            flex-wrap: wrap !important;
            gap: 0.5rem !important;
        }
        [data-testid="stHorizontalBlock"] > [data-testid="stColumn"],
        [data-testid="stHorizontalBlock"] > [data-testid="column"] {
            flex: 1 1 100% !important;
            width: 100% !important;
            min-width: 100% !important;
        }

        .ticker-bar {
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 10px 14px;
            padding: 10px 12px;
            font-size: 0.72rem;
        }
        .ticker-item {
            flex-direction: column;
            align-items: flex-start;
            gap: 2px;
        }
        .ticker-sync {
            margin-left: 0;
        }

        .kpi-grid,
        .benchmark-strip,
        .fund-strip {
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 10px;
        }
        .kpi-card {
            padding: 12px 12px;
        }
        .kpi-title {
            font-size: 0.65rem;
            letter-spacing: 0.03em;
        }
        .kpi-value {
            font-size: 1.05rem;
        }
        .kpi-sub {
            font-size: 0.66rem;
            padding: 2px 6px;
        }

        .pos-grid {
            grid-template-columns: 1fr;
        }
        .pos-card {
            padding: 14px;
        }

        .stTabs [data-baseweb="tab-list"] {
            gap: 6px;
            overflow-x: auto;
            flex-wrap: nowrap;
        }
        .stTabs [data-baseweb="tab"] {
            white-space: nowrap;
            font-size: 0.72rem;
            padding: 0 6px;
            flex-shrink: 0;
        }

        .block-container h4 {
            font-size: 1.02rem;
        }
        .block-container h5 {
            font-size: 0.92rem;
        }

        .st-key-heatmap_scroll {
            overflow-x: auto;
            -webkit-overflow-scrolling: touch;
        }
        .st-key-heatmap_scroll > [data-testid="stElementContainer"] {
            min-width: 720px;
        }
    }

    @media (max-width: 360px) {
        .kpi-grid,
        .benchmark-strip,
        .fund-strip {
            grid-template-columns: 1fr;
        }
        .ticker-bar {
            grid-template-columns: 1fr;
        }
        .pos-metrics-grid {
            grid-template-columns: 1fr;
        }
    }
</style>
        """,
        unsafe_allow_html=True,
    )
