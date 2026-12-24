"""Interpolating tensor Bézier lofts with a monotone axial coordinate."""

import math
from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise

import numpy as np

from . import bezier, loft
from .loft import LoftError, _cross, _quadrature

MAX_POINTS = 24
MAX_ITEMS = 12 + MAX_POINTS + 5 * (1 + 2 * MAX_POINTS) + 32


@dataclass(frozen=True)
class Skin:
    origin: np.ndarray
    frame: np.ndarray
    heights: np.ndarray
    sections: np.ndarray
    edges: tuple
    nets: np.ndarray
    world: np.ndarray
    radial_factor: float
    axial_factor: float

    def panels(self):
        for row in self.world:
            for edge in self.edges:
                yield row[:, edge]

    def vertices(self):
        return (
            self.sections[:, [e[0] for e in self.edges]] @ self.frame[:2]
            + self.origin
            + self.heights[:, None, None] * self.frame[2]
        )


def _split(p, axis):
    """de Casteljau on either tensor axis, at one half."""
    q = np.moveaxis(p, axis, 0)
    return tuple(np.moveaxis(x, 0, axis) for x in bezier._split(q))


def _screen(net, edges, budget, depth=0):
    # At fixed height, the mean anchor is the pole. A positive angular
    # derivative and winding one give a simple radial graph. Axial height
    # is affine and strictly increasing, so different heights cannot meet.
    anchors = net[:, [e[0] for e in edges]]
    relative = net - anchors.mean(axis=1, keepdims=True)
    factor = 1.0
    for ids in edges:
        p = relative[:, ids]
        # Require a sector narrower than pi for the radial lookup. Each
        # endpoint is a convex combination of its four rail controls.
        sector = _cross(p[:, None, 0], p[None, :, -1])
        if sector.min() <= 1e-6:
            break
        stack = [(p, 0)]
        while stack:
            q, level = stack.pop()
            budget[0] -= 1
            if budget[0] < 0:
                raise LoftError("skin_screen_budget")
            r = q.reshape(-1, 2)
            d = (len(ids) - 1) * 2**level * np.diff(q, axis=1).reshape(-1, 2)
            radius = np.linalg.norm(r, axis=1).max()
            speed = np.linalg.norm(d, axis=1).max()
            # Every cross product of two convex combinations is bounded
            # by the extrema of the pairwise control cross products.
            lower = _cross(r[:, None], d[None, :]).min()
            if lower > 0.001 * max(radius, speed, 0.001):
                factor = min(factor, lower / (radius * speed))
            elif (
                level < 6
                and len(ids) == 4
                and _cross(q[:, 0], q[:, 1] - q[:, 0]).min() > 0
            ):
                stack.extend((part, level + 1) for part in _split(q, 1))
            else:
                break
        else:
            continue
        break
    else:
        return float(factor)
    if depth >= 10:
        raise LoftError("skin_fold_or_unresolved_sector")
    return min(_screen(part, edges, budget, depth + 1) for part in _split(net, 0))


def parse(shape):
    if (
        not isinstance(shape, list)
        or not 39 <= len(shape) <= MAX_ITEMS
        or shape[0] != "skin"
        or any(
            type(x) not in (int, float) or not -10000 <= x <= 10000 for x in shape[1:]
        )
    ):
        raise LoftError("invalid_skin_header")
    n, count = shape[10:12]
    if (
        type(n) is not int
        or type(count) is not int
        or not 5 <= n <= MAX_POINTS
        or not 2 <= count <= 5
    ):
        raise LoftError("invalid_skin_counts")
    offset = 12 + n + count * (1 + 2 * n)
    if (
        not 0 <= len(shape) - offset <= 32
        or (len(shape) - offset) % 4
        or any(type(c) is not int for c in shape[12 : 12 + n])
    ):
        raise LoftError("invalid_skin_layout")
    used = set()
    for j in range(offset, len(shape), 4):
        station, point, du, dv = shape[j : j + 4]
        if (
            type(station) is not int
            or type(point) is not int
            or not 0 <= station < count
            or not 0 <= point < n
            or (station, point) in used
            or math.hypot(du, dv) > 10
        ):
            raise LoftError("invalid_skin_guide")
        used.add((station, point))
    return _parse(tuple(shape))


