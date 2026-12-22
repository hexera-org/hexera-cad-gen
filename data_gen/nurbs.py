"""Clamped rational profiles and ruled NURBS lofts with shared knot vectors."""

import math
from dataclasses import dataclass
from functools import lru_cache
from itertools import groupby, pairwise

import numpy as np

from . import loft, skin
from .loft import LoftError, _cross, _quadrature


@dataclass(frozen=True)
class Rational:
    origin: np.ndarray
    frame: np.ndarray
    heights: np.ndarray
    # Each station has one homogeneous (X,Y,W) polygon per nonempty span.
    sections: np.ndarray
    world: np.ndarray
    breaks: tuple
    factor: float

    def vertices(self):
        return _project(self.world[:, :, 0])

    def panels(self):
        for a, b in pairwise(self.world):
            for first, second in zip(a, b, strict=True):
                yield np.stack((first, second))


def _project(h):
    return h[..., :-1] / h[..., -1:]


def _extract(p, degree, internal):
    """Insert internal knots to degree multiplicity in homogeneous space."""
    knots = [0.0] * (degree + 1) + list(internal) + [1.0] * (degree + 1)
    for value in sorted(set(internal)):
        for multiplicity in range(knots.count(value), degree):
            k = knots.index(value) + multiplicity - 1
            left = k - degree + 1
            right = k - multiplicity + 1
            alpha = np.array(
                [
                    (value - knots[i]) / (knots[i + degree] - knots[i])
                    for i in range(left, right)
                ]
            )[:, None]
            new = (1 - alpha) * p[:, left - 1 : right - 1] + alpha * p[:, left:right]
            p = np.concatenate((p[:, :left], new, p[:, right - 1 :]), axis=1)
            knots.insert(k + 1, value)
    return np.stack(
        [p[:, i : i + degree + 1] for i in range(0, p.shape[1] - 1, degree)], axis=1
    )


def _split(p):
    left, right = [], []
    while p.shape[-2]:
        left.append(p[..., 0, :])
        right.append(p[..., -1, :])
        p = (p[..., 1:, :] + p[..., :-1, :]) / 2
    return np.stack(left, axis=-2), np.stack(right[::-1], axis=-2)


def _certify(q, budget, level=0):
    """Bound angular advance along every parameter line in a ruled span."""
    budget[0] -= 1
    if budget[0] < 0:
        raise LoftError("nurbs_screen_budget")
    # R is the homogeneous position relative to a moving center. The
    # angular derivative has sign cross(R,R') since the W' term cancels.
    r = q[..., :2].reshape(-1, 2)
    d = (q.shape[1] - 1) * np.diff(q, axis=1).reshape(-1, 3)
    lower = _cross(r[:, None], d[None, :, :2]).min()
    radius = np.linalg.norm(r, axis=1).max()
    w = q[..., 2]
    speed = (
        np.linalg.norm(d[:, :2], axis=1).max() + radius * abs(d[:, 2]).max() / w.min()
    )
    if lower > 0.001 * w.max() * max(speed, radius * 2**-level, 0.001) and (
        level >= 2 or lower > 0.45 * radius * speed
    ):
        return float(lower / (radius * speed))
    if level >= 6:
        return 0.0
    return min(_certify(part, budget, level + 1) for part in _split(q))


def _screen(net, budget, depth=0):
    center = _project(net[:, :, 0]).mean(axis=1)
    relative = net.copy()
    relative[..., :2] -= center[:, None, None, :] * net[..., 2:]
    factor = 1.0
    for q in relative.transpose(1, 0, 2, 3):
        start, end = q[:, 0, :2], q[:, -1, :2]
        if _cross(start[:, None], end[None, :]).min() <= 1e-6:
            break
        # The endpoints subtend less than pi. A common open half-plane
        # also rules out an extra revolution within this one edge.
        axis = (
            np.vstack((start, end))
            / np.linalg.norm(np.vstack((start, end)), axis=1)[:, None]
        ).sum(axis=0)
        if np.min(q[..., :2] @ axis) <= 1e-9:
            break
        factor = min(factor, _certify(q, budget))
        if not factor:
            break
    else:
        return factor
    if depth >= 9:
        raise LoftError("nurbs_fold_or_unresolved_sector")
    mid = net.mean(axis=0)
    return min(
        _screen(np.stack((net[0], mid)), budget, depth + 1),
        _screen(np.stack((mid, net[1])), budget, depth + 1),
    )


