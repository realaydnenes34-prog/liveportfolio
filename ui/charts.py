from functools import lru_cache
import html
import json
import math
from pathlib import Path
import uuid
import plotly.express as px
import streamlit as st
import streamlit.components.v1 as components

from config.settings import PLOTLY_CONFIG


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


_TS_TEMPLATE_PATH = (
    Path(__file__).resolve().parent / "templates" / "timeseries_chart.html"
)


@lru_cache(maxsize=1)
def _load_ts_chart_template() -> str:
    """Load and cache the TradingView Lightweight Charts HTML template."""
    return _TS_TEMPLATE_PATH.read_text(encoding="utf-8")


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
    rendered_html = _load_ts_chart_template().replace(
        "__CHART_CONFIG_JSON__", payload_json
    )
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


def render_donut_chart(
    df_pie,
    values_col: str,
    names_col: str,
    center_value: str,
    center_label: str,
    hover_template: str,
    colors: list[str] | None = None,
    color_discrete_map: dict[str, str] | None = None,
    height: int = 360,
    margin: dict | None = None,
    center_font_size: int = 14,
) -> None:
    """Render a consistent institutional dark donut chart card body."""
    pie_kwargs = dict(values=values_col, names=names_col, hole=0.62)
    if color_discrete_map is not None:
        pie_kwargs["color"] = names_col
        pie_kwargs["color_discrete_map"] = color_discrete_map
    elif colors is not None:
        pie_kwargs["color_discrete_sequence"] = colors

    fig = px.pie(df_pie, **pie_kwargs)
    fig.update_traces(
        textposition="inside",
        textinfo="percent",
        insidetextorientation="horizontal",
        marker=dict(line=dict(color="#141824", width=2.5)),
        hovertemplate=hover_template,
    )
    safe_val = html.escape(str(center_value))
    safe_lbl = html.escape(str(center_label))
    fig.update_layout(
        showlegend=True,
        uniformtext=dict(minsize=10, mode="hide"),
        legend=dict(
            orientation="h",
            yanchor="top",
            y=-0.02,
            xanchor="center",
            x=0.5,
            font=dict(color="#CBD5E1", size=11),
        ),
        annotations=[
            dict(
                text=f"<b>{safe_val}</b><br><span style='font-size:10px;color:#9AA4B2'>{safe_lbl}</span>",
                x=0.5,
                y=0.5,
                font=dict(
                    size=center_font_size,
                    color="#FFFFFF",
                    family="SF Mono, Roboto Mono, monospace",
                ),
                showarrow=False,
            )
        ],
    )
    apply_dark_plotly_theme(
        fig,
        height=height,
        margin=margin if margin is not None else dict(t=10, b=35, l=10, r=10),
        lock_axes=False,
    )
    st.plotly_chart(fig, use_container_width=True, config=PLOTLY_CONFIG)
