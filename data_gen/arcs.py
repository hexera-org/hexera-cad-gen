"""Exact minor circular arcs. Bulge at A = tan(signed sweep A->B / 4)."""

import math
from dataclasses import dataclass

import gmsh
import numpy as np

from . import sketch


class ArcError(ValueError):
    """Only fixed geometry diagnostic codes may be returned to the agent."""


def bulges(shape, contours):
    pos = sketch.header(shape)
    for loop in contours:
        end = pos + 1 + 3 * len(loop)
        yield shape[pos + 3 : end : 3]
        pos = end


@dataclass
class Edge:
    a: np.ndarray
    b: np.ndarray
    bulge: float

    def __post_init__(self):
        self.d = self.b - self.a
        self.chord = math.hypot(*self.d)
        if self.chord < sketch.MINIMUM:
            raise ArcError("short_arcprofile_chord")
        if abs(self.bulge) > 1:
            raise ArcError("arc_sweep_exceeds_180_degrees")
        self.unit = self.d / self.chord
        self.left = np.array([-self.unit[1], self.unit[0]])
        self.mid = (self.a + self.b) / 2
        self.sweep = 4 * math.atan(self.bulge)
        self.length = self.chord
        self.segment_area = 0.0
        if self.bulge:
            h = self.chord * abs(self.bulge) / 2
            if h < sketch.MINIMUM:
                raise ArcError("arc_sagitta_below_0_001_mm")
            self.radius = self.chord * (1 + self.bulge**2) / (4 * abs(self.bulge))
            if self.radius > 10000:
                raise ArcError("arc_radius_exceeds_10000_mm")
            self.axis = -math.copysign(1, self.bulge) * self.left
            self.offset = self.radius - h
            self.center = self.mid - self.offset * self.axis
            self.mid = self.mid + h * self.axis
            self.length = self.radius * abs(self.sweep)
            self.segment_area = self.radius**2 * (self.sweep - math.sin(self.sweep)) / 2

    def tangent(self, end):
        half = self.sweep / 2
        return (
            math.cos(half) * self.unit + (1 if end else -1) * math.sin(half) * self.left
        )

    def contains_direction(self, v):
        # Compare the radial direction against both limiting rays. The
        # projected foot can lie on the extension rather than the trimmed arc.
        outward = v[..., 0] * self.axis[0] + v[..., 1] * self.axis[1]
        along = v[..., 0] * self.unit[0] + v[..., 1] * self.unit[1]
        return outward * self.chord / 2 >= abs(along) * self.offset

    def distance(self, p):
        if not self.bulge:
            return sketch.distance(p, self.a, self.b)
        v = p - self.center
        radial = abs(np.hypot(v[..., 0], v[..., 1]) - self.radius)
        da, db = p - self.a, p - self.b
        ends = np.minimum(
            np.hypot(da[..., 0], da[..., 1]), np.hypot(db[..., 0], db[..., 1])
        )
        return np.where(self.contains_direction(v), radial, ends)

    def samples(self):
        if not self.bulge:
            yield self.mid, self.left
            return
        for angle in (-self.sweep / 4, 0, self.sweep / 4):
            radial = math.cos(angle) * self.axis + math.sin(angle) * np.array(
                [-self.axis[1], self.axis[0]]
            )
            yield (
                self.center + self.radius * radial,
                -math.copysign(1, self.bulge) * radial,
            )


def edges(shape):
    contours = sketch.loops(shape)
    return [
        [
            Edge(a, b, value)
            for (a, b), value in zip(sketch.segments(loop), values, strict=True)
        ]
        for loop, values in zip(contours, bulges(shape, contours), strict=True)
    ]


def area(loop):
    origin = loop[0].a
    return math.fsum(
        sketch.cross(e.a - origin, e.b - origin) / 2 + e.segment_area for e in loop
    )


