"""Straight-entry pocket floors reconstructed from planar STEP faces and their walls."""

import math
from itertools import combinations

import gmsh
import numpy as np

from .. import arcs, sketch
from ..crosscheck import gauge_conflicts
from ..inspect import occupancy
from .bores import EPS


def _spans(edge, wall, basis):
    """Project STEP line/circle trims into the floor frame, splitting major arcs."""
    model = gmsh.model
    lo, hi = model.getParametrizationBounds(*edge)
    circle = model.getType(*edge) == "Circle"
    count = 1
    if circle:
        sweep = float(hi[0] - lo[0])
        if not 0 < sweep <= math.tau + 1e-8:
            raise ValueError("invalid circle trim")
        count = 4 if sweep > math.pi + 1e-9 else 1
    params = np.linspace(lo[0], hi[0], 2 * count + 1)
    xyz = model.getValue(*edge, params).reshape(-1, 3)
    uv = xyz @ basis
    length = 0.0
    for j in range(count):
        a, mid, b = uv[2 * j : 2 * j + 3]
        chord = b - a
        bulge = 0.0
        if circle:
            bulge = float(-2 * sketch.cross(chord, mid - a) / (chord @ chord))
            if abs(bulge) > 1 and abs(bulge) < 1 + 1e-9:
                bulge = math.copysign(1, bulge)
        span = arcs.Edge(a, b, bulge)
        if math.dist(span.mid, mid) > EPS:
            raise ValueError("trim midpoint mismatch")
        length += span.length
        param = model.reparametrizeOnSurface(*edge, [params[2 * j + 1]], wall)
        normal = model.getNormal(wall, param)
        yield span, normal @ basis
    if not math.isclose(length, model.occ.getMass(*edge), rel_tol=1e-8, abs_tol=1e-8):
        raise ValueError("trim length mismatch")


def _wire(parts):
    # OCC wire tags do not reliably encode traversal direction after STEP import.
    span, normal = parts.pop()
    ordered = [(span, normal)]
    while parts:
        matches = [
            (j, reverse)
            for j, (edge, _) in enumerate(parts)
            for reverse, p in enumerate((edge.a, edge.b))
            if math.dist(span.b, p) <= EPS
        ]
        if len(matches) != 1:
            raise ValueError("ambiguous floor wire")
        j, reverse = matches[0]
        span, normal = parts.pop(j)
        if reverse:
            span = arcs.Edge(span.b, span.a, -span.bulge)
        ordered.append((span, normal))
    if math.dist(span.b, ordered[0][0].a) > EPS:
        raise ValueError("open floor wire")
    return ordered


def floor_wires(face, basis):
    """Return ordered trims, wall normals and adjacent wall IDs per wire."""
    model = gmsh.model
    wires = model.occ.getCurveLoops(face[1])[1]
    if (
        not 1 <= len(wires) <= sketch.MAX_LOOPS
        or sum(map(len, wires)) > sketch.MAX_VERTICES
    ):
        return None
    loops = []
    for wire in wires:
        parts = []
        walls = set()
        for tag in wire:
            edge = (1, abs(int(tag)))
            neighbors = set(model.getAdjacencies(*edge)[0]) - {face[1]}
            kind = model.getType(*edge)
            if len(neighbors) != 1 or kind not in ("Line", "Circle"):
                return None
            wall = int(next(iter(neighbors)))
            if model.getType(2, wall) != ("Plane" if kind == "Line" else "Cylinder"):
                return None
            walls.add(wall)
            parts.extend(_spans(edge, wall, basis))
        loops.append((_wire(parts), walls))
    loops.sort(key=lambda row: -abs(arcs.area([e for e, _ in row[0]])))
    return loops


def _profile(face, axis, basis, origin, depth):
    loops = floor_wires(face, basis)
    if not loops:
        return None
    walls = {
        w for _, ids in loops for w in ids if gmsh.model.getType(2, w) == "Cylinder"
    }
    contours = []
    for j, (loop, _) in enumerate(loops):
        if (arcs.area([e for e, _ in loop]) > 0) != (j == 0):
            loop = [(arcs.Edge(e.b, e.a, -e.bulge), n) for e, n in reversed(loop)]
        # Once oriented, pocket air is to the left even along an island or
        # a reflex turn. A boss top has the opposite wall orientation.
        if any(math.dist(e.left, n) > 1e-7 for e, n in loop):
            return None
        contours.append([e for e, _ in loop])
    shape = profile_shape(contours, origin, axis, basis[:, 0], depth)
    area = math.fsum(map(arcs.area, contours))
    if not math.isclose(
        area, gmsh.model.occ.getMass(*face), rel_tol=1e-8, abs_tol=1e-8
    ):
        raise ValueError("floor area mismatch")
    return contours, shape, area, walls


def profile_shape(contours, origin, axis, u, depth):
    curved = any(e.bulge for loop in contours for e in loop)
    shape = [
        "arcprofile3d" if curved else "profile3d",
        *origin.tolist(),
        float(depth),
        *axis.tolist(),
        *u.tolist(),
    ]
    for loop in contours:
        shape.append(len(loop))
        for edge in loop:
            shape.extend(edge.a.tolist())
            if curved:
                shape.append(edge.bulge)
    sketch.validate(shape)
    return shape


