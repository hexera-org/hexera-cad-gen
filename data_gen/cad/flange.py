"""End-face bolt circles on imported STEP solids. All distances are in mm."""

import math
from dataclasses import asdict, dataclass

from ..program import number
from ..strict import key
from . import attachment, interfaces, journal

EPS = 1e-5


@dataclass(frozen=True)
class Pattern:
    count: int
    pitch_radius: float
    hole_radius: float
    bottom: float
    top: float
    register_radius: float
    register_end: float
    support: str
    stock: float
    # Optional additional through openings: one uniform circle halfway
    # between every two fasteners, separate from the fastener size range.
    relief_range: tuple | None = None

    def __post_init__(self):
        if (
            type(self.count) is not int
            or not 3 <= self.count <= 32
            or self.support not in ("zmin", "zmax")
            or number(self.top) - number(self.bottom) <= EPS
            or min(map(number, (self.hole_radius, self.register_radius, self.stock)))
            <= EPS
            or number(self.pitch_radius)
            <= self.register_radius + self.stock + self.hole_radius
            or self.pitch_radius * math.sin(math.pi / self.count)
            <= self.hole_radius + self.stock
        ):
            raise ValueError("invalid bolt circle")
        end = number(self.register_end)
        if (self.support == "zmin" and end < self.top) or (
            self.support == "zmax" and end > self.bottom
        ):
            raise ValueError("short register specification")
        if self.relief_range is not None:
            if not isinstance(self.relief_range, tuple) or len(self.relief_range) != 2:
                raise ValueError("invalid relief specification")
            lo, hi = map(number, self.relief_range)
            if not self.hole_radius + EPS < lo <= hi < self.pitch_radius:
                raise ValueError("ambiguous relief range")

    def centers(self, phase=0):
        for i in range(self.count):
            angle = math.tau * (i + phase) / self.count
            yield (
                self.pitch_radius * math.cos(angle),
                self.pitch_radius * math.sin(angle),
            )

    @property
    def face(self):
        return self.bottom if self.support == "zmin" else self.top


def match(pattern, walls, openings):
    """Every inner support wire must correspond to one intact, classified land."""
    journal.validate_walls(walls)
    remaining = [
        w
        for w in walls
        if w["inward"]
        and w["axis"] == "z"
        and any(abs(rim[2] - pattern.face) < EPS for rim in w["rims_mm"])
    ]
    if type(openings) is not int or len(remaining) != openings:
        raise ValueError("unresolved support opening")

    def take(x, y, r, lo, hi, role):
        matches = [
            w
            for w in remaining
            if abs(w["radius_mm"] - r) < EPS
            and math.dist(w["rims_mm"][0], [x, y, lo]) < EPS
            and math.dist(w["rims_mm"][1], [x, y, hi]) < EPS
        ]
        if len(matches) != 1:
            raise ValueError("missing or ambiguous " + role)
        remaining.remove(matches[0])
        return matches[0]

    a, b = sorted((pattern.face, pattern.register_end))
    register = take(0, 0, pattern.register_radius, a, b, "register")
    bolts = [
        take(x, y, pattern.hole_radius, pattern.bottom, pattern.top, "bolt")
        for x, y in pattern.centers()
    ]
    reliefs = []
    if remaining:
        if pattern.relief_range is None or len(remaining) != pattern.count:
            raise ValueError("unexpected support openings")
        lo, hi = pattern.relief_range
        radius = min(w["radius_mm"] for w in remaining)
        if not all(lo - EPS <= w["radius_mm"] <= hi + EPS for w in remaining):
            raise ValueError("unexpected relief size")
        reliefs = [
            take(x, y, radius, pattern.bottom, pattern.top, "relief")
            for x, y in pattern.centers(0.5)
        ]
    return {"register": register, "bolts": bolts, "reliefs": reliefs}


def inspect(raw, pattern, *, tool_end=None, extra=()):
    """Prove full annular seats and (optionally) an unobstructed axial approach."""
    height = pattern.top - pattern.bottom
    r = pattern.hole_radius
    outer = r + pattern.stock
    gauges = []
    capacities = []
    for x, y in pattern.centers():
        gauges.append({"shape": ["ring_z", x, y, pattern.bottom, height, r, outer]})
        capacities.append(math.pi * height * (outer**2 - r**2))
        if tool_end is not None:
            z = pattern.top if pattern.support == "zmin" else pattern.bottom
            length = (number(tool_end) - z) * (1 if pattern.support == "zmin" else -1)
            if length <= EPS:
                raise ValueError("invalid tool approach")
            start = min(z, tool_end)
            gauges.append(
                {
                    "shape": ["z", x, y, start, length, outer],
                    "void_bounds": [
                        x - outer,
                        y - outer,
                        start,
                        x + outer,
                        y + outer,
                        start + length,
                    ],
                }
            )
            capacities.append(math.pi * length * outer**2)
    gauges.extend(extra)
    measured = interfaces.inspect(raw, gauges, support=pattern.support)
    facts = measured["facts"]
    if (
        abs(facts["bounds"][2 if pattern.support == "zmin" else 5] - pattern.face) > EPS
        or facts["shells"] != 1
        or facts["loose_entities"]
        or facts["edge_incidence_errors"]
    ):
        raise ValueError("invalid flange support")
    roles = match(pattern, measured["walls"], measured["openings"])
    for i, row in enumerate(measured["regions"]):
        if (
            not row["capacity_mm3"] > 0
            or row["violation_mm3"] != 0
            or (
                i < len(capacities)
                and not math.isclose(row["capacity_mm3"], capacities[i], abs_tol=EPS)
            )
        ):
            raise ValueError("stock or access violation at gauge " + str(i))
    return {
        "step_sha256": attachment.digest(raw),
        "pattern_id": key(asdict(pattern)),
        "measurement_id": measured["request_id"],
        "openings": measured["openings"],
        "gauges": measured["regions"],
        **roles,
        "manufacturing_qualified": False,
    }