def parse(shape):
    if (
        not isinstance(shape, list)
        or not 27 <= len(shape) <= 86
        or shape[0] != "nurbs"
        or any(
            type(x) not in (int, float) or not -10000 <= x <= 10000 for x in shape[1:]
        )
    ):
        raise LoftError("invalid_nurbs_header")
    p, n, k = shape[10:13]
    if (
        any(type(i) is not int for i in (p, n, k))
        or p not in (2, 3)
        or not p + 2 <= n <= 16
        or not 1 <= k <= 4
        or len(shape) != 13 + 2 * n - p + k * (1 + 2 * n)
    ):
        raise LoftError("invalid_nurbs_layout")
    return _parse(tuple(shape))


@lru_cache(maxsize=64)
def _parse(shape):
    from .sketch import frame

    degree, n, count = shape[10:13]
    origin = np.array(shape[1:4], float)
    basis = frame(["bezier3d", *shape[1:4], 1, *shape[4:10]]).T
    offset = 13 + n - degree
    internal = shape[13:offset]
    breaks = (0.0, *dict.fromkeys(internal), 1.0)
    if (
        tuple(sorted(internal)) != internal
        or min(np.diff(breaks)) < 1e-4
        or any(len(list(group)) > degree for _, group in groupby(internal))
        or len(breaks) < 4
    ):
        raise LoftError("invalid_nurbs_knots")
    weights = np.array(shape[offset : offset + n], float)
    if min(weights) < 0.25 or max(weights) > 4 or max(weights) > 4 * min(weights):
        raise LoftError("invalid_nurbs_weights")
    weights /= weights[0]
    rows = np.array(shape[offset + n :], float).reshape(count, 1 + 2 * n)
    z = rows[:, 0]
    points = rows[:, 1:].reshape(count, n, 2)
    if count == 1:
        z = np.array([0.0, z[0]])
        points = np.repeat(points, 2, axis=0)
    if min(np.diff(z)) < 0.001:
        raise LoftError("loft_heights_must_increase")
    h = np.concatenate(
        (
            points * weights[:, None],
            np.broadcast_to(weights, points.shape[:2])[..., None],
        ),
        axis=2,
    )
    sections = _extract(np.concatenate((h, h[:, :1]), axis=1), degree, internal)
    if degree == 3 or n <= 5:
        # Cubics and broad, low-count quadratics can exceed the kernel's
        # fixed-order area accuracy. Refine by layout, not by dimensions.
        sections = np.stack(_split(sections), axis=2).reshape(len(z), -1, degree + 1, 3)
        breaks = (*(v for a, b in pairwise(breaks) for v in (a, (a + b) / 2)), 1.0)
    anchors = _project(sections[:, :, 0])
    for row in anchors:
        vectors = row - row.mean(axis=0)
        angles = [
            math.atan2(_cross(a, b), a @ b)
            for a, b in zip(vectors, np.roll(vectors, -1, axis=0), strict=True)
        ]
        if min(angles) <= 0 or not math.isclose(
            math.fsum(angles), math.tau, abs_tol=1e-9
        ):
            raise LoftError("nurbs_expected_single_ccw_winding")
    budget = [4096]
    factor = min(_screen(np.stack((a, b)), budget) for a, b in pairwise(sections))
    speed = (
        np.linalg.norm(np.diff(_project(sections), axis=0), axis=-1)
        / np.diff(z)[:, None, None]
    )
    if speed.max() > 100:
        raise LoftError("nurbs_excessive_slope")
    base = origin + z[:, None] * basis[2]
    w = sections[..., 2:]
    xyz = sections[..., :2] @ basis[:2] + base[:, None, None, :] * w
    world = np.concatenate((xyz, w), axis=-1)
    return Rational(
        origin, basis, z, sections, world, breaks, factor / math.hypot(1, speed.max())
    )