@lru_cache(maxsize=64)
def _parse(shape):
    from .sketch import frame

    n, count = shape[10:12]
    origin = np.array(shape[1:4], float)
    basis = frame(["bezier3d", *shape[1:4], 1, *shape[4:10]]).T
    codes = shape[12 : 12 + n]
    offset = 12 + n + count * (1 + 2 * n)
    data = np.array(shape[12 + n : offset], float).reshape(count, -1)
    z = data[:, 0]
    if np.any(np.diff(z) < 0.001):
        raise LoftError("loft_heights_must_increase")
    sections = data[:, 1:].reshape(count, n, 2)
    for row in sections:
        outline = ["bezier", 0, 0, 0, 1, n]
        for xy, code in zip(row.tolist(), codes, strict=True):
            outline.extend([*xy, code])
        bezier.parse(outline)
    edges = tuple(bezier.layout(outline))
    tangent = np.gradient(sections, z, axis=0)
    for j in range(offset, len(shape), 4):
        i, k, du, dv = shape[j : j + 4]
        tangent[i, k] = [du, dv]
    # One derivative per station, shared on both sides even when the two
    # spans have different lengths. Heights are NOT Hermite handles.
    delta = np.diff(z)[:, None, None] / 3
    nets = np.stack(
        (
            sections[:-1],
            sections[:-1] + delta * tangent[:-1],
            sections[1:] - delta * tangent[1:],
            sections[1:],
        ),
        axis=1,
    )
    rates = 3 * np.diff(nets, axis=1) / np.diff(z)[:, None, None, None]
    slope = float(np.linalg.norm(rates, axis=-1).max())
    if slope > 100 or not np.isfinite(nets).all():
        raise LoftError("skin_excessive_slope")
    budget = [4096]
    factor = min(_screen(net, edges, budget) for net in nets)
    h = z[:-1, None] + np.diff(z)[:, None] * np.linspace(0, 1, 4)
    world = origin + nets @ basis[:2] + h[:, :, None, None] * basis[2]
    return Skin(
        origin, basis, z, sections, edges, nets, world, factor, math.hypot(1, slope)
    )


def _basis(n, t):
    return np.stack(
        [math.comb(n - 1, i) * t**i * (1 - t) ** (n - 1 - i) for i in range(n)], axis=-1
    )


def _eval(p, u, v):
    return np.einsum("...i,...j,ijc->...c", _basis(len(p), v), _basis(p.shape[1], u), p)


def _deriv(p, axis):
    return (p.shape[axis] - 1) * np.diff(p, axis=axis)


def _jacobian(p, u, v):
    return np.cross(_eval(_deriv(p, 1), u, v), _eval(_deriv(p, 0), u, v))


def margin(points, shape):
    item = parse(shape)
    local = (points - item.origin) @ item.frame.T
    xy = local.reshape(-1, 3)[:, :2]
    h = local[..., 2].ravel()
    z = item.heights
    j = np.clip(np.searchsorted(z, h) - 1, 0, len(z) - 2)
    t = np.clip((h - z[j]) / (z[j + 1] - z[j]), 0, 1)
    rows = np.einsum("ni,nijc->njc", _basis(4, t), item.nets[j])
    pole = rows[:, [edge[0] for edge in item.edges]].mean(axis=1)
    ray = xy - pole
    distance = np.linalg.norm(ray, axis=1)
    ray /= np.where(distance == 0, 1, distance)[:, None]
    ray[distance == 0] = [1, 0]
    gap = np.full(len(h), np.nan)
    for ids in item.edges:
        a = _cross(rows[:, ids[0]] - pole, ray)
        b = _cross(rows[:, ids[-1]] - pole, ray)
        mask = (a >= 0) & (b < 0)
        if not mask.any():
            continue
        p = rows[mask][:, ids] - pole[mask, None]
        direction = ray[mask]
        if len(ids) == 2:
            fraction = a[mask] / (a[mask] - b[mask])
        else:
            # Unique angular crossing. The signed determinant need not
            # itself be monotone, so use its sign, not Newton steps.
            d = _cross(p, direction[:, None]).T
            low = np.zeros(d.shape[1])
            high = np.ones_like(low)
            for _ in range(49):
                f = (low + high) / 2
                g = 1 - f
                left = (
                    g**3 * d[0] + 3 * g * f * (g * d[1] + f * d[2]) + f**3 * d[3] >= 0
                )
                low = np.where(left, f, low)
                high = np.where(left, high, f)
            fraction = (low + high) / 2
        boundary = np.einsum("ni,nic->nc", _basis(len(ids), fraction), p)
        gap[mask] = np.sum(boundary * direction, axis=1) - distance[mask]
    if not np.isfinite(gap).all():
        raise LoftError("skin_angular_lookup_failed")
    # Scale the radial gap for oblique normals and axial motion. This
    # membership margin is not a signed Euclidean distance field.
    value = gap * item.radial_factor / item.axial_factor
    return np.minimum(value, np.minimum(h - z[0], z[-1] - h)).reshape(local.shape[:-1])


