from datetime import timedelta, timezone

TZ_TR = timezone(timedelta(hours=3))

ASSET_METADATA = {
    "GC=F": {
        "name": "XAU/g • Physical Gold (Gram)",
        "short": "XAU/g",
        "asset_class": "Commodity",
        "native_currency": "USD",
    },
    "QQQ": {
        "name": "QQQ • Invesco NASDAQ 100 ETF",
        "short": "QQQ",
        "asset_class": "US ETF",
        "native_currency": "USD",
    },
    "MSFT": {
        "name": "MSFT • Microsoft Corporation",
        "short": "MSFT",
        "asset_class": "US Equity",
        "native_currency": "USD",
    },
    "NVDA": {
        "name": "NVDA • NVIDIA Corporation",
        "short": "NVDA",
        "asset_class": "US Equity",
        "native_currency": "USD",
    },
    "GRID": {
        "name": "GRID • First Trust NASDAQ Clean Edge ETF",
        "short": "GRID",
        "asset_class": "US ETF",
        "native_currency": "USD",
    },
    "ASELS.IS": {
        "name": "ASELS • Aselsan Defense Industries",
        "short": "ASELS",
        "asset_class": "BIST Equity",
        "native_currency": "TRY",
    },
    "THYAO.IS": {
        "name": "THYAO • Turkish Airlines",
        "short": "THYAO",
        "asset_class": "BIST Equity",
        "native_currency": "TRY",
    },
    "IOG": {
        "name": "IOG • Sample Manual / TEFAS Fund",
        "short": "IOG",
        "asset_class": "TEFAS Fund",
        "native_currency": "TRY",
    },
    "SPY": {
        "name": "SPY • SPDR S&P 500 ETF Trust",
        "short": "SPY",
        "asset_class": "US ETF",
        "native_currency": "USD",
    },
    "VOO": {
        "name": "VOO • Vanguard S&P 500 ETF",
        "short": "VOO",
        "asset_class": "US ETF",
        "native_currency": "USD",
    },
    "AAPL": {
        "name": "AAPL • Apple Inc.",
        "short": "AAPL",
        "asset_class": "US Equity",
        "native_currency": "USD",
    },
    "USD_NEMA": {
        "name": "YIELD • Brokerage Cash Yield (USD & TRY)",
        "short": "YIELD",
        "asset_class": "Cash Yield",
        "native_currency": "MULTI",
        "supported_currencies": ("USD", "TRY"),
    },
}

ASSET_NAMES = {k: v["name"] for k, v in ASSET_METADATA.items()}
ASSET_CLASSES = {k: v["asset_class"] for k, v in ASSET_METADATA.items()}

NON_YF_TICKERS = {"IOG", "USD_NEMA"}
US_STOCK_TICKERS = {
    "GRID", "QQQ", "MSFT", "NVDA", "SPY", "VOO", "AAPL",
    "AMZN", "GOOGL", "GOOG", "META", "TSLA", "AMD", "ARM",
    "AVGO", "NFLX", "JPM", "BRK-B", "V", "MA", "UNH", "JNJ",
    "XOM", "WMT", "COST", "PLTR", "COIN", "MSTR", "VTI", "VGT",
    "SCHD", "IVV", "IWM", "DIA", "XLK", "SMH", "SOXX", "ARKK",
    "TLT", "GLD", "SLV",
}
TA_SUPPORTED_TICKERS = ["QQQ", "MSFT", "GRID", "GC=F", "ASELS.IS", "THYAO.IS"]
US_DEFAULT_FEE = 1.50
DEFAULT_USD_TRY_FALLBACK = 46.85
TROY_OUNCE_TO_GRAM = 31.1035

BENCHMARK_OPTIONS = {
    "None": None,
    "S&P 500 (^GSPC)": "^GSPC",
    "NASDAQ 100 (^NDX)": "^NDX",
    "Gold Spot (GC=F)": "GC=F",
    "BIST 100 (XU100.IS)": "XU100.IS",
}

PLOTLY_CONFIG = {
    "displayModeBar": False,
    "displaylogo": False,
    "responsive": True,
    "scrollZoom": False,
}

# Institutional non-purple color palettes
ALLOCATION_COLORS = ["#2962FF", "#00E676", "#FFAB00", "#00B0FF", "#F97316", "#14B8A6"]
TAX_COLORS = ["#FF3B69", "#FFAB00", "#00B0FF", "#64748B"]

RISK_FREE_RATE = 0.04
RISK_FREE_RATE_TRY = 0.36  # TCMB 2026 1-week repo policy rate (36.0%); adjustable in sidebar


def get_default_risk_free_rate(currency_mode: str = "USD") -> float:
    return (
        RISK_FREE_RATE_TRY
        if str(currency_mode or "USD").strip().upper() == "TRY"
        else RISK_FREE_RATE
    )

DEFAULT_WATCHLIST = [
    {
        "ticker": "SPY",
        "name": "SPDR S&P 500 ETF Trust",
        "asset_class": "US ETF",
        "target_buy": 650.0,
        "target_sell": None,
    },
    {
        "ticker": "QQQ",
        "name": "Invesco QQQ Trust (NASDAQ 100)",
        "asset_class": "US ETF",
        "target_buy": 560.0,
        "target_sell": None,
    },
    {
        "ticker": "NVDA",
        "name": "NVIDIA Corporation",
        "asset_class": "US Equity",
        "target_buy": 140.0,
        "target_sell": None,
    },
    {
        "ticker": "AAPL",
        "name": "Apple Inc.",
        "asset_class": "US Equity",
        "target_buy": 220.0,
        "target_sell": None,
    },
    {
        "ticker": "GRID",
        "name": "First Trust NASDAQ Clean Edge ETF",
        "asset_class": "US ETF",
        "target_buy": 145.0,
        "target_sell": 200.0,
    },
    {
        "ticker": "THYAO.IS",
        "name": "Turkish Airlines",
        "asset_class": "BIST Equity",
        "target_buy": 280.0,
        "target_sell": None,
    },
    {
        "ticker": "ASELS.IS",
        "name": "Aselsan Defense Industries",
        "asset_class": "BIST Equity",
        "target_buy": 310.0,
        "target_sell": None,
    },
]
