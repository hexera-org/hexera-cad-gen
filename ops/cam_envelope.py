"""Continuous box limits for the five independent errors of the cam sizing pilot."""

import math

from data_gen.cad import cam


def envelope(offset, drawing):
    R, r, e, w, t = drawing
    d0, d1 = R + r - 0.1, R + r + 0.1
    e0, e1 = e - 0.03, e + 0.03
    h0, h1 = max(0, abs(offset) - 0.25), abs(offset) + 0.25
    if d0 <= e1 + h1 + cam.EPS:
        return {"failures": ["guide_out_of_reach"]}

    def y(distance, offset):
        return math.sqrt(distance**2 - offset**2)

    def stroke(distance, ecc, h):
        return y(distance + ecc, h) - y(distance - ecc, h)

    # For x > h >= 0, x/sqrt(x²-h²) decreases with x. Thus stroke
    # decreases with D and increases with e and |h|, even across h=0.
    return {
        "stroke_mm": [stroke(d1, e0, h0), stroke(d0, e1, h1)],
        "guide_y_mm": [y(d0 - e1, h1), y(d1 + e1, h0)],
        "max_pressure_deg": math.degrees(math.asin((e1 + h1) / d0)),
        "minimum_web_mm": min(R - 0.05 - 3 - e1, r - 0.05 - 2),
        "minimum_overlap_mm": max(0, min(w, t, (w + t) / 2 - 0.5)),
        "failures": [],
    }


def check(offset, drawing, rule):
    cam.contract(rule)
    result = envelope(offset, drawing)
    if result["failures"]:
        return result
    for field in ("stroke_mm", "guide_y_mm"):
        low, high = result[field]
        if low < rule[field][0] - cam.EPS or high > rule[field][1] + cam.EPS:
            result["failures"].append(field)
    for field in ("minimum_web_mm", "minimum_overlap_mm"):
        if result[field] < rule[field] - cam.EPS:
            result["failures"].append(field)
    if result["max_pressure_deg"] > rule["max_pressure_deg"] + cam.EPS:
        result["failures"].append("max_pressure_deg")
    return result