def interfaces(shape):
    item = parse(shape)
    vertices = item.vertices()
    for i in (0, -1):
        yield vertices[i].mean(axis=0), item.frame[2]
    for p in item.panels():
        for u, v in (
            (0.5, 0.5),
            (0.25, 0.75),
            (0.75, 0.25),
            (0.25, 0.25),
            (0.75, 0.75),
        ):
            normal = _jacobian(p, u, v)
            yield _eval(p, u, v), normal / math.hypot(*normal)


def _area_at(p, order):
    t, w = _quadrature(order)
    return float(w @ np.linalg.norm(_jacobian(p, t[:, None], t[None, :]), axis=2) @ w)


def _surface_area(p):
    previous = None
    for order in (8, 16, 32, 64):
        area = _area_at(p, order)
        if previous is not None and math.isclose(
            area, previous, rel_tol=1e-9, abs_tol=1e-10
        ):
            return area
        previous = area
    raise LoftError("skin_area_not_converged")


def _support(panels):
    # Branch and bound between actual corner witnesses and control hull
    # upper bounds. Bisect the direction with larger linearization error.
    stack = list(panels)
    best = max(float(p[:: len(p) - 1, :: p.shape[1] - 1].max()) for p in stack)
    for _ in range(4096):
        if not stack:
            return best
        p = stack.pop()
        if p.max() <= best + 1e-8:
            continue
        axis = (
            0
            if p.shape[1] == 2
            or abs(np.diff(p, 2, axis=0)).max() >= abs(np.diff(p, 2, axis=1)).max()
            else 1
        )
        for q in _split(p, axis):
            best = max(best, float(q[::3, :: q.shape[1] - 1].max()))
            if q.max() > best + 1e-8:
                stack.append(q)
    raise LoftError("skin_bounds_not_converged")


def properties(shape):
    item = parse(shape)

    def section(p):
        return bezier._moments([p[list(edge)] for edge in item.edges])

    areas = [section(row)[0] for row in item.sections]
    volumes = []
    moment = np.zeros(3)
    # Area degree <=6, first moments <=9 in height. Five-node Gaussian
    # integration is exact for these polynomial boundary integrals.
    t, w = _quadrature(5)
    for net, (a, b) in zip(item.nets, pairwise(item.heights), strict=True):
        volume = 0.0
        for f, weight in zip(t, w, strict=True):
            area, xy = section(np.einsum("i,ijc->jc", _basis(4, f), net))
            volume += weight * area
            moment += weight * (b - a) * np.array([*xy, area * (a + f * (b - a))])
        volumes.append(float(volume * (b - a)))
    total = math.fsum(volumes)
    panels = list(item.panels())
    skin = [_surface_area(p) for p in panels]
    bounds = [
        sign * _support([sign * p[:, :, i] for p in panels])
        for sign in (-1, 1)
        for i in range(3)
    ]
    return {
        "section_areas_mm2": areas,
        "span_volumes_mm3": volumes,
        "volume_mm3": total,
        "panel_areas_mm2": skin,
        "area_mm2": math.fsum([areas[0], areas[-1], *skin]),
        "center_mm": (item.origin + (moment / total) @ item.frame).tolist(),
        "bounds": bounds,
    }


