"""CO2 per page view, from the page weight QC already measures (HTML plus the files it loads), with the Sustainable Web
Design model v4 as implemented in co2.js: energy per GB for data centres, networks and user devices (operational and
embodied) times the global average grid intensity. Every view counts as a first view (the v4 default). It's an
estimate for comparing pages and following a trend, not a measurement.

Ratings (grams CO2e per view, SWDM v4): A+ <= 0.040, A <= 0.079, B <= 0.145, C <= 0.209, D <= 0.278, E <= 0.359, F above.
"""
from __future__ import annotations

from typing import Optional, Tuple

OPERATIONAL_KWH_PER_GB = 0.055 + 0.059 + 0.08          # data centre + network + user device
EMBODIED_KWH_PER_GB = 0.012 + 0.013 + 0.081
GRID_G_PER_KWH = 494                                    # global average, gCO2e per kWh
GB = 1_000_000_000
RATINGS = ((0.040, "A+"), (0.079, "A"), (0.145, "B"), (0.209, "C"), (0.278, "D"), (0.359, "E"))
HIGH_RATINGS = ("E", "F")                               # reported as a problem


def grams_per_view(total_bytes: Optional[int]) -> Optional[float]:
    if not total_bytes or total_bytes <= 0:
        return None
    gb = total_bytes / GB
    return gb * (OPERATIONAL_KWH_PER_GB + EMBODIED_KWH_PER_GB) * GRID_G_PER_KWH


def rating(grams: Optional[float]) -> Optional[str]:
    if grams is None:
        return None
    return next((r for limit, r in RATINGS if grams <= limit), "F")


def page(total_bytes: Optional[int]) -> Optional[Tuple[float, str]]:
    g = grams_per_view(total_bytes)
    return (round(g, 4), rating(g)) if g is not None else None
