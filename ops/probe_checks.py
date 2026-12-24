"""Closed-form bounds for three reviewed inspection-probe drawings, in mm."""

import math

from data_gen.program import number

from .probe_concepts import KINDS

EPS = 1e-6
COMMON = {"e": (5, 7), "t": (4, 8), "u": (4, 8)}
LIMITS = {
    "yoke": {
        "W": (6, 14),
        "a": (2, 10),
        "b": (6, 30),
        "H": (7, 20),
        "p": (4, 26),
        "s": (5, 12),
    },
    "disk": {"R": (8, 17), "b": (5, 25), "H": (5, 18), "p": (2, 20)},
    "link": {"W": (6, 14), "L": (10, 55), "B": (5, 12)},
}


def validate(kind, d):
    limits = {**COMMON, **LIMITS[kind]}
    if not isinstance(d, dict) or set(d) != set(limits):
        raise ValueError("invalid drive dimensions")
    for name, (low, high) in limits.items():
        x = number(d[name])
        if not low <= x <= high or abs(20 * x - round(20 * x)) > 1e-8:
            raise ValueError("outside drawing grid")
    return d


def bounds(kind, d, *, perturbed, margin=False):
    """Include the full independent spacing box and both directions of slot play."""
    validate(kind, d)
    error = 0.05 if perturbed else 0
    e, t, u = d["e"], d["t"], d["u"]
    emax = e + error
    play = 0.05 if kind == "yoke" else 0
    stroke = [2 * (e - error - play), 2 * (emax + play)]
    failures = []
    if stroke[0] < 11.75 - EPS or stroke[1] > 12.25 + EPS:
        failures.append("stroke")
    if kind == "disk":
        radius = d["R"]
        extent = radius + emax
        web = [radius - emax - 2]
        first = math.pi * (radius**2 - 4) * t
        height = max(t, u)
    else:
        w = d["W"]
        extent = math.hypot(emax + w / 2, w / 2)
        web = [w / 2 - 2, e - error - 3]
        first = ((e + w) * w - 5 * math.pi) * t
        height = t + 1 + u
    interface = {}
    if kind == "link":
        length, width = d["L"], d["B"]
        pad = width / math.sqrt(2)
        left, right, half = -emax - pad, length + error + emax + pad, emax + pad
        web.extend([width / 2 - 1.5, length - error - 2.5])
        angle = math.degrees(math.asin(emax / (length - error)))
        if angle > (22 if margin else 25) + EPS:
            failures.append("rod_angle")
        interface["max_rod_deg"] = angle
        second = ((length + width) * width - 3.25 * math.pi) * u
    else:
        b, half, p = d["b"], d["H"], d["p"]
        web.extend([half - 1.5, b - p - 1.5])
        if kind == "yoke":
            a, s = d["a"], d["s"]
            left, right = -a - emax - play, b + emax + play
            web.extend([a - 1.55, half - s - 1.55, p - 3.05])
            interface["straight_spare_mm"] = s - emax
            if s - emax < (0.6 if margin else 0.25) - EPS:
                failures.append("slot_end")
            second = (
                (a + b) * 2 * half - 4 * 1.55 * s - math.pi * (1.55**2 + 1.5**2)
            ) * u
        else:
            left, right = radius - emax, radius + emax + b
            web.append(p - 1.5)
            interface.update(edge_spare_mm=half - emax, overlap_mm=min(t, u))
            if half - emax < (1 if margin else 0.5) - EPS or min(t, u) < 4 - EPS:
                failures.append("contact_runoff")
            second = (b * 2 * half - math.pi * 1.5**2) * u
    envelope = [
        min(-extent, left),
        -max(extent, half),
        0,
        max(extent, right),
        max(extent, half),
        height,
    ]
    if (
        envelope[0] < -24 - EPS
        or envelope[3] > 65 + EPS
        or envelope[4] > 24 + EPS
        or height > 16 + EPS
    ):
        failures.append("envelope")
    if min(web) < (1.8 if margin else 1.5) - EPS:
        failures.append("web")
    return {
        "failures": failures,
        "stroke_mm": stroke,
        "web_mm": min(web),
        "envelope_mm": envelope,
        "half_turn_deg": 180,
        "volume_mm3": [first, second],
        **interface,
    }


def pose(kind, d, angle):
    e = d["e"]
    x, y = e * math.cos(angle), e * math.sin(angle)
    if kind == "link":
        return [x, y, -math.asin(y / d["L"])]
    return [x + (d["R"] if kind == "disk" else 0), 0, 0]


def take_up(e):
    """If the carriage rests at reversal, the roller crosses 0.1 mm of play."""
    return math.degrees(math.acos(1 - 0.1 / e))


def rank(rows):
    if set(rows) != set(KINDS):
        raise ValueError("incomplete comparison")
    return sorted(
        (k for k in rows if rows[k]["status"] == "pass"),
        key=lambda k: (rows[k]["volume_mm3"], rows[k]["pieces"], k),
    )
