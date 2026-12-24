from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _get_tz(iana_name: str, fallback_offset_hours: int):
    try:
        return ZoneInfo(iana_name)
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=fallback_offset_hours))


def _observed(d: date) -> date:
    if d.weekday() == 5:  # Saturday -> Friday
        return d - timedelta(days=1)
    if d.weekday() == 6:  # Sunday -> Monday
        return d + timedelta(days=1)
    return d


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + (n - 1) * 7)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    if month == 12:
        last_day = date(year, 12, 31)
    else:
        last_day = date(year, month + 1, 1) - timedelta(days=1)
    offset = (last_day.weekday() - weekday) % 7
    return last_day - timedelta(days=offset)


def _easter_sunday(year: int) -> date:
    """Anonymous Gregorian algorithm for Western Easter Sunday."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def get_us_market_holidays(year: int) -> set[date]:
    """Return full-day NYSE/NASDAQ holidays for a given calendar year."""
    holidays: set[date] = set()

    # New Year's Day (Jan 1, observed; if next Jan 1 falls on Saturday, Dec 31 is observed)
    ny_obs = _observed(date(year, 1, 1))
    if ny_obs.year == year:
        holidays.add(ny_obs)
    next_ny_obs = _observed(date(year + 1, 1, 1))
    if next_ny_obs.year == year:
        holidays.add(next_ny_obs)

    # Martin Luther King Jr. Day (3rd Monday in January)
    holidays.add(_nth_weekday(year, 1, 0, 3))
    # Presidents' Day / Washington's Birthday (3rd Monday in February)
    holidays.add(_nth_weekday(year, 2, 0, 3))
    # Good Friday (Friday before Easter Sunday)
    holidays.add(_easter_sunday(year) - timedelta(days=2))
    # Memorial Day (Last Monday in May)
    holidays.add(_last_weekday(year, 5, 0))
    # Juneteenth National Independence Day (observed since 2022)
    if year >= 2022:
        holidays.add(_observed(date(year, 6, 19)))
    # Independence Day (July 4, observed)
    holidays.add(_observed(date(year, 7, 4)))
    # Labor Day (1st Monday in September)
    holidays.add(_nth_weekday(year, 9, 0, 1))
    # Thanksgiving Day (4th Thursday in November)
    holidays.add(_nth_weekday(year, 11, 3, 4))
    # Christmas Day (December 25, observed)
    holidays.add(_observed(date(year, 12, 25)))

    return holidays


def is_us_market_holiday(d: date) -> bool:
    return d in get_us_market_holidays(d.year)


_BIST_RELIGIOUS_HOLIDAYS: dict[int, list[tuple[int, int]]] = {
    2025: [
        (3, 30), (3, 31), (4, 1),   # Ramazan Bayrami
        (6, 6), (6, 7), (6, 8), (6, 9),  # Kurban Bayrami
    ],
    2026: [
        (3, 20), (3, 21), (3, 22),  # Ramazan Bayrami
        (5, 27), (5, 28), (5, 29), (5, 30),  # Kurban Bayrami
    ],
    2027: [
        (3, 9), (3, 10), (3, 11),   # Ramazan Bayrami
        (5, 16), (5, 17), (5, 18), (5, 19),  # Kurban Bayrami
    ],
    2028: [
        (2, 26), (2, 27), (2, 28),  # Ramazan Bayrami
        (5, 5), (5, 6), (5, 7), (5, 8),  # Kurban Bayrami
    ],
    2029: [
        (2, 14), (2, 15), (2, 16),  # Ramazan Bayrami
        (4, 24), (4, 25), (4, 26), (4, 27),  # Kurban Bayrami
    ],
}


def get_bist_market_holidays(year: int) -> set[date]:
    """Return full-day Borsa Istanbul (BIST) public holidays for a given year."""
    fixed = {
        date(year, 1, 1),   # Yilbasi
        date(year, 4, 23),  # Ulusal Egemenlik ve Cocuk Bayrami
        date(year, 5, 1),   # Emek ve Dayanisma Gunu
        date(year, 5, 19),  # Ataturk'u Anma, Genclik ve Spor Bayrami
        date(year, 7, 15),  # Demokrasi ve Milli Birlik Gunu
        date(year, 8, 30),  # Zafer Bayrami
        date(year, 10, 29), # Cumhuriyet Bayrami
    }
    religious = {
        date(year, m, day) for m, day in _BIST_RELIGIOUS_HOLIDAYS.get(year, [])
    }
    return fixed | religious


def is_bist_market_holiday(d: date) -> bool:
    return d in get_bist_market_holidays(d.year)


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
    elif is_us_market_holiday(us_now.date()):
        us_status = {"label": "HOLIDAY", "state": "closed"}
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
    elif is_bist_market_holiday(tr_now.date()):
        bist_status = {"label": "HOLIDAY", "state": "closed"}
    else:
        tr_t = tr_now.time()
        if time(9, 40) <= tr_t < time(10, 0):
            bist_status = {"label": "PRE-OPEN", "state": "extended"}
        elif time(10, 0) <= tr_t < time(18, 10):
            bist_status = {"label": "OPEN", "state": "open"}
        else:
            bist_status = {"label": "CLOSED", "state": "closed"}

    # CME Globex / FX (Sunday 18:00 ET -> Friday 17:00 ET, daily break 17:00-18:00 ET)
    us_wd = us_now.weekday()
    us_t_cme = us_now.time()
    if (
        (us_wd == 4 and us_t_cme >= time(17, 0))
        or us_wd == 5
        or (us_wd == 6 and us_t_cme < time(18, 0))
        or (us_wd in (0, 1, 2, 3) and time(17, 0) <= us_t_cme < time(18, 0))
    ):
        cme_status = {"label": "CLOSED", "state": "closed"}
    else:
        cme_status = {"label": "OPEN", "state": "open"}

    return {"US": us_status, "BIST": bist_status, "CME": cme_status}


def is_market_active_for_ticker(
    ticker: str,
    market_statuses: dict | None = None,
    now_utc: datetime | None = None,
) -> bool:
    """Return True if the exchange/venue for ticker is currently open or extended-hours active."""
    statuses = market_statuses or get_market_statuses(now_utc)
    tkr = str(ticker or "").strip().upper()
    if tkr.endswith(".IS"):
        return statuses.get("BIST", {}).get("state") in ("open", "extended")
    if tkr.endswith("-USD"):
        return True
    if "=F" in tkr or "=X" in tkr:
        if "CME" in statuses and isinstance(statuses["CME"], dict):
            return statuses["CME"].get("state") in ("open", "extended")
        return get_market_statuses(now_utc)["CME"]["state"] in ("open", "extended")
    return statuses.get("US", {}).get("state") in ("open", "extended")


def get_exchange_today(ticker: str, now_utc: datetime | None = None) -> date:
    """Return the current calendar date on the exchange/venue where ticker trades."""
    if now_utc is None:
        now_utc = datetime.now(timezone.utc)
    elif now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    else:
        now_utc = now_utc.astimezone(timezone.utc)

    tkr = str(ticker or "").strip().upper()
    if tkr.endswith(".IS"):
        return now_utc.astimezone(_get_tz("Europe/Istanbul", 3)).date()
    if "=X" in tkr or tkr.endswith("-USD"):
        return now_utc.date()
    return now_utc.astimezone(_get_tz("America/New_York", -5)).date()


