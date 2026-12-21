"""Bounded sections for extrusions and full Z revolutions."""

import math

import gmsh
import numpy as np

MINIMUM = 0.001
MAX_VERTICES = 24
MAX_LOOPS = 3
MAX_ITEMS = 5 + 2 * MAX_VERTICES + MAX_LOOPS
PLANE_ITEMS = MAX_ITEMS + 6
ARC_ITEMS = PLANE_ITEMS + MAX_VERTICES
CURVED = ("arcprofile", "arcprofile3d")
KINDS = ("profile", "profile3d", "revolve", *CURVED)


def header(shape):
    return 11 if shape[0] in ("profile3d", "arcprofile3d") else 5


def frame(shape):
    """Columns map local U,V,depth into world XYZ. Positive normal is depth."""
    if header(shape) == 5:
        return np.eye(3)
    normal = np.array(shape[5:8], float)
    hint = np.array(shape[8:11], float)
    if (
        normal.size != 3
        or hint.size != 3
        or min(np.linalg.norm(normal), np.linalg.norm(hint)) < 1e-8
    ):
        raise ValueError("missing plane direction")
    normal /= np.linalg.norm(normal)
    hint /= np.linalg.norm(hint)
    transverse = np.cross(normal, hint)
    if np.linalg.norm(transverse) < 1e-6:
        raise ValueError("parallel plane directions")
    transverse /= np.linalg.norm(transverse)
    return np.column_stack((np.cross(transverse, normal), transverse, normal))


def loops(shape):
    """Flat encoding preserves scalar parameter references and recipe identity."""
    i = header(shape)
    stride = 3 if shape[0] in CURVED else 2
    result = []
    while i < len(shape):
        count = shape[i]
        if type(count) is not int or not 3 <= count <= MAX_VERTICES:
            raise ValueError("invalid sketch vertex count")
        end = i + 1 + stride * count
        if end > len(shape):
            raise ValueError("truncated sketch loop")
        result.append(
            np.asarray(shape[i + 1 : end], dtype=float).reshape(count, stride)[:, :2]
        )
        i = end
    if not 1 <= len(result) <= MAX_LOOPS or sum(map(len, result)) > MAX_VERTICES:
        raise ValueError("sketch outside loop or vertex budget")
    return result


def segments(loop):
    return zip(loop, np.roll(loop, -1, axis=0), strict=True)


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def inside(points, loop):
    x, y = points[..., 0], points[..., 1]
    odd = np.zeros_like(x, dtype=bool)
    for a, b in segments(loop):
        if a[1] != b[1]:
            odd ^= ((a[1] > y) != (b[1] > y)) & (
                x < a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
            )
    return odd


def distance(p, a, b):
    d = b - a
    t = np.clip(((p[..., 0] - a[0]) * d[0] + (p[..., 1] - a[1]) * d[1]) / (d @ d), 0, 1)
    return np.hypot(p[..., 0] - a[0] - t * d[0], p[..., 1] - a[1] - t * d[1])


def validate(shape):
    if header(shape) == 11:
        frame(shape)
    if shape[0] in CURVED:
        from . import arcs

        arcs.validate(shape)
        return
    contours = loops(shape)
    if shape[0] == "revolve":
        if shape[4] != 360 or len(contours) != 1 or min(contours[0][:, 0]) < MINIMUM:
            raise ValueError("expected one off-axis section and a full revolution")
    elif shape[4] < MINIMUM:
        raise ValueError("invalid extrusion height")
    prior = []
    for i, loop in enumerate(contours):
        area2 = math.fsum(cross(a, b) for a, b in segments(loop))
        if (area2 if i == 0 else -area2) < 2 * MINIMUM**2:
            raise ValueError("use CCW outline and CW holes")
        for j, (a, b) in enumerate(segments(loop)):
            length = math.dist(a, b)
            if length < MINIMUM or abs(cross(a - loop[j - 1], b - a)) < MINIMUM * max(
                length, math.dist(a, loop[j - 1])
            ):
                raise ValueError("short edge or degenerate sketch turn")
            for k, l, c, d in prior:
                if i == k and (l == j - 1 or (l == 0 and j == len(loop) - 1)):
                    continue
                if (
                    cross(b - a, c - a) * cross(b - a, d - a) < 0
                    and cross(d - c, a - c) * cross(d - c, b - c) < 0
                ) or min(
                    distance(a, c, d),
                    distance(b, c, d),
                    distance(c, a, b),
                    distance(d, a, b),
                ) < MINIMUM:
                    raise ValueError("crossing or touching sketch edges")
            prior.append((i, j, a, b))
        if i and (
            not inside(loop[0], contours[0])
            or any(
                inside(loop[0], other) or inside(other[0], loop)
                for other in contours[1:i]
            )
        ):
            raise ValueError("external or nested sketch hole")


