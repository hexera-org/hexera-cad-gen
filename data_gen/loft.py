"""Parallel polygon stations, with explicit vertex correspondence and ruled sides."""

import math
from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise

import numpy as np

KINDS = ("loft", "skin", "nurbs")


class LoftError(ValueError):
    """Fixed diagnostics suitable for public feedback."""


@dataclass(frozen=True)
class Loft:
    origin: np.ndarray
    frame: np.ndarray
    heights: np.ndarray
    sections: np.ndarray
    world: np.ndarray


def _cross(u, v):
    return u[..., 0] * v[..., 1] - u[..., 1] * v[..., 0]


def _check_span(a, b):
    # For each directed edge, every other vertex must stay strictly to
    # its left throughout the interval. Each signed double area is quadratic.
    for i in range(len(a)):
        p, q = np.roll(a, -i, axis=0), np.roll(b, -i, axis=0)
        u, v = p[1] - p[0], q[1] - q[0]
        r, s = p[2:] - p[0], q[2:] - q[0]
        constant = _cross(u, r)
        linear = _cross(v - u, r) + _cross(u, s - r)
        quadratic = _cross(v - u, s - r)
        t = np.zeros_like(linear)
        interior = (linear < 0) & (linear + 2 * quadratic > 0)
        t[interior] = -linear[interior] / (2 * quadratic[interior])
        limit = 0.001 * max(math.hypot(*u), math.hypot(*v))
        if (
            limit < 1e-6
            or np.any(np.minimum(constant, _cross(v, s)) < limit)
            or np.any(constant + t * (linear + t * quadratic) < limit)
        ):
            raise LoftError("loft_nonconvex_or_collapsed_span")


def parse(shape):
    if isinstance(shape, list) and shape and shape[0] == "nurbs":
        from . import nurbs

        return nurbs.parse(shape)
    if isinstance(shape, list) and shape and shape[0] == "skin":
        from . import skin

        return skin.parse(shape)
    if (
        not isinstance(shape, list)
        or not 25 <= len(shape) <= 86
        or shape[0] != "loft"
        or type(shape[10]) is not int
        or not 3 <= shape[10] <= 12
        or any(
            type(x) not in (int, float) or not -10000 <= x <= 10000 for x in shape[1:]
        )
    ):
        raise LoftError("invalid_loft_header")
    return _parse(tuple(shape))


@lru_cache(maxsize=128)
def _parse(shape):
    n = shape[10]
    count, extra = divmod(len(shape) - 11, 1 + 2 * n)
    if extra or not 2 <= count <= 5:
        raise LoftError("expected_2_to_5_loft_sections")
    origin, z, hint = np.array(shape[1:10], float).reshape(3, 3)
    if min(math.hypot(*z), math.hypot(*hint)) < 1e-8:
        raise LoftError("invalid_loft_frame")
    z /= math.hypot(*z)
    y = np.cross(z, hint / math.hypot(*hint))
    if math.hypot(*y) < 1e-6:
        raise LoftError("invalid_loft_frame")
    y /= math.hypot(*y)
    frame = np.stack((np.cross(y, z), y, z))
    raw = np.asarray(shape[11:], float).reshape(count, 1 + 2 * n)
    heights = raw[:, 0]
    if np.any(np.diff(heights) < 0.001):
        raise LoftError("loft_heights_must_increase")
    sections = raw[:, 1:].reshape(count, n, 2)
    for a, b in pairwise(sections):
        _check_span(a, b)
    world = origin + sections @ frame[:2] + heights[:, None, None] * z
    return Loft(origin, frame, heights, sections, world)


def _area_moment(p):
    # Work relative to the first vertex to avoid cancellation far off axis.
    q = p - p[0]
    weight = _cross(q[:-1], q[1:]) / 2
    area = float(weight.sum())
    return area, area * p[0] + weight @ (q[:-1] + q[1:]) / 3


def panels(world):
    for a, b in pairwise(world):
        for i in range(len(a)):
            yield a[i - 1], a[i], b[i - 1], b[i]


