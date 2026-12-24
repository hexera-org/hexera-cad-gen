"""Geometric acceptance rules for the adjustable mount pilot (mm)."""

from copy import deepcopy
from fractions import Fraction
from itertools import combinations, product
from math import hypot


def corners(x, y):
    return set(product((-x, x), (-y, y)))


def segment(cut):
    # A round hole is a zero-length horizontal capsule.
    return (cut[0], *cut) if len(cut) == 3 else tuple(cut)


def web(a, b):
    left, right, y, r = segment(a)
    start, end, v, s = segment(b)
    return hypot(max(0, left - end, start - right), y - v) - r - s


def _exact(row):
    return [Fraction(str(x)) for x in row]


def _webs(size, cuts, required):
    """Compare decimal dimensions without rounding a near-limit failure up."""
    required = Fraction(str(required))
    length, width, _ = _exact(size)
    segments = [segment(_exact(cut)) for cut in cuts]
    for left, right, y, r in segments:
        if (
            max(-left, right) + r + required > length / 2
            or abs(y) + r + required > width / 2
        ):
            return False
    for a, b in combinations(segments, 2):
        left, right, y, r = a
        start, end, v, s = b
        if (
            max(0, left - end, start - right) ** 2 + (y - v) ** 2
            < (r + s + required) ** 2
        ):
            return False
    return True


def covers(slot, x, y, travel, radius):
    # Distance to the center segment is convex along the requested stroke.
    left, right, v, r = _exact(slot)
    x, y, travel, radius = _exact([x, y, travel, radius])
    return (
        r >= radius
        and max(0, left - x + travel, x + travel - right) ** 2 + (y - v) ** 2
        <= (r - radius) ** 2
    )


def _plate(size, cuts, limit):
    if len(size) != 3:
        return False
    length, width, t = size
    if not (
        0 < length <= limit[0]
        and 0 < width <= limit[1]
        and 6 <= t <= 10
        and int(t) == t
    ):
        return False
    for cut in cuts:
        if len(cut) not in (3, 4):
            return False
        left, right, _, r = segment(cut)
        if r <= 0:
            return False
        if len(cut) == 4 and left >= right:
            return False
    return _webs(size, cuts, 3)


def inspect(brief, drawing, *, guide_radius=3, slot_limit=3.5):
    """After numeric schema validation, return all independently failed rules."""
    if drawing is None:
        return ["invalid_output"]
    base, slide = drawing["base"], drawing["slide"]
    studs = drawing["studs"]
    if len(studs) != 4 or any(len(p) != 2 for p in studs):
        return ["stud_count"]
    x, y = map(abs, studs[0])
    if not x or not y or set(map(tuple, studs)) != corners(x, y):
        return ["stud_symmetry"]
    issues = []
    for name in ("base", "slide"):
        if not _plate(drawing[name], drawing[name + "_cuts"], brief[name + "_max"]):
            issues.append(name + "_envelope_or_ligament")
    if issues:
        return issues
    t = brief["travel"]
    side = Fraction(max(s for s, _ in brief["motors"]), 2)
    length, width, _ = _exact(slide)
    x, y = _exact([x, y])
    if length + 2 * t > _exact(base)[0] or slide[1] > base[1]:
        issues.append("overhang")
    if x + t + 6 > length / 2 or y + 6 > width / 2:
        issues.append("head_overhang")
    if max(0, x - t - side) ** 2 + max(0, y - side) ** 2 < 64:
        issues.append("tool_access")
    if min(x, y) < 7:
        issues.append("adjacent_studs")
    base_round = {(*point, 3) for point in corners(*brief["anchorXY"])}
    base_round.update((*p, 2.5) for p in studs)
    slide_round = {
        (*p, 2) for _, pitch in brief["motors"] for p in corners(pitch / 2, pitch / 2)
    }
    for name, required in (("base", base_round), ("slide", slide_round)):
        cuts = drawing[name + "_cuts"]
        holes = {tuple(c) for c in cuts if len(c) == 3}
        slots = [c for c in cuts if len(c) == 4]
        if name == "base":
            if holes != required:
                issues.append("base_holes")
            if len(slots) != 1 or not (
                slots[0][2] == 0 and slots[0][3] <= 8 and covers(slots[0], 0, 0, t, 6)
            ):
                issues.append("shaft_travel")
        else:
            if (
                not required <= holes
                or len(holes) != 9
                or not any(a == b == 0 and 11.5 <= r <= 12 for a, b, r in holes)
            ):
                issues.append("motor_interface")
            if (
                len(slots) != 4
                or not all(3 <= s[3] <= slot_limit for s in slots)
                or not all(
                    sum(covers(s, a, b, t, guide_radius) for s in slots) == 1
                    for a, b in studs
                )
                or not all(
                    sum(covers(s, a, b, t, guide_radius) for a, b in studs) == 1
                    for s in slots
                )
            ):
                issues.append("guide_travel")
    return issues


