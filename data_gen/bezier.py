"""Bounded mixed line/cubic sketches. Geometry checks do not call OCC."""

import math
from functools import lru_cache
from itertools import pairwise

import numpy as np

KINDS = ("bezier", "bezier3d", "bezierturn")
MINIMUM = 0.001


class BezierError(ValueError):
    """Fixed geometry diagnostics, safe for author feedback."""


def layout(shape):
    """Return the point indices of each edge, including both anchors."""
    pos = 11 if shape[0] == "bezier3d" else 5
    if (
        len(shape) <= pos
        or type(shape[pos]) is not int
        or not 5 <= shape[pos] <= 24
        or len(shape) != pos + 1 + 3 * shape[pos]
    ):
        raise BezierError("invalid_bezier_point_count")
    flags = shape[pos + 3 :: 3]
    if any(type(v) is not int or v not in (0, 1, 3) for v in flags):
        raise BezierError("invalid_bezier_edge_code")
    edges = []
    i = 0
    while i < len(flags):
        n = flags[i]
        if not n or i + n > len(flags) or any(flags[i + 1 : i + n]):
            raise BezierError("expected_two_bezier_handles")
        edges.append(tuple(range(i, i + n)) + ((i + n) % len(flags),))
        i += n
    if len(edges) < 3 or 3 not in flags:
        raise BezierError("expected_three_anchors_and_cubic")
    return edges


def _power(p):
    if len(p) == 2:
        return np.array([p[0], p[1] - p[0]])
    a, b, c = np.diff(p, axis=0)
    return np.array([p[0], 3 * a, 3 * (b - a), a - 2 * b + c])


def _split(p):
    if len(p) == 2:
        mid = p.mean(axis=0)
        return np.array([p[0], mid]), np.array([mid, p[1]])
    a, b, c = (p[1:] + p[:-1]) / 2
    d, e = (a + b) / 2, (b + c) / 2
    mid = (d + e) / 2
    return np.array([p[0], a, d, mid]), np.array([mid, e, c, p[-1]])


def _unit(v):
    length = math.hypot(*v)
    if length < 1e-12:
        raise BezierError("degenerate_bezier_direction")
    return v / length


def _pieces(p, depth=0):
    """Bound slope and curvature, proving injectivity on each subinterval."""
    tangent = _unit(p[-1] - p[0])
    if len(p) == 2:
        yield p
        return
    velocity = 3 * np.diff(p, axis=0)
    minimum = float(min(velocity @ tangent))
    acceleration = 2 * np.diff(velocity, axis=0)
    # kappa <= |acceleration| / speed^2. The derivative lies in the
    # convex hull of its control vectors, as does the second derivative.
    if (
        minimum >= max(np.linalg.norm(velocity, axis=1)) / 3
        and minimum >= MINIMUM * 2 ** (-depth)
        and minimum**2 >= MINIMUM * max(np.linalg.norm(acceleration, axis=1))
    ):
        yield p
        return
    if depth >= 10:
        raise BezierError("bezier_cusp_or_excess_curvature")
    for part in _split(p):
        yield from _pieces(part, depth + 1)


def _separate(a, b, budget, joined=False, depth=0):
    """Disjoint control hulls suffice. Unknown separation fails closed."""
    budget[0] -= 1
    if depth >= 40 or budget[0] < 0:
        raise BezierError("bezier_clearance_unresolved")
    if joined:
        # Shared endpoint is legal only when a line through it strictly
        # separates all other control points of these two pieces.
        n = _unit(a[-1] - a[-2]) + _unit(b[1] - b[0])
        if np.all((a[:-1] - a[-1]) @ n < -1e-12) and np.all((b[1:] - b[0]) @ n > 1e-12):
            return
    else:
        for direction in (a[-1] - a[0], b[-1] - b[0]):
            u = _unit(direction)
            for axis in (u, np.array([-u[1], u[0]])):
                x, y = a @ axis, b @ axis
                if max(min(x) - max(y), min(y) - max(x)) >= MINIMUM:
                    return
        if min(math.dist(x, y) for x in (a[0], a[-1]) for y in (b[0], b[-1])) < MINIMUM:
            raise BezierError("bezier_edges_touch_or_cross")
    if math.dist(a[0], a[-1]) >= math.dist(b[0], b[-1]):
        first, last = _split(a)
        _separate(first, b, budget, False, depth + 1)
        _separate(last, b, budget, joined, depth + 1)
    else:
        first, last = _split(b)
        _separate(a, last, budget, False, depth + 1)
        _separate(a, first, budget, joined, depth + 1)


