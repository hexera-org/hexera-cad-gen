"""Rebuild projected stock regions from trims and check independent OCC fragments."""

import math
from itertools import pairwise

import numpy as np

from .. import arcs, sketch
from . import reach, stages


def _same(a, b):
    return (
        max(math.dist(a.a, b.a), math.dist(a.b, b.b), math.dist(a.mid, b.mid))
        < reach.EPS
    )


def _difference(contours, swept):
    # The rolling disk footprint is contained in the cavity. Split both
    # boundaries at contact endpoints and cancel coincident directed spans.
    source = [
        (e, (i, j)) for i, ring in enumerate(contours) for j, e in enumerate(ring)
    ]
    cut = [(e, None) for ring in swept for e in ring]
    pieces = []
    for edges, other in ((source, cut), (cut, source)):
        points = np.array([e.a for e, _ in other])
        for edge, ref in edges:
            params = {0.0, 1.0}
            for p in points[edge.distance(points) < reach.EPS]:
                params.add(reach._parameter(edge, p))
            for a, b in pairwise(sorted(params)):
                if not 0 <= a < b <= 1:
                    raise ValueError("ambiguous remnant contact")
                part = (
                    edge
                    if b - a == 1
                    else arcs.Edge(
                        reach._point(edge, a),
                        reach._point(edge, b),
                        math.tan(edge.sweep * (b - a) / 4),
                    )
                )
                pieces.append((part, ref))
    boundary = []
    refs = []
    for part, ref in pieces:
        matches = sum(
            (other is None) != (ref is None) and _same(part, e) for e, other in pieces
        )
        if matches > 1:
            raise ValueError("ambiguous shared boundary")
        if matches:
            continue
        if ref is None:
            boundary.append(arcs.Edge(part.b, part.a, -part.bulge))
        else:
            boundary.append(part)
            refs.append((part, ref))
    if not boundary:
        return []
    groups = stages._components(reach._loops(boundary))
    spans = [set() for _ in groups]
    for part, ref in refs:
        (owner,) = [
            i
            for i, group in enumerate(groups)
            if any(_same(part, e) for ring in group for e in ring)
        ]
        spans[owner].add(ref)
    return [(group, sorted(ids)) for group, ids in zip(groups, spans, strict=True)]


def _properties(group):
    # Signed triangle and circular segment moments relative to a nearby
    # origin. A segment's radial first moment is +/- chord^3 / 12.
    origin = group[0][0].a
    moments = []
    points = []
    for ring in group:
        for e in ring:
            a, b = e.a - origin, e.b - origin
            moments.append(sketch.cross(a, b) * (a + b) / 6)
            points.append(e.a)
            if e.bulge:
                moments.append(
                    (e.center - origin) * e.segment_area
                    + math.copysign(e.chord**3 / 12, e.sweep) * e.axis
                )
                for direction in np.array([[1, 0], [-1, 0], [0, 1], [0, -1]]):
                    if e.contains_direction(direction):
                        points.append(e.center + e.radius * direction)
    area = reach._area(group)
    if not area > 0:
        raise ValueError("invalid remnant area")
    center = (
        origin
        + np.array([math.fsum(axis) for axis in zip(*moments, strict=True)]) / area
    )
    return area, center, np.min(points, axis=0), np.max(points, axis=0)


def locate(contours, swept, fragments, frame, stage):
    groups = _difference(contours, swept)
    if (
        not isinstance(fragments, list)
        or len(groups) != len(fragments)
        or len(groups) > 32
    ):
        raise ValueError("incomplete remnant map")
    pending = []
    for record in fragments:
        if (
            not isinstance(record, list)
            or len(record) != 10
            or any(type(x) not in (int, float) or not math.isfinite(x) for x in record)
            or record[0] <= 0
        ):
            raise ValueError("invalid fragment evidence")
        pending.append(record)
    normal, basis, plane = frame
    depth = stage["thickness_mm"]
    origin = normal * (plane - stage["depth_mm"])
    result = []
    for group, refs in groups:
        area, center, low, high = _properties(group)
        volume = area * depth
        expected = [*center, depth / 2, *low, 0, *high, depth]
        (match,) = [
            i
            for i, record in enumerate(pending)
            if math.isclose(record[0], volume, rel_tol=1e-8, abs_tol=1e-7)
            and np.allclose(record[1:], expected, atol=1e-6, rtol=0)
        ]
        pending.pop(match)
        a = origin + basis @ low
        b = origin + basis @ high + normal * depth
        result.append(
            {
                "volume_mm3": volume,
                "centroid_mm": (
                    origin + basis @ center + normal * (depth / 2)
                ).tolist(),
                "bounds_mm": np.concatenate(
                    (np.minimum(a, b), np.maximum(a, b))
                ).tolist(),
                "source_spans": [list(ref) for ref in refs],
            }
        )
    stages._close(
        math.fsum(r["volume_mm3"] for r in result), stage["layer_residual_mm3"]
    )
    if bool(result) != bool(stage["layer_residual_mm3"]):
        raise ValueError("missing remnant")
    return sorted(result, key=lambda r: r["bounds_mm"])
