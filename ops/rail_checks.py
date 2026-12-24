"""Independent acceptance of the rail concepts for mount brief A only."""

from fractions import Fraction
from itertools import product
from math import prod

from . import mount_checks as checks
from .mount_pilot import BRIEFS

# The competition limits the overall footprint, not the old slide blank.
# The new supports must still span the entire swept slide.
BRIEF = {**BRIEFS[0], "slide_max": BRIEFS[0]["base_max"]}


def deck_conflict():
    """At a common x coordinate each slot must pass a 1.8 mm shank."""
    small, large = [pitch / 2 for _, pitch in BRIEF["motors"]]
    travel = BRIEF["travel"]
    separation = large - small
    if separation > 2 * travel:
        raise ValueError("swept center lines do not overlap")
    return {
        "row_spacing_mm": separation,
        "overlap_length_mm": 2 * travel - separation,
        "maximum_web_mm": float(Fraction(str(separation)) - 2 * Fraction("2.4")),
        "required_web_mm": 3,
    }


def _valid(data, kind):
    sizes = {"rails": 4, "slide": 3, "clamp": 4, kind: 4 if kind == "strip" else 2}
    return (
        isinstance(data, dict)
        and data.keys() == sizes.keys()
        and all(
            isinstance(data[k], list)
            and len(data[k]) == n
            and all(
                type(x) in (int, float)
                and 0 < x <= 150
                and (Fraction(str(x)) * 10).denominator == 1
                for x in data[k]
            )
            for k, n in sizes.items()
        )
    )


def drawing(data):
    """Expand the positive quadrant; no dimension search or correction."""
    length, _inner, outer, t = data["rails"]
    x, y, half, r = data["clamp"]
    studs = sorted(checks.corners(x, y))
    slots = [[round(u - half, 1), round(u + half, 1), v, r] for u, v in studs]
    holes = [
        [a, b, 2]
        for _, pitch in BRIEF["motors"]
        for a, b in sorted(checks.corners(pitch / 2, pitch / 2))
    ]
    return {
        "slide": data["slide"],
        "slide_cuts": [[0, 0, 12], *holes, *slots],
        "studs": [list(p) for p in studs],
        "base": [length, 2 * outer, t],
        "base_cuts": [[a, b, 3] for a, b in sorted(checks.corners(*BRIEF["anchorXY"]))]
        + [[a, b, 2.5] for a, b in studs]
        + [[-10, 10, 0, 7]],
    }


def supports(data):
    length, inner, outer, t = checks._exact(data["rails"])
    x, y = checks._exact(data["clamp"][:2])
    if "strip" in data:
        _size, width, _depth, pin = checks._exact(data["strip"])
        edge = outer - width / 2
    else:
        pin, edge = checks._exact(data["roller"])
    for sign in (-1, 1):
        mid = (outer + inner) / 2
        holes = [
            [s * u, sign * (v - mid), r]
            for u, v, r in ((64, 44, 3), (x, y, 2.5), (pin, edge, 1.5))
            for s in (-1, 1)
        ]
        yield [length, outer - inner, t], holes, sign * mid


def inspect(data, kind, *, wide=False):
    if kind not in ("strip", "roller"):
        raise ValueError("unknown guide type")
    if not _valid(data, kind):
        return ["invalid_drawing"]
    length, inner, outer, _t = checks._exact(data["rails"])
    width, height, _ = checks._exact(data["slide"])
    x, y, _half, _r = checks._exact(data["clamp"])
    issues = []
    if not 13 <= inner < outer <= 53 or width + 20 > length or height > 2 * outer:
        return ["rail_envelope"]
    if not all(
        checks._plate(size, cuts, [150, 53]) for size, cuts, _ in supports(data)
    ):
        issues.append("rail_web")
    # Use the existing slide/fastener checks. The virtual connecting plate
    # is only for those interface tests. Actual supports are checked above.
    design = drawing(data)
    shift, limit = (0.5, 3.6) if wide else (0.25, 3.5)
    issues.extend(checks.inspect(BRIEF, design, slot_limit=limit))
    if min(width / 2 - x - 10, height / 2 - y) < Fraction("6.5"):
        issues.append("head_margin")
    if "strip" in data:
        span, w, h, bolt = checks._exact(data["strip"])
        if not (
            width + 20 <= span <= length
            and w <= outer - inner
            and checks._plate(
                [span, w, h], [[u, 0, 1.5] for u in (-bolt, bolt)], [150, 53]
            )
        ):
            issues.append("strip_support")
        gap = outer - w - height / 2
    else:
        u, v = checks._exact(data["roller"])
        if not (
            12 <= u <= width / 2 - 12
            and inner + 4 <= v <= outer - 4
            and u + 4 <= length / 2
        ):
            issues.append("roller_support")
        gap = v - 4 - height / 2
    if not Fraction("0.4") <= gap <= Fraction("0.9"):
        issues.append("guide_gap")
    if any(
        checks.inspect(
            BRIEF, checks.perturb(design, dx, dy), guide_radius=3.1, slot_limit=limit
        )
        for dx, dy in product((-shift, 0, shift), repeat=2)
    ):
        issues.append("registration")
    return issues


def stock_cost(data):
    volume = sum(prod(size) for size, _, _ in supports(data)) + prod(
        checks._exact(data["slide"])
    )
    if "strip" in data:
        volume += 2 * prod(checks._exact(data["strip"][:3]))
    return {"billet_mm3": float(volume), "custom_pieces": 5 if "strip" in data else 3}


def refine_roller(original):
    """Offline +/-0.50 experiment. Search in tenths, never edit the paid answer."""
    if inspect(original, "roller"):
        raise ValueError("expected a verified roller drawing")
    # R2.5 shank + 0.6 radial clearance + 0.5 transverse error = R3.6.
    # At this lower bound any longitudinal error must be covered by the
    # straight portion. Monotone web constraints give minimum dimensions.
    radius, shift, web = 36, 5, 30
    length, inner, outer, t = original["rails"]
    slide_x, slide_y, height = original["slide"]
    x, y, _, _ = original["clamp"]
    u, v = original["roller"]
    candidates = []
    for dx, dy, extra in product(range(13), range(6), range(4)):
        px = round(x * 10) + dx
        py = round(y * 10) + dy
        half = 105 + extra
        if 2 * (px - half - radius) < web:
            continue
        border = radius + shift + web
        sx = max(round(slide_x * 10), 2 * (px + half + border))
        sy = max(round(slide_y * 10), 2 * (py + border))
        # Nearest outward roller center giving the minimum 0.4 mm gap.
        ry = max(round(v * 10), (sy + 1) // 2 + 44)
        edge = max(round(outer * 10), ry + 45)
        if edge > 530:
            continue
        row = {
            "rails": [length, inner, edge / 10, t],
            "slide": [sx / 10, sy / 10, height],
            "clamp": [px / 10, py / 10, half / 10, radius / 10],
            "roller": [u, ry / 10],
        }
        candidates.append(row)
    for row in sorted(candidates, key=lambda d: stock_cost(d)["billet_mm3"]):
        if not inspect(row, "roller", wide=True):
            return row
    raise ValueError("no verified drawing in bounded neighborhood")