def _jets(p, t):
    """Rational point, first and second derivatives via quotient rule."""

    def value(q):
        return skin._basis(len(q), t) @ q

    dp = skin._deriv(p, 0)
    h = value(p)
    dh = value(dp)
    ddh = value(skin._deriv(dp, 0))
    point = _project(h)
    d = (dh[..., :-1] - point * dh[..., -1:]) / h[..., -1:]
    dd = (ddh[..., :-1] - point * ddh[..., -1:] - 2 * d * dh[..., -1:]) / h[..., -1:]
    return point, d, dd


def _surface(p, u, v):
    a, da, dda = _jets(p[0], u)
    b, db, ddb = _jets(p[1], u)
    t = np.asarray(v)[..., None]
    return a + t * (b - a), da + t * (db - da), b - a, dda + t * (ddb - dda), db - da


def differential(p, u, v):
    x, a, b, aa, ab = _surface(p, u, v)
    normal = np.cross(a, b)
    det = np.sum(normal**2, axis=-1)
    normal /= np.sqrt(det)[..., None]

    def dot(a, b):
        return np.sum(a * b, axis=-1)

    l, m = dot(normal, aa), dot(normal, ab)
    mean = (l * dot(b, b) - 2 * m * dot(a, b)) / (2 * det)
    delta = np.sqrt(mean**2 + m * m / det)
    return np.column_stack((x, normal, mean + delta, mean - delta))


def margin(points, shape):
    item = parse(shape)
    local = (points - item.origin) @ item.frame.T
    z = item.heights
    h = local[..., 2].ravel()
    j = np.clip(np.searchsorted(z, h) - 1, 0, len(z) - 2)
    t = np.clip((h - z[j]) / (z[j + 1] - z[j]), 0, 1)[:, None, None]
    anchors = _project(item.sections[:, :, 0])
    center = (anchors[j] + t * (anchors[j + 1] - anchors[j])).mean(axis=1)
    ray = local.reshape(-1, 3)[:, :2] - center
    distance = np.linalg.norm(ray, axis=1)
    ray /= np.where(distance == 0, 1, distance)[:, None]
    ray[distance == 0] = [1, 0]
    # Each ray belongs to exactly one half-open sector. Batch the
    # inversions across spans so extra knots do not multiply solver cost.
    angles = _cross(
        anchors[j] + t * (anchors[j + 1] - anchors[j]) - center[:, None], ray[:, None]
    )
    sectors = (angles >= 0) & (np.roll(angles, -1, axis=1) < 0)
    if not np.all(sectors.sum(axis=1) == 1):
        raise LoftError("nurbs_angular_lookup_failed")
    span = sectors.argmax(axis=1)
    a, b = item.sections[j, span], item.sections[j + 1, span]
    p = a + t * (b - a)
    p[..., :2] -= center[:, None] * p[..., 2:]
    d = _cross(p[..., :2], ray[:, None]).T
    low = np.zeros(len(h))
    high = np.ones_like(low)
    for _ in range(49):
        f = (low + high) / 2
        g = 1 - f
        if len(d) == 3:
            left = g * g * d[0] + 2 * g * f * d[1] + f * f * d[2] >= 0
        else:
            left = g**3 * d[0] + 3 * g * f * (g * d[1] + f * d[2]) + f**3 * d[3] >= 0
        low = np.where(left, f, low)
        high = np.where(left, high, f)
    boundary = _project(
        np.einsum("ni,nic->nc", skin._basis(len(d), (low + high) / 2), p)
    )
    gap = np.sum(boundary * ray, axis=1) - distance
    return np.minimum(item.factor * gap, np.minimum(h - z[0], z[-1] - h)).reshape(
        local.shape[:-1]
    )


def interfaces(shape):
    item = parse(shape)
    for i in (0, -1):
        yield item.vertices()[i].mean(axis=0), item.frame[2]
    for p in item.panels():
        for u, v in (
            (0.25, 0.25),
            (0.5, 0.5),
            (0.75, 0.75),
            (0.25, 0.75),
            (0.75, 0.25),
        ):
            x, a, b, _, _ = _surface(p, u, v)
            normal = np.cross(a, b)
            yield x, normal / math.hypot(*normal)