def _panel_area(panel):
    a, b, c, d = panel
    # Bilinear patch, hence an affine vector area element.
    e, f, g = b - a, c - a, d - c - b + a
    base = np.cross(e, f)
    du, dv = np.cross(e, g), np.cross(g, f)

    def integrate(order):
        t, w = _quadrature(order)
        jacobian = base + t[:, None, None] * du + t[None, :, None] * dv
        return float(w @ np.linalg.norm(jacobian, axis=-1) @ w)

    coarse, fine = integrate(8), integrate(16)
    if not math.isclose(coarse, fine, rel_tol=1e-9, abs_tol=1e-10):
        finer = integrate(32)
        if not math.isclose(fine, finer, rel_tol=1e-9, abs_tol=1e-10):
            raise LoftError("loft_area_not_converged")
        return finer
    return fine


@lru_cache(maxsize=10)
def _quadrature(order):
    nodes, weights = np.polynomial.legendre.leggauss(order)
    return (nodes + 1) / 2, weights / 2


def properties(shape):
    if shape[0] == "nurbs":
        from . import nurbs

        return nurbs.properties(shape)
    if shape[0] == "skin":
        from . import skin

        return skin.properties(shape)
    loft = parse(shape)
    volumes = []
    moment = np.zeros(3)
    areas = [_area_moment(p)[0] for p in loft.sections]
    for i, (a, b) in enumerate(pairwise(loft.sections)):
        low, high = loft.heights[i : i + 2]
        # Simpson is exact for quadratic area and cubic first moments.
        volume = 0.0
        for t, w in ((0, 1), (0.5, 4), (1, 1)):
            area, uv = _area_moment(a + t * (b - a))
            factor = w * (high - low) / 6
            volume += factor * area
            moment += factor * np.array([*uv, area * (low + t * (high - low))])
        volumes.append(float(volume))
    total = math.fsum(volumes)
    skin = [_panel_area(panel) for panel in panels(loft.world)]
    points = loft.world.reshape(-1, 3)
    return {
        "section_areas_mm2": areas,
        "span_volumes_mm3": volumes,
        "volume_mm3": total,
        "area_mm2": math.fsum([areas[0], areas[-1], *skin]),
        "panel_areas_mm2": skin,
        "center_mm": (loft.origin + (moment / total) @ loft.frame).tolist(),
        "bounds": np.r_[points.min(axis=0), points.max(axis=0)].tolist(),
    }


def margin(points, shape):
    if shape[0] == "nurbs":
        from . import nurbs

        return nurbs.margin(points, shape)
    if shape[0] == "skin":
        from . import skin

        return skin.margin(points, shape)
    loft = parse(shape)
    local = (points - loft.origin) @ loft.frame.T
    h = local[..., 2]
    z = loft.heights
    value = np.minimum(h - z[0], z[-1] - h)
    # Use the actual interpolated section, including at internal stations.
    j = np.clip(np.searchsorted(z, h) - 1, 0, len(z) - 2)
    t = np.clip((h - z[j]) / (z[j + 1] - z[j]), 0, 1)[..., None]

    def vertex(i):
        pair = loft.sections[:, i]
        return (1 - t) * pair[j] + t * pair[j + 1]

    a = vertex(-1)
    for i in range(shape[10]):
        b = vertex(i)
        edge = b - a
        value = np.minimum(
            value,
            _cross(edge, local[..., :2] - a) / np.hypot(edge[..., 0], edge[..., 1]),
        )
        a = b
    return value


def interfaces(shape):
    if shape[0] == "nurbs":
        from . import nurbs

        yield from nurbs.interfaces(shape)
        return
    if shape[0] == "skin":
        from . import skin

        yield from skin.interfaces(shape)
        return
    loft = parse(shape)
    for cap in (loft.world[0], loft.world[-1]):
        yield cap.mean(axis=0), loft.frame[2]
    for a, b, c, d in panels(loft.world):
        for u, v in ((0.5, 0.5), (0.25, 0.75), (0.75, 0.25)):
            start, end = a + v * (c - a), b + v * (d - b)
            normal = np.cross(end - start, (1 - u) * (c - a) + u * (d - b))
            yield start + u * (end - start), normal / math.hypot(*normal)