def build(shape):
    import gmsh

    item = parse(shape)
    occ = gmsh.model.occ
    original = set(occ.getEntities())
    faces = []
    for end in (0, -1):
        tags = [occ.addPoint(*p) for p in item.world[end, end]]
        curves = []
        for edge in item.edges if end else reversed(item.edges):
            ids = [tags[i] for i in (edge if end else edge[::-1])]
            curves.append(occ.addLine(*ids) if len(ids) == 2 else occ.addBezier(ids))
        faces.append(occ.addPlaneSurface([occ.addCurveLoop(curves)]))
    for net in item.world:
        tags = [[occ.addPoint(*p) for p in row] for row in net]
        for edge in item.edges:
            faces.append(
                occ.addBezierSurface([row[i] for row in tags for i in edge], len(edge))
            )
    return loft.sew(original, faces, properties(shape))


def panel_map(item):
    n = item.vertices().shape[1]
    for index, p in enumerate(item.panels()):
        b = index + 1 if (index + 1) % n else index + 1 - n
        yield (index, b, index + n, b + n), p


def curves(item):
    """Station edges and inter-station guides, keyed by anchor indices."""
    result = {}
    for (a, b, c, d), p in panel_map(item):
        for i, j, controls in ((a, b, p[0]), (c, d, p[-1]), (a, c, p[:, 0])):
            result[tuple(sorted((i, j)))] = controls
    return result


def verify_edges(item, rows):
    """Use the same endpoint and pole checks on live and portable edges."""
    from .cad import cubics

    remaining = curves(item)
    for pair, kind, controls in rows:
        p = remaining.pop(tuple(sorted(pair)), None)
        if p is None:
            raise LoftError("skin_edge_mismatch")
        if len(p) == 2 and kind == "Line":
            continue
        if len(p) == 2:
            p = np.linspace(p[0], p[1], 4)
        if kind != "BSpline" or not cubics.matches(p, controls):
            raise LoftError("skin_curve_mismatch")
    if remaining:
        raise LoftError("missing_skin_curves")


def verify_graph(shape, vertices, edges):
    item = parse(shape)
    anchors = item.vertices().reshape(-1, 3)
    if len(vertices) != len(anchors):
        raise LoftError("skin_vertex_count")
    mapping = loft._matches(vertices, anchors)
    if sorted(mapping) != list(range(len(anchors))):
        raise LoftError("skin_vertex_mismatch")
    verify_edges(
        item,
        (
            (
                [mapping[i] for i in edge["vertices"]],
                edge["curve"],
                edge.get("cubic_controls_mm"),
            )
            for edge in edges
        ),
    )


def _differential(p, u, v):
    # Principal curvatures are the generalized eigenvalues of the
    # second and first fundamental forms with respect to the outward normal.
    du, dv = _deriv(p, 1), _deriv(p, 0)
    a, b = _eval(du, u, v), _eval(dv, u, v)
    normal = np.cross(a, b)
    normal /= np.linalg.norm(normal, axis=1)[:, None]

    def dot(x, y):
        return np.sum(x * y, axis=1)

    e, f, g = dot(a, a), dot(a, b), dot(b, b)
    l = dot(normal, _eval(_deriv(du, 1), u, v)) if len(p[0]) == 4 else np.zeros_like(e)
    m = dot(normal, _eval(_deriv(du, 0), u, v))
    n = dot(normal, _eval(_deriv(dv, 0), u, v))
    det = e * g - f * f
    mean = (l * g - 2 * m * f + n * e) / (2 * det)
    gauss = (l * n - m * m) / det
    delta = np.sqrt(np.maximum(0, mean**2 - gauss))
    return np.column_stack((_eval(p, u, v), normal, mean + delta, mean - delta))


def _grid():
    return np.array(
        [(u, v) for v in np.linspace(0, 1, 5) for u in np.linspace(0, 1, 5)]
    )


INTERIOR = [6, 7, 8, 11, 12, 13, 16, 17, 18]


