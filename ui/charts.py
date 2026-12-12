import html
import json
import math
import uuid
import streamlit as st
import streamlit.components.v1 as components


def _hex_to_rgba(hex_color: str, alpha: float) -> str:
    """Convert #RRGGBB hex string to rgba(r, g, b, alpha)."""
    c = (hex_color or "#00E676").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6:
        return f"rgba(0, 230, 118, {alpha})"
    try:
        r = int(c[0:2], 16)
        g = int(c[2:4], 16)
        b = int(c[4:6], 16)
        return f"rgba({r}, {g}, {b}, {alpha})"
    except ValueError:
        return f"rgba(0, 230, 118, {alpha})"


def _clean_series_points(points, chart_type: str = "area") -> list[dict]:
    """Deduplicate by date, filter non-finite values, and sort ascending by time."""
    if not points:
        return []

    by_date: dict[str, dict] = {}
    for pt in points:
        if not isinstance(pt, dict):
            continue
        raw_time = pt.get("time")
        if raw_time is None:
            continue
        time_str = str(raw_time).strip()[:10]
        if len(time_str) != 10:
            continue

        if chart_type == "candlestick":
            try:
                o = float(pt["open"])
                h = float(pt["high"])
                l = float(pt["low"])
                c = float(pt["close"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (
                math.isfinite(o)
                and math.isfinite(h)
                and math.isfinite(l)
                and math.isfinite(c)
            ):
                continue
            by_date[time_str] = {
                "time": time_str,
                "open": round(o, 4),
                "high": round(h, 4),
                "low": round(l, 4),
                "close": round(c, 4),
            }
        else:
            try:
                v = float(pt["value"])
            except (KeyError, TypeError, ValueError):
                continue
            if not math.isfinite(v):
                continue
            by_date[time_str] = {
                "time": time_str,
                "value": round(v, 4),
            }

    return [by_date[k] for k in sorted(by_date.keys())]


def _clean_histogram_points(points) -> list[dict]:
    """Clean and sort histogram points ({time, value, color}) ascending by time."""
    if not points:
        return []

    by_date: dict[str, dict] = {}
    for pt in points:
        if not isinstance(pt, dict):
            continue
        raw_time = pt.get("time")
        if raw_time is None:
            continue
        time_str = str(raw_time).strip()[:10]
        if len(time_str) != 10:
            continue
        try:
            v = float(pt["value"])
        except (KeyError, TypeError, ValueError):
            continue
        if not math.isfinite(v):
            continue
        item = {"time": time_str, "value": round(v, 4)}
        if pt.get("color"):
            item["color"] = str(pt["color"])
        by_date[time_str] = item

    return [by_date[k] for k in sorted(by_date.keys())]


def _clean_markers(markers) -> list[dict]:
    """Clean and strictly sort Lightweight Charts markers ascending by time."""
    if not markers:
        return []

    cleaned = []
    for m in markers:
        if not isinstance(m, dict):
            continue
        raw_time = m.get("time")
        if raw_time is None:
            continue
        time_str = str(raw_time).strip()[:10]
        if len(time_str) != 10:
            continue
        cleaned.append(
            {
                "time": time_str,
                "position": str(m.get("position", "belowBar")),
                "color": str(m.get("color", "#00E676")),
                "shape": str(m.get("shape", "arrowUp")),
                "text": str(m.get("text", "")),
            }
        )

    cleaned.sort(key=lambda item: item["time"])
    return cleaned


def _clean_price_lines(lines) -> list[dict]:
    """Clean horizontal price line configurations."""
    cleaned = []
    for ln in lines or []:
        if not isinstance(ln, dict):
            continue
        try:
            p = float(ln["price"])
        except (KeyError, TypeError, ValueError):
            continue
        if not math.isfinite(p):
            continue
        cleaned.append(
            {
                "price": round(p, 4),
                "color": str(ln.get("color", "#FFAB00")),
                "title": str(ln.get("title", "")),
                "line_style": str(ln.get("line_style", "dashed")),
                "line_width": float(ln.get("line_width", 1.5)),
            }
        )
    return cleaned


def _clean_oscillator(osc: dict | None) -> dict | None:
    """Clean optional bottom oscillator config (RSI or MACD)."""
    if not isinstance(osc, dict):
        return None
    osc_type = str(osc.get("type", "")).lower()
    if osc_type == "rsi":
        pts = _clean_series_points(osc.get("data", []), chart_type="area")
        if len(pts) < 2:
            return None
        return {
            "type": "rsi",
            "title": str(osc.get("title", "RSI (14)")),
            "data": pts,
            "overbought": float(osc.get("overbought", 70.0)),
            "oversold": float(osc.get("oversold", 30.0)),
        }
    if osc_type == "macd":
        macd_pts = _clean_series_points(osc.get("macd", []), chart_type="area")
        sig_pts = _clean_series_points(osc.get("signal", []), chart_type="area")
        hist_pts = _clean_histogram_points(osc.get("histogram", []))
        if len(macd_pts) < 2:
            return None
        return {
            "type": "macd",
            "title": str(osc.get("title", "MACD (12, 26, 9)")),
            "macd": macd_pts,
            "signal": sig_pts,
            "histogram": hist_pts,
        }
    return None


def build_sparkline_svg(
    values: list[float] | None, width: int = 128, height: int = 34
) -> str:
    """Build a crisp inline SVG sparkline with trend color and bottom fade."""
    clean_vals = []
    for v in values or []:
        try:
            fv = float(v)
            if math.isfinite(fv):
                clean_vals.append(fv)
        except (TypeError, ValueError):
            continue

    if len(clean_vals) < 2:
        mid_y = height / 2.0
        return (
            f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
            f'xmlns="http://www.w3.org/2000/svg">'
            f'<line x1="2" y1="{mid_y:.1f}" x2="{width - 2}" y2="{mid_y:.1f}" '
            f'stroke="#64748B" stroke-width="1.5" stroke-dasharray="3 3" opacity="0.7"/>'
            f"</svg>"
        )

    is_up = clean_vals[-1] >= clean_vals[0]
    stroke_color = "#00E676" if is_up else "#FF3B69"
    grad_id = f"sp_{uuid.uuid4().hex[:8]}"

    pad_x = 3.0
    pad_y = 4.0
    usable_w = max(width - 2 * pad_x, 1.0)
    usable_h = max(height - 2 * pad_y, 1.0)

    min_v = min(clean_vals)
    max_v = max(clean_vals)
    span = max_v - min_v

    coords = []
    n = len(clean_vals)
    for idx, val in enumerate(clean_vals):
        x = pad_x + (idx / (n - 1)) * usable_w
        if span <= 1e-12:
            y = height / 2.0
        else:
            norm = (val - min_v) / span
            y = pad_y + (1.0 - norm) * usable_h
        coords.append((x, y))

    polyline_pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
    first_x = coords[0][0]
    last_x, last_y = coords[-1]
    area_pts = f"{first_x:.1f},{height - 1} {polyline_pts} {last_x:.1f},{height - 1}"

    return (
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'xmlns="http://www.w3.org/2000/svg" style="display:block;overflow:visible;">'
        f"<defs>"
        f'<linearGradient id="{grad_id}" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0%" stop-color="{stroke_color}" stop-opacity="0.28"/>'
        f'<stop offset="100%" stop-color="{stroke_color}" stop-opacity="0.0"/>'
        f"</linearGradient>"
        f"</defs>"
        f'<polygon points="{area_pts}" fill="url(#{grad_id})"/>'
        f'<polyline points="{polyline_pts}" fill="none" stroke="{stroke_color}" '
        f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>'
        f'<circle cx="{last_x:.1f}" cy="{last_y:.1f}" r="2.4" fill="{stroke_color}"/>'
        f"</svg>"
    )


_TS_CHART_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<style>
  * {
    box-sizing: border-box;
  }
  html, body {
    height: 100%;
    width: 100%;
    margin: 0;
    padding: 0;
    background: transparent;
    overflow: hidden;
    font-family: -apple-system, BlinkMacSystemFont, 'Inter', 'Segoe UI', Roboto, sans-serif;
    color: #F8FAFC;
    -webkit-font-smoothing: antialiased;
  }
  .tv-card {
    height: 100%;
    width: 100%;
    display: flex;
    flex-direction: column;
    background: linear-gradient(180deg, #161B28 0%, #131722 100%);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 12px;
    padding: 16px 20px 10px 20px;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.22);
  }
  .tv-header {
    display: flex;
    flex-direction: column;
    gap: 10px;
    margin-bottom: 10px;
    flex-shrink: 0;
  }
  .tv-top-row {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }
  .tv-title-group {
    display: flex;
    flex-direction: column;
    gap: 3px;
    min-width: 0;
  }
  .tv-title {
    color: #9AA4B2;
    font-size: 0.74rem;
    font-weight: 700;
    letter-spacing: 0.06em;
    line-height: 1.25;
  }
  .tv-subtitle {
    color: #7A8699;
    font-size: 0.76rem;
    font-weight: 500;
    line-height: 1.3;
  }
  .tv-tf-group {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    background: #0D111A;
    border: 1px solid rgba(255, 255, 255, 0.07);
    border-radius: 8px;
    padding: 3px;
    flex-shrink: 0;
  }
  .tv-tf-btn {
    appearance: none;
    border: none;
    background: transparent;
    color: #848E9C;
    font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
    font-size: 0.72rem;
    font-weight: 600;
    padding: 5px 10px;
    border-radius: 6px;
    cursor: pointer;
    transition: background-color 0.15s ease, color 0.15s ease;
    letter-spacing: 0.03em;
  }
  .tv-tf-btn:hover {
    color: #F8FAFC;
    background: rgba(255, 255, 255, 0.05);
  }
  .tv-tf-btn.active {
    background: #2962FF;
    color: #FFFFFF;
    box-shadow: 0 2px 8px rgba(41, 98, 255, 0.35);
  }
  .tv-overlay-pills {
    display: inline-flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    flex-shrink: 0;
  }
  .tv-passive-pill {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 3px 9px;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(255, 255, 255, 0.07);
    color: #CBD5E1;
    font-size: 0.70rem;
    font-weight: 600;
    font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
  }
  .tv-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    display: inline-block;
    flex-shrink: 0;
  }
  .tv-readout-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }
  .tv-readout-left {
    display: flex;
    align-items: baseline;
    flex-wrap: wrap;
    gap: 10px;
    min-width: 0;
  }
  .tv-main-val {
    font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
    font-size: 1.52rem;
    font-weight: 700;
    color: #FFFFFF;
    line-height: 1.15;
    font-variant-numeric: tabular-nums;
  }
  .tv-delta-pill {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
    font-size: 0.76rem;
    font-weight: 600;
    padding: 3px 8px;
    border-radius: 5px;
    font-variant-numeric: tabular-nums;
  }
  .tv-delta-pill.pos {
    color: #00E676;
    background: rgba(0, 230, 118, 0.14);
  }
  .tv-delta-pill.neg {
    color: #FF3B69;
    background: rgba(255, 59, 105, 0.14);
  }
  .tv-delta-pill.neu {
    color: #B0B8C4;
    background: rgba(176, 184, 196, 0.14);
  }
  .tv-ohlc-row {
    display: inline-flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
    font-size: 0.72rem;
    color: #9AA4B2;
  }
  .tv-ohlc-item b {
    color: #E2E8F0;
    font-weight: 600;
  }
  .tv-readout-right {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    margin-left: auto;
  }
  .tv-chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: rgba(255, 255, 255, 0.035);
    border: 1px solid rgba(255, 255, 255, 0.06);
    border-radius: 6px;
    padding: 3px 8px;
    font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
    font-size: 0.72rem;
    color: #CBD5E1;
    font-variant-numeric: tabular-nums;
  }
  .tv-chip-val {
    color: #FFFFFF;
    font-weight: 700;
  }
  .tv-date-pill {
    font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
    font-size: 0.72rem;
    font-weight: 600;
    color: #9AA4B2;
    background: #0D111A;
    border: 1px solid rgba(255, 255, 255, 0.07);
    border-radius: 6px;
    padding: 3px 9px;
    font-variant-numeric: tabular-nums;
  }
  .tv-canvas-wrap {
    flex: 1 1 auto;
    min-height: 200px;
    width: 100%;
    position: relative;
  }
  .tv-osc-sep {
    display: flex;
    align-items: center;
    justify-content: space-between;
    border-top: 1px solid rgba(255, 255, 255, 0.07);
    padding: 6px 2px 3px 2px;
    margin-top: 4px;
    flex-shrink: 0;
    font-family: 'SF Mono', 'Roboto Mono', ui-monospace, monospace;
    font-size: 0.70rem;
  }
  .tv-osc-title {
    color: #8E9BAE;
    font-weight: 700;
    letter-spacing: 0.05em;
  }
  .tv-osc-val {
    color: #E2E8F0;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
  }
  .tv-osc-wrap {
    height: 120px;
    width: 100%;
    flex-shrink: 0;
    position: relative;
  }
  .tv-fallback {
    display: flex;
    align-items: center;
    justify-content: center;
    height: 100%;
    color: #9AA4B2;
    font-size: 0.84rem;
    text-align: center;
    padding: 16px;
  }
  @media (max-width: 640px) {
    .tv-card {
      padding: 14px 12px 8px 12px;
    }
    .tv-tf-group {
      width: 100%;
      justify-content: space-between;
    }
    .tv-tf-btn {
      flex: 1 1 auto;
      text-align: center;
      padding: 5px 4px;
      font-size: 0.68rem;
    }
    .tv-main-val {
      font-size: 1.24rem;
    }
    .tv-readout-right {
      margin-left: 0;
    }
  }