def margins(brief, drawing):
    """Nominal reserve above each requested limit, not a tolerance stack."""
    t = brief["travel"]
    x, y = map(abs, drawing["studs"][0])
    side = max(s for s, _ in brief["motors"]) / 2
    slots = [s for s in drawing["slide_cuts"] if len(s) == 4]
    (shaft,) = [s for s in drawing["base_cuts"] if len(s) == 4]

    def reserve(cut, u, v, r):
        left, right, w, radius = cut
        return radius - r - hypot(max(0, left - u + t, u + t - right), v - w)

    def ligament(name):
        cuts = drawing[name + "_cuts"]
        length, width, _ = drawing[name]
        distances = [web(a, b) for a, b in combinations(cuts, 2)]
        for cut in cuts:
            left, right, v, r = segment(cut)
            distances.extend(
                (length / 2 + left - r, length / 2 - right - r, width / 2 - abs(v) - r)
            )
        return min(distances) - 3

    return {
        "head": min(
            drawing["slide"][0] / 2 - x - t - 6, drawing["slide"][1] / 2 - y - 6
        ),
        "tool": hypot(max(0, x - t - side), max(0, y - side)) - 8,
        "guide": min(
            max(reserve(s, u, v, 3) for s in slots) for u, v in drawing["studs"]
        ),
        "shaft": reserve(shaft, 0, 0, 6),
        "base_web": ligament("base"),
        "slide_web": ligament("slide"),
    }


def perturb(drawing, dx, dy):
    """Rigid XY registration error of the four guide slots only."""
    shifted = deepcopy(drawing)
    for cut in shifted["slide_cuts"]:
        if len(cut) == 4:
            for i, shift in enumerate((dx, dx, dy)):
                cut[i] = float(Fraction(str(cut[i])) + Fraction(str(shift)))
    return shifted


def sensitivity(brief, drawing, *, shift=0.25, guide_radius=3, slot_limit=3.5):
    results = []
    for dx, dy in product((-shift, 0, shift), repeat=2):
        if not (dx or dy):
            continue
        shifted = perturb(drawing, dx, dy)
        reserve = margins(brief, shifted)
        results.append(
            {
                "shift_mm": [dx, dy],
                "guide_clearance_mm": 0.5 + reserve["guide"],
                "slide_ligament_mm": 3 + reserve["slide_web"],
                "issues": inspect(
                    brief, shifted, guide_radius=guide_radius, slot_limit=slot_limit
                ),
            }
        )
    return results


def reserve_issues(brief, drawing):
    issues = []
    for name in ("base", "slide"):
        if not _webs(drawing[name], drawing[name + "_cuts"], Fraction(7, 2)):
            issues.append(name + "_web_reserve")
    x, y = map(abs, _exact(drawing["studs"][0]))
    length, width, _ = _exact(drawing["slide"])
    t = brief["travel"]
    side = Fraction(max(s for s, _ in brief["motors"]), 2)
    if min(length / 2 - x - t, width / 2 - y) < Fraction(13, 2):
        issues.append("head_reserve")
    if max(0, x - t - side) ** 2 + max(0, y - side) ** 2 < Fraction(17, 2) ** 2:
        issues.append("tool_reserve")
    shaft = next(s for s in drawing["base_cuts"] if len(s) == 4)
    if not covers(shaft, 0, 0, t, 6.5):
        issues.append("shaft_reserve")
    if any(row["issues"] for row in sensitivity(brief, drawing)):
        issues.append("registration")
    return issues


def precision_issues(brief, drawing):
    dimensions = [
        drawing["base"],
        drawing["slide"],
        *drawing["studs"],
        *drawing["base_cuts"],
        *drawing["slide_cuts"],
    ]
    issues = []
    if any((n * 10).denominator != 1 for row in dimensions for n in _exact(row)):
        issues.append("off_grid")
    if any(
        inspect(brief, perturb(drawing, dx, dy), guide_radius=3.1)
        for dx, dy in product((-0.25, 0, 0.25), repeat=2)
    ):
        issues.append("guide_reserve")
    return issues