def _imported_area(face, lo, hi):
    """Quadrature on the measured, full rectangular STEP patch."""
    import gmsh

    previous = None
    for order in (12, 24, 48):
        t, w = _quadrature(order)
        uv = lo + (hi - lo) * np.stack(np.meshgrid(t, t), axis=-1)
        d = gmsh.model.getDerivative(*face, uv.ravel()).reshape(order, order, 2, 3)
        area = float(
            np.prod(hi - lo)
            * (w @ np.linalg.norm(np.cross(d[:, :, 0], d[:, :, 1]), axis=-1) @ w)
        )
        if previous is not None and math.isclose(
            area, previous, rel_tol=1e-9, abs_tol=1e-10
        ):
            return area
        previous = area
    raise LoftError("skin_step_area_not_converged")


def measure_panel(face, p, ids, vertices):
    import gmsh

    m = gmsh.model
    lo, hi = m.getParametrizationBounds(*face)
    grid = _grid()
    corners = m.getValue(
        *face, (lo + (hi - lo) * grid[[0, 4, 20, 24]]).ravel()
    ).reshape(-1, 3)
    order = loft._matches(corners, vertices)
    if sorted(order) != sorted(ids):
        raise LoftError("invalid_skin_corners")
    # Map our parameter rectangle into the STEP chart via its corners.
    a, b, c, d = grid[[0, 4, 20, 24]][[order.index(i) for i in ids]]
    if not np.array_equal(a + d, b + c):
        raise LoftError("invalid_skin_uv_order")
    uv = lo + (hi - lo) * (a + grid[:, 0:1] * (b - a) + grid[:, 1:] * (c - a))
    sampled = m.getValue(*face, uv.ravel()).reshape(-1, 3)
    interior = uv[INTERIOR].ravel()
    if p.shape[-1] == 4:
        from . import nurbs

        expected = nurbs._surface(p, *grid.T)[0]
    else:
        expected = _eval(p, *grid.T)
    if not np.allclose(sampled, expected, rtol=0, atol=1e-6) or m.isInside(
        *face, interior, parametric=True
    ) != len(INTERIOR):
        raise LoftError("invalid_skin_panel")
    normals = m.getNormal(face[1], interior).reshape(-1, 3)
    high, low = m.getPrincipalCurvatures(face[1], interior)[:2]
    return {
        "samples": np.column_stack((sampled[INTERIOR], normals, high, low)).tolist(),
        "integrated_area_mm2": _imported_area(face, lo, hi),
    }


def validate_panel(p, row, area):
    samples = row.get("samples")
    measured = row.get("integrated_area_mm2")
    if p.shape[-1] == 4:
        from . import nurbs

        expected = nurbs.differential(p, *_grid()[INTERIOR].T)
        estimates = (area, nurbs.area_at(p, 8))
    else:
        expected = _differential(p, *_grid()[INTERIOR].T)
        estimates = (area, _area_at(p, 8))
    # The pinned OCC estimator on a full bicubic can agree with 8x8
    # quadrature but miss a converged integral. Check each independently.
    if (
        type(measured) not in (int, float)
        or not math.isclose(measured, area, rel_tol=1e-8, abs_tol=1e-9)
        or type(row.get("area_mm2")) not in (int, float)
        or not any(
            math.isclose(row["area_mm2"], target, rel_tol=1e-8, abs_tol=1e-9)
            for target in estimates
        )
    ):
        raise LoftError("skin_area_mismatch")
    if (
        not isinstance(samples, list)
        or len(samples) != len(INTERIOR)
        or any(
            not isinstance(row, list)
            or len(row) != 8
            or any(type(v) not in (float, int) or not math.isfinite(v) for v in row)
            for row in samples
        )
        or not np.allclose(samples, expected, rtol=0, atol=[1e-6] * 3 + [1e-7] * 5)
    ):
        raise LoftError("skin_differential_mismatch")


def measure_curves(item, vertices):
    import gmsh

    from .cad import cubics

    m = gmsh.model
    rows = []
    for edge in m.getEntities(1):
        ends = m.getBoundary([edge], combined=False, oriented=False)
        ids = loft._matches([m.getValue(*v, []) for v in ends], vertices)
        kind = m.getType(*edge)
        rows.append((ids, kind, cubics.read(edge) if kind == "BSpline" else None))
    verify_edges(item, rows)
