"""Open circular sweeps: straight runs joined by tangent, circular 3D bends."""

import math
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations

import numpy as np

MINIMUM = 0.001
MAX_BENDS = 6


class SweepError(ValueError):
    """Fixed diagnostic suitable for returning to the author."""


@dataclass(frozen=True)
class Run:
    start: np.ndarray
    end: np.ndarray
    tangent: np.ndarray

    @property
    def length(self):
        return math.dist(self.start, self.end)


@dataclass(frozen=True)
class Bend:
    center: np.ndarray
    radial: np.ndarray
    tangent: np.ndarray
    normal: np.ndarray
    radius: float
    angle: float

    @property
    def length(self):
        return self.radius * self.angle

    def direction(self, angle):
        return math.cos(angle) * self.radial + math.sin(angle) * self.tangent


def route(shape):
    if (
        not isinstance(shape, list)
        or not shape
        or shape[0] != "sweep"
        or any(
            type(x) not in (int, float) or not -10000 <= x <= 10000 for x in shape[1:]
        )
    ):
        raise SweepError("invalid_sweep_coordinates")
    return _route(tuple(float(x) if i else x for i, x in enumerate(shape)))


@lru_cache(maxsize=256)
def _route(shape):
    if not 13 <= len(shape) <= 9 + 4 * MAX_BENDS or (len(shape) - 9) % 4:
        raise SweepError("expected_1_to_6_sweep_bends")
    outer, inner = shape[4:6]
    if outer - inner < MINIMUM or (inner != 0 and inner < MINIMUM):
        raise SweepError("invalid_sweep_section")
    points = np.array(
        [shape[1:4], *(shape[i : i + 3] for i in range(6, len(shape), 4))], float
    )
    legs = np.diff(points, axis=0)
    lengths = np.linalg.norm(legs, axis=1)
    if np.any(lengths < MINIMUM):
        raise SweepError("short_sweep_leg")
    directions = legs / lengths[:, None]
    bends = []
    trims = [0.0]
    for i, radius in enumerate(shape[9::4]):
        if radius - outer < MINIMUM:
            raise SweepError("sweep_bend_too_tight")
        a, b = directions[i : i + 2]
        normal = np.cross(a, b)
        sine = math.hypot(*normal)
        if sine < 1e-6:
            raise SweepError("degenerate_sweep_turn")
        normal /= sine
        angle = math.atan2(sine, a @ b)
        trim = radius * math.tan(angle / 2)
        if angle * (radius - outer) < MINIMUM:
            raise SweepError("short_sweep_inner_arc")
        radial = np.cross(a, normal)
        center = points[i + 1] - trim * a - radius * radial
        bends.append(Bend(center, radial, a, normal, radius, angle))
        trims.append(trim)
    trims.append(0.0)
    pieces = []
    for i, direction in enumerate(directions):
        if lengths[i] - trims[i] - trims[i + 1] < MINIMUM:
            raise SweepError("sweep_bends_consume_run")
        start = points[i] + direction * trims[i]
        end = points[i + 1] - direction * trims[i + 1]
        pieces.append(Run(start, end, direction))
        if i < len(bends):
            pieces.append(bends[i])
    return tuple(pieces)


def _bounds(pieces, outer):
    # Each disk's support along unit d is d.center + r*sqrt(1-(d.tangent)^2).
    # Along a bend this increases monotonically with d.radial since R>r.
    # The end disks are covered by runs, so only interior maxima remain.
    limits = []
    for sign in (-1, 1):
        for i in range(3):
            candidates = []
            for part in pieces:
                if isinstance(part, Run):
                    extent = outer * math.hypot(*np.delete(part.tangent, i))
                    candidates.extend(
                        sign * p[i] + extent for p in (part.start, part.end)
                    )
                else:
                    x, y = sign * part.radial[i], sign * part.tangent[i]
                    if 0 <= math.atan2(y, x) <= part.angle:
                        candidates.append(
                            sign * part.center[i]
                            + part.radius * math.hypot(x, y)
                            + outer
                        )
            limits.append(float(sign * max(candidates)))
    return limits


def properties(shape):
    pieces = route(shape)
    outer, inner = shape[4:6]
    length = math.fsum(p.length for p in pieces)
    area = math.pi * (outer - inner) * (outer + inner)
    return {
        "length_mm": length,
        "section_mm2": area,
        "volume_mm3": length * area,
        "area_mm2": 2 * area + math.tau * (outer + inner) * length,
        "bounds": _bounds(pieces, outer),
        "runs_mm": [p.length for p in pieces if isinstance(p, Run)],
        "bends": [
            {
                "radius_mm": p.radius,
                "angle_deg": math.degrees(p.angle),
                "center_mm": p.center.tolist(),
                "normal": p.normal.tolist(),
            }
            for p in pieces
            if isinstance(p, Bend)
        ],
    }