def _critical(first, second):
    """Interior intersections and distance extrema of the two supports.

    At a nonzero interior minimum, the separation is normal to both curves.
    Endpoints (including parallel/concentric overlap) are checked separately.
    """
    if not first.bulge and not second.bulge:
        determinant = sketch.cross(first.unit, second.unit)
        if determinant:
            point = first.a + first.unit * (
                sketch.cross(second.a - first.a, second.unit) / determinant
            )
            yield point, point
        return
    if not first.bulge:
        height = (second.center - first.a) @ first.left
        foot = second.center - height * first.left
        if abs(height) <= second.radius:
            delta = math.sqrt((second.radius - height) * (second.radius + height))
            for sign in (-1, 1):
                p = foot + sign * delta * first.unit
                yield p, p
        for sign in (-1, 1):
            yield foot, second.center + sign * second.radius * first.left
        return
    delta = second.center - first.center
    d = math.hypot(*delta)
    if d < 1e-10:
        return
    unit = delta / d
    a, b = first.radius, second.radius
    for i in (-1, 1):
        for j in (-1, 1):
            yield first.center + i * a * unit, second.center + j * b * unit
    if abs(a - b) <= d <= a + b:
        along = ((a - b) * (a + b) + d * d) / (2 * d)
        h = math.sqrt(max(0, (a - along) * (a + along)))
        for sign in (-1, 1):
            p = first.center + along * unit + sign * h * np.array([-unit[1], unit[0]])
            yield p, p


def _check_join(first, second):
    # Reflect the shared vertex to find a possible second intersection.
    # Solving a quadratic near a tangent join gives unstable double roots.
    join = first.b
    cosine = first.tangent(True) @ second.tangent(False)
    if cosine < -1 + 1e-7 or (
        not first.bulge and not second.bulge and cosine > 1 - 1e-10
    ):
        raise ArcError("degenerate_arcprofile_turn")
    if min(first.distance(second.b), second.distance(first.a)) < sketch.MINIMUM:
        raise ArcError("overlapping_adjacent_edges")
    if first.bulge and second.bulge:
        centers = second.center - first.center
        if math.hypot(*centers) < 1e-10:
            return
        axis = np.array([-centers[1], centers[0]]) / math.hypot(*centers)
        center = first.center
    elif first.bulge:
        axis, center = second.unit, first.center
    elif second.bulge:
        axis, center = first.unit, second.center
    else:
        return
    other = join + 2 * axis * ((center - join) @ axis)
    if (
        math.dist(other, join) > 1e-7
        and max(first.distance(other), second.distance(other)) < 1e-8
    ):
        raise ArcError("adjacent_curves_intersect_twice")


def _check_pair(first, second):
    limit = sketch.MINIMUM
    if (
        min(
            first.distance(second.a),
            first.distance(second.b),
            second.distance(first.a),
            second.distance(first.b),
        )
        < limit
    ):
        raise ArcError("touching_sketch_edges")
    if first.bulge and not second.bulge:
        first, second = second, first
    for p, q in _critical(first, second):
        if (
            math.dist(p, q) < limit
            and first.distance(p) < 1e-7
            and second.distance(q) < 1e-7
        ):
            raise ArcError("crossing_or_touching_sketch_edges")


def validate(shape):
    contours = edges(shape)
    if shape[4] < sketch.MINIMUM or not any(e.bulge for loop in contours for e in loop):
        raise ArcError("expected_positive_depth_and_arc")
    for i, loop in enumerate(contours):
        if (1 if not i else -1) * area(loop) < sketch.MINIMUM**2:
            raise ArcError("expected_ccw_outline_and_cw_holes")
        for j, e in enumerate(loop):
            _check_join(loop[j - 1], e)
            for k in range(j - 1):
                if k or j != len(loop) - 1:
                    _check_pair(loop[k], e)
            for prior in contours[:i]:
                for other in prior:
                    _check_pair(other, e)
        if i and (
            not inside(loop[0].a, contours[0])
            or any(
                inside(loop[0].a, hole) or inside(hole[0].a, loop)
                for hole in contours[1:i]
            )
        ):
            raise ArcError("external_or_nested_hole")


