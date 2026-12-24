"""Explicit, directed Z-plane seats for static assembly integrations only."""

import math

from ..program import number
from . import fit

EPS = 1e-6


def contract(names, seats):
    if (
        not isinstance(seats, list)
        or not 1 <= len(seats) <= 64
        or not 2 <= len(names) <= 32
    ):
        raise ValueError("invalid static seat count")
    result = {}
    for lower, upper, z, area in seats:
        if (
            lower == upper
            or lower not in names
            or upper not in names
            or number(area) <= EPS
        ):
            raise ValueError("invalid static seat")
        i, j = names.index(lower), names.index(upper)
        pair = tuple(sorted((i, j)))
        if pair in result:
            raise ValueError("duplicate static seat")
        result[pair] = {"lower": i, "upper": j, "z_mm": number(z), "minimum_mm2": area}
    return result


def verify(spec, row):
    """Contact alone is not a seat; require common face area and zero penetration."""
    area = row.pop("area_mm2")
    if (
        fit.verdict(row, 0) != "contact_or_unresolved"
        or row["overlap_mm3"] != 0
        or type(area) not in (int, float)
        or not math.isfinite(area)
        or area < spec["minimum_mm2"] - EPS
    ):
        raise ValueError("unverified planar seat")
    row["seat"] = {**spec, "area_mm2": area}
