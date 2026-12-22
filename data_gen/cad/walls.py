"""Screen opposed analytic STEP faces for thin material, not empty clearances."""

from itertools import combinations, product
from math import dist, isfinite

import gmsh
import numpy as np

MIN_WEB_MM = 0.5
EPS = 1e-6
MAX_PAIRS = 8192


def _face(face, *, bends=False, ruled=False, cones=False, cubics=False):
    m = gmsh.model
    kind = m.getType(*face)
    # In the pinned kernel SURFACE_OF_LINEAR_EXTRUSION is reported as
    # Unknown. Use only generic trimmed-face queries, not analytic properties.
    if cubics and kind in ("Unknown", "Surface of Revolution", "BSpline surface"):
        return ("BSpline surface", None, None, np.array(m.getBoundingBox(*face)))
    if ruled and kind == "BSpline surface":
        return (kind, None, None, np.array(m.getBoundingBox(*face)))
    if (
        kind not in ("Plane", "Cylinder")
        and not (bends and kind == "Torus")
        and not (cones and kind == "Cone")
    ):
        return None
    props = m.getEntityProperties(*face)[1]
    axis = props[:3] if kind == "Plane" else props[3:6]
    if not np.isfinite(props).all() or abs(np.linalg.norm(axis) - 1) > EPS:
        raise ValueError("invalid analytic support")
    return (
        kind,
        axis,
        np.array(m.occ.getCenterOfMass(*face)),
        np.array(m.getBoundingBox(*face)),
    )


def _outline(face):
    m = gmsh.model
    points = []
    for edge in m.getBoundary([face], oriented=False):
        lo, hi = m.getParametrizationBounds(*edge)
        count = 2 if m.getType(*edge) == "Line" else 17
        points.extend(
            m.getValue(*edge, np.linspace(lo[0], hi[0], count)).reshape(-1, 3)
        )
        if len(points) > 8192:
            raise ValueError("trim complexity limit")
    return np.asarray(points)