def _extrema(c):
    if len(c) == 2:
        return []
    a, b, d = 3 * c[3], 2 * c[2], c[1]
    if not a:
        roots = [-d / b] if b else []
    else:
        disc = b * b - 4 * a * d
        if disc <= 0:
            return []
        q = -0.5 * (b + math.copysign(math.sqrt(disc), b))
        roots = [q / a, d / q]
    return sorted(float(t) for t in roots if 0 < t < 1)


def _value(c, t):
    return np.polynomial.polynomial.polyval(t, c)


def _bounds(edges):
    points = []
    for p in edges:
        c = _power(p)
        points.extend([p[0], p[-1]])
        for column in c.T:
            points.extend(_value(c, t) for t in _extrema(column))
    return np.min(points, axis=0), np.max(points, axis=0)


def parse(shape):
    if (
        not isinstance(shape, list)
        or not 21 <= len(shape) <= 84
        or shape[0] not in KINDS
        or any(
            type(v) not in (int, float) or not -10000 <= v <= 10000 for v in shape[1:]
        )
    ):
        raise BezierError("invalid_bezier_coordinates")
    layout(shape)  # Validate types before the numerical cache (1 == 1.0).
    return _parse(tuple(shape))


@lru_cache(maxsize=128)
def _parse(shape):
    indices = layout(shape)
    start = 12 if shape[0] == "bezier3d" else 6
    points = np.array(shape[start:], float).reshape(-1, 3)[:, :2]
    edges = [points[list(ids)] for ids in indices]
    pieces = []
    for i, p in enumerate(edges):
        if math.dist(p[0], p[-1]) < MINIMUM:
            raise BezierError("short_bezier_chord")
        if len(p) == 4:
            chord = _unit(p[-1] - p[0])
            if min(math.dist(p[0], p[1]), math.dist(p[2], p[3])) < MINIMUM:
                raise BezierError("short_bezier_handle")
            if max(abs((p[1:3] - p[0]) @ [-chord[1], chord[0]])) < MINIMUM:
                raise BezierError("use_line_for_flat_bezier")
        prev = edges[i - 1]
        cosine = _unit(prev[-1] - prev[-2]) @ _unit(p[1] - p[0])
        if cosine < -1 + 1e-7 or (len(prev) == len(p) == 2 and cosine > 1 - 1e-10):
            raise BezierError("degenerate_bezier_join")
        for piece in _pieces(p):
            pieces.append(piece)
            if len(pieces) > 64:
                raise BezierError("bezier_subdivision_budget")
    budget = [4096]
    for i, p in enumerate(pieces):
        _separate(pieces[i - 1], p, budget, True)
        for j in range(i - 1):
            if j or i != len(pieces) - 1:
                _separate(pieces[j], p, budget)
    if shape[0] == "bezierturn":
        if shape[4] != 360 or _bounds(edges)[0][0] < MINIMUM:
            raise BezierError("expected_off_axis_full_turn")
    elif shape[4] < MINIMUM:
        raise BezierError("invalid_bezier_depth")
    if _moments(edges)[0] < MINIMUM**2:
        raise BezierError("expected_ccw_bezier_outline")
    return edges, pieces


def _moments(edges):
    # Green's theorem in local coordinates: A = integral x dy,
    # Mx = integral x^2/2 dy, My = -integral y^2/2 dx.
    origin = edges[0][0]
    terms = []

    def integral(a, b):
        c = np.convolve(a, b)
        return math.fsum(v / (i + 1) for i, v in enumerate(c))

    for edge in edges:
        x, y = _power(edge - origin).T
        dx, dy = (
            np.polynomial.polynomial.polyder(x),
            np.polynomial.polynomial.polyder(y),
        )
        terms.append(
            (
                integral(x, dy),
                integral(np.convolve(x, x), dy) / 2,
                -integral(np.convolve(y, y), dx) / 2,
            )
        )
    area, u, v = map(math.fsum, zip(*terms, strict=True))
    return area, np.array([u, v]) + origin * area


def _axial_center(edges, radial_moment):
    # Integrate r*h over the section via r^2*h/2 dh. Six nodes
    # integrate this degree-eleven boundary polynomial exactly.
    nodes, w = _quadrature(6)
    terms = []
    for edge in edges:
        c = _power(edge)
        r, h = _value(c, nodes)
        dh = _value(np.polynomial.polynomial.polyder(c[:, 1]), nodes)
        terms.append(w @ (r * r * h * dh) / 2)
    return math.fsum(terms) / radial_moment


