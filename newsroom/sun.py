"""Sunrise and sunset from the NOAA solar equations (no network needed)."""
from __future__ import annotations

import datetime as dt
import math
from zoneinfo import ZoneInfo


def _times(day: dt.date, lat: float, lon: float) -> tuple[float, float]:
    """UTC minutes after midnight for sunrise and sunset."""
    n = day.timetuple().tm_yday
    g = 2 * math.pi / 365 * (n - 1)  # fractional year (noon approx.)
    eqtime = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                       - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
            - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
            - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    lat_r = math.radians(lat)
    cos_ha = (math.cos(math.radians(90.833)) / (math.cos(lat_r) * math.cos(decl))
              - math.tan(lat_r) * math.tan(decl))
    ha = math.degrees(math.acos(max(-1.0, min(1.0, cos_ha))))
    rise = 720 - 4 * (lon + ha) - eqtime
    sset = 720 - 4 * (lon - ha) - eqtime
    return rise, sset


def sunrise_sunset(day: dt.date, lat: float, lon: float, tz: str) -> tuple[dt.datetime, dt.datetime]:
    rise, sset = _times(day, lat, lon)
    base = dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc)
    z = ZoneInfo(tz)
    return ((base + dt.timedelta(minutes=rise)).astimezone(z),
            (base + dt.timedelta(minutes=sset)).astimezone(z))


def clock(t: dt.datetime) -> str:
    return f"{t.hour % 12 or 12}:{t:%M} {'am' if t.hour < 12 else 'pm'}"
