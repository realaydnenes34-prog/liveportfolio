from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _get_tz(iana_name: str, fallback_offset_hours: int):
    try:
        return ZoneInfo(iana_name)
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=fallback_offset_hours))


def get_market_statuses(now_utc: datetime | None = None) -> dict:
    """Compute live trading session statuses for US (NYSE/NASDAQ) and BIST."""
    if now_utc is None:
        now_utc = datetime.now(timezone.utc)
    elif now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    else:
        now_utc = now_utc.astimezone(timezone.utc)

    us_tz = _get_tz("America/New_York", -5)
    tr_tz = _get_tz("Europe/Istanbul", 3)

    us_now = now_utc.astimezone(us_tz)
    tr_now = now_utc.astimezone(tr_tz)

    # US (NYSE / NASDAQ)
    if us_now.weekday() >= 5:
        us_status = {"label": "CLOSED", "state": "closed"}
    else:
        us_t = us_now.time()
        if time(4, 0) <= us_t < time(9, 30):
            us_status = {"label": "PRE-MKT", "state": "extended"}
        elif time(9, 30) <= us_t < time(16, 0):
            us_status = {"label": "OPEN", "state": "open"}
        elif time(16, 0) <= us_t < time(20, 0):
            us_status = {"label": "AFTER-HRS", "state": "extended"}
        else:
            us_status = {"label": "CLOSED", "state": "closed"}

    # BIST (Borsa Istanbul)
    if tr_now.weekday() >= 5:
        bist_status = {"label": "CLOSED", "state": "closed"}
    else:
        tr_t = tr_now.time()
        if time(9, 40) <= tr_t < time(10, 0):
            bist_status = {"label": "PRE-OPEN", "state": "extended"}
        elif time(10, 0) <= tr_t < time(18, 10):
            bist_status = {"label": "OPEN", "state": "open"}
        else:
            bist_status = {"label": "CLOSED", "state": "closed"}

    return {"US": us_status, "BIST": bist_status}
