"""Einlesen der 50Hertz-Tagesprofile (CSV) und der Sinus-Referenzkurve."""

from __future__ import annotations

import csv
import math
from datetime import datetime
from pathlib import Path

CSV_PATH = Path(__file__).with_name("profiles_50hertz.csv")

with CSV_PATH.open(encoding="utf-8") as _f:
    _rows = list(csv.DictReader(_f))

PROFILES_50HERTZ: dict[str, list[float]] = {
    name: [float(row[f"{name}_kw"]) for row in _rows]
    for name in ("summer", "cloudy", "winter")
}


def hour_of_day(dt: datetime) -> float:
    return dt.hour + dt.minute / 60.0 + dt.second / 3600.0


def sine_kw(hour: float, p_max: float = 500.0, w: float = 1.0) -> float:
    """Analytische Sinus-Halbwelle von 06:00 bis 20:00 Uhr (Peak um 13:00 Uhr)."""
    h = hour % 24.0
    if 6.0 <= h <= 20.0:
        return max(0.0, w * p_max * math.sin(math.pi * (h - 6.0) / 14.0))
    return 0.0


def raw_solar_kw(dt: datetime, profile: str = "summer", p_max: float = 500.0) -> float:
    """Rohe Solarleistung zum Zeitpunkt dt aus CSV-Profil oder Sinus-Fallback."""
    h = hour_of_day(dt)
    if profile == "sine":
        return sine_kw(h, p_max=p_max, w=1.0)

    series = PROFILES_50HERTZ[profile]
    pos = (h * 4.0) % 96.0
    i = int(pos) % 96
    frac = pos - int(pos)
    val = (1.0 - frac) * series[i] + frac * series[(i + 1) % 96]
    return val * (p_max / 500.0)
