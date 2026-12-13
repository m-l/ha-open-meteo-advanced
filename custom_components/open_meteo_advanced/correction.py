"""Optional night-time temperature correction for clear, calm nights.

Global models underestimate radiative cooling near the ground on clear, calm
nights. This applies a site-specific linear correction, fitted offline against
a local sensor, to hourly forecast temperatures:

    corr = intercept
         + c_clear      * clear
         + c_calm       * calm
         + c_clear_calm * clear * calm
         + c_late       * clear * calm * min(hs, 12) / 12
         + c_dry        * (100 - RH) / 100

    clear = 1 - cloud_cover / 100
    calm  = exp(-wind_kmh / 10)
    hs    = hours since the last daytime hour (sun above -3 degrees)

Daytime hours (sun at or above -3 degrees) are never corrected. The feature
definitions must match the script that fitted the coefficients.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

NIGHT_ELEVATION = -3.0  # degrees
WIND_SCALE = 10.0       # km/h
LATE_CAP = 12           # hours
MAX_HS = 24             # stop looking back for the last daytime hour after this


@dataclass(frozen=True)
class NightCorrection:
    intercept: float = 0.0
    clear: float = 0.0
    calm: float = 0.0
    clear_calm: float = 0.0
    late: float = 0.0
    dry: float = 0.0

    def value(self, cloud: float, wind_kmh: float, rh: float, hs: int) -> float:
        clear = 1 - cloud / 100
        calm = math.exp(-wind_kmh / WIND_SCALE)
        return (self.intercept
                + self.clear * clear
                + self.calm * calm
                + self.clear_calm * clear * calm
                + self.late * clear * calm * min(hs, LATE_CAP) / LATE_CAP
                + self.dry * (100 - rh) / 100)


def solar_elevation(t_utc: datetime, lat: float, lon: float) -> float:
    """Solar elevation in degrees (NOAA approximation, good to ~0.5 degrees)."""
    doy = t_utc.timetuple().tm_yday
    hour = t_utc.hour + t_utc.minute / 60
    g = 2 * math.pi / 365 * (doy - 1 + (hour - 12) / 24)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
            - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
            - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    ha = math.radians((hour * 60 + eqt + 4 * lon) / 4 - 180)
    latr = math.radians(lat)
    cosz = math.sin(latr) * math.sin(decl) + math.cos(latr) * math.cos(decl) * math.cos(ha)
    return 90 - math.degrees(math.acos(max(-1.0, min(1.0, cosz))))


def is_night(t_utc: datetime, lat: float, lon: float) -> bool:
    return solar_elevation(t_utc, lat, lon) < NIGHT_ELEVATION


def hours_since_day(t_utc: datetime, lat: float, lon: float) -> int:
    """Hours back to the last daytime hour; 0 when t itself is daytime."""
    for k in range(MAX_HS + 1):
        if not is_night(t_utc - timedelta(hours=k), lat, lon):
            return k
    return MAX_HS


def local_to_utc(local_iso: str, utc_offset_seconds: int) -> datetime:
    """Open-Meteo hourly times are naive local times when timezone=auto."""
    naive = datetime.fromisoformat(local_iso)
    return (naive - timedelta(seconds=utc_offset_seconds)).replace(tzinfo=timezone.utc)


def hourly_corrections(
    times: list[str],
    cloud: list,
    wind: list,
    rh: list,
    utc_offset_seconds: int,
    lat: float,
    lon: float,
    params: NightCorrection,
) -> list[float]:
    """Correction in K for each hourly time; 0.0 for daytime or missing inputs."""
    out: list[float] = []
    for i, t in enumerate(times):
        c = cloud[i] if i < len(cloud) else None
        w = wind[i] if i < len(wind) else None
        h = rh[i] if i < len(rh) else None
        t_utc = local_to_utc(t, utc_offset_seconds)
        if c is None or w is None or h is None or not is_night(t_utc, lat, lon):
            out.append(0.0)
            continue
        out.append(params.value(c, w, h, hours_since_day(t_utc, lat, lon)))
    return out