def _points(a, b, first, second, p, q):
    # Distance extrema on parallel surfaces often land on an end rim. Move
    # both feet along their shared tangents into the trimmed overlap.
    ka, na, ca, _ = first
    kb, nb, cb, _ = second
    if "BSpline surface" in (ka, kb) or "Cone" in (ka, kb):
        yield p, q
        m = gmsh.model
        for face, other, kind in ((a, b, ka), (b, a, kb)):
            if kind not in ("BSpline surface", "Cone"):
                continue
            lo, hi = m.getParametrizationBounds(*face)
            for uv in product((0.5, 0.25, 0.75), repeat=2):
                point = m.getValue(*face, lo + (hi - lo) * uv)
                target, _ = m.getClosestPoint(*other, point)
                yield (point, target) if face == a else (target, point)
        return
    if "Torus" in (ka, kb):
        yield p, q
        # Concentric elbows have a continuum of equal minima. The kernel
        # may choose a rim, where an extended segment can miss the material.
        if ka == kb:
            m = gmsh.model
            lo, hi = m.getParametrizationBounds(*a)
            for uv in product((0.5, 0.25, 0.75), repeat=2):
                point = m.getValue(*a, lo + (hi - lo) * uv)
                other, _ = m.getClosestPoint(*b, point)
                yield point, other
        return
    if ka == kb == "Plane":
        if np.linalg.norm(np.cross(na, nb)) > EPS:
            return
        mid = (ca + cb) / 2
        for center in (mid, ca, cb):
            yield center + na * ((p - center) @ na), center + nb * ((q - center) @ nb)
        u = np.cross(na, np.eye(3)[np.argmin(abs(na))])
        u /= np.linalg.norm(u)
        basis = np.stack((u, np.cross(na, u)))
        ranges = []
        for f, centroid in ((a, ca), (b, cb)):
            outline = _outline(f)
            if not len(outline):
                return
            # A ring's area centroid can fall in a hole. Step in from the
            # trimmed boundary as well as sampling the common projected box.
            for vertex in outline[:: max(1, len(outline) // 16)]:
                for fraction in (0.125, 0.01, 0.001):
                    center = vertex + (centroid - vertex) * fraction
                    yield (
                        center + na * ((p - center) @ na),
                        center + nb * ((q - center) @ nb),
                    )
            coords = outline @ basis.T
            ranges.append((coords.min(axis=0), coords.max(axis=0)))
        low = np.maximum(ranges[0][0], ranges[1][0])
        high = np.minimum(ranges[0][1], ranges[1][1])
        if np.all(high - low > EPS):
            for fractions in product((0.5, 0.25, 0.75), repeat=2):
                center = (low + (high - low) * fractions) @ basis
                yield (
                    center + na * ((p - center) @ na),
                    center + nb * ((q - center) @ nb),
                )
        return
    axis = na if ka == "Cylinder" else nb
    if ka == kb and np.linalg.norm(np.cross(na, nb)) > EPS:
        yield p, q
        return
    if ka != kb and abs(na @ nb) > EPS:
        return
    # Use actual cylinder parameter limits, not its world-aligned OCC box.
    limits = []
    for f, (kind, _, center, _) in ((a, first), (b, second)):
        if kind == "Cylinder":
            lo, hi = gmsh.model.getParametrizationBounds(*f)
            ends = (
                gmsh.model.getValue(*f, [lo[0], lo[1], lo[0], hi[1]]).reshape(2, 3)
                @ axis
            )
            limits.append(sorted(ends))
        else:
            projected = _outline(f) @ axis
            limits.append((projected.min(), projected.max()))
    low, high = max(t[0] for t in limits), min(t[1] for t in limits)
    for target in (
        (low + high) / 2,
        ca @ axis,
        cb @ axis,
        (low * 3 + high) / 4,
        (low + high * 3) / 4,
    ):
        shift = (target - p @ axis) * axis
        yield p + shift, q + shift
    yield p, q


def _normal(face, point):
    m = gmsh.model
    projected, uv = m.getClosestPoint(*face, point)
    if dist(projected, point) > EPS or not m.isInside(*face, point):
        return None
    normal = m.getNormal(face[1], uv)
    if not np.isfinite(normal).all() or abs(np.linalg.norm(normal) - 1) > EPS:
        raise ValueError("invalid surface normal")
    return normal


def _solid_segment(body, p, q, length):
    # Require opposing material transitions and one continuous trimmed common
    # edge of the expected length. Point classification alone can miss slots.
    m = gmsh.model
    delta = q - p
    if not all(m.isInside(*body, p + f * delta) for f in (0.1, 0.5, 0.9)) or any(
        m.isInside(*body, p + f * delta) for f in (-0.05, 1.05)
    ):
        return False
    occ = m.occ
    line = occ.addLine(
        occ.addPoint(*(p - 0.05 * delta)), occ.addPoint(*(q + 0.05 * delta))
    )
    parts, _ = occ.intersect([(1, line)], occ.copy([body]))
    try:
        return (
            len(parts) == 1
            and parts[0][0] == 1
            and abs(occ.getMass(*parts[0]) - length) < EPS
            and dist(occ.getCenterOfMass(*parts[0]), (p + q) / 2) < EPS
        )
    finally:
        if parts:
            occ.remove(parts, recursive=True)


def screen(minimum=MIN_WEB_MM, *, bends=False, ruled=False, cones=False, cubics=False):
    m = gmsh.model
    (body,) = m.getEntities(3)
    faces = m.getEntities(2)
    info = {
        f: props
        for f in faces
        if (props := _face(f, bends=bends, ruled=ruled, cones=cones, cubics=cubics))
        is not None
    }
    spline_count = sum(row[0] == "BSpline surface" for row in info.values())
    report = {
        "status": "pass",
        "minimum_mm": minimum,
        "analytic_faces": len(info) - spline_count,
        **({"spline_faces": spline_count} if ruled or cubics else {}),
        "other_faces": len(faces) - len(info),
        "distance_queries": 0,
        "candidate_intervals": 0,
    }
    if len(info) > 512:
        return {**report, "status": "unverified", "limit_exceeded": True}
    for a, b in combinations(info, 2):
        first, second = info[a], info[b]
        ka, na, _, box_a = first
        kb, nb, _, box_b = second
        if ka == kb == "Plane" and abs(na @ nb) < 1 - 1e-10:
            continue
        # A rotated toroidal support can extend past its reported CAD box.
        if "Torus" not in (ka, kb) and np.any(
            np.maximum(box_a[:3] - box_b[3:], box_b[:3] - box_a[3:]) >= minimum
        ):
            continue
        report["distance_queries"] += 1
        if report["distance_queries"] > MAX_PAIRS:
            return {**report, "status": "unverified", "limit_exceeded": True}
        d, *ends = m.occ.getDistance(*a, *b)
        if not all(map(isfinite, (d, *ends))) or d < 0:
            return {**report, "status": "unverified", "invalid_distance": True}
        if not EPS < d < minimum - EPS:
            continue
        for p, q in _points(
            a, b, first, second, np.array(ends[:3]), np.array(ends[3:])
        ):
            length = dist(p, q)
            if not EPS < length < minimum - EPS or abs(length - d) > EPS:
                continue
            direction = (q - p) / length
            n1, n2 = _normal(a, p), _normal(b, q)
            if (
                n1 is None
                or n2 is None
                or n1 @ direction > -0.999999
                or n2 @ direction < 0.999999
            ):
                continue
            report["candidate_intervals"] += 1
            if _solid_segment(body, p, q, length):
                return {
                    **report,
                    "status": "fail",
                    "measured_mm": length,
                    "from_mm": p.tolist(),
                    "to_mm": q.tolist(),
                    "cylindrical_faces": int(ka == "Cylinder") + int(kb == "Cylinder"),
                    **(
                        {"conical_faces": int(ka == "Cone") + int(kb == "Cone")}
                        if cones
                        else {}
                    ),
                    **(
                        {
                            "spline_pair_faces": int(ka == "BSpline surface")
                            + int(kb == "BSpline surface")
                        }
                        if ruled or cubics
                        else {}
                    ),
                    **(
                        {"toroidal_faces": int(ka == "Torus") + int(kb == "Torus")}
                        if bends
                        else {}
                    ),
                }
    return report
