"""Planar four-bar closure and continuous input/output angle bounds, in radians."""

import cmath
import math
from itertools import combinations, product

from ..program import identifier, number
from . import insertion, language, placement

GROUPS = ("ground", "driver", "coupler", "rocker")
EPS = 1e-6


def contract(item, parts, env):
    if set(item) - {"drive_pins"} != {
        "kind",
        "groups",
        "pivots",
        "limits_deg",
        "minimum_mm",
        "minimum_transmission_deg",
        "output",
    }:
        raise ValueError("invalid four-bar fields")
    groups = item["groups"]
    if (
        not isinstance(groups, dict)
        or set(groups) != set(GROUPS)
        or not all(isinstance(g, list) and g for g in groups.values())
    ):
        raise ValueError("expected four rigid groups")
    members = [identifier(n) for g in groups.values() for n in g]
    if len(members) != len(parts) or set(members) != set(parts) or len(parts) > 12:
        raise ValueError("missing or repeated four-bar member")

    def scalar(v):
        return language.scalar(v, env, set())

    def pair(v):
        if not isinstance(v, list) or len(v) != 2:
            raise ValueError("expected coordinate pair")
        return list(map(scalar, v))

    limits = pair(item["limits_deg"])
    minimum = scalar(item["minimum_mm"])
    angle = scalar(item["minimum_transmission_deg"])
    if (
        not -90 <= limits[0] < 0 < limits[1] <= 90
        or not 1 <= angle < 90
        or minimum <= insertion.GUARD_MM
    ):
        raise ValueError("invalid four-bar limits")
    joints = item["pivots"]
    if not isinstance(joints, list) or len(joints) != 4:
        raise ValueError("expected four pivots in loop order")
    extras = item.get("drive_pins", [])
    if not isinstance(extras, list) or len(extras) > 4:
        raise ValueError("expected up to four drive pins")
    resolved = []
    connected = set()
    couplings = []
    for i, joint in enumerate(joints + extras):
        if not isinstance(joint, dict) or set(joint) != {
            "shaft",
            "xy_mm",
            "bearings",
            "radial_gap_mm",
        }:
            raise ValueError("invalid pivot declaration")
        shaft = identifier(joint["shaft"])
        bearings = joint["bearings"]
        if not isinstance(bearings, list) or not 1 <= len(bearings) <= 6:
            raise ValueError("missing pivot bearings")
        lands = []
        for row in bearings:
            if not isinstance(row, list) or len(row) != 3 or scalar(row[2]) <= EPS:
                raise ValueError("expected bearing, axial station and overlap")
            lands.append([identifier(row[0]), scalar(row[1]), scalar(row[2])])
        participants = {shaft, *(r[0] for r in lands)}
        gap = pair(joint["radial_gap_mm"])
        if any(r[0] == shaft for r in lands) or not minimum <= gap[0] < gap[1]:
            raise ValueError("invalid pivot fit")
        if i < 4:
            connected.update(participants)
            sides = [set(groups[GROUPS[k % 4]]) for k in (i, i + 1)]
            if not participants <= sides[0] | sides[1] or not all(
                participants & s for s in sides
            ):
                raise ValueError("invalid joint connectivity")
        elif len(participants) < 3 or not any(
            participants <= set(group) for group in groups.values()
        ):
            raise ValueError("drive pin must join distinct members in one rigid group")
        else:
            couplings.append(participants)
        resolved.append(
            {
                "shaft": shaft,
                "xy_mm": pair(joint["xy_mm"]),
                "bearings": lands,
                "radial_gap_mm": gap,
            }
        )
    for _ in couplings:
        for members_at_pin in couplings:
            if connected & members_at_pin:
                connected.update(members_at_pin)
    if connected != set(parts):
        raise ValueError("member has no measured pivot")
    output = item["output"]
    if (
        not isinstance(output, dict)
        or set(output) != {"part", "vertex_mm", "minimum_deg", "maximum_deg"}
        or output["part"] not in groups["rocker"]
    ):
        raise ValueError("expected rocker output")
    low, high = map(scalar, (output["minimum_deg"], output["maximum_deg"]))
    if not 0 < low < high < 180:
        raise ValueError("invalid output range")
    return {
        "kind": "fourbar",
        "groups": groups,
        "pivots": resolved[:4],
        "drive_pins": resolved[4:],
        "limits_deg": limits,
        "minimum_mm": minimum,
        "minimum_transmission_deg": angle,
        "output": {
            "part": output["part"],
            "vertex_mm": placement.vector(output["vertex_mm"], env),
            "minimum_deg": low,
            "maximum_deg": high,
        },
    }


def _cross(a, b):
    return (a.conjugate() * b).imag


def _xy(z):
    return [z.real, z.imag]


def solve(metrics, theta):
    """Follow the signed circle intersection selected by the neutral assembly."""
    a, b, c, d = (complex(*p) for p in metrics["axes_mm"])
    q = a + (b - a) * cmath.exp(1j * theta)
    v = d - q
    distance = abs(v)
    length, h = abs(c - b), abs(c - d)
    if not abs(length - h) + EPS < distance < length + h - EPS:
        raise ValueError("unreachable or singular closure")
    x = (distance**2 + length**2 - h**2) / (2 * distance)
    y2 = length**2 - x**2
    if y2 <= EPS**2:
        raise ValueError("unresolved circle intersection")
    p = q + v / distance * complex(x, metrics["branch"] * math.sqrt(y2))
    if max(abs(abs(p - d) - h), abs(abs(p - q) - length)) > EPS:
        raise ValueError("inconsistent loop closure")
    return {
        "driver": theta,
        "coupler": cmath.phase((p - q) / (c - b)),
        "rocker": cmath.phase((p - d) / (c - d)),
        "b_mm": _xy(q),
        "c_mm": _xy(p),
    }


