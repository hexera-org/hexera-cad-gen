"""Planar rolling-disk reach on oriented STEP line/arc contours. No raster area estimates."""

import math
from itertools import combinations, pairwise

import numpy as np

from .. import arcs, sketch

EPS = 1e-7
MAX_SPANS = 96


def _point(edge, t):
    if not edge.bulge:
        return edge.a + t * edge.d
    angle = t * edge.sweep
    x, y = edge.a - edge.center
    c, s = math.cos(angle), math.sin(angle)
    return edge.center + [c * x - s * y, s * x + c * y]


def _parameter(edge, point):
    if math.dist(point, edge.a) < EPS:
        return 0.0
    if math.dist(point, edge.b) < EPS:
        return 1.0
    if not edge.bulge:
        return float((point - edge.a) @ edge.unit) / edge.length
    a, b = edge.a - edge.center, point - edge.center
    return math.atan2(sketch.cross(a, b), a @ b) / edge.sweep


def _offset(edge, distance):
    if not edge.bulge:
        shift = distance * edge.left
        return arcs.Edge(edge.a + shift, edge.b + shift, 0)
    radius = edge.radius - math.copysign(1, edge.sweep) * distance
    if abs(radius) <= EPS:
        # Reflex arcs made by the first pass shrink back to their vertex.
        if distance > 0:
            raise ValueError("collapsed center arc")
        return None
    if radius < 0:
        return None
    scale = radius / edge.radius
    return arcs.Edge(
        edge.center + scale * (edge.a - edge.center),
        edge.center + scale * (edge.b - edge.center),
        edge.bulge,
    )


def _candidates(contours, distance):
    """Interior is left. Diverging offset tangents need a circular end cap."""
    for contour in contours:
        for i, edge in enumerate(contour):
            previous = contour[i - 1]
            a, b = previous.tangent(True), edge.tangent(False)
            turn = math.atan2(sketch.cross(a, b), a @ b)
            if abs(turn) > 1e-8 and turn * distance < 0:
                start = edge.a + distance * np.array([-a[1], a[0]])
                end = edge.a + distance * np.array([-b[1], b[0]])
                yield arcs.Edge(start, end, math.tan(turn / 4))
            shifted = _offset(edge, distance)
            if shifted is not None:
                yield shifted


def _cuts(first, second):
    # Coincident finite intervals can be zero-width passages. Do not infer
    # connectivity, even if most other portions of the boundary are regular.
    if not first.bulge and not second.bulge:
        if abs(sketch.cross(first.unit, second.unit)) < 1e-12:
            if abs((second.a - first.a) @ first.left) < EPS:
                low, high = sorted(
                    (p - first.a) @ first.unit for p in (second.a, second.b)
                )
                if max(0, low) < min(first.length, high) - EPS:
                    raise ValueError("coincident offset lines")
            return
    elif first.bulge and second.bulge and math.dist(first.center, second.center) < EPS:
        if abs(first.radius - second.radius) < EPS:
            for a, b in ((first, second), (second, first)):
                if any(
                    b.distance(p) < EPS
                    and min(math.dist(p, b.a), math.dist(p, b.b)) > EPS
                    for p in (a.a, a.b, a.mid)
                ):
                    raise ValueError("coincident offset arcs")
        return
    # _critical emits intersections and stationary pairs. Only common
    # points on BOTH finite trims can change the active nearest boundary.
    ordered = (second, first) if first.bulge and not second.bulge else (first, second)
    for p, q in arcs._critical(*ordered):
        if math.dist(p, q) > EPS or first.distance(p) > EPS or second.distance(p) > EPS:
            continue
        t, u = _parameter(first, p), _parameter(second, p)
        if 0 <= t <= 1 and 0 <= u <= 1:
            yield t, u