def inside(p, loop):
    """Chord parity XOR each circular segment, not a tessellated approximation."""
    x, y = p[..., 0], p[..., 1]
    odd = np.zeros_like(x, dtype=bool)
    for e in loop:
        dx, dy = e.d
        side = dx * (y - e.a[1]) - dy * (x - e.a[0])
        # Use the same half-open convention for BOTH sides of a virtual
        # chord: infinitesimally right, then up. A chord isn't a boundary.
        left = (side > 0) | ((side == 0) & (dy < 0 or (dy == 0 and dx > 0)))
        if dy:
            odd ^= ((e.a[1] > y) != (e.b[1] > y)) & (left == (dy > 0))
        if e.bulge:
            disk = np.hypot(x - e.center[0], y - e.center[1]) < e.radius
            odd ^= disk & (left == (e.bulge < 0))
    return odd


def signed_distance(uv, contours):
    """Positive within the even-odd fill; measure to finite trims, not supports."""
    occupied = np.zeros(uv.shape[:-1], dtype=bool)
    gap = np.full(uv.shape[:-1], np.inf, dtype=float)
    for loop in contours:
        occupied ^= inside(uv, loop)
        for edge in loop:
            gap = np.minimum(gap, edge.distance(uv))
    return np.where(occupied, gap, -gap)


def margin(local, shape):
    z = local[..., 2]
    return np.minimum(
        signed_distance(local[..., :2], edges(shape)), np.minimum(z, shape[4] - z)
    )


def interfaces(shape):
    origin = np.array(shape[1:4])
    frame = sketch.frame(shape)
    axis = frame[:, 2]
    for loop in edges(shape):
        for e in loop:
            for uv, n in e.samples():
                base = origin + frame[:, :2] @ uv
                inward = frame[:, :2] @ n
                yield base + axis * shape[4] / 2, inward
            near = origin + frame[:, :2] @ (e.mid + e.left * sketch.MINIMUM / 4)
            yield near, axis
            yield near + axis * shape[4], axis


def extrude(shape):
    return extrude_contours(
        edges(shape), np.array(shape[1:4]), sketch.frame(shape), shape[4]
    )


def extrude_contours(contours, origin, basis, depth):
    """Extrude oriented line/arc loops, checking trim, face and solid measures."""
    occ = gmsh.model.occ

    def point(uv):
        return occ.addPoint(*(origin + basis[:, :2] @ uv))

    wires = []
    for i, loop in enumerate(contours):
        vertices = [point(e.a) for e in loop]
        curves = []
        for j, e in enumerate(loop):
            a, b = vertices[j], vertices[(j + 1) % len(loop)]
            if i:
                a, b = b, a
            if e.bulge:
                middle = point(e.mid)
                tag = occ.addCircleArc(a, middle, b, center=False)
                occ.remove([(0, middle)])
            else:
                tag = occ.addLine(a, b)
            if not math.isclose(
                occ.getMass(1, tag), e.length, rel_tol=1e-8, abs_tol=1e-9
            ):
                raise ValueError("wrong sketch edge length")
            curves.append(tag)
        wires.append(occ.addCurveLoop(curves[::-1] if i else curves))
    face = occ.addPlaneSurface(wires)
    section = math.fsum(map(area, contours))
    if not math.isclose(occ.getMass(2, face), section, rel_tol=1e-8):
        raise ValueError("curved sketch area mismatch")
    swept = occ.extrude([(2, face)], *(basis[:, 2] * depth))
    (body,) = [part for part in swept if part[0] == 3]
    if not math.isclose(occ.getMass(*body), section * depth, rel_tol=1e-8):
        raise ValueError("curved sketch volume mismatch")
    return [body]
