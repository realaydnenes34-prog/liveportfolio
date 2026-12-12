from datetime import timedelta, timezone

TZ_TR = timezone(timedelta(hours=3))

ASSET_METADATA = {
    "GC=F": {
        "name": "XAU/g • Physical Gold (Gram)",
        "short": "XAU/g",
        "asset_class": "Commodity",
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
    "CCOLA.IS": {
        "name": "CCOLA • Coca-Cola Icecek",
        "short": "CCOLA",
        "asset_class": "BIST Equity",
        "native_currency": "TRY",
    },
    "CGCAM.IS": {
        "name": "CGCAM • Cagdas Cam Industry",
        "short": "CGCAM",
        "asset_class": "BIST Equity",
        "native_currency": "TRY",
    },
    "ALTIN.IS": {
        "name": "ALTIN.S1 • Turkish Mint Gold Certificate",
        "short": "ALTIN.S1",
        "asset_class": "Commodity",
        "native_currency": "TRY",
    },
    "IOG": {
        "name": "IOG • Is Portfolio Silver Fund",
        "short": "IOG",
        "asset_class": "TEFAS Fund",
        "native_currency": "TRY",
    },
    "HSL": {
        "name": "HSL • HSBC Money Market Fund",
        "short": "HSL",
        "asset_class": "TEFAS Fund",
        "native_currency": "TRY",
    },
    "AFA": {
        "name": "AFA • Ak Portfolio US Equity Fund",
        "short": "AFA",
        "asset_class": "TEFAS Fund",
        "native_currency": "TRY",
    },
    "HMG": {
        "name": "HMG • HSBC Absolute Return Equity Fund",
        "short": "HMG",
        "asset_class": "TEFAS Fund",
        "native_currency": "TRY",
    },
    "YKT": {
        "name": "YKT • Yapi Kredi Gold Fund",
        "short": "YKT",
        "asset_class": "TEFAS Fund",
        "native_currency": "TRY",
    },
    "IVY": {
        "name": "IVY • Istanbul Portfolio Blockchain Fund",
        "short": "IVY",
        "asset_class": "TEFAS Fund",
        "native_currency": "TRY",
    },
    "YAS": {
        "name": "YAS • Yapi Kredi Koc Holding Fund",
        "short": "YAS",
        "asset_class": "TEFAS Fund",
        "native_currency": "TRY",
    },
    "TMG": {
        "name": "TMG • Is Portfolio Foreign Equity Fund",
        "short": "TMG",
        "asset_class": "TEFAS Fund",
        "native_currency": "TRY",
    },
    "PPS": {
        "name": "PPS • Pusula Portfolio Equity Fund",
        "short": "PPS",
        "asset_class": "TEFAS Fund",
        "native_currency": "TRY",
    },
    "USD_NEMA": {
        "name": "YIELD • Brokerage Cash Yield (USD & TRY)",
        "short": "YIELD",
        "asset_class": "Cash Yield",
        "native_currency": "USD",
    },
}

ASSET_NAMES = {k: v["name"] for k, v in ASSET_METADATA.items()}
ASSET_CLASSES = {k: v["asset_class"] for k, v in ASSET_METADATA.items()}

NON_YF_TICKERS = {
    "IOG",
    "YKT",
    "IVY",
    "YAS",
    "TMG",
    "AFA",
    "HMG",
    "HSL",
    "PPS",
    "USD_NEMA",
}
US_STOCK_TICKERS = {"GRID"}
TA_SUPPORTED_TICKERS = ["GRID", "GC=F", "ASELS.IS", "CCOLA.IS", "CGCAM.IS", "ALTIN.IS"]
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