def _loops(edges):
    loops = []
    while edges:
        loop = [edges.pop()]
        while True:
            end = loop[-1].b
            matches = [i for i, e in enumerate(edges) if math.dist(e.a, end) < EPS]
            if math.dist(end, loop[0].a) < EPS:
                if matches:
                    raise ValueError("touching offset components")
                break
            if len(matches) != 1:
                raise ValueError("open or branching offset")
            loop.append(edges.pop(matches[0]))
        if len(loop) < 2 or abs(arcs.area(loop)) < 1e-8:
            raise ValueError("degenerate offset loop")
        # Use one shared endpoint at each computed intersection. A tiny
        # gap at a join would change parity on a ray passing through it.
        loops.append(_closed(loop))
    if not loops or not any(arcs.area(loop) > 0 for loop in loops):
        raise ValueError("missing outer offset")
    return loops


def _closed(loop):
    if any(math.dist(loop[j - 1].b, e.a) > EPS for j, e in enumerate(loop)):
        raise ValueError("inconsistent join")
    return [arcs.Edge(loop[j - 1].b, e.b, e.bulge) for j, e in enumerate(loop)]


def _outline(contours, distance):
    candidates = list(_candidates(contours, distance))
    if not 1 <= len(candidates) <= MAX_SPANS:
        raise ValueError("offset complexity")
    cuts = [{0.0, 1.0} for _ in candidates]
    for i, j in combinations(range(len(candidates)), 2):
        for a, b in _cuts(candidates[i], candidates[j]):
            cuts[i].add(a)
            cuts[j].add(b)
    pieces = [
        (edge, a, b)
        for edge, events in zip(candidates, cuts, strict=True)
        for a, b in pairwise(sorted(events))
        if (b - a) * edge.length > EPS
    ]
    if not pieces or len(pieces) > 1024:
        raise ValueError("offset subdivision limit")
    # Each open interval has no other offset crossing. Keep exposed spans,
    # checking the sign on either side as well as distance along the trim.
    probes = np.array(
        [_point(e, a + t * (b - a)) for e, a, b in pieces for t in (0.25, 0.5, 0.75)]
    )
    gaps = arcs.signed_distance(probes, contours).reshape(-1, 3) - distance
    kept = []
    for (edge, a, b), gap in zip(pieces, gaps, strict=True):
        if np.all(gap * math.copysign(1, distance) < -EPS):
            continue
        if not np.all(abs(gap) < EPS):
            raise ValueError("ambiguous offset interval")
        if a == 0 and b == 1:
            kept.append(edge)
        else:
            kept.append(
                arcs.Edge(
                    _point(edge, a), _point(edge, b), math.tan((b - a) * edge.sweep / 4)
                )
            )
    if not 1 <= len(kept) <= MAX_SPANS:
        raise ValueError("unresolved offset")
    probes = np.array([e.mid + s * e.left for e in kept for s in (-1e-6, 1e-6)])
    sides = arcs.signed_distance(probes, contours).reshape(-1, 2) - distance
    if not np.all((sides[:, 0] < -EPS) & (sides[:, 1] > EPS)):
        raise ValueError("unresolved offset side")
    return _loops(kept)


def _area(loops):
    return math.fsum(map(arcs.area, loops))


def _same_boundary(original, swept):
    # Full coverage must not depend on the summation order of the area
    # integral. Require a bijection of oriented finite trims, not equal area.
    if len(original) != len(swept):
        return False
    pool = [e for loop in swept for e in loop]
    for loop in original:
        for edge in loop:
            matches = [
                i
                for i, e in enumerate(pool)
                if bool(e.bulge) == bool(edge.bulge)
                and max(
                    math.dist(edge.a, e.a),
                    math.dist(edge.b, e.b),
                    math.dist(edge.mid, e.mid),
                )
                <= 1e-9
            ]
            if len(matches) != 1:
                return False
            pool.pop(matches[0])
    return not pool