def build(shape):
    import gmsh

    if shape[0] == "nurbs":
        from . import nurbs

        return nurbs.build(shape)

    if shape[0] == "skin":
        from . import skin

        return skin.build(shape)

    occ = gmsh.model.occ
    loft = parse(shape)
    original = set(occ.getEntities())
    points = [[occ.addPoint(*p) for p in section] for section in loft.world]
    faces = []
    for loop in (points[0][::-1], points[-1]):
        edges = [occ.addLine(loop[i - 1], tag) for i, tag in enumerate(loop)]
        faces.append(occ.addPlaneSurface([occ.addCurveLoop(edges)]))
    for a, b, c, d in panels(points):
        faces.append(occ.addBezierSurface([a, b, c, d], 2))
    return sew(original, faces, properties(shape))


def sew(original, faces, metrics):
    import gmsh

    occ = gmsh.model.occ
    # Sewing makes its own topology. Remove only the new construction
    # entities, never any pre-existing solids or gauges in this worker.
    temporary = set(occ.getEntities()) - original
    body = (3, occ.addVolume([occ.addSurfaceLoop(faces, sewing=True)]))
    occ.remove(sorted(temporary, reverse=True), recursive=True)
    shells = occ.getSurfaceLoops(body[1])[1]
    if (
        len(shells) != 1
        or len(shells[0]) != len(faces)
        or not math.isclose(
            math.fsum(occ.getMass(2, int(tag)) for tag in shells[0]),
            metrics["area_mm2"],
            rel_tol=1e-7,
        )
        or not math.isclose(occ.getMass(*body), metrics["volume_mm3"], rel_tol=1e-8)
        or math.dist(occ.getCenterOfMass(*body), metrics["center_mm"]) > 1e-6
    ):
        raise LoftError("loft_construction_mismatch")
    return [body]


def standalone(steps):
    return len(steps) == 1 and steps[0]["shape"][0] in KINDS


def _matches(points, vertices):
    distance = np.linalg.norm(np.asarray(points)[:, None, :] - vertices, axis=2)
    hits = distance <= 1e-6
    if not np.all(hits.sum(axis=1) == 1):
        raise LoftError("loft_vertex_mismatch")
    return hits.argmax(axis=1).tolist()