</style>
</head>
<body>
  <div class="tv-card">
    <div class="tv-header">
      <div class="tv-top-row">
        <div class="tv-title-group">
          <div class="tv-title" id="tv-title"></div>
          <div class="tv-subtitle" id="tv-subtitle"></div>
        </div>
        <div id="tv-top-right"></div>
      </div>
      <div class="tv-readout-row">
        <div class="tv-readout-left">
          <span class="tv-main-val" id="tv-main-val">-</span>
          <span class="tv-delta-pill neu" id="tv-delta-pill"></span>
          <span class="tv-ohlc-row" id="tv-ohlc-row" style="display:none;"></span>
        </div>
        <div class="tv-readout-right" id="tv-readout-right">
          <span id="tv-chips" style="display:inline-flex;align-items:center;flex-wrap:wrap;gap:6px;"></span>
          <span class="tv-date-pill" id="tv-date-pill">-</span>
        </div>
      </div>
    </div>
    <div class="tv-canvas-wrap" id="tv-canvas-wrap"></div>
    <div class="tv-osc-sep" id="tv-osc-sep" style="display:none;">
      <span class="tv-osc-title" id="tv-osc-title"></span>
      <span class="tv-osc-val" id="tv-osc-val">-</span>
    </div>
    <div class="tv-osc-wrap" id="tv-osc-wrap" style="display:none;"></div>
  </div>

  <script>
    (function () {
      const CONFIG = __CHART_CONFIG_JSON__;

      const MONTHS_EN = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

      const titleEl = document.getElementById('tv-title');
      const subtitleEl = document.getElementById('tv-subtitle');
      const topRightEl = document.getElementById('tv-top-right');
      const mainValEl = document.getElementById('tv-main-val');
      const deltaPillEl = document.getElementById('tv-delta-pill');
      const ohlcRowEl = document.getElementById('tv-ohlc-row');
      const chipsEl = document.getElementById('tv-chips');
      const datePillEl = document.getElementById('tv-date-pill');
      const canvasWrap = document.getElementById('tv-canvas-wrap');
      const oscSepEl = document.getElementById('tv-osc-sep');
      const oscTitleEl = document.getElementById('tv-osc-title');
      const oscValEl = document.getElementById('tv-osc-val');
      const oscWrap = document.getElementById('tv-osc-wrap');

      titleEl.textContent = CONFIG.title || '';
      if (CONFIG.subtitle) {
        subtitleEl.textContent = CONFIG.subtitle;
      } else {
        subtitleEl.style.display = 'none';
      }

      function formatTimeStr(t) {
        if (!t) return '-';
        if (typeof t === 'string') {
          const parts = t.split('-');
          if (parts.length === 3) {
            const yr = parts[0];
            const mo = parseInt(parts[1], 10);
            const dy = parseInt(parts[2], 10);
            if (!Number.isNaN(mo) && mo >= 1 && mo <= 12 && !Number.isNaN(dy)) {
              return MONTHS_EN[mo - 1] + ' ' + dy + ', ' + yr;
            }
          }
          return t;
        }
        if (typeof t === 'object' && t.year && t.month && t.day) {
          return (MONTHS_EN[t.month - 1] || t.month) + ' ' + t.day + ', ' + t.year;
        }
        return String(t);
      }

      function timeKey(t) {
        if (!t) return '';
        if (typeof t === 'string') return t.slice(0, 10);
        if (typeof t === 'object' && t.year && t.month && t.day) {
          const mm = String(t.month).padStart(2, '0');
          const dd = String(t.day).padStart(2, '0');
          return t.year + '-' + mm + '-' + dd;
        }
        return String(t);
      }

      function formatValue(val, sym, signed, ignorePrivacy) {
        if (CONFIG.privacyMode && !ignorePrivacy) return '•••••';
        if (val === null || val === undefined || !Number.isFinite(val)) return '-';
        if (CONFIG.valueSuffix === '%') {
          const sign = (signed && val > 1e-4) ? '+' : (val < -1e-4 ? '-' : '');
          return sign + Math.abs(val).toFixed(2) + '%';
        }
        const absVal = Math.abs(val);
        if (absVal < 1e-4) return sym + '0.00';
        const decimals = absVal > 0 && absVal < 0.01 ? 4 : 2;
        const formatted = absVal.toLocaleString('en-US', {
          minimumFractionDigits: decimals,
          maximumFractionDigits: decimals,
        });
        if (val < 0) return '-' + sym + formatted;
        if (signed) return '+' + sym + formatted;
        return sym + formatted;
      }

      function getPrimaryNumeric(pt) {
        if (!pt) return null;
        return CONFIG.chartType === 'candlestick' ? pt.close : pt.value;
      }

      function showLoadError() {
        canvasWrap.innerHTML = '<div class="tv-fallback">Chart component failed to load. Please refresh the page.</div>';
      }

      const primaryData = CONFIG.seriesData || [];
      if (!primaryData.length) {
        canvasWrap.innerHTML = '<div class="tv-fallback">No chart data available.</div>';
        return;
      }

      let activeRange = 'ALL';
      const TF_OPTIONS = [
        { key: '1M', label: '1M' },
        { key: '3M', label: '3M' },
        { key: '6M', label: '6M' },
        { key: 'YTD', label: 'YTD' },
        { key: 'ALL', label: 'ALL' },
      ];
      const TF_LABELS = { '1M': '1 Month', '3M': '3 Months', '6M': '6 Months', 'YTD': 'Year to Date', 'ALL': 'All Time' };

      const tfButtons = {};
      if (CONFIG.showTimeframes) {
        const tfGroup = document.createElement('div');
        tfGroup.className = 'tv-tf-group';
        TF_OPTIONS.forEach((opt) => {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'tv-tf-btn' + (opt.key === activeRange ? ' active' : '');
          btn.textContent = opt.label;
          btn.dataset.range = opt.key;
          btn.addEventListener('click', () => setRange(opt.key));
          tfGroup.appendChild(btn);
          tfButtons[opt.key] = btn;
        });
        topRightEl.appendChild(tfGroup);
      } else {
        const pillBox = document.createElement('div');
        pillBox.className = 'tv-overlay-pills';
        (CONFIG.passiveTags || []).forEach((tag) => {
          const pill = document.createElement('span');
          pill.className = 'tv-passive-pill';
          const dot = document.createElement('span');
          dot.className = 'tv-dot';
          dot.style.backgroundColor = tag.color || '#9AA4B2';
          pill.appendChild(dot);
          const lbl = document.createElement('span');
          lbl.textContent = tag.label;
          pill.appendChild(lbl);
          pillBox.appendChild(pill);
        });
        if ((CONFIG.passiveTags || []).length) {
          topRightEl.appendChild(pillBox);
        }
      }

      const secondaryConfigs = CONFIG.secondarySeries || [];
      const secondaryMaps = secondaryConfigs.map((sec) => {
        const mp = new Map();
        (sec.data || []).forEach((pt) => mp.set(pt.time, pt.value));
        return mp;
      });
      const costIndex = secondaryConfigs.findIndex((s) => s.role === 'cost');
      const benchIndex = secondaryConfigs.findIndex((s) => s.role === 'benchmark');

      const chipEls = secondaryConfigs.map((sec) => {
        const chip = document.createElement('span');
        chip.className = 'tv-chip';
        const dot = document.createElement('span');
        dot.className = 'tv-dot';
        dot.style.backgroundColor = sec.color || '#FFAB00';
        const nameSpan = document.createElement('span');
        nameSpan.textContent = sec.name + ':';
        const valSpan = document.createElement('span');
        valSpan.className = 'tv-chip-val';
        valSpan.textContent = '-';
        chip.appendChild(dot);
        chip.appendChild(nameSpan);
        chip.appendChild(valSpan);
        chipsEl.appendChild(chip);
        return valSpan;
      });

      const oscCfg = CONFIG.oscillator || null;
      const rsiMap = new Map();
      const macdMap = new Map();
      const sigMap = new Map();
      const histMap = new Map();
      if (oscCfg) {
        oscSepEl.style.display = 'flex';
        oscWrap.style.display = 'block';
        oscTitleEl.textContent = oscCfg.title || '';
        if (oscCfg.type === 'rsi') {
          (oscCfg.data || []).forEach((pt) => rsiMap.set(pt.time, pt.value));
        } else if (oscCfg.type === 'macd') {
          (oscCfg.macd || []).forEach((pt) => macdMap.set(pt.time, pt.value));
          (oscCfg.signal || []).forEach((pt) => sigMap.set(pt.time, pt.value));
          (oscCfg.histogram || []).forEach((pt) => histMap.set(pt.time, pt.value));
        }
      }

      function updateOscReadout(tKey) {
        if (!oscCfg) return;
        const targetKey = tKey || primaryData[primaryData.length - 1].time;
        if (oscCfg.type === 'rsi') {
          let val = rsiMap.get(targetKey);
          if (val === undefined && oscCfg.data.length) {
            val = oscCfg.data[oscCfg.data.length - 1].value;
          }
          if (val === undefined || !Number.isFinite(val)) {
            oscValEl.textContent = '-';
            return;
          }
          let tag = 'NEUTRAL';
          let col = '#CBD5E1';
          if (val >= (oscCfg.overbought || 70)) { tag = 'OVERBOUGHT'; col = '#FF3B69'; }
          else if (val <= (oscCfg.oversold || 30)) { tag = 'OVERSOLD'; col = '#00E676'; }
          oscValEl.innerHTML = val.toFixed(1) + ' <span style="color:' + col + ';">• ' + tag + '</span>';
        } else if (oscCfg.type === 'macd') {
          const m = macdMap.get(targetKey);
          const s = sigMap.get(targetKey);
          const h = histMap.get(targetKey);
          const mTxt = (m !== undefined && Number.isFinite(m)) ? m.toFixed(2) : '-';
          const sTxt = (s !== undefined && Number.isFinite(s)) ? s.toFixed(2) : '-';
          const hTxt = (h !== undefined && Number.isFinite(h)) ? (h >= 0 ? '+' : '') + h.toFixed(2) : '-';
          oscValEl.textContent = 'MACD: ' + mTxt + '  |  SIG: ' + sTxt + '  |  HIST: ' + hTxt;
        }
      }

      function getStartIndexForRange(rangeKey) {
        if (!primaryData.length || rangeKey === 'ALL') return 0;
        const lastStr = primaryData[primaryData.length - 1].time;
        const parts = lastStr.split('-').map((n) => parseInt(n, 10));
        const endDt = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
        let startDt;
        if (rangeKey === '1M') {
          startDt = new Date(endDt);
          startDt.setUTCMonth(startDt.getUTCMonth() - 1);
        } else if (rangeKey === '3M') {
          startDt = new Date(endDt);
          startDt.setUTCMonth(startDt.getUTCMonth() - 3);
        } else if (rangeKey === '6M') {
          startDt = new Date(endDt);
          startDt.setUTCMonth(startDt.getUTCMonth() - 6);
        } else if (rangeKey === 'YTD') {
          startDt = new Date(Date.UTC(parts[0], 0, 1));
        } else {
          return 0;
        }
        const targetStr = startDt.toISOString().slice(0, 10);
        const idx = primaryData.findIndex((p) => p.time >= targetStr);
        if (idx === -1) return 0;
        return Math.min(idx, Math.max(0, primaryData.length - 2));
      }

      function updateHeader(pointObj, secondaryVals, rangeLabel, isHover) {
        const val = getPrimaryNumeric(pointObj);
        const sym = CONFIG.currencySymbol || '$';
        mainValEl.textContent = formatValue(val, sym, !!CONFIG.signedValue, false);
        datePillEl.textContent = pointObj ? formatTimeStr(pointObj.time) : '-';

        if (CONFIG.chartType === 'candlestick' && pointObj) {
          ohlcRowEl.style.display = 'inline-flex';
          ohlcRowEl.innerHTML = '';
          const ohlcItems = [
            ['O', pointObj.open],
            ['H', pointObj.high],
            ['L', pointObj.low],
            ['C', pointObj.close],
          ];
          ohlcItems.forEach(([k, v]) => {
            const sp = document.createElement('span');
            sp.className = 'tv-ohlc-item';
            const b = document.createElement('b');
            b.textContent = formatValue(v, sym, false, false);
            sp.textContent = k + ': ';
            sp.appendChild(b);
            ohlcRowEl.appendChild(sp);
          });
        } else {
          ohlcRowEl.style.display = 'none';
        }

        secondaryConfigs.forEach((sec, idx) => {
          const sv = secondaryVals[idx];
          const signedChip = CONFIG.valueSuffix === '%';
          chipEls[idx].textContent = sv !== null && sv !== undefined ? formatValue(sv, sym, signedChip, false) : '-';
        });

        deltaPillEl.classList.remove('pos', 'neg', 'neu');
        if (costIndex >= 0 && secondaryVals[costIndex] !== null && secondaryVals[costIndex] !== undefined && val !== null) {
          const costVal = secondaryVals[costIndex];
          const diff = val - costVal;
          const pct = costVal > 1e-4 ? (diff / costVal) * 100 : null;
          const pctTxt = pct !== null ? ' (' + (pct >= 0 ? '+' : '') + pct.toFixed(2) + '%)' : '';
          deltaPillEl.textContent = formatValue(diff, sym, true, false) + pctTxt + ' Open P/L';
          deltaPillEl.classList.add(diff > 1e-4 ? 'pos' : (diff < -1e-4 ? 'neg' : 'neu'));
          deltaPillEl.style.display = 'inline-flex';
        } else if (benchIndex >= 0 && secondaryVals[benchIndex] !== null && secondaryVals[benchIndex] !== undefined && val !== null) {
          const bVal = secondaryVals[benchIndex];
          const spread = val - bVal;
          deltaPillEl.textContent = (spread >= 0 ? '+' : '') + spread.toFixed(2) + '% vs Benchmark';
          deltaPillEl.classList.add(spread > 1e-4 ? 'pos' : (spread < -1e-4 ? 'neg' : 'neu'));
          deltaPillEl.style.display = 'inline-flex';
        } else if (!isHover && primaryData.length >= 2) {
          const startIdx = getStartIndexForRange(activeRange);
          const startVal = getPrimaryNumeric(primaryData[startIdx]);
          const endVal = getPrimaryNumeric(primaryData[primaryData.length - 1]);
          if (startVal !== null && endVal !== null) {
            const diff = endVal - startVal;
            if (CONFIG.valueSuffix === '%') {
              const suffix = CONFIG.showTimeframes ? (' • ' + (TF_LABELS[activeRange] || '')) : '';
              deltaPillEl.textContent = (diff >= 0 ? '+' : '') + diff.toFixed(2) + '% pts' + suffix;
            } else {
              const showPct = Math.abs(startVal) > 1.0;
              const pctTxt = showPct ? ' (' + (diff >= 0 ? '+' : '') + ((diff / Math.abs(startVal)) * 100).toFixed(2) + '%)' : '';
              const suffix = CONFIG.showTimeframes ? (' • ' + (TF_LABELS[activeRange] || '')) : '';
              deltaPillEl.textContent = formatValue(diff, sym, true, false) + pctTxt + suffix;
            }
            deltaPillEl.classList.add(diff > 1e-4 ? 'pos' : (diff < -1e-4 ? 'neg' : 'neu'));
            deltaPillEl.style.display = 'inline-flex';
          } else {
            deltaPillEl.style.display = 'none';
          }
        } else if (isHover && CONFIG.chartType === 'candlestick' && pointObj) {
          const dayDiff = pointObj.close - pointObj.open;
          const dayPct = pointObj.open > 1e-4 ? (dayDiff / pointObj.open) * 100 : 0;
          deltaPillEl.textContent = formatValue(dayDiff, sym, true, false) + ' (' + (dayPct >= 0 ? '+' : '') + dayPct.toFixed(2) + '%)';
          deltaPillEl.classList.add(dayDiff > 1e-4 ? 'pos' : (dayDiff < -1e-4 ? 'neg' : 'neu'));
          deltaPillEl.style.display = 'inline-flex';
        } else if (isHover) {
          const baseIdx = getStartIndexForRange(activeRange);
          const baseVal = getPrimaryNumeric(primaryData[baseIdx]);
          if (baseVal !== null && val !== null) {
            const diff = val - baseVal;
            if (CONFIG.valueSuffix === '%') {
              deltaPillEl.textContent = (diff >= 0 ? '+' : '') + diff.toFixed(2) + '% pts';
            } else {
              const showPct = Math.abs(baseVal) > 1.0;
              const pctTxt = showPct ? ' (' + (diff >= 0 ? '+' : '') + ((diff / Math.abs(baseVal)) * 100).toFixed(2) + '%)' : '';
              deltaPillEl.textContent = formatValue(diff, sym, true, false) + pctTxt;
            }
            deltaPillEl.classList.add(diff > 1e-4 ? 'pos' : (diff < -1e-4 ? 'neg' : 'neu'));
            deltaPillEl.style.display = 'inline-flex';
          } else {
            deltaPillEl.style.display = 'none';
          }
        } else {
          deltaPillEl.style.display = 'none';
        }
      }

      function getLatestSecondaryValues() {
        const lastTime = primaryData[primaryData.length - 1].time;
        return secondaryConfigs.map((sec, idx) => {
          const mp = secondaryMaps[idx];
          if (mp.has(lastTime)) return mp.get(lastTime);
          const arr = sec.data || [];
          return arr.length ? arr[arr.length - 1].value : null;
        });
      }

      function renderDefaultHeader() {
        const lastPt = primaryData[primaryData.length - 1];
        updateHeader(lastPt, getLatestSecondaryValues(), TF_LABELS[activeRange] || '', false);
        updateOscReadout(lastPt.time);
      }

      renderDefaultHeader();

      let chart = null;
      let oscChart = null;
      let primarySeries = null;
      let secondarySeriesObjs = [];
      let initializedRange = false;
      let isSyncingRange = false;

      function resolveLineStyle(LWC, styleName) {
        if (styleName === 'dashed') return (LWC.LineStyle && LWC.LineStyle.Dashed) ?? 2;
        if (styleName === 'dotted') return (LWC.LineStyle && LWC.LineStyle.Dotted) ?? 1;
        return (LWC.LineStyle && LWC.LineStyle.Solid) ?? 0;
      }

      function applyTimeframe(rangeKey) {
        if (!chart) return;
        try {
          if (rangeKey === 'ALL' || primaryData.length < 2) {
            chart.timeScale().fitContent();
          } else {
            const startIdx = getStartIndexForRange(rangeKey);
            if (startIdx <= 0) {
              chart.timeScale().fitContent();
            } else {
              chart.timeScale().setVisibleRange({
                from: primaryData[startIdx].time,
                to: primaryData[primaryData.length - 1].time,
              });
            }
          }
          if (oscChart) {
            const lr = chart.timeScale().getVisibleLogicalRange();
            if (lr) oscChart.timeScale().setVisibleLogicalRange(lr);
          }
        } catch (err) {
          try { chart.timeScale().fitContent(); } catch (e) {}
        }
      }

      function setRange(rangeKey) {
        activeRange = rangeKey;
        Object.keys(tfButtons).forEach((k) => {
          tfButtons[k].classList.toggle('active', k === rangeKey);
        });
        applyTimeframe(rangeKey);
        renderDefaultHeader();
      }

      function initChart(w, h) {
        if (chart || !window.LightweightCharts) return;
        const LWC = window.LightweightCharts;
        const sym = CONFIG.currencySymbol || '$';
        const hasVol = Array.isArray(CONFIG.volumeData) && CONFIG.volumeData.length > 0;

        chart = LWC.createChart(canvasWrap, {
          width: w,
          height: h,
          layout: {
            background: { type: (LWC.ColorType && LWC.ColorType.Solid) || 'solid', color: '#141824' },
            textColor: '#9AA4B2',
            fontFamily: "'SF Mono', 'Roboto Mono', ui-monospace, monospace",
            fontSize: 11,
            attributionLogo: false,
          },
          grid: {
            vertLines: { visible: false },
            horzLines: { color: 'rgba(148, 163, 184, 0.08)' },
          },
          rightPriceScale: {
            borderVisible: false,
            scaleMargins: hasVol ? { top: 0.10, bottom: 0.25 } : { top: 0.12, bottom: 0.08 },
          },
          timeScale: {
            borderVisible: false,
            rightOffset: 4,
            fixLeftEdge: true,
            fixRightEdge: true,
            timeVisible: false,
            visible: !oscCfg,
          },
          crosshair: {
            mode: CONFIG.chartType === 'candlestick'
              ? ((LWC.CrosshairMode && LWC.CrosshairMode.Normal) ?? 0)
              : ((LWC.CrosshairMode && LWC.CrosshairMode.Magnet) ?? 1),
            vertLine: {
              color: 'rgba(154, 164, 178, 0.42)',
              width: 1,
              style: (LWC.LineStyle && LWC.LineStyle.Dashed) ?? 2,
              labelBackgroundColor: '#242B3D',
            },
            horzLine: {
              color: 'rgba(154, 164, 178, 0.42)',
              width: 1,
              style: (LWC.LineStyle && LWC.LineStyle.Dashed) ?? 2,
              labelBackgroundColor: '#242B3D',
            },
          },
          localization: {
            locale: 'en-US',
            timeFormatter: formatTimeStr,
            priceFormatter: (price) => formatValue(price, sym, !!CONFIG.signedValue, false),
          },
          handleScroll: {
            mouseWheel: false,
            pressedMouseMove: true,
            horzTouchDrag: true,
            vertTouchDrag: false,
          },
          handleScale: {
            mouseWheel: false,
            pinch: true,
            axisPressedMouseMove: { time: true, price: false },
            axisDoubleClickReset: { time: true, price: true },
          },
        });

        if (CONFIG.chartType === 'candlestick') {
          primarySeries = chart.addCandlestickSeries({
            upColor: '#00E676',
            downColor: '#FF3B69',
            borderUpColor: '#00E676',
            borderDownColor: '#FF3B69',
            wickUpColor: '#00E676',
            wickDownColor: '#FF3B69',
            priceLineVisible: false,
            lastValueVisible: true,
          });
          primarySeries.setData(primaryData);
        } else {
          primarySeries = chart.addAreaSeries({
            lineColor: CONFIG.primaryColor,
            topColor: CONFIG.topColor,
            bottomColor: CONFIG.bottomColor,
            lineWidth: 2.5,
            lineType: (LWC.LineType && LWC.LineType.Curved) ?? 2,
            crosshairMarkerVisible: true,
            crosshairMarkerRadius: 5,
            crosshairMarkerBorderColor: '#141824',
            crosshairMarkerBorderWidth: 2,
            priceLineVisible: false,
            lastValueVisible: true,
          });
          primarySeries.setData(primaryData);
        }

        if (hasVol) {
          const volSeries = chart.addHistogramSeries({
            priceFormat: { type: 'volume' },
            priceScaleId: 'volume',
            lastValueVisible: false,
            priceLineVisible: false,
          });
          chart.priceScale('volume').applyOptions({
            scaleMargins: { top: 0.78, bottom: 0.0 },
            borderVisible: false,
          });
          volSeries.setData(CONFIG.volumeData);
        }

        if (CONFIG.showZeroLine && primarySeries) {
          primarySeries.createPriceLine({
            price: 0,
            color: 'rgba(154, 164, 178, 0.32)',
            lineWidth: 1,
            lineStyle: (LWC.LineStyle && LWC.LineStyle.Dashed) ?? 2,
            axisLabelVisible: false,
            title: '',
          });
        }

        (CONFIG.priceLines || []).forEach((pl) => {
          if (!primarySeries) return;
          primarySeries.createPriceLine({
            price: pl.price,
            color: pl.color || '#FFAB00',
            lineWidth: pl.line_width || 1.5,
            lineStyle: resolveLineStyle(LWC, pl.line_style || 'dashed'),
            axisLabelVisible: true,
            title: pl.title || '',
          });
        });

        secondarySeriesObjs = secondaryConfigs.map((sec) => {
          const lineStyle = resolveLineStyle(LWC, sec.line_style);
          const lineType = sec.line_type === 'steps'
            ? ((LWC.LineType && LWC.LineType.WithSteps) ?? 1)
            : ((LWC.LineType && LWC.LineType.Curved) ?? 2);
          const s = chart.addLineSeries({
            color: sec.color || '#FFAB00',
            lineWidth: sec.line_width || 2,
            lineStyle: lineStyle,
            lineType: lineType,
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: true,
            crosshairMarkerRadius: 4,
          });
          s.setData(sec.data || []);
          return s;
        });

        if (CONFIG.markers && CONFIG.markers.length && primarySeries) {
          try {
            primarySeries.setMarkers(CONFIG.markers);
          } catch (e) {}
        }

        if (oscCfg) {
          const oscRect = oscWrap.getBoundingClientRect();
          const ow = Math.max(Math.floor(oscRect.width), w);
          const oh = Math.max(Math.floor(oscRect.height), 110);
          oscChart = LWC.createChart(oscWrap, {
            width: ow,
            height: oh,
            layout: {
              background: { type: (LWC.ColorType && LWC.ColorType.Solid) || 'solid', color: '#141824' },
              textColor: '#9AA4B2',
              fontFamily: "'SF Mono', 'Roboto Mono', ui-monospace, monospace",
              fontSize: 10,
              attributionLogo: false,
            },
            grid: {
              vertLines: { visible: false },
              horzLines: { color: 'rgba(148, 163, 184, 0.06)' },
            },
            rightPriceScale: {
              borderVisible: false,
              scaleMargins: { top: 0.12, bottom: 0.12 },
            },
            timeScale: {
              borderVisible: false,
              rightOffset: 4,
              fixLeftEdge: true,
              fixRightEdge: true,
              timeVisible: false,
            },
            crosshair: {
              mode: (LWC.CrosshairMode && LWC.CrosshairMode.Magnet) ?? 1,
              vertLine: {
                color: 'rgba(154, 164, 178, 0.35)',
                width: 1,
                style: (LWC.LineStyle && LWC.LineStyle.Dashed) ?? 2,
                labelBackgroundColor: '#242B3D',
              },
              horzLine: {
                color: 'rgba(154, 164, 178, 0.35)',
                width: 1,
                style: (LWC.LineStyle && LWC.LineStyle.Dashed) ?? 2,
                labelBackgroundColor: '#242B3D',
              },
            },
            localization: {
              locale: 'en-US',
              timeFormatter: formatTimeStr,
            },
            handleScroll: {
              mouseWheel: false,
              pressedMouseMove: true,
              horzTouchDrag: true,
              vertTouchDrag: false,
            },
            handleScale: {
              mouseWheel: false,
              pinch: true,
              axisPressedMouseMove: { time: true, price: false },
              axisDoubleClickReset: { time: true, price: true },
            },
          });

          if (oscCfg.type === 'rsi') {
            const rsiSeries = oscChart.addLineSeries({
              color: '#00B0FF',
              lineWidth: 2,
              priceLineVisible: false,
              lastValueVisible: true,
            });
            rsiSeries.setData(oscCfg.data || []);
            rsiSeries.createPriceLine({
              price: oscCfg.overbought || 70,
              color: 'rgba(255, 59, 105, 0.55)',
              lineWidth: 1,
              lineStyle: (LWC.LineStyle && LWC.LineStyle.Dashed) ?? 2,
              axisLabelVisible: true,
              title: '70',
            });
            rsiSeries.createPriceLine({
              price: oscCfg.oversold || 30,
              color: 'rgba(0, 230, 118, 0.55)',
              lineWidth: 1,
              lineStyle: (LWC.LineStyle && LWC.LineStyle.Dashed) ?? 2,
              axisLabelVisible: true,
              title: '30',
            });
          } else if (oscCfg.type === 'macd') {
            const histSeries = oscChart.addHistogramSeries({
              priceLineVisible: false,
              lastValueVisible: false,
            });
            histSeries.setData(oscCfg.histogram || []);
            const macdLine = oscChart.addLineSeries({
              color: '#2962FF',
              lineWidth: 1.8,
              priceLineVisible: false,
              lastValueVisible: true,
            });
            macdLine.setData(oscCfg.macd || []);
            const sigLine = oscChart.addLineSeries({
              color: '#FFAB00',
              lineWidth: 1.5,
              priceLineVisible: false,
              lastValueVisible: false,
            });
            sigLine.setData(oscCfg.signal || []);
          }

          chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
            if (!oscChart || isSyncingRange || !range) return;
            isSyncingRange = true;
            try { oscChart.timeScale().setVisibleLogicalRange(range); } catch (e) {}
            finally { isSyncingRange = false; }
          });

          oscChart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
            if (!chart || isSyncingRange || !range) return;
            isSyncingRange = true;
            try { chart.timeScale().setVisibleLogicalRange(range); } catch (e) {}
            finally { isSyncingRange = false; }
          });

          oscChart.subscribeCrosshairMove((param) => {
            if (!param || !param.time) {
              updateOscReadout(null);
              return;
            }
            updateOscReadout(timeKey(param.time));
          });
        }

        chart.subscribeCrosshairMove((param) => {
          if (!param || !param.time || !param.point || param.point.x < 0 || param.point.y < 0) {
            renderDefaultHeader();
            return;
          }
          const pData = param.seriesData.get(primarySeries);
          if (!pData) {
            renderDefaultHeader();
            return;
          }
          const tKey = timeKey(param.time);
          const secVals = secondarySeriesObjs.map((sObj, idx) => {
            const sPt = param.seriesData.get(sObj);
            if (sPt && sPt.value !== undefined) return sPt.value;
            return secondaryMaps[idx].has(tKey) ? secondaryMaps[idx].get(tKey) : null;
          });
          updateHeader(Object.assign({}, pData, { time: tKey }), secVals, '', true);
          updateOscReadout(tKey);
        });

        canvasWrap.addEventListener('dblclick', () => {
          applyTimeframe(activeRange);
        });

        initializedRange = true;
        applyTimeframe(activeRange);
        requestAnimationFrame(() => applyTimeframe(activeRange));
      }

      function boot() {
        const rect = canvasWrap.getBoundingClientRect();
        const w = Math.floor(rect.width);
        const h = Math.floor(rect.height);
        if (w > 20 && h > 20) {
          initChart(w, h);
        }

        if (typeof ResizeObserver !== 'undefined') {
          const ro = new ResizeObserver((entries) => {
            for (const entry of entries) {
              const nw = Math.floor(entry.contentRect.width);
              const nh = Math.floor(entry.contentRect.height);
              if (nw > 20 && nh > 20) {
                if (!chart) {
                  initChart(nw, nh);
                } else {
                  chart.applyOptions({ width: nw, height: nh });
                  if (oscChart) {
                    const oRect = oscWrap.getBoundingClientRect();
                    oscChart.applyOptions({
                      width: Math.max(Math.floor(oRect.width), nw),
                      height: Math.max(Math.floor(oRect.height), 110),
                    });
                  }
                  if (!initializedRange) {
                    initializedRange = true;
                    applyTimeframe(activeRange);
                  } else if (activeRange === 'ALL') {
                    applyTimeframe('ALL');
                  }
                }
              }
            }
          });
          ro.observe(canvasWrap);
        } else {
          window.addEventListener('resize', () => {
            const r2 = canvasWrap.getBoundingClientRect();
            if (chart && r2.width > 20 && r2.height > 20) {
              chart.applyOptions({ width: Math.floor(r2.width), height: Math.floor(r2.height) });
            }
            if (oscChart) {
              const oRect = oscWrap.getBoundingClientRect();
              oscChart.applyOptions({
                width: Math.max(Math.floor(oRect.width), Math.floor(r2.width)),
                height: Math.max(Math.floor(oRect.height), 110),
              });
            }
          });
        }
      }

      const CDN_URLS = [
        'https://cdn.jsdelivr.net/npm/lightweight-charts@4.2.3/dist/lightweight-charts.standalone.production.js',
        'https://unpkg.com/lightweight-charts@4.2.3/dist/lightweight-charts.standalone.production.js',
      ];
      function loadScript(idx) {
        if (window.LightweightCharts) {
          boot();
          return;
        }
        if (idx >= CDN_URLS.length) {
          showLoadError();
          return;
        }
        const s = document.createElement('script');
        s.src = CDN_URLS[idx];
        s.async = true;
        s.onload = function () {
          if (window.LightweightCharts) {
            boot();
          } else {
            loadScript(idx + 1);
          }
        };
        s.onerror = function () {
          loadScript(idx + 1);
        };
        document.head.appendChild(s);
      }
      loadScript(0);
    })();
  </script>