def _audit(contours, centers, swept, clearance, radius):
    # Independent witnesses can veto a missed component, including a lost
    # hole. They do not supply any area or establish reach by sampling.
    extents = np.array([p for loop in contours for e in loop for p in (e.a, e.mid)])
    low, high = extents.min(axis=0), extents.max(axis=0)
    t = (np.arange(31) + 0.5) / 31
    grid = low + (high - low) * np.stack(np.meshgrid(t, t), axis=-1).reshape(-1, 2)
    for source, target, distance in (
        (contours, centers, clearance),
        (centers, swept, -radius),
    ):
        probes = np.vstack((grid, [e.mid for loop in source for e in loop]))
        expected = arcs.signed_distance(probes, source) - distance
        observed = arcs.signed_distance(probes, target)
        if not np.isfinite([expected, observed]).all() or np.any(
            (np.abs(expected) > EPS)
            & (np.abs(observed) > EPS)
            & ((observed > 0) != (expected > 0))
        ):
            raise ValueError("inconsistent offset membership")


def _entries(centers, contours, clearance):
    # A point immediately left of each positive boundary is in that
    # component, including when its area centroid lies inside an island.
    entries = []
    for loop in centers:
        if arcs.area(loop) <= 0:
            continue
        candidates = []
        for e in loop:
            candidates.extend(
                e.mid + e.left * min(e.length, clearance) * s
                for s in (0.25, 0.05, 0.01, 0.001)
            )
        points = np.array(candidates)
        depths = arcs.signed_distance(points, centers)
        # Stay in the same component by keeping displacement shorter than
        # the distance from the starting midpoint to every other boundary.
        for j, e in enumerate(loop):
            limit = min(
                float(other.distance(e.mid))
                for ring in centers
                for other in ring
                if other is not e
            )
            for k in range(4 * j, 4 * j + 4):
                if math.dist(points[k], e.mid) >= limit:
                    depths[k] = -1
        i = int(depths.argmax())
        if (
            depths[i] <= EPS
            or arcs.signed_distance(points[i : i + 1], contours)[0] < clearance
        ):
            raise ValueError("no interior entry witness")
        entries.append(points[i].tolist())
    return sorted(entries)


def footprint(contours, radius, clearance):
    """Erode the pocket by the required clearance, dilate centers by cutter only."""
    if not 0 < radius <= clearance:
        raise ValueError("invalid rolling disk")
    contours = [_closed(loop) for loop in contours]
    centers = _outline(contours, clearance)
    swept = _outline(centers, -radius)
    area = _area(contours)
    available = _area(centers)
    covered = _area(swept)
    if not 0 < available <= covered or covered > area + max(1e-8, area * 1e-9):
        raise ValueError("inconsistent coverage area")
    if covered < math.pi * radius**2 - max(1e-8, area * 1e-9):
        raise ValueError("missing swept disk")
    _audit(contours, centers, swept, clearance, radius)
    samples = np.array([e.mid for loop in swept for e in loop])
    if np.any(arcs.signed_distance(samples, contours) < -EPS):
        raise ValueError("swept disk crosses a wall")
    return contours, centers, swept


def measure(contours, radius, clearance, *, collect=None, collect_centers=None):
    contours, centers, swept = footprint(contours, radius, clearance)
    area, available, covered = map(_area, (contours, centers, swept))
    entries = _entries(centers, contours, clearance)
    same = clearance == radius and _same_boundary(contours, swept)
    if same and not math.isclose(covered, area, rel_tol=1e-10, abs_tol=1e-9):
        raise ValueError("full boundary area mismatch")
    if not same and covered >= area:
        raise ValueError("unresolved residual area")
    # Report a missed boundary witness for redesign, not a largest-gap claim.
    boundary = np.array([p for loop in contours for e in loop for p in (e.a, e.mid)])
    gaps = -arcs.signed_distance(boundary, swept)
    far = int(gaps.argmax())
    if same and gaps[far] > EPS:
        raise ValueError("missing boundary witness")
    if collect is not None:
        collect.extend(swept)
    if collect_centers is not None:
        collect_centers.extend(centers)
    return {
        **(
            {
                "missed_uv": boundary[far].tolist(),
                "missed_distance_mm": float(gaps[far]),
            }
            if gaps[far] > EPS
            else {}
        ),
        "center_components": len(entries),
        "entries_uv": entries,
        "center_area_mm2": available,
        "reachable_mm2": covered,
        "boundary_matched": same,
        "unreachable_mm2": 0.0 if same else area - covered,
        "fraction": 1.0 if same else covered / area,
    }