def frame(shape):
    if shape[0] == "bezierturn":
        return np.eye(3)[:, [0, 2, 1]]
    if shape[0] == "bezier3d":
        from .sketch import frame as basis

        return basis(shape)
    return np.eye(3)


def _bisect(c, x):
    """Invert a strictly monotone polynomial on [0,1]."""
    lo = np.zeros_like(x, dtype=float)
    hi = np.ones_like(lo)
    for _ in range(49):
        mid = (lo + hi) / 2
        left = ((c[3] * mid + c[2]) * mid + c[1]) * mid + c[0] < x
        lo = np.where(left, mid, lo)
        hi = np.where(left, hi, mid)
    return (lo + hi) / 2


def _inside(points, edges):
    x, y = points.T
    odd = np.zeros(len(x), bool)
    for edge in edges:
        if len(edge) == 2:
            a, b = edge
            if a[1] != b[1]:
                odd ^= ((a[1] > y) != (b[1] > y)) & (
                    x < a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
                )
            continue
        c = _power(edge)
        for low, high in pairwise([0, *_extrema(c[:, 1]), 1]):
            a = edge[0, 1] if low == 0 else _value(c[:, 1], low)
            b = edge[-1, 1] if high == 1 else _value(c[:, 1], high)
            mask = (a > y) != (b > y)
            if not mask.any():
                continue
            sign = 1 if b > a else -1
            # Restrict the cubic to this monotone parameter interval.
            d = high - low
            _, linear, quad, cubic = c[:, 1]
            sub = np.array(
                [
                    a,
                    d * (linear + low * (2 * quad + 3 * low * cubic)),
                    d * d * (quad + 3 * low * cubic),
                    d**3 * cubic,
                ]
            )
            t = low + d * _bisect(sign * sub, sign * y[mask])
            odd[mask] ^= x[mask] < _value(c[:, 0], t)
    return odd


def _gap(points, p):
    # Each certified piece is a graph in its own chord frame. A graph
    # with slope bounded by L is at least |vertical gap|/hypot(1,L)
    # away. Extend it constantly outside the interval, also use end slabs.
    axis = _unit(p[-1] - p[0])
    basis = np.array([axis, [-axis[1], axis[0]]]).T
    q = (p - p[0]) @ basis
    x, y = ((points - p[0]) @ basis).T
    outside = np.maximum(0, np.maximum(-x, x - q[-1, 0]))
    if len(p) == 2:
        return np.hypot(outside, y)
    speed = np.diff(q, axis=0)
    bound = math.hypot(1, max(abs(speed[:, 1])) / min(speed[:, 0]))
    c = _power(q)
    t = _bisect(c[:, 0], x)
    return np.maximum(outside, abs(y - _value(c[:, 1], t)) / bound)


def margin(local, shape):
    edges, pieces = parse(shape)
    z = local[..., 2]
    turned = shape[0] == "bezierturn"
    uv = (
        np.stack((np.hypot(local[..., 0], local[..., 1]), z), axis=-1)
        if turned
        else local[..., :2]
    )
    points = uv.reshape(-1, 2)
    gap = np.full(len(points), np.inf)
    for p in pieces:
        gap = np.minimum(gap, _gap(points, p))
    result = np.where(_inside(points, edges), gap, -gap).reshape(z.shape)
    return result if turned else np.minimum(result, np.minimum(z, shape[4] - z))


def interfaces(shape):
    origin = np.asarray(shape[1:4])
    basis = frame(shape)
    for edge in parse(shape)[0]:
        c = _power(edge)
        derivative = np.polynomial.polynomial.polyder(c)
        for t in (0.125, 0.25, 0.5, 0.75, 0.875) if len(edge) == 4 else (0.5,):
            uv = _value(c, t)
            dx, dy = _unit(_value(derivative, t))
            if shape[0] == "bezierturn":
                for x, y in ((1, 0), (0, 1), (-1, 0), (0, -1)):
                    yield (
                        origin + [uv[0] * x, uv[0] * y, uv[1]],
                        np.array([-dy * x, -dy * y, dx]),
                    )
            else:
                base = origin + basis[:, :2] @ uv
                inward = basis[:, :2] @ [-dy, dx]
                yield base + basis[:, 2] * shape[4] / 2, inward
                if t == 0.5:
                    yield base + inward * MINIMUM / 4, basis[:, 2]
                    yield (
                        base + inward * MINIMUM / 4 + basis[:, 2] * shape[4],
                        basis[:, 2],
                    )


@lru_cache(maxsize=4)
def _quadrature(order):
    nodes, weights = np.polynomial.legendre.leggauss(order)
    return (nodes + 1) / 2, weights / 2


