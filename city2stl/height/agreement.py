"""Reading agreement: when two height readings count as the same height (F-PHOTOLABEL step 4).

The tolerance table and ``agree`` moved here from ``skyline._core.tiers`` so the export path
(``cadastre_towers``, ``height.satellite.readings``) reads the agreement rule without importing
skyline; ``skyline._core.tiers`` re-exports every name. Pure: no I/O.
"""

from __future__ import annotations

import math

#: The base agreement tolerance: two readings agree when the larger is at most ``1 + AGREE_REL``
#: times the smaller (25 % of the smaller; the benchmark's "within 25 %" yardstick). Bands may
#: tighten it (``AGREE_TOL``). Until 2026-10-09: 25 % of the larger.
AGREE_REL = 0.25
#: Bands of the agreement table, by the smaller of the two values: ``(upper bound m, name)``.
AGREE_BANDS = ((15.0, "<15"), (40.0, "15-40"), (100.0, "40-100"), (math.inf, ">100"))
#: band -> tolerance (review item 5, fitted 2026-10-09 by ``S/tiers/fit.py``): the loosest of
#: 5-25 % at which P(both readings within max(25 %, 2 m) of truth | they agree) >= 0.85, on 528
#: labelled pairs (the satellite validation's 7 LiDAR cities + Miami drone harness; tag + witness,
#: drone + drone, drone / tag + satellite, lean + shadow). 40-100 m: 25 % gives 0.89 (n agree 54,
#: held out by city 0.93); > 100 m: 0.99 (n 216, held out 0.99). < 15 m and 15-40 m: no tolerance
#: reaches 0.85 (2 and 7 agreeing pairs, about half right), so they keep 25 %.
AGREE_TOL = {"<15": 0.25, "15-40": 0.25, "40-100": 0.25, ">100": 0.25}
#: Metre floor: below ``AGREE_FLOOR_BELOW_M`` two readings also agree within this many metres
#: (the review's max(25 %, 2 m): 25 % of a 4 m house is 1 m, under LiDAR-vs-LiDAR noise). Off
#: (0) since 2026-10-09: on the labelled pairs its only new corroboration was wrong (tag 3 m +
#: lean 4.2 m, truth 12.5 m), and the < 15 m band has 2 corroborated buildings, short of the
#: review's 30 (acceptance rule §4.5). ``REVIEW_FLOOR_M`` is the value to switch it on with.
AGREE_FLOOR_M = 0.0
REVIEW_FLOOR_M = 2.0
AGREE_FLOOR_BELOW_M = 15.0
#: Satellite readings verify a drone reading only at or above this height: below 40 m, lean
#: and stereo are dropped and shadows are 0.05-weight (decision 2026-10-07).
SAT_MIN_M = 40.0


def agree_band(h: float) -> str:
    """The ``AGREE_BANDS`` name of a height (the smaller of two readings)."""
    for top, name in AGREE_BANDS:
        if h < top:
            return name
    return AGREE_BANDS[-1][1]


def agree_tol(a: float, b: float) -> float:
    """The tolerance two readings are held to: ``AGREE_TOL`` of the smaller one's band."""
    return AGREE_TOL.get(agree_band(min(abs(a), abs(b))), AGREE_REL)


def log_ratio(a: float, b: float) -> float:
    """``|ln(a / b)|`` of two heights (inf when one is not positive, 0 when both are equal)."""
    a, b = float(a), float(b)
    if a <= 0 or b <= 0:
        return 0.0 if a == b else math.inf
    return abs(math.log(a / b))


def agree(a: float, b: float, rel: float | None = None, floor_m: float | None = None) -> bool:
    """Whether two heights agree: the larger at most ``1 + tol`` times the smaller, ``tol`` =
    ``rel`` or, by default, the band tolerance (``agree_tol``); or, when the smaller is under
    ``AGREE_FLOOR_BELOW_M``, within ``floor_m`` metres (default ``AGREE_FLOOR_M``, 0 = off).
    Symmetric. ``tag_witness``, ``verified_pair``, the tag check and ``disputed_by`` use it;
    ``single_support`` does not (it uses the looser ``SUPPORT_RATIO``)."""
    tol = agree_tol(a, b) if rel is None else rel
    if log_ratio(a, b) <= math.log1p(tol) + 1e-12:
        return True
    floor = AGREE_FLOOR_M if floor_m is None else floor_m
    return bool(floor) and min(abs(a), abs(b)) < AGREE_FLOOR_BELOW_M and abs(a - b) <= floor