def extrude(shape):
    if shape[0] in CURVED:
        from . import arcs

        return arcs.extrude(shape)
    x, y, z, height = shape[1:5]
    occ = gmsh.model.occ
    wires = []
    contours = loops(shape)
    basis = frame(shape)
    origin = np.array([x, y, z], float)
    for i, loop in enumerate(contours):
        # OCC subtracts interior wires. Submit each in the outer orientation.
        if i:
            loop = loop[::-1]
        if shape[0] == "profile3d":
            points = [occ.addPoint(*(origin + basis[:, :2] @ point)) for point in loop]
        else:
            points = [occ.addPoint(x + u, y + v, z) for u, v in loop]
        lines = [occ.addLine(points[i - 1], points[i]) for i in range(len(points))]
        wires.append(occ.addCurveLoop(lines))
    face = occ.addPlaneSurface(wires)
    (body,) = [
        e for e in occ.extrude([(2, face)], *(basis[:, 2] * height)) if e[0] == 3
    ]
    expected = (
        height
        * math.fsum(cross(a, b) for loop in contours for a, b in segments(loop))
        / 2
    )
    if not expected > 0 or not math.isclose(occ.getMass(*body), expected, rel_tol=1e-8):
        raise ValueError("extrusion disagrees with signed sketch area")
    return [body]


def turn_volume(loop):
    # Integrate 2*pi*r over oriented triangles relative to the section origin.
    return (
        math.tau * math.fsum(cross(a, b) * (a[0] + b[0]) for a, b in segments(loop)) / 6
    )


def attachment(loop, op):
    """Return the two radii for the single planar rim pair used by V16."""
    on = loop[:, 1] == 0
    if (
        op not in ("cut", "add")
        or on.sum() != 2
        or not (on & np.roll(on, 1)).any()
        or np.any(loop[:, 1] * (1 if op == "add" else -1) < 0)
    ):
        raise ValueError("expected one annular attachment at local height zero")
    return sorted(loop[on, 0])


def revolve(shape):
    x, y, z = shape[1:4]
    (loop,) = loops(shape)
    occ = gmsh.model.occ
    points = [occ.addPoint(x + r, y, z + h) for r, h in loop]
    wire = occ.addCurveLoop(
        [occ.addLine(points[i - 1], points[i]) for i in range(len(points))]
    )
    face = occ.addPlaneSurface([wire])
    swept = occ.revolve([(2, face)], x, y, z, 0, 0, 1, math.tau)
    (body,) = [e for e in swept if e[0] == 3]
    # A full revolution leaves the generating face, not a boundary cap.
    occ.remove([(2, face)], recursive=True)
    expected = turn_volume(loop)
    if not expected > 0 or not math.isclose(occ.getMass(*body), expected, rel_tol=1e-8):
        raise ValueError("revolution disagrees with section first moment")
    return [body]


def margin(local, shape):
    if header(shape) == 11:
        local = local @ frame(shape)
    if shape[0] in CURVED:
        from . import arcs

        return arcs.margin(local, shape)
    z = local[..., 2]
    turned = shape[0] == "revolve"
    xy = (
        np.stack((np.hypot(local[..., 0], local[..., 1]), z), axis=-1)
        if turned
        else local[..., :2]
    )
    occupied = np.zeros_like(z, dtype=bool)
    gap = np.full_like(z, np.inf, dtype=float)
    for loop in loops(shape):
        occupied ^= inside(xy, loop)
        for a, b in segments(loop):
            gap = np.minimum(gap, distance(xy, a, b))
    signed = np.where(occupied, gap, -gap)
    return signed if turned else np.minimum(signed, np.minimum(z, shape[4] - z))


def interfaces(shape):
    if shape[0] in CURVED:
        from . import arcs

        yield from arcs.interfaces(shape)
        return
    origin = np.array(shape[1:4], float)
    if shape[0] == "profile3d":
        basis = frame(shape)
        for point, normal in interfaces(["profile", 0, 0, 0, shape[4], *shape[11:]]):
            yield origin + basis @ point, basis @ normal
        return
    vertical = np.array([0.0, 0.0, 1.0])
    for loop in loops(shape):
        for a, b in segments(loop):
            d = b - a
            if shape[0] == "revolve":
                r, h = (a + b) / 2
                for radial in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    u, v = radial
                    normal = np.array([-d[1] * u, -d[1] * v, d[0]]) / math.hypot(*d)
                    yield origin + [r * u, r * v, h], normal
                continue
            inward = np.array([-d[1], d[0], 0.0]) / math.hypot(*d)
            middle = origin + np.r_[(a + b) / 2, 0.0]
            yield middle + vertical * shape[4] / 2, inward
            # Offset toward material, not the vertex average of a concave ring.
            near = middle + inward * MINIMUM / 4
            yield near, vertical
            yield near + vertical * shape[4], vertical


def rotate(shape):
    x, y, z, h = shape[1:5]
    result = ["profile", -y, x, z, h]
    for loop in loops(shape):
        result.append(len(loop))
        for u, v in loop:
            result.extend([-float(v), float(u)])
    return result