def margin(points, shape):
    """Classify against trimmed cylinders and toroidal sectors without CAD calls."""
    outer, inner = shape[4:6]
    result = np.full(points.shape[:-1], -np.inf)
    previous = None
    for part in route(shape):
        if isinstance(part, Run):
            v = points - part.start
            t = v @ part.tangent
            radial = np.linalg.norm(v - t[..., None] * part.tangent, axis=-1)
            start, end = t, part.length - t
        else:
            v = points - part.center
            x, y = v @ part.radial, v @ part.tangent
            radial = np.hypot(np.hypot(x, y) - part.radius, v @ part.normal)
            start, end = y, x * math.sin(part.angle) - y * math.cos(part.angle)
        section = outer - radial
        if inner:
            section = np.minimum(section, radial - inner)
        result = np.maximum(result, np.minimum(section, np.minimum(start, end)))
        # An internal disk is not a boundary. The two neighboring trim
        # halfspaces are complementary: if both radial predicates and both
        # far caps hold, the point is inside their union even at the join.
        if previous is not None:
            result = np.maximum(result, np.minimum(previous, np.minimum(section, end)))
        previous = np.minimum(section, start)
    return result


def interfaces(shape):
    outer, inner = shape[4:6]
    pieces = route(shape)
    for i, part in enumerate(pieces):
        if isinstance(part, Run):
            u = np.cross(part.tangent, np.eye(3)[np.argmin(abs(part.tangent))])
            u /= np.linalg.norm(u)
            v = np.cross(part.tangent, u)
            if i in (0, len(pieces) - 1):
                cap = part.start if not i else part.end
                for d in (u, -u, v, -v):
                    yield cap + d * (inner + outer) / 2, part.tangent
            stations = [((part.start + part.end) / 2, u, v)]
        else:
            stations = []
            for f in (0.2, 0.5, 0.8):
                u = part.direction(f * part.angle)
                stations.append((part.center + part.radius * u, u, part.normal))
        for center, u, v in stations:
            for d in (u, -u, v, -v):
                yield center + outer * d, d
                if inner:
                    yield center + inner * d, d


def _piece(part, radius):
    import gmsh

    occ = gmsh.model.occ
    if isinstance(part, Run):
        return (3, occ.addCylinder(*part.start, *(part.end - part.start), radius))
    # Keep an analytic torus (not a generic surface of revolution). Align
    # its local X with the incoming radius using the actual start cap center.
    body = (
        3,
        occ.addTorus(
            *part.center, part.radius, radius, angle=part.angle, zAxis=part.normal
        ),
    )
    caps = occ.getSurfaceLoops(body[1])[1][0]
    # Both planar caps have disk area. The sign of the cross product orders
    # their centers because each bend is strictly shorter than a half-turn.
    directions = []
    for face in caps:
        arm = np.subtract(occ.getCenterOfMass(2, int(face)), part.center)
        if math.isclose(
            occ.getMass(2, int(face)), math.pi * radius**2, rel_tol=1e-8
        ) and math.isclose(math.hypot(*arm), part.radius, abs_tol=1e-7):
            directions.append(arm / part.radius)
    if len(directions) != 2:
        raise SweepError("ambiguous_sweep_caps")
    a, b = directions
    start = a if np.cross(a, b) @ part.normal > 0 else b
    rotation = math.atan2(start @ (-part.tangent), start @ part.radial)
    occ.rotate([body], *part.center, *part.normal, rotation)
    return body


def _solid(pieces, radius, *, check):
    import gmsh

    occ = gmsh.model.occ
    solids = [_piece(p, radius) for p in pieces]
    if check:
        # All neighboring joins are tangent and meet only at the end disk.
        # Screen the full outer envelope before hollowing, not just its skin.
        for i, j in combinations(range(len(solids)), 2):
            if j == i + 1:
                continue
            distance = occ.getDistance(*solids[i], *solids[j])[0]
            if not math.isfinite(distance) or distance < 0:
                raise SweepError("sweep_clearance_unknown")
            if distance <= 1e-6:
                raise SweepError("sweep_self_contact")
            if distance < MINIMUM - 1e-7:
                raise SweepError("sweep_insufficient_clearance")
    joined, _ = occ.fuse(solids[:1], solids[1:])
    if len(joined) != 1 or joined[0][0] != 3:
        raise SweepError("invalid_sweep_join")
    expected = math.pi * radius**2 * math.fsum(p.length for p in pieces)
    if not math.isclose(occ.getMass(*joined[0]), expected, rel_tol=1e-8):
        raise SweepError("sweep_volume_mismatch")
    return joined


def build(shape):
    import gmsh

    pieces = route(shape)
    outer, inner = shape[4:6]
    bodies = _solid(pieces, outer, check=True)
    occ = gmsh.model.occ
    if inner:
        bore = _solid(pieces, inner, check=False)
        bodies, _ = occ.cut(bodies, bore)
    if len(bodies) != 1 or bodies[0][0] != 3:
        raise SweepError("invalid_sweep_section")
    metrics = properties(shape)
    faces = occ.getSurfaceLoops(bodies[0][1])[1]
    area = math.fsum(occ.getMass(2, int(f)) for shell in faces for f in shell)
    if (
        len(faces) != 1
        or not math.isclose(area, metrics["area_mm2"], rel_tol=1e-7)
        or not math.isclose(
            occ.getMass(*bodies[0]), metrics["volume_mm3"], rel_tol=1e-7
        )
    ):
        raise SweepError("sweep_geometry_mismatch")
    return bodies
