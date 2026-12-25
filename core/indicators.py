import math
import numpy as np
import pandas as pd


def compute_sma(series: pd.Series, window: int) -> pd.Series:
    """Simple Moving Average."""
    return series.astype(float).rolling(window=window, min_periods=window).mean()


def _sma_seeded_ema(values: np.ndarray, window: int) -> np.ndarray:
    """Compute EMA seeded with the SMA of the first `window` finite observations."""
    n = len(values)
    out = np.full(n, np.nan, dtype=float)
    if window <= 0 or n == 0:
        return out
    finite_idxs = [i for i in range(n) if np.isfinite(values[i])]
    if len(finite_idxs) < window:
        return out
    seed_idxs = finite_idxs[:window]
    seed_pos = seed_idxs[-1]
    prev = float(np.mean(values[seed_idxs]))
    out[seed_pos] = prev
    alpha = 2.0 / (window + 1.0)
    for i in finite_idxs[window:]:
        prev = alpha * float(values[i]) + (1.0 - alpha) * prev
        out[i] = prev
    return out


def compute_ema(series: pd.Series, window: int) -> pd.Series:
    """Exponential Moving Average seeded with initial window SMA."""
    s = series.astype(float)
    out = _sma_seeded_ema(s.to_numpy(dtype=float), window)
    return pd.Series(out, index=s.index, dtype=float)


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
    """Wilder-smoothed Relative Strength Index (0-100) seeded with initial period SMA."""
    s = series.astype(float)
    rsi = pd.Series(np.nan, index=s.index, dtype=float)
    if period <= 0 or len(s) <= period:
        return rsi

    delta = s.diff()
    gain = delta.clip(lower=0.0).to_numpy(dtype=float)
    loss = (-delta).clip(lower=0.0).to_numpy(dtype=float)

    n = len(s)
    avg_gain = np.full(n, np.nan, dtype=float)
    avg_loss = np.full(n, np.nan, dtype=float)

    # Collect valid price-change indices (skipping initial NaN from diff() or missing bars)
    valid_idxs = [i for i in range(n) if np.isfinite(gain[i]) and np.isfinite(loss[i])]
    if len(valid_idxs) < period:
        return rsi

    seed_idxs = valid_idxs[:period]
    seed_pos = seed_idxs[-1]
    prev_ag = float(np.mean(gain[seed_idxs]))
    prev_al = float(np.mean(loss[seed_idxs]))
    avg_gain[seed_pos] = prev_ag
    avg_loss[seed_pos] = prev_al

    for i in valid_idxs[period:]:
        prev_ag = ((prev_ag * (period - 1)) + gain[i]) / period
        prev_al = ((prev_al * (period - 1)) + loss[i]) / period
        avg_gain[i] = prev_ag
        avg_loss[i] = prev_al

    valid = np.isfinite(avg_gain) & np.isfinite(avg_loss)
    both_zero = valid & (avg_gain <= 1e-12) & (avg_loss <= 1e-12)
    zero_loss = valid & (avg_loss <= 1e-12) & (avg_gain > 1e-12)
    zero_gain = valid & (avg_gain <= 1e-12) & (avg_loss > 1e-12)
    normal = valid & (avg_gain > 1e-12) & (avg_loss > 1e-12)

    out = np.full(n, np.nan, dtype=float)
    out[both_zero] = 50.0
    out[zero_loss] = 100.0
    out[zero_gain] = 0.0
    rs = avg_gain[normal] / avg_loss[normal]
    out[normal] = 100.0 - (100.0 / (1.0 + rs))
    return pd.Series(out, index=s.index, dtype=float).clip(lower=0.0, upper=100.0)


def compute_macd(
    series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Return (macd_line, signal_line, histogram) using SMA-seeded EMAs."""
    s = series.astype(float)
    ema_fast = compute_ema(s, fast)
    ema_slow = compute_ema(s, slow)
    macd_line = ema_fast - ema_slow
    signal_line = compute_ema(macd_line, signal)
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