def _integrals(p):
    c = _power(p)
    derivative = np.polynomial.polynomial.polyder(c)
    previous = None
    for order in (12, 24, 48):
        t, w = _quadrature(order)
        speed = np.linalg.norm(_value(derivative, t), axis=0)
        result = np.array([w @ speed, (w * speed) @ _value(c[:, 0], t)])
        if previous is not None and np.allclose(
            result, previous, rtol=1e-10, atol=1e-10
        ):
            return result
        previous = result
    raise BezierError("bezier_length_not_converged")


def _peak(p):
    # For k = cross(v,a) / |v|^3, extrema away from inflections satisfy
    # 2 cross(v,a)' |v|^2 - 3 cross(v,a) (|v|^2)' = 0.
    poly = np.polynomial.polynomial
    v = poly.polyder(_power(p))
    a = poly.polyder(v)
    speed = poly.polyadd(*(poly.polymul(x, x) for x in v.T))
    turn = poly.polysub(poly.polymul(v[:, 0], a[:, 1]), poly.polymul(v[:, 1], a[:, 0]))
    stationary = poly.polysub(
        2 * poly.polymul(poly.polyder(turn), speed),
        3 * poly.polymul(turn, poly.polyder(speed)),
    )
    candidates = [
        0.0,
        1.0,
        *(
            float(x.real)
            for x in poly.polyroots(stationary)
            if abs(x.imag) < 1e-7 and 0 < x.real < 1
        ),
    ]

    def curvature(t):
        velocity = _value(v, t)
        acceleration = _value(a, t)
        return (
            abs(velocity[0] * acceleration[1] - velocity[1] * acceleration[0])
            / math.hypot(*velocity) ** 3
        )

    return float(max(map(curvature, candidates)))


def properties(shape):
    edges, pieces = parse(shape)
    area, moment = _moments(edges)
    length, weighted = np.sum([_integrals(p) for p in pieces], axis=0)
    origin = np.asarray(shape[1:4])
    if shape[0] == "bezierturn":
        lo, hi = _bounds(edges)
        bounds = np.r_[origin + [-hi[0], -hi[0], lo[1]], origin + [hi[0], hi[0], hi[1]]]
        volume = math.tau * moment[0]
        center = origin + [0, 0, _axial_center(edges, moment[0])]
        surface = math.tau * weighted
    else:
        basis = frame(shape)
        low, high = _bounds([origin + p @ basis[:, :2].T for p in edges])
        delta = shape[4] * basis[:, 2]
        bounds = np.r_[low + np.minimum(delta, 0), high + np.maximum(delta, 0)]
        volume = area * shape[4]
        center = origin + basis[:, :2] @ (moment / area) + delta / 2
        surface = 2 * area + shape[4] * length
    return {
        "section_mm2": area,
        "perimeter_mm": float(length),
        "bounds": bounds.tolist(),
        "volume_mm3": float(volume),
        "center_mm": center.tolist(),
        "area_mm2": float(surface),
        "peak_curvatures_per_mm": [_peak(e) for e in edges if len(e) == 4],
    }


def build(shape):
    import gmsh

    occ = gmsh.model.occ
    metrics = properties(shape)
    origin = np.asarray(shape[1:4])
    basis = frame(shape)
    edges = parse(shape)[0]

    def point(uv):
        return occ.addPoint(*(origin + basis[:, :2] @ uv))

    anchors = [point(e[0]) for e in edges]
    curves = []
    for i, edge in enumerate(edges):
        a, b = anchors[i], anchors[(i + 1) % len(edges)]
        if len(edge) == 2:
            curves.append(occ.addLine(a, b))
        else:
            handles = [point(v) for v in edge[1:3]]
            curves.append(occ.addBezier([a, *handles, b]))
            occ.remove([(0, j) for j in handles])
    face = occ.addPlaneSurface([occ.addCurveLoop(curves)])
    if not math.isclose(occ.getMass(2, face), metrics["section_mm2"], rel_tol=1e-8):
        raise BezierError("bezier_section_mismatch")
    if shape[0] == "bezierturn":
        result = occ.revolve([(2, face)], *origin, 0, 0, 1, math.tau)
        occ.remove([(2, face)], recursive=True)
    else:
        result = occ.extrude([(2, face)], *(basis[:, 2] * shape[4]))
    (body,) = [e for e in result if e[0] == 3]
    if not math.isclose(occ.getMass(*body), metrics["volume_mm3"], rel_tol=1e-8):
        raise BezierError("bezier_volume_mismatch")
    return [body]