def _seeds(contours, center, centroid):
    yield centroid
    yield center
    # Exact centerlines of parallel straight flanks avoid rejecting a tool
    # equal to the width of a long slot just because a cell was off center.
    lines = [e for loop in contours for e in loop if not e.bulge]
    for a, b in combinations(lines, 2):
        if abs(sketch.cross(a.unit, b.unit)) > 1e-10 or a.unit @ b.unit >= 0:
            continue
        lo, hi = sorted(((b.a - a.a) @ a.unit, (b.b - a.a) @ a.unit))
        start, end = max(0, lo), min(a.length, hi)
        if start < end:
            yield (
                a.a
                + a.unit * ((start + end) / 2)
                + a.left * (((b.a - a.a) @ a.left) / 2)
            )


def clearance(contours, low, high, centroid):
    """Maximize signed trim distance. Keep a feasible disk even on work exhaustion."""
    center = (low + high) / 2
    half = (high - low) / 2
    seeds = np.array(list(_seeds(contours, center, centroid)))
    distances = arcs.signed_distance(seeds, contours)
    index = int(distances.argmax())
    best, point = float(distances[index]), seeds[index]
    # A disk cannot exceed the narrower dimension of the enclosing box.
    upper = float(half.min())
    cells = center[None, :]
    offsets = np.array([[-1, -1], [-1, 1], [1, -1], [1, 1]])
    for _ in range(24):
        if (best > 0 and upper - best <= 0.001) or len(cells) > 2048:
            break
        half = half / 2
        cells = (cells[:, None, :] + half * offsets).reshape(-1, 2)
        distances = arcs.signed_distance(cells, contours)
        index = int(distances.argmax())
        if distances[index] > best:
            best, point = float(distances[index]), cells[index]
        # Signed distance is 1-Lipschitz across both outline and islands.
        limits = distances + math.hypot(*half)
        # Distance to a straight segment is convex. Its maximum on a cell
        # cannot exceed the greatest of the four corner distances.
        corners = cells[:, None, :] + half * offsets
        for loop in contours:
            for edge in loop:
                if not edge.bulge:
                    limits = np.minimum(limits, edge.distance(corners).max(axis=1))
        upper = max(best, min(upper, float(limits.max())))
        cells = cells[limits > best]
        if not len(cells):
            break
    if not 0 < best <= upper + EPS:
        raise ValueError("unresolved interior disk")
    return point, best, max(best, upper)


def floor(face, bounds, steps):
    model = gmsh.model
    normal = model.getNormal(face[1], [0, 0])
    i = int(np.argmax(abs(normal)))
    if np.linalg.norm(np.delete(normal, i)) > 1e-9:
        return None
    center = np.array(model.occ.getCenterOfMass(*face))
    if not bounds[i] + EPS < center[i] < bounds[i + 3] - EPS:
        return None
    wires = model.occ.getCurveLoops(face[1])[1]
    if all(len(w) == 1 for w in wires):
        return None  # cylindrical seats and annular shoulders belong to bores
    axis = np.eye(3)[i] * np.sign(normal[i])
    u = np.eye(3)[(i + 1) % 3]
    basis = np.column_stack((u, np.cross(axis, u)))
    origin = axis * (center @ axis)
    high = normal[i] > 0
    depth = abs(bounds[i + 3 * int(high)] - center[i])
    profile = _profile(face, axis, basis, origin, depth)
    if not profile:
        return None
    contours, shape, area, walls = profile
    # Use the actual arc extrema, not just vertices, for a safe search box.
    points = [e.a for e in contours[0]]
    for edge in contours[0]:
        if edge.bulge:
            for d in np.array([[1, 0], [-1, 0], [0, 1], [0, -1]]):
                if edge.contains_direction(d):
                    points.append(edge.center + edge.radius * d)
    point, radius, upper = clearance(
        contours, np.min(points, axis=0), np.max(points, axis=0), center @ basis
    )
    tip = origin + basis @ point
    if model.isInside(*face, tip) != 1:
        raise ValueError("tip not on trimmed floor")
    # Sweep the complete reconstructed footprint, including holes. A clear
    # centerline alone cannot rule out a ledge over another part of the floor.
    (body,) = model.getEntities(3)
    where = {}
    _, capacity, blocked = occupancy(
        body, shape, void_bounds=bounds, localization=where
    )
    if not math.isclose(capacity, area * depth, rel_tol=1e-8, abs_tol=1e-8):
        raise ValueError("inconsistent floor projection")
    check = {
        "status": "fail" if blocked else "pass",
        "fixture_mm3": capacity,
        "violation_mm3": blocked,
    }
    region = {"id": "column", "shape": shape, "expect": "void"}
    if gauge_conflicts(
        {"spec": {"bounds": bounds, "regions": [region]}, "steps": steps, "values": {}},
        {"region:column": check},
    ):
        raise ValueError("inconsistent obstruction measurement")
    loop = contours[0]
    rectangle = (
        len(contours) == 1
        and len(loop) == 4
        and not walls
        and all(abs(e.unit @ loop[j - 1].unit) < 1e-8 for j, e in enumerate(loop))
    )
    side = "xyz"[i] + ("max" if high else "min")
    return (
        {
            "rectangular": rectangle,
            "floor_area_mm2": area,
            "islands": len(contours) - 1,
            "circular_spans": sum(bool(e.bulge) for c in contours for e in c),
            "radius_limit_mm": radius,
            "radius_upper_mm": upper,
            "obstruction_mm3": blocked,
            "floor_trims_mm": [
                [(origin + basis @ uv).tolist() for uv in (e.a, e.mid, e.b)]
                for loop in contours
                for e in loop
            ],
            **where,
            "tips": {side: tip.tolist()},
        },
        walls,
        contours,
    )