</body>
</html>
"""


def render_terminal_timeseries_chart(
    title: str,
    subtitle: str = "",
    series_data: list[dict] | None = None,
    chart_type: str = "area",
    currency_symbol: str = "$",
    signed_value: bool = False,
    primary_name: str = "",
    primary_color: str | None = None,
    secondary_series: list[dict] | None = None,
    markers: list[dict] | None = None,
    volume_data: list[dict] | None = None,
    price_lines: list[dict] | None = None,
    oscillator: dict | None = None,
    show_timeframes: bool = True,
    show_zero_line: bool = False,
    privacy_mode: bool = False,
    value_suffix: str = "",
    height: int = 440,
) -> None:
    """Render an institutional dark TradingView Lightweight Charts card."""
    cleaned_primary = _clean_series_points(series_data or [], chart_type=chart_type)

    if len(cleaned_primary) < 1:
        safe_title = html.escape(title or "")
        safe_sub = html.escape(subtitle or "")
        empty_html = (
            f'<div style="height:{max(height - 16, 180)}px;background:linear-gradient(180deg, #161B28 0%, #131722 100%);'
            'border:1px solid rgba(255,255,255,0.08);border-radius:12px;padding:18px 20px;box-sizing:border-box;'
            'display:flex;flex-direction:column;justify-content:space-between;'
            "font-family:-apple-system,BlinkMacSystemFont,'Inter','Segoe UI',sans-serif;"
            'box-shadow:0 8px 24px rgba(0,0,0,0.22);">'
            f'<div><div style="color:#9AA4B2;font-size:0.74rem;font-weight:700;text-transform:uppercase;letter-spacing:0.08em;">{safe_title}</div>'
            f'<div style="color:#7A8699;font-size:0.76rem;margin-top:3px;">{safe_sub}</div></div>'
            '<div style="color:#848E9C;font-size:0.86rem;text-align:center;margin:auto 0;">No valid time-series data available.</div>'
            "<div></div></div>"
        )
        st.markdown(empty_html, unsafe_allow_html=True)
        return

    if primary_color:
        resolved_color = primary_color
    elif chart_type == "candlestick":
        resolved_color = (
            "#00E676"
            if cleaned_primary[-1]["close"] >= cleaned_primary[0]["open"]
            else "#FF3B69"
        )
    elif signed_value:
        resolved_color = (
            "#00E676" if cleaned_primary[-1]["value"] >= 0 else "#FF3B69"
        )
    else:
        resolved_color = (
            "#00E676"
            if cleaned_primary[-1]["value"] >= cleaned_primary[0]["value"]
            else "#FF3B69"
        )

    cleaned_secondary = []
    passive_tags = []
    for sec in secondary_series or []:
        sec_pts = _clean_series_points(sec.get("data", []), chart_type="area")
        if not sec_pts:
            continue
        sec_color = str(sec.get("color", "#FFAB00"))
        sec_name = str(sec.get("name", ""))
        cleaned_secondary.append(
            {
                "name": sec_name,
                "data": sec_pts,
                "color": sec_color,
                "line_style": str(sec.get("line_style", "solid")),
                "line_type": str(sec.get("line_type", "curved")),
                "line_width": float(sec.get("line_width", 2.0)),
                "role": str(sec.get("role", "overlay")),
            }
        )
        if not show_timeframes and sec_name:
            passive_tags.append({"label": sec_name, "color": sec_color})

    cleaned_price_lines = _clean_price_lines(price_lines)
    if not show_timeframes:
        for pl in cleaned_price_lines:
            if pl.get("title"):
                passive_tags.append({"label": pl["title"], "color": pl["color"]})

    cleaned_markers = _clean_markers(markers or [])
    if not show_timeframes and cleaned_markers:
        has_buy = any(m["shape"] == "arrowUp" for m in cleaned_markers)
        has_drip = any(m["shape"] == "circle" for m in cleaned_markers)
        has_sell = any(m["shape"] == "arrowDown" for m in cleaned_markers)
        if has_buy:
            passive_tags.append({"label": "BUY", "color": "#00E676"})
        if has_drip:
            passive_tags.append({"label": "DRIP (DIV)", "color": "#00B0FF"})
        if has_sell:
            passive_tags.append({"label": "SELL", "color": "#FF3B69"})

    cleaned_volume = _clean_histogram_points(volume_data)
    cleaned_osc = _clean_oscillator(oscillator)

    payload = {
        "title": title or "",
        "subtitle": subtitle or "",
        "seriesData": cleaned_primary,
        "chartType": chart_type,
        "currencySymbol": currency_symbol,
        "signedValue": bool(signed_value),
        "primaryName": primary_name or "",
        "primaryColor": resolved_color,
        "topColor": _hex_to_rgba(resolved_color, 0.26),
        "bottomColor": _hex_to_rgba(resolved_color, 0.0),
        "secondarySeries": cleaned_secondary,
        "markers": cleaned_markers,
        "volumeData": cleaned_volume,
        "priceLines": cleaned_price_lines,
        "oscillator": cleaned_osc,
        "showTimeframes": bool(show_timeframes),
        "showZeroLine": bool(show_zero_line),
        "privacyMode": bool(privacy_mode),
        "valueSuffix": str(value_suffix or ""),
        "passiveTags": passive_tags,
    }

    payload_json = json.dumps(payload, allow_nan=False).replace("</", "<\\/")
    rendered_html = _TS_CHART_HTML_TEMPLATE.replace("__CHART_CONFIG_JSON__", payload_json)
    components.html(rendered_html, height=height, scrolling=False)


def render_chart_card_header(
    title: str, subtitle: str = "", badge_html: str = ""
) -> None:
    """Render a consistent dark institutional terminal card header above Plotly charts."""
    safe_title = html.escape(title or "")
    safe_sub = html.escape(subtitle or "")
    sub_block = f'<div class="chart-card-sub">{safe_sub}</div>' if safe_sub else ""
    header_html = "".join(
        [
            '<div class="chart-card-header">',
            '<div class="chart-card-titles">',
            f'<div class="chart-card-title">{safe_title}</div>',
            sub_block,
            "</div>",
            badge_html,
            "</div>",
        ]
    )
    st.markdown(header_html, unsafe_allow_html=True)


def apply_dark_plotly_theme(
    fig,
    height: int = 400,
    margin: dict | None = None,
    lock_axes: bool = True,
):
    """Apply dark terminal styling and disable box-zoom/reset trap on Plotly charts."""
    layout_kwargs = dict(
        autosize=True,
        height=height,
        plot_bgcolor="rgba(0,0,0,0)",
        paper_bgcolor="rgba(0,0,0,0)",
        font=dict(
            family="-apple-system, BlinkMacSystemFont, 'Inter', 'Segoe UI', sans-serif",
            color="#CBD5E1",
            size=12,
        ),
        hoverlabel=dict(
            bgcolor="#0D111A",
            bordercolor="rgba(255, 255, 255, 0.14)",
            font=dict(
                color="#F8FAFC",
                family="SF Mono, Roboto Mono, monospace",
                size=12,
            ),
        ),
    )
    if margin is not None:
        layout_kwargs["margin"] = margin
    if lock_axes:
        layout_kwargs["dragmode"] = False

    fig.update_layout(**layout_kwargs)

    axis_updates = dict(
        tickfont=dict(color="#9AA4B2", size=11),
        title_font=dict(color="#9AA4B2", size=11),
        gridcolor="rgba(148, 163, 184, 0.08)",
    )
    if lock_axes:
        axis_updates["fixedrange"] = True

    fig.update_xaxes(**axis_updates)
    fig.update_yaxes(**axis_updates)
    return fig