def inspect(shape):
    """Identify actual end polygons and the four corners of each STEP patch."""
    import gmsh

    m = gmsh.model
    from . import skin

    item = parse(shape)
    curved = shape[0] in ("skin", "nurbs")
    world = item.vertices() if curved else item.world
    n = world.shape[1]
    vertices = world.reshape(-1, 3)
    if (
        len(m.getEntities(0)) != len(vertices)
        or len(m.getEntities(2)) != 2 + len(vertices) - n
    ):
        raise LoftError("loft_topology_mismatch")
    if sorted(
        _matches([m.getValue(*v, []) for v in m.getEntities(0)], vertices)
    ) != list(range(len(vertices))):
        raise LoftError("loft_vertex_mismatch")
    if curved:
        if shape[0] == "nurbs":
            from . import nurbs

            nurbs.measure_curves(item, vertices)
        else:
            skin.measure_curves(item, vertices)
        patches = {tuple(sorted(ids)): (ids, p) for ids, p in skin.panel_map(item)}
    rows = []
    for face in m.getEntities(2):
        kind = m.getType(*face)
        edges = m.getBoundary([face], combined=False, oriented=False)
        ends = set(m.getBoundary(edges, combined=False, oriented=False))
        corners = _matches([m.getValue(*v, []) for v in sorted(ends)], vertices)
        if len(edges) != len(corners) or len(m.occ.getCurveLoops(face[1])[0]) != 1:
            raise LoftError("invalid_loft_trim")
        lo, hi = m.getParametrizationBounds(*face)
        extra = {}
        if kind == "Plane":
            normal = m.getNormal(face[1], (lo + hi) / 2)
            sign = -1 if min(corners) < n else 1
            if not sign * (normal @ item.frame[2]) > 1 - 1e-7:
                raise LoftError("invalid_loft_cap")
        elif curved and kind == "BSpline surface":
            patch = patches.get(tuple(sorted(corners)))
            if patch is None:
                raise LoftError("invalid_skin_trim")
            ids, p = patch
            extra = skin.measure_panel(face, p, ids, vertices)
        elif kind == "BSpline surface":
            # Reconstruct from the measured corners in STEP parameter order.
            # Neither the tags nor the UV directions are persistent identifiers.
            grid = np.linspace(0, 1, 5)
            uv = np.array([(u, v) for u in grid for v in grid])
            params = lo + (hi - lo) * uv
            sampled = m.getValue(*face, params.ravel()).reshape(-1, 3)
            ids = _matches(sampled[[0, 4, 20, 24]], vertices)
            if sorted(ids) != sorted(corners):
                raise LoftError("invalid_loft_corners")
            a, b, c, d = vertices[ids]
            u, v = uv[:, 0:1], uv[:, 1:]
            expected = (1 - u) * ((1 - v) * a + v * b) + u * ((1 - v) * c + v * d)
            if (
                not np.allclose(sampled, expected, atol=1e-6, rtol=0)
                or m.isInside(
                    *face, params[[6, 8, 12, 16, 18]].ravel(), parametric=True
                )
                != 5
            ):
                raise LoftError("invalid_loft_panel")
        else:
            raise LoftError("unexpected_loft_face")
        rows.append(
            {
                "vertices": sorted(corners),
                "cap": kind == "Plane",
                "area_mm2": m.occ.getMass(*face),
                **extra,
            }
        )
    return {"status": "pass", "faces": sorted(rows, key=lambda row: row["vertices"])}


def validate(shape, facts, report):
    from . import skin

    metrics = properties(shape)
    item = parse(shape)
    curved = shape[0] in ("skin", "nurbs")
    n = item.vertices().shape[1] if curved else shape[10]
    indices = np.arange(len(item.heights) * n).reshape(-1, n)
    areas = metrics["section_areas_mm2"]
    expected = {tuple(indices[i]): (True, areas[i]) for i in (0, -1)}
    patches = (
        {tuple(sorted(ids)): p for ids, p in skin.panel_map(item)} if curved else {}
    )
    for panel, area in zip(
        patches if curved else panels(indices), metrics["panel_areas_mm2"], strict=True
    ):
        expected[tuple(sorted(panel))] = (False, area)
    rows = report["faces"]
    if (
        report["status"] != "pass"
        or not isinstance(rows, list)
        or len(rows) != len(expected)
        or facts["faces"] != len(expected)
        or facts["shells"] != 1
        or facts["boundary_euler"] != 2
        or any(
            not math.dist(facts[k], metrics[k]) <= 1e-6 for k in ("bounds", "center_mm")
        )
        or any(
            not math.isclose(facts[k], metrics[k], rel_tol=1e-7)
            for k in ("volume_mm3", "area_mm2")
        )
    ):
        raise LoftError("loft_step_mismatch")
    if curved and not math.isclose(
        math.fsum(row["area_mm2"] for row in rows), facts["area_mm2"], rel_tol=1e-10
    ):
        raise LoftError("skin_step_area_mismatch")
    for row in rows:
        ids = row["vertices"]
        if (
            not isinstance(ids, list)
            or not all(type(i) is int for i in ids)
            or tuple(ids) not in expected
        ):
            raise LoftError("loft_correspondence_changed")
        cap, area = expected.pop(tuple(ids))
        if curved and not cap and row["cap"] is False:
            skin.validate_panel(patches[tuple(ids)], row, area)
            continue
        if (
            row["cap"] is not cap
            or type(row["area_mm2"]) not in (int, float)
            or not math.isclose(area, row["area_mm2"], rel_tol=1e-7, abs_tol=1e-8)
        ):
            raise LoftError("loft_face_mismatch")