def analyze(axes, limits, minimum_angle):
    """Enclose both transmission sines, including extrema between commands."""
    a, b, c, d = [complex(*map(number, p)) for p in axes]
    if min(abs(u - v) for u, v in combinations((a, b, c, d), 2)) <= EPS:
        raise ValueError("coincident pivots")
    r, length, h = abs(b - a), abs(c - b), abs(c - d)
    lo, hi = map(math.radians, limits)
    phase = cmath.phase((d - a) / (b - a))
    # The squared diagonal is a shifted cosine. Its extrema can occur at
    # the input stops or where driver and ground are parallel.
    candidates = [lo, hi] + [
        t for k in range(-2, 3) if lo <= (t := phase + k * math.pi) <= hi
    ]
    ds = [abs(d - a - (b - a) * cmath.exp(1j * t)) for t in candidates]
    if min(ds) <= abs(length - h) + EPS or max(ds) >= length + h - EPS:
        raise ValueError("unreachable or singular closure within travel")
    cos_max = max(abs((length**2 + h**2 - s**2) / (2 * length * h)) for s in ds)
    sine = math.sqrt(max(0, 1 - cos_max**2)) - 1e-9
    floor = math.sin(math.radians(minimum_angle))
    if sine < floor:
        raise ValueError("rocker transmission angle")
    # Project the differentiated closure onto normals to the other link.
    # Speeds are angular derivatives with respect to the drive angle.
    rates = [0, 1, r / (length * sine), r / (h * sine)]
    if max(abs(lo), hi) * rates[3] >= math.pi - 1e-6:
        raise ValueError("ambiguous output turn")
    metrics = {
        "axes_mm": axes,
        "branch": 1 if _cross(d - b, c - b) > 0 else -1,
        "rates": rates,
        "limits_rad": [lo, hi],
        "lengths_mm": [r, length, h, abs(d - a)],
    }
    if abs(solve(metrics, 0)["rocker"]) > 1e-8:
        raise ValueError("wrong assembly branch")
    # Bound signed driver/rod sine on each subinterval. Its derivative
    # magnitude is bounded by 1 + the rod angular rate. Excludes a dead
    # point or reversal even if the two stop measurements look correct.
    lower = 1.0
    start = cmath.phase((c - b) / (b - a))
    width = (hi - lo) / 128
    for i in range(128):
        theta = lo + (i + 0.5) * width
        alpha = start + solve(metrics, theta)["coupler"] - theta
        lower = min(lower, abs(math.sin(alpha)) - (1 + rates[2]) * width / 2 - 1e-9)
    if lower < floor:
        raise ValueError("driver transmission angle or reversal")
    metrics["transmission_lower_deg"] = [
        math.degrees(math.asin(v)) for v in (lower, sine)
    ]
    metrics["output_deg"] = [
        math.degrees(solve(metrics, t)["rocker"]) for t in (lo, hi)
    ]
    return metrics


def transform(metrics, group, pose):
    if group == "ground":
        return [0, 0, 0]
    origin = metrics["axes_mm"][{"driver": 0, "coupler": 1, "rocker": 3}[group]]
    dest = pose["b_mm"] if group == "coupler" else origin
    shift = complex(*dest) - complex(*origin) * cmath.exp(1j * pose[group])
    return [*_xy(shift), pose[group]]


def paths(metrics, groups, boxes, minimum):
    """Use invariant layer gaps or per-pair conservative relative travel."""
    roles = {name: i for i, group in enumerate(GROUPS) for name in groups[group]}
    rates = metrics["rates"]
    axes = metrics["axes_mm"]
    lo, hi = metrics["limits_rad"]

    def radius(name, pivot):
        box = boxes[name]
        return (
            max(
                math.dist(x, axes[pivot])
                for x in product(*zip(box[:2], box[3:5], strict=True))
            )
            + insertion.GUARD_MM
        )

    def speed(name):
        i = roles[name]
        return rates[i] * radius(name, [0, 0, 1, 3][i]) + (
            metrics["lengths_mm"][0] if i == 2 else 0
        )

    for a, b in combinations(sorted(roles), 2):
        i, j = roles[a], roles[b]
        if i == j:
            continue
        gap = (
            max(boxes[a][2] - boxes[b][5], boxes[b][2] - boxes[a][5])
            - insertion.GUARD_MM
        )
        bound = speed(a) + speed(b)
        if (i - j) % 4 in (1, 3):
            # Both bodies share a moving pivot. In either link's frame
            # the other rotates solely about that pivot.
            joint = i if (j - i) % 4 == 1 else j
            bound = min(
                bound, (rates[i] + rates[j]) * min(radius(a, joint), radius(b, joint))
            )
        yield (
            [a, b],
            gap if gap >= minimum else None,
            {"travel_bound_mm": bound * (hi - lo)},
        )
