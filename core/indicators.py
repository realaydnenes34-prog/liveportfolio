import math
import numpy as np
import pandas as pd


def compute_sma(series: pd.Series, window: int) -> pd.Series:
    """Simple Moving Average."""
    return series.astype(float).rolling(window=window, min_periods=window).mean()


def compute_ema(series: pd.Series, window: int) -> pd.Series:
    """Exponential Moving Average."""
    return series.astype(float).ewm(span=window, min_periods=window, adjust=False).mean()


def compute_bollinger_bands(
    series: pd.Series, window: int = 20, num_std: float = 2.0
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Return (upper_band, middle_sma, lower_band)."""
    s = series.astype(float)
    mid = s.rolling(window=window, min_periods=window).mean()
    std = s.rolling(window=window, min_periods=window).std(ddof=0)
    upper = mid + num_std * std
    lower = mid - num_std * std
    return upper, mid, lower


def compute_rsi(series: pd.Series, period: int = 14) -> pd.Series:
    """Wilder-smoothed Relative Strength Index (0-100)."""
    s = series.astype(float)
    delta = s.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)

    avg_gain = gain.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()

    rsi = pd.Series(np.nan, index=s.index, dtype=float)
    valid = avg_gain.notna() & avg_loss.notna()
    both_zero = valid & (avg_gain <= 1e-12) & (avg_loss <= 1e-12)
    zero_loss = valid & (avg_loss <= 1e-12) & (avg_gain > 1e-12)
    normal = valid & (avg_loss > 1e-12)

    rsi.loc[both_zero] = 50.0
    rsi.loc[zero_loss] = 100.0
    rs = avg_gain.loc[normal] / avg_loss.loc[normal]
    rsi.loc[normal] = 100.0 - (100.0 / (1.0 + rs))
    return rsi.clip(lower=0.0, upper=100.0)


def compute_macd(
    series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Return (macd_line, signal_line, histogram)."""
    s = series.astype(float)
    ema_fast = s.ewm(span=fast, min_periods=fast, adjust=False).mean()
    ema_slow = s.ewm(span=slow, min_periods=slow, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(
        span=signal, min_periods=signal, adjust=False
    ).mean()
    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram


def classify_rsi_signal(rsi_val: float | None) -> tuple[str, str]:
    """Classify 14-day RSI into (label, css_state)."""
    if rsi_val is None:
        return ("-", "neu")
    try:
        v = float(rsi_val)
    except (TypeError, ValueError):
        return ("-", "neu")
    if not math.isfinite(v):
        return ("-", "neu")
    if v < 30.0:
        return ("OVERSOLD", "pos")
    if v > 70.0:
        return ("OVERBOUGHT", "neg")
    return ("NEUTRAL", "neu")