def _section(row):
    origin = _project(row[0, 0])
    terms = []
    for p in row:
        previous = None
        for order in (12, 24, 48, 96):
            t, w = _quadrature(order)
            xy, d, _ = _jets(p, t)
            x, y = (xy - origin).T
            dx, dy = d.T
            values = np.array(
                [w @ (x * dy), w @ (x * x * dy) / 2, -w @ (y * y * dx) / 2]
            )
            if previous is not None and np.allclose(
                values, previous, rtol=1e-10, atol=1e-8
            ):
                terms.append(values)
                break
            previous = values
        else:
            raise LoftError("nurbs_moments_not_converged")
    area, u, v = map(math.fsum, zip(*terms, strict=True))
    if area < 1e-6:
        raise LoftError("nurbs_degenerate_section")
    return area, np.array([u, v]) + area * origin


def area_at(p, order):
    t, w = _quadrature(order)
    _, a, b, _, _ = _surface(p, t[:, None], t[None, :])
    return float(w @ np.linalg.norm(np.cross(a, b), axis=2) @ w)


def _panel_area(p):
    previous = None
    for order in (8, 16, 32, 64):
        value = area_at(p, order)
        if previous is not None and math.isclose(
            previous, value, rel_tol=1e-9, abs_tol=1e-10
        ):
            return value
        previous = value
    raise LoftError("nurbs_area_not_converged")


def _bounds(world):
    # Every longitudinal ruling is linear. Bound all station curves
    # between actual endpoint witnesses and positive-weight control hulls.
    stack = [p for row in world for p in row]
    ends = _project(world[:, :, 0]).reshape(-1, 3)
    lo, hi = ends.min(axis=0), ends.max(axis=0)
    for _ in range(8192):
        if not stack:
            return np.r_[lo, hi].tolist()
        p = stack.pop()
        xyz = _project(p)
        if np.all(xyz >= lo - 1e-8) and np.all(xyz <= hi + 1e-8):
            continue
        a, b = _split(p)
        mid = _project(b[0])
        lo = np.minimum(lo, mid)
        hi = np.maximum(hi, mid)
        stack.extend((a, b))
    raise LoftError("nurbs_bounds_not_converged")


def properties(shape):
    item = parse(shape)
    sections = [_section(row) for row in item.sections]
    areas = [a for a, _ in sections]
    volumes = []
    moment = np.zeros(3)
    for i, (a, b) in enumerate(pairwise(item.sections)):
        z, h = item.heights[i], item.heights[i + 1] - item.heights[i]
        middle = _section((a + b) / 2)
        volumes.append(float(h * (areas[i] + 4 * middle[0] + areas[i + 1]) / 6))
        for t, w, (area, uv) in (
            (0, 1, sections[i]),
            (0.5, 4, middle),
            (1, 1, sections[i + 1]),
        ):
            moment += w * h / 6 * np.array([*uv, (z + t * h) * area])
    total = math.fsum(volumes)
    panels = [_panel_area(p) for p in item.panels()]
    return {
        "section_areas_mm2": areas,
        "span_volumes_mm3": volumes,
        "volume_mm3": total,
        "panel_areas_mm2": panels,
        "area_mm2": math.fsum([areas[0], areas[-1], *panels]),
        "center_mm": (item.origin + moment @ item.frame / total).tolist(),
        "bounds": _bounds(item.world),
    }


def build(shape):
    import gmsh

    item = parse(shape)
    metrics = properties(shape)
    occ = gmsh.model.occ
    original = set(occ.getEntities())
    degree = shape[10]
    mult = [degree + 1] * 2
    faces = []
    tags = []
    for section in item.world:
        starts = [occ.addPoint(*p) for p in _project(section[:, 0])]
        tags.append(
            [
                [
                    starts[j],
                    *(occ.addPoint(*p) for p in _project(span[1:-1])),
                    starts[(j + 1) % len(starts)],
                ]
                for j, span in enumerate(section)
            ]
        )
    for end in (0, -1):
        edges = []
        direction = 1 if end else -1
        for ids, p in zip(tags[end], item.world[end], strict=True):
            edges.append(
                occ.addBSpline(
                    ids[::direction],
                    degree=degree,
                    weights=p[::direction, -1],
                    knots=[0, 1],
                    multiplicities=mult,
                )
            )
        faces.append(occ.addPlaneSurface([occ.addCurveLoop(edges[::direction])]))
    for lower, upper in pairwise(tags):
        for a, b, p in zip(lower, upper, item.world[0], strict=True):
            faces.append(
                occ.addBSplineSurface(
                    a + b,
                    degree + 1,
                    degreeU=degree,
                    degreeV=1,
                    weights=np.tile(p[:, -1], 2),
                    knotsU=[0, 1],
                    knotsV=[0, 1],
                    multiplicitiesU=mult,
                    multiplicitiesV=[2, 2],
                )
            )
    return loft.sew(original, faces, metrics)


def edge_samples(edge):
    """Sample the entire imported trim, including normalized derivatives."""
    import gmsh

    m = gmsh.model
    a, b = (float(t[0]) for t in m.getParametrizationBounds(*edge))
    if not math.isfinite(b - a) or b <= a:
        raise LoftError("invalid_nurbs_trim")
    t = np.linspace(a, b, 9)
    x = m.getValue(*edge, t).reshape(-1, 3)
    d = m.getDerivative(*edge, t).reshape(-1, 3) * (b - a)
    return np.column_stack((x, d)).tolist()


def verify_edges(item, rows):
    n = item.world.shape[1]
    expected = {}
    for j, station in enumerate(item.world):
        for i, p in enumerate(station):
            start = j * n + i
            expected[start, j * n + (i + 1) % n] = p
            if j:
                expected[start - n, start] = np.stack((item.world[j - 1, i, 0], p[0]))
    t = np.linspace(0, 1, 9)
    for pair, samples in rows:
        ids = tuple(pair)
        p = expected.pop(ids, None)
        if p is None:
            p = expected.pop(ids[::-1], None)
        if (
            p is None
            or not isinstance(samples, list)
            or len(samples) != 9
            or any(
                not isinstance(row, list)
                or len(row) != 6
                or any(type(x) not in (int, float) or not math.isfinite(x) for x in row)
                for row in samples
            )
        ):
            raise LoftError("invalid_nurbs_edge")
        if len(p) == 2:
            a, b = _project(p)
            x = np.linspace(a, b, 9)
            d = np.tile(b - a, (9, 1))
        else:
            x, d, _ = _jets(p, t)
        if not any(
            np.allclose(
                samples,
                np.column_stack((x[::direction], direction * d[::direction])),
                atol=1e-6,
                rtol=0,
            )
            for direction in (1, -1)
        ):
            raise LoftError("nurbs_edge_mismatch")
    if expected:
        raise LoftError("missing_nurbs_edges")


def measure_curves(item, vertices):
    import gmsh

    m = gmsh.model
    rows = []
    for edge in m.getEntities(1):
        if m.getType(*edge) != "BSpline":
            raise LoftError("unexpected_nurbs_edge_type")
        ends = m.getBoundary([edge], combined=False, oriented=False)
        ids = loft._matches([m.getValue(*v, []) for v in ends], vertices)
        rows.append((ids, edge_samples(edge)))
    verify_edges(item, rows)


def verify_graph(shape, vertices, edges):
    item = parse(shape)
    anchors = item.vertices().reshape(-1, 3)
    if len(vertices) != len(anchors):
        raise LoftError("nurbs_vertex_count")
    mapping = loft._matches(vertices, anchors)
    if sorted(mapping) != list(range(len(anchors))) or any(
        edge["curve"] != "BSpline" for edge in edges
    ):
        raise LoftError("nurbs_graph_mismatch")
    verify_edges(
        item,
        (
            ([mapping[i] for i in edge["vertices"]], edge.get("nurbs_samples"))
            for edge in edges
        ),
    )
